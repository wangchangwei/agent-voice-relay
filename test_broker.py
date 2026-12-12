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
