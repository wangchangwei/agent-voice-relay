"""Replay VoiceApproval replies through the same Swift file the app links."""
import shutil
import subprocess
import tempfile
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent

HARNESS = r'''
import Foundation

func label(_ reply: VoiceApproval.Reply?) -> String {
    guard let reply = reply else { return "nil" }
    switch reply {
    case .accept: return "accept"
    case .decline: return "decline"
    case .noPending: return "noPending"
    case .windowOnly: return "windowOnly"
    case .alreadyAnswered: return "alreadyAnswered"
    case .clarify: return "clarify"
    case .multiple: return "multiple"
    }
}

let cases: [(String, Int, Int, Bool)] = [
    ("好的", 1, 1, false),
    ("行", 1, 1, false),
    ("不要", 1, 1, false),
    ("不行", 1, 1, false),
    ("批准", 1, 1, false),
    ("不批准", 1, 1, false),
    ("好的", 1, 0, false),
    ("不要", 1, 0, false),
    ("好的", 0, 0, false),
    ("好的，然后查日志", 1, 1, false),
]

for (text, waiting, answerable, answered) in cases {
    let reply = VoiceApproval.reply(text, waiting: waiting, answerable: answerable,
                                    answered: answered)
    print("\(text)\t\(waiting)\t\(answerable)\t\(answered)\t\(label(reply))")
}
'''


class VoiceApprovalReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        swiftc = shutil.which("swiftc")
        cc = shutil.which("cc")
        if not swiftc or not cc:
            raise unittest.SkipTest("swiftc or cc is not available")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        harness = Path(temp.name) / "main.swift"
        harness.write_text(HARNESS, encoding="utf-8")
        timing = Path(temp.name) / "RelayTiming.o"
        binary = Path(temp.name) / "voice-approval-replay"
        try:
            subprocess.run(
                [cc, "-std=c11", "-c", str(ROOT / "RelayTiming.c"), "-o", str(timing)],
                check=True, capture_output=True, text=True)
            subprocess.run(
                [swiftc, "-import-objc-header", str(ROOT / "RelayTiming.h"),
                 str(ROOT / "Logic.swift"), str(ROOT / "RelayJobs.swift"),
                 str(timing), str(harness), "-o", str(binary)],
                check=True, capture_output=True, text=True)
        except (OSError, subprocess.CalledProcessError) as error:
            detail = getattr(error, "stderr", "") or error
            raise unittest.SkipTest("Swift replay could not be built: %s" % detail)
        output = subprocess.run([str(binary)], check=True, capture_output=True,
                                text=True).stdout
        cls.replies = {}
        for line in output.splitlines():
            text, waiting, answerable, answered, reply = line.split("\t")
            cls.replies[(text, int(waiting), int(answerable), answered == "True")] = reply

    def reply(self, text, *, waiting=1, answerable=1, answered=False):
        return self.replies[(text, waiting, answerable, answered)]

    def test_waiting_everyday_yes_is_not_dispatched_as_a_new_task(self):
        for text in ("好的", "行"):
            self.assertEqual(self.reply(text), "clarify", text)

    def test_waiting_everyday_no_is_not_dispatched_as_a_new_task(self):
        for text in ("不要", "不行"):
            self.assertEqual(self.reply(text), "clarify", text)

    def test_permissions_only_everyday_reply_points_to_the_window(self):
        for text in ("好的", "不要"):
            self.assertEqual(self.reply(text, answerable=0), "windowOnly", text)

    def test_explicit_approval_and_rejection_are_unchanged(self):
        self.assertEqual(self.reply("批准"), "accept")
        self.assertEqual(self.reply("不批准"), "decline")

    def test_everyday_yes_without_a_wait_keeps_the_ordinary_path(self):
        # A nil reply makes Voice.handleApprovalInput return false, so the
        # phrase continues through the normal request dispatch.
        self.assertEqual(self.reply("好的", waiting=0, answerable=0), "nil")

    def test_mixed_sentence_is_still_an_ordinary_request(self):
        self.assertEqual(self.reply("好的，然后查日志"), "nil")


if __name__ == "__main__":
    unittest.main()
