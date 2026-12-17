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
from state import State, state_to_panels_dict  # noqa: E402
from tool_manager import ROW_TEXT_CHARS, complete_tool, register_tool_use  # noqa: E402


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


def test_a_row_registered_without_a_header_is_named():
    """A row whose record has no header (one made by hand, or older) is
    still drawn with its name."""
    st = State()
    st.active_tools["t1"] = {"name": "Read", "input": {"file_path": "a"}, "started_at": 0.0,
                             "seq": 1}
    (row,) = state_to_panels_dict(st)["active_tools"]

    assert row["header"] == {"name": "Read"} and "input" not in row
