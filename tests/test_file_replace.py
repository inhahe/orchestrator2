"""A file written beside another is put in its place while Windows refuses
for a moment (file_replace.replace_retrying): tried again while another
process holds it open, given up on when that does not pass, and never
waited on where an event loop runs, which the wait would stall.

Windows' refusals are made up: os.replace raises what Windows raises.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import copy_session                                  # noqa: E402
import file_replace                                  # noqa: E402
import record_store                                  # noqa: E402
import session                                       # noqa: E402

_WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Windows refuses "
                                   "to rename over a file another process holds open")


def _files(tmp_path):
    """(the new file, the one it is to replace)."""
    new, kept = tmp_path / "kept.123.tmp", tmp_path / "kept"
    new.write_text("new", encoding="utf-8")
    kept.write_text("old", encoding="utf-8")
    return new, kept


def _refused(monkeypatch, refusals, error=lambda: OSError(None, "Access is denied",
                                                          None, 5)):
    """os.replace, refused with *error* the first *refusals* times, then
    done; and time.sleep, recorded.  (the refusals, the sleeps)."""
    real, refused, slept = os.replace, [], []

    def replace(src, dst):
        if len(refused) < refusals:
            refused.append(dst)
            raise error()
        real(src, dst)

    monkeypatch.setattr(file_replace.os, "replace", replace)
    monkeypatch.setattr(file_replace.time, "sleep", slept.append)
    return refused, slept


@_WINDOWS_ONLY
@pytest.mark.parametrize("winerror", [5, 32])
def test_a_file_held_open_for_a_moment_is_put_in_place(tmp_path, monkeypatch, winerror):
    new, kept = _files(tmp_path)
    refused, slept = _refused(monkeypatch, 3,
                              lambda: OSError(None, "in use", None, winerror))
    file_replace.replace_retrying(new, kept)
    assert len(refused) == 3 and slept == [file_replace._WAIT_S] * 3
    assert kept.read_text(encoding="utf-8") == "new" and not new.exists()


@_WINDOWS_ONLY
def test_a_file_held_open_for_good_is_given_up_on(tmp_path, monkeypatch):
    """After about a second, raising what Windows said, the file as it was."""
    new, kept = _files(tmp_path)
    refused, slept = _refused(monkeypatch, 10 ** 6)
    with pytest.raises(PermissionError):
        file_replace.replace_retrying(new, kept)
    assert len(refused) == file_replace._TRIES
    assert sum(slept) == pytest.approx((file_replace._TRIES - 1) * file_replace._WAIT_S)
    assert kept.read_text(encoding="utf-8") == "old"


@pytest.mark.parametrize("error", [
    lambda: PermissionError(13, "Permission denied"),        # POSIX's: for good
    lambda: OSError(None, "Incorrect function", None, 1),    # no file held open
])
def test_a_refusal_no_open_file_explains_is_raised_at_once(tmp_path, monkeypatch, error):
    new, kept = _files(tmp_path)
    refused, slept = _refused(monkeypatch, 10 ** 6, error)
    with pytest.raises(OSError):
        file_replace.replace_retrying(new, kept)
    assert len(refused) == 1 and slept == []


def test_elsewhere_no_refusal_is_one_that_passes(monkeypatch):
    """POSIX refuses a rename for good (EACCES, EPERM), whatever the error
    carries: only Windows' held-open refusal passes."""
    held = OSError(None, "Access is denied", None, 5)
    held.winerror = 5               # as Windows' carries it, wherever this runs
    monkeypatch.setattr(file_replace.sys, "platform", "win32")
    assert file_replace.held_open(held)
    monkeypatch.setattr(file_replace.sys, "platform", "linux")
    assert not file_replace.held_open(held)


def test_where_an_event_loop_runs_it_is_tried_once(tmp_path, monkeypatch):
    """A wait there would stall every session on the hub: once, as
    os.replace does, and the caller's next save tries again."""
    new, kept = _files(tmp_path)
    refused, slept = _refused(monkeypatch, 10 ** 6)

    async def on_the_loop():
        with pytest.raises(OSError):
            file_replace.replace_retrying(new, kept)

    asyncio.run(on_the_loop())
    assert len(refused) == 1 and slept == []


@_WINDOWS_ONLY
def test_in_a_worker_thread_of_the_hub_it_waits(tmp_path, monkeypatch):
    """Where the hub's off-loop saves run (asyncio.to_thread): no loop runs
    on that thread, and the refusal is waited out."""
    new, kept = _files(tmp_path)
    refused, _slept = _refused(monkeypatch, 2)

    async def from_the_loop():
        await asyncio.to_thread(file_replace.replace_retrying, new, kept)

    asyncio.run(from_the_loop())
    assert len(refused) == 2 and kept.read_text(encoding="utf-8") == "new"


def test_a_file_nobody_holds_is_put_in_place_at_once(tmp_path, monkeypatch):
    new, kept = _files(tmp_path)
    refused, slept = _refused(monkeypatch, 0)
    file_replace.replace_retrying(new, kept)
    assert kept.read_text(encoding="utf-8") == "new" and slept == []


# ---------------------------------------------------------------------------
# Every file the hub keeps whole waits the refusal out
# ---------------------------------------------------------------------------

SID = "11111111-2222-3333-4444-555555555555"


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _queue(tmp_path, monkeypatch):
    cwd, cfg = str(tmp_path / "project"), str(tmp_path)
    return (lambda: session.save_persisted_queue(cwd, ["next"], SID, cfg),
            lambda: _read_json(session.queue_file_for_cwd(cwd, SID, cfg))["queue"]
            == ["next"])


def _bg_tasks(tmp_path, monkeypatch):
    cwd, cfg = str(tmp_path / "project"), str(tmp_path)
    return (lambda: session.save_persisted_bg_tasks(cwd, {"t1": {"name": "build"}},
                                                    SID, cfg),
            lambda: [t["task_id"] for t in _read_json(
                session.bg_tasks_file_for_cwd(cwd, SID, cfg))["tasks"]] == ["t1"])


def _title_index(tmp_path, monkeypatch):
    path = tmp_path / "titles.json"
    monkeypatch.setattr(session, "_TITLE_INDEX_PATH", path)
    monkeypatch.setattr(session, "_title_index", {"k": {"title": "t"}})
    monkeypatch.setattr(session, "_title_index_dirty", True)
    return session.flush_title_index, lambda: _read_json(path) == {"k": {"title": "t"}}


def _rename_pins(tmp_path, monkeypatch):
    path = tmp_path / "renames.json"
    monkeypatch.setattr(session, "_RENAME_PIN_PATH", path)
    return (lambda: session._save_rename_pins({"k": {"title": "t"}}),
            lambda: _read_json(path) == {"k": {"title": "t"}})


def _session_record(tmp_path, monkeypatch):
    return (lambda: session.save_session_cost(SID, {"key_spent": 2.5}, str(tmp_path)),
            lambda: (session.load_session_cost(SID, str(tmp_path)) or {}).get(
                "key_spent") == 2.5)


def _integrity_index(tmp_path, monkeypatch):
    path = tmp_path / "integrity.json"
    monkeypatch.setattr(session, "_INTEGRITY_INDEX_PATH", path)
    return (lambda: session._save_integrity_index({"a": 1}),
            lambda: _read_json(path) == {"a": 1})


def _record_store(tmp_path, monkeypatch):
    store = record_store.RecordStore(lambda: tmp_path / "records", lambda rec: True)
    cwd = str(tmp_path / "project")
    return (lambda: store.save(cwd, SID, {"x": 1}),
            lambda: (store.load(cwd, SID) or {}).get("x") == 1)


def _session_copy(tmp_path, monkeypatch):
    src, dest = tmp_path / f"{SID}.jsonl", tmp_path / "copy" / "new.jsonl"
    src.write_text(json.dumps({"type": "user", "sessionId": SID}) + "\n",
                   encoding="utf-8")
    dest.parent.mkdir()
    return (lambda: copy_session.copy_session_file(src, dest, "new"),
            lambda: dest.exists() and '"sessionId": "new"' in dest.read_text(
                encoding="utf-8"))


_KEEPERS = {"the queue": _queue, "background tasks": _bg_tasks,
            "the title index": _title_index, "rename pins": _rename_pins,
            "a session record": _session_record,
            "the integrity index": _integrity_index,
            "a record store's record": _record_store,
            "a session's copy": _session_copy}


@_WINDOWS_ONLY
@pytest.mark.parametrize("keeper", list(_KEEPERS))
def test_every_file_the_hub_keeps_whole_waits_a_refusal_out(tmp_path, monkeypatch,
                                                            keeper):
    """Saved off the event loop, as each is from a worker thread or a
    process with none, while another process holds the file for a moment:
    kept all the same, rather than dropped."""
    save, saved = _KEEPERS[keeper](tmp_path, monkeypatch)
    refused, _slept = _refused(monkeypatch, 2)
    save()
    assert len(refused) == 2 and saved(), keeper
