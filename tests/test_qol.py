import asyncio
import importlib
import sqlite3
import time
from types import SimpleNamespace

from conftest import ROOT

qol = importlib.import_module(ROOT.name + ".qol")
t3watch = importlib.import_module(ROOT.name + ".t3watch")
ux = importlib.import_module(ROOT.name + ".ux")

CHAT = "any;-;+15550100001"


class Adapter:
    def __init__(self):
        self.reactions = []
        self.finished = asyncio.Event()

    async def add_reaction(self, chat_id, emoji, message_id=None):
        self.reactions.append((chat_id, emoji, message_id))
        if emoji == qol.DONE:
            self.finished.set()
        return {"success": True}


def run_acks(turn_s, agent_reacts=False, message_id="m1"):
    """A turn that stays busy for turn_s; returns the tapbacks sent."""
    adapter, began = Adapter(), time.time()
    busy = lambda gw, chat: time.time() - began < turn_s
    reacted = lambda chat, since: agent_reacts
    acks = qol.TurnAcks(busy=busy, agent_reacted_since=reacted, ack_after=0.05, poll=0.02)

    async def go():
        started = acks.start(object(), adapter, CHAT, message_id)
        await asyncio.sleep(turn_s + 0.2)
        return started
    started = asyncio.run(go())
    return started, [e for _, e, _ in adapter.reactions]


def test_quick_turn_gets_no_tapback():
    assert run_acks(0.01) == (True, [])


def test_slow_turn_gets_eyes_then_check_on_his_message():
    started, emojis = run_acks(0.3)
    assert started and emojis == ["👀", "✅"]


def test_the_agents_own_tapback_wins():
    assert run_acks(0.3, agent_reacts=True)[1] == []


def test_no_message_id_no_watch():
    assert run_acks(0.3, message_id=None) == (False, [])


def test_one_watcher_per_chat():
    adapter = Adapter()
    acks = qol.TurnAcks(busy=lambda gw, chat: True, ack_after=0.05, poll=0.02, max_watch=0.1)

    async def go():
        first = acks.start(object(), adapter, CHAT, "m1")
        second = acks.start(object(), adapter, CHAT, "m2")
        await asyncio.wait_for(adapter.finished.wait(), timeout=5)
        return first, second
    assert asyncio.run(go()) == (True, False)
    assert [m for _, _, m in adapter.reactions] == ["m1", "m1"]


def test_chat_busy_matches_the_session_key_tail():
    gw = SimpleNamespace(_snapshot_running_agents=lambda: {f"agent:demo:photon:dm:{CHAT}": object()})
    assert qol.chat_busy(gw, CHAT)
    assert not qol.chat_busy(gw, "any;-;+15550100002")


def test_bubbles_and_status_words():
    assert qol.bubbles_command("Bubbles off") == "/oneturn bubbles off"
    assert qol.bubbles_command("bubbles 3") == "/oneturn bubbles 3"
    assert qol.bubbles_command("bubbles 9") is None
    assert qol.bubbles_command("I love bubbles off the coast") is None
    assert qol.is_status(" Status? ") and qol.is_status("what's running")
    assert not qol.is_status("status of the order")


def test_status_text_is_plain_lines_without_ids():
    assert qol.status_text([], []) == "Nothing running."
    out = qol.status_text([("Baton --version flag", "reviewing")], [("Weekly digest", "running")])
    assert out == "• Baton --version flag: in review\n• Weekly digest: running"


def test_open_in_chat_lists_only_this_chats_unfinished_work():
    w = t3watch.T3Watch(sqlite3.connect(":memory:"), show=lambda t: None, deliver=lambda k, t: True,
                        now=time.time)
    w._watch("mcp:a", f"agent:demo:photon:dm:{CHAT}")
    w._watch("mcp:b", "agent:demo:photon:dm:any;-;+15550100002")
    w._watch("mcp:r", f"agent:demo:photon:dm:{CHAT}", kind="review", parent="mcp:a")
    w._watch("mcp:c", f"agent:demo:other:dm:{CHAT}")
    w._set("mcp:a", title="Fix CI")
    assert w.open_in_chat(f"agent:demo:photon:dm:{CHAT}") == [("Fix CI", "watching")]
    w._set("mcp:a", state="delivered")
    assert w.open_in_chat(f"agent:demo:photon:dm:{CHAT}") == []


def test_reactor_remembers_its_own_tapbacks():
    r = ux.Reactor(lambda name: "")
    assert not r.reacted_since(CHAT, 0)
    r._reacted[CHAT] = time.time()
    assert r.reacted_since(CHAT, time.time() - 5)


def test_catch_up_combines_sources_newest_first_and_caps_history():
    recent = [qol.Outcome(t, f"Job {t}", "done") for t in (2, 5, 1, 3, 4)]
    recent.append(qol.Outcome(6, "Fix CI", "review passed", "https://github.com/o/r/pull/7"))
    lines = qol.catch_up_text("• Release: waiting for you", recent).splitlines()
    assert lines[:4] == ["• Release: waiting for you", "", "Last 24 hours",
                         "• Fix CI: review passed https://github.com/o/r/pull/7"]
    assert lines[4:] == [f"• Job {t}: done" for t in (5, 4, 3, 2)]
