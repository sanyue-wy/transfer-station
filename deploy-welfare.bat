@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
rem Thin launcher only. All logic and blocking gates live in deploy-welfare.sh.
set "BASH_EXE="
if exist "%ProgramFiles%\Git\bin\bash.exe" set "BASH_EXE=%ProgramFiles%\Git\bin\bash.exe"
if not defined BASH_EXE if exist "%ProgramFiles(x86)%\Git\bin\bash.exe" set "BASH_EXE=%ProgramFiles(x86)%\Git\bin\bash.exe"
if not defined BASH_EXE if exist "%LocalAppData%\Programs\Git\bin\bash.exe" set "BASH_EXE=%LocalAppData%\Programs\Git\bin\bash.exe"
if defined BASH_EXE goto :git_bash
where wsl.exe >nul 2>nul
if not errorlevel 1 goto :wsl
>&2 echo Git Bash or WSL is required. Nothing was run.
exit /b 1

:git_bash
pushd "%~dp0" || exit /b 1
"%BASH_EXE%" ./deploy-welfare.sh %*
set "RESULT=%ERRORLEVEL%"
popd
endlocal & exit /b %RESULT%

:wsl
pushd "%~dp0" || exit /b 1
wsl.exe --exec bash ./deploy-welfare.sh %*
set "RESULT=%ERRORLEVEL%"
popd
endlocal & exit /b %RESULT%
