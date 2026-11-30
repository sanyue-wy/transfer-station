"""Execute only marked runbook Python/isolated status snippets on synthetic files.

No remote, service, sudo, Docker or management operation is invoked. Retain every
synthetic backup and isolated added file; deliberately no temporary-tree cleanup.
"""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNBOOK = ROOT / "生产手动发布与验收清单.md"
CODE = ("add-provider.sh", "build-routes.sh", "README.md", "failover_drill.md",
        "ui/server.py", "ui/magpie_admin.py", "ui/index.html", "ui/welfare-ui.service")
RUNTIME = {
    "providers.env": b'SYNTHETIC_API_KEY="offline-only-not-real"\n',
    "console_meta.json": b'{"magpie_admin_writes":{"intents":{"provider:synthetic":{"state":"unknown"}}}}\n',
    "managed_keys.json": b'{"ids":["synthetic-owned-id"]}\n',
    "ui.token": b"synthetic-ui-token\n",
    "checkin.template.json": b'{"enabled":false}\n',
    "models_discovered.txt": b"synthetic/model-a\n",
    "last_probe.json": b'{"checks":[]}\n',
}


def fingerprint(path):
    info = path.stat()
    return path.read_bytes(), info.st_mtime_ns, stat.S_IMODE(info.st_mode)


@unittest.skipUnless(sys.platform == "linux", "Private POSIX manual snippets; no Windows execution")
class RunbookTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="welfare-runbook-retained-"))
        self.base = self.home / "us-ops/welfare"
        for p in (self.home / "us-ops", self.base, self.base / "ui", self.home / "us-backups"):
            p.mkdir(mode=0o700)
        self.backup = self.home / "us-backups/manual-synthetic"
        self.backup.mkdir(mode=0o700)
        self.write(self.backup / "service-before.txt", b"ACTIVE_BEFORE=no\nENABLED_BEFORE=no\n")
        self.env = {"HOME": str(self.home), "USERPROFILE": str(self.home),
                    "BASE": str(self.base), "BACKUP": str(self.backup), "RESTORE_SCOPE": "code",
                    "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.text = RUNBOOK.read_text()
        self.addCleanup(lambda: print("RUNBOOK_BACKUP_HOME=" + str(self.home)))

    @staticmethod
    def write(path, data, mode=0o600):
        path.write_bytes(data)
        path.chmod(mode)

    def snippet(self, marker):
        matches = [code for code in re.findall(r"<<'PY'\n(.*?)^PY$", self.text, re.M | re.S) if marker in code]
        self.assertEqual(len(matches), 1, marker)
        return matches[0]

    def run_snippet(self, marker):
        # Match the documented shell's umask without executing any other block.
        return subprocess.run([sys.executable, "-I", "-B", "-c", "import os; os.umask(0o077)\n" + self.snippet(marker)],
                              env=self.env, cwd="/", capture_output=True, text=True, timeout=15)

    def seed(self, adapter):
        for name in CODE:
            if name == "ui/magpie_admin.py" and not adapter:
                continue
            data = ("old " + name + "\n").encode()
            if name.endswith(".sh"):
                data = b"#!/bin/bash\nexit 0\n"
            if name == "ui/server.py":
                data = (b"import magpie_admin\n" if adapter else b"") + b"BASELINE = 'old'\n"
            if name == "ui/magpie_admin.py":
                data = b"BASELINE = 'old-adapter'\n"
            self.write(self.base / name, data, 0o700 if name.endswith(".sh") else 0o600)
        for name, data in RUNTIME.items():
            self.write(self.base / name, data)
        for p in self.base.rglob("*"):
            if p.is_file():
                os.utime(p, ns=(1700000000123456789, 1700000000123456789))
        self.runtime_before = {name: fingerprint(self.base / name) for name in RUNTIME}
        self.code_before = {name: fingerprint(self.base / name) for name in CODE if (self.base / name).exists()}

    def rollback_baseline(self, adapter):
        self.seed(adapter)
        result = self.run_snippet("BASELINE_MANIFEST_BACKUP")
        self.assertEqual(result.returncode, 0, result.stderr)
        baseline = json.loads((self.backup / "baseline-code.json").read_text())
        self.assertEqual(baseline["codeFiles"], list(self.code_before))
        self.assertEqual(baseline["addedByRelease"], [] if adapter else ["ui/magpie_admin.py"])
        backup_before = {p.name: fingerprint(p) for p in self.backup.iterdir() if p.is_file()}
        for name in CODE:
            data = b"NEW_RELEASE = 'installed'\n" if name.endswith(".py") else b"new release code\n"
            self.write(self.base / name, data, 0o700 if name.endswith(".sh") else 0o600)
        added = fingerprint(self.base / "ui/magpie_admin.py")
        result = self.run_snippet("BASELINE_MANIFEST_RESTORE")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, expected in self.code_before.items():
            self.assertEqual(fingerprint(self.base / name), expected)
        self.assertEqual({name: fingerprint(self.base / name) for name in RUNTIME}, self.runtime_before)
        self.assertEqual({name: fingerprint(self.backup / name) for name in backup_before}, backup_before)
        isolated = list(self.backup.glob("rollback-added-*/ui/magpie_admin.py"))
        if adapter:
            self.assertEqual(isolated, [])
        else:
            self.assertFalse((self.base / "ui/magpie_admin.py").exists())
            self.assertEqual(len(isolated), 1)
            self.assertEqual(fingerprint(isolated[0]), added)
            self.assertEqual(stat.S_IMODE(isolated[0].parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(isolated[0].parent.parent.stat().st_mode), 0o700)
        result = self.run_snippet("BASELINE_MANIFEST_COMPILE")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("OLD_BASELINE_COMPILE_IMPORT=PASS files=" + str(len(self.code_before)), result.stdout)
        self.assertEqual({name: fingerprint(self.base / name) for name in RUNTIME}, self.runtime_before)
        for name, expected in backup_before.items():
            self.assertEqual(fingerprint(self.backup / name), expected)
        self.assertTrue((self.backup / "full.tar.gz").is_file())

    def test_real_snippets_restore_seven_file_baseline_and_retain_added_module(self):
        self.rollback_baseline(False)

    def test_real_snippets_restore_eight_file_baseline_with_old_adapter(self):
        self.rollback_baseline(True)

    def test_unsupported_old_baseline_is_blocked_before_install(self):
        self.seed(False)
        (self.base / "build-routes.sh").rename(self.home / "synthetic-missing-code")
        before = {p.relative_to(self.base).as_posix(): fingerprint(p) for p in self.base.rglob("*") if p.is_file()}
        result = self.run_snippet("BASELINE_MANIFEST_BACKUP")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsupported old code baseline", result.stderr)
        self.assertFalse((self.backup / "baseline-code.json").exists())
        self.assertEqual({p.relative_to(self.base).as_posix(): fingerprint(p) for p in self.base.rglob("*") if p.is_file()}, before)
        self.assertEqual({name: fingerprint(self.base / name) for name in RUNTIME}, self.runtime_before)

    def test_self_check_subshell_preserves_failure_code_and_outer_shell(self):
        blocks = [b for b in re.findall(r"^```bash\n(.*?)^```", self.text, re.M | re.S) if "TEST_RC=0" in b]
        self.assertEqual(len(blocks), 1)
        for status in (0, 37):
            with self.subTest(status=status):
                # Replace only the expensive unittest invocation with a synthetic
                # fixed exit; execute the actual surrounding status/redirect block.
                block, count = re.subn(r" python3 -B -m unittest discover [^\n]+",
                    lambda match: " /usr/bin/python3 -I -B -c 'raise SystemExit(" + str(status) + ")' \\", blocks[0])
                self.assertEqual(count, 1)
                result = subprocess.run(["/bin/bash", "-c", block +
                    '\nblock_rc=$?\nprintf "OUTER_ALIVE rc=%s\\n" "$block_rc"\nexit "$block_rc"\n'],
                    env=self.env, cwd="/", capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertIn("TEST_EXIT=" + str(status), result.stdout)
                self.assertIn("OUTER_ALIVE rc=" + str(status), result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
