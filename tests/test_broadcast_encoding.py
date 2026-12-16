"""A message sent to several tabs is encoded once, and every tab is sent that text.

Measured 2026-12-16 while fixing the hang a 60 MB ``bg_complete`` caused: each
tab's writer serialised its own copy of every broadcast, and the replay buffer
serialised one more only to measure it.  Four tabs on a session meant five
encodings of every message, on the event loop.  Now a message is queued as a
``ws_channel.Outgoing``, which makes its text once: for the replay's measure,
or for the first writer to reach it.  The other tabs, a tab that resumes from
the replay, and the status ticker's change check all use that same text.

Each test counts the encodings of one message by wrapping ``json.dumps``,
which every encoding path (``ws_channel``, ``session_runtime``, ``server``)
calls through the one ``json`` module.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server                                            # noqa: E402
import ws_channel                                        # noqa: E402
from config import parse_args                            # noqa: E402
from session_runtime import SessionRuntime               # noqa: E402
from state import init_state_from_config                 # noqa: E402

TABS = 3


class _Tab:
    """A socket that keeps the exact text it is sent."""

    def __init__(self):
        self.texts: list[str] = []
        self.query_params = {}

    async def send_text(self, text):
        self.texts.append(text)

    def of_type(self, kind):
        return [t for t in self.texts if json.loads(t).get("type") == kind]


@pytest.fixture
def encodings(monkeypatch):
    """How many times a message of each type was encoded."""
    counts: dict = {}
    real = json.dumps

    def counting(obj, *a, **k):
        if isinstance(obj, dict):
            counts[obj.get("type")] = counts.get(obj.get("type"), 0) + 1
        return real(obj, *a, **k)

    monkeypatch.setattr(json, "dumps", counting)
    return counts


def _rt():
    cfg = parse_args([])
    return SessionRuntime(config=cfg, state=init_state_from_config(cfg), rid="s-enc")


async def _tabs(n=TABS):
    tabs = [_Tab() for _ in range(n)]
    for t in tabs:
        ws_channel.register(t)
    return tabs


async def _flush(tabs):
    await asyncio.sleep(0.05)       # let the per-socket writer tasks run
    for t in tabs:
        ws_channel.unregister(t)


def _one_text(tabs, kind):
    """The one text every tab was sent for its one message of *kind*."""
    sent = [t.of_type(kind) for t in tabs]
    assert all(len(s) == 1 for s in sent), sent
    assert len({s[0] for s in sent}) == 1, "the tabs were sent different texts"
    return sent[0][0]


def test_a_session_broadcast_is_encoded_once_for_all_its_tabs(encodings):
    rt = _rt()

    async def go():
        tabs = await _tabs()
        for t in tabs:
            rt.add_client(t)
        await rt.broadcast({"type": "assistant_text", "content": "x" * 1000})
        await _flush(tabs)
        return tabs

    tabs = asyncio.run(go())
    text = _one_text(tabs, "assistant_text")
    assert json.loads(text)["seq"] == 1
    # Once in all: the replay's measure is the encoding the tabs are sent.
    assert encodings.get("assistant_text") == 1, encodings


def test_a_snapshot_is_encoded_once_for_all_its_tabs(encodings):
    """Not numbered, so not measured: the first writer makes the text."""
    rt = _rt()

    async def go():
        tabs = await _tabs()
        for t in tabs:
            rt.add_client(t)
        await rt.broadcast({"type": "panel_update", "panels": {"x": 1}})
        await _flush(tabs)
        return tabs

    tabs = asyncio.run(go())
    _one_text(tabs, "panel_update")
    assert encodings.get("panel_update") == 1, encodings


def test_a_resumed_tab_is_sent_the_text_the_others_were(encodings, monkeypatch):
    async def nothing(*a, **k):
        pass

    monkeypatch.setattr(server, "_push_session_list", nothing)
    monkeypatch.setattr(server, "_ws_runtime", {})
    monkeypatch.setattr(server, "lobby_clients", set())
    rt = _rt()

    async def go():
        tabs = await _tabs()
        for t in tabs:
            rt.add_client(t)
        await rt.broadcast({"type": "assistant_text", "content": "y" * 1000})
        late = (await _tabs(1))[0]
        await server._resume_ws(late, rt, rt.replay_since(rt.epoch, 0))
        await _flush(tabs + [late])
        return tabs + [late]

    tabs = asyncio.run(go())
    _one_text(tabs, "assistant_text")
    assert encodings.get("assistant_text") == 1, encodings


def test_a_hub_wide_broadcast_is_encoded_once(encodings, monkeypatch):
    async def go():
        tabs = await _tabs()
        monkeypatch.setattr(server, "_ws_clients", set(tabs))
        await server.broadcast({"type": "server_shutdown", "reason": "bye"})
        await _flush(tabs)
        return tabs

    tabs = asyncio.run(go())
    _one_text(tabs, "server_shutdown")
    assert encodings.get("server_shutdown") == 1, encodings


def test_a_lobby_broadcast_is_encoded_once(encodings, monkeypatch):
    async def go():
        tabs = await _tabs()
        monkeypatch.setattr(server, "_lobby_targets", lambda: set(tabs))
        await server.lobby_broadcast({"type": "session_list", "sessions": []})
        await _flush(tabs)
        return tabs

    tabs = asyncio.run(go())
    _one_text(tabs, "session_list")
    assert encodings.get("session_list") == 1, encodings


def test_the_ticker_sends_the_text_it_compared(encodings, monkeypatch):
    """Its change check is the encoding the tabs are sent, not one more."""
    rt = _rt()

    async def go():
        tabs = await _tabs()
        for t in tabs:
            rt.add_client(t)
        assert await server._tick_runtime(rt) is True
        await _flush(tabs)
        return tabs

    tabs = asyncio.run(go())
    assert _one_text(tabs, "status_update") == rt.last_status_sig
    assert encodings.get("status_update") == 1, encodings


def test_a_large_message_is_said_once_not_once_per_tab(caplog, monkeypatch):
    caplog.set_level(logging.WARNING, logger="orchestrator.ws")
    monkeypatch.setattr(ws_channel, "LARGE_MESSAGE_BYTES", 1000)
    rt = _rt()

    async def go():
        tabs = await _tabs()
        for t in tabs:
            rt.add_client(t)
        await rt.broadcast({"type": "bg_complete", "output": "z" * 5000})
        await _flush(tabs)
        return tabs

    tabs = asyncio.run(go())
    _one_text(tabs, "bg_complete")
    said = [r.getMessage() for r in caplog.records if r.name == "orchestrator.ws"]
    assert len(said) == 1 and "bg_complete" in said[0], said
