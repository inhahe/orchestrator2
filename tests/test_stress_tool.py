"""``tools/starve.py`` and ``tools/stress.py``: starving the tests of CPU on
purpose, and running them again and again so, to flush out the tests that
pass only when they are given the CPU on time.

Throwaway versions of the two found three such tests in a row, each of which
passed when run alone (resolved-issues.md, 2026-12-19).  These check the tool:
that the starvation is there while a test runs and gone after it, that a
spinning process is idle and pinned beside the tests and never outlives
them -- not even a test process killed outright -- and that the runner counts
what passed and failed under each mode, keeps the output of what failed, and
kills the whole tree of a run it timed out, never a process that merely got
a pid it recorded.  Most run real pytest processes on small test files made
for the purpose: what is checked is what pytest and Windows do with the
plugin.  ``WAIT_S`` bounds only a failure, and no test times what the
scheduler decides: run idle on a busy machine, or by the tool itself, a test
process can be kept from the CPU for longer than any margin.
"""
from __future__ import annotations

import importlib._bootstrap
import importlib.util
import json
import os
import statistics
import subprocess
import sys
import textwrap
import threading
import time
import types
from pathlib import Path

import psutil
from _pytest.pathlib import make_numbered_dir
import pytest

import file_replace
import proc_guard

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the tool is Windows only")

ROOT = Path(__file__).resolve().parent.parent
STARVE = ROOT / "tools" / "starve.py"
STRESS = ROOT / "tools" / "stress.py"
WAIT_S = 60
IDLE = getattr(psutil, "IDLE_PRIORITY_CLASS", None)


def _load(path: Path, name: str):
    """A fresh instance of a tool's module: some tests patch its globals.
    Registered as *name*, which a dataclass of the module looks itself up
    by."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _toy(tmp_path: Path, **files: str) -> Path:
    """A directory of tests of its own -- its own rootdir, so none of the
    project's conftest -- holding *files*, each name's ``__`` a dot."""
    toy = tmp_path / "toy"
    toy.mkdir()
    (toy / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    for name, text in files.items():
        (toy / name.replace("__", ".")).write_text(textwrap.dedent(text), encoding="utf-8")
    return toy


def _pytest_args(*args: str, python: str = sys.executable) -> list[str]:
    """A pytest run with the plugin loaded, as the project's root runs it."""
    return [python, "-m", "pytest", "-p", "tools.starve", "-p", "no:cacheprovider", *args]


def _pytest(*args: str, python: str = sys.executable) -> subprocess.CompletedProcess:
    return subprocess.run(_pytest_args(*args, python=python), cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=WAIT_S * 3)


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _pinned(identities) -> list[proc_guard.Descendant]:
    """*identities*, (pid, create time)s, as proc_guard pins processes."""
    return [proc_guard.Descendant(int(pid), float(created)) for pid, created in identities]


def _still_running(identities) -> list[proc_guard.Descendant]:
    return [d for d in _pinned(identities) if d.running() is not None]


def _until(condition, what: str) -> None:
    deadline = time.monotonic() + WAIT_S
    while not condition():
        assert time.monotonic() < deadline, what
        time.sleep(0.001)


def _gil_waits(n: int = 10) -> list[float]:
    """How long each of *n* 1 ms sleeps took: under a spinning thread, each
    includes the wait for the GIL again, about the switch interval."""
    waits = []
    for _ in range(n):
        began = time.perf_counter()
        time.sleep(0.001)
        waits.append(time.perf_counter() - began)
    return waits


# --- --starve-gil ---------------------------------------------------------------

def test_a_gil_starver_holds_the_gil_until_stopped_then_puts_the_interval_back():
    starve = _load(STARVE, "starve_under_test")
    found = sys.getswitchinterval()
    # Not the default: what is put back must be what was found.
    sys.setswitchinterval(0.004)
    try:
        gil = starve.GilStarver(0.05)
        gil.start()
        thread = gil.thread
        try:
            assert sys.getswitchinterval() == pytest.approx(0.05)
            assert thread.name == starve.SPINNER_THREAD and thread.is_alive()
            waits = _gil_waits()
        finally:
            gil.stop()
        # At least the interval, however the scheduler treats this process.
        assert statistics.median(waits) > 0.04, waits
        assert not thread.is_alive() and gil.thread is None
        assert sys.getswitchinterval() == pytest.approx(0.004)
        assert gil.held > 0
        gil.stop()                      # idempotent
        assert sys.getswitchinterval() == pytest.approx(0.004)
    finally:
        sys.setswitchinterval(found)


SEEN_CONFTEST = '''
    import json
    import sys
    import threading
    from pathlib import Path

    import pytest

    OUT = Path(__file__).with_name("seen.jsonl")
    # What the plugin must put back after each phase.
    sys.setswitchinterval(0.003)


    def seen(when):
        spinning = any(t.name == "starve-gil-spinner" and t.is_alive()
                       for t in threading.enumerate())
        with OUT.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"when": when, "interval": sys.getswitchinterval(),
                                "spinning": spinning}) + chr(10))


    @pytest.fixture
    def record():
        seen("setup")
        yield seen
        seen("teardown")


    def pytest_collection_finish(session):
        seen("before")


    def pytest_runtest_logreport(report):
        seen("report")


    def pytest_sessionfinish(session):
        seen("after")
'''

SEEN_TESTS = '''
    def test_passes(record):
        record("call")


    def test_fails(record):
        record("call")
        assert False, "on purpose"
'''


@pytest.mark.parametrize("asked, starved", [
    (None, {"call"}),
    ("setup,call,teardown", {"setup", "call", "teardown"}),
    ("setup, teardown", {"setup", "teardown"}),
])
def test_each_phase_asked_is_starved_and_nothing_else(tmp_path, asked, starved):
    """The call alone unless asked; before the first test, after the last
    -- a failing one -- and while pytest makes each phase's report, the
    spinning thread is gone and the interval is as the tests found it."""
    toy = _toy(tmp_path, conftest__py=SEEN_CONFTEST, test_seen__py=SEEN_TESTS)
    got = _pytest("--starve-gil", "--starve-interval", "0.05",
                  *(["--starve-phases", asked] if asked else []), str(toy))
    assert got.returncode == 1, got.stdout + got.stderr     # test_fails, alone
    assert "1 failed, 1 passed" in got.stdout, got.stdout
    seen = _lines(toy / "seen.jsonl")
    whens = [s["when"] for s in seen]
    assert whens == (["before"]
                     + ["setup", "report", "call", "report", "teardown", "report"] * 2
                     + ["after"]), whens
    for s in seen:
        is_starved = s["when"] in starved
        assert s["spinning"] is is_starved, s
        assert s["interval"] == pytest.approx(0.05 if is_starved else 0.003), s


def test_gil_and_core_starvation_together_are_refused(tmp_path):
    """Pinned to one CPU, the spinning thread cannot take the GIL from a
    test's thread in a quick call, so the two together starve less than
    the GIL alone (starve.py's doc): asked for both, the plugin says so
    rather than run a starvation weaker than it looks.  No spinner starts."""
    toy = _toy(tmp_path, test_seen__py="def test_passes():\n    pass\n")
    report = tmp_path / "report.jsonl"
    got = _pytest("--starve-gil", "--starve-cores", "1", "--starve-report", str(report),
                  str(toy))
    assert got.returncode == 4, got.stdout + got.stderr     # a usage error
    assert "starve less together" in got.stderr, got.stderr
    assert not any("spinners" in r for r in (_lines(report) if report.exists() else []))


@pytest.mark.parametrize("args, said", [
    (["--starve-gil", "--starve-phases", "call,collect"], "--starve-phases: some of"),
    # Without --starve-gil they would starve nothing, and its passes look
    # like starved ones.
    (["--starve-phases", "setup,call"], "mean nothing without --starve-gil"),
    (["--starve-interval", "0.01"], "mean nothing without --starve-gil"),
])
def test_gil_options_that_cannot_work_are_refused(tmp_path, args, said):
    toy = _toy(tmp_path, test_seen__py="def test_passes():\n    pass\n")
    got = _pytest(*args, str(toy))
    assert got.returncode == 4, got.stdout + got.stderr     # a usage error
    assert said in got.stderr, got.stderr


def _chain(*filenames: str):
    """A thread's frames as ``_machinery`` reads them, innermost first, each
    naming its code's file."""
    frame = None
    for name in reversed(filenames):
        frame = types.SimpleNamespace(f_code=types.SimpleNamespace(co_filename=name),
                                      f_back=frame)
    return frame


def _own_code() -> None:
    """Code of this file's: a test's."""


# The files real code is in, as its frames name them.
OWN = _own_code.__code__.co_filename
PYTESTS = make_numbered_dir.__code__.co_filename
STDLIB = threading.Event.wait.__code__.co_filename
FROZEN = os.makedirs.__code__.co_filename                   # <frozen os>
IMPORT = importlib._bootstrap._find_and_load.__code__.co_filename


@pytest.mark.parametrize("frames, machinery", [
    ((PYTESTS, OWN), True),
    ((STDLIB, STDLIB, PYTESTS, OWN), True),
    ((FROZEN, PYTESTS, OWN), True),
    ((STDLIB, OWN, PYTESTS), False),
    ((STDLIB, STDLIB), False),
    ((OWN, IMPORT, OWN), True),
], ids=["pytest's own loop", "pytest's code in the standard library's",
        "pytest's code in a frozen module's", "the test's code in the standard library's",
        "the standard library's alone", "an import"])
def test_imports_and_pytests_own_code_are_told_from_a_tests(frames, machinery):
    """Whose code a thread runs is the innermost of its frames not the
    standard library's: pytest's ``mktemp`` waits in ``Path.mkdir``, a
    test's thread in ``Event.wait``.  A thread of the standard library's
    alone -- a server a test started -- is a test's."""
    starve = _load(STARVE, "starve_under_test")
    assert starve._machinery(_chain(*frames)) is machinery


def _in_threading_wait(frame) -> bool:
    """Whether the thread whose innermost frame is *frame* is in a wait of
    ``threading``'s -- the GIL starver's thread pausing."""
    while frame is not None:
        if frame.f_code.co_filename == STDLIB and frame.f_code.co_name == "wait":
            return True
        frame = frame.f_back
    return False


def test_a_gil_starver_pauses_while_another_thread_runs_pytests_code_and_then_only():
    """Seen in the spinning thread's own frames: it spins while the test's
    code alone runs, pauses once another thread is in pytest's code -- here
    in ``Event.wait`` beneath it -- and spins again once that thread has
    left.  (What a blocking call made each way cost measured the scheduler
    as much as the pause.)"""
    starve = _load(STARVE, "starve_under_test")
    ns: dict = {}
    exec(compile("def park(gate):\n    gate.wait()\n",
                 os.path.join(os.path.dirname(PYTESTS), "park.py"), "exec"), ns)
    gate = threading.Event()
    gil = starve.GilStarver(0.01)
    gil.start()
    try:
        spinner = gil.thread

        def paused() -> bool:
            return _in_threading_wait(sys._current_frames().get(spinner.ident))

        for _ in range(20):
            assert not paused(), "paused with no thread in pytest's code"
            time.sleep(0.001)
        helper = threading.Thread(target=ns["park"], args=(gate,), daemon=True)
        helper.start()
        _until(paused, "never paused for pytest's code")
        gate.set()
        helper.join(WAIT_S)
        _until(lambda: not paused(), "never spun again")
    finally:
        gate.set()
        gil.stop()


def test_without_its_options_the_plugin_starves_nothing(tmp_path):
    toy = _toy(tmp_path, conftest__py=SEEN_CONFTEST, test_seen__py=SEEN_TESTS)
    got = _pytest(str(toy))
    assert "starve: off" in got.stdout, got.stdout
    for s in _lines(toy / "seen.jsonl"):
        assert not s["spinning"] and s["interval"] == pytest.approx(0.003), s


# --- --starve-cores -------------------------------------------------------------

CORES_CONFTEST = '''
    import json
    from pathlib import Path

    import psutil
    import pytest

    OUT = Path(__file__).with_name("seen.json")
    _me = psutil.Process()
    # Before the plugin's pytest_configure: what it must put back.
    FOUND = {"cpus": _me.cpu_affinity(), "nice": _me.nice()}


    def first_line(config):
        with open(config.getoption("starve_report"), encoding="utf-8") as f:
            return json.loads(f.readline())


    def record(**what):
        seen = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
        seen.update(what)
        OUT.write_text(json.dumps(seen), encoding="utf-8")


    @pytest.hookimpl(trylast=True)
    def pytest_unconfigure(config):
        # After the plugin's own: the spinners must be gone by now, not only
        # once this process has exited.
        alive = []
        for pid, created in first_line(config)["spinners"]:
            try:
                if psutil.Process(pid).create_time() == created:
                    alive.append(pid)
            except psutil.Error:
                pass
        record(found=FOUND, after={"cpus": _me.cpu_affinity(), "nice": _me.nice()},
               alive_after=alive)
'''

CORES_TESTS = '''
    import os
    import sys

    import psutil

    from conftest import first_line, record

    _me = psutil.Process()
    # As the test modules are imported, in collection: unstarved.
    COLLECTED = {"cpus": _me.cpu_affinity(), "nice": _me.nice()}


    def test_starved(request):
        starve = sys.modules["tools.starve"]
        cores = request.config.stash[starve.CORES_KEY]
        line = first_line(request.config)
        spinners = []
        for (pid, created), s in zip(line["spinners"], cores.spinners):
            ps = psutil.Process(pid)
            spinners.append({"pid": pid, "same": s.pid == pid and ps.create_time() == created,
                             "nice": ps.nice(), "cpus": ps.cpu_affinity(),
                             "parent": ps.ppid(), "children": [c.pid for c in ps.children()],
                             "job": s.job.pids() if s.job else None})
        record(pid=os.getpid(), cpu=line["cpu"], spinners=spinners, identities=line["spinners"],
               collected=COLLECTED, during={"cpus": _me.cpu_affinity(), "nice": _me.nice()})
'''


def _venv_python(tmp_path: Path) -> str:
    """A venv's ``python.exe``, which is only a launcher: it runs the real
    interpreter as its child.  Its own packages are this interpreter's."""
    if sys.prefix != sys.base_prefix:
        return sys.executable               # this one is a venv's already
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", "--system-site-packages",
                    str(venv)], check=True, capture_output=True, timeout=WAIT_S)
    return str(venv / "Scripts" / "python.exe")


@pytest.mark.parametrize("venv", [False, True], ids=["python", "venv"])
def test_core_starvation_pins_idle_spinners_beside_the_tests_and_ends_them(tmp_path, venv):
    """From the first test to the session's end; collection is no test's.
    Run from a venv too, each spinner the test process starts is the
    process that spins -- what the report names, the job holds and the CPU
    time is counted of -- with no launcher between, nor a console of its own
    (a ``conhost.exe`` child)."""
    toy = _toy(tmp_path, conftest__py=CORES_CONFTEST, test_cores__py=CORES_TESTS)
    report = tmp_path / "report.jsonl"
    python = _venv_python(tmp_path) if venv else sys.executable
    try:
        got = _pytest("--starve-cores", "2", "--starve-report", str(report), str(toy),
                      python=python)
        seen = json.loads((toy / "seen.json").read_text(encoding="utf-8"))
    finally:
        spinners = next((r["spinners"] for r in _lines(report) if "spinners" in r), []) \
            if report.exists() else []
        proc_guard.reap_descendants(_pinned(spinners))
    assert got.returncode == 0, got.stdout + got.stderr
    cpu = seen["cpu"]
    assert cpu == seen["found"]["cpus"][-1], seen          # the last it may use
    assert seen["collected"] == seen["found"], seen
    assert seen["during"] == {"cpus": [cpu], "nice": IDLE}, seen
    assert len(seen["spinners"]) == 2, seen
    for s in seen["spinners"]:
        assert s["same"], s
        assert (s["nice"], s["cpus"], s["parent"], s["children"]) == \
            (IDLE, [cpu], seen["pid"], []), s
        assert s["job"] == [s["pid"]], s                    # a kill-on-close job of its own
    assert seen["alive_after"] == [], seen
    assert seen["after"] == seen["found"], seen
    assert [list(i) for i in spinners] == seen["identities"]
    assert not _still_running(spinners)
    assert f"idle spinners on CPU {cpu}" in got.stdout, got.stdout
    assert "2 in kill-on-close jobs" in got.stdout, got.stdout


def test_a_cpu_the_tests_may_not_use_is_refused(tmp_path):
    """Before any test, as an option it cannot use; no spinner starts."""
    toy = _toy(tmp_path, test_seen__py="def test_passes():\n    pass\n")
    report = tmp_path / "report.jsonl"
    got = _pytest("--starve-cores", "1", "--starve-cpu", "4095", "--starve-report",
                  str(report), str(toy))
    assert got.returncode == 4, got.stdout + got.stderr     # a usage error
    assert "--starve-cpu: CPU 4095 is not one" in got.stderr, got.stderr
    assert not any("spinners" in r for r in (_lines(report) if report.exists() else []))


def test_the_spinners_die_with_a_test_process_killed_outright(tmp_path):
    """Killed with no chance to clean up -- as a timed-out run is, or one
    TaskStop ends -- the test process takes its spinners with it."""
    toy = _toy(tmp_path, test_wait__py='''
        import time
        from pathlib import Path


        def test_waits():
            Path(__file__).with_name("ready").write_text("ready", encoding="utf-8")
            time.sleep(600)
    ''')
    report = tmp_path / "report.jsonl"
    proc = subprocess.Popen(_pytest_args("--starve-cores", "2", "--starve-report", str(report),
                                         str(toy)),
                            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    spinners = []
    try:
        deadline = time.monotonic() + WAIT_S
        while not (toy / "ready").exists():
            assert proc.poll() is None, f"pytest exited {proc.returncode} before its test"
            assert time.monotonic() < deadline, "the test never started"
            time.sleep(0.05)
        spinners = _lines(report)[0]["spinners"]
        assert len(spinners) == 2 and len(_still_running(spinners)) == 2
        proc.kill()
        proc.wait(WAIT_S)
        _until(lambda: not _still_running(spinners),
               f"spinners outlived their test process: {spinners}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(WAIT_S)
        proc_guard.reap_descendants(_pinned(spinners))


def test_a_spinner_ends_of_itself_once_its_stdin_closes():
    """Its own tie to the test process, should Windows refuse it a job."""
    starve = _load(STARVE, "starve_under_test")
    cpu = psutil.Process().cpu_affinity()[-1]
    spinner = starve.spawn_spinner(cpu)
    try:
        ps = psutil.Process(spinner.pid)
        assert (ps.nice(), ps.cpu_affinity()) == (IDLE, [cpu])
        assert spinner.popen.poll() is None
        spinner.popen.stdin.close()
        assert spinner.popen.wait(WAIT_S) == 0      # its own exit: a kill's status is 1
    finally:
        spinner.end()


def test_a_spinner_that_will_not_end_leaves_the_rest_ended_and_the_process_put_back(
        monkeypatch):
    """The core starver's stop ends each spinner and puts this process's
    affinity and priority back whatever fails on the way, then says what
    did; called again, as pytest_unconfigure does after
    pytest_sessionfinish, it counts nothing twice."""
    starve = _load(STARVE, "starve_under_test")
    me = psutil.Process()
    found = (me.cpu_affinity(), me.nice())
    cores = starve.CoreStarver(2)
    cores.start()
    first, stuck = cores.spinners
    try:
        def will_not_end():
            raise subprocess.TimeoutExpired("a spinner", 10)

        # The last started is ended first.
        monkeypatch.setattr(stuck, "end", will_not_end)
        with pytest.raises(subprocess.TimeoutExpired):
            cores.stop()
        assert first.popen.poll() is not None, "a spinner after the stuck one was left running"
        assert (me.cpu_affinity(), me.nice()) == found
        counted = cores.spinner_cpu
        cores.stop()
        assert cores.spinner_cpu == counted
    finally:
        monkeypatch.undo()
        for s in (first, stuck):
            s.end()
        me.cpu_affinity(found[0])
        me.nice(found[1])


# --- --starve-report ------------------------------------------------------------

def test_the_report_says_each_tests_outcome_and_its_whole_duration(tmp_path):
    """A failure in setup or teardown is an error, a failed call followed
    by a failed teardown stays failed, a skip and an expected failure are
    skips, a file that does not import is a collection error; a test's
    duration is its phases' summed."""
    toy = _toy(tmp_path, test_outcomes__py='''
        import time

        import pytest


        @pytest.fixture
        def slow_phases():
            time.sleep(0.1)
            yield
            time.sleep(0.1)


        @pytest.fixture
        def broken_setup():
            raise RuntimeError("setup fails on purpose")


        @pytest.fixture
        def broken_teardown():
            yield
            raise RuntimeError("teardown fails on purpose")


        def test_passes(slow_phases):
            time.sleep(0.1)


        def test_fails():
            assert False


        def test_setup_error(broken_setup):
            pass


        def test_teardown_error(broken_teardown):
            pass


        def test_fails_then_teardown_error(broken_teardown):
            assert False


        def test_skipped():
            pytest.skip("on purpose")


        @pytest.mark.xfail
        def test_expected_failure():
            assert False
    ''', test_broken__py="import no_such_module_anywhere\n")
    report = tmp_path / "report.jsonl"
    _pytest("--starve-report", str(report), "--continue-on-collection-errors", str(toy))
    got = {r["test"]: r for r in _lines(report)}
    assert {t: r["outcome"] for t, r in got.items()} == {
        "test_broken.py": "error",
        "test_outcomes.py::test_passes": "passed",
        "test_outcomes.py::test_fails": "failed",
        "test_outcomes.py::test_setup_error": "error",
        "test_outcomes.py::test_teardown_error": "error",
        "test_outcomes.py::test_fails_then_teardown_error": "failed",
        "test_outcomes.py::test_skipped": "skipped",
        "test_outcomes.py::test_expected_failure": "skipped",
    }, got
    assert got["test_broken.py"]["phase"] == "collect"
    assert got["test_outcomes.py::test_passes"]["duration"] >= 0.3, got


# --- tools/stress.py ------------------------------------------------------------

def _runner_output(capsys) -> list[str]:
    return capsys.readouterr().out.splitlines()


def test_the_runner_counts_each_tests_passes_and_failures_per_mode(tmp_path, capsys):
    """Two runs each of none and gil, taking turns; the test fails in its
    second run, gil's first.  What failed is counted against its mode and
    test, and its output alone is kept."""
    toy = _toy(tmp_path, test_toy__py='''
        import sys
        from pathlib import Path

        import pytest

        RUNS = Path(__file__).with_name("runs.txt")


        @pytest.fixture
        def setup_interval():
            return sys.getswitchinterval()


        def test_flaky(setup_interval):
            with RUNS.open("a", encoding="utf-8") as f:
                print(setup_interval, sys.getswitchinterval(), file=f)
            n = len(RUNS.read_text(encoding="utf-8").splitlines())
            assert n != 2, f"run {n} fails on purpose"


        def test_steady():
            pass
    ''')
    stress = _load(STRESS, "stress_under_test")
    out = tmp_path / "out"
    rc = stress.main(["--runs", "2", "--mode", "none,gil", "--interval", "0.05",
                      "--phases", "setup,call", "--out", str(out), str(toy / "test_toy.py")])
    lines = _runner_output(capsys)
    assert rc == 1, lines
    assert lines[-1].startswith("stress: FAILED -- 1 of 4 runs failed (none 0 of 2, gil 1 of 2)"), lines
    # (setup's, call's) in each run: the modes take turns, gil's with its phases.
    intervals = [float(x) for x in (toy / "runs.txt").read_text(encoding="utf-8").split()]
    assert intervals == pytest.approx([0.005, 0.005, 0.05, 0.05] * 2), intervals
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert {m: (s["runs"], s["failed"]) for m, s in summary["modes"].items()} == \
        {"none": (2, 0), "gil": (2, 1)}
    counts = {t: {m: (s["ran"], s["passed"], s["failed"]) for m, s in per.items()}
              for t, per in summary["tests"].items()}
    assert counts == {"test_toy.py::test_flaky": {"none": (2, 2, 0), "gil": (2, 1, 1)},
                      "test_toy.py::test_steady": {"none": (2, 2, 0), "gil": (2, 2, 0)}}
    assert [r["run"] for r in summary["failed_runs"]] == ["gil-1"]
    assert sorted(p.name for p in out.iterdir()) == \
        ["gil-1.log", "gil-1.lowprio.log", "gil-1.report.jsonl", "summary.json"]
    assert "run 2 fails on purpose" in (out / "gil-1.log").read_text(encoding="utf-8",
                                                                     errors="replace")


def _suspend_counts(pid: int) -> list[int]:
    """How many times each thread of process *pid* is suspended now.  (Not
    psutil's status, which says "running" of a thread created suspended
    that the scheduler has yet to give the CPU to take its suspension.)"""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenThread.restype = wintypes.HANDLE
    k32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    for name in ("SuspendThread", "ResumeThread"):
        getattr(k32, name).restype = wintypes.DWORD
        getattr(k32, name).argtypes = [wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    counts = []
    for thread in psutil.Process(pid).threads():
        handle = k32.OpenThread(0x0002, False, thread.id)     # THREAD_SUSPEND_RESUME
        assert handle, ctypes.get_last_error()
        try:
            counts.append(k32.SuspendThread(handle))           # the count before
            k32.ResumeThread(handle)
        finally:
            k32.CloseHandle(handle)
    return counts


def test_a_run_is_in_its_job_before_it_runs_a_thing(tmp_path, capsys, monkeypatch):
    """Started suspended, and let run once it is in its job: what it started
    before would be outside it, and run on past a runner killed outright."""
    toy = _toy(tmp_path, test_seen__py="def test_passes():\n    pass\n")
    stress = _load(STRESS, "stress_under_test")
    adopt, seen = proc_guard.SessionJob.adopt, []

    def adopting(cls, pid):
        seen.append(_suspend_counts(pid))
        return adopt(pid)

    monkeypatch.setattr(proc_guard.SessionJob, "adopt", classmethod(adopting))
    rc = stress.main(["--runs", "1", "--mode", "none", "--out", str(tmp_path / "out"),
                      str(toy / "test_seen.py")])
    assert rc == 0, _runner_output(capsys)
    assert seen == [[1]], seen


#: A test that says who it is -- in ``me.txt``, whole or not at all: a
#: runner stand-in watches for it -- and then hangs.
HANG_TEST = '''
    import os
    import time
    from pathlib import Path

    import psutil


    def test_hangs():
        me = psutil.Process()
        said = Path(__file__).with_name("me.tmp")
        said.write_text(f"{me.pid} {me.create_time()!r}", encoding="utf-8")
        os.replace(said, said.with_name("me.txt"))
        time.sleep(600)
'''


def _strike_once_under_way(stress, monkeypatch, me: Path, strike, kill_wait_too=False):
    """Make the runner's wait for its run -- the one given ``--timeout
    1234`` -- raise what *strike* makes of the run's Popen once the run's
    test has written *me*; with *kill_wait_too*, the wait after the kill
    then raises TimeoutExpired too, as for a process that will not die."""

    class Popen(subprocess.Popen):
        def wait(self, timeout=None):
            if timeout == 1234:             # the run's own wait, not the kill's
                deadline = time.monotonic() + WAIT_S
                while not me.exists() and self.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                raise strike(self)
            if kill_wait_too:
                raise subprocess.TimeoutExpired(self.args, timeout)
            return super().wait(timeout)

    monkeypatch.setattr(stress, "subprocess", types.SimpleNamespace(
        Popen=Popen, DEVNULL=subprocess.DEVNULL, STDOUT=subprocess.STDOUT,
        TimeoutExpired=subprocess.TimeoutExpired))


def _who(me: Path) -> list[tuple[int, float]]:
    if not me.exists():
        return []
    pid, created = me.read_text(encoding="utf-8").split()
    return [(int(pid), float(created))]


@pytest.mark.parametrize("job", [True, False], ids=["its job", "no job"])
def test_a_run_past_its_timeout_is_killed_whole_and_failed(tmp_path, capsys, monkeypatch, job):
    """The timeout strikes once the run's test is under way: the run's whole
    tree goes -- pytest under lowprio.py, and its spinner -- and the run
    fails.  By the run's job; and should Windows refuse it one, by its tree
    as it is then."""
    if not job:
        monkeypatch.setattr(proc_guard.SessionJob, "adopt", classmethod(lambda cls, pid: None))
    toy = _toy(tmp_path, test_hang__py=HANG_TEST)
    me = toy / "me.txt"
    stress = _load(STRESS, "stress_under_test")
    _strike_once_under_way(stress, monkeypatch, me,
                           lambda p: subprocess.TimeoutExpired(p.args, 1234))
    out = tmp_path / "out"
    try:
        rc = stress.main(["--runs", "1", "--mode", "cores", "--spinners", "1",
                          "--timeout", "1234", "--out", str(out), str(toy / "test_hang.py")])
        lines = _runner_output(capsys)
        spinners = _lines(out / "cores-1.report.jsonl")[0]["spinners"]
        assert rc == 1, lines
        assert lines[-1].startswith("stress: FAILED -- 1 of 1 runs failed (cores 1 of 1)"), lines
        assert _who(me) and not _still_running(_who(me)), "the timed-out pytest still runs"
        assert len(spinners) == 1 and not _still_running(spinners)
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        assert summary["failed_runs"][0]["why"] == "timed out", summary
    finally:
        proc_guard.reap_descendants(_pinned(_who(me)))


def test_a_run_cut_short_is_killed_whole_and_its_output_kept(tmp_path, capsys, monkeypatch):
    """Ctrl+C in a run: the run's whole tree goes, it is not counted, and
    its output is kept -- with nothing failed, and no --out -- for the hang
    that may have been why; the verdict says where."""
    toy = _toy(tmp_path, test_hang__py=HANG_TEST)
    me = toy / "me.txt"
    stress = _load(STRESS, "stress_under_test")
    _strike_once_under_way(stress, monkeypatch, me, lambda p: KeyboardInterrupt())
    monkeypatch.setattr(stress.tempfile, "tempdir", str(tmp_path))
    try:
        rc = stress.main(["--runs", "2", "--mode", "none", "--timeout", "1234",
                          str(toy / "test_hang.py")])
        lines = _runner_output(capsys)
        assert rc == 1, lines
        assert "none-1, the run under way, is not counted" in "\n".join(lines), lines
        assert lines[-1].startswith(
            "stress: INTERRUPTED -- 0 of 0 runs passed (interrupted after 0 of 2) (none 0 of 0); "
            "the output is in "), lines
        out = Path(lines[-1].rsplit(" is in ", 1)[1])
        assert out.parent == tmp_path, out
        # (Not lowprio.py's log, which it writes as it exits: it was killed.)
        assert {"none-1.log", "none-1.report.jsonl", "summary.json"} <= \
            {p.name for p in out.iterdir()}, list(out.iterdir())
        assert _who(me) and not _still_running(_who(me)), "the run's pytest still runs"
    finally:
        proc_guard.reap_descendants(_pinned(_who(me)))


def test_an_error_in_the_runner_still_ends_with_the_verdict(tmp_path, capsys, monkeypatch):
    """Here a run whose process will not die after its kill: the runner says
    so, with the summary of what it finished and its verdict last."""
    toy = _toy(tmp_path, test_hang__py=HANG_TEST)
    me = toy / "me.txt"
    stress = _load(STRESS, "stress_under_test")
    _strike_once_under_way(stress, monkeypatch, me,
                           lambda p: subprocess.TimeoutExpired(p.args, 1234), kill_wait_too=True)
    out = tmp_path / "out"
    try:
        rc = stress.main(["--runs", "1", "--mode", "none", "--timeout", "1234",
                          "--out", str(out), str(toy / "test_hang.py")])
        got = capsys.readouterr()
        lines = got.out.splitlines()
        assert rc == 1, lines
        assert "TimeoutExpired" in got.err, got.err
        assert lines[-1].startswith("stress: STOPPED -- 0 of 0 runs passed (stopped by the error "
                                    "above after 0 of 1)"), lines
        assert json.loads((out / "summary.json").read_text(encoding="utf-8"))["modes"]
    finally:
        proc_guard.reap_descendants(_pinned(_who(me)))


def test_a_spinner_that_outlives_its_run_is_killed_and_fails_the_run(tmp_path, capsys,
                                                                     monkeypatch):
    """The plugin and Windows see to it that none does; should one all the
    same -- here a process the test names in the report as a spinner -- the
    runner kills it and says so.  Any other process the run left running
    ends with the run too.  The test is named from the caller's own
    directory, as a person would name it."""
    toy = _toy(tmp_path, test_leak__py='''
        import json
        import subprocess
        import sys
        from pathlib import Path

        import psutil


        def test_leaves_processes_behind(request):
            left = []
            for _ in range(2):
                p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"],
                                     creationflags=subprocess.DETACHED_PROCESS)
                left.append([p.pid, psutil.Process(p.pid).create_time()])
            line = json.dumps({"spinners": left[:1], "cpu": 0})
            with open(request.config.getoption("starve_report"), "a", encoding="utf-8") as f:
                f.write(line + chr(10))
            Path(__file__).with_name("left.json").write_text(json.dumps(left), encoding="utf-8")
    ''')
    stress = _load(STRESS, "stress_under_test")
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "out"
    left_file = toy / "left.json"
    try:
        rc = stress.main(["--runs", "1", "--mode", "none", "--out", str(out),
                          "toy/test_leak.py"])
        lines = _runner_output(capsys)
        left = json.loads(left_file.read_text(encoding="utf-8"))
        assert rc == 1, lines
        assert lines[-1].startswith("stress: FAILED -- 1 of 1 runs failed (none 1 of 1)"), lines
        assert not _still_running(left[:1]), "the spinner left behind still runs"
        assert not _still_running(left[1:]), "the other process left behind still runs"
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        assert summary["failed_runs"][0]["left"] == 1, summary
        assert summary["failed_runs"][0]["why"] == "1 spinners outlived it", summary
    finally:
        if left_file.exists():
            proc_guard.reap_descendants(_pinned(json.loads(left_file.read_text(encoding="utf-8"))))


def test_a_runner_killed_outright_takes_its_run_along_and_leaves_its_summary(tmp_path):
    """As a background job's time limit kills it: no ``finally``, no
    summary at the end -- but the one written after the first run; and the
    run under way, pytest and lowprio.py, ends with it at once, rather than
    running on unseen to its end."""
    toy = _toy(tmp_path, test_kill__py='''
        import os
        import time
        from pathlib import Path

        import psutil

        RUNS = Path(__file__).with_name("runs.txt")


        def test_kills_its_runner_the_second_time():
            with RUNS.open("a", encoding="utf-8") as f:
                f.write("x")
            if len(RUNS.read_text(encoding="utf-8")) == 2:
                lowprio = psutil.Process(os.getppid())
                runner = lowprio.parent()
                assert "stress.py" in " ".join(runner.cmdline()), runner.cmdline()
                me = psutil.Process()
                Path(__file__).with_name("left.txt").write_text(
                    f"{me.pid} {me.create_time()!r} {lowprio.pid} {lowprio.create_time()!r}",
                    encoding="utf-8")
                runner.kill()
                time.sleep(600)
    ''')
    out = tmp_path / "out"
    left = toy / "left.txt"
    orphans = []
    try:
        got = subprocess.run([sys.executable, str(STRESS), "--runs", "3", "--mode", "none",
                              "--out", str(out), str(toy / "test_kill.py")],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=WAIT_S * 3)
        assert got.returncode != 0 and "stress:" not in got.stdout.splitlines()[-1], got.stdout
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        none = summary["modes"]["none"]
        assert (none["runs"], none["failed"]) == (1, 0), summary
        a, b, c, d = left.read_text(encoding="utf-8").split()
        orphans = [(a, b), (c, d)]
        _until(lambda: not _still_running(orphans), "the killed runner's run runs on")
    finally:
        proc_guard.reap_descendants(_pinned(orphans))


def test_a_run_whose_pytest_exits_0_with_a_test_failed_still_failed(tmp_path, capsys):
    """A conftest may set the exit status itself; a failed test the report
    names fails its run all the same."""
    toy = _toy(tmp_path, conftest__py='''
        def pytest_sessionfinish(session):
            session.exitstatus = 0
    ''', test_fails__py='''
        def test_fails():
            assert False
    ''')
    stress = _load(STRESS, "stress_under_test")
    out = tmp_path / "out"
    rc = stress.main(["--runs", "1", "--mode", "none", "--out", str(out),
                      str(toy / "test_fails.py")])
    lines = _runner_output(capsys)
    assert rc == 1, lines
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["failed_runs"][0]["rc"] == 0, summary
    assert summary["failed_runs"][0]["failed"] == ["test_fails.py::test_fails"], summary


@pytest.mark.parametrize("args, said", [
    (["test_nothing.py"], "no such test file or directory"),
    # Else no run at all, and the verdict "ok".
    (["--mode", "", "."], "--mode names no mode"),
    (["--mode", ",", "."], "--mode names no mode"),
    (["--timeout", "0", "."], "--timeout must be above 0"),
])
def test_arguments_it_cannot_use_are_refused_before_any_run(tmp_path, capsys, monkeypatch,
                                                            args, said):
    stress = _load(STRESS, "stress_under_test")
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "out"
    assert stress.main(["--out", str(out), *args]) == 2
    assert said in capsys.readouterr().err
    assert not out.exists()


def test_a_run_pytest_refuses_ends_the_runner_as_arguments_it_cannot_use(tmp_path, capsys):
    """An option pytest or starve.py does not take fails every run alike:
    the first one's refusal is the answer, not "3 of 3 runs failed"."""
    toy = _toy(tmp_path, test_seen__py="def test_passes():\n    pass\n")
    stress = _load(STRESS, "stress_under_test")
    out = tmp_path / "out"
    rc = stress.main(["--runs", "3", "--mode", "gil", "--interval", "0", "--out", str(out),
                      str(toy / "test_seen.py")])
    got = capsys.readouterr()
    assert rc == 2, got
    assert "--starve-interval must be above 0" in got.err, got.err
    assert "pytest refused the arguments" in got.err, got.err
    assert {p.name.split(".")[0] for p in out.iterdir()} == {"gil-1"}


def test_the_summary_is_replaced_whole_never_written_in_place(tmp_path):
    """A runner killed as it writes ``summary.json`` -- a background job's
    time limit -- must leave the last one whole: the new one is written
    beside it and renamed over it, and a reader of the old one reads on in
    it, whole, whatever happens meanwhile."""
    stress = _load(STRESS, "stress_under_test")
    stress._write_summary(tmp_path, {"runs": 1})
    with file_replace.open_shared(tmp_path / "summary.json", "rb") as old:
        stress._write_summary(tmp_path, {"runs": 2})
        assert json.loads(old.read()) == {"runs": 1}
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8")) == {"runs": 2}
    assert [p.name for p in tmp_path.iterdir()] == ["summary.json"]


def test_a_spinner_left_running_is_killed_but_never_a_process_that_got_its_pid():
    starve = _load(STARVE, "starve_under_test")
    stress = _load(STRESS, "stress_under_test")
    spinner = starve.spawn_spinner(psutil.Process().cpu_affinity()[-1])
    try:
        pid, created = spinner.pid, psutil.Process(spinner.pid).create_time()
        # Another process's creation time on this pid: not the spinner's.
        assert stress.end_spinners([(pid, created - 1.0)], grace=0.1) == 0
        assert spinner.popen.poll() is None
        assert stress.end_spinners([(pid, created)], grace=0.1) == 1
        assert spinner.popen.wait(WAIT_S) is not None
    finally:
        spinner.end()
