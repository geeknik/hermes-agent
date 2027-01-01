# Coding experience ledger

Enable the plugin in the profile you use for coding with `hermes plugins enable experience_ledger`.
Start a new session. Use `hermes improve status` to see totals and
`hermes improve observations` for the 20 most recent turns in UTC.
The CLI commands require in-process plugin discovery.

## Prompt suggestions

`hermes improve suggestions` reads the last 32 MiB of the current profile's
`logs/agent.log` and reports aggregate counts from complete INFO records.
It makes no model calls, stores no additional data and leaves suggestion
settings unchanged. Check `coverage` first. Missing or unavailable logs,
rotation, incomplete lines, older clients and disabled INFO logging can
all limit the sample. Zero counts mean no matching records were observed.

- `generation` includes request outcomes, API calls, token counts, mean
  request latency in seconds and separate filter drops. A successful request
  can still produce a dropped suggestion.
- `prediction` counts publications across clients. The match rate is exact
  plus extended matches divided by all scored predictions, including misses,
  on the next eligible user turn. No scores gives `null`. A match can come
  from typing independently. Publication alone says nothing about visibility.
- `classic_cli` counts offers shown once each, insertions into the draft
  (`accepted`), total inserted characters and dismissals. An offer can be
  inserted repeatedly. Users can edit or discard the draft before sending.

## Weekly comparisons

Run `hermes improve weekly` to compare the latest 168 hours with the preceding
168 hours. Each window excludes `after` and includes `through` (Unix seconds).
Check the counts and first and last observation times before comparing rates.
The report uses retained turns, including interruptions. Tool error rates use
all tool calls, repeated read rates use successful reads, and verified rates
use only operator-reviewed turns. Test exits are separate from human verdicts.
Rates are fractions. A missing denominator gives `null`.

### Repeated tool errors

Use `failure_recurrence` to see which tool errors tend to happen again in
the same turn. Each window counts non-interrupted turns with tool errors
in `error_turns`. The `incomplete_turns` subset lacks valid cause counts
that add up to the recorded errors. Those turns are excluded from every
cause, so check coverage before comparing weeks.

For each cause, `repeat_rate` divides `repeated_turns` (two or more errors
of that kind) by `affected_turns` (at least one). If three turns have one,
two and four timeouts, the repeat rate is 2/3 and `additional_errors` is
four. Check `repeated_session_groups` to see whether the repeats cluster
in one session group. One turn can contribute to several causes.

Different operations can fail for the same reason. A lower repeat rate
alone cannot establish that a retry worked or that task quality improved.
This report uses existing counters and never assigns a verdict.

### Check grades

`hermes improve observations` shows an automatic `check_grade` for each turn.
Each graded turn has a `check_kind` for the final check. The weekly report
counts grades under `check_grades` and graded turns by kind under `check_kinds`.
Earlier grades count as tests. Start with
`nonzero_exit` when looking for checks to investigate. A `zero_exit` means
the runner exited cleanly. It cannot establish coverage or task correctness.
Only operator verdicts count toward benchmark readiness and verified rates.

The foreground terminal reports an optional `pipeline_status` array for
the last pipeline when a backend supplies 2 to 16 stage exits. The ordinary
`exit_code` still describes the shell. For `pytest -q 2>&1 | tail -n 10`,
`[1, 0]` means pytest failed even if the shell returned zero. The grader
accepts exactly one recognized check followed by a successful `head` or
`tail` with an optional line count. A simple `cd DIR &&` prefix is allowed
when both stages ran. Missing or inconsistent exits, signals, codes above
123, failed filters and longer pipelines leave the check ungraded.
Filtered checks contribute to grades without changing direct test counters
or triggering recurring test failure plans. Older turns are unchanged.

For pipelines, inspect `test_output` separately. The collector recognizes
selected unittest, pytest and Vitest summaries and Go package results in
foreground output, including simple pipes to `tail`. A completed turn can
show `pass_seen`, `failure_seen`, `mixed` (both signals) or `none`. Older or
unfinished turns show `null`. A failure within a suite takes precedence
over its passing tests. A package result can cover only part of a run.

The weekly `test_output` section counts completed turns from compatible
collectors. `additional_ungraded` counts turns with a signal and no exit
grade. Output may be filtered, fabricated or followed by edits. These
signals never change grades, human verdicts, benchmark decisions or replay
permissions. The collector stores only the category, which expires with
the turn.

`wrapper_status` tracks a separate hint for simple Bash pipelines such as
`pytest | tail -n 20; echo "EXIT=${PIPESTATUS[0]}"`. The collector accepts a
recognized check piped to `head` or `tail` when the foreground shell exits
cleanly and one matching label ends the output with a code from 0 through 123.
Observations show `zero_seen`, `nonzero_seen`, `mixed` or `none`. Older and
unfinished turns show `null`. Weekly counts use the same definitions as
`test_output`. A turn can appear in both sections.

Treat this as printed text only. A preceding `cd` can fail, a timeout wrapper
can supply the status, and output can be forged. Hermes saves only the
category until the turn expires. It never grades a check from this hint.

Use `check_coverage` in each weekly window to measure how often the grader
has usable evidence. Only completed coding turns recorded by a collector
with coverage tracking enter the denominator. Older clients can still add
turns to `check_grades`. The rate is `graded / completed`, or `null` without
a sample. `graded_reviewed` counts graded turns with a human verdict,
regardless of agreement.

`check_outcomes` groups completed coding turns by whether Hermes saw at
least one supported filtered check. A later edit can invalidate the grade
while the turn still counts in `with_pipeline`. A later direct check can
supply the final grade instead. See `final_grades` and `ungraded_reasons`
in each group. `without_pipeline` includes turns with no recognized check.
Older turns without source tracking count as `unknown`.

Each group's `verified_rate` divides verified turns by reviewed turns,
including reviews of ungraded work. It stays `null` until someone reviews
a turn in that group. Different task mixes can change these rates.
`hermes improve observations` shows `pipeline_seen` (1, 0 or null) and
`final_source` (pipeline, direct or null). These fields expire with the
turn and contain no command text or output.

`check_agreement` compares the final check with the current operator verdict
on the same completed turn, including older turns with a recorded grade.
A zero exit agrees with `verified`. A nonzero exit agrees with
`needs_correction` or `rejected`. The `rate` is `agreements / compared`,
or `null` when no turn has both signals. `session_groups` counts distinct
anonymous groups among compared turns. `by_kind` breaks the pairs down by
check kind, exit grade and verdict. For example, a zero exit followed by
`needs_correction` can expose a gap in test coverage. A check can also
fail for unrelated reasons. Agreement alone cannot prove improvement.

Completed turns missing evidence count separately as `graded_unreviewed`,
`reviewed_ungraded` or `neither`. `review_ids` lists up to five recent
graded, unrated turns, one per session group. Inspect one with
`hermes improve observations --id NUMBER`. Only after independently
checking the work, use `hermes improve review NUMBER VERDICT` in a terminal.
The next report reflects revised reviews. The comparison never assigns a
verdict, promotes guidance or authorizes a replay.

Each ungraded turn in that sample has one reason. `no_runner_observed`
means no recognized runner name appeared in the bounded terminal commands.
`runner_mention_only` includes ambiguous pipelines, background jobs, missing exit codes
and incidental mentions. Neither establishes whether tests ran. Other
reasons identify unsupported options or status (`unsupported_check`),
a subsequent tool that may have changed files (`later_tool`), conflicting
check exits (`mixed_exits`), or an error preventing a clean grade
(`prior_error`). Mixed exits take precedence. These counts do not affect
benchmarks, promotions or replay authorization.

The weekly `runner_mentions` counts break down `runner_mention_only` by the last
runner mention in each such turn. A mention can be incidental. The categories
describe the evidence Hermes received and do not prove that a test ran.

- `background` means the request explicitly selected background execution.
- `no_exit` covers missing or malformed results and launch receipts.
- `invalid_result` covers terminal errors, timeouts, fallback directories and
  commands reported as unexecuted.
- `compound` covers shell command lists. `pipeline` covers pipes that lack
  attributable stage exits or use unsupported filters.
- `other` includes unrecognized command forms. `unmeasured` covers older
  observations without this detail. Only the category is retained.

Grading requires a completed turn whose last observed tool other than a file
read was a foreground check with an attributable exit code. Supported checks include

- Tests with simple positional arguments or `-q` / `-v`. Pytest also accepts
  `-x` and `--no-header`. Go accepts `-count=1` and `-run NAME` for simple names.
- `python -m unittest`, including `discover -s tests`, and
  `scripts/run_tests.sh` with a positive worker count via `-j` or `--jobs`
- `vitest run` with positional paths only, optionally via `npx`, `pnpm`, `yarn` or `bunx`
- Builds via `cargo build` or `lake build`
- Type checks via `cargo check`, `tsc --noEmit`, `mypy` with paths, or Lean file checks
- Lint via `ruff check` with optional `--select F401,F821`, paths and trailing `--statistics`
- Compilation via `python -m py_compile` or `python3 -m py_compile` with Python files

Only supported direct test exits contribute to new test run counts.
Help, collection-only modes and filtered checks do not feed those counts.
Tests can end in `2>&1`. Python module invocations accept versioned
interpreters such as `python3.14`. Pytest can run directly or via
`python -m pytest` or `python3 -m pytest`, including from `venv/bin/` or
`.venv/bin/` or `/usr/bin/` and with an empty `PYTHONPATH=` prefix. For example,
`cd project && PYTHONPATH= .venv/bin/python -m pytest -q tests` counts
on success. Without separate stage exits, tests, Lean checks and Lake builds accept a simple
`cd DIR &&` prefix only for zero exits. A successful Lean exit alone
cannot establish proof completeness.
Mixed check exits, later edits and older observations without
ordering evidence stay `ungraded`. A tool error or nonzero command anywhere
in the turn prevents a zero grade. Grades expire with their observations.
No command text or output is saved.

Use `hermes improve weekly --skill example` to filter skill totals by exact
name. The current and previous windows keep profile-wide coding totals. Skill activity starts when a
process loads this version of the plugin. Each observed load counts as one use,
and patches and edits count as changes, including supporting file updates.
Views do not count. No matching events gives `skills: null`. Lifetime counters
are never used to fill gaps. Changes outside the lifecycle hooks are invisible.
Trends alone cannot establish whether a skill caused better results.

With a skill filter, `revision` compares coding turns before and after the latest
recorded edit within the last 14 days. The baseline starts after the preceding
edit if present. A turn must successfully load the skill body via `skill_view`.
Each turn counts once per skill, up to 32 distinct names, stored as profile-local
hashes. Interrupted turns and turns crossing the edit are excluded. No history
is inferred for older clients. A missing edit gives `null`.

### Skill selection in coding turns

In both windows of `hermes improve weekly`, `skill_selection` separates
`first_turn` (Hermes received no prior conversation history) from
`continuation`. A first turn can include a fresh start after a reset.
The report skips interrupted turns. Older clients and hooks without a boolean
first-turn flag contribute only to `unmeasured_turns`.

Each group reports coding turns, anonymous session groups and the fraction
of turns with a successful skill body load (`load_rate`). Multiple loads
count once per turn. Failed views, supporting files and “unchanged” replies
do not count. The observer tracks up to 32 distinct skills per turn.
With `--skill example`, a turn that loads only other skills falls under
`without_load`. The denominator still includes all measured coding turns
in that group, including unrelated tasks.

Compare `with_load` and `without_load` using their review counts.
`verified_rate` divides verified turns by operator-reviewed turns. Rates
with no denominator are `null`. A skill may already be in context, and
loading it does not establish that the agent applied it or improved the
outcome. The only new observation is a boolean that expires with its turn.

### Inference measurements

`hermes improve status` and both windows of `hermes improve weekly` include
an `inference` section. The plugin keeps local counters for each coding turn.
It never stores prompts, model names, provider names or response bodies for these metrics.
Older turns have no timing or cache samples. Use the sample counts to check coverage.

* `cache_read_fraction` divides total reported cache reads by prompt tokens
  across responses with valid cache and prompt counts. Prompt tokens include
  cache reads and writes. A provider that normalizes missing reads to zero
  cannot be distinguished from a genuine cache miss.
* `mean_response_ms` averages main-loop API durations. `mean_first_chunk_ms`
  uses only responses with a valid first chunk timestamp. Neither measures
  tool execution or the full time to finish a task.
* `tokens_per_verified_task` divides all reviewed turns' reported tokens,
  including unsuccessful attempts, by completed turns marked `verified`.
  One coding turn represents one task. Without a verified task or complete
  positive token counts for every reviewed response, this value is `null`.

### Weekly reminders

`/attention weekly` compares the last seven days with the preceding seven.
The inference reminder reports changes in either direction. Workloads may
differ, so these observations alone cannot establish an improvement.

* Response time and first chunk time must change by at least 20% and by
  at least 100 ms and 50 ms respectively. Cache share must change by at
  least 10 percentage points. Each metric needs at least 20 samples covering
  at least 80% of responses in each week.
* Tokens per verified task must change by at least 20%, with complete usage
  for reviewed turns and at least five verified tasks in each week.

### Reviewing the turn you just finished

With this plugin enabled, the classic interactive CLI can show an optional
rating above the empty composer. Rate only the work you checked.

| Key | Result |
| --- | --- |
| F2 | Verified |
| F3 | Needed correction |
| F4 | Rejected |
| Enter or typing | Skip and leave the turn unrated |

An eligible turn must come from a human submission, finish successfully,
have complete timing and usage data, and include a successful patch or file
write or a graded check. An offer counts even if skipped. The limits are
one per session group within 30 days, one per hour and three per rolling
24 hours per profile. A gateway restart can start a new group.
An offer expires five minutes after completion. A newer turn or a manual
review can invalidate it sooner. Keys already assigned to other actions
take priority. Piped input, voice mode and automated prompts get no offer.

Ratings use the same local review path as manual reviews. A correction or
rejection stops an active rollout that affected that turn. A rating neither
changes the automatic check grade nor authorizes another experiment.
To keep measuring turns without these prompts, merge this setting into
the profile's `config.yaml` and restart the CLI and its gateway.

```yaml
plugins:
  entries:
    experience_ledger:
      settings:
        post_turn_feedback: false
```

For manual review, including terminals that intercept function keys,
use the following workflow.

Type `/turn-review` in a local chat. It shows the most recent recorded
coding turn in that chat, its UTC timestamp, state, check grade and current
verdict. A later conversation-only turn won't replace it. This lookup uses
the existing anonymous session tag. It cannot follow a chat across a
gateway restart or plugin reload, and it never records a verdict.

For an unrated turn, run the displayed `hermes improve review NUMBER` in
a terminal on the same host and profile. Check the time and activity
against the work you inspected, then enter just `verified`,
`needs_correction` or `rejected`. Enter alone cancels. If the turn was
interrupted, expired or already reviewed, the prompt won't offer another
turn in its place. You can review a turn missing timing or usage data,
but it still cannot enter a matched benchmark.

### Finding older turns

After 20 eligible turns with complete timing and usage data, `/attention`
points to `hermes improve review`. Run it in an interactive terminal to see
up to 20 recent unrated turns with UTC timestamps, duration, tool calls,
reads, edits, tool errors and final check grades. Matching letters in the
`S` column group turns from the same anonymous session within this list.
Letters can change when you reopen the list. The shortlist takes the newest
unrated turn from each session before considering second turns, and repeats
until full. Ties favor newer turns. The display stays newest first.
`readiness` counts distinct groups with a review and all measured groups.
Session coverage alone cannot establish project diversity or task equivalence.

Enter a displayed ID alone to inspect model request counts, repeat reads,
nonzero command exits, direct test results, tool error categories and any
output hints. You can inspect several turns before deciding. The ledger
shows activity without revealing commands, prompts, paths or session IDs.
It cannot tell you what the user requested or whether the work succeeded.

Only rate work you recognize and have independently checked. Enter a displayed ID followed by `verified`, `needs_correction` or
`rejected`. Press Enter to cancel. Each invocation records at most one
verdict. A correction or rejection can stop a rollout linked to that turn.

The guided review rejects stale selections already rated in another terminal.
Only completed turns can be marked verified here. Use the explicit
`hermes improve review NUMBER VERDICT` form to change an existing rating.

After 20 reviews the reminder points to `hermes improve readiness`. It counts
up to 5,000 recent turns within 30 days and lists up to 20 local IDs per
review group. Interrupted turns are excluded. You still need to confirm ten
matched pairs across at least two projects. Neither reminder runs a benchmark,
authorizes spending, or changes settings.

### Compare matched tasks

Run the same held-out task twice from identical project state with the same
model, budget and acceptance checks. Change one setting. Alternate which arm
runs first. Use `hermes improve observations` to find turn numbers and
`hermes improve review NUMBER verified`, `needs_correction` or `rejected`
to record each outcome after checking the work.

Supply one `--pair PROJECT TASK BASELINE CANDIDATE` per task. Project and
task numbers are positive labels you assign for this comparison. The last
two numbers are retained observation IDs. Replace these example numbers.

```sh
hermes improve benchmark --matched \
  --pair 1 1 1 2 --pair 1 2 4 3 --pair 1 3 5 6 --pair 1 4 8 7 --pair 1 5 9 10 \
  --pair 2 1 12 11 --pair 2 2 13 14 --pair 2 3 16 15 --pair 2 4 17 18 --pair 2 5 20 19
```

`--matched` is your attestation of equal conditions. The ledger cannot
verify task content. It requires 10–2,500 distinct pairs across at least
two projects, no reused observation, complete timing and token counts,
and reviewed, uninterrupted turns. A single verified task losing that
verdict rejects the candidate even if another task improves. Passing also
requires at least one candidate success, no increase in total tokens or
total API milliseconds, and a reduction in at least one. Inspect the JSON
`state` and `reasons`. Repeat measurements to check for timing noise.
The command makes no model calls, changes no settings and grants no rollout
permission.

`pipeline_pairs` groups the matched tasks by which side had a supported
filtered check (`baseline_only`, `candidate_only`, `both` or `neither`).
If either side lacks source tracking, the pair counts as `unknown`.
A gain means only the candidate earned a verified review. A regression
means only the baseline did. The remaining pairs were both verified or
neither verified. This breakdown describes the matches. It cannot establish
that filtering caused an outcome and does not affect the benchmark decision.

### Lean proof work

Each weekly window includes a `lean` section, or `null` when no qualifying
turns were recorded. Direct foreground `lean File.lean`, `lake env lean File.lean`
and `lake build` commands contribute separate zero and nonzero exit counts for
checks and builds. The checker accepts an optional `-jN` before one simple path.
The build accepts simple targets. A trailing `2>&1` is allowed. For a simple
`cd project && lake build`, zero means the build succeeded. A nonzero exit
could come from either command. For a pipeline like
`cd project && lake env lean Main.lean 2>&1 | head -20`, valid stage exits
allow the ledger to count the compiler exit. Filtered output never contributes
axiom reports or warnings about unfinished proofs.

`checks_unknown_exit` and `builds_unknown_exit` count these ambiguous requests,
including numeric `head` and `tail` filters without usable stage exits. They supply no compiler
outcome, axiom evidence or proof review eligibility. The `turns` count includes
only turns with attributable outcomes. Other compound commands and background
tasks are excluded. To capture the exit status, use the terminal's working
directory option and run the direct command without a pipeline.

For zero-exit file checks, `axiom_reports` counts visible single-line
`#print axioms` results. `sorry_checks` counts checks showing a declaration
warning for `sorry` or an axiom list containing `sorryAx`. Output can be
incomplete or imitated. Inspect the declarations and dependencies yourself
before accepting a proof. The ledger keeps only counts and the review label.

Find the observation number with `hermes improve observations`. After reviewing
the work, run `hermes improve proof 7 complete` in a terminal, replacing 7 with
the Lean turn number. Use `incomplete` for unfinished work or `unrated` to clear
the assessment. `proof_completion_rate` is the share of reviewed Lean turns
marked complete. It stays `null` without these reviews. Compiler exits and the
ordinary `review` command cannot mark a proof complete.

## Recurring patterns

`hermes improve patterns` checks the retained history on demand. A finding requires three
affected turns across at least two session groups. Interrupted turns are excluded. Status
lists the qualifying signals. The detailed report includes counts, operator assessments
and up to five recent observation numbers for each signal. Look up a supporting turn with
`hermes improve observations --id 7`, substituting its number. Groups rotate on reload, so
they cannot establish that a finding transfers between projects.

- Operator corrections count rejected turns and turns marked as needing correction among rated turns.
- Failed turns count explicit runtime failures. The `error_causes` totals classify each
  observed tool error once using structured results and bounded diagnostic text.
  Approval refusals, stale writes and timeouts each have their own recovery plans.
  The existing `multiple_tool_errors` and `multiple_nonzero_exits` plans now require
  argument errors and missing prerequisites respectively. Each cause must occur
  twice within an affected turn. Generic execution failures, unknown errors and
  old aggregate counts alone cannot trigger these plans.
- Repeated reads require at least two repeat reads in a turn with successful reads.
- Test exits use turns with recognized test commands. A turn qualifies only when every
  observed test exit was nonzero. A mix of zero and nonzero exits provides no ordering evidence.

The tool reminder in `/attention` uses the same recovery causes and thresholds
over the last seven days. It shows the cause affecting the most turns, with
ties broken alphabetically. Check `hermes improve patterns` for all findings
across the retained history. The weekly digest still counts every tool error.

Signals can overlap. Inspect the affected work before judging its quality. An intentionally
failing regression test or a second read after an edit can be appropriate. Reviewing a turn
again or aging it out of the ledger updates the next report automatically.

## Measurement and review

A turn qualifies when a top-level agent invokes a file, search, terminal, or code execution tool.
The ledger counts all observed tools in that turn, including errors. A repeated read means a
successful read with the same path spelling, offset and limit as an earlier successful read in
the turn. The observer remembers up to 512 distinct windows per turn. It tracks up to 128
concurrent turns per registration. Session groups are anonymous and rotate on reload.

Reported tokens include the main loop's metered responses. Responses without usage have a
separate count by subtraction. Tool durations can overlap. A nonzero exit describes a command,
and a zero exit can occur even when a runner skipped tests. Direct invocations of pytest,
scripts/run_tests.sh, just test, cargo test, go test and npm test with simple arguments count
as test runs when a foreground exit code is available. The counts exclude compound commands,
builds such as `lake build`, and background launches, including automatic timeout promotions.
The observer never runs a command or requests a model evaluation.

A completed turn indicates that Hermes returned an answer. After checking the actual work,
use `hermes improve review 7 verified` in a terminal with the observation number you reviewed.
Other choices are `needs_correction`, `rejected` and `unrated`. These are local assessments.
They confer no authority to change agent behavior.

Each profile stores up to 5,000 turns in `experience-ledger/turns.sqlite3` under its Hermes
home. Access prunes turns older than 30 days and skill events and turn-to-skill links
outside the past 14 days. The ledger indexes these links by turn so removing an old
turn can skip unrelated skill loads. Existing profiles gain the index on the next open.
Up to 10,000 skill events retain a timestamp, a change flag and a profile-specific digest
instead of the skill name. The digest key stays in the local database. Turn records contain
numeric measurements, a pseudonymous session group, timing and outcome labels.
Interrupted processes and busy databases
can cause missing observations. Disable collection with `hermes plugins disable experience_ledger`.

To measure cleanup cost, run `python -m evals.ledger_retention` from the checkout
in the Hermes test environment. It creates disposable synthetic profiles and
reports database size and median open time across five copies of each dataset.
The timing includes pruning and commit. It excludes setup and one-time index creation.

## Paired trials

Run `hermes improve hypotheses` before experimenting. Each qualifying signal gets a
fixed intervention, acceptance criteria and the counts that motivated it. Repeat calls
leave pending plans intact and suppress finished plans even after observations expire.
Use `hermes improve history` for all plans and results. The same database retains up to
256 plans indefinitely, including aggregate results and timestamps. No task text,
project names or session groups are copied into this history.

Compare the original and proposed behavior on the same 10 or more distinct held-out
tasks across at least two projects, with the same model and budget. Each pair needs
one eligible turn per arm for the signal defined above. Count affected turns as hits.
Require at least one baseline hit, a relative reduction of at least 20%, no previously
correct task becoming incorrect and no increase in total tokens. Use complete metering.

In a terminal, replace ID and the example counts with your actual measurements.
Recording a valid result is final, including when the comparison fails.

```sh
hermes improve result ID --pairs 10 --projects 2 --baseline-hits 5 --candidate-hits 4 \
  --regressions 0 --baseline-tokens 50000 --candidate-tokens 49000
```

These are operator reports. Hermes checks counts and applies the frozen thresholds.
It cannot verify task independence, pairing or correctness from totals. A pass does
not authorize deployment or change behavior.

## Synthetic replays

Use a supported pending plan ID from `hermes improve hypotheses`. In a terminal run
`hermes improve replay ID --allow-model-calls`. This explicitly opts into up to 100
potentially billable completions on the configured model. The host may retry requests.
The harness sends synthetic tasks to the provider. It exposes no local files,
conversation transcripts, shell or real tools to the model.

Each of ten tasks runs twice with separate histories, alternating which arm goes
first. Both arms have five responses of up to 64 tokens each. Only the candidate gets
the frozen instruction. The harness checks answers against known values and applies
the paired thresholds above. The baseline must solve at least one task. Missing
usage or an unidentified or changing model route aborts the run. A crashed run
can block another attempt for an hour.

- `repeated_reads` counts turns with at least two duplicate reads. Each arm
  must read at least once.
- `multiple_tool_errors` starts with an invalid argument. The model can request
  the schema and retry a simulated lookup with the correct field and value.
- `multiple_nonzero_exits` starts with a failed build. The model can inspect the
  simulated environment and retry with the required directory and profile.

- `approval_required`, `stale_write` and `tool_timeout` simulate asking an operator,
  reading current contents or checking job status before taking the next action.
  Retrying blindly counts as a failure. No real permission is requested or granted.

In each recovery suite, another failed attempt counts as a hit even if the
model recovers later. A correct answer requires a successful operation followed
by the exact returned value. A premature answer or no attempt invalidates the
comparison. Actions are matched against fixed fixture strings and never executed.
Start a recovery replay explicitly in a terminal or grant a separate recovery
allowance. The scheduled read allowance cannot fund these calls.

`hermes improve history` shows one aggregate synthetic report per proposal, retained
with the plan. A completed replay cannot be repeated. Synthetic results leave the
real-project trial open. They never install a change or count as real coding turns.

## Shadow evaluation on daily coding turns

Start a fresh session after updating the plugin. Run `hermes improve shadow` to
inspect evidence collected automatically since installation. Older turns and
interrupted turns are excluded. No model calls, additional reads or changes to the
agent's context are involved.

Within one turn the observer compares the same path, offset and limit across model
responses. A non-read tool or failed read clears the comparison history. Calls from
the same response cannot establish reuse. Complete JSON results up to 131,072
characters with text content are fingerprinted in memory, including metadata and
warnings. Only counts persist alongside the turn and expire with it. Hermes's own
unchanged notices count separately as `already_deduplicated`.

Compare `observed_repeat_turns` with `best_case_repeat_turns`. The latter removes
only byte-identical repeats in hindsight, then recounts turns with two or more
repeats. Different results show where reuse could have served stale information.
Unverified results include failed or unsupported comparisons. Inspect recent examples
with `hermes improve observations --id 7`, substituting a match or risk ID.

Session groups cannot establish project diversity. Operator verdicts assess the
original turn only. This estimate cannot demonstrate correctness, token savings or
what the model would do under a different instruction. It never finalizes a trial.

Use `hermes improve shadow --id ID` to view a repeated-read proposal's synthetic
report alongside later observations. The filter estimates turn start from completion
time and elapsed duration, excluding turns that could overlap proposal creation.
The unfiltered report includes discovery turns.

## Choosing an experiment

`hermes improve status` shows the current recommendation under `next_signal`.
Run `hermes improve priorities` to see the ranked findings and reasons for deferral.
Neither command creates proposals or calls a model. Use
`hermes improve hypotheses --top` to freeze or retrieve only the first ranked plan.
It returns empty lists if nothing qualifies. Without the flag, the command still
considers all recurring signals and lists all pending plans.

The first difference in the following order decides priority, highest first.

1. Adverse turns. A failed turn, rejection or requested correction counts once
   even if the same turn both failed and received a negative verdict.
2. Number of affected turns.
3. Number of affected session groups.
4. Total reported tokens across affected turns. If any ranked finding lacks
   complete metering, the whole ranking uses elapsed milliseconds instead.

Exact ties use ascending signal name. Signals overlap. Whole-turn costs describe
the work associated with a signal and cannot be summed or treated as savings.
Rankings update as evidence expires or reviews change. Frozen plans stay intact.

Finished plans and rejected synthetic replays are deferred. Read reuse also waits
if shadow comparisons exposed different or unverified results, or removing identical
reads would leave the number of affected turns unchanged. This screening uses
all retained shadow observations for discovery. Use the proposal-specific shadow
report for subsequent evaluation.

## Scheduled experiments

An external scheduler can invoke `hermes improve cycle` once a day in the coding
profile. Each invocation walks the ranked list and takes at most one action. It
freezes a new proposal or starts an eligible synthetic replay. Already prepared
plans without a runnable suite stay open for operator review. No scheduler is
installed by enabling the plugin.

For the scheduled read replay, after the proposal is frozen, at least
three more turns across at least two session groups must fall below the repeat
threshold when identical reads are removed in hindsight. The existing ranking
checks still apply. No real files or conversations are sent to the model.

- `hermes improve automation` shows the last decision, attempt outcome and unused
  allowance. Times are Unix seconds. `reserved` means a run started and no final
  outcome has been recorded. Overlapping cycles leave a live reservation alone.
  After one hour, the next cycle reconciles an unfinished attempt as its only
  action. It releases only the matching expired lock and records a failure.
  It never restores credit, retries a request, or assumes the provider did
  not charge. Older attempts without lock identity retain normal lock expiry.
- Failed scheduled runs expose a fixed failure category and a suggested check
  in `hermes improve automation` and `/attention`. The ledger retains only the
  latest scheduled attempt, without provider text, prompts or exception details.
  UTC timestamps distinguish the last attempt from the latest scheduler check.
  A later check that prepared a plan, waited for evidence or budget, or found
  no eligible work moves the failure to weekly startup reminders. After seven
  days, `/attention` hides the failure only while the latest check found no
  eligible work within the past week. The failure remains in `automation`.
  An idle check does not demonstrate provider recovery or authorize a retry.
  Previous failures without a diagnosis remain unknown. Check possible charges
  before authorizing another replay.
- `hermes improve automation --allow-one-replay` in a terminal authorizes one
  attempt on the current read plan within 30 days. Repeating the command replaces
  the allowance. The default is zero. Each attempt allows at most 100 completions
  requesting up to 64 output tokens each. Provider retries and input tokens can
  add cost. The allowance is spent before the first call, even on failure.
- `hermes improve automation --allow-one-recovery` replaces any allowance with one
  recovery attempt under the same 30-day and cost limits. The scheduler ranks only
  turns begun after authorization and selects the highest eligible recovery cause.
  Three affected turns across two session groups are required. While waiting,
  the cycle reserves its selection for recovery. No other plan can spend the grant.
- `hermes improve automation --revoke` cancels an unused allowance. It leaves free
  evaluation enabled. Stop the external scheduler to stop all scheduled work.

Scheduled and manual replays share a lock and a single synthetic result per plan.
See `hermes improve history` for results. No cycle promotes a change or closes
the real-project trial.

## Controlled rollout

1. Run the synthetic replay while the plan is still pending. Check its result with
   `hermes improve history` before finalizing the paired real-project trial with
   `hermes improve result`. Both trials must pass. The real-project counts remain
   operator-reported.
2. Review the frozen instruction. In a terminal run `hermes improve promote ID`
   to opt in for this profile. Only one current, built-in instruction may be active.
3. Inspect `hermes improve rollouts` for retained turn counts and stop reasons.
   Use `hermes improve rollback ID` in a terminal to stop a rollout immediately.

Hermes offers the hint on the opening turn of new top-level CLI sessions when
the first 4,096 characters contain a coding term such as `refactor` or a recognized
source extension such as `.py`. This heuristic can miss or misclassify requests.
The hint uses the existing user-context hook and grants no permissions. Rollback
stops future injections. It cannot retract context already delivered.

Only non-interrupted coding turns where the plugin offered the hint are monitored.
A failed turn or a later `rejected` or `needs_correction` review stops the rollout.
So does a target signal rate above the operator trial's baseline in the latest
ten eligible turns. Read reuse requires turns with reads. This is an early warning,
not a causal comparison. Exposure links expire with the underlying observations.

Rollouts expire after 30 days. Superseded plans and invalid evidence disable the
hint. Stopped IDs cannot be reactivated. The scheduler never grants approval.
