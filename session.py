"""Session management — discovery, JSONL parsing, history, trim, export.

All session I/O goes through this module: listing projects/sessions,
reading/writing titles, rendering history for the frontend, rolling-
window trim, and markdown export.
"""

from __future__ import annotations

import contextlib
import functools
import html
import json
import logging
import math
import os
import re
import shutil
import sys
import threading
import time
import uuid as uuid_mod
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import result_images
from file_replace import (drain, on_event_loop, open_shared, read_json, remove,
                          temporary_files, write_whole, writes_of)
from account import account_dir, default_dir, same_account
from state import HubPrompt, humanize_size, own_settings, settings_merged_for
from tool_manager import (
    awaits_reply, content_text, format_tool_header, kept_input, sent_input, sent_result,
)

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_TRIM_MARKER_TYPE = "orch-trim-metadata"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------

def claude_projects_dir(config_dir: str | None = None) -> Path:
    """Return the Claude Code projects directory (``~/.claude/projects/``).

    *config_dir* explicitly overrides the account (thread-safe, no env
    mutation) — used when loading a cross-account hub session's history.
    Falls back to the hub's account (``account.account_dir``).
    """
    return account_dir(config_dir) / "projects"


def _sanitize_cwd(cwd: str) -> str:
    """Match Claude Code's ``sanitizePath``: any non-alphanumeric → ``-``."""
    return re.sub(r"[^a-zA-Z0-9]", "-", cwd)


# ---------------------------------------------------------------------------
# Queued-prompt persistence
#
# The pending-prompt queue lives in memory (State.queued_prompts); we mirror
# it to a small JSON file so it survives a server restart.  It's stored under
# the active config dir (account-scoped, like sessions) but *outside* the
# ``projects/`` tree so it can never be mistaken for Claude session data.
#
# **A queue belongs to a session, not to a directory.**  It used to be keyed by
# cwd alone and restored unconditionally, which meant a *brand-new* session
# started in a directory inherited whatever an older session had left queued
# there -- and because ``connect()`` ends by calling
# ``_poke_for_queued_prompt()``, that inherited prompt was sent immediately, as
# a real turn, with no user action.  Reported 2026-09-03: a fresh
# ``--no-continue`` session in a directory re-ran a prompt from a previous
# session and had to be aborted.  An 18-day-old queue file was still on disk
# waiting to do it again.
#
# So the file is keyed by session id and only ever restored into that same
# session, with an age cap as a second line of defence.  See
# resolved-issues.md, "A new session inherited an old session's queued prompt".
# ---------------------------------------------------------------------------

# A queue is meant to survive a server restart, not a week.  Anything older is
# a prompt the user has long since re-typed, re-thought, or forgotten.
QUEUE_MAX_AGE_S = 24 * 3600

def _orch2_state_dir(config_dir: str | None = None) -> Path:
    """Return ``<config-dir>/orchestrator2``: *config_dir*'s, else the hub's
    account's."""
    return account_dir(config_dir) / "orchestrator2"


def signin_key_path(config_dir: str | None = None) -> Path:
    """Where account *config_dir* (None: the hub's) keeps the key its hubs
    sign browsers in under (server._signin_key): one per account, so that a
    restart signs nobody out, and a hub of another account has its own."""
    return _orch2_state_dir(config_dir) / "sign-in-key"


def local_token_path() -> Path:
    """Where this machine's user keeps the local token, which every hub of
    the user's holds: a hub proves it holds it before the user's launches
    and peer hubs send it anything, and one started with ``--lan-trust off``
    lets them in by it (server._local_token, _hub_urlopen).  One per user,
    whatever account a hub is on: a launch that joins a hub knows its port,
    not its account.  It lives in the default account's folder, which every
    user of Claude Code has."""
    return _orch2_state_dir(str(default_dir())) / "local-token"


def moved_hub_path(port: int) -> Path:
    """Where a hub that a plain launch started on another port, *port*
    being held, says which it serves (server._port_for_launch), so that a
    later launch finds it: in the default account's folder, beside the local
    token, as a launch looking for a hub knows the port, not the account."""
    return _orch2_state_dir(str(default_dir())) / "moved-hubs" / f"{int(port)}.json"


def save_moved_hub(port: int, serves: int) -> None:
    """Say that the hub for *port* serves *serves* (moved_hub_path).
    Trusted by nobody: a launch reads it only to look there, and joins only
    a hub that proves itself the user's (server._join_moved_hub)."""
    write_whole(moved_hub_path(port),
                json.dumps({"port": int(serves), "pid": os.getpid(),
                            "saved_at": time.time()}).encode("utf-8"))


def load_moved_hub(port: int) -> int | None:
    """The port the hub for *port* moved to, as its record says, or None:
    no record, or none that names another port."""
    try:
        data = read_json(moved_hub_path(port))
    except (OSError, ValueError):
        return None
    serves = data.get("port") if isinstance(data, dict) else None
    if isinstance(serves, bool) or not isinstance(serves, int) \
            or not 0 < serves < 65536 or serves == port:
        return None
    return serves


def forget_moved_hub(port: int, serves: int) -> None:
    """Erase the record for *port* if it still says *serves*: no hub of the
    user's answers there any more."""
    if load_moved_hub(port) == serves:
        try:
            remove(moved_hub_path(port))
        except OSError:
            pass


def queue_file_for_cwd(cwd: str, session_id: str | None = None,
                       config_dir: str | None = None) -> Path:
    """Path to the persisted queue file for a session working in *cwd*.

    Scoped by account (the session's config dir, *config_dir*; the process
    environment's without one), *cwd* and **session id**.  The session
    id is in the filename rather than only inside the file so that two sessions
    open on the same directory cannot overwrite each other's queue -- the hub
    hosts several at once, and both would otherwise save to one path and the
    last writer would win.

    A session with no id yet is not persisted at all -- see
    :func:`save_persisted_queue` -- so the id is always present in practice;
    the ``None`` case exists only so the path is still computable for tests
    and diagnostics.
    """
    try:
        resolved = str(Path(cwd).resolve(strict=False))
    except OSError:
        resolved = cwd
    slot = _sanitize_cwd(session_id) if session_id else "new"
    return (_orch2_state_dir(config_dir) / "queues"
            / f"{_sanitize_cwd(resolved)}__{slot}.json")


def load_persisted_queue(cwd: str, session_id: str | None = None, *,
                         max_age_s: float = QUEUE_MAX_AGE_S,
                         config_dir: str | None = None) -> list[str]:
    """Load the pending-prompt queue *session_id* left in *cwd*.

    Returns ``[]`` for anything that is not unambiguously this session's own
    recent work.  Three independent gates, because restoring the wrong queue is
    not a cosmetic bug -- the restored prompt is *sent*, as a turn, without the
    user asking:

    * **the file is session-scoped** (see :func:`queue_file_for_cwd`), so a
      different session in the same directory reads a different path;
    * **the recorded id must still match**, which catches a file left behind by
      an older session that happened to reuse the slot;
    * **the queue must be fresh** (``max_age_s``, 24 h by default) -- a queue
      exists to survive a server restart, and one from last week is a prompt
      the user has long since moved on from.

    Legacy files written before the id scoping are simply never found, which is
    the intended outcome: they are exactly the ones that caused the bug.
    """
    if session_id is None:
        # No session, nothing to restore *into*.  This is the load-bearing half
        # of the fix: it makes "start fresh" safe at the one place that reads
        # the file, instead of depending on every call site to ask correctly.
        # A --no-continue session has no id, so it can never inherit anything.
        return []
    items = _load_scoped(queue_file_for_cwd(cwd, session_id, config_dir),
                         session_id, "queue", max_age_s)
    return [x for x in items if isinstance(x, str)]


def save_persisted_queue(cwd: str, items: Any,
                         session_id: str | None = None,
                         config_dir: str | None = None) -> None:
    """Atomically write *session_id*'s pending-prompt queue for *cwd* to disk
    (``_keep_scoped``): removed when *items* is empty, so stale empties don't
    linger -- a queue left behind is sent again when the session next opens.

    Only what somebody typed or sent is written, not what the hub sends by
    itself (``HubPrompt``): written, it would come back as plain text and go
    as the user's.  The record of its loop or its resume carries it across a
    restart instead (wakeup_store, limit_resume), and the hub re-arms it
    from that, judged as it is then.

    *session_id* is read at save time rather than bound once, so a session
    acquires persistence the moment it has an identity, without extra plumbing.
    Before that there is nothing to save *for*: a queue that could not be
    restored into anything is litter at best, and something another session
    might pick up at worst.
    """
    if session_id is None:
        return
    _keep_scoped(queue_file_for_cwd(cwd, session_id, config_dir), cwd, session_id,
                 "queue", [str(x) for x in items if not isinstance(x, HubPrompt)])


def _load_scoped(path: Path, session_id: str, key: str, max_age_s: float) -> list:
    """The list *key* of the record at *path* -- a session's queue, or its
    background tasks -- or [] for anything that is not unambiguously
    *session_id*'s own recent work: no record, or one that cannot be read
    (file_replace.read_json), one of another id, one older than *max_age_s*
    seconds (0: any age), or one with no list there."""
    try:
        data = read_json(path)
    except OSError:
        return []
    if not isinstance(data, dict) or data.get("session_id") != session_id:
        return []
    saved_at = data.get("saved_at")
    if not isinstance(saved_at, (int, float)):
        return []
    if max_age_s > 0 and (time.time() - saved_at) > max_age_s:
        return []
    items = data.get(key)
    return items if isinstance(items, list) else []


def _keep_scoped(path: Path, cwd: str, session_id: str, key: str, items: list) -> None:
    """Keep *items* as the list *key* of *session_id*'s record at *path*, for
    ``_load_scoped`` -- removed when there are none, so nothing left behind
    is acted on again -- through the file's lane (file_replace.write_whole,
    file_replace.remove): in the order asked, off the event loop, a refusal
    waited out.  Failures are logged there and swallowed: keeping a record
    must never break what it records."""
    try:
        if not items:
            remove(path)
        else:
            write_whole(path, json.dumps({"cwd": cwd, "session_id": session_id,
                                          key: items, "saved_at": time.time()}
                                         ).encode("utf-8"))
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Background-task persistence
#
# ``State.background_tasks`` mirrors the CLI's task registry, and it dies with
# the process. That is survivable while the session lives -- a reconnect calls
# ``SDKBridge._orphan_bg_tasks``, which drops the mirror and says so -- but it
# leaves nothing behind for the *next* process. A session torn down while
# background work was running came back knowing nothing about it, so the model
# resumed believing its tasks were still out there, waiting for notifications
# that could never arrive.
#
# So the live set is mirrored to disk whenever a task starts or finishes, and
# read back once on resume. Same three gates as the prompt queue
# (session-scoped filename, recorded id must match, freshness cap) for the same
# reason: acting on another session's record is worse than acting on none.
#
# **What is on disk means "was running when we last heard", not "failed".** A
# completion notification can land after teardown has begun -- measured
# 2026-09-16, two tasks logged completed 1 s and 2 s into one -- so the record
# is a list of tasks whose outcome is *unknown*. Callers must word it that way.
#
# It is shown to the *user*, in the tab. The model is told by the CLI itself:
# on resume it reports every background task the previous process left
# unfinished, with the next prompt (see SDKBridge._report_lost_bg_tasks).
# ---------------------------------------------------------------------------

BG_TASKS_MAX_AGE_S = 24 * 3600


def bg_tasks_file_for_cwd(cwd: str, session_id: str | None = None,
                          config_dir: str | None = None) -> Path:
    """Path to the persisted background-task record for a session in *cwd*.

    Scoped exactly like :func:`queue_file_for_cwd`, and for the same reason:
    the hub hosts several sessions on one directory at once, so a path keyed by
    *cwd* alone would let the last writer win.
    """
    try:
        resolved = str(Path(cwd).resolve(strict=False))
    except OSError:
        resolved = cwd
    slot = _sanitize_cwd(session_id) if session_id else "new"
    return (_orch2_state_dir(config_dir) / "bgtasks"
            / f"{_sanitize_cwd(resolved)}__{slot}.json")


def bg_task_items(tasks: Any) -> list[dict]:
    """Flatten ``State.background_tasks`` into the persisted/reportable shape.

    ``started_at`` is ``time.monotonic()``, which means nothing in another
    process, so it is converted to wall-clock here. Without that the restored
    record could not say *how long ago* -- and "a task was running" is much
    less useful than "a task had been running for 40 minutes".

    Shared by the persistence path and the live orphan path so both report the
    same thing; they differ only in when they run.
    """
    now_mono = time.monotonic()
    now_wall = time.time()
    items = []
    for task_id, info in (tasks or {}).items():
        info = info or {}
        started = info.get("started_at")
        started_wall = None
        if isinstance(started, (int, float)):
            started_wall = now_wall - max(0.0, now_mono - started)
        items.append({
            "task_id": str(task_id),
            "name": str(info.get("name") or ""),
            "task_type": str(info.get("task_type") or ""),
            "command": str(info.get("command") or ""),
            "started_wall": started_wall,
        })
    return items


def save_persisted_bg_tasks(cwd: str, tasks: Any,
                            session_id: str | None = None,
                            config_dir: str | None = None) -> None:
    """Atomically mirror *session_id*'s live background tasks for *cwd*
    (``_keep_scoped``, as the queue).

    *tasks* is the ``State.background_tasks`` mapping. When it is empty the
    file is removed, so a session that finishes its work leaves nothing to
    report.

    ``started_at`` is ``time.monotonic()``, which means nothing in another
    process, so it is converted to wall-clock on the way out. Without that the
    restored record could not say *how long ago* -- and "a task was running"
    is much less useful than "a task had been running for 40 minutes".
    """
    if session_id is None:
        return
    _keep_scoped(bg_tasks_file_for_cwd(cwd, session_id, config_dir), cwd, session_id,
                 "tasks", bg_task_items(tasks))


def load_persisted_bg_tasks(cwd: str, session_id: str | None = None, *,
                            max_age_s: float = BG_TASKS_MAX_AGE_S,
                            config_dir: str | None = None) -> list[dict]:
    """Load the background tasks *session_id* had running when it last spoke.

    Returns ``[]`` for anything that is not unambiguously this session's own
    recent record: a stale or misattributed one would tell the user that work
    died which this session never started.
    """
    if session_id is None:
        return []
    items = _load_scoped(bg_tasks_file_for_cwd(cwd, session_id, config_dir),
                         session_id, "tasks", max_age_s)
    return [x for x in items if isinstance(x, dict) and x.get("task_id")]


def _bg_task_label(item: dict) -> str:
    """Name a task the way its owner would recognise it."""
    label = (item.get("name") or item.get("command")
             or item.get("task_type") or "")
    label = str(label).strip()
    return label or f"task {str(item.get('task_id') or '?')[:12]}"


# ---------------------------------------------------------------------------
# A turn the last process did not finish
#
# Reported 2026-09-29: "sessions would often start working automatically when
# i resumed them ... and without showing me the prompt that caused it". Opening
# a session no longer finishes a cut-off turn by itself (see
# SDKBridge._make_options); the tab says the turn was cut off instead, and this
# is how it knows.
#
# The CLI's own test (conversationRecovery.ts) cannot be asked: it runs inside
# the CLI, says nothing on the stream, and its placeholder pair is written to
# the transcript only when the next prompt goes out. So this reads the end of
# the transcript the way that test does, simplified. It only decides whether
# to *say* something, never whether anything runs.
# ---------------------------------------------------------------------------

#: The CLI's words when it finds a turn cut off on resume: a synthetic prompt
#: (``isMeta``), and a placeholder reply that keeps the transcript valid when
#: nothing acts on it.
CLI_CONTINUE_PROMPT = "Continue from where you left off."
CLI_NO_RESPONSE = "No response requested."

#: In the CLI's report of background tasks a previous process left unfinished,
#: which it writes on resume.  Not part of any turn the user had going.
_CLI_ORPHAN_REPORT = "didn't finish before the previous session ended"

#: What history shows in place of the CLI's placeholder reply.
CUT_OFF_HISTORY_NOTE = ("The session was cut off here, before this was "
                        "answered, and the turn was not picked back up.")

#: How much of the transcript's end to read.  A turn's last few records are
#: all that matters, but one tool result can be large.
CUT_OFF_TAIL_BYTES = 2 * 1024 * 1024

#: How far back to look for the prompt that started a cut-off turn, when it is
#: not in the tail.  A lane's autonomous turn can run for hours of tool calls.
#: Only user records are parsed on the way, so this costs a read, not a parse.
TURN_START_SEARCH_BYTES = 32 * 1024 * 1024

#: A user record, however the JSON is spaced (the CLI writes it compact).
_USER_RECORD = re.compile(rb'"type"\s*:\s*"user"')

#: User records the CLI writes for a command rather than a prompt: a slash
#: command's name and arguments, a local command's output, a ``!`` shell line.
#: No reply is owed to one.
_COMMAND_RECORD_PREFIXES = ("<command-name>", "<command-message>",
                            "<command-args>", "<local-command", "<bash-")


def _record_text(msg: Any) -> str:
    """The plain text of a record's ``message``, tool blocks aside."""
    if not isinstance(msg, dict):
        return ""
    return content_text(msg.get("content")).strip()


def _has_tool_result(rec: dict) -> bool:
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content)


def _command_line(text: str) -> str | None:
    """``/loop do x`` from a slash command's record, or None for any other
    command record (a local command's output, a shell line)."""
    name = re.search(r"<command-name>(.*?)</command-name>", text, re.S)
    if not name:
        return None
    args = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
    return " ".join(p for p in (name.group(1).strip(),
                                (args.group(1).strip() if args else "")) if p)


def _is_cli_resume_bookkeeping(rec: dict) -> bool:
    """Records the CLI writes on a resume that are no part of the old turn."""
    t = rec.get("type")
    msg = rec.get("message")
    if t == "user":
        text = _record_text(msg)
        if rec.get("isMeta") and text == CLI_CONTINUE_PROMPT:
            return True
        origin = rec.get("origin")
        if isinstance(origin, dict) and origin.get("kind") == "task-notification" \
                and _CLI_ORPHAN_REPORT in text:
            return True
    if t == "assistant" and isinstance(msg, dict) \
            and msg.get("model") == "<synthetic>" \
            and _record_text(msg) == CLI_NO_RESPONSE:
        return True
    return False


def read_tail(jsonl: Path, tail_bytes: int = CUT_OFF_TAIL_BYTES
              ) -> tuple[list[dict], int]:
    """The main-chain records at *jsonl*'s end, and the offset the read began
    at (0 when it is the whole file).

    User, assistant, attachment and system records; sidechains (a subagent's)
    are left out.  One read for every question asked of a session's end when
    it is opened: whether its last turn was cut off (:func:`cut_off_turn`),
    whether a usage limit stopped it (``limit_resume.limit_stop_in``).
    """
    try:
        size = jsonl.stat().st_size
        with open_shared(jsonl, "rb") as f:
            start = max(0, size - tail_bytes)
            f.seek(start)
            raw = f.read()
    except OSError:
        return [], 0
    lines = raw.split(b"\n")
    if start > 0 and lines:
        lines = lines[1:]           # the first is cut in half
    records: list[dict] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and not rec.get("isSidechain") \
                and rec.get("type") in ("user", "assistant", "attachment", "system"):
            records.append(rec)
    return records, start


#: What history and the live chat put above a notification Claude Code carried
#: into the conversation without a turn of its own (below).
CARRIED_NOTE = ("Claude Code added this to the conversation when the session "
                "was opened; it goes to the session with the next message:")


def is_carried_notification(rec: dict) -> bool:
    """Whether *rec* is a notification the CLI carried into the conversation
    without starting a turn for it (``queueTranscriptOnly``) -- on resume, its
    report of the background tasks the previous process left unfinished.  It
    reaches the model with whatever is sent next, so that message is not
    quite what the user typed; this is what makes the difference visible."""
    origin = rec.get("origin")
    return (rec.get("type") == "user" and rec.get("queueTranscriptOnly") is True
            and isinstance(origin, dict) and origin.get("kind") == "task-notification")


def carried_text(rec: dict) -> str:
    """How a carried notification is shown: what the model gets, under a
    line saying where it came from."""
    return f"{CARRIED_NOTE}\n\n{_record_text(rec.get('message'))}"


def carried_notifications(records: list[dict]) -> list[str]:
    """The carried notifications (:func:`is_carried_notification`) at the end
    of *records* that no turn has taken yet -- those after the model last
    spoke -- as :func:`carried_text`, oldest first."""
    found: list[str] = []
    for rec in reversed(records):
        if rec.get("type") == "assistant":
            break
        if is_carried_notification(rec):
            found.append(carried_text(rec))
    return found[::-1]


#: How much of a background agent's report the chat is sent, live or from
#: history (--verbatim-agent-reports): every tab on the session is sent it,
#: so it is bounded like what a finished task's row shows.
AGENT_REPORT_SHOWN_CHARS = 64 * 1024

#: How the CLI names what an agent's stop was, after its quoted description,
#: in a notification's ``<summary>`` ("finished", "is waiting on its own
#: background work", "failed: ...", "was stopped by user", ...).
_AGENT_SUMMARY = re.compile(
    r'Agent "(.*?)" (finished|completed|failed|was |is |stopped|has )', re.S)


def agent_report(name: str | None, status: str | None, interim: bool,
                 text: str | None, *, task_id: str | None = None) -> dict:
    """The chat's block for a report a background agent made on stopping
    (--verbatim-agent-reports), live or from history.  *name* is the agent's
    description; *status* how it stopped, "killed" said as "stopped"; and
    *interim* whether it was waiting on work of its own, to report again.
    *text* is the report, word for word, cut to ``AGENT_REPORT_SHOWN_CHARS``
    with ``cut`` the characters left out."""
    text = text or ""
    cut = max(0, len(text) - AGENT_REPORT_SHOWN_CHARS)
    return {"type": "agent_report", "task_id": task_id, "name": name or None,
            "status": "stopped" if status in ("killed", "cancelled") else status,
            "interim": bool(interim),
            "text": text[:AGENT_REPORT_SHOWN_CHARS], "cut": cut}


def agent_report_from_text(text: str) -> dict | None:
    """The report in *text*, a ``<task-notification>`` as the CLI hands it
    to the model, as :func:`agent_report` draws it -- when it is a background
    agent's, whose summary names it (``Agent "..." finished``), or carries a
    ``<result>`` -- else None: a shell task's, say.

    The CLI writes the result XML-escaped (2.1.321), so it is unescaped back
    to what the agent said; an agent stopped before it said anything has
    none, and its report is drawn empty, as it is live.  It is interim when
    the summary says the agent "is waiting on" work of its own, after its
    description, or the note says the result "may be interim"."""
    if not text.startswith("<task-notification>"):
        return None
    start = text.find("\n<result>")
    end = text.rfind("</result>")
    has_result = 0 <= start < end

    def tag(name: str) -> str:
        head = text[:start] if has_result else text
        m = re.search(rf"<{name}>(.*?)</{name}>", head, re.S)
        return html.unescape(m.group(1)) if m else ""

    summary = tag("summary")
    named = _AGENT_SUMMARY.match(summary)
    if named is None and not has_result:
        return None
    result = html.unescape(text[start + len("\n<result>"):end]) if has_result else ""
    interim = ((named is not None
                and summary[named.start(2):].startswith("is waiting on"))
               or "interim" in tag("note"))
    return agent_report(named.group(1) if named else None, tag("status") or None,
                        interim, result, task_id=tag("task-id") or None)


def agent_report_from_record(rec: dict) -> dict | None:
    """The report in *rec*, a transcript record, when it is the CLI's
    notification of a background agent's stop (``origin.kind``
    "task-notification"; :func:`agent_report_from_text`), else None -- told
    by its provenance, not its text, which the user could have pasted."""
    origin = rec.get("origin")
    if rec.get("type") != "user" or not isinstance(origin, dict) \
            or origin.get("kind") != "task-notification":
        return None
    return agent_report_from_text(_record_text(rec.get("message")))


def cut_off_turn(jsonl: Path, *,
                 tail_bytes: int = CUT_OFF_TAIL_BYTES,
                 tail: tuple[list[dict], int] | None = None) -> dict | None:
    """Whether *jsonl* ends in the middle of a turn, and which turn.

    None when it ends on a finished turn (the model's last word), on an API
    error the user was shown at the time, or when it cannot tell.  Otherwise::

        {"stopped": <ISO time of the turn's last record>,
         "phase": "tool" (a tool call was running) | "reply" (the model had
                  yet to answer a tool's result, or the prompt),
         "tool": <that tool's name, or None>,
         "trigger": "prompt" | "task" | "peer" | None,
         "prompt": <the prompt's text, for "prompt">,
         "from": <the peer's name, for "peer">,
         "started": <ISO time of the record that started the turn>}

    Mid-turn means what the CLI's own test means, simplified: the last word is
    a tool call that never got its result, a tool result the model never
    answered, or a prompt it never replied to.  Read before the new CLI starts,
    so nothing it writes on resume is mistaken for the old turn; what an
    *earlier* resume wrote (its placeholder pair, its report of unfinished
    background tasks) is skipped for the same reason.

    *tail* is :func:`read_tail`'s, for a caller that has read it already.
    """
    records, start = tail if tail is not None else read_tail(jsonl, tail_bytes)
    # A system record is the CLI's (a command's output, a compaction
    # boundary), never part of a turn.
    records = [r for r in records if r.get("type") != "system"]

    answered: set[str] = set()
    tool_names: dict[str, str] = {}
    for rec in records:
        content = (rec.get("message") or {}).get("content") \
            if isinstance(rec.get("message"), dict) else None
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result" and block.get("tool_use_id"):
                answered.add(block["tool_use_id"])
            elif block.get("type") == "tool_use" and block.get("id"):
                tool_names[block["id"]] = str(block.get("name") or "")

    stop: int | None = None
    tool: str | None = None
    phase = "reply"
    for i in range(len(records) - 1, -1, -1):
        rec = records[i]
        if _is_cli_resume_bookkeeping(rec):
            continue
        t = rec.get("type")
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
        content = msg.get("content")
        if t == "attachment":
            att = rec.get("attachment")
            if isinstance(att, dict) and att.get("type") == "queued_command" \
                    and att.get("commandMode", "prompt") == "prompt":
                stop = i              # a prompt sent mid-turn, never answered
                break
            continue                  # context for a turn; its prompt decides
        if t == "assistant":
            if rec.get("isApiErrorMessage"):
                return None           # ended on an error, shown when it happened
            blocks = content if isinstance(content, list) else []
            pending = [b for b in blocks if isinstance(b, dict)
                       and b.get("type") == "tool_use" and b.get("id")
                       and b["id"] not in answered]
            if pending:
                stop, tool = i, str(pending[-1].get("name") or "") or None
                phase = "tool"
                break
            said = any(isinstance(b, dict) and b.get("type") == "text"
                       and str(b.get("text") or "").strip() for b in blocks)
            if isinstance(content, str) and content.strip():
                said = True
            if said:
                return None           # the model's last word: finished
            continue                  # thinking, or nothing yet: keep looking
        # A user record.
        if rec.get("isMeta") or rec.get("isCompactSummary"):
            return None
        if _has_tool_result(rec):
            stop = i                  # a result the model never answered
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    tool = tool_names.get(str(b.get("tool_use_id") or "")) or tool
            break
        if _record_text(msg).startswith(_COMMAND_RECORD_PREFIXES):
            continue                  # a command, not a prompt
        stop = i                      # a prompt it never replied to
        break
    if stop is None:
        return None

    info: dict[str, Any] = {
        "stopped": records[stop].get("timestamp"),
        "phase": phase,
        "tool": tool,
        "trigger": None,
        "prompt": None,
        "from": None,
        "started": None,
    }
    # What started it: the nearest user record at or before the stop that is
    # a prompt, a notification or a peer's message.
    for j in range(stop, -1, -1):
        found = _turn_start(records[j])
        if found is not None:
            info.update(found)
            return info
    # A lane's turn can outlast the tail by hours of tool calls.
    if start > 0:
        found = _turn_start_before(jsonl, start)
        if found is not None:
            info.update(found)
    return info


def parse_iso(iso: Any) -> datetime | None:
    """A transcript timestamp ("2026-10-21T13:34:46.108Z") as a datetime, or
    None when it is not one."""
    if not isinstance(iso, str) or not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None


def local_when(when: datetime, now: datetime | None = None) -> str:
    """A moment as the user's clock reads it: "2:45 AM", or "Sep 28, 7:29 PM"
    when it was not today."""
    when = when.astimezone()
    now = now or datetime.now().astimezone()
    clock = when.strftime("%I:%M %p").lstrip("0")
    if when.date() == now.date():
        return clock
    return f"{when.strftime('%b')} {when.day}, {clock}"


def _local_when(iso: Any, now: datetime | None = None) -> str | None:
    """:func:`local_when` for a transcript timestamp, or None for none."""
    when = parse_iso(iso)
    return local_when(when, now) if when is not None else None


def describe_cut_off_turn(info: dict, *, now: datetime | None = None) -> str:
    """Tell the user, in the tab, which turn was cut off and that it waits.

    *info* is :func:`cut_off_turn`'s.  Says when it stopped and what it was
    doing, what started it, and what to do -- because nothing happens next
    until the user does something.
    """
    stopped = _local_when(info.get("stopped"), now)
    tool = info.get("tool")
    if info.get("phase") == "tool" and tool:
        doing = f"while running {tool}"
    elif tool:
        doing = f"just after {tool} finished"
    else:
        doing = "before it answered"
    at = f" at {stopped}," if stopped else ""
    text = f"This session's last turn was cut off{at} {doing}."
    started = _local_when(info.get("started"), now)
    since = f" ({started})" if started else ""
    trigger = info.get("trigger")
    if trigger == "prompt" and info.get("prompt"):
        line = str(info["prompt"]).strip().splitlines()[0].strip()
        if len(line) > 80:
            line = line[:79].rstrip() + "\u2026"
        text += f" It began with \u201c{line}\u201d{since}."
    elif trigger == "task":
        text += f" It began when a background task finished{since}."
    elif trigger == "peer":
        text += (f" It began with a message from "
                 f"{info.get('from') or 'another session'}{since}.")
    return text + (" It won't carry on by itself: send \u201ccontinue\u201d to "
                   "pick it up where it stopped.")


def user_record_kind(rec: dict) -> str:
    """What a main-chain user record is.  The one place this is decided, for
    every question asked of a transcript's end -- how a turn began
    (:func:`_turn_start`), what arrived while a usage limit had the session
    stopped and what the user last asked (``limit_resume``):

    * ``"summary"`` -- a compaction's summary;
    * ``"tool_result"`` -- a tool's result;
    * ``"bookkeeping"`` -- what the CLI writes on a resume
      (:func:`_is_cli_resume_bookkeeping`);
    * ``"task"`` -- a background task's notification;
    * ``"peer"`` -- another session's message (``origin.name`` says whose);
    * ``"other"`` -- something sent from anywhere else the CLI names
      (another ``origin``);
    * ``"meta"`` -- something the CLI or a hook added (``isMeta``): a skill's
      text, a command's caveat;
    * ``"command"`` -- a slash command, a local command's output, a ``!`` line;
    * ``"prompt"`` -- what the user sent.  Harness prompts -- a loop's wakeup,
      a resume after a usage limit -- are among these: only their text tells
      them apart (:func:`_classify_user_text`).
    """
    if rec.get("isCompactSummary"):
        return "summary"
    if _has_tool_result(rec):
        return "tool_result"
    if _is_cli_resume_bookkeeping(rec):
        return "bookkeeping"
    origin = rec.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if kind == "task-notification":
        return "task"
    if kind == "peer":
        return "peer"
    if rec.get("isMeta"):
        return "meta"
    if _record_text(rec.get("message")).startswith(_COMMAND_RECORD_PREFIXES):
        return "command"
    if kind and kind != "human":
        return "other"
    return "prompt"


def peer_name(rec: dict) -> str | None:
    """Who sent a peer's message (:func:`user_record_kind` ``"peer"``)."""
    origin = rec.get("origin")
    return (origin.get("name") or origin.get("from")) if isinstance(origin, dict) else None


def _turn_start(rec: dict) -> dict | None:
    """What *rec* says about how its turn began, if it began one.

    None for anything that is part of a turn rather than its start: model
    output, a tool result, context the CLI added (a skill's text, a compaction
    summary), a local command's output, the CLI's resume bookkeeping.
    """
    if rec.get("type") != "user" or rec.get("isSidechain"):
        return None
    kind = user_record_kind(rec)
    if kind in ("summary", "tool_result", "bookkeeping", "meta"):
        return None
    found: dict[str, Any] = {"started": rec.get("timestamp")}
    if kind == "task":
        found["trigger"] = "task"
    elif kind == "peer":
        found["trigger"] = "peer"
        found["from"] = peer_name(rec)
    else:
        text = _record_text(rec.get("message"))
        if kind == "command":
            text = _command_line(text) or ""
            if not text:
                return None
        found["trigger"] = "prompt"
        found["prompt"] = text or None
    return found


def _turn_start_before(jsonl: Path, end: int, *,
                       limit: int = TURN_START_SEARCH_BYTES) -> dict | None:
    """:func:`_turn_start` for the nearest record before byte *end*.

    Only user records that are not tool results are parsed; everything else is
    rejected on a substring, so this is a read of up to *limit* bytes and a
    handful of ``json.loads``.
    """
    begin = max(0, end - limit)
    try:
        with open_shared(jsonl, "rb") as f:
            f.seek(begin)
            raw = f.read(end - begin)
    except OSError:
        return None
    lines = raw.split(b"\n")
    if begin > 0 and lines:
        lines = lines[1:]
    for line in reversed(lines):
        if b'"tool_use_id"' in line or not _USER_RECORD.search(line):
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            found = _turn_start(rec)
            if found is not None:
                return found
    return None


def normalize_path_for_compare(p: str) -> str:
    """Normalise paths for comparison (backslash → slash, lowercase on Win)."""
    s = p.replace("\\", "/").rstrip("/")
    if sys.platform == "win32":
        s = s.lower()
    return s


# ---------------------------------------------------------------------------
# Project / session discovery
# ---------------------------------------------------------------------------

def project_dir_for_cwd(cwd: str, config_dir: str | None = None) -> Path:
    """Return the on-disk project directory for *cwd* in *config_dir*'s
    account (the hub's without one)."""
    try:
        resolved = str(Path(cwd).resolve(strict=False))
    except OSError:
        resolved = cwd
    return claude_projects_dir(config_dir) / _sanitize_cwd(resolved)


def find_most_recent_session_for_cwd(cwd: str,
                                     config_dir: str | None = None) -> Path | None:
    """Return the most-recently-modified ``.jsonl`` in the project for *cwd*,
    in *config_dir*'s account (the hub's without one)."""
    project = project_dir_for_cwd(cwd, config_dir)
    if not project.exists():
        return None
    candidates: list[tuple[Path, float]] = []
    for jsonl in project.glob("*.jsonl"):
        try:
            candidates.append((jsonl, jsonl.stat().st_mtime))
        except OSError:
            continue
    if not candidates:
        return None
    return max(candidates, key=lambda x: x[1])[0]


def find_session_dir(session_id: str, config_dir: str | None = None) -> Path | None:
    """Locate the project dir that contains ``<session_id>.jsonl``.

    *config_dir* scopes the search to a specific account's projects tree
    (for cross-account hub sessions); defaults to the active env account.
    """
    projects = claude_projects_dir(config_dir)
    if not projects.exists():
        return None
    for project in projects.iterdir():
        if project.is_dir() and (project / f"{session_id}.jsonl").exists():
            return project
    return None


# ---------------------------------------------------------------------------
# Session CWD sniffing
# ---------------------------------------------------------------------------

def sniff_session_cwd(jsonl: Path) -> str | None:
    """Read the first few records and return the first ``cwd`` field."""
    try:
        with open_shared(jsonl, "r", encoding="utf-8", errors="replace") as f:
            for _ in range(20):
                line = f.readline()
                if not line:
                    break
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict) and isinstance(rec.get("cwd"), str):
                    return rec["cwd"]
    except OSError:
        pass
    return None


def find_session_cwd(session_id: str, config_dir: str | None = None) -> str | None:
    """Locate a session by id and return its recorded cwd."""
    project_dir = find_session_dir(session_id, config_dir)
    if project_dir is None:
        return None
    return recorded_cwd(project_dir / f"{session_id}.jsonl")


def recorded_cwd(jsonl: Path) -> str | None:
    """The directory transcript *jsonl* records its session working in."""
    info = _parse_session_info(jsonl, jsonl.parent.name)
    return info.get("cwd") if info else None


# ---------------------------------------------------------------------------
# Entries kept per transcript, dropped once it is gone
# ---------------------------------------------------------------------------
# The title index, the rename pins and the integrity index each keep an entry
# per transcript path, and transcripts get deleted: by the user, or by the
# CLI's clean-up of those older than ``cleanupPeriodDays``, which removes a
# project folder it empties as well.  Each drops the entries of transcripts
# that are gone after it writes its file, or the file would only ever grow.
# A transcript may be missing only for now, though -- on a drive not mounted,
# a network share offline, behind a link to either, in an account's folder
# moved away for a while, or for the moment a rename over it takes -- so an
# entry is dropped only when what is missing is the transcript, and the
# ground it stands on, within its account, is there.

#: Seconds between two prunings of one index by this hub (``_prune``): each
#: looks at the transcript of every entry, and transcripts go seldom -- the
#: CLI's clean-up of old ones runs as a CLI starts.
_PRUNE_EVERY_S = 3600.0
#: When this hub last pruned each index (time.monotonic()), by its path: a
#: pruning made, its file written if it dropped any entry.
_pruned_at: dict[Path, float] = {}
#: Seconds after it was written that a write's temporary file beside a
#: missing transcript is taken for a write that died -- a repair killed, a
#: copy cut off -- not one whose rename is yet to come: the repair tool
#: renames its rewrite unstamped (file_replace.replace_unless_open) after a
#: verification of minutes.
_DIED_WRITE_S = 24 * 3600.0
#: Seconds after its transcript was last written that an entry under a key
#: that is no transcript's path is kept: a hub of older code keys the
#: integrity index by session id, and while it runs writes the entries of
#: the sessions it checks afresh, fingerprint and all.
_OLDER_HUBS_S = 30 * 24 * 3600.0


def _there(path: Path) -> bool | None:
    """Whether *path* is there -- never, for a name no file can have (a NUL
    in it: ValueError), nor for a link (a junction, a symlink) to a folder
    missing from the folder that held it, which is there: deleted -- or None
    when that cannot be told: refused, a device not ready, a link to a
    folder missing with the folder that held it, as on a drive not mounted,
    or held by the root of a drive or share, which is there whatever volume
    is mounted."""
    try:
        os.stat(path)
        return True
    except (FileNotFoundError, ValueError):
        pass
    except OSError:
        return None
    try:
        target = os.readlink(path)
    except (FileNotFoundError, ValueError):
        return False
    except OSError:                     # there by now, and no link
        return None
    held_in = (Path(path).parent / target).parent
    return False if held_in != held_in.parent and _there(held_in) else None


def _ground(folder: Path, there: Callable[[Path], bool | None]) -> bool:
    """Whether the ground the transcripts of project folder *folder* stand
    on is there, as *there* (``_there``) says: the nearest of that folder,
    its account's ``projects`` and the account's folder that is not missing
    is there -- not one that cannot be looked at.  Not when all three are
    missing: an account's folder may be gone only for a while -- moved away,
    on a drive not mounted, or on one whose letter names another volume for
    now -- which cannot be told from one deleted, and a pin is the only
    record of a rename."""
    for each in (folder, *folder.parents[:2]):
        found = there(each)
        if found is not False:
            return bool(found)
    return False


def _a_write_beside(path: Path, names: list[str] | None) -> bool:
    """Whether a rename over the missing transcript *path* may be under way,
    or yet to come: a write's temporary file of it is among *names*, the
    temporary files listed in its folder (file_replace.temporary_files;
    None, a folder that could not be listed, cannot tell), written within
    ``_DIED_WRITE_S`` -- or one whose time cannot be asked, gone since
    among them: renamed into place, or discarded."""
    if names is None:
        return True
    now = time.time()
    for tmp in writes_of(path, names):
        try:
            if now - os.stat(tmp).st_mtime < _DIED_WRITE_S:
                return True
        except OSError:
            return True
    return False


def _older_hubs_done(entry: Any) -> bool:
    """Whether *entry*, under a key that is no transcript's path -- a session
    id, as hubs of older code key the integrity index -- is done with: its
    transcript last written (its fingerprint's mtime) more than
    ``_OLDER_HUBS_S`` ago, or no fingerprint to tell."""
    fingerprint = entry.get("fingerprint") if isinstance(entry, dict) else None
    if not (isinstance(fingerprint, list) and len(fingerprint) == 2
            and isinstance(fingerprint[1], int)):
        return True
    return time.time() - fingerprint[1] / 1e9 > _OLDER_HUBS_S


def _gone_transcripts(table: dict[str, Any],
                      done: Callable[[Any], bool] | None = None) -> set[str]:
    """The keys of *table* -- an index's: transcripts' paths -- whose
    transcripts are gone, so far as can be told: missing from their project
    folder while it is there, with no rename over them that may be under way
    or yet to come (``_a_write_beside``); or missing with that folder while
    the account's ``projects``, or failing that the account's folder, is
    there (``_ground``): the CLI's clean-up removes a project folder it
    empties.  Never while the account's folder is missing too -- moved away,
    on a drive not mounted -- nor while one on the way cannot be looked at
    (``_there``): the transcript may come back, and its entry then spares a
    scan, or keeps a rename.  A key that is no absolute path is not looked
    for as a file: it is kept -- or, given *done*, dropped once *done* says
    its entry is done with (``_older_hubs_done``, for the integrity index's
    session ids).

    Each folder is looked at, and listed, once.  A folder is listed after
    the first look at each transcript missing from it and before the second,
    so that a rename over one under way at its first look is seen beside it,
    or has ended by its second."""
    there = functools.cache(_there)
    missing: dict[Path, list[str]] = {}
    gone = set()
    for key, entry in table.items():
        if not os.path.isabs(key):
            if done is not None and done(entry):
                gone.add(key)
            continue
        p = Path(key)
        if _ground(p.parent, there) and _there(p) is False:
            missing.setdefault(p.parent, []).append(key)
    for folder, keys in missing.items():
        names: list[str] | None = []    # none in a folder that is not there
        if there(folder):
            try:
                names = temporary_files(folder)
            except OSError:
                names = None
        gone.update(k for k in keys
                    if not _a_write_beside(Path(k), names) and _there(Path(k)) is False)
    return gone


def _prune(index: Path, read: Callable[[], dict[str, Any] | None], *,
           done: Callable[[Any], bool] | None = None, indent: int | None = None,
           lock: contextlib.AbstractContextManager = contextlib.nullcontext()) -> None:
    """Drop from the index file *index* the entries of transcripts that are
    gone (``_gone_transcripts``, given *done*), of the entries as *read*
    reads them -- None, or OSError raised, when it cannot be read -- and
    write it again (``json.dumps``'s *indent*), the read before that write
    and the write under *lock*.  Asked by each writer of it after its own
    write, outside the locks it writes under: the looks may take seconds.
    Made at this hub's first ask, and then once ``_PRUNE_EVERY_S`` has
    passed since the last made; one that cannot read or write the file is
    made again at the next ask.  The looks are made before the file written
    over is read, not between: another hub's write between that read and
    this write is lost.

    Never on the event loop -- it looks at every entry's transcript --
    asserted at every ask, made or not: a writer asking there fails at
    once, not once an hour."""
    assert not on_event_loop(), "an index's transcripts are looked at off the event loop"
    last = _pruned_at.get(index)
    if last is not None and time.monotonic() - last < _PRUNE_EVERY_S:
        return
    try:
        table = read()
        if table is None:
            return
        gone = _gone_transcripts(table, done)
        if gone:
            with lock:
                table = read()
                if table is None:
                    return
                kept = {k: v for k, v in table.items() if k not in gone}
                if len(kept) < len(table):
                    write_whole(index, json.dumps(kept, indent=indent).encode("utf-8"))
    except OSError:
        return
    _pruned_at[index] = time.monotonic()


# ---------------------------------------------------------------------------
# Title read / write
# ---------------------------------------------------------------------------

# --- Persistent, incremental title index ----------------------------------
# Reading a session's title means finding the last ``custom-title`` (user
# rename) / ``ai-title`` (auto summary) record.  A rename done early then
# followed by heavy use buries the custom-title deep in a file that can be
# hundreds of MB, so we can't just peek at the head/tail — correctness needs a
# full scan.  Doing that for every session on every lobby refresh froze the UI
# for many seconds.
#
# Session JSONLs are append-only, so the fix is to scan each file's titles once,
# remember (title, scanned-size) in a small on-disk index, and thereafter scan
# only the bytes appended since the last look — which is exactly where a *new*
# rename would land.  The first run after a fresh install pays the full scan
# once; every run after that is near-instant.
_TITLE_INDEX_PATH = Path.home() / ".orchestrator2_title_index.json"
_title_index: dict[str, dict[str, Any]] | None = None
_title_index_lock = threading.Lock()
#: The index's entries this hub has scanned since its last flush: the only
#: ones it writes, over the file's.
_title_index_dirty: set[str] = set()


def _read_title_index() -> dict[str, dict[str, Any]]:
    """The title index as its file has it now: empty if there is none, or it
    holds no table.  Raises OSError if it is there and cannot be read
    (file_replace.read_json)."""
    data = read_json(_TITLE_INDEX_PATH)
    return ({k: v for k, v in data.items() if isinstance(v, dict)}
            if isinstance(data, dict) else {})


def _load_title_index() -> dict[str, dict[str, Any]]:
    """Lazily load the on-disk title index (path → {size, mtime, custom, ai}).
    One that cannot be read -- Windows refusing it on the event loop, where
    the first lookup is, or another hub's rename over it under way -- is
    empty for this run, each title scanned once more; never saved over for
    that (``flush_title_index``)."""
    global _title_index
    if _title_index is not None:
        return _title_index
    try:
        _title_index = _read_title_index()
    except OSError:
        _title_index = {}
    return _title_index


def flush_title_index() -> None:
    """Persist the entries this hub has scanned since its last flush, through
    the index's lane (file_replace.write_whole), over what the file holds
    now: every hub of the user's keeps its titles there, and one that could
    not read it -- or read it before another hub scanned on -- must not save
    over what it does not know, nor put back an entry it only loaded, older
    than the one another hub has written since.  A file that cannot be read
    now is not written: the flush is tried again next time.  Then the
    entries of transcripts that are gone, any hub's, are dropped from it
    (``_prune``)."""
    global _title_index_dirty
    with _title_index_lock:
        if not _title_index_dirty or _title_index is None:
            return
        scanned = {k: _title_index[k] for k in _title_index_dirty if k in _title_index}
        _title_index_dirty = set()
    try:
        table = {**_read_title_index(), **scanned}
        write_whole(_TITLE_INDEX_PATH, json.dumps(table).encode("utf-8"))
    except OSError:
        # Couldn't persist — keep the in-memory index; retry on next flush.
        with _title_index_lock:
            _title_index_dirty |= scanned.keys()
        return
    _prune(_TITLE_INDEX_PATH, _read_title_index)


def _scan_titles(jsonl: Path, start: int) -> tuple[str | None, str | None]:
    """Scan records from byte *start* to EOF; return the last (custom, ai) found.

    *start* > 0 does an incremental scan of only the appended region.  We seek to
    the exact previous size (a clean line boundary for append-only writes); any
    partial straddling record simply fails to parse and is skipped.
    """
    custom: str | None = None
    ai: str | None = None
    try:
        with open_shared(jsonl, "rb") as fb:
            if start > 0:
                fb.seek(start)
            for raw in fb:
                s = raw.strip()
                if not s:
                    continue
                try:
                    rec = json.loads(s)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
                if not isinstance(rec, dict):
                    continue
                t = rec.get("type")
                if t == "custom-title":
                    v = rec.get("customTitle")
                    if isinstance(v, str) and v.strip():
                        custom = v.strip()
                elif t == "ai-title":
                    v = rec.get("aiTitle")
                    if isinstance(v, str) and v.strip():
                        ai = v.strip()
    except OSError:
        pass
    return custom, ai


# --- Sticky user renames ---------------------------------------------------
# A rename is a statement of user intent, but the session JSONL is not a
# reliable place to keep it, because we are not its only writer.
#
# The Claude Code CLI holds the title in memory (``currentSessionTitle``) and
# re-appends it at EOF from ``reAppendSessionMetadata()`` — on *every*
# compaction and again when a session is resumed.  It notices a rename written
# by anyone else only if that record is still inside the last **64 KiB** of the
# file when it next looks (``readFileTailSync`` / ``LITE_READ_BUF_SIZE``, and
# the resume path stamps with ``skipTitleRefresh`` so it doesn't look at all).
# On a busy session those 64 KiB are seconds wide, so a ``/rename`` usually
# scrolls out of the window before the CLI ever reads it — after which the CLI
# goes on re-stamping the *old* title at EOF forever, and since "last record
# wins" it out-votes us by orders of magnitude.
#
# Measured on the reporter's own 845 MB session: 933 ``custom-title 'OS'``
# records against 46 ``'OSc'``.  The rename at offset 794,639,953 was undone by
# a compaction stamp 94 KB later (i.e. just outside the 64 KiB window), and a
# second rename survived 45 compactions only to be reverted by the resume stamp.
#
# So the user's intent is kept on our side instead.  A rename records a *pin*:
# the title we set, plus every title we have previously seen or set for that
# file.  When resolving, a JSONL title matching one of those stale values means
# the CLI is re-stamping something the user already replaced, so the pin wins.
# A title we have never seen is a genuine third-party rename (e.g. ``/rename``
# typed inside the CLI itself) and it drops the pin, so we never fight a real
# newer intent.
#
# Known limitation: renaming *back* to a previously-used title from outside
# orchestrator2 looks identical to a stale re-stamp and will be overridden.
# The escape hatch is to rename from orchestrator2.
_RENAME_PIN_PATH = Path.home() / ".orchestrator2_renames.json"
_rename_pins: dict[str, dict[str, Any]] | None = None
#: Held to read the pin file and save it changed, and by a rename from its
#: record's append to its pin: a title looked up between the two would find
#: the new title against the old pin, and drop the pin.
_rename_pin_lock = threading.RLock()
#: Seconds title resolution leaves a pin file it could not read off the event
#: loop -- a refusal that held for the whole second waited out -- before it
#: reads it again: the session list resolves a title per session, and a
#: second each would make it take a second per session, every refresh.
_PINS_REREAD_S = 30.0
#: When title resolution last failed so (time.monotonic), or None.
_rename_pins_failed_at: float | None = None


def _read_rename_pins() -> dict[str, dict[str, Any]] | None:
    """The pin table (jsonl path → {title, stale, at}) as its file has it
    now: empty if there is none, or it holds no table.  None if it is there
    but cannot be read -- Windows refusing it for a moment on the event
    loop, where that is not waited out (file_replace.read_json) -- which
    must not be taken for an empty table: saved over, it would lose every
    pin."""
    try:
        data = read_json(_RENAME_PIN_PATH)
    except OSError:
        return None
    return {
        k: v for k, v in data.items()
        if isinstance(v, dict) and isinstance(v.get("title"), str)
    } if isinstance(data, dict) else {}


def _load_rename_pins() -> dict[str, dict[str, Any]]:
    """The pin table, read once and kept (``_read_rename_pins``), for
    resolving titles.  One that cannot be read is empty for now, and read
    again at the next call -- or, refused for the whole second waited out
    off the event loop, at the first call ``_PINS_REREAD_S`` on."""
    global _rename_pins, _rename_pins_failed_at
    if _rename_pins is None:
        failed = _rename_pins_failed_at
        if failed is not None and time.monotonic() - failed < _PINS_REREAD_S:
            return {}
        pins = _read_rename_pins()
        if pins is None:
            if not on_event_loop():
                _rename_pins_failed_at = time.monotonic()
            return {}
        _rename_pins = pins
    return _rename_pins


def _save_rename_pins(pins: dict[str, dict[str, Any]]) -> None:
    """Persist the pin table through its lane (file_replace.write_whole): off
    the event loop, a refusal waited out, a failure logged there.

    Unlike the title *index* — a derived cache that can be rebuilt by rescanning
    — this file is the only record of a user's rename, so it is written through
    immediately rather than batched behind a dirty flag.
    """
    try:
        write_whole(_RENAME_PIN_PATH, json.dumps(pins, indent=1).encode("utf-8"))
    except OSError:
        pass


def _pin_rename(jsonl: Path, title: str, prev: str | None) -> None:
    """Record that the user set *jsonl*'s title to *title*.

    *prev* is whatever the file said immediately before the rename — the value
    the CLI has cached and will keep re-stamping.  It joins the pin's ``stale``
    set along with any title an earlier pin had set, so a chain of renames
    (A → B → C) still recognises a stamp of A or B as obsolete.

    Made on the table as its file has it now, not as this hub first read it:
    another hub of this user's may have pinned a rename since.  Not made if
    the file cannot be read (``_read_rename_pins``).
    """
    global _rename_pins
    key = str(jsonl)
    with _rename_pin_lock:
        pins = _read_rename_pins()
        if pins is None:
            log.warning("could not read the rename pins in %s, so the rename of "
                        "%s is not pinned: the CLI may put its old title back",
                        _RENAME_PIN_PATH, jsonl.name)
            return
        old = pins.get(key) or {}
        stale = {s for s in old.get("stale", []) if isinstance(s, str)}
        if isinstance(old.get("title"), str):
            stale.add(old["title"])
        if prev:
            stale.add(prev)
        stale.discard(title)
        pins[key] = {"title": title, "stale": sorted(stale), "at": time.time()}
        _save_rename_pins(pins)
        _rename_pins = pins


def _apply_rename_pin(key: str, custom: str | None) -> str | None:
    """Overlay the rename pin for *key* on the raw ``custom-title`` value."""
    global _rename_pins
    pins = _load_rename_pins()
    while True:
        pin = pins.get(key)
        if pin is None:
            return custom
        title = pin.get("title")
        if not isinstance(title, str):
            return custom
        if custom is None or custom == title or custom in set(pin.get("stale", [])):
            return title
        # A title we have neither written nor seen — someone renamed the
        # session for real (``/rename`` inside the CLI, another tool).  Yield
        # to it and forget the pin, so we don't keep overriding a fresher
        # intent: dropped from the file as it has it now (_pin_rename) -- if
        # the pin there is the one judged.  One made since, by another hub or
        # by this one's own rename, is judged in its turn, never dropped
        # unseen.  A file that cannot be read keeps it, to be dropped the
        # same way when it is next found.  The lock is not waited for on
        # the event loop: a rename holds it from its append to its pin, off
        # the loop, waiting out a refused pin file for a second or two --
        # the title the file has now is shown, and the pin judged at the
        # next lookup.
        if not _rename_pin_lock.acquire(blocking=not on_event_loop()):
            return custom
        try:
            kept = _read_rename_pins()
            if kept is None:
                pins.pop(key, None)
                return custom
            _rename_pins = kept
            if kept.get(key) == pin:
                kept.pop(key)
                _save_rename_pins(kept)
                return custom
        finally:
            _rename_pin_lock.release()
        pins = kept


def _resolve_title_raw(jsonl: Path) -> tuple[str | None, str | None]:
    """The (custom, ai) titles actually recorded in *jsonl*, via the index.

    Full-scans a file the first time it's seen, then only re-scans the bytes
    appended since (which is where a new rename lands).  Account-correct by
    construction — it reads the exact file it's handed.

    This is the *raw* view: it deliberately ignores the rename pins applied by
    ``_resolve_title``, because pinning needs to know what the file itself says.
    """
    try:
        st = jsonl.stat()
    except OSError:
        return None, None
    size = st.st_size
    key = str(jsonl)
    idx = _load_title_index()
    hit = False
    with _title_index_lock:
        entry = idx.get(key)
        prev_size = 0
        prev_custom: str | None = None
        prev_ai: str | None = None
        if entry is not None and entry.get("size") == size:
            hit = True
            prev_custom = entry.get("custom")
            prev_ai = entry.get("ai")
        elif entry is not None and isinstance(entry.get("size"), int) \
                and 0 < entry["size"] <= size:
            prev_size = entry["size"]
            prev_custom = entry.get("custom")
            prev_ai = entry.get("ai")
    if hit:
        return prev_custom, prev_ai
    # Scan (I/O) outside the lock.
    new_custom, new_ai = _scan_titles(jsonl, prev_size)
    custom = new_custom or prev_custom
    ai = new_ai or prev_ai
    with _title_index_lock:
        idx[key] = {"size": size, "mtime": st.st_mtime,
                    "custom": custom, "ai": ai}
        _title_index_dirty.add(key)
    return custom, ai


def _resolve_title(jsonl: Path) -> str | None:
    """Authoritative display title for *jsonl* — the file, plus any rename pin.

    Prefers ``custom-title`` (user rename) over ``ai-title`` (auto summary).
    """
    custom, ai = _resolve_title_raw(jsonl)
    return _apply_rename_pin(str(jsonl), custom) or ai


def read_human_title(session_id: str, config_dir: str | None = None) -> str | None:
    """The session's title **only if a person chose it** -- never the AI summary.

    This is what becomes the session's addressable name for other Claude
    sessions (``CLAUDE_CODE_SESSION_NAME``), and the CLI itself withholds names
    "not chosen by a human" from that role: a peer listed as *"Fixing the
    parser bug in lexer.rs"* because a summariser said so would be both useless
    and misleading. So this is the custom title with our rename pin applied,
    and deliberately **not** ``_resolve_title``, which falls back to the AI one.
    """
    project = find_session_dir(session_id, config_dir)
    if project is None:
        return None
    jsonl = project / f"{session_id}.jsonl"
    if not jsonl.exists():
        return None
    custom, _ai = _resolve_title_raw(jsonl)
    return _apply_rename_pin(str(jsonl), custom) or None


def title_from_jsonl(jsonl: Path) -> str | None:
    """Extract a session's display title directly from a JSONL *path*.

    Prefers ``custom-title`` (user rename) over ``ai-title`` (auto summary).
    Reads the file it's handed — no re-resolution by session id — so it's
    inherently account-correct.  Goes through the incremental index so repeat
    lookups (and unchanged files) are cheap.
    """
    if not jsonl.exists():
        return None
    return _resolve_title(jsonl)


# --- What a CLI resuming a session restores of its cost ---------------------
# CLI 2.1.280 saves its running cost total in the transcript, as a
# ``cost-state`` record, when it exits cleanly, and one resuming the session
# starts from the last of them saved for that session id (the record's own
# schema caps the total at 1e9).  2.1.259, the SDK's, neither saves one nor
# restores from one.  A CLI killed outright saves nothing.

_COST_STATE = b'"cost-state"'
_COST_STATE_MAX = 1e9


def saved_cost(jsonl: Path, session_id: str, start: int = 0, end: int | None = None,
               *, chunk: int = 1 << 20) -> float | None:
    """The last cost total saved for *session_id* in bytes [*start*, *end*)
    of *jsonl*; *end* defaults to the file's size.

    That is, the last ``cost-state`` record for the session with a total the
    CLI would accept; None when the range holds none.  Read backwards a
    *chunk* at a time from *end*, where a clean exit leaves the record.
    OSError when the file cannot be read.
    """
    with open_shared(jsonl, "rb") as f:
        pos = f.seek(0, os.SEEK_END) if end is None else end
        head = b""          # the start of a line cut by the last read
        while pos > start:
            step = min(chunk, pos - start)
            pos -= step
            f.seek(pos)
            block = f.read(step) + head
            lines = block.split(b"\n")
            head = lines[0] if pos > start else b""
            for line in reversed(lines if pos == start else lines[1:]):
                total = _saved_total(line, session_id)
                if total is not None:
                    return total
    return None


def _saved_total(line: bytes, session_id: str) -> float | None:
    """*line*'s saved total if it is a usable ``cost-state`` for *session_id*."""
    if _COST_STATE not in line:
        return None
    try:
        rec = json.loads(line)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(rec, dict) or rec.get("type") != "cost-state" \
            or rec.get("sessionId") != session_id:
        return None
    total = rec.get("totalCostUSD")
    if (isinstance(total, (int, float)) and not isinstance(total, bool)
            and math.isfinite(total) and 0 <= total <= _COST_STATE_MAX):
        return float(total)
    return None


# --- What the hub knows of a session's cost, kept with its other files ------
# The CLI's own total is lost with its process unless it saves one (above),
# and what the hub carried over for CLIs that saved none (state.carry_cost)
# would be lost with the hub.  So it is kept per session, in the session's
# account, like its queued prompts.


def _session_record_file(kind: str, session_id: str, config_dir: str | None) -> Path:
    """Where the hub keeps its *kind* record (``costs``, ``compaction``) of
    *session_id*, in the session's account."""
    return _orch2_state_dir(config_dir) / kind / f"{_sanitize_cwd(session_id)}.json"


def load_session_cost(session_id: str,
                      config_dir: str | None = None) -> dict[str, Any] | None:
    """What ``save_session_cost`` kept for *session_id*; None if nothing usable."""
    return _load_session_record("costs", session_id, config_dir)


def _load_session_record(kind: str, session_id: str,
                         config_dir: str | None) -> dict[str, Any] | None:
    """The *kind* record ``_save_session_record`` kept for *session_id*; None
    if nothing usable.

    A read refused while another writer replaces the file (Windows refuses
    access to a file being renamed over) is tried again, off an event loop
    (file_replace.read_json), where the hub reads these: read as nothing,
    the record would be saved over with the figures of a session starting
    afresh.
    """
    try:
        data = read_json(_session_record_file(kind, session_id, config_dir))
    except OSError:
        return None
    if not isinstance(data, dict) or data.get("session_id") != session_id:
        return None
    return data


def save_session_cost(session_id: str, record: dict[str, Any],
                      config_dir: str | None = None) -> None:
    """Keep *record* as what the hub knows of *session_id*'s cost."""
    _save_session_record("costs", session_id, record, config_dir)


# How a session compacts is kept by session id, so that it survives the session
# being reopened without the launch that set it: from the session list, by a
# hub restart that revives it, after a reboot.  The record holds
# ``compact_at`` (tokens) and ``auto_compact``, each only if the session set it.


def load_session_compaction(session_id: str, config_dir: str | None = None
                            ) -> tuple[int | None, bool | None]:
    """(compact_at, auto_compact) *session_id* was given by a launch or by
    ``/autocompact``; None for what it never was."""
    rec = _load_session_record("compaction", session_id, config_dir) or {}
    at, on = rec.get("compact_at"), rec.get("auto_compact")
    return (at if isinstance(at, int) and not isinstance(at, bool) and at > 0 else None,
            on if isinstance(on, bool) else None)


def save_session_compaction(session_id: str, compact_at: int | None,
                            auto_compact: bool | None,
                            config_dir: str | None = None) -> None:
    """Keep *compact_at* and *auto_compact* -- the whole of what *session_id*
    has set, None for what it has not -- as its record.  The caller holds the
    whole of it (the session's state, merged with the record when the
    session got its id), so nothing is read back and merged here."""
    rec: dict[str, Any] = {}
    if compact_at is not None:
        rec["compact_at"] = compact_at
    if auto_compact is not None:
        rec["auto_compact"] = auto_compact
    _save_session_record("compaction", session_id, rec, config_dir)


# What a session was given for itself of its model, effort, thinking and bell
# set (``state.OWN_SETTINGS``) is kept by session id, as its compaction is, so
# that it runs on them again when reopened without what gave them: from the
# session list, by a hub restart, with /resume.  The record holds each only if
# the session was given it, as said: a model or effort level, "auto" for none;
# "on" or "off" for thinking; the bell's events as ``config.bell_spec`` says
# them, "none" for none.


def load_session_settings(session_id: str,
                          config_dir: str | None = None) -> dict[str, str]:
    """What ``save_session_settings`` kept of *session_id*'s own model,
    effort, thinking and bell set, by name; what it never had, or a value
    none of them can have, is left out."""
    rec = _load_session_record("settings", session_id, config_dir) or {}
    out = {name: rec[name].strip() for name in ("model", "effort", "bell_on")
           if isinstance(rec.get(name), str) and rec[name].strip()}
    if rec.get("thinking") in ("on", "off"):
        out["thinking"] = rec["thinking"]
    return out


def save_session_settings(session_id: str, settings: dict[str, str],
                          config_dir: str | None = None) -> None:
    """Keep *settings* -- the whole of what *session_id* was given for itself
    of its model, effort, thinking and bell set, by name, as said -- as its
    record.  The caller holds the whole of it (the session's state, merged
    with the record when the session got its id), so nothing is read back
    here."""
    _save_session_record("settings", session_id, dict(settings), config_dir)


def keep_own_settings(state: Any, config_dir: str | None) -> None:
    """Keep what *state*'s session was given for itself of its model, effort,
    thinking and bell set by its id, in its account *config_dir*, for when it is
    opened again -- once what was kept before has been merged into it
    (``state.settings_merged_for``); until then that merge keeps it."""
    sid = settings_merged_for(state)
    if sid:
        save_session_settings(sid, own_settings(state), config_dir)


def keep_own_compaction(state: Any, config_dir: str | None) -> None:
    """``keep_own_settings`` for the session's compaction: what a launch or
    ``/autocompact`` set on it."""
    sid = settings_merged_for(state)
    if sid:
        save_session_compaction(sid, getattr(state, "_compact_at", None),
                                getattr(state, "_auto_compact", None), config_dir)


def _save_session_record(kind: str, session_id: str, record: dict[str, Any],
                         config_dir: str | None) -> None:
    """Keep *record* as the hub's *kind* record of *session_id*.

    Written whole and replaced atomically, through the record's lane
    (file_replace.write_whole): in the order asked -- a ``/model`` then an
    ``/effort`` a moment later leave the record with both -- and with a
    removal of it (``forget_moved``), a refusal waited out, and on an event
    loop not waited for, as the loop serves every tab.  Failures are logged
    there and swallowed: keeping a record must never break a turn.
    """
    try:
        write_whole(_session_record_file(kind, session_id, config_dir),
                    json.dumps({**record, "session_id": session_id,
                                "saved_at": time.time()}).encode("utf-8"))
    except OSError:
        pass


# --- A session /move copied elsewhere and left in place ---------------------
# The original of a move is stopped and kept (unless the move deleted it), and
# looks in the session list just as it did -- an invitation to carry on in the
# copy's past.  So the move leaves a record with the original saying where the
# work went, and the list shows it -- until a turn is run in the original,
# which makes it a session of its own again (forget_moved).


def save_moved_record(session_id: str, to: dict[str, Any],
                      config_dir: str | None = None, *, delete: bool = False,
                      deleter: dict[str, Any] | None = None) -> None:
    """Record that *session_id* of account *config_dir* was moved to *to* --
    the copy's ``session_id``, ``title``, ``cwd`` and ``account``.  *delete*
    says that the move is to send the original to the Recycle Bin and has not
    yet, so that a hub restarted in between can finish it; *deleter* names
    the hub process doing it, so that another hub started meanwhile leaves it
    be."""
    record: dict[str, Any] = {"to": to}
    if delete:
        record["delete"] = True
        if deleter is not None:
            record["deleter"] = deleter
    _save_session_record("moved", session_id, record, config_dir)


def forget_moved(session_id: str, config_dir: str | None = None) -> bool:
    """Drop the record that *session_id* of account *config_dir* was moved:
    it is being worked in again.  Through the record's lane, in order with
    its writes (file_replace.remove).  Whether there was one, called off an
    event loop; False on one, not yet known.  Raises OSError if it could
    neither be removed nor emptied."""
    return bool(remove(_session_record_file("moved", session_id, config_dir)))


def moved_ids(config_dir: str | None = None) -> set[str]:
    """The sessions of account *config_dir* that have a moved record -- one
    directory listing, so the session list asks only about those."""
    try:
        return {p.stem for p in (_orch2_state_dir(config_dir) / "moved").glob("*.json")}
    except OSError:
        return set()


def load_moved_record(session_id: str,
                      config_dir: str | None = None) -> dict[str, Any] | None:
    """The record ``save_moved_record`` kept of *session_id* of account
    *config_dir* -- ``to``, ``delete`` and its ``deleter`` (or None) -- or
    None if it was not moved, or the record is not usable."""
    rec = _load_session_record("moved", session_id, config_dir) or {}
    to = rec.get("to")
    if not (isinstance(to, dict) and isinstance(to.get("session_id"), str)
            and isinstance(to.get("account"), str)):
        return None
    deleter = rec.get("deleter")
    return {"to": to, "delete": bool(rec.get("delete")),
            "deleter": deleter if isinstance(deleter, dict) else None}


# --- Which accounts a copied session's transcript was written in ------------
# A copy (/move, the session picker) takes the transcript whole, written in
# whichever accounts the session was in, and it may end in one of those
# accounts' usage limit, which says nothing about the account the copy is in.
# So each copy records the accounts it was in before (``stints``: each
# account, and when the session left it), carried over and extended copy by
# copy; and a limit reported in another account is set aside when the session
# is opened (limit_resume.limit_stop_in's ``elsewhere``) -- on every open, not
# only the first: a hub restarted before the copy's first turn reopens it from
# the same transcript.


def note_copy(new_id: str, src_id: str, src_account: str | None,
              dest_account: str | None, *, at: float | None = None) -> None:
    """Record, for *new_id* in account *dest_account*, the accounts the
    transcript it was copied from (*src_id*, in *src_account*) was written
    in: *src_id*'s own record, and -- a copy into another account -- its
    account until *at*, else now.  None for a session never in another, and
    none left over from a session copied over (the session picker can)."""
    stints = account_stints(src_id, src_account)
    if not same_account(src_account, dest_account):
        stints.append({"account": str(account_dir(src_account)),
                       "until": time.time() if at is None else at})
    if stints:
        _save_session_record("arrived", new_id, {"stints": stints}, dest_account)
    else:
        # Kept, a record must never break the copy (_save_session_record).
        try:
            remove(_session_record_file("arrived", new_id, dest_account))
        except OSError:
            log.warning("could not remove the account record left for %s",
                        new_id[:8], exc_info=True)


def account_stints(session_id: str | None,
                   config_dir: str | None = None) -> list[dict[str, Any]]:
    """The accounts *session_id* (in account *config_dir*) was in before,
    oldest first: ``{"account", "until"}``, when it left each.  [] if none,
    or the record is not usable."""
    if not session_id:
        return []
    stints = (_load_session_record("arrived", session_id, config_dir) or {}).get("stints")
    if not isinstance(stints, list) or not all(
            isinstance(s, dict) and isinstance(s.get("account"), str)
            and isinstance(s.get("until"), (int, float))
            and not isinstance(s.get("until"), bool) for s in stints):
        return []
    return sorted(stints, key=lambda s: s["until"])


def written_elsewhere(session_id: str | None, config_dir: str | None = None
                      ) -> Callable[[float | None], bool] | None:
    """Whether a record of *session_id*'s written at a time (epoch seconds,
    or None: not known) was written while it was in another account than
    *config_dir*: the account it was in then, by its ``account_stints``.
    None when it was never in another, so nothing can have been."""
    stints = account_stints(session_id, config_dir)
    if all(same_account(s["account"], config_dir) for s in stints):
        return None

    def elsewhere(at: float | None) -> bool:
        if at is None:
            return True                 # no telling: not taken for this one's
        for s in stints:
            if at < s["until"]:
                return not same_account(s["account"], config_dir)
        return False                    # since its last move: this account

    return elsewhere


def trash_session(jsonl: Path, config_dir: str | None = None) -> list[str]:
    """Send the session whose transcript is *jsonl*, in account *config_dir*,
    to the Recycle Bin, with what the CLI and the hub keep of it elsewhere.

    The transcript goes first; if it cannot (``OSError``), nothing else is
    touched.  Its folder (``subagents/``, ``tool-results/``), its
    ``file-history`` and the hub's records of it (cost, compaction, queue,
    background tasks, where it was moved) follow it to the Recycle Bin, so
    restoring the session is restoring those.  The CLI's ``session-env``
    folder for it, of no use without it, is deleted outright.

    Returns what could not be removed, a line per item, [] when everything
    was.  The caller must know no CLI is running the session.
    """
    from send2trash import send2trash
    restorable, disposable = _session_files(jsonl, config_dir)
    send2trash(str(jsonl))
    left: list[str] = []
    for path in restorable[1:]:
        if path.exists():
            try:
                send2trash(str(path))
            except OSError as exc:
                left.append(f"{path}: {exc}")
    return left + _delete(disposable)


def discard_session(jsonl: Path, config_dir: str | None = None) -> list[str]:
    """Delete outright the session whose transcript is *jsonl*, in account
    *config_dir*, and everything :func:`trash_session` would take with it --
    for a copy a move made and then could not start, which nobody has seen.
    Returns what could not be removed, as ``trash_session`` does."""
    restorable, disposable = _session_files(jsonl, config_dir)
    return _delete(restorable + disposable)


#: The longest a session's deletion waits for what the hub has asked of its
#: files' lanes (file_replace.drain).
_SETTLE_RECORDS_S = 5.0


def _session_files(jsonl: Path, config_dir: str | None
                   ) -> tuple[list[Path], list[Path]]:
    """The files of the session whose transcript is *jsonl*, in account
    *config_dir*: (what restoring it needs -- the transcript first, then its
    folder, its ``file-history`` and every record the hub keeps named for its
    id: cost, compaction, queue, background tasks, where it was moved -- and
    what is of no use without it: the CLI's ``session-env`` for it).  Those
    that exist, but for the transcript, which is always first.

    Off the event loop, once the files' lanes have made what was asked of
    them (file_replace.drain): its bridge, stopped on the loop a moment
    before, asked its last saves of them and did not wait, and one landing
    after the look would leave a record of a session that is gone -- or a
    newer one beside the one sent to the Recycle Bin.  On the loop the
    wait would stall every tab, so it is refused there."""
    assert not on_event_loop(), "a session's files are gathered off the event loop"
    sid = jsonl.stem
    if not drain(_SETTLE_RECORDS_S):
        log.warning("gathering session %s's files with writes or removals of the hub's "
                    "files not made after %.0fs: a record of it landing later is left "
                    "behind", sid, _SETTLE_RECORDS_S)
    acct = account_dir(config_dir)
    restorable = [jsonl] + [p for p in (jsonl.with_suffix(""), acct / "file-history" / sid)
                            if p.exists()]
    restorable += _orch2_state_dir(config_dir).glob(f"*/*{_sanitize_cwd(sid)}*.json")
    return restorable, [acct / "session-env" / sid]


def _delete(paths: list[Path]) -> list[str]:
    """Delete each of *paths*, a file or a folder; what could not be, a line
    each (a path already gone is not one)."""
    left: list[str] = []
    for path in paths:
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            left.append(f"{path}: {exc}")
    return left


def sessions_titled(title: str, cwd: str, config_dir: str | None = None
                    ) -> list[tuple[str, str]]:
    """``(session_id, title)`` for the sessions in *cwd* whose title *is*
    *title* -- the whole title, ignoring case -- newest first.

    Exact, as the CLI's own ``--resume <title>`` is (2.1.280 resolves with
    ``{exact: true}``): a substring match would let ``--resume "Lane A"`` open
    a session called "OS Lane A".  Scoped to *cwd*'s project in *config_dir*'s
    account, because that is where the CLI looks for the session it resumes.
    """
    want = (title or "").strip().casefold()
    if not want:
        return []
    return [(sid, t) for sid, t in resumable_sessions(cwd, config_dir, limit=None)
            if t and t.strip().casefold() == want]


def resolve_session_ref(ref: str, cwd: str, config_dir: str | None = None) -> str:
    """The session id ``--resume <ref>`` means.

    *ref* itself when it already names a session; otherwise the id of the one
    session in *cwd* titled *ref*.  Anything else -- no session by that title,
    or several -- comes back unchanged, for the CLI to refuse in its own words,
    which the connect loop reports (``_is_unknown_session_error``).

    Titles are resolved *here*, not left to the CLI, because everything
    orchestrator2 keys on a session id -- history, ``/rename``, the queue, the
    reuse check that stops a second runtime opening the same session -- would
    otherwise be keyed on the title until the session's first turn.  Reported
    2026-09-24: ``--resume "OS Lane A"`` into a running hub resumed the right
    session, then showed no transcript, a status bar reading "OS Lane", and
    "Rename failed: session OS Lane A not found on disk".
    """
    ref = (ref or "").strip()
    if not ref or find_session_dir(ref, config_dir) is not None:
        return ref
    matches = sessions_titled(ref, cwd, config_dir)
    return matches[0][0] if len(matches) == 1 else ref


def sessions_anywhere() -> list[dict[str, Any]]:
    """Every session on this machine, in every account and directory, newest
    first: ``session_id``, ``title``, ``cwd``, ``config_dir``, ``mtime``.

    What a ``--resume`` that names nothing in its own directory looks through
    before it gives up.  The reported launch ran from the orchestrator2
    checkout with ``--resume "OS F old 2"``, a session in
    ``E:\\visual studio projects\\os``.  The lobby lists sessions the same way,
    and titles come from the on-disk index, so this is cheap: 39 sessions in
    0.5 s cold, measured 2026-09-27.
    """
    try:
        from copy_session import discover_claude_dirs
        dirs = [str(p) for p in discover_claude_dirs()]
    except Exception:
        dirs = [str(account_dir())]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cdir in dirs:
        try:
            projects = list_projects(config_dir=cdir)
        except OSError:
            continue
        for proj in projects:
            for sess in list_sessions_for_project(Path(proj["project_dir"])):
                sid = sess.get("session_id")
                if not sid or sid in seen:
                    continue
                seen.add(sid)
                out.append({
                    "session_id": sid,
                    "title": sess.get("title"),
                    "cwd": proj.get("cwd"),
                    "config_dir": cdir,
                    "mtime": sess.get("mtime", 0.0),
                })
    out.sort(key=lambda s: s["mtime"], reverse=True)
    return out


def resumable_sessions(cwd: str, config_dir: str | None = None, *,
                       limit: int | None = 6) -> list[tuple[str, str | None]]:
    """``(session_id, title)`` for the sessions in *cwd*, newest first.

    What a failed ``--resume`` should offer instead of a bare "not found": the
    reported case was ``--resume "OS A"`` in a directory whose sessions were
    titled ``E OSb`` and ``E OSc``, and nothing told the user what the names
    actually were.

    Scoped to *config_dir*'s account, because a cross-account session lives
    under that account's projects tree rather than the hub's.  Capped at
    *limit*: this runs on a failure path, and a directory can hold hundreds of
    sessions whose titles nobody needs to see all of.
    """
    try:
        resolved = str(Path(cwd).resolve(strict=False))
    except OSError:
        resolved = cwd
    project = claude_projects_dir(config_dir) / _sanitize_cwd(resolved)
    if not project.exists():
        return []
    found: list[tuple[Path, float]] = []
    for jsonl in project.glob("*.jsonl"):
        try:
            found.append((jsonl, jsonl.stat().st_mtime))
        except OSError:
            continue
    found.sort(key=lambda x: x[1], reverse=True)
    out: list[tuple[str, str | None]] = []
    for jsonl, _mtime in found[:limit]:
        try:
            title = title_from_jsonl(jsonl)
        except Exception:
            title = None
        out.append((jsonl.stem, title))
    return out


def describe_resumable_sessions(cwd: str, config_dir: str | None = None) -> str:
    """One line naming what *can* be resumed here, for an error message."""
    sessions = resumable_sessions(cwd, config_dir)
    if not sessions:
        return "There are no sessions in this directory to resume."
    named = [f"'{t}' ({sid[:8]})" for sid, t in sessions if t]
    untitled = sum(1 for _sid, t in sessions if not t)
    parts = named[:]
    if untitled:
        parts.append(f"{untitled} untitled")
    return "Sessions here: " + ", ".join(parts) + "."


def read_session_title(session_id: str, config_dir: str | None = None) -> str | None:
    """Look up a session's display title from JSONL (custom-title or ai-title).

    *config_dir* scopes the lookup to a specific account's projects tree (for
    cross-account hub sessions); defaults to the active env account.
    """
    project = find_session_dir(session_id, config_dir)
    if project is None:
        return None
    return _resolve_title(project / f"{session_id}.jsonl")


def heal_tail_before_append(jsonl: Path) -> dict[str, int]:
    """Make a session JSONL safe to append to, and say what had to go.

    THE BUG THIS EXISTS TO STOP
    --------------------------
    Three NUL runs were found buried in a 1.29 GB SlateOS session — 124,834,
    13,564 and 893 bytes — and every one of them sat *immediately before* a
    93-byte ``custom-title`` record, which is the only thing this process ever
    writes to a session file.  That is the whole story:

      1. The CLI is killed (a session close, a reconnect, a bridge restart)
         while a write is in flight.  Windows had already extended the file
         *size*, but the data never became valid, so the tail reads as zeros.
      2. We come along and append the title with ``O_APPEND``, which writes at
         the file size — i.e. *after* the zeros.
      3. The zeros are now in the middle of the file instead of at the end.
         The CLI's reader stops there on the next resume, re-attaches to the
         last record it could parse, and starts a sibling branch.  Silent
         amnesia, weeks of it, while the browser (which reads linearly) keeps
         showing a complete transcript.

    So the damage is not the kill and it is not the append — it is the append
    *landing after* a dirty tail and cementing it mid-file.  Whoever writes
    next is the one who can still fix it, and that is us.

    NOT A FIX: routing this through the SDK's ``rename_session``.  That helper
    is ``os.open(O_WRONLY | O_APPEND)`` + ``os.write`` of the same 93 bytes
    (``claude_agent_sdk/_internal/session_mutations.py``), so it lands in
    exactly the same place.

    WHY THE TRUNCATION IS SAFE
    --------------------------
    Both things removed here are at EOF, so nothing can reference them:

      * a trailing NUL run is filler by construction — no record follows it;
      * a trailing fragment with no newline is a half-written record.  It is
        not valid JSON and the CLI's line reader would choke on it anyway.

    A *complete* last line is never touched, and the file is left ending in a
    newline so the appended record starts cleanly.
    """
    removed = {"nuls": 0, "partial": 0}
    size = jsonl.stat().st_size
    if size == 0:
        return removed

    # Walk backwards for the last non-NUL byte. Chunked because the run can be
    # large (the worst one seen was 124 KB) but is not bounded in principle.
    chunk = 1 << 16
    end = size
    with open_shared(jsonl, "rb") as f:
        while end > 0:
            start = max(0, end - chunk)
            f.seek(start)
            buf = f.read(end - start)
            stripped = buf.rstrip(b"\x00")
            if stripped:
                end = start + len(stripped)
                break
            end = start
    removed["nuls"] = size - end
    if end == 0:
        # Nothing but NULs: refuse rather than empty someone's history.
        return removed

    # Now make sure what's left ends on a record boundary.
    if end > 0:
        with open_shared(jsonl, "rb") as f:
            back = min(end, 1 << 20)
            f.seek(end - back)
            tail = f.read(back)
        if not tail.endswith(b"\n"):
            nl = tail.rfind(b"\n")
            if nl >= 0:
                frag = tail[nl + 1:]
                try:
                    json.loads(frag.decode("utf-8"))
                except Exception:
                    # Half a record, or a record whose newline was lost with
                    # the killed write. Either way it cannot be parsed and
                    # cannot be completed, so it goes.
                    removed["partial"] = len(frag)
                    end = end - len(frag)
                else:
                    # A complete record that merely lost its newline; keep it
                    # and let the newline be re-added below.
                    pass

    if removed["nuls"] or removed["partial"]:
        with jsonl.open("r+b") as f:
            f.truncate(end)
        log.warning(
            "session %s: healed a dirty tail before appending "
            "(%d NUL bytes, %d bytes of a half-written record) — a CLI was "
            "almost certainly killed mid-write",
            jsonl.stem, removed["nuls"], removed["partial"])

    # Guarantee the appended record starts on its own line.
    with open_shared(jsonl, "rb") as f:
        f.seek(max(0, end - 1))
        last = f.read(1)
    if last and last != b"\n":
        with jsonl.open("ab") as f:
            f.write(b"\n")
    return removed


#: One title write at a time to each transcript.  ``/rename`` runs in a worker
#: thread, so two can overlap, and ``heal_tail_before_append`` may truncate the
#: file under a record the other has just appended.  Per transcript, so the
#: first write to a large one, which scans it, holds up no other session's.
_title_write_locks: dict[Path, threading.Lock] = {}
_title_write_locks_guard = threading.Lock()


def _title_write_lock(jsonl: Path) -> threading.Lock:
    """The lock that title writes to *jsonl* take turns on."""
    with _title_write_locks_guard:
        return _title_write_locks.setdefault(jsonl, threading.Lock())


def write_session_title(
    session_id: str, title: str, config_dir: str | None = None
) -> None:
    """Set a session's title by appending a ``custom-title`` record.

    *config_dir* scopes the write to a specific account's projects tree.  The
    file is found with ``find_session_dir(session_id, config_dir)`` and the
    record appended directly, byte-identical to what the CLI and the SDK's
    ``rename_session`` write -- but in the right account, where the SDK's
    helper looks only in the one its process environment names.

    The rename is also *pinned* on our side (``_pin_rename``), because
    appending to the JSONL alone does not make a rename stick — see the long
    note above ``_RENAME_PIN_PATH``.  Then the pins of transcripts that are
    gone are dropped from the pin file (``_prune``), once the locks the
    rename holds are let go: its looks may take seconds.
    """
    project = find_session_dir(session_id, config_dir)
    if project is None:
        raise OSError(f"session {session_id} not found on disk")
    jsonl = project / f"{session_id}.jsonl"
    with _title_write_lock(jsonl):
        _append_title(jsonl, session_id, title)
    _prune(_RENAME_PIN_PATH, _read_rename_pins, indent=1, lock=_rename_pin_lock)


def _append_title(jsonl: Path, session_id: str, title: str) -> None:
    """``write_session_title``'s work on transcript *jsonl*, under its lock."""
    if not jsonl.exists():
        raise OSError(f"session jsonl missing: {jsonl}")
    # Snapshot what the file says *before* we append.  That's the value the CLI
    # has cached and will keep re-stamping at EOF, so the pin has to recognise
    # it as obsolete rather than as a competing rename.
    prev = _resolve_title_raw(jsonl)[0]
    record = {
        "type": "custom-title",
        "customTitle": title,
        "sessionId": session_id,
    }
    heal_tail_before_append(jsonl)
    with _rename_pin_lock:                  # appended and pinned as one
        with jsonl.open("a", encoding="utf-8") as f:
            # Compact separators, byte-identical to the CLI's own JSON.stringify
            # output.  Its external-writer check is
            # ``line.startsWith('{"type":"custom-title"')`` — a space after the
            # colon would defeat it outright, so this record has to be compact to
            # have even a chance of being noticed.
            f.write(json.dumps(record, separators=(",", ":")) + "\n")
        _pin_rename(jsonl, title, prev)


# ---------------------------------------------------------------------------
# Session-file integrity — the silent-amnesia detector
# ---------------------------------------------------------------------------
#
# What this exists to catch, from a report of "after i changed the model, claude
# seemed not to remember any of the conversation that just happened":
#
# A session JSONL is append-only, but it is not a *list* — it's a tree, linked
# by ``parentUuid``.  Two consumers read it in two different ways:
#
#   * **We** render history by walking the file top-to-bottom, so the browser
#     shows every record in the file.
#   * **The CLI** rebuilds the model's context by taking the last message and
#     walking ``parentUuid`` back to the root.
#
# Those agree only while the chain is intact, and a run of NUL bytes in the
# middle of the file breaks it: the CLI's reader stops there, so every resume
# afterwards restarts from the last record it could parse and appends a *new
# branch*.  The raytracer session had 27 sibling branches off one node three
# weeks later, 26 of them abandoned, 1,581 records of real work.
#
# WHERE THE NULS COME FROM — established later, and it is our own doing.  The
# first theory here was "a lost write, one machine-level event".  It is not: all
# three holes in the 1.29 GB SlateOS session (124,834 / 13,564 / 893 bytes) sat
# *immediately before* a 93-byte ``custom-title`` record, which is the only
# thing this process ever appends to a session file, and each was at an idle
# boundary where a CLI had been shut down.  The sequence is:
#
#   1. the CLI is killed mid-write; Windows had already extended the file size
#      but the data never became valid, so the tail reads back as zeros;
#   2. we append the title with ``O_APPEND``, which writes at the file size —
#      i.e. *after* the zeros;
#   3. the zeros are now in the middle of the file rather than at the end of it,
#      and they stay there.
#
# ``heal_tail_before_append`` closes that: see its docstring.  This detector is
# the second line of defence, for files damaged before the fix and for whatever
# else can put a hole in one.
#
# Nothing anywhere noticed.  The browser kept showing the full transcript,
# because we read the file linearly; the model kept getting July 24, because it
# reads the chain.  The user only sees it when they ask a follow-up question and
# get a blank stare — which is exactly what a `/model` switch provokes, because
# our config commands take effect by reconnecting, and a reconnect is a resume.
#
# WHAT IS *NOT* DAMAGE, and the mistake this code was first written making:
# ``total - chain`` is not loss.  A compaction re-roots the conversation — the
# compact summary record is written with ``parentUuid: null``, a brand-new root —
# so every record before it is off-chain *by design*.  These files reach hundreds
# of roots (362 in the raytracer, 1,063 in the SlateOS session), which means a
# perfectly healthy long session also shows a tiny chain and a colossal
# "stranded" count.  Reporting that as unreachable history called a 99.7% loss on
# a session that had lost 1.4%, and would have raised a false alarm on a session
# that was fine.  The honest measure is the work **abandoned at a fork**: sibling
# branches hanging off a node on the live chain, which is what a re-attaching
# resume actually leaves behind.
#
# Compaction is also what *heals* this: once a session compacts, new work chains
# from the fresh root and the corrupt region stops mattering.  That is why the
# SlateOS session stopped re-attaching in mid-August while the raytracer, which
# happened to resume straight onto the old node again, was still doing it weeks
# later.  So "this file contains a hole" is not the question; "does the chain the
# model is on right now fork away from abandoned work" is.
#
# The scan is cheap in the normal case: corruption lives in the *prefix* of an
# append-only file, so once a byte range is known clean it never has to be read
# again.  We remember how far we've scanned per file (same trick as the title
# index above) and only look at the bytes appended since.  The expensive
# chain-walk runs only for a file that actually has a hole.

_INTEGRITY_INDEX_PATH = Path.home() / ".orchestrator2_integrity_index.json"
_integrity_lock = threading.Lock()

# Field layout of a real CLI record — verified against the files, because
# guessing it is how the first version of this code got the type wrong:
#
#   user:      {"parentUuid":…,"isSidechain":…,"promptId":…,"type":"user",
#               "message":{…},"uuid":…,"timestamp":…}
#   assistant: {"parentUuid":…,"isSidechain":…,"message":{"model":…,
#               "type":"message",…},"requestId":…,"type":"assistant",
#               "uuid":…,"timestamp":…}
#
# ``parentUuid`` and ``isSidechain`` are always first, and ``uuid`` always comes
# after the message body — so a record's parent is the FIRST match on the line
# and its own uuid is the LAST.
#
# But the record's own ``type`` is NOT reliably the first ``"type":"…"``: on an
# assistant record the ``message`` object comes first and carries its own
# ``"type":"message"``, and message *content blocks* carry ``"type":"text"`` /
# ``"tool_use"`` / ``"thinking"``.  A bare ``"type":"([a-z-]+)"`` therefore reads
# "message" for every assistant record and never matches "assistant" at all,
# which silently reduced leaf-detection to user records only.  Matching against
# the known top-level type names instead skips the message-internal ones, since
# none of them collide.
_UUID_RE = re.compile(rb'"uuid":"([0-9a-fA-F-]{36})"')
_PARENT_RE = re.compile(rb'"parentUuid":(?:"([0-9a-fA-F-]{36})"|null)')
_TS_RE = re.compile(rb'"timestamp":"([^"]{10,40})"')
_REC_TYPE_RE = re.compile(
    rb'"type":"(user|assistant|system|summary|attachment|custom-title'
    rb'|ai-title|queue-operation|file-history-snapshot)"')
_SIDECHAIN_RE = re.compile(rb'"isSidechain":true')


def _read_integrity_index() -> dict[str, Any]:
    """The integrity index as its file has it now: empty if there is none, or
    it holds no table.  Raises OSError if it is there and cannot be read
    (file_replace.read_json)."""
    data = read_json(_INTEGRITY_INDEX_PATH)
    return data if isinstance(data, dict) else {}


def _keep_integrity_entry(path: Path, entry: dict[str, Any]) -> None:
    """Make *entry* the transcript *path*'s in the integrity index as its
    file has it now -- every hub of the user's keeps its sessions' there --
    through its lane (file_replace.write_whole).  An index that cannot be
    read is not saved over: it would lose every other session's scan.  A
    failure is logged there, and costs only a rescan."""
    try:
        index = _read_integrity_index()
        index[str(path)] = entry
        write_whole(_INTEGRITY_INDEX_PATH, json.dumps(index).encode("utf-8"))
    except (OSError, TypeError, ValueError):
        pass


def find_nul_hole(path: Path, start: int = 0) -> int | None:
    """Byte offset of the first NUL in *path* at or after *start*, else None.

    A NUL run is the signature of a write whose size was committed but whose
    data was lost.  Scanned in chunks with an overlap of 0 — a single NUL is
    enough to trip it, so no match can straddle a chunk boundary.
    """
    try:
        with open_shared(path, "rb") as f:
            f.seek(start)
            pos = start
            while True:
                chunk = f.read(1 << 22)
                if not chunk:
                    return None
                i = chunk.find(b"\x00")
                if i != -1:
                    return pos + i
                pos += len(chunk)
    except OSError:
        return None


def find_nul_holes(path: Path, start: int = 0) -> list[int]:
    """Offsets of the start of every NUL *run* in *path* at or after *start*.

    ``find_nul_hole`` only ever reported the first one, and the index only ever
    stored that one, so a file with several holes looked exactly like a file
    with one — the SlateOS session carried three (124,834, 13,564 and 893
    bytes) and only the first was ever recorded.  That mattered once a repair
    removed the first: the incremental scan resumed past the others and the
    session looked clean while two holes were still in it.
    """
    holes: list[int] = []
    try:
        with open_shared(path, "rb") as f:
            f.seek(start)
            pos = start
            in_run = False
            while True:
                chunk = f.read(1 << 22)
                if not chunk:
                    return holes
                i = 0
                while i < len(chunk):
                    if chunk[i] == 0:
                        if not in_run:
                            holes.append(pos + i)
                            in_run = True
                        # Skip to the end of this run in one step.
                        j = i
                        while j < len(chunk) and chunk[j] == 0:
                            j += 1
                        if j < len(chunk):
                            in_run = False
                        i = j
                    else:
                        in_run = False
                        nxt = chunk.find(b"\x00", i)
                        if nxt == -1:
                            break
                        i = nxt
                pos += len(chunk)
    except OSError:
        return holes


def _file_fingerprint(path: Path) -> list[int]:
    """(size, mtime_ns) — enough to tell "grew" from "was rewritten".

    Size alone is not enough.  A relink rewrites one ``parentUuid`` in place
    and both uuids are 36 characters, so the file is repaired without changing
    length by a single byte; only the mtime moves.
    """
    st = path.stat()
    return [st.st_size, st.st_mtime_ns]


def analyze_session_chain(path: Path) -> dict[str, Any]:
    """Walk the ``parentUuid`` tree and measure what the model would actually see.

    Returns ``total`` (records carrying a uuid), ``chain`` (length of the path
    from the newest record back to the root — i.e. the conversation the CLI will
    reconstruct on resume), ``stranded`` (records not on that path),
    ``truncated_at`` (timestamp of the node where the live chain rejoins the old
    history) and ``branches`` (how many sibling branches hang off it).

    Deliberately regex-based rather than ``json.loads`` per line: these files run
    to hundreds of MB and a full parse takes minutes, while we only need two
    fields.  ``(?<!parent)`` keeps ``"parentUuid"`` from matching as ``"uuid"``.
    """
    parent: dict[bytes, bytes | None] = {}
    stamp: dict[bytes, bytes] = {}
    order: list[bytes] = []
    leaf: bytes | None = None
    corrupt = 0
    with open_shared(path, "rb") as f:
        for line in f:
            if b"\x00" in line:
                corrupt += 1
                continue
            found = _UUID_RE.findall(line)
            if not found:
                continue
            u = found[-1]
            if u in parent:
                continue
            pm = _PARENT_RE.search(line)
            parent[u] = pm.group(1) if (pm and pm.group(1)) else None
            tm = _TS_RE.search(line)
            if tm:
                stamp[u] = tm.group(1)
            order.append(u)
            # The resume leaf is the newest *main-chain* message.  Non-message
            # records (``custom-title``, ``queue-operation``) genuinely do end
            # these files, and subagent sidechains carry uuids and form their
            # own short chains — either would make us measure something that is
            # not the conversation.  Neither of the two damaged sessions
            # actually contains a sidechain record, so this half is defensive;
            # the trailing-``custom-title`` case is real and observed.
            tp = _REC_TYPE_RE.search(line)
            if (tp and tp.group(1) in (b"user", b"assistant")
                    and not _SIDECHAIN_RE.search(line)):
                leaf = u

    total = len(order)
    if not total or leaf is None:
        return {"total": total, "chain": 0, "stranded": total,
                "truncated_at": None, "branches": 0, "corrupt_lines": corrupt}

    seen: set[bytes] = set()
    cur: bytes | None = leaf
    chain: list[bytes] = []
    while cur is not None and cur in parent and cur not in seen:
        seen.add(cur)
        chain.append(cur)
        cur = parent[cur]
    # Two ways the walk can stop, and they are different diagnoses:
    #   cur is None      -> reached the genuine root; the chain is whole.
    #   cur is a uuid we
    #   have no record of -> the parent record itself is gone (it was in the
    #                        corrupt region), so the chain dangles.
    rooted = cur is None

    # A rooted chain can still be broken: the resumes after the damage
    # re-attached at the last intact node, so old history and new work meet at a
    # node with several children.  That fork is where history stops.
    kids: dict[bytes, list[bytes]] = {}
    for u in order:
        p = parent.get(u)
        if p is not None:
            kids.setdefault(p, []).append(u)

    on_chain = seen
    join, branches = None, 0
    for u in chain:                      # newest → oldest
        if len(kids.get(u, ())) > 1:
            join, branches = u, len(kids[u])
            break

    # The damage number.  NOT ``total - len(chain)``: see the note at the top of
    # this section — compaction re-roots, so most of a healthy long session is
    # legitimately off-chain.  What was actually lost is the subtrees hanging off
    # the fork that the live chain does *not* go down: each one is a session's
    # worth of work that the next resume walked away from.
    def _subtree(root: bytes) -> tuple[int, str | None, str | None]:
        n, stack = 0, [root]
        first = last = None
        while stack:
            x = stack.pop()
            n += 1
            t = stamp.get(x, b"").decode() or None
            if t:
                first = t if first is None or t < first else first
                last = t if last is None or t > last else last
            stack.extend(kids.get(x, ()))
        return n, first, last

    abandoned_branches = abandoned_records = 0
    span_first = span_last = None
    if join is not None:
        for c in kids[join]:
            if c in on_chain:
                continue
            n, first, last = _subtree(c)
            abandoned_branches += 1
            abandoned_records += n
            if first and (span_first is None or first < span_first):
                span_first = first
            if last and (span_last is None or last > span_last):
                span_last = last

    def _ts(u: bytes | None) -> str | None:
        return stamp.get(u, b"").decode() or None if u else None

    return {
        "total": total,
        "chain": len(chain),
        # Raw statistic, kept for diagnostics.  Do NOT show this to a user as
        # "lost" — it counts every pre-compaction record in the file.
        "stranded": total - len(chain),
        "rooted": rooted,
        # Where the model's usable history stops (rooted: the fork) or starts
        # (orphaned: the oldest node it can still reach).
        "truncated_at": _ts(join) if join else None,
        "chain_starts_at": _ts(chain[-1]) if chain else None,
        "branches": branches,
        "abandoned_branches": abandoned_branches,
        "abandoned_records": abandoned_records,
        "abandoned_from": span_first,
        "abandoned_to": span_last,
        "corrupt_lines": corrupt,
    }


def check_session_integrity(
    session_id: str, config_dir: str | None = None, *, force: bool = False
) -> dict[str, Any] | None:
    """Report on a session whose history the model can no longer reach.

    Returns None when the model's current chain is sound — the overwhelmingly
    common case, and cheap, because only the bytes appended since the last check
    are read.  A report is returned only when a lost-write hole is present *and*
    the live chain forks away from abandoned work.

    Both halves are needed.  A hole alone does not mean amnesia: the SlateOS
    session carries two holes and is perfectly healthy today, because it
    compacted afterwards and its chain now starts at that fresh root.  Warning on
    the hole alone would have told the user they had lost 318,916 records that
    they had not lost.

    Then the entries of transcripts that are gone, and those of hubs of older
    code once done with, are dropped from the index (``_prune``), outside the
    lock every check takes turns on: its looks may take seconds.
    """
    report = _check_integrity(session_id, config_dir, force)
    _prune(_INTEGRITY_INDEX_PATH, _read_integrity_index, done=_older_hubs_done)
    return report


def _check_integrity(session_id: str, config_dir: str | None,
                     force: bool) -> dict[str, Any] | None:
    """``check_session_integrity``'s check, its index not yet pruned."""
    project = find_session_dir(session_id, config_dir)
    if project is None:
        return None
    path = project / f"{session_id}.jsonl"
    try:
        size = path.stat().st_size
    except OSError:
        return None

    with _integrity_lock:
        try:
            entry = _read_integrity_index().get(str(path))
        except OSError:
            entry = None                # scanned afresh
        if not isinstance(entry, dict):
            entry = None
        try:
            fingerprint = _file_fingerprint(path)
        except OSError:
            return None

        # A cached verdict — positive or negative — is only good while the file
        # is untouched.  The previous version returned a stored *positive*
        # unconditionally, on the reasoning that abandoned work cannot
        # un-abandon itself.  That is true of the records but not of the
        # verdict: repairing the file is exactly the case where the finding
        # becomes wrong, and it was the case that mattered, because the warning
        # would have kept firing after the repair with no way to clear it.
        if entry and not force and entry.get("fingerprint") == fingerprint:
            if entry.get("abandoned_records"):
                return {**entry, "path": str(path), "session_id": session_id}
            return None

        # Otherwise decide whether the previous scan can be extended or has to
        # be thrown away.  Only strict growth is an append; equal-size-but-
        # different-mtime is an in-place rewrite (a relink) and same-or-smaller
        # is a rewrite too, and in both cases every earlier finding is suspect.
        prev_size = (entry or {}).get("fingerprint") or [None]
        appended = (
            entry is not None and not force
            and isinstance(prev_size[0], int) and size > prev_size[0]
        )
        if appended:
            scanned = int(entry.get("scanned") or 0)
            holes = [h for h in (entry.get("holes") or []) if isinstance(h, int)]
        else:
            scanned, holes = 0, []
        holes = holes + find_nul_holes(path, scanned)

        if not holes:
            _keep_integrity_entry(path, {"scanned": size, "holes": [], "hole_at": None,
                                         "fingerprint": fingerprint})
            return None

        # A hole is present.  Whether it *currently* costs the model anything
        # depends on where the live chain runs, and that changes as the session
        # grows — a compaction can heal it, a resume onto the old node can
        # re-break it — so this re-walks whenever the file has changed.  It is
        # the expensive path, but it only runs for a file that has a hole at all
        # (2 of 48 here), and the caller runs it off the connect path.
        report = analyze_session_chain(path)
        report["holes"] = holes
        report["hole_at"] = holes[0]
        _keep_integrity_entry(path, {**report, "scanned": size,
                                     "fingerprint": fingerprint})
        if not report.get("abandoned_records"):
            return None
        return {**report, "path": str(path), "session_id": session_id}


def describe_integrity_problem(report: dict[str, Any]) -> str:
    """One-line, user-facing summary of a broken session.

    Deliberately quotes the *abandoned* counts and not ``stranded``: the latter
    includes every pre-compaction record and would overstate the loss by a
    factor of ~70 on the session this was written for.
    """
    branches = report.get("abandoned_branches") or 0
    records = report.get("abandoned_records") or 0
    span = ""
    if report.get("abandoned_from") and report.get("abandoned_to"):
        span = f", spanning {report['abandoned_from']} to {report['abandoned_to']}"
    if report.get("truncated_at"):
        where = (f"its history stops at {report['truncated_at']} and jumps "
                 f"straight to the present")
    elif report.get("chain_starts_at"):
        where = f"it can see nothing before {report['chain_starts_at']}"
    else:
        where = "it can see almost none of this session"
    plural = "" if branches == 1 else "es"
    return (
        f"This session's history is broken: a lost write left a gap in the "
        f"session file, so every resume since has restarted from the last intact "
        f"point — {where}. {branches} branch{plural} of later work "
        f"({records} messages{span}) are still in the file but unreachable to the "
        f"model. The transcript above is read from the file directly and still "
        f"shows everything, which is why this stays invisible until the model "
        f"forgets something."
    )


# ---------------------------------------------------------------------------
# Session info parsing
# ---------------------------------------------------------------------------

#: How a prompt from ``--resume-after-limit`` begins.  Owned by
#: ``limit_resume`` (as ``PROMPT_PREFIX``) and defined here only because that
#: module imports this one.
LIMIT_RESUME_PROMPT_PREFIX = "[orchestrator2] The usage limit has reset"

#: How a one-shot session note begins, which the hub puts in front of the
#: next prompt (``SDKBridge._with_session_note``): "[orchestrator2] <note>",
#: a blank line, then the prompt.
SESSION_NOTE_PREFIX = "[orchestrator2] "

# Content prefixes the Claude Code harness uses for synthetic prompts
# it feeds to the model.  These are indistinguishable from user-typed
# prompts at the JSONL field-shape level (same ``type:"user"`` record,
# same ``permissionMode``, same queue-operation enqueue) — the only
# reliable signal is the content itself.
_HARNESS_INJECTED_PREFIXES = (
    "# Autonomous loop check",
    "# Autonomous loop tick",
    "This session is being continued from a previous conversation",
    # Claude Code's proactive/autonomous mode: each wake-up sends a
    # tick prompt of the form ``<tick>HH:MM:SS</tick>`` (see
    # claude-code-mod/src/cli/print.ts:~1845).  Multiple ticks may be
    # batched into one message, but the payload still starts with
    # ``<tick>``.  Without this prefix the orchestrator classified
    # them as user-typed messages, so the "claude set up an
    # autonomous loop" wake-ups didn't render as collapsed injected
    # boxes the way compaction prompts did.
    "<tick>",
    # The orchestrator's retired auto-continue prompt.  That loop has been
    # removed (see resolved-issues.md), so nothing emits this text any more —
    # but historical transcripts still contain it, including sessions from
    # the single-file Python Agent orchestrator, which *does* still
    # implement auto-continue.  Without this prefix those replay as ordinary
    # user bubbles instead of collapsed injected-prompt boxes, so this entry
    # is load-bearing for history rendering and must not be removed with the
    # rest of the auto-continue code.
    "If you need input from me before continuing, pause and include",
    # Orchestrator's ScheduleWakeup heartbeat re-injection
    # (WAKEUP_RESOLVED_PROMPT from config.py).  Same rationale as the
    # auto-continue prompt above: surface it as a collapsed injected box
    # on both the live echo and history replay rather than a user bubble.
    # A custom wakeup prompt (model-supplied /loop task text) won't match
    # — accepted tradeoff: custom text only shows as injected on the live
    # path, not on replay.
    "Autonomous-loop wakeup (scheduled by you)",
    # The prompt that carries a session on once a usage limit resets
    # (limit_resume.build_resume_prompt).  Also what keeps a resume that runs
    # into the limit again from being taken for the user's last prompt.
    LIMIT_RESUME_PROMPT_PREFIX,
)

# XML-wrapped CLI internals that the user shouldn't see at all.
_XML_INTERNAL_PREFIXES = (
    "<bash",
    "<tool",
    "<task-notification",
    "<local-command",
    "<command-name>",
    "<command-message>",
    "<command-args>",
    "<system-reminder>",
)


def _classify_user_text(text: str) -> str:
    """Classify a ``type:"user"`` record's text payload.

    Returns one of:

    * ``"drop"`` — XML-wrapped CLI internal, don't surface at all.
    * ``"injected_prompt"`` — harness-injected synthetic prompt.
    * ``"user"`` — user-typed message.

    The harness writes both kinds with the same JSONL field shape, so
    classification has to be content-based: prefix match against
    ``_HARNESS_INJECTED_PREFIXES``.  These cover the cases where the
    harness owns the entire payload (autonomous-loop ticks, post-compact
    continuation, proactive ``<tick>``, the retired auto-continue prompt).

    Anything not matching is treated as user-typed.  Substring scans
    were tried but caused false positives — a user who pastes the
    autonomous-loop instructions into their own prompt (e.g. to discuss
    them with Claude) would have had their real message reclassified as
    harness-injected.
    """
    for p in _XML_INTERNAL_PREFIXES:
        if text.startswith(p):
            return "drop"
    for p in _HARNESS_INJECTED_PREFIXES:
        if text.startswith(p):
            return "injected_prompt"
    return "user"


# How much of a session JSONL to read from the front when gathering list
# metadata.  cwd, the first user message, and the AI title all live in the
# opening records, so a bounded head read captures them without touching the
# rest of a (possibly hundreds-of-MB) file.
_HEAD_SCAN_BYTES = 512 * 1024
# How many bytes to read from the tail to catch a recent rename (custom-title,
# appended at rename time) plus the last user message / timestamp.  A fixed
# byte budget keeps the tail read cheap even on a 276 MB file (a records-based
# tail would over-read hundreds of MB to guarantee a record count).
_TAIL_SCAN_BYTES = 256 * 1024

# Cache of parsed session info keyed by absolute path → (mtime, size, info).
# Session JSONLs are append-only, so an unchanged (mtime, size) pair means the
# cached parse is still valid.  This keeps repeated lobby refreshes (every few
# seconds while the overlay is open) from re-scanning every file on disk.
_session_info_cache: dict[str, tuple[float, int, dict[str, Any]]] = {}


def _absorb_session_record(
    info: dict[str, Any],
    rec: dict[str, Any],
    titles: dict[str, str],
    *,
    count: bool,
) -> None:
    """Fold a single JSONL record into the accumulating *info* / *titles*.

    *count* controls whether this record bumps ``msg_count`` — set True for the
    head pass (exact for records we actually see) and False for the tail pass
    (those records are estimated into the total separately, not double-counted).
    """
    t = rec.get("type")
    if t == "custom-title":
        v = rec.get("customTitle")
        if isinstance(v, str) and v.strip():
            titles["custom"] = v.strip()
        return
    if t == "ai-title":
        v = rec.get("aiTitle")
        if isinstance(v, str) and v.strip():
            titles["ai"] = v.strip()
        return
    if count:
        info["msg_count"] += 1
    if info["cwd"] is None and isinstance(rec.get("cwd"), str):
        info["cwd"] = rec["cwd"]
    ts = rec.get("timestamp")
    if isinstance(ts, str):
        info["last_timestamp"] = ts
    if t == "user":
        msg = rec.get("message")
        text = ""
        if isinstance(msg, dict):
            text = content_text(msg.get("content"))
        elif isinstance(msg, str):
            text = msg
        text = text.strip()
        # Skip SDK-injected XML messages (e.g. <bash>, <tool>,
        # <local-command-caveat>, <command-name>, etc.) that aren't real
        # user input.
        if text and not (len(text) > 1 and text[0] == '<' and text[1:2].isalpha()):
            if info["first_user_msg"] is None:
                info["first_user_msg"] = text
            info["last_user_msg"] = text


def _parse_session_info(jsonl: Path, project_slug: str) -> dict[str, Any] | None:
    """Read a session JSONL and extract id, cwd, messages, timestamp, title.

    Bounded + cached: reads only the head (first ``_HEAD_SCAN_BYTES``) and — for
    files larger than that — the tail (last ``_TAIL_SCAN_BYTES``), rather than
    the whole file.  A session JSONL can be hundreds of MB; scanning every one
    in full on each lobby refresh froze the UI for many seconds.  The head
    yields cwd / first user message; the latest user message comes from the
    tail.  The title comes from the authoritative incremental index
    (``_resolve_title``), not the bounded read.  ``msg_count`` is exact for
    fully-read (small) files and estimated for large ones.

    Results are cached by (mtime, size); append-only JSONLs mean an unchanged
    stat is a valid cache hit.
    """
    try:
        st = jsonl.stat()
    except OSError:
        return None

    key = str(jsonl)
    cached = _session_info_cache.get(key)
    if cached is not None and cached[0] == st.st_mtime and cached[1] == st.st_size:
        return cached[2]

    size = st.st_size
    info: dict[str, Any] = {
        "session_id": jsonl.stem,
        "project_slug": project_slug,
        "cwd": None,
        "first_user_msg": None,
        "last_user_msg": None,
        "last_timestamp": None,
        "mtime": st.st_mtime,
        "size": size,
        "msg_count": 0,
        "title": None,
        "msg_count_estimated": False,
    }
    titles: dict[str, str] = {}

    # --- Head pass: read complete lines until we cross the byte budget. ---
    head_bytes = 0
    head_count = 0
    try:
        with open_shared(jsonl, "rb") as fb:
            for raw in fb:
                head_bytes += len(raw)
                s = raw.strip()
                if s:
                    try:
                        rec = json.loads(s)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        rec = None
                    if isinstance(rec, dict):
                        head_count += 1
                        _absorb_session_record(info, rec, titles, count=True)
                if head_bytes >= _HEAD_SCAN_BYTES:
                    break
    except OSError:
        return None

    fully_read = head_bytes >= size

    # --- Tail pass: only when the head didn't already cover the whole file. ---
    if not fully_read:
        tail_recs: list[dict[str, Any]] = []
        try:
            with open_shared(jsonl, "rb") as fb:
                start = max(head_bytes, size - _TAIL_SCAN_BYTES)
                if start > 0:
                    fb.seek(start)
                    fb.readline()  # discard the (likely partial) first line
                for raw in fb:
                    s = raw.strip()
                    if not s:
                        continue
                    try:
                        rec = json.loads(s)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if isinstance(rec, dict):
                        tail_recs.append(rec)
        except OSError:
            tail_recs = []
        for rec in tail_recs:
            _absorb_session_record(info, rec, titles, count=False)
        # Estimate the total message count from the head sample's density.
        if head_count > 0 and head_bytes > 0:
            est = int(size / (head_bytes / head_count))
            info["msg_count"] = max(est, head_count)
        info["msg_count_estimated"] = True

    # Title comes from the authoritative incremental index (a rename buried
    # mid-file wouldn't be caught by the bounded head/tail read); fall back to
    # whatever the bounded scan happened to see.
    info["title"] = _resolve_title(jsonl) or titles.get("custom") or titles.get("ai")

    _session_info_cache[key] = (st.st_mtime, size, info)
    return info


# ---------------------------------------------------------------------------
# Trim marker helpers
# ---------------------------------------------------------------------------

def _is_trim_session_file(jsonl_path: Path) -> dict[str, Any] | None:
    """If this ``.jsonl`` starts with our trim marker, return the marker dict."""
    try:
        with open_shared(jsonl_path, "r", encoding="utf-8") as f:
            first = f.readline().strip()
    except OSError:
        return None
    if not first:
        return None
    try:
        obj = json.loads(first)
    except json.JSONDecodeError:
        return None
    if isinstance(obj, dict) and obj.get("type") == _TRIM_MARKER_TYPE:
        return obj
    return None


# ---------------------------------------------------------------------------
# Listing projects and sessions
# ---------------------------------------------------------------------------

def list_projects(config_dir: str | None = None) -> list[dict[str, Any]]:
    """Light-weight project listing (for session picker / REST endpoint).

    *config_dir* overrides which account's ``projects`` dir is scanned; when
    ``None`` it is the hub's account's.
    """
    projects_dir = claude_projects_dir(config_dir)
    if not projects_dir.exists():
        return []
    out: list[dict[str, Any]] = []
    for project in projects_dir.iterdir():
        if not project.is_dir():
            continue
        jsonls = list(project.glob("*.jsonl"))
        if not jsonls:
            continue
        try:
            stats = [(j, j.stat().st_mtime) for j in jsonls]
        except OSError:
            continue
        newest_mtime = max(m for _, m in stats)
        cwd: str | None = None
        try:
            newest_jsonl = max(stats, key=lambda x: x[1])[0]
            cwd = sniff_session_cwd(newest_jsonl)
        except OSError:
            pass
        out.append({
            "project_dir": str(project),
            "project_slug": project.name,
            "cwd": cwd,
            "session_count": len(jsonls),
            "newest_mtime": newest_mtime,
        })
    out.sort(key=lambda p: p["newest_mtime"], reverse=True)
    return out


def list_sessions_for_project(project_dir: Path) -> list[dict[str, Any]]:
    """Parse all sessions in a single project dir, newest first."""
    sessions: list[dict[str, Any]] = []
    for jsonl in project_dir.glob("*.jsonl"):
        if _is_trim_session_file(jsonl) is not None:
            continue
        info = _parse_session_info(jsonl, project_dir.name)
        if info is not None:
            sessions.append(info)
    sessions.sort(key=lambda s: s.get("mtime", 0.0), reverse=True)
    return sessions


# ---------------------------------------------------------------------------
# Session history — structured for the web frontend
# ---------------------------------------------------------------------------

#: Hard ceiling on a tail read, regardless of what the line-size estimate
#: suggests.  See the arithmetic in _tail_read_jsonl: without it the "tail" is
#: half the file, so a 1.4 GB transcript read 724 MB to show a screenful.
MAX_TAIL_BYTES = 32 * 1024 * 1024


def _tail_read_jsonl(
    jsonl: Path,
    max_records: int,
) -> tuple[list[tuple[int, dict[str, Any]]], int]:
    """Read the last *max_records* JSON records from a JSONL file, each with
    the byte offset its line starts at: where a tool result too long to send
    with the history is read back from when its block is opened
    (``tool_result_text``).

    For small files (< 2 MB) reads the whole thing.  For large files,
    seeks near the end and reads only the tail — avoiding the multi-second
    stall of parsing a 200+ MB file when we only need the last 2000 lines.

    Returns ``(records, total_skipped)`` -- *records* as ``(offset, record)``
    -- where *total_skipped* is a lower bound on how many records were before
    the returned window (exact for small files, approximate for tail-read
    files).
    """
    SMALL_THRESHOLD = 2 * 1024 * 1024  # 2 MB

    try:
        file_size = jsonl.stat().st_size
    except OSError:
        file_size = 0

    if file_size <= SMALL_THRESHOLD:
        # Small file — read the whole thing (fast enough).
        try:
            records = _records_from(jsonl, 0)
        except OSError:
            return [], 0
        total = len(records)
        if max_records and total > max_records:
            return records[-max_records:], total - max_records
        return records, 0

    # Large file — binary seek to approximate tail position.
    #
    # The estimate below derives the average line size *from the file size*,
    # which makes ``seek_bytes`` come out at exactly ``max_records * 4 / (
    # max_records * 8)`` = **half the file, whatever its size**:
    #
    #     1448 MB transcript -> 724 MB read      603 MB -> 302 MB
    #      588 MB transcript -> 294 MB read      ... always 50%
    #
    # That is not a tail read, and on a multi-session launch several of them
    # at once moved ~4 GB and turned a 5 s attach into 42 s.  It also missed
    # its own target: 294 MB of that file yielded 693 records against a
    # ``max_records`` of 2000, because these transcripts carry enormous tool
    # results.
    #
    # So the estimate is kept as a *lower* bound and capped absolutely.  A
    # bounded read is the point: whatever the average line turns out to be, the
    # cost of opening a session must not scale with the size of its history.
    # Fewer records than ``max_records`` is an acceptable outcome — the newest
    # ones are the ones anybody looks at, and MAX_TAIL_BYTES is chosen to cover
    # a screenful many times over even at the pathological line sizes above.
    avg_line_bytes = max(file_size // max(max_records * 8, 1), 2048)
    seek_bytes = min(max_records * avg_line_bytes * 4, file_size, MAX_TAIL_BYTES)

    try:
        records = _records_from(jsonl, file_size - seek_bytes)
    except OSError:
        return [], 0

    if max_records and len(records) > max_records:
        skipped = len(records) - max_records
        records = records[-max_records:]
    else:
        skipped = 0

    # We don't know the exact total for the seek-based path; estimate.
    if seek_bytes < file_size:
        # We skipped (file_size - seek_bytes) bytes worth of lines.
        approx_skipped_before_seek = int(
            (file_size - seek_bytes) / max(avg_line_bytes, 1)
        )
        skipped += approx_skipped_before_seek

    return records, skipped


def _records_from(jsonl: Path, start: int) -> list[tuple[int, dict[str, Any]]]:
    """The records of *jsonl* from byte *start* on -- past the line *start*
    falls in, unless it is 0 -- each as ``(offset of its line, record)``.
    A line that is no JSON object is passed over; bytes that are not UTF-8
    are read as U+FFFD.  Blocking; raises OSError."""
    records: list[tuple[int, dict[str, Any]]] = []
    with open_shared(jsonl, "rb") as fb:
        at = start
        if start:
            fb.seek(start)
            at += len(fb.readline())        # the partial line before
        for raw in fb:
            line_at, at = at, at + len(raw)
            rec = _parsed_record(raw)
            if rec is not None:
                records.append((line_at, rec))
    return records


def _parsed_record(raw: bytes) -> dict[str, Any] | None:
    """The record a transcript line *raw* holds, or None."""
    raw = raw.strip()
    if not raw:
        return None
    try:
        rec = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return None
    return rec if isinstance(rec, dict) else None


def _result_text(block: dict[str, Any]) -> str:
    """The text of a ``tool_result`` content *block* of a transcript, as the
    history shows it: its text parts (``content_text``; an image adds
    nothing), stripped."""
    inner = block.get("content")
    text = inner if isinstance(inner, str) else content_text(inner)
    return (text or "").strip()


def _block_at(jsonl: Path, offset: int, kind: str, id_field: str,
              tool_use_id: str) -> dict[str, Any] | None:
    """The content block of type *kind* whose *id_field* is *tool_use_id*,
    in the record at byte *offset* of *jsonl* -- where the history found it
    (``_tail_read_jsonl``); None if that record is not there or holds no
    such block (the file was rewritten since: from the middle of a line, the
    rest of it is no JSON object).  One line is read, never the file.
    Blocking."""
    try:
        with open_shared(jsonl, "rb") as fb:
            fb.seek(offset)
            rec = _parsed_record(fb.readline())
    except (OSError, ValueError):
        return None
    msg = rec.get("message") if rec else None
    content = msg.get("content") if isinstance(msg, dict) else None
    for block in content if isinstance(content, list) else ():
        if (isinstance(block, dict) and block.get("type") == kind
                and block.get(id_field) == tool_use_id):
            return block
    return None


def tool_result_text(jsonl: Path, offset: int, tool_use_id: str) -> str | None:
    """The text of the result of *tool_use_id*, read from the record at byte
    *offset* of *jsonl*, as the history shows it; None if it is not there
    (``_block_at``).  Blocking."""
    block = _block_at(jsonl, offset, "tool_result", "tool_use_id", tool_use_id)
    return None if block is None else _result_text(block)


def tool_result_image(jsonl: Path, offset: int, tool_use_id: str, n: int) -> bytes | None:
    """The bytes of image *n* -- its place among the image blocks
    (``result_images.sources``) -- of the result of *tool_use_id*, read from
    the record at byte *offset* of *jsonl*; None if it is not there
    (``_block_at``) or holds no such image.  Blocking."""
    block = _block_at(jsonl, offset, "tool_result", "tool_use_id", tool_use_id)
    sources = result_images.sources(block.get("content")) if block is not None else []
    return result_images.decoded(sources[n]) if 0 <= n < len(sources) else None


def tool_input_text(jsonl: Path, offset: int, tool_use_id: str) -> str | None:
    """The fields of the input of the tool call *tool_use_id* that a tab is
    not sent (``sent_input``), as the hub keeps them (``kept_input``), read
    from the record at byte *offset* of *jsonl*; None if it is not there
    (``_block_at``) or keeps none.  Blocking."""
    block = _block_at(jsonl, offset, "tool_use", "id", tool_use_id)
    if block is None:
        return None
    inp = block.get("input")
    _sent, kept = sent_input(block.get("name", "?"), inp)
    return kept_input(inp, kept) if kept else None


def last_todos_from_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The plan as of the most recent ``TodoWrite`` in *records*, or ``[]``.

    ``TodoWrite`` is the **only** tool that writes the todo list — verified
    against three live transcripts, whose tails contain ``TodoWrite`` and
    nothing else touching todos (``TaskOutput``/``TaskStop`` belong to the
    background-task system).  There is no separate "mark it done" call: each
    write carries the *entire* list, every item tagged
    ``pending`` / ``in_progress`` / ``completed``, and the strikethrough in the
    panel is that ``completed`` status being rendered.  So the last write is
    authoritative on its own, including which items are struck out, and there
    is nothing further to scan for.

    Returned verbatim, completed items included, because that is exactly what
    the panel was showing before the restart — and ``/api/todos/clear`` already
    exists for anyone who wants them gone.

    Takes records the caller has *already* read: the transcript this seeds from
    can be 600 MB and take ~40 s to walk, so a second pass over it just for
    todos would be worse than the blank panel it fixes.
    """
    todos: list[dict[str, Any]] = []
    for rec in records:
        msg = rec.get("message")
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if (isinstance(block, dict)
                    and block.get("type") == "tool_use"
                    and block.get("name") == "TodoWrite"):
                items = (block.get("input") or {}).get("todos")
                if isinstance(items, list):
                    todos = [t for t in items if isinstance(t, dict)]
    return todos


def render_session_history(
    jsonl: Path,
    *,
    max_history: int = 2000,
    agent_reports: bool = False,
) -> tuple[int, list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    """Build structured history for the frontend.

    Returns ``(message_count, messages, orphan_ids, todos)``.

    *agent_reports*: draw each report a background agent made on stopping,
    word for word, where its notification went to the model
    (--verbatim-agent-reports, :func:`agent_report_from_record`).  Without
    it a notification is not drawn: the user sees what the model made of it.

    *todos* is the plan as of the last ``TodoWrite`` in the records read — see
    :func:`last_todos_from_records`.  It rides along on this call because the
    read is the expensive part (a 600 MB transcript takes ~40 s) and doing it
    twice to recover a side-panel would cost more than the panel is worth.

    Reads the JSONL, keeps the last *max_history* records, and emits
    structured messages the frontend can render.  tool_use and
    tool_result are emitted as separate messages — the frontend pairs
    them by ``tool_use_id``.  A result too long to send whole is sent as
    ``tool_manager.sent_result`` says, with ``at``, the byte offset of its
    record, which the caller keeps, and does not send, for the tab to read
    it back from on opening its block (``tool_result_text``); a result with
    images says what they are (``images``, ``result_images.describe_source``)
    and is sent with ``at`` too, for a tab to fetch one by
    (``tool_result_image``); and a tool call whose input has fields too long
    to send, as ``sent_input`` says, with ``at`` likewise
    (``tool_input_text``).

    For large JSONL files (> 2 MB), only the tail of the file is read
    to avoid blocking for seconds on 200+ MB files.
    """
    rendered = 0

    # --- Read and truncate ---
    try:
        read, truncated = _tail_read_jsonl(jsonl, max_history)
    except OSError as e:
        return 0, [{
            "type": "system",
            "subtype": "error",
            "content": f"Failed to open {jsonl.name}: {e}",
            "is_history": True,
        }], [], []

    # --- Emit structured messages ---
    messages: list[dict[str, Any]] = []

    if truncated:
        messages.append({
            "type": "system",
            "content": f"({truncated} older messages not shown)",
            "is_history": True,
        })

    # A prompt the CLI passed to a running turn is recorded as a
    # ``queued_command`` attachment naming it (``source_uuid``) -- and, were it
    # ever also recorded as a turn of its own, it must not show twice.
    records = [rec for _at, rec in read]
    user_uuids = {r.get("uuid") for r in records
                  if r.get("type") == "user" and r.get("uuid")}

    for at, rec in read:
        t = rec.get("type")
        msg = rec.get("message")

        # --- A message relayed from another session ---
        # Recorded as a user record, so by content it reads as the user's own
        # -- which is how it was drawn: someone else's words in a "You" box.
        # The CLI stamps its provenance on the record; use that.
        origin = rec.get("origin") if t == "user" else None
        if isinstance(origin, dict) and origin.get("kind") == "peer" \
                and isinstance(msg, dict):
            body = origin.get("body")
            if not isinstance(body, str) or not body.strip():
                body = content_text(msg.get("content"))
            messages.append({
                "type": "peer_message",
                "name": origin.get("name") or origin.get("from") or "another session",
                "body": (body or "").strip(),
                "is_history": True,
            })
            rendered += 1
            continue

        # --- A background agent's report the CLI handed a running turn ---
        # Recorded as the prompt above is (--verbatim-agent-reports).
        att = rec.get("attachment") if t == "attachment" else None
        if agent_reports and isinstance(att, dict) \
                and att.get("type") == "queued_command" \
                and att.get("commandMode") == "task-notification" \
                and isinstance(att.get("prompt"), str) \
                and att.get("source_uuid") not in user_uuids:
            report = agent_report_from_text(att["prompt"].strip())
            if report is not None:
                messages.append({**report, "is_history": True})
                rendered += 1
            continue

        # --- A prompt the user sent while a turn was running ---
        # The CLI hands it to that turn instead of giving it one, and records
        # only this attachment -- no user record.  Skipping it made a message
        # the user had watched go out disappear on reload.
        if t == "attachment":
            att = rec.get("attachment")
            if isinstance(att, dict) and att.get("type") == "queued_command" \
                    and att.get("commandMode", "prompt") == "prompt" \
                    and isinstance(att.get("prompt"), str) \
                    and not (att.get("source_uuid") in user_uuids):
                text = att["prompt"].strip()
                classified = _classify_user_text(text) if text else "drop"
                if classified != "drop":
                    messages.append({
                        "type": classified,
                        "content": text,
                        "mid_turn": True,
                        "is_history": True,
                    })
                    rendered += 1
            continue

        # --- A notification the CLI carried to the next message ---
        # Its text is a ``<task-notification>``, which is otherwise not shown;
        # this one went to the model with the user's next message.
        if is_carried_notification(rec) and isinstance(msg, dict):
            messages.append({
                "type": "injected_prompt",
                "content": carried_text(rec),
                "is_history": True,
            })
            rendered += 1
            continue

        # --- A background agent's report (--verbatim-agent-reports) ---
        report = agent_report_from_record(rec) if agent_reports else None
        if report is not None:
            messages.append({**report, "is_history": True})
            rendered += 1
            continue

        # --- User messages ---
        if t == "user" and isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                text = content.strip()
                classified = _classify_user_text(text)
                # The CLI's own prompt for a turn it found cut off: nobody here
                # typed it.  Drawn as the harness's, like any injected prompt.
                if rec.get("isMeta") and text == CLI_CONTINUE_PROMPT:
                    classified = "injected_prompt"
                if classified == "drop":
                    pass  # XML wrapper / internal — don't render
                else:
                    messages.append({
                        "type": classified,  # "user" or "injected_prompt"
                        "content": text,
                        "is_history": True,
                    })
                    rendered += 1

            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    bt = block.get("type")
                    if bt == "text" and isinstance(block.get("text"), str):
                        text = block["text"].strip()
                        if text:
                            classified = _classify_user_text(text)
                            if classified == "drop":
                                continue
                            messages.append({
                                "type": classified,
                                "content": text,
                                "is_history": True,
                            })
                            rendered += 1
                    elif bt == "tool_result" and block.get("tool_use_id"):
                        text = _result_text(block)
                        is_error = bool(block.get("is_error"))
                        sent = sent_result(text)
                        images = [{"n": n, **about} for n, src
                                  in enumerate(result_images.sources(block.get("content")))
                                  if (about := result_images.describe_source(src))]
                        if images:
                            sent["images"] = images
                        if "kept" in sent or images:
                            # Read back from here when its block is opened:
                            # the hub keeps it with the history it sent.
                            sent["at"] = at
                        messages.append({
                            "type": "tool_result",
                            "tool_use_id": block["tool_use_id"],
                            **sent,
                            "is_error": is_error,
                            "size_hint": humanize_size(text),
                            "awaiting_reply": awaits_reply(text, is_error),
                            "is_history": True,
                        })

        # --- Assistant messages ---
        elif t == "assistant" and isinstance(msg, dict):
            content = msg.get("content")
            if not isinstance(content, list):
                continue
            # The CLI's placeholder after a turn it found cut off, when nothing
            # picked the turn back up.  Drawn as the model's reply, it read as
            # a refusal ("No response requested.") to a prompt nobody typed.
            if msg.get("model") == "<synthetic>" \
                    and _record_text(msg) == CLI_NO_RESPONSE:
                messages.append({
                    "type": "system",
                    "subtype": "warning",
                    "content": CUT_OFF_HISTORY_NOTE,
                    "is_history": True,
                })
                rendered += 1
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                bt = block.get("type")
                if bt == "text":
                    text = (block.get("text") or "").strip()
                    if text:
                        messages.append({
                            "type": "assistant",
                            "content": text,
                            "is_history": True,
                        })
                elif bt == "tool_use":
                    name = block.get("name", "?")
                    inp = block.get("input") or {}
                    sent, kept = sent_input(name, inp)
                    use = {
                        "type": "tool_use",
                        "name": name,
                        "input": sent,
                        "tool_use_id": block.get("id"),
                        "status": "complete",
                        "header": format_tool_header(name, inp),
                        "is_history": True,
                    }
                    if kept:
                        # Read back from here, as a long result is.
                        use["input_kept"] = kept
                        use["at"] = at
                    messages.append(use)
                elif bt == "thinking":
                    thinking_text = (block.get("thinking") or "").strip()
                    if thinking_text:
                        messages.append({
                            "type": "thinking",
                            "content": thinking_text,
                            "is_history": True,
                        })
                    elif block.get("signature"):
                        # Encrypted reasoning (opus-4-8 / opus-5 and newer):
                        # signature only, no text.  Still show the block so the
                        # replayed transcript matches what the live turn showed.
                        messages.append({
                            "type": "thinking",
                            "content": "",
                            "encrypted": True,
                            "is_history": True,
                        })
            rendered += 1

    return rendered, messages, [], last_todos_from_records(records)


# ---------------------------------------------------------------------------
# Markdown export
# ---------------------------------------------------------------------------

def render_session_markdown(jsonl: Path) -> str:
    """Convert a session JSONL transcript into readable markdown."""
    metadata: dict[str, Any] = {
        "session_id": jsonl.stem,
        "cwd": None,
        "first_ts": None,
        "last_ts": None,
        "title": title_from_jsonl(jsonl),
    }
    body: list[str] = []

    def _ts(rec: dict[str, Any]) -> str:
        ts = rec.get("timestamp")
        if isinstance(ts, str):
            if metadata["first_ts"] is None:
                metadata["first_ts"] = ts
            metadata["last_ts"] = ts
            return f" — _{ts}_"
        return ""

    with open_shared(jsonl, "rb") as f:
        for raw in f:
            rec = _parsed_record(raw)
            if rec is None:
                continue
            if metadata["cwd"] is None and isinstance(rec.get("cwd"), str):
                metadata["cwd"] = rec["cwd"]
            t = rec.get("type")
            msg = rec.get("message")
            ts_suffix = _ts(rec)

            if t == "user" and isinstance(msg, dict):
                content = msg.get("content")
                if isinstance(content, str) and content.strip():
                    body.append(f"\n## You{ts_suffix}\n\n{content.strip()}\n")
                elif isinstance(content, list):
                    for block in content:
                        if not isinstance(block, dict):
                            continue
                        bt = block.get("type")
                        if bt == "tool_result":
                            text = _result_text(block) or "(empty)"
                            body.append(
                                f"\n**Result:**\n\n```\n{text}\n```\n"
                            )
                        elif bt == "text" and isinstance(block.get("text"), str):
                            body.append(
                                f"\n## You{ts_suffix}\n\n{block['text'].strip()}\n"
                            )

            elif t == "assistant" and isinstance(msg, dict):
                content = msg.get("content")
                if not isinstance(content, list):
                    continue
                section_started = False
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    bt = block.get("type")
                    if bt == "text":
                        text = (block.get("text") or "").strip()
                        if not text:
                            continue
                        if not section_started:
                            body.append(f"\n## Claude{ts_suffix}\n")
                            section_started = True
                        body.append(f"\n{text}\n")
                    elif bt == "tool_use":
                        name = block.get("name", "?")
                        inp = block.get("input", {})
                        if not section_started:
                            body.append(f"\n## Claude{ts_suffix}\n")
                            section_started = True
                        try:
                            inp_text = json.dumps(inp, indent=2, default=str)
                        except (TypeError, ValueError):
                            inp_text = str(inp)
                        body.append(
                            f"\n**Tool: `{name}`**\n\n```json\n{inp_text}\n```\n"
                        )

    header = ["# Claude Conversation\n"]
    if metadata["title"]:
        header.append(f"- **Title:** {metadata['title']}")
    header.append(f"- **Session:** `{metadata['session_id']}`")
    if metadata["cwd"]:
        header.append(f"- **Project:** `{metadata['cwd']}`")
    if metadata["first_ts"]:
        header.append(f"- **Started:** {metadata['first_ts']}")
    if metadata["last_ts"]:
        header.append(f"- **Last activity:** {metadata['last_ts']}")
    return "\n".join(header) + "\n\n---\n" + "".join(body)


# ---------------------------------------------------------------------------
# Rolling-window trim
# ---------------------------------------------------------------------------

def _is_user_turn_start(record: dict[str, Any]) -> bool:
    """True iff this record marks the beginning of a new user turn.

    These are the only safe cut points for rolling-window trim: slicing
    mid-turn would leave tool_use blocks orphaned.
    """
    if record.get("type") != "user" or record.get("isSidechain"):
        return False
    msg = record.get("message") or {}
    content = msg.get("content", "")
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        return not any(
            isinstance(c, dict) and c.get("type") == "tool_result"
            for c in content
        )
    return False


def _rough_tokens(record: dict[str, Any]) -> int:
    """Cheap upper-bound token estimate (chars/4)."""
    msg = record.get("message")
    if not isinstance(msg, dict):
        return 0
    content = msg.get("content", "")
    if isinstance(content, str):
        return max(1, len(content) // 4)
    if isinstance(content, list):
        total = 0
        for c in content:
            try:
                total += len(json.dumps(c, default=str)) // 4
            except (TypeError, ValueError):
                total += 10
        return max(1, total)
    return 0


def _pin_key(jsonl: Path) -> str:
    """The key transcript *jsonl*'s rename pin is kept under: its path as
    ``find_session_dir`` gives it, with the project directory's name as it
    is on disk -- which a path made from the cwd (``project_dir_for_cwd``)
    can spell in another case, and Windows opens either way."""
    project = jsonl.parent
    try:
        names = [entry.name for entry in project.parent.iterdir()]
    except OSError:
        return str(jsonl)
    if project.name not in names:        # spelt otherwise than on disk
        for name in names:
            if name.lower() == project.name.lower():
                return str(project.parent / name / jsonl.name)
    return str(jsonl)


def trim_session(
    src_session_id: str,
    project_dir: Path,
    target_tokens: int,
) -> str | None:
    """Fork the tail of a session into a new JSONL at or below *target_tokens*.

    Returns the new session UUID, or ``None`` if no trim was needed.
    """
    src_path = project_dir / f"{src_session_id}.jsonl"
    if not src_path.exists():
        return None
    src_marker = _is_trim_session_file(src_path)
    root_session_id = (
        src_marker.get("rootSessionId") if src_marker else src_session_id
    )

    records: list[dict[str, Any]] = []
    try:
        with open_shared(src_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict) and obj.get("type") == _TRIM_MARKER_TYPE:
                    continue
                records.append(obj)
    except OSError:
        return None
    if not records:
        return None

    transcript = [r for r in records if not r.get("isSidechain")]
    turn_starts = [i for i, r in enumerate(transcript) if _is_user_turn_start(r)]
    if len(turn_starts) < 2:
        return None

    total_tokens = sum(_rough_tokens(r) for r in transcript)
    if total_tokens <= target_tokens:
        return None

    cut_idx: int | None = None
    for ts in reversed(turn_starts):
        tail = sum(_rough_tokens(transcript[i]) for i in range(ts, len(transcript)))
        if tail <= target_tokens:
            cut_idx = ts
        else:
            break
    if cut_idx is None:
        cut_idx = turn_starts[-1]

    kept = transcript[cut_idx:]
    if not kept:
        return None

    new_session_id = str(uuid_mod.uuid4())
    uuid_map: dict[str, str] = {}
    for r in kept:
        if "uuid" in r:
            uuid_map[r["uuid"]] = str(uuid_mod.uuid4())

    output_lines: list[str] = []
    output_lines.append(
        json.dumps(
            {
                "type": _TRIM_MARKER_TYPE,
                "sessionId": new_session_id,
                "previousSessionId": src_session_id,
                "rootSessionId": root_session_id,
                "createdAt": time.time(),
            },
            separators=(",", ":"),
        )
    )
    # The session's permission mode, its last, ahead of the kept turns, as
    # the CLI starts from it; and its chosen name after them, where a rename
    # is appended and the CLI looks for it -- without it, the trimmed session
    # comes up under an auto name, which other sessions address it by.  The
    # name is the one the hub reads (read_human_title): the file's last custom
    # title that says one, with the rename pin over it, as the last can be a
    # stale one the CLI stamped again.  From the records read above, not the
    # file again: it can run to hundreds of MB.
    mode = next((dict(m, sessionId=new_session_id) for m in reversed(records)
                 if m.get("type") == "permission-mode"), None)
    if mode is not None:
        output_lines.append(json.dumps(mode, separators=(",", ":")))
    raw = next((m["customTitle"].strip() for m in reversed(records)
                if m.get("type") == "custom-title"
                and isinstance(m.get("customTitle"), str) and m["customTitle"].strip()),
               None)
    name = _apply_rename_pin(_pin_key(src_path), raw)
    title = None if not name else json.dumps(
        {"type": "custom-title", "customTitle": name, "sessionId": new_session_id},
        separators=(",", ":"))

    prev_new_uuid: str | None = None
    for i, r in enumerate(kept):
        new = dict(r)
        orig_uuid = r.get("uuid")
        if orig_uuid and orig_uuid in uuid_map:
            new["uuid"] = uuid_map[orig_uuid]
        orig_parent = r.get("parentUuid")
        if i == 0:
            new["parentUuid"] = None
        elif orig_parent and orig_parent in uuid_map:
            new["parentUuid"] = uuid_map[orig_parent]
        else:
            new["parentUuid"] = prev_new_uuid
        new["sessionId"] = new_session_id
        new["isSidechain"] = False
        for key in ("forkedFrom", "logicalParentUuid"):
            new.pop(key, None)
        output_lines.append(json.dumps(new, separators=(",", ":")))
        prev_new_uuid = new.get("uuid") or prev_new_uuid
    if title is not None:
        output_lines.append(title)

    dest = project_dir / f"{new_session_id}.jsonl"
    try:
        with open(dest, "w", encoding="utf-8") as f:
            f.write("\n".join(output_lines) + "\n")
    except OSError:
        return None

    if src_marker is not None:
        try:
            src_path.unlink()
        except OSError:
            pass
    return new_session_id
