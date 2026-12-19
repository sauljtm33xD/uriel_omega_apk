import os
import tempfile
from pathlib import Path

class Workspace:
    """Workspace confinement with symlink checks and atomic writes."""
    def __init__(self, root: Path, max_file_bytes: int = 2_000_000):
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_file_bytes = max_file_bytes

    def resolve(self, relative: str) -> Path:
        if not isinstance(relative, str) or not relative.strip():
            raise ValueError("La ruta es obligatoria")
        candidate = Path(relative)
        if candidate.is_absolute():
            raise PermissionError("Solo se permiten rutas relativas")
        # Reject traversal before resolution, then verify resolved containment.
        if ".." in candidate.parts:
            raise PermissionError("No se permite '..' en las rutas")
        target = (self.root / candidate).resolve(strict=False)
        if target != self.root and self.root not in target.parents:
            raise PermissionError("Ruta fuera del workspace")
        # Reject symlinks in existing path components.
        cursor = self.root
        for part in candidate.parts:
            if part in ("", "."):
                continue
            cursor = cursor / part
            if cursor.is_symlink():
                raise PermissionError("No se permiten enlaces simbólicos en rutas del workspace")
        return target

    def list_dir(self, relative: str = ".") -> list[str]:
        p = self.resolve(relative)
        if not p.is_dir():
            raise NotADirectoryError(relative)
        return sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir())

    def read_text(self, relative: str) -> str:
        p = self.resolve(relative)
        if not p.is_file():
            raise FileNotFoundError(relative)
        if p.stat().st_size > self.max_file_bytes:
            raise ValueError("Archivo supera el tamaño máximo permitido")
        return p.read_text(encoding="utf-8")

    def write_text(self, relative: str, content: str) -> str:
        if not isinstance(content, str):
            raise TypeError("El contenido debe ser texto")
        encoded = content.encode("utf-8")
        if len(encoded) > self.max_file_bytes:
            raise ValueError("Contenido supera el tamaño máximo permitido")
        p = self.resolve(relative)
        p.parent.mkdir(parents=True, exist_ok=True)
        # Re-resolve after creating parents to catch symlink insertion.
        p = self.resolve(relative)
        fd, tmp_name = tempfile.mkstemp(prefix=".uriel-", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, p)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        return str(p.relative_to(self.root))

    def read_bytes(self, relative: str, max_bytes: int | None = None) -> bytes:
        p = self.resolve(relative)
        if not p.is_file():
            raise FileNotFoundError(relative)
        limit = self.max_file_bytes if max_bytes is None else max_bytes
        if p.stat().st_size > limit:
            raise ValueError("Archivo supera el tamaño máximo permitido")
        return p.read_bytes()

    def write_bytes(self, relative: str, content: bytes, max_bytes: int | None = None) -> str:
        if not isinstance(content, bytes):
            raise TypeError("El contenido debe ser bytes")
        limit = self.max_file_bytes if max_bytes is None else max_bytes
        if len(content) > limit:
            raise ValueError("Contenido supera el tamaño máximo permitido")
        p = self.resolve(relative)
        p.parent.mkdir(parents=True, exist_ok=True)
        p = self.resolve(relative)
        fd, tmp_name = tempfile.mkstemp(prefix=".uriel-", dir=str(p.parent))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, p)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        return str(p.relative_to(self.root))
