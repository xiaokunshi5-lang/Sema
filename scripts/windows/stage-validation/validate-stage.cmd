@echo off
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
rem Use the modules shipped with the Windows PowerShell version launched below.
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules"
set "SCRIPT_DIR=%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%validate-stage.ps1" %*
set "RC=%ERRORLEVEL%"
endlocal & exit /b %RC%
