"""The sign-in cookie: an HMAC under a key the hub's account keeps in a file.

It is an HMAC, under a random key of 32 bytes kept in
``<account>/orchestrator2/sign-in-key``, of the password's hash, so it tells
nothing of the password to whoever copies it, and cannot be cracked for it.
Changing the password signs every device out, and so does replacing the key
(``/sign-out-all``, which also closes the sockets signed-in browsers hold,
or deleting the file before a start).  A restart, a ``--detach`` child and
a ⟳ Restart's replacement read the same file, so none of them signs anyone
out; a hub of another account has a key of its own.  A cookie of the old
kind, a plain SHA-256 of the password, is refused, and deleted from the
browser that sends it.

All passwords here are made up.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import stat
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import account                                       # noqa: E402
import commands                                      # noqa: E402
import file_replace                                  # noqa: E402
import server                                        # noqa: E402
import session                                       # noqa: E402
from config import parse_args                        # noqa: E402
from hubkit import a_hub_time                        # noqa: E402
from server import _ExternalAuthMiddleware           # noqa: E402
from tests.test_external_auth import _inner_app      # noqa: E402
from refusals import (WINDOWS_ONLY, held_for_a_moment,  # noqa: E402
                      refuse_replace)

PW = "made-up-pw-1"
OTHER_PW = "made-up-pw-2"


@pytest.fixture
def acct(tmp_path):
    """A hub account of the test's own: its sign-in key goes there."""
    path = tmp_path / "acct"
    path.mkdir()
    account.set_hub_account(str(path))
    return path


def _request(mw, *, ip="8.8.8.8", headers=(), port=8420, scheme="http",
             kind="http"):
    """One request or socket through *mw* from *ip*, on this machine's
    *port*: (status or close code, response headers as a list, ran)."""
    scope = {"type": kind, "path": "/", "client": (ip, 50000),
             "server": ("192.168.1.10", port) if port else None,
             "headers": list(headers), "query_string": b"",
             "scheme": scheme}
    sent = []
    ran = []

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
    for m in sent:
        if m["type"] == "http.response.start":
            return m["status"], [(bytes(k), bytes(v)) for k, v in m["headers"]], bool(ran)
        if m["type"] == "websocket.close":
            return m["code"], [], bool(ran)
    return None, [], bool(ran)


def _basic(password):
    return [(b"authorization",
             b"Basic " + base64.b64encode((":" + password).encode()))]


def _set_cookies(headers):
    return [v.decode() for k, v in headers if k == b"set-cookie"]


def _signed_in(mw, port=8420, **kw):
    """Sign in to *mw* with the made-up password: the cookie it sets, as a
    browser sends it back ("name=value")."""
    status, headers, ran = _request(mw, headers=_basic(PW), port=port, **kw)
    assert status == 200 and ran
    (cookie,) = _set_cookies(headers)
    return cookie.split(";")[0]


def _with(cookie):
    return [(b"cookie", cookie.encode())]


def _lets_in(mw, cookie, port=8420, kind="http"):
    return _request(mw, headers=_with(cookie), port=port, kind=kind)[2]


def _mw(password=PW, key=None):
    return _ExternalAuthMiddleware(_inner_app, password=password,
                                   signin_key=key or server._signin_key())


# ---------------------------------------------------------------------------
# What the cookie is
# ---------------------------------------------------------------------------

def test_the_cookie_signs_a_browser_in(acct):
    mw = _mw()
    cookie = _signed_in(mw)
    for kind in ("http", "websocket"):
        assert _lets_in(mw, cookie, kind=kind), kind
    assert not _lets_in(mw, cookie.split("=")[0] + "=v1.forged")


def test_the_cookie_tells_nothing_of_the_password(acct):
    """Made under a key nobody outside has: two keys, one password, two
    cookies -- so it cannot be worked out from the password, nor the password
    from it, without the key."""
    a = _signed_in(_mw(key=b"\1" * 32)).split("=", 1)[1]
    b = _signed_in(_mw(key=b"\2" * 32)).split("=", 1)[1]
    assert a != b
    for leak in (hashlib.sha256(b"orch2-auth:" + PW.encode()).hexdigest(),
                 hashlib.sha256(PW.encode()).hexdigest(), PW):
        assert leak not in a


def test_a_password_change_signs_every_device_out(acct):
    cookie = _signed_in(_mw())
    assert _lets_in(_mw(), cookie), "a restart with the same password"
    assert not _lets_in(_mw(password=OTHER_PW), cookie)


def test_a_new_key_signs_every_device_out(acct):
    cookie = _signed_in(_mw())
    session.signin_key_path().unlink()
    assert not _lets_in(_mw(), cookie), "the key file was deleted"


def test_an_old_sha256_cookie_is_refused_and_deleted(acct):
    """It may have crossed the network unencrypted: it opens nothing, under
    its old name or the new one, and the browser is told to drop it."""
    mw = _mw()
    old = hashlib.sha256(b"orch2-auth:" + PW.encode()).hexdigest()
    for cookie in (f"orch2_auth={old}", f"orch2_signin_8420={old}"):
        status, headers, ran = _request(mw, headers=_with(cookie))
        assert status == 401 and not ran, cookie
    status, headers, _ = _request(mw, headers=_with(f"orch2_auth={old}"))
    assert any(c.startswith("orch2_auth=;") and "Max-Age=0" in c
               for c in _set_cookies(headers)), _set_cookies(headers)
    # From the LAN too, where it is sent with every request just the same.
    status, headers, ran = _request(mw, ip="192.168.1.5",
                                    headers=_with(f"orch2_auth={old}"))
    assert ran and any(c.startswith("orch2_auth=;") for c in _set_cookies(headers))


def test_a_cookie_is_its_hubs_alone():
    """Browsers keep cookies by host, not port: two hubs reached at one host
    must not overwrite each other's, nor take each other's."""
    mw = _ExternalAuthMiddleware(_inner_app, password=PW, signin_key=b"\3" * 32)
    cookie = _signed_in(mw, port=8420)
    assert cookie.startswith("orch2_signin_8420=")
    other = cookie.replace("orch2_signin_8420=", "orch2_signin_8421=")
    assert _lets_in(mw, other, port=8421), "the same hub on its own port"
    assert not _lets_in(mw, cookie, port=8421)


def test_a_cookie_is_named_for_the_port_a_proxy_says_the_browser_asked_for():
    """Apache's ProxyPass rewrites Host to the backend's and puts the
    browser's in X-Forwarded-Host."""
    mw = _ExternalAuthMiddleware(_inner_app, password=PW, signin_key=b"\3" * 32)
    status, headers, _ = _request(mw, headers=_basic(PW) + [
        (b"host", b"10.0.0.2:8420"), (b"x-forwarded-host", b"home.example:9002")])
    (cookie,) = _set_cookies(headers)
    assert cookie.startswith("orch2_signin_9002="), cookie


def test_a_cookie_is_named_for_the_port_the_browser_asked_for():
    """Two hubs on two machines, both listening on 8420, reached at one host
    through forwarded ports or tunnels (ssh -L 9001, 9002): the port that
    tells them apart is the one in the browser's Host."""
    mw = _ExternalAuthMiddleware(_inner_app, password=PW, signin_key=b"\3" * 32)
    for host, name in ((b"localhost:9001", "orch2_signin_9001="),
                       (b"hub.example", "orch2_signin_8420="),     # no port: the hub's
                       (b"h:notaport", "orch2_signin_8420=")):
        status, headers, _ = _request(mw, headers=_basic(PW) + [(b"host", host)])
        (cookie,) = _set_cookies(headers)
        assert cookie.startswith(name), (host, cookie)
        assert _lets_in(mw, cookie.split(";")[0], port=8420) is (name.endswith("8420="))


# ---------------------------------------------------------------------------
# The key's file
# ---------------------------------------------------------------------------

def test_the_key_is_made_once_and_kept(acct):
    path = session.signin_key_path()
    assert path == acct / "orchestrator2" / "sign-in-key"
    assert not path.exists()
    key = server._signin_key()
    assert len(key) == 32 and path.is_file()
    assert server._signin_key() == key, "a second start made a new one"


@pytest.mark.skipif(os.name != "posix", reason="Windows keeps it in the user's "
                    "profile, which other users cannot read; no mode bits to check")
def test_the_key_file_is_its_owners_alone(acct):
    server._signin_key()
    assert stat.S_IMODE(session.signin_key_path().stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits")
def test_a_key_file_others_can_read_is_made_the_owners_alone(acct, caplog):
    server._signin_key()
    path = session.signin_key_path()
    path.chmod(0o644)
    server._signin_key()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("held", ["not a key\n", "abcd\n", "", "ab" * 33])
def test_a_key_file_that_holds_no_key_is_replaced(acct, caplog, held):
    path = session.signin_key_path()
    path.parent.mkdir(parents=True)
    path.write_text(held, encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="orchestrator2"):
        key = server._signin_key()
    assert len(key) == 32 and server._signin_key() == key
    assert any("sign-in key" in r.getMessage() for r in caplog.records)


@WINDOWS_ONLY
def test_a_key_file_held_open_for_a_moment_is_replaced_all_the_same(acct, caplog,
                                                                    monkeypatch):
    """Windows refuses to rename onto a file another process holds open -- a
    virus scanner reading the file just written, here a moment after the
    hub found it held no key: the hub tries again (replace_retrying), and
    keeps its key there rather than use one of this run's own, which a
    restart would replace."""
    path = session.signin_key_path()
    path.parent.mkdir(parents=True)
    path.write_text("not a key\n", encoding="utf-8")
    refused, _slept = refuse_replace(monkeypatch, 3)
    with caplog.at_level(logging.WARNING, logger="orchestrator2"):
        key = server._signin_key()
    assert len(refused) == 3
    assert server._read_secret(path) == key and server._signin_key() == key
    assert not any("could not keep it" in r.getMessage() for r in caplog.records)
    assert [p.name for p in path.parent.iterdir()] == ["sign-in-key"]


def test_a_key_missing_while_another_hub_renames_a_new_one_over_it_is_read(acct,
                                                                         monkeypatch):
    """Another hub of the account replacing the key (/sign-out-all) as this
    one starts: while its rename is under way the file is missing, the
    write's temporary file beside it.  Taken for no key by a look before
    the read, this hub made its own in the gap, the other's rename landed
    over it, and this hub signed browsers in under a key no other hub
    accepts (Fable review of ``e2e3bbc..5c68577``).  Read once the rename
    is done, as every file kept whole is (file_replace.open_retrying)."""
    path = session.signin_key_path()
    path.parent.mkdir(parents=True)
    theirs = bytes(range(server._SECRET_BYTES))
    tmp = file_replace.temp_beside(path)
    tmp.write_bytes(theirs.hex().encode("ascii") + b"\n")

    def rename_done(_secs):
        if tmp.exists():
            os.replace(tmp, path)

    a_hub_time(monkeypatch, of=file_replace, sleep=rename_done)
    assert server._signin_key() == theirs
    assert [p.name for p in path.parent.iterdir()] == ["sign-in-key"]


@WINDOWS_ONLY
def test_a_key_file_held_open_for_a_moment_is_read_all_the_same(acct, caplog,
                                                                monkeypatch):
    """For real: Windows refuses the read too while another process holds
    the file -- a virus scanner, another hub of the account replacing it:
    the hub tries again (open_retrying) and signs browsers in under the
    account's key, rather than one of this run's own, which a restart
    would replace, signing every browser out."""
    key = server._signin_key()
    with held_for_a_moment(monkeypatch, session.signin_key_path()) as slept, \
            caplog.at_level(logging.WARNING, logger="orchestrator2"):
        assert server._signin_key() == key
    assert slept and not any("could not keep it" in r.getMessage()
                             for r in caplog.records)


@WINDOWS_ONLY
def test_a_key_file_held_open_for_good_is_given_up_on(acct, caplog, monkeypatch):
    """Not for ever: after about a second the hub takes a key of its own,
    as for any file it cannot write.  And /sign-out-all, which runs on the
    hub's event loop, never waits there: it tries once, and says the new
    key was not kept rather than that it was."""
    path = session.signin_key_path()
    path.parent.mkdir(parents=True)
    path.write_text("not a key\n", encoding="utf-8")
    refused, _slept = refuse_replace(monkeypatch, 10 ** 6)
    with caplog.at_level(logging.WARNING, logger="orchestrator2"):
        key = server._signin_key()
    assert len(refused) == file_replace._TRIES
    assert len(key) == 32 and path.read_text(encoding="utf-8") == "not a key\n"
    assert any("could not keep it" in r.getMessage() for r in caplog.records)
    mw = _ExternalAuthMiddleware(_inner_app, password=PW, signin_key=key)
    monkeypatch.setattr(server, "_auth_middleware", mw)
    generation = mw.signin_generation

    async def on_the_loop():
        return server._sign_everyone_out()

    said = asyncio.run(on_the_loop())
    assert "could not be kept" in said and mw.signin_generation == generation + 1
    assert len(refused) == file_replace._TRIES + 1
    assert path.read_text(encoding="utf-8") == "not a key\n"


def test_a_key_made_meanwhile_is_not_overwritten(acct):
    """Two hubs of one account starting at once: the second takes the
    first's key rather than replace it, signing out whoever signed in."""
    key = server._signin_key()
    assert server._write_secret(session.signin_key_path(), b"\x09" * 32,
                                replace=False) is False
    assert server._signin_key() == key


def test_a_file_system_without_hard_links_keeps_the_key_too(acct, monkeypatch):
    """FAT, exFAT, some network shares: os.link fails there, and the key
    must still be kept, or every restart signs everyone out."""
    def no_links(src, dst):
        raise OSError(1, "Incorrect function")

    monkeypatch.setattr(server.os, "link", no_links)
    key = server._signin_key()
    assert server._read_secret(session.signin_key_path()) == key
    assert [p.name for p in session.signin_key_path().parent.iterdir()] == [
        "sign-in-key"], "a temporary file was left behind"
    assert server._signin_key() == key
    assert server._write_secret(session.signin_key_path(), b"\x09" * 32,
                                replace=False) is False


def test_a_key_that_cannot_be_kept_lasts_the_run(acct, caplog):
    """Its place taken by a folder: the hub still signs browsers in, with a
    key of its own, and says that a restart will sign them out."""
    path = session.signin_key_path()
    path.mkdir(parents=True)
    with caplog.at_level(logging.WARNING, logger="orchestrator2"):
        a, b = server._signin_key(), server._signin_key()
    assert len(a) == 32 and a != b
    assert any(str(path) in r.getMessage() for r in caplog.records), caplog.text


def test_each_account_has_a_key_of_its_own(tmp_path):
    keys = []
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        account.set_hub_account(str(tmp_path / name))
        keys.append(server._signin_key())
    assert keys[0] != keys[1]


def test_the_key_is_never_logged(acct, caplog, monkeypatch):
    with caplog.at_level(logging.DEBUG):
        key = server._signin_key()
        _hub(monkeypatch)
        _sign_out_all()
    new = session.signin_key_path().read_text(encoding="ascii").strip()
    for secret in (key.hex(), new):
        assert secret not in caplog.text


# ---------------------------------------------------------------------------
# A restart, --detach and Restart sign nobody out
# ---------------------------------------------------------------------------

def test_a_restart_keeps_the_key(acct, monkeypatch):
    cookie = _signed_in(_hub(monkeypatch))
    assert _lets_in(_hub(monkeypatch), cookie)
    assert _lets_in(_mw(), cookie)


@pytest.mark.parametrize("handed", ["detach", "restart"])
def test_the_hub_a_hub_starts_finds_the_same_key(tmp_path, handed):
    """A --detach child and a Restart's replacement are given the account in
    their environment (_detach_child_env; api_restart, through child_env),
    and read the key from where this hub did."""
    acct = tmp_path / "acct"
    acct.mkdir()
    cfg = parse_args(["--config-dir", str(acct)])
    account.set_hub_account(cfg.config_dir)
    key = server._signin_key()
    env = (server._detach_child_env(cfg) if handed == "detach"
           else account.child_env(cfg.config_dir))
    out = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); import account, session; "
         "account.adopt_from_environment(); print(session.signin_key_path())",
         ROOT],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    assert os.path.normcase(out.stdout.strip()) == os.path.normcase(
        str(session.signin_key_path()))
    assert server._read_secret(session.signin_key_path()) == key


# ---------------------------------------------------------------------------
# The cookie's attributes
# ---------------------------------------------------------------------------

def _attributes(mw, **kw):
    status, headers, _ = _request(mw, headers=_basic(PW), **kw)
    (cookie,) = _set_cookies(headers)
    return [a.strip() for a in cookie.split(";")[1:]]


def test_a_cookie_stays_until_the_password_or_the_key_changes(acct):
    """No expiry of the hub's: the most a browser keeps one, renewed each
    time it is used."""
    attrs = _attributes(_mw())
    assert f"Max-Age={400 * 86400}" in attrs
    mw = _mw()
    cookie = _signed_in(mw)
    status, headers, ran = _request(mw, headers=_with(cookie))
    assert ran and any(c.startswith(cookie + ";") for c in _set_cookies(headers))


def test_a_cookie_is_httponly_and_samesite_lax(acct):
    attrs = _attributes(_mw())
    assert "HttpOnly" in attrs and "SameSite=Lax" in attrs and "Path=/" in attrs


@pytest.mark.parametrize("scheme,headers,secure", [
    ("http", [], False),
    ("https", [], True),
    ("http", [(b"x-forwarded-proto", b"https")], True),
    ("http", [(b"x-forwarded-proto", b"https, http")], True),
    ("http", [(b"x-forwarded-proto", b"http")], False),
    ("http", [(b"forwarded", b'for=203.0.113.9;proto=https;host="hub.example"')], True),
    ("http", [(b"forwarded", b"for=203.0.113.9;proto=http")], False),
], ids=["http", "https", "xfp", "xfp-chain", "xfp-http", "forwarded", "forwarded-http"])
def test_secure_only_when_the_browser_came_over_https(acct, scheme, headers, secure):
    """Behind a proxy that does TLS, the proxy says so; a Secure cookie
    over plain HTTP would not be kept at all."""
    status, resp, _ = _request(_mw(), headers=_basic(PW) + headers, scheme=scheme)
    (cookie,) = _set_cookies(resp)
    assert ("Secure" in [a.strip() for a in cookie.split(";")]) is secure


# ---------------------------------------------------------------------------
# The throttle still honours a cookie, and only a cookie
# ---------------------------------------------------------------------------

def test_a_cookie_still_survives_someone_elses_lockout(acct):
    mw = _mw()
    cookie = _signed_in(mw)
    for _ in range(mw._FREE_ATTEMPTS + 3):
        _request(mw, ip="1.2.3.4", headers=_basic("wrong-made-up"))
    assert mw._lockout_remaining() > 0
    assert _lets_in(mw, cookie)
    assert mw._lockout_remaining() > 0, "the owner's cookie lifted the lockout"


# ---------------------------------------------------------------------------
# /sign-out-all
# ---------------------------------------------------------------------------

ON = ("--external-access", "on", "--external-password", PW)


def _hub(monkeypatch, argv=ON):
    """The hub's middleware, built as a hub launched with *argv* builds it."""
    monkeypatch.setattr(commands, "hub_external_access", None)
    monkeypatch.setattr(commands, "sign_everyone_out", None)
    monkeypatch.setattr(server, "_external_auth", None)
    monkeypatch.setattr(server, "_auth_middleware", None)
    monkeypatch.setattr(server, "config", parse_args(list(argv)))
    return server.build_app()


def _sign_out_all():
    """What /sign-out-all, run in the hub, says."""
    from state import State
    result = commands._cmd_sign_out_all("", State(), server.config)
    return result.messages[0]["data"]["message"]


def test_sign_out_all_signs_every_device_out(acct, monkeypatch):
    app = _hub(monkeypatch)
    cookie = _signed_in(app)
    before = session.signin_key_path().read_bytes()
    said = _sign_out_all()
    assert "signed every browser out" in said.lower(), said
    assert not _lets_in(app, cookie), "the running hub still took it"
    assert session.signin_key_path().read_bytes() != before
    assert not _lets_in(_mw(), cookie), "the next start took it again"
    assert _lets_in(app, _signed_in(app)), "nobody can sign in again"
    # And it says what it cannot do: a browser that remembers the password.
    assert "change the password" in said, said


def _socket_scope(mw, headers=(), ip="8.8.8.8", query=b""):
    """The scope of a socket *mw* let in, as its handler sees it; None if it
    was refused."""
    seen = {}

    async def app(s, receive, send):
        seen["scope"] = s

    async def receive():
        return {"type": "websocket.connect"}

    async def send(_message):
        pass

    mw.app = app
    asyncio.run(mw({"type": "websocket", "path": "/ws", "client": (ip, 5),
                    "server": ("192.168.1.10", 8420), "headers": list(headers),
                    "query_string": query, "scheme": "ws"}, receive, send))
    return seen.get("scope")


class _Socket:
    """A socket of the hub's, as _ws_clients holds one: what was sent on it,
    and its closing, in order."""

    def __init__(self, scope):
        self.scope = scope
        self.closed = None
        self.events = []

    async def send_text(self, text):
        if self.closed:
            raise RuntimeError("sent after the close")
        self.events.append("text")

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)
        self.events.append("close")


def test_sign_out_all_closes_the_sockets_signed_in_browsers_hold(acct, monkeypatch):
    """A lost phone's open tab keeps the socket it was admitted on when it
    signed in, until something closes it: /sign-out-all does, telling the
    page to sign in again.  A LAN socket, which signed in to nothing, stays."""
    app = _hub(monkeypatch)
    by_cookie = _Socket(_socket_scope(app, _with(_signed_in(app))))
    by_password = _Socket(_socket_scope(app, query=b"password=" + PW.encode()))
    lan = _Socket(_socket_scope(app, ip="192.168.1.5"))
    assert by_cookie.scope and by_password.scope and lan.scope
    monkeypatch.setattr(server, "_ws_clients", {by_cookie, by_password, lan})
    monkeypatch.setattr(server, "_leaving_ws", set())
    import ws_channel

    async def run():
        for ws in (by_cookie, by_password, lan):
            ws_channel.register(ws)
        said = _sign_out_all()
        await asyncio.sleep(0)
        # Its answer, which goes out after the command returns: the tab that
        # ran it is signed out too, and must see it first.
        ws_channel.send(by_cookie, {"type": "system_msg", "data": {"message": said}})
        await asyncio.sleep(0.6)            # the closes it scheduled
        for ws in (by_cookie, by_password, lan):
            ws_channel.unregister(ws)
        return said

    said = asyncio.run(run())
    for signed_in in (by_cookie, by_password):
        assert signed_in.closed == (server.WS_CLOSE_SIGN_IN,
                                    "Signed out: sign in again with the password.")
    assert lan.closed is None
    assert by_cookie.events == ["text", "close"], "closed before its answer went"
    assert "closed the 2 connection(s)" in said, said
    # As tabs that left, not tabs asleep: their sessions' idle timers run.
    assert server._leaving_ws == {by_cookie, by_password}


def test_the_hub_closes_a_socket_that_registers_after_a_sign_out(acct, monkeypatch):
    """Through the real endpoint: a socket the middleware let in under the
    old key, registering only after /sign-out-all looked, is closed there."""
    from session_runtime import SessionRuntime
    from state import init_state_from_config

    app = _hub(monkeypatch)
    old_scope = _socket_scope(app, _with(_signed_in(app)))
    _sign_out_all()
    cfg = parse_args([])
    rt = SessionRuntime(config=cfg, state=init_state_from_config(cfg), rid="s-late")
    monkeypatch.setattr(server, "runtimes", {rt.rid: rt})
    monkeypatch.setattr(server, "_ws_runtime", {})
    monkeypatch.setattr(server, "_ws_clients", set())
    monkeypatch.setattr(server, "_leaving_ws", set())

    async def light_attach(ws, r):
        r.add_client(ws)
        server._ws_runtime[ws] = r

    async def nothing(*a, **k):
        pass

    monkeypatch.setattr(server, "_attach_ws", light_attach)
    monkeypatch.setattr(server, "_push_session_list", nothing)
    closed = []

    class Late:
        scope = old_scope
        headers: dict = {}
        query_params = {"rid": rt.rid}

        async def accept(self):
            pass

        async def send_text(self, _t):
            pass

        async def send_json(self, _o):
            pass

        async def close(self, code=1000, reason=""):
            closed.append(code)

        async def receive_text(self):
            await asyncio.sleep(0.6)        # open while the close comes
            raise server.WebSocketDisconnect(1000)

    async def go():
        await server.websocket_endpoint(Late())
        if rt.idle_timer is not None:
            rt.idle_timer.cancel()

    asyncio.run(go())
    assert closed == [server.WS_CLOSE_SIGN_IN]


def test_a_socket_let_in_under_the_old_key_is_signed_out_however_late(acct, monkeypatch):
    """One the middleware let in just before /sign-out-all, still on its way
    to the hub's list of sockets when the command looked: marked with the
    key it came in under, it is known for signed out when it arrives."""
    app = _hub(monkeypatch)
    late = _Socket(_socket_scope(app, _with(_signed_in(app))))
    assert not server._signed_out(late)
    _sign_out_all()
    assert server._signed_out(late)
    assert not server._signed_out(_Socket(_socket_scope(app, _with(_signed_in(app)))))
    assert not server._signed_out(_Socket(_socket_scope(app, ip="192.168.1.5")))


def test_sign_out_all_says_when_there_is_nothing_to_sign_out(acct, monkeypatch):
    _hub(monkeypatch, argv=())
    said = _sign_out_all()
    assert "external access is off" in said.lower(), said
    assert not session.signin_key_path().exists()


def test_sign_out_all_is_a_command():
    assert commands.classify("/sign-out-all") == ("sign-out-all", "")
    import config
    assert "/sign-out-all" in config.SLASH_COMMANDS
    assert "sign-out-all" in commands._IMMEDIATE_HANDLERS
