# How Resident works

Resident keeps the connection between a chat and the work it started. Hermes owns the conversation, permissions, worker execution and model choice. Your profile’s `SOUL.md` controls tone and delegation preferences.

## Compatibility

The public release was exercised with Hermes Agent `1.0.0+448.g8444758` on Linux. The plugin uses Python’s standard library and POSIX file locks. Native Windows is unsupported. The offline test suite covers Python 3.11 through 3.14.

Use a trusted profile with in-process plugins. Separate plugin hosts lack the live gateway object needed for status, automatic reactions and the T3 polling loop. Gateway authorization, session routing, process detection and reaction handling depend on internal Hermes interfaces. `hermes plugins validate .` flags private APIs. Check these features after a Hermes upgrade. A managed worker in a separate process may lack access to the adapter for `resident_react`.

**Trust and storage**

- Hermes authorizes inbound messages. Resident checks the sender against its roster for chat tools and shortcuts. A roster spans the configured platforms. Keep it to Photon unless you trust the same identities everywhere. Use DMs for private jobs. Kanban jobs are shared within a chat and thread. T3 delivery uses the exact gateway session key.
- The roster controls Resident’s tools. It cannot restrict other Hermes tools, independently launched agents or repository permissions. Keep command approvals and branch protection appropriate for the work. An owner role is not a standing instruction to ship.
- The profile’s `plugin-data/resident/` directory stores SQLite files, chat and thread identifiers, job titles, PR links, result excerpts, intake settings and the pause flag. Protect it like message history. Hermes also stores Kanban tasks and session history separately. Uninstalling the plugin can leave data behind.
- Resident adds no analytics. Chat text, job descriptions and results can reach providers already configured in Hermes and T3. Review mode sends the PR link and title to another model. Intake uses local logins as described below.

## Two paths back to chat

### Hermes Kanban

1. The agent calls `resident_background` with a goal and optional details. Resident creates a blocked Kanban task, records the chat and asks Hermes to set a `wake` subscription.
2. Resident releases the task. If the switch fails, the board’s normal subscription is the fallback. The gateway’s Kanban dispatcher needs to be running and the assigned profile needs model access.
3. `resident_steer` adds a comment to a job from the same chat and thread. On a new turn, Resident refreshes up to five open Kanban entries and supplies them as context. A wake on completion lets the agent summarize the result.

### T3 Code

Configure T3 tools in Hermes and sign the gateway’s local `t3` CLI into the same environment. Resident observes launch, delegate, create and send calls, including Executor’s T3 app. It does not start a coding worker on installation.

One gateway poller per profile checks open threads roughly every 15 seconds. An open question is visible in `status` even while its delivery is pending. Resident retries the question until Hermes accepts it or the question clears. On a roster member’s next turn, up to five active work threads from this session appear in the model context. Private thread IDs stay out of the shortcut replies.

When work ends, one SQLite transaction closes the watch and saves a report. If Hermes is unavailable, the next poll retries that saved report before inspecting live threads. A retry never needs to reread the thread or launch another review. Each attempt holds a five-minute claim so other pollers can recover from a crash. A crash after acceptance but before recording it can still cause a duplicate. Acceptance means Hermes queued a turn. Photon delivery and read receipts are separate.

Resident clears the queued text on acceptance. Pending reports persist across restarts until accepted. The poller removes accepted report summaries older than 24 hours. It records expired watches quietly after 15 minutes without a run or 24 hours without thread data. Text `catch up` for recent outcomes across T3 and Kanban, newest first. Kanban uses the board’s completion time when available and otherwise the time Resident observed completion. Existing undated history is excluded. The recap displays titles, states and PR links only.

With review enabled, a linked PR starts a reviewer in the same T3 project. Claude workers use Codex with `gpt-6.2-sol`. Other workers use `claudeAgent` with `claude-opus-5-5`. You need access to those providers for that path. A final `VERDICT: fix: …` can send changes back to the original worker for up to two rounds. A final `VERDICT: ship` prompts the chat agent to ask the owner. An unavailable or interrupted review is reported as unreviewed. Check the PR and its CI before approving.

## Optional settings

Add these keys under `plugins.entries.resident.settings` as needed. All are optional.

```yaml
assignee: worker           # existing Kanban worker profile, defaults to kanban.default_assignee
t3_bin: /absolute/path/to/t3
review: false
repos: [example/project]
issue_label: resident
discover_repos: false
executor_fallback: false
```

For double texts, set `display.busy_input_mode: steer` and `display.busy_steer_ack_enabled: false` in the profile configuration. This affects all chats in that profile. The optional bubbles shortcut depends on the separate `hermes-one-turn` plugin.

### Intake checks

After the plugin has loaded, run the desired command from a heartbeat or scheduler with the same profile and credentials. Replace `PROFILE` with the profile directory. Output is intended for your agent. Treat issue titles and other repository content as untrusted data.

```sh
python3 PROFILE/plugins/resident/intake.py ci
python3 PROFILE/plugins/resident/intake.py issues
python3 PROFILE/plugins/resident/intake.py vercel
```

- CI and issues use authenticated `gh`. With empty `repos`, both stay idle unless `discover_repos: true` enables discovery of recently pushed repositories. CI looks at ten recent runs on `main`. Issues checks ten open issues with the chosen label.
- Vercel checks up to 40 recent production deployments across the active team, independently of `repos`. It uses the local Vercel CLI login. `executor_fallback: true` also permits the profile’s Executor login to query the Vercel integration if the first request fails.
- The first two distinct failing SHAs or deployment IDs per workflow or project produce alerts. A third produces one `FROZEN` alert. A successful run or ready deployment clears that record. These are observed failures, not proof that somebody attempted a fix. Labeled issues are reported once while they remain in the open result set.
- An owner’s `STOP` suppresses intake and new automatic work. It tells the chat agent to interrupt running T3 work in the current session. It cannot guarantee cancellation, undo a push or stop a Kanban worker already in flight.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `status` gets a conversational reply | Confirm the plugin is enabled in the receiving profile, Photon’s sender matches the roster, and the gateway allows that sender. |
| A job stays blocked or ready | Inspect `hermes kanban`, the worker profile, the dispatcher and gateway logs for `resident` warnings. |
| T3 finished but the reply never arrived | Confirm the gateway can run `t3 thread show` and `allow_gateway_injection` is true. Check that the originating session is reachable. |
| A poll vote disappears | Reply in plain text. Some Spectrum builds reject empty poll titles. The [optional local patch](patches/photon-empty-poll-title.diff) documents a workaround for affected builds. Installation never edits Photon. |
