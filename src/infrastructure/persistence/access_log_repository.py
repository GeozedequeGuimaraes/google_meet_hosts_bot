import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional


@dataclass
class AccessLogEntry:
    id: str
    user_id: Optional[str]
    username: str
    ip: str
    action: str   # "login_ok" | "login_fail" | "logout"
    timestamp: str


class AccessLogRepository:
    def __init__(self, db_path: str) -> None:
        self._db = db_path

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db)
        conn.row_factory = sqlite3.Row
        return conn

    def log(self, username: str, ip: str, action: str, user_id: Optional[str] = None) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO access_logs (id, user_id, username, ip, action, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), user_id, username, ip, action, datetime.now(timezone.utc).isoformat()),
            )

    def list_all(self, limit: int = 200) -> List[AccessLogEntry]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM access_logs ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row(r) for r in rows]

    def list_for_user(self, user_id: str, limit: int = 50) -> List[AccessLogEntry]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM access_logs WHERE user_id = ? ORDER BY timestamp DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> AccessLogEntry:
        return AccessLogEntry(
            id=row["id"],
            user_id=row["user_id"],
            username=row["username"],
            ip=row["ip"],
            action=row["action"],
            timestamp=row["timestamp"],
        )
