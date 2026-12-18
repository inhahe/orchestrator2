"""A session's own model, effort, thinking and bell set, kept by its id.

``/model``, ``/effort``, ``/thinking`` and ``/bell`` change what one session
runs on, and how it calls you.
Until 2026-12-16 a session reopened -- from the session list, by a hub
restart, with ``/resume`` -- came back on the hub's ``--model``, ``--effort``
and ``--no-thinking``.  Now what a session is given for itself, by its launch
or by those commands (``state.give_setting``), is kept in
``<account>/orchestrator2/settings/<id>.json`` (``session.save_session_settings``)
beside its compaction, and merged with its State once per id, before the CLI
that resumes the id starts (``server._sync_session_settings``) -- the
compaction mechanism, which now carries both.

Precedence, as compaction's: what a launch gives the session for itself, then
what was kept, then the hub's.  A /move copy, a trim's or /clear's new id carry
what the session was given.  A model the API refused, or an effort level the
CLI did not know, is let go of in the record too: the session goes on on
"auto", and is not refused again on every reopen.
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import types
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands                                       # noqa: E402
import server                                         # noqa: E402
import hubkit                                        # noqa: E402
import session                                        # noqa: E402
from config import parse_args                         # noqa: E402
from session import load_session_settings, save_session_settings  # noqa: E402
from state import (                                   # noqa: E402
    State, give_setting, init_state_from_config, own_settings, settings_merged_for,
)
from cli_stream import SID as STREAM_SID              # noqa: E402
from test_cli_compaction import _CLI, _connect_hub_bridge  # noqa: E402
from test_compact_at_per_session import _got_id, _new_runtime, _switch  # noqa: E402
from test_model_refused import (                      # noqa: E402
    _apply, _bridge, _end_a_turn_with, _events, _refused, _result, _send,
)

HUB = "claude-opus-5-5"
FABLE = "claude-fable-5"
SID = "1aa74fb0-ca4e-42cb-80c3-ef7302fee0a4"
EVERYTHING = {"model": FABLE, "effort": "xhigh", "thinking": "off"}


# --- The record ------------------------------------------------------------------

def test_the_record_holds_what_the_session_was_given():
    save_session_settings(SID, EVERYTHING)
    assert load_session_settings(SID) == EVERYTHING

    save_session_settings(SID, {"model": "auto"})
    assert load_session_settings(SID) == {"model": "auto"}
    assert load_session_settings("never-seen") == {}


def test_what_no_setting_can_be_is_not_read():
    session._save_session_record(
        "settings", SID, {"model": " ", "effort": 3, "thinking": "maybe"}, None)
    assert load_session_settings(SID) == {}


# --- The session's own and the hub's --------------------------------------------

def test_what_it_takes_from_the_hub_is_not_its_own():
    st = init_state_from_config(parse_args(["--model", HUB, "--effort", "high",
                                            "--no-thinking"]))
    assert own_settings(st) == {}

    give_setting(st, "model", "auto")
    give_setting(st, "effort", "max")
    give_setting(st, "thinking", "on")

    assert own_settings(st) == {"model": "auto", "effort": "max", "thinking": "on"}
    assert (st.model, st.effort, st.thinking_enabled) == (None, "max", True)


def test_there_is_nothing_else_to_give():
    st = State()
    for name, value in (("bell", "none"), ("thinking", "sideways"), ("bell_on", " "),
                        ("cli_path", "C:/cc/claude.exe")):
        try:
            give_setting(st, name, value)
        except ValueError:
            continue
        raise AssertionError(f"{name}={value} was taken")
    assert st.given_settings == set()


# --- Kept when set ----------------------------------------------------------------

def _merged_bridge():
    """A bridge whose session's kept settings have been merged in."""
    br, st, sent, connects = _bridge(model=None)
    server._on_session_id(SID, br.config, st)
    assert settings_merged_for(st) == SID
    return br, st, sent, connects


def test_model_effort_and_thinking_are_kept_by_the_sessions_id():
    br, st, sent, connects = _merged_bridge()

    _apply(br, [("model", FABLE), ("effort", "xhigh"), ("thinking", "toggle")])

    assert load_session_settings(SID) == EVERYTHING
    assert connects, "nothing took them to the CLI"


def test_auto_is_kept_as_auto():
    """Not as nothing: the hub's would then come back on the next reopen."""
    br, st, sent, connects = _merged_bridge()

    _apply(br, [("model", "auto"), ("effort", "auto")])

    assert load_session_settings(SID) == {"model": "auto", "effort": "auto"}


def test_typed_during_a_turn_too():
    br, st, sent, connects = _merged_bridge()

    _end_a_turn_with(br, connects, [("model", FABLE)])

    assert load_session_settings(SID) == {"model": FABLE}
    assert [m["data"]["message"] for m in sent
            if m.get("type") == "system_msg" and m.get("subtype") == "info"][:1] == [
        f"model → {FABLE}"]


def test_nor_an_autocompact_before_the_merge():
    """Its record is written then, by the merge, with it."""
    from session import load_session_compaction
    cfg = parse_args([])
    st = init_state_from_config(cfg)
    st.session_id = SID

    commands._cmd_autocompact("off", st, cfg)

    assert not session._session_record_file("compaction", SID, None).exists()
    _got_id(SID, cfg, st)
    assert load_session_compaction(SID) == (None, False)


def test_of_writes_asked_for_one_record_the_last_is_what_it_keeps(monkeypatch):
    """A ``/model`` then an ``/effort`` a moment later, on the event loop:
    written off it, in the order asked (the record's lane,
    file_replace.write_whole), so the record is left with both -- and a
    write of another session's record is not held up meanwhile."""
    import file_replace
    s1 = session._session_record_file("settings", "S1", None)
    s2 = session._session_record_file("settings", "S2", None)
    real, let_go = file_replace._rename, threading.Event()

    def rename(src, dst):
        if Path(dst) == s1:
            assert let_go.wait(10)              # S1's writes cannot land yet
        real(src, dst)

    monkeypatch.setattr(file_replace, "_rename", rename)

    async def go():
        save_session_settings("S1", {"model": FABLE})
        save_session_settings("S1", {"model": FABLE, "effort": "max"})
        save_session_settings("S2", {"model": HUB})
        for _ in range(1000):
            if s2.exists():
                break
            await asyncio.sleep(0.01)
        assert load_session_settings("S2") == {"model": HUB}, "held up by another record"
        assert not s1.exists()

    asyncio.run(go())
    let_go.set()
    assert file_replace.drain(10)
    assert load_session_settings("S1") == {"model": FABLE, "effort": "max"}


def test_nothing_is_written_before_the_merge():
    """It would be written over by the merge, which keeps it instead."""
    br, st, sent, connects = _bridge(model=None)

    _apply(br, [("model", FABLE)])

    assert load_session_settings(SID) == {}
    _got_id(SID, br.config, st)
    assert load_session_settings(SID) == {"model": FABLE}


# --- Back when reopened ------------------------------------------------------------

def test_a_session_reopened_without_its_launch_gets_back_what_it_had(monkeypatch, tmp_path):
    """From the session list, revived by a hub restart: what it was opened
    with is the hub's, until its record is merged in."""
    save_session_settings(SID, EVERYTHING)
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB, "--effort", "high"],
                           resume=SID)
    assert (st.model, st.effort) == (HUB, "high")

    _got_id(SID, cfg, st)

    assert (st.model, st.effort, st.thinking_enabled) == (FABLE, "xhigh", False)
    assert own_settings(st) == EVERYTHING


def test_its_cli_starts_on_them(monkeypatch):
    """The CLI takes them as options when it starts; it names the session
    only afterwards, too late for them."""
    save_session_settings(SID, EVERYTHING)
    st = init_state_from_config(parse_args(["--model", HUB]))

    _connect_hub_bridge(monkeypatch, parse_args(["--model", HUB]), st, SID)

    opts = _CLI.made[0]
    assert (opts.model, opts.effort) == (FABLE, "xhigh")
    assert opts.thinking == {"type": "disabled"}


def test_what_a_launch_gives_beats_what_was_kept_and_is_kept(monkeypatch, tmp_path):
    save_session_settings(SID, {"model": FABLE, "effort": "xhigh"})
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB],
                           resume=SID, model="claude-sonnet-4-5", thinking="off")

    _got_id(SID, cfg, st)

    assert (st.model, st.effort, st.thinking_enabled) == ("claude-sonnet-4-5", "xhigh", False)
    assert load_session_settings(SID) == {"model": "claude-sonnet-4-5", "effort": "xhigh",
                                          "thinking": "off"}


def test_what_an_old_limit_record_says_it_ran_on_is_run_on_but_not_kept(monkeypatch, tmp_path):
    """A record from before the store cannot say whether those were the
    session's own or the hub's then; given as its own, they would stay the
    session's for good.  Run on, until what the session kept says else."""
    old = {"model": FABLE, "effort": "max", "thinking": "off"}
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB], resume="S1",
                           unkept_settings=old)
    assert (st.model, st.effort, st.thinking_enabled) == (FABLE, "max", False)

    _got_id("S1", cfg, st)

    assert own_settings(st) == {}
    assert not session._session_record_file("settings", "S1", None).exists()


def test_what_no_setting_can_be_is_left_out(monkeypatch, tmp_path):
    """A record is read from disk: what it says that no setting can be does
    not stop the session opening."""
    _cfg, st = _new_runtime(monkeypatch, tmp_path, ["--no-thinking"], resume="S1",
                            unkept_settings={"thinking": "maybe", "effort": "",
                                             "cli_path": "C:/cc/claude.exe"})

    assert (st.thinking_enabled, st.effort, own_settings(st)) == (False, None, {})


def test_but_what_the_session_kept_wins(monkeypatch, tmp_path):
    save_session_settings("S1", {"model": "claude-sonnet-4-5"})
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB], resume="S1",
                           unkept_settings={"model": FABLE, "effort": "max"})

    _got_id("S1", cfg, st)

    assert (st.model, st.effort) == ("claude-sonnet-4-5", "max")


def test_and_so_does_what_a_launch_gives(monkeypatch, tmp_path):
    _cfg, st = _new_runtime(monkeypatch, tmp_path, [], resume="S1", model=HUB,
                            thinking="on",
                            unkept_settings={"model": FABLE, "thinking": "off"})

    assert (st.model, st.thinking_enabled) == (HUB, True)


def test_a_launch_that_joins_a_hub_hands_over_no_thinking():
    """Review: dropped like any flag left out of the hand-over."""
    assert server._hub_launch_kwargs(parse_args(["--no-thinking"]), None)["thinking"] == "off"
    assert server._hub_launch_kwargs(parse_args([]), None)["thinking"] is None


def test_it_goes_on_the_wire(monkeypatch):
    import json
    seen = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true, "rid": "R1"}'

    def fake_urlopen(req, timeout=None):
        if req.data:                        # not the challenge before it
            seen.update(json.loads(req.data.decode("utf-8")))
        return _Resp()

    hubkit.stand_in_hub(monkeypatch, fake_urlopen)

    server._launch_into_hub(8787, cwd="C:/w", resume=None, no_continue=False,
                            thinking="off")

    assert seen["thinking"] == "off"


def test_the_hub_gives_the_session_it_opens_the_launchs_thinking(monkeypatch):
    seen = {}

    async def create(**kw):
        seen.update(kw)
        raise RuntimeError("stop here")

    monkeypatch.setattr(server, "_create_runtime", create)
    monkeypatch.setattr(server, "runtimes", {})
    monkeypatch.setattr(server, "config", parse_args([]))
    monkeypatch.setattr(server, "_session_to_open", lambda *a, **k: None)
    asyncio.run(server.api_session_launch({"cwd": "C:/w", "no_continue": True,
                                           "thinking": "off"}))
    assert seen["thinking"] == "off"
    asyncio.run(server.api_session_launch({"cwd": "C:/w", "no_continue": True,
                                           "thinking": "maybe"}))
    assert seen["thinking"] is None


def test_and_to_one_open_already(monkeypatch):
    st, br = _open_session(monkeypatch, {"thinking": "off"})

    assert own_settings(st) == {"thinking": "off"} and st.thinking_enabled is False
    assert load_session_settings("S1") == {"thinking": "off"}
    assert br.event_queue.get_nowait() == ("connect", "")


def test_a_merge_that_failed_is_tried_again(monkeypatch, tmp_path):
    """Review: until a session's records are merged nothing it sets is kept,
    and the merge is once per id -- so one that failed kept nothing for the
    rest of the session."""
    save_session_settings(SID, {"effort": "xhigh"})
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB], resume=SID)
    real = server.load_session_settings
    fails = [OSError("the disk said no")]

    def flaky(*a, **k):
        if fails:
            raise fails.pop()
        return real(*a, **k)

    monkeypatch.setattr(server, "load_session_settings", flaky)

    async def report_and_wait():
        _got_id(SID, cfg, st)
        await asyncio.wait({st._settings_merge})

    asyncio.run(report_and_wait())
    assert settings_merged_for(st) is None and st.effort is None

    asyncio.run(report_and_wait())                  # the next turn's report
    assert settings_merged_for(st) == SID and st.effort == "xhigh"


def test_a_launchs_thinking_of_any_other_word_is_not_given(monkeypatch, tmp_path):
    _cfg, st = _new_runtime(monkeypatch, tmp_path, ["--no-thinking"],
                            thinking="sideways")

    assert own_settings(st) == {} and st.thinking_enabled is False


def test_the_hubs_are_not_kept_as_the_sessions(monkeypatch, tmp_path):
    """Kept, the hub's model of the day would stay the session's after the
    hub's changed."""
    cfg, st = _new_runtime(monkeypatch, tmp_path,
                           ["--model", HUB, "--effort", "high", "--no-thinking"])

    _got_id("S8", cfg, st)

    assert not session._session_record_file("settings", "S8", None).exists()


def test_a_new_transcript_keeps_them_under_its_new_id(monkeypatch, tmp_path):
    """A trim or /clear gives the running session a new id."""
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB])
    _got_id("S1", cfg, st)
    give_setting(st, "model", FABLE)

    _got_id("S2", cfg, st)

    assert load_session_settings("S2") == {"model": FABLE}


def test_a_later_turn_does_not_undo_a_model_chosen_since(monkeypatch, tmp_path):
    """The bridge reports the session's id on every turn: merged once."""
    save_session_settings("S1", {"model": FABLE})
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB], resume="S1")
    _got_id("S1", cfg, st)
    give_setting(st, "model", "claude-sonnet-4-5")

    _got_id("S1", cfg, st)

    assert st.model == "claude-sonnet-4-5"


def test_the_records_are_read_once_per_id(monkeypatch, tmp_path):
    """Not on every turn, which reports the id: a merge again would change
    nothing the first did not, at the cost of reading the disk each turn."""
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB], resume="S1")
    reads = []
    real = server.load_session_settings
    monkeypatch.setattr(server, "load_session_settings",
                        lambda *a, **k: reads.append(a) or real(*a, **k))

    for sid in ("S1", "S1", "S1", "S2", "S2"):
        _got_id(sid, cfg, st)

    assert [a[0] for a in reads] == ["S1", "S2"]


def test_a_setting_given_while_the_record_is_read_is_kept(monkeypatch, tmp_path):
    """In the hub the record is read in a worker thread: a /model made
    meanwhile wins on the State, and is what the record says afterwards --
    the merge wrote it without."""
    save_session_settings(SID, {"model": "claude-sonnet-4-5", "effort": "xhigh"})
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB], resume=SID)
    gate = threading.Event()
    real = server.load_session_settings

    def slow(*a, **k):
        gate.wait(5)
        return real(*a, **k)

    monkeypatch.setattr(server, "load_session_settings", slow)

    async def scenario():
        _got_id(SID, cfg, st)                       # the merge starts
        give_setting(st, "model", FABLE)            # /model, meanwhile
        assert settings_merged_for(st) is None, "a command would write now"
        gate.set()
        await st._settings_merge

    asyncio.run(scenario())

    assert (st.model, st.effort) == (FABLE, "xhigh")
    assert load_session_settings(SID) == {"model": FABLE, "effort": "xhigh"}


def test_an_autocompact_made_while_the_record_is_read_is_kept(monkeypatch, tmp_path):
    """The same for the compaction, which the same merge reads."""
    from session import load_session_compaction, save_session_compaction
    save_session_compaction(SID, 300000, True)
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--model", HUB], resume=SID)
    gate = threading.Event()
    real = server.load_session_compaction

    def slow(*a, **k):
        gate.wait(5)
        return real(*a, **k)

    monkeypatch.setattr(server, "load_session_compaction", slow)

    async def scenario():
        _got_id(SID, cfg, st)
        commands._cmd_autocompact("off", st, cfg)
        gate.set()
        await st._settings_merge

    asyncio.run(scenario())

    assert server.own_compaction(st) == (300000, False)
    assert load_session_compaction(SID) == (300000, False)


# --- A session already open, the hub's own -----------------------------------------

def _open_session(monkeypatch, body, *, merged=True):
    """A launch onto session S1, open in the hub already."""
    hub = parse_args(["--model", HUB])
    st = init_state_from_config(hub)
    st.session_id = "S1"
    if merged:
        st._settings_merged = "S1"
    br = types.SimpleNamespace(event_queue=asyncio.Queue(), config=hub)
    rt = types.SimpleNamespace(rid="R1", state=st, config=hub, bridge=br)
    monkeypatch.setattr(server, "runtimes", {"R1": rt})
    monkeypatch.setattr(server, "config", hub)
    monkeypatch.setattr(server, "_session_to_open", lambda *a, **k: "S1")
    asyncio.run(server.api_session_launch({"cwd": "C:/w", "resume": "S1", **body}))
    return st, br


def test_a_launch_onto_an_open_session_gives_and_keeps_them(monkeypatch):
    st, br = _open_session(monkeypatch, {"model": FABLE, "effort": "auto"})

    assert own_settings(st) == {"model": FABLE, "effort": "auto"}
    assert load_session_settings("S1") == {"model": FABLE, "effort": "auto"}
    assert br.event_queue.get_nowait() == ("connect", "")


def test_one_that_changes_nothing_reconnects_nothing(monkeypatch):
    """It is the session's own from now on, all the same."""
    st, br = _open_session(monkeypatch, {"model": HUB})

    assert own_settings(st) == {"model": HUB}
    assert br.event_queue.empty()


def test_before_the_merge_the_merge_keeps_it(monkeypatch):
    st, br = _open_session(monkeypatch, {"model": FABLE}, merged=False)

    assert not session._session_record_file("settings", "S1", None).exists()
    assert own_settings(st) == {"model": FABLE}


def test_the_hubs_launch_is_its_own_sessions():
    cfg = parse_args(["--model", HUB, "--effort", "max", "--no-thinking"])
    st = init_state_from_config(cfg)

    server._launch_settings_to_state(cfg, st)

    assert own_settings(st) == {"model": HUB, "effort": "max", "thinking": "off"}


def test_but_not_a_restarts_replacement():
    """⟳ Restart runs the launch's command line again, --model and all, as
    the hub's defaults; taken for the resumed session's own, they would undo
    a /model made in it since."""
    cfg = parse_args(["--model", HUB, "--effort", "max", "--wait-port"])
    st = init_state_from_config(cfg)

    server._launch_settings_to_state(cfg, st)

    assert own_settings(st) == {}
    assert st.model == HUB, "the hub's default went too"


def test_another_session_in_the_hubs_tab_takes_its_own(monkeypatch, tmp_path):
    """/resume in the hub's own tab: the launch's --model is the hub's
    default for that session, not its own."""
    _cfg, st = _switch(monkeypatch, tmp_path, resume="sid-b")

    assert own_settings(st) == {}


def test_the_session_a_picker_launch_picks_gets_the_launchs(monkeypatch, tmp_path):
    _cfg, st = _switch(monkeypatch, tmp_path, picking=True, resume="sid-b")

    assert own_settings(st) == {"model": "claude-opus-5-5"}


# --- Let go of when refused -----------------------------------------------------------

def _refused_bridge(*argv: str, model: str | None):
    """A bridge on the session the refused turn's stream names, its kept
    settings merged in."""
    br, st, sent, connects = _bridge(*argv, model=model)
    st.session_id = STREAM_SID
    server._on_session_id(STREAM_SID, br.config, st)
    br._cli_model = st.model
    return br, st


def test_a_refused_model_is_let_go_of_in_the_record_too():
    """Reopened on it, every reopen would be refused again."""
    save_session_settings(STREAM_SID, {"model": FABLE})
    br, st = _refused_bridge(model=None)
    assert st.model == FABLE

    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))

    assert st.model is None
    assert load_session_settings(STREAM_SID) == {"model": "auto"}


def test_even_when_the_refused_model_is_the_hubs():
    """Reopened on the hub's, it would be refused again too."""
    br, st = _refused_bridge("--model", FABLE, model=FABLE)

    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))

    assert load_session_settings(STREAM_SID) == {"model": "auto"}


def test_a_refused_effort_likewise():
    br, st, sent, connects = _merged_bridge()
    _apply(br, [("effort", "ultra")])

    br._effort_refused("ultra", "Unknown --effort value 'ultra'. Valid values: low, high")

    assert st.effort is None
    assert load_session_settings(SID) == {"effort": "auto"}


# --- The bell set, kept like the rest -------------------------------------------------
#
# Until 2026-12-16 a session's /bell set was lost when it was reopened, and a
# launch that joined the hub without --bell put the default set back even on a
# session open already.  Now it is one of the session's own settings: kept
# when the session sets it, and only then; a launch's --bell for the session
# wins over what it kept, which wins over the hub's.

def test_bell_is_kept_by_the_sessions_id():
    br, st, sent, connects = _merged_bridge()

    commands._cmd_bell("turn-done interrupt", st, br.config)

    assert st.bell_events == {"turn-done", "interrupt"}
    assert load_session_settings(SID) == {"bell_on": "interrupt turn-done"}
    assert not connects, "a bell set needs no new CLI"


def test_bell_none_is_kept_as_none():
    """Not as nothing: the hub's would then come back on the next reopen."""
    br, st, sent, connects = _merged_bridge()

    commands._cmd_bell("none", st, br.config)

    assert load_session_settings(SID) == {"bell_on": "none"}


def test_bell_changed_by_plus_and_minus_is_kept_whole():
    br, st, sent, connects = _merged_bridge()
    st.bell_events = {"turn-done", "bg-done"}            # the hub's

    commands._cmd_bell("+interrupt -bg-done", st, br.config)

    assert load_session_settings(SID) == {"bell_on": "interrupt turn-done"}


def test_a_bell_command_that_names_nothing_it_knows_keeps_nothing():
    br, st, sent, connects = _merged_bridge()

    commands._cmd_bell("+ringing", st, br.config)
    commands._cmd_bell("ringing", st, br.config)          # refused, said
    commands._cmd_bell("", st, br.config)                 # only shows it

    assert own_settings(st) == {}
    assert not session._session_record_file("settings", SID, None).exists()


def test_bell_set_before_the_merge_is_kept_by_it():
    cfg = parse_args([])
    st = init_state_from_config(cfg)

    commands._cmd_bell("rate-hit", st, cfg)

    assert load_session_settings(SID) == {}
    _got_id(SID, cfg, st)
    assert load_session_settings(SID) == {"bell_on": "rate-hit"}


def test_a_session_reopened_rings_as_it_did(monkeypatch, tmp_path):
    save_session_settings(SID, {"bell_on": "none"})
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--bell", "all"], resume=SID)
    assert st.bell_events, "the hub's, until the record is merged"

    _got_id(SID, cfg, st)

    assert st.bell_events == set()
    assert own_settings(st) == {"bell_on": "none"}


def test_a_launchs_bell_beats_what_was_kept_and_is_kept(monkeypatch, tmp_path):
    save_session_settings(SID, {"bell_on": "none", "model": FABLE})
    cfg, st = _new_runtime(monkeypatch, tmp_path, [], resume=SID, bell_on="rate-hit")

    _got_id(SID, cfg, st)

    assert st.bell_events == {"rate-hit"} and st.model == FABLE
    assert load_session_settings(SID) == {"bell_on": "rate-hit", "model": FABLE}


def test_the_hubs_bell_is_not_kept_as_the_sessions(monkeypatch, tmp_path):
    cfg, st = _new_runtime(monkeypatch, tmp_path, ["--bell", "none"])
    assert st.bell_events == set()

    _got_id("S8", cfg, st)

    assert not session._session_record_file("settings", "S8", None).exists()


def test_a_new_transcript_keeps_the_bell_under_its_new_id(monkeypatch, tmp_path):
    cfg, st = _new_runtime(monkeypatch, tmp_path, [])
    _got_id("S1", cfg, st)
    commands._cmd_bell("interrupt", st, cfg)

    _got_id("S2", cfg, st)                                # /clear

    assert load_session_settings("S2") == {"bell_on": "interrupt"}


def test_a_launch_onto_an_open_session_gives_and_keeps_its_bell(monkeypatch):
    """No reconnect: the bell set is read each time it might ring."""
    st, br = _open_session(monkeypatch, {"bell_on": "interrupt"})

    assert st.bell_events == {"interrupt"}
    assert own_settings(st) == {"bell_on": "interrupt"}
    assert load_session_settings("S1") == {"bell_on": "interrupt"}
    assert br.event_queue.empty()


def test_a_launch_without_bell_leaves_the_open_sessions(monkeypatch):
    """Before, a launch that joined the hub always handed over a bell set --
    the default, when it was given none -- and it went over the session's
    own /bell."""
    hub = parse_args([])
    st = init_state_from_config(hub)
    st.session_id = st._settings_merged = "S1"
    commands._cmd_bell("none", st, hub)                   # /bell none
    br = types.SimpleNamespace(event_queue=asyncio.Queue(), config=hub)
    rt = types.SimpleNamespace(rid="R1", state=st, config=hub, bridge=br)
    monkeypatch.setattr(server, "runtimes", {"R1": rt})
    monkeypatch.setattr(server, "config", hub)
    monkeypatch.setattr(server, "_session_to_open", lambda *a, **k: "S1")
    launch = server._hub_launch_kwargs(parse_args(["--resume", "S1"]), None)

    asyncio.run(server.api_session_launch(launch))

    assert st.bell_events == set() and own_settings(st) == {"bell_on": "none"}


def test_a_launch_that_joins_a_hub_hands_over_only_a_bell_it_was_given():
    assert server._hub_launch_kwargs(parse_args([]), None)["bell_on"] is None
    assert server._hub_launch_kwargs(parse_args(["--bell", "none"]), None)["bell_on"] == "none"
    assert server._hub_launch_kwargs(
        parse_args(["--bell", "turn-done", "interrupt"]), None)["bell_on"] == "turn-done interrupt"


def test_the_hubs_launch_gives_its_session_its_bell():
    cfg = parse_args(["--bell", "rate-hit"])
    st = init_state_from_config(cfg)

    server._launch_settings_to_state(cfg, st)

    assert own_settings(st) == {"bell_on": "rate-hit"}


def test_but_a_bell_left_to_the_default_is_not_given():
    cfg = parse_args([])
    st = init_state_from_config(cfg)

    server._launch_settings_to_state(cfg, st)

    assert own_settings(st) == {}


def test_nor_a_restarts_replacements_bell():
    cfg = parse_args(["--bell", "rate-hit", "--wait-port"])
    st = init_state_from_config(cfg)

    server._launch_settings_to_state(cfg, st)

    assert own_settings(st) == {} and st.bell_events == {"rate-hit"}
