"""Every finished row of the background panel dismissed at once.

A finished background agent that said something keeps its row until the user
dismisses it (test_bg_agent_rows_kept.py), one ✕ at a time.  The panel also
offers to dismiss every finished row at once -- kept ones and those still in
their grace alike, never a running one -- in one request
(``POST /api/bg/dismiss-finished``), through the hub's state like the single
✕: every tab drops the rows, a reload does not bring them back, and a tab
that resumes is replayed the dismissals.

Which rows: those the tab showed finished when the user clicked, each named
by its task and its ``seq``.  A task that finishes between the click and the
hub handling it -- its row, and its agent's report, never seen -- stays; so
does one that has started again since (running), or ended again (another
seq: ``register_bg_task`` gives each start its own).
"""

from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                          # noqa: E402
from state import State, state_to_panels_dict          # noqa: E402
from test_bg_agent_rows_kept import _agent, _finished  # noqa: E402
from test_bg_agent_texts import AGENT_TU, _bridge      # noqa: E402
from tool_manager import (                             # noqa: E402
    complete_bg_task, dismiss_bg_row, register_bg_task,
)


def _seq(st: State, task_id: str) -> int:
    """The seq the tab was shown *task_id*'s finished row with."""
    return st.completed_panel_bg[task_id]["seq"]


def _scene():
    """A bridge whose session has a finished agent kept for what it said
    (a1), a finished shell task in its grace (b1) and a running agent (a2)."""
    br, st, sent = _bridge()
    _agent(st, "a1")
    complete_bg_task(st, "a1", "completed")
    register_bg_task(st, "b1", "local_bash", "build")
    complete_bg_task(st, "b1", "completed")
    _agent(st, "a2", "toolu_running")
    sent.clear()
    return br, st, sent


def test_every_finished_row_goes_kept_or_not_and_no_running_one():
    br, st, sent = _scene()
    shown = [("a1", _seq(st, "a1")), ("b1", _seq(st, "b1")),
             ("a2", st.background_tasks["a2"]["seq"])]

    assert asyncio.run(br.dismiss_bg_rows(shown)) == 2

    assert _finished(st) == {}
    assert "a2" in st.background_tasks, "a running agent was dismissed"
    assert AGENT_TU not in st.bg_agent_texts, "what a dismissed agent said stayed"
    assert "toolu_running" in st.bg_agent_texts


def test_each_tab_is_told_each_row_and_sent_the_panels_once():
    br, st, sent = _scene()

    asyncio.run(br.dismiss_bg_rows([("a1", _seq(st, "a1")), ("b1", _seq(st, "b1"))]))

    told = [m for m in sent if m.get("type") == "bg_agent_dismissed"]
    assert told == [{"type": "bg_agent_dismissed", "task_id": "a1", "agent": AGENT_TU},
                    {"type": "bg_agent_dismissed", "task_id": "b1", "agent": ""}]
    panels = [m["panels"] for m in sent if m.get("type") == "status_update"]
    assert len(panels) == 1 and panels[0]["completed_bg"] == []
    assert sent[-1]["type"] == "status_update", "the panels came before a dismissal"


def test_nothing_dismissed_sends_nothing():
    br, st, sent = _scene()

    assert asyncio.run(br.dismiss_bg_rows([("gone", 1), ("a2", None)])) == 0
    assert sent == []


def test_a_task_that_finished_after_the_click_stays():
    """The choice: what the tab showed, not whatever is finished when the
    hub gets the request -- the late one's report would go unseen."""
    br, st, sent = _scene()
    shown = [("a1", _seq(st, "a1")), ("b1", _seq(st, "b1"))]
    complete_bg_task(st, "a2", "completed")      # between the click and the hub

    asyncio.run(br.dismiss_bg_rows(shown))

    assert set(_finished(st)) == {"a2"}


def test_one_that_started_again_since_stays_running():
    br, st, sent = _scene()
    seen = _seq(st, "a1")
    register_bg_task(st, "a1", "local_agent", "agent a1", tool_use_id=AGENT_TU)

    assert asyncio.run(br.dismiss_bg_rows([("a1", seen)])) == 0
    assert "a1" in st.background_tasks


def test_one_that_ended_again_since_is_another_ending_and_stays():
    br, st, sent = _scene()
    seen = _seq(st, "a1")
    register_bg_task(st, "a1", "local_agent", "agent a1", tool_use_id=AGENT_TU)
    complete_bg_task(st, "a1", "completed")

    assert asyncio.run(br.dismiss_bg_rows([("a1", seen)])) == 0
    assert "a1" in _finished(st)


def test_a_row_named_without_its_seq_goes_whichever_ending_it_is():
    """A page from before the seq was sent names only the task."""
    st = State()
    _agent(st)
    complete_bg_task(st, "a1", "completed")

    assert dismiss_bg_row(st, "a1", 999) is None and "a1" in _finished(st)
    assert dismiss_bg_row(st, "a1") == AGENT_TU and _finished(st) == {}


def test_the_hub_says_once_that_it_can_dismiss_them_all():
    """A page offers it only to a hub that says so, when the tab attaches:
    an older one has no route to take the request.  Said once, not in every
    snapshot of the panels the ticker sends."""
    assert "dismiss-finished" in server.HUB_HEARS
    assert "dismiss_finished" not in state_to_panels_dict(State())


# --- The routes ---------------------------------------------------------------

class _Br:
    def __init__(self, gone: int = 1):
        self.asked: list[list] = []
        self.gone = gone

    async def dismiss_bg_rows(self, rows):
        self.asked.append(list(rows))
        return self.gone


def _route(monkeypatch, br):
    monkeypatch.setattr(server, "_resolve_queue_rt",
                        lambda body: (None, State(), br) if br else (None, None, None))


def test_the_hub_dismisses_them_for_a_tab(monkeypatch):
    br = _Br(gone=2)
    _route(monkeypatch, br)

    got = asyncio.run(server.api_bg_dismiss_finished({"rid": "s1", "rows": [
        {"task_id": " a1 ", "seq": 3}, {"task_id": "b1", "seq": 5},
        {"task_id": "c1"}, {"task_id": "d1", "seq": True}, {"task_id": "e1", "seq": "7"}]}))

    assert got == {"ok": True, "dismissed": 2}
    assert br.asked == [[("a1", 3), ("b1", 5), ("c1", None), ("d1", None), ("e1", None)]]


def test_what_names_no_row_is_left_out(monkeypatch):
    br = _Br()
    _route(monkeypatch, br)

    asyncio.run(server.api_bg_dismiss_finished(
        {"rows": [{"task_id": ""}, {"seq": 3}, "a1", None, {"task_id": 4}]}))

    assert br.asked == [[]]


def test_a_request_without_rows_is_refused(monkeypatch):
    br = _Br()
    _route(monkeypatch, br)

    assert asyncio.run(server.api_bg_dismiss_finished({}))["ok"] is False
    assert asyncio.run(server.api_bg_dismiss_finished({"rows": "a1"}))["ok"] is False
    assert br.asked == []
    _route(monkeypatch, None)
    assert asyncio.run(server.api_bg_dismiss_finished({"rows": []}))["ok"] is False


def test_the_single_dismiss_names_its_ending_too(monkeypatch):
    br = _Br()
    _route(monkeypatch, br)

    assert asyncio.run(server.api_bg_dismiss({"task_id": "a1", "seq": 3})) == {"ok": True}
    assert asyncio.run(server.api_bg_dismiss({"task_id": "a1"})) == {"ok": True}
    assert br.asked == [[("a1", 3)], [("a1", None)]]
    br.gone = 0
    assert asyncio.run(server.api_bg_dismiss({"task_id": "a1"}))["ok"] is False
