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

Now every copy records which accounts its transcript was written in
(``session.note_copy``), carried copy to copy, and a limit reported in another
account is set aside on every open (``limit_resume.limit_stop_in``'s
``elsewhere``).  What the copy shows instead is what the hub knows of its own
account: a live session there stopped by a limit of its own
(``server._refresh_account_limit``), marked as another session's report, kept
current, and never resumed on.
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
from state import (apply_rate_limit_info, busy_state,  # noqa: E402
                   init_state_from_config, is_rate_limited, state_to_status_dict)

SID = "11111111-2222-3333-4444-555555555555"
SRC = "99999999-2222-3333-4444-555555555555"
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


def _before(t):
    """``elsewhere`` for a session that came into its account at *t*."""
    return lambda at: at is None or at < t


@pytest.fixture
def now():
    return time.time()


# ---------------------------------------------------------------------------
# The transcript: a limit reported in another account is not this one's
# ---------------------------------------------------------------------------

def test_a_limit_reported_in_another_account_is_set_aside(tmp_path, now):
    p = _write(tmp_path / "s.jsonl", [_prompt("go", now - 900),
                                      _limit(now - 800, int(now) + 86400)])
    assert limit_resume.limit_stop_in(p)["resets_at"] == int(now) + 86400
    assert limit_resume.limit_stop_in(p, elsewhere=_before(now - 100)) is None


def test_a_limit_reported_after_it_arrived_is_its_own(tmp_path, now):
    """The copy ran into this account's limit too: that one holds, and from
    when it was hit here -- the old account's report is no part of it."""
    mine = int(now) + 3600
    p = _write(tmp_path / "s.jsonl", [_prompt("go", now - 900),
                                      _limit(now - 800, int(now) + 86400),
                                      _notification(now - 70),
                                      _limit(now - 50, mine, kind="five_hour")])
    stop = limit_resume.limit_stop_in(p, elsewhere=_before(now - 100))
    # Absolute: approx's default is relative, some 30 minutes of epoch time.
    assert stop == {"resets_at": mine, "kind": "five_hour",
                    "hit_at": pytest.approx(now - 50, abs=1)}
    assert limit_resume.limit_stop_in(p)["hit_at"] == pytest.approx(now - 800, abs=1), \
        "without the arrival, the run of reports goes back to the old one"


def test_a_report_of_no_known_time_is_not_taken_for_this_accounts(tmp_path, now):
    p = _write(tmp_path / "s.jsonl", [_prompt("go", now - 900),
                                      _limit(None, int(now) + 86400)])
    assert limit_resume.limit_stop_in(p, elsewhere=_before(now - 100)) is None


def test_a_compact_that_ran_into_the_old_accounts_limit_is_set_aside(tmp_path, now):
    p = _write(tmp_path / "s.jsonl", [_prompt("go", now - 900),
                                      *_failed_compact(now - 800)])
    assert limit_resume.limit_stop_in(p) is not None
    assert limit_resume.limit_stop_in(p, elsewhere=_before(now - 100)) is None


# ---------------------------------------------------------------------------
# Which accounts a copy's transcript was written in
# ---------------------------------------------------------------------------

def _acct(tmp_path, name):
    return str(tmp_path / name)


def test_a_copy_into_another_account_records_where_it_was(tmp_path):
    a, b = _acct(tmp_path, "a"), _acct(tmp_path, "b")
    assert session.written_elsewhere(SID, b) is None, "never moved"
    session.note_copy(SID, SRC, a, b, at=1000.0)
    assert session.account_stints(SID, b) == [{"account": a, "until": 1000.0}]
    elsewhere = session.written_elsewhere(SID, b)
    assert elsewhere(999.0) is True and elsewhere(1001.0) is False
    assert elsewhere(None) is True
    assert session.account_stints(SID, a) == [], "kept in the copy's account"


def test_a_copy_within_an_account_of_one_never_moved_records_nothing(tmp_path):
    a = _acct(tmp_path, "a")
    session.note_copy(SID, SRC, a, a, at=1000.0)
    assert session.account_stints(SID, a) == []
    assert session.written_elsewhere(SID, a) is None


def test_a_copy_of_a_copy_carries_where_it_was_within_the_account(tmp_path):
    """The review's case: moved into .claude, then to another directory there
    before its first prompt.  The old account's limit stays set aside."""
    a, b = _acct(tmp_path, "a"), _acct(tmp_path, "b")
    session.note_copy(SRC, "00000000-0000-0000-0000-000000000000", a, b, at=1000.0)
    session.note_copy(SID, SRC, b, b, at=2000.0)
    assert session.account_stints(SID, b) == [{"account": a, "until": 1000.0}]
    assert session.written_elsewhere(SID, b)(999.0) is True


def test_a_round_trip_keeps_its_own_accounts_limit(tmp_path):
    """A -> B -> A: what was written in A before the first move is A's."""
    a, b = _acct(tmp_path, "a"), _acct(tmp_path, "b")
    session.note_copy(SRC, "00000000-0000-0000-0000-000000000000", a, b, at=1000.0)
    session.note_copy(SID, SRC, b, a, at=2000.0)
    elsewhere = session.written_elsewhere(SID, a)
    assert elsewhere(500.0) is False, "written in A, which it is in again"
    assert elsewhere(1500.0) is True, "written in B"
    assert elsewhere(2500.0) is False, "written here since"


def test_an_unusable_record_is_none(tmp_path):
    a, b = _acct(tmp_path, "a"), _acct(tmp_path, "b")
    session._save_session_record("arrived", SID, {"stints": [{"account": a}]}, b)
    assert session.account_stints(SID, b) == []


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
        session.note_copy(SID, SRC, str(tmp_path / "acct-a"),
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
    server._refresh_account_limit(new)
    return new.state


def test_a_session_opened_on_a_stopped_account_says_so(tmp_path, monkeypatch, now):
    until = int(now) + 86400
    st = _seeded(monkeypatch, _runtime(tmp_path, "new", "b"),
                 _runtime(tmp_path, "sib", "b", until=until,
                          utils={"seven_day": 1.0, "five_hour": 0.4}))
    assert is_rate_limited(st) and st.rate_limit_resets_at == until
    assert st.rate_limit_seeded, "not marked as another session's report"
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


def test_no_plan_limit_for_or_from_a_session_on_an_api_key(tmp_path,
                                                           monkeypatch, now):
    keyed = _seeded(monkeypatch, _runtime(tmp_path, "new", "b", api_key="sk-x"),
                    _runtime(tmp_path, "sib", "b", until=int(now) + 86400))
    assert keyed.rate_limit_status is None, "an API key is no plan's"
    billed = _runtime(tmp_path, "sib3", "b", until=int(now) + 86400)
    billed.state.api_key_source = "ANTHROPIC_API_KEY"   # its CLI said so
    plain = _seeded(monkeypatch, _runtime(tmp_path, "new3", "b"), billed)
    assert plain.rate_limit_status is None, "a session billed to a key gave its limit"


def test_it_goes_when_no_session_on_the_account_is_stopped_any_longer(
        tmp_path, monkeypatch, now):
    """The account's own sessions said the limit is over: so is the report."""
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400, utils={"seven_day": 1.0})
    new = _runtime(tmp_path, "new", "b")
    st = _seeded(monkeypatch, new, sib)
    assert is_rate_limited(st)
    sib.state.rate_limit_status = "allowed"        # its model answered
    sib.state.rate_limit_resets_at = None
    assert server._refresh_account_limit(new) is True
    assert not is_rate_limited(st) and not st.rate_limit_seeded
    assert st.rate_limit_utils == {}, "the report's figures went with it"
    assert server._refresh_account_limit(new) is False, "nothing more to do"


def test_it_follows_what_the_accounts_sessions_say(tmp_path, monkeypatch, now):
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 3600, kind="five_hour")
    new = _runtime(tmp_path, "new", "b")
    st = _seeded(monkeypatch, new, sib)
    assert st.rate_limit_resets_at == int(now) + 3600
    sib.state.rate_limit_resets_at = int(now) + 86400   # the weekly one now
    sib.state.rate_limit_type = "seven_day"
    assert server._refresh_account_limit(new) is True
    assert (st.rate_limit_resets_at, st.rate_limit_type) == (int(now) + 86400, "seven_day")


def test_a_report_is_not_passed_on_from_a_session_that_only_reports_it(
        tmp_path, monkeypatch, now):
    """Or a limit the account's sessions no longer hold would live on in the
    sessions opened afterwards, copied from each other."""
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400)
    first = _runtime(tmp_path, "first", "b")
    assert is_rate_limited(_seeded(monkeypatch, first, sib))
    later = _seeded(monkeypatch, _runtime(tmp_path, "later", "b"), first)
    assert later.rate_limit_status is None


def test_its_own_word_is_not_overwritten(tmp_path, monkeypatch, now):
    own = _runtime(tmp_path, "own", "b")
    own.state.rate_limit_status = "allowed"         # its CLI said so
    st = _seeded(monkeypatch, own, _runtime(tmp_path, "sib", "b", until=int(now) + 86400))
    assert st.rate_limit_status == "allowed" and not st.rate_limit_seeded


def test_its_own_report_replaces_another_sessions(tmp_path, monkeypatch, now):
    """When its CLI reports the limit, the rejection begins here: its own
    time, its own bell."""
    st = _seeded(monkeypatch, _runtime(tmp_path, "new", "b"),
                 _runtime(tmp_path, "sib", "b", until=int(now) + 86400))
    st.bell_events = {"rate-hit"}
    before = time.time()
    apply_rate_limit_info(st, {"status": "rejected", "resets_at": int(now) + 7200,
                               "rate_limit_type": "five_hour"})
    assert not st.rate_limit_seeded
    assert st.rate_limit_hit_at >= before, "the other session's hit time stayed"
    assert st.rate_limit_resets_at == int(now) + 7200
    assert st.pending_bell == "rate-hit"


def test_nothing_resumes_on_another_sessions_report(tmp_path, monkeypatch, now):
    """No resume, no hint: it did not stop this session."""
    _write(tmp_path / f"{SID}.jsonl", [_prompt("go", now - 900)])
    br, st, sent = _bridge(tmp_path, monkeypatch, "--resume-after-limit")
    sib = _runtime(tmp_path, "sib", "acct-b", until=int(now) + 86400)
    monkeypatch.setattr(server, "runtimes",
                        {"new": SessionRuntime(config=br.config, state=st, rid="new"),
                         "sib": sib})
    server._refresh_account_limit(server.runtimes["new"])
    assert is_rate_limited(st) and st.rate_limit_seeded

    async def go():
        await br._after_limit_turn()
        assert br._limit_task is None, "a turn's end armed a resume on it"
        await br.set_resume_after_limit(True)
        assert br._limit_task is None, "/resume-after-limit on armed one on it"
        assert "No usage limit has stopped this session" in br.limit_resume_status()
        st.resume_after_limit = False
        await br._after_limit_turn()

    try:
        asyncio.run(go())
        assert "/resume-after-limit" not in _said(sent), _said(sent)
    finally:
        br._cancel_limit_resume(forget=False)


def test_its_own_transcripts_limit_outranks_another_sessions(tmp_path,
                                                             monkeypatch, now):
    """Opened with its own limit at the end of its transcript: that is the one
    it was stopped by, at its own time."""
    _stopped_copy(tmp_path, now, arrived=False)
    br, st, sent = _bridge(tmp_path, monkeypatch)
    sib = _runtime(tmp_path, "sib", "acct-b", until=int(now) + 3600, kind="five_hour")
    monkeypatch.setattr(server, "runtimes",
                        {"new": SessionRuntime(config=br.config, state=st, rid="new"),
                         "sib": sib})
    server._refresh_account_limit(server.runtimes["new"])
    assert st.rate_limit_seeded
    try:
        _open(br)
        assert not st.rate_limit_seeded
        assert st.rate_limit_resets_at == int(now) + 86400
        assert st.rate_limit_hit_at == pytest.approx(now - 800, abs=1)
    finally:
        br._cancel_limit_resume(forget=False)


def test_the_model_answering_takes_another_sessions_report_away(tmp_path,
                                                               monkeypatch, now):
    from claude_agent_sdk import AssistantMessage, TextBlock
    br, st, _ = _bridge(tmp_path, monkeypatch)
    monkeypatch.setattr(server, "runtimes",
                        {"new": SessionRuntime(config=br.config, state=st, rid="new"),
                         "sib": _runtime(tmp_path, "sib", "acct-b",
                                         until=int(now) + 86400)})
    server._refresh_account_limit(server.runtimes["new"])
    assert st.rate_limit_seeded
    assert br._note_assistant_message(AssistantMessage(
        content=[TextBlock(text="on it")], model="claude-opus-5-5")) is True
    assert not is_rate_limited(st) and not st.rate_limit_seeded


def test_a_new_runtime_knows_its_accounts_limit_before_it_connects(tmp_path,
                                                                   monkeypatch, now):
    """So the open's look at the transcript finds it there."""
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


def test_the_ticker_keeps_it_current_with_or_without_viewers(tmp_path,
                                                            monkeypatch, now):
    """The session list shows a session's state whether or not a tab does."""
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400)
    new = _runtime(tmp_path, "new", "b")
    monkeypatch.setattr(server, "runtimes", {"sib": sib, "new": new})
    assert not new.clients
    asyncio.run(server._tick_runtime(new))
    assert is_rate_limited(new.state)


def test_the_session_pickers_copy_records_where_it_was_too(tmp_path):
    """copy_session_tui copies a transcript between accounts by hand."""
    tui = pytest.importorskip("copy_session_tui")      # it needs textual
    a, b = tmp_path / "acct-a", tmp_path / "acct-b"
    src = a / "projects" / "x" / f"{SRC}.jsonl"
    tui.note_copy(src, SID, a, b)
    assert session.written_elsewhere(SID, str(b)) is not None
    tui.note_copy(src, "22222222-2222-2222-2222-222222222222", a, a)
    assert session.account_stints("22222222-2222-2222-2222-222222222222", str(a)) == []
