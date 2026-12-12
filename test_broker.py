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

class ResumeContract(unittest.TestCase):
 def run_job(self, session, returned_session, prompt="合成追问", *, expect_dispatch=True):
  from io import StringIO
  from pathlib import Path
  from tempfile import TemporaryDirectory
  from types import SimpleNamespace
  from unittest.mock import patch
  import broker

  ident="12345678-abcd-abcd-abcd-123456789abc"
  events=[{"type":"item.completed","item":{"type":"agent_message","text":"结论"}},{"type":"turn.completed"}]
  if returned_session is not None:
   events.insert(0,{"type":"thread.started","thread_id":returned_session})
  with TemporaryDirectory() as temp, patch.object(broker,"ROOT",Path(temp)), \
       patch.object(broker.sys,"argv",["broker.py",ident,"codex",session]), \
       patch.object(broker.sys,"stdin",StringIO(prompt)), \
       patch.dict(broker.os.environ,{},clear=True), \
       patch.object(broker.os,"umask"), \
       patch.object(broker,"run_agent",return_value=SimpleNamespace(stdout=lines(*events),stderr="",returncode=0)) as run:
   broker.main()
   if expect_dispatch:
    self.assertIn("resume",run.call_args.args[0])
    self.assertIn(session,run.call_args.args[0])
    self.assertEqual(run.call_args.kwargs["input"],prompt)
   else:
    self.assertFalse(run.called,"oversize input must not start the Agent")
   return json.loads((Path(temp)/"jobs"/(ident+".json")).read_text())

 def test_different_session_is_not_announced_or_adopted(self):
  record=self.run_job("requested-1","unrelated-2")
  self.assertEqual((record["state"],record["session"],record["answer"]),("failed","requested-1",""))
  self.assertIn("原会话",record["error"])

 def test_matching_session_preserves_answer(self):
  record=self.run_job("requested-1","requested-1")
  self.assertEqual((record["state"],record["session"],record["answer"]),("done","requested-1","结论"))

 def test_missing_optional_session_id_keeps_original(self):
  record=self.run_job("requested-1",None)
  self.assertEqual((record["state"],record["session"],record["answer"]),("done","requested-1","结论"))

 def test_at_input_limit_passes_entire_text(self):
  prompt="测"*14996+"仅限只读"
  record=self.run_job("requested-1","requested-1",prompt)
  self.assertEqual(record["state"],"done")

 def test_over_input_limit_rejects_instead_of_cutting_off_instructions(self):
  prompt="测"*15000+"仅限只读"
  record=self.run_job("requested-1","requested-1",prompt,expect_dispatch=False)
  self.assertEqual((record["state"],record["session"],record["answer"]),("failed","requested-1",""))
  self.assertIn("过长",record["error"])

class FailureDiagnostic(unittest.TestCase):
 def test_agent_draft_is_not_used_to_diagnose_failure(self):
  from broker import friendly_failure
  stdout=lines({"type":"item.completed","item":{"type":"agent_message","text":"登录 login example, status 401"}})
  self.assertIn("用量",friendly_failure(stdout,"HTTP 429 Too Many Requests"))

 def test_structured_error_is_used_even_with_empty_stderr(self):
  from broker import friendly_failure
  stdout=lines({"type":"turn.failed","error":{"message":"authentication failed"}})
  self.assertIn("权限",friendly_failure(stdout,""))

 def test_ordinary_numbers_and_nonerror_json_are_not_classified(self):
  from broker import friendly_failure
  stdout=lines({"type":"thread.started","thread_id":"unused-401"})
  self.assertEqual(friendly_failure(stdout,"elapsed 4290ms"),"Agent 没有返回有效的完成事件。")

 def test_failed_result_message_can_explain_failure(self):
  from broker import friendly_failure
  stdout=lines({"type":"result","subtype":"error_during_execution","result":"connection timed out"})
  self.assertIn("连接",friendly_failure(stdout,""))

 def test_missing_terminal_with_draft_and_no_diagnostics_is_generic(self):
  from broker import friendly_failure
  stdout=lines({"type":"item.completed","item":{"type":"agent_message","text":"Check the API key"}})
  self.assertEqual(friendly_failure(stdout,""),"Agent 没有返回有效的完成事件。")

 def test_structured_http_code_is_used_as_a_diagnostic(self):
  from broker import friendly_failure
  self.assertIn("用量",friendly_failure(lines({"type":"error","code":429}),""))

class SessionIdentity(unittest.TestCase):
 def test_conflicting_thread_ids_are_not_spoken_even_if_last_matches(self):
  stdout=lines({"type":"thread.started","thread_id":"other"},
               {"type":"thread.started","thread_id":"original"},
               {"type":"item.completed","item":{"type":"agent_message","text":"最后一段"}},
               {"type":"turn.completed"})
  self.assertIsNone(decode("codex",stdout,0))

 def test_repeated_identical_thread_id_is_not_a_conflict(self):
  start={"type":"thread.started","thread_id":"original-1"}
  stdout=lines(start,start,{"type":"item.completed","item":{"type":"agent_message","text":"结论"}},
               {"type":"turn.completed"})
  self.assertEqual(decode("codex",stdout,0),("original-1","结论"))

 def test_invalid_returned_id_would_not_be_accepted_for_next_turn(self):
  for agent,event in (
   ("codex",{"type":"thread.started","thread_id":"not a session"}),
   ("claude",{"type":"result","result":"结论","session_id":"bad/path"}),
   ("hermes",{"type":"result","text":"结论","session_id":"x"*181,"exit_code":0}),
  ):
   with self.subTest(agent=agent):
    tail=({"type":"item.completed","item":{"type":"agent_message","text":"结论"}},
          {"type":"turn.completed"}) if agent=="codex" else ()
    self.assertIsNone(decode(agent,lines(event,*tail),0))
