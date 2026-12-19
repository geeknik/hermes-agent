# Classic CLI streaming

The CLI can skip the reasoning tag search when it is outside a reasoning
block and the buffered text, including any partial tag, contains no `<`.
It also accumulates visible text in a per-turn string buffer. An interrupted
turn can still compare the final reply with what the user has already seen,
including text rendered before a tool call.

## Results

Each sample streams a synthetic response with prose, Python fences, a less-than
comparison and Unicode. The benchmark captures the formatted output in memory
at 80 columns with word wrapping enabled. It measures the whole response from
the first chunk through the final flush and retrieval of the visible text.
Each pair must match on output, spinner previews and visible text.

| Characters | Characters per chunk | Base CPU ms | New CPU ms | Paired wall ms saved | CPU wins / 40 |
|---:|---:|---:|---:|---:|---:|
| 4,096 | 8 | 6.26 | 1.80 | 4.52 | 40 |
| 32,768 | 8 | 51.49 | 13.78 | 37.82 | 40 |
| 131,072 | 8 | 255.66 | 55.00 | 200.92 | 40 |
| 32,768 | 64 | 12.20 | 8.29 | 3.91 | 40 |
| 32,768 | 1,024 | 6.22 | 6.17 | 0.05 | 25 |

Linux, CPython 3.14.9, Intel Core i7-7700K. Two runs each alternate execution
order and discard two warmup pairs. CPU times are pooled medians of thread time
over 40 pairs. Wall savings are the median within-pair difference.
The 1,024-character chunks showed no reliable gain. Results exclude inference,
network delays, terminal I/O and physical screen updates. The separate TUI and
desktop renderers are outside this benchmark.

## Reproduce

Run from the patched checkout with the test environment active. Set `TMPDIR`
to a scratch drive and choose an available logical CPU. Only import a trusted
baseline. Each output line contains the raw pairs for one workload.

```bash
(
  set -eu
  d=$(mktemp -d "${TMPDIR:?}/cli-stream.XXXXXXXX")
  trap 'unlink "$d/baseline.py"; rmdir "$d"' EXIT
  git show b5aad5e931:hermes_cli/cli_stream_mixin.py > "$d/baseline.py"
  for run in 1 2; do
    PYTHONHASHSEED=0 PYTHONPATH="$d" taskset -c 3 python -B -m evals.cli_streaming
  done
)
```
