"""Texts the hub keeps on disk and gives a tab only when it asks.

What a tab is sent as things happen, and when it attaches, has to stay small
whatever the session does: the hub keeps in memory, and sends, only what is
drawn at once, and the rest is here, read when the user opens it.  The first
user is the background panel: of each background agent the hub keeps only
its latest text, cut to its row's three lines, and counts
(``tool_manager.keep_agent_text``); every text it said, whole, is here, and a
row's list reads it a page at a time.  The store is not the agents': any
list of texts of a session can be kept in it, by a *kind* of its own.

Layout: one directory per session State (``for_state``), under the hub's
state directory; in it a directory per kind, and in that one JSON-lines file
per key -- for ``"agent"``, the Agent tool use that started the agent.  Each
line is one text: ``n``, its number, rising through the file; ``text``; and
whatever else the kind keeps of it (an agent's ``tools``, the tool calls
before it).  A tab is sent a text's ``n`` as it happens, so what it already
has and what a page brings are told apart by it.

Reading (``page``): the newest texts numbered below ``before`` that fit in
``PAGE_CHARS``, read back from the end of the file a chunk at a time, or from
where the last page stopped (``cursor``), so a page costs what it holds, not
what was said after it.  A single text longer than a page comes cut, saying by
how much (``cut``); ``whole`` reads that one text, on the user's asking.  Each
is an answer to one request, never a WebSocket broadcast.

Lifetime: the State's.  ``drop`` forgets a key (a dismissed row), ``drop_kind``
a kind (``/clear``, ``/bg-agent-messages off``), ``drop_all`` the State's
directory (its runtime's teardown), and ``clean_stale`` at the hub's start the
directories of hubs no longer running: a hub restart keeps none of a session's
State, so nothing reads them.

Everything runs on one worker thread (``_IO``), in the order it is asked for:
a read asked for after an append sees it, a delete comes after the appends
before it, and nothing here holds up the event loop.

Why the hub's own file for an agent's texts, and not the CLI's.  Measured
against Claude Code 2.1.321 on 2026-12-16: the CLI keeps each subagent's
transcript at ``<account>/projects/<cwd>/<session id>/subagents/agent-<task
id>.jsonl``, beside a ``.meta.json`` naming the Agent tool use that started
it, and the task's temporary ``output_file`` is a hard link to it; it
outlives the session and the temporary file.  But it is the CLI's storage,
laid out as one version lays it out (an older ``.meta.json`` here names no
tool use); it is mostly tool results -- one agent's ran to 6.6 MB, of
screenshots -- so a page of an agent's words would mean reading megabytes
back; and its records are not numbered as the hub numbers what a tab was
sent, so a page could not be told from what the tab has.  This store holds
exactly what the row showed, numbered as the tab has it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any


log = logging.getLogger(__name__)

#: The one thread every read, write and delete here runs on, in order.
_IO = ThreadPoolExecutor(max_workers=1, thread_name_prefix="text-store")

#: How much a page reads back at a time.
_CHUNK = 64 * 1024

#: The most text one page carries, in characters: what one answer to a tab
#: holds, so that it is parsed and drawn without a pause however much was
#: said.  It holds several times what an open list shows at once (the
#: background panel's is at most 40% of the window's height, styles.css
#: ``.agent-log``: about a hundred lines of a hundred characters), so a second
#: page is seldom needed; and it is what the hub sent of one agent before this
#: store, which drew without complaint.  It decides how often "load earlier"
#: is clicked, never what is kept.
PAGE_CHARS = 64 * 1024

_EMPTY = {"items": [], "more": False, "cursor": 0}

#: The kind a background agent's texts are kept as, keyed by the Agent tool
#: use that started it (tool_manager.keep_agent_text).
AGENT_TEXTS = "agent"


def root() -> Path:
    """Where the hub keeps these: in its state directory, one directory per
    State, named for the hub's pid (``clean_stale``)."""
    import session                  # here: session imports state, which imports this
    return session._orch2_state_dir() / "texts"


def _name(word: str) -> str:
    """*word* -- a kind, or a key such as a tool use id (letters, digits and
    ``_``) -- as a file name: anything else is replaced, so that none names a
    path outside its directory."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", word) or "_"


class TextStore:
    """The texts of one State, in *directory*."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def path(self, kind: str, key: str) -> Path:
        return self.directory / _name(kind) / (_name(key) + ".jsonl")

    # -- Blocking: run on _IO only ------------------------------------------

    def append_now(self, kind: str, key: str, line: dict[str, Any]) -> None:
        """Add *line* (``n``, ``text``, and what else the kind keeps) to the
        texts of *key*."""
        data = (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8")
        path = self.path(kind, key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "ab") as f:
                f.write(data)
        except OSError:
            # What is in memory is still shown; a page lacks this one.
            log.warning("text store: could not keep %s %s of %s", kind,
                        line.get("n"), key, exc_info=True)

    def page_now(self, kind: str, key: str, before: int | None,
                 cursor: int | None, budget: int = PAGE_CHARS) -> dict[str, Any]:
        """The newest texts of *key* numbered below *before* (all, for None)
        that fit in *budget* characters, oldest first: ``items`` (each line
        as kept, its ``text`` cut by ``cut`` characters -- only ever a
        single text longer than the budget), ``more`` (whether there are
        earlier ones), and ``cursor``, where the oldest of them starts in the
        file.  The next page passes that back, with the oldest's ``n`` as
        *before*, and is read from there rather than from the end; a cursor
        that is not where a line starts is not used."""
        try:
            f = open(self.path(kind, key), "rb")
        except OSError:
            return dict(_EMPTY)
        with f:
            end = size = f.seek(0, os.SEEK_END)
            if (isinstance(cursor, int) and not isinstance(cursor, bool)
                    and 0 <= cursor < size and _at_line_start(f, cursor)):
                end = cursor
            items: list[dict[str, Any]] = []
            used = 0
            oldest = end
            more = False
            for start, raw in _lines_before(f, end):
                item = _parsed(raw)
                if item is None or (before is not None and item["n"] >= before):
                    oldest = start
                    continue
                text = item["text"]
                if items and used + len(text) > budget:
                    more = True
                    break
                cut = max(0, len(text) - budget)
                items.append({**item, "text": text[:len(text) - cut], "cut": cut})
                used += len(text) - cut
                oldest = start
        items.reverse()
        return {"items": items, "more": more, "cursor": oldest}

    def whole_now(self, kind: str, key: str, n: int) -> str | None:
        """Text *n* of *key*, whole; None if it is not kept."""
        try:
            f = open(self.path(kind, key), "rb")
        except OSError:
            return None
        with f:
            for _start, raw in _lines_before(f, f.seek(0, os.SEEK_END)):
                item = _parsed(raw)
                if item is None or item["n"] > n:
                    continue
                return item["text"] if item["n"] == n else None
        return None

    def drop_now(self, kind: str, key: str) -> None:
        """Forget the texts of *key*."""
        try:
            self.path(kind, key).unlink(missing_ok=True)
        except OSError:
            log.warning("text store: could not delete %s",
                        self.path(kind, key), exc_info=True)

    def drop_kind_now(self, kind: str) -> None:
        """Forget every text of *kind*."""
        shutil.rmtree(self.directory / _name(kind), ignore_errors=True)

    def drop_all_now(self) -> None:
        """Forget every text the State kept."""
        shutil.rmtree(self.directory, ignore_errors=True)


def _at_line_start(f: Any, offset: int) -> bool:
    """Whether *offset* in *f* is where a line starts."""
    if offset == 0:
        return True
    f.seek(offset - 1)
    return f.read(1) == b"\n"


def _lines_before(f: Any, end: int):
    """Each line of *f* before byte *end* -- a line's start, or the end of
    the file -- newest first, as ``(offset, bytes)`` without its line break,
    read back from *end* a chunk at a time.  The last, if an append was cut
    short before its break, comes without its last byte: it is no text
    either way (``_parsed``)."""
    pos = end
    buf = b""                  # the bytes from pos on, not yet yielded
    while True:
        # The break before buf's last line, which tells where it starts.
        cut = buf.rfind(b"\n", 0, len(buf) - 1)
        if cut < 0 and pos > 0:
            step = min(_CHUNK, pos)
            pos -= step
            f.seek(pos)
            buf = f.read(step) + buf
            continue
        if not buf:
            return
        yield pos + cut + 1, buf[cut + 1:-1]
        buf = buf[:cut + 1]


def _parsed(raw: bytes) -> dict[str, Any] | None:
    """The text a line holds, as kept, or None for one that is not one."""
    try:
        item = json.loads(raw)
    except ValueError:
        return None
    if (not isinstance(item, dict) or not isinstance(item.get("n"), int)
            or not isinstance(item.get("text"), str)):
        return None
    return item


# -- A State's store -----------------------------------------------------------

def for_state(state: Any) -> TextStore:
    """*state*'s store, made the first time it is needed: a directory of its
    own under ``root()``, named for this hub's pid."""
    store = getattr(state, "text_store", None)
    if store is None:
        store = TextStore(root() / f"{os.getpid()}-{uuid.uuid4().hex[:12]}")
        state.text_store = store
    return store


def _queue(fn: Any, *args: Any) -> None:
    """Run *fn* on the store's thread, after what was asked before; not
    waited for, and its failure logged, not raised."""
    def run() -> None:
        try:
            fn(*args)
        except Exception:
            log.warning("text store: %s failed", getattr(fn, "__name__", fn),
                        exc_info=True)
    _IO.submit(run)


def append(state: Any, kind: str, key: str, line: dict[str, Any]) -> None:
    """Keep *line*, a text of *key*'s, for *state*."""
    _queue(for_state(state).append_now, kind, key, line)


def drop(state: Any, kind: str, key: str) -> None:
    """Forget what *state* keeps of *key*."""
    store = getattr(state, "text_store", None)
    if store is not None:
        _queue(store.drop_now, kind, key)


def drop_kind(state: Any, kind: str) -> None:
    """Forget every text of *kind* *state* keeps."""
    store = getattr(state, "text_store", None)
    if store is not None:
        _queue(store.drop_kind_now, kind)


def drop_all(state: Any) -> None:
    """Forget everything *state* keeps: it is gone."""
    store = getattr(state, "text_store", None)
    if store is not None:
        _queue(store.drop_all_now)


async def page(state: Any, kind: str, key: str, before: int | None,
               cursor: int | None) -> dict[str, Any]:
    """``TextStore.page_now`` for *state*, off the event loop."""
    store = getattr(state, "text_store", None)
    if store is None:
        return dict(_EMPTY)
    return await asyncio.get_running_loop().run_in_executor(
        _IO, store.page_now, kind, key, before, cursor)


async def whole(state: Any, kind: str, key: str, n: int) -> str | None:
    """``TextStore.whole_now`` for *state*, off the event loop."""
    store = getattr(state, "text_store", None)
    if store is None:
        return None
    return await asyncio.get_running_loop().run_in_executor(
        _IO, store.whole_now, kind, key, n)


def flush() -> None:
    """Return once everything asked of the store so far is done."""
    _IO.submit(lambda: None).result()


def _pid_of(name: str) -> int | None:
    pid, sep, _rest = name.partition("-")
    return int(pid) if sep and pid.isdigit() else None


def clean_stale() -> int:
    """Delete the directories of hubs that are no longer running, and any
    named for this process's pid, which it has not made yet: a hub that ran
    before under the same pid.  Returns how many went.  Blocking."""
    import psutil
    here = root()
    if not here.is_dir():
        return 0
    gone = 0
    for path in here.iterdir():
        pid = _pid_of(path.name)
        if pid is None or (pid != os.getpid() and psutil.pid_exists(pid)):
            continue
        shutil.rmtree(path, ignore_errors=True)
        gone += 1
    return gone
