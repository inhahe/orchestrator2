"""Every lobby is told what became of the hub's last ⟳ Restart.

Not only the tab whose request got the answer: a tab whose request was
lost (its connection dropped, a phone suspended it, a proxy gave up), and
every other tab, hear why too.  The hub keeps its last restart's notice
(``server._restart_notice``) and every session_list carries it
(``restart``): pushed to every lobby when it changes, and to a lobby that
connects later with its first list.  One under way says so -- why a second
is refused; one called off says why until a lobby dismisses it, which
clears it for all of them.  The page's side is
``tests/lobby_restart_notice.test.js``.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server                                        # noqa: E402
from config import parse_args                        # noqa: E402
from hubkit import FakeWS                            # noqa: E402

STARTING = "Starting the new server… this one serves until it is ready."


@pytest.fixture(autouse=True)
def hub(monkeypatch):
    """A hub with no sessions and no lobbies, its notice none, its session
    list made offline; ``api_restart`` asked of it starts no replacement
    unless a test says how."""
    from state import State
    monkeypatch.setattr(server, "runtimes", {})
    monkeypatch.setattr(server, "lobby_clients", set())
    monkeypatch.setattr(server, "_lobby_watchers", set())
    monkeypatch.setattr(server, "_ws_runtime", {})
    monkeypatch.setattr(server, "_recent_disk_sessions", lambda limit=40: [])
    monkeypatch.setattr(server, "_foreign_holders", lambda: {})
    monkeypatch.setattr(server, "stale_sources", lambda: {"count": 0})
    monkeypatch.setattr(server, "_halts_payload", lambda: None)
    monkeypatch.setattr(sys, "argv", ["server.py"])
    monkeypatch.setattr(server, "config", parse_args([]))
    st = State()
    st.session_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)


def _lists(ws):
    """The session lists *ws* was sent, in order."""
    return [m for m in ws.sent if m.get("type") == "session_list"]


def _told(ws):
    """The restart's notice in the last session list *ws* was sent."""
    lists = _lists(ws)
    assert lists, f"no session_list sent: {ws.sent}"
    return lists[-1]["restart"]


def _lobbies():
    """Two lobbies, neither of which asked for a restart: a tab at the
    lobby, and a tab with the lobby open over its session."""
    landing, watching = FakeWS(), FakeWS()
    server.lobby_clients.add(landing)
    server._lobby_watchers.add(watching)
    return landing, watching


def _restart_ending(monkeypatch, end, seen=None):
    """Have the hand-over (_restart_in_place) end as *end* says -- called
    with nothing, it returns the answer or raises -- having first noted in
    *seen* the notice each lobby had been sent by then."""
    async def restart(port, popen, *, launch):
        if seen is not None:
            seen.extend(_told(ws) for ws in
                        list(server.lobby_clients) + list(server._lobby_watchers))
        return end()

    monkeypatch.setattr(server, "_restart_in_place", restart)


def test_a_restart_under_way_reaches_every_lobby(monkeypatch):
    """Before the replacement is started, every lobby is told one is under
    way: a second user, or the same one on a phone, knows not to restart
    again, and why a second restart is refused."""
    _lobbies()
    seen = []
    _restart_ending(monkeypatch, lambda: {"ok": True}, seen)
    asyncio.run(server.api_restart())
    assert len(seen) == 2
    for notice in seen:
        assert notice["state"] == "starting" and notice["message"] == STARTING, notice
        assert isinstance(notice["id"], int) and notice["when"], notice


def test_a_restart_called_off_reaches_a_lobby_that_did_not_ask(monkeypatch):
    """Pushed at once, the answer carrying the same notice for the tab that
    asked."""
    landing, watching = _lobbies()
    _restart_ending(monkeypatch, lambda: server._restart_called_off(
        8420, "the new server did not say it was ready within 120 s", started=True))
    answer = asyncio.run(server.api_restart())
    error = ("Restart called off: the new server did not say it was ready within 120 s. "
             "This server goes on serving port 8420.")
    assert answer["ok"] is False and answer["error"] == error
    for ws in (landing, watching):
        notice = _told(ws)
        assert notice["state"] == "called_off" and notice["message"] == error, notice
        assert notice["detail"].startswith("What the new server said of it is in "), notice
        assert notice == answer["restart"]


def test_a_lobby_that_connects_after_is_told_too(monkeypatch):
    """With its first list, the quick one a landing tab is painted with as
    much as the full one, and on opening the lobby over its session."""
    _restart_ending(monkeypatch, lambda: server._restart_called_off(8420, "made up"))
    answer = asyncio.run(server.api_restart())

    async def connect():
        landing, watching = FakeWS(), FakeWS()
        await server._enter_lobby(landing)
        await server._handle_lobby_message(watching, {"type": "lobby_watch", "on": True})
        for _ in range(5):                      # the full list, from a task
            await asyncio.sleep(0)
        return landing, watching

    landing, watching = asyncio.run(connect())
    quick = _lists(landing)[0]
    assert quick.get("recent_pending") is True and quick["restart"] == answer["restart"]
    assert _told(landing) == answer["restart"] and _told(watching) == answer["restart"]


def test_a_restart_called_off_in_the_hand_over_itself_tells_every_lobby(monkeypatch):
    """Through _restart_in_place as it is: a replacement that cannot be
    started."""
    from hubkit import ListeningSocket
    landing, _watching = _lobbies()
    monkeypatch.setattr(server, "_listening", (ListeningSocket(),))

    def popen(args, **kw):
        raise OSError("made up: no such interpreter")

    monkeypatch.setattr(subprocess, "Popen", popen)
    answer = asyncio.run(server.api_restart())
    assert answer["error"].startswith("Restart called off: the new server could not be "
                                      "started (made up: no such interpreter).")
    assert _told(landing)["state"] == "called_off"
    assert _told(landing)["message"] == answer["error"]


def test_dismissing_it_clears_it_for_every_lobby(monkeypatch):
    landing, watching = _lobbies()
    _restart_ending(monkeypatch, lambda: server._restart_called_off(8420, "made up"))
    answer = asyncio.run(server.api_restart())
    asyncio.run(server._handle_lobby_message(
        landing, {"type": "dismiss_restart_notice", "id": answer["restart"]["id"]}))
    assert server._restart_notice is None
    assert _told(landing) is None and _told(watching) is None
    # ...and for a lobby that connects after.
    late = FakeWS()
    asyncio.run(server._push_session_list(late))
    assert _told(late) is None


def test_a_dismissal_of_a_notice_since_replaced_leaves_the_newer(monkeypatch):
    """A lobby that dismissed what it was shown, while a newer restart was
    called off: the newer one stays, to be dismissed in turn."""
    landing, _watching = _lobbies()
    first = server._restart_called_off(8420, "the first")["restart"]
    second = server._restart_called_off(8420, "the second")["restart"]
    pushed = len(landing.sent)
    asyncio.run(server._handle_lobby_message(
        landing, {"type": "dismiss_restart_notice", "id": first["id"]}))
    assert server._restart_notice["id"] == second["id"] != first["id"]
    assert len(landing.sent) == pushed, "pushed for nothing changed"


def test_one_under_way_cannot_be_dismissed(monkeypatch):
    """It ends by itself; dismissed, the lobbies would offer Restart again
    while it went on."""
    landing, _watching = _lobbies()
    seen = []

    async def restart(port, popen, *, launch):
        notice = server._restart_notice
        await server._handle_lobby_message(
            landing, {"type": "dismiss_restart_notice", "id": notice["id"]})
        seen.append(server._restart_notice)
        return {"ok": True}

    monkeypatch.setattr(server, "_restart_in_place", restart)
    asyncio.run(server.api_restart())
    assert seen[0] is not None and seen[0]["state"] == "starting"


def test_a_restart_that_goes_through_stays_under_way_until_the_hub_leaves(monkeypatch):
    """Its tabs reload onto the new server (server_restart); until then
    every lobby goes on saying one is under way, and keeps Restart from a
    second."""
    landing, _watching = _lobbies()
    _restart_ending(monkeypatch, lambda: {"ok": True, "message": "restarting", "port": 8420})
    asyncio.run(server.api_restart())
    assert server._restart_notice["state"] == "starting"
    assert _told(landing)["state"] == "starting"


@pytest.mark.parametrize("how", ["refused", "raised"])
def test_a_restart_neither_called_off_nor_going_leaves_the_notice_as_it_was(monkeypatch,
                                                                             how):
    """A restart called off earlier is still what every lobby is told after
    one refused (the hub shutting down) or one that raised (a 500)."""
    landing, _watching = _lobbies()
    earlier = server._restart_called_off(8420, "the earlier")["restart"]

    def end():
        if how == "raised":
            raise RuntimeError("made up")
        return {"ok": False, "error": "Not restarted: this server is shutting down."}

    _restart_ending(monkeypatch, end)
    if how == "raised":
        with pytest.raises(RuntimeError):
            asyncio.run(server.api_restart())
    else:
        asyncio.run(server.api_restart())
        assert _told(landing)["id"] == earlier["id"]
    assert server._restart_notice["id"] == earlier["id"]


def test_a_restart_whose_request_ends_as_it_tells_the_lobbies_leaves_none_under_way(
        monkeypatch):
    """Cancelled as it pushes "under way" to every lobby: left under way, it
    could be neither dismissed nor ended, and every lobby's Restart would
    stay disabled."""
    pushed = []

    async def cancelled():
        pushed.append(server._restart_notice)
        raise asyncio.CancelledError()

    monkeypatch.setattr(server, "_tell_lobbies_of_restart", cancelled)
    monkeypatch.setattr(server, "_restart_in_place",
                        lambda *a, **k: pytest.fail("went on to restart"))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(server.api_restart())
    assert pushed[0]["state"] == "starting" and server._restart_notice is None


def test_a_second_restart_refused_leaves_the_first_under_way(monkeypatch):
    """Refused before it takes the lock: the notice is the first's."""
    async def restart(port, popen, *, launch):
        await asyncio.sleep(0.2)
        return {"ok": True}

    monkeypatch.setattr(server, "_restart_in_place", restart)

    async def go():
        first = asyncio.create_task(server.api_restart())
        await asyncio.sleep(0.05)
        second = await server.api_restart()
        notice = server._restart_notice
        await first
        return second, notice

    second, notice = asyncio.run(go())
    assert second == {"ok": False, "error": "Not restarted: a restart is already under way."}
    assert notice["state"] == "starting"


def test_the_notice_rides_every_session_list_bounded():
    """It is sent to every lobby every two seconds: a replacement's long
    reason is cut."""
    answer = server._restart_called_off(8420, "x" * 5000)
    notice = answer["restart"]
    assert len(notice["message"]) == server._RESTART_NOTICE_CHARS
    assert notice["message"].endswith("…")
    payload = asyncio.run(server._session_list_payload())
    assert payload["restart"] == notice


def test_the_new_server_says_so_for_a_moment(monkeypatch):
    """For _RESTARTED_NOTICE_SECS by the event loop's clock: the wall
    clock put back a day meanwhile keeps it no longer."""
    monkeypatch.setattr(server, "_RESTARTED_NOTICE_SECS", 0.1)

    async def go():
        server._say_restarted()
        said = server._restart_notice_payload()
        monkeypatch.setattr(server.time, "time", lambda: said["at"] - 86400)
        await asyncio.sleep(0.2)
        return said, server._restart_notice_payload()

    said, later = asyncio.run(go())
    assert said["state"] == "restarted" and said["message"] == (
        "Restarted: this is the new server.") and later is None


def test_the_new_servers_notice_is_not_given_back_once_its_time_is_up(monkeypatch):
    """A second restart asked while it showed, and refused after its time
    was up: the notice the refusal gave back was the new server's, and with
    its one expiry gone by, every lobby said "Restarted" until someone
    dismissed it (Opus and Fable reviews of ``e2e3bbc..5c68577``)."""
    monkeypatch.setattr(server, "_RESTARTED_NOTICE_SECS", 0.1)

    async def refused_later(port, popen, *, launch):
        await asyncio.sleep(0.2)
        return {"ok": False, "error": "Not restarted: this server is shutting down."}

    monkeypatch.setattr(server, "_restart_in_place", refused_later)

    async def go():
        server._say_restarted()
        await server.api_restart()
        return server._restart_notice_payload()

    assert asyncio.run(go()) is None


def test_a_notice_given_since_outlasts_the_new_servers(monkeypatch):
    """A restart called off within the minute: its notice stays, however
    old, until a lobby dismisses it."""
    monkeypatch.setattr(server, "_RESTARTED_NOTICE_SECS", 0.1)

    async def go():
        server._say_restarted()
        server._new_restart_notice("called_off", "Restart called off: x.")
        await asyncio.sleep(0.2)
        return server._restart_notice_payload()

    assert asyncio.run(go())["state"] == "called_off"


def test_its_time_is_worded_by_the_hubs_clock_as_it_is_sent(monkeypatch):
    """A notice of yesterday says yesterday's date, not a time of today."""
    server._new_restart_notice("called_off", "Restart called off: x.")
    at = server._restart_notice["at"]
    worded = []
    monkeypatch.setattr(server, "fmt_reset_time", lambda ts: worded.append(ts) or "then")
    assert server._restart_notice_payload()["when"] == "then" and worded == [int(at)]


@pytest.mark.parametrize("quick", [True, False])
def test_a_list_begun_before_the_notice_changed_sends_it_as_it_is_now(monkeypatch, quick):
    """The scans a session list waits on take seconds; the two-second tick's
    list, begun with a restart under way and sent after the restart's own
    push of it called off, would put "under way" back in every lobby, its
    Restart disabled, until the next tick."""
    server._new_restart_notice("starting", STARTING)

    def scan():
        server._restart_called_off(8420, "made up")     # meanwhile
        return {"count": 0}

    monkeypatch.setattr(server, "stale_sources", scan)
    payload = asyncio.run(server._session_list_payload(include_recent=not quick))
    assert payload["restart"]["state"] == "called_off", payload["restart"]


def test_a_hub_with_nothing_to_say_says_so():
    """None, not missing: a page reads a missing ``restart`` as a hub of
    before."""
    payload = asyncio.run(server._session_list_payload(include_recent=False))
    assert "restart" in payload and payload["restart"] is None
    payload = asyncio.run(server._session_list_payload())
    assert "restart" in payload and payload["restart"] is None
