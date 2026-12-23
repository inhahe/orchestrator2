"""hubkit.a_bridge_clock: sdk_bridge's clock, which only the test moves.

The tests that hold a window of the bridge's not yet lapsed stand on it
(design.md §10, "The bridge's clock, too"), so what it promises is pinned
here: a wait of the bridge's ends when the clock is moved past it and not
before, in the order they are due; wait_for awaits in the caller's own task
and keeps a cancel of the caller's a cancel; a thread hop comes back before
the clock goes on; a move ends what the bridge's own float arithmetic puts
a hair past it, and calls a wait that never passes the clock a spin; and
nothing but sdk_bridge reads it.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sdk_bridge                                     # noqa: E402
from hubkit import BridgeClock, HANG_S, a_bridge_clock  # noqa: E402


def test_a_sleep_ends_when_the_clock_is_moved_past_it_and_not_before(monkeypatch):
    clock = a_bridge_clock(monkeypatch)

    async def go():
        slept = asyncio.ensure_future(sdk_bridge.asyncio.sleep(1.0))
        await clock.move(0.999)
        early = slept.done()
        await clock.move(0.001)
        return early, slept.done()

    assert asyncio.run(go()) == (False, True)


def test_waits_end_in_the_order_they_are_due_the_clock_reading_each(monkeypatch):
    """And one begun by a wait that ended, due within the move, ends in it."""
    clock = a_bridge_clock(monkeypatch)
    start = clock.now
    ended: list[tuple[str, float]] = []

    async def sleeper(name, *delays):
        for d in delays:
            await sdk_bridge.asyncio.sleep(d)
            ended.append((name, sdk_bridge.time.monotonic() - start))

    async def go():
        tasks = [asyncio.ensure_future(sleeper("a", 0.3)),
                 asyncio.ensure_future(sleeper("b", 0.1, 0.1)),
                 asyncio.ensure_future(sleeper("c", 0.5))]
        await clock.move(0.4)
        for t in tasks:
            t.cancel()

    asyncio.run(go())
    assert [n for n, _ in ended] == ["b", "b", "a"]
    assert [round(t, 6) for _, t in ended] == [0.1, 0.2, 0.3]


def test_wait_for_gives_the_result_or_times_out_on_the_clock(monkeypatch):
    clock = a_bridge_clock(monkeypatch)

    async def go():
        ev = asyncio.Event()
        answered = asyncio.ensure_future(sdk_bridge.asyncio.wait_for(ev.wait(), 1.0))
        await clock.move(0.5)
        ev.set()
        got = await asyncio.wait_for(answered, HANG_S)

        timed = asyncio.ensure_future(
            sdk_bridge.asyncio.wait_for(asyncio.Event().wait(), 1.0))
        await clock.move(0.999)
        early = timed.done()
        await clock.move(0.001)
        assert timed.done(), "not timed out by the move past its timeout"
        with pytest.raises(asyncio.TimeoutError):
            timed.result()
        return got, early

    assert asyncio.run(go()) == (True, False)


def test_wait_for_awaits_in_the_callers_own_task(monkeypatch):
    """As asyncio's does since 3.12: the SDK opens its task group in
    whichever task calls connect(), which the bridge waits for so."""
    a_bridge_clock(monkeypatch)

    async def whose():
        return asyncio.current_task()

    async def go():
        return await sdk_bridge.asyncio.wait_for(whose(), 1.0), asyncio.current_task()

    inner, outer = asyncio.run(go())
    assert inner is outer


def test_a_cancel_of_the_callers_own_stays_a_cancel(monkeypatch):
    """Through the timeout too: the caller cancelled as its wait times out
    is cancelled, not told of a timeout it would carry on after."""
    clock = a_bridge_clock(monkeypatch)

    async def go():
        waiting = asyncio.ensure_future(
            sdk_bridge.asyncio.wait_for(asyncio.Event().wait(), 1.0))
        await clock.move(0.5)
        waiting.cancel()
        await clock.move(1.0)
        with pytest.raises(asyncio.CancelledError):
            await waiting

        unwinding = asyncio.Event()

        async def slow_to_stop():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                unwinding.set()
                await asyncio.sleep(HANG_S)     # its clean-up, on the real clock
                raise

        both = asyncio.ensure_future(sdk_bridge.asyncio.wait_for(slow_to_stop(), 1.0))
        await clock.move(1.0)                   # the timeout's cancel
        await asyncio.wait_for(unwinding.wait(), HANG_S)
        both.cancel()                           # the caller's, as it unwinds
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(both, HANG_S)

    asyncio.run(go())


def test_wait_times_out_on_the_clock_and_leaves_what_runs_running(monkeypatch):
    clock = a_bridge_clock(monkeypatch)

    async def go():
        never = asyncio.ensure_future(asyncio.Event().wait())
        waited = asyncio.ensure_future(sdk_bridge.asyncio.wait({never}, timeout=1.0))
        await clock.move(0.999)
        early = waited.done()
        await clock.move(0.001)
        assert waited.done(), "not timed out by the move past its timeout"
        done, pending = waited.result()
        left = not never.done()
        never.cancel()
        return early, done, pending == {never}, left

    early, done, pending, left = asyncio.run(go())
    assert (early, done, pending, left) == (False, set(), True, True)


def test_a_wait_not_on_the_clock_refuses(monkeypatch):
    """Rather than measure a window on the real clock again."""
    a_bridge_clock(monkeypatch)
    with pytest.raises(NotImplementedError, match="not on the bridge's clock"):
        sdk_bridge.asyncio.timeout(1.0)


def test_a_thread_hop_comes_back_before_the_clock_goes_on(monkeypatch):
    """A woken wait that hops to a thread waits again at the clock's
    reading as it was: measured from the clock moved on, its next wait
    would end only a move later."""
    clock = a_bridge_clock(monkeypatch)
    start = clock.now
    ended = []

    async def hopper():
        await sdk_bridge.asyncio.sleep(0.5)
        await sdk_bridge.asyncio.to_thread(time.sleep, 0.05)
        await sdk_bridge.asyncio.sleep(0.5)
        ended.append(sdk_bridge.time.monotonic() - start)

    async def go():
        task = asyncio.ensure_future(hopper())
        await clock.move(1.0)
        return task.done()

    assert asyncio.run(go()), "its wait after the thread was measured from the moved clock"
    assert [round(t, 6) for t in ended] == [1.0]


def test_a_wait_cut_short_by_the_float_arithmetic_still_ends(monkeypatch):
    """The bridge sleeps out "the window less what passed", computed on the
    clock's floats: at 1e9 that can come to an ulp short, the next sleep an
    ulp long.  The move that reaches the window ends it, in one move."""
    clock = a_bridge_clock(monkeypatch)
    window = 0.3

    async def quiet_since(last):
        while (left := window - (sdk_bridge.time.monotonic() - last)) > 0:
            await sdk_bridge.asyncio.sleep(left)

    async def go():
        await clock.move(0.05)
        waiter = asyncio.ensure_future(quiet_since(clock.now))
        await clock.move(window)
        return waiter.done()

    assert asyncio.run(go()), "the window's wait outlasted the move that reached it"


def test_a_wait_that_never_passes_the_clock_fails_rather_than_hangs(monkeypatch):
    clock = a_bridge_clock(monkeypatch)
    monkeypatch.setattr(BridgeClock, "MAX_SPINS", 1000)
    monkeypatch.setattr(BridgeClock, "YIELDS", 1)

    async def spinner():
        while True:
            await sdk_bridge.asyncio.sleep(1e-12)

    async def go():
        task = asyncio.ensure_future(spinner())
        try:
            with pytest.raises(AssertionError, match="never passes the clock"):
                await clock.move(1.0)
        finally:
            task.cancel()

    asyncio.run(go())


def test_a_long_move_over_a_fine_poll_is_no_spin(monkeypatch):
    """Each of its waits passes the clock, however many there are."""
    clock = a_bridge_clock(monkeypatch)
    monkeypatch.setattr(BridgeClock, "MAX_SPINS", 10)
    monkeypatch.setattr(BridgeClock, "YIELDS", 1)
    polls = []

    async def poller():
        while True:
            await sdk_bridge.asyncio.sleep(0.01)
            polls.append(1)

    async def go():
        task = asyncio.ensure_future(poller())
        try:
            await clock.move(5.0)
        finally:
            task.cancel()

    asyncio.run(go())
    assert len(polls) >= 499


def test_only_the_bridge_reads_it(monkeypatch):
    """asyncio's loop, the test's own sleeps and the time module keep the
    real clock: made up for every module, a sleep stood still never ends.
    And the rest of asyncio is asyncio's, as it is when asked for."""
    a_bridge_clock(monkeypatch)

    async def go():
        began = time.monotonic()
        await asyncio.sleep(0.01)
        return time.monotonic() - began

    assert asyncio.run(go()) >= 0.005
    assert sdk_bridge.time.monotonic() == 1e9
    assert asyncio.sleep is not sdk_bridge.asyncio.sleep
    marker = object()
    monkeypatch.setattr(asyncio, "create_task", marker)
    assert sdk_bridge.asyncio.create_task is marker
