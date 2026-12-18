"""Tool execution tracking, history, and structured output for the frontend.

Manages active_tools, background_tasks and tool_history in State, and
produces the structured dicts that the WebSocket broadcasts.
"""

from __future__ import annotations

import functools
import json
import os
import time
import uuid
from typing import Any

import result_images
import text_store
from bg_stall import stated_output_path
from file_replace import open_shared
from state import State, agent_unseen, humanize_size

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
        cmd = inp.get("command", "") or ""
        desc = inp.get("description", "")
        bg = bool(inp.get("run_in_background"))
        # First non-empty line as preview (up to 80 chars).
        lines = [ln for ln in cmd.splitlines() if ln.strip()]
        preview = (lines[0][:80] + "…") if lines and len(lines[0]) > 80 else (lines[0] if lines else "")
        # Its size, for a header that says it in place of a long command,
        # which a tab is not sent (sent_input): lines as the page counts them.
        header.update(description=desc, command_preview=preview, is_background=bg,
                      command_chars=len(cmd), command_lines=len(cmd.split("\n")))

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


# A tool call's row in the side panel goes to every tab in every status update
# -- every two seconds while anything runs, as a running session's clock
# changes the snapshot (server._tick_runtime) -- so it carries what the row
# draws, its summary line, and not the call's input: that reaches a tab once,
# with the call's block in the chat (sent_input), and the row's detail is read
# from there when the row is opened.  The summary is the header the block
# shows (format_tool_header), each text in it at most this long.
ROW_TEXT_CHARS = 200


def row_header(name: str, inp: Any) -> dict[str, Any]:
    """The header a side panel's row of a call of the tool *name* is sent,
    *inp* its input as the model wrote it: ``format_tool_header``'s, each
    text in it cut to ``ROW_TEXT_CHARS`` (an ellipsis says so), and any
    value that is not a plain number written as text and cut the same --
    so that a row's size does not follow its input's."""
    def cut(value: Any) -> Any:
        if value is None or (isinstance(value, (bool, int, float)) and abs(value) < 1e15):
            return value
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False,
                                                                default=str)
        return text if len(text) <= ROW_TEXT_CHARS else text[:ROW_TEXT_CHARS] + "…"
    header = format_tool_header(name, inp if isinstance(inp, dict) else {})
    return {key: cut(value) for key, value in header.items()}


def format_tool_use_msg(
    state: State,
    name: str,
    inp: dict[str, Any],
    tool_use_id: str,
    seq: int,
    *,
    is_background: bool = False,
) -> dict[str, Any]:
    """Produce the full ``tool_use`` WebSocket message for a new tool call.
    *seq* is the tool call's number (``register_tool_use``), sent as
    ``tool_seq``: a broadcast's ``seq`` is its place in the session's stream
    (``session_runtime._record`` sets it), which a tab resumes from.  Its
    *inp* goes whole but for its long fields, which are kept in *state*'s
    text store for the block to read when it is opened (``sent_input``)."""
    sent, kept = sent_input(name, inp)
    if kept:
        text_store.put(state, text_store.TOOL_INPUTS, tool_use_id, kept_input(inp, kept))
    msg = {
        "type": "tool_use",
        "tool_seq": seq,
        "tool_use_id": tool_use_id,
        "name": name,
        "input": sent,
        "status": "running",
        "is_background": is_background,
        "header": format_tool_header(name, inp),
    }
    if kept:
        msg["input_kept"] = kept
    return msg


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


# A tool's result, or a finished background task's output, goes to a tab
# with the line that shows it only when it is short; a longer one is kept on
# the hub (text_store, a document) and its collapsed block reads it when it is
# opened: a tab holds of a session's output only what is open (design.md §7,
# "A tool's output is read when its block is opened").
#
# The bound: of 87,522 tool results in 14 of this machine's largest
# transcripts (2026-12-17), 77% held at most 1,000 characters, and those were
# 19% of all their text.  So three blocks in four open at once, with no
# request, for a fifth of the text.
RESULT_SENT_CHARS = 1000


def kept_note(chars: int) -> str:
    """What a tab is sent in place of a text of *chars* characters that is
    kept on the hub instead: words a page from before this shows as the text
    itself.  A page that knows reads the text when it is opened."""
    return (f"[{chars:,} characters, kept by the hub: this tab's page is older "
            f"than its hub -- reload it to read them here]")


def sent_result(text: str) -> dict[str, Any]:
    """The fields of a ``tool_result`` that carry its *text*: ``content``,
    the text itself, when a tab is sent it whole -- else, for one longer than
    ``RESULT_SENT_CHARS``, ``kept``, its length in characters, which says the
    tab reads it on asking (``POST /api/text/page``, kind
    ``text_store.TOOL_RESULTS``, keyed by the tool use), and in ``content``
    the ``kept_note`` for a page from before that."""
    if len(text) <= RESULT_SENT_CHARS:
        return {"content": text}
    return {"content": kept_note(len(text)), "kept": len(text)}


# A tool call's input goes with its block whole, but for a field too long to
# send, kept on the hub as a result is and read when the block is opened.
# The page builds a block's detail only when it is opened, from what it was
# sent; what it keeps meanwhile is the input less its long fields.
#
# The bound: INPUT_SENT_CHARS, below.  An input is what the model wrote, so
# it is bounded by what one reply can hold -- a few hundred thousand
# characters at most -- and a page reads the kept fields whole, a page at a
# time, to build the detail from (an Edit's diff needs both of its texts).
INPUT_SENT_CHARS = RESULT_SENT_CHARS


def _field_chars(value: Any) -> int:
    """How long a field of an input is: a string's characters, else its
    JSON's (a list of todos, of questions)."""
    if isinstance(value, str):
        return len(value)
    return len(json.dumps(value, ensure_ascii=False, default=str))


def sent_input(name: str, inp: Any) -> tuple[Any, dict[str, int]]:
    """The input of a call of the tool *name* as a tab is sent it, and which
    of its fields the hub keeps instead.  *inp* as the model wrote it;
    returned whole but for each field longer than ``INPUT_SENT_CHARS``, sent
    as its ``kept_note`` (words for a page from before this) and named in
    the second item with its length -- the tab reads those, as
    ``kept_input`` makes them, when the block is opened.  Anything but a
    dict goes as it is, and so does a question's (AskUserQuestion): drawn
    open at once, it is read at once, whole."""
    if not isinstance(inp, dict) or name == "AskUserQuestion":
        return inp, {}
    sent: dict[str, Any] = {}
    kept: dict[str, int] = {}
    for field_name, value in inp.items():
        chars = _field_chars(value)
        if chars > INPUT_SENT_CHARS:
            kept[field_name] = chars
            sent[field_name] = kept_note(chars)
        else:
            sent[field_name] = value
    return sent, kept


def kept_input(inp: dict[str, Any], kept: Any) -> str:
    """The document the fields *kept* (names) of the input *inp* are kept
    as: a JSON object of them, which a page reads whole and lays over the
    input it was sent."""
    return json.dumps({name: inp[name] for name in kept},
                      ensure_ascii=False, default=str)


def format_tool_result_msg(
    state: State,
    tool_use_id: str,
    seq: int | None,
    name: str,
    text: str,
    is_error: bool,
    images: Any = (),
) -> dict[str, Any]:
    """Produce the ``tool_result`` WebSocket message for a completed tool,
    its number as ``tool_seq`` (see ``format_tool_use_msg``): its *text*
    whole if short, else kept in *state*'s text store for its block to read
    when it is opened (``sent_result``).  *images*, the image blocks of its
    content (``result_images.sources``), are kept there too, each as its
    bytes, and the message says only what they are (``images``): a tab
    fetches one when the block is opened (``GET /api/image``)."""
    sent = sent_result(text)
    if "kept" in sent:
        text_store.put(state, text_store.TOOL_RESULTS, tool_use_id, text)
    msg = {
        "type": "tool_result",
        "tool_seq": seq,
        "tool_use_id": tool_use_id,
        "name": name,
        "is_error": is_error,
        **sent,
        "size_hint": humanize_size(text),
        "status": "error" if is_error else "complete",
        "awaiting_reply": awaits_reply(text, is_error),
    }
    shown = []
    for n, source in enumerate(images or ()):
        # Said from the start of it; decoded whole on the store's thread,
        # off the event loop.
        about = result_images.describe_source(source)
        if about is None:
            continue
        text_store.put_bytes(state, text_store.RESULT_IMAGES,
                             result_images.key(tool_use_id, n),
                             functools.partial(result_images.decoded, source))
        shown.append({"n": n, **about})
    if shown:
        msg["images"] = shown
    return msg


#: How much of a finished background task's summary, or else its output, its
#: line in the chat shows (``task_end_texts``'s ``headline``), whitespace run
#: together; the line's own CSS ellipsis cuts it to the width there is.
TASK_HEADLINE_CHARS = 120


def task_end_texts(state: State, command: str | None, summary: str | None,
                   output: str | None) -> dict[str, Any]:
    """The fields of a ``bg_complete`` that carry what a finished background
    task said, for its line in the chat: ``headline``, the start of its
    *summary* (the model's, or the CLI's) or else of its *output* (the end
    of what it wrote, or an agent's last reply) -- neither counted when it
    is only the *command* again -- and ``summary`` and ``output``, each sent
    whole if short (``RESULT_SENT_CHARS``), else kept in *state*'s text
    store under ``key`` plus ``.summary`` or ``.output`` and sent as
    ``kept_note``, its length as ``summary_kept`` or ``output_kept``: read
    when the line's block is opened."""
    texts = {"summary": summary if summary and summary != command else None,
             "output": output if output and output != command else None}
    shown = texts["summary"] or texts["output"] or ""
    # Its start only: run together, a long text is cut here anyway.
    line = " ".join(shown.lstrip()[:TASK_HEADLINE_CHARS * 8].split())
    fields: dict[str, Any] = {
        "headline": (line[:TASK_HEADLINE_CHARS] + "…"
                     if len(line) > TASK_HEADLINE_CHARS else line)}
    key = None
    for name, text in texts.items():
        if text is None or len(text) <= RESULT_SENT_CHARS:
            fields[name] = text
            continue
        key = key or f"bg-{uuid.uuid4().hex[:16]}"
        text_store.put(state, text_store.TASK_OUTPUTS, f"{key}.{name}", text)
        fields[name] = kept_note(len(text))
        fields[f"{name}_kept"] = len(text)
    if key:
        fields["key"] = key
    return fields


# ---------------------------------------------------------------------------
# Tool registration / completion
# ---------------------------------------------------------------------------

# How long, from when it started, a finished tool or background task stays on
# its panel, marked as it ended: a glance's worth for one that took no time,
# nothing for one that ran longer.  A background agent's row kept for what it
# said stays past it, until the user dismisses it (bg_row_kept).
PANEL_GRACE_S = 10.0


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

    state.active_tools[tool_use_id] = {
        "name": name,
        "input": inp,
        # What its row in the side panel is sent (row_header), made once.
        "header": row_header(name, inp),
        "started_at": started,
        "seq": seq,
        "parent_id": parent_id,
        "sub_trail": [] if name == "Task" else None,
        "current_sub_id": None,
    }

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

    # Of its result, only the output file it states, if any: what a
    # background task's row needs (stated_output_path).  The whole result --
    # a file read, a build's output -- would be kept for nothing.
    state.tool_history.append({
        "seq": seq,
        "tool_use_id": tool_use_id,
        "name": name,
        "input": inp,
        "started_at": started,
        "stated_output": None,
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

    # Panel grace: a completed tool stays on the panel, with ✓, until
    # PANEL_GRACE_S after it started -- not at all, one that ran longer:
    # state_to_panels_dict drops it once that has passed.
    if active and not active.get("parent_id"):
        state.completed_panel_tools[tool_use_id] = {
            **active,
            "grace_end": active["started_at"] + PANEL_GRACE_S,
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
            h["stated_output"] = stated_output_path(result_text)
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

    entry = {
        "seq": seq,
        "name": name,
        "task_type": task_type,
        "started_at": started,
        "tool_use_id": tool_use_id,
        "ended_at": None,
        "status": None,
        "summary": None,
    }
    state.background_tasks[task_id] = entry
    state.current_turn_bg[task_id] = dict(entry)
    # Running again -- an agent that ended to wait on a job of its own starts
    # again under its old id -- so no longer a finished row, kept or not:
    # one row for it, the running one.
    state.completed_panel_bg.pop(task_id, None)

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

    # Shown finished for the rest of its grace -- or, a background agent
    # that said something, until the user dismisses it (bg_row_kept).
    _show_finished(state, task_id, entry)

    return entry


def _show_finished(state: State, task_id: str, entry: dict[str, Any]) -> None:
    """Put the ended task *entry* in the background panel as a finished row,
    there until the end of its grace period -- ``PANEL_GRACE_S`` from when it
    started, which a task that ran longer than that has passed -- unless it
    is kept for what its agent said (``bg_row_kept``)."""
    ended = entry.get("ended_at") or time.monotonic()
    state.completed_panel_bg[task_id] = {
        **entry,
        "grace_end": entry["started_at"] + PANEL_GRACE_S,
        "duration": ended - entry["started_at"],
    }


def show_ended_agent_row(state: State, agent: str) -> None:
    """Show the finished row of the background agent that tool use *agent*
    started, if it has ended -- called when it has just said something, so
    the row is kept for that until the user dismisses it: a text that came
    after the agent's end finds its row gone with its grace, or never put
    there.  Not for an agent whose row was dismissed, whose texts the
    caller does not take (``SDKBridge._show_background_agent_text``)."""
    for task_id, entry in state.current_turn_bg.items():
        if entry.get("tool_use_id") == agent and entry.get("ended_at") is not None:
            _show_finished(state, task_id, entry)


def dismiss_bg_row(state: State, task_id: str, seq: int | None = None) -> str | None:
    """Take the finished row of task *task_id* off the background panel, on
    the user's say-so, and with it what its agent said: kept for the row, and
    for nothing once it is gone.  *seq*: the row's ``seq`` as the user was
    shown it, which names that ending of the task -- each start of a task
    has its own (``register_bg_task``) -- or None for whichever it is now.
    Returns the agent's tool use ("" for a task that was no agent), or None,
    doing nothing, when *task_id* has no finished row, or one that ended
    again since -- a running task is stopped, not dismissed.  Marked on the
    task's record of its end, so a text that comes after does not put the
    row back (show_ended_agent_row); an agent that starts again under the
    id has a new record."""
    entry = state.completed_panel_bg.get(task_id)
    if entry is None or (seq is not None and entry.get("seq") != seq):
        return None
    del state.completed_panel_bg[task_id]
    ended = state.current_turn_bg.get(task_id)
    if ended is not None:
        ended["dismissed"] = True
    agent = entry.get("tool_use_id") or ""
    if agent:
        forget_agent_texts(state, agent)
    return agent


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
        with open_shared(path, "rb") as f:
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

# The hub keeps in memory, for each agent, only what its row draws -- its
# latest text, cut to the line under the row (said_preview), and counts -- and
# every text whole in the session's text store (text_store.AGENT_TEXTS),
# which a row's list reads a page at a time when it is opened.  So a row is
# never given up to make room for another, and kept until it is dismissed,
# while what a tab is sent, live or when it attaches, is a preview a text.

# What the line under an agent's row (.panel-item-said) can show: styles.css
# draws it in at most SAID_LINES lines (its line clamp) as wide as the sidebar
# at its widest (#sidebar's max-width) less the panel body's padding on each
# side and the line's own, in SAID_FONT_PX monospace, whose characters are
# never narrower than half the font size.  tests/test_bg_agent_texts.py reads
# each from the stylesheet, so they cannot drift apart.
SAID_LINES = 3
SIDEBAR_MAX_PX = 600
SAID_INSET_PX = 2 * 10 + 24 + 6
SAID_FONT_PX = 11
SAID_PREVIEW_CHARS = SAID_LINES * (SIDEBAR_MAX_PX - SAID_INSET_PX) * 2 // SAID_FONT_PX


def said_preview(text: str) -> str:
    """What the line under an agent's row can show of *text*: its first
    ``SAID_LINES`` lines, and no more than ``SAID_PREVIEW_CHARS`` characters
    of them."""
    end = -1
    for _ in range(SAID_LINES):
        end = text.find("\n", end + 1)
        if end < 0:
            return text[:SAID_PREVIEW_CHARS]
    return text[:min(end, SAID_PREVIEW_CHARS)]


def _agent_record(state: State, agent: str) -> dict[str, Any]:
    """The record of what the agent that tool use *agent* started said, made
    if there is none: ``last``, its latest text as its row shows it (None
    until it says something); ``count``, how many it has said, its texts
    being numbered ``k`` 1 to ``count`` among its own; ``tools``, its tool
    calls since the last; ``seen``, which of its texts have been on screen,
    as ``[first k, last k]`` ranges (``mark_agent_seen``)."""
    rec = state.bg_agent_texts.get(agent)
    if rec is None:
        rec = state.bg_agent_texts[agent] = {"last": None, "count": 0, "tools": 0,
                                             "seen": []}
    return rec


def note_agent_tool_use(state: State, agent: str) -> None:
    """Count a tool call of the background agent *agent* (the tool use that
    started it): its next text says how many came before it."""
    _agent_record(state, agent)["tools"] += 1


def said_message(agent: str, rec: dict[str, Any]) -> dict[str, Any]:
    """What a tab is sent of the agent *agent*'s record *rec* (a
    ``bg_agent_text``, but its type): its latest text, as its row shows it --
    ``n``, ``text``, ``cut`` (the characters left out), ``tools`` -- and
    ``count``, how many it has said.  ``first`` and ``dropped`` are for a page
    from before the store, which keeps the texts it is sent from ``first``
    on, and says ``dropped`` earlier ones are not kept: it is sent the latest
    alone, and cannot load the rest."""
    last = rec["last"]
    return {"agent": agent, **last, "count": rec["count"],
            "first": last["n"], "dropped": rec["count"] - 1}


def keep_agent_text(state: State, agent: str, text: str) -> dict[str, Any]:
    """Keep *text*, said by the background agent that tool use *agent*
    started: whole in the session's text store, and as its row shows it in
    ``state.bg_agent_texts``.  Returns what the tabs are sent of it
    (``said_message``), numbered ``n`` -- across the texts of all the
    session's agents, never twice: not when an agent's record is dropped and
    made again, nor after the option is turned off and on, so a tab never
    takes a new text for one it has."""
    rec = _agent_record(state, agent)
    state.bg_agent_text_seq += 1
    n = state.bg_agent_text_seq
    k = rec["count"] + 1
    text_store.append(state, text_store.AGENT_TEXTS, agent,
                      {"n": n, "k": k, "text": text, "tools": rec["tools"]})
    preview = said_preview(text)
    rec["last"] = {"n": n, "k": k, "text": preview, "tools": rec["tools"],
                   "cut": len(text) - len(preview)}
    rec["count"] = k
    rec["tools"] = 0
    return said_message(agent, rec)


def agent_texts_snapshot(texts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """What a tab that attaches is sent of *texts*: for each agent that has
    said anything, its ``said_message`` -- one message each, so that none
    grows with how many agents there are."""
    return [said_message(agent, rec) for agent, rec in texts.items() if rec["last"]]


def mark_agent_seen(state: State, agent: str, ranges: list[Any]) -> bool:
    """Note that the texts *ranges* of the agent *agent* -- ``[first k, last
    k]`` each, as a tab reports them -- have been on screen, in its row's
    line or its list, in a tab that was itself in sight.  Kept per session,
    whichever tab or computer saw them, and merged into as few ranges as
    cover them; what is outside the agent's texts, or no range, is left
    out.  Returns whether anything is newly seen."""
    rec = state.bg_agent_texts.get(agent)
    if rec is None:
        return False
    spans = sorted([list(r) for r in rec["seen"]] + [
        [max(1, lo), min(rec["count"], hi)] for lo, hi in
        (r for r in ranges if isinstance(r, (list, tuple)) and len(r) == 2
         and all(isinstance(v, int) and not isinstance(v, bool) for v in r))
        if max(1, lo) <= min(rec["count"], hi)])
    merged: list[list[int]] = []
    for lo, hi in spans:
        if merged and lo <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    changed = merged != rec["seen"]
    rec["seen"] = merged
    return changed


def unseen_in_rows(state: State, rows: Any) -> tuple[int, int]:
    """Of the finished rows *rows* -- (task id, seq) each, as a dismissal
    names them -- the texts their agents said that have never been on
    screen, and how many agents said them: what dismissing them would throw
    away unread.  A row it would not dismiss (``dismiss_bg_row``) counts
    nothing."""
    texts = agents = 0
    for task_id, seq in rows:
        entry = state.completed_panel_bg.get(task_id)
        if entry is None or (seq is not None and entry.get("seq") != seq):
            continue
        rec = state.bg_agent_texts.get(entry.get("tool_use_id") or "")
        unseen = agent_unseen(rec) if rec else 0
        if unseen:
            texts += unseen
            agents += 1
    return texts, agents


def forget_agent_texts(state: State, agent: str | None = None) -> None:
    """Forget what the agent *agent* said -- every agent's, for None -- in
    memory and on disk: its row was dismissed, or the session cleared."""
    if agent is None:
        state.bg_agent_texts.clear()
        text_store.drop_kind(state, text_store.AGENT_TEXTS)
    elif state.bg_agent_texts.pop(agent, None) is not None:
        text_store.drop(state, text_store.AGENT_TEXTS, agent)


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
    """The text of a tool result, whole: an SDK ToolResultBlock's, or a
    plain string.  Nothing is cut but trailing whitespace; a caller that
    keeps or sends it bounds it itself.

    The block's content is read by :func:`content_text`.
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
