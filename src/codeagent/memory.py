"""Small persistent session/task memory using SQLite."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class ProjectMemory:
    def __init__(self, workspace: Path):
        state = workspace.resolve() / ".codeagent"
        state.mkdir(exist_ok=True)
        self.db = sqlite3.connect(state / "memory.sqlite3")
        self.db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, created_at TEXT, kind TEXT, payload TEXT)")
        self.db.commit()

    def add(self, kind: str, payload: dict[str, Any]) -> None:
        self.db.execute(
            "INSERT INTO events(created_at,kind,payload) VALUES(?,?,?)",
            (datetime.now(timezone.utc).isoformat(), kind, json.dumps(payload, ensure_ascii=False)),
        )
        self.db.commit()

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT created_at,kind,payload FROM events ORDER BY id DESC LIMIT ?", (max(1, min(limit, 100)),)).fetchall()
        return [{"created_at": row[0], "kind": row[1], "payload": json.loads(row[2])} for row in rows]

    def close(self) -> None:
        self.db.close()
