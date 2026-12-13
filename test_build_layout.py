"""Verify package layout without invoking the macOS compiler or opening an app."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class BuildLayout(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "checkout"
        self.source.mkdir()
        source = Path(__file__).resolve().parent
        for name in ("build.sh", "Info.plist", "broker.py", "test_broker.py"):
            shutil.copyfile(source / name, self.source / name)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        fixtures = {
            "xcrun": """#!/bin/sh
set -eu
while [ "$1" != "-o" ]; do shift; done
shift
printf '%s\\n' '#!/bin/sh' 'test "$1" = "--test-relay"' >"$1"
chmod +x "$1"
""",
            "codesign": "#!/bin/sh\nexit 0\n",
        }
        for name, content in fixtures.items():
            executable = bin_dir / name
            executable.write_text(content)
            executable.chmod(0o700)
        self.env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "RELAY_PYTHON_BIN": sys.executable}

    def build(self, *flags):
        return subprocess.run(["sh", "build.sh", *flags], cwd=self.source,
                              env=self.env, capture_output=True, text=True, timeout=15)

    def test_beta_is_parallel_to_stable(self):
        stable = self.source / "Agent 语音转接.app"
        stable.mkdir()
        sentinel = stable / "keep"
        sentinel.write_text("stable")
        result = self.build("--beta")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sentinel.read_text(), "stable")
        root = self.source / ".relay-beta"
        beta = root / "Agent 语音转接 Beta.app"
        with (beta / "Contents" / "Info.plist").open("rb") as f:
            info = plistlib.load(f)
        self.assertTrue(info["CFBundleIdentifier"].endswith(".beta"))
        self.assertNotEqual(info["CFBundleIdentifier"], "local.agentrelay.wayne")
        self.assertEqual((root / "broker.py").read_bytes(), (self.source / "broker.py").read_bytes())
        self.assertTrue((root / "workspace").is_dir())
        self.assertFalse((self.source / "workspace").exists())
        self.assertFalse((root / "models").exists())
        self.assertNotEqual(self.build("--beta").returncode, 0)
        self.assertTrue(beta.is_dir())

    def test_default_keeps_original_bundle_identity(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        with (self.source / "Agent 语音转接.app" / "Contents" / "Info.plist").open("rb") as f:
            info = plistlib.load(f)
        self.assertEqual(info["CFBundleIdentifier"], "local.agentrelay.wayne")
        self.assertFalse((self.source / ".relay-beta").exists())

    def test_failed_build_does_not_leave_a_beta_runtime(self):
        (self.root / "bin" / "codesign").write_text("#!/bin/sh\nexit 7\n")
        self.assertEqual(self.build("--beta").returncode, 7)
        self.assertFalse((self.source / ".relay-beta").exists())
        self.assertEqual(list(self.source.glob(".build.*")), [])
