"""A finished background agent that said something keeps its row until the
user dismisses it.

What a background agent says is shown in its row of the background panel
(--bg-agent-messages; test_bg_agent_texts.py).  A finished row went at the end
of its grace period -- ``PANEL_GRACE_S`` (10 s) from when it started, which
an agent that ran longer than that has passed when it ends -- and what
the agent said, its report among it, went with it.  Now a finished row whose
agent said something stays, marked ``kept`` in the panels, until the user
dismisses it: for the session, so every tab drops it, and a reload does not
bring it back (``POST /api/bg/dismiss``).  A row that said nothing goes with
its grace, as before.

The hub keeps what at most ``BG_AGENTS_WITH_TEXTS`` agents said, for every
tab that attaches: past that, the one whose loss shows least goes -- an agent
shown in no row, then one that has only made tool calls, then the oldest
kept row, dismissed with a note in the chat, and a running agent's last.
Never in the status ticker's snapshot: a kept row carries ``kept``, never the
texts.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                          # noqa: E402
import tool_manager                                    # noqa: E402
from cli_stream import send as _send, updated as _updated  # noqa: E402
from config import parse_args                          # noqa: E402
from session_runtime import SessionRuntime             # noqa: E402
from state import (                                    # noqa: E402
    State, init_state_from_config, set_session_option, state_to_panels_dict,
)
from test_bg_agent_texts import (                      # noqa: E402
    AGENT_TU, _bridge, _launch, _launched, _says, _started,
)
from tool_manager import (                             # noqa: E402
    complete_bg_task, dismiss_bg_row, keep_agent_text, note_agent_tool_use,
    register_bg_task, show_ended_agent_row,
)


def _agent(st: State, task_id: str = "a1", tu: str = AGENT_TU, *,
           ran: float = 120.0, said: str | None = "Done: the loop is fixed.") -> None:
    """A background agent that ran for *ran* seconds -- longer than its
    grace, so its row would go when it ends -- and said *said*."""
    register_bg_task(st, task_id, "local_agent", f"agent {task_id}", tool_use_id=tu)
    entry = st.background_tasks[task_id]
    entry["started_at"] = time.monotonic() - ran
    if said:
        keep_agent_text(st, tu, said)


def _finished(st: State) -> dict[str, dict]:
    return {r["task_id"]: r for r in state_to_panels_dict(st)["completed_bg"]}


# --- kept past its grace --------------------------------------------------------

def test_a_finished_agent_that_said_something_is_kept():
    st = State()
    _agent(st)
    complete_bg_task(st, "a1", "completed")

    rows = _finished(st)
    assert "a1" in rows, "it went with its grace"
    assert rows["a1"]["kept"] is True and rows["a1"]["tool_use_id"] == AGENT_TU


def test_one_that_said_nothing_goes_with_its_grace_as_before():
    st = State()
    _agent(st, said=None)
    note_agent_tool_use(st, AGENT_TU)          # tool calls are not words
    complete_bg_task(st, "a1", "completed")

    assert _finished(st) == {}


def test_kept_with_no_grace_at_all(monkeypatch):
    """With no grace for finished rows (``PANEL_GRACE_S`` 0), one whose
    agent said something is still kept."""
    monkeypatch.setattr(tool_manager, "PANEL_GRACE_S", 0.0)
    st = State()
    _agent(st)
    complete_bg_task(st, "a1", "completed")

    assert _finished(st)["a1"]["kept"] is True


def test_one_still_in_its_grace_is_shown_unkept():
    st = State()
    _agent(st, ran=1.0, said=None)
    complete_bg_task(st, "a1", "completed")

    assert _finished(st)["a1"]["kept"] is False


class _WS:
    def __init__(self):
        self.sent: list[dict] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(json.loads(data))


def test_the_status_ticker_keeps_it_and_carries_none_of_what_it_said():
    """The ticker expires finished rows too, and sends the panels every two
    seconds: the row stays, and the texts are not in it."""
    cfg = parse_args([])
    st = init_state_from_config(cfg)
    _agent(st, said="a sentence the agent said " * 20)
    complete_bg_task(st, "a1", "completed")
    rt = SessionRuntime(config=cfg, state=st)
    ws = _WS()
    rt.add_client(ws)

    asyncio.run(server._tick_runtime(rt))

    assert "a1" in st.completed_panel_bg
    tick = json.dumps(ws.sent)
    assert '"kept": true' in tick
    assert "a sentence the agent said" not in tick


def test_a_text_after_its_end_brings_its_row_back():
    """Its last words can come after the CLI says it ended, by which time its
    row has gone with its grace."""
    br, st, sent = _bridge()
    asyncio.run(_send(br, _launch(), _started(), _launched()))
    st.background_tasks["a1"]["started_at"] -= 120
    asyncio.run(_send(br, _updated("a1")))
    assert "a1" not in st.completed_panel_bg

    asyncio.run(_send(br, _says("Done.")))

    assert _finished(st)["a1"]["kept"] is True


def test_a_text_after_a_dismissal_does_not_bring_it_back():
    """Review: the agent's last words can come after its end -- and after
    the user dismissed its row."""
    br, st, sent = _bridge()
    asyncio.run(_send(br, _launch(), _started(), _launched(), _says("one")))
    asyncio.run(_send(br, _updated("a1")))
    assert asyncio.run(br.dismiss_bg_rows([("a1", None)])) == 1

    asyncio.run(_send(br, _says("and one more thing")))

    assert "a1" not in _finished(st)


def test_an_agent_that_starts_again_has_one_row():
    """An agent that ended to wait on a job of its own starts again under
    its old task id: running, not finished as well."""
    st = State()
    _agent(st)
    complete_bg_task(st, "a1", "completed")
    register_bg_task(st, "a1", "local_agent", "agent a1", tool_use_id=AGENT_TU)

    panels = state_to_panels_dict(st)
    assert [t["task_id"] for t in panels["background_tasks"]] == ["a1"]
    assert panels["completed_bg"] == []


def test_turned_off_it_goes_with_its_grace():
    """Off drops what was said, and with nothing kept the row is not."""
    st = State()
    _agent(st)
    complete_bg_task(st, "a1", "completed")
    set_session_option(st, "bg_agent_messages", False)

    assert _finished(st) == {}


# --- dismissed ------------------------------------------------------------------

def test_dismissing_takes_the_row_and_what_it_said():
    st = State()
    _agent(st)
    complete_bg_task(st, "a1", "completed")

    assert dismiss_bg_row(st, "a1") == AGENT_TU
    assert _finished(st) == {} and AGENT_TU not in st.bg_agent_texts


def test_a_running_task_is_not_dismissed():
    st = State()
    _agent(st)

    assert dismiss_bg_row(st, "a1") is None
    assert "a1" in st.background_tasks and AGENT_TU in st.bg_agent_texts


def test_a_shell_tasks_finished_row_is_dismissed_with_no_agent():
    st = State()
    register_bg_task(st, "b1", "local_bash", "build")
    complete_bg_task(st, "b1", "completed")

    assert dismiss_bg_row(st, "b1") == ""
    assert "b1" not in st.completed_panel_bg


def test_a_dismissal_reaches_every_tab():
    """The row goes from the panels at once, and the tabs drop what the
    agent said, which outlives a row in a tab."""
    br, st, sent = _bridge()
    _agent(st)
    complete_bg_task(st, "a1", "completed")

    assert asyncio.run(br.dismiss_bg_rows([("a1", None)])) == 1

    told = [m for m in sent if m.get("type") == "bg_agent_dismissed"]
    assert told == [{"type": "bg_agent_dismissed", "task_id": "a1", "agent": AGENT_TU}]
    panels = [m["panels"] for m in sent if m.get("type") == "status_update"]
    assert panels and panels[-1]["completed_bg"] == []
    assert not asyncio.run(br.dismiss_bg_rows([("a1", None)])), "dismissed twice"


def test_the_hub_dismisses_it_for_a_tab(monkeypatch):
    seen = []

    class _Br:
        async def dismiss_bg_rows(self, rows):
            [(task_id, _seq)] = rows
            seen.append(task_id)
            return int(task_id == "a1")

    monkeypatch.setattr(server, "_resolve_queue_rt",
                        lambda body: (None, State(), _Br()))
    assert asyncio.run(server.api_bg_dismiss({"task_id": " a1 ", "rid": "s1"})) == {"ok": True}
    assert asyncio.run(server.api_bg_dismiss({"task_id": "zz"}))["ok"] is False
    assert asyncio.run(server.api_bg_dismiss({}))["ok"] is False
    assert seen == ["a1", "zz"]


# --- bounded: what goes when the hub keeps too many -------------------------------

def test_what_no_row_shows_goes_before_a_kept_row(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 2)
    st = State()
    _agent(st, "a1", "kept")
    complete_bg_task(st, "a1", "completed")
    keep_agent_text(st, "rowless", "said in no row")
    keep_agent_text(st, "new", "hello")

    assert list(st.bg_agent_texts) == ["kept", "new"]
    assert "a1" in _finished(st)


def test_tool_calls_alone_go_before_a_kept_row(monkeypatch):
    """A running agent that has not spoken yet loses only its count of
    tool calls; a kept row would lose all it said."""
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 2)
    st = State()
    _agent(st, "a1", "kept")
    complete_bg_task(st, "a1", "completed")
    _agent(st, "a2", "quiet", said=None)
    note_agent_tool_use(st, "quiet")
    keep_agent_text(st, "new", "hello")

    assert list(st.bg_agent_texts) == ["kept", "new"]


def test_a_new_agents_tool_calls_do_not_push_out_a_kept_row(monkeypatch):
    """Review: a newcomer's first tool call is only a count; a kept row is
    what its agent said.  The count is not kept."""
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 1)
    st = State()
    _agent(st, "a1", "kept")
    complete_bg_task(st, "a1", "completed")
    _agent(st, "a2", "new", said=None)
    dismissed: list[dict] = []
    note_agent_tool_use(st, "new", dismissed)

    assert list(st.bg_agent_texts) == ["kept"] and dismissed == []
    assert "a1" in _finished(st)


def test_but_they_push_out_what_no_row_shows(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 1)
    st = State()
    keep_agent_text(st, "rowless", "said in no row")
    _agent(st, "a2", "new", said=None)
    note_agent_tool_use(st, "new")

    assert list(st.bg_agent_texts) == ["new"]


def test_a_running_agent_goes_last(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 2)
    st = State()
    _agent(st, "a1", "running")
    _agent(st, "a2", "kept")
    complete_bg_task(st, "a2", "completed")
    dismissed: list[dict] = []
    keep_agent_text(st, "new", "hello", dismissed)

    assert list(st.bg_agent_texts) == ["running", "new"]
    assert dismissed == [{"task_id": "a2", "agent": "kept", "name": "agent a2"}]
    assert "a2" not in st.completed_panel_bg


def test_what_no_row_shows_goes_before_tool_calls(monkeypatch):
    """Even one heard from since: what no row shows costs nothing."""
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 2)
    st = State()
    _agent(st, "a1", "quiet", said=None)
    note_agent_tool_use(st, "quiet")
    keep_agent_text(st, "rowless", "said in no row")
    keep_agent_text(st, "new", "hello")

    assert list(st.bg_agent_texts) == ["quiet", "new"]


def test_the_one_heard_from_longest_ago_goes_first(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 2)
    st = State()
    _agent(st, "a1", "old")
    _agent(st, "a2", "older")
    complete_bg_task(st, "a1", "completed")
    complete_bg_task(st, "a2", "completed")
    keep_agent_text(st, "older", "spoke again")
    keep_agent_text(st, "new", "hello")

    assert list(st.bg_agent_texts) == ["older", "new"]


def test_a_row_in_its_grace_is_left_to_it(monkeypatch):
    """Its agent said nothing, so the row was not kept for it: dropping the
    count of its tool calls leaves its grace as it was."""
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 2)
    st = State()
    _agent(st, "a1", "kept")
    complete_bg_task(st, "a1", "completed")
    _agent(st, "a2", "graced", ran=1.0, said=None)
    note_agent_tool_use(st, "graced")
    complete_bg_task(st, "a2", "completed")
    dismissed: list[dict] = []
    keep_agent_text(st, "new", "hello", dismissed)

    assert "graced" not in st.bg_agent_texts and dismissed == []
    assert "a2" in st.completed_panel_bg


def test_a_kept_row_that_has_to_go_is_dismissed_with_a_note(monkeypatch):
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 1)
    br, st, sent = _bridge()
    _agent(st, "a1", "kept")
    complete_bg_task(st, "a1", "completed")
    asyncio.run(_send(br, _launch("toolu_new"), _started("a2", "toolu_new"),
                      _launched("toolu_new"), _says("hello", "toolu_new")))

    assert [m for m in sent if m.get("type") == "bg_agent_dismissed"] == [
        {"type": "bg_agent_dismissed", "task_id": "a1", "agent": "kept"}]
    notes = [m["data"].get("message", "") for m in sent if m.get("type") == "system_msg"]
    assert any("“agent a1”" in n and "at most 1 agent said" in n for n in notes), notes
    assert "a1" not in _finished(st)
    panels = [m["panels"] for m in sent if m.get("type") == "status_update"]
    assert panels and "a1" not in [r["task_id"] for r in panels[-1]["completed_bg"]],         "the tabs keep the row until the next tick"


def test_a_nameless_one_is_not_named_by_a_placeholder(monkeypatch):
    """Review: the note read “a background agent” as if it were a name."""
    monkeypatch.setattr(tool_manager, "BG_AGENTS_WITH_TEXTS", 1)
    br, st, sent = _bridge()
    _agent(st, "a1", "kept")
    st.background_tasks["a1"]["name"] = ""
    complete_bg_task(st, "a1", "completed")
    asyncio.run(_send(br, _launch("toolu_new"), _started("a2", "toolu_new"),
                      _launched("toolu_new"), _says("hello", "toolu_new")))

    notes = [m["data"].get("message", "") for m in sent if m.get("type") == "system_msg"]
    assert any(n.startswith("A finished background agent was taken off") for n in notes), notes


# --- reconnect, /clear ------------------------------------------------------------

def test_a_reconnect_keeps_the_kept_rows():
    """It orphans the running tasks and clears the finished rows -- but not
    those kept for what their agents said, which had ended already."""
    br, st, sent = _bridge()
    _agent(st, "a1", "kept")
    complete_bg_task(st, "a1", "completed")
    _agent(st, "a2", "graced", ran=1.0, said=None)
    complete_bg_task(st, "a2", "completed")
    register_bg_task(st, "b1", "local_bash", "build")

    assert asyncio.run(br._orphan_bg_tasks("the reconnect")) == 1

    assert set(st.completed_panel_bg) == {"a1"}


def test_an_agent_a_reconnect_stops_keeps_its_row_if_it_said_something():
    """Review: its words went with its running row, as its report never
    would come.  It ends there, stopped, and is kept like any finished
    agent; one that said nothing goes with the rest."""
    br, st, sent = _bridge()
    _agent(st, "a1", "talker")
    _agent(st, "a2", "quiet", said=None)

    assert asyncio.run(br._orphan_bg_tasks("the reconnect")) == 2

    rows = _finished(st)
    assert set(rows) == {"a1"} and rows["a1"]["status"] == "stopped"
    assert rows["a1"]["kept"] is True and st.background_tasks == {}


def test_clear_drops_them_and_tells_the_tabs():
    """They belong to the conversation /clear leaves; a tab's copy of what
    their agents said outlives the rows, so it is told to drop it."""
    br, st, sent = _bridge()
    _agent(st)
    complete_bg_task(st, "a1", "completed")

    async def no_connect(*a, **k):
        pass

    br.connect = no_connect
    asyncio.run(br._clear_context())

    assert st.completed_panel_bg == {} and st.bg_agent_texts == {}
    assert {"type": "bg_agent_texts", "agents": {}} in sent


def test_show_ended_agent_row_needs_an_ended_task():
    st = State()
    _agent(st)                                   # running
    show_ended_agent_row(st, AGENT_TU)
    assert st.completed_panel_bg == {}

    st2 = State()
    show_ended_agent_row(st2, "never-seen")
    assert st2.completed_panel_bg == {}


def test_a_page_of_the_hub_before_this_has_nothing_to_dismiss_with():
    """kept is sent only true or false: a page reads its absence, from an
    older hub, as a row it cannot dismiss."""
    st = State()
    _agent(st)
    complete_bg_task(st, "a1", "completed")
    assert isinstance(_finished(st)["a1"]["kept"], bool)

