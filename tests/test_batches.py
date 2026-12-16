"""Exercise the public batch entry point, Git inspections and durable chat delivery."""
import json
import sqlite3
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import hypnotion
from test_engineering import PULL, REPO, REQUEST, World, eng

DAY = 24 * 60 * 60
EXPORT = dict(REQUEST, goal="Fix CSV export", acceptance="Preserve commas.")
FIND = dict(REQUEST, goal="Add search", acceptance="Empty query is allowed.")


def batch(w, *changes, key="here", actor="owner"):
    return w.queue.enqueue_batch({"changes": list(changes)}, key, actor, "photon")


def data(w):
    assert len(w.sent) == 1 and w.sent[0][0] == "here"
    prefix, payload = w.sent[0][1].split("\n", 1)
    assert "ONE short recap" in prefix and "explicit owner approval" in prefix
    assert "ship it?" not in prefix
    return json.loads(payload)


@pytest.mark.parametrize("bad", [
    None, "abc", [], [REQUEST], [REQUEST] * 9, [REQUEST, None], [REQUEST, "another"],
    [REQUEST, dict(EXPORT, goal=1)], [REQUEST, dict(EXPORT, acceptance="   ")],
    [REQUEST, dict(EXPORT, project="unconfigured")], [REQUEST, dict(EXPORT, playbook="auto")],
    [REQUEST, dict(EXPORT, repo="other/app")], [REQUEST, dict(EXPORT, pr="yes")],
    [REQUEST, dict(REQUEST, goal=" Fix   Safari login ", repo="TEAM/Web")],
])
def test_admission_is_atomic_even_when_last_item_is_bad(tmp_path, bad):
    w = World(tmp_path / "jobs.db")
    assert "error" in w.queue.enqueue_batch({"changes": bad}, "here", "owner", "photon")
    assert not w.watch.queued("here")
    assert w.conn.execute("SELECT count(*) FROM t3_batches").fetchone()[0] == 0


def test_access_pr_policy_existing_work_and_chat_boundaries(tmp_path):
    w = World(tmp_path / "jobs.db")
    assert "error" in batch(w, EXPORT, REQUEST, actor="guest")
    assert "error" in batch(w, EXPORT, REQUEST, key="")
    w.paused = True
    assert "error" in batch(w, EXPORT, REQUEST)
    w.paused = False
    w.queue.projects[REPO]["allow_pr"] = False
    assert "error" in batch(w, REQUEST, dict(EXPORT, pr=True))
    assert not w.watch.queued("here")
    w.enqueue()
    assert batch(w, EXPORT, REQUEST)["status"] == "already active"
    assert len(w.watch.queued("here")) == 1
    assert batch(w, EXPORT, REQUEST, key="elsewhere")["status"] == "queued"
    assert not w.watch.reports.batch("here")
    assert "0 of 2" in w.watch.reports.batch("elsewhere")


def test_decision_now_one_ordered_recap_after_restart_and_delivery_retry(tmp_path, monkeypatch):
    db = tmp_path / "jobs.db"
    w = World(db)
    monkeypatch.setattr(eng, "launch", w.launch)
    result = batch(w, REQUEST, EXPORT, FIND)
    assert result["parallel_limit"] == 2 and len(result["changes"]) == 3
    assert all(c["delivery"] == "local commit" for c in result["changes"])
    assert not w.watch.poll_once()
    assert len(w.started) == 2
    w.threads["t1"]["thread"]["pendingRequestCount"] = 1
    w.threads["t1"]["messages"] = [{"role": "assistant", "text": "Use mobile or desktop?"}]
    w.finish("t2", text="The exporter has no commit.")
    assert not w.watch.poll_once()
    assert len(w.sent) == 1 and "mobile or desktop" in w.sent[0][1]
    assert len(w.started) == 3
    assert batch(w, EXPORT, FIND, REQUEST)["status"] == "already active"
    assert not w.watch.queued("here")
    partial = w.watch.reports.batch("here")
    assert "1 of 3" in partial and "waiting for you" in partial and "commit unverified" in partial
    assert not w.watch.reports.batch("other") and not w.watch.reports.pending("here")
    w.conn.close()

    fresh = World(db)
    fresh.now += DAY + 10
    fresh.finish("t1", text="Session error.")
    fresh.threads["t1"]["thread"]["status"] = "failed"
    fresh.finish("t3", text="Done.")
    fresh.watch.reports.deliver = lambda *_: False
    assert not fresh.watch.poll_once()
    assert "3 of 3" in fresh.watch.reports.batch("here")
    assert fresh.watch.reports.pending("here") == [("Batch recap", "delivery pending")]
    assert fresh.conn.execute("SELECT COUNT(*) FROM t3_reports WHERE files IS NOT NULL OR detail IS NOT NULL").fetchone()[0] == 0
    fresh.conn.close()

    again = World(db)
    again.now += 2 * DAY + 20
    assert again.watch.poll_once() == 1
    items = data(again)["changes"]
    assert [i["outcome"] for i in items] == ["failed", "commit unverified", "commit unverified"]
    assert "exporter" in items[1]["detail"] and "Session error" in items[0]["detail"]
    assert [i["change"] for i in items] == [1, 2, 3]
    assert not again.watch.poll_once()
    assert not again.watch.reports.pending("here")
    assert again.conn.execute("SELECT count(*) FROM t3_batches").fetchone()[0] == 0
    assert again.conn.execute("SELECT count(*) FROM t3_reports").fetchone()[0] == 0


def test_eight_jobs_are_independent_and_lost_launch_does_not_hang_recap(tmp_path, monkeypatch):
    w = World(tmp_path / "jobs.db", slots=8)
    changes = [dict(REQUEST, goal=f"Fix bug {i}") for i in range(8)]
    assert batch(w, *changes)["status"] == "queued"

    def launch(binary, spec, title):
        return None if spec["goal"].endswith("7") else w.launch(binary, spec, title)

    monkeypatch.setattr(eng, "launch", launch)
    assert not w.watch.poll_once()
    assert len({spec["branch"] for spec in w.started}) == 7
    assert "1 of 8" in w.watch.reports.batch("here")
    for i in range(1, 8):
        w.finish(f"t{i}")
    assert w.watch.poll_once() == 1
    items = data(w)["changes"]
    assert len(items) == 8 and items[7]["outcome"] == "blocked"
    assert "unconfirmed" in items[7]["detail"]
    assert not w.watch.poll_once() and len(w.started) == 7


def test_overlapping_submissions_and_last_two_finishes_are_serialized(tmp_path):
    db = tmp_path / "jobs.db"
    barrier = threading.Barrier(2)

    def submit(change):
        w = World(db)
        barrier.wait(timeout=10)
        result = batch(w, change, REQUEST)
        w.conn.close()
        return result["status"]

    def finish(tid):
        w = World(db)
        barrier.wait(timeout=10)
        w.watch.reports.finish(tid, "here", tid, "failed", "independent note", from_state="queued")
        w.conn.close()
        return w.sent

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, [FIND, EXPORT])) == ["already active", "queued"]
        with sqlite3.connect(db) as conn:
            ids = [row[0] for row in conn.execute("SELECT thread_id FROM t3_jobs")]
        assert len(ids) == 2
        deliveries = [item for sent in pool.map(finish, ids) for item in sent]
        assert len(deliveries) == 1 and "independent note" not in deliveries[0][1]
        assert "2 of 2" in World(db).watch.reports.batch("here")


def test_real_git_file_overlap_between_local_and_reviewed_pr(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(path, *args):
        return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()

    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Hypnotion")
    git(repo, "config", "user.email", "demo@example.org")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "commit", "-qm", "start", "--allow-empty")
    main = git(repo, "rev-parse", "HEAD")
    w = World(tmp_path / "jobs.db", project=str(repo), review=True)
    monkeypatch.setattr(eng, "launch", w.launch)
    batch(w, dict(REQUEST, pr=True), EXPORT)
    w.watch.poll_once()
    heads = []
    for i, spec in enumerate(w.started, 1):
        path = tmp_path / str(i)
        git(repo, "worktree", "add", "-qb", spec["branch"], str(path), "main")
        (path / "app.ts").write_text(f"export const value = {i};\n")
        (path / f"file {i}.ts").write_text("export {};\n")
        git(path, "add", ".")
        git(path, "commit", "-qm", "change")
        heads.append(git(path, "rev-parse", "HEAD"))
        w.finish(f"t{i}", str(path))
    monkeypatch.setattr(eng, "pull_request", lambda _: (PULL, heads[0], "CI passed"))
    assert not w.watch.poll_once()
    assert len(w.reviews) == 1 and "in review" in w.watch.reports.batch("here")
    w.finish("review", text="VERDICT: ship")
    assert w.watch.poll_once() == 1
    payload = data(w)
    assert "app.ts" in payload["file_comparison"] and "file 2" not in payload["file_comparison"]
    assert "app.ts" in w.watch.reports.batch("here")
    assert payload["changes"][0]["outcome"] == "review passed"
    assert payload["changes"][0]["pr"] == PULL
    assert payload["changes"][1]["outcome"] == "local commit " + heads[1][:8]
    assert git(repo, "rev-parse", "HEAD") == main and not git(repo, "status", "--porcelain")
    assert not w.conn.execute("SELECT 1 FROM t3_jobs WHERE batch_id OR batch_files OR build").fetchall()


def test_changed_review_head_and_missing_files_never_look_like_a_pass(tmp_path, monkeypatch):
    w = World(tmp_path / "jobs.db", review=True)
    monkeypatch.setattr(eng, "launch", w.launch)
    batch(w, dict(REQUEST, pr=True), EXPORT)
    w.watch.poll_once()
    w.finish("t1")
    w.finish("t2")
    head = [PULL, "a" * 40, "CI passed"]
    monkeypatch.setattr(eng, "pull_request", lambda _: head)
    monkeypatch.setattr(hypnotion.batches, "changed_files", lambda *_: '["old.ts"]')
    monkeypatch.setattr(eng, "local_commit", lambda *_: "b" * 40)
    assert not w.watch.poll_once()
    head[1] = "c" * 40
    w.finish("review", text="VERDICT: ship")
    assert w.watch.poll_once() == 1
    payload = data(w)
    assert payload["changes"][0]["outcome"] == "PR changed during review"
    assert "unavailable for 1" in payload["file_comparison"] and "old.ts" not in w.sent[0][1]


def test_paths_are_scoped_to_repo_and_never_interpreted_as_instructions():
    rows = [(1, "team/api", '["app.ts"]'), (2, "team/ui", '["app.ts"]')]
    assert not hypnotion.batches.file_note(rows)
    assert not hypnotion.batches.changed_files({"base": "main"}, {"worktreePath": "/invalid"}, "x")
    assert not hypnotion.batches.changed_files({"base": "main"}, {"worktreePath": "/invalid"}, "a"*40)
    warnings = hypnotion.batches.file_note([(i, "team/api", json.dumps(["x\nfoo", "y", "z", "a"])) for i in (1, 2, 3)])
    assert "x foo" in warnings and "1 more" in warnings and "1, 2, 3" in warnings
