# transfer station · 受限本地阶段二

在 `feat/remote-pool-gateway` / `e3b2771` 上精准增量，接口以 [contracts/api.md](contracts/api.md) 为准。**目前不适合直接上线**：原六视图第五项已由签到改为统一密钥，保留双主题与布局；Provider 仅开放受控本地草稿、既有 OpenAI 新建和确认移除，三协议/models/已有 Key 或 URL 原生替换仍缺证并 503。基于公开 v0.1.4685 源码的 Keys/Groups 管理适配默认关闭，只以合成身份/假 HTTP 及 mock CLI/helper 自测，未证明生产版本或做过真实部署。没有迁移供应商 SDK，仍为 Python 3.9+ 标准库架构。

| 路径 | 说明 |
|---|---|
| `contracts/api.md` | 渠道同步、上游模型探测、统一密钥与权限裁剪契约 |
| `welfare/ui/server.py` | 回环后端；保留共享锁、脱敏和生产能力门禁 |
| `welfare/ui/magpie_admin.py` | 独立标准库管理客户端、持久 intent 与 Keys/Groups 适配；默认关闭 |
| `tests/test_magpie_admin.py` | 合成身份、双向本地 HTTP、故障/未知写入/重启保护自测 |
| `tests/test_hybrid_provider.py` | 真实 handler 的 mock CLI/helper、混合 Groups 归属与失败保护 |
| `tests/test_frontend.py` / `tests/frontend_vm.js` | 六视图/双色值、真实 root handler、一次性 secret 原生 Node vm 回归；非浏览器视觉验收 |
| `生产手动发布与验收清单.md` | 用户手动发布/备份/回滚门禁及最新本地结果；其中真实操作本轮未执行 |
| `deploy-welfare.sh` | 唯一部署逻辑；当前仅开放 Linux `--local-target` 隔离模拟 |
| `deploy-welfare.bat` | Git Bash / WSL 定位、传参、退出码薄壳；无部署副本逻辑 |
| `welfare-ui.bat` | 仅 SSH 本地转发的源文本；本轮未执行，无远端启动/杀进程 |
| `welfare/ui/welfare-ui.service` | 仅读取及静态验证；未安装、启用、启动或重启 |
| `tests/test_gateway.py` | 随机端口 API 回归；可选部署副本 3439 模式及受 guard 的真实 `__main__` smoke |
| `tests/test_deploy.py` | Linux 隔离部署正/负测；同假 HOME 七次、七份备份全部保留 |
| `tests/run-local-tests.bat` | 纯本地 Windows API 测试入口；Windows 动态运行未验 |
| `tests/fixtures/` | 保留本机 0.1.4651 help；新增 v0.1.4685 公开源码 SHA/行号 manifest，非远端采样 |
| `本地编辑与远程部署.md` | 当前本地命令、安全边界、回滚说明及门禁 |
| `阶段二-Windows部署与验收.md` | 当前门禁 + 显著作废的历史稿；旧命令/历史数字不能作本轮结果 |

## 仅本地测试

从任意目录运行，无第三方 Python/npm 依赖；需已存在的 Python、Bash/cp/curl 和 Node（原生 vm），部署模拟需要 Linux。**串行运行，不与其他 3439 测试并行**；干净环境全量命令和实际结果见生产手动清单第 10 节：

```sh
python3 -B -m unittest discover -s /path/to/transfer-station/tests -p 'test_*.py' -v
```

测试将 HOME / WELFARE_DIR 指向系统临时目录，CLI 为内存 STUB，管理 API 仅合成端口/身份，模型探测明确 mock；真实 `__main__` 子进程另有外网/子进程 guard。不会读取仓库或真实 HOME 的 env/meta/token。部署测试只使用假 HOME 下的代码与合成运行态；其私有备份（包括故障注入产生的不完整包）全部留在 `/tmp/tmp.*/us-backups/`，不自动删除或隐藏。日志请重定向到系统临时目录，不写入仓库。

单次隔离模拟（不是部署到当前真实 HOME）：

```sh
fake_home=$(mktemp -d)
env -i HOME="$fake_home" PATH=/usr/bin:/bin /bin/bash /path/to/transfer-station/deploy-welfare.sh --local-target
```

默认执行、真实部署与 `pull` 均非零并输出 `REMOTE_WRITE_BLOCKED`。`env` / `meta` / `FORCE` 旧入口全部拒绝。详见本地指南，不使用历史 Windows 文档中的上传、覆盖、签到、回滚或重启代码。

## 管理适配：离线可用子集，默认真实关闭

仅服务端显式配置四项 backend/base URL/专用身份文件/精确 schema SHA 后才可能启用；本轮未配置真实值。详细门禁和支持表见契约的“显式管理 API 后端”。Keys 支持创建、轮换、授权、删除与受限日限额；Groups 支持延迟 apply 与增量保留外部成员。单次 secret 不入持久化/日志，未知写结果跨重启阻断，无自动重试或 CLI fallback。创建 ID 已由源码确认是 secret 的 UTF-8 SHA256 前 16 位，不是按名字/差集猜测；rotate 不重算 ID。

Provider 独立使用既有 CLI/helper/env，不调用 Provider admin：已确认缺失时可保存三协议 pending 草稿，OpenAI 且 models=[] 时可创建；已有配置替换及其他协议/models 原生下发仍 503。清 Key/断开/非预设删除须先确认移除，混合模式只清理目标匹配且确认 owned 的 Groups 成员，不能安全清理就失败，绝不回退 CLI Groups。查询未知不是缺失；模型缓存不是权威目录。写前私有备份、持久 intent，未知写跨重启阻断，无自动重试、rm/re-add 或假回滚；helper Key 走 stdin，容器内 Magpie argv 仍有本机特权可见残余风险。

安全设置、多窗口/legacy 限额、未知策略/match 派生成员改写与组删除仍拒绝。公开源码 tag/SHA 不是实际服务版本证明；管理 GET 也不承诺无写副作用。这里只做双向假 HTTP、mock CLI/helper 和 builder 自测，未请求真实 3425/3431、供应商或跨机服务。

## 分项状态，不宣称 v4.3 全部完成

- 本地成功仅可输出 `API_VERIFY_OK scope=LOCAL_STUB port=3439`；这是目标代码 + 私有隔离 STUB 运行态，不是生产或预埋运行态的可用性证明。
- `LOCAL_DEPLOY_SIM=PARTIAL`：可验证完整备份、本地白名单同步、旧签到归档、600/700、语法/import、静态 service 和自有健康进程；不输出无条件总体 `VERIFY_OK`。
- `SYSTEMD_STATIC=PASS` 或明确 `SKIP`：没有真实 systemctl 操作。Windows 薄壳和隧道只有静态检查，未动态运行。
- `BACKUP_RETENTION=BLOCKED`（超过五份时）：只报告 `BACKUP_RETENTION_BLOCKED` 并保留全部；原 v4.3 “七次后只剩五份”要求因权限裁剪未实现，不是 PASS。
- `PROD_ADAPTER=BLOCKED`、`REMOTE_WRITE=BLOCKED/NOT_RUN`：没有远端 transport、服务安装/reload/restart、备份删除实现或自动证据采集；`pull` 也不联网。

运行态 `providers.env`、`console_meta.json`、`managed_keys.json`、`ui.token`、`checkin.template.json` 绝不由源码同步覆盖。已有受跟踪的运行态样本未读、未改、未去跟踪；不能据此推断真实生产配置。前端一次性 secret 只在当前专用弹窗 DOM，关闭/导航等清空并取消晚到响应，不写 STATE/日志/storage/URL，不自动复制；普通配置使用 YOUR_GATEWAY_KEY。UI 隧道不转发网关 3425。实际浏览器视觉、Windows、真实部署及独立动态验收未通过；builder 自测不冒称独立通过。
