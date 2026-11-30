# Welfare 本地池化网关 · 受控阶段二

**本阶段尚不适合直接上线。** 签到模块/API/前端调用均已移除；原六视图第五项改为统一密钥，保留原双主题和布局。Provider 仅开放下述受控混合能力；源码/mock 自测不是生产证据或独立动态验收。契约见仓库根目录 `contracts/api.md`，手动发布门禁及实际本地结果见 `生产手动发布与验收清单.md`。

## 目录

| 文件 | 作用 |
|---|---|
| `ui/server.py` | 回环 stdlib 后端；渠道同步/模型探测、原生模型池、统一密钥 |
| `ui/index.html` | 原地更新六视图；只读外部 Key、一次性 secret 弹窗、草稿/未知状态和授权提示 |
| `ui/magpie_admin.py` | 显式门禁的 Keys/Groups 标准库客户端，默认关闭 |
| `ui/welfare-ui.service` | 常驻服务定义，未安装或启动 |
| `providers.env` | 本机上游 Key/URL，0600；永不上传 |
| `console_meta.json` | 本机渠道与原生路由组元数据，0600；永不上传 |
| `managed_keys.json` | 仅自建网关密钥 ID 的归属清单，0600；永不上传 |
| `ui.token` | 本机鉴权令牌，0600；永不上传 |
| `add-provider.sh` | 受控 OpenAI create-only/backup-only 与历史手工路径；尊重 WELFARE_DIR，Key stdin；不支持已有对象替换 |
| `build-routes.sh` | 旧原生 groups 辅助脚本，本阶段不执行 |
| `checkin_plan.md` / `checkin.template.json` / `failover_drill.md` | 历史资料，不是本阶段运行指令 |

本轮没有读取或更改已跟踪的 providers.env/console_meta.json 样本，没有接触真实供应商或真实网关凭据。

## 本地测试

```sh
python3 -B -m unittest discover -s /path/to/transfer-station/tests -p 'test_*.py' -v
```

测试串行使用临时 HOME/STUB、合成 admin HTTP、mock CLI/helper 和模型探测；无真实 Magpie/远端操作、无 Python/npm 包。前端测试需要已存在的 Node。部署及 Provider 测试备份保留，不整体清理含备份的 HOME；它们可能含合成凭据，仍需保持私有。Windows 本地 API 入口在 `tests/run-local-tests.bat`，尚未动态验证；Node vm 不替代真实浏览器视觉验收。

## 接口与限制

- `POST /api/channels/sync` 只认 X-Welfare-Token；预设 ID 可更新但不可删除（409）。真实三协议断开草稿返回 pending/notApplied，不等同原生应用；OpenAI、无显式 models、确认缺失才可新建，已有 Key/URL/协议/models 替换仍 503。save 空 Key 保留，sync 空 Key 清除，显式清 Key 用 DELETE 子路径。
- 模型探测区分 openai/anthropic/gemini 路径与头，强制 HTTPS/全部 DNS IP global/禁重定向/超时/大小限制。
- `/api/gateway-keys` 新增 API 保护非 managed key 的所有写路径（包括 accounts），明文仅创建/轮换当次响应。
- `/api/routes/*` 保留原生 groups；新池返回受限 key 授权提示，不静默改变权限。
- 保留首页 token 注入、旧 security limits 和 personalLocalModel=true 的 400 拒绝。
- Keys/Groups 使用显式服务端四项 admin 配置和冻结 schema 信任值，默认真实路径仍 503；Provider 独立走既有 CLI/helper/env，未知查询不视为缺失、未知模型缓存不作权威目录。断开/清 Key/非预设删除须确认移除及安全 Groups 清理；混合模式只通过 admin 增量删除确认 owned 成员，不能安全清理则失败，绝不 CLI Groups 回退。
- 本机 0.1.4651 help、公开 v0.1.4685 源码、mock helper 控制流都不是生产运行版本证据；未核实组合仍 503。写前私有本地及必要原生备份，intent/unknown 跨重启阻断，无自动重试、rm/re-add 或假回滚。helper 不把 Key 放宿主 argv/env，但原生容器内 argv 的本机特权可见风险仍在。
- DNS rebinding 的校验/连接时序边界、Windows 私有文件 ACL、生产 CLI/无 tty/端口实测均待独立验收。

`deploy-welfare.sh` 只有 Linux 一次性假 HOME 的 `--local-target` 模拟；bat 是薄壳，默认真实入口与 pull 均 REMOTE_WRITE_BLOCKED，不提供远端传输、服务变更或备份裁剪。所有模拟备份保留，七次不裁成五份。真实手动发布只可由用户另行满足清单门禁后亲自执行，本轮没有执行其 SSH、服务、原生管理/Provider 或供应商命令。
