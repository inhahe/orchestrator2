"""A session /move takes to another account leaves that account's usage limit behind.

Reported 2026-12-16: after a ``/move`` to another account, the session's
status line still said "rate limited · resets Dec 20 5:00pm" -- the old
account's weekly limit.  The copy's transcript ends where the original's did,
in the CLI's "You've hit your weekly limit" message, and the copy's open read
it as its own (``SDKBridge._limit_on_open``): the State was rejected, with
``--resume-after-limit`` on a resume was armed for the old account's reset,
and with it off the copy was told ``/resume-after-limit on`` would carry it
on.  The same stale rejection outranked "working" on the status bar while the
user's next prompt ran, and the tab's watchdog took that for a wedged worker
(the watchdog tests in reconnect_on_show.test.js).

Now the move records when the copy arrived in its account
(``session.save_arrival``), and a limit reported before then is set aside on
every open of the copy (``limit_resume.limit_stop_in``'s ``not_before``).
What the copy shows instead is what the hub knows of its own account: a live
session there stopped by a limit (``server._seed_account_limit``), else
nothing.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import limit_resume  # noqa: E402
import sdk_bridge  # noqa: E402
import server  # noqa: E402
import session  # noqa: E402
from config import parse_args  # noqa: E402
from sdk_bridge import SDKBridge  # noqa: E402
from session_runtime import SessionRuntime  # noqa: E402
from state import (busy_state, init_state_from_config, is_rate_limited,  # noqa: E402
                   state_to_status_dict)

SID = "11111111-2222-3333-4444-555555555555"
WEEKLY = "You've hit your weekly limit · resets Dec 20, 5pm (America/New_York)"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def _limit(ts, reset, kind="seven_day", text=WEEKLY):
    q = {"status": "rejected", "resetsAt": reset, "rateLimitType": kind}
    rec = {"type": "assistant", "isApiErrorMessage": True, "error": "rate_limit",
           "apiErrorStatus": 429, "quotaLimits": q,
           "message": {"model": "<synthetic>", "role": "assistant",
                       "content": [{"type": "text", "text": text}]}}
    if ts is not None:
        rec["timestamp"] = _iso(ts)
    return rec


def _prompt(text, ts, **extra):
    return {"type": "user", "timestamp": _iso(ts),
            "message": {"role": "user", "content": text}, **extra}


def _notification(ts):
    return _prompt("<task-notification>\n<task-id>b1</task-id>\n</task-notification>",
                   ts, origin={"kind": "task-notification"})


def _failed_compact(ts):
    return [
        _prompt("<command-name>/compact</command-name>\n            "
                "<command-message>compact</command-message>\n            "
                "<command-args></command-args>", ts),
        {"type": "system", "subtype": "local_command", "timestamp": _iso(ts),
         "isMeta": False, "level": "info",
         "content": f"<local-command-stderr>Error during compaction: {WEEKLY}"
                    f"</local-command-stderr>"},
    ]


def _write(path: Path, records) -> Path:
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def now():
    return time.time()


# ---------------------------------------------------------------------------
# The transcript: a limit from before the session arrived is not its account's
# ---------------------------------------------------------------------------

def test_a_limit_reported_before_the_session_arrived_is_set_aside(tmp_path, now):
    p = _write(tmp_path / "s.jsonl", [_prompt("go", now - 900),
                                      _limit(now - 800, int(now) + 86400)])
    assert limit_resume.limit_stop_in(p)["resets_at"] == int(now) + 86400
    assert limit_resume.limit_stop_in(p, not_before=now - 100) is None


def test_a_limit_reported_after_it_arrived_is_its_own(tmp_path, now):
    """The copy ran into this account's limit too: that one holds, and from
    when it was hit here -- the old account's report is no part of it."""
    mine = int(now) + 3600
    p = _write(tmp_path / "s.jsonl", [_prompt("go", now - 900),
                                      _limit(now - 800, int(now) + 86400),
                                      _notification(now - 70),
                                      _limit(now - 50, mine, kind="five_hour")])
    stop = limit_resume.limit_stop_in(p, not_before=now - 100)
    # Absolute: approx's default is relative, some 30 minutes of epoch time.
    assert stop == {"resets_at": mine, "kind": "five_hour",
                    "hit_at": pytest.approx(now - 50, abs=1)}
    assert limit_resume.limit_stop_in(p)["hit_at"] == pytest.approx(now - 800, abs=1), \
        "without the arrival, the run of reports goes back to the old one"


def test_a_report_of_no_known_time_is_not_taken_for_this_accounts(tmp_path, now):
    p = _write(tmp_path / "s.jsonl", [_prompt("go", now - 900),
                                      _limit(None, int(now) + 86400)])
    assert limit_resume.limit_stop_in(p, not_before=now - 100) is None


def test_a_compact_that_ran_into_the_old_accounts_limit_is_set_aside(tmp_path, now):
    p = _write(tmp_path / "s.jsonl", [_prompt("go", now - 900),
                                      *_failed_compact(now - 800)])
    assert limit_resume.limit_stop_in(p) is not None
    assert limit_resume.limit_stop_in(p, not_before=now - 100) is None


def test_the_arrival_is_kept_in_the_copys_account(tmp_path):
    acct = str(tmp_path / "acct-b")
    assert session.arrived_at(SID, acct) is None
    session.save_arrival(SID, str(tmp_path / "acct-a"), acct, at=1234.5)
    assert session.arrived_at(SID, acct) == 1234.5
    assert session.arrived_at(SID, str(tmp_path / "acct-a")) is None
    assert session.arrived_at(None, acct) is None


# ---------------------------------------------------------------------------
# The copy's open
# ---------------------------------------------------------------------------

def _bridge(tmp_path, monkeypatch, *argv):
    cfg = parse_args(["--cwd", str(tmp_path), "--config-dir",
                      str(tmp_path / "acct-b"), *argv])
    st = init_state_from_config(cfg)
    st.session_id = SID
    sent: list[dict] = []

    async def bc(m):
        sent.append(m)

    br = SDKBridge(config=cfg, state=st, broadcaster=bc)
    monkeypatch.setattr(sdk_bridge, "find_session_dir", lambda sid, cd=None: tmp_path)
    return br, st, sent


def _said(sent):
    return " | ".join(m.get("data", {}).get("message", "") for m in sent
                      if m.get("type") == "system_msg")


def _open(br):
    async def go():
        _cut, stop = br._read_open_tail(SID, cut_off=False)
        await br._limit_on_open(SID, stop)
        return stop
    return asyncio.run(go())


def _stopped_copy(tmp_path, now, *, arrived=True):
    _write(tmp_path / f"{SID}.jsonl", [_prompt("go", now - 900),
                                       _limit(now - 800, int(now) + 86400)])
    if arrived:
        session.save_arrival(SID, str(tmp_path / "acct-a"),
                             str(tmp_path / "acct-b"), at=now - 100)


@pytest.mark.parametrize("option", [[], ["--resume-after-limit"]])
def test_a_copy_moved_from_another_account_opens_unstopped(tmp_path, monkeypatch,
                                                           now, option, caplog):
    """The report: no "rate limited", no resume for the old account's reset,
    no hint that one could be armed."""
    caplog.set_level(logging.INFO, logger="sdk_bridge")
    _stopped_copy(tmp_path, now)
    br, st, sent = _bridge(tmp_path, monkeypatch, *option)
    try:
        assert _open(br) is None
        assert not is_rate_limited(st)
        assert br._limit_task is None and st.limit_resume_at is None
        assert limit_resume.load(str(tmp_path), SID) is None
        assert "/resume-after-limit" not in _said(sent), _said(sent)
        status = state_to_status_dict(st, br.config)
        assert status["busy_class"] == "idle", status["busy_label"]
        assert "account it was moved from" in caplog.text, "the log does not say why"
    finally:
        br._cancel_limit_resume(forget=False)


def test_without_an_arrival_the_limit_is_the_sessions_own_as_before(tmp_path,
                                                                    monkeypatch, now):
    """A move within the account, or none: the transcript's limit holds."""
    _stopped_copy(tmp_path, now, arrived=False)
    br, st, sent = _bridge(tmp_path, monkeypatch, "--resume-after-limit")
    try:
        assert _open(br) is not None
        assert is_rate_limited(st)
        assert br._limit_task is not None, "the resume was not armed"
    finally:
        br._cancel_limit_resume(forget=False)


# ---------------------------------------------------------------------------
# What the hub knows of the copy's own account
# ---------------------------------------------------------------------------

def _runtime(tmp_path, rid, account, *, until=None, kind="seven_day", api_key=None,
             utils=None):
    argv = ["--cwd", str(tmp_path), "--config-dir", str(tmp_path / account)]
    cfg = parse_args(argv)
    if api_key:
        import dataclasses
        cfg = dataclasses.replace(cfg, api_key=api_key)
    st = init_state_from_config(cfg)
    if until is not None:
        st.rate_limit_status = "rejected"
        st.rate_limit_resets_at = until
        st.rate_limit_type = kind
        st.rate_limit_hit_at = until - 7 * 86400
        st.rate_limit_overage_resets_at = until - 3600
    st.rate_limit_utils.update(utils or {})
    return SessionRuntime(config=cfg, state=st, rid=rid)


def _seeded(monkeypatch, new, *others):
    monkeypatch.setattr(server, "runtimes", {r.rid: r for r in (new, *others)})
    server._seed_account_limit(new)
    return new.state


def test_a_session_opened_on_a_stopped_account_says_so(tmp_path, monkeypatch, now):
    until = int(now) + 86400
    st = _seeded(monkeypatch, _runtime(tmp_path, "new", "b"),
                 _runtime(tmp_path, "sib", "b", until=until,
                          utils={"seven_day": 1.0, "five_hour": 0.4}))
    assert is_rate_limited(st) and st.rate_limit_resets_at == until
    assert st.rate_limit_type == "seven_day"
    assert st.rate_limit_hit_at == until - 7 * 86400
    assert st.rate_limit_overage_resets_at == until - 3600
    assert st.rate_limit_utils == {"seven_day": 1.0, "five_hour": 0.4}
    assert busy_state(st)[0].startswith("rate limited")


def test_another_accounts_limit_is_not_taken(tmp_path, monkeypatch, now):
    st = _seeded(monkeypatch, _runtime(tmp_path, "new", "b"),
                 _runtime(tmp_path, "old", "a", until=int(now) + 86400))
    assert not is_rate_limited(st) and st.rate_limit_status is None
    assert st.rate_limit_utils == {}


def test_a_limit_that_has_reset_is_not_taken(tmp_path, monkeypatch, now):
    st = _seeded(monkeypatch, _runtime(tmp_path, "new", "b"),
                 _runtime(tmp_path, "sib", "b", until=int(now) - 60))
    assert st.rate_limit_status is None


def test_the_limit_that_holds_longest_is_taken(tmp_path, monkeypatch, now):
    st = _seeded(monkeypatch, _runtime(tmp_path, "new", "b"),
                 _runtime(tmp_path, "s1", "b", until=int(now) + 3600, kind="five_hour"),
                 _runtime(tmp_path, "s2", "b", until=int(now) + 86400),
                 _runtime(tmp_path, "s3", "b", until=int(now) + 600, kind="five_hour"))
    assert st.rate_limit_resets_at == int(now) + 86400


def test_no_plan_limit_for_or_from_a_session_on_its_own_api_key(tmp_path,
                                                                monkeypatch, now):
    keyed = _seeded(monkeypatch, _runtime(tmp_path, "new", "b", api_key="sk-x"),
                    _runtime(tmp_path, "sib", "b", until=int(now) + 86400))
    assert keyed.rate_limit_status is None, "an API key is no plan's"
    plain = _seeded(monkeypatch, _runtime(tmp_path, "new2", "b"),
                    _runtime(tmp_path, "sib2", "b", until=int(now) + 86400,
                             api_key="sk-y"))
    assert plain.rate_limit_status is None, "a keyed session's limit is its key's"
    billed = _runtime(tmp_path, "sib3", "b", until=int(now) + 86400)
    billed.state.api_key_source = "ANTHROPIC_API_KEY"   # its CLI said so
    plain = _seeded(monkeypatch, _runtime(tmp_path, "new3", "b"), billed)
    assert plain.rate_limit_status is None, "a session billed to a key gave its limit"


def test_a_new_runtime_knows_its_accounts_limit_before_it_connects(tmp_path,
                                                                   monkeypatch, now):
    """So the open's look at the transcript sees it, as a live report."""
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400)
    monkeypatch.setattr(server, "config", parse_args([]))
    monkeypatch.setattr(server, "runtimes", {"sib": sib})
    seen: dict = {}

    class _Br:
        def __init__(self, st):
            self.st = st

        async def start(self):
            seen["stopped"] = is_rate_limited(self.st)

    async def nothing(*a, **k):
        pass

    monkeypatch.setattr(server, "_new_bridge", lambda cfg, st, bc: _Br(st))
    monkeypatch.setattr(server, "_push_session_list", nothing)
    rt = asyncio.run(server._create_runtime(cwd=str(tmp_path), no_continue=True,
                                            config_dir=str(tmp_path / "b")))
    assert seen == {"stopped": True}
    assert rt.state.rate_limit_resets_at == int(now) + 86400


def test_the_session_pickers_copy_into_another_account_is_told_too(tmp_path):
    """copy_session_tui copies a transcript between accounts by hand."""
    tui = pytest.importorskip("copy_session_tui")      # it needs textual
    a, b = tmp_path / "acct-a", tmp_path / "acct-b"
    tui.note_arrival(SID, a, b)
    assert session.arrived_at(SID, str(b)) is not None
    tui.note_arrival("22222222-2222-2222-2222-222222222222", a, a)
    assert session.arrived_at("22222222-2222-2222-2222-222222222222", str(a)) is None
