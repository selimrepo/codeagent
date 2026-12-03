$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$MsysRoot = if ($env:MSYS2_ROOT) { $env:MSYS2_ROOT } else { "C:\msys64" }
$Bash = Join-Path $MsysRoot "usr\bin\bash.exe"
if (-not (Test-Path $Bash)) { throw "MSYS2 not found. Run scripts\install_gui_windows.ps1 first." }
$env:MSYSTEM = "UCRT64"
$env:CHERE_INVOKING = "1"
$env:CODEAGENT_REPO_WIN = $RepoRoot
& $Bash -lc 'cd "$(cygpath -u "$CODEAGENT_REPO_WIN")" && exec python -m codeagent.gui'
exit $LASTEXITCODE
