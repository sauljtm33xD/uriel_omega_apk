"""Loopback-only U.R.I.E.L. mobile web UI. No network exposure or secrets in browser storage."""
import argparse
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from http.cookies import SimpleCookie
import json
import secrets
import subprocess
import shutil
import threading
import time
from stmeo import Engine, SecurityError
from stmeo.policy import CRITICAL
from omega.models import LocalModel, Router
from uriel.omega_bridge import build_integrated_runtime, check_roots
from uriel.connectors import (ApiModel, ConnectorError, ConnectorStore, MCPClient,
                              ParamikoVM, validate_api_url, validate_mcp_url,
                              validate_private_host)
from launcher.start import api, LaunchError

STATIC=Path(__file__).with_name("static")
FILES={"/":"index.html","/app.css":"app.css","/app.js":"app.js","/manifest.json":"manifest.json","/icon.png":"icon.png"}
MIME={".html":"text/html; charset=utf-8",".css":"text/css; charset=utf-8",".js":"text/javascript; charset=utf-8",".json":"application/manifest+json",".png":"image/png"}

class Session:
    def __init__(self,token,model):
        self.token=token; self.model=model
        self.csrf=secrets.token_urlsafe(32)
        self.lock=threading.RLock(); self.runtime=None
        self.job=None; self.closed=False; self.direct_confirmed=False

class Job:
    def __init__(self):
        self.id=secrets.token_urlsafe(16); self.status="running"
        self.result=None; self.pending=None; self.event=threading.Event()
        self.allowed=False; self.cancelled=False

class App:
    def __init__(self,engine,workspace,provider,model,port,*,host="127.0.0.1",config_path=None,router_factory=None,connectors_path=None):
        self.engine=engine; self.workspace=check_roots(workspace,engine.directory)
        self.provider,self.model,self.port,self.host=provider,model,port,host
        self.config_path=config_path
        self.store=ConnectorStore(connectors_path)
        self.router_factory=router_factory or self._default_router
        self.sessions={}; self.lock=threading.RLock(); self._auto_sid=None
    def _default_router(self,name):
        if self.provider=="openai":
            from omega.models import ModelError
            cfg=self.store.get("api")
            if not cfg.get("base_url"):
                raise ModelError("API de modelos no configurada en Conectores")
            try:
                return Router([ApiModel(cfg["base_url"],cfg.get("api_key",""),name,120)])
            except ConnectorError as exc:
                raise ModelError(str(exc)) from exc
        return Router([LocalModel(self.provider,name,self.port,120,host=self.host)])
    def _vm(self):
        cfg=self.store.get("vm")
        if not cfg.get("host"):
            return None
        try:
            return ParamikoVM(cfg,self.store)
        except ConnectorError:
            return None
    def _reset_runtimes(self):
        with self.lock:
            sessions=list(self.sessions.values())
        for s in sessions:
            with s.lock:
                if not (s.job and s.job.status in {"running","approval"}):
                    s.runtime=None
    def connectors_status(self):
        vm=self.store.get("vm"); mcp=self.store.get("mcp"); api=self.store.get("api")
        return {
            "provider":self.provider,
            "vm":{"configured":bool(vm.get("host")),"host":vm.get("host",""),
                  "port":vm.get("port",22),"user":vm.get("user",""),
                  "workspace":vm.get("workspace",""),
                  "has_password":bool(vm.get("password")),"has_key":bool(vm.get("key")),
                  "host_key_fp":vm.get("host_key_fp","")},
            "mcp":{"configured":bool(mcp.get("url")),"url":mcp.get("url",""),
                   "has_token":bool(mcp.get("token"))},
            "api":{"configured":bool(api.get("base_url")),"base_url":api.get("base_url",""),
                   "model":api.get("model",""),"has_key":bool(api.get("api_key"))},
            "ollama":{"host":self.host,"port":self.port,"model":self.model},
        }
    def save_vm(self,d):
        cfg=self.store.get("vm")
        host=validate_private_host(d.get("host",""))
        user=d.get("user",""); port=d.get("port",22)
        if type(user) is not str or type(port) is not int:
            raise ConnectorError("Usuario/puerto VM inválidos")
        new={"host":host,"user":user,"port":port,
             "workspace":d.get("workspace","") or f"/home/{user}",
             "password":d.get("password") or cfg.get("password",""),
             "key":d.get("key") or cfg.get("key","")}
        if cfg.get("host")!=host or cfg.get("port",22)!=port:
            new.pop("host_key_fp",None)
        elif cfg.get("host_key_fp"):
            new["host_key_fp"]=cfg["host_key_fp"]
        ParamikoVM(new)  # valida todo antes de guardar
        self.store.save("vm",new); self._reset_runtimes()
        return self.connectors_status()["vm"]
    def test_vm(self):
        vm=self._vm()
        if vm is None: raise ConnectorError("VM no configurada")
        result=vm.status()
        return {"ok":result.ok,"output":result.output[:2000]}
    def save_mcp(self,d):
        cfg=self.store.get("mcp")
        url=validate_mcp_url(d.get("url",""))
        self.store.save("mcp",{"url":url,"token":d.get("token") or cfg.get("token","")})
        return self.connectors_status()["mcp"]
    def _mcp_client(self):
        cfg=self.store.get("mcp")
        if not cfg.get("url"): raise ConnectorError("MCP no configurado")
        return MCPClient(cfg["url"],cfg.get("token"))
    def test_mcp(self):
        return {"ok":True,"tools":self._mcp_client().list_tools()}
    def mcp_call(self,name,arguments,confirmed):
        if confirmed is not True:
            return {"ok":False,"needs_confirmation":True,
                    "error":"Acción MCP externa: confirma para ejecutar "+str(name)}
        result=self._mcp_client().call_tool(name,arguments)
        return {"ok":True,"tool":name,"result":result}
    def save_api(self,s,d):
        cfg=self.store.get("api")
        base=validate_api_url(d.get("base_url",""))
        model=d.get("model","")
        if type(model) is not str or not model:
            raise ConnectorError("Modelo API requerido")
        ApiModel(base,"",model)  # valida
        self.store.save("api",{"base_url":base,"model":model,
                               "api_key":d.get("api_key") or cfg.get("api_key","")})
        return self.connectors_status()["api"]
    def test_api(self,d):
        cfg=self.store.get("api")
        base=validate_api_url(d.get("base_url") or cfg.get("base_url",""))
        key=d.get("api_key") or cfg.get("api_key","")
        models=ApiModel(base,key,d.get("model") or cfg.get("model") or "test").list_models()
        return {"ok":True,"models":models}
    def set_provider(self,s,provider):
        if provider not in {"ollama","llama_cpp","openai"}:
            raise ConnectorError("Proveedor inválido")
        with self.lock:
            self.provider=provider
            if provider=="openai":
                cfg=self.store.get("api")
                if cfg.get("model"): self.model=cfg["model"]
            if self.config_path:
                Path(self.config_path).write_text(json.dumps(
                    {"provider":self.provider,"host":self.host,
                     "port":self.port,"model":self.model}))
        with s.lock:
            if s.job and s.job.status in {"running","approval"}:
                raise ValueError("Trabajo en curso")
            s.model=self.model; s.runtime=None
        return {"provider":self.provider,"model":self.model}
    def login(self,user=None,password=None):
        # Sin usuario/contraseña: sesión local automática (orden de Saul).
        token=self.engine.local_session()
        with self.lock:
            for k,s in list(self.sessions.items()):
                try:
                    with self.engine.tx() as c: self.engine._identity(c,s.token)
                except SecurityError: self.sessions.pop(k,None); s.closed=True
            if len(self.sessions)>=8:
                self.engine.logout(token); raise SecurityError("Too many sessions")
            sid=secrets.token_urlsafe(32); self.sessions[sid]=Session(token,self.model)
            return sid,self.sessions[sid]
    def session(self,sid):
        with self.lock: s=self.sessions.get(sid)
        if s and not s.closed:
            try:
                with self.engine.tx() as c: self.engine._identity(c,s.token)
                return s
            except SecurityError:
                with self.lock: self.sessions.pop(sid,None)
        # Sesión local automática única: sin pedir usuario ni contraseña.
        with self.lock:
            auto=self.sessions.get(self._auto_sid)
        if auto and not auto.closed:
            try:
                with self.engine.tx() as c: self.engine._identity(c,auto.token)
                return auto
            except SecurityError:
                pass
        new_sid,new_s=self.login()
        with self.lock: self._auto_sid=new_sid
        return new_s
    def logout(self,sid,s):
        with s.lock:
            s.closed=True
            if s.job: s.job.cancelled=True; s.job.event.set()
        with self.lock: self.sessions.pop(sid,None)
        try: self.engine.logout(s.token)
        except SecurityError: pass
    def model_list(self):
        if self.provider=="openai":
            cfg=self.store.get("api")
            if not cfg.get("base_url"): raise LaunchError("API no configurada")
            try:
                return ApiModel(cfg["base_url"],cfg.get("api_key",""),self.model).list_models()
            except ConnectorError as exc:
                raise LaunchError(str(exc)) from exc
        data=api(self.port,"/api/tags" if self.provider=="ollama" else "/v1/models",host=self.host)
        if type(data) is not dict: raise LaunchError("Invalid model listing")
        key="models" if self.provider=="ollama" else "data"
        field="name" if self.provider=="ollama" else "id"
        listing=data.get(key,[])
        if type(listing) is not list: raise LaunchError("Invalid model listing")
        result=[x[field] for x in listing if isinstance(x,dict) and isinstance(x.get(field),str) and 0<len(x[field])<=160]
        return result[:50]
    def model_config(self):
        return {"provider":self.provider,"host":self.host,"port":self.port,"model":self.model}
    def test_model(self,host,port,provider=None):
        provider=provider or self.provider
        LocalModel(provider,self.model,port,5,host=host)  # valida host/puerto
        data=api(port,"/api/tags" if provider=="ollama" else "/v1/models",host=host)
        if type(data) is not dict: raise LaunchError("Invalid model listing")
        key="models" if provider=="ollama" else "data"
        field="name" if provider=="ollama" else "id"
        listing=data.get(key,[])
        if type(listing) is not list: raise LaunchError("Invalid model listing")
        return [x[field] for x in listing if isinstance(x,dict) and isinstance(x.get(field),str) and 0<len(x[field])<=160][:50]
    def set_model_config(self,s,host,port,model,provider=None):
        provider=provider or self.provider
        LocalModel(provider,model,port,120,host=host)  # valida todo antes de guardar
        with self.lock:
            self.provider,self.host,self.port,self.model=provider,host,port,model
            if self.config_path:
                Path(self.config_path).write_text(json.dumps(
                    {"provider":provider,"host":host,"port":port,"model":model}))
        with s.lock:
            if s.job and s.job.status in {"running","approval"}: raise ValueError("Trabajo en curso")
            s.model=model; s.runtime=None
        return self.model_config()
    def _approval(self,s,action):
        # Direct tool execution from the panel: the user already confirmed
        # in the UI (critical actions require the second confirmation step).
        if getattr(s,"direct_confirmed",False): return True
        with s.lock:
            j=s.job
            if s.closed or not j or j.cancelled: return False
            j.allowed=False; j.event.clear()
            j.pending={"id":secrets.token_urlsafe(16),"action":action}
            j.status="approval"
        j.event.wait(120)
        with s.lock:
            allowed=j.allowed and not j.cancelled and not s.closed
            j.pending=None; j.status="running"
            return allowed
    TOOL_HINTS={
        "text_stats":("Texto libre","Hola U.R.I.E.L."),
        "memory_search":("Texto de búsqueda",""),
        "isolated_stats":("Texto libre (bubblewrap; error real si no existe)","Hola"),
        "listar_directorio":('JSON {"ruta":"."}','{"ruta":"."}'),
        "leer_archivo":('JSON {"ruta":"archivo.txt"}','{"ruta":"archivo.txt"}'),
        "escribir_archivo":('JSON {"ruta":"archivo.txt","contenido":"texto"}','{"ruta":"nota.txt","contenido":"Hola"}'),
        "estado_vm":("JSON {} (configura la VM en Conectores)","{}"),
        "ejecutar_vm":('JSON {"argv":["python3","--version"]} (allowlist)','{"argv":["python3","--version"]}'),
        "subir_vm":('JSON {"ruta_local":"a.txt","ruta_remota":"a.txt"}','{"ruta_local":"a.txt","ruta_remota":"a.txt"}'),
        "descargar_vm":('JSON {"ruta_local":"a.txt","ruta_remota":"a.txt"}','{"ruta_local":"a.txt","ruta_remota":"a.txt"}'),
    }
    def _ensure_runtime(self,s):
        with s.lock:
            if s.runtime is None:
                s.runtime=build_integrated_runtime(self.engine,s.token,self.router_factory(s.model),self.workspace,
                    approval=lambda action:self._approval(s,action),max_seconds=300,vm=self._vm())
            return s.runtime
    def tools_catalog(self,s):
        rt=self._ensure_runtime(s)
        catalog=[]
        for t in rt.registry.catalog():
            hint,example=self.TOOL_HINTS.get(t["name"],("Texto",""))
            catalog.append({**t,"hint":hint,"example":example,
                            "critical":t["operation"] in CRITICAL})
        return catalog
    def run_tool(self,s,name,text,confirmed):
        if type(name) is not str or type(text) is not str or len(text)>800 or type(confirmed) is not bool:
            raise ValueError("Invalid tool input")
        rt=self._ensure_runtime(s)
        action=rt.registry.resolve(name,text)
        if action["operation"] in CRITICAL and not confirmed:
            return {"ok":False,"needs_confirmation":True,
                    "error":"Acción crítica: confirma para ejecutar "+name}
        s.direct_confirmed=confirmed
        try:
            result=rt.gate.run(action,human_confirm=lambda o,r: o==action["operation"] and r==action["resource"])
            return {"ok":True,"tool":name,"result":result}
        except SecurityError as e:
            return {"ok":False,"tool":name,"error":str(e)[:1000]}
        except Exception as e:
            return {"ok":False,"tool":name,"error":f"{type(e).__name__}: {e}"[:1000]}
        finally:
            s.direct_confirmed=False
    def submit(self,s,goal,mode,use_memory,remember):
        if type(goal) is not str or not 1<=len(goal.strip())<=4000 or mode not in {"chat","action"} or type(use_memory) is not bool or type(remember) is not bool:
            raise ValueError("Invalid input")
        with s.lock:
            if s.closed or (s.job and s.job.status in {"running","approval"}): raise ValueError("A task is already active")
            self._ensure_runtime(s)
            j=Job(); s.job=j
            def work():
                try:
                    rt=s.runtime
                    r=rt.chat(goal,use_memory=use_memory,remember=remember) if mode=="chat" else rt.run(goal,use_memory=use_memory,remember=remember)
                    result=asdict(r)
                except Exception:
                    result={"status":"error","answer":"La operación falló. Comprueba la sesión y el servidor local.","steps":0}
                with s.lock:
                    j.result=result; j.pending=None; j.status="done"
            threading.Thread(target=work,daemon=True).start()
            return j.id
    def poll(self,s):
        with s.lock:
            j=s.job
            return None if not j else {"id":j.id,"status":j.status,"pending":j.pending,"result":j.result}
    def respond(self,s,approval_id,allowed):
        with s.lock:
            j=s.job
            if type(allowed) is not bool or not j or j.status!="approval" or not j.pending or not secrets.compare_digest(str(approval_id),j.pending["id"]) or j.event.is_set():
                raise ValueError("Approval unavailable or already used")
            j.allowed=allowed; j.event.set()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    @property
    def app(self): return self.server.app
    def headers_common(self,status,ctype,length,extra=()):
        self.send_response(status); self.send_header("Content-Type",ctype)
        self.send_header("Content-Length",str(length))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for k,v in extra: self.send_header(k,v)
        self.end_headers()
    def reply(self,status,data,extra=()):
        body=json.dumps(data,ensure_ascii=False).encode()
        self.headers_common(status,"application/json; charset=utf-8",len(body),extra)
        self.wfile.write(body)
    def check_host(self):
        return self.headers.get("Host")==f"127.0.0.1:{self.server.server_port}"
    def cookie(self):
        c=SimpleCookie()
        try: c.load(self.headers.get("Cookie",""))
        except Exception: return ""
        return c["uriel_sid"].value if "uriel_sid" in c else ""
    def read_json(self):
        if self.headers.get("Content-Type","").split(";")[0]!="application/json": raise ValueError("JSON required")
        n=int(self.headers.get("Content-Length","0"))
        if not 1<=n<=60000: raise ValueError("Invalid length")
        data=json.loads(self.rfile.read(n))
        if type(data) is not dict: raise ValueError("Object required")
        return data
    def do_GET(self):
        if not self.check_host(): self.reply(403,{"error":"Host rejected"}); return
        try:
            if self.path in FILES:
                path=STATIC/FILES[self.path]; body=path.read_bytes()
                self.headers_common(200,MIME[path.suffix],len(body)); self.wfile.write(body); return
            s=self.app.session(self.cookie())
            if self.path=="/api/session":
                self.reply(200,{"csrf":s.csrf,"provider":self.app.provider,"model":s.model,"port":self.app.port,"host":self.app.host})
            elif self.path=="/api/task": self.reply(200,{"task":self.app.poll(s)})
            elif self.path=="/api/models": self.reply(200,{"models":self.app.model_list()})
            elif self.path=="/api/tools": self.reply(200,{"tools":self.app.tools_catalog(s)})
            elif self.path=="/api/connectors": self.reply(200,self.app.connectors_status())
            elif self.path=="/api/memory":
                from omega.memory import Memory
                self.reply(200,{"notes":Memory(self.app.engine,s.token).search("",10)})
            else: self.reply(404,{"error":"Not found"})
        except SecurityError: self.reply(401,{"error":"Inicia sesión"})
        except (ValueError,LaunchError,OSError): self.reply(503,{"error":"No se pudo consultar el recurso"})
    def do_POST(self):
        if not self.check_host() or self.headers.get("Origin")!=f"http://127.0.0.1:{self.server.server_port}":
            self.reply(403,{"error":"Origen rechazado"}); return
        try:
            d=self.read_json()
            if self.path=="/api/login":
                sid,s=self.app.login()
                self.reply(200,{"csrf":s.csrf,"provider":self.app.provider,"model":s.model,"port":self.app.port,"host":self.app.host},
                    [("Set-Cookie",f"uriel_sid={sid}; Path=/; HttpOnly; SameSite=Strict")]); return
            sid=self.cookie(); s=self.app.session(sid)
            if not secrets.compare_digest(self.headers.get("X-CSRF",""),s.csrf):
                self.reply(403,{"error":"CSRF rejected"}); return
            if self.path=="/api/logout":
                self.app.logout(sid,s); self.reply(200,{"ok":True},[("Set-Cookie","uriel_sid=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")])
            elif self.path=="/api/send":
                if set(d)!={"goal","mode","use_memory","remember"}: raise ValueError()
                self.reply(200,{"id":self.app.submit(s,**d)})
            elif self.path=="/api/approval":
                if set(d)!={"approval_id","allowed"}: raise ValueError()
                self.app.respond(s,**d); self.reply(200,{"ok":True})
            elif self.path=="/api/tool":
                if set(d)!={"name","text","confirmed"}: raise ValueError()
                self.reply(200,self.app.run_tool(s,**d))
            elif self.path=="/api/model":
                if set(d)!={"model"} or type(d["model"]) is not str or d["model"] not in self.app.model_list(): raise ValueError()
                with s.lock:
                    if s.job and s.job.status in {"running","approval"}: raise ValueError()
                    s.model=d["model"]; s.runtime=None
                self.reply(200,{"model":s.model})
            elif self.path=="/api/model-test":
                if not set(d)<={"host","port","provider"} or type(d.get("host")) is not str or type(d.get("port")) is not int: raise ValueError()
                try:
                    models=self.app.test_model(d["host"],d["port"],d.get("provider"))
                    self.reply(200,{"ok":True,"models":models})
                except Exception as exc:
                    self.reply(200,{"ok":False,"error":str(exc) or exc.__class__.__name__})
            elif self.path=="/api/model-config":
                if not {"host","port","model"}<=set(d)<={"host","port","model","provider"}: raise ValueError()
                if type(d["host"]) is not str or type(d["port"]) is not int or type(d["model"]) is not str: raise ValueError()
                cfg=self.app.set_model_config(s,d["host"],d["port"],d["model"],d.get("provider"))
                self.reply(200,cfg)
            elif self.path in {"/api/connectors/vm-save","/api/connectors/vm-test",
                               "/api/connectors/mcp-save","/api/connectors/mcp-test",
                               "/api/connectors/mcp-call","/api/connectors/api-save",
                               "/api/connectors/api-test","/api/connectors/provider"}:
                try:
                    if self.path=="/api/connectors/vm-save": self.reply(200,{"ok":True,"vm":self.app.save_vm(d)})
                    elif self.path=="/api/connectors/vm-test": self.reply(200,self.app.test_vm())
                    elif self.path=="/api/connectors/mcp-save": self.reply(200,{"ok":True,"mcp":self.app.save_mcp(d)})
                    elif self.path=="/api/connectors/mcp-test": self.reply(200,self.app.test_mcp())
                    elif self.path=="/api/connectors/mcp-call":
                        if set(d)!={"name","arguments","confirmed"}: raise ValueError()
                        self.reply(200,self.app.mcp_call(d["name"],d["arguments"],d["confirmed"]))
                    elif self.path=="/api/connectors/api-save": self.reply(200,{"ok":True,"api":self.app.save_api(s,d)})
                    elif self.path=="/api/connectors/api-test": self.reply(200,self.app.test_api(d))
                    else: self.reply(200,self.app.set_provider(s,d.get("provider")))
                except ConnectorError as exc:
                    self.reply(200,{"ok":False,"error":str(exc)[:1000]})
            else: self.reply(404,{"error":"Not found"})
        except SecurityError: self.reply(401,{"error":"Credenciales inválidas o sesión expirada"})
        except (ValueError,TypeError,LaunchError,KeyError,AttributeError): self.reply(400,{"error":"Solicitud inválida o no disponible"})
        except Exception: self.reply(500,{"error":"Error local; revisa la sesión y el servidor"})

def make_server(app,port=8765):
    server=ThreadingHTTPServer(("127.0.0.1",port),Handler); server.app=app
    return server

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--state",required=True); p.add_argument("--workspace",required=True)
    p.add_argument("--provider",choices=["ollama","llama_cpp"],required=True); p.add_argument("--model",required=True); p.add_argument("--port",type=int,required=True)
    args=p.parse_args()
    e=Engine(args.state); app=App(e,args.workspace,args.provider,args.model,args.port)
    server=make_server(app)
    url=f"http://127.0.0.1:{server.server_port}/"
    print("U.R.I.E.L. APP:",url,flush=True)
    if shutil.which("termux-open-url"): subprocess.Popen(["termux-open-url",url])
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        server.server_close()
        for sid,s in list(app.sessions.items()): app.logout(sid,s)

if __name__=="__main__": main()
