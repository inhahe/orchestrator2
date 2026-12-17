"""``--trust-tailscale``: a phone on the owner's tailnet needs no password.

Without it a phone on the tailnet is an outside client: it reaches the PC's
100.x address through Tailscale's encrypted tunnel, and is asked for the
password there.  With ``--trust-tailscale`` (or ``ORCH2_TRUST_TAILSCALE``),
off by default -- a tailnet can hold devices shared with its owner, or other
people's -- a connection counts as the LAN's when **both** ends are Tailscale
addresses: the client in 100.64.0.0/10 or fd7a:115c:a1e0::/48, and the local
address it arrived on (``scope["server"]``) too.  100.64.0.0/10 is also
carrier-grade NAT's range, so a client address there proves nothing by
itself.  And the local address must be one of Tailscale's own interface's,
not merely in its range: a carrier or a hotel network may give the machine
itself a 100.x address, as NetBird and Cloudflare WARP do.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import math
import os
import sys
import types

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


#: This machine's Tailscale interfaces' addresses, as the tests have it.
OWN = frozenset({ipaddress.ip_address(PC), ipaddress.ip_address(PC6)})


@pytest.fixture(autouse=True)
def _tailscale_interface(monkeypatch):
    """PC and PC6 are this machine's Tailscale interface's, and no other
    interface is on a network a client here is on; looked up afresh."""
    found = {"now": OWN, "others": ()}
    monkeypatch.setattr(server, "_tailnet_view",
                        lambda: server._TailnetView(found["now"], found["others"]))
    monkeypatch.setattr(server, "_tailscale_seen",
                        (-math.inf, server._TailnetView(frozenset(), ())))
    return found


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
        monkeypatch.setattr(commands, "hub_external_access", None)
        monkeypatch.setattr(server, "_external_auth", None)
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



# ---------------------------------------------------------------------------
# The local address must be Tailscale's own interface's
# ---------------------------------------------------------------------------

HOTEL_GUEST, HOTEL_PC = "100.70.1.5", "100.70.1.9"
#: The lookup itself, which the fixture above stands in for.
_REAL_LOOKUP = server._tailnet_view


def test_a_guest_of_a_network_numbered_like_tailscale_is_an_outside_one():
    """A hotel's, a carrier's, NetBird's or WARP's network gives this machine
    a 100.x address of its own, which is no Tailscale interface's."""
    assert not _let_in(_mw(True), HOTEL_GUEST, HOTEL_PC)
    assert not _let_in(_mw(True, "made-up-pw"), HOTEL_GUEST, HOTEL_PC)


def _nic(*addresses):
    """Made-up psutil addresses: "a" or "a/netmask"."""
    import socket
    nics = []
    for a in addresses:
        address, _, mask = a.partition("/")
        nics.append(types.SimpleNamespace(
            family=socket.AF_INET6 if ":" in address else socket.AF_INET,
            address=address, netmask=mask or None))
    return nics


def test_tailscales_interfaces_are_known_by_name_or_by_its_ipv6_prefix(monkeypatch):
    import psutil
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {
        "Tailscale": _nic("100.64.12.34", "fe80::1%7"),            # Windows
        "tailscale0": _nic("100.99.0.1"),                          # Linux
        "utun4": _nic("100.80.0.1", "fd7a:115c:a1e0::5"),          # macOS
        "NetBird": _nic("100.90.0.2"),
        # A carrier's, with an address in Tailscale's IPv6 prefix that any
        # device on the Wi-Fi can make it take, with one router advertisement.
        "Wi-Fi": _nic(HOTEL_PC + "/255.255.0.0", "192.168.1.184/255.255.255.0",
                      "fd7a:115c:a1e0:1234::99"),
        "utun2": _nic("fe80::2%9"),                                # someone else's
    })
    view = _REAL_LOOKUP()                         # over made-up interfaces
    found = {str(a) for a in view.own}
    assert found == {"100.64.12.34", "100.99.0.1", "100.80.0.1", "fd7a:115c:a1e0::5"}
    # Not fe80::1 either: an address Tailscale's interface has before it is up.
    assert {str(n) for n in view.others} >= {"100.70.0.0/16", "192.168.1.0/24"}


def test_a_lookup_without_psutil_trusts_nothing(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert _REAL_LOOKUP() == server._TailnetView(frozenset(), ())


def test_a_neighbour_on_another_network_is_an_outside_one(_tailscale_interface):
    """A weak-host system (macOS) takes a packet for its Tailscale address in
    on the Wi-Fi too, and answers a guest of the Wi-Fi's network there."""
    _tailscale_interface["others"] = (ipaddress.ip_network("100.70.0.0/16"),)
    assert not _let_in(_mw(True), HOTEL_GUEST, PC)
    assert _let_in(_mw(True), PHONE, PC), "a tailnet peer elsewhere was refused"


def test_a_lookup_that_fails_trusts_nothing(monkeypatch):
    import psutil

    def broken():
        raise OSError("an adapter went away")

    monkeypatch.setattr(psutil, "net_if_addrs", broken)
    assert _REAL_LOOKUP() == server._TailnetView(frozenset(), ())


def test_an_interface_that_comes_up_later_is_found(_tailscale_interface):
    """Tailscale started after the hub: its address is looked up again once
    the last lookup is old, and not for every connection before that."""
    _tailscale_interface["now"] = frozenset()
    assert not _let_in(_mw(True), PHONE, PC)
    _tailscale_interface["now"] = OWN
    assert not _let_in(_mw(True), PHONE, PC), "looked up again at once"
    seen_at, view = server._tailscale_seen
    server._tailscale_seen = (seen_at - server._TAILSCALE_RESCAN, view)
    assert _let_in(_mw(True), PHONE, PC)


def test_the_startup_says_which_addresses_it_trusts(monkeypatch, caplog, _tailscale_interface):
    for own, says in ((OWN, PC), (frozenset(), "no Tailscale address yet")):
        caplog.clear()
        _tailscale_interface["now"] = own
        monkeypatch.setattr(commands, "hub_external_access", None)
        monkeypatch.setattr(server, "_external_auth", None)
        monkeypatch.setattr(server, "config", parse_args(["--trust-tailscale"]))
        with caplog.at_level(logging.INFO, logger="orchestrator2"):
            server.build_app()
        assert any(says in r.getMessage() for r in caplog.records), caplog.text


def test_a_detached_launch_says_there_is_no_tailscale_interface_yet(_tailscale_interface):
    """Its child would log it to a console nobody sees."""
    _tailscale_interface["now"] = frozenset()
    notes = server._external_auth_notes(parse_args(["--trust-tailscale"]))
    assert any("no Tailscale address yet" in n for n in notes), notes
    _tailscale_interface["now"] = OWN
    assert server._external_auth_notes(parse_args(["--trust-tailscale"])) == []
