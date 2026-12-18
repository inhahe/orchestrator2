"""A file written beside another is put in its place, and read back, while
Windows refuses for a moment (file_replace.replace_retrying, open_retrying):
tried again while another process holds it open, given up on when that does
not pass, and never waited on where an event loop runs, which the wait would
stall.

Windows' refusals are made up -- os.replace and open() raise what Windows
raises -- or, where it says so, made for real: the file held open without
sharing.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import copy_session                                  # noqa: E402
import file_replace                                  # noqa: E402
import record_store                                  # noqa: E402
import session                                       # noqa: E402
from refusals import (WINDOWS_ONLY, held_for_a_moment, held_open_error,  # noqa: E402
                      refuse_open, refuse_replace)


def _files(tmp_path):
    """(the new file, the one it is to replace)."""
    new, kept = tmp_path / "kept.123.tmp", tmp_path / "kept"
    new.write_text("new", encoding="utf-8")
    kept.write_text("old", encoding="utf-8")
    return new, kept


@WINDOWS_ONLY
@pytest.mark.parametrize("winerror", [5, 32])
def test_a_file_held_open_for_a_moment_is_put_in_place(tmp_path, monkeypatch, winerror):
    new, kept = _files(tmp_path)
    refused, slept = refuse_replace(monkeypatch, 3, lambda: held_open_error(winerror))
    file_replace.replace_retrying(new, kept)
    assert len(refused) == 3 and slept == [file_replace._WAIT_S] * 3
    assert kept.read_text(encoding="utf-8") == "new" and not new.exists()


@WINDOWS_ONLY
def test_a_file_held_open_for_good_is_given_up_on(tmp_path, monkeypatch):
    """After about a second, raising what Windows said, the file as it was."""
    new, kept = _files(tmp_path)
    refused, slept = refuse_replace(monkeypatch, 10 ** 6)
    with pytest.raises(PermissionError):
        file_replace.replace_retrying(new, kept)
    assert len(refused) == file_replace._TRIES
    assert sum(slept) == pytest.approx((file_replace._TRIES - 1) * file_replace._WAIT_S)
    assert kept.read_text(encoding="utf-8") == "old"


@pytest.mark.parametrize("error,platform", [
    (lambda: PermissionError(13, "Permission denied"), "linux"),    # POSIX's: for good
    (lambda: OSError(None, "Incorrect function", None, 1), sys.platform),  # no file held open
])
def test_a_refusal_no_open_file_explains_is_raised_at_once(tmp_path, monkeypatch, error,
                                                           platform):
    monkeypatch.setattr(file_replace.sys, "platform", platform)
    new, kept = _files(tmp_path)
    refused, slept = refuse_replace(monkeypatch, 10 ** 6, error)
    with pytest.raises(OSError):
        file_replace.replace_retrying(new, kept)
    assert len(refused) == 1 and slept == []


@WINDOWS_ONLY
@pytest.mark.parametrize("what", ["a folder", "a read-only file"])
def test_a_refusal_for_good_is_raised_at_once(tmp_path, monkeypatch, what):
    """For real: Windows refuses a rename over a folder, or over a read-only
    file, with the same ERROR_ACCESS_DENIED as over a file held open -- but
    for good, so no second is spent on it."""
    import stat
    new, kept = _files(tmp_path)
    if what == "a folder":
        kept.unlink()
        kept.mkdir()
    else:
        os.chmod(kept, stat.S_IREAD)
    slept = []
    monkeypatch.setattr(file_replace.time, "sleep", slept.append)
    try:
        with pytest.raises(PermissionError) as raised:
            file_replace.replace_retrying(new, kept)
        assert raised.value.winerror == 5 and slept == []
        assert new.read_text(encoding="utf-8") == "new"
    finally:
        if what != "a folder":
            os.chmod(kept, stat.S_IWRITE | stat.S_IREAD)


def test_elsewhere_no_refusal_is_one_that_passes(monkeypatch):
    """POSIX refuses a rename for good (EACCES, EPERM), whatever the error
    carries: only Windows' held-open refusal passes."""
    held = OSError(None, "Access is denied", None, 5)
    held.winerror = 5               # as Windows' carries it, wherever this runs
    monkeypatch.setattr(file_replace.sys, "platform", "win32")
    assert file_replace.held_open(held)
    monkeypatch.setattr(file_replace.sys, "platform", "linux")
    assert not file_replace.held_open(held)


def test_what_open_says_of_a_file_held_open_is_taken_for_one(tmp_path, monkeypatch):
    """open() carries no Windows error: the C runtime says a file held open
    as EACCES (checked 2026-12-18), as it does a folder, which is refused
    for good.  Elsewhere EACCES is always for good."""
    import errno
    kept = tmp_path / "kept"
    kept.write_text("old", encoding="utf-8")
    held = PermissionError(errno.EACCES, "Permission denied", str(kept))
    monkeypatch.setattr(file_replace.sys, "platform", "win32")
    assert file_replace.held_open(held)
    assert not file_replace.held_open(
        PermissionError(errno.EACCES, "Permission denied", str(tmp_path)))
    assert not file_replace.held_open(PermissionError(errno.EPERM, "Not permitted",
                                                      str(kept)))
    monkeypatch.setattr(file_replace.sys, "platform", "linux")
    assert not file_replace.held_open(held)


def test_where_an_event_loop_runs_it_is_tried_once(tmp_path, monkeypatch):
    """A wait there would stall every session on the hub: once, as
    os.replace does, and the caller's next save tries again."""
    new, kept = _files(tmp_path)
    refused, slept = refuse_replace(monkeypatch, 10 ** 6)

    async def on_the_loop():
        with pytest.raises(OSError):
            file_replace.replace_retrying(new, kept)

    asyncio.run(on_the_loop())
    assert len(refused) == 1 and slept == []


@WINDOWS_ONLY
def test_in_a_worker_thread_of_the_hub_it_waits(tmp_path, monkeypatch):
    """Where the hub's off-loop saves run (asyncio.to_thread): no loop runs
    on that thread, and the refusal is waited out."""
    new, kept = _files(tmp_path)
    refused, _slept = refuse_replace(monkeypatch, 2)

    async def from_the_loop():
        await asyncio.to_thread(file_replace.replace_retrying, new, kept)

    asyncio.run(from_the_loop())
    assert len(refused) == 2 and kept.read_text(encoding="utf-8") == "new"


def test_a_file_nobody_holds_is_put_in_place_at_once(tmp_path, monkeypatch):
    new, kept = _files(tmp_path)
    refused, slept = refuse_replace(monkeypatch, 0)
    file_replace.replace_retrying(new, kept)
    assert kept.read_text(encoding="utf-8") == "new" and slept == []


# ---------------------------------------------------------------------------
# Reading a file kept whole: file_replace.open_retrying
# ---------------------------------------------------------------------------

def _read(path):
    with file_replace.open_retrying(path, "r", encoding="utf-8") as f:
        return f.read()


@WINDOWS_ONLY
def test_a_file_held_open_for_a_moment_is_read(tmp_path, monkeypatch):
    """For real: read once whoever held it lets go, not refused."""
    _new, kept = _files(tmp_path)
    with held_for_a_moment(monkeypatch, kept) as slept:
        assert _read(kept) == "old"
    assert slept == [file_replace._WAIT_S]


@WINDOWS_ONLY
def test_a_read_held_open_for_good_is_given_up_on(tmp_path, monkeypatch):
    """After about a second, raising what Windows said."""
    _new, kept = _files(tmp_path)
    refused, slept = refuse_open(monkeypatch, 10 ** 6, suffix="kept")
    with pytest.raises(PermissionError):
        _read(kept)
    assert len(refused) == file_replace._TRIES
    assert sum(slept) == pytest.approx((file_replace._TRIES - 1) * file_replace._WAIT_S)


@WINDOWS_ONLY
def test_a_folder_is_not_waited_for_to_be_read(tmp_path, monkeypatch):
    """For real: open() refuses a folder with the EACCES it says of a file
    held open, but for good."""
    slept = []
    monkeypatch.setattr(file_replace.time, "sleep", slept.append)
    with pytest.raises(PermissionError):
        _read(tmp_path)
    assert slept == []


@WINDOWS_ONLY
def test_a_read_only_file_refused_is_not_waited_for(tmp_path, monkeypatch):
    """A refusal naming a read-only file is taken for good, as for a
    rename (file_replace.held_open)."""
    import stat
    _new, kept = _files(tmp_path)
    os.chmod(kept, stat.S_IREAD)
    try:
        refused, slept = refuse_open(monkeypatch, 10 ** 6, suffix="kept")
        with pytest.raises(PermissionError):
            _read(kept)
        assert len(refused) == 1 and slept == []
    finally:
        os.chmod(kept, stat.S_IWRITE | stat.S_IREAD)


def test_a_read_refused_where_an_event_loop_runs_is_tried_once(tmp_path, monkeypatch):
    """A wait there would stall every session on the hub."""
    _new, kept = _files(tmp_path)
    refused, slept = refuse_open(monkeypatch, 10 ** 6, suffix="kept")

    async def on_the_loop():
        with pytest.raises(PermissionError):
            _read(kept)

    asyncio.run(on_the_loop())
    assert len(refused) == 1 and slept == []


def test_a_file_nobody_holds_is_read_at_once(tmp_path, monkeypatch):
    _new, kept = _files(tmp_path)
    refused, slept = refuse_open(monkeypatch, 0, suffix="kept")
    assert _read(kept) == "old" and slept == []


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

    def flush():
        session._title_index_dirty = True      # changed since the last flush
        session.flush_title_index()

    monkeypatch.setattr(session, "_title_index_dirty", True)
    return flush, lambda: _read_json(path) == {"k": {"title": "t"}}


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


@WINDOWS_ONLY
@pytest.mark.parametrize("keeper", list(_KEEPERS))
def test_every_file_the_hub_keeps_whole_waits_a_refusal_out(tmp_path, monkeypatch,
                                                            keeper):
    """Saved off the event loop, as each is from a worker thread or a
    process with none, while another process holds the file for a moment:
    kept all the same, rather than dropped."""
    save, saved = _KEEPERS[keeper](tmp_path, monkeypatch)
    refused, _slept = refuse_replace(monkeypatch, 2)
    save()
    assert len(refused) == 2 and saved(), keeper


@pytest.mark.parametrize("keeper", list(_KEEPERS))
def test_two_writes_at_once_each_put_their_own_file_in_place(tmp_path, monkeypatch,
                                                             keeper):
    """Another writer -- another hub, another thread -- writing the same
    file between this write's writing and its rename: each writes a
    temporary file of its own (file_replace.temp_beside), so neither renames
    the other's, which could be half-written, nor finds its own gone."""
    save, saved = _KEEPERS[keeper](tmp_path, monkeypatch)
    real, failed, between = os.replace, [], []

    def replace(src, dst):
        if not between:
            between.append(dst)
            save()                      # the other writer, start to finish
        try:
            real(src, dst)
        except OSError as exc:
            failed.append(exc)
            raise

    monkeypatch.setattr(os, "replace", replace)
    save()
    assert between and failed == [] and saved(), keeper
    assert not list(Path(between[0]).parent.glob("*.tmp")), keeper


@pytest.mark.parametrize("keeper", list(_KEEPERS))
def test_a_write_given_up_on_leaves_nothing_beside_the_file(tmp_path, monkeypatch,
                                                            keeper):
    """Its temporary file's name is its own, so nothing else would remove it."""
    save, _saved = _KEEPERS[keeper](tmp_path, monkeypatch)
    refused, _slept = refuse_replace(monkeypatch, 10 ** 6,
                                     lambda: OSError(None, "Incorrect function", None, 1))
    with contextlib.suppress(OSError):          # the copy says so; the rest swallow it
        save()
    assert refused and not list(Path(refused[0]).parent.glob("*.tmp")), keeper


@WINDOWS_ONLY
def test_the_session_pickers_copy_waits_a_refusal_out(tmp_path, monkeypatch):
    """The picker's screens run on an event loop, where file_replace waits
    nothing out: the copy, and its note of the account it came from, are
    made in a worker thread, and each file held open for a moment is kept
    all the same."""
    copy_session_tui = pytest.importorskip("copy_session_tui")      # textual's
    new_id = "66666666-7777-8888-9999-000000000000"
    a, b = tmp_path / "acct-a", tmp_path / "acct-b"
    src, dest = a / "p" / f"{SID}.jsonl", b / "p" / f"{new_id}.jsonl"
    src.parent.mkdir(parents=True)
    dest.parent.mkdir(parents=True)
    src.write_text(json.dumps({"type": "user", "sessionId": SID}) + "\n", encoding="utf-8")
    refused, _slept = refuse_replace(monkeypatch, 1, each=True)
    asyncio.run(copy_session_tui._copy_off_the_loop(src, dest, new_id, a, b))
    assert len(refused) == 2
    assert f'"sessionId": "{new_id}"' in dest.read_text(encoding="utf-8")
    assert session._load_session_record("arrived", new_id, str(b))["stints"]


# ---------------------------------------------------------------------------
# Every file the hub keeps whole is read through a moment's refusal
# ---------------------------------------------------------------------------

def _session_record_read(tmp_path, monkeypatch):
    session.save_session_cost(SID, {"key_spent": 2.5}, str(tmp_path))
    return (session._session_record_file("costs", SID, str(tmp_path)),
            lambda: (session.load_session_cost(SID, str(tmp_path)) or {}).get(
                "key_spent") == 2.5)


def _store(tmp_path):
    """(a record store, the directory its record is kept for, that record's
    file): a record saved."""
    store = record_store.RecordStore(lambda: tmp_path / "records",
                                     lambda rec: isinstance(rec, dict))
    cwd = str(tmp_path / "project")
    store.save(cwd, SID, {"x": 1})
    return store, cwd, store.path_for(cwd, SID)


def _record_store_load(tmp_path, monkeypatch):
    store, cwd, path = _store(tmp_path)
    return path, lambda: (store.load(cwd, SID) or {}).get("x") == 1


def _record_store_records(tmp_path, monkeypatch):
    store, _cwd, path = _store(tmp_path)
    return path, lambda: [rec.get("x") for rec in store.records()] == [1]


def _queue_read(tmp_path, monkeypatch):
    cwd, cfg = str(tmp_path / "project"), str(tmp_path)
    session.save_persisted_queue(cwd, ["next"], SID, cfg)
    return (session.queue_file_for_cwd(cwd, SID, cfg),
            lambda: session.load_persisted_queue(cwd, SID, config_dir=cfg) == ["next"])


def _bg_tasks_read(tmp_path, monkeypatch):
    cwd, cfg = str(tmp_path / "project"), str(tmp_path)
    session.save_persisted_bg_tasks(cwd, {"t1": {"name": "build"}}, SID, cfg)
    return (session.bg_tasks_file_for_cwd(cwd, SID, cfg),
            lambda: [t["task_id"] for t in session.load_persisted_bg_tasks(
                cwd, SID, config_dir=cfg)] == ["t1"])


def _kept_table(tmp_path, monkeypatch, path_name, cache_name):
    """A table session keeps in one file, *path_name* naming where and
    *cache_name* the copy it keeps in memory, if any: one entry written
    there, nothing in memory.  The file."""
    path = tmp_path / f"{path_name.strip('_').lower()}.json"
    path.write_text(json.dumps({"k": {"title": "t"}}), encoding="utf-8")
    monkeypatch.setattr(session, path_name, path)
    if cache_name:
        monkeypatch.setattr(session, cache_name, None)
    return path


def _title_index_read(tmp_path, monkeypatch):
    path = _kept_table(tmp_path, monkeypatch, "_TITLE_INDEX_PATH", "_title_index")
    return path, lambda: session._load_title_index() == {"k": {"title": "t"}}


def _rename_pins_read(tmp_path, monkeypatch):
    path = _kept_table(tmp_path, monkeypatch, "_RENAME_PIN_PATH", "_rename_pins")
    return path, lambda: session._load_rename_pins() == {"k": {"title": "t"}}


def _integrity_index_read(tmp_path, monkeypatch):
    path = _kept_table(tmp_path, monkeypatch, "_INTEGRITY_INDEX_PATH", None)
    return path, lambda: session._load_integrity_index() == {"k": {"title": "t"}}


_READERS = {"a session record": _session_record_read,
            "a record store's record": _record_store_load,
            "a record store's records, every one": _record_store_records,
            "the queue": _queue_read, "background tasks": _bg_tasks_read,
            "the title index": _title_index_read, "rename pins": _rename_pins_read,
            "the integrity index": _integrity_index_read}


@WINDOWS_ONLY
@pytest.mark.parametrize("reader", list(_READERS))
def test_every_file_the_hub_keeps_whole_is_read_through_a_refusal(tmp_path, monkeypatch,
                                                                  reader):
    """For real, off the event loop: the file held open for a moment -- as
    while another hub renames over it, or a virus scanner reads it -- is
    read once let go, rather than taken for none."""
    path, read = _READERS[reader](tmp_path, monkeypatch)
    with held_for_a_moment(monkeypatch, path) as slept:
        assert read(), reader
    assert slept == [file_replace._WAIT_S], reader


@WINDOWS_ONLY
def test_a_record_store_read_on_the_event_loop_waits_nothing(tmp_path, monkeypatch):
    """The hub's loop reads a record once, as before: a wait there would
    stall every session on it."""
    store, cwd, path = _store(tmp_path)

    async def on_the_loop():
        return store.load(cwd, SID), store.records()

    with held_for_a_moment(monkeypatch, path) as slept:
        assert asyncio.run(on_the_loop()) == (None, [])
    assert slept == []


@WINDOWS_ONLY
def test_a_folder_where_a_record_should_be_is_not_waited_for(tmp_path, monkeypatch):
    """For real: open() refuses a folder with the EACCES of a file held
    open, but for good."""
    store, cwd, path = _store(tmp_path)
    path.unlink()
    path.mkdir()
    slept = []
    monkeypatch.setattr(file_replace.time, "sleep", slept.append)
    assert store.load(cwd, SID) is None and store.records() == [] and slept == []
