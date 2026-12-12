"""Durable engineering requests. Only the elected gateway starts T3 workers."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import uuid

from . import blueprint
from .core import title_from

CODE_SCHEMA = {
    "name": "resident_code",
    "description": (
        "Queue one independent software change in a separate T3 worktree. Use the exact configured "
        "owner/repo. Include acceptance criteria. Call once per independent task, never for a "
        "follow-up to an existing job. Default to local commits. Only request a PR if the owner "
        "explicitly asks to publish this change. Results come back to this chat."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "Configured owner/repo."},
            "goal": {"type": "string", "description": "The requested change and relevant constraints."},
            "acceptance": {"type": "string", "description": "Observable behavior to verify, including edge cases."},
            "playbook": {"type": "string", "enum": list(blueprint.PLAYBOOKS),
                         "description": "Choose the verification approach for this task. Inferred if omitted."},
            "pr": {"type": "boolean", "description": "Open a pull request. Defaults to false."},
        },
        "required": ["repo", "goal", "acceptance"],
        "additionalProperties": False,
    },
}

LAUNCH_TIMEOUT = 120
STALE_LAUNCH = 300
UNKNOWN = "Launch unconfirmed. Check the T3 project before retrying to avoid duplicate work."


def projects_from(config):
    """Only the local operator supplies a project path or ID and a worktree base."""
    projects = {}
    if not isinstance(config, dict):
        raise ValueError("code_projects must map owner/repo to a T3 project and base")
    for repo, entry in config.items():
        if not isinstance(repo, str) or not re.fullmatch(r"[a-zA-Z0-9][\w.-]*/[\w.-]+", repo, re.ASCII):
            raise ValueError("code_projects keys must be owner/repo")
        if not isinstance(entry, dict) or any(
            not isinstance(entry.get(k), str) or not entry[k].strip() or entry[k].strip().startswith("-")
            for k in ("project", "base")
        ):
            raise ValueError(f"Set project and base for {repo}")
        if repo.lower() in projects:
            raise ValueError("Duplicate repository in code_projects")
        projects[repo.lower()] = {"project": entry["project"].strip(), "base": entry["base"].strip(),
                                  "allow_pr": entry.get("allow_pr") is True,
                                  "ci_fixes": entry.get("ci_fixes") is True}
        if "factory" in entry:
            if not isinstance(entry["factory"], str) or not entry["factory"].startswith("/"):
                raise ValueError("factory must be an absolute directory")
            projects[repo.lower()]["factory"] = entry["factory"]
    return projects


def brief(spec):
    kind = spec.get("playbook") or blueprint.playbook(spec["goal"])
    workflow = spec.get("workflow", "")
    delivery = (
        "The owner requested a PR. After testing, push only this branch, open a PR against "
        f"{spec['base']} in {spec['repo']}, link it in T3 and include its URL."
        if spec["pr"] else
        "Keep the commit local. Do not push, create a PR or publish anything."
    )
    return (
        f"Work in your assigned worktree on {spec['branch']} for {spec['repo']}. "
        "Confirm the repository and branch match before editing. Follow repository instructions. "
        "Implement the requested change, add regression coverage, run the relevant checks and inspect the diff. "
        "Commit only your changes. Never merge, deploy or modify the base branch. "
        f"{delivery}\n\nGoal\n{spec['goal']}\n\nAcceptance criteria\n{spec['acceptance']}\n\n"
        f"Playbook — {kind}\n{blueprint.PLAYBOOKS[kind]}\n{workflow}\n"
        "Report what changed, the commit, tests actually run and their results, plus any gaps. "
        "If blocked, state the blocker and the one decision or action needed. Never invent evidence."
        + ("\n" + blueprint.RECEIPT if workflow else "")
    )


def launch(binary, spec, title):
    cmd = [binary, "thread", "start", spec["project"], "-", "--json", "--title", title,
           "--worktree", spec["base"], "--branch", spec["branch"]]
    try:
        proc = subprocess.run(cmd, input=brief(spec), capture_output=True, text=True, timeout=LAUNCH_TIMEOUT)
        data = json.loads(proc.stdout) if proc.returncode == 0 else {}
        tid = data.get("threadId") if isinstance(data, dict) else None
        if isinstance(tid, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9:_.-]*", tid):
            return tid
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


class Engineering:
    """Use the watcher's job row from queue admission through review and reporting."""

    def __init__(self, watch, projects, slots, binary, authorized):
        self.watch = watch
        self.conn, self.lock = watch._conn, watch._lock
        self.projects, self.binary, self.authorized = projects, binary, authorized
        if type(slots) is not int or not 1 <= slots <= 8:
            raise ValueError("code_slots must be an integer from 1 to 8")
        self.slots = slots

    def enqueue(self, args, session_key, actor, platform):
        if not session_key or not self.authorized(actor, platform):
            return {"error": "Coding jobs require an owner in a configured chat."}
        if self.watch._paused():
            return {"error": "New work is paused. Wait for RESUME."}
        repo = str(args.get("repo") or "").strip().lower()
        project = self.projects.get(repo)
        if not project:
            return {"error": "Choose a configured repository from code_projects."}
        goal = str(args.get("goal") or "").strip()
        acceptance = str(args.get("acceptance") or "").strip()
        pr = args.get("pr", False)
        if not goal or not acceptance:
            return {"error": "Provide the change and its acceptance criteria."}
        if type(pr) is not bool or (pr and not project["allow_pr"]):
            return {"error": "PR delivery is disabled for this project. Ask before switching to local work."}
        kind = args.get("playbook", blueprint.playbook(goal))
        if not isinstance(kind, str) or kind not in blueprint.PLAYBOOKS:
            return {"error": "Choose bugfix, feature, refactor or performance."}
        key = hashlib.sha256(json.dumps([session_key, repo, " ".join(goal.split()), pr]).encode()).hexdigest()
        task_id = uuid.uuid4().hex
        spec = dict(project, repo=repo, goal=goal, acceptance=acceptance, actor=actor, playbook=kind,
                    platform=platform, pr=pr, branch=f"resident/{task_id[:12]}")
        if "factory" in project:
            try:
                spec["workflow"] = blueprint.load(project["factory"], repo)
            except (OSError, ValueError, RecursionError, ImportError):
                return {"error": "Cannot load this project's factory. Check the path and supported blueprint."}
        title = f"{repo} · {title_from(goal)}"
        with self.lock, self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            existing = self.conn.execute(
                "SELECT title FROM t3_jobs WHERE build_key=? AND state!='finished'", (key,)).fetchone()
            if existing:
                return {"status": "already active", "title": existing[0],
                        "note": "No duplicate started. New constraints were not applied."}
            self.conn.execute(
                "INSERT INTO t3_jobs(thread_id,session_key,title,created_at,state,build,build_key) "
                "VALUES (?,?,?,?,'queued',?,?)",
                ("queue:" + task_id, session_key, title, self.watch._now(), json.dumps(spec), key))
        return {"status": "queued", "title": title, "playbook": kind,
                "delivery": "pull request" if pr else "local commit"}

    def _claim(self):
        with self.lock, self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            busy = self.conn.execute(
                "SELECT COUNT(*) FROM t3_jobs WHERE build IS NOT NULL AND state NOT IN ('finished','queued')"
            ).fetchone()[0]
            if busy >= self.slots:
                return None
            row = self.conn.execute(
                "SELECT thread_id,session_key,title,build FROM t3_jobs WHERE state='queued' "
                "ORDER BY created_at,rowid LIMIT 1").fetchone()
            if row:
                self.conn.execute("UPDATE t3_jobs SET state='launching',claimed_at=? WHERE thread_id=?",
                                  (self.watch._now(), row[0]))
            return row

    def _blocked(self, row, reason):
        tid, key, title, _ = row
        note = ("[Resident: report this coding blocker briefly. Do not start another job automatically.]\n"
                f"{title}\n{reason}")
        return self.watch.reports.finish(tid, key, title, "blocked", note, from_state="launching")

    def dispatch(self):
        with self.lock:
            stale = self.conn.execute(
                "SELECT thread_id, session_key, title, build FROM t3_jobs WHERE state='launching' AND claimed_at<?",
                (self.watch._now() - STALE_LAUNCH,)).fetchall()
        delivered = sum(self._blocked(row, UNKNOWN) for row in stale)
        for _ in range(self.slots):
            if self.watch._paused():
                break
            row = self._claim()
            if not row:
                break
            pending, _, title, raw = row
            spec = json.loads(raw)
            project = self.projects.get(spec["repo"])
            if (not project or project.get("factory") != spec.get("factory")
                    or any(spec.get(k, False) != v for k, v in project.items())
                    or not self.authorized(spec["actor"], spec["platform"])):
                delivered += self._blocked(row, "Project settings or owner access changed. Check the configuration.")
                continue
            if "factory" in project:
                try:
                    current = blueprint.load(project["factory"], spec["repo"])
                except (OSError, ValueError, RecursionError, ImportError):
                    current = None
                if not current or current != spec.get("workflow"):
                    delivered += self._blocked(row, "Factory changed or unavailable. Check it before resubmitting.")
                    continue
            if self.watch._paused():
                self.watch._claim(pending, "launching", "queued")
                break
            tid = launch(self.binary, spec, title)
            if not tid:
                delivered += self._blocked(row, UNKNOWN)
                continue
            metadata = {k: spec[k] for k in ("repo", "branch", "base", "pr")}
            if "workflow" in spec:
                metadata.update(playbook=spec["playbook"], acceptance=spec["acceptance"])
            if spec["pr"] and project["ci_fixes"]:
                metadata["ci_project"] = project["project"]
            try:
                with self.lock, self.conn:
                    self.conn.execute(
                        "UPDATE t3_jobs SET thread_id=?, state='watching', claimed_at=NULL, created_at=?, build=? "
                        "WHERE thread_id=? AND state='launching'",
                        (tid, self.watch._now(), json.dumps(metadata), pending))
            except sqlite3.IntegrityError:
                delivered += self._blocked(row, UNKNOWN)
        return delivered


def local_commit(spec, thread):
    """Check the T3 worktree, without executing any worker-supplied proof command."""
    path = thread.get("worktreePath")
    if not path or not isinstance(path, str):
        return ""

    def git(*args):
        return subprocess.check_output(["git", "-C", path, *args], text=True, timeout=10,
                                       stderr=subprocess.DEVNULL).strip()

    try:
        if git("branch", "--show-current") != spec["branch"]:
            return ""
        if "playbook" in spec:
            if git("status", "--porcelain", "--untracked-files=normal"):
                return ""
            if not git("diff", "--no-ext-diff", "--name-only", spec["base"] + "...HEAD"):
                return ""
        return git("rev-list", "-1", spec["base"] + "..HEAD")
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def pull_request(spec):
    """Look up this exact branch in the configured GitHub repository."""
    fields = "url,state,isDraft,isCrossRepository,headRefName,headRefOid,baseRefName,statusCheckRollup"
    try:
        raw = subprocess.check_output(
            ["gh", "pr", "view", spec["branch"], "--repo", spec["repo"], "--json", fields],
            text=True, stderr=subprocess.DEVNULL, timeout=20)
        data = json.loads(raw)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "", "", "PR unverified"
    if (not isinstance(data, dict) or data.get("state") != "OPEN" or data.get("isCrossRepository") is not False
            or data.get("headRefName") != spec["branch"] or data.get("baseRefName") != spec["base"]
            or not re.fullmatch(r"https://github\.com/" + re.escape(spec["repo"]) + r"/pull/\d+",
                                str(data.get("url")), re.I)
            or not re.fullmatch(r"[a-f0-9]{40}", str(data.get("headRefOid")))):
        return "", "", "PR unverified"
    checks = data.get("statusCheckRollup") or []
    if not isinstance(checks, list) or any(not isinstance(c, dict) for c in checks):
        return data["url"], data["headRefOid"], "checks unverified"
    states = {str(c.get("conclusion") or c.get("state") or "PENDING").upper() for c in checks}
    if data.get("isDraft") is not False:
        result = "draft PR"
    elif states & {"TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"}:
        result = "CI blocked"
    elif states & {"ERROR", "FAILURE"}:
        result = "CI failed"
    elif states - {"SUCCESS", "SKIPPED", "NEUTRAL"}:
        result = "CI pending"
    elif "SUCCESS" not in states:
        result = "no passing checks reported"
    else:
        result = "CI passed"
    return data["url"], data["headRefOid"], result
