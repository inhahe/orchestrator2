"""``tools/mutate.py`` sweeps a copy of the project, never the project.

Reported 2026-10-02: copy_session.py was deleted by accident and restored from
a backup that held a mutant.  The backup had been taken while a sweep had the
file mutated in place.  A live tree has other readers as well: the hub serves
static/ fresh to every tab that loads, and other agents edit it.  The sweep now
copies the project to a scratch directory and mutates only the copy.

These drive the real tool against small projects made for the purpose, so they
check the mechanism, not the targets.  Most put a recorder in place of ``run``
-- what the source looked like each time the suite would have run -- and a few
run real pytest in the copy.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / "tools" / "mutate.py"


def _load():
    """A fresh instance of the tool's module: the tests patch its globals."""
    spec = importlib.util.spec_from_file_location("mutate_under_test", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def scratches(tmp_path):
    return tmp_path / "scratches"


@pytest.fixture
def mutate(monkeypatch, scratches):
    mod = _load()
    # Every copy these tests make goes here, never into the real temp dir.
    monkeypatch.setenv("ORCH2_MUTATE_SCRATCH", str(scratches))
    return mod


# --- a project to sweep --------------------------------------------------------

CALC = (
    "LIMIT = 10\n"
    "FLAG_A = False\n"
    "FLAG_B = False\n"
    "\n"
    "\n"
    "def add(a, b):\n"
    "    return a + b\n"
)

TEST_CALC = (
    "import hashlib\n"
    "import os\n"
    "\n"
    "import calc\n"
    "\n"
    "\n"
    "def test_add():\n"
    "    assert calc.add(2, 2) == 4\n"
    "\n"
    "\n"
    "def test_limit():\n"
    "    assert calc.LIMIT == 10\n"
    "\n"
    "\n"
    "def test_never_both_flags():\n"
    "    assert not (calc.FLAG_A and calc.FLAG_B)\n"
    "\n"
    "\n"
    "def test_the_project_itself_is_the_original():\n"
    "    # Runs inside every mutant's run: the file the sweep was asked about\n"
    "    # must be untouched while its copy is mutated.\n"
    "    live = os.environ.get('LIVE_CALC')\n"
    "    if live:\n"
    "        with open(live, 'rb') as f:\n"
    "            assert hashlib.sha256(f.read()).hexdigest() == os.environ['LIVE_SHA']\n"
)

MUTATIONS = [
    ("add subtracts", "    return a + b\n", "    return a - b\n"),
    ("a comment changes nothing", "LIMIT = 10\n", "LIMIT = 10  # same\n"),
    ("flag A alone is harmless", "FLAG_A = False\n", "FLAG_A = True\n"),
    ("flag B alone is harmless", "FLAG_B = False\n", "FLAG_B = True\n"),
    ("a different limit, the same size", "LIMIT = 10\n", "LIMIT = 11\n"),
    ("an anchor that is not there", "LIMIT = 99\n", "LIMIT = 98\n"),
]

SURVIVORS = [
    "calc: a comment changes nothing",
    "calc: flag A alone is harmless",
    # Survives only if flag A was put back first: both set is caught.
    "calc: flag B alone is harmless",
    "calc: an anchor that is not there  [anchor not unique]",
]


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True,
                   capture_output=True)


def _project(root: Path, *, git: bool = True, crlf: bool = False) -> Path:
    """calc.py, a suite for it, and what a copy must leave out."""
    root.mkdir(parents=True)
    nl = "\r\n" if crlf else "\n"
    (root / "calc.py").write_bytes(CALC.replace("\n", nl).encode())
    (root / "tests").mkdir()
    (root / "tests" / "test_calc.py").write_bytes(TEST_CALC.encode())
    (root / ".gitignore").write_bytes(b"*.log\n__pycache__/\nnode_modules/\n")
    (root / "notes.log").write_bytes(b"x" * 1000)
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "calc.cpython-314.pyc").write_bytes(b"stale")
    (root / "node_modules" / "pkg").mkdir(parents=True)
    (root / "node_modules" / "pkg" / "index.js").write_bytes(b"module.exports = 1;\n")
    if git:
        if not shutil.which("git"):
            pytest.skip("git is not installed")
        _git(root, "init", "-q")
        _git(root, "add", "calc.py", "tests/test_calc.py", ".gitignore")
    # Untracked but not ignored: part of the project.
    (root / "helper.py").write_bytes(b"# not committed yet\n")
    return root


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def _snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    """Every file under *root*, with its bytes and modification time."""
    return {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in root.rglob("*") if p.is_file()}


def _copies(parent: Path) -> list[Path]:
    return sorted(parent.glob("orchestrator2-mutate-*")) if parent.exists() else []


def _target(mutate, monkeypatch, project: Path, targets=None) -> None:
    monkeypatch.setattr(mutate, "ROOT", project)
    monkeypatch.setattr(mutate, "TARGETS", targets or {
        "calc": ("calc.py", "tests/test_calc.py", MUTATIONS, "pytest")})


def _recorder(mutate, monkeypatch, src_rel="calc.py", *, interrupt_at=None):
    """Put a recorder in place of ``run``: (root, source bytes) at each call.
    Every run passes, unless *interrupt_at* names the call that is Ctrl-C."""
    seen: list[tuple[Path, bytes]] = []

    def fake(runner, test_rel, root, timeout=300.0, *, show_failure=False):
        if interrupt_at is not None and len(seen) == interrupt_at:
            raise KeyboardInterrupt
        seen.append((Path(root), (Path(root) / src_rel).read_bytes()))
        return True

    monkeypatch.setattr(mutate, "run", fake)
    return seen


# --- the copy -------------------------------------------------------------------

def test_the_copy_is_the_project_and_nothing_else(mutate, tmp_path, scratches):
    project = _project(tmp_path / "proj")
    copy = mutate.make_scratch(project)
    assert copy.parent == scratches
    assert copy.name.startswith(f"orchestrator2-mutate-{os.getpid()}-")
    assert _files(copy) == {"calc.py", "tests/test_calc.py", ".gitignore",
                            "helper.py", "node_modules/pkg/index.js"}
    assert (copy / "calc.py").read_bytes() == (project / "calc.py").read_bytes()


def test_without_git_it_leaves_out_the_same_things(mutate, tmp_path, monkeypatch):
    project = _project(tmp_path / "proj", git=False)
    (project / ".git").mkdir()          # not a repository git can read
    (project / ".git" / "junk").write_bytes(b"x")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    copy = mutate.make_scratch(project)
    assert _files(copy) == {"calc.py", "tests/test_calc.py", ".gitignore",
                            "helper.py", "node_modules/pkg/index.js"}


def test_a_copy_that_fails_halfway_is_not_left_behind(mutate, tmp_path, scratches,
                                                       monkeypatch):
    project = _project(tmp_path / "proj")
    real_copy2 = shutil.copy2
    calls = []

    def flaky(src, dst, *a, **kw):
        calls.append(src)
        if len(calls) == 2:
            raise OSError("disk full")
        return real_copy2(src, dst, *a, **kw)

    monkeypatch.setattr(mutate.shutil, "copy2", flaky)
    with pytest.raises(OSError):
        mutate.make_scratch(project)
    assert _copies(scratches) == []


def test_a_scratch_directory_inside_the_project_is_refused(mutate, tmp_path,
                                                           monkeypatch):
    # git would list the copies as project files, and each copy would hold the
    # last one.
    project = _project(tmp_path / "proj")
    monkeypatch.setenv("ORCH2_MUTATE_SCRATCH", str(project / "scratch"))
    with pytest.raises(SystemExit):
        mutate.make_scratch(project)
    assert not (project / "scratch").exists()


# --- the sweep --------------------------------------------------------------------

def test_the_project_is_never_written(mutate, tmp_path, monkeypatch):
    project = _project(tmp_path / "proj")
    before = _snapshot(project)
    _target(mutate, monkeypatch, project)
    seen = _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py"])
    assert _snapshot(project) == before
    assert seen and all(root != project for root, _ in seen)
    # ...and the mutants were written somewhere: the copy.
    original = (project / "calc.py").read_bytes()
    assert all(src != original for _, src in seen[1:])


def test_each_mutant_is_the_original_with_one_change(mutate, tmp_path, monkeypatch):
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project)
    seen = _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py"])
    applied = [(old, new) for _n, old, new in MUTATIONS if old in CALC]
    assert [src for _, src in seen] == \
        [CALC.encode()] + [CALC.replace(old, new).encode() for old, new in applied]


def test_line_endings_are_kept(mutate, tmp_path, monkeypatch):
    project = _project(tmp_path / "proj", crlf=True)
    _target(mutate, monkeypatch, project)
    seen = _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py"])
    crlf = CALC.replace("\n", "\r\n")
    assert seen[0][1] == crlf.encode()
    old, new = MUTATIONS[0][1], MUTATIONS[0][2]
    assert seen[1][1] == crlf.replace(old.replace("\n", "\r\n"),
                                      new.replace("\n", "\r\n")).encode()


def test_the_copy_is_put_back_for_the_next_target(mutate, tmp_path, monkeypatch):
    # Several targets test the same file in one copy.
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project, {
        "first": ("calc.py", "tests/test_calc.py", MUTATIONS[:1], "pytest"),
        "second": ("calc.py", "tests/test_calc.py", MUTATIONS[2:3], "pytest"),
    })
    seen = _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py"])
    baseline_of_second = seen[2][1]
    assert baseline_of_second == CALC.encode()


def test_the_copy_is_deleted_afterwards(mutate, tmp_path, scratches, monkeypatch):
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project)
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py"])
    assert _copies(scratches) == []


def test_the_copy_is_deleted_when_the_sweep_is_interrupted(mutate, tmp_path,
                                                            scratches, monkeypatch):
    project = _project(tmp_path / "proj")
    before = _snapshot(project)
    _target(mutate, monkeypatch, project)
    _recorder(mutate, monkeypatch, interrupt_at=2)
    with pytest.raises(KeyboardInterrupt):
        mutate.main(["mutate.py"])
    assert _copies(scratches) == []
    assert _snapshot(project) == before


def test_a_leftover_mutbak_stops_the_run(mutate, tmp_path, scratches, monkeypatch,
                                          capsys):
    # The old in-place sweep, killed mid-mutation, left the original here and
    # perhaps a mutant in calc.py.  Copying that would sweep the mutant.
    project = _project(tmp_path / "proj")
    (project / "calc.py.mutbak").write_bytes(CALC.encode())
    _target(mutate, monkeypatch, project)
    seen = _recorder(mutate, monkeypatch)
    assert mutate.main(["mutate.py"]) == 2
    assert "calc.py.mutbak" in capsys.readouterr().out
    assert seen == [] and _copies(scratches) == []


# --- copies left by runs that were killed ---------------------------------------

def _dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_a_killed_runs_copy_is_deleted_and_a_running_ones_kept(mutate, tmp_path,
                                                               scratches):
    abandoned = scratches / f"orchestrator2-mutate-{_dead_pid()}-abc"
    running = scratches / f"orchestrator2-mutate-{os.getpid()}-xyz"
    unrelated = scratches / "something-else"
    for d in (abandoned, running, unrelated):
        d.mkdir(parents=True)
        (d / "f").write_bytes(b"x")
    mutate.make_scratch(_project(tmp_path / "proj"))
    assert not abandoned.exists()
    assert running.exists() and unrelated.exists()


def test_only_scratch_names_carry_a_pid(mutate):
    assert mutate._owner_pid("orchestrator2-mutate-123-abc") == 123
    assert mutate._owner_pid("orchestrator2-mutate-abc") is None
    assert mutate._owner_pid("orchestrator2-mutate-123") is None
    assert mutate._owner_pid("other-123-abc") is None


def test_a_read_only_file_does_not_strand_the_copy(mutate, tmp_path):
    d = tmp_path / "copy"
    d.mkdir()
    f = d / "locked.py"
    f.write_bytes(b"x")
    os.chmod(f, stat.S_IREAD)
    assert mutate._rmtree(d) is True
    assert not d.exists()


# --- real runs in the copy -------------------------------------------------------

def test_a_real_sweep_catches_what_it_should(mutate, tmp_path, scratches,
                                             monkeypatch, capsys):
    project = _project(tmp_path / "proj")
    before = _snapshot(project)
    live = project / "calc.py"
    monkeypatch.setenv("LIVE_CALC", str(live))
    monkeypatch.setenv("LIVE_SHA", hashlib.sha256(live.read_bytes()).hexdigest())
    _target(mutate, monkeypatch, project)
    assert mutate.main(["mutate.py"]) == 1
    out = capsys.readouterr().out
    assert "caught   add subtracts" in out
    assert "caught   a different limit, the same size" in out
    for name in SURVIVORS:
        assert f"  survivor: {name}" in out, out
    assert "2/6 caught overall" in out
    assert _snapshot(project) == before
    assert _copies(scratches) == []


def test_python_compiles_each_run_from_the_source(mutate, tmp_path, monkeypatch):
    # A mutant the same size as the source before it, written within the same
    # second, matches a cached .pyc's mtime-and-size check.
    # The tool must be what turns bytecode off.  Under a sweep this suite runs
    # with it off already, inherited, and so passed whatever the tool did.
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    project = _project(tmp_path / "proj")
    copy = mutate.make_scratch(project)
    assert mutate.run("pytest", "tests/test_calc.py", copy)
    assert not list(copy.rglob("__pycache__")), "the run wrote bytecode"
    src = copy / "calc.py"
    st = src.stat()
    src.write_bytes(src.read_bytes().replace(b"LIMIT = 10", b"LIMIT = 11"))
    os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert src.stat().st_size == st.st_size
    assert not mutate.run("pytest", "tests/test_calc.py", copy), \
        "the run used the bytecode of the source before"


def test_no_run_of_a_sweep_may_show_a_dialog(mutate, tmp_path, monkeypatch):
    """A mutant can send a launch down a path that shows a dialog -- a
    "launch failed" message box on the desktop of whoever is at the
    machine -- which nothing would close: every run is told ORCH2_NO_DIALOG,
    whatever the environment the sweep was started in (this suite's own
    guard sets it, so it is taken away here)."""
    monkeypatch.delenv("ORCH2_NO_DIALOG", raising=False)
    envs = []

    def ran(cmd, **kw):
        envs.append(kw["env"])
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(mutate.subprocess, "run", ran)
    assert mutate.run("pytest", "tests/test_calc.py", tmp_path)
    assert envs and all(env.get("ORCH2_NO_DIALOG") == "1" for env in envs)


# --- mutants that would fail wherever they ran -------------------------------------
#
# Their catch says nothing about what they claim to break: a SyntaxError or a
# NameError fails every test that loads the file.

def _sweep_one(mutate, tmp_path, monkeypatch, mutation, *, src="calc.py",
               text=None):
    project = _project(tmp_path / "proj")
    if text is not None:
        (project / src).write_bytes(text.encode())
    _target(mutate, monkeypatch, project, {
        "one": (src, "tests/test_calc.py", [mutation], "pytest")})
    seen = _recorder(mutate, monkeypatch, src)
    mutate.main(["mutate.py"])
    return seen


def test_a_mutant_that_does_not_parse_is_not_run(mutate, tmp_path, monkeypatch,
                                                 capsys):
    seen = _sweep_one(mutate, tmp_path, monkeypatch,
                      ("add is cut short", "    return a + b\n", "    return a +\n"))
    out = capsys.readouterr().out
    assert len(seen) == 1, "the mutant was run"
    assert "survivor: one: add is cut short  [mutant does not compile" in out, out


def test_a_mutant_only_the_compiler_rejects_is_not_run(mutate, tmp_path,
                                                       monkeypatch, capsys):
    # It parses: 'break' outside a loop is the compiler's error.
    seen = _sweep_one(mutate, tmp_path, monkeypatch,
                      ("add stops early", "    return a + b\n", "    break\n"))
    out = capsys.readouterr().out
    assert len(seen) == 1, "the mutant was run"
    assert "[mutant does not compile: 'break' outside loop" in out, out


def test_a_target_that_does_not_compile_does_not_end_the_run(mutate, tmp_path,
                                                             monkeypatch, capsys):
    # Its tests passed without loading it, so its mutants run unchecked, and
    # the targets after it still run.
    project = _project(tmp_path / "proj")
    (project / "broken.py").write_bytes(b"def broken(:\n    X = 1\n")
    _target(mutate, monkeypatch, project, {
        "broken": ("broken.py", "tests/test_calc.py",
                   [("x moves", "    X = 1\n", "    X = 2\n")], "pytest"),
        "calc": ("calc.py", "tests/test_calc.py", MUTATIONS[:1], "pytest"),
    })
    seen = _recorder(mutate, monkeypatch, "broken.py")
    mutate.main(["mutate.py"])
    out = capsys.readouterr().out
    assert "broken.py does not compile" in out, out
    assert "=== calc:" in out, "the run ended at the target that does not compile"
    assert len(seen) == 4, "a mutant was not run"


CALC_JS = "function add(a, b) {\n  return a + b;\n}\n"


def _sweep_js(mutate, tmp_path, monkeypatch, mutation, *, text=CALC_JS):
    """Sweep calc.js with *mutation*; ``node --check`` is real, the suite
    is the recorder."""
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    project = _project(tmp_path / "proj")
    (project / "calc.js").write_bytes(text.encode())
    _target(mutate, monkeypatch, project, {
        "js": ("calc.js", "tests/test_calc.py", [mutation], "node")})
    seen = _recorder(mutate, monkeypatch, "calc.js")
    mutate.main(["mutate.py"])
    return seen


def test_a_javascript_mutant_that_does_not_parse_is_not_run(mutate, tmp_path,
                                                            monkeypatch, capsys):
    seen = _sweep_js(mutate, tmp_path, monkeypatch,
                     ("add is cut short", "  return a + b;\n", "  return a +;\n"))
    out = capsys.readouterr().out
    assert len(seen) == 1, "the mutant was run"
    assert ("survivor: js: add is cut short  "
            "[mutant does not parse: SyntaxError") in out, out


@pytest.mark.parametrize("script,passes", [
    # The suites' runner: each test awaited in turn, then a summary.
    ("console.log('\\n2/2 passed'); process.exit(0);", True),
    ("console.log('\\n1/2 passed'); process.exit(0);", False),
    ("console.log('\\n2/2 passed'); process.exit(1);", False),
    # A test that awaits what never settles: the runner never gets to its
    # summary, and node, with nothing left to wait on, exits 0.
    ("console.log('  FAIL  x'); (async () => { await new Promise(() => {}); "
     "console.log('\\n1/1 passed'); process.exit(0); })();", False),
    # A test that prints such a line of its own: not the runner's summary,
    # which comes last.
    ("console.log('1/1 passed'); console.log('\\n1/2 passed'); process.exit(0);", False),
])
def test_a_node_suite_passes_only_when_it_says_all_passed(mutate, tmp_path, script, passes):
    """A mutant whose suite stopped short at a test that never finished was
    counted as surviving: run() went by node's exit code alone."""
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    (tmp_path / "s.test.js").write_text(script, encoding="utf-8")

    assert mutate.run("node", "s.test.js", tmp_path) is passes


def test_a_javascript_mutant_that_parses_is_run(mutate, tmp_path, monkeypatch):
    seen = _sweep_js(mutate, tmp_path, monkeypatch,
                     ("add subtracts", "return a + b;", "return a - b;"))
    assert len(seen) == 2, "the mutant was not run"


def test_a_javascript_mutant_is_parsed_as_a_page_parses_a_script(
        mutate, tmp_path, monkeypatch, capsys):
    # A top-level return: fine in the CommonJS module ``node --check``
    # assumes, illegal in a <script>, which is how the page loads it.
    seen = _sweep_js(mutate, tmp_path, monkeypatch,
                     ("add is replaced by a return", CALC_JS, "return 1;\n"))
    out = capsys.readouterr().out
    assert len(seen) == 1, "the mutant was run"
    assert "Illegal return statement" in out, out


def test_a_javascript_target_that_does_not_parse_runs_its_mutants_unchecked(
        mutate, tmp_path, monkeypatch, capsys):
    seen = _sweep_js(mutate, tmp_path, monkeypatch,
                     ("add subtracts", "return a + b;", "return a - b;"),
                     text="function add(a, b) {\n  return a + b;\n")
    out = capsys.readouterr().out
    assert "calc.js does not parse as JavaScript" in out, out
    assert len(seen) == 2, "the mutant was not run"


def _node_that_fails(mutate, monkeypatch, *, after=0):
    """Make node fail for reasons of its own -- Python run with node's
    arguments exits 2 -- once *after* checks have gone to the real one."""
    real = shutil.which("node")
    calls = []

    def node():
        calls.append(1)
        return real if len(calls) <= after else sys.executable

    monkeypatch.setattr(mutate, "_node", node)


def test_a_javascript_target_node_cannot_check_runs_its_mutants_unchecked(
        mutate, tmp_path, monkeypatch, capsys):
    # Refused, the mutant would be a false survivor: node, not the code, failed.
    _node_that_fails(mutate, monkeypatch)
    seen = _sweep_js(mutate, tmp_path, monkeypatch,
                     ("add subtracts", "return a + b;", "return a - b;"))
    out = capsys.readouterr().out
    assert "calc.js's mutants are run unchecked: node exited" in out, out
    assert len(seen) == 2, "the mutant was not run"


def test_a_javascript_mutant_node_cannot_check_is_run_and_says_so(
        mutate, tmp_path, monkeypatch, capsys):
    _node_that_fails(mutate, monkeypatch, after=1)     # the target's check passes
    seen = _sweep_js(mutate, tmp_path, monkeypatch,
                     ("add subtracts", "return a + b;", "return a - b;"))
    out = capsys.readouterr().out
    assert "run unchecked: node exited" in out, out
    assert len(seen) == 2, "the mutant was not run"


def test_without_node_javascript_mutants_run_unchecked(mutate, tmp_path,
                                                       monkeypatch, capsys):
    monkeypatch.setattr(mutate, "_node", lambda: None)
    seen = _sweep_js(mutate, tmp_path, monkeypatch,
                     ("add subtracts", "return a + b;", "return a - b;"))
    out = capsys.readouterr().out
    assert "run unchecked: node is not installed" in out, out
    assert len(seen) == 2, "the mutant was not run"


def test_a_mutant_naming_something_undefined_is_not_run(mutate, tmp_path,
                                                        monkeypatch, capsys):
    pytest.importorskip("pyflakes")
    seen = _sweep_one(mutate, tmp_path, monkeypatch,
                      ("add calls a helper", "    return a + b\n",
                       "    return _no_such_helper(a, b)\n"))
    out = capsys.readouterr().out
    assert len(seen) == 1, "the mutant was run"
    assert ("survivor: one: add calls a helper  "
            "[mutant names undefined _no_such_helper]") in out, out


def test_what_the_original_leaves_undefined_is_not_blamed_on_the_mutant(
        mutate, tmp_path, monkeypatch):
    # Real sources have them: a name a test or another module injects.
    pytest.importorskip("pyflakes")
    seen = _sweep_one(mutate, tmp_path, monkeypatch,
                      ("the limit moves", "LIMIT = 10\n", "LIMIT = 11\n"),
                      text=CALC + "\n\ndef late():\n    return injected_later\n")
    assert len(seen) == 2, "the mutant was not run"


def test_a_baseline_that_fails_says_why(mutate, tmp_path, monkeypatch, capsys):
    project = _project(tmp_path / "proj")
    (project / "calc.py").write_bytes(CALC.replace("LIMIT = 10", "LIMIT = 12").encode())
    copy = mutate.make_scratch(project)
    assert mutate.sweep("calc", "calc.py", "tests/test_calc.py", MUTATIONS,
                        "pytest", root=copy) is None
    out = capsys.readouterr().out
    assert "BASELINE FAILS" in out
    assert "test_limit" in out, "nothing said which test failed"


def test_a_target_whose_baseline_fails_counts_none_of_its_mutants_as_tried(
        mutate, tmp_path, monkeypatch, capsys):
    # The summary said "3/4 caught overall" here: three of them the mutants
    # of a target none was tried on.
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project, {
        "calc": ("calc.py", "tests/test_calc.py", MUTATIONS, "pytest"),
        "other": ("calc.py", "tests/test_calc.py", MUTATIONS[:1], "pytest")})
    runs = []

    def run(runner, test_rel, root, timeout=300.0, *, show_failure=False):
        runs.append(show_failure)
        # calc's baseline fails, other's passes, and other's mutant is caught.
        return show_failure and len(runs) > 1

    monkeypatch.setattr(mutate, "run", run)
    assert mutate.main(["mutate.py", "calc:1-3", "other"]) == 1
    out = capsys.readouterr().out
    assert runs == [True, True, False], out
    _, _, summary = out.partition("\n1/1 caught overall\n")
    assert "  BASELINE FAILS: calc, so none of its mutants was tried\n" in summary, out
    assert "survivor" not in summary, out


# --- what it prints -------------------------------------------------------------

# Neither is in cp1252, what Windows gives a pipe or a file.
NAME = "\u2715 add subtracts \u2713"

DRIVER = (
    "import importlib.util, sys\n"
    "from pathlib import Path\n"
    "spec = importlib.util.spec_from_file_location('mut', sys.argv[1])\n"
    "mod = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(mod)\n"
    "mod.ROOT = Path(sys.argv[2])\n"
    "mod.TARGETS = {'calc': ('calc.py', 'tests/test_calc.py',\n"
    "               [(sys.argv[3], '    return a + b\\n', '    return a - b\\n')],\n"
    "               'pytest')}\n"
    "runs = []\n"
    "def run(runner, test_rel, root, timeout=300.0, *, show_failure=False):\n"
    "    runs.append(1)\n"
    "    return len(runs) == 1            # the baseline passes; the mutant is caught\n"
    "mod.run = run\n"
    "sys.exit(mod.cli(['mutate.py']))\n"
)


def test_a_name_a_pipe_cannot_encode_does_not_end_the_sweep(tmp_path, scratches):
    """Run as a program, with stdout a cp1252 pipe: the name is printed whole,
    and the summary after it is not lost to a UnicodeEncodeError."""
    project = _project(tmp_path / "proj")
    driver = tmp_path / "drive.py"
    driver.write_text(DRIVER, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}
    env.update(PYTHONIOENCODING="cp1252", ORCH2_MUTATE_SCRATCH=str(scratches))
    p = subprocess.run([sys.executable, str(driver), str(TOOL), str(project), NAME],
                       capture_output=True, env=env, timeout=120)
    out = p.stdout.decode("utf-8")
    assert p.returncode == 0, out + p.stderr.decode("utf-8", "replace")
    assert f"caught   {NAME}" in out, out
    assert "1/1 caught overall" in out, out
    assert _copies(scratches) == []


def test_a_failing_baseline_is_read_as_python_wrote_it(mutate, tmp_path,
                                                       monkeypatch, capsys):
    """A Python suite writes a pipe in the locale's encoding (cp1252 here),
    not UTF-8: read as UTF-8, its em dash came out as U+FFFD."""
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    monkeypatch.setattr(mutate.locale, "getpreferredencoding", lambda *_a: "cp1252")
    project = _project(tmp_path / "proj")
    (project / "tests" / "test_calc.py").write_bytes(
        b"import calc\n\n\ndef test_limit():\n"
        b"    assert calc.LIMIT == 12, 'the limit \\u2014 not twelve'\n")
    copy = mutate.make_scratch(project)
    assert mutate.sweep("calc", "calc.py", "tests/test_calc.py", MUTATIONS,
                        "pytest", root=copy) is None
    out = capsys.readouterr().out
    assert "the limit \u2014 not twelve" in out, out


# --- sweeping only some mutants ---------------------------------------------------
#
# Agents kept writing throwaway drivers to sweep part of a target: hours spent
# on a whole one to check a handful of mutants.  A narrowed run must try only
# what it was asked to, refuse what is not there rather than report a clean
# "0/0", and say what it chose, so that a report cannot misstate it.

def _tried(out: str) -> list[int]:
    """The indices of the mutants a run tried, run or refused, as it printed
    them in the sweep."""
    return [int(i) for i in
            re.findall(r"^ *(\d+)\. (?:SURVIVED|caught  |SKIP)", out, re.M)]


def _mutants_of(seen) -> list[bytes]:
    """The sources a recorder saw after each target's baseline."""
    return [src for _, src in seen[1:]]


def _calc_with(*picked: int) -> list[bytes]:
    """calc.py as each of the 1-based *picked* MUTATIONS makes it, those whose
    anchor is there."""
    return [CALC.replace(MUTATIONS[i - 1][1], MUTATIONS[i - 1][2]).encode()
            for i in picked if MUTATIONS[i - 1][1] in CALC]


@pytest.mark.parametrize("arg,picked", [
    ("calc:2-4", [2, 3, 4]),
    ("calc:1,3-4,6", [1, 3, 4, 6]),
    ("calc:5", [5]),
    ("calc:6", [6]),                        # the last: refused, its anchor gone
    ("calc:3-4,2-3", [2, 3, 4]),            # overlapping, out of order
    ("calc: 1 - 2 , 4", [1, 2, 4]),
])
def test_only_the_mutants_chosen_by_index_are_tried(mutate, tmp_path, monkeypatch,
                                                    capsys, arg, picked):
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project)
    seen = _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", arg])
    out = capsys.readouterr().out
    assert _tried(out) == picked, out
    assert _mutants_of(seen) == _calc_with(*picked)


def test_a_target_named_twice_is_swept_once_with_both_choices(mutate, tmp_path,
                                                              monkeypatch, capsys):
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project)
    seen = _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "calc:4-5", "calc:1"])
    out = capsys.readouterr().out
    assert out.count("=== calc:") == 1, out
    assert _tried(out) == [1, 4, 5]
    assert _mutants_of(seen) == _calc_with(1, 4, 5)
    # Named alone as well: the whole target.
    mutate.main(["mutate.py", "calc:1", "calc"])
    assert _tried(capsys.readouterr().out) == [1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize("args,said", [
    (["calc:7"], "calc:7: 7 is not there: calc has 6 mutants, 1-6"),
    (["calc:0"], "0 is not there: calc has 6 mutants, 1-6"),
    (["calc:5-7"], "5-7 is not there: calc has 6 mutants, 1-6"),
    (["calc:4-2"], "calc:4-2: 4-2 runs backwards"),
    (["calc:x"], "'x' is not an index or a range"),
    (["calc:2x"], "'2x' is not an index or a range"),
    (["calc:"], "'' is not an index or a range"),
    (["calc:1,"], "'' is not an index or a range"),
    (["calc:1", "nosuch:1"], "unknown target(s): nosuch"),
    (["--name", "flag", "--name", "no such name"],
     "no mutant of any target has a name containing 'no such name'"),
    # The flags are 3 and 4: outside the indices, so the name matches nothing.
    (["calc:1-2", "--name", "flag"],
     "no mutant of the targets asked for has a name containing 'flag'"),
    (["--bogus"], "unrecognized arguments: --bogus"),     # argparse's, on stderr
])
def test_a_choice_of_what_is_not_there_is_refused(mutate, tmp_path, scratches,
                                                  monkeypatch, capsys, args, said):
    # Refused before anything is copied or run: never a "0/0 caught".
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project)
    seen = _recorder(mutate, monkeypatch)
    assert mutate.main(["mutate.py", *args]) == 2
    out, err = capsys.readouterr()
    assert said in out + err, out + err
    assert "caught" not in out, out
    assert seen == [] and _copies(scratches) == []


@pytest.mark.parametrize("args,picked", [
    (["--name", "FLAG"], [3, 4]),                       # in any case
    (["--name", "flag a", "--name", "limit"], [3, 5]),  # either
    (["calc:1-3", "--name", "flag"], [3]),              # within the indices
    (["--name", "flag", "calc:4-6"], [4]),              # in any order
    (["calc:1-3", "--name", "flag", "calc:4-6"], [3, 4]),
])
def test_mutants_chosen_by_name(mutate, tmp_path, monkeypatch, capsys, args, picked):
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project)
    seen = _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", *args])
    assert _tried(capsys.readouterr().out) == picked
    assert _mutants_of(seen) == _calc_with(*picked)


def test_a_narrowed_run_says_what_it_chose(mutate, tmp_path, monkeypatch, capsys):
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project, {
        "calc": ("calc.py", "tests/test_calc.py", MUTATIONS, "pytest"),
        "other": ("calc.py", "tests/test_calc.py", MUTATIONS[:1], "pytest")})
    _recorder(mutate, monkeypatch)
    assert mutate.main(["mutate.py", "calc:1,3-4", "other"]) == 1
    out = capsys.readouterr().out
    chosen = ("Sweeping only these mutants:\n"
              "  calc:1,3-4  (3 of 6)\n"
              "      1. add subtracts\n"
              "      3. flag A alone is harmless\n"
              "      4. flag B alone is harmless\n"
              "  other: all 1\n")
    before, _, summary = out.partition("caught overall")
    assert before.startswith(chosen), out
    assert summary.startswith("\n" + chosen), out
    assert "=== calc: calc.py x tests/test_calc.py, mutants 1,3-4 of 6 ===" in out
    assert "0/3 caught, mutants 1,3-4 of 6" in out
    assert "=== other: calc.py x tests/test_calc.py ===" in out
    assert "\n0/4 caught overall" in out


def test_a_target_none_of_whose_mutants_is_chosen_is_left_out(mutate, tmp_path,
                                                              monkeypatch, capsys):
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project, {
        "calc": ("calc.py", "tests/test_calc.py", MUTATIONS, "pytest"),
        "other": ("calc.py", "tests/test_calc.py", MUTATIONS[:1], "pytest")})
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "--name", "flag"])
    out = capsys.readouterr().out
    assert "other" not in out, out
    assert _tried(out) == [3, 4]


def test_a_whole_run_says_nothing_of_a_choice(mutate, tmp_path, monkeypatch, capsys):
    project = _project(tmp_path / "proj")
    _target(mutate, monkeypatch, project)
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py"])
    out = capsys.readouterr().out
    assert "Sweeping only" not in out
    assert "=== calc: calc.py x tests/test_calc.py ===" in out
    assert "\n0/6 caught overall" in out
    assert _tried(out) == [1, 2, 3, 4, 5, 6]


# --- ... and those changed since a revision -----------------------------------------

def _commit(root: Path, *paths: str) -> None:
    # Neither a signing key nor a hook of the user's may refuse it.
    _git(root, "add", *paths)
    _git(root, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=",
         "commit", "-q", "-m", "a commit")


def _tool_then(root: Path, mutations, src: str = "calc.py",
               tests: str = "tests/test_calc.py") -> None:
    """Commit a tools/mutate.py whose target calc has *mutations* of *src*,
    under *tests*: what the tool held at that revision."""
    (root / "tools").mkdir(exist_ok=True)
    (root / "tools" / "mutate.py").write_text(
        f"TARGETS = {{'calc': ({src!r}, {tests!r}, {mutations!r}, 'pytest')}}\n",
        encoding="utf-8")
    _commit(root, "tools/mutate.py")


CALC_THEN = (
    "LIMIT = 10\n"
    "FLAG_A = False\n"
    "FLAG_B = False\n"
    "FLAG_C = False\n"
    "\n"
    "\n"
    "def add(a, b):\n"
    "    return a + b\n"
)

#: As it stands: the limit's line changed around its partial anchor, FLAG_C
#: deleted right after FLAG_B's line.
CALC_NOW = CALC_THEN.replace("LIMIT = 10\n", "LIMIT = 10  # the cap\n") \
                    .replace("FLAG_C = False\n", "")

MUTANTS_THEN = [
    ("the limit grows", "LIMIT = 10", "LIMIT = 11"),
    ("flag A alone is harmless", "FLAG_A = False\n", "FLAG_A = True\n"),
    ("flag B alone is harmless", "FLAG_B = False\n", "FLAG_B = True\n"),
    ("flag C alone is harmless", "FLAG_C = False\n", "FLAG_C = True\n"),
    ("add subtracts", "    return a + b\n", "    return a - b\n"),
]

MUTANTS_NOW = [
    MUTANTS_THEN[0],      # 1: its line changed                        chosen
    MUTANTS_THEN[1],      # 2: on the line after a changed one         -
    MUTANTS_THEN[2],      # 3: on the line before a deletion           -
    MUTANTS_THEN[3],      # 4: its anchor gone                         chosen
    ("add subtracts", "    return a + b\n", "    return b - a\n"),
    #                       5: the mutant changed                      chosen
    ("add multiplies", "    return a + b\n", "    return a * b\n"),
    #                       6: new                                     chosen
]


def _changed_project(mutate, tmp_path, monkeypatch, *, then=MUTANTS_THEN,
                     now=MUTANTS_NOW, src_then=CALC_THEN, src_now=CALC_NOW,
                     below_top=False):
    """A project whose calc.py and mutants were *src_then* and *then* at HEAD
    and are *src_now* and *now* in the working tree.  *below_top*: the
    project is a directory below its repository's top, not the top."""
    if below_top:
        project = _project(tmp_path / "repo" / "proj", git=False)
        _git(project.parent, "init", "-q")
    else:
        project = _project(tmp_path / "proj")
    (project / "calc.py").write_bytes(src_then.encode())
    _commit(project, "calc.py", "tests/test_calc.py", ".gitignore")
    if then is not None:
        _tool_then(project, then)
    (project / "calc.py").write_bytes(src_now.encode())
    _target(mutate, monkeypatch, project, {
        "calc": ("calc.py", "tests/test_calc.py", now, "pytest")})
    return project


@pytest.mark.parametrize("nl", ["\n", "\r\n"])
def test_mutants_changed_since_a_revision(mutate, tmp_path, monkeypatch, capsys, nl):
    # Anchors are written with \n, whatever the file has.
    _changed_project(mutate, tmp_path, monkeypatch,
                     src_then=CALC_THEN.replace("\n", nl),
                     src_now=CALC_NOW.replace("\n", nl))
    seen = _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "--changed-since", "HEAD"])
    out = capsys.readouterr().out
    assert _tried(out) == [1, 4, 5, 6], out
    assert "  calc:1,4-6  (4 of 6)\n" in out
    assert "Suites changed" not in out
    assert len(_mutants_of(seen)) == 3          # 4's anchor is not there to run


def test_a_project_below_its_repositorys_top(mutate, tmp_path, monkeypatch, capsys):
    # git diff and git show name paths from the repository's top, ls-tree from
    # where it runs.  Taken as they came, the tool at HEAD was not found, and
    # without it calc.py read as unchanged.
    _changed_project(mutate, tmp_path, monkeypatch, below_top=True)
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "--changed-since", "HEAD"])
    assert _tried(capsys.readouterr().out) == [1, 4, 5, 6]


def test_a_diff_inter_hunk_context_setting_does_not_widen_a_change(
        mutate, tmp_path, monkeypatch, capsys):
    # diff.interHunkContext fuses hunks of git diff -U0 a few lines apart into
    # one spanning the unchanged lines between them: those of mutants 2 and 3.
    project = _changed_project(mutate, tmp_path, monkeypatch)
    _git(project, "config", "diff.interHunkContext", "3")
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "--changed-since", "HEAD"])
    assert _tried(capsys.readouterr().out) == [1, 4, 5, 6]


def test_a_deletion_inside_an_anchor_changes_it(mutate, tmp_path, monkeypatch, capsys):
    # The mutant's anchor spans two lines that a deleted line kept apart.
    mutant = ("the flags go", "FLAG_A = False\nFLAG_B = False\n", "")
    _changed_project(mutate, tmp_path, monkeypatch, then=[mutant], now=[mutant],
                     src_now=CALC_THEN.replace("# x\n", ""),
                     src_then=CALC_THEN.replace("FLAG_B", "# x\nFLAG_B"))
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "--changed-since", "HEAD"])
    assert _tried(capsys.readouterr().out) == [1]


def test_every_mutant_is_new_where_the_tool_was_not(mutate, tmp_path, monkeypatch,
                                                    capsys):
    _changed_project(mutate, tmp_path, monkeypatch, then=None, src_now=CALC_THEN)
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "--changed-since", "HEAD"])
    assert _tried(capsys.readouterr().out) == [1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize("src,tests", [("other.py", "tests/test_calc.py"),
                                       ("calc.py", "tests/test_other.py")])
def test_every_mutant_is_new_where_its_target_pointed_elsewhere(
        mutate, tmp_path, monkeypatch, capsys, src, tests):
    # Nothing else changed: test_nothing_changed_since_a_revision_is_refused.
    project = _changed_project(mutate, tmp_path, monkeypatch, now=MUTANTS_THEN,
                               src_now=CALC_THEN)
    _tool_then(project, MUTANTS_THEN, src, tests)
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "--changed-since", "HEAD"])
    assert _tried(capsys.readouterr().out) == [1, 2, 3, 4, 5]


def test_a_source_git_did_not_have_is_changed_throughout(mutate, tmp_path,
                                                         monkeypatch, capsys):
    # helper.py is in the working tree only; the target swept it then too.
    project = _changed_project(mutate, tmp_path, monkeypatch, then=None,
                               now=MUTANTS_THEN, src_now=CALC_THEN)
    _tool_then(project, MUTANTS_THEN, "helper.py")
    (project / "helper.py").write_bytes(CALC_THEN.encode())
    _target(mutate, monkeypatch, project, {
        "calc": ("helper.py", "tests/test_calc.py", MUTANTS_THEN, "pytest")})
    _recorder(mutate, monkeypatch, "helper.py")
    mutate.main(["mutate.py", "--changed-since", "HEAD"])
    assert _tried(capsys.readouterr().out) == [1, 2, 3, 4, 5]


def test_a_changed_suite_is_said_to_need_its_targets_whole(mutate, tmp_path,
                                                           monkeypatch, capsys):
    project = _changed_project(mutate, tmp_path, monkeypatch)
    with open(project / "tests" / "test_calc.py", "ab") as f:
        f.write(b"# changed\n")
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "--changed-since", "HEAD"])
    out = capsys.readouterr().out
    _, _, summary = out.partition("caught overall")
    assert "Suites changed since HEAD" in summary, out
    assert "\n  tests/test_calc.py: calc\n" in summary, out


def test_a_changed_test_helper_is_named(mutate, tmp_path, scratches, monkeypatch,
                                        capsys):
    # A helper the suites share (tests/hubkit.py) can let their mutants survive
    # as a changed suite can: a change to it alone read as nothing to sweep.
    project = _changed_project(mutate, tmp_path, monkeypatch, now=MUTANTS_THEN,
                               src_now=CALC_THEN)
    # A helper; suites of no target, pytest's and node's; not a test file.
    files = ["tests/kit.py", "tests/test_other.py", "tests/other.test.js",
             "notes.txt"]
    for rel in files:
        (project / rel).write_bytes(b"# then\n")
    _commit(project, *files)
    for rel in files:
        with open(project / rel, "ab") as f:
            f.write(b"# now\n")
    seen = _recorder(mutate, monkeypatch)
    assert mutate.main(["mutate.py", "--changed-since", "HEAD"]) == 2
    out = capsys.readouterr().out
    assert out.endswith(
        "nothing to sweep\nTest helpers changed since HEAD, which can let any "
        "mutant of a suite that uses them survive: sweep those suites' targets "
        "whole to know\n  tests/kit.py\n"), out
    assert seen == [] and _copies(scratches) == []


def test_a_target_nothing_changed_in_is_left_out(mutate, tmp_path, monkeypatch,
                                                capsys):
    project = _changed_project(mutate, tmp_path, monkeypatch)
    other = MUTANTS_THEN[1:2]           # flag A: neither it nor its line changed
    (project / "tools" / "mutate.py").write_text(
        "TARGETS = {'calc': ('calc.py', 'tests/test_calc.py', %r, 'pytest'),\n"
        "           'other': ('calc.py', 'tests/test_calc.py', %r, 'pytest')}\n"
        % (MUTANTS_THEN, other), encoding="utf-8")
    _commit(project, "tools/mutate.py")
    _target(mutate, monkeypatch, project, {
        "calc": ("calc.py", "tests/test_calc.py", MUTANTS_NOW, "pytest"),
        "other": ("calc.py", "tests/test_calc.py", other, "pytest")})
    _recorder(mutate, monkeypatch)
    assert mutate.main(["mutate.py", "--changed-since", "HEAD"]) == 1
    out = capsys.readouterr().out
    assert "other:" not in out, out
    assert _tried(out) == [1, 4, 5, 6]


def test_a_target_the_names_leave_nothing_of_is_not_named_for_its_suites(
        mutate, tmp_path, monkeypatch, capsys):
    project = _changed_project(mutate, tmp_path, monkeypatch)
    (project / "tests" / "test_other.py").write_bytes(b"# then\n")
    _commit(project, "tests/test_other.py")
    with open(project / "tests" / "test_other.py", "ab") as f:
        f.write(b"# now\n")
    _target(mutate, monkeypatch, project, {
        "calc": ("calc.py", "tests/test_calc.py", MUTANTS_NOW, "pytest"),
        "other": ("calc.py", "tests/test_other.py", MUTANTS_THEN[:1], "pytest")})
    _recorder(mutate, monkeypatch)
    mutate.main(["mutate.py", "--name", "multiplies", "--changed-since", "HEAD"])
    out = capsys.readouterr().out
    assert _tried(out) == [6], out
    assert "test_other" not in out, out


@pytest.mark.parametrize("change_suite", [False, True])
def test_nothing_changed_since_a_revision_is_refused(mutate, tmp_path, scratches,
                                                     monkeypatch, capsys,
                                                     change_suite):
    project = _changed_project(mutate, tmp_path, monkeypatch, now=MUTANTS_THEN,
                               src_now=CALC_THEN)
    if change_suite:
        with open(project / "tests" / "test_calc.py", "ab") as f:
            f.write(b"# changed\n")
    seen = _recorder(mutate, monkeypatch)
    assert mutate.main(["mutate.py", "--changed-since", "HEAD"]) == 2
    out = capsys.readouterr().out
    assert ("no mutant of any target changed since HEAD: nothing to sweep"
            in out), out
    assert ("tests/test_calc.py: calc" in out) is change_suite, out
    assert seen == [] and _copies(scratches) == []


def test_a_revision_git_does_not_know_is_refused(mutate, tmp_path, scratches,
                                                 monkeypatch, capsys):
    _changed_project(mutate, tmp_path, monkeypatch)
    seen = _recorder(mutate, monkeypatch)
    assert mutate.main(["mutate.py", "--changed-since", "no-such-rev"]) == 2
    assert "--changed-since no-such-rev: git knows no such revision" in \
        capsys.readouterr().out
    assert seen == [] and _copies(scratches) == []


@pytest.mark.parametrize("case,said", [
    ("no repository", "not a git repository"),
    ("no git", "--changed-since needs git, which did not run"),
])
def test_git_failing_otherwise_is_not_taken_for_an_unknown_revision(
        mutate, tmp_path, scratches, monkeypatch, capsys, case, said):
    # Each was said to be a revision git does not know, as was a repository
    # git refuses as of dubious ownership: what git said was lost.
    project = _project(tmp_path / "proj", git=False)
    _target(mutate, monkeypatch, project)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    if case == "no git":
        monkeypatch.setenv("PATH", "")
    seen = _recorder(mutate, monkeypatch)
    assert mutate.main(["mutate.py", "--changed-since", "HEAD"]) == 2
    out = capsys.readouterr().out
    assert said in out and "no such revision" not in out, out
    assert seen == [] and _copies(scratches) == []
