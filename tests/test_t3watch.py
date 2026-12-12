import json
import sqlite3

import importlib
from conftest import ROOT

t3watch = importlib.import_module(ROOT.name + ".t3watch")
TID = "11111111-2222-3333-4444-555555555555"


class Fake:
    def __init__(self):
        self.threads = {}
        self.sent = []
        self.ok = True
        self.t = 1000.0

    def show(self, tid):
        return self.threads.get(tid)

    def deliver(self, key, text):
        self.sent.append((key, text))
        return self.ok

    def thread(self, active=None, latest=None, pending=0, status="running", text=""):
        self.threads[TID] = {"thread": {"threadId": TID, "title": "Add --version", "activeRunId": active,
                                        "latestRunId": latest, "pendingRequestCount": pending,
                                        "status": status},
                             "messages": [{"role": "assistant", "text": text}] if text else []}


def make(f):
    return t3watch.T3Watch(sqlite3.connect(":memory:"), f.show, f.deliver, now=lambda: f.t)


def executor_result():
    inner = json.dumps({"structuredContent": {"thread": {"threadId": TID}}})
    return json.dumps({"content": [{"type": "text", "text": inner}]})


def test_launch_through_executor_is_followed_and_delivered_once():
    f = Fake()
    w = make(f)
    f.thread(active=None, latest=None, status="starting")
    args = {"calls": [{"path": 'tools["t3-code"].t3_thread_launch', "input": {}}]}
    assert w.track("mcp_executor_call", args, executor_result(), "agent:demo:photon:dm:x") == [TID]
    f.thread(active="run:1", latest="run:1")
    assert w.poll_once() == 0
    f.thread(active=None, latest="run:1", status="completed", text="Added the flag; 78 tests pass.")
    assert w.poll_once() == 1
    key, note = f.sent[0]
    assert key == "agent:demo:photon:dm:x"
    assert "78 tests pass" in note and "SOUL.md" in note
    assert w.poll_once() == 0 and len(f.sent) == 1


def test_message_to_idle_thread_waits_for_the_new_run():
    f = Fake()
    w = make(f)
    f.thread(active=None, latest="run:old", status="completed", text="old answer")
    w.track("mcp_t3_t3_thread_send", {"threadId": TID, "message": "also add -V"},
            json.dumps({"threadId": TID}), "k")
    assert w.poll_once() == 0 and not f.sent
    f.thread(active=None, latest="run:new", status="completed", text="new answer")
    assert w.poll_once() == 1 and "new answer" in f.sent[0][1]


def test_unrelated_tools_and_missing_session_are_ignored():
    f = Fake()
    w = make(f)
    assert w.track("read_file", {"path": "x"}, json.dumps({"threadId": TID}), "k") == []
    assert w.track("mcp_t3_delegate_task", {}, json.dumps({"threadId": TID}), "") == []


def test_waiting_on_a_decision_asks_once():
    f = Fake()
    w = make(f)
    f.thread(active="run:1", latest="run:1")
    w.track("mcp_t3_delegate_task", {}, json.dumps({"childThreadId": TID}), "k")
    f.thread(active="run:1", latest="run:1", pending=1, status="waiting", text="Push to main or a branch?")
    w.poll_once()
    w.poll_once()
    assert len(f.sent) == 1 and "decision" in f.sent[0][1]


def test_failed_delivery_retries_and_restart_resumes():
    f = Fake()
    conn = sqlite3.connect(":memory:")
    w = t3watch.T3Watch(conn, f.show, f.deliver, now=lambda: f.t)
    f.thread(active="run:1", latest="run:1")
    w.track("mcp_t3_delegate_task", {}, json.dumps({"threadId": TID}), "k")
    f.thread(active=None, latest="run:1", status="completed", text="done")
    f.ok = False
    assert w.poll_once() == 0
    f.ok = True
    again = t3watch.T3Watch(conn, f.show, f.deliver, now=lambda: f.t)  # as after a restart
    assert again.poll_once() == 1


def test_never_started_jobs_are_dropped():
    f = Fake()
    w = make(f)
    f.thread(active=None, latest=None, status="idle")
    w.track("mcp_t3_t3_thread_launch", {}, json.dumps({"threadId": TID}), "k")
    f.t += t3watch.NEVER_STARTED_S + 1
    w.poll_once()
    assert w.watching() == [] and not f.sent


RID = "99999999-8888-7777-6666-555555555555"


class Shipping(Fake):
    def __init__(self):
        super().__init__()
        self.reviews, self.fixes = [], []

    def start_review(self, project, pr, provider, title):
        self.reviews.append((project, pr, provider))
        return RID

    def send(self, tid, message):
        self.fixes.append((tid, message))
        return True

    def work(self, active=None, latest=None, text="", pr="https://github.com/o/r/pull/7"):
        self.thread(active=active, latest=latest, status="completed" if not active else "running", text=text)
        th = self.threads[TID]["thread"]
        th.update(projectId="p1", providerInstanceId="claudeAgent",
                  pullRequests=[{"url": pr}] if pr else [])

    def review(self, active=None, latest=None, text=""):
        self.threads[RID] = {"thread": {"threadId": RID, "title": "Review", "activeRunId": active,
                                        "latestRunId": latest, "status": "completed"},
                             "messages": [{"role": "assistant", "text": text}] if text else []}


def shipping_watch(f):
    return t3watch.T3Watch(sqlite3.connect(":memory:"), f.show, f.deliver, now=lambda: f.t,
                           start_review=f.start_review, send=f.send)


def test_pr_goes_through_review_then_asks_to_ship():
    f = Shipping()
    w = shipping_watch(f)
    f.work(active="r1", latest="r1")
    w.track("mcp_t3_delegate_task", {}, json.dumps({"threadId": TID}), "k")
    f.work(latest="r1", text="Opened the PR.")
    f.review(active="rv1", latest="rv1")
    assert w.poll_once() == 0 and f.reviews == [("p1", "https://github.com/o/r/pull/7", "claudeAgent")]
    assert not f.sent
    f.review(latest="rv1", text="Diff is clean, tests pass.\nVERDICT: ship")
    assert w.poll_once() == 1
    note = f.sent[0][1]
    assert "ship it?" in note and "pull/7" in note and "Opened the PR." in note
    assert w.poll_once() == 0


def test_fix_verdict_goes_back_to_the_worker_then_the_loop_guard_stops_it():
    f = Shipping()
    w = shipping_watch(f)
    f.work(active="r1", latest="r1")
    w.track("mcp_t3_delegate_task", {}, json.dumps({"threadId": TID}), "k")
    run = 1
    for round_ in range(t3watch.MAX_FIX_ROUNDS + 1):
        f.work(latest=f"r{run}", text="pushed")
        f.review(active=f"rv{run}", latest=f"rv{run}")
        w.poll_once()                                  # work settled -> review started
        f.review(latest=f"rv{run}", text="VERDICT: fix: handle the empty list")
        w.poll_once()                                  # review settled
        run += 1
        if round_ < t3watch.MAX_FIX_ROUNDS:
            assert len(f.fixes) == round_ + 1 and "empty list" in f.fixes[-1][1]
            assert not f.sent
            f.work(active=f"r{run}", latest=f"r{run}")
            w.poll_once()                              # worker picked the fix up
    assert len(f.fixes) == t3watch.MAX_FIX_ROUNDS
    assert len(f.sent) == 1 and "Don't merge" in f.sent[0][1]


def test_review_without_a_verdict_never_ships():
    assert t3watch.verdict("looks fine I guess")[0] == "fix"
    assert t3watch.verdict("x\nVERDICT: ship") == ("ship", "")


def test_job_without_pr_skips_review():
    f = Shipping()
    w = shipping_watch(f)
    f.work(active="r1", latest="r1", pr="")
    w.track("mcp_t3_delegate_task", {}, json.dumps({"threadId": TID}), "k")
    f.work(latest="r1", text="answered", pr="")
    assert w.poll_once() == 1 and not f.reviews


def test_prefixed_thread_ids_are_kept_whole():
    assert t3watch.thread_ids('{"threadId":"mcp:2e09ea4a-0f67-4a9f-85b0-dcbd5d47f4f2"}') == [
        "mcp:2e09ea4a-0f67-4a9f-85b0-dcbd5d47f4f2"]


def test_result_is_the_newest_assistant_message():
    info = {"messages": [{"role": "assistant", "text": "old"}, {"role": "user", "text": "more"},
                         {"role": "assistant", "text": "new"}]}
    assert t3watch.last_assistant_text(info) == "new"


def test_waits_for_the_reply_to_be_stored():
    f = Fake()
    w = make(f)
    f.thread(active="r1", latest="r1")
    w.track("mcp_t3_delegate_task", {}, json.dumps({"threadId": TID}), "k")
    f.thread(active=None, latest="r1", status="completed")
    f.threads[TID]["messages"] = [{"role": "user", "text": "do it"}]
    assert w.poll_once() == 0
    f.threads[TID]["messages"].append({"role": "assistant", "text": "did it"})
    assert w.poll_once() == 1 and "did it" in f.sent[0][1]


def test_two_pollers_on_one_database_start_one_review_and_send_one_note(tmp_path):
    f = Shipping()
    db = str(tmp_path / "t3.db")
    a = t3watch.T3Watch(sqlite3.connect(db), f.show, f.deliver, now=lambda: f.t,
                        start_review=f.start_review, send=f.send)
    b = t3watch.T3Watch(sqlite3.connect(db), f.show, f.deliver, now=lambda: f.t,
                        start_review=f.start_review, send=f.send)
    f.work(active="r1", latest="r1")
    a.track("mcp_t3_delegate_task", {}, json.dumps({"threadId": TID}), "k")
    f.work(latest="r1", text="Opened the PR.")
    f.review(active="rv1", latest="rv1")
    stale = b.watching()                      # b read its list before a acted, like a racing thread
    a.poll_once()
    for job in stale:
        th = f.show(job["thread_id"])["thread"]
        b._settled(job, th, f.show(job["thread_id"]), "x")
    assert len(f.reviews) == 1
    f.review(latest="rv1", text="VERDICT: ship")
    stale = b.watching()
    a.poll_once()
    for job in stale:
        b._settled(job, f.show(job["thread_id"])["thread"], f.show(job["thread_id"]), "x")
    assert len(f.sent) == 1 and "ship it?" in f.sent[0][1]


def test_interrupted_review_sends_no_fix_and_reports_unreviewed():
    f = Shipping()
    w = shipping_watch(f)
    f.work(active="r1", latest="r1")
    w.track("mcp_t3_delegate_task", {}, json.dumps({"threadId": TID}), "k")
    f.work(latest="r1", text="Opened the PR.")
    f.review(active="rv1", latest="rv1")
    w.poll_once()
    f.review(latest="rv1", text="partial thoughts")
    f.threads[RID]["thread"]["status"] = "interrupted"
    assert w.poll_once() == 1
    assert f.fixes == [] and "unreviewed" in f.sent[0][1]


def test_failed_delivery_after_review_retries_next_poll():
    f = Shipping()
    w = shipping_watch(f)
    f.work(active="r1", latest="r1")
    w.track("mcp_t3_delegate_task", {}, json.dumps({"threadId": TID}), "k")
    f.work(latest="r1", text="Opened the PR.")
    f.review(active="rv1", latest="rv1")
    w.poll_once()
    f.review(latest="rv1", text="VERDICT: ship")
    f.ok = False
    assert w.poll_once() == 0
    f.ok = True
    assert w.poll_once() == 1 and "ship it?" in f.sent[-1][1]


def test_fast_launch_is_delivered_even_when_already_complete():
    f = Fake()
    w = make(f)
    f.thread(latest="r1", status="completed", text="already finished")
    assert w.track("t3_thread_launch", {}, {"threadId": TID}, "room") == [TID]
    assert w.poll_once() == 1 and "already finished" in f.sent[0][1]


def test_cross_chat_send_and_tool_mentions_do_not_redirect_output():
    f = Fake()
    w = make(f)
    result = {"threadId": TID}
    f.thread(active="r1")
    assert w.track("read_file", {"text": "delegate_task"}, result, "elsewhere") == []
    assert w.track("delegate_task", {}, result, "room") == [TID]
    assert w.track("t3_thread_send", {}, result, "elsewhere") == []
    f.thread(latest="r1", status="completed", text="finished")
    assert w.poll_once() == 1 and f.sent[0][0] == "room"


def test_restart_recovers_abandoned_claim_without_stealing_live_one(tmp_path):
    f = Fake()
    db = tmp_path / "jobs.db"
    w = t3watch.T3Watch(sqlite3.connect(db), f.show, f.deliver, now=lambda: f.t)
    f.thread(active="r1")
    w.track("delegate_task", {}, {"threadId": TID}, "room")
    assert w._claim(TID, "watching", "settling")
    f.thread(latest="r1", status="completed", text="finished")
    again = t3watch.T3Watch(sqlite3.connect(db), f.show, f.deliver, now=lambda: f.t)
    assert again.poll_once() == 0
    f.t += t3watch.CLAIM_TIMEOUT_S + 1
    assert again.poll_once() == 1 and again.poll_once() == 0


def test_failed_or_missing_review_gets_reported_with_pr_link():
    for failure in ("start", "timeout", "ambiguous"):
        f = Shipping()
        if failure == "start":
            f.start_review = lambda *args: None
        w = shipping_watch(f)
        f.work(latest="r1")
        w.track("delegate_task", {}, {"threadId": TID}, "room")
        w.poll_once()
        if failure == "timeout":
            f.t += t3watch.GIVE_UP_S + 1
        if failure == "ambiguous":
            f.review(latest="r2", text="VERDICT: ship\nActually I am unsure.")
        w.poll_once()
        assert not f.fixes and len(f.sent) == 1
        assert "unreviewed" in f.sent[0][1] and "pull/7" in f.sent[0][1]
        assert w.open_in_chat("room") == []


def test_saved_result_survives_restart_and_missing_thread(tmp_path):
    f = Fake()
    db = tmp_path / "jobs.db"
    with sqlite3.connect(db) as conn:
        w = t3watch.T3Watch(conn, f.show, f.deliver, now=lambda: f.t)
        f.thread(latest="r1", status="completed", text="original answer")
        w.track("delegate_task", {}, {"threadId": TID}, "room")
        f.ok = False
        assert w.poll_once() == 0
        assert not w.watching() and not w.reports.recent("room")
        assert w.reports.pending("room") == [("Add --version", "completed · delivery pending")]
        assert w.reports.pending("another room") == []
    conn.close()

    f.threads.clear()
    f.ok = True
    with sqlite3.connect(db) as conn:
        again = t3watch.T3Watch(conn, f.show, f.deliver, now=lambda: f.t)
        assert again.poll_once() == 1 and again.poll_once() == 0
        assert len(f.sent) == 2 and f.sent[0] == f.sent[1] and "original answer" in f.sent[1][1]
        assert not again.reports.pending("room") and not again.reports.recent("other")
        assert again.reports.recent("room")[0].status == "completed"
        assert conn.execute("SELECT note FROM t3_reports").fetchone() == (None,)
        f.t += 86401
        assert not again.reports.recent("room")
        again.poll_once()
        assert conn.execute("SELECT COUNT(*) FROM t3_reports").fetchone() == (0,)


def test_unavailable_review_is_not_relaunched_on_delivery_retry():
    f = Shipping()

    def unavailable(*args):
        f.reviews.append(args)
        return None

    f.start_review = unavailable
    w = shipping_watch(f)
    f.work(latest="r1")
    w.track("delegate_task", {}, {"threadId": TID}, "room")
    f.ok = False
    assert w.poll_once() == 0
    f.ok = True
    assert w.poll_once() == 1
    assert len(f.reviews) == 1 and f.sent[0] == f.sent[1]
    recent = w.reports.recent("room")
    assert len(recent) == 1 and recent[0].status == "unreviewed" and recent[0].link.endswith("/pull/7")


def test_fresh_run_does_not_overwrite_pending_result():
    f = Fake()
    w = make(f)
    f.thread(latest="r1", status="completed", text="first result")
    w.track("delegate_task", {}, {"threadId": TID}, "room")
    f.ok = False
    w.poll_once()
    f.thread(active="r2")
    assert w.track("t3_thread_send", {}, {"threadId": TID}, "room") == [TID]
    f.thread(latest="r2", status="completed", text="second result")
    f.ok = True
    assert w.poll_once() == 2
    assert "first result" in f.sent[-2][1] and "second result" in f.sent[-1][1]


def test_only_one_poller_can_deliver_even_if_a_retry_overlaps(tmp_path):
    f = Fake()
    db = tmp_path / "jobs.db"
    other = t3watch.T3Watch(sqlite3.connect(db), f.show, f.deliver, now=lambda: f.t)
    overlaps = []

    def deliver(key, note):
        overlaps.append(other.poll_once())
        return f.deliver(key, note)

    w = t3watch.T3Watch(sqlite3.connect(db), f.show, deliver, now=lambda: f.t)
    f.thread(latest="r1", status="completed", text="finished")
    w.track("delegate_task", {}, {"threadId": TID}, "room")
    assert w.poll_once() == 1
    assert overlaps == [0] and len(f.sent) == 1


def test_decision_and_pause_context_stay_in_their_session():
    f = Fake()
    w = make(f)
    f.thread(active="r1", pending=1)
    w.track("delegate_task", {}, {"threadId": TID}, "room")
    w.poll_once()
    assert w.open_in_chat("room") == [("Add --version", "waiting for you")]
    assert w.running("room") == [TID] and w.running("other") == []
    f.thread(active="r1", pending=0)
    w.poll_once()
    assert w.open_in_chat("room") == [("Add --version", "watching")]


def test_watch_timeout_is_visible_in_catch_up_without_a_ping():
    f = Fake()
    w = make(f)
    f.thread(active="r1")
    w.track("delegate_task", {}, {"threadId": TID}, "room")
    f.threads.clear()
    f.t += t3watch.GIVE_UP_S + 1
    assert w.poll_once() == 0 and not f.sent
    assert w.reports.recent("room")[0].status == "lost contact"


def test_status_shows_pending_decision_even_before_the_question_reaches_hermes():
    f = Fake()
    w = make(f)
    f.thread(active="r1", pending=1)
    f.ok = False
    w.track("delegate_task", {}, {"threadId": TID}, "room")
    w.poll_once()
    assert w.open_in_chat("room") == [("Add --version", "waiting for you")]
    f.ok = True
    w.poll_once()
    w.poll_once()
    assert len(f.sent) == 2
