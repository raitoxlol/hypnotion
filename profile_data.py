"""Use a single state directory for the gateway and standalone intake checks."""
from pathlib import Path


def data_namespace(root: Path) -> str:
    """Reuse a v0.x profile in place, including its STOP flag, outbox and poller lock.

    Hermes may create empty directories during discovery. Never split or silently
    merge two live databases, even when only one of the directories is paused.
    """
    def populated(name):
        return any((root / name / file).exists() for file in (
            "paused", "data.db", "t3.db", "crons.db", "attention.db", "intake.db", "intake.json"))

    if not populated("resident"):
        return "hypnotion"
    if populated("hypnotion"):
        raise RuntimeError("Both resident and hypnotion contain state. Stop the gateway and "
                           "resolve the two plugin-data directories before continuing.")
    return "resident"
