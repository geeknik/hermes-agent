# Shared message token cache

Hermes estimates message tokens repeatedly as a conversation grows. A cache hit
still requires walking the message to detect edits. A flat key records container
types and lengths in traversal order, eliminating most intermediate tuples.
String IDs remain pinned. Numeric values carry their type to distinguish them
from string IDs and from one another.

## Measured results

The offline benchmark uses 600 synthetic messages. Text histories alternate
user and assistant messages. Tool histories alternate function calls and their
results. Each trial clears the shared cache and primes it with the original
history outside the timed region. Unchanged histories use shallow copies.
Edited histories change 30 replies. Reloaded histories use a JSON round trip
before timing, giving the cache fresh string objects.

| History | State | Tokens | Base CPU ms | New CPU ms | Paired wall ms saved | CPU wins / 30 |
|---|---|---:|---:|---:|---:|---:|
| Text | Unchanged | 39,790 | 2.091 | 1.690 | 0.401 | 24 |
| Text | Edited | 42,430 | 3.263 | 2.553 | 0.467 | 25 |
| Text | Reloaded | 39,790 | 21.243 | 20.605 | 0.760 | 19 |
| Tools | Unchanged | 49,690 | 4.766 | 2.942 | 1.683 | 26 |
| Tools | Edited | 52,330 | 5.651 | 4.071 | 1.617 | 26 |
| Tools | Reloaded | 49,690 | 28.156 | 24.091 | 3.471 | 27 |

CPython 3.14.9 on Linux, Intel Core i7-7700K. The harness alternates order
and drops two warmup pairs. CPU columns give median thread time per full
estimate. Wall savings give the median within-pair difference. All estimates
matched. Reloaded text results were too close to claim a reliable gain.
These measurements exclude provider calls, JSON parsing and tool execution.

The ten-call regression fixture used 16,244 bytes before and 5,580 bytes after
for the key tuples, integer objects and pin list counted by the test. The
accounting allowance was 11,400 bytes. This excludes string contents, which
are budgeted separately, and does not measure process memory.

## Reproduction

Use the patched checkout and its test environment. Set `TMPDIR` to your scratch
drive. Only import a trusted baseline. Adjust the CPU number to your machine.

```bash
(
  set -eu
  d=$(mktemp -d "${TMPDIR:?}/token-memo.XXXXXXXX")
  trap 'unlink "$d/baseline.py"; rmdir "$d"' EXIT
  git show b5aad5e931:agent/model_metadata.py > "$d/baseline.py"
  PYTHONHASHSEED=0 PYTHONPATH="$d" taskset -c 3 python -B -m evals.token_accounting.message_memo
)
```
