[CmdletBinding()]
param(
    [string]$Python = "python",
    [string]$Iscc = $env:ISCC_PATH,
    [string]$OutputDirectory = "dist",
    [string]$ChineseMessages,
    [string]$SigningThumbprint,
    [string]$SignTool,
    [string]$TimestampUrl = "http://timestamp.digicert.com",
    [switch]$RequireSignature
)

$ErrorActionPreference = "Stop"

function Assert-PetroContourSignature {
    param([string]$File, [string]$ExpectedThumbprint)
    $signature = Get-AuthenticodeSignature -LiteralPath $File
    if ($signature.Status -ne "Valid" -or $signature.SignerCertificate.Thumbprint -ne $ExpectedThumbprint -or
        -not $signature.TimeStamperCertificate) {
        throw "Missing or invalid timestamped publisher signature on $File"
    }
}

if ($RequireSignature -and -not $SigningThumbprint) {
    throw "A signed build requires -SigningThumbprint from CurrentUser\My."
}
if ($SigningThumbprint) {
    $SigningThumbprint = $SigningThumbprint -replace '\s',''
    if ($SigningThumbprint -notmatch '^[a-fA-F0-9]{40}$' -or
        $TimestampUrl -notmatch '^https?://[a-zA-Z0-9.-]+(:[0-9]+)?(/[a-zA-Z0-9_./-]*)?$') {
        throw "Supply a valid certificate thumbprint and an RFC 3161 timestamp URL."
    }
    $cert = Get-ChildItem -LiteralPath Cert:\CurrentUser\My -CodeSigningCert |
        Where-Object { $_.Thumbprint -eq $SigningThumbprint -and $_.HasPrivateKey }
    if (-not $cert -or $cert.NotBefore -gt (Get-Date) -or $cert.NotAfter -le (Get-Date) -or
        $cert.Subject -eq $cert.Issuer -or -not $cert.Verify()) {
        throw "A valid, trusted code signing certificate with its private key is required."
    }
    if (-not $SignTool) {
        $kit = Join-Path ([Environment]::GetFolderPath("ProgramFilesX86")) "Windows Kits\10\bin"
        $SignTool = Get-ChildItem -Path "$kit\*\x64\signtool.exe" -File |
            Sort-Object { [version]$_.Directory.Parent.Name } -Descending |
            Select-Object -First 1 -ExpandProperty FullName
    }
    if (-not $SignTool) { throw "Install Windows SDK SignTool or supply -SignTool." }
    $SignTool = (Resolve-Path -LiteralPath $SignTool).Path
    $signArgs = @("sign", "/s", "My", "/sha1", $SigningThumbprint, "/fd", "SHA256", "/tr", $TimestampUrl, "/td", "SHA256")
} else {
    Write-Warning "Unsigned build. Windows may show a SmartScreen warning. No publisher identity will be asserted."
}
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
Push-Location -LiteralPath $root
try {
    $pythonPath = (Get-Command $Python -ErrorAction Stop).Source
    if (-not $Iscc) {
        $installed = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
        if ($installed) {
            $Iscc = $installed.Source
        } else {
            $candidates = @(
                (Join-Path $env:ProgramFiles "Inno Setup 7\ISCC.exe")
                (Join-Path ([Environment]::GetFolderPath("ProgramFilesX86")) "Inno Setup 6\ISCC.exe")
                (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 7\ISCC.exe")
                (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
            )
            $Iscc = $candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
                Select-Object -First 1
        }
    }
    if (-not $Iscc -or -not (Test-Path -LiteralPath $Iscc -PathType Leaf)) {
        throw "Set -Iscc or ISCC_PATH to an Inno Setup 6.3+ or 7 compiler executable."
    }
    $Iscc = (Resolve-Path -LiteralPath $Iscc).Path

    $version = (& $pythonPath -c "from petrocontour import __version__; print(__version__)").Trim()
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d{1,5}\.\d{1,5}\.\d{1,5}$') {
        throw "The application must define a three-part numeric release version."
    }
    $architecture = (& $pythonPath -c "import platform, struct; print(platform.machine().lower() if struct.calcsize('P') == 8 else '32-bit')").Trim()
    if ($LASTEXITCODE -ne 0 -or $architecture -notin @("amd64", "x86_64")) {
        throw "Use an x64 CPython interpreter to build the Windows installer."
    }

    $build = Join-Path $root ".windows-build"
    $programs = Join-Path $build "payloads"
    $payload = Join-Path $programs "PetroContour"
    $release = $OutputDirectory
    if (-not [IO.Path]::IsPathRooted($release)) {
        $release = Join-Path $root $release
    }
    $release = [IO.Path]::GetFullPath($release)
    New-Item -ItemType Directory -Force -Path $build, $release | Out-Null
    & $pythonPath (Join-Path $root "scripts\build_native.py")
    if ($LASTEXITCODE -ne 0) { throw "Could not build the raster accelerator. Install the C++ build tools." }
    & $pythonPath -c "from petrocontour import _raster; assert callable(_raster.extract)"
    if ($LASTEXITCODE -ne 0) { throw "Raster accelerator failed its import check." }
    $versionFile = Join-Path $build "version.txt"
    $segments = ($version -split '\.') -join ', '
    @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($segments, 0), prodvers=($segments, 0), mask=0x3f,
    flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'PetroContour'),
      StringStruct('FileDescription', 'PetroContour - 2D Petrographic Image Analysis'),
      StringStruct('FileVersion', '$version'),
      StringStruct('InternalName', 'PetroContour'),
      StringStruct('OriginalFilename', 'PetroContour.exe'),
      StringStruct('ProductName', 'PetroContour'),
      StringStruct('ProductVersion', '$version')
    ])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@ | Set-Content -LiteralPath $versionFile -Encoding ASCII

    $packageArgs = @(
        "-m", "PyInstaller", "--name", "PetroContour", "--onedir", "--windowed", "--noupx",
        "--noconfirm", "--clean", "--log-level", "WARN",
        "--exclude-module", "scipy", "--version-file", $versionFile,
        "--distpath", $programs,
        "--workpath", (Join-Path $build "cache"),
        "--specpath", $build
    )
    $assets = Join-Path $root "petrocontour\assets"
    $icon = Join-Path $assets "petrocontour.ico"
    if (Test-Path -LiteralPath $assets -PathType Container) {
        $packageArgs += @("--add-data", "$assets;petrocontour/assets")
    }
    if (Test-Path -LiteralPath $icon -PathType Leaf) {
        $packageArgs += @("--icon", $icon)
    }
    $packageNames = & $pythonPath -c "from importlib.metadata import distributions; print('\n'.join(d.metadata['Name'].lower().replace('_','-') for d in distributions() if d.metadata['Name']))"
    foreach ($dependency in @(
        "PySide6", "PySide6-Essentials", "PySide6-Addons", "shiboken6", "Pillow", "numpy", "PyInstaller",
        "matplotlib", "contourpy", "cycler", "fonttools", "kiwisolver", "packaging", "pyparsing",
        "python-dateutil", "six", "openpyxl", "et-xmlfile", "xlrd"
    )) {
        if ($dependency.ToLowerInvariant() -in $packageNames) {
            $packageArgs += @("--copy-metadata", $dependency)
        }
    }
    $packageArgs += Join-Path $root "run_petrocontour.py"
    Write-Host "Building PetroContour $version with PyInstaller."
    $previousPyInstallerConfig = $env:PYINSTALLER_CONFIG_DIR
    try {
        $env:PYINSTALLER_CONFIG_DIR = Join-Path $build "pyinstaller-config"
        & $pythonPath @packageArgs
        if ($LASTEXITCODE -ne 0) {
            throw "PyInstaller failed with exit code $LASTEXITCODE."
        }
    } finally {
        $env:PYINSTALLER_CONFIG_DIR = $previousPyInstallerConfig
    }

    # Qt only reads bundled JPEG, SVG and ICO assets. Source photographs,
    # including TIFF, are decoded by Pillow. Avoid probing unused Qt plugins.
    $formats = Join-Path $payload "_internal\PySide6\plugins\imageformats"
    foreach ($codec in @("qgif", "qicns", "qtga", "qtiff", "qwbmp", "qwebp")) {
        $plugin = Join-Path $formats "$codec.dll"
        if (Test-Path -LiteralPath $plugin -PathType Leaf) {
            Remove-Item -LiteralPath $plugin
        }
    }

    foreach ($name in @("THIRD_PARTY_NOTICES.md", "LICENSE", "LICENSE.txt")) {
        $file = Join-Path $root $name
        if (Test-Path -LiteralPath $file -PathType Leaf) {
            Copy-Item -LiteralPath $file -Destination $payload
        }
    }
    $licenses = Join-Path $root "installer\licenses"
    Copy-Item -LiteralPath $licenses -Destination $payload -Recurse
    $pythonLicense = & $pythonPath -c "import sys; from pathlib import Path; p=Path(sys.base_prefix)/'LICENSE.txt'; print(p if p.is_file() else '')"
    if ($pythonLicense) {
        Copy-Item -LiteralPath $pythonLicense -Destination (Join-Path $payload "PYTHON-LICENSE.txt")
    }
    $compilerArgs = @(
        "/Q", "/DAppVersion=$version", "/DPayloadDir=$payload", "/DInstallerDir=$release"
    )
    if ($SigningThumbprint) {
        $program = Join-Path $payload "PetroContour.exe"
        & $SignTool @signArgs $program
        if ($LASTEXITCODE -ne 0) { throw "Application signing failed with exit code $LASTEXITCODE." }
        Assert-PetroContourSignature $program $SigningThumbprint
        # Let Inno sign both the uninstaller and the finished setup before hashing.
        $compilerArgs += "/DPetroContourSigned=1"
        $compilerArgs += ('/SPetroPublisher=$q{0}$q {1} $f' -f $SignTool.Replace('$','$$'), ($signArgs -join ' '))
    }
    if (Test-Path -LiteralPath $icon -PathType Leaf) {
        $compilerArgs += "/DAppIcon=$icon"
    }
    if (-not $ChineseMessages) {
        $example = Join-Path (Split-Path -Parent $Iscc) "Languages\ChineseSimplified.isl"
        if (Test-Path -LiteralPath $example -PathType Leaf) {
            $ChineseMessages = $example
        }
    }
    if ($ChineseMessages) {
        $compilerArgs += "/DChineseMessages=$((Resolve-Path -LiteralPath $ChineseMessages).Path)"
    }
    $compilerArgs += Join-Path $root "installer\PetroContour.iss"
    & $Iscc @compilerArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup failed with exit code $LASTEXITCODE."
    }

    $setupName = "PetroContour-$version-windows-x64-setup.exe"
    $setup = Join-Path $release $setupName
    if ($SigningThumbprint) { Assert-PetroContourSignature $setup $SigningThumbprint }
    $hash = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $setupName" | Set-Content -LiteralPath "$setup.sha256" -Encoding ASCII
    Write-Host "Installer $setup"
} finally {
    Pop-Location
}
