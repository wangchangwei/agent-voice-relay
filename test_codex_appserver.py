"""Replay Codex app-server events and prove approval requests stay unanswered."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest

import broker
from broker import AppServerUnavailable, Turn, failure_text

JOB_ID = "12345678-abcd-abcd-abcd-123456789abc"

FAKE_APP_SERVER = r'''
import json, os, sys, time
from pathlib import Path

mode = os.environ["FAKE_MODE"]
root = Path(os.environ["FAKE_ROOT"])
approved = root / "approved.marker"
received = root / "stdin.log"
decisions = root / "decision.log"
responses = 0

def send(value):
    sys.stdout.write(json.dumps(value) + "\n")
    sys.stdout.flush()

def log(line):
    with received.open("a", encoding="utf-8") as handle:
        handle.write(line)

def complete(answer):
    send({"method": "item/completed",
          "params": {"item": {"type": "agentMessage", "text": answer,
                              "phase": "final_answer"},
                     "threadId": "fixture-thread", "turnId": "fixture-turn"}})
    send({"method": "turn/completed",
          "params": {"turn": {"id": "fixture-turn", "status": "completed",
                              "items": [{"type": "agentMessage", "text": answer,
                                         "phase": "final_answer"}]}}})
    sys.exit(0)

def spoken_answer(decision):
    if isinstance(decision, str) and decision in ("accept", "approved"):
        return "命令已执行"
    return "已拒绝，没有运行命令"

for line in sys.stdin:
    try:
        message = json.loads(line)
    except ValueError:
        continue
    log(line)
    method = message.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": message["id"], "result": {"userAgent": "fixture"}})
    elif method == "initialized":
        pass
    elif method in ("thread/start", "thread/resume"):
        send({"jsonrpc": "2.0", "id": message["id"],
              "result": {"thread": {"id": os.environ.get("FAKE_THREAD", "fixture-thread")}}})
    elif method == "turn/start":
        send({"jsonrpc": "2.0", "id": message["id"],
              "result": {"turn": {"id": "fixture-turn", "status": "inProgress"}}})
        send({"method": "turn/started",
              "params": {"turn": {"id": "fixture-turn", "status": "inProgress"}}})
        if mode == "done":
            complete("合成结论")
        if mode == "approval":
            send({"jsonrpc": "2.0", "id": 99,
                  "method": "item/commandExecution/requestApproval",
                  "params": {"command": "touch approved.marker", "reason": "需要写文件"}})
        if mode == "permissions":
            send({"jsonrpc": "2.0", "id": 99,
                  "method": "item/permissions/requestApproval",
                  "params": {"reason": "需要额外权限"}})
        if mode == "failed":
            send({"method": "turn/completed",
                  "params": {"turn": {"id": "fixture-turn", "status": "failed",
                                      "error": {"message": "authentication failed"}}}})
            sys.exit(0)
    elif message.get("id") == 99:
        # Any JSON-RPC response to the approval request would be recorded here.
        approved.write_text("answered", encoding="utf-8")
        decision = message.get("result", {}).get("decision")
        with decisions.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"decision": decision}, ensure_ascii=False) + "\n")
        responses += 1
        if responses == 1:
            time.sleep(float(os.environ.get("FAKE_REPLY_DELAY", "0")))
            complete(spoken_answer(decision))
'''


class Protocol(unittest.TestCase):
    def replay(self, *messages):
        turn = Turn()
        turn.thread_id = "fixture-thread"
        return turn, [update for message in messages for update in turn.handle(message)]

    def test_completed_turn_uses_final_answer(self):
        turn, updates = self.replay(
            {"method": "turn/started", "params": {"turn": {"id": "t1"}}},
            {"method": "item/agentMessage/delta", "params": {"itemId": "i", "delta": "草稿"}},
            {"method": "item/completed", "params": {"item": {
                "type": "agentMessage", "text": "结论", "phase": "final_answer"}}},
            {"method": "turn/completed", "params": {"turn": {
                "id": "t1", "status": "completed",
                "items": [{"type": "agentMessage", "text": "结论", "phase": "final_answer"},
                          {"type": "agentMessage", "text": "旁白", "phase": "commentary"}]}}},
        )
        self.assertEqual(turn.terminal, "done")
        self.assertEqual(turn.answer, "结论")
        self.assertEqual(updates[-1]["state"], "done")
        self.assertEqual(updates[-1]["answer"], "结论")

    def test_failed_turn_keeps_server_error_for_friendly_reason(self):
        turn, updates = self.replay(
            {"method": "turn/completed", "params": {"turn": {
                "id": "t1", "status": "failed", "error": {"message": "authentication failed"}}}},
        )
        self.assertEqual(turn.terminal, "failed")
        self.assertEqual(turn.error, "authentication failed")
        self.assertIn("权限", failure_text(turn.error))
        self.assertEqual(updates[-1]["state"], "failed")

    def test_approval_is_reported_once_without_replying_by_itself(self):
        request = {"jsonrpc": "2.0", "id": 99,
                   "method": "item/commandExecution/requestApproval",
                   "params": {"command": "touch approved.marker", "reason": "需要写文件"}}
        turn, updates = self.replay(request, request)
        self.assertEqual(len(updates), 1)
        waiting = updates[0]
        self.assertEqual(waiting["state"], "waiting")
        self.assertEqual(waiting["approvalID"], "99")
        self.assertEqual(waiting["approvalKind"], "command")
        self.assertIn("touch approved.marker", waiting["approvalCommand"])
        self.assertEqual(turn.terminal, None)
        self.assertTrue(all("jsonrpc" not in update and "result" not in update
                            for update in updates))

    def test_approval_response_matches_the_documented_json_rpc_shape(self):
        turn = Turn()
        turn.pending = {"id": 99, "method": "item/commandExecution/requestApproval",
                        "kind": "command"}
        self.assertEqual(turn.approval_response("accept"),
                         {"jsonrpc": "2.0", "id": 99,
                          "result": {"decision": "accept"}})
        self.assertEqual(turn.approval_response("decline"),
                         {"jsonrpc": "2.0", "id": 99,
                          "result": {"decision": "decline"}})
        turn.pending = {"id": 99, "method": "item/fileChange/requestApproval",
                        "kind": "fileChange"}
        self.assertEqual(turn.approval_response("accept")["result"]["decision"], "accept")
        turn.pending = {"id": 99, "method": "execCommandApproval", "kind": "command"}
        self.assertEqual(turn.approval_response("accept")["result"]["decision"], "approved")
        self.assertEqual(turn.approval_response("decline")["result"]["decision"],
                         {"denied": {"rejection": "用户拒绝"}})
        turn.pending = {"id": 99, "method": "applyPatchApproval", "kind": "fileChange"}
        self.assertEqual(turn.approval_response("accept")["result"]["decision"], "approved")
        turn.pending = {"id": 99, "method": "item/permissions/requestApproval",
                        "kind": "permissions"}
        self.assertIsNone(turn.approval_response("accept"))

    def test_resume_and_new_thread_use_the_documented_methods(self):
        turn = Turn()
        fresh = turn.request_thread(2, "/tmp", "", "read-only", "never")
        resume = turn.request_thread(2, "/tmp", "thread-1", "read-only", "never")
        self.assertEqual(fresh["method"], "thread/start")
        self.assertEqual(resume["method"], "thread/resume")
        self.assertEqual(resume["params"]["threadId"], "thread-1")
        turn.thread_id = "thread-1"
        self.assertEqual(turn.request_turn(3, "问题")["params"]["threadId"], "thread-1")


class FixtureProcess(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "workspace").mkdir()
        self.server = self.root / "fake_app_server.py"
        self.server.write_text(FAKE_APP_SERVER, encoding="utf-8")
        cli = self.root / "fake-codex"
        cli.write_text(
            '#!/bin/sh\n'
            f'printf "%s\\n" "$@" > "{self.root}/argv.log"\n'
            f'exec "{sys.executable}" "{self.server}" "$@"\n',
            encoding="utf-8")
        cli.chmod(0o700)
        self.env = {**os.environ, "FAKE_ROOT": str(self.root),
                    "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
        self.env.pop("RELAY_APPROVAL_POLICY", None)

    def decisions(self):
        path = self.root / "decision.log"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()]

    def write_decision(self, decision, approval_id="99"):
        folder = self.root / "approvals" / JOB_ID
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / "decision.json"
        temporary = folder / (".decision-" + str(os.getpid()))
        temporary.write_text(json.dumps({"approvalID": approval_id, "decision": decision}),
                             encoding="utf-8")
        os.replace(temporary, path)

    def wait_for(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.02)
        return False

    def run_with_decision(self, decision, *, timeout=8, repeat=False,
                          approval_id="99", mode="approval"):
        self.env["FAKE_MODE"] = mode
        self.env["FAKE_REPLY_DELAY"] = "0.8" if repeat else "0"
        updates = []
        outcome = {}

        def run():
            outcome["value"] = broker.run_appserver(
                "合成问题", cli=self.root / "fake-codex", cwd=str(self.root / "workspace"),
                timeout=timeout, env=self.env, on_update=updates.append,
                job_id=JOB_ID, approvals=self.root / "approvals")

        thread = threading.Thread(target=run)
        thread.start()
        self.assertTrue(self.wait_for(
            lambda: any(update.get("state") == "waiting" for update in updates)),
            "the approval request should be visible before a decision")
        self.write_decision(decision, approval_id)
        if repeat:
            self.assertTrue(self.wait_for(lambda: len(self.decisions()) >= 1),
                            "the first response should arrive before the duplicate")
            self.write_decision(decision, approval_id)
        thread.join(timeout + 2)
        self.assertFalse(thread.is_alive(), "the turn should finish")
        return outcome["value"], updates

    def response_count(self):
        log = (self.root / "stdin.log").read_text(encoding="utf-8")
        return sum(1 for line in log.splitlines()
                   if json.loads(line).get("id") == 99
                   and "method" not in json.loads(line))

    def launch_arguments(self):
        return (self.root / "argv.log").read_text(encoding="utf-8").splitlines()

    def thread_start_params(self):
        lines = (self.root / "stdin.log").read_text(encoding="utf-8").splitlines()
        for line in lines:
            message = json.loads(line)
            if message.get("method") in ("thread/start", "thread/resume"):
                return message.get("params", {})
        return {}

    def test_app_server_launch_defaults_to_on_request(self):
        self.env["FAKE_MODE"] = "done"
        outcome = broker.run_appserver(
            "合成问题", cli=self.root / "fake-codex", cwd=str(self.root / "workspace"),
            timeout=10, env=self.env)
        self.assertEqual(outcome["state"], "done")
        self.assertIn('approval_policy="on-request"', self.launch_arguments())
        self.assertEqual(self.thread_start_params().get("approvalPolicy"), "on-request")

    def test_environment_can_override_approval_policy_to_never(self):
        self.env["FAKE_MODE"] = "done"
        self.env["RELAY_APPROVAL_POLICY"] = "never"
        outcome = broker.run_appserver(
            "合成问题", cli=self.root / "fake-codex", cwd=str(self.root / "workspace"),
            timeout=10, env=self.env)
        self.assertEqual(outcome["state"], "done")
        self.assertIn('approval_policy="never"', self.launch_arguments())
        self.assertEqual(self.thread_start_params().get("approvalPolicy"), "never")

    def test_exec_path_keeps_never_approval(self):
        for session in ("", JOB_ID):
            argv = broker.command("codex", session)
            self.assertEqual(argv[argv.index("-a") + 1], "never")
            self.assertNotIn("app-server", argv)
            self.assertFalse(any("approval_policy" in part for part in argv))

    def test_completed_turn_returns_answer(self):
        self.env["FAKE_MODE"] = "done"
        updates = []
        outcome = broker.run_appserver(
            "合成问题", cli=self.root / "fake-codex", cwd=str(self.root / "workspace"),
            timeout=10, env=self.env, on_update=updates.append)
        self.assertEqual((outcome["state"], outcome["answer"], outcome["session"]),
                         ("done", "合成结论", "fixture-thread"))
        self.assertIn("running", [update["state"] for update in updates])

    def test_approval_waits_without_writing_a_response(self):
        self.env["FAKE_MODE"] = "approval"
        updates = []
        outcome = broker.run_appserver(
            "合成问题", cli=self.root / "fake-codex", cwd=str(self.root / "workspace"),
            timeout=1.5, env=self.env, on_update=updates.append)
        self.assertEqual(outcome["state"], "failed")
        self.assertIn("等待批准", outcome["error"])
        self.assertIn("没有自动批准", outcome["error"])
        waiting = [update for update in updates if update["state"] == "waiting"]
        self.assertEqual(len(waiting), 1)
        self.assertEqual(waiting[0]["approvalKind"], "command")
        self.assertFalse((self.root / "approved.marker").exists(),
                         "the relay must not approve a command")
        log = (self.root / "stdin.log").read_text(encoding="utf-8")
        self.assertNotIn('"id": 99', log,
                         "no JSON-RPC response to an approval request may be written")

    def test_voice_approval_writes_exactly_one_accept_response(self):
        outcome, updates = self.run_with_decision("accept")
        self.assertEqual((outcome["state"], outcome["answer"]), ("done", "命令已执行"))
        self.assertEqual(self.decisions(), [{"decision": "accept"}])
        self.assertEqual(self.response_count(), 1)
        self.assertTrue((self.root / "approved.marker").exists())

    def test_voice_rejection_writes_exactly_one_decline_response(self):
        outcome, updates = self.run_with_decision("decline")
        self.assertEqual((outcome["state"], outcome["answer"]),
                         ("done", "已拒绝，没有运行命令"))
        self.assertEqual(self.decisions(), [{"decision": "decline"}])
        self.assertEqual(self.response_count(), 1)

    def test_duplicate_voice_approval_is_not_written_twice(self):
        outcome, updates = self.run_with_decision("accept", repeat=True)
        self.assertEqual(outcome["state"], "done")
        self.assertEqual(self.response_count(), 1,
                         "a repeated decision for the same request id must not be written again")

    def test_decision_for_another_request_id_is_ignored(self):
        outcome, updates = self.run_with_decision("accept", approval_id="100", timeout=1.5)
        self.assertEqual(outcome["state"], "failed")
        self.assertIn("等待批准", outcome["error"])
        self.assertEqual(self.response_count(), 0)
        self.assertEqual(self.decisions(), [])

    def test_decision_for_another_request_is_kept_for_its_own_wait(self):
        self.write_decision("accept", "100")
        self.assertEqual(broker.read_approval_decision(self.root / "approvals",
                                                       JOB_ID, "99"), (None, None))
        self.assertTrue((self.root / "approvals" / JOB_ID / "decision.json").exists())
        self.assertEqual(broker.read_approval_decision(self.root / "approvals",
                                                       JOB_ID, "100")[0], "accept")

    def test_permissions_request_is_never_answered_by_voice(self):
        outcome, updates = self.run_with_decision("accept", mode="permissions", timeout=1.5)
        self.assertEqual(outcome["state"], "failed")
        self.assertIn("等待批准", outcome["error"])
        self.assertFalse((self.root / "approved.marker").exists())
        self.assertEqual(self.decisions(), [])

    def test_uninitialized_transport_is_reported_unavailable(self):
        # A missing CLI exercises the caller's stable-runner fallback.
        with self.assertRaises(broker.AppServerUnavailable):
            broker.run_appserver("合成问题", cli=self.root / "no-such-codex",
                                cwd=str(self.root), timeout=2, env=self.env)


class BrokerIntegration(unittest.TestCase):
    DRIVER = r'''
from pathlib import Path
import sys
import broker
broker.ROOT = Path(sys.argv.pop(1))
broker.CLI["codex"] = broker.ROOT / "fake-codex"
broker.CODEX_EVENTS = "app-server"
broker.AGENT_TIMEOUT_SECONDS = float(sys.argv.pop(1))
broker.main()
'''

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "workspace").mkdir()
        server = self.root / "fake_app_server.py"
        server.write_text(FAKE_APP_SERVER, encoding="utf-8")
        cli = self.root / "fake-codex"
        cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{server}" "$@"\n', encoding="utf-8")
        cli.chmod(0o700)
        self.job = self.root / "jobs" / (JOB_ID + ".json")
        self.env = {**os.environ, "FAKE_ROOT": str(self.root),
                    "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}

    def start(self, mode, timeout):
        self.env["FAKE_MODE"] = mode
        return subprocess.Popen(
            [sys.executable, "-c", self.DRIVER, str(self.root), str(timeout), JOB_ID,
             "codex", ""],
            cwd=Path(__file__).resolve().parent, env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def record(self):
        return json.loads(self.job.read_text(encoding="utf-8"))

    def test_done_turn_is_written_to_the_job_record(self):
        with self.start("done", 10) as child:
            child.communicate("合成问题".encode("utf-8"), timeout=10)
        record = self.record()
        self.assertEqual((record["state"], record["answer"], record["session"]),
                         ("done", "合成结论", "fixture-thread"))

    def test_waiting_approval_is_visible_before_the_turn_ends(self):
        with self.start("approval", 8) as child:
            try:
                child.stdin.write("合成问题".encode("utf-8"))
                child.stdin.close()
                deadline = time.monotonic() + 5
                record = {}
                while time.monotonic() < deadline:
                    if self.job.exists():
                        record = self.record()
                        if record.get("state") == "waiting":
                            break
                    time.sleep(0.05)
                self.assertEqual(record.get("state"), "waiting")
                self.assertEqual(record.get("approvalKind"), "command")
                self.assertIn("touch approved.marker", record.get("approvalCommand", ""))
                self.assertFalse((self.root / "approved.marker").exists())
            finally:
                if child.poll() is None:
                    child.kill()
        time.sleep(0.2)
        log = (self.root / "stdin.log").read_text(encoding="utf-8")
        self.assertNotIn('"id": 99', log)
        self.assertFalse((self.root / "approved.marker").exists())

    def test_voice_decision_through_the_job_record_is_written_once(self):
        with self.start("approval", 10) as child:
            try:
                child.stdin.write("合成问题".encode("utf-8"))
                child.stdin.close()
                deadline = time.monotonic() + 5
                record = {}
                while time.monotonic() < deadline:
                    if self.job.exists():
                        record = self.record()
                        if record.get("state") == "waiting":
                            break
                    time.sleep(0.05)
                self.assertEqual(record.get("state"), "waiting")
                folder = self.root / "approvals" / JOB_ID
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                (folder / "decision.json").write_text(
                    json.dumps({"approvalID": "99", "decision": "accept"}),
                    encoding="utf-8")
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    record = self.record()
                    if record.get("state") in ("done", "failed"):
                        break
                    time.sleep(0.05)
                self.assertEqual((record.get("state"), record.get("answer")),
                                 ("done", "命令已执行"))
            finally:
                if child.poll() is None:
                    child.kill()
        log = (self.root / "stdin.log").read_text(encoding="utf-8")
        self.assertEqual(sum(1 for line in log.splitlines()
                             if json.loads(line).get("id") == 99
                             and "method" not in json.loads(line)), 1)

