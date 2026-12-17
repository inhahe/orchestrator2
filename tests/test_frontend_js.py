"""Run the jsdom frontend suites as part of `pytest tests/`.

The bugs these cover live entirely in the browser -- a hidden window that stops
trimming its message list and then crawls when shown, and a WebSocket that dies
while hidden and never comes back -- so they can only be tested in a DOM.
Rather than keep a second, separately-remembered test command, shell out to node
and surface the output here.

Every ``tests/*.test.js`` is picked up automatically, so a new suite needs no
change to this file.  Mutation-checked by ``tools/mutate.py``.

Skips -- rather than fails -- when node or the jsdom dependency is absent, so
the Python suite still runs on a machine that has never had npm run in it.
Install with: python tools/npm_install.py   (it keeps node_modules on the
fast drive, design.md section 10), or npm install in the project root.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SUITES = sorted(p.name for p in Path(__file__).resolve().parent.glob("*.test.js"))


def _node() -> str | None:
    return shutil.which("node")


def test_frontend_suites_are_discovered():
    """A glob that silently matches nothing would make every test below vanish
    without failing anything."""
    assert SUITES, "no tests/*.test.js found -- the JS suites are not running"


def _run(suite: str, out: Path, err: Path) -> tuple[int, str, str]:
    """Run *suite* under node: (its exit code, what it printed, and what it
    printed to stderr).  Each goes to a file, *out* and *err*, not a pipe,
    and is read once node has exited: a pipe's handle that a process
    started meanwhile inherits stays open after node exits (Windows), and a
    run reading the pipe would then wait out its timeout and lose what node
    said.  Apart, so that nothing on stderr comes after the summary.  Read
    as UTF-8, which is what node writes."""
    with open(out, "wb") as f, open(err, "wb") as e:
        proc = subprocess.run([_node(), str(ROOT / "tests" / suite)], cwd=str(ROOT),
                              stdout=f, stderr=e, timeout=300)
    return (proc.returncode, out.read_text(encoding="utf-8", errors="replace"),
            err.read_text(encoding="utf-8", errors="replace"))


@pytest.mark.skipif(_node() is None, reason="node is not installed")
@pytest.mark.parametrize("suite", SUITES)
def test_frontend_js_suite(suite: str, tmp_path: Path):
    if not (ROOT / "node_modules" / "jsdom").is_dir():
        pytest.skip("jsdom not installed -- run `python tools/npm_install.py`")

    code, output, errors = _run(suite, tmp_path / "out.txt", tmp_path / "err.txt")
    shown = "\n" + output + ("\n[stderr]\n" + errors if errors.strip() else "")
    assert code == 0, shown

    # Its summary is the runner's last line: a suite one of whose tests
    # never finished stops before it and still exits 0 (node, with nothing
    # left to wait on), and one that ran no assertions at all would too.
    # Not merely a line anywhere: a test may print one of its own.  The
    # mutation sweep holds a suite to the same (tools/mutate.py _all_passed).
    lines = output.strip().splitlines()
    m = re.fullmatch(r"(\d+)/(\d+) passed", lines[-1].strip()) if lines else None
    assert m, "its last line is no '<n>/<n> passed' summary:" + shown
    passed, total = int(m.group(1)), int(m.group(2))
    assert total > 0, "suite reported zero tests:" + shown
    assert passed == total, shown
