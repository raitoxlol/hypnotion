"""Native engineering works without T3. See hermes_smoke.py for the actual Hermes API."""
import contextlib
import json
from types import SimpleNamespace

import pytest

from conftest import hypnotion
from test_engineering import PULL, REPO, REQUEST, World, eng

native = hypnotion.hermes_jobs
PROJECT = {"runner": "hermes", "project": "/code/web", "base": "main", "allow_pr": True}


@pytest.fixture
def worker(tmp_path, monkeypatch):
    w = World(tmp_path / "jobs.db", review=True)
    w.queue.projects = eng.projects_from({REPO: PROJECT}, "coder")

    def unexpected(*args, **kwargs):
        pytest.fail("The Hermes runner must not start or inspect T3 threads")

    w.watch._show = w.watch._send = w.watch._start_review = unexpected
    monkeypatch.setattr(eng, "launch", unexpected)

    def start(spec, title, instructions):
        assert spec["assignee"] == "coder" and spec["board"] == "default"
        assert "T3" not in instructions
        w.started.append(spec)
        return "kanban:card"

    w.card = native.Card("ready")
    monkeypatch.setattr(native, "start", start)
    monkeypatch.setattr(native, "read", lambda tid, spec: w.card)
    return w


@pytest.mark.parametrize("overrides", [
    {"runner": "other"}, {"runner": False}, {"ci_fixes": True}, {"project": "project-id"},
    {"board": "../other"}, {"board": None},
])
def test_bad_settings_do_not_fall_back_to_t3(overrides):
    with pytest.raises(ValueError):
        eng.projects_from({REPO: {**PROJECT, **overrides}})


def test_job_cannot_switch_runners_after_admission(worker):
    w = worker
    w.enqueue()
    w.queue.projects[REPO].pop("runner")
    assert w.watch.poll_once() == 1 and not w.started
    assert "settings" in w.sent[0][1]


def test_native_pr_polls_checks_without_starting_a_t3_reviewer(worker, monkeypatch):
    w = worker
    w.enqueue(pr=True)
    w.watch.poll_once()
    w.watch.poll_once()
    assert w.watch.open_in_chat("here")[0][1] == "queued in Hermes"
    assert not w.watch.running("here")  # STOP must never send a Kanban ID to T3
    w.card = native.Card("done", "Opened a PR.")
    result = [PULL, "a" * 40, "CI pending"]
    monkeypatch.setattr(eng, "pull_request", lambda _: result)
    assert not w.watch.poll_once()
    assert w.watch.open_in_chat("here")[0][1] == "waiting on CI"
    result[2] = "CI passed"
    assert w.watch.poll_once() == 1
    assert PULL in w.sent[0][1] and "CI passed · no automatic review" in w.sent[0][1]
    assert not w.reviews and not w.watch.open_in_chat("here")


@pytest.mark.parametrize("state,expected", [
    ("blocked", "blocked"), ("archived", "archived"), ("triage", "needs triage"), ("review", "needs Kanban review"),
])
def test_manual_states_release_the_slot_without_approval(worker, state, expected):
    w = worker
    w.enqueue()
    w.watch.poll_once()
    w.card = native.Card(state, "Check this.")
    assert w.watch.poll_once() == 1
    assert expected in w.sent[0][1] and "Check this." in w.sent[0][1]
    assert not w.watch.poll_once() and not w.watch.open_in_chat("here")


def test_unconfirmed_handoffs_and_missing_cards_are_never_relaunched(worker, monkeypatch):
    w = worker
    w.enqueue()
    w.watch.poll_once()
    w.card = None
    assert not w.watch.poll_once()
    w.now += hypnotion.t3watch.GIVE_UP_S + 1
    assert w.watch.poll_once() == 1
    assert "Hermes board" in w.sent[-1][1]
    monkeypatch.setattr(native, "start", lambda *_: None)
    w.enqueue()
    assert w.watch.poll_once() == 1
    assert "Kanban board" in w.sent[-1][1]
    assert not w.watch.poll_once()


def test_question_retry_and_explicit_resumption_are_scoped(worker, monkeypatch):
    w = worker
    w.enqueue()
    w.watch.poll_once()
    w.card = native.Card("waiting", "Include missing rows?")
    w.watch._deliver = lambda *_: False
    assert not w.watch.poll_once()
    assert w.watch.open_in_chat("here")[0][1] == "waiting for you"
    w.watch._deliver = w.deliver
    w.watch.poll_once()
    w.watch.poll_once()
    assert len(w.sent) == 1
    received = []
    monkeypatch.setattr(native, "steer", lambda *args: received.append(args) or {"status": "resumed"})

    def answer(key="here", actor="owner", resume=True):
        return w.queue.steer({"job": "kanban:card", "message": "Yes", "resume": resume}, key, actor, "photon")

    assert "error" in answer(key="there")
    assert "error" in answer(actor="member")
    assert "error" in answer(resume="true")
    w.paused = True
    assert "error" in answer()
    w.paused = False
    w.queue.projects[REPO]["board"] = "other"
    assert "error" in answer()
    w.queue.projects[REPO]["board"] = "default"
    assert not received
    assert answer()["status"] == "resumed"
    assert received[0][2:] == ("Yes", True)
    w.card = native.Card("waiting", "Include archived rows too?")
    w.watch.poll_once()
    assert len(w.sent) == 2 and "archived" in w.sent[1][1]


def test_board_identity_and_kind_checked_before_unblocking(monkeypatch):
    changes = []
    task = SimpleNamespace(id="t_abc", status="blocked", block_kind="capability", created_by="hypnotion",
                           workspace_kind="worktree", branch_name="hypnotion/abc", idempotency_key="hypnotion:hypnotion/abc")
    api = SimpleNamespace(get_task=lambda *_: task, add_comment=lambda *a: changes.append("comment"),
                          unblock_task=lambda *a: changes.append("resumed") or True)
    monkeypatch.setattr(native, "board", lambda _: contextlib.nullcontext((api, None)))
    args = ("kanban:t_abc", {"board": "default", "branch": "hypnotion/abc"}, "Yes")
    assert "error" in native.steer(*args, True)
    task.block_kind = "needs_input"
    task.created_by = "other"
    assert "error" in native.steer(*args, True) and not changes
    task.created_by = "hypnotion"
    assert native.steer(*args, False)["status"] == "comment added"
    assert changes == ["comment"]
    assert native.steer(*args, True)["status"] == "resumed"
    assert changes == ["comment", "comment", "resumed"]


@pytest.mark.parametrize("creator", ["resident", "hypnotion"])
def test_pre_upgrade_queue_preserves_kanban_identity(tmp_path, monkeypatch, creator):
    (tmp_path / ".git").mkdir()
    spec = dict(PROJECT, project=str(tmp_path), board="default", assignee="worker", branch=creator+"/abc")
    task = SimpleNamespace()
    def create(conn, **kwargs):
        vars(task).update(kwargs)
        return "abc"

    api = SimpleNamespace(get_task=lambda *_: task, create_task=create)
    monkeypatch.setattr(native, "board", lambda _: contextlib.nullcontext((api, None)))
    monkeypatch.setattr(native, "_git", lambda _, op, *args: str(tmp_path) if "--show-toplevel" in args else "a"*40)
    assert native.start(spec, "Fix", "Test it") == "kanban:abc"
    assert task.created_by == creator
    assert task.idempotency_key == creator + ":" + spec["branch"]
    assert native._task(api, None, "kanban:abc", spec) is task
    task.created_by = "hypnotion" if creator == "resident" else "resident"
    task.idempotency_key = task.created_by + ":" + spec["branch"]
    assert native._task(api, None, "kanban:abc", spec) is None
