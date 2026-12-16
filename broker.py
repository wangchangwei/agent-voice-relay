from pathlib import Path
import json, os, queue, re, signal, subprocess, sys, tempfile, threading, time

MAX_PROMPT_CHARS = 15000
AGENT_TIMEOUT_SECONDS = 290
CODEX_EVENTS = os.environ.get("RELAY_CODEX_EVENTS", "exec")
DEMO_DELAY_SECONDS = 12
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,180}")
ROOT=Path(__file__).resolve().parent
CLI={"codex":Path("/opt/homebrew/bin/codex"),"claude":Path.home()/".local/bin/claude","hermes":Path.home()/".local/bin/hermes"}

def json_events(out):
    for line in out.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row

def valid_session_id(value):
    return isinstance(value, str) and SESSION_ID.fullmatch(value) is not None

def decode(agent, out, returncode):
    """Return a spoken result only after an unambiguous successful terminal event."""
    if returncode or agent not in CLI:
        return None
    events = list(json_events(out))

    sid = answer = ""
    if agent == "codex":
        completed = False
        for event in events:
            kind = event.get("type")
            if kind in ("turn.failed", "error"):
                return None
            if completed and kind in ("thread.started", "turn.started", "item.completed", "turn.completed"):
                return None
            if kind == "thread.started":
                candidate = event.get("thread_id")
                if not valid_session_id(candidate) or (sid and candidate != sid):
                    return None
                sid = candidate
            elif kind == "turn.completed":
                completed = True
            elif kind == "item.completed":
                item = event.get("item")
                if not isinstance(item, dict):
                    return None
                if item.get("type") == "agent_message" and item.get("phase") in (None, "final_answer"):
                    answer = item.get("text", "")
        if not completed:
            return None
    else:
        results = [e for e in events if e.get("type") == "result"]
        if len(results) != 1:
            return None
        event = results[0]
        if event.get("is_error") or event.get("error"):
            return None
        if agent == "claude":
            if event.get("subtype") not in (None, "success") or event.get("exit_code", 0) != 0:
                return None
            answer = event.get("result", "")
        else:
            code = event.get("exit_code")
            if type(code) is not int or code != 0:
                return None
            answer = event.get("text", "")
        sid = event.get("session_id", "")
    if isinstance(answer, str) and answer.strip() and (sid == "" or valid_session_id(sid)):
        return sid, answer.strip()
    return None

def command(agent,session):
    if session and not valid_session_id(session): raise ValueError("bad session")
    p=str(CLI[agent])
    if agent=="codex":
        cmd=[p,"-a","never","-c",'sandbox_mode="read-only"',"exec"]
        if session: cmd+=["resume"]
        cmd+=["--json","--ignore-user-config","--skip-git-repo-check"]
        if not session: cmd+=["--sandbox","read-only"]
        if session: cmd+=[session]
        return cmd+["-"]
    if agent=="claude":
        cmd=[p,"--print","--output-format","json","--permission-mode","plan","--setting-sources","","--strict-mcp-config","--mcp-config",'{"mcpServers":{}}',"--tools",""]
        if session: cmd+=["--resume",session]
        return cmd
    cmd=[p,"chat","--format","stream-json","--query-file","-","--safe-mode","--toolsets","voice_relay_no_tools","--in",str(ROOT/"workspace"),"--source","tool"]
    if session: cmd+=["--resume",session]
    return cmd

def atomic(path,data):
    fd,tmp=tempfile.mkstemp(prefix=".job-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f: json.dump(data,f,ensure_ascii=False)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def friendly_failure(stdout, stderr):
    diagnostics = [stderr]
    for event in json_events(stdout):
        kind = event.get("type")
        if kind in ("error", "turn.failed"):
            fields = ("message", "error", "code")
        elif kind == "result" and (
            event.get("is_error") or event.get("error")
            or str(event.get("subtype", "")).startswith("error")
            or (type(event.get("exit_code")) is int and event["exit_code"] != 0)
        ):
            fields = ("error", "message", "result", "text", "code")
        else:
            continue
        diagnostics.append(json.dumps({key: event[key] for key in fields if key in event}, ensure_ascii=False))

    s = "\n".join(diagnostics).lower()
    if "read no profile default" in s or "invalid_params" in s:
        return "当前 Hermes 隔离连接无法使用其已配置的模型。"
    status = lambda codes: re.search(
        rf'(?:http(?:/\d(?:\.\d)?)?|status(?:[_ ]code)?|code)[\s":=]+(?:{codes})\b', s
    )
    if status("401|403") or any(x in s for x in (
        "not logged in", "unauthorized", "authentication", "api key", "api_key", "auth token"
    )):
        return "没有拿到有效的登录或模型权限。"
    if status("429") or any(x in s for x in (
        "quota", "rate limit", "too many requests", "insufficient credits", "insufficient balance"
    )):
        return "服务报告用量、余额或频率限制。"
    if any(x in s for x in ("connection", "network", "could not resolve", "timed out", "timeout")):
        return "连接或模型服务没有正常返回。"
    return "Agent 没有返回有效的完成事件。"

def run_agent(argv, *, input, cwd, env):
    """Run each local Agent in its own process group on macOS and Linux."""
    with subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(input=input, timeout=AGENT_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise
        return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)

APPROVAL_METHODS = {
    "item/commandExecution/requestApproval": "command",
    "execCommandApproval": "command",
    "item/fileChange/requestApproval": "fileChange",
    "applyPatchApproval": "fileChange",
    "item/permissions/requestApproval": "permissions",
}

# Methods whose response is a simple accept/decline decision.  A permissions
# request needs a granted-permission profile, so voice approval never fakes one.
VOICE_APPROVAL_METHODS = {
    "item/commandExecution/requestApproval": "command",
    "execCommandApproval": "command",
    "item/fileChange/requestApproval": "fileChange",
    "applyPatchApproval": "fileChange",
}

FINAL_PHASES = (None, "final_answer")
APPROVALS_DIR = "approvals"
JOB_ID_PATTERN = re.compile(r"[A-Za-z0-9-]{1,64}")


class AppServerUnavailable(Exception):
    """The app-server could not be started or initialized."""


def approval_folder(root, job_id):
    """The private per-job folder the app and broker exchange a decision in."""
    if not JOB_ID_PATTERN.fullmatch(str(job_id)):
        raise ValueError("bad job id")
    return Path(root) / str(job_id)


def ensure_private_dir(path):
    Path(path).mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def read_approval_decision(root, job_id, approval_id):
    """Return (decision, path) for a matching decision, else (None, None).

    A decision for another request id is left in place, not applied: the
    broker may still be holding the previous request while the app answers
    the next one, and that decision must survive until its own wait arrives.
    """
    try:
        path = approval_folder(root, job_id) / "decision.json"
    except ValueError:
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    if not isinstance(data, dict) or str(data.get("approvalID")) != str(approval_id):
        return None, None
    decision = data.get("decision")
    if decision not in ("accept", "decline"):
        try:
            path.unlink()
        except OSError:
            pass
        return None, None
    return decision, path


def _params(message):
    value = message.get("params")
    return value if isinstance(value, dict) else {}


def _turn_items(turn):
    items = turn.get("items")
    return items if isinstance(items, list) else []


def _final_answer(items):
    answer = ""
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") != "agentMessage":
            continue
        if item.get("phase") not in FINAL_PHASES:
            continue
        text = item.get("text")
        if isinstance(text, str) and text.strip():
            answer = text.strip()
    return answer


class Turn:
    """Replays app-server messages into relay job updates.

    The class is deliberately free of IO so the protocol contract can be tested
    with a synthetic transcript.
    """

    def __init__(self):
        self.thread_id = ""
        self.turn_id = ""
        self.answer = ""
        self.delta_answer = ""
        self.final_seen = False
        self.error = ""
        self.terminal = None  # "done" / "failed"
        self.approvals = []
        self.seen_approvals = set()
        self.pending = None  # the approval request the turn is waiting on

    def request_initialize(self, request_id=1):
        return {
            "jsonrpc": "2.0", "id": request_id, "method": "initialize",
            "params": {"clientInfo": {"name": "agent-voice-relay", "version": "0.1"}},
        }

    def request_thread(self, request_id, cwd, session, sandbox, approval):
        """Start a new thread or resume the stored one."""
        params = {
            "cwd": cwd,
            "approvalPolicy": approval,
            "sandbox": sandbox,
        }
        if session:
            return {
                "jsonrpc": "2.0", "id": request_id, "method": "thread/resume",
                "params": {**params, "threadId": session},
            }
        return {"jsonrpc": "2.0", "id": request_id, "method": "thread/start", "params": params}

    def read_thread(self, message):
        body = message.get("result") if isinstance(message.get("result"), dict) else _params(message)
        thread = body.get("thread") if isinstance(body.get("thread"), dict) else {}
        value = thread.get("id") or thread.get("sessionId")
        return value if isinstance(value, str) else ""

    def read_turn_id(self, message):
        body = message.get("result") if isinstance(message.get("result"), dict) else _params(message)
        turn = body.get("turn") if isinstance(body.get("turn"), dict) else {}
        value = turn.get("id")
        return value if isinstance(value, str) else ""

    def request_turn(self, request_id, text):
        return {
            "jsonrpc": "2.0", "id": request_id, "method": "turn/start",
            "params": {"threadId": self.thread_id, "input": [{"type": "text", "text": text}]},
        }

    def _approval_text(self, method, params):
        kind = APPROVAL_METHODS[method]
        command = params.get("command")
        if isinstance(command, list):
            command = " ".join(str(part) for part in command)
        command = command if isinstance(command, str) else ""
        reason = params.get("reason")
        reason = reason if isinstance(reason, str) else ""
        if not reason and kind == "fileChange" and isinstance(params.get("grantRoot"), str):
            reason = "需要写入 " + params["grantRoot"]
        return kind, command.strip(), reason.strip()

    def approval_response(self, decision):
        """Build the JSON-RPC response for the current wait, or None.

        Only a request whose response shape is fully known (command and file
        change approvals) may be answered.  Everything else is left for the
        window instead of guessing a payload.
        """
        if not self.pending or decision not in ("accept", "decline"):
            return None
        method = self.pending.get("method")
        if method not in VOICE_APPROVAL_METHODS:
            return None
        if method in ("item/commandExecution/requestApproval",
                      "item/fileChange/requestApproval"):
            value = "accept" if decision == "accept" else "decline"
        else:
            value = "approved" if decision == "accept" else {"denied": {"rejection": "用户拒绝"}}
        return {"jsonrpc": "2.0", "id": self.pending.get("id"),
                "result": {"decision": value}}

    def handle(self, message):
        """Return relay updates for one server message.  Never replies by itself."""
        updates = []
        method = message.get("method")
        params = _params(message)

        if method == "turn/started":
            self.turn_id = self.read_turn_id(message) or self.turn_id
            updates.append({"state": "running", "session": self.thread_id, "turn": self.turn_id})
            return updates

        if method == "item/agentMessage/delta":
            text = params.get("delta")
            if isinstance(text, str):
                self.delta_answer += text
            return updates

        if method == "item/completed":
            item = params.get("item")
            if isinstance(item, dict) and item.get("type") == "agentMessage":
                if item.get("phase") in FINAL_PHASES:
                    text = item.get("text")
                    if isinstance(text, str) and text.strip():
                        self.answer = text.strip()
                        self.final_seen = True
            return updates

        if method == "error":
            error = params.get("error") if isinstance(params.get("error"), dict) else {}
            message_text = error.get("message")
            if isinstance(message_text, str) and message_text.strip():
                self.error = message_text.strip()
            return updates

        if method == "turn/completed":
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            self.turn_id = turn.get("id") or self.turn_id
            status = turn.get("status")
            error = turn.get("error") if isinstance(turn.get("error"), dict) else {}
            message_text = error.get("message")
            if isinstance(message_text, str) and message_text.strip():
                self.error = message_text.strip()
            answer = _final_answer(_turn_items(turn))
            if answer:
                self.answer = answer
                self.final_seen = True
            elif not self.final_seen and self.delta_answer.strip():
                self.answer = self.delta_answer.strip()
            if status == "completed":
                self.terminal = "done"
                updates.append({"state": "done", "session": self.thread_id,
                                "answer": self.answer.strip()})
            elif status == "failed":
                self.terminal = "failed"
                updates.append({"state": "failed", "session": self.thread_id,
                                "error": self.error})
            elif status == "interrupted":
                self.terminal = "failed"
                updates.append({"state": "failed", "session": self.thread_id,
                                "error": self.error or "这次任务被中断了。"})
            return updates

        if method in APPROVAL_METHODS and "id" in message:
            kind, command, reason = self._approval_text(method, params)
            key = (str(message.get("id")), kind, command)
            if key in self.seen_approvals:
                return updates
            self.seen_approvals.add(key)
            approval = {"id": message.get("id"), "kind": kind,
                        "command": command, "reason": reason}
            self.approvals.append(approval)
            self.pending = {"id": message.get("id"), "method": method, "kind": kind}
            updates.append({"state": "waiting", "session": self.thread_id,
                            "approvalID": str(message.get("id")),
                            "approvalKind": kind, "approvalCommand": command,
                            "approvalReason": reason})
            return updates

        # Other server requests (for example a tool asking for user input) are
        # reported but left unanswered: their response shape is not known here.
        if "id" in message and "method" in message:
            reason = params.get("reason")
            reason = reason if isinstance(reason, str) else str(method)
            key = (str(message.get("id")), "request", "")
            if key not in self.seen_approvals:
                self.seen_approvals.add(key)
                self.pending = {"id": message.get("id"), "method": method, "kind": "request"}
                updates.append({"state": "waiting", "session": self.thread_id,
                                "approvalID": str(message.get("id")),
                                "approvalKind": "request", "approvalCommand": "",
                                "approvalReason": reason.strip()})
        return updates


def _launch(cli, sandbox, approval, cwd, env):
    command = [
        str(cli), "app-server",
        "-c", "mcp_servers={}",
        "-c", f'approval_policy="{approval}"',
        "-c", f'sandbox_mode="{sandbox}"',
    ]
    return subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env,
        start_new_session=True, bufsize=1,
    )


def appserver_approval_policy(env=None):
    """Voice approval needs on-request; exec keeps its own -a never."""
    source = env if isinstance(env, dict) else os.environ
    return source.get("RELAY_APPROVAL_POLICY") or "on-request"


def _reader(stream, lines):
    try:
        for line in stream:
            lines.put(line)
    except (OSError, ValueError):
        pass
    finally:
        lines.put(None)


def run_appserver(prompt, *, cli, cwd, session="", sandbox="read-only", approval=None,
        timeout=290, on_update=None, env=None, popen=None, job_id="", approvals=None):
    """Host one Codex turn and return {"state", "session", "answer", "error"}.

    Raises AppServerUnavailable when the transport cannot be initialized; the
    caller may then fall back to its stable runner.  Turn-level failures are
    returned as state="failed" with the server's message.  When `approvals`
    points at the private decision folder, an explicit accept/decline written
    by the app for the current request id is the only thing ever answered.
    """
    if approval is None:
        approval = appserver_approval_policy(env)
    turn = Turn()
    try:
        process = (popen or _launch)(cli, sandbox, approval, cwd, env)
    except OSError as error:
        raise AppServerUnavailable(str(error)) from error
    lines = queue.Queue()
    threading.Thread(target=_reader, args=(process.stdout, lines), daemon=True).start()
    deadline = time.monotonic() + max(1, timeout)
    request_id = 0
    initialized = False
    thread_requested = False
    turn_requested = False
    last_error = ""
    waiting = False
    answered = set()
    approvals_ready = False

    def send(payload):
        try:
            process.stdin.write(json.dumps(payload) + "\n")
            process.stdin.flush()
        except (BrokenPipeError, OSError):
            raise AppServerUnavailable("app-server 已退出。")

    def update(fields):
        if on_update:
            on_update(fields)

    def finish(state, **fields):
        result = {"state": state, "session": turn.thread_id or session,
                  "answer": "", "error": ""}
        result.update(fields)
        return result

    try:
        request_id += 1
        send(turn.request_initialize(request_id))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if waiting:
                    return finish("failed",
                                  error="等待批准超过等待时间；没有自动批准，也没有执行命令。")
                return finish("failed", error="超过等待时间，未收到完成结果。")
            # The app and the broker are separate processes.  A decision is
            # only honoured when it names the request id currently being
            # waited on, and the request id is answered at most once.
            if approvals and job_id and turn.pending is not None:
                if not approvals_ready:
                    try:
                        ensure_private_dir(approvals)
                        ensure_private_dir(approval_folder(approvals, job_id))
                    except (OSError, ValueError):
                        pass
                    approvals_ready = True
                decision, decision_path = read_approval_decision(
                    approvals, job_id, turn.pending.get("id"))
                if decision:
                    key = str(turn.pending.get("id"))
                    payload = None if key in answered else turn.approval_response(decision)
                    if payload is not None:
                        send(payload)
                        answered.add(key)
                        waiting = False
                    try:
                        decision_path.unlink()
                    except OSError:
                        pass
            try:
                poll = 0.2 if approvals and job_id and turn.pending is not None else 1.0
                line = lines.get(timeout=min(remaining, poll))
            except queue.Empty:
                if process.poll() is not None and not lines.qsize():
                    if not initialized:
                        raise AppServerUnavailable("app-server 没有完成初始化。")
                    return finish("failed", error=last_error or "app-server 没有返回完成事件。")
                continue
            if line is None:
                if not initialized:
                    raise AppServerUnavailable("app-server 没有完成初始化。")
                return finish("failed", error=last_error or "app-server 已退出，没有返回完成事件。")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue

            method = message.get("method")
            # Server responses carry our request id and a result or error.
            if method is None and "id" in message:
                response_id = message.get("id")
                if response_id == 1:
                    if "error" in message:
                        raise AppServerUnavailable("app-server 拒绝了初始化。")
                    initialized = True
                    send({"jsonrpc": "2.0", "method": "initialized"})
                    request_id += 1
                    send(turn.request_thread(request_id, cwd, session, sandbox, approval))
                    thread_requested = True
                elif thread_requested and not turn.thread_id and "result" in message:
                    thread_id = turn.read_thread(message)
                    if not thread_id:
                        raise AppServerUnavailable("app-server 没有返回会话。")
                    if session and thread_id != session:
                        return finish("failed", error="Agent 返回的会话不是原会话，未采用这次结果。")
                    turn.thread_id = thread_id
                    update({"state": "running", "session": thread_id})
                    request_id += 1
                    send(turn.request_turn(request_id, prompt))
                    turn_requested = True
                elif thread_requested and not turn.thread_id and "error" in message:
                    raise AppServerUnavailable("app-server 无法打开会话。")
                elif turn_requested and "error" in message:
                    error = message.get("error")
                    text = error.get("message") if isinstance(error, dict) else ""
                    return finish("failed", error=text or "app-server 拒绝了这个任务。")
                # Responses to initialize/thread/turn carry no extra state here.
                continue

            if method == "error":
                params = _params(message)
                error = params.get("error") if isinstance(params.get("error"), dict) else {}
                text = error.get("message")
                if isinstance(text, str) and text.strip():
                    last_error = text.strip()

            for fields in turn.handle(message):
                if fields.get("state") == "waiting":
                    waiting = True
                else:
                    waiting = False
                update(fields)
            if turn.terminal == "done":
                text = turn.answer.strip()
                if not text:
                    return finish("failed", error="Agent 没有返回可播报的完成内容。")
                return finish("done", answer=text)
            if turn.terminal == "failed":
                return finish("failed", error=turn.error)
    finally:
        try:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        for stream in (process.stdin, process.stdout, process.stderr):
            try:
                stream.close()
            except (OSError, ValueError):
                pass


def failure_text(raw):
    """Prefer a specific failure reason over the generic missing-terminal text."""
    raw = (raw or "").strip()
    if not raw:
        return "Agent 没有返回有效的完成事件。"
    if re.search(r"[一-鿿]", raw):
        return raw[:200]
    friendly = friendly_failure("", raw)
    if friendly == "Agent 没有返回有效的完成事件。":
        return "Agent 报告：" + raw[:180]
    return friendly

def apply_update(current, path):
    """Write an intermediate app-server state without dropping earlier fields."""
    def apply(fields):
        for key in ("state", "session", "answer", "error", "approvalID",
                    "approvalKind", "approvalCommand", "approvalReason"):
            if key in fields and fields[key] is not None:
                current[key] = fields[key]
        if current.get("state") != "waiting":
            current["approvalID"] = ""
            current["approvalKind"] = ""
            current["approvalCommand"] = ""
            current["approvalReason"] = ""
        atomic(path, current)
    return apply

def dispatch_codex(prompt, session, env, cwd, emit, job_id=""):
    """Host a Codex turn through app-server when asked, else use exec --json."""
    if CODEX_EVENTS == "app-server":
        try:
            outcome = run_appserver(
                prompt, cli=CLI["codex"], cwd=str(cwd), session=session,
                timeout=AGENT_TIMEOUT_SECONDS, on_update=emit, env=env,
                job_id=job_id, approvals=ROOT / APPROVALS_DIR if job_id else None,
            )
        except AppServerUnavailable:
            # The transport could not initialize; keep the stable exec path so
            # a task is not silently lost. A turn-level failure is not retried.
            pass
        else:
            return outcome
    result = run_agent(command("codex", session), input=prompt, cwd=cwd, env=env)
    final = decode("codex", result.stdout, result.returncode)
    if final and session and final[0] and final[0] != session:
        return {"state": "failed", "session": session, "answer": "",
                "error": "Agent 返回的会话不是原会话，未采用这次结果。"}
    if final:
        return {"state": "done", "session": final[0] or session, "answer": final[1][:150000],
                "error": ""}
    return {"state": "failed", "session": session, "answer": "",
            "error": failure_text(friendly_failure(result.stdout, result.stderr))}

def main():
    args = sys.argv[1:]
    demo = args[:1] == ["--offline-demo"]
    if demo:
        if ROOT.name != ".relay-beta":
            raise SystemExit("Offline demo is only available in the beta runtime.")
        args = args[1:]
    if len(args) != 3:
        raise SystemExit(1)
    ident,agent,session=args
    if demo:
        session = ""
    if not re.fullmatch(r"[a-fA-F0-9-]{36}",ident) or agent not in CLI: raise SystemExit(1)
    jobs=ROOT/("jobs-demo" if demo else "jobs")
    jobs.mkdir(mode=0o700,exist_ok=True)
    path=jobs/(ident+".json")
    prompt=sys.stdin.read(MAX_PROMPT_CHARS + 1)
    current={"id":ident,"agent":agent,"session":session,"state":"running","time":time.time(),
             "answer":"","error":"","approvalID":"","approvalKind":"",
             "approvalCommand":"","approvalReason":""}
    if len(prompt) > MAX_PROMPT_CHARS:
        current.update(state="failed",error="这次请求过长，未交给 Agent。请分成几段再说。")
        atomic(path,current)
        return
    atomic(path,current)
    if demo:
        time.sleep(DEMO_DELAY_SECONDS)
        current.update(state="done", answer="离线演示完成。这是一条固定测试回复，没有调用真实 Agent。")
        atomic(path,current)
        return
    try:
        os.umask(0o077)
        env={k:v for k,v in os.environ.items() if k not in ("HERMES_KANBAN_TASK","HERMES_ACCEPT_HOOKS","HERMES_YOLO","CLAUDE_CODE_ENTRYPOINT")}
        env["PATH"]="/opt/homebrew/bin:"+str(Path.home()/".local/bin")+":/usr/bin:/bin:/usr/sbin:/sbin"
        if agent == "codex":
            outcome=dispatch_codex(prompt,session,env,ROOT/"workspace",apply_update(current,path),ident)
            current.update(state=outcome["state"],session=outcome["session"],
                           answer=outcome["answer"],
                           error=outcome["error"] if outcome["state"]=="done"
                                 else failure_text(outcome["error"]))
        else:
            result=run_agent(command(agent,session),input=prompt,cwd=ROOT/"workspace",env=env)
            final=decode(agent,result.stdout,result.returncode)
            if final and session and final[0] and final[0] != session:
                current.update(state="failed",error="Agent 返回的会话不是原会话，未采用这次结果。")
            elif final:
                current.update(state="done",session=final[0] or session,answer=final[1][:150000])
            else:
                current.update(state="failed",error=friendly_failure(result.stdout, result.stderr))
    except subprocess.TimeoutExpired: current.update(state="failed",error="超过等待时间，未收到完成结果。")
    except (OSError,ValueError): current.update(state="failed",error="本机 Agent 无法启动。")
    finally: atomic(path,current)

if __name__=="__main__": main()
