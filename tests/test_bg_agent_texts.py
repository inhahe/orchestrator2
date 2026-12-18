"""What a background agent says is shown in its row (--bg-agent-messages).

The CLI streams a background agent's messages on the session's own stream,
each naming the Agent tool use that started it (``parent_tool_use_id``), and
the hub takes them out of the session's turns (test_background_agent_stream).
Its row in the background panel showed only the CLI's one-line description of
its current step.  Now each text message of its is sent to the tabs as its row
shows it -- cut to the row's three lines -- one message per text, and kept
whole on disk (text_store) for the row's list, which a tab loads when it is
opened (test_text_store.py).  In memory the hub keeps of each agent only its
latest, as the row shows it, and counts: what a tab that attaches is sent, a
message an agent.  Never with the panel snapshot the status ticker sends every
two seconds, or each tick would send all of it again.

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
import hubkit                                        # noqa: E402
import tool_manager                                    # noqa: E402
from cli_stream import send as _send, updated as _updated  # noqa: E402
from commands import classify, try_immediate_command   # noqa: E402
from config import SLASH_COMMANDS, Config, parse_args  # noqa: E402
from sdk_bridge import SDKBridge                       # noqa: E402
from state import (                                    # noqa: E402
    State, init_state_from_config, set_session_option, state_to_panels_dict,
    state_to_status_dict,
)
import text_store                                      # noqa: E402
from tool_manager import (                             # noqa: E402
    agent_texts_snapshot, forget_agent_texts, keep_agent_text, note_agent_tool_use,
    said_preview,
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
    assert texts[0]["cut"] == 0 and texts[0]["count"] == 1
    # For a page from before the store, which keeps what it is sent from
    # `first` on: the latest alone.
    assert texts[0]["first"] == 1 and texts[0]["dropped"] == 0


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
    """Its latest, as its row shows it, and how many it said; the rest is on
    disk, for its list."""
    br, state, sent = _bridge()
    _launch_and_say(br, _says("one"), _calls(1), _says("two"))

    assert agent_texts_snapshot(state.bg_agent_texts) == [
        {"agent": AGENT_TU, "n": 2, "k": 2, "text": "two", "tools": 1, "cut": 0,
         "count": 2, "first": 2, "dropped": 1}]
    text_store.flush()
    page = state.text_store.page_now(text_store.AGENT_TEXTS, AGENT_TU, None, None)
    assert [(i["n"], i["k"], i["text"], i["tools"]) for i in page["items"]] == [
        (1, 1, "one", 0), (2, 2, "two", 1)]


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


# --- what is kept, and where ---------------------------------------------------
#
# Until 2026-12-16 the hub kept each agent's newest 200 texts within 64 KB,
# each cut at 16,000 characters, for at most 16 agents -- past that, kept
# rows were dismissed behind the user's back.  Now nothing is given up: every
# text is kept whole on disk, and in memory only what the row's line shows.

def test_every_text_is_kept_whole_and_its_row_gets_what_its_line_shows():
    st = State()
    long = "x" * (text_store.PAGE_CHARS * 2 + 1234)
    said = keep_agent_text(st, AGENT_TU, long)

    assert said["text"] == long[:tool_manager.SAID_PREVIEW_CHARS]
    assert said["cut"] == len(long) - tool_manager.SAID_PREVIEW_CHARS
    assert st.bg_agent_texts[AGENT_TU]["last"]["text"] == said["text"]
    text_store.flush()
    assert st.text_store.whole_now(text_store.AGENT_TEXTS, AGENT_TU, said["n"]) == long


def test_no_agent_is_given_up_for_another():
    st = State()
    for i in range(40):                    # the old bound was 16
        keep_agent_text(st, f"agent{i}", f"said {i}")

    assert len(st.bg_agent_texts) == 40
    assert len(agent_texts_snapshot(st.bg_agent_texts)) == 40


def test_nor_an_agents_early_texts_for_its_later_ones():
    st = State()
    for i in range(300):                   # the old bound was 200
        keep_agent_text(st, AGENT_TU, f"text {i}")

    assert st.bg_agent_texts[AGENT_TU]["count"] == 300
    text_store.flush()
    page = st.text_store.page_now(text_store.AGENT_TEXTS, AGENT_TU, 2, None)
    assert [i["text"] for i in page["items"]] == ["text 0"]


def test_the_rows_line_is_its_first_three_lines():
    lines = "one\ntwo\nthree\nfour\nfive"
    assert said_preview(lines) == "one\ntwo\nthree"
    assert said_preview("one\ntwo\nthree") == "one\ntwo\nthree"
    assert said_preview("one\ntwo\nthree\n") == "one\ntwo\nthree"
    assert said_preview("") == ""


def test_and_no_more_than_three_lines_can_hold():
    n = tool_manager.SAID_PREVIEW_CHARS
    assert said_preview("y" * (n + 50)) == "y" * n
    assert said_preview("y" * (n + 50) + "\nb\nc\nd") == "y" * n
    wide = "y" * (n - 10) + "\n" + "z" * 40 + "\nthird"
    assert said_preview(wide) == wide[:n]


def _css_rule(css: str, selector: str) -> str:
    """The declarations of the first rule of *selector* alone."""
    import re
    m = re.search(r"(?m)^" + re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert m, f"no rule for {selector}"
    return m.group(1)


def _px(decls: str, prop: str) -> list[int]:
    import re
    m = re.search(r"(?m)^\s*" + re.escape(prop) + r"\s*:\s*([^;]+);", decls)
    assert m, f"no {prop}"
    return [int(v) for v in re.findall(r"(\d+)(?:px)?", m.group(1))]


def test_what_three_lines_can_hold_is_read_from_the_stylesheet():
    """The bound is the line under the row as styles.css draws it: change
    the sidebar, the padding, the font or the clamp, and it follows."""
    css = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "static", "styles.css"), encoding="utf-8").read()
    sidebar = _css_rule(css, "#sidebar")
    body = _css_rule(css, ".panel-body")
    said = _css_rule(css, ".panel-item-said")
    assert _px(sidebar, "max-width") == [tool_manager.SIDEBAR_MAX_PX]
    _top, body_side, *_ = _px(body, "padding")
    _t, right, _b, left = _px(said, "padding")
    assert tool_manager.SAID_INSET_PX == 2 * body_side + left + right
    assert _px(said, "font-size") == [tool_manager.SAID_FONT_PX]
    assert _px(said, "-webkit-line-clamp") == [tool_manager.SAID_LINES]
    assert _px(said, "line-clamp") == [tool_manager.SAID_LINES]


def test_an_agent_dismissed_and_heard_from_again_goes_on_numbering():
    """Review: its texts were numbered from 0 again, and a tab that still
    had its old ones took the new ones for texts it had, and dropped them."""
    st = State()
    old = [keep_agent_text(st, "a", f"old {i}")["n"] for i in range(3)]
    forget_agent_texts(st, "a")
    assert "a" not in st.bg_agent_texts
    new = keep_agent_text(st, "a", "Found the bug")

    assert new["n"] > max(old)
    assert new["count"] == 1
    text_store.flush()
    page = st.text_store.page_now(text_store.AGENT_TEXTS, "a", None, None)
    assert [i["text"] for i in page["items"]] == ["Found the bug"], "its old texts came back"


def test_texts_go_on_numbering_when_turned_off_and_on():
    """A tab that missed the status update saying it was off keeps the old
    texts; the new ones must not be taken for them."""
    st = State()
    first = keep_agent_text(st, "a", "one")["n"]
    set_session_option(st, "bg_agent_messages", False)
    set_session_option(st, "bg_agent_messages", True)

    assert keep_agent_text(st, "a", "two")["n"] > first


def test_turned_off_what_was_kept_on_disk_goes_too():
    st = State()
    keep_agent_text(st, "a", "one")
    set_session_option(st, "bg_agent_messages", False)

    text_store.flush()
    assert st.text_store.page_now(text_store.AGENT_TEXTS, "a", None, None)["items"] == []


def test_an_agent_that_has_said_nothing_is_not_sent():
    st = State()
    note_agent_tool_use(st, AGENT_TU)

    assert agent_texts_snapshot(st.bg_agent_texts) == []


def test_its_tool_calls_are_counted_for_its_next_text():
    st = State()
    note_agent_tool_use(st, AGENT_TU)
    note_agent_tool_use(st, AGENT_TU)

    assert keep_agent_text(st, AGENT_TU, "found it")["tools"] == 2
    assert keep_agent_text(st, AGENT_TU, "fixed it")["tools"] == 0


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
    """Nothing first, so that it drops another session's; then each agent's
    latest, a message each, after the panels they belong to."""
    st = init_state_from_config(parse_args([]))
    keep_agent_text(st, AGENT_TU, "one")
    keep_agent_text(st, AGENT_TU, "two")
    keep_agent_text(st, "toolu_other", "three")
    got = _attach(monkeypatch, st)

    types_ = [m["type"] for m in got]
    assert types_.index("bg_agent_texts") > types_.index("status_update")
    assert got[types_.index("bg_agent_texts")]["agents"] == {}
    texts = [m for m in got if m["type"] == "bg_agent_text"]
    assert [(m["agent"], m["text"], m["count"]) for m in texts] == [
        (AGENT_TU, "two", 2), ("toolu_other", "three", 1)]
    assert types_.index("bg_agent_text") > types_.index("bg_agent_texts")


def test_no_message_a_tab_attaching_is_sent_grows_with_the_agents(monkeypatch):
    """The lesson of the 60 MB message: neither how many agents there are,
    nor how much they said, makes any one message bigger."""
    st = init_state_from_config(parse_args([]))
    for i in range(30):
        for _ in range(5):
            keep_agent_text(st, f"toolu_{i}", "a long report " * 500)
    got = _attach(monkeypatch, st)

    texts = [m for m in got if m["type"].startswith("bg_agent_text")]
    assert len(texts) == 31
    biggest = max(len(json.dumps(m)) for m in texts)
    assert biggest < tool_manager.SAID_PREVIEW_CHARS + 300, biggest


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
