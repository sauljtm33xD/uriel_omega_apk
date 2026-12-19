import json
from dataclasses import dataclass
from typing import Callable
from .workspace import Workspace
from .security import Authorizer, Operation
from .audit import AuditLog
from .memory import Memory
from .vm_adapter import SSHVirtualMachine

@dataclass
class ToolResult:
    ok: bool
    output: str

class ToolRegistry:
    def __init__(self, workspace: Workspace, authorizer: Authorizer, audit: AuditLog, memory: Memory,
                 approval: Callable[[str], bool] | None = None, vm: SSHVirtualMachine | None = None,
                 max_transfer_bytes: int = 50_000_000):
        self.ws, self.auth, self.audit, self.memory = workspace, authorizer, audit, memory
        self.approval = approval or (lambda _: False)
        self.vm = vm
        self.max_transfer_bytes = max_transfer_bytes
        self.handlers = {"listar_directorio": self.list_dir, "leer_archivo": self.read_file,
                         "escribir_archivo": self.write_file, "estado_vm": self.vm_status,
                         "ejecutar_vm": self.vm_execute, "subir_vm": self.vm_upload,
                         "descargar_vm": self.vm_download}

    @staticmethod
    def parse(text: str) -> dict | None:
        raw = text.strip()
        if raw.startswith("```"):
            lines = raw.splitlines()
            if len(lines) >= 3 and lines[-1].strip() == "```":
                raw = "\n".join(lines[1:-1]).strip()
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return None
        if not isinstance(obj, dict) or set(obj) != {"herramienta", "argumentos"}:
            return None
        if not isinstance(obj["herramienta"], str) or not isinstance(obj["argumentos"], dict):
            return None
        return obj

    def execute(self, command: dict) -> ToolResult:
        name, args = command["herramienta"], command["argumentos"]
        handler = self.handlers.get(name)
        if handler is None:
            return ToolResult(False, f"Herramienta desconocida: {name}")
        try:
            return handler(args)
        except Exception as exc:
            self.audit.record("tool_error", f"{name}: {exc}", "error")
            return ToolResult(False, f"Error ejecutando {name}: {type(exc).__name__}: {exc}")

    def _check(self, op: Operation, prompt: str) -> bool:
        decision = self.auth.authorize(op)
        if not decision.allowed:
            self.audit.record("authorization_denied", prompt, "denied")
            return False
        if op in (Operation.WRITE, Operation.INSTALL, Operation.DELETE,
                  Operation.VM_EXECUTE, Operation.VM_UPLOAD, Operation.VM_DOWNLOAD) and not self.approval(prompt):
            self.audit.record("approval_denied", prompt, "denied")
            return False
        return True

    def list_dir(self, args: dict) -> ToolResult:
        path = args.get("ruta", ".")
        if not isinstance(path, str) or not self._check(Operation.LIST, f"Listar {path}"):
            return ToolResult(False, "Operación no autorizada o ruta inválida")
        result = "\n".join(self.ws.list_dir(path)) or "(vacío)"
        self.memory.record("list", path); self.audit.record("list", path)
        return ToolResult(True, result)

    def read_file(self, args: dict) -> ToolResult:
        path = args.get("ruta")
        if not isinstance(path, str) or not self._check(Operation.READ, f"Leer {path}"):
            return ToolResult(False, "Operación no autorizada o ruta inválida")
        result = self.ws.read_text(path)
        self.memory.record("read", path); self.audit.record("read", path)
        return ToolResult(True, result)

    def write_file(self, args: dict) -> ToolResult:
        path, content = args.get("ruta"), args.get("contenido")
        if not isinstance(path, str) or not isinstance(content, str):
            return ToolResult(False, "Se requieren ruta y contenido de texto")
        prompt = f"Escribir {path} ({len(content)} caracteres)"
        if not self._check(Operation.WRITE, prompt):
            return ToolResult(False, "Escritura denegada: requiere rol ADMIN y aprobación explícita")
        result = self.ws.write_text(path, content)
        self.memory.record("write", path); self.audit.record("write", path)
        return ToolResult(True, f"Escrito: {result}")

    def vm_status(self, args: dict) -> ToolResult:
        if self.vm is None:
            return ToolResult(False, "VM no configurada. Define URIEL_VM_HOST y URIEL_VM_USER.")
        if not self._check(Operation.VM_STATUS, "Consultar estado de la máquina virtual"):
            return ToolResult(False, "Consulta de VM no autorizada")
        result = self.vm.status()
        self.audit.record("vm_status", result.output, "ok" if result.ok else "error")
        return ToolResult(result.ok, result.output)

    def vm_execute(self, args: dict) -> ToolResult:
        if self.vm is None:
            return ToolResult(False, "VM no configurada. Define URIEL_VM_HOST y URIEL_VM_USER.")
        argv = args.get("argv")
        if not isinstance(argv, list) or not all(isinstance(x, str) for x in argv):
            return ToolResult(False, "Se requiere argv como lista de argumentos")
        prompt = "Ejecutar en VM: " + " ".join(argv)
        if not self._check(Operation.VM_EXECUTE, prompt):
            return ToolResult(False, "Ejecución VM denegada: requiere rol ADMIN y aprobación explícita")
        result = self.vm.run_allowed(argv)
        self.audit.record("vm_execute", prompt + " | " + result.output[:1500], "ok" if result.ok else "error")
        self.memory.record("vm_execute", prompt)
        return ToolResult(result.ok, result.output)

    def vm_upload(self, args: dict) -> ToolResult:
        if self.vm is None:
            return ToolResult(False, "VM no configurada")
        local_path, remote_path = args.get("ruta_local"), args.get("ruta_remota")
        if not isinstance(local_path, str) or not isinstance(remote_path, str):
            return ToolResult(False, "Se requieren ruta_local y ruta_remota")
        prompt = f"Subir archivo del workspace local '{local_path}' a la VM como '{remote_path}'"
        if not self._check(Operation.VM_UPLOAD, prompt):
            return ToolResult(False, "Carga denegada: requiere ADMIN y aprobación explícita")
        content = self.ws.read_bytes(local_path, self.max_transfer_bytes)
        result = self.vm.upload_bytes(remote_path, content, self.max_transfer_bytes)
        self.audit.record("vm_upload", prompt + " | " + result.output[:1000], "ok" if result.ok else "error")
        self.memory.record("vm_upload", prompt)
        return ToolResult(result.ok, result.output)

    def vm_download(self, args: dict) -> ToolResult:
        if self.vm is None:
            return ToolResult(False, "VM no configurada")
        remote_path, local_path = args.get("ruta_remota"), args.get("ruta_local")
        if not isinstance(remote_path, str) or not isinstance(local_path, str):
            return ToolResult(False, "Se requieren ruta_remota y ruta_local")
        prompt = f"Descargar archivo de VM '{remote_path}' al workspace local como '{local_path}'"
        if not self._check(Operation.VM_DOWNLOAD, prompt):
            return ToolResult(False, "Descarga denegada: requiere ADMIN y aprobación explícita")
        result, content = self.vm.download_bytes(remote_path, self.max_transfer_bytes)
        if not result.ok or content is None:
            self.audit.record("vm_download", prompt + " | " + result.output[:1000], "error")
            return ToolResult(False, result.output)
        written = self.ws.write_bytes(local_path, content, self.max_transfer_bytes)
        self.audit.record("vm_download", prompt + " | " + written, "ok")
        self.memory.record("vm_download", prompt)
        return ToolResult(True, f"Descargado al workspace local: {written} ({len(content)} bytes)")
