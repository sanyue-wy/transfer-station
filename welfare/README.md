# ai-coding-welfare 接入目录

> 美国机 `~/us-ops/welfare/`（700）· 更新 2026-11-23

| 文件 | 权限 | 作用 |
|---|---|---|
| `providers.env` | 600 | 公益站 Key + Base URL。**只放这里**，不与 china-ccr / local-pc / MAGPIE_WEB_KEY 混写 |
| `add-provider.sh` | 700 | 按需接入：`--list` 看状态、`--all` 接入所有已填 Key、`<站点>` 接入单个 |
| `build-routes.sh` | 700 | 用真实 `provider/model` 建 `routing=order` 组：Claude / OpenAI / free-fallback；`--dry-run` 只看计划 |
| `models_discovered.txt` | 600 | 接入后自动记录的真实模型清单（`provider/model` 每行一个） |
| `checkin_plan.md` | 600 | 签到三分类 + 排障备忘 |
| `checkin.template.json` | 600 | 签到配置模板（实测通过后才合并进线上配置） |
| `failover_drill.md` | 600 | 故障切换演练步骤 |
| `ui/server.py` | 700 | 网页控制台 v2（Python stdlib，只绑 `127.0.0.1:3431`，12 个内网 JSON 接口） |
| `ui/index.html` | 600 | 控制台页面（青曜双主题；Key 不回显，只有 `hasKey`） |
| `console_meta.json` | 600 | 自定义站点与路由组元数据（成员编排、策略、标题） |
| `last_probe.json` | 600 | 最近一次 `us-status --check-upstreams --json` 结果（页面 KPI/巡检表复用） |
| `ui.token` | 600 | 控制台令牌；`welfare-ui.bat` 读取后带 `?t=` 打开 |
| `backups/`（在 `/opt/magpie-us/`） | root 600 | 每次改 Magpie 前的配置 tar 备份 |

## 网页控制台（本机一键开关）

双击本地 `welfare-ui.bat`：

- 不带参数 = 开/关切换；`on` / `off` / `status`。
- 开：SSH 隧道 `127.0.0.1:13431 → 127.0.0.1:3431` + 远端 `python3 ui/server.py`，自动开浏览器。
- 关：关隧道并结束远端控制台；Magpie 网关不受影响。
- 安全：控制台只绑美国机 `127.0.0.1`，不暴露 tailnet/公网；所有请求需 `ui.token`，Host 只接受 localhost；POST 只收 JSON；只执行固定脚本，站点/数字均校验。

### 控制台 v2 接口（全部要求 token；GET 带 `?t=` 可进首页）

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/state` | 站点（仅 `hasKey`）/路由组/脱敏/限额/KPI/上次巡检 |
| POST | `/api/sites` | 新增自定义站点（id 白名单校验；可带 Key） |
| POST | `/api/sites/<id>/save` | 改 Base URL / 名称 / 协议 / Key（Key 留空不改） |
| POST | `/api/sites/<id>/connect` | 调 `add-provider.sh <id>` 接入并刷新模型 |
| POST | `/api/sites/<id>/disconnect` | `magpie provider rm`，保留 `providers.env` 里的 Key |
| DELETE | `/api/sites/<id>/key` | 清空 Key + 断开 + 移出路由组成员 |
| DELETE | `/api/sites/<id>` | 删除自定义站点（内置站点不允许） |
| POST | `/api/routes/groups` | 新建自定义路由组（校验策略名） |
| DELETE | `/api/routes/groups/<id>` | 删除组元数据与 Magpie 组（不动站点 Key） |
| POST | `/api/routes/apply` | 按前端编排下发 `magpie group add ... routing=...` |
| POST | `/api/routes/drill` | 真实演练：禁用组首 Provider → 发极短请求 → 恢复 |
| POST | `/api/upstreams/probe` | 跑 `us-status --check-upstreams --json` 并落 `last_probe.json` |
| POST | `/api/security/limits` | 改 china-ccr 日限额/规则脱敏；`personalLocalModel=true` 直接 400 |

策略名以 Magpie 为准：`order / rotate / smart / drain / usage / pace / weight / manual`；前端传 `round-robin` 会自动映射为 `rotate` 并在输出里注明。

## 流程

```bash
# 1) 注册公益站，把真实 Key 填进 providers.env（chmod 600 不变）
# 2) 接入（空 Key 自动跳过，不会建空 Provider）
~/us-ops/welfare/add-provider.sh --all
# 3) 看模型是否拉到了
cat ~/us-ops/welfare/models_discovered.txt
# 4) 建组（先 dry-run 看顺序）
~/us-ops/welfare/build-routes.sh --dry-run
~/us-ops/welfare/build-routes.sh
# 5) 状态（含上游快照/探活）
us-status --check-upstreams
```

## 路由组约定

- 全部 `routing=order`：402 / 429 / 5xx / 连接失败才切换；**400 不切换**。
- **Claude**：agentrouter → anyrouter → docode（排除万家灯火、Claude Agent 官转）。
- **OpenAI**：wanjiadenghuo → omniai → agentrouter → anyrouter → primerelay → codexrelay → docode（纯 GPT，避免静默降级到国产 Flash）。
- **free-fallback**：只放 claudeagent 的 DeepSeek / GLM / MiniMax Flash，手动切换，不混入主组。

## 已知限制

- Magpie 0.1.4685 的 `provider add` 不支持从 stdin/环境变量读 Key。脚本用
  `docker exec -i` + 容器内 `sh -c 'read k …'` 避免 Key 出现在宿主机命令行；
  容器内 `magpie` 进程 argv 仍有极短可见窗口，属于当前版本残留风险。
- 2 GB 内存：不启动任何浏览器内核；Magpie 脱敏只开规则模式（本地模型模式关闭）。
- Base URL 以各站控制台为准；`providers.env` 里预填的是常见 OpenAI 兼容入口。
