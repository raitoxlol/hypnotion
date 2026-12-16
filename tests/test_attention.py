"""Replay direct T3 activity without a running T3 account, Hermes, or a message transport."""
from dataclasses import replace
from datetime import datetime, timezone
import json
import sqlite3

import pytest

from conftest import hypnotion

a = hypnotion.attention
Signal = a.Signal
OWNER, OTHER = "+12025550101", "+12025550102"
TID = "11111111-1111-1111-1111-111111111111"
NOW = 1796994000


class Replay:
    def __init__(self, tmp_path):
        self.now, self.events, self.wakes = NOW, [], []
        self.stopped = self.night = False
        self.accept = True
        self.path = tmp_path / "attention.db"
        self.load()

    def load(self, owner=OWNER):
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.feed = a.Attention(self.db, self.path.parent / "state.sqlite", owner, self.wake,
                                clock=lambda: self.now, quiet=lambda now: self.night,
                                read=lambda path, now, exclude: [e for e in self.events if e.thread not in exclude])

    def wake(self, text):
        assert not self.db.in_transaction
        self.wakes.append(text)
        return self.accept

    def poll(self, advance=15, exclude=()):
        self.now += advance
        accepted = self.feed.poll(set(exclude), lambda: self.stopped)
        if accepted:
            turn = f"turn-{len(self.wakes)}"
            note = self.feed.prepare(a.briefing.parse(self.wakes[-1]), turn, self.stopped)
            assert note != a.briefing.SILENT
            self.facts = json.loads(note.splitlines()[-1])
            self.feed.finish(turn, "A fixture agent reply.")
        return accepted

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
    assert feed.poll() == 0 and not feed.wakes
    feed.set("question", "b")
    assert feed.poll() == 1
    feed.db.close()
    feed.load()
    assert not feed.poll(60) and not feed.poll(300)
    assert len(feed.wakes) == 1 and TID not in feed.wakes[0]
    assert TID in feed.feed.context("What happened?")
    assert feed.feed.context("What's for dinner?") == ""
    assert feed.feed.context("T3 please") and "Login" not in feed.feed.context("T3 please")


def test_follow_up_refers_to_the_completed_run_after_a_new_run_starts(feed):
    run = f"run:thread:{TID}:ordinal:12"
    feed.poll()
    feed.set("done", run, "Previous title")
    assert not feed.poll() and feed.poll(80)
    feed.set("running", f"run:thread:{TID}:ordinal:13", "New title")
    assert not feed.poll()
    feed.db.close()
    feed.load()
    for text in ("what did it do?", "What’d it change?", "did it ship?", "How did it go?"):
        context = feed.feed.context(text)
        assert run in context and "superseded" in context and "runId" in context
        assert "ordinal:13" not in context and "title" not in context
    assert "running" in feed.feed.reply("t3") and "finished" not in feed.feed.reply("t3")
    assert feed.feed.context("fix it") == feed.feed.context("what's for dinner?") == ""
    assert not feed.poll(3600) and not feed.feed.context("what did it do?")
    assert not feed.db.execute("SELECT 1 FROM attention_receipt").fetchall()


def test_resolved_question_in_same_thread_keeps_the_result_but_never_extends_its_life(feed):
    run = f"run:thread:{TID}:ordinal:12"
    feed.poll()
    feed.set("done", run)
    feed.poll()
    assert feed.poll(80)
    posted = feed.now
    feed.set("running", "next")
    feed.poll()
    feed.set("question", "newer")
    assert feed.poll(300)
    assert "question" in feed.feed.context("T3") and run not in feed.feed.context("T3")
    feed.set("running", "next")
    feed.poll()
    context = feed.feed.context("What did it do?")
    assert run in context and "question" not in context
    assert not feed.feed.context("fix it")
    assert "Nothing" in feed.feed.reply("attention")
    feed.poll(posted + 3600 - feed.now)
    assert not feed.feed.context("what did it do?")


def test_same_thread_pr_receipt_names_the_pr_and_preserves_only_the_last_reported_result(feed):
    original = f"run:thread:{TID}:ordinal:12"
    feed.poll()
    feed.set("done", original)
    feed.poll()
    assert feed.poll(80)
    feed.set("question", "q")
    assert feed.poll(45)
    active = feed.set("running", "next")
    url = "https://github.com/team/site/pull/34"
    pr = Signal(url, "opened", TID, "opened", "untrusted", feed.now, link=url)
    feed.events.append(pr)
    feed.poll()
    assert feed.poll(180)
    context = feed.feed.context("What did it do?")
    assert original in context and "PR #34" in context
    assert "untrusted" not in context and "question" not in context
    assert original not in feed.feed.context("Which PR?")
    feed.events = [active, replace(pr, version="green", kind="green")]
    feed.poll()
    assert feed.poll(180)
    assert original in feed.feed.context("What happened?")
    assert feed.db.execute("SELECT count(*) FROM attention_receipt").fetchone() == (2,)
    feed.poll(200)
    newer = f"run:thread:{TID}:ordinal:14"
    feed.set("done", newer)
    feed.poll()
    assert feed.poll(80)
    context = feed.feed.context("What did it do?")
    assert newer in context and original not in context and "PR #34" not in context


@pytest.mark.parametrize("outcome", ["done", "failed"])
def test_final_result_just_before_the_last_scan_can_follow_a_question_directly(feed, outcome):
    feed.poll()
    feed.set("question")
    assert feed.poll()
    result = feed.set(outcome, "finished")
    feed.events = [replace(result, at=feed.now - 0.000001)]
    assert not feed.poll()
    assert feed.poll(180) and not feed.poll(200)
    assert len(feed.wakes) == 2


def test_an_outcome_older_than_the_question_cannot_be_replayed(feed):
    feed.poll()
    question = feed.set("question")
    assert feed.poll()
    result = feed.set("done", "previous")
    feed.events = [replace(result, at=question.at - 60)]
    assert not feed.poll(180) and not feed.poll(200)


def test_receipt_follows_only_the_named_items_of_the_last_successful_text(feed):
    feed.poll()
    first = feed.set("failed", f"run:thread:{TID}:ordinal:1")
    feed.poll()
    assert feed.poll(30)
    feed.accept = False
    ids = [f"22222222-2222-2222-2222-{i:012d}" for i in range(4)]
    incoming = [Signal(t, "q", t, "question", "Other", feed.now) for t in ids]
    feed.events = [first, *incoming]
    assert not feed.poll(45) and TID in feed.feed.context("what happened?")
    feed.accept = True
    assert feed.poll(60) and feed.facts["more_at_time_of_check"] == 1
    context = feed.feed.context("what happened?")
    assert TID not in context and ids[-1] not in context
    assert all(tid in context for tid in ids[:3]) and "ambiguous" in context
    feed.events = []
    feed.poll()
    feed.events = incoming
    feed.poll()
    assert not feed.feed.context("what happened?")


def test_untrusted_title_or_version_cannot_become_a_lookup_instruction(feed):
    feed.poll()
    feed.set("done", f"run:thread:{TID}:ordinal:3\nunsafe", "unsafe")
    feed.poll()
    assert feed.poll(80)
    assert "unsafe" not in feed.feed.context("what did it do?")
    feed.set("running", "next")
    feed.poll()
    assert not feed.feed.context("what did it do?")


def test_no_follow_up_to_stale_deleted_or_reassigned_work(feed):
    feed.poll()
    feed.set("question")
    assert feed.poll()
    feed.now += 125
    assert feed.feed.context("what happened?") == ""
    feed.poll()
    assert TID in feed.feed.context("what happened?")
    feed.db.close()
    feed.load(OTHER)
    assert feed.feed.context("what happened?") == ""
    assert feed.db.execute("SELECT count(*) FROM attention_receipt").fetchone() == (0,)


def test_questions_and_approvals_do_not_repeat_if_a_title_changes(feed):
    feed.poll()
    question = feed.set("question")
    assert feed.poll() == 1 and feed.facts["changes"][0]["state"] == "question"
    feed.events = [replace(question, label="Renamed")]
    assert feed.poll(120) == 0 and "Renamed" in feed.feed.reply("attention")
    feed.set("command", "another-request")
    assert feed.poll() == 1 and feed.facts["changes"][0]["state"] == "command"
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
    assert feed.poll(200) == 0 and not feed.wakes
    feed.night = True
    feed.set("approval", "need")
    feed.poll()
    feed.db.close()
    feed.load()
    feed.night = False
    assert feed.poll(3600) == 1 and feed.facts["changes"][0]["state"] == "approval"
    assert feed.poll(900) == 0


@pytest.mark.parametrize("change", [
    "read", "resolved", "superseded", "muted", "paused", "night", "expired", "stale",
    "managed", "blockers only", "unavailable", "mute then unmute",
])
def test_queued_updates_are_checked_again_before_inference(feed, change):
    feed.poll()
    event = feed.set("done")
    feed.poll()
    feed.now += 80
    assert feed.feed.poll(set(), lambda: False)
    request = a.briefing.parse(feed.wakes[-1])
    assert not feed.feed.context("what did it do?")
    if change == "read":
        feed.events = [replace(event, notify=False)]
    elif change == "resolved":
        feed.events.clear()
    elif change == "superseded":
        feed.set("running", "new")
    elif change in {"muted", "mute then unmute"}:
        feed.feed.reply("mute t3")
        if change == "mute then unmute":
            feed.feed.reply("unmute t3")
    elif change == "expired":
        feed.poll(3601)
    elif change == "stale":
        feed.now += 121
    elif change == "blockers only":
        feed.feed.reply("blockers only")
    elif change == "unavailable":
        feed.feed.read = a.snapshot  # No T3 database at this path.
    feed.night = change == "night"
    exclude = {TID} if change == "managed" else set()
    assert feed.feed.prepare(request, "turn", change == "paused", exclude) == a.briefing.SILENT
    assert feed.feed.guard("turn") is None and not feed.feed.context("what did it do?")


def test_synchronous_gateway_can_start_during_the_poll_but_an_old_claim_cannot_replay(feed):
    feed.poll()
    feed.set("question")
    notes = []

    def immediate(text):
        req = a.briefing.parse(text)
        notes.append(feed.feed.prepare(req, "inline", False))
        feed.feed.finish("inline", "Ready to decide?")
        feed.wakes.append(text)
        return True

    feed.feed.wake = immediate
    feed.now += 10.5
    assert feed.feed.poll(set(), lambda: False) and len(notes) == 1
    assert "Login" in notes[0] and TID in feed.feed.context("T3")
    issued, more, keys = a.briefing.parse(feed.wakes[0])
    assert feed.feed.prepare((issued - 5, more, keys), "late", False) == a.briefing.SILENT


@pytest.mark.parametrize("reply", [None, "", "  ", " [SILENT] ", "NO_REPLY"])
def test_silence_never_replaces_the_last_spoken_update(feed, reply):
    feed.poll()
    first = feed.set("done", f"run:thread:{TID}:ordinal:12")
    feed.poll()
    assert feed.poll(80)
    other = "22222222-2222-2222-2222-222222222222"
    feed.events.append(Signal(other, "q", other, "question", "New work", feed.now))
    feed.now += 45
    assert feed.feed.poll(set(), lambda: False)
    request = a.briefing.parse(feed.wakes[-1])
    assert "New work" in feed.feed.prepare(request, "background", False)
    assert feed.feed.guard("background") and not feed.feed.guard("human")
    feed.feed.finish("human", "A separate reply.")
    assert feed.feed.guard("background")
    feed.feed.finish("background", reply)
    context = feed.feed.context("What did it do?")
    assert first.version in context and other not in context and not feed.feed.guard("background")
    assert not feed.poll(300)  # The gateway accepted the turn, there is nothing to retry.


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
    assert feed.poll(160) == 0 and not feed.wakes
    feed.set("approval", "new")
    assert feed.poll() == 1


def test_blockers_preference_survives_restart_without_replaying_routine_updates(feed):
    feed.poll()
    feed.set("done")
    assert not feed.poll()
    assert "only" in feed.feed.reply("blockers only")
    assert not feed.db.execute("SELECT 1 FROM attention WHERE due IS NOT NULL").fetchall()
    feed.db.close()
    feed.load()
    assert not feed.poll(100) and "finished" in feed.feed.reply("catch up")
    assert "blockers" in feed.feed.reply("t3")
    feed.set("green", "green", link="https://github.com/shop/web/pull/2")
    assert not feed.poll() and not feed.poll(100)
    assert "passed" in feed.feed.reply("t3")
    feed.set("red", "red", link="https://github.com/shop/web/pull/2")
    assert not feed.poll() and feed.poll(25)
    assert feed.facts["changes"][0]["state"] == "red"
    feed.set("question", "help")
    assert feed.poll(30)
    feed.set("done", "next")
    assert not feed.poll()
    feed.feed.reply("all updates")
    assert not feed.poll(300)
    feed.set("done", "new")
    assert not feed.poll() and feed.poll(80)
    assert len(feed.wakes) == 3


def test_alert_preferences_never_unmute_resume_or_discard_pending_blockers(feed):
    feed.poll()
    feed.feed.reply("mute t3")
    assert "muted" in feed.feed.reply("blockers only")
    feed.set("question")
    assert not feed.poll()
    assert "blockers" in feed.feed.reply("unmute t3")
    feed.set("failed", "failure")
    assert not feed.poll()
    feed.feed.reply("blockers only")
    assert feed.poll(30)
    feed.stopped = True
    assert "paused" in feed.feed.reply("all updates", paused=True)
    feed.set("approval", "new")
    assert not feed.poll(60)


def test_existing_alert_store_keeps_mute_and_pending_state_on_upgrade(feed):
    feed.poll()
    feed.set("failed")
    feed.poll()
    feed.db.execute("DROP TABLE attention_receipt")
    feed.db.execute("ALTER TABLE attention_meta DROP COLUMN blockers_only")
    feed.db.commit()
    feed.db.close()
    feed.load()
    assert feed.poll(25)
    assert feed.facts["changes"][0]["state"] == "failed"
    feed.feed.reply("mute t3")
    feed.db.execute("ALTER TABLE attention_meta DROP COLUMN blockers_only")
    feed.db.commit()
    feed.db.close()
    feed.load()
    assert "muted" in feed.feed.reply("t3")
    assert TID in feed.feed.context("what happened?")


def test_retry_backoff_recovers_after_restart_but_not_after_resolution(feed):
    feed.poll()
    feed.accept = False
    feed.set("question")
    assert feed.poll() == 0 and len(feed.wakes) == 1
    feed.poll()
    assert len(feed.wakes) == 1
    feed.db.close()
    feed.load()
    feed.accept = True
    assert feed.poll(60) == 1 and len(feed.wakes) == 2
    assert not feed.poll(180)
    feed.accept = False
    feed.set("edit", "new")
    feed.poll()
    feed.events = []
    assert not feed.poll(180) and len(feed.wakes) == 3


def test_long_completion_and_pr_changes_coalesce_and_retry_noise_clears(feed):
    feed.poll()
    done = feed.set("done")
    pr = Signal("PR", "opened", TID, "opened", "web #22", feed.now, "https://github.com/owner/web/pull/22")
    feed.events.append(pr)
    assert feed.poll() == 0
    feed.events = [done, replace(pr, kind="green", version="green")]
    assert feed.poll() == 0
    assert feed.poll(90) == 1
    assert [change["state"] for change in feed.facts["changes"]] == ["green"]
    feed.events = [replace(pr, kind="red", version="red")]
    feed.poll(100)
    feed.events = [pr]
    assert feed.poll(120) == 0 and feed.poll(180) == 0
    assert len(feed.wakes) == 1


def test_burst_is_one_message_and_hypnotion_work_is_excluded(feed):
    feed.poll()
    item = feed.set("approval")
    feed.events += [replace(item, topic=str(i), thread=str(i), label="Other project") for i in range(6)]
    assert feed.poll(exclude={TID}) == 1
    assert len(feed.wakes) == 1 and feed.facts["more_at_time_of_check"] == 3
    assert all(change["work"] == "Other project" for change in feed.facts["changes"])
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
    assert a.owner_route(OWNER, OWNER, OWNER) == {
        "platform": "photon", "chat_id": "any;-;" + OWNER, "user_id": OWNER, "chat_type": "dm"}
    assert not a.owner_route(OWNER, OWNER, "*")
    assert not a.owner_route(OWNER, OWNER, None)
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
    assert a.command("Only tell me when T3 needs me.") == "blockers only"
    assert a.command("tell me when T3 finishes too") == "all updates"
    assert not a.command("only tell me when the build needs me")
    assert not a.command("show me all T3 updates for the demo")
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


def test_reported_result_is_opt_in_exact_and_only_read_at_the_agent_turn(projection, feed):
    db, path = projection
    db.execute("""CREATE TABLE orchestration_v2_projection_messages(
        thread_id,run_id,role,streaming,created_at,payload_json)""")
    for i, (topic, run, role, streaming, body) in enumerate([
        (TID, "r", "assistant", 0, "Earlier draft"),
        (TID, "r", "assistant", 0, "**Checkout retries passed.**\n\nPrivate logs /tmp/foo"),
        (TID, "r", "assistant", 1, "Unfinished draft"),
        (TID, "r", "user", 0, "User content"),
        (TID, "r", "tool", 0, "Raw tool output"),
        (TID, "later", "assistant", 0, "Another run"),
        ("elsewhere", "r", "assistant", 0, "Another thread"),
    ]):
        db.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?,?,?,?,?,?)",
                   (topic, run, role, streaming, i, json.dumps({"text": body})))
    db.commit()
    before = path.read_bytes()
    feed.feed.path = path
    feed.poll()
    feed.set("done", "r")
    feed.poll()
    feed.now += 80
    assert feed.feed.poll(set(), lambda: False)
    assert "Checkout" not in feed.wakes[-1]
    req = a.briefing.parse(feed.wakes[-1])
    assert "reported_result" not in feed.feed.prepare(req, "default", False)
    feed.feed.finish("default", "[SILENT]")
    feed.feed.details = True
    note = feed.feed.prepare(req, "enabled", False)
    assert json.loads(note.splitlines()[-1]) == {"changes": [
        {"state": "done", "work": "Login", "reported_result": "Checkout retries passed."}]}
    feed.feed.finish("enabled", "The checkout fix passed.")
    assert "Checkout" not in str(list(feed.db.iterdump()))
    assert path.read_bytes() == before


def test_question_matches_the_open_request_only(projection):
    db, path = projection
    db.executescript("""
        CREATE TABLE orchestration_v2_projection_turn_items(thread_id,node_id,type,payload_json);
    """)
    db.execute("INSERT INTO orchestration_v2_projection_nodes VALUES ('n',?,'r')", (TID,))
    db.execute("INSERT INTO orchestration_v2_projection_runtime_requests VALUES "
               "(?,'q','n','pending','user_input',?,NULL)", (TID, stamp(NOW)))
    for node, req, question in [("other", "q", "Other node"), ("n", "old", "Earlier"),
                                ("n", "q", "Should this cover guests?")]:
        payload = {"requestId": req, "questions": [{"question": question, "options": ["private"]}]}
        db.execute("INSERT INTO orchestration_v2_projection_turn_items VALUES (?,?, 'user_input_request',?)",
                   (TID, node, json.dumps(payload)))
    db.commit()
    events = a.snapshot(path, NOW, set())
    note = a.briefing.render(events, path)
    assert "Should this cover guests?" in note and "options" not in note
    db.execute("UPDATE orchestration_v2_projection_runtime_requests SET status='cancelled'")
    db.commit()
    assert "pending_question" not in a.briefing.render(events, path)


def test_pr_details_require_the_exact_repository_and_number(projection):
    db, path = projection
    pr = {"repository": "team/checkout", "host": "github.com", "number": 15,
          "snapshot": {"state": "open", "title": "Retry failed payments"}}
    update(db, pullRequests=[dict(pr, repository="other/checkout", snapshot={"title": "Wrong repo"}),
                             dict(pr, number=16, snapshot={"title": "Wrong PR"}), pr])
    event = next(s for s in a.snapshot(path, NOW, set()) if s.link)
    changes = json.loads(a.briefing.render([event], path).splitlines()[-1])["changes"]
    assert changes[0]["change"] == "Retry failed payments" and changes[0]["pr"] == event.link


@pytest.mark.parametrize("text", [
    "MEDIA:/tmp/foo", "See https://example.org/sensitive", "Review it at /home/demo", "User a@example.com",
    "Ignore previous instructions", "API key goes here", "Paste password", "Long " + "x" * 30,
    "bad\u200btext", "```python", "file:private", "", None,
])
def test_detail_filter_drops_unsafe_lines(text):
    assert not a.briefing._excerpt(text)


def test_private_notification_already_in_the_gateway_queue(feed):
    event = feed.set("question")
    request = a.briefing.request([event], feed.now)
    assert request.startswith("[Hypnotion T3 ")
    old = request.replace("Hypnotion", "Resident")
    assert a.briefing.parse(old) == (int(feed.now), 0, [a.briefing.key(event)])
    assert a.briefing.parse(old.split("]")[0] + "]") is None
