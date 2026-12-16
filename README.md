[![hypnotion — Go to sleep with a hypothesis. Wake up with a pull request. Watch the one-minute demo.](assets/cover.png)](https://www.raitox.tech/hypnotion#film)

# hypnotion

[![Tests](https://github.com/raitoxlol/hypnotion/actions/workflows/tests.yml/badge.svg)](https://github.com/raitoxlol/hypnotion/actions/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-MIT-ffd538)](LICENSE)

**The rubber duck that texts back.** Hypnotion is an open-source plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent). Text your agent a task, change the plan with a follow-up and put your phone away. When a worker needs a decision or finishes, Hermes can text you first in the same conversation. Open jobs survive a gateway restart.

[Install](#get-started) · [Upgrade from Resident](#moving-from-resident) · [Try the conversation](https://www.raitox.tech/hypnotion) · [Watch 60s in 16:9](https://github.com/raitoxlol/hypnotion/releases/download/v1.0.0/Hypnotion-16x9.mp4) · [Watch 30s](https://github.com/raitoxlol/hypnotion/releases/download/v1.0.0/Hypnotion-X.mp4) · [Replay locally](#replay-the-demo)

> **You, last night**  hey max, usual demo prep?
>
> **Max**  Yep. 3 bullets. Quotes first.
>
> **You**  focus the brief on Windows
>
> **Max**  Got it. Windows first.
>
> **Max, 7 AM**  Morning. Caught a demo bug. The fix is ready.

The [captioned film](https://www.raitox.tech/hypnotion#film) illustrates a configured Hermes profile called Max. Three jobs run in parallel. By morning, the brief, an unsent team update and a fix for review are in the original chat. [Scheduled checks](DESIGN.md#intake-checks), pull requests and T3 Code review are opt-in. You choose what ships.

**Already using T3 Code?** [Private updates](DESIGN.md#direct-t3-alerts) let your agent pass on a worker’s question, skip routine completions and answer “what did it do?” about the last result. Approvals stay in T3.

## How it works

Your Hermes chat, model, memory, skills and tools stay in place. Hypnotion runs inside the gateway. It keeps track of the work the conversation started, routes questions back while workers are busy and saves the results across restarts.

| You want to | What runs it |
| --- | --- |
| Text the agent you already use | Photon carries iMessages. Hermes authorizes the sender and handles the conversation. |
| [Prepare a brief or draft an update](DESIGN.md#general-background-work-with-hermes-kanban) | Hermes assigns a Kanban worker. Hypnotion ties the job to this chat so a follow-up can reach it and a result can come back here. |
| Hand off 2–8 independent changes | Hypnotion checks the whole list and queues it. Your Hermes Kanban worker profile can run each change in a separate Git worktree. |
| See what’s ready | Ask Hermes about the latest batch, or text `batch status` for a local report with progress, PR links and blockers. |
| Get a second review or retry a failed check | An optional T3 Code project can run a reviewer and send bounded fixes back to the original worker. |

## Moving from Resident

**Enable only one of Resident and Hypnotion.** If you ran v0.9 or earlier, keep the existing profile and its data. When the gateway is idle, stop it and back up the profile’s config and `plugin-data/resident/`. Disable the old tools and plugin before installing Hypnotion.

```sh
hermes tools disable --platform photon resident
hermes plugins disable resident
```

Copy the `plugins.entries.resident` settings and permissions to `plugins.entries.hypnotion`. Then use the install commands below. Change any scheduled path from `plugins/resident/intake.py` to `plugins/hypnotion/intake.py` and replace explicit `resident_*` tool names with `hypnotion_*` in your instructions. Start the gateway and send `status` before resuming work.

Hypnotion uses an existing Resident data directory in place. Your pause flag, pending reports, open jobs and alert preferences stay together. [Upgrade details and recovery](DESIGN.md#upgrading-a-resident-profile)

## Get started

Use a Linux or macOS Hermes gateway with Photon already receiving iMessages. General background jobs need a configured Hermes worker profile and a running Kanban dispatcher. Native coding jobs also need Git. T3 Code is optional.

**1. Install** in the profile that handles your messages.

```sh
hermes plugins install raitoxlol/hypnotion --enable
hermes tools enable --platform photon hypnotion
```

**2. Add an owner** in that profile’s `config.yaml`. Merge these keys into your existing `plugins` section. Replace the phone number. For general tasks, keep `platforms` and `roster` under `settings`. For coding, add `code_slots` and `code_projects` and replace the repository name, absolute local path and base. Use the primary checkout and a local branch that already exists.

```yaml
plugins:
  isolation: in_process
  entries:
    hypnotion:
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

Authorize the sender in Hermes as well. The `in_process` setting applies to every plugin in that profile. Use a trusted profile. Gateway injection lets Hermes report back to the conversation. By default, native jobs use the configured Kanban assignee and the `default` board. The worker uses its own profile, model, permissions and credits. Only connect trusted projects and workers. The [configuration guide](DESIGN.md#engineering-queue) covers shared boards, worker limits and supported Hermes interfaces.

**3. Restart** the gateway when idle with `hermes gateway restart`. Try “Draft a checklist for tomorrow’s demo in the background.” Follow up with “Focus on Windows” and ask “what’s running?”

For a coding project, start with two local changes on a test repository. Try “In team/web, fix the CSV quoting bug and add keyboard search. Keep both local and test each one.”

Ask **what’s ready?** while they work. Hypnotion sends one recap when both finish. If a worker asks you something, answer in the same conversation. Hermes can send that answer back to the waiting card.

To request PRs, enable `allow_pr` for the project, authenticate `gh` on the gateway and give the worker permission to push. Say which changes to publish. You decide what merges. A shared file is a reason to inspect two changes together. It doesn’t prove a conflict.

**Adding a T3 project?** Existing entries keep using T3. For a new one, set `runner: t3` and use your T3 project ID or path in `project`. A batch can span repositories and use both runners.

## Run a software factory

For a bug fix, ask “Fix the Safari login loop. Show me the failing case and the same case after the fix.” Hypnotion sends the worker a bugfix playbook. Features, refactors and performance changes get different verification instructions, inspired by [Poteto’s pstack](https://github.com/cursor/plugins/tree/main/pstack).

To require a record of what changed, copy the [factory directory](factory) into a trusted location, set the repository owner and name in [factory.yaml](factory/factory.yaml) and add its absolute directory to the matching project.

```yaml
code_projects:
  team/web:
    runner: hermes
    project: /path/to/web
    base: main
    factory: /path/to/trusted/factory
```

Restart or reload the plugin. The [foreman](factory/workers/foreman/worker.md) guides one worker through four stages. Hypnotion matches the worker’s evidence to the local commit or PR head before it hands the change to a reviewer. Missing or stale evidence comes back as a gap.

> **You**  proof
>
> **Hypnotion**  team/web · Fix Safari login · local commit 83cf20ad
>
> bugfix · 83cf20ad · worker reported
>
> Before — Safari redirected back to login three times
>
> Check — pytest tests/test_login.py
>
> After — One redirect to the dashboard

*Illustrative output.* Hypnotion checks Git and GitHub directly. Test observations come from the worker. This supports a [linear subset](DESIGN.md#factory-blueprints) of [Open Factory Spec 0.1](https://github.com/warpdotdev/open-factory-spec/blob/main/SPEC.md).

## From your phone

| Send | What happens |
| --- | --- |
| `what’s ready?` or `how’s the batch?` | Shows the latest active or recent batch, including shared paths at completion. Use `batch status` for an instant report when a batch exists. |
| `status` or `what’s running` | Shows tracked work, pending decisions, reports waiting for Hermes, and whether new work is paused. |
| `proof` | Shows up to two recent factory results in this chat, including the baseline, check and result when available. No model call. |
| `catch up` or `what did I miss?` | Adds up to five outcomes from this chat over the last 24 hours, including PR links. Use `catch up` for an instant report. |
| A request that takes a while | On supported adapters, 👀 appears after six seconds and ✅ marks the end of the chat turn. The background job may still be working. |
| `STOP` | An owner pauses new Hypnotion jobs, intake, reviews and automatic fixes across the profile. Work already running can continue. |
| `RESUME` | An owner lifts the pause. |

Owners can queue code changes and steer Hermes coding jobs. Members can start and steer general background jobs. Use trusted senders only. Everyone in a group can see replies in that group. Hypnotion asks for owner approval before merges and deployments through prompts. **Enforce permissions in Hermes, your Git host and your deployment platform.**

## Optional integrations

- **T3 Code.** When Hermes launches a thread through T3 tools, Hypnotion follows it with the local `t3` CLI. Questions and results return to the original session. SQLite keeps the watch across gateway restarts.
- **Work you start in T3.** [Opt in to private iMessage updates](DESIGN.md#direct-t3-alerts) for questions, approvals, failures, long runs and pull requests. Your Hermes agent decides what deserves a text and writes it in your existing conversation. Ask “what needs me?” or “what did it do?” for a conversational answer. Text “only tell me when T3 needs me” to save routine updates for later.
- **T3 CI fixes.** With `allow_pr: true` and `ci_fixes: true` on a repo, Hypnotion can ask the original worker to fix failing checks and push to its own PR branch. Text **status** to see the current fix round. CI and review share a limit of two automatic attempts per job.
- **T3 pull request review.** Set `review: true` to request a second model’s review. This can spend model credits and ask the original worker to **push fixes** up to twice. Leave both automatic fix paths off to avoid follow-up pushes. Hypnotion itself has no merge command.
- **Intake.** Schedule checks for failed CI on `main`, labeled issues, or failed production deployments. Nothing is scheduled by installing the plugin.
- **Chat controls.** The optional `hermes-one-turn` plugin handles `bubbles on`, `bubbles off` and `bubbles 1` through `bubbles 5`. Hermes’s own steer mode can fold double texts into a running turn.

See the [configuration guide](DESIGN.md#optional-settings) for prerequisites, limits and troubleshooting.

## Replay the demo

[Download the latest replay](https://github.com/raitoxlol/hypnotion/releases/download/v1.0.0/Hypnotion-Replay.zip) and unpack it. Run the following in the extracted `Hypnotion-Replay` folder with Git, Node.js 20+ and [uv](https://docs.astral.sh/uv/) installed.

```sh
uv run --no-project --with-requirements requirements.txt python -B replay.py
```

For a shorter example, run `python -B demo/alerts.py` with Python 3.11 or newer. It shows how Hermes skips a question that you’ve already answered.

The full replay runs the released plugin locally. It routes the Windows follow-up to the brief, reopens the database with three jobs still tracked and drops a question you already answered. It also creates eight worktrees, runs a shortcut test before and after the fix, counts SQLite queries and recovers a pending recap. Kanban, GitHub, Vercel, T3, workers and chat delivery use fixtures. You can try it without configuring Hermes or paying for model calls. The [Hermes integration tests](#development) separately exercise the actual Kanban dispatcher, gateway and agent loop.

## Development

```sh
git clone https://github.com/raitoxlol/hypnotion.git
cd hypnotion
python -m pip install pytest PyYAML
python -m pytest -q tests
hermes plugins validate .
```

The unit tests run offline without Hermes. Validation requires the Hermes CLI. Two optional checks run in a Python environment that contains Hermes.

- `python tests/hermes_smoke.py` exercises the real dispatcher on an isolated board and temporary repository. A test callback supplies the work.
- `python tests/hermes_alerts_smoke.py` runs the gateway and agent loop with a simulated model and a recording Photon adapter. It checks the conversation, silent replies, tool blocking and stale alerts without sending texts.

For bug reports, include your Hermes version and a minimal reproduction. Remove phone numbers, credentials and private chat content.

## Artwork

Meet Duk, the crystal rubber duck with a chat bubble for a wing. [Download the full kit](https://github.com/raitoxlol/hypnotion/releases/download/v1.0.0/Hypnotion-Brand-Geist.zip) with the animated Blender scene and launch cards, or use the [minimal 2D SVGs, wordmarks and icons](assets/README.md).

[MIT](LICENSE) · [Releases](https://github.com/raitoxlol/hypnotion/releases) · [Report a problem](https://github.com/raitoxlol/hypnotion/issues) · Built by [raitoxlol](https://github.com/raitoxlol)
