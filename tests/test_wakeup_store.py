"""Scheduled wakeups that outlive the hub.

Reported 2026-09-20: two autonomous-loop sessions had stopped days earlier and
said nothing. Half of that was the idle timer reaping a session that was merely
*waiting* (fixed in ``server._idle_teardown_after``); the other half is that
``state.wakeup_at`` lived only in memory, so a hub restart cancelled every
schedule just as quietly.

Asked which a user would expect, the answer was "i guess my loops are mostly
unattended" — which settles it. Restoring a schedule only when someone next
*opens* the session would be safe and nearly useless, because the entire point
of those loops is running while nobody watches. So the hub resurrects them.

**That makes this the most dangerous decision in the codebase**, and these
tests are mostly about the restraints rather than the feature. A wakeup carries
a prompt that gets *sent as a real turn*, unattended. Persisting the prompt
queue once caused exactly that shape of harm: a brand-new session inherited an
older one's queued prompt and sent it immediately, with no user action, from an
18-day-old file still waiting to do it again.

The interesting rule is the **lateness budget**: a wakeup may fire late by at
most its own cadence (``due_at - armed_at``, bounded), because a loop that
ticks every twenty minutes has no business firing eight hours late on a plan
that has gone stale. Past that it is reported paused, not run.
"""

from __future__ import annotations

import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import file_replace                                        # noqa: E402
import wakeup_store                                        # noqa: E402
from hubkit import a_hub_time                              # noqa: E402
from refusals import WINDOWS_ONLY, held, held_for_a_moment  # noqa: E402
from wakeup_store import (                                 # noqa: E402
    ARM,
    DISCARD,
    FIRE,
    MAX_LATE_S,
    MIN_LATE_S,
    PAUSED,
    clear_wakeup,
    iter_pending_wakeups,
    lateness_budget,
    plan_restore,
    save_wakeup,
)

CWD = r"D:\proj"
SID = "1aa74fb0-ca4e-42cb-80c3-ef7302fee0a4"
NOW = 1_800_000_000.0


def wakeup_file_for(cwd: str, session_id: str):
    """The file the store keeps *session_id*'s wakeup in, for a test that
    damages it."""
    return wakeup_store._store.path_for(cwd, session_id)


@pytest.fixture(autouse=True)
def cfgdir(tmp_path, monkeypatch):
    """Keep every test's records out of the real config dir."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    return tmp_path


def _rec(**over):
    rec = {
        "cwd": CWD,
        "session_id": SID,
        "config_dir": None,
        "armed_at": NOW - 1200.0,     # a 20-minute loop
        "due_at": NOW,
        "prompt": "Autonomous-loop wakeup (scheduled by you). Resume work now.",
        "saved_at": NOW - 1200.0,
    }
    rec.update(over)
    return rec


# --------------------------------------------------------------------------
# The decision
# --------------------------------------------------------------------------

def test_a_wakeup_still_in_the_future_is_re_armed_for_what_is_left():
    plan = plan_restore(_rec(due_at=NOW + 300.0), now=NOW)

    assert plan.action == ARM
    assert abs(plan.delay - 300.0) < 1.0


def test_a_slightly_late_wakeup_still_fires():
    """The common case this feature exists for: you restart the hub to pick up
    a fix, and thirty seconds later the loop carries on."""
    plan = plan_restore(_rec(due_at=NOW - 30.0), now=NOW)

    assert plan.action == FIRE


def test_a_badly_late_wakeup_is_paused_not_run():
    """Eight hours late, on a plan made before you went to bed. Firing that
    unattended is the outcome the whole path is written to avoid."""
    plan = plan_restore(_rec(due_at=NOW - 8 * 3600.0), now=NOW)

    assert plan.action == PAUSED


def test_the_lateness_budget_is_the_loops_own_cadence():
    """Derived, not configured: a fast loop tolerates little lateness and a
    slow one tolerates more, with no knob to get wrong."""
    fast = _rec(armed_at=NOW - 300.0, due_at=NOW)        # 5-minute loop
    slow = _rec(armed_at=NOW - 2700.0, due_at=NOW)       # 45-minute loop
    epic = _rec(armed_at=NOW - 6 * 3600.0, due_at=NOW)   # 6-hour loop

    assert lateness_budget(fast) == 300.0
    assert lateness_budget(slow) == 2700.0
    assert lateness_budget(epic) == MAX_LATE_S           # capped at an hour


def test_a_fast_loop_is_not_declared_stale_by_a_brief_restart():
    """A 30-second loop would otherwise have a 30-second budget, and a restart
    takes longer than that."""
    rec = _rec(armed_at=NOW - 30.0, due_at=NOW)

    assert lateness_budget(rec) == MIN_LATE_S
    assert plan_restore(_rec(armed_at=NOW - 30.0, due_at=NOW - 45.0),
                        now=NOW).action == FIRE


def test_a_very_slow_loop_cannot_fire_hours_late():
    """Six-hour cadence, six hours late, is still a stale plan."""
    rec = _rec(armed_at=NOW - 6 * 3600.0, due_at=NOW - 2 * 3600.0)

    assert lateness_budget(rec) == MAX_LATE_S
    assert plan_restore(rec, now=NOW).action == PAUSED


def test_the_budget_survives_a_nonsense_interval():
    """``armed_at`` after ``due_at`` means a corrupt or hand-edited record; it
    must not produce a negative budget that fires everything."""
    rec = _rec(armed_at=NOW + 500.0, due_at=NOW)

    assert lateness_budget(rec) == MIN_LATE_S


# --------------------------------------------------------------------------
# What is refused
# --------------------------------------------------------------------------

def test_a_stale_record_is_paused_not_run():
    """A record older than the freshness cap is no schedule -- the 18-day-old
    queue file that re-ran a prompt is why this gate exists -- but its loop
    is the session's, and the session is told, so it is paused, not lost."""
    plan = plan_restore(_rec(saved_at=NOW - 48 * 3600.0), now=NOW)

    assert plan.action == PAUSED and "48 hours ago" in plan.reason


def test_a_record_marked_paused_stays_paused_until_a_month_on():
    """The mark is the hub start's judgement, read again at the next start
    as it is, however due the wakeup would be; left a month, it goes."""
    marked = _rec(paused="too late", due_at=NOW + 600.0, saved_at=NOW)
    assert plan_restore(marked, now=NOW) == (PAUSED, 0.0, "too late")
    month = 31 * 24 * 3600.0
    assert plan_restore(dict(marked, saved_at=NOW - month), now=NOW).action == DISCARD


@pytest.mark.parametrize("bad", [
    {"session_id": ""},
    {"prompt": ""},
    {"prompt": "   "},
    {"due_at": "soon"},
    {"saved_at": None},
    {"cwd": ""},
])
def test_an_unusable_record_is_discarded(bad):
    assert plan_restore(_rec(**bad), now=NOW).action == DISCARD


def test_a_non_dict_is_discarded():
    for junk in (None, [], "wakeup", 42):
        assert plan_restore(junk, now=NOW).action == DISCARD


# --------------------------------------------------------------------------
# On disk
# --------------------------------------------------------------------------

def test_a_wakeup_round_trips():
    save_wakeup(CWD, SID, due_at=NOW + 600, prompt="do the thing",
                armed_at=NOW)

    got = list(iter_pending_wakeups())

    assert [r["session_id"] for r in got] == [SID]
    assert got[0]["prompt"] == "do the thing"


def test_clearing_removes_it():
    """Every exit from the armed state erases the record. One that outlives
    its wakeup is a turn waiting to be run twice."""
    save_wakeup(CWD, SID, due_at=NOW + 600, prompt="p", armed_at=NOW)
    clear_wakeup(CWD, SID)

    assert list(iter_pending_wakeups()) == []


def test_clearing_something_that_was_never_saved_is_harmless():
    clear_wakeup(CWD, SID)


def test_a_session_with_no_id_is_never_saved():
    """Nothing to restore *into*, so the record could only ever be litter."""
    save_wakeup(CWD, None, due_at=NOW + 600, prompt="p", armed_at=NOW)

    assert list(iter_pending_wakeups()) == []


def test_an_empty_prompt_is_never_saved():
    """A wakeup with no prompt would wake a session to say nothing."""
    save_wakeup(CWD, SID, due_at=NOW + 600, prompt="", armed_at=NOW)

    assert list(iter_pending_wakeups()) == []


def test_a_record_in_the_wrong_slot_is_ignored():
    """The filename is derived from cwd+session id, so a record whose recorded
    id does not match its own slot has been moved or tampered with. Restoring
    it would run a turn in the wrong session — exactly the failure the prompt
    queue was re-keyed to prevent."""
    save_wakeup(CWD, SID, due_at=NOW + 600, prompt="p", armed_at=NOW)
    path = wakeup_file_for(CWD, SID)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["session_id"] = "someone-elses-session"
    path.write_text(json.dumps(rec), encoding="utf-8")

    assert list(iter_pending_wakeups()) == []


def test_unreadable_records_do_not_stop_the_scan():
    """One corrupt file must not cost every other loop its schedule."""
    save_wakeup(CWD, SID, due_at=NOW + 600, prompt="good", armed_at=NOW)
    junk = wakeup_file_for(CWD, "aaaa-bbbb")
    junk.write_text("{not json", encoding="utf-8")

    assert [r["prompt"] for r in iter_pending_wakeups()] == ["good"]


def test_a_record_that_cannot_be_read_does_not_stop_the_scan():
    """Nor one that cannot be read at all -- a folder where a record should
    be, which the scan's glob lists and the read refuses for good: it costs
    only itself (record_store._read), never every other loop."""
    save_wakeup(CWD, SID, due_at=NOW + 600, prompt="good", armed_at=NOW)
    wakeup_file_for(CWD, "aaaa-bbbb").mkdir()

    assert [r["prompt"] for r in iter_pending_wakeups()] == ["good"]


def test_records_come_back_in_due_order():
    """The resurrection cap means order decides who comes back; soonest-due is
    the only defensible priority."""
    save_wakeup(CWD, "sid-late", due_at=NOW + 9000, prompt="late", armed_at=NOW)
    save_wakeup(CWD, "sid-soon", due_at=NOW + 10, prompt="soon", armed_at=NOW)

    assert [r["prompt"] for r in iter_pending_wakeups()] == ["soon", "late"]


def test_no_records_is_not_an_error():
    assert list(iter_pending_wakeups()) == []


# --------------------------------------------------------------------------
# The restraints the hub adds
# --------------------------------------------------------------------------

class _FakeBridge:
    def __init__(self):
        self.armed = []

    def _arm_wakeup(self, delay, prompt):
        self.armed.append((delay, prompt))


class _FakeRT:
    def __init__(self, rid="s9"):
        self.rid = rid
        self.bridge = _FakeBridge()
        self.sent = []

    async def broadcast(self, msg):
        self.sent.append(msg)


def _revive(monkeypatch, *, live=(), live_rts=None, live_armed_at=None):
    """Drive the real resurrection with fake runtimes.  Returns (created, rts).

    *live* sessions are already running -- as the primary is after a restart.
    Their fakes are appended to *live_rts*; *live_armed_at* gives them a loop
    of their own already armed.
    """
    import asyncio
    import server

    class _Live(_FakeRT):
        def __init__(self, i, sid):
            super().__init__(rid=f"live{i}")
            self.state = type("S", (), {"session_id": sid,
                                        "wakeup_at": live_armed_at})()

    lives = {f"live{i}": _Live(i, sid) for i, sid in enumerate(live)}
    if live_rts is not None:
        live_rts.extend(lives.values())
    monkeypatch.setattr(server, "runtimes", lives)
    created, rts = [], []

    async def _fake_create(**kw):
        created.append(kw)
        rt = _FakeRT(rid=f"s{len(rts)}")
        rts.append(rt)
        return rt

    monkeypatch.setattr(server, "_create_runtime", _fake_create)

    async def go():
        await server._resurrect_scheduled_wakeups()
        await asyncio.sleep(0.05)      # let the announce task run

    asyncio.run(go())
    return created, rts


def test_one_boot_revives_at_most_the_cap(monkeypatch):
    """Each revival is a CLI process and a transcript load, on a machine that
    has hit its Windows commit limit before.  Without a bound, a hub that had
    eight loops running would try to bring all eight back at once."""
    for i in range(wakeup_store.MAX_RESURRECT + 3):
        save_wakeup(CWD, f"sid-{i:02d}", due_at=time.time() + 300 + i,
                    prompt="Resume work now", armed_at=time.time())

    created, _rts = _revive(monkeypatch)

    assert len(created) == wakeup_store.MAX_RESURRECT


def test_the_soonest_due_loops_are_the_ones_revived(monkeypatch):
    """The cap makes order matter: it must not be whatever the filesystem
    listed first."""
    for i in range(wakeup_store.MAX_RESURRECT + 3):
        save_wakeup(CWD, f"sid-{i:02d}", due_at=time.time() + 9000 - i * 100,
                    prompt="Resume work now", armed_at=time.time())

    created, _rts = _revive(monkeypatch)
    revived = {c["resume"] for c in created}
    last = f"sid-{wakeup_store.MAX_RESURRECT + 2:02d}"

    assert last in revived, "the soonest-due loop was not among those revived"


def test_a_session_already_running_is_not_opened_twice(monkeypatch):
    """Resurrecting it again would put two bridges on one conversation — the
    duplicate-session hazard proc_guard exists to prevent, self-inflicted."""
    save_wakeup(CWD, SID, due_at=time.time() + 300, prompt="Resume work now",
                armed_at=time.time())

    created, _rts = _revive(monkeypatch, live=(SID,))

    assert created == [], "a live session was resurrected on top of itself"


def test_a_session_already_running_gets_its_loop_back(monkeypatch):
    """The primary: a restart relaunches it with --resume, so the restore
    always finds it open.  Skipping it -- as this once did -- dropped its loop
    on every restart."""
    save_wakeup(CWD, SID, due_at=time.time() + 300, prompt="Resume work now",
                armed_at=time.time())
    live = []

    _revive(monkeypatch, live=(SID,), live_rts=live)

    [(delay, prompt)] = live[0].bridge.armed
    assert prompt == "Resume work now"
    assert 250 < delay <= 300


def test_a_session_already_running_is_not_told_it_was_reopened(monkeypatch):
    """It was already open: "reopened automatically ... nobody typed anything"
    would be false, and that sentence exists to be believed."""
    save_wakeup(CWD, SID, due_at=time.time() + 300, prompt="Resume work now",
                armed_at=time.time())
    live = []

    _revive(monkeypatch, live=(SID,), live_rts=live)

    text = " ".join((m.get("data") or {}).get("message", "")
                    for m in live[0].sent if m.get("type") == "system_msg")
    assert "restored" in text
    assert "reopened automatically" not in text


def test_a_loop_the_running_session_armed_itself_is_kept(monkeypatch):
    """If it has scheduled its own since it opened, that is fresher than the
    record from before the restart."""
    save_wakeup(CWD, SID, due_at=time.time() + 300, prompt="Resume work now",
                armed_at=time.time())
    live = []

    _revive(monkeypatch, live=(SID,), live_rts=live,
            live_armed_at=time.time() + 60)

    assert live[0].bridge.armed == []


def test_an_overdue_loop_in_a_running_session_waits_to_settle(monkeypatch):
    save_wakeup(CWD, SID, due_at=time.time() - 30, prompt="Resume work now",
                armed_at=time.time() - 330)
    live = []
    import server

    _revive(monkeypatch, live=(SID,), live_rts=live)

    [(delay, _prompt)] = live[0].bridge.armed
    assert delay == server.WAKEUP_RESTORE_SETTLE_S


def test_an_overdue_wakeup_is_re_armed_with_the_settle_delay(monkeypatch):
    """Firing the instant the process comes up means a turn starts before any
    tab has reconnected to see it."""
    import server

    save_wakeup(CWD, SID, due_at=time.time() - 30, prompt="Resume work now",
                armed_at=time.time() - 1230)

    _created, rts = _revive(monkeypatch)

    assert len(rts) == 1
    delay, _prompt = rts[0].bridge.armed[0]
    assert delay == server.WAKEUP_RESTORE_SETTLE_S


def test_a_future_wakeup_is_re_armed_for_its_remaining_time(monkeypatch):
    save_wakeup(CWD, SID, due_at=time.time() + 600, prompt="Resume work now",
                armed_at=time.time())

    _created, rts = _revive(monkeypatch)

    delay, prompt = rts[0].bridge.armed[0]
    assert 500 < delay <= 600
    assert prompt == "Resume work now"


def test_a_revived_session_says_why_it_woke_up(monkeypatch):
    """A turn that starts by itself, in a session the user did not open, with
    no explanation, is the shape of every "why is it doing that?" report this
    project has collected."""
    save_wakeup(CWD, SID, due_at=time.time() + 300, prompt="Resume work now",
                armed_at=time.time())

    _created, rts = _revive(monkeypatch)
    notices = [m for m in rts[0].sent if m.get("type") == "system_msg"]

    assert notices, "the session was reopened and never said why"
    text = (notices[0].get("data") or {}).get("message", "").lower()
    assert "nobody typed anything" in text
    assert "restart" in text


def test_a_paused_record_is_left_on_disk_and_not_run(monkeypatch):
    """Deleting it would lose the schedule entirely; running it is the stale
    plan this whole path exists to refuse. It must do neither."""
    import asyncio
    import server

    save_wakeup(CWD, SID, due_at=time.time() - 8 * 3600,
                prompt="Autonomous-loop wakeup", armed_at=time.time() - 8.5 * 3600)
    monkeypatch.setattr(server, "runtimes", {})
    created = []

    async def _no_create(**kw):
        created.append(kw)
        raise AssertionError("a stale wakeup must not reopen a session")

    monkeypatch.setattr(server, "_create_runtime", _no_create)

    asyncio.run(server._resurrect_scheduled_wakeups())

    assert created == []
    assert list(iter_pending_wakeups()), "the schedule was thrown away"


def test_a_stale_record_is_marked_paused_and_not_run(monkeypatch):
    """The other half: past the freshness cap, nothing is reopened or run --
    the record is marked paused, for the session to say so as it opens."""
    import asyncio
    import server

    save_wakeup(CWD, SID, due_at=time.time() + 600, prompt="p",
                armed_at=time.time())
    path = wakeup_file_for(CWD, SID)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["saved_at"] = time.time() - 72 * 3600
    path.write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(server, "runtimes", {})

    async def no_reopen(**_k):
        raise AssertionError("a stale loop's session was reopened")
    monkeypatch.setattr(server, "_create_runtime", no_reopen)

    asyncio.run(server._resurrect_scheduled_wakeups())

    [kept] = list(iter_pending_wakeups())
    assert "72 hours ago" in kept["paused"]


def test_a_paused_record_left_a_month_is_removed(monkeypatch):
    """Not litter for ever: a loop nobody came back to goes."""
    import asyncio
    import server

    save_wakeup(CWD, SID, due_at=time.time() - 600, prompt="p",
                armed_at=time.time() - 1800, paused="too late")
    path = wakeup_file_for(CWD, SID)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["saved_at"] = time.time() - 31 * 24 * 3600
    path.write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(server, "runtimes", {})

    asyncio.run(server._resurrect_scheduled_wakeups())

    assert list(iter_pending_wakeups()) == []


def test_a_due_wakeup_does_reopen_its_session(monkeypatch):
    """The control: without it, every test above passes on a function that
    never resurrects anything."""
    import asyncio
    import server

    save_wakeup(CWD, SID, due_at=time.time() + 300, prompt="Resume work now",
                armed_at=time.time())
    monkeypatch.setattr(server, "runtimes", {})
    created = []

    class _RT:
        rid = "s9"
        bridge = None

        async def broadcast(self, msg):
            pass

    async def _fake_create(**kw):
        created.append(kw)
        return _RT()

    monkeypatch.setattr(server, "_create_runtime", _fake_create)

    asyncio.run(server._resurrect_scheduled_wakeups())

    assert len(created) == 1
    assert created[0]["resume"] == SID
    assert created[0]["cwd"] == CWD


@WINDOWS_ONLY
def test_a_wakeup_held_open_for_a_moment_still_reopens_its_session(monkeypatch):
    """The records are read in a worker thread, which waits out a record
    another hub or a virus scanner holds for a moment (record_store._read):
    read on the event loop, which waits nothing out, the loop was lost."""
    save_wakeup(CWD, SID, due_at=time.time() + 300, prompt="Resume work now",
                armed_at=time.time())
    with held_for_a_moment(monkeypatch, wakeup_file_for(CWD, SID)):
        created, _rts = _revive(monkeypatch)
    assert [kw["resume"] for kw in created] == [SID]


@WINDOWS_ONLY
def test_a_wakeup_cleared_while_another_process_holds_its_record_is_not_run_again(
        monkeypatch, caplog):
    """It fired, and its record is cleared while a virus scanner or a hub of
    older code holds it, as open() holds a file -- longer than the second
    the clear waits: the record is emptied instead, which says so in the
    log, and the next start brings nothing back.  Until 2026-12-18 the clear
    was refused and swallowed, and the next start ran the turn again."""
    save_wakeup(CWD, SID, due_at=time.time() + 300, prompt="Resume work now",
                armed_at=time.time())
    a_hub_time(monkeypatch, of=file_replace, sleep=lambda secs: None)
    with held(wakeup_file_for(CWD, SID)):
        clear_wakeup(CWD, SID)
    # The next start: a process that knows only what the disk says.
    monkeypatch.setattr(file_replace, "_lanes", file_replace._Lanes())
    created, _rts = _revive(monkeypatch)
    assert created == []
    assert any("could not remove" in r.getMessage() for r in caplog.records)


def test_an_overdue_wakeup_waits_for_the_hub_to_settle():
    """Firing the instant the process comes up means a turn starts before any
    tab has reconnected to see it."""
    import server

    assert server.WAKEUP_RESTORE_SETTLE_S >= 5.0


# ---------------------------------------------------------------------------
# What the hub's start leaves paused is never lost, nor run
# ---------------------------------------------------------------------------

def test_a_loop_over_the_reopen_cap_is_paused_not_dropped(monkeypatch):
    """The start reopens so many sessions for their loops and no more; the
    rest were left as they were, which nothing then armed or mentioned."""
    import asyncio
    import server

    save_wakeup(CWD, SID, due_at=time.time() + 300, prompt="Resume work now",
                armed_at=time.time())
    monkeypatch.setattr(server, "runtimes", {})
    monkeypatch.setattr(wakeup_store, "MAX_RESURRECT", 0)

    async def no_reopen(**_k):
        raise AssertionError("a session was reopened past the cap")
    monkeypatch.setattr(server, "_create_runtime", no_reopen)

    asyncio.run(server._resurrect_scheduled_wakeups())

    [kept] = list(iter_pending_wakeups())
    assert "its most" in kept["paused"]


def test_an_open_session_is_told_its_loop_is_paused(monkeypatch):
    """Its open looked before the hub's start marked the record: the hub
    tells it then."""
    import asyncio
    from types import SimpleNamespace
    import server

    now = time.time()
    save_wakeup(CWD, SID, due_at=now - 8 * 3600, prompt="p",
                armed_at=now - 8 * 3600 - 1200)
    told = []

    class Bridge:
        async def announce_paused_loop(self, rec):
            told.append(rec["paused"])

    rt = SimpleNamespace(state=SimpleNamespace(session_id=SID, wakeup_at=None),
                         bridge=Bridge(), rid="r1")
    monkeypatch.setattr(server, "runtimes", {"r1": rt})

    async def go():
        await server._resurrect_scheduled_wakeups()
        await asyncio.sleep(0)                       # the notice's task
    asyncio.run(go())

    assert told and "late" in told[0]
    [kept] = list(iter_pending_wakeups())
    assert kept["paused"] == told[0]


def test_a_move_carries_a_paused_loop_as_paused():
    """Not armed in the copy -- it was paused for a reason -- but not lost
    either: its record goes with the copy, which says so."""
    import asyncio
    from types import SimpleNamespace
    import server

    told = []

    class Bridge:
        async def announce_paused_loop(self, rec):
            told.append(rec)

        def _arm_wakeup(self, *_a, **_k):
            raise AssertionError("a paused loop was armed in the copy")

    rt = SimpleNamespace(state=SimpleNamespace(session_id="new-sid"),
                         config=SimpleNamespace(cwd=CWD, config_dir=None),
                         bridge=Bridge(), rid="r2")
    now = time.time()
    rec = {"cwd": CWD, "session_id": SID, "due_at": now - 3600, "prompt": "p",
           "armed_at": now - 4800, "paused": "too late"}

    async def go():
        moved = server._rearm_carried_wakeup(rt, rec)
        await asyncio.sleep(0)
        return moved

    assert asyncio.run(go()) is False
    assert wakeup_store.load_wakeup(CWD, "new-sid")["paused"] == "too late"
    assert told and told[0]["session_id"] == "new-sid"


def test_marking_leaves_a_record_armed_since_the_start_read_it():
    """The start reads every record, then awaits other sessions' reopens;
    a session that arms its loop meanwhile writes a fresh record, which a
    mark from the old read would overwrite with the stale plan."""
    now = time.time()
    save_wakeup(CWD, SID, due_at=now - 8 * 3600, prompt="old plan",
                armed_at=now - 8 * 3600 - 1200)
    read_then = wakeup_store.load_wakeup(CWD, SID)
    save_wakeup(CWD, SID, due_at=now + 600, prompt="the fresh one",
                armed_at=now)                        # armed meanwhile

    assert wakeup_store.mark_paused(read_then, "too late") is False
    rec = wakeup_store.load_wakeup(CWD, SID)
    assert rec["prompt"] == "the fresh one" and not rec.get("paused")


def test_a_paused_loops_month_runs_from_its_pausing_through_a_carry():
    """A trim's rekey or a move's carry saves the record again: the month
    after which a paused loop goes is not restarted by it."""
    now = time.time()
    save_wakeup(CWD, SID, due_at=now - 8 * 3600, prompt="p",
                armed_at=now - 8 * 3600 - 1200)
    assert wakeup_store.mark_paused(wakeup_store.load_wakeup(CWD, SID), "too late")
    path = wakeup_file_for(CWD, SID)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["paused_at"] = now - 31 * 24 * 3600
    path.write_text(json.dumps(rec), encoding="utf-8")

    wakeup_store.carry_wakeup(wakeup_store.load_wakeup(CWD, SID), CWD, "copy-sid", None)
    carried = wakeup_store.load_wakeup(CWD, "copy-sid")
    assert carried["paused"] == "too late"
    assert plan_restore(carried).action == DISCARD
