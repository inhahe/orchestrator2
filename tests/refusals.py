"""Windows refusing a file another process holds open, made up, for the tests
of what waits it out (file_replace.replace_retrying)."""

from __future__ import annotations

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
