"""Another site's page cannot drive the hub.

A socket has no same-origin rule, so a page anywhere -- in a browser on the
machine or the LAN -- could open ``ws://localhost:8420/ws`` and, the hub
seeing a loopback or LAN address, drive every session with no credential; a
form or a ``no-cors`` fetch could POST to an endpoint that takes no body
(``/api/shutdown``).  Such a socket or POST is refused, from any address and
with any credential, when the browser says another site's page made it
(``Sec-Fetch-Site`` other than ``same-origin`` or ``none``), or, where it does
not say (plain HTTP to a LAN address, older browsers), when its ``Origin`` is
not the host it was sent to and it carries no sign-in cookie.  A GET passes,
its answer being no other site's to read, but a page of the hub's in another
site's frame does not, and the actions in an address another site's page sent
the browser to are dropped (``?new=``, ``?cwd=``...).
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
    status is "untouched" if it was let in, else the code it was closed
    with (it is accepted first, so the page can say why)."""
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
        if not sent:
            return "untouched", {}, bool(ran)
        assert [m["type"] for m in sent] == ["websocket.accept", "websocket.close"], sent
        return sent[-1]["code"], {}, bool(ran)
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
    assert (status, ran) == (server.WS_CLOSE_CROSS_SITE, False)


def test_another_sites_socket_is_refused_with_a_cookie_too():
    mw = _mw(PW)
    cookie = [(b"cookie", mw.signin_cookie({"server": ("x", 8420)}).encode())]
    assert _request(mw, PUBLIC, cookie, kind="websocket")[2], "the cookie works"
    status, _, ran = _request(mw, PUBLIC, cookie + _fetch(b"cross-site", **SOCKET),
                              kind="websocket")
    assert (status, ran) == (server.WS_CLOSE_CROSS_SITE, False)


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


def test_a_signed_in_browser_behind_a_proxy_that_rewrote_host_is_let_in():
    """nginx's default proxy_pass sends Host as the hub's own address, and a
    browser over plain HTTP sends no Sec-Fetch-Site: the hub's own page's
    socket and POSTs would look like another site's.  Its sign-in cookie,
    which SameSite keeps from another site's socket or POST, says they are
    not."""
    mw = _mw(PW)
    cookie = [(b"cookie", mw.signin_cookie({"server": ("x", 8420)}).encode())]
    via = [(b"origin", b"http://nas.lan"), (b"x-forwarded-for", b"192.168.1.7")]
    assert _request(mw, LOOPBACK, cookie + via, kind="websocket",
                    host=b"127.0.0.1:8420")[2]
    assert _request(mw, LOOPBACK, cookie + via, method="POST", path="/api/queue/send",
                    host=b"127.0.0.1:8420")[2]
    # Without the cookie it is refused as another site's.
    assert _request(mw, LOOPBACK, via, kind="websocket", host=b"127.0.0.1:8420")[0] \
        == server.WS_CLOSE_CROSS_SITE


def test_a_signed_in_browser_straight_to_the_hub_is_judged_by_its_origin():
    """SameSite lets the cookie go with a socket from another port of the
    same host -- the same site: straight to the hub, where Host is what the
    browser asked for, the cookie is no reason to let in another Origin."""
    mw = _mw(PW)
    cookie = [(b"cookie", mw.signin_cookie({"server": ("x", 8420)}).encode())]
    status, _, ran = _request(mw, PUBLIC, cookie + [(b"origin", b"http://192.168.1.10:3000")],
                              kind="websocket")
    assert (status, ran) == (server.WS_CLOSE_CROSS_SITE, False)
    assert _request(mw, PUBLIC, cookie + [(b"origin", b"http://192.168.1.10:8420")],
                    kind="websocket")[2]


def test_a_refused_socket_is_told_why():
    """The page may be the hub's own, behind a proxy that rewrote Host: it
    is told what to set, and stops retrying (HUB_REFUSALS in app.js)."""
    code, _, _ = _request(_mw(), LAN, [(b"origin", b"http://nas.lan")], kind="websocket")
    assert code == server.WS_CLOSE_CROSS_SITE


def test_no_page_of_the_hubs_is_shown_in_another_sites_frame_by_any_browser():
    """X-Frame-Options on every answer: no browser says where a request
    comes from over plain HTTP to a LAN address, and the picker or the
    settings in another site's frame could take its clicks."""
    for path in ("/", "/settings", "/static/resume.html", "/api/whoami"):
        _, headers, _ = _request(_mw(), LAN, path=path)
        assert headers.get(b"x-frame-options") == b"SAMEORIGIN", path


def test_a_read_is_not_refused_for_its_origin():
    """A GET's answer is no other site's to read: a CORS fetch's Origin is
    nothing to refuse it for."""
    assert _request(_mw(), LAN, [(b"origin", b"http://evil.example")])[2]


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


def test_another_sites_subresource_asks_for_no_action():
    """An <img> GET of /?cwd= switches the hub's session: it is sent to the
    page without it.  One that asks for nothing is answered, unreadably."""
    status, headers, ran = _request(_mw(), LAN, _fetch(b"cross-site", b"no-cors", b"image"),
                                    query=b"cwd=C%3A%5Cx")
    assert (status, headers.get(b"location"), ran) == (303, b"/", False)
    assert _request(_mw(), LAN, _fetch(b"cross-site", b"no-cors", b"image"))[2]


def test_a_sibling_hubs_probe_is_answered_and_not_logged(caplog):
    """The lobby asks a hub on another port of this host whether it is
    there, with a no-cors fetch: same-site, as the port is no part of the
    site.  It reads nothing, and must not fill the log."""
    caplog.set_level(logging.INFO, logger="orchestrator2")
    assert _request(_mw(), LOOPBACK, _fetch(b"same-site", b"no-cors"),
                    path="/api/whoami")[2]
    assert not any("refused" in r.getMessage() for r in caplog.records)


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


def test_a_cross_site_refusal_hides_no_other_from_the_address(caplog):
    """The log writes each address's first refusal and holds its repeats:
    a page's refused socket must not hide, for ten minutes, a refusal of
    another kind from the same browser."""
    caplog.set_level(logging.INFO, logger="orchestrator2")
    mw = _mw(PW)
    mw.lan_trust, mw._trusted_nets = "off", []     # loopback signs in too
    _request(mw, LOOPBACK, _fetch(b"cross-site", **SOCKET), kind="websocket")
    _request(mw, LOOPBACK, kind="websocket")
    said = [r.getMessage() for r in caplog.records if r.getMessage().startswith("refused")]
    assert [line.split(" from ")[0] for line in said] == [
        "refused a cross-site socket", "refused an outside socket"], said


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
def test_a_link_from_elsewhere_opens_the_page(site):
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


def test_a_sibling_hubs_link_may_ask():
    """A hub's lobby sends a tab to the session another hub on this host has
    open (lobby.js onSessionElsewhere): same-site, at top level, ?open= with
    its cwd and account."""
    status, _, ran = _request(_mw(), LOOPBACK, _fetch(b"same-site", **NAVIGATE),
                              query=b"open=abc&cwd=C%3A%5Cx&account=y")
    assert (status, ran) == (200, True)


@pytest.mark.parametrize("query,goes_to", [
    (b"cwd=C%3A%5Cx", b"/"),                     # switch the hub's session
    (b"new=1&cwd=C%3A%5Cx", b"/"),               # start one in a directory
    (b"resume=abc&rid=s1", b"/?rid=s1"),
    (b"open=abc&new=1", b"/?open=abc"),
])
def test_but_a_dev_servers_page_on_the_same_host_may_ask_nothing_else(query, goes_to):
    """Any program on another port of this host is same-site: its page must
    not switch the hub's session, or start one where it chooses."""
    status, headers, ran = _request(_mw(), LOOPBACK, _fetch(b"same-site", **NAVIGATE),
                                    query=query)
    assert (status, headers.get(b"location"), ran) == (303, goes_to, False)
    # Anything else same-site -- a script, an image -- may not.
    status, _, ran = _request(_mw(), LOOPBACK, _fetch(b"same-site", b"no-cors", b"image"),
                              query=b"open=abc")
    assert (status, ran) == (303, False)


def test_the_chat_page_at_another_path_asks_for_no_action_either():
    """The same page and scripts are a static file too."""
    status, headers, _ = _request(_mw(), LAN, _fetch(b"cross-site", **NAVIGATE),
                                  path="/static/index.html", query=b"new=1&rid=s2")
    assert (status, headers.get(b"location")) == (303, b"/static/index.html?rid=s2")


@pytest.mark.parametrize("path,goes_to", [
    ("//evil.example/x", b"/evil.example/x"),
    ("///evil.example", b"/evil.example"),
    ("/\\evil.example", b"/%5Cevil.example"),
])
def test_the_redirect_never_leaves_the_hub(path, goes_to):
    """A path of //host would make a Location of another site's address."""
    status, headers, _ = _request(_mw(), LAN, _fetch(b"cross-site", **NAVIGATE),
                                  path=path, query=b"new=1")
    assert (status, headers.get(b"location")) == (303, goes_to)


def test_what_a_link_asked_for_is_not_logged(caplog):
    """Its address can carry ?password=."""
    caplog.set_level(logging.INFO, logger="orchestrator2")
    _request(_mw(), LAN, _fetch(b"cross-site", **NAVIGATE),
             query=b"new=1&password=made-up-pw-5")
    said = " ".join(r.getMessage() for r in caplog.records)
    assert "redirected a cross-site request" in said
    assert "asked it to open or switch a session" in said
    assert "made-up-pw-5" not in said


def test_a_redirect_hides_no_refusal_from_the_address(caplog):
    """A link's harmless redirect and a page's refused socket, from one
    browser: each has its line."""
    caplog.set_level(logging.INFO, logger="orchestrator2")
    mw = _mw()
    _request(mw, LAN, _fetch(b"cross-site", **NAVIGATE), query=b"new=1")
    _request(mw, LAN, _fetch(b"cross-site", **SOCKET), kind="websocket")
    said = [r.getMessage().split(" from ")[0] for r in caplog.records]
    assert said == ["redirected a cross-site request for /",
                    "refused a cross-site socket"], said


def test_the_chat_page_is_not_shown_in_another_sites_frame():
    """Where no browser says where a request comes from, the page's own
    policy keeps it out of another site's frame."""
    assert "frame-ancestors 'self'" in server.CHAT_PAGE_CSP


def test_the_chat_page_as_a_static_file_is_sent_to_slash(monkeypatch):
    from starlette import responses
    from starlette.requests import Request
    monkeypatch.setattr(server, "RedirectResponse", responses.RedirectResponse,
                        raising=False)
    monkeypatch.setattr(server, "Response", responses.Response, raising=False)
    for path in ("index.html", "INDEX.HTML" if os.name == "nt" else "index.html"):
        req = Request({"type": "http", "method": "GET", "path": "/static/" + path,
                       "query_string": b"new=1&rid=s2", "headers": []})
        resp = asyncio.run(server.serve_static(path, req))
        assert resp.status_code == 307 and resp.headers["location"] == "/?new=1&rid=s2"
    req = Request({"type": "http", "method": "GET", "path": "/static/app.js",
                   "query_string": b"", "headers": []})
    assert asyncio.run(server.serve_static("app.js", req)).status_code == 200


def test_the_other_files_are_served_without_the_chat_page(monkeypatch, tmp_path):
    """An install or a save that has no index.html for the moment: the rest
    of static/ is served all the same."""
    from starlette import responses
    from starlette.requests import Request
    monkeypatch.setattr(server, "Response", responses.Response, raising=False)
    (tmp_path / "app.js").write_text("x", encoding="utf-8")
    monkeypatch.setattr(server, "STATIC_DIR", tmp_path)
    req = Request({"type": "http", "method": "GET", "path": "/static/app.js",
                   "query_string": b"", "headers": []})
    assert asyncio.run(server.serve_static("app.js", req)).status_code == 200


def test_the_browsers_own_link_may_ask():
    """A typed address, a bookmark, the launcher's."""
    status, _, ran = _request(_mw(), LAN, _fetch(b"none", **NAVIGATE),
                              query=b"new=1&cwd=C%3A%5Cx")
    assert (status, ran) == (200, True)
