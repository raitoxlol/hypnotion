[![Resident for Hermes Agent. One text, three pull requests. Watch the 55-second demo.](assets/launch.png)](https://github.com/raitoxlol/resident/releases/download/v0.8.0/Resident.mp4)

# Resident

[![Tests](https://github.com/raitoxlol/resident/actions/workflows/tests.yml/badge.svg)](https://github.com/raitoxlol/resident/actions/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-MIT-ff6746)](LICENSE)
[Releases](https://github.com/raitoxlol/resident/releases) · [How it works](DESIGN.md) · [Report a problem](https://github.com/raitoxlol/resident/issues)

**Keep your Hermes. Give it a coding team.** Resident is an MIT-licensed plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent). Text a list of changes in iMessage. Your existing Hermes workers can tackle them on separate branches while you keep chatting. You get one recap with the commits, PRs and anything that still needs you.

[Watch the launch film](https://github.com/raitoxlol/resident/releases/download/v0.8.0/Resident.mp4) · [Replay the demo locally](#replay-the-demo) · [Install](#get-started)

> **You**  Can you stop the double invites, add quick search and speed up the projects page? Separate PRs please.
>
> **Hermes**  On it. I’ll run those separately.
>
> **You**  Can you make sure search works with Ctrl K on Windows too?
>
> **Hermes**  Yep, I added that to the search job.
>
> **Hermes**  All three passed CI. Invites #41 and search #42 both change `routes.mjs`, so I’d review those together. Projects #43 went from 101 queries to one for the same 100 projects.

*Example conversation with PR delivery enabled. The film uses a sample app, local Git commits and simulated GitHub responses. The query count is for that app.*

## Where Resident fits

Your Hermes chat, model, memory, skills and tools stay in place. Resident runs inside the gateway. It keeps track of the work the conversation started, routes questions back while workers are busy and saves the results across restarts.

| You want to | What runs it |
| --- | --- |
| Text the agent you already use | Photon carries iMessages. Hermes authorizes the sender and handles the conversation. |
| Hand off 2–8 independent changes | Resident checks the whole list and queues it. Your Hermes Kanban worker profile can run each change in a separate Git worktree. |
| See what’s ready | Resident reads local state and returns progress, PR links and blockers for the latest batch without a model call. |
| Get a second review or retry a failed check | An optional T3 Code project can run a reviewer and send bounded fixes back to the original worker. |

## Get started

Use a Linux or macOS Hermes gateway with Photon already receiving iMessages. The native route needs Git, a configured Hermes worker profile and its Kanban dispatcher. T3 Code is optional.

**1. Install** in the profile that handles your messages.

```sh
hermes plugins install raitoxlol/resident --enable
hermes tools enable --platform photon resident
```

**2. Connect an owner and a repo** in that profile’s `config.yaml`. Merge these keys into your existing `plugins` section. Replace the phone number, repository name, absolute local path and base. Use the primary checkout and a local branch that already exists.

```yaml
plugins:
  entries:
    resident:
      allow_gateway_injection: true
      settings:
        platforms: [photon]
        roster:
          "+12025550101": {name: Alex, role: owner}
        code_slots: 2
        code_projects:
          team/web:
            runner: hermes
            project: /path/to/web
            base: main
            allow_pr: false
```

Hermes must also authorize the sender. Resident needs `in_process` plugin mode and permission to queue a reporting turn. By default, native jobs use the configured Kanban assignee and the `default` board. The worker uses its own profile, model, permissions and credits. Only connect trusted projects and workers. The [configuration guide](DESIGN.md#engineering-queue) covers shared boards, worker limits and supported Hermes interfaces.

**3. Restart** the gateway when idle with `hermes gateway restart`. Start with two local changes on a test repository. Try “In team/web, fix the CSV quoting bug and add keyboard search. Keep both local and test each one.”

Ask **what’s ready?** while they work. Resident sends one recap when both finish. If a worker asks you something, answer in the same conversation. Hermes can send that answer back to the waiting card.

To request PRs, enable `allow_pr` for the project, authenticate `gh` on the gateway and give the worker permission to push. Say which changes to publish. You decide what merges. A shared file is a reason to inspect two changes together. It doesn’t prove a conflict.

**Already using T3 Code?** Existing entries keep using T3. For a new one, set `runner: t3` and use your T3 project ID or path in `project`. A batch can span repositories and use both runners. You can also omit `code_projects` and use general background jobs such as “Draft the release checklist while I review.”

## Run a software factory

For a bug fix, ask “Fix the Safari login loop. Show me the failing case and the same case after the fix.” Resident sends the worker a bugfix playbook. Features, refactors and performance changes get different verification instructions, inspired by [Poteto’s pstack](https://github.com/cursor/plugins/tree/main/pstack).

To require a record of what changed, copy the [factory directory](factory) into a trusted location, set the repository owner and name in [factory.yaml](factory/factory.yaml) and add its absolute directory to the matching project.

```yaml
code_projects:
  team/web:
    runner: hermes
    project: /path/to/web
    base: main
    factory: /path/to/trusted/factory
```

Restart or reload the plugin. The [foreman](factory/workers/foreman/worker.md) guides one worker through four stages. Resident matches the worker’s evidence to the local commit or PR head before it hands the change to a reviewer. Missing or stale evidence comes back as a gap.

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
| `what’s ready?` or `how’s the batch?` | Lists each change in the latest active or recent batch, including shared paths at completion. Ordinary questions still reach Hermes when there’s no batch here. |
| `status` or `what’s running` | Shows tracked work, pending decisions, reports waiting for Hermes, and whether new work is paused. |
| `proof` | Shows up to two recent factory results in this chat, including the baseline, check and result when available. No model call. |
| `catch up` or `what did I miss?` | Adds up to five outcomes from this chat over the last 24 hours, including PR links. Neither shortcut uses a model. |
| A request that takes a while | On supported adapters, 👀 appears after six seconds and ✅ marks the end of the chat turn. The background job may still be working. |
| `STOP` | An owner pauses new Resident jobs, intake, reviews and automatic fixes across the profile. Work already running can continue. |
| `RESUME` | An owner lifts the pause. |

Owners can queue code changes and steer Hermes coding jobs. Members can start and steer general background jobs. Use trusted senders only. Everyone in a group can see replies in that group. Resident asks for owner approval before merges and deployments through prompts. **Enforce permissions in Hermes, your Git host and your deployment platform.**

## Optional integrations

- **T3 Code.** When Hermes launches a thread through T3 tools, Resident follows it with the local `t3` CLI. Questions and results return to the original session. SQLite keeps the watch across gateway restarts.
- **T3 CI fixes.** With `allow_pr: true` and `ci_fixes: true` on a repo, Resident can ask the original worker to fix failing checks and push to its own PR branch. Text **status** to see the current fix round. CI and review share a limit of two automatic attempts per job.
- **T3 pull request review.** Set `review: true` to request a second model’s review. This can spend model credits and ask the original worker to **push fixes** up to twice. Leave both automatic fix paths off to avoid follow-up pushes. Resident itself has no merge command.
- **Intake.** Schedule checks for failed CI on `main`, labeled issues, or failed production deployments. Nothing is scheduled by installing the plugin.
- **Chat controls.** The optional `hermes-one-turn` plugin handles `bubbles on`, `bubbles off` and `bubbles 1` through `bubbles 5`. Hermes’s own steer mode can fold double texts into a running turn.

See the [configuration guide](DESIGN.md#optional-settings) for prerequisites, limits and troubleshooting.

## Replay the demo

[Download the v0.8.0 replay](https://github.com/raitoxlol/resident/releases/download/v0.8.0/Resident-Replay.zip) and unpack it. Run the following in the extracted `Resident-Replay` folder with Git, Node.js 20+ and [uv](https://docs.astral.sh/uv/) installed.

```sh
uv run --no-project --with-requirements requirements.txt python -B replay.py
```

The replay includes the plugin and a sample app. It creates eight worktrees, exercises a failing shortcut test, counts SQLite queries and restarts the queue with a recap waiting. GitHub, T3 and chat responses are simulated. You can try it without configuring Hermes or paying for model calls. The [Hermes integration test](#development) separately exercises the actual Kanban dispatcher.

## Development

```sh
git clone https://github.com/raitoxlol/resident.git
cd resident
python -m pip install pytest PyYAML
python -m pytest -q tests
hermes plugins validate .
```

The unit tests run offline without Hermes. Validation requires the Hermes CLI. For a full integration check, run `python tests/hermes_smoke.py` with the Python environment that contains Hermes. It uses an isolated board, a temporary repository and the real dispatcher. A test callback supplies the work in place of a paid model. For bug reports, include your Hermes version and a minimal reproduction. Remove phone numbers, credentials and private chat content.

[MIT](LICENSE) · Built by [raitoxlol](https://github.com/raitoxlol) · Artwork includes [GitHub Octicons](assets/octicons-LICENSE.txt)
