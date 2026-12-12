# How Resident works

Resident keeps the connection between a chat and the work it started. Hermes owns the conversation, permissions, worker execution and model choice. Your profile’s `SOUL.md` controls tone and delegation preferences.

## Compatibility

The public release was exercised with Hermes Agent `1.0.0+448.g8444758` on Linux. The plugin uses Python’s standard library and POSIX file locks. The optional factory reader uses ruamel.yaml (included in the tested Hermes environment) or PyYAML 6. Native Windows is unsupported. The offline test suite covers Python 3.11 through 3.14.

Use a trusted profile with in-process plugins. Separate plugin hosts lack the live gateway object needed for status, automatic reactions and the T3 polling loop. Gateway authorization, session routing, process detection and reaction handling depend on internal Hermes interfaces. `hermes plugins validate .` flags private APIs. Check these features after a Hermes upgrade. A managed worker in a separate process may lack access to the adapter for `resident_react`.

**Trust and storage**

- Hermes authorizes inbound messages. Resident checks the sender against its roster for chat tools and shortcuts. A roster spans the configured platforms. Keep it to Photon unless you trust the same identities everywhere. Use DMs for private jobs. Kanban jobs are shared within a chat and thread. T3 delivery uses the exact gateway session key.
- The roster controls Resident’s tools. It cannot restrict other Hermes tools, independently launched agents or repository permissions. Keep command approvals and branch protection appropriate for the work. An owner role is not a standing instruction to ship.
- The profile’s `plugin-data/resident/` directory stores SQLite files, chat and thread identifiers, job titles, PR links, result excerpts, intake settings and the pause flag. Protect it like message history. Hermes also stores Kanban tasks and session history separately. Uninstalling the plugin can leave data behind.
- Resident adds no analytics. Chat text, job descriptions and results can reach providers already configured in Hermes and T3. Review mode sends the PR link and title to another model. Factory reviews also include the commit, acceptance criteria and worker evidence. Intake uses local logins as described below.

## Engineering queue

For an owner’s coding request, Hermes calls `resident_code` with a configured `repo`, a `goal`, explicit `acceptance` criteria and an optional boolean `pr`. The tool returns as soon as the request is stored. The gateway launches T3 from its next poll. This path requires an authenticated local `t3` CLI with `thread start --worktree --branch`, Git and an existing T3 project. To steer live threads, configure T3 tools in Hermes too.

1. **Queue.** The owner and repository must be configured. A matching active goal in the same session, repo and delivery mode returns “already active”. Whitespace is normalized. Changing the acceptance field alone does not update an existing job.
2. **Start.** The gateway checks the roster and project settings again. Each job gets a unique `resident/…` branch and worktree. Set `code_slots` from 1 to 8, default 2. Jobs waiting for input, checks or review occupy a slot. The cap covers this queue, excluding unrelated threads and Kanban. Keep the configured local base up to date. Resident leaves worktrees available for inspection.
3. **Verify.** For local work, Git must show the assigned branch and a commit beyond its base. For PRs, Resident uses `gh` to find an open, same-repository GitHub PR with the exact head branch and base. It reports failed checks, waits up to 15 minutes for pending or missing checks, and only starts optional review after at least one success and no failures or unfinished checks. Skipped and neutral checks do not count as successes. Draft PRs stay out of review.
4. **Report.** Resident rechecks the PR, commit and checks before using a review verdict. It reports changed heads and unverified results. The worker reports its own local tests. Resident does not rerun arbitrary test commands or verify that CI covers every acceptance criterion.

`STOP` holds the queue. `RESUME` lets it continue. A crash with an uncertain T3 launch produces a blocker after five minutes instead of an automatic second launch. Check T3 before resubmitting. Queued requests store the goal, acceptance criteria, sender and project details in the profile database. The job drops that payload on successful start, keeping repo, branch, base and delivery mode while active. Jobs eligible for CI fixes also keep the T3 project ID or path.

**Automatic CI fixes.** Set `allow_pr: true` and `ci_fixes: true` on a project before queueing a PR. Review is optional. For a failure or error, Resident verifies the project settings, PR and local branch commit before sending the PR URL and failing SHA to the original worker. Drafts, cancellations, timeouts and checks requiring approval do not trigger fixes. The worker is asked to inspect the logs, test the change and push to its own branch. This uses model credits and the worker’s Git credentials. Resident checks the result again before reporting or starting a review.

CI and review share two automatic attempts per job. A repeat failure at the same commit goes back to chat. The gateway records each attempt before sending it. If the send is uncertain, check T3 before resubmitting. `STOP` prevents new attempts and allows running workers to finish.

**Permissions.** Enabling `allow_pr` lets the tool accept a PR request. The model is instructed to request a PR only when the owner explicitly asks. The instructions to keep work local and never merge or deploy are prompts. The T3 worker runs with its own permissions. Use a read-only GitHub identity for strict local-only work and protect deployment credentials separately. A worktree isolates file edits and shares the Git repository.

## Factory blueprints

Each project may point `factory` at an absolute directory trusted by the gateway operator. Keep it separate from worker checkouts. Only an operator can select a directory. The repo, Git base, PR permissions and credentials still come from the gateway and T3 configuration. Treat edits to a factory like edits to worker instructions.

The [included example](factory/factory.yaml) targets this repository. It follows [Open Factory Spec 0.1](https://github.com/warpdotdev/open-factory-spec/blob/a2e08ab586c0c962b19a74cec89781c8bd6f88fa/SPEC.md) with the following runtime limits.

- Declare one exact repository and `workerDefaults.model: t3-project-default`. T3 chooses the actual model. Use a single `workers/foreman/worker.md` with only `workerRole: foreman` in its frontmatter.
- List 1–16 stages with lowercase identifiers, inline prompts, the same foreman and one unconditional `to` per stage. Resident follows the edges from `start.to` through `end` and includes the resulting instructions in one worker brief. The worker handles intermediate stages. Resident checks the final handoff. There is no stage-by-stage scheduler.
- The adapter rejects unsupported controls such as gates, nested stages, alternate workers, runners and network policies. Use the example as a template. Both input files must be ordinary files of at most 32 KiB each. The loader rejects duplicate keys and symlinked inputs.
- The queue stores the compiled instructions and checks them again before launch. An unavailable or changed workflow blocks launch. Running jobs retain their playbook and acceptance criteria through review. The gateway drops the instructions after launch and clears the remaining job payload at completion.

### Verification

Hermes can pass `playbook` to `resident_code`. Otherwise Resident infers it from the goal and defaults to feature. These are short, built-in instructions inspired by [pstack’s task playbooks](https://github.com/cursor/plugins/tree/main/pstack). No third-party skill installation or extra model call is required.

| Playbook | Evidence requested |
| --- | --- |
| `bugfix` | Reproduction, cause and rerun of the failing case |
| `feature` | Previous behavior, the new path and an edge case |
| `refactor` | Characterization tests before and after, plus caller compatibility |
| `performance` | Measurements on the same workload with units |

With a factory configured, the worker ends its reply with one line such as

```text
RESIDENT_EVIDENCE {"sha":"<full commit ID>","before":"302 loop","check":"pytest tests/test_login.py","after":"one redirect","passed":true}
```

Resident checks the structure, a boolean passing result, and the full commit ID against Git or GitHub. Local work also needs a clean worktree and a nonempty diff from the merge base. This checks attribution and completeness of the fields. The worker is responsible for the truth and relevance of its observations. Resident never runs a command from this line. The gate applies to reporting and optional review. A worker with PR permission can already have pushed by this point. Fix rounds require fresh evidence. A reviewer receives the criteria and is asked to test independently.

Text **proof** to see the latest two completed factory reports with evidence or a gap from the last 24 hours in this session. A later change to a PR can invalidate an earlier result. Reports are historical snapshots. Keep credentials and private data out of observations. Members of the same group chat can read the result. As with other reports, undelivered notes can remain on disk beyond a day until Hermes accepts them.

## Two paths back to chat

### Hermes Kanban

1. The agent calls `resident_background` with a goal and optional details. Resident creates a blocked Kanban task, records the chat and asks Hermes to set a `wake` subscription.
2. Resident releases the task. If the switch fails, the board’s normal subscription is the fallback. The gateway’s Kanban dispatcher needs to be running and the assigned profile needs model access.
3. `resident_steer` adds a comment to a job from the same chat and thread. On a new turn, Resident refreshes up to five open Kanban entries and supplies them as context. A wake on completion lets the agent summarize the result.

### T3 Code

Configure T3 tools in Hermes and sign the gateway’s local `t3` CLI into the same environment. Resident observes launch, delegate, create and send calls, including Executor’s T3 app. It does not start a coding worker on installation.

One gateway poller per profile checks open threads roughly every 15 seconds. An open question is visible in `status` even while its delivery is pending. Resident retries the question until Hermes accepts it or the question clears. On a roster member’s next turn, up to five active work threads from this session appear in the model context. Private thread IDs stay out of the shortcut replies.

When work ends, one SQLite transaction closes the watch and saves a report. If Hermes is unavailable, the next poll retries that saved report before inspecting live threads. A retry never needs to reread the thread or launch another review. Each attempt holds a five-minute claim so other pollers can recover from a crash. A crash after acceptance but before recording it can still cause a duplicate. Acceptance means Hermes queued a turn. Photon delivery and read receipts are separate.

Resident clears the queued text on acceptance. Pending reports persist across restarts until accepted. The poller removes accepted report summaries older than 24 hours. It records expired watches after 15 minutes without a run or 24 hours without thread data. Engineering queue jobs report a blocker. Other watches expire quietly. Text `catch up` for recent outcomes across T3 and Kanban, newest first. Kanban uses the board’s completion time when available and otherwise the time Resident observed completion. Existing undated history is excluded. The recap displays titles, states and PR links only.

With review enabled, an externally launched T3 job with a linked PR starts a reviewer in the same T3 project. Claude workers use Codex with `gpt-6.2-sol`. Other workers use `claudeAgent` with `claude-opus-5-5`. You need access to those providers for that path. A final `VERDICT: fix: …` can send changes back to the original worker for up to two rounds. A final `VERDICT: ship` prompts the chat agent to ask the owner. An unavailable or interrupted review is reported as unreviewed. Check the PR and its CI before approving.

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
