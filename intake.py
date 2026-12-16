#!/usr/bin/env python3
"""Hypnotion intake: print work worth waking the agent for, or print nothing.

Runs as a heartbeat_library context_cmd: `python3 intake.py ci|issues|vercel`. Quiet by default.
Report each new failing revision once. After MAX_ATTEMPTS reports, freeze that key on the
next distinct failure until recovery. A changed revision is not evidence of a repair attempt.
While Hypnotion is paused (STOP), nothing prints.

State lives next to Hypnotion's other data: <profile>/plugin-data/hypnotion/intake.db.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterable, Optional

if __package__:
    from .profile_data import data_namespace
else:
    from profile_data import data_namespace

MAX_ATTEMPTS = 2


def intake_dir() -> Path:
    override = os.environ.get("HYPNOTION_DATA") or os.environ.get("RESIDENT_DATA")
    if override:
        return Path(override)
    root = Path(__file__).absolute().parents[2] / "plugin-data"
    return root / data_namespace(root)


DATA = intake_dir()


# ---------- the dedup + loop guard, shared by every source ----------

class Ledger:
    def __init__(self, conn: sqlite3.Connection, now: Callable[[], float] = time.time):
        self.conn, self.now = conn, now
        conn.execute("CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, sig TEXT, attempts INTEGER, "
                     "frozen INTEGER DEFAULT 0, told INTEGER DEFAULT 0, at REAL)")
        conn.commit()

    def failing(self, key: str, sig: str) -> Optional[str]:
        """'new' | 'again' (a new failing revision) | 'frozen' (tell once) | None (quiet)."""
        row = self.conn.execute("SELECT sig, attempts, frozen, told FROM seen WHERE key = ?", (key,)).fetchone()
        if row is None:
            self._put(key, sig, 1)
            return "new"
        old_sig, attempts, frozen, told = row
        if frozen:
            if told:
                return None
            self.conn.execute("UPDATE seen SET told = 1 WHERE key = ?", (key,))
            self.conn.commit()
            return "frozen"
        if sig == old_sig:
            return None
        if attempts >= MAX_ATTEMPTS:
            self.conn.execute("UPDATE seen SET sig = ?, frozen = 1, told = 1, at = ? WHERE key = ?",
                              (sig, self.now(), key))
            self.conn.commit()
            return "frozen"
        self._put(key, sig, attempts + 1)
        return "again"

    def attempts(self, key: str) -> int:
        row = self.conn.execute("SELECT attempts FROM seen WHERE key = ?", (key,)).fetchone()
        return row[0] if row else 0

    def clear(self, key: str) -> None:
        self.conn.execute("DELETE FROM seen WHERE key = ?", (key,))
        self.conn.commit()

    def keys(self, prefix: str) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT key FROM seen WHERE key LIKE ?", (prefix + "%",))]

    def _put(self, key: str, sig: str, attempts: int) -> None:
        self.conn.execute("INSERT OR REPLACE INTO seen (key, sig, attempts, frozen, told, at) VALUES (?, ?, ?, 0, 0, ?)",
                          (key, sig, attempts, self.now()))
        self.conn.commit()


def line(state: str, key: str, what: str, attempts: int) -> str:
    if state == "frozen":
        return (f"FROZEN {key}: Still failing after {MAX_ATTEMPTS} alerts. Further alerts paused until recovery. "
                f"Do not roll back production without explicit approval. {what}")
    tag = "new" if state == "new" else f"still failing, alert {attempts}/{MAX_ATTEMPTS}"
    return f"{key} [{tag}] {what}"


# ---------- sources ----------

def gh(args: list[str]):
    try:
        out = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=25)
        return json.loads(out.stdout or "null") if out.returncode == 0 else None
    except Exception:
        return None


def fan_out(fetch, repos: Iterable[str], args) -> list[tuple[str, object]]:
    """gh is slow per call; ask about every repo at once (the heartbeat gives us 40s)."""
    repos = list(repos)
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(zip(repos, pool.map(lambda r: fetch(args(r)), repos)))


def ci(ledger: Ledger, repos: Iterable[str], fetch=gh) -> list[str]:
    lines = []
    for repo, runs in fan_out(fetch, repos, lambda r: [
            "run", "list", "-R", r, "--branch", "main", "--limit", "10", "--json",
            "conclusion,status,workflowName,headSha,url"]):
        runs = runs or []
        latest: dict[str, dict] = {}
        for run in runs:  # newest first; keep each workflow's latest finished run
            if run.get("status") == "completed":
                latest.setdefault(run.get("workflowName") or "?", run)
        for wf, run in latest.items():
            key = f"ci:{repo}:{wf}"
            if run.get("conclusion") in ("success", "skipped", "neutral"):
                ledger.clear(key)
            elif run.get("conclusion") in ("failure", "timed_out", "startup_failure"):
                state = ledger.failing(key, str(run.get("headSha") or ""))
                if state:
                    lines.append(line(state, key, f"main is red at {str(run.get('headSha'))[:7]} {run.get('url')}",
                                      ledger.attempts(key)))
    return lines


def issues(ledger: Ledger, repos: Iterable[str], label: str, fetch=gh) -> list[str]:
    lines = []
    for repo, found in fan_out(fetch, repos, lambda r: [
            "issue", "list", "-R", r, "--label", label, "--state", "open", "--json",
            "number,title,url", "--limit", "10"]):
        if found is None:
            continue
        open_keys = set()
        for it in found:
            key = f"issue:{repo}#{it['number']}"
            open_keys.add(key)
            if ledger.failing(key, "open") == "new":
                lines.append(f"{key} [new] {it['title'][:90]} {it['url']}")
        for key in ledger.keys(f"issue:{repo}#"):
            if key not in open_keys:
                ledger.clear(key)
    return lines


def _vercel_get(path: str):
    home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "com.vercel.cli"
    try:
        token = json.loads((home / "auth.json").read_text()).get("token")
        team = json.loads((home / "config.json").read_text()).get("currentTeam")
    except (OSError, ValueError):
        return None
    if not token:
        return None
    url = f"https://api.vercel.com{path}" + (f"&teamId={team}" if team else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


EXECUTOR_URL = "https://mcp.executor.sh/mcp"
_ACCOUNT = __import__("re").compile(r"acc_[0-9a-f-]{36}")


def _executor_call(token: str, tool: str, arguments: dict):
    """One MCP tools/call against Executor over streamable HTTP. None on any failure."""
    sid = None

    def rpc(method, params, rid):
        nonlocal sid
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        if sid:
            headers["Mcp-Session-Id"] = sid
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if rid:
            body["id"] = rid
        with urllib.request.urlopen(urllib.request.Request(
                EXECUTOR_URL, json.dumps(body).encode(), headers), timeout=60) as r:
            sid = r.headers.get("Mcp-Session-Id") or sid
            text = r.read().decode()
        for ln in text.splitlines():
            if ln.startswith("data:"):
                text = ln[5:]
        return json.loads(text) if rid and text.strip() else None

    try:
        rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "hypnotion-intake", "version": "1"}}, 1)
        rpc("notifications/initialized", {}, 0)
        res = rpc("tools/call", {"name": tool, "arguments": arguments}, 2) or {}
        return json.loads(res["result"]["content"][0]["text"])
    except Exception:
        return None


def _vercel_via_executor(team: Optional[str], data_dir=None):
    """Executor's Vercel app, for when the local CLI login has gone stale."""
    try:
        tok = json.loads(((data_dir or DATA).parents[1] / "mcp-tokens" / "executor.json").read_text())
    except (OSError, ValueError):
        return None
    token = tok.get("access_token") or (tok.get("tokens") or {}).get("access_token")
    if not token:
        return None
    found = _executor_call(token, "search", {"query": "vercel getDeployments list deployments"})
    account = _ACCOUNT.search(json.dumps(found or {}))
    if not account:
        return None
    query = {"limit": 40, "target": "production", **({"teamId": team} if team else {})}
    out = _executor_call(token, "call", {"calls": [{"path": "tools.vercel.api.deployments.getDeployments",
                                                    "input": {"accountId": account.group(0), "input": {"query": query}}}]})
    try:
        return out["execution"]["value"][0]["value"]
    except (TypeError, KeyError, IndexError):
        return None


def _vercel_deployments(data_dir=None):
    data = _vercel_get("/v6/deployments?limit=40&target=production")
    if data is not None:
        return data
    try:
        home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "com.vercel.cli"
        team = json.loads((home / "config.json").read_text()).get("currentTeam")
    except (OSError, ValueError):
        team = None
    return _vercel_via_executor(team, data_dir) if settings(data_dir).get("executor_fallback") is True else None


def vercel(ledger: Ledger, fetch=lambda path: _vercel_deployments()) -> list[str]:
    data = fetch("/v6/deployments?limit=40&target=production")
    if not data:
        return []
    latest: dict[str, dict] = {}
    for dep in data.get("deployments") or []:  # newest first
        if dep.get("state") in ("READY", "ERROR", "CANCELED"):
            latest.setdefault(dep.get("name") or "?", dep)
    lines = []
    for name, dep in latest.items():
        key = f"vercel:{name}"
        if dep.get("state") == "READY":
            ledger.clear(key)
        elif dep.get("state") == "ERROR":
            state = ledger.failing(key, str(dep.get("uid") or ""))
            if state:
                lines.append(line(state, key, f"production deploy failed https://{dep.get('url')}",
                                  ledger.attempts(key)))
    return lines


# ---------- entry point ----------

def settings(data_dir=None) -> dict:
    try:
        settings = json.loads(((data_dir or DATA) / "intake.json").read_text())
        return settings if isinstance(settings, dict) else {}
    except (OSError, ValueError):
        return {}


def default_repos(fetch=None) -> list[str]:
    """Repos pushed to in the last two weeks, when none are configured."""
    found = (fetch or gh)(["repo", "list", "--limit", "40", "--json", "nameWithOwner,pushedAt,isArchived"]) or []
    cutoff = time.time() - 14 * 86400
    out = []
    for r in found:
        try:
            pushed = time.mktime(time.strptime(r["pushedAt"][:19], "%Y-%m-%dT%H:%M:%S"))
        except (KeyError, ValueError):
            continue
        if not r.get("isArchived") and pushed >= cutoff:
            out.append(r["nameWithOwner"])
    return out


def main(argv: list[str]) -> int:
    source = argv[1] if len(argv) > 1 else ""
    if (DATA / "paused").exists():
        return 0
    DATA.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(sqlite3.connect(DATA / "intake.db"))
    cfg = settings()
    repos = cfg.get("repos") or []
    if source in ("ci", "issues") and cfg.get("discover_repos") is True and not repos:
        repos = default_repos()
    if source == "ci":
        out = ci(ledger, repos)
    elif source == "issues":
        default_label = "resident" if DATA.name == "resident" else "hypnotion"
        out = issues(ledger, repos, cfg.get("label") or default_label)
    elif source == "vercel":
        out = vercel(ledger)
    else:
        print("usage: intake.py ci|issues|vercel", file=sys.stderr)
        return 2
    if out:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
