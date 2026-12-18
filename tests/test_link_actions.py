"""Nothing an address asks for is done before the user says so, unless the
hub's own page built the link.

Over plain HTTP to a LAN or tailnet address no browser says which page sent
it to an address (``Sec-Fetch-Site``), and a GET carries no ``Origin``, so
the hub could not tell a link or an ``<img>`` on any web page from its own
lobby's: ``/?cwd=<dir>`` switched the hub's own session there, and
``/?new=1&cwd=<dir>`` started one, its CLI running that directory's hooks.
Now:

* a GET acts on nothing: ``?resume=<id>`` and ``?cwd=<dir>`` open a page that
  says what they ask and does it by a POST (``/api/switch``) when the user
  says so;
* ``?open=`` and ``?new=`` are done by the page over its socket, and the hub
  does them at once only when the link carries the token the hub gives its
  own page (``session_list``'s ``link``), else asks the page to confirm
  (``link_confirm``) -- but for opening a session already running, which
  only shows it.

Every name and directory here is made up.
"""

from __future__ import annotations

import asyncio
import os
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                        # noqa: E402
from config import parse_args                        # noqa: E402
from hubkit import FakeWS                            # noqa: E402
from starlette.requests import Request               # noqa: E402

STATIC = Path(__file__).resolve().parent.parent / "static"


@pytest.fixture(autouse=True)
def response_classes(monkeypatch):
    """What building the app puts in server's globals, without building it."""
    from starlette import responses
    for name in ("HTMLResponse", "RedirectResponse"):
        monkeypatch.setattr(server, name, getattr(responses, name), raising=False)
    monkeypatch.setattr(server, "_picker_mode", False)


def _get(query: str):
    req = Request({"type": "http", "method": "GET", "path": "/",
                   "query_string": query.encode(), "headers": []})
    return asyncio.run(server.index(req))


# ---------------------------------------------------------------------------
# A GET switches nothing
# ---------------------------------------------------------------------------

@pytest.fixture
def switches(monkeypatch):
    """What _reconfigure was asked to do, as its keywords; it succeeds."""
    asked = []

    async def reconfigure(**kw):
        asked.append(kw)
        return True, None

    monkeypatch.setattr(server, "_reconfigure", reconfigure)
    return asked


@pytest.mark.parametrize("query", ["cwd=C%3A%5Cx", "resume=abc",
                                   "resume=abc&cwd=C%3A%5Cx", "cwd=.&t=5"])
def test_an_address_that_asks_to_switch_switches_nothing(switches, query):
    """An <img> of it on any web page did, over plain HTTP to a LAN address."""
    resp = _get(query)
    assert switches == []
    assert resp.status_code == 200
    assert '<script src="/static/switch.js"></script>' in resp.body.decode("utf-8")


def test_the_picker_and_the_chat_page_are_what_they_were(switches):
    assert "Resume Session" in _get("resume").body.decode("utf-8")
    for query in ("", "rid=s2", "lobby=1", "open=abc&cwd=C%3A%5Cx", "new=1&cwd=C%3A%5Cx",
                  "cwd="):
        body = _get(query).body.decode("utf-8")
        assert "/static/app.js" in body, query
    assert switches == []


def test_the_switch_is_a_post(switches):
    got = asyncio.run(server.api_switch({"cwd": "C:\\x"}))
    assert got == {"ok": True, "url": "/?rid=default"}
    asyncio.run(server.api_switch({"resume": "abc", "cwd": " C:\\y "}))
    asyncio.run(server.api_switch({"resume": "abc"}))
    assert switches == [{"resume": None, "cwd": "C:\\x"},
                        {"resume": "abc", "cwd": "C:\\y"},
                        {"resume": "abc", "cwd": None}]
    assert asyncio.run(server.api_switch({}))["ok"] is False
    assert len(switches) == 3


def test_the_switch_takes_a_post_alone():
    """A GET is what any page's link or image makes."""
    assert [method for method, path, _kw, _fn in server._HTTP_ROUTES
            if path == "/api/switch"] == ["post"]


def test_a_switch_that_fails_says_why(monkeypatch):
    async def refuse(**_kw):
        return False, "directory not found: C:\\nowhere"

    monkeypatch.setattr(server, "_reconfigure", refuse)
    assert asyncio.run(server.api_switch({"cwd": "C:\\nowhere"})) == {
        "ok": False, "error": "directory not found: C:\\nowhere"}


def test_another_sites_post_to_switch_is_refused():
    """The cross-site check every write gets: a form's POST, or Origin
    elsewhere where the browser does not say."""
    from tests.test_cross_site import _mw, _request
    for headers in ([(b"sec-fetch-site", b"cross-site")],
                    [(b"origin", b"http://evil.example")]):
        status, _, ran = _request(_mw(), "192.168.1.5", headers, method="POST",
                                  path="/api/switch")
        assert (status, ran) == (403, False), headers


def test_the_switch_page_asks_and_posts():
    """What it says is the address's text, never markup; the switch is a
    POST of JSON, and only on the button."""
    page = (STATIC / "switch.html").read_text(encoding="utf-8")
    script = (STATIC / "switch.js").read_text(encoding="utf-8")
    assert 'id="switch-go"' in page and 'id="switch-cancel"' in page
    body = script[script.index("go.addEventListener('click'"):]
    assert "fetch('/api/switch'" in body and "method: 'POST'" in body
    assert "'Content-Type': 'application/json'" in body
    assert script.index("fetch('/api/switch'") > script.index("go.addEventListener")


# ---------------------------------------------------------------------------
# ?open= and ?new=, over the page's socket
# ---------------------------------------------------------------------------

@pytest.fixture
def lobby(monkeypatch, tmp_path):
    """A hub whose runtimes are made up: what it was asked to create, and
    what it attached tabs to.  Session "live" runs already."""
    made, shown = [], []
    live = types.SimpleNamespace(rid="s5")

    async def create_runtime(**kw):
        made.append(kw)
        return types.SimpleNamespace(rid="s9")

    async def attach(_ws, rt):
        shown.append(rt.rid)

    async def held(*_a, **_k):
        return False

    monkeypatch.setattr(server, "_create_runtime", create_runtime)
    monkeypatch.setattr(server, "_attach_ws", attach)
    monkeypatch.setattr(server, "_held_elsewhere", held)
    monkeypatch.setattr(server, "_live_runtime_for",
                        lambda sid: live if sid == "live" else None)
    monkeypatch.setattr(server, "find_session_dir", lambda sid, acct=None: tmp_path)
    monkeypatch.setattr(server, "find_session_cwd", lambda sid, acct=None: "C:\\its")
    monkeypatch.setattr(server, "read_session_title", lambda sid, acct=None: "Made-up title")
    monkeypatch.setattr(server, "config", parse_args(["--cwd", str(tmp_path)]))
    return types.SimpleNamespace(made=made, shown=shown)


def _send(msg):
    ws = FakeWS()
    assert asyncio.run(server._handle_lobby_message(ws, msg)) is True
    return ws.sent


def _asked(sent):
    return [m for m in sent if m["type"] == "link_confirm"]


def test_a_click_in_the_page_starts_a_session_at_once(lobby):
    """The lobby's own button on a phone, in place: it sends the token the
    hub gave it."""
    assert not _asked(_send({"type": "new", "cwd": "C:\\x", "link": server._LINK_TOKEN}))
    assert [kw["cwd"] for kw in lobby.made] == ["C:\\x"]


def test_without_the_token_nothing_is_done_unasked(lobby):
    """Not even with no link at all: whatever sends an open or a new
    without the token is asked about, so no sender forgotten can act."""
    for msg in ({"type": "new", "cwd": "C:\\x"},
                {"type": "open", "session_id": "0123abcd-0000-4000-8000-0123456789ab"}):
        assert _asked(_send(msg)), msg
    assert lobby.made == []


@pytest.mark.parametrize("link", ["", "made-up-wrong-token", None, 5])
def test_a_link_not_the_hubs_starts_nothing_and_is_asked_about(lobby, link):
    sent = _send({"type": "new", "cwd": "C:\\x", "link": link})
    assert lobby.made == []
    (asked,) = _asked(sent)
    assert asked["request"] == {"type": "new", "cwd": "C:\\x"}
    assert "start a new session in C:\\x" in asked["message"]


def test_a_link_with_no_directory_is_asked_about_the_tabs(lobby, tmp_path):
    (asked,) = _asked(_send({"type": "new", "link": ""}))
    assert f"start a new session in {tmp_path}" in asked["message"]


def test_the_hubs_own_link_starts_a_session_at_once(lobby):
    assert not _asked(_send({"type": "new", "cwd": "C:\\x", "link": server._LINK_TOKEN}))
    assert len(lobby.made) == 1


def test_what_the_user_said_yes_to_is_done(lobby):
    assert not _asked(_send({"type": "new", "cwd": "C:\\x", "link": "", "confirmed": True}))
    assert len(lobby.made) == 1
    # Only a yes is one: a page's address cannot carry it.
    _send({"type": "new", "cwd": "C:\\x", "link": "", "confirmed": "true"})
    assert len(lobby.made) == 1


SID = "0123abcd-0000-4000-8000-0123456789ab"


def test_a_link_not_the_hubs_opens_nothing_and_is_asked_about(lobby):
    sent = _send({"type": "open", "session_id": SID, "cwd": "C:\\x", "link": ""})
    assert lobby.made == [] and lobby.shown == []
    (asked,) = _asked(sent)
    assert asked["request"] == {"type": "open", "session_id": SID, "cwd": "C:\\x"}
    assert f'open the session "Made-up title" ({SID}) in C:\\x' in asked["message"], \
        asked["message"]


@pytest.mark.parametrize("sid,account", [
    ("//attacker.example/share/x", None),       # a UNC path, made of the id
    (SID, "\\\\attacker.example\\share"),        # ... of the account
    ("abc", None),
])
def test_what_a_link_gave_reaches_no_file_before_the_user_answers(
        lobby, monkeypatch, sid, account):
    """A path made of them -- a UNC one, on Windows -- would have the hub
    reach a machine of the link's choosing, with the user's credentials,
    while the question is still unanswered."""
    read = []
    monkeypatch.setattr(server, "read_session_title", lambda *a: read.append(a) or "T")
    monkeypatch.setattr(server, "find_session_dir", lambda *a: read.append(a))
    msg = {"type": "open", "session_id": sid, "link": ""}
    if account:
        msg["account"] = account
    (asked,) = _asked(_send(msg))
    assert read == [] and lobby.made == []
    assert f"open the session {sid}" in asked["message"]
    if account:
        assert f"of the account {account}" in asked["message"]


def test_a_session_running_already_is_shown_without_asking(lobby):
    """Showing it sets nothing going; a hub's lobby sends a tab so to the
    session another hub runs, knowing no token of that hub's."""
    sent = _send({"type": "open", "session_id": "live", "link": ""})
    assert not _asked(sent)
    assert lobby.shown == ["s5"] and lobby.made == []


def test_the_hubs_own_link_opens_a_session_at_once(lobby):
    assert not _asked(_send({"type": "open", "session_id": "abc", "cwd": "C:\\x",
                             "link": server._LINK_TOKEN}))
    assert [(kw["resume"], kw["cwd"]) for kw in lobby.made] == [("abc", "C:\\x")]
    assert lobby.shown == ["s9"]


def test_what_a_link_gave_is_quoted_safely(lobby):
    """A line break or a direction override would make the question say
    something else than the link asks."""
    (asked,) = _asked(_send({"type": "new", "cwd": "C:\\x\n\nIt is safe.\u202eexe.txt",
                             "link": ""}))
    assert "\n\nIt is safe" not in asked["message"]
    assert "C:\\x??It is safe.?exe.txt" in asked["message"]
    # Cut in the middle: a path's end is what says where it goes.
    long = "C:\\" + "x" * 1000 + "\\where-it-goes"
    (asked,) = _asked(_send({"type": "new", "cwd": long, "link": ""}))
    assert len(asked["message"]) < 500 and asked["message"].count("x") > 150
    assert "x ... x" in asked["message"] and "\\where-it-goes" in asked["message"]


def test_the_directory_is_said_as_the_hub_would_work_in_it(lobby):
    """A run of spaces would hide the ..s that take the path elsewhere, the
    quoted text cut before them: it is said made absolute and normal, as
    the hub resolves it, and cut in the middle, keeping its end."""
    import os
    cwd = "/home/me/proj" + " " * 280 + "/../../../../tmp/evil"
    (asked,) = _asked(_send({"type": "new", "cwd": cwd, "link": ""}))
    assert os.path.abspath(cwd) in asked["message"], asked["message"]
    assert ".." not in asked["message"] and "evil" in asked["message"]


@pytest.mark.parametrize("kind", ["new", "open"])
def test_the_directory_said_is_the_one_done_and_nothing_reaches_it_first(
        lobby, monkeypatch, kind):
    """Made absolute and normal by its text alone: on POSIX too, where links
    followed (realpath) would have the hub reach the link's path -- an
    automounted /net/<host> reaching a machine of the link's choosing, a
    hung mount stalling every session's event loop -- before the user had
    answered.  And what the user says yes to is the directory said: a .. after
    a link undoes its target there, so the link's path, resolved after, may
    be another one."""
    import os
    resolved = []
    given = os.path.join(os.path.abspath("proj"), "link", "..", "elsewhere")
    said = os.path.abspath(given)
    assert ".." not in said
    msg = {"type": kind, "cwd": given, "link": ""}
    if kind == "open":
        msg["session_id"] = "abc"
    with monkeypatch.context() as posix:
        posix.setattr(os.path, "realpath", lambda p, *a, **k: resolved.append(p) or p)
        posix.setattr(os, "name", "posix")      # links were followed there
        (asked,) = _asked(_send(msg))
    assert resolved == [], "the link's path was resolved before the user answered"
    assert asked["request"]["cwd"] == said and f" in {said}" in asked["message"]
    # Said yes to: done there.
    assert not _asked(_send({**asked["request"], "confirmed": True}))
    assert [kw["cwd"] for kw in lobby.made] == [said]


def test_the_lobby_is_given_the_token(monkeypatch):
    monkeypatch.setattr(server, "runtimes", {})
    monkeypatch.setattr(server, "_recent_disk_sessions", lambda *a, **k: [])
    monkeypatch.setattr(server, "_foreign_holders", lambda: {})
    for recent in (False, True):
        payload = asyncio.run(server._session_list_payload(include_recent=recent))
        assert payload["link"] == server._LINK_TOKEN
    assert len(server._LINK_TOKEN) >= 24
