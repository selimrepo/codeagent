$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot
py -3.12 -m pip install --upgrade pip
py -3.12 scripts/vendor_monaco.py
if ($LASTEXITCODE -ne 0) { throw "Offline Monaco vendoring failed." }
py -3.12 -m pip install -e ".[desktop]" pyinstaller
if (Test-Path "build") { Remove-Item "build" -Recurse -Force }
if (Test-Path "dist") { Remove-Item "dist" -Recurse -Force }
py -3.12 -m PyInstaller --noconfirm --clean --onefile --console --name codeagent --paths src --collect-all tree_sitter_language_pack scripts/cli_entry.py
if ($LASTEXITCODE -ne 0) { throw "CLI packaging failed." }
py -3.12 -m PyInstaller --noconfirm --clean --onefile --windowed --name CodeAgentDesktop --paths src --collect-all tree_sitter_language_pack --collect-data codeagent --collect-all webview --collect-all uvicorn --collect-all fastapi --hidden-import codeagent.web_workspace scripts/desktop_entry.py
if ($LASTEXITCODE -ne 0) { throw "Desktop packaging failed." }
if (-not (Test-Path "dist\CodeAgentDesktop.exe") -or -not (Test-Path "dist\codeagent.exe")) {
    throw "Expected standalone executables were not created."
}
Write-Host "Standalone build ready: dist\CodeAgentDesktop.exe and dist\codeagent.exe"
