@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
set "SRC=%~dp0welfare"
set "HOST=LightsailUS"
set "REMOTE=~/us-ops/welfare"
set "WITH_ENV=0"
if /I "%~1"=="env" set "WITH_ENV=1"

if not exist "%SRC%\ui\server.py" (
  echo [ERR] 找不到 "%SRC%\ui\server.py"，请确认本 bat 与 welfare\ 同级。
  goto :end
)

echo ==== 1/4  远端备份 ====
ssh %HOST% "cd ~/us-ops && tar -czf ~/us-backups/welfare-predeploy.tar.gz welfare" || goto :err

if "%WITH_ENV%"=="1" (
  echo ==== 2/4  检查远端 providers.env ====
  set "HASKEY=0"
  for /f "delims=" %%i in ('ssh %HOST% "grep -cE ^[A-Z0-9_]+_API_KEY=.+ ~/us-ops/welfare/providers.env 2>/dev/null || true"') do set "HASKEY=%%i"
  if not "!HASKEY!"=="0" if not "%FORCE%"=="1" (
    echo [STOP] 远端 providers.env 已有 !HASKEY! 个非空 Key，拒绝覆盖。
    echo        确认要覆盖时：set FORCE=1 ^&^& deploy-welfare.bat env
    goto :end
  )
) else (
  echo ==== 2/4  跳过 providers.env（默认不覆盖服务器上的 Key） ====
)

echo ==== 3/4  上传 ====
scp -q "%SRC%\add-provider.sh" "%SRC%\build-routes.sh" "%SRC%\README.md" "%SRC%\checkin_plan.md" "%SRC%\failover_drill.md" "%SRC%\checkin.template.json" "%SRC%\console_meta.json" %HOST%:%REMOTE%/ || goto :err
scp -q "%SRC%\ui\server.py" "%SRC%\ui\index.html" %HOST%:%REMOTE%/ui/ || goto :err
if "%WITH_ENV%"=="1" scp -q "%SRC%\providers.env" %HOST%:%REMOTE%/ || goto :err

echo ==== 4/4  权限 / 换行 / 自检 ====
ssh %HOST% "cd ~/us-ops/welfare && sed -i 's/\r$//' add-provider.sh build-routes.sh ui/server.py && chmod 700 add-provider.sh build-routes.sh && chmod 600 *.json *.md providers.env ui/index.html && bash -n add-provider.sh && bash -n build-routes.sh && python3 -m py_compile ui/server.py && echo VERIFY_OK" || goto :err
ssh %HOST% "sudo -n docker exec magpie-us magpie groups"

echo.
echo [OK] 部署完成。控制台若开着，关掉 welfare-ui.bat 窗口重新双击即可用上新代码。
goto :end

:err
echo.
echo [FAIL] 部署中断。远端已备份到 ~/us-backups/welfare-predeploy.tar.gz

:end
if /I not "%~1"=="nopause" pause
