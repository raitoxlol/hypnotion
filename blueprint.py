"""A deliberately small Open Factory Spec 0.1 adapter for inline T3 jobs."""
from __future__ import annotations

import json
from pathlib import Path
import re

PLAYBOOKS = {
    "bugfix": "Reproduce the defect before editing. Identify the cause. Run the same failing case after the fix.",
    "feature": "Describe the existing behavior. Exercise the new user path and a rejected or empty input.",
    "refactor": "Characterize current behavior with tests first. Repeat them and check callers for compatibility.",
    "performance": "Measure a representative workload before and after under identical conditions. Include units.",
}
EVIDENCE_MARKERS = ("HYPNOTION_EVIDENCE ", "RESIDENT_EVIDENCE ")
RECEIPT = (
    'End your reply with one plain line starting HYPNOTION_EVIDENCE followed by a JSON object like\n'
    'HYPNOTION_EVIDENCE {"sha":"<full git rev-parse HEAD>","before":"<baseline>",'
    '"check":"<actual command or steps>","after":"<observed result>","passed":true}\n'
    'Use short single-line values (max 200 characters each). Omit secrets. Set passed to true only if '
    'the acceptance criteria and relevant checks passed. If blocked, explain the gap instead.'
)


def playbook(goal):
    for kind, pattern in (("performance", r"\b(benchmark|latency|speed up|optimi[sz]e|performance)\b"),
                          ("refactor", r"\b(refactor|restructure|rename)\b"),
                          ("bugfix", r"\b(fix|bug|crash|regression|broken)\b")):
        if re.search(pattern, goal, re.I):
            return kind
    return "feature"


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            raise ValueError("Expected unique text keys")
        result[key] = value
    return result


def _yaml(text):
    try:
        from ruamel.yaml import YAML, YAMLError
    except ImportError:
        return _pyyaml(text)
    try:
        return YAML(typ="safe").load(text)  # duplicate keys are errors by default
    except YAMLError as exc:
        raise ValueError("Invalid YAML") from exc


def _pyyaml(text):
    import yaml

    class Loader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            return _unique(self.construct_pairs(node, deep=deep))

    try:
        return yaml.load(text, Loader=Loader)
    except yaml.YAMLError as exc:
        raise ValueError("Invalid YAML") from exc


def _fields(data, required, optional=()):
    if not isinstance(data, dict) or not set(required) <= data.keys() or data.keys() - set(required) - set(optional):
        raise ValueError("Unsupported factory fields or missing required field")


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768:
        raise ValueError(f"Expected a regular file up to 32 KiB at {path.name}")
    return path.read_text(encoding="utf-8")


def load(directory, repo):
    """Read only the operator-selected tree. Reject unsupported execution policies."""
    root = Path(directory)
    if not root.is_absolute() or root.is_symlink() or root.resolve() != root or not root.is_dir():
        raise ValueError("Use an absolute factory directory without symlinks")
    if any((root / d).exists() for d in ("runners", "automations", "webhooks", "skills", "scorers", "benchmarks")):
        raise ValueError("Only inline blueprints are supported")
    data = _yaml(_read(root / "factory.yaml"))
    _fields(data, ("schemaVersion", "name", "repositories", "workerDefaults", "blueprint"), ("description",))
    if data["schemaVersion"] != "0.1" or data["workerDefaults"] != {"model": "t3-project-default"}:
        raise ValueError("Expected schema 0.1 and t3-project-default")
    if not isinstance(data["name"], str) or not data["name"].strip():
        raise ValueError("Missing factory name")
    owner, name = repo.split("/")
    if data["repositories"] != [{"owner": owner, "name": name}]:
        raise ValueError("Factory must declare only the configured repository")
    workers = root / "workers"
    foreman = workers / "foreman"
    if (workers.is_symlink() or foreman.is_symlink() or list(workers.iterdir()) != [foreman]
            or (foreman / "skills").exists()):
        raise ValueError("Expected a single foreman")
    worker = _read(foreman / "worker.md")
    header = re.fullmatch(r"---\n(.*?)\n---\n(.+)", worker, re.S)
    if not header or _yaml(header[1]) != {"workerRole": "foreman"} or not header[2].strip():
        raise ValueError("Invalid foreman")
    plan = data["blueprint"]
    _fields(plan, ("worker", "start", "stages"))
    _fields(plan["start"], ("to",))
    stages = plan["stages"]
    if plan["worker"] != "foreman" or not isinstance(stages, dict) or not 1 <= len(stages) <= 16:
        raise ValueError("Expected 1–16 inline stages")
    current = plan["start"]["to"]
    prompts = [header[2].strip()]
    seen = set()
    while current != "end":
        if (not isinstance(current, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", current)
                or current in {"start", "foreman"} or current not in stages or current in seen):
            raise ValueError("Expected a linear stage path ending at end")
        stage = stages[current]
        _fields(stage, ("worker", "prompt", "to"))
        if stage["worker"] != "foreman" or not isinstance(stage["prompt"], str) or not stage["prompt"].strip():
            raise ValueError("Expected an inline foreman prompt")
        seen.add(current)
        prompts.append(f"{len(seen)}. {current} — {stage['prompt'].strip()}")
        current = stage["to"]
    if seen != stages.keys():
        raise ValueError("Unreachable factory stage")
    return "\n".join(prompts)


def evidence(reply, sha, kind):
    """Check the worker's statement against the observed head. Never execute its contents."""
    line = reply.strip().splitlines()[-1] if reply.strip() else ""
    if not line.startswith(EVIDENCE_MARKERS):
        return "missing evidence", ""
    try:
        data = json.loads(line.partition(" ")[2], object_pairs_hook=_unique)
        _fields(data, ("sha", "before", "check", "after", "passed"))
        for key in ("before", "check", "after"):
            value = data[key]
            if (not isinstance(value, str) or not value.isprintable() or not 1 <= len(value) <= 200
                    or value.strip().lower() in {"", "n/a", "none", "unknown", "not run"}
                    or value.startswith("<")):
                return "invalid evidence", ""
    except (ValueError, RecursionError):
        return "invalid evidence", ""
    if not sha or data["sha"] != sha:
        return "evidence commit mismatch", ""
    if data["passed"] is not True:
        return "worker checks incomplete", ""
    return "", (f"{kind} · {sha[:8]} · worker reported\nBefore — {data['before']}\n"
                f"Check — {data['check']}\nAfter — {data['after']}")
