# 阶段一：本地纯池化网关契约

本契约先于代码落盘。起点 `1a6681d`，分支 `feat/remote-pool-gateway`。本次仅本地后端、标准库测试、未安装的 service 定义与文档；不修改前端或 `deploy-welfare.bat`。旧签到视图暂不可用，当前产物不适合上线。

## 门禁与 CLI 证据

- 远端 CLI、配置/输出格式、Windows CMD、远端端口与无 tty 服务验收均未满足；没有执行 SSH、部署、归档或重启。
- `tests/fixtures/local-*` 如有内容，只来自本机已安装 Magpie 0.1.4651 的只读 help/源码，不是远端 0.1.4685 的采样。STUB 测试只能证明本地控制流，不能证明生产 CLI 能力。
- 生产三协议同步/upsert 与网关密钥能力**尚未实现**，非 STUB 返回 `503 {"error":"生产 CLI 能力尚未核实；当前操作仅支持本地 STUB 验证"}`；不是只缺验收。真实语法、输出、协议证据未获得前不猜测执行。旧 OpenAI `sites/<id>/connect` 保留原 add-provider.sh 路径，但它不支持协议及已有 provider 的 key/url 更新，不用于 sync；anthropic/gemini connect 仍 503。该兼容路径仅以 mock 子进程回归，未操作真实 CLI。
- 部署脚本改造、运行时文件上传移除、备份/归档/自动重启与隧道入口均待用户授权；本文不提供可执行替代部署命令。

## 通用规则

- 仅监听回环。Host 非回环 `403`。所有 API 需 token；缺失/错误 `401`。首页保持鉴权与 `__TOKEN__` 注入。
- 既有 API 兼容 header/Bearer/query；**sync 仅接受 `X-Welfare-Token`**（Bearer/query 无效）。POST 需 JSON Content-Type，否则 `415`；非对象/无效 JSON `400`，最大 1 MiB。未知路径 `404`，包括全部已删除 `/api/checkin/*`。
- 错误为 `{"error":string}`；成功通常 `200`。校验 `400`、不存在 `404`、冲突 `409`、主线路密钥写入 `403`、未核实能力 `503`。任何错误均不回显密钥、原始 CLI 输出或异常请求内容。
- `id` 为 `^[a-z0-9][a-z0-9_-]{1,31}$`。沿用历史 env 映射（`-`/`_` 都变 `_`），但冲突 ID 返回 `409`，不覆盖既有 ID；不擅自迁移历史凭据。
- env/meta/managed 各自读改写完整使用同一个非重入 LOCK；`_unlocked` helper 不自行加锁。单文件写入为 0600 临时文件原子替换。**env/meta 多文件更新不是磁盘故障事务**，中途 I/O 失败可能部分落盘，需要人工核对；不能把线程锁或原子替换当成跨文件事务。旧 meta 未知字段保留但不解释。
- 旧 `/api/security/limits` 数值类型/NaN 校验和校验前副作用属于继承问题，本轮不扩范围修复，不以新密钥 API 的严格校验覆盖其风险。

## 渠道

`POST /api/channels/sync` 请求：

```json
{"id":"channel-id","name":"Name","baseUrl":"https://api.example.com/v1","apiKey":"secret-value","proto":"openai","models":["model-a"],"connect":true}
```

- proto 仅 `openai|anthropic|gemini`，connect 必须 boolean，models 必须字符串数组；幂等更新 key/url/proto/models/connect，包括预设 ID。
- 预设站可省略 baseUrl/models，沿用已存值/默认值；新站需要完整配置。apiKey 为空表示清 key，connect=true 必须有有效 key。
- `200 {"channel":{"id":string,"name":string,"baseUrl":string,"proto":string,"models":string[],"hasKey":boolean,"connected":boolean}}`，不返回 apiKey。
- `POST /api/channels/probe` 请求 `{baseUrl,apiKey,proto}`，返回 `200 {"models":string[]}`。旧 `POST /api/sites/<id>/probe` 读取已存配置，可用同名字段覆盖。
- openai 探测 `<baseUrl>/models` + Authorization Bearer；anthropic 同路径 + x-api-key 与 anthropic-version=2023-06-01；gemini 去掉末尾 `/v1beta`（若有）后 `/v1beta/models` + x-goog-api-key。
- 所有渠道 URL（包括旧 sites add/save/connect）仅 HTTPS，无用户信息、query、fragment；DNS 全部 IP 必须 global，解析失败/任一非 global 返回 `400`。探测禁代理、禁重定向、超时 10 秒、最大响应 1 MiB；响应失败 `502`，错误不含密钥。DNS rebinding 仍是上线前须复核的边界。
- `/api/sites` 与 `/api/sites/<id>/save` 保留 `{state}`，追加 `pending:boolean,notApplied:boolean`；state 每个 site 追加 `pending`。实际 connected 来自 provider 查询，不信任历史可缺失的 meta.connect。非 STUB 中未接入渠道保存仅是草稿（pending/notApplied=true）；已接入渠道的 key/url/proto/models 变更统一 `503` 且不写入。元数据名称编辑不改变 Provider 配置；查询状态失败 `503`，不能误当未接入而放行。
- 旧 `POST /api/sites/<id>/connect` 先判未知 ID `404`、URL/key 非法 `400`，再判新协议门禁。OpenAI 兼容调用旧脚本仅可创建 Provider/发现模型，成功返回 `{exit:0,output:string,models:string[],applied:boolean,notApplied:boolean,pending:boolean,unappliedFields:string[]}`；新建且没有显式 models 草稿时 applied=true。非空 models 草稿不由旧脚本下发：保留草稿与 pending=true，整体 applied=false/notApplied=true，unappliedFields=["models"]；即使发现模型恰好相同也不视为已应用证据。已有 Provider 仅刷新 applied=false/notApplied=true，不谎称 key/url 已更新。存在 pending 草稿但 Provider 已被外部创建时 `503`；脚本失败或无法确认创建 `502`，不返回其原始输出。
- 预设 `DELETE /api/sites/<id>` 固定 `409 {"error":"预设站点不允许删除，仅支持断开或清 Key"}`；自定义删除 `200`，未知 `404`。删除/清 Key/断开时 provider rm 的退出码 1 且完整消息仅 `no provider` 才视为已确认缺失而幂等成功；权限等其他失败 `502`，不改 env/meta。

## 网关密钥（本地 STUB 合约，生产未开放）

- `GET /api/gateway-keys` → `200 {"keys":[{"id":string,"name":string,"prefix":string,"managed":boolean,"readOnly":boolean,"models":string[],"accounts":string[],"limit":object|null}]}`。prefix 为掩码，不含完整 secret。
- `POST /api/gateway-keys`，请求 `{name:string,readOnly?:boolean}` → `200 {"key":<上述元数据>,"secret":string}`。
- `POST /api/gateway-keys/<id>/rotate`，请求 `{}` → 同创建响应（secret 仅当次）。
- `DELETE /api/gateway-keys/<id>` → `200 {"removed":string}`。
- `POST /api/gateway-keys/<id>/models`，请求 `{models:string[]}` → `200 {"key":<元数据>}`；空数组表示 unrestricted。
- `POST /api/gateway-keys/<id>/accounts`，请求 `{accounts:string[]}` → `200 {"key":<元数据>}`。
- `POST /api/gateway-keys/<id>/limit`，请求 `{tokens:positive-integer,cost:nonnegative-number}` 或 `{action:"off"}` → `200 {"key":<元数据>}`。
- 非 managed ID 的全部写路径（包括 accounts）优先 `403`；已有 `/api/security/limits` 行为不变。`managed_keys.json` 仅保存 `{"ids":[string,...]}`，不存 secret；损坏时 fail closed。
- add/rotate 共用独立原始执行入口，不经过 clean、不写日志或 output；其他路径不返回原始 CLI 输出。生产入口在证据门禁解除前拒绝执行。
- add 创建后归属文件写失败，立即尝试吊销新 ID；返回 `503 {error:string,keyId:string,recoveryRequired:boolean}`，绝不返回 secret。吊销成功 recoveryRequired=false，可修复存储后重试；吊销失败 recoveryRequired=true，必须按非秘密 keyId 人工恢复/吊销，不能把重试当作旧 key 已回收。创建与归属持久化不具备跨系统事务。
- DELETE 已吊销但归属清理写失败，返回真实成功 `200 {removed:string,cleanupPending:true,warning:string}`；实际 key 已不存在时重试 DELETE 会清理陈旧归属并返回 `{removed}`。陈旧归属不允许 rotate/models/accounts/limit 获得成功（实际 key 不存在为404）。

## 模型池与原有安全

- 沿用 `/api/routes/*` 与原生 groups，不新增池存储；POST 新池缺省 mode 为 order，保留既有策略。STUB 的 group set 按 models=/models-=/routing=/name=/id= 做增量更新，不丢未指定字段；这是本地控制流模拟，不是生产 CLI 数据完整性证据。
- `POST /api/routes/groups` 保留 `{note,state}`，追加 `authorizationHints:[{keyId,models,command}]`：对所有受限 key 提示显式授权 `group/<id>`，不得自动更改权限。生产缺证或提示读取失败（包括 managed 文件损坏）时，已创建池返回 `200`、空 hints 与 `authorizationWarning`，不假装权限已检查，也不在已落盘后返回误导性的失败。
- `personalLocalModel=true` 固定 `400`；保留旧 security limits 与 clean 脱敏。端口冲突输出中文提示，不启动第二个实例。

## 验证范围

标准库测试必须在系统临时目录运行（临时 WELFARE_DIR/HOME、STUB），不读真实 providers.env/ui.token，不访问真实供应商。Linux 实跑；Windows 入口依次选择 py -3 / python / python3，但本机无 Windows 环境，必须明确未验。服务仅提供单元定义，不安装、不启动。阶段二前端与全部跨机/部署事项暂停等待主控及用户后续授权。
