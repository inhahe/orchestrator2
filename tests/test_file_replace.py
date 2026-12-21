"""A file written beside another is put in its place, removed, and read
back, as Windows allows (file_replace): the hub's own reads refuse nobody's
rename or removal; a refusal that passes -- another process holding the file
for a moment, a rename over it under way -- is tried again, given up on when
it does not pass, and never waited on where an event loop runs, which the
wait would stall; and a file the hub also removes is written and removed
through a lane of its own, in the order asked, off the loop.

Windows' refusals are made up -- file_replace's rename and open raise what
Windows raises -- or, where it says so, made for real: the file held open,
sharing what a virus scanner, a hub of older code or one of this hub's own
reads shares.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import copy_session                                  # noqa: E402
import file_replace                                  # noqa: E402
from hubkit import a_hub_time                        # noqa: E402
import record_store                                  # noqa: E402
import session                                       # noqa: E402
from refusals import (AS_OPEN_SHARES, WINDOWS_ONLY, held, held_for_a_moment,  # noqa: E402
                      held_open_error, refuse_open, refuse_replace)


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
    a_hub_time(monkeypatch, of=file_replace, sleep=slept.append)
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


@WINDOWS_ONLY
def test_our_reads_say_what_windows_says_of_a_file_held_open(tmp_path):
    """For real: a refusal of file_replace's open names the file and carries
    Windows' error, as a rename's does, for held_open to look at -- open()'s
    C runtime said EACCES alone, of a file held open and a folder alike."""
    _new, kept = _files(tmp_path)
    with held(kept, share=0):
        with pytest.raises(PermissionError) as raised:
            file_replace.open_shared(kept, "rb")
    assert raised.value.winerror == 32 and raised.value.filename == str(kept)
    assert file_replace.held_open(raised.value)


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
    """For real: Windows refuses to open a folder with the
    ERROR_ACCESS_DENIED it says of a file held open, but for good."""
    slept = []
    a_hub_time(monkeypatch, of=file_replace, sleep=slept.append)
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
        refused, slept = refuse_open(monkeypatch, 10 ** 6,
                                     lambda f: OSError(None, "Access is denied", str(f), 5),
                                     suffix="kept")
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


def _a_transcript(tmp_path):
    """A transcript that is there, as an index's key: a key of one that is
    gone is dropped as the index is written."""
    jsonl = tmp_path / f"{SID}.jsonl"
    jsonl.write_text("{}\n", encoding="utf-8")
    return str(jsonl)


def _title_index(tmp_path, monkeypatch):
    path, key = tmp_path / "titles.json", _a_transcript(tmp_path)
    monkeypatch.setattr(session, "_TITLE_INDEX_PATH", path)
    monkeypatch.setattr(session, "_title_index", {key: {"title": "t"}})

    def flush():
        session._title_index_dirty = {key}     # scanned since the last flush
        session.flush_title_index()

    monkeypatch.setattr(session, "_title_index_dirty", {key})
    return flush, lambda: _read_json(path) == {key: {"title": "t"}}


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
    path, key = tmp_path / "integrity.json", _a_transcript(tmp_path)
    monkeypatch.setattr(session, "_INTEGRITY_INDEX_PATH", path)
    return (lambda: session._keep_integrity_entry(Path(key), 1),
            lambda: _read_json(path) == {key: 1})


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


#: The files written through a lane (file_replace.write_whole), which this
#: hub writes one write at a time: another writer at once is another hub.
_IN_A_LANE = {"the queue", "background tasks", "a session record",
              "a record store's record", "the title index", "rename pins",
              "the integrity index"}


@pytest.mark.parametrize("keeper", list(_KEEPERS))
def test_two_writes_at_once_each_put_their_own_file_in_place(tmp_path, monkeypatch,
                                                             keeper):
    """Another writer -- another hub, another thread -- writing the same
    file between this write's writing and its rename: each writes a
    temporary file of its own (file_replace.temp_beside), so neither renames
    the other's, which could be half-written, nor finds its own gone.  Of a
    file written through a lane, the other writer is another hub's lane."""
    save, saved = _KEEPERS[keeper](tmp_path, monkeypatch)
    real, failed, between = file_replace._rename, [], []

    def rename(src, dst):
        if not between:
            between.append(dst)
            if keeper in _IN_A_LANE:    # the other writer, start to finish
                file_replace._make(file_replace._Op(Path(dst), b"{}"))
            else:
                save()
        try:
            real(src, dst)
        except OSError as exc:
            failed.append(exc)
            raise

    monkeypatch.setattr(file_replace, "_rename", rename)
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


def test_a_temporary_files_name_is_its_files_and_little_more(tmp_path):
    """Each write's own, and 13 characters longer than the file's.  A
    uuid4's 32 hex digits made it 37 where the fixed ``.tmp`` had made it
    4: a queue, background-task or schedule record is named for its
    session's whole working directory, and for one of 135 to 165 characters
    the record still fit the 260 characters of a path while its temporary
    file did not -- every write failed, and was only logged (Fable and Opus
    reviews of ``e2e3bbc..5c68577``).  A hundred names, of 32 random bits:
    two alike once in about 870,000 runs.  A thousand would be once in
    about 8,600 -- a failure with nothing wrong, which a mutation sweep
    counts as a catch (Opus review of ``5c68577..d27429f``)."""
    path = tmp_path / ("q" * 200 + ".json")
    names = {file_replace.temp_beside(path).name for _ in range(100)}
    assert len(names) == 100
    for name in names:
        assert name.startswith(path.name + ".") and name.endswith(".tmp"), name
        assert len(name) == len(path.name) + 13, name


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
    return path, lambda: session._read_integrity_index() == {"k": {"title": "t"}}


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
    """For real: Windows refuses to open a folder with the
    ERROR_ACCESS_DENIED of a file held open, but for good."""
    store, cwd, path = _store(tmp_path)
    path.unlink()
    path.mkdir()
    slept = []
    a_hub_time(monkeypatch, of=file_replace, sleep=slept.append)
    assert store.load(cwd, SID) is None and store.records() == [] and slept == []


# ---------------------------------------------------------------------------
# The hub's reads refuse nobody: file_replace.open_shared and _rename
# ---------------------------------------------------------------------------

def _no_waits(monkeypatch):
    """file_replace's waits, recorded and made instant."""
    slept: list[float] = []
    a_hub_time(monkeypatch, of=file_replace, sleep=slept.append)
    return slept


@WINDOWS_ONLY
def test_a_rename_over_a_file_one_of_our_reads_holds_is_made_at_once(tmp_path, monkeypatch):
    """For real: another hub reading the file as this one renames over it.
    A rename with POSIX semantics passes a handle that shares deletion, and
    the reader reads on in the file it had.  os.replace is refused by any
    handle on the file, and open() shares no deletion."""
    new, kept = _files(tmp_path)
    slept = _no_waits(monkeypatch)
    with file_replace.open_retrying(kept, "r", encoding="utf-8") as ours:
        file_replace.replace_retrying(new, kept)
        assert kept.read_text(encoding="utf-8") == "new" and slept == []
        assert ours.read() == "old"


@WINDOWS_ONLY
def test_a_removal_of_a_file_one_of_our_reads_holds_is_made_at_once(tmp_path, monkeypatch):
    """For real: the name goes at once, and the reader reads on."""
    _new, kept = _files(tmp_path)
    slept = _no_waits(monkeypatch)
    with file_replace.open_retrying(kept, "r", encoding="utf-8") as ours:
        assert file_replace.remove(kept) is True
        assert not kept.exists() and slept == []
        assert ours.read() == "old"


@WINDOWS_ONLY
def test_a_rename_unless_open_is_refused_by_a_handle_that_shares_deletion(tmp_path,
                                                                         monkeypatch):
    """For real: replace_unless_open, for a file whose writer must not write
    on unseen into the file renamed away -- the repair tool's transcript --
    is refused by any handle on it, one sharing deletion too, as os.replace
    is; and waits a moment's hold out."""
    new, kept = _files(tmp_path)
    slept = _no_waits(monkeypatch)
    with held(kept, 0x1 | 0x2 | 0x4):
        with pytest.raises(PermissionError):
            file_replace.replace_unless_open(new, kept)
    assert len(slept) == file_replace._TRIES - 1
    assert kept.read_text(encoding="utf-8") == "old" and new.exists()
    with held_for_a_moment(monkeypatch, kept, 0x1 | 0x2 | 0x4):
        file_replace.replace_unless_open(new, kept)
    assert kept.read_text(encoding="utf-8") == "new"


@WINDOWS_ONLY
def test_a_holder_sharing_as_open_does_still_refuses_and_is_waited_out(tmp_path,
                                                                      monkeypatch):
    """For real: a virus scanner, or a hub of older code, holds the file as
    open() does -- sharing reading and writing, not deletion -- for a
    moment: the rename is refused until it lets go."""
    new, kept = _files(tmp_path)
    with held_for_a_moment(monkeypatch, kept, AS_OPEN_SHARES) as slept:
        file_replace.replace_retrying(new, kept)
    assert slept == [file_replace._WAIT_S] and kept.read_text(encoding="utf-8") == "new"


@WINDOWS_ONLY
@pytest.mark.parametrize("code", [1, 50, 87])
def test_a_file_system_that_cannot_rename_so_is_renamed_by_os_replace(tmp_path, monkeypatch,
                                                                      code):
    """FAT and some network shares do not know a rename with POSIX
    semantics, and say so (ERROR_INVALID_FUNCTION, ERROR_NOT_SUPPORTED,
    ERROR_INVALID_PARAMETER): renamed as before."""
    new, kept = _files(tmp_path)
    monkeypatch.setattr(file_replace, "_set_info", lambda *a: False)
    monkeypatch.setattr(file_replace.ctypes, "get_last_error", lambda: code)
    real, replaced = os.replace, []

    def replace(src, dst):
        replaced.append(dst)
        real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    # As the hub renames: waiting out a scanner still reading the file just
    # written, which os.replace's rename is refused for.
    file_replace.replace_retrying(new, kept)
    assert set(replaced) == {kept} and kept.read_text(encoding="utf-8") == "new"


@WINDOWS_ONLY
def test_any_other_refusal_of_the_rename_is_raised_naming_both_files(tmp_path, monkeypatch):
    """As os.replace's is: held_open looks at both."""
    new, kept = _files(tmp_path)
    monkeypatch.setattr(file_replace, "_set_info", lambda *a: False)
    monkeypatch.setattr(file_replace.ctypes, "get_last_error", lambda: 32)
    with pytest.raises(PermissionError) as raised:
        file_replace._rename(new, kept)
    assert (raised.value.winerror, raised.value.filename, raised.value.filename2) == (
        32, str(new), str(kept))
    assert new.exists()


@WINDOWS_ONLY
@pytest.mark.parametrize("folder", ["emoji-\U0001F600", "emoji-\U0001F600\U0001F601"],
                         ids=["one past the BMP", "two past the BMP"])
def test_a_path_with_characters_past_the_bmp_is_renamed_to_its_own_name(tmp_path, monkeypatch,
                                                                        folder):
    """For real: an emoji in the home folder's name, or the account's, takes
    two UTF-16 units of the name Windows is given.  Sized by characters, the
    name had no room for the NUL Windows reads it to, and the rename landed on
    a name read past the buffer ("rrrr.json" and garbage, the file itself
    never updated) or was refused (WinError 123), by what lay after the
    structure; with two, ctypes refused it (ValueError, which no caller's
    ``except OSError`` catches).  What is past the buffer is chance, so what
    Windows is handed is looked at too: the whole name, a NUL after it inside
    the buffer, and its length in UTF-16 bytes.  A name of each length
    modulo 4 meets each padding of the structure."""
    import ctypes
    real, given = file_replace._set_info, []

    def set_info(handle, cls, info, size):
        info = info._obj                        # the FILE_RENAME_INFO byref() passed
        room = dict(type(info)._fields_)["FileName"]._length_
        given.append((info.FileName, room, info.FileNameLength))
        return real(handle, cls, ctypes.byref(info), size)

    monkeypatch.setattr(file_replace, "_set_info", set_info)
    where = tmp_path / folder
    where.mkdir()
    for n in range(4, 8):
        kept = where / f"{'r' * n}.json"
        kept.write_text("old", encoding="utf-8")
        new = where / f"{'r' * n}.json.tmp"
        new.write_text("new", encoding="utf-8")
        file_replace.replace_retrying(new, kept)
        name, room, length = given[-1]
        units = len(str(kept).encode("utf-16-le")) // 2
        assert (name, length) == (str(kept), 2 * units) and room > units, kept.name
        assert kept.read_text(encoding="utf-8") == "new", kept.name
    assert sorted(p.name for p in where.iterdir()) == [f"{'r' * n}.json" for n in range(4, 8)]


@WINDOWS_ONLY
def test_a_path_with_a_lone_surrogate_is_written(tmp_path):
    """For real: NTFS allows a name an unpaired UTF-16 surrogate, which
    Python keeps as one ("\\ud800").  Sized by an encoding that refuses it,
    every write under such a folder raised UnicodeEncodeError -- a
    ValueError, past every caller's ``except OSError`` (Opus review of
    ``5c68577..d27429f``)."""
    where = tmp_path / "lone-\ud800"
    where.mkdir()
    kept = where / "kept.json"
    kept.write_text("old", encoding="utf-8")
    file_replace.write_whole(kept, b"new")
    assert kept.read_bytes() == b"new"
    assert [p.name for p in where.iterdir()] == ["kept.json"]


@WINDOWS_ONLY
def test_a_file_is_read_as_open_reads_it(tmp_path):
    """Its bytes as they are; as text, decoded, its line ends made "\\n": the
    C runtime's descriptor on the handle is a binary one, and Python's own
    layer decodes, as for open()."""
    path = tmp_path / "f.json"
    raw = '{"a":\r\n"é"}\r\n'.encode("utf-8")
    path.write_bytes(raw)
    with file_replace.open_retrying(path, "rb") as f:
        assert f.read() == raw
    with file_replace.open_retrying(path, "r", encoding="utf-8") as f:
        assert f.read() == '{"a":\n"é"}\n'


def test_it_only_reads(tmp_path):
    with pytest.raises(ValueError):
        file_replace.open_retrying(tmp_path / "f.json", "w")


@pytest.mark.parametrize("there", [None, b"", b"{not json", b"\xff\xfe{}"],
                         ids=["no file", "emptied", "not JSON", "not UTF-8"])
def test_a_kept_file_with_nothing_to_read_reads_as_none(tmp_path, there):
    """None for no file, or one holding no JSON -- an emptied one, which a
    removal refused for good leaves, among them (file_replace.read_json)."""
    path = tmp_path / "kept.json"
    if there is not None:
        path.write_bytes(there)
    assert file_replace.read_json(path) is None


@WINDOWS_ONLY
def test_a_kept_file_that_cannot_be_read_is_never_read_as_none(tmp_path, monkeypatch):
    """Refused for longer than its second: raised, for a reader that saves
    what it read -- the rename pins, the title and integrity indexes -- not
    to take it for none, and save over it.  Read once let go, and parsed."""
    path = tmp_path / "kept.json"
    path.write_text('{"k": 1}', encoding="utf-8")
    refuse_open(monkeypatch, 10 ** 6)
    with pytest.raises(PermissionError):
        file_replace.read_json(path)
    monkeypatch.undo()
    refuse_open(monkeypatch, 1)
    assert file_replace.read_json(path) == {"k": 1}


# ---------------------------------------------------------------------------
# A rename under way: the file missing, the write's temporary file beside it
# ---------------------------------------------------------------------------

def _being_replaced(tmp_path, tmp_name=None):
    """A file as it is while a rename over it is under way -- measured
    2026-12-18: missing, under either rename semantics, and the write's
    temporary file beside it.  (the file, the temporary file)."""
    kept = tmp_path / "kept.json"
    tmp = kept.with_name(tmp_name) if tmp_name else file_replace.temp_beside(kept)
    tmp.write_text('{"new": 1}', encoding="utf-8")
    return kept, tmp


def _the_rename_ends_at_the_first_wait(monkeypatch, tmp, kept):
    """file_replace's waits, recorded and made instant; the first ends the
    rename under way.  The waits."""
    slept: list[float] = []
    sleep = time.sleep

    def rename_done(secs):
        slept.append(secs)
        if tmp.exists():
            # As the writer renames: waiting out, on real waits, a scanner
            # still reading the file it has just written.
            with monkeypatch.context() as m:
                a_hub_time(m, of=file_replace, sleep=sleep)
                file_replace.replace_retrying(tmp, kept)

    a_hub_time(monkeypatch, of=file_replace, sleep=rename_done)
    return slept


def _a_clock(monkeypatch, at):
    """file_replace's clock, made up: [its seconds, from *at*], which the test
    moves; and its waits, recorded and made instant (a_hub_time) -- so
    every look at a temporary file's age, and every stamp of one, reads the
    made-up clock however long the test's thread is held up.  (the clock,
    the waits)."""
    now, slept = [at], []
    a_hub_time(monkeypatch, of=file_replace, time=lambda: now[0], sleep=slept.append)
    return now, slept


def test_a_file_missing_while_a_rename_over_it_is_under_way_is_read_once_done(tmp_path,
                                                                             monkeypatch):
    """Read as none, a record is acted on as absent: a wakeup dropped, a
    table saved over with one entry.  The rename takes milliseconds (up to
    30 on a busy machine): waited out like a refusal."""
    kept, tmp = _being_replaced(tmp_path)
    slept = _the_rename_ends_at_the_first_wait(monkeypatch, tmp, kept)
    assert json.loads(_read(kept)) == {"new": 1}
    assert slept == [file_replace._WAIT_S]


@pytest.mark.parametrize("tmp_name", ["kept.json.tmp", "kept.tmp"],
                         ids=["a record's", "an index's"])
def test_a_temporary_file_as_older_hubs_name_theirs_is_a_rename_under_way(tmp_path,
                                                                         monkeypatch,
                                                                         tmp_name):
    """A hub of code from before 2026-12-18 renaming over a file every hub
    of the user's shares, the rename pins say: its record stores, queue,
    background tasks and copies wrote ``<name>.tmp``, and its title,
    rename-pin and integrity indexes ``<stem>.tmp``
    (``.orchestrator2_renames.tmp``)."""
    kept, tmp = _being_replaced(tmp_path, tmp_name)
    slept = _the_rename_ends_at_the_first_wait(monkeypatch, tmp, kept)
    assert json.loads(_read(kept)) == {"new": 1} and slept == [file_replace._WAIT_S]


def test_on_the_event_loop_a_rename_under_way_is_a_refusal_not_no_file(tmp_path,
                                                                      monkeypatch):
    """Tried once there, as any refusal, and raised as one -- BeingReplaced,
    which a reader takes for a file it cannot read -- never as
    FileNotFoundError, a file that is not there."""
    kept, _tmp = _being_replaced(tmp_path)
    slept = _no_waits(monkeypatch)

    async def on_the_loop():
        with pytest.raises(file_replace.BeingReplaced) as raised:
            _read(kept)
        assert not isinstance(raised.value, FileNotFoundError)

    asyncio.run(on_the_loop())
    assert slept == []


def test_a_rename_under_way_that_does_not_end_is_given_up_on(tmp_path, monkeypatch):
    """After about a second, as a refusal.  The clock stands where the
    temporary file was written, so that every look finds it fresh however
    long the tries take: a rename that does not end, not a write that died
    before its rename, which a temporary file past ``_FRESH_TMP_S`` is."""
    kept, tmp = _being_replaced(tmp_path)
    _now, slept = _a_clock(monkeypatch, tmp.stat().st_mtime)
    with pytest.raises(file_replace.BeingReplaced):
        _read(kept)
    assert len(slept) == file_replace._TRIES - 1


@WINDOWS_ONLY
def test_a_rename_made_long_after_its_write_is_a_rename_under_way(tmp_path, monkeypatch):
    """A writer may come to its rename long after it wrote the file it puts
    in place -- a virus scanner reading that file waited out, its thread
    late after each wait on a busy machine -- but the rename itself takes
    milliseconds, and the file is missing only while it is under way.  Each
    try stamps the file as written as it renames, so a reader that misses
    the file meanwhile takes it for the rename under way, not for no file
    -- a record acted on as absent -- however late the writer came."""
    kept, tmp = _being_replaced(tmp_path)
    now, _slept = _a_clock(monkeypatch, tmp.stat().st_mtime)
    real, seen = file_replace._set_info, []

    def renaming(handle, cls, info, size):
        async def one_look():           # on a loop, tried once
            try:
                _read(kept)
            except OSError as exc:
                return type(exc)

        seen.append(asyncio.run(one_look()))
        return real(handle, cls, info, size)

    monkeypatch.setattr(file_replace, "_set_info", renaming)
    # A scanner holds the file until the writer's third wait.
    with held_for_a_moment(monkeypatch, tmp, AS_OPEN_SHARES, waits=3) as slept:
        let_go = file_replace.time.sleep

        def late(secs):
            # Each wait ends later than asked: the rename is made well past
            # _FRESH_TMP_S after the write.
            now[0] += file_replace._FRESH_TMP_S / 2
            let_go(secs)

        a_hub_time(monkeypatch, of=file_replace, sleep=late)
        file_replace.replace_retrying(tmp, kept)
    assert seen == [file_replace.BeingReplaced] and len(slept) == 3
    assert json.loads(_read(kept)) == {"new": 1}


@WINDOWS_ONLY
def test_a_temporary_file_is_taken_for_as_old_as_it_says_not_as_its_folder_lists_it(
        tmp_path, monkeypatch):
    """For real.  A folder's listing holds a copy of each file's times,
    which the file system may keep behind the file's own: NTFS does for a
    write through a handle still open, until it closes.  The writer's stamp
    is made through a handle still open, and on NTFS a stamp shows in the
    listing at once, but not every file system or share is measured.  So a
    temporary file that says it is fresh and is listed as written long ago
    is a rename under way, not a write that died: its age is asked of the
    file.  Until the Opus and Fable reviews of ``61262e8..ee21575`` the
    listing's copy was taken."""
    kept, tmp = _being_replaced(tmp_path)
    long_ago = time.time() - 2 * file_replace._FRESH_TMP_S
    os.utime(tmp, (long_ago, long_ago))
    with open(tmp, "r+b") as writer:
        writer.write(b"{")
        writer.flush()
        with os.scandir(tmp_path) as entries:
            listed = next(e for e in entries if e.name == tmp.name).stat().st_mtime
        assert listed == pytest.approx(long_ago, abs=1), (
            "the premise: NTFS lists the time a write gave a file only once its handle closes")
        _now, slept = _a_clock(monkeypatch, tmp.stat().st_mtime)
        with pytest.raises(file_replace.BeingReplaced):
            _read(kept)
    assert len(slept) == file_replace._TRIES - 1


@contextlib.contextmanager
def _times_not_to_be_set(folder):
    """For real: the temporary files in *folder* deny everyone the right to
    set their times (FILE_WRITE_ATTRIBUTES) and allow their rename, as an
    ACL, or a share, may -- until the block ends.  A file's ACL goes with it
    when it is renamed: undone on every file in *folder* then."""
    import subprocess

    def icacls(*args):
        subprocess.run(["icacls", *args], check=True, capture_output=True)

    icacls(str(folder / "*.tmp"), "/deny", "*S-1-1-0:(WA)")
    try:
        yield
    finally:
        icacls(str(folder / "*"), "/remove:d", "*S-1-1-0")


@WINDOWS_ONLY
def test_a_file_that_may_be_renamed_but_not_stamped_is_put_in_place(tmp_path, monkeypatch,
                                                                    caplog):
    """For real.  The stamp is the reader's safeguard, not the write: a file
    whose times may not be set is put in place unstamped, at once, and the
    log says so -- once per folder, as every write there is likely to fail
    so.  Until the Opus and Fable reviews of ``61262e8..ee21575`` the
    rename's handle asked for the right to set its times as well, and such
    a file was refused for a second and the write lost."""
    monkeypatch.setattr(file_replace, "_unstamped_in", set())
    caplog.set_level(logging.DEBUG, logger="file_replace")
    slept = _no_waits(monkeypatch)
    kept = tmp_path / "kept.json"
    tmps = [file_replace.temp_beside(kept) for _ in range(2)]
    for n, tmp in enumerate(tmps):
        tmp.write_text(json.dumps({"new": n}), encoding="utf-8")
    with _times_not_to_be_set(tmp_path):
        for n, tmp in enumerate(tmps):
            file_replace.replace_retrying(tmp, kept)
            assert json.loads(kept.read_text(encoding="utf-8")) == {"new": n}
            assert not tmp.exists()
    assert slept == []
    said = [r for r in caplog.records if "could not stamp" in r.getMessage()]
    assert [r.levelname for r in said] == ["WARNING", "DEBUG"]
    assert str(tmps[0]) in said[0].getMessage()


@pytest.mark.parametrize("beside",["nothing", "a write that died long ago",
                                    "a write that died before the clock was set back",
                                    "another file's write"])
def test_a_file_that_is_not_there_is_none_at_once(tmp_path, monkeypatch, beside):
    """A miss is looked into only as far as a listing of its folder: with no
    temporary file of a write of the last few seconds beside it, the file
    is not there, and no second is spent finding that out -- nor while the
    clock catches up with one written before it was set back."""
    kept = tmp_path / "kept.json"
    if beside != "nothing":
        tmp = file_replace.temp_beside(kept if "died" in beside else tmp_path / "other.json")
        tmp.write_text("{}", encoding="utf-8")
        if "died" in beside:
            off = 2 * file_replace._FRESH_TMP_S
            then = time.time() + (off if "set back" in beside else -off)
            os.utime(tmp, (then, then))
    slept = _no_waits(monkeypatch)
    with pytest.raises(FileNotFoundError):
        _read(kept)
    assert slept == []


@pytest.mark.parametrize("beside", ["a write under way", "a write long done",
                                    "the repair tool's rewrite", "an older hub's index"])
def test_a_missing_file_with_a_write_beside_it_may_be_being_renamed_over(tmp_path, beside):
    """For a caller about to take a missing file for gone for good
    (session._transcript_gone): a write's temporary file beside it counts
    however old it is.  The repair tool renames its rewrite with
    os.replace, which does not stamp it as the rename begins, after a
    verification that may outlast _FRESH_TMP_S."""
    kept = tmp_path / "kept.json"
    tmp = {"a write under way": file_replace.temp_beside(kept),
           "a write long done": file_replace.temp_beside(kept),
           "the repair tool's rewrite": tmp_path / "kept.json.repair.tmp",
           "an older hub's index": tmp_path / "kept.tmp"}[beside]
    tmp.write_text("{}", encoding="utf-8")
    if beside != "a write under way":
        long_ago = time.time() - 100 * file_replace._FRESH_TMP_S
        os.utime(tmp, (long_ago, long_ago))
    assert file_replace.rename_may_be_under_way(kept)


@pytest.mark.parametrize("beside", ["nothing", "another file's write"])
def test_a_missing_file_with_no_write_beside_it_is_not_being_renamed_over(tmp_path, beside):
    kept = tmp_path / "kept.json"
    if beside != "nothing":
        file_replace.temp_beside(tmp_path / "other.json").write_text("{}", encoding="utf-8")
    assert not file_replace.rename_may_be_under_way(kept)


def test_a_folder_that_cannot_be_listed_may_hold_a_rename_under_way(tmp_path, monkeypatch):
    """Taken so by a caller about to take a file missing there for gone for
    good, which cannot tell; never by a reader, which takes the file for one
    that is not there, as before (_replace_under_way)."""
    kept, real = tmp_path / "kept.json", os.scandir

    def scandir(path="."):
        if os.path.normcase(os.fspath(path)) == os.path.normcase(str(tmp_path)):
            raise PermissionError(errno.EACCES, "refused", os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert file_replace.rename_may_be_under_way(kept)
    assert not file_replace._replace_under_way(kept)


def test_a_rename_that_ends_before_its_temporary_file_is_looked_for_is_read(tmp_path,
                                                                           monkeypatch):
    """The open missed the file, and by the look beside it the rename was
    done: read then, rather than taken for no file."""
    kept = tmp_path / "kept.json"
    kept.write_text("old", encoding="utf-8")
    real, missed = file_replace.open_shared, []

    def open_during_the_rename(file, *a, **k):
        if not missed:
            missed.append(file)
            raise FileNotFoundError(errno.ENOENT, "missing", str(file))
        return real(file, *a, **k)

    monkeypatch.setattr(file_replace, "open_shared", open_during_the_rename)
    slept = _no_waits(monkeypatch)
    assert _read(kept) == "old" and missed and slept == []


def test_the_rename_pins_read_on_the_loop_as_another_hub_renames_over_them(tmp_path,
                                                                          monkeypatch):
    """The one file every hub of the user's writes, read on the event loop
    while another hub's rename over it is under way: taken for no file, a
    rename would be pinned in an empty table and saved over every other pin
    (session._read_rename_pins).  It cannot be read, and is not."""
    path = tmp_path / "renames.json"
    monkeypatch.setattr(session, "_RENAME_PIN_PATH", path)
    file_replace.temp_beside(path).write_text('{"k": {"title": "t"}}', encoding="utf-8")

    async def on_the_loop():
        return session._read_rename_pins()

    assert asyncio.run(on_the_loop()) is None


@WINDOWS_ONLY
@pytest.mark.parametrize("keeper", ["the title index", "rename pins", "the integrity index"])
def test_the_shared_indexes_written_on_the_loop_wait_a_refusal_out_off_it(tmp_path,
                                                                         monkeypatch, keeper):
    """A pin dropped as the session list resolves a title on the event loop
    (session._apply_rename_pin), say: written there, tried once, a refusal
    lost the drop, and the stale pin came back at the next start.  Through
    the file's lane now, which waits the refusal out on its own thread."""
    save, saved = _KEEPERS[keeper](tmp_path, monkeypatch)
    refused, _slept = refuse_replace(monkeypatch, 2, lambda: held_open_error(32))

    async def on_the_loop():
        save()

    asyncio.run(on_the_loop())
    assert file_replace.drain(10)
    assert len(refused) == 2 and saved(), keeper


# ---------------------------------------------------------------------------
# Lanes: a file the hub also removes is written and removed in the order
# asked, off the event loop (file_replace.write_whole, file_replace.remove)
# ---------------------------------------------------------------------------

def _ask(store, cwd, asked):
    """Save the record with ``x`` each number in *asked* says, or clear it."""
    for what in asked:
        if what == "clear":
            store.clear(cwd, SID)
        else:
            store.save(cwd, SID, {"x": what})


def _on_disk(path):
    """The record's ``x`` as its file has it; None for none there."""
    return _read_json(path)["x"] if path.exists() else None


@WINDOWS_ONLY
def test_a_record_one_of_our_reads_holds_is_written_and_cleared(tmp_path, monkeypatch):
    """For real: another hub of the user's reading the record as this one
    writes it, then clears it.  Neither is refused: the record is replaced,
    then gone, at once, and the reader reads on in what it had.  Until
    2026-12-18 the hub's reads shared no deletion: the clear was refused and
    swallowed, and the record outlived it."""
    store, cwd, path = _store(tmp_path)
    slept = _no_waits(monkeypatch)
    with file_replace.open_retrying(path, "r", encoding="utf-8") as ours:
        store.save(cwd, SID, {"x": 2})
        assert _on_disk(path) == 2
        store.clear(cwd, SID)
        assert not path.exists() and slept == []
        assert json.loads(ours.read())["x"] == 1


@WINDOWS_ONLY
@pytest.mark.parametrize("asked", [[2, "clear"], ["clear", 2], [2, "clear", 3],
                                   [2, 3, "clear"]])
def test_a_records_writes_and_clears_are_made_in_the_order_asked(tmp_path, monkeypatch,
                                                                asked):
    """On the event loop, while a virus scanner holds the record for a
    moment: each returns at once and is made off the loop in the order
    asked -- a clear never overtaken by an earlier write, nor overtaking a
    later one -- and this hub reads each as made from the moment it asks."""
    store, cwd, path = _store(tmp_path)
    left = None if asked[-1] == "clear" else asked[-1]

    async def on_the_loop():
        _ask(store, cwd, asked)
        return (store.load(cwd, SID) or {}).get("x")

    with held_for_a_moment(monkeypatch, path, AS_OPEN_SHARES) as slept:
        assert asyncio.run(on_the_loop()) == left
        assert file_replace.drain(10)
    assert slept and _on_disk(path) == left


def _queue_cleared(tmp_path):
    cwd, cfg = str(tmp_path / "project"), str(tmp_path)
    return (session.queue_file_for_cwd(cwd, SID, cfg),
            lambda n: session.save_persisted_queue(cwd, [f"prompt {n}"], SID, cfg),
            lambda: session.save_persisted_queue(cwd, [], SID, cfg))


def _bg_tasks_cleared(tmp_path):
    cwd, cfg = str(tmp_path / "project"), str(tmp_path)
    return (session.bg_tasks_file_for_cwd(cwd, SID, cfg),
            lambda n: session.save_persisted_bg_tasks(cwd, {f"t{n}": {"name": "build"}},
                                                      SID, cfg),
            lambda: session.save_persisted_bg_tasks(cwd, {}, SID, cfg))


def _moved_cleared(tmp_path):
    cfg = str(tmp_path)
    return (session._session_record_file("moved", SID, cfg),
            lambda n: session.save_moved_record(SID, {"session_id": f"copy-{n}",
                                                      "account": cfg}, cfg),
            lambda: session.forget_moved(SID, cfg))


def _record_cleared(tmp_path):
    store = record_store.RecordStore(lambda: tmp_path / "records", lambda rec: True)
    cwd = str(tmp_path / "project")
    return (store.path_for(cwd, SID), lambda n: store.save(cwd, SID, {"x": n}),
            lambda: store.clear(cwd, SID))


#: Each file the hub removes as well as writes: (its file, a write of it, its
#: removal), made for a test.
_CLEARED = {"a record store's record": _record_cleared, "the queue": _queue_cleared,
            "background tasks": _bg_tasks_cleared, "a moved record": _moved_cleared}


@WINDOWS_ONLY
@pytest.mark.parametrize("cleared", list(_CLEARED))
@pytest.mark.parametrize("order", ["written, then cleared", "cleared, then written"])
def test_every_file_the_hub_clears_is_cleared_in_order_with_its_writes(tmp_path, monkeypatch,
                                                                      cleared, order):
    """On the event loop, while another process holds the file for a moment
    as open() holds it: the clear waits its turn behind the write asked
    before it, and the write asked after it waits for the clear.  Until
    2026-12-18 the clear was made there and then, once: refused, and
    swallowed -- a wakeup's record left to run its turn again, a queue to
    be sent again."""
    path, write, clear = _CLEARED[cleared](tmp_path)
    write(1)

    async def on_the_loop():
        if order.startswith("written"):
            write(2)
            clear()
        else:
            clear()
            write(2)

    with held_for_a_moment(monkeypatch, path, AS_OPEN_SHARES) as slept:
        asyncio.run(on_the_loop())
        assert file_replace.drain(10)
    assert slept and path.exists() == order.startswith("cleared"), cleared


@WINDOWS_ONLY
def test_a_clear_asked_on_the_event_loop_waits_nothing_there(tmp_path, monkeypatch):
    """Its refusals are waited out on its lane's thread, never the loop's,
    which serves every tab."""
    store, cwd, path = _store(tmp_path)
    waited_on: list[str] = []
    a_hub_time(monkeypatch, of=file_replace,
               sleep=lambda secs: waited_on.append(threading.current_thread().name))

    async def on_the_loop():
        store.clear(cwd, SID)
        return threading.current_thread().name

    with held(path):
        loop_thread = asyncio.run(on_the_loop())
        assert file_replace.drain(10)
    assert waited_on and loop_thread not in waited_on
    assert all(name.startswith("file-lane") for name in waited_on)


@WINDOWS_ONLY
def test_a_clear_refused_for_good_empties_the_record_and_says_so(tmp_path, monkeypatch,
                                                                caplog):
    """Held past the lane's second, as open() holds it -- sharing writing:
    emptied in place, which no reader takes for a record -- not this hub,
    not its next start, not another hub, which read the disk -- and logged."""
    store, cwd, path = _store(tmp_path)
    _no_waits(monkeypatch)
    with held(path):
        store.clear(cwd, SID)
        assert path.exists() and path.stat().st_size == 0
    assert file_replace._lanes.staged(path) is None          # the disk says so
    assert store.load(cwd, SID) is None and store.records() == []
    assert [r.levelname for r in caplog.records
            if "could not remove" in r.getMessage()] == ["WARNING"]


@WINDOWS_ONLY
def test_a_clear_neither_removed_nor_emptied_is_taken_for_made_and_tried_again(
        tmp_path, monkeypatch, caplog):
    """Held past the lane's second, sharing reading alone: neither removed
    nor emptied, which is logged as an error.  This hub takes it for
    cleared all the same, and asks again as it exits (drain)."""
    store, cwd, path = _store(tmp_path)
    _no_waits(monkeypatch)
    with held(path, share=1):
        store.clear(cwd, SID)
        assert _on_disk(path) == 1
        assert store.load(cwd, SID) is None and store.records() == []
    assert [r.levelname for r in caplog.records
            if "nor empty it" in r.getMessage()] == ["ERROR"]
    assert file_replace.drain(10) and not path.exists()
    assert file_replace._lanes.staged(path) is None


def test_a_write_after_a_clear_that_failed_is_read(tmp_path, monkeypatch):
    """The record taken for cleared is the hub's again once written."""
    store, cwd, path = _store(tmp_path)
    real = os.unlink

    def refused(p, *a, **k):
        if Path(p) == path:
            raise OSError(None, "Access is denied", str(p), 5)
        return real(p, *a, **k)

    monkeypatch.setattr(file_replace.os, "unlink", refused)
    monkeypatch.setattr(file_replace, "_emptied", lambda p: False)
    _no_waits(monkeypatch)
    store.clear(cwd, SID)
    assert store.load(cwd, SID) is None
    store.save(cwd, SID, {"x": 2})
    assert (store.load(cwd, SID) or {}).get("x") == 2


def test_one_files_lane_does_not_hold_up_anothers(tmp_path, monkeypatch):
    """A file whose write waits -- held by another process -- is written
    once it is let go, its writes in order; another file's write is made
    meanwhile."""
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    real, let_go = file_replace._rename, threading.Event()

    def rename(src, dst):
        if Path(dst) == a:
            assert let_go.wait(10)
        real(src, dst)

    monkeypatch.setattr(file_replace, "_rename", rename)

    async def on_the_loop():
        file_replace.write_whole(a, b"1")
        file_replace.write_whole(a, b"2")
        file_replace.write_whole(b, b"3")
        for _ in range(1000):
            if b.exists():
                return
            await asyncio.sleep(0.01)

    asyncio.run(on_the_loop())
    assert b.read_bytes() == b"3" and not a.exists()
    let_go.set()
    assert file_replace.drain(10) and a.read_bytes() == b"2"


def test_a_write_asked_on_a_lanes_own_thread_is_not_waited_for(tmp_path, monkeypatch):
    """It would wait for itself: made after what that lane is making."""
    a = tmp_path / "a.json"
    real = file_replace._rename

    def rename(src, dst):
        real(src, dst)
        if Path(dst) == a and a.read_bytes() == b"1":
            file_replace.write_whole(a, b"2")           # on the lane's thread

    monkeypatch.setattr(file_replace, "_rename", rename)
    writer = threading.Thread(target=file_replace.write_whole, args=(a, b"1"), daemon=True)
    writer.start()
    writer.join(10)
    assert not writer.is_alive(), "a lane waited for itself"
    assert file_replace.drain(10) and a.read_bytes() == b"2"


def test_off_the_event_loop_a_write_or_removal_is_done_on_return(tmp_path):
    """And says how it went: a removal, whether there was a file."""
    path = tmp_path / "sub" / "f.json"
    file_replace.write_whole(path, b"{}")
    assert path.read_bytes() == b"{}"
    assert file_replace.remove(path) is True and not path.exists()
    assert file_replace.remove(path) is False


def test_a_write_that_fails_is_raised_off_the_loop_and_logged_on_it(tmp_path, monkeypatch,
                                                                   caplog):
    path = tmp_path / "f.json"
    refuse_replace(monkeypatch, 10 ** 6, lambda: OSError(None, "Incorrect function", None, 1))
    with pytest.raises(OSError):
        file_replace.write_whole(path, b"{}")

    async def on_the_loop():
        file_replace.write_whole(path, b"{}")

    caplog.clear()
    asyncio.run(on_the_loop())
    assert file_replace.drain(10)
    assert [r.levelname for r in caplog.records
            if "could not write" in r.getMessage()] == ["WARNING"]
    assert not path.exists() and not list(tmp_path.glob("*.tmp"))


# ---------------------------------------------------------------------------
# A transcript the hub reads can be moved away meanwhile
# ---------------------------------------------------------------------------

def _transcript(tmp_path):
    jsonl = tmp_path / f"{SID}.jsonl"
    jsonl.write_text("".join(json.dumps(rec) + "\n" for rec in (
        {"type": "user", "sessionId": SID, "cwd": str(tmp_path),
         "message": {"role": "user", "content": "hello"}},
        {"type": "custom-title", "customTitle": "kept", "sessionId": SID},
    )), encoding="utf-8")
    return jsonl


#: Readers of a transcript, each by the module it opens through and a call.
_TRANSCRIPT_READERS = {
    "its title": (session, lambda j: session._scan_titles(j, 0)),
    "its records": (session, lambda j: session._records_from(j, 0)),
    "its tail": (session, lambda j: session.read_tail(j)),
    "its directory": (session, lambda j: session.sniff_session_cwd(j)),
    "a copy of it": (copy_session, lambda j: copy_session.copy_session_file(
        j, j.with_name("copy.jsonl"), "copy")),
}


@WINDOWS_ONLY
@pytest.mark.parametrize("reader", list(_TRANSCRIPT_READERS))
def test_a_transcript_the_hub_reads_can_be_moved_away_meanwhile(tmp_path, monkeypatch,
                                                               reader):
    """For real: the hub reads transcripts at length -- for the session
    list, a title, a copy -- while a move sends the original to the Recycle
    Bin, or the repair tool renames a rewrite over it.  Its reads share
    deletion (file_replace.open_shared), so neither is refused, and the read
    goes on in the file it had."""
    module, read = _TRANSCRIPT_READERS[reader]
    jsonl = _transcript(tmp_path)
    moved_away = jsonl.with_name("in-the-recycle-bin.jsonl")
    real, opened = file_replace.open_shared, []

    def open_then_move_away(file, *a, **k):
        f = real(file, *a, **k)
        if Path(file) == jsonl and not opened:
            opened.append(file)
            os.rename(jsonl, moved_away)        # refused by a handle not sharing deletion
        return f

    monkeypatch.setattr(module, "open_shared", open_then_move_away)
    read(jsonl)
    assert opened and moved_away.exists() and not jsonl.exists(), reader


def test_a_lane_makes_the_last_of_what_waits_for_all_of_it(tmp_path, monkeypatch):
    """Each op is the file's whole or its removal, so the last of those
    waiting leaves the file as making each in turn would, and is made for
    them all: a file refused for a second a rename -- a virus scanner on
    each write -- is a second behind at most, not a second per write asked
    meanwhile, which a hub exiting with five seconds to drain may not have,
    leaving an older state than the last on disk (Fable review of
    ``e2e3bbc..5c68577``).  Never out of order: what is asked while that
    one is made is made after it.  Every op asked is answered, with the
    outcome of the one made for it."""
    import queue
    path = tmp_path / "f.json"
    real, entered, gate, made = file_replace._rename, queue.Queue(), threading.Semaphore(0), []

    def rename(src, dst):
        entered.put(Path(src).read_bytes())
        assert gate.acquire(timeout=10)
        made.append(Path(src).read_bytes())
        real(src, dst)

    monkeypatch.setattr(file_replace, "_rename", rename)
    asked = [file_replace._lanes.submit(path, b"1")]
    assert entered.get(timeout=10) == b"1"
    asked += [file_replace._lanes.submit(path, data) for data in (b"2", None, b"3")]
    gate.release()
    assert entered.get(timeout=10) == b"3"          # 2 made for by the removal, made first
    asked.append(file_replace._lanes.submit(path, b"4"))
    gate.release()
    assert entered.get(timeout=10) == b"4"
    gate.release()
    assert file_replace.drain(10)
    assert made == [b"1", b"3", b"4"] and path.read_bytes() == b"4"
    assert [op.result(timeout=0) for op in asked] == [True] * 5


def test_a_removal_a_failed_write_was_to_make_for_is_made(tmp_path, monkeypatch):
    """A record cleared and saved again before its lane got to them: the
    lane made the save alone, for both, and when it failed -- a full disk,
    a temporary name past the 260 characters of a path -- the record was
    left as it had been before the clear, which the hub read back and acted
    on again: a wakeup's turn run once more.  Made in turn, the clear leaves
    no record (Opus review of ``5c68577..d27429f``).  The removal is made
    first, and answered with what it found; the failure is the write's."""
    path = tmp_path / "f.json"
    real, entered, gate = file_replace._rename, threading.Event(), threading.Event()

    def rename(src, dst):
        data = Path(src).read_bytes()
        if data == b"2":
            raise OSError(None, "There is not enough space on the disk", str(src), 112,
                          str(dst))
        entered.set()
        assert gate.wait(10)
        real(src, dst)

    monkeypatch.setattr(file_replace, "_rename", rename)
    file_replace._lanes.submit(path, b"1")
    assert entered.wait(10)                 # the lane busy: the next two wait together
    removed = file_replace._lanes.submit(path, None)
    written = file_replace._lanes.submit(path, b"2")
    gate.set()
    assert file_replace.drain(10)
    assert not path.exists() and file_replace.read_json(path) is None
    assert removed.result(timeout=0) is True
    assert isinstance(written.exception(timeout=0), OSError)
