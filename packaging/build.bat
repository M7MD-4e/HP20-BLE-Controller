@echo off
rem One-click build (just double-click): forwards to build.ps1, passing arguments through unchanged
setlocal
set SCRIPT=%~dp0build.ps1
where pwsh >nul 2>nul
if %errorlevel%==0 (
  pwsh -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%" %*
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%" %*
)
set RC=%errorlevel%
echo.
if not %RC%==0 echo Build failed (exit code %RC%); see the [FAIL] lines above.
if %RC%==0 echo Build succeeded.
pause
exit /b %RC%