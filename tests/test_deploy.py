"""Pure-local deployment acceptance. All synthetic backups are RETAINED in /tmp.

No SSH/SCP, real service/CLI, supplier request, package install or backup deletion.
Fault injection changes only disposable source copies, never production flags.
"""
import hashlib
import json
import os
from pathlib import Path
try:
    import pwd
except ImportError:  # Windows only performs static launcher review.
    pwd = None
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import time
import unittest


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "deploy-welfare.sh"
CODE = ("add-provider.sh", "build-routes.sh", "README.md", "failover_drill.md",
        "ui/server.py", "ui/magpie_admin.py", "ui/index.html", "ui/welfare-ui.service")
RUNTIME = {
    "providers.env": b'SYNTHETIC_API_KEY="offline-preserve-not-real"\n',
    "console_meta.json": b'{"legacy_checkin":{"unknown":true}}\n',
    "managed_keys.json": b'{"ids":["synthetic-owned-id"]}\n',
    "ui.token": b"offline-preserve-ui-token\n",
    "checkin.template.json": b'{"sites":{"legacy":{"enabled":false}}}\n',
    "models_discovered.txt": b"synthetic/model-a\n",
    "last_probe.json": b'{"data":{"checks":[]}}\n',
}
TRAPS = ("ssh", "scp", "systemctl", "sudo", "docker", "magpie")


def fingerprint(path):
    info = path.stat()
    return (path.read_bytes(), info.st_mtime_ns, stat.S_IMODE(info.st_mode))


def port_free():
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", 3439))
            return True
        except OSError:
            return False


@unittest.skipUnless(sys.platform == "linux", "Linux-only isolated deployment; Windows is static-only")
class DeployTests(unittest.TestCase):
    def setUp(self):
        # Exactly an explicit one-off mktemp HOME, not real HOME or a repo directory.
        self.home = Path(subprocess.check_output(["/usr/bin/mktemp", "-d"], text=True,
                         env={"PATH": "/usr/bin:/bin", "TMPDIR": "/tmp"}).strip())
        self.target = self.home / "us-ops/welfare"
        self.backups = self.home / "us-backups"
        self.traps = self.home / "outer-traps"
        self.traps.mkdir(mode=0o700)
        for name in TRAPS:
            path = self.traps / name
            path.write_text("#!/bin/bash\nprintf 'UNEXPECTED_OUTER_COMMAND\\n' >&2\nexit 98\n")
            path.chmod(0o700)
        self.env = {"HOME": str(self.home), "PATH": str(self.traps), "LANG": "C.UTF-8"}
        # Deliberately NO TemporaryDirectory/rmtree cleanup: no backup may be removed.

    def seed(self, legacy=True):
        for path in (self.home / "us-ops", self.target, self.target / "ui"):
            path.mkdir(mode=0o700, exist_ok=True)
        for name, value in RUNTIME.items():
            path = self.target / name
            path.write_bytes(value)
            path.chmod(0o600)
            os.utime(path, ns=(1700000000123456789, 1700000000123456789))
        (self.target / "ui/server.py").write_text("# synthetic old code\n")
        (self.target / "ui/server.py").chmod(0o600)
        if legacy:
            for name in ("ui/checkin_manager.py", "checkin_state.json"):
                path = self.target / name
                path.write_bytes(("synthetic old " + name + "\n").encode())
                path.chmod(0o600)
                os.utime(path, ns=(1700000000123456789, 1700000000123456789))
        self.before = self.runtime_snapshot()

    def runtime_snapshot(self):
        return {name: fingerprint(self.target / name) if (self.target / name).exists() else None
                for name in RUNTIME}

    def source_copy(self):
        source = self.home / "source"
        (source / "welfare/ui").mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(ENTRY, source / ENTRY.name)
        for name in CODE:
            shutil.copyfile(ROOT / "welfare" / name, source / "welfare" / name)
        return source

    def change(self, path, old, new):
        value = path.read_text()
        self.assertIn(old, value)
        path.write_text(value.replace(old, new))

    def deploy(self, source=ROOT, args=("--local-target",), env=None, timeout=45):
        return subprocess.run(["/bin/bash", str(source / ENTRY.name), *args], cwd="/",
                              env=self.env if env is None else env, text=True,
                              capture_output=True, timeout=timeout, check=False)

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-3000:])
        self.assertIn("API_VERIFY_OK scope=LOCAL_STUB port=3439", result.stdout)
        self.assertIn("LOCAL_DEPLOY_SIM=PARTIAL", result.stdout)
        self.assertIn("REMOTE_WRITE=BLOCKED/NOT_RUN", result.stdout)
        self.assertIn("PROD_ADAPTER=BLOCKED", result.stdout)
        self.assertIn("RUNTIME_BYTES_MTIME_MODE=UNCHANGED", result.stdout)
        self.assertRegex(result.stdout, r"SYSTEMD_STATIC=(PASS|SKIP)")
        self.assertNotRegex(result.stdout, r"(?m)^VERIFY_OK\s*$")
        self.assertNotIn("UNEXPECTED_OUTER_COMMAND", result.stdout + result.stderr)
        self.assert_cleaned(result)

    def assert_failed(self, result, marker=None):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("API_VERIFY_OK", result.stdout)
        self.assertNotIn("LOCAL_STUB_API=PASS", result.stdout)
        self.assertNotRegex(result.stdout, r"(?m)^VERIFY_OK\s*$")
        if marker:
            self.assertIn(marker, result.stdout + result.stderr)
        if hasattr(self, "before"):
            self.assertEqual(self.before, self.runtime_snapshot())
        self.assert_cleaned(result)

    def assert_cleaned(self, result):
        for value in re.findall(r"LOCAL_CHILD_PID=(\d+)", result.stdout):
            self.assertFalse(Path("/proc", value).exists(), "owned child left alive")
        if (self.home / "tmp").exists():
            for path in (self.home / "tmp").glob("welfare-deploy-*"):
                self.assertFalse(list(path.glob("health-header-*")))
                self.assertFalse(list(path.glob("health-response-*")))
                self.assertFalse((path / "health-child.log").exists())
                self.assertFalse((path / "health-runtime/ui.token").exists())

    def assert_backup(self, backup):
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(backup.parent.stat().st_mode), 0o700)
        with tarfile.open(backup, "r:gz") as archive:
            names = archive.getnames()
            self.assertEqual(len(names), len(set(names)))
            for name, expected in RUNTIME.items():
                item = archive.getmember("welfare/" + name)
                self.assertTrue(item.isfile())
                self.assertEqual(item.mode, 0o600)
                self.assertEqual(archive.extractfile(item).read(), expected)
            self.assertTrue(all(not item.issym() and not item.islnk() for item in archive.getmembers()))

    def test_seven_deploys_keep_all_seven_full_backups_and_runtime(self):
        self.assertTrue(port_free(), "3439 busy: stop rather than kill/reuse another listener")
        self.seed()
        old = {name: fingerprint(self.target / name)
               for name in ("ui/checkin_manager.py", "checkin_state.json")}
        hashes = {}
        outputs = []
        for index in range(1, 8):
            result = self.deploy()
            self.assert_success(result)
            outputs.append(result.stdout)
            self.assertEqual(self.before, self.runtime_snapshot())
            backups = sorted(self.backups.glob("welfare-predeploy-*.tar.gz"))
            self.assertEqual(len(backups), index)
            for backup in backups:
                self.assert_backup(backup)
                value = hashlib.sha256(backup.read_bytes()).hexdigest()
                self.assertEqual(hashes.get(backup, value), value, "an old backup changed")
                hashes[backup] = value
            if index > 5:
                self.assertIn("BACKUP_RETENTION_BLOCKED count=" + str(index) + " kept=ALL", result.stdout)
                self.assertIn("BACKUP_RETENTION=BLOCKED", result.stdout)
            else:
                self.assertIn("BACKUP_RETENTION=NOT_NEEDED", result.stdout)
            self.assertEqual(len(list(self.backups.glob("legacy-checkin-*"))), 1)
        self.assertEqual(len(set(hashes)), 7)
        archive = next(self.backups.glob("legacy-checkin-*"))
        for name, expected in old.items():
            self.assertFalse((self.target / name).exists())
            self.assertEqual(fingerprint(archive / name), expected)
        self.assertIn("LEGACY_CHECKIN=ARCHIVED", outputs[0])
        self.assertTrue(all("LEGACY_CHECKIN=SKIP already_absent" in value for value in outputs[1:]))
        for name in CODE:
            path = self.target / name
            self.assertEqual(path.read_bytes(), (ROOT / "welfare" / name).read_bytes())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if name.endswith(".sh") else 0o600)
        for path in (self.home, self.target, self.target / "ui", self.backups, archive):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        self.assertTrue(list((self.target / "ui/__pycache__").glob("server.*.pyc")))
        self.assertTrue(port_free())
        print("SEVEN_DEPLOYS=7 BACKUPS_RETAINED=7 BACKUP_RETENTION=BLOCKED HOME=" + str(self.home), flush=True)
        print("DEPLOYED_API_SERVER=" + str(self.target / "ui/server.py"), flush=True)

    def test_default_pull_real_and_retired_options_fail_closed(self):
        for args in ((), ("pull",), ("--pull",), ("--remote",)):
            with self.subTest(args=args):
                result = self.deploy(args=args)
                self.assertEqual(result.returncode, 78)
                self.assert_failed(result, "REMOTE_WRITE_BLOCKED")
        for args in (("env",), ("meta",), ("FORCE=1",), ("nopause",), ("--unknown",),
                     ("--local-target", "env"), ("--local-target", "--local-target")):
            self.assert_failed(self.deploy(args=args), "ARGUMENT_BLOCKED")
        for key in ("FORCE", "WITH_ENV", "WITH_META"):
            self.assert_failed(self.deploy(env={**self.env, key: ""}), "ARGUMENT_BLOCKED")
        self.assertFalse(self.backups.exists())

    def test_real_home_dangerous_paths_and_env_escape_are_rejected(self):
        for home in (pwd.getpwuid(os.getuid()).pw_dir, "/", "/tmp", str(ROOT)):
            self.assert_failed(self.deploy(env={**self.env, "HOME": home}), "ISOLATED_MKTEMP_HOME_REQUIRED")
        for key in ("WELFARE_DIR", "TMPDIR", "TMP", "TEMP", "USERPROFILE", "XDG_CONFIG_HOME",
                    "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
            with self.subTest(key=key):
                self.assert_failed(self.deploy(env={**self.env, key: "/tmp/outside"}), "ENV_PATH_ESCAPE_BLOCKED")
        self.assertFalse(self.backups.exists())

    def test_symlink_and_hardlink_escape_are_rejected_before_backup(self):
        self.seed(legacy=False)
        outside = self.home / "outside"
        outside.write_bytes(b"synthetic outside sentinel")
        expected = fingerprint(outside)
        path = self.target / "providers.env"
        path.unlink()  # only a synthetic credential, never a backup
        path.symlink_to(outside)
        del self.before
        self.assert_failed(self.deploy(), "SYMLINK_BLOCKED")
        self.assertEqual(fingerprint(outside), expected)
        self.assertFalse(self.backups.exists())
        path.unlink()
        os.link(outside, path)
        self.assert_failed(self.deploy(), "HARDLINK_BLOCKED")
        self.assertFalse(self.backups.exists())

    def test_symlink_directory_and_fake_home_alias_rejected(self):
        alias = self.home / "alias"
        alias.symlink_to(self.home, target_is_directory=True)
        self.assert_failed(self.deploy(env={**self.env, "HOME": str(alias)}), "ISOLATED_MKTEMP_HOME_REQUIRED")
        outside = self.home / "outside"
        outside.mkdir(mode=0o700)
        (self.home / "us-ops").symlink_to(outside, target_is_directory=True)
        self.assert_failed(self.deploy(), "SYMLINK_BLOCKED")
        self.assertEqual(list(outside.iterdir()), [])

    def test_backup_failure_is_nonzero_and_partial_archive_is_retained(self):
        self.seed()
        source = self.source_copy()
        self.change(source / ENTRY.name,
                    '            archive.add(str(TARGET), arcname="welfare", recursive=True)',
                    '            raise OSError("synthetic backup failure")')
        result = self.deploy(source)
        self.assert_failed(result, "stage=BACKUP code=OSError")
        self.assertEqual(len(list(self.backups.glob("welfare-predeploy-*.tar.gz"))), 1)
        self.assertFalse(list(self.backups.glob("legacy-checkin-*")))
        self.assertEqual((self.target / "ui/server.py").read_text(), "# synthetic old code\n")

    def test_backup_verification_failure_prevents_copy_and_keeps_archive(self):
        self.seed()
        source = self.source_copy()
        self.change(source / ENTRY.name, '    require(snapshot(TARGET) == before, "BACKUP_SOURCE_CHANGED")',
                    '    raise DeployError("BACKUP_SOURCE_CHANGED")')
        self.assert_failed(self.deploy(source), "stage=BACKUP code=BACKUP_SOURCE_CHANGED")
        backups = list(self.backups.glob("welfare-predeploy-*.tar.gz"))
        self.assertEqual(len(backups), 1)
        self.assert_backup(backups[0])
        self.assertTrue((self.target / "ui/checkin_manager.py").exists())

    @unittest.skipIf(getattr(os, "geteuid", lambda: 0)() == 0, "permission-denial tests require non-root")
    def test_copy_denial_does_not_chmod_through_or_overwrite_runtime(self):
        self.seed(legacy=False)
        path = self.target / "add-provider.sh"
        path.write_text("# synthetic protected code\n")
        path.chmod(0o400)
        result = self.deploy()
        self.assert_failed(result, "COPY_FAILED")
        self.assertEqual(path.read_text(), "# synthetic protected code\n")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o400)
        self.assertEqual(len(list(self.backups.glob("welfare-predeploy-*.tar.gz"))), 1)

    @unittest.skipIf(getattr(os, "geteuid", lambda: 0)() == 0, "permission-denial tests require non-root")
    def test_archive_denial_stops_without_permission_workaround(self):
        self.seed()
        source = self.source_copy()
        # Model a denial precisely at rename, after a valid complete backup.
        self.change(source / ENTRY.name, '        src.rename(dest)',
                    '        raise PermissionError("synthetic archive denial")')
        self.assert_failed(self.deploy(source), "stage=LEGACY_ARCHIVE code=PermissionError")
        self.assertTrue((self.target / "ui/checkin_manager.py").exists())
        self.assertTrue((self.target / "checkin_state.json").exists())
        self.assertEqual(len(list(self.backups.glob("welfare-predeploy-*.tar.gz"))), 1)

    def test_shell_python_import_and_service_failures_never_report_api_success(self):
        self.seed(legacy=False)
        source = self.source_copy()
        original = {name: (source / "welfare" / name).read_text() for name in
                    ("add-provider.sh", "ui/server.py", "ui/welfare-ui.service")}
        for name, value, marker in (
            ("add-provider.sh", "if then\n", "SHELL_SYNTAX_FAILED"),
            ("ui/server.py", "def broken(:\n", "PY_COMPILE_FAILED"),
            ("ui/server.py", 'raise RuntimeError("synthetic import failure")\n', "IMPORT_FAILED"),
            ("ui/welfare-ui.service", "[Service]\nUnknown=value\n", "SERVICE_CONFIG_INVALID")):
            with self.subTest(marker=marker):
                for rel, text in original.items():
                    (source / "welfare" / rel).write_text(text)
                (source / "welfare" / name).write_text(value)
                result = self.deploy(source)
                self.assert_failed(result, marker)
        self.assertEqual(len(list(self.backups.glob("welfare-predeploy-*.tar.gz"))), 4)

    def test_non_200_health_cleans_credentials_and_only_owned_child(self):
        self.seed(legacy=False)
        source = self.source_copy()
        self.change(source / "welfare/ui/server.py", "self._json(200, build_state())",
                    "self._json(503, {\"error\": \"synthetic unavailable\"})")
        self.assert_failed(self.deploy(source), "API_HEALTH_NON_200")
        self.assertTrue(port_free())
        self.assertEqual(len(list(self.backups.glob("welfare-predeploy-*.tar.gz"))), 1)

    def test_port_conflict_fails_without_reusing_or_killing_foreign_listener(self):
        self.seed(legacy=False)
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", 3439))
            sock.listen(2)
            result = self.deploy()
            self.assert_failed(result, "PORT_3439_BUSY_OR_UNAVAILABLE")
            self.assertNotIn("LOCAL_CHILD_PID=", result.stdout)
            self.assertFalse(port_free())
            self.assertGreaterEqual(sock.fileno(), 0)
            sock.settimeout(0.05)
            with self.assertRaises(socket.timeout):
                sock.accept()  # no request was sent to this listener
        self.assertTrue(port_free())

    def test_own_listener_timeout_has_hard_limit_and_child_cleanup(self):
        self.seed(legacy=False)
        source = self.source_copy()
        self.change(source / "welfare/ui/server.py", 'if __name__ == "__main__":\n    main()',
                    'if __name__ == "__main__":\n    __import__("time").sleep(60)\n    main()')
        started = time.monotonic()
        self.assert_failed(self.deploy(source, timeout=25), "OWN_LISTENER_TIMEOUT")
        self.assertLess(time.monotonic() - started, 22)
        self.assertTrue(port_free())

    def test_private_exact_command_traps_and_runtime_mode_preservation(self):
        self.seed(legacy=False)
        (self.target / "providers.env").chmod(0o400)
        self.before = self.runtime_snapshot()
        result = self.deploy()
        self.assert_success(result)
        self.assertEqual(self.before, self.runtime_snapshot())
        scratch = next((self.home / "tmp").glob("welfare-deploy-*"))
        for name in TRAPS:
            path = scratch / "bin" / name
            self.assertFalse(path.is_symlink())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
            blocked = subprocess.run([str(path), "unexpected", "arguments"], capture_output=True,
                                     env={"PATH": str(scratch / "bin")}, text=True, timeout=3)
            self.assertEqual(blocked.returncode, 97)
            self.assertIn("LOCAL_COMMAND_BLOCKED " + name, blocked.stderr)

    def test_health_token_is_file_only_and_private_never_argv_or_output(self):
        self.seed(legacy=False)
        source = self.source_copy()
        self.change(source / "welfare/ui/server.py", "self._json(200, build_state())",
                    'time_to_wait = __import__("time"); time_to_wait.sleep(2); self._json(200, build_state())')
        proc = subprocess.Popen(["/bin/bash", str(source / ENTRY.name), "--local-target"], cwd="/",
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        token = None
        try:
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and proc.poll() is None:
                headers = list((self.home / "tmp").glob("welfare-deploy-*/health-header-*"))
                if headers:
                    header = headers[0]
                    self.assertEqual(stat.S_IMODE(header.stat().st_mode), 0o600)
                    header_text = header.read_text()
                    children = Path("/proc/{}/task/{}/children".format(proc.pid, proc.pid)).read_text().split()
                    commands = [Path("/proc", child, "cmdline").read_bytes() for child in children
                                if Path("/proc", child, "cmdline").exists()]
                    if ": " in header_text and any(b"curl" in command for command in commands):
                        token = header_text.split(": ", 1)[1].strip()
                        self.assertTrue(all(token.encode() not in command for command in commands))
                        self.assertTrue(all(b"X-Welfare-Token:" not in command for command in commands))
                        break
                time.sleep(0.02)
            self.assertIsNotNone(token, "header-file observation timed out")
            stdout, stderr = proc.communicate(timeout=15)
            result = subprocess.CompletedProcess([], proc.returncode, stdout, stderr)
            self.assert_success(result)
            self.assertNotIn(token, stdout + stderr)
            self.assertNotIn(RUNTIME["ui.token"].decode().strip(), stdout + stderr)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)

    def test_same_second_backups_are_unique_without_renaming_old_archives(self):
        self.seed(legacy=False)
        source = self.source_copy()
        self.change(source / ENTRY.name,
                    'stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")',
                    'stamp = "20300101-000000"')
        self.assert_success(self.deploy(source))
        first = next(self.backups.glob("welfare-predeploy-*.tar.gz"))
        original = fingerprint(first)
        self.assert_success(self.deploy(source))
        backups = list(self.backups.glob("welfare-predeploy-20300101-000000-*.tar.gz"))
        self.assertEqual(len(backups), 2)
        self.assertEqual(fingerprint(first), original)
        self.assertTrue(all(path.name.endswith(".tar.gz") for path in backups))
        for path in backups:
            self.assert_backup(path)

    def test_systemd_missing_command_and_user_bus_are_explicit_skips(self):
        self.seed(legacy=False)
        source = self.source_copy()
        entry = source / ENTRY.name
        original = entry.read_text()
        self.change(entry, '        path = Path("/usr/bin") / name',
                    '        if name == "systemd-analyze":\n            continue\n        path = Path("/usr/bin") / name')
        result = self.deploy(source)
        self.assert_success(result)
        self.assertIn("SYSTEMD_STATIC=SKIP reason=systemd-analyze_unavailable config=PASS", result.stdout)
        entry.write_text(original)
        self.change(entry,
                    'result = run([str(BIN / "systemd-analyze"), "--user", "verify", str(path)], timeout=10)',
                    'result = subprocess.CompletedProcess([], 1, b"", b"Failed to connect to bus: No medium found")')
        result = self.deploy(source)
        self.assert_success(result)
        self.assertIn("SYSTEMD_STATIC=SKIP reason=no_isolated_user_bus config=PASS", result.stdout)
        self.assertEqual(len(list(self.backups.glob("welfare-predeploy-*.tar.gz"))), 2)

    def test_systemd_syntax_error_cannot_hide_behind_bus_skip(self):
        self.seed(legacy=False)
        source = self.source_copy()
        self.change(source / ENTRY.name,
                    'result = run([str(BIN / "systemd-analyze"), "--user", "verify", str(path)], timeout=10)',
                    'result = subprocess.CompletedProcess([], 1, b"", b"Unknown key: bad; Failed to connect to bus")')
        result = self.deploy(source)
        self.assert_failed(result, "SYSTEMD_VERIFY_FAILED")
        self.assertNotIn("SYSTEMD_STATIC=SKIP", result.stdout)
        self.assertEqual(len(list(self.backups.glob("welfare-predeploy-*.tar.gz"))), 1)

    def test_batch_files_are_thin_and_tunnel_only_static(self):
        deploy = (ROOT / "deploy-welfare.bat").read_text().lower()
        tunnel = (ROOT / "welfare-ui.bat").read_text().lower()
        self.assertIn("deploy-welfare.sh", deploy)
        self.assertIn("wsl", deploy)
        self.assertIn("bash.exe", deploy)
        self.assertNotRegex(deploy, r"(?m)^\s*(ssh|scp|sudo|docker|systemctl)\b")
        self.assertNotIn("with_env", deploy)
        self.assertNotIn("with_meta", deploy)
        self.assertIn("ssh -n -l 3431:127.0.0.1:3431 lightsailus", tunnel)
        for forbidden in ("server.py", "pkill", "taskkill", "systemctl", "scp ", "sudo", "docker"):
            self.assertNotIn(forbidden, tunnel)


if __name__ == "__main__":
    unittest.main(verbosity=2)
