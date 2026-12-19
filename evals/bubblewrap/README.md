# Bubblewrap backend evaluation

This Linux diagnostic runs synthetic commands through the Hermes terminal,
file and Python tools. It does not contact a model, install a plugin in your
profile, modify gateway settings or use a real project. Its only network
probe targets a temporary listener on host loopback.

## Reproduce

Use a trusted checkout and a PM-prepared Hermes Python interpreter. Review
the plugin source before running it. Plugin code itself runs in the host
interpreter. A disposable profile is not a security boundary for a plugin.

Set `BENCH_DISK` to an existing private, disk-backed scratch directory,
outside the checkout. Use Linux with working user namespaces, Bubblewrap,
util-linux prlimit and a system Python 3. From the checkout root run in Bash:

```bash
(
  set -eu
  umask 077
  work=$(mktemp -d "${BENCH_DISK:?}/hermes-bench.XXXXXXXX")
  trap 'rm -rf -- "$work"' EXIT
  export TMPDIR="$work" TEMP="$work" TMP="$work"
  pin=e4bebe24b33aabd1680aec8409b6d79699b3a8d0
  git init -q "$work/plugins"
  git -C "$work/plugins" fetch --depth=1 https://github.com/NousResearch/hermes-official-plugins.git "$pin"
  git -C "$work/plugins" checkout "$pin" -- bubblewrap
  for spec in local:256 workspace:256 workspace:1024 restricted:1024 network:1024; do
    echo "$spec"
    python -IB evals/bubblewrap/measure.py "$PWD" "$work/plugins/bubblewrap" "$work" \
      "${spec%:*}" --memory "${spec#*:}" --trials 20
  done
)
```

Only the Git fetch needs external access. To run offline, supply an already
reviewed plugin directory as the second argument. The local backend ignores
the memory flag. The other profiles use a per-process virtual address-space
limit in MiB. The network profile permits host networking.

Each process uses a fresh project and home, one warmup per operation, then
20 timed calls. Check `passed` and `warmup_ok` before interpreting successful
calls' median and nearest-rank p95 wall time. A completed measurement can
report failed tool calls. Results exclude discovery and fixture creation.

- **Command** runs a shell builtin and checks its output.
- **Tests** runs Python unittest with 10,000 assertions and checks the test count.
- **Python** runs a small computation with `execute_code` and checks the answer.
- **Edit** reads and patches a fresh Python file, then checks the bytes on disk.
  Restricted mode skips this timing and probes write denial separately.

The access checks use absolute fixture paths because remote Python calls may
start outside the project. A true value means the operation succeeded. The
hidden marker is in a synthetic home dot directory. The sibling is a
non-hidden file beside the project. A failed probe is inconclusive.

## Phase 1 results

Linux x86-64, plugin 1.5.5 at the pin above. Desktop used Hermes
`84df77f43e` with bwrap 0.13.1, server used `4894e8506f` with bwrap 0.12.0.
The intervening commits changed documentation and contribution guidance.
Both invoked the same PM Python 3.14.9 binary by SHA-256. The synthetic
homes did not contain either host's live Hermes profile.

Median / p95 in milliseconds. Each reported timing represents 20 successful
calls. These are fixed-order smoke measurements under ordinary host load.
Small differences are inconclusive. The two hosts have different hardware,
storage and kernels. Compare profiles within a host.

| Host | Profile | MiB | Command | Tests | Python | Edit |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Desktop | local | n/a | 34.2 / 41.7 | 105.5 / 179.7 | 1.4 / 1.6 | 12.6 / 15.3 |
| Desktop | workspace | 256 | 25.0 / 31.5 | 0/20 passed | 0/20 passed | 277.4 / 589.9 |
| Desktop | workspace | 1024 | 48.6 / 64.7 | 156.0 / 230.3 | 379.1 / 744.6 | 467.1 / 728.6 |
| Desktop | restricted | 1024 | 33.3 / 43.9 | 88.5 / 105.6 | 478.5 / 737.9 | skipped |
| Desktop | network | 1024 | 24.9 / 30.6 | 121.8 / 220.0 | 400.6 / 579.2 | 352.9 / 576.4 |
| Server | local | n/a | 29.0 / 32.0 | 131.2 / 132.2 | 3.7 / 4.2 | 16.9 / 21.0 |
| Server | workspace | 256 | 57.5 / 60.6 | 146.5 / 147.4 | 646.0 / 674.9 | 441.1 / 447.8 |
| Server | workspace | 1024 | 58.5 / 62.1 | 148.5 / 181.9 | 646.0 / 677.9 | 441.3 / 449.7 |
| Server | restricted | 1024 | 57.4 / 60.7 | 146.6 / 182.2 | 643.1 / 675.2 | skipped |
| Server | network | 1024 | 57.5 / 62.0 | 146.7 / 181.0 | 621.7 / 650.2 | 439.9 / 453.9 |

### Findings

- At 256 MiB, both Python entry points on the desktop returned memory errors.
  Directly limiting the same Python with prlimit reproduced the startup
  problem outside Hermes. An unrestricted startup showed 267,108 KiB of
  virtual address space on the desktop and 38,928 KiB on the server.
  Both used about 14 MiB resident. A 1,024 MiB test limit worked on both.
  Check the actual project interpreter and workload before choosing limits.
- For every successful sandbox probe, the terminal and Python tools could
  read the ordinary sibling but could neither write there nor read the
  hidden or profile marker. The file tools also read the sibling, missed
  the hidden marker and could not write outside the project. All three
  paths allowed project writes in workspace and network mode, and refused
  them in restricted mode. Local controls allowed all tested operations.
- Only local and network reached the host loopback listener. No external
  egress, proxy, plugin, hook or MCP isolation was tested. The plugin's
  default profile is network. Read access to neighboring files makes
  these profiles unsuitable for separating confidential projects.
- Each Bubblewrap configuration logged 22 remote kernel startup failures
  across the probe, warmup and 20 Python calls. The per-call fallback ran
  outside the project working directory and showed the same access limits
  as the terminal in successful probes. Use absolute project paths.
  End-to-end timings include fallback overhead. They do not isolate its
  share of latency. No persistent Python state was assumed.

Keep the local default. Before enabling unattended work, require an explicit
filesystem allowlist, a disposable project copy and successful interpreter
and tool checks. Benchmark the fallback and edit paths on representative
builds before considering interactive use.
