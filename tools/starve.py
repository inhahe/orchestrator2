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
    --starve-interval and --starve-phases without --starve-gil are refused.

**--starve-cores N** [--starve-cpu C] (Windows only)
    From the first test to the session's end the test process is pinned to
    one logical CPU, C (by default the last one it may use), at idle
    priority, and N processes spin there at idle priority too.  What the
    test process starts -- hubs, CLIs -- inherits both, so the tests get
    about 1/(N+1) of that one CPU, and none of it that the machine's other
    work wants.  Collection, every test module's imports, is no test's, and
    goes unstarved.  The spinners are killed at the session's end, and the
    process's affinity and priority put back.  Should the test process be
    killed instead, Windows kills each spinner with it (each is in a
    kill-on-close job only the test process holds), and each also exits by
    itself once its stdin -- a pipe from the test process -- closes.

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
    ``"phase": "collect"``; and under --starve-cores, as the first test
    begins, ``{"spinners": [[pid, create time], ...], "cpu": C}``, for a
    caller to check that none outlived the run.  ``tools/stress.py`` reads it.

Run the starved tests at idle priority (``tools/lowprio.py``; ``stress.py``
does) on a machine busy with other work.
"""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import sysconfig
import threading
import time
from dataclasses import dataclass

import _pytest
import pytest

#: The name of the thread --starve-gil spins in.
SPINNER_THREAD = "starve-gil-spinner"

#: --starve-interval's default, in seconds.
DEFAULT_INTERVAL = 0.2

#: What each of --starve-cores's processes runs: spin in pure Python until
#: stdin reads to its end -- the test process closing it, or ending however
#: it ends.  ``-I -S`` (no site, no environment) keeps its start cheap, and
#: needs nothing of a venv's.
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

#: Where the standard library is, and where under it the installed packages
#: are, which are not of it.
_STDLIB = os.path.join(sysconfig.get_path("stdlib"), "")
_SITE = os.path.join(_STDLIB, "site-packages", "")


def _machinery(frame) -> bool:
    """Whether the thread whose innermost frame is *frame* is in the middle
    of an import, or running pytest's own code: the innermost of its frames
    not the standard library's is pytest's -- a ``tmp_path_factory.mktemp``
    a test's code calls, say, in its own loop or in ``Path.mkdir`` beneath
    it, and not the test beneath pytest's frames, nor a thread of the
    standard library's alone."""
    owner = None
    while frame is not None:
        name = frame.f_code.co_filename
        if name in _IMPORTLIB:
            return True
        if owner is None and not (name.startswith("<frozen ") or (
                name.startswith(_STDLIB) and not name.startswith(_SITE))):
            owner = name
        frame = frame.f_back
    return owner is not None and owner.startswith(_PYTEST_DIR)


def _in_machinery(me: int) -> bool:
    """Whether a thread of this process other than *me* (a thread ident) is
    importing or running pytest's own code (``_machinery``)."""
    return any(_machinery(frame) for ident, frame in sys._current_frames().items()
               if ident != me)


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


@dataclass
class Spinner:
    """One of --starve-cores's spinning processes (``spawn_spinner``)."""

    popen: subprocess.Popen
    #: Its kill-on-close job (proc_guard.SessionJob), None where Windows
    #: refused one: its stdin is then its only tie to the test process.
    job: object = None

    @property
    def pid(self) -> int:
        return self.popen.pid

    def end(self) -> None:
        """Kill this spinner, by its job and its handle, and reap it.  One
        that will not end within 10 s raises ``TimeoutExpired``: it must not
        be left behind unsaid."""
        if self.job is not None:
            self.job.end()
        if self.popen.poll() is None:
            self.popen.kill()
        self.popen.wait(10)
        if self.popen.stdin is not None:
            self.popen.stdin.close()


def spawn_spinner(cpu: int) -> Spinner:
    """One process spinning at idle priority on logical CPU *cpu* until its
    stdin closes (``SPIN``), in a kill-on-close job of its own where Windows
    allows one.  It is created idle and pinned at once; it also inherits the
    caller's affinity, so under a caller pinned to *cpu* it spins nowhere
    else even before that.  It has no console, so no ``conhost.exe`` of its
    own either, as ``CREATE_NO_WINDOW`` would give it.

    It is the interpreter itself (``sys._base_executable``), not
    ``sys.executable``, which in a venv is only a launcher: that runs the
    interpreter as a child of its own -- one given a console of its own, the
    launcher having none -- and the pid, the job and the CPU time here would
    all be the launcher's.  Windows only."""
    import psutil

    import proc_guard

    p = subprocess.Popen(
        [getattr(sys, "_base_executable", sys.executable), "-I", "-S", "-c", SPIN],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.IDLE_PRIORITY_CLASS | subprocess.DETACHED_PROCESS)
    spinner = Spinner(p)
    try:
        spinner.job = proc_guard.SessionJob.adopt(p.pid)
        psutil.Process(p.pid).cpu_affinity([cpu])
    except BaseException:
        spinner.end()
        raise
    return spinner


class CoreStarver:
    """*count* processes spinning at idle priority on logical CPU *cpu* --
    None: the last this process may use -- with this process pinned there at
    idle priority too, from :meth:`start` to :meth:`stop`.  A CPU this
    process may not use raises ValueError here.

    ``identities``: (pid, create time) of each spinner started, and
    ``in_jobs``: how many of them are in kill-on-close jobs.  ``spinner_cpu``
    and ``own_cpu``, set by :meth:`stop`: the CPU time the spinners had, all
    summed, and the time this process had meanwhile."""

    def __init__(self, count: int, cpu: int | None = None) -> None:
        import psutil

        affinity = psutil.Process().cpu_affinity()
        if cpu is None:
            cpu = affinity[-1]
        elif cpu not in affinity:
            raise ValueError(f"CPU {cpu} is not one this process may use: {affinity}")
        self.count = count
        self.cpu = cpu
        #: The spinners running.
        self.spinners: list[Spinner] = []
        self.identities: list[tuple[int, float]] = []
        self.in_jobs = 0
        self.spinner_cpu = 0.0
        self.own_cpu = 0.0
        # (affinity, priority, CPU time) of this process as start() found it.
        self._was: tuple[list[int], int, float] | None = None

    def start(self) -> None:
        """Pin and lower this process, then start the spinners.  This process
        or a spinner left anywhere but idle on that CPU alone raises
        RuntimeError, everything undone first."""
        import psutil

        assert self._was is None, "the core starver is already running"
        me = psutil.Process()
        self._was = (me.cpu_affinity(), me.nice(), sum(me.cpu_times()[:2]))
        try:
            me.cpu_affinity([self.cpu])
            me.nice(psutil.IDLE_PRIORITY_CLASS)
            for _ in range(self.count):
                spinner = spawn_spinner(self.cpu)
                self.spinners.append(spinner)
                self.identities.append((spinner.pid, psutil.Process(spinner.pid).create_time()))
                self.in_jobs += spinner.job is not None
            wrong = []
            for ps in [me] + [psutil.Process(s.pid) for s in self.spinners]:
                nice, where = ps.nice(), ps.cpu_affinity()
                if nice != psutil.IDLE_PRIORITY_CLASS or where != [self.cpu]:
                    wrong.append(f"{ps.pid} at priority {nice} on CPUs {where}")
            if wrong:
                raise RuntimeError(f"not idle on CPU {self.cpu} alone: {'; '.join(wrong)}")
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        """End every spinner, then put this process's affinity and priority
        back -- each of them whatever the others do -- and then raise what
        failed first: a spinner that would not end.  Idempotent: called
        again, it does nothing a call before it did."""
        import psutil

        failed: list[Exception] = []
        while self.spinners:
            spinner = self.spinners.pop()
            with contextlib.suppress(psutil.Error):
                self.spinner_cpu += sum(psutil.Process(spinner.pid).cpu_times()[:2])
            try:
                spinner.end()
            except Exception as exc:
                failed.append(exc)
        if self._was is not None:
            affinity, nice, cpu_before = self._was
            me = psutil.Process()
            self.own_cpu = sum(me.cpu_times()[:2]) - cpu_before
            me.nice(nice)
            me.cpu_affinity(affinity)
            self._was = None
        if failed:
            raise failed[0]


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
    # Their defaults are applied under --starve-gil, so that either one given
    # without it can be refused.
    group.addoption("--starve-interval", type=float, default=None, metavar="S",
                    help=f"the switch interval under --starve-gil (default "
                         f"{DEFAULT_INTERVAL} s)")
    group.addoption("--starve-phases", default=None, metavar="PHASES",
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
    gil = config.getoption("starve_gil")
    interval, phases = config.getoption("starve_interval"), config.getoption("starve_phases")
    if not gil and (interval is not None or phases is not None):
        raise pytest.UsageError("--starve-interval and --starve-phases mean nothing "
                                "without --starve-gil")
    if gil:
        interval = DEFAULT_INTERVAL if interval is None else interval
        phases = "call" if phases is None else phases
        if not getattr(sys, "_is_gil_enabled", lambda: True)():
            raise pytest.UsageError("--starve-gil: this Python runs without a GIL")
        if not interval > 0:
            raise pytest.UsageError(f"--starve-interval must be above 0, not {interval}")
        asked = frozenset(filter(None, (ph.strip() for ph in phases.split(","))))
        if not asked or not asked <= set(PHASES):
            raise pytest.UsageError(f"--starve-phases: some of {', '.join(PHASES)}, not "
                                    f"{phases!r}")
        config.stash[GIL_KEY] = GilStarver(interval)
        config.stash[GIL_PHASES_KEY] = asked
    count, cpu = config.getoption("starve_cores"), config.getoption("starve_cpu")
    if count < 0:
        raise pytest.UsageError(f"--starve-cores must be 0 or more, not {count}")
    if cpu is not None and not count:
        raise pytest.UsageError("--starve-cpu means nothing without --starve-cores")
    if count and gil:
        raise pytest.UsageError(
            "--starve-gil and --starve-cores starve less together than --starve-gil "
            "alone: pinned to one CPU, the spinning thread cannot take the GIL while a "
            "test's thread is in a quick call -- run them one at a time")
    if count:
        if sys.platform != "win32":
            raise pytest.UsageError("--starve-cores is Windows only")
        try:
            config.stash[CORES_KEY] = CoreStarver(count, cpu)
        except ValueError as exc:       # a CPU this process may not use
            raise pytest.UsageError(f"--starve-cpu: {exc}") from None


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item) -> None:
    """--starve-cores's spinners start as the first test begins: collection
    -- every test module's imports -- is no test's, and starved it would
    take N+1 times as long on every run."""
    cores = item.config.stash.get(CORES_KEY, None)
    if cores is None or cores.identities:
        return
    cores.start()
    report = item.config.pluginmanager.get_plugin("starve-report")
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
        lines.append(f"starve: from the first test, this process and {cores.count} idle "
                     f"spinners on CPU {cores.cpu}")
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
        pids = ", ".join(str(pid) for pid, _ in cores.identities) or "none started"
        terminalreporter.write_line(
            f"starve: on CPU {cores.cpu} the spinners (pids {pids}; {cores.in_jobs} in "
            f"kill-on-close jobs) had {cores.spinner_cpu:.1f} s of CPU, this process "
            f"{cores.own_cpu:.1f} s")


def pytest_unconfigure(config: pytest.Config) -> None:
    cores = config.stash.get(CORES_KEY, None)
    if cores is not None:
        cores.stop()
    gil = config.stash.get(GIL_KEY, None)
    if gil is not None:
        gil.stop()
