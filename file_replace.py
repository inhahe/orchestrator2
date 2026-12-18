"""Putting a file written beside another into its place, and reading it back,
as Windows allows.

Every file the hub keeps whole -- a secret, a record, the queue, an index, a
copied transcript -- is written to a temporary file beside it, of that
write's own (``temp_beside``), and renamed over it, so that a reader finds
the old file or the new one, never half of one.  Windows refuses that rename while another process holds either file
open without sharing its deletion: a virus scanner reading the file just
written, another hub reading the record, a CLI reading a transcript.  The
refusal passes once that process lets go, a moment later; ``os.replace``
alone takes it for a failure, and the write is dropped, or the hub goes on
with a secret of its own.  ``replace_retrying`` waits it out.

Windows refuses the read too while the file is being renamed over, by
another hub or a worker thread of this one, or while another process holds
it without sharing it.  Read as nothing, a record is acted on as if there
were none -- a schedule dropped, a table saved over with only what this
hub knows.  ``open_retrying`` waits that out.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import os
import stat
import sys
import time
import uuid
from pathlib import Path
from typing import IO, Any, Callable, TypeVar

#: How often, and how far apart, a refused rename or read is tried while
#: another process holds the file open: about a second in all.
_TRIES = 20
_WAIT_S = 0.05

_T = TypeVar("_T")


def held_open(exc: OSError) -> bool:
    """Whether *exc* is Windows refusing a file another process holds open,
    which passes once that process lets go: ERROR_SHARING_VIOLATION, or
    ERROR_ACCESS_DENIED unless a file it names is a folder or read-only,
    for which Windows says the same for good.  ``open()`` carries no
    Windows error at all: the C runtime it opens through says both as
    EACCES, which is taken as ERROR_ACCESS_DENIED.  Elsewhere a refusal is
    the file's for good."""
    if sys.platform != "win32":
        return False
    code = getattr(exc, "winerror", None)
    if code is None and exc.errno == errno.EACCES:
        code = 5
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


def _on_event_loop() -> bool:
    """Whether this thread runs an asyncio event loop, which a wait here
    would stall -- and with it everything that loop serves."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _retrying(op: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
    """``op(*args, **kwargs)`` -- a rename or an open of a file the hub
    keeps whole -- tried again for about a second while Windows refuses
    because another process holds the file open (held_open).  On a thread
    that runs an event loop it tries once, since a wait would stall all the
    loop serves: code there that wants the wait calls from a worker thread
    (``asyncio.to_thread``).  Raises what the last try raised -- any other
    refusal at once."""
    for _ in range(_TRIES - 1 if not _on_event_loop() else 0):
        try:
            return op(*args, **kwargs)
        except PermissionError as exc:
            if not held_open(exc):
                raise
            time.sleep(_WAIT_S)
    return op(*args, **kwargs)          # the last try: what it raises is raised


def temp_beside(path: Path) -> Path:
    """Where to write the file that is to replace *path*: beside it, under a
    name of this write's own.  Two writers at once -- two hubs of the user's,
    two threads -- must not write into one temporary file, or one renames the
    other's into place half-written, and the other's rename finds nothing."""
    return path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")


def discard(tmp: Path) -> None:
    """Remove *tmp*, a temporary file a failed write left (``temp_beside``),
    if it can: its name is that write's alone, so nothing else would."""
    with contextlib.suppress(OSError):
        tmp.unlink(missing_ok=True)


def replace_retrying(src: str | os.PathLike, dst: str | os.PathLike) -> None:
    """Rename the file *src* over *dst*, as ``os.replace`` does, waiting out
    another process holding one of them open (``_retrying``: about a
    second, and only off an event loop)."""
    _retrying(os.replace, src, dst)


def open_retrying(file: str | os.PathLike, mode: str = "r", **kwargs: Any) -> IO[Any]:
    """Open *file*, a file the hub keeps whole, as ``open(file, mode,
    **kwargs)`` does, waiting out a refusal that passes: the file being
    renamed over, or held by another process without sharing it
    (``_retrying``: about a second, and only off an event loop)."""
    return _retrying(open, file, mode, **kwargs)
