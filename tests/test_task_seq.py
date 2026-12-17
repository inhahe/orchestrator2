"""A tool call's or background task's number is not the stream's.

Every broadcast of a session is numbered in its stream (``seq``, set by
``SessionRuntime._record``), which a tab resumes from and drops a message it
has had by.  ``tool_use``, ``tool_result``, ``bg_started`` and ``bg_complete``
carried the tool call's or the task's own number under the same name, and the
stream's number went over it: nothing could read it.  Found 2026-12-16 with the
tab crash.  A message of theirs that reached a tab without being numbered
(the hub-wide ``broadcast``, a bridge's fallback when the hub has no primary
session) would have had its task's number taken for a place in the stream --
dropped as had, or moving the place a resume starts from.  They are
``tool_seq`` and ``task_seq`` now.

The background panel's rows, which a dismissal names by task and ``seq``,
come in the panels snapshot, inside the message, where ``_record`` does not
reach, and are not numbered at all (``session_runtime.NOT_REPLAYED``): the
dismissals were not affected (test_bg_dismiss_finished.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cli_stream import send as _send                   # noqa: E402
from config import parse_args                          # noqa: E402
from sdk_bridge import SDKBridge                       # noqa: E402
from session_runtime import SessionRuntime             # noqa: E402
from state import init_state_from_config               # noqa: E402
from test_bg_agent_texts import _launch, _launched, _started  # noqa: E402
from tool_manager import format_tool_result_msg, format_tool_use_msg  # noqa: E402


def _kept(rt: SessionRuntime) -> list[dict]:
    """What the runtime's stream holds, as every tab is sent it."""
    return [json.loads(out.text) for _seq, out in rt._replay]


def test_a_tool_calls_number_survives_the_streams():
    cfg = parse_args([])
    rt = SessionRuntime(config=cfg, state=init_state_from_config(cfg), rid="s9")

    async def go():
        await rt.broadcast({"type": "assistant_text", "content": "a"})
        await rt.broadcast(format_tool_use_msg(rt.state, "Bash", {"command": "ls"}, "tu1", 7))
        await rt.broadcast(format_tool_result_msg(rt.state, "tu1", 7, "Bash", "x", False))

    asyncio.run(go())
    use, result = _kept(rt)[1:]
    assert (use["seq"], use["tool_seq"]) == (2, 7)
    assert (result["seq"], result["tool_seq"]) == (3, 7)


def test_a_tasks_number_survives_the_streams():
    cfg = parse_args([])
    st = init_state_from_config(cfg)
    rt = SessionRuntime(config=cfg, state=st, rid="s9")
    br = SDKBridge(config=cfg, state=st, broadcaster=rt.broadcast)
    rt.bridge = br
    br._set_cli_state("idle")

    asyncio.run(_send(br, _launch(), _started(), _launched()))
    number = st.background_tasks["a1"]["seq"]
    asyncio.run(br._announce_bg_completion(
        task_id="a1", status="completed", summary=None, output_file=None,
        source="task_notification"))

    kept = {m["type"]: m for m in _kept(rt)}
    assert kept["bg_started"]["task_seq"] == number
    assert kept["bg_complete"]["task_seq"] == number
    assert kept["bg_complete"]["seq"] > kept["bg_started"]["seq"] > 0
