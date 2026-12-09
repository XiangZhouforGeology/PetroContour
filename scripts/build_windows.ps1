[CmdletBinding()]
param(
    [string]$Python = "python",
    [string]$Iscc = $env:ISCC_PATH,
    [string]$OutputDirectory = "dist",
    [string]$ChineseMessages
)

$ErrorActionPreference = "Stop"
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
        "python-dateutil", "six", "openpyxl", "et-xmlfile"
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
    $hash = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $setupName" | Set-Content -LiteralPath "$setup.sha256" -Encoding ASCII
    Write-Host "Installer $setup"
} finally {
    Pop-Location
}
