"""What a background agent says is shown in its row (--bg-agent-messages).

The CLI streams a background agent's messages on the session's own stream,
each naming the Agent tool use that started it (``parent_tool_use_id``), and
the hub takes them out of the session's turns (test_background_agent_stream).
Its row in the background panel showed only the CLI's one-line description of
its current step.  Now its text messages are sent to the tabs word for word,
one message per text, and a bounded copy is kept for a tab that attaches
later -- never with the panel snapshot the status ticker sends every two
seconds, or each tick would send all of it again.

Measured against the bundled CLI 2.1.321 on 2026-12-16 (a probe in a scratch
directory): each message of an agent's carries one block -- a thinking block
with no text, a text, or a tool call -- and an agent an agent launched has a
row of its own (a ``task_started`` naming its own Agent tool use, with
``parent_task_id``), its messages naming that tool use.

Offline: a real ``SDKBridge`` with a list broadcaster; messages go through the
dispatcher's own routing (``_route``).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from claude_agent_sdk import (  # noqa: E402
    AssistantMessage, TextBlock, ThinkingBlock, ToolResultBlock, ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk.types import TaskStartedMessage  # noqa: E402

import server                                          # noqa: E402
import tool_manager                                    # noqa: E402
from cli_stream import send as _send, updated as _updated  # noqa: E402
from commands import classify, try_immediate_command   # noqa: E402
from config import SLASH_COMMANDS, Config, parse_args  # noqa: E402
from sdk_bridge import SDKBridge                       # noqa: E402
from state import (                                    # noqa: E402
    State, init_state_from_config, set_session_option, state_to_panels_dict,
    state_to_status_dict,
)
from tool_manager import (                             # noqa: E402
    agent_texts_snapshot, keep_agent_text, note_agent_tool_use,
)

AGENT_TU = "toolu_agent"
INNER_TU = "toolu_inner"


def _bridge(*argv: str):
    cfg = parse_args(list(argv))
    state = init_state_from_config(cfg)
    sent: list[dict] = []

    async def bcast(msg: dict) -> None:
        sent.append(msg)

    br = SDKBridge(config=cfg, state=state, broadcaster=bcast)
    br._set_cli_state("idle")
    return br, state, sent


def _launch(tu: str = AGENT_TU, *, parent: str | None = None) -> AssistantMessage:
    """An Agent tool use that launches an agent into the background: the
    session's, or (*parent*) another agent's."""
    return AssistantMessage(content=[ToolUseBlock(
        tu, "Agent", {"description": "sleeper", "prompt": "check the page",
                      "run_in_background": True})], model="m",
        parent_tool_use_id=parent)


def _launched(tu: str = AGENT_TU, *, parent: str | None = None) -> UserMessage:
    return UserMessage(content=[ToolResultBlock(tu, [
        {"type": "text", "text": "Async agent launched successfully."}], None)],
        parent_tool_use_id=parent)


def _started(task_id: str = "a1", tu: str = AGENT_TU, **data) -> TaskStartedMessage:
    return TaskStartedMessage(
        subtype="task_started", data=dict(data), task_id=task_id,
        description="sleeper", uuid="u", session_id="sid-1", tool_use_id=tu,
        task_type="local_agent")


def _says(text: str, tu: str = AGENT_TU) -> AssistantMessage:
    return AssistantMessage(content=[TextBlock(text=text)], model="m",
                            parent_tool_use_id=tu)


def _thinks(tu: str = AGENT_TU) -> AssistantMessage:
    """The CLI sends an agent's thinking as a block with no text."""
    return AssistantMessage(content=[ThinkingBlock(thinking="", signature="s")],
                            model="m", parent_tool_use_id=tu)


def _calls(n: int = 1, tu: str = AGENT_TU) -> AssistantMessage:
    return AssistantMessage(content=[
        ToolUseBlock(f"toolu_step{i}", "Bash", {"command": f"echo {i}"})
        for i in range(n)], model="m", parent_tool_use_id=tu)


def _result_of_step(tu: str = AGENT_TU) -> UserMessage:
    return UserMessage(content=[ToolResultBlock("toolu_step0", "0", None)],
                       parent_tool_use_id=tu)


def _texts(sent: list[dict]) -> list[dict]:
    return [m for m in sent if m.get("type") == "bg_agent_text"]


def _launch_and_say(br, *msgs):
    asyncio.run(_send(br, _launch(), _started(), _launched(), *msgs))


# --- the live stream --------------------------------------------------------

def test_what_an_agent_says_goes_to_the_tabs_word_for_word():
    br, state, sent = _bridge()
    said = "Found it.\n\n  The loop in `page.js` never ends: <i> & co."
    _launch_and_say(br, _says(said))

    texts = _texts(sent)
    assert [m["text"] for m in texts] == [said.strip()]
    assert texts[0]["agent"] == AGENT_TU and texts[0]["n"] == 1
    assert texts[0]["cut"] == 0 and texts[0]["first"] == 1
    assert texts[0]["dropped"] == 0


def test_each_text_is_a_message_of_its_own_numbered_in_order():
    br, state, sent = _bridge()
    _launch_and_say(br, _says("one"), _says("two"), _says("three"))

    assert [(m["n"], m["text"]) for m in _texts(sent)] == [
        (1, "one"), (2, "two"), (3, "three")]


def test_its_thinking_tool_calls_and_results_are_not_shown():
    br, state, sent = _bridge()
    _launch_and_say(br, _thinks(), _calls(2), _result_of_step(), _says("done"))

    assert [m["text"] for m in _texts(sent)] == ["done"]
    shown = json.dumps(sent)
    assert "echo 0" not in shown, "a tool call of the agent's was sent"


def test_a_text_says_how_many_tool_calls_came_before_it():
    br, state, sent = _bridge()
    _launch_and_say(br, _says("looking"), _calls(2), _result_of_step(),
                    _calls(1), _says("found it"), _says("and fixed it"))

    assert [m["tools"] for m in _texts(sent)] == [0, 3, 0]


def test_blank_texts_are_not_shown():
    br, state, sent = _bridge()
    _launch_and_say(br, _says("   \n"), _says("real"))

    assert [m["text"] for m in _texts(sent)] == ["real"]


def test_it_is_no_turn_of_the_session():
    """The agent's words are its row's: they neither start a turn nor are
    drawn in the chat."""
    br, state, sent = _bridge()
    _launch_and_say(br, _says("one"), _calls(1), _says("two"))

    assert not state.busy
    assert not [m for m in sent if m.get("type") in (
        "assistant_text", "tool_use", "turn_start")]


def test_an_agent_an_agent_launched_is_shown_under_its_own_tool_use():
    """Measured: it has a row of its own, under its own Agent tool use."""
    br, state, sent = _bridge()
    _launch_and_say(br, _says("outer"), _launch(INNER_TU, parent=AGENT_TU),
                    _started("a2", INNER_TU, parent_task_id="a1"),
                    _launched(INNER_TU, parent=AGENT_TU),
                    _says("inner", INNER_TU))

    assert [(m["agent"], m["text"]) for m in _texts(sent)] == [
        (AGENT_TU, "outer"), (INNER_TU, "inner")]


def test_a_foreground_agent_is_not_shown_in_the_panel():
    """Its words are drawn in its turn, as they always were -- though the
    CLI reports it a task too, so it has a row."""
    br, state, sent = _bridge()

    async def go():
        fg = AssistantMessage(content=[ToolUseBlock(
            AGENT_TU, "Agent", {"description": "fg", "prompt": "p"})], model="m")
        br._track_stream(fg)        # its tool use is running
        await br._handle_system_message(_started(), during_turn=True)
        await br._route(_says("in the foreground"))

    asyncio.run(go())
    assert not _texts(sent)
    assert not state.bg_agent_texts


def test_off_nothing_is_sent_or_kept():
    br, state, sent = _bridge("--no-bg-agent-messages")
    _launch_and_say(br, _says("one"))

    assert not _texts(sent)
    assert not state.bg_agent_texts


def test_what_is_kept_is_what_a_tab_attaching_later_is_sent():
    br, state, sent = _bridge()
    _launch_and_say(br, _says("one"), _calls(1), _says("two"))

    snap = agent_texts_snapshot(state.bg_agent_texts)
    assert snap == {AGENT_TU: {"first": 1, "dropped": 0, "items": [
        {"n": 1, "text": "one", "tools": 0, "cut": 0},
        {"n": 2, "text": "two", "tools": 1, "cut": 0}]}}


def test_an_agent_with_no_task_is_not_kept():
    """A foreground agent a background agent runs: no turn of the session's
    tracks its tool use, so its messages come as a background agent's, but
    no row shows them -- kept, they would only push out agents that have
    one."""
    br, state, sent = _bridge()
    _launch_and_say(br, _says("mine"), _says("not a row's", "toolu_nested"),
                    _calls(1, "toolu_nested"))

    assert [m["agent"] for m in _texts(sent)] == [AGENT_TU]
    assert list(state.bg_agent_texts) == [AGENT_TU]


def test_an_agent_whose_task_has_ended_is_still_kept():
    """Its row stays a while, and an agent that waits on a job of its own
    ends and starts again under the same tool use."""
    br, state, sent = _bridge()
    _launch_and_say(br, _updated("a1"), _says("after its end"))

    assert [m["text"] for m in _texts(sent)] == ["after its end"]


def test_clear_drops_them():
    br, state, sent = _bridge()
    _launch_and_say(br, _says("one"))

    async def go():
        async def no_connect():
            pass
        br.connect = no_connect
        await br._clear_context()

    asyncio.run(go())
    assert not state.bg_agent_texts


# --- bounds -------------------------------------------------------------------

def test_a_very_long_message_is_cut_and_says_by_how_much():
    st = State()
    long = "x" * (tool_manager.BG_AGENT_TEXT_MAX_CHARS + 1234)
    said = keep_agent_text(st, AGENT_TU, long)

    assert len(said["text"]) == tool_manager.BG_AGENT_TEXT_MAX_CHARS
    assert said["cut"] == 1234
    assert st.bg_agent_texts[AGENT_TU]["items"][0]["text"] == said["text"]


def test_an_agent_keeps_only_so_many_messages(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENT_TEXTS_KEPT", 3)
    st = State()
    for i in range(5):
        said = keep_agent_text(st, AGENT_TU, f"t{i}")

    assert [i["text"] for i in st.bg_agent_texts[AGENT_TU]["items"]] == ["t2", "t3", "t4"]
    assert said["n"] == 5 and said["first"] == 3 and said["dropped"] == 2


def test_an_agent_keeps_only_so_many_bytes(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENT_TEXT_BYTES", 10)
    st = State()
    keep_agent_text(st, AGENT_TU, "aaaa")
    keep_agent_text(st, AGENT_TU, "bbbb")
    said = keep_agent_text(st, AGENT_TU, "ééé")   # 6 bytes

    rec = st.bg_agent_texts[AGENT_TU]
    assert [i["text"] for i in rec["items"]] == ["bbbb", "ééé"]
    assert rec["bytes"] == 10
    assert said["first"] == 2 and said["dropped"] == 1


def test_the_newest_message_is_kept_whatever_its_size(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENT_TEXT_BYTES", 10)
    st = State()
    keep_agent_text(st, AGENT_TU, "short")
    said = keep_agent_text(st, AGENT_TU, "a good deal longer than ten")

    assert [i["text"] for i in st.bg_agent_texts[AGENT_TU]["items"]] == [
        "a good deal longer than ten"]
    assert said["first"] == 2


def test_only_the_agents_heard_from_last_are_kept(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 2)
    st = State()
    keep_agent_text(st, "a", "1")
    keep_agent_text(st, "b", "2")
    keep_agent_text(st, "a", "3")        # a is heard from again
    keep_agent_text(st, "c", "4")

    assert list(st.bg_agent_texts) == ["a", "c"]


def test_an_agent_kept_already_takes_no_room(monkeypatch):
    """Heard from again with the bound reached, it pushes out nobody."""
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 3)
    st = State()
    for agent in "abc":
        keep_agent_text(st, agent, "x")
    keep_agent_text(st, "b", "again")

    assert list(st.bg_agent_texts) == ["a", "c", "b"]


def test_an_agent_dropped_and_heard_from_again_goes_on_numbering():
    """Review: its texts were numbered from 0 again, and a tab that still
    had its old ones took the new ones for texts it had, and dropped them."""
    import tool_manager as tm
    st = State()
    old = [keep_agent_text(st, "a", f"old {i}")["n"] for i in range(3)]
    for i in range(tm.BG_AGENTS_WITH_TEXTS):
        keep_agent_text(st, f"other{i}", "x")
    assert "a" not in st.bg_agent_texts
    new = keep_agent_text(st, "a", "Found the bug")

    assert new["n"] > max(old)
    assert new["first"] == new["n"]


def test_texts_go_on_numbering_when_turned_off_and_on():
    """A tab that missed the status update saying it was off keeps the old
    texts; the new ones must not be taken for them."""
    st = State()
    first = keep_agent_text(st, "a", "one")["n"]
    set_session_option(st, "bg_agent_messages", False)
    set_session_option(st, "bg_agent_messages", True)

    assert keep_agent_text(st, "a", "two")["n"] > first


def test_an_agent_that_has_said_nothing_is_not_sent():
    st = State()
    note_agent_tool_use(st, AGENT_TU)

    assert agent_texts_snapshot(st.bg_agent_texts) == {}


def test_a_tool_call_counts_as_hearing_from_the_agent(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 2)
    st = State()
    keep_agent_text(st, "a", "1")
    keep_agent_text(st, "b", "2")
    note_agent_tool_use(st, "a")
    keep_agent_text(st, "c", "3")

    assert list(st.bg_agent_texts) == ["a", "c"]


# --- never with the panels ----------------------------------------------------

def test_the_status_ticker_does_not_carry_them():
    """It serialises the panels every tick, and an agent's row is in them:
    what the agent said must not be, or every tick resends all of it."""
    br, state, sent = _bridge()
    secret = "a sentence the agent said " * 20
    _launch_and_say(br, _says(secret))
    assert state.background_tasks, "no row for the agent"

    tick = json.dumps({"status": state_to_status_dict(state, br.config),
                       "panels": state_to_panels_dict(state)})
    assert "a sentence the agent said" not in tick
    assert state_to_status_dict(state, br.config)["bg_agent_messages"] is True


def test_an_ended_agents_row_names_its_tool_use(monkeypatch):
    """So that its texts stay in its row while the row is shown."""
    monkeypatch.setattr(tool_manager, "PANEL_GRACE_S", 60.0)
    st = State()
    tool_manager.register_bg_task(st, "a1", "local_agent", "sleeper",
                                  tool_use_id=AGENT_TU)
    tool_manager.complete_bg_task(st, "a1", "completed")

    done = state_to_panels_dict(st)["completed_bg"]
    assert done[0]["tool_use_id"] == AGENT_TU


# --- a tab that attaches -------------------------------------------------------

class _Rt:
    def __init__(self, st, cfg):
        self.state, self.config = st, cfg
        self.rid, self.epoch, self.seq = "s1", "e1", 0

    def meta(self):
        return {"rid": self.rid}


def _attach(monkeypatch, st) -> list[dict]:
    cfg = parse_args([])
    st.session_id = None
    rt = _Rt(st, cfg)
    got: list[dict] = []

    async def send_to(_ws, msg):
        got.append(msg)

    monkeypatch.setattr(server, "send_to", send_to)
    monkeypatch.setattr(server, "_runtime_for_ws", lambda w: rt)
    monkeypatch.setattr(server, "_picker_mode", False)
    asyncio.run(server._send_initial_state(object()))
    return got


def test_a_tab_that_attaches_is_sent_what_was_kept(monkeypatch):
    st = init_state_from_config(parse_args([]))
    keep_agent_text(st, AGENT_TU, "one")
    got = _attach(monkeypatch, st)

    types_ = [m["type"] for m in got]
    assert "bg_agent_texts" in types_
    # After the panels it belongs to.
    assert types_.index("bg_agent_texts") > types_.index("status_update")
    snap = got[types_.index("bg_agent_texts")]
    assert snap["agents"][AGENT_TU]["items"][0]["text"] == "one"


def test_a_tab_is_sent_none_when_there_are_none(monkeypatch):
    """So that it drops what another session's agents said."""
    got = _attach(monkeypatch, init_state_from_config(parse_args([])))

    assert {"type": "bg_agent_texts", "agents": {}} in got


# --- the flag, the command, the hand-over -------------------------------------
#
# A session option (config.SESSION_OPTIONS): what a launch was given of it is
# handed to a hub it joins, for the session it opens, open already or not.

def test_the_flag():
    assert Config().bg_agent_messages is True
    assert parse_args([]).bg_agent_messages is True
    assert parse_args([]).session_options_given == ()
    off = parse_args(["--no-bg-agent-messages"])
    assert off.bg_agent_messages is False
    assert off.session_options_given == ("bg_agent_messages",)
    assert parse_args(["--no-bg-agent-messages",
                       "--bg-agent-messages"]).bg_agent_messages is True
    assert not init_state_from_config(off).bg_agent_messages


def test_the_command_is_known():
    assert classify("/bg-agent-messages off") == ("bg-agent-messages", "off")
    assert classify("/bg-agent-messages") == ("bg-agent-messages", "")
    assert "/bg-agent-messages" in SLASH_COMMANDS


def test_the_command_turns_it_off_and_drops_what_was_kept():
    st = State()
    cfg = Config()
    keep_agent_text(st, AGENT_TU, "one")

    res = try_immediate_command("bg-agent-messages", "off", st, cfg)
    assert st.bg_agent_messages is False and not st.bg_agent_texts
    # A status update goes to every tab, which drops its copy on it.
    assert res.state_updates == {"bg_agent_messages": False}

    res = try_immediate_command("bg-agent-messages", "on", st, cfg)
    assert st.bg_agent_messages is True
    assert res.state_updates == {"bg_agent_messages": True}
    res = try_immediate_command("bg-agent-messages", "", st, cfg)
    assert "ON" in res.messages[0]["data"]["message"]
    res = try_immediate_command("bg-agent-messages", "sideways", st, cfg)
    assert "Usage: /bg-agent-messages" in res.messages[0]["data"]["message"]
    assert st.bg_agent_messages is True


def test_an_unknown_option_is_refused():
    with pytest.raises(ValueError):
        set_session_option(State(), "bg_agent_mesages", False)


def test_the_hand_over_says_only_what_the_launch_said():
    def given(*argv):
        return server._hub_launch_kwargs(parse_args(list(argv)), None)["session_options"]

    assert given() == {}
    assert given("--no-bg-agent-messages") == {"bg_agent_messages": False}
    assert given("--bg-agent-messages") == {"bg_agent_messages": True}


def test_it_goes_on_the_wire(monkeypatch):
    import urllib.request
    seen = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true, "rid": "R1"}'

    def fake_urlopen(req, timeout=None):
        seen.update(json.loads(req.data.decode("utf-8")))
        return _Resp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    server._launch_into_hub(8787, cwd="C:/w", resume=None, no_continue=False,
                            session_options={"bg_agent_messages": False})

    assert seen["session_options"] == {"bg_agent_messages": False}


def test_a_launch_opens_its_session_with_it(monkeypatch, tmp_path):
    got = {}

    class _RT:
        rid = "R7"

    async def create(**kw):
        got.update(kw)
        return _RT()

    monkeypatch.setattr(server, "_create_runtime", create)
    monkeypatch.setattr(server, "config", parse_args([]))
    for sent, want in ((None, {}), ({"bg_agent_messages": False},
                                    {"bg_agent_messages": False}),
                       ({"bg_agent_messages": True}, {"bg_agent_messages": True}),
                       # From a launch newer or older than the hub, or garbled.
                       ({"bg_agent_messages": "no", "no_such": True}, {}),
                       ("on", {})):
        got.clear()
        asyncio.run(server.api_session_launch({"cwd": str(tmp_path),
                                               "no_continue": True,
                                               "session_options": sent}))
        assert got["session_options"] == want, sent


def test_the_runtime_is_made_with_it(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "config", parse_args([]))
    seen = {}

    def stop(cfg):
        seen["cfg"] = cfg
        raise RuntimeError("stop here")

    monkeypatch.setattr(server, "init_state_from_config", stop)
    with pytest.raises(RuntimeError):
        asyncio.run(server._create_runtime(
            cwd=str(tmp_path), no_continue=True,
            session_options={"bg_agent_messages": False}))
    assert seen["cfg"].bg_agent_messages is False


def test_a_launch_at_an_open_session_sets_it_there(monkeypatch):
    st = State()
    st.session_id = "sid-live"
    keep_agent_text(st, AGENT_TU, "one")
    cfg = parse_args([])
    br = types.SimpleNamespace(event_queue=asyncio.Queue(), config=cfg)
    rt = types.SimpleNamespace(rid="R1", state=st, config=cfg, bridge=br)
    monkeypatch.setattr(server, "runtimes", {"R1": rt})
    monkeypatch.setattr(server, "config", parse_args([]))

    def launch(**options):
        return asyncio.run(server.api_session_launch(
            {"cwd": "C:/w", "resume": "sid-live", "session_options": options}))

    assert launch()["reused"] is True
    assert st.bg_agent_messages is True and st.bg_agent_texts
    launch(bg_agent_messages=False)
    assert st.bg_agent_messages is False and not st.bg_agent_texts
    launch(bg_agent_messages=True)
    assert st.bg_agent_messages is True


def test_move_takes_the_setting_along():
    import inspect
    assert inspect.getsource(server._do_move).count(
        'session_options=carry["session_options"]') == 2
    st = State()
    st.bg_agent_messages = False
    rt = types.SimpleNamespace(state=st, config=parse_args([]), bridge=None)
    assert server._move_carry(rt, "C:/w", "sid")["session_options"][
        "bg_agent_messages"] is False
