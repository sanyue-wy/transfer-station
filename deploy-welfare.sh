#!/usr/bin/env bash
# The only deployment implementation. This restricted revision is LOCAL ONLY.
# No remote transport, service mutation or backup deletion is implemented.
set +x
set -euo pipefail
umask 077

if [[ ${FORCE+x} || ${WITH_ENV+x} || ${WITH_META+x} ]]; then
  printf 'ARGUMENT_BLOCKED: FORCE/WITH_ENV/WITH_META are retired\n' >&2
  exit 64
fi
case "$#:${1-}" in
  1:--local-target) ;;
  1:--help)
    printf 'Usage: HOME=$(mktemp -d) ./deploy-welfare.sh --local-target\n'
    printf 'Only isolated local simulation is available; remote writes and pull are blocked.\n'
    exit 0 ;;
  0:|1:pull|1:--pull|1:--remote)
    printf 'REMOTE_WRITE_BLOCKED: real deployment and network pull are not implemented\n' >&2
    exit 78 ;;
  *) printf 'ARGUMENT_BLOCKED: only --local-target is accepted\n' >&2; exit 64 ;;
esac

source_file=${BASH_SOURCE[0]}
[[ ! -L "$source_file" ]] || { printf 'SOURCE_SYMLINK_BLOCKED\n' >&2; exit 1; }
source_dir=.
[[ "$source_file" != */* ]] || source_dir=${source_file%/*}
source_root=$(cd -- "$source_dir" && pwd -P)
# -I ignores Python path/user-site injection. The embedded program has no remote branch.
exec /usr/bin/python3 -I -B - "$source_root" <<'PY'
import configparser
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time


class DeployError(Exception):
    pass


def require(condition, code):
    if not condition:
        raise DeployError(code)


def note(value):
    print(value, flush=True)


SOURCE = Path(sys.argv[1])
CODE = ("add-provider.sh", "build-routes.sh", "README.md", "failover_drill.md",
        "ui/server.py", "ui/magpie_admin.py", "ui/index.html", "ui/welfare-ui.service")
PROTECTED = ("providers.env", "console_meta.json", "managed_keys.json", "ui.token",
             "checkin.template.json", "models_discovered.txt", "last_probe.json")
TRAPS = ("ssh", "scp", "systemctl", "sudo", "docker", "magpie")
CHILD = None
TEMP_CREDENTIALS = []
STAGE = "PREFLIGHT"


def below(path, parent):
    try:
        path.relative_to(parent)
        return path != parent
    except ValueError:
        return False


def no_links(path):
    for item in (path, *path.parents):
        if item.exists() or item.is_symlink():
            require(not item.is_symlink(), "SYMLINK_BLOCKED")


def owned(path, directory=False):
    no_links(path)
    info = path.lstat()
    require(info.st_uid == os.getuid(), "FOREIGN_OWNER_BLOCKED")
    require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode),
            "NONREGULAR_PATH_BLOCKED")
    if not directory:
        require(info.st_nlink == 1, "HARDLINK_BLOCKED")
    return info


def private_dir(path):
    require(below(path, HOME), "PATH_ESCAPE_BLOCKED")
    no_links(path)
    if not path.exists():
        path.mkdir(mode=0o700)
    info = owned(path, directory=True)
    require(stat.S_IMODE(info.st_mode) == 0o700, "DIRECTORY_NOT_PRIVATE")


def digest(stream):
    result = hashlib.sha256()
    for chunk in iter(lambda: stream.read(65536), b""):
        result.update(chunk)
    return result.hexdigest()


def snapshot(base):
    result = {}
    for path in (base, *sorted(base.rglob("*"))):
        info = path.lstat()
        is_dir = stat.S_ISDIR(info.st_mode)
        owned(path, directory=is_dir)
        with path.open("rb") if not is_dir else open(os.devnull, "rb") as stream:
            checksum = digest(stream) if not is_dir else None
        result[path.relative_to(base).as_posix()] = (
            is_dir, stat.S_IMODE(info.st_mode), info.st_size if not is_dir else 0,
            info.st_mtime_ns, checksum)
    return result


def protected_snapshot():
    result = {}
    for name in PROTECTED:
        path = TARGET / name
        if path.exists():
            info = owned(path)
            with path.open("rb") as stream:
                result[name] = (digest(stream), info.st_mtime_ns, stat.S_IMODE(info.st_mode))
        else:
            result[name] = None
    return result


def full_backup():
    before = snapshot(TARGET)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    fd, name = tempfile.mkstemp(prefix="welfare-predeploy-" + stamp + "-",
                               suffix=".tar.gz", dir=str(BACKUPS))
    backup = Path(name)
    note("BACKUP_PATH=" + str(backup))
    # Even an incomplete/failed archive is retained for inspection, never removed.
    with os.fdopen(fd, "wb") as stream:
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            archive.add(str(TARGET), arcname="welfare", recursive=True)
        stream.flush()
        os.fsync(stream.fileno())
    require(stat.S_IMODE(backup.stat().st_mode) == 0o600, "BACKUP_MODE_INVALID")
    # Consume gzip through EOF to verify its trailer as well as every tar member.
    with gzip.open(backup, "rb") as stream:
        while stream.read(65536):
            pass
    with tarfile.open(backup, "r:gz") as archive:
        members = archive.getmembers()
        expected = {"welfare" if rel == "." else "welfare/" + rel: data
                    for rel, data in before.items()}
        require(len(members) == len(expected), "BACKUP_MEMBER_COUNT_INVALID")
        require({item.name for item in members} == set(expected), "BACKUP_MEMBERS_INVALID")
        for item in members:
            is_dir, mode, size, mtime, checksum = expected[item.name]
            require(item.isdir() if is_dir else item.isfile(), "BACKUP_TYPE_INVALID")
            require(item.mode == mode and item.size == size, "BACKUP_METADATA_INVALID")
            require(abs(item.mtime - mtime / 1e9) < 0.000001, "BACKUP_MTIME_INVALID")
            if not is_dir:
                with archive.extractfile(item) as stream:
                    require(digest(stream) == checksum, "BACKUP_CONTENT_INVALID")
    require(snapshot(TARGET) == before, "BACKUP_SOURCE_CHANGED")
    note("BACKUP_COMPLETE=PASS mode=0600")
    note("ROLLBACK_LOCAL_CODE_ONLY=MANUAL backup=" + str(backup) + " target=" + str(TARGET))
    note("ROLLBACK_ALLOWLIST=" + ",".join(CODE))
    note("ROLLBACK_NOTE=inspect verified archive; restore only listed code; never extract runtime or whole tree")
    count = len(list(BACKUPS.glob("welfare-predeploy-*.tar.gz")))
    note("BACKUP_COUNT=" + str(count))
    if count > 5:
        note("BACKUP_RETENTION_BLOCKED count=" + str(count) + " kept=ALL")
    note("BACKUP_RETENTION=" + ("BLOCKED" if count > 5 else "NOT_NEEDED"))


def archive_checkin():
    old = [name for name in ("ui/checkin_manager.py", "checkin_state.json")
           if (TARGET / name).exists()]
    if not old:
        note("LEGACY_CHECKIN=SKIP already_absent")
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    archive = Path(tempfile.mkdtemp(prefix="legacy-checkin-" + stamp + "-", dir=str(BACKUPS)))
    note("LEGACY_ARCHIVE_PATH=" + str(archive))
    for name in old:
        src, dest = TARGET / name, archive / name
        owned(src)
        if dest.parent != archive:
            dest.parent.mkdir(mode=0o700, exist_ok=True)
        # No chmod or permission fallback before rename; a denial stops this action.
        src.rename(dest)
        dest.chmod(0o600)
    note("LEGACY_CHECKIN=ARCHIVED")


def run(args, *, cwd=None, timeout=15, env=None):
    return subprocess.run(args, cwd=str(cwd or SOURCE), env=env or ENV,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout, check=False)


def checked(args, code, **kwargs):
    require(run(args, **kwargs).returncode == 0, code)


def copy_code():
    private_dir(TARGET / "ui")
    for name in CODE:
        src, dest = SOURCE / "welfare" / name, TARGET / name
        owned(src)
        no_links(dest)
        if dest.exists():
            owned(dest)
        checked([str(BIN / "cp"), "--", str(src), str(dest)], "COPY_FAILED")
        owned(dest)
        dest.chmod(0o700 if name.endswith(".sh") else 0o600)
    # Only managed directory and code paths, never recursive chmod or runtime files.
    for path in (TARGET, TARGET / "ui"):
        path.chmod(0o700)
    note("SOURCE_ALLOWLIST=PASS runtime_overwrite=NONE")
    for path in (SOURCE / "deploy-welfare.sh", TARGET / "add-provider.sh", TARGET / "build-routes.sh"):
        checked([str(BIN / "bash"), "-n", str(path)], "SHELL_SYNTAX_FAILED")
    checked([sys.executable, "-I", "-B", "-m", "py_compile", str(TARGET / "ui/server.py")],
            "PY_COMPILE_FAILED")
    cache = TARGET / "ui/__pycache__"
    if cache.exists():
        cache.chmod(0o700)
        for path in cache.glob("server.*.pyc"):
            owned(path)
            path.chmod(0o600)
    # This intentionally imports the deployed UI directory, not the source tree.
    checked([sys.executable, "-E", "-s", "-B", "-c", "import server"], "IMPORT_FAILED",
            cwd=TARGET / "ui")
    note("LOCAL_SYNTAX_IMPORT=PASS")


def service_static():
    path = TARGET / "ui/welfare-ui.service"
    config = configparser.ConfigParser(interpolation=None)
    config.read(path, encoding="utf-8")
    expected = {
        "Unit": {"Description": "Welfare local pool gateway console", "After": "network.target"},
        "Service": {"Type": "simple", "Environment": "WELFARE_DIR=%h/us-ops/welfare",
                    "ExecStart": "/usr/bin/python3 %h/us-ops/welfare/ui/server.py --listen 127.0.0.1:3431",
                    "Restart": "on-failure", "MemoryMax": "96M", "UMask": "0077"},
        "Install": {"WantedBy": "default.target"}}
    require(set(config.sections()) == set(expected) and not config.defaults(), "SERVICE_CONFIG_INVALID")
    for section, values in expected.items():
        require(dict(config[section]) == {key.lower(): value for key, value in values.items()},
                "SERVICE_CONFIG_INVALID")
    note("SERVICE_CONFIG=PASS")
    if not (BIN / "systemd-analyze").exists():
        note("SYSTEMD_STATIC=SKIP reason=systemd-analyze_unavailable config=PASS")
        return
    result = run([str(BIN / "systemd-analyze"), "--user", "verify", str(path)], timeout=10)
    if result.returncode == 0:
        note("SYSTEMD_STATIC=PASS")
        return
    message = (result.stdout + result.stderr).decode("utf-8", "replace").lower()
    # Semantic/syntax validation above is mandatory even when no user bus exists.
    syntax_errors = ("unknown key", "unknown lvalue", "unknown section", "failed to parse",
                     "bad unit file setting", "assignment outside of section", "invalid argument")
    require(not any(value in message for value in syntax_errors), "SYSTEMD_VERIFY_FAILED")
    bus_errors = ("failed to connect to bus", "failed to connect to user bus",
                  "failed to lookup runtimedirectory", "failed to initialize manager: no such device or address",
                  "failed to initialize manager: no medium found")
    require(any(value in message for value in bus_errors), "SYSTEMD_VERIFY_FAILED")
    note("SYSTEMD_STATIC=SKIP reason=no_isolated_user_bus config=PASS")


def owned_listener(proc):
    if proc.poll() is not None:
        return False
    listeners = set()
    with open("/proc/net/tcp", encoding="ascii") as stream:
        for row in stream:
            fields = row.split()
            if len(fields) > 9 and fields[1] == "0100007F:0D6F" and fields[3] == "0A":  # 3439
                listeners.add(fields[9])
    sockets = set()
    for fd in Path("/proc/{}/fd".format(proc.pid)).iterdir():
        try:
            value = os.readlink(fd)
        except FileNotFoundError:
            continue
        if value.startswith("socket:["):
            sockets.add(value[8:-1])
    return proc.poll() is None and len(listeners) == 1 and listeners <= sockets


def health():
    global CHILD
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        # Match HTTPServer's reuse-address policy for our prior TIME_WAIT sockets;
        # this does not permit sharing an active listener (no SO_REUSEPORT).
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", 3439))
        except OSError:
            raise DeployError("PORT_3439_BUSY_OR_UNAVAILABLE") from None
    # GET state seeds missing groups and load_token chmods env. Use isolated STUB
    # runtime, never edit/restore the pre-existing target state to make tests pass.
    runtime = SCRATCH / "health-runtime"
    runtime.mkdir(mode=0o700)
    env = dict(ENV, WELFARE_DIR=str(runtime))
    log = SCRATCH / "health-child.log"
    TEMP_CREDENTIALS.extend((log, runtime / "ui.token"))
    with log.open("xb") as stream:
        CHILD = subprocess.Popen([sys.executable, "-E", "-s", "-B", str(TARGET / "ui/server.py"),
                                  "--listen", "127.0.0.1:3439"], cwd=str(TARGET / "ui"), env=env,
                                 stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                 close_fds=True)
    note("LOCAL_CHILD_PID=" + str(CHILD.pid))
    deadline = time.monotonic() + 10
    while not owned_listener(CHILD):
        require(CHILD.poll() is None, "OWN_CHILD_EXITED")
        require(time.monotonic() < deadline, "OWN_LISTENER_TIMEOUT")
        time.sleep(0.05)
    token = (runtime / "ui.token").read_text(encoding="ascii").strip()
    require(token and all(33 <= ord(char) <= 126 for char in token), "LOCAL_TOKEN_INVALID")
    fd, header_name = tempfile.mkstemp(prefix="health-header-", dir=str(SCRATCH))
    header = Path(header_name)
    TEMP_CREDENTIALS.append(header)
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        stream.write("X-Welfare-Token: " + token + "\n")
    fd, response_name = tempfile.mkstemp(prefix="health-response-", dir=str(SCRATCH))
    os.close(fd)
    response = Path(response_name)
    TEMP_CREDENTIALS.append(response)
    require(owned_listener(CHILD), "OWN_LISTENER_LOST")
    result = run([str(BIN / "curl"), "--disable", "--silent", "--noproxy", "*", "--proxy", "",
                  "--connect-timeout", "2", "--max-time", "5", "--max-redirs", "0", "--proto", "=http",
                  "-H", "@" + str(header), "--output", str(response), "--write-out", "%{http_code}",
                  "http://127.0.0.1:3439/api/state"], timeout=8, env=env)
    require(owned_listener(CHILD), "OWN_LISTENER_LOST")
    require(result.returncode == 0 and result.stdout == b"200", "API_HEALTH_NON_200")
    require(response.stat().st_size <= 1 << 20, "API_HEALTH_TOO_LARGE")
    data = json.loads(response.read_bytes())
    require(isinstance(data, dict) and isinstance(data.get("sites"), list)
            and isinstance(data.get("groups"), list) and isinstance(data.get("kpi"), dict)
            and data.get("security", {}).get("personalLocalModel") is False, "API_HEALTH_INVALID")
    note("HTTP_API_STATE=200 scope=LOCAL_STUB runtime=ISOLATED target_code=DEPLOYED")


def cleanup():
    if CHILD is not None:
        if CHILD.poll() is None:
            CHILD.terminate()
            try:
                CHILD.wait(timeout=3)
            except subprocess.TimeoutExpired:
                CHILD.kill()
                CHILD.wait(timeout=3)
        else:
            CHILD.wait(timeout=1)
    for path in TEMP_CREDENTIALS:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    note("LOCAL_CLEANUP=PASS owned_child_and_temporary_credentials_only")


def interrupted(signum, frame):
    raise DeployError("INTERRUPTED")


try:
    require(sys.platform == "linux" and sys.version_info >= (3, 9), "LINUX_PYTHON39_REQUIRED")
    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(signum, interrupted)
    raw_home = os.environ.get("HOME", "")
    HOME = Path(raw_home)
    require(HOME.is_absolute() and str(HOME) == raw_home and HOME.parent == Path("/tmp")
            and re.fullmatch(r"tmp\.[A-Za-z0-9_-]{6,}", HOME.name) is not None, "ISOLATED_MKTEMP_HOME_REQUIRED")
    require(HOME != Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(), "REAL_HOME_BLOCKED")
    info = owned(HOME, directory=True)
    require(stat.S_IMODE(info.st_mode) == 0o700, "HOME_NOT_PRIVATE")
    TARGET, BACKUPS = HOME / "us-ops/welfare", HOME / "us-backups"
    expected_env = {"WELFARE_DIR": TARGET, "TMPDIR": HOME / "tmp", "TMP": HOME / "tmp", "TEMP": HOME / "tmp",
                    "XDG_CONFIG_HOME": HOME / ".config", "XDG_DATA_HOME": HOME / ".local/share",
                    "XDG_CACHE_HOME": HOME / ".cache", "XDG_STATE_HOME": HOME / ".local/state",
                    "XDG_RUNTIME_DIR": HOME / ".run", "USERPROFILE": HOME}
    for name, path in expected_env.items():
        require(name not in os.environ or os.environ[name] == str(path), "ENV_PATH_ESCAPE_BLOCKED")
        no_links(path)
    require(not below(SOURCE, TARGET) and SOURCE != TARGET and not below(TARGET, SOURCE), "SOURCE_TARGET_OVERLAP")
    for name in CODE:
        owned(SOURCE / "welfare" / name)
    owned(SOURCE / "deploy-welfare.sh")
    for path in (TARGET, BACKUPS):
        no_links(path)
        if path.exists():
            snapshot(path)  # preflight rejects symlinks, special files and hardlink escape
    for path in (HOME / "us-ops", BACKUPS, HOME / "tmp", HOME / ".config", HOME / ".local",
                 HOME / ".local/share", HOME / ".cache", HOME / ".local/state", HOME / ".run", TARGET):
        private_dir(path)
    if (TARGET / "ui").exists():
        require(stat.S_IMODE(owned(TARGET / "ui", directory=True).st_mode) == 0o700, "DIRECTORY_NOT_PRIVATE")
    SCRATCH = Path(tempfile.mkdtemp(prefix="welfare-deploy-", dir=str(HOME / "tmp")))
    BIN = SCRATCH / "bin"
    BIN.mkdir(mode=0o700)
    for name in ("bash", "cp", "curl", "systemd-analyze"):
        path = Path("/usr/bin") / name
        if not path.is_file():
            require(name == "systemd-analyze", "LOCAL_TOOL_MISSING")
            continue
        (BIN / name).symlink_to(path)
    for name in TRAPS:
        path = BIN / name
        path.write_text("#!/bin/bash\nset +x\nprintf 'LOCAL_COMMAND_BLOCKED " + name + "\\n' >&2\nexit 97\n", encoding="ascii")
        path.chmod(0o700)
    ENV = {"HOME": str(HOME), "USERPROFILE": str(HOME), "PATH": str(BIN), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "WELFARE_MAGPIE_STUB": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    ENV.update({key: str(path) for key, path in expected_env.items()})
    note("LOCAL_PATH_PREFLIGHT=PASS real_home=UNTOUCHED")
    before = protected_snapshot()
    STAGE = "BACKUP"
    full_backup()
    STAGE = "LEGACY_ARCHIVE"
    archive_checkin()
    STAGE = "COPY_AND_SYNTAX"
    copy_code()
    STAGE = "SERVICE_STATIC"
    service_static()
    STAGE = "LOCAL_STUB_HEALTH"
    health()
    cleanup()
    CHILD = None
    require(protected_snapshot() == before, "RUNTIME_CHANGED")
    note("RUNTIME_BYTES_MTIME_MODE=UNCHANGED")
    note("API_VERIFY_OK scope=LOCAL_STUB port=3439")
    note("LOCAL_STUB_API=PASS")
    note("LOCAL_DEPLOY_SIM=PARTIAL remote_and_retention_requirements_not_satisfied")
    note("PROD_ADAPTER=BLOCKED")
    note("REMOTE_WRITE=BLOCKED/NOT_RUN")
except BaseException as exc:
    try:
        cleanup()
    except BaseException:
        note("LOCAL_CLEANUP=FAIL")
    code = str(exc) if isinstance(exc, DeployError) else type(exc).__name__
    note("LOCAL_DEPLOY_FAILED stage=" + STAGE + " code=" + code)
    note("REMOTE_WRITE=BLOCKED/NOT_RUN")
    sys.exit(1)
PY
