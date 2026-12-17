"""A tool's row in the side panel is sent its summary line, not its input.

The panels go to every tab in every status update (``server._tick_runtime``):
every two seconds while anything runs, since a running session's clock
changes the snapshot.  A row carried its tool's whole input, so a long Write's
content or an agent's prompt went to every tab again and again for as long as
the tool ran -- the same kind of fault as the 60 MB of a background task's
output a tab was once sent.  Now a row is its header, each text in it cut
(``tool_manager.row_header``); the input reaches a tab once, with the call's
block in the chat, and the row's detail is read from there when it is opened
(``tests/tool_panel.test.js``).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server  # noqa: E402
import tool_manager  # noqa: E402
from config import Config  # noqa: E402
from session_runtime import SessionRuntime  # noqa: E402
from state import ROW_COMMAND_CHARS, State, state_to_panels_dict  # noqa: E402
from tool_manager import (  # noqa: E402
    ROW_TEXT_CHARS, complete_bg_task, complete_tool, register_tool_use,
)


def _calls(n: int) -> list[tuple[str, str, dict]]:
    """Calls of the tools whose inputs run longest, each part of them *n*
    characters long."""
    return [
        ("w1", "Write", {"file_path": "notes.md", "content": "x\n" * (n // 2)}),
        ("b1", "Bash", {"command": "echo " + "y" * n, "description": "d" * n}),
        ("a1", "Agent", {"description": "Look into it", "prompt": "p" * n,
                         "subagent_type": "s" * n}),
        ("g1", "Grep", {"pattern": "q" * n, "path": "."}),
        ("e1", "Edit", {"file_path": "a.py", "old_string": "o" * n, "new_string": "n" * n}),
        ("m1", "mcp__x__y", {"payload": ["z" * n]}),
    ]


class FakeWS:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(data)


def _status_update(n: int, finished: bool = False) -> str:
    """The status update a tab is sent while the calls of *n* characters run
    (or, *finished*, just after they ended): as ``_tick_runtime`` sends it."""
    st = State()
    for tool_use_id, name, inp in _calls(n):
        register_tool_use(st, tool_use_id, name, inp)
        if finished:
            complete_tool(st, tool_use_id, "done", False)
    rt = SessionRuntime(config=Config(), state=st)
    ws = FakeWS()
    rt.add_client(ws)
    assert asyncio.run(server._tick_runtime(rt)) is True
    (sent,) = ws.sent
    return sent


@pytest.mark.parametrize("finished", [False, True])
def test_the_status_update_does_not_grow_with_a_running_tools_input(finished):
    """What every tab is sent every tick is as long for a call of a million
    characters as for one of ten thousand -- give or take the digits of
    their sizes -- and a few K in all."""
    long = _status_update(10_000, finished)
    longer = _status_update(1_000_000, finished)

    assert abs(len(longer) - len(long)) < 50, (len(long), len(longer))
    assert len(longer) < 6_000, len(longer)
    rows = json.loads(longer)["panels"]["completed_tools" if finished else "active_tools"]
    assert len(rows) == 6 and all("input" not in r for r in rows), rows


def test_a_row_says_what_its_tool_is_doing():
    st = State()
    register_tool_use(st, "b1", "Bash", {"command": "make all\nmake test", "description": "Build"})
    register_tool_use(st, "w1", "Write", {"file_path": "notes.md", "content": "a\nb\n"})
    rows = {r["tool_use_id"]: r for r in state_to_panels_dict(st)["active_tools"]}

    assert rows["b1"]["header"]["command_preview"] == "make all"
    assert rows["b1"]["header"]["description"] == "Build"
    assert rows["w1"]["header"] == tool_manager.format_tool_header(
        "Write", {"file_path": "notes.md", "content": "a\nb\n"})
    assert rows["w1"]["name"] == "Write" and rows["w1"]["seq"] == rows["b1"]["seq"] + 1


def test_a_long_text_in_a_row_is_cut_and_says_so():
    st = State()
    register_tool_use(st, "g1", "Grep", {"pattern": "q" * 5000, "path": "."})
    register_tool_use(st, "m1", "Read", {"file_path": "a.py", "offset": ["not", "a number"],
                                         "limit": 10 ** 40})
    rows = {r["tool_use_id"]: r for r in state_to_panels_dict(st)["active_tools"]}

    assert rows["g1"]["header"]["pattern"] == "q" * ROW_TEXT_CHARS + "…"
    assert rows["g1"]["header"]["path"] == "."
    # What is no plain number is written as text, and cut the same.
    assert rows["m1"]["header"]["offset"] == '["not", "a number"]'
    assert rows["m1"]["header"]["limit"] == str(10 ** 40)


def test_a_finished_row_keeps_its_line():
    st = State()
    register_tool_use(st, "b1", "Bash", {"command": "make", "description": "Build"})
    complete_tool(st, "b1", "ok", False)
    (row,) = state_to_panels_dict(st)["completed_tools"]

    assert row["header"]["command_preview"] == "make" and "input" not in row


# --- a background task's row: its command, cut ------------------------------------

def _bg_update(n: int, finished: bool = False) -> str:
    """The status update a tab is sent while a background shell task of an
    *n*-character command runs (or, *finished*, once it ended)."""
    st = State()
    command = "for f in *; do echo $f; done # " + "c" * n
    register_tool_use(st, "b1", "Bash", {"command": command, "run_in_background": True})
    tool_manager.register_bg_task(st, "t1", "local_bash", "Loop", tool_use_id="b1")
    st.background_tasks["t1"]["command"] = command
    if finished:
        complete_bg_task(st, "t1", "completed")
    rt = SessionRuntime(config=Config(), state=st)
    ws = FakeWS()
    rt.add_client(ws)
    assert asyncio.run(server._tick_runtime(rt)) is True
    (sent,) = ws.sent
    return sent


@pytest.mark.parametrize("finished", [False, True])
def test_the_status_update_does_not_grow_with_a_background_tasks_command(finished):
    """A background task runs for minutes or hours, its row in every update;
    a row kept for what an agent said stays until it is dismissed."""
    long = _bg_update(10_000, finished)
    longer = _bg_update(1_000_000, finished)

    assert abs(len(longer) - len(long)) < 20, (len(long), len(longer))
    # Its first tool's row is cut at 200; its own command at 1,000.
    assert len(longer) < 5_000, len(longer)
    (row,) = json.loads(longer)["panels"]["completed_bg" if finished else "background_tasks"]
    assert len(row["command"]) == ROW_COMMAND_CHARS and row["command"].startswith("for f in *")
    assert row["command_more"] == len("for f in *; do echo $f; done # ") + 1_000_000 - ROW_COMMAND_CHARS


def test_a_short_command_goes_whole():
    (row,) = json.loads(_bg_update(10))["panels"]["background_tasks"]

    assert row["command"] == "for f in *; do echo $f; done # " + "c" * 10
    assert "command_more" not in row


# --- what an opened row reads: made from the session's state --------------------

def _read(st, kind: str, key: str) -> dict:
    """POST /api/text/page for *kind* *key* of the session *st*, from its
    start."""
    real = server._resolve_queue_rt
    server._resolve_queue_rt = lambda body: (None, st, None)
    try:
        return asyncio.run(server.api_text_page({"rid": "s1", "kind": kind, "key": key}))
    finally:
        server._resolve_queue_rt = real


def test_an_opened_tool_row_reads_its_input_whole_from_the_hub(tmp_path, monkeypatch):
    """Whatever the chat's block of the call holds -- trimmed away, or not
    drawn yet -- the hub holds the input of every call its panel shows, and
    gives it on asking."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    st = State()
    inp = {"file_path": "notes.md", "content": "x" * 3000}
    register_tool_use(st, "w1", "Write", inp)

    page = _read(st, server.PANEL_TOOL_INPUT, "w1")
    assert page["ok"] and json.loads(page["items"][0]["text"]) == inp, page
    # Finished, while its panel still shows it.
    complete_tool(st, "w1", "ok", False)
    assert json.loads(_read(st, server.PANEL_TOOL_INPUT, "w1")["items"][0]["text"]) == inp
    # Gone from the panel: not given.
    st.completed_panel_tools.clear()
    assert _read(st, server.PANEL_TOOL_INPUT, "w1") == {"ok": False, "error": "not kept"}


def test_a_long_input_is_read_page_after_page_made_once(tmp_path, monkeypatch):
    """Made again for each page, a long input would cost as its size
    squared to read: its JSON is made once, and kept with its record."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    st = State()
    inp = {"file_path": "big.txt", "content": "y" * 300_000}
    register_tool_use(st, "w1", "Write", inp)
    made = []
    real = json.dumps
    monkeypatch.setattr(server.json, "dumps",
                        lambda obj, *a, **k: (made.append(obj is inp), real(obj, *a, **k))[1])

    text, after = "", -1
    while True:
        real_resolve = server._resolve_queue_rt
        server._resolve_queue_rt = lambda body: (None, st, None)
        try:
            page = asyncio.run(server.api_text_page({"rid": "s1", "kind": server.PANEL_TOOL_INPUT,
                                                     "key": "w1", "after": after}))
        finally:
            server._resolve_queue_rt = real_resolve
        text += "".join(i["text"] for i in page["items"])
        after = page["items"][-1]["n"] if page["items"] else after
        if not page["more"]:
            break

    assert json.loads(text) == inp
    assert after >= 4, f"{after + 1} pages: not long enough to say"
    assert made.count(True) == 1, f"made {made.count(True)} times"


def test_an_opened_task_row_reads_its_whole_command_from_the_hub(tmp_path, monkeypatch):
    """The command of a background agent's own job is in no input the hub
    keeps of a call it broadcast: it is read from the task's entry."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    st = State()
    command = "for f in *; do echo $f; done # " + "c" * 3000
    tool_manager.register_bg_task(st, "t1", "local_bash", "Loop", tool_use_id="agent-job")
    st.background_tasks["t1"]["command"] = command
    (row,) = state_to_panels_dict(st)["background_tasks"]
    assert row["command_more"] == len(command) - ROW_COMMAND_CHARS

    page = _read(st, server.PANEL_TASK_COMMAND, "t1")
    assert page["ok"] and page["items"][0]["text"] == command, page
    complete_bg_task(st, "t1", "completed")
    assert _read(st, server.PANEL_TASK_COMMAND, "t1")["items"][0]["text"] == command
    assert _read(st, server.PANEL_TASK_COMMAND, "nobody") == {"ok": False, "error": "not kept"}


def test_a_row_registered_without_a_header_is_named():
    """A row whose record has no header (one made by hand, or older) is
    still drawn with its name."""
    st = State()
    st.active_tools["t1"] = {"name": "Read", "input": {"file_path": "a"}, "started_at": 0.0,
                             "seq": 1}
    (row,) = state_to_panels_dict(st)["active_tools"]

    assert row["header"] == {"name": "Read"} and "input" not in row
