# Coding experience ledger

Enable the plugin in the profile you use for coding with `hermes plugins enable experience_ledger`.
Start a new session. Use `hermes improve status` to see totals and
`hermes improve observations` for the 20 most recent turns in UTC.
The CLI commands require in-process plugin discovery.

A turn qualifies when a top-level agent invokes a file, search, terminal, or code execution tool.
The ledger counts all observed tools in that turn, including errors. A repeated read means a
successful read with the same path spelling, offset and limit as an earlier successful read in
the turn. The observer remembers up to 512 distinct windows per turn. It tracks up to 128
concurrent turns per registration. Session groups are anonymous and rotate on reload.

Reported tokens include the main loop's metered responses. Responses without usage have a
separate count by subtraction. Tool durations can overlap. A nonzero exit describes a command,
and a zero exit can occur even when a runner skipped tests. Direct invocations of pytest,
scripts/run_tests.sh, just test, cargo test, go test and npm test with simple arguments count
as test runs when a foreground exit code is available. Complex shell commands are omitted from
those counts. The observer never runs a command or requests a model evaluation.

A completed turn indicates that Hermes returned an answer. After checking the actual work,
use `hermes improve review 7 verified` in a terminal with the observation number you reviewed.
Other choices are `needs_correction`, `rejected` and `unrated`. These are local assessments.
They confer no authority to change agent behavior.

Each profile stores up to 5,000 rows in `experience-ledger/turns.sqlite3` under its Hermes
home. Access prunes rows older than 30 days. Only numeric measurements, a pseudonymous
session group, timing and outcome labels persist. Interrupted processes and busy databases
can cause missing observations. Disable collection with `hermes plugins disable experience_ledger`.
