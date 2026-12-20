"""Tie the ``claude`` CLI subprocesses to this server's lifetime.

Two independent safety nets against the same failure: **two live agents
driving one session, and one repo, at the same time.**

Why this exists
---------------
The SDK spawns ``claude.exe`` as a child process. On Windows, killing a
parent does *not* kill its children — there is no automatic process-tree
teardown — so every server that dies leaves its ``claude.exe`` children
running, still resumed on their sessions, still editing files and making
commits. Nothing in the server tracks them afterwards (they belong to no
``SessionRuntime``), so they're invisible to the lobby.

This was observed in the wild: a server process was killed, its
``claude.exe --resume 7baa01e0…`` child survived for **four days**, burning
4.4 CPU-hours in the `os` repo. When a new server later resumed that same
session, two agents were committing to one repo and appending to one 548 MB
session JSONL. The surviving agent noticed HEAD advancing under it and files
growing while it made no edits.

The two nets
------------
1. :func:`install_process_reaper` — put this process in a Windows **Job
   Object** with ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``. Children inherit
   job membership, so when this process dies *by any means* — clean exit,
   crash, ``taskkill /F`` — the kernel closes the last job handle and
   terminates every ``claude.exe`` under it. This is the only mechanism that
   survives a hard kill, because no shutdown handler runs for one.

   The job also sets ``JOB_OBJECT_LIMIT_BREAKAWAY_OK`` so processes that are
   *supposed* to outlive us (notably the ⟳ Restart replacement server) can
   opt out with :data:`CREATE_BREAKAWAY_FROM_JOB`.  MSYS takes that as leave
   to break away every native program Git Bash starts, which is why each
   session's CLI runs in a job of its own that does not allow it
   (:class:`SessionJob`): ending the session ends what it started.

2. :func:`find_foreign_claude_for_session` — detect a ``claude`` process that
   is already holding a given session id and is **not** part of our own
   process tree: by the session it advertises, else by the ``--resume`` on
   its command line.  That catches orphans which already existed before the
   reaper was installed, and a second hub started behind our back.  The
   caller refuses to connect rather than becoming the second writer.

Non-Windows is a no-op: this is a Windows-specific hazard and orchestrator2
is a Windows app. On POSIX the equivalent would be a process group plus
``prctl(PR_SET_PDEATHSIG)``; not implemented.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from typing import NamedTuple

log = logging.getLogger(__name__)

# Pass to subprocess ``creationflags`` for a child that must OUTLIVE this
# server (the restart replacement).  Without it the child inherits our job
# and dies with us — which would silently break ⟳ Restart.
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

# Win32 constants.
_JobObjectExtendedLimitInformation = 9
_JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

# The job handle is held for the process lifetime *on purpose*: KILL_ON_JOB_CLOSE
# fires when the LAST handle closes, so dropping this would kill our own
# children immediately.  Module-global so the GC can never collect it.
_job_handle: int | None = None
_reaper_installed = False


if sys.platform == "win32":
    from ctypes import wintypes

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),          # ULONG_PTR
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]


def install_process_reaper() -> bool:
    """Assign this process to a kill-on-close Job Object.

    Every process spawned from here on (the SDK's ``claude.exe``, and in turn
    its own ``bash.exe`` tool subprocesses) inherits the job, so the whole
    tree is torn down by the kernel when this process dies — however it dies.

    Returns True when the reaper is active. Failure is logged and tolerated:
    a server that can't create a job object should still run, just without
    the guarantee.
    """
    global _job_handle, _reaper_installed

    if sys.platform != "win32":
        log.debug("process reaper: not Windows — skipped")
        return False
    if _reaper_installed:
        return True

    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetCurrentProcess.argtypes = []

        job = k32.CreateJobObjectW(None, None)
        if not job:
            log.warning("process reaper: CreateJobObject failed (err=%d) — "
                        "orphaned claude.exe processes are possible if this "
                        "server is killed", ctypes.get_last_error())
            return False

        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = (
            _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | _JOB_OBJECT_LIMIT_BREAKAWAY_OK
        )
        if not k32.SetInformationJobObject(
                job, _JobObjectExtendedLimitInformation,
                ctypes.byref(info), ctypes.sizeof(info)):
            log.warning("process reaper: SetInformationJobObject failed "
                        "(err=%d)", ctypes.get_last_error())
            return False

        if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
            # Most likely cause: we're already inside a job that forbids
            # breakaway and nesting isn't available.  Not fatal.
            log.warning("process reaper: AssignProcessToJobObject failed "
                        "(err=%d) — already in a restrictive job? child "
                        "claude.exe processes may outlive this server",
                        ctypes.get_last_error())
            return False

        _job_handle = job
        _reaper_installed = True
        log.info("process reaper: active — claude.exe children will be killed "
                 "with this server (pid %d)", os.getpid())
        return True
    except Exception:
        log.exception("process reaper: install failed")
        return False


def breakaway_flags() -> int:
    """``creationflags`` bits for a child that must outlive this server.

    Zero when no reaper is installed, so callers can add it unconditionally.
    """
    return CREATE_BREAKAWAY_FROM_JOB if _reaper_installed else 0


# ---------------------------------------------------------------------------
# One job per session
# ---------------------------------------------------------------------------

_JobObjectBasicProcessIdList = 3
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_k32_cache = None


def _kernel32():
    """kernel32 with the job functions' prototypes declared (Windows only)."""
    global _k32_cache
    if _k32_cache is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        H, D, B = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        for name, res, args in (
            ("CreateJobObjectW", H, [wintypes.LPVOID, wintypes.LPCWSTR]),
            ("SetInformationJobObject", B, [H, ctypes.c_int, wintypes.LPVOID, D]),
            ("QueryInformationJobObject", B,
             [H, ctypes.c_int, wintypes.LPVOID, D, ctypes.POINTER(D)]),
            ("AssignProcessToJobObject", B, [H, H]),
            ("OpenProcess", H, [D, B, D]),
            ("CloseHandle", B, [H]),
        ):
            fn = getattr(k32, name)
            fn.restype, fn.argtypes = res, args
        _k32_cache = k32
    return _k32_cache


class SessionJob:
    """A job holding one session's ``claude.exe`` and everything it starts.

    Ending a session (``SDKBridge.disconnect``) used to find what to kill by
    walking the CLI's process tree, and two things hide from that walk.  Found
    2026-10-09, after a QEMU started by OS A's fast boot ran on after OS A was
    closed, until Windows restarted three minutes later:

    * **A program Git Bash backgrounds** (``qemu ... &``) ends up under a bash
      whose parent has exited, so its parent chain no longer reaches the CLI.
    * **A native program Git Bash starts breaks away** from any job that
      allows it -- MSYS asks for ``CREATE_BREAKAWAY_FROM_JOB`` whenever it
      may -- and the hub's job allows it, so that ⟳ Restart's replacement can
      outlive the hub.  So such a program survived even the hub's own exit.

    A job is blind to neither: membership is inherited when a process is
    created and kept whatever happens to its parent, and this job does not
    allow breakaway, so MSYS does not ask for it.  The CLI joins as soon as it
    is connected, everything it starts from then on is in the job, and
    :meth:`end` kills the lot.  What the CLI started before joining -- its MCP
    servers, during the handshake -- is not in it; the tree walk still covers
    that.  The job nests inside the hub's, so the hub's exit still takes
    everything in it.
    """

    def __init__(self, handle: int, pid: int) -> None:
        self._handle: int | None = handle
        self.pid = pid

    @classmethod
    def adopt(cls, pid: int | None) -> "SessionJob | None":
        """Put *pid* (a CLI just connected) in a job of its own.

        None when that cannot be done -- not Windows, no pid, or the OS
        refused -- and the session then runs as before, with only the tree
        walk to clean up after it.  Logged, never raised: a session must not
        fail to start for want of this.
        """
        if sys.platform != "win32" or not isinstance(pid, int) or pid <= 0:
            return None
        try:
            k32 = _kernel32()
            job = k32.CreateJobObjectW(None, None)
            if not job:
                log.warning("session job: CreateJobObject failed (err=%d)",
                            ctypes.get_last_error())
                return None
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            # Kill on close, and deliberately NOT breakaway-ok: see above.
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            proc = None
            try:
                if not k32.SetInformationJobObject(
                        job, _JobObjectExtendedLimitInformation,
                        ctypes.byref(info), ctypes.sizeof(info)):
                    raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
                # A pid that is gone opens as NULL, which the assignment
                # refuses: one check covers both.
                proc = k32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE,
                                       False, pid)
                if not k32.AssignProcessToJobObject(job, proc):
                    raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")
            except OSError as exc:
                log.warning("session job: could not put claude.exe pid %d in a "
                            "job (%s, err=%s) -- its background processes are "
                            "covered only by the process-tree walk", pid,
                            exc.strerror, exc.errno)
                k32.CloseHandle(job)
                return None
            finally:
                if proc:
                    k32.CloseHandle(proc)
            return cls(job, pid)
        except Exception:
            log.exception("session job: setup failed for pid %s", pid)
            return None

    def pids(self) -> list[int]:
        """The processes in the job now; [] if it is ended or unreadable."""
        if self._handle is None:
            return []

        class _IdList(ctypes.Structure):
            _fields_ = [("NumberOfAssignedProcesses", wintypes.DWORD),
                        ("NumberOfProcessIdsInList", wintypes.DWORD),
                        ("ProcessIdList", ctypes.c_size_t * 4096)]

        ids = _IdList()
        ok = _kernel32().QueryInformationJobObject(
            self._handle, _JobObjectBasicProcessIdList, ctypes.byref(ids),
            ctypes.sizeof(ids), None)
        if not ok and ctypes.get_last_error() != 234:     # ERROR_MORE_DATA
            return []
        return [int(ids.ProcessIdList[i])
                for i in range(min(ids.NumberOfProcessIdsInList, 4096))]

    def end(self) -> int:
        """Kill everything still in the job and release it.  Idempotent.

        Returns how many processes were still in it -- what the tree walk
        missed, when called after it.  Closing the job's only handle is the
        kill: the job is kill-on-close, and nothing else holds a handle to it.
        """
        if self._handle is None:
            return 0
        left = len(self.pids())
        _kernel32().CloseHandle(self._handle)
        self._handle = None
        return left


# ---------------------------------------------------------------------------
# Duplicate-session detection
# ---------------------------------------------------------------------------

class DuplicateSessionError(RuntimeError):
    """Another Claude process is already resuming this session.

    Deliberately *not* retryable: the connect loop's exponential backoff is
    for transient failures, and hammering a duplicate 10 times just delays a
    message the user has to act on (kill the other process).
    """

    def __init__(self, session_id: str, procs: list["ClaudeProc"]) -> None:
        self.session_id = session_id
        self.procs = procs
        super().__init__(describe_duplicates(session_id, procs))


class ClaudeProc(NamedTuple):
    """A ``claude`` CLI process found resuming some session."""

    pid: int
    started: str        # human-readable local time, "" if unavailable
    cmdline: str


def _own_tree_pids() -> set[int]:
    """PIDs of this process and all its descendants."""
    import psutil

    me = psutil.Process()
    pids = {me.pid}
    try:
        for child in me.children(recursive=True):
            pids.add(child.pid)
    except psutil.Error:
        pass
    return pids


class Descendant(NamedTuple):
    """A process to reap later, pinned by identity — see :func:`snapshot_descendants`."""

    pid: int
    created: float      # process creation time; guards against PID reuse

    def running(self):
        """The process this pins, as a ``psutil.Process``, if it still runs:
        the one with its pid *and* its creation time, never another that got
        the pid since.  None when it has gone."""
        import psutil

        try:
            p = psutil.Process(self.pid)
            return p if abs(p.create_time() - self.created) <= 0.001 else None
        except (psutil.Error, ValueError, OSError):
            # ValueError: psutil rejects a non-positive pid outright.
            return None


def snapshot_descendants(pid: int) -> list[Descendant]:
    """Record every descendant of *pid*, for reaping once *pid* is gone.

    Must be called while *pid* is still **alive**: the parent links that make
    the tree walkable disappear with it, and an orphan's ``ppid`` then points
    at a dead (or, worse, recycled) pid. So we capture identities up front and
    kill from the list afterwards.

    Each entry carries the creation time as well as the pid. Windows recycles
    pids aggressively, and there is a real window here — between the snapshot
    and the reap, ``claude.exe`` exits and its pid becomes available. Killing
    on pid alone could shoot an unrelated process that happened to inherit the
    number.
    """
    import psutil

    out: list[Descendant] = []
    try:
        for p in psutil.Process(pid).children(recursive=True):
            try:
                out.append(Descendant(p.pid, p.create_time()))
            except psutil.Error:
                continue
    except (psutil.Error, ValueError, OSError):
        # ValueError: psutil rejects a non-positive pid outright.  Cleanup is
        # best-effort — never let it propagate into the disconnect path.
        return []
    return out


def snapshot_process(pid: int) -> Descendant | None:
    """Pin *pid*'s identity so it can be killed later, safely.

    Same PID-reuse guard as :func:`snapshot_descendants`, for the one process
    that function deliberately excludes: ``claude.exe`` itself. The SDK is
    *supposed* to terminate it on disconnect, but "supposed to" is not a
    guarantee we can check afterwards without having recorded who it was —
    by then the pid may belong to something else entirely.

    Returns None when the process is already gone, which is the good case.
    """
    import psutil

    try:
        p = psutil.Process(pid)
        return Descendant(p.pid, p.create_time())
    except (psutil.Error, ValueError, OSError):
        return None


def private_bytes(pid: int) -> int | None:
    """Private (non-shareable) committed bytes of *pid*, or None if unknown.

    On Windows this is ``PROCESS_MEMORY_COUNTERS_EX.PrivateUsage`` — the same
    counter PowerShell exposes as ``PrivateMemorySize64`` and Task Manager as
    "Commit size".  It is the number that matters for the CLI leak the bridge
    recycles on: the charge is against the system-wide **commit limit**, and a
    process can hold hundreds of GiB of it while its working set stays at a
    couple of GiB, because reserved-but-untouched commit lives neither in RAM
    nor in the pagefile.  Working set therefore cannot see this leak at all.

    Elsewhere psutil's ``pmem`` has no ``private`` field, so we fall back to
    RSS.  That measures something genuinely different (resident, shareable
    pages included), but it is the closest available "how big has this process
    got" signal, and the recycle policy only ever compares it against its own
    post-connect baseline.

    Returns None when the process is gone or unreadable — callers treat that
    as "no measurement", never as zero.
    """
    # psutil happily reports pid 0 on Windows (the System Idle Process), which
    # is a meaningless 60 KB answer rather than the error it should be.
    if not isinstance(pid, int) or pid <= 0:
        return None
    try:
        import psutil
    except ImportError:
        return None
    try:
        mi = psutil.Process(pid).memory_info()
    except (psutil.Error, ValueError, OSError):
        return None
    val = getattr(mi, "private", None)
    if val is None:
        val = getattr(mi, "rss", None)
    return int(val) if isinstance(val, (int, float)) else None


def reap_descendants(snapshot: list[Descendant]) -> int:
    """Kill whichever snapshotted processes are still alive. Returns the count.

    Used after the SDK tears down a ``claude.exe``: the CLI is killed with
    ``TerminateProcess``, which on Windows leaves *its* children — the stdio
    MCP servers, each a ``cmd.exe`` → ``npx`` → ``cmd.exe`` → server stack —
    running forever under a still-live hub.

    Killing them is unambiguously safe: a stdio MCP server talks to exactly
    one client over the pipes it was born with, so once that client is dead
    the process can never serve anyone again. (Remote HTTP/SSE MCP servers are
    not our children and are never touched by this.)
    """
    import psutil

    killed = 0
    for d in snapshot:
        p = d.running()         # None too for a pid recycled since
        if p is None:
            continue
        try:
            p.kill()
            killed += 1
        except (psutil.Error, OSError):
            continue            # gone meanwhile, or not ours to kill
    return killed


def _resumed_session(argv: list[str]) -> str | None:
    """The session a ``claude`` command line resumes, or None.

    The SDK passes ``--resume=<id>``, one argument
    (``_internal/transport/subprocess_cli.py``: the CLI declares ``--resume``
    with an *optional* value, so in two tokens a dash-leading value would be
    read as a flag of its own).  A terminal user types ``--resume <id>`` or
    ``-r <id>``.  The scan matched only the two-token form, so from the day
    the SDK switched it saw no session any hub had opened: the lobby listed
    sessions running in another hub as *recent*, and the duplicate guard let
    a second agent open on top of one (found 2026-10-09).

    Matched as arguments, never as a substring of the joined line, so an id
    that merely appears in a prompt or a path is not a match.  In the
    two-token form a dash-leading next token is a flag, as the CLI reads it.
    """
    for i, arg in enumerate(argv):
        for flag in ("--resume", "-r"):
            if arg.startswith(flag + "="):
                return arg[len(flag) + 1:] or None
            if arg == flag and i + 1 < len(argv) and not argv[i + 1].startswith("-"):
                return argv[i + 1]
    return None


#: Seconds between 1601-01-01 (a Windows FILETIME's epoch) and 1970-01-01.
_FILETIME_EPOCH_OFFSET = 11644473600


def _config_dirs() -> list:
    """Every Claude account directory on this machine, for the advertisements.

    ``copy_session`` is the lobby's own discovery (stdlib only, imported here
    lazily so this module stays importable on its own); without it, the
    default account and this process's (``account.account_dir``).
    """
    from pathlib import Path
    try:
        from copy_session import discover_claude_dirs
        return list(discover_claude_dirs())
    except Exception:
        from account import account_dir
        dirs = [Path.home() / ".claude"]
        own = account_dir()
        if own not in dirs:
            dirs.append(own)
        return dirs


def _advertised_sessions(dirs=None) -> dict[int, str]:
    """``{pid: session_id}`` for every live CLI advertising itself.

    Each running ``claude`` writes ``<config>/sessions/<pid>.json`` naming its
    ``sessionId``; that is how peers find each other (``agent_comms`` mirrors
    them across accounts).  It names the session whatever the command line
    says -- a fresh session has no ``--resume`` at all, and a session picked
    from the terminal's menu has none either -- so it catches holders the
    command line cannot.

    A CLI that crashed leaves its file behind, and Windows reuses pids, so an
    entry counts only while its pid is a live ``claude`` process created at the
    advertised ``procStart`` (a FILETIME; measured equal to psutil's creation
    time to the millisecond).  Best effort: anything unreadable is skipped.
    """
    import json

    try:
        import psutil
    except ImportError:
        return {}
    out: dict[int, str] = {}
    for d in (dirs if dirs is not None else _config_dirs()):
        try:
            files = list((d / "sessions").glob("*.json"))
        except OSError:
            continue
        for f in files:
            try:
                ad = json.loads(f.read_text(encoding="utf-8"))
                pid, sid = ad.get("pid"), ad.get("sessionId")
                if not isinstance(pid, int) or not isinstance(sid, str) or not sid:
                    continue
                if pid in out:
                    continue          # the same CLI, mirrored into another account
                p = psutil.Process(pid)
                if not p.name().lower().startswith("claude"):
                    continue
                started = int(ad.get("procStart")) / 1e7 - _FILETIME_EPOCH_OFFSET
                if abs(p.create_time() - started) > 1.0:
                    continue          # the pid now belongs to another process
                out[pid] = sid
            except (psutil.Error, OSError, ValueError, TypeError, AttributeError):
                continue
    return out


def _is_session_fork(argv: list[str]) -> bool:
    """Whether this ``claude`` invocation is a throwaway fork, not a holder.

    ``--fork-session`` makes the CLI resume a conversation and then write to a
    **new** session id, so it never touches the transcript it read.  It is
    therefore not "something else driving that conversation", which is the
    entire thing the foreign-holder scan exists to detect.  Counting it would
    make a session look held elsewhere for the seconds an aside takes to
    answer -- and the scan is what stops a session opening, so a false positive
    is not cosmetic.

    orchestrator2's own ``/btw`` forks exactly this way (see :mod:`btw`), and
    the SDK passes the flag literally: ``cmd.append("--fork-session")`` in
    ``_internal/transport/subprocess_cli.py``.  A fork started by *another*
    hub is skipped too, and should be: it is equally harmless to us.
    """
    return "--fork-session" in argv


class ForeignScanFailed(RuntimeError):
    """The process scan could not look: psutil is missing, or the walk itself
    failed.  Raised only to a caller that asked for it (``strict``)."""


def find_foreign_claude_for_session(session_id: str, *,
                                    strict: bool = False) -> list[ClaudeProc]:
    """Find ``claude`` processes resuming *session_id* outside our own tree.

    A match means something else is already driving that conversation — an
    orphan from a killed server, a second hub, or a ``claude --resume`` the
    user started in a terminal. Connecting anyway would put two agents on one
    session file and one working tree.

    Returns [] when nothing matches, when *session_id* is falsy, or when the
    scan can't run (psutil missing). A best-effort detector must never be the
    reason a session won't start, so every failure is a silent [] -- unless
    *strict*, for a caller about to destroy the session, to whom "could not
    look" is not "nobody has it": then ``ForeignScanFailed`` is raised.
    """
    if not session_id:
        return []
    found: list[ClaudeProc] = []
    for pid, sid, argv, created in _foreign_holders(strict=strict):
        if sid != session_id:
            continue
        found.append(ClaudeProc(pid=pid, started=_started_text(created),
                                cmdline=" ".join(argv)))
    return found


def _started_text(created) -> str:
    try:
        import datetime
        return datetime.datetime.fromtimestamp(created).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def _foreign_holders(dirs=None, *, strict: bool = False):
    """``(pid, session_id, argv, create_time)`` for each ``claude`` process
    outside our own tree that holds a session.

    One process walk.  The session is the one the process advertises
    (:func:`_advertised_sessions`), else the one its command line resumes
    (:func:`_resumed_session`): the advertisement is what it is in *now*, and
    the only source at all for a session started fresh.  A ``--fork-session``
    process is skipped whatever it advertises (:func:`_is_session_fork`).

    Best effort throughout: a failure yields fewer holders, never an
    exception, and a session missing here is treated as not running
    elsewhere -- what the callers did before this existed.  Unless *strict*:
    then a scan that cannot run, or whose walk fails, raises
    ``ForeignScanFailed``.  A single process that vanishes or may not be read
    is skipped either way.
    """
    try:
        import psutil
    except ImportError:
        if strict:
            raise ForeignScanFailed("psutil is not installed") from None
        log.debug("foreign-holder scan: psutil not installed — skipped")
        return
    try:
        mine = _own_tree_pids()
        advertised = _advertised_sessions(dirs)
        procs = list(psutil.process_iter(["pid", "name", "cmdline", "create_time"]))
    except Exception as exc:
        if strict:
            raise ForeignScanFailed(f"the process scan failed: {exc}") from exc
        return
    for proc in procs:
        try:
            pid = proc.info["pid"]
            if pid in mine:
                continue
            if not (proc.info.get("name") or "").lower().startswith("claude"):
                continue
            argv = proc.info.get("cmdline") or []
            # A fork reads this conversation but writes to a new id, so it is
            # not holding anything.  See _is_session_fork.
            if _is_session_fork(argv):
                continue
            sid = advertised.get(pid) or _resumed_session(argv)
            if sid:
                yield pid, sid, argv, proc.info.get("create_time")
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        except Exception:
            continue


def map_foreign_session_holders() -> dict[str, ForeignHolder]:
    """Every session currently held by a ``claude`` outside our own tree.

    Same detection and exclusion rules as
    :func:`find_foreign_claude_for_session`, but as **one** process scan
    producing ``{session_id: ForeignHolder}`` instead of a scan per id.  That
    difference is the whole point: the lobby needs to classify up to forty
    sessions on every refresh, and forty full ``process_iter`` walks per
    refresh is not a thing anyone can ship.

    Parent lookups (which give the hub's port, and cost a ``net_connections``
    call apiece) are done once per *holder*, not once per session, and only for
    processes we actually matched.

    Best-effort throughout: any failure yields a smaller map, never an
    exception.  A session missing from the map is simply treated as not
    running elsewhere, which is the pre-existing behaviour.
    """
    try:
        import psutil
    except ImportError:
        return {}

    # pid -> (server_pid, port), so two sessions under one hub cost one lookup.
    parent_cache: dict[int, tuple[int | None, int | None]] = {}

    def _hub_of(pid: int) -> tuple[int | None, int | None]:
        if pid in parent_cache:
            return parent_cache[pid]
        server_pid = port = None
        try:
            parent = psutil.Process(pid).parent()
            if parent is not None:
                cmd = " ".join(parent.cmdline() or [])
                # Only one of *our* servers is a focusable hub; a terminal
                # `claude --resume` has a shell/OS parent with no port.
                if "server.py" in cmd:
                    server_pid = parent.pid
                    port = _listening_port_of(parent)
        except Exception:
            pass
        parent_cache[pid] = (server_pid, port)
        return server_pid, port

    out: dict[str, ForeignHolder] = {}
    for pid, sid, _argv, created in _foreign_holders():
        if sid in out:
            continue              # first holder wins, as elsewhere
        server_pid, port = _hub_of(pid)
        out[sid] = ForeignHolder(pid, _started_text(created), server_pid, port)
    return out


def describe_duplicates(session_id: str, procs: list[ClaudeProc]) -> str:
    """User-facing explanation of a refused connect."""
    lines = [
        f"Refusing to resume session {session_id[:8]}… — another Claude "
        f"process is already running it.",
        "",
        "Two agents on one session would share a session file and a working "
        "tree, and would commit over each other.",
        "",
        "Already running:",
    ]
    for p in procs:
        when = f", started {p.started}" if p.started else ""
        lines.append(f"  • PID {p.pid}{when}")
    lines += [
        "",
        "This is usually an orphan left behind when a server was killed "
        "(killing the server doesn't kill its claude.exe children on Windows; "
        "newer servers install a job object so it can't happen again).",
        "",
        f"Kill it with:  taskkill /PID {procs[0].pid} /T /F",
        "…then reconnect with /connect. To start anyway (you'll get two "
        "agents on one session), relaunch with --allow-duplicate-session.",
    ]
    return "\n".join(lines)


class ForeignHolder(NamedTuple):
    """A foreign ``claude`` holding a session, enriched with its hub window.

    ``port`` is the TCP port the orchestrator2 server that *owns* the holding
    process is listening on — i.e. the hub whose browser window is already
    driving the session, so the UI can offer to focus it instead of forking a
    doomed duplicate.  It is ``None`` when the holder is not a focusable hub
    child: a bare ``claude --resume`` in a terminal, an orphan whose parent
    server has died, or a process whose connections we can't read.
    """

    holder_pid: int
    started: str
    server_pid: int | None
    port: int | None


def _listening_port_of(proc) -> int | None:
    """First TCP port *proc* is LISTENing on, or None if none/unreadable.

    Best-effort: ``net_connections`` can raise ``AccessDenied`` on Windows, and
    the attribute was renamed from ``connections`` in psutil 6 — both degrade to
    None rather than raising, since this only gates an optional UI affordance.
    """
    try:
        import psutil
    except Exception:
        return None
    getter = getattr(proc, "net_connections", None) or getattr(proc, "connections", None)
    if getter is None:
        return None
    try:
        conns = getter(kind="inet")
    except Exception:
        return None
    for c in conns:
        try:
            if c.status == psutil.CONN_LISTEN and c.laddr:
                return int(c.laddr.port)
        except Exception:
            continue
    return None


def find_foreign_session_holder(session_id: str) -> ForeignHolder | None:
    """First foreign holder of *session_id*, plus its hub port when findable.

    Built on :func:`find_foreign_claude_for_session` (same exclusion rules).
    Best-effort throughout — any failure degrades to a ``None`` port, never an
    exception, so callers can gate UI on it without risk.
    """
    procs = find_foreign_claude_for_session(session_id)
    if not procs:
        return None
    holder = procs[0]
    server_pid: int | None = None
    port: int | None = None
    try:
        import psutil
        parent = psutil.Process(holder.pid).parent()
        if parent is not None:
            cmd = " ".join(parent.cmdline() or [])
            # Only a parent that is one of *our* servers is a focusable hub; a
            # terminal `claude --resume` has a shell/OS parent with no port.
            if "server.py" in cmd:
                server_pid = parent.pid
                port = _listening_port_of(parent)
    except Exception:
        pass
    return ForeignHolder(holder.pid, holder.started, server_pid, port)
