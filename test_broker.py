import unittest
from broker import decode
import json
def lines(*events):return "\n".join(map(json.dumps,events))
class Events(unittest.TestCase):
 def test_codex_partial_never_done(self):
  self.assertIsNone(decode("codex",lines({"type":"item.completed","item":{"type":"agent_message","text":"草稿"}}),0))
 def test_codex_done(self):
  ev=lines({"type":"thread.started","thread_id":"t1"},{"type":"item.completed","item":{"type":"agent_message","text":"前文"}},{"type":"item.completed","item":{"type":"agent_message","text":"结论"}},{"type":"turn.completed"})
  self.assertEqual(decode("codex",ev,0),("t1","结论"))
  self.assertIsNone(decode("codex",ev,1))
 def test_claude_failed(self):
  self.assertIsNone(decode("claude",json.dumps({"type":"result","result":"not ready","is_error":True}),0))
 def test_hermes_final(self):
  self.assertEqual(decode("hermes",lines({"type":"system"},{"type":"result","session_id":"s1","text":"结束","exit_code":0}),0),("s1","结束"))

class TerminalContract(unittest.TestCase):
 def test_scaffold_message_after_completion_is_not_the_answer(self):
  ev=lines({"type":"thread.started","thread_id":"t1"},
           {"type":"item.completed","item":{"type":"agent_message","text":"结论"}},
           {"type":"turn.completed"},
           {"type":"item.completed","item":{"type":"agent_message","text":"结束后的无关输出"}})
  self.assertIsNone(decode("codex",ev,0))
 def test_duplicate_terminal_records_are_ambiguous(self):
  ev=lines({"type":"result","session_id":"s1","text":"好了","exit_code":0},
           {"type":"result","session_id":"s1","text":"没做完","exit_code":1})
  self.assertIsNone(decode("hermes",ev,0))
 def test_claude_error_subtype_is_not_spoken_as_success(self):
  ev=lines({"type":"result","subtype":"error_during_execution","result":"进度草稿","session_id":"s1"})
  self.assertIsNone(decode("claude",ev,0))
 def test_hermes_requires_explicit_success_exit(self):
  ev=lines({"type":"result","session_id":"s1","text":"还没有结束"})
  self.assertIsNone(decode("hermes",ev,0))
 def test_malformed_codex_item_does_not_crash_broker(self):
  self.assertIsNone(decode("codex",lines({"type":"item.completed","item":None},{"type":"turn.completed"}),0))
 def test_codex_skips_commentary_and_allows_post_turn_telemetry(self):
  ev=lines({"type":"thread.started","thread_id":"t1"},
           {"type":"item.completed","item":{"type":"agent_message","phase":"commentary","text":"我去试试"}},
           {"type":"item.completed","item":{"type":"agent_message","phase":"final_answer","text":"结论"}},
           {"type":"turn.completed"},{"type":"thread.token_usage.updated"})
  self.assertEqual(decode("codex",ev,0),("t1","结论"))
  self.assertIsNone(decode("codex",lines({"type":"item.completed","item":{"type":"agent_message","phase":"commentary","text":"我去试试"}},{"type":"turn.completed"}),0))
 def test_claude_success_and_malformed_noise(self):
  ev="loading\n"+lines({"type":"result","subtype":"success","is_error":False,"session_id":"s1","result":"结论"})
  self.assertEqual(decode("claude",ev,0),("s1","结论"))
 def test_codex_duplicate_completion_is_not_success(self):
  ev=lines({"type":"item.completed","item":{"type":"agent_message","text":"结论"}},{"type":"turn.completed"},{"type":"turn.completed"})
  self.assertIsNone(decode("codex",ev,0))
 def test_unknown_agent_does_not_decode_as_hermes(self):
  self.assertIsNone(decode("unknown",lines({"type":"result","text":"结果","exit_code":0}),0))
