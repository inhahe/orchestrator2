"""A tool's result, or a finished task's output, too long to send with the
line that shows it is kept on the hub, and read when its block is opened.

Three tabs on one session ran out of memory on 2026-12-16 (resolved-issues.md,
"Tabs on one session ran out of memory"): a tab kept every result it was
sent, whole, in a collapsed block, opened or not.  Now a result of at most
``RESULT_SENT_CHARS`` goes whole, and a longer one is kept -- a live one in
the session's text store, as a document (``text_store.put``), one from the
history where it already is, in the transcript, by the offset of its record
-- and a tab reads it a page at a time on opening its block
(``POST /api/text/page``, kinds ``result`` and ``output``).  What a page from
before this is sent in its place says to reload.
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
from state import State, humanize_size                 # noqa: E402
from test_background_agent_stream import (             # noqa: E402
    AGENT_TU, _bridge, _launch, _send, _cli, _init, _result,
)
from tool_manager import (                             # noqa: E402
    RESULT_SENT_CHARS, TASK_HEADLINE_CHARS, format_tool_result_msg, task_end_texts,
)

RESULT = text_store.TOOL_RESULTS
OUTPUT = text_store.TASK_OUTPUTS
PAGE = text_store.PAGE_CHARS
# Three and a half pages, of lines with a non-ASCII character in each.
LONG = "".join(f"line {i}: é " + "x" * 60 + "\n" for i in range(PAGE * 7 // 2 // 70))


def _read(page_of, after=-1):
    """Every page *page_of(after, cursor)* gives, from *after* on, as a list
    of (text, rest, more)."""
    got, cursor = [], None
    while True:
        page = page_of(after, cursor)
        if not page["items"]:
            return got
        item = page["items"][0]
        got.append((item["text"], page["rest"], page["more"]))
        if not page["more"]:
            return got
        after, cursor = item["n"], page["cursor"]


def _whole(st: State, kind: str, key: str) -> str:
    text_store.flush()
    return "".join(t for t, _r, _m in _read(
        lambda after, cursor: st.text_store.read_now(kind, key, after, cursor)))


# --- what a tab is sent of a result -------------------------------------------------

def test_a_short_result_is_sent_whole_and_kept_nowhere():
    st = State()
    text = "y" * RESULT_SENT_CHARS

    msg = format_tool_result_msg(st, "tu1", 1, "Bash", text, False)

    assert msg["content"] == text and "kept" not in msg
    assert st.text_store is None


def test_a_long_result_is_kept_and_its_line_says_how_long():
    st = State()
    text = "y" * (RESULT_SENT_CHARS + 1)

    msg = format_tool_result_msg(st, "tu1", 1, "Read", text, True)

    assert msg["kept"] == len(text)
    assert text not in msg["content"] and "reload" in msg["content"], msg["content"]
    assert msg["size_hint"] == humanize_size(text)
    assert msg["is_error"] is True and msg["status"] == "error"
    assert _whole(st, RESULT, "tu1") == text


# --- a document, read a page at a time ----------------------------------------------

def test_a_document_is_read_from_its_start_a_page_at_a_time(tmp_path):
    store = text_store.TextStore(tmp_path / "s")
    store.put_now(RESULT, "tu1", LONG)

    pages = _read(lambda after, cursor: store.read_now(RESULT, "tu1", after, cursor))

    assert "".join(t for t, _r, _m in pages) == LONG
    assert len(pages) == 4 and all(len(t) == PAGE for t, _r, _m in pages[:3])
    shown = 0
    for text, rest, more in pages:
        shown += len(text)
        assert rest == len(LONG) - shown and more == (rest > 0)


def test_from_its_cursor_a_page_reads_on_from_there(tmp_path, monkeypatch):
    store = text_store.TextStore(tmp_path / "s")
    store.put_now(RESULT, "tu1", LONG)
    first = store.read_now(RESULT, "tu1", -1, None)
    seen = []
    real = text_store._parsed

    def parsed(raw):
        seen.append(raw)
        return real(raw)
    monkeypatch.setattr(text_store, "_parsed", parsed)

    second = store.read_now(RESULT, "tu1", 0, first["cursor"])

    assert second["items"][0]["n"] == 1
    assert len(seen) == 1, "the page before was read again"


def test_from_a_cursor_in_the_middle_of_a_line_it_reads_on_from_the_next(tmp_path):
    store = text_store.TextStore(tmp_path / "s")
    store.put_now(RESULT, "tu1", LONG)

    page = store.read_now(RESULT, "tu1", 0, 7)

    assert page["items"][0]["n"] == 1
    assert page["items"][0]["text"] == LONG[PAGE:2 * PAGE]


def test_keeping_it_again_replaces_it(tmp_path):
    store = text_store.TextStore(tmp_path / "s")
    store.put_now(RESULT, "tu1", LONG)
    store.put_now(RESULT, "tu1", "short now")

    pages = _read(lambda after, cursor: store.read_now(RESULT, "tu1", after, cursor))

    assert pages == [("short now", 0, False)]


def test_an_empty_one_is_one_empty_page_and_one_not_kept_is_none(tmp_path):
    store = text_store.TextStore(tmp_path / "s")
    store.put_now(OUTPUT, "k", "")

    assert store.read_now(OUTPUT, "k", -1, None)["items"] == [{"n": 0, "text": "", "rest": 0}]
    assert store.read_now(OUTPUT, "k", 0, None)["items"] == []
    assert store.read_now(OUTPUT, "never", -1, None) is None


def test_a_closed_store_keeps_none(tmp_path):
    store = text_store.TextStore(tmp_path / "s")
    store.closed = True

    store.put_now(RESULT, "tu1", LONG)

    assert not store.path(RESULT, "tu1").exists()


def test_one_read_from_elsewhere_comes_in_the_same_pages(tmp_path):
    store = text_store.TextStore(tmp_path / "s")
    store.put_now(RESULT, "tu1", LONG)

    kept = _read(lambda after, cursor: store.read_now(RESULT, "tu1", after, cursor))
    read = _read(lambda after, _cursor: text_store.page_of(LONG, after))

    assert read == kept
    assert text_store.page_of(LONG, 3)["items"] == []


# Half of a surrogate pair: what the CLI leaves when it cuts an output in the
# middle of an emoji, and the transcript's JSON escape decodes to.
LONE = chr(0xD83D)


def test_a_document_with_a_lone_surrogate_is_kept_and_read(tmp_path):
    """Review: kept as it was, it could be neither written (UTF-8 has no
    such character) nor sent (the answer is UTF-8 too); a page shows U+FFFD
    in its place, as a browser shows one sent over the socket."""
    store = text_store.TextStore(tmp_path / "s")
    text = "x" * 2000 + LONE + "y"

    store.put_now(RESULT, "tu1", text)

    got = store.read_now(RESULT, "tu1", -1, None)["items"][0]["text"]
    assert got == "x" * 2000 + "\N{REPLACEMENT CHARACTER}y"
    page = text_store.page_of(text, -1)
    json.dumps(page, ensure_ascii=False).encode("utf-8")
    assert page["items"][0]["text"] == got


def test_so_does_an_agents_text(tmp_path):
    store = text_store.TextStore(tmp_path / "s")

    store.append_now(text_store.AGENT_TEXTS, "a", {"n": 1, "text": "cut" + LONE})

    page = store.page_now(text_store.AGENT_TEXTS, "a", None, None)
    assert page["items"][0]["text"] == "cut\N{REPLACEMENT CHARACTER}"


def test_a_store_keeps_its_newest_documents_within_its_bound(tmp_path, monkeypatch):
    """Review: every long result was kept for the State's whole life."""
    store = text_store.TextStore(tmp_path / "s")
    one = len(("".join(json.dumps(p, ensure_ascii=False) + "\n"
                       for p in text_store.pieces("z" * 5000))).encode())
    monkeypatch.setattr(text_store, "DOCUMENTS_KEPT_BYTES", one * 3)

    for key in ("a", "b", "c"):
        store.put_now(RESULT, key, "z" * 5000)
    store.put_now(RESULT, "a", "z" * 5000)          # kept again: the newest now
    store.put_now(OUTPUT, "d", "z" * 5000)

    kept = {k for k in ("a", "b", "c") if store.read_now(RESULT, k, -1, None)}
    assert kept == {"a", "c"}, kept
    assert store.read_now(OUTPUT, "d", -1, None)
    assert store.documents.bytes == one * 3
    store.drop_now(RESULT, "c")
    assert store.documents.bytes == one * 2


def test_one_document_past_the_bound_is_still_kept(tmp_path, monkeypatch):
    store = text_store.TextStore(tmp_path / "s")
    monkeypatch.setattr(text_store, "DOCUMENTS_KEPT_BYTES", 100)

    store.put_now(RESULT, "big", "z" * 5000)

    assert store.read_now(RESULT, "big", -1, None)


# --- through the bridge -------------------------------------------------------------

def _tool_turn(tool_use_id: str, text: str, parent: str | None = None) -> list:
    """A turn of the CLI's own in which a tool runs and says *text*; a
    foreground agent's, under the tool use *parent*."""
    return [
        AssistantMessage(content=[ToolUseBlock(tool_use_id, "Read", {"file_path": "x"})],
                         model="m", parent_tool_use_id=parent),
        UserMessage(content=[ToolResultBlock(tool_use_id, text, None)],
                    parent_tool_use_id=parent),
    ]


@pytest.mark.parametrize("parent", [None, AGENT_TU], ids=["the session's", "an agent's"])
def test_a_long_result_the_cli_sends_is_kept_for_its_block(parent):
    br, st, sent = _bridge()
    first = [_launch(background=False)] if parent else []

    asyncio.run(_send(br, _cli("running"), _init(), *first,
                      *_tool_turn("tu-read", LONG, parent), _result(), _cli("idle")))

    msg = next(m for m in sent if m.get("type") == "tool_result"
               and m["tool_use_id"] == "tu-read")
    assert msg["kept"] == len(LONG.rstrip()) and LONG[:50] not in msg["content"]
    assert _whole(st, RESULT, "tu-read") == LONG.rstrip()


# --- a finished task's output -------------------------------------------------------

def test_a_tasks_short_output_and_summary_go_whole():
    st = State()

    got = task_end_texts(st, "make", "Background command done", "built\n")

    assert got == {"headline": "Background command done", "summary": "Background command done",
                   "output": "built\n"}
    assert st.text_store is None


def test_a_tasks_long_output_and_summary_are_kept_under_one_key():
    st = State()
    summary = "s" * (RESULT_SENT_CHARS + 5)

    got = task_end_texts(st, "make", summary, LONG)

    assert got["output_kept"] == len(LONG) and got["summary_kept"] == len(summary)
    assert "reload" in got["output"] and "reload" in got["summary"]
    assert _whole(st, OUTPUT, got["key"] + ".output") == LONG
    assert _whole(st, OUTPUT, got["key"] + ".summary") == summary


def test_each_ending_has_its_own_key():
    st = State()

    keys = {task_end_texts(st, None, None, LONG)["key"] for _ in range(3)}

    assert len(keys) == 3


def test_its_headline_is_the_summary_else_the_outputs_start_run_together():
    st = State()

    assert task_end_texts(st, None, None, "  first\n\n  second  ")["headline"] == "first second"
    assert task_end_texts(st, None, "the summary", "out")["headline"] == "the summary"
    long = task_end_texts(st, None, None, "w " * 400)["headline"]
    assert len(long) == TASK_HEADLINE_CHARS + 1 and long.endswith("…"), long


def test_what_only_repeats_the_command_is_not_said():
    st = State()

    got = task_end_texts(st, "npm test", "npm test", "npm test")

    assert got == {"headline": "", "summary": None, "output": None}


# --- the history --------------------------------------------------------------------

def _transcript(tmp_path: Path, results: dict[str, str]) -> Path:
    """A transcript: a prompt, then each tool use and its result."""
    path = tmp_path / "s.jsonl"
    recs = [{"type": "user", "message": {"role": "user", "content": "go"}}]
    for tu, text in results.items():
        recs.append({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": tu, "name": "Read", "input": {"file_path": "x"}}]}})
        recs.append({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "other", "content": "a sibling"},
            {"type": "tool_result", "tool_use_id": tu, "content": [
                {"type": "text", "text": text},
                {"type": "image", "source": {"type": "base64", "data": "QUJD" * 100}}]}]}})
    path.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    return path


def _at(messages: list[dict], tool_use_id: str) -> int:
    """Where the history says the result of *tool_use_id* is."""
    return next(m["at"] for m in messages
                if m["type"] == "tool_result" and m["tool_use_id"] == tool_use_id)


def test_the_history_sends_a_long_result_as_kept_with_where_it_is(tmp_path):
    path = _transcript(tmp_path, {"short": "ok", "long": LONG})

    _n, messages, _o, _t = session.render_session_history(path)

    results = {m["tool_use_id"]: m for m in messages
               if m["type"] == "tool_result" and m["tool_use_id"] != "other"}
    assert results["short"]["content"] == "ok" and "at" not in results["short"]
    long = results["long"]
    assert long["kept"] == len(LONG.strip()) and LONG[:50] not in long["content"]
    assert long["size_hint"] == humanize_size(LONG.strip())
    assert session.tool_result_text(path, long["at"], "long") == LONG.strip()


def test_a_result_is_read_back_from_its_record_alone(tmp_path):
    path = _transcript(tmp_path, {"long": LONG})
    _n, messages, _o, _t = session.render_session_history(path)
    at = _at(messages, "long")

    assert session.tool_result_text(path, at, "never") is None
    assert session.tool_result_text(path, at + 1, "long") is None, "read from mid-line"
    assert session.tool_result_text(path, 0, "long") is None, "another record"
    assert session.tool_result_text(tmp_path / "gone.jsonl", at, "long") is None


def test_where_it_is_is_right_in_a_transcript_read_from_its_tail(tmp_path, monkeypatch):
    """Past 2 MB the history reads only the transcript's end, from a byte
    in the middle of a line: its offsets still count from the file's start."""
    monkeypatch.setattr(session, "MAX_TAIL_BYTES", 512 * 1024)
    path = _transcript(tmp_path, {"long": LONG})
    tail = path.read_bytes()
    filler = (json.dumps({"type": "user", "message": {"role": "user",
                                                      "content": "f" * 4000}}) + "\n")
    path.write_bytes(filler.encode() * 600 + tail)
    assert path.stat().st_size > 2 * 1024 * 1024

    _n, messages, _o, _t = session.render_session_history(path)

    assert any(m["type"] == "system" and "older messages" in m["content"] for m in messages), \
        "the whole file was read"
    assert session.tool_result_text(path, _at(messages, "long"), "long") == LONG.strip()


def test_the_export_reads_a_result_as_the_history_does(tmp_path):
    """Review: /export had its own copy of reading a result and a line."""
    path = _transcript(tmp_path, {"long": "  the result  "})
    path.write_bytes(path.read_bytes() + b"not json\n")

    md = session.render_session_markdown(path)

    assert "**Result:**\n\n```\nthe result\n```" in md
    assert "QUJD" not in md, "an image's data was exported"


def test_where_each_is_stays_with_the_hub_not_the_tab(tmp_path, monkeypatch):
    path = _transcript(tmp_path, {"short": "ok", "long": LONG})
    sent = []

    async def send_to(_ws, msg):
        sent.append(msg)
    monkeypatch.setattr(server, "send_to", send_to)
    st = State()

    asyncio.run(server._send_session_history(object(), st, path))

    drawn = [m for msg in sent if msg["type"] in ("history", "history_prepend")
             for m in msg["messages"]]
    assert not [m for m in drawn if "at" in m], "the offset went to the tab"
    assert list(st.history_results) == ["long"]
    assert st.history_results["long"][0] == str(path)


# --- the route ----------------------------------------------------------------------

def _hub(monkeypatch) -> State:
    st = State()
    monkeypatch.setattr(server, "_resolve_queue_rt", lambda body: (None, st, None))
    return st


def _pages_from_the_route(kind: str, key: str) -> str:
    def page(after, cursor):
        body = {"kind": kind, "key": key, "after": after, "rid": "s1"}
        if cursor is not None:
            body["cursor"] = cursor
        got = asyncio.run(server.api_text_page(body))
        assert got["ok"], got
        return got
    return "".join(t for t, _r, _m in _read(page))


def test_a_tab_reads_a_live_result_from_the_store(monkeypatch):
    st = _hub(monkeypatch)
    format_tool_result_msg(st, "tu1", 1, "Read", LONG, False)
    text_store.flush()

    assert _pages_from_the_route(RESULT, "tu1") == LONG


def test_one_asked_for_without_after_comes_from_its_start(monkeypatch):
    st = _hub(monkeypatch)
    format_tool_result_msg(st, "tu1", 1, "Read", LONG, False)
    text_store.flush()

    got = asyncio.run(server.api_text_page({"kind": RESULT, "key": "tu1"}))

    assert got["ok"] and got["items"][0]["n"] == 0 and got["items"][0]["text"] == LONG[:PAGE]


def test_a_tab_reads_one_from_the_history_from_the_transcript(monkeypatch, tmp_path):
    st = _hub(monkeypatch)
    path = _transcript(tmp_path, {"long": LONG})
    _n, messages, _o, _t = session.render_session_history(path)
    st.history_results["long"] = (str(path), _at(messages, "long"))

    assert _pages_from_the_route(RESULT, "long") == LONG.strip()


def test_the_store_comes_first(monkeypatch, tmp_path):
    """The same result, live and since drawn from the history: either says
    the same, and the store's costs no parse of a transcript's record."""
    st = _hub(monkeypatch)
    format_tool_result_msg(st, "tu1", 1, "Read", "kept " * 300, False)
    st.history_results["tu1"] = (str(tmp_path / "gone.jsonl"), 0)
    text_store.flush()

    assert _pages_from_the_route(RESULT, "tu1") == "kept " * 300


def test_a_tab_reads_a_tasks_kept_output(monkeypatch):
    st = _hub(monkeypatch)
    got = task_end_texts(st, None, None, LONG)
    text_store.flush()

    assert _pages_from_the_route(OUTPUT, got["key"] + ".output") == LONG


@pytest.mark.parametrize("kind,key", [(RESULT, "never"), (OUTPUT, "bg-never.output")])
def test_what_is_kept_nowhere_says_so(monkeypatch, kind, key):
    _hub(monkeypatch)

    got = asyncio.run(server.api_text_page({"kind": kind, "key": key}))

    assert got == {"ok": False, "error": "not kept"}


def test_a_document_is_not_given_whole(monkeypatch):
    st = _hub(monkeypatch)
    format_tool_result_msg(st, "tu1", 1, "Read", LONG, False)
    text_store.flush()

    got = asyncio.run(server.api_text_whole({"kind": RESULT, "key": "tu1", "n": 0}))

    assert not got["ok"]
