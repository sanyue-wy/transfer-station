"""Owned fake HTTP/CLI only; no native sudo/docker, network or Provider calls."""
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest import mock

import test_magpie_admin as management

ROOT = Path(__file__).resolve().parents[1]
KEY = "offline-provider-credential-not-real"
DNS = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]


class HybridProviderTests(unittest.TestCase):
    def setUp(self):
        self.f = management.AdapterIntegrationTests("test_local_pool_delayed_apply_incremental_foreign_members_and_no_auto_authorization")
        self.f.setUp()
        self.addCleanup(self.cleanup_fixture)
        self.s = self.f.s
        self.providers = {}
        self.calls = []
        self.helper_calls = []
        self.query_error = None
        self.remove_error = None
        self.helper_error = None
        for patch in (mock.patch.object(self.s, "_resolve_addresses", return_value=DNS),
                      mock.patch.object(self.s, "magpie", side_effect=self.cli),
                      mock.patch.object(self.s, "run", side_effect=self.helper)):
            patch.start()
            self.addCleanup(patch.stop)

    def cleanup_fixture(self):
        if (self.f.runtime / "provider-backups").exists():
            self.f.temp._finalizer.detach()
            self.f._cleanups = [(fn, args, kw) for fn, args, kw in self.f._cleanups
                                if fn != self.f.temp.cleanup]
            print("HYBRID_BACKUP_HOME=" + str(self.f.home))
        self.assertTrue(self.f.doCleanups())

    def cli(self, *args, **kwargs):
        self.calls.append(args)
        if args == ("models",):
            return 0, "\n".join(sid + "/discovered" for sid in self.providers), ""
        if args[:2] == ("provider", "rm") and len(args) == 3:
            self.assertTrue(self.s._read_meta_unlocked()["magpie_admin_writes"]["intents"])
            if isinstance(self.remove_error, Exception):
                raise self.remove_error
            if self.remove_error is not None:
                return self.remove_error
            self.providers.pop(args[2], None)
            return 0, "", ""
        if args[:1] == ("provider",) and len(args) == 2:
            if isinstance(self.query_error, Exception):
                raise self.query_error
            if self.query_error is not None:
                return self.query_error
            return (0, "ignored native object", "") if args[1] in self.providers else (1, "", "no provider")
        raise AssertionError("Unexpected CLI operation; Groups/settings/drill must not use CLI")

    def helper(self, cmd, timeout=300, input_text=None, env=None):
        self.assertEqual(cmd[:2], ["bash", self.s.ADD_PROVIDER])
        self.assertEqual(env["WELFARE_DIR"], self.s.WELFARE)
        self.assertNotIn(KEY, str(cmd) + str(env))
        self.assertTrue(list((self.f.runtime / "provider-backups").glob("*.tar.gz")))
        self.assertTrue(self.s._read_meta_unlocked()["magpie_admin_writes"]["intents"])
        self.helper_calls.append(cmd[2:])
        if self.helper_error:
            raise self.helper_error
        if cmd[2] == "--create-only":
            self.assertEqual(input_text, KEY + "\n")
            self.assertNotIn(cmd[3], self.providers)
            self.providers[cmd[3]] = {"base": cmd[4]}
        else:
            self.assertEqual(cmd[2:], ["--backup-only"])
            self.assertIsNone(input_text)
        return 0, KEY, KEY  # raw helper output must never escape

    def request(self, method, path, body=None, expected=200, **kwargs):
        status, data = self.f.request(method, path, body, **kwargs)
        self.assertEqual(status, expected, data)
        self.assertNotIn(KEY, json.dumps(data))
        return data

    def sync(self, sid="hybrid-site", **changes):
        body = {"id": sid, "name": "Hybrid", "baseUrl": "https://synthetic.invalid/v1",
                "proto": "openai", "apiKey": KEY, "models": [], "connect": False}
        body.update(changes)
        return body

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.f.runtime.iterdir() if p.is_file()}

    def test_three_protocol_local_drafts_blank_preserve_and_explicit_clear(self):
        for proto in ("openai", "anthropic", "gemini"):
            sid = "draft-" + proto
            data = self.request("POST", "/api/channels/sync", self.sync(sid, proto=proto, models=["draft-model"]))
            self.assertTrue(data["pending"])
            self.assertFalse(data["channel"]["connected"])
            self.request("POST", "/api/sites/" + sid + "/save", {"apiKey": "", "name": "Rename"})
            self.assertEqual(self.s.read_env()[self.s.key_var(sid)], KEY)
            self.request("DELETE", "/api/sites/" + sid + "/key")
            self.assertNotIn(self.s.key_var(sid), self.s.read_env())
        self.assertEqual(self.helper_calls, [])
        self.assertFalse(any("provider" in call["path"] for call in self.f.server.calls))

    def test_openai_create_sync_idempotence_and_preset_update_200_delete_409(self):
        body = self.sync("agentrouter", connect=True)
        first = self.request("POST", "/api/channels/sync", body)
        self.assertTrue(first["applied"])
        self.assertFalse(first["pending"])
        before = self.snapshot()
        second = self.request("POST", "/api/channels/sync", body)
        self.assertFalse(second["applied"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.helper_calls), 1)
        self.request("POST", "/api/sites/agentrouter/save", {"name": "Preset renamed", "apiKey": ""})
        self.request("DELETE", "/api/sites/agentrouter", expected=409)
        self.assertIn("agentrouter", self.providers)
        self.assertEqual(len(self.helper_calls), 1)
        self.assertEqual(self.s.read_meta()["magpie_admin_writes"]["intents"], {})

    def test_unknown_query_errors_never_become_absence_or_change_files(self):
        before = self.snapshot()
        for error in ((1, "", "permission denied " + KEY), (127, "", "no provider"),
                      (124, "", "timeout"), (1, "wrapper no provider", ""), TimeoutError(KEY)):
            self.query_error = error
            self.request("POST", "/api/channels/sync", self.sync(), expected=503)
            self.request("DELETE", "/api/sites/agentrouter/key", expected=503)
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.helper_calls, [])
        self.assertEqual(self.f.writes(), [])

    def test_unknown_native_promises_are_rejected_before_writes(self):
        for proto in ("anthropic", "gemini"):
            self.request("POST", "/api/channels/sync", self.sync(proto=proto, connect=True), expected=503)
        self.request("POST", "/api/channels/sync", self.sync(models=["explicit"], connect=True), expected=503)
        self.request("POST", "/api/channels/sync", self.sync(connect=True))
        before, count = self.snapshot(), len(self.helper_calls)
        for change in ({"apiKey": KEY + "-changed"}, {"baseUrl": "https://synthetic.invalid/other"},
                       {"proto": "anthropic"}, {"models": ["explicit"]}):
            self.request("POST", "/api/channels/sync", self.sync(connect=True, **change), expected=503)
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.helper_calls), count)
        self.assertEqual(self.f.writes(), [])

    def test_sync_disconnect_confirms_remove_before_local_mutation_and_blocks_unknown(self):
        self.request("POST", "/api/channels/sync", self.sync(connect=True))
        env_before = Path(self.s.ENVF).read_bytes()
        channel_before = self.s.read_meta()["channels"]["hybrid-site"]
        self.remove_error = (1, "", "permission denied " + KEY)
        self.request("POST", "/api/channels/sync", self.sync(apiKey="", connect=False), expected=502)
        self.assertEqual(Path(self.s.ENVF).read_bytes(), env_before)
        self.assertEqual(self.s.read_meta()["channels"]["hybrid-site"], channel_before)
        calls = len(self.calls), len(self.helper_calls)
        self.request("POST", "/api/channels/sync", self.sync(apiKey="", connect=False), expected=503)
        self.assertEqual((len(self.calls), len(self.helper_calls)), calls)
        intent = self.s.read_meta()["magpie_admin_writes"]["intents"]["provider:hybrid-site"]
        self.assertEqual(intent["state"], "unknown")

    def test_remove_timeout_and_unverified_readback_are_503_and_block_retry(self):
        for case in ("timeout-code", "raised-timeout", "still-present", "unknown-readback"):
            with self.subTest(case=case):
                sid = "remove-" + case
                self.query_error = self.remove_error = None
                self.request("POST", "/api/channels/sync", self.sync(sid, connect=True))
                before_env = Path(self.s.ENVF).read_bytes()
                before_channel = self.s.read_meta()["channels"][sid]
                self.remove_error = {"timeout-code": (124, "", KEY),
                                     "raised-timeout": TimeoutError(KEY),
                                     "still-present": (0, "", "")}.get(case)
                def cli(*args, **kwargs):
                    result = self.cli(*args, **kwargs)
                    if case == "unknown-readback" and args[:2] == ("provider", "rm"):
                        self.query_error = (127, "", KEY)
                    return result
                with mock.patch.object(self.s, "magpie", side_effect=cli):
                    self.request("POST", "/api/sites/" + sid + "/disconnect", {}, expected=503)
                    count = len(self.calls), len(self.helper_calls)
                    self.request("POST", "/api/sites/" + sid + "/disconnect", {}, expected=503)
                    self.assertEqual((len(self.calls), len(self.helper_calls)), count)
                self.assertEqual(Path(self.s.ENVF).read_bytes(), before_env)
                self.assertEqual(self.s.read_meta()["channels"][sid], before_channel)
                intent = self.s.read_meta()["magpie_admin_writes"]["intents"]["provider:" + sid]
                self.assertEqual(intent["state"], "unknown")
                self.assertNotIn(KEY, json.dumps(intent))

    def test_confirmed_clear_delete_and_disconnect_keep_unrelated_env(self):
        for suffix, action in (("clear", "/key"), ("delete", ""), ("disconnect", "/disconnect")):
            sid = "remove-" + suffix
            self.request("POST", "/api/channels/sync", self.sync(sid, connect=True))
            self.request("POST" if suffix == "disconnect" else "DELETE", "/api/sites/" + sid + action,
                         {} if suffix == "disconnect" else None)
            self.assertNotIn(sid, self.providers)
            env = self.s.read_env()
            self.assertEqual(env.get(self.s.key_var(sid)), KEY if suffix == "disconnect" else None)
            self.assertEqual(env["SYNTHETIC_API_KEY"], "offline-only-not-real")
            self.assertEqual(sid in self.s.read_meta()["custom_sites"], suffix != "delete")
        self.assertEqual(sum(call[:2] == ("provider", "rm") for call in self.calls), 3)
        self.assertEqual(self.s.read_meta()["magpie_admin_writes"]["intents"], {})

    def group(self, members, owned, **extra):
        self.request("POST", "/api/channels/sync", self.sync(connect=True))
        self.f.native_groups["hybrid-pool"] = {"id": "hybrid-pool", "name": "Pool", "note": "",
            "routing": "order", "members": members, "affinity": {"preserve": True}, **extra}
        with self.s.LOCK:
            meta = self.s._read_meta_unlocked()
            meta["groups"]["hybrid-pool"] = {"title": "Pool", "mode": "order", "members": [
                {"siteId": m.partition("/")[0], "model": m, "enabled": True} for m in members]}
            meta["magpie_admin_groups"] = {"hybrid-pool": {
                "target": hashlib.sha256(self.f.base.encode()).hexdigest(), "members": owned}}
            self.s._write_meta_unlocked(meta)

    def test_mixed_disconnect_only_removes_confirmed_owned_members_via_admin(self):
        self.group(["foreign/model-z", "hybrid-site/model-a", "other/model-b"],
                   ["hybrid-site/model-a", "other/model-b"])
        self.request("POST", "/api/sites/hybrid-site/disconnect", {})
        native = self.f.native_groups["hybrid-pool"]
        self.assertEqual(native["members"], ["foreign/model-z", "other/model-b"])
        self.assertEqual(native["affinity"], {"preserve": True})
        self.assertEqual(len(self.f.writes("routing-groups/update")), 1)
        self.assertFalse(any(call[0] == "group" for call in self.calls))
        meta = self.s.read_meta()
        self.assertEqual(meta["magpie_admin_groups"]["hybrid-pool"]["members"], ["other/model-b"])
        self.assertEqual(meta["magpie_admin_writes"]["intents"], {})
        self.assertFalse(meta["channels"]["hybrid-site"]["connect"])

    def test_public_apply_legacy_prefix_cleanup_fails_before_any_side_effect(self):
        self.request("POST", "/api/channels/sync", self.sync(connect=True))
        self.request("POST", "/api/routes/groups", {"id": "hybrid-pool", "title": "Pool", "mode": "order"})
        result = self.request("POST", "/api/routes/apply", {"groups": [{"id": "hybrid-pool", "members": [
            {"siteId": "hybrid-site", "model": "hybrid-site/model-a"},
            {"siteId": "other-site", "model": "X/model-b"}]}]})
        self.assertTrue(all(report["ok"] for report in result["reports"]), result)
        self.assertEqual(self.f.native_groups["hybrid-pool"]["members"], ["hybrid-site/model-a", "X/model-b"])
        self.assertEqual(self.s.read_meta()["magpie_admin_groups"]["hybrid-pool"]["members"],
                         ["hybrid-site/model-a", "X/model-b"])
        before = self.snapshot()
        calls, helpers, writes = len(self.calls), len(self.helper_calls), len(self.f.writes())
        backups = sorted((self.f.runtime / "provider-backups").glob("*.tar.gz"))
        with mock.patch.object(self.s, "_provider_backup_unlocked") as backup:
            self.request("POST", "/api/sites/hybrid-site/disconnect", {}, expected=503)
            backup.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.s.read_meta()["magpie_admin_writes"]["intents"], {})
        self.assertFalse(any(call[:2] == ("provider", "rm") for call in self.calls[calls:]))
        self.assertEqual(len(self.helper_calls), helpers)
        self.assertEqual(len(self.f.writes()), writes)
        self.assertEqual(sorted((self.f.runtime / "provider-backups").glob("*.tar.gz")), backups)
        self.assertIn("hybrid-site", self.providers)
        self.assertEqual(self.f.native_groups["hybrid-pool"]["members"], ["hybrid-site/model-a", "X/model-b"])

    def test_foreign_or_empty_group_cleanup_fails_before_provider_remove(self):
        self.group(["hybrid-site/model-a"], [])
        for owned in ([], ["hybrid-site/model-a"]):
            with self.s.LOCK:
                meta = self.s._read_meta_unlocked()
                meta["magpie_admin_groups"]["hybrid-pool"]["members"] = owned
                self.s._write_meta_unlocked(meta)
            before, count = self.snapshot(), len(self.helper_calls)
            self.request("POST", "/api/sites/hybrid-site/disconnect", {}, expected=503)
            self.assertIn("hybrid-site", self.providers)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(len(self.helper_calls), count)
            self.assertEqual(self.f.writes(), [])

    def test_timeout_create_keeps_payload_free_unknown_intent_across_reload(self):
        self.helper_error = TimeoutError(KEY)
        self.request("POST", "/api/channels/sync", self.sync(connect=True), expected=503)
        meta = self.s.read_meta()
        self.assertEqual(meta["magpie_admin_writes"]["intents"]["provider:hybrid-site"]["state"], "unknown")
        self.assertNotIn(KEY, json.dumps(meta))
        self.assertNotIn("hybrid-site", meta["custom_sites"])
        calls = len(self.helper_calls)
        self.request("POST", "/api/channels/sync", self.sync(connect=True), expected=503)
        self.assertEqual(len(self.helper_calls), calls)
        self.f.reload_server()
        with self.f.s.LOCK:
            with self.assertRaises(self.f.s.ApiError) as error:
                self.f.s._provider_pending_unlocked("hybrid-site")
        self.assertEqual(error.exception.status, 503)

    def test_model_query_failure_is_not_authoritative_empty_and_drafts_are_labeled(self):
        self.request("POST", "/api/channels/sync", self.sync(models=["draft-model"]))
        Path(self.s.MODELS).write_text("agentrouter/cached-model\n")
        original = self.s.magpie
        def failed_models(*args, **kwargs):
            return (124, "", KEY) if args == ("models",) else original(*args, **kwargs)
        with mock.patch.object(self.s, "magpie", side_effect=failed_models):
            state = self.request("GET", "/api/state")
        rows = {row["id"]: row for row in state["sites"]}
        self.assertFalse(rows["agentrouter"]["modelsKnown"])
        self.assertEqual(rows["agentrouter"]["modelsSource"], "unverified-cache")
        self.assertEqual(rows["agentrouter"]["models"], ["cached-model"])
        self.assertEqual(rows["hybrid-site"]["modelsSource"], "local-draft")
        self.assertFalse(rows["hybrid-site"]["modelsKnown"])
        catalog = self.s.discovered_models()
        self.assertTrue(catalog.known)
        self.assertEqual(catalog, {})  # success-empty does not fall back to cache

    def test_alias_backup_failure_and_sync_auth_have_no_native_write(self):
        self.request("POST", "/api/channels/sync", self.sync("same-name"))
        before = self.snapshot()
        self.request("POST", "/api/channels/sync", self.sync("same_name"), expected=409)
        self.assertEqual(self.snapshot(), before)
        with mock.patch.object(self.s, "_provider_backup_unlocked", side_effect=self.s.ApiError(503, "backup blocked")):
            self.request("POST", "/api/channels/sync", self.sync(connect=True), expected=503)
        self.assertEqual(self.snapshot(), before)
        self.request("POST", "/api/channels/sync?token=" + self.s.TOKEN, self.sync(),
                     expected=401, headers={"X-Welfare-Token": ""})
        self.assertEqual(self.helper_calls, [])
        self.assertEqual(self.f.writes(), [])


class ProviderHelperTests(unittest.TestCase):
    def setUp(self):
        # Retained because fake native backups are test backups too.
        self.home = Path(tempfile.mkdtemp(prefix="welfare-helper-retained-"))
        self.bin = self.home / "bin"
        self.bin.mkdir(mode=0o700)
        self.runtime = self.home / "explicit-runtime"
        self.runtime.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "WELFARE_DIR": str(self.runtime), "PATH": str(self.bin),
                    "LANG": "C.UTF-8"}
        (self.bin / "date").symlink_to("/usr/bin/date")
        (self.bin / "sudo").write_text('''#!/usr/bin/python3
import json, os, pathlib, sys
home = pathlib.Path(os.environ["HOME"])
args = sys.argv[1:]
assert args.pop(0) == "-n"
with (home / "calls.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\\n")
config = json.loads((home / "fake.json").read_text())
if args[:4] == ["docker", "exec", "magpie-us", "magpie"]:
    if (home / "created").exists(): sys.exit(0)
    print(config.get("query_message", "no provider"), file=sys.stderr)
    sys.exit(config.get("query_rc", 1))
elif args[:4] == ["docker", "exec", "-i", "magpie-us"]:
    assert len(sys.stdin.readline().strip()) >= 8
    assert (home / "backup-verified").exists()
    print(config.get("write_message", "hidden raw output"))
    print(config.get("write_message", "hidden raw output"), file=sys.stderr)
    if config.get("write_rc", 0): sys.exit(config["write_rc"])
    (home / "created").touch()
elif args[0] == "mkdir": pass
elif args[0] == "stat": print("600:0" if args[-1].endswith(".tar.gz") else "700:0")
elif args[0] == "mktemp":
    f = home / ("backup-%d.tar.gz" % len(list(home.glob("backup-*.tar.gz"))))
    f.touch(mode=0o600); print(f)
elif args[0] in ("tar", "gzip"):
    if config.get("backup_fail"): sys.exit(8)
    if args[0] == "tar" and "-dzf" in args: (home / "backup-verified").touch()
else: raise AssertionError("Unexpected command")
''')
        (self.bin / "sudo").chmod(0o700)
        self.configure()
        self.addCleanup(lambda: print("HELPER_BACKUP_HOME=" + str(self.home)))

    def configure(self, **settings):
        (self.home / "fake.json").write_text(json.dumps(settings))

    def run_helper(self, *args):
        result = subprocess.run(["/bin/bash", str(ROOT / "welfare/add-provider.sh"), *args],
                                input=KEY + "\n", text=True, capture_output=True, env=self.env, timeout=10)
        self.assertNotIn(KEY, result.stdout + result.stderr)
        calls = [json.loads(line) for line in (self.home / "calls.jsonl").read_text().splitlines()]
        self.assertNotIn(KEY, json.dumps(calls))
        return result, calls

    def test_create_uses_stdin_verified_unique_backup_no_env_evaluation(self):
        marker = self.home / "must-not-exist"
        (self.runtime / "providers.env").write_text('DANGER="$(touch %s)"\n' % marker)
        result, calls = self.run_helper("--create-only", "fake-site", "https://synthetic.invalid/v1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker.exists())
        self.assertTrue((self.home / "created").exists())
        self.assertTrue(any(call[0] == "gzip" for call in calls))
        self.assertEqual(sum(call[:3] == ["docker", "exec", "-i"] for call in calls), 1)
        again, calls = self.run_helper("--create-only", "fake-site", "https://synthetic.invalid/v1")
        self.assertNotEqual(again.returncode, 0)
        self.assertEqual(sum(call[:3] == ["docker", "exec", "-i"] for call in calls), 1)

    def test_query_permission_timeout_and_wrong_exit_are_not_absence(self):
        for rc, message in ((1, "permission denied " + KEY), (127, "no provider"), (124, "timeout")):
            self.configure(query_rc=rc, query_message=message)
            result, calls = self.run_helper("--create-only", "fake-site", "https://synthetic.invalid/v1")
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(all(call[0] == "docker" for call in calls))
        self.assertFalse((self.home / "created").exists())

    def test_backup_failure_and_write_failure_do_not_leak_or_retry(self):
        self.configure(backup_fail=True)
        result, calls = self.run_helper("--create-only", "fake-site", "https://synthetic.invalid/v1")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(call[:3] == ["docker", "exec", "-i"] for call in calls))
        self.configure(write_rc=1, write_message=KEY)
        result, calls = self.run_helper("--create-only", "fake-site", "https://synthetic.invalid/v1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(sum(call[:3] == ["docker", "exec", "-i"] for call in calls), 1)
        self.assertEqual(len(list(self.home.glob("backup-*.tar.gz"))), 2)

    def test_explicit_runtime_is_used_in_legacy_list_without_real_commands(self):
        envfile = self.runtime / "providers.env"
        envfile.write_text('AGENTROUTER_API_KEY="' + KEY + '"\n')
        envfile.chmod(0o600)
        (self.bin / "stat").symlink_to("/usr/bin/stat")
        for name in ("grep", "cut", "tr"):
            (self.bin / name).symlink_to("/usr/bin/" + name)
        self.configure(query_rc=1, query_message="permission denied")
        result, calls = self.run_helper("--list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("未知", result.stdout)
        self.assertFalse((self.home / "us-ops").exists())
        self.assertTrue(all(call[:4] == ["docker", "exec", "magpie-us", "magpie"] for call in calls))


if __name__ == "__main__":
    unittest.main(verbosity=2)
