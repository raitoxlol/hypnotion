"""Exercise alert subscriptions against deterministic local feeds."""
from importlib import import_module
import json

import pytest
from conftest import hypnotion

intake = import_module(hypnotion.__name__ + ".intake")
jobs = import_module(hypnotion.__name__ + ".cron_jobs")


@pytest.fixture
def feed(monkeypatch, tmp_path):
    (tmp_path / "intake.json").write_text(json.dumps({"repos": ["team/web"], "label": "needs-triage"}))
    data = {"args": [], "run": [], "issue": [], "deployments": []}

    def github(args):
        data["args"].append(args)
        return data[args[0]]

    def vercel(directory):
        assert directory == tmp_path
        return {"deployments": data["deployments"]}

    monkeypatch.setattr(intake, "gh", github)
    monkeypatch.setattr(intake, "_vercel_deployments", vercel)
    return data


def test_ci_skips_duplicates_retains_recovery_and_has_independent_cursors(tmp_path, feed):
    run = {"status": "completed", "workflowName": "Windows", "headSha": "01abcd",
           "conclusion": "failure", "url": "https://example.test/run/1"}
    feed["run"] = [run]
    first = jobs._check({"kind": "ci"}, tmp_path, None)
    assert first.status == "reported" and "Windows" in first.notice and run["url"] in first.notice
    assert "main" in feed["args"][0] and "team/web" in feed["args"][0]
    assert jobs._check({"kind": "ci"}, tmp_path, first.cursor).status == "quiet"
    assert jobs._check({"kind": "ci"}, tmp_path, None).notice == first.notice
    assert not (tmp_path / "intake.db").exists()
    run["headSha"] = "02abcd"
    second = jobs._check({"kind": "ci"}, tmp_path, first.cursor)
    assert "02abcd" in second.notice and "fix" not in second.notice
    run["headSha"] = "03abcd"
    third = jobs._check({"kind": "ci"}, tmp_path, second.cursor)
    assert "FROZEN" in third.notice and "fixes" not in third.notice
    run["headSha"] = "04abcd"
    assert jobs._check({"kind": "ci"}, tmp_path, third.cursor).status == "quiet"
    run["conclusion"] = "success"
    green = jobs._check({"kind": "ci"}, tmp_path, third.cursor)
    assert green.status == "quiet"
    run["conclusion"] = "failure"
    assert "[new]" in jobs._check({"kind": "ci"}, tmp_path, green.cursor).notice


def test_issues_use_profile_label_and_rearm_on_close(tmp_path, feed):
    entry = {"number": 4, "title": "Receipt errors", "url": "https://example.test/4"}
    feed["issue"] = [entry]
    first = jobs._check({"kind": "issues"}, tmp_path, None)
    assert "Receipt errors" in first.notice and "needs-triage" in feed["args"][0]
    assert "Receipt errors" not in first.cursor
    assert jobs._check({"kind": "issues"}, tmp_path, first.cursor).status == "quiet"
    feed["issue"] = []
    closed = jobs._check({"kind": "issues"}, tmp_path, first.cursor)
    assert closed.status == "quiet"
    feed["issue"] = [entry]
    assert jobs._check({"kind": "issues"}, tmp_path, closed.cursor).notice == first.notice


def test_explicit_repo_discovery_is_used_only_when_enabled(tmp_path, feed):
    (tmp_path / "intake.json").write_text('{"discover_repos":true}')
    feed["repo"] = [{"nameWithOwner": "team/app", "isArchived": False, "pushedAt": "2099-01-01T00:00:00Z"}]
    assert jobs._check({"kind": "issues"}, tmp_path, None).status == "quiet"
    discover, listing = feed["args"]
    assert discover[:2] == ["repo", "list"] and "team/app" in listing


def test_vercel_repeats_only_after_new_failure(tmp_path, feed):
    dep = {"name": "web", "state": "ERROR", "uid": "d1", "url": "web.example.test"}
    feed["deployments"] = [dep]
    first = jobs._check({"kind": "vercel"}, tmp_path, None)
    assert "https://web.example.test" in first.notice
    assert jobs._check({"kind": "vercel"}, tmp_path, first.cursor).status == "quiet"
    dep["state"] = "READY"
    green = jobs._check({"kind": "vercel"}, tmp_path, first.cursor)
    assert green.status == "quiet"
    dep["state"] = "ERROR"
    assert jobs._check({"kind": "vercel"}, tmp_path, green.cursor).notice == first.notice


@pytest.mark.parametrize("kind", ["issues", "ci", "vercel"])
def test_unreadable_feed_is_an_error_not_a_clean_check(tmp_path, feed, kind):
    feed.update(issue=None, run=None, deployments=None)
    with pytest.raises(jobs.JobError, match="Could not read"):
        jobs._check({"kind": kind}, tmp_path, None)


def test_filters_narrow_the_configured_sources(tmp_path, feed):
    (tmp_path / "intake.json").write_text('{"repos":["team/web","team/other"]}')
    row = {"status": "completed", "workflowName": "Windows", "headSha": "012345",
           "conclusion": "failure", "url": "https://example.test/windows"}
    feed["run"] = [dict(row, workflowName="Linux"), row]
    feed["deployments"] = [{"name": project, "state": "ERROR", "uid": project, "url": project + ".example.test"}
                           for project in ["dashboard", "docs"]]
    runner = jobs.Jobs(bot=None, engineering=None, data_dir=tmp_path, brief=None)
    ci = {"kind": "ci", "repo": "Team/Web", "workflow": "Windows"}
    runner.validate(ci, None)
    result = runner.execute(ci, None, "run1", None)
    assert "Windows" in result.notice and "Linux" not in result.notice
    [command] = feed["args"]
    assert "team/web" in command
    runner.execute({"kind": "issues", "repo": "team/other", "label": "critical"}, None, "run2", None)
    assert "critical" in feed["args"][-1] and "team/other" in feed["args"][-1]
    deploy = runner.execute({"kind": "vercel", "project": "dashboard"}, None, "run3", None)
    assert "dashboard" in deploy.notice and "docs" not in deploy.notice
    for bad in (dict(ci, repo="elsewhere/app"), dict(ci, project="dashboard"), dict(ci, workflow=123),
                {"kind": "issues", "label": "  "}, {"kind": "vercel", "project": "one\ntwo"}):
        with pytest.raises(jobs.JobError):
            runner.validate(bad, None)
