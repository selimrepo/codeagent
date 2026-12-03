$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Standalone = Join-Path $RepoRoot "dist\CodeAgentDesktop.exe"
if (-not (Test-Path $Standalone)) { $Standalone = Join-Path $RepoRoot "CodeAgentDesktop.exe" }
if (Test-Path $Standalone) {
    Start-Process -FilePath $Standalone
    exit 0
}
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "Standalone CodeAgentDesktop.exe not found. Download the CodeAgent-Windows-Standalone artifact, or install Python 3.12+ for source mode."
}
Set-Location $RepoRoot
py -3.12 -m pip install -e .
if ($LASTEXITCODE -ne 0) { throw "CodeAgent install failed." }
py -3.12 -m codeagent.desktop
exit $LASTEXITCODE
