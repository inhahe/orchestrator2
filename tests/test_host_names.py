"""A page at a name the hub does not answer to is refused (DNS rebinding).

A name another site controls (``evil.example``) can answer first with its
server, which serves a page, and then with ``127.0.0.1`` or a LAN address:
the page's requests to ``http://evil.example:8420`` -- its own origin, so
``Sec-Fetch-Site`` says ``same-origin`` and ``Origin`` matches ``Host`` --
reach the hub, from an address it trusts.  So every request and socket must
be sent to a name the hub may be reached by (``Host``, and a proxy's
``X-Forwarded-Host``): any IP address, ``localhost``, this machine's own
names (its host name, with ``.local``, its full name, its Tailscale names),
looked up again when an unknown one comes, at most every half-minute, and
the names ``--allowed-host`` / ``ORCH2_ALLOWED_HOSTS`` add.  The port is not
compared.

Every name here is made up.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands                                      # noqa: E402
import config                                        # noqa: E402
import server                                        # noqa: E402
from config import parse_args                        # noqa: E402
from server import _ExternalAuthMiddleware, _HostNames  # noqa: E402
from tests.test_external_auth import _inner_app      # noqa: E402

LOOPBACK, LAN = "127.0.0.1", "192.168.1.5"
#: This machine's names as a lookup finds them: its own, and Tailscale's.
FOUND = (frozenset({"mypc", "mypc.local", "mypc.lan"}), frozenset({"mypc.tail1234.ts.net"}))
MINE = FOUND[0] | FOUND[1]
#: The lookup itself, which the fixture below stands in for in every test.
_REAL_MACHINE_NAMES = server._machine_host_names


@pytest.fixture(autouse=True)
def machine(monkeypatch):
    """This machine's names, as a lookup finds them (FOUND), and how many
    lookups were made.  Its host name, known without one, is another."""
    lookups = []

    def names(**_kw):
        lookups.append(1)
        return FOUND

    monkeypatch.setattr(server._socket, "gethostname", lambda: "Made-up-box")
    monkeypatch.setattr(server, "_machine_host_names", names)
    return lookups


def _request(mw, host=None, headers=(), *, kind="http", ip=LOOPBACK):
    """(status or close code, ran, body or close reason) of a request or
    socket from *ip*, sent to *host* (no Host header: None)."""
    hdrs = ([(b"host", host)] if host is not None else []) + list(headers)
    scope = {"type": kind, "path": "/", "client": (ip, 50000),
             "server": ("127.0.0.1", 8420), "headers": hdrs, "method": "GET",
             "query_string": b"", "scheme": "ws" if kind == "websocket" else "http"}
    sent, ran = [], []

    async def app(s, receive, send):
        ran.append(True)
        if kind == "http":
            await _inner_app(s, receive, send)

    async def receive():
        return ({"type": "websocket.connect"} if kind == "websocket"
                else {"type": "http.request", "body": b"", "more_body": False})

    async def send(message):
        sent.append(message)

    mw.app = app
    asyncio.run(mw(scope, receive, send))
    if kind == "websocket":
        if not sent:
            return "untouched", bool(ran), ""
        # Accepted, then closed: one closed unaccepted reaches the page as a
        # failed handshake, with no code and no reason.
        assert [m["type"] for m in sent] == ["websocket.accept", "websocket.close"], sent
        return sent[-1]["code"], bool(ran), sent[-1].get("reason", "")
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], bool(ran), body.decode("utf-8")


def _mw(extra=(), **kw):
    return _ExternalAuthMiddleware(_inner_app, password=None, signin_key=b"\6" * 32,
                                   host_names=_HostNames(tuple(extra)), **kw)


SAME_ORIGIN = [(b"sec-fetch-site", b"same-origin"), (b"origin", b"http://evil.example:8420")]


# ---------------------------------------------------------------------------
# The hole: a rebound name
# ---------------------------------------------------------------------------

def test_a_rebound_name_is_refused():
    """The page's own origin, from this machine, which needs no credential:
    nothing else would have stopped it."""
    status, ran, body = _request(_mw(), b"evil.example:8420", SAME_ORIGIN)
    assert (status, ran) == (403, False)
    assert "--allowed-host" in body and "Host: evil.example:8420" in body
    # It says nothing of the names the hub does answer to: the page can
    # read its refusal.
    assert not any(name in body for name in MINE)


def test_a_rebound_names_socket_is_refused_and_told_why():
    code, ran, reason = _request(_mw(), b"evil.example:8420", SAME_ORIGIN, kind="websocket")
    assert (code, ran) == (server.WS_CLOSE_UNKNOWN_HOST, False)
    assert "--allowed-host" in reason and len(reason.encode()) <= 123


def test_a_rebound_name_is_refused_from_the_lan_too():
    assert _request(_mw(), b"evil.example:8420", ip=LAN)[:2] == (403, False)


def test_the_refusal_is_logged(caplog):
    caplog.set_level(logging.INFO, logger="orchestrator2")
    _request(_mw(), b"evil.example:8420")
    assert any(r.getMessage().startswith("refused a misaddressed request for / from "
                                         "127.0.0.1: it was sent to a name")
               for r in caplog.records), caplog.text


# ---------------------------------------------------------------------------
# What is let in
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("host", [
    b"localhost:8420", b"LOCALHOST:8420", b"localhost.:8420", b"localhost",
    b"127.0.0.1:8420", b"[::1]:8420", b"192.168.1.10:8420", b"100.101.102.103:8420",
    b"203.0.113.9:8420",            # a forwarded port's public address: no DNS to rebind
    b"localhost:9001",              # ssh -L 9001:localhost:8420: the port is not compared
    b"mypc:8420", b"MyPC.local:8420", b"mypc.lan.:8420", b"mypc.tail1234.ts.net",
])
def test_a_name_or_address_of_the_hubs_is_let_in(host):
    assert _request(_mw(), host)[1], host


def test_a_name_the_user_allows_is_let_in():
    assert _request(_mw(["hub.example.org"]), b"hub.example.org")[1]
    assert not _request(_mw(["hub.example.org"]), b"other.example.org")[1]


def test_another_tailnets_name_is_not_let_in():
    """*.ts.net by its pattern would let in every tailnet's machines, some of
    which public DNS answers (Funnel)."""
    assert not _request(_mw(), b"theirpc.tail9999.ts.net:8420")[1]


def test_no_host_is_no_browsers_and_passes():
    """Every browser sends one."""
    assert _request(_mw(), None)[1]


@pytest.mark.parametrize("host", [b"localhost@evil.example", b"evil.example@localhost",
                                  b"localhost/x", b"local host", b"[zz]:8420"])
def test_what_names_no_host_is_refused(host):
    assert not _request(_mw(), host)[1]


def test_a_proxys_x_forwarded_host_is_asked_too():
    """The browser's name, where a proxy rewrote Host."""
    via = [(b"x-forwarded-host", b"evil.example")]
    assert _request(_mw(), b"127.0.0.1:8420", via)[:2] == (403, False)
    # A name allowed gets as far as the next question: a request a proxy
    # passed on is an outside one, and this hub takes no password.
    via = [(b"x-forwarded-host", b"hub.example.org:443, 10.0.0.1")]
    status, _, body = _request(_mw(["hub.example.org"]), b"127.0.0.1:8420", via)
    assert status == 401 and "External access is disabled" in body, body


def test_a_test_hubs_middleware_asks_no_name():
    """host_names None: one of the other suites' middlewares."""
    mw = _ExternalAuthMiddleware(_inner_app, password=None, signin_key=b"\6" * 32)
    assert _request(mw, b"evil.example")[1]


# ---------------------------------------------------------------------------
# Looked up when an unknown name comes, at most every half-minute
# ---------------------------------------------------------------------------

def _half_a_minute_passes(mw):
    """As far as *mw*'s names know: the last lookup is a half-minute old."""
    mw.host_names._looked_at -= server._HOST_NAMES_RESCAN


def test_an_unknown_name_has_the_names_looked_up_once_a_half_minute(machine):
    mw = _mw()
    assert _request(mw, b"localhost")[1] and not machine, "a known name looks nothing up"
    assert _request(mw, b"mypc:8420")[1] and len(machine) == 1
    assert not _request(mw, b"evil.example")[1]
    assert not _request(mw, b"evil2.example")[1]
    assert len(machine) == 1, "looked up again within the half-minute"
    _half_a_minute_passes(mw)
    assert not _request(mw, b"evil.example")[1]
    assert len(machine) == 2


def test_a_name_the_machine_has_since_taken_is_let_in(monkeypatch):
    """Tailscale up after the hub: its name is found when it is first used,
    once the half-minute is up."""
    found = [(frozenset({"mypc"}), frozenset())]
    monkeypatch.setattr(server, "_machine_host_names", lambda **_kw: found[0])
    mw = _mw()
    assert not _request(mw, b"mypc.tail1234.ts.net")[1]
    found[0] = FOUND
    assert not _request(mw, b"mypc.tail1234.ts.net")[1], "within the half-minute"
    _half_a_minute_passes(mw)
    assert _request(mw, b"mypc.tail1234.ts.net")[1]


def test_the_host_name_is_known_before_any_lookup(monkeypatch, machine):
    """It needs none: a tab reconnecting by it right after a restart is not
    kept waiting on DNS or Tailscale."""
    monkeypatch.setattr(server._socket, "gethostname", lambda: "QuickPC")
    mw = _mw()
    assert _request(mw, b"quickpc:8420")[1] and _request(mw, b"QuickPC.local")[1]
    assert not machine, "looked up for a name at hand"


def test_tailscale_that_could_not_be_asked_keeps_its_names(monkeypatch):
    """A CLI that failed or took too long this time is no news of the names:
    a tab using the tailnet name is not refused for it."""
    found = [FOUND]
    monkeypatch.setattr(server, "_machine_host_names", lambda **_kw: found[0])
    mw = _mw()
    assert _request(mw, b"mypc.tail1234.ts.net")[1]
    found[0] = (FOUND[0], None)
    _half_a_minute_passes(mw)
    assert not _request(mw, b"evil.example")[1]                 # a lookup, again
    assert _request(mw, b"mypc.tail1234.ts.net")[1], "dropped by a failed ask"
    found[0] = (FOUND[0], frozenset())                         # logged out: gone
    _half_a_minute_passes(mw)
    assert not _request(mw, b"evil.example")[1]
    assert not _request(mw, b"mypc.tail1234.ts.net")[1]


def test_the_full_name_only_where_the_network_is_trusted(monkeypatch):
    """It comes from the network's DNS: under --lan-trust loopback or off
    the network may be one not trusted, which could name the machine under
    a domain it serves pages from."""
    asked = []
    monkeypatch.setattr(server, "_machine_host_names",
                        lambda **kw: asked.append(kw["full_name"]) or FOUND)
    _request(_mw(), b"mypc.lan")
    _request(_ExternalAuthMiddleware(_inner_app, password=None,
                                     host_names=_HostNames(full_name=False)), b"mypc.lan")
    assert asked == [True, False]


def test_requests_that_come_together_share_one_lookup(monkeypatch):
    calls = []

    def slow(**_kw):
        calls.append(1)
        import time
        time.sleep(0.2)
        return FOUND

    monkeypatch.setattr(server, "_machine_host_names", slow)
    names = _HostNames()

    async def go():
        return await asyncio.gather(*(names.misaddressed({b"host": b"mypc.lan"})
                                      for _ in range(5)))

    assert asyncio.run(go()) == [None] * 5
    assert len(calls) == 1


def test_a_lookup_too_slow_asks_to_try_again_and_counts_when_done(monkeypatch):
    """The name may be one it will find: told to try again, not refused."""
    import threading
    release = threading.Event()

    def stuck(**_kw):
        release.wait(5)
        return FOUND

    monkeypatch.setattr(server, "_machine_host_names", stuck)
    monkeypatch.setattr(server, "_HOST_LOOKUP_WAIT", 0.05)
    names = _HostNames()

    async def go():
        first = await names.misaddressed({b"host": b"mypc.lan"})
        release.set()
        while names._lookup is not None:
            await asyncio.sleep(0.01)
        return first, await names.misaddressed({b"host": b"mypc.lan"})

    first, then = asyncio.run(go())
    assert first == ("Host: mypc.lan", True) and then is None


def test_a_lookup_that_hangs_is_given_up_and_another_started(monkeypatch):
    """Under way for the half-minute: a new lookup is made beside it, and
    what the hung one was asked about waits on that one as on any other --
    let in when it finds the name, not refused for good (4421, which app.js
    never retries) by the lookup it replaced."""
    import threading
    release = threading.Event()
    calls = []

    def lookup(**_kw):
        calls.append(1)
        if len(calls) == 1:
            release.wait(5)
        return FOUND

    monkeypatch.setattr(server, "_machine_host_names", lookup)
    monkeypatch.setattr(server, "_HOST_LOOKUP_WAIT", 0.05)
    names = _HostNames()

    async def go():
        first = await names.misaddressed({b"host": b"mypc.lan"})
        names._looked_at -= server._HOST_NAMES_RESCAN       # it hangs that long
        monkeypatch.setattr(server, "_HOST_LOOKUP_WAIT", 5.0)   # the new one is quick
        second = await names.misaddressed({b"host": b"mypc.lan"})
        release.set()
        await asyncio.sleep(0.1)
        return first, second

    try:
        first, second = asyncio.run(go())
    finally:
        release.set()
    assert first.pending
    assert second is None, "refused, though the lookup beside it found the name"
    assert len(calls) == 2 and names.known("mypc.lan")


def test_a_name_whose_new_lookup_hangs_too_is_refused(monkeypatch):
    """Not told to try again: a page would wait on hung lookup after hung
    lookup for good.  A request while that one is young is told to."""
    import threading
    release = threading.Event()
    monkeypatch.setattr(server, "_machine_host_names",
                        lambda **_kw: release.wait(5) and FOUND)
    monkeypatch.setattr(server, "_HOST_LOOKUP_WAIT", 0.05)
    names = _HostNames()

    async def go():
        first = await names.misaddressed({b"host": b"mypc.lan"})
        names._looked_at -= server._HOST_NAMES_RESCAN       # it hangs that long
        second = await names.misaddressed({b"host": b"mypc.lan"})
        third = await names.misaddressed({b"host": b"mypc.lan"})
        release.set()
        await asyncio.sleep(0.1)
        return first, second, third

    try:
        first, second, third = asyncio.run(go())
    finally:
        release.set()
    assert first.pending
    assert second == ("Host: mypc.lan", False), "left pending, not refused"
    assert third.pending


def test_while_tailscale_cannot_be_asked_a_name_is_tried_again(monkeypatch):
    """A hub just restarted whose Tailscale CLI was slow: a tab by the
    tailnet name is told to try again, and the hub asks again soon, rather
    than refuse it for good (4421, which app.js never retries).  For the
    half-minute; after it, an unknown name is refused."""
    answers = [(FOUND[0], None)]
    monkeypatch.setattr(server, "_machine_host_names", lambda **_kw: answers[0])
    mw = _mw()
    names = mw.host_names
    code, ran, _ = _request(mw, b"mypc.tail1234.ts.net", kind="websocket")
    assert (code, ran) == (1013, False)
    names._looked_at -= server._HOST_LOOKUP_RETRY        # soon: asked again
    answers[0] = FOUND
    assert _request(mw, b"mypc.tail1234.ts.net")[1]
    # A CLI that keeps failing: refused once the half-minute is up.
    answers[0] = (FOUND[0], None)
    mw = _mw()
    assert _request(mw, b"evil.example")[0] == 503
    mw.host_names._tailscale_unknown_since -= server._HOST_NAMES_RESCAN
    assert _request(mw, b"evil.example")[0] == 403


def test_once_tailscale_answers_a_name_it_does_not_give_is_refused(monkeypatch):
    """Its names known, nothing is left to wait for."""
    answers = [(FOUND[0], None)]
    monkeypatch.setattr(server, "_machine_host_names", lambda **_kw: answers[0])
    mw = _mw()
    assert _request(mw, b"evil.example")[0] == 503
    mw.host_names._looked_at -= server._HOST_LOOKUP_RETRY
    answers[0] = FOUND
    assert _request(mw, b"evil.example")[0] == 403


def test_a_lookup_given_up_for_hung_that_ends_late_changes_nothing(monkeypatch):
    """Only the latest lookup's names count: the one given up found what was
    so before the one that replaced it."""
    import threading
    release = threading.Event()
    calls = []

    def lookup(**_kw):
        calls.append(1)
        if len(calls) == 1:
            release.wait(5)
            return frozenset({"old.lan"}), frozenset()
        return FOUND

    monkeypatch.setattr(server, "_machine_host_names", lookup)
    monkeypatch.setattr(server, "_HOST_LOOKUP_WAIT", 0.05)
    names = _HostNames()

    async def go():
        await names.misaddressed({b"host": b"mypc.lan"})
        hung = names._lookup
        names._looked_at -= server._HOST_NAMES_RESCAN       # it hangs that long
        await names.misaddressed({b"host": b"mypc.lan"})
        for _ in range(100):                                 # the new one ends
            if names._lookup is None:
                break
            await asyncio.sleep(0.01)
        release.set()
        for _ in range(100):                                 # then the hung one
            if hung.done():
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)                            # and its callback
        return hung.done()

    try:
        assert asyncio.run(go()), "the hung lookup never ended"
    finally:
        release.set()
    assert len(calls) == 2
    assert names.known("mypc.lan") and not names.known("old.lan")


def test_a_request_while_the_names_are_looked_up_is_told_to_try_again(monkeypatch):
    """A 503 page that reloads itself, or a socket closed with 1013, which
    app.js takes for a dropped connection and retries -- not 4421, which it
    never retries."""
    import threading
    release = threading.Event()
    monkeypatch.setattr(server, "_machine_host_names", lambda **_kw: release.wait(5) and FOUND)
    monkeypatch.setattr(server, "_HOST_LOOKUP_WAIT", 0.05)
    try:
        status, ran, body = _request(_mw(), b"mypc:8420")
        assert (status, ran) == (503, False) and "Trying again" in body
        assert '<meta http-equiv="refresh" content="2">' in body
        code, ran, _ = _request(_mw(), b"mypc:8420", kind="websocket")
        assert (code, ran) == (1013, False)
    finally:
        release.set()
    app_js = (server.STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "1013:" not in app_js.split("const HUB_REFUSALS = {")[1].split("};")[0]


def test_the_hub_looks_its_names_up_as_it_starts(monkeypatch):
    """So that tabs reconnecting after a restart, by the machine's name, do
    not each wait on a lookup."""
    from config import parse_args
    import proc_guard
    started = []

    class Names(_HostNames):
        def start_lookup(self):
            started.append(True)

    mw = _ExternalAuthMiddleware(_inner_app, password=None, host_names=Names())
    monkeypatch.setattr(server, "_auth_middleware", mw)

    async def inert(*_a, **_k):
        pass

    for name in ("_status_ticker", "_resurrect_scheduled_wakeups", "_restore_limit_resumes",
                 "_model_cache_loop", "_deferred_bridge_startup", "_broadcast_shutdown",
                 "_finish_interrupted_deletions"):
        monkeypatch.setattr(server, name, inert)
    monkeypatch.setattr(server, "_recent_disk_sessions", lambda: [])
    monkeypatch.setattr(server, "_attach_queue_persistence", lambda *a, **k: None)
    monkeypatch.setattr(server, "_launch_settings_to_state", lambda *a, **k: None)
    monkeypatch.setattr(server, "_seed_primary_session", lambda c: (c, None, None))
    monkeypatch.setattr(proc_guard, "install_process_reaper", lambda: None)
    for name in ("config", "state", "theme", "bridge", "_default_runtime", "_ticker_task",
                 "_model_task", "_picker_mode", "_pending_resume_id", "_loop_watchdog"):
        monkeypatch.setattr(server, name, getattr(server, name, None))
    monkeypatch.setattr(server, "config", parse_args([]))
    monkeypatch.setattr(server, "runtimes", {})

    async def go():
        async with server.lifespan(None):
            for _ in range(5):
                await asyncio.sleep(0)

    asyncio.run(go())
    assert started == [True]


def test_a_lookup_that_fails_lets_in_nothing_new(monkeypatch, caplog):
    def broken(**_kw):
        raise RuntimeError("no network")

    monkeypatch.setattr(server, "_machine_host_names", broken)
    caplog.set_level(logging.WARNING, logger="orchestrator2")
    assert not _request(_mw(), b"mypc")[1]
    assert _request(_mw(), b"localhost")[1]
    assert any("could not look up this machine's names" in r.getMessage()
               for r in caplog.records)


# ---------------------------------------------------------------------------
# This machine's names
# ---------------------------------------------------------------------------

def test_the_machines_names(monkeypatch):
    monkeypatch.setattr(server._socket, "gethostname", lambda: "MyPC")
    monkeypatch.setattr(server._socket, "getfqdn", lambda: "MyPC.attlocal.net.")
    monkeypatch.setattr(server, "_tailscale_names", lambda: {"mypc.tail1234.ts.net", "mypc"})
    assert _REAL_MACHINE_NAMES(full_name=True) == (
        {"mypc", "mypc.local", "mypc.attlocal.net"}, {"mypc.tail1234.ts.net", "mypc"})
    # Not the full name where the network is not trusted.
    assert _REAL_MACHINE_NAMES(full_name=False)[0] == {"mypc", "mypc.local"}
    # A full name that is no more than the host name is no full name.
    monkeypatch.setattr(server._socket, "getfqdn", lambda: "MyPC")
    monkeypatch.setattr(server, "_tailscale_names", lambda: None)
    assert _REAL_MACHINE_NAMES(full_name=True) == ({"mypc", "mypc.local"}, None)


def test_the_tailscale_names_come_from_its_cli(monkeypatch):
    monkeypatch.setattr(server, "_tailscale_cli", lambda: "tailscale")
    status = {"Self": {"DNSName": "MyPC.tail1234.ts.net.", "HostName": "MyPC",
                       "TailscaleIPs": ["100.64.12.34"]},
              "Peer": {"x": {"DNSName": "theirpc.tail1234.ts.net."}}}
    seen = {}

    def run(argv, **kw):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, json.dumps(status).encode(), b"")

    monkeypatch.setattr(subprocess, "run", run)
    assert server._tailscale_names() == {"mypc.tail1234.ts.net", "mypc"}
    assert seen["argv"] == ["tailscale", "status", "--json"]


@pytest.mark.parametrize("outcome,names", [
    ("absent", set()), ("logged out", set()),
    # Asked, and no answer: no news of the names (None), which keeps them.
    ("garbage", None), ("fails", None), ("hangs", None),
])
def test_no_tailscale_names_without_tailscale(monkeypatch, outcome, names):
    monkeypatch.setattr(server, "_tailscale_cli",
                        lambda: None if outcome == "absent" else "tailscale")

    def run(argv, **kw):
        if outcome == "fails":
            raise OSError("not found")
        if outcome == "hangs":
            raise subprocess.TimeoutExpired(argv, 3)
        out = {"logged out": b'{"BackendState": "NeedsLogin", "Self": {"DNSName": ""}}',
               "garbage": b"not json"}[outcome]
        return subprocess.CompletedProcess(argv, 1, out, b"")

    monkeypatch.setattr(subprocess, "run", run)
    assert server._tailscale_names() == names


def test_the_tailscale_cli_is_never_the_working_directorys(monkeypatch, tmp_path):
    """The hub works in the user's projects: a tailscale.exe in a cloned
    repository would run as the user, and say what names to let in."""
    import auth
    planted = tmp_path / "repo"
    planted.mkdir()
    for name in ("tailscale.exe", "tailscale.cmd", "tailscale"):
        (planted / name).write_text("", encoding="utf-8")
    real = tmp_path / "bin"
    real.mkdir()
    monkeypatch.chdir(planted)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", "relative/dir", str(real)]))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "no-installer"))
    assert auth.program_on_path("tailscale") is None
    if not Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale").is_file():
        assert server._tailscale_cli() is None
    exe = real / ("tailscale.exe" if sys.platform == "win32" else "tailscale")
    exe.write_text("", encoding="utf-8")
    if sys.platform != "win32":
        exe.chmod(0o755)
    for found in (auth.program_on_path("tailscale"), server._tailscale_cli()):
        assert found and os.path.normcase(found) == os.path.normcase(str(exe))


# ---------------------------------------------------------------------------
# --allowed-host / ORCH2_ALLOWED_HOSTS
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("given,host", [
    ("hub.example.org", "hub.example.org"),
    ("HUB.Example.org.", "hub.example.org"),
    ("hub.example.org:8443", "hub.example.org"),
    ("https://hub.example.org:8443/", "hub.example.org"),
    ("[::1]", "::1"),
    ("::1", "::1"),                             # as the next hub is handed it
    ("[fe80::1]:8420", "fe80::1"),
    ("10.0.0.2", "10.0.0.2"),
    ("xn--fa-hia.example", "xn--fa-hia.example"),
    # As browsers make it (UTS #46): faß is xn--fa-hia, where Python's own
    # codec (IDNA 2003) would make it fass.
    ("faß.example", "xn--fa-hia.example"),
    ("bücher.example", "xn--bcher-kva.example"),
    ("bücher.example.", "xn--bcher-kva.example"),
    ("faß.example..", "xn--fa-hia.example"),     # as an ASCII name's dots are
    ("hub.example..", "hub.example"),
    # Typed with an input method: UTS #46 makes an ideographic, a fullwidth
    # or a halfwidth ideographic full stop a dot, which a browser leaves off.
    ("bücher.example。", "xn--bcher-kva.example"),
    ("bücher.example．", "xn--bcher-kva.example"),
    ("bücher.example｡", "xn--bcher-kva.example"),
    ("hub。example", "hub.example"),
    ("*", None), ("*.example.org", None), ("", None), ("a b", None),
    ("user@hub.example.org", None), ("hub.example.org/path", None),
])
def test_a_name_given_is_made_what_a_browser_sends(given, host):
    assert config.host_name_given(given) == host


def test_the_flag_takes_names_and_refuses_what_is_none(capsys):
    cfg = parse_args(["--allowed-host", "Hub.Example.org", "--allowed-host", "nas.lan"])
    assert cfg.allowed_hosts == ("hub.example.org", "nas.lan")
    with pytest.raises(SystemExit):
        parse_args(["--allowed-host", "*"])
    assert "is no host name" in capsys.readouterr().err


def test_an_international_name_without_idna_says_what_is_missing(monkeypatch, capsys):
    """Not that it is no name: it is one, and the idna package, or its xn--
    form, is what is wanted.  An ASCII name needs no idna."""
    # With it there, an international pattern is no name, and said so.
    with pytest.raises(SystemExit):
        parse_args(["--allowed-host", "*.bücher.example"])
    assert "is no host name" in capsys.readouterr().err
    monkeypatch.setitem(sys.modules, "idna", None)
    assert config.host_name_given("bücher.example") is None
    assert config.host_name_given("xn--bcher-kva.example") == "xn--bcher-kva.example"
    with pytest.raises(SystemExit):
        parse_args(["--allowed-host", "bücher.example"])
    err = capsys.readouterr().err
    assert "idna" in err and "xn--" in err and "is no host name" not in err
    with pytest.raises(SystemExit):
        parse_args(["--allowed-host", "*"])
    assert "is no host name" in capsys.readouterr().err
    monkeypatch.setenv("ORCH2_ALLOWED_HOSTS", "bücher.example *")
    problem = parse_args([]).allowed_hosts_problem
    assert "'bücher.example' (an international name" in problem and "pip install idna" in problem
    assert "'*'" in problem and problem.count("idna package") == 1


def test_the_variable_gives_names_and_says_what_it_left_out(monkeypatch):
    monkeypatch.setenv("ORCH2_ALLOWED_HOSTS", "hub.example.org, nas.lan *  a@b")
    cfg = parse_args([])
    assert cfg.allowed_hosts == ("hub.example.org", "nas.lan")
    assert "'*'" in cfg.allowed_hosts_problem and "'a@b'" in cfg.allowed_hosts_problem
    assert "ORCH2_ALLOWED_HOSTS" not in os.environ, "inherited by everything"


def test_the_flag_outranks_the_variable(monkeypatch):
    monkeypatch.setenv("ORCH2_ALLOWED_HOSTS", "hub.example.org")
    assert parse_args(["--allowed-host", "nas.lan"]).allowed_hosts == ("nas.lan",)


def test_the_next_hub_is_handed_the_names(monkeypatch):
    cfg = parse_args(["--allowed-host", "hub.example.org"])
    env = {}
    server._hand_access_over(env, cfg)
    assert env["ORCH2_ALLOWED_HOSTS"] == "hub.example.org"
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert parse_args([]).allowed_hosts == ("hub.example.org",)
    # A hub with none hands on none, whatever its environment held.
    env = {"ORCH2_ALLOWED_HOSTS": "stale.example", "ORCH2_ALLOWED_HOSTS_PROBLEM": "stale"}
    server._hand_access_over(env, parse_args([]))
    assert "ORCH2_ALLOWED_HOSTS" not in env and "ORCH2_ALLOWED_HOSTS_PROBLEM" not in env


def test_the_next_hub_says_what_the_variable_left_out_too(monkeypatch):
    """A --detach child's or a restart's startup, whose log may be the only
    one read, says it as the first hub's did."""
    monkeypatch.setenv("ORCH2_ALLOWED_HOSTS", "hub.example.org, *.bad")
    cfg = parse_args([])
    env = {}
    server._hand_access_over(env, cfg)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    child = parse_args([])
    assert child.allowed_hosts == ("hub.example.org",)
    assert child.allowed_hosts_problem == cfg.allowed_hosts_problem
    assert "*.bad" in child.allowed_hosts_problem
    assert "ORCH2_ALLOWED_HOSTS_PROBLEM" not in os.environ, "inherited by everything"


@pytest.fixture
def acct(tmp_path):
    import account
    path = tmp_path / "acct"
    path.mkdir()
    account.set_hub_account(str(path))
    return path


def test_the_hub_asks_every_request_for_its_name(monkeypatch, acct, caplog):
    """build_app puts the check in front of the whole app, with the names
    the launch allowed; and the startup says what it lets in."""
    monkeypatch.setattr(commands, "hub_external_access", None)
    monkeypatch.setattr(server, "_external_auth", None)
    cfg = parse_args(["--allowed-host", "hub.example.org"])
    monkeypatch.setattr(server, "config", cfg)
    with caplog.at_level(logging.INFO, logger="orchestrator2"):
        app = server.build_app()
    assert app.host_names is not None and "hub.example.org" in app.host_names.extra
    assert app.host_names.full_name, "--lan-trust on trusts the network's name for it"
    assert _request(app, b"evil.example")[:2] == (403, False)
    assert any("Host names:" in r.getMessage() and "hub.example.org" in r.getMessage()
               for r in caplog.records), caplog.text
    for trust in ("loopback", "off"):
        monkeypatch.setattr(server, "config", parse_args(["--lan-trust", trust]))
        with caplog.at_level(logging.INFO, logger="orchestrator2"):
            caplog.clear()
            assert not server.build_app().host_names.full_name, trust
        assert any("not its full name" in r.getMessage() for r in caplog.records), trust


def test_a_variable_left_out_is_warned_of_at_startup(monkeypatch):
    monkeypatch.setenv("ORCH2_ALLOWED_HOSTS", "*")
    cfg = parse_args([])
    lines = server._external_auth_report(server._resolve_external_auth(cfg), cfg)
    assert any(level == logging.WARNING and "ORCH2_ALLOWED_HOSTS" in line
               for level, line in lines), lines
