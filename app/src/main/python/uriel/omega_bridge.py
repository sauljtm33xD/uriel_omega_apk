"""Connect authenticated OMEGA runtime to original APEX tools.
No role, callable, path to state or approval is supplied by the model.
"""
import json
from pathlib import Path
from stmeo import SecurityError
from omega.memory import Memory as OmegaMemory
from omega.tools import Tool, Registry, default_registry
from omega.runtime import Runtime
from omega.util import strict_json
from .tools import ToolRegistry
from .security import Role, Authorizer
from .workspace import Workspace
from .memory import Memory
from .audit import AuditLog
from .config import Config

SPECS = {
    "listar_directorio": ("uriel_list", {"ruta"}, 'List workspace; text JSON {"ruta":"."}'),
    "leer_archivo": ("uriel_read", {"ruta"}, 'Read workspace text; text JSON {"ruta":"file.txt"}'),
    "escribir_archivo": ("uriel_write", {"ruta","contenido"}, 'Write workspace text; text JSON {"ruta":"file.txt","contenido":"text"}'),
    "estado_vm": ("uriel_vm_status", set(), "Query configured VM; text JSON {}"),
    "ejecutar_vm": ("uriel_vm_execute", {"argv"}, 'Run original allowlisted VM command; text JSON {"argv":["python3","--version"]}'),
    "subir_vm": ("uriel_vm_upload", {"ruta_local","ruta_remota"}, "Upload; text JSON with ruta_local and ruta_remota"),
    "descargar_vm": ("uriel_vm_download", {"ruta_local","ruta_remota"}, "Download; text JSON with ruta_local and ruta_remota"),
}

def check_roots(workspace, state):
    root,private=Path(workspace).expanduser().resolve(),Path(state).expanduser().resolve()
    if root==private or root in private.parents or private in root.parents:
        raise SecurityError("Workspace and private state must be disjoint")
    return root

def build_integrated_runtime(engine,token,router,workspace,*,approval=None,vm=None,
                             max_steps=5,max_seconds=90,auto_read=False,config=None):
    cfg=config or Config()
    root=check_roots(workspace,engine.directory)
    with engine.tx() as c:
        identity=engine._identity(c,token)
        actor=identity["name"]; role=Role(identity["role"])
    # Prior original logs now live outside the tool-visible workspace.
    original=ToolRegistry(Workspace(root,cfg.max_file_bytes),Authorizer(role),
                          AuditLog(engine.directory/f"uriel-{actor}-audit.jsonl"),
                          Memory(engine.directory/f"uriel-{actor}-memory.sqlite3"),
                          (lambda prompt: approval({"original_apex_confirmation":prompt}) is True) if approval else None,
                          vm,cfg.max_transfer_bytes)
    mem=OmegaMemory(engine,token)
    tools=list(default_registry(mem).registered())
    def bind(name,keys):
        def handler(text):
            args=strict_json(text)
            if type(args) is not dict or set(args)!=keys: raise ValueError("Invalid original APEX arguments")
            for key in ("ruta","ruta_local"):
                if key in args:
                    if type(args[key]) is not str: raise ValueError("Invalid local path")
                    # Legacy state might still exist in a previously used workspace.
                    if any(part in {"uriel_memory.sqlite3","audit.jsonl"} or part.startswith(".stmeo") for part in Path(args[key]).parts):
                        raise SecurityError("Internal state is not a workspace resource")
            result=original.execute({"herramienta":name,"argumentos":args})
            if not result.ok: raise SecurityError(result.output[:1000] or "Original APEX rejected or failed operation")
            return {"ok":True,"output":result.output[:3500]}
        return handler
    for name,(operation,keys,description) in SPECS.items():
        # VM tools always registered so they are visible; without VM they
        # return their real "VM no configurada" error, never simulated.
        tools.append(Tool(name,operation,description,bind(name,keys)))
    return Runtime(engine,token,router,Registry(tools),mem,approve=approval,
                   max_steps=max_steps,max_seconds=max_seconds,auto_read=auto_read)
