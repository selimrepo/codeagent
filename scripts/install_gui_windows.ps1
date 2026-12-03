$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "Python 3.12+ is required for source mode. For zero-install use, download CodeAgentDesktop.exe and codeagent.exe from the Windows standalone artifact."
}
py -3.12 -m pip install --upgrade pip
py -3.12 -m pip install -e .
if ($LASTEXITCODE -ne 0) { throw "CodeAgent installation failed." }
py -3.12 -c "import tkinter; import codeagent.tk_gui; print('Native Tkinter desktop runtime is ready.')"
if ($LASTEXITCODE -ne 0) { throw "Tkinter is unavailable. Install the official python.org Windows Python distribution with Tcl/Tk support." }
Write-Host "Ready: no MSYS2, GTK4, or PyGObject required."
Write-Host "Launch with scripts\run_gui_windows.cmd"
