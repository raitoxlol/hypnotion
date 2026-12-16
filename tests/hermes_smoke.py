"""Opt-in integration check. Run with a Hermes Python environment, in its own process.

Exercises the real plugin manager, session bindings, Kanban dispatcher, workspace
resolver and completion lifecycle. A local test callback replaces worker processes.
Temporary directories only. No provider, GitHub, T3 or messaging account is used.
"""
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
OWNER = "+12025550101"
KEY = "agent:demo:photon:dm:" + OWNER


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def run(tmp):
    home = tmp / "profile"
    (home / "plugins").mkdir(parents=True)
    (home / "plugins/hypnotion").symlink_to(ROOT, target_is_directory=True)
    os.environ.update(HOME=str(tmp), HERMES_HOME=str(home), HERMES_KANBAN_HOME=str(home),
                      GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    for variable in ["HERMES_KANBAN_DB", "HERMES_KANBAN_BOARD", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"]:
        os.environ.pop(variable, None)

    from gateway.session_context import clear_session_vars, set_session_vars
    from hermes_cli import kanban_db as kb, kanban_db_connect, kanban_db_dispatch
    from hermes_cli.plugins import PluginManager
    from plugins.plugin_storage import plugin_data_dir, plugin_db
    from tools.registry import registry

    assert kb.kanban_db_path(board="default") == home / "kanban.db"
    assert plugin_data_dir("hypnotion") == home / "plugin-data/hypnotion"
    project = tmp / "Example project"
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    git(project, "config", "user.name", "Hypnotion test")
    git(project, "config", "user.email", "test@example.org")
    (project / ".gitignore").write_text(".worktrees/\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "base")
    base = git(project, "rev-parse", "HEAD")
    git(project, "checkout", "-qb", "unrelated")
    git(project, "commit", "-qm", "unrelated commit", "--allow-empty")
    original = git(project, "rev-parse", "HEAD")
    settings = {"roster": {OWNER: "owner"}, "assignee": "default", "code_slots": 2,
                "t3_bin": "/dev/null", "code_projects": {
                    "team/web": {"runner": "hermes", "base": "main", "project": str(project)}}}
    config = {"plugins": {"enabled": ["hypnotion"], "isolation": "in_process",
                          "entries": {"hypnotion": {"settings": settings, "allow_gateway_injection": True}}}}
    (home / "config.yaml").write_text(json.dumps(config))

    manager = PluginManager()
    assert manager.home_path == home
    manager.discover_and_load()
    plugin = manager._plugins["hypnotion"]
    assert plugin.enabled and not plugin.error, plugin.error
    tools = {n: registry.get_entry(n, scope=manager.scope_key).handler for n in plugin.manifest.provides_tools}
    package = sys.modules[tools["hypnotion_batch"].__module__]
    assert Path(package.__file__).resolve().parent == ROOT
    print(f"Loaded {plugin.manifest.name} {plugin.manifest.version} · {len(tools)} tools")
    tasks = [{"goal": goal, "repo": "team/web", "acceptance": "One regression test."}
             for goal in ["Fix invites", "Add quick search", "Speed up projects"]]
    args = {"changes": tasks}
    assert "error" in json.loads(tools["hypnotion_batch"](args))
    session = set_session_vars(platform="photon", user_id=OWNER, actor_id=OWNER, chat_id=OWNER, session_key=KEY)
    try:
        assert json.loads(tools["hypnotion_batch"](args))["status"] == "queued"
        assert json.loads(tools["hypnotion_batch"](args))["status"] == "already active"

        def no_t3(*args, **kwargs):
            raise AssertionError("Hermes mode must not call T3")

        sent = []
        watch = package.T3Watch(plugin_db("hypnotion", "t3.db"), no_t3,
                                lambda key, text: sent.append((key, text)) or True, start_review=no_t3)
        watch.engineering = package.Engineering(
            watch, package.projects_from(settings["code_projects"]), 2, "/dev/null",
            lambda actor, platform: actor == OWNER and platform == "photon")
        assert not watch.poll_once()
        assert len(watch.watching()) == 2 and len(watch.queued(KEY)) == 1
        conn = kanban_db_connect.connect(board="default")
        try:
            assigned = {}

            def record_assignment(task, path):
                assigned[task.id] = Path(path)

            def dispatch():
                return kanban_db_dispatch.dispatch_once(
                    conn, board="default", spawn_fn=record_assignment,
                    max_spawn=2, max_in_progress=2, reconcile_orphans=False)

            result = dispatch()
            assert len(assigned) == 2, result
            first = watch.watching()[0]["thread_id"]
            tid = first.removeprefix("kanban:")
            assert kb.block_task(conn, tid, reason="Include existing users?", kind="needs_input",
                                 expected_run_id=kb.get_task(conn, tid).current_run_id)
            watch.poll_once()
            watch.poll_once()
            assert len(sent) == 1 and "Include existing users?" in sent[0][1], sent
            reply = {"job": first, "message": "Yes, cover existing users too.", "resume": True}
            assert json.loads(tools["hypnotion_steer"](reply))["status"] == "resumed"
            assert "existing users" in kb.list_comments(conn, tid)[-1].body
            print("Forwarded a decision once and resumed the original card")
            branches = set()
            for i in range(3):
                dispatch()
                job = min(watch.watching(), key=lambda j: j["batch_pos"])
                task_id = job["thread_id"].removeprefix("kanban:")
                card = kb.get_task(conn, task_id)
                assert card.status == "running" and card.assignee == "default"
                assert card.model_override is None and card.provider_override is None
                assert card.workspace_kind == "worktree" and "Do not push" in card.body
                checkout = assigned[task_id]
                assert checkout == Path(card.workspace_path)
                assert checkout.is_relative_to(project / ".worktrees")
                assert git(checkout, "rev-parse", "HEAD") == base
                assert git(checkout, "branch", "--show-current") == card.branch_name
                branches.add(card.branch_name)
                (checkout / ("shared.py" if i < 2 else "queries.py")).write_text(f"VALUE = {i}\n")
                git(checkout, "add", ".")
                git(checkout, "commit", "-qm", card.title)
                assert kb.complete_task(conn, task_id, result="Test change committed.", fire_lifecycle_hook=False,
                                        expected_run_id=card.current_run_id)
                assert watch.poll_once() == int(i == 2)
            assert len(branches) == 3 and len(sent) == 2
            assert all(key == KEY for key, _ in sent)
            payload = json.loads(sent[-1][1].split("\n", 1)[1])
            assert all(row["outcome"].startswith("local commit ") for row in payload["changes"]), payload
            assert "shared.py" in payload["file_comparison"]
            assert "3 of 3" in watch.reports.batch(KEY)
            assert not watch.poll_once()
            assert git(project, "rev-parse", "HEAD") == original and not git(project, "status", "--porcelain")
            print("Three Hermes worktrees · configured base · two slots · shared file flagged · one recap")
        finally:
            conn.close()
            watch._conn.close()
    finally:
        clear_session_vars(session)
        manager.unload()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="hypnotion-hermes-") as temp:
        run(Path(temp).resolve())
