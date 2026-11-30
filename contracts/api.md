# 本地纯池化网关契约（阶段二受控增量）

本契约先于后端代码落盘；本轮在 `feat/remote-pool-gateway` 的 `e3b2771` 上增量工作，不回退原始起点 `1a6681d`。阶段二在既有接口上定向开放受控 Provider 路径、更新原六视图前端并增加离线回归；部署仍仅允许 `deploy-welfare.sh --local-target` 隔离模拟。除下述 Provider 例外和状态说明外，Keys/Groups 门禁不变。当前产物尚未通过生产与独立动态验收，不适合直接上线。

## 门禁与 CLI 证据

- 远端 CLI、运行版本、Windows CMD、远端端口与无 tty 服务验收均未满足；本轮不执行 SSH/SCP、真实 sudo/docker/magpie/systemctl、不发真实生产/供应商请求、不装包。仅使用 main/scout 提供的固定 tag 公开源码证据与合成回环 HTTP 服务。仅允许假 HOME 内本地部署模拟及旧签到归档；没有真实部署、服务安装或重启。
- `tests/fixtures/local-*` 如有内容，只来自本机已安装 Magpie 0.1.4651 的只读 help/源码，不是远端 0.1.4685 的采样。STUB 测试只能证明本地控制流，不能证明生产 CLI 能力。
- Provider 与 Keys/Groups 分开门禁：Provider 仅用既有 CLI/helper/env 路径，支持已确认断开后的本地三协议草稿、无显式 models 的 OpenAI 缺失对象新建，以及确认移除后的断开/清 Key/非预设删除。save/sync/connect 共用校验，不支持的原生三协议/models/已有 Provider Key 或 URL 替换仍副作用前 503；不 rm/re-add，不调用 Provider admin API。Keys/Groups 未显式配置管理后端时的真实路径仍 503，不回退 CLI。这些仅通过 mock CLI/helper 控制流验证，未操作真实 CLI。
- 权限裁剪优先于 v4.3 原始部署要求：默认/真实部署入口非零并输出 `REMOTE_WRITE_BLOCKED`；`pull` 不联网并明确 BLOCKED；不编写远端传输/覆盖、服务安装/reload/restart 或备份删除逻辑。超过五份只输出 `BACKUP_RETENTION_BLOCKED` 并保留全部（七次部署必须七份）；不能标 v4.3 全部完成，也不能输出无条件总体 `VERIFY_OK`。
- `tests/fixtures/provenance.json` 保留本机 0.1.4651 的真实来源；远端 0.1.4685 的版本对应 help、协议字段源码、脱敏真实输出结构、upsert/替换与轮换语义须由用户后续提供。help 本身不足以解除生产 503；本轮不自动采样，不创建/轮换任何真实密钥。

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

- proto 仅 `openai|anthropic|gemini`，connect 必须 boolean，models 必须字符串数组；STUB 幂等更新全部配置，包括预设 ID。真实路径仅承诺本节受控子集，不把本地草稿当原生更新。
- 预设站可省略 baseUrl/models，沿用已存值/默认值；新站需要完整配置。sync 的 apiKey 为空表示清 key，connect=true 必须有有效 key。旧 save 的空 Key 保留原值，显式清除用 `DELETE /api/sites/<id>/key`。
- `200 {"channel":{"id":string,"name":string,"baseUrl":string,"proto":string,"models":string[],"hasKey":boolean,"connected":boolean,"pending":boolean},"pending":boolean,"notApplied":boolean,"applied":boolean}`，不返回 apiKey；applied 只标记本次确实创建原生对象（或 STUB），不是笼统配置同步证明。
- `POST /api/channels/probe` 请求 `{baseUrl,apiKey,proto}`，返回 `200 {"models":string[]}`。旧 `POST /api/sites/<id>/probe` 读取已存配置，可用同名字段覆盖。
- 上游探测（不是新增控制台 `/models` 路由）：openai/anthropic 裸 HTTPS 主机或 `/` 使用 `/v1/models`；显式 `/v1`（含尾斜线）只追加 `/models`；任何非空自定义前缀保留 `<baseUrl>/models`。openai 用 Authorization Bearer；anthropic 用 x-api-key 与 anthropic-version=2023-06-01。gemini 裸根与显式 `/v1beta` 均使用 `/v1beta/models`，自定义前缀同样只追加 `/models`，用 x-goog-api-key。忽略探测输入的尾斜线，不改变持久化 URL，不双路径尝试，重定向只请求原地址一次。
- 所有渠道 URL（包括旧 sites add/save/connect）仅 HTTPS，无用户信息、query、fragment；DNS 全部 IP 必须 global，解析失败/任一非 global 返回 `400`。探测禁代理、禁重定向、超时 10 秒、最大响应 1 MiB；响应失败 `502`，错误不含密钥。DNS rebinding 仍是上线前须复核的边界。
- `/api/sites` 与 `/api/sites/<id>/save` 保留 `{state}`，追加上述 channel/pending/notApplied/applied。实际 connected 来自严格 Provider 查询：仅 exit=0 表示存在；exit=1 且完整去空白消息恰为 `no provider` 才表示缺失；权限、超时、异常和其他退出/输出均未知，写请求 503，不能据此创建或保存。未知状态展示为 connected=false、connectedUnknown=true，不等同确认缺失。断开后保存三协议配置是本地 pending 草稿；已连接对象的 Key/URL/proto/models 变更或已有 pending 草稿接入均 503，名称元数据编辑不声明原生配置改变。
- `POST /api/sites/<id>/connect` 与 sync connect=true 仅允许 OpenAI、models=[]、Key/URL 合法且确认缺失时新建。helper 使用显式 WELFARE_DIR、Key stdin、二次缺失检查、原生备份及成功后严格存在读回；不自动发现/应用显式 models，不重建已有对象。非空 models 或其他协议在副作用前 503；真正无变化不重复新增。connect 成功返回 `{exit:0,output:string,channel,applied,notApplied,pending}`，已连接无变化 applied=false；不能从 200 推导已替换旧 Key/URL。
- sync connect=false、disconnect、显式清 Key 和非预设删除，先预检 Groups 清理，再备份/记录 intent；确认 Provider rm 与缺失读回后才改本地 env/channel。清 Key 同时移除 Provider；disconnect 保留本地 Key；删除移除自定义定义及对应 Key/base 变量。预设 save/sync 可 200，整站 `DELETE /api/sites/<id>` 始终 `409 {"error":"预设站点不允许删除，仅支持断开或清 Key"}`，未知 ID 404。明确的 rm 非零且非精确 no-provider 失败保持脱敏 502；例外是通用 run 将 TimeoutExpired 表示为退出码 124，124（不能与原生同码无损区分）保守按超时/结果未知返回 503。抛异常、成功后仍存在或缺失读回未知同样 503。上述 502/503 都保留 blocking intent、禁止自动重试；若已开始写，不声称 env/meta/原生状态已回滚。
- 管理混合模式的清理只用同一 admin Groups 适配器：目标指纹和本地 owned 成员须可证、无 pending 写，增量保留外部成员和未知字段；外部引用、会留下不受支持空组或未知结构时，Provider rm 前失败。无管理后端且真实本地组引用不能安全清理时也拒绝；绝不回退 CLI Groups。外部并发仍需人工冻结，没有 CAS 保证。
- 真实本地变更前创建并验证 `$WELFARE_DIR/provider-backups/provider-*.tar.gz`（仅 env/meta、私有目录/文件）；原生创建/移除前另由 helper 进行原生备份。两者不是跨系统事务，也不是完整原生数据恢复保证；失败包和历史包保留。每次写前持久化不含 payload/secret 的 Provider intent，失败/未知或崩溃残留会跨重启阻断同实体后续写，无自动重试或 masked 快照反向补偿。
- state sites 的 modelsKnown/modelsSource 区分 `cli` 权威查询、`local-draft` 显式草稿和 `unverified-cache` 非权威缓存，另有 draftModels/pending。查询失败不能伪装权威空列表，也不拿缓存播种默认池；成功查询返回空目录时不回退旧缓存。

## 网关密钥（STUB 与显式门禁管理后端；默认生产关闭）

- `GET /api/gateway-keys` → `200 {"keys":[{"id":string,"name":string,"prefix":string,"managed":boolean,"readOnly":boolean,"models":string[],"accounts":string[],"limit":object|null}]}`。prefix 为掩码，不含完整 secret。
- `POST /api/gateway-keys`，请求 `{name:string,readOnly?:boolean}` → `200 {"key":<上述元数据>,"secret":string}`。
- `POST /api/gateway-keys/<id>/rotate`，请求 `{}` → 同创建响应（secret 仅当次）。
- `DELETE /api/gateway-keys/<id>` → `200 {"removed":string}`。
- `POST /api/gateway-keys/<id>/models`，请求 `{models:string[]}` → `200 {"key":<元数据>}`；空数组表示 unrestricted。
- `POST /api/gateway-keys/<id>/accounts`，请求 `{accounts:string[]}` → `200 {"key":<元数据>}`。
- `POST /api/gateway-keys/<id>/limit`，请求 `{tokens:positive-integer,cost:nonnegative-number}` 或 `{action:"off"}` → `200 {"key":<元数据>}`。
- 非 managed ID 的全部写路径（包括 accounts）优先 `403`；已有 `/api/security/limits` 行为不变。`managed_keys.json` 仅保存 `{"ids":[string,...]}`，不存 secret；损坏时 fail closed。
- add/rotate 的 secret 仅经当次专用内存路径，不经过 clean、不写日志、meta、managed 或 output；其他路径严格白名单。默认 CLI 路径仍拒绝，显式管理后端使用下述源码门禁，不回退 CLI。
- add 创建后归属文件写失败，立即尝试吊销新 ID；返回 `503 {error:string,keyId:string,recoveryRequired:boolean}`，绝不返回 secret。吊销成功 recoveryRequired=false，可修复存储后重试；吊销失败 recoveryRequired=true，必须按非秘密 keyId 人工恢复/吊销，不能把重试当作旧 key 已回收。创建与归属持久化不具备跨系统事务。
- DELETE 已吊销但归属清理写失败，返回真实成功 `200 {removed:string,cleanupPending:true,warning:string}`；实际 key 已不存在时重试 DELETE 会清理陈旧归属并返回 `{removed}`。陈旧归属不允许 rotate/models/accounts/limit 获得成功（实际 key 不存在为404）。

## 模型池与原有安全

- 沿用 `/api/routes/*` 与原生 groups，不新增池存储；POST 新池缺省 mode 为 order，保留既有策略。STUB 的 group set 按 models=/models-=/routing=/name=/id= 做增量更新，不丢未指定字段；这是本地控制流模拟，不是生产 CLI 数据完整性证据。
- `POST /api/routes/groups` 保留 `{note,state}`，追加 `authorizationHints:[{keyId,models,command}]`：对所有受限 key 提示显式授权 `group/<id>`，不得自动更改权限。生产缺证或提示读取失败（包括 managed 文件损坏）时，已创建池返回 `200`、空 hints 与 `authorizationWarning`，不假装权限已检查，也不在已落盘后返回误导性的失败。
- `personalLocalModel=true` 固定 `400`；保留旧 security limits 与 clean 脱敏。端口冲突输出中文提示，不启动第二个实例。

## 显式管理 API 后端：源码证据与关闭边界（2026-11-30）

- `welfare/ui/magpie_admin.py` 为独立标准库客户端。默认不启用、不发现目标或身份；必须同时由服务端配置 `WELFARE_MAGPIE_BACKEND=admin-v0.1.4685`、`WELFARE_ADMIN_BASE_URL`、`WELFARE_ADMIN_CREDENTIAL_FILE`、`WELFARE_ADMIN_TRUSTED_SCHEMA`。最后一项须精确等于代码 `SCHEMA_EVIDENCE_SHA256`（固定 fixture 原始字节 SHA256）。本轮没有配置任何真实身份或请求真实管理端；该确认不是运行版本或不可变 commit 的证明，不存在猜测的 `/version`。
- 基址须为字面量回环 IP、显式端口、精确 `/v1/magpie/admin/`；拒 userinfo/query/fragment/控制字符，不默认探测 3425。专用身份为同 UID、0400/0600 普通文件，限长、禁止 symlink（含目录竞态）/hardlink/控制字符，禁止复用 UI token、managed 或业务 env。仅构造内部 `Authorization: Bearer`；不接受浏览器目标、认证或 admin/memory/newKey 等提权字段，不透传 Origin/Sec-Fetch/Cookie/UI token。
- 固定 method/path 白名单，禁代理、跳转、CLI 回退与自动写重试；请求/响应正文各 1 MiB，10 秒 I/O timeout。网络阶段有 20 秒 socket shutdown watchdog，覆盖慢速 header/body；不声称凭据读取、TLS 上下文初始化及整个 HTTP handler 的严格 wallclock 上界。上游管理 401/403/handler 503 均为脱敏 UI 503，不冒充 UI 401、实体 404 或回滚。
- `tests/fixtures/magpie-admin-v0.1.4685-schema.json` 区分公开源码 SHA/行号与纯合成样本；本机 0.1.4651 help provenance 保留。源码 tag 不是生产采样。管理 GET keys 可能迁移旧 LAN key，因此没有把它当真实只读探针执行。

| 能力 | 本轮已实现的受控范围 | 仍关闭的边界 |
|---|---|---|
| Keys | GET /gateway-keys；add/rotate/remove/models/accounts；外部 API 不改包装 | 非 managed 全部写先 403；Admin/Memory 即使误列归属也不可管理且 managed=false |
| 创建 ID | `SHA256(UTF-8 secret)` 小写 hex 前 16 位，再与返回 keys 唯一匹配并读回；rotate 保留原 ID | 禁按名字/差集推 ID；无响应/ID 不匹配不再 Add，不吊销不确定对象 |
| 单窗口限额 | 空限额或唯一无 scope 的 day window；USD 四位舍入，既有窗口用 index=0；off 为 null；tokens/cost 全零为 unlimited | legacy limit、多 windows、模型范围/未知字段不整包覆盖；外部 tokens 必须正整数，cost 非负有限且不超过 1e308 |
| Groups | 本地新池不触发原生创建；显式 apply 非空创建/增量更新；名称/策略局部更新不重建成员；保留其他成员和未提交策略字段 | 未知/空原生 routing、match 派生成员改写、原生组删除未开放；不宣称本地 LOCK 防外部并发，没有 CAS/ETag 证据 |
| Provider/安全设置 | Provider 独立受控 CLI/helper 路径，范围见“渠道”；上游 probe 原有 HTTPS+全 DNS IP 规则不变 | Provider admin 写仍关闭；三协议/models/已有配置更新仍 503；混合模式 drill/旧 upstream/security 运维关闭，不复用真实推理 |

- 普通 Key 仅返回原白名单；原生 masked 含后缀，不冒充真实 prefix，兼容字段 `prefix` 固定显示 `<masked>`。模型/账户限制独立保留，空数组发送原生 `[]`，从不发 CLI 的 `["all"]`。结构未知的账户数据安全失败，不回显嵌套 key/secret。授权提示来自同一适配器，只提示显式 API 操作，不自动扩权。
- Provider admin 完整 masked 包装、稳定 ID、三协议无损地址转换、models/noModels 与原生清 Key 仍未闭合；其 save 可能 Fetch/prefill 并异步出网，因此不调用。独立受控 CLI 状态显式 `backend.providerState=legacy-cli-controlled`、`providerWrites=local-draft/openai-create/remove-only`，不代表运行版本已核实；CLI 未知时 connectedUnknown=true。组 present/name/routing/members 仍来自同一原生 GET。安全设置返回 null/unknown，不用 CLI 补旧值，历史运维动作仍关闭。
- 所有管理写前在既有 0600 meta 的 `magpie_admin_writes` 写入仅 entity/operation/nonce/state 的 intent；无 payload/secret。写后响应与同适配器读回核验，只有确定成功或源码证明未提交的拒绝才解除。超时、断连、坏 JSON、崩溃遗留 intent 或读回/确认落盘失败均阻止同实体后续写，跨重启不自动重试。不要删除 meta 绕过门禁，也不要把 503 当远端回滚。
- add 归属失败仅对已按 SHA 关联且读回确认的新 ID 做一次同适配器吊销补偿；无法确认时 recoveryRequired=true 且阻断重复 add。已确认 DELETE 的本地清理失败仍为 cleanupPending 的真实成功语义。GET state 的 seed 保留 pending intent 与旧未知字段；共享非重入 LOCK 和原六线程十八组合不变。

## 本地部署契约（权限裁剪后）

- 唯一实现 `deploy-welfare.sh`，bat 仅 Git Bash/WSL 定位、透传参数/退出码；`welfare-ui.bat` 仅纯 SSH 本地转发源文本，本轮不运行。没有远端 transport 或服务变更分支。默认/真实入口和 `pull` 非零 `REMOTE_WRITE_BLOCKED`；旧 env/meta/FORCE 参数/变量与未知参数拒绝。
- `--local-target` 必须显式使用一次性 `HOME=$(mktemp -d)`（0700、当前用户拥有的 `/tmp/tmp.*`，非 passwd 真实 HOME）；目标仅 `$HOME/us-ops/welfare`，备份仅 `$HOME/us-backups`。拒危险/相对路径、symlink/硬链接/特殊文件、源码目标重叠与任何 WELFARE_DIR/XDG/TMP 路径逃逸。子进程仅私有 PATH 固定工具与无穿透 ssh/scp/systemctl/sudo/docker/magpie 拒绝桩。
- 顺序固定：路径预检 → 私有完整 tar.gz 备份及内容/元数据/源快照验证 → 实际 BACKUP_PATH 与本地代码白名单回滚说明 → 唯一 legacy-checkin 归档 → 源码白名单 cp → 定点 600/700 → bash-n/目标 py_compile/目标 UI import → service 静态 → 本次自有 3439 STUB/HTTP 200 → 分项状态。
- 白名单仅 `add-provider.sh`、`build-routes.sh`、`README.md`、`failover_drill.md`、`ui/server.py`、`ui/magpie_admin.py`、`ui/index.html`、`ui/welfare-ui.service`，不整树复制/递归 chmod。env/meta/managed/token/template/探测缓存 bytes、mtime、mode 不变。旧 `ui/checkin_manager.py` 与根 `checkin_state.json` 只移入假 HOME 内 0700 唯一归档；归档幂等，权限拒绝即停止，不绕过。
- `welfare-predeploy-UTC时间-随机后缀.tar.gz` 同秒唯一、文件 0600、备份目录 0700；七次部署保留七份，失败/不完整包也保留。超过五份明确 `BACKUP_RETENTION_BLOCKED`，不删除、移动或隐藏任何备份。回滚仅说明本地人工选择已验证包的代码白名单，绝不自动/整包覆盖运行态。
- ConfigParser 严格断言 service，然后仅 `systemd-analyze --user verify`；缺命令/隔离 user bus 可明确 SKIP，但语法错误必失败。没有服务安装、enable/start/reload/restart 分支。
- 健康检测使用**目标代码 + 额外私有 STUB 运行目录**，不让 load_token chmod 或 GET state 自动补 groups 改写预埋目标运行态。只绑定 127.0.0.1:3439，以 `/proc` inode/Popen PID 核实监听归属；端口冲突失败且不请求该监听，不碰真实 3425/3431。0600 临时 header 文件 curl -H @文件，禁代理/重定向、有超时，token 不入 URL/argv/日志。只清理自己的临时凭据/响应/log 与拥有的子进程，不清理备份或整个假 HOME。
- 成功仅 `API_VERIFY_OK scope=LOCAL_STUB port=3439`、`LOCAL_STUB_API=PASS`；本地 exit 0 不代表完整部署门禁通过。固定 `LOCAL_DEPLOY_SIM=PARTIAL`、`PROD_ADAPTER=BLOCKED`、`REMOTE_WRITE=BLOCKED/NOT_RUN`，超过五份 `BACKUP_RETENTION=BLOCKED`；无无条件总体 VERIFY_OK。任何备份/复制/语法/import/健康/清理失败非零且不发 API 成功标记，保留现状供检查，不自动回滚。

## 验证范围

标准库测试在系统临时目录运行（临时 WELFARE_DIR/HOME、STUB），不读真实/仓库 providers.env/ui.token，不访问真实供应商。原六线程十八组合并发回归不改串行，外网/真实子进程 guard 不削弱；probe 必须 mock，因为 STUB 本身不会禁其联网。真实 `__main__` smoke 单独子进程、串行、硬超时且另加 network/process guard，仅清理拥有的进程。部署测试不整体删除假 HOME，备份全部保留。

默认 API 随机端口不变；`WELFARE_TEST_SERVER=<实际部署副本 server.py>` 与 `WELFARE_TEST_PORT=3439` 提供串行全 API 模式，每例仍使用独立私有运行态，不改部署运行态。Linux 实跑；Windows API 测试入口依次选择 py -3 / python / python3，但本机无 Windows 环境，bat/隧道仅静态未动态验。service 只静态验证，不安装/启用/启动/重启。前端原地交付六视图和原双色值，移除签到状态/调用，以统一 Keys 视图替换；非 managed 只读，一次性 secret 仅当前弹窗 DOM、退出清空/晚到响应失效、手动复制，普通客户端配置用 YOUR_GATEWAY_KEY。池授权仅提示，不自动授权。新增原生 Node vm（无 npm）与真实 root handler 离线测试；它们不等同实际浏览器双主题视觉验收。真实生产版本/Provider 能力与跨机部署未验证；所有结果仅 builder 自测，独立动态验收 BLOCKED。最新实际结果及手动放行清单见 `生产手动发布与验收清单.md`。
