import importlib
import sqlite3

from conftest import hypnotion

intake = importlib.import_module(hypnotion.__name__ + ".intake")


def ledger():
    return intake.Ledger(sqlite3.connect(":memory:"))


def runs(conclusion, sha):
    return [{"status": "completed", "conclusion": conclusion, "workflowName": "test", "headSha": sha,
             "url": f"https://gh/run/{sha}"}]


def test_failing_ci_reports_once_then_counts_fix_attempts_then_freezes_once():
    lg = ledger()
    feed = {"now": runs("failure", "aaa")}
    fetch = lambda args: feed["now"]
    first = intake.ci(lg, ["o/r"], fetch)
    assert len(first) == 1 and "[new]" in first[0]
    assert intake.ci(lg, ["o/r"], fetch) == []                     # same failure: quiet
    feed["now"] = runs("failure", "bbb")                             # a fix landed, still red
    again = intake.ci(lg, ["o/r"], fetch)
    assert "attempt 2/2" in again[0]
    feed["now"] = runs("failure", "ccc")                             # second fix failed too
    frozen = intake.ci(lg, ["o/r"], fetch)
    assert frozen[0].startswith("FROZEN ci:o/r:test") and "roll back" in frozen[0]
    feed["now"] = runs("failure", "ddd")
    assert intake.ci(lg, ["o/r"], fetch) == []                     # frozen stays quiet


def test_green_ci_clears_the_key():
    lg = ledger()
    intake.ci(lg, ["o/r"], lambda a: runs("failure", "aaa"))
    intake.ci(lg, ["o/r"], lambda a: runs("success", "bbb"))
    assert "[new]" in intake.ci(lg, ["o/r"], lambda a: runs("failure", "ccc"))[0]


def test_labeled_issues_report_once_and_forget_closed_ones():
    lg = ledger()
    feed = {"now": [{"number": 4, "title": "Crash on empty cart", "url": "https://gh/i/4"}]}
    fetch = lambda a: feed["now"]
    assert "issue:o/r#4 [new]" in intake.issues(lg, ["o/r"], "hypnotion", fetch)[0]
    assert intake.issues(lg, ["o/r"], "hypnotion", fetch) == []
    feed["now"] = []
    intake.issues(lg, ["o/r"], "hypnotion", fetch)
    assert lg.keys("issue:") == []


def test_vercel_production_errors():
    lg = ledger()
    data = {"deployments": [{"name": "site", "state": "ERROR", "uid": "d2", "url": "site-2.vercel.app"},
                            {"name": "site", "state": "READY", "uid": "d1", "url": "site-1.vercel.app"}]}
    out = intake.vercel(lg, lambda p: data)
    assert out and "vercel:site [new]" in out[0]
    data["deployments"].insert(0, {"name": "site", "state": "READY", "uid": "d3", "url": "x"})
    assert intake.vercel(lg, lambda p: data) == [] and lg.keys("vercel:") == []


def test_paused_prints_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(intake, "DATA", tmp_path)
    (tmp_path / "paused").write_text("STOP")
    assert intake.main(["intake.py", "ci"]) == 0
    assert capsys.readouterr().out == ""


def test_no_implicit_repo_discovery(tmp_path, monkeypatch):
    monkeypatch.setattr(intake, "DATA", tmp_path)
    monkeypatch.setattr(intake, "default_repos", lambda: (_ for _ in ()).throw(AssertionError()))
    for cmd in ["ci", "issues"]:
        assert intake.main(["intake.py", cmd]) == 0


def test_intake_and_gateway_share_old_state_and_refuse_split_profiles(tmp_path, monkeypatch):
    import pytest

    monkeypatch.delenv("HYPNOTION_DATA", raising=False)
    monkeypatch.delenv("RESIDENT_DATA", raising=False)
    monkeypatch.setattr(intake, "__file__", str(tmp_path / "plugins/hypnotion/intake.py"))
    new = tmp_path / "plugin-data/hypnotion"
    old = tmp_path / "plugin-data/resident"
    old.mkdir(parents=True)
    assert intake.intake_dir() == new
    (old / "paused").touch()
    assert intake.intake_dir() == old
    new.mkdir()
    (new / "attention.db").touch()
    with pytest.raises(RuntimeError, match="Both"):
        intake.intake_dir()
    monkeypatch.setenv("RESIDENT_DATA", str(old))
    assert intake.intake_dir() == old
    monkeypatch.setenv("HYPNOTION_DATA", str(new))
    assert intake.intake_dir() == new
