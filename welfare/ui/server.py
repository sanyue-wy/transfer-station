#!/usr/bin/env python3
# welfare-ui — local web console for ~/us-ops/welfare (Welfare Console v2).
#
# Runs on the US node, bound to 127.0.0.1 only, reached through an SSH tunnel
# from the local PC (welfare-ui.bat). Standard library only.
#
# Security:
#   * bind 127.0.0.1 (never 0.0.0.0 / never public);
#   * every request needs the token in ~/us-ops/welfare/ui.token (600);
#   * Host must be 127.0.0.1/localhost (DNS-rebinding guard);
#   * writes need Content-Type: application/json + the token header;
#   * only fixed commands run; ids, modes and numbers are validated;
#   * API keys live in providers.env (600) and are NEVER returned or logged:
#     state only reports hasKey; all command output is scrubbed of sk- tokens.
#   * personalLocalModel=true is refused with HTTP 400 (1.6 GB RAM on a 2 GB box).

import argparse
import errno
import fnmatch
import ipaddress
import math
import socket
import tempfile
import urllib.error
import urllib.request
import json
import os
import re
import secrets
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


HOME = os.path.expanduser("~")
WELFARE = os.path.expanduser(os.environ.get("WELFARE_DIR") or os.path.join(HOME, "us-ops", "welfare"))
MAGPIE_STUB = os.environ.get("WELFARE_MAGPIE_STUB") == "1"
UI_DIR = os.path.join(WELFARE, "ui")
ENVF = os.path.join(WELFARE, "providers.env")
MODELS = os.path.join(WELFARE, "models_discovered.txt")
META = os.path.join(WELFARE, "console_meta.json")
MANAGED = os.path.join(WELFARE, "managed_keys.json")
LAST_PROBE = os.path.join(WELFARE, "last_probe.json")
TOKENF = os.path.join(WELFARE, "ui.token")
STATUS_SH = os.path.join(HOME, "us-ops", "status.sh")
ADD_PROVIDER = os.path.join(WELFARE, "add-provider.sh")
MAGPIE = ["sudo", "-n", "docker", "exec", "magpie-us", "magpie"]
CHINA_KEY_ID = "56e3a31249e68917984bfd66"
GATEWAY = "http://127.0.0.1:3425"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*_API_KEY$")
BASE_RE = re.compile(r"^[A-Z][A-Z0-9_]*_BASE_URL$")

SITES = {
    "agentrouter":   {"name": "AgentRouter",  "default": "https://agentrouter.org/v1"},
    "anyrouter":     {"name": "AnyRouter",    "default": "https://anyrouter.top/v1"},
    "wanjiadenghuo": {"name": "万家灯火",      "default": "https://wjapi.vip/v1"},
    "omniai":        {"name": "OmniAI",       "default": ""},
    "primerelay":    {"name": "Prime Relay",  "default": "https://primerelay.online/v1"},
    "codexrelay":    {"name": "Codex Relay",  "default": ""},
    "claudeagent":   {"name": "Claude Agent", "default": "https://claudeagent.com.cn/v1"},
    "docode":        {"name": "DoCode",       "default": "https://api.docode.cc/v1"},
    "happycode":     {"name": "Happy Code",   "default": ""},
    "xingchi":       {"name": "星驰管家",      "default": ""},
    "matrix":        {"name": "Matrix",       "default": ""},
}

DEFAULT_GROUPS = [
    {"id": "claude", "title": "Claude", "desc": "公益站 Claude 线路，按顺序切换", "mode": "order",
     "siteOrder": ["agentrouter", "anyrouter", "docode"], "pattern": r"claude|opus|sonnet|haiku"},
    {"id": "openai", "title": "OpenAI", "desc": "GPT / Codex 线路，按顺序切换", "mode": "order",
     "siteOrder": ["wanjiadenghuo", "omniai", "agentrouter", "anyrouter", "primerelay", "codexrelay", "docode"],
     "pattern": r"gpt|o[134]|codex"},
    {"id": "free-fallback", "title": "免费兜底", "desc": "仅 Claude Agent 免费组", "mode": "order",
     "siteOrder": ["claudeagent"], "pattern": r"deepseek|glm|minimax"},
]

MODES = {"order", "rotate", "smart", "drain", "usage", "pace", "weight", "manual"}
MODE_ALIAS = {"round-robin": "rotate", "roundrobin": "rotate"}

LOCK = threading.Lock()
TOKEN = ""


def clean(text):
    text = re.sub(r"\x1b\[[0-9;]*m", "", text or "")
    # Scrub complete JSON/header values before individual bearer/session tokens.
    labels = r"cookie|set-cookie|authorization|new[-_]api[-_]user|apiUser|session"
    text = re.sub(r'''(?i)(["'](?:''' + labels + r''')["']\s*:\s*)"(?:\\.|[^"\\])*"''',
                  r'\1"<redacted>"', text)
    text = re.sub(r"(?i)([\"'](?:" + labels + r")[\"']\s*:\s*)'(?:\\.|[^'\\])*'",
                  r"\1'<redacted>'", text)
    text = re.sub(r'''(?i)(["'](?:''' + labels + r''')["']\s*:\s*)(?!["'])([^,}\]\r\n]+)''',
                  r'\1"<redacted>"', text)
    text = re.sub(r"(?im)((?<![\w-])(?:" + labels + r")\s*:\s*)[^\r\n]+",
                  r"\1<redacted>", text)
    text = re.sub(r'''(?i)((?<![\w-])(?:cookie|authorization|new[-_]api[-_]user|apiUser)\s*=\s*)(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\r\n,}]+)''',
                  r"\1<redacted>", text)
    text = re.sub(r'''(?i)(\bsession\s*=\s*)(?:"[^"\r\n]*"|'[^'\r\n]*'|[^;\s,"'}]+)''',
                  r"\1<redacted>", text)
    text = re.sub(r'''(?i)\bBearer[ \t]+[^\s,"'<>}\]]+''', "Bearer <redacted>", text)
    text = re.sub(r"sk-[A-Za-z0-9._~-]{8,}", "<redacted>", text)
    return text[-24000:]


# Local help proves command spelling, NOT production output or provider proto fields.
# This in-memory adapter returns synthetic JSON only; it is never a CLI parser.
_STUB_LOCK = threading.Lock()
_STUB = {"providers": {}, "disabled": set(), "groups": {},
         "redact": True, "redactPersonal": False, "limit": None,
         "keys": {CHINA_KEY_ID: {"id": CHINA_KEY_ID, "name": "china-ccr",
                   "prefix": "<protected>***", "readOnly": False,
                   "models": ["group/claude"], "accounts": [], "limit": None}}}
_STUB_MODELS = ("claude-sonnet-5", "gpt-4.1")
CLI_UNVERIFIED = "生产 CLI 能力尚未核实；当前操作仅支持本地 STUB 验证"


def _require_local_cli():
    if not MAGPIE_STUB:
        raise ApiError(503, CLI_UNVERIFIED)


def _stub_key_command(args):
    """Called with _STUB_LOCK. Unknown commands/options always fail closed."""
    bad = (2, "", "STUB: unsupported gateway-key arguments")
    if args == ["list"]:
        return 0, json.dumps({"keys": list(_STUB["keys"].values())}), ""
    if len(args) in (2, 3) and args[0] == "add":
        if not args[1] or args[1].startswith("-") or (len(args) == 3 and args[2] != "--read-only"):
            return bad
        kid = secrets.token_hex(12)
        key = {"id": kid, "name": args[1], "prefix": "gw-" + kid[:6] + "***",
               "readOnly": len(args) == 3, "models": [], "accounts": [], "limit": None}
        _STUB["keys"][kid] = key
        # Do not retain the generated secret, even in synthetic stub state.
        return 0, json.dumps({"key": key, "secret": "sk-stub-" + secrets.token_urlsafe(24)}), ""
    if len(args) < 2 or args[0] not in ("rotate", "remove", "models", "accounts", "limit"):
        return bad
    action, kid = args[:2]
    key = _STUB["keys"].get(kid)
    if key is None:
        return 1, "", "no key"
    if action == "rotate" and len(args) == 2:
        return 0, json.dumps({"key": key, "secret": "sk-stub-" + secrets.token_urlsafe(24)}), ""
    if action == "remove" and len(args) == 2:
        del _STUB["keys"][kid]
        return 0, "STUB: key removed", ""
    if action in ("models", "accounts"):
        values = args[2:]
        if any(not _scope_valid(value) for value in values):
            return bad
        if values:
            if "all" in values and values != ["all"]:
                return bad
            key[action] = [] if values == ["all"] else values
        return 0, json.dumps({"key": key}), ""
    if action == "limit":
        options = args[2:]
        if options == ["list"]:
            limit = _STUB["limit"] if kid == CHINA_KEY_ID else key["limit"]
            if limit is None:
                return 0, "no limit", ""
            return 0, "Tokens 0 used of %s\nCost $0.0000 used of $%s\nWindow day\nState on" % (
                limit[0], limit[1]), ""
        if options == ["off"]:
            limit = None
        elif (len(options) == 5 and options[0:2] == ["day", "--tokens"]
              and options[3] == "--cost"):
            try:
                tokens, cost = int(options[2]), float(options[4])
                if tokens <= 0 or not math.isfinite(cost) or cost < 0:
                    return bad
            except ValueError:
                return bad
            limit = (tokens, cost)
        else:
            return bad
        key["limit"] = {"tokens": limit[0], "cost": limit[1]} if limit else None
        if kid == CHINA_KEY_ID:
            _STUB["limit"] = limit
        return 0, "STUB: limit updated", ""
    return bad


def _scope_valid(value):
    return (isinstance(value, str) and len(value) <= 256
            and re.fullmatch(r"[a-zA-Z0-9_@!.*:/-]+", value) is not None
            and not value.startswith("-"))


def _stub_group_set(gid, values):
    """Incremental fields used by the console, not a claimed full CLI emulator."""
    if not values:
        return False
    fields = dict(value.split("=", 1) for value in _STUB["groups"][gid])
    seen = set()
    for value in values:
        if "=" not in value:
            return False
        field, data = value.split("=", 1)
        if field in seen:
            return False
        seen.add(field)
        if field in ("models", "models-"):
            models = data.split(",") if data else []
            if any(not _scope_valid(model) for model in models):
                return False
            if field == "models":
                fields["models"] = data
            else:
                fields["models"] = ",".join(model for model in fields.get("models", "").split(",")
                    if model and not any(fnmatch.fnmatchcase(model, pattern) for pattern in models))
        elif field == "routing" and data in MODES:
            fields[field] = data
        elif field == "name" and data and not any(ord(c) < 32 for c in data):
            fields[field] = data
        elif field == "id" and ID_RE.fullmatch(data):
            if data != gid and data in _STUB["groups"]:
                return False
            fields[field] = data
        else:
            return False
    target = fields.get("id", gid)
    if target != gid:
        del _STUB["groups"][gid]
    _STUB["groups"][target] = [field + "=" + data for field, data in fields.items()]
    return True


def _stub_run(cmd):
    with _STUB_LOCK:
        if cmd[:len(MAGPIE)] == MAGPIE:
            args = cmd[len(MAGPIE):]
            if args == ["models"]:
                return 0, "\n".join("%s/%s" % (sid, model)
                                    for sid, channel in sorted(_STUB["providers"].items())
                                    for model in channel.get("models", _STUB_MODELS)), ""
            if args[:1] == ["gateway-key"]:
                return _stub_key_command(args[1:])
            if args[:1] == ["provider"]:
                if len(args) == 3 and args[1] in ("rm", "off", "on") and ID_RE.fullmatch(args[2]):
                    action, sid = args[1:]
                    if action == "rm":
                        _STUB["providers"].pop(sid, None)
                        _STUB["disabled"].discard(sid)
                    elif sid not in _STUB["providers"]:
                        return 1, "", "no provider"
                    elif action == "off":
                        _STUB["disabled"].add(sid)
                    else:
                        _STUB["disabled"].discard(sid)
                    return 0, "STUB: provider updated", ""
                if len(args) == 2 and ID_RE.fullmatch(args[1]):
                    return ((0, "STUB: provider present", "") if args[1] in _STUB["providers"]
                            else (1, "", "no provider"))
                return 2, "", "STUB: unsupported provider arguments"
            if args[:1] == ["group"]:
                if len(args) == 2 and ID_RE.fullmatch(args[1]):
                    return ((0, "STUB: group present", "") if args[1] in _STUB["groups"]
                            else (1, "", "no group"))
                if len(args) >= 3 and ID_RE.fullmatch(args[2]):
                    action, gid = args[1:3]
                    values = args[3:]
                    if action == "rm" and not values:
                        _STUB["groups"].pop(gid, None)
                    elif (action == "add" and len(values) == 2
                          and values[0].startswith("models=")
                          and _scope_valid(values[0][7:].replace(",", "/"))
                          and values[1] in {"routing=" + m for m in MODES}):
                        _STUB["groups"][gid] = list(values)
                    elif action == "set" and gid in _STUB["groups"] and _stub_group_set(gid, values):
                        pass
                    else:
                        return 2, "", "STUB: unsupported group arguments"
                    return 0, "STUB: group updated", ""
                return 2, "", "STUB: unsupported group arguments"
            if (len(args) == 3 and args[:2] == ["settings", "get"]
                    and args[2] in ("redact", "redactPersonal")):
                return 0, "on" if _STUB[args[2]] else "off", ""
            if (len(args) == 4 and args[:2] == ["settings", "set"]
                    and args[2] in ("redact", "redactPersonal") and args[3] in ("on", "off")):
                _STUB[args[2]] = args[3] == "on"
                return 0, "STUB: setting updated", ""
            return 2, "", "STUB: unsupported command arguments"
        if cmd == ["bash", STATUS_SH, "--check-upstreams", "--json"]:
            return 0, json.dumps({"checks": [
                {"group": "上游", "name": "magpie-stub", "status": "PASS",
                 "http": 200, "latencyMs": 1}]}), ""
        if cmd == ["sudo", "-n", "docker", "logs", "--since", "3m", "magpie-us"]:
            return 0, "STUB: route fallback restored", ""
        return 2, "", "STUB: unsupported command arguments"


def run(cmd, timeout=300, input_text=None):
    if MAGPIE_STUB:
        return _stub_run(cmd)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           input=input_text)
        return p.returncode, clean(p.stdout), clean(p.stderr)
    except subprocess.TimeoutExpired:
        return 124, "", "命令超时（%ss）" % timeout
    except FileNotFoundError as e:
        return 127, "", "命令不存在: %s" % e


def magpie(*args, timeout=120):
    return run(MAGPIE + list(args), timeout=timeout)


# ---------- locked runtime storage ----------
class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def atomic_write(path, text):
    """Caller owns LOCK. Create private files before writing any bytes."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".welfare-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.chmod(tmp, 0o600)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _read_env_unlocked():
    out = {}
    try:
        with open(ENVF, "r", encoding="utf-8") as stream:
            for line in stream:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    out[key.strip()] = value.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return out


def read_env():
    with LOCK:
        return _read_env_unlocked()


def _write_env_unlocked(changes):
    # Preserve comments and unrelated historical variables, update in one replace.
    try:
        with open(ENVF, "r", encoding="utf-8") as stream:
            lines = stream.read().splitlines()
    except FileNotFoundError:
        lines = ["# welfare providers — private runtime configuration", ""]
    keep = [line for line in lines
            if line.strip().split("=", 1)[0] not in changes]
    keep.extend("%s=%s" % (name, value) for name, value in changes.items()
                if value is not None)
    atomic_write(ENVF, "\n".join(keep) + "\n")


def write_env_var(name, value):
    with LOCK:
        _write_env_unlocked({name: value})


def delete_env_var(name):
    with LOCK:
        _write_env_unlocked({name: None})


def var_for(site_id, suffix):
    # Keep the legacy shell-compatible mapping. Reject aliases before any write.
    return re.sub(r"[^A-Z0-9]", "_", site_id.upper()) + suffix


def key_var(site_id):
    return var_for(site_id, "_API_KEY")


def base_var(site_id):
    return var_for(site_id, "_BASE_URL")


def _check_env_owner_unlocked(sid, meta):
    for other in site_defs(meta):
        if other != sid and key_var(other) == key_var(sid):
            raise ApiError(409, "站点 ID 的历史环境变量映射冲突")
    # An unmapped legacy variable cannot safely be claimed by a new custom ID.
    if sid not in site_defs(meta) and key_var(sid) in _read_env_unlocked():
        raise ApiError(409, "存在归属不明的历史环境变量，请先人工核对")


def has_real_key(value):
    if not value or len(value) < 8:
        return False
    low = value.lower()
    return not (low.startswith("todo") or low.startswith("change") or low.startswith("xxx")
                or low.startswith("sk-xxx") or "placeholder" in low)


def _read_meta_unlocked():
    try:
        with open(META, "r", encoding="utf-8") as stream:
            meta = json.load(stream)
        if not isinstance(meta, dict):
            raise ValueError
    except FileNotFoundError:
        meta = {}
    except (ValueError, UnicodeError):
        raise ApiError(500, "控制台元数据损坏，请人工核对") from None
    # Unknown historical fields are kept, never interpreted as configuration.
    for field in ("custom_sites", "groups", "channels"):
        if not isinstance(meta.get(field), dict):
            meta[field] = {}
    return meta


def read_meta():
    with LOCK:
        return _read_meta_unlocked()


def _write_meta_unlocked(meta):
    atomic_write(META, json.dumps(meta, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def write_meta(meta):
    with LOCK:
        _write_meta_unlocked(meta)


def _read_managed_unlocked():
    try:
        with open(MANAGED, "r", encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return set()
    except (ValueError, UnicodeError):
        raise ApiError(503, "密钥归属记录损坏，拒绝写入") from None
    if (not isinstance(data, dict) or set(data) != {"ids"}
            or not isinstance(data["ids"], list)
            or any(not isinstance(kid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", kid)
                   for kid in data["ids"])):
        raise ApiError(503, "密钥归属记录损坏，拒绝写入")
    return set(data["ids"])


def read_managed():
    with LOCK:
        return _read_managed_unlocked()


def _write_managed_unlocked(ids):
    atomic_write(MANAGED, json.dumps({"ids": sorted(ids)}, indent=2) + "\n")


# ---------- catalog ----------
def site_defs(meta=None):
    meta = read_meta() if meta is None else meta
    defs = {}
    for sid, d in SITES.items():
        defs[sid] = {"id": sid, "name": d["name"], "default": d["default"],
                     "proto": "openai", "custom": False}
    for sid, d in meta["custom_sites"].items():
        if sid in SITES or not ID_RE.fullmatch(sid) or not isinstance(d, dict):
            continue
        defs[sid] = {"id": sid, "name": d.get("name") or sid,
                     "default": d.get("baseUrl") or "", "proto": d.get("proto") or "openai",
                     "custom": True}
    for sid, channel in meta.get("channels", {}).items():
        if sid in defs and isinstance(channel, dict):
            for field in ("name", "proto"):
                if field in channel:
                    defs[sid][field] = channel[field]
    return defs


def provider_exists(sid):
    rc, out, err = magpie("provider", sid, timeout=30)
    return rc == 0


def provider_map(ids):
    if not ids:
        return {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        return dict(zip(ids, ex.map(provider_exists, ids)))


def group_exists(gid):
    rc, out, err = magpie("group", gid, timeout=30)
    return rc == 0


def discovered_models():
    """{site_id: [model, ...]} from `magpie models` (authoritative catalog)."""
    rc, out, err = magpie("models", timeout=60)
    found = {}
    if rc == 0:
        for line in out.splitlines():
            line = line.strip()
            if not line or "/" not in line:
                continue
            entry = line.split()[0]
            sid, _, model = entry.partition("/")
            if sid and model:
                found.setdefault(sid, [])
                if model not in found[sid]:
                    found[sid].append(model)
    if not found:
        try:
            with open(MODELS, "r", encoding="utf-8") as f:
                for line in f:
                    entry = line.strip().split()[0] if line.strip() else ""
                    sid, _, model = entry.partition("/")
                    if sid and model:
                        found.setdefault(sid, [])
                        if model not in found[sid]:
                            found[sid].append(model)
        except FileNotFoundError:
            pass
    return found


def _seed_groups_unlocked(meta, models_by_site):
    """Fill empty preset groups from discovered models, once."""
    changed = False
    for spec in DEFAULT_GROUPS:
        if spec["id"] in meta["groups"]:
            continue
        members, pat = [], re.compile(spec["pattern"], re.I)
        for sid in spec["siteOrder"]:
            for model in models_by_site.get(sid, []):
                if pat.search(model):
                    members.append({"siteId": sid, "model": "%s/%s" % (sid, model), "enabled": True})
        meta["groups"][spec["id"]] = {
            "title": spec["title"], "desc": spec["desc"], "mode": spec["mode"],
            "members": members, "preset": True,
        }
        changed = True
    if changed:
        _write_meta_unlocked(meta)


def normalize_mode(mode):
    mode = (mode or "").strip().lower()
    note = ""
    if mode in MODE_ALIAS:
        note = "Magpie 无 %s，已按 %s 下发" % (mode, MODE_ALIAS[mode])
        mode = MODE_ALIAS[mode]
    if mode not in MODES:
        return None, "不支持的策略 %r；Magpie 可用: %s（round-robin 会映射为 rotate）" % (
            mode, ", ".join(sorted(MODES | set(MODE_ALIAS))))
    return mode, note


# ---------- security ----------
def parse_limit():
    rc, out, err = magpie("gateway-key", "limit", CHINA_KEY_ID, "list", timeout=30)
    res = {"state": "unknown", "raw": out, "tokens": None, "cost": None,
           "usedTokens": None, "usedCost": None}
    if rc != 0:
        res["state"] = "error"
        res["error"] = err or out
        return res
    if "no limit" in out:
        res["state"] = "off"
        return res
    m = re.search(r"Tokens\s+(\d+)\s+used of\s+(\d+)", out)
    if m:
        res["usedTokens"], res["tokens"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"Cost\s+\$([\d.]+)\s+used of\s+\$([\d.]+)", out)
    if m:
        res["usedCost"], res["cost"] = float(m.group(1)), float(m.group(2))
    m = re.search(r"Window\s+(.+)", out)
    if m:
        res["window"] = m.group(1).strip()
    m = re.search(r"State\s+(\S+)", out)
    if m:
        res["state"] = m.group(1).strip() if res["tokens"] is not None else "off"
    if res["tokens"] is not None:
        res["state"] = "on"
    return res


def security_state():
    _, redact, _ = magpie("settings", "get", "redact", timeout=30)
    _, personal, _ = magpie("settings", "get", "redactPersonal", timeout=30)
    return {
        "redact": redact.strip().lower() in ("on", "true", "1", "yes"),
        "personalLocalModel": personal.strip().lower() in ("on", "true", "1", "yes"),
        "limit": parse_limit(),
    }


def read_last_probe():
    try:
        with open(LAST_PROBE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


# ---------- state ----------
def build_state():
    models_by_site = discovered_models()
    with LOCK:
        meta = _read_meta_unlocked()
        _seed_groups_unlocked(meta, models_by_site)
        env = _read_env_unlocked()
    defs = site_defs(meta)
    ids = list(defs.keys())
    conn = provider_map(ids)

    sites = []
    for sid, d in defs.items():
        base = env.get(base_var(sid), "") or d["default"]
        models = meta["channels"].get(sid, {}).get("models", models_by_site.get(sid, []))
        sites.append({
            "id": sid, "name": d["name"], "proto": d["proto"], "custom": d["custom"],
            "baseUrl": base, "hasKey": has_real_key(env.get(key_var(sid), "")),
            "connected": bool(conn.get(sid)), "models": models,
            "pending": bool(meta["channels"].get(sid, {}).get("pending")),
        })
    sites.sort(key=lambda s: (s["custom"], list(defs).index(s["id"])))

    groups = []
    for gid, g in meta["groups"].items():
        groups.append({
            "id": gid,
            "title": g.get("title") or gid,
            "desc": g.get("desc") or "",
            "mode": g.get("mode") or "order",
            "preset": bool(g.get("preset")),
            "members": g.get("members") or [],
            "present": group_exists(gid),
        })

    sec = security_state()
    probe = read_last_probe()
    upstream_ok = 0
    if probe and isinstance(probe.get("data"), dict):
        for c in probe["data"].get("checks", []) or []:
            if c.get("group") == "上游" and c.get("status") == "PASS":
                upstream_ok += 1

    return {
        "sites": sites,
        "groups": groups,
        "security": sec,
        "kpi": {
            "sites_total": len(sites),
            "sites_key": sum(1 for s in sites if s["hasKey"]),
            "sites_connected": sum(1 for s in sites if s["connected"]),
            "groups_total": len(groups),
            "groups_present": sum(1 for g in groups if g["present"]),
            "upstream_ok": upstream_ok,
            "limit": sec["limit"].get("state"),
        },
        "lastProbe": probe,
        "gateway": GATEWAY,
    }


# ---------- channels: validated local adapter, production evidence gate ----------
PROTOS = {"openai", "anthropic", "gemini"}
PROBE_MAX = 1 << 20
_resolve_addresses = socket.getaddrinfo


def validate_base_url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(c.isspace() for c in value):
        raise ApiError(400, "Base URL 非法")
    try:
        parsed = urlparse(value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or getattr(parsed, "pass" + "word") is not None or parsed.query or parsed.fragment
                or "\\" in value or parsed.port == 0):
            raise ValueError
        addresses = _resolve_addresses(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        ips = [ipaddress.ip_address(item[4][0]) for item in addresses]
        if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
            raise ValueError
    except (ValueError, OSError):
        raise ApiError(400, "Base URL 必须为 HTTPS 且 DNS 全部解析到全局公网地址") from None
    return value.rstrip("/")


def _secret_value(value):
    # Existing shell format has no escaping. Reject shell expansion/injection rather
    # than silently changing a credential. Never include the value in an error.
    if (not isinstance(value, str) or len(value) > 8192
            or any(ord(c) < 33 or ord(c) > 126 or c in "\"'`$\\;|&<>()[{}]" for c in value)):
        raise ApiError(400, "API Key 包含不支持的字符")
    return value


def _models_value(value):
    if (not isinstance(value, list) or len(value) > 1000
            or any(not isinstance(model, str) or not _scope_valid(model) for model in value)):
        raise ApiError(400, "models 必须是有效模型名称数组")
    return list(dict.fromkeys(value))


def _provider_missing(rc, out, err):
    # Do not mistake permission, transport or arbitrary CLI errors for absence.
    return rc == 1 and (out + err).strip().lower() == "no provider"


def _provider_connected(sid):
    rc, out, err = magpie("provider", sid, timeout=30)
    if rc == 0:
        return True
    if _provider_missing(rc, out, err):
        return False
    raise ApiError(503, "无法确认渠道接入状态，拒绝保存或接入")


def _channel_unlocked(sid, meta, env):
    defs = site_defs(meta)
    if sid not in defs:
        raise ApiError(404, "未知站点")
    d = defs[sid]
    saved = meta.get("channels", {}).get(sid, {})
    return {"id": sid, "name": d["name"], "proto": d["proto"],
            "baseUrl": env.get(base_var(sid), "") or d["default"],
            "models": saved.get("models", []),
            "hasKey": has_real_key(env.get(key_var(sid), "")),
            "connected": _provider_connected(sid)}


def _stub_channel_unlocked(sid, channel, connect):
    # Explicit internal adapter: do not invent `provider add proto=...` CLI syntax.
    # Caller holds LOCK; the synthetic provider never retains the API key.
    with _STUB_LOCK:
        if connect:
            _STUB["providers"][sid] = {k: channel[k] for k in ("baseUrl", "proto", "models")}
            _STUB["disabled"].discard(sid)
        else:
            _STUB["providers"].pop(sid, None)
            _STUB["disabled"].discard(sid)


def save_channel(body, sid=None, sync=False, create=False):
    sid = body.get("id") if sid is None else sid
    if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
        raise ApiError(400, "id 只能是小写字母/数字/-/_，2–32 位")
    with LOCK:
        meta = _read_meta_unlocked()
        env = _read_env_unlocked()
        defs = site_defs(meta)
        exists = sid in defs
        if create and exists:
            raise ApiError(409, "站点 id 已存在")
        if not exists and not (sync or create):
            raise ApiError(404, "未知站点")
        _check_env_owner_unlocked(sid, meta)
        if sync:
            _require_local_cli()  # no production upsert adapter has been implemented
        old = _channel_unlocked(sid, meta, env) if exists else {}
        if sync:
            required = {"id", "name", "apiKey", "proto", "connect"}
            if not (exists and sid in SITES):
                required |= {"baseUrl", "models"}
            if not required.issubset(body):
                raise ApiError(400, "同步缺少必要字段")
            if not isinstance(body["connect"], bool):
                raise ApiError(400, "connect 必须是 boolean")
        proto = body.get("proto", old.get("proto", "openai"))
        if not isinstance(proto, str) or proto not in PROTOS:
            raise ApiError(400, "proto 仅支持 openai/anthropic/gemini")
        name = body.get("name", old.get("name", sid))
        if not isinstance(name, str) or not name.strip() or len(name) > 60 or any(ord(c) < 32 for c in name):
            raise ApiError(400, "name 必须为 1–60 字符")
        base = validate_base_url(body.get("baseUrl", old.get("baseUrl", "")))
        # URL is later sourced by legacy bash. Forbid shell metacharacters here too.
        if any(c in base for c in "\"'`$;|&<>()[{}]"):
            raise ApiError(400, "Base URL 包含不支持的字符")
        models = _models_value(body.get("models", old.get("models", [])))
        supplied_key = body.get("apiKey", env.get(key_var(sid), ""))
        if not sync and supplied_key == "":
            supplied_key = env.get(key_var(sid), "")  # legacy save: blank leaves key unchanged
        key = _secret_value(supplied_key)
        connect = body.get("connect", old.get("connected", False)) if sync else old.get("connected", False)
        if connect and not has_real_key(key):
            raise ApiError(400, "接入前必须配置有效 Key")
        config_changed = (proto != old.get("proto", "openai")
                          or base != old.get("baseUrl", "")
                          or key != env.get(key_var(sid), "")
                          or models != old.get("models", []))
        pending = False
        if not MAGPIE_STUB:
            if connect and config_changed:
                raise ApiError(503, "已接入渠道的真实配置更新尚未实现，未保存变更")
            pending = bool(meta["channels"].get(sid, {}).get("pending")) or config_changed or not exists
        if not exists:
            meta["custom_sites"][sid] = {"name": name.strip(), "baseUrl": base, "proto": proto}
        elif sid not in SITES:
            meta["custom_sites"][sid].update(name=name.strip(), baseUrl=base, proto=proto)
        meta["channels"][sid] = {"name": name.strip(), "proto": proto, "models": models,
                                 "connect": connect, "pending": pending}
        _write_env_unlocked({key_var(sid): key, base_var(sid): base})
        _write_meta_unlocked(meta)
        channel = _channel_unlocked(sid, meta, _read_env_unlocked())
        if MAGPIE_STUB and (sync or connect):
            _stub_channel_unlocked(sid, channel, connect)
            channel["connected"] = connect
    return 200, {"channel": channel} if sync else {
        "state": build_state(), "pending": pending, "notApplied": pending}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe_models(body, sid=None):
    if sid is not None:
        with LOCK:
            meta, env = _read_meta_unlocked(), _read_env_unlocked()
            channel = _channel_unlocked(sid, meta, env)
            body = {"baseUrl": channel["baseUrl"], "proto": channel["proto"],
                    "apiKey": env.get(key_var(sid), ""), **body}
    base = validate_base_url(body.get("baseUrl"))
    proto = body.get("proto")
    if not isinstance(proto, str) or proto not in PROTOS:
        raise ApiError(400, "proto 仅支持 openai/anthropic/gemini")
    key = _secret_value(body.get("apiKey", ""))
    if not has_real_key(key):
        raise ApiError(400, "探测前必须配置有效 Key")
    if proto == "gemini":
        root = base[:-7] if base.endswith("/v1beta") else base
        target = root + "/v1beta/models"
        headers = {"x-goog-api-key": key}
    elif proto == "anthropic":
        target = base + "/models"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    else:
        target = base + "/models"
        headers = {"Authorization": "Bearer " + key}
    request = urllib.request.Request(target, headers=headers, method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=10) as response:
            if response.status != 200:
                raise ValueError
            raw = response.read(PROBE_MAX + 1)
        if len(raw) > PROBE_MAX:
            raise ValueError
        data = json.loads(raw)
        records = data.get("models" if proto == "gemini" else "data")
        if not isinstance(records, list):
            raise ValueError
        models = []
        for row in records:
            if not isinstance(row, dict):
                continue
            value = row.get("name" if proto == "gemini" else "id")
            if isinstance(value, str):
                value = (value[7:] if value.startswith("models/") else value) if proto == "gemini" else value
                if _scope_valid(value) and value != key and key not in value:
                    models.append(value)
        return 200, {"models": list(dict.fromkeys(models))}
    except Exception:
        # Never surface upstream error body, headers or exception strings.
        raise ApiError(502, "模型探测失败（上游响应、大小、超时或重定向受限）") from None


def delete_site(sid, key_only=False):
    with LOCK:
        meta = _read_meta_unlocked()
        if sid in SITES and not key_only:
            raise ApiError(409, "预设站点不允许删除，仅支持断开或清 Key")
        if sid not in site_defs(meta):
            raise ApiError(404, "未知站点")
        _check_env_owner_unlocked(sid, meta)
        rc, out, err = magpie("provider", "rm", sid, timeout=90)
        if rc != 0 and not _provider_missing(rc, out, err):
            raise ApiError(502, "移除上游渠道失败")
        for group in meta["groups"].values():
            group["members"] = [m for m in group.get("members", []) if m.get("siteId") != sid]
        if key_only:
            if sid in meta["channels"]:
                meta["channels"][sid]["connect"] = False
            changes = {key_var(sid): None}
        else:
            del meta["custom_sites"][sid]
            meta["channels"].pop(sid, None)
            changes = {key_var(sid): None, base_var(sid): None}
        _write_env_unlocked(changes)
        _write_meta_unlocked(meta)
    return 200, {"output": "渠道已移除" if not key_only else "Key 已清除", "state": build_state()}


# ---------- gateway keys: synthetic adapter until production format is proved ----------
def _gateway_raw_once(action, *args):
    """The ONLY uncleaned result channel. Never logs/returns stdout on errors."""
    _require_local_cli()
    if action not in ("add", "rotate"):
        raise ApiError(400, "无效的密钥生成操作")
    rc, raw, _ = _stub_run(MAGPIE + ["gateway-key", action] + list(args))
    if rc != 0:
        raise ApiError(502, "密钥生成失败")
    try:
        data = json.loads(raw)
        if not isinstance(data["secret"], str) or not data["secret"]:
            raise ValueError
        return data
    except (ValueError, KeyError, TypeError):
        raise ApiError(502, "密钥输出格式未核实") from None


def _key_public(key, managed):
    # Whitelist fields: unexpected CLI fields (especially secret) never pass through.
    return {"id": key["id"], "name": key["name"], "prefix": key["prefix"],
            "managed": key["id"] in managed, "readOnly": bool(key["readOnly"]),
            "models": list(key["models"]), "accounts": list(key["accounts"]), "limit": key["limit"]}


def _gateway_list_unlocked(managed):
    _require_local_cli()
    rc, out, _ = magpie("gateway-key", "list")
    if rc:
        raise ApiError(502, "密钥列表读取失败")
    return [_key_public(key, managed) for key in json.loads(out)["keys"]]


def gateway_list():
    with LOCK:
        return 200, {"keys": _gateway_list_unlocked(_read_managed_unlocked())}


def gateway_write(action, body, kid=None):
    with LOCK:
        managed = _read_managed_unlocked()
        # Ownership check precedes capability or payload checks for ALL write paths.
        if action != "add" and kid not in managed:
            raise ApiError(403, "主线路密钥只读，禁止写操作")
        _require_local_cli()
        if action == "add":
            name = body.get("name")
            read_only = body.get("readOnly", False)
            if (not isinstance(name, str) or not name.strip() or len(name) > 60
                    or name.startswith("-") or any(ord(c) < 32 for c in name)
                    or not isinstance(read_only, bool)):
                raise ApiError(400, "name/readOnly 非法")
            args = [name.strip()] + (["--read-only"] if read_only else [])
            data = _gateway_raw_once("add", *args)
            created_id = data["key"]["id"]
            managed.add(created_id)
            try:
                _write_managed_unlocked(managed)
            except Exception:
                # A generated key without durable ownership must not escape as success.
                try:
                    rc, _, _ = magpie("gateway-key", "remove", created_id)
                except Exception:
                    rc = 1
                return 503, {
                    "error": "密钥归属保存失败，已吊销新密钥，请修复存储后重试" if rc == 0 else
                             "密钥归属保存失败且吊销失败；请按 keyId 人工恢复并吊销，再重试",
                    "keyId": created_id, "recoveryRequired": rc != 0}
            return 200, {"key": _key_public(data["key"], managed), "secret": data["secret"]}
        keys = {key["id"]: key for key in _gateway_list_unlocked(managed)}
        if kid not in keys:
            if action == "remove":
                return _forget_removed_key_unlocked(kid, managed)
            raise ApiError(404, "密钥不存在")
        if action == "rotate":
            data = _gateway_raw_once("rotate", kid)
            return 200, {"key": _key_public(data["key"], managed), "secret": data["secret"]}
        if action == "remove":
            args = [action, kid]
        elif action in ("models", "accounts"):
            values = body.get(action)
            if (not isinstance(values, list) or len(values) > 1000
                    or any(not _scope_valid(value) or value == "all" for value in values)):
                raise ApiError(400, action + " 必须为有效授权数组（空数组表示 all）")
            args = [action, kid] + (list(dict.fromkeys(values)) or ["all"])
        elif action == "limit":
            if body.get("action") == "off":
                args = [action, kid, "off"]
            else:
                tokens, cost = body.get("tokens"), body.get("cost", 0)
                if (type(tokens) is not int or tokens <= 0 or isinstance(cost, bool)
                        or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0):
                    raise ApiError(400, "tokens 必须为正整数，cost 必须为非负有限数")
                args = [action, kid, "day", "--tokens", str(tokens), "--cost", str(cost)]
        else:
            raise ApiError(404, "未知密钥操作")
        rc, _, _ = magpie("gateway-key", *args)
        if rc:
            raise ApiError(502, "密钥操作失败")
        if action == "remove":
            return _forget_removed_key_unlocked(kid, managed)
        keys = {key["id"]: key for key in _gateway_list_unlocked(managed)}
        return 200, {"key": keys[kid]}


def _forget_removed_key_unlocked(kid, managed):
    managed.discard(kid)
    try:
        _write_managed_unlocked(managed)
    except Exception:
        # Revocation already succeeded. Report truth, allow DELETE retry to clean IDs.
        return 200, {"removed": kid, "cleanupPending": True,
                     "warning": "密钥已吊销，归属记录清理失败；修复存储后重试 DELETE"}
    return 200, {"removed": kid}


def pool_authorization_hints(gid):
    if not MAGPIE_STUB:
        return {"authorizationHints": [], "authorizationWarning": CLI_UNVERIFIED}
    try:
        _, data = gateway_list()
    except Exception:
        return {"authorizationHints": [],
                "authorizationWarning": "池已创建，但密钥授权检查失败；请人工核对受限密钥授权"}
    return {"authorizationHints": [
        {"keyId": key["id"], "models": key["models"] + ["group/" + gid],
         "command": "gateway-key models %s %s group/%s" % (key["id"], " ".join(key["models"]), gid)}
        for key in data["keys"] if key["models"] and "group/" + gid not in key["models"]]}


# ---------- actions ----------
def action_connect(sid):
    with LOCK:
        meta, env = _read_meta_unlocked(), _read_env_unlocked()
        if sid not in site_defs(meta):
            raise ApiError(404, "未知站点")
        _check_env_owner_unlocked(sid, meta)
        # Validate before any potentially mutating legacy command.
        defs = site_defs(meta)
        base = validate_base_url(env.get(base_var(sid), "") or defs[sid]["default"])
        key = _secret_value(env.get(key_var(sid), ""))
        if any(c in base for c in "\"'`$;|&<>()[{}]"):
            raise ApiError(400, "Base URL 包含不支持的字符")
        if not has_real_key(key):
            raise ApiError(400, "接入前必须配置有效 Key")
        if not MAGPIE_STUB and defs[sid]["proto"] != "openai":
            _require_local_cli()
        channel = _channel_unlocked(sid, meta, env)
        was_connected = channel["connected"]
        if MAGPIE_STUB:
            _stub_channel_unlocked(sid, channel, True)
        else:
            if was_connected and meta["channels"].get(sid, {}).get("pending"):
                raise ApiError(503, "已有 Provider 的草稿更新尚未实现，未应用变更")
            # Preserve the preexisting OpenAI-only connect path, not sync/upsert.
            rc, _, _ = run(["bash", ADD_PROVIDER, sid], timeout=240)
            if rc != 0 or not _provider_connected(sid):
                raise ApiError(502, "旧 OpenAI 接入失败，未确认 Provider 已存在")
        # The legacy script creates URL/key and discovers models, but cannot apply
        # an explicit model-list draft. Discovery equality is not apply evidence.
        unapplied_fields = ["models"] if not MAGPIE_STUB and channel["models"] else []
        pending = bool(unapplied_fields)
        meta["channels"][sid] = {"name": channel["name"], "proto": channel["proto"],
                                 "models": channel["models"], "connect": True, "pending": pending}
        _write_meta_unlocked(meta)
    return 200, {"exit": 0, "output": "本地 STUB 渠道已更新" if MAGPIE_STUB else
                 "旧 OpenAI 接入完成；已有 Provider 仅刷新模型，不更新凭据或 URL；显式模型草稿不会下发",
                 "models": channel["models"],
                 "applied": MAGPIE_STUB or (not was_connected and not pending),
                 "notApplied": not MAGPIE_STUB and (was_connected or pending),
                 "pending": pending, "unappliedFields": unapplied_fields}


def action_disconnect(sid):
    with LOCK:
        meta = _read_meta_unlocked()
        if sid not in site_defs(meta):
            raise ApiError(404, "未知站点")
        rc, out, err = magpie("provider", "rm", sid, timeout=90)
        if rc != 0 and not _provider_missing(rc, out, err):
            raise ApiError(502, "断开上游渠道失败")
        for gid, group in meta["groups"].items():
            members = group.get("members") or []
            kept = [m for m in members if m.get("siteId") != sid]
            if len(kept) != len(members):
                group["members"] = kept
                if group_exists(gid):
                    magpie("group", "set", gid, "models-=%s/*" % sid, timeout=60)
        if sid in meta["channels"]:
            meta["channels"][sid]["connect"] = False
        _write_meta_unlocked(meta)
    return 200, {"exit": 0, "output": "渠道已断开"}


def action_drill(gid=None):
    meta = read_meta()
    candidates = []
    for gid2, g in meta["groups"].items():
        if gid and gid2 != gid:
            continue
        members = [m for m in (g.get("members") or []) if m.get("enabled", True) and m.get("model")]
        sites = []
        for m in members:
            if m.get("siteId") and m["siteId"] not in sites:
                sites.append(m["siteId"])
        if len(members) >= 2 and len(sites) >= 2:
            candidates.append((gid2, g, members))
    if not candidates:
        return 400, {"error": "没有可演练的组：需要至少 2 个已启用成员且来自不同站点。先接入站点并编排路由组。"}

    gid2, g, members = candidates[0]
    if not group_exists(gid2):
        return 400, {"error": "组 %s 还没有下发到 Magpie，先点“应用此组”再演练" % gid2}
    first_site = members[0]["siteId"]
    second_site = next(m["siteId"] for m in members if m["siteId"] != first_site)

    env = read_env()
    creds = {}
    if MAGPIE_STUB:
        creds["MAGPIE_KEY_LOCAL_PC"] = "stub-gateway-credential"
    else:
        try:
            with open(os.path.join(HOME, "us-ops", "credentials.env"), "r", encoding="utf-8") as f:
                for line in f:
                    if "=" in line and not line.startswith("#"):
                        k, v = line.strip().split("=", 1)
                        creds[k] = v
        except FileNotFoundError:
            pass
    gw_key = creds.get("MAGPIE_KEY_LOCAL_PC") or creds.get("MAGPIE_KEY_CHINA_CCR")
    if not gw_key:
        return 400, {"error": "缺少网关 Key（credentials.env 中无 MAGPIE_KEY_LOCAL_PC / MAGPIE_KEY_CHINA_CCR）"}

    result = {"groupId": gid2, "first": first_site, "second": second_site,
              "restored": False, "ok": False}
    rc, out, err = magpie("provider", "off", first_site, timeout=60)
    result["disableOutput"] = (out + err).strip()
    if rc != 0:
        result["error"] = "无法禁用组首成员: " + result["disableOutput"]
        return 200, result
    try:
        if MAGPIE_STUB:
            body = json.dumps({"model": "group/" + gid2,
                               "choices": [{"message": {"content": "OK"}}]})
            result["httpStatus"] = 200
        else:
            import urllib.error
            import urllib.request
            req = urllib.request.Request(
                GATEWAY + "/v1/chat/completions",
                data=json.dumps({"model": "group/" + gid2,
                                 "messages": [{"role": "user", "content": "只回复OK"}],
                                 "max_tokens": 8, "stream": False}).encode(),
                headers={"Content-Type": "application/json",
                         "Authorization": "Bearer " + gw_key},
                method="POST")
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    body = r.read(20000).decode("utf-8", "replace")
                    result["httpStatus"] = r.status
            except urllib.error.HTTPError as e:
                body = e.read(20000).decode("utf-8", "replace")
                result["httpStatus"] = e.code
            except Exception as e:
                body = ""
                result["httpStatus"] = 0
                result["error"] = "探测请求失败: %s" % e
        result["response"] = clean(body)[:2000]
        result["ok"] = result.get("httpStatus") == 200
        try:
            j = json.loads(body)
            result["model"] = j.get("model")
            msg = (j.get("choices") or [{}])[0].get("message", {}).get("content")
            result["answered"] = (msg or "")[:200]
        except Exception:
            pass
    finally:
        rc2, out2, err2 = magpie("provider", "on", first_site, timeout=60)
        result["restoreOutput"] = (out2 + err2).strip()
        result["restored"] = rc2 == 0
        rc3, out3, err3 = run(["sudo", "-n", "docker", "logs", "--since", "3m", "magpie-us"],
                              timeout=60)
        lines = []
        for line in (out3 + err3).splitlines():
            low = line.lower()
            if "rout" in low or first_site in low or second_site in low or "fail" in low or "fallback" in low:
                lines.append(line)
        result["log"] = clean("\n".join(lines[-120:]))
    return 200, result


def action_probe():
    rc, out, err = run(["bash", STATUS_SH, "--check-upstreams", "--json"], timeout=300)
    data = None
    txt = (out or "").strip()
    start = txt.find("{")
    if start >= 0:
        try:
            data = json.loads(txt[start:])
        except Exception:
            data = None
    body = {"exit": rc, "at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
            "data": data, "output": (txt + ("\n" + err if err else ""))[-8000:]}
    if data is not None:
        try:
            with LOCK:
                atomic_write(LAST_PROBE, json.dumps(body, ensure_ascii=False) + "\n")
        except Exception:
            pass
    return 200, body


def action_limits(body):
    if body.get("personalLocalModel") is True:
        return 400, {"error": "拒绝：本地模型脱敏需要约 1.6 GB 内存，美国机只有 2 GB。只允许规则脱敏（Secrets）。"}
    outs = []
    if "redact" in body:
        target = "on" if body.get("redact") else "off"
        rc, out, err = magpie("settings", "set", "redact", target, timeout=40)
        outs.append((out + err).strip())
    if body.get("personalLocalModel") is False:
        rc, out, err = magpie("settings", "set", "redactPersonal", "off", timeout=40)
        outs.append((out + err).strip())
    if body.get("action") == "off":
        rc, out, err = magpie("gateway-key", "limit", CHINA_KEY_ID, "off", timeout=40)
        outs.append((out + err).strip())
    elif body.get("tokens") is not None:
        try:
            tokens = int(body.get("tokens"))
            cost = float(body.get("cost") or 0)
        except (TypeError, ValueError):
            return 400, {"error": "tokens/cost 必须是数字"}
        if tokens <= 0 or cost < 0:
            return 400, {"error": "tokens 必须 > 0，cost 必须 >= 0"}
        rc, out, err = magpie("gateway-key", "limit", CHINA_KEY_ID, "day",
                              "--tokens", str(tokens), "--cost", str(cost), timeout=60)
        outs.append((out + err).strip())
    return 200, {"output": "\n".join(x for x in outs if x), "security": security_state()}


def _apply_groups_unlocked(groups):
    meta = _read_meta_unlocked()
    reports = []
    for g in groups:
        gid = (g.get("id") or "").strip()
        if not ID_RE.match(gid):
            reports.append({"id": gid, "ok": False, "output": "组 id 非法"})
            continue
        mode, note = normalize_mode(g.get("mode"))
        if mode is None:
            reports.append({"id": gid, "ok": False, "output": note})
            continue
        members_in = g.get("members") or []
        members, seen = [], set()
        for m in members_in:
            if not isinstance(m, dict) or not m.get("enabled", True):
                continue
            sid = (m.get("siteId") or "").strip()
            model = (m.get("model") or "").strip()
            if not ID_RE.match(sid) or not model:
                continue
            if not provider_exists(sid):
                continue
            entry = model if "/" in model else "%s/%s" % (sid, model)
            if entry in seen:
                continue
            seen.add(entry)
            members.append({"siteId": sid, "model": entry, "enabled": True})
        meta["groups"][gid] = {
            "title": g.get("title") or gid,
            "desc": g.get("desc") or "",
            "mode": mode,
            "members": members,
            "preset": bool(meta["groups"].get(gid, {}).get("preset")),
        }
        if not members:
            reports.append({"id": gid, "ok": False, "output": "跳过：没有已启用且已接入的成员",
                            "note": note})
            continue
        csv = ",".join(m["model"] for m in members)
        rc, out, err = magpie("group", "add", gid, "models=" + csv, "routing=" + mode, timeout=120)
        text = (out + err).strip()
        title = (g.get("title") or "").strip()
        if rc == 0 and title and title.lower() != gid:
            rc2, out2, err2 = magpie("group", "set", gid, "name=" + title, "id=" + gid, timeout=60)
            if out2.strip() or err2.strip():
                text += "\n" + (out2 + err2).strip()
            if rc2 != 0:
                rc = rc2
        reports.append({"id": gid, "ok": rc == 0, "output": text, "note": note,
                        "members": len(members)})
    _write_meta_unlocked(meta)
    return reports


def apply_groups(groups):
    with LOCK:
        reports = _apply_groups_unlocked(groups)
    return 200, {"reports": reports, "state": build_state()}


# ---------- HTTP ----------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "welfare-console/2.0"

    def log_message(self, fmt, *args):
        pass

    # --- plumbing ---
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else str(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _authorized(self, query):
        tok = self.headers.get("X-Welfare-Token") or ""
        if urlparse(self.path).path.rstrip("/") == "/api/channels/sync":
            try:
                return bool(TOKEN) and secrets.compare_digest(tok, TOKEN)
            except TypeError:
                return False
        if not tok:
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                tok = auth[7:].strip()
        if not tok:
            tok = (query.get("t") or [""])[0]
        try:
            return bool(TOKEN) and secrets.compare_digest(tok, TOKEN)
        except TypeError:
            return False

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0].strip("[]").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def _body(self, allow_empty=False):
        lengths = self.headers.get_all("Content-Length") or []
        raw = lengths[0].strip() if len(lengths) == 1 else ""
        if self.headers.get("Transfer-Encoding") or len(lengths) > 1:
            self.close_connection = True
            return None
        if not lengths and allow_empty:
            return {}
        if not re.fullmatch(r"[0-9]+", raw):
            self.close_connection = True
            return None
        try:
            length = int(raw)
        except ValueError:
            self.close_connection = True
            return None
        if length == 0 and allow_empty:
            return {}
        if length <= 0 or length > 1 << 20:
            self.close_connection = True
            return None
        if (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower() != "application/json":
            self.close_connection = True
            return None
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            return body if isinstance(body, dict) else None
        except Exception:
            self.close_connection = True
            return None

    def _guard(self, need_json=False):
        if not self._host_ok():
            self._json(403, {"error": "Host 不被允许"})
            return False
        parsed = urlparse(self.path)
        if not self._authorized(parse_qs(parsed.query)):
            self._json(401, {"error": "未授权（缺少或错误的 token）"})
            return False
        if need_json:
            ct = self.headers.get("Content-Type") or ""
            if ct.split(";", 1)[0].strip().lower() != "application/json":
                self._json(415, {"error": "需要 Content-Type: application/json"})
                return False
        return True

    # --- GET ---
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path in ("/", "/index.html"):
            if not self._guard():
                return
            try:
                with open(os.path.join(UI_DIR, "index.html"), "r", encoding="utf-8") as f:
                    page = f.read().replace("__TOKEN__", TOKEN)
            except FileNotFoundError:
                self._send(500, "index.html 缺失", "text/plain; charset=utf-8")
                return
            self._send(200, page, "text/html; charset=utf-8")
            return
        if not self._guard():
            return
        if path == "/api/gateway-keys":
            try:
                self._json(*gateway_list())
            except ApiError as e:
                self._json(e.status, {"error": str(e)})
            except Exception:
                self._json(500, {"error": "密钥列表读取失败"})
            return
        if path == "/api/state":
            try:
                self._json(200, build_state())
            except ApiError as e:
                self._json(e.status, {"error": str(e)})
            except Exception:
                self._json(500, {"error": "读取状态失败（请检查本地配置与文件权限）"})
            return
        self._json(404, {"error": "未知路径"})

    # --- POST / DELETE ---
    def do_POST(self):
        if not self._guard(need_json=True):
            return
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        body = self._body()
        if body is None:
            self._json(400, {"error": "请求体不是合法 JSON"})
            return
        try:
            self._route_post(path, body)
        except ApiError as e:
            self._json(e.status, {"error": str(e)})
        except Exception:
            self._json(500, {"error": "执行失败（请检查本地配置与文件权限）"})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if not self._guard():
            return
        try:
            m = re.fullmatch(r"/api/gateway-keys/([a-zA-Z0-9_-]{1,64})", path)
            if m:
                self._json(*gateway_write("remove", {}, m.group(1)))
                return
            m = re.fullmatch(r"/api/sites/([a-z0-9_-]+)(/key)?", path)
            if m:
                self._json(*delete_site(m.group(1), key_only=bool(m.group(2))))
                return
            m = re.fullmatch(r"/api/routes/groups/([a-z0-9_-]+)", path)
            if m:
                gid = m.group(1)
                with LOCK:
                    meta = _read_meta_unlocked()
                    if gid not in meta["groups"]:
                        raise ApiError(404, "组不存在")
                    rc, _, _ = magpie("group", "rm", gid, timeout=60)
                    if rc:
                        raise ApiError(502, "组移除失败")
                    del meta["groups"][gid]
                    _write_meta_unlocked(meta)
                self._json(200, {"output": "组已删除", "state": build_state()})
                return
            self._json(404, {"error": "未知路径"})
        except ApiError as e:
            self._json(e.status, {"error": str(e)})
        except Exception:
            self._json(500, {"error": "执行失败（请检查本地配置与文件权限）"})

    def _route_post(self, path, body):
        if path == "/api/channels/sync":
            self._json(*save_channel(body, sync=True))
            return
        if path == "/api/channels/probe":
            self._json(*probe_models(body))
            return
        if path == "/api/gateway-keys":
            self._json(*gateway_write("add", body))
            return
        m = re.fullmatch(r"/api/gateway-keys/([a-zA-Z0-9_-]{1,64})/(rotate|models|accounts|limit)", path)
        if m:
            self._json(*gateway_write(m.group(2), body, m.group(1)))
            return
        m = re.fullmatch(r"/api/sites/([a-z0-9_-]+)/(save|connect|disconnect|probe)", path)
        if m:
            sid, action = m.groups()
            if action == "probe":
                self._json(*probe_models(body, sid))
            elif action == "save":
                self._json(*save_channel(body, sid=sid))
            elif action == "connect":
                self._json(*action_connect(sid))
            else:
                code, obj = action_disconnect(sid)
                if code == 200:
                    obj["state"] = build_state()
                self._json(code, obj)
            return
        if path == "/api/sites":
            self._json(*save_channel(body, create=True))
            return

        if path == "/api/routes/groups":
            gid = str(body.get("id") or "").strip().lower()
            if not ID_RE.match(gid):
                self._json(400, {"error": "组 id 只能是小写字母/数字/-/_，2–32 位"})
                return
            mode, note = normalize_mode(body.get("mode", "order"))
            if mode is None:
                self._json(400, {"error": note})
                return
            with LOCK:
                meta = _read_meta_unlocked()
                if gid in meta["groups"]:
                    raise ApiError(409, "组 id 已存在")
                meta["groups"][gid] = {
                    "title": str(body.get("title") or gid).strip()[:60],
                    "desc": str(body.get("desc") or "").strip()[:200],
                    "mode": mode, "members": [], "preset": False,
                }
                _write_meta_unlocked(meta)
            hints = pool_authorization_hints(gid)
            self._json(200, {"note": note, "state": build_state(), **hints})
            return

        if path == "/api/routes/apply":
            groups = body.get("groups")
            if not isinstance(groups, list):
                self._json(400, {"error": "groups 必须是数组"})
                return
            code, obj = apply_groups(groups)
            self._json(code, obj)
            return

        if path == "/api/routes/drill":
            code, obj = action_drill(str(body.get("groupId") or "").strip() or None)
            self._json(code, obj)
            return

        if path == "/api/upstreams/probe":
            code, obj = action_probe()
            self._json(code, obj)
            return

        if path == "/api/security/limits":
            code, obj = action_limits(body)
            self._json(code, obj)
            return

        self._json(404, {"error": "未知路径"})


def load_token():
    global TOKEN
    try:
        with open(TOKENF, "r", encoding="utf-8") as f:
            TOKEN = f.read().strip()
    except FileNotFoundError:
        TOKEN = ""
    if not TOKEN:
        os.makedirs(os.path.dirname(TOKENF), exist_ok=True)
        TOKEN = secrets.token_urlsafe(24)
        with LOCK:
            atomic_write(TOKENF, TOKEN + "\n")
    if os.path.exists(ENVF):
        os.chmod(ENVF, 0o600)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen", default="127.0.0.1:3431")
    a = ap.parse_args()
    load_token()
    host, _, port = a.listen.rpartition(":")
    if host not in ("127.0.0.1", "localhost"):
        raise SystemExit("只允许绑定 127.0.0.1（红线：零公网暴露）")
    try:
        srv = ThreadingHTTPServer((host, int(port)), Handler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise SystemExit("端口已被占用（若已启用 systemd --user 常驻服务，请改用纯隧道模式连接）") from None
        raise
    srv.daemon_threads = True
    print("welfare-console v2 on http://%s:%s" % (host, port), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
