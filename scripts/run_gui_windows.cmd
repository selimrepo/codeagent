@echo off
setlocal
set "ROOT=%~dp0.."
if exist "%ROOT%\dist\CodeAgentDesktop.exe" (
  start "" "%ROOT%\dist\CodeAgentDesktop.exe"
  exit /b 0
)
if exist "%ROOT%\CodeAgentDesktop.exe" (
  start "" "%ROOT%\CodeAgentDesktop.exe"
  exit /b 0
)
where py >nul 2>nul
if errorlevel 1 (
  echo Standalone CodeAgentDesktop.exe was not found.
  echo Download the Windows standalone build artifact from the CodeAgent GitHub Actions workflow.
  pause
  exit /b 1
)
cd /d "%ROOT%"
py -3.12 -m pip install -e .
if errorlevel 1 exit /b %errorlevel%
py -3.12 -m codeagent.desktop
