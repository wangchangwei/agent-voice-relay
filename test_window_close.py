"""Offline acceptance tests for the window-close announcement rule."""
import shutil
import subprocess
import tempfile
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent

HARNESS = r'''
import Foundation

func emit(_ name: String, _ active: Bool, _ unsent: Bool, _ outstanding: Bool) {
    let text = WindowCloseRules.announcement(
        active: active,
        hasUnsentSentence: unsent,
        hasOutstandingWork: outstanding)
    print("\(name)\t\(text ?? "NONE")")
}

emit("plain", true, false, false)
emit("unsent", true, true, false)
emit("outstanding", true, false, true)
emit("inactive", false, true, true)
'''


class WindowCloseAnnouncement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        swiftc = shutil.which("swiftc")
        if not swiftc:
            raise unittest.SkipTest("swiftc is not available")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        harness = Path(temp.name) / "main.swift"
        harness.write_text(HARNESS, encoding="utf-8")
        binary = Path(temp.name) / "window-close-rules"
        try:
            subprocess.run(
                [swiftc, str(ROOT / "WindowCloseRules.swift"), str(harness), "-o", str(binary)],
                check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as error:
            raise AssertionError(error.stderr) from error
        output = subprocess.run([str(binary)], check=True, capture_output=True,
                                text=True).stdout
        cls.announcements = dict(line.split("\t", 1) for line in output.splitlines())

    def test_acceptance_1_active_close_explains_end_and_how_to_continue(self):
        text = self.announcements["plain"]
        self.assertIn("通话已结束", text)
        self.assertIn("重新打开窗口", text)
        self.assertIn("开始通话", text)

    def test_acceptance_2_active_close_says_unsubmitted_sentence_was_not_sent(self):
        self.assertIn("刚才这句还没发出去", self.announcements["unsent"])

    def test_acceptance_3_active_close_explains_how_to_hear_outstanding_work(self):
        text = self.announcements["outstanding"]
        self.assertIn("还有任务在处理或结果待播", text)
        self.assertIn("恢复后台播报", text)

    def test_acceptance_4_inactive_close_has_no_announcement(self):
        self.assertEqual(self.announcements["inactive"], "NONE")


if __name__ == "__main__":
    unittest.main()
