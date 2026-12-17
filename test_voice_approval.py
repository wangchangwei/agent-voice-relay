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
    case .waitingReminder: return "waitingReminder"
    }
}

func routeLabel(_ route: VoiceApproval.PendingInputRoute?) -> String {
    guard let route = route else { return "nil" }
    switch route {
    case .remind: return "remind"
    case .namedOtherAgent: return "namedOtherAgent"
    case .statusQuery: return "statusQuery"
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
    ("这个命令会改什么", 1, 1, false),
    ("批准，然后查日志", 1, 1, false),
]

for (text, waiting, answerable, answered) in cases {
    let reply = VoiceApproval.reply(text, waiting: waiting, answerable: answerable,
                                    answered: answered)
    print("\(text)\t\(waiting)\t\(answerable)\t\(answered)\t\(label(reply))")
}

let routes: [(String, String, String?, [String], Bool, Bool)] = [
    ("question", "这个命令会改什么", nil, ["codex"], false, false),
    ("mixed", "批准，然后查日志", nil, ["codex"], false, false),
    ("other", "让 Claude 看一下", "claude", ["codex"], false, false),
    ("same", "让 Codex 看一下", "codex", ["codex"], false, false),
    ("freshOther", "让 Claude 看一下", "claude", ["codex"], true, false),
    ("bareOther", "Claude", "claude", ["codex"], false, false),
    ("bareDirective", "让 Claude", "claude", ["codex"], false, false),
    ("statusRepeat", "再念一遍", nil, ["codex"], false,
     CallLanguage.statusPhrase("再念一遍")),
    ("statusProgress", "进度", nil, ["codex"], false,
     CallLanguage.statusPhrase("进度")),
    ("statusCheck", "查进度", nil, ["codex"], false,
     CallLanguage.statusPhrase("查进度")),
    ("statusResult", "结果", nil, ["codex"], false,
     CallLanguage.statusPhrase("结果")),
    ("statusOther", "让 Claude 查进度", "claude", ["codex"], false,
     CallLanguage.statusPhrase("让 Claude 查进度", includeAgentDirective: true)),
    ("freshStatus", "新任务再念一遍", nil, ["codex"], true, true),
    ("none", "查看日志", nil, [], false, false),
    ("noPendingStatus", "进度", nil, [], false, true),
]
for (key, text, explicitAgent, waitingAgents, fresh, statusQuery) in routes {
    let hasNamedTask = CallLanguage.hasNamedAgentTask(text, agent: explicitAgent)
    let route = VoiceApproval.pendingInputRoute(
        waitingAgents: waitingAgents, explicitAgent: explicitAgent,
        hasNamedTask: hasNamedTask, fresh: fresh, statusQuery: statusQuery)
    print("route\t\(key)\t\(routeLabel(route))")
    let reply = VoiceApproval.reply(text, waiting: waitingAgents.count,
                                    answerable: waitingAgents.count, answered: false,
                                    pendingRoute: route)
    print("routeReply\t\(key)\t\(label(reply))")
}
print("confirmation\t" + VoiceApproval.confirmation(
    "交给 Claude 了。", pendingRoute: .namedOtherAgent))
print("reminder\t" + VoiceApproval.waitingReminder)
print("status\t" + String(CallLanguage.statusPhrase("让 Claude 查进度", includeAgentDirective: true))
      + "\t" + String(CallLanguage.statusPhrase("让 Claude 查进度")))
print("otherAgentReply\t" + label(VoiceApproval.reply(
    "让 Claude 看一下", waiting: 1, answerable: 1, answered: false,
    pendingRoute: .namedOtherAgent)))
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
        cls.waiting_routes = {}
        cls.route_replies = {}
        for line in output.splitlines():
            parts = line.split("\t")
            if parts[0] == "route":
                _, key, route = parts
                cls.waiting_routes[key] = route
            elif parts[0] == "routeReply":
                _, key, reply = parts
                cls.route_replies[key] = reply
            elif parts[0] == "confirmation":
                cls.other_agent_confirmation = parts[1]
            elif parts[0] == "reminder":
                cls.waiting_reminder = parts[1]
            elif parts[0] == "otherAgentReply":
                cls.other_agent_reply = parts[1]
            elif parts[0] == "status":
                cls.pending_status, cls.ordinary_status = parts[1:]
            else:
                text, waiting, answerable, answered, reply = parts
                cls.replies[(text, int(waiting), int(answerable), answered == "True")] = reply

    def reply(self, text, *, waiting=1, answerable=1, answered=False):
        return self.replies[(text, waiting, answerable, answered)]

    def waiting_route(self, key):
        return self.waiting_routes[key]

    def route_reply(self, key):
        return self.route_replies[key]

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

    def test_mixed_sentence_waits_instead_of_becoming_an_ordinary_request(self):
        for text in ("好的，然后查日志", "批准，然后查日志"):
            self.assertEqual(self.reply(text), "waitingReminder", text)

    def test_question_about_waiting_command_is_not_an_ordinary_request(self):
        self.assertEqual(self.reply("这个命令会改什么"), "waitingReminder")
        self.assertEqual(self.waiting_reminder, "这次批准还在等，请说批准或不批准。")

    def test_only_an_explicit_other_agent_can_receive_a_task_while_waiting(self):
        self.assertEqual(self.waiting_route("other"), "namedOtherAgent")
        self.assertEqual(self.waiting_route("same"), "remind")
        self.assertEqual(self.waiting_route("freshOther"), "remind")
        self.assertEqual(self.waiting_route("bareOther"), "remind")
        self.assertEqual(self.waiting_route("bareDirective"), "remind")
        self.assertEqual(self.waiting_route("statusOther"), "statusQuery")
        self.assertEqual(self.waiting_route("none"), "nil")
        self.assertEqual(self.pending_status, "true")
        self.assertEqual(self.ordinary_status, "false")
        self.assertEqual(self.other_agent_reply, "nil")
        self.assertEqual(self.other_agent_confirmation,
                         "交给 Claude 了。 刚才那次批准还在等。")

    def test_pending_status_queries_pass_through_instead_of_reminding(self):
        for key in ("statusRepeat", "statusProgress", "statusCheck", "statusResult", "statusOther"):
            self.assertEqual(self.waiting_route(key), "statusQuery", key)
            self.assertEqual(self.route_reply(key), "nil", key)

    def test_fresh_prefix_still_blocks_status_passthrough_and_no_wait_is_unchanged(self):
        self.assertEqual(self.waiting_route("freshStatus"), "remind")
        self.assertEqual(self.route_reply("freshStatus"), "waitingReminder")
        self.assertEqual(self.waiting_route("noPendingStatus"), "nil")
        self.assertEqual(self.route_reply("noPendingStatus"), "nil")


if __name__ == "__main__":
    unittest.main()
