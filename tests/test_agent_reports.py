"""Each report a background agent makes reaches the user word for word
(--verbatim-agent-reports).

Each time a background agent stops -- finished, or waiting on background work
of its own -- the CLI hands the session's model a ``<task-notification>``
carrying the agent's last reply as its ``<result>``, and the user saw only the
model's account of it.  With the option on, the hub draws the report itself,
as a block of the agent's: no tokens, and nothing left to the model.

What the hub sees, measured against the bundled CLI 2.1.321 on 2026-12-16 (a
probe in a scratch directory):

* the notification's text never comes on the stream as a message;
* the ``task_notification`` system message's ``summary`` is the agent's last
  reply, whole and word for word (3,513 characters with ``<``, ``>`` and ``&``
  in them, equal to the agent's own last text) -- for a shell task it is the
  CLI's one line ("Background command ... completed");
* it comes just after a ``task_updated`` that already ended the task, so it is
  the duplicate ``_announce_bg_completion`` ignores;
* nothing in it says whether the result is interim.  The transcript's record
  does ("is waiting on its own background work"), and an agent stops so only
  with a job of its own still running: one whose ``task_started`` named the
  agent as its ``parent_task_id``.  An agent the agent launched does not count:
  it reports to the session itself, and the transcript says "finished";
* the session's transcript keeps the notification as a user record, the
  ``<result>`` XML-escaped, so history can draw it again after a reload.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from claude_agent_sdk.types import (  # noqa: E402
    TaskNotificationMessage, TaskStartedMessage,
)

import server                                          # noqa: E402
from cli_stream import send as _send, updated as _updated  # noqa: E402
from commands import classify, try_immediate_command   # noqa: E402
from config import SLASH_COMMANDS, Config, parse_args  # noqa: E402
from sdk_bridge import SDKBridge                       # noqa: E402
from session import agent_report_from_record, render_session_history  # noqa: E402
from state import State, init_state_from_config        # noqa: E402

AGENT_TU = "toolu_agent"
LONG = "\n".join(f"Line {i:02d}: the <report> & its [brackets] carry on, word "
                 f"for word, to the end of line {i:02d}." for i in range(1, 41))


def _bridge(*argv: str):
    cfg = parse_args(["--verbatim-agent-reports", *argv])
    state = init_state_from_config(cfg)
    sent: list[dict] = []

    async def bcast(msg: dict) -> None:
        sent.append(msg)

    br = SDKBridge(config=cfg, state=state, broadcaster=bcast)
    br._set_cli_state("idle")
    return br, state, sent


def _started(task_id="a1", *, task_type="local_agent", name="probe agent",
             tu=AGENT_TU, parent=None) -> TaskStartedMessage:
    data = {"parent_task_id": parent} if parent else {}
    return TaskStartedMessage(
        subtype="task_started", data=data, task_id=task_id, description=name,
        uuid="u", session_id="sid-1", tool_use_id=tu, task_type=task_type)


def _notified(task_id="a1", summary="FINAL REPORT: done.", status="completed",
              tu=AGENT_TU) -> TaskNotificationMessage:
    return TaskNotificationMessage(
        subtype="task_notification", data={}, task_id=task_id, status=status,
        output_file=f"C:\\t\\tasks\\{task_id}.output", summary=summary,
        uuid="u", session_id="sid-1", tool_use_id=tu)


def _reports(sent):
    return [m for m in sent if m.get("type") == "agent_report"]


def _run(br, *msgs):
    asyncio.run(_send(br, *msgs))


# --- live ----------------------------------------------------------------------

def test_an_agents_report_is_shown_word_for_word():
    br, state, sent = _bridge()
    _run(br, _started(), _updated("a1"), _notified(summary=LONG))

    [rep] = _reports(sent)
    assert rep["text"] == LONG
    assert rep["name"] == "probe agent"
    assert rep["status"] == "completed" and rep["interim"] is False
    assert rep["cut"] == 0 and rep["task_id"] == "a1"


def test_it_is_shown_though_the_task_had_ended_already():
    """Measured: task_updated ends the task first, and the notification after
    it, which alone carries the report, is the duplicate that is ignored."""
    br, state, sent = _bridge()
    _run(br, _started(), _updated("a1"), _notified())

    assert [m["type"] for m in sent].count("bg_complete") == 1
    assert len(_reports(sent)) == 1


def test_it_comes_after_the_tasks_end_and_before_the_turn_about_it():
    br, state, sent = _bridge()
    _run(br, _started(), _updated("a1"), _notified())

    kinds = [m["type"] for m in sent]
    assert kinds.index("bg_complete") < kinds.index("agent_report")


def test_a_report_made_while_waiting_on_a_job_of_its_own_is_interim():
    br, state, sent = _bridge()
    _run(br, _started(), _started("b1", task_type="local_bash", name="sleep 20",
                                  tu="toolu_job", parent="a1"),
         _updated("a1"), _notified(summary="INTERIM REPORT: waiting on the sleep."))

    [rep] = _reports(sent)
    assert rep["interim"] is True
    assert rep["text"] == "INTERIM REPORT: waiting on the sleep."


def test_and_its_report_once_the_job_is_done_is_not():
    br, state, sent = _bridge()
    _run(br, _started(), _started("b1", task_type="local_bash", tu="toolu_job",
                                  parent="a1"),
         _updated("a1"), _notified(summary="waiting"),
         _updated("b1"), _started(), _updated("a1"), _notified(summary="FINAL"))

    assert [(r["text"], r["interim"]) for r in _reports(sent)] == [
        ("waiting", True), ("FINAL", False)]


def test_another_agents_job_does_not_make_it_interim():
    br, state, sent = _bridge()
    _run(br, _started(), _started("a9", tu="toolu_other"),
         _started("b1", task_type="local_bash", tu="toolu_job", parent="a9"),
         _updated("a1"), _notified())

    assert _reports(sent)[0]["interim"] is False


def test_an_agent_it_launched_does_not_make_it_interim():
    """Measured: the CLI says "finished" -- that agent reports to the session."""
    br, state, sent = _bridge()
    _run(br, _started(), _started("a2", tu="toolu_inner", name="inner",
                                  parent="a1"),
         _updated("a1"), _notified(summary="OUTER: waiting on the inner agent."))

    assert _reports(sent)[0]["interim"] is False


def test_the_agent_it_launched_reports_to_the_user_too():
    br, state, sent = _bridge()
    _run(br, _started(), _started("a2", tu="toolu_inner", name="inner agent",
                                  parent="a1"),
         _updated("a2"), _notified("a2", "INNER FINAL: done.", tu="toolu_inner"))

    [rep] = _reports(sent)
    assert rep["name"] == "inner agent" and rep["text"] == "INNER FINAL: done."


def test_a_stopped_or_failed_agent_says_so():
    br, state, sent = _bridge()
    _run(br, _started(), _updated("a1", "killed"), _notified(status="stopped",
                                                             summary="partial"),
         _started("a2", tu="toolu_2"), _updated("a2", "failed"),
         _notified("a2", status="failed", summary="boom", tu="toolu_2"))

    assert [(r["status"], r["text"]) for r in _reports(sent)] == [
        ("stopped", "partial"), ("failed", "boom")]


def test_a_shell_tasks_end_is_no_report():
    br, state, sent = _bridge()
    _run(br, _started("b1", task_type="local_bash", tu="toolu_job"),
         _updated("b1"),
         _notified("b1", 'Background command "sleep" completed (exit code 0)',
                   tu="toolu_job"))

    assert not _reports(sent)


def test_an_agent_never_seen_to_start_is_found_by_its_tool_use():
    """Its Agent tool call is in the session's tool history."""
    br, state, sent = _bridge()
    state.tool_history.append({"tool_use_id": AGENT_TU, "name": "Agent",
                               "input": {"description": "resumed agent"}})
    _run(br, _notified(summary="done after all"))

    [rep] = _reports(sent)
    assert rep["name"] == "resumed agent" and rep["text"] == "done after all"


def test_a_task_never_seen_whose_tool_use_is_unknown_is_no_report():
    br, state, sent = _bridge()
    _run(br, _notified(summary="whose?"))

    assert not _reports(sent)


def test_a_task_never_seen_that_a_shell_started_is_no_report():
    br, state, sent = _bridge()
    state.tool_history.append({"tool_use_id": "toolu_job", "name": "Bash",
                               "input": {"command": "sleep 20"}})
    _run(br, _notified("b1", "Background command done", tu="toolu_job"))

    assert not _reports(sent)


def test_a_report_follows_the_end_it_reports_on_whichever_message_ends_it():
    """When the notification itself ends the task (no task_updated first),
    the task's end is drawn first all the same."""
    br, state, sent = _bridge()
    _run(br, _started(), _notified())

    kinds = [m["type"] for m in sent]
    assert kinds.index("bg_complete") < kinds.index("agent_report")


def test_a_very_long_report_is_cut_and_says_by_how_much(monkeypatch):
    import session
    monkeypatch.setattr(session, "AGENT_REPORT_SHOWN_CHARS", 100)
    br, state, sent = _bridge()
    _run(br, _started(), _updated("a1"), _notified(summary="x" * 150))

    [rep] = _reports(sent)
    assert rep["text"] == "x" * 100 and rep["cut"] == 50


def test_off_no_report_is_shown():
    br, state, sent = _bridge("--no-verbatim-agent-reports")
    _run(br, _started(), _updated("a1"), _notified())

    assert not _reports(sent)


def test_a_report_during_a_turn_of_ours_is_shown_too():
    """A turn of ours reads its own messages, and hands system ones to the
    same handler."""
    br, state, sent = _bridge()

    async def go():
        await br._handle_system_message(_started(), during_turn=True)
        await br._handle_system_message(_notified(), during_turn=True)

    asyncio.run(go())
    assert _reports(sent)[0]["text"] == "FINAL REPORT: done."


def test_it_is_no_turn_of_the_session():
    br, state, sent = _bridge()
    _run(br, _started(), _updated("a1"), _notified())

    assert not state.busy
    assert not [m for m in sent if m["type"] in ("assistant_text", "turn_start")]


# --- history -------------------------------------------------------------------

def _record(task_id, summary, result, *, note=None, status="completed",
            carried=False):
    """A notification as 2.1.321 records it: its result XML-escaped."""
    esc = (result.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
           if result is not None else None)
    text = (f"<task-notification>\n<task-id>{task_id}</task-id>\n"
            f"<tool-use-id>toolu_x</tool-use-id>\n"
            f"<output-file>C:\\t\\tasks\\{task_id}.output</output-file>\n"
            f"<status>{status}</status>\n<summary>{summary}</summary>"
            + (f"\n<note>{note}</note>" if note else "")
            + (f"\n<result>{esc}</result>" if esc is not None else "")
            + "\n<usage><subagent_tokens>29839</subagent_tokens><tool_uses>1"
              "</tool_uses><duration_ms>3235</duration_ms></usage>"
              "\n</task-notification>")
    rec = {"type": "user", "timestamp": "2026-12-16T16:51:32.056Z",
           "origin": {"kind": "task-notification", "producer": "session-task"},
           "isSidechain": False, "message": {"role": "user", "content": text}}
    if carried:
        rec["queueTranscriptOnly"] = True
    return rec


INTERIM_NOTE = ("This agent stopped with background work of its own still running. "
                "It may resume on its own when that work completes or reports, and "
                "the same task-id notifies again if it does; the result below may "
                "be interim.")
FINAL_NOTE = ("A task-notification fires each time this agent stops with no live "
              "background children of its own.")


def _reply(text="noted."):
    return {"type": "assistant", "timestamp": "2026-12-16T16:51:33.491Z",
            "message": {"model": "claude-opus-5-5", "role": "assistant",
                        "id": f"msg_{text}",
                        "content": [{"type": "text", "text": text}]}}


def _history(tmp_path, records, *, on=True):
    p = tmp_path / "s.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    _n, messages, _o, _t = render_session_history(p, agent_reports=on)
    return messages


def test_history_draws_each_report_again_word_for_word(tmp_path):
    msgs = _history(tmp_path, [
        _record("a1", 'Agent "probe agent" is waiting on its own background work',
                "INTERIM REPORT: waiting on the sleep.", note=INTERIM_NOTE),
        _reply(),
        _record("a1", 'Agent "probe agent" finished', LONG, note=FINAL_NOTE),
        _reply("noted again."),
    ])

    reps = [m for m in msgs if m["type"] == "agent_report"]
    assert [(r["name"], r["interim"], r["text"]) for r in reps] == [
        ("probe agent", True, "INTERIM REPORT: waiting on the sleep."),
        ("probe agent", False, LONG)]
    assert all(r["status"] == "completed" and r["cut"] == 0 for r in reps)
    # Where it was: before the model's word on it.
    kinds = [m["type"] for m in msgs]
    assert kinds.index("agent_report") < kinds.index("assistant")


def test_history_says_a_failed_or_stopped_agent_so(tmp_path):
    msgs = _history(tmp_path, [
        _record("a1", 'Agent "x" failed: boom', "partial", status="failed"),
        _record("a2", 'Agent "y" was stopped by user', "so far", status="killed"),
    ])

    assert [(m["name"], m["status"]) for m in msgs if m["type"] == "agent_report"] == [
        ("x", "failed"), ("y", "stopped")]


def test_off_history_draws_no_report(tmp_path):
    msgs = _history(tmp_path, [_record("a1", 'Agent "a" finished', "done")], on=False)

    assert not [m for m in msgs if m["type"] == "agent_report"]
    assert "done" not in json.dumps(msgs)


def test_a_shell_tasks_notification_is_no_report(tmp_path):
    msgs = _history(tmp_path, [_record(
        "b1", 'Background command "sleep 20" completed (exit code 0)', None)])

    assert not [m for m in msgs if m["type"] == "agent_report"]


def test_a_carried_notification_is_drawn_as_it_was(tmp_path):
    msgs = _history(tmp_path, [_record("a1", 'Agent "a" finished', "done",
                                       carried=True)])

    assert [m["type"] for m in msgs] == ["injected_prompt"]


def test_a_report_in_history_is_cut_too(tmp_path, monkeypatch):
    import session
    monkeypatch.setattr(session, "AGENT_REPORT_SHOWN_CHARS", 10)
    msgs = _history(tmp_path, [_record("a1", 'Agent "a" finished', "0123456789abc")])

    [rep] = [m for m in msgs if m["type"] == "agent_report"]
    assert rep["text"] == "0123456789" and rep["cut"] == 3


def test_a_description_that_says_waiting_is_not_taken_for_interim(tmp_path):
    """Review: "is waiting on" was looked for in the whole summary, the
    agent's own description included."""
    msgs = _history(tmp_path, [_record(
        "a1", 'Agent "Check what is waiting on the queue" finished', "Nothing is.",
        note=FINAL_NOTE)])

    [rep] = [m for m in msgs if m["type"] == "agent_report"]
    assert rep["name"] == "Check what is waiting on the queue"
    assert rep["interim"] is False


def test_an_agent_stopped_before_it_said_anything_is_drawn_again(tmp_path):
    """Review: live, its report reads that it said nothing; with no
    <result>, history drew nothing at all."""
    msgs = _history(tmp_path, [_record("a1", 'Agent "x" was stopped by user', None,
                                       status="killed")])

    [rep] = [m for m in msgs if m["type"] == "agent_report"]
    assert (rep["name"], rep["status"], rep["text"]) == ("x", "stopped", "")


def test_a_report_the_cli_handed_a_running_turn_is_drawn_again(tmp_path):
    """The CLI can hand a notification to a turn that is running, between
    its tool calls, and records it as a queued_command attachment
    (commandMode "task-notification", as its source has it; not measured),
    as it does a prompt the user sent then."""
    note = _record("a1", 'Agent "mid-turn agent" finished', "Done meanwhile.")
    msgs = _history(tmp_path, [
        {"type": "attachment", "timestamp": "2026-12-16T16:51:32.056Z",
         "attachment": {"type": "queued_command", "commandMode": "task-notification",
                        "prompt": note["message"]["content"],
                        "origin": {"kind": "task-notification"}}},
        _reply(),
    ])

    [rep] = [m for m in msgs if m["type"] == "agent_report"]
    assert (rep["name"], rep["text"]) == ("mid-turn agent", "Done meanwhile.")


def test_off_a_report_handed_to_a_running_turn_is_not_drawn(tmp_path):
    note = _record("a1", 'Agent "mid-turn agent" finished', "Done meanwhile.")
    msgs = _history(tmp_path, [
        {"type": "attachment", "attachment": {
            "type": "queued_command", "commandMode": "task-notification",
            "prompt": note["message"]["content"]}}], on=False)

    assert not [m for m in msgs if m["type"] == "agent_report"]
    assert "Done meanwhile" not in json.dumps(msgs)


def test_only_the_clis_own_record_is_read_as_a_report():
    """By its provenance, not its text: a prompt the user pasted a
    notification into is the user's."""
    rec = _record("a1", 'Agent "a" finished', "done")
    del rec["origin"]

    assert agent_report_from_record(rec) is None


def test_a_name_with_quotes_in_it_is_read_whole():
    rec = _record("a1", 'Agent "fix the "quoted" bug" finished', "done")

    assert agent_report_from_record(rec)["name"] == 'fix the "quoted" bug'


def test_the_hub_draws_history_with_the_sessions_option(tmp_path, monkeypatch):
    seen = {}

    def render(jsonl, **kw):
        seen.update(kw)
        return 0, [], [], []

    async def send_to(_ws, _msg):
        pass

    monkeypatch.setattr(server, "render_session_history", render)
    monkeypatch.setattr(server, "send_to", send_to)
    st = State()
    st.verbatim_agent_reports = True
    asyncio.run(server._send_session_history(object(), st, tmp_path / "s.jsonl"))

    assert seen.get("agent_reports") is True


# --- the flag, the command, the hand-over ---------------------------------------

def test_the_flag():
    assert Config().verbatim_agent_reports is False
    assert parse_args([]).verbatim_agent_reports is False
    assert parse_args(["--verbatim-agent-reports"]).verbatim_agent_reports is True
    assert "verbatim_agent_reports" not in parse_args([]).session_options_given
    assert "verbatim_agent_reports" in parse_args(
        ["--no-verbatim-agent-reports"]).session_options_given
    assert init_state_from_config(
        parse_args(["--verbatim-agent-reports"])).verbatim_agent_reports


def test_the_command():
    assert classify("/verbatim-agent-reports on") == ("verbatim-agent-reports", "on")
    assert "/verbatim-agent-reports" in SLASH_COMMANDS
    st, cfg = State(), Config()
    try_immediate_command("verbatim-agent-reports", "on", st, cfg)
    assert st.verbatim_agent_reports is True
    res = try_immediate_command("verbatim-agent-reports", "", st, cfg)
    assert "ON" in res.messages[0]["data"]["message"]
    try_immediate_command("verbatim-agent-reports", "off", st, cfg)
    assert st.verbatim_agent_reports is False
    res = try_immediate_command("verbatim-agent-reports", "maybe", st, cfg)
    assert "Usage" in res.messages[0]["data"]["message"]


def test_the_hand_over_says_only_what_the_launch_said():
    assert "verbatim_agent_reports" not in server._hub_launch_kwargs(
        parse_args([]), None)["session_options"]
    assert server._hub_launch_kwargs(parse_args(["--verbatim-agent-reports"]),
                                     None)["session_options"] == {
        "verbatim_agent_reports": True}


def test_a_launch_sets_it_for_its_session(monkeypatch, tmp_path):
    got = {}

    class _RT:
        rid = "R7"

    async def create(**kw):
        got.update(kw)
        return _RT()

    monkeypatch.setattr(server, "_create_runtime", create)
    monkeypatch.setattr(server, "config", parse_args([]))
    asyncio.run(server.api_session_launch({
        "cwd": str(tmp_path), "no_continue": True,
        "session_options": {"verbatim_agent_reports": True}}))

    assert got["session_options"] == {"verbatim_agent_reports": True}


def test_move_takes_it_along():
    st = State()
    st.verbatim_agent_reports = True
    rt = types.SimpleNamespace(state=st, config=parse_args([]), bridge=None)

    assert server._move_carry(rt, "C:\\w", "sid")["session_options"][
        "verbatim_agent_reports"] is True
