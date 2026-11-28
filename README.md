# transfer station · 公益站工程

把美国机 `~/us-ops/welfare/` 整个工程拉到了本地，方便离线修改后再部署回去。

| 路径 | 说明 |
|---|---|
| `公益站接入进度-20261128.md` | 进度报告（目标 / 架构 / 已完成 / 0% 接入 / 风险 / 决策点） |
| `本地编辑与远程部署.md` | 目录说明、部署步骤、验证、回滚、硬规矩 |
| `welfare/` | 工程本体（脚本 + 控制台 + 文档 + 配置），与服务器逐字节一致 |
| `deploy-welfare.bat` | 一键部署：备份 → 上传 → 权限/换行 → 语法自检 |

快速开始：

```bat
deploy-welfare.bat          :: 只传代码/脚本/文档
deploy-welfare.bat env      :: 连 providers.env 一起传（远端有 Key 会拒绝）
```

前置：本地 Clash `127.0.0.1:7890` 运行中；`ssh LightsailUS 'echo ok'` 能通。
（`us-ts` 走 Tailscale SSH，12h `check` 过期需浏览器重认证。）

本次导出**不含** `ui.token`（服务器密钥）、`*.bak.*`、`__pycache__`；
`providers.env` 里 11 个站的 Key 全部为空。
