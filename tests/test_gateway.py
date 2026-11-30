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
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request
import urllib.response


sys.dont_write_bytecode = True  # importing backend must not leave cache files in the repo
ROOT = Path(__file__).resolve().parents[1]
# Optional copied-code/fixed-port acceptance; runtime is still fresh for EVERY test.
SERVER = Path(os.environ.get("WELFARE_TEST_SERVER", ROOT / "welfare/ui/server.py")).resolve()
TEST_PORT = int(os.environ.get("WELFARE_TEST_PORT", "0"))
if TEST_PORT not in (0, 3439):
    raise ValueError("Only the default random port or isolated deployment port 3439 is supported")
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
        self.addCleanup(self.cleanup_runtime)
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
        self.http = self.s.ThreadingHTTPServer(("127.0.0.1", TEST_PORT), self.s.Handler)
        self.http.daemon_threads = True
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_http)

    def cleanup_runtime(self):
        if (self.base / "welfare" / "provider-backups").exists():
            self.tmp._finalizer.detach()
            print("PROVIDER_BACKUP_HOME=" + str(self.base))
        else:
            self.tmp.cleanup()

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
        invalid = ({"connect": "yes"}, {"connect": 1}, {"proto": []}, {"proto": True},
                   {"models": "wrong"}, {"models": [1]}, {"apiKey": "line\nbreak"},
                   {"baseUrl": "https://example.com/$(bad)"}, {"models": ["--option"]},
                   {"name": None}, {"id": "X"}, {"id": None}, {"id": 123}, {"id": "a" * 33})
        for changes in invalid:
            body = {"id": "invalid-id", "name": "Invalid", "baseUrl": "https://api.example.com",
                    "apiKey": SECRET, "proto": "openai", "models": [], "connect": True, **changes}
            self.assertEqual(self.request("POST", "/api/channels/sync", body)[0], 400, changes)
        self.assertNotIn("invalid-id", self.s.read_meta()["custom_sites"])
        self.assertFalse(Path(self.s.ENVF).exists())

    def test_protocol_probe_paths_and_headers(self):
        captures = []
        opener = mock.Mock()
        cases = []
        for proto, prefix, expected in (
            ("openai", "/v1", {"authorization": "Bearer " + SECRET}),
            ("anthropic", "/v1", {"x-api-key": SECRET, "anthropic-version": "2023-06-01"}),
            ("gemini", "/v1beta", {"x-goog-api-key": SECRET})):
            for base_path in ("", "/", prefix, prefix + "/", "/custom/api", "/custom/api/",
                              "/custom" + prefix, "/custom" + prefix + "/"):
                path = (base_path.rstrip("/") or prefix) + "/models"
                cases.append((proto, "https://api.example.com" + base_path, path, expected))
        for proto, base, path, expected in cases:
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
        self.assertEqual(len(captures), 24)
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
                for proto, prefix in (("openai", "/v1"), ("anthropic", "/v1"), ("gemini", "/v1beta")):
                    for base_path in ("", "/", prefix + "/", "/custom/api/"):
                        visits.clear()
                        code, data = self.request("POST", "/api/channels/probe", {
                            "baseUrl": "https://api.example.com" + base_path, "apiKey": SECRET, "proto": proto})
                        self.assertEqual(code, 502, data)
                        self.assertEqual(visits, ["https://api.example.com" +
                            (base_path.rstrip("/") or prefix) + "/models"])
        finally:
            self.external.start()

    def test_probe_timeout_size_error_no_secret(self):
        opener = mock.Mock()
        for result in (TimeoutError(SECRET), urllib.error.HTTPError("https://api.example.com", 401, SECRET, {}, None),
                       Response(b"x" * (self.s.PROBE_MAX + 1)), Response(b"not-json"),
                       Response(b"[]"), Response(b'{"data":{}}'), Response(b"\xff")):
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
                 "baseUrl": "https://api.example.com", "apiKey": SECRET, "proto": "openai", "models": ["unsupported-explicit-model"], "connect": True})):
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
            self.assertEqual(cmd, ["bash", self.s.ADD_PROVIDER, "--create-only", "legacy-openai", "https://api.example.com/v1"])
            self.assertEqual(kwargs["input"], SECRET + "\n")
            self.assertEqual(kwargs["env"]["WELFARE_DIR"], self.s.WELFARE)
            self.assertNotIn(SECRET, str(cmd))
            self.assertNotIn(SECRET, str(kwargs["env"]))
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
            self.assertFalse(data["notApplied"])
            self.assertIn("未声明替换", data["output"])
        self.assertEqual(self.process_mock.call_count, 1)

    def test_legacy_openai_creation_preserves_unapplied_models_draft(self):
        self.sync("legacy-models", connect=False, models=["requested-draft-model"])
        before = Path(self.s.META).read_bytes(), Path(self.s.ENVF).read_bytes()
        with mock.patch.object(self.s, "MAGPIE_STUB", False), \
                mock.patch.object(self.s, "magpie", side_effect=self.synthetic_magpie) as cli:
            code, data = self.request("POST", "/api/sites/legacy-models/connect", {})
            self.assertEqual(code, 503, data)
            cli.assert_not_called()
            self.assertNotIn("legacy-models", self.s._STUB["providers"])
            self.assertEqual(before, (Path(self.s.META).read_bytes(), Path(self.s.ENVF).read_bytes()))
            self.assertEqual(self.s.read_meta()["channels"]["legacy-models"]["models"], ["requested-draft-model"])
        self.process_mock.assert_not_called()

    def test_legacy_openai_connect_mock_failure_does_not_claim_success(self):
        self.sync("legacy-failed", connect=False, models=[])
        self.process_mock.side_effect = None
        self.process_mock.return_value = subprocess.CompletedProcess([], 1, SECRET, "permission denied")
        before = Path(self.s.META).read_bytes()
        with mock.patch.object(self.s, "MAGPIE_STUB", False), \
                mock.patch.object(self.s, "magpie", side_effect=self.synthetic_magpie):
            code, data = self.request("POST", "/api/sites/legacy-failed/connect", {})
            self.assertEqual(code, 503, data)
            self.assertNotIn(SECRET, str(data))
            calls = self.process_mock.call_count
            self.assertEqual(self.request("POST", "/api/sites/legacy-failed/connect", {})[0], 503)
            self.assertEqual(self.process_mock.call_count, calls)
        current = self.s.read_meta()
        self.assertEqual(json.loads(before)["channels"], current["channels"])
        self.assertEqual(current["magpie_admin_writes"]["intents"]["provider:legacy-failed"]["state"], "unknown")
        self.assertNotIn(SECRET, json.dumps(current))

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

    def test_raw_invalid_json_and_content_length(self):
        for raw, content_type, length in ((b"{", "application/json", None),
                                          (b"\xff", "application/json", None),
                                          (b"{}", "application/json", str((1 << 20) + 1)),
                                          (b"{}", "text/plain", None)):
            conn = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=5)
            try:
                headers = {"X-Welfare-Token": self.s.TOKEN, "Content-Type": content_type}
                if length:
                    headers["Content-Length"] = length
                conn.request("POST", "/api/channels/sync", raw, headers)
                response = conn.getresponse()
                self.assertEqual(response.status, 415 if content_type == "text/plain" else 400)
                self.assertNotIn(SECRET, response.read().decode("utf-8"))
            finally:
                conn.close()
        self.assertFalse(Path(self.s.ENVF).exists())

    def test_probe_preserves_stored_urls_and_accepts_all_public_ipv6(self):
        dns = PUBLIC_DNS + [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700:4700::1111", 443, 0, 0))]
        opener = mock.Mock()
        for proto in ("openai", "anthropic", "gemini"):
            self.sync("persist-" + proto, proto, baseUrl="https://api.example.com/custom/api/")
            before = (Path(self.s.ENVF).read_bytes(), Path(self.s.META).read_bytes())
            payload = b'{"models":[{"name":"models/model-a"}]}' if proto == "gemini" else b'{"data":[{"id":"model-a"}]}'
            opener.open.return_value = Response(payload)
            with mock.patch.object(self.s, "_resolve_addresses", return_value=dns), \
                    mock.patch.object(self.s.urllib.request, "build_opener", return_value=opener):
                code, data = self.request("POST", "/api/sites/persist-" + proto + "/probe", {})
                self.assertEqual(code, 200, data)
                self.assertEqual(opener.open.call_args.args[0].full_url, "https://api.example.com/custom/api/models")
            self.assertEqual(before, (Path(self.s.ENVF).read_bytes(), Path(self.s.META).read_bytes()))
        self.assertEqual(self.request("GET", "/models")[0], 404)

    def test_all_production_sync_and_managed_writes_503_without_side_effects(self):
        kid, _ = self.add_key()
        before = {path.name: path.read_bytes() for path in Path(self.s.WELFARE).iterdir() if path.is_file()}
        with mock.patch.object(self.s, "MAGPIE_STUB", False):
            for proto in ("openai", "anthropic", "gemini"):
                body = {"id": "production-" + proto, "name": "Production", "apiKey": SECRET,
                        "baseUrl": "https://api.example.com", "proto": proto, "models": ["unsupported-explicit-model"], "connect": True}
                self.assertEqual(self.request("POST", "/api/channels/sync", body)[0], 503)
            for action in ("rotate", "models", "accounts", "limit"):
                self.assertEqual(self.request("POST", "/api/gateway-keys/" + kid + "/" + action, {})[0], 503)
            self.assertEqual(self.request("DELETE", "/api/gateway-keys/" + kid)[0], 503)
        self.assertEqual(before, {path.name: path.read_bytes() for path in Path(self.s.WELFARE).iterdir() if path.is_file()})
        self.process_mock.assert_not_called()

    def test_port_conflict_message(self):
        with mock.patch.object(self.s, "ThreadingHTTPServer", side_effect=OSError(errno.EADDRINUSE, "busy")), \
                mock.patch.object(sys, "argv", ["server.py", "--listen", "127.0.0.1:3431"]):
            with self.assertRaisesRegex(SystemExit, "端口已被占用.*纯隧道"):
                self.s.main()


@unittest.skipUnless(sys.platform == "linux", "real __main__ ownership smoke requires Linux /proc")
class MainProcessSmokeTests(unittest.TestCase):
    def test_real_main_guarded_process_and_real_port_conflict_serial(self):
        with tempfile.TemporaryDirectory(prefix="welfare-main-") as directory:
            base = Path(directory)
            home, guard = base / "home", base / "guard"
            runtime = home / "us-ops/welfare"
            ui = runtime / "ui"
            ui.mkdir(parents=True)
            guard.mkdir()
            script = ui / "server.py"
            shutil.copyfile(SERVER, script)
            shutil.copyfile(SERVER.with_name("magpie_admin.py"), ui / "magpie_admin.py")
            shutil.copyfile(ROOT / "welfare/ui/index.html", ui / "index.html")
            marker = base / "guard-loaded"
            (guard / "sitecustomize.py").write_text(
                'import os, socket, subprocess, urllib.request\n'
                'def blocked(*args, **kwargs):\n'
                '    raise AssertionError("Unexpected outbound network or subprocess in main smoke")\n'
                'socket.socket.connect = blocked\n'
                'socket.socket.connect_ex = blocked\n'
                'socket.create_connection = blocked\n'
                'socket.getaddrinfo = blocked\n'
                'urllib.request.OpenerDirector.open = blocked\n'
                'subprocess.run = blocked\n'
                'subprocess.Popen = blocked\n'
                'open(os.environ["WELFARE_GUARD_MARKER"], "w").write("guarded")\n')
            env = {"HOME": str(home), "USERPROFILE": str(home), "WELFARE_DIR": str(runtime),
                   "WELFARE_MAGPIE_STUB": "1", "PYTHONPATH": str(guard),
                   "PYTHONDONTWRITEBYTECODE": "1", "WELFARE_GUARD_MARKER": str(marker),
                   "PATH": str(guard), "LANG": "C.UTF-8"}
            with socket.socket() as reservation:
                reservation.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                reservation.bind(("127.0.0.1", TEST_PORT))
                port = reservation.getsockname()[1]
            def start():
                return subprocess.Popen([sys.executable, "-s", "-B", str(script), "--listen", "127.0.0.1:" + str(port)],
                    cwd=str(ui), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, close_fds=True)
            def owns(proc):
                if proc.poll() is not None:
                    return False
                listeners = set()
                with open("/proc/net/tcp", encoding="ascii") as stream:
                    for row in stream:
                        fields = row.split()
                        if len(fields) > 9 and fields[1] == "0100007F:{:04X}".format(port) and fields[3] == "0A":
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
            proc = start()
            output = ""
            try:
                deadline = time.monotonic() + 8
                while not owns(proc):
                    self.assertIsNone(proc.poll(), "owned main exited before listening")
                    self.assertLess(time.monotonic(), deadline, "owned main startup timeout")
                    time.sleep(0.03)
                self.assertEqual(marker.read_text(), "guarded")
                token = (runtime / "ui.token").read_text().strip()
                for method, path, auth, expected in (
                    ("GET", "/", False, 401), ("GET", "/api/state", False, 401),
                    ("GET", "/", True, 200), ("GET", "/api/state", True, 200),
                    ("GET", "/api/gateway-keys", True, 200), ("GET", "/api/checkin/state", True, 404),
                    ("POST", "/api/checkin/state", True, 404), ("DELETE", "/api/checkin/state", True, 404)):
                    self.assertTrue(owns(proc))
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
                    try:
                        headers = {"X-Welfare-Token": token} if auth else {}
                        if method == "POST":
                            headers["Content-Type"] = "application/json"
                        conn.request(method, path, "{}" if method == "POST" else None, headers)
                        response = conn.getresponse()
                        body = response.read().decode()
                        self.assertEqual(response.status, expected, (method, path))
                        if path == "/" and auth:
                            self.assertNotIn("__TOKEN__", body)
                            self.assertIn(token, body)
                        else:
                            self.assertNotIn(token, body)
                    finally:
                        conn.close()
                    self.assertTrue(owns(proc))
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
                try:
                    conn.request("GET", "/api/state", headers={"X-Welfare-Token": token, "Host": "evil.example"})
                    response = conn.getresponse()
                    self.assertEqual(response.status, 403)
                    response.read()
                finally:
                    conn.close()
            finally:
                if proc.poll() is None:
                    proc.terminate()
                try:
                    output = proc.communicate(timeout=4)[0]
                except subprocess.TimeoutExpired:
                    proc.kill()
                    output = proc.communicate(timeout=4)[0]
            self.assertNotIn((runtime / "ui.token").read_text().strip(), output)
            self.assertNotIn("Unexpected outbound", output)
            self.assertFalse(Path("/proc", str(proc.pid)).exists())
            # A real second __main__ must refuse the occupied port; never kill/reuse it.
            with socket.socket() as listener:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("127.0.0.1", port))
                listener.listen(2)
                conflict = start()
                try:
                    output = conflict.communicate(timeout=8)[0]
                except subprocess.TimeoutExpired:
                    conflict.kill()
                    conflict.communicate(timeout=4)
                    self.fail("conflicting main did not exit")
                self.assertNotEqual(conflict.returncode, 0)
                self.assertIn("端口已被占用", output)
                self.assertIn("纯隧道", output)
                self.assertGreaterEqual(listener.fileno(), 0)
                listener.settimeout(0.05)
                with self.assertRaises(socket.timeout):
                    listener.accept()


if __name__ == "__main__":
    unittest.main(verbosity=2)
