import asyncio
import importlib
import json
import threading
from types import SimpleNamespace

from conftest import ROOT

ux = importlib.import_module(ROOT.name + ".ux")


class Adapter:
    def __init__(self):
        self.calls = []

    async def add_reaction(self, chat_id, emoji, message_id=None):
        self.calls.append((chat_id, emoji))
        return {"success": True}


def test_react_uses_the_chats_adapter_on_the_gateway_loop():
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    adapter = Adapter()
    gateway = SimpleNamespace(_adapter_for_source=lambda src: adapter)
    src = SimpleNamespace(platform=SimpleNamespace(value="photon"), chat_id="any;-;+12025550101")
    env = {"HERMES_SESSION_PLATFORM": "photon", "HERMES_SESSION_CHAT_ID": "any;-;+12025550101"}
    r = ux.Reactor(lambda k: env.get(k, ""))

    async def dispatch():
        return r.on_dispatch(event=SimpleNamespace(source=src), gateway=gateway, session_store=None)

    assert asyncio.run_coroutine_threadsafe(dispatch(), loop).result(5) is None
    assert json.loads(r.react({"emoji": "🔥"})) == {"reacted": "🔥"}
    assert adapter.calls == [("any;-;+12025550101", "🔥")]
    loop.call_soon_threadsafe(loop.stop)


def test_react_without_a_seen_message_says_so():
    r = ux.Reactor(lambda k: "")
    assert "no recent message" in json.loads(r.react({"emoji": "👍"}))["error"]
