import json
import sqlite3

from conftest import hypnotion

core = hypnotion.core
res_mod = hypnotion.hypnotion
store = hypnotion.store

OWNER, MEMBER = "+12025550101", "+15550100002"
ROSTER = core.build_roster({"+1 (202) 555-0101": {"name": "Alex", "role": "owner"}, MEMBER: "member"})


class World:
    def __init__(self, actor=OWNER, platform="photon"):
        self.calls, self.wakes, self.statuses = [], [], {}
        self.env = {"HERMES_SESSION_PLATFORM": platform, "HERMES_SESSION_CHAT_ID": f"any;-;{actor}",
                    "HERMES_SESSION_ACTOR_ID": f"any;-;{actor}"}

        def call_tool(name, args):
            self.calls.append((name, args))
            if name == "kanban_create":
                return {"task_id": f"t_{len(self.calls):08x}"}
            if name == "kanban_show":
                return {"task": {"status": self.statuses.get(args["task_id"], "running")}}
            return {"ok": True}

        self.r = res_mod.Hypnotion(roster=ROSTER, platforms={"photon"}, assignee="worker",
                                  jobs=store.JobStore(sqlite3.connect(":memory:")), call_tool=call_tool,
                                  session_env=lambda k: self.env.get(k, ""),
                                  wake=lambda card, s: self.wakes.append((card, s["chat_id"])))


def test_background_starts_job_and_switches_to_wake():
    w = World()
    out = json.loads(w.r.background({"goal": "Fix the login redirect loop on safari", "details": "repo: web"}))
    name, args = w.calls[0]
    assert (name, args["assignee"], args["title"]) == ("kanban_create", "worker", "Fix the login redirect loop on safari")
    assert args["initial_status"] == "blocked"
    assert "repo: web" in args["body"] and "Wait for explicit approval" in args["body"]
    assert out == {"job": "t_00000001", "status": "started",
                   "note": "Say what is running in one line. The result comes back here. Omit the job ID."}
    assert w.wakes == [("t_00000001", f"any;-;{OWNER}")]


def test_member_job_carries_deploy_gate():
    w = World(actor=MEMBER)
    w.r.background({"goal": "ship pricing page"})
    assert "awaiting owner approval to deploy" in w.calls[0][1]["body"]


def test_stranger_cannot_start_jobs_on_hypnotion_platform():
    w = World(actor="+19990000000")
    assert "roster" in json.loads(w.r.background({"goal": "x"}))["error"]
    assert w.calls == []


def test_context_names_speaker_and_lists_open_jobs_only():
    w = World()
    w.r.background({"goal": "job one"})
    w.r.background({"goal": "job two"})
    w.statuses["t_00000001"] = "done"
    ctx = w.r.on_pre_llm_call(platform="photon")["context"]
    assert "Speaker: Alex, owner" in ctx and "SOUL.md decides" in ctx
    assert "job two" in ctx and "job one" not in ctx
    w.calls.clear()
    w.r.on_pre_llm_call(platform="photon")
    assert [a["task_id"] for n, a in w.calls if n == "kanban_show"] == ["t_00000002"]


def test_context_for_stranger_says_chat_only():
    w = World(actor="+19990000000")
    assert "chat only" in w.r.on_pre_llm_call(platform="photon")["context"]


def test_other_platforms_get_no_context():
    w = World(platform="telegram")
    assert w.r.on_pre_llm_call(platform="telegram") is None


def test_steer_comments_on_job():
    w = World()
    w.r.background({"goal": "Choose database"})
    w.calls.clear()
    assert json.loads(w.r.steer({"job": "t_00000001", "message": "use postgres"}))["status"] == "delivered"
    assert w.calls == [("kanban_comment", {"task_id": "t_00000001", "body": "Follow-up from Alex: use postgres"})]


def test_title_truncated_and_handles_normalized():
    assert len(core.title_from("x" * 200)) == core.TITLE_MAX
    assert core.normalize_handle("any;-;+1 (202) 555-0101") == OWNER


def test_job_outside_a_chat_starts_immediately():
    w = World(platform="")
    w.env.pop("HERMES_SESSION_CHAT_ID")
    w.r.background({"goal": "cli job"})
    assert "initial_status" not in w.calls[0][1] and w.wakes == []


def test_steer_only_reaches_the_originating_chat():
    w = World()
    job = json.loads(w.r.background({"goal": "Draft notes"}))["job"]
    w.calls.clear()
    w.env["HERMES_SESSION_THREAD_ID"] = "elsewhere"
    assert "error" in json.loads(w.r.steer({"job": job, "message": "change scope"}))
    w.env.pop("HERMES_SESSION_THREAD_ID")
    w.env["HERMES_SESSION_ACTOR_ID"] = "stranger"
    w.env["HERMES_SESSION_USER_ID"] = OWNER
    assert "error" in json.loads(w.r.steer({"job": job, "message": "change scope"}))
    assert not w.calls


def test_platform_and_actor_cannot_borrow_an_owner_identity():
    for w in [World(platform="telegram"), World(actor="user12025550101"), World(actor="")]:
        w.env["HERMES_SESSION_USER_ID"] = OWNER
        assert "error" in json.loads(w.r.background({"goal": "x"}))
        assert not w.calls


def test_finished_jobs_do_not_hide_the_older_running_job():
    w = World()
    for i in range(6):
        job_id = json.loads(w.r.background({"goal": f"Job {i}"}))["job"]
        if i:
            w.statuses[job_id] = "done"
    chat = w.r._chat_key(w.r._session())
    assert [job.title for job in w.r.open_jobs(chat)] == ["Job 0"]
    assert len(w.r.jobs.recent(chat)) == 5 and not w.r.jobs.recent("other")
    w.env["HERMES_SESSION_ACTOR_ID"] = "stranger"
    assert "Job 0" not in w.r.on_pre_llm_call()["context"]


def test_existing_job_db_upgrades_without_making_old_work_recent():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE jobs(card_id TEXT PRIMARY KEY,chat_key TEXT,title TEXT,status TEXT,created_at REAL)")
    db.execute("INSERT INTO jobs VALUES ('card','chat','Past work','done',1)")
    db.commit()
    jobs = store.JobStore(db)
    assert jobs.belongs_to("card", "chat") and not jobs.recent("chat")
    jobs.set_status("card", "done", 10)
    assert not jobs.recent("chat")


def test_timer_lookup_updates_only_the_original_chat_without_calling_chat_tools():
    world = World()
    chat = world.r._chat_key(world.r._session())
    world.r.jobs.add("card", chat, "Prepare slides")
    world.r.jobs.add("unrelated", "elsewhere", "Another owner's task")
    seen = []

    def lookup(card):
        seen.append(card)
        return {"status": "done"}

    assert not world.r.open_jobs(chat, lookup=lookup)
    assert not world.calls and seen == ["card"]
    assert [row.title for row in world.r.jobs.recent(chat)] == ["Prepare slides"]


def test_timer_lookup_does_not_present_stale_work_as_running():
    world = World()
    chat = world.r._chat_key(world.r._session())
    world.r.jobs.add("card", chat, "Prepare slides")

    def unavailable(card):
        raise OSError("Board offline")

    for lookup in (unavailable, lambda _: None):
        [task] = world.r.open_jobs(chat, lookup=lookup)
        assert task.status == "status unavailable"
    [restored] = world.r.open_jobs(chat, lookup=lambda _: {"status": "ready"})
    assert restored.status == "ready" and not world.calls
