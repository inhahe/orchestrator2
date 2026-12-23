"""A turn the CLI runs by itself is a turn from the moment the CLI says so.

Reported 2026-10-23: "sometimes when a background task completes and it sends
a queued prompt, the background task eats up the prompt and the model never
sees it."

The CLI runs a turn of its own for a finished background task, or a peer's
message, and streams nothing until the model's first output: seconds later (a
median of 3.5 s, up to 82 s, over 2868 such turns).  The hub took the session
for idle meanwhile, and what waits for an idle session -- the queued prompt
the task's end released, a typed one, a loop's wakeup, a deferred /model --
went into that turn; the hub's own turn then ended on the task's result.

The CLI says when it is working, though.  Measured against CLI 2.1.280, the
messages below are the sequences it sends: "running" 20-80 ms after a task's
end, an ``init`` at the start of every turn, and "idle" only once it has
nothing left to run -- none between back-to-back turns, one after an
interrupted turn's result.  Its word is what holds things back now.

Offline: a real ``SDKBridge`` with a list broadcaster; no SDK subprocess.
Messages go through the dispatcher's own routing (``_route``).
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sdk_bridge                                     # noqa: E402
from cli_stream import (                              # noqa: E402
    cli as _cli, init as _init, notified as _notified, output as _output,
    result as _result, send as _send, updated as _updated,
)
from config import parse_args                         # noqa: E402
from hubkit import (                                  # noqa: E402
    HANG_S, a_bridge_clock, settle_left_at_the_queueing)
from sdk_bridge import SDKBridge                      # noqa: E402
from state import HubPrompt, init_state_from_config   # noqa: E402
from tool_manager import register_bg_task             # noqa: E402

SETTLE = 0.2


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(sdk_bridge, "TURN_END_SETTLE_S", SETTLE)
    monkeypatch.setattr(sdk_bridge, "BG_DONE_BELL_GRACE", 0.3)


def _bridge(*tasks: str):
    """A bridge between turns, the CLI idle, background tasks *tasks* running."""
    cfg = parse_args([])
    state = init_state_from_config(cfg)
    state.bell_events = {"turn-done", "bg-done"}
    sent: list[dict] = []

    async def bcast(msg: dict) -> None:
        sent.append(msg)

    for t in tasks:
        register_bg_task(state, t, "local_bash", f"task {t}", tool_use_id=f"tu-{t}")
    br = SDKBridge(config=cfg, state=state, broadcaster=bcast)
    br._set_cli_state("idle")
    return br, state, sent


TASK = {"kind": "task-notification"}


async def _task_ends(br, task_id):
    """A task's end between turns, as the CLI sends it, up to the start of the
    turn it runs for it -- which shows nothing yet."""
    await _send(br, _updated(task_id), _notified(task_id), _cli("running"), _init())


async def _queued_during_a_turn(br, state, text="my question"):
    """A prompt typed while the CLI was busy, so queued; then that turn ends
    and the CLI is idle.  Returns the worker, poked and waiting out the settle."""
    await br._begin_ghost_turn_if_needed()
    br._set_cli_state("running")
    state.queued_prompts.append(text)
    waiter = asyncio.create_task(br._await_next_prompt())
    await asyncio.sleep(0.02)
    await _send(br, _output(), _result(), _cli("idle"))
    return waiter


def _bells(sent):
    return [m["event"] for m in sent if m.get("type") == "bell"]


# --------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------

def test_a_queued_prompt_waits_for_the_turns_the_cli_runs_by_itself(monkeypatch):
    """The report.  Two tasks end, and the CLI runs a turn for each, one
    straight after the other with no "idle" between; the prompt waits for
    both and then gets a turn of its own."""
    clock = a_bridge_clock(monkeypatch)
    br, state, _sent = _bridge("b1", "b2")

    async def go():
        waiter = await _queued_during_a_turn(br, state)
        await clock.move(SETTLE / 2)
        await _task_ends(br, "b1")
        await _send(br, _updated("b2"), _notified("b2"))
        await clock.move(SETTLE + 0.1)               # the turn shows nothing yet
        early = [waiter.done()]
        await _send(br, _output(), _result(TASK), _init())   # b1's turn, then b2's
        await clock.move(SETTLE + 0.1)
        early.append(waiter.done())
        await _send(br, _output("Both done."), _result(TASK), _cli("idle"))
        await clock.move(SETTLE + 0.1)               # the settle after it
        assert waiter.done(), "the prompt waited past the settle after the turns"
        return early, waiter.result()

    early, prompt = asyncio.run(go())

    assert early == [False, False], "the prompt went into one of the CLI's turns"
    assert prompt == "my question"


def test_the_session_is_working_from_the_clis_word():
    """Not from the model's first output, seconds later: so a typed prompt is
    queued (server.py routes by state.busy), and the status says working."""
    br, state, sent = _bridge("b1")

    asyncio.run(_task_ends(br, "b1"))

    assert state.busy
    assert not br._ghost_settled.is_set()
    assert any(m.get("type") == "status_update" for m in sent)


def test_its_turns_one_after_another_are_each_a_turn():
    br, state, sent = _bridge("b1", "b2")

    async def go():
        await _task_ends(br, "b1")
        await _send(br, _output(), _result(TASK), _init())
        between = state.busy
        await _send(br, _output(), _result(TASK), _cli("idle"))
        return between

    between = asyncio.run(go())

    assert between, "the second turn was not shown as working"
    assert not state.busy
    assert [m["type"] for m in sent].count("turn_end") == 2


def test_a_turn_of_ours_waits_while_the_cli_says_running():
    """Between one of the CLI's results and its next init, nothing is
    streaming, and only its "running" says a turn is coming."""
    br, state, _sent = _bridge()
    br._set_cli_state("running")

    async def go():
        waiting = asyncio.create_task(br._await_ghost_settled(timeout=5))
        await asyncio.sleep(0.1)
        early = waiting.done()
        await br._route(_cli("idle"))
        await asyncio.wait_for(waiting, 1)
        return early

    assert not asyncio.run(go()), "it started while the CLI was running"


def test_a_queued_prompt_waits_while_the_cli_says_running():
    """With nothing yet shown -- between one of its results and its next
    init, or just after "running" -- its word alone holds the prompt."""
    br, state, _sent = _bridge()

    async def go():
        br._set_cli_state("running")
        state.queued_prompts.append("my question")
        waiter = asyncio.create_task(br._await_next_prompt())
        br.event_queue.put_nowait(("wakeup", "bg-all-done"))
        await asyncio.sleep(SETTLE + 0.1)
        early = waiter.done()
        await br._route(_cli("idle"))
        return early, await asyncio.wait_for(waiter, SETTLE + 1)

    early, prompt = asyncio.run(go())

    assert not early, "the prompt went to a CLI that said it was running"
    assert prompt == "my question"


def test_a_loop_wakeup_due_then_waits():
    br, state, _sent = _bridge("b1")

    async def go():
        await _task_ends(br, "b1")
        await br._wakeup_timer(0.0, "Autonomous-loop wakeup")
        return list(state.queued_prompts)

    assert asyncio.run(go()) == [], "the wakeup went into the task's turn"
    assert br._wakeup_defers == 1
    br._cancel_wakeup()


def test_a_loop_wakeup_due_while_the_cli_says_running_waits():
    """With nothing of the turn shown yet -- between one of its results and
    its next init, say -- the CLI's word alone says the loop is not stalled."""
    br, state, _sent = _bridge()
    br._set_cli_state("running")

    async def go():
        await br._wakeup_timer(0.0, "Autonomous-loop wakeup")
        return list(state.queued_prompts)

    assert asyncio.run(go()) == [], "the wakeup went to a CLI running a turn"
    assert br._wakeup_defers == 1
    br._cancel_wakeup()


def test_a_loop_wakeup_due_in_the_instant_after_a_tasks_end_waits():
    """Due between a task's end and the CLI's "running" 20-80 ms later, the
    wakeup waits that moment out, and the CLI's word, come meanwhile, puts
    it off: sent, its turn would wait out the turn the CLI began for the
    task, in which the loop may well go on."""
    br, state, _sent = _bridge("b1")
    waited = br._wait_out_cli_turn_start

    async def the_cli_says_running_meanwhile():
        br._set_cli_state("running")
        return await waited()
    br._wait_out_cli_turn_start = the_cli_says_running_meanwhile

    async def go():
        await _send(br, _updated("b1"), _notified("b1"), gap=0)
        await br._wakeup_timer(0.0, "Autonomous-loop wakeup")
        return list(state.queued_prompts)

    assert asyncio.run(go()) == [], "the wakeup went as the CLI began a turn"
    assert br._wakeup_defers == 1
    br._cancel_wakeup()


def test_one_due_in_that_instant_goes_once_it_is_over_if_nothing_began():
    """Asked once that moment is over, with nothing begun, it goes: it is
    not put off a whole minute for the moment, a deferral that counts
    towards dropping the loop."""
    br, state, _sent = _bridge("b1")
    left = settle_left_at_the_queueing(br)

    async def go():
        await _send(br, _updated("b1"), _notified("b1"), gap=0)
        await br._wakeup_timer(0.0, "Autonomous-loop wakeup")
        return list(state.queued_prompts)

    queued = asyncio.run(go())
    br._cancel_wakeup()
    assert queued == ["Autonomous-loop wakeup"], "put off for the moment"
    assert isinstance(queued[0], HubPrompt) and queued[0].origin == HubPrompt.WAKEUP
    assert left and left[0] <= 0, "it went before the moment was over"
    assert br._wakeup_defers == 0


async def _a_wakeup_on_its_way(br, prompt="Autonomous-loop wakeup"):
    """A wakeup fired, and taken from the queue for a turn of ours."""
    await br._wakeup_timer(0.0, prompt)
    taken = await br._pop_queued_prompt()
    assert taken == prompt
    return taken


@pytest.mark.parametrize("meanwhile", ["rescheduled", "stopped", "nothing"])
def test_a_wakeup_on_its_way_goes_only_if_the_loop_still_needs_it(meanwhile):
    """Judged as it would be sent, not only as its timer fired.  Its turn
    can wait out a turn the CLI runs by itself, in which the model goes on
    with the loop and schedules the next wakeup: a nudge sent after it
    would go to a loop not stalled, and its turn would cancel the wakeup
    just scheduled.  Likewise a loop stopped meanwhile (/loop off)."""
    br, state, _sent = _bridge()
    sent_into: list[bool] = []
    br.client = _client_noting(br, br._cli_working, sent_into)

    async def go():
        wakeup = await _a_wakeup_on_its_way(br)
        if meanwhile == "rescheduled":
            br._arm_wakeup(600, "Autonomous-loop wakeup")
        elif meanwhile == "stopped":
            br.stop_loop()
        ran = await asyncio.wait_for(br.run_turn(wakeup), HANG_S)
        return ran, br._wakeup_task is not None

    ran, armed = asyncio.run(go())
    br._cancel_wakeup()

    if meanwhile == "nothing":
        assert ran is not None and sent_into == [False]
    else:
        assert ran is None and sent_into == [], "sent to a loop not stalled"
        assert armed == (meanwhile == "rescheduled"), "the wakeup scheduled meanwhile went"


def test_a_turn_of_ours_supersedes_a_wakeup_queued_behind_its_prompt():
    """As it does the wakeup still pending: if the model still wants the
    loop, it schedules the next in that turn.  Here it does not ("that's
    enough, stop"), and nothing nudges the loop after."""
    br, state, _sent = _bridge()
    sent_into: list[bool] = []
    br.client = _client_noting(br, br._cli_working, sent_into)

    async def go():
        state.queued_prompts.append("that's enough, stop")
        await br._wakeup_timer(0.0, "Autonomous-loop wakeup")
        users = await asyncio.wait_for(
            br.run_turn(await br._pop_queued_prompt()), HANG_S)
        wakeup = await asyncio.wait_for(
            br.run_turn(await br._pop_queued_prompt()), HANG_S)
        return users, wakeup

    users, wakeup = asyncio.run(go())
    br._cancel_wakeup()
    assert users is not None and wakeup is None
    assert sent_into == [False], "the wakeup went after the turn that superseded it"


def test_an_interrupt_puts_off_a_wakeup_on_its_way():
    """Not straight after the interrupt, which takes the session over: the
    loop's nudge waits a deferral, as for a turn still running."""
    br, state, _sent = _bridge()
    sent_into: list[bool] = []
    br.client = _client_noting(br, br._cli_working, sent_into)

    async def go():
        wakeup = await _a_wakeup_on_its_way(br)
        await br.interrupt()
        due = br._wakeup_fire_at
        ran = await asyncio.wait_for(br.run_turn(wakeup), HANG_S)
        return ran, due

    ran, due = asyncio.run(go())
    br._cancel_wakeup()

    assert ran is None and sent_into == [], "the nudge went straight after the interrupt"
    assert due is not None and due - time.monotonic() > sdk_bridge.WAKEUP_MIN_DELAY / 2


@pytest.mark.parametrize("stopped_by", ["/loop off", "ScheduleWakeup(stop=true)"])
def test_nor_a_wakeup_of_a_loop_stopped_meanwhile(stopped_by):
    """After /loop off an interrupt does not arm the wakeup on its way
    again: saved to disk and counting down, it would run the loop the user
    stopped, after a hub restart too."""
    br, state, _sent = _bridge()

    async def go():
        await br._wakeup_timer(0.0, "Autonomous-loop wakeup")
        if stopped_by == "/loop off":
            br.stop_loop()
        else:
            br._maybe_arm_wakeup("ScheduleWakeup", {"stop": True})
        await br.interrupt()
        return br.loop_status()

    status = asyncio.run(go())
    br._cancel_wakeup()
    assert status["armed"] is False and status["stopped"] is True


@pytest.mark.parametrize("gone", ["its turn failed", "deleted from the queue"])
def test_nor_one_no_longer_on_its_way(gone):
    """One whose turn failed first, or that the user deleted from the queue,
    is no longer on its way, so an interrupt long after arms nothing: it
    would be an unasked-for wakeup a minute after the user took the
    session over."""
    br, state, _sent = _bridge()

    async def go():
        await br._wakeup_timer(0.0, "Autonomous-loop wakeup")
        if gone == "deleted from the queue":
            del state.queued_prompts[0]
        else:
            async def broken():
                raise OSError("the transcript could not be read")
            br._note_worked_in = broken
            with pytest.raises(OSError):
                await br.run_turn(await br._pop_queued_prompt())
        await br.interrupt()
        return br._wakeup_task is not None

    armed = asyncio.run(go())
    br._cancel_wakeup()
    assert not armed, "a wakeup no longer on its way was armed again"


def test_a_wakeup_is_shown_as_it_is_sent_and_one_dropped_never():
    """Shown once, as the hub's, as it is sent -- not as its timer fires,
    nor as the user's: one dropped on its way would stand in the chat with
    no turn after it, and nothing to say why."""
    br, state, sent = _bridge()
    sent_into: list[bool] = []
    br.client = _client_noting(br, br._cli_working, sent_into)

    def shown():
        return [m["content"] for m in sent if m.get("type") == "injected_prompt"]

    async def go():
        await br._wakeup_timer(0.0, "the first")
        at_fire = shown()
        first = await br._pop_queued_prompt()
        br._arm_wakeup(600, "the next")           # the model scheduled the next
        dropped = await br.run_turn(first)
        br._cancel_wakeup()
        ran = await asyncio.wait_for(
            br.run_turn(await _a_wakeup_on_its_way(br, "the second")), HANG_S)
        return at_fire, dropped, ran

    at_fire, dropped, ran = asyncio.run(go())
    assert at_fire == [], "shown before it was sent"
    assert dropped is None and ran is not None
    assert shown() == ["the second"]
    assert not any(m.get("type") == "user_message" for m in sent), \
        "shown as the user's"


def test_a_typed_prompt_in_a_wakeups_words_is_the_users():
    """The hub knows its wakeup by what it is (HubPrompt), not by its
    words: a prompt typed in the same words is the user's, and goes, though
    the wakeup beside it is dropped as superseded (the model scheduled the
    next)."""
    br, state, _sent = _bridge()
    sent: list[str] = []

    class Client:
        async def query(self, prompt):
            sent.append(prompt)
            if prompt == "first":
                # During the turn: the loop's wakeup comes due and the model
                # schedules the next; the user types the same words.
                state.queued_prompts.append(HubPrompt("continue", HubPrompt.WAKEUP))
                br._arm_wakeup(600, "continue")
                br.event_queue.put_nowait(("message", "continue"))
            else:
                br.event_queue.put_nowait(("quit", ""))
            br.turn_msg_queue.put_nowait(_result())

        async def interrupt(self):  # pragma: no cover
            pass

    async def no_recycle(*, force=False):
        return False
    br._maybe_recycle_cli = no_recycle
    br.client = Client()

    async def go():
        br.event_queue.put_nowait(("message", "first"))
        await asyncio.wait_for(br.worker_loop(skip_connect=True), HANG_S)

    asyncio.run(go())
    br._cancel_wakeup()
    assert sent == ["first", "continue"], "the user's prompt was taken for the wakeup"


# --------------------------------------------------------------------------
# Reconnects
# --------------------------------------------------------------------------

def _reconnects(monkeypatch, br, state):
    done = []

    async def reconnect():
        done.append(state.busy)
    monkeypatch.setattr(br, "reconnect", reconnect)
    return done


def test_a_switch_deferred_for_the_tasks_waits_for_their_turn(monkeypatch):
    """The last task's end starts the CLI's turn for that task, which a
    reconnect then would cut off: the switch waits for that turn too."""
    br, state, _sent = _bridge("b1")
    done = _reconnects(monkeypatch, br, state)
    br._deferred_reconnect = "model → claude-x"

    async def go():
        waiter = asyncio.create_task(br._await_next_prompt())
        await asyncio.sleep(0.02)
        await _task_ends(br, "b1")
        await asyncio.sleep(SETTLE + 0.1)
        during = list(done)
        await _send(br, _output(), _result(TASK), _cli("idle"))
        await asyncio.sleep(SETTLE + 0.15)
        waiter.cancel()
        return during

    assert asyncio.run(go()) == [], "it reconnected under the task's turn"
    assert done == [False], "it was never applied after the turn"


def test_a_switch_typed_during_one_of_the_clis_turns_waits_for_it(monkeypatch):
    br, state, sent = _bridge()
    done = _reconnects(monkeypatch, br, state)

    async def go():
        await _send(br, _cli("running"), _init())
        now = await br._reconnect_or_defer("model → claude-x")
        waiter = asyncio.create_task(br._await_next_prompt())
        await asyncio.sleep(0.02)
        during = list(done)
        await _send(br, _output(), _result(TASK), _cli("idle"))
        await asyncio.sleep(SETTLE + 0.15)
        waiter.cancel()
        return now, during

    now, during = asyncio.run(go())

    assert now is False and during == [], "the turn was cut off"
    assert done == [False], "the switch was never made"
    assert any("takes effect when the turn" in (m.get("data") or {}).get("message", "")
               for m in sent), "the user was not told why it waits"


def test_one_typed_just_after_a_turn_of_ours_is_not_held_up(monkeypatch):
    """Our turn's "idle" is on its way: a moment tells it apart from a turn
    of the CLI's own."""
    br, state, _sent = _bridge()
    done = _reconnects(monkeypatch, br, state)
    br._set_cli_state("running")

    async def go():
        later = asyncio.get_running_loop().call_later(
            0.05, lambda: br._set_cli_state("idle"))
        now = await br._reconnect_or_defer("model → claude-x")
        later.cancel()
        return now

    assert asyncio.run(go()) is True
    assert done == [False]


def test_a_turn_begun_while_the_switch_is_announced_is_not_cut_off(monkeypatch):
    """The announcement awaits a broadcast, in which the CLI's word can
    arrive: the switch asks again before it reconnects."""
    br, state, _sent = _bridge()
    done = _reconnects(monkeypatch, br, state)
    br._deferred_reconnect = "model → claude-x"

    async def bcast(msg):
        if "Applying" in (msg.get("data") or {}).get("message", ""):
            await br._route(_cli("running"))
    monkeypatch.setattr(br, "broadcast", bcast)

    assert asyncio.run(br._flush_deferred_reconnect()) is False
    assert done == [] and br._deferred_reconnect is not None


def test_the_guard_holds_under_a_turn_the_cli_started(monkeypatch):
    br, state, _sent = _bridge()
    done = _reconnects(monkeypatch, br, state)
    br._deferred_reconnect = "effort → high"
    br._set_cli_state("running")

    assert asyncio.run(br._flush_deferred_reconnect()) is False
    assert done == []


# --------------------------------------------------------------------------
# What the CLI's word does not mean
# --------------------------------------------------------------------------

def test_a_notification_that_starts_no_turn_holds_nothing_up():
    """One the CLI does not run -- it says nothing -- costs a queued prompt
    the settle, no more."""
    br, state, _sent = _bridge("b1")

    async def go():
        waiter = await _queued_during_a_turn(br, state)
        await asyncio.sleep(SETTLE / 2)
        await _send(br, _updated("b1", "stopped"), _notified("b1"))
        return await asyncio.wait_for(waiter, 2 * SETTLE + 1)

    assert asyncio.run(go()) == "my question"
    assert not state.busy


def test_a_turn_that_shows_nothing_for_long_is_not_let_go():
    """A compaction, a long think, retries: as long as the CLI says it is
    running, it is."""
    br, state, _sent = _bridge("b1")

    async def go():
        await _task_ends(br, "b1")
        await asyncio.sleep(0.5)
        return state.busy

    assert asyncio.run(go())


def test_idle_without_a_result_ends_the_turn():
    br, state, _sent = _bridge("b1")

    async def go():
        await _task_ends(br, "b1")
        await _send(br, _cli("idle"))

    asyncio.run(go())

    assert not state.busy and br._ghost_settled.is_set()


def test_an_init_with_the_cli_idle_begins_nothing():
    br, state, _sent = _bridge()

    asyncio.run(_send(br, _init()))

    assert not state.busy


def test_its_word_is_kept_when_it_comes_into_our_turn():
    """The "idle" that comes with one of our results goes to the turn's queue,
    which stops being read at the result."""
    br, _state, _sent = _bridge()

    async def go():
        br.turn_active.set()
        await _send(br, _cli("running"), _init(), _output())
        during = (br._cli_state, br._cli_quiet.is_set())
        await _send(br, _result(), _cli("idle"))
        br.turn_active.clear()
        return during

    during = asyncio.run(go())

    assert during == ("running", False), f"the turn's 'running' was not noted: {during}"
    assert br._cli_state == "idle" and br._cli_quiet.is_set()


def test_a_stale_word_read_late_by_a_turn_does_not_count():
    """A turn reads its queue after the dispatcher noted what came later."""
    br, _state, _sent = _bridge()

    async def go():
        br.turn_active.set()
        await _send(br, _cli("running"), _cli("idle"))
        await br._handle_system_message(_cli("running"), during_turn=True)

    asyncio.run(go())

    assert br._cli_state == "idle"


# --------------------------------------------------------------------------
# The bg-done bell
# --------------------------------------------------------------------------

def test_bg_done_rings_once_the_cli_has_dealt_with_the_task():
    br, state, sent = _bridge("b1")

    async def go():
        await _task_ends(br, "b1")
        await asyncio.sleep(0.4)                  # past the old grace
        rung_early = _bells(sent)
        await _send(br, _output(), _result(TASK))
        rung_at_result = _bells(sent)
        await _send(br, _cli("idle"))
        return rung_early, rung_at_result

    rung_early, rung_at_result = asyncio.run(go())

    assert rung_early == [], "it rang mid-work, before the model had answered"
    assert rung_at_result == [], "it rang before the CLI was done"
    assert _bells(sent) == ["bg-done"]


def test_not_when_a_prompt_waits_to_go():
    """The session is about to work again, not waiting for the user."""
    br, state, sent = _bridge("b1")

    async def go():
        await _task_ends(br, "b1")
        state.queued_prompts.append("next thing")
        await _send(br, _output(), _result(TASK), _cli("idle"))

    asyncio.run(go())

    assert _bells(sent) == []


def test_but_when_the_one_waiting_is_being_edited():
    """It goes when the user has finished editing it: until then the session
    waits for the user, and the bell is the user's to hear."""
    br, state, sent = _bridge("b1")

    async def go():
        await _task_ends(br, "b1")
        state.queued_prompts.append("next th")
        state.queue_editing_index = 0
        await _send(br, _output(), _result(TASK), _cli("idle"))

    asyncio.run(go())

    assert _bells(sent) == ["bg-done"]


def test_not_when_the_turn_left_more_work_running():
    br, state, sent = _bridge("b1")

    async def go():
        await _task_ends(br, "b1")
        register_bg_task(state, "b2", "local_bash", "next", tool_use_id="tu-b2")
        await _send(br, _output(), _result(TASK), _cli("idle"))

    asyncio.run(go())

    assert _bells(sent) == []


def test_not_when_the_turn_was_interrupted(monkeypatch):
    """Neither the turn's bell nor the task's: the task's end is withdrawn
    by the turn the CLI began for it, however long after its grace the test
    looks."""
    clock = a_bridge_clock(monkeypatch)
    br, state, sent = _bridge("b1")

    async def go():
        await _task_ends(br, "b1")
        await _send(br, _output(),
                    _result(TASK, "error_during_execution", "aborted_streaming"),
                    _cli("idle"))
        await clock.move(4 * sdk_bridge.BG_DONE_BELL_GRACE)

    asyncio.run(go())

    assert _bells(sent) == []


def test_nor_for_a_task_that_ended_while_the_session_worked():
    br, state, sent = _bridge("b1")

    async def go():
        await _send(br, _cli("running"), _init(), _output())
        await _send(br, _updated("b1"), _notified("b1"))
        await _send(br, _result(), _cli("idle"))

    asyncio.run(go())

    assert _bells(sent) == []


def test_nor_for_a_turn_no_task_started():
    """A peer's message, a resumed turn."""
    br, _state, sent = _bridge()

    asyncio.run(_send(br, _cli("running"), _init(), _output(), _result(), _cli("idle")))

    assert _bells(sent) == []


# --------------------------------------------------------------------------
# A "running" no turn comes of
# --------------------------------------------------------------------------

UNSEEN = 0.5      # past SETTLE, so a prompt still held after it is held by this


@pytest.fixture
def quick_watch(monkeypatch):
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_UNSEEN_S", UNSEEN)
    monkeypatch.setattr(sdk_bridge, "CLI_RUNNING_POLL_S", 0.01)


def test_a_running_no_turn_comes_of_is_taken_for_idle(quick_watch, caplog):
    """A turn ends and the CLI says "running" still, with no ``init`` and no
    "idle" after it: a CLI that will not say "idle", on a path the
    measurements did not reach.  What it holds back must not wait for good."""
    br, state, sent = _bridge()

    async def go():
        await br._begin_ghost_turn_if_needed()
        await _send(br, _cli("running"))
        state.queued_prompts.append("my question")
        waiter = asyncio.create_task(br._await_next_prompt())
        await asyncio.sleep(0.02)
        await _send(br, _output(), _result())
        await asyncio.sleep(SETTLE + 0.1)
        assert not waiter.done(), "sent while the CLI said it was running"
        return await asyncio.wait_for(waiter, 3)

    with caplog.at_level("WARNING"):
        assert asyncio.run(go()) == "my question"
    assert br._cli_state == "idle"
    assert "taken as idle" in caplog.text


def test_but_a_turn_the_cli_runs_is_not(quick_watch):
    """Its turn shows nothing for seconds, up to 82 measured: still a turn."""
    br, state, sent = _bridge()

    async def go():
        await _send(br, _cli("running"), _init())
        await asyncio.sleep(UNSEEN * 3)

    asyncio.run(go())

    assert state.busy and br._cli_state == "running"


def test_nor_one_that_showed_before_its_init_was_seen(quick_watch):
    """Its init missed -- gone into a turn of ours, say -- it shows from its
    output: the ghost turn alone says it is a turn."""
    br, state, sent = _bridge()

    async def go():
        await _send(br, _cli("running"), _output("working on it"))
        await asyncio.sleep(UNSEEN * 3)

    asyncio.run(go())

    assert state.busy and br._cli_state == "running"


# --------------------------------------------------------------------------
# Nor does a recycle cut one off
# --------------------------------------------------------------------------

GIB = 1024 ** 3


def _recyclable():
    """A bridge whose CLI has leaked past its limit, between turns."""
    cfg = parse_args(["--cli-recycle-at", "8"])
    state = init_state_from_config(cfg)
    state.cli_mem_baseline = 1 * GIB
    sent: list[dict] = []

    async def bcast(msg: dict) -> None:
        sent.append(msg)

    br = SDKBridge(config=cfg, state=state, broadcaster=bcast)
    br._set_cli_state("idle")
    br.client = object()
    reconnects: list[int] = []

    async def reconnect():
        reconnects.append(1)

    async def measure():
        state.cli_mem = 99 * GIB
        return 99 * GIB

    br.reconnect = reconnect
    br._measure_cli_memory = measure
    return br, state, sent, reconnects


def _said(sent) -> str:
    return " | ".join((m.get("data") or {}).get("message", "")
                      for m in sent if m.get("type") == "system_msg")


def test_a_recycle_waits_for_a_turn_the_cli_goes_on_to():
    """Our result, and the CLI straight on to a peer's message: "running",
    no "idle".  Forced or not, the recycle is not made under it."""
    br, state, sent, reconnects = _recyclable()

    async def go():
        br._set_cli_state("running")
        return (await br._maybe_recycle_cli(),
                await br._maybe_recycle_cli(force=True))

    assert asyncio.run(go()) == (False, False)
    assert reconnects == []
    assert "the CLI is in a turn of its own" in _said(sent)


def test_but_is_made_once_the_cli_says_it_is_idle():
    br, state, sent, reconnects = _recyclable()

    async def go():
        br._set_cli_state("running")
        recycling = asyncio.create_task(br._maybe_recycle_cli())
        await asyncio.sleep(0.02)
        await _send(br, _cli("idle"))
        return await recycling

    assert asyncio.run(go()) is True
    assert reconnects == [1]


def test_nor_under_one_that_begins_while_it_is_announced():
    br, state, sent, reconnects = _recyclable()

    async def bcast(msg: dict) -> None:
        sent.append(msg)
        if "Recycling" in (msg.get("data") or {}).get("message", ""):
            br._set_cli_state("running")
    br.broadcast = bcast

    assert asyncio.run(br._maybe_recycle_cli()) is False
    assert reconnects == []
    assert "The recycle waits" in _said(sent)


# --------------------------------------------------------------------------
# A turn of ours, in the instant after a task's end
# --------------------------------------------------------------------------

def _answering_client(br, queried):
    """A CLI that answers every prompt with a result, noting when it got it."""
    class Client:
        async def query(self, prompt):
            queried.append(time.monotonic())
            br.turn_msg_queue.put_nowait(_result())

        async def interrupt(self):  # pragma: no cover
            pass
    return Client()


def test_a_turn_of_ours_waits_out_the_instant_after_a_tasks_end(monkeypatch):
    """The CLI says "running" 20-80 ms after a task ends: a prompt typed in
    between, while all looks idle, must not go in first and be folded into
    the task's turn."""
    clock = a_bridge_clock(monkeypatch)
    br, state, sent = _bridge("b1")
    queried: list[float] = []
    br.client = _answering_client(br, queried)

    async def go():
        await _send(br, _updated("b1"), _notified("b1"))
        turn = asyncio.create_task(br.run_turn("typed meanwhile"))
        await clock.move(0.05)
        await _send(br, _cli("running"), _init(), _output(), _result(TASK), _cli("idle"))
        tasks_turn_ended = time.monotonic()
        await clock.move(SETTLE + 0.1)               # the settle after it
        assert turn.done(), "the turn waited past the settle after the task's"
        turn.result()
        return tasks_turn_ended

    tasks_turn_ended = asyncio.run(go())

    assert queried and queried[0] >= tasks_turn_ended, "sent into the task's turn"


# --------------------------------------------------------------------------
# ... or while it makes ready to send
# --------------------------------------------------------------------------

def _client_noting(br, what, noted):
    """A CLI that answers every prompt with a result, noting *what*() --
    the bridge's view of the CLI -- as the prompt reaches it."""
    class Client:
        async def query(self, prompt):
            noted.append(what())
            br.turn_msg_queue.put_nowait(_result())

        async def interrupt(self):  # pragma: no cover
            pass
    return Client()


async def _a_peers_turn_begins(br, _task_id):
    """The CLI begins a turn of its own for a peer's message: no task ends,
    so no settle holds anything; only the CLI's word and its init say so."""
    await _send(br, _cli("running"), _init())


@pytest.mark.parametrize("begins, origin", [
    (_task_ends, TASK),
    (_a_peers_turn_begins, {"kind": "peer"}),
], ids=["a task's end", "a peer's message"])
def test_a_turn_the_cli_begins_while_ours_makes_ready_is_waited_for(begins, origin):
    """The CLI is free when the turn asks, and then the turn awaits more
    before it sends: here the thread hop that drops a /move's record.  The
    CLI begins a turn of its own meanwhile; the prompt waits for that turn's
    end instead of being folded into it."""
    br, state, _sent = _bridge("b1")
    sent_into: list[bool] = []
    br.client = _client_noting(br, br._cli_working, sent_into)

    async def go():
        began = asyncio.Event()

        async def made_ready():
            if not began.is_set():
                await begins(br, "b1")
                began.set()
        br._note_worked_in = made_ready
        turn = asyncio.create_task(br.run_turn("typed meanwhile"))
        await began.wait()
        during = list(sent_into)
        await _send(br, _output(), _result(origin), _cli("idle"))
        await asyncio.wait_for(turn, HANG_S)
        return during

    during = asyncio.run(go())

    assert during == [], "the prompt went into the turn the CLI began"
    assert sent_into == [False]


def test_an_interrupt_still_winding_down_as_ours_makes_ready_is_waited_out():
    """An interrupt whose terminating result has yet to come when the turn
    is ready to send: that result belongs to the stream interrupted, and
    the prompt waits for it rather than have its turn end on it."""
    br, state, _sent = _bridge()
    queried: list[bool] = []
    br.client = _client_noting(br, br._interrupt_settled.is_set, queried)

    async def go():
        winding_down = asyncio.Event()

        async def made_ready():
            if not winding_down.is_set():
                br._interrupt_settled.clear()
                winding_down.set()
        br._note_worked_in = made_ready
        turn = asyncio.create_task(br.run_turn("typed meanwhile"))
        await winding_down.wait()
        during = list(queried)
        await _send(br, _result(subtype="error_during_execution"))
        await asyncio.wait_for(turn, HANG_S)
        return during

    during = asyncio.run(go())

    assert during == [], "the prompt went before the interrupt's result"
    assert queried == [True]


def test_a_tasks_end_handed_on_as_ours_makes_ready_is_waited_out():
    """What came after the last turn's result is handed to the between-turns
    path by the last await before the send.  A task's end among it starts a
    turn of the CLI's, which it says only 20-80 ms later: the settle after
    it is waited out before the prompt goes."""
    br, state, _sent = _bridge("b1")
    settle_left: list[float] = []
    br.client = _client_noting(br, br._settle_left, settle_left)
    br._after_result = [_updated("b1"), _notified("b1")]

    asyncio.run(asyncio.wait_for(br.run_turn("typed meanwhile"), HANG_S))

    assert "b1" not in state.background_tasks
    assert len(settle_left) == 1 and settle_left[0] <= 0, \
        "sent in the instant after the task's end"


def test_nor_while_it_is_shown_starting():
    """The turn's start and the status that says it is working are sent to
    the tabs after the prompt: each is an await, and between the asking and
    the send a turn the CLI began in one would take the prompt."""
    br, state, sent = _bridge("b1")
    sent_into: list[bool] = []
    br.client = _client_noting(br, br._cli_working, sent_into)

    async def bcast(msg: dict) -> None:
        sent.append(msg)
        if msg.get("type") in ("turn_start", "status_update") and not sent_into:
            await _task_ends(br, "b1")
    br.broadcast = bcast

    asyncio.run(asyncio.wait_for(br.run_turn("typed meanwhile"), HANG_S))

    assert sent_into == [False], "the prompt went into the turn the CLI began"
    assert {"turn_start", "status_update"} <= {m.get("type") for m in sent}


def test_a_tasks_end_routed_while_what_waits_is_handed_on_is_seen():
    """A task's end the dispatcher routes while the turn's flush of what
    came after the last result is under way joins that flush, and is
    handled before the turn asks whether the CLI is free: held until the
    flush ended, the asking could not see it, and the prompt would go in
    the instant after it."""
    br, state, _sent = _bridge("b1")
    still_running: list[bool] = []
    br.client = _client_noting(br, lambda: "b1" in state.background_tasks,
                               still_running)
    marker = object()
    br._after_result = [marker]
    handle = br._handle_async_message

    async def handing_on(msg):
        if msg is not marker:
            return await handle(msg)
        # The task ends while this is handed on: the dispatcher routes it.
        asyncio.create_task(_send(br, _updated("b1"), _notified("b1"), gap=0))
        for _ in range(10):
            await asyncio.sleep(0)
    br._handle_async_message = handing_on

    asyncio.run(asyncio.wait_for(br.run_turn("typed meanwhile"), HANG_S))

    assert still_running == [False], "sent with the task's end still unhandled"


def test_a_turn_making_ready_as_the_bridge_stops_goes_no_further():
    """The settle's "the bridge is stopping" ends the making ready: the turn
    does not go on to wait out a turn of the CLI's -- for up to 30 minutes
    -- and then send its prompt to a CLI being torn down."""
    br, state, _sent = _bridge()
    sent_into: list[bool] = []
    br.client = _client_noting(br, br._cli_working, sent_into)
    # A settle to wait out, by the turn's own count -- not the clock's,
    # which a starved run lets lapse before the turn has begun.
    settles = iter([0.01])
    br._settle_left = lambda: next(settles, 0.0)

    async def go():
        br.stop_event.set()                       # the bridge stops meanwhile
        br._set_cli_state("running")              # a turn it would wait out
        return await asyncio.wait_for(br.run_turn("typed meanwhile"), HANG_S)

    assert asyncio.run(go()) is None
    assert sent_into == []


def test_nor_one_the_bridge_stops_under_after_its_waits():
    br, state, _sent = _bridge()
    sent_into: list[bool] = []
    br.client = _client_noting(br, br._cli_working, sent_into)

    async def made_ready():
        br.stop_event.set()
    br._note_worked_in = made_ready

    assert asyncio.run(asyncio.wait_for(br.run_turn("typed meanwhile"), HANG_S)) is None
    assert sent_into == [], "sent to a CLI being torn down"


# --------------------------------------------------------------------------
# A CLI that does not say
# --------------------------------------------------------------------------

def _warnings(sent):
    return [(m.get("data") or {}).get("message", "") for m in sent
            if m.get("type") == "system_msg" and m.get("subtype") == "warning"]


def test_a_cli_that_says_nothing_of_its_state_is_named_once():
    """A build without the state events: nothing can hold a prompt back from
    its own turns, and the user should know why one goes unanswered."""
    br, state, sent = _bridge()
    br._set_cli_state(None)
    br.client = _answering_client(br, [])

    async def go():
        await br.run_turn("first")
        await br.run_turn("second")

    asyncio.run(go())

    said = [w for w in _warnings(sent) if "does not say when it is working" in w]
    assert len(said) == 1, _warnings(sent)


def test_but_one_that_does_is_not():
    br, state, sent = _bridge()
    br._set_cli_state(None)

    class Client:
        async def query(self, prompt):
            await br._route(_cli("running"))
            br.turn_msg_queue.put_nowait(_result())

        async def interrupt(self):  # pragma: no cover
            pass
    br.client = Client()

    asyncio.run(br.run_turn("first"))

    assert not [w for w in _warnings(sent) if "does not say" in w]
