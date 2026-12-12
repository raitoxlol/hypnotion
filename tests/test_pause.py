import importlib

from conftest import ROOT

pause_mod = importlib.import_module(ROOT.name + ".pause")
core = importlib.import_module(ROOT.name + ".core")

ROSTER = core.build_roster({"+15550100000": {"name": "Alex", "role": "owner"},
                            "+15550100001": {"name": "Sam", "role": "member"}})


def test_owner_stop_and_resume(tmp_path):
    p = pause_mod.Pause(tmp_path, ROSTER)
    assert p.on_inbound("STOP", ["any;-;+15550100000"]) == "stopped" and p.paused
    ctx = p.context(["mcp:abc"])
    assert "PAUSED" in ctx and "mcp:abc" in ctx
    assert p.on_inbound("resume", ["+15550100000"]) == "resumed" and not p.paused
    assert p.context([]) == ""


def test_members_and_normal_text_cannot_stop(tmp_path):
    p = pause_mod.Pause(tmp_path, ROSTER)
    assert p.on_inbound("STOP", ["+15550100001"]) is None
    assert p.on_inbound("stop the build when it fails", ["+15550100000"]) is None
    assert not p.paused
