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

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from claude_agent_sdk import (  # noqa: E402
    AssistantMessage, ResultMessage, TextBlock, ToolResultBlock, ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk.types import (  # noqa: E402
    SystemMessage, TaskNotificationMessage, TaskProgressMessage,
    TaskStartedMessage,
)

import sdk_bridge                                     # noqa: E402
from config import parse_args                         # noqa: E402
from sdk_bridge import SDKBridge                      # noqa: E402
from state import init_state_from_config, state_to_panels_dict  # noqa: E402

SETTLE = 0.2
QUIET = 0.3
AGENT_TU = "toolu_agent"
STEP_TU = "toolu_step"
DRAWN = {"assistant_text", "tool_use", "tool_result", "thinking"}


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(sdk_bridge, "TURN_END_SETTLE_S", SETTLE)
    monkeypatch.setattr(sdk_bridge, "INTERRUPT_QUIET_S", QUIET)
    monkeypatch.setattr(sdk_bridge, "BG_DONE_BELL_GRACE", 0.3)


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
    cfg = parse_args([])
    state = init_state_from_config(cfg)
    sent: list[dict] = []

    async def bcast(msg: dict) -> None:
        sent.append(msg)

    br = SDKBridge(config=cfg, state=state, broadcaster=bcast)
    br.client = FakeClient(**client)
    if cli:
        br._set_cli_state(cli)
    return br, state, sent


# --- the CLI's messages, as measured ---------------------------------------

def _cli(word: str) -> SystemMessage:
    return SystemMessage(subtype="session_state_changed",
                         data={"type": "system", "subtype": "session_state_changed",
                               "state": word})


def _init() -> SystemMessage:
    return SystemMessage(subtype="init", data={"session_id": "sid-1"})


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


def _said(text: str = "launched") -> AssistantMessage:
    return AssistantMessage(content=[TextBlock(text)], model="m")


def _result(subtype: str = "success") -> ResultMessage:
    return ResultMessage(subtype=subtype, duration_ms=1, duration_api_ms=1,
                         is_error=False, num_turns=1, session_id="sid-1")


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
    return [
        SystemMessage(subtype="task_updated",
                      data={"task_id": task_id, "patch": {"status": "killed"}}),
        TaskNotificationMessage(
            subtype="task_notification", data={}, task_id=task_id,
            status="stopped", output_file="", summary="sleeper", uuid="u",
            session_id="sid-1"),
    ]


async def _send(br, *msgs, gap: float = 0.005) -> None:
    for m in msgs:
        await br._route(m)
        await asyncio.sleep(gap)


async def _launch_turn(br) -> None:
    """A turn of the CLI's own that launches a background agent and ends,
    the CLI still running (waiting for the agent): as measured."""
    await _send(br, _cli("running"), _init(), _launch(), _started(),
                _launched(), _said(), _result())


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
        await _send(br, _cli("running"), _init(), _launch(background=False),
                    _agent_says("working"), _result("error_during_execution"),
                    _cli("idle"), _agent_interrupted())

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


def test_a_running_cli_with_no_background_task_still_gets_its_long_wait():
    br, _state, _sent = _bridge()

    async def go():
        await _send(br, _cli("running"))
        await asyncio.sleep(4 * SETTLE)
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


def test_ctrl_c_ends_a_ghost_turn_nothing_will_end():
    br, state, sent = _bridge()

    async def go():
        await _open_stranded(br)
        state.queued_prompts.append("are you there?")
        waiter = asyncio.create_task(br._await_next_prompt())
        await br.interrupt()
        await asyncio.sleep(QUIET / 2)
        early = state.busy
        prompt = await asyncio.wait_for(waiter, QUIET + 4 * SETTLE + 1)
        return early, prompt

    early, prompt = asyncio.run(go())

    assert early, "closed before the CLI had a moment to answer"
    assert not state.busy
    ends = [m for m in sent if m.get("type") == "turn_end"]
    assert [m["subtype"] for m in ends] == ["interrupted"]
    assert prompt == "are you there?"


def test_a_ghost_turn_that_answers_the_interrupt_ends_on_its_result():
    br, state, sent = _bridge("running")

    async def go():
        await _send(br, _init(), _said("working"))
        await br.interrupt()
        for _ in range(6):
            await asyncio.sleep(QUIET / 3)
            await _send(br, _said("winding down"))
        still = state.busy
        await _send(br, _result("error_during_execution"), _cli("idle"))
        await asyncio.sleep(QUIET * 1.5)
        return still

    still = asyncio.run(go())

    assert still, "closed while it was still answering"
    assert not state.busy
    ends = [m for m in sent if m.get("type") == "turn_end"]
    assert len(ends) == 1 and ends[0]["subtype"] == "error_during_execution"


def test_the_watch_is_for_the_turn_it_was_started_on():
    """The interrupted turn ended on its result, and the CLI started another
    turn of its own, silent at first (seconds before its first output)."""
    br, state, _sent = _bridge("running")

    async def go():
        await _send(br, _init(), _said("working"))
        await br.interrupt()
        await _send(br, _result("error_during_execution"), _init())
        await asyncio.sleep(QUIET * 2)
        return state.busy

    assert asyncio.run(go()), "the next turn was closed by the last one's interrupt"


def test_a_second_ctrl_c_counts_the_quiet_from_itself():
    br, state, _sent = _bridge()

    async def go():
        await _open_stranded(br)
        await br.interrupt()
        await asyncio.sleep(QUIET * 0.6)
        await br.interrupt()
        await asyncio.sleep(QUIET * 0.6)
        between = state.busy
        await asyncio.sleep(QUIET * 0.8)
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
