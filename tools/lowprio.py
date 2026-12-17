"""Run a command at idle CPU priority, very low I/O priority and very low
memory priority, and keep its whole process tree there.

    python tools/lowprio.py [--log FILE] -- command args...

For the heavy jobs of working on this project -- the suite, a mutation sweep,
a browser measurement, a review -- on a machine busy with other work: they
take what the other work leaves.  The child is created IDLE_PRIORITY_CLASS
(which Windows passes on to what it starts), and a watcher sets every
process in the tree -- grandchildren too: node, Chromium, pytest's
subprocesses -- to idle CPU, very low I/O and very low memory priority as
soon as it sees it, and again if one raises its own (Chromium's GPU process
does).  With --log, appends what it set on each process, and the exit code.
The command's exit code is this one's.  Windows only.
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
import time

import psutil

PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ProcessMemoryPriority = 0
MEMORY_PRIORITY_VERY_LOW = 1

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _MemPrio(ctypes.Structure):
    _fields_ = [("MemoryPriority", ctypes.c_ulong)]


def _memory_priority(pid: int) -> bool:
    """Set process *pid*'s memory priority very low; whether it took."""
    h = _k32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION,
                         False, pid)
    if not h:
        return False
    try:
        info = _MemPrio(MEMORY_PRIORITY_VERY_LOW)
        return bool(_k32.SetProcessInformation(h, ProcessMemoryPriority,
                                               ctypes.byref(info), ctypes.sizeof(info)))
    finally:
        _k32.CloseHandle(h)


def lower(p: psutil.Process) -> str:
    """Lower *p* in all three; what was set, or failed, as a line for the log."""
    out = []
    try:
        p.nice(psutil.IDLE_PRIORITY_CLASS)
        out.append(f"cpu={p.nice()}")
    except psutil.Error as e:
        out.append(f"cpu-failed:{type(e).__name__}")
    try:
        p.ionice(psutil.IOPRIO_VERYLOW)
        out.append(f"io={p.ionice()}")
    except psutil.Error as e:
        out.append(f"io-failed:{type(e).__name__}")
    out.append("mem=verylow" if _memory_priority(p.pid) else "mem-failed")
    return " ".join(out)


def main() -> int:
    args = sys.argv[1:]
    log_path = None
    if args[:1] == ["--log"]:
        if len(args) < 2 or args[1] == "--":
            print(__doc__, file=sys.stderr)
            return 2
        log_path, args = args[1], args[2:]
    if args[:1] == ["--"]:
        args = args[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    me = psutil.Process()
    lines = [f"self {me.pid}: {lower(me)}"]
    proc = subprocess.Popen(args, creationflags=subprocess.IDLE_PRIORITY_CLASS)
    seen: set[tuple[int, float]] = set()
    # How often each process raised itself again: said once in the log, with
    # its count at the end -- a process that keeps doing it, or one that can
    # be read but not lowered, would add a line a sweep for the job's life.
    raised: dict[tuple[int, float], int] = {}
    lowered: set[tuple[int, float]] = set()
    stop = threading.Event()

    def sweep() -> None:
        try:
            root = psutil.Process(proc.pid)
            procs = [root] + root.children(recursive=True)
        except psutil.Error:
            return
        for p in procs:
            try:
                key = (p.pid, p.create_time())
                if key in seen:
                    # A process can raise its own priority after we lowered
                    # it (Chromium's GPU process does): lower it again.  One
                    # we could not lower is no such process: it stays as it
                    # was, said once, when it was first seen.
                    was = p.nice()
                    if key in lowered and was != psutil.IDLE_PRIORITY_CLASS:
                        done = lower(p)
                        raised[key] = raised.get(key, 0) + 1
                        if raised[key] == 1:
                            lines.append(f"{p.pid} {p.name()} raised itself to {was}: {done}")
                    continue
                seen.add(key)
                lines.append(f"{p.pid} {p.name()}: {lower(p)}")
                if p.nice() == psutil.IDLE_PRIORITY_CLASS:
                    lowered.add(key)
            except psutil.Error:
                continue

    def watch() -> None:
        while not stop.is_set():
            sweep()
            stop.wait(0.3)

    t = threading.Thread(target=watch, daemon=True)
    t.start()
    rc = proc.wait()
    stop.set()
    t.join(2)
    lines.extend(f"{pid} raised itself {n} times in all"
                 for (pid, _created), n in raised.items() if n > 1)
    lines.append(f"exit {rc}")
    if log_path:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(time.strftime("--- %H:%M:%S ") + " ".join(args)[:300] + "\n")
            f.write("\n".join(lines) + "\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
