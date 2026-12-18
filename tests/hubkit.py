"""A hub with one session in it, for tests that drive ``server`` by message.

``conftest.hub`` is the fixture.  Tests import ``FakeWS`` from here to be a
tab.  ``server`` is imported only when a hub is made: it is slow to import,
and most of the suite never needs it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json


class FakeWS:
    """A tab: what the hub sent it, decoded, in order."""

    def __init__(self):
        self.sent = []

    async def send_text(self, data):
        self.sent.append(json.loads(data))


class FakeBridge:
    """Just enough bridge for the hub's message routing."""

    def __init__(self):
        self.event_queue = asyncio.Queue()

    async def flush_pending_turn_end(self):
        pass

    async def stop(self, **_kw):
        pass


@contextlib.contextmanager
def one_session_hub(bridge=None):
    """Make a runtime with a fresh Config and State the hub's only and default
    one, and yield it; the hub's globals are put back afterwards.

    *bridge*, called with that Config and State, makes the runtime's bridge;
    a ``FakeBridge`` without it.
    """
    import server
    from config import parse_args
    from session_runtime import SessionRuntime
    from state import State

    cfg = parse_args([])
    st = State()
    rt = SessionRuntime(config=cfg, state=st, rid="R1")
    rt.bridge = bridge(cfg, st) if bridge is not None else FakeBridge()
    saved = (dict(server.runtimes), server._default_runtime, server.config,
             server.state, server.bridge, dict(server._ws_runtime))
    server.runtimes.clear()
    server.runtimes[rt.rid] = rt
    server._default_runtime = rt
    server.config = cfg
    server.state = st
    server.bridge = rt.bridge
    try:
        yield rt
    finally:
        server.runtimes.clear()
        server.runtimes.update(saved[0])
        server._default_runtime = saved[1]
        server.config = saved[2]
        server.state = saved[3]
        server.bridge = saved[4]
        server._ws_runtime.clear()
        server._ws_runtime.update(saved[5])


#: The local token a stood-in hub holds: made up, and kept in the test's own
#: folder (conftest keeps every account's state out of the real ones).
STAND_IN_TOKEN = b"\x05" * 32


def stand_in_hub(monkeypatch, answer, *, token=STAND_IN_TOKEN):
    """Stand *answer* in for the hub on this machine's port: what the hub's
    own requests to a hub get (``server._local_urlopen``).  Like a hub, it
    answers each challenge with proof that it holds the local token
    (``server._local_proof``), which is kept where this user's is
    (``session.local_token_path``) for the launch to check it against: a
    launch sends nothing to a listener that proves nothing.

    *answer(req, timeout)* returns the response, or raises urllib's
    HTTPError, as ``urlopen`` does."""
    import urllib.error
    from urllib.parse import urlsplit

    import server
    import session

    server._write_secret(session.local_token_path(), token, replace=True)

    def urlopen(req, timeout=None):
        nonce = {k.lower(): v for k, v in req.header_items()}.get(
            server.LOCAL_CHALLENGE_HEADER.lower())
        proof = ({server.LOCAL_PROOF_HEADER: server._local_proof(
            token, nonce, "127.0.0.1", urlsplit(req.full_url).port)} if nonce else {})
        try:
            resp = answer(req, timeout)
        except urllib.error.HTTPError as exc:
            exc.headers = {**dict(exc.headers or {}), **proof}
            raise
        resp.headers = {**dict(getattr(resp, "headers", None) or {}), **proof}
        return resp

    monkeypatch.setattr(server, "_local_urlopen", urlopen)
