# Measure only new, empty Windows application instances. Do not open user projects.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$Executable,
    [ValidateRange(1, 30)]
    [int]$Count = 5
)

$ErrorActionPreference = 'Stop'
$binary = Get-Item -LiteralPath $Executable
if ($binary.Name -ne 'PetroContour.exe') { throw 'Expected PetroContour.exe.' }

foreach ($trial in 1..$Count) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $process = Start-Process -FilePath $binary.FullName -WindowStyle Hidden -PassThru
    try {
        do {
            $process.Refresh()
            if ($process.HasExited -or $watch.ElapsedMilliseconds -gt 30000) {
                throw 'PetroContour did not open its main window within 30 seconds.'
            }
            if ($process.MainWindowHandle -ne 0 -and $process.MainWindowTitle -match 'PetroContour') { break }
            Start-Sleep -Milliseconds 8
        } while ($true)
        $shown = $watch.Elapsed.TotalMilliseconds
        if (-not $process.WaitForInputIdle(10000) -or -not $process.Responding) {
            throw 'The main window did not reach input idle.'
        }
        $idle = $watch.Elapsed.TotalMilliseconds
        # Let Qt finish deferred paint work before measuring the empty window.
        Start-Sleep -Milliseconds 420
        $process.Refresh()
        [pscustomobject]@{
            version = $binary.VersionInfo.ProductVersion
            trial = $trial
            shown_ms = [math]::Round($shown, 1)
            idle_ms = [math]::Round($idle, 1)
            working_mib = [math]::Round($process.WorkingSet64 / 1MB, 2)
            peak_mib = [math]::Round($process.PeakWorkingSet64 / 1MB, 2)
            private_mib = [math]::Round($process.PrivateMemorySize64 / 1MB, 2)
            threads = $process.Threads.Count
            openblas = [bool]($process.Modules.ModuleName -match 'openblas')
        }
    } finally {
        try {
            if (-not $process.HasExited) {
                [void]$process.CloseMainWindow()
                if (-not $process.WaitForExit(10000)) { throw 'Could not close the test window.' }
            }
        } finally {
            $process.Dispose()
        }
    }
}
