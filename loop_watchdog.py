"""Says in the log when the hub's event loop stops answering, and where it is.

Every session and every tab the hub serves is handled on one asyncio loop, so
one callback that runs for seconds stops all of them, and nothing else says
so: the log just goes quiet.

A heartbeat callback on the loop notes the time every ``beat`` seconds and
hands each beat to a daemon thread, which looks every ``beat`` seconds too.
When the loop has been silent for ``stall`` seconds, the thread logs the loop
thread's stack as it is at that moment, once per stall, and how long the
stall lasted once the loop answers again.  The thread may not catch a stall
-- it is not given the CPU (the hub shares the machine), or the stall ends
before the first look past its ``stall`` seconds -- and the beat that ends
the stall still tells it: it then logs the stall's length without a stack.  The thread needs the
GIL to look, so a stall inside one C call that holds it (``json.dumps`` of a
huge message) is seen only as the call returns, and the stack is then its
caller's.

A loop that is not running is not stuck: the thread, finding it stopped,
counts its silence from then on.  A stop the thread did not look during is
taken for a stall once the loop runs again; the hub's loop is not stopped
while it is watched.
"""

from __future__ import annotations

import asyncio
import collections
import logging
import sys
import threading
import time
import traceback
from collections.abc import Callable

log = logging.getLogger("orchestrator2.watchdog")

BEAT_S = 0.25
STALL_S = 1.0
# The innermost frames are where the time goes; the rest is the loop's own.
STACK_FRAMES = 20
# Beats the thread has not yet taken; past this many the oldest go, which
# only a thread kept from the CPU for minutes would see.
BACKLOG = 1000


class LoopWatchdog:
    """Watches *loop*, which must be the running loop of the thread that
    calls :meth:`start`.  *beat*: how often the loop notes the time, and the
    thread looks.  *stall*: how long the loop may be silent before it is
    reported.  *clock*: what both read the time from, in seconds."""

    def __init__(self, loop: asyncio.AbstractEventLoop, *,
                 beat: float = BEAT_S, stall: float = STALL_S,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.loop = loop
        self.beat = beat
        self.stall = stall
        self._clock = clock
        # The loop thread's: when it last beat.
        self._last = 0.0
        # Each beat as (the beat before, this one), for the watchdog thread.
        self._beats: collections.deque[tuple[float, float]] = \
            collections.deque(maxlen=BACKLOG)
        # The watchdog thread's: when the loop's present silence began, as
        # far as it knows, and whether it has reported that silence.
        self._since = 0.0
        self._reported = False
        self._stop = threading.Event()
        self._loop_thread = 0
        self._handle: asyncio.TimerHandle | None = None
        self.thread = threading.Thread(target=self._watch, name="loop-watchdog",
                                       daemon=True)

    def start(self) -> None:
        self._loop_thread = threading.get_ident()
        self._last = self._since = self._clock()
        self._beat()
        self.thread.start()

    def stop(self) -> None:
        """Stop watching.  Called on the running loop, as the hub calls it,
        it is a beat too, so a stall that ends there is still said.  From
        another thread it leaves the beat's timer alone, which asyncio lets
        only the loop's own thread touch: the next beat sees the stop and is
        the last."""
        if threading.get_ident() == self._loop_thread:
            if self._handle is not None:
                self._handle.cancel()
            if self.loop.is_running():
                self._beat(again=False)
        self._stop.set()

    def _beat(self, again: bool = True) -> None:
        """Hand the thread a beat; with *again*, unless the watch is stopped,
        the next is due a beat later."""
        now = self._clock()
        self._beats.append((self._last, now))
        self._last = now
        if again and not self._stop.is_set():
            self._handle = self.loop.call_later(self.beat, self._beat)

    def _watch(self) -> None:
        while not self._stop.wait(self.beat):
            if not self._look():
                return
        self._take_beats()

    def _look(self) -> bool:
        """Look at the loop once; False once it is closed."""
        # In this order: a loop seen stopped has handed over every beat it
        # made before it stopped, and a beat that comes after the time is
        # read is no part of the silence counted to that time.
        running = self.loop.is_running()
        now = self._clock()
        self._take_beats()
        if not running:
            # Stopped, not blocked: no beats are due, and its silence
            # starts again when it runs again.
            self._since = now
            self._reported = False
            return not self.loop.is_closed()
        silent = now - self._since
        if silent >= self.stall and not self._reported:
            self._reported = True
            log.warning("event loop blocked for %.1f s so far, in:\n%s",
                        silent, self._stack())
        return True

    def _take_beats(self) -> None:
        """Say what the beats since the last look tell: that the stall
        reported is over, or that one came and went uncaught."""
        while self._beats:
            began, ended = self._beats.popleft()
            # Silence from before the loop was seen stopped is no stall.
            began = max(began, self._since)
            if self._reported:
                self._reported = False
                log.warning("event loop answering again after %.1f s",
                            ended - began)
            elif ended - began >= self.stall:
                log.warning("event loop was blocked for %.1f s, over before "
                            "the watchdog caught it: where is not known",
                            ended - began)
            self._since = max(self._since, ended)

    def _stack(self) -> str:
        frame = sys._current_frames().get(self._loop_thread)
        if frame is None:
            return "  (its thread has no Python frame)"
        return "".join(traceback.format_stack(frame)[-STACK_FRAMES:]).rstrip()
