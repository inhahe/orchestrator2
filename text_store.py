"""Texts the hub keeps on disk and gives a tab only when it asks.

What a tab is sent as things happen, and when it attaches, has to stay small
whatever the session does: the hub keeps in memory, and sends, only what is
drawn at once, and the rest is here, read when the user opens it.  The first
user is the background panel: of each background agent the hub keeps only
its latest text, cut to its row's three lines, and counts
(``tool_manager.keep_agent_text``); every text it said, whole, is here, and a
row's list reads it a page at a time.  The second is the chat: a tool's
result, or a finished background task's output, too long to send with the
line that shows it is kept here, and its collapsed block reads it when it is
opened -- and so are a tool call's long input fields, and the images in a
tool's result.  The store is neither's: anything of a session can be kept in
it, by a *kind* of its own.

Layout: one directory per session State (``for_state``), under the hub's
state directory; in it a directory per kind, and in that one JSON-lines file
per key -- for ``"agent"``, the Agent tool use that started the agent.  A key
is either of two shapes:

* **a list of texts** (``append``; an agent's): each line one text, ``n``
  its number, rising through the file; ``text``; and whatever else the kind
  keeps of it (an agent's ``tools``, the tool calls before it).  A tab is
  sent a text's ``n`` as it happens, so what it already has and what a page
  brings are told apart by it.
* **one text, a document** (``put``; a tool's result): written whole at
  once, a line a page of it (``pieces``), each with ``rest``, how many
  characters come after it.
* **a blob** (``put_bytes``; an image in a tool's result): its bytes, in a
  ``.bin`` file, read back whole (``read_bytes``).  Counted apart from the
  documents, within a bound of their own.

Reading a list (``page``): the newest texts numbered below ``before`` that fit
in ``PAGE_CHARS``, read back from the end of the file a chunk at a time, or
from where the last page stopped (``cursor``), so a page costs what it holds,
not what was said after it.  A single text longer than a page comes cut,
saying by how much (``cut``); ``whole`` reads that one text, on the user's
asking.  Reading a document (``read``): its next page from the start, from
where the last stopped (``cursor``) -- or, for one this store does not keep,
from wherever the caller says it is (a tool result in the session's
transcript, ``page_of``).  Each is an answer to one request, never a
WebSocket broadcast.

Lifetime: the State's.  ``drop`` forgets a key (a dismissed row), ``drop_kind``
a kind (``/bg-agent-messages off``, and ``/clear`` an agent's), ``drop_all``
the State's directory (its runtime's teardown), and ``clean_stale`` at the
hub's start the directories of hubs no longer running: a hub restart keeps
none of a session's State, so nothing reads them.  ``/clear`` keeps the
documents: the chat it leaves on screen still opens its blocks.  Of them a
store keeps the newest ``DOCUMENTS_KEPT_BYTES``, and of its blobs the newest
``BLOBS_KEPT_BYTES``.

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
from collections import OrderedDict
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
#: page is seldom needed.  It decides how often "load earlier" is clicked,
#: never what is kept.  A document comes a page at a time too: of 87,522
#: tool results in 14 of this machine's largest transcripts (2026-12-17),
#: the longest held 70,075 characters and 99.9% fewer than 24,012, so all but
#: a handful open in one page, and the rest say "load more".
PAGE_CHARS = 64 * 1024

#: A line as ``append_now`` writes it begins with its number: read from
#: there, a line need not be parsed to be passed over.
_LEADING_N = re.compile(rb'\{"n": (-?\d+),')

_EMPTY = {"items": [], "more": False, "cursor": 0}

#: The most a State's store keeps of its documents (tool results and inputs,
#: and task outputs), in bytes on disk; past it the oldest go, and a block
#: still showing one says the hub keeps it no longer.  A tab keeps no more
#: than 2,000 messages; the 20,400 results longer than RESULT_SENT_CHARS of
#: the 87,522 measured averaged 3,500 characters, so this keeps some 18,000
#: of the newest, many times what a tab can still show.  The same text is in
#: the transcript: one sent with a reloaded history is read from there.
DOCUMENTS_KEPT_BYTES = 64 * 1024 * 1024

#: The same for its blobs, the images in tool results, counted apart so that
#: a session that takes many screenshots never pushes a text out (review,
#: 2026-12-17: counted together, 340 screenshots took all 64 MB).  At the
#: 196 KB the 2,041 measured averaged, some 680 of the newest.
BLOBS_KEPT_BYTES = 128 * 1024 * 1024

#: The kind a background agent's texts are kept as, keyed by the Agent tool
#: use that started it (tool_manager.keep_agent_text).
AGENT_TEXTS = "agent"

#: The kind a tool's result is kept as when it is too long to send with the
#: line that shows it, keyed by the tool use (tool_manager.sent_result).
TOOL_RESULTS = "result"

#: The kind a finished background task's output is kept as when it is too
#: long to send with its line in the chat -- and its summary, likewise --
#: keyed for that one ending (tool_manager.task_end_texts).
TASK_OUTPUTS = "output"

#: The kind a tool call's long input fields are kept as, keyed by the tool
#: use: one document, a JSON object of them (tool_manager.kept_input).
TOOL_INPUTS = "input"

#: The kind an image in a tool's result is kept as: its bytes, a *blob*
#: (``put_bytes``), keyed by the tool use and its place among the result's
#: images (result_images.key).
RESULT_IMAGES = "image"

#: The kinds kept as blobs, not as lines of JSON.
_BLOBS = frozenset({RESULT_IMAGES})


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


class _Ledger:
    """What a store keeps of one sort, by (kind, key), the oldest first, and
    how many bytes on disk in all; the newest *bound* bytes are kept."""

    def __init__(self, bound: str) -> None:
        self.entries: OrderedDict[tuple[str, str], int] = OrderedDict()
        self.bytes = 0
        self.bound = bound              # the name of the module's constant


class TextStore:
    """The texts of one State, in *directory*.  *closed* once the State is
    gone (``drop_all``): nothing is written after.  Of its documents it keeps
    the newest ``DOCUMENTS_KEPT_BYTES``, and of its blobs the newest
    ``BLOBS_KEPT_BYTES``, each counted apart so that screenshots never push a
    text out (``documents``, ``blobs``; touched on ``_IO`` only)."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.closed = False
        self.documents = _Ledger("DOCUMENTS_KEPT_BYTES")
        self.blobs = _Ledger("BLOBS_KEPT_BYTES")

    def path(self, kind: str, key: str) -> Path:
        suffix = ".bin" if kind in _BLOBS else ".jsonl"
        return self.directory / _name(kind) / (_name(key) + suffix)

    # -- Blocking: run on _IO only ------------------------------------------

    def append_now(self, kind: str, key: str, line: dict[str, Any]) -> None:
        """Add *line* (``n``, ``text``, and what else the kind keeps) to the
        texts of *key*."""
        if self.closed:
            return
        if isinstance(line.get("text"), str):
            line = {**line, "text": _well_formed(line["text"])}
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
                n = _n_of(raw)
                item = (None if n is None or (before is not None and n >= before)
                        else _parsed(raw))
                if item is None:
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

    def put_now(self, kind: str, key: str, text: str) -> None:
        """Keep *text* as the one text of *key* -- a document, read from its
        start (``read_now``) -- in place of any kept for it before: a line a
        page of it (``pieces``)."""
        if self.closed:
            return
        self._keep_now(kind, key, "".join(json.dumps(line, ensure_ascii=False) + "\n"
                                          for line in pieces(text)).encode("utf-8"))

    def put_bytes_now(self, kind: str, key: str, data: Any) -> None:
        """Keep *data* as the blob *key* of *kind* (one of ``_BLOBS``), in
        place of any kept for it before: read back whole (``bytes_now``).
        *data* is the bytes, or what makes them (None: nothing to keep) --
        an image's decoding, done here rather than on the event loop."""
        if self.closed:
            return
        if callable(data):
            data = data()
        if data is not None:
            self._keep_now(kind, key, data)

    def _keep_now(self, kind: str, key: str, data: bytes) -> None:
        """Write *data* as what *key* of *kind* keeps -- a document's lines,
        or a blob -- counted in its ledger, the oldest of which go past its
        bound."""
        path = self.path(kind, key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        except OSError:
            log.warning("text store: could not keep %s %s", kind, key, exc_info=True)
            return
        ledger = self.blobs if kind in _BLOBS else self.documents
        ledger.bytes += len(data) - ledger.entries.pop((kind, key), 0)
        ledger.entries[(kind, key)] = len(data)
        bound = globals()[ledger.bound]
        while ledger.bytes > bound and len(ledger.entries) > 1:
            (old_kind, old_key), _size = next(iter(ledger.entries.items()))
            self.drop_now(old_kind, old_key)

    def bytes_now(self, kind: str, key: str) -> bytes | None:
        """The blob *key* of *kind*, whole; None if it is not kept."""
        try:
            return self.path(kind, key).read_bytes()
        except OSError:
            return None

    def read_now(self, kind: str, key: str, after: int,
                 cursor: int | None) -> dict[str, Any] | None:
        """The page of the document *key* (``put_now``) after its piece
        numbered *after* (-1 for its start), as ``page_of`` gives one; read
        from *cursor*, where the piece before it ended, else from the file's
        start.  (Read from the middle of a line, the rest of it is no JSON
        object, and is passed over.)  None if it is not kept."""
        try:
            f = open(self.path(kind, key), "rb")
        except OSError:
            return None
        with f:
            size = f.seek(0, os.SEEK_END)
            start = 0
            if (isinstance(cursor, int) and not isinstance(cursor, bool)
                    and 0 < cursor <= size):
                start = cursor
            f.seek(start)
            for raw in f:
                start += len(raw)
                item = _parsed(raw.rstrip(b"\n"))
                if item is not None and item["n"] > after:
                    more = item.get("rest", 0) > 0
                    return {"items": [item], "more": more,
                            "rest": item.get("rest", 0), "cursor": start}
        return {"items": [], "more": False, "rest": 0, "cursor": size}

    def whole_now(self, kind: str, key: str, n: int) -> str | None:
        """Text *n* of *key*, whole; None if it is not kept."""
        try:
            f = open(self.path(kind, key), "rb")
        except OSError:
            return None
        with f:
            for _start, raw in _lines_before(f, f.seek(0, os.SEEK_END)):
                at = _n_of(raw)
                if at is None or at > n:
                    continue
                item = _parsed(raw) if at == n else None
                return item["text"] if item else None
        return None

    def drop_now(self, kind: str, key: str) -> None:
        """Forget the texts of *key*."""
        ledger = self.blobs if kind in _BLOBS else self.documents
        ledger.bytes -= ledger.entries.pop((kind, key), 0)
        try:
            self.path(kind, key).unlink(missing_ok=True)
        except OSError:
            log.warning("text store: could not delete %s",
                        self.path(kind, key), exc_info=True)

    def drop_kind_now(self, kind: str) -> None:
        """Forget every text of *kind*: a list's (``documents`` counts none)."""
        shutil.rmtree(self.directory / _name(kind), ignore_errors=True)

    def drop_all_now(self) -> None:
        """Forget every text the State kept."""
        shutil.rmtree(self.directory, ignore_errors=True)


def _well_formed(text: str) -> str:
    """*text* as UTF-8 can carry it: a lone surrogate -- half of a pair, from
    a ``\\ud83d`` escape the CLI cut an output in the middle of -- becomes
    U+FFFD, as a browser shows one.  Kept or answered as it is, it could be
    neither written nor sent (``UnicodeEncodeError``)."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return re.sub("[\ud800-\udfff]", "\N{REPLACEMENT CHARACTER}", text)
    return text


def _pages_in(text: str) -> int:
    """How many pages the document *text* is read in: an empty one is one."""
    return max(1, -(-len(text) // PAGE_CHARS))


def _piece(text: str, n: int) -> dict[str, Any]:
    """Page *n* of the document *text*: ``n``, ``text``, at most
    ``PAGE_CHARS`` characters of it, and ``rest``, how many come after it."""
    at = n * PAGE_CHARS
    end = at + PAGE_CHARS
    return {"n": n, "text": text[at:end], "rest": max(0, len(text) - end)}


def pieces(text: str) -> list[dict[str, Any]]:
    """*text* as the pages a document is read in (``_piece``)."""
    text = _well_formed(text)
    return [_piece(text, n) for n in range(_pages_in(text))]


def page_of(text: str, after: int) -> dict[str, Any]:
    """The page of the document *text*, not kept here but read from where it
    is (a tool result in a session's transcript), after its piece numbered
    *after*: ``items`` (that piece, or none past the end), ``more`` and
    ``rest`` (whether characters come after it, and how many), as
    ``read_now`` gives a kept one's."""
    text = _well_formed(text)
    n = max(after + 1, 0)
    if n >= _pages_in(text):
        return {"items": [], "more": False, "rest": 0, "cursor": None}
    item = _piece(text, n)
    return {"items": [item], "more": item["rest"] > 0, "rest": item["rest"],
            "cursor": None}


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
            # Chunks back to the next break, joined once: a long line read
            # back is copied once, not once a chunk.
            chunks = []
            while pos > 0:
                step = min(_CHUNK, pos)
                pos -= step
                f.seek(pos)
                chunks.append(f.read(step))
                if b"\n" in chunks[-1]:
                    break
            buf = b"".join(reversed(chunks)) + buf
            continue
        if not buf:
            return
        yield pos + cut + 1, buf[cut + 1:-1]
        buf = buf[:cut + 1]


def _n_of(raw: bytes) -> int | None:
    """The number of the text line *raw* holds: from its start, as
    ``append_now`` writes it, else parsed; None for no text."""
    m = _LEADING_N.match(raw)
    if m:
        return int(m.group(1))
    item = _parsed(raw)
    return item["n"] if item else None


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

def _this_hub() -> str:
    """What names this process's directories: its pid and when it started,
    so that a later process given the same pid is not taken for it."""
    import psutil
    return f"{os.getpid()}-{int(psutil.Process().create_time())}"


def for_state(state: Any) -> TextStore:
    """*state*'s store, made the first time it is needed: a directory of its
    own under ``root()``, named for this hub (``_this_hub``)."""
    store = getattr(state, "text_store", None)
    if store is None:
        store = TextStore(root() / f"{_this_hub()}-{uuid.uuid4().hex[:12]}")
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
    """Forget everything *state* keeps: it is gone.  Its store closes at
    once, so an append still on its way -- a text the bridge handles while it
    stops -- does not make the directory again."""
    store = getattr(state, "text_store", None)
    if store is not None:
        store.closed = True
        _queue(store.drop_all_now)


async def page(state: Any, kind: str, key: str, before: int | None,
               cursor: int | None) -> dict[str, Any]:
    """``TextStore.page_now`` for *state*, off the event loop."""
    store = getattr(state, "text_store", None)
    if store is None:
        return dict(_EMPTY)
    return await asyncio.get_running_loop().run_in_executor(
        _IO, store.page_now, kind, key, before, cursor)


def put(state: Any, kind: str, key: str, text: str) -> None:
    """Keep *text*, a document, as the text of *key* for *state*."""
    _queue(for_state(state).put_now, kind, key, text)


async def read(state: Any, kind: str, key: str, after: int, cursor: int | None,
               elsewhere: Any = None) -> dict[str, Any] | None:
    """The page of the document *key* after its piece *after*, off the event
    loop: kept by *state* (``TextStore.read_now``), else read by
    *elsewhere*, a blocking function giving the whole text or None, for one
    kept where it was written (a transcript).  None if neither has it."""
    store = getattr(state, "text_store", None)

    def run() -> dict[str, Any] | None:
        page = None if store is None else store.read_now(kind, key, after, cursor)
        if page is None and elsewhere is not None:
            text = elsewhere()
            page = None if text is None else page_of(text, after)
        return page
    return await asyncio.get_running_loop().run_in_executor(_IO, run)


def put_bytes(state: Any, kind: str, key: str, data: Any) -> None:
    """Keep *data*, a blob, as *key* of *kind* for *state*: its bytes, or
    what makes them, run on the store's thread (``TextStore.put_bytes_now``)."""
    _queue(for_state(state).put_bytes_now, kind, key, data)


async def read_bytes(state: Any, kind: str, key: str,
                     elsewhere: Any = None) -> bytes | None:
    """The blob *key* of *kind*, off the event loop: kept by *state*
    (``TextStore.bytes_now``), else read by *elsewhere*, a blocking function
    giving it or None, for one kept where it was written (a transcript).
    None if neither has it."""
    store = getattr(state, "text_store", None)

    def run() -> bytes | None:
        data = None if store is None else store.bytes_now(kind, key)
        if data is None and elsewhere is not None:
            data = elsewhere()
        return data
    return await asyncio.get_running_loop().run_in_executor(_IO, run)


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


def _running(name: str) -> bool | None:
    """Whether the hub a directory *name* (``<pid>-<start>-<id>``) is named
    for is running: a process of that pid, started then.  None for a name
    that is not a hub's."""
    import psutil
    pid, start, _rest = (name.split("-", 2) + ["", ""])[:3]
    if not (pid.isdigit() and start.isdigit()):
        return None
    try:
        return int(psutil.Process(int(pid)).create_time()) == int(start)
    except (psutil.Error, ValueError, OverflowError):
        return False


def clean_stale() -> int:
    """Delete the directories of hubs that are no longer running: a hub
    restart keeps none of its sessions' States, so nothing reads them.  A
    running hub's, this one's among them, are left.  Returns how many went.
    Blocking."""
    here = root()
    if not here.is_dir():
        return 0
    gone = 0
    for path in here.iterdir():
        if _running(path.name) is False:
            shutil.rmtree(path, ignore_errors=True)
            gone += 1
    return gone
