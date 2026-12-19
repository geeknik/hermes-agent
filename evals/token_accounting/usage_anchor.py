"""Compare usage anchor capture and validation against a trusted baseline.py on PYTHONPATH.

Run python -B -m evals.token_accounting.usage_anchor in the candidate checkout.
"""
import json
import statistics
import time

from agent import usage_anchor


def history(rounds: int, large: str) -> list[dict]:
    rows = []
    for i in range(rounds):
        name = f"module_{i}.py"
        rows.append({"role": "assistant", "content": "", "tool_calls": [{
            "type": "function", "id": str(i),
            "function": {"name": "read_file", "arguments": json.dumps({"path": name})},
        }]})
        rows.append({"role": "tool", "tool_call_id": str(i), "content": f"# {name}\n" + "import math\n" * 24})
    if large:
        rows[-1 if large == "last" else 1]["content"] = "x" * (1024 * 1024)
    return rows


def measure(module, rows, reloaded, saved):
    start = time.perf_counter_ns()
    cpu = time.thread_time_ns()
    anchor = module.capture_usage_anchor(60000, 100, rows)
    tokens = module.anchored_context_tokens(reloaded, saved)
    cpu_ms = (time.thread_time_ns() - cpu) / 1e6
    wall_ms = (time.perf_counter_ns() - start) / 1e6
    if anchor != saved or tokens != 60100:
        raise RuntimeError("anchor mismatch")
    return {"cpu": cpu_ms, "wall": wall_ms}


def main() -> None:
    import baseline

    variants = {"base": baseline, "new": usage_anchor}
    for rounds, large in ((25, ""), (300, ""), (1000, ""), (300, "first"), (300, "last")):
        rows = history(rounds, large)
        saved = baseline.capture_usage_anchor(60000, 100, rows)
        reloaded = json.loads(json.dumps(rows))
        pairs = []
        for i in range(32):
            order = variants if i % 2 else reversed(variants)
            pair = {name: measure(variants[name], rows, reloaded, saved) for name in order}
            if i >= 2:
                pairs.append(pair)
        medians = {name: statistics.median(p[name]["cpu"] for p in pairs) for name in variants}
        savings = statistics.median(p["base"]["wall"] - p["new"]["wall"] for p in pairs)
        print(json.dumps(dict(rows=len(rows), large=large, median_cpu_ms=medians,
                              median_wall_saved_ms=savings, samples_ms=pairs)))


if __name__ == "__main__":
    main()
