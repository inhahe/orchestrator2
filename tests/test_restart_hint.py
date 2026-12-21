"""Every tab says when a ⟳ Restart is under way.

A turn started while one is under way is cut off when the new server takes
over, and Restart lives in the lobby.  So what the hub says of its last
restart (``server._restart_notice``, which every lobby is told) reaches
every tab as a short hint of its own, ``restart_hint {hint}``
(``server._restart_hint``): sent with every attach and resume, and to every
tab whenever it changes -- at once when the notice does, and by the ticker
when one called off has been said long enough.  A message of its own, so
that the status snapshots queued after it for a slow tab, which replace
one another, never replace it.  One under way says a turn started now may
be cut off; one called off says why, briefly -- the lobby's band keeps the
whole notice -- or, if the hub could no longer accept on its port, what to
do, until it is dismissed; the new server's "Restarted" is no hint, its
tabs having reloaded onto it.  The page's side is
``tests/session_restart_hint.test.js``.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server                                        # noqa: E402
import ws_channel                                    # noqa: E402
from hubkit import FakeWS                            # noqa: E402
from session_runtime import SessionRuntime           # noqa: E402
from state import State                              # noqa: E402

HINT = ("Restarting the server… a turn started now may be cut off when the new "
        "one takes over.")
UNDER_WAY = {"state": "starting", "text": HINT}
CALLED_OFF = {"state": "called_off", "text": (
    "Restart called off: made up. This server goes on serving port 8420.")}


@pytest.fixture
def rt(hub, monkeypatch):
    """The hub's one session (conftest's ``hub``), no tab connected, no
    lobby open, and no picker; ``api_restart`` asked of it starts no
    replacement unless a test says how."""
    monkeypatch.setattr(server, "_ws_clients", set())
    monkeypatch.setattr(server, "lobby_clients", set())
    monkeypatch.setattr(server, "_lobby_watchers", set())
    monkeypatch.setattr(server, "_picker_mode", False)
    monkeypatch.setattr(sys, "argv", ["server.py"])
    return hub


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """The hub's clock, made up, and still unless the test moves it: [its
    seconds].  ``server.time`` is replaced, for each test, by the time
    module but for a ``monotonic`` that reads the list (as
    test_restart_handover's ``_a_clock``), so a notice called off is as old
    as the test makes it, however long the test's thread is held up
    between making it and asking for its hint; asyncio's loop, which reads
    the time module's, keeps the real clock, and its sleeps end."""
    now = [0.0]
    monkeypatch.setattr(server, "time",
                        types.SimpleNamespace(**{**vars(time), "monotonic": lambda: now[0]}))
    return now


def _tab(rt, ws=None):
    """A tab connected to the hub and open on *rt*'s session: *ws*, or a
    new FakeWS."""
    ws = ws or FakeWS()
    server._ws_clients.add(ws)
    rt.add_client(ws)
    return ws


def _session(rt, rid):
    """Another session on the hub, sharing *rt*'s config."""
    other = SessionRuntime(config=rt.config, state=State(), rid=rid)
    server.runtimes[rid] = other
    return other


def _hints(ws):
    """What *ws* was told of a restart, hint by hint, in order."""
    return [m["hint"] for m in ws.sent if m.get("type") == "restart_hint"]


class _SlowWS(FakeWS):
    """A tab whose socket takes nothing until ``let_go`` is set: what the
    hub sends it waits in its channel's queue."""

    def __init__(self):
        super().__init__()
        self.let_go = asyncio.Event()

    async def send_text(self, data):
        await self.let_go.wait()
        await super().send_text(data)


def _restart_ending(monkeypatch, end, during=None):
    """Have the hand-over (_restart_in_place) end as *end* says -- called
    with nothing, it returns the answer -- having first awaited *during*,
    if given, while the restart is under way."""
    async def restart(port, popen, *, launch):
        if during is not None:
            await during()
        return end()

    monkeypatch.setattr(server, "_restart_in_place", restart)


def _called_off(why="made up"):
    return lambda: server._restart_called_off(8420, why, started=True)


def _dismiss(notice_id):
    asyncio.run(server._handle_lobby_message(
        FakeWS(), {"type": "dismiss_restart_notice", "id": notice_id}))


def test_a_restart_under_way_reaches_every_open_tab(rt, monkeypatch):
    """At once, before the replacement is started, and with no lobby open
    anywhere: the push is not the session list's."""
    tab, elsewhere = _tab(rt), _tab(_session(rt, "R2"))
    seen = []

    async def during():
        seen.append((list(_hints(tab)), list(_hints(elsewhere))))

    _restart_ending(monkeypatch, lambda: {"ok": True}, during)
    asyncio.run(server.api_restart())
    assert seen == [([UNDER_WAY], [UNDER_WAY])], seen
    # A restart that goes through stays under way until the hub leaves, its
    # tabs reloading onto the new server (server_restart).
    assert _hints(tab) == [UNDER_WAY]
    assert server._restart_hint() == UNDER_WAY


def test_a_session_tab_that_connects_meanwhile_is_told_too(rt, monkeypatch):
    """With the attach, and with the resume of a tab whose socket dropped."""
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
    for ws in (late, resumed):
        assert _hints(ws)[0] == UNDER_WAY, ws.sent


def test_a_tab_is_told_once_of_each_change(rt):
    """Telling the tabs again with nothing changed sends nothing: the
    ticker does it every pass."""
    tab = _tab(rt)

    async def go():
        await server._tell_session_tabs_of_restart()    # nothing to say
        server._new_restart_notice("starting", server._RESTART_STARTING)
        await server._tell_session_tabs_of_restart()
        await server._tell_session_tabs_of_restart()    # nothing changed

    asyncio.run(go())
    assert _hints(tab) == [UNDER_WAY], tab.sent


def test_the_ticker_tells_the_tabs(rt, monkeypatch):
    """Each pass, as it does each session's snapshot: what ends a hint
    called off is no change anything pushes."""
    tab = _tab(rt)
    server._new_restart_notice("starting", server._RESTART_STARTING)

    async def nothing(*a):
        pass

    monkeypatch.setattr(server, "_hub_going", False)
    monkeypatch.setattr(server, "_lobby_targets", lambda: set())
    monkeypatch.setattr(server, "_refresh_account_limits", lambda: None)
    monkeypatch.setattr(server, "_probe_bg_stalls", nothing)
    monkeypatch.setattr(server, "_tick_runtime", nothing)
    naps = []

    async def nap(_s):
        naps.append(_s)
        if len(naps) > 1:
            server._hub_going = True

    monkeypatch.setattr(server.asyncio, "sleep", nap)
    asyncio.run(server._status_ticker())
    assert _hints(tab) == [UNDER_WAY], tab.sent


def test_a_restart_called_off_says_why_briefly_then_clears(rt, monkeypatch, clock):
    """Pushed at once; said until _RESTART_HINT_SECS have gone by, by the
    event loop's clock; and then the ticker's next pass
    (_tell_session_tabs_of_restart, test_the_ticker_tells_the_tabs) says
    nothing -- the lobby's band keeps the notice until it is dismissed.
    The hub's clock (``clock``) stands still while the restart is called
    off, so each pass finds the notice exactly as old as the test makes
    it, however long the test's thread is held up between them."""
    tab = _tab(rt)
    _restart_ending(monkeypatch, _called_off("the new server did not say it was ready "
                                             "within 120 s"))
    made = clock[0]
    answer = asyncio.run(server.api_restart())
    error = ("Restart called off: the new server did not say it was ready within 120 s. "
             "This server goes on serving port 8420.")
    assert answer["error"] == error
    assert _hints(tab) == [UNDER_WAY, {"state": "called_off", "text": error}], tab.sent

    clock[0] = made + server._RESTART_HINT_SECS - 0.001     # its last moment
    asyncio.run(server._tell_session_tabs_of_restart())
    assert len(_hints(tab)) == 2, "cleared before its time"
    clock[0] = made + server._RESTART_HINT_SECS
    asyncio.run(server._tell_session_tabs_of_restart())
    assert _hints(tab)[2:] == [None], tab.sent
    # ...while every lobby still has it, to dismiss.
    assert server._restart_notice_payload()["state"] == "called_off"


def test_its_time_is_the_event_loops(rt, monkeypatch, clock):
    """A wall clock put back keeps it no longer."""
    server._restart_called_off(8420, "made up")
    monkeypatch.setattr(server.time, "time", lambda: 0.0)
    clock[0] += server._RESTART_HINT_SECS + 1
    assert server._restart_hint() is None


def test_one_dismissed_in_a_lobby_goes_from_every_session_tab(rt):
    tab = _tab(rt)
    notice = server._restart_called_off(8420, "made up")["restart"]
    asyncio.run(server._tell_tabs_of_restart())
    _dismiss(notice["id"])
    assert _hints(tab) == [CALLED_OFF, None], tab.sent


def test_the_hint_is_short(rt):
    """A line or two above the status bar: a replacement's long reason is
    cut, shorter than the lobby's notice."""
    server._restart_called_off(8420, "x" * 5000)
    text = server._restart_hint()["text"]
    assert len(text) == server._RESTART_HINT_CHARS < server._RESTART_NOTICE_CHARS
    assert text.startswith("Restart called off: xxx") and text.endswith("…")


TROUBLE = ("[WinError 10048] Only one usage of each socket address "
           "(protocol/network address/port) is normally permitted")


def test_a_hub_that_cannot_accept_again_says_what_to_do_until_dismissed(rt):
    """Called off once it had stopped accepting, and unable to accept
    again: what to do comes first, so that the hint, cut short, still says
    it; and it is said until a lobby dismisses it, the hub being no better
    a minute later."""
    notice = server._restart_called_off(8420, "y" * 300, trouble=TROUBLE)["restart"]
    assert notice["message"].endswith(f"Could not accept: {TROUBLE}. "
                                      f"Called off: {'y' * 300}.")
    hint = server._restart_hint()
    assert hint["state"] == "called_off"
    assert hint["text"].startswith(
        "Restart called off, and this server could not accept on port 8420 again, "
        "so nothing new reaches it"), hint
    server._restart_notice["since"] -= server._RESTART_HINT_SECS + 1
    assert server._restart_hint() == hint, "gone while the hub still cannot accept"
    _dismiss(notice["id"])
    assert server._restart_hint() is None


def test_what_a_hub_that_cannot_accept_again_is_to_do_is_done_outside_every_page(rt):
    """Nothing new reaches it -- a page's Shut down server is a request, on a
    connection it never accepts -- so the hint names the hub's own process,
    and whole, cut short as it is, the port and the pid as long as they
    come."""
    server._restart_called_off(65535, "y" * 300, trouble=TROUBLE)
    text = server._restart_hint()["text"]
    assert "not even Shut down server" in text, text
    assert (f"end process {os.getpid()} (or Ctrl+C in its console) and start it again."
            in text), text
    end = "and start it again."
    instruction = text[:text.index(end) + len(end)]
    room = server._RESTART_HINT_CHARS - 1 - (len(instruction) - len(str(os.getpid())))
    assert room >= len("4294967295"), f"a pid of {room} digits cuts the hint's instruction"


def test_why_a_hub_cannot_accept_survives_a_long_reason(rt):
    """The replacement's reason is its own words, of any length, and the
    lobbies' notice is cut: why the hub cannot accept, the socket's error,
    comes before it, so a long one cuts only itself."""
    notice = server._restart_called_off(8420, "z" * 3000, trouble=TROUBLE)["restart"]
    assert len(notice["message"]) == server._RESTART_NOTICE_CHARS
    assert f"Could not accept: {TROUBLE}. Called off: zzz" in notice["message"]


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
    put back, and every tab is told -- not left under way."""
    if before == "called_off":
        server._restart_called_off(8420, "made up")
    elif before == "expired":
        server._restart_called_off(8420, "made up")
        server._restart_notice["since"] -= server._RESTART_HINT_SECS + 1
    tab = _tab(rt)
    _restart_ending(monkeypatch, lambda: {
        "ok": False, "error": "Not restarted: this server is shutting down."})
    asyncio.run(server.api_restart())
    assert _hints(tab) == [UNDER_WAY, CALLED_OFF if before == "called_off" else None]


def test_a_slow_tab_keeps_it_through_the_status_updates_queued_after(rt):
    """A tab behind on its socket holds one of each snapshot in its queue,
    the newest: a status_update queued after the push -- the bridge's own,
    with no panels, or any other -- takes the place of the session's last,
    never of the hint."""
    async def go():
        tab = _tab(rt, _SlowWS())
        ws_channel.register(tab)
        try:
            await rt.broadcast({"type": "assistant_text", "content": "a long one"})
            await asyncio.sleep(0)          # the writer is stuck on it
            server._new_restart_notice("starting", server._RESTART_STARTING)
            await server._tell_tabs_of_restart()
            await rt.broadcast({"type": "status_update", "status": {"busy": True}})
            tab.let_go.set()
            await asyncio.sleep(0.05)
        finally:
            ws_channel.unregister(tab)
        return tab

    tab = asyncio.run(go())
    assert _hints(tab) == [UNDER_WAY], tab.sent


def test_a_slow_tab_is_sent_the_newest_hint_alone(rt):
    """Of two hints waiting for a tab behind on its socket, only the newer
    goes: the one it replaced says nothing that still holds."""
    async def go():
        tab = _tab(rt, _SlowWS())
        ws_channel.register(tab)
        try:
            await rt.broadcast({"type": "assistant_text", "content": "a long one"})
            await asyncio.sleep(0)
            server._new_restart_notice("starting", server._RESTART_STARTING)
            await server._tell_tabs_of_restart()
            server._restart_called_off(8420, "made up")
            await server._tell_tabs_of_restart()
            tab.let_go.set()
            await asyncio.sleep(0.05)
        finally:
            ws_channel.unregister(tab)
        return tab

    tab = asyncio.run(go())
    assert _hints(tab) == [CALLED_OFF], tab.sent


def test_tabs_that_could_not_be_told_are_told_by_the_ticker(rt, monkeypatch):
    """A push whose broadcast raises is logged and stops nothing -- the
    restart goes on -- and is not taken for sent: the ticker's next pass
    sends it.  (A tab's own send failing is its socket closing, which
    broadcast does not see: its next socket is sent the hint.)"""
    tab = _tab(rt)
    sends = server.broadcast

    async def broken(msg):
        raise RuntimeError("made up")

    monkeypatch.setattr(server, "broadcast", broken)
    started = []
    _restart_ending(monkeypatch, lambda: started.append(1) or {"ok": True})
    asyncio.run(server.api_restart())
    assert started == [1] and _hints(tab) == []
    monkeypatch.setattr(server, "broadcast", sends)
    asyncio.run(server._tell_session_tabs_of_restart())
    assert _hints(tab) == [UNDER_WAY], tab.sent


def test_the_tabs_are_told_before_the_lobbies_session_list_is_made(rt, monkeypatch):
    """The list scans every account's disk and every process, which can
    take seconds; what the tabs are sent is ready at once, and the restart
    waits for both."""
    tab = _tab(rt)
    told_by_then = []

    async def session_list(target=None):
        told_by_then.append(list(_hints(tab)))

    monkeypatch.setattr(server, "_push_session_list", session_list)
    server._new_restart_notice("starting", server._RESTART_STARTING)
    asyncio.run(server._tell_tabs_of_restart())
    assert told_by_then == [[UNDER_WAY]]


def test_telling_the_tabs_builds_no_session_snapshot(rt, monkeypatch):
    """One message for every tab, whatever the sessions -- many of a hub's
    have no tab open: no session's status or panels are made for it."""
    tabs = [_tab(rt), _tab(_session(rt, "R2"))]
    _session(rt, "R3")
    made = []
    monkeypatch.setattr(server, "state_to_status_dict", lambda *a: made.append(a) or {})
    monkeypatch.setattr(server, "state_to_panels_dict", lambda *a: made.append(a) or {})
    server._new_restart_notice("starting", server._RESTART_STARTING)
    asyncio.run(server._tell_tabs_of_restart())
    assert made == []
    assert [_hints(t) for t in tabs] == [[UNDER_WAY], [UNDER_WAY]]


def test_a_tab_on_a_session_not_yet_made_is_told_too(rt, caplog):
    """A runtime with no state yet -- the default one of a hub waiting in
    its picker: the hint needs none, and no error in the log."""
    bare = SessionRuntime(config=None, state=None, rid="R0")
    server.runtimes["R0"] = bare
    tabs = [_tab(bare), _tab(rt)]
    server._new_restart_notice("starting", server._RESTART_STARTING)
    asyncio.run(server._tell_tabs_of_restart())
    assert not [r for r in caplog.records if r.levelname == "ERROR"], caplog.text
    assert [_hints(t) for t in tabs] == [[UNDER_WAY], [UNDER_WAY]]


def test_the_lobbies_are_sent_what_they_draw(rt):
    """The notice keeps when it was made by the event loop's clock, and
    whether its hint lasts, for the session tabs; a lobby is sent neither."""
    server._restart_called_off(8420, "made up", trouble="made up too")
    assert set(server._restart_notice_payload()) == {
        "id", "state", "at", "message", "detail", "when"}
