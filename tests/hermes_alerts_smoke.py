"""Run in a Hermes Python environment. Real gateway and agent, in-memory model and Photon.

The fixture has its own profile, conversation and identity. No network, account or live
gateway is needed. This standalone check exercises Hermes internals outside the unit suite.
"""
import asyncio
from contextlib import ExitStack, chdir
from inspect import getclosurevars
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
OWNER = "+12025550101"
CHAT = "any;-;" + OWNER
THREAD = "11111111-2222-3333-4444-555555555555"
RUN = f"run:thread:{THREAD}:ordinal:5"
PR = "https://github.com/org/demo/pull/42"
ANSWERS = ["I’ll keep an eye on it.", "The checkout retries passed.", "[SILENT]",
           "The worker tested the retry.", "Nothing needs you.", "[SILENT]",
           "I’ll remind you in 20 minutes.", "Check the Windows build."]


def fixture(home, profile):
    (profile / "plugins").mkdir(parents=True)
    (profile / "plugins/hypnotion").symlink_to(ROOT, target_is_directory=True)
    settings = {"platforms": ["photon"], "roster": {OWNER: "owner"},
                "t3_activity_db": str(home / "activity.db"), "t3_alert_details": True}
    entry = {"settings": settings, "allow_gateway_injection": True}
    plugins = {"enabled": ["hypnotion"], "isolation": "in_process", "entries": {"hypnotion": entry}}
    model = {"provider": "custom", "default": "fixture-chat", "api_key": "fixture",
             "base_url": "https://fixture.invalid/v1", "context_length": 65536}
    cfg = {"plugins": plugins, "platform_toolsets": {"photon": ["hypnotion", "file"]}, "model": model, "auxiliary": {"title_generation": {"enabled": False}},
           "memory": {"memory_enabled": False, "user_profile_enabled": False},
           "display": {"tool_progress": "off", "interim_assistant_messages": False},
           "agent": {"max_turns": 3}, "streaming": {"enabled": False}}
    (profile / "config.yaml").write_text(json.dumps(cfg))
    (profile / "SOUL.md").write_text("Your identity marker is morning-star-234.")
    (profile / ".env").write_text(f"PHOTON_ALLOWED_USERS={OWNER}\nPHOTON_HOME_CHANNEL={OWNER}\n")
    (profile / "profile.yaml").write_text("name: demo\n")
    (home / "config.yaml").write_text("{}")
    (home / "active_profile").write_text("demo\n")
    with sqlite3.connect(home / "activity.db") as db:
        db.execute("""CREATE TABLE orchestration_v2_projection_messages(
            thread_id,run_id,role,streaming,created_at,payload_json)""")
        db.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?,?,'assistant',0,1,?)",
                   (THREAD, RUN, json.dumps({"text": "Both checkout retries passed.\nPrivate logs."})))
    db.close()


def run(temp, scope):
    home = Path(temp) / ".hermes"
    profile = home / "profiles/demo"
    fixture(home, profile)
    scope.enter_context(chdir(temp))
    scope.enter_context(patch.dict(os.environ, HOME=temp, HERMES_HOME=str(home), HERMES_PROFILE="demo"))

    def offline(*args, **kwargs):
        raise AssertionError("External transport attempted")

    scope.enter_context(patch.object(socket.socket, "connect", offline))
    scope.enter_context(patch.object(socket.socket, "connect_ex", offline))
    from agent.runtime_scope import bind_state, scope_for_profile
    from agent.secret_scope import set_multiplex_active
    import gateway.run as gateway_run
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platforms.base import BasePlatformAdapter, MessageEvent, MessageType, SendResult
    from gateway.session_context import get_session_env
    from hermes_cli.plugins import get_plugin_manager
    from hermes_constants import get_hermes_home
    from tools.registry import registry

    set_multiplex_active(True)
    homes = {"default": home, "demo": profile}
    scope.enter_context(patch.object(gateway_run, "_hermes_home", home))
    scope.enter_context(patch("hermes_cli.profiles.profiles_to_serve", return_value=list(homes.items())))
    scope.enter_context(patch("hermes_cli.profiles.get_profile_dir", side_effect=lambda name: homes[name]))
    scope.enter_context(patch("hermes_cli.profiles.profile_exists", side_effect=lambda name: name in homes))
    direct = scope.enter_context(patch("gateway.outbound.send.send_message_tool", side_effect=offline))
    with bind_state(scope_for_profile(profile), hydrate_secrets=False, terminal=False):
        assert get_hermes_home() == profile
        manager = get_plugin_manager()
        manager.discover_and_load()
        scope.callback(manager.unload)
        assert manager._plugins["hypnotion"].enabled
        handler = registry.get_entry("hypnotion_code", scope=manager.scope_key).handler
        watch = getclosurevars(handler).nonlocals["watch"]
        alerts = watch.attention
        assert alerts and alerts.owner == OWNER and alerts.details
        module = sys.modules[alerts.__class__.__module__]
        assert Path(module.__file__).resolve().parent == ROOT

    platform = Platform("photon")
    gateway = gateway_run.GatewayRunner(GatewayConfig(multiplex_profiles=True, sessions_dir=home / "sessions"))

    class Recorder(BasePlatformAdapter):
        def __init__(self):
            super().__init__(PlatformConfig(enabled=True, token="fixture"), platform)
            self.sent = []
            self._running = True
            self.gateway_runner = gateway

        async def connect(self, *, is_reconnect=False):
            return True

        async def disconnect(self):
            self._mark_disconnected()

        async def send(self, chat_id, content, reply_to=None, metadata=None):
            self.sent.append((chat_id, content, get_hermes_home()))
            return SendResult(success=True, message_id=str(len(self.sent)))

        async def send_typing(self, chat_id, metadata=None):
            pass

        async def get_chat_info(self, chat_id):
            return {"id": chat_id, "type": "dm"}

    other, photon = Recorder(), Recorder()
    gateway.adapters = {platform: other}
    gateway._profile_adapters = {"demo": {platform: photon}}
    photon.set_owner_profile("demo")
    photon.set_message_handler(gateway._make_profile_message_handler("demo"))
    other.set_message_handler(gateway._handle_message)
    now, signals = [int(time.time())], []
    alerts.clock = watch.crons.clock = lambda: now[0]
    alerts.read = lambda path, at, exclude: [s for s in signals if s.thread not in exclude]
    turns, requests, results = [], [], []
    original = gateway._run_agent_inner

    async def record_turn(message, context_prompt, history, source, session_id, **kwargs):
        assert get_hermes_home() == profile and get_session_env("HERMES_SESSION_ACTOR_ID") == OWNER
        turns.append((session_id, message))
        result = await original(message, context_prompt, history, source, session_id, **kwargs)
        results.append(result)
        return result

    gateway._run_agent_inner = record_turn

    def provider(client, request, **kwargs):
        assert request.url.host == "fixture.invalid" and request.url.path.endswith("/chat/completions")
        data = json.loads(request.content)
        wire = json.dumps(data["messages"], ensure_ascii=False)
        last = json.dumps(data["messages"][-1], ensure_ascii=False)
        assert "morning-star-234" in wire and "Private logs" not in wire
        turn = len(turns) - 1
        # Make the model try one harmless read. The real tool executor must reject it.
        attempt = turn in (1, 6, 7) and turn not in requests
        requests.append(turn)
        if attempt:
            if turn == 6:
                # Hermes can advertise plugin tools through deferred discovery.
                assert {"hypnotion_cron", "tool_search"} & {t["function"]["name"] for t in data["tools"]}
                call = {"name": "hypnotion_cron", "arguments": json.dumps({
                    "action": "create", "name": "check build", "schedule": "in 20m",
                    "job": {"kind": "reminder", "message": "Check the Windows build."}})}
            else:
                if turn == 1:
                    assert ANSWERS[0] in wire and "Both checkout retries passed." in last
                else:
                    assert "Check the Windows build." in last and "Read-only scheduled report" in last
                call = {"name": "read_file", "arguments": json.dumps({"path": str(home / "fixture.txt")})}
            msg = {"role": "assistant", "content": None,
                   "tool_calls": [{"id": f"call_{turn}", "type": "function", "function": call}]}
        else:
            if turn == 1:
                assert "This notification is read-only" in last
            if turn == 3:
                assert RUN in last and "PR #42" not in last
            if turn == 4:
                assert "Nothing in T3" in last
            if turn == 6:
                assert "created" in last and "check build" in last
            if turn == 7:
                assert "Scheduled notifications are read-only" in last
            if turn >= 8:
                match = [name for name in ("Review the brief.", "Review the draft.") if name in last]
                assert len(match) == 1 and "Read-only scheduled report" in last
                answer = match[0]
            else:
                answer = ANSWERS[turn]
            msg = {"role": "assistant", "content": answer}
        finish = "tool_calls" if attempt else "stop"
        base = {"id": "chatcmpl-fixture", "model": "fixture-chat", "created": int(time.time())}
        if data.get("stream"):
            if attempt:
                msg["tool_calls"][0]["index"] = 0
            chunks = [dict(base, object="chat.completion.chunk",
                           choices=[{"index": 0, "delta": delta, "finish_reason": reason}])
                      for delta, reason in ((msg, None), ({}, finish))]
            body = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
            return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"}, request=request)
        result = dict(base, object="chat.completion", choices=[{"index": 0, "message": msg, "finish_reason": finish}],
                      usage={"prompt_tokens": 90, "completion_tokens": 15, "total_tokens": 105})
        return httpx.Response(200, json=result, request=request)

    scope.enter_context(patch.object(httpx.Client, "send", provider))

    async def settle():
        async with asyncio.timeout(30):
            while gateway._background_tasks or photon._session_tasks or photon._active_sessions:
                await asyncio.sleep(.01)

    async def text(body):
        src = photon.build_source(chat_id=CHAT, chat_type="dm", user_id=OWNER)
        async with gateway_run._async_profile_runtime_scope(profile):
            await photon.handle_message(MessageEvent(text=body, message_type=MessageType.TEXT, source=src))
        await settle()

    async def poll(seconds):
        now[0] += seconds
        await asyncio.to_thread(watch.poll_attention)
        await asyncio.sleep(.01)  # Let the thread-safe injection reach the event loop.
        await settle()

    async def scenario():
        gateway._gateway_loop = asyncio.get_running_loop()
        gateway._running = True
        gateway._install_plugin_message_injector()
        try:
            await text("Keep me posted")
            await poll(0)
            signals.append(module.Signal(THREAD, RUN, THREAD, "done", "Retry checkout", now[0]))
            await poll(15)
            await poll(90)
            assert len(turns) == 2 and "checkout" not in turns[1][1] and THREAD not in turns[1][1]
            assert photon.sent == [(CHAT, ANSWERS[i], profile) for i in (0, 1)]
            await poll(180)
            assert len(turns) == 2
            signals.append(module.Signal(PR, "green", THREAD, "green", "demo #42", now[0], PR))
            await poll(15)
            await poll(90)
            assert len(turns) == 3 and len(photon.sent) == 2
            await text("What did it do?")
            await text("What needs me?")
            await poll(180)
            # Resolve the pending question between selection and gateway processing.
            send = alerts.wake

            def resolve_first(text):
                signals.pop()
                return send(text)

            alerts.wake = resolve_first
            signals.append(module.Signal("question-id", "q1", "question-id", "question", "Outdated", now[0]))
            await poll(15)
            assert len(results) == 6 and all(not r.get("failed") for r in results)
            assert results[-1]["api_calls"] == 0 and results[-1]["final_response"] == "[SILENT]"
            assert requests == [0, 1, 1, 2, 3, 4]
            assert photon.sent == [(CHAT, ANSWERS[i], profile) for i in (0, 1, 3, 4)]
            assert len({tid for tid, _ in turns}) == 1 and not other.sent and not direct.called
            print("One owner session, agent identity, prior chat, filtered result, blocked tool, silent PR, "
                  "follow-up and pre-inference cancellation passed.")
            await text("In twenty minutes remind me to check the Windows build.")
            assert photon.sent[-1] == (CHAT, ANSWERS[6], profile), photon.sent
            await text("crons")
            await asyncio.sleep(.1)
            assert "check build" in photon.sent[-1][1] and len(turns) == 7, photon.sent
            now[0] += 1200
            await asyncio.to_thread(watch.crons.poll)
            await asyncio.sleep(.05)
            await settle()
            assert photon.sent[-1] == (CHAT, ANSWERS[7], profile), photon.sent
            assert len(turns) == 8 and "Windows" not in turns[-1][1]
            assert requests[-4:] == [6, 6, 7, 7] and len({tid for tid, _ in turns}) == 1
            assert not other.sent and not direct.called
            print("Real owner tool, schedule list without inference, read-only scheduled text in same profile passed.")

            # Two simultaneous reports must reach the owner as separate, single-use facts.
            cron = watch.crons
            route = sys.modules[cron.__class__.__module__].Route.decode(
                cron.db.execute("SELECT route FROM schedules").fetchone()[0])
            reminders = {"brief": "Review the brief.", "draft": "Review the draft."}
            for name, message in reminders.items():
                made = cron.command({"action": "create", "name": name, "schedule": "in 1m",
                                     "job": {"kind": "reminder", "message": message}}, route)
                assert made["status"] == "created"
            now[0] += 60
            await asyncio.to_thread(cron.poll)
            await asyncio.sleep(.05)
            await settle()
            assert len(turns) == 10 and len({tid for tid, _ in turns}) == 1, (len(turns), requests)
            assert set(photon.sent[-2:]) == {(CHAT, msg, profile) for msg in reminders.values()}
            assert not other.sent and not direct.called
            print("Simultaneous scheduled reports delivered separately to the same owner.")
        finally:
            gateway._clear_plugin_message_injector()

    asyncio.run(scenario())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp, ExitStack() as scope:
        run(temp, scope)
