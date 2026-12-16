"""Tapbacks for the agent: react to the user's latest message with any emoji.

Hermes' platform actions only cover Telegram and Discord reactions, while the iMessage (Photon)
adapter already knows how. We remember the gateway, its loop and each chat's source as messages
come in (a pass-through pre_gateway_dispatch hook), then the tool asks that chat's adapter to
react on the gateway's own loop.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Callable

logger = logging.getLogger("hypnotion")

REACT_SCHEMA = {
    "name": "hypnotion_react",
    "description": (
        "React to the user's latest message with an emoji (a tapback on iMessage). ❤️ 👍 👎 😂 ‼️ ❓ "
        "are native tapbacks; any other emoji works as a custom reaction. A reaction can be the "
        "whole reply when words would add nothing."),
    "parameters": {
        "type": "object",
        "properties": {"emoji": {"type": "string", "description": "One emoji."}},
        "required": ["emoji"],
    },
}


def resolve_adapter(gateway: Any, source: Any) -> Any:
    """A multiplexed gateway keeps a secondary profile's adapters outside `gateway.adapters`."""
    for_source = getattr(gateway, "_adapter_for_source", None)
    if callable(for_source):
        try:
            adapter = for_source(source)
            if adapter is not None:
                return adapter
        except Exception:
            logger.debug("hypnotion: _adapter_for_source failed", exc_info=True)
    return (getattr(gateway, "adapters", None) or {}).get(getattr(source, "platform", None))


class Reactor:
    def __init__(self, session_env: Callable[[str], str]):
        self._env = session_env
        self._gateway: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sources: dict[str, Any] = {}
        self._reacted: dict[str, float] = {}

    def reacted_since(self, chat_id: str, since: float) -> bool:
        at = self._reacted.get(str(chat_id))
        return at is not None and at >= since

    def on_dispatch(self, event: Any = None, gateway: Any = None, **_: Any) -> None:
        """Pass-through: never changes routing, only remembers where replies go."""
        try:
            src = getattr(event, "source", None)
            if gateway is None or src is None:
                return None
            self._gateway = gateway
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                pass
            platform = getattr(getattr(src, "platform", None), "value", getattr(src, "platform", ""))
            self._sources[f"{str(platform).lower()}:{src.chat_id}"] = src
        except Exception:
            logger.debug("hypnotion: could not note the inbound source", exc_info=True)
        return None

    def react(self, args: dict, **_: Any) -> str:
        emoji = str((args or {}).get("emoji") or "").strip()
        if not emoji:
            return json.dumps({"error": "emoji is required"})
        key = f"{(self._env('HERMES_SESSION_PLATFORM') or '').lower()}:{self._env('HERMES_SESSION_CHAT_ID') or ''}"
        src = self._sources.get(key)
        if src is None or self._gateway is None or self._loop is None:
            return json.dumps({"error": "no recent message in this chat to react to"})
        adapter = resolve_adapter(self._gateway, src)
        add = getattr(adapter, "add_reaction", None)
        if add is None:
            return json.dumps({"error": "this chat doesn't support reactions"})
        try:
            done = asyncio.run_coroutine_threadsafe(add(str(src.chat_id), emoji), self._loop).result(15)
        except Exception as exc:
            return json.dumps({"error": f"reaction failed: {exc}"[:300]})
        if isinstance(done, dict) and done.get("success") is False:
            return json.dumps({"error": done.get("error") or "reaction failed"})
        self._reacted[str(src.chat_id)] = time.time()
        return json.dumps({"reacted": emoji})
