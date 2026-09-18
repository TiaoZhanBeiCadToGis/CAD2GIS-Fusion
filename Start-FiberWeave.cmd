@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-FiberWeave.ps1" %*
set "FIBERWEAVE_EXIT=%ERRORLEVEL%"
if not "%FIBERWEAVE_EXIT%"=="0" (
    echo Startup failed. See project\data\temp\web-runtime\launcher-error.log
    pause
)
exit /b %FIBERWEAVE_EXIT%
