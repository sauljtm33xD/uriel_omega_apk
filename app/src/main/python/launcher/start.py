"""Termux/Linux foreground launcher; only starts local existing models."""
import argparse
from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

class LaunchError(RuntimeError):
    pass

def api(port,path,payload=None,timeout=5,host="127.0.0.1"):
    conn=http.client.HTTPConnection(host,port,timeout=timeout)
    try:
        body=None if payload is None else json.dumps(payload).encode()
        conn.request("GET" if payload is None else "POST",path,body,{"Content-Type":"application/json"})
        r=conn.getresponse()
        if r.status != 200: raise LaunchError(f"HTTP {r.status} ({path})")
        raw=r.read(262145)
        if len(raw)>262144: raise LaunchError("API response exceeded limit")
        return json.loads(raw)
    except (OSError,http.client.HTTPException,ValueError) as exc:
        raise LaunchError(f"API not ready at {host}:{port}") from exc
    finally:
        conn.close()

def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1",port),timeout=1): return True
    except OSError: return False

@dataclass(frozen=True)
class Settings:
    home: Path
    project: Path
    state: Path
    workspace: Path
    user: str="operador"
    ollama_model: str=""
    gguf: str=""
    llama_bin: str=""
    ollama_port: int=11434
    llama_port: int=8080
    startup_wait: int=120
    probe_timeout: int=120

def candidates(settings,provider):
    if provider=="ollama":
        binary=shutil.which("ollama")
        return [binary,"serve"] if binary else None
    binary=settings.llama_bin or shutil.which("llama-server") or str(settings.home/"llama.cpp/build/bin/llama-server")
    file=Path(settings.gguf).expanduser() if settings.gguf else settings.home/"models/qwen2.5-coder-3b-instruct-q4_k_m.gguf"
    if not file.is_file() and not settings.gguf:
        files=sorted((settings.home/"models").glob("*.gguf"))
        if len(files)==1: file=files[0]
    if not Path(binary).is_file() or not os.access(binary,os.X_OK) or not file.is_file(): return None
    return [binary,"-m",str(file.resolve()),"--host","127.0.0.1","--port",str(settings.llama_port),
            "-c","2048","-ngl","0","-t","4","--alias","local"]

def choose_model(provider,data,preferred):
    if type(data) is not dict: raise LaunchError("Unexpected model listing")
    raw=data.get("models" if provider=="ollama" else "data")
    if not isinstance(raw,list): raise LaunchError("Model list missing")
    key="name" if provider=="ollama" else "id"
    names=[x[key] for x in raw if type(x) is dict and type(x.get(key)) is str and 0<len(x[key])<=160]
    if preferred:
        if preferred not in names: raise LaunchError("Configured model not installed: "+preferred)
        return preferred
    if not names: raise LaunchError("No installed model found; no download attempted")
    if provider=="llama_cpp": return "local" if "local" in names else names[0]
    for model in ("qwen2.5-coder:3b","qwen2.5-coder:7b","qwen2.5-coder:1.5b"):
        if model in names: return model
    raise LaunchError("No preferred Qwen model installed. Set URIEL_OLLAMA_MODEL to an exact listed name.")

def probe(provider,port,model,timeout):
    payload={"model":model,"messages":[{"role":"user","content":"Say OK."}],"stream":False}
    if provider=="ollama":
        payload["options"]={"num_predict":16,"temperature":0}
        payload["keep_alive"]="2m"
        path="/api/chat"
    else:
        payload.update(max_tokens=16,temperature=0)
        path="/v1/chat/completions"
    result=api(port,path,payload,timeout)
    try:
        content=result["message"]["content"] if provider=="ollama" else result["choices"][0]["message"]["content"]
        if not isinstance(content,str) or not content.strip(): raise ValueError()
    except (KeyError,IndexError,ValueError,TypeError) as exc:
        raise LaunchError("Server answered but returned no model text") from exc

def stop_owned(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try: process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=5)

def start_provider(settings,provider,logs):
    port=settings.ollama_port if provider=="ollama" else settings.llama_port
    path="/api/tags" if provider=="ollama" else "/v1/models"
    process=None
    try:
        if port_open(port):
            print(f"[INFO] Reusing existing {provider} server; will not stop it",flush=True)
        else:
            cmd=candidates(settings,provider)
            if cmd is None: raise LaunchError("Server executable or local GGUF not found")
            env=os.environ.copy()
            if provider=="ollama":
                env.update(OLLAMA_HOST=f"127.0.0.1:{port}",OLLAMA_MAX_LOADED_MODELS="1",OLLAMA_NUM_PARALLEL="1",OLLAMA_KEEP_ALIVE="2m")
            with (logs/f"{provider}.log").open("w") as log:
                try: process=subprocess.Popen(cmd,env=env,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
                except OSError as exc: raise LaunchError("Unable to start local server") from exc
            print(f"[INFO] Started {provider}; waiting for local API",flush=True)
        end=time.monotonic()+settings.startup_wait
        while True:
            if process is not None and process.poll() is not None: raise LaunchError(f"{provider} exited; inspect {logs/provider}.log")
            try: listing=api(port,path)
            except LaunchError:
                if time.monotonic()>=end: raise LaunchError(f"{provider} readiness timed out")
                time.sleep(1); continue
            break
        model=choose_model(provider,listing,settings.ollama_model if provider=="ollama" else "")
        print(f"[INFO] Verifying actual inference: {model}",flush=True)
        probe(provider,port,model,settings.probe_timeout)
        print(f"[OK] {provider} / {model} / 127.0.0.1:{port}",flush=True)
        return process,model,port
    except BaseException:
        stop_owned(process)
        raise

def launch(settings,provider,logs,check=False,web=False):
    if provider=="auto":
        # Prefer already-running API; else the known small GGUF.
        order=["llama_cpp","ollama"]
        if port_open(settings.ollama_port) and not port_open(settings.llama_port):
            order.reverse()
        # Do not start a second server while another local API is already up.
        live=[p for p in order if port_open(settings.llama_port if p=="llama_cpp" else settings.ollama_port)]
        if live: order=live
    else:
        order=[provider]
        other=settings.llama_port if provider=="ollama" else settings.ollama_port
        selected=settings.ollama_port if provider=="ollama" else settings.llama_port
        if not port_open(selected) and port_open(other):
            raise LaunchError("Other model server already running. Stop it yourself, then retry.")
    failures=[]
    for name in order:
        try: process,model,port=start_provider(settings,name,logs)
        except LaunchError as e:
            failures.append(f"{name}: {e}")
            print(f"[FAILED] {failures[-1]}",flush=True)
            continue
        try:
            if check: return 0
            cmd=[sys.executable,str(settings.project/"uriel_apex.py"),"--workspace",str(settings.workspace),
                 "--state",str(settings.state),"--user",settings.user,"--provider",name,
                 "--port",str(port),"--model",model,"--timeout","120","--seconds","300"]
            if web:
                cmd=[sys.executable,"-m","webapp.server","--state",str(settings.state),"--workspace",str(settings.workspace),"--provider",name,"--port",str(port),"--model",model]
            return subprocess.call(cmd,cwd=settings.project)
        finally:
            stop_owned(process)
    raise LaunchError("; ".join(failures))

@contextmanager
def private_lock(directory):
    import fcntl
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    if directory.is_symlink() or directory.stat().st_mode & 0o077:
        raise LaunchError("Launcher directory must be private (chmod 700)")
    with (directory/"launcher.lock").open("a") as f:
        try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise LaunchError("Another launcher session is active")
        try: yield
        finally: fcntl.flock(f,fcntl.LOCK_UN)

def main():
    p=argparse.ArgumentParser(description="U.R.I.E.L. one-touch start")
    p.add_argument("--provider",choices=["auto","ollama","llama_cpp"],default="auto")
    p.add_argument("--check",action="store_true",help="Probe model only; no agent login")
    p.add_argument("--web",action="store_true",help="Open local mobile interface")
    a=p.parse_args()
    home=Path.home()
    project=Path(__file__).resolve().parents[1]
    s=Settings(home,project,Path(os.getenv("URIEL_STATE",str(home/".uriel-omega"))).expanduser(),
        Path(os.getenv("URIEL_WORKSPACE",str(home/"uriel_workspace"))).expanduser(),
        os.getenv("URIEL_USER","operador"),os.getenv("URIEL_OLLAMA_MODEL",""),
        os.getenv("URIEL_GGUF",""),os.getenv("URIEL_LLAMA_BIN",""))
    try:
        with private_lock(home/".uriel-omega-launcher"):
            if not a.check and not (s.state/"state.sqlite3").is_file():
                raise LaunchError("Run install_shortcuts.sh first to create account")
            return launch(s,a.provider,home/".uriel-omega-launcher",a.check,a.web)
    except (LaunchError,OSError,KeyboardInterrupt) as exc:
        print("[ERROR]",exc)
        return 1

if __name__=="__main__": raise SystemExit(main())
