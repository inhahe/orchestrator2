"""A relaunch keeps the auto-shutdown the launch chose, and says only that.

A ``--detach`` launch hands off to a headless child, whose command line is
the user's own flags and then what the launch resolved.  It appended
``--auto-shutdown`` whatever the launch said, so a hub started with
``--detach --no-auto-shutdown`` ran with both on its command line
(2026-12-17: ``... --no-auto-shutdown ... --port 8420 --auto-shutdown
--skip-auto-login ...``).  It did what the user asked -- ``--no-auto-shutdown``
wins over ``--auto-shutdown`` in ``config.parse_args`` -- but the line said
two things.  Now the child is given ``--auto-shutdown`` only when the launch
resolved it, and an in-place restart (``api_restart``) passes on what the
child was given.
"""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                          # noqa: E402
from hubkit import ListeningSocket                     # noqa: E402
from config import parse_args                          # noqa: E402
from state import State                                # noqa: E402


def _child(argv: list[str]) -> list[str]:
    """The command line a ``--detach`` launch of *argv* hands off to, less
    the interpreter and the script."""
    cfg = parse_args(argv[1:])
    return server._detach_child_argv(argv, cfg, 8420)[2:]


def _restarted(monkeypatch, argv: list[str]) -> list[str]:
    """The command line an in-place restart of a hub launched as *argv*
    starts its replacement with, less the interpreter and the script."""
    import subprocess
    seen = {}

    def fake_popen(args, **kw):
        seen["argv"] = list(args)
        raise OSError("not really")

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(server, "_listening", (ListeningSocket(),))
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(server, "config", parse_args(argv[1:]))
    st = State()
    st.session_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)
    asyncio.run(server.api_restart())
    return seen["argv"][2:]


@pytest.mark.parametrize("flags,expected", [
    ([], True),
    (["--no-auto-shutdown"], False),
    (["--auto-shutdown"], True),
])
def test_a_detached_child_keeps_what_the_launch_chose(flags, expected):
    child = _child(["server.py", "--detach", *flags])

    assert parse_args(child).auto_shutdown is expected
    # Said once, and never against what the user said.
    assert child.count("--auto-shutdown") == (1 if expected else 0), child
    assert ("--no-auto-shutdown" in child) is ("--no-auto-shutdown" in flags)


@pytest.mark.parametrize("flags,expected", [
    ([], True),
    (["--no-auto-shutdown"], False),
])
def test_a_restart_of_that_child_keeps_it_too(monkeypatch, flags, expected):
    child = ["server.py", *_child(["server.py", "--detach", *flags])]

    again = _restarted(monkeypatch, child)

    assert parse_args(again).auto_shutdown is expected
    assert not ("--auto-shutdown" in again and "--no-auto-shutdown" in again), again


def test_a_restart_of_a_hub_launched_before_this_says_only_the_users_choice(monkeypatch):
    """A child a --detach launch started before this carries both flags; its
    next restart keeps the user's."""
    old = ["server.py", "--no-auto-shutdown", "--port", "8420", "--auto-shutdown",
           "--skip-auto-login", "--cwd", os.getcwd()]

    again = _restarted(monkeypatch, old)

    assert parse_args(again).auto_shutdown is False
    assert "--auto-shutdown" not in again and "--no-auto-shutdown" in again


@pytest.mark.parametrize("flags,expected", [
    (["--open"], True),          # review: --open turned it on, and is not passed on
    (["--auto-shutdown"], True),
    ([], False),
])
def test_a_restart_keeps_what_the_hub_resolved(monkeypatch, flags, expected):
    again = _restarted(monkeypatch, ["server.py", *flags])

    assert parse_args(again).auto_shutdown is expected, again
    assert again.count("--auto-shutdown") == (1 if expected else 0), again
