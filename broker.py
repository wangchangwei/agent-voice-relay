from pathlib import Path
import json, os, re, subprocess, sys, tempfile, time

ROOT=Path(__file__).resolve().parent
CLI={"codex":Path("/opt/homebrew/bin/codex"),"claude":Path.home()/".local/bin/claude","hermes":Path.home()/".local/bin/hermes"}

def decode(agent,out,returncode):
    if returncode: return None
    events=[]
    for line in out.splitlines():
        try:
            row=json.loads(line)
            if isinstance(row,dict): events.append(row)
        except ValueError: pass
    sid=""; answer=""
    if agent=="codex":
        if not any(e.get("type")=="turn.completed" for e in events) or any(e.get("type") in ("turn.failed","error") for e in events): return None
        for e in events:
            if e.get("type")=="thread.started": sid=e.get("thread_id","")
            i=e.get("item",{})
            if e.get("type")=="item.completed" and i.get("type")=="agent_message": answer=i.get("text","")
    else:
        for e in events:
            if e.get("type")=="result" and not e.get("is_error") and not e.get("exit_code") and not e.get("error"):
                sid=e.get("session_id","")
                answer=e.get("result" if agent=="claude" else "text","")
    if isinstance(answer,str) and answer.strip() and isinstance(sid,str): return sid,answer.strip()
    return None

def command(agent,session):
    if session and not re.fullmatch(r"[A-Za-z0-9_-]{1,180}",session): raise ValueError("bad session")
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

def friendly_failure(out):
    s=out.lower()
    if "read no profile default" in s or "invalid_params" in s: return "当前 Hermes 隔离连接无法使用其已配置的模型。"
    if any(x in s for x in ("not logged in","unauthorized","authentication","api key","api_key","login","401","403","auth token")): return "没有拿到有效的登录或模型权限。"
    if any(x in s for x in ("quota","rate limit","429","credits","insufficient")): return "服务报告用量、余额或频率限制。"
    if any(x in s for x in ("connection","network","could not resolve","timed out","timeout")): return "连接或模型服务没有正常返回。"
    return "Agent 没有返回有效的完成事件。"

def main():
    ident,agent,session=sys.argv[1:]
    if not re.fullmatch(r"[a-fA-F0-9-]{36}",ident) or agent not in CLI: raise SystemExit(1)
    jobs=ROOT/"jobs"
    jobs.mkdir(mode=0o700,exist_ok=True)
    path=jobs/(ident+".json")
    prompt=sys.stdin.read(15000)
    current={"id":ident,"agent":agent,"session":session,"state":"running","time":time.time(),"answer":"","error":""}
    atomic(path,current)
    try:
        os.umask(0o077)
        env={k:v for k,v in os.environ.items() if k not in ("HERMES_KANBAN_TASK","HERMES_ACCEPT_HOOKS","HERMES_YOLO","CLAUDE_CODE_ENTRYPOINT")}
        env["PATH"]="/opt/homebrew/bin:"+str(Path.home()/".local/bin")+":/usr/bin:/bin:/usr/sbin:/sbin"
        result=subprocess.run(command(agent,session),input=prompt,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf-8",errors="replace",cwd=ROOT/"workspace",env=env,timeout=290)
        final=decode(agent,result.stdout,result.returncode)
        if final:
            current.update(state="done",session=final[0] or session,answer=final[1][:150000])
        else:
            current.update(state="failed",error=friendly_failure(result.stdout+result.stderr))
    except subprocess.TimeoutExpired: current.update(state="failed",error="超过等待时间，未收到完成结果。")
    except (OSError,ValueError): current.update(state="failed",error="本机 Agent 无法启动。")
    finally: atomic(path,current)

if __name__=="__main__": main()
