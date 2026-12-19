"""Read-only counts from the active profile's current agent log."""

import os
import re
import stat
from collections import Counter
from pathlib import Path

_LIMIT = 32 * 1024 * 1024
_RECORD = re.compile(
    rb"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} INFO (?:"
    rb"agent\.side_question_request: prompt_suggestion plugin=\? "
    rb"outcome=(?P<outcome>ok|empty|timeout|error|refused:(?:server_side_tools|runtime_changed|agent_provider|moa)) "
    rb"calls=(?P<calls>\d{1,12}) in=(?P<input_tokens>\d{1,12}) cache_read=(?P<cache_read_tokens>\d{1,12}) "
    rb"cache_write=(?P<cache_write_tokens>\d{1,12}) out=(?P<output_tokens>\d{1,12}) latency=(?P<seconds>\d{1,8}\.\d)s"
    rb"|agent\.prompt_suggestion: prompt suggestion dropped "
    rb"\((?:empty|no answer|not one short line|markup|assistant voice|repeats the last prompt), \d{1,12} chars\)"
    rb"|agent\.prompt_suggestion: suggestion_metric event=(?P<prediction>published|exact|extended|missed)"
    rb"|hermes_cli\.prompt_suggestion: suggestion_metric event=(?P<cli>shown|accepted|dismissed) "
    rb"chars=(?P<chars>[1-9]\d?|1[01]\d|120)"
    rb")\r?\n",
    re.MULTILINE,
)


def _tail(path: Path) -> tuple[bytes, dict]:
    try:
        if not stat.S_ISDIR(path.parent.lstat().st_mode):
            return b"", {"status": "unavailable"}
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            return b"", {"status": "unavailable"}
        flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with open(path, "rb", buffering=0, opener=lambda p, f: os.open(p, f | flags)) as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(before, opened):
                return b"", {"status": "unavailable"}
            offset = max(0, opened.st_size - _LIMIT)
            if offset:
                stream.seek(offset - 1)
            # Keep a preceding byte so ^ cannot match a prefix clipped off a longer line.
            data = stream.read(_LIMIT + int(bool(offset)))
    except FileNotFoundError:
        return b"", {"status": "missing"}
    except OSError:
        return b"", {"status": "unavailable"}
    return data, {
        "status": "current_log_only",
        "truncated": bool(offset),
        "partial_line": bool(data and (not data.endswith(b"\n") or (offset and not data.startswith(b"\n")))),
    }


def report(home: Path) -> dict:
    data, coverage = _tail(home / "logs" / "agent.log")
    generation = dict.fromkeys(("calls", "input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens"), 0)
    outcomes: Counter[str] = Counter()
    prediction = dict.fromkeys(("published", "exact", "extended", "missed"), 0)
    cli = dict.fromkeys(("shown", "accepted", "dismissed", "inserted_chars"), 0)
    dropped = 0
    seconds = 0.0
    for match in _RECORD.finditer(data, int(bool(coverage.get("truncated")))):
        if match["outcome"]:
            outcomes[match["outcome"].decode()] += 1
            seconds += float(match["seconds"])
            for key in generation:
                generation[key] += int(match[key])
        elif match["prediction"]:
            prediction[match["prediction"].decode()] += 1
        elif match["cli"]:
            event = match["cli"].decode()
            cli[event] += 1
            if event == "accepted":
                cli["inserted_chars"] += int(match["chars"])
        else:
            dropped += 1

    hits = prediction["exact"] + prediction["extended"]
    scored = hits + prediction["missed"]
    return {
        "coverage": coverage,
        "generation": {
            **generation, "outcomes": dict(outcomes), "dropped": dropped,
            "mean_latency_seconds": round(seconds / outcomes.total(), 3) if outcomes else None,
        },
        "prediction": {**prediction, "scored": scored, "match_rate": hits / scored if scored else None},
        "classic_cli": cli,
    }
