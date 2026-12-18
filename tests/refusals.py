"""Windows refusing a file another process holds open, made up, for the tests
of what waits it out (file_replace.replace_retrying, file_replace.open_retrying)."""

from __future__ import annotations

import builtins
import contextlib
import errno
import os
import sys

import pytest

import file_replace

#: For a test of a refusal only Windows makes (file_replace.held_open).
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Windows refuses to "
                                  "rename over a file another process holds open")


def held_open_error(winerror: int = 5) -> OSError:
    """What Windows raises for a file another process holds open:
    ERROR_ACCESS_DENIED (5), or ERROR_SHARING_VIOLATION (32)."""
    return OSError(None, "in use", None, winerror)


def refuse_replace(monkeypatch, refusals: int, error=held_open_error, *, each=False):
    """os.replace, refused with *error()* the first *refusals* times -- of
    each destination, with *each* -- then done; and file_replace's waits
    between tries, recorded and made instant.  (the destinations refused,
    the waits)."""
    real, refused, slept = os.replace, [], []

    def replace(src, dst):
        if (refused.count(dst) if each else len(refused)) < refusals:
            refused.append(dst)
            raise error()
        real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(file_replace.time, "sleep", slept.append)
    return refused, slept


def refused_open(path) -> OSError:
    """What open() raises on Windows for a file another process holds open
    -- and for a folder, for good: EACCES naming it, with no Windows error,
    the C runtime's (file_replace.held_open)."""
    return PermissionError(errno.EACCES, "Permission denied", str(path))


def refuse_open(monkeypatch, refusals: int, error=refused_open, *, suffix: str = ".json"):
    """open() of a file whose name ends in *suffix*, refused with
    *error(file)* the first *refusals* times, then done; and file_replace's
    waits between tries, recorded and made instant.  (the files refused,
    the waits)."""
    real, refused, slept = builtins.open, [], []

    def flaky_open(file, *args, **kwargs):
        if str(file).endswith(suffix) and len(refused) < refusals:
            refused.append(file)
            raise error(file)
        return real(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", flaky_open)
    monkeypatch.setattr(file_replace.time, "sleep", slept.append)
    return refused, slept


@contextlib.contextmanager
def held_for_a_moment(monkeypatch, path):
    """For real: *path* held open without sharing until file_replace first
    waits, which lets it go.  Windows refuses another opener as it does
    while another process holds the file -- sharing is a handle's, not a
    process's -- whatever it opens with: open(), Path.open, read_text.
    Yields the waits."""
    import _winapi
    held = [_winapi.CreateFile(str(path), _winapi.GENERIC_READ, 0, 0,
                               _winapi.OPEN_EXISTING, 0, 0)]
    slept: list[float] = []

    def let_go(secs):
        slept.append(secs)
        if held:
            _winapi.CloseHandle(held.pop())

    monkeypatch.setattr(file_replace.time, "sleep", let_go)
    try:
        yield slept
    finally:
        if held:
            _winapi.CloseHandle(held.pop())
