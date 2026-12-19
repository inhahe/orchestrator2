"""Every session tab says when a ⟳ Restart is under way.

A turn started while one is under way is cut off when the new server takes
over, and Restart lives in the lobby: until 2026-12-18 only lobby tabs knew
one was happening.  So the hub's notice of its last restart
(``server._restart_notice``, which every lobby is told) reaches every
session's tabs too, as a short hint in their status snapshot
(``status_update``'s ``restart``, ``server._restart_hint``): pushed when it
changes, and in the snapshot a tab is sent as it attaches or resumes, and
by the ticker after.  One under way says a turn started now may be cut
off; one called off says why, briefly -- the lobby's band keeps the whole
notice; the new server's "Restarted" is no hint, its tabs having reloaded
onto it.  The page's side is ``tests/session_restart_hint.test.js``.
"""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server                                        # noqa: E402
import ws_channel                                    # noqa: E402
from hubkit import FakeWS                            # noqa: E402

HINT = ("Restarting the server… a turn started now may be cut off when the new "
        "one takes over.")
UNDER_WAY = {"state": "starting", "text": HINT}


@pytest.fixture
def rt(hub, monkeypatch):
    """The hub's one session (conftest's ``hub``), no lobby open, and no
    picker; ``api_restart`` asked of it starts no replacement unless a test
    says how."""
    monkeypatch.setattr(server, "lobby_clients", set())
    monkeypatch.setattr(server, "_lobby_watchers", set())
    monkeypatch.setattr(server, "_picker_mode", False)
    monkeypatch.setattr(sys, "argv", ["server.py"])
    return hub


def _tab(rt):
    """A tab open on *rt*'s session."""
    ws = FakeWS()
    rt.add_client(ws)
    return ws


def _hints(ws):
    """What *ws* was told of a restart, snapshot by snapshot, in order: a
    status_update without the key says nothing of it."""
    return [m["restart"] for m in ws.sent
            if m.get("type") == "status_update" and "restart" in m]


def _restart_ending(monkeypatch, end, during=None):
    """Have the hand-over (_restart_in_place) end as *end* says -- called
    with nothing, it returns the answer -- having first awaited *during*,
    if given, while the restart is under way."""
    async def restart(port, popen, *, launch):
        if during is not None:
            await during()
        return end()

    monkeypatch.setattr(server, "_restart_in_place", restart)


def _called_off(why="the new server did not say it was ready within 120 s"):
    return lambda: server._restart_called_off(8420, why, started=True)


def test_a_restart_under_way_reaches_an_open_session_tab(rt, monkeypatch):
    """At once, before the replacement is started, and with no lobby open
    anywhere: the push is not the session list's."""
    tab = _tab(rt)
    seen = []

    async def during():
        seen.append(list(_hints(tab)))

    _restart_ending(monkeypatch, lambda: {"ok": True}, during)
    asyncio.run(server.api_restart())
    assert seen == [[UNDER_WAY]], seen
    # A restart that goes through stays under way until the hub leaves, its
    # tabs reloading onto the new server (server_restart).
    assert _hints(tab) == [UNDER_WAY]
    assert server._restart_hint() == UNDER_WAY


def test_a_session_tab_that_connects_meanwhile_is_told_too(rt, monkeypatch):
    """With the snapshot a tab is sent as it attaches, and the one a tab
    whose socket dropped is sent as it resumes."""
    late, resumed = FakeWS(), FakeWS()
    resumed.query_params = {}

    async def during():
        await server._attach_ws(late, rt)
        ws_channel.register(resumed)
        try:
            await server._resume_ws(resumed, rt, [])
            await asyncio.sleep(0.05)       # its channel's writer
        finally:
            ws_channel.unregister(resumed)

    _restart_ending(monkeypatch, _called_off(), during)
    asyncio.run(server.api_restart())
    assert _hints(late)[0] == UNDER_WAY, late.sent
    assert _hints(resumed)[0] == UNDER_WAY, resumed.sent


def test_the_ticker_says_it_and_sends_again_when_it_changes(rt):
    """The two-second snapshot carries it -- None for nothing to say, not
    missing, which the page reads as a hub of before -- and one that
    changed is sent though nothing else did."""
    tab = _tab(rt)

    async def go():
        await server._tick_runtime(rt)
        server._new_restart_notice("starting", server._RESTART_STARTING)
        await server._tick_runtime(rt)
        await server._tick_runtime(rt)          # nothing changed: not sent

    asyncio.run(go())
    assert _hints(tab) == [None, UNDER_WAY], tab.sent


def test_a_restart_called_off_says_why_briefly_then_clears(rt, monkeypatch):
    """Pushed at once; and once _RESTART_HINT_SECS have gone by, by the
    event loop's clock, the ticker's next snapshot says nothing -- the
    lobby's band keeps the notice until it is dismissed."""
    tab = _tab(rt)
    _restart_ending(monkeypatch, _called_off())
    answer = asyncio.run(server.api_restart())
    error = ("Restart called off: the new server did not say it was ready within 120 s. "
             "This server goes on serving port 8420.")
    assert answer["error"] == error
    assert _hints(tab) == [UNDER_WAY, {"state": "called_off", "text": error}], tab.sent

    server._restart_notice["since"] -= server._RESTART_HINT_SECS - 5
    asyncio.run(server._tick_runtime(rt))
    assert _hints(tab)[-1]["state"] == "called_off", "cleared before its time"
    server._restart_notice["since"] -= 10
    asyncio.run(server._tick_runtime(rt))
    assert _hints(tab)[-1] is None, tab.sent[-1]
    # ...while every lobby still has it, to dismiss.
    assert server._restart_notice_payload()["state"] == "called_off"


def test_its_time_is_the_event_loops(rt, monkeypatch):
    """A wall clock put back keeps it no longer."""
    server._restart_called_off(8420, "made up")
    since = server._restart_notice["since"]
    monkeypatch.setattr(server.time, "time", lambda: 0.0)
    monkeypatch.setattr(server.time, "monotonic",
                        lambda: since + server._RESTART_HINT_SECS + 1)
    assert server._restart_hint() is None


def test_one_dismissed_in_a_lobby_goes_from_every_session_tab(rt):
    tab = _tab(rt)
    notice = server._restart_called_off(8420, "made up")["restart"]
    assert server._restart_hint()["state"] == "called_off"
    asyncio.run(server._handle_lobby_message(
        FakeWS(), {"type": "dismiss_restart_notice", "id": notice["id"]}))
    assert _hints(tab) == [None], tab.sent


def test_the_hint_is_short(rt):
    """It rides the snapshot every session's tabs are sent: a replacement's
    long reason is cut, shorter than the lobby's notice."""
    server._restart_called_off(8420, "x" * 5000)
    text = server._restart_hint()["text"]
    assert len(text) == server._RESTART_HINT_CHARS < server._RESTART_NOTICE_CHARS
    assert text.startswith("Restart called off: xxx") and text.endswith("…")


def test_the_new_server_gives_no_hint(rt):
    """Its "Restarted" is for the lobbies; the old hub's tabs, reloaded onto
    it, have nothing to be warned of."""
    async def go():
        server._say_restarted()
        return server._restart_hint()

    assert asyncio.run(go()) is None
    assert server._restart_notice["state"] == "restarted"


@pytest.mark.parametrize("before", ["called_off", "expired", None])
def test_a_restart_refused_gives_the_tabs_back_what_they_had(rt, monkeypatch, before):
    """Refused inside the lock (the hub exiting): the notice of before is
    put back, and every session tab is told -- not left under way."""
    if before == "called_off":
        server._restart_called_off(8420, "the earlier")
    elif before == "expired":
        server._restart_called_off(8420, "the earlier")
        server._restart_notice["since"] -= server._RESTART_HINT_SECS + 1
    tab = _tab(rt)
    _restart_ending(monkeypatch, lambda: {
        "ok": False, "error": "Not restarted: this server is shutting down."})
    asyncio.run(server.api_restart())
    told = _hints(tab)
    assert told[0] == UNDER_WAY and len(told) == 2, told
    if before == "called_off":
        assert told[-1] == {"state": "called_off", "text": (
            "Restart called off: the earlier. This server goes on serving port 8420.")}
    else:
        assert told[-1] is None


def test_a_tab_that_cannot_be_told_stops_nothing(rt, monkeypatch):
    """One session's tabs failing to be sent it: the others are told, and
    the restart goes on."""
    from session_runtime import SessionRuntime
    from state import State
    other = SessionRuntime(config=rt.config, state=State(), rid="R2")
    server.runtimes["R2"] = other
    good = _tab(other)

    async def broken(msg, **kw):
        raise RuntimeError("made up")

    monkeypatch.setattr(rt, "broadcast", broken)
    _tab(rt)
    started = []
    _restart_ending(monkeypatch, lambda: started.append(1) or {"ok": True})
    asyncio.run(server.api_restart())
    assert started == [1]
    assert _hints(good) == [UNDER_WAY]


def test_a_session_not_yet_made_is_passed_over(rt, caplog):
    """A runtime with no state yet -- the default one of a hub waiting in its
    picker -- has no snapshot to send: no error in the log for it."""
    from session_runtime import SessionRuntime
    bare = SessionRuntime(config=None, state=None, rid="R0")
    server.runtimes["R0"] = bare
    _tab(bare)
    tab = _tab(rt)
    asyncio.run(server._tell_tabs_of_restart())
    assert not [r for r in caplog.records if r.levelname == "ERROR"], caplog.text
    assert _hints(tab) == [None]


def test_the_lobbies_are_not_sent_its_clock(rt):
    """The notice keeps when it was made by the event loop's clock, for the
    hint; a lobby is sent what it draws."""
    server._restart_called_off(8420, "made up")
    assert set(server._restart_notice_payload()) == {
        "id", "state", "at", "message", "detail", "when"}
