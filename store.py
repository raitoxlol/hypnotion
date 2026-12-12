"""Which background jobs each chat started, so the agent sees the open ones in context."""
from __future__ import annotations

import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    card_id    TEXT PRIMARY KEY,
    chat_key   TEXT NOT NULL,
    title      TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'running',
    created_at REAL NOT NULL
)
"""


class JobStore:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self._conn.execute(SCHEMA)
        self._conn.commit()

    def add(self, card_id: str, chat_key: str, title: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO jobs (card_id, chat_key, title, status, created_at) VALUES (?, ?, ?, 'running', ?)",
            (card_id, chat_key, title, time.time()))
        self._conn.commit()

    def belongs_to(self, card_id: str, chat_key: str) -> bool:
        return self._conn.execute(
            "SELECT 1 FROM jobs WHERE card_id = ? AND chat_key = ?", (card_id, chat_key)
        ).fetchone() is not None

    def set_status(self, card_id: str, status: str) -> None:
        self._conn.execute("UPDATE jobs SET status = ? WHERE card_id = ?", (status, card_id))
        self._conn.commit()

    def open_jobs(self, chat_key: str, terminal: set[str], limit: int = 5) -> list[tuple[str, str, str]]:
        marks = ",".join("?" * len(terminal))
        rows = self._conn.execute(
            f"SELECT card_id, title, status FROM jobs WHERE chat_key = ? AND status NOT IN ({marks}) "
            "ORDER BY created_at DESC LIMIT ?", (chat_key, *sorted(terminal), limit))
        return [tuple(r) for r in rows]
