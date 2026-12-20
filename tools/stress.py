"""Run tests again and again with their CPU starved on purpose
(``tools/starve.py``), and count what fails: the way to flush out a test that
passes only when it is given the CPU on time.

    python tools/stress.py [options] TEST... [-- PYTEST-ARGS...]

Each run is one pytest process over every TEST (a file, a directory or a node
id), started at idle priority through ``tools/lowprio.py`` from the project's
root, with ``tools/starve.py`` loaded.  Use the interpreter that runs the
suite (design.md section 10): every run uses this one.

  --mode MODE   none, gil or cores; repeat it, or join modes with commas,
                to compare them (default gil).  The modes take turns -- run
                1 of each, then run 2 of each -- so a change in the
                machine's load meanwhile falls on all of them alike.  (Not
                gil and cores in one run: together they starve less than
                gil alone, and starve.py refuses them.)
  --runs K      runs of each mode (default 5)
  --interval S  gil's GIL switch interval (default 0.2)
  --phases P    the phases of each test gil starves, of setup, call and
                teardown (default call: setup is costly starved, see
                starve.py)
  --spinners N  cores' spinning processes (default 6)
  --cpu C       the logical CPU cores pins to (default: the last one the
                test process may use)
  --timeout S   a run still going after S seconds is killed, its whole
                process tree, and failed (default 3600)
  --out DIR     where the runs' output goes: a new or empty directory
                (default: a new one in the system's temp directory)
  --keep-all    keep every run's output, not only the failing runs'
  --list-all    list every test in the summary, not only those that failed
                (done anyway for 40 tests or fewer)

What follows ``--`` goes to pytest as it is (``-x``, ``-k EXPR``, ...).

It prints a line per run as it ends; then, per mode, how many runs failed and
how long a run and its tests took (medians), and against the first mode; then
each test that failed in any run, with its passes out of its runs and its
median duration under each mode.  The durations are what show the starvation
took hold.  A failing run's output is kept in the output directory:
``<mode>-<n>.log`` (pytest's), ``.lowprio.log``, ``.report.jsonl``
(starve.py's ``--starve-report``), with ``summary.json`` beside them,
written after every run, each time whole beside it and renamed over it: a
runner killed outright leaves the summary of the runs it finished.  With
nothing failed and no ``--out`` or ``--keep-all``, the directory is removed
-- unless the runs were cut short (Ctrl+C, an error), when the run under way
is not counted and its output is kept.

Each run is in a kill-on-close job only this process holds, from before it
runs a thing: whatever it starts, however and wherever, ends when the run
does -- killed then, if it is still running -- or when this process ends,
however it ends.

A run fails if a test in it failed or errored, pytest exited non-zero, it
timed out, or a spinner outlived it (killed then, by its pid and creation
time).  A run that pytest refused -- exit status 4 and no test run: an
option it or starve.py does not take -- ends the runner as arguments it
cannot use.  The last line printed is the verdict, whatever happened; the
exit status is 1 if any run failed or the runs were cut short, 2 for
arguments it cannot use.  Windows only, as lowprio.py is.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
LOWPRIO = ROOT / "tools" / "lowprio.py"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import file_replace  # noqa: E402
import proc_guard  # noqa: E402

#: A process created so runs nothing until resumed (Windows).
CREATE_SUSPENDED = 0x00000004

#: pytest's exit status for options it, or a plugin, refused.
PYTEST_USAGE_ERROR = 4

#: Each mode: (GIL starvation, core starvation).
MODES = {"none": (False, False), "gil": (True, False), "cores": (False, True)}

#: Up to this many tests in all, and the summary lists every one.
LIST_ALL_UP_TO = 40


@dataclass
class Run:
    """One pytest process's run of the tests under one mode."""
    mode: str
    n: int
    stem: Path            #: its files are this plus .log, .lowprio.log, .report.jsonl
    wall: float = 0.0     #: seconds, start to end
    rc: int | None = None  #: pytest's exit status (through lowprio); None: timed out
    #: Each test it ran: node id -> (outcome, duration in seconds).
    tests: dict[str, tuple[str, float]] = field(default_factory=dict)
    left: int = 0         #: spinners still running after it, killed here

    def files(self) -> list[Path]:
        return [Path(f"{self.stem}{s}") for s in (".log", ".lowprio.log", ".report.jsonl")]

    def bad_tests(self) -> list[str]:
        return [t for t, (outcome, _) in self.tests.items() if outcome in ("failed", "error")]

    @property
    def failed(self) -> bool:
        return self.rc != 0 or self.left > 0 or bool(self.bad_tests())

    def why(self) -> str:
        """What went wrong, for a failed run."""
        parts = []
        if self.rc is None:
            parts.append("timed out")
        elif self.rc != 0 and not self.bad_tests():
            parts.append(f"pytest exited {self.rc}")
        bad = self.bad_tests()
        if bad:
            parts.append(f"{len(bad)} failed: {', '.join(bad)}")
        if self.left:
            parts.append(f"{self.left} spinners outlived it")
        return "; ".join(parts)


def starve_args(mode: str, interval: float, phases: str, spinners: int,
                cpu: int | None) -> list[str]:
    """starve.py's options for *mode*."""
    gil, cores = MODES[mode]
    args = []
    if gil:
        args += ["--starve-gil", "--starve-interval", str(interval), "--starve-phases", phases]
    if cores:
        args += ["--starve-cores", str(spinners)]
        if cpu is not None:
            args += ["--starve-cpu", str(cpu)]
    return args


def end_job(job) -> None:
    """End *job*, a run's kill-on-close job (``proc_guard.SessionJob``) --
    kill everything in it -- and wait up to 10 s for it all to be gone: a
    kill takes a moment, and the next run must not meet what is still
    dying of this one."""
    doomed = []
    for pid in job.pids():
        with contextlib.suppress(psutil.Error):
            doomed.append(psutil.Process(pid))
    job.end()
    psutil.wait_procs(doomed, timeout=10)


def kill_tree(proc: subprocess.Popen, job) -> None:
    """Kill run *proc* and all it started: everything in *job*, the run's
    job, however it was started and whatever became of its parent; or,
    should Windows have refused the run a job (None), what descends from
    *proc* now, each by its pid and creation time.  Waits up to 10 s for
    them to be gone, and raises TimeoutExpired should *proc* not be."""
    if job is not None:
        end_job(job)
    else:
        descendants = proc_guard.snapshot_descendants(proc.pid)
        doomed = [p for p in (d.running() for d in descendants) if p is not None]
        proc.kill()
        proc_guard.reap_descendants(descendants)
        psutil.wait_procs(doomed, timeout=10)
    proc.wait(10)


def read_report(path: Path) -> tuple[list[tuple[int, float]], dict[str, tuple[str, float]]]:
    """starve.py's report: the spinners' (pid, create time)s, and each test's
    (outcome, duration).  A line cut short -- the run killed as it wrote --
    is skipped."""
    spinners, tests = [], {}
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return spinners, tests
    for line in text.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if "spinners" in rec:
            spinners += [(int(pid), float(created)) for pid, created in rec["spinners"]]
        elif "test" in rec:
            tests[rec["test"]] = (rec["outcome"], float(rec["duration"]))
    return spinners, tests


def end_spinners(spinners: list[tuple[int, float]], grace: float = 5.0) -> int:
    """Kill each of *spinners*, (pid, create time)s, still running -- a
    process with its pid *and* its creation time, so never another that got
    the pid since -- once it has had *grace* seconds to go of itself (a
    job's kill takes a moment).  How many there were."""
    alive = [p for p in (proc_guard.Descendant(*s).running() for s in spinners)
             if p is not None]
    _, alive = psutil.wait_procs(alive, timeout=grace)
    for p in alive:
        # psutil checks the creation time again first.
        with contextlib.suppress(psutil.Error):
            p.kill()
    psutil.wait_procs(alive, timeout=10)
    return len(alive)


def run_once(run: Run, tests: list[str], extra: list[str], starve: list[str],
             timeout: float) -> None:
    """Run *tests* once, filling in *run*'s result."""
    log, lowlog, report = run.files()
    cmd = [sys.executable, str(LOWPRIO), "--log", str(lowlog), "--",
           sys.executable, "-m", "pytest", "-p", "tools.starve",
           "--starve-report", str(report), *starve, *tests, *extra]
    began = time.monotonic()
    with open(log, "wb") as out:
        # Put in its job before it runs a thing, so that nothing it starts
        # is started outside it.
        proc = subprocess.Popen(cmd, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT,
                                creationflags=CREATE_SUSPENDED)
        job = proc_guard.SessionJob.adopt(proc.pid)
    try:
        try:
            psutil.Process(proc.pid).resume()
            run.rc = proc.wait(timeout)
        except subprocess.TimeoutExpired:
            pass                            # run.rc stays None: timed out
        finally:
            run.wall = time.monotonic() - began
            if run.rc is None:              # timed out, or cut short
                kill_tree(proc, job)
        spinners, run.tests = read_report(report)
        run.left = end_spinners(spinners)
    finally:
        if job is not None:
            end_job(job)                    # what else the run left running


def _test_path(arg: str) -> str | None:
    """*arg*, a test as the caller named it from their own directory, as
    pytest run from the project's root should be given it; None if its file
    or directory does not exist."""
    path, sep, rest = arg.partition("::")
    p = Path(path)
    if not p.is_absolute():
        p = Path.cwd() / p
    if not p.exists():
        return None
    p = p.resolve()
    named = p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else str(p)
    return named + sep + rest


def _usage_error(message: str) -> int:
    print(f"stress: {message}", file=sys.stderr)
    return 2


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


def _secs(x: float | None) -> str:
    return "-" if x is None else f"{x:.2f} s"


def summarize(runs: list[Run], modes: list[str], list_all: bool) -> tuple[list[str], dict]:
    """The summary's lines, and the same as data (summary.json)."""
    data: dict = {"modes": {}, "tests": {}, "failed_runs": []}
    lines = []
    base: tuple[float | None, float | None] | None = None
    for mode in modes:
        mine = [r for r in runs if r.mode == mode]
        walls = [r.wall for r in mine]
        sums = [sum(d for _, d in r.tests.values()) for r in mine]
        wall, tests = _median(walls), _median(sums)
        failed = sum(r.failed for r in mine)
        data["modes"][mode] = {"runs": len(mine), "failed": failed,
                               "median_wall": wall, "median_tests": tests}
        line = (f"{mode:6} {failed} of {len(mine)} runs failed; a run took "
                f"{_secs(wall)}, its tests {_secs(tests)} (medians)")
        if base is None:
            base = (wall, tests)
        else:
            # Against a base too short to measure, a ratio is noise.
            ratios = [f"{what} x{now / was:.1f}"
                      for what, now, was in (("run", wall, base[0]), ("tests", tests, base[1]))
                      if now is not None and was is not None and was >= 0.05]
            if ratios:
                line += f"; against {modes[0]}: {', '.join(ratios)}"
        lines.append(line)

    names = sorted({t for r in runs for t in r.tests})
    for name in names:
        per = {}
        for mode in modes:
            ran = [r.tests[name] for r in runs if r.mode == mode and name in r.tests]
            durations = [d for outcome, d in ran if outcome != "skipped"]
            per[mode] = {
                "runs": sum(r.mode == mode for r in runs), "ran": len(ran),
                "passed": sum(o == "passed" for o, _ in ran),
                "failed": sum(o in ("failed", "error") for o, _ in ran),
                "skipped": sum(o == "skipped" for o, _ in ran),
                "median": _median(durations), "max": max(durations, default=None)}
        data["tests"][name] = per
    failing = [n for n in names if any(m["failed"] for m in data["tests"][n].values())]
    shown = names if list_all or len(names) <= LIST_ALL_UP_TO else failing
    if shown:
        lines.append("")
        lines.append("each test: passed/ran and median duration, per mode"
                     + ("" if shown is names else " -- those that failed"))
    for name in shown:
        lines.append(name)
        cells = []
        for mode, m in data["tests"][name].items():
            cell = f"{mode} {m['passed']}/{m['ran']} {_secs(m['median'])}"
            if m["failed"]:
                cell += f" (max {_secs(m['max'])})"
            if m["ran"] < m["runs"]:
                cell += f" [ran in {m['ran']} of {m['runs']} runs]"
            cells.append(cell)
        lines.append("    " + "    ".join(cells))

    bad = [r for r in runs if r.failed]
    if bad:
        lines.append("")
        lines.append("failed runs:")
    for r in bad:
        lines.append(f"  {r.stem.name}: {r.why()} -> {r.stem}.log")
        data["failed_runs"].append({"run": r.stem.name, "why": r.why(),
                                    "log": f"{r.stem}.log", "rc": r.rc,
                                    "failed": r.bad_tests(), "left": r.left})
    return lines, data


def _write_summary(out: Path, data: dict) -> None:
    """*data*, ``summarize``'s, as ``summary.json`` in *out*: written whole
    beside it and renamed over it, so that a runner killed meanwhile leaves
    the last one whole."""
    file_replace.write_whole(out / "summary.json", json.dumps(data, indent=1).encode("utf-8"))


def _verdict(runs: list[Run], modes: list[str], planned: int, out: Path | None,
             stopped: str | None) -> str:
    """The last line printed.  *stopped*: why the runs were cut short --
    "interrupted", or "stopped by the error above" -- or None."""
    counts = ", ".join(f"{m} {sum(r.failed for r in runs if r.mode == m)} of "
                       f"{sum(r.mode == m for r in runs)}" for m in modes)
    failed = sum(r.failed for r in runs)
    cut = f" ({stopped} after {len(runs)} of {planned})" if stopped else ""
    if failed:
        return (f"stress: FAILED -- {failed} of {len(runs)} runs failed{cut} "
                f"({counts}); their output is in {out}")
    if stopped:
        word = "INTERRUPTED" if stopped == "interrupted" else "STOPPED"
        return (f"stress: {word} -- {len(runs)} of {len(runs)} runs passed{cut} "
                f"({counts}); the output is in {out}")
    return f"stress: ok -- {len(runs)} of {len(runs)} runs passed ({counts})"


def main(argv: list[str]) -> int:
    if "--" in argv:
        at = argv.index("--")
        argv, extra = argv[:at], argv[at + 1:]
    else:
        extra = []
    ap = argparse.ArgumentParser(prog="stress.py", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tests", nargs="+", metavar="TEST")
    ap.add_argument("--mode", action="append", default=None)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--interval", type=float, default=0.2)
    ap.add_argument("--phases", default="call")
    ap.add_argument("--spinners", type=int, default=6)
    ap.add_argument("--cpu", type=int, default=None)
    ap.add_argument("--timeout", type=float, default=3600.0)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--keep-all", action="store_true")
    ap.add_argument("--list-all", action="store_true")
    opts = ap.parse_args(argv)

    modes = []
    for given in opts.mode or ["gil"]:
        for mode in filter(None, given.split(",")):
            if mode not in MODES:
                return _usage_error(f"no mode {mode!r}: one of {', '.join(MODES)}")
            if mode not in modes:
                modes.append(mode)
    if not modes:
        return _usage_error(f"--mode names no mode: one or more of {', '.join(MODES)}")
    if opts.runs < 1:
        return _usage_error("--runs must be 1 or more")
    if not opts.timeout > 0:
        return _usage_error(f"--timeout must be above 0, not {opts.timeout}")
    if any(MODES[m][1] for m in modes) and opts.spinners < 1:
        return _usage_error("--spinners must be 1 or more for cores")
    tests = []
    for given in opts.tests:
        named = _test_path(given)
        if named is None:
            return _usage_error(f"no such test file or directory: {given}")
        tests.append(named)

    if opts.out is None:
        out = Path(tempfile.gettempdir()) / (
            f"orchestrator2-stress-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}")
    else:
        out = opts.out.resolve()
        if out.exists() and any(out.iterdir()):
            return _usage_error(f"--out {out} is not empty")
    out.mkdir(parents=True, exist_ok=True)

    planned = opts.runs * len(modes)
    print(f"stress: {planned} runs ({opts.runs} of each of {', '.join(modes)}) of "
          f"{' '.join(tests)}{' -- ' + ' '.join(extra) if extra else ''}; "
          f"output in {out}", flush=True)
    runs: list[Run] = []
    under_way: Run | None = None
    stopped: str | None = None
    try:
        for n in range(1, opts.runs + 1):
            for mode in modes:
                run = under_way = Run(mode, n, out / f"{mode}-{n}")
                run_once(run, tests, extra,
                         starve_args(mode, opts.interval, opts.phases, opts.spinners,
                                     opts.cpu),
                         opts.timeout)
                under_way = None
                if run.rc == PYTEST_USAGE_ERROR and not run.tests:
                    # So would every run.
                    log = run.files()[0]
                    print(log.read_text(encoding="utf-8", errors="replace").strip(),
                          file=sys.stderr)
                    return _usage_error(f"pytest refused the arguments, as above (exit "
                                        f"{run.rc}); its output is in {log}")
                runs.append(run)
                counts = {o: sum(oc == o for oc, _ in run.tests.values())
                          for o in ("passed", "failed", "error", "skipped")}
                said = ", ".join(f"{c} {o}" for o, c in counts.items() if c) or "no tests"
                print(f"[{len(runs)}/{planned}] {mode} run {n}: {said} in {run.wall:.1f} s"
                      + (f" -- FAILED: {run.why()}" if run.failed else ""), flush=True)
                if not run.failed and not opts.keep_all:
                    for f in run.files():
                        f.unlink(missing_ok=True)
                _write_summary(out, summarize(runs, modes, opts.list_all)[1])
    except KeyboardInterrupt:
        stopped = "interrupted"
    except Exception:
        traceback.print_exc()
        stopped = "stopped by the error above"
    if stopped:
        said = (f"; {under_way.stem.name}, the run under way, is not counted, and its "
                f"output is kept" if under_way is not None else "")
        print(f"stress: {stopped}{said}", flush=True)

    lines, data = summarize(runs, modes, opts.list_all)
    print()
    print("\n".join(lines))
    failed = any(r.failed for r in runs)
    if failed or stopped or opts.keep_all or opts.out is not None:
        try:
            _write_summary(out, data)
        except OSError as exc:              # the verdict is printed all the same
            print(f"stress: could not write the summary: {exc}", file=sys.stderr)
        kept: Path | None = out
    else:
        shutil.rmtree(out, ignore_errors=True)
        kept = None
    print(_verdict(runs, modes, planned, kept, stopped), flush=True)
    return 1 if failed or stopped else 0


def cli(argv: list[str]) -> int:
    # Node ids can carry what the console's code page cannot print.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    return main(argv)


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
