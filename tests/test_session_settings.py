"""What a session runs with, carried to a runtime opened from it.

``/model``, ``/effort``, ``/thinking`` and ``/bell`` change a session's model,
effort, thinking and bell set after it opens, and a launch can give it a
Claude Code binary of its own.  A runtime opened *from* that session -- the
copy ``/move`` makes, the original a failed move reopens, the session the hub
reopens when its usage limit resets -- must run on those, not on the hub's
``--model``, ``--effort``, ``--no-thinking``, ``--cli-path`` and ``--bell``.
Logged 2026-12-16 (resolved-issues.md): a session switched with ``/model`` or
``/effort`` went on in its ``/move`` copy on the hub's defaults.
``state.session_settings`` says what they are, for the move and the limit
record alike; the move's own tests are in test_move_stops_original.py.

Of the model, effort, thinking and bell set, only what the session was given
for itself (``state.own_settings``): what it takes from the hub, the runtime
opened from it takes from the hub too, rather than keep the hub's of the
day as its own.  Those four are also kept by the session's id
(test_settings_per_session.py), so the limit record no longer holds them.

"None" has to be said: a session put on the CLI's own default model or effort
hands on ``"auto"``, and one whose bell rings on nothing ``"none"``, which
opens the runtime with none, where saying nothing would have it take the
hub's.
"""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import limit_resume                                   # noqa: E402
import server                                         # noqa: E402
from config import parse_args                         # noqa: E402
from state import (                                   # noqa: E402
    OWN_SETTINGS, give_setting, init_state_from_config, session_settings,
)


def _state(*argv: str):
    cfg = parse_args(list(argv))
    return init_state_from_config(cfg), cfg


def test_what_the_sessions_own_commands_made_them():
    st, cfg = _state("--model", "claude-opus-5-5", "--effort", "high",
                     "--cli-path", "C:/cc/claude.exe")
    give_setting(st, "model", "claude-fable-5")           # /model
    give_setting(st, "effort", "xhigh")                   # /effort
    give_setting(st, "bell_on", "turn-done interrupt")    # /bell
    give_setting(st, "thinking", "off")                   # /thinking off

    got = session_settings(st, cfg)
    assert got["model"] == "claude-fable-5" and got["effort"] == "xhigh"
    assert got["thinking"] == "off"
    assert got["cli_path"].endswith("claude.exe")
    assert got["bell_on"] == "interrupt turn-done"


def test_none_is_said():
    """Unsaid, the runtime opened from it would take the hub's."""
    st, cfg = _state("--model", "claude-opus-5-5", "--effort", "high")
    give_setting(st, "model", "auto")
    give_setting(st, "effort", "auto")
    give_setting(st, "thinking", "on")
    give_setting(st, "bell_on", "none")

    got = session_settings(st, cfg)
    assert (got["model"], got["effort"], got["bell_on"]) == ("auto", "auto", "none")
    assert got["cli_path"] is None
    assert got["thinking"] == "on"


def test_what_it_takes_from_the_hub_is_left_to_the_hub():
    st, cfg = _state("--model", "claude-opus-5-5", "--effort", "high",
                     "--no-thinking", "--bell", "none")

    got = session_settings(st, cfg)
    assert (got["model"], got["effort"], got["thinking"], got["bell_on"]) == (
        None, None, None, None)


def test_a_state_without_them_hands_on_the_hubs():
    """Read defensively, as /move reads the rest: a runtime missing one
    moves without it, rather than the move failing."""
    import types
    got = session_settings(types.SimpleNamespace(), types.SimpleNamespace())
    assert got == {"model": None, "effort": None, "cli_path": None,
                   "bell_on": None, "thinking": None}


def test_the_limit_record_keeps_what_the_sessions_id_does_not():
    """One list of what a session runs with, for the move and the reopen;
    the model, effort and thinking are kept by the session's id, and kept
    in the record too they would undo a /model made while it waits."""
    st, cfg = _state()
    assert set(limit_resume.SETTINGS) == set(session_settings(st, cfg)) - set(OWN_SETTINGS)
    assert limit_resume.SETTINGS_BEFORE_THE_STORE == OWN_SETTINGS


@pytest.mark.parametrize("given", [None, "auto"])
def test_auto_is_no_model_and_no_effort(given):
    argv = [] if given is None else ["--model", given, "--effort", given]
    st, _cfg = _state(*argv)
    assert st.model is None and st.effort is None


def test_a_runtime_opened_with_auto_takes_none_of_the_hubs(monkeypatch, tmp_path):
    """The hub runs on --model and --effort of its own; a session that ran
    on neither opens on neither, and one that rang on nothing rings on
    nothing."""
    monkeypatch.setattr(server, "config", parse_args(
        ["--model", "claude-opus-5-5", "--effort", "high"]))
    monkeypatch.setattr(server, "runtimes", {})
    seen = {}

    def stop(cfg, st, _broadcast):
        seen.update(cfg=cfg, st=st)
        raise RuntimeError("stop here")

    monkeypatch.setattr(server, "_new_bridge", stop)
    with pytest.raises(RuntimeError):
        asyncio.run(server._create_runtime(
            cwd=str(tmp_path), no_continue=True, model="auto", effort="auto",
            bell_on="none", thinking="off"))
    st = seen["st"]
    assert st.model is None and st.effort is None and st.bell_events == set()
    assert st.thinking_enabled is False
    assert session_settings(st, seen["cfg"])["bell_on"] == "none"


@pytest.mark.parametrize("hub, given, on", [
    ([], "off", False), (["--no-thinking"], "on", True),
    (["--no-thinking"], None, False), (["--no-thinking"], "sideways", False)])
def test_thinking_as_given_else_the_hubs(monkeypatch, tmp_path, hub, given, on):
    """/thinking off went missing in a moved copy and in a reopen after a
    usage limit, which kept the model, effort, binary and bell beside it."""
    monkeypatch.setattr(server, "config", parse_args(hub))
    seen = {}

    def stop(cfg):
        seen["cfg"] = cfg
        raise RuntimeError("stop here")

    monkeypatch.setattr(server, "init_state_from_config", stop)
    with pytest.raises(RuntimeError):
        asyncio.run(server._create_runtime(cwd=str(tmp_path), no_continue=True,
                                           thinking=given))
    assert init_state_from_config(seen["cfg"]).thinking_enabled is on


def test_a_launch_of_auto_at_an_open_session_unpins_it(monkeypatch):
    """``--model auto`` handed to a hub whose session is open already."""
    import types
    st, cfg = _state()
    st.session_id, st.model = "sid-live", "claude-fable-5"
    br = types.SimpleNamespace(event_queue=asyncio.Queue(), config=cfg)
    rt = types.SimpleNamespace(rid="R1", state=st, config=cfg, bridge=br)
    monkeypatch.setattr(server, "runtimes", {"R1": rt})
    monkeypatch.setattr(server, "config", parse_args([]))

    asyncio.run(server.api_session_launch(
        {"cwd": "C:/w", "resume": "sid-live", "model": "auto"}))

    assert st.model is None
    assert br.event_queue.get_nowait() == ("connect", "")
