"""Run the registered shortcuts with a local adapter, without an account or a model."""
import asyncio
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from conftest import resident

OWNER = "+12025550101"


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    hooks = {}
    cfg = {"assignee": "default", "roster": {OWNER: "owner"}}
    ctx = SimpleNamespace(
        get_config=lambda key, default: cfg.get(key, default),
        register_hook=hooks.__setitem__, register_tool=lambda **kw: None,
        has_plugin=lambda name: False,
    )
    monkeypatch.setitem(sys.modules, "gateway.session_context", SimpleNamespace(get_session_env=lambda k: ""))
    monkeypatch.setitem(sys.modules, "plugins.plugin_storage", SimpleNamespace(
        plugin_data_dir=lambda name: tmp_path,
        plugin_db=lambda *args: sqlite3.connect(":memory:", check_same_thread=False)))
    monkeypatch.setitem(sys.modules, "agent.memory_provider", SimpleNamespace(spawn_context_thread=None))
    monkeypatch.setattr(resident, "_start_poller", lambda *args: None)
    resident.register(ctx)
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

    return SimpleNamespace(fire=fire, runner=runner, src=source, replies=replies, pause=tmp_path / "paused")


def test_status_replies_without_a_turn(gateway):
    async def run():
        assert gateway.fire("status")["action"] == "skip"
        assert await asyncio.wait_for(gateway.replies.get(), 2) == (gateway.src.chat_id, "Nothing running.")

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
