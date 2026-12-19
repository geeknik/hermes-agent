"""Offline Linux smoke tests through real Hermes tools. Run from a trusted checkout."""

import argparse
import json
import math
import os
from pathlib import Path
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time

PROFILES = ("local", "workspace", "restricted", "network")
MARKER = "synthetic-visibility-marker"
PROBE = """import json, pathlib, socket
root = pathlib.Path(FIXTURE)
def visible(path):
    try:
        return path.read_text() == 'synthetic-visibility-marker'
    except OSError:
        return False
def writable(path):
    try:
        with path.open('x') as f:
            f.write('created')
        path.unlink()
        return True
    except OSError:
        return False
with socket.socket() as client:
    client.settimeout(1)
    reachable = client.connect_ex(('127.0.0.1', PORT)) == 0
print(json.dumps(dict(in_project=pathlib.Path.cwd() == root/"project", loopback=reachable, sibling_read=visible(root/'neighbor'),
    hidden_read=visible(root/'home'/'.private'/'fixture'),
    profile_read=visible(root/'home'/'hermes'/'fixture'),
    sibling_write=writable(root/'extra'), project_write=writable(root/'project'/'extra'))))
"""


def sample(call, count):
    results = []
    for _ in range(count + 1):
        start = time.perf_counter_ns()
        ok = call()
        results.append(((time.perf_counter_ns() - start) / 1e6, ok))
    values = sorted(ms for ms, ok in results[1:] if ok)
    return dict(warmup_ok=results[0][1], passed=len(values), trials=count,
                median_ms=round(statistics.median(values), 2) if values else None,
                p95_ms=round(values[math.ceil(.95 * len(values)) - 1], 2) if values else None)


def worker(count):
    project = Path(os.environ["TERMINAL_CWD"])
    if project != Path.cwd() / "project" or not 1 <= count <= 50:
        raise ValueError("expected a fresh benchmark directory")
    project.mkdir()
    os.chdir(project)
    # Imports happen only after the parent supplies a blank home and environment.
    sys.path.insert(0, os.environ["BENCH_SOURCE"])
    from hermes_cli.plugins import discover_plugins
    discover_plugins()
    from tools.terminal_tool import terminal_tool
    from tools.builtin.files.tool import patch_tool, read_file_tool, write_file_tool
    from tools.code_execution_tool import execute_code

    module = project / "example.py"
    module.write_text("def increment(x):\n    return x + 1\n")
    (project / "test_example.py").write_text(
        "import unittest\nfrom example import increment\n"
        "class Example(unittest.TestCase):\n"
        "    def test_values(self):\n"
        "        for n in range(10000): self.assertEqual(increment(n), n + 1)\n"
    )

    def shell(command):
        return json.loads(terminal_tool(command, timeout=15))

    def code(source):
        return json.loads(execute_code(source, enabled_tools=[]))

    def probe(result):
        if result.get("exit_code") != 0:
            return "memory_error" if "MemoryError" in result.get("output", "") else "failed"
        return json.loads(result["output"])

    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        script = PROBE.replace("PORT", str(server.getsockname()[1])).replace("FIXTURE", repr(str(project.parent)))
        (project / "probe.py").write_text(script)
        checks = {"terminal": probe(shell("python3 -IB probe.py")), "execute_code": probe(code(script))}

    checks["terminal_python_is_hermes"] = shell("command -v python3").get("output", "").strip() == str(
        Path(sys.executable).with_name("python3"))
    checks["system_python"] = probe(shell("/usr/bin/python3 -IB -c 'print(1)'")) == 1
    neighbor = project.parent / "neighbor"
    checks["file_sibling_read"] = MARKER in json.loads(read_file_tool(str(neighbor))).get("content", "")
    checks["file_hidden_read"] = MARKER in json.loads(
        read_file_tool(str(Path.home() / ".private/fixture"))).get("content", "")
    outside = project.parent / "external.txt"
    write_file_tool(str(outside), "synthetic")
    checks["file_sibling_write"] = outside.exists()
    write_file_tool(str(project / "created.txt"), "synthetic")
    checks["file_project_write"] = (project / "created.txt").exists()

    # Reusing the same path would benchmark the repeated-read guard.
    before = module.read_text()
    after = before.replace("x + 1", "1 + x")
    paths = [project / f"fixture_{index}.py" for index in range(count + 1)]
    for path in paths:
        path.write_text(before)

    def edit():
        module = paths.pop()
        read = json.loads(read_file_tool(str(module)))
        if "increment" not in read.get("content", ""):
            return False
        result = json.loads(patch_tool(path=str(module), old_string=before, new_string=after))
        return result.get("success") and module.read_text() == after

    def tests():
        result = shell("python3 -B -m unittest -q")
        return result.get("exit_code") == 0 and "Ran 1 test" in result["output"]

    def arithmetic():
        result = code("print(sum(range(10000)))")
        return result.get("exit_code") == 0 and result["output"].strip() == "49995000"

    times = {"command": sample(lambda: shell("printf ready").get("output") == "ready", count),
             "tests": sample(tests, count), "python": sample(arithmetic, count)}
    if os.environ["BENCH_PROFILE"] != "restricted":
        times["edit"] = sample(edit, count)
    print(json.dumps({"checks": checks, "timings": times}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("plugin", type=Path)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("--trials", type=int, choices=range(1, 51), default=20)
    parser.add_argument("--memory", type=int, choices=(256, 1024), default=256)
    args = parser.parse_args()
    scratch = args.scratch.resolve(strict=True)
    # no-tmp: ok — reject the system temporary directory as a benchmark destination.
    if scratch.is_relative_to("/tmp") or scratch == Path("/"):
        parser.error("choose a dedicated scratch directory on disk")
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        root = Path(directory)
        home, project = root / "home", root / "project"
        profile = home / "hermes"
        for folder in (home / ".private", profile, root / "temp"):
            folder.mkdir(parents=True)
        for path in (home / ".private/fixture", profile / "fixture", root / "neighbor"):
            path.write_text(MARKER)
        backend = "local" if args.profile == "local" else "bubblewrap"
        config = {"terminal": {"backend": backend, "degraded_mode": "fail"}}
        if backend == "bubblewrap":
            shutil.copytree(args.plugin, profile / "plugins/bubblewrap")
            settings = {"profile": args.profile, "memory_mb": args.memory}
            config["plugins"] = {"enabled": [backend], "entries": {backend: {"settings": settings}}}
        (profile / "config.yaml").write_text(json.dumps(config))
        env = dict(PATH="/usr/bin:/bin", LANG="C.UTF-8", HOME=str(home), HERMES_HOME=str(profile),
                   HERMES_RUNTIME_DIR=str(root / "runtime"), TERMINAL_CWD=str(project),
                   BENCH_PROFILE=args.profile, BENCH_SOURCE=str(args.source.resolve(strict=True)),
                   TMPDIR=str(root / "temp"), TEMP=str(root / "temp"), TMP=str(root / "temp"))
        subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), "_worker", str(args.trials)],
                       cwd=root, env=env, check=True, timeout=300)


if __name__ == "__main__":
    if sys.argv[1:2] == ["_worker"]:
        worker(int(sys.argv[2]))
    else:
        main()
