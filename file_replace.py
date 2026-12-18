"""Putting a file written beside another into its place, as Windows allows.

Every file the hub keeps whole -- a secret, a record, the queue, an index, a
copied transcript -- is written to a temporary file beside it and renamed
over it, so that a reader finds the old file or the new one, never half of
one.  Windows refuses that rename while another process holds either file
open without sharing its deletion: a virus scanner reading the file just
written, another hub reading the record, a CLI reading a transcript.  The
refusal passes once that process lets go, a moment later; ``os.replace``
alone takes it for a failure, and the write is dropped, or the hub goes on
with a secret of its own.  ``replace_retrying`` waits it out.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

#: How often, and how far apart, a refused rename is tried while another
#: process holds the file open: about a second in all.
_TRIES = 20
_WAIT_S = 0.05


def held_open(exc: OSError) -> bool:
    """Whether *exc* is Windows refusing a file another process holds open
    (ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION), which passes once that
    process lets go.  Elsewhere a refusal is the file's for good."""
    return sys.platform == "win32" and getattr(exc, "winerror", None) in (5, 32)


def _on_event_loop() -> bool:
    """Whether this thread runs an asyncio event loop, which a wait here
    would stall -- and with it every session on the hub."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def replace_retrying(src: str | os.PathLike, dst: str | os.PathLike) -> None:
    """Rename the file *src* over *dst*, as ``os.replace`` does, trying again
    for about a second while Windows refuses because another process holds
    one of them open (held_open).  On a thread that runs an event loop it
    tries once, as ``os.replace`` does: a wait there would stall the hub,
    and those callers are saves made again at the next change.  Raises what
    the last try raised -- any other refusal at once."""
    for _ in range(_TRIES - 1 if not _on_event_loop() else 0):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            if not held_open(exc):
                raise
            time.sleep(_WAIT_S)
    os.replace(src, dst)                # the last try: what it raises is raised
