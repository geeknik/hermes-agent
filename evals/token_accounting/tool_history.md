# Native Anthropic token estimation in tool-heavy histories

Each assistant tool call needs an adjacent result to preserve signed thinking.
The previous check copied the entire remaining history before scanning the adjacent
tool rows. With 3,000 single-call rounds, those slices copied 9 million row
references per estimate. Indexing only adjacent rows removes the quadratic copying.
Each match removes a normalized ID from the set of outstanding calls.

## Results

The benchmark times the full `estimate_native_anthropic_messages_tokens_rough`
function on synthetic messages. One in five rounds carries stamped thinking.
Parallel rounds issue two calls with reversed results and interrupt every 17th
round before the last result. The two shapes have different sizes, so compare
implementations within each row only.

| Calls per round | Rounds | Estimated tokens | Base CPU ms | New CPU ms | Paired wall ms saved | CPU wins / 30 |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 50 | 7,627 | 0.86 | 0.92 | 0.01 | 16 |
| 1 | 500 | 76,297 | 9.35 | 8.54 | 0.83 | 25 |
| 1 | 1,500 | 229,897 | 34.53 | 26.46 | 7.86 | 30 |
| 1 | 3,000 | 461,797 | 85.91 | 54.39 | 32.28 | 29 |
| 2 | 50 | 12,938 | 1.47 | 1.31 | 0.02 | 25 |
| 2 | 500 | 130,380 | 15.77 | 14.97 | 0.56 | 20 |
| 2 | 1,500 | 392,903 | 55.89 | 44.32 | 11.88 | 29 |
| 2 | 3,000 | 788,929 | 140.87 | 86.85 | 54.99 | 30 |

CPython 3.14.9 on Linux, Intel Core i7-7700K, one pinned logical CPU.
The harness alternates execution order, discards two warmup pairs and checks
identical estimates on every call. CPU columns are separate medians of thread
time. Wall savings are the median of within-pair differences. The 50-round
differences are too small to draw practical conclusions. The largest inputs
are stress tests and may exceed a session's compaction threshold. These results
exclude provider time and do not measure end-to-end turn latency or billing.

## Reproduction

From the patched checkout with the test environment active, set `TMPDIR` to
your scratch drive. Use a trusted baseline because Python imports its module.
The harness swaps only the orphan check and prints per-pair milliseconds as JSON.
Choose an available CPU in place of 3 if needed.

```bash
(
  set -eu
  d=$(mktemp -d "${TMPDIR:?}/tool-history.XXXXXXXX")
  trap 'rm -f "$d/baseline.py"; rmdir "$d"' EXIT
  git show b5aad5e931:agent/message_sanitization.py > "$d/baseline.py"
  PYTHONHASHSEED=0 PYTHONPATH="$d" taskset -c 3 python -B -m evals.token_accounting.tool_history
)
```
