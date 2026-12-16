"""Run the registered shortcuts with a local adapter, without an account or a model."""
import asyncio
import json
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from conftest import hypnotion

OWNER = "+12025550101"


@pytest.fixture
def gateway(tmp_path, monkeypatch, request):
    hooks, env, threads, tools, pollers = {}, {}, {}, {}, []
    cfg = {"assignee": "default", "roster": {OWNER: "owner", "+12025550102": "member"},
           "code_projects": {"team/web": {"project": "web-id", "base": "main"}}}
    if getattr(request, "param", None) == "alerts":
        cfg["t3_activity_db"] = str(tmp_path / "t3.sqlite")
        monkeypatch.setitem(sys.modules, "hermes_cli.config", SimpleNamespace(
            load_config_readonly=lambda: {"timezone": "Asia/Tokyo"}))
        monkeypatch.setitem(sys.modules, "hermes_constants", SimpleNamespace(get_hermes_home=lambda: tmp_path))
    ctx = SimpleNamespace(
        get_config=lambda key, default: cfg.get(key, default),
        register_hook=hooks.__setitem__, register_tool=lambda **kw: tools.update({kw["name"]: kw["handler"]}),
        has_plugin=lambda name: False, _gateway_injection_allowed=lambda: True,
    )
    monkeypatch.setitem(sys.modules, "gateway.session_context", SimpleNamespace(
        get_session_env=env.get, bound_session_key=lambda: env.get("HERMES_SESSION_KEY")))
    monkeypatch.setattr(hypnotion, "_t3_show", lambda path: threads.get)

    def data_dir(name):
        path = tmp_path / "plugin-data" / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    legacy = getattr(request, "param", None) == "upgrade"
    if legacy:
        (data_dir("resident") / "paused").write_text("STOP")
        with sqlite3.connect(data_dir("resident") / "data.db") as db:
            hypnotion.store.JobStore(db).add("old-card", "demo", "Prepared by v0.9")

    monkeypatch.setitem(sys.modules, "plugins.plugin_storage", SimpleNamespace(
        plugin_data_dir=data_dir,
        plugin_db=lambda name, file="data.db": sqlite3.connect(data_dir(name) / file, check_same_thread=False)))
    monkeypatch.setitem(sys.modules, "agent.memory_provider", SimpleNamespace(spawn_context_thread=None))
    monkeypatch.setattr(hypnotion, "_start_poller", lambda watch, path: pollers.append(watch))
    hypnotion.register(ctx)
    source = SimpleNamespace(platform="photon", user_id=OWNER, chat_id="any;-;" + OWNER)
    replies = asyncio.Queue()

    async def send(chat, text):
        await replies.put((chat, text))

    runner = SimpleNamespace(
        adapters={"photon": SimpleNamespace(send=send)},
        _is_user_authorized_for_source=lambda source: True,
        _session_key_for_source=lambda source: "agent:demo:photon:dm:" + source.chat_id,
    )

    def fire(text):
        event = SimpleNamespace(source=source, text=text, message_id=None)
        return hooks["pre_gateway_dispatch"](gateway=runner, event=event)

    path = data_dir("resident" if legacy else "hypnotion")
    return SimpleNamespace(fire=fire, runner=runner, src=source, replies=replies, pause=path / "paused",
                           hooks=hooks, env=env, threads=threads, tools=tools, watch=pollers[0], ctx=ctx)


@pytest.mark.parametrize("gateway", ["upgrade"], indirect=True)
def test_upgrade_keeps_stop_and_uses_one_profile_directory(gateway, tmp_path):
    legacy = gateway.pause.parent
    assert gateway.pause.exists() and gateway.watch.engineering
    assert json.loads((legacy / "intake.json").read_text())["label"] == "resident"
    assert (legacy / "t3.db").exists()
    assert not list((tmp_path / "plugin-data" / "hypnotion").iterdir())
    gateway.env.update(HERMES_SESSION_PLATFORM="photon", HERMES_SESSION_ACTOR_ID=OWNER,
                       HERMES_SESSION_CHAT_ID=gateway.src.chat_id,
                       HERMES_SESSION_KEY=gateway.runner._session_key_for_source(gateway.src))
    args = {"repo": "team/web", "goal": "Fix Safari login", "acceptance": "No redirect loop"}
    assert "paused" in json.loads(gateway.tools["hypnotion_code"](args))["error"]
    gateway.fire("RESUME")
    assert not gateway.pause.exists()
    assert json.loads(gateway.tools["hypnotion_code"](args))["status"] == "queued"
    with sqlite3.connect(legacy / "data.db") as db:
        assert hypnotion.store.JobStore(db).belongs_to("old-card", "demo")


def test_upgrade_blocks_both_load_orders(monkeypatch):
    config = {"plugins": {"enabled": ["resident", "hypnotion"]}}
    monkeypatch.setitem(sys.modules, "hermes_cli.config", SimpleNamespace(load_config_readonly=lambda: config))
    ctx = SimpleNamespace(has_plugin=lambda _: False)
    assert hypnotion._resident_enabled(ctx)
    config["plugins"]["disabled"] = ["resident"]
    assert not hypnotion._resident_enabled(ctx)
    ctx.has_plugin = lambda name: name == "resident"
    assert hypnotion._resident_enabled(ctx)


def test_upgrade_requires_the_roster_before_opening_existing_work(tmp_path, monkeypatch):
    root = tmp_path / "plugin-data"
    legacy = root / "resident"
    legacy.mkdir(parents=True)
    (legacy / "paused").write_text("STOP")
    monkeypatch.setitem(sys.modules, "gateway.session_context", SimpleNamespace(get_session_env=None))
    monkeypatch.setitem(sys.modules, "plugins.plugin_storage", SimpleNamespace(
        plugin_data_dir=lambda name: root / name, plugin_db=None))
    monkeypatch.setitem(sys.modules, "hermes_cli.config", SimpleNamespace(load_config_readonly=lambda: {}))
    ctx = SimpleNamespace(get_config=lambda key, default: default)
    with pytest.raises(RuntimeError, match="roster"):
        hypnotion.register(ctx)
    assert (legacy / "paused").read_text() == "STOP"
    assert not (legacy / "intake.json").exists()


def test_registered_tools_match_the_install_manifest(gateway):
    import yaml
    from conftest import ROOT

    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert manifest["name"] == "hypnotion"
    assert set(gateway.tools) == set(manifest["provides_tools"])
    assert set(gateway.hooks) == set(manifest["provides_hooks"])
    assert json.loads((gateway.pause.parent / "intake.json").read_text())["label"] == "hypnotion"


def test_external_work_is_opt_in(gateway):
    assert gateway.watch.attention is None
    assert gateway.fire("what needs me?") is None


@pytest.mark.parametrize("gateway", ["alerts"], indirect=True)
def test_private_attention_commands_and_follow_up(gateway):
    async def scenario():
        watch = gateway.watch
        alerts = watch.attention
        now = [10000]
        rows, sent, excluded = [], [], []
        alerts.wake = lambda text: sent.append(text) or True
        alerts.clock = lambda: now[0]
        alerts.read = lambda path, at, exclude: excluded.append(exclude) or rows
        watch.poll_attention()
        tid = "11111111-2222-3333-4444-555555555555"
        rows.append(hypnotion.attention.Signal(tid, "q1", tid, "question", "Checkout", now[0]))
        now[0] += 15
        watch.poll_attention()
        assert len(sent) == 1 and "Checkout" not in sent[0] and tid not in sent[0]
        assert gateway.replies.empty()
        src = gateway.src
        src.chat_type = "group"
        assert gateway.fire("mute T3") is None
        assert gateway.fire("only tell me when T3 needs me") is None
        src.chat_type = "dm"
        src.user_id = "+12025550102"
        assert gateway.fire("what needs me?") is None
        assert gateway.fire("T3 blockers only") is None
        src.user_id = OWNER

        async def ask(question):
            assert gateway.fire(question)["action"] == "skip"
            chat, text = await asyncio.wait_for(gateway.replies.get(), 2)
            assert chat == src.chat_id and tid not in text
            return text

        gateway.env.update(HERMES_SESSION_ACTOR_ID=OWNER, HERMES_SESSION_PLATFORM="photon",
                           HERMES_SESSION_CHAT_TYPE="dm", HERMES_SESSION_CHAT_ID=src.chat_id,
                           HERMES_SESSION_KEY=gateway.runner._session_key_for_source(src))
        private = gateway.hooks["pre_llm_call"](user_message=sent[0], turn_id="auto")["context"]
        assert "Checkout" in private and "hypnotion_code" not in private and tid not in private
        assert gateway.hooks["pre_tool_call"](turn_id="auto", tool_name="send_message")["action"] == "block"
        assert gateway.hooks["pre_tool_call"](turn_id="human", tool_name="terminal") is None
        assert not alerts.context("what happened?")
        gateway.hooks["post_llm_call"](turn_id="auto", assistant_response="Which checkout flow should I test?")
        assert gateway.hooks["pre_tool_call"](turn_id="auto", tool_name="terminal") is None
        for words in ("What needs me?", "what’s running?", "What did I miss?", "How's T3?"):
            assert gateway.fire(words) is None
            assert "Checkout" in gateway.hooks["pre_llm_call"](user_message=words)["context"]
            assert gateway.replies.empty()
        assert "Checkout" in await ask("T3 status")
        assert "blockers" not in await ask("T3 status")
        assert "only" in await ask("only tell me when T3 needs me")
        assert "blockers" in await ask("T3 status")
        assert "completions" in await ask("tell me when T3 finishes too")
        assert gateway.fire("STOP") is None
        assert "PAUSED" in gateway.hooks["pre_llm_call"](user_message="What needs me?")["context"]
        assert gateway.hooks["pre_llm_call"](user_message=sent[0], turn_id="paused")["action"] == "block"
        assert gateway.fire("RESUME") is None
        assert tid in gateway.hooks["pre_llm_call"](user_message="what happened?")["context"]
        assert tid in gateway.hooks["pre_llm_call"](user_message="What did it do?")["context"]
        gateway.env["HERMES_SESSION_CHAT_TYPE"] = "group"
        assert gateway.hooks["pre_llm_call"](user_message=sent[0], turn_id="other") == {
            "action": "block", "message": "[SILENT]"}
        assert tid not in gateway.hooks["pre_llm_call"](user_message="what happened?")["context"]
        assert tid not in gateway.hooks["pre_llm_call"](user_message="What did it do?")["context"]
        assert "quiet" in await ask("mute t3")
        assert "muted" in await ask("t3 status")
        assert "again" in await ask("unmute T3")
        gateway.threads[tid] = {"thread": {"activeRunId": "test"}}
        watch.track("t3_thread_launch", {}, {"threadId": tid}, "source-chat")
        watch.poll_attention()
        assert tid in excluded[-1]

    asyncio.run(scenario())


def test_status_replies_without_a_turn(gateway):
    async def run():
        assert gateway.fire("status")["action"] == "skip"
        assert await asyncio.wait_for(gateway.replies.get(), 2) == (gateway.src.chat_id, "Nothing running.")

    asyncio.run(run())


@pytest.mark.parametrize("gateway", ["alerts"], indirect=True)
def test_conversational_batch_question_goes_to_the_agent_only_for_an_existing_batch(gateway):
    gateway.src.chat_type = "dm"
    gateway.env.update(HERMES_SESSION_ACTOR_ID=OWNER, HERMES_SESSION_PLATFORM="photon",
                       HERMES_SESSION_CHAT_TYPE="dm", HERMES_SESSION_CHAT_ID=gateway.src.chat_id,
                       HERMES_SESSION_KEY=gateway.runner._session_key_for_source(gateway.src))
    context = lambda: gateway.hooks["pre_llm_call"](user_message="What’s ready?")["context"]
    assert "No active or recent" not in context() and gateway.fire("What’s ready?") is None
    args = {"changes": [{"repo": "team/web", "goal": goal, "acceptance": "Tests pass"}
                        for goal in ("Add retries", "Create a receipt")]}
    assert json.loads(gateway.tools["hypnotion_batch"](args))["status"] == "queued"

    async def run():
        assert gateway.fire("What’s ready?") is None
        assert "0 of 2 finished" in context() and gateway.replies.empty()
        assert gateway.fire("batch status")["action"] == "skip"
        _, text = await asyncio.wait_for(gateway.replies.get(), 2)
        assert "0 of 2 finished" in text

    asyncio.run(run())


def test_shortcuts_require_gateway_authorization_and_the_actual_sender(gateway):
    gateway.runner._is_user_authorized_for_source = lambda src: False
    gateway.fire("STOP")
    assert not gateway.pause.exists()
    gateway.runner._is_user_authorized_for_source = lambda src: True
    gateway.src.user_id = "unknown"
    gateway.fire("STOP")
    assert not gateway.pause.exists()
    gateway.src.user_id = OWNER
    gateway.src.platform = "elsewhere"
    gateway.fire("STOP")
    assert not gateway.pause.exists()
    gateway.src.platform = "photon"
    gateway.fire("STOP")
    assert gateway.pause.exists()
    gateway.fire("RESUME")
    assert not gateway.pause.exists()


def test_bubbles_shortcut_requires_the_companion_plugin(gateway):
    assert gateway.fire("bubbles off") is None


def test_catch_up_runs_without_a_model_and_shows_paused_state(gateway):
    async def run():
        assert gateway.fire("catch up on the launch") is None
        gateway.fire("STOP")
        assert gateway.fire("What did I miss?")["action"] == "skip"
        _, message = await asyncio.wait_for(gateway.replies.get(), 2)
        assert message == "New work paused.\nNothing running or new in the last 24 hours."
        gateway.fire("RESUME")
        assert gateway.fire("catch up")["action"] == "skip"
        _, message = await asyncio.wait_for(gateway.replies.get(), 2)
        assert not message.startswith("New work paused.")

    asyncio.run(run())


def test_follow_up_context_remembers_the_correct_coding_thread(gateway):
    tid = "11111111-2222-3333-4444-555555555555"
    gateway.env.update(HERMES_SESSION_PLATFORM="photon", HERMES_SESSION_ACTOR_ID=OWNER,
                       HERMES_SESSION_CHAT_ID=gateway.src.chat_id,
                       HERMES_SESSION_KEY=gateway.runner._session_key_for_source(gateway.src))
    gateway.threads[tid] = {"thread": {"activeRunId": "run", "title": "Fix startup crash"}}
    gateway.hooks["post_tool_call"](tool_name="t3_thread_launch", result={"threadId": tid})
    context = gateway.hooks["pre_llm_call"]()["context"]
    assert "Fix startup crash" in context and tid in context
    gateway.env["HERMES_SESSION_KEY"] += ":another-topic"
    assert tid not in gateway.hooks["pre_llm_call"]()["context"]
    gateway.fire("STOP")
    assert tid not in gateway.hooks["pre_llm_call"]()["context"]


def test_registered_code_tool_queues_only_from_owner_session(gateway):
    args = {"repo": "team/web", "goal": "Fix Safari login", "acceptance": "No redirect loop"}
    code = gateway.tools["hypnotion_code"]
    gateway.env.update(HERMES_SESSION_PLATFORM="photon", HERMES_SESSION_ACTOR_ID=OWNER,
                       HERMES_SESSION_CHAT_ID=gateway.src.chat_id)
    assert "error" in json.loads(code(args))
    gateway.env.update(HERMES_SESSION_KEY=gateway.runner._session_key_for_source(gateway.src),
                       HERMES_SESSION_ACTOR_ID="+12025550102")
    assert "error" in json.loads(code(args))
    assert "team/web" not in gateway.hooks["pre_llm_call"]()["context"]
    gateway.env.update(HERMES_SESSION_ACTOR_ID=OWNER)
    assert "error" in json.loads(code(dict(args, pr=True)))
    assert json.loads(code(args))["status"] == "queued"
    context = gateway.hooks["pre_llm_call"]()["context"]
    assert "local only" in context and "Already queued" in context

    async def run():
        assert gateway.fire("status")["action"] == "skip"
        _, msg = await asyncio.wait_for(gateway.replies.get(), 2)
        assert msg == "• team/web · Fix Safari login: queued"

    asyncio.run(run())


def test_proof_is_an_exact_authorized_shortcut(gateway):
    async def run():
        assert gateway.fire("proof of concept") is None
        gateway.runner._is_user_authorized_for_source = lambda src: False
        assert gateway.fire("proof") is None
        gateway.runner._is_user_authorized_for_source = lambda src: True
        assert gateway.fire("Proof?")["action"] == "skip"
        _, text = await asyncio.wait_for(gateway.replies.get(), 2)
        assert "No factory results" in text

    asyncio.run(run())


def test_batch_tool_and_natural_shortcut_stay_in_the_right_chat(gateway):
    args = {"changes": [
        {"repo": "team/web", "goal": "Fix Safari", "acceptance": "No redirect loop"},
        {"repo": "team/web", "goal": "Fix CSV", "acceptance": "Preserve quoting"},
    ]}
    submit = gateway.tools["hypnotion_batch"]
    gateway.env.update(HERMES_SESSION_PLATFORM="photon", HERMES_SESSION_ACTOR_ID="+12025550102",
                       HERMES_SESSION_CHAT_ID=gateway.src.chat_id,
                       HERMES_SESSION_KEY=gateway.runner._session_key_for_source(gateway.src))
    assert "error" in json.loads(submit(args))
    assert gateway.fire("What's ready?") is None
    gateway.env["HERMES_SESSION_ACTOR_ID"] = OWNER
    assert "hypnotion_batch" in gateway.hooks["pre_llm_call"]()["context"]
    assert json.loads(submit(args))["status"] == "queued"

    async def run():
        assert gateway.fire("What's ready for tonight?") is None
        gateway.runner._is_user_authorized_for_source = lambda src: False
        assert gateway.fire("What's ready?") is None
        gateway.runner._is_user_authorized_for_source = lambda src: True
        assert gateway.fire("What’s ready?")["action"] == "skip"
        _, text = await asyncio.wait_for(gateway.replies.get(), 2)
        assert text.splitlines() == ["0 of 2 finished in team/web",
                                    "1. Fix Safari · queued", "2. Fix CSV · queued"]
        gateway.src.chat_id = "other-chat"
        assert gateway.fire("What's ready?") is None

    asyncio.run(run())


@pytest.fixture
def scheduled(gateway):
    gateway.src.chat_type = "dm"
    gateway.key = gateway.runner._session_key_for_source(gateway.src)
    gateway.env.update(HERMES_SESSION_PLATFORM="photon", HERMES_SESSION_ACTOR_ID=OWNER,
                       HERMES_SESSION_CHAT_TYPE="dm", HERMES_SESSION_CHAT_ID=gateway.src.chat_id,
                       HERMES_SESSION_KEY=gateway.key)
    gateway.now, gateway.sent = 1800000000, []
    gateway.watch.crons.clock = lambda: gateway.now
    gateway.ctx.inject_message = lambda msg, session_key: gateway.sent.append((session_key, msg)) is None

    def call(action, **fields):
        return json.loads(gateway.tools["hypnotion_cron"](dict(action=action, **fields)))

    def advance(seconds=60):
        gateway.now += seconds
        gateway.watch.crons.poll()

    gateway.call, gateway.advance = call, advance
    return gateway


def test_schedule_visibility_and_access(scheduled):
    gw = scheduled
    args = dict(name="mail", schedule="every 1m", job={"kind": "reminder", "message": "open mail"})
    assert "hypnotion_cron" in gw.hooks["pre_llm_call"]()["context"]
    for key, value in [("CHAT_TYPE", "group"), ("CHAT_ID", "any;-;+12025550102"), ("KEY", ""),
                       ("ACTOR_ID", ""), ("ACTOR_ID", "+12025550102"), ("PLATFORM", "unconfigured")]:
        name = "HERMES_SESSION_" + key
        saved, gw.env[name] = gw.env[name], value
        assert "error" in gw.call("create", **args)
        assert "hypnotion_cron" not in (gw.hooks["pre_llm_call"]() or {}).get("context", "")
        gw.env[name] = saved
    for attr, result in [("turn_origin", "kanban"), ("cron_delivery_platforms", ()),
                         ("webhook_delivery_platforms", ("photon",)), ("in_delegated_child", True)]:
        setattr(gw.ctx, attr, lambda result=result: result)
        assert "error" in gw.call("create", **args)
        delattr(gw.ctx, attr)
    assert gw.call("create", **args)["status"] == "created"
    gw.ctx._gateway_injection_allowed = lambda: False
    gw.advance()
    assert not gw.sent and "error" in gw.call("list")
    gw.ctx._gateway_injection_allowed = lambda: True
    assert gw.call("show", name="mail")["state"] == "paused"


def test_schedule_shortcuts_stop_and_read_only_reports(scheduled):
    gw = scheduled

    async def message(text):
        assert gw.fire(text)["action"] == "skip"
        chat, reply = await asyncio.wait_for(gw.replies.get(), 2)
        assert chat == gw.src.chat_id
        return reply

    async def scenario():
        assert "Weekdays" in await message("cron help")
        assert "No schedules" in await message("Crons")
        assert gw.fire("show me my crons") is None
        made = gw.call("create", name="send mail", schedule="every 1m", timezone="Asia/Tokyo",
                       repeat=4, job={"kind": "reminder", "message": "Read the draft"})
        assert made["status"] == "created"
        assert "send mail" in await message("crons")
        show = await message("cron show SEND mail")
        assert "Asia/Tokyo" in show and "Read the draft" in show and "0/4" in show
        gw.runner._is_user_authorized_for_source = lambda src: False
        assert gw.fire("cron remove send mail") is None
        gw.runner._is_user_authorized_for_source = lambda src: True
        gw.src.chat_type = "group"
        assert "Read the draft" not in await message("cron show send mail")
        gw.src.chat_type = "dm"
        assert "Skipped" in await message("cron skip send mail")
        assert "paused" in await message("cron pause send mail")
        assert "next" in await message("cron resume send mail")
        assert "pending" in await message("cron run send mail")
        gw.fire("STOP")
        gw.advance(300)
        assert "STOP" in await message("crons")
        assert "hypnotion_cron" not in gw.hooks["pre_llm_call"]()["context"]
        gw.fire("RESUME")
        gw.advance(0)
        assert not gw.sent and "Profile paused" in await message("cron history send mail")
        gw.advance()
        [(key, notice)] = gw.sent
        assert key == gw.key and "Read the draft" not in notice
        hook = gw.hooks["pre_llm_call"]
        gw.env["HERMES_SESSION_KEY"] = "wrong"
        assert hook(user_message=notice, turn_id="stranger")["action"] == "block"
        gw.env["HERMES_SESSION_KEY"] = gw.key
        assert "Read the draft" in hook(user_message=notice, turn_id="scheduled")["context"]
        assert gw.hooks["pre_tool_call"](turn_id="scheduled", tool_name="hypnotion_cron")["action"] == "block"
        assert gw.hooks["pre_tool_call"](turn_id="owner", tool_name="hypnotion_cron") is None
        gw.hooks["post_llm_call"](turn_id="scheduled")
        assert gw.hooks["pre_tool_call"](turn_id="scheduled") is None
        assert hook(user_message=notice, turn_id="again")["action"] == "block"
        assert "reported" in await message("cron history send mail")
        assert "Removed" in await message("cron remove send mail")
        assert "No schedules" in await message("crons")

    asyncio.run(scenario())


def test_scheduled_work_brief_is_fresh_and_quiet_when_unchanged(scheduled):
    gw = scheduled
    gw.call("create", name="morning", schedule="every 1m", job={"kind": "brief", "only_changes": True})
    gw.advance()
    assert not gw.sent and gw.call("show", name="morning")["last"]["status"] == "quiet"
    request = {"repo": "team/web", "goal": "Test Safari", "acceptance": "Loads on iPhone"}
    assert json.loads(gw.tools["hypnotion_code"](request))["status"] == "queued"
    gw.advance()
    [(key, notice)] = gw.sent
    assert key == gw.key
    assert "Test Safari" in gw.hooks["pre_llm_call"](user_message=notice, turn_id="brief")["context"]
    gw.advance()
    assert len(gw.sent) == 1


def test_scheduled_code_uses_the_same_admission_checks_and_prevents_overlap(scheduled):
    gw = scheduled
    first = {"repo": "team/web", "goal": "Check Safari", "acceptance": "Loads on iPhone"}
    second = dict(first, goal="Update CSV docs")
    third = dict(first, goal="Fix team invites")
    for job in [dict(first, kind="code", pr=True), dict(first, kind="code", repo="other/web"),
                dict(first, kind="code", deploy=True), {"kind": "batch", "changes": [first, first]},
                {"kind": "batch", "changes": [first]}, {"kind": "batch", "changes": [first, dict(second, pr=True)]},
                {"kind": "ci"}, {"kind": "issues"}, {"kind": "brief", "only_changes": "yes"},
                {"kind": "reminder", "message": ""}, {"kind": "background", "goal": " "},
                {"kind": "background", "goal": "test", "details": 1}]:
        assert "error" in gw.call("create", name="invalid", schedule="every 1m", job=job)
    assert not gw.call("list")["schedules"]
    for name, job in [("single", dict(first, kind="code")), ("pair", {"kind": "batch", "changes": [second, third]})]:
        assert gw.call("create", name=name, schedule="every 1m", job=job)["status"] == "created"
    assert gw.watch.queued(gw.key) == []
    gw.advance()
    assert len(gw.watch.queued(gw.key)) == 3
    rows = gw.watch._conn.execute("SELECT build,batch_id FROM t3_jobs ORDER BY rowid").fetchall()
    assert all(json.loads(build)["pr"] is False for build, _ in rows)
    assert rows[0][1] is None and rows[1][1] == rows[2][1] and rows[2][1]
    gw.advance()
    assert len(gw.watch.queued(gw.key)) == 3
    assert all(item["last"]["status"] == "skipped" for item in gw.call("list")["schedules"])
    gw.watch.engineering.projects.clear()
    gw.advance()
    assert all(item["last"]["status"] == "failed" for item in gw.call("list")["schedules"])
    assert len(gw.watch.queued(gw.key)) == 3
