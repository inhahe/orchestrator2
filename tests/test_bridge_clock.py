"""hubkit.a_bridge_clock: sdk_bridge's clock, which only the test moves.

The tests that hold a window of the bridge's not yet lapsed stand on it
(design.md §10, "The bridge's clock, too"), so what it promises is pinned
here: a sleep of the bridge's ends when the clock is moved past it and not
before, in the order they are due; a wait_for times out the same way; a
move ends what the bridge's own float arithmetic puts a hair past it; and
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


def test_sleeps_end_in_the_order_they_are_due_the_clock_reading_each(monkeypatch):
    """And one begun by a sleep that ended, due within the move, ends in it."""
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
        await asyncio.sleep(0)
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

        never = asyncio.Event()
        waited = never.wait()
        timed = asyncio.ensure_future(sdk_bridge.asyncio.wait_for(waited, 1.0))
        await clock.move(0.999)
        early = timed.done()
        await clock.move(0.001)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(timed, HANG_S)
        return got, early

    assert asyncio.run(go()) == (True, False)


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
    monkeypatch.setattr(BridgeClock, "MAX_WAKES", 1000)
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


def test_only_the_bridge_reads_it(monkeypatch):
    """asyncio's loop, the test's own sleeps and the time module keep the
    real clock: made up for every module, a sleep stood still never ends."""
    a_bridge_clock(monkeypatch)

    async def go():
        began = time.monotonic()
        await asyncio.sleep(0.01)
        return time.monotonic() - began

    assert asyncio.run(go()) >= 0.005
    assert sdk_bridge.time.monotonic() == 1e9
    assert asyncio.sleep is not sdk_bridge.asyncio.sleep
