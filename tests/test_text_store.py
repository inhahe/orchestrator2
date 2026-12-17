"""Texts the hub keeps on disk and gives a tab on asking (text_store.py).

Until 2026-12-16 the hub kept in memory what at most 16 background agents
said -- each agent's newest 200 texts within 64 KB, each cut at 16,000
characters -- and sent all of it to every tab that attached; past 16 agents a
row "kept until dismissed" was dismissed by the hub.  Now it keeps in memory
only what each row draws, and every text whole on disk, which a row's list
reads a page at a time when it is opened (``POST /api/text/page``), and one
text whole on asking (``/api/text/whole``).

And which of an agent's texts have been on screen (``POST /api/bg/seen``),
kept for the session: a dismissal that would throw away texts never seen is
refused unless the user confirmed it, and the hub says how many, to ask with.
"""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                          # noqa: E402
import session                                         # noqa: E402
import text_store                                      # noqa: E402
from config import parse_args                          # noqa: E402
from session_runtime import SessionRuntime             # noqa: E402
from state import State, init_state_from_config, state_to_panels_dict  # noqa: E402
from tool_manager import (                             # noqa: E402
    complete_bg_task, keep_agent_text, mark_agent_seen, register_bg_task,
    unseen_in_rows,
)

AGENT = text_store.AGENT_TEXTS
TU = "toolu_agent"


def _store(tmp_path) -> text_store.TextStore:
    return text_store.TextStore(tmp_path / "s")


def _fill(store, n=40, key=TU, size=lambda i: 10 + i % 7):
    for i in range(1, n + 1):
        store.append_now(AGENT, key, {"n": i, "k": i, "text": f"{i}:" + "é" * size(i),
                                      "tools": i % 3})


# --- the store ----------------------------------------------------------------------

def test_pages_read_back_cover_every_text_once_in_order(tmp_path, monkeypatch):
    monkeypatch.setattr(text_store, "_CHUNK", 7)     # lines across chunk ends
    store = _store(tmp_path)
    _fill(store)
    got, before, cursor, pages = [], None, None, 0
    while True:
        page = store.page_now(AGENT, TU, before, cursor, budget=60)
        pages += 1
        got = page["items"] + got
        if not page["more"]:
            break
        before, cursor = page["items"][0]["n"], page["cursor"]

    assert [i["n"] for i in got] == list(range(1, 41))
    assert pages > 5 and all(i["cut"] == 0 for i in got)
    assert got[4] == {"n": 5, "k": 5, "text": "5:" + "é" * 15, "tools": 2, "cut": 0}


def test_the_newest_page_is_the_newest_texts(tmp_path):
    store = _store(tmp_path)
    _fill(store)
    page = store.page_now(AGENT, TU, None, None, budget=60)

    assert page["items"][-1]["n"] == 40 and page["more"]
    assert sum(len(i["text"]) for i in page["items"]) <= 60


def test_a_page_is_read_from_its_cursor_not_from_the_end(tmp_path, monkeypatch):
    """A page costs what it holds, not what was said after it."""
    store = _store(tmp_path)
    _fill(store, n=200)
    first = store.page_now(AGENT, TU, None, None, budget=60)
    reads = []
    real = text_store._lines_before

    def counting(f, end):
        for line in real(f, end):
            reads.append(line)
            yield line

    monkeypatch.setattr(text_store, "_lines_before", counting)
    second = store.page_now(AGENT, TU, first["items"][0]["n"], first["cursor"], budget=60)

    assert second["items"][-1]["n"] == first["items"][0]["n"] - 1
    assert len(reads) <= len(second["items"]) + 1


def test_a_cursor_not_at_a_lines_start_is_not_used(tmp_path):
    store = _store(tmp_path)
    _fill(store, n=10)
    page = store.page_now(AGENT, TU, 4, 5, budget=10**6)

    assert [i["n"] for i in page["items"]] == [1, 2, 3]


def test_an_append_cut_short_is_passed_over(tmp_path):
    store = _store(tmp_path)
    _fill(store, n=3)
    with open(store.path(AGENT, TU), "ab") as f:
        f.write(b'{"n": 4, "te')

    page = store.page_now(AGENT, TU, None, None)
    assert [i["n"] for i in page["items"]] == [1, 2, 3]


def test_a_text_longer_than_a_page_comes_cut_and_whole_on_asking(tmp_path):
    store = _store(tmp_path)
    store.append_now(AGENT, TU, {"n": 7, "k": 1, "text": "a" * 100, "tools": 0})

    page = store.page_now(AGENT, TU, None, None, budget=30)
    assert page["items"] == [{"n": 7, "k": 1, "text": "a" * 30, "tools": 0, "cut": 70}]
    assert not page["more"]
    assert store.whole_now(AGENT, TU, 7) == "a" * 100
    assert store.whole_now(AGENT, TU, 8) is None
    assert store.whole_now(AGENT, "never", 7) is None


def test_whole_finds_a_text_far_back(tmp_path):
    store = _store(tmp_path)
    _fill(store, n=100)
    assert store.whole_now(AGENT, TU, 3) == "3:" + "é" * 13


def test_dropping(tmp_path):
    store = _store(tmp_path)
    _fill(store, n=2)
    _fill(store, n=2, key="other")
    store.append_now("tool", "tu9", {"n": 1, "text": "output"})

    store.drop_now(AGENT, TU)
    assert store.page_now(AGENT, TU, None, None)["items"] == []
    assert len(store.page_now(AGENT, "other", None, None)["items"]) == 2
    store.drop_kind_now(AGENT)
    assert store.page_now(AGENT, "other", None, None)["items"] == []
    assert store.page_now("tool", "tu9", None, None)["items"][0]["text"] == "output"
    store.drop_all_now()
    assert not store.directory.exists()


def test_a_key_names_no_path_outside_its_directory(tmp_path):
    store = _store(tmp_path)
    assert store.path(AGENT, "../../etc").parent == store.directory / AGENT


def test_what_is_asked_is_done_in_order(tmp_path):
    """A dismissal after the appends before it, and an agent heard from
    again after that: only the new text is kept."""
    st = State()
    text_store.append(st, AGENT, TU, {"n": 1, "text": "old"})
    text_store.drop(st, AGENT, TU)
    text_store.append(st, AGENT, TU, {"n": 2, "text": "new"})
    text_store.flush()

    assert [i["text"] for i in st.text_store.page_now(AGENT, TU, None, None)["items"]] == ["new"]


def test_a_states_store_is_in_the_hubs_state_directory_named_for_its_pid():
    st = State()
    store = text_store.for_state(st)

    assert store.directory.parent == session._orch2_state_dir() / "texts"
    assert store.directory.name.startswith(f"{os.getpid()}-")
    assert text_store.for_state(st) is store
    assert text_store.for_state(State()) is not store


def test_the_hubs_start_deletes_the_stores_of_hubs_gone(tmp_path):
    """Named for the pid and the start time of the hub that made them: one
    whose process has gone, or whose pid another process has now, is gone;
    a running hub's, this one's among them, stays -- the start runs while
    sessions may be writing already (review)."""
    import psutil
    root = text_store.root()
    parent = os.getppid()
    alive = f"{parent}-{int(psutil.Process(parent).create_time())}-x"
    mine = text_store.for_state(State()).directory.name
    for name in ("999999999-123-gone", f"{os.getpid()}-1-before", alive, mine,
                 "not-a-hub"):
        (root / name / AGENT).mkdir(parents=True)

    assert text_store.clean_stale() == 2

    assert {p.name for p in root.iterdir()} == {"not-a-hub", alive, mine}


def test_the_hub_cleans_them_when_it_starts(monkeypatch):
    """Driven through the hub's own startup, with what else it starts made
    inert: the cleaning is only any use if a start runs it."""
    import proc_guard
    root = text_store.root()
    (root / "999999999-123-gone" / AGENT).mkdir(parents=True)
    mine = text_store.for_state(State()).directory
    (mine / AGENT).mkdir(parents=True)

    async def inert(*_a, **_k):
        pass
    for name in ("_status_ticker", "_resurrect_scheduled_wakeups", "_restore_limit_resumes",
                 "_finish_interrupted_deletions", "_model_cache_loop",
                 "_deferred_bridge_startup", "_broadcast_shutdown"):
        monkeypatch.setattr(server, name, inert)
    monkeypatch.setattr(server, "_recent_disk_sessions", lambda: [])
    monkeypatch.setattr(server, "_attach_queue_persistence", lambda *a, **k: None)
    monkeypatch.setattr(server, "_launch_settings_to_state", lambda *a, **k: None)
    monkeypatch.setattr(server, "_seed_primary_session", lambda c: (c, None, None))
    monkeypatch.setattr(proc_guard, "install_process_reaper", lambda: None)
    for name in ("config", "state", "theme", "bridge", "_default_runtime", "_ticker_task",
                 "_model_task", "_picker_mode", "_pending_resume_id"):
        monkeypatch.setattr(server, name, getattr(server, name, None))
    monkeypatch.setattr(server, "config", parse_args([]))
    monkeypatch.setattr(server, "bridge", None)
    monkeypatch.setattr(server, "runtimes", {})

    async def go():
        async with server.lifespan(server.app):
            cleaning = [t for t in asyncio.all_tasks() if t.get_name() == "text-store-clean"]
            assert cleaning, "the start cleans nothing"
            await asyncio.gather(*cleaning)
    asyncio.run(asyncio.wait_for(go(), 10))

    assert not (root / "999999999-123-gone").exists()
    assert mine.exists()


def test_a_closed_store_makes_nothing_again(tmp_path):
    """Review: a runtime torn down drops its store first, then waits for its
    bridge to stop, which may still take an agent's text: written, it made
    the directory again, which nothing would ever delete."""
    st = State()
    text_store.append(st, AGENT, TU, {"n": 1, "text": "one"})
    text_store.drop_all(st)
    text_store.append(st, AGENT, TU, {"n": 2, "text": "two, while stopping"})
    text_store.flush()

    assert not st.text_store.directory.exists()


def test_a_line_whose_number_is_not_first_is_still_read(tmp_path):
    store = _store(tmp_path)
    store.path(AGENT, TU).parent.mkdir(parents=True)
    store.path(AGENT, TU).write_bytes(b'{"text": "odd", "n": 3}' + bytes([10]))

    assert store.page_now(AGENT, TU, None, None)["items"][0]["text"] == "odd"
    assert store.whole_now(AGENT, TU, 3) == "odd"


def test_a_long_text_far_back_is_found(tmp_path, monkeypatch):
    monkeypatch.setattr(text_store, "_CHUNK", 64)
    store = _store(tmp_path)
    store.append_now(AGENT, TU, {"n": 1, "text": "x" * 5000})
    _fill(store, n=30, key=TU, size=lambda i: 3)          # n 1..30 again: newer
    store.append_now(AGENT, TU, {"n": 31, "text": "y" * 3000})

    assert store.whole_now(AGENT, TU, 31) == "y" * 3000
    page = store.page_now(AGENT, TU, None, None, budget=10**6)
    assert len(page["items"]) == 32 and page["items"][0]["text"] == "x" * 5000


# --- the routes ---------------------------------------------------------------------

def _hub(monkeypatch):
    st = init_state_from_config(parse_args([]))
    sent = []

    class _Br:
        async def _broadcast_panels(self):
            sent.append("panels")

        async def dismiss_bg_rows(self, rows):
            sent.append(("dismissed", list(rows)))
            return len(rows)

    br = _Br()
    br.state = st
    monkeypatch.setattr(server, "_resolve_queue_rt", lambda body: (None, st, br))
    return st, sent


def test_a_page_of_an_agents_texts(monkeypatch):
    st, _ = _hub(monkeypatch)
    for i in range(3):
        keep_agent_text(st, TU, f"text {i}")
    text_store.flush()

    got = asyncio.run(server.api_text_page({"kind": AGENT, "key": TU, "rid": "s1"}))
    assert got["ok"] and got["count"] == 3 and not got["more"]
    assert [(i["k"], i["text"]) for i in got["items"]] == [
        (1, "text 0"), (2, "text 1"), (3, "text 2")]

    earlier = asyncio.run(server.api_text_page({
        "kind": AGENT, "key": TU, "before": got["items"][1]["n"]}))
    assert [i["text"] for i in earlier["items"]] == ["text 0"]
    # From the cursor a page gave: what is before its oldest.
    none = asyncio.run(server.api_text_page({
        "kind": AGENT, "key": TU, "before": got["items"][0]["n"],
        "cursor": got["cursor"]}))
    assert none["items"] == [] and not none["more"]


def test_one_text_whole(monkeypatch):
    st, _ = _hub(monkeypatch)
    said = keep_agent_text(st, TU, "y" * 5000)
    text_store.flush()

    got = asyncio.run(server.api_text_whole({"kind": AGENT, "key": TU, "n": said["n"]}))
    assert got == {"ok": True, "n": said["n"], "text": "y" * 5000}
    assert not asyncio.run(server.api_text_whole({"kind": AGENT, "key": TU, "n": 999}))["ok"]
    assert not asyncio.run(server.api_text_whole({"kind": AGENT, "key": TU, "n": "1"}))["ok"]


@pytest.mark.parametrize("body", [
    {"kind": "tool", "key": TU},                 # a kind nobody keeps
    {"kind": AGENT, "key": "toolu_never"},       # not this session's
    {"kind": AGENT},
    {"key": TU},
    {"kind": AGENT, "key": ""},
])
def test_what_is_not_the_sessions_to_give_is_refused(monkeypatch, body):
    st, _ = _hub(monkeypatch)
    keep_agent_text(st, TU, "mine")

    assert asyncio.run(server.api_text_page(body))["ok"] is False
    assert asyncio.run(server.api_text_whole({**body, "n": 1}))["ok"] is False


def test_a_dismissed_agents_texts_are_not_given(monkeypatch):
    from tool_manager import forget_agent_texts
    st, _ = _hub(monkeypatch)
    keep_agent_text(st, TU, "mine")
    forget_agent_texts(st, TU)

    assert asyncio.run(server.api_text_page({"kind": AGENT, "key": TU}))["error"] == "not kept"


def test_the_hub_says_it_gives_them():
    assert {"agent-texts", "seen"} <= set(server.HUB_HEARS)


# --- what has been on screen ----------------------------------------------------------

def test_seen_texts_are_kept_as_few_ranges():
    st = State()
    for i in range(10):
        keep_agent_text(st, TU, f"t{i}")

    assert mark_agent_seen(st, TU, [[10, 10]])          # the row's line: its latest
    assert mark_agent_seen(st, TU, [[3, 5], [6, 6]])
    assert not mark_agent_seen(st, TU, [[4, 4]]), "seen again is no news"
    assert st.bg_agent_texts[TU]["seen"] == [[3, 6], [10, 10]]


def test_seeing_the_latest_does_not_see_the_ones_before_it():
    st = State()
    for i in range(5):
        keep_agent_text(st, TU, f"t{i}")
    mark_agent_seen(st, TU, [[5, 5]])

    from state import agent_unseen
    assert agent_unseen(st.bg_agent_texts[TU]) == 4


def test_what_no_text_of_its_is_left_out():
    st = State()
    keep_agent_text(st, TU, "one")

    assert not mark_agent_seen(st, TU, [[0, 0], [2, 9], "x", [1], [True, 1], [1.0, 1]])
    assert mark_agent_seen(st, TU, [[-3, 8]])
    assert st.bg_agent_texts[TU]["seen"] == [[1, 1]]
    assert not mark_agent_seen(st, "toolu_never", [[1, 1]])


def _finished_row(st, task_id="a1", tu=TU, said=3):
    register_bg_task(st, task_id, "local_agent", f"agent {task_id}", tool_use_id=tu)
    st.background_tasks[task_id]["started_at"] -= 120
    for i in range(said):
        keep_agent_text(st, tu, f"{task_id} said {i}")
    complete_bg_task(st, task_id, "completed")
    return st.completed_panel_bg[task_id]["seq"]


def test_a_row_says_how_many_of_its_agents_texts_are_unseen():
    st = State()
    _finished_row(st)
    mark_agent_seen(st, TU, [[3, 3]])

    row = state_to_panels_dict(st)["completed_bg"][0]
    assert row["unseen"] == 2


def test_a_tab_tells_the_hub_what_it_saw(monkeypatch):
    st, sent = _hub(monkeypatch)
    _finished_row(st)

    got = asyncio.run(server.api_bg_seen({"seen": {TU: [[1, 2]], "toolu_never": [[1, 1]],
                                                   7: [[1, 1]], "bad": "x"}}))
    assert got == {"ok": True, "unseen": {TU: 1}}
    assert state_to_panels_dict(st)["completed_bg"][0]["unseen"] == 1
    # The other tabs hear it with the ticker's next panels: a report a
    # scroll, broadcast, would send the panels as often (review).
    assert sent == []
    assert not asyncio.run(server.api_bg_seen({"seen": [[1, 2]]}))["ok"]


def test_unseen_in_the_rows_a_dismissal_names():
    st = State()
    s1 = _finished_row(st, "a1", "tu1", said=3)
    s2 = _finished_row(st, "a2", "tu2", said=2)
    _finished_row(st, "a3", "tu3", said=1)
    mark_agent_seen(st, "tu3", [[1, 1]])

    assert unseen_in_rows(st, [("a1", s1), ("a2", s2), ("a3", None)]) == (5, 2)
    assert unseen_in_rows(st, [("a1", s1 + 99)]) == (0, 0), "another ending"
    assert unseen_in_rows(st, [("nothing", None)]) == (0, 0)


def test_a_dismissal_that_would_lose_unseen_texts_is_refused_unless_confirmed(monkeypatch):
    st, sent = _hub(monkeypatch)
    seq = _finished_row(st)

    got = asyncio.run(server.api_bg_dismiss({"task_id": "a1", "seq": seq, "confirmed": False}))
    assert got == {"ok": False, "error": "unseen", "unseen": 3, "agents": 1}
    assert not [s for s in sent if s != "panels"]

    assert asyncio.run(server.api_bg_dismiss(
        {"task_id": "a1", "seq": seq, "confirmed": True}))["ok"]


def test_one_whose_texts_were_all_seen_goes_at_once(monkeypatch):
    st, sent = _hub(monkeypatch)
    seq = _finished_row(st)
    mark_agent_seen(st, TU, [[1, 3]])

    assert asyncio.run(server.api_bg_dismiss({"task_id": "a1", "seq": seq,
                                              "confirmed": False}))["ok"]


def test_a_page_from_before_this_dismisses_as_it_always_did(monkeypatch):
    """It sends no `confirmed`, and cannot ask."""
    st, sent = _hub(monkeypatch)
    seq = _finished_row(st)

    assert asyncio.run(server.api_bg_dismiss({"task_id": "a1", "seq": seq}))["ok"]


def test_dismissing_all_is_refused_with_what_would_be_lost(monkeypatch):
    st, sent = _hub(monkeypatch)
    s1 = _finished_row(st, "a1", "tu1", said=3)
    s2 = _finished_row(st, "a2", "tu2", said=4)
    register_bg_task(st, "b1", "local_bash", "build")
    complete_bg_task(st, "b1", "completed")
    rows = [{"task_id": "a1", "seq": s1}, {"task_id": "a2", "seq": s2},
            {"task_id": "b1", "seq": st.completed_panel_bg["b1"]["seq"]}]

    got = asyncio.run(server.api_bg_dismiss_finished({"rows": rows, "confirmed": False}))
    assert got == {"ok": False, "error": "unseen", "unseen": 7, "agents": 2}
    assert not [s for s in sent if s != "panels"]
    got = asyncio.run(server.api_bg_dismiss_finished({"rows": rows, "confirmed": True}))
    assert got["ok"] and got["dismissed"] == 3


# --- what it was kept for goes with it -----------------------------------------------

def test_a_runtime_torn_down_takes_its_texts_with_it(monkeypatch):
    st = State()
    keep_agent_text(st, TU, "said")
    rt = SessionRuntime(config=parse_args([]), state=st, rid="R7")

    class _Br:
        on_session_id = None

        async def stop(self, **_kw):
            pass

    async def nothing(*_a, **_k):
        pass

    rt.bridge = _Br()
    monkeypatch.setattr(server, "runtimes", {"R7": rt})
    monkeypatch.setattr(server, "_push_session_list", nothing)
    asyncio.run(server._teardown_runtime(rt, force=True))
    text_store.flush()

    assert not st.text_store.directory.exists()


def test_the_hubs_own_tab_moving_to_another_session_drops_the_last_ones(monkeypatch, tmp_path):
    from test_compact_at_per_session import _switch
    old = []
    real = text_store.drop_all
    monkeypatch.setattr(text_store, "drop_all", lambda st: (old.append(st), real(st)))

    _cfg, st = _switch(monkeypatch, tmp_path, resume="sid-b")

    assert old and old[0] is not st
