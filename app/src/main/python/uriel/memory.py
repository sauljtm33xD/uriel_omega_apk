import sqlite3
from datetime import datetime, timezone
from pathlib import Path

class Memory:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(timestamp)")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def record(self, kind: str, detail: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO events(timestamp,kind,detail) VALUES(?,?,?)",
                       (datetime.now(timezone.utc).isoformat(), kind, detail[:4000]))

    def recent(self, limit: int = 20) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT timestamp,kind,detail FROM events ORDER BY id DESC LIMIT ?", (max(1, min(limit, 200)),)).fetchall()
        return [{"timestamp": r[0], "kind": r[1], "detail": r[2]} for r in reversed(rows)]
