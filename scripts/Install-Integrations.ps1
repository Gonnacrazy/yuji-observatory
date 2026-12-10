$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$repository = Join-Path $projectRoot 'integrations\MediaCrawler'
if (-not (Test-Path -LiteralPath (Join-Path $repository 'main.py'))) {
    git clone https://github.com/NanmiCoder/MediaCrawler.git integrations/MediaCrawler
    if ($LASTEXITCODE -ne 0) { throw 'MediaCrawler clone failed.' }
    git -C integrations/MediaCrawler checkout 6b1f1693af27026be53044c6f091859c158e7c7b
    if ($LASTEXITCODE -ne 0) { throw 'Could not select the verified MediaCrawler revision.' }
}
$crawlerExe = Join-Path $projectRoot 'integrations\runtime\mediacrawler-env\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $crawlerExe)) {
    python -m venv integrations/runtime/mediacrawler-env
    if ($LASTEXITCODE -ne 0) { throw 'Crawler environment setup failed.' }
}
& $crawlerExe -m pip install -r integrations/MediaCrawler/requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Crawler dependencies failed.' }
& $crawlerExe -m playwright install chromium
if ($LASTEXITCODE -ne 0) { throw 'Chromium installation failed.' }
Push-Location -LiteralPath (Join-Path $projectRoot 'integrations\qq-login')
try {
    npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw 'QQ connector installation failed.' }
} finally { Pop-Location }
Write-Host 'Integrations ready. Login credentials are created only after phone confirmation.'
