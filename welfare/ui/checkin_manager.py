#!/usr/bin/env python3
"""Pure-stdlib check-in configuration, manual records and one-shot HTTP tests.

Dependencies are injected by the console. Import/init are deliberately read-only;
this module never imports server, runs commands, or stores request credentials.
"""

import datetime
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request


TZ = datetime.timezone(datetime.timedelta(hours=8))
KINDS = {"http_pending_test", "http_enabled", "manual_only", "none"}
ID_TO_CHANNEL = {"codex-relay": "codexrelay"}
CHANNEL_TO_ID = {value: key for key, value in ID_TO_CHANNEL.items()}
EXPORT_FIELDS = ("origin", "login_path", "status_path", "check_in_path",
                 "check_in_status", "user_info_path", "aliyun_captcha", "bypass_method")
BACKUP_COMMAND = "sudo -n cp /opt/newapi-checkin/PROVIDERS.json /opt/newapi-checkin/PROVIDERS.json.bak.$(date -u +%Y%m%d-%H%M%S)"
PATH_FIELDS = {"login_path", "status_path", "check_in_path", "user_info_path"}
BOOL_FIELDS = {"enabled", "check_in_status", "aliyun_captcha"}
CONFIG_FIELDS = set(EXPORT_FIELDS) | {"name", "checkin_kind", "enabled", "login_methods", "note"}
DEFAULT_CONFIG = {
    "origin": "", "checkin_kind": "http_pending_test", "enabled": False,
    "login_methods": [], "login_path": "/login", "status_path": "/api/status",
    "check_in_path": "/api/user/checkin", "check_in_status": False,
    "user_info_path": "/api/user/self", "aliyun_captcha": False,
    "bypass_method": None, "note": "",
}
_LOCK = threading.Lock()
_BASE_DIR = None
_CLEAN = None
_ID_RE = None


class CheckinError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def init(base_dir, clean, id_re):
    """Set dependencies only. In particular, do not create files or tokens."""
    global _BASE_DIR, _CLEAN, _ID_RE
    _BASE_DIR = os.fspath(base_dir)
    _CLEAN = clean
    _ID_RE = id_re


def channel_id(site_id):
    return ID_TO_CHANNEL.get(site_id, site_id)


def checkin_id(channel):
    return CHANNEL_TO_ID.get(channel, channel)


def _now():
    return datetime.datetime.now(TZ)


def _text(value, limit=2000):
    return _CLEAN(value)[:limit]


def _file(name):
    if _BASE_DIR is None:
        raise RuntimeError("checkin_manager 尚未初始化")
    return os.path.join(_BASE_DIR, name)


def _read_json(name, default):
    try:
        with open(_file(name), "r", encoding="utf-8") as stream:
            value = json.load(stream)
    except FileNotFoundError:
        return default
    except (ValueError, UnicodeError):
        raise CheckinError(500, "签到配置或状态文件不是合法 JSON") from None
    if not isinstance(value, dict):
        raise CheckinError(500, "签到配置或状态文件必须是 JSON 对象")
    return value


def _write_json(name, value):
    # Called only while holding our own lock, never server.LOCK.
    path = _file(name)
    os.makedirs(_BASE_DIR, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.chmod(tmp, 0o600)
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _valid_id(value):
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise CheckinError(400, "id 只能是小写字母/数字/-/_，2–32 位")
    return checkin_id(value)


def _has_unsafe_chars(value):
    return "\\" in value or any(char.isspace() or ord(char) < 33 or 127 <= ord(char) < 160 for char in value)


def _origin(value):
    if not isinstance(value, str) or len(value) > 2048 or _has_unsafe_chars(value):
        raise CheckinError(400, "origin 必须是无凭据、路径或查询参数的 http(s) 源站")
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
        valid = (parsed.scheme.lower() in ("http", "https") and parsed.hostname
                 and parsed.username is None and parsed.password is None
                 and parsed.path in ("", "/") and "?" not in value and "#" not in value
                 and "%" not in parsed.netloc and (port is None or 0 < port < 65536))
    except ValueError:
        valid = False
    if not valid or _CLEAN(value) != value:
        raise CheckinError(400, "origin 必须是无凭据、路径或查询参数的 http(s) 源站")
    return value.rstrip("/")


def _path(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise CheckinError(400, "接口路径必须是单斜杠开头的相对路径")
    decoded = value
    # Check percent-encoded variants too, without ever resolving against another host.
    for _ in range(3):
        if (not decoded.startswith("/") or decoded.startswith("//")
                or _has_unsafe_chars(decoded) or "://" in decoded
                or re.match(r"^/[a-z][a-z0-9+.-]*:", decoded, re.I)
                or "#" in decoded):
            raise CheckinError(400, "接口路径必须是单斜杠开头的相对路径，不能包含主机或控制字符")
        new = urllib.parse.unquote(decoded)
        if new == decoded:
            break
        decoded = new
    if _CLEAN(value) != value:
        raise CheckinError(400, "接口路径不能包含授权信息")
    return value


def _config(value, strict=True):
    if not isinstance(value, dict):
        raise CheckinError(400, "站点配置必须是 JSON 对象")
    if strict and set(value) - CONFIG_FIELDS:
        raise CheckinError(400, "包含不允许保存的站点字段")
    out = {}
    for key in CONFIG_FIELDS.intersection(value):
        item = value[key]
        if key == "origin":
            out[key] = _origin(item)
        elif key in PATH_FIELDS:
            out[key] = _path(item) if item != "" else ""
        elif key in BOOL_FIELDS:
            if type(item) is not bool:
                raise CheckinError(400, "enabled/check_in_status/aliyun_captcha 必须是布尔值")
            out[key] = item
        elif key == "checkin_kind":
            if not isinstance(item, str) or item not in KINDS:
                raise CheckinError(400, "checkin_kind 不是允许的签到模式")
            out[key] = item
        elif key == "login_methods":
            if (not isinstance(item, list) or len(item) > 20
                    or any(not isinstance(method, str)
                           or not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", method) for method in item)):
                raise CheckinError(400, "login_methods 必须是登录方式名称数组")
            out[key] = list(item)
        elif key == "bypass_method":
            if item is not None and (not isinstance(item, str)
                                     or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", item)):
                raise CheckinError(400, "bypass_method 必须是方法名称或 null")
            out[key] = item
        else:
            if not isinstance(item, str):
                raise CheckinError(400, "name/note 必须是字符串")
            out[key] = _text(item, 80 if key == "name" else 2000)
    return out


def _read_template():
    raw = _read_json("checkin.template.json", {})
    sites = raw.get("sites", {})
    if not isinstance(sites, dict):
        raise CheckinError(500, "签到配置 sites 必须是 JSON 对象")
    out = {key: _text(raw[key], 4000) for key in ("_comment", "_updated", "merge_rule")
           if isinstance(raw.get(key), str)}
    out["sites"] = {}
    for sid, value in sites.items():
        if sid == "no_daily_checkin":
            if not isinstance(value, dict) or not isinstance(value.get("sites", []), list):
                raise CheckinError(500, "无每日签到列表格式错误")
            ids = []
            for item in value.get("sites", []):
                canonical = _valid_id(item)
                if canonical != "no_daily_checkin" and canonical not in ids:
                    ids.append(canonical)
            out["sites"][sid] = {"sites": ids, "checkin_kind": "none",
                                  "note": _text(value.get("note", "")) if isinstance(value.get("note", ""), str) else ""}
        else:
            canonical = _valid_id(sid)
            config = _config(value, strict=False)
            config.setdefault("checkin_kind", "http_pending_test")
            config.setdefault("enabled", False)
            out["sites"][canonical] = config
    return out


def _read_state():
    raw = _read_json("checkin_state.json", {})
    out = {"sites": {}, "logs": []}
    if isinstance(raw.get("sites"), dict):
        for sid, record in raw["sites"].items():
            if not isinstance(sid, str) or not _ID_RE.fullmatch(sid) or not isinstance(record, dict):
                continue
            day = record.get("lastCheckinDate")
            try:
                day = datetime.date.fromisoformat(day).isoformat()
            except (TypeError, ValueError):
                continue
            streak = record.get("streak", 0)
            if type(streak) is not int or streak < 0:
                streak = 0
            out["sites"][checkin_id(sid)] = {"lastCheckinDate": day, "streak": streak}
    if isinstance(raw.get("logs"), list):
        for record in raw["logs"][-200:]:
            if not isinstance(record, dict):
                continue
            # No passthrough of arbitrary persisted/request/response fields.
            entry = {key: _text(record[key], 2000) for key in ("at", "siteId", "action", "message")
                     if isinstance(record.get(key), str)}
            if type(record.get("httpStatus")) is int:
                entry["httpStatus"] = record["httpStatus"]
            if isinstance(record.get("recommendation"), str) and record["recommendation"] in KINDS:
                entry["recommendation"] = record["recommendation"]
            out["logs"].append(entry)
    return out


def _no_daily(template):
    pseudo = template["sites"].get("no_daily_checkin", {})
    return [{"id": sid, "channelId": channel_id(sid), "checkin_kind": "none",
             "note": pseudo.get("note", "")} for sid in pseudo.get("sites", [])]


def _mutable_id(template, value, must_exist=True):
    sid = _valid_id(value)
    if sid == "no_daily_checkin" or sid in {item["id"] for item in _no_daily(template)}:
        raise CheckinError(400, "无每日签到条目是只读的，不能执行该操作")
    if must_exist and sid not in template["sites"]:
        raise CheckinError(404, "签到站点不存在")
    return sid


def _site(sid, config, state, today):
    record = state["sites"].get(sid, {})
    return dict(config, id=sid, channelId=channel_id(sid),
                lastCheckinDate=record.get("lastCheckinDate"),
                todayChecked=record.get("lastCheckinDate") == today,
                streak=record.get("streak", 0))


def _state_locked(template=None, state=None, day=None):
    template = _read_template() if template is None else template
    state = _read_state() if state is None else state
    today = (day or _now().date()).isoformat()
    no_daily = _no_daily(template)
    excluded = {item["id"] for item in no_daily} | {"no_daily_checkin"}
    sites = [_site(sid, config, state, today) for sid, config in template["sites"].items()
             if sid not in excluded]
    checked = sum(site["todayChecked"] for site in sites)
    return {"today": today, "timezone": "UTC+08:00", "sites": sites,
            "noDailyCheckin": no_daily, "logs": state["logs"],
            "kpi": {"total": len(sites), "todayChecked": checked,
                    "remaining": len(sites) - checked,
                    "httpEnabled": sum(site["checkin_kind"] == "http_enabled" for site in sites),
                    "manualOnly": sum(site["checkin_kind"] == "manual_only" for site in sites),
                    "pendingTest": sum(site["checkin_kind"] == "http_pending_test" for site in sites),
                    "noDaily": len(no_daily)}}


def state():
    with _LOCK:
        return _state_locked()


def export():
    with _LOCK:
        template = _read_template()
        excluded = {item["id"] for item in _no_daily(template)} | {"no_daily_checkin"}
        providers = {}
        for sid, config in template["sites"].items():
            if (sid not in excluded and config.get("checkin_kind") == "http_enabled"
                    and config.get("enabled") is True):
                providers[sid] = {key: config.get(key, False if key in BOOL_FIELDS else
                                                None if key == "bypass_method" else "")
                                  for key in EXPORT_FIELDS}
        return {"providers": providers, "backupCommand": BACKUP_COMMAND}


def _log(state, sid, action, message, **details):
    entry = {"at": _now().isoformat(timespec="seconds"), "siteId": sid,
             "action": action, "message": _text(message)}
    entry.update(details)
    state["logs"] = (state["logs"] + [entry])[-200:]


def add_site(body):
    if not isinstance(body, dict) or "id" not in body:
        raise CheckinError(400, "新增签到站点需要 id 和 origin")
    patch = _config({key: value for key, value in body.items() if key != "id"})
    with _LOCK:
        template = _read_template()
        sid = _mutable_id(template, body["id"], must_exist=False)
        if sid in template["sites"]:
            raise CheckinError(409, "签到站点 id 已存在")
        config = dict(DEFAULT_CONFIG, **patch)
        if not config["origin"]:
            raise CheckinError(400, "新增签到站点需要 origin")
        template["sites"][sid] = config
        records = _read_state()
        _log(records, sid, "create", "已新增签到站点")
        _write_json("checkin.template.json", template)
        _write_json("checkin_state.json", records)
        current = _state_locked(template, records)
        return {"ok": True, "site": next(site for site in current["sites"] if site["id"] == sid),
                "state": current}


def save_site(site_id, body):
    patch = _config(body)
    with _LOCK:
        template = _read_template()
        sid = _mutable_id(template, site_id)
        template["sites"][sid].update(patch)
        records = _read_state()
        _log(records, sid, "save", "已保存签到配置（不会保存账号凭据）")
        _write_json("checkin.template.json", template)
        _write_json("checkin_state.json", records)
        current = _state_locked(template, records)
        return {"ok": True, "site": next(site for site in current["sites"] if site["id"] == sid),
                "state": current}


def manual(site_id, body):
    if not isinstance(body, dict) or set(body) - {"note"}:
        raise CheckinError(400, "人工打卡仅接受 note 字段")
    note = body.get("note", "")
    if not isinstance(note, str):
        raise CheckinError(400, "note 必须是字符串")
    note = _text(note)
    with _LOCK:
        template = _read_template()
        sid = _mutable_id(template, site_id)
        records = _read_state()
        day = _now().date()
        today = day.isoformat()
        record = records["sites"].get(sid, {})
        already = record.get("lastCheckinDate") == today
        if not already:
            yesterday = (day - datetime.timedelta(days=1)).isoformat()
            streak = record.get("streak", 0) + 1 if record.get("lastCheckinDate") == yesterday else 1
            records["sites"][sid] = {"lastCheckinDate": today, "streak": streak}
            _log(records, sid, "manual", "人工打卡已记录" + ("：" + note if note else ""))
            _write_json("checkin_state.json", records)
        current = _state_locked(template, records, day)
        return {"ok": True, "alreadyChecked": already,
                "site": next(site for site in current["sites"] if site["id"] == sid),
                "state": current}


def delete_site(site_id):
    with _LOCK:
        template = _read_template()
        sid = _mutable_id(template, site_id)
        del template["sites"][sid]
        records = _read_state()
        records["sites"].pop(sid, None)
        _log(records, sid, "delete", "已删除签到站点")
        _write_json("checkin.template.json", template)
        _write_json("checkin_state.json", records)
        return {"ok": True, "state": _state_locked(template, records)}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _business_failed(payload, depth=0):
    if not isinstance(payload, dict):
        return False
    if depth > 20:
        return True
    fields = {key.lower(): value for key, value in payload.items()}
    for key in ("success", "ok"):
        if key in fields:
            value = fields[key]
            if value is not True and value != 1 and not (isinstance(value, str) and value.lower() in ("true", "1", "ok", "success")):
                return True
    status = fields.get("status")
    if status is False or (isinstance(status, str) and status.lower() in (
            "false", "fail", "failed", "failure", "error", "denied", "unauthorized")):
        return True
    for key in ("status", "status_code", "statuscode", "httpstatus"):
        value = fields.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 400:
            return True
        if isinstance(value, str) and value.isdecimal() and int(value) >= 400:
            return True
    if fields.get("error") or fields.get("errors"):
        return True
    for key in ("code", "errcode", "error_code"):
        code = fields.get(key)
        if (isinstance(code, (int, float, str)) and not isinstance(code, bool)
                and code not in (0, 200, 20000, "0", "200", "20000")):
            return True
    return isinstance(fields.get("data"), dict) and _business_failed(fields["data"], depth + 1)


def test(site_id, body):
    if not isinstance(body, dict) or set(body) - {"cookie", "apiUser", "dryRun"}:
        raise CheckinError(400, "HTTP 实测仅接受 cookie/apiUser/dryRun")
    dry_run = body.get("dryRun", True)
    if type(dry_run) is not bool:
        raise CheckinError(400, "dryRun 必须是布尔值")
    cookie = body.get("cookie", "")
    api_user = body.get("apiUser", "")
    if (not isinstance(cookie, str) or len(cookie) > 16384
            or (not isinstance(api_user, (str, int))) or isinstance(api_user, bool)):
        raise CheckinError(400, "cookie 必须是字符串，apiUser 必须是字符串或整数")
    api_user = str(api_user)
    if (len(api_user) > 256 or any(ord(char) < 32 or ord(char) == 127 for char in cookie + api_user)):
        raise CheckinError(400, "凭据头包含非法字符或过长")
    with _LOCK:
        template = _read_template()
        sid = _mutable_id(template, site_id)
        config = dict(template["sites"][sid])
    origin = _origin(config.get("origin"))
    path = _path(config.get("user_info_path" if dry_run else "check_in_path"))
    headers = {"Accept": "application/json", "User-Agent": "welfare-checkin/1.0"}
    if cookie:
        headers["Cookie"] = cookie
    if api_user:
        headers["New-Api-User"] = api_user
    method = "GET" if dry_run else "POST"
    data = None if dry_run else b"{}"
    if not dry_run:
        headers["Content-Type"] = "application/json"
    http_status, response = 0, ""
    # The request and all its credentials stay in this call's local memory only.
    try:
        request = urllib.request.Request(origin + path, data=data, headers=headers, method=method)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=15) as reply:
                http_status = reply.status
                response = reply.read(65536).decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            with error:
                http_status = error.code
                response = error.read(65536).decode("utf-8", "replace")
    except Exception:
        # Never echo exceptions, headers, URLs or a server body: any may contain credentials.
        http_status, response = 0, ""
    recommendation = None
    success = False
    if re.search(r"var\s+arg1\s*=|CF_APP_WAF|AC_Opt|Just\s+a\s+moment", response, re.I):
        reason, message = "js_challenge", "检测到 JS/人机挑战，建议 manual_only"
        recommendation = "manual_only"
    elif 300 <= http_status < 400:
        reason, message = "redirect", "发生重定向且未跟随，可能未登录，建议 manual_only"
        recommendation = "manual_only"
    elif http_status in (401, 403):
        reason, message = "unauthorized", "登录凭据无效或访问被拒绝，建议 manual_only"
        recommendation = "manual_only"
    elif 200 <= http_status < 300:
        try:
            payload = json.loads(response)
        except (ValueError, RecursionError):
            payload = None
        if isinstance(payload, dict) and _business_failed(payload):
            reason, message = "business_failure", "HTTP 可达但业务 JSON 明确失败，不建议启用"
        elif isinstance(payload, dict):
            reason, message = "success", "纯 HTTP 实测成功，建议 http_enabled；请自行保存配置"
            success, recommendation = True, "http_enabled"
        else:
            reason, message = "unconfirmed", "HTTP 可达但未确认有效业务 JSON，不建议自动启用"
    elif http_status:
        reason, message = "http_error", "HTTP 接口返回错误，未确认签到能力"
    else:
        reason, message = "request_failed", "HTTP 请求失败或超时，未确认签到能力"
    result = {"siteId": sid, "dryRun": dry_run, "method": method,
              "httpStatus": http_status, "success": success,
              "recommendation": recommendation, "reason": reason, "message": message}
    with _LOCK:
        records = _read_state()
        _log(records, sid, "test", message, httpStatus=http_status, recommendation=recommendation)
        _write_json("checkin_state.json", records)
    return result
