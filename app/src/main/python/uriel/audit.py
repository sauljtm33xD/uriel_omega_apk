import json
from datetime import datetime, timezone
from pathlib import Path

class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: str, detail: str, outcome: str = "ok") -> None:
        row = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event,
               "detail": detail[:2000], "outcome": outcome}
        # Append-only JSONL; one write per event.
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
