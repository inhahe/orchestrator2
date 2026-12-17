"""What a finished background task's row carries of its output file.

Reported 2026-12-16: "the webpage keeps hanging for a few seconds at a time",
in a session whose background agent took screenshots.  A background agent's
output file is its whole transcript, base64 screenshots and all (60 MB by
then, and growing each time the agent was resumed), and every completion of
it read that file on the hub's event loop and sent all of it to every tab
viewing the session.  Measured: the hub's loop stopped for 4.8 s compressing
the frame once per tab (py-spy: ``permessage_deflate.encode`` under
``ClientChannel._run``), and each tab's main thread then spent 0.8 s on it.

Now the row carries an agent's last reply, which is what the agent has to
say, and for any other task the end of its output, bounded; the file is read
in a thread, and only for a completion that is going to be shown.

Offline: a real ``SDKBridge`` with a list broadcaster; no SDK subprocess.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sdk_bridge  # noqa: E402
import text_store  # noqa: E402
from claude_agent_sdk.types import SystemMessage, TaskNotificationMessage  # noqa: E402
from config import parse_args  # noqa: E402
from sdk_bridge import SDKBridge  # noqa: E402
from state import init_state_from_config  # noqa: E402
from tool_manager import (  # noqa: E402
    RESULT_SENT_CHARS,
    TASK_OUTPUT_SHOWN_BYTES,
    read_task_output,
    register_bg_task,
)

REPLY = "Both banners are done.\n\n| File | Size |\n|---|---|\n| a.png | 3 MB |"


def _bridge():
    cfg = parse_args([])
    state = init_state_from_config(cfg)
    sent: list[dict] = []

    async def bcast(msg: dict) -> None:
        sent.append(msg)

    return SDKBridge(config=cfg, state=state, broadcaster=bcast), state, sent


def _rec(kind: str, content, msg_id: str | None = None) -> dict:
    """One transcript record, keys in the order the CLI writes them."""
    message = {"role": kind, "content": content}
    if msg_id:
        message = {"id": msg_id, **message}
    return {"parentUuid": None, "isSidechain": True, "agentId": "a1",
            "type": kind, "message": message}


def _screenshot(mb: float) -> dict:
    """A tool result carrying a screenshot of about *mb* megabytes."""
    data = "iVBORw0KGgo" + "A" * int(mb * 1_000_000)
    return _rec("user", [{"type": "tool_result", "tool_use_id": "t", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                     "data": data}}]}])


def _transcript(tmp_path, records: list[dict]) -> str:
    path = tmp_path / "a1.output"
    path.write_bytes(b"".join(json.dumps(r, separators=(",", ":")).encode() + b"\n"
                              for r in records))
    return str(path)


def _agent_transcript(tmp_path) -> str:
    """An agent that looked at screenshots, then reported."""
    return _transcript(tmp_path, [
        _rec("user", "Make the banners."),
        *[_screenshot(1.5) for _ in range(6)],
        _rec("assistant", [{"type": "thinking", "thinking": "Done, say so."}], "m9"),
        _rec("assistant", [{"type": "text", "text": REPLY}], "m9"),
    ])


def _completions(sent):
    return [m for m in sent if m.get("type") == "bg_complete"]


# --------------------------------------------------------------------------
# Through the bridge, as the CLI's messages arrive
# --------------------------------------------------------------------------

def test_a_background_agents_row_carries_its_reply_not_its_transcript(tmp_path):
    """The bug: 9 MB of transcript in the row, every completion."""
    path = _agent_transcript(tmp_path)
    assert os.path.getsize(path) > 8_000_000
    br, state, sent = _bridge()
    register_bg_task(state, "a1", "local_agent", "Banner upscale")

    asyncio.run(br._route(SystemMessage(subtype="task_updated", data={
        "task_id": "a1", "patch": {"status": "completed"}, "output_file": path})))

    done = _completions(sent)
    assert len(done) == 1
    assert done[0]["output"] == REPLY, "the row carries something else than the reply"
    assert len(json.dumps(done[0])) < 4096


def test_the_file_its_start_stated_is_read_the_same_way(tmp_path):
    """A "killed" patch names no output file: the row reads the one the
    task's starting tool result stated."""
    path = _agent_transcript(tmp_path)
    br, state, sent = _bridge()
    register_bg_task(state, "a1", "local_agent", "Banner upscale")
    state.background_tasks["a1"]["output_path"] = path

    asyncio.run(br._route(SystemMessage(subtype="task_updated", data={
        "task_id": "a1", "patch": {"status": "killed"}})))

    assert [m["output"] for m in _completions(sent)] == [REPLY]


def test_a_named_file_that_is_gone_falls_back_to_the_stated_one(tmp_path):
    path = _agent_transcript(tmp_path)
    br, state, sent = _bridge()
    register_bg_task(state, "a1", "local_agent", "Banner upscale")
    state.background_tasks["a1"]["output_path"] = path

    asyncio.run(br._route(SystemMessage(subtype="task_updated", data={
        "task_id": "a1", "patch": {"status": "completed"},
        "output_file": str(tmp_path / "gone.output")})))

    assert [m["output"] for m in _completions(sent)] == [REPLY]


def test_an_agent_that_ends_before_any_probe_shows_its_reply(tmp_path):
    """As 2.1.321 sends it: the task_updated that ends an agent names no
    output file, and the notification that does is its duplicate.  The
    agent's launch result names the file ("output_file: ..."), which the row
    keeps from then -- it used to wait for the stall probe to find it, and
    an agent done before the first probe showed no reply."""
    from claude_agent_sdk import (AssistantMessage, ToolResultBlock,
                                  ToolUseBlock, UserMessage)
    from claude_agent_sdk.types import TaskStartedMessage
    from cli_stream import cli, init, send

    tasks = tmp_path / "s" / "tasks"
    tasks.mkdir(parents=True)
    path = str(tasks / "a1.output")
    os.replace(_agent_transcript(tmp_path), path)    # where the CLI writes it
    launched = ("Async agent launched successfully. (This tool result is "
                "internal metadata.)\nagentId: a1 (internal ID)\nThe agent is "
                "working in the background.\noutput_file: " + path + "\nDo NOT "
                "Read or tail this file via the shell tool.")
    br, state, sent = _bridge()
    asyncio.run(send(
        br, cli("running"), init(),
        AssistantMessage(content=[ToolUseBlock("toolu_a", "Agent", {
            "description": "Banner upscale", "prompt": "p",
            "run_in_background": True})], model="m"),
        TaskStartedMessage(subtype="task_started", data={}, task_id="a1",
                           description="Banner upscale", uuid="u",
                           session_id="s", tool_use_id="toolu_a",
                           task_type="local_agent"),
        UserMessage(content=[ToolResultBlock("toolu_a", [
            {"type": "text", "text": launched}], None)]),
        SystemMessage(subtype="task_updated", data={
            "task_id": "a1", "patch": {"status": "completed"}}),
        _notified("a1", path),
    ))

    assert [m["output"] for m in _completions(sent)] == [REPLY]


def _notified(task_id: str, path, summary: str = "finished"):
    return TaskNotificationMessage(
        subtype="task_notification", data={}, task_id=task_id,
        status="completed", output_file=str(path), summary=summary, uuid="u",
        session_id="s")


def test_the_file_is_read_off_the_event_loop_and_only_once(tmp_path, monkeypatch):
    """The completion comes twice, as a task_updated patch and then as a
    task_notification.  The second is a duplicate, and reading its file (as
    the handler used to, on the loop, before finding that out) is waste."""
    path = _agent_transcript(tmp_path)
    reads: list[bool] = []

    def spy(p, **kw):
        reads.append(threading.current_thread() is threading.main_thread())
        return read_task_output(p, **kw)

    monkeypatch.setattr(sdk_bridge, "read_task_output", spy)
    br, state, sent = _bridge()
    register_bg_task(state, "a1", "local_agent", "Banner upscale")

    async def go():
        await br._route(SystemMessage(subtype="task_updated", data={
            "task_id": "a1", "patch": {"status": "completed"},
            "output_file": path}))
        await br._route(_notified("a1", path))

    asyncio.run(go())
    assert len(_completions(sent)) == 1
    assert reads == [False], "read on the event loop, or read for the duplicate"


def test_a_task_never_seen_to_start_is_shown_once(tmp_path):
    """Its completion comes twice too.  Nothing recorded it, so the second
    was drawn as a second row, its file read again."""
    path = _agent_transcript(tmp_path)
    br, _state, sent = _bridge()

    async def go():
        await br._route(SystemMessage(subtype="task_updated", data={
            "task_id": "a9", "patch": {"status": "completed"},
            "output_file": path}))
        await br._route(_notified("a9", path))

    asyncio.run(go())
    assert [m["output"] for m in _completions(sent)] == [REPLY]


def test_an_output_that_cannot_be_read_costs_only_the_output(tmp_path, monkeypatch):
    """The completion is booked before the file is read: a read that fails
    must not lose the row, nor the wakeup of a session waiting on it."""
    def broken(p, **kw):
        raise ValueError("embedded null character in path")

    monkeypatch.setattr(sdk_bridge, "read_task_output", broken)
    br, state, sent = _bridge()
    register_bg_task(state, "b1", "local_bash", "build")

    asyncio.run(br._route(_notified("b1", tmp_path / "b1.output")))

    assert [m["output"] for m in _completions(sent)] == [None]
    assert br.event_queue.get_nowait() == ("wakeup", "bg-all-done")


def test_a_shell_task_that_prints_a_transcript_shows_what_it_printed(tmp_path):
    """Its type says what its file is: `cat agent.jsonl` is not an agent."""
    path = _transcript(tmp_path, [
        _rec("assistant", [{"type": "text", "text": "From the file."}], "m1")])
    br, state, sent = _bridge()
    register_bg_task(state, "b1", "local_bash", "cat agent.jsonl")

    asyncio.run(br._route(_notified("b1", path)))

    out = _completions(sent)[0]["output"]
    assert out.startswith('{"parentUuid"') and "From the file." in out


def test_a_shell_tasks_long_output_is_cut_to_its_end(tmp_path):
    lines = [f"step {i}: ok" for i in range(200_000)]
    path = tmp_path / "b1.output"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="")
    br, state, sent = _bridge()
    register_bg_task(state, "b1", "local_bash", "build")

    asyncio.run(br._route(_notified("b1", path, "exit 0")))

    done = _completions(sent)[0]
    # Too long to send: kept for the row's block, which reads it when opened.
    assert done["output_kept"] > RESULT_SENT_CHARS
    text_store.flush()
    page = state.text_store.read_now(text_store.TASK_OUTPUTS, done["key"] + ".output", -1, None)
    out = page["items"][0]["text"]
    assert not page["more"] and len(out) == done["output_kept"]
    assert len(out) <= TASK_OUTPUT_SHOWN_BYTES
    assert out.endswith("step 199999: ok\n")
    assert out.startswith("step "), "starts mid-line"
    assert "bytes are not shown" in done["output_note"]
    assert str(path) in done["output_note"]


# --------------------------------------------------------------------------
# read_task_output
# --------------------------------------------------------------------------

def test_a_cut_output_starts_at_a_whole_line(tmp_path):
    path = tmp_path / "p.output"
    path.write_bytes(b"=" * (TASK_OUTPUT_SHOWN_BYTES + 5000) + b"\n100%\ndone\n")
    text, note = read_task_output(str(path))
    assert text == "100%\ndone\n"
    assert note.startswith(f"The first {TASK_OUTPUT_SHOWN_BYTES + 5001:,} bytes")


def test_progress_output_is_cut_at_its_carriage_returns(tmp_path):
    """pip, curl and ffmpeg redraw one line with "\\r": no "\\n" to cut at."""
    path = tmp_path / "p.output"
    path.write_bytes(b"".join(b"\r%5d%%" % i for i in range(20_000)) + b"\rdone\n")
    text, _note = read_task_output(str(path))
    first = text.split("\n", 1)[0]
    assert len(first) == 6 and first.strip().rstrip("%").isdigit(), repr(first)
    assert text.endswith("\ndone\n")


def test_an_output_cut_with_no_line_break_starts_at_a_whole_character(tmp_path):
    path = tmp_path / "p.output"
    # Two bytes a character: with one byte after them, the last 64 KB start
    # in the middle of one.
    for last in (b"", b"!"):
        path.write_bytes("é".encode() * TASK_OUTPUT_SHOWN_BYTES + last)
        text, _note = read_task_output(str(path))
        assert set(text.rstrip("!")) == {"é"}, repr(text[:3])


def test_a_short_output_is_shown_whole(tmp_path):
    path = tmp_path / "b.output"
    path.write_bytes("ok ✓\r\nsecond line\n50%\r100%\n".encode())
    assert read_task_output(str(path)) == ("ok ✓\nsecond line\n50%\n100%\n", None)


def test_no_file_is_nothing_to_show(tmp_path):
    assert read_task_output(None) == (None, None)
    assert read_task_output(str(tmp_path / "missing.output")) == (None, None)


def test_the_reply_is_the_last_message_with_words(tmp_path):
    """A tool call after the last words (an agent stopped mid-step) is
    passed over; an earlier message's text is not joined to the reply."""
    path = _transcript(tmp_path, [
        _rec("assistant", [{"type": "text", "text": "Starting."}], "m1"),
        _rec("user", [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]),
        _rec("assistant", [{"type": "text", "text": "First half."}], "m2"),
        _rec("assistant", [{"type": "text", "text": "Second half."}], "m2"),
        _rec("assistant", [{"type": "tool_use", "id": "t2", "name": "Bash",
                            "input": {"command": "ls"}}], "m2"),
    ])
    assert read_task_output(path) == ("First half.\n\nSecond half.", None)


def test_a_record_of_the_clis_inside_the_reply_does_not_cut_it(tmp_path):
    path = _transcript(tmp_path, [
        _rec("user", "Go."),
        _rec("assistant", [{"type": "text", "text": "First half."}], "m2"),
        {"type": "progress", "isSidechain": True, "data": {"step": 3}},
        _rec("assistant", [{"type": "text", "text": "Second half."}], "m2"),
    ])
    assert read_task_output(path) == ("First half.\n\nSecond half.", None)


def test_the_message_before_the_reply_is_not_part_of_it(tmp_path):
    path = _transcript(tmp_path, [
        _rec("assistant", [{"type": "text", "text": "Earlier."}], "m1"),
        _rec("assistant", [{"type": "text", "text": "The reply."}], "m2"),
    ])
    assert read_task_output(path) == ("The reply.", None)


def test_a_transcript_with_no_reply_shows_nothing_of_itself(tmp_path):
    path = _transcript(tmp_path, [_rec("user", "Go."), _screenshot(0.1)])
    assert read_task_output(path) == (None, None)


def test_a_very_long_reply_is_cut(tmp_path):
    long = "word " * 40_000
    path = _transcript(tmp_path, [_rec("assistant", [{"type": "text", "text": long}], "m")])
    text, note = read_task_output(path)
    assert text.startswith("word word") and len(text) == TASK_OUTPUT_SHOWN_BYTES
    assert note.endswith(f"they are in {path}.")


def test_json_that_is_not_a_transcript_is_shown_as_output(tmp_path):
    """A shell task printing JSON lines is a shell task."""
    text = '{"type": "assistant", "message": {"content": "no"}}\n'
    path = tmp_path / "j.output"
    path.write_text(text, encoding="utf-8", newline="")
    assert read_task_output(str(path)) == (text, None)
