"""STOP / RESUME: an owner's kill switch for everything Hypnotion starts on its own.

A file flag, so the out-of-process intake script sees it too. While paused: intake prints
nothing, the ship loop starts no reviews or fix rounds, and the agent is told to interrupt the
T3 jobs still running and start nothing new until RESUME.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Iterable, Mapping, Optional

from .core import Member, find_member

STOP_WORDS = {"stop", "stop!", "stop."}
RESUME_WORDS = {"resume", "resume.", "unpause"}


class Pause:
    def __init__(self, data_dir: Path, roster: Mapping[str, Member]):
        self.flag = data_dir / "paused"
        self.roster = roster

    @property
    def paused(self) -> bool:
        return self.flag.exists()

    def on_inbound(self, text: str, handles: Iterable[Optional[str]]) -> Optional[str]:
        word = (text or "").strip().lower()
        if word not in STOP_WORDS | RESUME_WORDS:
            return None
        member = find_member(self.roster, *handles)
        if member is None or member.role != "owner":
            return None
        if word in STOP_WORDS:
            self.flag.parent.mkdir(parents=True, exist_ok=True)
            self.flag.write_text(f"{member.name} {time.strftime('%Y-%m-%d %H:%M')}")
            return "stopped"
        self.flag.unlink(missing_ok=True)
        return "resumed"

    def context(self, running: Iterable[str]) -> str:
        if not self.paused:
            return ""
        lines = ["Hypnotion is PAUSED (an owner sent STOP): start no background or T3 work and no "
                 "automatic follow-ups until an owner sends RESUME."]
        running = list(running)
        if running:
            lines.append("Interrupt these running T3 threads now (Executor t3_code t3_thread_interrupt, "
                         "stop: true), then confirm in one line: " + ", ".join(running))
        return "\n".join(lines)
