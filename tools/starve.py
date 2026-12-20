"""Starve the tests of CPU on purpose, to flush out the ones that pass only
when they are given it on time.  A pytest plugin that does nothing unless it
is loaded and asked:

    python -m pytest -p tools.starve --starve-gil tests/test_busy_port.py
    python -m pytest -p tools.starve --starve-cores 6 tests/test_busy_port.py

from the project's root, which ``-m`` puts on ``sys.path`` (that is how
``tools.starve`` imports).  ``tools/stress.py`` runs tests again and again
this way and counts what failed; design.md section 10, "Starving the tests on
purpose", says when to reach for it.

**--starve-gil** [--starve-interval S, default 0.2] [--starve-phases P, default call]
    Through each test's call -- or the phases P names, of setup, call and
    teardown; never the making of their reports -- a thread of the test
    process spins in pure Python and the GIL's switch interval is S seconds
    instead of 5 ms.  Each time one of the test's own threads comes back for
    the GIL -- after a sleep, a socket read, any blocking call -- it may wait
    up to S for it (at least a tick of the Windows timer, 15.6 ms, however
    small S is).  Nothing outside the process is loaded.  After each phase
    the thread ends and the interval is put back as the phase found it.

    Setup is left out unless asked, for its cost: each ``tmp_path`` and
    ``mktemp`` scans the session's temporary directory, one blocking call
    -- one wait for the GIL -- per entry, and it gains entries with every
    test.  Starved through setup, this suite's tests took 10 to 30 s each,
    more as the run went on, against a few milliseconds.  Imports and
    pytest's own code, a test's ``mktemp`` say, are left out too: the
    thread pauses while either runs (``GilStarver``).

    At S = 0.2 a test pays 1.5 to 3 s for a few blocking calls, and the
    whole suite would take hours; at 0.01, below the timer's tick, about
    0.4 s.  Use 0.01 for the whole suite, 0.2 for a file or a test.

**--starve-cores N** [--starve-cpu C] (Windows only)
    For the whole session the test process is pinned to one logical CPU, C
    (by default the last one it may use), at idle priority, and N processes
    spin there at idle priority too.  What the test process starts -- hubs,
    CLIs -- inherits both, so the tests get about 1/(N+1) of that one CPU, and
    none of it that the machine's other work wants.  The spinners are killed
    by their handles at the session's end, and the process's affinity and
    priority put back.  Should the test process be killed instead, Windows
    kills each spinner with it (each is in a kill-on-close job only the test
    process holds), and each also exits by itself once its stdin -- a pipe
    from the test process -- closes.

**Not both at once**, which is refused.  Together they starve less than
    --starve-gil alone.  Pinned to one CPU, the spinning thread can take the
    GIL only by preempting the test's thread during a call quick enough not
    to block it (a stat, a socket read with data waiting), and Windows does
    not let it, whatever its priority: 200 stats took 0.00 s against 21.6 s
    with the thread on a CPU of its own, and 20 hand-offs between two of the
    test's threads 0.00 s against 4.1 s (measured 2026-12-19).  Only real
    waits, a sleep say, left it room.

**--starve-report FILE**
    Append a JSON line per test as it ends: ``{"test": node id, "outcome":
    passed | failed | error | skipped, "duration": seconds, setup to
    teardown}``, a collection error as ``"outcome": "error"`` with
    ``"phase": "collect"``; and first, under --starve-cores, ``{"spinners":
    [[pid, create time], ...], "cpu": C}``, before any test runs, for a
    caller to check that none outlived the run.  ``tools/stress.py`` reads it.

Run the starved tests at idle priority (``tools/lowprio.py``; ``stress.py``
does) on a machine busy with other work.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

import _pytest
import pytest

#: The name of the thread --starve-gil spins in.
SPINNER_THREAD = "starve-gil-spinner"

#: What each of --starve-cores's processes runs: spin in pure Python until
#: stdin reads to its end -- the test process closing it, or ending however
#: it ends.  ``-I -S`` (no site, no environment) keeps its start cheap.
SPIN = (
    "import os, sys, threading\n"
    "def watch():\n"
    "    sys.stdin.buffer.read()\n"
    "    os._exit(0)\n"
    "threading.Thread(target=watch, daemon=True).start()\n"
    "while True:\n"
    "    pass\n"
)


#: The import system's own code, as a frame names its file.
_IMPORTLIB = frozenset({"<frozen importlib._bootstrap>",
                        "<frozen importlib._bootstrap_external>"})

#: Where pytest's own code is.
_PYTEST_DIR = os.path.dirname(_pytest.__file__) + os.sep


def _in_machinery(me: int) -> bool:
    """Whether a thread of this process other than *me* (a thread ident) is
    in the middle of an import, or running pytest's own code -- its
    innermost frame pytest's: a ``tmp_path_factory.mktemp`` a test's code
    calls, say, not the test running beneath pytest's frames."""
    for ident, frame in sys._current_frames().items():
        if ident == me:
            continue
        if frame.f_code.co_filename.startswith(_PYTEST_DIR):
            return True
        while frame is not None:
            if frame.f_code.co_filename in _IMPORTLIB:
                return True
            frame = frame.f_back
    return False


class GilStarver:
    """A thread of this process spinning in pure Python, and the GIL's switch
    interval at *interval* seconds, from :meth:`start` to :meth:`stop`.

    The thread pauses while another thread imports, or runs pytest's own
    code (``_in_machinery``): neither is a test's code, and both can be
    thousands of blocking calls.  A module that lists the installed
    distributions' entry points stats each one's metadata, and one such
    import starved took minutes; a ``mktemp`` scans the session's
    temporary directory, which gains entries with every test, and one made
    from a test's code (this suite's conftest makes its ``hub-state`` so)
    took minutes 2,700 tests into a run.  It looks every ``LOOK_S`` and,
    while either runs, waits ``PAUSE_S`` at a time.

    ``held`` is the CPU time the spinning thread has had, all its runs
    summed: what shows the starvation took hold."""

    LOOK_S = 0.005
    PAUSE_S = 0.002

    def __init__(self, interval: float) -> None:
        self.interval = interval
        self.held = 0.0
        self.thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._interval_before = 0.0

    def start(self) -> None:
        assert self.thread is None, "the GIL starver is already running"
        self._interval_before = sys.getswitchinterval()
        self._stop.clear()
        self.thread = threading.Thread(target=self._spin, name=SPINNER_THREAD,
                                       daemon=True)
        self.thread.start()
        sys.setswitchinterval(self.interval)

    def _spin(self) -> None:
        stop, clock, me = self._stop, time.perf_counter, threading.get_ident()
        began = time.thread_time()
        look_at = 0.0
        while not stop.is_set():
            if clock() >= look_at:
                if _in_machinery(me):
                    stop.wait(self.PAUSE_S)
                    continue
                look_at = clock() + self.LOOK_S
        self.held += time.thread_time() - began

    def stop(self) -> None:
        """End the thread and put the switch interval back as :meth:`start`
        found it.  Idempotent."""
        if self.thread is None:
            return
        self._stop.set()
        # The interval first: the join would otherwise wait the long one out.
        sys.setswitchinterval(self._interval_before)
        self.thread.join()
        self.thread = None


def spawn_spinner(cpu: int) -> subprocess.Popen:
    """One process spinning at idle priority on logical CPU *cpu* until its
    stdin closes (``SPIN``).  It is created idle and pinned at once; it also
    inherits the caller's affinity, so under a caller pinned to *cpu* it
    spins nowhere else even before that.  It has no console, so no
    ``conhost.exe`` of its own either, as ``CREATE_NO_WINDOW`` would give it.
    Windows only."""
    import psutil

    p = subprocess.Popen(
        [sys.executable, "-I", "-S", "-c", SPIN],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.IDLE_PRIORITY_CLASS | subprocess.DETACHED_PROCESS)
    try:
        psutil.Process(p.pid).cpu_affinity([cpu])
    except BaseException:
        end_spinner(p)
        raise
    return p


def end_spinner(p: subprocess.Popen) -> None:
    """Kill spinner *p* by its handle if it still runs, and reap it.  One
    that will not end within 10 s raises ``TimeoutExpired``: it must not be
    left behind unsaid."""
    if p.poll() is None:
        p.kill()
    p.wait(10)
    if p.stdin is not None:
        p.stdin.close()


class CoreStarver:
    """*count* processes spinning at idle priority on one logical CPU, with
    this process pinned there at idle priority too, from :meth:`start` to
    :meth:`stop`.  *cpu* None means the last CPU this process may use.

    ``spinner_cpu`` and ``own_cpu``, set by :meth:`stop`: the CPU time the
    spinners had, all summed, and the time this process had meanwhile."""

    def __init__(self, count: int, cpu: int | None = None) -> None:
        self.count = count
        self.cpu = cpu
        self.spinners: list[subprocess.Popen] = []
        #: Each spinner's kill-on-close job (proc_guard.SessionJob), or None
        #: where Windows refused one: its stdin is then its only tie.
        self.jobs: list = []
        #: (pid, create time) of each spinner, as psutil gives them.
        self.identities: list[tuple[int, float]] = []
        self.spinner_cpu = 0.0
        self.own_cpu = 0.0
        # (affinity, priority, CPU time) of this process as start() found it.
        self._was: tuple[list[int], int, float] | None = None

    def start(self) -> None:
        """Pin and lower this process, then start the spinners.  A CPU this
        process may not use raises ValueError; this process or a spinner
        left anywhere but idle on that CPU alone raises RuntimeError.
        Either way everything is undone first."""
        import psutil

        import proc_guard

        assert self._was is None, "the core starver is already running"
        me = psutil.Process()
        affinity = me.cpu_affinity()
        if self.cpu is None:
            self.cpu = affinity[-1]
        elif self.cpu not in affinity:
            raise ValueError(f"CPU {self.cpu} is not one this process may use: {affinity}")
        self._was = (affinity, me.nice(), sum(me.cpu_times()[:2]))
        try:
            me.cpu_affinity([self.cpu])
            me.nice(psutil.IDLE_PRIORITY_CLASS)
            for _ in range(self.count):
                p = spawn_spinner(self.cpu)
                self.spinners.append(p)
                self.jobs.append(proc_guard.SessionJob.adopt(p.pid))
                self.identities.append((p.pid, psutil.Process(p.pid).create_time()))
            wrong = []
            for ps in [me] + [psutil.Process(p.pid) for p in self.spinners]:
                nice, where = ps.nice(), ps.cpu_affinity()
                if nice != psutil.IDLE_PRIORITY_CLASS or where != [self.cpu]:
                    wrong.append(f"{ps.pid} at priority {nice} on CPUs {where}")
            if wrong:
                raise RuntimeError(f"not idle on CPU {self.cpu} alone: {'; '.join(wrong)}")
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        """Kill every spinner by its handle, then put this process's affinity
        and priority back.  Idempotent."""
        import psutil

        for i, p in enumerate(self.spinners):
            try:
                self.spinner_cpu += sum(psutil.Process(p.pid).cpu_times()[:2])
            except psutil.Error:
                pass
            job = self.jobs[i] if i < len(self.jobs) else None
            if job is not None:
                job.end()
            end_spinner(p)
        self.spinners.clear()
        self.jobs.clear()
        if self._was is not None:
            affinity, nice, cpu_before = self._was
            me = psutil.Process()
            self.own_cpu = sum(me.cpu_times()[:2]) - cpu_before
            me.nice(nice)
            me.cpu_affinity(affinity)
            self._was = None


class Report:
    """--starve-report's file (see the module's doc), a plugin of its own.
    Each line is written and flushed as soon as it is known, so a run killed
    midway leaves what it did."""

    def __init__(self, path: str) -> None:
        self._file = open(path, "a", encoding="utf-8")
        self._tests: dict[str, dict] = {}

    def write(self, record: dict) -> None:
        self._file.write(json.dumps(record) + "\n")
        self._file.flush()

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        rec = self._tests.setdefault(report.nodeid, {"outcome": "passed", "duration": 0.0})
        rec["duration"] += report.duration
        if rec["outcome"] in ("failed", "error"):
            return
        if report.failed:
            rec["outcome"] = "failed" if report.when == "call" else "error"
        elif report.skipped:
            rec["outcome"] = "skipped"

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        rec = self._tests.pop(nodeid, None)
        if rec is not None:
            self.write({"test": nodeid, **rec})

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed:
            self.write({"test": report.nodeid, "outcome": "error", "duration": 0.0,
                        "phase": "collect"})

    def pytest_unconfigure(self) -> None:
        self._file.close()


#: The phases of a test --starve-phases may name.
PHASES = ("setup", "call", "teardown")

GIL_KEY = pytest.StashKey[GilStarver]()
#: The phases --starve-gil starves (--starve-phases).
GIL_PHASES_KEY = pytest.StashKey[frozenset]()
CORES_KEY = pytest.StashKey[CoreStarver]()


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("starve", "starving the tests of CPU (tools/starve.py)")
    group.addoption("--starve-gil", action="store_true",
                    help="during each test, spin a thread of this process and "
                         "raise the GIL's switch interval")
    group.addoption("--starve-interval", type=float, default=0.2, metavar="S",
                    help="the switch interval under --starve-gil (default 0.2 s)")
    group.addoption("--starve-phases", default="call", metavar="PHASES",
                    help="the phases --starve-gil starves, of setup,call,teardown "
                         "(default call)")
    group.addoption("--starve-cores", type=int, default=0, metavar="N",
                    help="pin this process to one CPU at idle priority, with N "
                         "idle processes spinning there (Windows)")
    group.addoption("--starve-cpu", type=int, default=None, metavar="C",
                    help="the CPU --starve-cores pins to (default: the last "
                         "this process may use)")
    group.addoption("--starve-report", default=None, metavar="FILE",
                    help="append a JSON line per test (tools/stress.py reads it)")


def pytest_configure(config: pytest.Config) -> None:
    path = config.getoption("starve_report")
    report = Report(path) if path else None
    if report is not None:
        config.pluginmanager.register(report, "starve-report")
    if config.getoption("starve_gil"):
        interval = config.getoption("starve_interval")
        if not getattr(sys, "_is_gil_enabled", lambda: True)():
            raise pytest.UsageError("--starve-gil: this Python runs without a GIL")
        if not interval > 0:
            raise pytest.UsageError(f"--starve-interval must be above 0, not {interval}")
        phases = frozenset(filter(None, config.getoption("starve_phases").split(",")))
        if not phases or not phases <= set(PHASES):
            raise pytest.UsageError(f"--starve-phases: some of {', '.join(PHASES)}, not "
                                    f"{config.getoption('starve_phases')!r}")
        config.stash[GIL_KEY] = GilStarver(interval)
        config.stash[GIL_PHASES_KEY] = phases
    count, cpu = config.getoption("starve_cores"), config.getoption("starve_cpu")
    if count < 0:
        raise pytest.UsageError(f"--starve-cores must be 0 or more, not {count}")
    if cpu is not None and not count:
        raise pytest.UsageError("--starve-cpu means nothing without --starve-cores")
    if count and config.getoption("starve_gil"):
        raise pytest.UsageError(
            "--starve-gil and --starve-cores starve less together than --starve-gil "
            "alone: pinned to one CPU, the spinning thread cannot take the GIL while a "
            "test's thread is in a quick call -- run them one at a time")
    if count:
        if sys.platform != "win32":
            raise pytest.UsageError("--starve-cores is Windows only")
        cores = CoreStarver(count, cpu)
        try:
            cores.start()
        except ValueError as exc:
            raise pytest.UsageError(f"--starve-cpu: {exc}") from None
        config.stash[CORES_KEY] = cores
        if report is not None:
            report.write({"spinners": cores.identities, "cpu": cores.cpu})


def pytest_report_header(config: pytest.Config) -> list[str]:
    lines = []
    gil = config.stash.get(GIL_KEY, None)
    if gil is not None:
        phases = [ph for ph in PHASES if ph in config.stash[GIL_PHASES_KEY]]
        lines.append(f"starve: a spinning thread through each test's "
                     f"{', '.join(phases)}, GIL switch interval {gil.interval} s")
    cores = config.stash.get(CORES_KEY, None)
    if cores is not None:
        jobs = sum(job is not None for job in cores.jobs)
        lines.append(f"starve: this process and {cores.count} idle spinners on CPU "
                     f"{cores.cpu} (pids {', '.join(str(p.pid) for p in cores.spinners)}; "
                     f"{jobs} of them in kill-on-close jobs)")
    return lines or ["starve: off"]


def _starving(item: pytest.Item, phase: str):
    """A test's *phase*, starved under --starve-gil if it is one of
    --starve-phases.  Its report is made after, unstarved: pytest's
    formatting of a failure looks up each loaded module's file
    (``inspect.getmodule``), and with every stat waiting for the GIL again,
    one report took minutes."""
    gil = item.config.stash.get(GIL_KEY, None)
    if gil is None or phase not in item.config.stash[GIL_PHASES_KEY]:
        return (yield)
    gil.start()
    try:
        return (yield)
    finally:
        gil.stop()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item: pytest.Item):
    return (yield from _starving(item, "setup"))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item):
    return (yield from _starving(item, "call"))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item):
    return (yield from _starving(item, "teardown"))


def pytest_sessionfinish(session: pytest.Session) -> None:
    # Here, not at unconfigure alone, so that the summary can say what the
    # spinners had.
    cores = session.config.stash.get(CORES_KEY, None)
    if cores is not None:
        cores.stop()


def pytest_terminal_summary(terminalreporter, config: pytest.Config) -> None:
    gil = config.stash.get(GIL_KEY, None)
    if gil is not None:
        terminalreporter.write_line(
            f"starve: the spinning thread had {gil.held:.1f} s of CPU in all")
    cores = config.stash.get(CORES_KEY, None)
    if cores is not None:
        terminalreporter.write_line(
            f"starve: on CPU {cores.cpu} the spinners had {cores.spinner_cpu:.1f} s "
            f"of CPU, this process {cores.own_cpu:.1f} s")


def pytest_unconfigure(config: pytest.Config) -> None:
    cores = config.stash.get(CORES_KEY, None)
    if cores is not None:
        cores.stop()
    gil = config.stash.get(GIL_KEY, None)
    if gil is not None:
        gil.stop()
