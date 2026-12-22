"""Suite-wide guards.

**No test touches the real agent registry.**  ``agent_comms.db_path()`` (the
agent-comms package's) is machine-wide and shared by every hub and session on
the machine, and a bridge reaches it from ``connect()`` (the remembered
session name) and from ``register_agent``.  Tests that only meant to exercise
a connect were creating tables in it -- found 2026-09-22 -- and two identities
registered by one process seven seconds apart, never heard from again, are
what made every session opened in this directory refuse an identity.  Tests
that want a registry get their own via ``AGENT_COMMS_DB``; this makes that the
default rather than something each file has to remember.

**No test inherits a name, a teller or a compaction from the developer's
shell** (``ORCH2_AGENT_NAME``, ``AGENT_COMMS_NAME``, ``AGENT_COMMS_TOLD_BY``,
``CLAUDE_CODE_SESSION_NAME``, ``config.CLI_COMPACTION_VARS``): ``parse_args``
consumes the first, a hub's start sets the third and removes the second, and a
session running this suite from its Bash tool carries the rest.  Each is
registered with ``monkeypatch``, so whatever a test's ``main()`` does to it is
undone.

**No test inherits another's account.**  ``account.adopt_from_environment``
makes the process's account module state and takes ``CLAUDE_CONFIG_DIR`` out
of the environment; each test starts un-adopted, with the variable as the
suite found it, so the environment is the account, as for a tool.

**No test writes the hub's files into a real account.**  That account is
whichever one the shell running the suite is on, wherever it lives (any
account dir outside pytest's temporary directory), and a test whose bridge is
told a session id saved that session's cost under its ``orchestrator2``
folder, where the hub would read it back as a real session's -- and a
wakeup filed there would be armed by the real hub, as a session waiting on a
usage limit would be reopened by it.  Nor does the status ticker's peer mirror
copy the machine's live sessions into one.  A test that names an account of
its own (a ``tmp_path``) still gets that one.

**No test reads or writes the user's indexes** (``_indexes_of_its_own``):
the title index, the rename pins and the integrity index
(``~/.orchestrator2_*.json``), which every hub of the user's shares.  A test
that renames a session, lists one or checks one gets a folder of its own
for them, read afresh: a pin written into the real file for a transcript in
pytest's temporary directory would be kept there long after it is gone.
Between tests and after the last, they are the suite's own
(``_no_index_of_the_users``): a thread a test started may write them after
it ends.

**No test shows the user a window** -- a launch's error dialog, a message
box, a browser tab (``_no_window_shown``) -- however the suite is run: a
mutation sweep's mutant sends launches down paths no test meant, and the
dialog there waits on the desktop of whoever is at the machine.

**No test leaves a file's lane working** (``_file_lanes_settled``): what a
test asked on an event loop of ``file_replace.write_whole`` or ``remove`` is
made before the next test starts, and a removal that failed for good is not
taken for removed by the next.
"""

from __future__ import annotations

import itertools
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_comms  # noqa: E402
from agent_comms.cli import NAME_ENV as AGENT_NAME_ENV  # noqa: E402
import account  # noqa: E402
import file_replace  # noqa: E402
import session  # noqa: E402
from config import CLI_COMPACTION_VARS  # noqa: E402
import limit_resume  # noqa: E402
import wakeup_store  # noqa: E402


@pytest.fixture(autouse=True)
def _private_agent_registry(monkeypatch, tmp_path_factory):
    monkeypatch.setenv(
        agent_comms.DB_ENV,
        str(tmp_path_factory.mktemp("agent-registry") / "agents.db"))
    monkeypatch.delenv("ORCH2_AGENT_NAME", raising=False)
    monkeypatch.delenv(AGENT_NAME_ENV, raising=False)
    monkeypatch.delenv(agent_comms.TOLD_BY_ENV, raising=False)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_NAME", raising=False)
    for var in CLI_COMPACTION_VARS:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def _no_external_access_settings(monkeypatch):
    """Who may reach the hub from outside, as the developer's own hub is set
    up, is no test's: parse_args takes the password's variables out of the
    environment, so the first test to parse would read the real password
    file, and the rest would find nothing."""
    for var in ("ORCH2_EXTERNAL_ACCESS", "ORCH2_EXTERNAL_PASSWORD",
                "ORCH2_EXTERNAL_PASSWORD_FILE", "ORCH2_EXTERNAL_PASSWORD_PROBLEM",
                "ORCH2_TRUST_TAILSCALE", "ORCH2_LAN_TRUST", "ORCH2_LAN_TRUST_PROBLEM",
                "FORWARDED_ALLOW_IPS"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def _no_hub_built_before(monkeypatch):
    """What build_app keeps and hands commands.py -- the policy, the
    middleware, /sign-out-all's hook -- is the test's that built it: left
    for the next, a test would sign out, or report on, another test's hub."""
    import commands
    monkeypatch.setattr(commands, "hub_external_access", None)
    monkeypatch.setattr(commands, "sign_everyone_out", None)
    server = sys.modules.get("server")
    if server is not None:
        monkeypatch.setattr(server, "_external_auth", None)
        monkeypatch.setattr(server, "_auth_middleware", None)


@pytest.fixture(autouse=True)
def _no_real_launch_record(monkeypatch, tmp_path_factory):
    """No test writes the record a real failed launch leaves beside
    server.py (server.LAUNCH_ERROR_LOG), nor does any process a test
    starts, which the variable naming it reaches: a restart's replacement
    that cannot go on writes it before it tells its old hub, made up or
    not.  Each test's goes to a file of its own."""
    log = tmp_path_factory.mktemp("launch-record") / "launch-error.log"
    monkeypatch.setenv("ORCH2_LAUNCH_ERROR_LOG", str(log))
    server = sys.modules.get("server")
    if server is not None:
        monkeypatch.setattr(server, "LAUNCH_ERROR_LOG", log)


@pytest.fixture(autouse=True)
def _no_restart_notice(monkeypatch):
    """The notice every lobby is told of the hub's last restart
    (server._restart_notice), which a restart a test calls off leaves: none
    before each test, so that no test's session lists carry another's; nor
    any hint of it told to the tabs (server._restart_hint_told), so that
    every test's tabs are told its own."""
    server = sys.modules.get("server")
    if server is not None:
        monkeypatch.setattr(server, "_restart_notice", None)
        monkeypatch.setattr(server, "_restart_hint_told", None)


#: What a test would have shown the user, had _no_window_shown not stopped
#: it: (what, its arguments).  Its own test asserts on it.
WINDOWS_REFUSED: list[tuple[str, tuple]] = []


@pytest.fixture(autouse=True)
def _no_window_shown(monkeypatch):
    """**No test shows the user a window** -- a message box or a browser
    tab -- whoever runs the suite and however: from a terminal, under
    tools/lowprio.py, as a mutation sweep's run, where a launch that fails
    shows a dialog (server._report_launch_failure, _tell_launch) that
    nothing would close, and a mutant sends launches down paths no test
    meant.  ORCH2_NO_DIALOG says so to the hub's code
    (server._show_error_dialog and _open_in_browser show nothing under it),
    and to every process a test starts; and should a test take it away, or
    code not ask it, the message boxes beneath the dialog and webbrowser's
    opens fail the test, recorded in WINDOWS_REFUSED.  A test of the dialog
    path stands in a _show_error_dialog of its own, which it then asserts
    on."""
    monkeypatch.setenv("ORCH2_NO_DIALOG", "1")

    def refused(what):
        def show(*args, **_kwargs):
            WINDOWS_REFUSED.append((what, args))
            pytest.fail(f"a test would have shown the user {what}: {args!r}")
        return show

    import webbrowser
    for name in ("open", "open_new", "open_new_tab"):
        monkeypatch.setattr(webbrowser, name, refused("a browser tab"))
    if sys.platform == "win32":
        import ctypes
        for name in ("MessageBoxW", "MessageBoxA", "MessageBoxTimeoutW"):
            monkeypatch.setattr(ctypes.windll.user32, name, refused("a message box"))
    before = len(WINDOWS_REFUSED)
    yield
    # One refused in a thread of the test's fails nothing there.
    assert len(WINDOWS_REFUSED) == before, \
        f"a test would have shown the user {WINDOWS_REFUSED[before:]!r}"


@pytest.fixture(autouse=True)
def _no_real_hub(monkeypatch):
    """No test reaches a hub on this machine -- the developer's own, on
    8420, among them -- unless it stands one in: the hub's requests to a
    hub (_probe_hub, _launch_into_hub, _probe_hub_running,
    _detached_child_serving) all go on a server._local_connection, which
    here refuses.  Test modules are imported at collection, so server is
    loaded by now if any test uses it."""
    server = sys.modules.get("server")
    if server is None:
        return
    import urllib.error

    def no_hub(port, timeout=None):
        raise urllib.error.URLError("the suite reaches no hub on this machine")

    monkeypatch.setattr(server, "_local_connection", no_hub)


@pytest.fixture(autouse=True)
def _no_bind_of_the_default_port(monkeypatch):
    """No test binds the default port -- the developer's own hub's, 8420 --
    on IPv4 or ``[::1]``, not even to see whether it is free: a launch binds
    its port before it looks for a hub there (server.main), and one a test
    let do so would take the port from that hub's next start, or, with the
    hub up, be refused and go down the busy port's path unseen.  A test of a
    launch on that port stands in a bind of its own; the rest are given a
    port of the system's."""
    server = sys.modules.get("server")
    if server is None:
        return
    from config import DEFAULT_PORT
    real_bind, real_six = server._bind_port, server._bind_loopback_v6

    def refused(port):
        if port == DEFAULT_PORT:
            pytest.fail(f"a test bound port {port}, the developer's own hub's")

    def bind(host, port, *args, **kwargs):
        refused(port)
        return real_bind(host, port, *args, **kwargs)

    def six(port, *args, **kwargs):
        refused(port)
        return real_six(port, *args, **kwargs)

    monkeypatch.setattr(server, "_bind_port", bind)
    monkeypatch.setattr(server, "_bind_loopback_v6", six)


_SUITE_ACCOUNT = os.environ.get("CLAUDE_CONFIG_DIR")


@pytest.fixture(autouse=True)
def _unadopted_account(monkeypatch):
    monkeypatch.setattr(account, "_adopted", False)
    monkeypatch.setattr(account, "_hub", None)
    # Registered with monkeypatch either way, so it is put back after a test
    # whose main() popped it.
    if _SUITE_ACCOUNT is None:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", "placeholder")
        monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    else:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", _SUITE_ACCOUNT)


def _is_real_account(path: Path, suite_temp: Path) -> bool:
    """Whether account dir *path* is one no test made: anywhere outside
    *suite_temp*, pytest's own temporary directory, where every ``tmp_path``
    is.  ``~/.claude*`` is not the only such place: an account can be named
    anywhere (``--config-dir``), and the shell running the suite may be on
    one of those."""
    try:
        path = path.resolve()
    except OSError:
        path = path.absolute()
    return not path.is_relative_to(suite_temp)


@pytest.fixture(autouse=True)
def _no_hub_state_in_a_real_account(monkeypatch, tmp_path_factory):
    suite_temp = tmp_path_factory.getbasetemp().resolve()
    spare: list[Path] = []

    def spare_dir() -> Path:
        if not spare:
            spare.append(tmp_path_factory.mktemp("hub-state"))
        return spare[0]

    # Queues, background tasks, costs and compaction.
    real_state = session._orch2_state_dir

    def state_dir(config_dir: str | None = None) -> Path:
        d = real_state(config_dir)
        return spare_dir() if _is_real_account(d.parent, suite_temp) else d

    monkeypatch.setattr(session, "_orch2_state_dir", state_dir)
    # A pin file one test could not read is not left unread for the next.
    monkeypatch.setattr(session, "_rename_pins_failed_at", None)

    # Wakeups, which a real hub would arm again at its start.
    real_wakeups = wakeup_store._state_dir

    def wakeups_dir() -> Path:
        d = real_wakeups()
        return (spare_dir() / "wakeups"
                if _is_real_account(d.parent.parent, suite_temp) else d)

    monkeypatch.setattr(wakeup_store, "_state_dir", wakeups_dir)

    # Sessions waiting on a usage limit, which a real hub would reopen.
    real_limits = limit_resume._state_dir

    def limits_dir() -> Path:
        d = real_limits()
        return (spare_dir() / "limit-resumes"
                if _is_real_account(d.parent.parent, suite_temp) else d)

    monkeypatch.setattr(limit_resume, "_state_dir", limits_dir)

    # Live sessions' registry entries, which the status ticker copies into
    # every account (agent-comms' mirror).  A copy is removed only by the
    # registry that recorded it, and a test's registry is its own, so a copy
    # a test made in a real account would outlive its session there.
    real_mirror = agent_comms.mirror_peer_registries

    def mirror(dirs=None):
        dirs = agent_comms.config_dirs() if dirs is None else list(dirs)
        return real_mirror([d for d in dirs
                            if not _is_real_account(Path(d), suite_temp)])

    monkeypatch.setattr(agent_comms, "mirror_peer_registries", mirror)


#: Numbers the folders of ``_indexes_of_its_own``, one per test.
_index_folders = itertools.count()


@pytest.fixture(scope="session", autouse=True)
def _no_index_of_the_users(tmp_path_factory):
    """The suite's own indexes, for what runs between tests and after them:
    a test's are put back as the test ends, and a thread it started may
    still be working -- the lifespan's warm scan of the disk sessions,
    which flushes the title index.  Never put back: the user's files are
    never this process's."""
    folder = tmp_path_factory.mktemp("indexes-of-the-suite")
    session._TITLE_INDEX_PATH = folder / "title_index.json"
    session._RENAME_PIN_PATH = folder / "renames.json"
    session._INTEGRITY_INDEX_PATH = folder / "integrity_index.json"


@pytest.fixture(autouse=True)
def _indexes_of_its_own(monkeypatch, tmp_path_factory):
    folder = tmp_path_factory.getbasetemp() / "indexes" / str(next(_index_folders))
    monkeypatch.setattr(session, "_TITLE_INDEX_PATH", folder / "title_index.json")
    monkeypatch.setattr(session, "_RENAME_PIN_PATH", folder / "renames.json")
    monkeypatch.setattr(session, "_INTEGRITY_INDEX_PATH", folder / "integrity_index.json")
    monkeypatch.setattr(session, "_title_index", None)
    monkeypatch.setattr(session, "_title_index_dirty", set())
    monkeypatch.setattr(session, "_rename_pins", None)
    monkeypatch.setattr(session, "_pruned_at", {})


@pytest.fixture
def hub_answers(monkeypatch):
    """Make a launch's POST to a running hub get *answer*: call the fixture
    with the JSON object the hub would send back.  The hub proves it holds
    the local token, as one does (hubkit.stand_in_hub)."""
    import json

    import hubkit

    def answer_with(answer: dict) -> None:
        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, *_):
                return json.dumps(answer).encode("utf-8")

            def close(self):
                pass

        hubkit.stand_in_hub(monkeypatch, lambda req, timeout=None: _Resp())

    return answer_with


@pytest.fixture
def hub():
    """A hub with one session, its default (``hubkit.one_session_hub``).
    Some test files define a ``hub`` of their own, which takes precedence."""
    import hubkit
    with hubkit.one_session_hub() as rt:
        yield rt


@pytest.fixture(autouse=True)
def _file_lanes_settled():
    """What the test asked of file_replace's lanes is made before the next
    starts -- not tried again, as ``file_replace.drain`` tries a removal that
    failed for good: the test's own fakes may still refuse it -- and the
    files whose removal failed are forgotten."""
    yield
    lanes = file_replace._lanes
    with lanes._settled:
        settled = lanes._settled.wait_for(lambda: not lanes._lanes, 30)
        lanes._unremoved.clear()
    assert settled, "a file's lane was still working 30 s after the test"
