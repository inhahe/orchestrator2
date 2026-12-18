"""The startup dependency pre-flight (``server._require_dependencies``).

Reported 2026-08-28:

    "when i ran server.py from wsl the first time, it worked, then after i
     shut the server down and ran server.py from wsl again, it says
     'ModuleNotFoundError: No module named 'uvicorn''"

Both halves of that are explained by the same thing.  The first run did not
"work" in the sense of serving anything: WSL2 shares ``localhost`` with
Windows, so it found the *Windows* hub on the port, opened a session there and
``sys.exit(0)``'d at server.py:3983 — hundreds of lines above ``import
uvicorn``, which lives inside ``main()`` so that a ``--detach`` parent doesn't
pay ~1.5s to import a stack it will never use.  The second run, with that hub
shut down, fell through to actually serving and met a WSL ``python3`` that
simply has none of the dependencies installed.

The path-namespace fix (see test_cwd_namespace.py) makes that the *permanent*
WSL behaviour — a WSL launch now always declines to join a Windows hub — so a
bare ``ModuleNotFoundError`` traceback, with nothing in it to say which of the
several Pythons on this machine lacked the package, would be the standard WSL
experience from here on.  These tests pin the pre-flight that replaces it.
"""

import builtins
import importlib.util
import logging
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server  # noqa: E402


REQ_TXT = Path(server.__file__).resolve().parent / "requirements.txt"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """A failed pre-flight reports through ``_report_launch_failure``: keep its
    launch-error.log out of the project and its dialog off the screen.  And
    the tests that run ``main()`` must not leave its ``config`` behind, nor
    the environment it takes the account and key out of."""
    monkeypatch.setattr(server, "LAUNCH_ERROR_LOG", str(tmp_path / "launch-error.log"))
    monkeypatch.setenv("ORCH2_NO_DIALOG", "1")
    monkeypatch.setattr(server, "config", server.config)
    for var in ("ANTHROPIC_API_KEY", "CLAUDE_CONFIG_DIR", server.DETACH_OUTPUT_ENV):
        if var in os.environ:
            monkeypatch.setenv(var, os.environ[var])
        else:
            monkeypatch.delenv(var, raising=False)


@pytest.fixture
def log_file(tmp_path):
    """A ``--log-file`` set up the way main() sets one up."""
    path = tmp_path / "orchestrator2.log"
    handler = logging.FileHandler(str(path), encoding="utf-8")
    handler.setFormatter(logging.Formatter(server._FILE_LOG_FMT))
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield path
    finally:
        root.removeHandler(handler)
        handler.close()


def _spec_for(monkeypatch, present):
    """Make ``find_spec`` report exactly the modules in *present* as installed.

    Everything not named in ``_REQUIRED_MODULES`` is passed through to the real
    ``find_spec`` so an unrelated import inside the call under test still works.
    """
    real = importlib.util.find_spec

    def fake(name, package=None):
        if name in server._REQUIRED_MODULES:
            return object() if name in present else None
        return real(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", fake)


# --- the check itself ------------------------------------------------------

def test_a_complete_environment_passes_silently(monkeypatch, capsys):
    _spec_for(monkeypatch, set(server._REQUIRED_MODULES))
    server._require_dependencies()  # must not raise SystemExit
    assert capsys.readouterr() == ("", "")


def test_a_missing_package_stops_the_launch(monkeypatch, capsys):
    present = set(server._REQUIRED_MODULES) - {"uvicorn"}
    _spec_for(monkeypatch, present)

    with pytest.raises(SystemExit) as exc:
        server._require_dependencies()

    assert exc.value.code == 1
    captured = capsys.readouterr()
    # On stderr, with every other reason a launch stops (_stop_launch).
    assert captured.out == ""
    out = captured.err
    assert "uvicorn" in out
    # The four that ARE installed must not be blamed.
    assert "fastapi" not in out.split("Install with")[0]


def test_every_missing_package_is_named_at_once(monkeypatch, capsys):
    """Fixing five missing packages one traceback at a time is five restarts."""
    _spec_for(monkeypatch, set())

    with pytest.raises(SystemExit):
        server._require_dependencies()

    out = capsys.readouterr().err
    for dist in server._REQUIRED_MODULES.values():
        assert dist in out, f"{dist} not reported as missing"
    assert str(len(server._REQUIRED_MODULES)) in out


def test_the_message_names_the_interpreter(monkeypatch, capsys):
    """Which Python lacked it is the entire question when several can run this."""
    _spec_for(monkeypatch, set())

    with pytest.raises(SystemExit):
        server._require_dependencies()

    out = capsys.readouterr().err
    labelled = [ln for ln in out.splitlines() if "Interpreter:" in ln]
    assert labelled, "no interpreter line in:\n" + out
    assert sys.executable in labelled[0]


def test_the_message_gives_a_runnable_install_command(monkeypatch, capsys):
    _spec_for(monkeypatch, set())

    with pytest.raises(SystemExit):
        server._require_dependencies()

    out = capsys.readouterr().err
    assert "-m pip install -r" in out
    assert str(REQ_TXT) in out


def _installed(monkeypatch, versions):
    """Make the installed metadata report *versions* (distribution -> version)."""
    import importlib.metadata
    real = importlib.metadata.version

    def fake(dist):
        return versions[dist] if dist in versions else real(dist)
    monkeypatch.setattr(importlib.metadata, "version", fake)


def test_an_agent_comms_older_than_this_code_needs_stops_the_launch(monkeypatch, capsys):
    """Installed from a git URL, which pip counts as satisfied by any release:
    a hub updated by ``git pull`` alone would run against the old one, and lose
    every halt to an error logged at DEBUG."""
    _spec_for(monkeypatch, set(server._REQUIRED_MODULES))
    _installed(monkeypatch, {"agent-comms": "0.9.2"})
    with pytest.raises(SystemExit):
        server._require_dependencies()
    out = capsys.readouterr().err
    assert "too old: agent-comms 0.9.2 (needs 1.0.0 or newer)" in out
    line = next(ln.strip() for ln in REQ_TXT.read_text(encoding="utf-8").splitlines()
                if ln.startswith("agent-comms"))
    assert f'-m pip install --upgrade "{line}"' in out, "plain pip install keeps the old one"
    assert "--upgrade -r" not in out, "would move every package to its newest release"


def test_an_agent_comms_new_enough_passes(monkeypatch, capsys):
    _spec_for(monkeypatch, set(server._REQUIRED_MODULES))
    _installed(monkeypatch, {"agent-comms": "1.0.0"})
    server._require_dependencies()
    assert capsys.readouterr() == ("", "")


def test_a_release_is_read_from_its_leading_numbers():
    assert server._release("1.2.0.dev3") == (1, 2, 0)
    assert server._older_than("1.9.9", (1, 10))
    assert not server._older_than("1.1", (1, 1, 0)), "1.1 is 1.1.0"
    assert server._older_than("1.0.9", (1, 1, 0))


def test_the_distribution_name_is_reported_not_the_module_name(monkeypatch, capsys):
    """``pip install claude_agent_sdk`` is not what the user should be told."""
    _spec_for(monkeypatch, set(server._REQUIRED_MODULES) - {"claude_agent_sdk"})

    with pytest.raises(SystemExit):
        server._require_dependencies()

    out = capsys.readouterr().err
    assert "claude-agent-sdk" in out


def test_a_non_windows_launch_is_told_it_is_not_the_windows_python(
        monkeypatch, capsys):
    """The reported case: WSL python3, with a working install on the Windows one."""
    _spec_for(monkeypatch, set())
    monkeypatch.setattr(sys, "platform", "linux")

    with pytest.raises(SystemExit):
        server._require_dependencies()

    out = capsys.readouterr().err
    assert "Windows" in out


def test_a_windows_launch_is_not_given_the_wsl_hint(monkeypatch, capsys):
    _spec_for(monkeypatch, set())
    monkeypatch.setattr(sys, "platform", "win32")

    with pytest.raises(SystemExit):
        server._require_dependencies()

    out = capsys.readouterr().err
    assert "not the Windows Python" not in out


def test_a_broken_spec_counts_as_missing(monkeypatch, capsys):
    """find_spec raises on a half-installed package; that is 'missing', not a crash."""
    real = importlib.util.find_spec

    def fake(name, package=None):
        if name == "psutil":
            raise ValueError("psutil.__spec__ is None")
        if name in server._REQUIRED_MODULES:
            return object()
        return real(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", fake)

    with pytest.raises(SystemExit):
        server._require_dependencies()

    assert "psutil" in capsys.readouterr().err


def test_a_failed_check_is_kept_where_a_closed_console_cannot_lose_it(
        monkeypatch, log_file, tmp_path):
    """A tray launch's console is hidden and a failed restart's closes with it:
    the --log-file showed only 'server shut down', and nothing said why."""
    _spec_for(monkeypatch, set(server._REQUIRED_MODULES) - {"agent_comms"})

    with pytest.raises(SystemExit):
        server._require_dependencies()

    logged = log_file.read_text(encoding="utf-8")
    assert "launch failed: orchestrator2 can't start: missing 1" in logged
    assert "agent-comms" in logged
    assert "agent-comms" in (tmp_path / "launch-error.log").read_text(encoding="utf-8")


# --- the --detach child's captured output -----------------------------------

_RELEASE_CHILD = textwrap.dedent("""
    import subprocess, sys
    sys.path.insert(0, sys.argv[1])
    import server
    print("before", flush=True)
    server._release_detach_output()
    print("after: lost", flush=True)
    # A process started now inherits the std error handle, as the Claude CLI
    # does: it must be valid, not the one the release closed.  (With all
    # three streams left as None, Windows' Popen hands over no handles at
    # all, and so would not notice.)
    try:
        rc = subprocess.run(
            [sys.executable, "-c", "import sys; sys.stderr.write('grandchild')"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE).returncode
    except OSError:
        rc = 5
    sys.exit(10 + rc)
""")


def test_the_detach_child_lets_go_of_its_captured_output(tmp_path):
    """Once serving, the parent has stopped reading it: the hub's console log
    must not keep growing in it, nor the file outlive the hub in %TEMP%."""
    out = tmp_path / "captured.log"
    script = tmp_path / "child.py"
    script.write_text(_RELEASE_CHILD, encoding="utf-8")
    env = dict(os.environ, **{server.DETACH_OUTPUT_ENV: str(out)})
    with open(out, "w", encoding="utf-8") as fh:
        proc = subprocess.Popen(
            [sys.executable, str(script), str(Path(server.__file__).parent)],
            stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT, env=env)
    assert proc.wait(timeout=120) == 10, "the grandchild could not start"
    assert not out.exists(), "the captured-output file was left behind"


def test_without_a_detach_parent_the_output_is_left_alone(monkeypatch):
    monkeypatch.delenv(server.DETACH_OUTPUT_ENV, raising=False)
    dup2 = []
    monkeypatch.setattr(os, "dup2", lambda *a: dup2.append(a))
    server._release_detach_output()
    assert dup2 == []


def test_checking_does_not_import_the_dependencies(monkeypatch):
    """The lazy imports are a startup optimisation; the check must not undo them."""
    _spec_for(monkeypatch, set(server._REQUIRED_MODULES))

    imported: list[str] = []
    real_import = builtins.__import__

    def spy(name, *a, **kw):
        imported.append(name)
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", spy)
    server._require_dependencies()

    for mod in server._REQUIRED_MODULES:
        assert mod not in imported, f"{mod} was imported by the check"


# --- what is (and is not) required -----------------------------------------

def test_agent_comms_is_required():
    """The registry, the halts and the halt tools: a hub without it would run
    with none of them, and say so nowhere."""
    assert server._REQUIRED_MODULES.get("agent_comms") == "agent-comms"
    assert "agent-comms" in server._MIN_VERSIONS


def test_graphifyy_is_not_required():
    """It is named in a prompt for the agent to run, never imported by us."""
    assert "graphifyy" not in server._REQUIRED_MODULES
    assert "graphifyy" not in server._REQUIRED_MODULES.values()


def test_every_required_package_is_in_requirements_txt():
    """Otherwise the install command we print doesn't fix what we complained about."""
    text = REQ_TXT.read_text(encoding="utf-8").lower()
    for dist in server._REQUIRED_MODULES.values():
        assert dist.lower() in text, f"{dist} missing from requirements.txt"


def test_the_lazily_imported_serving_stack_is_covered():
    """A dependency imported inside main() but unlisted still yields a traceback.

    These two are the ones the lazy-import optimisation hides until the very
    end of startup, which is exactly why they need pre-flighting.
    """
    src = Path(server.__file__).read_text(encoding="utf-8")
    assert "from fastapi import" in src   # still lazily imported...
    assert "import uvicorn" in src
    assert "fastapi" in server._REQUIRED_MODULES   # ...and still pre-flighted
    assert "uvicorn" in server._REQUIRED_MODULES


# --- where the check is called from ----------------------------------------

class _Boom(Exception):
    """Sentinel: the pre-flight ran."""


class _FakeSock:
    def close(self):
        pass


def _no_hub(monkeypatch):
    monkeypatch.setattr(server, "_probe_hub", lambda port: None)


def _held_by_the_hub(monkeypatch):
    """The launch's port is held -- by the hub it joins -- so it looks."""
    def held(host, port, **kw):
        raise server.PortUnavailable(port, OSError(10048, "made up: held"))

    monkeypatch.setattr(server, "_bind_port", held)


def test_joining_a_hub_does_not_run_the_check(monkeypatch, capsys):
    """A join never imports fastapi/uvicorn, so requiring them would reject
    launches that work fine today."""
    monkeypatch.setattr(sys, "argv", ["server.py"])
    _held_by_the_hub(monkeypatch)
    monkeypatch.setattr(server, "_probe_hub", lambda port: {"app": "orchestrator2"})
    monkeypatch.setattr(server, "_launch_into_hub", lambda *a, **kw: "s7")

    def boom(**_kw):
        raise _Boom()

    monkeypatch.setattr(server, "_require_dependencies", boom)

    with pytest.raises(SystemExit) as exc:
        server.main()

    assert exc.value.code == 0
    assert "Joined running orchestrator2 hub" in capsys.readouterr().out


def test_the_serving_path_runs_the_check(monkeypatch):
    monkeypatch.setattr(
        sys, "argv",
        ["server.py", "--standalone", "--skip-auto-login", "--port", "8299"],
    )
    _no_hub(monkeypatch)
    monkeypatch.setattr(server, "_bind_port", lambda *a, **kw: (_FakeSock(), 8299))

    def boom(**_kw):
        raise _Boom()

    monkeypatch.setattr(server, "_require_dependencies", boom)

    with pytest.raises(_Boom):
        server.main()


def test_the_check_runs_before_anything_starts_listening(monkeypatch):
    """A failed pre-flight must not leave a splash page serving on the port —
    the user would see a browser tab that never becomes an orchestrator."""
    monkeypatch.setattr(
        sys, "argv",
        ["server.py", "--standalone", "--skip-auto-login", "--port", "8299"],
    )
    _no_hub(monkeypatch)
    monkeypatch.setattr(server, "_bind_port", lambda *a, **kw: (_FakeSock(), 8299))

    started = []
    monkeypatch.setattr(
        server, "_serve_splash_until",
        lambda *a, **kw: started.append(True),
    )

    def boom(**_kw):
        raise _Boom()

    monkeypatch.setattr(server, "_require_dependencies", boom)

    with pytest.raises(_Boom):
        server.main()

    assert started == [], "splash pre-server started before the pre-flight"


def test_a_restart_child_checks_before_waiting_for_the_port(monkeypatch):
    """The old hub hands over its port if the replacement is still alive ~3 s
    after starting; a replacement that waited up to 20 s for that port before
    finding a package missing would leave no server at all.  Nor may it look
    for its session first: that search spans every directory and account."""
    monkeypatch.setattr(
        sys, "argv",
        ["server.py", "--wait-port", "--skip-auto-login", "--port", "8299"],
    )
    _no_hub(monkeypatch)
    order = []

    def bind(*a, **kw):
        order.append("bind")
        raise _Boom()           # it got this far without checking

    def settle(cfg):
        order.append("settle")
        return cfg, None, None

    def boom(**_kw):
        order.append("check")
        raise _Boom()

    monkeypatch.setattr(server, "_bind_port", bind)
    monkeypatch.setattr(server, "_settle_launch_resume", settle)
    monkeypatch.setattr(server, "_require_dependencies", boom)

    with pytest.raises(_Boom):
        server.main()

    assert order == ["check"]


def test_the_serving_path_prepares_the_environment_its_clis_inherit(monkeypatch):
    monkeypatch.setattr(
        sys, "argv",
        ["server.py", "--standalone", "--skip-auto-login", "--port", "8299"],
    )
    _no_hub(monkeypatch)
    monkeypatch.setattr(server, "_bind_port", lambda *a, **kw: (_FakeSock(), 8299))
    monkeypatch.setattr(server, "_require_dependencies", lambda **_kw: None)

    def boom():
        raise _Boom()

    monkeypatch.setattr(server, "_prepare_agent_comms_env", boom)
    with pytest.raises(_Boom):
        server.main()


def test_the_hub_tells_its_sessions_itself_and_lends_them_no_name(monkeypatch):
    """agent-comms' hook leaves a session with AGENT_COMMS_TOLD_BY to the
    program that set it; AGENT_COMMS_NAME names one caller, not every session."""
    import agent_comms
    from agent_comms.cli import NAME_ENV

    monkeypatch.setenv(NAME_ENV, "Lane-X")
    monkeypatch.delenv(agent_comms.TOLD_BY_ENV, raising=False)
    server._prepare_agent_comms_env()
    assert NAME_ENV not in os.environ
    assert os.environ[agent_comms.TOLD_BY_ENV] == f"orchestrator2:{os.getpid()}", \
        "the hook could not tell this hub's sessions from a claude started in one"
