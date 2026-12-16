import json
import shutil
import sqlite3

import pytest

from conftest import ROOT, hypnotion
from test_engineering import World, REPO, REQUEST, PULL

bp = hypnotion.blueprint
eng = hypnotion.engineering
SHA = "a" * 40


@pytest.fixture
def tree(tmp_path):
    root = shutil.copytree(ROOT / "factory", tmp_path / "factory")
    manifest = root / "factory.yaml"
    manifest.write_text(manifest.read_text().replace("owner: raitoxlol", "owner: team")
                        .replace("    name: hypnotion", "    name: web"))
    return root


@pytest.fixture
def world(tmp_path, monkeypatch, tree):
    w = World(tmp_path / "jobs.db", review=True, ci_fixes=True)
    w.queue.projects[REPO]["factory"] = str(tree)
    monkeypatch.setattr(eng, "launch", w.launch)
    return w


def receipt(**fields):
    record = dict(sha=SHA, before="302 loop", check="pytest tests/test_login.py", after="one redirect", passed=True)
    record.update(fields)
    return "Fixed the redirect.\nHYPNOTION_EVIDENCE " + json.dumps(record)


def test_bundled_factory_is_used_in_order_and_only_for_declared_repo():
    directory = ROOT / "factory"
    flow = bp.load(directory, "raitoxlol/hypnotion")
    assert flow.index("1. scope") < flow.index("2. implement") < flow.index("3. verify") < flow.index("4. handoff")
    with pytest.raises(ValueError):
        bp.load(directory, "another/project")


@pytest.mark.parametrize("old,new", [
    ('"0.1"', '0.1'), ('name: hypnotion', 'name: hypnotion\nname: duplicate'),
    ('to: implement', 'to: scope'), ('to: implement', 'to: missing'), ('to: implement', 'to: end'),
    ('to: implement', 'to: [implement]'), ('to: implement', 'to: implement\n      gates: {}'),
    ('worker: foreman', 'worker: child'), ('workerDefaults:', 'networkPolicy: {}\nworkerDefaults:'),
])
def test_unsupported_blueprint_rejected_before_launch(world, tree, old, new):
    path = tree / "factory.yaml"
    path.write_text(path.read_text().replace(old, new))
    assert "error" in world.enqueue()
    assert not world.watch.queued("here")


def test_symlinked_worker_is_rejected(world, tree):
    path = tree / "workers/foreman/worker.md"
    outside = tree.parent / "outside.md"
    path.rename(outside)
    path.symlink_to(outside)
    assert "error" in world.enqueue()


def test_changed_workflow_blocks_queued_job(world, tree):
    assert world.enqueue()["status"] == "queued"
    worker = tree / "workers/foreman/worker.md"
    worker.write_text(worker.read_text() + "\nNew instructions")
    assert world.watch.poll_once() == 1 and not world.started
    assert "Factory changed" in world.sent[0][1]


def test_verification_routing_and_brief(world):
    assert "error" in world.enqueue(playbook="deploy")
    assert bp.playbook("Measure latency") == "performance"
    assert bp.playbook("Refactor export") == "refactor"
    assert bp.playbook("Add export") == "feature"
    assert world.enqueue()["playbook"] == "bugfix"
    assert world.enqueue(goal="Fix the slow app", playbook="performance")["playbook"] == "performance"
    world.watch.poll_once()
    briefs = [eng.brief(s) for s in world.started]
    assert "Reproduce" in briefs[0] and "Include units" in briefs[1]
    assert all("1. scope" in b and "HYPNOTION_EVIDENCE" in b and "Do not push" in b for b in briefs)


@pytest.fixture
def pull(world, monkeypatch):
    world.enqueue(pr=True)
    world.watch.poll_once()
    result = [PULL, SHA, "CI passed"]
    monkeypatch.setattr(eng, "pull_request", lambda spec: result)
    world.watch._start_review = lambda *args, verification: world.review(*args, verification)
    return world, result


@pytest.mark.parametrize("reply,reason", [
    ("All done", "missing evidence"),
    (receipt(sha="b"*40), "evidence commit mismatch"),
    (receipt(passed=False), "worker checks incomplete"),
    (receipt(passed="true"), "worker checks incomplete"),
    (receipt(before=""), "invalid evidence"),
    (receipt(check="not run"), "invalid evidence"),
    (receipt(after="done\nunsafe"), "invalid evidence"),
    (receipt().replace('"passed": true', '"passed": false, "passed": true'), "invalid evidence"),
    ("HYPNOTION_EVIDENCE nope", "invalid evidence"),
])
def test_green_ci_alone_never_starts_factory_review(pull, reply, reason):
    w, _ = pull
    w.finish(text=reply)
    assert w.watch.poll_once() == 1 and not w.reviews
    assert reason in w.sent[0][1]
    assert "ship it?" not in w.sent[0][1]
    assert reason in w.watch.reports.proof("here")


def test_independent_review_and_chat_proof_survive_restart(pull, tmp_path):
    w, _ = pull
    w.finish(text="long report " * 400 + receipt())
    assert w.watch.poll_once() == 0
    context = w.reviews[0][-1]
    assert REQUEST["acceptance"] in context and "302 loop" in context and SHA in context
    w.conn.close()
    fresh = World(tmp_path / "jobs.db", review=True)
    fresh.finish("review", text="VERDICT: ship")
    assert fresh.watch.poll_once() == 1
    assert "ship it?" in fresh.sent[0][1]
    proof = fresh.watch.reports.proof("here")
    assert PULL in proof and "worker reported" in proof and "one redirect" in proof
    assert "HYPNOTION_EVIDENCE" not in proof
    assert "one redirect" not in fresh.watch.reports.proof("there")
    fresh.now += 86401
    assert "one redirect" not in fresh.watch.reports.proof("here")


def test_review_head_change_discards_stale_proof(pull):
    w, result = pull
    w.finish(text=receipt())
    w.watch.poll_once()
    result[1] = "b"*40
    w.finish("review", text="VERDICT: ship")
    assert w.watch.poll_once() == 1
    assert "one redirect" not in w.watch.reports.proof("here")
    assert "one redirect" not in w.sent[0][1]
    assert "PR changed" in w.sent[0][1]


def test_repair_needs_fresh_receipt(pull):
    w, result = pull
    messages = []
    w.watch._send = lambda tid, prompt: messages.append(prompt) or True
    w.finish(text=receipt())
    w.watch.poll_once()
    w.finish("review", text="VERDICT: fix: cover the empty cookie")
    assert w.watch.poll_once() == 0 and "HYPNOTION_EVIDENCE" in messages[0]
    result[1] = "b"*40
    w.finish(text=receipt())
    w.threads["t1"]["thread"]["latestRunId"] = "r2"
    assert w.watch.poll_once() == 1 and len(w.reviews) == 1
    assert "mismatch" in w.sent[0][1]


def test_real_git_clean_commit_and_dirty_tree(world, tmp_path):
    import subprocess

    tmp_path = tmp_path / "worktree"
    tmp_path.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    world.enqueue()
    world.enqueue(goal="Add logout")
    world.watch.poll_once()
    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.org")
    git("config", "commit.gpgsign", "false")
    git("commit", "-qm", "base", "--allow-empty")
    for index, task in enumerate(world.started, 1):
        git("checkout", "-qb", task["branch"], "main")
        git("commit", "-qm", "empty", "--allow-empty")
        assert not eng.local_commit(task, {"worktreePath": str(tmp_path)})
        (tmp_path / "change").write_text(str(index))
        git("add", "change")
        git("commit", "-qm", "change")
        if index == 2:
            (tmp_path / "change").write_text("uncommitted")
        world.finish(f"t{index}", str(tmp_path), receipt(sha=git("rev-parse", "HEAD")))
        assert world.watch.poll_once() == 1
    assert "commit unverified" in world.sent[1][1]
    assert "one redirect" not in world.sent[1][1]
    assert "local commit" in world.sent[0][1] and "one redirect" in world.sent[0][1]


def test_pre_factory_reports_stay_readable():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE t3_reports (id INTEGER PRIMARY KEY, session_key TEXT, finished_at REAL, "
               "title TEXT, outcome TEXT, link TEXT, note TEXT, claimed_at REAL)")
    db.execute("INSERT INTO t3_reports VALUES (1,'here',100,'older','done','',NULL,NULL)")
    db.commit()
    w = hypnotion.T3Watch(db, lambda _: None, lambda *args: True, now=lambda: 100)
    assert w.reports.recent("here")[0].title == "older"
    assert "No factory results" in w.reports.proof("here")


def test_evidence_from_a_worker_started_before_the_upgrade():
    result = receipt().replace("HYPNOTION_EVIDENCE", "RESIDENT_EVIDENCE")
    assert bp.evidence(result, SHA, "bugfix") == bp.evidence(receipt(), SHA, "bugfix")
    assert bp.evidence(result, "b" * 40, "bugfix")[0] == "evidence commit mismatch"
