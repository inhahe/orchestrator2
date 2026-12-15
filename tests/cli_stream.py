"""The CLI's messages, built as the SDK hands them to the bridge, for tests
that put measured sequences through the dispatcher's own routing (``_route``).

Shared by ``test_cli_turns.py`` and ``test_background_agent_stream.py``, so
that a change to how the SDK builds a message is made once.
"""

from __future__ import annotations

import asyncio

from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
from claude_agent_sdk.types import SystemMessage, TaskNotificationMessage

SID = "sid-1"


def cli(word: str) -> SystemMessage:
    """The CLI's word on its state: "running", "idle", "requires_action"."""
    return SystemMessage(subtype="session_state_changed",
                         data={"type": "system", "subtype": "session_state_changed",
                               "state": word})


def init() -> SystemMessage:
    """What opens every turn of the CLI's."""
    return SystemMessage(subtype="init", data={"session_id": SID})


def updated(task_id: str, status: str = "completed") -> SystemMessage:
    """A background task's ``task_updated``, *status* its patch's."""
    return SystemMessage(subtype="task_updated",
                         data={"task_id": task_id, "patch": {"status": status}})


def notified(task_id: str, status: str = "completed",
             summary: str = "done") -> TaskNotificationMessage:
    """A background task's ``task_notification``."""
    return TaskNotificationMessage(
        subtype="task_notification", data={}, task_id=task_id,
        status=status, output_file="", summary=summary, uuid="u",
        session_id=SID)


def output(text: str = "The build passed.") -> AssistantMessage:
    """The session's model saying *text*."""
    return AssistantMessage(content=[TextBlock(text=text)], model="m")


def result(origin=None, subtype: str = "success", reason=None) -> ResultMessage:
    """A turn's result: *origin* says whose turn it was (None for ours), and
    *reason* is its ``terminal_reason``."""
    r = ResultMessage(subtype=subtype, duration_ms=1, duration_api_ms=1,
                      is_error=False, num_turns=1, session_id=SID,
                      origin=origin)
    if reason:
        r.terminal_reason = reason
    return r


async def send(br, *msgs, gap: float = 0.005) -> None:
    """Route *msgs* through bridge *br*'s dispatcher, *gap* seconds apart."""
    for m in msgs:
        await br._route(m)
        await asyncio.sleep(gap)
