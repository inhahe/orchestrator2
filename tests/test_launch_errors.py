"""A mistyped launch flag must not fail in silence.

``orch2.bat`` starts the server through ``start /MIN`` + ``tray_minimizer``,
which gives the process a real console and then hides the window.  argparse
writes "unrecognized arguments" to *that* console and exits 2 -- before
``--log-file`` has been read, so there is no log line either.  A typo therefore
made the launch do nothing at all, invisibly.

Reported 2026-09-03: ``orch2c --noresume`` (the real flag is ``--no-continue``)
looked like "it started but didn't resume".  It had not started.  The session
the user was actually looking at came from a *different* launch, under an
account with no session for that directory -- so the silent failure got
attributed to a flag that never ran, and the genuine bug next to it (a fresh
session inheriting a stale queued prompt) was harder to see for it.

An invisible failure is worse than a loud one precisely because it gets
attributed to whatever happened next.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402


def _run(args, env_extra=None):
    import os
    env = dict(os.environ)
    # Never let a test pop a modal dialog on the developer's desktop.
    env["ORCH2_NO_DIALOG"] = "1"
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(ROOT / "server.py")] + args,
                          capture_output=True, text=True, timeout=180,
                          cwd=str(ROOT), env=env)


#: The record a real failed launch leaves, beside server.py.
REAL_LOG = ROOT / "launch-error.log"


@pytest.fixture(autouse=True)
def _log(monkeypatch, tmp_path):
    """Each test's failures are written to a file of its own: here, and in
    the servers it starts (the environment they inherit).  Never to the real
    record, which is what the suite would otherwise delete."""
    log = tmp_path / "launch-error.log"
    monkeypatch.setattr(server, "LAUNCH_ERROR_LOG", log)
    monkeypatch.setenv(server.LAUNCH_ERROR_LOG_ENV, str(log))
    return log


def _stat(path):
    """What would show *path* changed: its size and time, or that it is not."""
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (st.st_size, st.st_mtime_ns)


def test_a_failed_launch_writes_where_it_is_told_not_beside_the_code(_log):
    """The guard for the rest: the suite's failed launches leave the real
    record as it was (were it written, or deleted, its size or time would
    change)."""
    before = _stat(REAL_LOG)
    p = _run(["--noresume"])
    assert p.returncode == 2
    assert "--noresume" in _log.read_text(encoding="utf-8")
    assert _stat(REAL_LOG) == before, f"{REAL_LOG} was touched"


def test_a_bad_flag_exits_rather_than_starting():
    """The precondition for everything else: it really did not start."""
    p = _run(["--noresume"])
    assert p.returncode == 2


def test_a_bad_flag_still_prints_to_stderr():
    """A visible console must keep behaving exactly as it always did."""
    p = _run(["--noresume"])
    assert "unrecognized arguments: --noresume" in p.stderr


def test_a_bad_flag_leaves_a_file_behind():
    """The whole point: somewhere a human can look afterwards, when the
    console that got the message was hidden and is now gone."""
    _run(["--noresume"])
    assert server.LAUNCH_ERROR_LOG.exists(), "the failure left no trace at all"
    text = server.LAUNCH_ERROR_LOG.read_text(encoding="utf-8")
    assert "unrecognized arguments: --noresume" in text
    assert "--noresume" in text.split("Command line:")[1], (
        "the record does not show what was actually run")


def test_the_record_does_not_hang_the_process():
    """Written after the first version of this fix popped a *blocking* modal
    dialog on a piped run and pinned the process until it was killed."""
    p = _run(["--noresume"])          # _run would raise TimeoutExpired on a hang
    assert p.returncode == 2


def test_help_is_not_a_failure():
    """``--help`` exits 0; reporting it would cry wolf on every use."""
    p = _run(["--help"])
    assert p.returncode == 0
    assert not server.LAUNCH_ERROR_LOG.exists()


# ---------------------------------------------------------------------------
# The dialog gate
# ---------------------------------------------------------------------------

def test_no_console_is_not_the_tray_case():
    """``_console_is_hidden`` must be narrower than ``not _console_is_visible``.

    "No console at all" -- a piped run, a test, CI -- also has no *visible*
    console, but there is no human at a launcher there, and a modal dialog
    hangs until someone clicks it.  That is not hypothetical: the first version
    of this fix used the looser test and wedged a piped run.

    Asked of a process started with no console, not of the test's own: a
    suite run from a process whose console is there but hidden -- an agent's
    background shell -- is the tray case itself, and found True.
    """
    if sys.platform != "win32":
        assert server._console_is_hidden() is False
        return
    import os
    env = dict(os.environ, ORCH2_NO_DIALOG="1")
    p = subprocess.run(
        [sys.executable, "-c",
         "import sys, server; sys.stdout.write(repr(server._console_is_hidden()))"],
        capture_output=True, text=True, timeout=180, cwd=str(ROOT), env=env,
        creationflags=subprocess.DETACHED_PROCESS)
    assert p.returncode == 0, p.stderr
    assert p.stdout.strip().splitlines()[-1] == "False"


def test_no_test_shows_the_user_a_window(monkeypatch):
    """The suite's guard (conftest._no_window_shown): ORCH2_NO_DIALOG is set
    for every test, and so for every process a test starts, and under it
    the hub shows no dialog and opens no browser tab; with it taken away,
    a launch failure that asks for a dialog fails the test instead of
    showing one, and so does a message box asked of Windows itself, or a
    browser tab."""
    import os
    import webbrowser
    import conftest
    assert os.environ.get("ORCH2_NO_DIALOG") == "1"
    before = len(conftest.WINDOWS_REFUSED)
    server._report_launch_failure("made up: a launch that failed", dialog=True)
    server._open_in_browser("http://127.0.0.1:9/")
    assert conftest.WINDOWS_REFUSED[before:] == []
    monkeypatch.delenv("ORCH2_NO_DIALOG")
    boxes = ["a message box"] if sys.platform == "win32" else []
    try:
        if boxes:
            with pytest.raises(pytest.fail.Exception, match="a message box"):
                server._report_launch_failure("made up: a launch that failed",
                                              dialog=True)
            import ctypes
            with pytest.raises(pytest.fail.Exception, match="a message box"):
                ctypes.windll.user32.MessageBoxW(None, "made up", "made up", 0)
        for open_it in (server._open_in_browser, webbrowser.open):
            with pytest.raises(pytest.fail.Exception, match="a browser tab"):
                open_it("http://127.0.0.1:9/")
        assert [what for what, _args in conftest.WINDOWS_REFUSED[before:]] == [
            *boxes, *boxes, "a browser tab", "a browser tab"]
    finally:
        del conftest.WINDOWS_REFUSED[before:]


def test_the_dialog_can_be_disabled_outright():
    """An escape hatch for automation, independent of console detection."""
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert 'os.environ.get("ORCH2_NO_DIALOG")' in src


def test_the_dialog_cannot_block_forever():
    """A timeout is what keeps an unattended launch from pinning a process on
    a dialog nobody can see."""
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert "MessageBoxTimeoutW" in src, "no bounded dialog call"
    assert "timeout_ms" in src


# ---------------------------------------------------------------------------
# What it writes down keeps no secret
# ---------------------------------------------------------------------------

SECRET = "hunter2-not-real"


@pytest.mark.parametrize("given", [
    ["--external-password", SECRET],
    [f"--external-password={SECRET}"],
    ["--external-pass", SECRET],                 # a prefix: ambiguous since
                                                 # --external-password-file
    ["--external-passwrd", SECRET],              # review: mistyped, it fails the launch
])
def test_the_record_keeps_no_external_password(given):
    """Any process on the machine can read a command line, but a file keeps
    it: the record and the --log-file had every launch failure's password."""
    log = server.LAUNCH_ERROR_LOG.parent / "orchestrator2-test-secret.log"
    p = _run(["--log-file", str(log), "--external-access", "on", *given, "--noresume"])
    assert p.returncode == 2
    record = server.LAUNCH_ERROR_LOG.read_text(encoding="utf-8")
    assert "--noresume" in record and "<redacted>" in record, record
    assert SECRET not in record, "the password went into launch-error.log"
    assert SECRET not in log.read_text(encoding="utf-8"), "the password went into the log"


def test_nor_does_what_argparse_said_of_it():
    command, text = server._shown_launch(
        ["server.py", "--external-password", SECRET, "--bogus"],
        f"unrecognized arguments: --bogus {SECRET}")

    assert SECRET not in command and SECRET not in text
    assert command == "server.py --external-password <redacted> --bogus"
    assert server._shown_launch(["server.py", "--external-access", "on"], "x") == (
        "server.py --external-access on", "x"), "another --external- flag was taken for it"
