"""A tool call's long input fields are kept on the hub, and read when its
block is opened.

The page drew every tool block's detail as the block came -- an Edit's diff,
a Write's whole content, a long command -- so a session's inputs were most of
its DOM.  Now the page draws a detail only when it is opened, from what it
was sent; and a field of an input longer than ``INPUT_SENT_CHARS`` is not
sent: it goes as the words for a page from before this, named in
``input_kept`` with its length, and is kept -- a live one in the session's
text store (kind ``input``, one document: a JSON object of the kept fields),
one from the history where it already is, in the transcript, by the offset
of its record -- for the tab to read on opening the block
(``POST /api/text/page``).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                          # noqa: E402
import session                                         # noqa: E402
import text_store                                      # noqa: E402
from claude_agent_sdk import AssistantMessage, ToolResultBlock, ToolUseBlock, UserMessage  # noqa: E402
from state import State                                # noqa: E402
from test_background_agent_stream import (             # noqa: E402
    AGENT_TU, _bridge, _launch, _send, _cli, _init, _result,
)
from test_kept_results import _read, _whole            # noqa: E402
from tool_manager import (                             # noqa: E402
    INPUT_SENT_CHARS, format_tool_header, format_tool_use_msg, kept_input, sent_input,
)

INPUT = text_store.TOOL_INPUTS
NEW = "".join(f"line {i}: é " + "y" * 60 + "\n" for i in range(3000))   # ~3 pages
OLD = "small\n"


def _edit(new: str = NEW) -> dict:
    return {"file_path": "a.py", "old_string": OLD, "new_string": new, "replace_all": False}


# --- what a tab is sent of an input --------------------------------------------------

def test_a_short_input_is_sent_whole_and_kept_nowhere():
    st = State()
    inp = _edit("z" * INPUT_SENT_CHARS)

    msg = format_tool_use_msg(st, "Edit", inp, "tu1", 1)

    assert msg["input"] == inp and "input_kept" not in msg
    assert st.text_store is None


def test_a_long_field_is_kept_and_named_with_its_length():
    st = State()

    msg = format_tool_use_msg(st, "Edit", _edit(), "tu1", 1)

    assert msg["input_kept"] == {"new_string": len(NEW)}
    assert msg["input"]["old_string"] == OLD and msg["input"]["file_path"] == "a.py"
    assert NEW[:40] not in msg["input"]["new_string"] and "reload" in msg["input"]["new_string"]
    assert json.loads(_whole(st, INPUT, "tu1")) == {"new_string": NEW}


def test_its_header_is_drawn_from_all_of_it():
    """The page draws the header without the kept field: the hub's header says
    what it would have (a Write's lines, a command's size)."""
    st = State()
    command = "cat <<'EOF'\n" + "echo hi\n" * 400 + "EOF\n"

    msg = format_tool_use_msg(st, "Bash", {"command": command, "description": "d"}, "tu1", 1)

    assert msg["input_kept"] == {"command": len(command)}
    h = msg["header"]
    # Lines as the page counts a command it has (chat.js _bashSummary).
    assert h["command_chars"] == len(command) and h["command_lines"] == 403
    assert h["command_preview"] == "cat <<'EOF'"


def test_a_field_that_is_no_string_is_measured_by_its_json():
    todos = [{"content": "t" * 60, "status": "pending", "activeForm": "x"}] * 20
    sent, kept = sent_input("TodoWrite", {"todos": todos})

    assert kept == {"todos": len(json.dumps(todos, ensure_ascii=False))}
    assert json.loads(kept_input({"todos": todos}, kept)) == {"todos": todos}
    assert isinstance(sent["todos"], str)


def test_a_question_is_always_sent_whole():
    """Drawn open at once, it is read at once."""
    questions = [{"question": "q" * 900, "options": [{"label": "l" * 300}]}]

    sent, kept = sent_input("AskUserQuestion", {"questions": questions})

    assert kept == {} and sent == {"questions": questions}


def test_an_input_that_is_no_dict_goes_as_it_is():
    assert sent_input("Odd", ["a"]) == (["a"], {})


# --- through the bridge -------------------------------------------------------------

def _edit_turn(tool_use_id: str, parent: str | None = None) -> list:
    return [
        AssistantMessage(content=[ToolUseBlock(tool_use_id, "Edit", _edit())],
                         model="m", parent_tool_use_id=parent),
        UserMessage(content=[ToolResultBlock(tool_use_id, "updated", None)],
                    parent_tool_use_id=parent),
    ]


@pytest.mark.parametrize("parent", [None, AGENT_TU], ids=["the session's", "an agent's"])
def test_a_long_input_the_cli_sends_is_kept_for_its_block(parent):
    br, st, sent = _bridge()
    first = [_launch(background=False)] if parent else []

    asyncio.run(_send(br, _cli("running"), _init(), *first,
                      *_edit_turn("tu-edit", parent), _result(), _cli("idle")))

    msg = next(m for m in sent if m.get("type") == "tool_use"
               and m["tool_use_id"] == "tu-edit")
    assert msg["input_kept"] == {"new_string": len(NEW)} and NEW[:40] not in json.dumps(msg)
    assert json.loads(_whole(st, INPUT, "tu-edit")) == {"new_string": NEW}
    # The hub keeps the whole input for itself, as before.
    assert st.tool_history[-1]["input"]["new_string"] == NEW


def test_so_is_one_in_a_turn_the_session_was_prompted_for():
    """The turn a prompt starts reads the CLI's messages in run_turn, not
    between turns."""
    br, st, sent = _bridge()

    class Client:
        async def query(self, prompt):
            for m in (*_edit_turn("tu-edit"), _result()):
                br.turn_msg_queue.put_nowait(m)

        async def interrupt(self):  # pragma: no cover
            pass
    br.client = Client()

    asyncio.run(br.run_turn("go"))

    msg = next(m for m in sent if m.get("type") == "tool_use")
    assert msg["input_kept"] == {"new_string": len(NEW)}
    assert json.loads(_whole(st, INPUT, "tu-edit")) == {"new_string": NEW}


# --- the history --------------------------------------------------------------------

def _transcript(tmp_path: Path, inputs: dict[str, dict]) -> Path:
    """A transcript: a prompt, then each Edit and its result."""
    path = tmp_path / "s.jsonl"
    recs = [{"type": "user", "message": {"role": "user", "content": "go"}}]
    for tu, inp in inputs.items():
        recs.append({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "editing"},
            {"type": "tool_use", "id": "sibling", "name": "Read", "input": {"file_path": "x"}},
            {"type": "tool_use", "id": tu, "name": "Edit", "input": inp}]}})
        recs.append({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tu, "content": "updated"}]}})
    path.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    return path


def _use(messages: list[dict], tool_use_id: str) -> dict:
    return next(m for m in messages if m["type"] == "tool_use" and m["tool_use_id"] == tool_use_id)


def test_the_history_sends_a_long_input_as_kept_with_where_it_is(tmp_path):
    path = _transcript(tmp_path, {"short": _edit("tiny"), "long": _edit()})

    _n, messages, _o, _t = session.render_session_history(path)

    short = _use(messages, "short")
    assert short["input"] == _edit("tiny") and "at" not in short and "input_kept" not in short
    long = _use(messages, "long")
    assert long["input_kept"] == {"new_string": len(NEW)} and NEW[:40] not in json.dumps(long)
    assert long["header"] == format_tool_header("Edit", _edit())
    assert json.loads(session.tool_input_text(path, long["at"], "long")) == {"new_string": NEW}


def test_an_input_is_read_back_from_its_record_alone(tmp_path):
    path = _transcript(tmp_path, {"long": _edit()})
    _n, messages, _o, _t = session.render_session_history(path)
    at = _use(messages, "long")["at"]

    assert session.tool_input_text(path, at, "sibling") is None, "a short sibling's"
    assert session.tool_input_text(path, at, "never") is None
    assert session.tool_input_text(path, at + 1, "long") is None, "read from mid-line"
    assert session.tool_input_text(tmp_path / "gone.jsonl", at, "long") is None


def test_where_each_is_stays_with_the_hub_not_the_tab(tmp_path, monkeypatch):
    path = _transcript(tmp_path, {"short": _edit("tiny"), "long": _edit()})
    sent = []

    async def send_to(_ws, msg):
        sent.append(msg)
    monkeypatch.setattr(server, "send_to", send_to)
    st = State()

    asyncio.run(server._send_session_history(object(), st, path))

    drawn = [m for msg in sent if msg["type"] in ("history", "history_prepend")
             for m in msg["messages"]]
    assert not [m for m in drawn if "at" in m], "the offset went to the tab"
    assert list(st.history_inputs) == ["long"] and st.history_inputs["long"][0] == str(path)
    assert not st.history_results, "an input was taken for a result"


# --- the route ----------------------------------------------------------------------

def _hub(monkeypatch) -> State:
    st = State()
    monkeypatch.setattr(server, "_resolve_queue_rt", lambda body: (None, st, None))
    return st


def _from_the_route(key: str) -> str:
    def page(after, cursor):
        body = {"kind": INPUT, "key": key, "after": after, "rid": "s1"}
        if cursor is not None:
            body["cursor"] = cursor
        got = asyncio.run(server.api_text_page(body))
        assert got["ok"], got
        return got
    return "".join(t for t, _r, _m in _read(page))


def test_a_tab_reads_a_live_input_from_the_store(monkeypatch):
    st = _hub(monkeypatch)
    format_tool_use_msg(st, "Edit", _edit(), "tu1", 1)
    text_store.flush()

    assert json.loads(_from_the_route("tu1")) == {"new_string": NEW}


def test_a_tab_reads_one_from_the_history_from_the_transcript(monkeypatch, tmp_path):
    st = _hub(monkeypatch)
    path = _transcript(tmp_path, {"long": _edit()})
    _n, messages, _o, _t = session.render_session_history(path)
    st.history_inputs["long"] = (str(path), _use(messages, "long")["at"])

    assert json.loads(_from_the_route("long")) == {"new_string": NEW}


def test_an_input_kept_nowhere_says_so(monkeypatch, tmp_path):
    st = _hub(monkeypatch)
    st.history_results["tu1"] = (str(tmp_path / "s.jsonl"), 0)   # a result's, not an input's

    got = asyncio.run(server.api_text_page({"kind": INPUT, "key": "tu1"}))

    assert got == {"ok": False, "error": "not kept"}
