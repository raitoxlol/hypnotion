[![hypnotion — Go to sleep with a hypothesis. Wake up with a pull request. Watch the one-minute demo.](assets/cover.png)](https://www.raitox.tech/hypnotion#film)

# hypnotion

[![Tests](https://github.com/raitoxlol/hypnotion/actions/workflows/tests.yml/badge.svg)](https://github.com/raitoxlol/hypnotion/actions/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-MIT-ffd538)](LICENSE)

**The rubber duck that texts back.** Hypnotion is an open-source [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin. From iMessage you can hand off a draft, ask a worker to fix a bug, queue up to eight independent code changes or schedule recurring work. Questions, test results and pull request links come back to the conversation that started the work.

[What you can text](#what-you-can-text) · [Powerful crons](#powerful-crons) · [Shortcuts](#from-your-phone) · [Quick guide (PDF)](https://www.raitox.tech/media/hypnotion/Hypnotion-Quick-Guide.pdf) · [Install](#get-started) · [Upgrade from Resident](#moving-from-resident) · [Watch 60s in 16:9](https://github.com/raitoxlol/hypnotion/releases/download/v1.0.0/Hypnotion-16x9.mp4) · [Watch 30s](https://github.com/raitoxlol/hypnotion/releases/download/v1.0.0/Hypnotion-X.mp4) · [Replay locally](#replay-the-demo)

> **You, last night**  Max, test Ctrl K on Windows. If it’s broken, fix it and open a PR. Prep the demo brief and draft a team update too.
>
> **You**  Put Windows first in the brief.
>
> **Max**  Updated the brief. The shortcut test and team draft are still running.
>
> **Max, 7 AM**  Ctrl K opens search on Windows now. The test passed. PR #42 is ready for your review. The brief is ready and the team note is still a draft.

In this example, Max is a Hermes Agent with a coding project and pull requests enabled. [Watch the captioned film](https://www.raitox.tech/hypnotion#film) or [try the example replies](https://www.raitox.tech/hypnotion#shortcuts) without connecting your phone.

## What you can text

Use your own words. Include the source material, the result you want and a way to check it. Workers receive a brief and follow-up comments. Include anything they need from earlier in the conversation. The examples below use `team/web` as a configured repository.

| Task | Example iMessage | What happens |
| --- | --- | --- |
| [Prepare a brief](DESIGN.md#general-background-work-with-hermes-kanban) | “Group these customer comments by issue. Give me three bullets and a quote for each.” | Hermes assigns the brief to a background worker. You can keep chatting while it prepares the summary. |
| Change one job | “Put Windows first in the brief. Leave the team draft alone.” | Hermes adds your follow-up to the matching Kanban task in this chat. The other jobs keep their instructions. |
| [Fix a bug](DESIGN.md#engineering-queue) | “In team/web, fix Ctrl K on Windows. Check that Command K still works on Mac. Keep it local.” | A worker gets its own Git worktree. Hypnotion checks the branch for a new commit and reports the result or blocker. |
| [Answer a worker](DESIGN.md#hermes-workers) | “For the CSV export, use UTC. Resume the job.” | An owner can answer a Hermes coding worker waiting for input and release that same task. A plain comment leaves it paused. |
| Run independent changes together | “In team/web, fix duplicate invites and add keyboard search. Test each separately.” | Queue 2–8 changes, each on its own branch. The last result triggers one recap with outcomes, blockers and any shared files Hypnotion could identify. |
| Open a pull request | “In team/web, fix quoted CSV fields. Add a regression test and open a PR.” | With PRs enabled, the worker can push its branch. Hypnotion checks the PR against its assigned branch and base, looks up GitHub checks and returns the link. |
| [Filter T3 Code alerts](DESIGN.md#direct-t3-alerts) | “Only tell me when T3 needs me.” | In the owner’s private chat, keep questions, approvals and failures while suppressing routine completions. Approvals stay in T3. |

### Try it without a coding project

- **Meeting notes.** “From these notes, list the decisions and make a checklist with an owner and deadline for each task. Mark anything missing as unknown.”
- **Compare two documents.** “Compare these two drafts of the launch plan. List the dates that moved and quote both versions.” Provide the drafts or paths the worker can read.
- **Draft a reply.** “Use these support notes to draft a response under 100 words. Leave it in this chat for me to edit.”

These are examples of work Hermes can delegate. The worker uses its own tools and permissions. Hypnotion tracks the job and routes your replies. Use a private chat for private material.

## Powerful crons

In a private iMessage with your agent, give the job a name, a time and a result you want.

> **You**  Every weekday at 8:15 AM Tokyo time, send me a brief on the work in this chat. Only text if something changed. Call it morning.
>
> **You**  `cron skip morning`
>
> **Hypnotion**  Skipped the next run.<br>
> morning · brief · next 2027-01-06 08:15 Asia/Tokyo

In this example you skipped Tuesday on Monday afternoon. The next brief is Wednesday. [Try the controls](https://www.raitox.tech/hypnotion#crons) or run `python -B tests/cron_replay.py` in a checkout to replay that week with a simulated clock.

| Text your agent | What happens |
| --- | --- |
| “In 30 minutes, remind me to check the Windows build.” | One reminder in this chat. |
| “Every Friday at 4 PM Tokyo time, draft release notes from the week’s merged PRs in team/web. Link each PR. Keep it a draft.” | A Kanban worker with repository access prepares the draft. If last Friday’s task is still open, this run skips it. |
| “Every 20 minutes, check the Windows workflow on main in team/web. Tell me about new failures.” | Hypnotion checks recent GitHub Actions runs. The same failing revision stays quiet. |
| “Weekdays at noon in Tokyo, tell me about new issues labeled urgent in team/web.” | Get links to newly observed open issues matching the label. |
| “Every 15 minutes, alert me if production fails for the dashboard project on Vercel.” | Get new deployment failures. The check has no redeploy step. |
| “On the first of each month at 9 AM UTC, regenerate the CLI reference in team/web. Run the docs build. Keep it local. Stop after three runs.” | The coding queue checks the project and acceptance criteria each time. You can also schedule 2–8 independent changes as a batch. |

**Try a time before saving it.** Ask “Preview the next three runs for `15 8 * * MON-FRI` in Asia/Tokyo.” You can change the time later, ask to skip missed runs after downtime, or limit the number of automatic runs. By default the gateway catches up once after downtime.

| Text this exact command | Result |
| --- | --- |
| `crons` · `cron help` | List this chat’s schedules or get an example. |
| `cron show morning` · `cron history morning` | See the task, next time and limits, or the last five runs. |
| `cron skip morning` · `cron run morning` | Skip the next occurrence or request one extra run without moving the regular time. |
| `cron pause morning` · `cron resume morning` | Hold this schedule or resume at its next future time. |
| `cron remove morning` | Delete the schedule and its history. Work already handed off can finish. |

These exact controls use local records without calling a model. **Only an owner in the original private chat** can manage a schedule. Enable [gateway injection](#get-started) and keep the gateway running. No schedules are enabled on install. Briefs, reminders and alerts use your configured Hermes model to write the reply. Worker and coding jobs use their usual permissions and can incur costs. GitHub and Vercel need [their own setup](DESIGN.md#intake-checks).

[Schedule formats, job fields and restart behavior](DESIGN.md#schedules)

## How it works

Photon carries iMessages. Hermes handles the conversation, chooses tools and assigns workers. Hypnotion remembers which chat started each job, including after a gateway restart. It saves coding reports and retries them if Hermes is unavailable.

- **Members and owners** can start and steer background jobs with a running Hermes Kanban dispatcher. Workers need access to the files or services you ask them to use.
- **Owners** can queue changes in configured repositories. Two coding jobs can run at once by default. Set `code_slots` from 1 to 8. Queue related edits as one job. If any item in a batch is invalid or duplicates active work, the entire batch stays out of the queue.
- **Publishing is optional.** The default request is a local commit. To request a PR, set `allow_pr: true`, provide GitHub access and push permission, then explicitly ask for one. Hypnotion has no merge or deploy command. [Review, automatic fixes, scheduled checks and direct T3 alerts](#optional-integrations) each need separate setup.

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

For example, “Reduce database reads on the projects page. Measure the same 100 projects before and after. Verify that all 100 still appear.” The [performance playbook](DESIGN.md#verification) asks for comparable measurements. The count also gives the worker a way to catch a speedup caused by returning fewer projects.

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

Send these short messages in the conversation where you started the work. [See sample replies](https://www.raitox.tech/hypnotion#shortcuts). The exact lookups `status`, `catch up`, `proof` and `batch status` (when a batch exists) use local records without a model call.

| Send | What happens |
| --- | --- |
| `status` or `what’s running` | Shows tracked work, pending decisions, reports waiting for Hermes, and whether new work is paused. |
| `batch status` or `what’s ready?` | Shows the latest active or recent batch in request order, including queued items, blockers and PR links. At completion it flags shared paths for inspection. |
| `catch up` or `what did I miss?` | Adds up to five recent outcomes from the past 24 hours in this chat, with PR links when available. |
| `proof` | Shows up to two [factory reports](#run-a-software-factory) from the past 24 hours. Each shows the worker’s before, check and after observations or an evidence gap. |
| `T3 status` or `what needs me?` | With [private T3 updates](DESIGN.md#direct-t3-alerts) enabled, check activity or ask which items need your attention. |
| `mute T3` / `unmute T3` | Silence or restore direct T3 alerts. You can still ask for status while muted. |
| A request that takes a while | On supported adapters, 👀 appears after six seconds and ✅ marks the end of the chat turn. The background job may still be working. |
| `STOP` | An owner pauses new Hypnotion jobs, schedules, intake, reviews and automatic fixes across the profile. Work already running can continue. |
| `RESUME` | An owner lifts the pause. Schedules skip dates missed during STOP. Individually paused schedules remain paused. |

Use trusted senders only. Everyone in a group can see replies in that group. Instructions to keep work local and ask before merging or deploying are prompts. **Enforce permissions in Hermes, your Git host and your deployment platform.**

## Optional integrations

- **T3 Code.** When Hermes launches a thread through T3 tools, Hypnotion follows it with the local `t3` CLI. Questions and results return to the original session. SQLite keeps the watch across gateway restarts.
- **Work you start in T3.** [Opt in to private iMessage updates](DESIGN.md#direct-t3-alerts) for questions, approvals, failures, long runs and pull requests. Your Hermes agent decides what deserves a text and writes it in your existing conversation. Ask “what needs me?” or “what did it do?” for a conversational answer. Text “only tell me when T3 needs me” to save routine updates for later.
- **T3 CI fixes.** With `allow_pr: true` and `ci_fixes: true` on a repo, Hypnotion can ask the original worker to fix failing checks and push to its own PR branch. Text **status** to see the current fix round. CI and review share a limit of two automatic attempts per job.
- **T3 pull request review.** Set `review: true` to request a second model’s review. This can spend model credits and ask the original worker to **push fixes** up to twice. Leave both automatic fix paths off to avoid follow-up pushes. Hypnotion itself has no merge command.
- **[Scheduled checks](DESIGN.md#intake-checks).** Ask your agent to [schedule checks](#powerful-crons) for failed GitHub Actions runs on `main`, open issues with a chosen label or failed Vercel production deployments. These checks report findings to your agent. Installation creates no schedule, and a deployment alert never triggers a redeploy on its own.
- **Chat controls.** The optional `hermes-one-turn` plugin handles `bubbles on`, `bubbles off` and `bubbles 1` through `bubbles 5`. Hermes’s own steer mode can fold double texts into a running turn.

See the [configuration guide](DESIGN.md#optional-settings) for prerequisites, limits and troubleshooting.

## Replay the demo

[Download the latest replay](https://github.com/raitoxlol/hypnotion/releases/download/v1.1.0/Hypnotion-Replay.zip) and unpack it. Run the following in the extracted `Hypnotion-Replay` folder with Git, Node.js 20+ and [uv](https://docs.astral.sh/uv/) installed.

```sh
uv run --no-project --with-requirements requirements.txt python -B replay.py
```

For the schedule example alone, run `python -B hypnotion/tests/cron_replay.py` with Python 3.11+ and timezone data. It uses only local fixtures. For T3 alerts, run `python -B demo/alerts.py` with Python 3.11 or newer. It shows how Hermes skips a question that you’ve already answered.

The full replay runs the released plugin locally. It routes the Windows follow-up to the brief, reopens the database with three jobs still tracked and drops a question you already answered. It previews a week of scheduled briefs, skips a day and suppresses an unchanged report after a restart. It also creates eight worktrees, runs a shortcut test before and after the fix, counts SQLite queries and recovers a pending recap. Kanban, GitHub, Vercel, T3, workers and chat delivery use fixtures. You can try it without configuring Hermes or paying for model calls. The [Hermes integration tests](#development) separately exercise the actual Kanban dispatcher, gateway and agent loop.

## Development

```sh
git clone https://github.com/raitoxlol/hypnotion.git
cd hypnotion
python -m pip install pytest PyYAML
python -m pytest -q tests
hermes plugins validate .
```

The unit tests run offline without Hermes. Validation requires the Hermes CLI. Two optional checks run in a Python environment that contains Hermes.

- `python tests/hermes_smoke.py` exercises the real dispatcher on an isolated board and temporary repository. A test callback supplies the work. It also checks the owner’s reply route for a scheduled worker and prevents overlapping runs.
- `python tests/hermes_alerts_smoke.py` runs the gateway and agent loop with a simulated model and a recording Photon adapter. It checks the conversation, silent replies, tool blocking, stale alerts and simultaneous reminders without sending real texts.

For bug reports, include your Hermes version and a minimal reproduction. Remove phone numbers, credentials and private chat content.

## Artwork

Meet Duk, the crystal rubber duck with a chat bubble for a wing. [Download the full kit](https://github.com/raitoxlol/hypnotion/releases/download/v1.0.0/Hypnotion-Brand-Geist.zip) with the animated Blender scene and launch cards, or use the [minimal 2D SVGs, wordmarks and icons](assets/README.md).

[MIT](LICENSE) · [Releases](https://github.com/raitoxlol/hypnotion/releases) · [Report a problem](https://github.com/raitoxlol/hypnotion/issues) · Built by [raitoxlol](https://github.com/raitoxlol)
