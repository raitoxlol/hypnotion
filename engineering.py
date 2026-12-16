"""Durable engineering requests. Only the elected gateway hands work to Hermes or T3."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import uuid
from dataclasses import dataclass

from . import blueprint, hermes_jobs
from .core import title_from

CODE_SCHEMA = {
    "name": "hypnotion_code",
    "description": (
        "Queue one independent software change in a separate Git worktree. Use the exact configured "
        "owner/repo. Include acceptance criteria. Use hypnotion_batch for multiple independent "
        "tasks. Never duplicate existing work. Default to local commits. Only request a PR if the owner "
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

MAX_BATCH = 8
BATCH_SCHEMA = {
    "name": "hypnotion_batch",
    "description": (
        "Queue 2–8 independent software changes from one owner request for a single recap in "
        "this chat. Each change gets its own worktree. Keep dependent edits in one hypnotion_code "
        "job. Use only configured repositories. Default to local commits. Set pr only on items "
        "the owner explicitly asked to publish. If any item is invalid or active, none are added."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "changes": {"type": "array", "minItems": 2, "maxItems": MAX_BATCH,
                        "items": CODE_SCHEMA["parameters"]},
        },
        "required": ["changes"],
        "additionalProperties": False,
    },
}


@dataclass(frozen=True)
class Change:
    task_id: str
    key: str
    title: str
    spec: dict

    def summary(self):
        return {"title": self.title, "playbook": self.spec["playbook"],
                "delivery": "pull request" if self.spec["pr"] else "local commit"}


LAUNCH_TIMEOUT = 120
STALE_LAUNCH = 300
UNKNOWN = "Launch unconfirmed. Check the T3 project before retrying to avoid duplicate work."


def projects_from(config, assignee="default"):
    """Only the local operator supplies a project path or ID and a worktree base."""
    projects = {}
    if not isinstance(config, dict):
        raise ValueError("code_projects must map owner/repo to a project and base")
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
        runner = entry.get("runner", "t3")
        if runner not in ("hermes", "t3"):
            raise ValueError(f"Choose hermes or t3 as the runner for {repo}")
        if runner == "hermes":
            board = entry.get("board", "default")
            if not isinstance(board, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", board):
                raise ValueError(f"Set a Hermes board slug for {repo}")
            if not projects[repo.lower()]["project"].startswith("/"):
                raise ValueError(f"Set project to the absolute Git repository path for {repo}")
            if projects[repo.lower()]["ci_fixes"]:
                raise ValueError(f"Automatic CI retries require the T3 runner for {repo}")
            projects[repo.lower()].update(runner=runner, assignee=assignee, board=board)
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
        f"{spec['base']} in {spec['repo']} and include its URL."
        + ("" if spec.get("runner") == "hermes" else " Link it in T3.")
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
        return self._submit([args], session_key, actor, platform)

    def enqueue_batch(self, args, session_key, actor, platform):
        changes = args.get("changes") if isinstance(args, dict) else None
        if not isinstance(changes, list) or not 2 <= len(changes) <= MAX_BATCH or len(args) != 1:
            return {"error": f"Provide 2 to {MAX_BATCH} independent changes. Nothing queued."}
        return self._submit(changes, session_key, actor, platform)

    def _submit(self, changes, session_key, actor, platform):
        if not session_key or not self.authorized(actor, platform):
            return {"error": "Coding jobs require an owner in a configured chat."}
        if self.watch._paused():
            return {"error": "New work is paused. Wait for RESUME."}
        batch = len(changes) > 1
        ready = self.plan(changes, session_key, actor, platform)
        if isinstance(ready, dict):
            return ready

        with self.lock, self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if self.watch._paused():
                return {"error": "New work is paused. Wait for RESUME."}
            for item in ready:
                existing = self.conn.execute(
                    "SELECT title FROM t3_jobs WHERE build_key=? AND state!='finished'", (item.key,)).fetchone()
                if existing:
                    return {"status": "already active", "title": existing[0],
                            "note": "Nothing queued. New constraints were not applied."}
            now = self.watch._now()
            group = None
            if batch:
                group = self.conn.execute(
                    "INSERT INTO t3_batches(session_key,created_at) VALUES (?,?)", (session_key, now)).lastrowid
            self.conn.executemany(
                "INSERT INTO t3_jobs(thread_id,session_key,title,created_at,state,build,build_key,batch_id,batch_pos) "
                "VALUES (?,?,?,?,'queued',?,?,?,?)",
                [("queue:" + item.task_id, session_key, item.title, now, json.dumps(item.spec), item.key,
                  group, i if batch else None) for i, item in enumerate(ready, 1)])
        if not batch:
            return {"status": "queued", **ready[0].summary()}
        return {"status": "queued", "changes": [item.summary() for item in ready],
                "parallel_limit": self.slots, "note": "One recap when all finish. Decisions come through as needed."}

    def plan(self, changes, session_key, actor, platform):
        """Validate one submission without queuing it, including future scheduled requests."""
        batch = len(changes) > 1
        ready = []
        for i, args in enumerate(changes, 1):
            item = self._prepare(args, session_key, actor, platform)
            if isinstance(item, str):
                return {"error": f"Change {i}: {item} Nothing queued." if batch else item}
            if any(other.key == item.key for other in ready):
                return {"error": f"Change {i} duplicates an earlier change. Nothing queued."}
            ready.append(item)
        return ready

    def _prepare(self, args, session_key, actor, platform) -> Change | str:
        if not isinstance(args, dict) or not args.keys() <= CODE_SCHEMA["parameters"]["properties"].keys():
            return "Use only the supported change fields."
        if any(not isinstance(args.get(k), str) for k in ("repo", "goal", "acceptance")):
            return "Provide a repository, change and acceptance criteria as text."
        repo = args["repo"].strip().lower()
        project = self.projects.get(repo)
        if not project:
            return "Choose a configured repository from code_projects."
        goal = args["goal"].strip()
        acceptance = args["acceptance"].strip()
        pr = args.get("pr", False)
        if not goal or not acceptance:
            return "Provide the change and its acceptance criteria."
        if type(pr) is not bool or (pr and not project["allow_pr"]):
            return "PR delivery is disabled for this project. Ask before switching to local work."
        kind = args.get("playbook", blueprint.playbook(goal))
        if not isinstance(kind, str) or kind not in blueprint.PLAYBOOKS:
            return "Choose bugfix, feature, refactor or performance."
        key = hashlib.sha256(json.dumps([session_key, repo, " ".join(goal.split()), pr]).encode()).hexdigest()
        task_id = uuid.uuid4().hex
        spec = dict(project, repo=repo, goal=goal, acceptance=acceptance, actor=actor, playbook=kind,
                    platform=platform, pr=pr, branch=f"hypnotion/{task_id[:12]}")
        if "factory" in project:
            try:
                spec["workflow"] = blueprint.load(project["factory"], repo)
            except (OSError, ValueError, RecursionError, ImportError):
                return "Cannot load this project's factory. Check the path and supported blueprint."
        title = f"{repo} · {title_from(goal)}"
        return Change(task_id, key, title, spec)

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
        note = ("[Hypnotion: report this coding blocker briefly. Do not start another job automatically.]\n"
                f"{title}\n{reason}")
        return self.watch.reports.finish(tid, key, title, "blocked", note, from_state="launching", detail=reason)

    def dispatch(self):
        with self.lock:
            stale = self.conn.execute(
                "SELECT thread_id, session_key, title, build FROM t3_jobs WHERE state='launching' AND claimed_at<?",
                (self.watch._now() - STALE_LAUNCH,)).fetchall()
        delivered = sum(self._blocked(row, hermes_jobs.UNCONFIRMED if json.loads(row[3]).get("runner") == "hermes"
                                      else UNKNOWN) for row in stale)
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
                    or project.get("runner") != spec.get("runner")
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
            native = spec.get("runner") == "hermes"
            tid = hermes_jobs.start(spec, title, brief(spec)) if native else launch(self.binary, spec, title)
            if not tid:
                delivered += self._blocked(row, hermes_jobs.UNCONFIRMED if native else UNKNOWN)
                continue
            metadata = {k: spec[k] for k in ("repo", "branch", "base", "pr")}
            if native:
                metadata.update(runner="hermes", board=spec["board"], project=spec["project"],
                                assignee=spec["assignee"])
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
                delivered += self._blocked(row, hermes_jobs.UNCONFIRMED if native else UNKNOWN)
        return delivered

    def steer(self, args, session_key, actor, platform):
        if not session_key or not self.authorized(actor, platform) or self.watch._paused():
            return {"error": "An owner in the original chat must steer active work while unpaused."}
        tid = args.get("job")
        message, resume = args.get("message"), args.get("resume", False)
        if not isinstance(message, str) or not message.strip() or type(resume) is not bool:
            return {"error": "Provide the owner's message and an optional boolean resume."}
        job = self.watch.job(tid)
        if (not job or job["session_key"] != session_key or job["state"] != "watching" or not job["build"]
                or job["ci_since"] is not None):
            return {"error": "No matching Hermes coding worker in this chat."}
        spec = json.loads(job["build"])
        project = self.projects.get(spec["repo"]) or {}
        if spec.get("runner") != "hermes" or any(
                project.get(k) != spec.get(k) for k in ("runner", "board", "project", "base", "assignee")):
            return {"error": "The original Hermes project is unavailable."}
        result = hermes_jobs.steer(tid, spec, message.strip(), resume)
        if result.get("status") == "resumed":
            # The next question may arrive before the poller sees the intervening ready state.
            with self.lock, self.conn:
                self.conn.execute(
                    "UPDATE t3_jobs SET board_state='ready',needs_input=0,asked=0 "
                    "WHERE thread_id=? AND session_key=? AND state='watching'", (tid, session_key))
        return result


def local_commit(spec, thread):
    """Check the assigned worktree without executing any worker-supplied proof command."""
    path = thread.get("worktreePath")
    if not path or not isinstance(path, str):
        return ""

    def git(*args):
        return subprocess.check_output(["git", "-C", path, *args], text=True, timeout=10,
                                       stderr=subprocess.DEVNULL).strip()

    try:
        if git("branch", "--show-current") != spec["branch"]:
            return ""
        if "playbook" in spec or spec.get("runner") == "hermes":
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
