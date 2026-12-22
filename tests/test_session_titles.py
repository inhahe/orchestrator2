"""Cross-account session-title read/write tests.

Session JSONL files live under ``CLAUDE_CONFIG_DIR/projects/<slug>/``.  A hub
process runs under *one* account's config dir but hosts runtimes bound to
*other* accounts (each ``Config`` carries its own ``config_dir``).  These tests
pin down the account-scoping contract that a previous bug got wrong:

* ``title_from_jsonl`` reads the exact file it's handed (account-correct by
  construction) and prefers ``custom-title`` over ``ai-title``.
* ``read_session_title`` / ``write_session_title`` honour their ``config_dir``
  argument, so a title written to account B lands in account B's tree and is
  read back from there — not from the hub process's own account.
* ``_parse_session_info`` (which feeds the lobby session list) takes its title
  from the file it parses, so account-B sessions show account-B titles.

The bug: reads/writes ignored ``config_dir`` and re-resolved by session id
against the active env account, so renames of another account's session either
failed or wrote to the wrong place, and the lobby showed stale AI summaries.
"""

from __future__ import annotations

import asyncio
import errno
import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import file_replace  # noqa: E402
import session as session_mod  # noqa: E402
from refusals import (  # noqa: E402
    drive_not_mounted, link_to_a_drive_not_mounted, link_to_a_folder_deleted, refuse_open,
)


@pytest.fixture(autouse=True)
def _isolate_title_index(monkeypatch, tmp_path):
    """Keep the title index *and the rename pins* per-test, so tests never read
    or write the real ``~/.orchestrator2_title_index.json`` /
    ``~/.orchestrator2_renames.json``."""
    monkeypatch.setattr(session_mod, "_title_index", {}, raising=False)
    monkeypatch.setattr(session_mod, "_title_index_dirty", set(), raising=False)
    monkeypatch.setattr(
        session_mod, "_TITLE_INDEX_PATH", tmp_path / "_title_index.json",
        raising=False,
    )
    monkeypatch.setattr(session_mod, "_rename_pins", {}, raising=False)
    monkeypatch.setattr(
        session_mod, "_RENAME_PIN_PATH", tmp_path / "_renames.json",
        raising=False,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_account(root: Path, name: str) -> Path:
    """Create a fake ``CLAUDE_CONFIG_DIR`` with an empty projects tree."""
    cfg = root / name
    (cfg / "projects").mkdir(parents=True, exist_ok=True)
    return cfg


def _write_session(cfg_dir: Path, slug: str, session_id: str,
                   records: list[dict]) -> Path:
    proj = cfg_dir / "projects" / slug
    proj.mkdir(parents=True, exist_ok=True)
    jsonl = proj / f"{session_id}.jsonl"
    with jsonl.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")
    return jsonl


# ---------------------------------------------------------------------------
# title_from_jsonl
# ---------------------------------------------------------------------------

def test_title_from_jsonl_prefers_custom_over_ai(tmp_path: Path) -> None:
    jsonl = _write_session(tmp_path, "slug", "sid1", [
        {"type": "ai-title", "aiTitle": "auto summary"},
        {"type": "custom-title", "customTitle": "my rename"},
    ])
    assert session_mod.title_from_jsonl(jsonl) == "my rename"


def test_title_from_jsonl_falls_back_to_ai(tmp_path: Path) -> None:
    jsonl = _write_session(tmp_path, "slug", "sid1", [
        {"type": "ai-title", "aiTitle": "auto summary"},
    ])
    assert session_mod.title_from_jsonl(jsonl) == "auto summary"


def test_title_from_jsonl_last_custom_wins(tmp_path: Path) -> None:
    jsonl = _write_session(tmp_path, "slug", "sid1", [
        {"type": "custom-title", "customTitle": "first"},
        {"type": "custom-title", "customTitle": "second"},
    ])
    assert session_mod.title_from_jsonl(jsonl) == "second"


def test_title_from_jsonl_missing_file_returns_none(tmp_path: Path) -> None:
    assert session_mod.title_from_jsonl(tmp_path / "nope.jsonl") is None


# ---------------------------------------------------------------------------
# Incremental title index — a rename buried mid-file (renamed early, then used
# heavily) must still resolve to the custom title, and a *new* rename appended
# after the file was first indexed must be picked up on the next resolve.
# ---------------------------------------------------------------------------

def _append(jsonl: Path, rec: dict) -> None:
    with jsonl.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


def test_index_picks_up_rename_appended_after_first_scan(tmp_path: Path) -> None:
    jsonl = _write_session(tmp_path, "slug", "sid1", [
        {"type": "ai-title", "aiTitle": "auto summary"},
        {"type": "user", "message": {"content": "hi"}},
    ])
    # First resolve indexes the file at its current size -> ai title.
    assert session_mod._resolve_title(jsonl) == "auto summary"
    # User renames later; the custom-title lands in the appended region.
    _append(jsonl, {"type": "custom-title", "customTitle": "my rename"})
    assert session_mod._resolve_title(jsonl) == "my rename"


def test_index_retains_buried_custom_after_more_activity(tmp_path: Path) -> None:
    jsonl = _write_session(tmp_path, "slug", "sid1", [
        {"type": "ai-title", "aiTitle": "auto summary"},
        {"type": "custom-title", "customTitle": "my rename"},
    ])
    assert session_mod._resolve_title(jsonl) == "my rename"
    # Heavy subsequent use buries the custom-title far from head and tail.
    for i in range(50):
        _append(jsonl, {"type": "user", "message": {"content": f"msg {i}"}})
    # The index remembers it — no re-scan of the whole file needed.
    assert session_mod._resolve_title(jsonl) == "my rename"
    # A second rename is still caught.
    _append(jsonl, {"type": "custom-title", "customTitle": "renamed again"})
    assert session_mod._resolve_title(jsonl) == "renamed again"


def test_index_persists_and_reloads(tmp_path: Path, monkeypatch) -> None:
    """flush_title_index writes to disk; a fresh in-memory index reloads it."""
    idx_path = tmp_path / "idx.json"
    monkeypatch.setattr(session_mod, "_TITLE_INDEX_PATH", idx_path)
    monkeypatch.setattr(session_mod, "_title_index", {})
    jsonl = _write_session(tmp_path, "slug", "sid1", [
        {"type": "custom-title", "customTitle": "persisted title"},
    ])
    assert session_mod._resolve_title(jsonl) == "persisted title"
    session_mod.flush_title_index()
    assert idx_path.exists()
    # Simulate a fresh process: drop the in-memory index, reload from disk.
    monkeypatch.setattr(session_mod, "_title_index", None)
    reloaded = session_mod._load_title_index()
    assert str(jsonl) in reloaded
    assert reloaded[str(jsonl)]["custom"] == "persisted title"


def _others(tmp_path: Path) -> dict:
    """Two titles another hub of the user's has scanned and flushed, of
    transcripts of another account's that are there: their entries."""
    cfg = _make_account(tmp_path, "account-other")
    return {str(_write_session(cfg, "slug", sid, [])): entry for sid, entry in (
        ("a", {"size": 10, "mtime": 1.0, "custom": "A", "ai": None}),
        ("b", {"size": 20, "mtime": 2.0, "custom": None, "ai": "B"}))}


def _gone(tmp_path: Path, sid: str = "deleted") -> str:
    """The key of a transcript another hub scanned and flushed, deleted
    since from its project folder, which is there."""
    jsonl = _write_session(_make_account(tmp_path, "account-other"), "slug", sid, [])
    jsonl.unlink()
    return str(jsonl)


def test_a_title_index_that_cannot_be_read_is_not_saved_over(tmp_path: Path,
                                                             monkeypatch) -> None:
    """First looked up on the event loop as another hub's flush renames over
    it, or a scanner holds it: taken for empty -- every transcript scanned
    again, which the index exists to spare -- and the next flush saved this
    hub's few titles over every hub's (Opus and Fable reviews of
    ``e2e3bbc..5c68577``).  Empty for this run's lookups; the flush writes
    over what the file holds."""
    idx_path, others = tmp_path / "_title_index.json", _others(tmp_path)
    idx_path.write_text(json.dumps(others), encoding="utf-8")
    monkeypatch.setattr(session_mod, "_title_index", None)
    refused, _slept = refuse_open(monkeypatch, 1, suffix="_title_index.json")

    async def first_looked_up_on_the_loop():
        return session_mod._load_title_index()

    assert asyncio.run(first_looked_up_on_the_loop()) == {} and len(refused) == 1
    jsonl = _write_session(tmp_path, "slug", "sid1",
                           [{"type": "custom-title", "customTitle": "mine"}])
    assert session_mod._resolve_title(jsonl) == "mine"
    session_mod.flush_title_index()
    kept = json.loads(idx_path.read_bytes())
    assert {k: kept[k] for k in others} == others and kept[str(jsonl)]["custom"] == "mine"


def test_a_title_index_that_cannot_be_read_as_it_flushes_is_flushed_later(
        tmp_path: Path, monkeypatch) -> None:
    """Not written over what cannot be read -- nor pruned, which writes it
    -- and kept to flush next time, when an entry of a transcript gone
    since goes."""
    import file_replace
    idx_path, others, gone = tmp_path / "_title_index.json", _others(tmp_path), _gone(tmp_path)
    on_disk = {**others, gone: {"size": 5, "mtime": 1.0, "custom": "G", "ai": None}}
    idx_path.write_text(json.dumps(on_disk), encoding="utf-8")
    jsonl = _write_session(tmp_path, "slug", "sid1",
                           [{"type": "custom-title", "customTitle": "mine"}])
    assert session_mod._resolve_title(jsonl) == "mine"
    refuse_open(monkeypatch, file_replace._TRIES, suffix="_title_index.json")
    session_mod.flush_title_index()
    assert json.loads(idx_path.read_bytes()) == on_disk
    assert session_mod._title_index_dirty == {str(jsonl)}
    session_mod.flush_title_index()                  # let go by now
    assert json.loads(idx_path.read_bytes()) == {**others,
                                                 str(jsonl): session_mod._title_index[str(jsonl)]}


def test_a_flush_puts_back_no_entry_this_hub_only_loaded(tmp_path: Path,
                                                         monkeypatch) -> None:
    """This hub loaded X's entry at its start, another hub has scanned X on
    and flushed since, and this hub flushes a title it scanned: its whole
    table written over the file's put X's entry back as this hub had loaded
    it -- the other hub's next start scanned X again from there, the
    transcript scan the index exists to spare (Opus review of
    ``5c68577..d27429f``).  A flush writes what this hub scanned, only."""
    idx_path = tmp_path / "_title_index.json"
    other = next(iter(_others(tmp_path)))
    idx_path.write_text(json.dumps({other: {"size": 10, "mtime": 1.0, "custom": "X",
                                            "ai": None}}), encoding="utf-8")
    monkeypatch.setattr(session_mod, "_title_index", None)
    assert session_mod._load_title_index()[other]["size"] == 10     # this hub's start
    scanned_on = {"size": 5000, "mtime": 2.0, "custom": "X", "ai": "summary"}
    idx_path.write_text(json.dumps({other: scanned_on}), encoding="utf-8")
    jsonl = _write_session(tmp_path, "slug", "sid1",
                           [{"type": "custom-title", "customTitle": "mine"}])
    assert session_mod._resolve_title(jsonl) == "mine"
    session_mod.flush_title_index()
    kept = json.loads(idx_path.read_bytes())
    assert kept[other] == scanned_on and kept[str(jsonl)]["custom"] == "mine"


# ---------------------------------------------------------------------------
# The entries of transcripts that are gone are dropped, those of transcripts
# missing only for now kept (session._gone_transcripts)
# ---------------------------------------------------------------------------

def _entry(custom: str) -> dict:
    return {"size": 10, "mtime": 1.0, "custom": custom, "ai": None}


def _flushed(tmp_path: Path, on_disk: dict, title: str = "mine") -> dict:
    """The title index as a flush leaves it when its file holds *on_disk*,
    written by other hubs since this hub's start, and this hub has scanned
    a title of its own, *title* -- found there too, and taken out."""
    idx_path = tmp_path / "_title_index.json"
    idx_path.write_text(json.dumps(on_disk), encoding="utf-8")
    jsonl = tmp_path / "projects" / "slug" / "sid1.jsonl"
    jsonl.parent.mkdir(parents=True, exist_ok=True)
    _append(jsonl, {"type": "custom-title", "customTitle": title})
    assert session_mod._resolve_title(jsonl) == title
    session_mod.flush_title_index()
    kept = json.loads(idx_path.read_bytes())
    assert kept.pop(str(jsonl))["custom"] == title
    return kept


def _deleted_with_its_folder(tmp_path: Path) -> str:
    """The CLI's clean-up of old transcripts removes a project folder it
    empties."""
    jsonl = _write_session(_make_account(tmp_path, "account-other"), "cleaned-up", "old", [])
    jsonl.unlink()
    jsonl.parent.rmdir()
    return str(jsonl)


def _deleted_with_its_accounts_projects(tmp_path: Path) -> str:
    """The account's folder is there, its ``projects`` not."""
    account = tmp_path / "account-emptied"
    account.mkdir()
    return str(account / "projects" / "slug" / "old.jsonl")


def _in_a_project_folder_linked_to_a_folder_deleted(tmp_path: Path) -> str:
    """Its project folder, moved off the system drive, a link to a folder
    deleted since from one that is there."""
    projects = _make_account(tmp_path, "account-other") / "projects"
    return str(link_to_a_folder_deleted(projects / "linked-deleted") / "old.jsonl")


def _beside_a_write_that_died(tmp_path: Path) -> str:
    """A repair killed before its rename, its rewrite left beside the
    transcript deleted since."""
    jsonl = Path(_gone(tmp_path, "repaired-once"))
    tmp = jsonl.with_name(jsonl.name + ".repair.tmp")
    tmp.write_text("{}\n", encoding="utf-8")
    long_ago = time.time() - session_mod._DIED_WRITE_S - 60
    os.utime(tmp, (long_ago, long_ago))
    return str(jsonl)


_GONE = {"deleted from its project folder": _gone,
         "deleted with its project folder": _deleted_with_its_folder,
         "deleted with its account's projects": _deleted_with_its_accounts_projects,
         "in a project folder linked to a folder deleted":
             _in_a_project_folder_linked_to_a_folder_deleted,
         "beside a write that died": _beside_a_write_that_died,
         "a name no file can have": lambda tmp_path: str(
             _make_account(tmp_path, "account-other") / "projects" / "no\0file.jsonl")}


def _refuse_stat(monkeypatch, path: Path) -> None:
    """os.stat refused for *path*, and only for it: an ACL, a share that
    answers nothing of it."""
    real, refused = os.stat, os.path.normcase(str(path))

    def stat(p, *args, **kwargs):
        if isinstance(p, (str, os.PathLike)) and os.path.normcase(os.fspath(p)) == refused:
            raise PermissionError(errno.EACCES, "refused", os.fspath(p))
        return real(p, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)


def _away(tmp_path: Path, slug: str = "slug") -> Path:
    """A transcript of another account's, made and deleted again."""
    jsonl = _write_session(_make_account(tmp_path, "account-other"), slug, "away", [])
    jsonl.unlink()
    return jsonl


def _on_a_drive_not_mounted(tmp_path: Path, monkeypatch) -> str:
    """No folder up to its drive's root is there: a network share offline
    looks the same."""
    return str(drive_not_mounted() / "Users" / "someone" / ".claude" / "projects" / "slug"
               / "away.jsonl")


def _in_a_project_folder_linked_to_a_drive_not_mounted(tmp_path: Path, monkeypatch) -> str:
    """Its project folder, a large one moved off the system drive, a link to
    a folder on a drive not mounted: the link is there, what it leads to
    not."""
    projects = _make_account(tmp_path, "account-other") / "projects"
    return str(link_to_a_drive_not_mounted(projects / "moved") / "away.jsonl")


def _in_an_account_linked_to_a_drive_not_mounted(tmp_path: Path, monkeypatch) -> str:
    account = link_to_a_drive_not_mounted(tmp_path / "account-moved")
    return str(account / "projects" / "slug" / "away.jsonl")


def _in_a_project_folder_linked_under_a_drives_root(tmp_path: Path, monkeypatch) -> str:
    """Its project folder a link to a folder straight under a drive's root,
    missing: that drive's letter may name another volume for now, whose
    root is there all the same."""
    projects = _make_account(tmp_path, "account-other") / "projects"
    link = link_to_a_folder_deleted(projects / "linked-to-a-root")
    under_a_root, real = Path(tmp_path.anchor) / "orch2-not-this-volume", os.readlink

    def readlink(path, *args, **kwargs):
        if os.path.normcase(os.fspath(path)) == os.path.normcase(str(link)):
            return str(under_a_root)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "readlink", readlink)
    return str(link / "away.jsonl")


def _in_an_account_moved_away(tmp_path: Path, monkeypatch) -> str:
    """Its account's folder moved away for a while, the folder that held it
    there: which cannot be told from one deleted."""
    return str(tmp_path / "account-moved-away" / "projects" / "slug" / "away.jsonl")


def _on_a_drive_whose_letter_names_another_volume(tmp_path: Path, monkeypatch) -> str:
    """A drive's root is there whatever volume is mounted on it."""
    return str(Path(tmp_path.anchor) / "orch2-not-this-volume" / ".claude" / "projects"
               / "slug" / "away.jsonl")


def _being_renamed_over(tmp_path: Path, monkeypatch) -> str:
    """For the moment a rename over it takes it is missing, the write's
    temporary file beside it."""
    jsonl = _away(tmp_path)
    file_replace.temp_beside(jsonl).write_text("{}\n", encoding="utf-8")
    return str(jsonl)


def _being_repaired(tmp_path: Path, monkeypatch) -> str:
    """The repair tool's rewrite being put in place: renamed with
    os.replace, which does not stamp it as the rename begins, after a
    verification that may take minutes on a large transcript."""
    jsonl = _away(tmp_path)
    tmp = jsonl.with_name(jsonl.name + ".repair.tmp")
    tmp.write_text("{}\n", encoding="utf-8")
    long_ago = time.time() - 3600
    os.utime(tmp, (long_ago, long_ago))
    return str(jsonl)


def _renamed_over_as_it_is_looked_at(tmp_path: Path, monkeypatch) -> str:
    """Missing at the first look, there again by the second: the rename over
    it ended before its folder was listed.  A folder of its own, listed
    between its own two looks."""
    jsonl, real = _away(tmp_path, "renamed-over"), session_mod.temporary_files

    def rename_ends(folder):
        if Path(folder) == jsonl.parent:
            jsonl.write_text("{}\n", encoding="utf-8")
        return real(folder)

    monkeypatch.setattr(session_mod, "temporary_files", rename_ends)
    return str(jsonl)


def _that_cannot_be_looked_at(tmp_path: Path, monkeypatch) -> str:
    jsonl = _write_session(_make_account(tmp_path, "account-other"), "slug", "refused", [])
    _refuse_stat(monkeypatch, jsonl)
    return str(jsonl)


def _in_a_folder_that_cannot_be_looked_at(tmp_path: Path, monkeypatch) -> str:
    jsonl = _make_account(tmp_path, "account-other") / "projects" / "refused" / "away.jsonl"
    _refuse_stat(monkeypatch, jsonl.parent)
    return str(jsonl)


def _in_a_folder_that_cannot_be_listed(tmp_path: Path, monkeypatch) -> str:
    jsonl, real = _away(tmp_path, "unlisted"), os.scandir

    def scandir(path="."):
        if os.path.normcase(os.fspath(path)) == os.path.normcase(str(jsonl.parent)):
            raise PermissionError(errno.EACCES, "refused", os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    return str(jsonl)


def _under_a_folder_that_cannot_be_looked_at(tmp_path: Path, monkeypatch) -> str:
    """Its account's ``projects`` cannot be looked at; the account's folder
    is there."""
    jsonl = tmp_path / "share" / "projects" / "slug" / "away.jsonl"
    jsonl.parents[2].mkdir()
    _refuse_stat(monkeypatch, jsonl.parent.parent)
    return str(jsonl)


_MISSING_FOR_NOW = {"on a drive not mounted": _on_a_drive_not_mounted,
                    "in a project folder linked to a drive not mounted":
                        _in_a_project_folder_linked_to_a_drive_not_mounted,
                    "in an account linked to a drive not mounted":
                        _in_an_account_linked_to_a_drive_not_mounted,
                    "in a project folder linked under a drive's root":
                        _in_a_project_folder_linked_under_a_drives_root,
                    "in an account moved away": _in_an_account_moved_away,
                    "on a drive whose letter names another volume":
                        _on_a_drive_whose_letter_names_another_volume,
                    "being renamed over": _being_renamed_over,
                    "being repaired": _being_repaired,
                    "renamed over as it is looked at": _renamed_over_as_it_is_looked_at,
                    "that cannot be looked at": _that_cannot_be_looked_at,
                    "in a folder that cannot be looked at": _in_a_folder_that_cannot_be_looked_at,
                    "in a folder that cannot be listed": _in_a_folder_that_cannot_be_listed,
                    "under a folder that cannot be looked at":
                        _under_a_folder_that_cannot_be_looked_at}


@pytest.mark.parametrize("how", list(_GONE))
def test_a_flush_drops_the_entries_of_transcripts_that_are_gone(tmp_path: Path, how) -> None:
    """Any hub's: the file every hub of the user's shares must not only ever
    grow."""
    others = _others(tmp_path)
    assert _flushed(tmp_path, {**others, _GONE[how](tmp_path): _entry("G")}) == others


@pytest.mark.parametrize("how", list(_MISSING_FOR_NOW))
def test_a_flush_keeps_the_entries_of_transcripts_missing_only_for_now(tmp_path: Path,
                                                                       monkeypatch,
                                                                       how) -> None:
    """Dropped, each would be scanned whole again once back: what is missing
    must be the transcript, not the ground it stands on.  One that is gone
    goes in the same flush."""
    others, gone = _others(tmp_path), _gone(tmp_path)
    away = _MISSING_FOR_NOW[how](tmp_path, monkeypatch)
    assert _flushed(tmp_path, {**others, gone: _entry("G"), away: _entry("Away")}) == {
        **others, away: _entry("Away")}


def test_a_flush_lists_each_folder_transcripts_are_missing_from_once(tmp_path: Path,
                                                                     monkeypatch) -> None:
    """Most transcripts are there, and their folders, which may hold
    thousands, are never listed; a folder the CLI's clean-up has deleted
    hundreds from is listed once, not once for each."""
    others, listed = _others(tmp_path), []
    gone = [_gone(tmp_path, sid) for sid in ("d1", "d2", "d3")]
    real = session_mod.temporary_files
    monkeypatch.setattr(session_mod, "temporary_files",
                        lambda folder: listed.append(Path(folder)) or real(folder))
    assert _flushed(tmp_path, {**others, **{g: _entry("G") for g in gone}}) == others
    assert listed == [Path(gone[0]).parent]


def test_a_flush_looks_at_no_transcript_on_a_drive_not_mounted(tmp_path: Path,
                                                               monkeypatch) -> None:
    """A share offline may take seconds to answer each look: each folder of
    its account's on the way up is looked at once a flush, and no transcript
    on it at all."""
    folder = drive_not_mounted() / "Users" / "someone" / ".claude" / "projects" / "slug"
    away = {str(folder / f"away{n}.jsonl"): _entry("Away") for n in range(3)}
    looked, real = [], session_mod._there
    monkeypatch.setattr(session_mod, "_there",
                        lambda path: looked.append(Path(path)) or real(path))
    others = _others(tmp_path)
    assert _flushed(tmp_path, {**others, **away}) == {**others, **away}
    on_it = [path for path in looked if path.drive == folder.drive]
    assert sorted(on_it) == sorted(set(on_it)) == sorted([folder, *folder.parents[:2]])


def test_a_flush_looks_at_the_transcripts_at_most_every_so_often(tmp_path: Path) -> None:
    """A lobby open flushes every few seconds while a session runs, and each
    look at every entry's transcript would cost a stat each."""
    others = _others(tmp_path)
    first, then = _gone(tmp_path, "first"), _gone(tmp_path, "then")
    assert _flushed(tmp_path, {**others, first: _entry("G")}) == others
    on_disk = {**others, then: _entry("G")}
    assert _flushed(tmp_path, on_disk, "again") == on_disk
    session_mod._pruned_at[session_mod._TITLE_INDEX_PATH] -= session_mod._PRUNE_EVERY_S
    assert _flushed(tmp_path, on_disk, "once more") == others


def test_a_flush_keeps_what_another_hub_flushes_as_it_looks(tmp_path: Path,
                                                            monkeypatch) -> None:
    """The looks may take seconds -- a share slow to answer -- and are made
    before the file the flush's pruning writes over is read: another hub's
    titles flushed meanwhile are kept."""
    idx_path, others, gone = tmp_path / "_title_index.json", _others(tmp_path), _gone(tmp_path)
    theirs = {str(_write_session(_make_account(tmp_path, "account-other"), "slug", "new",
                                 [])): _entry("New")}
    real = session_mod._gone_transcripts

    def looks_as_another_hub_flushes(*args):
        found = real(*args)
        idx_path.write_text(json.dumps({**json.loads(idx_path.read_bytes()), **theirs}),
                            encoding="utf-8")
        return found

    monkeypatch.setattr(session_mod, "_gone_transcripts", looks_as_another_hub_flushes)
    assert _flushed(tmp_path, {**others, gone: _entry("G")}) == {**others, **theirs}


def test_a_flush_whose_pruning_cannot_be_written_prunes_at_the_next(tmp_path: Path,
                                                                    monkeypatch) -> None:
    """A pruning is taken for made only once its file is written: one that
    failed is made again at the next flush, not an hour on."""
    others, gone = _others(tmp_path), _gone(tmp_path)
    real, failed = session_mod.write_whole, []

    def write_whole(path, data):
        if gone not in json.loads(data) and not failed:
            failed.append(path)
            raise OSError(errno.EACCES, "refused", str(path))
        real(path, data)

    monkeypatch.setattr(session_mod, "write_whole", write_whole)
    idx_path = tmp_path / "_title_index.json"
    idx_path.write_text(json.dumps({**others, gone: _entry("G")}), encoding="utf-8")
    jsonl = _write_session(tmp_path, "slug", "sid1", [])
    for title in ("mine", "again"):
        _append(jsonl, {"type": "custom-title", "customTitle": title})
        assert session_mod._resolve_title(jsonl) == title
        session_mod.flush_title_index()
    kept = json.loads(idx_path.read_bytes())
    assert failed and kept.pop(str(jsonl))["custom"] == "again" and kept == others


@pytest.mark.parametrize("writer", ["a flush", "a rename"])
def test_a_key_that_is_no_absolute_path_is_kept(tmp_path: Path, monkeypatch, writer) -> None:
    """Never looked for as a file -- against the hub's working directory --
    nor taken for the session id an older hub keys the integrity index by:
    a title's or a pin's, kept."""
    key = "account/projects/slug/kept.jsonl"
    if writer == "a flush":
        others = _others(tmp_path)
        assert _flushed(tmp_path, {**others, _gone(tmp_path): _entry("G"),
                                   key: _entry("K")}) == {**others, key: _entry("K")}
    else:
        assert set(_renamed_with_pins(tmp_path, monkeypatch, [key, _gone(tmp_path)])) == {key}


@pytest.mark.parametrize("due", [True, False], ids=["pruning due", "pruning not due"])
@pytest.mark.parametrize("writer", ["a flush", "a rename"])
def test_a_write_on_the_event_loop_fails_at_once_its_own_entry_kept(tmp_path: Path,
                                                                   monkeypatch,
                                                                   writer, due) -> None:
    """The looks at every entry's transcript may take seconds -- a share
    slow to answer -- and would stall everything the loop serves.  A write
    asked there fails every time, a pruning due or not -- not once an hour,
    when one is -- once what it writes is on its way: none of it lost."""
    jsonl = _write_session(_acct(tmp_path, monkeypatch), "slug",
                           "19191919-1919-1919-1919-191919191919",
                           [{"type": "custom-title", "customTitle": "OS"}])
    path = session_mod._TITLE_INDEX_PATH if writer == "a flush" else session_mod._RENAME_PIN_PATH
    if not due:
        session_mod._pruned_at[path] = time.monotonic()
    assert session_mod._resolve_title(jsonl) == "OS"

    async def on_the_loop():
        if writer == "a flush":
            session_mod.flush_title_index()
        else:
            session_mod.write_session_title(jsonl.stem, "OSc", str(jsonl.parents[2]))

    with pytest.raises(AssertionError):
        asyncio.run(on_the_loop())
    assert file_replace.drain(10)
    kept = json.loads(path.read_bytes())[str(jsonl)]
    assert kept["custom" if writer == "a flush" else "title"] == (
        "OS" if writer == "a flush" else "OSc")


def test_a_flush_drops_the_gone_from_the_file_as_it_is_not_as_this_hub_loaded_it(
        tmp_path: Path, monkeypatch) -> None:
    """This hub loaded the entry of a transcript deleted since, and another
    hub has flushed titles of its own since this hub's start: the gone
    entry goes, and the other hub's stay."""
    idx_path, others, gone = tmp_path / "_title_index.json", _others(tmp_path), _gone(tmp_path)
    idx_path.write_text(json.dumps({gone: _entry("G")}), encoding="utf-8")
    monkeypatch.setattr(session_mod, "_title_index", None)
    assert set(session_mod._load_title_index()) == {gone}          # this hub's start
    assert _flushed(tmp_path, {gone: _entry("G"), **others}) == others


# ---------------------------------------------------------------------------
# read/write with config_dir scoping
# ---------------------------------------------------------------------------

def test_read_write_scoped_to_account(tmp_path: Path, monkeypatch) -> None:
    """A title written to account B is read back from account B — even when the
    process env points at account A and account A has a same-id session."""
    acct_a = _make_account(tmp_path, "account-a")
    acct_b = _make_account(tmp_path, "account-b")
    # Hub process runs under account A.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(acct_a))

    sid = "11111111-1111-1111-1111-111111111111"
    # Same session id exists in *both* accounts (different content).
    _write_session(acct_a, "slug", sid, [
        {"type": "ai-title", "aiTitle": "A auto"},
    ])
    _write_session(acct_b, "slug", sid, [
        {"type": "ai-title", "aiTitle": "B auto"},
    ])

    # Reads honour config_dir.
    assert session_mod.read_session_title(sid, str(acct_a)) == "A auto"
    assert session_mod.read_session_title(sid, str(acct_b)) == "B auto"

    # Write to account B; must not touch account A.
    session_mod.write_session_title(sid, "B renamed", str(acct_b))
    assert session_mod.read_session_title(sid, str(acct_b)) == "B renamed"
    assert session_mod.read_session_title(sid, str(acct_a)) == "A auto"


# ---------------------------------------------------------------------------
# _parse_session_info (lobby list) reads the file it parses
# ---------------------------------------------------------------------------

def test_parse_session_info_uses_file_title(tmp_path: Path, monkeypatch) -> None:
    """The lobby list must show the parsed file's own title, not one
    re-resolved by id against the process env account."""
    acct_a = _make_account(tmp_path, "account-a")
    acct_b = _make_account(tmp_path, "account-b")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(acct_a))

    sid = "33333333-3333-3333-3333-333333333333"
    # Account A holds a stale AI title for the same id; account B holds the
    # user's rename.  Parsing B's file must yield B's rename.
    _write_session(acct_a, "slug", sid, [
        {"type": "ai-title", "aiTitle": "stale A summary"},
        {"type": "user", "message": {"content": "hi"}, "cwd": "/x"},
    ])
    jsonl_b = _write_session(acct_b, "slug", sid, [
        {"type": "custom-title", "customTitle": "B rename"},
        {"type": "user", "message": {"content": "hi"}, "cwd": "/x"},
    ])

    info = session_mod._parse_session_info(jsonl_b, "slug")
    assert info is not None
    assert info["title"] == "B rename"


# ---------------------------------------------------------------------------
# Sticky renames: the CLI re-stamps its cached title at EOF forever
# ---------------------------------------------------------------------------
#
# `reAppendSessionMetadata()` re-appends the CLI's in-memory title on every
# compaction and on resume, and only absorbs an external rename if that record
# is still inside the last 64 KiB.  On a busy session it isn't, so the stale
# title keeps landing at EOF and "last record wins" hands it the vote.  These
# tests use a helper that fakes exactly that: append the *old* title again.

def _cli_restamp(jsonl: Path, title: str) -> None:
    """Simulate the CLI re-appending its (stale) cached title at EOF."""
    with jsonl.open("a", encoding="utf-8") as f:
        f.write(json.dumps(
            {"type": "custom-title", "customTitle": title},
            separators=(",", ":"),
        ) + "\n")


def _acct(tmp_path: Path, monkeypatch) -> Path:
    cfg = _make_account(tmp_path, "account-a")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    # Force the manual-append path; the SDK helper isn't importable offline
    # anyway, but be explicit so the test doesn't depend on that.
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)
    return cfg


def test_rename_survives_a_stale_cli_restamp(tmp_path: Path, monkeypatch) -> None:
    """The reported bug: /rename OSc, then the title reverts to OS on reload."""
    cfg = _acct(tmp_path, monkeypatch)
    sid = "44444444-4444-4444-4444-444444444444"
    jsonl = _write_session(cfg, "slug", sid, [
        {"type": "custom-title", "customTitle": "OS"},
    ])

    session_mod.write_session_title(sid, "OSc", str(cfg))
    assert session_mod.read_session_title(sid, str(cfg)) == "OSc"

    # The CLI compacts (or is resumed) and re-appends its stale cached title.
    _cli_restamp(jsonl, "OS")
    assert session_mod.title_from_jsonl(jsonl) == "OSc"

    # ...and keeps doing it, forever.
    for _ in range(20):
        _cli_restamp(jsonl, "OS")
    assert session_mod.read_session_title(sid, str(cfg)) == "OSc"


def test_a_chain_of_renames_treats_every_earlier_title_as_stale(
    tmp_path: Path, monkeypatch,
) -> None:
    """A → B → C: a re-stamp of *either* A or B must not resurrect."""
    cfg = _acct(tmp_path, monkeypatch)
    sid = "55555555-5555-5555-5555-555555555555"
    jsonl = _write_session(cfg, "slug", sid, [
        {"type": "custom-title", "customTitle": "A"},
    ])

    session_mod.write_session_title(sid, "B", str(cfg))
    session_mod.write_session_title(sid, "C", str(cfg))
    assert session_mod.title_from_jsonl(jsonl) == "C"

    _cli_restamp(jsonl, "A")
    assert session_mod.title_from_jsonl(jsonl) == "C"
    _cli_restamp(jsonl, "B")
    assert session_mod.title_from_jsonl(jsonl) == "C"


def test_a_genuine_third_party_rename_wins_and_drops_the_pin(
    tmp_path: Path, monkeypatch,
) -> None:
    """A title we've never written or seen is a real newer intent (someone typed
    /rename inside the CLI).  We must yield to it, and stop overriding."""
    cfg = _acct(tmp_path, monkeypatch)
    sid = "66666666-6666-6666-6666-666666666666"
    jsonl = _write_session(cfg, "slug", sid, [
        {"type": "custom-title", "customTitle": "OS"},
    ])
    session_mod.write_session_title(sid, "OSc", str(cfg))

    _cli_restamp(jsonl, "renamed in the CLI")
    assert session_mod.title_from_jsonl(jsonl) == "renamed in the CLI"

    # The pin is gone, so even a later stamp of the pre-rename value stands.
    _cli_restamp(jsonl, "OS")
    assert session_mod.title_from_jsonl(jsonl) == "OS"


def test_the_pin_does_not_leak_across_sessions(tmp_path: Path, monkeypatch) -> None:
    """Pins are keyed by JSONL path, so renaming one session must not retitle
    another — including the same session id under a different account."""
    cfg_a = _make_account(tmp_path, "account-a")
    cfg_b = _make_account(tmp_path, "account-b")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg_a))
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)

    sid = "77777777-7777-7777-7777-777777777777"
    _write_session(cfg_a, "slug", sid, [{"type": "custom-title", "customTitle": "OS"}])
    jsonl_b = _write_session(cfg_b, "slug", sid,
                             [{"type": "custom-title", "customTitle": "OS"}])

    session_mod.write_session_title(sid, "OSc", str(cfg_a))
    assert session_mod.read_session_title(sid, str(cfg_a)) == "OSc"
    assert session_mod.title_from_jsonl(jsonl_b) == "OS"


def test_the_pin_survives_a_restart(tmp_path: Path, monkeypatch) -> None:
    """The pin is the only record of the user's intent, so it must be written
    through to disk at rename time — not held in memory until some flush."""
    cfg = _acct(tmp_path, monkeypatch)
    sid = "88888888-8888-8888-8888-888888888888"
    jsonl = _write_session(cfg, "slug", sid, [
        {"type": "custom-title", "customTitle": "OS"},
    ])
    session_mod.write_session_title(sid, "OSc", str(cfg))
    _cli_restamp(jsonl, "OS")

    # Drop every in-process cache, as a fresh `python server.py` would.
    monkeypatch.setattr(session_mod, "_rename_pins", None, raising=False)
    monkeypatch.setattr(session_mod, "_title_index", {}, raising=False)
    assert session_mod.title_from_jsonl(jsonl) == "OSc"


# ---------------------------------------------------------------------------
# A pin table this hub cannot read, or another hub has changed since
# ---------------------------------------------------------------------------

def _pins_on_disk(tmp_path: Path) -> dict:
    """The pin file as it is, read past any made-up refusal (Path.read_bytes
    opens through io.open, which refusals.refuse_open leaves alone)."""
    return json.loads((tmp_path / "_renames.json").read_bytes())


def _another_hubs_pin(cfg: Path, tmp_path: Path) -> str:
    """A pin of another session's, written to the pin file as another hub of
    the user's would: its key."""
    jsonl = _write_session(cfg, "slug", "99999999-9999-9999-9999-999999999999",
                           [{"type": "custom-title", "customTitle": "X"}])
    path = tmp_path / "_renames.json"
    pins = json.loads(path.read_bytes()) if path.exists() else {}
    pins[str(jsonl)] = {"title": "Kept", "stale": ["X"], "at": 1.0}
    path.write_text(json.dumps(pins), encoding="utf-8")
    return str(jsonl)


def test_a_pin_table_that_cannot_be_read_is_not_saved_over(tmp_path: Path,
                                                           monkeypatch) -> None:
    """Taken for an empty table -- Windows refusing it on the event loop,
    where a moment's refusal is not waited out -- the next rename saved
    over every pin."""
    cfg = _acct(tmp_path, monkeypatch)
    other = _another_hubs_pin(cfg, tmp_path)
    sid = "12121212-1212-1212-1212-121212121212"
    _write_session(cfg, "slug", sid, [{"type": "custom-title", "customTitle": "OS"}])
    monkeypatch.setattr(session_mod, "_rename_pins", None, raising=False)
    refuse_open(monkeypatch, 10 ** 6, suffix="_renames.json")
    session_mod.write_session_title(sid, "OSc", str(cfg))
    assert _pins_on_disk(tmp_path)[other]["title"] == "Kept"


def test_a_pin_table_refused_on_the_event_loop_is_read_again(tmp_path: Path,
                                                             monkeypatch) -> None:
    """Not kept as an empty table for the rest of the run, every pin
    ignored: read again at the next title resolved."""
    other = _another_hubs_pin(_acct(tmp_path, monkeypatch), tmp_path)
    monkeypatch.setattr(session_mod, "_rename_pins", None, raising=False)
    refused, _slept = refuse_open(monkeypatch, 1, suffix="_renames.json")

    async def on_the_loop():
        return session_mod._load_rename_pins()

    assert asyncio.run(on_the_loop()) == {} and len(refused) == 1
    assert session_mod._load_rename_pins()[other]["title"] == "Kept"


def test_a_rename_keeps_the_pins_another_hub_made_since(tmp_path: Path,
                                                        monkeypatch) -> None:
    """Every hub of the user's keeps its pins in the one file: a rename is
    pinned in the table as the file has it, not as this hub read it."""
    cfg = _acct(tmp_path, monkeypatch)
    sid = "13131313-1313-1313-1313-131313131313"
    jsonl = _write_session(cfg, "slug", sid, [{"type": "custom-title", "customTitle": "OS"}])
    assert session_mod._load_rename_pins() == {}      # read by this hub before
    other = _another_hubs_pin(cfg, tmp_path)
    session_mod.write_session_title(sid, "OSc", str(cfg))
    pins = _pins_on_disk(tmp_path)
    assert pins[other]["title"] == "Kept" and pins[str(jsonl)]["title"] == "OSc"


def test_a_pin_dropped_keeps_the_pins_another_hub_made_since(tmp_path: Path,
                                                             monkeypatch) -> None:
    cfg = _acct(tmp_path, monkeypatch)
    sid = "14141414-1414-1414-1414-141414141414"
    jsonl = _write_session(cfg, "slug", sid, [{"type": "custom-title", "customTitle": "OS"}])
    session_mod.write_session_title(sid, "OSc", str(cfg))
    other = _another_hubs_pin(cfg, tmp_path)
    _cli_restamp(jsonl, "renamed in the CLI")
    assert session_mod.title_from_jsonl(jsonl) == "renamed in the CLI"
    pins = _pins_on_disk(tmp_path)
    assert str(jsonl) not in pins and pins[other]["title"] == "Kept"


def test_a_pin_another_hub_made_since_is_not_dropped_for_this_hubs_old_one(
        tmp_path: Path, monkeypatch) -> None:
    """This hub pinned A1; another hub renames the session to B2 and then
    B3, writing each title and its pin, and the CLI stamps B2 again, the
    title it holds.  Judged against this hub's A1, B2 was a rename from
    outside, and the pin was dropped from the file -- B3's, which it never
    looked at -- so the CLI's stamps undid the rename in both hubs (Opus
    and Fable reviews of ``e2e3bbc..5c68577``).  The pin in the file is
    judged in its turn instead: B2 is stale to it, and B3 stands."""
    cfg = _acct(tmp_path, monkeypatch)
    sid = "15151515-1515-1515-1515-151515151515"
    jsonl = _write_session(cfg, "slug", sid, [{"type": "custom-title", "customTitle": "A0"}])
    session_mod.write_session_title(sid, "A1", str(cfg))
    assert session_mod.title_from_jsonl(jsonl) == "A1"        # this hub's pin, kept
    for title in ("B2", "B3", "B2"):                           # the other hub's, the CLI's
        _cli_restamp(jsonl, title)
    path = tmp_path / "_renames.json"
    pins = json.loads(path.read_bytes())
    pins[str(jsonl)] = {"title": "B3", "stale": ["A0", "A1", "B2"], "at": 2.0}
    path.write_text(json.dumps(pins), encoding="utf-8")
    assert session_mod.title_from_jsonl(jsonl) == "B3"
    assert _pins_on_disk(tmp_path)[str(jsonl)]["title"] == "B3"
    _cli_restamp(jsonl, "A1")                                  # a stamp older still
    assert session_mod.title_from_jsonl(jsonl) == "B3"


def test_a_title_looked_up_during_a_rename_does_not_drop_the_pin_it_replaces(
        tmp_path: Path, monkeypatch) -> None:
    """A rename appends its title, then pins it.  A lookup between the two
    found the new title against the old pin, and dropped that pin -- with
    the titles it had held stale, A0 here, which the new pin then lacked.
    The rename holds the pin lock from its append to its pin, so the lookup
    waits for the pin and judges it instead (Opus review)."""
    import threading
    cfg = _acct(tmp_path, monkeypatch)
    sid = "16161616-1616-1616-1616-161616161616"
    jsonl = _write_session(cfg, "slug", sid, [{"type": "custom-title", "customTitle": "A0"}])
    session_mod.write_session_title(sid, "A1", str(cfg))
    assert session_mod.title_from_jsonl(jsonl) == "A1"
    real_pin, real_load, looked, judged = (session_mod._pin_rename,
                                           session_mod._load_rename_pins, [], threading.Event())
    lookup = threading.Thread(target=lambda: looked.append(session_mod.title_from_jsonl(jsonl)))

    def load():
        if threading.current_thread() is lookup:
            judged.set()                        # the lookup, about to judge
        return real_load()

    def pin(*args):                             # the title appended, not yet pinned
        lookup.start()
        assert judged.wait(10)
        lookup.join(1.0)                        # done by now only if it took no lock
        real_pin(*args)

    monkeypatch.setattr(session_mod, "_load_rename_pins", load)
    monkeypatch.setattr(session_mod, "_pin_rename", pin)
    session_mod.write_session_title(sid, "A2", str(cfg))
    lookup.join(10)
    assert looked == ["A2"]
    kept = _pins_on_disk(tmp_path)[str(jsonl)]
    assert kept["title"] == "A2" and set(kept["stale"]) == {"A0", "A1"}, kept


def test_a_title_looked_up_on_the_event_loop_does_not_wait_for_a_rename(
        tmp_path: Path, monkeypatch) -> None:
    """A rename holds the pin lock from its append to its pin, off the
    loop, and waits out a refused pin file there -- its read, then its
    lane's write -- for a second or two.  A title looked up on the event
    loop meanwhile found the new title against the old pin and waited for
    that lock, every tab frozen (Opus review of ``5c68577..d27429f``).  On
    the loop it does not wait: the file's title is shown, and the pin left
    to be judged at the next lookup."""
    import threading
    cfg = _acct(tmp_path, monkeypatch)
    sid = "17171717-1717-1717-1717-171717171717"
    jsonl = _write_session(cfg, "slug", sid, [{"type": "custom-title", "customTitle": "A0"}])
    session_mod.write_session_title(sid, "A1", str(cfg))
    held, looked = threading.Event(), threading.Event()

    def renaming():                     # appended A2, not yet pinned: the lock held
        with session_mod._rename_pin_lock:
            _cli_restamp(jsonl, "A2")
            held.set()
            # Until the test has looked, however long a lookup starved of
            # its GIL takes (tools/stress.py --mode gil): one that found the
            # lock free would drop the pin.  A lookup that waits for the
            # lock gets it a minute on, and drops the pin then.
            looked.wait(60)

    rename = threading.Thread(target=renaming)
    rename.start()
    assert held.wait(10)

    async def on_the_loop():
        return session_mod.title_from_jsonl(jsonl)

    import file_replace
    try:
        assert asyncio.run(on_the_loop()) == "A2"
        # Not dropped: had it waited -- for the hold here -- it would have
        # judged A1's pin and dropped it.
        assert file_replace.drain(10)
        assert _pins_on_disk(tmp_path)[str(jsonl)]["title"] == "A1"
    finally:
        looked.set()
        rename.join(10)


def test_a_pin_table_refused_for_good_is_not_waited_on_for_every_title(
        tmp_path: Path, monkeypatch) -> None:
    """Off the event loop each read waits a refusal out for a second, and
    the session list resolves a title per session: a pin file refused for
    good -- an ACL, a holder that never lets go -- made every refresh take
    a second per session (Fable review).  Left unread for a while once it
    has held through that second; read again after."""
    import file_replace
    other = _another_hubs_pin(_acct(tmp_path, monkeypatch), tmp_path)
    monkeypatch.setattr(session_mod, "_rename_pins", None, raising=False)
    refused, _slept = refuse_open(monkeypatch, file_replace._TRIES, suffix="_renames.json")
    for _ in range(3):
        assert session_mod._load_rename_pins() == {}
    assert len(refused) == file_replace._TRIES          # one read's tries, not three
    monkeypatch.setattr(session_mod, "_rename_pins_failed_at",
                        session_mod._rename_pins_failed_at - session_mod._PINS_REREAD_S)
    assert session_mod._load_rename_pins()[other]["title"] == "Kept"


def _renamed_with_pins(tmp_path: Path, monkeypatch, keys: list[str]) -> dict:
    """The pin file as a rename leaves it when it holds a pin of each of
    *keys*, another hub's of a transcript that is there, and the rename's
    own -- both found there, and taken out."""
    cfg = _acct(tmp_path, monkeypatch)
    other = _another_hubs_pin(cfg, tmp_path)
    path = tmp_path / "_renames.json"
    pins = json.loads(path.read_bytes())
    pins.update({k: {"title": "Pinned", "stale": ["Old"], "at": 1.0} for k in keys})
    path.write_text(json.dumps(pins), encoding="utf-8")
    sid = "18181818-1818-1818-1818-181818181818"
    jsonl = _write_session(cfg, "slug", sid, [{"type": "custom-title", "customTitle": "OS"}])
    session_mod.write_session_title(sid, "OSc", str(cfg))
    kept = _pins_on_disk(tmp_path)
    assert kept.pop(str(jsonl))["title"] == "OSc" and kept.pop(other)["title"] == "Kept"
    return kept


def test_a_rename_drops_the_pins_of_transcripts_that_are_gone(tmp_path: Path,
                                                              monkeypatch) -> None:
    assert _renamed_with_pins(tmp_path, monkeypatch,
                              [gone(tmp_path) for gone in _GONE.values()]) == {}


@pytest.mark.parametrize("how", list(_MISSING_FOR_NOW))
def test_a_rename_keeps_the_pins_of_transcripts_missing_only_for_now(tmp_path: Path,
                                                                     monkeypatch,
                                                                     how) -> None:
    """A pin is the only record of a rename: dropped, the CLI's next stamp
    of the old title wins once the transcript is back."""
    away = _MISSING_FOR_NOW[how](tmp_path, monkeypatch)
    kept = _renamed_with_pins(tmp_path, monkeypatch, [away, _gone(tmp_path)])
    assert set(kept) == {away}


def test_a_rename_keeps_a_pin_another_hub_makes_as_it_looks(tmp_path: Path,
                                                            monkeypatch) -> None:
    """The looks are made before the pin file the rename's pruning saves
    over is read: another hub's rename pinned meanwhile is kept."""
    theirs = str(_write_session(_make_account(tmp_path, "account-other"), "slug", "new", []))
    path, real = tmp_path / "_renames.json", session_mod._gone_transcripts

    def looks_as_another_hub_pins(*args):
        found = real(*args)
        pins = json.loads(path.read_bytes())
        pins[theirs] = {"title": "Theirs", "stale": [], "at": 2.0}
        path.write_text(json.dumps(pins), encoding="utf-8")
        return found

    monkeypatch.setattr(session_mod, "_gone_transcripts", looks_as_another_hub_pins)
    assert set(_renamed_with_pins(tmp_path, monkeypatch, [_gone(tmp_path)])) == {theirs}


def test_a_rename_looks_at_the_pins_transcripts_holding_no_lock(tmp_path: Path,
                                                                monkeypatch) -> None:
    """The looks may take seconds -- a share slow to answer -- and a rename
    holds the pin lock, which a title looked up off the event loop waits
    for, and its transcript's title lock: it looks once it has let both
    go."""
    held, real = [], session_mod._gone_transcripts

    def looks(*args):
        held.append((session_mod._rename_pin_lock.locked(),
                     any(lock.locked() for lock in session_mod._title_write_locks.values())))
        return real(*args)

    monkeypatch.setattr(session_mod, "_gone_transcripts", looks)
    assert _renamed_with_pins(tmp_path, monkeypatch, [_gone(tmp_path)]) == {}
    assert held == [(False, False)]


def test_a_rename_prunes_the_pin_file_under_the_pin_lock(tmp_path: Path,
                                                         monkeypatch) -> None:
    """A pin this hub makes or drops between the pruning's read of the file
    and its write would be lost: from the one to the other the pin lock is
    held -- not while it looks."""
    held, real = [], session_mod._read_rename_pins

    def read():
        held.append(session_mod._rename_pin_lock.locked())
        return real()

    monkeypatch.setattr(session_mod, "_read_rename_pins", read)
    assert _renamed_with_pins(tmp_path, monkeypatch, [_gone(tmp_path)]) == {}
    assert held[-2:] == [False, True]          # the pruning's read to look, its read to write


def test_the_manual_append_is_compact_like_the_cli(tmp_path: Path, monkeypatch) -> None:
    """The CLI's external-writer check is
    ``line.startsWith('{"type":"custom-title"')`` — whitespace-sensitive — so a
    record serialised with default separators could never be noticed by it."""
    cfg = _acct(tmp_path, monkeypatch)
    sid = "99999999-9999-9999-9999-999999999999"
    jsonl = _write_session(cfg, "slug", sid, [
        {"type": "user", "message": {"content": "hi"}},
    ])
    session_mod.write_session_title(sid, "OSc", str(cfg))

    last = jsonl.read_bytes().splitlines()[-1]
    assert last.startswith(b'{"type":"custom-title"'), last


# ---------------------------------------------------------------------------
# Appending after a killed CLI — the corruption this whole module caused
# ---------------------------------------------------------------------------
#
# Three NUL runs (124,834 / 13,564 / 893 bytes) were found buried in a 1.29 GB
# session file, and every one of them sat immediately before a 93-byte
# custom-title record — the only thing this process ever appends.  The CLI had
# been killed mid-write, leaving the file size extended past its valid data, so
# the tail read as zeros; our O_APPEND then wrote *after* the zeros and moved
# them from the end of the file into the middle of it.  From then on the CLI's
# reader stopped at the hole on every resume, re-attached to the last record it
# could parse and grew a sibling branch: weeks of silent amnesia.
#
# Note these are NOT fixed by routing the write through the SDK's
# ``rename_session`` — that helper is the same O_APPEND of the same 93 bytes.

def test_a_nul_tail_is_removed_before_the_title_is_appended(tmp_path: Path) -> None:
    jsonl = _write_session(tmp_path, "slug", "sid1",
                           [{"type": "user", "uuid": "a"}])
    good = jsonl.read_bytes()
    with jsonl.open("ab") as f:            # the killed CLI's phantom extension
        f.write(b"\x00" * 4096)

    session_mod.heal_tail_before_append(jsonl)

    assert jsonl.read_bytes() == good, "the NUL run must be gone, nothing else"


def test_the_appended_title_never_lands_after_a_hole(tmp_path: Path) -> None:
    """The end-to-end property: no NUL may ever end up mid-file."""
    cfg = _make_account(tmp_path, "acct")
    sid = "11111111-2222-3333-4444-555555555555"
    jsonl = _write_session(cfg, "slug", sid, [{"type": "user", "uuid": "a"}])
    with jsonl.open("ab") as f:
        f.write(b"\x00" * 1024)

    session_mod.write_session_title(sid, "OS", str(cfg))

    raw = jsonl.read_bytes()
    assert b"\x00" not in raw
    assert raw.splitlines()[-1].startswith(b'{"type":"custom-title"')


def test_a_half_written_record_is_dropped_not_glued_to(tmp_path: Path) -> None:
    """A fragment with no newline would otherwise be fused with our record."""
    jsonl = _write_session(tmp_path, "slug", "sid1",
                           [{"type": "user", "uuid": "a"}])
    good = jsonl.read_bytes()
    with jsonl.open("ab") as f:
        f.write(b'{"type":"assistant","uu')      # killed mid-record

    session_mod.heal_tail_before_append(jsonl)
    assert jsonl.read_bytes() == good


def test_a_complete_last_record_is_never_touched(tmp_path: Path) -> None:
    jsonl = _write_session(tmp_path, "slug", "sid1",
                           [{"type": "user", "uuid": "a"},
                            {"type": "assistant", "uuid": "b"}])
    before = jsonl.read_bytes()
    assert session_mod.heal_tail_before_append(jsonl) == {"nuls": 0, "partial": 0}
    assert jsonl.read_bytes() == before


def test_a_missing_final_newline_is_added_not_swallowed(tmp_path: Path) -> None:
    """A complete record that merely lost its newline keeps its content."""
    jsonl = tmp_path / "s.jsonl"
    jsonl.write_bytes(b'{"type":"user","uuid":"a"}')   # valid, but unterminated
    session_mod.heal_tail_before_append(jsonl)
    assert jsonl.read_bytes() == b'{"type":"user","uuid":"a"}\n'


def test_an_all_nul_file_is_left_alone(tmp_path: Path) -> None:
    """Refuse rather than truncate someone's history to nothing."""
    jsonl = tmp_path / "s.jsonl"
    jsonl.write_bytes(b"\x00" * 512)
    session_mod.heal_tail_before_append(jsonl)
    assert jsonl.stat().st_size == 512


def test_a_nul_run_longer_than_one_chunk_is_fully_removed(tmp_path: Path) -> None:
    """The worst run observed was 124 KB, well past the 64 KB scan chunk."""
    jsonl = _write_session(tmp_path, "slug", "sid1",
                           [{"type": "user", "uuid": "a"}])
    good = jsonl.read_bytes()
    with jsonl.open("ab") as f:
        f.write(b"\x00" * 200_000)
    session_mod.heal_tail_before_append(jsonl)
    assert jsonl.read_bytes() == good
