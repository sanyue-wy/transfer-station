# Transfer Station Agent 群执行提示词（v3 · 终版）

> 适用仓库：`sanyue-wy/transfer-station`（AWS Lightsail `us-east-2` 2 GB 内存，`~/us-ops/welfare/`，Magpie `0.1.4685` 端口 `3425`，控制台默认端口 `127.0.0.1:3431`）
> 使用方式：在本地仓库根目录交给支持子 Agent / 多 Agent 协作的编程 Agent（Claude Code / Codex / Cursor Agent）。严格按「阶段一 → 人工确认 → 阶段二」两阶段执行，阶段一完成后必须停下等待人工审核。

## 一、Agent 群协作编排（总计 ≤ 4 个 Agent）

请采用 1 主控 + 3 子 Agent（共 4 个，严禁超过 4 个） 的协作模式，按文件归属互斥原则并行推进，避免并发写冲突：

| 角色 | 职责与独占文件范围 | 参与阶段 |
| :--- | :--- | :--- |
| 主控 Agent（Orchestrator） | 统揽上下文、先读后改、派发并审查子 Agent 产出、裁决接口契约、执行阶段门禁停顿与最终汇报 | 阶段一、阶段二 |
| 子 Agent A · 后端工程师 | 负责 `welfare/ui/checkin_manager.py`（新增）与 `welfare/ui/server.py`（环境变量桩、共享 `clean()`、依赖注入、签到路由挂载） | 阶段一 |
| 子 Agent B · 部署脚本工程师 | 负责 `deploy-welfare.bat`（补齐模块上传与真实 `import` 检查、`meta` 开关与 diff、双百分号时间戳备份）与 `.gitignore` | 阶段一 |
| 子 Agent C · 前端与测试工程师 | 阶段一负责编写并执行临时目录自动化自检（含随机端口 mock origin）；阶段二负责重构 `welfare/ui/index.html`、全量本地自检与远端临时端口验证 | 阶段一（待 A/B 完成后）、阶段二 |

> 并行规则：阶段一中，主控读完关键文件后，并行派发子 Agent A 与子 Agent B；待 A、B 全部完成并经主控核对接口一致后，派发子 Agent C 执行阶段一全量自检，随后停下等待人工确认。

## 二、核心目标

1. 阶段一（后端签到模块 + 部署脚本加固 + 后端自检）：
   - 新增零依赖 Python 3 模块 `welfare/ui/checkin_manager.py`，通过依赖注入接入 `welfare/ui/server.py`。
   - 升级 `deploy-welfare.bat` 与 `.gitignore`，确保新模块被正确部署校验、线上运行时配置不被覆盖、备份带时间戳留 5 份。
   - 通过 `WELFARE_DIR` 与 `WELFARE_MAGPIE_STUB=1` 在 Windows 本地临时目录跑通全部后端自检。
2. 阶段二（中转站控制台前端改版 + 独立签到管理页 + 远端上线验证）：
   - 严格保留原前端配色：完整沿用 `welfare/ui/index.html` 的浅青白（默认浅色）与「青曜深色」双主题 CSS 变量及径向渐变背景。
   - 中转站格局重构：参考 Sub2API / AgentRouter Console（New API 风格），改为左侧可折叠侧边栏 + 顶部状态栏 + 主内容工作区，包含 6 个视图：
     1. 控制台概览：KPI 卡片（公益站接入、路由组、上游在线、今日签到进度、`china-ccr` 日限额）+ 渠道运行状态 + 今日签到快捷打卡 + 路由组摘要。
     2. 公益站渠道：筛选/搜索、协议/Key/Base URL/Magpie/模型数表格、`+ 添加站点`、右侧配置抽屉、接入/断开/清 Key/删自定义站、脱敏命令输出台。
     3. 路由组管理：路由组卡片（`order` 顺序切换）、成员列表、`+ 新建路由组`、单组/全部应用到 Magpie、故障切换演练。
     4. 上游巡检：触发 `POST /api/upstreams/probe`、最近巡检时间、各站点在线状态/HTTP/耗时表与原始输出。
     5. 签到管理（独立页面）：KPI 卡片、2 GB 内存红线提示、筛选与搜索、站点签到表（官网直达外链、签到模式徽章、登录方式与接口路径、今日签到状态与连续天数、纯 HTTP 实测弹窗、人工打卡弹窗、右侧配置抽屉）、`+ 新增签到站点`、`/opt/newapi-checkin/PROVIDERS.json` 白名单导出预览与备份命令、无每日签到站点清单、脱敏签到执行日志。
     6. 安全与限额：`china-ccr` 日限额与进度条、规则脱敏开关、`personalLocalModel` 2 GB 拦截提示、访问安全边界说明。
   - 通过全量本地自检后，部署到 AWS Lightsail 并在独立临时端口完成无侵入验证。

## 三、硬性约束与安全红线（严禁违反）

1. 零第三方依赖：
   - 后端仅允许使用 Python 3 标准库，禁止引入任何第三方包。
   - 前端保持单文件 `welfare/ui/index.html`（原生 HTML5 + CSS3 + Vanilla JS），禁止引入 Node.js / Vite / React / Vue / Tailwind 构建链。
2. 2 GB 内存红线：
   - 严禁安装或调用 Chrome / Chromium / Playwright / Camoufox / Selenium 等浏览器内核。
   - 签到仅做纯 HTTP 请求（`urllib.request`，超时 15s）；保留 `POST /api/security/limits` 对 `personalLocalModel=true` 的 `400` 拒绝保护。
3. 兼容口径与 Token 注入：
   - 未设置 `WELFARE_DIR` / `WELFARE_MAGPIE_STUB` 时，现有路由（`/api/state`、`/api/sites/*`、`/api/routes/*`、`/api/upstreams/probe`、`/api/security/limits`）的状态码、响应字段、文件路径与命令调用保持不变（扩展脱敏与新增路由不属于破坏）。
   - 保持仅监听 `127.0.0.1`、`Host` 防 DNS 重绑定校验、`ui.token` 鉴权、写请求 `Content-Type: application/json` 与 `1 MiB` 上限、以及 `.tmp` + `0600` + `os.replace()` 原子写入。
   - 保留 `__TOKEN__` 注入机制：`welfare/ui/index.html` 必须继续使用 `__TOKEN__` 占位符由 `server.py` 注入（且 `/` 保持原有鉴权），禁止移除原占位符逻辑。
4. 禁止循环导入与死锁：
   - `server.py` 以 `__main__` 运行，`checkin_manager.py` 严禁 `import server`（否则会加载两份 `server` 模块与全局锁）。
   - 由 `server.py` 启动时调用 `checkin_manager.init(base_dir=WELFARE, clean=clean, id_re=ID_RE)` 注入依赖。
   - 签到文件读写使用 `checkin_manager` 自己的 `threading.Lock`，不得在持有 `server.LOCK` 时调用会再次加锁的函数。
5. 共享脱敏与 Cookie 零落盘：
   - 将 `Cookie`、`session=`、`Authorization`、`Bearer`、`New-Api-User` 值的脱敏规则统一加入 `server.py` 的共享 `clean()`，新模块通过注入复用。
   - HTTP 实测传入的 Cookie 仅在当次请求内存中使用，严禁落盘、严禁打印到终端或日志。
6. 本地完整桩覆盖（Windows 无 bash 可测）：
   - 支持环境变量 `WELFARE_DIR` 覆盖工程目录（默认 `~/us-ops/welfare`）。
   - `WELFARE_MAGPIE_STUB=1` 时，在 `run()` 层拦截所有 `sudo` / `docker` / `bash` / `status.sh` / `add-provider.sh` 调用，并将对 `GATEWAY`（`127.0.0.1:3425`）的 HTTP 探测替换为固定桩结果。
   - 自检脚本只能在系统临时目录（`tempfile`）运行，严禁在 `~/us-ops` 或用户主目录生成 `ui.token`；自检严禁访问任何真实公益站。
7. 部署脚本防断服、防覆盖、防语法坑：
   - `deploy-welfare.bat` 的 `scp` 清单加入 `welfare/ui/checkin_manager.py`；远端 `sed` 去 CRLF、`python3 -m py_compile` 均须覆盖它；并追加 `cd ~/us-ops/welfare/ui && python3 -c "import checkin_manager, server"` 做真实导入检查，失败不得输出 `VERIFY_OK`。
   - `.bat` 中所有 `date` 格式串必须写作 `%%Y%%m%%d-%%H%%M%%S`（双百分号，防止被 cmd 吃掉）。
   - 远端备份改为 `~/us-backups/welfare-predeploy-%%Y%%m%%d-%%H%%M%%S.tar.gz`，保留最近 5 份固定使用：`ls -1t ~/us-backups/welfare-predeploy-*.tar.gz | tail -n +6 | xargs -r rm --`。
   - `checkin.template.json` 与 `console_meta.json` 移出默认上传清单，改为 `deploy-welfare.bat meta` 显式上传；上传前先拉回远端版本到 `welfare/_remote_snapshot/`（加入 `.gitignore`），在 Windows 下用 `fc /b` 或 Python 比较差异——有差异则停止并提示，仅在 `set FORCE=1 && deploy-welfare.bat meta` 时允许覆盖。
   - `checkin_state.json` 永不上传，加入 `.gitignore`；默认不上传 `providers.env`。
8. 远端无侵入验证（绝不触碰 3431）：
   - 控制台由本地 `welfare-ui.bat` 按需拉起，远端无 `systemd`。为避免复用旧进程误测旧代码或误杀正在使用的控制台，验证严禁触碰 3431。
   - 在同一条 `ssh` 命令内（Windows cmd 使用双引号）使用独立临时端口 `127.0.0.1:3439`（若被占用顺延 `3440–3449`）：
     `cd ~/us-ops/welfare && nohup python3 ui/server.py --listen 127.0.0.1:3439 >/tmp/welfare-verify.log 2>&1 & PID=$!; sleep 2;` → 用 `curl -s -o /dev/null -w '%{http_code}' -H "X-Welfare-Token: $(cat ui.token)"`（严禁使用 `?t=`）分别请求 `/api/state` 与 `/api/checkin/state` → 最后 `kill $PID` 并删除 `/tmp/welfare-verify.log`。
   - 汇报中严禁打印任何 token 明文；验证通过后提醒用户：若 3431 上有正在运行的旧控制台，需关闭 `welfare-ui.bat` 窗口重开才会加载新代码。
9. Windows 命令兼容：
   - `ssh` 远端命令使用双引号（如 `ssh LightsailUS "echo ok"`）；本地 Python 依次尝试 `py -3`、`python`、`python3`。

## 四、签到模块精确规范

1. 固定 `checkin_kind` 枚举：`http_pending_test` / `http_enabled` / `manual_only` / `none`。
   - 纯 HTTP 实测成功：仅返回「建议改为 `http_enabled`」；
   - 命中 JS 挑战（`var arg1=`、`CF_APP_WAF`、`AC_Opt`、`Just a moment` 等）、`3xx` 重定向或 `401/403`：仅返回「建议改为 `manual_only`」；
   - 实测接口严禁自动改写 `checkin.template.json`，状态流转统一由用户在抽屉中保存。
2. `POST /api/checkin/<id>/test` 安全规范：
   - 请求体仅接受 `cookie`、`apiUser`、`dryRun`；`origin` 与路径一律只取已保存配置（防 SSRF）。
   - `dryRun` 缺省视为 `true`（仅请求 `user_info_path`，绝不打 `check_in_path`）；仅显式 `false` 才请求 `check_in_path`。
   - `urllib` 禁用重定向（自定义 `HTTPRedirectHandler` 返回 `None`），防止 Cookie 被转发到其他域名；`3xx` 诊断为「可能未登录 / 建议 `manual_only`」。
3. 日期与连续天数（UTC+8）：
   - 「今日」与连续天数统一按 `datetime.timezone(datetime.timedelta(hours=8))` 计算（不使用 `zoneinfo`，避免 Windows 缺少 `tzdata`）。
   - 同日重复打卡幂等（不重复累加连续天数）；断签一天以上连续天数重置为 `1`。
4. `no_daily_checkin` 伪条目与渠道映射：
   - 解析为独立 `noDailyCheckin` 列表，不出现在签到表；对其发起 `save` / `manual` / `test` / `DELETE` 一律返回 `400`。
   - 站点 ID 校验复用注入的 `ID_RE`（`^[a-z0-9][a-z0-9_-]{1,31}$`）；在 `checkin_manager.py` 中维护签到 ID 与渠道 ID 映射（如 `codex-relay` ↔ `codexrelay`）。
5. `PROVIDERS.json` 导出白名单：
   - 仅导出 `checkin_kind == "http_enabled"` 且 `enabled == true` 的站点；
   - 仅保留白名单字段：`origin`、`login_path`、`status_path`、`check_in_path`、`check_in_status`、`user_info_path`、`aliyun_captcha`、`bypass_method`；其余全部剔除；
   - 备份命令固定给出：`sudo -n cp /opt/newapi-checkin/PROVIDERS.json /opt/newapi-checkin/PROVIDERS.json.bak.$(date -u +%Y%m%d-%H%M%S)`。

## 五、必须保留的原工程配色变量

- 浅色主题（`:root`，默认）：
  `--bg:#eef8f7; --bg2:#e1f2f0; --panel:#ffffff; --panel2:#f5fcfb; --ink:#0c2a2c; --muted:#5a7b7d; --line:#cfe9e6; --accent:#0f9e99; --accent2:#18b7b0; --accent-ink:#ffffff; --ok:#12805c; --warn:#a86500; --bad:#b3261e; --info:#2563a8; --shadow:0 10px 30px rgba(6,60,60,.08); --radius:14px;`
- 青曜深色主题（`html[data-theme="dark"]`）：
  `--bg:#05171a; --bg2:#071f23; --panel:#0a2428; --panel2:#0e2d31; --ink:#e6fbf8; --muted:#8fb3b3; --line:#173f43; --accent:#2fe3d0; --accent2:#22c3bd; --accent-ink:#04211f; --ok:#5ee0a8; --warn:#f3b45b; --bad:#ff8b80; --info:#8cc2ff; --shadow:0 10px 30px rgba(0,0,0,.35);`
- 背景渐变：在 `--bg` 之上叠加 `color-mix(in srgb, var(--accent) 16%, transparent)` 与 `color-mix(in srgb, var(--accent2) 12%, transparent)` 的径向渐变。

## 六、分阶段执行清单

### 阶段一：后端 + 部署脚本 + 后端自检（完成后必须停下等待人工确认）

1. 主控摸底：读取 `welfare/ui/server.py`、`welfare/ui/index.html`、`welfare/checkin.template.json`、`welfare/checkin_plan.md`、`welfare/console_meta.json`、`deploy-welfare.bat`、`本地编辑与远程部署.md` 与 `.gitignore`，确认全部接口细节后下发并行任务。
2. 并行执行：
   - 子 Agent A（后端）：改造 `welfare/ui/server.py`（`WELFARE_DIR`、`WELFARE_MAGPIE_STUB=1` 全链路桩、共享 `clean()`、`checkin_manager.init(...)` 注入、路由挂载）并新建 `welfare/ui/checkin_manager.py`（实现 `GET /api/checkin/state`、`GET /api/checkin/export`、`POST /api/checkin/sites`、`POST /api/checkin/<id>/{save,manual,test}`、`DELETE /api/checkin/<id>`）。
   - 子 Agent B（部署）：按第三、7 节升级 `deploy-welfare.bat` 与 `.gitignore`。
3. 子 Agent C（阶段一自检）：在临时目录以 `WELFARE_DIR=<tmp> WELFARE_MAGPIE_STUB=1` 启动 `server.py`，并用标准库 `http.server` 在随机端口起本地 mock origin（禁止访问真实公益站），断言通过后清理临时目录：
   - `py_compile` 与 `import checkin_manager, server` 通过，无循环导入；
   - 无 token 访问 `/api/state`、`/api/checkin/state` 返回 `401`；
   - `no_daily_checkin` 出现在 `noDailyCheckin` 且 `save`/`manual`/`test`/`DELETE` 返回 `400`；
   - 人工打卡（含 UTC+8 同日幂等与断签归 1）、增删改站点、白名单导出 `PROVIDERS.json`、共享 `clean()` 脱敏、`personalLocalModel=true` 返回 `400`；
   - mock origin 记录请求路径，断言 `dryRun` 缺省/`true` 从未打 `check_in_path`，并覆盖 JS 挑战、401、302（不跟随重定向）三种诊断。
4. 阶段一门禁：主控汇总改动文件与全部自检实测输出后立即停下，等待我审核确认再进入阶段二。

### 阶段二：前端改版 + 全量自检 + 云服务器部署验证（需阶段一确认后执行）

1. 子 Agent C（前端改版与本地全量自检）：
   - 重构 `welfare/ui/index.html`（保留原双主题配色变量、`__TOKEN__` 注入、原有抽屉/命令输出台，升级为 6 视图侧边栏中转站格局 + 独立签到管理页）。
   - 重跑阶段一全部接口自检，并追加断言：`/` 返回的 HTML 中 `__TOKEN__` 已被替换（源码保留原占位符逻辑）、包含全部原浅色/青曜深色变量及 6 个视图容器。
2. 主控 + 子 Agent B/C（部署与远端无侵入验证）：
   - 执行 `ssh LightsailUS "echo ok"`；若连通，运行 `deploy-welfare.bat`（不传 `env`、不传 `meta`），确认远端真实 `import` 检查输出 `VERIFY_OK`。
   - 按第三、8 节在远端独立临时端口 `3439`（不碰 `3431`）完成 `curl` 200 验证并清理临时 PID 与日志。若无法直连 Lightsail，列出我手动执行的部署与验证命令。
3. 最终交付汇报：输出修改/新增文件清单、本地与远端各项自检真实结果、基于最新带时间戳备份包的回滚命令，并提醒重开 `welfare-ui.bat` 以加载新版控制台。
