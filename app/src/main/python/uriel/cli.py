"""Authenticated U.R.I.E.L. entry point using OMEGA exclusively."""
import argparse
from dataclasses import asdict
from getpass import getpass
import json
from pathlib import Path
from stmeo import Engine, SecurityError
from omega.models import LocalModel, Router
from .config import Config
from .omega_bridge import build_integrated_runtime, check_roots
from .vm_adapter import SSHVirtualMachine

def approve(action):
    try:
        print("\n[APROBACIÓN REQUERIDA]",repr(action))
        return input("Escribe AUTORIZAR: ")=="AUTORIZAR"
    except (EOFError,KeyboardInterrupt):
        return False

def main():
    parser=argparse.ArgumentParser(description="U.R.I.E.L. v8 APEX + OMEGA v3")
    parser.add_argument("--workspace",default="./uriel_workspace")
    parser.add_argument("--state",default=str(Path.home()/".uriel-omega"))
    parser.add_argument("--user",required=True)
    parser.add_argument("--policy")
    parser.add_argument("--provider",choices=["ollama","llama_cpp"],default="ollama")
    parser.add_argument("--model")
    parser.add_argument("--port",type=int)
    parser.add_argument("--fallback-model")
    parser.add_argument("--fallback-provider",choices=["ollama","llama_cpp"],default="llama_cpp")
    parser.add_argument("--fallback-port",type=int)
    parser.add_argument("--steps",type=int,default=5)
    parser.add_argument("--seconds",type=int,default=180)
    parser.add_argument("--timeout",type=int,default=120)
    parser.add_argument("--auto-read",action="store_true")
    parser.add_argument("--use-memory",action="store_true")
    parser.add_argument("--remember",action="store_true")
    parser.add_argument("--once")
    args=parser.parse_args()
    cfg=Config()
    try:
        root=check_roots(args.workspace,args.state)
        engine=Engine(args.state,args.policy)
        token=engine.login(args.user,getpass("Contraseña: "))
        try:
            vm=None
            if cfg.vm_host and cfg.vm_user:
                vm=SSHVirtualMachine(cfg.vm_host,cfg.vm_user,cfg.vm_workspace,cfg.vm_key or None,cfg.vm_port,known_hosts=cfg.vm_known_hosts or None)
            def default_port(provider): return 11434 if provider=="ollama" else 8080
            models=[LocalModel(args.provider,args.model or cfg.default_model,args.port or default_port(args.provider),args.timeout)]
            if args.fallback_model:
                models.append(LocalModel(args.fallback_provider,args.fallback_model,args.fallback_port or default_port(args.fallback_provider),args.timeout))
            rt=build_integrated_runtime(engine,token,Router(models),root,approval=approve,vm=vm,
                max_steps=args.steps,max_seconds=args.seconds,auto_read=args.auto_read,config=cfg)
            print("U.R.I.E.L. v8 APEX + OMEGA v3 | Workspace:",root)
            print("VM:", "configured" if vm else "disabled")
            print("Modo conversación | /accion OBJETIVO para herramientas | /ayuda")
            def run(goal):
                if goal.strip()=="/ayuda":
                    print("Escribe normalmente para conversar. /accion OBJETIVO propone herramientas con aprobación. salir cierra U.R.I.E.L.")
                    return 0
                if goal.strip()=="/accion":
                    print("Uso: /accion OBJETIVO")
                    return 1
                if goal.startswith("/accion "):
                    result=rt.run(goal[len("/accion "):],use_memory=args.use_memory,remember=args.remember)
                else:
                    result=rt.chat(goal,use_memory=args.use_memory,remember=args.remember)
                if result.status=="completed":
                    # Terminal safety: remove control sequences, preserving line breaks.
                    safe="".join(ch for ch in result.answer if ch in "\n\t" or (ch.isprintable() and ord(ch)!=127))
                    print("U.R.I.E.L. > "+safe)
                else:
                    print(json.dumps(asdict(result),ensure_ascii=False))
                return 0 if result.status=="completed" else 1
            if args.once is not None: return run(args.once)
            while True:
                try: goal=input("URIEL > ").strip()
                except (EOFError,KeyboardInterrupt): break
                if goal.lower() in {"salir","exit","quit"}: break
                if goal: run(goal)
            return 0
        finally:
            try: engine.logout(token)
            except SecurityError: pass
    except (Exception,KeyboardInterrupt) as exc:
        print("Error:",type(exc).__name__,str(exc))
        return 1

if __name__=="__main__": raise SystemExit(main())
