"""Small iMessage comforts that run in the gateway, before or beside a turn, never inside one.

- Working tapback: if a turn is still running a few seconds after a text, tapback 👀 on it, and
  swap it for ✅ when the turn ends. No "on it" message. Skipped when the agent tapbacked itself.
- "status": answered straight from Hypnotion's own job tables, with no agent turn.
- "bubbles on|off|1-5": rewritten to hermes-one-turn's /oneturn bubbles command.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Callable, Iterable, Optional

from .batches import display_state
from .reports import Outcome

logger = logging.getLogger("hypnotion")

WORKING, DONE = "👀", "✅"
ACK_AFTER_S = 6.0
POLL_S = 2.0
MAX_WATCH_S = 3 * 60 * 60

STATUS_WORDS = {"status", "status?", "what's running", "what's running?", "whats running",
                "whats running?", "what’s running", "what’s running?"}
_BUBBLES = re.compile(r"^\s*bubbles\s+(on|off|[1-5])\s*[.!]?\s*$", re.I)


def bubbles_command(text: str) -> Optional[str]:
    m = _BUBBLES.match(text or "")
    return f"/oneturn bubbles {m.group(1).lower()}" if m else None


def is_status(text: str) -> bool:
    return (text or "").strip().lower() in STATUS_WORDS


def is_batch(text: str) -> bool:
    words = (text or "").strip().lower().replace("’", "'").removesuffix("?")
    return words in {"what's ready", "whats ready", "how's the batch", "hows the batch", "batch status"}


def is_catch_up(text: str) -> bool:
    return (text or "").strip().lower() in {"catch up", "catch up?", "what did i miss", "what did i miss?"}


EMPTY_BRIEF = "Nothing running or new in the last 24 hours."


def catch_up_text(active: str, recent: Iterable[Outcome]) -> str:
    latest = sorted(recent, key=lambda item: item.at, reverse=True)[:5]
    if not latest:
        return active or EMPTY_BRIEF
    lines = [active, "", "Last 24 hours"] if active else ["Last 24 hours"]
    for item in latest:
        line = f"• {item.title or 'T3 job'}: {item.status}"
        lines.append(f"{line} {item.link}" if item.link else line)
    return "\n".join(lines)


def status_text(t3: Iterable[tuple[str, str]], background: Iterable[tuple[str, str]]) -> str:
    """One line per job; plain words, no ids."""
    lines = [f"• {title or 'T3 job'}: {display_state(state)}" for title, state in t3]
    lines += [f"• {title or 'background job'}: {status}" for title, status in background]
    return "\n".join(lines) if lines else "Nothing running."


def running_keys(gateway: Any) -> list[str]:
    snap = getattr(gateway, "_snapshot_running_agents", None)
    try:
        return [str(k) for k in (snap() if callable(snap) else {})]
    except Exception:
        return []


def chat_busy(gateway: Any, chat_id: str) -> bool:
    tail = f":{chat_id}"
    return any(k.endswith(tail) or tail + ":" in k for k in running_keys(gateway))


class TurnAcks:
    """One watcher per chat: 👀 once a turn runs past ACK_AFTER_S, ✅ when it ends."""

    def __init__(self, busy: Callable[[Any, str], bool] = chat_busy,
                 agent_reacted_since: Callable[[str, float], bool] = lambda chat, t: False,
                 ack_after: float = ACK_AFTER_S, poll: float = POLL_S, max_watch: float = MAX_WATCH_S):
        self._busy, self._agent_reacted_since = busy, agent_reacted_since
        self._ack_after, self._poll, self._max = ack_after, poll, max_watch
        self._watching: set[str] = set()

    def start(self, gateway: Any, adapter: Any, chat_id: str, message_id: Optional[str]) -> bool:
        if not message_id or chat_id in self._watching or getattr(adapter, "add_reaction", None) is None:
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        self._watching.add(chat_id)
        loop.create_task(self._watch(gateway, adapter, chat_id, message_id))
        return True

    async def _watch(self, gateway: Any, adapter: Any, chat_id: str, message_id: str) -> None:
        began = time.time()
        try:
            await asyncio.sleep(self._ack_after)
            if not self._busy(gateway, chat_id) or self._agent_reacted_since(chat_id, began):
                return
            await adapter.add_reaction(chat_id, WORKING, message_id)
            waited = 0.0
            while self._busy(gateway, chat_id) and waited < self._max:
                await asyncio.sleep(self._poll)
                waited += self._poll
            if not self._agent_reacted_since(chat_id, began):  # the agent’s tapback wins
                await adapter.add_reaction(chat_id, DONE, message_id)
        except Exception:
            logger.debug("hypnotion: working tapback failed", exc_info=True)
        finally:
            self._watching.discard(chat_id)
