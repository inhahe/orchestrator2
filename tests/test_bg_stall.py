"""Telling a background task that is working from one that is hung.

Reported 2026-09-16: "it still happens all the time that i still see a
background task in the pane but the model claims it's done with everything. for
example, right now, the 'lithic' session is completely done, but background
tasks shows 'Find every script that writes into D:\\github'".

I had answered an earlier version of this with an event rate -- 44 unmatched
starts out of 50,886 -- which was true and beside the point. A stuck row never
clears, so a 0.1% event rate is a panel that is permanently wrong. Measured per
hub process, **twelve of twelve had stuck rows**: 12 of 5,577 started in one,
7 of 13,074 in another, and 2 within the first 277 of a freshly restarted one.

The rows were also not what I assumed. The reported task was still there::

    pid 34752  started 16:27:15  cpu_time=0.0s  status=running
        grep -rliE "[d]:.github" --include=*.bat ... .

Zero CPU in twenty minutes, output file frozen at 50 bytes since three seconds
before the task was registered. The panel, the CLI and the model were each
telling the truth about different things; the disagreement was an abandoned
hung process. So this is not stale bookkeeping to clean up -- it is a real
process nobody could see, and the panel was the only thing reporting it.

These tests pin the two halves of the decision: what we are willing to *say*
(an observation, never a completion) and what we let it *change* (a proven-dead
task stops holding the session's gates open, and nothing else).
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bg_stall import (                                    # noqa: E402
    QUIET,
    STALLED,
    STALL_AFTER_S,
    WORKING,
    active_tasks,
    cli_temp_root,
    describe_stall,
    find_task_output,
    find_task_process,
    is_load_bearing,
    node_windows_tmpdir,
    project_folders,
    quiet_for,
    stall_state,
    stated_output_path,
    update_probe,
)


class FakeProc:
    """Just the psutil surface bg_stall touches."""

    def __init__(self, pid, cmdline, created=0.0, cpu=(0.0, 0.0), kids=(),
                 io=(0, 0)):
        self.pid = pid
        self._cmdline = cmdline
        self._created = created
        self._cpu = cpu
        self._kids = list(kids)
        self._io = io

    def cmdline(self):
        return self._cmdline

    def create_time(self):
        return self._created

    def cpu_times(self):
        return self._cpu

    def children(self, recursive=False):
        return self._kids

    def io_counters(self):
        class _IO:
            read_count = self._io[0]
            write_count = self._io[1]
        return _IO()


def _probed(*, output_sig=(0, 0.0), cpu_s=0.0, io_ops=0, at=0.0):
    """An entry that has been probed once at *at*."""
    entry = {"stall_probed": True}
    update_probe(entry, now=at, output_sig=output_sig, cpu_s=cpu_s,
                 io_ops=io_ops)
    return entry


# --------------------------------------------------------------------------
# What counts as alive
# --------------------------------------------------------------------------

def test_a_task_writing_output_is_working():
    entry = _probed(output_sig=(10, 1.0), cpu_s=0.0, at=0.0)
    update_probe(entry, now=600.0, output_sig=(99, 2.0), cpu_s=0.0, io_ops=0)

    assert stall_state(entry, now=600.0) == WORKING


def test_a_task_burning_cpu_is_working():
    """A compile that buffers its output writes nothing for minutes. Judging on
    output alone would call it hung and release every gate holding it."""
    entry = _probed(output_sig=(10, 1.0), cpu_s=0.0, at=0.0)
    update_probe(entry, now=600.0, output_sig=(10, 1.0), cpu_s=42.0, io_ops=0)

    assert stall_state(entry, now=600.0) == WORKING


def test_neither_for_long_enough_is_stalled():
    """The reported case: zero CPU, frozen output file."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)

    assert stall_state(entry, now=1200.0) == STALLED


def test_a_brief_quiet_spell_is_not_a_stall():
    """Tasks pause. Five minutes of nothing is the bar, not five seconds."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, at=0.0)
    update_probe(entry, now=30.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)

    assert stall_state(entry, now=30.0) == WORKING


def test_an_unprobed_task_is_never_judged():
    """Before the first probe we know nothing, so we claim nothing -- a task
    must not be called stalled merely because we have not looked yet."""
    assert stall_state({}, now=10_000.0) == WORKING


def test_cpu_we_cannot_read_is_only_quiet():
    """If we cannot find the process we cannot prove the CPU half. "I lost
    track of it" is a statement about us, not about the task, and must not
    release the gates."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=None, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=None, io_ops=None)

    assert stall_state(entry, now=1200.0) == QUIET


def test_cpu_going_backwards_does_not_count_as_progress():
    """CPU time only increases. Testing for *inequality* would let a sampling
    wobble, or a process that shed a thread, read as work."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=10.0, at=0.0)
    update_probe(entry, now=600.0, output_sig=(50, 1.0), cpu_s=9.0, io_ops=0)

    assert stall_state(entry, now=600.0) == STALLED


def test_a_task_that_resumes_is_working_again():
    """Nothing here is a one-way door: a blocked task that gets its lock back
    must stop being called stalled."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)
    assert stall_state(entry, now=1200.0) == STALLED

    update_probe(entry, now=1210.0, output_sig=(90, 2.0), cpu_s=1.0, io_ops=0)

    assert stall_state(entry, now=1210.0) == WORKING


def test_an_agent_reporting_progress_is_working():
    """A background agent has no process of its own to sample. The CLI's
    task_progress messages say it is taking steps, and the panel must not
    call it silent while they keep coming."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=None, io_ops=None, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=None, io_ops=None)
    entry["last_progress_at"] = 1150.0

    assert stall_state(entry, now=1200.0) == WORKING
    assert describe_stall(entry, now=1200.0) is None


def test_progress_that_has_stopped_is_quiet_like_anything_else():
    """The progress signal is evidence of activity *when* it came, not a
    standing pass: an agent that stopped reporting goes quiet on schedule."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=None, io_ops=None, at=0.0)
    entry["last_progress_at"] = 100.0
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=None, io_ops=None)

    assert stall_state(entry, now=1200.0) == QUIET
    assert quiet_for(entry, now=1200.0) == 1100.0


# --------------------------------------------------------------------------
# What we say about it
# --------------------------------------------------------------------------

def test_a_working_task_gets_no_note():
    entry = _probed(at=0.0)

    assert describe_stall(entry, now=10.0) is None


def test_the_note_reports_an_observation_not_a_verdict():
    """"hung" is a conclusion we cannot prove for a task that may be blocked on
    something about to arrive. "no output or CPU for 20m" is checkable."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)

    note = describe_stall(entry, now=1200.0)

    assert note == "no output, CPU or disk I/O for 20m"
    for word in ("hung", "dead", "stuck", "failed"):
        assert word not in note


def test_the_quiet_note_does_not_claim_the_cpu_half():
    entry = _probed(output_sig=(50, 1.0), cpu_s=None, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=None, io_ops=None)

    note = describe_stall(entry, now=1200.0)

    assert note == "no output for 20m"
    assert "CPU" not in note


def test_long_quiet_spells_read_in_hours():
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, at=0.0)
    update_probe(entry, now=7500.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)

    assert describe_stall(entry, now=7500.0) == "no output, CPU or disk I/O for 2h05m"


def test_quiet_for_never_goes_negative():
    """The monotonic clock is the input; a caller passing an older `now` must
    not produce a negative age in the UI."""
    entry = _probed(at=100.0)

    assert quiet_for(entry, now=50.0) == 0.0


# --------------------------------------------------------------------------
# What it changes: the gates
# --------------------------------------------------------------------------

def test_a_stalled_task_stops_holding_the_gates():
    """Idle teardown, a deferred /model, a CLI recycle, the context trim and
    bg-wait parking all defer to background work. A task burning no CPU and
    writing nothing would pin all five until the hub died."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)

    assert is_load_bearing(entry, now=1200.0) is False


def test_a_quiet_task_still_holds_them():
    """Only a *proven* stall releases a gate. Releasing on "we lost its
    process" would reintroduce the bug this project keeps re-learning: a
    session that is working, reaped because it looked idle."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=None, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=None, io_ops=None)

    assert is_load_bearing(entry, now=1200.0) is True


def test_a_working_task_holds_them():
    entry = _probed(at=0.0)

    assert is_load_bearing(entry, now=10.0) is True


def test_active_tasks_keeps_the_row_but_drops_the_hold():
    """The registry is never edited: we can prove a task is doing nothing, not
    that it is over, so the row stays on screen and only stops counting."""
    live = _probed(at=0.0)
    update_probe(live, now=1200.0, output_sig=(999, 9.0), cpu_s=5.0, io_ops=1)
    dead = _probed(output_sig=(50, 1.0), cpu_s=0.0, at=0.0)
    update_probe(dead, now=1200.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)
    tasks = {"live": live, "dead": dead}

    assert set(active_tasks(tasks, now=1200.0)) == {"live"}
    assert set(tasks) == {"live", "dead"}, "the registry must not be edited"


# --------------------------------------------------------------------------
# Finding the task's process
# --------------------------------------------------------------------------

def test_the_process_is_found_inside_the_wrapped_command_line():
    """The CLI wraps the command (shell snapshot sourcing, cwd write-back), so
    the recorded command appears *within* a much longer line."""
    procs = [FakeProc(1, ["bash", "-c", "source /snap && grep -rliE needle . && pwd"])]

    found = find_task_process("grep -rliE needle .", procs)

    assert found is procs[0]


def test_a_wrapper_chain_resolves_to_the_outermost():
    """Several matches are the task's own wrapper chain (bash calling bash
    calling the worker). process_activity sums a whole subtree, so the ancestor
    covers every layer exactly once -- an inner one would miss a sibling doing
    the work. An earlier version took the youngest, which was left over from
    when only the matched process was measured."""
    procs = [FakeProc(1, ["bash", "-c", "grep -rliE needle ."], created=10.0),
             FakeProc(2, ["bash", "-c", "grep -rliE needle ."], created=20.0)]

    assert find_task_process("grep -rliE needle .", procs).pid == 1


def test_quoting_and_wrapping_do_not_defeat_the_match():
    """Measured against a live task: the CLI wraps the command in shell
    snapshot sourcing and `eval 'cd "..." && <command>'`, which strips quotes,
    flips slashes and flattens newlines. A literal substring test found nothing
    while the command was plainly there -- so the task looked unidentifiable
    and kept its gate holds forever."""
    command = (
        'python -c "\n'
        "import time\n"
        "f = open('orchestrator2.log','rb')\n"
        "for i in range(30):\n"
        '    f.seek(0)"'
    )
    wrapped = (
        r"C:\Program Files\Git\bin\bash.exe -c source /snap.sh "
        "|| true && eval 'cd \"d:/visual studio projects\" && "
        "python -c \nimport time\nf = open(orchestrator2.log,rb)\n"
        "for i in range(30):\n    f.seek(0)'"
    )

    assert find_task_process(command, [FakeProc(1, [wrapped])]) is not None


def test_a_short_command_matches_nothing():
    """A bare "make" would match half the process tree, and sampling the wrong
    process's CPU is how a hung task gets called healthy forever."""
    procs = [FakeProc(1, ["bash", "-c", "make"])]

    assert find_task_process("make", procs) is None


def test_no_command_matches_nothing():
    assert find_task_process(None, [FakeProc(1, ["bash"])]) is None


def test_an_unreadable_process_is_skipped_not_fatal():
    class Exploding(FakeProc):
        def cmdline(self):
            raise RuntimeError("access denied")

    procs = [Exploding(1, []), FakeProc(2, ["bash", "-c", "grep -rliE needle ."])]

    assert find_task_process("grep -rliE needle .", procs).pid == 2


# --------------------------------------------------------------------------
# The output path
# --------------------------------------------------------------------------

SID = "deadbeef-0000-4000-8000-000000000001"

# A real starting tool result, from a background Bash call on CLI 2.1.321.
STARTED = ("Command running in background with ID: bpi684w3o. Output is being "
           "written to: C:\\Users\\someone\\AppData\\Local\\Temp\\claude\\"
           "0123456789abcdef\\deadbeef-0000-4000-8000-000000000001\\tasks\\"
           "bpi684w3o.output. You will be notified when it completes. To check "
           "interim output, use Read on that file path.")


def _cli_root(tmp_path, monkeypatch):
    """Point the CLI's temp root at *tmp_path*, the way the CLI itself is
    pointed elsewhere, and return the root: CLAUDE_CODE_TMPDIR plus the
    platform's own directory name."""
    monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(tmp_path))
    if os.name != "nt":
        monkeypatch.setattr(os, "getuid", lambda: 0, raising=False)
    root = cli_temp_root()
    # Fixtures are written under this root: should the override ever stop
    # working, fail here rather than write into the CLI's real temp root.
    assert tmp_path in root.parents, f"{root} is not under {tmp_path}"
    return root


def _cli_output(root, folder, session_id, task_id, text="x"):
    """Write a task output file where the CLI would, under *folder*."""
    tasks = root / folder / session_id / "tasks"
    tasks.mkdir(parents=True, exist_ok=True)
    path = tasks / f"{task_id}.output"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_starting_tool_result_names_the_output_file():
    """The CLI's own word on the path, whatever its temp root and folder
    naming -- including a root the hub cannot see."""
    assert stated_output_path(STARTED) == (
        "C:\\Users\\someone\\AppData\\Local\\Temp\\claude\\0123456789abcdef\\"
        "deadbeef-0000-4000-8000-000000000001\\tasks\\bpi684w3o.output")


def test_a_stated_path_with_output_in_a_folder_name_is_read_whole():
    """The path ends at the task file, `tasks/<id>.output`, not at the first
    '.output' in it: a temp root may be named like `build.outputs`."""
    text = ("Command running in background with ID: b1. Output is being written "
            "to: D:/build.outputs/tmp/claude/x/" + SID + "/tasks/b1.output. "
            "You will be notified.")

    assert stated_output_path(text) == (
        "D:/build.outputs/tmp/claude/x/" + SID + "/tasks/b1.output")


def test_an_agents_launch_names_its_output_file_too():
    """As 2.1.321 words a background agent's launch: the file is the agent's
    transcript, which its row reads the agent's last reply from."""
    text = ("Async agent launched successfully.\nagentId: a1b3c3868210c7d32\n"
            "output_file: C:\\Users\\someone\\AppData\\Local\\Temp\\claude\\"
            "79678421bea6667e\\" + SID + "\\tasks\\a1b3c3868210c7d32.output\n"
            "Do NOT Read or tail this file via the shell tool.")

    assert stated_output_path(text) == (
        "C:\\Users\\someone\\AppData\\Local\\Temp\\claude\\79678421bea6667e\\"
        + SID + "\\tasks\\a1b3c3868210c7d32.output")


def test_a_result_naming_no_output_file_gives_none():
    """A monitor's starting result names no path; nor does an unfinished call."""
    assert stated_output_path("Monitor started (task bxyeut9sj, expires in 2m "
                              "unless the source ends first)") is None
    assert stated_output_path(None) is None


def test_the_output_file_is_found_under_the_clis_hashed_folder(tmp_path,
                                                               monkeypatch):
    """The layout of a live session on CLI 2.1.321, which names the project
    folder with a hash that cannot be computed from the cwd."""
    root = _cli_root(tmp_path, monkeypatch)
    want = _cli_output(root, "0123456789abcdef", SID, "bxyeut9sj")

    assert find_task_output(SID, "bxyeut9sj", project_folders()) == want


def test_the_older_sanitised_cwd_folder_is_found_too(tmp_path, monkeypatch):
    """A session started by an older CLI writes under the sanitised cwd."""
    root = _cli_root(tmp_path, monkeypatch)
    sid = "deadbeef-0000-4000-8000-000000000002"
    want = _cli_output(root, "D--projects-example", sid,
                       "bnexix9sl")

    assert find_task_output(sid, "bnexix9sl", project_folders()) == want


def test_a_session_under_two_project_folders_finds_the_tasks_own_file(
        tmp_path, monkeypatch):
    """A session resumed by a CLI that names the folder differently has a
    directory under both names. The task id says which one holds its file;
    the stale one, listed first ('-' sorts before hex digits), must not win."""
    root = _cli_root(tmp_path, monkeypatch)
    _cli_output(root, "--UNC-HOST-D-projects-example", SID,
                "older1")
    want = _cli_output(root, "0123456789abcdef", SID, "bxyeut9sj")

    assert find_task_output(SID, "bxyeut9sj", project_folders()) == want


def test_another_sessions_file_with_the_same_task_id_is_not_taken(
        tmp_path, monkeypatch):
    """The session id picks the file out together with the task id: a folder
    full of other sessions must not lend one of theirs."""
    root = _cli_root(tmp_path, monkeypatch)
    _cli_output(root, "0123456789abcdef",
                "11111111-2222-3333-4444-555555555555", "bxyeut9sj")

    assert find_task_output(SID, "bxyeut9sj", project_folders()) is None


def test_a_missing_temp_root_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(tmp_path / "absent"))

    assert project_folders() == []
    assert find_task_output(SID, "bxyeut9sj", project_folders()) is None


def test_the_windows_temp_dir_follows_node_not_python():
    """The CLI is a Node program: os.tmpdir() on Windows reads TEMP, then TMP,
    then %SystemRoot%\\temp. Python's tempfile reads TMPDIR first, which an
    MSYS shell may export, and would send the search where the CLI never
    writes. A pure function of the environment, so it is checked everywhere."""
    env = {"TMPDIR": "M", "TEMP": "T", "TMP": "P", "SystemRoot": "S",
           "windir": "W"}
    assert node_windows_tmpdir(env) == "T"
    del env["TEMP"]
    assert node_windows_tmpdir(env) == "P"
    del env["TMP"]
    assert node_windows_tmpdir(env) == os.path.join("S", "temp")
    del env["SystemRoot"]
    assert node_windows_tmpdir(env) == os.path.join("W", "temp")
    del env["windir"]
    assert node_windows_tmpdir(env) == os.path.join("C:\\Windows", "temp")


def test_environment_names_are_matched_without_regard_to_case():
    """On Windows a copy of os.environ holds its names upper-cased
    (SYSTEMROOT, WINDIR): a lookup of 'SystemRoot' in it would always miss."""
    assert node_windows_tmpdir({"SYSTEMROOT": "D:\\Windows"}) == (
        os.path.join("D:\\Windows", "temp"))
    assert node_windows_tmpdir({"temp": "t"}) == "t"


def test_an_empty_claude_code_tmpdir_counts_as_unset(tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.setenv("CLAUDE_CODE_TMPDIR", "")
    monkeypatch.setenv("TEMP", str(tmp_path))
    if os.name != "nt":
        monkeypatch.setattr(os, "getuid", lambda: 0, raising=False)

    want = (tmp_path / "claude" if os.name == "nt"
            else Path("/tmp") / "claude-0")
    assert cli_temp_root() == want


def test_the_probe_reads_a_known_output_file_without_searching(tmp_path,
                                                               monkeypatch):
    """A path the CLI stated is read as it is, wherever it lies, and not
    searched past: a search could turn up another file for the same task, in
    a stale project folder, and the CLI's word outranks it."""
    from sdk_bridge import _probe_bg_tasks_blocking
    root = _cli_root(tmp_path, monkeypatch)
    _cli_output(root, "--stale-folder", SID, "b1", text="stale output")
    known = tmp_path / "settings-env-root" / "b1.output"
    known.parent.mkdir(parents=True)
    known.write_text("abc", encoding="utf-8")

    found, searched, out = _probe_bg_tasks_blocking(
        SID, {"b1": ("", str(known), True)}, None)

    assert found == {} and searched == set()
    assert out["b1"][0][0] == 3


def test_a_stated_path_with_no_file_is_searched_past(tmp_path, monkeypatch):
    """A stated path that holds nothing -- a wording the pattern misread, or a
    path the hub reads differently -- must not blind the task for life: the
    search still finds the real file."""
    from sdk_bridge import _probe_bg_tasks_blocking
    root = _cli_root(tmp_path, monkeypatch)
    real = _cli_output(root, "0123456789abcdef", SID, "b1", text="12345")

    found, searched, out = _probe_bg_tasks_blocking(
        SID, {"b1": ("", str(tmp_path / "nowhere" / "b1.output"), True)}, None)

    assert found == {"b1": str(real)} and searched == {"b1"}
    assert out["b1"][0][0] == 5


def test_the_probe_searches_only_while_allowed(tmp_path, monkeypatch):
    """A task with no stated path is searched for, and the find handed back
    to be kept -- but not once its searches are used up."""
    from sdk_bridge import _probe_bg_tasks_blocking
    root = _cli_root(tmp_path, monkeypatch)
    path = _cli_output(root, "0123456789abcdef", SID, "bxyeut9sj",
                       text="12345")

    found, searched, out = _probe_bg_tasks_blocking(
        SID, {"bxyeut9sj": ("", None, True)}, None)
    assert found == {"bxyeut9sj": str(path)} and searched == {"bxyeut9sj"}
    assert out["bxyeut9sj"][0][0] == 5

    found, searched, out = _probe_bg_tasks_blocking(
        SID, {"bxyeut9sj": ("", None, False)}, None)
    assert found == {} and searched == set()
    assert out["bxyeut9sj"][0] is None


def test_the_temp_root_is_listed_once_per_probe(tmp_path, monkeypatch):
    """The listing covers every project folder the CLI ever made: a probe
    that searches for several tasks lists it once, and one that searches for
    none does not list it at all."""
    import sdk_bridge
    _cli_root(tmp_path, monkeypatch)
    calls = []
    real = sdk_bridge.project_folders
    monkeypatch.setattr(sdk_bridge, "project_folders",
                        lambda: calls.append(1) or real())

    sdk_bridge._probe_bg_tasks_blocking(
        SID, {"a": ("", None, True), "b": ("", None, True)}, None)
    assert len(calls) == 1

    sdk_bridge._probe_bg_tasks_blocking(SID, {"a": ("", None, False)}, None)
    assert len(calls) == 1


def test_a_missing_output_file_is_not_an_error():
    """A file that is not there must degrade to "no output information", not
    throw."""
    from bg_stall import read_output_signature
    from pathlib import Path

    assert read_output_signature(Path("nope/does/not/exist.output")) is None


def test_the_stall_threshold_is_the_idle_grace():
    """Same "long enough that a human would have noticed" scale as the idle
    teardown, so the two cannot disagree about what counts as quiet."""
    assert STALL_AFTER_S == 300.0

# --------------------------------------------------------------------------
# Wiring: the panel row, and every gate that defers to background work
# --------------------------------------------------------------------------

def _bridge_with(entry_state):
    from config import parse_args
    from sdk_bridge import SDKBridge
    from state import init_state_from_config
    cfg = parse_args([])
    st = init_state_from_config(cfg)

    async def bcast(msg):
        pass

    return SDKBridge(config=cfg, state=st, broadcaster=bcast), st


def test_the_row_stays_in_the_panel_and_carries_the_note():
    """The whole point of not removing it: the panel was the only thing
    reporting a hung process that nobody else could see."""
    import time as _time
    from state import state_to_panels_dict
    _br, st = _bridge_with(None)
    now = _time.monotonic()
    entry = {"stall_probed": True, "name": "Find every script", "pid": 34752}
    update_probe(entry, now=now - 1200.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)
    update_probe(entry, now=now, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)
    st.background_tasks["b1"] = entry

    rows = state_to_panels_dict(st)["background_tasks"]

    assert len(rows) == 1, "a stalled task must not vanish from the panel"
    assert rows[0]["stalled"] is True
    assert "no output, CPU or disk I/O" in (rows[0]["stall_note"] or "")
    assert rows[0]["stop_with"] == "process"


def _probe_once(br):
    import asyncio
    br._bg_probe_at = 0.0
    asyncio.run(br.probe_bg_stalls())


def _stated(out_file, task_id="b1"):
    return (f"Command running in background with ID: {task_id}. Output is "
            f"being written to: {out_file}. You will be notified.")


def test_a_result_arriving_after_task_started_records_the_stated_path(
        tmp_path, monkeypatch):
    """complete_tool records the path on the task's row once, and the probe
    reads it there: no search, which could not find a root the hub cannot
    see, and no rescan of the bounded tool history."""
    from tool_manager import complete_tool, register_bg_task
    monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(tmp_path / "absent"))
    out_file = tmp_path / "settings-env-root" / SID / "tasks" / "b1.output"
    out_file.parent.mkdir(parents=True)
    out_file.write_text("1234567", encoding="utf-8")
    br, st = _bridge_with(None)
    st.session_id = SID
    register_bg_task(st, "b1", "local_bash", "a build", tool_use_id="tu-1")

    complete_tool(st, "tu-1", _stated(out_file), False)
    st.tool_history.clear()
    br._cli_pid = lambda: None
    _probe_once(br)

    entry = st.background_tasks["b1"]
    assert entry["output_path"] == str(out_file)
    assert entry["output_sig"][0] == 7


def test_a_result_arriving_before_task_started_is_read_from_the_history(
        tmp_path):
    """When the starting result came first, the task_started handler reads
    the stated path from the tool history as it registers the row."""
    import asyncio
    from claude_agent_sdk.types import TaskStartedMessage
    out_file = tmp_path / SID / "tasks" / "b1.output"
    br, st = _bridge_with(None)
    st.session_id = SID
    st.tool_history.append({
        "tool_use_id": "tu-1", "name": "Bash", "input": {"command": "build"},
        "stated_output": str(out_file)})
    started = TaskStartedMessage(
        subtype="task_started", data={}, task_id="b1", description="a build",
        uuid="u", session_id=SID, tool_use_id="tu-1", task_type="local_bash")

    asyncio.run(br._handle_system_message(started, during_turn=True))

    assert st.background_tasks["b1"]["output_path"] == str(out_file)


def test_the_history_keeps_the_path_a_result_states_not_the_result(tmp_path):
    """Found 2026-12-16: the last 200 tool calls' whole results -- a file
    read, a build's output -- were kept, and only this path was ever read
    from them."""
    from tool_manager import complete_tool, register_tool_use
    br, st = _bridge_with(None)
    out_file = tmp_path / "tasks" / "b1.output"
    register_tool_use(st, "tu-big", "Read", {"file_path": "x"})
    complete_tool(st, "tu-big", "a line of the file\n" * 50_000, False)
    register_tool_use(st, "tu-bg", "Bash", {"command": "build"})
    complete_tool(st, "tu-bg", _stated(out_file), False)

    big, bg = list(st.tool_history)[-2:]
    assert big["stated_output"] is None and bg["stated_output"] == str(out_file)
    assert not any("a line of the file" in str(v) for h in st.tool_history
                   for v in h.values()), "the result is kept"


def test_an_agents_command_keeps_the_path_its_result_states_not_the_result(tmp_path):
    from claude_agent_sdk.types import (
        AssistantMessage, ToolResultBlock, ToolUseBlock, UserMessage)
    br, st = _bridge_with(None)
    out_file = tmp_path / "tasks" / "b2.output"
    br._take_background_agent_message(AssistantMessage(
        content=[ToolUseBlock("tu-job", "Bash", {"command": "make"})], model="m",
        parent_tool_use_id="tu-agent"))
    br._take_background_agent_message(UserMessage(
        content=[ToolResultBlock("tu-job", _stated(out_file, "b2") + "x" * 100_000, None)],
        parent_tool_use_id="tu-agent"))

    rec = br._bg_agent_tool_uses["tu-job"]
    assert rec["stated_output"] == str(out_file)
    assert "x" * 1000 not in str(rec), "the result is kept"


def test_the_history_lookup_takes_the_record_its_result_was_written_to():
    """complete_tool writes a result into the newest record for a tool use;
    the lookup must read that one, not an older duplicate without it."""
    br, st = _bridge_with(None)
    st.tool_history.append({"tool_use_id": "tu-1", "input": {"command": "c"},
                            "stated_output": None})
    st.tool_history.append({"tool_use_id": "tu-1", "input": {"command": "c"},
                            "stated_output": "C:/t/b1.output"})

    hist = br._bg_task_history({"tool_use_id": "tu-1"})

    assert hist["stated_output"] == "C:/t/b1.output"


def test_an_agents_launch_result_does_not_end_its_row():
    """A background agent's Agent tool result arrives at once ("Async agent
    launched"), after its task_started. The row under that tool use is the
    live agent's, and must keep holding the session's gates until the
    agent's own completion: complete_tool's clean-up must leave it."""
    from tool_manager import complete_tool, register_bg_task, register_tool_use
    _br, st = _bridge_with(None)
    register_tool_use(st, "tu-a", "Agent", {"prompt": "do the task"})
    register_bg_task(st, "a1", "local_agent", "a task", tool_use_id="tu-a")

    complete_tool(st, "tu-a", "Async agent launched successfully. agentId: a1",
                  False)

    assert "a1" in st.background_tasks


def test_an_agents_launch_result_as_the_cli_sends_it_does_not_end_its_row():
    """The same, with the result as the CLI sends it (2.1.321): a list of
    text blocks, which the SDK hands on as dicts.  Read as text, the launch
    is recognised; read as nothing, the agent's row went at once -- its
    progress, its stall watch and the gates it holds with it."""
    from claude_agent_sdk import ToolResultBlock
    from tool_manager import (complete_tool, register_bg_task, register_tool_use,
                              summarize_tool_result)
    _br, st = _bridge_with(None)
    register_tool_use(st, "tu-a", "Agent", {"prompt": "do the task",
                                            "run_in_background": True})
    register_bg_task(st, "a1", "local_agent", "a task", tool_use_id="tu-a")
    block = ToolResultBlock("tu-a", [
        {"type": "text", "text": "Async agent launched successfully. (This tool "
                                 "result is internal metadata)"}], None)

    complete_tool(st, "tu-a", summarize_tool_result(block), False)

    assert "a1" in st.background_tasks


def test_a_tool_result_of_text_blocks_reads_as_its_text():
    """An MCP tool's result comes the same way, and was drawn empty."""
    from claude_agent_sdk import ToolResultBlock
    from tool_manager import summarize_tool_result
    block = ToolResultBlock("tu-m", [{"type": "text", "text": "page closed"},
                                     {"type": "image", "source": {}},
                                     {"type": "text", "text": "2 tabs left"}], None)

    assert summarize_tool_result(block) == "page closed\n2 tabs left"


def test_a_tool_result_with_no_content_reads_as_nothing():
    """As history reads it, not "None"."""
    from claude_agent_sdk import ToolResultBlock
    from tool_manager import summarize_tool_result

    assert summarize_tool_result(ToolResultBlock("tu-n", None, None)) == ""


def test_a_finished_agents_leftover_rows_are_still_cleared():
    """When the Agent tool returns its agent's report, rows still registered
    under it are leaks, and go."""
    from tool_manager import complete_tool, register_bg_task, register_tool_use
    _br, st = _bridge_with(None)
    register_tool_use(st, "tu-a", "Agent", {"prompt": "do the task"})
    register_bg_task(st, "b9", "local_bash", "a leaked job", tool_use_id="tu-a")

    complete_tool(st, "tu-a", "Done: the tests pass.", False)

    assert "b9" not in st.background_tasks


def test_the_bridge_finds_and_keeps_an_unstated_output_file(tmp_path,
                                                            monkeypatch):
    """A monitor states no path: the probe finds its file by session and task
    id, and keeps the path for later probes."""
    root = _cli_root(tmp_path, monkeypatch)
    path = _cli_output(root, "0123456789abcdef", SID, "bxyeut9sj",
                       text="12345")
    br, st = _bridge_with(None)
    st.session_id = SID
    st.background_tasks["bxyeut9sj"] = {"name": "a monitor",
                                        "task_type": "monitor"}
    br._cli_pid = lambda: None

    _probe_once(br)

    entry = st.background_tasks["bxyeut9sj"]
    assert entry["output_path"] == str(path)
    assert entry["output_sig"][0] == 5


def test_the_search_for_an_unstated_file_stops_after_its_probes(tmp_path,
                                                                monkeypatch):
    """The search lists every project folder the CLI ever made. A file not
    there within the first probes is not coming, so a task is not searched
    for again for the rest of its life."""
    from bg_stall import OUTPUT_SEARCH_PROBES
    root = _cli_root(tmp_path, monkeypatch)
    br, st = _bridge_with(None)
    st.session_id = SID
    st.background_tasks["bxyeut9sj"] = {"name": "a monitor",
                                        "task_type": "monitor"}
    br._cli_pid = lambda: None

    for _ in range(OUTPUT_SEARCH_PROBES + 2):
        _probe_once(br)
    _cli_output(root, "0123456789abcdef", SID, "bxyeut9sj")
    _probe_once(br)

    entry = st.background_tasks["bxyeut9sj"]
    assert entry["output_searches"] == OUTPUT_SEARCH_PROBES
    assert entry.get("output_path") is None


def test_progress_does_not_keep_a_task_with_a_visible_process_alive():
    """Where the process can be sampled, CPU and I/O decide: a progress
    report -- a heartbeat, say -- must not keep a hung shell command from
    being called stalled and pinning the session."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)
    entry["last_progress_at"] = 1190.0

    assert stall_state(entry, now=1200.0) == STALLED


def test_a_task_with_no_identified_process_is_stopped_through_the_cli():
    """A process we did not identify cannot be killed by pid; the CLI, which
    started the task, can still stop it -- the only way to stop a background
    agent, which has no process of its own."""
    import time as _time
    from state import state_to_panels_dict
    _br, st = _bridge_with(None)
    st.background_tasks["b1"] = _probed(at=_time.monotonic())

    assert state_to_panels_dict(st)["background_tasks"][0]["stop_with"] == "cli"


def test_the_bridge_gate_helper_drops_a_stalled_task():
    import time as _time
    br, st = _bridge_with(None)
    now = _time.monotonic()
    dead = {"stall_probed": True}
    update_probe(dead, now=now - 1200.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)
    update_probe(dead, now=now, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)
    st.background_tasks["dead"] = dead
    st.background_tasks["live"] = _probed(at=now)

    assert set(br._active_bg_tasks()) == {"live"}


def test_every_gate_asks_the_filtered_set():
    """Eight places in the bridge let background work defer something: the CLI
    restart for a new compaction, a CLI recycle, a deferred reconnect (/model)
    and its flush, the bg-done bell at the end of a task's turn, the
    bg-all-done wakeup, the context trim and bg-wait parking. Another reading
    the raw registry would re-pin the session on a task proven to be doing
    nothing, so the count is pinned."""
    import inspect
    import sdk_bridge
    src = inspect.getsource(sdk_bridge.SDKBridge)
    gates = [l for l in src.splitlines() if "_active_bg_tasks()" in l
             and "def " not in l]

    assert len(gates) == 8, (
        f"expected 8 gate sites through _active_bg_tasks(); found {len(gates)}"
    )

def test_cpu_counts_the_children_doing_the_work():
    """The matched process is the task's *shell*, and a shell sleeps while a
    child compiles or runs tests.  Reading it alone reports a flat zero for a
    task working hard -- and a job like that can also go minutes without
    writing output, so both halves would read "nothing" and it would be
    declared stalled.  Found by probing a real task: the shell sat at 0.015 s
    while its children did everything."""
    from bg_stall import process_activity
    worker = FakeProc(2, ["python", "train.py"], cpu=(90.0, 10.0))
    shell = FakeProc(1, ["bash", "-c", "python train.py"], cpu=(0.01, 0.0),
                     kids=[worker])

    assert process_activity(shell)[0] == 100.01


def test_an_unreadable_child_does_not_lose_the_parents_cpu():
    from bg_stall import process_activity

    class Exploding(FakeProc):
        def cpu_times(self):
            raise RuntimeError("access denied")

    shell = FakeProc(1, ["bash"], cpu=(5.0, 0.0), kids=[Exploding(2, [])])

    assert process_activity(shell)[0] == 5.0


def test_an_unreadable_process_reports_no_cpu_at_all():
    """None, not zero: zero would be indistinguishable from a hung task and
    would let an unreadable process release the gates."""
    from bg_stall import process_activity

    class Exploding(FakeProc):
        def cpu_times(self):
            raise RuntimeError("gone")

    assert process_activity(Exploding(1, [])) is None

# --------------------------------------------------------------------------
# Disk I/O: the third signal
# --------------------------------------------------------------------------

def test_a_task_moving_data_is_working():
    """Copying a large file, walking a huge tree or pulling over the network
    burns almost no CPU and may write nothing to its own output file for
    minutes.  On output and CPU alone it is indistinguishable from a task
    blocked forever -- and would be stripped of its gate holds mid-copy."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.1, io_ops=1000, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=0.1,
                 io_ops=99000)

    assert stall_state(entry, now=1200.0) == WORKING


def test_blocked_on_io_is_not_the_same_as_doing_io():
    """The reported grep was *blocked* on I/O -- zero CPU, and its counters
    were not moving either.  That is the difference the third signal exists to
    draw, and it must still resolve to stalled."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, io_ops=1000, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=0.0,
                 io_ops=1000)

    assert stall_state(entry, now=1200.0) == STALLED


def test_io_going_backwards_does_not_count_as_progress():
    """A cumulative counter that appears to drop means a process left the tree,
    not that work happened."""
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, io_ops=9000, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=0.0,
                 io_ops=10)

    assert stall_state(entry, now=1200.0) == STALLED


def test_io_is_counted_in_operations_not_bytes():
    """A task re-reading the same cached page makes no byte progress but is
    unmistakably alive."""
    from bg_stall import process_activity
    proc = FakeProc(1, ["bash", "-c", "something long enough to match"],
                    io=(7, 5))

    assert process_activity(proc)[1] == 12


def test_io_is_summed_across_the_tree_like_cpu():
    """Same reason as CPU: the shell sleeps while the child does the copying."""
    from bg_stall import process_activity
    worker = FakeProc(2, ["cp", "big", "dest"], io=(500, 400))
    shell = FakeProc(1, ["bash", "-c", "cp big dest"], io=(2, 1), kids=[worker])

    assert process_activity(shell)[1] == 903


def test_a_process_with_no_readable_io_still_reports_its_cpu():
    """``io_counters`` can be denied per-process on Windows.  Losing the whole
    sample over it would turn a readable process into an unknown one, and
    unknown never releases a gate -- so a hung task would hold on forever."""
    from bg_stall import process_activity

    class NoIO(FakeProc):
        def io_counters(self):
            raise RuntimeError("access denied")

    got = process_activity(NoIO(1, ["bash"], cpu=(3.0, 1.0)))

    assert got == (4.0, 0)


def test_the_note_names_all_three_signals():
    entry = _probed(output_sig=(50, 1.0), cpu_s=0.0, io_ops=0, at=0.0)
    update_probe(entry, now=1200.0, output_sig=(50, 1.0), cpu_s=0.0, io_ops=0)

    note = describe_stall(entry, now=1200.0)

    assert "output" in note and "CPU" in note and "I/O" in note

