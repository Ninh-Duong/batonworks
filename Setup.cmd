@echo off
rem Double-click to set up batonworks step by step (scripts\setup.ps1). Safe to run again.
rem Exit code: 0 when every step is OK or WARN, 1 when a step FAILED.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup.ps1"
set "setup_exit=%ERRORLEVEL%"
echo.
pause
exit /b %setup_exit%
