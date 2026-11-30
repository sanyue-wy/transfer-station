"""Offline management transport tests. Synthetic routes are NOT Magpie schemas."""
import contextlib
import http.server
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
MODULE = Path(os.environ.get("WELFARE_TEST_SERVER", ROOT / "welfare/ui/server.py")).resolve().with_name("magpie_admin.py")
spec = importlib.util.spec_from_file_location("welfare_admin_transport_test", MODULE)
admin = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = admin
spec.loader.exec_module(admin)

# Deliberately synthetic transport operations; do not enter the source fixture.
SYNTHETIC_OPERATIONS = {
    "read": admin.Operation("GET", "synthetic/read"),
    "write": admin.Operation("POST", "synthetic/write", write=True),
}
IDENTITY = "synthetic-admin-identity-not-a-real-key"
PAYLOAD_SECRET = "synthetic-business-key-never-an-admin-identity"


class FakeManagementHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def dispatch(self):
        size = int(self.headers.get("Content-Length", "0"))
        request = {
            "method": self.command,
            "path": self.path,
            "headers": {key.lower(): value for key, value in self.headers.items()},
            "body": self.rfile.read(size),
        }
        self.server.calls.append(request)
        self.server.reply(self, request)

    def respond(self, status=200, payload=None, *, raw=None, content_type="application/json", headers=None):
        if raw is None:
            raw = json.dumps({"ok": True} if payload is None else payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="welfare-admin-synthetic-")
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.identity = self.home / "dedicated-admin.identity"
        self.identity.write_text(IDENTITY + "\n")
        self.identity.chmod(0o600)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeManagementHandler)
        self.server.daemon_threads = True
        self.server.calls = []
        self.server.reply = lambda handler, request: handler.respond()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.address = self.server.server_address
        self.allowed_targets = {self.address}
        self.base = "http://127.0.0.1:%d%s" % (self.address[1], admin.ADMIN_PREFIX)
        self.config = admin.AdminConfig(self.base, str(self.identity))
        self.client = admin.AdminClient(self.config, SYNTHETIC_OPERATIONS)

        # Only this test-owned loopback endpoint. Never real 3425/3431, DNS or CLI.
        original_connect = socket.socket.connect
        original_getaddrinfo = socket.getaddrinfo

        def guarded_connect(sock, address):
            if not isinstance(address, tuple) or address[:2] not in self.allowed_targets:
                raise AssertionError("Unexpected management network target")
            return original_connect(sock, address)

        def guarded_getaddrinfo(host, port, *args, **kwargs):
            if (host, port) not in self.allowed_targets:
                raise AssertionError("Unexpected management DNS/target resolution")
            return original_getaddrinfo(host, port, *args, **kwargs)

        self.patches = [
            mock.patch.object(socket.socket, "connect", guarded_connect),
            mock.patch.object(socket.socket, "connect_ex", side_effect=AssertionError("connect_ex forbidden")),
            mock.patch.object(socket, "getaddrinfo", guarded_getaddrinfo),
            mock.patch.object(subprocess, "run", side_effect=AssertionError("CLI fallback forbidden")),
            mock.patch.object(subprocess, "Popen", side_effect=AssertionError("CLI fallback forbidden")),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

    def close_server(self):
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())

    def assert_safe_failure(self, callback, *, uncertain=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            with self.assertRaises(admin.AdminError) as caught:
                callback()
        error = caught.exception
        self.assertEqual(error.status, 503)
        for value in (IDENTITY, PAYLOAD_SECRET, "raw-upstream-sensitive-message"):
            self.assertNotIn(value, str(error))
            self.assertNotIn(value, repr(error))
            self.assertNotIn(value, output.getvalue())
        self.assertEqual(output.getvalue(), "")
        if uncertain is not None:
            self.assertIs(error.uncertain, uncertain)
        return error

    def test_target_exact_loopback_prefix_and_explicit_port(self):
        for value in ("http://127.0.0.1:49100/v1/magpie/admin/", "http://[::1]:49100/v1/magpie/admin/",
                      "https://127.0.0.2:49100/v1/magpie/admin/"):
            with self.subTest(valid=value):
                self.assertEqual(admin.AdminConfig(value, str(self.identity)).base_url, value)
        invalid = ("", "http://localhost:49100/v1/magpie/admin/", "http://example.com:49100/v1/magpie/admin/",
                   "http://192.168.1.1:49100/v1/magpie/admin/", "http://0.0.0.0:49100/v1/magpie/admin/",
                   "http://[::]:49100/v1/magpie/admin/", "http://[::ffff:127.0.0.1]:49100/v1/magpie/admin/",
                   "http://127.0.0.1/v1/magpie/admin/", "http://127.0.0.1:0/v1/magpie/admin/",
                   "http://127.0.0.1:65536/v1/magpie/admin/", "ftp://127.0.0.1:49100/v1/magpie/admin/",
                   "http://user@127.0.0.1:49100/v1/magpie/admin/", "http://@127.0.0.1:49100/v1/magpie/admin/",
                   "http://127.0.0.1:49100/v1/magpie/admin", "http://127.0.0.1:49100/v1/magpie/admin/x",
                   "http://127.0.0.1:49100/v1/magpie/admin/?", "http://127.0.0.1:49100/v1/magpie/admin/#",
                   "http://127.0.0.1:49100/v1/magpie/admin/?target=outside", "http://127.0.0.1:49100/v1/magpie/admin/#x",
                   "http://[::1%lo]:49100/v1/magpie/admin/", "http://127.0.0.1:49100/v1/magpie/admin/\r\nX-Evil:x",
                   " http://127.0.0.1:49100/v1/magpie/admin/", "http:\\127.0.0.1:49100/v1/magpie/admin/")
        for value in invalid:
            with self.subTest(invalid=value):
                self.assert_safe_failure(lambda: admin.AdminConfig(value, str(self.identity)), uncertain=False)
        self.assertEqual(self.server.calls, [])

    def test_environment_requires_explicit_backend_complete_trusted_schema_and_no_discovery(self):
        trust = "f" * 64  # Synthetic gate value, not official schema provenance.
        valid = {"WELFARE_MAGPIE_BACKEND": "admin-v0.1.4685", "WELFARE_ADMIN_TRUSTED_SCHEMA": trust,
                 "WELFARE_ADMIN_BASE_URL": self.base, "WELFARE_ADMIN_CREDENTIAL_FILE": str(self.identity)}
        with mock.patch.object(admin, "SCHEMA_EVIDENCE_SHA256", trust):
            self.assertEqual(admin.AdminConfig.from_environment(valid), self.config)
            for key in valid:
                env = dict(valid)
                del env[key]
                with self.subTest(missing=key):
                    self.assert_safe_failure(lambda: admin.AdminConfig.from_environment(env), uncertain=False)
            for key, value in (("WELFARE_MAGPIE_BACKEND", "auto"), ("WELFARE_ADMIN_TRUSTED_SCHEMA", "unverified")):
                env = dict(valid, **{key: value})
                self.assert_safe_failure(lambda: admin.AdminConfig.from_environment(env), uncertain=False)
        with mock.patch.object(admin, "SCHEMA_EVIDENCE_SHA256", ""):
            self.assert_safe_failure(lambda: admin.AdminConfig.from_environment(valid), uncertain=False)
        self.assert_safe_failure(lambda: admin.AdminConfig.from_environment({}), uncertain=False)
        self.assertEqual(self.server.calls, [])

    def test_private_identity_modes_optional_lf_and_no_mutation(self):
        for mode in (0o400, 0o600):
            for raw in (IDENTITY.encode(), (IDENTITY + "\n").encode()):
                self.identity.chmod(0o600)
                self.identity.write_bytes(raw)
                self.identity.chmod(mode)
                before = self.identity.stat()
                self.assertEqual(admin.read_private_credential(str(self.identity)), IDENTITY)
                after = self.identity.stat()
                self.assertEqual((after.st_mode, after.st_mtime_ns, after.st_size),
                                 (before.st_mode, before.st_mtime_ns, before.st_size))
                self.assertEqual(self.identity.read_bytes(), raw)

    def test_private_identity_rejects_permissions_owner_links_special_and_business_files(self):
        for mode in (0o644, 0o640, 0o604, 0o700, 0o200, 0o000):
            self.identity.chmod(mode)
            with self.subTest(mode=oct(mode)):
                self.assert_safe_failure(lambda: admin.read_private_credential(str(self.identity)), uncertain=False)
        self.identity.chmod(0o600)
        with mock.patch.object(admin.os, "getuid", return_value=os.getuid() + 1):
            self.assert_safe_failure(lambda: admin.read_private_credential(str(self.identity)), uncertain=False)
        symlink = self.home / "linked-identity"
        symlink.symlink_to(self.identity)
        self.assert_safe_failure(lambda: admin.read_private_credential(str(symlink)), uncertain=False)
        directory = self.home / "real-dir"
        directory.mkdir()
        nested = directory / "identity"
        nested.write_text(IDENTITY)
        nested.chmod(0o600)
        linked_directory = self.home / "linked-dir"
        linked_directory.symlink_to(directory, target_is_directory=True)
        self.assert_safe_failure(lambda: admin.read_private_credential(str(linked_directory / "identity")), uncertain=False)
        hardlink = self.home / "hardlinked-identity"
        os.link(self.identity, hardlink)
        self.assert_safe_failure(lambda: admin.read_private_credential(str(self.identity)), uncertain=False)
        fifo = self.home / "fifo"
        os.mkfifo(fifo, 0o600)
        self.assert_safe_failure(lambda: admin.read_private_credential(str(fifo)), uncertain=False)
        self.assert_safe_failure(lambda: admin.read_private_credential(str(directory)), uncertain=False)
        self.assert_safe_failure(lambda: admin.read_private_credential("relative.identity"), uncertain=False)
        self.assert_safe_failure(lambda: admin.read_private_credential(str(directory / ".." / "identity")), uncertain=False)
        for name in ("ui.token", "managed_keys.json", "providers.env", "console_meta.json", "credentials.env"):
            with self.subTest(business_identity=name):
                self.assert_safe_failure(lambda: admin.AdminConfig(self.base, str(self.home / name)), uncertain=False)
                self.assert_safe_failure(lambda: admin.read_private_credential(str(self.home / name)), uncertain=False)
        self.assertEqual(self.server.calls, [])

    def test_private_identity_refuses_crlf_controls_whitespace_nonascii_and_oversize(self):
        for raw in (b"", b"\n", b"synthetic\r\n", b"synthetic\nX-Injected:bad", b"synthetic\n\n", b"with space",
                    b"with\ttab", b"nul\x00byte", b"del\x7fbyte", b"nonascii\xff", b"s" * (admin.MAX_CREDENTIAL_BYTES + 1)):
            self.identity.write_bytes(raw)
            with self.subTest(length=len(raw)):
                self.assert_safe_failure(lambda: self.client.request("write", {}), uncertain=False)
        self.assertEqual(self.server.calls, [])

    def test_private_identity_forbidden_path_and_mutation_during_read(self):
        self.assert_safe_failure(lambda: admin.read_private_credential(str(self.identity), [str(self.identity)]), uncertain=False)
        original = os.fstat
        count = [0]

        def changing(fd):
            result = original(fd)
            count[0] += 1
            if count[0] == 2:
                fields = list(result)
                fields[3] = 2  # st_nlink changed after read.
                return os.stat_result(fields)
            return result

        # Use a simple owner/mode/link change; never touch another user's files.
        with mock.patch.object(admin.os, "fstat", side_effect=changing):
            self.assert_safe_failure(lambda: admin.read_private_credential(str(self.identity)), uncertain=False)

    def test_wire_auth_headers_method_path_body_and_proxy_environment_ignored(self):
        body = {"synthetic": "合成", "key": PAYLOAD_SECRET}
        with mock.patch.dict(os.environ, {"http_proxy": "http://outside.invalid:1", "HTTP_PROXY": "http://outside.invalid:1",
                                          "HTTPS_PROXY": "http://outside.invalid:1", "ALL_PROXY": "http://outside.invalid:1", "NO_PROXY": ""}):
            self.assertEqual(self.client.request("write", body), {"ok": True})
            self.assertEqual(self.client.request("read"), {"ok": True})
        self.assertEqual(len(self.server.calls), 2)
        first = self.server.calls[0]
        self.assertEqual((first["method"], first["path"]), ("POST", "/v1/magpie/admin/synthetic/write"))
        self.assertEqual(json.loads(first["body"]), body)
        self.assertEqual(first["headers"]["authorization"], "Bearer " + IDENTITY)
        self.assertEqual(first["headers"]["host"], "127.0.0.1:%d" % self.address[1])
        self.assertEqual(first["headers"]["content-type"], "application/json")
        for key in ("origin", "sec-fetch-site", "sec-fetch-mode", "cookie", "x-welfare-token", "x-api-key", "x-goog-api-key"):
            self.assertNotIn(key, first["headers"])
        self.assertEqual(self.server.calls[1]["body"], b"")
        self.assertEqual(self.server.calls[1]["method"], "GET")

    def test_internal_operation_whitelist_no_dynamic_paths_or_get_body(self):
        for method, path in (("CONNECT", "synthetic/read"), ("GET", "../read"), ("GET", "/read"),
                             ("GET", "synthetic/read?url=outside"), ("GET", "synthetic/read#x"),
                             ("GET", "synthetic//read"), ("GET", "synthetic/read/"), ("GET", "synthetic/%2fread"),
                             ("GET", "synthetic/read\r\nX:bad")):
            self.assert_safe_failure(lambda: admin.Operation(method, path), uncertain=False)
        for operation in ("not-allowlisted", "../write", None, []):
            self.assert_safe_failure(lambda: self.client.request(operation), uncertain=False)
        self.assert_safe_failure(lambda: self.client.request("read", {"synthetic": True}), uncertain=False)
        self.assertEqual(self.server.calls, [])

    def test_request_limit_nonfinite_values_and_unserializable_rejected_before_network(self):
        for body in ({"value": "x" * admin.MAX_BYTES}, {"value": float("nan")}, {"value": float("inf")}, {"value": object()}):
            self.assert_safe_failure(lambda: self.client.request("write", body), uncertain=False)
        self.assertEqual(self.server.calls, [])

    def test_no_redirect_and_no_write_retry_or_cli_fallback(self):
        self.server.reply = lambda handler, request: handler.respond(302, {"secret": PAYLOAD_SECRET},
                                                                      headers={"Location": "http://outside.invalid/"})
        self.assert_safe_failure(lambda: self.client.request("write", {"key": PAYLOAD_SECRET}), uncertain=True)
        self.assertEqual(len(self.server.calls), 1)

    def test_admin_denials_map_sanitized_503_not_ui_auth_or_notfound(self):
        for status, code in ((401, "admin_key_required"), (403, "gateway_key_not_admin"),
                             (403, "admin_browser_refused"), (403, "admin_host_refused"), (503, "admin_unavailable")):
            self.server.reply = lambda handler, request: handler.respond(status, {"error": {
                "message": "raw-upstream-sensitive-message " + IDENTITY + PAYLOAD_SECRET,
                "type": "permission_error", "code": code}})
            with self.subTest(status=status, code=code):
                error = self.assert_safe_failure(lambda: self.client.request("write", {}), uncertain=False)
                self.assertEqual(error.code, "admin_unavailable")
        self.assertEqual(len(self.server.calls), 5)

    def test_other_http_errors_conservatively_unknown_for_writes_and_not_for_reads(self):
        for status in (400, 404, 409, 429, 500, 502, 503):
            self.server.reply = lambda handler, request: handler.respond(status, {"error": {
                "message": "raw-upstream-sensitive-message", "code": "unverified_error"}})
            self.assert_safe_failure(lambda: self.client.request("write", {}), uncertain=True)
            self.assert_safe_failure(lambda: self.client.request("read"), uncertain=False)
        self.assertEqual(len(self.server.calls), 14)

    def test_invalid_json_duplicate_keys_nonfinite_scalars_encoding_and_type_fail_closed(self):
        for raw in (b"not-json", b'{"secret":"' + PAYLOAD_SECRET.encode() + b'",', b'{"ok":1,"ok":2}',
                    b'{"value":NaN}', b'{"value":Infinity}', b"null", b"true", b'"text"', b'{"bad":"\xff"}'):
            self.server.reply = lambda handler, request: handler.respond(raw=raw)
            with self.subTest(raw_length=len(raw)):
                self.assert_safe_failure(lambda: self.client.request("write", {}), uncertain=True)
        self.server.reply = lambda handler, request: handler.respond(content_type="text/html", raw=b"{}")
        self.assert_safe_failure(lambda: self.client.request("read"), uncertain=False)

    def test_response_size_limit_for_reads_and_writes(self):
        raw = b'{"value":"' + b"x" * admin.MAX_BYTES + b'"}'
        self.server.reply = lambda handler, request: handler.respond(raw=raw)
        self.assert_safe_failure(lambda: self.client.request("write", {}), uncertain=True)
        self.assert_safe_failure(lambda: self.client.request("read"), uncertain=False)
        self.assertEqual(len(self.server.calls), 2)

    def test_server_commits_then_disconnects_write_is_unknown_and_never_retried(self):
        applied = []

        def disconnect(handler, request):
            applied.append(json.loads(request["body"]))
            handler.connection.shutdown(socket.SHUT_RDWR)
            handler.connection.close()

        self.server.reply = disconnect
        self.assert_safe_failure(lambda: self.client.request("write", {"key": PAYLOAD_SECRET}), uncertain=True)
        self.assertEqual(applied, [{"key": PAYLOAD_SECRET}])
        self.assertEqual(len(self.server.calls), 1)

    def test_io_timeout_is_ten_seconds_and_preconnect_failure_is_not_sent(self):
        with mock.patch.object(admin.http.client, "HTTPConnection", wraps=admin.http.client.HTTPConnection) as factory:
            self.client.request("read")
            self.assertEqual(factory.call_args.kwargs["timeout"], 10.0)
        with mock.patch.object(admin.http.client.HTTPConnection, "connect", side_effect=TimeoutError("sensitive " + IDENTITY)):
            self.assert_safe_failure(lambda: self.client.request("write", {}), uncertain=False)
        self.assertEqual(len(self.server.calls), 1)

    def test_total_network_watchdog_cuts_slow_http10_body_not_just_per_read_timeout(self):
        def slow_body(handler, request):
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", "1000")
            handler.end_headers()
            for _ in range(30):
                try:
                    handler.wfile.write(b" ")
                    handler.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    break
                if self.stop.wait(0.03):
                    break

        self.server.reply = slow_body
        started = time.monotonic()
        with mock.patch.object(admin, "OPERATION_BUDGET", 0.15):
            self.assert_safe_failure(lambda: self.client.request("write", {}), uncertain=True)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(len(self.server.calls), 1)

    def test_total_network_watchdog_cuts_slow_headers(self):
        def slow_headers(handler, request):
            try:
                handler.connection.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nX-Synthetic: ")
                for _ in range(30):
                    handler.connection.sendall(b"x")
                    if self.stop.wait(0.03):
                        break
            except OSError:
                pass

        self.server.reply = slow_headers
        started = time.monotonic()
        with mock.patch.object(admin, "OPERATION_BUDGET", 0.15):
            self.assert_safe_failure(lambda: self.client.request("read"), uncertain=False)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(len(self.server.calls), 1)

    def test_request_errors_emit_no_payload_or_identity_to_stdout_stderr(self):
        self.server.reply = lambda handler, request: handler.respond(raw=b'{"sensitive":"' + IDENTITY.encode() + b'",')
        self.assert_safe_failure(lambda: self.client.request("write", {"key": PAYLOAD_SECRET}), uncertain=True)
        self.assertEqual(len(self.server.calls), 1)


    def test_ancestor_symlink_swap_after_inspection_cannot_redirect_identity_open(self):
        directory = self.home / "private-parent"
        directory.mkdir()
        identity = directory / "admin.identity"
        identity.write_text(IDENTITY)
        identity.chmod(0o600)
        other = self.home / "synthetic-other"
        other.mkdir()
        (other / "admin.identity").write_text("synthetic-must-not-be-read")
        (other / "admin.identity").chmod(0o600)
        original = os.open
        swapped = []

        def swap(path, flags, *args, **kwargs):
            if path == "/" and not swapped:
                directory.rename(self.home / "preserved-parent")
                directory.symlink_to(other, target_is_directory=True)
                swapped.append(True)
            return original(path, flags, *args, **kwargs)

        with mock.patch.object(admin.os, "open", side_effect=swap):
            self.assert_safe_failure(lambda: admin.read_private_credential(str(identity)), uncertain=False)
        self.assertEqual(swapped, [True])
        self.assertEqual(self.server.calls, [])

    def test_http_debug_cannot_log_identity_or_business_payload_and_tls_setup_errors_are_safe(self):
        output = io.StringIO()
        with mock.patch.object(admin.http.client.HTTPConnection, "debuglevel", 1):
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                self.client.request("write", {"key": PAYLOAD_SECRET})
        self.assertEqual(output.getvalue(), "")
        secure = admin.AdminClient(admin.AdminConfig(self.base.replace("http:", "https:"), str(self.identity)),
                                   SYNTHETIC_OPERATIONS)
        with mock.patch.object(admin.ssl, "create_default_context", side_effect=OSError("sensitive " + IDENTITY)):
            self.assert_safe_failure(lambda: secure.request("write", {"key": PAYLOAD_SECRET}), uncertain=False)
        self.assertEqual(len(self.server.calls), 1)


class JournalTests(unittest.TestCase):
    # Reuse only the isolated transport fixture, NOT its tests or any real runtime.
    setUp = TransportTests.setUp
    close_server = TransportTests.close_server
    assert_safe_failure = TransportTests.assert_safe_failure

    def journal(self, writer=None):
        path = self.home / "synthetic-console-meta.json"
        if not path.exists():
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
                json.dump({"legacy_unknown": {"preserve": [1, True]}}, stream)

        def read():
            return json.loads(path.read_text())

        def write(meta):
            fd, temporary = tempfile.mkstemp(dir=self.home, prefix="synthetic-meta-")
            with os.fdopen(fd, "w") as stream:
                json.dump(meta, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)

        return admin.WriteJournal(read, write if writer is None else writer), path

    def test_intent_is_private_payload_free_and_blocks_after_process_restart(self):
        journal, path = self.journal()
        ticket = journal.begin("provider:synthetic-site", "provider-save")
        contents = json.loads(path.read_text())
        self.assertEqual(contents["legacy_unknown"], {"preserve": [1, True]})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        record = contents[journal.namespace]["intents"][ticket.entity]
        self.assertEqual(set(record), {"state", "operation", "nonce"})
        self.assertEqual(record["state"], "intent")
        self.assertNotIn(IDENTITY, path.read_text())
        self.assertNotIn(PAYLOAD_SECRET, path.read_text())
        restarted, _ = self.journal()
        self.assert_safe_failure(lambda: restarted.begin(ticket.entity, "provider-save"), uncertain=True)
        self.assert_safe_failure(lambda: restarted.begin(ticket.entity, "provider-delete"), uncertain=True)
        self.assertEqual(self.server.calls, [])

    def test_intent_persistence_failure_precedes_any_management_request(self):
        journal, path = self.journal(writer=mock.Mock(side_effect=OSError("raw-upstream-sensitive-message")))

        def operation():
            journal.begin("key-create:all", "key-add")
            self.client.request("write", {"key": PAYLOAD_SECRET})

        self.assert_safe_failure(operation, uncertain=False)
        self.assertEqual(self.server.calls, [])
        self.assertNotIn(journal.namespace, json.loads(path.read_text()))

    def test_commit_then_disconnect_or_badjson_remains_blocked_across_restart(self):
        for mode in ("disconnect", "bad-json"):
            journal, path = self.journal()
            entity = "provider:synthetic-" + mode
            applied = []

            def reply(handler, request):
                applied.append(True)
                if mode == "disconnect":
                    handler.connection.shutdown(socket.SHUT_RDWR)
                    handler.connection.close()
                else:
                    handler.respond(raw=b'{"secret":"' + PAYLOAD_SECRET.encode() + b'",')

            self.server.reply = reply
            ticket = journal.begin(entity, "provider-save")
            error = self.assert_safe_failure(lambda: self.client.request("write", {"key": PAYLOAD_SECRET}), uncertain=True)
            if error.uncertain:
                journal.unknown(ticket)
            self.assertEqual(applied, [True])
            restarted, _ = self.journal()
            count = len(self.server.calls)
            self.assert_safe_failure(lambda: restarted.begin(entity, "provider-save"), uncertain=True)
            self.assertEqual(len(self.server.calls), count)
            self.assertEqual(json.loads(path.read_text())[journal.namespace]["intents"][entity]["state"], "unknown")
            self.assertNotIn(PAYLOAD_SECRET, path.read_text())

    def test_unknown_persistence_failure_keeps_initial_intent_blocking(self):
        journal, path = self.journal()
        ticket = journal.begin("key:synthetic-id", "key-rotate")
        broken, _ = self.journal(writer=mock.Mock(side_effect=OSError("synthetic-write-denied")))
        self.assert_safe_failure(lambda: broken.unknown(ticket), uncertain=True)
        self.assertEqual(json.loads(path.read_text())[journal.namespace]["intents"][ticket.entity]["state"], "intent")
        restarted, _ = self.journal()
        self.assert_safe_failure(lambda: restarted.begin(ticket.entity, "key-rotate"), uncertain=True)

    def test_only_exact_ticket_can_confirm_and_unrelated_meta_survives(self):
        journal, path = self.journal()
        first = journal.begin("group:synthetic-pool", "group-save")
        other = journal.begin("key:synthetic-id", "key-remove")
        forged = admin.WriteTicket(first.entity, first.operation, "0" * 32)
        self.assert_safe_failure(lambda: journal.confirm(forged), uncertain=True)
        journal.confirm(first)  # Synthetic test acknowledgement only, not native group proof.
        state = json.loads(path.read_text())
        self.assertEqual(state["legacy_unknown"], {"preserve": [1, True]})
        self.assertNotIn(first.entity, state[journal.namespace]["intents"])
        self.assertIn(other.entity, state[journal.namespace]["intents"])
        self.assertIsInstance(journal.begin(first.entity, "group-save"), admin.WriteTicket)

    def test_confirm_persistence_failure_still_blocks_and_malformed_namespace_fails_closed(self):
        journal, path = self.journal()
        ticket = journal.begin("key-create:all", "key-add")
        broken, _ = self.journal(writer=mock.Mock(side_effect=OSError("synthetic-write-denied")))
        self.assert_safe_failure(lambda: broken.confirm(ticket), uncertain=True)
        self.assert_safe_failure(lambda: journal.begin(ticket.entity, "key-add"), uncertain=True)
        for invalid in ([], {"version": "unverified", "intents": {}}, {"version": admin.VERSION, "intents": []},
                        {"version": admin.VERSION, "intents": {"provider:synthetic": {"payload": PAYLOAD_SECRET}}}):
            path.write_text(json.dumps({journal.namespace: invalid, "legacy_unknown": True}))
            self.assert_safe_failure(lambda: journal.begin("provider:synthetic", "provider-save"), uncertain=False)
        self.assertEqual(self.server.calls, [])

    def test_journal_never_accepts_payload_as_entity_or_operation(self):
        journal, _ = self.journal()
        for entity, operation in (("provider:bad\nentity", "provider-save"), ("provider:../escape", "provider-save"),
                                  ("arbitrary:synthetic", "provider-save"), ("provider:synthetic", "save key=" + PAYLOAD_SECRET),
                                  ([], "provider-save"), ("provider:synthetic", {})):
            self.assert_safe_failure(lambda: journal.begin(entity, operation), uncertain=False)
        self.assertEqual(self.server.calls, [])


class AdapterIntegrationTests(unittest.TestCase):
    """Real local HTTP both directions, strictly synthetic identities/upstreams."""
    setUp_transport = TransportTests.setUp
    close_server = TransportTests.close_server

    def setUp(self):
        self.setUp_transport()
        self.runtime = self.home / "runtime"
        self.runtime.mkdir(mode=0o700)
        env = {"HOME": str(self.home), "USERPROFILE": str(self.home), "WELFARE_DIR": str(self.runtime),
               "WELFARE_MAGPIE_STUB": "0", "WELFARE_MAGPIE_BACKEND": "admin-v0.1.4685",
               "WELFARE_ADMIN_BASE_URL": self.base, "WELFARE_ADMIN_CREDENTIAL_FILE": str(self.identity),
               "WELFARE_ADMIN_TRUSTED_SCHEMA": admin.SCHEMA_EVIDENCE_SHA256}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.reload_server()
        self.s.TOKEN = "synthetic-ui-token-not-admin"
        self.meta = self.runtime / "console_meta.json"
        self.meta.write_text(json.dumps({"legacy_unknown": {"keep": True}, "groups": {}, "channels": {}, "custom_sites": {}}))
        self.meta.chmod(0o600)
        self.managed = self.runtime / "managed_keys.json"
        self.managed.write_text(json.dumps({"ids": ["owned-native-id"]}))
        self.managed.chmod(0o600)
        (self.runtime / "providers.env").write_text('SYNTHETIC_API_KEY="offline-only-not-real"\n')
        (self.runtime / "providers.env").chmod(0o600)
        self.native_keys = {"owned-native-id": self.row("owned-native-id", "Owned"),
                            self.s.CHINA_KEY_ID: self.row(self.s.CHINA_KEY_ID, "Protected")}
        self.native_groups = {}
        self.counter = 0
        self.fault = None
        self.server.reply = self.native_reply
        self.ui = self.s.ThreadingHTTPServer(("127.0.0.1", 0), self.s.Handler)
        self.ui.daemon_threads = True
        self.ui_thread = threading.Thread(target=self.ui.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.ui_thread.start()
        self.allowed_targets.add(self.ui.server_address)
        self.addCleanup(self.close_ui)

    def reload_server(self):
        spec = importlib.util.spec_from_file_location("synthetic_admin_welfare_server", MODULE.with_name("server.py"))
        self.s = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.s)

    def close_ui(self):
        self.ui.shutdown()
        self.ui.server_close()
        self.ui_thread.join(2)
        self.assertFalse(self.ui_thread.is_alive())

    @staticmethod
    def row(kid, name):
        return {"id": kid, "name": name, "masked": "synthetic***suffix", "readOnly": False,
                "models": [], "accounts": [], "limits": [], "admin": False, "memory": False}

    def request(self, method, path, body=None, headers=None):
        connection = admin.http.client.HTTPConnection(*self.ui.server_address, timeout=4)
        request_headers = {"X-Welfare-Token": self.s.TOKEN}
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        request_headers.update(headers or {})
        try:
            connection.request(method, path, body=None if body is None else json.dumps(body), headers=request_headers)
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw)
        finally:
            connection.close()

    def raw_post(self, path, body=b"", headers=None, *, expect_closed=False):
        request_headers = {"Host": "127.0.0.1:%d" % self.ui.server_address[1],
                           "X-Welfare-Token": self.s.TOKEN, "Content-Type": "application/json",
                           "Content-Length": str(len(body)), "Connection": "keep-alive"}
        request_headers.update(headers or {})
        request = ("POST %s HTTP/1.1\r\n" % path
                   + "".join("%s: %s\r\n" % item for item in request_headers.items()) + "\r\n").encode("ascii") + body
        with socket.create_connection(self.ui.server_address, timeout=1) as sock:
            response = admin.http.client.HTTPResponse(sock)
            try:
                sock.sendall(request)
                response.begin()
                result = response.status, json.loads(response.read())
                if expect_closed:
                    try:
                        remaining = sock.recv(1)
                    except ConnectionResetError:
                        remaining = b""
                    self.assertEqual(remaining, b"", "rejected unread body must close the connection")
                return result
            finally:
                response.close()

    def writes(self, suffix=None):
        return [call for call in self.server.calls if call["method"] == "POST"
                and (suffix is None or call["path"].endswith("/" + suffix))]

    def native_reply(self, handler, request):
        self.assertEqual(request["headers"].get("authorization"), "Bearer " + IDENTITY)
        for header in ("origin", "sec-fetch-site", "sec-fetch-mode", "cookie", "x-welfare-token", "x-api-key", "x-goog-api-key"):
            self.assertNotIn(header, request["headers"])
        suffix = request["path"].removeprefix(admin.ADMIN_PREFIX)
        # removeprefix is Python 3.9; this fake is never imported by production.
        fault = self.fault if self.fault and self.fault["path"] == suffix else None
        if fault and fault.get("kind") == "denied":
            handler.respond(fault["status"], {"error": {"code": fault["code"], "message": IDENTITY + PAYLOAD_SECRET,
                                                        "type": "permission_error"}})
            return
        if request["method"] == "GET":
            if suffix == "gateway-keys":
                handler.respond(payload=self.keys_wrapper())
            elif suffix == "routing-groups":
                handler.respond(payload={"groups": list(self.native_groups.values()), "models": [], "pools": []})
            else:
                handler.respond(404, {"error": "synthetic unknown route"})
            return
        payload = json.loads(request["body"])
        secret = None
        if suffix == "add-key":
            self.assertEqual(set(payload), {"name", "readOnly"})
            self.counter += 1
            secret = "sk-synthetic-created-not-real-%d" % self.counter
            kid = admin.created_key_id(secret)
            self.native_keys[kid] = self.row(kid, payload["name"])
            self.native_keys[kid]["readOnly"] = payload["readOnly"]
        elif suffix in ("rotate-key", "remove-key", "models-key", "accounts-key", "limit-key"):
            kid = payload["key"]
            self.assertIn(kid, self.native_keys)
            if suffix == "rotate-key":
                self.assertEqual(set(payload), {"key"})
                self.counter += 1
                secret = "sk-synthetic-rotated-not-real-%d" % self.counter
                self.native_keys[kid]["masked"] = "synthetic***rotated"
            elif suffix == "remove-key":
                self.assertEqual(set(payload), {"key"})
                del self.native_keys[kid]
            elif suffix in ("models-key", "accounts-key"):
                field = suffix.split("-")[0]
                self.assertEqual(set(payload), {"key", field})
                self.native_keys[kid][field] = payload[field]
            else:
                if payload["limit"] is None:
                    if "index" in payload:
                        self.native_keys[kid]["limits"].pop(payload["index"])
                    else:
                        self.native_keys[kid]["limits"] = []
                elif "index" in payload:
                    self.native_keys[kid]["limits"][payload["index"]] = payload["limit"]
                else:
                    self.native_keys[kid]["limits"] = [payload["limit"]]
        elif suffix in ("routing-groups/create", "routing-groups/update"):
            gid = payload["id"]
            if suffix.endswith("create"):
                self.assertNotIn(gid, self.native_groups)
                self.native_groups[gid] = {"id": gid, "name": gid, "note": "", "members": [], "routing": "order"}
            self.native_groups[gid].update(payload)
            if "members" in payload:
                self.native_groups[gid].pop("matched", None)
                self.native_groups[gid].pop("placed", None)
        else:
            raise AssertionError("Unexpected synthetic management operation")
        if fault and fault.get("kind") == "disconnect":
            handler.connection.shutdown(socket.SHUT_RDWR)
            handler.connection.close()
            return
        if fault and fault.get("kind") == "bad-json":
            handler.respond(raw=b'{"secret":"' + PAYLOAD_SECRET.encode() + b'",')
            return
        if suffix.startswith("routing-groups/"):
            handler.respond(payload={"groups": list(self.native_groups.values()), "models": [], "pools": []})
        else:
            result = self.keys_wrapper()
            if secret is not None:
                result["secret"] = secret
            if fault and fault.get("kind") == "wrong-id":
                result["keys"] = [row for row in result["keys"] if row["id"] != admin.created_key_id(secret)]
            handler.respond(payload=result)

    def keys_wrapper(self):
        return {"keys": list(self.native_keys.values()), "accountNames": [], "accountGroups": [],
                "ignoredSensitiveField": PAYLOAD_SECRET}

    def test_source_fixture_digest_operations_and_create_id_correction(self):
        import hashlib
        fixture = ROOT / "tests/fixtures/magpie-admin-v0.1.4685-schema.json"
        evidence = json.loads(fixture.read_text())
        self.assertEqual(hashlib.sha256(fixture.read_bytes()).hexdigest(), admin.SCHEMA_EVIDENCE_SHA256)
        self.assertEqual(evidence["tag"], admin.VERSION)
        self.assertFalse(evidence["runtimeVersionVerified"])
        self.assertFalse(evidence["immutableCommitVerified"])
        self.assertEqual(set(evidence["operations"]), set(admin.OPERATIONS))
        for name, operation in admin.OPERATIONS.items():
            self.assertEqual((operation.method, operation.path), (evidence["operations"][name]["method"], evidence["operations"][name]["path"]))
        for secret in ("synthetic", "合成-UTF8-secret"):
            self.assertEqual(admin.created_key_id(secret), hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16])
        self.assertIn("main correction", evidence["keySemantics"]["createIdSource"])

    def test_external_add_rotate_list_one_time_secret_exact_native_bodies_and_id_only_ownership(self):
        status, created = self.request("POST", "/api/gateway-keys", {"name": "Local synthetic", "readOnly": True},
                                       {"Authorization": "Bearer " + self.s.TOKEN, "Origin": "https://browser.invalid",
                                        "Sec-Fetch-Site": "same-origin", "Cookie": "synthetic-ui-cookie"})
        self.assertEqual(status, 200, created)
        kid = admin.created_key_id(created["secret"])
        self.assertEqual(created["key"]["id"], kid)
        self.assertTrue(created["key"]["managed"])
        self.assertTrue(created["key"]["readOnly"])
        self.assertEqual(created["key"]["prefix"], "<masked>")
        self.assertNotEqual(created["key"]["prefix"], self.native_keys[kid]["masked"])
        status, rotated = self.request("POST", "/api/gateway-keys/%s/rotate" % kid, {})
        self.assertEqual(status, 200, rotated)
        self.assertEqual(rotated["key"]["id"], kid)
        self.assertNotEqual(admin.created_key_id(rotated["secret"]), kid)
        self.assertNotEqual(created["secret"], rotated["secret"])
        status, listing = self.request("GET", "/api/gateway-keys")
        self.assertEqual(status, 200)
        for key in listing["keys"]:
            self.assertEqual(set(key), {"id", "name", "prefix", "managed", "readOnly", "models", "accounts", "limit"})
        for secret in (IDENTITY, PAYLOAD_SECRET, created["secret"], rotated["secret"]):
            self.assertNotIn(secret, json.dumps(listing))
            self.assertNotIn(secret, self.meta.read_text())
            self.assertNotIn(secret, self.managed.read_text())
        self.assertEqual(set(json.loads(self.managed.read_text())), {"ids"})
        self.assertEqual(self.managed.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(self.writes("add-key")), 1)
        self.assertEqual(json.loads(self.writes("rotate-key")[0]["body"]), {"key": kid})

    def test_all_unmanaged_writes_403_before_configuration_payload_or_any_admin_request(self):
        with mock.patch.dict(os.environ, {"WELFARE_ADMIN_BASE_URL": "invalid"}):
            for suffix in ("rotate", "models", "accounts", "limit"):
                self.assertEqual(self.request("POST", "/api/gateway-keys/protected/%s" % suffix, {"admin": True})[0], 403)
            self.assertEqual(self.request("DELETE", "/api/gateway-keys/protected")[0], 403)
        self.assertEqual(self.server.calls, [])

    def test_unmanaged_posts_reject_malformed_and_incomplete_bodies_before_parsing(self):
        cases = [("content-type", b"{}", {"Content-Type": "text/plain"}),
                 ("invalid-json", b"{", {}), ("non-object", b"[]", {}),
                 ("oversized", b"", {"Content-Length": str((1 << 20) + 1)}),
                 ("incomplete", b"{", {"Content-Length": "1024"})]
        with mock.patch.dict(os.environ, {"WELFARE_ADMIN_BASE_URL": "invalid"}):
            for action in ("rotate", "models", "accounts", "limit"):
                for case, body, headers in cases:
                    with self.subTest(action=action, case=case):
                        status, data = self.raw_post("/api/gateway-keys/protected/" + action, body, headers,
                                                     expect_closed=True)
                        self.assertEqual(status, 403, data)
                        self.assertEqual(self.server.calls, [])

    def test_unmanaged_post_closes_unread_request_body(self):
        body = ("GET /api/gateway-keys HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Welfare-Token: %s\r\n\r\n"
                % (self.ui.server_address[1], self.s.TOKEN)).encode("ascii")
        for action in ("rotate", "models", "accounts", "limit"):
            with self.subTest(action=action):
                status, data = self.raw_post("/api/gateway-keys/protected/" + action, body,
                                             {"Content-Type": "text/plain"}, expect_closed=True)
                self.assertEqual(status, 403, data)
                self.assertEqual(self.server.calls, [], "unread body must not execute as a second request")

    def test_key_post_preflight_preserves_auth_and_managed_body_validation(self):
        for action in ("rotate", "models", "accounts", "limit"):
            protected = "/api/gateway-keys/protected/" + action
            for headers, expected in (({"Host": "untrusted.invalid"}, 403),
                                      ({"X-Welfare-Token": "wrong-synthetic-token"}, 401)):
                with self.subTest(action=action, guard=headers):
                    status, data = self.raw_post(protected, headers=dict({"Content-Type": "text/plain"}, **headers))
                    self.assertEqual(status, expected, data)
                    self.assertIn("Host" if expected == 403 else "token", data["error"])
            for body, headers, expected in ((b"", {"Content-Type": "text/plain"}, 415),
                                            (b"{", {}, 400), (b"[]", {}, 400),
                                            (b"", {"Content-Length": str((1 << 20) + 1)}, 400)):
                with self.subTest(action=action, body=body, headers=headers):
                    status, data = self.raw_post("/api/gateway-keys/owned-native-id/" + action, body, headers)
                    self.assertEqual(status, expected, data)
        self.assertEqual(self.server.calls, [])

    def test_key_post_rechecks_ownership_under_lock_after_body(self):
        original = self.s.Handler._body

        def remove_ownership(handler):
            body = original(handler)
            with self.s.LOCK:
                self.s._write_managed_unlocked(set())
            return body

        with mock.patch.object(self.s.Handler, "_body", new=remove_ownership), mock.patch.dict(
                os.environ, {"WELFARE_ADMIN_BASE_URL": "invalid"}):
            for action in ("rotate", "models", "accounts", "limit"):
                with self.subTest(action=action):
                    with self.s.LOCK:
                        self.s._write_managed_unlocked({"owned-native-id"})
                    status, data = self.raw_post("/api/gateway-keys/owned-native-id/" + action, b"{}")
                    self.assertEqual(status, 403, data)
        self.assertEqual(self.server.calls, [])

    def test_admin_memory_identity_never_owned_or_mutated_and_escalation_fields_not_forwarded(self):
        for flag in ("admin", "memory"):
            self.native_keys["owned-native-id"][flag] = True
            self.assertEqual(self.request("POST", "/api/gateway-keys/owned-native-id/rotate", {})[0], 503)
            status, listing = self.request("GET", "/api/gateway-keys")
            self.assertEqual(status, 200)
            protected = next(key for key in listing["keys"] if key["id"] == "owned-native-id")
            self.assertFalse(protected["managed"])
            self.native_keys["owned-native-id"][flag] = False
        self.assertEqual(self.request("POST", "/api/gateway-keys", {"name": "x", "admin": True})[0], 400)
        self.assertEqual(self.request("POST", "/api/gateway-keys/owned-native-id/models", {"models": [], "memory": True})[0], 400)
        self.assertEqual(self.writes(), [])

    def test_scopes_empty_arrays_and_accounts_preserved_separately(self):
        for field, values in (("models", ["provider/model-a", "group/test"]), ("accounts", ["synthetic-account"]),
                              ("models", []), ("accounts", [])):
            status, data = self.request("POST", "/api/gateway-keys/owned-native-id/" + field, {field: values})
            self.assertEqual(status, 200, data)
            self.assertEqual(data["key"][field], values)
            self.assertEqual(json.loads(self.writes(field + "-key")[-1]["body"]), {"key": "owned-native-id", field: values})
        self.assertEqual(self.native_keys["owned-native-id"]["models"], [])
        self.assertEqual(self.native_keys["owned-native-id"]["accounts"], [])
        self.assertNotIn('"all"', json.dumps([call["body"].decode() for call in self.writes()]))

    def test_daily_limits_indexed_update_off_and_unsupported_windows_not_overwritten(self):
        path = "/api/gateway-keys/owned-native-id/limit"
        status, data = self.request("POST", path, {"tokens": 100, "cost": 1.23456})
        self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(self.writes("limit-key")[-1]["body"]),
                         {"key": "owned-native-id", "limit": {"period": "day", "tokens": 100, "cost": 1.2346}})
        self.assertEqual(self.request("POST", path, {"tokens": 200, "cost": 2})[0], 200)
        self.assertEqual(json.loads(self.writes("limit-key")[-1]["body"])["index"], 0)
        self.assertEqual(self.request("POST", path, {"action": "off"})[0], 200)
        self.assertIsNone(json.loads(self.writes("limit-key")[-1]["body"])["limit"])
        self.assertEqual(self.native_keys["owned-native-id"]["limits"], [])
        for limits in ([{"period": "week", "tokens": 1}], [{"period": "day", "tokens": 1, "models": ["provider/private"]}],
                       [{"period": "day", "tokens": 1}, {"period": "month", "tokens": 2}]):
            self.native_keys["owned-native-id"]["limits"] = limits
            count = len(self.writes())
            self.assertEqual(self.request("POST", path, {"action": "off"})[0], 503)
            self.assertEqual(len(self.writes()), count)
            self.assertEqual(self.native_keys["owned-native-id"]["limits"], limits)
        self.native_keys["owned-native-id"]["limits"] = []
        self.native_keys["owned-native-id"]["limit"] = {"tokens": 10}
        count = len(self.writes())
        self.assertEqual(self.request("POST", path, {"tokens": 100})[0], 503)
        self.assertEqual(len(self.writes()), count)

    def test_add_ownership_failure_compensates_only_exact_derived_id_once(self):
        with mock.patch.object(self.s, "_write_managed_unlocked", side_effect=OSError("synthetic store failure")):
            status, data = self.request("POST", "/api/gateway-keys", {"name": "Duplicate name"})
        self.assertEqual(status, 503)
        self.assertFalse(data["recoveryRequired"])
        self.assertEqual(len(self.writes("add-key")), 1)
        self.assertEqual(len(self.writes("remove-key")), 1)
        self.assertEqual(json.loads(self.writes("remove-key")[0]["body"]), {"key": data["keyId"]})
        self.assertNotIn(data["keyId"], self.native_keys)
        self.assertIn(self.s.CHINA_KEY_ID, self.native_keys)
        self.assertNotIn("secret", data)

    def test_failed_compensation_reports_recovery_and_never_repeats_add(self):
        self.fault = {"path": "remove-key", "kind": "disconnect"}
        with mock.patch.object(self.s, "_write_managed_unlocked", side_effect=OSError("synthetic store failure")):
            status, data = self.request("POST", "/api/gateway-keys", {"name": "Synthetic"})
        self.assertEqual(status, 503)
        self.assertTrue(data["recoveryRequired"])
        self.assertNotIn("secret", data)
        self.assertEqual(self.request("POST", "/api/gateway-keys", {"name": "Synthetic retry forbidden"})[0], 503)
        self.assertEqual(len(self.writes("add-key")), 1)
        self.assertEqual(len(self.writes("remove-key")), 1)

    def test_confirmed_delete_cleanup_pending_and_missing_native_retry_has_no_second_remove(self):
        with mock.patch.object(self.s, "_write_managed_unlocked", side_effect=OSError("synthetic store failure")):
            status, data = self.request("DELETE", "/api/gateway-keys/owned-native-id")
        self.assertEqual(status, 200, data)
        self.assertTrue(data["cleanupPending"])
        self.assertNotIn("owned-native-id", self.native_keys)
        self.assertEqual(self.request("DELETE", "/api/gateway-keys/owned-native-id")[0], 200)
        self.assertEqual(len(self.writes("remove-key")), 1)
        self.assertNotIn("owned-native-id", json.loads(self.managed.read_text())["ids"])

    def test_wrong_create_id_is_unknown_no_name_diff_compensation_and_no_retry(self):
        self.fault = {"path": "add-key", "kind": "wrong-id"}
        status, data = self.request("POST", "/api/gateway-keys", {"name": "Shared name"})
        self.assertEqual(status, 503, data)
        self.assertNotIn("secret", data)
        self.assertEqual(self.request("POST", "/api/gateway-keys", {"name": "Shared name"})[0], 503)
        self.assertEqual(len(self.writes("add-key")), 1)
        self.assertEqual(self.writes("remove-key"), [])

    def test_server_written_then_disconnect_or_bad_json_blocks_after_server_reload(self):
        for kind in ("disconnect", "bad-json"):
            entity = "owned-" + kind
            self.native_keys[entity] = self.row(entity, "Synthetic")
            self.s.write_meta(self.s.read_meta())
            ids = self.s.read_managed() | {entity}
            with self.s.LOCK:
                self.s._write_managed_unlocked(ids)
            self.fault = {"path": "rotate-key", "kind": kind}
            self.assertEqual(self.request("POST", "/api/gateway-keys/%s/rotate" % entity, {})[0], 503)
            old = self.s
            self.reload_server()
            self.s.TOKEN = old.TOKEN
            self.ui.RequestHandlerClass = self.s.Handler
            count = len(self.writes("rotate-key"))
            self.assertEqual(self.request("POST", "/api/gateway-keys/%s/rotate" % entity, {})[0], 503)
            self.assertEqual(len(self.writes("rotate-key")), count)
            state = json.loads(self.meta.read_text())[self.s.ADMIN.WriteJournal.namespace]["intents"]
            self.assertIn("key:" + entity, state)
            self.assertNotIn(PAYLOAD_SECRET, self.meta.read_text())

    def test_intent_write_failure_sends_no_native_write_and_denials_remain_503(self):
        with mock.patch.object(self.s, "_write_meta_unlocked", side_effect=OSError("synthetic intent failure")):
            self.assertEqual(self.request("POST", "/api/gateway-keys/owned-native-id/rotate", {})[0], 503)
        self.assertEqual(self.writes(), [])
        for status, code in ((401, "admin_key_required"), (403, "gateway_key_not_admin"), (503, "admin_unavailable")):
            self.fault = {"path": "rotate-key", "kind": "denied", "status": status, "code": code}
            result, data = self.request("POST", "/api/gateway-keys/owned-native-id/rotate", {})
            self.assertEqual(result, 503)
            self.assertNotIn(IDENTITY, json.dumps(data))
            self.assertEqual(json.loads(self.meta.read_text())[self.s.ADMIN.WriteJournal.namespace]["intents"], {})

    def test_provider_three_protocols_roots_version_custom_clear_and_mixed_are_zero_write_closed(self):
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in self.runtime.iterdir() if path.is_file()}
        with mock.patch.object(self.s, "_resolve_addresses", return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]):
            for proto, prefix in (("openai", "/v1"), ("anthropic", "/v1"), ("gemini", "/v1beta")):
                for base in ("https://synthetic.invalid", "https://synthetic.invalid" + prefix, "https://synthetic.invalid/custom"):
                    for key in ("", "synthetic-provider-key-not-real"):
                        status, _ = self.request("POST", "/api/channels/sync", {"id": "evidence-gated", "name": "Synthetic",
                            "baseUrl": base, "proto": proto, "apiKey": key, "models": ["model-a"], "connect": True})
                        self.assertEqual(status, 503 if key else 400)
        self.assertEqual(self.request("DELETE", "/api/sites/agentrouter")[0], 409)
        self.assertEqual(self.request("DELETE", "/api/sites/agentrouter/key")[0], 503)
        self.assertEqual(self.server.calls, [])
        for path, value in before.items():
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), value)

    def test_local_pool_delayed_apply_incremental_foreign_members_and_no_auto_authorization(self):
        self.native_keys["owned-native-id"]["models"] = ["provider/model-a"]
        self.assertEqual(self.request("POST", "/api/routes/groups", {"id": "new-pool", "title": "New pool"})[0], 200)
        self.assertNotIn("new-pool", self.native_groups)
        self.assertEqual(self.writes(), [])
        draft = {"id": "new-pool", "title": "New pool", "mode": "order",
                 "members": [{"siteId": "provider", "model": "provider/model-a", "enabled": True}]}
        status, data = self.request("POST", "/api/routes/apply", {"groups": [draft]})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["reports"][0]["ok"])
        self.assertEqual(len(self.writes("routing-groups/create")), 1)
        self.native_groups["new-pool"]["members"].append("foreign/model-z")
        self.native_groups["new-pool"]["affinity"] = {"unknown-preserved": True}
        draft["members"] = [{"siteId": "provider", "model": "provider/model-b", "enabled": True}]
        status, data = self.request("POST", "/api/routes/apply", {"groups": [draft]})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.native_groups["new-pool"]["members"], ["foreign/model-z", "provider/model-b"])
        self.assertEqual(self.native_groups["new-pool"]["affinity"], {"unknown-preserved": True})
        self.assertEqual(len(self.writes("routing-groups/create")), 1)
        self.assertEqual(self.native_keys["owned-native-id"]["models"], ["provider/model-a"])
        self.assertEqual(self.writes("models-key"), [])
        group = next(group for group in data["state"]["groups"] if group["id"] == "new-pool")
        self.assertEqual([member["model"] for member in group["members"]], self.native_groups["new-pool"]["members"])
        self.assertEqual(data["state"]["backend"]["providerState"], "legacy-cli-controlled")
        self.assertTrue(all(site["connectedUnknown"] for site in data["state"]["sites"]))

    def test_foreign_members_requested_in_draft_are_not_claimed_or_later_removed(self):
        namespace = self.s.ADMIN.WriteJournal.namespace
        target = admin.hashlib.sha256(self.base.encode()).hexdigest()
        observed_intents = []
        original = self.server.reply

        def observe_intent(handler, request):
            if request["method"] == "POST" and request["path"].endswith("routing-groups/update"):
                gid = json.loads(request["body"])["id"]
                journal = json.loads(self.meta.read_text()).get(namespace, {})
                observed_intents.append(journal.get("intents", {}).get("group:" + gid, {}))
            original(handler, request)

        self.server.reply = observe_intent
        for index, old_target in enumerate((None, "0" * 64)):
            gid = "foreign-overlap-%d" % index
            self.native_groups[gid] = {"id": gid, "name": gid, "note": "Keep", "routing": "order",
                                       "members": ["foreign/model-a"], "affinity": {"preserve": True}}
            if old_target is not None:
                meta = json.loads(self.meta.read_text())
                meta.setdefault("magpie_admin_groups", {})[gid] = {"members": ["foreign/model-a"], "target": old_target}
                with self.s.LOCK:
                    self.s._write_meta_unlocked(meta)
            steps = [
                (["foreign/model-a"], ["foreign/model-a"], []),
                (["provider/model-b", "provider/model-c", "provider/model-b"],
                 ["foreign/model-a", "provider/model-b", "provider/model-c"], ["provider/model-b", "provider/model-c"]),
                (["provider/model-c"], ["foreign/model-a", "provider/model-c"], ["provider/model-c"]),
                (["foreign/model-a"], ["foreign/model-a"], []),
            ]
            for requested, expected, owned in steps:
                with self.subTest(old_target=old_target, requested=requested):
                    draft = {"id": gid, "members": [{"siteId": member.split("/", 1)[0], "model": member}
                                                    for member in requested]}
                    status, data = self.request("POST", "/api/routes/apply", {"groups": [draft]})
                    self.assertEqual(status, 200, data)
                    self.assertTrue(data["reports"][0]["ok"], data)
                    self.assertEqual(self.native_groups[gid]["members"], expected)
                    self.assertEqual(self.native_groups[gid]["affinity"], {"preserve": True})
                    self.assertEqual(json.loads(self.writes("routing-groups/update")[-1]["body"])["members"], expected)
                    meta = json.loads(self.meta.read_text())
                    self.assertEqual(meta["magpie_admin_groups"][gid], {"members": owned, "target": target})
                    self.assertEqual(meta[namespace]["intents"], {})
        self.assertEqual(self.writes("routing-groups/create"), [])
        self.assertEqual(len(observed_intents), 8)
        for intent in observed_intents:
            self.assertEqual(set(intent), {"operation", "nonce", "state"})
            self.assertEqual(intent["operation"], "group-update")
            self.assertEqual(intent["state"], "intent")
            self.assertRegex(intent["nonce"], r"^[0-9a-f]{32}$")

    def test_name_only_group_update_preserves_members_derived_fields_and_unknown_policy(self):
        self.native_groups["existing"] = {"id": "existing", "name": "Old", "note": "Keep", "members": ["foreign/model-z"],
                                           "routing": "weight", "weights": {"foreign/model-z": 5}, "matched": ["derived"], "match": "foreign/*"}
        status, data = self.request("POST", "/api/routes/apply", {"groups": [{"id": "existing", "title": "New"}]})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["reports"][0]["ok"])
        body = json.loads(self.writes("routing-groups/update")[-1]["body"])
        self.assertEqual(body, {"id": "existing", "name": "New"})
        self.assertEqual(self.native_groups["existing"]["members"], ["foreign/model-z"])
        self.assertEqual(self.native_groups["existing"]["matched"], ["derived"])
        self.assertEqual(self.native_groups["existing"]["routing"], "weight")
        group = next(group for group in data["state"]["groups"] if group["id"] == "existing")
        self.assertEqual(group["mode"], "weight")

    def test_empty_group_unknown_strategy_and_match_membership_changes_are_not_written(self):
        status, data = self.request("POST", "/api/routes/apply", {"groups": [{"id": "empty", "members": []}]})
        self.assertEqual(status, 200)
        self.assertFalse(data["reports"][0]["ok"])
        self.native_groups["unknown"] = {"id": "unknown", "name": "Unknown", "members": ["foreign/m"], "routing": "future-policy"}
        self.native_groups["matched"] = {"id": "matched", "name": "Matched", "members": ["foreign/m"], "routing": "order", "match": "foreign/*"}
        for gid in ("unknown", "matched"):
            status, data = self.request("POST", "/api/routes/apply", {"groups": [{"id": gid, "mode": "order",
                "members": [{"siteId": "provider", "model": "provider/m", "enabled": True}]}]})
            self.assertEqual(status, 200)
            self.assertFalse(data["reports"][0]["ok"])
        self.assertEqual(self.writes(), [])

    def test_group_written_bad_json_cannot_be_retried_and_intent_survives_state_seeding(self):
        self.fault = {"path": "routing-groups/create", "kind": "bad-json"}
        draft = {"id": "uncertain-pool", "members": [{"siteId": "provider", "model": "provider/m", "enabled": True}]}
        self.assertEqual(self.request("POST", "/api/routes/apply", {"groups": [draft]})[0], 503)
        self.assertIn("uncertain-pool", self.native_groups)
        self.assertEqual(self.request("GET", "/api/state")[0], 200)
        self.assertEqual(self.request("POST", "/api/routes/apply", {"groups": [draft]})[0], 503)
        self.assertEqual(len(self.writes()), 1)
        self.assertIn("group:uncertain-pool", json.loads(self.meta.read_text())[self.s.ADMIN.WriteJournal.namespace]["intents"])

    def test_stub_never_opens_management_configuration_and_legacy_actions_cannot_fall_back(self):
        with mock.patch.object(self.s, "MAGPIE_STUB", True), mock.patch.dict(os.environ, {
                "WELFARE_ADMIN_CREDENTIAL_FILE": "/must-not-be-opened", "WELFARE_ADMIN_BASE_URL": "invalid"}):
            self.assertEqual(self.request("GET", "/api/gateway-keys")[0], 200)
            self.assertEqual(self.request("GET", "/api/state")[0], 200)
        self.assertEqual(self.server.calls, [])
        with mock.patch.object(self.s, "_resolve_addresses", return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]), \
                mock.patch.object(self.s, "magpie", return_value=(127, "", "unavailable")) as cli:
            self.assertEqual(self.request("POST", "/api/sites/agentrouter/connect", {})[0], 400)
            self.assertEqual(self.request("POST", "/api/sites/agentrouter/disconnect", {})[0], 503)
            self.assertEqual(cli.call_args.args, ("provider", "agentrouter"))
        for endpoint in ("/api/routes/drill", "/api/upstreams/probe", "/api/security/limits"):
            self.assertEqual(self.request("POST", endpoint, {})[0], 503)
        self.assertEqual(self.request("DELETE", "/api/routes/groups/native")[0], 503)
        self.assertEqual(self.server.calls, [])


    def test_unlimited_zero_window_and_invalid_limit_payloads_never_write(self):
        self.native_keys["owned-native-id"]["limits"] = [{"period": "day", "tokens": 0, "cost": 0}]
        status, data = self.request("GET", "/api/gateway-keys")
        self.assertEqual(status, 200)
        self.assertIsNone(next(key for key in data["keys"] if key["id"] == "owned-native-id")["limit"])
        for body in ({"tokens": 0}, {"tokens": True}, {"tokens": 1, "cost": -1},
                     {"tokens": 1, "cost": float("inf")}, {"tokens": 1, "cost": float("nan")},
                     {"tokens": 1, "cost": True}, {"tokens": 2 ** 63}):
            self.assertEqual(self.request("POST", "/api/gateway-keys/owned-native-id/limit", body)[0], 400)
        self.assertEqual(self.writes(), [])
        self.assertEqual(admin.daily_limit(1, 1e308)["cost"], 1e308)
        self.assertEqual(admin.daily_limit(1, 1.23445)["cost"], 1.2345)

    def test_add_readback_failure_loses_secret_safely_and_blocks_repeated_creation(self):
        calls = [0]
        original = self.server.reply

        def fail_readback(handler, request):
            if request["method"] == "GET" and request["path"].endswith("gateway-keys"):
                calls[0] += 1
                if calls[0] == 2:
                    handler.respond(503, {"error": {"code": "admin_unavailable", "type": "permission_error", "message": PAYLOAD_SECRET}})
                    return
            original(handler, request)

        self.server.reply = fail_readback
        status, data = self.request("POST", "/api/gateway-keys", {"name": "Synthetic"})
        self.assertEqual(status, 503)
        self.assertNotIn("secret", data)
        self.server.reply = original
        self.assertEqual(self.request("POST", "/api/gateway-keys", {"name": "Synthetic"})[0], 503)
        self.assertEqual(len(self.writes("add-key")), 1)
        self.assertEqual(self.writes("remove-key"), [])
        self.assertNotIn(PAYLOAD_SECRET, self.meta.read_text())

    def test_confirm_persistence_failure_never_returns_rotated_secret(self):
        original = self.s._write_meta_unlocked
        count = [0]

        def fail_confirmation(meta):
            count[0] += 1
            if count[0] == 2:
                raise OSError("synthetic confirmation failure")
            return original(meta)

        with mock.patch.object(self.s, "_write_meta_unlocked", side_effect=fail_confirmation):
            status, data = self.request("POST", "/api/gateway-keys/owned-native-id/rotate", {})
        self.assertEqual(status, 503)
        self.assertNotIn("secret", data)
        self.assertEqual(self.request("POST", "/api/gateway-keys/owned-native-id/rotate", {})[0], 503)
        self.assertEqual(len(self.writes("rotate-key")), 1)

    def test_unrecognized_structured_accounts_fail_closed_without_raw_secret_or_write(self):
        self.native_keys["owned-native-id"]["accounts"] = [{"key": PAYLOAD_SECRET, "secret": PAYLOAD_SECRET}]
        status, data = self.request("GET", "/api/gateway-keys")
        self.assertEqual(status, 503)
        self.assertNotIn(PAYLOAD_SECRET, json.dumps(data))
        self.assertEqual(self.request("POST", "/api/gateway-keys/owned-native-id/rotate", {})[0], 503)
        self.assertEqual(self.writes(), [])

    def test_management_target_and_authentication_never_come_from_browser_body(self):
        for extra in ({"baseUrl": "http://127.0.0.1:3425/v1/magpie/admin/"},
                      {"credentialFile": "/must-not-read"}, {"Authorization": "Bearer " + PAYLOAD_SECRET},
                      {"newKey": PAYLOAD_SECRET}, {"memory": True}):
            status, _ = self.request("POST", "/api/gateway-keys", dict({"name": "Synthetic"}, **extra))
            self.assertEqual(status, 400)
        self.assertEqual(self.server.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
