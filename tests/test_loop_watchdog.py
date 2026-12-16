"""The event loop's stalls are said in the log, with where it is stuck.

Found 2026-12-16 only from outside, with a probe polling the hub and py-spy:
the loop stopped for 4.8 s each time a background agent finished, and the
log said nothing.  ``loop_watchdog`` makes such a stall a log line with the
loop thread's stack; ``ws_channel`` names a message large enough to cause
one.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import loop_watchdog  # noqa: E402
import ws_channel  # noqa: E402

BEAT = 0.05
STALL = 0.3


def _watched(body):
    """Run coroutine function *body* on a loop a watchdog watches."""
    async def go():
        dog = loop_watchdog.LoopWatchdog(asyncio.get_running_loop(),
                                         beat=BEAT, stall=STALL)
        dog.start()
        try:
            await body()
        finally:
            dog.stop()
    asyncio.run(go())


def _said(caplog):
    return [r.getMessage() for r in caplog.records
            if r.name == "orchestrator2.watchdog"]


def compress_for_a_long_time():
    """Stands for the callback that holds the loop."""
    time.sleep(STALL * 3)


def test_a_stall_is_logged_with_the_stack_it_is_in(caplog):
    caplog.set_level(logging.WARNING, logger="orchestrator2.watchdog")

    async def body():
        await asyncio.sleep(BEAT * 3)
        compress_for_a_long_time()
        await asyncio.sleep(BEAT * 6)

    _watched(body)
    said = _said(caplog)
    assert len(said) == 2, said
    assert said[0].startswith("event loop blocked for ")
    assert "compress_for_a_long_time" in said[0], "no stack, or the wrong one"
    assert said[1].startswith("event loop answering again after ")
    took = float(said[1].split("after ")[1].split(" s")[0])
    assert STALL * 3 - BEAT <= took <= STALL * 3 + 4 * BEAT


def test_a_loop_that_answers_is_not_reported(caplog):
    caplog.set_level(logging.WARNING, logger="orchestrator2.watchdog")

    async def body():
        for _ in range(10):
            time.sleep(STALL / 3)       # busy, but never for long
            await asyncio.sleep(0)

    _watched(body)
    assert _said(caplog) == []


def test_a_loop_that_is_not_running_is_not_reported(caplog):
    """A loop between two runs is stopped, not stuck; once closed, without
    stop() ever being called, the thread goes."""
    caplog.set_level(logging.WARNING, logger="orchestrator2.watchdog")
    loop = asyncio.new_event_loop()
    dogs = []

    async def start():
        dog = loop_watchdog.LoopWatchdog(loop, beat=BEAT, stall=STALL)
        dog.start()
        dogs.append(dog)

    try:
        loop.run_until_complete(start())
        time.sleep(STALL * 2)
    finally:
        loop.close()
    dogs[0].thread.join(BEAT * 4)
    assert _said(caplog) == []
    assert not dogs[0].thread.is_alive()


def test_a_loop_run_again_after_a_stop_is_not_reported(caplog):
    """Its silence while stopped is no stall: the first look after it runs
    again -- here while its first callback keeps the overdue beat waiting --
    must not count it."""
    caplog.set_level(logging.WARNING, logger="orchestrator2.watchdog")
    loop = asyncio.new_event_loop()
    dogs = []

    async def start():
        dog = loop_watchdog.LoopWatchdog(loop, beat=BEAT, stall=STALL)
        dog.start()
        dogs.append(dog)

    async def busy_start():
        time.sleep(BEAT * 2)
        await asyncio.sleep(BEAT * 3)

    try:
        loop.run_until_complete(start())
        time.sleep(STALL * 2)
        loop.run_until_complete(busy_start())
    finally:
        dogs[0].stop()
        loop.close()
    assert _said(caplog) == []


class _WS:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(data)


def test_a_large_message_is_named_in_the_log(caplog, monkeypatch):
    caplog.set_level(logging.WARNING, logger="orchestrator.ws")
    monkeypatch.setattr(ws_channel, "LARGE_MESSAGE_BYTES", 1000)

    async def go():
        ws = _WS()
        ch = ws_channel.ClientChannel(ws)
        ch.send({"type": "assistant_text", "content": "small"})
        ch.send({"type": "bg_complete", "output": "x" * 5000})
        await ch.drain(1.0)
        ch.close()
        return ws.sent

    sent = asyncio.run(go())
    assert len(sent) == 2
    said = [r.getMessage() for r in caplog.records if r.name == "orchestrator.ws"]
    assert len(said) == 1 and "bg_complete" in said[0], said
