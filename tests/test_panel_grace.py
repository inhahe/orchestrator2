"""How long a finished tool or background task stays on its panel.

A finished row stays, marked as it ended, until ``tool_manager.PANEL_GRACE_S``
after it started: a glance's worth for one that took no time, nothing for one
that ran longer.  (A background agent's row kept for what it said stays past
it: test_bg_agent_rows_kept.py.)  The grace used to be two settings,
``panel_delay`` and ``panel_grace``, that no flag set since the first day.
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from state import State, state_to_panels_dict           # noqa: E402
from tool_manager import (                              # noqa: E402
    PANEL_GRACE_S, complete_bg_task, complete_tool, register_bg_task,
    register_tool_use,
)


def _tool(st: State, tool_use_id: str, *, ran: float, parent: str | None = None,
          error: bool = False) -> None:
    """A tool call that ran for *ran* seconds and has just finished."""
    register_tool_use(st, tool_use_id, "Bash", {"command": "make"}, parent_id=parent)
    st.active_tools[tool_use_id]["started_at"] = time.monotonic() - ran
    complete_tool(st, tool_use_id, "done", error)


def _finished_tools(st: State) -> dict[str, dict]:
    return {t["tool_use_id"]: t for t in state_to_panels_dict(st)["completed_tools"]}


def test_a_quick_tool_stays_for_a_glance_marked_as_it_ended():
    st = State()
    _tool(st, "t1", ran=1.0)
    _tool(st, "t2", ran=1.0, error=True)

    rows = _finished_tools(st)
    assert rows["t1"]["is_error"] is False and rows["t2"]["is_error"] is True
    assert 0.9 < rows["t1"]["duration"] < PANEL_GRACE_S


def test_one_that_ran_longer_than_its_grace_goes_at_once():
    st = State()
    _tool(st, "t1", ran=PANEL_GRACE_S + 5)

    assert _finished_tools(st) == {}


def test_a_tool_an_agent_ran_is_not_shown_finished():
    """It was never a row of the panel's own: its Task's trail had it."""
    st = State()
    register_tool_use(st, "task", "Task", {"description": "x"})
    _tool(st, "sub", ran=1.0, parent="task")

    assert "sub" not in _finished_tools(st)


def test_its_grace_ends_where_it_started_plus_the_grace():
    st = State()
    _tool(st, "t1", ran=3.0)

    left = st.completed_panel_tools["t1"]["grace_end"] - time.monotonic()
    assert PANEL_GRACE_S - 3.5 < left < PANEL_GRACE_S - 2.5


def test_a_background_task_likewise():
    st = State()
    register_bg_task(st, "b1", "local_bash", "build")
    register_bg_task(st, "b2", "local_bash", "long build")
    st.background_tasks["b2"]["started_at"] -= PANEL_GRACE_S + 5
    complete_bg_task(st, "b1", "completed")
    complete_bg_task(st, "b2", "completed")

    assert [r["task_id"] for r in state_to_panels_dict(st)["completed_bg"]] == ["b1"]
