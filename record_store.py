"""One small JSON record per session, kept by the hub across its restarts.

The mechanics shared by the hub's per-session schedules -- a loop's wakeup
(``wakeup_store``) and a resume after a usage limit (``limit_resume``): where a
record lives, writing it atomically, reading it back only into the session that
wrote it, and moving it when the session's id changes.

**A record is keyed by the session's directory and id, and must sit in its own
slot.**  A record found under another session's name has been moved or edited,
and acting on it would run a turn in the wrong conversation, so it is ignored.
What a record *means*, and whether one is still good, is the caller's to say
(*valid*).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from file_replace import open_retrying, remove, write_whole


def _sanitize(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]", "-", s)


def _read(path: Path) -> Any:
    """What the record file *path* holds, parsed; None when there is none
    there or it is not JSON -- an empty file, which a removal Windows
    refused leaves (file_replace.remove), among them.  A read Windows
    refuses for a moment -- a virus scanner holding the record, a rename
    over it under way -- is tried again (open_retrying), off an event loop
    only: read as none, a wakeup or a resume is dropped.  A write or a
    clear this hub has asked for is read as made, landed or not."""
    try:
        with open_retrying(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class RecordStore:
    """The records in the directory *dir_fn* names, each judged by *valid*.

    *dir_fn* is called each time rather than once, so the directory follows
    the account the hub adopts at its start, and a test can point it
    elsewhere.
    """

    def __init__(self, dir_fn: Callable[[], Path],
                 valid: Callable[[Any], bool]) -> None:
        self._dir_fn = dir_fn
        self._valid = valid

    def path_for(self, cwd: str, session_id: str) -> Path:
        """The file for *session_id* in *cwd*."""
        try:
            resolved = str(Path(cwd).resolve(strict=False))
        except OSError:
            resolved = cwd
        return self._dir_fn() / f"{_sanitize(resolved)}__{_sanitize(session_id)}.json"

    def save(self, cwd: str, session_id: str, fields: dict[str, Any]) -> None:
        """Write *fields* as the record for *session_id* in *cwd*, replacing
        any.  ``cwd``, ``session_id`` and ``saved_at`` are added.  Through
        the record's lane (file_replace.write_whole): in order with its
        clears, and on an event loop, not waited for.  Failures are logged
        there and swallowed: keeping a record must never break what it
        records."""
        data = json.dumps({**fields, "cwd": cwd, "session_id": session_id,
                           "saved_at": time.time()})
        try:
            write_whole(self.path_for(cwd, session_id), data.encode("utf-8"))
        except OSError:
            pass

    def load(self, cwd: str, session_id: str | None) -> dict | None:
        """The record for *session_id* in *cwd*, if there is a valid one.
        Called on an event loop, a read Windows refuses for a moment is not
        waited out (``_read``): the hub reads in a worker thread where it
        can."""
        if not session_id:
            return None
        rec = _read(self.path_for(cwd, session_id))
        return rec if rec is not None and self._valid(rec) else None

    def clear(self, cwd: str, session_id: str | None) -> None:
        """Forget the record for *session_id* in *cwd*, if there is one:
        through its lane (file_replace.remove), in order with its writes,
        a refusal waited out off the event loop, and -- refused for good --
        emptied in place, which no reader takes for a record.  Never acted
        on again by this hub from the moment it is asked."""
        if not session_id:
            return
        try:
            remove(self.path_for(cwd, session_id))
        except OSError:
            pass

    def records(self) -> list[dict]:
        """Every valid record that sits in its own slot.  One unreadable file
        costs only itself; one Windows refuses for a moment is waited for
        off an event loop only, as by ``load``.  For the hub's start: a
        record this hub has asked to write and that has not landed yet is
        not among them (a clear is: ``_read``)."""
        try:
            paths = sorted(self._dir_fn().glob("*.json"))
        except OSError:
            return []
        out = []
        for path in paths:
            rec = _read(path)
            if rec is None or not self._valid(rec):
                continue
            if self.path_for(rec["cwd"], rec["session_id"]).name != path.name:
                continue
            out.append(rec)
        return out

    def update(self, rec: dict, **changes: Any) -> None:
        """Write *rec* back with *changes*, under the session it names."""
        fields = {k: v for k, v in rec.items()
                  if k not in ("cwd", "session_id", "saved_at")}
        self.save(rec["cwd"], rec["session_id"], {**fields, **changes})

    def rekey(self, cwd: str, old_id: str | None, new_id: str | None) -> bool:
        """Move *old_id*'s record to *new_id*: the same session, under the id
        its CLI now gives it (the rolling context trim starts a new
        transcript).  Left under the old id, the record would be cleared by
        nothing -- every clear names the current id -- and acted on at the
        next hub start, in the transcript the session has left.  True if one
        was moved."""
        if not old_id or not new_id or old_id == new_id:
            return False
        rec = self.load(cwd, old_id)
        if rec is None:
            return False
        self.update({**rec, "session_id": new_id})
        self.clear(cwd, old_id)
        return True
