"""A background agent's messages are no turn of the session.

Reported 2026-12-15, two sessions:

* "Unreal room 2": a background agent's ``browser_evaluate`` hung on an
  endless loop in its own test page for 30 minutes, and the ``browser_close``
  after it for 29 more.  All that time the session read "working", the agent's
  stuck call shown as the session's, and the user's prompt sat in the queue.
  Ctrl+C stopped the agent -- and the session read "working" for good.
* "Good Photons c": a background agent launched at the end of a turn streamed
  as a ghost turn, and the user's prompt was held.  The first Ctrl+C stopped
  the agent; seven more said "Interrupting…" and did nothing.  After a reload
  the page showed the session's real last words -- the turn's closing report,
  which the agent's work had been drawn below -- still "working", and no
  prompt would go.

Measured against the bundled CLI 2.1.321 on 2026-12-15, in a scratch
directory: the turn that launches a background agent gets the Agent tool's
result ("Async agent launched") at once and ends; the CLI then says nothing --
no "idle" -- while the agent works, and the agent's messages come on the
session's stream naming the Agent tool use (``parent_tool_use_id``).  Ctrl+C
then kills the agent and its job, the CLI says "idle", and only *after* that
come the agent's last two messages: a rejected tool result and "[Request
interrupted by user for tool use]", both naming the Agent tool use.  Those
sequences are the ones below.

Offline: a real ``SDKBridge`` with a fake client and a list broadcaster;
messages go through the dispatcher's own routing (``_route``).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from claude_agent_sdk import (  # noqa: E402
    AssistantMessage, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage,
)
from claude_agent_sdk.types import (  # noqa: E402
    TaskProgressMessage, TaskStartedMessage,
)

import sdk_bridge                                     # noqa: E402
from cli_stream import (                              # noqa: E402
    cli as _cli, init as _init, notified as _notified, output as _said,
    result as _cli_result, send as _send, updated as _updated,
)
from config import parse_args                         # noqa: E402
from hubkit import HANG_S, a_bridge_clock             # noqa: E402
from sdk_bridge import SDKBridge                      # noqa: E402
from state import init_state_from_config, state_to_panels_dict  # noqa: E402

SETTLE = 0.2
QUIET = 0.3
AGENT_TU = "toolu_agent"
STEP_TU = "toolu_step"
JOB_TU = "toolu_job"
DRAWN = {"assistant_text", "tool_use", "tool_result", "thinking"}


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    """The bridge's windows, short.  A test that holds that one has not yet
    lapsed runs on the bridge's clock (a_bridge_clock, made before its
    bridge), which lapses only as the test moves it: on the real clock, a
    test starved of the CPU sees the window lapse between its own steps."""
    monkeypatch.setattr(sdk_bridge, "TURN_END_SETTLE_S", SETTLE)
    monkeypatch.setattr(sdk_bridge, "INTERRUPT_QUIET_S", QUIET)
    monkeypatch.setattr(sdk_bridge, "BG_DONE_BELL_GRACE", 0.3)
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_POLL_S", 0.02)


class FakeClient:
    """The control requests a Ctrl+C or a panel's ✕ sends."""

    def __init__(self, *, refuse_stop: bool = False) -> None:
        self.interrupts = 0
        self.stopped: list[str] = []
        self.refuse_stop = refuse_stop

    async def interrupt(self) -> None:
        self.interrupts += 1

    async def stop_task(self, task_id: str) -> None:
        if self.refuse_stop:
            raise RuntimeError("no such task")
        self.stopped.append(task_id)


def _bridge(cli: str | None = "idle", **client):
    """A bridge between turns, the CLI's last word *cli*, with a fake client
    (*client* its options) and a list broadcaster."""
    cfg = parse_args([])
    state = init_state_from_config(cfg)
    state.bell_events = {"turn-done", "bg-done"}
    sent: list[dict] = []

    async def bcast(msg: dict) -> None:
        sent.append(msg)

    br = SDKBridge(config=cfg, state=state, broadcaster=bcast)
    br.client = FakeClient(**client)
    if cli:
        br._set_cli_state(cli)
    return br, state, sent


# --- the CLI's messages, as measured ---------------------------------------

def _result(subtype: str = "success"):
    return _cli_result(subtype=subtype)


def _launch(background: bool = True) -> AssistantMessage:
    """The session's Agent tool use."""
    return AssistantMessage(content=[ToolUseBlock(
        AGENT_TU, "Agent", {"description": "sleeper", "prompt": "check the page",
                            "run_in_background": background})], model="m")


def _started() -> TaskStartedMessage:
    return TaskStartedMessage(
        subtype="task_started", data={}, task_id="a1", description="sleeper",
        uuid="u", session_id="sid-1", tool_use_id=AGENT_TU, task_type="local_agent")


def _launched() -> UserMessage:
    """Its result, at once: the CLI sends it as a list of text blocks."""
    return UserMessage(content=[ToolResultBlock(AGENT_TU, [
        {"type": "text", "text": "Async agent launched successfully. (This tool "
                                 "result is internal metadata)"}], None)])


def _agent_result(text: str = "Finished.") -> UserMessage:
    """A foreground agent's result, when it is done."""
    return UserMessage(content=[ToolResultBlock(AGENT_TU, text, None)])


def _agent_step() -> AssistantMessage:
    return AssistantMessage(content=[ToolUseBlock(
        STEP_TU, "mcp__playwright__browser_close", {})], model="m",
        parent_tool_use_id=AGENT_TU)


def _agent_says(text: str) -> AssistantMessage:
    return AssistantMessage(content=[TextBlock(text)], model="m",
                            parent_tool_use_id=AGENT_TU)


def _agent_rejected() -> UserMessage:
    return UserMessage(content=[ToolResultBlock(
        STEP_TU, "The user doesn't want to proceed with this tool use.", True)],
        parent_tool_use_id=AGENT_TU)


def _agent_interrupted() -> UserMessage:
    return UserMessage(content=[TextBlock("[Request interrupted by user for tool use]")],
                       parent_tool_use_id=AGENT_TU)


def _progress(text: str) -> TaskProgressMessage:
    return TaskProgressMessage(
        subtype="task_progress", data={"description": text}, task_id="a1",
        description=text, usage=None, uuid="u", session_id="sid-1",
        tool_use_id=AGENT_TU, last_tool_name="x")


def _stopped(task_id: str = "a1") -> list:
    """A task the CLI was asked to stop, as it says so."""
    return [_updated(task_id, "killed"),
            _notified(task_id, "stopped", summary="sleeper")]


def _agent_job() -> list:
    """The agent starts a background shell: its tool use, the task's start,
    and the tool result that says where its output goes."""
    return [
        AssistantMessage(content=[ToolUseBlock(
            JOB_TU, "Bash", {"command": "python -m http.server 8731",
                             "run_in_background": True})],
            model="m", parent_tool_use_id=AGENT_TU),
        TaskStartedMessage(
            subtype="task_started", data={}, task_id="b9",
            description="Serve the designer folder", uuid="u",
            session_id="sid-1", tool_use_id=JOB_TU, task_type="local_bash"),
        UserMessage(content=[ToolResultBlock(
            JOB_TU, "Command running in background with ID: b9. Output is "
                    "being written to: C:\\tmp\\tasks\\b9.output", None)],
            parent_tool_use_id=AGENT_TU),
    ]


async def _launch_turn(br) -> None:
    """A turn of the CLI's own that launches a background agent and ends,
    the CLI still running (waiting for the agent): as measured."""
    await _send(br, _cli("running"), _init(), _launch(), _started(),
                _launched(), _said("launched"), _result())


def _drawn(sent: list[dict]) -> list[dict]:
    return [m for m in sent if m.get("type") in DRAWN]


# --------------------------------------------------------------------------
# The reports
# --------------------------------------------------------------------------

def test_an_agent_at_work_is_no_turn_of_the_session():
    """"Unreal room 2": its steps were the session "working", and drawn as
    the session's own."""
    br, state, sent = _bridge()

    async def go():
        await _launch_turn(br)
        sent.clear()
        await _send(br, _agent_step(), _agent_says("checking the page"),
                    _agent_rejected())

    asyncio.run(go())

    assert not state.busy, "the agent's work was taken for a turn of the session"
    assert not _drawn(sent), f"the agent's work was drawn as the session's: {_drawn(sent)}"


def test_a_prompt_sent_while_the_agent_works_goes_to_the_session():
    """The prompt held for 64 minutes.  The CLI, waiting for the agent, runs
    a prompt it is sent as a turn of its own."""
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, _agent_step())
        state.queued_prompts.append("the background is white")
        waiter = asyncio.create_task(br._await_next_prompt())
        await _send(br, _agent_says("still looking"))
        return await asyncio.wait_for(waiter, 4 * SETTLE + 1)

    assert asyncio.run(go()) == "the background is white"


def test_ctrl_c_on_the_agent_leaves_the_session_idle():
    """Both reports' end: the agent's last words come after the CLI's "idle",
    and opened a ghost turn that nothing could end -- "working" for good, and
    no prompt would go."""
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, _agent_step())
        await br.interrupt()
        await _send(br, *_stopped(), _cli("idle"), _agent_rejected(),
                    _agent_interrupted())
        busy = state.busy
        state.queued_prompts.append("what happened?")
        waiter = asyncio.create_task(br._await_next_prompt())
        return busy, await asyncio.wait_for(waiter, 4 * SETTLE + 1)

    busy, prompt = asyncio.run(go())

    assert not busy, "the agent's last words opened a turn nothing will end"
    assert prompt == "what happened?"


# --------------------------------------------------------------------------
# Whose messages they are
# --------------------------------------------------------------------------

def test_a_foreground_agents_messages_are_its_turns():
    """A foreground agent's tool use runs until the agent is done, and the
    turn waits on it: its steps are that turn's, drawn as they come."""
    br, state, sent = _bridge()

    async def go():
        await _send(br, _cli("running"), _init(), _launch(background=False),
                    _agent_says("looking at the page"))
        during = [m.get("content") for m in sent if m.get("type") == "assistant_text"]
        await _send(br, _agent_result(), _said("Done."), _result(), _cli("idle"))
        return during

    during = asyncio.run(go())

    assert "looking at the page" in during
    assert not state.busy


def test_a_foreground_agent_is_judged_in_the_order_the_cli_sent():
    """A turn of ours reads its queue later than the dispatcher routes it, so
    the agent's first message cannot wait for the turn to have seen its
    parent."""
    br, _state, _sent = _bridge()

    async def go():
        br.turn_active.set()
        await br._route(_launch(background=False))
        await br._route(_agent_says("first step"))
        return br.turn_msg_queue.qsize()

    assert asyncio.run(go()) == 2, "the foreground agent's first message was dropped"


def test_a_background_agent_stays_out_of_a_turn_of_ours():
    """Its text would otherwise be streamed into the session's reply."""
    br, _state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        br.turn_active.set()
        await br._route(_agent_says("an agent's aside"))
        before = br.turn_msg_queue.qsize()
        await br._route(_said("the session's reply"))
        return before, br.turn_msg_queue.qsize()

    assert asyncio.run(go()) == (0, 1)


def test_a_foreground_agent_is_over_when_its_tool_use_has_its_result():
    br, state, sent = _bridge()

    async def go():
        await _send(br, _cli("running"), _init(), _launch(background=False),
                    _agent_result())
        sent.clear()
        await _send(br, _agent_says("a straggler"))

    asyncio.run(go())
    assert not _drawn(sent)


def test_a_result_ends_every_tool_use_of_its_turn():
    """A turn interrupted while its foreground agent ran: the turn's result
    comes without the agent's, and the agent's last words after it are no
    turn either."""
    br, state, _sent = _bridge()

    async def go():
        # No "idle" after the result: the CLI is still waiting for something
        # else (a background agent), so only the tool uses tell.
        await _send(br, _cli("running"), _init(), _launch(background=False),
                    _agent_says("working"), _result("error_during_execution"),
                    _agent_interrupted())

    asyncio.run(go())
    assert not state.busy


def test_the_log_names_a_background_agent_once(caplog):
    br, _state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, _agent_step(), _agent_says("a"), _agent_says("b"))

    with caplog.at_level(logging.INFO, logger="sdk_bridge"):
        asyncio.run(go())
    named = [r for r in caplog.records if "background agent" in r.getMessage()]
    assert len(named) == 1 and AGENT_TU in named[0].getMessage()


# --------------------------------------------------------------------------
# The CLI waiting for its background tasks
# --------------------------------------------------------------------------

def test_a_cli_waiting_for_its_background_tasks_is_soon_taken_for_idle():
    """It says nothing until the last task ends: a prompt must not wait for
    that, nor for CLI_RUNNING_UNSEEN_S."""
    br, _state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)
        return br._cli_state, br._cli_idle_inferred

    assert asyncio.run(go()) == ("idle", True)


def test_a_running_cli_with_no_background_agent_still_gets_its_long_wait():
    """A background shell does not keep the CLI in its run loop (2.1.280),
    nor does a row the CLI forgot: a "running" then is unexplained, and the
    long wait is all that holds a prompt back from the turn it may be."""
    br, state, _sent = _bridge()
    from tool_manager import register_bg_task
    register_bg_task(state, "b1", "local_bash", "a dev server", tool_use_id="tu-b1")

    async def go():
        await _send(br, _cli("running"))
        await asyncio.sleep(4 * SETTLE)
        return br._cli_state

    assert asyncio.run(go()) == "running"


def test_a_cli_with_a_turn_open_is_not_taken_for_idle(monkeypatch):
    """Its init came into a turn of ours that was over: no ghost turn shows
    it yet, but the CLI is running it."""
    clock = a_bridge_clock(monkeypatch)
    br, _state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, _cli("running"))
        br.turn_active.set()
        await _send(br, _result(), _init())
        br.turn_active.clear()
        await clock.move(4 * SETTLE)
        return br._cli_state

    assert asyncio.run(go()) == "running"


def test_its_next_init_is_still_a_turn_of_its_own():
    """Taken for idle, the CLI is still in its run loop: the turn it starts
    for the agent's end opens with an init and no "running", and a prompt
    must wait for that turn rather than go into it."""
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)
        await _send(br, *_stopped(), _init())
        busy = state.busy
        state.queued_prompts.append("next")
        held = br._held_by_a_turn()
        return busy, held

    assert asyncio.run(go()) == (True, True)


def test_the_log_has_each_word_the_cli_says(caplog):
    """What these reports could not be read without: when the CLI said it
    was working, and when it said it was not."""
    br, _state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)
        await _send(br, _cli("idle"))

    with caplog.at_level(logging.INFO, logger="sdk_bridge"):
        asyncio.run(go())
    words = [r.getMessage() for r in caplog.records
             if r.getMessage().startswith("the CLI says")]
    assert words == ["the CLI says running (was idle)",
                     "the CLI says idle (was idle, inferred)"], words


def test_its_own_idle_ends_the_inference():
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)
        await _send(br, _cli("idle"), _init())
        return br._cli_idle_inferred, state.busy

    assert asyncio.run(go()) == (False, False)


# --------------------------------------------------------------------------
# Ctrl+C on a ghost turn nothing will end
# --------------------------------------------------------------------------

async def _open_stranded(br):
    """A ghost turn the CLI does not run: it has said "idle", and nothing
    more of the turn will come."""
    await br._begin_ghost_turn_if_needed()


def test_ctrl_c_ends_a_ghost_turn_nothing_will_end(monkeypatch):
    clock = a_bridge_clock(monkeypatch)
    br, state, sent = _bridge()

    async def go():
        await _open_stranded(br)
        state.queued_prompts.append("are you there?")
        waiter = asyncio.create_task(br._await_next_prompt())
        await br.interrupt()
        await clock.move(QUIET / 2)
        early = state.busy
        await clock.move(QUIET + 4 * SETTLE)
        assert waiter.done(), "the prompt waited past the quiet and the settle"
        return early, waiter.result()

    early, prompt = asyncio.run(go())

    assert early, "closed before the CLI had a moment to answer"
    assert not state.busy
    ends = [m for m in sent if m.get("type") == "turn_end"]
    assert [m["subtype"] for m in ends] == ["interrupted"]
    assert prompt == "are you there?"


def test_a_ghost_turn_that_answers_the_interrupt_ends_on_its_result(monkeypatch):
    """Its init not seen (it shows only from its output), so only its
    messages show it alive."""
    clock = a_bridge_clock(monkeypatch)
    br, state, sent = _bridge("running")

    async def go():
        await _send(br, _said("working"))
        await br.interrupt()
        for _ in range(6):
            await clock.move(QUIET / 3)
            await _send(br, _said("winding down"))
        still = state.busy
        await _send(br, _result("error_during_execution"), _cli("idle"))
        await clock.move(QUIET * 1.5)
        return still

    still = asyncio.run(go())

    assert still, "closed while it was still answering"
    assert not state.busy
    ends = [m for m in sent if m.get("type") == "turn_end"]
    assert len(ends) == 1 and ends[0]["subtype"] == "error_during_execution"


def _retrying():
    from claude_agent_sdk.types import SystemMessage
    return SystemMessage(subtype="api_retry", data={"error": "overloaded"})


def test_any_message_of_the_turn_shows_it_alive(monkeypatch):
    """A slow wind-down may send only system messages of its own (a retry,
    a status): they count."""
    clock = a_bridge_clock(monkeypatch)
    br, state, _sent = _bridge("running")

    async def go():
        await _send(br, _said("working"))
        await br.interrupt()
        for _ in range(6):
            await clock.move(QUIET / 3)
            await _send(br, _retrying())
        return state.busy

    assert asyncio.run(go()), "closed while system messages of it were coming"


def test_an_agents_progress_does_not_keep_a_turn_alive():
    """An agent reports a step every few seconds, whatever the turn does:
    counted, it would keep a dead turn open for as long as any agent works."""
    br, state, _sent = _bridge("running")

    async def go():
        await _send(br, _said("working"))
        await br.interrupt()
        for _ in range(6):
            await asyncio.sleep(QUIET / 3)
            await _send(br, _progress("Running npm test"))
        await asyncio.sleep(QUIET / 2)
        return state.busy

    assert not asyncio.run(go()), "an agent's steps kept the dead turn open"


def test_the_watch_leaves_a_turn_the_cli_still_has_open():
    """Its init came, its result has not: the CLI is running it, and its
    result will end it, however long the interrupt takes to act."""
    br, state, sent = _bridge("running")

    async def go():
        await _send(br, _init(), _said("working"))
        await br.interrupt()
        await asyncio.sleep(QUIET * 2.5)
        still = state.busy
        await _send(br, _result("error_during_execution"), _cli("idle"))
        return still

    assert asyncio.run(go()), "closed a turn the CLI was still running"
    ends = [m for m in sent if m.get("type") == "turn_end"]
    assert [m["subtype"] for m in ends] == ["error_during_execution"]


def test_but_a_result_that_late_is_not_coming(monkeypatch):
    """Its result has not come in CLI_RUNNING_UNSEEN_S: it will not, and
    the turn, and the CLI's, are taken for over."""
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_UNSEEN_S", 3 * QUIET)
    br, state, sent = _bridge("running")

    async def go():
        await _send(br, _init(), _said("working"))
        await br.interrupt()
        await asyncio.sleep(QUIET * 4.5)
        return state.busy, br._cli_turn_open

    assert asyncio.run(go()) == (False, False), "held for good"
    ends = [m for m in sent if m.get("type") == "turn_end"]
    assert [m["subtype"] for m in ends] == ["interrupted"]


def test_a_turn_interrupted_while_another_is_closed_is_watched_too():
    """Another turn begins, and is interrupted, while the watch is still
    telling the tabs it closed the first: the watch goes on to it."""
    cfg = parse_args([])
    state = init_state_from_config(cfg)
    br = None
    hooked: list[bool] = []

    async def bcast(msg: dict) -> None:
        if (msg.get("type") == "turn_end" and msg.get("subtype") == "interrupted"
                and not hooked):
            hooked.append(True)
            await br._route(_said("another turn"))
            await br.interrupt()

    br = SDKBridge(config=cfg, state=state, broadcaster=bcast)
    br.client = FakeClient()
    br._set_cli_state("running")

    async def go():
        await _send(br, _said("working"))
        await br.interrupt()
        await asyncio.sleep(QUIET * 2.8)
        return hooked, state.busy

    hooked_, busy = asyncio.run(go())
    assert hooked_, "the first turn was not closed"
    assert not busy, "the turn interrupted during the close-out was left open"


def test_the_watch_is_for_the_turn_it_was_started_on():
    """The interrupted turn ended on its result, and the CLI started another
    turn of its own, which shows here from its output -- while the watch
    slept.  Woken, it finds a ghost turn open, not the one it watched."""
    br, state, _sent = _bridge("running")

    async def go():
        await _send(br, _said("working"))
        await br.interrupt()
        # The watch has looked, and sleeps out the quiet.  Looking between
        # the result and the next turn, it would find none open, and end.
        await asyncio.sleep(QUIET / 3)
        await _send(br, _result("error_during_execution"), _said("another turn"),
                    gap=0)
        await asyncio.sleep(QUIET * 2)
        return state.busy

    assert asyncio.run(go()), "the next turn was closed by the last one's interrupt"


def test_a_second_ctrl_c_counts_the_quiet_from_itself(monkeypatch):
    clock = a_bridge_clock(monkeypatch)
    br, state, _sent = _bridge()

    async def go():
        await _open_stranded(br)
        await br.interrupt()
        await clock.move(QUIET * 0.6)
        await br.interrupt()
        await clock.move(QUIET * 0.6)
        between = state.busy
        await clock.move(QUIET * 0.8)
        return between

    between = asyncio.run(go())
    assert between, "closed counting from the first Ctrl+C"
    assert not state.busy


def test_an_interrupt_says_in_the_log_what_it_hit(caplog):
    br, _state, _sent = _bridge()

    async def go():
        await _open_stranded(br)
        await br.interrupt()

    with caplog.at_level(logging.INFO, logger="sdk_bridge"):
        asyncio.run(go())
    lines = [r.getMessage() for r in caplog.records
             if r.getMessage().startswith("interrupt:")]
    assert lines and "a ghost turn" in lines[0] and "idle" in lines[0], lines


# --------------------------------------------------------------------------
# The agent's row
# --------------------------------------------------------------------------

def test_an_agents_progress_is_what_its_row_says_it_is_doing():
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, _progress("Running mcp__playwright__browser_close"))

    asyncio.run(go())
    rows = state_to_panels_dict(state)["background_tasks"]
    assert [r["activity"] for r in rows] == ["Running mcp__playwright__browser_close"]
    assert rows[0]["stop_with"] == "cli"


def test_its_stop_button_asks_the_cli_to_stop_it():
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        return await br.kill_bg_task("a1")

    assert asyncio.run(go()) is True
    assert br.client.stopped == ["a1"]
    assert state.background_tasks["a1"]["kill_note"] == "stopping"


def test_a_cli_that_cannot_stop_it_is_said_so():
    br, state, _sent = _bridge(refuse_stop=True)

    async def go():
        await _launch_turn(br)
        return await br.kill_bg_task("a1")

    assert asyncio.run(go()) is False
    assert "could not" in state.background_tasks["a1"]["kill_note"]


def test_a_task_the_cli_reports_killed_has_ended():
    """What it sends for a task it was asked to stop; the notification after
    it is sometimes left out."""
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, _updated("a1", "killed"))

    asyncio.run(go())
    assert "a1" not in state.background_tasks, "the row says running for good"


# --------------------------------------------------------------------------
# A background agent's own jobs
# --------------------------------------------------------------------------

def test_a_job_the_agent_starts_keeps_its_command_and_output_file():
    """Without them its process cannot be found, so a hung one is never
    called stalled and holds idle teardown, /model and the trim for good."""
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, *_agent_job())

    asyncio.run(go())
    row = state.background_tasks["b9"]
    assert row.get("command") == "python -m http.server 8731"
    assert row.get("output_path") == "C:\\tmp\\tasks\\b9.output"


def _agent_runs(tid: str, command: str | None = "make") -> AssistantMessage:
    inp = {"command": command} if command else {"file_path": "big.txt",
                                                "content": "x" * 1000}
    return AssistantMessage(content=[ToolUseBlock(tid, "Bash" if command else "Write",
                                                  inp)],
                            model="m", parent_tool_use_id=AGENT_TU)


def test_only_so_many_of_an_agents_tool_uses_are_kept(monkeypatch):
    monkeypatch.setattr(sdk_bridge, "BG_AGENT_TOOL_USES_KEPT", 2)
    br, _state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        for i in range(3):
            await _send(br, _agent_runs(f"t{i}"))

    asyncio.run(go())
    assert list(br._bg_agent_tool_uses) == ["t1", "t2"]


def test_only_its_tool_uses_that_run_a_command_are_kept():
    """Only they can start a job; a Write's whole file would be kept for
    nothing, and push out the one that matters."""
    br, _state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, _agent_runs("w1", command=None), _agent_runs("b1"))

    asyncio.run(go())
    assert list(br._bg_agent_tool_uses) == ["b1"]
    assert br._bg_agent_tool_uses["b1"]["input"] == {"command": "make"}


def test_an_agents_job_is_known_for_one_after_its_tool_use_is_forgotten(monkeypatch):
    """The agent works on through many tool calls before its job ends."""
    monkeypatch.setattr(sdk_bridge, "BG_AGENT_TOOL_USES_KEPT", 1)
    br, state, sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, *_agent_job())
        await _send(br, _agent_runs("later"))
        await asyncio.sleep(4 * SETTLE)
        await _send(br, _updated("b9"), _notified("b9"))
        await asyncio.sleep(0.6)

    asyncio.run(go())
    assert JOB_TU not in br._bg_agent_tool_uses
    assert "bg-done" not in _bells(sent)
    done = [m for m in sent if m.get("type") == "bg_complete" and m["task_id"] == "b9"]
    assert done and done[0]["command"] == "python -m http.server 8731", \
        "its command was lost with its tool use"


def test_a_stopped_agent_rings_no_bell_for_the_turn_the_cli_runs_about_it():
    """As measured: stopped, the agent's end starts a turn of the CLI's, for
    a task-notification, which ends before the CLI goes idle."""
    br, _state, sent = _bridge()

    async def go():
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)
        await _send(br, *_stopped(), _init(), _said("The agent was stopped."),
                    _cli_result(origin={"kind": "task-notification"}),
                    _cli("idle"))
        await asyncio.sleep(0.6)

    asyncio.run(go())
    assert "bg-done" not in _bells(sent)


def test_what_was_dealt_with_before_the_cli_was_idle_is_not_counted_again():
    """A task of the session's ended and the CLI went idle; much later the
    user stops an agent: the turn about that is not a task dealt with."""
    br, state, sent = _bridge()
    from tool_manager import register_bg_task
    register_bg_task(state, "b1", "local_bash", "build", tool_use_id="tu-b1")

    async def go():
        await _send(br, _updated("b1"), _notified("b1"), _cli("idle"))
        await asyncio.sleep(0.6)                 # b1's own bell
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)
        await _send(br, *_stopped(), _init(), _said("The agent was stopped."),
                    _cli_result(origin={"kind": "task-notification"}),
                    _cli("idle"))
        await asyncio.sleep(0.6)

    asyncio.run(go())
    assert _bells(sent).count("bg-done") == 1, _bells(sent)


def test_a_wait_that_gave_up_on_the_cli_forgets_its_turn_too():
    """Its state and an open turn of its are forgotten together: either left
    would hold everything still."""
    br, _state, _sent = _bridge("running")

    async def go():
        await _send(br, _init())
        await br._await_ghost_settled(timeout=0.1)
        return br._cli_state, br._cli_turn_open, br._cli_quiet.is_set()

    assert asyncio.run(go()) == (None, False, True)


def test_a_foreground_agents_plan_in_a_turn_of_the_clis_is_not_the_sessions():
    br, state, _sent = _bridge()
    state.current_todos = [{"content": "the session's step", "status": "pending"}]
    agent_plan = AssistantMessage(content=[ToolUseBlock(
        "toolu_plan", "TodoWrite",
        {"todos": [{"content": "the agent's step", "status": "pending"}]})],
        model="m", parent_tool_use_id=AGENT_TU)

    asyncio.run(_send(br, _cli("running"), _init(), _launch(background=False),
                      agent_plan))

    assert [t["content"] for t in state.current_todos] == ["the session's step"]


def test_a_stop_that_does_not_land_says_so(monkeypatch):
    """Its ✕ is held back while a stop is under way; one that has not
    landed is offered again."""
    monkeypatch.setattr(sdk_bridge, "STOP_GRACE_S", 0.2)
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await br.kill_bg_task("a1")
        during = state.background_tasks["a1"]["kill_note"]
        await asyncio.sleep(0.4)
        return during, state.background_tasks["a1"]["kill_note"]

    assert asyncio.run(go()) == ("stopping", "the CLI has not stopped it")


def test_a_killed_shell_shows_what_it_wrote(tmp_path):
    """A "killed" patch carries no output, and the notification after it,
    which would, is a duplicate: what it wrote is read from the file its
    start stated."""
    out = tmp_path / "b9.output"
    out.write_text("serving on 8731\n", encoding="utf-8")
    br, state, sent = _bridge()
    from tool_manager import register_bg_task
    register_bg_task(state, "b9", "local_bash", "dev server", tool_use_id="tu-b9")
    state.background_tasks["b9"]["output_path"] = str(out)

    asyncio.run(_send(br, _updated("b9", "killed"), _notified("b9", "stopped")))

    done = [m for m in sent if m.get("type") == "bg_complete"]
    assert len(done) == 1 and done[0]["output"] == "serving on 8731\n", done


def _bells(sent):
    return [m["event"] for m in sent if m.get("type") == "bell"]


def test_a_stopped_agent_rings_no_bell():
    """Stopped, not dealt with: there is nothing for bg-done to announce."""
    br, _state, sent = _bridge()

    async def go():
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)
        await _send(br, *_stopped(), _cli("idle"))
        await asyncio.sleep(0.6)

    asyncio.run(go())
    assert "bg-done" not in _bells(sent)


def test_the_end_of_an_agents_own_job_rings_no_bell():
    """Its end goes to the agent, which works on: nothing for the user yet."""
    br, _state, sent = _bridge()

    async def go():
        await _launch_turn(br)
        await _send(br, *_agent_job())
        await asyncio.sleep(4 * SETTLE)
        await _send(br, _updated("b9"), _notified("b9"))
        await asyncio.sleep(0.6)

    asyncio.run(go())
    assert "bg-done" not in _bells(sent)


def test_the_end_of_a_task_of_the_sessions_still_rings():
    br, state, sent = _bridge()
    from tool_manager import register_bg_task
    register_bg_task(state, "b1", "local_bash", "build", tool_use_id="tu-b1")

    async def go():
        await _send(br, _updated("b1"), _notified("b1"))
        await asyncio.sleep(0.6)

    asyncio.run(go())
    assert "bg-done" in _bells(sent)


# --------------------------------------------------------------------------
# A turn of the CLI's that shows nothing yet
# --------------------------------------------------------------------------

async def _our_turn_then_the_clis(br):
    """Idle taken for the CLI's while an agent works; a turn of ours, and the
    CLI going straight on to a turn of its own (the agent's end), whose init
    comes after our result while our turn still holds the stream."""
    await _launch_turn(br)
    await asyncio.sleep(4 * SETTLE)
    br.turn_active.set()
    await _send(br, _init(), _said("ours"), _result(), _init())
    br.turn_active.clear()


def test_a_prompt_waits_for_a_turn_whose_init_came_into_ours():
    br, state, _sent = _bridge()

    async def go():
        await _our_turn_then_the_clis(br)
        state.queued_prompts.append("next")
        waiter = asyncio.create_task(br._await_next_prompt())
        await asyncio.sleep(4 * SETTLE)
        early = waiter.done()
        await _send(br, _said("about the agent"), _result())
        return early, await asyncio.wait_for(waiter, 4 * SETTLE + 1)

    early, prompt = asyncio.run(go())
    assert not early, "sent into the turn the CLI had started"
    assert prompt == "next"


async def _our_turn_given_up(br):
    """Idle taken for the CLI's while an agent works; a turn of ours that
    run_turn stopped waiting for -- interrupted, its result late -- so the
    CLI still has it open, and nothing of it is shown here."""
    await _launch_turn(br)
    await asyncio.sleep(4 * SETTLE)
    br.turn_active.set()
    await _send(br, _init(), _said("ours"))
    br.turn_active.clear()


def test_the_late_result_of_a_turn_given_up_on_lets_the_prompt_go():
    """No ghost turn to end, and no "idle" coming: its result is what lets
    what it held go."""
    br, state, _sent = _bridge()

    async def go():
        await _our_turn_given_up(br)
        state.queued_prompts.append("next")
        waiter = asyncio.create_task(br._await_next_prompt())
        await asyncio.sleep(2 * SETTLE)
        early = waiter.done()
        await _send(br, _result())
        return early, await asyncio.wait_for(waiter, 4 * SETTLE + 1)

    early, prompt = asyncio.run(go())
    assert not early, "sent into the turn the CLI still had open"
    assert prompt == "next"


def test_a_cli_turn_given_up_on_does_not_hold_for_good(monkeypatch):
    """A turn of ours run_turn stopped waiting for -- interrupted, its result
    late -- with the CLI waiting for an agent, so saying nothing: its result
    may never come, and nothing else would free what it holds."""
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_UNSEEN_S", 0.5)
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)          # idle taken
        br.turn_active.set()
        await _send(br, _init(), _said("ours"))
        br.turn_active.clear()                   # run_turn gave up
        state.queued_prompts.append("next")
        waiter = asyncio.create_task(br._await_next_prompt())
        await asyncio.sleep(0.3)
        early = waiter.done()
        return early, await asyncio.wait_for(waiter, HANG_S)

    early, prompt = asyncio.run(go())
    assert not early, "sent at once into the turn the CLI still had open"
    assert prompt == "next", "held for good"


def test_the_settle_follows_the_late_result_of_a_turn_given_up_on():
    """Its end is a turn's end: the CLI may go straight on to another, and a
    prompt sent in that instant goes into it."""
    br, state, _sent = _bridge()

    async def go():
        await _our_turn_given_up(br)
        state.queued_prompts.append("next")
        waiter = asyncio.create_task(br._await_next_prompt())
        await asyncio.sleep(2 * SETTLE)
        ended = time.monotonic()
        await _send(br, _result())
        await asyncio.wait_for(waiter, 4 * SETTLE + 1)
        return time.monotonic() - ended

    assert asyncio.run(go()) >= SETTLE * 0.9, "sent without the settle"


def test_a_cli_waiting_for_another_kind_of_task_is_soon_taken_for_idle():
    """Only a shell is known not to keep the CLI waiting."""
    br, state, _sent = _bridge()
    from tool_manager import register_bg_task
    register_bg_task(state, "w1", "local_workflow", "a workflow", tool_use_id="tu-w1")

    async def go():
        await _send(br, _cli("running"))
        await asyncio.sleep(4 * SETTLE)
        return br._cli_state, br._cli_idle_inferred

    assert asyncio.run(go()) == ("idle", True)


def test_a_turn_of_ours_waits_for_a_turn_whose_init_came_into_ours():
    br, _state, _sent = _bridge()

    async def go():
        await _our_turn_then_the_clis(br)
        waiter = asyncio.create_task(br._await_ghost_settled(timeout=5))
        await asyncio.sleep(2 * SETTLE)
        early = waiter.done()
        await _send(br, _result())
        await asyncio.wait_for(waiter, 1)
        return early

    assert not asyncio.run(go()), "our turn went into the CLI's"


def test_the_clis_idle_ends_a_turn_of_its_that_sent_no_result():
    br, state, _sent = _bridge("running")

    async def go():
        await _send(br, _init(), _cli("idle"))
        state.queued_prompts.append("next")
        return br._held_by_a_turn()

    assert asyncio.run(go()) is False, "held for good by a turn that is over"


def test_a_permission_prompt_does_not_end_the_inference():
    """It comes in the middle of a run: the CLI is still in its run loop, and
    its next turn still opens with an init alone."""
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)
        await _send(br, _cli("requires_action"), _init())
        return br._cli_idle_inferred, state.busy

    assert asyncio.run(go()) == (True, True)


# --------------------------------------------------------------------------
# What comes after a turn of ours' result
# --------------------------------------------------------------------------

class _Routing:
    """A CLI whose answer to our prompt is *script*, delivered through the
    dispatcher's own routing all at once -- already in the pipe by the time
    the turn reads its first message, the case where what follows its
    result arrives while it still holds the stream."""

    def __init__(self, br, script):
        self.br = br
        self.script = script
        self.feeds: list[asyncio.Task] = []

    async def query(self, text):
        self.feeds.append(asyncio.create_task(self._feed()))

    async def _feed(self):
        for m in self.script:
            await self.br._route(m)

    async def interrupt(self):  # pragma: no cover
        pass


def test_a_task_that_ends_just_after_our_result_is_not_lost():
    """The turn stops reading its queue at its result and holds the stream a
    moment longer: a task's end then went into that queue, unread, and its
    row said running for good."""
    br, state, sent = _bridge()
    from tool_manager import register_bg_task
    register_bg_task(state, "b1", "local_bash", "build", tool_use_id="tu-b1")
    br.client = _Routing(br, [_cli("running"), _init(), _said("Done."), _result(),
                              _updated("b1"), _notified("b1"), _cli("idle")])

    async def go():
        await br.run_turn("go")
        for t in br.client.feeds:
            await t

    asyncio.run(go())
    assert "b1" not in state.background_tasks, "its end was lost"
    assert [m["task_id"] for m in sent if m.get("type") == "bg_complete"] == ["b1"]


def test_what_comes_after_our_result_follows_our_turns_end():
    br, state, sent = _bridge()
    from tool_manager import register_bg_task
    register_bg_task(state, "b1", "local_bash", "build", tool_use_id="tu-b1")
    br.client = _Routing(br, [_cli("running"), _init(), _said("Done."), _result(),
                              _updated("b1"), _notified("b1")])

    async def go():
        await br.run_turn("go")
        for t in br.client.feeds:
            await t

    asyncio.run(go())
    kinds = [m.get("type") for m in sent]
    assert kinds.index("bg_complete") > kinds.index("turn_start")


def test_what_waits_goes_before_the_next_turn_claims_the_stream():
    """Left waiting -- a turn's end cut short -- it is handed on before the
    next turn takes the stream, which would otherwise add to it."""
    br, state, sent = _bridge()
    from tool_manager import register_bg_task
    register_bg_task(state, "b1", "local_bash", "build", tool_use_id="tu-b1")
    br._after_result = [_updated("b1"), _notified("b1")]
    br.client = _Routing(br, [_cli("running"), _init(), _said("Done."), _result()])

    async def go():
        await br.run_turn("go")
        for t in br.client.feeds:
            await t

    asyncio.run(go())
    kinds = [m.get("type") for m in sent]
    assert "b1" not in state.background_tasks
    assert kinds.index("bg_complete") < kinds.index("turn_start"), \
        "what waited went after the next turn had begun"


def test_a_message_after_our_result_and_the_clis_idle_opens_no_turn():
    """After its result a message is between turns, though the turn still
    holds the stream: judged as such when it arrives."""
    br, state, _sent = _bridge()

    async def go():
        br.turn_active.set()
        await _send(br, _cli("running"), _init(), _said("ours"), _result(),
                    _cli("idle"), _said("a stray"))
        br.turn_active.clear()
        await br._flush_after_result()
        return state.busy

    assert asyncio.run(go()) is False, "a stray after the idle opened a turn"


def test_a_message_that_finds_what_waits_comes_after_it():
    """The turn has let go of the stream, and nothing has handed on what came
    after its result yet: the next message does, first."""
    br, state, sent = _bridge("running")
    from tool_manager import register_bg_task
    register_bg_task(state, "b1", "local_bash", "build", tool_use_id="tu-b1")

    async def go():
        br.turn_active.set()
        await _send(br, _init(), _said("ours"), _result(),
                    _updated("b1"), _notified("b1"))
        br.turn_active.clear()
        await _send(br, _said("the next turn"))

    asyncio.run(go())
    kinds = [(m.get("type"), m.get("content")) for m in sent]
    done = kinds.index(("bg_complete", None))
    nxt = kinds.index(("assistant_text", "the next turn"))
    assert done < nxt, "the next turn overtook what came before it"


def test_a_cli_command_hands_on_what_came_after_its_result():
    """/rename claims the stream like a turn, and its result is followed by
    the CLI's "idle"."""
    br, _state, _sent = _bridge()
    br.request_cli_command("/rename X")
    br.client = _Routing(br, [_cli("running"), _init(),
                              AssistantMessage(content=[TextBlock("Session renamed to: X")],
                                               model="<synthetic>"),
                              _result(), _cli("idle")])

    async def go():
        await br._run_pending_cli_command()
        for t in br.client.feeds:
            await t
        return br._after_result

    assert asyncio.run(go()) is None, "what came after its result was left waiting"


# --------------------------------------------------------------------------
# After the CLI's own "idle"
# --------------------------------------------------------------------------

def test_a_message_after_the_cli_said_idle_opens_no_turn(caplog):
    """It belongs to no turn: the CLI runs nothing until it says "running".
    A turn opened for it would read "working" with nothing to end it."""
    br, state, sent = _bridge()

    with caplog.at_level(logging.WARNING, logger="sdk_bridge"):
        asyncio.run(_send(br, _said("a stray")))

    assert not state.busy
    assert not _drawn(sent)
    assert "after the CLI said it was idle" in caplog.text


def test_a_turn_of_ours_gets_its_own_output_whatever_the_cli_said_last():
    """The rule is for messages between turns: a turn of ours reads its own
    queue, and losing its output to a late or missing word would be worse."""
    br, _state, _sent = _bridge()

    async def go():
        br.turn_active.set()
        await _send(br, _said("our answer"))
        return br.turn_msg_queue.qsize()

    assert asyncio.run(go()) == 1


def test_what_a_cli_command_hands_on_is_judged_as_it_arrived():
    """A /rename met a turn of the model's: what came during the exchange is
    handed to the ghost-turn path after the CLI has said more, and was part
    of that turn, not after its "idle"."""
    br, state, sent = _bridge()
    br.request_cli_command("/rename X")
    script = [_cli("running"), _init(), _said("a turn of the model's"),
              _result(), _cli("idle")]

    class Client:
        async def query(self, text):
            for m in script:
                await br._route(m)

    br.client = Client()
    asyncio.run(br._run_pending_cli_command())

    assert any(m.get("type") == "assistant_text"
               and "a turn of the model's" in m.get("content", "") for m in sent), \
        "the model's turn was dropped"


def test_after_an_inferred_idle_a_message_still_opens_a_turn():
    """The CLI is in its run loop: a turn whose init was missed shows here
    from its output."""
    br, state, _sent = _bridge()

    async def go():
        await _launch_turn(br)
        await asyncio.sleep(4 * SETTLE)
        await _send(br, _said("about the agent"))

    asyncio.run(go())
    assert state.busy


# --------------------------------------------------------------------------
# A foreground agent's words
# --------------------------------------------------------------------------

def _foreground_agent_turn(br, *agent_msgs):
    """A client whose turn runs a foreground agent that sends *agent_msgs*."""
    class Client:
        async def query(self, prompt):
            for m in (_launch(background=False), *agent_msgs,
                      _agent_result("done"), _said("All done."), _result()):
                br.turn_msg_queue.put_nowait(m)

        async def interrupt(self):  # pragma: no cover
            pass

    return Client()


def test_a_foreground_agents_words_are_not_the_sessions_reply():
    """Its words are drawn as a block of their own, not streamed into the
    session's reply, which the API-error check reads: an agent's own failed
    call is not the session's."""
    br, state, sent = _bridge()
    br.client = _foreground_agent_turn(br, _agent_says("API Error: 529 Overloaded"))

    asyncio.run(br.run_turn("go"))

    texts = [(m["content"], m["delta"]) for m in sent
             if m.get("type") == "assistant_text"]
    assert ("API Error: 529 Overloaded", False) in texts, texts
    assert state.api_error_repeat_count == 0, "the agent's failure was the session's"


def test_a_foreground_agents_blank_words_are_not_drawn():
    """A block of only whitespace would cut the session's reply in two."""
    br, _state, sent = _bridge()
    br.client = _foreground_agent_turn(br, _agent_says("\n\n"))

    asyncio.run(br.run_turn("go"))

    assert not [m for m in sent if m.get("type") == "assistant_text"
                and not (m.get("content") or "").strip()]


def test_a_foreground_agents_plan_is_not_the_sessions():
    br, state, _sent = _bridge()
    state.current_todos = [{"content": "the session's step", "status": "pending"}]
    agent_plan = AssistantMessage(content=[ToolUseBlock(
        "toolu_plan", "TodoWrite",
        {"todos": [{"content": "the agent's step", "status": "pending"}]})],
        model="m", parent_tool_use_id=AGENT_TU)
    br.client = _foreground_agent_turn(br, agent_plan)

    asyncio.run(br.run_turn("go"))

    assert [t["content"] for t in state.current_todos] == ["the session's step"]
