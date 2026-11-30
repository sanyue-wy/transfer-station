"""Evidence-gated Magpie management client; Python 3.9+ standard library only.

Separate from public upstream model probing. No CLI fallback, default target,
credential discovery, browser header forwarding, retries, or payload logging.
Authentication source: v0.1.4685/internal/gateway/admin.go:42-87, specifically
Authorization: Bearer at :50-57 (public source, NOT a production observation).
Business operation specifications must be supplied by the versioned adapter.
"""
import copy
from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit


VERSION = "v0.1.4685"
MAX_BYTES = 1 << 20
MAX_CREDENTIAL_BYTES = 8192
IO_TIMEOUT = 10.0
OPERATION_BUDGET = 20.0
ADMIN_PREFIX = "/v1/magpie/admin/"
# Populated only after the complete, source-linked capability fixture is frozen.
SCHEMA_EVIDENCE_SHA256 = "46375916669e0ce008206bc77ce01761022570d6868a8411f1c449ff5f8314b1"
BLOCKED_MESSAGE = "管理 API 尚未配置或证据门禁未满足"
FAILURE_MESSAGE = "管理 API 请求失败；未返回上游原始内容"
UNKNOWN_MESSAGE = "管理写入结果未知；禁止自动重试，请人工核对"


class AdminError(Exception):
    """Safe error: never retain the request, response, exception text or secret."""
    def __init__(self, code="admin_unavailable", *, uncertain=False):
        self.code = code
        self.uncertain = bool(uncertain)
        self.status = 503
        super().__init__(UNKNOWN_MESSAGE if uncertain else FAILURE_MESSAGE)


class AdminConfigurationError(AdminError):
    def __init__(self):
        super().__init__("admin_configuration_blocked")
        self.args = (BLOCKED_MESSAGE,)


@dataclass(frozen=True)
class Operation:
    method: str
    path: str
    write: bool = False
    secret: bool = False

    def __post_init__(self):
        # These are internal, source-evidenced operation specs, never HTTP inputs.
        if (self.method not in ("GET", "POST", "PUT", "DELETE", "PATCH")
                or not isinstance(self.path, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/_-]{0,127}", self.path)
                or "//" in self.path or self.path.endswith("/")
                or type(self.write) is not bool or type(self.secret) is not bool
                or (self.method != "GET" and not self.write)):
            raise AdminConfigurationError()


@dataclass(frozen=True)
class AdminConfig:
    base_url: str
    credential_file: str

    def __post_init__(self):
        try:
            if (not isinstance(self.base_url, str) or len(self.base_url) > 2048
                    or any(ord(char) < 33 or ord(char) > 126 for char in self.base_url)
                    or "\\" in self.base_url):
                raise ValueError
            parsed = urlsplit(self.base_url)
            address = ipaddress.ip_address(parsed.hostname or "")
            if (parsed.scheme not in ("http", "https") or not address.is_loopback
                    or parsed.port is None or not 1 <= parsed.port <= 65535
                    or "@" in parsed.netloc or "%" in parsed.netloc
                    or "?" in self.base_url or "#" in self.base_url
                    or parsed.query or parsed.fragment or parsed.path != ADMIN_PREFIX):
                raise ValueError
            file = Path(self.credential_file)
            if not file.is_absolute() or str(file) != self.credential_file:
                raise ValueError
            if file.name in ("ui.token", "managed_keys.json", "providers.env", "console_meta.json", "credentials.env"):
                raise ValueError
        except (TypeError, ValueError):
            raise AdminConfigurationError() from None

    @classmethod
    def from_environment(cls, environ=None):
        env = os.environ if environ is None else environ
        # No implicit fallback to 3425, UI auth, managed keys, or discovered identity.
        if (env.get("WELFARE_MAGPIE_BACKEND") != "admin-v0.1.4685"
                or not SCHEMA_EVIDENCE_SHA256
                or env.get("WELFARE_ADMIN_TRUSTED_SCHEMA") != SCHEMA_EVIDENCE_SHA256):
            raise AdminConfigurationError()
        return cls(env.get("WELFARE_ADMIN_BASE_URL", ""), env.get("WELFARE_ADMIN_CREDENTIAL_FILE", ""))


def _open_without_symlinks(path, flags):
    # Walk via directory descriptors: an ancestor replaced after lstat must not
    # redirect the credential read. No chmod, directory creation or discovery.
    directory_flags = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open("/", directory_flags | getattr(os, "O_CLOEXEC", 0))
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, directory_flags, dir_fd=parent)
            os.close(parent)
            parent = child
        return os.open(path.name, flags, dir_fd=parent)
    finally:
        os.close(parent)


def read_private_credential(filename, forbidden_paths=()):
    """Read only an explicitly configured synthetic/installed dedicated identity.

    Check before opening, use O_NOFOLLOW and fstat, and never normalize multi-line
    secrets into a header. An optional single final LF is a file terminator only.
    """
    descriptor = None
    try:
        path = Path(filename)
        if (not path.is_absolute() or str(path) != filename or ".." in path.parts
                or path.name in ("ui.token", "managed_keys.json", "providers.env", "console_meta.json", "credentials.env")):
            raise ValueError
        for component in (path, *path.parents):
            if component.is_symlink():
                raise ValueError
        if any(path == Path(value) for value in forbidden_paths):
            raise ValueError
        if not hasattr(os, "getuid") or not hasattr(os, "O_NOFOLLOW"):
            raise ValueError
        flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
        descriptor = _open_without_symlinks(path, flags)
        before = os.fstat(descriptor)
        mode = stat.S_IMODE(before.st_mode)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_nlink != 1
                or mode & ~0o600 or not mode & 0o400 or before.st_size > MAX_CREDENTIAL_BYTES):
            raise ValueError
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = None
            raw = stream.read(MAX_CREDENTIAL_BYTES + 1)
            after = os.fstat(stream.fileno())
        if (len(raw) > MAX_CREDENTIAL_BYTES or before.st_dev != after.st_dev
                or before.st_ino != after.st_ino or before.st_mtime_ns != after.st_mtime_ns
                or before.st_size != after.st_size or before.st_mode != after.st_mode
                or after.st_uid != before.st_uid or after.st_nlink != 1):
            raise ValueError
        if raw.endswith(b"\n"):
            raw = raw[:-1]
        if not raw or any(value < 33 or value > 126 for value in raw):
            raise ValueError
        return raw.decode("ascii")
    except (OSError, TypeError, ValueError):
        raise AdminConfigurationError() from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


@dataclass(frozen=True)
class WriteTicket:
    entity: str
    operation: str
    nonce: str


class WriteJournal:
    """Payload-free intent in existing meta; caller owns the non-reentrant LOCK.

    Callbacks MUST be the existing _unlocked readers/atomic writer. Persist begin
    before sending; a leftover intent is as blocking as unknown after restart.
    Only an operation-specific, evidence-proved acknowledgement/readback may
    call confirm. This class never retries, infers success or performs recovery.
    """
    namespace = "magpie_admin_writes"
    entity_pattern = re.compile(r"(?:provider|group|key|key-create):[A-Za-z0-9_-]{1,64}")
    operation_pattern = re.compile(r"[a-z][a-z0-9_-]{0,47}")

    def __init__(self, read_meta_unlocked, write_meta_unlocked):
        self._read = read_meta_unlocked
        self._write = write_meta_unlocked

    def _load(self):
        try:
            meta = copy.deepcopy(self._read())
            if not isinstance(meta, dict):
                raise ValueError
            state = meta.setdefault(self.namespace, {"version": VERSION, "intents": {}})
            if not isinstance(state, dict) or state.get("version") != VERSION:
                raise ValueError
            intents = state.get("intents")
            if not isinstance(intents, dict):
                raise ValueError
            for entity, record in intents.items():
                if (not isinstance(entity, str) or not self.entity_pattern.fullmatch(entity)
                        or not isinstance(record, dict) or set(record) != {"operation", "nonce", "state"}
                        or not isinstance(record["operation"], str) or not self.operation_pattern.fullmatch(record["operation"])
                        or not isinstance(record["nonce"], str) or not re.fullmatch(r"[0-9a-f]{32}", record["nonce"])
                        or record["state"] not in ("intent", "unknown")):
                    raise ValueError
            return meta, intents
        except Exception:
            raise AdminError("admin_journal_unavailable") from None

    def begin(self, entity, operation):
        if (not isinstance(entity, str) or not self.entity_pattern.fullmatch(entity)
                or not isinstance(operation, str) or not self.operation_pattern.fullmatch(operation)):
            raise AdminError("admin_journal_invalid")
        meta, intents = self._load()
        if entity in intents:
            raise AdminError("admin_write_pending", uncertain=True)
        ticket = WriteTicket(entity, operation, secrets.token_hex(16))
        intents[entity] = {"operation": operation, "nonce": ticket.nonce, "state": "intent"}
        try:
            self._write(meta)
        except Exception:
            # No network write has started, even if local persistence was partial.
            raise AdminError("admin_intent_not_saved") from None
        return ticket

    def _matching(self, ticket):
        meta, intents = self._load()
        if (not isinstance(ticket, WriteTicket) or ticket.entity not in intents
                or intents[ticket.entity]["nonce"] != ticket.nonce
                or intents[ticket.entity]["operation"] != ticket.operation):
            raise AdminError("admin_write_pending", uncertain=True)
        return meta, intents

    def unknown(self, ticket):
        try:
            meta, intents = self._matching(ticket)
            intents[ticket.entity]["state"] = "unknown"
            self._write(meta)
        except Exception:
            # The durable pre-write intent still blocks future writes if this
            # second persistence fails. Never compensate from a masked snapshot.
            raise AdminError("admin_write_pending", uncertain=True) from None

    def confirm(self, ticket):
        try:
            meta, intents = self._matching(ticket)
            del intents[ticket.entity]
            self._write(meta)
        except Exception:
            raise AdminError("admin_write_pending", uncertain=True) from None


def _reject_constant(value):
    raise ValueError


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


class AdminClient:
    """One non-retrying request per internal allowlisted operation.

    Literal loopback + http.client avoids proxy environment/configuration and
    never follows Location. A watchdog shuts down only this connection socket
    to enforce the total budget even for slowly streamed headers/bodies. No
    server-side cancellation/rollback is implied by that client-side deadline.
    """
    def __init__(self, config, operations, *, forbidden_credentials=()):
        if not isinstance(config, AdminConfig) or not isinstance(operations, dict):
            raise AdminConfigurationError()
        if any(not isinstance(key, str) or not isinstance(value, Operation) for key, value in operations.items()):
            raise AdminConfigurationError()
        self.config = config
        self._operations = dict(operations)
        self._forbidden_credentials = tuple(forbidden_credentials)

    def request(self, operation, body=None):
        if not isinstance(operation, str):
            raise AdminConfigurationError()
        spec = self._operations.get(operation)
        if spec is None:
            raise AdminConfigurationError()
        try:
            payload = None if body is None else json.dumps(body, ensure_ascii=False, allow_nan=False,
                                                         separators=(",", ":")).encode("utf-8")
            if payload is not None and (len(payload) > MAX_BYTES or spec.method == "GET"):
                raise ValueError
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise AdminError("admin_request_invalid") from None
        secret = read_private_credential(self.config.credential_file, self._forbidden_credentials)
        parsed = urlsplit(self.config.base_url)
        connection_type = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
        arguments = {"host": parsed.hostname, "port": parsed.port, "timeout": IO_TIMEOUT}
        try:
            if parsed.scheme == "https":
                arguments["context"] = ssl.create_default_context()
            connection = connection_type(**arguments)
            # Do not inherit another caller's process-wide HTTP wire debugging.
            connection.set_debuglevel(0)
        except Exception:
            raise AdminConfigurationError() from None
        expired = threading.Event()
        finished = threading.Event()
        started = time.monotonic()
        sent = False
        active_socket = [None]

        def expire():
            if finished.is_set():
                return
            expired.set()
            # Keep the socket even when an HTTP/1.0 response takes ownership
            # and HTTPConnection.sock becomes None before body reading.
            sock = active_socket[0]
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            connection.close()

        timer = threading.Timer(OPERATION_BUDGET, expire)
        timer.daemon = True
        timer.start()
        try:
            # Only these internally constructed headers; no caller/browser header bag.
            headers = {"Authorization": "Bearer " + secret, "Accept": "application/json"}
            if payload is not None:
                headers["Content-Type"] = "application/json"
            connection.connect()
            active_socket[0] = connection.sock
            if expired.is_set():
                raise TimeoutError
            # Once request() starts, failure can mean the server already committed.
            sent = True
            connection.request(spec.method, ADMIN_PREFIX + spec.path, body=payload, headers=headers)
            response = connection.getresponse()
            status = response.status
            raw = response.read(MAX_BYTES + 1)
            if expired.is_set() or time.monotonic() - started >= OPERATION_BUDGET:
                raise TimeoutError
            if len(raw) > MAX_BYTES:
                raise ValueError
            content_type = (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                raise ValueError
            data = json.loads(raw, parse_constant=_reject_constant, object_pairs_hook=_unique_object)
            if not isinstance(data, (dict, list)):
                raise ValueError
            if status != 200:
                error = data.get("error") if isinstance(data, dict) else None
                code = error.get("code") if isinstance(error, dict) else None
                rejected = ((status == 401 and code == "admin_key_required")
                            or (status == 403 and code in ("gateway_key_not_admin", "admin_browser_refused", "admin_host_refused"))
                            or (status == 503 and code == "admin_unavailable"))
                # Never expose arbitrary upstream messages/codes or map admin auth to UI 401.
                raise AdminError("admin_unavailable", uncertain=spec.write and not rejected)
            return data
        except AdminError:
            raise
        except Exception:
            raise AdminError("admin_transport_failure", uncertain=spec.write and sent) from None
        finally:
            finished.set()
            timer.cancel()
            connection.close()
            timer.join(timeout=1)


OPERATIONS = {
    "keys": Operation("GET", "gateway-keys"),
    "key-add": Operation("POST", "add-key", write=True, secret=True),
    "key-rotate": Operation("POST", "rotate-key", write=True, secret=True),
    "key-remove": Operation("POST", "remove-key", write=True),
    "key-models": Operation("POST", "models-key", write=True),
    "key-accounts": Operation("POST", "accounts-key", write=True),
    "key-limit": Operation("POST", "limit-key", write=True),
    "groups": Operation("GET", "routing-groups"),
    "group-create": Operation("POST", "routing-groups/create", write=True),
    "group-update": Operation("POST", "routing-groups/update", write=True),
}
NATIVE_MODES = frozenset(("order", "rotate", "smart", "drain", "usage", "pace", "weight", "manual"))


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None


def _text(value, maximum=2048):
    return isinstance(value, str) and len(value) <= maximum and not any(ord(c) < 32 or ord(c) == 127 for c in value)


def _strings(value):
    if not isinstance(value, list) or len(value) > 10000 or any(not _text(item) for item in value):
        raise AdminError("admin_schema_mismatch")
    return list(value)


def created_key_id(secret):
    # access.go:597-616,1443-1447,1471-1474. CREATE ONLY: rotate keeps its old ID.
    if not isinstance(secret, str) or not secret or len(secret) > MAX_CREDENTIAL_BYTES:
        raise AdminError("admin_schema_mismatch", uncertain=True)
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16]


def daily_limit(tokens, cost):
    if (type(tokens) is not int or not 0 < tokens < 2 ** 63 or isinstance(cost, bool)
            or not isinstance(cost, (int, float)) or not 0 <= cost <= 1e308):
        raise AdminError("admin_limit_invalid")
    with localcontext() as context:
        context.prec = 400  # Covers all finite supported USD floats without context overflow.
        rounded = float(Decimal(str(cost)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
    return {"period": "day", "tokens": tokens, "cost": rounded}


def _simple_window(window):
    if not isinstance(window, dict) or set(window) - {"period", "tokens", "cost"}:
        return False
    tokens, cost = window.get("tokens", 0), window.get("cost", 0)
    return (window.get("period") == "day" and type(tokens) is int and 0 <= tokens < 2 ** 63
            and not isinstance(cost, bool) and isinstance(cost, (int, float)) and 0 <= cost < float("inf"))


class MagpieAdminAdapter:
    """Narrow source-reviewed Keys/Groups; Provider capability stays closed.

    No entire masked key/provider/group object is sent back. Additional native
    fields are never public output. Unknown or multi-window limits are not
    replaced by the console's single daily-limit control.
    """
    def __init__(self, client):
        self.client = client

    @classmethod
    def from_environment(cls, *, forbidden_credentials=()):
        return cls(AdminClient(AdminConfig.from_environment(), OPERATIONS,
                               forbidden_credentials=forbidden_credentials))

    @staticmethod
    def normalize_keys(data):
        try:
            if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
                raise ValueError
            result, seen = [], set()
            for row in data["keys"]:
                if (not isinstance(row, dict) or not _identifier(row.get("id")) or row["id"] in seen
                        or not _text(row.get("name"), 512) or not _text(row.get("masked", ""))
                        or any(type(row.get(flag, False)) is not bool for flag in ("readOnly", "admin", "memory"))):
                    raise ValueError
                seen.add(row["id"])
                models = _strings(row.get("models", []))
                accounts = _strings(row.get("accounts", []))
                limits = row.get("limits", [])
                legacy = row.get("limit")
                if not isinstance(limits, list) or any(not isinstance(item, dict) for item in limits):
                    raise ValueError
                if legacy is not None and not isinstance(legacy, dict):
                    raise ValueError
                if not limits and not legacy:
                    public_limit = None
                elif len(limits) == 1 and not legacy and _simple_window(limits[0]):
                    public_limit = ({"tokens": limits[0].get("tokens", 0), "cost": limits[0].get("cost", 0)}
                                    if limits[0].get("tokens", 0) or limits[0].get("cost", 0) else None)
                else:
                    public_limit = {"state": "unsupported", "windows": len(limits), "legacy": bool(legacy)}
                result.append({"id": row["id"], "name": row["name"],
                               # Native masked includes a suffix: NEVER call it a real prefix.
                               "prefix": "<masked>", "readOnly": row.get("readOnly", False),
                               "models": models, "accounts": accounts, "limit": public_limit,
                               "_admin": row.get("admin", False), "_memory": row.get("memory", False),
                               "_limits": copy.deepcopy(limits), "_legacy": bool(legacy)})
            return result
        except (TypeError, ValueError, KeyError, AdminError):
            raise AdminError("admin_schema_mismatch") from None

    def keys(self):
        return self.normalize_keys(self.client.request("keys"))

    @staticmethod
    def ordinary(key):
        return {field: copy.deepcopy(key[field]) for field in
                ("id", "name", "prefix", "readOnly", "models", "accounts", "limit")}

    @staticmethod
    def require_business_key(key):
        if key["_admin"] or key["_memory"]:
            raise AdminError("admin_identity_not_manageable")

    def write_key(self, action, *, kid=None, name=None, read_only=False, values=None, limit=None, current=None, existing_ids=()):
        if action == "add":
            operation, payload = "key-add", {"name": name, "readOnly": read_only}
        elif action in ("rotate", "remove"):
            operation, payload = "key-" + action, {"key": kid}
        elif action in ("models", "accounts"):
            operation, payload = "key-" + action, {"key": kid, action: list(values)}
        elif action == "limit":
            if current is None or current["_legacy"] or len(current["_limits"]) > 1 or any(
                    not _simple_window(window) for window in current["_limits"]):
                raise AdminError("admin_limit_shape_blocked")
            operation, payload = "key-limit", {"key": kid, "limit": limit}
            if current["_limits"]:
                payload["index"] = 0
        else:
            raise AdminError("admin_capability_blocked")
        if action != "add" and not _identifier(kid):
            raise AdminError("admin_request_invalid")
        data = self.client.request(operation, payload)
        try:
            keys = self.normalize_keys(data)
            secret = data.get("secret") if action in ("add", "rotate") else None
            if action in ("add", "rotate") and (not _text(secret, MAX_CREDENTIAL_BYTES) or not secret):
                raise ValueError
            target = created_key_id(secret) if action == "add" else kid
            matches = [key for key in keys if key["id"] == target]
            if action == "remove":
                if matches:
                    raise ValueError
                return {"removed": kid}
            if len(matches) != 1 or (action == "add" and target in existing_ids):
                raise ValueError
            self.require_business_key(matches[0])
            result = {"key": matches[0]}
            if secret is not None:
                result["secret"] = secret
            return result
        except (AdminError, TypeError, ValueError, KeyError):
            # A successful HTTP exchange can still have an unknown committed write.
            raise AdminError("admin_write_response_unverified", uncertain=True) from None

    @staticmethod
    def normalize_groups(data):
        try:
            if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
                raise ValueError
            result = {}
            for row in data["groups"]:
                if (not isinstance(row, dict) or not _identifier(row.get("id")) or row["id"] in result
                        or not _text(row.get("name", ""), 512) or not _text(row.get("note", ""))
                        or not _text(row.get("routing", ""), 64)):
                    raise ValueError
                result[row["id"]] = {"id": row["id"], "name": row.get("name", ""), "note": row.get("note", ""),
                                     "routing": row.get("routing", ""), "members": _strings(row.get("members", [])),
                                     "hasMatch": bool(row.get("match"))}
            return result
        except (AdminError, TypeError, ValueError, KeyError):
            raise AdminError("admin_schema_mismatch") from None

    def groups(self):
        return self.normalize_groups(self.client.request("groups"))

    @staticmethod
    def group_plan(gid, draft, native, previous_owned=()):
        if not _identifier(gid) or not isinstance(draft, dict):
            raise AdminError("admin_request_invalid")
        if native is not None and native["routing"] not in NATIVE_MODES:
            raise AdminError("admin_group_strategy_blocked")
        payload = {"id": gid}
        for local, remote in (("title", "name"), ("desc", "note")):
            if local in draft:
                if not _text(draft[local], 512 if local == "title" else 2048):
                    raise AdminError("admin_request_invalid")
                payload[remote] = draft[local]
        if "mode" in draft or native is None:
            routing = draft.get("mode", "order")
            if routing not in NATIVE_MODES:
                raise AdminError("admin_group_strategy_blocked")
            payload["routing"] = routing
        owned = None
        if "members" in draft or native is None:
            requested = list(dict.fromkeys(_strings(draft.get("members", []))))
            existing = native["members"] if native is not None else []
            previous = set(_strings(list(previous_owned)))
            existing_members = set(existing)
            # Requesting an existing foreign member does not transfer ownership.
            owned = [member for member in requested if member in previous or member not in existing_members]
            payload["members"] = list(dict.fromkeys([member for member in existing if member not in previous] + requested))
            # Source update handler removes matched/placed when members changes.
            # No match-derived members can be reconstructed safely from this draft.
            if native is not None and native["hasMatch"]:
                raise AdminError("admin_group_match_blocked")
        if native is None and not payload.get("members"):
            raise AdminError("admin_group_empty")
        if native is not None and payload.get("members") == []:
            raise AdminError("admin_group_empty")
        return ("group-create" if native is None else "group-update"), payload, owned

    def write_group(self, operation, payload):
        if operation not in ("group-create", "group-update"):
            raise AdminError("admin_capability_blocked")
        data = self.client.request(operation, payload)
        try:
            groups = self.normalize_groups(data)
            if payload["id"] not in groups:
                raise ValueError
            return groups[payload["id"]]
        except (AdminError, TypeError, KeyError, ValueError):
            raise AdminError("admin_write_response_unverified", uncertain=True) from None
