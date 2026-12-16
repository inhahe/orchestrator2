"""Tool execution tracking, history, and structured output for the frontend.

Manages active_tools, background_tasks, tool_history, thinking_history in
State, and produces the structured dicts that the WebSocket broadcasts.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from bg_stall import stated_output_path
from state import State, fmt_duration, humanize_size

# How the Agent tool's result begins when it launched the agent into the
# background and returned at once, rather than running it to its end.
ASYNC_AGENT_LAUNCHED = "Async agent launched"


# ---------------------------------------------------------------------------
# Tool-use formatting for the frontend
# ---------------------------------------------------------------------------

def format_tool_header(name: str, inp: dict[str, Any]) -> dict[str, Any]:
    """Produce a structured header dict for a tool call.

    The frontend uses this to render the one-liner header in collapsed
    mode.  Every tool type gets a customised summary.
    """
    header: dict[str, Any] = {"name": name}

    if name == "Bash":
        cmd = inp.get("command", "")
        desc = inp.get("description", "")
        bg = bool(inp.get("run_in_background"))
        # First non-empty line as preview (up to 80 chars).
        lines = [ln for ln in (cmd or "").splitlines() if ln.strip()]
        preview = (lines[0][:80] + "…") if lines and len(lines[0]) > 80 else (lines[0] if lines else "")
        header.update(description=desc, command_preview=preview, is_background=bg)

    elif name == "Edit":
        path = inp.get("file_path", "?")
        old = inp.get("old_string", "") or ""
        new = inp.get("new_string", "") or ""
        removed = len(old.splitlines()) or (1 if old else 0)
        added = len(new.splitlines()) or (1 if new else 0)
        replace_all = bool(inp.get("replace_all"))
        header.update(
            file_path=path, lines_added=added, lines_removed=removed,
            replace_all=replace_all,
        )

    elif name == "Write":
        path = inp.get("file_path", "?")
        content = inp.get("content", "") or ""
        header.update(
            file_path=path,
            line_count=len(content.splitlines()),
            char_count=len(content),
        )

    elif name == "Read":
        path = inp.get("file_path", "?")
        header.update(
            file_path=path,
            offset=inp.get("offset"),
            limit=inp.get("limit"),
        )

    elif name == "Grep":
        header.update(
            pattern=inp.get("pattern", ""),
            path=inp.get("path", "."),
            output_mode=inp.get("output_mode"),
        )

    elif name == "Glob":
        header.update(
            pattern=inp.get("pattern", ""),
            path=inp.get("path", "."),
        )

    elif name == "Task":
        header.update(
            subagent_type=inp.get("subagent_type", "general-purpose"),
            description=(inp.get("description") or "")[:60],
        )

    elif name == "WebFetch":
        header.update(url=inp.get("url", "?"))

    elif name == "WebSearch":
        header.update(query=inp.get("query", "?"))

    elif name == "NotebookEdit":
        header.update(notebook_path=inp.get("notebook_path", "?"))

    elif name == "TodoWrite":
        header.update(todo_count=len(inp.get("todos", []) or []))

    elif name == "Agent":
        header.update(
            subagent_type=inp.get("subagent_type", "general-purpose"),
            description=(inp.get("description") or "")[:60],
        )

    return header


def format_tool_use_msg(
    name: str,
    inp: dict[str, Any],
    tool_use_id: str,
    seq: int,
    *,
    is_background: bool = False,
) -> dict[str, Any]:
    """Produce the full ``tool_use`` WebSocket message for a new tool call."""
    return {
        "type": "tool_use",
        "seq": seq,
        "tool_use_id": tool_use_id,
        "name": name,
        "input": inp,
        "status": "running",
        "is_background": is_background,
        "header": format_tool_header(name, inp),
    }


# What Claude is told when it calls AskUserQuestion, which the hub cannot run
# (SDKBridge._handle_tool_permission): the chat shows the questions from the
# tool call itself, and the user answers them as an ordinary prompt.
ASK_DENIAL_LEAD = "AskUserQuestion isn't supported in this interface"
ASK_DENIAL = (
    ASK_DENIAL_LEAD + ", so it was not run. Your questions have already been "
    "shown to the user in the chat. Do not repeat them — end your turn and "
    "wait for the user's plain-text reply, then continue with their answer."
)


def awaits_reply(text: str, is_error: bool) -> bool:
    """Whether a tool result is the hub's AskUserQuestion denial.

    *text* and *is_error* are the result as the CLI records it.  True means
    the question is asked and waits for the user's reply -- not a tool that
    failed -- and the chat draws it so (``awaiting_reply``, chat.js).  Known
    by its opening words, so a session from before a rewording still is.  The
    history has no tool name to hand, so the chat heeds it only on a
    question's block.
    """
    return bool(is_error) and (text or "").lstrip().startswith(ASK_DENIAL_LEAD)


def format_tool_result_msg(
    tool_use_id: str,
    seq: int | None,
    name: str,
    text: str,
    is_error: bool,
) -> dict[str, Any]:
    """Produce the ``tool_result`` WebSocket message for a completed tool."""
    return {
        "type": "tool_result",
        "seq": seq,
        "tool_use_id": tool_use_id,
        "name": name,
        "is_error": is_error,
        "content": text,
        "size_hint": humanize_size(text),
        "status": "error" if is_error else "complete",
        "awaiting_reply": awaits_reply(text, is_error),
    }


# ---------------------------------------------------------------------------
# Tool registration / completion
# ---------------------------------------------------------------------------

def register_tool_use(
    state: State,
    tool_use_id: str,
    name: str,
    inp: dict[str, Any],
    *,
    parent_id: str | None = None,
) -> int:
    """Record a new tool call in state.  Returns the assigned seq number."""
    seq = state.next_tool_seq
    state.next_tool_seq += 1
    started = time.monotonic()

    first_shown: float | None = None
    if state.panel_delay <= 0:
        first_shown = started

    state.active_tools[tool_use_id] = {
        "name": name,
        "input": inp,
        "started_at": started,
        "seq": seq,
        "parent_id": parent_id,
        "sub_trail": [] if name == "Task" else None,
        "current_sub_id": None,
        "first_shown_at": first_shown,
    }

    # Track non-Bash, non-sub-tool seqs for the /tasks panel.
    if name != "Bash" and not parent_id:
        state.current_turn_tool_seqs.append(seq)

    # If this is a sub-tool of an active Task, link it.
    if parent_id and parent_id in state.active_tools:
        parent = state.active_tools[parent_id]
        trail = parent.get("sub_trail")
        if trail is None:
            trail = []
            parent["sub_trail"] = trail
        trail.append({
            "name": name,
            "input": inp,
            "seq": seq,
            "tool_use_id": tool_use_id,
        })
        parent["current_sub_id"] = tool_use_id

    state.tool_history.append({
        "seq": seq,
        "tool_use_id": tool_use_id,
        "name": name,
        "input": inp,
        "started_at": started,
        "result_text": None,
        "is_error": None,
        "ended_at": None,
    })

    return seq


def note_stated_output(state: State, tool_use_id: str, result_text: str | None) -> None:
    """Record the output file a background shell task's starting result
    states (*result_text*, of tool use *tool_use_id*) on the task's row, once
    -- when task_started came first; otherwise the bridge reads it from the
    tool use's record when task_started comes."""
    stated = stated_output_path(result_text)
    if stated is None:
        return
    for bg in state.background_tasks.values():
        if (bg.get("tool_use_id") == tool_use_id
                and bg.get("output_path") is None):
            bg["output_path"] = stated


def complete_tool(
    state: State,
    tool_use_id: str,
    result_text: str,
    is_error: bool,
) -> tuple[int | None, str | None, dict[str, Any] | None]:
    """Mark a tool as completed.

    Returns ``(seq, tool_name, active_info)`` — the popped active entry.
    """
    active = state.active_tools.pop(tool_use_id, None)

    # Panel grace: keep completed tool visible with ✓ for a while.
    if (
        active
        and active.get("first_shown_at") is not None
        and not active.get("parent_id")
        and state.panel_grace > 0
    ):
        shown_for = time.monotonic() - active["first_shown_at"]
        if shown_for < state.panel_grace:
            grace_end = active["first_shown_at"] + state.panel_grace
            state.completed_panel_tools[tool_use_id] = {
                **active,
                "completed_at": time.monotonic(),
                "grace_end": grace_end,
                "is_error": is_error,
                "duration": time.monotonic() - active["started_at"],
            }

    # Clear parent Task's "currently running sub-tool" pointer.
    if active and active.get("parent_id"):
        parent = state.active_tools.get(active["parent_id"])
        if parent and parent.get("current_sub_id") == tool_use_id:
            parent["current_sub_id"] = None

    # If this was a Task or Agent tool result, clean up leaked bg entries --
    # unless the result only says the agent was launched into the background.
    # Then the row under this tool use is that agent's own, live until its
    # own completion arrives, and it must keep holding the session's gates.
    launched = (result_text or "").lstrip().startswith(ASYNC_AGENT_LAUNCHED)
    if active and active.get("name") in ("Task", "Agent") and not launched:
        leaked = [
            tid for tid, bg in state.background_tasks.items()
            if bg.get("tool_use_id") == tool_use_id
        ]
        for tid in leaked:
            state.background_tasks.pop(tid, None)

    note_stated_output(state, tool_use_id, result_text)

    seq = active.get("seq") if active else None
    tool_name = active.get("name") if active else None

    # Update history ring buffer.
    for h in reversed(state.tool_history):
        if h["tool_use_id"] == tool_use_id:
            h["result_text"] = result_text
            h["is_error"] = is_error
            h["ended_at"] = time.monotonic()
            break

    return seq, tool_name, active


# ---------------------------------------------------------------------------
# Background task registration / completion
# ---------------------------------------------------------------------------

def register_bg_task(
    state: State,
    task_id: str,
    task_type: str,
    name: str,
    *,
    tool_use_id: str | None = None,
) -> int:
    """Record a new background task.  Returns the assigned bg seq."""
    seq = state.next_bg_seq
    state.next_bg_seq += 1
    started = time.monotonic()

    first_shown: float | None = None
    if state.panel_delay <= 0:
        first_shown = started

    entry = {
        "seq": seq,
        "name": name,
        "task_type": task_type,
        "started_at": started,
        "tool_use_id": tool_use_id,
        "first_shown_at": first_shown,
        "ended_at": None,
        "status": None,
        "summary": None,
    }
    state.background_tasks[task_id] = entry
    state.current_turn_bg[task_id] = dict(entry)

    return seq


# Tasks no longer running kept in State.current_turn_bg, which tells a
# task's end from the duplicate that follows it a moment later: the newest
# this many.
BG_TASKS_ENDED_KEPT = 256


def _forget_old_ends(state: State) -> None:
    """Drop from ``state.current_turn_bg`` the tasks no longer running beyond
    the ``BG_TASKS_ENDED_KEPT`` that ended last, the earliest first.  A task
    is running while it is in ``state.background_tasks``: one taken out of it
    without an end -- every task a reconnect orphans, a launch's leftovers --
    has no ``ended_at``, and is no longer running all the same."""
    ended = [tid for tid in state.current_turn_bg
             if tid not in state.background_tasks]
    for tid in ended[:max(0, len(ended) - BG_TASKS_ENDED_KEPT)]:
        del state.current_turn_bg[tid]


def complete_bg_task(
    state: State,
    task_id: str,
    status: str,
    *,
    summary: str | None = None,
) -> dict[str, Any] | None:
    """Mark a background task as completed.

    Returns the task info dict if this is the first completion (not a
    duplicate), or ``None`` if already handled.
    """
    entry = state.background_tasks.get(task_id)
    if entry is None:
        # Check current_turn_bg for tasks that were already popped.
        entry = state.current_turn_bg.get(task_id)
        if entry is None:
            return None
        # Already completed — deduplicate.
        if entry.get("ended_at") is not None:
            return None

    now = time.monotonic()

    # Deduplicate.
    if entry.get("ended_at") is not None:
        return None

    entry["ended_at"] = now
    entry["status"] = status
    entry["summary"] = summary

    # Pop from running; optionally keep in grace.
    state.background_tasks.pop(task_id, None)
    # To the end, the newest: an agent that ended to wait on a job of its
    # own, and started again, keeps its id and its first place.
    state.current_turn_bg.pop(task_id, None)
    state.current_turn_bg[task_id] = entry
    _forget_old_ends(state)

    if (
        entry.get("first_shown_at") is not None
        and state.panel_grace > 0
    ):
        grace_end = entry["first_shown_at"] + state.panel_grace
        state.completed_panel_bg[task_id] = {
            **entry,
            "grace_end": grace_end,
            "duration": now - entry["started_at"],
        }

    return entry


# What a finished background task's row shows of its output file.  The file
# can be any size: a shell task's whole stdout, and for a background agent its
# whole transcript, screenshots and all, which grows each time the agent is
# resumed.  Every viewing tab is sent the row, and the hub compresses each copy
# on its event loop.  (Of an agent's reply, which is text already, as many
# characters.)
TASK_OUTPUT_SHOWN_BYTES = 64 * 1024
# How far from the end of an agent's transcript its last reply is looked for.
# The reply is normally its last record, but a tool result just before it can
# hold screenshots of a few MB each.
AGENT_REPLY_SCAN_BYTES = 8 * 1024 * 1024


def read_task_output(path: str | os.PathLike[str] | None, *,
                     transcript: bool | None = None,
                     ) -> tuple[str | None, str | None]:
    """What a finished background task's row shows of its output file:
    ``(text, note)``.

    *path* is the file the CLI wrote the task's output to.  *transcript*:
    whether it is a background agent's transcript, as the task's type says;
    None when the type is not known (a task this hub never saw start), and
    then the file's first record says.  Of a transcript, *text* is the
    agent's last reply, as the CLI reports it to the model; its records are
    never shown.  Of any other file, it is the end, from a whole line, at most
    ``TASK_OUTPUT_SHOWN_BYTES``.  *note* says what is left out and which file
    has all of it, or is None when nothing is.  ``(None, None)`` when there is
    no file, or no reply in a transcript's last ``AGENT_REPLY_SCAN_BYTES``.

    Blocking (it reads the file): run it in a thread.
    """
    if not path:
        return None, None
    try:
        with open(path, "rb") as f:
            if transcript is None:
                transcript = _is_transcript(f.read(4096))
            size = f.seek(0, os.SEEK_END)
            want = AGENT_REPLY_SCAN_BYTES if transcript else TASK_OUTPUT_SHOWN_BYTES
            f.seek(max(0, size - want))
            tail = f.read(want)
    except OSError:
        return None, None
    where = os.fspath(path)
    if transcript:
        reply = _last_reply(tail)
        if reply is None or len(reply) <= TASK_OUTPUT_SHOWN_BYTES:
            return reply, None
        more = len(reply) - TASK_OUTPUT_SHOWN_BYTES
        return (reply[:TASK_OUTPUT_SHOWN_BYTES],
                f"The last {more:,} characters of this reply are not shown; "
                f"they are in {where}.")
    left_out = size - len(tail)
    if left_out > 0:
        cut = _first_whole_line(tail)
        tail, left_out = tail[cut:], left_out + cut
    # Line ends read as text mode reads them, "\r\n" and a lone "\r" as "\n".
    text = tail.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if left_out <= 0:
        return text, None
    return text, (f"The first {left_out:,} bytes are not shown; all of the "
                  f"output is in {where}.")


def _first_whole_line(tail: bytes) -> int:
    """Where the first whole line of *tail*, a file's end read from wherever
    it fell, starts: past its first line break ("\\n", "\\r\\n" or "\\r",
    progress output's), or where there is none but at the end, past any
    UTF-8 continuation bytes the read began among."""
    breaks = [i for i in (tail.find(b"\n"), tail.find(b"\r")) if i >= 0]
    if breaks:
        cut = min(breaks) + 1
        if tail[cut - 1:cut + 1] == b"\r\n":
            cut += 1
        if cut < len(tail):
            return cut
    cut = 0
    while cut < min(3, len(tail)) and 0x80 <= tail[cut] < 0xC0:
        cut += 1
    return cut


def _is_transcript(head: bytes) -> bool:
    """Whether *head*, a file's first bytes, begins a Claude Code transcript:
    one JSON record per line, each carrying ``isSidechain``."""
    return head.startswith(b"{") and b'"isSidechain":' in head.split(b"\n", 1)[0]


def _last_reply(tail: bytes) -> str | None:
    """The text of the last assistant message in *tail*, the end of a
    transcript, or None.  A message's blocks can be records of their own
    (thinking, then text), so the text of every record of that message is
    joined, up to the user record or the other message before it; its first
    record may lie before *tail*, which then keeps what is in it."""
    found = False
    msg_id: Any = None
    texts: list[str] = []
    for raw in reversed(tail.split(b"\n")):
        msg = _assistant_message(raw)
        if msg is None:
            if found and b'"type":"user"' in raw:
                break           # the turn before the reply
            continue            # a tool result before any words, or a record of the CLI's
        if found and msg.get("id") != msg_id:
            break               # the message before the reply
        content = msg.get("content")
        blocks = content if isinstance(content, list) else [content]
        said = [b.get("text") if isinstance(b, dict) else b for b in blocks]
        said = [t.strip() for t in said if isinstance(t, str) and t.strip()]
        if not found:
            if not said:
                continue        # a tool call after its last words
            found, msg_id = True, msg.get("id")
        texts[:0] = said
    return "\n\n".join(texts) if found else None


def _assistant_message(raw: bytes) -> dict[str, Any] | None:
    """The message of *raw*, a transcript line, when it is the assistant's."""
    # Looked for before parsing: most lines are tool results, some of them
    # megabytes of screenshot.
    if b'"assistant"' not in raw:
        return None
    try:
        rec = json.loads(raw)
    except ValueError:
        return None             # the tail's first line, cut short
    if not isinstance(rec, dict) or rec.get("type") != "assistant":
        return None
    msg = rec.get("message")
    return msg if isinstance(msg, dict) else None


# ---------------------------------------------------------------------------
# What a background agent says, kept for its row (--bg-agent-messages)
# ---------------------------------------------------------------------------

# Each tab on the session is sent all of what is kept when it attaches, and
# one message per new text while it watches, so all of it is bounded.  One
# message is cut beyond BG_AGENT_TEXT_MAX_CHARS; an agent keeps its newest
# BG_AGENT_TEXTS_KEPT messages within BG_AGENT_TEXT_BYTES of UTF-8 text; and
# the BG_AGENTS_WITH_TEXTS agents heard from last are kept, the rest dropped.
BG_AGENT_TEXT_MAX_CHARS = 16_000
BG_AGENT_TEXTS_KEPT = 200
BG_AGENT_TEXT_BYTES = 64 * 1024
BG_AGENTS_WITH_TEXTS = 8


def _agent_record(texts: dict[str, dict[str, Any]], agent: str) -> dict[str, Any]:
    """The record of what *agent* said, made if there is none, and moved to
    the end of *texts*, the agents heard from last -- the first agents in it
    beyond ``BG_AGENTS_WITH_TEXTS`` are dropped."""
    rec = texts.pop(agent, None)
    if rec is None:
        # tools: its tool calls since its last text; bytes: the UTF-8 size of
        # the texts in items; dropped: how many of its texts went to keep it
        # within bounds.
        rec = {"items": [], "tools": 0, "bytes": 0, "dropped": 0}
    texts[agent] = rec
    while len(texts) > BG_AGENTS_WITH_TEXTS:
        del texts[next(iter(texts))]
    return rec


def note_agent_tool_use(state: State, agent: str) -> None:
    """Count a tool call of the background agent *agent* (the tool use that
    started it): its next text says how many came before it."""
    _agent_record(state.bg_agent_texts, agent)["tools"] += 1


def keep_agent_text(state: State, agent: str, text: str) -> dict[str, Any]:
    """Keep *text*, said by the background agent that tool use *agent*
    started, in ``state.bg_agent_texts``, and return what the tabs are sent
    of it: the agent; the text's number ``n``, which orders all the texts of
    the session's agents and is never given twice -- not when an agent's
    record is dropped and made again, nor after the option is turned off and
    on, so a tab never takes a new text for one it has; ``text`` itself, cut
    to ``BG_AGENT_TEXT_MAX_CHARS`` with ``cut`` the characters left out;
    ``tools``, the tool calls the agent made since its text before; and
    ``first``, the number of the oldest of its texts still kept, and
    ``dropped``, how many of its texts went to keep it within bounds -- a
    tab drops those too."""
    rec = _agent_record(state.bg_agent_texts, agent)
    state.bg_agent_text_seq += 1
    cut = max(0, len(text) - BG_AGENT_TEXT_MAX_CHARS)
    item = {"n": state.bg_agent_text_seq, "text": text[:BG_AGENT_TEXT_MAX_CHARS],
            "tools": rec["tools"], "cut": cut}
    rec["tools"] = 0
    rec["items"].append(item)
    rec["bytes"] += len(item["text"].encode("utf-8"))
    items = rec["items"]
    # The newest is always kept: it alone fits, being cut to a quarter of
    # the bytes at the most.
    while len(items) > 1 and (len(items) > BG_AGENT_TEXTS_KEPT
                              or rec["bytes"] > BG_AGENT_TEXT_BYTES):
        rec["bytes"] -= len(items.pop(0)["text"].encode("utf-8"))
        rec["dropped"] += 1
    return {"agent": agent, **item, "first": items[0]["n"],
            "dropped": rec["dropped"]}


def agent_texts_snapshot(texts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """All that *texts* keeps, as a tab is sent it when it attaches: for
    each agent that has said anything, its texts (``n``, ``text``, ``cut``,
    ``tools``, as ``keep_agent_text`` sends them), ``first``, the number of
    the oldest of them, and ``dropped``, how many went before it."""
    return {agent: {"items": [dict(i) for i in rec["items"]],
                    "first": rec["items"][0]["n"], "dropped": rec["dropped"]}
            for agent, rec in texts.items() if rec["items"]}


# ---------------------------------------------------------------------------
# Thinking block tracking
# ---------------------------------------------------------------------------

def register_thinking(
    state: State,
    content: str,
    encrypted: bool = False,
) -> int:
    """Record a thinking block.  Returns the assigned thinking seq.

    ``encrypted`` marks a block whose reasoning the model returned in encrypted
    form (a signature with no text — opus-4-8 / opus-5 and newer).  There's no
    content to show, but the block is still recorded so ``/show`` and the
    transcript reflect that the model reasoned.
    """
    seq = state.next_thinking_seq
    state.next_thinking_seq += 1
    state.thinking_history.append({
        "seq": seq,
        "content": content,
        "encrypted": encrypted,
        "timestamp": time.monotonic(),
    })
    return seq


# ---------------------------------------------------------------------------
# Query helpers (for /tools, /tasks, /bg, /show, /todos)
# ---------------------------------------------------------------------------

def get_active_tools_summary(state: State) -> dict[str, Any]:
    """Structured data for ``/tools`` command."""
    now = time.monotonic()
    tools = []
    for tu_id, info in state.active_tools.items():
        elapsed = now - info.get("started_at", now)
        tools.append({
            "tool_use_id": tu_id[:8],
            "seq": info.get("seq"),
            "name": info.get("name", "?"),
            "input": info.get("input", {}),
            "elapsed": fmt_duration(elapsed),
            "is_background": bool((info.get("input") or {}).get("run_in_background")),
        })

    bg_tasks = []
    for tid, info in state.background_tasks.items():
        elapsed = now - info.get("started_at", now)
        bg_tasks.append({
            "task_id": tid[:8],
            "seq": info.get("seq"),
            "task_type": info.get("task_type", "?"),
            "name": info.get("name") or "(unnamed)",
            "elapsed": fmt_duration(elapsed),
        })

    return {"active_tools": tools, "background_tasks": bg_tasks}


def get_tasks_summary(state: State) -> list[dict[str, Any]]:
    """Structured data for ``/tasks`` — non-Bash tools this turn."""
    by_seq = {h["seq"]: h for h in state.tool_history}
    now = time.monotonic()
    result = []
    for seq in state.current_turn_tool_seqs:
        h = by_seq.get(seq)
        if h is None:
            result.append({"seq": seq, "evicted": True})
            continue
        ended = h.get("ended_at")
        is_err = h.get("is_error")
        if ended is None:
            elapsed = now - h.get("started_at", now)
            status = "running"
            duration = fmt_duration(elapsed)
        elif is_err:
            status = "error"
            duration = fmt_duration(ended - h.get("started_at", ended))
        else:
            status = "complete"
            duration = fmt_duration(ended - h.get("started_at", ended))
        result.append({
            "seq": seq,
            "name": h.get("name", "?"),
            "input": h.get("input", {}),
            "status": status,
            "duration": duration,
            "is_error": is_err or False,
            "header": format_tool_header(h.get("name", "?"), h.get("input", {})),
        })
    return result


def get_bg_tasks_summary(state: State) -> list[dict[str, Any]]:
    """Structured data for ``/bg`` command."""
    now = time.monotonic()
    # Merge running tasks + completed-this-turn tasks.
    all_entries: dict[str, dict[str, Any]] = {}
    all_entries.update(state.current_turn_bg)
    all_entries.update(state.background_tasks)  # running overrides completed

    result = []
    for tid, info in sorted(all_entries.items(), key=lambda x: x[1].get("seq", 0)):
        ended = info.get("ended_at")
        if ended is not None:
            status = info.get("status", "completed")
            duration = fmt_duration(ended - info.get("started_at", ended))
        else:
            status = "running"
            duration = fmt_duration(now - info.get("started_at", now))
        result.append({
            "task_id": tid[:8],
            "task_id_full": tid,
            "seq": info.get("seq"),
            "name": info.get("name") or "(unnamed)",
            "task_type": info.get("task_type", "?"),
            "status": status,
            "duration": duration,
            "summary": info.get("summary"),
        })
    return result


def get_todos(state: State) -> list[dict[str, Any]]:
    """Structured data for ``/todos`` / ``/plan`` command."""
    if not state.current_todos:
        return []
    todos = []
    for t in state.current_todos:
        todos.append({
            "content": t.get("content", ""),
            "status": t.get("status", "pending"),
            "activeForm": t.get("activeForm"),
        })
    return todos


# ---------------------------------------------------------------------------
# /show detail — tool, bg, thinking lookups
# ---------------------------------------------------------------------------

def _parse_show_tokens(tokens: list[str]) -> tuple[list[tuple[str, int, int | None]], str | None]:
    """Parse ``/show`` arguments into ``[(letter, seq, tail), ...]``.

    Returns ``(entries, error_msg)``.  ``error_msg`` is ``None`` on success.
    """
    entries: list[tuple[str, int, int | None]] = []
    i = 0
    pending_tail: int | None = None
    while i < len(tokens):
        tok = tokens[i]
        # -tail K or legacy -K
        if tok == "-tail" and i + 1 < len(tokens):
            try:
                pending_tail = int(tokens[i + 1])
            except ValueError:
                return [], f"-tail must be followed by a number, got '{tokens[i + 1]}'"
            i += 2
            # Attach tail to last entry if present.
            if entries:
                letter, seq, _ = entries[-1]
                entries[-1] = (letter, seq, pending_tail)
                pending_tail = None
            continue
        if tok.startswith("-") and tok[1:].isdigit():
            pending_tail = int(tok[1:])
            if entries:
                letter, seq, _ = entries[-1]
                entries[-1] = (letter, seq, pending_tail)
                pending_tail = None
            i += 1
            continue
        # tN, bN, kN, or bare N (defaults to t)
        letter = "t"
        num_part = tok
        if tok and tok[0] in ("t", "b", "k") and tok[1:].isdigit():
            letter = tok[0]
            num_part = tok[1:]
        elif tok.isdigit():
            pass
        else:
            return [], f"unrecognised token '{tok}' (expected tN, bN, kN, or N)"
        try:
            seq = int(num_part)
        except ValueError:
            return [], f"unrecognised token '{tok}'"
        entries.append((letter, seq, None))
        i += 1
    return entries, None


def get_tool_detail(state: State, payload: str) -> dict[str, Any]:
    """Produce structured data for ``/show`` command.

    Returns a dict with ``type: "show_result"`` containing the requested
    detail entries.
    """
    payload = payload.strip()
    if not payload:
        return _get_recent_each_type(state)

    entries, err = _parse_show_tokens(payload.split())
    if err is not None:
        return {"type": "show_result", "error": err}

    tool_by_seq = {e["seq"]: e for e in state.tool_history}
    think_by_seq = {e["seq"]: e for e in state.thinking_history}
    bg_index = _bg_entry_index(state)

    results: list[dict[str, Any]] = []
    for letter, seq, tail in entries:
        if letter == "t":
            entry = tool_by_seq.get(seq)
            if entry is None:
                results.append({
                    "letter": "t", "seq": seq,
                    "error": f"#t{seq} not found (history keeps last {state.tool_history.maxlen})",
                })
                continue
            results.append(_tool_detail(entry, tail))
        elif letter == "b":
            match = bg_index.get(seq)
            if match is None:
                results.append({"letter": "b", "seq": seq, "error": f"#b{seq} not found"})
                continue
            results.append(_bg_detail(match, tail))
        elif letter == "k":
            entry = think_by_seq.get(seq)
            if entry is None:
                results.append({
                    "letter": "k", "seq": seq,
                    "error": f"#k{seq} not found (history keeps last {state.thinking_history.maxlen})",
                })
                continue
            results.append(_thinking_detail(entry))

    return {"type": "show_result", "entries": results}


def _get_recent_each_type(state: State) -> dict[str, Any]:
    """Show the most recent entries of each type (tool, bg, thinking)."""
    recent_tools = []
    for h in list(state.tool_history)[-5:]:
        recent_tools.append(_tool_detail(h, tail=None))

    recent_bg = []
    bg_index = _bg_entry_index(state)
    for seq in sorted(bg_index.keys())[-5:]:
        recent_bg.append(_bg_detail(bg_index[seq], tail=None))

    recent_thinking = []
    for h in list(state.thinking_history)[-3:]:
        recent_thinking.append(_thinking_detail(h))

    return {
        "type": "show_result",
        "recent": True,
        "tools": recent_tools,
        "bg_tasks": recent_bg,
        "thinking": recent_thinking,
    }


def _tool_detail(entry: dict[str, Any], tail: int | None) -> dict[str, Any]:
    """Full detail for one tool history entry."""
    result_text = entry.get("result_text") or ""
    if tail is not None and tail > 0:
        lines = result_text.splitlines()
        result_text = "\n".join(lines[-tail:])

    started = entry.get("started_at")
    ended = entry.get("ended_at")
    duration = fmt_duration(ended - started) if started and ended else None

    return {
        "letter": "t",
        "seq": entry["seq"],
        "name": entry.get("name", "?"),
        "input": entry.get("input", {}),
        "header": format_tool_header(entry.get("name", "?"), entry.get("input", {})),
        "status": (
            "error" if entry.get("is_error")
            else "complete" if ended
            else "running"
        ),
        "result_text": result_text,
        "result_size": humanize_size(entry.get("result_text") or ""),
        "is_error": entry.get("is_error") or False,
        "duration": duration,
        "tail": tail,
    }


def _bg_detail(match: tuple[str, dict[str, Any]], tail: int | None) -> dict[str, Any]:
    """Full detail for one background task."""
    task_id, info = match
    started = info.get("started_at")
    ended = info.get("ended_at")
    duration = fmt_duration(ended - started) if started and ended else None
    now = time.monotonic()

    return {
        "letter": "b",
        "seq": info.get("seq"),
        "task_id": task_id[:8],
        "task_id_full": task_id,
        "name": info.get("name") or "(unnamed)",
        "task_type": info.get("task_type", "?"),
        "tool_use_id": info.get("tool_use_id"),
        "status": info.get("status") or ("running" if ended is None else "completed"),
        "duration": duration or fmt_duration(now - (started or now)),
        "summary": info.get("summary"),
    }


def _thinking_detail(entry: dict[str, Any]) -> dict[str, Any]:
    """Full detail for one thinking block."""
    encrypted = bool(entry.get("encrypted"))
    return {
        "letter": "k",
        "seq": entry["seq"],
        "content": entry.get("content", "") or (
            "(reasoning returned encrypted by the model — no text available)"
            if encrypted else ""
        ),
        "encrypted": encrypted,
    }


def _bg_entry_index(state: State) -> dict[int, tuple[str, dict[str, Any]]]:
    """Build ``{seq: (task_id, info)}`` from running + this-turn bg tasks."""
    index: dict[int, tuple[str, dict[str, Any]]] = {}
    for tid, info in state.current_turn_bg.items():
        seq = info.get("seq")
        if seq is not None:
            index[seq] = (tid, info)
    for tid, info in state.background_tasks.items():
        seq = info.get("seq")
        if seq is not None:
            index[seq] = (tid, info)
    return index


# ---------------------------------------------------------------------------
# Summarise tool result text (for history storage)
# ---------------------------------------------------------------------------

def content_text(content: Any) -> str:
    """The text of a message's or a tool result's *content*: a string, or a
    list of content blocks whose text parts are joined by newlines.  A block
    is a dict as the CLI sent it (``{"type": "text", "text": ...}``: in a
    transcript, and in a tool result the SDK hands on as it came), an SDK
    block with ``.text``, or a bare string; one without text (an image) adds
    nothing.  The one reader for the live chat and for history, so the two
    cannot disagree about a shape."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            if isinstance(block.get("text"), str):
                parts.append(block["text"])
        elif isinstance(getattr(block, "text", None), str):
            parts.append(block.text)
    return "\n".join(parts)


def summarize_tool_result(result_content: Any) -> str:
    """Extract and truncate tool result text from an SDK ToolResultBlock.

    Accepts either an SDK block (with ``.content``) or a plain string; the
    block's content is read by :func:`content_text`.
    """
    if isinstance(result_content, str):
        text = result_content
    elif hasattr(result_content, "content"):
        content = result_content.content
        if content is None:
            # A result with no content: nothing, as history reads it.
            text = ""
        elif isinstance(content, (str, list)):
            text = content_text(content)
        else:
            text = str(content)
    else:
        text = str(result_content)
    # Strip trailing whitespace but preserve leading (may be code).
    return text.rstrip()
