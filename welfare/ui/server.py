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
import json
import os
import re
import secrets
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import checkin_manager

HOME = os.path.expanduser("~")
WELFARE = os.path.expanduser(os.environ.get("WELFARE_DIR") or os.path.join(HOME, "us-ops", "welfare"))
MAGPIE_STUB = os.environ.get("WELFARE_MAGPIE_STUB") == "1"
UI_DIR = os.path.join(WELFARE, "ui")
ENVF = os.path.join(WELFARE, "providers.env")
MODELS = os.path.join(WELFARE, "models_discovered.txt")
META = os.path.join(WELFARE, "console_meta.json")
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


checkin_manager.init(base_dir=WELFARE, clean=clean, id_re=ID_RE)

# The local stub is in-memory only; even unknown commands must never reach a shell.
_STUB_LOCK = threading.Lock()
_STUB = {"providers": set(), "disabled": set(), "groups": {},
         "redact": True, "redactPersonal": False, "limit": None}
_STUB_MODELS = ("claude-sonnet-5", "gpt-4.1")


def _stub_run(cmd):
    with _STUB_LOCK:
        if cmd[:len(MAGPIE)] == MAGPIE:
            args = cmd[len(MAGPIE):]
            if args[:1] == ["models"]:
                return 0, "\n".join("%s/%s" % (sid, model)
                                    for sid in sorted(_STUB["providers"])
                                    for model in _STUB_MODELS), ""
            if args[:1] == ["provider"] and len(args) >= 2:
                act = args[1]
                if act in ("rm", "off", "on") and len(args) >= 3:
                    sid = args[2]
                    if act == "rm":
                        _STUB["providers"].discard(sid)
                        _STUB["disabled"].discard(sid)
                    elif sid not in _STUB["providers"]:
                        return 1, "", "no provider"
                    elif act == "off":
                        _STUB["disabled"].add(sid)
                    else:
                        _STUB["disabled"].discard(sid)
                    return 0, "STUB: provider updated", ""
                return (0, "STUB: provider present", "") if act in _STUB["providers"] else (1, "", "no provider")
            if args[:1] == ["group"] and len(args) >= 2:
                act = args[1]
                if act in ("add", "set", "rm") and len(args) >= 3:
                    gid = args[2]
                    if act == "rm":
                        _STUB["groups"].pop(gid, None)
                    else:
                        _STUB["groups"][gid] = list(args[3:])
                    return 0, "STUB: group updated", ""
                return (0, "STUB: group present", "") if act in _STUB["groups"] else (1, "", "no group")
            if args[:2] == ["settings", "get"] and len(args) >= 3:
                return 0, "on" if _STUB.get(args[2]) else "off", ""
            if args[:2] == ["settings", "set"] and len(args) >= 4:
                _STUB[args[2]] = args[3] == "on"
                return 0, "STUB: setting updated", ""
            if args[:2] == ["gateway-key", "limit"] and len(args) >= 4:
                act = args[3]
                if act == "off":
                    _STUB["limit"] = None
                elif act == "day":
                    _STUB["limit"] = (int(args[args.index("--tokens") + 1]),
                                      float(args[args.index("--cost") + 1]))
                elif act == "list":
                    if _STUB["limit"] is None:
                        return 0, "no limit", ""
                    tokens, cost = _STUB["limit"]
                    return 0, "Tokens 0 used of %s\nCost $0.0000 used of $%s\nWindow day\nState on" % (tokens, cost), ""
                return 0, "STUB: limit updated", ""
            return 0, "STUB: command completed", ""
        if cmd[:2] == ["bash", ADD_PROVIDER] and len(cmd) >= 3:
            _STUB["providers"].add(cmd[2])
            _STUB["disabled"].discard(cmd[2])
            return 0, "STUB: provider connected", ""
        if cmd[:2] == ["bash", STATUS_SH]:
            return 0, json.dumps({"checks": [
                {"group": "上游", "name": "magpie-stub", "status": "PASS",
                 "http": 200, "latencyMs": 1}]}), ""
        if "logs" in cmd:
            return 0, "STUB: route fallback restored", ""
        return 0, "STUB: command completed", ""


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


# ---------- providers.env ----------
def read_env():
    out = {}
    try:
        with open(ENVF, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return out


def write_env_var(name, value):
    with LOCK:
        lines, found = [], False
        try:
            with open(ENVF, "r", encoding="utf-8") as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            lines = ["# welfare providers — 600, 与 china-ccr/local-pc/MAGPIE_WEB_KEY 严格分离", ""]
        for i, line in enumerate(lines):
            if line.strip().startswith(name + "="):
                lines[i] = "%s=%s" % (name, value)
                found = True
                break
        if not found:
            lines.append("%s=%s" % (name, value))
        tmp = ENVF + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, ENVF)


def delete_env_var(name):
    with LOCK:
        try:
            with open(ENVF, "r", encoding="utf-8") as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            return
        keep = [l for l in lines if not l.strip().startswith(name + "=")]
        tmp = ENVF + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(keep) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, ENVF)


def var_for(site_id, suffix):
    return re.sub(r"[^A-Z0-9]", "_", site_id.upper()) + suffix


def key_var(site_id):
    return var_for(site_id, "_API_KEY")


def base_var(site_id):
    return var_for(site_id, "_BASE_URL")


def has_real_key(value):
    if not value or len(value) < 8:
        return False
    low = value.lower()
    return not (low.startswith("todo") or low.startswith("change") or low.startswith("xxx")
                or low.startswith("sk-xxx") or "placeholder" in low)


# ---------- console_meta.json ----------
def read_meta():
    try:
        with open(META, "r", encoding="utf-8") as f:
            meta = json.load(f)
        if not isinstance(meta, dict):
            raise ValueError
    except Exception:
        meta = {}
    meta.setdefault("custom_sites", {})
    meta.setdefault("groups", {})
    return meta


def write_meta(meta):
    with LOCK:
        tmp = META + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, META)


# ---------- catalog ----------
def site_defs(meta=None):
    meta = meta or read_meta()
    defs = {}
    for sid, d in SITES.items():
        defs[sid] = {"id": sid, "name": d["name"], "default": d["default"],
                     "proto": "openai", "custom": False}
    for sid, d in meta["custom_sites"].items():
        if not isinstance(d, dict):
            continue
        defs[sid] = {"id": sid, "name": d.get("name") or sid,
                     "default": d.get("baseUrl") or "", "proto": d.get("proto") or "openai",
                     "custom": True}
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


def seed_groups(meta, models_by_site):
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
        write_meta(meta)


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
    meta = read_meta()
    models_by_site = discovered_models()
    seed_groups(meta, models_by_site)
    defs = site_defs(meta)
    env = read_env()
    ids = list(defs.keys())
    conn = provider_map(ids)

    sites = []
    for sid, d in defs.items():
        base = env.get(base_var(sid), "") or d["default"]
        models = models_by_site.get(sid, [])
        sites.append({
            "id": sid, "name": d["name"], "proto": d["proto"], "custom": d["custom"],
            "baseUrl": base, "hasKey": has_real_key(env.get(key_var(sid), "")),
            "connected": bool(conn.get(sid)), "models": models,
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


# ---------- actions ----------
def action_connect(sid):
    env = read_env()
    defs = site_defs()
    if sid not in defs:
        return 404, {"error": "未知站点: %s" % sid}
    if not has_real_key(env.get(key_var(sid), "")):
        return 400, {"error": "providers.env 中 %s 为空，请先填写 Key" % key_var(sid)}
    base = env.get(base_var(sid), "") or defs[sid]["default"]
    if not base:
        return 400, {"error": "缺少 Base URL，请先在配置里填写"}
    rc, out, err = run(["bash", ADD_PROVIDER, sid], timeout=240)
    models_by_site = discovered_models()
    return 200, {"exit": rc, "output": (out + err).strip(),
                 "models": models_by_site.get(sid, [])}


def action_disconnect(sid):
    meta = read_meta()
    rc, out, err = magpie("provider", "rm", sid, timeout=90)
    changed = False
    for gid, g in meta["groups"].items():
        members = g.get("members") or []
        kept = [m for m in members if m.get("siteId") != sid]
        if len(kept) != len(members):
            g["members"] = kept
            changed = True
            if group_exists(gid):
                magpie("group", "set", gid, "models-=%s/*" % sid, timeout=60)
    if changed:
        write_meta(meta)
    body = {"exit": rc, "output": (out + err).strip()}
    if rc != 0 and "no provider" not in (out + err).lower():
        body["error"] = body["output"] or "移除失败"
        return 200, body
    return 200, body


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
            tmp = LAST_PROBE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(body, f, ensure_ascii=False)
            os.chmod(tmp, 0o600)
            os.replace(tmp, LAST_PROBE)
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


def apply_groups(groups):
    meta = read_meta()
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
    write_meta(meta)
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

    def _checkin_call(self, action, *args):
        try:
            self._json(200, action(*args))
        except checkin_manager.CheckinError as e:
            self._json(e.status, {"error": clean(str(e))})
        except Exception:
            # Do not expose exceptions that could contain HTTP request credentials.
            self._json(500, {"error": "签到操作失败（请检查本地配置与文件权限）"})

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
        if path == "/api/state":
            try:
                self._json(200, build_state())
            except Exception as e:
                self._json(500, {"error": "读取状态失败: %s" % clean(str(e))})
            return
        if path == "/api/checkin/state":
            self._checkin_call(checkin_manager.state)
            return
        if path == "/api/checkin/export":
            self._checkin_call(checkin_manager.export)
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
        except Exception as e:
            self._json(500, {"error": "执行失败: %s" % clean(str(e))})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        # Keep legacy site/group DELETE calls without Content-Type compatible.
        if not self._guard(need_json=path.startswith("/api/checkin/")):
            return
        try:
            m = re.fullmatch(r"/api/checkin/([^/]+)", path)
            if m:
                body = self._body(allow_empty=True)
                if body is None or body:
                    self._json(400, {"error": "删除签到站点只接受空 JSON 对象或空请求体"})
                    return
                self._checkin_call(checkin_manager.delete_site, m.group(1))
                return
            m = re.match(r"^/api/sites/([a-z0-9_-]+)/key$", path)
            if m:
                sid = m.group(1)
                if sid not in site_defs():
                    self._json(404, {"error": "未知站点"})
                    return
                delete_env_var(key_var(sid))
                rc, out, err = magpie("provider", "rm", sid, timeout=90)
                meta = read_meta()
                for gid, g in meta["groups"].items():
                    g["members"] = [x for x in (g.get("members") or []) if x.get("siteId") != sid]
                write_meta(meta)
                self._json(200, {"output": (out + err).strip(), "state": build_state()})
                return
            m = re.match(r"^/api/sites/([a-z0-9_-]+)$", path)
            if m:
                sid = m.group(1)
                meta = read_meta()
                if sid not in meta["custom_sites"]:
                    self._json(400, {"error": "只能删除自定义站点（内置站点请用清空 Key）"})
                    return
                del meta["custom_sites"][sid]
                for gid, g in meta["groups"].items():
                    g["members"] = [x for x in (g.get("members") or []) if x.get("siteId") != sid]
                write_meta(meta)
                delete_env_var(key_var(sid))
                delete_env_var(base_var(sid))
                rc, out, err = magpie("provider", "rm", sid, timeout=90)
                self._json(200, {"output": (out + err).strip(), "state": build_state()})
                return
            m = re.match(r"^/api/routes/groups/([a-z0-9_-]+)$", path)
            if m:
                gid = m.group(1)
                meta = read_meta()
                if gid not in meta["groups"]:
                    self._json(404, {"error": "组不存在"})
                    return
                del meta["groups"][gid]
                write_meta(meta)
                rc, out, err = magpie("group", "rm", gid, timeout=60)
                self._json(200, {"output": (out + err).strip(), "state": build_state()})
                return
            self._json(404, {"error": "未知路径"})
        except Exception as e:
            self._json(500, {"error": "执行失败: %s" % clean(str(e))})

    def _route_post(self, path, body):
        if path == "/api/checkin/sites":
            self._checkin_call(checkin_manager.add_site, body)
            return
        m = re.fullmatch(r"/api/checkin/([^/]+)/(save|manual|test)", path)
        if m:
            sid, action = m.groups()
            actions = {"save": checkin_manager.save_site, "manual": checkin_manager.manual,
                       "test": checkin_manager.test}
            self._checkin_call(actions[action], sid, body)
            return
        m = re.match(r"^/api/sites/([a-z0-9_-]+)/(save|connect|disconnect)$", path)
        if m:
            sid, act = m.group(1), m.group(2)
            defs = site_defs()
            if sid not in defs:
                self._json(404, {"error": "未知站点: %s" % sid})
                return
            if act == "connect":
                code, obj = action_connect(sid)
                self._json(code, obj)
                return
            if act == "disconnect":
                code, obj = action_disconnect(sid)
                if code == 200:
                    obj["state"] = build_state()
                self._json(code, obj)
                return
            # save
            meta = read_meta()
            if "baseUrl" in body:
                base = str(body.get("baseUrl") or "").strip()
                if base and not re.match(r"^https?://[^\s]+$", base):
                    self._json(400, {"error": "Base URL 必须是 http(s):// 开头"})
                    return
                if base:
                    write_env_var(base_var(sid), base)
                if defs[sid]["custom"]:
                    meta["custom_sites"][sid]["baseUrl"] = base
            if body.get("apiKey"):
                key = str(body["apiKey"]).strip()
                if len(key) < 8:
                    self._json(400, {"error": "Key 太短"})
                    return
                write_env_var(key_var(sid), key)
            if body.get("name") and defs[sid]["custom"]:
                meta["custom_sites"][sid]["name"] = str(body["name"]).strip()[:60]
            if body.get("proto") and defs[sid]["custom"]:
                proto = str(body["proto"]).strip().lower()
                if proto in ("openai", "anthropic", "gemini"):
                    meta["custom_sites"][sid]["proto"] = proto
            write_meta(meta)
            self._json(200, {"state": build_state()})
            return

        if path == "/api/sites":
            sid = str(body.get("id") or "").strip().lower()
            if not ID_RE.match(sid):
                self._json(400, {"error": "id 只能是小写字母/数字/-/_，2–32 位"})
                return
            meta = read_meta()
            if sid in SITES or sid in meta["custom_sites"]:
                self._json(409, {"error": "站点 id 已存在"})
                return
            name = str(body.get("name") or sid).strip()[:60]
            base = str(body.get("baseUrl") or "").strip()
            if base and not re.match(r"^https?://[^\s]+$", base):
                self._json(400, {"error": "Base URL 必须是 http(s):// 开头"})
                return
            proto = str(body.get("proto") or "openai").strip().lower()
            if proto not in ("openai", "anthropic", "gemini"):
                proto = "openai"
            meta["custom_sites"][sid] = {"name": name, "baseUrl": base, "proto": proto}
            write_meta(meta)
            if base:
                write_env_var(base_var(sid), base)
            if body.get("apiKey"):
                key = str(body["apiKey"]).strip()
                if len(key) < 8:
                    self._json(400, {"error": "Key 太短"})
                    return
                write_env_var(key_var(sid), key)
            self._json(200, {"state": build_state()})
            return

        if path == "/api/routes/groups":
            gid = str(body.get("id") or "").strip().lower()
            if not ID_RE.match(gid):
                self._json(400, {"error": "组 id 只能是小写字母/数字/-/_，2–32 位"})
                return
            mode, note = normalize_mode(body.get("mode"))
            if mode is None:
                self._json(400, {"error": note})
                return
            meta = read_meta()
            if gid in meta["groups"]:
                self._json(409, {"error": "组 id 已存在"})
                return
            meta["groups"][gid] = {
                "title": str(body.get("title") or gid).strip()[:60],
                "desc": str(body.get("desc") or "").strip()[:200],
                "mode": mode, "members": [], "preset": False,
            }
            write_meta(meta)
            self._json(200, {"note": note, "state": build_state()})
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
        with open(TOKENF, "w", encoding="utf-8") as f:
            f.write(TOKEN + "\n")
        os.chmod(TOKENF, 0o600)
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
    srv = ThreadingHTTPServer((host, int(port)), Handler)
    srv.daemon_threads = True
    print("welfare-console v2 on http://%s:%s" % (host, port), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
