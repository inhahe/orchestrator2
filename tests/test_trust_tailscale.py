"""``--trust-tailscale``: a phone on the owner's tailnet needs no password.

Asked 2026-12-17: the user reaches the hub over Tailscale instead of a
forwarded port.  That works without this: the phone connects to the PC's
100.x address through an encrypted WireGuard tunnel, the hub takes the
address for an outside one, and asks for the password inside the tunnel.
With ``--trust-tailscale`` (or ``ORCH2_TRUST_TAILSCALE``), off by default --
a tailnet can hold devices shared with its owner, or other people's -- a
connection counts as the LAN's when **both** ends are Tailscale addresses:
the client in 100.64.0.0/10 or fd7a:115c:a1e0::/48, and the local address it
arrived on (``scope["server"]``) too.  100.64.0.0/10 is also carrier-grade
NAT's range, so a client address there proves nothing by itself.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands                                      # noqa: E402
import server                                        # noqa: E402
from config import parse_args                        # noqa: E402
from server import _ExternalAuthMiddleware           # noqa: E402
from tests.test_external_auth import _inner_app      # noqa: E402

PHONE = "100.101.102.103"         # a tailnet device
PC = "100.64.12.34"               # this machine's own Tailscale address
PHONE6 = "fd7a:115c:a1e0:ab12:4843:cd96:6258:b240"
PC6 = "fd7a:115c:a1e0::1"
LAN_PC = "192.168.1.10"           # this machine on the LAN
PUBLIC_PC = "203.0.113.5"         # this machine at a public address


@pytest.fixture(autouse=True)
def _no_ambient_env(monkeypatch):
    for name in ("ORCH2_TRUST_TAILSCALE", "ORCH2_EXTERNAL_ACCESS",
                 "ORCH2_EXTERNAL_PASSWORD", "ORCH2_EXTERNAL_PASSWORD_FILE"):
        monkeypatch.delenv(name, raising=False)


def _let_in(mw, client, server_addr, kind="http"):
    """Whether *mw* passes a credential-less connection from *client* that
    arrived on this machine's *server_addr* (None: unknown) on to the hub."""
    scope = {"type": kind, "path": "/", "client": (client, 50123),
             "server": (server_addr, 8420) if server_addr else None,
             "headers": [], "query_string": b"",
             "scheme": "ws" if kind == "websocket" else "http"}
    ran = []

    async def app(s, receive, send):
        ran.append(True)
        if kind == "http":
            await _inner_app(s, receive, send)

    async def receive():
        return ({"type": "websocket.connect"} if kind == "websocket"
                else {"type": "http.request", "body": b"", "more_body": False})

    async def send(_message):
        pass

    mw.app = app
    asyncio.run(mw(scope, receive, send))
    return bool(ran)


def _mw(trust, password=None):
    return _ExternalAuthMiddleware(_inner_app, password=password, trust_tailscale=trust)


# ---------------------------------------------------------------------------
# Off by default: a Tailscale address is an outside one
# ---------------------------------------------------------------------------

def test_off_by_default():
    assert server._resolve_external_auth(parse_args([])).trust_tailscale is False
    assert _ExternalAuthMiddleware(_inner_app, password=None).trust_tailscale is False


@pytest.mark.parametrize("password", [None, "made-up-pw"])
def test_untrusted_a_tailnet_client_is_an_outside_one(password):
    """Refused with external access off, asked for the password with it on:
    what the user had before, and has unless they opt in."""
    assert not _let_in(_mw(False, password), PHONE, PC)


# ---------------------------------------------------------------------------
# On: both ends must be Tailscale addresses
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["http", "websocket"])
@pytest.mark.parametrize("client,local", [(PHONE, PC), (PHONE6, PC6)], ids=["v4", "v6"])
def test_trusted_a_tailnet_connection_needs_no_password(client, local, kind):
    """Even with external access off (no password in force)."""
    assert _let_in(_mw(True), client, local, kind)


@pytest.mark.parametrize("local", [LAN_PC, PUBLIC_PC, "127.0.0.1", None],
                         ids=["lan", "public", "loopback", "unknown"])
def test_a_cgnat_client_on_another_local_address_is_still_an_outside_one(local):
    """A carrier's NAT numbers its customers from 100.64.0.0/10 too: such a
    client reaching a port forwarded from the internet arrives on the LAN or
    public address, and must still give the password."""
    assert not _let_in(_mw(True), PHONE, local)
    assert not _let_in(_mw(True, "made-up-pw"), PHONE, local)


@pytest.mark.parametrize("client", ["8.8.8.8", "2001:db8::1"])
def test_an_outside_client_on_the_tailscale_address_is_still_an_outside_one(client):
    assert not _let_in(_mw(True), client, PC)


@pytest.mark.parametrize("client,local,trusted", [
    ("100.64.0.0", PC, True), ("100.127.255.255", PC, True),
    ("100.63.255.255", PC, False), ("100.128.0.0", PC, False),
    ("fd7a:115c:a1e0:ffff::1", PC6, True), ("fd7a:115c:a1e1::1", PC6, False),
    ("not-an-address", PC, False),
    (PHONE, "100.63.255.255", False), (PHONE6, "fd7a:115c:a1e1::1", False),
])
def test_the_tailscale_ranges_end_where_they_end(client, local, trusted):
    assert _let_in(_mw(True), client, local) is trusted


def test_the_lan_still_needs_nothing():
    assert _let_in(_mw(True), "192.168.1.5", LAN_PC)
    assert _let_in(_mw(False), "192.168.1.5", LAN_PC)


# ---------------------------------------------------------------------------
# Turning it on
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("argv,env,expected", [
    (["--trust-tailscale"], None, True),
    ([], "1", True), ([], "on", True), ([], "YES", True), ([], "true", True),
    ([], "0", False), ([], "off", False), ([], "", False),
    (["--no-trust-tailscale"], "1", False),
    (["--trust-tailscale"], "0", True),
])
def test_the_flag_then_the_variable(monkeypatch, argv, env, expected):
    if env is not None:
        monkeypatch.setenv("ORCH2_TRUST_TAILSCALE", env)
    assert server._resolve_external_auth(parse_args(argv)).trust_tailscale is expected


@pytest.mark.parametrize("access", [[], ["--external-access", "on"],
                                    ["--external-access", "on",
                                     "--external-password", "made-up-pw"]],
                         ids=["off", "refused", "on"])
def test_it_holds_whatever_external_access_says(access):
    assert server._resolve_external_auth(
        parse_args(["--trust-tailscale", *access])).trust_tailscale is True


def test_the_hub_trusts_what_it_was_told_to(monkeypatch, caplog):
    """build_app hands it to the middleware, says so at startup, and /status
    reports it; a hub not told to says nothing of Tailscale."""
    for argv, trusted in ((["--trust-tailscale"], True), ([], False)):
        caplog.clear()
        monkeypatch.setattr(commands, "hub_external_auth", None)
        monkeypatch.setattr(server, "config", parse_args(argv))
        with caplog.at_level(logging.INFO, logger="orchestrator2"):
            app = server.build_app()
        assert _let_in(app, PHONE, PC) is trusted
        said = [r.getMessage() for r in caplog.records if r.name == "orchestrator2"]
        assert any("Tailscale trusted" in m for m in said) is trusted, said
        info = commands._cmd_status("", _state(), parse_args(argv)).messages[0]["data"]
        assert ("tailscale" in info) is trusted


def _state():
    from state import State
    return State()
