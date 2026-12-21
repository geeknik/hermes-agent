"""Bounded, untrusted runner output hints. Never infer the pipeline's exit status."""

import re


_COMMAND = re.compile(
    r"(?:cd +[\w./~-]+ +&& +)?(?:[A-Za-z_]\w*=[\w./:~-]* +)*"
    r"(?:(?:[\w./~-]+/)?python[0-9.]* +-m +(?=unittest|pytest))?"
    r"(?P<runner>unittest|pytest|go test|(?:(?:npx|pnpm|yarn|bunx) +)?vitest run)"
    r"(?: +[\w./:=@+-]+)*(?: +2>&1)?"
    r"(?: *\| *tail(?: +(?:-n +)?-?[0-9]{1,5})?|; +echo +[\w:=?$-]+)?",
    re.ASCII,
)
_TIME = r"[0-9]{1,8}(?:\.[0-9]{1,9})?s"
_COUNT = r"[1-9][0-9]{0,8}"
_UNIT = re.compile(rf"Ran {_COUNT} tests? in {_TIME}")
_GO = re.compile(rf"(ok|FAIL)[ \t]+\S+[ \t]+(?:{_TIME}|\(cached\))")
_PYTEST = re.compile(rf"({_COUNT} (?:passed|failed|errors?)(?:, {_COUNT} (?:passed|failed|errors?))*) in {_TIME}")
_VITEST = re.compile(r"Test Files +(.+) \(([0-9]{1,9})\)")
_TESTS = re.compile(r"Tests +(.+) \(([0-9]{1,9})\)")


_PIPELINE = re.compile(
    r"(?:cd [\w./~-]+ && )?(?:timeout [1-9][0-9]{0,5}s? )?"
    r"(?:(?:python3? -m )?pytest|python3? -m (?:unittest|py_compile)|go test|cargo (?:test|check|build)"
    r"|npm test|ruff check|mypy|tsc --noEmit|lake build|(?:lake env )?lean)"
    r"(?: +[\w./:=@+-]+)*(?: 2>&1)? *\| *(?:head|tail)(?: (?:-n )?-?[0-9]{1,5})?"
    r"(?:; *|\n)echo +(?P<quote>\"?)(?P<label>(?:EXIT|exit|RC|rc|status|STATUS|LEAN_EXIT)(?:=|: ?| ))"
    r"\$\{PIPESTATUS\[0\]\}(?P=quote)", re.ASCII,
)


def wrapper_status(current: str, command: str, output: object) -> str:
    """A printed Bash status is untrusted, even when the final echo succeeded."""
    if current == "mixed" or not isinstance(output, str) or len(output) > 131072 or len(command) > 4096:
        return current
    match = _PIPELINE.fullmatch(command)
    if not match:
        return current
    label = match["label"]
    last = output.removesuffix("\n").removesuffix("\r").rsplit("\n", 1)[-1]
    if not last.startswith(label) or output.count(label) != 1:
        return current
    code = last[len(label):]
    if not re.fullmatch(r"0|[1-9][0-9]{0,2}", code) or int(code) >= 124:
        return current
    hint = "zero_seen" if code == "0" else "nonzero_seen"
    return hint if current in ("none", hint) else "mixed"


def _vitest_summary(match: re.Match) -> str | None:
    counts = {}
    for part in match[1].split(" | "):
        item = re.fullmatch(rf"({_COUNT}) (passed|failed)", part)
        if not item or item[2] in counts:
            return None
        counts[item[2]] = int(item[1])
    if sum(counts.values()) != int(match[2]):
        return None
    return "failure_seen" if "failed" in counts else "pass_seen"


def _signal(runner: str, line: str, previous: str) -> str | None:
    if runner == "unittest" and _UNIT.fullmatch(previous):
        if line == "OK":
            return "pass_seen"
        if re.fullmatch(r"FAILED \((?:failures|errors)=[1-9][0-9]{0,8}(?:, errors=[1-9][0-9]{0,8})?\)", line):
            return "failure_seen"
    elif runner == "go test" and (package := _GO.fullmatch(line)):
        return "pass_seen" if package[1] == "ok" else "failure_seen"
    elif runner == "pytest" and _PYTEST.fullmatch(line.strip("= ")):
        return "failure_seen" if "failed" in line or "error" in line else "pass_seen"
    elif runner.endswith("vitest run") and (files := _VITEST.fullmatch(previous)) and (tests := _TESTS.fullmatch(line)):
        result = _vitest_summary(tests)
        return result if result == _vitest_summary(files) else None
    return None


def observe(current: str, command: str, output: object) -> str:
    """Combine markers across commands, without retaining lines or command arguments."""
    if current == "mixed" or not isinstance(output, str) or len(output) > 131072 or len(command) > 4096:
        return current
    invocation = _COMMAND.fullmatch(command.strip(" "))
    if not invocation:
        return current
    previous = ""
    for raw in output.split("\n"):
        line = raw.strip(" \t\r")
        if not line:
            continue
        if len(line) <= 512 and (signal := _signal(invocation["runner"], line, previous)):
            if current not in ("none", signal):
                return "mixed"
            current = signal
        previous = line if len(line) <= 512 else ""
    return current
