"""Where the hub's external password comes from, and where it must not go.

Found 2026-12-17: the password came only from ``--external-password`` or
``ORCH2_EXTERNAL_PASSWORD``.  On the command line any process on the machine
can read it (``Win32_Process``, ``ps``), and a ``--detach`` launch and every
in-place restart passed it on to the next hub's command line.

**A file.**  ``--external-password-file`` / ``ORCH2_EXTERNAL_PASSWORD_FILE``
name a file holding it, read once at startup.  Precedence: the flag, then the
file flag (both at once is an error), then the variable, then the file
variable.  A file that cannot be read, is empty or is not one line of text is
no password: external access is refused, and the warning says why.  It never
fails open.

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
from config import parse_args                        # noqa: E402
from tests.test_external_auth import _drive, _inner_app  # noqa: E402

PW = "made-up-pw-7Q"
OTHER = "another-made-up-pw"
VARS = ("ORCH2_EXTERNAL_PASSWORD", "ORCH2_EXTERNAL_PASSWORD_FILE",
        "ORCH2_EXTERNAL_ACCESS")


@pytest.fixture(autouse=True)
def _no_ambient_env(monkeypatch):
    """The host running the tests may itself have these set."""
    for name in VARS:
        monkeypatch.delenv(name, raising=False)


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


def test_the_variable_wins_over_the_file_variable(monkeypatch, tmp_path):
    assert _source(monkeypatch, tmp_path, [], {
        "ORCH2_EXTERNAL_PASSWORD": PW,
        "ORCH2_EXTERNAL_PASSWORD_FILE": str(tmp_path / "pw.txt")}) == (PW, None)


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
    (lambda d: d, "could not be read"),                       # a directory
    (lambda d: _pw_file(d, b""), "is empty"),
    (lambda d: _pw_file(d, " \r\n\t\n"), "is empty"),
    (lambda d: _pw_file(d, PW + "\n" + OTHER + "\n"), "more than one line"),
    (lambda d: _pw_file(d, b"\xff\x00\xfe made-up"), "is not UTF-8 text"),
], ids=["missing", "directory", "empty", "blank", "two-lines", "not-text"])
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
    assert p == (False, None, None, None)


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
    monkeypatch.setattr(commands, "hub_external_auth", None)
    monkeypatch.setattr(server, "config", parse_args(list(argv)))
    server.build_app()
    return commands.hub_external_auth


def test_status_reports_the_policy_the_hub_started_with(monkeypatch, tmp_path):
    f = _pw_file(tmp_path, PW)
    policy = _built(monkeypatch, ["--external-access", "on",
                                  "--external-password-file", str(f)])
    assert policy.password == PW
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
    monkeypatch.setattr(commands, "hub_external_auth", None)
    assert commands._external_access_summary() == "unknown"


def _startup_log(monkeypatch, caplog, policy, argv=()):
    """What a hub logs at startup of *policy*, at WARNING and above."""
    monkeypatch.setattr(server, "_resolve_external_auth", lambda _cfg: policy)
    monkeypatch.setattr(commands, "hub_external_auth", None)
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
