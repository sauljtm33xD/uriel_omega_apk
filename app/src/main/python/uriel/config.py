from dataclasses import dataclass, field
import os

@dataclass
class Config:
    ollama_url: str = field(default_factory=lambda: os.getenv("URIEL_OLLAMA_URL", "http://127.0.0.1:11434"))
    default_model: str = field(default_factory=lambda: os.getenv("URIEL_MODEL", "qwen2.5-coder:7b"))
    models: tuple[str, ...] = field(default_factory=lambda: tuple(x.strip() for x in os.getenv("URIEL_MODELS", "qwen2.5-coder:7b,llama3.1:8b").split(",") if x.strip()))
    max_steps: int = 8
    request_timeout: int = 180
    max_response_chars: int = 100_000
    max_file_bytes: int = 2_000_000
    max_transfer_bytes: int = field(default_factory=lambda: int(os.getenv("URIEL_MAX_TRANSFER_BYTES", "50000000")))
    max_context_messages: int = 24
    workspace_name: str = "uriel_workspace"
    db_name: str = "uriel_memory.sqlite3"
    vm_host: str = field(default_factory=lambda: os.getenv("URIEL_VM_HOST", ""))
    vm_user: str = field(default_factory=lambda: os.getenv("URIEL_VM_USER", ""))
    vm_workspace: str = field(default_factory=lambda: os.getenv("URIEL_VM_WORKSPACE", "/home/uriel/workspace"))
    vm_key: str = field(default_factory=lambda: os.getenv("URIEL_VM_KEY", ""))
    vm_port: int = field(default_factory=lambda: int(os.getenv("URIEL_VM_PORT", "22")))
    vm_known_hosts: str = field(default_factory=lambda: os.getenv("URIEL_VM_KNOWN_HOSTS", ""))
