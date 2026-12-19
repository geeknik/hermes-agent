"""Paired, offline classic CLI rendering benchmark. See cli_streaming.md for setup."""
import json
import statistics
import time
from unittest.mock import patch

import cli
from hermes_cli.cli_stream_mixin import CLIStreamMixin

CODE = (
    "Review complete ✅\n\n```python\n"
    "def keep(items):\n    return [x for x in items if x < 42]\n```\n"
    "All checks passed. The filter keeps the original order and leaves the input sequence unchanged.\n"
)


def chunks_for(size, width):
    text = (CODE * (size // len(CODE) + 1))[:size]
    return [text[i:i + width] for i in range(0, size, width)]


def render(cls, chunks, *, reasoning=False, markdown="raw"):
    stream = cls()
    stream.show_timestamps = False
    stream.show_reasoning = reasoning
    stream.final_response_markdown = markdown
    stream._answer_wrap_word = True
    stream._scrollback_box_width = lambda: 80
    stream._reset_stream_state()
    stream._streamed_text_this_turn = ""
    stream._spinner_text = ""
    previews = []
    stream._invalidate = lambda: previews.append(stream._spinner_text)
    output = []
    with patch.object(cli, "_cprint", output.append), patch.object(cli, "_terminal_width_for_streaming", lambda: 80):
        start = time.perf_counter_ns()
        cpu = time.thread_time_ns()
        for chunk in chunks:
            stream._stream_delta(chunk)
        stream._flush_stream()
        text = stream._streamed_text_this_turn
        cpu_ms = (time.thread_time_ns() - cpu) / 1e6
        wall_ms = (time.perf_counter_ns() - start) / 1e6
    return (output, previews, text), {"cpu": cpu_ms, "wall": wall_ms}


def main():
    import baseline

    variants = {"base": baseline.CLIStreamMixin, "new": CLIStreamMixin}
    for size, width in ((4096, 8), (32768, 8), (131072, 8), (32768, 64), (32768, 1024)):
        chunks = chunks_for(size, width)
        pairs = []
        for i in range(22):
            order = variants if i % 2 else reversed(variants)
            samples = {name: render(variants[name], chunks) for name in order}
            if samples["base"][0] != samples["new"][0]:
                raise RuntimeError("stream rendering changed")
            if i >= 2:
                pairs.append({name: sample[1] for name, sample in samples.items()})
        medians = {name: statistics.median(p[name]["cpu"] for p in pairs) for name in variants}
        saved = statistics.median(p["base"]["wall"] - p["new"]["wall"] for p in pairs)
        print(json.dumps(dict(chars=size, width=width, median_cpu_ms=medians,
                              median_wall_saved_ms=saved, samples_ms=pairs)))


if __name__ == "__main__":
    main()
