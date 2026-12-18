"""Where the hub's external password comes from, and where it must not go.

A command line can be read by any process on the machine (``Win32_Process``,
``ps``), and an environment variable is inherited by everything the hub
starts.  So:

**A file.**  ``--external-password-file`` / ``ORCH2_EXTERNAL_PASSWORD_FILE``
name a file holding it, read at startup and by a restart.  A flag wins over
the variables; both flags, or both variables, is an error.  A file that
cannot be read, is not a regular file, is empty or is not one line of
printable text is no password: external access is refused, and the warning
says why.  It never fails open.

**Nothing the hub starts inherits it**: the variables are taken out of the
environment at parse time, the switches' with them.

**The next hub** (``--detach``'s child, a restart's replacement) **is given
it in its environment, never on its command line.**

Every password here is made up.
"""

from __future__ import annotations

import base64
import codecs
import logging
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands                                      # noqa: E402
import server                                        # noqa: E402
from hubkit import ListeningSocket                   # noqa: E402
from config import parse_args                        # noqa: E402
from tests.test_external_auth import _drive, _inner_app  # noqa: E402

PW = "made-up-pw-7Q"
OTHER = "another-made-up-pw"


def _pw_file(tmp_path, content: bytes | str, name="pw.txt"):
    path = tmp_path / name
    path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
    return path


def _policy(argv=()):
    return server._resolve_external_auth(parse_args(["--external-access", "on", *argv]))


# ---------------------------------------------------------------------------
# Which source wins
# ---------------------------------------------------------------------------

def _source(monkeypatch, tmp_path, argv=(), env=None):
    """(value, file) a launch with *argv* and the variables in *env* takes."""
    for name, value in (env or {}).items():
        monkeypatch.setenv(name, value)
    cfg = parse_args(list(argv))
    return cfg.external_password, cfg.external_password_file


def test_the_flag_wins_over_everything(monkeypatch, tmp_path):
    f = str(_pw_file(tmp_path, OTHER))
    assert _source(monkeypatch, tmp_path, ["--external-password", PW], {
        "ORCH2_EXTERNAL_PASSWORD": OTHER,
        "ORCH2_EXTERNAL_PASSWORD_FILE": f}) == (PW, None)


def test_the_file_flag_wins_over_both_variables(monkeypatch, tmp_path):
    f = str(_pw_file(tmp_path, PW))
    assert _source(monkeypatch, tmp_path, ["--external-password-file", f], {
        "ORCH2_EXTERNAL_PASSWORD": OTHER,
        "ORCH2_EXTERNAL_PASSWORD_FILE": str(tmp_path / "other.txt")}) == (None, f)


def _both_variables(monkeypatch, tmp_path, argv):
    monkeypatch.setenv("ORCH2_EXTERNAL_PASSWORD", PW)
    monkeypatch.setenv("ORCH2_EXTERNAL_PASSWORD_FILE", str(_pw_file(tmp_path, OTHER)))
    return server._resolve_external_auth(parse_args(argv))


def test_both_variables_at_once_refuse_outside_clients(monkeypatch, tmp_path):
    """One is left over from before, and nothing says which: neither is
    taken, rather than one silently outranking the other."""
    p = _both_variables(monkeypatch, tmp_path, ["--external-access", "on"])
    assert p.enabled is False and p.password is None
    assert "ORCH2_EXTERNAL_PASSWORD and ORCH2_EXTERNAL_PASSWORD_FILE" in p.warn
    assert PW not in p.warn and OTHER not in p.warn
    # Taken out of the environment all the same.
    assert not {"ORCH2_EXTERNAL_PASSWORD", "ORCH2_EXTERNAL_PASSWORD_FILE"} & set(os.environ)


def test_but_not_a_launch_for_the_lan(monkeypatch, tmp_path):
    """Left in a user's environment, the conflict would otherwise stop every
    launch: the LAN's, a joining one, one an agent makes."""
    assert _both_variables(monkeypatch, tmp_path, []) == server.ExternalAuthPolicy(
        False, None, None)


def test_a_flag_settles_the_conflict(monkeypatch, tmp_path):
    f = str(_pw_file(tmp_path, PW, name="flag.txt"))
    p = _both_variables(monkeypatch, tmp_path,
                        ["--external-access", "on", "--external-password-file", f])
    assert (p.enabled, p.password) == (True, PW)


def test_a_file_variable_of_quotes_alone_is_unset(monkeypatch, tmp_path):
    """cmd's ``set VAR=""`` leaves the quotes: no file, and no conflict."""
    assert _source(monkeypatch, tmp_path, [], {
        "ORCH2_EXTERNAL_PASSWORD": PW, "ORCH2_EXTERNAL_PASSWORD_FILE": '""'}) == (PW, None)


def test_a_file_under_home_is_found(monkeypatch, tmp_path):
    """``~`` as --config-dir takes it, wherever no shell expanded it: a
    quoted flag, a variable set in a .bat file."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    for argv, env in ((["--external-password-file", "~/pw.txt"], {}),
                      ([], {"ORCH2_EXTERNAL_PASSWORD_FILE": "~/pw.txt"})):
        assert _source(monkeypatch, tmp_path, argv, env) == (
            None, str(tmp_path / "pw.txt"))


def test_the_file_variable_is_the_last_resort(monkeypatch, tmp_path):
    f = str(tmp_path / "pw.txt")
    assert _source(monkeypatch, tmp_path, [], {
        "ORCH2_EXTERNAL_PASSWORD_FILE": f}) == (None, f)


def test_a_blank_variable_is_not_given(monkeypatch, tmp_path):
    """An empty variable is an unset one in a shell, so the next source
    counts; a blank flag, though, is given, and means no password."""
    f = str(tmp_path / "pw.txt")
    assert _source(monkeypatch, tmp_path, [], {
        "ORCH2_EXTERNAL_PASSWORD": "  ",
        "ORCH2_EXTERNAL_PASSWORD_FILE": f}) == (None, f)
    assert _source(monkeypatch, tmp_path, [], {
        "ORCH2_EXTERNAL_PASSWORD_FILE": " "}) == (None, None)
    assert _source(monkeypatch, tmp_path, ["--external-password", ""], {
        "ORCH2_EXTERNAL_PASSWORD_FILE": f})[1] is None


def test_nothing_given_is_no_password(monkeypatch, tmp_path):
    assert _source(monkeypatch, tmp_path) == (None, None)


def test_both_flags_at_once_are_refused(capsys):
    with pytest.raises(SystemExit) as exc:
        parse_args(["--external-password", PW, "--external-password-file", "x"])
    assert exc.value.code == 2
    assert "not allowed with" in capsys.readouterr().err


def test_a_relative_file_is_read_where_the_launch_ran(monkeypatch, tmp_path):
    """The hub changes directory later (/cwd), and hands the path to the hubs
    it starts, so it is made absolute at once."""
    monkeypatch.chdir(tmp_path)
    for argv, env in ((["--external-password-file", "pw.txt"], {}),
                      ([], {"ORCH2_EXTERNAL_PASSWORD_FILE": "pw.txt"})):
        assert _source(monkeypatch, tmp_path, argv, env) == (
            None, str(tmp_path / "pw.txt"))


def test_the_value_is_kept_out_of_the_configs_repr():
    assert PW not in repr(parse_args(["--external-password", PW]))


# ---------------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("content", [
    PW,
    PW + "\n",
    PW + "\r\n",
    "  " + PW + "\t\n\n",
    codecs.BOM_UTF8 + PW.encode() + b"\r\n",                    # Notepad, once
    codecs.BOM_UTF16_LE + (PW + "\r\n").encode("utf-16-le"),     # PowerShell 5's >
    codecs.BOM_UTF16_BE + PW.encode("utf-16-be"),
], ids=["bare", "lf", "crlf", "padded", "utf8-bom", "utf16-le", "utf16-be"])
def test_the_file_holds_the_password(tmp_path, content):
    f = _pw_file(tmp_path, content)
    p = _policy(["--external-password-file", str(f)])
    assert (p.enabled, p.password, p.warn) == (True, PW, None)


def test_a_non_ascii_password_is_read_as_utf8(tmp_path):
    f = _pw_file(tmp_path, "pässwörd-made-up\n")
    assert _policy(["--external-password-file", str(f)]).password == "pässwörd-made-up"


@pytest.mark.parametrize("make,why", [
    (lambda d: d / "missing.txt", "could not be read"),
    (lambda d: d, "is not a regular file"),                   # a directory
    (lambda d: _pw_file(d, "x" * 4097), "longer than any password"),
    (lambda d: _pw_file(d, codecs.BOM_UTF16_LE + b"a"), "is not UTF-16 text"),
    (lambda d: _pw_file(d, b""), "is empty"),
    (lambda d: _pw_file(d, " \r\n\t\n"), "is empty"),
    (lambda d: _pw_file(d, PW + "\n" + OTHER + "\n"), "more than one line"),
    (lambda d: _pw_file(d, b"\xff\x00\xfe made-up"), "is not UTF-8 text"),
], ids=["missing", "directory", "too-long", "odd-utf16", "empty", "blank",
        "two-lines", "not-text"])
def test_a_file_that_gives_no_password_is_refused_and_says_why(tmp_path, make, why):
    """Never fail open, and never leave the operator guessing."""
    path = str(make(tmp_path))
    p = _policy(["--external-password-file", path])
    assert p.enabled is False and p.password is None, "opened up without a password"
    assert p.warn and why in p.warn and path in p.warn, p.warn
    assert "refusing all non-LAN connections" in p.warn
    assert server.EXTERNAL_HOWTO in p.warn


def test_the_warning_never_quotes_the_file(tmp_path):
    """Two lines are refused, and neither is a guess the warning may show."""
    f = _pw_file(tmp_path, PW + "\n" + OTHER)
    warn = _policy(["--external-password-file", str(f)]).warn
    assert PW not in warn and OTHER not in warn


def test_a_file_is_not_read_while_access_is_off(tmp_path):
    """Off is the intended state and must not nag, whatever file is named."""
    p = server._resolve_external_auth(parse_args(
        ["--external-password-file", str(tmp_path / "missing.txt")]))
    assert p == server.ExternalAuthPolicy(False, None, None)


def test_the_files_password_lets_its_owner_in(tmp_path):
    f = _pw_file(tmp_path, PW + "\n")
    mw = server._ExternalAuthMiddleware(
        _inner_app, password=_policy(["--external-password-file", str(f)]).password)
    basic = [(b"authorization", b"Basic " + base64.b64encode(f"u:{PW}".encode()))]
    status, _, ran = _drive(mw, ip="8.8.8.8", headers=basic)
    assert status == 200 and ran
    status, _, ran = _drive(mw, ip="8.8.8.8", headers=[(
        b"authorization", b"Basic " + base64.b64encode(f"u:{PW}\n".encode()))])
    assert not ran, "the newline the file ended with became part of it"


# ---------------------------------------------------------------------------
# Who else can read the file
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode,warned", [
    (0o100600, False), (0o100400, False), (0o100700, False),
    (0o100640, True), (0o100604, True), (0o100644, True),
])
def test_a_file_others_can_read_is_cautioned_about(mode, warned):
    caution = server._password_file_caution("/home/u/pw", mode)
    assert bool(caution) is warned
    if warned:
        assert "chmod 600 /home/u/pw" in caution


def test_the_mode_is_checked_only_where_it_means_something(tmp_path):
    """On Windows a file's mode bits say every user may read it, whoever may;
    checked there, every password file would be cautioned about."""
    f = _pw_file(tmp_path, PW)
    if os.name == "posix":
        f.chmod(0o600)
        assert _policy(["--external-password-file", str(f)]).caution is None
        f.chmod(0o644)
        assert "chmod 600" in _policy(["--external-password-file", str(f)]).caution
    else:
        assert _policy(["--external-password-file", str(f)]).caution is None


# ---------------------------------------------------------------------------
# /status reports what the hub enforces
# ---------------------------------------------------------------------------

def _built(monkeypatch, argv):
    """The policy a hub launched with *argv* serves with, as build_app hands
    it to /status."""
    monkeypatch.setattr(commands, "hub_external_access", None)
    monkeypatch.setattr(server, "_external_auth", None)
    monkeypatch.setattr(server, "config", parse_args(list(argv)))
    server.build_app()
    return commands.hub_external_access


def test_status_reports_the_policy_the_hub_started_with(monkeypatch, tmp_path):
    f = _pw_file(tmp_path, PW)
    policy = _built(monkeypatch, ["--external-access", "on",
                                  "--external-password-file", str(f)])
    assert server.app.password == PW
    assert server._external_auth.password == PW, "a restart cannot check it"
    assert policy == commands.HubExternalAccess(True, None, False)
    assert commands._external_access_summary().startswith("on ")
    # Read once: a file changed since is the next start's.
    f.unlink()
    assert commands._external_access_summary().startswith("on ")


def test_status_says_why_access_is_refused(monkeypatch, tmp_path):
    missing = str(tmp_path / "missing.txt")
    _built(monkeypatch, ["--external-access", "on", "--external-password-file", missing])
    line = commands._external_access_summary()
    assert line.startswith("ON BUT REFUSED")
    assert missing in line and "could not be read" in line


def test_status_without_a_hub_does_not_guess(monkeypatch):
    monkeypatch.setattr(commands, "hub_external_access", None)
    monkeypatch.setattr(server, "_external_auth", None)
    assert commands._external_access_summary() == "unknown"


# ---------------------------------------------------------------------------
# Nothing the hub starts inherits it
# ---------------------------------------------------------------------------

def test_the_launch_takes_the_variable_out_of_its_environment(monkeypatch):
    """And keeps the password: the hub still enforces it."""
    monkeypatch.setenv("ORCH2_EXTERNAL_PASSWORD", PW)
    cfg = parse_args(["--external-access", "on"])
    assert "ORCH2_EXTERNAL_PASSWORD" not in os.environ
    assert server._resolve_external_auth(cfg).password == PW


@pytest.mark.parametrize("argv", [
    ["--external-password", OTHER],
    ["--external-password-file", "elsewhere.txt"],
])
def test_they_are_taken_out_whichever_wins(monkeypatch, tmp_path, argv):
    """A variable a flag outranks is still the password, to whoever reads it."""
    monkeypatch.setenv("ORCH2_EXTERNAL_PASSWORD", PW)
    monkeypatch.setenv("ORCH2_EXTERNAL_PASSWORD_FILE", str(tmp_path / "pw.txt"))
    parse_args(argv)
    assert not {"ORCH2_EXTERNAL_PASSWORD", "ORCH2_EXTERNAL_PASSWORD_FILE"} & set(os.environ)


def test_a_file_named_by_the_variable_is_still_read(monkeypatch, tmp_path):
    monkeypatch.setenv("ORCH2_EXTERNAL_PASSWORD_FILE", str(_pw_file(tmp_path, PW)))
    cfg = parse_args(["--external-access", "on"])
    assert "ORCH2_EXTERNAL_PASSWORD_FILE" not in os.environ
    assert server._resolve_external_auth(cfg).password == PW


def test_a_process_the_hub_starts_does_not_inherit_it(monkeypatch, tmp_path):
    """Every process the hub starts inherits its environment, or a copy of it
    (account.child_env): an agent's command, git, graphify, the pickers, the
    login and logout CLIs.  One of each, for real."""
    import json
    import subprocess

    import account
    monkeypatch.setenv("ORCH2_EXTERNAL_PASSWORD", PW)
    monkeypatch.setenv("ORCH2_EXTERNAL_PASSWORD_FILE", str(tmp_path / "pw.txt"))
    parse_args(["--external-access", "on", "--external-password", OTHER])
    show_env = [sys.executable, "-c", "import json, os; print(json.dumps(dict(os.environ)))"]
    for env in (None, account.child_env(), account.child_env(str(tmp_path))):
        out = subprocess.run(show_env, capture_output=True, text=True, timeout=60,
                             env=env, encoding="utf-8")
        child = json.loads(out.stdout)
        assert not {"ORCH2_EXTERNAL_PASSWORD", "ORCH2_EXTERNAL_PASSWORD_FILE"} & set(child)
        assert PW not in out.stdout


def test_the_sessions_cli_is_started_without_it(monkeypatch):
    """The SDK starts each session's CLI with this process's environment
    under the options' env, so its hooks, MCP servers and every command an
    agent runs would inherit the password from it.  The real SDK, up to the
    point where it would start the process."""
    import asyncio
    import dataclasses

    from claude_agent_sdk._internal.transport import subprocess_cli
    from sdk_bridge import SDKBridge
    from state import init_state_from_config

    monkeypatch.setenv("ORCH2_EXTERNAL_PASSWORD", PW)
    cfg = parse_args(["--external-access", "on"])

    async def broadcast(_msg):
        pass

    bridge = SDKBridge(config=cfg, state=init_state_from_config(cfg),
                       broadcaster=broadcast)
    options = dataclasses.replace(bridge._make_options(), cli_path=sys.executable)
    seen = {}

    async def open_process(cmd, **kw):
        seen["env"] = kw["env"]
        raise OSError("not started: a test")

    monkeypatch.setattr(subprocess_cli.anyio, "open_process", open_process)
    monkeypatch.setenv("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")
    with pytest.raises(Exception):
        asyncio.run(subprocess_cli.SubprocessCLITransport("", options).connect())
    assert seen.get("env"), "the SDK never got as far as starting the CLI"
    assert "ORCH2_EXTERNAL_PASSWORD" not in seen["env"]
    assert PW not in seen["env"].values()


def _startup_log(monkeypatch, caplog, policy, argv=()):
    """What a hub launched with *argv* logs at startup when it resolves
    *policy*."""
    monkeypatch.setattr(server, "_resolve_external_auth", lambda _cfg: policy)
    monkeypatch.setattr(commands, "hub_external_access", None)
    monkeypatch.setattr(server, "_external_auth", None)
    monkeypatch.setattr(server, "config", parse_args(list(argv)))
    with caplog.at_level(logging.INFO, logger="orchestrator2"):
        server.build_app()
    return [r.getMessage() for r in caplog.records if r.name == "orchestrator2"]


def test_a_file_others_can_read_is_logged_at_startup(monkeypatch, caplog):
    said = _startup_log(monkeypatch, caplog, server.ExternalAuthPolicy(
        True, PW, None, "the external password file /x can be read by other users"))
    assert any(m.startswith("SECURITY: the external password file /x") for m in said), said
    assert not any(PW in m for m in said)


def test_the_startup_line_names_the_file(monkeypatch, caplog, tmp_path):
    f = str(_pw_file(tmp_path, PW))
    said = _startup_log(monkeypatch, caplog, server.ExternalAuthPolicy(True, PW, None),
                        ["--external-password-file", f])
    assert any(m.startswith("external access: ON") and f in m for m in said), said
    assert not any(PW in m for m in said)


# ---------------------------------------------------------------------------
# Remote connections are unencrypted, and the hub says so
# ---------------------------------------------------------------------------

def test_the_hub_says_once_that_remote_connections_are_unencrypted(monkeypatch, caplog):
    """The hub serves plain HTTP: a remote sign-in sends the password, and
    the page, as they are.  Once a start, as a warning, in the line that
    says external access is on."""
    said = _startup_log(monkeypatch, caplog, server.ExternalAuthPolicy(True, PW, None))
    plain = [r for r in caplog.records if "unencrypted" in r.getMessage()]
    assert len(plain) == 1, said
    assert plain[0].getMessage().startswith("external access: ON")
    assert plain[0].levelno == logging.WARNING
    assert "VPN" in plain[0].getMessage()


@pytest.mark.parametrize("policy", [
    server.ExternalAuthPolicy(False, None, None),
    server.ExternalAuthPolicy(False, None, "external access is ON but no password "
                              "is set — refusing all non-LAN connections."),
], ids=["off", "refused"])
def test_nor_is_it_said_when_nothing_comes_in_from_outside(monkeypatch, caplog, policy):
    said = _startup_log(monkeypatch, caplog, policy)
    assert not any("unencrypted" in m for m in said), said


def test_status_says_it_too(monkeypatch, tmp_path):
    _built(monkeypatch, ["--external-access", "on",
                         "--external-password-file", str(_pw_file(tmp_path, PW))])
    assert "unencrypted HTTP" in commands._external_access_summary()


# ---------------------------------------------------------------------------
# The next hub is given it in its environment, never on its command line
# ---------------------------------------------------------------------------
#
# A --detach launch hands off to a headless child, and a ⟳ Restart to a
# replacement, both started with the launch's own flags but the password's.

#: The ways a launch can be given it.  "<file>" stands for a file holding PW.
GIVEN = {
    "flag": (["--external-password", PW], {}),
    "flag=": ([f"--external-password={PW}"], {}),
    "variable": ([], {"ORCH2_EXTERNAL_PASSWORD": PW}),
    "file flag": (["--external-password-file", "<file>"], {}),
    "file flag=": (["--external-password-file=<file>"], {}),
    "file variable": ([], {"ORCH2_EXTERNAL_PASSWORD_FILE": "<file>"}),
}
#: The rest of the launch, which must reach the next hub as it was.
AROUND = (["server.py", "--external-access", "on", "--model", "claude-test"],
          ["--log-file", "hub.log", "--no-auto-shutdown"])


def _launch(tmp_path, how):
    """(argv, env) of a launch given the password *how*, with what else it
    was given around it."""
    f = str(_pw_file(tmp_path, PW + "\n"))
    flags, env = GIVEN[how]
    flags = [a.replace("<file>", f) for a in flags]
    env = {k: v.replace("<file>", f) for k, v in env.items()}
    return AROUND[0] + flags + AROUND[1], env


def _detached(monkeypatch, argv, env):
    """(argv, env) the headless child of a --detach launch of *argv* in *env*
    is started with."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    cfg = parse_args(argv[1:] + ["--detach"])
    return (server._detach_child_argv(argv + ["--detach"], cfg, 8420),
            server._detach_child_env(cfg))


def _restarted(monkeypatch, argv, env):
    """(argv, env) ⟳ Restart of a hub launched as *argv* in *env* starts its
    replacement with."""
    import asyncio
    import subprocess

    from state import State
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    seen = {}

    def fake_popen(args, **kw):
        seen["argv"], seen["env"] = list(args), dict(kw["env"])
        raise OSError("not started: a test")

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(server, "_listening", (ListeningSocket(),))
    monkeypatch.setattr(sys, "argv", list(argv))
    monkeypatch.setattr(server, "config", parse_args(argv[1:]))
    st = State()
    st.session_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)
    asyncio.run(server.api_restart())
    return seen["argv"], seen["env"]


def _as_the_new_hub(monkeypatch, argv, env):
    """The policy a hub started as *argv* (interpreter first) in *env*
    serves with."""
    for name in ("ORCH2_EXTERNAL_PASSWORD", "ORCH2_EXTERNAL_PASSWORD_FILE",
                 "ORCH2_EXTERNAL_PASSWORD_PROBLEM",
                 "ORCH2_EXTERNAL_ACCESS", "ORCH2_TRUST_TAILSCALE", "ORCH2_LAN_TRUST"):
        if name in env:
            monkeypatch.setenv(name, env[name])
        else:
            monkeypatch.delenv(name, raising=False)
    return server._resolve_external_auth(parse_args(argv[2:]))


@pytest.mark.parametrize("handoff", [_detached, _restarted], ids=["detach", "restart"])
@pytest.mark.parametrize("how", list(GIVEN))
def test_the_next_hub_gets_it_in_its_environment_only(monkeypatch, tmp_path, handoff, how):
    argv, env = _launch(tmp_path, how)
    child_argv, child_env = handoff(monkeypatch, argv, env)

    assert not any(PW in a for a in child_argv), child_argv
    assert not any(server._is_secret_flag(a) for a in child_argv), child_argv
    if "file" in how:
        # Its path, so that the new hub reads it afresh; never its content.
        assert child_env["ORCH2_EXTERNAL_PASSWORD_FILE"] == str(tmp_path / "pw.txt")
        assert "ORCH2_EXTERNAL_PASSWORD" not in child_env
        assert PW not in child_env.values()
    else:
        assert child_env["ORCH2_EXTERNAL_PASSWORD"] == PW
        assert "ORCH2_EXTERNAL_PASSWORD_FILE" not in child_env
    policy = _as_the_new_hub(monkeypatch, child_argv, child_env)
    assert (policy.enabled, policy.password) == (True, PW)


@pytest.mark.parametrize("handoff", [_detached, _restarted], ids=["detach", "restart"])
@pytest.mark.parametrize("how", ["flag", "flag=", "file flag", "file flag="])
def test_every_other_flag_goes_as_it_did(monkeypatch, tmp_path, handoff, how):
    argv, env = _launch(tmp_path, how)
    with_it = handoff(monkeypatch, argv, env)[0]
    without = handoff(monkeypatch, AROUND[0] + AROUND[1], {})[0]
    assert with_it == without


def test_a_restarted_hub_hands_it_on_again(monkeypatch, tmp_path):
    """The detached child's own restart: given it in its environment, it
    gives it on the same way."""
    for how in ("flag", "file flag"):
        child_argv, child_env = _detached(monkeypatch, *_launch(tmp_path, how))
        again_argv, again_env = _restarted(monkeypatch, ["server.py"] + child_argv[2:],
                                           child_env)
        assert not any(PW in a for a in again_argv)
        assert _as_the_new_hub(monkeypatch, again_argv, again_env).password == PW


def test_a_restart_reads_the_file_again(monkeypatch, tmp_path):
    """Change the password in the file, restart, and the new one is in force."""
    argv, env = _launch(tmp_path, "file flag")
    child_argv, child_env = _restarted(monkeypatch, argv, env)
    _pw_file(tmp_path, OTHER + "\n")
    assert _as_the_new_hub(monkeypatch, child_argv, child_env).password == OTHER


def test_the_file_is_found_from_wherever_the_hub_is_by_then(monkeypatch, tmp_path):
    """A relative path, resolved where the launch ran; the hub may be in
    another directory by the time it restarts (/cwd)."""
    _pw_file(tmp_path, PW)
    monkeypatch.chdir(tmp_path)
    argv = AROUND[0] + ["--external-password-file", "pw.txt"] + AROUND[1]
    child_argv, child_env = _restarted(monkeypatch, argv, {})
    monkeypatch.chdir(tmp_path.parent)
    assert _as_the_new_hub(monkeypatch, child_argv, child_env).password == PW


def test_the_next_hub_takes_the_password_this_one_did(monkeypatch, tmp_path):
    """A variable this hub's flag outranked must not reach the next hub,
    where, with the flag gone, it would win."""
    argv, env = _launch(tmp_path, "file flag")
    child_argv, child_env = _restarted(
        monkeypatch, argv, {**env, "ORCH2_EXTERNAL_PASSWORD": OTHER})
    assert "ORCH2_EXTERNAL_PASSWORD" not in child_env
    assert _as_the_new_hub(monkeypatch, child_argv, child_env).password == PW


def test_a_launch_without_one_hands_none_on(monkeypatch, tmp_path):
    for handoff in (_detached, _restarted):
        _, child_env = handoff(monkeypatch, AROUND[0] + AROUND[1], {})
        assert not {"ORCH2_EXTERNAL_PASSWORD", "ORCH2_EXTERNAL_PASSWORD_FILE"} & set(child_env)


def test_only_the_password_flags_are_left_off():
    argv = ["server.py", "--external-password", PW, "--model", "m",
            "--external-password-f=f.txt", "--port", "1",
            "--external-password-file", "g.txt", "--debug",
            "-p", "--password reset is broken", "--effort", "high",
            "--append-system-prompt", "--external-password-file is new",
            "--session-note=--external-password-file note"]
    parse_args(argv[3:])            # argparse takes these values as values
    assert server._without_password_flags(argv) == [
        "server.py", "--model", "m", "--port", "1", "--debug",
        "-p", "--password reset is broken", "--effort", "high",
        "--append-system-prompt", "--external-password-file is new",
        "--session-note=--external-password-file note"]


def test_the_next_hub_is_given_one_of_them_and_only_that():
    """Whatever the environment it is handed already holds; and the two
    switches as this hub resolved them, their variables consumed here."""
    import dataclasses
    stale = {"ORCH2_EXTERNAL_PASSWORD": OTHER, "ORCH2_EXTERNAL_PASSWORD_FILE": "/old",
             "ORCH2_EXTERNAL_ACCESS": "on", "ORCH2_TRUST_TAILSCALE": "on",
             "ORCH2_LAN_TRUST": "loopback", "KEEP": "1"}
    base = parse_args([])
    off = {"ORCH2_EXTERNAL_ACCESS": "off", "ORCH2_TRUST_TAILSCALE": "off",
           "ORCH2_LAN_TRUST": "on"}
    for cfg, want in (
            (dataclasses.replace(base, external_password_file="/f"),
             {**off, "ORCH2_EXTERNAL_PASSWORD_FILE": "/f"}),
            (dataclasses.replace(base, external_password=PW),
             {**off, "ORCH2_EXTERNAL_PASSWORD": PW}),
            (dataclasses.replace(base, external_access=True, trust_tailscale=True,
                                 lan_trust="off"),
             {"ORCH2_EXTERNAL_ACCESS": "on", "ORCH2_TRUST_TAILSCALE": "on",
              "ORCH2_LAN_TRUST": "off"}),
            (base, off)):
        env = dict(stale)
        server._hand_access_over(env, cfg)
        assert env == {"KEEP": "1", **want}


@pytest.mark.parametrize("name,flag,field", [
    ("ORCH2_EXTERNAL_ACCESS", ["--external-access", "off"], "external_access"),
    ("ORCH2_TRUST_TAILSCALE", ["--no-trust-tailscale"], "trust_tailscale"),
])
def test_the_switches_variables_are_taken_out_too(monkeypatch, name, flag, field):
    """Inherited, they would bring up a hub an agent starts with this one's
    settings: the tailnet trusted, or external access on with no password."""
    monkeypatch.setenv(name, "on")
    assert getattr(parse_args([]), field) is True
    assert name not in os.environ
    monkeypatch.setenv(name, "on")
    assert getattr(parse_args(flag), field) is False, "the flag did not win"
    assert name not in os.environ


@pytest.mark.parametrize("handoff", [_detached, _restarted], ids=["detach", "restart"])
def test_switches_given_in_the_environment_reach_the_next_hub(monkeypatch, tmp_path, handoff):
    f = str(_pw_file(tmp_path, PW))
    child_argv, child_env = handoff(monkeypatch, ["server.py"], {
        "ORCH2_EXTERNAL_ACCESS": "on", "ORCH2_TRUST_TAILSCALE": "1",
        "ORCH2_EXTERNAL_PASSWORD_FILE": f})
    policy = _as_the_new_hub(monkeypatch, child_argv, child_env)
    assert (policy.enabled, policy.password, policy.trust_tailscale) == (True, PW, True)


# ---------------------------------------------------------------------------
# What is not a password file, and who learns of it
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes here")
def test_a_pipe_is_not_read(tmp_path):
    """Opened, a pipe with no writer would hang the start for good."""
    fifo = tmp_path / "pw.fifo"
    os.mkfifo(fifo)
    p = _policy(["--external-password-file", str(fifo)])
    assert p.enabled is False and "is not a regular file" in p.warn


@pytest.mark.parametrize("mode", [0o100620, 0o100602, 0o100666])
def test_a_file_others_can_change_is_cautioned_about(mode):
    """Whoever can write it can give the next restart a password they know."""
    assert "read or changed by other users" in server._password_file_caution("/p", mode)


def test_status_says_how_to_give_a_password(monkeypatch, tmp_path):
    _built(monkeypatch, ["--external-access", "on"])
    line = commands._external_access_summary()
    assert "no password is set" in line and "--external-password-file" in line


def test_a_detached_launch_says_in_its_terminal_why_outside_clients_will_be_refused(tmp_path):
    missing = str(tmp_path / "missing.txt")
    notes = server._external_auth_notes(parse_args(
        ["--external-access", "on", "--external-password-file", missing]))
    assert len(notes) == 1 and notes[0].startswith("SECURITY: ")
    assert missing in notes[0] and "could not be read" in notes[0]
    assert server._external_auth_notes(parse_args([])) == []
    good = _pw_file(tmp_path, PW)
    if os.name == "posix":
        good.chmod(0o600)
    notes = server._external_auth_notes(parse_args(
        ["--external-access", "on", "--external-password-file", str(good)]))
    assert len(notes) == 1 and "unencrypted" in notes[0], notes
    assert not any(PW in n for n in notes)


def _restart_with(monkeypatch, tmp_path, file_now, access="on"):
    """api_restart's answer, and whether it started a replacement, for a hub
    with external access *access* and the password in a file that by now
    holds *file_now* (None: deleted)."""
    import subprocess

    from state import State
    f = _pw_file(tmp_path, PW)
    argv = ["server.py", "--external-access", access, "--external-password-file", str(f)]
    cfg = parse_args(argv[1:])
    monkeypatch.setattr(server, "_external_auth", server._resolve_external_auth(cfg))
    if file_now is None:
        f.unlink()
    else:
        f.write_text(file_now, encoding="utf-8")
    started = []

    def fake_popen(args, **kw):
        started.append(args)
        raise OSError("not started: a test")

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(server, "_listening", (ListeningSocket(),))
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(server, "config", cfg)
    st = State()
    st.session_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(server, "state", st)
    monkeypatch.setattr(server, "_picker_mode", False)
    import asyncio
    return asyncio.run(server.api_restart()), bool(started)


@pytest.mark.parametrize("file_now", [None, "", PW + "\n" + OTHER],
                         ids=["deleted", "emptied", "two-lines"])
def test_a_restart_that_would_lock_outside_clients_out_is_refused(monkeypatch, tmp_path, file_now):
    """The replacement reads the file afresh; one that gives no password now
    would refuse every outside connection, the phone that asked included."""
    answer, started = _restart_with(monkeypatch, tmp_path, file_now)
    assert not started
    assert answer["ok"] is False and answer["error"].startswith("Not restarted")
    assert PW not in answer["error"] and OTHER not in answer["error"]


def test_a_restart_with_the_file_still_good_goes_ahead(monkeypatch, tmp_path):
    _, started = _restart_with(monkeypatch, tmp_path, OTHER)
    assert started


def test_a_hub_letting_no_one_in_from_outside_restarts_whatever_its_file_says(
        monkeypatch, tmp_path):
    """It has no outside clients to lose."""
    _, started = _restart_with(monkeypatch, tmp_path, None, access="off")
    assert started


def test_quotes_around_the_variables_path_are_dropped(monkeypatch, tmp_path):
    """cmd's ``set VAR="C:/..."`` keeps them."""
    f = str(_pw_file(tmp_path, PW))
    for quoted in (f'"{f}"', f"'{f}'"):
        assert _source(monkeypatch, tmp_path, [], {
            "ORCH2_EXTERNAL_PASSWORD_FILE": quoted}) == (None, f)


@pytest.mark.parametrize("content,why", [
    ("p\x00w\x00d\x00", "NUL characters (UTF-16 saved without a BOM?)"),
    # cmd /u's echo: UTF-16 without its BOM, and a newline after it.
    ("p\x00w\x00\r\x00\n\x00", "NUL characters (UTF-16 saved without a BOM?)"),
    ("made\x1bup", "control characters"),
    ("made\tup", "control characters"),
    ("made\x7fup", "control characters"),
    ("made\x9bup", "control characters"),
], ids=["nuls", "nuls-newline", "escape", "tab", "del", "c1"])
def test_a_password_no_browser_can_send_is_refused(tmp_path, content, why):
    p = _policy(["--external-password-file", str(_pw_file(tmp_path, content))])
    assert p.enabled is False and why in p.warn, p.warn


def test_a_switch_that_is_not_true_is_off(tmp_path):
    """Only True turns them on: a truthy non-bool, the string "off" say, must
    not."""
    import dataclasses
    cfg = dataclasses.replace(parse_args([]), external_access="off",
                              trust_tailscale="off", external_password=PW)
    p = server._resolve_external_auth(cfg)
    assert (p.enabled, p.password, p.trust_tailscale) == (False, None, False)
    env = {}
    server._hand_access_over(env, cfg)
    assert env["ORCH2_EXTERNAL_ACCESS"] == env["ORCH2_TRUST_TAILSCALE"] == "off"


def test_a_password_variable_of_quotes_alone_is_unset(monkeypatch, tmp_path):
    """cmd's ``set VAR=""`` leaves the quotes: no password, and no conflict
    with the file variable."""
    f = str(_pw_file(tmp_path, PW))
    assert _source(monkeypatch, tmp_path, [], {
        "ORCH2_EXTERNAL_PASSWORD": '""', "ORCH2_EXTERNAL_PASSWORD_FILE": f}) == (None, f)
    assert _source(monkeypatch, tmp_path, [], {"ORCH2_EXTERNAL_PASSWORD": "''"}) == (None, None)


@pytest.mark.parametrize("handoff", [_detached, _restarted], ids=["detach", "restart"])
def test_the_next_hub_is_told_the_variables_disagreed(monkeypatch, tmp_path, handoff):
    """Not given either, and not left to say only that none is set."""
    child_argv, child_env = handoff(monkeypatch, AROUND[0] + AROUND[1], {
        "ORCH2_EXTERNAL_PASSWORD": PW,
        "ORCH2_EXTERNAL_PASSWORD_FILE": str(_pw_file(tmp_path, OTHER))})
    assert PW not in child_env.values()
    policy = _as_the_new_hub(monkeypatch, child_argv, child_env)
    assert policy.password is None
    assert "ORCH2_EXTERNAL_PASSWORD and ORCH2_EXTERNAL_PASSWORD_FILE" in policy.warn
    assert "ORCH2_EXTERNAL_PASSWORD_PROBLEM" not in os.environ, "left for its children"
