@echo off
setlocal
rem Offline tests only. No SSH, deployment, Docker, credentials or service commands.
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import sys; assert sys.version_info >= (3, 9)" >nul 2>nul
  if not errorlevel 1 (
    py -3 "%~dp0test_gateway.py"
    goto :done
  )
)
where python >nul 2>nul
if not errorlevel 1 (
  python -c "import sys; assert sys.version_info >= (3, 9)" >nul 2>nul
  if not errorlevel 1 (
    python "%~dp0test_gateway.py"
    goto :done
  )
)
where python3 >nul 2>nul
if not errorlevel 1 (
  python3 -c "import sys; assert sys.version_info >= (3, 9)" >nul 2>nul
  if not errorlevel 1 (
    python3 "%~dp0test_gateway.py"
    goto :done
  )
)
>&2 echo Python 3.9+ not found. Windows tests were not run.
exit /b 1
:done
set "RESULT=%ERRORLEVEL%"
exit /b %RESULT%
