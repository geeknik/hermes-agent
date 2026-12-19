"""Offline benchmark for native Anthropic preflight. Run from the checkout root.

For a paired comparison, export the trusted base revision's agent/message_sanitization.py
as baseline.py in a private directory on PYTHONPATH. Then run
    python -B -m evals.token_accounting.tool_history
Only the orphan check is swapped. No provider calls or session data.
"""
import json
import statistics
import time
from unittest.mock import patch

from agent import message_sanitization
from agent.message_metadata import stamp_reasoning_tokens
from agent.model_metadata import estimate_native_anthropic_messages_tokens_rough as estimate


def history(rounds: int, *, parallel: bool) -> list[dict]:
    rows = [{"role": "user", "content": "Review the changes and run the tests."}]
    for i in range(rounds):
        ids = [f"call_{i}_{j}" for j in range(2 if parallel else 1)]
        row = {
            "role": "assistant", "content": "",
            "tool_calls": [
                {"id": cid, "type": "function",
                 "function": {"name": "read_file", "arguments": json.dumps({"path": f"{cid}.py"})}}
                for cid in ids
            ],
        }
        if i % 5 == 0:
            row["reasoning_details"] = [{"type": "thinking", "thinking": "Check dependencies.",
                                         "signature": "synthetic" * 16}]
            stamp_reasoning_tokens(row, 128)
        rows.append(row)
        for cid in reversed(ids):
            if parallel and i % 17 == 0 and cid == ids[0]:
                rows.append({"role": "user", "content": "Stop and check the next file."})
                break
            rows.append({"role": "tool", "tool_call_id": cid, "content": f"# {cid}\n" + "import math\n" * 20})
    return rows


def main() -> None:
    from baseline import _orphaned_tool_calls

    variants = {"base": _orphaned_tool_calls, "new": message_sanitization._orphaned_tool_calls}
    for parallel in (False, True):
        for rounds in (50, 500, 1500, 3000):
            rows = history(rounds, parallel=parallel)
            expected = estimate(rows)
            samples = []
            for i in range(32):
                pair = {}
                for name in (variants if i % 2 else reversed(variants)):
                    with patch.object(message_sanitization, "_orphaned_tool_calls", variants[name]):
                        before = time.perf_counter_ns()
                        cpu = time.thread_time_ns()
                        actual = estimate(rows)
                        cpu_ms = (time.thread_time_ns() - cpu) / 1_000_000
                        elapsed = (time.perf_counter_ns() - before) / 1_000_000
                    if actual != expected:
                        raise RuntimeError("inconsistent token estimate")
                    pair[name] = {"wall": elapsed, "cpu": cpu_ms}
                if i >= 2:
                    samples.append(pair)
            savings = {
                metric: statistics.median(p["base"][metric] - p["new"][metric] for p in samples)
                for metric in ("wall", "cpu")
            }
            print(json.dumps(dict(parallel=parallel, rounds=rounds, rows=len(rows), tokens=expected,
                                  median_saved_ms=savings, samples_ms=samples)))


if __name__ == "__main__":
    main()
