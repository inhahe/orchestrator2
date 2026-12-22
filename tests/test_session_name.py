"""The name other Claude sessions address this one by.

Reported 2026-09-22, from a SlateOS lane session::

    i did `/rename Lane A` and then sent `test` and it said: ... I checked
    again and the session is still named os-f5, so I still don't know which
    lane this is.

The model was right. SlateOS's ``scripts/which-lane.py`` reads the lane from
the session's *addressable name* -- the first line of ``ListAgents`` -- and our
``/rename`` set only the *title*. Those are different things held by different
parties:

* the **title** is a ``custom-title`` record in the transcript, which we write;
* the **addressable name** is held by the running **CLI**, which never learns
  about a record we append.

Measured against CLI 2.1.280 before any code was written::

    nothing set                          -> nameprobe-qqmoa2tw-ab
    CLAUDE_CODE_SESSION_NAME=Lane Test   -> Lane Test
    our custom-title record, then resume -> nameprobe-qqmoa2tw-0d
    an agent-name record, then resume    -> nameprobe-qqmoa2tw-1b
    forwarded "/rename Lane Live"        -> Lane Live   (live, no reconnect;
                                            also as a brand-new CLI's first input)

So the name exists only at runtime: set by the CLI's own ``/rename`` or by the
environment at startup, and restored by nothing on disk. Hence two halves:
pass the name on **every** connect, and hand ``/rename`` to the live CLI.

How the CLI answers ``/rename`` (measured, no model involved)::

    SystemMessage session_state_changed running
    SystemMessage init
    AssistantMessage model='<synthetic>' "Session renamed to: Lane Probe"
    ResultMessage success cost=0                  -- about 0.1 s in all
    SystemMessage session_state_changed idle      -- just *after* the result

That is why it is sent as a short exchange and not as a turn or a queued
prompt -- see ``SDKBridge._run_pending_cli_command`` and the tests below.

Why the name is never ``--agent-name``: that flag, like ``ORCH2_AGENT_NAME``,
is set once per *hub*, and every session the hub opens inherits it -- so it
would give every session in the hub the same address.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from claude_agent_sdk import (                          # noqa: E402
    AssistantMessage,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
)

import commands                                        # noqa: E402
from config import DISPATCHER_DEAD, parse_args         # noqa: E402
from hubkit import HANG_S, FakeWS, one_session_hub     # noqa: E402
from sdk_bridge import SDKBridge                        # noqa: E402
from state import State, init_state_from_config         # noqa: E402

ENV = "CLAUDE_CODE_SESSION_NAME"
SID = "5e55-0000-rename"


def _bridge(argv=(), **state_over):
    cfg = parse_args(list(argv))
    st = init_state_from_config(cfg)
    for k, v in state_over.items():
        setattr(st, k, v)

    async def bc(m):
        pass

    return SDKBridge(config=cfg, state=st, broadcaster=bc), st


@pytest.fixture(autouse=True)
def _no_inherited_names(monkeypatch):
    """Names in the developer's shell must not leak into tests."""
    monkeypatch.delenv("ORCH2_AGENT_NAME", raising=False)
    monkeypatch.delenv(ENV, raising=False)


# --------------------------------------------------------------------------
# Passing the name to the CLI
# --------------------------------------------------------------------------

def test_a_person_chosen_title_becomes_the_addressable_name():
    br, _st = _bridge(human_title="Lane A")

    assert br._make_options().env.get(ENV) == "Lane A"


def test_a_rename_made_before_the_session_existed_names_the_cli_it_starts():
    """`/rename` before the first turn only has ``pending_rename`` to go on."""
    br, _st = _bridge(pending_rename="Lane A")

    assert br._make_options().env.get(ENV) == "Lane A"


def test_the_pending_rename_is_the_newer_choice():
    br, _st = _bridge(human_title="Old name", pending_rename="Lane A")

    assert br._make_options().env.get(ENV) == "Lane A"


def test_no_name_leaves_the_cli_to_choose():
    """Unset must mean *absent* -- not an empty string the CLI might take as
    the name."""
    br, _st = _bridge()

    assert ENV not in br._make_options().env


def test_a_blank_title_is_treated_as_no_name():
    br, _st = _bridge(human_title="   ")

    assert ENV not in br._make_options().env


def test_the_name_rides_on_every_connect_not_just_the_first():
    """Nothing on disk restores it -- measured -- so a reconnect or a hub
    restart that did not pass it again would quietly revert to an auto name."""
    br, _st = _bridge(human_title="Lane A")

    first = br._make_options().env.get(ENV)
    second = br._make_options(resume_id="some-session").env.get(ENV)

    assert first == second == "Lane A"


def test_a_sessions_own_agent_name_is_its_address():
    """``--agent-name`` names the session its launch opens, for both
    registries -- the agent-comms identity and what ListAgents shows agree --
    and it outranks the title.  That it is the session's *own* (the hub never
    passes its name on to other sessions) is tests/test_agent_name_per_session.py."""
    br, _st = _bridge(["--agent-name", "Lane-D"], human_title="OS D",
                      pending_rename="Something")

    assert br._make_options().env.get(ENV) == "Lane-D"


def test_the_bridge_never_takes_a_name_from_the_environment(monkeypatch):
    """The hub's environment is every session's environment, so a name read
    from it would be every session's name.  ORCH2_AGENT_NAME is read once, by
    the launch it was set for (config.py), and never here."""
    br, _st = _bridge()
    monkeypatch.setenv("ORCH2_AGENT_NAME", "Lane C")

    assert ENV not in br._make_options().env


def _cli_env(opts) -> dict:
    """What the CLI is actually started with: the SDK layers options.env over
    this process's whole environment (subprocess_cli.py, ``process_env =
    {**inherited_env, ..., **self._options.env, ...}``)."""
    return {**os.environ, **opts.env}


def test_a_name_this_process_inherited_is_not_passed_on(monkeypatch):
    """A hub started from inside a named session -- an agent launching it
    from its Bash tool -- carries that session's name in its environment,
    and options.env can add a variable but never remove one."""
    monkeypatch.setenv(ENV, "Lane Z")
    br, _st = _bridge()

    assert ENV not in _cli_env(br._make_options())


def test_an_inherited_name_does_not_beat_the_sessions_own(monkeypatch):
    monkeypatch.setenv(ENV, "Lane Z")
    br, _st = _bridge(human_title="Lane A")

    assert _cli_env(br._make_options())[ENV] == "Lane A"


# --------------------------------------------------------------------------
# Only a name a person chose
# --------------------------------------------------------------------------

def _session_file(tmp_path, sid, records):
    from session import _sanitize_cwd
    project = tmp_path / "projects" / _sanitize_cwd(str(tmp_path / "work"))
    project.mkdir(parents=True, exist_ok=True)
    path = project / f"{sid}.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n",
                    encoding="utf-8")
    return path


def test_an_ai_summary_is_never_used_as_the_name(tmp_path):
    """The CLI withholds names "not chosen by a human" from exactly this role.
    A peer called "Fixing the parser bug in lexer.rs" is useless."""
    from session import read_human_title
    sid = "aaaa1111-0000"
    _session_file(tmp_path, sid, [
        {"type": "user", "sessionId": sid, "message": {"role": "user", "content": "x"}},
        {"type": "ai-title", "aiTitle": "Fixing the parser bug", "sessionId": sid},
    ])

    assert read_human_title(sid, str(tmp_path)) is None


def test_a_custom_title_is_used(tmp_path):
    from session import read_human_title
    sid = "bbbb2222-0000"
    _session_file(tmp_path, sid, [
        {"type": "user", "sessionId": sid, "message": {"role": "user", "content": "x"}},
        {"type": "ai-title", "aiTitle": "Some summary", "sessionId": sid},
        {"type": "custom-title", "customTitle": "Lane A", "sessionId": sid},
    ])

    assert read_human_title(sid, str(tmp_path)) == "Lane A"


def test_the_name_is_the_title_the_user_sees(tmp_path, monkeypatch):
    """A rename pin overrides a stale custom-title record the CLI wrote back;
    the tab shows the pinned title, so that is the name, too."""
    import session
    from session import read_human_title
    sid = "cccc3333-0000"
    path = _session_file(tmp_path, sid, [
        {"type": "user", "sessionId": sid, "message": {"role": "user", "content": "x"}},
        {"type": "custom-title", "customTitle": "Old", "sessionId": sid},
    ])
    monkeypatch.setattr(session, "_load_rename_pins", lambda: {
        str(path): {"title": "Lane A", "stale": ["Old"]}})

    assert read_human_title(sid, str(tmp_path)) == "Lane A"


def test_a_missing_session_has_no_human_title(tmp_path):
    from session import read_human_title

    assert read_human_title("does-not-exist", str(tmp_path)) is None


# --------------------------------------------------------------------------
# Whose name: the session the connect lands on
# --------------------------------------------------------------------------

class _Stop(Exception):
    pass


def _capture_connects(monkeypatch, titles, reads=None, fail_reads=0):
    """Stub the SDK client (record the env each connect would start the CLI
    with) and the disk read of the title (``titles`` maps sid -> title)."""
    import sdk_bridge
    envs: list[dict] = []
    failures = {"left": fail_reads}

    def fake_read(sid, cfg=None):
        if reads is not None:
            reads.append(sid)
        if failures["left"]:
            failures["left"] -= 1
            raise OSError("transcript locked")
        return titles.get(sid)

    class _Client:
        def __init__(self, options=None):
            envs.append(dict(options.env))

        async def connect(self):
            raise _Stop()

        async def disconnect(self):
            pass

    monkeypatch.setattr(sdk_bridge, "read_human_title", fake_read)
    monkeypatch.setattr(sdk_bridge, "ClaudeSDKClient", _Client)
    return envs


def _connect(br, resume_id=None):
    with pytest.raises(Exception):
        asyncio.run(br.connect(resume_id=resume_id))


def test_connect_loads_the_title_from_disk(monkeypatch):
    """After a hub restart the name is only on disk; connect must read it
    before building the options, or the restarted CLI comes up nameless."""
    envs = _capture_connects(monkeypatch, {"sid-x": "Lane A"})
    br, _st = _bridge()

    _connect(br, "sid-x")

    assert envs[-1].get(ENV) == "Lane A"


def test_a_hub_restart_names_the_cli_from_the_session_it_resumes(monkeypatch):
    """A runtime restored by the hub resumes through ``_initial_resume_id``,
    not a ``resume_id`` argument."""
    envs = _capture_connects(monkeypatch, {"sid-x": "Lane A"})
    br, _st = _bridge()
    br._initial_resume_id = "sid-x"

    _connect(br)

    assert envs[-1].get(ENV) == "Lane A"


def test_a_reconnect_to_the_same_session_does_not_reread_it(monkeypatch):
    """/model, /effort and friends reconnect the same session; its title is
    already known, and reading it means reading the transcript."""
    reads: list[str] = []
    envs = _capture_connects(monkeypatch, {"sid-x": "Lane A"}, reads)
    br, _st = _bridge()

    _connect(br, "sid-x")
    _connect(br, "sid-x")

    assert reads == ["sid-x"]
    assert envs[-1].get(ENV) == "Lane A"


def test_a_rename_in_this_runtime_is_not_undone_by_a_reconnect(monkeypatch):
    """The disk read is skipped for the session /rename just named; what it
    set must be what the next CLI starts with."""
    envs = _capture_connects(monkeypatch, {"sid-x": "Stale"})
    br, st = _bridge()
    st.session_id = "sid-x"
    monkeypatch.setattr(commands, "write_session_title", lambda *a, **k: None)
    commands.try_immediate_command("rename", "Lane A", st, parse_args([]))

    _connect(br, "sid-x")

    assert envs[-1].get(ENV) == "Lane A"


def test_another_session_does_not_inherit_the_name(monkeypatch):
    """One tab, two sessions: each answers to its own title, or to none."""
    envs = _capture_connects(monkeypatch, {"sid-a": "Lane A"})
    br, _st = _bridge()

    _connect(br, "sid-a")
    _connect(br, "sid-b")

    assert envs[0].get(ENV) == "Lane A"
    assert ENV not in envs[1]


def test_a_new_session_starts_unnamed(monkeypatch):
    """/clear: the connect at its bottom lands on no session at all."""
    envs = _capture_connects(monkeypatch, {"sid-a": "Lane A"})
    br, st = _bridge()
    _connect(br, "sid-a")
    st.session_id = None

    _connect(br)

    assert ENV not in envs[-1]


def test_a_failed_read_is_tried_again_on_the_next_connect(monkeypatch):
    """A locked transcript must cost one connect's name, not the session's."""
    envs = _capture_connects(monkeypatch, {"sid-x": "Lane A"}, fail_reads=1)
    br, _st = _bridge()

    _connect(br, "sid-x")
    _connect(br, "sid-x")

    assert ENV not in envs[0]
    assert envs[1].get(ENV) == "Lane A"


# --------------------------------------------------------------------------
# /rename
# --------------------------------------------------------------------------

def _rename(state, title, monkeypatch):
    monkeypatch.setattr(commands, "write_session_title", lambda *a, **k: None)
    return commands.try_immediate_command("rename", title, state, parse_args([]))


def _text(res) -> str:
    return " ".join((m.get("data") or {}).get("message", "") for m in res.messages)


def test_rename_records_the_title_as_human_chosen(monkeypatch):
    st = State()
    st.session_id = "sid-1"

    _rename(st, "Lane A", monkeypatch)

    assert (st.human_title, st.human_title_sid) == ("Lane A", "sid-1")


def test_rename_forwards_itself_to_the_live_cli(monkeypatch):
    """The CLI renames itself live when handed its own /rename -- measured --
    which avoids a reconnect that would reload the whole transcript."""
    st = State()
    st.session_id = "sid-1"

    res = _rename(st, "Lane A", monkeypatch)

    assert res.forward_to_sdk is True
    assert res.forward_payload == "/rename Lane A"


def test_rename_says_the_name_is_now_addressable(monkeypatch):
    """The confusion reported was exactly that a title and an address are
    different things. Say which one was set."""
    st = State()
    st.session_id = "sid-1"

    res = _rename(st, "Lane A", monkeypatch)

    assert "address" in _text(res).lower()


def test_rename_during_a_turn_says_when_it_takes_effect(monkeypatch):
    """The live rename waits for the turn; saying "now" would be the same
    misunderstanding the report was about."""
    st = State()
    st.session_id = "sid-1"
    st.busy = True

    res = _rename(st, "Lane A", monkeypatch)

    assert "once the current turn ends" in _text(res)


def test_rename_before_the_session_exists_still_names_it(monkeypatch):
    """No session id yet: the title is pending, and the CLI that is already
    running is told anyway -- its own /rename as its first input names it and
    starts the session (measured)."""
    st = State()
    st.session_id = None

    res = _rename(st, "Lane A", monkeypatch)

    assert st.pending_rename == "Lane A"
    assert res.forward_payload == "/rename Lane A"


# --------------------------------------------------------------------------
# Handing it to the bridge
# --------------------------------------------------------------------------

class _FakeRT:
    def __init__(self, busy=False, connected=True, blocked=None):
        self.bridge, self.state = _bridge()
        self.state.busy = busy
        self.state.connect_blocked_msg = blocked
        self.bridge.client = object() if connected else None
        self.rid = "R1"


def _forward(rt):
    import server
    asyncio.run(server._forward_cli_command(rt, "/rename Lane A"))


def test_an_idle_session_gets_it_straight_away():
    rt = _FakeRT()

    _forward(rt)

    assert _waiting(rt.bridge) == "/rename Lane A"
    assert rt.bridge.event_queue.get_nowait() == ("cli-command", "")


def test_a_busy_session_does_not_get_it_as_a_queued_prompt():
    """Queued prompts are echoed as "You: ..." when sent, and "merge all"
    would glue the next real prompt onto the rename -- which the CLI would
    then take as part of the title."""
    rt = _FakeRT(busy=True)

    _forward(rt)

    assert not rt.state.queued_prompts
    assert _waiting(rt.bridge) == "/rename Lane A"


def test_no_connected_cli_means_nothing_to_tell():
    """The name is passed at the next connect anyway."""
    rt = _FakeRT(connected=False)

    _forward(rt)

    assert rt.bridge._pending_cli_command is None
    assert rt.bridge.event_queue.empty()


def test_a_session_blocked_on_a_duplicate_is_left_alone():
    rt = _FakeRT(blocked="already open elsewhere")

    _forward(rt)

    assert rt.bridge._pending_cli_command is None


def test_the_newest_rename_wins():
    br, _st = _bridge()

    br.request_cli_command("/rename Lane A")
    br.request_cli_command("/rename Lane B")

    assert _waiting(br) == "/rename Lane B"


# --------------------------------------------------------------------------
# The exchange: sent the way a prompt is, but not a turn
# --------------------------------------------------------------------------

def _state_msg(s):
    return SystemMessage(subtype="session_state_changed",
                         data={"type": "system", "subtype": "session_state_changed",
                               "state": s, "session_id": SID})


def _init_msg(sid=SID):
    return SystemMessage(subtype="init",
                         data={"type": "system", "subtype": "init", "session_id": sid})


def _result_msg():
    return ResultMessage(subtype="success", duration_ms=90, duration_api_ms=0,
                         is_error=False, num_turns=0, session_id=SID,
                         total_cost_usd=0)


def _as_measured(text):
    """What CLI 2.1.280 sends back for /rename (see the module docstring)."""
    title = text.split(" ", 1)[1]
    return [
        _state_msg("running"),
        _init_msg(),
        AssistantMessage(content=[TextBlock(f"Session renamed to: {title}")],
                         model="<synthetic>"),
        _result_msg(),
        _state_msg("idle"),
    ]


class _CLI:
    """A connected CLI, delivered through the real dispatcher's routing
    (``_route``): to ``turn_msg_queue`` while ``turn_active`` is set, to the
    ghost-turn path otherwise.  One message per loop step, so the rule is
    applied at delivery time, as it is for real."""

    def __init__(self, br, script=_as_measured, burst=False):
        self.br = br
        self.script = script
        # burst: everything arrives before the consumer runs once -- output
        # that is already queued by the time the first message is looked at.
        self.burst = burst
        self.sent: list[str] = []
        self.feeds: list[asyncio.Task] = []

    async def query(self, text):
        self.sent.append(text)
        self.feeds.append(asyncio.create_task(self._feed(self.script(text))))

    async def _feed(self, msgs):
        for m in msgs:
            if not self.burst:
                await asyncio.sleep(0)
            await self.br._route(m)

    async def settle(self):
        for t in self.feeds:
            await t


def _live(script=_as_measured, burst=False):
    cfg = parse_args([])
    st = init_state_from_config(cfg)
    sent: list[dict] = []

    async def bc(m):
        sent.append(m)

    br = SDKBridge(config=cfg, state=st, broadcaster=bc)
    cli = _CLI(br, script, burst)
    br.client = cli
    return br, st, cli, sent


def _run(br, cli):
    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
    asyncio.run(go())


def test_an_idle_cli_is_renamed():
    br, _st, cli, _sent = _live()
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert cli.sent == ["/rename Lane A"]
    assert br._pending_cli_command is None


def test_it_is_not_a_turn():
    """No turn markers, no turn booked, no "You:" echo: nothing the user did
    reached the model."""
    br, st, cli, sent = _live()
    turns = st.turns
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    kinds = {m.get("type") for m in sent}
    assert not kinds & {"turn_start", "turn_end", "user_message"}, kinds
    assert st.turns == turns


def test_the_cli_reply_is_not_rendered_as_the_assistant():
    """/rename already answered the user; "Session renamed to: ..." arriving as
    an assistant turn would be a ghost reply to nothing."""
    br, _st, cli, sent = _live()
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert "Session renamed" not in json.dumps(sent)
    assert not br.state.busy


def test_it_does_not_cancel_a_scheduled_loop_wakeup():
    """run_turn cancels the model's wakeup, because a turn starting means its
    plan was superseded.  A rename supersedes nothing -- and the loops here run
    unattended, so a cancelled one is noticed hours later, if at all."""
    br, _st, cli, _sent = _live()
    br.request_cli_command("/rename Lane A")

    async def go():
        br._wakeup_task = asyncio.create_task(asyncio.sleep(60))
        await br._run_pending_cli_command()
        await cli.settle()
        cancelled = br._wakeup_task.cancelled() or br._wakeup_task.done()
        br._wakeup_task.cancel()
        return cancelled

    assert asyncio.run(go()) is False


def test_the_stream_is_released_afterwards():
    """Left set, ``turn_active`` would route the next ghost turn's output into
    a queue nobody reads."""
    br, _st, cli, _sent = _live()
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert not br.turn_active.is_set()


def test_the_reply_is_read_while_the_stream_is_claimed():
    """If the stream were not claimed, the reply would be a ghost turn."""
    br, st, cli, _sent = _live()
    br.request_cli_command("/rename Lane A")
    seen = []
    orig = br.client.query

    async def query(text):
        seen.append(br.turn_active.is_set())
        await orig(text)

    br.client.query = query

    _run(br, cli)

    assert seen == [True]


def test_a_brand_new_session_learns_its_id_from_the_exchange(monkeypatch):
    """The pending path: /rename is the CLI's first input, so the init that
    creates the session arrives here, and is handled as a turn's would be."""
    import sdk_bridge
    monkeypatch.setattr(sdk_bridge, "write_session_title", lambda *a, **k: None)
    br, st, cli, _sent = _live()
    st.session_id = None
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert st.session_id == SID


@pytest.mark.parametrize("why", ["busy", "connecting", "turn", "dead", "no-client",
                                 "cli-running"])
def test_it_waits_when_the_cli_is_not_free(why):
    """Never into a running turn -- the CLI can absorb a prompt sent there and
    drop it (``absorbed_mid_turn``) -- nor a ghost turn, a connect, a dead
    process, or a turn the CLI has announced but not yet shown output for."""
    br, st, cli, _sent = _live()
    if why == "busy":
        st.busy = True
    elif why == "connecting":
        st.connecting = True
    elif why == "turn":
        br.turn_active.set()
    elif why == "dead":
        br._transport_dead = True
    elif why == "no-client":
        br.client = None
    elif why == "cli-running":
        br._cli_state = "running"
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert cli.sent == []
    assert _waiting(br) == "/rename Lane A", "dropped instead of kept"


def _model_turn(text):
    return [
        _state_msg("running"),
        _init_msg(),
        AssistantMessage(content=[TextBlock("OK")], model="claude-opus-5"),
        _result_msg(),
        _state_msg("idle"),
    ]


def test_a_rename_after_a_real_turn_is_not_held_up():
    """Found by the end-to-end run against CLI 2.1.280, not by the tests: the
    CLI's "idle" arrives in the same instant as the result (measured), so the
    dispatcher routes it into the turn's queue -- which the next turn start
    throws away unread.  Waiting for it alone left every rename made after a
    real turn pending indefinitely."""
    br, _st, cli, _sent = _live(_model_turn, burst=True)

    async def go():
        await br.run_turn("Reply with just the word OK.")
        await cli.settle()
        cli.script = _as_measured
        br.request_cli_command("/rename Lane A")
        await br._run_pending_cli_command()
        await cli.settle()

    asyncio.run(go())

    assert cli.sent == ["Reply with just the word OK.", "/rename Lane A"]


def test_a_second_rename_is_not_held_up_by_the_first():
    """The exchange's own "idle" lands the same way."""
    br, _st, cli, _sent = _live(burst=True)

    async def go():
        br.request_cli_command("/rename Lane A")
        await br._run_pending_cli_command()
        await cli.settle()
        br.request_cli_command("/rename Lane B")
        await br._run_pending_cli_command()
        await cli.settle()

    asyncio.run(go())

    assert cli.sent == ["/rename Lane A", "/rename Lane B"]


def test_a_rename_asked_for_while_the_last_turn_is_handed_on_is_the_one_sent(
        monkeypatch):
    """Before it claims the stream, the exchange hands on what came after the
    last turn's result, which awaits: a rename asked for meanwhile is the
    newest, and the one sent.  Read before that and emptied after, the slot
    lost it, and sent the older one."""
    br, _st, cli, _sent = _live()
    br.request_cli_command("/rename Lane A")
    br._after_result = [_rate_limit_news()]
    real = br._handle_async_message
    asked = []

    async def renamed_meanwhile(msg):
        if not asked:
            asked.append(True)
            br.request_cli_command("/rename Lane B")
        await real(msg)

    monkeypatch.setattr(br, "_handle_async_message", renamed_meanwhile)

    _run(br, cli)

    assert cli.sent == ["/rename Lane B"]
    assert br._pending_cli_command is None


def test_the_cli_saying_it_started_a_turn_is_recorded():
    """A background task's notification starts a turn seconds before its
    first output flips ``state.busy``; "running" is the only early signal."""
    br, _st, _cli, _sent = _live()

    asyncio.run(br._route(_state_msg("running")))

    assert br._cli_state == "running"


def test_a_turn_that_got_there_first_is_rendered_not_swallowed():
    """The model's answer to a background task, arriving in the instant we
    looked idle, belongs on screen -- all of it, not only the first message."""
    def model_first(text):
        return [
            AssistantMessage(content=[TextBlock("The build finished.")],
                             model="claude-opus-5"),
            AssistantMessage(content=[TextBlock("All 312 tests pass.")],
                             model="claude-opus-5"),
        ]

    br, _st, cli, sent = _live(model_first)
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    rendered = json.dumps(sent)
    assert "The build finished." in rendered
    assert "All 312 tests pass." in rendered
    assert not br.turn_active.is_set()


def test_output_already_queued_behind_it_is_rendered_too():
    """Once the stream is released the dispatcher sends the rest of the turn
    to the ghost path itself -- but whatever it had already queued for us
    would otherwise sit there until the next turn start throws it away."""
    def model_burst(text):
        return [
            AssistantMessage(content=[TextBlock("The build finished.")],
                             model="claude-opus-5"),
            AssistantMessage(content=[TextBlock("All 312 tests pass.")],
                             model="claude-opus-5"),
        ]

    br, _st, cli, sent = _live(model_burst, burst=True)
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert "All 312 tests pass." in json.dumps(sent)
    assert br.turn_msg_queue.empty()


def test_a_tool_call_is_the_model_too():
    def model_tool(text):
        return [AssistantMessage(
            content=[ToolUseBlock(id="t1", name="Bash", input={"command": "ls"})],
            model="claude-opus-5")]

    br, st, cli, _sent = _live(model_tool)
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert st.busy, "the model's turn was not handed to the ghost-turn path"


def _said(text, model="claude-opus-5"):
    return AssistantMessage(content=[TextBlock(text)], model=model)


def _answer(text):
    """The CLI's own answer to *text*, a /rename (measured)."""
    return _said(f"Session renamed to: {text.split(' ', 1)[1]}", "<synthetic>")


def _waiting(br):
    """The text of the CLI command waiting to be sent, if any."""
    cmd = br._pending_cli_command
    return cmd and cmd.text


def _drop_wakeups(br):
    while not br.event_queue.empty():
        br.event_queue.get_nowait()


class _WatchedLock(asyncio.Lock):
    """The bridge's ``_after_result_lock``, saying when something has had to
    wait for it."""

    def __init__(self):
        super().__init__()
        self.waited = asyncio.Event()

    async def acquire(self):
        if self.locked():
            self.waited.set()
        return await super().acquire()


def test_the_rest_of_the_turn_waits_behind_what_was_handed_over():
    """The exchange hands the ghost-turn path what it had read of the turn
    that got there first, and the dispatcher routes the rest of that turn
    there itself meanwhile.  Handled at once, the turn's result ended the
    ghost turn before what was handed over had all been drawn, and the rest
    of it opened a ghost turn of its own, which nothing ended."""
    br, st, cli, sent = _live(lambda text: [_said("The build finished."),
                                           _said("All 312 tests pass.")],
                              burst=True)
    lock = br._after_result_lock = _WatchedLock()
    rest: list[asyncio.Task] = []

    async def bc(m):
        sent.append(m)
        if m.get("content") != "The build finished.":
            return
        # Drawing it takes a while, and the turn's result is read meanwhile:
        # held here until that is handled, or has to wait for this.
        rest.append(asyncio.create_task(br._route(_result_msg())))
        waits = asyncio.create_task(lock.waited.wait())
        await asyncio.wait([rest[0], waits], return_when=asyncio.FIRST_COMPLETED)
        waits.cancel()

    br.broadcast = bc
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await asyncio.gather(*rest)
        await cli.settle()

    asyncio.run(go())

    shown = [m.get("content") or m["type"] for m in sent
             if m["type"] in ("assistant_text", "turn_end")]
    assert shown == ["The build finished.", "All 312 tests pass.", "turn_end"]
    assert not st.busy, "a ghost turn was left open with nothing to end it"


def test_what_is_handed_over_keeps_the_order_the_cli_sent_it():
    """All of it already read when the exchange looks: the turn's result is
    in the exchange's queue and what came after it waits where a turn of
    ours' result leaves it.  Handed on, the queue's goes first."""
    def two_turns(text):
        return [_state_msg("running"), _init_msg(), _said("The build finished."),
                _result_msg(), _init_msg(), _said("And the deploy."),
                _result_msg(), _state_msg("idle")]

    br, st, cli, sent = _live(two_turns, burst=True)
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    shown = [m.get("content") or m["type"] for m in sent
             if m["type"] in ("assistant_text", "turn_end")]
    assert shown == ["The build finished.", "turn_end", "And the deploy.", "turn_end"]
    assert not st.busy


class _Prompt:
    """A CLI whose answer to what it is sent is all routed before the send
    returns: already queued when the exchange first looks."""

    def __init__(self, br, script):
        self.br = br
        self.script = script

    async def query(self, text):
        for m in self.script:
            await self.br._route(m)


def test_what_is_queued_as_the_wait_runs_out_is_handed_over_too():
    """The exchange's wait can run out with a turn's output already queued
    behind what it was handling -- Python's wait_for cancels a get that has
    no time left before it runs.  Left there, the next claim dropped it."""
    br, _st, _cli, sent = _live()
    br.client = _Prompt(br, [_init_msg(), _said("The build finished.")])
    br.CLI_COMMAND_TIMEOUT_S = 0
    br.request_cli_command("/rename Lane A")

    asyncio.run(br._run_pending_cli_command())

    assert "The build finished." in json.dumps(sent), "it was left in the queue"
    assert br.turn_msg_queue.empty()


def test_a_dead_cli_just_after_the_answer_is_recovered():
    """The dispatcher died with the stream still claimed, its result read:
    it left recovery to the exchange, which must not leave its word queued."""
    br, _st, _cli, _sent = _live()

    class DiesAfterAnswering(_Prompt):
        async def query(self, text):
            await super().query(text)
            # What the dispatcher queues as it dies with the stream claimed.
            await br.turn_msg_queue.put(DISPATCHER_DEAD)

    br.client = DiesAfterAnswering(br, [_init_msg(), _answer("/rename Lane A"),
                                        _result_msg()])
    br.request_cli_command("/rename Lane A")

    asyncio.run(br._run_pending_cli_command())

    from sdk_bridge import _CONNECT_TRANSPORT_DEAD
    assert ("connect", _CONNECT_TRANSPORT_DEAD) in list(br.event_queue._queue)


def test_a_dead_cli_met_during_the_hand_over_is_recovered():
    br, _st, cli, sent = _live(lambda text: [_said("The build finished."),
                                            DISPATCHER_DEAD], burst=True)
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    from sdk_bridge import _CONNECT_TRANSPORT_DEAD
    assert ("connect", _CONNECT_TRANSPORT_DEAD) in list(br.event_queue._queue)
    assert "The build finished." in json.dumps(sent)


def _a_turn_then_the_command(text):
    """A turn of the model's reached the CLI first.  The CLI drains no slash
    command into a turn (its query.ts), and runs what it holds straight
    after, before it says idle (print.ts, drainCommandQueue)."""
    return [_state_msg("running"), _init_msg(), _said("The build finished."),
            _result_msg(), _init_msg(), _answer(text), _result_msg(),
            _state_msg("idle")]


def test_the_answer_after_the_turn_that_got_there_first_is_no_turn():
    """It is the exchange's, come late: not drawn as the model's, nor a turn
    of its own, and the command is not owed any more."""
    br, st, cli, sent = _live(_a_turn_then_the_command)
    turns = st.turns
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    drawn = json.dumps(sent)
    assert "The build finished." in drawn
    assert "Session renamed" not in drawn
    assert [m["type"] for m in sent].count("turn_end") == 1
    assert st.turns == turns + 1
    assert not st.busy
    assert br._pending_cli_command is None
    assert cli.sent == ["/rename Lane A"], "asked again though it was answered"


def _owing(script_after):
    """A bridge whose CLI owes the answer to /rename Lane A, a turn of the
    model's having got there first, and then sends *script_after*."""
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in script_after:
            await br._route(m)

    asyncio.run(go())
    return br, st, sent


def _drawn_texts(sent):
    return [m["content"] for m in sent if m["type"] == "assistant_text"]


def test_the_clis_other_words_of_its_own_are_not_taken_for_the_answer():
    """An API error's notice is the CLI's own output too, and not all of them
    say their error: in the turn the answer waits behind, it is drawn."""
    _br, _st, sent = _owing([
        _said("API Error: Repeated 529 Overloaded errors", "<synthetic>"),
        _result_msg(),
        _init_msg(), _answer("/rename Lane A"), _result_msg(),
        _state_msg("idle")])

    assert _drawn_texts(sent) == ["The build finished.",
                                  "API Error: Repeated 529 Overloaded errors"]


def test_the_models_words_are_not_taken_for_the_answer():
    _br, _st, sent = _owing([
        _said("Session renamed to: Lane A, as you asked."), _result_msg(),
        _init_msg(), _answer("/rename Lane A"), _result_msg(),
        _state_msg("idle")])

    assert _drawn_texts(sent) == ["The build finished.",
                                  "Session renamed to: Lane A, as you asked."]


def test_once_the_cli_is_idle_it_owes_nothing():
    """It has run all it held then: what it owed is lost, and nothing of it
    is owed any more."""
    br, _st, _sent = _owing([_result_msg(), _state_msg("idle")])

    assert br._cli_command_owed is None


def test_a_command_the_cli_goes_idle_without_answering_is_sent_again():
    """A CLI that dropped it, unlike the one measured, would take the name
    only at its next start.  Once it is idle, it is asked again."""
    br, _st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished."),
        _result_msg(), _state_msg("idle")])
    br.request_cli_command("/rename Lane A")
    _drop_wakeups(br)

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        woken = ("cli-command", "") in list(br.event_queue._queue)
        cli.script = _as_measured
        await br._run_pending_cli_command()
        await cli.settle()
        return woken

    assert asyncio.run(go()), "the worker was not woken to send it again"
    assert cli.sent == ["/rename Lane A", "/rename Lane A"]
    assert br._pending_cli_command is None


def test_a_rename_asked_for_since_is_not_undone_by_the_one_dropped():
    """The newest rename wins, here too."""
    br, _st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        br.request_cli_command("/rename Lane B")
        for m in (_result_msg(), _state_msg("idle")):
            await br._route(m)

    asyncio.run(go())

    assert _waiting(br) == "/rename Lane B"


def test_a_command_older_than_one_sent_since_is_never_sent_again():
    """The newest wins, here too: once a newer one has been sent, the CLI's
    going idle without answering an older one sends nothing."""
    br, _st, cli, _sent = _live(lambda text: [_init_msg(),
                                             _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        await br._route(_result_msg())
        cli.script = _as_measured
        br.request_cli_command("/rename Lane B")
        await br._run_pending_cli_command()
        await cli.settle()

    asyncio.run(go())

    assert cli.sent == ["/rename Lane A", "/rename Lane B"]
    assert br._pending_cli_command is None, "the older name was to go after it"


def test_every_answer_owed_is_taken_not_only_the_last():
    """Two commands the exchange let go of the stream before -- one whose wait
    ran out, one a turn got ahead of -- are answered after that turn, in the
    order they were sent."""
    br, st, cli, sent = _live(lambda text: [])
    br.CLI_COMMAND_TIMEOUT_S = 0.05
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        br.CLI_COMMAND_TIMEOUT_S = SDKBridge.CLI_COMMAND_TIMEOUT_S
        cli.script = lambda text: [_init_msg(), _said("The build finished.")]
        br.request_cli_command("/rename Lane B")
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(),
                  _init_msg(), _answer("/rename Lane A"), _result_msg(),
                  _init_msg(), _answer("/rename Lane B"), _result_msg(),
                  _state_msg("idle")):
            await br._route(m)

    asyncio.run(go())

    assert "Session renamed" not in json.dumps(sent)
    assert [m["type"] for m in sent].count("turn_end") == 1
    assert br._pending_cli_command is None


def test_an_answer_later_than_the_exchange_waits_is_no_turn_either():
    """A turn that got there first and shows nothing for the exchange's whole
    wait -- a long first thought -- leaves the exchange with no answer, and
    the answer comes after that turn."""
    br, st, cli, sent = _live(lambda text: [_state_msg("running"), _init_msg()])
    br.CLI_COMMAND_TIMEOUT_S = 0.05
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_said("The build finished."), _result_msg(), _init_msg(),
                  _answer("/rename Lane A"), _result_msg(), _state_msg("idle")):
            await br._route(m)

    asyncio.run(go())

    drawn = json.dumps(sent)
    assert "The build finished." in drawn
    assert "Session renamed" not in drawn
    assert [m["type"] for m in sent].count("turn_end") == 1
    assert not st.busy


def test_a_cli_that_never_answers_is_not_asked_again_and_again():
    """Asked again after no answer at all, a CLI that does not answer the
    command would be asked it forever."""
    br, _st, cli, _sent = _live(lambda text: [])
    br.CLI_COMMAND_TIMEOUT_S = 0.05
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await br._route(_state_msg("idle"))

    asyncio.run(go())

    assert br._pending_cli_command is None
    assert cli.sent == ["/rename Lane A"]


class _NewCLI:
    """An SDK client that connects and then says nothing."""

    def __init__(self, options=None):
        pass

    async def connect(self):
        pass

    async def disconnect(self):
        pass

    async def receive_messages(self):
        while True:
            await asyncio.sleep(3600)
            yield None      # pragma: no cover


def test_a_new_cli_holds_nothing_the_old_one_was_sent(monkeypatch):
    """The command went with the CLI that held it, and the new one starts
    with the name: its going idle sends nothing again."""
    import sdk_bridge
    br, _st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished."),
        _result_msg()])
    br.request_cli_command("/rename Lane A")
    monkeypatch.setattr(sdk_bridge, "ClaudeSDKClient", _NewCLI)

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        await br.connect()
        br._dispatcher_task.cancel()
        await asyncio.gather(br._dispatcher_task, return_exceptions=True)
        for m in (_state_msg("running"), _state_msg("idle")):
            await br._route(m)

    asyncio.run(go())

    assert br._pending_cli_command is None, "sent again to the new CLI"


def test_a_turn_slow_to_begin_is_not_taken_for_the_answers_loss():
    """The CLI begins the turn the command waits behind only after the
    exchange gave up -- a hook it runs before the turn's init, say -- so the
    init the exchange did not see comes after.  That turn is not one after
    the command: the model's words in it say nothing of the answer, which
    comes after it."""
    br, _st, cli, sent = _live(lambda text: [])
    br.CLI_COMMAND_TIMEOUT_S = 0.05
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._route(_result_msg())          # a turn that ended before
        await br._run_pending_cli_command()
        for m in (_state_msg("running"), _init_msg(), _said("The build finished."),
                  _result_msg(), _init_msg(), _answer("/rename Lane A"),
                  _result_msg(), _state_msg("idle")):
            await br._route(m)

    asyncio.run(go())

    drawn = json.dumps(sent)
    assert "The build finished." in drawn
    assert "Session renamed" not in drawn


def test_a_rename_while_a_turn_starts_is_not_undone_by_its_title_read(monkeypatch):
    """A turn's init reads the session's title, off the event loop: a
    /rename made while it read is newer than what the read found."""
    import threading
    import sdk_bridge
    reading, go_on = threading.Event(), threading.Event()

    def slow_read(sid, cfg=None):
        reading.set()
        go_on.wait(30)
        return "Old title"

    monkeypatch.setattr(sdk_bridge, "read_session_title", slow_read)
    monkeypatch.setattr(commands, "write_session_title", lambda *a, **k: None)
    br, st, _cli, _sent = _live()
    st.session_id = SID
    st.session_title = "Old title"

    async def go():
        init = asyncio.create_task(
            br._handle_system_message(_init_msg(), during_turn=False))
        assert await asyncio.to_thread(reading.wait, 30)
        await commands.run_immediate_command("rename", "Lane A", st, br.config)
        go_on.set()
        await init

    asyncio.run(go())

    assert st.session_title == "Lane A"


def test_a_rename_and_one_back_while_a_turn_starts_are_not_undone(monkeypatch):
    """Two renames while the read runs, the second back to the title shown:
    the read found the first, and is older than both."""
    import threading
    import sdk_bridge
    reading, go_on = threading.Event(), threading.Event()

    def slow_read(sid, cfg=None):
        reading.set()
        go_on.wait(30)
        return "Lane A"

    monkeypatch.setattr(sdk_bridge, "read_session_title", slow_read)
    monkeypatch.setattr(commands, "write_session_title", lambda *a, **k: None)
    br, st, _cli, _sent = _live()
    st.session_id = SID
    st.session_title = "Old title"

    async def go():
        init = asyncio.create_task(
            br._handle_system_message(_init_msg(), during_turn=False))
        assert await asyncio.to_thread(reading.wait, 30)
        await commands.run_immediate_command("rename", "Lane A", st, br.config)
        await commands.run_immediate_command("rename", "Old title", st, br.config)
        go_on.set()
        await init

    asyncio.run(go())

    assert st.session_title == "Old title"


def _limit_notice():
    """The CLI's notice of a usage limit, which ends the turn it comes in:
    words of its own, which say their error."""
    return AssistantMessage(content=[TextBlock("You've hit your limit, resets 3pm")],
                            model="<synthetic>", error="rate_limit")


def test_the_clis_notice_in_a_turn_that_got_there_first_is_not_the_answer():
    """A background task's turn runs into the usage limit in the instant the
    command is sent: the CLI's notice comes first, where the answer would,
    but says its error.  It is drawn, and the answer after the turn is not."""
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _limit_notice(), _result_msg(),
        _init_msg(), _answer(text), _result_msg(), _state_msg("idle")])
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    drawn = json.dumps(sent)
    assert "You've hit your limit" in drawn
    assert "Session renamed" not in drawn
    assert not st.busy


def _errored_result():
    """The result of a turn that ended on the CLI's notice of an API error,
    which reports the error whether the notice said it or not."""
    return ResultMessage(subtype="success", duration_ms=90, duration_api_ms=40,
                         is_error=True, num_turns=1, session_id=SID,
                         total_cost_usd=0)


def _notice_without_error():
    """The CLI's notice of an API error that does not say its error (its
    source's query.ts makes some so)."""
    return _said("API Error: Repeated 529 Overloaded errors", "<synthetic>")


def test_a_notice_whose_result_reports_its_error_is_not_the_answer():
    """A turn that got there first fails at once with a notice that says no
    error: the notice comes where the answer would, but the result after it
    reports the error.  The notice is drawn, and the answer after the turn
    is not."""
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _notice_without_error(),
        _errored_result(), _init_msg(), _answer(text), _result_msg(),
        _state_msg("idle")])
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert _drawn_texts(sent) == ["API Error: Repeated 529 Overloaded errors"]
    assert "Session renamed" not in json.dumps(sent)
    assert not st.busy
    assert br._pending_cli_command is None


def test_words_of_the_clis_own_the_model_goes_on_after_are_not_the_answer():
    """A turn that got there first opens with words of the CLI's own that
    say no error, and the model goes on: the words were that turn's, drawn
    with it, and the command is still owed -- sent again should the CLI go
    idle without answering it."""
    br, _st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _notice_without_error(),
        _said("The build finished."), _result_msg(), _state_msg("idle")])
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert _drawn_texts(sent) == ["API Error: Repeated 529 Overloaded errors",
                                  "The build finished."]
    assert _waiting(br) == "/rename Lane A", "no longer owed, never sent again"


def test_words_of_the_clis_own_whose_result_is_late_are_judged_by_them():
    """The wait ran out after words of the CLI's own and before their
    result: whether they were the answer, their words say, between turns --
    a notice is drawn."""
    br, _st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _notice_without_error()])
    br.CLI_COMMAND_TIMEOUT_S = 0.05
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_errored_result(), _init_msg(), _answer("/rename Lane A"),
                  _result_msg(), _state_msg("idle")):
            await br._route(m)

    asyncio.run(go())

    assert _drawn_texts(sent) == ["API Error: Repeated 529 Overloaded errors"]
    assert "Session renamed" not in json.dumps(sent)


def test_a_turn_that_got_there_first_and_showed_nothing_is_not_the_answer():
    """Its result, with nothing before it -- a turn cut off before its first
    output -- is not the command's: the answer comes after it."""
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _result_msg(),
        _init_msg(), _answer(text), _result_msg(), _state_msg("idle")])
    turns = st.turns
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert "Session renamed" not in json.dumps(sent)
    assert st.turns == turns
    assert not st.busy


def _rate_limit_news():
    from claude_agent_sdk.types import RateLimitEvent, RateLimitInfo
    return RateLimitEvent(rate_limit_info=RateLimitInfo(status="allowed"),
                          uuid="u-1", session_id=SID)


def test_news_before_the_answer_is_no_turn():
    """A RateLimitEvent -- a background agent's call reporting the account's
    limits -- is the CLI's news, not a turn that got there first: the
    exchange reads on to the answer, which it knows by where it comes, not
    by its words."""
    br, _st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _rate_limit_news(),
        _said("Renamed this session to Lane A", "<synthetic>"), _result_msg(),
        _state_msg("idle")])
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert "Renamed this session" not in json.dumps(sent)
    assert br._cli_command_owed is None
    assert br._pending_cli_command is None


def test_an_answer_whose_result_is_later_than_the_wait_is_not_owed():
    """The wait can run out between the answer and its result: the command
    was answered all the same.  The late result is harmless, the CLI's next
    turn shows from its start, and its going idle sends nothing again."""
    br, st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _answer(text)])
    br.CLI_COMMAND_TIMEOUT_S = 0.05
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(), _init_msg()):
            await br._route(m)
        busy = st.busy
        for m in (_said("A task finished."), _result_msg(), _state_msg("idle")):
            await br._route(m)
        return busy

    assert asyncio.run(go()), "the CLI's next turn did not show from its start"
    assert br._pending_cli_command is None


def test_a_turn_the_cli_runs_before_the_answer_leaves_it_owed():
    """A turn of the model's after the one the command met -- one the CLI ran
    before the command, which no measurement rules out -- says nothing of
    the answer: it is drawn, and the answer after it is not, nor is the
    command sent again."""
    br, st, sent = _owing([
        _result_msg(),
        _init_msg(), _said("A task finished."), _result_msg(),
        _init_msg(), _answer("/rename Lane A"), _result_msg(),
        _state_msg("idle")])

    assert _drawn_texts(sent) == ["The build finished.", "A task finished."]
    assert [m["type"] for m in sent].count("turn_end") == 2
    assert br._pending_cli_command is None, "sent again though answered"
    assert not st.busy


def _statuses(sent):
    return [m["status"]["busy"] for m in sent if m["type"] == "status_update"]


def test_a_turn_the_cli_starts_while_an_answer_is_owed_shows_from_its_init():
    """The CLI's turn is working from its init, whether or not it owes an
    answer: what it opens may be the answer, but it may as well be the
    model's, whose first thought can take a minute."""
    _br, st, sent = _owing([_result_msg(), _init_msg()])

    assert st.busy, "the turn the CLI started looks idle until it shows"
    assert _statuses(sent)[-1] is True


def test_the_answer_takes_back_the_turn_its_init_began():
    """Its init showed the session working; the answer was no turn, so the
    tabs are told at once that the session is not working, with no turn
    ended."""
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(), _init_msg()):
            await br._route(m)
        shown = st.busy, len(sent)
        await br._route(_answer("/rename Lane A"))
        return shown

    (began, before) = asyncio.run(go())

    assert began, "the init began no turn"
    assert not st.busy
    assert _statuses(sent[before:]) == [False]
    assert "turn_end" not in [m["type"] for m in sent[before:]]


def test_a_prompt_after_the_answer_is_not_held_by_the_turn_taken_back():
    """A prompt waits for a ghost turn to end; the one the answer's init
    began ended when it was taken back."""
    br, _st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(), _init_msg(), _answer("/rename Lane A"),
                  _result_msg(), _state_msg("idle")):
            await br._route(m)
        cli.script = _model_turn
        return await asyncio.wait_for(
            br.run_turn("Reply with just the word OK."), HANG_S)

    reply, _interrupted = asyncio.run(go())

    assert reply == "OK"


def _task_ended(task_id):
    """A background task's ``task_updated``: it completed."""
    return SystemMessage(subtype="task_updated",
                         data={"task_id": task_id,
                               "patch": {"status": "completed"}})


def _bells(sent):
    return [m["event"] for m in sent if m["type"] == "bell"]


def test_a_turn_taken_back_gives_back_the_bg_done_ring_its_init_withdrew(
        monkeypatch):
    """A task the session waited on ended, and its bg-done ring waits out
    its grace.  The init that opens the answer withdraws the ring, as any
    turn's beginning does; but the answer is no turn, and the model has not
    taken the task up: the turn taken back gives the ring back."""
    import sdk_bridge
    from tool_manager import register_bg_task
    # Long enough that the ring armed cannot go off before the init.
    monkeypatch.setattr(sdk_bridge, "BG_DONE_BELL_GRACE", HANG_S)
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    register_bg_task(st, "b1", "local_bash", "build", tool_use_id="tu-b1")
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(), _task_ended("b1"), _init_msg()):
            await br._route(m)
        monkeypatch.setattr(sdk_bridge, "BG_DONE_BELL_GRACE", 0.05)
        for m in (_answer("/rename Lane A"), _result_msg(), _state_msg("idle")):
            await br._route(m)
        return await _until(lambda: "bg-done" in _bells(sent))

    assert asyncio.run(go()), "the bg-done ring was not given back"


def test_a_turn_taken_back_gives_back_the_turn_end_a_compaction_left():
    """A turn of ours that ended on a compaction leaves its turn_end for the
    turn after it, the compaction's continuation, to claim.  The init that
    opens the answer claims it, as any turn's beginning does; but the answer
    is no turn: the turn taken back gives it back, and the turn the
    compaction ended is still marked -- here by the next prompt.  The turn
    the command met showed nothing, and so claimed nothing."""
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _result_msg()])
    st.pending_compact_turn_end = {"subtype": "success"}
    turns = st.turns
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_init_msg(), _answer("/rename Lane A"), _result_msg(),
                  _state_msg("idle")):
            await br._route(m)
        timer = br._compact_turn_end_task
        armed = timer is not None and not timer.done()
        await br.flush_pending_turn_end()
        return armed

    assert asyncio.run(go()), "nothing will mark it if no prompt comes"
    assert [m["type"] for m in sent].count("turn_end") == 1
    assert st.turns == turns + 1


@pytest.mark.parametrize("after, drawn", [
    # a turn its init began, which has shown something
    ([_result_msg(), _init_msg(), _said("A task finished.")],
     ["The build finished.", "A task finished."]),
    # the turn the command met, which its output began
    ([], ["The build finished."]),
])
def test_an_answer_amid_a_turn_that_has_shown_something_leaves_it_open(
        after, drawn):
    """The CLI answers a command it held only between its turns.  Should the
    answer come amid a turn's output all the same, that turn is the model's,
    not the answer: it is not taken back, and its result ends it."""
    _br, st, sent = _owing(after + [
        _answer("/rename Lane A"), _result_msg(), _state_msg("idle")])

    assert _drawn_texts(sent) == drawn
    assert "Session renamed" not in json.dumps(sent)
    assert [m["type"] for m in sent].count("turn_end") == len(drawn)
    assert not st.busy


def test_a_turn_begun_while_an_answer_is_owed_is_not_taken_for_over(monkeypatch):
    """A ghost turn from its init, it is waited for as one: not taken for
    over before it shows, with a prompt then sent into it."""
    import sdk_bridge
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_UNSEEN_S", 0.2)
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_POLL_S", 0.02)
    br, st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(), _init_msg()):
            await br._route(m)
        await asyncio.sleep(1.0)
        return br._cli_turn_open and st.busy

    assert asyncio.run(go()), "taken for over before it showed"


def _until(cond):
    """Wait, polling, until *cond()* holds, for at most HANG_S."""
    async def wait():
        loop = asyncio.get_running_loop()
        deadline = loop.time() + HANG_S
        while not cond() and loop.time() < deadline:
            await asyncio.sleep(0.02)
        return cond()
    return wait()


def test_a_turn_begun_while_an_answer_is_owed_is_closed_as_any_ghost_turn(
        monkeypatch):
    """One that shows nothing -- an API stall, a result that never comes --
    can be interrupted, and is closed once nothing more of it comes, as any
    ghost turn is.  Held back as a possible answer, it was neither shown nor
    ever taken for over."""
    import sdk_bridge
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_UNSEEN_S", 0.2)
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_POLL_S", 0.02)
    br, st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(), _init_msg()):
            await br._route(m)
        await br.interrupt()
        return await _until(lambda: not st.busy and not br._cli_turn_open)

    assert asyncio.run(go()), "the turn was never closed"


def test_a_turn_closed_without_its_result_leaves_the_cli_to_be_taken_for_idle(
        monkeypatch):
    """The exchange's wait ran out; the slow turn's init and first output
    come after, and the user interrupts it, closed with no result.  The CLI,
    still saying it is running, is taken for idle as ever -- a mark left by
    the held-back turn kept it from that."""
    import sdk_bridge
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_UNSEEN_S", 0.2)
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_POLL_S", 0.02)
    br, st, cli, _sent = _live(lambda text: [_state_msg("running")])
    br.CLI_COMMAND_TIMEOUT_S = 0.05
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_init_msg(), _said("The build finished.")):
            await br._route(m)
        await br.interrupt()
        if not await _until(lambda: not st.busy):
            return "the turn was never closed"
        if not await _until(lambda: br._cli_idle_inferred):
            return "the CLI was never taken for idle"
        return None

    assert asyncio.run(go()) is None


def test_clear_does_not_put_back_the_rename_it_dropped(monkeypatch):
    """/clear drops a /rename: it named the session being wiped.  The old
    CLI's "idle" can still come while /clear tells the tabs which tasks went
    with it, owing the answer to one: that is not to be sent again."""
    br, _st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def idle_meanwhile(_why):
        for m in (_result_msg(), _state_msg("idle")):
            await br._route(m)

    async def nothing(*_a, **_k):
        pass

    monkeypatch.setattr(br, "_orphan_bg_tasks", idle_meanwhile)
    monkeypatch.setattr(br, "disconnect", nothing)
    monkeypatch.setattr(br, "connect", nothing)

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        await br._clear_context()

    asyncio.run(go())

    assert br._pending_cli_command is None, "the wiped session's /rename is to go"


def test_an_answer_in_flight_as_clear_runs_is_not_drawn(monkeypatch):
    """/clear forgets the command owed before it awaits anything, and the
    old CLI can answer it meanwhile: that answer is still known by its
    words, not drawn as the model's in the session being wiped."""
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def answer_meanwhile(_why):
        for m in (_result_msg(), _init_msg(), _answer("/rename Lane A"),
                  _result_msg(), _state_msg("idle")):
            await br._route(m)

    async def nothing(*_a, **_k):
        pass

    monkeypatch.setattr(br, "_orphan_bg_tasks", answer_meanwhile)
    monkeypatch.setattr(br, "disconnect", nothing)
    monkeypatch.setattr(br, "connect", nothing)

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        await br._clear_context()

    asyncio.run(go())

    assert "Session renamed" not in json.dumps(sent)
    assert not st.busy
    assert br._pending_cli_command is None


def test_clear_closes_the_turn_an_answers_init_began(monkeypatch):
    """The old CLI starts answering the command owed while /clear tells the
    tabs which tasks went with it, and is gone before the answer itself:
    the turn its init began goes with it, not into the new session."""
    br, st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def answering_meanwhile(_why):
        for m in (_result_msg(), _init_msg()):
            await br._route(m)

    async def nothing(*_a, **_k):
        pass

    monkeypatch.setattr(br, "_orphan_bg_tasks", answering_meanwhile)
    monkeypatch.setattr(br, "disconnect", nothing)
    monkeypatch.setattr(br, "connect", nothing)

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        await br._clear_context()

    asyncio.run(go())

    assert not st.busy


def test_a_command_lost_again_is_not_sent_a_third_time():
    """A CLI that loses it every time -- one that hands /rename to the model,
    say, a paid turn each time -- is sent it again once, not on and on."""
    br, _st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("I'll rename the session."),
        _result_msg(), _state_msg("idle")])
    br.request_cli_command("/rename Lane A")

    async def go():
        for _ in range(3):
            await br._run_pending_cli_command()
            await cli.settle()

    asyncio.run(go())

    assert cli.sent == ["/rename Lane A", "/rename Lane A"]
    assert br._pending_cli_command is None


def test_a_rename_asked_for_after_one_sent_again_may_itself_be_sent_again():
    """Only the command sent again is not sent a third time: one the user
    asks for meanwhile is a new one."""
    br, _st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("I'll rename the session."),
        _result_msg(), _state_msg("idle")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        br.request_cli_command("/rename Lane B")
        await br._run_pending_cli_command()
        await cli.settle()

    asyncio.run(go())

    assert _waiting(br) == "/rename Lane B"


class _Refuses:
    """An SDK client whose sending fails, though not for a dead CLI."""

    async def query(self, text):
        raise ValueError("the command could not be written")


def test_a_command_that_never_went_out_is_not_owed():
    """The CLI holds nothing then: its going idle sends nothing again."""
    br, _st, _cli, _sent = _live()
    br.client = _Refuses()
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        for m in (_state_msg("running"), _state_msg("idle")):
            await br._route(m)

    asyncio.run(go())

    assert br._pending_cli_command is None


def test_a_turn_begun_while_owed_that_ended_showing_nothing_holds_nothing(
        monkeypatch):
    """Its result ends it: the CLI, still saying it is running with no turn
    open, is taken for idle as ever."""
    import sdk_bridge
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_UNSEEN_S", 0.2)
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_POLL_S", 0.02)
    br, _st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(), _init_msg(), _result_msg()):
            await br._route(m)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + HANG_S
        while not br._cli_idle_inferred and loop.time() < deadline:
            await asyncio.sleep(0.05)
        return br._cli_idle_inferred

    assert asyncio.run(go()), "the CLI was never taken for idle"


def test_an_answer_after_the_exchange_failed_is_not_drawn(monkeypatch):
    """The exchange can fail once the command is out -- handling the init
    raised -- with the answer queued behind it: owed, it is taken."""
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _answer(text), _result_msg(),
        _state_msg("idle")], burst=True)
    real = br._handle_system_message

    async def fails_on_the_init(msg, *, during_turn):
        if during_turn and msg.subtype == "init":
            raise RuntimeError("the init's handling failed")
        await real(msg, during_turn=during_turn)

    monkeypatch.setattr(br, "_handle_system_message", fails_on_the_init)
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert "Session renamed" not in json.dumps(sent)
    assert not st.busy


def test_a_command_out_before_the_exchange_failed_is_owed(monkeypatch):
    """The exchange can fail once the command is out: the CLI holds it as
    ever, and going idle without answering it, it lost it -- sent again."""
    br, _st, cli, _sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _result_msg(), _state_msg("idle")],
        burst=True)
    real = br._handle_system_message

    async def fails_on_the_init(msg, *, during_turn):
        if during_turn and msg.subtype == "init":
            raise RuntimeError("the init's handling failed")
        await real(msg, during_turn=during_turn)

    monkeypatch.setattr(br, "_handle_system_message", fails_on_the_init)
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert _waiting(br) == "/rename Lane A"


def test_an_answer_owed_that_comes_into_a_turn_of_ours_is_not_its_reply():
    """The exchange heard nothing for its whole wait -- a CLI slow to take its
    input -- and a prompt went after it.  The CLI runs the command first, so
    its answer and result reach that turn ahead of the turn's own."""
    br, _st, cli, sent = _live(lambda text: [])
    br.CLI_COMMAND_TIMEOUT_S = 0.05
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        cli.script = lambda text: [
            _init_msg(), _answer("/rename Lane A"), _result_msg(),
            _init_msg(), _said("OK"), _result_msg(), _state_msg("idle")]
        return await asyncio.wait_for(
            br.run_turn("Reply with just the word OK."), HANG_S)

    reply, _interrupted = asyncio.run(go())

    assert "Session renamed" not in json.dumps(sent)
    assert reply == "OK"


def test_an_answer_that_kept_a_newer_name_is_the_answer_too():
    """2.1.321 answers a /rename that a newer one overtook with "Session is
    named: X (a newer rename landed first)": taken all the same, and the
    command is not sent again, which would undo that newer rename."""
    br, _st, sent = _owing([
        _result_msg(),
        _init_msg(), _said("Session is named: Lane B (a newer rename landed "
                           "first)", "<synthetic>"), _result_msg(),
        _state_msg("idle")])

    assert "Session is named" not in json.dumps(sent)
    assert br._pending_cli_command is None, "sent again over the newer name"


@pytest.mark.parametrize("said, settled", [
    ("Session renamed to: Lane A", True),
    ("Session renamed to: Lane A. The new name may not last: the session "
     "transcript could not be updated. Run /rename Lane A to try again (run "
     "with --debug for the cause)", True),
    ("Session renamed to: Lane A. Other sessions may still show the old "
     "name: the session registry could not be updated (run with --debug for "
     "the cause)", True),
    ('Session renamed to: Lane A 2 ("Lane A" is held by another live session '
     'on this machine)', True),
    ("Session is named: Lane B (a newer rename landed first)", True),
    ("Session renamed to: Lane B", False),
    ("Session renamed to: Lane A 2", False),
    ("Session renamed to: Lane A (old)", False),
    ("Session renamed to: Lane A. Beta", False),
    ('Session renamed to: Lane B 2 ("Lane B" is held by another live session '
     'on this machine)', False),
])
def test_an_answer_settles_the_command_it_names(said, settled):
    """Which command an answer answers, its words say -- the name the session
    took, or the one asked for that another session holds -- not its place
    among the answers; and a longer name that begins with the one owed is
    another name.  One that says a newer rename landed first settles
    whatever was asked: sent again, the command would undo that rename."""
    assert SDKBridge._cli_answer_settles(said, "/rename Lane A") is settled


def test_a_command_answered_is_not_sent_again_for_an_older_one_lost():
    """Lane A met a turn, and the CLI lost it; Lane B, sent once the CLI was
    taken for idle, met a turn too, and was answered.  The answer names
    Lane B: Lane B is not sent again when the CLI goes idle -- the answers
    matched by their order took Lane B's for Lane A's."""
    br, _st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        await br._route(_result_msg())
        br._set_cli_state("idle", inferred=True)
        cli.script = lambda text: [_init_msg(), _said("A task finished.")]
        br.request_cli_command("/rename Lane B")
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(), _init_msg(), _answer("/rename Lane B"),
                  _result_msg(), _state_msg("idle")):
            await br._route(m)

    asyncio.run(go())

    assert cli.sent == ["/rename Lane A", "/rename Lane B"]
    assert "Session renamed" not in json.dumps(sent)
    assert br._pending_cli_command is None, "Lane B was sent again"


def test_an_older_commands_answer_does_not_settle_a_newer_one():
    """Lane A's answer comes after the exchange of Lane B, which the CLI then
    loses: Lane B is sent again when the CLI goes idle."""
    br, _st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(), _said("The build finished.")])
    br.request_cli_command("/rename Lane A")

    async def go():
        await br._run_pending_cli_command()
        await cli.settle()
        await br._route(_result_msg())
        br._set_cli_state("idle", inferred=True)
        cli.script = lambda text: [_init_msg(), _said("A task finished.")]
        br.request_cli_command("/rename Lane B")
        await br._run_pending_cli_command()
        await cli.settle()
        for m in (_result_msg(), _init_msg(), _answer("/rename Lane A"),
                  _result_msg(), _state_msg("idle")):
            await br._route(m)

    asyncio.run(go())

    assert "Session renamed" not in json.dumps(sent)
    assert _waiting(br) == "/rename Lane B"


def test_the_exchanges_own_answer_is_taken_however_it_is_worded():
    """In the exchange the answer is told by where it comes -- the CLI's
    first words after the command -- not by its wording: a build that words
    it otherwise has it neither drawn nor sent again."""
    br, _st, cli, sent = _live(lambda text: [
        _state_msg("running"), _init_msg(),
        _said("Renamed this session to Lane A", "<synthetic>"),
        _result_msg(), _state_msg("idle")])
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert "Renamed this session" not in json.dumps(sent)
    assert br._cli_command_owed is None
    assert br._pending_cli_command is None


def test_a_cli_that_goes_idle_without_answering_ends_the_exchange():
    """A build that ignores /rename says running, then idle, and nothing
    else: the exchange ends there rather than holding the stream, every
    prompt and ghost turn with it, for its whole wait; the command, lost, is
    sent again once, and no more."""
    br, _st, cli, _sent = _live(lambda text: [_state_msg("running"),
                                             _state_msg("idle")])
    br.CLI_COMMAND_TIMEOUT_S = 3600
    br.request_cli_command("/rename Lane A")
    _drop_wakeups(br)

    async def go():
        await asyncio.wait_for(br._run_pending_cli_command(), HANG_S)
        await cli.settle()
        woken = ("cli-command", "") in list(br.event_queue._queue)
        for _ in range(2):
            await asyncio.wait_for(br._run_pending_cli_command(), HANG_S)
            await cli.settle()
        return woken

    assert asyncio.run(go()), "the worker was not woken to send it again"
    assert cli.sent == ["/rename Lane A", "/rename Lane A"]
    assert br._pending_cli_command is None
    assert not br.turn_active.is_set()


def test_the_idle_that_ends_the_exchange_is_acted_on_where_it_came():
    """What the CLI sent after the "idle" that ended the exchange -- a task's
    end, and the turn it starts for it, queued behind the "idle" by the time
    it is read -- comes after it: that turn is not closed by it, and rings
    bg-done once it is over, the task it dealt with counted."""
    from tool_manager import register_bg_task
    br, st, cli, sent = _live(lambda text: [
        _state_msg("running"), _state_msg("idle"),
        _task_ended("b1"), _state_msg("running"), _init_msg()], burst=True)
    register_bg_task(st, "b1", "local_bash", "build", tool_use_id="tu-b1")
    br.request_cli_command("/rename Lane A")

    async def go():
        await asyncio.wait_for(br._run_pending_cli_command(), HANG_S)
        await cli.settle()
        began = st.busy
        task_turn_end = ResultMessage(
            subtype="success", duration_ms=1, duration_api_ms=1,
            is_error=False, num_turns=1, session_id=SID,
            origin={"kind": "task-notification"})
        for m in (_said("The build finished."), task_turn_end,
                  _state_msg("idle")):
            await br._route(m)
        return began

    assert asyncio.run(go()), "the task's turn was closed by the idle before it"
    assert _drawn_texts(sent) == ["The build finished."]
    assert _bells(sent) == ["bg-done"]


def test_an_idle_before_the_cli_takes_the_command_up_is_not_its_loss():
    """Taken for idle while still in its run loop, the CLI says "idle" once
    its tasks end, and only then takes the command up and answers it."""
    br, _st, cli, sent = _live(lambda text: [
        _state_msg("idle"), _state_msg("running"), _init_msg(), _answer(text),
        _result_msg(), _state_msg("idle")])
    br._set_cli_state("idle", inferred=True)
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert "Session renamed" not in json.dumps(sent)
    assert br._pending_cli_command is None, "taken for lost and sent again"
    assert cli.sent == ["/rename Lane A"]


def test_a_cli_that_never_answers_releases_the_stream():
    br, _st, cli, _sent = _live(lambda text: [])
    br.CLI_COMMAND_TIMEOUT_S = 0.05
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    assert not br.turn_active.is_set()


def test_a_dead_cli_during_the_exchange_is_recovered():
    """With the stream claimed, the dispatcher leaves recovery to the turn in
    progress.  There is none -- so the exchange must ask for it."""
    br, _st, cli, _sent = _live(lambda text: [DISPATCHER_DEAD])
    br.request_cli_command("/rename Lane A")

    _run(br, cli)

    from sdk_bridge import _CONNECT_TRANSPORT_DEAD
    assert ("connect", _CONNECT_TRANSPORT_DEAD) in list(br.event_queue._queue)


# --------------------------------------------------------------------------
# When it runs: the worker's idle points
# --------------------------------------------------------------------------

def test_the_parked_worker_runs_it_and_keeps_waiting():
    br, st, cli, _sent = _live()

    async def go():
        br.request_cli_command("/rename Lane A")
        br.event_queue.put_nowait(("message", "hello"))
        prompt = await asyncio.wait_for(br._await_next_prompt(), HANG_S)
        await cli.settle()
        return prompt

    assert asyncio.run(go()) == "hello"
    assert cli.sent == ["/rename Lane A"]


def test_a_rename_typed_during_a_turn_runs_when_it_ends():
    """And before the next queued prompt starts a turn of its own."""
    br, st, cli, sent = _live()
    st.queued_prompts.append("next")
    br.request_cli_command("/rename Lane A")

    async def go():
        prompt = await asyncio.wait_for(br._between_turns("", False), HANG_S)
        await cli.settle()
        return prompt

    assert asyncio.run(go()) == "next"
    assert cli.sent == ["/rename Lane A"]


def test_the_clis_idle_wakes_a_worker_that_found_it_still_running():
    """"idle" arrives just after the result, so the end-of-turn attempt can
    see "running" and decline; the "idle" itself must then wake the worker."""
    br, _st, _cli, _sent = _live()
    br._cli_state = "running"
    br.request_cli_command("/rename Lane A")
    while not br.event_queue.empty():
        br.event_queue.get_nowait()

    asyncio.run(br._route(_state_msg("idle")))

    assert br._cli_state == "idle"
    assert br.event_queue.get_nowait() == ("cli-command", "")


def test_the_end_of_a_ghost_turn_wakes_the_worker_for_it():
    """The parked worker declined it while the ghost turn held the CLI."""
    br, _st, _cli, _sent = _live()

    async def go():
        await br._begin_ghost_turn_if_needed()
        br.request_cli_command("/rename Lane A")
        while not br.event_queue.empty():
            br.event_queue.get_nowait()
        await br._end_ghost_turn("success")

    asyncio.run(go())

    assert ("cli-command", "") in list(br.event_queue._queue)


def test_clear_drops_a_waiting_rename():
    """It named the session being wiped; run afterwards it would name the new
    one."""
    br, _st, _cli, _sent = _live()

    async def nothing(*a, **k):
        pass

    br.disconnect = nothing
    br.connect = nothing
    br.request_cli_command("/rename Lane A")

    asyncio.run(br._clear_context())

    assert br._pending_cli_command is None


# --------------------------------------------------------------------------
# Through the real WS router
# --------------------------------------------------------------------------

@pytest.fixture
def hub(monkeypatch):
    """The shared hub, its session live, with a real bridge: what /rename
    hands the CLI goes through it."""
    def real_bridge(cfg, st):
        async def bc(m):
            pass

        br = SDKBridge(config=cfg, state=st, broadcaster=bc)
        br.client = object()
        return br

    monkeypatch.setattr(commands, "write_session_title", lambda *a, **k: None)
    with one_session_hub(bridge=real_bridge) as rt:
        rt.state.session_id = "sid-live"
        yield rt


def _slash_rename(ws):
    import server
    return server._handle_ws_message(ws, {"type": "message", "text": "/rename Lane A"})


def test_the_router_hands_rename_to_the_bridge(hub):
    ws = FakeWS()

    asyncio.run(_slash_rename(ws))

    assert _waiting(hub.bridge) == "/rename Lane A"


def test_the_router_never_queues_rename_as_a_prompt(hub):
    """The generic forward (`_enqueue_prompt`) queues when busy -- echoed on
    send, mergeable into the next prompt -- and sends straight into the CLI
    when idle, as a turn."""
    hub.state.busy = True
    ws = FakeWS()

    asyncio.run(_slash_rename(ws))

    assert not hub.state.queued_prompts
    assert ("message", "/rename Lane A") not in list(hub.bridge.event_queue._queue)


def test_the_router_does_not_echo_it_as_something_said_to_the_model(hub):
    """The user typed our /rename, which answered already. Echoing the forward
    as "You: /rename Lane A" would read as a message to the model."""
    ws = FakeWS()

    asyncio.run(_slash_rename(ws))

    assert not [m for m in ws.sent if m.get("type") == "user_message"]
