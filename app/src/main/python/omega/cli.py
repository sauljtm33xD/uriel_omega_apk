import argparse
from getpass import getpass
import json
from dataclasses import asdict
from pathlib import Path
from stmeo import Engine
from .models import LocalModel, Router
from .memory import Memory
from .tools import default_registry
from .runtime import Runtime
from .sandbox import IsolatedStats, IsolationError

def main():
    p=argparse.ArgumentParser(prog="omega")
    p.add_argument("--state",default=str(Path.home()/".stmeo"))
    p.add_argument("--policy")
    sub=p.add_subparsers(dest="command",required=True)
    run=sub.add_parser("run")
    run.add_argument("user")
    run.add_argument("goal")
    run.add_argument("--provider",choices=["ollama","llama_cpp"],default="ollama")
    run.add_argument("--model",required=True)
    run.add_argument("--port",type=int)
    run.add_argument("--fallback-model")
    run.add_argument("--fallback-provider",choices=["ollama","llama_cpp"],default="llama_cpp")
    run.add_argument("--fallback-port",type=int)
    run.add_argument("--steps",type=int,default=5)
    run.add_argument("--seconds",type=int,default=90)
    run.add_argument("--auto-read",action="store_true")
    run.add_argument("--use-memory",action="store_true")
    run.add_argument("--remember",action="store_true")
    mem=sub.add_parser("memory")
    mem.add_argument("user")
    mem.add_argument("action",choices=["list","add","clear"])
    sub.add_parser("sandbox-check")
    args=p.parse_args()
    try:
        if args.command=="sandbox-check":
            print(json.dumps(IsolatedStats().run("OMEGA sandbox check")))
            return 0
        e=Engine(args.state,args.policy)
        token=e.login(args.user,getpass("Contraseña: "))
        try:
            m=Memory(e,token)
            if args.command=="memory":
                if args.action=="list": print(json.dumps(m.search("",10),ensure_ascii=False))
                elif args.action=="add": m.add(input("Nota (sin secretos): "))
                elif input("Escribe BORRAR para eliminar tus notas: ")=="BORRAR": print("Notas eliminadas:",m.clear())
                return 0
            def port(provider): return 11434 if provider=="ollama" else 8080
            models=[LocalModel(args.provider,args.model,args.port or port(args.provider))]
            if args.fallback_model: models.append(LocalModel(args.fallback_provider,args.fallback_model,args.fallback_port or port(args.fallback_provider)))
            def approve(action):
                print("Solicitud de herramienta:",repr(action))
                return input("Escribe AUTORIZAR para este recurso exacto: ")=="AUTORIZAR"
            rt=Runtime(e,token,Router(models),default_registry(m),m,max_steps=args.steps,max_seconds=args.seconds,approve=approve,auto_read=args.auto_read)
            result=rt.run(args.goal,use_memory=args.use_memory,remember=args.remember)
            print(json.dumps(asdict(result),ensure_ascii=False))
            return 0 if result.status=="completed" else 1
        finally:
            e.logout(token)
    except Exception as exc:
        print("Error:",type(exc).__name__,str(exc))
        return 1

if __name__=="__main__":
    raise SystemExit(main())
