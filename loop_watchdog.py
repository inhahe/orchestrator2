"""Says in the log when the hub's event loop stops answering, and where it is.

Every session and every tab the hub serves is handled on one asyncio loop, so
one callback that runs for seconds stops all of them, and nothing else says
so: the log just goes quiet.

A heartbeat callback on the loop notes the time every ``beat`` seconds; a
daemon thread checks it.  When the loop has been silent for ``stall``
seconds, the thread logs the loop thread's stack as it is at that moment,
once per stall, and how long the stall lasted once the loop answers again.
The thread needs the GIL to look, so a stall inside one C call that holds
it (``json.dumps`` of a huge message) is seen only as the call returns, and
the stack is then its caller's.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
import traceback

log = logging.getLogger("orchestrator2.watchdog")

BEAT_S = 0.25
STALL_S = 1.0
# The innermost frames are where the time goes; the rest is the loop's own.
STACK_FRAMES = 20


class LoopWatchdog:
    """Watches *loop*, which must be the running loop of the thread that
    calls :meth:`start`.  *beat*: how often the loop notes the time, and the
    thread looks.  *stall*: how long the loop may be silent before it is
    reported."""

    def __init__(self, loop: asyncio.AbstractEventLoop, *,
                 beat: float = BEAT_S, stall: float = STALL_S) -> None:
        self.loop = loop
        self.beat = beat
        self.stall = stall
        self._last = time.monotonic()
        self._stall_from: float | None = None
        self._stop = threading.Event()
        self._loop_thread = 0
        self._handle: asyncio.TimerHandle | None = None
        self.thread = threading.Thread(target=self._watch, name="loop-watchdog",
                                       daemon=True)

    def start(self) -> None:
        self._loop_thread = threading.get_ident()
        self._beat()
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._handle is not None:
            self._handle.cancel()

    def _beat(self) -> None:
        self._last = time.monotonic()
        if not self._stop.is_set():
            self._handle = self.loop.call_later(self.beat, self._beat)

    def _watch(self) -> None:
        while not self._stop.wait(self.beat):
            if self.loop.is_closed():
                return
            if not self.loop.is_running():
                # Stopped, not blocked: no beats are due, and its silence
                # starts again when it runs again.
                self._last = time.monotonic()
                self._stall_from = None
                continue
            last = self._last
            silent = time.monotonic() - last
            if silent < self.stall:
                if self._stall_from is not None:
                    log.warning("event loop answering again after %.1f s",
                                last - self._stall_from)
                    self._stall_from = None
                continue
            if self._stall_from is None:
                self._stall_from = last
                log.warning("event loop blocked for %.1f s so far, in:\n%s",
                            silent, self._stack())

    def _stack(self) -> str:
        frame = sys._current_frames().get(self._loop_thread)
        if frame is None:
            return "  (its thread has no Python frame)"
        return "".join(traceback.format_stack(frame)[-STACK_FRAMES:]).rstrip()
