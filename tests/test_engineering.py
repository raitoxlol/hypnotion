"""Engineering queue from chat admission through isolated Git work and delivery."""
import json
import sqlite3
import subprocess

import pytest

from conftest import hypnotion

eng = hypnotion.engineering
REPO = "team/web"
REQUEST = {"repo": REPO, "goal": "Fix Safari login", "acceptance": "Redirect exactly once."}
PULL = "https://github.com/team/web/pull/9"


class World:
    def __init__(self, db, project="project-id", binary="t3", slots=2, review=False, ci_fixes=False):
        self.sent, self.started, self.reviews, self.threads = [], [], [], {}
        self.now = 1000
        self.paused = False
        self.access = True
        self.conn = sqlite3.connect(db)
        self.watch = hypnotion.T3Watch(
            self.conn, self.threads.get, self.deliver, now=lambda: self.now, paused=lambda: self.paused,
            start_review=self.review if review else None)
        projects = eng.projects_from({REPO: {
            "project": project, "base": "main", "allow_pr": True, "ci_fixes": ci_fixes}})
        self.queue = self.watch.engineering = eng.Engineering(
            self.watch, projects, slots, binary, lambda actor, platform: self.access and actor == "owner")

    def deliver(self, key, text):
        self.sent.append((key, text))
        return True

    def review(self, *args):
        self.reviews.append(args)
        self.threads["review"] = {"thread": {"activeRunId": "r1"}}
        return "review"

    def enqueue(self, key="here", actor="owner", **kw):
        return self.queue.enqueue({**REQUEST, **kw}, key, actor, "photon")

    def launch(self, binary, spec, title):
        self.started.append(spec)
        tid = f"t{len(self.started)}"
        self.threads[tid] = {"thread": {"activeRunId": "run", "title": title}}
        return tid

    def finish(self, tid="t1", path=None, text="Unit tests passed."):
        self.threads[tid] = {
            "thread": {"latestRunId": "r1", "status": "completed", "worktreePath": path, "projectId": "p1"},
            "messages": [{"role": "assistant", "text": text}],
        }


def test_queue_restart_limit_and_pause(tmp_path, monkeypatch):
    db = tmp_path / "jobs.db"
    first = World(db)
    assert first.enqueue()["status"] == "queued"
    assert first.enqueue(goal="Fix   Safari login")["status"] == "already active"
    first.enqueue(goal="Fix export")
    first.enqueue(goal="Fix menu", key="there")
    first.conn.close()
    w = World(db)
    monkeypatch.setattr(eng, "launch", w.launch)
    w.paused = True
    w.watch.poll_once()
    assert not w.started and "error" in w.enqueue(goal="More")
    assert len(w.watch.queued("here")) == 2 and len(w.watch.queued("there")) == 1
    w.paused = False
    w.watch.poll_once()
    assert [s["goal"] for s in w.started] == ["Fix Safari login", "Fix export"]
    assert w.enqueue()["status"] == "already active"
    w.watch.poll_once()
    assert len(w.started) == 2
    w.finish()
    assert w.watch.poll_once() == 1 and len(w.started) == 3
    assert "commit unverified" in w.sent[0][1]
    assert len(w.watch.open_in_chat("here")) == len(w.watch.open_in_chat("there")) == 1


def test_access_and_project_constraints(tmp_path, monkeypatch):
    w = World(tmp_path / "jobs.db")
    monkeypatch.setattr(eng, "launch", w.launch)
    assert "error" in w.enqueue(actor="member")
    assert "error" in w.enqueue(key="")
    assert "error" in w.enqueue(repo="/tmp/web")
    assert "error" in w.enqueue(acceptance=" ")
    assert "error" in w.enqueue(pr="false")
    w.queue.projects[REPO]["allow_pr"] = False
    assert "error" in w.enqueue(pr=True)
    assert w.enqueue()["status"] == "queued"
    w.access = False
    assert w.watch.poll_once() == 1 and not w.started
    assert "access changed" in w.sent[0][1]


def test_uncertain_launch_never_automatically_repeats(tmp_path, monkeypatch):
    db = tmp_path / "jobs.db"
    w = World(db)
    w.enqueue()
    assert w.queue._claim()
    again = World(db)
    monkeypatch.setattr(eng, "launch", again.launch)
    assert again.watch.poll_once() == 0 and not again.sent
    again.now += eng.STALE_LAUNCH + 1
    assert again.watch.poll_once() == 1
    assert again.watch.poll_once() == 0 and not again.started
    assert "unconfirmed" in again.sent[0][1]
    assert not again.watch.open_in_chat("here")


def test_real_git_worktrees_have_separate_commits_and_no_main_edits(tmp_path):
    def git(path, *args):
        return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()

    repo = tmp_path / "project with spaces"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "commit", "-qm", "base", "--allow-empty")
    base = git(repo, "rev-parse", "HEAD")
    binary = tmp_path / "t3"
    binary.write_text("""#!/usr/bin/env python3
import json, pathlib, subprocess, sys
a = sys.argv[1:]
assert a[:2] == ["thread", "start"] and a[3] == "-" and "--json" in a
branch = a[a.index("--branch") + 1]
path = pathlib.Path(a[2]).parent / branch
subprocess.run(["git", "-C", a[2], "worktree", "add", "-qb", branch, path, a[a.index("--worktree")+1]], check=True)
(path / 'brief').write_text(sys.stdin.read())
print(json.dumps({"threadId":branch.split("/")[-1]}))
""")
    binary.chmod(0o700)
    w = World(tmp_path / "jobs.db", str(repo), str(binary))
    w.enqueue()
    w.enqueue(goal="Add export")
    w.watch.poll_once()
    jobs = w.watch.watching()
    assert len(jobs) == 2
    for job in jobs:
        meta = json.loads(job["build"])
        path = tmp_path / meta["branch"]
        assert git(path, "branch", "--show-current") == meta["branch"]
        brief = (path / "brief").read_text()
        assert "Redirect exactly once." in brief and "Do not push" in brief
        assert "actor" not in meta and "goal" not in meta
        git(path, "add", "brief")
        git(path, "commit", "-qm", "test change")
        w.finish(job["thread_id"], str(path))
    assert w.watch.poll_once() == 2
    assert all("local commit " in text for _, text in w.sent)
    assert git(repo, "status", "--porcelain") == "" and git(repo, "rev-parse", "HEAD") == base


@pytest.fixture
def pr(tmp_path, monkeypatch, request):
    w = World(tmp_path / "jobs.db", review=True, ci_fixes=getattr(request, "param", False))
    monkeypatch.setattr(eng, "launch", w.launch)
    w.enqueue(pr=True)
    w.watch.poll_once()
    assert "open a PR" in eng.brief(w.started[0])
    data = {"state": "OPEN", "isCrossRepository": False, "isDraft": False, "url": PULL,
            "headRefOid": "a"*40, "headRefName": w.started[0]["branch"], "baseRefName": "main",
            "statusCheckRollup": [{"conclusion": "SUCCESS"}]}

    def gh(cmd, **kw):
        assert cmd[:6] == ["gh", "pr", "view", w.started[0]["branch"], "--repo", REPO]
        return json.dumps(data)

    monkeypatch.setattr(eng.subprocess, "check_output", gh)
    w.finish()
    return w, data


def test_pending_to_green_then_review(pr):
    w, data = pr
    data["statusCheckRollup"].append({"status": "IN_PROGRESS"})
    assert w.watch.poll_once() == 0 and not w.reviews
    assert w.watch.open_in_chat("here")[0][1] == "waiting on CI"
    data["statusCheckRollup"][1] = {"state": "SUCCESS"}
    assert w.watch.poll_once() == 0 and len(w.reviews) == 1
    w.finish("review", text="VERDICT: ship")
    assert w.watch.poll_once() == 1
    assert PULL in w.sent[0][1] and "CI passed" in w.sent[0][1] and "ship it?" in w.sent[0][1]


@pytest.mark.parametrize("field,value,outcome", [
    ("headRefName", "another", "PR unverified"),
    ("baseRefName", "dev", "PR unverified"),
    ("url", "https://github.com/other/web/pull/9", "PR unverified"),
    ("isCrossRepository", True, "PR unverified"),
    ("isDraft", True, "draft PR"),
    ("statusCheckRollup", [{"conclusion":"FAILURE"}], "CI failed"),
])
def test_no_review_on_unverified_or_failing_pr(pr, field, value, outcome):
    w, data = pr
    data[field] = value
    assert w.watch.poll_once() == 1 and not w.reviews
    assert outcome in w.sent[0][1] and "ship it?" not in w.sent[0][1]


def test_no_checks_stops_waiting_after_fifteen_minutes(pr):
    w, data = pr
    data["statusCheckRollup"] = []
    assert w.watch.poll_once() == 0
    w.now += 901
    assert w.watch.poll_once() == 1 and not w.reviews
    assert "no passing checks" in w.sent[0][1]


def test_changed_head_during_review_never_asks_to_ship(pr):
    w, data = pr
    w.watch.poll_once()
    data["headRefOid"] = "b"*40
    w.finish("review", text="VERDICT: ship")
    assert w.watch.poll_once() == 1
    assert "PR changed" in w.sent[0][1] and "ship it?" not in w.sent[0][1]


def test_missing_final_reply_eventually_releases_slot(tmp_path, monkeypatch):
    w = World(tmp_path / "jobs.db", slots=1)
    monkeypatch.setattr(eng, "launch", w.launch)
    w.enqueue()
    w.enqueue(goal="Next task")
    w.watch.poll_once()
    w.finish()
    w.threads["t1"]["messages"] = [{"role": "user", "text": "Fix it"}]
    assert w.watch.poll_once() == 0 and len(w.started) == 1
    w.now += 86401
    assert w.watch.poll_once() == 1 and len(w.started) == 2
    assert "blocker" in w.sent[0][1]


@pytest.fixture
def failing(pr, monkeypatch):
    w, data = pr
    data["statusCheckRollup"] = [{"conclusion": "FAILURE", "name": "untrusted check name"}]
    monkeypatch.setattr(eng, "local_commit", lambda *args: data["headRefOid"])
    fixes = []
    w.watch._send = lambda *args: fixes.append(args) or True
    return w, data, fixes


def test_ci_fixes_default_off_even_with_review(failing):
    w, _, fixes = failing
    w.queue.projects[REPO]["ci_fixes"] = True  # cannot opt in retroactively
    assert w.watch.poll_once() == 1
    assert not fixes and "CI failed" in w.sent[0][1]


@pytest.mark.parametrize("pr", [True], indirect=True)
@pytest.mark.parametrize("reason", ["paused", "revoked", "different base", "draft", "cancelled", "head mismatch"])
def test_ci_fix_requires_matching_live_permissions_and_commit(failing, reason, monkeypatch):
    w, data, fixes = failing
    if reason == "paused":
        w.paused = True
    elif reason == "revoked":
        w.queue.projects[REPO]["allow_pr"] = False
    elif reason == "different base":
        w.queue.projects[REPO]["base"] = "dev"
    elif reason == "draft":
        data["isDraft"] = True
    elif reason == "cancelled":
        data["statusCheckRollup"] = [{"conclusion": "CANCELLED"}]
    else:
        monkeypatch.setattr(eng, "local_commit", lambda *args: "b"*40)
    assert w.watch.poll_once() == 1 and not fixes and not w.reviews
    assert "ship it?" not in w.sent[0][1]


@pytest.mark.parametrize("pr", [True], indirect=True)
def test_failed_ci_to_green_without_a_review_or_chat_noise(failing):
    w, data, fixes = failing
    w.watch._start_review = None
    assert w.watch.poll_once() == 0 and not w.sent
    assert w.watch.open_in_chat("here")[0][1] == "fix round 1"
    tid, message = fixes[0]
    assert tid == "t1" and PULL in message and "a"*40 in message and "untrusted check name" not in message
    w.threads[tid]["thread"]["latestRunId"] = "r2"
    data.update(headRefOid="b"*40, statusCheckRollup=[{"state": "SUCCESS"}])
    assert w.watch.poll_once() == 1 and "CI passed" in w.sent[0][1]
    assert len(fixes) == 1 and not w.reviews


@pytest.mark.parametrize("pr", [True], indirect=True)
def test_no_second_ci_fix_for_same_head_after_restart(failing, tmp_path):
    w, _, fixes = failing
    assert w.watch.poll_once() == 0 and len(fixes) == 1
    w.conn.close()
    fresh = World(tmp_path / "jobs.db", ci_fixes=True)
    fresh.watch._send = w.watch._send
    fresh.finish()
    assert fresh.watch.poll_once() == 0  # still seeing original run
    fresh.threads["t1"]["thread"]["latestRunId"] = "r2"
    assert fresh.watch.poll_once() == 1 and len(fixes) == 1
    assert "CI failed" in fresh.sent[0][1]


@pytest.mark.parametrize("pr", [True], indirect=True)
def test_ci_and_fast_review_fixes_share_one_budget(failing):
    w, data, fixes = failing
    assert w.watch.poll_once() == 0
    worker = w.threads["t1"]["thread"]
    worker["latestRunId"] = "r2"
    data.update(headRefOid="b"*40, statusCheckRollup=[{"state": "SUCCESS"}])
    assert w.watch.poll_once() == 0 and w.reviews
    w.finish("review", text="VERDICT: fix: cover redirects")

    def immediate(tid, prompt):
        fixes.append((tid, prompt))
        worker["latestRunId"] = "r3"
        return True

    w.watch._send = immediate
    assert w.watch.poll_once() == 0
    assert len(fixes) == 2 and "redirects" in fixes[-1][1]
    data.update(headRefOid="c"*40, statusCheckRollup=[{"state": "FAILURE"}])
    assert w.watch.poll_once() == 1 and len(fixes) == 2
    assert "CI failed" in w.sent[0][1]


@pytest.mark.parametrize("pr", [True], indirect=True)
def test_uncertain_fix_becomes_one_blocker(failing):
    w, _, _ = failing
    w.watch._send = lambda *args: False
    assert w.watch.poll_once() == 1 and w.watch.poll_once() == 0
    assert "fix unconfirmed" in w.sent[0][1] and PULL in w.sent[0][1]
