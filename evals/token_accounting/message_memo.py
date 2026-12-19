"""Offline paired benchmark. Put the trusted base's agent/model_metadata.py on PYTHONPATH
as baseline.py and run python -B -m evals.token_accounting.message_memo from the checkout.
"""
import json
import statistics
import time

from agent import model_metadata


def history(shape: str) -> list[dict]:
    rows = []
    for i in range(300):
        name = f"module_{i}.py"
        if shape == "text":
            rows.append({"role": "user", "content": f"Please check {name}."})
        else:
            rows.append({"role": "assistant", "content": "", "tool_calls": [
                {"id": f"call_{i}", "type": "function",
                 "function": {"name": "read_file", "arguments": json.dumps({"path": name})}}
            ]})
        rows.append({"role": "tool" if shape == "tools" else "assistant",
                     "content": f"# {name}\n" + "import math\n" * 32})
        if shape == "tools":
            rows[-1]["tool_call_id"] = f"call_{i}"
    return rows


def sample(module, rows, target):
    module._MSG_TOKENS_CACHE.clear()
    module.estimate_messages_tokens_rough(rows)
    start = time.perf_counter_ns()
    cpu = time.thread_time_ns()
    result = module.estimate_messages_tokens_rough(target)
    cpu_ms = (time.thread_time_ns() - cpu) / 1e6
    return result, {"cpu": cpu_ms, "wall": (time.perf_counter_ns() - start) / 1e6}


def main() -> None:
    import baseline

    variants = {"base": baseline, "new": model_metadata}
    for shape in ("text", "tools"):
        rows = history(shape)
        for mode in ("unchanged", "edited", "reloaded"):
            target = [row.copy() for row in rows]
            if mode == "edited":
                for row in target[1::20]:
                    row["content"] += "# revised\n" * 32
            elif mode == "reloaded":
                target = json.loads(json.dumps(rows))
            expected = sample(baseline, rows, target)[0]
            pairs = []
            for i in range(32):
                pair = {}
                for name in (variants if i % 2 else reversed(variants)):
                    tokens, pair[name] = sample(variants[name], rows, target)
                    if tokens != expected:
                        raise RuntimeError("inconsistent estimate")
                if i >= 2:
                    pairs.append(pair)
            medians = {name: statistics.median(p[name]["cpu"] for p in pairs) for name in variants}
            saved = statistics.median(p["base"]["wall"] - p["new"]["wall"] for p in pairs)
            print(json.dumps(dict(shape=shape, mode=mode, tokens=expected, median_cpu_ms=medians,
                                  median_wall_saved_ms=saved, samples_ms=pairs)))


if __name__ == "__main__":
    main()
