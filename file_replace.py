"""Putting a file written beside another into its place, removing one, and
reading one back, as Windows allows.

Every file the hub keeps whole -- a secret, a record, the queue, an index, a
copied transcript -- is written to a temporary file beside it, of that
write's own (``temp_beside``), and renamed over it, so that a reader finds
the old file or the new one, never half of one.  Three things Windows does
shape how:

* **A rename or a removal is refused while another handle holds the file
  without sharing its deletion,** and Python's ``open()`` never shares it.
  ``open_retrying`` opens sharing reading, writing and deletion, so the hub's
  reads -- of every hub of the user's -- never refuse a rename or a removal.
  ``os.replace`` (``MoveFileExW``) is refused by any handle at all on the
  file it renames over, however it shares it; ``_rename`` renames with POSIX
  semantics, which only a handle not sharing deletion refuses -- a reader
  holding the old file reads on in it.  ``os.unlink`` already removes so.
  What is left -- a virus scanner, a hub of older code -- lets go a moment
  later, and ``_retrying`` waits it out: about a second, off an event loop.
* **While a rename over the file is under way the file is missing** --
  measured 2026-12-18, build 26300: one read in about 80,000 under a writer
  renaming over it without pause, for up to 30 ms on a busy machine, with
  ``MoveFileExW`` and with a POSIX rename alike -- and the write's temporary
  file is beside it until the rename is done.  ``open_retrying`` takes a
  miss with a fresh temporary file beside it for the rename under way
  (``BeingReplaced``), waited out like a refusal, not for no file: read as
  none, a record is acted on as absent -- a schedule dropped, a table saved
  over with only what this hub knows.  Each try of a rename stamps its
  temporary file as written as it begins (``_rename``), so a writer late to
  its rename is not taken for one that died.
* **A refusal on the event loop cannot be waited out** without stalling all
  it serves.  So a file the hub also removes -- a record store's record, the
  queue, background tasks, a session's records -- is written and removed
  through its **lane** (``write_whole``, ``remove``): off the loop, one
  thing at a time in the order asked, so a removal is never overtaken by an
  earlier write nor overtakes a later one -- the last of those waiting made
  for them all, each being the file's whole or its removal, the last
  removal among them first; each waited out; and what is asked and not
  yet done is what this hub's reads find (``open_retrying``).
  A removal refused for good empties the file in place instead, which every
  reader of these files takes for none.  The lanes run on threads that end
  with the process: the hub waits for them before it exits (``drain``).
"""

from __future__ import annotations

import asyncio
import collections
import concurrent.futures
import contextlib
import errno
import io
import json
import logging
import os
import secrets
import stat
import sys
import threading
import time
from pathlib import Path
from typing import IO, Any, Callable, TypeVar

log = logging.getLogger(__name__)

#: How often, and how far apart, a refused rename, removal or read is tried
#: while another process holds the file open: about a second in all.
_TRIES = 20
_WAIT_S = 0.05

#: How recently a write's temporary file beside a missing file was written for
#: a rename over it to be taken as under way.  The rename takes milliseconds,
#: and each try of one stamps the file as written as it begins (``_rename``),
#: however long the writer took to come to it; an older one is a write that
#: died before its rename, and the file is missing.  Seconds, not the
#: milliseconds a rename takes: a loaded machine may hold the writer's thread
#: up between its stamp and its rename, a share may be slow to rename, and
#: hubs of older code do not stamp.  Too long costs only this: a file whose
#: first write died before its rename reads as one that cannot be read, not
#: as none, for that long.
_FRESH_TMP_S = 10.0

_T = TypeVar("_T")


class BeingReplaced(OSError):
    """A file kept whole that is missing because a rename over it is under
    way: a refusal that passes, never "no file"."""


def held_open(exc: OSError) -> bool:
    """Whether *exc* is Windows refusing a file another process holds open,
    which passes once that process lets go: ERROR_SHARING_VIOLATION, or
    ERROR_ACCESS_DENIED unless a file it names is a folder or read-only,
    for which Windows says the same for good.  Elsewhere a refusal is the
    file's for good."""
    if sys.platform != "win32":
        return False
    code = getattr(exc, "winerror", None)
    if code == 5:
        return not any(_denied_for_good(path) for path in (exc.filename, exc.filename2)
                       if path is not None)
    return code == 32


def _denied_for_good(path: str | os.PathLike) -> bool:
    """Whether *path* is a folder or a read-only file, which Windows refuses
    to have renamed over whoever holds it."""
    try:
        st = os.stat(path)
    except (OSError, TypeError, ValueError):
        return False
    return stat.S_ISDIR(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY)


def on_event_loop() -> bool:
    """Whether this thread runs an asyncio event loop, which a wait here
    would stall -- and with it everything that loop serves."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _retrying(op: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
    """``op(*args, **kwargs)`` -- a rename, removal or open of a file the hub
    keeps whole -- tried again for about a second while Windows refuses
    because another process holds the file open (held_open), or a rename
    over it is under way (BeingReplaced).  On a thread that runs an event
    loop it tries once, since a wait would stall all the loop serves: code
    there that wants the wait calls from a worker thread (a lane,
    ``asyncio.to_thread``).  Raises what the last try raised -- any other
    refusal at once."""
    for _ in range(_TRIES - 1 if not on_event_loop() else 0):
        try:
            return op(*args, **kwargs)
        except BeingReplaced:
            pass
        except PermissionError as exc:
            if not held_open(exc):
                raise
        time.sleep(_WAIT_S)
    return op(*args, **kwargs)          # the last try: what it raises is raised


def temp_beside(path: Path) -> Path:
    """Where to write the file that is to replace *path*: beside it, under a
    name of this write's own.  Two writers at once -- two hubs of the user's,
    two threads -- must not write into one temporary file, or one renames the
    other's into place half-written, and the other's rename finds nothing:
    32 random bits tell apart writes of one file that overlap, which last
    milliseconds.  No more, as the name is the file's and 13 characters
    more, and a record named for a deep working directory must still fit
    the 255 characters Windows allows a name and, without long paths turned
    on, the 260 it allows a path."""
    return path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")


def discard(tmp: Path) -> None:
    """Remove *tmp*, a temporary file a failed write left (``temp_beside``),
    if it can: its name is that write's alone, so nothing else would."""
    with contextlib.suppress(OSError):
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# The two Windows calls: a rename with POSIX semantics, an open sharing
# deletion.  Module attributes, so that a test can stand in a refusal.
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    import _winapi
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _DELETE = 0x00010000
    _SYNCHRONIZE = 0x00100000
    _WRITE_ATTRIBUTES = 0x0100         # FILE_WRITE_ATTRIBUTES: its times, which no sharing limits
    _SHARE_ALL = 0x1 | 0x2 | 0x4       # FILE_SHARE_READ | _WRITE | _DELETE
    _OPEN_REPARSE_POINT = 0x00200000   # FILE_FLAG_OPEN_REPARSE_POINT: a link, not its target
    _FILE_RENAME_INFO_EX = 22
    _REPLACE_IF_EXISTS = 0x1
    _POSIX_SEMANTICS = 0x2
    #: What a file system that cannot rename with POSIX semantics answers
    #: (FAT, some network shares): ERROR_INVALID_FUNCTION, ERROR_NOT_SUPPORTED,
    #: ERROR_INVALID_PARAMETER.  Renamed by ``os.replace`` instead.
    _NO_POSIX_RENAME = (1, 50, 87)

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _set_info = _kernel32.SetFileInformationByHandle
    _set_info.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _set_info.restype = wintypes.BOOL
    _set_time = _kernel32.SetFileTime
    _set_time.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    _set_time.restype = wintypes.BOOL
    #: 1970-01-01, where ``time.time()`` counts from, in the 100 ns units a
    #: FILETIME counts from 1601-01-01 in.
    _FILETIME_1970 = 116444736000000000
    #: The folders a rename could not stamp its file in (``_rename``): warned
    #: of once each, as every write there is likely to fail so too.
    _unstamped_in: set[str] = set()

    def _create(path: str, access: int, flags: int, other: str | None = None) -> int:
        """A handle on the existing file *path*, sharing reading, writing and
        deletion.  Raises OSError naming *path* (and *other*), as Python's
        own calls do: ``held_open`` looks at the files a refusal names."""
        try:
            return _winapi.CreateFile(path, access, _SHARE_ALL, 0,
                                      _winapi.OPEN_EXISTING, flags, 0)
        except OSError as exc:
            raise OSError(None, exc.strerror, path, exc.winerror, other) from None

    def _rename(src: str | os.PathLike, dst: str | os.PathLike) -> None:
        """Rename the file *src* over *dst*, as ``os.replace`` does, but with
        POSIX semantics: a handle on *dst* that shares deletion -- every
        reader of the hub's (``open_shared``) -- does not refuse it, and
        reads on in the file it had.  *src*, the file a write puts in place,
        is stamped as written now first: *dst* is missing while the rename
        is under way, and a reader that misses it then tells the rename from
        a write that died by how recently *src* was written
        (``_replace_under_way``), however long this writer took to come to
        its rename -- a refusal waited out, its thread late on a busy
        machine.  The stamp is the reader's safeguard, not the write: one
        that cannot be made is warned of, and the file renamed all the
        same."""
        src_s, dst_s = os.fsdecode(src), os.fsdecode(dst)
        try:
            handle = _create(src_s, _DELETE | _SYNCHRONIZE | _WRITE_ATTRIBUTES,
                             _OPEN_REPARSE_POINT, dst_s)
        except PermissionError as exc:
            if exc.winerror != 5:
                raise
            # An ACL or a share may allow the rename and not the stamp.
            # Opened again without the right to set its times, the stamp
            # below is refused and warned of, and the file renamed all the
            # same.  Refused this way too, the file is refused, as before.
            handle = _create(src_s, _DELETE | _SYNCHRONIZE, _OPEN_REPARSE_POINT, dst_s)
        try:
            name = os.path.abspath(dst_s)
            # Its length in UTF-16 units, which a character past the BMP (an
            # emoji in a folder's name) takes two of, and room for the NUL
            # after it: Windows reads the name to that NUL, not by
            # FileNameLength -- past the buffer, onto a name of garbage, when
            # there is none.  A lone surrogate, which NTFS allows in a name,
            # takes one, as ctypes hands it on.
            units = len(name.encode("utf-16-le", "surrogatepass")) // 2

            class _Info(ctypes.Structure):          # FILE_RENAME_INFO, its name inline
                _fields_ = [("Flags", wintypes.DWORD), ("RootDirectory", wintypes.HANDLE),
                            ("FileNameLength", wintypes.DWORD),
                            ("FileName", ctypes.c_wchar * (units + 1))]

            info = _Info(_REPLACE_IF_EXISTS | _POSIX_SEMANTICS, None, units * 2, name)
            ticks = round(time.time() * 10_000_000) + _FILETIME_1970
            now = wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)
            if not _set_time(handle, None, None, ctypes.byref(now)):
                folder = os.path.dirname(os.path.abspath(src_s))
                log.log(logging.DEBUG if folder in _unstamped_in else logging.WARNING,
                        "could not stamp %s as written now (%s): renamed all the same, "
                        "but another hub that misses the file while this rename is "
                        "under way takes it for none if it was written more than "
                        "%g s ago (said once per folder)", src_s,
                        ctypes.FormatError(ctypes.get_last_error()), _FRESH_TMP_S)
                _unstamped_in.add(folder)
            if _set_info(handle, _FILE_RENAME_INFO_EX, ctypes.byref(info),
                         ctypes.sizeof(info)):
                return
            code = ctypes.get_last_error()
        finally:
            _winapi.CloseHandle(handle)
        if code not in _NO_POSIX_RENAME:
            raise OSError(None, ctypes.FormatError(code), src_s, code, dst_s)
        os.replace(src, dst)

    def open_shared(file: str | os.PathLike, mode: str = "r", **kwargs: Any) -> IO[Any]:
        """``open(file, mode, **kwargs)`` for reading, but sharing deletion as
        well as reading and writing, which ``open()`` never does: this
        handle does not refuse another's rename over the file, or its
        removal -- for every read of a file the hub, or another process,
        may replace or remove meanwhile: a file kept whole
        (``open_retrying``), a transcript (sent to the Recycle Bin by a
        move, replaced by the repair tool).  Not tried again."""
        handle = _create(os.fsdecode(file), _winapi.GENERIC_READ, 0)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY)
        except BaseException:
            _winapi.CloseHandle(handle)
            raise
        try:
            return open(fd, mode, **kwargs)
        except BaseException:
            os.close(fd)
            raise
else:
    # Elsewhere a rename never leaves the file it renames over missing, so no
    # reader misses it mid-rename, and its temporary file needs no stamp.
    _rename = os.replace
    open_shared = open


def replace_retrying(src: str | os.PathLike, dst: str | os.PathLike) -> None:
    """Rename the file *src* over *dst*, as ``os.replace`` does, waiting out
    another process holding one of them open (``_retrying``: about a
    second, and only off an event loop).  On Windows each try first stamps
    *src* as written now, where it may (``_rename``): its modification
    time is the rename's, not its write's."""
    _retrying(_rename, src, dst)


#: ``os.replace``, which ``replace_unless_open`` renames with: a module
#: attribute, so that a test can stand in a refusal.
_replace = os.replace


def replace_unless_open(src: str | os.PathLike, dst: str | os.PathLike) -> None:
    """Rename the file *src* over *dst* with ``os.replace``'s own semantics,
    which on Windows any handle at all on *dst* refuses, however it shares
    it -- waiting out one held for a moment (``_retrying``: about a second,
    off an event loop).  For a file whose writer must not go on writing,
    unseen, into the file renamed away: a transcript its CLI holds open
    sharing deletion, as Node opens files, which ``replace_retrying``'s
    POSIX rename would pass (the repair tool's rewrite).  Elsewhere a
    rename is never refused for a handle on *dst*, and nothing here keeps
    a writer from going on in the file renamed away."""
    _retrying(_replace, src, dst)


def _replace_under_way(path: str | os.PathLike, *, however_old: bool = False) -> bool:
    """Whether a write's temporary file sits beside the file *path*, written
    within ``_FRESH_TMP_S`` seconds of now -- either side of it: a clock set
    back puts an old one's time ahead -- a rename over *path* under way.
    Named as ``temp_beside`` names it, or as hubs of older code name theirs:
    ``<name>.tmp``, and ``<stem>.tmp`` for the title, rename-pin and
    integrity indexes.  Its time is asked of the file itself, not taken
    from the folder's listing: the listing holds a copy of each file's
    times, which the file system may keep behind -- NTFS does, for a write
    through a handle still open -- and the writer's stamp (``_rename``) is
    made through a handle still open.  *however_old*: such a file written
    at any time counts, and so does a folder that cannot be listed
    (``rename_may_be_under_way``)."""
    p = Path(path)
    name = os.path.normcase(p.name)
    older = os.path.normcase(p.with_suffix(".tmp").name)
    now = time.time()
    try:
        with os.scandir(p.parent) as entries:
            for entry in entries:
                other = os.path.normcase(entry.name)
                if other != older and not (other.endswith(".tmp")
                                           and other.startswith(name + ".")):
                    continue
                if however_old:
                    return True
                with contextlib.suppress(OSError):
                    if abs(now - os.stat(entry.path).st_mtime) < _FRESH_TMP_S:
                        return True
    except OSError:
        return however_old
    return False


def rename_may_be_under_way(path: str | os.PathLike) -> bool:
    """Whether the file *path*, found missing, may be missing only for the
    moment a rename over it takes: a write's temporary file sits beside it,
    however long ago it was written -- the repair tool renames its rewrite
    with ``os.replace``, which does not stamp it as the rename begins
    (``replace_unless_open``), after a verification that can outlast
    ``_FRESH_TMP_S`` -- or its folder cannot be listed to tell.  For a
    caller about to take *path* for gone for good: a file such a write left
    beside it when it died before its rename keeps *path* from being taken
    so, until that file is removed."""
    return _replace_under_way(path, however_old=True)


def _open_whole(file: str | os.PathLike, mode: str, **kwargs: Any) -> IO[Any]:
    """Open *file* to read (``open_shared``); raises BeingReplaced if it is
    missing while a rename over it is under way."""
    try:
        return open_shared(file, mode, **kwargs)
    except FileNotFoundError:
        if _replace_under_way(file):
            raise BeingReplaced(errno.EBUSY, "missing while a rename over it is under way",
                                os.fsdecode(file)) from None
    # A rename under way when the open missed may have ended before the look
    # beside it: once more, which raises FileNotFoundError if there is none.
    return open_shared(file, mode, **kwargs)


def open_retrying(file: str | os.PathLike, mode: str = "r", **kwargs: Any) -> IO[Any]:
    """Open *file*, a file the hub keeps whole, to read, as ``open(file,
    mode, **kwargs)`` does -- but sharing its deletion, so that this read
    refuses nobody's rename or removal -- waiting out a refusal that passes:
    the file being renamed over, or held by another process without sharing
    it (``_retrying``: about a second, and only off an event loop).  On a
    loop such a refusal raises at once, a rename under way as BeingReplaced,
    never as FileNotFoundError.  A write or removal of *file* this hub has
    asked its lane for and that has not landed yet is what is read: the
    file as it will be (an in-memory file), or FileNotFoundError."""
    if any(c in mode for c in "wax+"):
        raise ValueError(f"open_retrying only reads, not mode {mode!r}")
    staged = _lanes.staged(file)
    if staged is _REMOVED:
        raise FileNotFoundError(errno.ENOENT, "removed by this hub", os.fsdecode(file))
    if staged is not None:
        data = io.BytesIO(staged)
        if "b" in mode:
            return data
        return io.TextIOWrapper(data, encoding=kwargs.get("encoding"),
                                errors=kwargs.get("errors"), newline=kwargs.get("newline"))
    return _retrying(_open_whole, file, mode, **kwargs)


def read_json(file: str | os.PathLike) -> Any:
    """What *file*, a file the hub keeps whole, holds, parsed as JSON (UTF-8,
    read through ``open_retrying``): None when there is no file, or what it
    holds is not JSON -- an emptied one (``remove``) among them.  Raises
    OSError when it is there and cannot be read -- refused, or being renamed
    over: on an event loop at once, off one after about a second -- which a
    caller that saves what it read must never take for none: saved over,
    the file's contents would be lost."""
    try:
        with open_retrying(file, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except ValueError:                  # not JSON, UnicodeDecodeError among them
        return None


# ---------------------------------------------------------------------------
# Lanes: the writes and removals of one file, in order, off the event loop
# ---------------------------------------------------------------------------

#: What a lane leaves of a file it removes, as ``_Lanes.staged`` says it.
_REMOVED = object()


class _Op:
    """One write (*data*, the file's whole) or removal (*data* None) of
    *path* asked of its lane; *done* says when it has been made -- or a
    later one, made for it -- and how that went."""

    __slots__ = ("path", "data", "done")

    def __init__(self, path: Path, data: bytes | None) -> None:
        self.path = path
        self.data = data
        self.done: concurrent.futures.Future = concurrent.futures.Future()


def _key(path: str | os.PathLike) -> str:
    """Which lane *path* is in: one per file, however it is spelt."""
    return os.path.normcase(os.path.abspath(os.fsdecode(path)))


def _emptied(path: Path) -> bool:
    """Empty the file *path* in place, which a holder sharing writing allows
    when it refuses a removal: every reader of a file removed through a lane
    takes an empty one for none (it is not JSON).  Whether it is empty or
    gone now."""
    try:
        with open(path, "r+b") as f:        # never makes one
            f.truncate(0)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


class _Lanes:
    """For each file, the writes and removals asked of it and not yet made,
    in order, made by a thread of that lane's own while there are any -- the
    last of those waiting, for them all, the last removal among them first;
    and the files whose removal failed for good, which this hub takes for
    removed all the same.

    The ops being made for stay in their lane until made, so what the lane
    will leave -- its last op -- is known throughout (``staged``).  The
    threads are daemons: one stuck on a file that does not answer (a network
    share) must not keep the process from exiting, and the hub waits for
    them, for a while, before it exits (``drain``)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._settled = threading.Condition(self._lock)
        self._lanes: dict[str, collections.deque[_Op]] = {}
        self._unremoved: dict[str, Path] = {}

    def submit(self, path: str | os.PathLike, data: bytes | None) -> concurrent.futures.Future:
        """Ask *path*'s lane to write *data* as its whole, or remove it (None)."""
        op = _Op(Path(path), data)
        key = _key(path)
        with self._lock:
            lane = self._lanes.get(key)
            start = lane is None
            if start:
                lane = self._lanes[key] = collections.deque()
            lane.append(op)
        if start:
            try:
                threading.Thread(target=self._run, args=(key,), name="file-lane",
                                 daemon=True).start()
            except RuntimeError:            # the interpreter is shutting down
                self._run(key)
        return op.done

    def staged(self, path: str | os.PathLike) -> bytes | object | None:
        """What *path*'s lane will leave of it: its bytes, or ``_REMOVED`` --
        also for a file whose removal failed for good -- or None when there
        is nothing pending, and the file on disk is as this hub left it."""
        key = _key(path)
        with self._lock:
            lane = self._lanes.get(key)
            if lane:
                data = lane[-1].data
                return _REMOVED if data is None else data
            return _REMOVED if key in self._unremoved else None

    def _run(self, key: str) -> None:
        """Make what lane *key* is asked until it is empty, in order."""
        was, _on_a_lane.flag = getattr(_on_a_lane, "flag", False), True
        try:
            self._make_all(key)
        finally:
            _on_a_lane.flag = was

    def _make_all(self, key: str) -> None:
        while True:
            # Each op is the file's whole or its removal, so the last of
            # those waiting leaves the file as making each in turn would: it
            # is made for them all, and they end with it.  A file refused
            # for a second a rename -- a virus scanner on each write -- is
            # then a second behind at most, not a second per write asked
            # meanwhile, which a hub exiting (drain) may not have.  The last
            # removal waiting, though, is made first, for the ops up to it:
            # were the write after it to fail, the file would be left as it
            # was before the removal -- a record cleared, read back and
            # acted on again -- where making each in turn leaves none.  And
            # a removal is answered with what it found, not what that write
            # did.
            with self._lock:
                lane = self._lanes[key]
                removals = [i for i, each in enumerate(lane) if each.data is None]
                ops = removals[-1] + 1 if removals else len(lane)
                op = lane[ops - 1]
            try:
                result, unremoved = _make(op), False
                error = None
            except BaseException as exc:            # the lane goes on, whatever it was
                if not isinstance(exc, OSError):        # _make logs those
                    log.exception("could not make what was asked of %s", op.path)
                result, error = None, exc
                unremoved = op.data is None
            with self._lock:
                lane = self._lanes[key]
                made = [lane.popleft() for _ in range(ops)]
                if unremoved:
                    self._unremoved[key] = op.path
                elif error is None:
                    self._unremoved.pop(key, None)
                if not lane:
                    del self._lanes[key]
                    self._settled.notify_all()
            for each in made:
                if error is None:
                    each.done.set_result(result)
                else:
                    each.done.set_exception(error)
            if not lane:
                return

    def drain(self, timeout: float | None) -> bool:
        """Wait, at most *timeout* seconds, until every lane is empty, having
        asked once more for each removal that failed for good; whether every
        lane is."""
        with self._lock:
            again = [path for key, path in self._unremoved.items() if key not in self._lanes]
        for path in again:
            self.submit(path, None)
        with self._settled:
            return self._settled.wait_for(lambda: not self._lanes, timeout)


def _make(op: _Op) -> bool:
    """Make *op*: write its file whole, beside it and renamed over it, or
    remove it, each refusal waited out (``_retrying``: a lane's thread runs no
    event loop).  A removal refused for good empties the file instead.  True,
    or False for a removal that found no file; raises OSError, after logging
    it, when it could not be made."""
    path = op.path
    if op.data is not None:
        tmp = temp_beside(path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as f:
                f.write(op.data)
            _retrying(_rename, tmp, path)
        except OSError as exc:
            discard(tmp)
            log.warning("could not write %s: %s", path, exc)
            raise
        return True
    try:
        _retrying(os.unlink, path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        if _emptied(path):
            log.warning("could not remove %s (%s): emptied it instead, which reads "
                        "as none", path, exc)
            return True
        log.error("could not remove %s, nor empty it (%s): this hub takes it for "
                  "removed, but another hub, or this one's next start, may act on "
                  "it again", path, exc)
        raise
    return True


_lanes = _Lanes()
_on_a_lane = threading.local()


def _may_wait() -> bool:
    """Whether what a lane is asked here may be waited for: not on a thread
    running an event loop, which the wait would stall, nor on a lane's own,
    which would wait for itself."""
    return not on_event_loop() and not getattr(_on_a_lane, "flag", False)


def write_whole(path: str | os.PathLike, data: bytes) -> None:
    """Make *data* the whole of the file *path* -- written beside it and
    renamed over it, its folder made if need be -- through *path*'s lane:
    after whatever was asked of it before, off the event loop, a refusal
    waited out.  Off an event loop this returns once it is done -- or a
    write or removal asked after it, which leaves the file as it would have
    -- raising OSError if it could not be; on one (or a lane's own thread)
    it returns at once, and a failure is only logged.  This hub's reads of
    *path* find *data* from now on until something else is asked of it, or
    the write fails: then the file as it is."""
    done = _lanes.submit(path, data)
    if _may_wait():
        done.result()


def remove(path: str | os.PathLike) -> bool | None:
    """Remove the file *path* through its lane, as ``write_whole`` writes
    one: in order with its writes, a refusal waited out, and -- refused for
    good -- the file emptied in place instead, which its readers take for
    none.  Off an event loop, whether there was one, once it is done
    (raising OSError if it could neither be removed nor emptied) -- or what
    a removal asked after it, and made for it, found; None on one,
    or on a lane's own thread.  This hub's reads of *path* find none from
    now on, until something else is asked of it."""
    done = _lanes.submit(path, None)
    return done.result() if _may_wait() else None


def drain(timeout: float | None = None) -> bool:
    """Wait, at most *timeout* seconds, for every lane to make what was
    asked of it -- a removal that failed for good tried once more -- and
    say whether they all have.  For a hub about to exit: ``os._exit`` ends
    the lanes' threads where they are, and a wakeup's record cleared and not
    yet removed would run its turn again at the next start."""
    return _lanes.drain(timeout)
