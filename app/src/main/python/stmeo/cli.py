"""Local CLI. No password or session token accepted via command line."""
import argparse
from dataclasses import asdict
from getpass import getpass
import json
from pathlib import Path
from .engine import Engine, SecurityError
from .policy import PolicyError

def new_password():
    first = getpass("Nueva contraseña: ")
    if first != getpass("Repetir contraseña: "):
        raise SecurityError("Passwords do not match")
    return first

def main():
    parser = argparse.ArgumentParser(prog="stmeo")
    parser.add_argument("--state",default=str(Path.home()/".stmeo"))
    parser.add_argument("--policy")
    sub = parser.add_subparsers(dest="cmd",required=True)
    init = sub.add_parser("init"); init.add_argument("name")
    add = sub.add_parser("add-user"); add.add_argument("admin"); add.add_argument("name"); add.add_argument("role",choices=["user","admin"])
    check = sub.add_parser("check"); check.add_argument("name"); check.add_argument("operation"); check.add_argument("resource")
    audit = sub.add_parser("audit"); audit.add_argument("admin")
    args = parser.parse_args()
    try:
        engine = Engine(args.state,args.policy)
        if args.cmd == "init":
            engine.bootstrap(args.name,new_password())
            print("Administrador inicial creado.")
            return 0
        token = engine.login(args.admin if args.cmd in {"add-user","audit"} else args.name,getpass("Contraseña: "))
        try:
            if args.cmd == "add-user":
                engine.create_user(token,args.name,new_password(),args.role)
                print("Usuario creado.")
            elif args.cmd == "check":
                data = asdict(engine.evaluate(token,args.operation,args.resource))
                data.pop("confirmation_id")
                print(json.dumps(data,ensure_ascii=False,indent=2))
                print("Solo evaluación; no se ejecutó ninguna acción.")
            else:
                # Admin identity is checked; audit contents are not disclosed.
                ok,count,head = engine.verify_audit(token)
                print(json.dumps({"valid":ok,"rows":count,"head":head}))
                return 0 if ok else 1
        finally:
            engine.logout(token)
        return 0
    except (SecurityError, PolicyError, OSError, ValueError) as exc:
        print("Error:", exc)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
