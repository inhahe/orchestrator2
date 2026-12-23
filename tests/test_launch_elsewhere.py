"""A launch of a session another process holds is sent to it, not parked.

The lobby's open of such a session offers to go to the window that holds it
(``session_elsewhere``).  A launch from a terminal posts the session to the
hub instead (``/api/session/launch``), which opened a runtime for it, and
the runtime parked "already open elsewhere" -- its CLI refuses a session
another process runs -- until the holder was closed and ``/connect`` run.
Now the hub answers that the session is held, and where, and the launch
sends the user there: to the hub that holds it, at its address for opening
that session, or, held by what is no hub, says which process and stops.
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
from state import State                              # noqa: E402

SID = "sid-held"


def _holder(port=8421):
    return types.SimpleNamespace(holder_pid=4242, started="10:15", port=port)


def _launch(monkeypatch, *, holder, open_here=False):
    """The hub's answer to a launch of SID, held by *holder* (None: by no
    one), open in this hub already if *open_here*; and what it was asked to
    open."""
    monkeypatch.setattr(server, "find_most_recent_session_for_cwd",
                        lambda cwd, config_dir=None: Path(f"{SID}.jsonl"))
    monkeypatch.setattr(server, "config", parse_args([]))

    async def held(_sid):
        return holder
    monkeypatch.setattr(server, "_held_by_another", held)
    created: list[dict] = []

    async def create(**kw):
        created.append(kw)
        return types.SimpleNamespace(rid="R2")
    monkeypatch.setattr(server, "_create_runtime", create)
    runtimes = {}
    if open_here:
        st = State()
        st.session_id = SID
        runtimes["R1"] = types.SimpleNamespace(
            rid="R1", state=st, config=parse_args([]), bridge=None)
    monkeypatch.setattr(server, "runtimes", runtimes)
    return asyncio.run(server.api_session_launch({"cwd": "C:\\w"})), created


def test_a_session_held_elsewhere_is_not_opened_here(monkeypatch):
    res, created = _launch(monkeypatch, holder=_holder())
    assert created == [], "a runtime was opened, to park refused"
    assert res["ok"] is False
    assert res["elsewhere"]["session_id"] == SID
    assert res["elsewhere"]["port"] == 8421 and res["elsewhere"]["holder_pid"] == 4242


def test_one_open_here_already_is_still_joined(monkeypatch):
    """Another process holding what this hub has open is that process's
    trouble: the launch joins this hub's runtime, as it always did."""
    res, created = _launch(monkeypatch, holder=_holder(), open_here=True)
    assert res.get("ok") is True and res.get("rid") == "R1" and created == []


def test_one_nobody_holds_is_opened(monkeypatch):
    res, created = _launch(monkeypatch, holder=None)
    assert res.get("ok") is True and len(created) == 1


@pytest.fixture
def opened(monkeypatch):
    """The addresses a launch opened in the browser."""
    urls: list[str] = []
    monkeypatch.setattr(server, "_open_in_browser", urls.append)
    return urls


def test_the_launch_is_sent_to_the_hub_that_holds_it(opened, capsys):
    holder = {"session_id": SID, "holder_pid": 4242, "started": "10:15",
              "port": 8421, "cwd": "C:\\w", "account": ""}
    with pytest.raises(SystemExit) as done:
        server._go_to_holder(holder, open_browser=True)
    assert done.value.code == 0
    assert opened == ["http://127.0.0.1:8421/?open=sid-held&cwd=C%3A%5Cw"]
    assert "port 8421" in capsys.readouterr().out


def test_held_by_no_hub_it_says_which_process_and_stops(opened, monkeypatch):
    said = []
    monkeypatch.setattr(server, "_report_launch_failure",
                        lambda message, dialog: said.append(message))
    holder = {"session_id": SID, "holder_pid": 4242, "started": "10:15",
              "port": None, "cwd": "C:\\w", "account": ""}
    with pytest.raises(SystemExit) as done:
        server._go_to_holder(holder, open_browser=True)
    assert done.value.code == 2 and opened == []
    assert said and "pid 4242" in said[0]


def test_the_hubs_answer_reaches_the_launch_as_where_to_go(monkeypatch):
    """_launch_into_hub reads the answer: held elsewhere is neither a
    refusal nor a session it could not open."""
    import contextlib
    import io
    import json

    answer = {"ok": False, "error": "held",
              "elsewhere": {"session_id": SID, "port": 8421}}

    @contextlib.contextmanager
    def urlopen(_port, _path, **_k):
        yield io.BytesIO(json.dumps(answer).encode("utf-8"))
    monkeypatch.setattr(server, "_hub_urlopen", urlopen)
    with pytest.raises(server.LaunchElsewhere) as where:
        server._launch_into_hub(8420, cwd="C:\\w", resume=None, no_continue=False)
    assert where.value.holder["port"] == 8421


def test_a_launch_joining_the_hub_goes_where_it_is_sent(monkeypatch):
    holder = {"session_id": SID, "port": 8421}

    def elsewhere(_port, **_k):
        raise server.LaunchElsewhere(holder)
    monkeypatch.setattr(server, "_launch_into_hub", elsewhere)
    went = []

    def go(where, open_browser):
        went.append((where, open_browser))
        raise SystemExit(0)
    monkeypatch.setattr(server, "_go_to_holder", go)
    cfg = parse_args(["--open"])
    with pytest.raises(SystemExit):
        server._join_hub(cfg, None, {})
    assert went == [(holder, True)]
