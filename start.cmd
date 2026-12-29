@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%ROOT%start.ps1" -Detach %*
if errorlevel 1 (
  echo.
  echo Source launch failed. See the message above.
  if not defined UMA_NO_PAUSE pause
)
endlocal
