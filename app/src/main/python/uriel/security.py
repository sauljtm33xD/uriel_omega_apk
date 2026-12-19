from dataclasses import dataclass
from enum import Enum

class Role(str, Enum):
    USER = "user"
    ADMIN = "admin"

class Operation(str, Enum):
    READ = "read"
    LIST = "list"
    DOWNLOAD = "download"
    WRITE = "write"
    INSTALL = "install"
    DELETE = "delete"
    VM_STATUS = "vm_status"
    VM_EXECUTE = "vm_execute"
    VM_UPLOAD = "vm_upload"
    VM_DOWNLOAD = "vm_download"

@dataclass(frozen=True)
class SecurityDecision:
    allowed: bool
    reason: str

# Read/list/download are user-level. Mutations require an admin identity;
# write/install/delete additionally require explicit interactive approval.
ROLE_POLICY = {
    Operation.READ: {Role.USER, Role.ADMIN},
    Operation.LIST: {Role.USER, Role.ADMIN},
    Operation.DOWNLOAD: {Role.USER, Role.ADMIN},
    Operation.WRITE: {Role.ADMIN},
    Operation.INSTALL: {Role.ADMIN},
    Operation.DELETE: {Role.ADMIN},
    Operation.VM_STATUS: {Role.USER, Role.ADMIN},
    Operation.VM_EXECUTE: {Role.ADMIN},
    Operation.VM_UPLOAD: {Role.ADMIN},
    Operation.VM_DOWNLOAD: {Role.ADMIN},
}

class Authorizer:
    def __init__(self, role: Role = Role.ADMIN):
        self.role = role

    def authorize(self, operation: Operation) -> SecurityDecision:
        permitted = ROLE_POLICY.get(operation)
        if permitted is None:
            return SecurityDecision(False, "Operación desconocida")
        if self.role not in permitted:
            return SecurityDecision(False, "Permisos insuficientes")
        return SecurityDecision(True, "Permiso concedido")
