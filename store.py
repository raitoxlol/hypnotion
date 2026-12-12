"""Which background jobs each chat started, so the agent sees the open ones in context."""
from __future__ import annotations

import sqlite3
import time

from .reports import DAY, Outcome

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
        # Existing installs have job history without completion times. Leave those
        # entries undated rather than presenting old jobs as today's work.
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if "completed_at" not in {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}:
                conn.execute("ALTER TABLE jobs ADD COLUMN completed_at REAL")

    def add(self, card_id: str, chat_key: str, title: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO jobs (card_id, chat_key, title, status, created_at) VALUES (?, ?, ?, 'running', ?)",
            (card_id, chat_key, title, time.time()))
        self._conn.commit()

    def belongs_to(self, card_id: str, chat_key: str) -> bool:
        return self._conn.execute(
            "SELECT 1 FROM jobs WHERE card_id = ? AND chat_key = ?", (card_id, chat_key)
        ).fetchone() is not None

    def set_status(self, card_id: str, status: str, completed_at=None) -> None:
        self._conn.execute("UPDATE jobs SET status=?, completed_at=? WHERE card_id=?",
                           (status, completed_at, card_id))
        self._conn.commit()

    def recent(self, chat_key: str) -> list[Outcome]:
        return [Outcome(*row) for row in self._conn.execute(
            "SELECT completed_at, title, status FROM jobs WHERE chat_key=? AND completed_at>=? "
            "ORDER BY completed_at DESC, created_at DESC LIMIT 5", (chat_key, time.time() - DAY))]

    def open_jobs(self, chat_key: str, terminal: set[str], limit: int = 5) -> list[tuple[str, str, str]]:
        marks = ",".join("?" * len(terminal))
        rows = self._conn.execute(
            f"SELECT card_id, title, status FROM jobs WHERE chat_key = ? AND status NOT IN ({marks}) "
            "ORDER BY created_at DESC LIMIT ?", (chat_key, *sorted(terminal), limit))
        return [tuple(r) for r in rows]
