"""Optional engineering worker backed by the operator's existing Hermes Kanban profile."""
from __future__ import annotations

import contextlib
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("hypnotion")
PREFIX = "kanban:"
UNCONFIRMED = "Hermes handoff unconfirmed. Check the Kanban board and Git branch before retrying."


@dataclass(frozen=True)
class Card:
    state: str
    text: str = ""
    worktree: str = ""


@contextlib.contextmanager
def board(name):
    # Lazy imports keep the original T3 path independent of the Kanban API version.
    from hermes_cli import kanban_db as kb
    from hermes_cli.kanban_db_connect import connect_closing
    with kb.scoped_current_board(name), connect_closing(board=name) as conn:
        yield kb, conn


def brief_task(card_id):
    """A gateway timer has no chat tool registry. Read only the status of a tracked task."""
    from hermes_cli import kanban_db
    # General jobs use the selected board. Scheduled workers start on default.
    for name in dict.fromkeys((kanban_db.get_current_board(), "default")):
        with board(name) as (kb, conn):
            task = kb.get_task(conn, card_id)
            if task:
                return {"status": task.status, "completed_at": task.completed_at}
    return None


def _git(project, *args):
    return subprocess.check_output(
        ["git", "-C", project, "-c", "core.hooksPath=/dev/null", *args],
        text=True, stderr=subprocess.DEVNULL, timeout=15).strip()


def _creator(branch):
    # A queued v0.x job can start after the upgrade. Keep its branch and key paired.
    return "resident" if branch.startswith("resident/") else "hypnotion"


def start(spec, title, instructions):
    """Pin the configured local base. Kanban itself creates the worktree and runs the worker."""
    root = Path(spec["project"]).resolve()
    branch = spec["branch"]
    creator = _creator(branch)
    try:
        if not (root / ".git").is_dir() or Path(_git(root, "rev-parse", "--show-toplevel")).resolve() != root:
            return None
        with board(spec["board"]) as (kb, conn):
            _git(root, "check-ref-format", "refs/heads/" + spec["base"])
            oid = _git(root, "rev-parse", "--verify", "refs/heads/" + spec["base"] + "^{commit}")
            if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", oid):
                return None
            _git(root, "branch", "--no-track", branch, oid)
            card = kb.create_task(
                conn, board=spec["board"], project_id="", assignee=spec["assignee"], created_by=creator,
                title=title, workspace_kind="worktree", workspace_path=str(root), branch_name=branch,
                idempotency_key=creator + ":" + branch,
                body=instructions + "\nRead requester comments before each major step. Use kanban_block "
                "with kind needs_input for a human decision. Include the final report in kanban_complete's result.")
        return PREFIX + card
    except Exception:
        # Never fall through to a second runner after an uncertain write to the board.
        logger.warning("Hypnotion could not confirm a Hermes engineering handoff", exc_info=True)
        return None


def _task(kb, conn, tid, spec):
    task = kb.get_task(conn, tid.removeprefix(PREFIX))
    creator = _creator(spec["branch"])
    if (not task or task.created_by != creator or task.workspace_kind != "worktree"
            or task.branch_name != spec["branch"] or task.idempotency_key != creator + ":" + spec["branch"]):
        return None
    return task


def read(tid, spec):
    """Read persisted state, including a decision the worker left while Hermes was down."""
    try:
        with board(spec["board"]) as (kb, conn):
            task = _task(kb, conn, tid, spec)
            if not task:
                return None
            if task.status == "blocked":
                reason = next(((e.payload or {}).get("reason") for e in reversed(kb.list_events(conn, task.id))
                               if e.kind == "blocked"), None)
                return Card("waiting" if task.block_kind == "needs_input" else "blocked",
                            reason or task.last_failure_error or "Check the Kanban card.")
            return Card(task.status, task.result or "", task.workspace_path or "")
    except Exception:
        logger.warning("Hypnotion could not read a Hermes engineering card", exc_info=True)
        return None


def steer(tid, spec, message, resume):
    """A comment alone never releases a blocked card or approves a review."""
    try:
        with board(spec["board"]) as (kb, conn):
            task = _task(kb, conn, tid, spec)
            if not task or task.status not in {"ready", "running", "todo", "blocked"}:
                return {"error": "That Hermes job is no longer open."}
            if resume and (task.status != "blocked" or task.block_kind != "needs_input"):
                return {"error": "Only a worker waiting for an answer can be resumed here."}
            kb.add_comment(conn, task.id, "hypnotion", "Owner follow-up: " + message)
            if resume:
                if not kb.unblock_task(conn, task.id):
                    return {"error": "Comment added. Check the Kanban card before resuming."}
                return {"status": "resumed"}
            return {"status": "comment added"}
    except Exception:
        logger.warning("Hypnotion could not confirm a Hermes follow-up", exc_info=True)
        return {"error": "Follow-up unconfirmed. Check the Kanban card before retrying."}
