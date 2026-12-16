"""Completed work belongs to the chat, even while Hermes cannot accept the result."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from . import batches

logger = logging.getLogger("hypnotion")
DAY = 24 * 3600
LEASE = 5 * 60


@dataclass(frozen=True)
class Outcome:
    at: float
    title: str
    status: str
    link: str = ""


class Reports:
    """Share the watcher's SQLite transaction so closing a job also saves its report."""

    def __init__(self, conn, lock, now, deliver):
        self.conn, self.lock, self.now, self.deliver = conn, lock, now, deliver
        conn.execute("""
            CREATE TABLE IF NOT EXISTS t3_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_key TEXT NOT NULL,
                finished_at REAL NOT NULL, title TEXT NOT NULL, outcome TEXT NOT NULL,
                link TEXT NOT NULL, note TEXT, claimed_at REAL
            )
        """)
        have = {row[1] for row in conn.execute("PRAGMA table_info(t3_reports)")}
        for name, decl in {"evidence": "TEXT", "batch_id": "INTEGER", "batch_pos": "INTEGER",
                           "detail": "TEXT", "repo": "TEXT", "files": "TEXT"}.items():
            if name not in have:
                conn.execute(f"ALTER TABLE t3_reports ADD COLUMN {name} {decl}")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS t3_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_key TEXT NOT NULL,
                created_at REAL NOT NULL, finished_at REAL, file_note TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS t3_reports_batch ON t3_reports(batch_id,batch_pos)")

    def finish(self, tid, session_key, title, outcome, note=None, link="", review_id=None, *,
               from_state="settling", evidence=None, detail="", files=None):
        """A NULL note records a quiet outcome, such as an expired watch."""
        with self.lock, self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            job = self.conn.execute(
                "SELECT batch_id,batch_pos,build FROM t3_jobs WHERE thread_id=? AND session_key=? AND state=?",
                (tid, session_key, from_state)).fetchone()
            if not job:
                return 0
            group, pos, build = job
            now = self.now()
            self.conn.execute(
                "UPDATE t3_jobs SET state='finished', work_text=NULL, evidence=NULL, claimed_at=NULL, build=NULL, "
                "build_key=NULL, batch_id=NULL, batch_pos=NULL, batch_files=NULL WHERE thread_id=?", (tid,))
            if review_id:
                self.conn.execute(
                    "UPDATE t3_jobs SET state='finished', claimed_at=NULL "
                    "WHERE thread_id=? AND parent=? AND state='settling'", (review_id, tid))
            saved = self.conn.execute(
                "INSERT INTO t3_reports(session_key,finished_at,title,outcome,link,note,evidence,batch_id,batch_pos,"
                "detail,repo,files) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (session_key, now, title, outcome, link, None if group else note, evidence, group, pos,
                 " ".join(detail.split())[:batches.MAX_DETAIL] if group else None,
                 json.loads(build)["repo"] if group else None, files if group else None))
            if group:
                note = batches.finish_batch(self.conn, session_key, group, now)
                if note:
                    self.conn.execute("UPDATE t3_reports SET note=? WHERE id=?", (note, saved.lastrowid))
        return self._send(saved.lastrowid, session_key, note) if note else 0

    def drain(self) -> int:
        now = self.now()
        with self.lock, self.conn:
            # An early result may wait on its peers for longer than a day. Expire the whole group together.
            self.conn.execute(
                "DELETE FROM t3_batches WHERE finished_at < ? AND NOT EXISTS "
                "(SELECT 1 FROM t3_reports WHERE batch_id=t3_batches.id AND note IS NOT NULL)", (now - DAY,))
            self.conn.execute(
                "DELETE FROM t3_reports WHERE (batch_id IS NULL AND note IS NULL AND finished_at < ?) "
                "OR (batch_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM t3_batches WHERE id=batch_id))",
                (now - DAY,))
            pending = self.conn.execute(
                "SELECT id, session_key, note FROM t3_reports WHERE note IS NOT NULL "
                "AND (claimed_at IS NULL OR claimed_at < ?) ORDER BY id", (now - LEASE,)).fetchall()
        return sum(self._send(*row) for row in pending)

    def _send(self, row_id, key, note) -> int:
        at = self.now()
        with self.lock, self.conn:
            claim = self.conn.execute(
                "UPDATE t3_reports SET claimed_at=? WHERE id=? AND note IS NOT NULL "
                "AND (claimed_at IS NULL OR claimed_at < ?)", (at, row_id, at - LEASE))
            if not claim.rowcount:
                return 0
        # Never hold a database lock across an external call.
        try:
            ok = self.deliver(key, note)
        except Exception:
            logger.warning("Hypnotion could not deliver a queued result", exc_info=True)
            ok = False
        with self.lock, self.conn:
            self.conn.execute("UPDATE t3_reports SET claimed_at=NULL, note=? WHERE id=? AND claimed_at=?",
                              (None if ok else note, row_id, at))
        return int(bool(ok))

    def pending(self, key: str) -> list[tuple[str, str]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT title,outcome,link,batch_id FROM t3_reports WHERE session_key=? AND note IS NOT NULL ORDER BY id",
                (key,))
            return [("Batch recap", "delivery pending") if group else
                    (title, f"{outcome} · delivery pending" + (f" {link}" if link else ""))
                    for title, outcome, link, group in rows]

    def has_batch(self, key: str) -> bool:
        with self.lock:
            return bool(self.conn.execute(
                "SELECT 1 FROM t3_batches WHERE session_key=? AND (finished_at IS NULL OR finished_at>=?) LIMIT 1",
                (key, self.now() - DAY)).fetchone())

    def batch(self, key: str) -> str:
        with self.lock, self.conn:
            self.conn.execute("BEGIN")
            return batches.progress(self.conn, key, self.now() - DAY)

    def proof(self, key: str) -> str:
        with self.lock:
            rows = self.conn.execute(
                "SELECT title,outcome,evidence,link FROM t3_reports WHERE session_key=? "
                "AND evidence IS NOT NULL AND finished_at>=? ORDER BY finished_at DESC,id DESC LIMIT 2",
                (key, self.now() - DAY)).fetchall()
        if not rows:
            return "No factory results in this chat in the last 24 hours."
        return "\n\n".join(f"{title} · {status}\n{proof}" + (f"\n{url}" if url else "")
                           for title, status, proof, url in rows)

    def recent(self, key: str) -> list[Outcome]:
        with self.lock:
            return [Outcome(*row) for row in self.conn.execute(
                "SELECT finished_at,title,outcome,link FROM t3_reports "
                "WHERE session_key=? AND note IS NULL AND finished_at>=? ORDER BY finished_at DESC, id DESC LIMIT 5",
                (key, self.now() - DAY))]
