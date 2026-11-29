"""Offline stdlib acceptance tests. Never uses real HOME, suppliers, Docker or SSH."""
import concurrent.futures
import contextlib
import errno
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
import urllib.response


sys.dont_write_bytecode = True  # importing backend must not leave cache files in the repo
ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "welfare" / "ui" / "server.py"
PUBLIC_DNS = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
SECRET = "synthetic-" + "upstream-key-not-real"


class Response:
    status = 200

    def __init__(self, body):
        self.body = body
        self.read_limits = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, limit):
        self.read_limits.append(limit)
        return self.body[:limit]


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="welfare-test-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {
            "HOME": str(self.base / "home"), "USERPROFILE": str(self.base / "home"),
            "WELFARE_DIR": str(self.base / "welfare"), "WELFARE_MAGPIE_STUB": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        spec = importlib.util.spec_from_file_location("isolated_welfare_server", SERVER)
        self.s = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.s)
        self.dns = mock.patch.object(self.s, "_resolve_addresses", return_value=PUBLIC_DNS)
        self.dns.start()
        self.addCleanup(self.dns.stop)
        # Any unmocked outbound request or real process is a test failure.
        self.external = mock.patch.object(self.s.urllib.request.OpenerDirector, "open",
                                          side_effect=AssertionError("Unexpected external HTTP"))
        self.external.start()
        self.addCleanup(self.external.stop)
        self.process = mock.patch.object(self.s.subprocess, "run",
                                         side_effect=AssertionError("Unexpected real subprocess"))
        self.process_mock = self.process.start()
        self.addCleanup(self.process.stop)
        Path(self.s.UI_DIR).mkdir(parents=True)
        shutil.copyfile(ROOT / "welfare" / "ui" / "index.html", Path(self.s.UI_DIR) / "index.html")
        # Load old metadata BEFORE startup: unknown check-in data must be harmless.
        Path(self.s.META).write_text(json.dumps({"legacy_checkin": {"unknown": True}}), encoding="utf-8")
        self.s.load_token()
        self.http = self.s.ThreadingHTTPServer(("127.0.0.1", 0), self.s.Handler)
        self.http.daemon_threads = True
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_http)

    def stop_http(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())

    def request(self, method, path, body=None, auth=True, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=8)
        values = {"X-Welfare-Token": self.s.TOKEN} if auth else {}
        if body is not None:
            values["Content-Type"] = "application/json"
        values.update(headers or {})
        try:
            conn.request(method, path, json.dumps(body) if body is not None else None, values)
            response = conn.getresponse()
            data = response.read().decode("utf-8")
            if "application/json" in response.getheader("Content-Type", ""):
                data = json.loads(data)
            return response.status, data
        finally:
            conn.close()

    def sync(self, sid="offline-test", proto="openai", **changes):
        body = {"id": sid, "name": "Offline channel", "baseUrl": "https://api.example.com/v1",
                "apiKey": SECRET, "proto": proto, "models": ["model-a"], "connect": True}
        body.update(changes)
        code, data = self.request("POST", "/api/channels/sync", body)
        self.assertEqual(code, 200, data)
        self.assertNotIn(SECRET, json.dumps(data))
        self.assertNotIn("apiKey", json.dumps(data))
        return data

    def add_key(self, **changes):
        body = {"name": "offline-key", **changes}
        code, data = self.request("POST", "/api/gateway-keys", body)
        self.assertEqual(code, 200, data)
        self.assertTrue(data["secret"].startswith("sk-stub-"))
        return data["key"]["id"], data["secret"]

    def test_auth_home_and_host(self):
        for path in ("/", "/api/state", "/api/gateway-keys"):
            self.assertEqual(self.request("GET", path, auth=False)[0], 401)
            self.assertEqual(self.request("GET", path, headers={"X-Welfare-Token": "wrong"})[0], 401)
        self.assertEqual(self.request("GET", "/api/state", headers={"Host": "evil.example"})[0], 403)
        code, page = self.request("GET", "/?t=" + self.s.TOKEN, auth=False)
        self.assertEqual(code, 200)
        self.assertNotIn("__TOKEN__", page)
        self.assertIn(self.s.TOKEN, page)
        self.assertEqual(self.request("GET", "/api/state", auth=False,
                                      headers={"Authorization": "Bearer " + self.s.TOKEN})[0], 200)

    def test_sync_header_only_and_json(self):
        body = {"id": "header-test"}
        for suffix, headers in (("?t=" + self.s.TOKEN, {}),
                                ("", {"Authorization": "Bearer " + self.s.TOKEN}),
                                ("?t=" + self.s.TOKEN, {"X-Welfare-Token": "wrong"}),
                                ("", {"X-Welfare-Token": "é"})):
            self.assertEqual(self.request("POST", "/api/channels/sync" + suffix, body,
                                          auth=False, headers=headers)[0], 401)
        self.assertEqual(self.request("POST", "/api/channels/sync", body,
                                      headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("POST", "/api/channels/sync", [1])[0], 400)
        self.assertEqual(self.request("POST", "/api/channels/sync", body)[0], 400)

    def test_removed_checkin_every_verb(self):
        for path in ("/api/checkin/state", "/api/checkin/export", "/api/checkin/sites",
                     "/api/checkin/agentrouter/save", "/api/checkin/agentrouter"):
            for method in ("GET", "POST", "DELETE"):
                self.assertEqual(self.request(method, path, {} if method == "POST" else None)[0], 404)
        self.assertFalse((ROOT / "welfare" / "ui" / "checkin_manager.py").exists())

    def test_sync_three_protocols_idempotency_and_updates(self):
        for proto in ("openai", "anthropic", "gemini"):
            sid = "offline-" + proto
            first = self.sync(sid, proto)
            self.assertEqual(first, self.sync(sid, proto))
            second_key = "replacement-synthetic-key"
            self.sync(sid, proto, apiKey=second_key, baseUrl="https://new.example.com/v1",
                      models=["model-b", "model-c"], name="Changed")
            self.assertEqual(self.s.read_env()[self.s.key_var(sid)], second_key)
            self.assertEqual(self.s._STUB["providers"][sid], {
                "baseUrl": "https://new.example.com/v1", "proto": proto, "models": ["model-b", "model-c"]})
            self.assertNotIn(second_key, str(self.s._STUB))
            self.sync(sid, proto, connect=False, apiKey="")
            self.assertNotIn(sid, self.s._STUB["providers"])
        self.assertEqual(len(self.s.read_meta()["custom_sites"]), 3)
        self.assertEqual(self.s.read_meta()["legacy_checkin"], {"unknown": True})
        for path in (self.s.ENVF, self.s.META, self.s.TOKENF):
            if os.name != "nt":
                self.assertEqual(Path(path).stat().st_mode & 0o777, 0o600)
        state = self.request("GET", "/api/state")[1]
        self.assertNotIn(SECRET, json.dumps(state))
        self.assertNotIn("replacement-synthetic-key", json.dumps(state))

    def test_preset_sync_delete_and_custom_delete(self):
        data = self.sync("agentrouter", "anthropic")
        self.assertEqual(data["channel"]["proto"], "anthropic")
        code, data = self.request("POST", "/api/channels/sync", {
            "id": "agentrouter", "name": "Preset", "apiKey": SECRET, "proto": "gemini", "connect": False})
        self.assertEqual(code, 200, data)
        code, data = self.request("DELETE", "/api/sites/agentrouter")
        self.assertEqual((code, data), (409, {"error": "预设站点不允许删除，仅支持断开或清 Key"}))
        self.sync()
        self.assertEqual(self.request("DELETE", "/api/sites/offline-test")[0], 200)
        self.assertNotIn("offline-test", self.s.read_meta()["custom_sites"])
        self.assertNotIn(self.s.key_var("offline-test"), self.s.read_env())
        self.assertEqual(self.request("DELETE", "/api/sites/no-site")[0], 404)
        self.assertEqual(self.request("DELETE", "/api/sites/agentrouter/key")[0], 200)

    def test_legacy_site_validation_and_no_env_alias_overwrite(self):
        for sid, base in (("http-site", "http://example.com"), ("local-site", "https://127.0.0.1")):
            with mock.patch.object(self.s, "_resolve_addresses", return_value=[
                    (2, 1, 6, "", ("127.0.0.1", 443))]):
                self.assertEqual(self.request("POST", "/api/sites", {
                    "id": sid, "baseUrl": base, "apiKey": SECRET})[0], 400)
        self.sync("alias-test")
        code, _ = self.request("POST", "/api/sites", {"id": "alias_test",
                   "baseUrl": "https://api.example.com", "apiKey": "other-synthetic-key"})
        self.assertEqual(code, 409)
        code, _ = self.request("POST", "/api/channels/sync", {
            "id": "alias_test", "name": "Alias", "baseUrl": "https://api.example.com",
            "apiKey": "other-synthetic-key", "proto": "openai", "models": [], "connect": False})
        self.assertEqual(code, 409)
        self.assertEqual(self.s.read_env()[self.s.key_var("alias-test")], SECRET)
        self.assertEqual(self.request("POST", "/api/sites/alias-test/save", {
            "baseUrl": "http://example.com"})[0], 400)
        self.assertEqual(self.request("POST", "/api/sites/alias-test/save", {"proto": "unsupported"})[0], 400)
        self.assertEqual(self.request("POST", "/api/sites/alias-test/save", {"apiKey": "$(touch)"})[0], 400)
        self.s.write_env_var("ORPHAN_ID_API_KEY", SECRET)
        self.assertEqual(self.request("POST", "/api/sites", {
            "id": "orphan-id", "baseUrl": "https://api.example.com"})[0], 409)

    def test_legacy_blank_key_save_preserves_key_and_connect_validation(self):
        self.sync()
        code, data = self.request("POST", "/api/sites/offline-test/save", {"apiKey": ""})
        self.assertEqual(code, 200, data)
        self.assertEqual(self.s.read_env()[self.s.key_var("offline-test")], SECRET)
        # Even preexisting unsafe URL values cannot bypass connect validation.
        self.s.write_env_var(self.s.base_var("offline-test"), "http://127.0.0.1")
        self.assertEqual(self.request("POST", "/api/sites/offline-test/connect", {})[0], 400)

    def test_historical_aliases_cannot_write_each_others_key(self):
        with self.s.LOCK:
            meta = self.s._read_meta_unlocked()
            meta["custom_sites"] = {sid: {"name": sid, "baseUrl": "https://api.example.com", "proto": "openai"}
                                    for sid in ("old-alias", "old_alias")}
            self.s._write_meta_unlocked(meta)
            self.s._write_env_unlocked({"OLD_ALIAS_API_KEY": SECRET})
        for sid in ("old-alias", "old_alias"):
            self.assertEqual(self.request("POST", "/api/sites/" + sid + "/save", {"apiKey": "replacement-key"})[0], 409)
            self.assertEqual(self.request("DELETE", "/api/sites/" + sid + "/key")[0], 409)
        self.assertEqual(self.s.read_env()["OLD_ALIAS_API_KEY"], SECRET)

    def test_compile_and_service_definition(self):
        import configparser
        import py_compile
        py_compile.compile(str(SERVER), cfile=str(self.base / "server.pyc"), doraise=True)
        service = configparser.ConfigParser(interpolation=None)
        service.read(ROOT / "welfare" / "ui" / "welfare-ui.service")
        self.assertEqual(service["Service"]["Restart"], "on-failure")
        self.assertEqual(service["Service"]["MemoryMax"], "96M")
        self.assertEqual(service["Service"]["Environment"], "WELFARE_DIR=%h/us-ops/welfare")
        self.assertEqual(service["Service"]["ExecStart"],
                         "/usr/bin/python3 %h/us-ops/welfare/ui/server.py --listen 127.0.0.1:3431")
        self.assertEqual(service["Service"]["UMask"], "0077")

    def test_invalid_sync_is_atomic(self):
        invalid = ({"connect": "yes"}, {"proto": []}, {"models": "wrong"},
                   {"apiKey": "line\nbreak"}, {"baseUrl": "https://example.com/$(bad)"},
                   {"models": ["--option"]}, {"name": None}, {"id": "X"})
        for changes in invalid:
            body = {"id": "invalid-id", "name": "Invalid", "baseUrl": "https://api.example.com",
                    "apiKey": SECRET, "proto": "openai", "models": [], "connect": True, **changes}
            self.assertEqual(self.request("POST", "/api/channels/sync", body)[0], 400, changes)
        self.assertNotIn("invalid-id", self.s.read_meta()["custom_sites"])
        self.assertFalse(Path(self.s.ENVF).exists())

    def test_protocol_probe_paths_and_headers(self):
        captures = []
        opener = mock.Mock()
        for proto, base, path, expected in (
            ("openai", "https://api.example.com/v1", "/v1/models", {"authorization": "Bearer " + SECRET}),
            ("anthropic", "https://api.example.com/v1", "/v1/models",
             {"x-api-key": SECRET, "anthropic-version": "2023-06-01"}),
            ("gemini", "https://api.example.com", "/v1beta/models", {"x-goog-api-key": SECRET}),
            ("gemini", "https://api.example.com/v1beta", "/v1beta/models", {"x-goog-api-key": SECRET})):
            payload = {"models": [{"name": "models/gemini-test"}]} if proto == "gemini" else {
                "data": [{"id": "model-test"}, {"id": SECRET}]}
            response = Response(json.dumps(payload).encode())
            def open_fake(req, timeout):
                captures.append(req)
                self.assertEqual(req.full_url, "https://api.example.com" + path)
                self.assertEqual(timeout, 10)
                self.assertEqual({k.lower(): v for k, v in req.header_items()}, expected)
                return response
            opener.open.side_effect = open_fake
            with mock.patch.object(self.s.urllib.request, "build_opener", return_value=opener) as build:
                code, data = self.request("POST", "/api/channels/probe", {
                    "baseUrl": base, "apiKey": SECRET, "proto": proto})
                self.assertEqual(code, 200, data)
                self.assertEqual(data["models"], ["gemini-test" if proto == "gemini" else "model-test"])
                self.assertEqual(response.read_limits, [self.s.PROBE_MAX + 1])
                self.assertEqual(build.call_args.args[0].proxies, {})
                self.assertIsInstance(build.call_args.args[1], self.s.NoRedirect)
        self.assertEqual(len(captures), 4)
        self.sync()
        with mock.patch.object(self.s.urllib.request, "build_opener", return_value=opener):
            opener.open.side_effect = None
            opener.open.return_value = Response(b'{"data":[{"id":"stored-model"}]}')
            self.assertEqual(self.request("POST", "/api/sites/offline-test/probe", {})[0], 200)

    def test_ssrf_all_dns_addresses_and_legacy_paths(self):
        for address in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "172.16.0.1", "192.168.1.1",
                        "::1", "fc00::1", "fe80::1", "100.64.0.1", "0.0.0.0", "224.0.0.1", "ff02::1"):
            dns = PUBLIC_DNS + [(socket.AF_INET6 if ":" in address else socket.AF_INET,
                                 1, 6, "", (address, 443))]
            with mock.patch.object(self.s, "_resolve_addresses", return_value=dns):
                for path in ("/api/channels/sync", "/api/channels/probe", "/api/sites"):
                    body = {"id": "ssrf-id", "name": "SSRF", "baseUrl": "https://api.example.com",
                            "apiKey": SECRET, "proto": "openai", "models": [], "connect": True}
                    self.assertEqual(self.request("POST", path, body)[0], 400, (address, path))
        for url in ("http://example.com", "https://user:" + "pass" + "@example.com", "https://example.com/#frag",
                    "https://example.com/?key=secret", "https://example.com\\@127.0.0.1"):
            self.assertEqual(self.request("POST", "/api/channels/probe", {
                "baseUrl": url, "apiKey": SECRET, "proto": "openai"})[0], 400)
        with mock.patch.object(self.s, "_resolve_addresses", side_effect=socket.gaierror("synthetic failure")):
            self.assertEqual(self.request("POST", "/api/channels/probe", {
                "baseUrl": "https://api.example.com", "apiKey": SECRET, "proto": "openai"})[0], 400)
        self.assertEqual(self.s.NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://example.com"), None)

    def test_redirect_is_not_followed_by_real_urllib_handler(self):
        visits = []
        class OfflineHTTPS(urllib.request.HTTPSHandler):
            def https_open(inner, req):
                visits.append(req.full_url)
                result = urllib.response.addinfourl(io.BytesIO(b""),
                    {"Location": "https://127.0.0.1/secret"}, req.full_url, 302)
                result.msg = "Found"
                return result
        real_build = urllib.request.build_opener
        def build(*handlers):
            return real_build(*handlers, OfflineHTTPS())
        self.external.stop()
        try:
            with mock.patch.object(self.s.urllib.request, "build_opener", side_effect=build):
                code, data = self.request("POST", "/api/channels/probe", {
                    "baseUrl": "https://api.example.com", "apiKey": SECRET, "proto": "openai"})
                self.assertEqual(code, 502, data)
                self.assertEqual(visits, ["https://api.example.com/models"])
        finally:
            self.external.start()

    def test_probe_timeout_size_error_no_secret(self):
        opener = mock.Mock()
        for result in (TimeoutError(SECRET), urllib.error.HTTPError("https://api.example.com", 401, SECRET, {}, None),
                       Response(b"x" * (self.s.PROBE_MAX + 1)), Response(b"not-json")):
            opener.open.side_effect = result if isinstance(result, Exception) else None
            opener.open.return_value = result
            with mock.patch.object(self.s.urllib.request, "build_opener", return_value=opener):
                code, data = self.request("POST", "/api/channels/probe", {
                    "baseUrl": "https://api.example.com", "apiKey": SECRET, "proto": "openai"})
                self.assertEqual(code, 502)
                self.assertNotIn(SECRET, json.dumps(data))

    def test_key_single_plaintext_channel_masked_list_and_ownership(self):
        with mock.patch.object(self.s, "clean", wraps=self.s.clean) as scrub:
            kid, secret = self.add_key(readOnly=True)
            self.assertFalse(any(secret in str(call) for call in scrub.call_args_list))
        self.assertEqual(self.s.read_managed(), {kid})
        self.assertEqual(json.loads(Path(self.s.MANAGED).read_text()), {"ids": [kid]})
        if os.name != "nt":
            self.assertEqual(Path(self.s.MANAGED).stat().st_mode & 0o777, 0o600)
        code, data = self.request("GET", "/api/gateway-keys")
        self.assertEqual(code, 200)
        key = next(key for key in data["keys"] if key["id"] == kid)
        self.assertTrue(key["prefix"].endswith("***"))
        self.assertTrue(key["managed"])
        self.assertNotIn(secret, json.dumps(data))
        self.assertNotIn(secret, str(self.s._STUB))
        code, rotated = self.request("POST", "/api/gateway-keys/" + kid + "/rotate", {})
        self.assertEqual(code, 200)
        self.assertNotEqual(rotated["secret"], secret)
        for path in ("/api/gateway-keys", "/api/state"):
            data = self.request("GET", path)[1]
            self.assertNotIn(secret, json.dumps(data))
            self.assertNotIn(rotated["secret"], json.dumps(data))
        for file in Path(self.s.WELFARE).rglob("*"):
            if file.is_file():
                self.assertNotIn(secret, file.read_text(encoding="utf-8"))
                self.assertNotIn(rotated["secret"], file.read_text(encoding="utf-8"))

    def test_protected_keys_all_writes_403(self):
        for kid in (self.s.CHINA_KEY_ID, "china-ccr", "local-pc", "cn-claude-code", "not-managed"):
            for action in ("rotate", "models", "limit", "accounts"):
                self.assertEqual(self.request("POST", "/api/gateway-keys/%s/%s" % (kid, action), {})[0], 403)
            self.assertEqual(self.request("DELETE", "/api/gateway-keys/" + kid)[0], 403)

    def test_managed_models_accounts_limit_and_remove(self):
        kid, secret = self.add_key()
        base = "/api/gateway-keys/" + kid
        for action, body, value in (
            ("models", {"models": ["group/claude"]}, ["group/claude"]),
            ("accounts", {"accounts": ["provider/account"]}, ["provider/account"]),
            ("limit", {"tokens": 120, "cost": 1.2}, {"tokens": 120, "cost": 1.2}),
            ("models", {"models": []}, []), ("accounts", {"accounts": []}, []),
            ("limit", {"action": "off"}, None)):
            code, data = self.request("POST", base + "/" + action, body)
            self.assertEqual(code, 200, data)
            self.assertEqual(data["key"][action], value)
            self.assertNotIn(secret, json.dumps(data))
        for body in ({"tokens": 0}, {"tokens": True}, {"tokens": 1, "cost": float("nan")}, {"tokens": 1, "cost": -1}):
            self.assertEqual(self.request("POST", base + "/limit", body)[0], 400)
        self.assertEqual(self.request("DELETE", base)[0], 200)
        self.assertEqual(self.s.read_managed(), set())
        self.assertEqual(self.request("POST", base + "/rotate", {})[0], 403)

    def test_corrupt_managed_fails_closed(self):
        self.add_key()
        for text in ('{"ids": "wrong"}', '{"ids":["valid"],"secret":"not-allowed"}', 'not json'):
            Path(self.s.MANAGED).write_text(text)
            self.assertEqual(self.request("POST", "/api/gateway-keys/local-pc/rotate", {})[0], 503)
            self.assertEqual(self.request("GET", "/api/gateway-keys")[0], 503)

    def test_pool_authorization_hint_no_permission_change_and_apply(self):
        kid, _ = self.add_key()
        self.request("POST", "/api/gateway-keys/" + kid + "/models", {"models": ["group/claude"]})
        before = self.request("GET", "/api/gateway-keys")[1]
        code, data = self.request("POST", "/api/routes/groups", {"id": "new-pool", "title": "New", "mode": "order"})
        self.assertEqual(code, 200, data)
        hints = data["authorizationHints"]
        self.assertIn(kid, [hint["keyId"] for hint in hints])
        self.assertTrue(all("group/new-pool" in hint["command"] for hint in hints))
        self.assertEqual(before, self.request("GET", "/api/gateway-keys")[1])
        self.sync()
        code, data = self.request("POST", "/api/routes/apply", {"groups": [{"id": "new-pool",
            "mode": "order", "members": [{"siteId": "offline-test", "model": "model-a"}]}]})
        self.assertEqual(code, 200, data)
        self.assertTrue(data["reports"][0]["ok"], data)
        self.assertIn("routing=order", self.s._STUB["groups"]["new-pool"])
        self.assertEqual(self.request("DELETE", "/api/routes/groups/new-pool")[0], 200)

    def test_concurrent_rmw_no_loss_no_deadlock(self):
        self.request("GET", "/api/state")  # preset seeding also uses the shared lock
        def write(index):
            self.sync("concurrent-%02d" % index)
            kid, _ = self.add_key(name="key-%02d" % index)
            code, data = self.request("POST", "/api/routes/groups", {
                "id": "pool-%02d" % index, "mode": "order", "title": "Pool"})
            self.assertEqual(code, 200, data)
            self.s.write_env_var("SYNTHETIC_%d_API_KEY" % index, "offline-value")
            return kid
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            futures = [executor.submit(write, i) for i in range(18)]
            kids = [future.result(timeout=20) for future in futures]
        meta = self.s.read_meta()
        self.assertEqual(len(meta["custom_sites"]), 18)
        self.assertTrue(all("pool-%02d" % i in meta["groups"] for i in range(18)))
        self.assertEqual(self.s.read_managed(), set(kids))
        self.assertTrue(all("SYNTHETIC_%d_API_KEY" % i in self.s.read_env() for i in range(18)))
        self.assertEqual(meta["legacy_checkin"], {"unknown": True})
        self.assertFalse(self.s.LOCK.locked())
        self.assertFalse(list(Path(self.s.WELFARE).glob(".welfare-*")))

    def test_clean_and_legacy_security_limits(self):
        value = 'Cookie: sensitive\nSet-Cookie: hidden\nAuthorization: Bearer token\nnew-api-user: 123\nsession=secret; Bearer unsafe sk-abcdefghijk'
        cleaned = self.s.clean(value)
        for secret in ("sensitive", "hidden", "token", "123", "unsafe", "sk-abcdefghijk", "session=secret"):
            self.assertNotIn(secret, cleaned)
        self.assertEqual(self.request("POST", "/api/security/limits", {"personalLocalModel": True})[0], 400)
        code, data = self.request("POST", "/api/security/limits", {"tokens": 1000, "cost": 2,
                                 "redact": True, "personalLocalModel": False})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["security"]["limit"]["tokens"], 1000)
        self.assertEqual(self.request("POST", "/api/security/limits", {"action": "off"})[0], 200)

    def test_strict_stub_rejects_unknown_arguments(self):
        invalid = (["models", "--json"], ["unknown"], ["provider", "rm", "site", "extra"],
                   ["provider", "add", "site", "proto=gemini"], ["settings", "get", "redact", "extra"],
                   ["settings", "set", "anything", "on"], ["gateway-key", "list", "--json"],
                   ["gateway-key", "add", "name", "--json"], ["gateway-key", "rotate", self.s.CHINA_KEY_ID, "extra"],
                   ["gateway-key", "limit", self.s.CHINA_KEY_ID, "day", "--wrong", "1"],
                   ["group", "add", "pool", "models=site/model", "routing=wrong"])
        for args in invalid:
            self.assertNotEqual(self.s.magpie(*args)[0], 0, args)
        self.assertNotEqual(self.s.run(["bash", self.s.ADD_PROVIDER, "site"])[0], 0)
        self.assertNotEqual(self.s.run(["sh", "-c", "unknown"])[0], 0)

    def test_production_cli_missing_evidence_fails_closed(self):
        with mock.patch.object(self.s, "MAGPIE_STUB", False):
            for method, path, body in (
                ("GET", "/api/gateway-keys", None),
                ("POST", "/api/gateway-keys", {"name": "production"}),
                ("POST", "/api/channels/sync", {"id": "production-channel", "name": "Production",
                 "baseUrl": "https://api.example.com", "apiKey": SECRET, "proto": "openai", "models": [], "connect": True})):
                code, data = self.request(method, path, body)
                self.assertEqual(code, 503, data)
                self.assertNotIn(SECRET, json.dumps(data))
            self.assertEqual(self.request("POST", "/api/gateway-keys/local-pc/accounts", {"accounts": []})[0], 403)
        self.assertNotIn("production-channel", self.s.read_meta()["custom_sites"])
        self.assertFalse(Path(self.s.ENVF).exists())
        self.process_mock.assert_not_called()

    def synthetic_magpie(self, *args, **kwargs):
        return self.s._stub_run(self.s.MAGPIE + list(args))

    def test_legacy_openai_connect_preserved_with_mock_process_only(self):
        self.sync("legacy-openai", connect=False, models=[])
        self.sync("legacy-anthropic", "anthropic", connect=False)
        self.sync("legacy-gemini", "gemini", connect=False)
        def fake_process(cmd, **kwargs):
            self.assertEqual(cmd, ["bash", self.s.ADD_PROVIDER, "legacy-openai"])
            self.assertNotIn(SECRET, str(cmd))
            with self.s._STUB_LOCK:
                self.s._STUB["providers"]["legacy-openai"] = {"models": ["model-a"]}
            return subprocess.CompletedProcess(cmd, 0, "do not expose raw CLI output", "")
        self.process_mock.side_effect = fake_process
        with mock.patch.object(self.s, "MAGPIE_STUB", False), \
                mock.patch.object(self.s, "magpie", side_effect=self.synthetic_magpie):
            self.assertEqual(self.request("POST", "/api/sites/unknown-id/connect", {})[0], 404)
            self.assertEqual(self.request("POST", "/api/sites/agentrouter/connect", {})[0], 400)
            for sid in ("legacy-anthropic", "legacy-gemini"):
                self.assertEqual(self.request("POST", "/api/sites/" + sid + "/connect", {})[0], 503)
            code, data = self.request("POST", "/api/sites/legacy-openai/connect", {})
            self.assertEqual(code, 200, data)
            self.assertTrue(data["applied"])
            self.assertFalse(data["notApplied"])
            self.assertNotIn("do not expose", str(data))
            code, data = self.request("POST", "/api/sites/legacy-openai/connect", {})
            self.assertEqual(code, 200, data)
            self.assertFalse(data["applied"])
            self.assertTrue(data["notApplied"])
            self.assertIn("仅刷新模型", data["output"])
        self.assertEqual(self.process_mock.call_count, 2)

    def test_legacy_openai_creation_preserves_unapplied_models_draft(self):
        self.sync("legacy-models", connect=False, models=["requested-draft-model"])
        def fake_process(cmd, **kwargs):
            self.assertEqual(cmd, ["bash", self.s.ADD_PROVIDER, "legacy-models"])
            with self.s._STUB_LOCK:
                self.s._STUB["providers"]["legacy-models"] = {"models": ["actual-discovered-model"]}
            return subprocess.CompletedProcess(cmd, 0, "synthetic discovery", "")
        self.process_mock.side_effect = fake_process
        with mock.patch.object(self.s, "MAGPIE_STUB", False), \
                mock.patch.object(self.s, "magpie", side_effect=self.synthetic_magpie):
            code, data = self.request("POST", "/api/sites/legacy-models/connect", {})
            self.assertEqual(code, 200, data)
            self.assertFalse(data["applied"])
            self.assertTrue(data["notApplied"])
            self.assertTrue(data["pending"])
            self.assertEqual(data["unappliedFields"], ["models"])
            self.assertEqual(data["models"], ["requested-draft-model"])
            self.assertEqual(self.s.discovered_models()["legacy-models"], ["actual-discovered-model"])
            meta = self.s.read_meta()["channels"]["legacy-models"]
            self.assertTrue(meta["connect"])
            self.assertTrue(meta["pending"])
            self.assertEqual(meta["models"], ["requested-draft-model"])
            code, state = self.request("GET", "/api/state")
            self.assertEqual(code, 200, state)
            row = next(row for row in state["sites"] if row["id"] == "legacy-models")
            self.assertTrue(row["connected"])
            self.assertTrue(row["pending"])
            self.assertEqual(row["models"], ["requested-draft-model"])
            self.assertEqual(self.request("POST", "/api/sites/legacy-models/connect", {})[0], 503)
        self.process_mock.assert_called_once()

    def test_legacy_openai_connect_mock_failure_does_not_claim_success(self):
        self.sync("legacy-failed", connect=False)
        self.process_mock.side_effect = None
        self.process_mock.return_value = subprocess.CompletedProcess([], 1, SECRET, "permission denied")
        before = Path(self.s.META).read_bytes()
        with mock.patch.object(self.s, "MAGPIE_STUB", False), \
                mock.patch.object(self.s, "magpie", side_effect=self.synthetic_magpie):
            code, data = self.request("POST", "/api/sites/legacy-failed/connect", {})
            self.assertEqual(code, 502, data)
            self.assertNotIn(SECRET, str(data))
        self.assertEqual(before, Path(self.s.META).read_bytes())

    def test_delete_missing_provider_is_idempotent_permission_failure_is_not(self):
        original = self.s.magpie
        for suffix in ("", "/key"):
            self.sync("delete-offline", connect=False)
            def missing(*args, **kwargs):
                if args == ("provider", "rm", "delete-offline"):
                    return 1, "", "no provider"
                return original(*args, **kwargs)
            with mock.patch.object(self.s, "magpie", side_effect=missing):
                self.assertEqual(self.request("DELETE", "/api/sites/delete-offline" + suffix)[0], 200)
            self.assertNotIn(self.s.key_var("delete-offline"), self.s.read_env())
        self.sync("delete-protected")
        for result in ((1, "", "permission denied"), (127, "", "no provider"),
                       (1, "", "permission denied: no provider")):
            def failed(*args, **kwargs):
                return result if args == ("provider", "rm", "delete-protected") else original(*args, **kwargs)
            for suffix in ("", "/key"):
                before = (Path(self.s.META).read_bytes(), Path(self.s.ENVF).read_bytes())
                with mock.patch.object(self.s, "magpie", side_effect=failed):
                    self.assertEqual(self.request("DELETE", "/api/sites/delete-protected" + suffix)[0], 502)
                self.assertEqual(before, (Path(self.s.META).read_bytes(), Path(self.s.ENVF).read_bytes()))

    def test_add_ownership_io_failure_revokes_new_key_and_allows_retry(self):
        before = set(self.s._STUB["keys"])
        with mock.patch.object(self.s, "_write_managed_unlocked", side_effect=OSError(SECRET)):
            code, data = self.request("POST", "/api/gateway-keys", {"name": "io-failed-key"})
        self.assertEqual(code, 503, data)
        self.assertFalse(data["recoveryRequired"])
        self.assertEqual(set(self.s._STUB["keys"]), before)
        self.assertNotIn("secret", data)
        self.assertNotIn(SECRET, str(data))
        self.assertEqual(self.s.read_managed(), set())
        kid, _ = self.add_key()
        self.assertEqual(self.s.read_managed(), {kid})

    def test_add_ownership_io_and_revoke_failure_returns_only_recovery_id(self):
        original = self.s.magpie
        def failed_revoke(*args, **kwargs):
            if args[:2] == ("gateway-key", "remove"):
                return 1, SECRET, SECRET
            return original(*args, **kwargs)
        with mock.patch.object(self.s, "_write_managed_unlocked", side_effect=OSError(SECRET)), \
                mock.patch.object(self.s, "magpie", side_effect=failed_revoke):
            code, data = self.request("POST", "/api/gateway-keys", {"name": "orphan-recovery"})
        self.assertEqual(code, 503, data)
        self.assertTrue(data["recoveryRequired"])
        self.assertEqual(set(data), {"error", "keyId", "recoveryRequired"})
        self.assertIn(data["keyId"], self.s._STUB["keys"])
        self.assertNotIn(SECRET, str(data))
        self.assertNotIn("sk-stub-", str(data))
        self.assertEqual(self.s.read_managed(), set())
        # Synthetic manual recovery only; do not touch a real CLI.
        self.assertEqual(self.s.magpie("gateway-key", "remove", data["keyId"])[0], 0)
        self.add_key()

    def test_remove_ownership_cleanup_failure_reports_revoked_and_retry_cleans(self):
        kid, _ = self.add_key()
        with mock.patch.object(self.s, "_write_managed_unlocked", side_effect=OSError(SECRET)):
            code, data = self.request("DELETE", "/api/gateway-keys/" + kid)
        self.assertEqual(code, 200, data)
        self.assertEqual(data["removed"], kid)
        self.assertTrue(data["cleanupPending"])
        self.assertNotIn(SECRET, str(data))
        self.assertNotIn(kid, self.s._STUB["keys"])
        self.assertIn(kid, self.s.read_managed())
        self.assertEqual(self.request("POST", "/api/gateway-keys/" + kid + "/rotate", {})[0], 404)
        code, data = self.request("DELETE", "/api/gateway-keys/" + kid)
        self.assertEqual((code, data), (200, {"removed": kid}))
        self.assertNotIn(kid, self.s.read_managed())

    def test_historical_connected_provider_rejects_production_config_changes(self):
        self.sync("history-live")
        with self.s.LOCK:
            meta = self.s._read_meta_unlocked()
            meta.pop("channels")  # actual provider exists without historical connect flag
            self.s._write_meta_unlocked(meta)
        before = (Path(self.s.META).read_bytes(), Path(self.s.ENVF).read_bytes())
        with mock.patch.object(self.s, "MAGPIE_STUB", False), \
                mock.patch.object(self.s, "magpie", side_effect=self.synthetic_magpie):
            for changes in ({"apiKey": "new-synthetic-value"}, {"baseUrl": "https://new.example.com/v1"},
                            {"proto": "anthropic"}, {"models": ["new-model"]}):
                code, data = self.request("POST", "/api/sites/history-live/save", changes)
                self.assertEqual(code, 503, data)
                self.assertEqual(before, (Path(self.s.META).read_bytes(), Path(self.s.ENVF).read_bytes()))
            # A metadata-only title edit is not a provider configuration mutation.
            code, data = self.request("POST", "/api/sites/history-live/save", {"name": "New title"})
            self.assertEqual(code, 200, data)
            self.assertFalse(data["pending"])
            channel = next(row for row in data["state"]["sites"] if row["id"] == "history-live")
            self.assertTrue(channel["connected"])
        self.process_mock.assert_not_called()

    def test_production_legacy_draft_is_pending_not_implicitly_applied(self):
        self.sync("legacy-draft", connect=False)
        with mock.patch.object(self.s, "MAGPIE_STUB", False), \
                mock.patch.object(self.s, "magpie", side_effect=self.synthetic_magpie):
            code, data = self.request("POST", "/api/sites/legacy-draft/save", {
                "apiKey": "new-draft-synthetic", "baseUrl": "https://draft.example.com/v1"})
            self.assertEqual(code, 200, data)
            self.assertTrue(data["pending"])
            self.assertTrue(data["notApplied"])
            row = next(row for row in data["state"]["sites"] if row["id"] == "legacy-draft")
            self.assertFalse(row["connected"])
            self.assertTrue(row["pending"])
            # Provider created elsewhere cannot turn pending metadata into applied config.
            with self.s._STUB_LOCK:
                self.s._STUB["providers"]["legacy-draft"] = {"models": []}
            self.assertEqual(self.request("POST", "/api/sites/legacy-draft/connect", {})[0], 503)
        self.process_mock.assert_not_called()

    def test_production_provider_status_unknown_does_not_save(self):
        self.sync("status-unknown", connect=False)
        before = (Path(self.s.META).read_bytes(), Path(self.s.ENVF).read_bytes())
        original = self.s.magpie
        def denied(*args, **kwargs):
            return (1, "", "permission denied") if args == ("provider", "status-unknown") else original(*args, **kwargs)
        with mock.patch.object(self.s, "magpie", side_effect=denied):
            self.assertEqual(self.request("POST", "/api/sites/status-unknown/save", {"apiKey": "new-value"})[0], 503)
        self.assertEqual(before, (Path(self.s.META).read_bytes(), Path(self.s.ENVF).read_bytes()))

    def test_pool_hint_failure_returns_committed_success_and_default_order(self):
        Path(self.s.MANAGED).write_text("not-json")
        code, data = self.request("POST", "/api/routes/groups", {"id": "warning-pool"})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["authorizationHints"], [])
        self.assertIn("authorizationWarning", data)
        self.assertEqual(self.s.read_meta()["groups"]["warning-pool"]["mode"], "order")
        self.assertTrue(any(group["id"] == "warning-pool" for group in data["state"]["groups"]))
        self.assertEqual(self.request("POST", "/api/routes/groups", {"id": "warning-pool"})[0], 409)

    def test_stub_disconnect_preserves_other_members_and_routing(self):
        self.sync("pool-one", models=["model-a"])
        self.sync("pool-two", models=["model-b"])
        self.request("POST", "/api/routes/groups", {"id": "shared-pool"})
        code, data = self.request("POST", "/api/routes/apply", {"groups": [{"id": "shared-pool", "mode": "order",
            "members": [{"siteId": "pool-one", "model": "model-a"}, {"siteId": "pool-two", "model": "model-b"}]}]})
        self.assertEqual(code, 200, data)
        self.assertTrue(data["reports"][0]["ok"])
        self.assertEqual(self.request("POST", "/api/sites/pool-one/disconnect", {})[0], 200)
        fields = dict(value.split("=", 1) for value in self.s._STUB["groups"]["shared-pool"])
        self.assertEqual(fields["models"], "pool-two/model-b")
        self.assertEqual(fields["routing"], "order")
        self.assertEqual(self.s.read_meta()["groups"]["shared-pool"]["members"], [
            {"siteId": "pool-two", "model": "pool-two/model-b", "enabled": True}])

    def test_stub_group_set_incremental_name_id_models_and_routing(self):
        self.assertEqual(self.s.magpie("group", "add", "old-pool", "models=one/model-a,two/model-b", "routing=order")[0], 0)
        self.assertEqual(self.s.magpie("group", "set", "old-pool", "name=Renamed", "id=new-pool")[0], 0)
        self.assertNotIn("old-pool", self.s._STUB["groups"])
        fields = dict(value.split("=", 1) for value in self.s._STUB["groups"]["new-pool"])
        self.assertEqual(fields, {"models": "one/model-a,two/model-b", "routing": "order", "name": "Renamed", "id": "new-pool"})
        self.assertEqual(self.s.magpie("group", "set", "new-pool", "models-=one/*")[0], 0)
        self.assertEqual(self.s.magpie("group", "set", "new-pool", "routing=rotate")[0], 0)
        self.assertEqual(self.s.magpie("group", "set", "new-pool", "models=two/model-c")[0], 0)
        fields = dict(value.split("=", 1) for value in self.s._STUB["groups"]["new-pool"])
        self.assertEqual(fields, {"models": "two/model-c", "routing": "rotate", "name": "Renamed", "id": "new-pool"})
        before = list(self.s._STUB["groups"]["new-pool"])
        self.assertNotEqual(self.s.magpie("group", "set", "new-pool", "models=good/model", "unknown=bad")[0], 0)
        self.assertEqual(before, self.s._STUB["groups"]["new-pool"])

    def test_port_conflict_message(self):
        with mock.patch.object(self.s, "ThreadingHTTPServer", side_effect=OSError(errno.EADDRINUSE, "busy")), \
                mock.patch.object(sys, "argv", ["server.py", "--listen", "127.0.0.1:3431"]):
            with self.assertRaisesRegex(SystemExit, "端口已被占用.*纯隧道"):
                self.s.main()


if __name__ == "__main__":
    unittest.main(verbosity=2)
