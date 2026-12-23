"""Scheduled wakeups that outlive the hub process.

Reported 2026-09-20: two autonomous-loop sessions stopped days earlier and said
nothing.  The immediate cause -- the idle timer reaping a session that was
merely *waiting* -- is fixed in ``server._idle_teardown_after``.  This module
covers the other half: ``state.wakeup_at`` lived only in memory, so a hub
restart cancelled every scheduled loop just as silently.

Asked which behaviour a user would expect, and answered: "i guess my loops are
mostly unattended."  That settles a real trade.  Restoring a schedule only when
someone next *opens* the session would be the safe, queue-shaped design -- and
nearly useless here, because the entire point of those loops is that nobody is
watching.  So the hub resurrects them itself.

**This is the most dangerous thing in the codebase and it is worth saying why.**
A wakeup is not a reminder; it carries a prompt that gets *sent as a real turn*,
unattended, in a session the user may not have open.  Persisting the prompt
queue once caused exactly this shape of harm -- a brand-new session inherited an
older one's queued prompt and sent it immediately, as a turn, with no user
action, from an 18-day-old file still waiting to do it again (see
``session.load_persisted_queue``).  Every gate below exists because of that:

* **session-scoped, and the recorded id must match** -- a record is only ever
  restored into the exact session that wrote it;
* **a freshness cap** -- a record older than :data:`WAKEUP_MAX_AGE_S` is not
  a schedule: it is paused, never run;
* **a lateness budget** -- a wakeup may fire late by at most *its own interval*
  (capped), because a loop that ticks every 20 minutes has no business firing
  eight hours late on a plan that has gone stale.  Past that it is paused
  rather than run: marked so on disk (:func:`mark_paused`), and said in its
  session as it is next opened, until ``/loop on`` or ``/loop off``; a paused
  record left a month (:data:`PAUSED_MAX_AGE_S`) goes;
* **a resurrection cap** -- a boot must not spawn an unbounded number of CLIs
  on a machine whose commit limit has been exhausted before.

The lateness budget is derived rather than configured: ``due_at - armed_at`` is
the loop's own cadence, so a fast loop tolerates little lateness and a slow one
tolerates more, with no knob to get wrong.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Iterator, NamedTuple

from account import account_dir
from record_store import RecordStore

#: A record older than this is not a schedule: it is paused, never run.
WAKEUP_MAX_AGE_S = 24 * 3600

#: A paused record older than this -- a loop nobody came back to for a
#: month -- is litter, and goes.  Measured from when it was paused.
PAUSED_MAX_AGE_S = 30 * 24 * 3600

#: Bounds on the derived lateness budget.  The floor keeps a very fast loop
#: from being declared stale by a few seconds of restart; the ceiling stops a
#: six-hour loop from firing six hours late.
MIN_LATE_S = 60.0
MAX_LATE_S = 3600.0

#: How many sessions one hub start may resurrect.  Each is a CLI process and a
#: transcript load; this machine has hit its Windows commit limit before.
MAX_RESURRECT = 4

ARM = "arm"          # still in the future: re-arm for the remaining time
FIRE = "fire"        # overdue but within its lateness budget: run it shortly
PAUSED = "paused"    # too late, too old, or over the cap: never run, marked
DISCARD = "discard"  # not a usable record at all, or paused a month ago


class Plan(NamedTuple):
    """What to do with one restored record."""
    action: str
    delay: float      # seconds from now, for ARM/FIRE
    reason: str       # human-readable, for the log and the banner


def _state_dir() -> Path:
    return account_dir() / "orchestrator2" / "wakeups"


def _valid(rec: Any) -> bool:
    return (isinstance(rec, dict)
            and isinstance(rec.get("session_id"), str) and rec["session_id"]
            and isinstance(rec.get("prompt"), str) and rec["prompt"].strip()
            and isinstance(rec.get("due_at"), (int, float))
            and isinstance(rec.get("saved_at"), (int, float))
            and isinstance(rec.get("cwd"), str) and rec["cwd"])


#: Looked up through the module each time, so a test can move the directory.
_store = RecordStore(lambda: _state_dir(), _valid)


def save_wakeup(cwd: str, session_id: str | None, *, due_at: float,
                prompt: str, armed_at: float | None = None,
                config_dir: str | None = None,
                paused: str | None = None) -> None:
    """Record a scheduled wakeup.  Failures never break arming.  *paused*:
    why the loop is paused rather than due (:func:`mark_paused`)."""
    if not session_id or not prompt or not isinstance(due_at, (int, float)):
        return
    _store.save(cwd, session_id, {
        "config_dir": config_dir,
        "due_at": float(due_at),
        "armed_at": float(armed_at if armed_at is not None else time.time()),
        "prompt": prompt,
        **({"paused": paused} if paused else {}),
    })


def mark_paused(rec: dict, why: str) -> bool:
    """Mark *rec*'s loop paused, for *why*: it is never run, and its session
    says so as it is opened, until ``/loop on`` starts it again (the record
    replaced) or ``/loop off`` lets it go (erased).  The one place that
    judges a restored record stale is the hub's start, which marks it; the
    session only reads the mark.

    *rec* is what the start read, before awaits of its own: marked only if
    the record on disk is still that one -- not one a session armed since,
    which marking would overwrite with the stale plan, nor none, which a
    turn erased.  True if it was marked."""
    now = load_wakeup(rec.get("cwd", ""), rec.get("session_id"))
    if now is None or any(now.get(k) != rec.get(k)
                          for k in ("due_at", "armed_at", "prompt")):
        return False
    _store.update(now, paused=why, paused_at=time.time())
    return True


def carry_wakeup(rec: dict, cwd: str, session_id: str | None,
                 config_dir: str | None) -> None:
    """Write *rec*, every field of it, under *session_id* in *cwd*: a loop
    record a ``/move`` takes to the copy."""
    if session_id:
        _store.update({**rec, "cwd": cwd, "session_id": session_id},
                      config_dir=config_dir)


def load_wakeup(cwd: str, session_id: str | None) -> dict | None:
    """The wakeup recorded for *session_id* in *cwd*, if there is a valid one.

    For a caller that has to carry a live loop somewhere else -- ``/move``,
    which stops the session that holds it (and so erases this record) and
    re-arms it in the copy.
    """
    return _store.load(cwd, session_id)


def clear_wakeup(cwd: str, session_id: str | None) -> None:
    """Forget a wakeup: there is none for the session to send, pending or
    fired and yet to go.

    For *every* way a wakeup ends -- which the hub itself going down is
    not: that ends the process, not the loop, so the record stays for the
    next start to restore.  A record that outlives its wakeup is a turn
    waiting to be run twice.
    """
    _store.clear(cwd, session_id)


def rekey_wakeup(cwd: str, old_id: str | None, new_id: str | None) -> bool:
    """Move a wakeup's record to the id its session now has
    (``RecordStore.rekey``)."""
    return _store.rekey(cwd, old_id, new_id)


def iter_pending_wakeups() -> Iterator[dict]:
    """Every record on disk, soonest due first.

    Used at hub start, where we do not yet know which sessions exist -- the
    record is what tells us to bring one back.  Soonest first because the
    resurrection is capped: the ones it revives should be the ones due.
    """
    recs = _store.records()
    recs.sort(key=lambda r: r.get("due_at", 0.0))
    yield from recs


def lateness_budget(rec: dict) -> float:
    """How late this wakeup may fire and still be worth running.

    Derived from the loop's own cadence (``due_at - armed_at``) rather than
    configured: a loop that ticks every few minutes should not fire an hour
    late, and one that ticks hourly should tolerate more than a minute.
    """
    interval = float(rec.get("due_at", 0.0)) - float(rec.get("armed_at", 0.0))
    if interval <= 0:
        interval = MIN_LATE_S
    return max(MIN_LATE_S, min(MAX_LATE_S, interval))


def plan_restore(rec: Any, *, now: float | None = None,
                 max_age_s: float = WAKEUP_MAX_AGE_S) -> Plan:
    """Decide what to do with one record.  Pure.

    The decision is deliberately separate from everything that acts on it, so
    the rule that can silently run an unattended turn is testable without a
    hub, a CLI or a clock.
    """
    now = time.time() if now is None else now
    if not _valid(rec):
        return Plan(DISCARD, 0.0, "not a usable record")
    age = now - float(rec["saved_at"])
    if rec.get("paused"):
        # From its pausing, which a trim's rekey or a move's carry, saving
        # the record again, does not restart.
        paused_at = rec.get("paused_at")
        since = now - float(paused_at if isinstance(paused_at, (int, float))
                            else rec["saved_at"])
        if since > PAUSED_MAX_AGE_S:
            return Plan(DISCARD, 0.0, "paused over a month ago")
        return Plan(PAUSED, 0.0, str(rec["paused"]))
    if max_age_s > 0 and age > max_age_s:
        return Plan(PAUSED, 0.0, f"scheduled {int(age // 3600)} hours ago, over "
                                 f"the {int(max_age_s // 3600)}-hour cap on a plan")

    due = float(rec["due_at"])
    if due > now:
        return Plan(ARM, due - now, f"due in {int(due - now)}s")

    late = now - due
    budget = lateness_budget(rec)
    if late <= budget:
        return Plan(FIRE, 0.0, f"{int(late)}s late, within its {int(budget)}s budget")
    return Plan(
        PAUSED, 0.0,
        f"{int(late // 60)} minutes late, past its {int(budget // 60)}-minute "
        f"budget",
    )
