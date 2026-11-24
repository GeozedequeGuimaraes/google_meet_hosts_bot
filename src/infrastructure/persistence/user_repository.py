import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional


@dataclass
class User:
    id: str
    username: str
    password_hash: str
    role: str
    is_active: bool
    created_at: str
    created_by: Optional[str]


class UserRepository:
    def __init__(self, db_path: str) -> None:
        self._db = db_path

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db)
        conn.row_factory = sqlite3.Row
        return conn

    def create(self, username: str, password_hash: str, role: str, created_by: Optional[str] = None) -> User:
        user = User(
            id=str(uuid.uuid4()),
            username=username,
            password_hash=password_hash,
            role=role,
            is_active=True,
            created_at=datetime.now(timezone.utc).isoformat(),
            created_by=created_by,
        )
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO users (id, username, password_hash, role, is_active, created_at, created_by) "
                "VALUES (?, ?, ?, ?, 1, ?, ?)",
                (user.id, user.username, user.password_hash, user.role, user.created_at, user.created_by),
            )
        return user

    def get_by_username(self, username: str) -> Optional[User]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return self._row_to_user(row) if row else None

    def get_by_id(self, user_id: str) -> Optional[User]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._row_to_user(row) if row else None

    def list_all(self) -> List[User]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
        return [self._row_to_user(r) for r in rows]

    def count(self) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def set_active(self, user_id: str, active: bool) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if active else 0, user_id))

    def delete(self, user_id: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))

    def update_password(self, user_id: str, new_hash: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user_id))

    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> User:
        return User(
            id=row["id"],
            username=row["username"],
            password_hash=row["password_hash"],
            role=row["role"],
            is_active=bool(row["is_active"]),
            created_at=row["created_at"],
            created_by=row["created_by"],
        )
