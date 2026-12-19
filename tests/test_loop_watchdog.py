"""The event loop's stalls are said in the log, with where it is stuck.

Found 2026-12-16 only from outside, with a probe polling the hub and py-spy:
the loop stopped for 4.8 s each time a background agent finished, and the
log said nothing.  ``loop_watchdog`` makes such a stall a log line with the
loop thread's stack; ``ws_channel`` names a message large enough to cause
one.

The watchdog goes by a clock each test moves itself (``_Clock``), and a test
waits for what the watchdog's thread does -- says, looks -- rather than for
a length of time: neither a busy machine starving the thread nor one slowing
the loop changes what these tests see.  ``WAIT_S`` bounds those waits; only
a failure waits it out.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import loop_watchdog  # noqa: E402
import ws_channel  # noqa: E402

LOGGER = "orchestrator2.watchdog"
BEAT = 0.05
STALL = 0.3
WAIT_S = 30.0
# A stall the thread did not catch while it lasted, of so many seconds.
UNCAUGHT = ("event loop was blocked for %.1f s, over before the watchdog "
            "caught it: where is not known")


class _Clock:
    """The watchdog's time, which moves only when a test moves it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, s: float) -> None:
        self.now += s


class _Watch(logging.Handler):
    """A watchdog on *loop*, on a ``_Clock`` unless *fake* is false: what it
    says, and its thread's looks, which a test can wait for and hold back."""

    def __init__(self, loop: asyncio.AbstractEventLoop, fake: bool) -> None:
        super().__init__()
        self.clock = _Clock() if fake else None
        extra = {"clock": self.clock} if fake else {}
        self.dog = loop_watchdog.LoopWatchdog(loop, beat=BEAT, stall=STALL,
                                              **extra)
        self.said: list[str] = []
        self.looks = 0
        self._cond = threading.Condition()
        # Where the thread is to wait (hold): None, "look" or "beats".
        self._held: str | None = None
        self._parked = self._skip = False
        look, take = self.dog._look, self.dog._take_beats

        def park(where: str) -> bool:
            """As the thread, with _cond held: wait while held at *where*."""
            if self._held != where:
                return False
            self._parked = True
            self._cond.notify_all()
            self._cond.wait_for(lambda: self._held is None)
            self._parked = False
            return True

        def counted() -> bool:
            with self._cond:
                if park("look") and self._skip:
                    self._skip = False
                    return True
            try:
                return look()
            finally:
                with self._cond:
                    self.looks += 1
                    self._cond.notify_all()

        def taken() -> None:
            take()
            with self._cond:
                park("beats")

        self.dog._look = counted
        self.dog._take_beats = taken
        logging.getLogger(LOGGER).addHandler(self)

    def emit(self, record: logging.LogRecord) -> None:
        # Every watchdog logs to one logger, and its thread alone logs:
        # another's -- a hub's, left by another test -- is not this one's.
        if record.thread != self.dog.thread.ident:
            return
        with self._cond:
            self.said.append(record.getMessage())
            self._cond.notify_all()

    def wait_until(self, done, what: str) -> None:
        with self._cond:
            assert self._cond.wait_for(done, WAIT_S), \
                f"no {what} within {WAIT_S} s; said: {self.said}"

    def wait_looks(self, n: int) -> None:
        """Until the thread has looked *n* times more, the first of which
        may have begun already."""
        with self._cond:
            want = self.looks + n
        self.wait_until(lambda: self.looks >= want, f"{n} looks")

    def hold(self, where: str = "look") -> None:
        """Keep the thread from going on, as a CPU busy with other work
        would: return once it waits before its next look, or with *where*
        "beats", once its next look has taken the beats."""
        with self._cond:
            self._held = where
        self.wait_until(lambda: self._parked, "thread held")

    def release(self, look: bool = True) -> None:
        """Let the thread go on; with *look* false it skips the look it was
        held before."""
        with self._cond:
            self._skip = self._parked and self._held == "look" and not look
            self._held = None
            self._cond.notify_all()


@pytest.fixture
def watch(caplog):
    """Makes a ``_Watch`` on a loop, released and unhooked at the end."""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    made: list[_Watch] = []

    def make(loop: asyncio.AbstractEventLoop, fake: bool = True) -> _Watch:
        made.append(_Watch(loop, fake))
        return made[-1]

    yield make
    for w in made:
        w.release()
        logging.getLogger(LOGGER).removeHandler(w)


def _watched(watch, body, fake: bool = True) -> _Watch:
    """Run coroutine function *body*(w) on a loop watched by ``_Watch`` w,
    stopped when *body* returns; w, once its thread has said its last."""
    made: list[_Watch] = []

    async def go():
        w = watch(asyncio.get_running_loop(), fake)
        made.append(w)
        w.dog.start()
        try:
            await body(w)
        finally:
            w.release()
            w.dog.stop()
    asyncio.run(go())
    made[0].dog.thread.join(WAIT_S)
    assert not made[0].dog.thread.is_alive()
    return made[0]


async def _answer() -> None:
    """Let the loop beat at least once: this sleep's timer falls due after
    the beat's, which is due a beat after the last."""
    await asyncio.sleep(BEAT * 2)


def compress_for_a_long_time(w: _Watch) -> None:
    """Stands for the callback that holds the loop: 0.9 s on the watchdog's
    clock, and in fact until it has said so and looked twice more."""
    w.clock.advance(STALL * 3)
    w.wait_until(lambda: w.said, "stall said")
    w.wait_looks(3)


def test_a_stall_is_logged_with_the_stack_it_is_in(watch):
    async def body(w):
        compress_for_a_long_time(w)
        await _answer()
        w.wait_until(lambda: len(w.said) >= 2, "end of the stall said")
        w.wait_looks(3)

    said = _watched(watch, body).said
    assert len(said) == 2, said
    assert said[0].startswith("event loop blocked for 0.9 s so far, in:\n")
    assert "compress_for_a_long_time" in said[0], "no stack, or the wrong one"
    assert said[1] == "event loop answering again after 0.9 s"


def test_a_stall_the_thread_did_not_see_is_logged_when_the_loop_answers(watch):
    """A thread kept from the CPU through a stall cannot take its stack, but
    the beat that ends it tells it how long it was; and each stall is said
    on its own, though no look came between the end of the one it saw and
    the next."""
    async def body(w):
        w.clock.advance(STALL * 3)
        w.wait_until(lambda: w.said, "first stall said")
        w.hold()
        await _answer()
        w.clock.advance(STALL * 2)
        await _answer()
        w.release()
        w.wait_until(lambda: len(w.said) >= 3, "both stalls said")
        w.wait_looks(3)

    said = _watched(watch, body).said
    assert len(said) == 3, said
    assert said[0].startswith("event loop blocked for 0.9 s so far, in:\n")
    assert said[1] == "event loop answering again after 0.9 s"
    assert said[2] == UNCAUGHT % 0.6


def test_a_stall_the_thread_looked_in_too_early_is_said_uncaught(watch):
    """A look in a stall's first ``stall`` seconds sees only a silence, and
    the loop answers before the next: looked in, but not caught."""
    async def body(w):
        w.clock.advance(STALL * 0.7)
        w.wait_looks(2)
        w.hold()
        w.clock.advance(STALL * 0.7)
        await _answer()
        w.release()
        w.wait_until(lambda: w.said, "stall said")
        w.wait_looks(2)

    assert _watched(watch, body).said == [UNCAUGHT % 0.4]


def test_a_stall_that_ends_as_the_watch_stops_is_logged(watch):
    """stop(), called on the loop, is its last beat: the thread, stopped
    before it looks again, still says what the beats told it."""
    async def body(w):
        w.hold()
        w.clock.advance(STALL * 2)
        w.dog.stop()
        w.release(look=False)
        w.dog.thread.join(WAIT_S)

    assert _watched(watch, body).said == [UNCAUGHT % 0.6]


@pytest.mark.parametrize("closed", [False, True], ids=["stopped", "closed"])
def test_a_stall_stop_ends_is_logged_though_the_loop_ends_as_the_thread_looks(watch,
                                                                             closed):
    """stop() ends a stall already reported, and the loop stops -- and is
    closed, as asyncio.run closes it -- while the thread is part way through
    a look: the thread still says the stall is over."""
    loop = asyncio.new_event_loop()
    made = []

    async def stall_then_stop():
        made.append(watch(loop))
        w = made[0]
        w.dog.start()
        w.clock.advance(STALL * 3)
        w.wait_until(lambda: w.said, "stall said")
        w.hold("beats")
        w.dog.stop()

    try:
        loop.run_until_complete(stall_then_stop())
        if closed:
            loop.close()
        made[0].release()
        made[0].dog.thread.join(WAIT_S)
    finally:
        loop.close()
    said = made[0].said
    assert said[1:] == ["event loop answering again after 0.9 s"], said


def test_a_stop_on_the_loop_ends_its_heartbeat(watch):
    """No beat comes after it: the beat's timer is cancelled, not left to
    run on a watch nobody reads."""
    async def body(w):
        w.dog.stop()
        w.dog.thread.join(WAIT_S)
        await asyncio.sleep(BEAT * 3)       # past when the next beat was due
        assert not w.dog._beats, "a beat after stop()"

    _watched(watch, body)


def test_a_loop_that_answers_is_not_reported(watch):
    async def body(w):
        for _ in range(5):
            w.clock.advance(STALL * 0.9)    # busy, but never for long
            w.wait_looks(2)
            await _answer()
        w.wait_looks(2)

    assert _watched(watch, body).said == []


def test_a_beat_that_comes_as_the_thread_takes_the_beats_is_no_stall(watch):
    """The loop answers just short of a stall while the thread takes the
    beats, and goes on: what the thread counts is the silence up to its
    look, not one that runs on past the beat it has yet to take."""
    async def body(w):
        w.hold("beats")
        w.clock.advance(STALL * 0.9)
        await _answer()                     # short of a stall
        w.clock.advance(STALL * 0.2)        # past one, counted from before it
        w.release()
        w.wait_looks(3)

    assert _watched(watch, body).said == []


def test_a_loop_that_is_not_running_is_not_reported(watch):
    """A loop between two runs is stopped, not stuck; once closed, without
    stop() ever being called, the thread goes."""
    loop = asyncio.new_event_loop()
    made = []

    async def start():
        made.append(watch(loop))
        made[0].dog.start()

    try:
        loop.run_until_complete(start())
        made[0].clock.advance(STALL * 2)
        made[0].wait_looks(3)
    finally:
        loop.close()
    made[0].dog.thread.join(WAIT_S)
    assert made[0].said == []
    assert not made[0].dog.thread.is_alive()


def test_a_loop_run_again_after_a_stop_is_not_reported(watch):
    """Its silence while stopped is no stall: neither the first look after
    it runs again -- here while its first callback keeps the overdue beat
    waiting -- nor that beat must count it."""
    loop = asyncio.new_event_loop()
    made = []

    async def start():
        made.append(watch(loop))
        made[0].dog.start()

    async def busy_start():
        made[0].clock.advance(STALL / 2)
        made[0].wait_looks(3)
        await _answer()

    try:
        loop.run_until_complete(start())
        made[0].clock.advance(STALL * 2)
        made[0].wait_looks(3)
        loop.run_until_complete(busy_start())
        made[0].wait_looks(3)
    finally:
        made[0].dog.stop()
        loop.close()
    made[0].dog.thread.join(WAIT_S)
    assert made[0].said == []


def test_a_stop_anywhere_but_on_the_running_loop_is_no_beat(watch, monkeypatch):
    """stop() says the loop answered only when the loop calls it: not from
    another thread while the loop is stuck, nor from the loop's thread while
    it is stopped.  From another thread it leaves the beat's timer alone,
    which asyncio lets only the loop's thread touch, and the heartbeat ends
    at its next beat."""
    cancelled_on = []
    cancel = asyncio.TimerHandle.cancel

    def recorded(handle):
        cancelled_on.append(threading.current_thread())
        cancel(handle)

    monkeypatch.setattr(asyncio.TimerHandle, "cancel", recorded)

    async def body(w):
        w.hold()
        w.clock.advance(STALL * 2)
        other = threading.Thread(target=w.dog.stop)
        other.start()
        other.join(WAIT_S)
        assert other not in cancelled_on, "a timer cancelled off the loop's thread"
        w.release(look=False)
        w.dog.thread.join(WAIT_S)
        await asyncio.sleep(BEAT * 3)       # the beat that was due: the last
        beats = len(w.dog._beats)
        await asyncio.sleep(BEAT * 3)
        assert len(w.dog._beats) == beats, "the heartbeat went on"

    assert _watched(watch, body).said == []

    loop = asyncio.new_event_loop()
    made = []

    async def start():
        made.append(watch(loop))
        made[0].dog.start()

    try:
        loop.run_until_complete(start())
        made[0].hold()
        made[0].clock.advance(STALL * 2)
        made[0].dog.stop()
        made[0].release(look=False)
        made[0].dog.thread.join(WAIT_S)
    finally:
        loop.close()
    assert made[0].said == []


def test_a_watch_hears_its_own_dog_alone(watch):
    """Every watchdog logs to one logger: what another says -- a hub's, left
    by another test -- is not what this one said."""
    async def body(w):
        other = threading.Thread(target=logging.getLogger(LOGGER).warning,
                                 args=("event loop blocked for 9.9 s so far",))
        other.start()
        other.join(WAIT_S)

    assert _watched(watch, body).said == []


def test_on_the_real_clock_a_held_loop_is_logged(watch):
    """The default clock is real time: a loop held until the watchdog says
    so is said to be blocked."""
    async def body(w):
        w.wait_until(lambda: any(m.startswith("event loop blocked for ")
                                 for m in w.said), "stall said")

    _watched(watch, body, fake=False)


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
