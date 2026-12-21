"""Windows refusing a file another process holds open, made up, for the tests
of what waits it out (file_replace.replace_retrying, file_replace.open_retrying,
file_replace's lanes); and held for real, as a virus scanner or a hub of older
code holds it."""

from __future__ import annotations

import contextlib
import sys

import pytest

import file_replace
from hubkit import a_hub_time

#: For a test of a refusal only Windows makes (file_replace.held_open).
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Windows refuses to "
                                  "rename over a file another process holds open")


def held_open_error(winerror: int = 5) -> OSError:
    """What Windows raises for a file another process holds open:
    ERROR_ACCESS_DENIED (5), or ERROR_SHARING_VIOLATION (32)."""
    return OSError(None, "in use", None, winerror)


def refuse_replace(monkeypatch, refusals: int, error=held_open_error, *, each=False,
                   which: str = "_rename"):
    """file_replace's rename -- *which*: its POSIX one, or ``_replace``, the
    ``os.replace`` of replace_unless_open -- refused with *error()* the
    first *refusals* times -- of each destination, with *each* -- then
    done; and file_replace's waits between tries, recorded and made
    instant.  (the destinations refused, the waits)."""
    real, refused, slept = getattr(file_replace, which), [], []

    def rename(src, dst):
        if (refused.count(dst) if each else len(refused)) < refusals:
            refused.append(dst)
            raise error()
        real(src, dst)

    monkeypatch.setattr(file_replace, which, rename)
    a_hub_time(monkeypatch, of=file_replace, sleep=slept.append)
    return refused, slept


def refused_open(path) -> OSError:
    """What file_replace's open raises on Windows for a file another process
    holds without sharing it: ERROR_SHARING_VIOLATION, naming it."""
    return OSError(None, "in use", str(path), 32)


def refuse_open(monkeypatch, refusals: int, error=refused_open, *, suffix: str = ".json"):
    """file_replace's open of a file whose name ends in *suffix*, refused
    with *error(file)* the first *refusals* times, then done; and
    file_replace's waits between tries, recorded and made instant.  (the
    files refused, the waits)."""
    real, refused, slept = file_replace.open_shared, [], []

    def flaky_open(file, *args, **kwargs):
        if str(file).endswith(suffix) and len(refused) < refusals:
            refused.append(file)
            raise error(file)
        return real(file, *args, **kwargs)

    monkeypatch.setattr(file_replace, "open_shared", flaky_open)
    a_hub_time(monkeypatch, of=file_replace, sleep=slept.append)
    return refused, slept


def _hold(path, share: int):
    """A real handle on *path*, reading, sharing what *share* says
    (FILE_SHARE_READ 1, _WRITE 2, _DELETE 4)."""
    import _winapi
    return _winapi.CreateFile(str(path), _winapi.GENERIC_READ, share, 0,
                              _winapi.OPEN_EXISTING, 0, 0)


#: How Python's open() shares a file it reads: reading and writing, never
#: deletion -- a virus scanner's or a hub's of older code, for these tests.
AS_OPEN_SHARES = 0x1 | 0x2


@contextlib.contextmanager
def held(path, share: int = AS_OPEN_SHARES):
    """For real: *path* held open, sharing what *share* says -- as open()
    does, by default -- until the block ends.  Sharing is a handle's, not a
    process's: Windows refuses this process's own rename or removal as it
    would another's."""
    import _winapi
    handle = _hold(path, share)
    try:
        yield
    finally:
        _winapi.CloseHandle(handle)


@contextlib.contextmanager
def held_for_a_moment(monkeypatch, path, share: int = 0, *, waits: int = 1):
    """For real: *path* held open, sharing what *share* says -- nothing, by
    default -- until file_replace's *waits*-th wait, the first by default,
    which lets it go.  Windows refuses another opener as it does while
    another process holds the file -- sharing is a handle's, not a
    process's -- whatever it opens with.  Yields the waits."""
    import _winapi
    handles = [_hold(path, share)]
    slept: list[float] = []

    def let_go(secs):
        slept.append(secs)
        if handles and len(slept) >= waits:
            _winapi.CloseHandle(handles.pop())

    a_hub_time(monkeypatch, of=file_replace, sleep=let_go)
    try:
        yield slept
    finally:
        if handles:
            _winapi.CloseHandle(handles.pop())
