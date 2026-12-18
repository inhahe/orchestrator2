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
account: the limits it saw its sessions stopped by, kept per account and
window (``server._account_limits``) until they reset or a session they would
stop says otherwise, shown on a session whose own word is older
(``State.account_limit``, ``state.shown_account_limit``) and never acted on.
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
from state import (apply_rate_limit_info, busy_state, in_bg_wait,  # noqa: E402
                   init_state_from_config, is_rate_limited, shown_account_limit,
                   state_to_status_dict)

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


def test_a_copy_over_a_moved_session_does_not_keep_its_record(tmp_path):
    """The session picker can copy over a session; what it records is the
    new transcript's, not the old one's."""
    a, b = _acct(tmp_path, "a"), _acct(tmp_path, "b")
    session.note_copy(SID, SRC, a, b, at=1000.0)
    session.note_copy(SID, "33333333-3333-3333-3333-333333333333", b, b)
    assert session.account_stints(SID, b) == []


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
             utils=None, model="claude-opus-5-5"):
    argv = ["--cwd", str(tmp_path), "--config-dir", str(tmp_path / account)]
    cfg = parse_args(argv)
    if api_key:
        import dataclasses
        cfg = dataclasses.replace(cfg, api_key=api_key)
    st = init_state_from_config(cfg)
    st.model = model
    if until is not None:
        st.rate_limit_status = "rejected"
        st.rate_limit_resets_at = until
        st.rate_limit_type = kind
        st.rate_limit_hit_at = until - 7 * 86400
        st.rate_limit_overage_resets_at = until - 3600
    st.rate_limit_utils.update(utils or {})
    return SessionRuntime(config=cfg, state=st, rid=rid)


@pytest.fixture(autouse=True)
def _no_limits_seen(monkeypatch):
    monkeypatch.setattr(server, "_account_limits", {})
    monkeypatch.setattr(server, "_account_limits_over", {})


def _seen(monkeypatch, *rts):
    """Make *rts* the hub's sessions and let it look; the first one's State."""
    monkeypatch.setattr(server, "runtimes", {r.rid: r for r in rts})
    server._refresh_account_limits()
    return rts[0].state


def test_a_session_opened_on_a_stopped_account_says_so(tmp_path, monkeypatch, now):
    until = int(now) + 86400
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"),
               _runtime(tmp_path, "sib", "b", until=until,
                        utils={"seven_day": 1.0, "five_hour": 0.4}))
    assert shown_account_limit(st) == {"resets_at": until, "kind": "seven_day",
                                       "at": until - 7 * 86400,
                                       "utils": {"seven_day": 1.0, "five_hour": 0.4}}
    assert busy_state(st)[0].startswith("rate limited · resets")
    st.is_subscription = True
    status = state_to_status_dict(st, parse_args([]))
    assert status["busy_class"] == "error"
    assert status["rate_limits"]["7d"]["percent_used"] == 100.0, "no figures shown"
    # Shown, not its own: nothing reads it as what stopped this session.
    assert st.rate_limit_status is None and not is_rate_limited(st)


def test_another_accounts_limit_is_not_taken(tmp_path, monkeypatch, now):
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"),
               _runtime(tmp_path, "old", "a", until=int(now) + 86400))
    assert shown_account_limit(st) is None


def test_a_limit_that_has_reset_is_not_taken(tmp_path, monkeypatch, now):
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"),
               _runtime(tmp_path, "sib", "b", until=int(now) - 60))
    assert shown_account_limit(st) is None


def test_the_limit_that_holds_longest_is_taken(tmp_path, monkeypatch, now):
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"),
               _runtime(tmp_path, "s1", "b", until=int(now) + 3600, kind="five_hour"),
               _runtime(tmp_path, "s2", "b", until=int(now) + 86400),
               _runtime(tmp_path, "s4", "b", until=int(now) + 7200),
               _runtime(tmp_path, "s3", "b", until=int(now) + 600, kind="five_hour"))
    assert shown_account_limit(st)["resets_at"] == int(now) + 86400


def test_no_plan_limit_for_or_from_a_session_on_an_api_key(tmp_path,
                                                           monkeypatch, now):
    keyed = _seen(monkeypatch, _runtime(tmp_path, "new", "b", api_key="sk-x"),
                  _runtime(tmp_path, "sib", "b", until=int(now) + 86400))
    assert keyed.account_limit is None, "an API key is no plan's"
    server._account_limits.clear()
    billed = _runtime(tmp_path, "sib3", "b", until=int(now) + 86400)
    billed.state.api_key_source = "ANTHROPIC_API_KEY"   # its CLI said so
    plain = _seen(monkeypatch, _runtime(tmp_path, "new3", "b"), billed)
    assert plain.account_limit is None, "a session billed to a key gave its limit"


def test_a_models_weekly_limit_stops_only_that_model(tmp_path, monkeypatch, now):
    opus_limit = _runtime(tmp_path, "sib", "b", until=int(now) + 86400,
                          kind="seven_day_opus")
    sonnet = _seen(monkeypatch, _runtime(tmp_path, "s", "b", model="claude-sonnet-4-5"),
                   opus_limit)
    assert shown_account_limit(sonnet) is None, "an Opus limit on a Sonnet session"
    opus = _seen(monkeypatch, _runtime(tmp_path, "o", "b"), opus_limit)
    assert shown_account_limit(opus) is not None
    # A copy /move made on a hub run without --model: the CLI's default may
    # well be Opus, and a blank would hide a real limit.
    unknown = _seen(monkeypatch, _runtime(tmp_path, "u", "b", model=None), opus_limit)
    assert shown_account_limit(unknown) is not None


def test_it_outlives_the_session_that_reported_it(tmp_path, monkeypatch, now):
    """The idle teardown closes a session stopped by a limit with no tab: the
    account is no less stopped."""
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400)
    new = _runtime(tmp_path, "new", "b")
    _seen(monkeypatch, new, sib)
    st = _seen(monkeypatch, new)                    # sib is gone
    assert shown_account_limit(st)["resets_at"] == int(now) + 86400


def test_it_goes_when_a_session_it_would_stop_answers_after_it(
        tmp_path, monkeypatch, now):
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400,
                   utils={"seven_day": 1.0})
    other = _runtime(tmp_path, "other", "b")
    new = _runtime(tmp_path, "new", "b")
    st = _seen(monkeypatch, new, sib, other)
    assert shown_account_limit(st) is not None
    # Its CLI reporting the limit again is no answer.
    sib.state.rate_limit_seen_at = sib.state.rate_limit_hit_at + 60
    _seen(monkeypatch, new, sib, other)
    assert shown_account_limit(st) is not None, "a later rejection ended it"
    # An answer from before the limit was hit says nothing about it.
    other.state.rate_limit_status = "allowed"
    other.state.rate_limit_seen_at = sib.state.rate_limit_hit_at - 60
    _seen(monkeypatch, new, sib, other)
    assert shown_account_limit(st) is not None, "an older word dropped it"
    # The one that held it answers: the limit is over.
    sib.state.rate_limit_status = "allowed"
    sib.state.rate_limit_seen_at = now
    _seen(monkeypatch, new, sib, other)
    assert shown_account_limit(st) is None and server._account_limits == {}


def test_an_answer_on_another_model_does_not_end_a_models_limit(
        tmp_path, monkeypatch, now):
    opus_limit = _runtime(tmp_path, "sib", "b", until=int(now) + 86400,
                          kind="seven_day_opus")
    sonnet = _runtime(tmp_path, "s", "b", model="claude-sonnet-4-5")
    sonnet.state.rate_limit_status = "allowed"
    sonnet.state.rate_limit_seen_at = now
    sonnet.state.rate_limit_seen_model = "claude-sonnet-4-5"
    st = _seen(monkeypatch, _runtime(tmp_path, "o", "b"), opus_limit, sonnet)
    assert shown_account_limit(st) is not None


def test_its_own_newer_word_outranks_it(tmp_path, monkeypatch, now):
    """The review's case: the model answered, so this session is not
    stopped, whatever the other session holds -- on this tick and the next."""
    from claude_agent_sdk import AssistantMessage, TextBlock
    br, st, _ = _bridge(tmp_path, monkeypatch)
    new = SessionRuntime(config=br.config, state=st, rid="new")
    sib = _runtime(tmp_path, "sib", "acct-b", until=int(now) + 86400)
    _seen(monkeypatch, new, sib)
    assert shown_account_limit(st) is not None
    assert br._note_assistant_message(AssistantMessage(
        content=[TextBlock(text="on it")], model="claude-opus-5-5")) is True
    assert shown_account_limit(st) is None
    _seen(monkeypatch, new, sib)
    assert shown_account_limit(st) is None, "the next tick showed it again"
    assert st.rate_limit_status == "allowed"


def test_its_own_report_of_the_limit_begins_here(tmp_path, monkeypatch, now):
    """Its CLI reports the limit: its own rejection, its own time and bell."""
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"),
               _runtime(tmp_path, "sib", "b", until=int(now) + 86400))
    st.bell_events = {"rate-hit"}
    before = time.time()
    apply_rate_limit_info(st, {"status": "rejected", "resets_at": int(now) + 7200,
                               "rate_limit_type": "five_hour"})
    assert is_rate_limited(st) and st.rate_limit_hit_at >= before
    assert st.pending_bell == "rate-hit"
    assert shown_account_limit(st) is None, "its own limit is the one shown"


def test_nothing_resumes_on_another_sessions_limit(tmp_path, monkeypatch, now):
    """No resume, no hint: it did not stop this session."""
    _write(tmp_path / f"{SID}.jsonl", [_prompt("go", now - 900)])
    br, st, sent = _bridge(tmp_path, monkeypatch, "--resume-after-limit")
    sib = _runtime(tmp_path, "sib", "acct-b", until=int(now) + 86400)
    _seen(monkeypatch, SessionRuntime(config=br.config, state=st, rid="new"), sib)
    assert shown_account_limit(st) is not None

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


def test_nor_does_it_keep_the_bell_for_a_finished_task_from_ringing(
        tmp_path, monkeypatch, now):
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"),
               _runtime(tmp_path, "sib", "b", until=int(now) + 86400))
    assert shown_account_limit(st) is not None
    assert in_bg_wait(st), "a session only shown its account's limit is not stopped"


def test_its_own_transcripts_limit_is_its_own(tmp_path, monkeypatch, now):
    """Opened with its own limit at the end of its transcript: that is the one
    it was stopped by, at its own time, and the one shown."""
    _stopped_copy(tmp_path, now, arrived=False)
    br, st, sent = _bridge(tmp_path, monkeypatch)
    sib = _runtime(tmp_path, "sib", "acct-b", until=int(now) + 3600, kind="five_hour")
    _seen(monkeypatch, SessionRuntime(config=br.config, state=st, rid="new"), sib)
    try:
        _open(br)
        assert is_rate_limited(st) and st.rate_limit_resets_at == int(now) + 86400
        assert st.rate_limit_hit_at == pytest.approx(now - 800, abs=1)
        assert busy_state(st)[0].startswith("rate limited")
    finally:
        br._cancel_limit_resume(forget=False)


def test_a_new_runtime_knows_its_accounts_limit_as_it_opens(tmp_path,
                                                           monkeypatch, now):
    """So the first status a tab is sent shows it."""
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400)
    monkeypatch.setattr(server, "config", parse_args(["--model", "claude-opus-5-5"]))
    monkeypatch.setattr(server, "runtimes", {"sib": sib})
    seen: dict = {}

    class _Br:
        def __init__(self, st):
            self.st = st

        async def start(self):
            seen["shown"] = shown_account_limit(self.st) is not None

    async def nothing(*a, **k):
        pass

    monkeypatch.setattr(server, "_new_bridge", lambda cfg, st, bc: _Br(st))
    monkeypatch.setattr(server, "_push_session_list", nothing)
    rt = asyncio.run(server._create_runtime(cwd=str(tmp_path), no_continue=True,
                                            config_dir=str(tmp_path / "b")))
    assert seen == {"shown": True}
    assert shown_account_limit(rt.state)["resets_at"] == int(now) + 86400


def test_the_ticker_keeps_it_current(tmp_path, monkeypatch, now):
    """Every pass, viewers or not: the session list shows its state too."""
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400)
    new = _runtime(tmp_path, "new", "b")
    monkeypatch.setattr(server, "runtimes", {"sib": sib, "new": new})
    monkeypatch.setattr(server, "_hub_going", False)
    monkeypatch.setattr(server, "_lobby_targets", lambda: set())
    naps = []

    async def nap(_s):
        naps.append(_s)
        if len(naps) > 1:
            server._hub_going = True

    monkeypatch.setattr(server.asyncio, "sleep", nap)
    asyncio.run(server._status_ticker())
    assert shown_account_limit(new.state) is not None


def test_a_limit_that_has_reset_is_forgotten(tmp_path, monkeypatch, now):
    """The session that held it may be long closed."""
    server._account_limits["k"] = {"five_hour": {
        "resets_at": int(now) - 1, "kind": "five_hour", "at": now - 3600,
        "utils": {}}}
    _seen(monkeypatch, _runtime(tmp_path, "new", "b"))
    assert server._account_limits == {}


def test_a_limit_past_its_reset_is_not_shown_before_the_next_tick(tmp_path, now):
    st = _runtime(tmp_path, "new", "b").state
    st.account_limit = {"resets_at": int(now) - 1, "kind": "five_hour",
                        "at": now - 3600, "utils": {}}
    assert shown_account_limit(st) is None


def test_another_accounts_answer_does_not_end_it(tmp_path, monkeypatch, now):
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400)
    elsewhere = _runtime(tmp_path, "el", "a")
    elsewhere.state.rate_limit_status = "allowed"
    elsewhere.state.rate_limit_seen_at = now
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"), sib, elsewhere)
    assert shown_account_limit(st) is not None


def test_its_cli_saying_it_is_not_stopped_outranks_it(tmp_path, monkeypatch, now):
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"),
               _runtime(tmp_path, "sib", "b", until=int(now) + 86400))
    apply_rate_limit_info(st, {"status": "allowed", "rate_limit_type": "seven_day"})
    assert shown_account_limit(st) is None


def test_a_login_forgets_the_old_logins_limits(tmp_path, monkeypatch, now):
    """A /login can put another account in the same config dir."""
    sib = _runtime(tmp_path, "sib", "b", until=int(now) + 86400)
    new = _runtime(tmp_path, "new", "b")
    st = _seen(monkeypatch, new, sib)
    assert server._account_limits
    sib.state.rate_limit_status = None              # the login reset its State
    asyncio.run(server._propagate_login_to_siblings(
        sib, str(tmp_path / "b"), {"email": "x@example.invalid"}))
    assert server._account_limits == {}
    _seen(monkeypatch, new, sib)
    assert shown_account_limit(st) is None


def test_a_login_takes_the_shown_limit_off_at_once(tmp_path, monkeypatch, now):
    """Not shown in the status sent as the sign-in completes, before the hub
    looks again: it was the old login's."""
    from state import reset_rate_limit
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"),
               _runtime(tmp_path, "sib", "b", until=int(now) + 86400))
    assert shown_account_limit(st) is not None
    reset_rate_limit(st)
    assert shown_account_limit(st) is None


# -- The third review's cases ---------------------------------------------------

def test_a_limit_shown_over_stays_over_after_the_session_that_said_so_closes(
        tmp_path, monkeypatch, now):
    """Nothing re-tests a stopped session: its old rejection must not bring
    back a limit another session has since shown to be over."""
    holder = _runtime(tmp_path, "holder", "b", until=int(now) + 86400)
    answered = _runtime(tmp_path, "answered", "b")
    answered.state.rate_limit_status = "allowed"
    answered.state.rate_limit_seen_at = now
    answered.state.rate_limit_seen_model = "claude-opus-5-5"
    new = _runtime(tmp_path, "new", "b")
    _seen(monkeypatch, new, holder, answered)
    st = _seen(monkeypatch, new, holder)            # the answering one closed
    assert shown_account_limit(st) is None
    assert server._account_limits == {}


def test_a_rejection_after_that_is_recorded_again(tmp_path, monkeypatch, now):
    holder = _runtime(tmp_path, "holder", "b", until=int(now) + 86400)
    answered = _runtime(tmp_path, "answered", "b")
    answered.state.rate_limit_status = "allowed"
    answered.state.rate_limit_seen_at = now - 60
    new = _runtime(tmp_path, "new", "b")
    _seen(monkeypatch, new, holder, answered)
    assert server._account_limits == {}
    holder.state.rate_limit_seen_at = now           # its CLI said so again
    st = _seen(monkeypatch, new, holder)
    assert shown_account_limit(st) is not None


def test_an_answer_on_another_model_is_no_word_on_a_models_limit(
        tmp_path, monkeypatch, now):
    """A session that answered on Sonnet, then switched to Opus: its answer
    neither ends the weekly Opus limit nor hides it from its own bar."""
    opus_limit = _runtime(tmp_path, "sib", "b", until=int(now) + 86400,
                          kind="seven_day_opus")
    d = _runtime(tmp_path, "d", "b")                # now on Opus
    d.state.rate_limit_status = "allowed"
    d.state.rate_limit_seen_at = now
    d.state.rate_limit_seen_model = "claude-sonnet-4-5"
    st = _seen(monkeypatch, d, opus_limit)
    assert shown_account_limit(st) is not None
    assert server._account_limits


def test_its_answers_on_a_key_say_nothing_of_the_plan(tmp_path, now):
    """Back on the plan after turns billed to a key: what it said then was
    about the key."""
    from state import apply_api_key_source
    st = _runtime(tmp_path, "k", "b").state
    apply_api_key_source(st, "ANTHROPIC_API_KEY", str(tmp_path / "b"))
    st.rate_limit_status, st.rate_limit_seen_at = "allowed", now
    apply_api_key_source(st, "none", str(tmp_path / "b"))
    assert st.rate_limit_status is None and st.rate_limit_seen_at is None


def test_of_two_reports_of_one_window_the_later_is_kept(tmp_path, monkeypatch, now):
    """Same reset, so the order the sessions are listed in must not decide."""
    until = int(now) + 3600
    stale = _runtime(tmp_path, "stale", "b", until=until, kind="five_hour")
    stale.state.rate_limit_hit_at = now - 600
    fresh = _runtime(tmp_path, "fresh", "b", until=until, kind="five_hour",
                     utils={"five_hour": 1.0})
    fresh.state.rate_limit_hit_at = now - 10
    answered = _runtime(tmp_path, "answered", "b")
    answered.state.rate_limit_status = "allowed"
    answered.state.rate_limit_seen_at = now - 300   # between the two
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"), stale, fresh, answered)
    assert shown_account_limit(st) is not None
    assert st.account_limit["utils"] == {"five_hour": 1.0}


def test_its_figures_follow_the_session_that_holds_it(tmp_path, monkeypatch, now):
    holder = _runtime(tmp_path, "holder", "b", until=int(now) + 86400)
    new = _runtime(tmp_path, "new", "b")
    st = _seen(monkeypatch, new, holder)
    assert st.account_limit["utils"] == {}
    holder.state.rate_limit_utils["seven_day"] = 1.0
    _seen(monkeypatch, new, holder)
    assert st.account_limit["utils"] == {"seven_day": 1.0}


def test_a_limit_of_no_known_time_is_taken_as_seen_now(tmp_path, monkeypatch, now):
    """A transcript's limit record with no timestamp: not older than every
    word any session ever said."""
    holder = _runtime(tmp_path, "holder", "b", until=int(now) + 86400)
    holder.state.rate_limit_hit_at = None
    old = _runtime(tmp_path, "old", "b")
    old.state.rate_limit_status = "allowed"
    old.state.rate_limit_seen_at = now - 86400
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"), holder, old)
    assert shown_account_limit(st) is not None


def test_an_answer_that_hides_the_account_limit_refreshes_the_bar(
        tmp_path, monkeypatch, now):
    """Its status was "allowed" already, from before the limit was hit."""
    from claude_agent_sdk import AssistantMessage, TextBlock
    br, st, _ = _bridge(tmp_path, monkeypatch)
    st.rate_limit_status, st.rate_limit_seen_at = "allowed", now - 86400 * 7
    sib = _runtime(tmp_path, "sib", "acct-b", until=int(now) + 86400)
    _seen(monkeypatch, SessionRuntime(config=br.config, state=st, rid="new"), sib)
    assert shown_account_limit(st) is not None
    assert br._note_assistant_message(AssistantMessage(
        content=[TextBlock(text="on it")], model="claude-opus-5-5")) is True
    assert br._note_assistant_message(AssistantMessage(
        content=[TextBlock(text="still")], model="claude-opus-5-5")) is False


def test_a_login_during_its_broadcasts_leaves_nothing_of_the_old_login(
        tmp_path, monkeypatch, now):
    """A status tick may run while it tells each sibling, before the next is
    reset: the old login's limit must not be recorded again from that one."""
    origin = _runtime(tmp_path, "origin", "b")
    first = _runtime(tmp_path, "first", "b", until=int(now) + 86400)
    second = _runtime(tmp_path, "second", "b", until=int(now) + 86400)

    async def tick_meanwhile(_msg):
        server._refresh_account_limits()

    first.broadcast = tick_meanwhile
    _seen(monkeypatch, origin, first, second)
    asyncio.run(server._propagate_login_to_siblings(
        origin, str(tmp_path / "b"), {"email": "x@example.invalid"}))
    assert server._account_limits == {}


def test_a_runtimes_account_is_worked_out_once(tmp_path, monkeypatch, now):
    calls = []
    real = server.account_key

    def counting(cfg_dir):
        calls.append(cfg_dir)
        return real(cfg_dir)

    monkeypatch.setattr(server, "account_key", counting)
    rts = (_runtime(tmp_path, "a", "b"), _runtime(tmp_path, "c", "b"))
    _seen(monkeypatch, *rts)
    _seen(monkeypatch, *rts)
    assert len(calls) == 2


def test_a_failed_look_does_not_stop_a_session_opening(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "config", parse_args([]))
    monkeypatch.setattr(server, "runtimes", {})
    started = []

    class _Br:
        async def start(self):
            started.append(True)

    async def nothing(*a, **k):
        pass

    def broken():
        raise RuntimeError("a State nobody expected")

    monkeypatch.setattr(server, "_new_bridge", lambda cfg, st, bc: _Br())
    monkeypatch.setattr(server, "_push_session_list", nothing)
    monkeypatch.setattr(server, "_refresh_account_limits", broken)
    asyncio.run(server._create_runtime(cwd=str(tmp_path), no_continue=True))
    assert started == [True]


def test_a_record_that_cannot_be_removed_does_not_break_the_copy(tmp_path,
                                                                monkeypatch):
    """Neither removed nor emptied in place (file_replace.remove raises, a
    reader holding it sharing nothing): logged, and the copy goes on."""
    _acct(tmp_path, "a")
    b = _acct(tmp_path, "b")

    def refused(path):
        raise PermissionError("held open by a reader sharing nothing")

    monkeypatch.setattr(session, "remove", refused)
    session.note_copy(SID, SRC, b, b)               # no raise


def test_the_clis_word_names_no_model_so_ends_no_models_limit(
        tmp_path, monkeypatch, now):
    """Its "allowed" is for some window; an answer it once had on Opus is not
    carried into it."""
    opus_limit = _runtime(tmp_path, "sib", "b", until=int(now) + 86400,
                          kind="seven_day_opus")
    c = _runtime(tmp_path, "c", "b")
    c.state.rate_limit_seen_model = "claude-opus-5-5"   # answered once, on Opus
    apply_rate_limit_info(c.state, {"status": "allowed", "rate_limit_type": "five_hour"})
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"), opus_limit, c)
    assert shown_account_limit(st) is not None
    assert shown_account_limit(c.state) is not None


def test_an_answer_on_the_model_hides_its_limit(tmp_path, monkeypatch, now):
    from claude_agent_sdk import AssistantMessage, TextBlock
    br, st, _ = _bridge(tmp_path, monkeypatch)
    st.model = "claude-opus-5-5"
    sib = _runtime(tmp_path, "sib", "acct-b", until=int(now) + 86400,
                   kind="seven_day_opus")
    _seen(monkeypatch, SessionRuntime(config=br.config, state=st, rid="new"), sib)
    assert shown_account_limit(st) is not None
    br._note_assistant_message(AssistantMessage(
        content=[TextBlock(text="on it")], model="claude-opus-5-5"))
    assert shown_account_limit(st) is None


def test_a_session_stopped_by_another_window_does_not_end_this_one(
        tmp_path, monkeypatch, now):
    weekly = _runtime(tmp_path, "weekly", "b", until=int(now) + 86400)
    session_limit = _runtime(tmp_path, "five", "b", until=int(now) + 3600,
                             kind="five_hour")
    session_limit.state.rate_limit_seen_at = now      # its CLI said so, later
    st = _seen(monkeypatch, _runtime(tmp_path, "new", "b"), weekly, session_limit)
    assert shown_account_limit(st)["resets_at"] == int(now) + 86400


def test_the_session_pickers_copy_records_where_it_was_too(tmp_path):
    """copy_session_tui copies a transcript between accounts by hand."""
    tui = pytest.importorskip("copy_session_tui")      # it needs textual
    a, b = tmp_path / "acct-a", tmp_path / "acct-b"
    src = a / "projects" / "x" / f"{SRC}.jsonl"
    tui.note_copy(src, SID, a, b)
    assert session.written_elsewhere(SID, str(b)) is not None
    tui.note_copy(src, "22222222-2222-2222-2222-222222222222", a, a)
    assert session.account_stints("22222222-2222-2222-2222-222222222222", str(a)) == []
