"""``tools/starve.py`` and ``tools/stress.py``: starving the tests of CPU on
purpose, and running them again and again so, to flush out the tests that
pass only when they are given the CPU on time.

Throwaway versions of the two found three such tests in a row, each of which
passed when run alone (known-issues.md, 2026-12-19).  These check the tool:
that the starvation is there while a test runs and gone after it, that a
spinning process is idle and pinned beside the tests and never outlives
them -- not even a test process killed outright -- and that the runner counts
what passed and failed under each mode, keeps the output of what failed, and
kills the whole tree of a run it timed out, never a process that merely got
a pid it recorded.  Most run real pytest processes on small test files made
for the purpose: what is checked is what pytest and Windows do with the
plugin.  ``WAIT_S`` bounds only a failure.
"""
from __future__ import annotations

import importlib.util
import json
import os
import statistics
import subprocess
import sys
import textwrap
import time
import types
from pathlib import Path

import psutil
import pytest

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


def _pytest_args(*args: str) -> list[str]:
    """A pytest run with the plugin loaded, as the project's root runs it."""
    return [sys.executable, "-m", "pytest", "-p", "tools.starve", "-p", "no:cacheprovider",
            *args]


def _pytest(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(_pytest_args(*args), cwd=str(ROOT), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=WAIT_S * 3)


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _running(pid: int, created: float) -> psutil.Process | None:
    """The process with *pid* and creation time *created*, if it runs."""
    try:
        p = psutil.Process(pid)
        return p if abs(p.create_time() - created) < 0.001 else None
    except psutil.Error:
        return None


def _kill_survivors(identities) -> None:
    """Kill what a failed test left running of the processes it started."""
    for pid, created in identities:
        p = _running(pid, created)
        if p is not None:
            p.kill()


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
    ("setup,teardown", {"setup", "teardown"}),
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


def test_a_phase_that_is_none_is_refused(tmp_path):
    toy = _toy(tmp_path, test_seen__py="def test_passes():\n    pass\n")
    got = _pytest("--starve-gil", "--starve-phases", "call,collect", str(toy))
    assert got.returncode == 4, got.stdout + got.stderr     # a usage error
    assert "--starve-phases" in got.stderr, got.stderr


def test_a_gil_starver_pauses_while_another_thread_imports(tmp_path, monkeypatch):
    """An import's blocking calls wait for no GIL; the same calls outside
    it, before, wait about the interval each.  (After an import the thread
    spins again within a tick of the Windows timer, which its wait for the
    import to end lasts at least.)"""
    starve = _load(STARVE, "starve_under_test")
    name = f"starve_slow_to_import_{tmp_path.name}"
    (tmp_path / f"{name}.py").write_text(
        "import time\nfor _ in range(10):\n    time.sleep(0.001)\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    gil = starve.GilStarver(0.1)
    gil.start()
    try:
        waits = _gil_waits()
        began = time.perf_counter()
        importlib.import_module(name)
        imported = time.perf_counter() - began
    finally:
        gil.stop()
        sys.modules.pop(name, None)
    assert statistics.median(waits) > 0.08, waits
    assert imported * 3 < sum(waits), (imported, waits)


def _naps(filename: str):
    """Ten 1 ms sleeps, made by a function whose code says it is in
    *filename*."""
    ns: dict = {}
    exec(compile("import time\n"
                 "def naps():\n"
                 "    for _ in range(10):\n"
                 "        time.sleep(0.001)\n", filename, "exec"), ns)
    return ns["naps"]


def test_a_gil_starver_pauses_while_pytests_own_code_runs():
    """The same blocking calls wait for the GIL when the test's code makes
    them, and do not when pytest's does -- as ``make_numbered_dir`` does
    for a ``mktemp`` a test's code asks, one call per entry of the
    session's temporary directory.  (Each entry's call is too quick to
    lose the GIL every time, so sleeps stand in for it.)"""
    import _pytest

    starve = _load(STARVE, "starve_under_test")
    pytests_naps = _naps(os.path.join(os.path.dirname(_pytest.__file__), "naps.py"))
    my_naps = _naps(__file__)
    gil = starve.GilStarver(0.1)
    gil.start()
    try:
        began = time.perf_counter()
        my_naps()
        mine = time.perf_counter() - began
        began = time.perf_counter()
        pytests_naps()
        pytests = time.perf_counter() - began
    finally:
        gil.stop()
    assert mine > 0.8, mine                 # about 10 of 0.1 s
    assert pytests * 3 < mine, (pytests, mine)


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


    def test_starved(request):
        starve = sys.modules["tools.starve"]
        cores = request.config.stash[starve.CORES_KEY]
        line = first_line(request.config)
        me = psutil.Process()
        spinners = []
        for (pid, created), p, job in zip(line["spinners"], cores.spinners, cores.jobs):
            ps = psutil.Process(pid)
            spinners.append({"pid": pid, "same": p.pid == pid and ps.create_time() == created,
                             "nice": ps.nice(), "cpus": ps.cpu_affinity(),
                             "parent": ps.ppid(), "job": job.pids() if job else None})
        record(pid=os.getpid(), cpu=line["cpu"], spinners=spinners, identities=line["spinners"],
               during={"cpus": me.cpu_affinity(), "nice": me.nice()})
'''


def test_core_starvation_pins_idle_spinners_beside_the_tests_and_ends_them(tmp_path):
    toy = _toy(tmp_path, conftest__py=CORES_CONFTEST, test_cores__py=CORES_TESTS)
    report = tmp_path / "report.jsonl"
    try:
        got = _pytest("--starve-cores", "2", "--starve-report", str(report), str(toy))
        seen = json.loads((toy / "seen.json").read_text(encoding="utf-8"))
    finally:
        spinners = next((r["spinners"] for r in _lines(report) if "spinners" in r), []) \
            if report.exists() else []
        _kill_survivors(spinners)
    assert got.returncode == 0, got.stdout + got.stderr
    cpu = seen["cpu"]
    assert cpu == seen["found"]["cpus"][-1], seen          # the last it may use
    assert seen["during"] == {"cpus": [cpu], "nice": IDLE}, seen
    assert len(seen["spinners"]) == 2, seen
    for s in seen["spinners"]:
        assert s["same"], s
        assert (s["nice"], s["cpus"], s["parent"]) == (IDLE, [cpu], seen["pid"]), s
        assert s["job"] == [s["pid"]], s                    # a kill-on-close job of its own
    assert seen["alive_after"] == [], seen
    assert seen["after"] == seen["found"], seen
    assert [list(i) for i in spinners] == seen["identities"]
    assert not [i for i in spinners if _running(*i)]
    assert f"idle spinners on CPU {cpu}" in got.stdout, got.stdout


def test_the_spinners_die_with_a_test_process_killed_outright(tmp_path):
    """Killed with no chance to clean up -- as a timed-out run is, or one
    TaskStop ends -- the test process takes its spinners with it."""
    toy = _toy(tmp_path, test_wait__py='''
        import time
        from pathlib import Path


        def test_waits():
            Path(__file__).with_name("ready").write_text("ready")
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
        spinners = [tuple(i) for i in _lines(report)[0]["spinners"]]
        assert len(spinners) == 2 and all(_running(*i) for i in spinners)
        proc.kill()
        proc.wait(WAIT_S)
        deadline = time.monotonic() + WAIT_S
        while [i for i in spinners if _running(*i)]:
            assert time.monotonic() < deadline, f"spinners outlived their test process: {spinners}"
            time.sleep(0.05)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(WAIT_S)
        _kill_survivors(spinners)


def test_a_spinner_ends_of_itself_once_its_stdin_closes():
    """Its own tie to the test process, should Windows refuse it a job."""
    starve = _load(STARVE, "starve_under_test")
    cpu = psutil.Process().cpu_affinity()[-1]
    p = starve.spawn_spinner(cpu)
    try:
        ps = psutil.Process(p.pid)
        assert (ps.nice(), ps.cpu_affinity()) == (IDLE, [cpu])
        assert p.poll() is None
        p.stdin.close()
        assert p.wait(WAIT_S) == 0      # its own exit: a kill's status is 1
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(WAIT_S)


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
    assert "run 2 fails on purpose" in (out / "gil-1.log").read_text(errors="replace")


def test_a_run_past_its_timeout_is_killed_whole_and_failed(tmp_path, capsys, monkeypatch):
    """The timeout strikes once the run's test is under way (the runner's
    wait for the run is made to say so then): the run's whole tree goes --
    pytest under lowprio.py, and its spinner -- and the run fails."""
    toy = _toy(tmp_path, test_hang__py='''
        import time
        from pathlib import Path

        import psutil


        def test_hangs():
            me = psutil.Process()
            Path(__file__).with_name("me.txt").write_text(f"{me.pid} {me.create_time()!r}")
            time.sleep(600)
    ''')
    me = toy / "me.txt"
    stress = _load(STRESS, "stress_under_test")

    class Popen(subprocess.Popen):
        def wait(self, timeout=None):
            if timeout == 1234:             # the run's own wait, not the kill's
                deadline = time.monotonic() + WAIT_S
                while not me.exists() and self.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                raise subprocess.TimeoutExpired(self.args, timeout)
            return super().wait(timeout)

    monkeypatch.setattr(stress, "subprocess", types.SimpleNamespace(
        Popen=Popen, DEVNULL=subprocess.DEVNULL, STDOUT=subprocess.STDOUT,
        TimeoutExpired=subprocess.TimeoutExpired))
    out = tmp_path / "out"
    try:
        rc = stress.main(["--runs", "1", "--mode", "cores", "--spinners", "1",
                          "--timeout", "1234", "--out", str(out), str(toy / "test_hang.py")])
        lines = _runner_output(capsys)
        pid, created = me.read_text().split()
        test_process = (int(pid), float(created))
        spinners = [tuple(i) for i in _lines(out / "cores-1.report.jsonl")[0]["spinners"]]
        assert rc == 1, lines
        assert lines[-1].startswith("stress: FAILED -- 1 of 1 runs failed (cores 1 of 1)"), lines
        assert _running(*test_process) is None, "the timed-out pytest still runs"
        assert len(spinners) == 1 and _running(*spinners[0]) is None
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        assert summary["failed_runs"][0]["why"] == "timed out", summary
    finally:
        if me.exists():
            pid, created = me.read_text().split()
            _kill_survivors([(int(pid), float(created))])


def test_a_spinner_that_outlives_its_run_is_killed_and_fails_the_run(tmp_path, capsys,
                                                                     monkeypatch):
    """The plugin and Windows see to it that none does; should one all the
    same -- here a process the test names in the report as a spinner -- the
    runner kills it and says so.  The test is named from the caller's own
    directory, as a person would name it."""
    toy = _toy(tmp_path, test_leak__py='''
        import json
        import subprocess
        import sys
        from pathlib import Path

        import psutil


        def test_leaves_a_process_behind(request):
            p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"],
                                 creationflags=subprocess.DETACHED_PROCESS)
            line = json.dumps({"spinners": [[p.pid, psutil.Process(p.pid).create_time()]],
                               "cpu": 0})
            with open(request.config.getoption("starve_report"), "a", encoding="utf-8") as f:
                f.write(line + chr(10))
            Path(__file__).with_name("left.json").write_text(line)
    ''')
    stress = _load(STRESS, "stress_under_test")
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "out"
    try:
        rc = stress.main(["--runs", "1", "--mode", "none", "--out", str(out),
                          "toy/test_leak.py"])
        lines = _runner_output(capsys)
        left = tuple(json.loads((toy / "left.json").read_text())["spinners"][0])
        assert rc == 1, lines
        assert lines[-1].startswith("stress: FAILED -- 1 of 1 runs failed (none 1 of 1)"), lines
        assert _running(*left) is None, "the process left behind still runs"
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        assert summary["failed_runs"][0]["left"] == 1, summary
        assert summary["failed_runs"][0]["why"] == "1 spinners outlived it", summary
    finally:
        if (toy / "left.json").exists():
            _kill_survivors(json.loads((toy / "left.json").read_text())["spinners"])


def test_a_runner_killed_outright_leaves_the_summary_of_the_runs_it_finished(tmp_path):
    """As a background job's time limit kills it: no ``finally``, no
    summary at the end -- but the one written after the first run."""
    toy = _toy(tmp_path, test_kill__py='''
        import os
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
                    f"{me.pid} {me.create_time()!r} {lowprio.pid} {lowprio.create_time()!r}")
                runner.kill()
    ''')
    out = tmp_path / "out"
    left = toy / "left.txt"
    try:
        got = subprocess.run([sys.executable, str(STRESS), "--runs", "3", "--mode", "none",
                              "--out", str(out), str(toy / "test_kill.py")],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=WAIT_S * 3)
        assert got.returncode != 0 and "stress:" not in got.stdout.splitlines()[-1], got.stdout
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        none = summary["modes"]["none"]
        assert (none["runs"], none["failed"]) == (1, 0), summary
    finally:
        # The killed runner's run goes on without it, to its end: wait it out.
        if left.exists():
            a, b, c, d = left.read_text().split()
            orphans = [(int(a), float(b)), (int(c), float(d))]
            deadline = time.monotonic() + WAIT_S
            while [i for i in orphans if _running(*i)] and time.monotonic() < deadline:
                time.sleep(0.05)
            _kill_survivors(orphans)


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


def test_a_test_that_does_not_exist_is_refused_before_any_run(tmp_path, capsys):
    stress = _load(STRESS, "stress_under_test")
    out = tmp_path / "out"
    assert stress.main(["--out", str(out), str(tmp_path / "test_nothing.py")]) == 2
    assert "no such test file or directory" in capsys.readouterr().err
    assert not out.exists()


def test_a_spinner_left_running_is_killed_but_never_a_process_that_got_its_pid():
    starve = _load(STARVE, "starve_under_test")
    stress = _load(STRESS, "stress_under_test")
    p = starve.spawn_spinner(psutil.Process().cpu_affinity()[-1])
    try:
        created = psutil.Process(p.pid).create_time()
        # Another process's creation time on this pid: not the spinner's.
        assert stress.end_spinners([(p.pid, created - 1.0)], grace=0.1) == 0
        assert p.poll() is None
        assert stress.end_spinners([(p.pid, created)], grace=0.1) == 1
        assert p.wait(WAIT_S) is not None
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(WAIT_S)
