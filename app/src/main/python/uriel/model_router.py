from dataclasses import dataclass

@dataclass
class ModelChoice:
    name: str
    reason: str

class ModelRouter:
    """Simple deterministic routing; does not claim model quality measurements."""
    def __init__(self, models: tuple[str, ...], default: str):
        self.models = tuple(dict.fromkeys(models or (default,)))
        self.default = default if default in self.models else self.models[0]

    def choose(self, task: str, preferred: str | None = None) -> ModelChoice:
        if preferred and preferred in self.models:
            return ModelChoice(preferred, "Modelo solicitado explícitamente")
        text = task.lower()
        coder = next((m for m in self.models if any(k in m.lower() for k in ("coder", "code"))), None)
        if coder and any(k in text for k in ("código", "codigo", "programa", "script", "debug", "compila", "python", "android")):
            return ModelChoice(coder, "Tarea técnica/código; preferencia por modelo coder")
        return ModelChoice(self.default, "Modelo predeterminado para tarea general")
