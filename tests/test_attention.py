"""Replay direct T3 activity without a running T3 account, Hermes, or a message transport."""
from dataclasses import replace
from datetime import datetime, timezone
import json
import sqlite3

import pytest

from conftest import resident

a = resident.attention
Signal = a.Signal
OWNER, OTHER = "+12025550101", "+12025550102"
TID = "11111111-1111-1111-1111-111111111111"
NOW = 1796994000


class Replay:
    def __init__(self, tmp_path):
        self.now, self.events, self.texts = NOW, [], []
        self.stopped = self.night = False
        self.accept = True
        self.path = tmp_path / "attention.db"
        self.load()

    def load(self, owner=OWNER):
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.feed = a.Attention(self.db, self.path.parent / "state.sqlite", owner, self.send,
                                clock=lambda: self.now, quiet=lambda now: self.night,
                                read=lambda path, now, exclude: [e for e in self.events if e.thread not in exclude])

    def send(self, text):
        assert not self.db.in_transaction
        self.texts.append(text)
        return self.accept

    def poll(self, advance=15, exclude=()):
        self.now += advance
        return self.feed.poll(set(exclude), lambda: self.stopped)

    def set(self, kind, version="a", title="Login", **kwargs):
        signal = Signal(TID, version, TID, kind, title, self.now, **kwargs)
        self.events = [signal]
        return signal


@pytest.fixture
def feed(tmp_path):
    replay = Replay(tmp_path)
    yield replay
    replay.db.close()


def test_silent_first_snapshot_and_restart_do_not_replay_old_work(feed):
    feed.set("failed")
    assert feed.poll() == 0 and feed.poll(200) == 0
    assert "Login" in feed.feed.reply("t3")
    feed.db.close()
    feed.load()
    assert feed.poll() == 0 and not feed.texts
    feed.set("question", "b")
    assert feed.poll() == 1
    feed.db.close()
    feed.load()
    assert not feed.poll(60) and not feed.poll(300)
    assert len(feed.texts) == 1 and TID not in feed.texts[0]
    assert TID in feed.feed.context("What happened?")
    assert feed.feed.context("What's for dinner?") == ""
    assert feed.feed.context("T3 please") and "Login" not in feed.feed.context("T3 please")


def test_questions_and_approvals_do_not_repeat_if_a_title_changes(feed):
    feed.poll()
    question = feed.set("question")
    assert feed.poll() == 1 and "question" in feed.texts[-1]
    feed.events = [replace(question, label="Renamed")]
    assert feed.poll(120) == 0 and "Renamed" in feed.feed.reply("attention")
    feed.set("command", "another-request")
    assert feed.poll() == 1 and "command" in feed.texts[-1]
    feed.set("running", "next")
    assert feed.poll() == 0 and feed.feed.context("fix it") == ""
    assert "Nothing" in feed.feed.reply("attention")


def test_resolved_or_read_events_never_survive_quiet_hours(feed):
    feed.poll()
    feed.night = True
    feed.set("question")
    assert feed.poll() == 0
    feed.set("done")
    assert feed.poll() == 0
    feed.events = [replace(feed.events[0], notify=False)]
    feed.night = False
    assert feed.poll(200) == 0 and not feed.texts
    feed.night = True
    feed.set("approval", "need")
    feed.poll()
    feed.db.close()
    feed.load()
    feed.night = False
    assert feed.poll(3600) == 1 and "approval" in feed.texts[-1]
    assert feed.poll(900) == 0


def test_muting_does_not_stop_status_or_queue_a_backlog(feed):
    feed.poll()
    assert "quiet" in feed.feed.reply("mute t3")
    feed.set("failed")
    feed.poll()
    assert "Login" in feed.feed.reply("attention")
    feed.db.close()
    feed.load()
    assert "muted" in feed.feed.reply("t3")
    feed.feed.reply("unmute t3")
    assert feed.poll(600) == 0
    feed.stopped = True
    feed.set("question")
    feed.poll()
    feed.stopped = False
    assert feed.poll(160) == 0 and not feed.texts
    feed.set("approval", "new")
    assert feed.poll() == 1


def test_retry_backoff_recovers_after_restart_but_not_after_resolution(feed):
    feed.poll()
    feed.accept = False
    feed.set("question")
    assert feed.poll() == 0 and len(feed.texts) == 1
    feed.poll()
    assert len(feed.texts) == 1
    feed.db.close()
    feed.load()
    feed.accept = True
    assert feed.poll(60) == 1 and len(feed.texts) == 2
    assert not feed.poll(180)
    feed.accept = False
    feed.set("edit", "new")
    feed.poll()
    feed.events = []
    assert not feed.poll(180) and len(feed.texts) == 3


def test_long_completion_and_pr_changes_coalesce_and_retry_noise_clears(feed):
    feed.poll()
    done = feed.set("done")
    pr = Signal("PR", "opened", TID, "opened", "web #22", feed.now, "https://github.com/owner/web/pull/22")
    feed.events.append(pr)
    assert feed.poll() == 0
    feed.events = [done, replace(pr, kind="green", version="green")]
    assert feed.poll() == 0
    assert feed.poll(90) == 1
    assert "passed" in feed.texts[-1] and "finished" not in feed.texts[-1]
    feed.events = [replace(pr, kind="red", version="red")]
    feed.poll(100)
    feed.events = [pr]
    assert feed.poll(120) == 0 and feed.poll(180) == 0
    assert len(feed.texts) == 1


def test_burst_is_one_message_and_resident_work_is_excluded(feed):
    feed.poll()
    item = feed.set("approval")
    feed.events += [replace(item, topic=str(i), thread=str(i), label="Other project") for i in range(6)]
    assert feed.poll(exclude={TID}) == 1
    assert len(feed.texts) == 1 and "Login" not in feed.texts[0] and "3 more" in feed.texts[0]
    assert feed.poll(200, {TID}) == 0
    feed.db.close()
    feed.load(OTHER)
    assert feed.feed.context("T3") == "" and feed.feed.reply("status") == ""
    assert feed.poll() == 0


def test_stale_feed_is_honest_and_broken_database_does_not_create_one(tmp_path, feed):
    feed.set("running")
    feed.poll()
    feed.now += 130
    assert "fresh" in feed.feed.reply("t3") and feed.feed.reply("status") == ""
    path = tmp_path / "missing"
    with pytest.raises(sqlite3.OperationalError):
        a.snapshot(path, NOW, set())
    assert not path.exists()


def test_owner_contact_must_be_an_exact_authorized_direct_message(feed):
    assert a.owner_route(OWNER, OWNER, OWNER) == "photon:any;-;" + OWNER
    assert not a.owner_route(OWNER, OWNER, "*")
    assert not a.owner_route(OWNER, OTHER, OWNER)
    assert not a.owner_route(OWNER, "any;+;" + OWNER, OWNER)
    assert not a.owner_route("someone", "someone", "someone")
    assert feed.feed.direct("photon", OWNER, "any;-;" + OWNER, "dm")
    for args in [("photon", OWNER, OWNER, "group"), ("photon", OTHER, OWNER, "dm"),
                 ("telegram", OWNER, OWNER, "dm"), ("photon", OWNER, OTHER, "dm")]:
        assert not feed.feed.direct(*args)


def test_natural_shortcuts_and_tokyo_quiet_hours():
    assert a.command("What needs me?") == "attention"
    assert a.command("What's happening in T3?") == "t3"
    assert a.command("Mute T3.") == "mute t3"
    assert a.command("Unmute t3") == "unmute t3"
    assert not a.command("What needs me in the demo?")
    quiet = a.quiet_hours("22:00-06:00", "Asia/Tokyo")
    def at(hour):
        return datetime(2026, 12, 12, hour, tzinfo=timezone.utc).timestamp()
    assert not quiet(at(12)) and quiet(at(13)) and quiet(at(20)) and not quiet(at(21))
    assert a.quiet_hours("08:00-09:00", "UTC")(at(8))
    with pytest.raises(ValueError):
        a.quiet_hours("01:00-01:00", "UTC")


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace("+00:00", "Z")


@pytest.fixture
def projection(tmp_path):
    path = tmp_path / "source.sqlite"
    db = sqlite3.connect(path)
    # No message, credential, event log, or model data is available in this fixture.
    db.executescript("""
        CREATE TABLE projection_projects(project_id,title,deleted_at,archived_at);
        CREATE TABLE orchestration_v2_projection_threads(
            thread_id,project_id,title,deleted_at,archived_at,payload_json,updated_at);
        CREATE TABLE orchestration_v2_projection_runs(
            run_id,thread_id,ordinal,status,requested_at,completed_at,payload_json);
        CREATE TABLE orchestration_v2_projection_runtime_requests(
            thread_id,runtime_request_id,node_id,status,kind,created_at,resolved_at);
        CREATE TABLE orchestration_v2_projection_nodes(node_id,thread_id,run_id);
        INSERT INTO projection_projects VALUES ('web','Store',NULL,NULL);
    """)
    db.execute("INSERT INTO orchestration_v2_projection_threads VALUES (?,'web','New checkout',NULL,NULL,?,?)",
               (TID, json.dumps({"createdBy": "user"}), stamp(NOW)))
    db.execute("INSERT INTO orchestration_v2_projection_runs VALUES ('r',?,1,'running',?,NULL,'{}')",
               (TID, stamp(NOW - 130)))
    db.commit()
    yield db, path
    db.close()


def update(db, **values):
    db.execute("UPDATE orchestration_v2_projection_threads SET payload_json=?",
               (json.dumps(dict(createdBy="user") | values),))
    db.commit()


def test_only_unanswered_current_requests_need_the_owner(projection):
    db, path = projection
    db.execute("UPDATE orchestration_v2_projection_runs SET status='waiting'")
    db.commit()
    before = path.read_bytes()
    assert a.snapshot(path, NOW, set())[0].kind == "running"
    assert path.read_bytes() == before
    db.execute("INSERT INTO orchestration_v2_projection_nodes VALUES ('node',?,'previous')", (TID,))
    db.execute("INSERT INTO orchestration_v2_projection_runtime_requests VALUES (?, 'req','node','pending',"
               "'user_input',?,NULL)", (TID, stamp(NOW)))
    db.commit()
    assert a.snapshot(path, NOW, set())[0].kind == "running"
    db.execute("UPDATE orchestration_v2_projection_nodes SET run_id='r'")
    db.commit()
    assert a.snapshot(path, NOW, set())[0].kind == "question"
    db.execute("UPDATE orchestration_v2_projection_runtime_requests SET kind='file-change'")
    db.commit()
    assert a.snapshot(path, NOW, set())[0].kind == "edit"
    db.execute("UPDATE orchestration_v2_projection_runtime_requests SET resolved_at=?", (stamp(NOW),))
    db.commit()
    assert a.snapshot(path, NOW, set())[0].kind == "running"


@pytest.mark.parametrize("flags", [
    {"createdBy": "agent"}, {"createdBy": "system"}, {"settledOverride": "settled"},
    {"settledAt": stamp(NOW)}, {"lineage": {"parentThreadId": "parent"}}, {"snoozedUntil": stamp(NOW + 1)},
])
def test_skip_non_user_and_organized_work(projection, flags):
    db, path = projection
    assert not a.snapshot(path, NOW, {TID})
    update(db, **flags)
    assert not a.snapshot(path, NOW, set())


def test_archived_projects_and_deleted_threads_never_appear(projection):
    db, path = projection
    for table in ["projection_projects", "orchestration_v2_projection_threads"]:
        for name in ["archived_at", "deleted_at"]:
            db.execute(f"UPDATE {table} SET {name}='now'")
            db.commit()
            assert a.snapshot(path, NOW, set()) == []
            db.execute(f"UPDATE {table} SET {name}=NULL")


def test_fast_or_already_read_runs_do_not_notify(projection):
    db, path = projection
    db.execute("UPDATE orchestration_v2_projection_runs SET status='completed', completed_at=?", (stamp(NOW),))
    db.commit()
    [done] = a.snapshot(path, NOW, set())
    assert done.kind == "done" and done.notify
    update(db, lastVisitedAt=stamp(NOW + 1))
    assert not a.snapshot(path, NOW, set())[0].notify
    update(db)
    db.execute("UPDATE orchestration_v2_projection_runs SET requested_at=?", (stamp(NOW - 10),))
    db.commit()
    assert not a.snapshot(path, NOW, set())[0].notify
    db.execute("UPDATE orchestration_v2_projection_runs SET status='failed'")
    db.commit()
    assert a.snapshot(path, NOW, set())[0].notify
    assert not a.snapshot(path, NOW + a.DAY + 1, set())


def test_pr_states_are_facts_and_links_do_not_come_from_content(projection):
    db, path = projection
    pr = {"repository": "shop/web", "number": 5, "url": "https://wrong.invalid", "host": "github.com",
          "linkedAt": stamp(NOW), "snapshot": {"state": "open", "checksState": "pending"}}
    for attrs, expected in [
        ({}, "opened"), ({"checksState": "passing"}, "green"), ({"mergeability": "conflicting"}, "conflict"),
        ({"checksState": "failing"}, "red"), ({"reviewDecision": "CHANGES_REQUESTED"}, "changes"),
        ({"state": "merged"}, "merged"),
    ]:
        pr["snapshot"].update(attrs)
        update(db, pullRequests=[pr, pr])
        _, signal = a.snapshot(path, NOW, set())
        assert signal.kind == expected and signal.link == "https://github.com/shop/web/pull/5"
        assert "wrong.invalid" not in signal.line
    pr["snapshot"] = {"state": "open", "isDraft": True}
    update(db, pullRequests=[pr])
    assert len(a.snapshot(path, NOW, set())) == 1
    pr["snapshot"] = {"state": "open"}
    update(db, pullRequests=[dict(pr, repository="shop/../secrets"), dict(pr, host="other")])
    assert len(a.snapshot(path, NOW, set())) == 1


def test_titles_cannot_attach_files_or_inject_new_lines(projection):
    db, path = projection
    db.execute("UPDATE orchestration_v2_projection_threads SET title='MEDIA:/unsafe [[as_document]]'")
    db.execute("UPDATE projection_projects SET title='A title' || char(10) || 'with spaces'")
    db.commit()
    [s] = a.snapshot(path, NOW, set())
    assert "MEDIA" not in s.label and "unsafe" not in s.label and "\n" not in s.label
