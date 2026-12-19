"""Supervised SSH bridge to a dedicated Linux VM (never a local shell)."""
from __future__ import annotations
import base64
import json
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ALLOWED_COMMANDS = {
    ("pwd",), ("ls",),
    ("python3", "--version"), ("python", "--version"),
    ("python3", "-m", "unittest", "discover", "-s", "tests", "-v"),
    ("python", "-m", "unittest", "discover", "-s", "tests", "-v"),
    ("python3", "-m", "compileall", "-q", "."),
    ("python", "-m", "compileall", "-q", "."),
    ("pytest", "--version"), ("pytest", "-q"),
    ("git", "status", "--short"), ("git", "diff", "--check"),
    ("git", "log", "-5", "--oneline"),
    ("node", "--version"), ("npm", "--version"),
    ("java", "-version"), ("gradle", "--version"),
    ("./gradlew", "--version"), ("./gradlew", "test"),
    ("./gradlew", "assembleDebug"), ("npm", "test"),
    ("go", "test", "./..."), ("cargo", "test"), ("make", "test"),
}

_REMOTE_RUNNER = r'''import base64,json,os,subprocess,sys
payload=json.loads(base64.b64decode(sys.argv[1]).decode('utf-8'))
root=os.path.realpath(os.path.expanduser(payload['workspace']))
if not os.path.isdir(root):
 print('VM workspace does not exist',file=sys.stderr);sys.exit(20)
argv=payload['argv']
try:
 p=subprocess.run(argv,cwd=root,shell=False,text=True,capture_output=True,timeout=payload['timeout'])
 print(p.stdout,end='')
 if p.stderr: print(p.stderr,file=sys.stderr,end='')
 sys.exit(p.returncode)
except subprocess.TimeoutExpired:
 print('VM command timed out',file=sys.stderr);sys.exit(124)
'''

_UPLOAD_RUNNER = r'''import base64,json,os,sys,tempfile
p=json.load(sys.stdin); root=os.path.realpath(os.path.expanduser(p['workspace']))
rel=p['relative']; target=os.path.abspath(os.path.join(root,rel))
if os.path.commonpath([root,target]) != root: raise SystemExit('path escape')
cur=root
for part in rel.split('/'):
 if part in ('','.'): continue
 cur=os.path.join(cur,part)
 if os.path.islink(cur): raise SystemExit('symlink path rejected')
os.makedirs(os.path.dirname(target),exist_ok=True)
data=base64.b64decode(p['data'],validate=True)
if len(data)>p['max_bytes']: raise SystemExit('file too large')
fd,tmp=tempfile.mkstemp(prefix='.uriel-upload-',dir=os.path.dirname(target))
try:
 with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
 os.replace(tmp,target)
finally:
 if os.path.exists(tmp): os.unlink(tmp)
print('uploaded',rel,len(data))
'''

_DOWNLOAD_RUNNER = r'''import base64,json,os,sys
p=json.load(sys.stdin); root=os.path.realpath(os.path.expanduser(p['workspace']))
rel=p['relative']; target=os.path.abspath(os.path.join(root,rel))
if os.path.commonpath([root,target]) != root: raise SystemExit('path escape')
cur=root
for part in rel.split('/'):
 if part in ('','.'): continue
 cur=os.path.join(cur,part)
 if os.path.islink(cur): raise SystemExit('symlink path rejected')
if not os.path.isfile(target): raise SystemExit('not a regular file')
if os.path.getsize(target)>p['max_bytes']: raise SystemExit('file too large')
with open(target,'rb') as f: sys.stdout.write(base64.b64encode(f.read()).decode('ascii'))
'''

@dataclass
class VMResult:
    ok: bool
    output: str
    returncode: int | None = None

class SSHVirtualMachine:
    """SSH bridge to a user-provisioned Linux VM; strict host-key checking is mandatory."""
    def __init__(self, host: str, user: str, workspace: str, key_path: str | None = None,
                 port: int = 22, timeout: int = 15, command_timeout: int = 120,
                 known_hosts: str | None = None):
        if (not host or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]*", host)
                or not user or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*[$]?", user)):
            raise ValueError("URIEL_VM_HOST o URIEL_VM_USER tienen un formato no permitido")
        if not workspace.startswith("/") or ".." in Path(workspace).parts:
            raise ValueError("El workspace remoto debe ser una ruta absoluta Linux sin '..'")
        if not 1 <= int(port) <= 65535:
            raise ValueError("Puerto SSH inválido")
        self.host, self.user, self.workspace = host, user, workspace
        self.key_path = str(Path(key_path).expanduser()) if key_path else None
        self.port, self.timeout, self.command_timeout = int(port), int(timeout), int(command_timeout)
        self.known_hosts = str(Path(known_hosts).expanduser()) if known_hosts else None

    @property
    def target(self) -> str:
        return f"{self.user}@{self.host}"

    def _ssh_base(self) -> list[str]:
        args = ["ssh", "-T", "-p", str(self.port), "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "ProxyCommand=none",
                "-o", "ProxyJump=none", "-o", "PermitLocalCommand=no",
                "-o", "ClearAllForwardings=yes", "-o", f"ConnectTimeout={self.timeout}"]
        if self.known_hosts:
            args += ["-o", f"UserKnownHostsFile={self.known_hosts}"]
        if self.key_path:
            args += ["-i", self.key_path]
        return args + [self.target]

    def _safe_remote_relative(self, relative: str) -> str:
        if not isinstance(relative, str) or not relative or relative.startswith("/"):
            raise ValueError("La ruta remota debe ser relativa al workspace VM")
        path = PurePosixPath(relative)
        if str(path) in ("", ".") or ".." in path.parts or "\\" in relative or "\x00" in relative:
            raise ValueError("Ruta remota no permitida")
        return str(path)

    def _send_script(self, script: str, payload: dict, timeout: int) -> subprocess.CompletedProcess:
        remote_command = "python3 -c " + shlex.quote(script)
        return subprocess.run(self._ssh_base() + [remote_command], input=json.dumps(payload),
                              text=True, capture_output=True, timeout=timeout)

    def _invoke(self, argv: list[str], timeout: int | None = None) -> VMResult:
        payload = {"argv": argv, "workspace": self.workspace,
                   "timeout": int(timeout or self.command_timeout)}
        encoded = base64.b64encode(json.dumps(payload).encode()).decode("ascii")
        remote_command = "python3 -c " + shlex.quote(_REMOTE_RUNNER) + " " + shlex.quote(encoded)
        try:
            proc = subprocess.run(self._ssh_base() + [remote_command], text=True,
                                  capture_output=True, timeout=(timeout or self.command_timeout) + self.timeout + 5)
            out = (proc.stdout + ("\n[stderr]\n" + proc.stderr if proc.stderr else "")).strip()
            return VMResult(proc.returncode == 0, out or "(sin salida)", proc.returncode)
        except FileNotFoundError:
            return VMResult(False, "No se encontró el cliente OpenSSH (ssh) en el sistema anfitrión")
        except subprocess.TimeoutExpired:
            return VMResult(False, "Tiempo de espera agotado al contactar o ejecutar en la VM", 124)

    def status(self) -> VMResult:
        return self._invoke(["pwd"])

    def run_allowed(self, argv: list[str]) -> VMResult:
        if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x and "\x00" not in x for x in argv):
            return VMResult(False, "argv debe ser una lista no vacía de cadenas")
        if tuple(argv) not in ALLOWED_COMMANDS:
            return VMResult(False, "Comando no permitido por la lista segura de U.R.I.E.L.")
        return self._invoke(argv)

    def upload_bytes(self, relative: str, content: bytes, max_bytes: int = 2_000_000) -> VMResult:
        if not isinstance(content, bytes) or len(content) > max_bytes:
            return VMResult(False, "Contenido inválido o supera el límite de transferencia")
        try:
            rel = self._safe_remote_relative(relative)
            payload = {"workspace": self.workspace, "relative": rel,
                       "data": base64.b64encode(content).decode("ascii"), "max_bytes": max_bytes}
            proc = self._send_script(_UPLOAD_RUNNER, payload, self.timeout + 30)
            return VMResult(proc.returncode == 0, (proc.stdout + proc.stderr).strip() or "(sin salida)", proc.returncode)
        except ValueError as exc:
            return VMResult(False, str(exc))
        except FileNotFoundError:
            return VMResult(False, "No se encontró el cliente OpenSSH (ssh)")
        except subprocess.TimeoutExpired:
            return VMResult(False, "Tiempo de espera agotado durante la carga", 124)

    def download_bytes(self, relative: str, max_bytes: int = 2_000_000) -> tuple[VMResult, bytes | None]:
        try:
            rel = self._safe_remote_relative(relative)
            payload = {"workspace": self.workspace, "relative": rel, "max_bytes": max_bytes}
            proc = self._send_script(_DOWNLOAD_RUNNER, payload, self.timeout + 30)
            if proc.returncode != 0:
                return VMResult(False, proc.stderr.strip() or "Descarga remota fallida", proc.returncode), None
            data = base64.b64decode(proc.stdout.strip(), validate=True)
            if len(data) > max_bytes:
                return VMResult(False, "Descarga supera el límite local"), None
            return VMResult(True, f"Descargado {rel} ({len(data)} bytes)", 0), data
        except (ValueError, TypeError) as exc:
            return VMResult(False, str(exc)), None
        except FileNotFoundError:
            return VMResult(False, "No se encontró el cliente OpenSSH (ssh)"), None
        except subprocess.TimeoutExpired:
            return VMResult(False, "Tiempo de espera agotado durante la descarga", 124), None
        except Exception as exc:
            return VMResult(False, f"Respuesta de descarga no válida: {type(exc).__name__}"), None
