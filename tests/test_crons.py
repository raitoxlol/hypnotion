from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
import json
import sqlite3
from types import SimpleNamespace

import pytest
from conftest import hypnotion

cron = import_module(hypnotion.__name__ + ".crons")
ROUTE = cron.Route("chat-1", "+12025550101", "photon", "any;-;+12025550101")
OTHER = cron.Route("chat-2", "+12025550101", "photon", "other")
NOW = 1797404400  # a minute boundary
JOB = {"kind": "brief"}


@pytest.fixture
def lab(tmp_path):
    lab = SimpleNamespace(time=NOW, allowed=True, paused=False, sent=[], work=[], accept=True, error=None)
    def validate(job, route):
        if job != JOB:
            raise ValueError("Bad job.")
    def execute(job, route, rid, cursor):
        lab.work.append((job, route, rid, cursor))
        if lab.error:
            raise lab.error
        return cron.Result("reported", "One result", "Important private fact", str(len(lab.work)))
    def deliver(route, message):
        lab.sent.append((route, message))
        return lab.accept
    def start():
        return cron.Crons(sqlite3.connect(tmp_path / "crons.db", check_same_thread=False),
                          validate=validate, execute=execute, deliver=deliver, authorized=lambda route: lab.allowed,
                          paused=lambda: lab.paused, clock=lambda: lab.time, default_zone="Asia/Tokyo")
    lab.start = start
    lab.crons = start()
    lab.do = lambda action, name="Standup", **kw: lab.crons.command(
        dict(action=action, name=name, **kw) if action != "list" else {"action": "list"}, ROUTE)
    lab.add = lambda **kw: lab.do("create", **dict({"schedule": "every 5m", "job": JOB}, **kw))
    return lab


def test_preview_never_stores_and_controls_are_strict(lab):
    preview = lab.do("preview", schedule="weekdays 09:00")
    assert len(preview["upcoming"]) == 3 and preview["timezone"] == "Asia/Tokyo"
    assert not lab.do("list")["schedules"] and not lab.work
    for bad in ({"repeat": -1}, {"repeat": True}, {"missed": "all"}, {"name": "bad\nname"},
                {"zone": "Asia/Tokyo"}, {"job": None}, {"job": {"kind": "other"}}, {"timezone": "bad/zone"},
                {"schedule": "2024-12-02 01:00"}, {"schedule": "in 10m", "repeat": 4}):
        assert "error" in lab.add(**bad), bad
    assert not lab.do("list")["schedules"]
    assert "error" in lab.crons.command({}, ROUTE)
    assert "error" in lab.crons.command({"action": "list"}, None)


def test_exact_names_duplicate_and_route_boundaries(lab):
    first = lab.add()
    assert first["status"] == "created" and first["name"] == "standup"
    assert lab.add(name="STANDUP")["status"] == "already exists"
    assert "error" in lab.add(name="STANDUP", schedule="every 2h")
    assert "error" in lab.do("remove", schedule="every 2h")
    for other in [OTHER, cron.Route(ROUTE.key,"+12025550102","photon",ROUTE.chat),
                  cron.Route(ROUTE.key, ROUTE.actor,"photon",ROUTE.chat,"another-thread")]:
        assert "error" in lab.crons.command({"action": "remove", "name": "standup"}, other)
        assert not lab.crons.command({"action": "list"}, other)["schedules"]
    assert lab.do("show")["job"] == JOB
    assert lab.do("remove")["status"] == "removed"
    assert not lab.do("list")["schedules"]


def test_repeat_skip_and_manual_run_do_not_change_cadence(lab):
    first = lab.add(repeat=2)
    assert len(first["upcoming"]) == 2
    lab.time += 50
    assert lab.do("run")["manual_pending"]
    assert lab.do("run")["manual_pending"]
    lab.crons.poll()
    assert len(lab.work) == 1 and lab.do("show")["next"] == first["next"]
    assert lab.do("show")["runs"] == 0
    assert lab.do("skip")["next"] == first["upcoming"][1]
    lab.time = NOW + 600
    lab.crons.poll()
    assert lab.do("show")["runs"] == 1
    lab.time += 300
    lab.crons.poll()
    lab.time += 300
    lab.crons.poll()
    assert len(lab.work) == 3 and lab.work[-1][3] == "2"
    assert lab.do("show")["state"] == "complete" and not lab.do("show")["upcoming"]
    assert "error" in lab.do("resume")
    assert [r["trigger"] for r in lab.do("history")["history"]] == ["schedule"] * 3 + ["manual"]
    assert lab.do("update", schedule="@weekly")["runs"] == 0


def test_owner_pause_resume_skip_missed_and_preserve_individual_pause(lab):
    lab.add()
    lab.add(name="second")
    lab.do("run")
    assert lab.do("pause")["state"] == "paused"
    lab.paused = True
    for command in ("run", "resume"):
        assert "error" in lab.do(command)
    assert "error" in lab.add(name="third")
    lab.time += 5000
    lab.crons.poll()
    lab.crons.discard_paused()
    lab.paused = False
    lab.crons.poll()
    assert not lab.work
    assert lab.do("show")["state"] == "paused"
    assert lab.do("resume")["next"] == lab.do("show", "second")["next"]
    lab.time = NOW + 5100
    lab.crons.poll()
    assert len(lab.work) == 2


def test_late_restart_coalesces_or_skips_and_preserves_phase(lab):
    lab.add()
    lab.add(name="second", missed="skip")
    lab.time += 3670
    lab.crons = lab.start()
    lab.crons.poll()
    lab.crons.poll()
    assert len(lab.work) == 1
    assert lab.do("show")["last"]["status"] == "reported"
    other = lab.do("show", "second")
    assert other["last"]["status"] == "skipped"
    assert other["next"] == lab.do("show")["next"]
    lab.time = NOW + 3900
    lab.crons.poll()
    assert len(lab.work) == 3


def test_change_schedule_and_one_shot(lab):
    lab.add()
    assert lab.do("update", schedule="in 1 hour", timezone="UTC")["timezone"] == "UTC"
    lab.time += 3599
    lab.crons.poll()
    assert not lab.work
    lab.time += 1
    lab.crons.poll()
    assert len(lab.work) == 1 and lab.do("show")["state"] == "complete"
    lab.do("remove")
    assert not lab.crons.db.execute("SELECT * FROM runs").fetchall()


def test_parallel_gateway_claims_and_unconfirmed_restart(lab):
    lab.add()
    lab.time += 300
    another = lab.start()
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda c: c.poll(), [lab.crons, another]))
    assert len(lab.work) == 1 and len(lab.sent) == 1
    lab.time += 300
    assert lab.crons._claim(lab.time)
    assert "error" in lab.do("remove")
    lab.time += cron.CLAIM_TIMEOUT + 1
    lab.crons = lab.start()
    lab.crons.poll()
    assert lab.do("show")["state"] == "paused" and lab.do("show")["last"]["status"] == "uncertain"
    assert len(lab.work) == 1


def test_notice_retries_without_rerunning_or_exposing_data(lab):
    lab.accept = False
    lab.add()
    lab.time += 300
    lab.crons.poll()
    assert lab.do("show")["last"]["delivery"] == "pending"
    route, notice = lab.sent[-1]
    assert route == ROUTE and "Important private fact" not in notice and ROUTE.actor not in notice
    rid = cron.parse_request(notice)
    assert rid and not cron.parse_request("hello")
    lab.accept = True
    lab.crons = lab.start()
    lab.time += 32
    lab.crons.poll()
    assert lab.sent == [(ROUTE, notice)] * 2 and len(lab.work) == 1
    assert lab.do("show")["last"]["delivery"] == "accepted"
    assert lab.crons.prepare(rid, OTHER, "id") is None
    lab.paused = True
    assert not lab.crons.prepare(rid, ROUTE, "id")
    lab.paused = False
    assert "Important private fact" in lab.crons.prepare(rid, ROUTE, "id")
    assert lab.crons.guard("id")["action"] == "block" and not lab.crons.guard("other")
    assert not lab.crons.prepare(rid, ROUTE, "id")
    lab.crons.finish("id")
    assert not lab.crons.guard("id")


def test_permission_revocation_also_blocks_delivery(lab):
    lab.add()
    lab.add(name="second", schedule="every 15m")
    lab.time += 300
    lab.accept = False
    lab.crons.poll()
    lab.allowed = False
    lab.time += 600
    lab.crons.poll()
    assert len(lab.work) == 1 and len(lab.sent) == 1
    assert "error" in lab.do("list")
    lab.allowed = True
    assert lab.do("show", "second")["state"] == "paused"


def test_failures_pause_and_do_not_expose_exception_text(lab):
    lab.add()
    lab.error = RuntimeError("private diagnostic")
    for _ in range(4):
        lab.time += 300
        lab.crons.poll()
    assert len(lab.work) == 3
    assert lab.do("show")["state"] == "paused"
    assert "private diagnostic" not in json.dumps(lab.do("history"))
    lab.error = None
    lab.do("resume")
    lab.time += 300
    lab.crons.poll()
    assert lab.do("show")["last"]["status"] == "reported"


def test_history_bound_and_maintenance(lab):
    lab.add()
    for _ in range(cron.HISTORY + 6):
        lab.time += 300
        lab.crons.poll()
    assert len(lab.do("history")["history"]) == cron.HISTORY
    assert lab.crons.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == cron.HISTORY


def test_manual_request_due_at_same_time_fires_only_once(lab):
    lab.add(repeat=1)
    lab.do("run")
    lab.time += 300
    lab.crons.poll()
    assert len(lab.work) == 1
    assert lab.do("show")["state"] == "complete"
    assert lab.do("show")["last"]["trigger"] == "schedule"
    lab.paused = True
    assert "error" in lab.do("update", schedule="in 1h")
    assert lab.do("show")["state"] == "complete"


def test_one_time_replaces_a_limited_repeating_schedule(lab):
    lab.add(repeat=12)
    assert len(lab.do("update", schedule="in 1h")["upcoming"]) == 1
    lab.time += 3600
    lab.crons.poll()
    assert lab.do("show")["state"] == "complete" and len(lab.work) == 1


def test_stale_or_withdrawn_notification_cannot_wake_owner(lab):
    lab.add()
    lab.time += 300
    lab.crons.poll()
    rid = cron.parse_request(lab.sent[-1][1])
    lab.do("pause")
    lab.do("resume")
    assert not lab.crons.prepare(rid, ROUTE, "later")
    lab.time += 300
    lab.crons.poll()
    rid = cron.parse_request(lab.sent[-1][1])
    lab.time += cron.NOTICE_LIFETIME + 1
    assert not lab.crons.prepare(rid, ROUTE, "overdue")
    lab.crons.poll()
    rid = cron.parse_request(lab.sent[-1][1])
    lab.do("remove")
    assert not lab.crons.prepare(rid, ROUTE, "removed")


def test_stale_service_errors_and_uncertain_handoff(lab):
    lab.add()
    lab.error = ValueError("unexpected private service error")
    lab.time += 300
    lab.crons.poll()
    assert "private" not in json.dumps(lab.do("history"))
    lab.error = cron.JobError("Check the configured repositories.")
    lab.time += 300
    lab.crons.poll()
    assert "configured repositories" in lab.do("show")["last"]["detail"]
    lab.crons.execute = lambda *args: cron.Result("uncertain", "Check Kanban", "Check Kanban", "card-1")
    lab.time += 300
    lab.crons.poll()
    assert lab.do("show")["state"] == "paused"


def test_slow_handoff_does_not_dispatch_itself_in_a_loop(lab):
    def slow(*args):
        lab.work.append(args)
        lab.time += 660
        return cron.Result("quiet", "No changes")
    lab.crons.execute = slow
    lab.add()
    lab.time += 300
    lab.crons.poll()
    assert len(lab.work) == 1


def test_gateway_tick_does_not_wait_on_network_or_block_controls(lab):
    import threading
    entered, leave, returned = threading.Event(), threading.Event(), threading.Event()

    def slow(*args):
        entered.set()
        assert leave.wait(3)
        return cron.Result("reported", "Prepared", "Don't send after pause")
    def poll(*args):
        try:
            original(*args)
        finally:
            returned.set()
    lab.crons.execute = slow
    original, lab.crons.poll = lab.crons.poll, poll
    lab.add()
    lab.time += 300
    lab.crons.tick(lambda: False)
    try:
        assert entered.wait(2)
        lab.crons.tick(lambda: False)
        assert lab.do("show")["last"]["status"] == "running"
        assert lab.do("pause")["state"] == "paused"
        assert not returned.is_set()
    finally:
        leave.set()
    assert returned.wait(2)
    assert not lab.sent and len(lab.do("history")["history"]) == 1


def test_stop_withdraws_waiting_delivery_and_manual_jobs(lab):
    lab.add()
    lab.accept = False
    lab.time += 300
    lab.crons.poll()
    rid = cron.parse_request(lab.sent[-1][1])
    lab.do("run")
    lab.paused = True
    lab.time += 90
    lab.crons.discard_paused()
    lab.paused = False
    lab.accept = True
    lab.crons.poll()
    assert len(lab.sent) == len(lab.work) == 1
    assert not lab.crons.prepare(rid, ROUTE, "old")
    lab.time = NOW + 600
    lab.crons.poll()
    assert len(lab.sent) == len(lab.work) == 2


def test_slow_remote_checks_cannot_hold_up_a_reminder(lab):
    import threading
    fetching, release, sent, finished = (threading.Event() for _ in range(4))
    original = lab.crons.poll

    def execute(job, *args):
        if job["kind"] == "ci":
            fetching.set()
            assert release.wait(3)
            return cron.Result("quiet", "No findings")
        return cron.Result("reported", "Reminder ready", "Time for lunch")

    def poll(stopped, checks):
        try:
            original(stopped, checks)
        finally:
            if checks:
                finished.set()

    lab.crons.validate = lambda *args: None
    lab.crons.execute, lab.crons.poll = execute, poll
    lab.crons.deliver = lambda *args: sent.set() is None
    lab.add(name="watch", job={"kind": "ci"})
    lab.add(name="lunch", schedule="in 6m", job={"kind": "reminder", "message": "Time for lunch"})
    lab.time += 300
    lab.crons.tick(lambda: False)
    try:
        assert fetching.wait(2)
        lab.time += 60
        lab.crons.tick(lambda: False)
        assert sent.wait(2) and not finished.is_set()
    finally:
        release.set()
    assert finished.wait(2)
    assert lab.do("show", "watch")["last"]["status"] == "quiet"
    assert lab.do("show", "lunch")["state"] == "complete"
