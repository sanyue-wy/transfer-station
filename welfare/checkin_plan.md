# ai-coding-welfare 签到计划（美国机）

> 更新：2026-11-23 · 目录：`~/us-ops/welfare/` · 模板：`checkin.template.json`（600）
>
> 原则：不硬怼浏览器；不启动 Chrome / Playwright / Camoufox（2 GB 机器红线）。
> 纯 HTTP 失败就标 `manual_only`，网页签到允许本地浏览器完成。

## 1. 先实测纯 HTTP，失效即 manual_only

| 站点 | 现状 | 待办 |
|---|---|---|
| AgentRouter | `http_pending_test` | 用真实账号抓 session cookie 实测 `/api/user/checkin`。cookie 一旦失效直接改 `manual_only` 并汇报，不折腾浏览器。 |
| Prime Relay | `http_pending_test` | 接口无公开资料，先实测；不支持纯 HTTP 即 `manual_only`。 |

> 目前 `providers.env` 里没有 Key，无法实测；结论留待有账号后再落。
> 实测通过前，模板里两站都是 `enabled=false`，不得合并进线上 `PROVIDERS.json`。

## 2. 明确人工 / 不走 HTTP 自动签到

| 站点 | 原因 | 做法 |
|---|---|---|
| AnyRouter | 整站挂 `var arg1=...` JS 人机挑战；签到后需退出重登刷新额度 | 本地浏览器人工签到 |
| 万家灯火 | 需充值 ¥10 后在 QQ 群发「签到」，无 HTTP 接口 | 人工 / 不签到 |

## 3. 无每日签到（不进签到配置）

DoCode、OmniAI、Happy Code、Codex Relay、Matrix、Claude Agent、星驰管家。

## 4. 排障备忘

1. **400 不会触发 `routing=order` 自动切换**（客户端错误，不是上游故障）。
   例：AgentRouter 对非中/英/法/德/俄内容返回 400 直接失败。排障时不要误判成
   “故障切换失效”；真正会切换的是 402 / 429 / 5xx / 连接失败。
2. 签到失败先分清是 **cookie 过期**、**JS 挑战** 还是 **接口变更**；前两者直接
   `manual_only`，不要为了签到在 2 GB 机器上装浏览器内核。
3. 签到成功与否不要打印 Cookie/密码；`ACCOUNTS` 只放
   `/opt/newapi-checkin/.env`（600）。
4. 合并线上配置前先备份：
   `sudo -n cp /opt/newapi-checkin/PROVIDERS.json /opt/newapi-checkin/PROVIDERS.json.bak.$(date -u +%Y%m%d-%H%M%S)`。

## 5. 与 Magpie 的关系

签到是“额度维护”，与 Magpie Provider 解耦：签到拿额度，Provider 只负责调用。
AnyRouter 这类签到后要重登的站点，重登后如 Key 未变则 Magpie 不用动；若 Key
轮换，用 `magpie provider key <id> <key>` 或重填 `providers.env` 后再跑
`add-provider.sh`（已存在会跳过，需手动更新）。
