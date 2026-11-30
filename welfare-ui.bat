@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
rem Local forwarding only; no remote command is supplied. Not run by local tests.
ssh -N -L 3431:127.0.0.1:3431 LightsailUS
set "RESULT=%ERRORLEVEL%"
endlocal & exit /b %RESULT%
