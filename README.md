![Resident for Hermes Agent and iMessage. Text the task. Get the result.](assets/cover.png)

# Resident

[![Tests](https://github.com/raitoxlol/resident/actions/workflows/tests.yml/badge.svg)](https://github.com/raitoxlol/resident/actions/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-MIT-ff6746)](LICENSE)
[Releases](https://github.com/raitoxlol/resident/releases) · [How it works](DESIGN.md) · [Report a problem](https://github.com/raitoxlol/resident/issues)

**Text your engineering backlog to Hermes.** Resident queues independent changes, runs T3 Code workers in separate Git worktrees and brings commits, pull requests and blockers back to iMessage. You can keep chatting while they work.

> **You**  Fix the login loop in Safari and the CSV export bug in team/web. Open separate PRs.
>
> **Hermes**  Queued both. I’ll check that Safari redirects once and that the CSV keeps quoted fields intact.
>
> **You**  status
>
> **Resident**  • team/web · Fix Safari login: waiting on CI
>
> • team/web · Fix CSV export: in review
>
> **Hermes**  The CSV fix is in PR #42. The worker added a regression test for quoted fields. GitHub checks passed and the reviewer cleared it. Ship it?

*Example with PR delivery and review enabled.* The status reply uses no model call. Text **catch up** later for recent outcomes, including links.

## Where Resident fits

Hermes runs the agent. Resident remembers which conversation is waiting for which piece of work.

| Component | Responsibility |
| --- | --- |
| Photon | Carries iMessages and reactions between your phone and the gateway. |
| Hermes Agent | Runs the gateway, authorizes senders, manages sessions and memory, calls models and tools, and runs Kanban workers. |
| Resident | Runs inside Hermes as a plugin. It tracks handoffs, reconnects follow-ups to active jobs, and keeps completed T3 reports until Hermes accepts them. |
| T3 Code (optional) | Runs coding threads and reviews in the project. |

For example, after a restart, “also cover Safari” can still refer to the coding thread you started here. Resident gives Hermes the active thread titles and IDs for this session and tells it to ask when the target is unclear. Hermes chooses the tool and sends the follow-up.

## Get started

Use a Linux or macOS Hermes gateway with Photon already receiving iMessages. For coding, install T3 Code and register the local project. For general background tasks, configure a Hermes Kanban worker. You can use either path independently.

**1. Install** in the Hermes profile that handles your messages.

```sh
hermes plugins install raitoxlol/resident --enable
hermes tools enable --platform photon resident
```

**2. Add your sender handle** to that profile’s `config.yaml`. Merge these keys into your existing `plugins` section. Replace the example number with the sender ID Photon sees for you. Keep the quotes around phone numbers.

```yaml
plugins:
  entries:
    resident:
      allow_gateway_injection: true
      settings:
        platforms: [photon]
        roster:
          "+12025550101": {name: Alex, role: owner}
```

Hermes must also allow that sender. The injection permission lets Resident start a turn to report a T3 result. Kanban uses its own wake subscription. Resident uses the gateway’s live adapters and requires Hermes’s default `in_process` plugin mode. See [compatibility and data handling](DESIGN.md#compatibility) before installing on a shared gateway.

**3. Connect a repo** for coding jobs. Add this under `plugins.entries.resident.settings` in the same profile. Use the exact GitHub repository name, an existing T3 project path or ID and its local base branch. Skip this step for Kanban-only use.

```yaml
code_projects:
  team/web:
    project: /path/to/web
    base: main
    allow_pr: false
    ci_fixes: false
code_slots: 2
```

Only roster owners can queue code changes. T3 uses its configured model and permissions, which can incur costs. The default brief asks for a local commit. To allow PR requests, enable `allow_pr` for the repo and authenticate `gh` on the gateway. See [engineering setup and limits](DESIGN.md#engineering-queue).

**4. Restart** the gateway when it’s idle. For a managed gateway, run `hermes gateway restart`. Text **status**. A new installation should reply **Nothing running.**

Try “In team/web, fix the CSV exporter for fields with commas. Add a regression test and keep it local.” Hermes can call `resident_code` with the goal and acceptance criteria. You get a short commit ID if Resident can verify one on the assigned branch.

For non-coding work, try “Draft a release checklist in the background.” Follow up with “Add a rollback check to that job.” Hermes posts the follow-up as a Kanban comment for the worker.

## Run a software factory

For a bug fix, ask “Fix the Safari login loop. Show me the failing case and the same case after the fix.” Resident sends the worker a bugfix playbook. Features, refactors and performance changes get different verification instructions, inspired by [Poteto’s pstack](https://github.com/cursor/plugins/tree/main/pstack).

To require a record of what changed, copy the [factory directory](factory) into a trusted location, set the repository owner and name in [factory.yaml](factory/factory.yaml) and add its absolute directory to the matching project.

```yaml
code_projects:
  team/web:
    project: /path/to/web
    base: main
    factory: /path/to/trusted/factory
```

Restart or reload the plugin. The [foreman](factory/workers/foreman/worker.md) runs four stages in one T3 session. Resident matches the worker’s evidence to the local commit or PR head before it hands the change to a reviewer. Missing or stale evidence comes back as a gap.

> **You**  proof
>
> **Resident**  team/web · Fix Safari login · local commit 83cf20ad
>
> bugfix · 83cf20ad · worker reported
>
> Before — Safari redirected back to login three times
>
> Check — pytest tests/test_login.py
>
> After — One redirect to the dashboard

*Illustrative output.* Resident checks Git and GitHub directly. Test observations come from the worker. This supports a [linear subset](DESIGN.md#factory-blueprints) of [Open Factory Spec 0.1](https://github.com/warpdotdev/open-factory-spec/blob/main/SPEC.md).

## From your phone

| Send | What happens |
| --- | --- |
| `status` or `what’s running` | Shows tracked work, pending decisions, reports waiting for Hermes, and whether new work is paused. |
| `proof` | Shows up to two recent factory results in this chat, including the baseline, check and result when available. No model call. |
| `catch up` or `what did I miss?` | Adds up to five outcomes from this chat over the last 24 hours, including PR links. Neither shortcut uses a model. |
| A request that takes a while | On supported adapters, 👀 appears after six seconds and ✅ marks the end of the chat turn. The background job may still be working. |
| `STOP` | An owner pauses new Resident jobs, intake, reviews and automatic fixes across the profile. Work already running can continue. |
| `RESUME` | An owner lifts the pause. |

Owners and members can both start and steer Kanban jobs. Use trusted senders only. Everyone in a group can see replies in that group. Resident asks for owner approval before merges and deployments through prompts. **Enforce permissions in Hermes, your Git host and your deployment platform.**

## Optional integrations

- **T3 Code.** When Hermes launches a thread through T3 tools, Resident follows it with the local `t3` CLI. Questions and results return to the original session. SQLite keeps the watch across gateway restarts.
- **CI fixes.** With `allow_pr: true` and `ci_fixes: true` on a repo, Resident can ask the original worker to fix failing checks and push to its own PR branch. Text **status** to see the current fix round. CI and review share a limit of two automatic attempts per job.
- **Pull request review.** Set `review: true` to request a second model’s review. This can spend model credits and ask the original worker to **push fixes** up to twice. Leave both automatic fix paths off to avoid follow-up pushes. Resident itself has no merge command.
- **Intake.** Schedule checks for failed CI on `main`, labeled issues, or failed production deployments. Nothing is scheduled by installing the plugin.
- **Chat controls.** The optional `hermes-one-turn` plugin handles `bubbles on`, `bubbles off` and `bubbles 1` through `bubbles 5`. Hermes’s own steer mode can fold double texts into a running turn.

See the [configuration guide](DESIGN.md#optional-settings) for prerequisites, limits and troubleshooting.

## Development

```sh
git clone https://github.com/raitoxlol/resident.git
cd resident
python -m pip install pytest PyYAML
python -m pytest -q tests
hermes plugins validate .
```

The tests run offline without Hermes. Validation requires the Hermes CLI. For bug reports, include your Hermes version and a minimal reproduction. Remove phone numbers, credentials and private chat content.

[MIT](LICENSE) · Built by [raitoxlol](https://github.com/raitoxlol)
