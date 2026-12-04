$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

py -3.12 -m pip install --upgrade pip
py -3.12 scripts/vendor_monaco.py
if ($LASTEXITCODE -ne 0) { throw "Offline Monaco vendoring failed." }
py -3.12 -m pip install -e ".[dev]" pyinstaller
if ($LASTEXITCODE -ne 0) { throw "Python dependencies installation failed." }

if (Test-Path "build") { Remove-Item "build" -Recurse -Force }
if (Test-Path "dist") { Remove-Item "dist" -Recurse -Force }
New-Item -ItemType Directory -Force "dist\backend" | Out-Null

py -3.12 -m PyInstaller --noconfirm --clean --onedir --console --name codeagent-web --distpath dist\backend --workpath build\backend --paths src --collect-all tree_sitter_language_pack --collect-data codeagent scripts/web_entry.py
if ($LASTEXITCODE -ne 0) { throw "CodeAgent backend packaging failed." }

npm install --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw "Electron dependency installation failed." }
npm run dist:win
if ($LASTEXITCODE -ne 0) { throw "Electron Windows packaging failed." }

$Installer = Get-ChildItem "release\electron" -Filter "*.exe" | Select-Object -First 1
if (-not $Installer) { throw "Electron NSIS installer was not created." }
Write-Host "Electron installer ready: $($Installer.FullName)"
