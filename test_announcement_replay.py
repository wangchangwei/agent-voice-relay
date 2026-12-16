"""Replay spoken announcement selection through the Swift app's selector."""
import shutil
import subprocess
import tempfile
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent

HARNESS = r'''
import Foundation

func emit(_ name: String, _ keys: [String], _ log: String) {
    guard let item = AnnouncementHistory.latest(spokenKeys: keys, log: log) else {
        print("\(name)\tNONE")
        return
    }
    print("\(name)\t\(item.state)\t\(item.eventKey)\t\(item.text)")
}

let failedAfterWaiting = [
    "2030-01-03T00:00:00Z\tdone\tdone\told-success\t更早的成功回复",
    "2030-01-02T00:00:00Z\tdone\twaiting\tjob-1:waiting:approval-1\t等待批准说明",
    "2030-01-01T00:00:00Z\tdone\tfailed\tjob-1\t刚才失败的原因"
].joined(separator: "\n")
emit("failed-after-waiting", ["old-success", "job-1:waiting:approval-1", "job-1"], failedAfterWaiting)

let waitingWithUnspokenTerminal = [
    "2026-12-16T00:00:01Z\tdone\twaiting\tjob-2:waiting:approval-2\t请到窗口处理批准",
    "2026-12-16T00:00:02Z\tstart\tfailed\tjob-2\t尚未播出的失败"
].joined(separator: "\n")
emit("waiting", ["job-2:waiting:approval-2"], waitingWithUnspokenTerminal)

let failedOnly = "2026-12-16T00:00:03Z\tdone\tfailed\tjob-3\tCodex 这次没有完成。连接中断。"
emit("failed-only", ["job-3"], failedOnly)

let successful = "2026-12-16T00:00:04Z\tdone\tdone\tjob-4\tCodex 有回复。操作已完成。"
emit("done", ["job-4"], successful)
'''


class AnnouncementReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        swiftc = shutil.which("swiftc")
        if not swiftc:
            raise unittest.SkipTest("swiftc is not available")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        harness = Path(temp.name) / "main.swift"
        harness.write_text(HARNESS, encoding="utf-8")
        binary = Path(temp.name) / "announcement-replay"
        try:
            subprocess.run(
                [swiftc, str(ROOT / "RelayJobs.swift"), str(harness), "-o", str(binary)],
                check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as error:
            raise AssertionError(error.stderr) from error
        output = subprocess.run([str(binary)], check=True, capture_output=True,
                                text=True).stdout
        cls.announcements = {}
        for line in output.splitlines():
            fields = line.split("\t", 3)
            cls.announcements[fields[0]] = fields[1:]

    def assert_announcement(self, name, state, event_key, text):
        self.assertEqual(self.announcements[name], [state, event_key, text])

    def test_latest_failed_event_after_waiting_replaces_older_success(self):
        self.assert_announcement("failed-after-waiting", "failed", "job-1",
                                 "刚才失败的原因")

    def test_latest_spoken_waiting_event_is_repeated_before_unspoken_terminal(self):
        self.assert_announcement("waiting", "waiting", "job-2:waiting:approval-2",
                                 "请到窗口处理批准")

    def test_failed_only_history_has_a_replayable_spoken_announcement(self):
        self.assert_announcement("failed-only", "failed", "job-3",
                                 "Codex 这次没有完成。连接中断。")

    def test_latest_done_event_still_repeats_its_success_reply(self):
        self.assert_announcement("done", "done", "job-4",
                                 "Codex 有回复。操作已完成。")


if __name__ == "__main__":
    unittest.main()
