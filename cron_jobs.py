"""The jobs an owner can schedule. Reuse Hypnotion's checks and queues."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import sqlite3

from . import hermes_jobs
from .core import TERMINAL, find_member, job_body, title_from
from .crons import ACTIONS, JobError, Result
from .engineering import BATCH_SCHEMA, CODE_SCHEMA, MAX_BATCH
from .hypnotion import BACKGROUND_SCHEMA
from .qol import EMPTY_BRIEF

_KINDS = {
    "reminder": {"message"}, "brief": {"only_changes"},
    "ci": {"repo", "workflow"}, "issues": {"repo", "label"}, "vercel": {"project"},
    "background": {"goal", "details"}, "code": set(CODE_SCHEMA["parameters"]["properties"]),
    "batch": {"changes"},
}

CRON_SCHEMA = {
    "name": "hypnotion_cron",
    "description": (
        "Manage Hypnotion schedules in this owner's private chat. Only schedule work the owner explicitly "
        "requests. Use preview to resolve timing, list to resolve names. Report the next run and timezone. "
        "A brief summarizes this chat's tracked work. ci, issues and vercel report new findings only. "
        "Use background for recurring research or drafts, code for one change, batch for 2–8 independent "
        "changes. Coding defaults to local commits. Only set pr when explicitly asked for scheduled PRs. "
        "Use run for one extra occurrence. Pause holds future work. Remove deletes this schedule and history."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "name": {"type": "string", "description": "Unique short name. Required except for list and preview."},
            "schedule": {"type": "string", "description": "Five-field cron, weekdays 09:00, every 2h, "
                         "in 30m or a future ISO date and time. Required for preview and create."},
            "timezone": {"type": "string", "description": "IANA zone. Defaults to the profile zone or UTC."},
            "repeat": {"type": "integer", "minimum": 0, "maximum": 10000,
                       "description": "Automatic runs, 0 for unlimited. Setting repeat resets the count."},
            "missed": {"type": "string", "enum": ["latest", "skip"],
                       "description": "After downtime run once (default) or skip missed minutes."},
            "job": {
                "type": "object", "additionalProperties": False, "required": ["kind"],
                "description": "Required for create. When changing the task, provide the complete replacement.",
                "properties": {
                    "kind": {"type": "string", "enum": list(_KINDS)},
                    "message": {"type": "string", "description": "Text to remind the owner about."},
                    "only_changes": {"type": "boolean", "description": "Brief only. Skip empty or unchanged reports."},
                    "workflow": {"type": "string", "description": "CI only. Exact workflow name on main."},
                    "label": {"type": "string", "description": "Issues only. Override the configured issue label."},
                    "project": {"type": "string", "description": "Vercel only. Exact project name."},
                    **CODE_SCHEMA["parameters"]["properties"],
                    **BACKGROUND_SCHEMA["parameters"]["properties"],
                    **BATCH_SCHEMA["parameters"]["properties"],
                },
            },
        },
        "required": ["action"],
        "additionalProperties": False,
    },
}


def _text(job, key):
    value = job.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > 4000:
        raise JobError(f"Provide {key} as 1–4000 characters of text.")


def _repositories(job, cfg):
    repos = cfg.get("repos") or []
    if not isinstance(repos, list) or not all(isinstance(r, str) and r.strip() for r in repos):
        raise JobError("Use a list of owner/repo names for repos in this profile.")
    if "repo" in job:
        for repo in repos:
            if job["repo"].casefold() == repo.casefold():
                return [repo]
        raise JobError("Add that repository to repos in this profile before selecting it.")
    if not repos and cfg.get("discover_repos") is not True:
        raise JobError("Set repos or enable discover_repos in this profile before checking GitHub.")
    return repos


class Jobs:
    def __init__(self, *, bot, engineering, data_dir, brief):
        self.bot, self.engineering, self.data_dir, self.brief = bot, engineering, data_dir, brief

    def validate(self, job, route):
        if not isinstance(job, dict) or not isinstance(job.get("kind"), str) or job["kind"] not in _KINDS:
            raise JobError("Choose a supported job kind: " + ", ".join(_KINDS) + ".")
        kind = job["kind"]
        if job.keys() - {"kind"} - _KINDS[kind]:
            raise JobError(f"Unexpected fields for {kind}.")
        if len(json.dumps(job, ensure_ascii=False)) > 40000:
            raise JobError("Shorten the scheduled job to 40000 characters.")
        if kind == "reminder":
            _text(job, "message")
        elif kind == "brief":
            if type(job.get("only_changes", False)) is not bool:
                raise JobError("only_changes must be true or false.")
        elif kind == "background":
            _text(job, "goal")
            if "details" in job and (not isinstance(job["details"], str) or len(job["details"]) > 8000):
                raise JobError("Use text up to 8000 characters for details.")
        elif kind in ("code", "batch"):
            changes = job.get("changes") if kind == "batch" else [_change(job)]
            if kind == "batch" and (not isinstance(changes, list) or not 2 <= len(changes) <= MAX_BATCH):
                raise JobError(f"Provide 2–{MAX_BATCH} independent changes.")
            items = self.engineering.plan(changes, route.key, route.actor, route.platform)
            if isinstance(items, dict):
                raise JobError(items["error"])
        elif kind in ("ci", "issues", "vercel"):
            for key in _KINDS[kind] & job.keys():
                value = job[key]
                if (not isinstance(value, str) or not value or value != value.strip()
                        or not value.isprintable() or len(value) > 180):
                    raise JobError(f"Use a short, single-line {key}.")
            if kind in ("ci", "issues"):
                from . import intake
                _repositories(job, intake.settings(self.data_dir))

    def execute(self, job, route, run_id, cursor):
        kind = job["kind"]
        if kind == "reminder":
            return Result("reported", "Reminder prepared.", job["message"])
        if kind == "brief":
            text = self.brief(route)
            fingerprint = hashlib.sha256(text.encode()).hexdigest()
            if job.get("only_changes") and (cursor == fingerprint or text == EMPTY_BRIEF):
                return Result("quiet", "No new work to report.", cursor=fingerprint)
            return Result("reported", "Work brief prepared.", text, fingerprint)
        if kind in ("ci", "issues", "vercel"):
            return _check(job, self.data_dir, cursor)
        if kind == "background":
            return _background(self.bot, job, route, run_id, cursor)
        if kind == "batch":
            out = self.engineering.enqueue_batch(_change(job), route.key, route.actor, route.platform)
        else:
            out = self.engineering.enqueue(_change(job), route.key, route.actor, route.platform)
        if "error" in out:
            raise JobError(out["error"])
        if out["status"] == "already active":
            return Result("skipped", "Matching work is still active. Nothing added.")
        return Result("queued", f"Queued {len(out['changes'])} changes." if kind == "batch" else out["title"])


def _change(job):
    return {k: v for k, v in job.items() if k != "kind"}


def _background(bot, job, route, run_id, previous):
    # The gateway poller has no inbound session. Bind the task to the saved
    # source explicitly and subscribe before allowing a worker to pick it up.
    from hermes_cli import kanban_db_notify
    from hermes_cli.profiles import current_profile_name

    member = find_member(bot.roster, route.actor)
    if not member or member.role != "owner":
        raise JobError("Scheduling owner is no longer configured.")
    title = title_from(job["goal"])
    body = job_body(job["goal"], job.get("details", ""), member)
    with hermes_jobs.board("default") as (kb, db):
        if previous:
            before = kb.get_task(db, previous)
            if before and before.status not in TERMINAL:
                return Result("skipped", "Previous background job is still open.")
        card = kb.create_task(db, title=title, body=body, board="default", project_id="",
                              assignee=bot.assignee, created_by="hypnotion", initial_status="blocked",
                              idempotency_key="hypnotion:cron:" + run_id)
        try:
            kanban_db_notify.add_notify_sub(
                db, task_id=card, platform=route.platform, chat_id=route.chat, thread_id=route.thread or None,
                chat_type="dm", user_id=route.actor, notifier_profile=current_profile_name("default"),
                delivery_mode="wake")
            bot.jobs.add(card, route.chat_key(), title)
            if kb.unblock_task(db, card):
                return Result("started", title, cursor=card)
        except Exception:
            error = "Could not confirm setup of the scheduled task. Inspect the Kanban board."
        else:
            error = "Could not confirm release of the scheduled task. Inspect the Kanban board."
        return Result("uncertain", error, error, card)


def _check(job, directory, previous):
    """Each schedule owns a separate observation history. Commit it with the report."""
    from . import intake
    kind = job["kind"]

    def github(args):
        result = intake.gh(args)
        if not isinstance(result, list):
            raise JobError("Could not read GitHub. Check gh access and the configured repositories.")
        if "workflow" in job and args[0] == "run":
            return [r for r in result if r.get("workflowName") == job["workflow"]]
        return result

    def deployments(_):
        data = intake._vercel_deployments(directory)
        if not isinstance(data, dict) or not isinstance(data.get("deployments"), list):
            raise JobError("Could not read Vercel production deployments. Check access.")
        if "project" in job:
            return {"deployments": [d for d in data["deployments"] if d.get("name") == job["project"]]}
        return data

    # The standalone scanner has its own persistent ledger. Copy the small set
    # of keys for this schedule into the same scanner without stealing its alerts.
    with closing(sqlite3.connect(":memory:")) as db:
        ledger = intake.Ledger(db)
        if previous:
            db.executemany("INSERT INTO seen VALUES (?,?,?,?,?,?)", json.loads(previous))
        if kind == "vercel":
            lines = intake.vercel(ledger, deployments)
        else:
            cfg = intake.settings(directory)
            repos = _repositories(job, cfg)
            if not repos:
                repos = intake.default_repos(github)
            if kind == "ci":
                lines = intake.ci(ledger, repos, github)
            else:
                label = job.get("label") or cfg.get("label") or directory.name
                lines = intake.issues(ledger, repos, label, github)
        cursor = json.dumps(db.execute("SELECT key,sig,attempts,frozen,told,at FROM seen").fetchall())
    if not lines:
        return Result("quiet", "No new findings.", cursor=cursor)
    return Result("reported", f"New findings: {len(lines)}.", "\n".join(lines), cursor)
