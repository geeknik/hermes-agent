# Capturing and validating provider usage

An anchor binds a provider token count to the messages it priced. Hermes
checks the last message and the complete priced prefix. Both checks need
the last message's digest. Reusing that digest within one operation avoids
encoding the last message twice. The JSON encoder also reuses its settings
across messages. Each operation computes fresh digests, including for nested
tool calls. Nothing new is persisted or cached across conversations.

## Offline benchmark

Each sample captures an anchor and validates a previously saved baseline
anchor against a JSON-reloaded copy. Synthetic histories alternate assistant
tool calls with tool results. Two stress cases replace one result with
1 MiB of ASCII text while keeping the number of messages fixed. JSON reload,
model calls, network time and storage I/O are outside the timed region.

| Messages | Large result | Base CPU ms | New CPU ms | Paired wall ms saved | CPU wins / 30 |
|---:|---|---:|---:|---:|---:|
| 50 | None | 0.578 | 0.483 | 0.101 | 24 |
| 600 | None | 7.323 | 6.070 | 1.480 | 27 |
| 2,000 | None | 25.513 | 21.276 | 3.176 | 27 |
| 600 | First tool result | 20.516 | 18.759 | 1.431 | 23 |
| 600 | Last tool result | 39.792 | 22.449 | 19.112 | 30 |

Linux, Intel Core i7-7700K, CPython 3.14.9, one pinned logical CPU. The
harness alternates order and discards two warmup pairs. CPU columns show
median thread time for each implementation. Wall savings are the median of
within-pair differences. Every pair produced identical anchors and token
counts. The largest saving applies only while the large result is last.

## Reproduce

Use the patched checkout's test environment and set `TMPDIR` to a scratch
drive. Use a trusted baseline because the benchmark imports its Python code.
Adjust CPU 3 to match the machine.

```bash
(
  set -eu
  d=$(mktemp -d "${TMPDIR:?}/anchor.XXXXXXXX")
  trap 'unlink "$d/baseline.py"; rmdir "$d"' EXIT
  git show b5aad5e931:agent/usage_anchor.py > "$d/baseline.py"
  PYTHONHASHSEED=0 PYTHONPATH="$d" taskset -c 3 python -B -m evals.token_accounting.usage_anchor
)
```
