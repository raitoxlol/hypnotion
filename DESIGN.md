# How Hypnotion works

Hypnotion keeps the connection between a chat and the work it started. Hermes owns the conversation, permissions, worker execution and model choice. Your profile’s `SOUL.md` controls tone and delegation preferences.

## Compatibility

The public release was exercised with Hermes Agent `1.0.3+481.g3158e07` on Linux. The plugin uses Python’s standard library and POSIX file locks. Native engineering uses the Hermes Kanban database and dispatcher interfaces tested on that build. The optional factory reader uses ruamel.yaml (included in the tested Hermes environment) or PyYAML 6. Native Windows is unsupported. The offline test suite covers Python 3.11 through 3.14.

Use a trusted profile with `plugins.isolation: in_process`. This is a profile-wide setting. Separate plugin hosts lack the live gateway object needed for status, automatic reactions and the engineering poller. Gateway authorization, session routing, process detection, Kanban and reaction handling depend on internal Hermes interfaces. `hermes plugins validate .` flags private APIs. Check these features after a Hermes upgrade. A managed worker in a separate process may lack access to the adapter for `hypnotion_react`.

**Trust and storage**

- Hermes authorizes inbound messages. Hypnotion checks the sender against its roster for chat tools and shortcuts. A roster spans the configured platforms. Keep it to Photon unless you trust the same identities everywhere. Use DMs for private jobs. Kanban jobs are shared within a chat and thread. T3 delivery uses the exact gateway session key.
- The roster controls Hypnotion’s tools. It cannot restrict other Hermes tools, independently launched agents or repository permissions. Keep command approvals and branch protection appropriate for the work. An owner role is not a standing instruction to ship.
- The profile’s `plugin-data/hypnotion/` directory stores SQLite files, chat and thread identifiers, job titles, PR links, result excerpts, intake settings and the pause flag. Protect it like message history. Hermes also stores Kanban tasks and session history separately. Uninstalling the plugin can leave data behind.
- Hypnotion adds no analytics. Chat text, job descriptions and results can reach providers already configured in Hermes and T3. T3 review mode sends the PR link and title to another model. Factory reviews also include the commit, acceptance criteria and worker evidence. Intake uses local logins as described below.

## Upgrading a Resident profile

Use the [one-time upgrade steps](README.md#moving-from-resident) before switching plugins. Stop the old gateway and any scheduled intake checks while switching. Keep a backup of the complete profile data directory, including any SQLite sidecar files. Leave the old plugin disabled. Do not run the two gateways on the same state.

- New profiles use `plugin-data/hypnotion/`. An existing profile with state in `plugin-data/resident/` continues using that directory. This includes the STOP flag, the job, schedule, T3, alert and intake databases, intake settings and the poller lock. The gateway and the standalone intake command use the same selection rule. Empty directories are ignored.
- If both directories contain state, startup stops. Back up both while the gateway is stopped. Identify the live store, move the other outside `plugin-data/` and restart. Do not mix individual database files. Check `status` and `catch up` in the original chat.
- Keep your existing project keys for active work. Branches and Kanban cards created under `resident/` retain their identity. New requests use `hypnotion/`. The evidence reader accepts both the old and new markers, with the same commit and test checks.
- The default issue label on an existing store remains `resident`. Set `issue_label` explicitly to change it. Update scheduled commands to the new install path. A standalone check can use `HYPNOTION_DATA` to point to the profile’s data directory. The former `RESIDENT_DATA` variable remains a fallback.
- To roll back, stop the gateway and disable Hypnotion before restoring the old plugin, settings and matching backup. Check for work started since that backup before requeuing anything.

## Schedules

The plugin exposes `hypnotion_cron` to the Hermes model. [Chat examples and direct controls](README.md#powerful-crons) cover normal use. The tool accepts a JSON object. Start with a preview to see up to three times, including UTC offsets. A preview can omit `job` and never saves anything.

```json
{
  "action": "preview",
  "schedule": "15 8 * * MON-FRI",
  "timezone": "Asia/Tokyo"
}
```

```json
{
  "action": "create",
  "name": "morning",
  "schedule": "weekdays 08:15",
  "timezone": "Asia/Tokyo",
  "repeat": 10,
  "missed": "skip",
  "job": {"kind": "brief", "only_changes": true}
}
```

### Scheduling rules

- Use `create`, `list`, `show`, `update`, `pause`, `resume`, `skip`, `run`, `remove` or `history`. Supply a name except for `list` and `preview`. Names are case-insensitive within the original owner, profile, platform, chat, thread and session. Repeating the same creation returns the existing schedule when its normalized rule and settings match. A different request under the same name requires `update`. An update can replace the time, zone, job, repeat limit or missed-run policy. Supply the complete job when replacing it.
- `schedule` accepts five cron fields (minute, hour, day of month, month, weekday), comma-separated lists, ascending ranges, steps, three-letter English months and weekdays, and Sunday as `0` or `7`. Two restricted day fields match either day. Aliases include `@hourly`, `@daily`, `@weekly`, `@monthly`, `@yearly` and `@weekdays` (09:00 Monday through Friday). `daily 13:45`, `weekends 10:00` and `mon,wed,fri 16:30` are calendar rules too.
- `timezone` is an IANA name. The profile zone is the default, with UTC as fallback. Calendar rules keep local time, skip nonexistent minutes at a spring transition and use the first occurrence of a repeated minute in autumn. An explicit one-time date in a missing hour is rejected. Use an ISO offset to disambiguate a one-time date.
- `every 2h` uses elapsed time from creation. `in 30m` and `2027-06-01T09:00:00+09:00` run once. Relative durations accept minutes, hours, days or weeks, from one minute to 366 days. A day in an interval is exactly 24 hours. The gateway checks every 15 seconds, so allow for polling, load and model latency.
- `repeat` limits scheduled attempts to 1–10,000. Zero is unlimited for recurring jobs. Quiet checks, failed handoffs and an occurrence skipped because the previous worker is busy consume an attempt. Owner skips, missed dates and extra manual runs do not. Setting `repeat` starts a new count. A manual request that coincides with a due time shares that occurrence. A finished schedule needs a new time to run again.
- `missed` defaults to `latest`. After downtime, one due job runs and the cadence continues. `skip` drops an occurrence once it is at least a minute late. A paused schedule skips intervening times when resumed. A one-time date that passes while individually paused must be rescheduled. Profile-wide `STOP` holds dispatch and delivery. `RESUME` drops pending manual requests and scheduled notices, skips elapsed dates and leaves individual pauses in place.

### Jobs and permissions

Only the configured owner in a private chat can manage schedules. Gateway injection must be enabled. An automated turn, delegated agent or webhook cannot create schedules through this tool. The gateway binds each run to the original profile and checks the roster, permissions and job settings again before dispatch. Restart the gateway after editing the roster or project configuration. No operating-system cron entry is needed.

| `job.kind` | Fields and result |
| --- | --- |
| `reminder` | `message` holds up to 4,000 characters. The agent writes a short reminder using that text as data. |
| `brief` | Uses this chat’s current `catch up` report. `only_changes: true` suppresses empty reports and consecutive identical reports, even across restarts. |
| `background` | Supply `goal` and optional `details`. Include the source and expected output. On the default Kanban board Hypnotion creates a blocked task, subscribes the owner to its result and releases it. A previous open task prevents another dispatch of that schedule. |
| `code` | Supply `repo`, `goal` and `acceptance`. Optional `playbook` and `pr` follow the [engineering queue](#engineering-queue). A scheduled PR requires an explicit request and `allow_pr: true`. This can push a branch each run. |
| `batch` | `changes` holds 2–8 independent code requests without the `kind` key. An invalid or already active change keeps the entire batch out of the queue. Normal slot limits and one combined recap apply. |
| `ci` | Optionally narrow [configured checks](#intake-checks) by `repo` and exact `workflow` name. Checks recent completed runs on `main`. |
| `issues` | Optionally select one `repo` or override `label` for this schedule. Reports newly observed open issues matching the label. |
| `vercel` | Optionally limit recent production deployment failures to an exact `project` name on the active team. |

GitHub checks use the configured `repos` list. Selecting a specific `repo` requires an entry in that list, even if discovery is enabled. Discovery only applies to unfiltered repository selection when `repos` is empty. The first check may report existing problems. Each schedule retains its own set of observations, separate from standalone intake. Two overlapping schedules can both report the same event. Replacing the job resets its observations. Filters apply within the [recent results returned by each source](#intake-checks).

### Run history and recovery

The gateway’s elected poller owns dispatch. Remote checks run separately so a slow service cannot hold a reminder. The profile’s `crons.db` stores the full job, owner route, time, counters, per-schedule observations, pending reports and the last 20 attempts per schedule. Protect it like conversation history. `cron history NAME` displays the five most recent entries. The tool’s `history` also returns the scheduled time, actual start and gateway acceptance. Removing a schedule deletes its history and pending messages. It leaves already dispatched work in its normal queue.

A SQLite transaction claims each occurrence and advances the next time before any external work. Three consecutive dispatch failures pause an active schedule. A handoff still unconfirmed after 15 minutes is marked `uncertain` and future runs pause. Inspect existing work before resuming. There is no automatic replay of an uncertain external action.

A `reported` run prepared text. Hypnotion sends Hermes a single-use reference scoped to the owner’s chat. The agent receives the facts as untrusted data in a turn that blocks tool calls. A refused handoff retries the notice alone, starting after 30 seconds and backing off to 15 minutes for up to 24 hours. Further runs of that schedule wait while a retry is pending. `accepted` means the gateway accepted the request. It cannot confirm receipt on the phone. Workers report completion through their usual paths.

## Engineering queue

For one change Hermes calls `hypnotion_code` with a configured `repo`, `goal`, observable `acceptance` criteria, optional `playbook` and optional boolean `pr`. For 2–8 independent changes from one message, it calls `hypnotion_batch` with a `changes` array of those objects. The model selects tools. Keep edits that depend on each other in one job.

1. **Admit the request.** Hypnotion checks the chat, roster owner, pause flag, repo, PR policy and blueprint for every item. A duplicate within the list, a bad item or a matching active job prevents the entire submission. The duplicate key covers session, repository, whitespace-normalized goal and delivery mode. Changing just the acceptance criteria does not update an existing job. Admission happens in one SQLite transaction. Workers can still fail independently after admission.
2. **Start the workers.** The gateway checks permissions and project settings again. Each job gets a unique `hypnotion/…` branch. Set `code_slots` from 1 to 8, default 2, across this profile’s engineering queue. Jobs awaiting input, checks or review occupy a slot. The underlying worker system may impose lower limits. Keep the local base current.
3. **Verify delivery.** For local work, Git must show the assigned branch and a commit beyond its base. Native and factory jobs also need a clean worktree and nonempty diff. For PRs, Hypnotion uses `gh` to find an open, same-repository GitHub PR with the exact head branch and base. It waits up to 15 minutes for pending or absent checks. A passing result needs at least one success and no failed or unfinished checks. Drafts stay out of automatic review. Workers report their own test results.
4. **Report back.** Decisions surface while work continues. A finished item releases its slot immediately. Hypnotion saves each result, then queues one reporting turn when the last item finishes. The turn includes verified delivery states, PR links and short excerpts of the worker reports. The final wording and message bubbles depend on your agent and adapter. This is a historical snapshot. Recheck each PR before merging.

Ask **what’s ready?** in the same conversation for the newest active or recently completed batch in submission order. It includes entries that are still waiting to start. Without a matching batch, the question goes to Hermes as usual. Hypnotion keeps partial batches until they finish and keeps an undelivered recap until Hermes accepts it. Closed batches become eligible for cleanup 24 hours after the last result.

**Shared files.** Hypnotion compares verified commits in the same repository against the configured local base using `git diff --name-only` from the merge base. It counts both sides of renames. It flags up to three shared paths per repo and counts the remainder. Unavailable diffs, non-UTF-8 paths and lists over 512 files or 128 KiB are reported as incomplete. This check is advisory. It does not attempt a merge or run the branches together. Different local and remote base tips can affect the comparison. The full lists and detail excerpts are dropped when the recap is assembled. Shared filenames and the queued message can remain in the profile database.

### Hermes workers

Set `runner: hermes` on each native project. Use the absolute path of a primary, non-bare Git checkout as `project` and an existing local branch as `base`. Hypnotion creates a new branch at that base without switching the checkout. The Hermes dispatcher materializes its own worktree in `.worktrees/` under the repo. Ignore that directory in the project if it is not already ignored. Hermes controls worker limits, cleanup and retries. A ready card may wait if the dispatcher is off or the assignee is at capacity.

Use the profile’s `assignee` setting to select an existing worker. It falls back to `kanban.default_assignee`, then `default`. The worker uses the selected profile’s permissions, tools, provider and model. It receives the job brief and comments. It does not inherit the whole originating conversation. The repo’s optional `board` field selects an existing Kanban board by slug, default `default`. Hermes boards can be shared across profiles. Anyone with board access may see or alter the work. The task brief, comments, results and logs follow Kanban’s own retention.

Hermes can call `hypnotion_steer` to add the owner’s follow-up to an active native coding card in the same session. It can pass `resume: true` with an answer when the worker is blocked for input. A plain comment never releases the card. Other blocks, triage and manual review return to chat for attention on the board. Native PRs get GitHub check reporting. T3 automatic repairs and independent T3 reviews are specific to the T3 runner. Setting `ci_fixes: true` on a native repo is a configuration error.

### T3 workers

`runner: t3` is the default for compatibility. Use an authenticated local `t3` CLI with `thread start --worktree --branch`, Git and an existing T3 project ID or path. Configure T3 tools in Hermes to steer live threads. T3 worktrees stay available for inspection. When automatic review is enabled, Hypnotion rechecks the PR head and checks before using the verdict.

`STOP` holds Hypnotion’s queue for both runners. `RESUME` releases it. A job already handed to Kanban or T3 follows that system’s execution rules, even if the worker has yet to start. A crash during an uncertain launch produces a blocker after five minutes. Check the Kanban board or T3 project and any newly created branch before resubmitting. Hypnotion never switches runners to retry. Queued requests store the goal, acceptance criteria, sender and project details locally. Running jobs retain the fields needed for verification, routing and any configured repair or evidence checks.

**Automatic CI fixes.** Set `allow_pr: true` and `ci_fixes: true` on a project before queueing a PR. Review is optional. For a failure or error, Hypnotion verifies the project settings, PR and local branch commit before sending the PR URL and failing SHA to the original worker. Drafts, cancellations, timeouts and checks requiring approval do not trigger fixes. The worker is asked to inspect the logs, test the change and push to its own branch. This uses model credits and the worker’s Git credentials. Hypnotion checks the result again before reporting or starting a review.

CI and review share two automatic attempts per job. A repeat failure at the same commit goes back to chat. The gateway records each attempt before sending it. If the send is uncertain, check T3 before resubmitting. `STOP` prevents new attempts and allows running workers to finish.

**Permissions.** Enabling `allow_pr` lets the tool accept a PR request. The model is instructed to request a PR only when the owner explicitly asks. The instructions to keep work local and never merge or deploy are prompts. Each worker runs with its own permissions. Use a read-only GitHub identity for strict local-only work and protect deployment credentials separately. A worktree isolates file edits and shares the Git repository.

## Factory blueprints

Each project may point `factory` at an absolute directory trusted by the gateway operator. Keep it separate from worker checkouts. Only an operator can select a directory. The repo, Git base, PR permissions and credentials come from the gateway and configured worker. Treat edits to a factory like edits to worker instructions.

The [included example](factory/factory.yaml) targets this repository. It follows [Open Factory Spec 0.1](https://github.com/warpdotdev/open-factory-spec/blob/a2e08ab586c0c962b19a74cec89781c8bd6f88fa/SPEC.md) with the following runtime limits.

- Declare one exact repository and `workerDefaults.model: t3-project-default`. T3 chooses the actual model. Use a single `workers/foreman/worker.md` with only `workerRole: foreman` in its frontmatter.
- List 1–16 stages with lowercase identifiers, inline prompts, the same foreman and one unconditional `to` per stage. Hypnotion follows the edges from `start.to` through `end` and includes the resulting instructions in one worker brief. The worker handles intermediate stages. Hypnotion checks the final handoff. There is no stage-by-stage scheduler.
- The adapter rejects unsupported controls such as gates, nested stages, alternate workers, runners and network policies. Use the example as a template. Both input files must be ordinary files of at most 32 KiB each. The loader rejects duplicate keys and symlinked inputs.
- The queue stores the compiled instructions and checks them again before launch. An unavailable or changed workflow blocks launch. Running jobs retain their playbook and acceptance criteria through review. The gateway drops the instructions after launch and clears the remaining job payload at completion.

### Verification

Hermes can pass `playbook` to `hypnotion_code`. Otherwise Hypnotion infers it from the goal and defaults to feature. These are short, built-in instructions inspired by [pstack’s task playbooks](https://github.com/cursor/plugins/tree/main/pstack). No third-party skill installation or extra model call is required.

| Playbook | Evidence requested |
| --- | --- |
| `bugfix` | Reproduction, cause and rerun of the failing case |
| `feature` | Previous behavior, the new path and an edge case |
| `refactor` | Characterization tests before and after, plus caller compatibility |
| `performance` | Measurements on the same workload with units |

With a factory configured, the worker ends its reply with one line such as

```text
HYPNOTION_EVIDENCE {"sha":"<full commit ID>","before":"302 loop","check":"pytest tests/test_login.py","after":"one redirect","passed":true}
```

Hypnotion checks the structure, a boolean passing result, and the full commit ID against Git or GitHub. Local work also needs a clean worktree and a nonempty diff from the merge base. This checks attribution and completeness of the fields. The worker is responsible for the truth and relevance of its observations. Hypnotion never runs a command from this line. The gate applies to reporting and optional review. A worker with PR permission can already have pushed by this point. Fix rounds require fresh evidence. A reviewer receives the criteria and is asked to test independently.

Text **proof** to see the latest two completed factory reports with evidence or a gap from the last 24 hours in this session. A later change to a PR can invalidate an earlier result. Reports are historical snapshots. Keep credentials and private data out of observations. Members of the same group chat can read the result. As with other reports, undelivered notes can remain on disk beyond a day until Hermes accepts them.

## Two paths back to chat

### General background work with Hermes Kanban

1. The agent calls `hypnotion_background` with a goal and optional details. Hypnotion creates a blocked Kanban task, records the chat and asks Hermes to set a `wake` subscription.
2. Hypnotion releases the task. If the switch fails, the board’s normal subscription is the fallback. The gateway’s Kanban dispatcher needs to be running and the assigned profile needs model access.
3. `hypnotion_steer` adds a comment to a job from the same chat and thread. On a new turn, Hypnotion refreshes up to five open Kanban entries and supplies them as context. A wake on completion lets the agent summarize the result.

### Engineering results and T3 Code

For T3 jobs, configure T3 tools in Hermes and sign the gateway’s local `t3` CLI into the same environment. Hypnotion observes launch, delegate, create and send calls, including Executor’s T3 app. It does not start a coding worker on installation.

One gateway poller per profile checks open threads roughly every 15 seconds. An open question is visible in `status` even while its delivery is pending. Hypnotion retries the question until Hermes accepts it or the question clears. On a roster member’s next turn, up to eight active engineering jobs from this session appear in the model context. Private thread IDs stay out of the shortcut replies.

When work ends, one SQLite transaction closes the watch and saves a report. If Hermes is unavailable, the next poll retries that saved report before inspecting live threads. A retry never needs to reread the thread or launch another review. Each attempt holds a five-minute claim so other pollers can recover from a crash. A crash after acceptance but before recording it can still cause a duplicate. Acceptance means Hermes queued a turn. Photon delivery and read receipts are separate.

Hypnotion clears the queued text on acceptance. Pending reports persist across restarts until accepted. The poller removes accepted individual summaries older than 24 hours. A batch expires as a unit. It records expired watches after 15 minutes without a run or 24 hours without thread data. Engineering queue jobs report a blocker. Other watches expire quietly. Text `catch up` for recent outcomes across T3 and Kanban, newest first. Kanban uses the board’s completion time when available and otherwise the time Hypnotion observed completion. Existing undated history is excluded. The recap displays titles, states and PR links only.

With review enabled, an externally launched T3 job with a linked PR starts a reviewer in the same T3 project. Claude workers use Codex with `gpt-6.2-sol`. Other workers use `claudeAgent` with `claude-opus-5-5`. You need access to those providers for that path. A final `VERDICT: fix: …` can send changes back to the original worker for up to two rounds. A final `VERDICT: ship` prompts the chat agent to ask the owner. An unavailable or interrupted review is reported as unreviewed. Check the PR and its CI before approving.

### Direct T3 alerts

You can follow work you start in the T3 web or mobile app, including projects outside your coding queue. This is off by default. For a local T3 v2 installation, put these settings under `plugins.entries.hypnotion.settings` in the Hermes profile that handles your iMessages.

```yaml
t3_activity_db: ~/.t3/userdata/statev2.sqlite
t3_quiet_hours: "22:00-06:00"
t3_alert_details: false
```

Use one owner in the roster. Enable Photon and gateway injection. The owner's phone number must match the Photon home channel and appear explicitly in the Photon sender allowlist. Quiet hours use the profile's timezone. Omit the hours for round-the-clock updates. Remove `t3_activity_db` and reload to disable this integration.

Hypnotion's gateway poller reads local T3 metadata in read-only mode roughly every 15 seconds. It looks at project and thread names, run times, request types and GitHub PR metadata. It skips child agents, archived, settled and snoozed work, and jobs Hypnotion is already reporting. A T3 schema change can interrupt these alerts. The original coding queue continues independently.

The first scan stays quiet. A question or approval can alert on the next scan. Failed runs, conflicts and failing checks get a short delay for retries. Unread completions qualify after at least two minutes of work. Routine updates wait 75 seconds and are spaced at least three minutes apart. Hypnotion groups simultaneous changes, favors PR outcomes over duplicate run completions and drops superseded events, including overnight. A completed run says nothing about deployment.

For each group, Hypnotion asks Hermes to start a private turn in the owner's Photon DM. It queues opaque references and checks the events again before inference. A stale or muted group is dropped. Hermes sees up to three current items, decides whether to interrupt and writes the text in the profile's usual voice. It can stay silent. These turns can cost model credits even when no text is sent. Hypnotion blocks tools on the notification turn. Approvals stay in T3.

By default the model receives only the work label, event type, and any relevant PR link. With `t3_alert_details: true`, it can also receive a filtered opening line from the matching run's last non-streaming assistant message (up to 360 characters), the first pending question (220), or the linked PR title (120). This optional lookup skips user messages, tool output and command bodies. The filter cannot guarantee removal of sensitive information. Enable it only if the profile's model and conversation history are suitable for that content.

`attention.db` in the profile's Hypnotion data directory holds display labels, thread and event IDs, PR links, retry state and preferences. If the gateway refuses a handoff, Hypnotion backs off and retries while the event is current. Acceptance starts the cooldown. It does not prove delivery. There is no direct-send fallback. A crash between scheduling and recording acceptance can cause a duplicate.

Ask “what needs me?” or “what did I miss?” in the owner's direct chat. Hermes answers using the current status, including Hypnotion jobs where relevant. The literal shortcuts `status`, `T3 status` and `catch up` still read local state without inference. “Mute T3” keeps these lookups available. “Unmute T3” resumes new alerts. The existing `STOP` control also pauses direct alerts.

Text “only tell me when T3 needs me” to get questions, approvals, failures, review problems and conflicts. Completions and routine PR changes stay available on demand. “Tell me when T3 finishes too” restores the usual mix. This choice survives restarts. Switching preferences neither unmutes alerts nor replays a backlog.

Ask “what did it do?” after a completion. For up to an hour, Hypnotion can give Hermes a reference to the last reported result for each thread in the most recent group that produced a reply. A silent turn leaves those references alone. Questions and PR updates on the same thread preserve that result until its original expiry. The next scan drops references when the thread leaves the visible set. An unrelated alert replaces them. The poller stores no answer text. On a related owner follow-up, Hermes can look up the final answer by run ID using the local T3 CLI. If a newer run is underway, its progress is separate from the earlier result. This requires the CLI to point at the same T3 environment and the result to be available there.

## Optional settings

Add these keys under `plugins.entries.hypnotion.settings` as needed. All are optional.

```yaml
assignee: worker           # existing Kanban worker profile, defaults to kanban.default_assignee
t3_bin: /absolute/path/to/t3
review: false
repos: [example/project]
issue_label: hypnotion
discover_repos: false
executor_fallback: false
```

For double texts, set `display.busy_input_mode: steer` and `display.busy_steer_ack_enabled: false` in the profile configuration. This affects all chats in that profile. The optional bubbles shortcut depends on the separate `hermes-one-turn` plugin.

### Intake checks

Use [a schedule in chat](#schedules) or, for a standalone check after the plugin has loaded, run the desired command from a heartbeat with the same profile and credentials. Replace `PROFILE` with the profile directory. Output is intended for your agent. Treat issue titles and other repository content as untrusted data.

```sh
python3 PROFILE/plugins/hypnotion/intake.py ci
python3 PROFILE/plugins/hypnotion/intake.py issues
python3 PROFILE/plugins/hypnotion/intake.py vercel
```

- CI and issues use authenticated `gh`. With empty `repos`, both stay idle unless `discover_repos: true` enables discovery of recently pushed repositories. CI looks at ten recent runs on `main`. Issues checks ten open issues with the chosen label.
- Vercel checks up to 40 recent production deployments across the active team, independently of `repos`. It uses the local Vercel CLI login. `executor_fallback: true` also permits the profile’s Executor login to query the Vercel integration if the first request fails.
- The first two distinct failing SHAs or deployment IDs per workflow or project produce alerts. A third produces one `FROZEN` alert. A successful run or ready deployment clears that record. A new failing revision alone gives no evidence of a repair attempt. Labeled issues are reported once while they remain in the open result set.
- An owner’s `STOP` suppresses intake and new automatic work. It tells the chat agent to interrupt running T3 work in the current session. It cannot guarantee cancellation, undo a push or stop a Kanban worker already in flight.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `status` gets a conversational reply | Confirm the plugin is enabled in the receiving profile, Photon’s sender matches the roster, and the gateway allows that sender. |
| A job stays blocked or ready | Inspect `hermes kanban`, the worker profile, the dispatcher and gateway logs for `hypnotion` warnings. |
| T3 finished but the reply never arrived | Confirm the gateway can run `t3 thread show` and `allow_gateway_injection` is true. Check that the originating session is reachable. |
| A poll vote disappears | Reply in plain text. Some Spectrum builds reject empty poll titles. The [optional local patch](patches/photon-empty-poll-title.diff) documents a workaround for affected builds. Installation never edits Photon. |
