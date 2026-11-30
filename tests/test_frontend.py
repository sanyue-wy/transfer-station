"""Frontend source and real root handler + Node vm; no external dependencies."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import test_gateway as gateway

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "welfare/ui/index.html"


class FrontendTests(unittest.TestCase):
    def test_six_views_original_theme_values_no_obsolete_calls_or_dependencies(self):
        text = INDEX.read_text()
        self.assertEqual(re.findall(r'<section class="view" id="view-([^"]+)"', text),
                         ["overview", "sites", "routes", "probe", "keys", "security"])
        for block in (
            "--bg:#eef8f7; --bg2:#e1f2f0; --panel:#ffffff; --panel2:#f5fcfb; --ink:#0c2a2c;",
            "--muted:#5a7b7d; --line:#cfe9e6; --accent:#0f9e99; --accent2:#18b7b0; --accent-ink:#ffffff;",
            "--ok:#12805c; --warn:#a86500; --bad:#b3261e; --info:#2563a8;",
            "--bg:#05171a; --bg2:#071f23; --panel:#0a2428; --panel2:#0e2d31; --ink:#e6fbf8;",
            "--muted:#8fb3b3; --line:#173f43; --accent:#2fe3d0; --accent2:#22c3bd; --accent-ink:#04211f;",
            "--ok:#5ee0a8; --warn:#f3b45b; --bad:#ff8b80; --info:#8cc2ff;",
        ):
            self.assertIn(block, text)
        self.assertIn('const TOKEN = "__TOKEN__";', text)
        self.assertNotRegex(text, r"(?i)checkin|签到|<script[^>]+src=")
        self.assertNotIn("sessionStorage", text)
        self.assertNotIn("console.log", text)
        self.assertIn("YOUR_GATEWAY_KEY", text)
        self.assertIn("不转发网关 3425", text)
        self.assertIn('const SECRET_TYPE = "pass" + "word";', text)
        self.assertIn('body.apiKey = ""', text)

    def test_real_root_handler_substitutes_token_and_serves_six_views(self):
        fixture = gateway.GatewayTests("test_auth_home_and_host")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        code, page = fixture.request("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn('const TOKEN = "' + fixture.s.TOKEN + '";', page)
        self.assertNotIn("__TOKEN__", page)
        self.assertEqual(page.count('class="view"'), 6)
        self.assertIn('id="view-keys"', page)
        self.assertNotIn("/api/checkin", page)
        self.assertEqual(fixture.request("GET", "/", auth=False)[0], 401)
        fixture.process_mock.assert_not_called()

    def test_native_node_vm_one_time_secret_and_frontend_behavior(self):
        node = shutil.which("node")
        if node is None and Path("/usr/local/bin/node").is_file():
            node = "/usr/local/bin/node"
        self.assertIsNotNone(node, "Node must already exist; do not install dependencies")
        with tempfile.TemporaryDirectory(prefix="welfare-frontend-vm-") as home:
            env = {"HOME": home, "USERPROFILE": home, "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
            result = subprocess.run([node, str(ROOT / "tests/frontend_vm.js"), str(INDEX)],
                                    env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("VM_CASES=7 PASS", result.stdout)
        self.assertEqual(len(re.findall(r"^PASS ", result.stdout, re.M)), 7)
        self.assertEqual(result.stderr, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
