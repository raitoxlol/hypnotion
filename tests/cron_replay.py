"""A workweek in seconds. Run with python -B tests/cron_replay.py from any source archive."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from conftest import hypnotion

cron = hypnotion.crons
chat = hypnotion.cron_chat


def replay(directory):
    route = cron.Route("sample", "+12025550101", "photon", "any;-;+12025550101")
    now = datetime.fromisoformat("2027-01-04T08:14:00+09:00").timestamp()  # Monday
    work = "Windows shortcut · regression check passed"
    outbox = []
    tasks = chat.Jobs(bot=None, engineering=None, data_dir=directory, brief=lambda owner: work)

    def open_schedule(db):
        return cron.Crons(db, clock=lambda: now, validate=tasks.validate, execute=tasks.execute,
                          authorized=lambda owner: owner == route, paused=lambda: False,
                          deliver=lambda owner, msg: outbox.append((owner, msg)) is None)

    def text(message):
        answer = chat.reply(schedule, chat.shortcut(message), route)
        print(f"  > {message}\n{answer}")
        return answer

    def check(day, expected):
        nonlocal now
        now = datetime.fromisoformat(f"2027-01-{day:02}T08:15:00+09:00").timestamp()
        schedule.poll()
        schedule.poll()
        last = schedule.command({"action": "show", "name": "morning"}, route)["last"]
        assert last["status"] == expected
        print(f"  {last['at']}   {expected}")
        if expected == "reported":
            owner, msg = outbox.pop()
            assert owner == route and work not in msg
            rid = cron.parse_request(msg)
            facts = schedule.prepare(rid, route, f"day-{day}")
            assert work in facts and schedule.guard(f"day-{day}")
            assert schedule.prepare(rid, route, "duplicate") is None
            schedule.finish(f"day-{day}")
            print(f"  {work}")
        assert not outbox

    path = directory / "crons.db"
    args = {"name": "morning", "schedule": "weekdays 08:15", "timezone": "Asia/Tokyo", "repeat": 3,
            "job": {"kind": "brief", "only_changes": True}}
    with closing(sqlite3.connect(path)) as db:
        schedule = open_schedule(db)
        dates = schedule.command(dict(args, action="preview"), route)["upcoming"]
        assert len(dates) == 3 and not schedule.command({"action": "list"}, route)["schedules"]
        print("  Preview    " + "  ".join(dates))
        assert schedule.command(dict(args, action="create"), route)["status"] == "created"
        text("crons")
        check(4, "reported")
        assert "2027-01-06" in text("cron skip morning")
    print("  Restart the simulated gateway. Wednesday's work hasn't changed.")
    with closing(sqlite3.connect(path)) as db:
        schedule = open_schedule(db)
        check(6, "quiet")
        work = "Windows shortcut · pull request ready for review"
        check(7, "reported")
        assert "complete" in text("crons")
        text("cron history morning")
        assert "Removed" in text("cron remove morning")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with Python assertions enabled.")
    print("Hypnotion · simulated clock and inbox · no live schedule")
    with TemporaryDirectory() as folder:
        replay(Path(folder))
