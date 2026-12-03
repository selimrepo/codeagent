$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$MsysRoot = if ($env:MSYS2_ROOT) { $env:MSYS2_ROOT } else { "C:\msys64" }
$Bash = Join-Path $MsysRoot "usr\bin\bash.exe"

if (-not (Test-Path $Bash)) {
    if (Get-Command winget.exe -ErrorAction SilentlyContinue) {
        Write-Host "Installing MSYS2 (UCRT64) prerequisite..."
        winget install --id MSYS2.MSYS2 -e --silent --accept-package-agreements --accept-source-agreements
    } else {
        throw "MSYS2 is missing and winget is unavailable. Install MSYS2 from https://www.msys2.org/ into C:\msys64, then rerun this script."
    }
}
if (-not (Test-Path $Bash)) { throw "MSYS2 bash.exe not found at $Bash. Set MSYS2_ROOT for a custom install." }

$env:MSYSTEM = "UCRT64"
$env:CHERE_INVOKING = "1"
$env:CODEAGENT_REPO_WIN = $RepoRoot
$Setup = @'
set -e
pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-pip mingw-w64-ucrt-x86_64-python-gobject mingw-w64-ucrt-x86_64-gtk4 git
cd "$(cygpath -u "$CODEAGENT_REPO_WIN")"
python -m pip install --upgrade pip
python -m pip install -e .
python -c "import gi; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk; print('GTK', Gtk.get_major_version(), Gtk.get_minor_version())"
'@
& $Bash -lc $Setup
if ($LASTEXITCODE -ne 0) { throw "Native GTK4 setup failed with exit code $LASTEXITCODE" }
Write-Host ""
Write-Host "CodeAgent native Windows GTK4 setup completed."
Write-Host "Launch with: scripts\run_gui_windows.cmd"
