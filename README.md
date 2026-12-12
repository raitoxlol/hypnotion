![Resident for Hermes Agent and iMessage. Text the task. Get the result.](assets/cover.png)

# Resident

[![Tests](https://github.com/raitoxlol/resident/actions/workflows/tests.yml/badge.svg)](https://github.com/raitoxlol/resident/actions/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-MIT-ff6746)](LICENSE)
[Releases](https://github.com/raitoxlol/resident/releases) · [How it works](DESIGN.md) · [Report a problem](https://github.com/raitoxlol/resident/issues)

Resident is a Hermes Agent plugin for following long jobs from iMessage. Hand something off, keep chatting, and get the result in the conversation where you asked. Your agent keeps its usual voice.

> **You**  Check the release notes against the last three PRs in the background.
>
> **Hermes**  I’ll check all three.
>
> **You**  status
>
> **Resident**  • Check release notes: running
>
> **Hermes**  Two entries match. The third PR also changed the default timeout to 30 seconds. I added that to the draft.

*Example conversation.* The `status` reply comes straight from the job records without a model call.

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

Use a Linux or macOS Hermes gateway with Photon already receiving iMessages. You’ll need a working Hermes Kanban worker for background jobs. You can use Resident without T3 Code, GitHub, Vercel or a separate memory provider.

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

**3. Restart** the gateway when it’s idle. For a managed gateway, run `hermes gateway restart`. Text **status**. A new installation should reply **Nothing running.**

Try “Use resident_background to draft a three-item release checklist. Don’t change any files.” Then ask “Add a rollback check to that job.” Hermes posts your follow-up as a comment for the worker. The worker needs to read it before it finishes.

## From your phone

| Send | What happens |
| --- | --- |
| `status` or `what’s running` | Shows tracked work, pending decisions, reports waiting for Hermes, and whether new work is paused. |
| `catch up` or `what did I miss?` | Adds up to five outcomes from this chat over the last 24 hours, including PR links. Neither shortcut uses a model. |
| A request that takes a while | On supported adapters, 👀 appears after six seconds and ✅ marks the end of the chat turn. The background job may still be working. |
| `STOP` | An owner pauses new Resident jobs, intake, reviews and automatic fixes across the profile. Work already running can continue. |
| `RESUME` | An owner lifts the pause. |

Owners and members can both start and steer jobs. Use trusted senders only. Everyone in a group can see replies in that group. Resident asks for owner approval before merges and deployments through prompts. **Enforce permissions in Hermes, your Git host and your deployment platform.**

## Optional integrations

- **T3 Code.** When Hermes launches a thread through T3 tools, Resident follows it with the local `t3` CLI. Questions and results return to the original session. SQLite keeps the watch across gateway restarts.
- **Pull request review.** Set `review: true` to request a second model’s review. This can spend model credits and ask the original worker to **push fixes** up to twice. Leave it off for read-only use. Resident itself has no merge command.
- **Intake.** Schedule checks for failed CI on `main`, labeled issues, or failed production deployments. Nothing is scheduled by installing the plugin.
- **Chat controls.** The optional `hermes-one-turn` plugin handles `bubbles on`, `bubbles off` and `bubbles 1` through `bubbles 5`. Hermes’s own steer mode can fold double texts into a running turn.

See the [configuration guide](DESIGN.md#optional-settings) for prerequisites, limits and troubleshooting.

## Development

```sh
git clone https://github.com/raitoxlol/resident.git
cd resident
python -m pip install pytest
python -m pytest -q tests
hermes plugins validate .
```

The tests run offline without Hermes. Validation requires the Hermes CLI. For bug reports, include your Hermes version and a minimal reproduction. Remove phone numbers, credentials and private chat content.

[MIT](LICENSE) · Built by [raitoxlol](https://github.com/raitoxlol)
