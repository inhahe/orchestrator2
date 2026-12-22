"""A model the session's account cannot use is let go of, and the turn run
again on the account's default.

``/move`` takes a session's model along (test_session_settings.py), and the
account it moves into may not offer it -- a plan without it.  What the CLI does
with such a model, measured against the bundled 2.1.321 on 2026-12-16 with a
model id no account has: it starts as asked (``init`` names the model), and the
first turn's request is refused, HTTP 404.  The CLI ends the turn with a
message of its own -- ``model="<synthetic>"``, ``error="model_not_found"``,
"There's an issue with the selected model (<id>). It may not exist or you may
not have access to it." -- and a result with ``is_error`` and
``api_error_status`` 404, and does not retry.  Every turn after it is refused
the same way; nothing wedges, but nothing gets done either.

So the session lets go of the model: it goes on on its account's default,
which the CLI picks for the account and the account can use, tells the tab
which model was refused, and reconnects as a recovery
(``CLAUDE_CODE_RESUME_INTERRUPTED_TURN=1``), which runs the refused turn again
-- the CLI skips its own error message when it looks for a cut-off turn
(conversationRecovery.ts), and measured, a session resumed so on another model
answered the refused prompt.

Offline: a real ``SDKBridge``; messages go through the dispatcher's own
routing (``_route``), and the reconnect records what it asked ``connect()``
for and the options it would start the CLI with.
"""

from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from claude_agent_sdk import AssistantMessage, TextBlock, ToolUseBlock  # noqa: E402

import sdk_bridge                                     # noqa: E402
from cli_stream import cli, init, result as _result, send as _send  # noqa: E402
from config import parse_args                         # noqa: E402
from hubkit import HANG_S                             # noqa: E402
from sdk_bridge import SDKBridge                      # noqa: E402
from state import init_state_from_config              # noqa: E402

SID = "1aa74fb0-ca4e-42cb-80c3-ef7302fee0a4"
FABLE = "claude-fable-5"
ENV_VAR = "CLAUDE_CODE_RESUME_INTERRUPTED_TURN"


def _bridge(*argv: str, model: str | None = FABLE):
    cfg = parse_args(list(argv))
    st = init_state_from_config(cfg)
    st.session_id = SID
    st.model = model
    sent: list[dict] = []

    async def bcast(msg: dict) -> None:
        sent.append(msg)

    br = SDKBridge(config=cfg, state=st, broadcaster=bcast)
    br._set_cli_state("idle")
    br._cli_model = model                 # what its CLI was started with
    connects: list[dict] = []

    async def no_disconnect():
        pass

    async def fake_connect(resume_id=None, *, recovering=False):
        opts = br._make_options(resume_id=resume_id, recovering=recovering)
        connects.append({"recovering": recovering, "model": st.model,
                         "env": opts.env.get(ENV_VAR),
                         "notice": br._unprompted_resume_pending})

    br.disconnect = no_disconnect
    br.connect = fake_connect
    return br, st, sent, connects


def _refused(model: str = FABLE, parent: str | None = None) -> AssistantMessage:
    """The CLI's message for a turn whose model the API refused (measured)."""
    return AssistantMessage(
        content=[TextBlock(text=(
            f"There's an issue with the selected model ({model}). It may not "
            f"exist or you may not have access to it."))],
        model="<synthetic>", parent_tool_use_id=parent, error="model_not_found")


def _reply(model: str = "claude-opus-5-5", parent: str | None = None) -> AssistantMessage:
    return AssistantMessage(content=[TextBlock(text="PONG")], model=model,
                            parent_tool_use_id=parent)


def _events(br) -> list[tuple[str, str]]:
    out = []
    while not br.event_queue.empty():
        out.append(br.event_queue.get_nowait())
    return out


def _warnings(sent) -> list[str]:
    return [m["data"]["message"] for m in sent
            if m.get("type") == "system_msg" and m.get("subtype") == "warning"]


def _apply(br, events):
    async def go():
        for kind, payload in events:
            assert await br._apply_idle_config_command(kind, payload)
    asyncio.run(go())


# --- what is noticed ----------------------------------------------------------

def test_a_refused_turn_asks_the_worker_to_let_go_of_the_model():
    br, st, sent, _ = _bridge()
    asyncio.run(_send(br, _refused(), _result()))

    assert _events(br) == [("model-refused", FABLE)]


def test_so_does_a_turn_the_cli_ran_by_itself():
    """The copy /move makes picks the turn the move cut back up by itself
    (a ghost turn), on the model it carried."""
    br, st, sent, _ = _bridge()
    asyncio.run(_send(br, cli("running"), init(), _refused(), _result(),
                      cli("idle")))

    assert _events(br) == [("model-refused", FABLE)]
    assert not st.busy


def test_it_is_asked_once():
    """Each turn on the model is refused until the worker has let go."""
    br, st, sent, _ = _bridge()
    asyncio.run(_send(br, _refused(), _result(), _refused(), _result()))

    assert _events(br) == [("model-refused", FABLE)]


def _agent_running(br):
    """A foreground agent of the session's, its tool use running: its
    messages go through the session's turn (a background agent's are taken
    out before they are looked at)."""
    br._track_stream(AssistantMessage(content=[ToolUseBlock(
        "toolu_fg", "Agent", {"description": "fg", "prompt": "p"})], model="m"))


def test_an_agents_refusal_is_the_agents():
    """A subagent on a model of its own: the session's model is not at
    fault, and the agent's tool result says what happened."""
    br, st, sent, _ = _bridge()
    _agent_running(br)
    asyncio.run(_send(br, _refused("claude-haiku-9", parent="toolu_fg")))

    assert _events(br) == []


def test_nothing_is_let_go_of_on_the_clis_own_default():
    """There is no model of ours to drop; the CLI's message stands."""
    br, st, sent, _ = _bridge(model=None)
    asyncio.run(_send(br, _refused("claude-opus-5-5"), _result()))

    assert _events(br) == []


def test_another_error_is_not_a_refused_model():
    br, st, sent, _ = _bridge()
    other = _refused()
    other.error = "rate_limit"
    asyncio.run(_send(br, other, _result()))

    assert _events(br) == []


# --- letting go ---------------------------------------------------------------

def test_the_session_goes_on_on_the_accounts_default():
    br, st, sent, connects = _bridge()
    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))

    assert st.model is None
    assert connects and connects[-1]["model"] is None


def test_the_refused_turn_is_run_again():
    """A recovery: the CLI runs the turn the API refused, on the new model.
    Not announced as a turn cut off when the session was closed: the
    warning says it."""
    br, st, sent, connects = _bridge()
    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))

    assert connects[-1]["recovering"] is True and connects[-1]["env"] == "1"
    assert connects[-1]["notice"] is False
    assert br._rerun_refused_turn is False, "the next reconnect would run it again"


def test_the_tab_is_told_which_model_and_what_now():
    br, st, sent, _ = _bridge()
    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))

    said = _warnings(sent)
    assert len(said) == 1 and FABLE in said[0]
    assert "default model" in said[0] and "/model" in said[0]


def test_a_model_chosen_since_is_kept():
    """A /model typed before the worker got to it: that is the user's."""
    br, st, sent, connects = _bridge()
    asyncio.run(_send(br, _refused(), _result()))
    events = _events(br)
    st.model = "claude-opus-5-5"

    _apply(br, events)

    assert st.model == "claude-opus-5-5"
    assert not connects and not _warnings(sent)


def test_a_model_chosen_before_the_refusal_comes_is_kept():
    """Review: /model typed while the CLI still runs the refused model
    (its reconnect waiting) -- the refusal is of the CLI's model, not the
    one chosen, which must not be the one let go of."""
    br, st, sent, connects = _bridge()
    st.model = "claude-sonnet-5"              # /model, not yet reconnected
    asyncio.run(_send(br, _refused(), _result()))
    events = _events(br)
    assert events == [("model-refused", FABLE)]
    _apply(br, events)

    assert st.model == "claude-sonnet-5"
    assert not any(FABLE in w or "sonnet" in w for w in _warnings(sent))


def test_clear_forgets_a_turn_waiting_to_run_again(monkeypatch):
    """Review: the refused turn is the conversation /clear wipes; a later
    reconnect (an /effort) must not run a turn again."""
    br, st, sent, connects = _bridge()
    monkeypatch.setattr(br, "_active_bg_tasks", lambda: ["t1"])
    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))                   # deferred, behind the task
    assert br._rerun_refused_turn is True
    asyncio.run(br._clear_context())

    assert br._rerun_refused_turn is False and br._refused_model is None


def test_once_let_go_of_the_clis_default_is_not_ours_to_drop():
    """The reconnect starts the CLI on no model of ours: a refusal then is
    of the account's default, with nothing to let go of."""
    br, st, sent, connects = _bridge()
    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))
    asyncio.run(_send(br, _refused("claude-opus-5-5"), _result()))

    assert _events(br) == []


def test_refused_again_after_a_new_pin_it_is_let_go_of_again():
    br, st, sent, _ = _bridge()
    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))
    _apply(br, [("model", FABLE)])            # /model claude-fable-5 again
    asyncio.run(_send(br, _refused(), _result()))

    assert _events(br) == [("model-refused", FABLE)]


def _end_a_turn_with(br, connects, events):
    """Run the end of a turn of ours (_between_turns) with *events* waiting,
    as typed during the turn, until it reconnects or parks."""
    for ev in events:
        br.event_queue.put_nowait(ev)

    async def go():
        task = asyncio.create_task(br._between_turns("", False))
        for _ in range(50):
            await asyncio.sleep(0.01)
            if connects:
                break
        br.event_queue.put_nowait(("quit", ""))
        await asyncio.wait_for(task, HANG_S)

    asyncio.run(go())


def test_through_a_turn_of_ours_too():
    """The refusal of a prompt the session sent is handled where its turn
    ends (_between_turns), as /model is."""
    br, st, sent, connects = _bridge()
    asyncio.run(_send(br, _refused(), _result()))
    _end_a_turn_with(br, connects, _events(br))

    assert st.model is None
    assert connects and connects[-1]["recovering"] is True
    assert len(_warnings(sent)) == 1


def test_with_background_tasks_running_it_waits_for_them(monkeypatch):
    """Like /model: a reconnect would orphan them.  The turn is run again
    when they are done."""
    br, st, sent, connects = _bridge()
    monkeypatch.setattr(br, "_active_bg_tasks", lambda: ["t1"])
    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))

    assert st.model is None and not connects
    monkeypatch.setattr(br, "_active_bg_tasks", lambda: [])
    asyncio.run(br._flush_deferred_reconnect())
    assert connects and connects[-1]["recovering"] is True


# --- /model auto, and the model that answered -----------------------------------

def test_model_auto_unpins():
    """"auto" is no model, as for /effort -- sent to the CLI as a model id it
    would be refused."""
    br, st, sent, connects = _bridge()
    _apply(br, [("model", "auto")])

    assert st.model is None and connects[-1]["model"] is None


def test_model_auto_typed_during_a_turn_unpins_too():
    br, st, sent, connects = _bridge()
    _end_a_turn_with(br, connects, [("model", "auto")])

    assert st.model is None and connects and connects[-1]["model"] is None


def test_the_model_that_answered_is_noted():
    br, st, sent, _ = _bridge(model=None)
    asyncio.run(_send(br, _reply("claude-opus-5-5"), _result()))
    assert st.active_model == "claude-opus-5-5"

    asyncio.run(_send(br, _reply("claude-sonnet-5"), _result()))
    assert st.active_model == "claude-sonnet-5", "the latest, not the first"


def test_not_the_clis_own_nor_an_agents():
    br, st, sent, _ = _bridge(model=None)
    asyncio.run(_send(br, _reply("claude-opus-5-5"), _result()))
    asyncio.run(_send(br, _refused("x"), _result()))
    _agent_running(br)
    asyncio.run(_send(br, _reply("claude-haiku-4-5", parent="toolu_fg")))

    assert st.active_model == "claude-opus-5-5"


def test_letting_go_forgets_which_model_answered():
    """Until the default answers, the status bar does not name the model
    that was refused."""
    br, st, sent, _ = _bridge()
    st.active_model = FABLE
    asyncio.run(_send(br, _refused(), _result()))
    _apply(br, _events(br))

    assert st.active_model is None


def test_the_constant_is_what_the_cli_sends():
    assert sdk_bridge.SDKBridge._MODEL_REFUSED == "model_not_found"
