"""Hermes-facing behavior: context for every turn in a Hypnotion chat, and the background-job tools."""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Mapping, Optional

from .core import TERMINAL, Job, Member, find_member, job_body, render_context, title_from
from .store import JobStore

logger = logging.getLogger("hypnotion")

ToolCall = Callable[[str, dict], dict]
SessionEnv = Callable[[str], str]
Wake = Callable[[str, dict], None]

BACKGROUND_SCHEMA = {
    "name": "hypnotion_background",
    "description": (
        "Start work that takes more than about a minute (coding, research, multi-step changes) on a "
        "background worker, so you can keep chatting. When it finishes you are woken with the result "
        "and should tell the user what changed. Returns a job id for hypnotion_steer; never show it."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal": {"type": "string", "description": "The outcome wanted, in one sentence."},
            "details": {"type": "string", "description": "Everything the worker needs: constraints, paths, repo, what done looks like."},
        },
        "required": ["goal"],
    },
}

STEER_SCHEMA = {
    "name": "hypnotion_steer",
    "description": "Pass a follow-up to a background job or a Hermes coding worker with a kanban: ID.",
    "parameters": {
        "type": "object",
        "properties": {
            "job": {"type": "string", "description": "Job id from hypnotion_background or the Hypnotion context."},
            "message": {"type": "string", "description": "The follow-up, in the user's words."},
            "resume": {"type": "boolean", "description": "Only for a kanban: coding job waiting for input, "
                       "when the owner answers its question. Defaults to false."},
        },
        "required": ["job", "message"],
    },
}


class Hypnotion:
    def __init__(self, *, roster: Mapping[str, Member], platforms: set[str], assignee: str,
                 jobs: JobStore, call_tool: ToolCall, session_env: SessionEnv, wake: Wake):
        self.roster = roster
        self.platforms = platforms
        self.assignee = assignee
        self.jobs = jobs
        self.call_tool = call_tool
        self.env = session_env
        self.wake = wake

    def _session(self) -> dict:
        names = ("PLATFORM", "CHAT_ID", "CHAT_TYPE", "THREAD_ID", "ACTOR_ID", "USER_ID")
        return {n.lower(): self.env(f"HERMES_SESSION_{n}") or "" for n in names}

    def _chat_key(self, s: dict) -> str:
        return f"{s['platform']}:{s['chat_id']}:{s['thread_id']}"

    def _member(self, s: dict) -> Optional[Member]:
        # A session route may still point at an owner after the turn actor changed.
        return find_member(self.roster, s["actor_id"])

    def authorized_chat(self, s: dict) -> bool:
        return bool(s["chat_id"] and self._in_scope(s["platform"]) and self._member(s))

    def _in_scope(self, platform: str) -> bool:
        return (platform or "").lower() in self.platforms

    # -- pre_llm_call -------------------------------------------------------------------------
    def on_pre_llm_call(self, platform: str = "", **_: Any) -> Optional[dict]:
        s = self._session()
        if not self._in_scope(platform or s["platform"]):
            return None
        member = self._member(s)
        jobs = self.open_jobs(self._chat_key(s)) if member else []
        return {"context": render_context(member, jobs)}

    def open_jobs(self, chat_key: str, *, lookup=None) -> list[Job]:
        """Apply the display limit after refreshing so closed jobs cannot hide active ones."""
        active = []
        for card_id, title, status in self.jobs.open_jobs(chat_key, TERMINAL, limit=-1):
            try:
                status = self._refresh(card_id, status, lookup)
            except Exception:
                logger.warning("Hypnotion could not refresh a Kanban job", exc_info=True)
                if lookup:
                    status = "status unavailable"
            if status not in TERMINAL:
                active.append(Job(card_id, title, status))
                if len(active) == 5:
                    break
        return active

    def _refresh(self, card_id: str, status: str, lookup=None) -> str:
        if lookup:
            task = lookup(card_id)
            if not task:
                return "status unavailable"
        else:
            task = self.call_tool("kanban_show", {"task_id": card_id}).get("task") or {}
        fresh = task.get("status") or status
        if fresh != status:
            completed_at = (task.get("completed_at") or time.time()) if fresh in TERMINAL else None
            self.jobs.set_status(card_id, fresh, completed_at)
        return fresh

    # -- tools --------------------------------------------------------------------------------
    def background(self, args: dict, **_: Any) -> str:
        s = self._session()
        member = self._member(s)
        if (s["platform"] or s["chat_id"]) and not self.authorized_chat(s):
            return _err("Background jobs require a roster member on a configured platform.")
        goal = str(args.get("goal") or "").strip()
        if not goal:
            return _err("goal is required")
        title = title_from(goal)
        from_chat = bool(s["platform"] and s["chat_id"])
        # From a chat, park the job until its result is routed to the agent (wake), so a fast job
        # can't finish first and reach the user as a raw board notification.
        result = self.call_tool("kanban_create", {
            "title": title, "body": job_body(goal, str(args.get("details") or ""), member),
            "assignee": self.assignee, **({"initial_status": "blocked"} if from_chat else {}),
        })
        card_id = result.get("task_id")
        if not card_id:
            return _err(f"could not start the job: {result.get('error') or result}")
        self.jobs.add(card_id, self._chat_key(s), title)
        if from_chat:
            self.wake(card_id, s)
        return json.dumps({"job": card_id, "status": "started",
                           "note": "Say what is running in one line. The result comes back here. Omit the job ID."})

    def steer(self, args: dict, **_: Any) -> str:
        job, message = str(args.get("job") or "").strip(), str(args.get("message") or "").strip()
        if not job or not message:
            return _err("job and message are required")
        s = self._session()
        if (s["platform"] or s["chat_id"]) and not self.authorized_chat(s):
            return _err("Steering requires a roster member on a configured platform.")
        if not self.jobs.belongs_to(job, self._chat_key(s)):
            return _err("No such job in this chat.")
        member = self._member(s)
        who = member.name if member else "the requester"
        result = self.call_tool("kanban_comment", {"task_id": job, "body": f"Follow-up from {who}: {message}"})
        if result.get("error"):
            return _err(f"could not reach that job: {result['error']}")
        return json.dumps({"job": job, "status": "delivered"})


def _err(message: str) -> str:
    return json.dumps({"error": message})


def parse_tool_result(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {"error": f"unparseable tool result: {raw!r}"}
    return parsed if isinstance(parsed, dict) else {"result": parsed}
