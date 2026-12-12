"""Read the local T3 v2 projections. Never open a transcript or run a T3 command."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
import re
import sqlite3
from pathlib import Path


DAY = 86400
MIN_WORK = 120
INPUT = {"question", "approval", "command", "edit"}
BLOCKERS = INPUT | {"failed", "red", "conflict", "changes"}
RUNNING = {"preparing", "queued", "starting", "running", "waiting"}
SUMMARY = {
    "question": "has a question for you in T3",
    "approval": "needs your approval in T3",
    "command": "needs your OK to run a command in T3",
    "edit": "needs your OK to edit files in T3",
    "failed": "stopped with an error in T3",
    "running": "is running in T3",
    "done": "finished its T3 run",
    "opened": "is open for review",
    "green": "passed its checks",
    "red": "has failing checks",
    "conflict": "has a merge conflict",
    "changes": "needs changes from review",
    "merged": "merged",
}


@dataclass(frozen=True)
class Signal:
    topic: str
    version: str
    thread: str
    kind: str
    label: str
    at: float
    link: str = ""
    notify: bool = field(default=True, compare=False)  # recalculated from T3 on each observation

    @property
    def line(self) -> str:
        return f"{self.label} {SUMMARY[self.kind]}." + (f" {self.link}" if self.link else "")


def _timestamp(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0


def _label(value: str, limit: int) -> str:
    """Display labels only. Hermes interprets attachment directives in outbound text."""
    raw = " ".join(str(value or "").split())
    if re.search(r"(?i)https?://|@|\b(?:media|file)\s*:|\[\[|\b(?:password|secret|bearer|token|api[_ -]?key)\b|[\w-]{28}", raw):
        return ""
    clean = re.sub(r"[^\w .,'’()&+–-]", " ", raw, flags=re.UNICODE)
    clean = " ".join(clean.split()).strip(" .")
    return clean if len(clean) <= limit else clean[:limit - 1].rstrip() + "…"


def _title(row) -> str:
    project = _label(row["project"], 28) or "T3"
    title = _label(row["title"], 52)
    return f"“{title}” in {project}" if title and title.lower() != project.lower() else project


# Only explicitly user-created, visible top-level work. The latest run owns a request.
# A thread waiting on its children isn't necessarily asking the owner for anything.
_THREADS = """
SELECT t.thread_id, p.title AS project, t.title, r.run_id, r.status,
       r.requested_at, r.completed_at, json_extract(r.payload_json,'$.startedAt') AS started_at,
       json_extract(t.payload_json,'$.snoozedUntil') AS snoozed_until,
       json_extract(t.payload_json,'$.lastVisitedAt') AS visited
FROM orchestration_v2_projection_threads t
JOIN projection_projects p ON p.project_id=t.project_id
JOIN orchestration_v2_projection_runs r ON r.run_id=(
    SELECT run_id FROM orchestration_v2_projection_runs
    WHERE thread_id=t.thread_id ORDER BY ordinal DESC LIMIT 1)
WHERE p.deleted_at IS NULL AND p.archived_at IS NULL
  AND t.deleted_at IS NULL AND t.archived_at IS NULL
  AND json_extract(t.payload_json,'$.createdBy')='user'
  AND json_extract(t.payload_json,'$.lineage.parentThreadId') IS NULL
  AND json_extract(t.payload_json,'$.settledAt') IS NULL
  AND COALESCE(json_extract(t.payload_json,'$.settledOverride'),'')!='settled'
ORDER BY t.updated_at DESC
"""
_REQUESTS = """
SELECT q.kind, q.runtime_request_id, q.created_at
FROM orchestration_v2_projection_runtime_requests q
JOIN orchestration_v2_projection_nodes n ON n.node_id=q.node_id AND n.thread_id=q.thread_id
WHERE q.thread_id=? AND n.run_id=? AND q.resolved_at IS NULL
  AND q.status NOT IN ('cancelled','resolved','expired','rejected','failed')
ORDER BY q.created_at DESC LIMIT 1
"""
_PRS = """
SELECT json_extract(pr.value,'$.repository') AS repo, json_extract(pr.value,'$.number') AS number,
       json_extract(pr.value,'$.linkedAt') AS linked,
       json_extract(pr.value,'$.snapshot.state') AS state,
       json_extract(pr.value,'$.snapshot.isDraft') AS draft,
       json_extract(pr.value,'$.snapshot.checksState') AS checks,
       json_extract(pr.value,'$.snapshot.reviewDecision') AS review,
       json_extract(pr.value,'$.snapshot.mergeability') AS mergeability,
       json_extract(pr.value,'$.snapshot.updatedAt') AS updated
FROM orchestration_v2_projection_threads t, json_each(t.payload_json,'$.pullRequests') pr
WHERE t.thread_id=? AND lower(json_extract(pr.value,'$.host'))='github.com'
  AND COALESCE(json_extract(pr.value,'$.source'),'')!='stack-dismissed'
"""


def _review(pr, tid: str) -> Signal | None:
    repo, number = str(pr["repo"] or ""), pr["number"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,39}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}", repo):
        return None
    if not isinstance(number, int) or number <= 0:
        return None
    state = str(pr["state"] or "").lower()
    if state == "merged":
        kind = "merged"
    elif state != "open" or pr["draft"]:
        return None
    elif str(pr["review"] or "").lower() in {"changes_requested", "changes-requested", "changesrequested"}:
        kind = "changes"
    elif str(pr["checks"] or "").lower() in {"failed", "failing", "failure", "error"}:
        kind = "red"
    elif pr["mergeability"] == "conflicting":
        kind = "conflict"
    elif pr["checks"] in {"passing", "passed", "success"}:
        kind = "green"
    else:
        kind = "opened"
    link = f"https://github.com/{repo}/pull/{number}"
    # A background resync is not an event. The change of state is.
    at = max(_timestamp(pr["linked"]), _timestamp(pr["updated"]))
    return Signal(link, kind, tid, kind, f"{repo.split('/')[-1]} #{number}", at, link)


def snapshot(path: Path, now: float, exclude: set[str]) -> list[Signal]:
    """One consistent, short, read-only transaction. An unavailable DB is not an empty snapshot."""
    signals: dict[str, Signal] = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.4)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        for row in db.execute(_THREADS):
            tid, run, status = row["thread_id"], row["run_id"], row["status"]
            if tid in exclude or _timestamp(row["snoozed_until"]) > now:
                continue
            label = _title(row)
            start = _timestamp(row["started_at"] or row["requested_at"])
            end = _timestamp(row["completed_at"])
            if status in RUNNING:
                req = db.execute(_REQUESTS, (tid, run)).fetchone()
                if req:
                    kind = {"user_input": "question", "command": "command", "file-change": "edit"}.get(
                        req["kind"], "approval")
                    signals[tid] = Signal(tid, req["runtime_request_id"], tid, kind, label,
                                          _timestamp(req["created_at"]))
                else:
                    signals[tid] = Signal(tid, run, tid, "running", label, start, notify=False)
            elif status in {"completed", "failed"} and end >= now - DAY:
                kind = "failed" if status == "failed" else "done"
                unread = _timestamp(row["visited"]) < end
                significant = kind == "failed" or (start > 0 and end - start >= MIN_WORK)
                signals[tid] = Signal(tid, run, tid, kind, label, end, notify=unread and significant)
            for pr in db.execute(_PRS, (tid,)):
                event = _review(pr, tid)
                if event and (event.kind != "merged" or event.at >= now - DAY):
                    signals.setdefault(event.topic, event)
    return list(signals.values())
