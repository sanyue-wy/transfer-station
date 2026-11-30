# 当前门禁：受限本地阶段二，Windows / 真实部署未验

> **下方折叠的旧手册整份历史作废，不是当前操作指令。** 其中旧 `env` / `meta` / `FORCE`、签到接口验收、SSH 上传/覆盖/回滚/重启代码和 Git 提交建议全部不适用于本轮；不要复制执行。旧 722/69/259 等数字只保留为历史记录，不能算本轮测试或当前 v4.3 验收。

- 当前分支 `feat/remote-pool-gateway`，在 `e3b2771` 上继续本地增量；不回退、不 stage/commit/push，不动用户删除与未跟踪提示词。
- 当前唯一逻辑为 `deploy-welfare.sh`，只允许 Linux 的 `--local-target` 假 HOME 模拟。`deploy-welfare.bat` 已改为 Git Bash / WSL 选择、参数/退出码薄壳；默认真实入口与 `pull` 非零 `REMOTE_WRITE_BLOCKED`，不是下方旧默认上传流程。
- 备份完整验证、旧签到归档、白名单 cp、运行态不覆盖、语法/import、systemd 静态检查与自有 3439 STUB 由 `tests/test_deploy.py` 验证。七次模拟必须保留七份；超过五份 `BACKUP_RETENTION_BLOCKED`，不裁剪/删除/隐藏，五份要求未完成。
- 成功标记仅为 `API_VERIFY_OK scope=LOCAL_STUB port=3439`，`LOCAL_DEPLOY_SIM=PARTIAL`；service 只有 `SYSTEMD_STATIC=PASS/SKIP`。没有总体 `VERIFY_OK`、没有远端安装/reload/restart 或真实 3431/3439 验收。
- 新 `welfare-ui.bat` 只有纯 SSH 本地转发源文本，没有远端启动或杀进程；本轮未运行，当前机禁止跨机。旧依靠关窗重启远端进程的建议已作废。
- 阶段二已在原 index 把第五视图替换为统一密钥，仍六视图/原双主题；签到调用已移除。Provider 仅受控本地草稿/OpenAI 缺失对象新建/确认移除；三协议/models/已有配置原生替换仍 503。Keys/Groups 仅显式服务端 admin 门禁开放，默认真实关闭。mock/源码不证明实际生产版本；浏览器视觉、Windows 及真实部署均未通过。
- 当前用户手动发布、私有备份、无 TTY/服务/隧道及明确选包回滚的独立清单为 `生产手动发布与验收清单.md`，真实命令本轮未执行；它不恢复下方旧稿效力。
- Windows CMD、Git Bash/WSL 传参/退出码、OpenSSH 隧道与 NTFS ACL 本机仅静态核对，**均未动态实测**。本地 Linux 命令、分项门禁及回滚范围以 [本地编辑与远程部署.md](本地编辑与远程部署.md) 和 [contracts/api.md](contracts/api.md) 为准。

<details>
<summary>历史作废全文：仅供追溯，所有命令与验收标准均不得用于当前执行</summary>

# 历史：阶段二 Windows 手工部署与验收（已作废）

## 1. 交付状态与边界

- 本文是后续由操作者在 **Windows CMD** 执行的手册，不代表已经部署。编写阶段未执行 SSH、SCP、联网、远端验证或回滚。
- 本地已建立分支 `feat/checkin-console-v3`，未 staging、未 commit、未 push。Git 身份尚未配置，不能猜造身份；身份阻塞不影响文档和其他本地交付。
- **用户已接受的例外：备份暂不自动清理。** 时间戳备份全部保留，旧备份仅供人工核对处理；不声称实现了“仅保留最近 5 份”。
- 本机处于隔离环境，不能从此 Linux 主机连接美国机或本地电脑。下述 SSH 只能由操作者之后在自己的 Windows 侧发起。
- 不使用浏览器自动化，不安装依赖，不做真实签到，不发 POST/DELETE，不自动重启控制台或任何服务。
- 验证进程只使用 `127.0.0.1:3439`，冲突时只顺延 `3440–3449`。不探测、请求、复用或终止 `3431` 上的旧控制台。

## 2. Windows CMD：默认部署

先进入本机仓库根目录，确认 `deploy-welfare.bat` 与 `welfare` 文件夹同级。使用已配置的 Windows OpenSSH 和 `LightsailUS` 主机别名；不需要本地 Bash 或本地 Python。

```bat
deploy-welfare.bat
set "DEPLOY_RC=%ERRORLEVEL%"
echo DEPLOY_EXIT=%DEPLOY_RC%
```

脚本默认有 `pause`，按键退出后再记录退出码。用于已有批处理时可改用 `call deploy-welfare.bat nopause`，仍然是不带 `env` / `meta` 的默认上传模式。

必须同时满足：

1. 输出实际的 `BACKUP_PATH: ...`，且远端备份步骤成功。记录这条**真实绝对路径**，不要凭日期猜备份文件名；同秒重名会拒绝覆盖，失败时也可能已有未完成归档，必须人工检查。
2. 所有传输和远端检查完成，最后出现 `VERIFY_OK`。这代表部署脚本内的 shell 语法、两个 Python 模块编译、Magpie groups 只读检查以及真实 `import checkin_manager, server` 全部成功。
3. 最终 `DEPLOY_EXIT=0`。任何非零值、`[STOP]` 或 `[FAIL]` 都应停止，不继续后面的验收，更不能仅凭早先某行成功信息判定部署成功。

默认上传不包括 `providers.env`、`checkin.template.json`、`console_meta.json`、`checkin_state.json`、`ui.token` 或远端快照目录。不要为通过验收擅自追加 `env`、`meta` 或 `FORCE`：后两份元数据和凭据属于线上运行状态。

## 3. 一次 SSH 会话完成独立临时端口验证

### 3.1 保存和执行方式

将下一节完整 Python 代码保存为 Windows 临时目录中的 `%TEMP%\welfare-verify.py`，编码为 UTF-8，确认没有误存成 `.py.txt`。代码只要求远端 Python 3 标准库及 Ubuntu 的 `/proc`，不需要 Windows Python。

从 **Windows CMD** 执行：

```bat
ssh -T LightsailUS "python3 -" < "%TEMP%\welfare-verify.py"
set "VERIFY_RC=%ERRORLEVEL%"
echo VERIFY_EXIT=%VERIFY_RC%
```

`<` 在双引号之外，由本地 CMD 把本地脚本送入 SSH 标准输入；远端 `python3 -` 从该输入执行。`-T` 禁止分配伪终端，避免终端转换影响脚本。这不是 PowerShell 语法，不要换成 POSIX here-document，也不要把本地重定向放进远端命令双引号。脚本的子进程使用 `DEVNULL` 作为 stdin，不会争用传来的 Python 源码。

成功要求：两个 `API_OK`、`CONFIG_UNCHANGED=YES`、最后 `REMOTE_ACCEPT_OK`，并且 `VERIFY_EXIT=0`。任一失败即停止，不打印服务器日志或响应正文寻找 token。无可用端口时直接失败，不扩大端口范围、不复用已有服务。

### 3.2 完整验证脚本

```python
import ast
import errno
import hashlib
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from datetime import date

PORTS = range(3439, 3450)
RUNTIME_FILES = (
    "providers.env", "console_meta.json", "checkin.template.json",
    "checkin_state.json", "ui.token",
)
LIMIT = 4 * 1024 * 1024
HTTP_TIMEOUT = 360


class VerifyError(Exception):
    pass


def read_limited(path, limit=LIMIT):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise VerifyError("INPUT_TOO_LARGE")
    return data


def fingerprints(base):
    result = {}
    for name in RUNTIME_FILES:
        try:
            with (base / name).open("rb") as stream:
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
        except FileNotFoundError:
            result[name] = (False, None)
        else:
            result[name] = (True, digest.digest())
    return result


def preflight(base):
    ui = base / "ui"
    required = (
        ui / "server.py", ui / "checkin_manager.py", ui / "index.html",
        base / "providers.env", base / "console_meta.json",
        base / "checkin.template.json", base / "ui.token",
    )
    if sys.platform != "linux" or not base.is_dir() or not ui.is_dir():
        raise VerifyError("LINUX_OR_PROJECT_PATH_MISSING")
    for path in required:
        if not path.is_file():
            raise VerifyError("REQUIRED_FILE_MISSING")
        with path.open("rb"):
            pass
    if not Path(sys.executable).is_file():
        raise VerifyError("PYTHON_EXECUTABLE_MISSING")
    if not Path("/proc/self/fd").is_dir():
        raise VerifyError("PROC_FD_UNAVAILABLE")
    with open("/proc/net/tcp", "r", encoding="ascii") as table:
        table.readline()
    # The existing server chmods this file at startup: require no mode change.
    if stat.S_IMODE((base / "providers.env").stat().st_mode) != 0o600:
        raise VerifyError("ENV_MODE_NOT_0600_STOP_BEFORE_START")
    source = read_limited(ui / "server.py").decode("utf-8")
    tree = ast.parse(source)
    assignments = [
        node.value for node in tree.body if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "DEFAULT_GROUPS"
                for target in node.targets)
    ]
    if len(assignments) != 1:
        raise VerifyError("DEFAULT_GROUPS_NOT_A_SINGLE_LITERAL")
    presets = ast.literal_eval(assignments[0])
    if not isinstance(presets, list) or not presets:
        raise VerifyError("PRESET_DEFINITION_INVALID")
    if any(not isinstance(item, dict) or not isinstance(item.get("id"), str)
           for item in presets):
        raise VerifyError("PRESET_DEFINITION_INVALID")
    meta = json.loads(read_limited(base / "console_meta.json"))
    if not isinstance(meta, dict) or not isinstance(meta.get("groups"), dict):
        raise VerifyError("META_GROUPS_INVALID")
    if not isinstance(meta.get("custom_sites"), dict):
        raise VerifyError("META_CUSTOM_SITES_INVALID")
    if any(item["id"] not in meta["groups"] for item in presets):
        # GET /api/state would otherwise seed and write console_meta.json.
        raise VerifyError("PRESETS_MISSING_WOULD_SEED_STOP_FOR_MANUAL_DECISION")
    if any(not isinstance(item, dict) for item in meta["groups"].values()):
        raise VerifyError("META_GROUP_RECORD_INVALID")
    template = json.loads(read_limited(base / "checkin.template.json"))
    if not isinstance(template, dict) or not isinstance(template.get("sites"), dict):
        raise VerifyError("CHECKIN_TEMPLATE_INVALID")
    if (base / "checkin_state.json").exists():
        if not isinstance(json.loads(read_limited(base / "checkin_state.json")), dict):
            raise VerifyError("CHECKIN_STATE_INVALID")
    if "__TOKEN__" not in read_limited(ui / "index.html").decode("utf-8"):
        raise VerifyError("HTML_TOKEN_PLACEHOLDER_MISSING")
    token = read_limited(base / "ui.token", 4096).decode("ascii").strip()
    if not token or any(not 33 <= ord(char) <= 126 for char in token):
        raise VerifyError("TOKEN_MISSING_OR_INVALID_STOP_BEFORE_START")
    return token


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                return False
            raise VerifyError("PORT_PREFLIGHT_FAILED") from None
    return True


def owned_listener(proc, port):
    if proc.poll() is not None:
        return None
    address = "0100007F:{:04X}".format(port)
    listeners = set()
    with open("/proc/net/tcp", "r", encoding="ascii") as table:
        next(table, None)
        for row in table:
            fields = row.split()
            if len(fields) > 9 and fields[1] == address and fields[3] == "0A":
                listeners.add(fields[9])
    owned = set()
    for fd in Path("/proc/{}/fd".format(proc.pid)).iterdir():
        try:
            target = os.readlink(fd)
        except FileNotFoundError:
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            owned.add(target[8:-1])
    if proc.poll() is None and len(listeners) == 1 and listeners <= owned:
        return next(iter(listeners))
    return None


def wait_listener(proc, port):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return None
        inode = owned_listener(proc, port)
        if inode is not None:
            return inode
        time.sleep(0.1)
    raise VerifyError("OWN_LISTENER_STARTUP_TIMEOUT")


def get_json(proc, port, inode, token, path):
    if owned_listener(proc, port) != inode:
        raise VerifyError("OWN_LISTENER_LOST_BEFORE_REQUEST")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=HTTP_TIMEOUT)
    try:
        connection.request("GET", path, headers={"X-Welfare-Token": token})
        response = connection.getresponse()
        body = response.read(LIMIT + 1)
        if response.status != 200 or len(body) > LIMIT:
            raise VerifyError("HTTP_STATUS_OR_RESPONSE_SIZE_INVALID")
        if response.getheader("Content-Type", "").split(";", 1)[0].lower() != "application/json":
            raise VerifyError("RESPONSE_NOT_JSON")
        value = json.loads(body)
    finally:
        connection.close()
    if owned_listener(proc, port) != inode:
        raise VerifyError("OWN_LISTENER_LOST_AFTER_REQUEST")
    if not isinstance(value, dict):
        raise VerifyError("RESPONSE_NOT_OBJECT")
    return value


def validate_json(path, data):
    if path == "/api/state":
        fields = {"sites": list, "groups": list, "security": dict,
                  "kpi": dict, "gateway": str}
        if any(type(data.get(key)) is not kind for key, kind in fields.items()):
            raise VerifyError("STATE_FIELDS_INVALID")
        numbers = ("sites_total", "sites_key", "sites_connected",
                   "groups_total", "groups_present", "upstream_ok")
        if any(type(data["kpi"].get(key)) is not int for key in numbers):
            raise VerifyError("STATE_KPI_INVALID")
        if data["security"].get("personalLocalModel") is not False:
            raise VerifyError("PERSONAL_LOCAL_MODEL_RED_LINE")
        if not isinstance(data["security"].get("limit"), dict):
            raise VerifyError("SECURITY_LIMIT_FIELDS_INVALID")
    else:
        fields = {"today": str, "timezone": str, "sites": list,
                  "noDailyCheckin": list, "logs": list, "kpi": dict}
        if any(type(data.get(key)) is not kind for key, kind in fields.items()):
            raise VerifyError("CHECKIN_FIELDS_INVALID")
        date.fromisoformat(data["today"])
        if data["timezone"] != "UTC+08:00":
            raise VerifyError("CHECKIN_TIMEZONE_INVALID")
        numbers = ("total", "todayChecked", "remaining", "httpEnabled",
                   "manualOnly", "pendingTest", "noDaily")
        if any(type(data["kpi"].get(key)) is not int for key in numbers):
            raise VerifyError("CHECKIN_KPI_INVALID")
        for site in data["sites"]:
            if (not isinstance(site, dict) or not isinstance(site.get("id"), str)
                    or site["id"] == "no_daily_checkin"
                    or type(site.get("todayChecked")) is not bool
                    or type(site.get("streak")) is not int):
                raise VerifyError("CHECKIN_SITE_FIELDS_INVALID")


def cleanup(proc, log_path):
    child_ok = log_ok = True
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=8)
            else:
                proc.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            child_ok = False
    if log_path is not None:
        try:
            os.unlink(log_path)
        except FileNotFoundError:
            pass
        except OSError:
            log_ok = False
    if not child_ok or not log_ok:
        raise VerifyError("OWN_CHILD_OR_TEMP_LOG_CLEANUP_FAILED")


def verify_service(base, token):
    environment = os.environ.copy()
    environment["WELFARE_DIR"] = str(base)
    environment.pop("WELFARE_MAGPIE_STUB", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    for port in PORTS:
        if not port_free(port):
            print("PORT_BUSY_SKIP={}".format(port), flush=True)
            continue
        proc = None
        log_path = None
        try:
            fd, log_path = tempfile.mkstemp(prefix="welfare-verify-", suffix=".log")
            with os.fdopen(fd, "wb") as log:
                proc = subprocess.Popen(
                    [sys.executable, "-E", "-s", "-B", str(base / "ui" / "server.py"),
                     "--listen", "127.0.0.1:{}".format(port)],
                    cwd=str(base / "ui"), env=environment,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    close_fds=True,
                )
            print("VERIFY_CHILD_PORT={} PID={}".format(port, proc.pid), flush=True)
            inode = wait_listener(proc, port)
            if inode is None:
                if not port_free(port):
                    print("PORT_BUSY_RACE_SKIP={}".format(port), flush=True)
                    continue
                raise VerifyError("CHILD_EXITED_BEFORE_LISTENING")
            for path in ("/api/state", "/api/checkin/state"):
                data = get_json(proc, port, inode, token, path)
                validate_json(path, data)
                print("API_OK {}".format(path), flush=True)
            return
        finally:
            cleanup(proc, log_path)
    raise VerifyError("NO_FREE_PORT_IN_ALLOWED_RANGE")


def interrupted(signum, frame):
    raise VerifyError("INTERRUPTED")


def main():
    for signum in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, interrupted)
    base = Path.home() / "us-ops" / "welfare"
    before = fingerprints(base)
    try:
        token = preflight(base)
        verify_service(base, token)
    finally:
        unchanged = fingerprints(base) == before
        print("CONFIG_UNCHANGED={}".format("YES" if unchanged else "NO"), flush=True)
        if not unchanged:
            raise VerifyError("RUNTIME_FILES_CHANGED_NO_AUTOMATIC_REPAIR")
    print("REMOTE_ACCEPT_OK", flush=True)


if __name__ == "__main__":
    try:
        main()
    except VerifyError as exc:
        # Only the fixed codes above are printed, never raw responses or logs.
        print("REMOTE_ACCEPT_FAIL {}".format(exc), file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        print("REMOTE_ACCEPT_FAIL {}".format(type(exc).__name__), file=sys.stderr)
        sys.exit(1)
```

### 3.3 安全口径与失败处理

- 先检查工程、Python、`/proc`、源码/模块/页面/凭据和元数据路径；token 必须已存在且非空，不替用户生成 token。
- 只通过 AST 读取 `DEFAULT_GROUPS` 字面量，不导入 `server`。若线上元数据缺失 preset groups，则在启动前停止，明确提示正常 `/api/state` 会 seed 写配置，由操作者另行决定，脚本不修复它。
- 对五个运行态文件记录“存在状态 + SHA256”，验证结束后比较；**不输出文件内容、token、配置值或散列**。签到状态原来不存在也会纳入比较，意外新建会失败。并发人工改配置同样会导致保守失败，不自动回滚这些改动。
- 当前真实 `server.py` 启动时仍会调用 `chmod providers.env 0600`。脚本要求其权限原来就是 `0600`，避免改变权限值；不声称完全没有文件元数据系统调用。`-B` 与 `PYTHONDONTWRITEBYTECODE=1` 防止本轮新增 pycache。
- 先 bind 检查空闲，再通过 `/proc/net/tcp` 的监听 socket inode 与新 `Popen.pid` 的 fd 对应确认所有权。每次请求前后再次核实，避免端口竞争时误测旧服务。无权读取 `/proc` 时失败，不降级为“端口能通就算成功”。
- 两次请求仅访问选中的本机回环端口，通过 `X-Welfare-Token` header 鉴权；不把 token 放入 URL、命令行参数或环境变量，不打印响应正文或子进程日志。`http.client` 不使用环境代理、不自动跟随重定向。
- `finally` 仅停止该脚本创建的 `Popen`，必要时只对这个对象调用 `kill()`，并仅删除它用 `mkstemp` 创建的日志。不按进程名杀进程，不操作其他控制台，不清理任何备份。主机掉电或 SIGKILL 等无法保证 finally 执行，不能用批量杀进程命令补救。
- `/api/state` 会执行已有 Magpie 只读查询，可能等待数分钟；此验证不代表所有上游可用，也不代替真实签到测试。不要为了缩短等待改成 stub 模式。
- `REMOTE_ACCEPT_FAIL`、`CONFIG_UNCHANGED=NO`、清理失败或非零退出码都不应放行。检查实际部署版本、文件路径、权限和配置结构；不要粘贴 token、env、日志或原始响应到聊天中。

## 4. 人工验收与旧窗口

自动验证结束后，临时进程已退出。若已有 `3431` 旧控制台，只有操作者**关闭原 `welfare-ui.bat` 窗口，再重新打开**，才会加载新版代码；本文和验证脚本不替用户关闭或重启它。

人工检查浅色/青曜深色切换、侧边栏六个视图、渠道及路由原功能、签到页展示与配置抽屉。线上验收默认只读，不输入 Cookie，不点击真实签到/HTTP 实测或保存按钮；增删改、打卡和 mock origin 的自动化功能验收以本地隔离测试结果为准。不要因旧窗口仍展示旧页面而复用旧进程充当本次临时端口验收。

## 5. 回滚：默认仅恢复代码，保留当前凭据与运行态

### 5.1 先只读核对真实备份

仅在决定回滚时，由 Windows 操作者另开一个交互式 SSH 会话：

```bat
ssh -t LightsailUS
```

**下面的块只在登录后的 Ubuntu shell 执行，不是 CMD。** 验证脚本的一次 SSH 会话要求不涉及这个另行人工决定的回滚会话。

```sh
printf 'Paste the exact BACKUP_PATH recorded during deployment: '
IFS= read -r BACKUP_PATH
case "$BACKUP_PATH" in
  "$HOME"/us-backups/welfare-predeploy-*.tar.gz) ;;
  *) printf 'STOP: unexpected archive path\n'; exit 1 ;;
esac
[ -f "$BACKUP_PATH" ] && [ -r "$BACKUP_PATH" ] || exit 1
tar -tzf "$BACKUP_PATH" || exit 1
```

不填示例日期，不把最新排序结果自动当作目标。必须由操作者确认选中的是期望版本、不是失败部署产生的不完整包。接着只读检查四个必需代码成员：

```sh
python3 -E -s -B -c '
import sys, tarfile
required = ("welfare/add-provider.sh", "welfare/build-routes.sh",
            "welfare/ui/server.py", "welfare/ui/index.html")
optional = "welfare/ui/checkin_manager.py"
with tarfile.open(sys.argv[1], "r:gz") as archive:
    members = archive.getmembers()
    for name in required + (optional,):
        found = [m for m in members if m.name == name]
        if not found and name == optional:
            print("OPTIONAL_MODULE_ABSENT")
            continue
        if len(found) != 1 or not found[0].isfile():
            raise SystemExit("STOP: required/optional code member missing, duplicated or not regular")
        print("CODE_MEMBER_OK " + name)
print("ARCHIVE_CODE_OK")
' "$BACKUP_PATH"
```

只有退出为 0、出现 `ARCHIVE_CODE_OK` 且每个必需成员确认正常才继续。这里不会导入代码或提取配置，也不显示配置内容。

### 5.2 明确确认后，提取白名单代码到隔离目录

保持同一个 Ubuntu shell 中的 `BACKUP_PATH`。先由操作者关闭自己的旧控制台窗口，避免恢复过程中有用户写入；不运行任何按端口或进程名杀进程的命令。

```sh
printf 'Type RESTORE_CODE_ONLY to stage the selected archive: '
IFS= read -r CONFIRM
[ "$CONFIRM" = RESTORE_CODE_ONLY ] || exit 1
umask 077
STAGE=$(mktemp -d "$HOME/us-backups/welfare-code-stage.XXXXXXXX") || exit 1
CODE_FILES='welfare/add-provider.sh welfare/build-routes.sh welfare/ui/server.py welfare/ui/index.html'
if tar -tzf "$BACKUP_PATH" | grep -Fx 'welfare/ui/checkin_manager.py' >/dev/null; then
  CODE_FILES="$CODE_FILES welfare/ui/checkin_manager.py"
fi
# CODE_FILES is a fixed allowlist above; deliberate word splitting selects only these paths.
tar -xzf "$BACKUP_PATH" -C "$STAGE" -- $CODE_FILES || exit 1
for rel in $CODE_FILES; do
  [ -f "$STAGE/$rel" ] && [ ! -L "$STAGE/$rel" ] || exit 1
done
bash -n "$STAGE/welfare/add-provider.sh" || exit 1
bash -n "$STAGE/welfare/build-routes.sh" || exit 1
python3 -E -s -B -c '
import ast, pathlib, sys
ui = pathlib.Path(sys.argv[1])
source = (ui / "server.py").read_text(encoding="utf-8")
tree = ast.parse(source)
needed = any(
    (isinstance(node, ast.Import) and any(a.name == "checkin_manager" for a in node.names))
    or (isinstance(node, ast.ImportFrom) and node.module == "checkin_manager")
    for node in ast.walk(tree)
)
if needed and not (ui / "checkin_manager.py").is_file():
    raise SystemExit("STOP: archived server requires a missing module")
compile(source, str(ui / "server.py"), "exec")
if (ui / "checkin_manager.py").is_file():
    compile((ui / "checkin_manager.py").read_text(encoding="utf-8"), "checkin_manager.py", "exec")
print("STAGED_CODE_SYNTAX_OK")
' "$STAGE/welfare/ui" || exit 1
printf 'Staged code only: %s\n' "$STAGE"
```

若旧包没有 `checkin_manager.py` 且旧 server 不引用它，可以继续；线上现存模块保留，不补造、不删除。若旧 server 引用了它但包中没有，必须停止，不能依赖线上残留模块混搭。

### 5.3 再确认后覆盖明确代码路径

下面会实际恢复代码，不应与部署/前端写入并行。先保存当前同一白名单代码到新的隔离目录，再逐个安装所选版本；没有任何整包解压到线上目录的命令。

```sh
printf 'Type APPLY_CODE_ONLY to overwrite only the staged code files: '
IFS= read -r CONFIRM
[ "$CONFIRM" = APPLY_CODE_ONLY ] || exit 1
BEFORE=$(mktemp -d "$HOME/us-backups/welfare-code-before-restore.XXXXXXXX") || exit 1
for rel in $CODE_FILES; do
  [ ! -L "$HOME/us-ops/$rel" ] || exit 1
  if [ -e "$HOME/us-ops/$rel" ]; then
    [ -f "$HOME/us-ops/$rel" ] || exit 1
    mkdir -p "$BEFORE/$(dirname "$rel")" || exit 1
    cp -p -- "$HOME/us-ops/$rel" "$BEFORE/$rel" || exit 1
  fi
done
printf 'Current code retained at: %s\n' "$BEFORE"
for rel in $CODE_FILES; do
  case "$rel" in *.sh) MODE=700 ;; *) MODE=600 ;; esac
  install -m "$MODE" -- "$STAGE/$rel" "$HOME/us-ops/$rel" || exit 1
done
printf 'CODE_ONLY_RESTORE_DONE; no service restarted\n'
```

恢复范围仅为上面确认过的脚本、后端、HTML，及归档存在时的签到模块；不恢复文档，不自动执行脚本，不改变 Magpie 容器内的 provider/group/限额等运行态。临时 staging 和恢复前代码备份全部保留供人工核对，不自动删除。

**始终保留当前的 `providers.env`、`checkin.template.json`、`console_meta.json`、`checkin_state.json`、`ui.token`。** 因此旧代码面对的是当前元数据/凭据/打卡记录，不会自动回到备份时刻的业务状态，旧前端可能不认识新字段，必须人工评估兼容性。不得用整包恢复来“顺手修复”这种差异。若确实需要恢复凭据或运行态，那是另一项有覆盖风险的人工决策，不在本默认方案内。

恢复是逐文件操作，不是事务；中途失败需停下，结合 `BEFORE` 中的当前代码副本人工确认，不盲目重跑、不删除备份。需要重启控制台时仍由操作者关闭并重开 `welfare-ui.bat`，不由脚本操作 `3431`。很旧的代码没有签到路由时，第三节新版接口验收会按预期失败，不能伪称回滚后的旧版本也通过新版接口验收。

## 6. Git 版本管理：身份恢复后再做精确提交

当前实际分支为 `feat/checkin-console-v3`，未暂存、未提交。没有可用真实身份时保持如此：不猜姓名/email，不从旧提交或系统账户拼凑，不擅自设置 git config。由仓库操作者提供或恢复真实身份后，重新检查分支、工作树及暂存区。

以下是之后的**两次本地提交建议，不是已执行结果**。禁止 `git add .`；若暂存区原来已有其他人的内容，先停止并由操作者处理，不替其 reset。只在准确文件清单和 staged diff 检查通过后提交，不推送。

阶段一检查点，仅 5 个文件：

```bat
git status --short
git branch --show-current
git diff --cached --name-only
git add -- .gitignore deploy-welfare.bat welfare/ui/server.py welfare/ui/checkin_manager.py "Transfer-Station-Agent群执行提示词-v3-终版.md"
git diff --cached --check
git diff --cached --stat
git diff --cached --name-only
```

逐行在本地核对 staged diff，确认只有这五个文件、没有明显秘密，且没有任何 env/token/签到状态/远端快照或未知用户改动。不要把秘密原值粘贴到聊天或日志。确认后才执行：

```bat
git -c user.useConfigOnly=true commit -m "feat: add check-in backend and harden deployment" -m "Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

阶段二前端与手册，仅在固定 C 的修改完成并经独立测试/复核后，建议另做 2 文件提交：

```bat
git status --short
git diff --cached --name-only
git add -- welfare/ui/index.html "阶段二-Windows部署与验收.md"
git diff --cached --check
git diff --cached --stat
git diff --cached --name-only
```

同样本地核对 staged diff 和准确清单后：

```bat
git -c user.useConfigOnly=true commit -m "feat: refresh check-in console and document acceptance" -m "Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

`user.useConfigOnly=true` 只作用于该次命令，不写配置，防止 Git 自动猜造身份。任何身份报错都停止，不补假身份、不 amend、不改写历史。实际提交后再记录真实 SHA 和剩余工作树状态；本文不填写不存在的 commit。没有 push 授权，不推送。

## 7. 验证记录与诚实交付

- 本文内完整的远端验收/回滚流程未执行；已完成本地语法与安全静态检查，并补充了下述提取函数的本地受控检查，不能等同真实部署或回滚。
- 当前环境没有 Windows CMD/Wine，**未做 Windows 动态测试**。CMD 重定向和远端执行形式已静态核对，不把静态核对写成实测成功。
- **没有远端部署、远端 import 或临时端口实测结果**。需操作者在 Windows 执行后，记录实际 `BACKUP_PATH`、部署退出码/`VERIFY_OK`、临时端口和两个 API 的结果、`CONFIG_UNCHANGED`、验收退出码。
- 本地隔离自动化验收结果与远端验收分开记录；任何尚未运行的项目保持“未验证”，不以手册存在代替真实通过。

### 2026-11-29：已核验的本地记录

- **A 重建后端隔离回归：722/722 断言通过，0 失败。**
- **手册受控检查：69/69 断言通过，0 失败。** 范围仅为从手册提取的函数、合成文件、假 Popen、本机自有随机 socket 及自身 `/proc` 归属检查；未执行本文 `main()` 或完整远端验收/回滚流程。
- 后端源码 hash 未变、手册既有代码块未变，因此上述 **722/69 沿用已核验结果，不宣称本轮重跑**。
- **修复前历史：** C 自测曾为 114/114 modeled-DOM + 107/107 静态，共 221 项；A 使用原 259 断言独立验收时曾为 **255/259**，4 项暴露了同源迟到 export 抢占缺陷。C 以最小 layer 代际修复处理后，再交 A 使用未改的原断言复验；不隐去原失败，也不通过降低断言门槛掩盖问题。
- **C 最终固定版自测：128/128 modeled-DOM 行为断言、107/107 HTML/JS 语法与静态断言，共 235 项。** modeled-DOM 使用 queued close 与 mock 本地 API，无浏览器或真实网络；这是 C 自测，与 A 的独立验收分别记录。
- 最终 `welfare/ui/index.html` 固定版为 **656 行、76162 bytes**，SHA256：`93112b5915d53735afaa0f0eb7c5d680894e72cd9ff88492f166196e7aa377f9`。浅色主按钮局部对比度为 **4.880:1**，仅为声明 CSS 的局部算术检查，无原生渲染，**不是整页 AA 认证**。
- **A 最终独立前端复验：复用未改的原 259 断言，259/259 通过，`failures=[]`。** 包括隔离临时 `HOME` / `WELFARE_DIR`、stub + 预加载 guard 下最终复制版 `server.py` 的真实 `__main__` 根服务 **16/16**，覆盖鉴权 200/401、恶意 Host 403、token 注入及六视图；16 项属于 259 项之内，不额外累加。
- 上述数值是各自的断言/检查项统计，不是独立业务用例数，也不将不同报告简单相加作为去重后的业务覆盖数。queued-close 只是本地时序条件模型，不代表原生浏览器调度或完整键盘/焦点实测；这些本地检查没有执行 SSH、部署、真实回滚、真实公益站请求、浏览器或 Windows CMD 动态运行。
- 主控已核对最终本地汇总、短日志及固定源码 SHA；临时产物由各自 owner 按精确路径清理，可能不再可用，不作为仓库永久存在或可重跑的测试入口。

</details>
