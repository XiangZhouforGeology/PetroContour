[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$Installer
)

$ErrorActionPreference = "Stop"
$installerPath = (Resolve-Path -LiteralPath $Installer).Path
$publisher = Get-AuthenticodeSignature -LiteralPath $installerPath
if ($publisher.Status -notin @("Valid", "NotSigned")) {
    throw "Setup signature is invalid. Refusing to run installer."
}
$uninstallId = "{7D6FAF00-4D59-4B69-8FB9-5BA67E7BFABF}_is1"
$registry = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$uninstallId"
$shortcut = Join-Path ([Environment]::GetFolderPath("Programs")) "PetroContour\PetroContour.lnk"
if ((Test-Path -LiteralPath $registry) -or (Test-Path -LiteralPath $shortcut)) {
    throw "PetroContour is already installed for this user. Run the packaging test from a separate Windows account or fresh test runner."
}

$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$scratch = Join-Path $project (".windows-build\smoke-" + [Guid]::NewGuid().ToString("N"))
$install = Join-Path $scratch "isolated install"
New-Item -ItemType Directory -Force -Path $scratch | Out-Null
$program = Join-Path $install "PetroContour.exe"
$uninstaller = Join-Path $install "unins000.exe"
$sentinel = Join-Path $install "research-session.txt"
$sentinelText = "A user's session data must survive uninstall."
$installLog = Join-Path $scratch "install.log"
$uninstallLog = Join-Path $scratch "uninstall.log"

function Invoke-CheckedProcess {
    param(
        [string]$Executable,
        [string[]]$Arguments,
        [string]$Step,
        [int]$Timeout = 180
    )
    $process = Start-Process -FilePath $Executable -ArgumentList $Arguments -WorkingDirectory (Split-Path -Parent $Executable) -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit($Timeout * 1000)) {
        $process.Kill()
        throw "$Step timed out."
    }
    if ($process.ExitCode -ne 0) {
        throw "$Step failed with exit code $($process.ExitCode)."
    }
}

try {
    $common = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
    $installArguments = $common + @("/SP-", "/LANG=en", ('/DIR="{0}"' -f $install), ('/LOG="{0}"' -f $installLog))
    Invoke-CheckedProcess $installerPath $installArguments "Installation"
    if (-not (Select-String -LiteralPath $installLog -Pattern '--check-install' -SimpleMatch -Quiet)) {
        throw "Installation did not run the first-use desktop check."
    }
    foreach ($item in @($program, $uninstaller, $registry, $shortcut)) {
        if (-not (Test-Path -LiteralPath $item)) {
            throw "Installation did not create $item"
        }
    }

    if ($publisher.Status -eq "Valid") {
        foreach ($file in @($program, $uninstaller)) {
            $signature = Get-AuthenticodeSignature -LiteralPath $file
            if ($signature.Status -ne "Valid" -or -not $signature.TimeStamperCertificate -or
                $signature.SignerCertificate.Thumbprint -ne $publisher.SignerCertificate.Thumbprint) {
                throw "Publisher or timestamp mismatch on $file"
            }
        }
    }
    $info = Get-ItemProperty -LiteralPath $registry
    $appVersion = (Get-Item -LiteralPath $program).VersionInfo.ProductVersion
    if ($info.DisplayName -ne "PetroContour" -or $info.DisplayVersion -ne $appVersion) {
        throw "The Windows uninstall entry has unexpected product metadata."
    }
    [IO.File]::WriteAllText($sentinel, $sentinelText)
    $previousQtPlatform = $env:QT_QPA_PLATFORM
    try {
        $env:QT_QPA_PLATFORM = "windows"
        Invoke-CheckedProcess $program @("--check-install") "First-use desktop check" -Timeout 35
        Invoke-CheckedProcess $program @("--smoke") "Installed application smoke test" -Timeout 35
    } finally {
        $env:QT_QPA_PLATFORM = $previousQtPlatform
    }
    $repairLog = Join-Path $scratch "reinstall.log"
    $reinstallArguments = $common + @("/SP-", "/LANG=en", ('/DIR="{0}"' -f $install), ('/LOG="{0}"' -f $repairLog))
    Invoke-CheckedProcess $installerPath $reinstallArguments "Reinstall"
    if (-not (Test-Path -LiteralPath $sentinel) -or [IO.File]::ReadAllText($sentinel) -ne $sentinelText) {
        throw "Reinstall did not preserve the research session file."
    }

    $uninstallArguments = $common + @(('/LOG="{0}"' -f $uninstallLog))
    Invoke-CheckedProcess $uninstaller $uninstallArguments "Uninstall"
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    while ((Test-Path -LiteralPath $program) -or (Test-Path -LiteralPath $uninstaller)) {
        if ([DateTime]::UtcNow -ge $deadline) {
            break
        }
        Start-Sleep -Milliseconds 200
    }
    foreach ($item in @($program, $uninstaller, $registry, $shortcut)) {
        if (Test-Path -LiteralPath $item) {
            throw "Uninstall left an installed item: $item"
        }
    }
    if (-not (Test-Path -LiteralPath $sentinel) -or [IO.File]::ReadAllText($sentinel) -ne $sentinelText) {
        throw "Uninstall did not preserve the research session file."
    }

    Write-Host "Windows installation, registration, launch, reinstall, removal, and data preservation passed."
    Write-Host "Logs: $scratch"
} catch {
    if (Test-Path -LiteralPath $uninstaller -PathType Leaf) {
        try {
            Invoke-CheckedProcess $uninstaller @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") "Recovery uninstall"
        } catch {
            Write-Warning "Recovery uninstall failed. See $scratch."
        }
    }
    throw
}
