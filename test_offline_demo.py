"""The explicit beta demo produces a fixed task result without calling an Agent."""
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import broker


class OfflineDemo(unittest.TestCase):
    def run_demo(self, directory_name):
        ident = "12345678-abcd-abcd-abcd-123456789abc"
        with TemporaryDirectory() as temp:
            root = Path(temp) / directory_name
            root.mkdir()
            with patch.object(broker, "ROOT", root), \
                 patch.object(broker.sys, "argv", ["broker.py", "--offline-demo", ident, "codex", "prior-live-session"]), \
                 patch.object(broker.sys, "stdin", StringIO("FIXTURE_PROMPT_NOT_IN_RESULT")), \
                 patch.object(broker, "run_agent", side_effect=AssertionError("demo started an Agent")) as run, \
                 patch.object(broker.time, "sleep") as wait:
                if directory_name != ".relay-beta":
                    with self.assertRaises(SystemExit):
                        broker.main()
                    self.assertEqual(list(root.iterdir()), [])
                    self.assertFalse(run.called)
                    return
                broker.main()
                self.assertTrue(wait.called, "demo needs time to hang up before it finishes")
                self.assertFalse(run.called)
            self.assertFalse((root / "jobs").exists())
            record = json.loads((root / "jobs-demo" / (ident + ".json")).read_text())
            self.assertEqual((record["state"], record["session"]), ("done", ""))
            self.assertIn("演示", record["answer"])
            self.assertNotIn("FIXTURE_PROMPT_NOT_IN_RESULT", record["answer"])

    def test_beta_writes_only_demo_record_without_launching_provider(self):
        self.run_demo(".relay-beta")

    def test_stable_directory_refuses_demo_flag(self):
        self.run_demo("stable")
