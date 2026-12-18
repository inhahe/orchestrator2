"""Another site's page cannot drive the hub.

Found 2026-12-17: nothing looked at where a request came from.  A socket has
no same-origin rule, so any page, in any browser on the machine or the LAN,
could open ``ws://localhost:8420/ws`` and, the hub seeing a loopback or LAN
address, read every session and send prompts the agents act on.  A form or
a ``no-cors`` fetch could POST to an endpoint that takes no body
(``/api/shutdown``); an ``<img>`` could GET ``/?cwd=``, which switches the
hub's session; a link could open ``/?new=1&cwd=<dir>``.

Now a request the browser says another site's page made (``Sec-Fetch-Site:
cross-site`` or ``same-site``) is refused, from any address and with any
credential -- except the browser opening a page of the hub's at top level,
which a link anywhere may do, without the actions in its address.  A browser
that does not send ``Sec-Fetch-Site`` is judged by ``Origin``, which must
name the host the request was sent to.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                        # noqa: E402
from server import _ExternalAuthMiddleware           # noqa: E402
from tests.test_external_auth import _inner_app      # noqa: E402

PW = "made-up-pw-4"
LAN, LOOPBACK, PUBLIC = "192.168.1.5", "127.0.0.1", "203.0.113.9"
HOST = b"192.168.1.10:8420"


def _request(mw, ip, headers=(), *, kind="http", method="GET", path="/",
             query=b"", host=HOST):
    """(status, response headers, ran) of a request from *ip*; for a socket,
    status is "accepted", "closed" before accepting, or the code it was
    closed with after accepting."""
    scope = {"type": kind, "path": path, "client": (ip, 50000),
             "server": ("192.168.1.10", 8420), "method": method,
             "headers": [(b"host", host), *headers], "query_string": query,
             "scheme": "ws" if kind == "websocket" else "http"}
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
        types = [m["type"] for m in sent]
        if not sent:
            return "untouched", {}, bool(ran)
        if types[0] == "websocket.close":
            return "closed", {}, bool(ran)
        return sent[-1].get("code"), {}, bool(ran)
    start = next(m for m in sent if m["type"] == "http.response.start")
    return start["status"], {bytes(k): bytes(v) for k, v in start["headers"]}, bool(ran)


def _mw(password=None):
    return _ExternalAuthMiddleware(_inner_app, password=password, signin_key=b"\6" * 32)


def _fetch(site, mode="cors", dest="empty"):
    return [(b"sec-fetch-site", site), (b"sec-fetch-mode", mode),
            (b"sec-fetch-dest", dest)]


SOCKET = dict(mode=b"websocket", dest=b"websocket")
NAVIGATE = dict(mode=b"navigate", dest=b"document")


# ---------------------------------------------------------------------------
# Sockets
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ip", [LAN, LOOPBACK])
@pytest.mark.parametrize("site", [b"cross-site", b"same-site"])
def test_another_sites_socket_is_refused(ip, site):
    """The hole itself: a LAN or loopback address needs no credential."""
    status, _, ran = _request(_mw(), ip, _fetch(site, **SOCKET), kind="websocket")
    assert (status, ran) == ("closed", False)


def test_another_sites_socket_is_refused_with_a_cookie_too():
    mw = _mw(PW)
    cookie = [(b"cookie", mw.signin_cookie({"server": ("x", 8420)}).encode())]
    assert _request(mw, PUBLIC, cookie, kind="websocket")[2], "the cookie works"
    status, _, ran = _request(mw, PUBLIC, cookie + _fetch(b"cross-site", **SOCKET),
                              kind="websocket")
    assert (status, ran) == ("closed", False)


@pytest.mark.parametrize("site", [b"same-origin", b"none"])
def test_the_hubs_own_socket_is_let_in(site):
    assert _request(_mw(), LAN, _fetch(site, **SOCKET), kind="websocket")[2]


@pytest.mark.parametrize("origin,allowed", [
    (b"http://192.168.1.10:8420", True),
    (b"http://192.168.1.10:8421", False),
    (b"https://192.168.1.10:8420", True),     # the scheme is not compared
    (b"http://evil.example", False),
    (b"null", False),
    (b"http://192.168.1.10", False),          # port 80, not 8420
])
def test_a_browser_that_does_not_say_is_judged_by_its_origin(origin, allowed):
    """Safari before 16.4 sends no Sec-Fetch-Site, but always an Origin on
    a socket."""
    assert _request(_mw(), LAN, [(b"origin", origin)], kind="websocket")[2] is allowed


def test_no_origin_and_no_fetch_metadata_is_no_page():
    """A launch, curl: nothing to say it is another site's."""
    assert _request(_mw(), LOOPBACK, kind="websocket")[2]
    assert _request(_mw(), LOOPBACK, method="POST", path="/api/session/launch")[2]


@pytest.mark.parametrize("origin,host,forwarded,allowed", [
    (b"https://hub.example.org", b"hub.example.org:443", None, True),
    (b"http://hub.example.org", b"hub.example.org", None, True),
    (b"https://hub.example.org", b"hub.example.org:8443", None, False),
    (b"http://[::1]:8420", b"[::1]:8420", None, True),
    (b"https://HUB.example.org", b"hub.example.org", None, True),
    # A proxy that rewrites Host and says what the browser asked for.
    (b"https://hub.example.org", b"127.0.0.1:8420", b"hub.example.org", True),
    (b"https://hub.example.org", b"127.0.0.1:8420", None, False),
    (b"http://h:notaport", b"h", None, False),
])
def test_an_origin_is_compared_as_a_host_and_port(origin, host, forwarded, allowed):
    headers = [(b"origin", origin)]
    if forwarded:
        headers.append((b"x-forwarded-host", forwarded))
    assert server._origin_is_host(origin, dict([(b"host", host), *headers])) is allowed


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ip", [LAN, LOOPBACK])
def test_another_sites_post_is_refused(ip):
    """A form, or fetch in no-cors mode, to an endpoint that takes no body."""
    for headers in (_fetch(b"cross-site", b"no-cors"),
                    _fetch(b"cross-site", **NAVIGATE),      # a form's POST
                    [(b"origin", b"http://evil.example")]):
        status, _, ran = _request(_mw(), ip, headers, method="POST",
                                  path="/api/shutdown")
        assert (status, ran) == (403, False), headers


def test_another_sites_post_is_refused_with_the_password_too():
    """A browser sends the Basic credentials it remembers on a form's POST
    from anywhere."""
    basic = [(b"authorization", b"Basic " + base64.b64encode((":" + PW).encode()))]
    status, _, ran = _request(_mw(PW), PUBLIC, basic + _fetch(b"cross-site", **NAVIGATE),
                              method="POST", path="/api/shutdown")
    assert (status, ran) == (403, False)


def test_another_sites_subresource_is_refused():
    """An <img> GET of /?cwd= switched the hub's session."""
    status, _, ran = _request(_mw(), LAN, _fetch(b"cross-site", b"no-cors", b"image"),
                              query=b"cwd=C%3A%5Cx")
    assert (status, ran) == (403, False)


def test_a_frame_on_another_site_is_refused():
    status, _, ran = _request(_mw(), LAN, _fetch(b"cross-site", b"navigate", b"iframe"))
    assert (status, ran) == (403, False)


@pytest.mark.parametrize("site", [b"same-origin", b"none"])
def test_the_hubs_own_requests_are_let_in(site):
    assert _request(_mw(), LAN, _fetch(site), method="POST", path="/api/shutdown")[2]


def test_a_refusal_is_logged(caplog):
    caplog.set_level(logging.INFO, logger="orchestrator2")
    _request(_mw(), LAN, _fetch(b"cross-site", **SOCKET), kind="websocket")
    assert any(r.getMessage() == "refused a cross-site socket from 192.168.1.5: "
               "another site's page made it (Sec-Fetch-Site: cross-site)"
               for r in caplog.records), caplog.text


def test_what_another_site_sent_is_quoted_safely(caplog):
    """Its Origin is its own to write: no escape codes into the log, and not
    without end."""
    caplog.set_level(logging.INFO, logger="orchestrator2")
    _request(_mw(), PUBLIC, [(b"origin", b"http://x\x1b[2J" + b"y" * 500)],
             method="POST", path="/api/shutdown")
    (line,) = [r.getMessage() for r in caplog.records
               if r.getMessage().startswith("refused a cross-site")]
    assert "\x1b" not in line and "x?[2J" in line and len(line) < 250, line


# ---------------------------------------------------------------------------
# A link from anywhere opens the page, and nothing more
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("site", [b"cross-site", b"same-site"])
def test_a_link_from_another_site_opens_the_page(site):
    status, _, ran = _request(_mw(), LAN, _fetch(site, **NAVIGATE), query=b"rid=s3")
    assert (status, ran) == (200, True)


@pytest.mark.parametrize("query,goes_to", [
    (b"new=1&cwd=C%3A%5Cx", b"/"),
    (b"open=abc&account=C%3A%5Cy", b"/"),
    (b"cwd=C%3A%5Cx", b"/"),
    (b"resume=abc", b"/"),
    (b"resume", b"/"),
    (b"continue", b"/"),
    (b"rid=s3&new=1&t=5", b"/?rid=s3&t=5"),
])
def test_but_not_ask_it_to_open_a_session(query, goes_to):
    status, headers, ran = _request(_mw(), LAN, _fetch(b"cross-site", **NAVIGATE),
                                    query=query)
    assert (status, headers.get(b"location"), ran) == (303, goes_to, False)


def test_the_browsers_own_link_may_ask():
    """A typed address, a bookmark, the launcher's."""
    status, _, ran = _request(_mw(), LAN, _fetch(b"none", **NAVIGATE),
                              query=b"new=1&cwd=C%3A%5Cx")
    assert (status, ran) == (200, True)
