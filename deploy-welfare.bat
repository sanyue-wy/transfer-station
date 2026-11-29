@echo off
chcp 65001 >nul
setlocal EnableExtensions DisableDelayedExpansion
set "SRC=%~dp0welfare"
set "HOST=LightsailUS"
set "REMOTE=~/us-ops/welfare"
set "SNAPSHOT=%SRC%\_remote_snapshot"
set "WITH_ENV=0"
set "WITH_META=0"
set "NO_PAUSE=0"
set "BACKUP_OK=0"
set "EXIT_CODE=1"

:parse_args
if "%~1"=="" goto :args_done
if /I "%~1"=="env" goto :arg_env
if /I "%~1"=="meta" goto :arg_meta
if /I "%~1"=="nopause" goto :arg_nopause
echo [ERR] 未知参数 "%~1"。用法：deploy-welfare.bat [env] [meta] [nopause]
goto :err

:arg_env
set "WITH_ENV=1"
shift
goto :parse_args

:arg_meta
set "WITH_META=1"
shift
goto :parse_args

:arg_nopause
set "NO_PAUSE=1"
shift
goto :parse_args

:args_done
for %%F in ("%SRC%\add-provider.sh" "%SRC%\build-routes.sh" "%SRC%\README.md" "%SRC%\checkin_plan.md" "%SRC%\failover_drill.md" "%SRC%\ui\server.py" "%SRC%\ui\checkin_manager.py" "%SRC%\ui\index.html") do (
  if not exist "%%~F" (
    echo [ERR] 找不到 "%%~F"，请确认本 bat 与完整的 welfare\ 同级。
    goto :err
  )
)
if "%WITH_ENV%"=="1" if not exist "%SRC%\providers.env" (
  echo [ERR] 找不到本地 providers.env，停止 env 部署。
  goto :err
)
if "%WITH_META%"=="1" (
  for %%F in ("%SRC%\checkin.template.json" "%SRC%\console_meta.json") do (
    if not exist "%%~F" (
      echo [ERR] 找不到 "%%~F"，停止 meta 部署。
      goto :err
    )
  )
)

echo ==== 1/4  远端时间戳备份 ====
ssh %HOST% "umask 077 && mkdir -p ~/us-backups && cd ~/us-ops && backup=~/us-backups/welfare-predeploy-$(date -u +%%Y%%m%%d-%%H%%M%%S).tar.gz && echo BACKUP_PATH: $backup && test ! -e $backup && tar -czf $backup welfare" || goto :err
set "BACKUP_OK=1"
echo [INFO] 旧备份全部保留，需人工确认后处理，不自动清理。

echo ==== 2/4  运行时配置保护 ====
if "%WITH_ENV%"=="1" (
  call :check_env || goto :err
) else (
  echo [SKIP] providers.env 默认不上传，不覆盖服务器上的 Key。
)
if "%WITH_META%"=="1" (
  call :check_meta || goto :err
) else (
  echo [SKIP] checkin.template.json / console_meta.json 仅在 meta 模式上传。
)

echo ==== 3/4  上传 ====
ssh %HOST% "mkdir -p ~/us-ops/welfare/ui" || goto :err
scp -q "%SRC%\add-provider.sh" "%SRC%\build-routes.sh" "%SRC%\README.md" "%SRC%\checkin_plan.md" "%SRC%\failover_drill.md" %HOST%:%REMOTE%/ || goto :err
scp -q "%SRC%\ui\server.py" "%SRC%\ui\checkin_manager.py" "%SRC%\ui\index.html" %HOST%:%REMOTE%/ui/ || goto :err
if "%WITH_ENV%"=="1" (
  scp -q "%SRC%\providers.env" %HOST%:%REMOTE%/ || goto :err
)
if "%WITH_META%"=="1" (
  scp -q "%SRC%\checkin.template.json" "%SRC%\console_meta.json" %HOST%:%REMOTE%/ || goto :err
)

echo ==== 4/4  权限 / 换行 / 语法与真实导入检查 ====
ssh %HOST% "cd ~/us-ops/welfare && sed -i 's/\r$//' add-provider.sh build-routes.sh ui/server.py ui/checkin_manager.py && chmod 700 add-provider.sh build-routes.sh && chmod 600 ui/server.py ui/checkin_manager.py ui/index.html && find . -maxdepth 1 -type f \( -name '*.json' -o -name '*.md' -o -name providers.env \) -exec chmod 600 -- {} + && bash -n add-provider.sh && bash -n build-routes.sh && python3 -m py_compile ui/server.py ui/checkin_manager.py && sudo -n docker exec magpie-us magpie groups && cd ~/us-ops/welfare/ui && python3 -c 'import checkin_manager, server' && echo VERIFY_OK" || goto :err

echo.
echo [OK] 部署完成。控制台若开着，关掉 welfare-ui.bat 窗口重新双击即可用上新代码。
set "EXIT_CODE=0"
goto :end

:check_env
rem Exit 20 means keys exist; every other nonzero SSH result is a read failure.
ssh %HOST% "grep -qE '^[A-Z0-9_]+_API_KEY=.+' ~/us-ops/welfare/providers.env; result=$?; if [ $result -eq 0 ]; then exit 20; elif [ $result -eq 1 ]; then exit 0; else exit 21; fi"
set "ENV_STATUS=%ERRORLEVEL%"
if "%ENV_STATUS%"=="0" exit /b 0
if not "%ENV_STATUS%"=="20" (
  echo [ERR] 无法读取或检查远端 providers.env，FORCE 不能绕过此错误。
  exit /b 1
)
if not "%FORCE%"=="1" (
  echo [STOP] 远端 providers.env 已有非空 Key，拒绝覆盖。
  echo        确认要覆盖时：set "FORCE=1" ^&^& deploy-welfare.bat env
  exit /b 1
)
echo [WARN] FORCE=1，允许覆盖远端 providers.env 中已有的 Key。
exit /b 0

:check_meta
rem Distinguish missing remote files from SSH failures before fetching snapshots.
ssh %HOST% "if [ ! -f ~/us-ops/welfare/checkin.template.json ] || [ ! -f ~/us-ops/welfare/console_meta.json ]; then echo META_MISSING_OR_NOT_FILE; exit 20; fi; if [ ! -r ~/us-ops/welfare/checkin.template.json ] || [ ! -r ~/us-ops/welfare/console_meta.json ]; then echo META_UNREADABLE; exit 21; fi; exit 0"
set "META_STATUS=%ERRORLEVEL%"
if "%META_STATUS%"=="20" (
  echo [STOP] 远端元数据缺失或不是普通文件，需人工核对；不会用本地文件补齐。
  exit /b 1
)
if not "%META_STATUS%"=="0" (
  echo [ERR] 远端元数据读取检查失败，可能为 SSH 或权限错误；FORCE 不能绕过。
  exit /b 1
)
if not exist "%SNAPSHOT%\" (
  mkdir "%SNAPSHOT%" || exit /b 1
)
scp -q %HOST%:%REMOTE%/checkin.template.json "%SNAPSHOT%\checkin.template.json" || (
  echo [ERR] 拉取 checkin.template.json 快照失败，尚未比较或上传，FORCE 不能绕过。
  exit /b 1
)
scp -q %HOST%:%REMOTE%/console_meta.json "%SNAPSHOT%\console_meta.json" || (
  echo [ERR] 拉取 console_meta.json 快照失败，尚未比较或上传，FORCE 不能绕过。
  exit /b 1
)
call :compare_meta checkin.template.json || exit /b 1
call :compare_meta console_meta.json || exit /b 1
exit /b 0

:compare_meta
rem Keep file contents out of logs; fc returns 0=same, 1=different, 2=error.
fc /b "%SRC%\%~1" "%SNAPSHOT%\%~1" >nul 2>&1
set "COMPARE_STATUS=%ERRORLEVEL%"
if "%COMPARE_STATUS%"=="0" exit /b 0
if not "%COMPARE_STATUS%"=="1" (
  echo [ERR] 无法比较 "%~1"，FORCE 不能绕过比较错误。
  exit /b 1
)
echo [DIFF] "%~1" 与远端快照内容不同，不显示文件内容。
if not "%FORCE%"=="1" (
  echo [STOP] 已停止上传。请核对 welfare\_remote_snapshot\ 中的远端快照。
  echo        确认要覆盖时：set "FORCE=1" ^&^& deploy-welfare.bat meta
  exit /b 1
)
echo [WARN] FORCE=1，允许覆盖 "%~1" 的内容差异。
exit /b 0

:err
set "EXIT_CODE=1"
echo.
echo [FAIL] 部署中断，返回非零退出码。不会自动回滚、重启或终止进程。
if "%BACKUP_OK%"=="1" echo [INFO] 备份位置见上方 BACKUP_PATH，亦可在 ~/us-backups/ 查找 welfare-predeploy-*.tar.gz；请人工核对旧备份。

:end
if "%NO_PAUSE%"=="0" pause
endlocal & exit /b %EXIT_CODE%
