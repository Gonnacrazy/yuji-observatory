$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimeFile = Join-Path $projectRoot 'data\runtime.json'
if (-not (Test-Path -LiteralPath $runtimeFile)) { Write-Host 'No managed backend process recorded.'; exit 0 }
$runtime = Get-Content -LiteralPath $runtimeFile -Raw | ConvertFrom-Json
$managedProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$($runtime.pid)" -ErrorAction SilentlyContinue
if (-not $managedProcess) { Write-Host 'Backend has already stopped.'; exit 0 }
$expectedExe = [IO.Path]::GetFullPath((Join-Path $projectRoot '.venv\Scripts\python.exe'))
if ($managedProcess.ExecutablePath -ne $expectedExe -or $managedProcess.CommandLine -notlike '*backend.main:app*') {
    throw 'Process identity changed; refusing to stop an unrelated process.'
}
# Windows venv launchers can own a child Python process. Stop this verified
# application process tree so the listener cannot be left running accidentally.
& taskkill.exe /PID "$($runtime.pid)" /T /F | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not stop the managed backend process tree.' }
Write-Host 'Yuji backend stopped. Data is preserved.'
