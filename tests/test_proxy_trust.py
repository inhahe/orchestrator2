"""A proxy must not make an outside visitor look local.

LAN and loopback addresses pass without a password.  A reverse proxy or
tunnel passes its visitors on from its own address, which is loopback when
it runs on the hub's machine and a LAN address when it runs on another, so
the address alone cannot tell them from the LAN:

* A request that carries any header a proxy adds -- ``Forwarded``,
  ``X-Forwarded-*``, ``X-Real-IP``, ``Via``, ``CF-Connecting-IP``,
  ``True-Client-IP`` and the like -- is an outside one, whatever address it
  comes from, socket upgrades too.  A header only ever takes trust away, so a
  forged one costs its sender alone.
* ``--lan-trust`` (``ORCH2_LAN_TRUST``) says which addresses pass at all:
  ``on`` (the default) the LAN and this machine, ``loopback`` this machine
  alone -- for a proxy on another machine that says nothing of its visitors,
  or a subnet router that hides them behind its own address -- and ``off``
  none, for a proxy on this machine that says nothing.  Under ``off`` every
  browser signs in, this machine's too, and the hub's own launches show it
  the local token, a file only this machine's user can read.
* Every hub holds that token, and its own launches and peers send it
  nothing -- not the token, nor a launch's API key and prompt -- until it
  has proved it holds the same: what holds the port may be another user's
  program.  They go past any proxy.  The port is the hub's alone.
* ``FORWARDED_ALLOW_IPS=*`` is warned of at startup.

All passwords here are made up.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import math
import os
import stat
import sys
import time
import types
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import account                                       # noqa: E402
import hubkit                                        # noqa: E402
import commands                                      # noqa: E402
import server                                        # noqa: E402
import session                                       # noqa: E402
from config import parse_args                        # noqa: E402
from server import _ExternalAuthMiddleware           # noqa: E402
from tests.test_external_auth import _inner_app      # noqa: E402

PW = "made-up-pw-3"
#: The connection itself, which the suite's guard (conftest._no_real_hub)
#: stands in for in every test.
_REAL_LOCAL_CONNECTION = server._LocalConnection
LAN, LOOPBACK, PUBLIC = "192.168.1.5", "127.0.0.1", "203.0.113.9"
PHONE, PC = "100.101.102.103", "100.64.12.34"      # a tailnet peer, this PC

#: Each header a proxy adds, with a value it might give.
PROXY_HEADERS = [
    (b"forwarded", b"for=203.0.113.9;proto=https"),
    (b"x-forwarded-for", b"203.0.113.9"),
    (b"x-forwarded-host", b"hub.example.org"),
    (b"x-forwarded-proto", b"https"),
    (b"x-forwarded-port", b"443"),
    (b"x-forwarded-server", b"proxy"),
    (b"x-real-ip", b"203.0.113.9"),
    (b"via", b"1.1 proxy"),
    (b"cf-connecting-ip", b"203.0.113.9"),
    (b"true-client-ip", b"203.0.113.9"),
    (b"x-client-ip", b"203.0.113.9"),
    (b"fastly-client-ip", b"203.0.113.9"),
    (b"cdn-loop", b"cloudflare"),
    (b"tailscale-user-login", b"someone@example.org"),
]


@pytest.fixture(autouse=True)
def _tailscale_interface(monkeypatch):
    """PC is this machine's Tailscale interface's address."""
    import ipaddress
    view = server._TailnetView(frozenset({ipaddress.ip_address(PC)}), ())
    monkeypatch.setattr(server, "_tailnet_view", lambda: view)
    monkeypatch.setattr(server, "_tailscale_seen",
                        (-math.inf, server._TailnetView(frozenset(), ())))


@pytest.fixture
def acct(tmp_path):
    path = tmp_path / "acct"
    path.mkdir()
    account.set_hub_account(str(path))
    return path


def _request(mw, ip, headers=(), *, kind="http", local=LAN):
    """(status or close code, ran, body or close reason) of a request or
    socket from *ip* reaching this machine at *local*."""
    scope = {"type": kind, "path": "/", "client": (ip, 50000),
             "server": (local, 8420), "headers": list(headers),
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
    for m in sent:
        if m["type"] == "http.response.start":
            body = b"".join(x.get("body", b"") for x in sent
                            if x["type"] == "http.response.body")
            return m["status"], bool(ran), body.decode("utf-8")
        if m["type"] == "websocket.close":
            return m["code"], bool(ran), m["reason"]
    return None, bool(ran), ""


def _basic(password=PW):
    return [(b"authorization", b"Basic " + base64.b64encode((":" + password).encode()))]


def _mw(password=None, **kw):
    return _ExternalAuthMiddleware(_inner_app, password=password,
                                   signin_key=b"\5" * 32, **kw)


# ---------------------------------------------------------------------------
# A request a proxy passed on is an outside one
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["http", "websocket"])
@pytest.mark.parametrize("ip", [LAN, LOOPBACK])
@pytest.mark.parametrize("header", PROXY_HEADERS, ids=lambda h: h[0].decode())
def test_a_proxied_request_from_a_local_address_is_an_outside_one(header, ip, kind):
    # External access off: refused, with no password to give.
    status, ran, _ = _request(_mw(), ip, [header], kind=kind)
    assert not ran
    assert status == (401 if kind == "http" else server.WS_CLOSE_DISABLED)
    # On: asked for the password, and let in with it.
    status, ran, _ = _request(_mw(PW), ip, [header], kind=kind)
    assert not ran and status == (401 if kind == "http" else server.WS_CLOSE_SIGN_IN)
    status, ran, _ = _request(_mw(PW), ip, [header] + _basic(), kind=kind)
    assert ran


@pytest.mark.parametrize("header", PROXY_HEADERS[:3], ids=lambda h: h[0].decode())
def test_a_proxied_request_from_outside_is_still_an_outside_one(header):
    assert not _request(_mw(PW), PUBLIC, [header])[1]


def test_the_families_of_proxy_headers_are_known():
    for name in (b"x-forwarded-for", b"x-forwarded-uri", b"x-forwarded",
                 b"cf-ray", b"x-arr-ssl", b"x-original-forwarded-for"):
        assert server._forwarding_header({"headers": [(name, b"x")]}), name
    for name in (b"user-agent", b"cookie", b"x-requested-with", b"origin", b"host",
                 b"sec-fetch-site", b"x-orch2-local-token"):
        assert server._forwarding_header({"headers": [(name, b"x")]}) is None, name
    assert server._forwarding_header(
        {"headers": [(b"x-forwarded-for", b"x")]}) == "X-Forwarded-For"


def test_a_local_request_with_none_still_passes():
    for ip in (LAN, LOOPBACK):
        assert _request(_mw(), ip, [(b"user-agent", b"Firefox")])[1]


def test_what_uvicorn_already_rewrote_is_still_an_outside_one():
    """uvicorn takes a loopback proxy's X-Forwarded-For as the client: a
    visitor it names on the LAN, or a forged 127.0.0.1, still came through
    the proxy, and the header is still there."""
    for named in (LAN, LOOPBACK):
        assert not _request(_mw(PW), named, [(b"x-forwarded-for", named.encode())])[1]


def test_a_proxied_tailnet_connection_is_an_outside_one():
    """tailscale serve passes a tailnet peer on, saying who it is: the
    tailnet's trust is for a peer reaching the hub itself."""
    mw = _mw(trust_tailscale=True)
    assert _request(mw, PHONE, local=PC)[1]
    assert not _request(mw, PHONE, [(b"x-forwarded-for", PHONE.encode())], local=PC)[1]


def test_a_refused_proxied_visitor_is_told_why(caplog):
    caplog.set_level(logging.INFO, logger="orchestrator2")
    status, _, body = _request(_mw(), LAN, [(b"x-forwarded-for", b"203.0.113.9")])
    assert "came through a proxy" in body and "X-Forwarded-For" in body
    code, _, reason = _request(_mw(), LAN, [(b"via", b"1.1 p")], kind="websocket")
    assert code == server.WS_CLOSE_DISABLED and "proxy" in reason
    assert len(reason.encode("utf-8")) <= 123
    assert any("through a proxy" in r.getMessage() and "Via" in r.getMessage()
               for r in caplog.records), caplog.text


# ---------------------------------------------------------------------------
# --lan-trust
# ---------------------------------------------------------------------------

LOCAL_ADDRESSES = {LAN: "lan", "10.1.2.3": "lan", "172.16.0.9": "lan",
                   "fe80::1": "lan", LOOPBACK: "loopback", "127.0.0.2": "loopback",
                   "::1": "loopback", PUBLIC: "public"}


@pytest.mark.parametrize("trust,lets_in", [
    ("on", {"lan", "loopback"}),
    ("loopback", {"loopback"}),
    ("off", set()),
])
@pytest.mark.parametrize("kind", ["http", "websocket"])
def test_lan_trust_says_who_needs_no_password(trust, lets_in, kind):
    for ip, where in LOCAL_ADDRESSES.items():
        assert _request(_mw(lan_trust=trust), ip, kind=kind)[1] is (where in lets_in), (
            trust, ip)
        # And whoever it leaves out signs in as anyone outside does.
        assert _request(_mw(PW, lan_trust=trust), ip, _basic(), kind=kind)[1], (trust, ip)


def test_lan_trust_leaves_tailscale_to_its_own_switch():
    assert _request(_mw(lan_trust="off", trust_tailscale=True), PHONE, local=PC)[1]
    assert not _request(_mw(lan_trust="off"), PHONE, local=PC)[1]


def test_a_left_out_lan_visitor_is_told_why():
    _, _, body = _request(_mw(lan_trust="loopback"), LAN)
    assert "--lan-trust loopback" in body


@pytest.mark.parametrize("argv,env,trust", [
    ([], None, "on"),
    (["--lan-trust", "loopback"], None, "loopback"),
    (["--lan-trust", "off"], None, "off"),
    ([], "loopback", "loopback"), ([], "OFF", "off"), ([], " on ", "on"),
    ([], '"off"', "off"), ([], "", "on"),
    (["--lan-trust", "on"], "off", "on"),
])
def test_the_flag_then_the_variable(monkeypatch, argv, env, trust):
    if env is not None:
        monkeypatch.setenv("ORCH2_LAN_TRUST", env)
    cfg = parse_args(argv)
    assert (cfg.lan_trust, cfg.lan_trust_problem) == (trust, None)
    assert "ORCH2_LAN_TRUST" not in os.environ, "inherited by everything it starts"
    assert server._resolve_external_auth(cfg).lan_trust == trust


def test_a_variable_that_says_nothing_known_trusts_nothing(monkeypatch, caplog):
    """A typo must not leave the LAN trusted by someone who meant to stop
    that: the safest reading, said at startup."""
    monkeypatch.setenv("ORCH2_LAN_TRUST", "lopback")
    cfg = parse_args([])
    assert cfg.lan_trust == "off" and "lopback" in cfg.lan_trust_problem
    lines = server._external_auth_report(server._resolve_external_auth(cfg), cfg)
    assert any(level >= logging.WARNING and "lopback" in line for level, line in lines)


def test_a_bad_flag_is_an_error():
    with pytest.raises(SystemExit):
        parse_args(["--lan-trust", "lan"])


@pytest.mark.parametrize("trust", ["on", "loopback", "off"])
def test_the_next_hub_trusts_what_this_one_did(monkeypatch, trust):
    cfg = parse_args(["--lan-trust", trust])
    env = {"ORCH2_LAN_TRUST": "on"}
    server._hand_access_over(env, cfg)
    assert env["ORCH2_LAN_TRUST"] == trust
    monkeypatch.setenv("ORCH2_LAN_TRUST", env["ORCH2_LAN_TRUST"])
    assert parse_args([]).lan_trust == trust


def test_the_next_hub_is_told_why_it_trusts_nothing(monkeypatch):
    """A typo read as off: the hub a restart or --detach starts is handed
    "off", and why, or its startup would say off as though it were chosen."""
    monkeypatch.setenv("ORCH2_LAN_TRUST", "lopback")
    cfg = parse_args([])
    env = {}
    server._hand_access_over(env, cfg)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    child = parse_args([])
    assert (child.lan_trust, child.lan_trust_problem) == ("off", cfg.lan_trust_problem)
    assert "ORCH2_LAN_TRUST_PROBLEM" not in os.environ, "inherited by everything"
    # And a hub with no such problem hands on none, whatever its env held.
    env = {"ORCH2_LAN_TRUST_PROBLEM": "stale"}
    server._hand_access_over(env, parse_args(["--lan-trust", "off"]))
    assert "ORCH2_LAN_TRUST_PROBLEM" not in env


def _built(monkeypatch, argv, caplog=None):
    monkeypatch.setattr(commands, "hub_external_access", None)
    monkeypatch.setattr(server, "_external_auth", None)
    cfg = parse_args(list(argv))
    monkeypatch.setattr(server, "config", cfg)
    return server.build_app(), cfg


def test_the_hub_says_what_it_trusts(monkeypatch, caplog, acct):
    from state import State
    for argv, says, level in (
            (["--lan-trust", "loopback"], "only this machine", logging.INFO),
            (["--lan-trust", "off", "--external-access", "on",
              "--external-password", PW], "every browser", logging.INFO),
            (["--lan-trust", "off"], "every browser is refused", logging.WARNING)):
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="orchestrator2"):
            app, cfg = _built(monkeypatch, argv)
        said = [r for r in caplog.records if says in r.getMessage()]
        assert said and said[0].levelno == level, (argv, caplog.text)
        info = commands._cmd_status("", State(), cfg).messages[0]["data"]
        assert argv[1] in info["lan_trust"], info
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="orchestrator2"):
        _, cfg = _built(monkeypatch, [])
    assert "lan_trust" not in commands._cmd_status("", State(), cfg).messages[0]["data"]
    assert not any("lan-trust" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# --lan-trust off: the hub's own launches show the local token
# ---------------------------------------------------------------------------

TOKEN = b"\7" * 32
NONCE = b"0123456789abcdef0123456789abcdef"


def _local(token):
    return [(b"x-orch2-local-token", token.hex().encode())]


@pytest.mark.parametrize("kind", ["http", "websocket"])
def test_the_local_token_lets_this_machine_in(kind):
    mw = _mw(lan_trust="off", local_token=TOKEN)
    assert _request(mw, LOOPBACK, _local(TOKEN), kind=kind)[1]
    assert not _request(mw, LOOPBACK, kind=kind)[1]


def test_the_local_token_is_for_this_machine_alone():
    mw = _mw(PW, lan_trust="off", local_token=TOKEN)
    # From another address, or passed on by a proxy, it is no credential.
    assert not _request(mw, LAN, _local(TOKEN))[1]
    assert not _request(mw, PUBLIC, _local(TOKEN))[1]
    assert not _request(mw, LOOPBACK, _local(TOKEN) + [(b"via", b"1.1 p")])[1]
    # A wrong one is not either -- and is not a guess at the password.
    assert not _request(mw, LOOPBACK, _local(b"\0" * 32))[1]
    assert mw._fails == 0


def test_without_a_token_nothing_is_a_token():
    """A hub that keeps none (--lan-trust on or loopback) takes no header for one."""
    mw = _mw(lan_trust="off")
    assert not _request(mw, LOOPBACK, [(b"x-orch2-local-token", b"")])[1]


def test_a_hub_that_trusts_no_address_makes_the_token(monkeypatch, acct):
    path = session.local_token_path()
    assert not path.exists()
    app, _ = _built(monkeypatch, ["--lan-trust", "off", "--external-access", "on",
                                  "--external-password", PW])
    token = server._read_secret(path)
    assert token and len(token) == 32
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert _request(app, LOOPBACK, _local(token))[1]


def test_the_token_is_one_per_user_whatever_the_account(tmp_path):
    """A launch that joins a hub knows its port, not its account."""
    paths = set()
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        account.set_hub_account(str(tmp_path / name))
        paths.add(session.local_token_path())
    assert len(paths) == 1


@pytest.mark.parametrize("trust", ["on", "loopback", "off"])
def test_every_hub_makes_the_token_and_proves_it_holds_it(monkeypatch, acct, trust):
    """Whatever it trusts: its own launches send nothing to a listener on its
    port that cannot prove it holds the token (another user's program),
    which a hub can only do holding it."""
    path = session.local_token_path()
    assert not path.exists()
    app, _ = _built(monkeypatch, ["--lan-trust", trust, "--external-access", "on",
                                  "--external-password", PW])
    token = server._read_secret(path)
    assert token and len(token) == 32
    sent = _challenged(app)
    assert dict(sent[0]["headers"])[b"x-orch2-local-proof"] == server._local_proof(
        token, NONCE.decode(), "127.0.0.1", 8420).encode()


def _challenged(mw, client=LOOPBACK, extra=()):
    """What the middleware *mw* sends back to a launch's challenge from
    *client*, with the headers *extra* too, in front of a plain app: the
    ASGI messages of its answer."""
    scope = {"type": "http", "path": "/api/whoami", "client": (client, 5),
             "server": ("127.0.0.1", 8420), "query_string": b"", "scheme": "http",
             "method": "GET",
             "headers": [(b"x-orch2-local-challenge", NONCE), *extra]}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    mw.app = _inner_app
    asyncio.run(mw(scope, receive, send))
    return sent


def test_a_hub_proves_it_holds_the_token_on_what_it_lets_in_too():
    """Under on or loopback this machine passes: the answer it gets, not a
    refusal, carries the proof."""
    mw = _mw(lan_trust="on", local_token=TOKEN)
    sent = _challenged(mw)
    assert sent[0]["status"] == 200
    assert dict(sent[0]["headers"])[b"x-orch2-local-proof"] == server._local_proof(
        TOKEN, NONCE.decode(), "127.0.0.1", 8420).encode()


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


ANSWER = {"app": "orchestrator2", "running": [], "ok": True, "rid": "s1"}


def _off_hub(monkeypatch, token=TOKEN, port=8420, *, prove=True, host="127.0.0.1"):
    """Stand in a hub started with --lan-trust off holding *token*, which
    answers a challenge with its proof for *host*:*port* (where it was
    reached): the requests it was sent, as (headers, refused, body)."""
    seen = []

    def hub(req, timeout=None):
        headers = {k.lower(): v for k, v in req.header_items()}
        given = headers.get("x-orch2-local-token")
        if given == token.hex():
            seen.append((headers, False, req.data))
            return _Resp(json.dumps(ANSWER).encode())
        seen.append((headers, True, req.data))
        nonce = headers.get("x-orch2-local-challenge")
        proof = ({"X-Orch2-Local-Proof": server._local_proof(token, nonce, host, port)}
                 if prove and nonce else {})
        raise urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized",
            {"WWW-Authenticate": 'Basic realm="orchestrator2", charset="UTF-8"',
             "X-Orch2-Refused": "1", **proof}, None)

    hubkit.answer_on_connections(monkeypatch, hub)
    monkeypatch.setattr(server, "_hub_probe_cache", {})
    monkeypatch.setattr(server._socket.socket, "connect", lambda self, addr: None)
    return seen


def _all_three(acct):
    """The hub's three requests to a hub: a launch's probe and its session,
    and a peer's question."""
    return (server._probe_hub(8420),
            server._launch_into_hub(8420, cwd=str(acct), resume=None, no_continue=False),
            server._probe_hub_running(8420))


def test_the_hubs_own_requests_show_a_hub_that_proves_it_the_token(monkeypatch, acct):
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    seen = _off_hub(monkeypatch)
    probe, rid, running = _all_three(acct)
    assert probe and rid == "s1" and running == {}
    # Each asked first with a challenge alone, and showed the token only to
    # the hub that answered it.
    assert len(seen) == 6
    for (first, refused, body), (second, let_in, _) in zip(seen[::2], seen[1::2]):
        assert refused and "x-orch2-local-token" not in first
        assert first.get("x-orch2-local-challenge")
        assert body is None, "a body went with the challenge, before the proof"
        assert not let_in and second["x-orch2-local-token"] == TOKEN.hex()
    # The session's body, with its API key, went only to the proven hub.
    assert seen[3][2] and b'"cwd"' in seen[3][2]


@pytest.mark.parametrize("listener", ["no proof", "another port's proof",
                                      "the hub's proof at its LAN address"])
def test_the_token_goes_to_no_listener_that_cannot_prove_it_holds_it(
        monkeypatch, acct, listener):
    """Another user's program holding the port first, say: it would take
    the token and use it to come in without the password.  One that passes
    on the proof of a hub elsewhere -- another port, or the real hub at its
    LAN address beside a squatter on 127.0.0.1 -- is no better."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    seen = _off_hub(monkeypatch, **{
        "no proof": dict(prove=False),
        "another port's proof": dict(port=8421),
        "the hub's proof at its LAN address": dict(host="192.168.1.10"),
    }[listener])
    with pytest.raises(server.LaunchRefused):
        server._probe_hub(8420)
    with pytest.raises(server.HubNotProved):
        server._hub_urlopen(8420, "/api/session/launch", data=b'{"api_key": "x"}',
                            timeout=5)
    assert seen and all("x-orch2-local-token" not in h for h, _, _ in seen)
    assert all(body is None for _, _, body in seen), "a body went to it"


def _open_hub(monkeypatch, *, prove=True, answer=ANSWER, status=200):
    """Stand in a hub that lets this machine in (--lan-trust on or loopback)
    and holds TOKEN, answering a challenge with its proof unless not to
    *prove*; or, with *status* other than 200, what else answers on the
    port, *answer* being its body: the requests it was sent, as their
    (headers, body)."""
    seen = []

    def hub(req, timeout=None):
        headers = {k.lower(): v for k, v in req.header_items()}
        seen.append((headers, req.data))
        nonce = headers.get("x-orch2-local-challenge")
        proof = ({"X-Orch2-Local-Proof": server._local_proof(TOKEN, nonce, "127.0.0.1", 8420)}
                 if prove and nonce else {})
        body = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        if status != 200:
            raise urllib.error.HTTPError(req.full_url, status, "No", proof, io.BytesIO(body))
        resp = _Resp(body)
        resp.headers = proof
        return resp

    hubkit.answer_on_connections(monkeypatch, hub)
    monkeypatch.setattr(server, "_hub_probe_cache", {})
    monkeypatch.setattr(server._socket.socket, "connect", lambda self, addr: None)
    return seen


def test_a_hub_that_lets_this_machine_in_proves_itself_first(monkeypatch, acct):
    """--lan-trust on or loopback: the probe's answer is what the challenge
    got, proved; the session's body goes after a body-less challenge of
    /api/whoami, to the hub that proved itself."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    seen = _open_hub(monkeypatch)
    probe, rid, running = _all_three(acct)
    assert probe and rid == "s1" and running == {}
    assert [h.get("x-orch2-local-challenge") is not None for h, _ in seen] == [
        True, True, False, True]
    assert seen[1][1] is None and b'"cwd"' in seen[2][1]
    # A hub that lets this machine in needs no token, and is sent none: what
    # goes on a connection of its own after the proof is the body alone.
    assert all("x-orch2-local-token" not in h for h, _ in seen)


def test_a_proved_hub_that_fails_otherwise_is_not_asked_again(monkeypatch, acct):
    """A hub that proves itself and fails otherwise (an error of its own):
    the challenge's answer is the answer, not a reason to send the token."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    seen = _open_hub(monkeypatch, answer=b"Internal Server Error", status=500)
    with pytest.raises(urllib.error.HTTPError) as caught:
        server._hub_urlopen(8420, "/api/whoami", timeout=5)
    assert caught.value.code == 500 and len(seen) == 1
    assert server._probe_hub(8420) is None
    assert all("x-orch2-local-token" not in h for h, _ in seen)


def test_a_hub_of_another_path_namespace_is_no_hub_to_join(monkeypatch, acct, capsys):
    """A WSL launch reaching the Windows hub over shared loopback holds its
    own home's token, so the hub proves nothing to it; it says it is of
    another namespace, and the launch starts a server of its own: no hub to
    join however long it waits, which a hub not there yet is not."""
    server._write_secret(session.local_token_path(), b"\1" * 32, replace=False)
    _open_hub(monkeypatch, answer={**ANSWER, "namespace": "wsl:Made-up"})
    assert server._probe_hub(8420) is server.OTHER_NAMESPACE
    assert not server.OTHER_NAMESPACE, "taken for a hub to join"
    assert "A different orchestrator2 (wsl:Made-up)" in capsys.readouterr().out
    # Proved, it is no more one to join.
    server._write_secret(session.local_token_path(), TOKEN, replace=True)
    assert server._probe_hub(8420) is server.OTHER_NAMESPACE
    # Of the same namespace, or saying none, it stops the launch.
    server._write_secret(session.local_token_path(), b"\1" * 32, replace=True)
    _open_hub(monkeypatch, answer={**ANSWER, "namespace": server._path_namespace()})
    with pytest.raises(server.LaunchRefused):
        server._probe_hub(8420)


class _Served(Exception):
    """main() went on to a port of its own."""


@pytest.mark.parametrize("first", ["at the first look", "once the port is found held"])
def test_a_launch_says_a_hub_of_another_namespace_once_and_waits_on_it_not(
        monkeypatch, acct, capsys, first):
    """main asks again and again while its port is held, for a hub that may
    be in its splash: one of another namespace never comes to be one to
    join, and is said once, and not waited for."""
    server._write_secret(session.local_token_path(), b"\1" * 32, replace=False)
    seen = _open_hub(monkeypatch, answer={**ANSWER, "namespace": "wsl:Made-up"})
    if first == "once the port is found held":
        real = server._probe_hub
        looks = []
        monkeypatch.setattr(server, "_probe_hub",
                            lambda port: looks.append(port) or (real(port) if len(looks) > 1
                                                               else None))
    monkeypatch.setattr(server, "config", None)
    cfg = parse_args(["--cwd", str(acct), "--no-continue", "--skip-auto-login"])
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    monkeypatch.setattr(server, "_JOIN_WAIT", 3.0)
    monkeypatch.setattr(server, "_launch_into_hub",
                        lambda *a, **k: pytest.fail("joined it"))
    binds = []

    def bind(host, port, **kw):
        binds.append(port)
        if port == 0:
            raise _Served()
        raise server.PortUnavailable(port, OSError(10048, "made up: held"))

    monkeypatch.setattr(server, "_bind_port", bind)
    monkeypatch.setattr(server, "_port_holder", lambda port: "wslrelay.exe (pid 99)")
    started = time.monotonic()
    with pytest.raises(_Served):
        server.main()
    assert time.monotonic() - started < 2.0, "it waited on that hub"
    assert binds == [8420, 8420, 0]         # main's, the wait's first, the move
    assert capsys.readouterr().out.count("A different orchestrator2 (wsl:Made-up)") == 1
    assert len([h for h, _ in seen if h.get("x-orch2-local-challenge")]) == 1


@pytest.mark.parametrize("listener", ["no proof", "a proof under another token"])
def test_a_listener_that_answers_as_a_hub_and_proves_nothing_is_sent_nothing(
        monkeypatch, acct, listener):
    """The gap of 2026-12-17: under on or loopback a hub held no secret to
    prove itself with, so another user's program holding the port -- before
    the hub took it, or beside it -- was sent a launch's API key and its
    prompt.  Now the launch stops, saying why, rather than start a hub of
    its own beside one it may be meant to join; and a peer takes nothing it
    says of the sessions it runs."""
    server._write_secret(session.local_token_path(),
                         TOKEN if listener == "no proof" else b"\1" * 32, replace=False)
    seen = _open_hub(monkeypatch, prove=listener != "no proof")
    with pytest.raises(server.LaunchRefused, match="did not prove it is yours"):
        server._probe_hub(8420)
    with pytest.raises(server.LaunchRefused, match="--standalone --port"):
        server._launch_into_hub(8420, cwd=str(acct), resume=None, no_continue=False,
                                api_key="made-up-key", initial_prompt="made-up prompt")
    assert server._probe_hub_running(8420) is None
    assert seen and all(body is None and "x-orch2-local-token" not in h
                        for h, body in seen), "it was sent a body or the token"


@pytest.mark.parametrize("answer,status", [
    (b'{"ready": false}', 503),                 # a hub still starting: its splash
    (b"<html>a web server</html>", 200),
    (b'{"app": "something else", "pid": 1}', 200),
    (b"not found", 404),
])
def test_anything_else_on_the_port_is_no_hub(monkeypatch, acct, answer, status):
    """What answers as no hub would is no hub: the launch serves the session
    from a hub of its own on another port, as a busy port always has
    (README), having sent it nothing -- a hub's launch that meets it, the
    port changed hands since the look, has had no answer of a hub's."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    seen = _open_hub(monkeypatch, prove=False, answer=answer, status=status)
    assert server._probe_hub(8420) is None
    with pytest.raises(server.JoinUnanswered):
        server._launch_into_hub(8420, cwd=str(acct), resume=None, no_continue=False)
    assert all(body is None for _, body in seen)


def test_a_hub_that_proved_itself_and_refuses_the_launch_stops_it(monkeypatch, acct):
    """It holds the user's token, and still says no: the launch stops rather
    than start a hub of its own beside it."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)

    def hub(req, timeout=None):
        nonce = {k.lower(): v for k, v in req.header_items()}.get("x-orch2-local-challenge")
        raise urllib.error.HTTPError(
            req.full_url, 401, "No",
            {"X-Orch2-Refused": "1", **({"X-Orch2-Local-Proof": server._local_proof(
                TOKEN, nonce, "127.0.0.1", 8420)} if nonce else {})}, io.BytesIO(b""))

    hubkit.answer_on_connections(monkeypatch, hub)
    monkeypatch.setattr(server._socket.socket, "connect", lambda self, addr: None)
    with pytest.raises(server.LaunchRefused, match="proved it is yours, but refused"):
        server._probe_hub(8420)


@pytest.mark.skipif(sys.platform not in ("win32", "linux"),
                    reason="BSD's SO_REUSEADDR allows a bind beside a wildcard one")
def test_no_program_binds_the_hubs_port_beside_it():
    """Windows lets a program bind 127.0.0.1:<port> beside a 0.0.0.0:<port>
    that did not ask for exclusive use, and the connections to 127.0.0.1 --
    the hub's own launches' -- go to it.  And Linux lets one bind beside a
    socket that does not listen yet: the hub's listens from its bind on."""
    import socket
    sock, port = server._bind_port("0.0.0.0", 0)
    beside = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
        beside.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with pytest.raises(OSError):
            beside.bind(("127.0.0.1", port))
    finally:
        beside.close()
        sock.close()


def _free_port() -> int:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.mark.skipif(sys.platform not in ("win32", "linux"),
                    reason="BSD's SO_REUSEADDR allows a bind beside one")
def test_nor_beside_it_on_ipv6s_loopback(caplog):
    """The hub serves IPv4, and a browser opening localhost tries [::1]
    first: the hub holds that too, for its own use."""
    import socket
    sock6 = server._bind_loopback_v6(_free_port())
    if sock6 is None:
        pytest.skip("no IPv6 loopback here")
    port = sock6.getsockname()[1]
    beside = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        assert sock6.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
        beside.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with pytest.raises(OSError):
            beside.bind(("::1", port))
    finally:
        beside.close()
        sock6.close()


def test_another_program_on_ipv6s_loopback_is_said(caplog):
    """Taken before the hub started: the hub cannot have it, says that a
    browser at localhost may reach that program, and is opened at
    127.0.0.1 (main, holding no [::1])."""
    import socket
    if not socket.has_ipv6:
        pytest.skip("no IPv6")
    other = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        other.bind(("::1", 0))
    except OSError:
        other.close()
        pytest.skip("no IPv6 loopback here")
    other.listen(1)
    caplog.set_level(logging.WARNING, logger="orchestrator2")
    try:
        assert server._bind_loopback_v6(other.getsockname()[1]) is None
    finally:
        other.close()
    assert any(r.getMessage().startswith("SECURITY: another program listens on [::1]")
               for r in caplog.records), caplog.text


def test_a_challenge_from_elsewhere_gets_no_proof_and_its_refusal_is_logged(caplog):
    """Every challenger is on this machine.  To an outside one the proof
    would only make its refusal one the log keeps quiet about."""
    caplog.set_level(logging.INFO, logger="orchestrator2")
    mw = _mw(lan_trust="on", local_token=TOKEN)
    for client in (PUBLIC, LAN):
        sent = _challenged(mw, client=client)
        assert b"x-orch2-local-proof" not in dict(sent[0]["headers"]), client
    assert any(r.getMessage().startswith("refused an outside request")
               for r in caplog.records), caplog.text
    # Nor one a proxy passed on, from loopback.
    sent = _challenged(mw, extra=[(b"x-forwarded-for", b"203.0.113.9")])
    assert b"x-orch2-local-proof" not in dict(sent[0]["headers"])


def test_the_hub_proves_it_holds_the_token_for_its_port():
    """What the middleware answers a challenge with, on its refusal."""
    mw = _mw(PW, lan_trust="off", local_token=TOKEN)
    scope = {"type": "http", "path": "/api/whoami", "client": (LOOPBACK, 5),
             "server": ("127.0.0.1", 8420), "query_string": b"", "scheme": "http",
             "headers": [(b"x-orch2-local-challenge", NONCE)]}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(mw(scope, receive, send))
    headers = dict(sent[0]["headers"])
    assert sent[0]["status"] == 401
    assert headers[b"x-orch2-local-proof"] == server._local_proof(
        TOKEN, NONCE.decode(), "127.0.0.1", 8420).encode()
    assert headers[b"x-orch2-refused"] == b"1"
    for elsewhere in (("127.0.0.1", 8421), ("192.168.1.10", 8420)):
        assert server._local_proof(TOKEN, NONCE.decode(), *elsewhere) != \
            server._local_proof(TOKEN, NONCE.decode(), "127.0.0.1", 8420)
    # A hub that holds no token proves nothing.
    sent.clear()
    asyncio.run(_mw(PW)(scope, receive, send))
    assert b"x-orch2-local-proof" not in dict(sent[0]["headers"])


@pytest.mark.parametrize("client", [LOOPBACK, PUBLIC])
@pytest.mark.parametrize("nonce", [b"\xe9\xff", b"abc", b"z" * 32, b"a" * 65])
def test_a_challenge_not_of_the_hubs_form_gets_no_proof_and_no_error(nonce, client):
    """Anyone can send the header: one that is not hex of the length a
    launch sends is ignored, never an error before the password is asked --
    from this machine, which a proof answers, or from elsewhere."""
    mw = _mw(PW, lan_trust="off", local_token=TOKEN)
    scope = {"type": "http", "path": "/", "client": (client, 5),
             "server": ("127.0.0.1", 8420), "query_string": b"", "scheme": "http",
             "headers": [(b"x-orch2-local-challenge", nonce)]}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(mw(scope, receive, send))
    assert sent[0]["status"] == 401
    assert b"x-orch2-local-proof" not in dict(sent[0]["headers"])


def test_a_launchs_challenge_is_no_refusal_to_log(caplog):
    """Refused on purpose, every time a launch or a peer asks: logged, it
    would fill the log and hold back a real visitor's line from 127.0.0.1."""
    caplog.set_level(logging.INFO, logger="orchestrator2")
    mw = _mw(lan_trust="off", local_token=TOKEN)        # and no password
    _request(mw, LOOPBACK, [(b"x-orch2-local-challenge", NONCE)])
    assert not any(r.getMessage().startswith("refused") for r in caplog.records)
    _request(mw, LOOPBACK)
    assert any(r.getMessage().startswith("refused") for r in caplog.records)


def test_a_hub_that_refuses_the_launch_stops_it(monkeypatch, acct):
    """Rather than leave it to start a second hub on another port after half
    a minute of asking.  This launch has no token: the hub's proof is none
    it can check, and its refusal says it is a hub's."""
    _off_hub(monkeypatch)
    with pytest.raises(server.LaunchRefused, match="did not prove it is yours"):
        server._probe_hub(8420)
    stopped = []

    def stop(message, *, dialog, code=2):
        stopped.append(message)
        raise SystemExit(code)

    monkeypatch.setattr(server, "_stop_launch", stop)
    with pytest.raises(SystemExit):
        server._hub_on(8420, False)
    assert stopped and "--standalone" in stopped[0]


@pytest.mark.parametrize("code,marked,refused", [
    (401, True, True),          # no password in force: no Basic challenge
    (429, True, True),          # a lockout
    (401, False, False),        # something else on the port
    (403, True, False),
])
def test_a_hub_that_refuses_without_a_challenge_stops_it_too(
        monkeypatch, acct, code, marked, refused):
    """With no password in force, or in a lockout, the hub refuses with no
    Basic challenge; every refusal of its says it is one."""
    def hub(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, code, "No",
                                     {"X-Orch2-Refused": "1"} if marked else {},
                                     io.BytesIO(b""))

    hubkit.answer_on_connections(monkeypatch, hub)
    monkeypatch.setattr(server._socket.socket, "connect", lambda self, addr: None)
    if refused:
        with pytest.raises(server.LaunchRefused):
            server._probe_hub(8420)
    else:
        assert server._probe_hub(8420) is None


def test_the_hubs_requests_mark_every_refusal_as_the_hubs():
    """What _a_hub_refused looks for, in all three of the middleware's
    refusals of a launch, whatever their words."""
    for mw, ip in ((_mw(lan_trust="off"), LOOPBACK),           # no password
                   (_mw(PW, lan_trust="off"), LOOPBACK)):     # asked for it
        scope = {"type": "http", "path": "/api/whoami", "client": (ip, 5),
                 "server": ("127.0.0.1", 8420), "query_string": b"",
                 "scheme": "http", "headers": []}
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        asyncio.run(mw(scope, receive, send))
        assert dict(sent[0]["headers"]).get(b"x-orch2-refused") == b"1"


def test_the_hubs_own_requests_follow_no_redirect(monkeypatch):
    """Whatever holds the port must not send the challenge on to the hub at
    another address, to come back with its proof."""
    import http.server
    import threading

    class Squatter(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://192.168.1.10:8420/api/whoami")
            self.end_headers()

        def log_message(self, *a):
            pass

    squatter = http.server.HTTPServer(("127.0.0.1", 0), Squatter)
    threading.Thread(target=squatter.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{squatter.server_address[1]}/api/whoami"
        with pytest.raises(urllib.error.HTTPError) as caught:
            with _REAL_LOCAL_CONNECTION(squatter.server_address[1], 5) as conn:
                conn.open(urllib.request.Request(url))
        assert caught.value.code == 302
    finally:
        squatter.shutdown()
        squatter.server_close()


def test_the_hubs_own_requests_go_past_any_proxy(monkeypatch):
    """urllib sends even 127.0.0.1 to a proxy the environment or the system
    names, and the request's API key and local token with it."""
    import http.server
    import threading

    class Hub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"hub")

        def log_message(self, *a):
            pass

    hub = http.server.HTTPServer(("127.0.0.1", 0), Hub)
    threading.Thread(target=hub.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{hub.server_address[1]}/"
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")     # nothing there
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        with pytest.raises(OSError):                # urllib's own goes to it
            urllib.request.urlopen(url, timeout=5)
        with _REAL_LOCAL_CONNECTION(hub.server_address[1], 5) as conn:
            assert conn.open(urllib.request.Request(url)).read() == b"hub"
    finally:
        hub.shutdown()
        hub.server_close()


# ---------------------------------------------------------------------------
# One connection: what follows the proof goes only where it was proved
# ---------------------------------------------------------------------------

def _connections_made(monkeypatch):
    """The connections the hub's requests open from now on, by port."""
    made, inner = [], server._local_connection

    def connection(port, timeout=None):
        made.append(port)
        return inner(port, timeout)

    monkeypatch.setattr(server, "_local_connection", connection)
    return made


CLIENTS = {
    "a launch's probe": lambda acct: server._probe_hub(8420),
    "a launch's session": lambda acct: server._launch_into_hub(
        8420, cwd=str(acct), resume=None, no_continue=False, api_key="made-up-key"),
    "a peer's question": lambda acct: server._probe_hub_running(8420),
}


@pytest.mark.parametrize("client", list(CLIENTS))
@pytest.mark.parametrize("trust", ["off", "on"])
def test_what_follows_the_proof_goes_on_the_connection_proved(monkeypatch, acct,
                                                               client, trust):
    """A hub that exits between the challenge and the request, its port
    taken at once by another user's program, would have handed it the
    launch's body -- and, under off, the token.  Every request after the
    challenge goes on the challenge's own connection."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    seen = _off_hub(monkeypatch) if trust == "off" else _open_hub(monkeypatch)
    made = _connections_made(monkeypatch)
    assert CLIENTS[client](acct) not in (None, False)
    assert made == [8420], f"{len(made)} connections for one exchange"
    assert len(seen) == (2 if trust == "off" or client == "a launch's session" else 1)


@pytest.mark.parametrize("client", list(CLIENTS))
@pytest.mark.parametrize("trust", ["off", "on"])
def test_a_hub_that_does_not_keep_the_connection_is_sent_nothing_more(
        monkeypatch, acct, caplog, client, trust):
    """It proved itself and said it would close the connection: what was to
    follow is not sent -- not on a new connection, which whatever holds the
    port by then would get -- and the launch stops, saying why."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    seen = _off_hub(monkeypatch) if trust == "off" else _open_hub(monkeypatch)
    inner = server._local_connection

    def closes_after_one(port, timeout=None):
        conn = inner(port, timeout)
        conn._kept = 1
        return conn

    monkeypatch.setattr(server, "_local_connection", closes_after_one)
    made = _connections_made(monkeypatch)
    follows = trust == "off" or client == "a launch's session"
    if client == "a peer's question":
        assert (server._probe_hub_running(8420) is None) == follows
        assert ("close the connection" in caplog.text) == follows
    elif follows:
        with pytest.raises(server.LaunchRefused, match="close the connection"):
            CLIENTS[client](acct)
    else:
        assert CLIENTS[client](acct)            # nothing was to follow
    assert len(made) == 1 and len(seen) == 1, "something went after the proof"
    assert all(body is None for *_, body in seen)


@pytest.mark.parametrize("client", list(CLIENTS))
def test_a_hub_that_drops_the_connection_fails_the_request_as_any_failure(
        monkeypatch, acct, caplog, client):
    """A hub exiting -- a restart -- between the proof and the request: the
    request fails as any does, sent on no other connection.  A launch has
    had no answer of the hub's (JoinUnanswered: main then finds the port
    held, by a restart's replacement, and joins it once it answers); a
    probe asks again, from the challenge, on a connection of its own; a
    peer's question is the usual noise.  Under off, where the probe's
    request follows too."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    seen = _off_hub(monkeypatch)
    inner = server._local_connection

    def drops_after_one(port, timeout=None):
        conn, answered = inner(port, timeout), []
        first = conn.open

        def open_(req):
            if answered:
                raise ConnectionResetError("made up: the hub exited")
            answered.append(req)
            return first(req)

        conn.open = open_
        return conn

    monkeypatch.setattr(server, "_local_connection", drops_after_one)
    made = _connections_made(monkeypatch)
    caplog.set_level(logging.DEBUG, logger="orchestrator2")
    if client == "a launch's session":
        with pytest.raises(server.JoinUnanswered, match="made up: the hub exited"):
            CLIENTS[client](acct)
    else:
        assert CLIENTS[client](acct) is None
    assert len(made) == (3 if client == "a launch's probe" else 1)
    assert len(seen) == len(made), "something went after a proof, or on no proof"
    assert all("x-orch2-local-token" not in h and body is None for h, _, body in seen)
    assert "close the connection" not in caplog.text


class _KeepsOrCloses:
    """A hub on a real socket, HTTP/1.1, holding TOKEN: it proves itself to
    a challenge, takes a launch, and counts its connections; with *closes*,
    it closes each after its first answer -- "saying so" in that answer
    (Connection: close), or "silently"; with *stalls*, it takes a launch
    and answers it only after *stalls* seconds; with *fails*, it answers a
    launch with that HTTP status, an error of its own."""

    def __init__(self, closes=False, stalls=0.0, fails=None):
        import http.server
        import threading
        owner = self
        self.connections, self.requests = 0, []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                owner.connections += 1

            def _answer(self, body, status=200):
                nonce = self.headers.get("X-Orch2-Local-Challenge")
                self.send_response(status)
                if nonce:
                    port = self.server.server_address[1]
                    self.send_header("X-Orch2-Local-Proof", server._local_proof(
                        TOKEN, nonce, "127.0.0.1", port))
                self.send_header("Content-Length", str(len(body)))
                if closes == "saying so":
                    self.send_header("Connection", "close")
                self.close_connection = bool(closes)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                owner.requests.append(("GET", self.path))
                self._answer(json.dumps(ANSWER).encode())

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                owner.requests.append(("POST", self.path, self.rfile.read(length)))
                time.sleep(stalls)
                if fails:
                    self._answer(b"Internal Server Error", fails)
                else:
                    self._answer(json.dumps({"ok": True, "rid": "s1"}).encode())

            def log_message(self, *a):
                pass

        class Server(http.server.ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass                    # its client gone: what a stall is for

        self.http = Server(("127.0.0.1", 0), Handler)
        self.port = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def stop(self):
        self.http.shutdown()
        self.http.server_close()


@pytest.mark.parametrize("closes", [False, "saying so", "silently"])
def test_a_launch_sends_its_session_on_the_proved_connection_for_real(
        monkeypatch, acct, closes):
    """On real sockets: the challenge and the session on one connection; a
    hub that closes it after the proof gets no session at all -- one that
    said it would stops the launch, keeping no connection open as a hub
    does; one that dropped it, as a hub exiting does, fails it, the hub's
    answer never come (JoinUnanswered), and the launch waits for a hub."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    hub = _KeepsOrCloses(closes)
    try:
        launch = lambda: server._launch_into_hub(       # noqa: E731
            hub.port, cwd=str(acct), resume=None, no_continue=False, api_key="made-up-key")
        if closes == "saying so":
            with pytest.raises(server.LaunchRefused, match="close the connection"):
                launch()
        elif closes:
            with pytest.raises(server.JoinUnanswered):
                launch()
        if closes:
            assert hub.requests == [("GET", "/api/whoami")], "the session went"
        else:
            assert launch() == "s1"
            assert [r[:2] for r in hub.requests] == [("GET", "/api/whoami"),
                                                    ("POST", "/api/session/launch")]
            assert b'"made-up-key"' in hub.requests[1][2]
        assert hub.connections == 1
    finally:
        hub.stop()


def test_a_request_that_went_and_had_no_answer_is_no_connection_not_kept(
        monkeypatch, acct):
    """The session went, on the proved connection, and the hub took longer
    than the launch waits: a failure as any other, never said to have been
    sent nowhere -- the hub may have opened it, and its prompt with it."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    hub = _KeepsOrCloses(stalls=3.0)
    try:
        with pytest.raises(OSError) as caught:
            server._hub_urlopen(hub.port, "/api/session/launch", data=b'{"cwd": "x"}',
                                timeout=1.0)
        assert not isinstance(caught.value, server.ConnectionNotKept)
        assert [r[:2] for r in hub.requests] == [("GET", "/api/whoami"),
                                                ("POST", "/api/session/launch")]
        assert hub.connections == 1
    finally:
        hub.stop()


def test_a_launch_sent_to_a_hub_that_does_not_answer_in_time_is_not_sent_again(
        monkeypatch, acct):
    """For real: the hub took the session and has not answered -- its loop
    held up past the launch's wait.  It may open the session yet, so the
    launch stops, saying so; taken for no answer at all (JoinUnanswered),
    the launch asked again every half-second while it waited for a hub,
    and a --no-continue launch opened two sessions and sent its prompt
    twice (Opus and Fable reviews of ``e2e3bbc..5c68577``)."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    monkeypatch.setattr(server, "_JOIN_ANSWER_S", 1.0)
    hub = _KeepsOrCloses(stalls=3.0)
    try:
        with pytest.raises(server.LaunchRefused, match="did not answer within 1 seconds"):
            server._launch_into_hub(hub.port, cwd=str(acct), resume=None, no_continue=True,
                                    initial_prompt="once")
        assert [r[:2] for r in hub.requests] == [("GET", "/api/whoami"),
                                                ("POST", "/api/session/launch")]
    finally:
        hub.stop()


def test_a_launch_the_hub_answers_with_an_error_is_answered_and_not_asked_again(
        monkeypatch, acct, capsys):
    """For real: an error of the hub's own (a 500) is its answer, as one that
    could not open the session is -- said, and asked no more -- not no
    answer, which the launch asks again for half a minute (Fable review)."""
    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    hub = _KeepsOrCloses(fails=500)
    try:
        assert server._launch_into_hub(hub.port, cwd=str(acct), resume=None,
                                       no_continue=False) is None
        assert "Hub could not open the session: HTTP Error 500" in capsys.readouterr().out
    finally:
        hub.stop()


@pytest.mark.parametrize("trust", ["off", "on"])
def test_the_hub_keeps_the_connection_for_what_follows(monkeypatch, trust):
    """uvicorn and the middleware, for real: under off the challenge is
    refused, and the request with the token follows on the same connection;
    under on the launch's body does.  A hub that closed it would refuse its
    own launches."""
    import socket
    import threading
    import uvicorn

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body",
                    "body": json.dumps({"ok": True, "rid": "s1", "got": len(body)}).encode()})

    server._write_secret(session.local_token_path(), TOKEN, replace=False)
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    mw = _ExternalAuthMiddleware(app, password=None, lan_trust=trust,
                                 local_token=TOKEN, signin_key=b"\5" * 32)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    hub = uvicorn.Server(uvicorn.Config(mw, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=lambda: asyncio.run(hub.serve(sockets=[sock])),
                              daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if hub.started:
                break
            time.sleep(0.02)
        with server._hub_urlopen(port, "/api/session/launch", data=b'{"cwd": "x"}',
                                 timeout=5,
                                 headers={"Content-Type": "application/json"}) as resp:
            assert json.loads(resp.read())["got"] == len(b'{"cwd": "x"}')
    finally:
        hub.should_exit = True
        thread.join(10)
        sock.close()


# ---------------------------------------------------------------------------
# FORWARDED_ALLOW_IPS=*
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value,warns", [
    ("*", True), ("127.0.0.1, *", True), ("0.0.0.0/0", True), ("::/0", True),
    ("127.0.0.1", False), ("192.168.1.2,127.0.0.1", False), (None, False),
])
def test_forwarded_allow_ips_star_is_warned_of(monkeypatch, value, warns):
    if value is None:
        monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    else:
        monkeypatch.setenv("FORWARDED_ALLOW_IPS", value)
    cfg = parse_args([])
    lines = server._external_auth_report(server._resolve_external_auth(cfg), cfg)
    said = [line for level, line in lines
            if level >= logging.WARNING and "FORWARDED_ALLOW_IPS" in line]
    assert bool(said) is warns, lines
