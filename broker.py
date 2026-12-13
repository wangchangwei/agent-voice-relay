from pathlib import Path
import json, os, re, signal, subprocess, sys, tempfile, time

MAX_PROMPT_CHARS = 15000
AGENT_TIMEOUT_SECONDS = 290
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
    current={"id":ident,"agent":agent,"session":session,"state":"running","time":time.time(),"answer":"","error":""}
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
