"""Offline smoke tests for the same subprocess, stdin and job-file path as the app."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest


JOB_ID = "12345678-abcd-abcd-abcd-123456789abc"
DRIVER = """
from pathlib import Path
import sys
import broker

broker.ROOT = Path(sys.argv.pop(1))
broker.AGENT_TIMEOUT_SECONDS = float(sys.argv.pop(1))
broker.CLI["codex"] = broker.ROOT / "fake-codex"
broker.main()
"""


class BrokerProcess(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "workspace").mkdir()
        self.job = self.root / "jobs" / (JOB_ID + ".json")

    def start_broker(self, fixture, timeout=290):
        cli = self.root / "fake-codex"
        cli.write_text("#!/bin/sh\nset -eu\n" + fixture, encoding="utf-8")
        cli.chmod(0o700)
        return subprocess.Popen(
            [sys.executable, "-c", DRIVER, str(self.root), str(timeout), JOB_ID, "codex", "fixture-session"],
            cwd=Path(__file__).resolve().parent,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        )

    def record(self):
        return json.loads(self.job.read_text(encoding="utf-8"))

    def test_running_then_done_via_real_stdin_and_job_file(self):
        fixture = """
request=$(cat)
test "$request" = "合成问题"
test "$*" != "${*#*resume}"
test "$*" != "${*#*fixture-session}"
while [ ! -f go ]; do sleep 0.02; done
printf '%s\\n' '{"type":"thread.started","thread_id":"fixture-session"}' \\
  '{"type":"item.completed","item":{"type":"agent_message","text":"合成答复"}}' \\
  '{"type":"turn.completed"}'
"""
        with self.start_broker(fixture) as child:
            try:
                child.stdin.write("合成问题".encode("utf-8"))
                child.stdin.close()
                deadline = time.monotonic() + 10
                while not self.job.exists() and child.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                running = self.record()
                self.assertEqual((running["state"], running["answer"]), ("running", ""))
                (self.root / "workspace" / "go").touch()
                self.assertEqual(child.wait(timeout=10), 0)
            finally:
                # Release the fixture even if assertions fail.
                (self.root / "workspace" / "go").touch()
                if child.poll() is None:
                    child.kill()
        done = self.record()
        self.assertEqual((done["state"], done["session"], done["answer"]),
                         ("done", "fixture-session", "合成答复"))
        self.assertNotIn("合成问题", self.job.read_text(encoding="utf-8"))

    def test_nonzero_exit_overrides_success_looking_stdout(self):
        fixture = """
cat >/dev/null
printf '%s\\n' '{"type":"item.completed","item":{"type":"agent_message","text":"不应播报"}}' \\
  '{"type":"turn.completed"}'
printf '%s\\n' 'HTTP 429 Too Many Requests' >&2
exit 3
"""
        with self.start_broker(fixture) as child:
            try:
                child.communicate("合成问题".encode("utf-8"), timeout=10)
                self.assertEqual(child.returncode, 0)
            finally:
                if child.poll() is None:
                    child.kill()
        failed = self.record()
        self.assertEqual((failed["state"], failed["session"], failed["answer"]),
                         ("failed", "fixture-session", ""))
        self.assertIn("用量", failed["error"])

    def test_timeout_stops_children_before_recording_failure(self):
        fixture = """
cat >/dev/null
(sleep 1; touch descendant-survived) &
touch started
wait
"""
        with self.start_broker(fixture, timeout=0.35) as child:
            try:
                child.communicate("合成问题".encode("utf-8"), timeout=10)
                self.assertEqual(child.returncode, 0)
            finally:
                if child.poll() is None:
                    child.kill()

        self.assertTrue((self.root / "workspace" / "started").exists())
        failed = self.record()
        self.assertEqual((failed["state"], failed["answer"]), ("failed", ""))
        self.assertIn("超过等待时间", failed["error"])
        time.sleep(1.1)
        self.assertFalse((self.root / "workspace" / "descendant-survived").exists())
