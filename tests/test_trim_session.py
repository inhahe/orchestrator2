"""session.trim_session: what the trimmed transcript carries of the session
besides its last turns.

The rolling context trim (``--max-context-tokens``) forks the session's tail
into a new transcript under a new id, which the CLI then resumes.  It reads
what the session *is* -- its permission mode, its chosen name -- from that
file, so the trim must carry the last of each: the name especially, which
other sessions address it by, and which it was listed under.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import session                                       # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"
BIG = "x" * 4000                                     # about 1000 tokens


def _turn(i, parent):
    """A user turn and its answer, about 2000 tokens."""
    u, a = f"u{i}", f"a{i}"
    return [
        {"type": "user", "message": {"role": "user", "content": f"turn {i} {BIG}"},
         "uuid": u, "parentUuid": parent, "sessionId": SID},
        {"type": "assistant",
         "message": {"role": "assistant", "content": [{"type": "text", "text": BIG}]},
         "uuid": a, "parentUuid": u, "sessionId": SID},
    ], a


def _session(tmp_path, *, renamed=True):
    """Six turns; the mode set and the session named early, and changed
    after the second turn: all of it before the cut a 2500-token trim makes."""
    recs = [{"type": "permission-mode", "permissionMode": "default", "sessionId": SID}]
    if renamed:
        recs.append({"type": "custom-title", "customTitle": "First name",
                     "sessionId": SID})
    parent = None
    for i in range(6):
        turn, parent = _turn(i, parent)
        recs += turn
        if i == 1:
            recs.append({"type": "permission-mode", "permissionMode": "plan",
                         "sessionId": SID})
            if renamed:
                recs.append({"type": "custom-title", "customTitle": "OS A",
                             "sessionId": SID})
    (tmp_path / f"{SID}.jsonl").write_text(
        "\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")


def _trimmed(tmp_path):
    new = session.trim_session(SID, tmp_path, target_tokens=2500)
    assert new, "nothing was trimmed"
    path = tmp_path / f"{new}.jsonl"
    return new, path, [json.loads(ln) for ln in
                       path.read_text(encoding="utf-8").splitlines()]


def test_a_trim_keeps_the_sessions_chosen_name(tmp_path):
    """The last one, after the kept turns, where a rename goes and the CLI
    looks: without it the trimmed session comes up under an auto name."""
    _session(tmp_path)
    new, path, lines = _trimmed(tmp_path)
    assert not any(r.get("uuid") == "u1" for r in lines), "the cut kept the rename's turn"
    assert lines[-1] == {"type": "custom-title", "customTitle": "OS A",
                         "sessionId": new}
    assert session._resolve_title_raw(path)[0] == "OS A"


def test_a_trim_keeps_the_last_permission_mode(tmp_path):
    """Not the first: a session switched to plan mode stays in it."""
    _session(tmp_path)
    new, _path, lines = _trimmed(tmp_path)
    modes = [r for r in lines if r.get("type") == "permission-mode"]
    assert modes == [{"type": "permission-mode", "permissionMode": "plan",
                      "sessionId": new}]


def test_a_session_never_renamed_gets_no_name_from_the_trim(tmp_path):
    _session(tmp_path, renamed=False)
    _new, _path, lines = _trimmed(tmp_path)
    assert not any(r.get("type") == "custom-title" for r in lines)


def _stamped(tmp_path, title):
    """A custom-title record at the end, as the CLI stamps one."""
    with (tmp_path / f"{SID}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "custom-title", "customTitle": title,
                            "sessionId": SID}) + "\n")


def test_a_trim_keeps_the_pinned_name_over_a_stale_stamp(tmp_path):
    """/rename appends its record and pins it; the CLI then stamps the name
    it had cached at the end again.  The name the hub reads -- the pin's --
    is what the trimmed session gets, not the file's last."""
    _session(tmp_path)
    session._pin_rename(tmp_path / f"{SID}.jsonl", "Renamed", "OS A")
    _stamped(tmp_path, "OS A")                       # the CLI's stale stamp
    _new, _path, lines = _trimmed(tmp_path)
    assert lines[-1]["customTitle"] == "Renamed"


def test_an_empty_last_name_does_not_cover_the_real_one(tmp_path):
    _session(tmp_path)
    _stamped(tmp_path, "")
    _new, _path, lines = _trimmed(tmp_path)
    assert lines[-1]["customTitle"] == "OS A"


def test_the_pin_is_found_under_the_directory_as_it_is_on_disk(tmp_path):
    """The trim is given the project directory as made from the cwd; the
    pin is kept under it as find_session_dir finds it, which can be spelt
    in another case (Windows opens either)."""
    project = tmp_path / "d--some-project"
    project.mkdir()
    _session(project)
    session._pin_rename(project / f"{SID}.jsonl", "Renamed", "OS A")
    _stamped(project, "OS A")
    other_case = tmp_path / "D--SOME-PROJECT"
    if not (other_case / f"{SID}.jsonl").exists():
        import pytest
        pytest.skip("a case-sensitive file system")
    new = session.trim_session(SID, other_case, target_tokens=2500)
    lines = [json.loads(ln) for ln in
             (project / f"{new}.jsonl").read_text(encoding="utf-8").splitlines()]
    assert lines[-1]["customTitle"] == "Renamed"
