# transfer station · 本地阶段一

本地纯池化网关后端正在从 `feat/checkin-console-v3` 增量转型；接口以 [contracts/api.md](contracts/api.md) 为准。**目前不适合上线**：前端仍保留旧签到视图，后端签到接口已移除；新增生产 CLI 能力因证据不足返回 503。

| 路径 | 说明 |
|---|---|
| `contracts/api.md` | 渠道同步、模型探测、统一密钥与门禁契约 |
| `welfare/ui/server.py` | 标准库回环后端；生产未核实能力 fail closed |
| `welfare/ui/welfare-ui.service` | 仅服务单元定义；未安装、未启动 |
| `tests/test_gateway.py` | Linux 已运行的隔离 STUB 测试；不接触真实供应商 |
| `tests/run-local-tests.bat` | 纯本地 Windows 测试入口；Windows 未动态验证 |
| `tests/fixtures/` | 本机 Magpie 0.1.4651 只读 help，不是远端证据 |
| `本地编辑与远程部署.md` | 本地验证方式、运行时隔离与待授权事项 |
| `deploy-welfare.bat` | 历史脚本，未适配当前阶段；**不要执行** |

## 仅本地测试

从任何目录运行（Python 3.9+，零第三方依赖）：

```sh
python3 /path/to/transfer-station/tests/test_gateway.py
```

测试自动创建系统临时目录和临时 HOME/WELFARE_DIR，所有 CLI 为内存 STUB、模型探测为 mock；不会读取仓库中的 providers.env、console_meta.json 或真实 ui.token。

运行时 `providers.env`、`console_meta.json`、`managed_keys.json`、`ui.token` 永不上传，也不应纳入新提交。仓库已有的 env/meta 历史样本本次未读取、未修改、未取消跟踪，不能据此断言远端 Key 为空。

部署脚本改造、远端 CLI/Windows 证据、临时端口验收、归档/重启与阶段二前端均尚未完成；本轮不提供可执行的远端部署替代步骤。
