"""A scheduled loop survives the hub being restarted; closing a session ends it.

Found 2026-09-27 while answering "if i restart the server ... how will i /move
it again?": every ``SDKBridge.stop()`` erased the session's wakeup record, and
the hub's own ways of going down -- the lobby's Shut down and ⟳ Restart, the
no-tabs auto-shutdown, Ctrl+C -- all stop their sessions that way.  So the
record ``wakeup_store`` keeps precisely so a loop outlives a restart was gone
before the restart finished, and ``_resurrect_scheduled_wakeups`` only ever
had anything to restore after a crash.

Now ``stop(hub_exiting=True)`` leaves it, and only the four whole-hub exits
pass that.  And the restore no longer skips a session that is already open --
which is always the primary, since a restart relaunches it with ``--resume``
-- so the primary's loop comes back too.

These run the real bridge and the real ``api_shutdown`` / ``close_runtime``.
"""

from __future__ import annotations

import ast
import asyncio
from types import SimpleNamespace
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                            # noqa: E402
import wakeup_store                                      # noqa: E402
from config import parse_args                            # noqa: E402
from session_runtime import SessionRuntime               # noqa: E402
from state import init_state_from_config                 # noqa: E402

SERVER_PY = Path(__file__).resolve().parent.parent / "server.py"


@pytest.fixture
def hub(monkeypatch, tmp_path):
    """Sessions with real bridges, each with a loop armed, registered with the
    hub -- and a way to make more."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(server, "runtimes", {})
    monkeypatch.setattr(server, "_default_runtime", None)

    async def nothing(*a, **k):
        pass

    monkeypatch.setattr(server, "_broadcast_shutdown", nothing)
    monkeypatch.setattr(server, "_push_session_list", nothing)
    exits = []
    monkeypatch.setattr(os, "_exit", lambda code: exits.append(code))
    # api_shutdown marks the hub exiting, which refuses every restart after:
    # for this test's hub alone, not every later test's.
    monkeypatch.setattr(server, "_exiting", False)

    def session(sid, prompt="Resume work now", due_in=900.0):
        from sdk_bridge import SDKBridge
        cwd = tmp_path / f"work-{sid[:4]}"
        cwd.mkdir(exist_ok=True)
        cfg = parse_args(["--cwd", str(cwd)])
        st = init_state_from_config(cfg)
        st.session_id = sid
        rt = SessionRuntime(config=cfg, state=st, rid=f"rt-{sid[:4]}")

        async def bc(m):
            pass

        rt.bridge = SDKBridge(config=cfg, state=st, broadcaster=bc)
        rt.bridge._arm_wakeup(due_in, prompt)
        server.runtimes[rt.rid] = rt
        return rt

    return {"session": session, "exits": exits}


def _record(rt):
    return wakeup_store.load_wakeup(rt.config.cwd, rt.state.session_id)


A = "aaaaaaaa-0000-0000-0000-000000000001"
B = "bbbbbbbb-0000-0000-0000-000000000002"


# --------------------------------------------------------------------------
# The bridge
# --------------------------------------------------------------------------

def test_a_hub_exit_leaves_the_loop_for_the_next_start(hub):
    async def go():
        rt = hub["session"](A)
        await rt.bridge.stop(hub_exiting=True)
        return rt

    rt = asyncio.run(go())

    rec = _record(rt)
    assert rec is not None, "a hub exit erased the loop it exists to outlive"
    assert rec["prompt"] == "Resume work now"


def test_closing_a_session_still_ends_its_loop_for_good(hub):
    """Otherwise the next hub start would bring back a session the user shut."""
    async def go():
        rt = hub["session"](A)
        await rt.bridge.stop()
        return rt

    assert _record(asyncio.run(go())) is None


# --------------------------------------------------------------------------
# The hub
# --------------------------------------------------------------------------

def test_shutting_the_hub_down_keeps_every_sessions_loop(hub):
    """The lobby's Shut down -- and --detach taking over the port -- stop every
    session cleanly, which is exactly what used to erase them all."""
    async def go():
        a, b = hub["session"](A, "tick a"), hub["session"](B, "tick b")
        await server.api_shutdown()
        return a, b

    a, b = asyncio.run(go())

    assert _record(a)["prompt"] == "tick a"
    assert _record(b)["prompt"] == "tick b"


def test_the_lobby_close_still_ends_the_loop(hub):
    async def go():
        rt = hub["session"](A)
        await server.close_runtime(rt.rid)
        return rt

    assert _record(asyncio.run(go())) is None


def test_a_restart_brings_the_loop_back(hub, monkeypatch):
    """The whole story: shut down, come back up, and the loop is re-armed --
    due when it was, not restarted from zero."""
    async def down():
        hub["session"](A, "tick a", due_in=600)
        await server.api_shutdown()

    asyncio.run(down())

    # A fresh process: nothing running, and a reopen for the restore to use.
    monkeypatch.setattr(server, "runtimes", {})
    armed = []

    class _Br:
        def _arm_wakeup(self, delay, prompt):
            armed.append((delay, prompt))

    class _Rt:
        rid = "reopened"
        bridge = _Br()

        async def broadcast(self, m):
            pass

    async def fake_create(**kw):
        return _Rt()

    monkeypatch.setattr(server, "_create_runtime", fake_create)

    async def up():
        await server._resurrect_scheduled_wakeups()
        await asyncio.sleep(0.05)

    asyncio.run(up())

    [(delay, prompt)] = armed
    assert prompt == "tick a"
    assert 550 < delay <= 600


# --------------------------------------------------------------------------
# Which stops are which
# --------------------------------------------------------------------------

#: The four ways the whole hub goes down, each through the one stop of every
#: session's bridge as the hub exits (STOP_FOR_EXIT), whose stops keep the
#: loop; every other bridge stop is a session closing and must not.  A
#: restart's old hub leaves once its replacement serves
#: (_leave_for_the_replacement); Ctrl+C is the lifespan's.
HUB_EXITS = {"lifespan", "api_shutdown", "_leave_for_the_replacement",
             "_shutdown_after_grace"}
STOP_FOR_EXIT = "_stop_sessions_for_exit"


def _bridge_stops():
    """(enclosing function, passes hub_exiting=True) for every bridge stop."""
    tree = ast.parse(SERVER_PY.read_text(encoding="utf-8"))
    found = []

    def is_bridge(node):
        return (isinstance(node, ast.Name) and node.id == "bridge") or \
               (isinstance(node, ast.Attribute) and node.attr == "bridge")

    def walk(node, fn):
        for child in ast.iter_child_nodes(node):
            name = fn
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = child.name
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) \
                    and child.func.attr == "stop" and is_bridge(child.func.value):
                keeps = any(k.arg == "hub_exiting"
                            and isinstance(k.value, ast.Constant)
                            and k.value.value is True for k in child.keywords)
                found.append((fn, keeps))
            walk(child, name)

    walk(tree, None)
    return found


def _calls(name):
    """{function: line of its first call of *name*} in server.py."""
    tree = ast.parse(SERVER_PY.read_text(encoding="utf-8"))
    found = {}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                        and node.func.id == name:
                    found.setdefault(fn.name, node.lineno)
    return found


def test_every_hub_exit_keeps_loops_and_nothing_else_does():
    """Pins the split in both directions.  A hub exit that erases loops is the
    bug; a session close that keeps one brings back a session the user shut,
    running a turn nobody asked for.  And every hub exit stops every
    session's bridge: Ctrl+C's stopped the primary session's alone, every
    other session's last saves never asked for (Opus review of
    ``e2e3bbc..5c68577``)."""
    stops = _bridge_stops()

    assert STOP_FOR_EXIT in {fn for fn, _ in stops}, \
        "the hub's exit no longer stops its bridges where this test looks"
    wrong = [(fn, keeps) for fn, keeps in stops if keeps != (fn == STOP_FOR_EXIT)]
    assert not wrong, wrong
    assert HUB_EXITS <= set(_calls(STOP_FOR_EXIT)), HUB_EXITS - set(_calls(STOP_FOR_EXIT))


def test_the_hubs_exit_stops_every_sessions_bridge_keeping_its_loop(monkeypatch, caplog):
    """One whose stop fails costs only itself, and is said in the log; the
    files settle after."""
    stopped, order = [], []

    class Bridge:
        def __init__(self, name, fails=False):
            self.name, self.fails = name, fails

        async def stop(self, **kw):
            stopped.append((self.name, kw))
            if self.fails:
                raise RuntimeError("made up")

    async def settle():
        order.append("settled")

    rts = {rid: SimpleNamespace(rid=rid, bridge=Bridge(rid, fails=rid == "s2"))
           for rid in ("s1", "s2", "s3")}
    rts["s4"] = SimpleNamespace(rid="s4", bridge=None)      # not started
    monkeypatch.setattr(server, "runtimes", rts)
    monkeypatch.setattr(server, "_settle_files", settle)
    asyncio.run(server._stop_sessions_for_exit())
    assert stopped == [(rid, {"hub_exiting": True}) for rid in ("s1", "s2", "s3")]
    assert order == ["settled"]
    assert [(r.levelname, r.getMessage()) for r in caplog.records
            if "could not stop" in r.getMessage()] == [
        ("ERROR", "could not stop s2's bridge as the hub exits")]


def test_the_hubs_exit_stops_its_sessions_bridges_all_at_once(monkeypatch, caplog):
    """Each stop reaps a CLI, which can take seconds, and a restart's old
    hub is ended at its exit deadline: one after another, a hub of many
    sessions outran it, its later sessions never stopped nor their files
    settled (Opus review of ``5c68577..d27429f``).  Here the first stop
    ends only once the last has begun, which one after another it never
    does; the files settle once every stop has ended."""
    begun, order = set(), []

    class Bridge:
        def __init__(self, name):
            self.name = name

        async def stop(self, **kw):
            begun.add(self.name)
            if self.name == "s1":
                for _ in range(100):
                    if "s3" in begun:
                        break
                    await asyncio.sleep(0.01)
                else:
                    raise TimeoutError("s3's stop never began while s1's ran")
            order.append(self.name)

    async def settle():
        order.append("settled")

    monkeypatch.setattr(server, "runtimes", {rid: SimpleNamespace(rid=rid, bridge=Bridge(rid))
                                             for rid in ("s1", "s2", "s3")})
    monkeypatch.setattr(server, "_settle_files", settle)
    asyncio.run(server._stop_sessions_for_exit())
    assert not [r for r in caplog.records if "could not stop" in r.getMessage()]
    assert set(order[:3]) == {"s1", "s2", "s3"} and order[3:] == ["settled"]


# --------------------------------------------------------------------------
# A loop ended just before the hub exits stays ended
# --------------------------------------------------------------------------

def test_every_hub_exit_lets_its_files_settle_once_its_bridges_have_stopped():
    """A record's clear is made off the event loop (file_replace's lanes),
    and so are the writes a bridge's stop asks for: the hub's exit waits for
    them (_settle_files) after stopping its bridges -- os._exit, or the end
    of the process, ends the lanes where they are."""
    settles = _calls("_settle_files")
    assert STOP_FOR_EXIT in settles
    tree = ast.parse(SERVER_PY.read_text(encoding="utf-8"))
    fn = next(f for f in ast.walk(tree)
              if isinstance(f, ast.AsyncFunctionDef) and f.name == STOP_FOR_EXIT)
    last_stop = max(node.lineno for node in ast.walk(fn)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "stop")
    assert settles[STOP_FOR_EXIT] > last_stop


@pytest.mark.parametrize("exit_by", ["api_shutdown", "_shutdown_after_grace"])
def test_a_loop_ended_just_before_the_hub_exits_is_not_brought_back(hub, monkeypatch,
                                                                   exit_by):
    """Its record's clear is made off the loop -- here slowly, as through a
    virus scanner's hold -- and the hub exits only once it has been: ended
    there, the lane would leave the record, and the next start run the loop
    again."""
    import time

    import file_replace
    real_make = file_replace._make

    def slowly(op):
        time.sleep(0.3)
        return real_make(op)

    monkeypatch.setattr(file_replace, "_make", slowly)
    monkeypatch.setattr(server, "_ws_clients", set())
    monkeypatch.setattr(server, "_SHUTDOWN_GRACE_SECONDS", 0)
    at_exit = []

    async def go():
        rt = hub["session"](A)
        path = wakeup_store._store.path_for(rt.config.cwd, A)
        assert file_replace.drain(10) and path.exists()     # armed
        monkeypatch.setattr(os, "_exit", lambda code: at_exit.append(path.exists()))
        rt.bridge._cancel_wakeup()                          # ended
        await getattr(server, exit_by)()
        at_exit.append(path.exists())

    asyncio.run(go())
    assert at_exit and not any(at_exit)
