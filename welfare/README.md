# Welfare 本地池化网关 · 阶段一

**本阶段尚不适合上线。** 后端签到模块与 `/api/checkin/*` 已删除，前端旧签到视图保留到阶段二，当前不可用。契约见仓库根目录 `contracts/api.md`。

## 目录

| 文件 | 作用 |
|---|---|
| `ui/server.py` | 回环 stdlib 后端；渠道同步/模型探测、原生模型池、统一密钥 |
| `ui/index.html` | 未修改的旧六视图前端，等待阶段二 |
| `ui/welfare-ui.service` | 常驻服务定义，未安装或启动 |
| `providers.env` | 本机上游 Key/URL，0600；永不上传 |
| `console_meta.json` | 本机渠道与原生路由组元数据，0600；永不上传 |
| `managed_keys.json` | 仅自建网关密钥 ID 的归属清单，0600；永不上传 |
| `ui.token` | 本机鉴权令牌，0600；永不上传 |
| `add-provider.sh` | 旧接入脚本；不支持协议/已有 provider 的 key/url 替换，不用于新同步 |
| `build-routes.sh` | 旧原生 groups 辅助脚本，本阶段不执行 |
| `checkin_plan.md` / `checkin.template.json` / `failover_drill.md` | 历史资料，不是本阶段运行指令 |

本轮没有读取或更改已跟踪的 providers.env/console_meta.json 样本，没有接触真实供应商或真实网关凭据。

## 本地测试

```sh
python3 /path/to/transfer-station/tests/test_gateway.py
```

测试使用系统临时目录、临时 HOME、内存 STUB 和模型探测 mock；不依赖真实 Magpie，也不产生远端操作。Windows 本地入口在 `tests/run-local-tests.bat`，尚未动态验证。

## 接口与限制

- `POST /api/channels/sync` 只认 X-Welfare-Token，幂等更新四项渠道配置和 connect；预设 ID 可更新但不可删除（409）。
- 模型探测区分 openai/anthropic/gemini 路径与头，强制 HTTPS/全部 DNS IP global/禁重定向/超时/大小限制。
- `/api/gateway-keys` 新增 API 保护非 managed key 的所有写路径（包括 accounts），明文仅创建/轮换当次响应。
- `/api/routes/*` 保留原生 groups；新池返回受限 key 授权提示，不静默改变权限。
- 保留首页 token 注入、旧 security limits 和 personalLocalModel=true 的 400 拒绝。
- 本机 0.1.4651 help 不是远端 CLI 证据，真实输出/proto 字段未核实；新增生产同步/接入和密钥操作 fail closed（503）。STUB 仅验证本地控制流。
- DNS rebinding 的校验/连接时序边界、Windows 私有文件 ACL、生产 CLI/无 tty/端口实测均待独立验收。

旧部署脚本未改造，**不要运行 `deploy-welfare.bat`**。部署/归档/重启逻辑及远端闭环待后续授权；当前只提供本地代码和服务定义，不提供可执行替代部署步骤。
