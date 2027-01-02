# Hermes Agent · geeknik fork

[中文](README.zh-CN.md) · [Español](README.es.md) · [اردو](README.ur-pk.md) · [Documentation](apps/docs/content/en/index.mdx) · [Privacy](PRIVACY.md) · [Issues](https://github.com/geeknik/hermes-agent/issues)

Hermes runs a coding assistant in your terminal and connects it to editors and messaging platforms through a gateway. This fork focuses on long-running projects. You can resume work by directory, review what Hermes wants to remember, and measure whether changes to its instructions actually help.

**Privacy.** This fork removes the shared-metrics uploader and Nous diagnostics uploads. Local usage counters default to off. [See what can still leave your machine](PRIVACY.md), including model requests, update checks and operator-configured tracing.

**Already installed?** Run `hermes attention` for pending decisions, or jump to [updates](#updates).

Run `hermes --version` to identify a Git installation of `geeknik/hermes-agent`. The geeknik Edition banner shows the UTC commit date and a version such as `1.0.2+fork.198.g9a705947`. The count includes commits reachable from the installed revision that the integrated upstream base lacks. The detailed report also lists the branch, update channel and base commit. Checkouts without a known release use `git` in place of the base version. Shallow clones omit the count.

The terminal banner shows the gateway build. In the signed-in dashboard, expand the sidebar version to see the dashboard server's build and date. For local diagnostics, compare `code_display_version` and `code_sha` in the profile's `gateway_state.json` with the CLI report.

For maintainers, start upstream merge subjects with `merge(upstream):` and keep the NousResearch revision as the second parent. Reserve `geeknik-vX.Y.Z` tags for fork releases. The display label leaves package versions and update selection unchanged.

## Install this fork

For a fresh source installation, download the installer from this repository and review it before running it. Both installers default to the official repository unless you set `HERMES_REPO_URL`. Running these commands against an existing installation can change its Git remote. Back up local changes first.

### Linux, macOS, WSL2

```bash
curl -fSL https://raw.githubusercontent.com/geeknik/hermes-agent/main/scripts/install.sh -o hermes-fork-install.sh
HERMES_REPO_URL=https://github.com/geeknik/hermes-agent.git bash hermes-fork-install.sh --channel main
```

### Windows (native, PowerShell)

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/geeknik/hermes-agent/main/scripts/install.ps1 -OutFile hermes-fork-install.ps1
$env:HERMES_REPO_URL = 'https://github.com/geeknik/hermes-agent.git'
.\hermes-fork-install.ps1 -Channel main
```

### Getting started

Open a new terminal in your project directory.

```bash
hermes doctor                 # Check the installation
hermes model                  # Choose a provider and model
hermes                        # Start a conversation
hermes --resume latest --in . # Return to this project's latest session later
```

This fork excludes the Google model-provider plugin, including Connect with Gemini and the direct Gemini API-key route. Other providers may offer Gemini models using their own credentials.

### Updates

Run `hermes update` from the installed CLI. Check for `geeknik/hermes-agent` and channel `main`. If prompted to merge upstream directly, decline to stay on the fork. Adding an upstream remote alone does not change the update source.

The updater checks the executable or Python entry point when identifying gateway processes. An SSH command that mentions the gateway service can stay connected during a local update.

If the gateway reports a separate checkout, updating the CLI leaves that service on its own revision. Check `hermes gateway status` and the [update guide](apps/docs/content/en/getting-started/updating.md) before restarting services.

## Review learning and maintenance

Run `hermes attention all` to include hidden reminders. In an interactive client that supports slash commands, use `/attention`. Dismissing a reminder leaves the underlying decision open.

| Task | Where to start | What happens |
| --- | --- | --- |
| Review [memory](apps/docs/content/en/user-guide/features/memory.md) | `/memory pending` | Compare proposed edits and check for overlap before approving or rejecting a batch. |
| Check [skill maintenance](apps/docs/content/en/user-guide/features/curator.md) | `hermes curator status` | Inspect the latest report, stale skills and archive policy. A review can leave a skill unchanged. |
| Preview enrollment | `hermes curator adopt --all-unmanaged --dry-run` | List eligible skills without changing ownership. Use `hermes curator adopt NAME` to enroll one. |
| Inspect weekly trends | `hermes attention weekly` | Review available summaries and follow the suggested commands. |

Unattended memory reviews check both the profile and general memory for changes to approval rules, new grants of authority and common personal identifiers or device details. These are local text checks and can miss unfamiliar wording. Edit standing permissions yourself. Older blocked proposals cannot be approved from the CLI or desktop.

Independent patches and profile additions get separate decisions. Repeated patches to one entry show the original and final text together. Mixed deletions and edits require separate requests, except for exact merges that preserve every entry. A changed source or an already present result makes an automatic proposal stale. Use `/memory prune-stale` to preview removal before confirming.

### Measure changes on coding projects

Enable the optional [experience ledger](plugins/experience_ledger/README.md) in your coding profile with `hermes plugins enable experience_ledger`. Start a new session and work as usual.

After selected coding turns, the classic terminal offers **F2 Verified**, **F3 Needed correction** or **F4 Rejected**. Rate only work you checked. Press Enter or keep typing to skip. [Sampling and opt-out](plugins/experience_ledger/README.md#reviewing-the-turn-you-just-finished) explains the three-per-day limit.

- `hermes improve patterns` groups repeated tool errors. An approval reminder counts turns with multiple blocks. Different operations can trigger the same reminder. [Unattended approval guidance](apps/docs/content/en/user-guide/security.md#unattended-recovery) explains how to resume.
- `hermes improve weekly` compares two seven-day windows. [Check agreement](plugins/experience_ledger/README.md#weekly-comparisons) shows how often the final check exit matched your review of the same completed turn. Look at `compared` and `session_groups` before interpreting the rate. A missing comparison gives `null`.
- To see whether errors recur within a turn, compare `failure_recurrence.by_cause` in those windows. For example, `timeout.repeat_rate` is the share of turns with a timeout that had at least two. Check the sample size and [classification coverage](plugins/experience_ledger/README.md#repeated-tool-errors) before changing guidance.
- `hermes improve observations` shows the last attributable check for each turn. For a command like `pytest -q | tail`, Hermes can now distinguish a failed test run from a successful filter when the terminal reports both exit codes. A clean exit never awards a verified review.
- When checks go ungraded, see `check_coverage` and `runner_mentions` in `hermes improve weekly`. They distinguish missing exits, background jobs and ambiguous shell commands. See [supported checks and limits](plugins/experience_ledger/README.md#check-grades).
- In `hermes improve weekly`, `check_outcomes` separates completed turns with and without supported pipeline evidence. Compare review counts before interpreting verified rates. The matched benchmark also shows gains and regressions separately, so a gain on one task cannot hide a regression on another.
- `hermes improve suggestions` shows prediction latency, tokens, next-message matches and classic CLI draft insertions from the current log. New suggestion events record event names and character counts without prompt text. A match can also come from typing independently.
- Type `/turn-review` in a local Hermes chat to find its latest recorded coding turn. Run the displayed `hermes improve review NUMBER` command in a terminal on the same host and profile. Only rate work you recognize and have checked. Press Enter to cancel. For the full shortlist, run `hermes improve review`.
- `hermes improve readiness` reports how many anonymous session groups have reviews. The shortlist samples across sessions so one busy session is less likely to crowd out others. A benchmark needs at least ten matched task pairs across two projects. You confirm the matches and judge the outcomes.
- `hermes improve automation` reports the latest scheduler decision, replay outcome and remaining allowance. A week-old failure stays available here even when a recent idle check clears its reminder. An interrupted run can be reconciled without repeating a paid call.

Enabling the plugin does not install a scheduler or authorize model calls for replays. See [scheduled experiments](plugins/experience_ledger/README.md#scheduled-experiments) for limits and revocation.

### Measuring tool recovery

In `hermes improve weekly`, compare `recovery.by_cause` across weeks. Hermes follows the first eligible failure in each non-interrupted coding turn. It matches a foreground terminal command and requested directory after an execution error, missing prerequisite or timeout. After a stale write, it matches the same requested file path. A different command or path may solve the problem but cannot establish a match.

The first match from a later model response determines the group. A changed timeout argument or file content takes precedence over intervening calls. Otherwise, `after_other_calls` means Hermes used tools in a separate response before retrying, and `unchanged` means it repeated the request directly.

- Compare `first_successes` with `turns` to see how often that first retry worked. `eventual_successes` includes later matches, even if the approach changed again.
- `mean_calls_to_success` counts all observed tool completions after the failure through the first confirmed success, including parallel calls. It excludes unresolved turns and is `null` without a success.
- `unmatched_turns` is the subset of `tracked_turns` without a comparable retry. `unsupported_turns` and `unmeasured_turns` separate other error turns from older records without this measurement.

Success requires a clean foreground exit (including reported pipeline stages) or a verified file write. These outcomes never rate a task or change permissions. Matching happens in memory. The ledger saves only categories and counts.

### Measuring skill selection

`hermes improve weekly` separates first turns from continuations and compares reviewed outcomes with and without a skill load. Use `--skill NAME` to focus on one skill. An unreviewed group has no verification rate. See [how Hermes counts loads](plugins/experience_ledger/README.md#skill-selection-in-coding-turns).

Before changing `skills.index_desc_limit`, use the [offline skill selection benchmark](evals/skill_selection.md) to compare 60, 96 and 120 characters. It scores correct choices and unnecessary skill loads separately and reports how much the prompt grows.

## Fork priorities

We review upstream changes weekly. We weigh fixes for daily use, measured performance gains and conflicts with fork behavior before deciding whether to merge or backport. A review never deploys changes.

The next development cycle focuses on coding outcomes. These are planned improvements.

1. Compare changes to guidance on matched tasks and roll back regressions against predefined criteria.
2. Evaluate model routing on quality, latency and cost per verified task. Publish reproducible benchmarks for improvements that would also benefit upstream.
3. Automate routine maintenance from `/attention` while keeping destructive edits, permission changes and paid replays under operator control.

## Documentation

The [classic CLI streaming benchmark](evals/cli_streaming.md) measures how response length and chunk size affect rendering CPU time.

[Quickstart](apps/docs/content/en/getting-started/quickstart.mdx) · [CLI commands](apps/docs/content/en/reference/cli-commands.md) · [Slash commands](apps/docs/content/en/reference/slash-commands.md) · [Configuration](apps/docs/content/en/user-guide/configuration.mdx) · [Gateway](apps/docs/content/en/user-guide/messaging/index.md) · [Session recovery](apps/docs/content/en/user-guide/session-storage-recovery.md)

## Contributing

The [usage anchor benchmark](evals/token_accounting/usage_anchor.md) measures how long Hermes takes to record and verify provider token counts across tool-heavy histories.

Target `geeknik/hermes-agent` for fork changes. Include reproduction steps and test results. For performance changes, report the baseline revision, workload and before-and-after measurements. Update the affected guide and command examples alongside behavior changes.

See the [tool history benchmark](evals/token_accounting/tool_history.md) for a paired comparison of native Anthropic token estimates in long coding sessions.

See [development setup](CONTRIBUTING.md#development-setup), [documentation checks](apps/docs/README.md#checks) and [private security reporting](SECURITY.md).

The [message token cache benchmark](evals/token_accounting/message_memo.md) compares unchanged, edited and reloaded histories across the shared estimator.

## License

Based on [Hermes Agent by Nous Research](https://github.com/NousResearch/hermes-agent). The [MIT license and third-party credential notice](LICENSE) apply. The license does not grant permission to reuse the upstream Google OAuth client ID.
