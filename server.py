"""FastAPI + WebSocket server — entry point for the orchestrator2 web UI.

Binds all backend modules together:
- ``config`` / ``state`` for startup configuration and runtime state
- ``session`` for JSONL history loading
- ``commands`` for slash-command dispatch
- ``sdk_bridge`` for Claude Agent SDK integration
- ``tool_manager`` for structured tool tracking

WebSocket protocol:
  Client → Server:
    {"type": "message", "text": "..."}          user prompt
    {"type": "command", "text": "/help"}         slash command
    {"type": "interrupt"}                        abort current turn
    {"type": "permission_response", "allow": T}  tool-permission answer

  Server → Client:
    assistant_text, tool_use, tool_result, thinking,
    bg_started, bg_complete, turn_start, turn_end,
    system_msg, status_update, panel_update, permission_request,
    bell, clear_screen, command_data, history, completion_list
"""

from __future__ import annotations

import asyncio
import atexit
import base64
import codecs
import hashlib
import hmac
import datetime
import functools
import inspect
import io
import ipaddress
import itertools
import json
import logging
import logging.handlers
import math
import os
import re
import secrets
import socket as _socket
import stat
import sys
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any, Callable, Iterator, NamedTuple, NoReturn

import bg_stall
import limit_resume
import result_images
import text_store
import wakeup_store
import file_replace
from file_replace import open_retrying, replace_retrying, temp_beside
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

import dataclasses
import webbrowser

# NOTE: fastapi / uvicorn / sdk_bridge (which pulls in claude_agent_sdk → mcp,
# ~0.5s on its own) are intentionally NOT imported at module top.  Importing
# them here would make ``import server`` cost ~1.1s — a cost the --detach
# launcher parent pays in full even though it only binds a port, spawns the
# child and opens the browser (it never serves HTTP itself).  They're imported
# lazily instead: fastapi/uvicorn in ``build_app()`` / ``main()`` and
# sdk_bridge in the deferred bridge startup.  This keeps ``import server`` at
# ~0.2s so the browser tab appears fast.
#
# TYPE_CHECKING-only imports so annotations (all strings under
# ``from __future__ import annotations``) still resolve for tooling without
# paying the runtime import cost.
from typing import TYPE_CHECKING
if TYPE_CHECKING:  # pragma: no cover
    from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect  # noqa: F401
    from fastapi.responses import (  # noqa: F401
        FileResponse, HTMLResponse, RedirectResponse, Response,
    )
    from sdk_bridge import SDKBridge  # noqa: F401

from account import (
    account_dir,
    account_key,
    account_label,
    adopt_from_environment,
    child_env,
    default_dir,
    hub_account,
    same_account,
    set_hub_account,
)
from config import (
    ALLOWED_HOSTS_ENV,
    ALLOWED_HOSTS_PROBLEM_ENV,
    EXTERNAL_ACCESS_ENV,
    EXTERNAL_PASSWORD_ENV,
    EXTERNAL_PASSWORD_FILE_ENV,
    EXTERNAL_PASSWORD_PROBLEM_ENV,
    LAN_TRUST_ENV,
    LAN_TRUST_PROBLEM_ENV,
    TRUST_TAILSCALE_ENV,
    WAKEUP_DEFAULT_DELAY,
    WAKEUP_MAX_DELAY,
    WAKEUP_MIN_DELAY,
    Config,
    MODEL_CACHE_TTL,
    SESSION_OPTIONS,
    _PICKER_SENTINEL,
    default_compact_at,
    fetch_available_models,
    model_cache_age,
    parse_args,
)
from state import (
    OWN_KEY_SOURCE,
    OWN_SETTINGS,
    HubPrompt,
    State,
    agent_unseen,
    addressable_name,
    apply_api_key_source,
    billed_to_api_key,
    detect_account_info,
    fmt_reset_time,
    give_setting,
    init_state_from_config,
    is_rate_limited,
    own_settings,
    put_setting,
    reset_rate_limit,
    session_settings,
    set_session_option,
    stops_model,
    state_to_panels_dict,
    state_to_status_dict,
)
from session import (
    discard_session,
    find_most_recent_session_for_cwd,
    forget_moved_hub,
    load_moved_hub,
    save_moved_hub,
    find_session_cwd,
    find_session_dir,
    keep_own_compaction,
    keep_own_settings,
    list_projects,
    list_sessions_for_project,
    load_moved_record,
    load_persisted_queue,
    load_session_compaction,
    load_session_settings,
    local_token_path,
    moved_ids,
    normalize_path_for_compare,
    note_copy,
    project_dir_for_cwd,
    read_human_title,
    read_session_title,
    recorded_cwd,
    render_session_history,
    resolve_session_ref,
    resumable_sessions,
    save_moved_record,
    save_persisted_bg_tasks,
    save_persisted_queue,
    save_session_compaction,
    save_session_cost,
    save_session_settings,
    sessions_anywhere,
    sessions_titled,
    signin_key_path,
    tool_input_text,
    tool_result_image,
    tool_result_text,
    trash_session,
    write_session_title,
)
from commands import (
    classify,
    export_session,
    format_mcp_status,
    get_command_completions,
    run_immediate_command,
)
from tool_manager import (
    agent_texts_snapshot, mark_agent_seen, unseen_in_rows,
)
from theme import (
    Theme,
    load_theme,
    save_theme,
    load_saved_colors,
    save_color,
    remove_saved_color,
    PRESET_THEMES,
)
import auth
import commands
import plan_usage

log = logging.getLogger("orchestrator2")


# A launch's ANTHROPIC_API_KEY is for the session that launch opens, and no
# other, as its agent name is.  Left in the hub's environment, every session's
# CLI would inherit it, and where the SDK runs the CLI, a key outranks a
# subscription login without asking.  So the key moves into that session's
# Config.api_key and out of the environment; a launch that joins a running
# hub hands it over with its request.  The key belongs to the session, not to
# the tab showing it: the hub remembers it by session id, so the session keeps
# it when reopened from the lobby, resumed with /resume, or brought back by ⟳
# Restart, and a tab that switches to another session leaves it behind.  A
# launch is the exception: it says what its session is billed to, so one
# without a key takes the session off the key it had.  Only
# in memory and in a restart's child's environment: never on disk, never on a
# command line, never logged, never sent to a browser.

#: Where ⟳ Restart hands its replacement the sessions' keys (JSON, session id
#: -> key).  The replacement takes it out of its environment at once.
HANDOVER_KEYS_ENV = "ORCH2_SESSION_API_KEYS"

#: Session id -> the API key that session has run with while the hub ran
#: (_remember_session_key).  A live session's key is also in its Config.
_session_api_keys: dict[str, str] = {}


def _take_launch_api_key() -> str | None:
    """This launch's ``ANTHROPIC_API_KEY``, taken out of the environment.

    Out before anything else runs: every CLI this process starts inherits its
    environment, and the key is the launched session's alone.  None if unset
    or blank.
    """
    return (os.environ.pop("ANTHROPIC_API_KEY", None) or "").strip() or None


def _prepare_agent_comms_env() -> None:
    """Make this process's environment, which every CLI it starts inherits,
    say what agent-comms must read there.

    ``AGENT_COMMS_TOLD_BY`` set: the bridge tells its sessions of halts itself,
    at their turn boundaries, so agent-comms' hook leaves them to it -- one
    teller per conversation.  ``AGENT_COMMS_NAME`` removed: it names one
    caller, and inherited it would sign every session's ``python -m
    agent_comms`` halts and messages, as ``ORCH2_AGENT_NAME`` would have named
    every session had parse_args not consumed it.
    """
    import agent_comms
    from agent_comms.cli import NAME_ENV

    os.environ.pop(NAME_ENV, None)
    # With this process's pid: the hook leaves a session to orchestrator2
    # only when this process started its CLI, not every `claude` that
    # inherits the variable from one of them.
    os.environ[agent_comms.TOLD_BY_ENV] = f"orchestrator2:{os.getpid()}"


DETACH_OUTPUT_ENV = "ORCH2_DETACH_OUTPUT"


def _release_detach_output() -> None:
    """Stop writing to the file a ``--detach`` parent captures our output in.

    The parent reads that file only if we die before serving; once the port
    answers it has gone, and the file would otherwise take every console log
    record for the hub's lifetime and outlive it in ``%TEMP%``.  So the
    process's stdout and stderr go to the null device from here on (the
    ``--log-file`` and its excepthook still record everything) and the file is
    deleted.  Does nothing unless a ``--detach`` parent named the file in
    :data:`DETACH_OUTPUT_ENV`.
    """
    path = os.environ.pop(DETACH_OUTPUT_ENV, None)
    if not path:
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError, AttributeError):
            pass
    # On Windows the C runtime's dup2 also repoints the process's std handles,
    # which are what a child started later with inherited stdio (the Claude
    # CLI) is given.
    devnull = os.open(os.devnull, os.O_RDWR)
    try:
        for fd in (1, 2):
            os.dup2(devnull, fd)
    finally:
        os.close(devnull)
    try:
        os.unlink(path)
    except OSError as exc:
        log.warning("could not delete the --detach output file %s: %s", path, exc)


def _detach_child_env(cfg: Config) -> dict[str, str]:
    """The environment for the headless child a ``--detach`` launch hands off to.

    The same launch, finished in another process, so it is given the account
    and the key this one took out of its environment.
    """
    env = child_env(cfg.config_dir)
    if cfg.api_key:
        env["ANTHROPIC_API_KEY"] = cfg.api_key
    _hand_access_over(env, cfg)
    return env


def _hand_access_over(env: dict[str, str], cfg: Config | None) -> None:
    """Give a hub this one starts -- a ``--detach`` launch's headless child,
    a ⟳ Restart's replacement -- in *env*, its environment, what *cfg* says
    of outside clients: external access and Tailscale's trust, on or off,
    which addresses it trusts (``--lan-trust``) and the names it may be
    reached by (``--allowed-host``), as this hub resolved them
    (config._launch_switch, _launch_lan_trust and _launch_allowed_hosts
    consumed their variables), and the external password, and nothing else
    of it.  The environment is
    the only place the password goes: on the new hub's command line any
    process on the machine could read it, so its flags are left off that
    (_without_password_flags).

    The file's path when the password came from a file, so that the new hub
    reads it afresh and a password changed in it takes effect at the next
    restart; else the value as given; neither when none was given, or when
    the two variables disagreed, which it is told instead.  The variable
    that did not win is removed, so that the new hub, reading them
    in its order (config._launch_external_password), takes the one this hub
    did.
    """
    for name, on in ((EXTERNAL_ACCESS_ENV, getattr(cfg, "external_access", False)),
                     (TRUST_TAILSCALE_ENV, getattr(cfg, "trust_tailscale", False))):
        env[name] = "on" if on is True else "off"
    env[LAN_TRUST_ENV] = getattr(cfg, "lan_trust", "on")
    hosts = getattr(cfg, "allowed_hosts", ())
    if hosts:
        env[ALLOWED_HOSTS_ENV] = ",".join(hosts)
    else:
        env.pop(ALLOWED_HOSTS_ENV, None)
    env.pop(ALLOWED_HOSTS_PROBLEM_ENV, None)
    if getattr(cfg, "allowed_hosts_problem", None):
        env[ALLOWED_HOSTS_PROBLEM_ENV] = cfg.allowed_hosts_problem
    env.pop(LAN_TRUST_PROBLEM_ENV, None)
    if getattr(cfg, "lan_trust_problem", None):
        env[LAN_TRUST_PROBLEM_ENV] = cfg.lan_trust_problem
    env.pop(EXTERNAL_PASSWORD_ENV, None)
    env.pop(EXTERNAL_PASSWORD_FILE_ENV, None)
    env.pop(EXTERNAL_PASSWORD_PROBLEM_ENV, None)
    problem = getattr(cfg, "external_password_problem", None)
    if problem:
        env[EXTERNAL_PASSWORD_PROBLEM_ENV] = problem
    path = getattr(cfg, "external_password_file", None)
    value = getattr(cfg, "external_password", None)
    if path:
        env[EXTERNAL_PASSWORD_FILE_ENV] = path
    elif value:
        env[EXTERNAL_PASSWORD_ENV] = value


def _env_api_key_notice(key: str | None) -> str | None:
    """What a launch says about the key in its environment; None without one."""
    if not key:
        return None
    return ("ANTHROPIC_API_KEY is set: only the session this launch opens is "
            "billed per token to that key. Every other session keeps its "
            "account's own login.")


def _take_handed_over_keys() -> dict[str, str]:
    """The keys a restarting hub handed this one, taken out of the environment.

    Out at once, before any CLI could inherit them.  Anything malformed is
    dropped: the sessions fall back to their accounts' logins.
    """
    raw = os.environ.pop(HANDOVER_KEYS_ENV, None)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {sid: key for sid, key in data.items()
            if isinstance(sid, str) and sid and isinstance(key, str) and key}


def _note_session_key(sid: str, cfg: Config) -> None:
    """Remember that session *sid* runs with *cfg*'s key, if it has one.

    From every bridge's ``on_session_id``: called the moment the CLI gives a
    session its id, so an id the runtime later leaves -- closed, ``/clear``,
    ``/resume`` elsewhere -- keeps the key it ran with.
    """
    key = getattr(cfg, "api_key", None)
    if key:
        _session_api_keys[sid] = key


# A session's own settings -- what its launch or its slash commands set on
# it, over the hub's -- live on its State: its compaction (``_compact_at``,
# ``_auto_compact``, over the Config's defaults), which reaches its CLI as
# environment variables (``config.compaction_env``), and its model, effort and
# thinking (``state.own_settings``), which reach it as options.  Both are kept
# by session id (``session.save_session_compaction``, ``save_session_settings``)
# and follow the State: merged with it once per session id, before the CLI
# that resumes the id starts, and rewritten when one is set again.


def own_compaction(st: Any) -> tuple[int | None, bool | None]:
    """(compact_at, auto_compact) set on *st*; None for what was not."""
    return getattr(st, "_compact_at", None), getattr(st, "_auto_compact", None)


def _sync_session_settings(sid: str, cfg: Config, st: Any) -> None:
    """Session *sid* has become, or is about to become, *st*'s: merge what *st*
    has set for itself with what the hub kept for *sid*, the State's winning,
    onto the State and into the records.  Once per id: the bridge reports an
    id on every turn, and asks before each CLI it starts
    (``_await_session_settings``).

    A session reopened without its launch gets back what it had; one given
    settings before it had an id (a new session, a trim's or /clear's new
    transcript, a /move's copy) has them kept under the id it gets.  The
    records are read off the event loop; then, on it, the State takes what
    was kept wherever it has nothing of its own -- what was set meanwhile
    included -- and the records are written from the State where it differs
    from them.  Until then nothing else writes them
    (``state.settings_merged_for``): the State, once merged, holds the whole
    of what they are to say.  On the loop, the task doing it is kept on *st*
    (``_settings_merge``) for whoever must wait for it; with no loop, it is
    done on return."""
    if getattr(st, "_settings_sid", None) == sid:
        return
    st._settings_sid = sid
    config_dir = getattr(cfg, "config_dir", None)

    def read() -> tuple[tuple[int | None, bool | None], dict[str, str]]:
        return (load_session_compaction(sid, config_dir),
                load_session_settings(sid, config_dir))

    def merge(kept: tuple[tuple[int | None, bool | None], dict[str, str]]) -> None:
        # Not the State's session_id: before a CLI starts, that is still the
        # session it is leaving, or none.
        if getattr(st, "_settings_sid", None) != sid:
            return  # left for another session
        kept_c, kept_s = kept
        if kept_c[0] is not None and getattr(st, "_compact_at", None) is None:
            st._compact_at = kept_c[0]
        if kept_c[1] is not None and getattr(st, "_auto_compact", None) is None:
            st._auto_compact = kept_c[1]
        for name, value in kept_s.items():
            if name not in st.given_settings:
                give_setting(st, name, value)
        st._settings_merged = sid
        if own_compaction(st) != kept_c:
            save_session_compaction(sid, *own_compaction(st), config_dir)
        if own_settings(st) != kept_s:
            save_session_settings(sid, own_settings(st), config_dir)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        merge(read())
        return

    async def merge_off_the_loop() -> None:
        try:
            merge(await asyncio.to_thread(read))
        except BaseException as exc:
            # Tried again when the id is next reported: until it is merged,
            # nothing the session sets is kept (state.settings_merged_for).
            if getattr(st, "_settings_sid", None) == sid:
                st._settings_sid = None
            if not isinstance(exc, Exception):
                raise
            log.warning("session %s: its kept settings could not be merged",
                        sid[:8], exc_info=True)

    st._settings_merge = loop.create_task(merge_off_the_loop())


async def _await_session_settings(sid: str, cfg: Config, st: Any) -> None:
    """Every bridge's ``sync_settings``: return once *st* holds what the hub
    kept for session *sid*, which its next CLI is about to resume.  The CLI
    takes its compaction from its environment, and its model, effort and
    thinking from its options, when it starts.  A merge already under way
    for it (the CLI named the session just before) is waited for too.

    Waits without cancelling the merge if the connect is cancelled: the
    merge's result is still the session's.  A *sid* that is no session id --
    a title nothing resolved, which the CLI will refuse -- gets no record.
    """
    if not _UUID_RE.fullmatch(sid or ""):
        return
    _sync_session_settings(sid, cfg, st)
    task = getattr(st, "_settings_merge", None)
    if task is not None and not task.done():
        await asyncio.wait({task})


def _launch_settings_to_state(cfg: Config, st: Any) -> None:
    """Make what the hub's own launch gave (*cfg*, parsed from its command
    line) the own settings of the session that launch opens (*st*): its
    compaction, and its ``--model``, ``--effort``, ``--no-thinking`` and
    ``--bell`` -- which are the hub's defaults besides, for every session it
    opens after.  Those four not for a ⟳ Restart's replacement
    (``--take-over``), which is not that launch again: the session it resumes
    has its own kept by its id, what the launch gave it among them, and a
    /model since over it.  (A restart drops the compaction flags instead,
    which are no default.)"""
    if getattr(cfg, "compact_at_given", False):
        st._compact_at = cfg.compact_at
    if getattr(cfg, "auto_compact_given", False):
        st._auto_compact = cfg.auto_compact
    if getattr(cfg, "take_over", False):
        return
    for name, value in (("model", cfg.model), ("effort", cfg.effort),
                        ("thinking", "off" if cfg.no_thinking else None),
                        ("bell_on", cfg.bell_on if cfg.bell_on_given else None)):
        if value:
            give_setting(st, name, value)


def _on_session_id(sid: str, cfg: Config, st: Any = None) -> None:
    """Every bridge's ``on_session_id``: what the hub remembers of a session
    by its id, the moment the CLI gives it one -- its key, and with its State
    *st*, its own settings."""
    _note_session_key(sid, cfg)
    if st is not None:
        _sync_session_settings(sid, cfg, st)


def _new_bridge(cfg: Config, st: State, broadcaster: Any) -> "SDKBridge":
    """An SDKBridge for one of the hub's runtimes, which remembers its
    sessions' keys and own settings (``_on_session_id``), and starts each CLI
    with the settings kept for the session it resumes
    (``_await_session_settings``).

    Imports sdk_bridge, which pulls in claude_agent_sdk and mcp: the first
    call, from ``_deferred_bridge_startup``, is kept off the hot path.
    """
    from sdk_bridge import SDKBridge
    br = SDKBridge(config=cfg, state=st, broadcaster=broadcaster)
    # In a restart's replacement, no CLI before the old hub has stopped its
    # own: they may be on the same sessions (_previous_hub_gone).
    br.before_connect = _the_old_hub_gone
    br.on_session_id = lambda sid, id_cfg: _on_session_id(sid, id_cfg, st)
    br.sync_settings = lambda sid, id_cfg: _await_session_settings(sid, id_cfg, st)
    br.on_effort_refused = lambda level: _drop_refused_effort(br, level)
    return br


def _drop_refused_effort(br: "SDKBridge", level: str) -> None:
    """Bridge *br*'s CLI ignored effort *level*: drop it from the session's
    Config too, so nothing built from it -- /cwd, /resume, ⟳ Restart --
    passes it again.  A level the Config does not hold is left alone."""
    rt = next((r for r in runtimes.values() if r.bridge is br), None)
    if rt is not None and getattr(rt.config, "effort", None) == level:
        _replace_runtime_config(rt, effort=None)


def _remember_session_key(rt: "SessionRuntime") -> None:
    """Remember the key *rt*'s session runs with, by the session's id.

    Where the hub itself makes a runtime leave its session (teardown,
    ``/cwd``, ``/resume``): a session it seeded may not have reached its
    CLI, and so ``on_session_id``, yet.
    """
    sid = getattr(rt.state, "session_id", None)
    if sid:
        _note_session_key(sid, rt.config)


def _session_key(sid: str | None, launch_key: str | None = None) -> str | None:
    """The API key a session about to be opened runs with.

    *launch_key* is the key of the launch that is opening *sid*, if any: it
    wins, as the launch asked for it.  Otherwise the key the session ran with
    before, if the hub remembers one; None for a new session or one without.
    """
    return launch_key or (_session_api_keys.get(sid) if sid else None)


def _session_to_open(resume: str | None, cwd: str, config_dir: str | None, *,
                     continue_recent: bool) -> str | None:
    """The on-disk session a runtime opens: *resume* if given, else -- when
    *continue_recent* -- the most recent session in *cwd* in *config_dir*'s
    account; None for a new conversation."""
    if resume:
        return resume
    if continue_recent:
        recent = find_most_recent_session_for_cwd(cwd, config_dir)
        if recent is not None:
            return recent.stem
    return None


class LaunchRefused(Exception):
    """The hub declined a launch on purpose, saying why.

    Unlike a hub that could not open the session, this must stop the launch:
    falling back to a server of its own would do there what was refused here.
    """


class LaunchElsewhere(Exception):
    """The hub would not open the launch's session: another process holds it
    -- another hub, a stray ``claude --resume`` -- where opening it here
    would only park, refused by the CLI (_session_launch).  *holder*: what
    the hub said of it, as the lobby's ``session_elsewhere`` does; the launch
    sends the user there (_go_to_holder)."""

    def __init__(self, holder: dict) -> None:
        super().__init__(holder)
        self.holder = holder


class JoinUnanswered(Exception):
    """A launch's request that its hub open the session got no answer from a
    hub (_launch_into_hub): the connection failed, dropped, or timed out
    before the session was sent, or what answered was no hub by then -- one
    exiting, or starting again in its splash.  Unlike a hub that answered
    that it could not open the session, the hub may yet: the launch waits
    for it there, as for one still starting (_port_for_launch).  Not a
    session sent and its answer overdue (AnswerOverdue): the hub may open
    that one yet, and is not asked again."""


def _disk_names(sid: str, config_dir: str | None
                ) -> tuple[str | None, str | None] | None:
    """``(agent name remembered for it, title a person gave it)`` for
    session *sid*, as the disk has them.

    None when the registry cannot be read: then whether the session has an
    agent name is not known, and no launch is refused on a guess (logged).
    A transcript whose title cannot be read just has none.
    """
    try:
        import agent_comms
        remembered = agent_comms.session_name(sid)
    except Exception:
        log.warning("could not read the agent name remembered for session %s",
                    sid, exc_info=True)
        return None
    try:
        title = read_human_title(sid, config_dir)
    except Exception:
        log.warning("could not read the title of session %s", sid, exc_info=True)
        title = None
    return remembered, title


def _goes_by(disk: tuple[str | None, str | None], state: Any = None) -> str | None:
    """The name a session goes by (``state.addressable_name``), from what the
    disk has (``_disk_names``) and, for an open session, its *state*.

    Part by part, so an open session that has not yet loaded its remembered
    agent name is not taken for its title.  The title is the disk's: a
    ``/rename`` made in the session is written there, or is still pending.
    """
    remembered, title = disk
    return addressable_name(getattr(state, "agent_name", None) or remembered,
                            getattr(state, "pending_rename", None), title)


def _rename_refusal(sid: str | None, current: str | None,
                    requested: str | None, *, cwd: str) -> str | None:
    """Why a launch that did not choose its session may not open session
    *sid* as the agent *requested*.

    For a launch without ``--resume`` (or a picker), which continues the
    most recent session in *cwd*.  *current* is the name that session
    already goes by (``_goes_by``).  Returns None when the launch may go
    ahead.

    Which session such a launch reaches depends on which one wrote to disk
    last, so a name given with it describes the session the user *meant*,
    which need not be this one; renaming this one would take its name from
    it, and with it everything addressed to that name.  A launch that chose
    its session and gives a name means to rename it -- how a misnamed one
    is put right -- so its callers do not ask.
    """
    requested = (requested or "").strip()
    current = (current or "").strip()
    if not sid or not requested or not current or current == requested:
        return None
    return (f"Not opened: without --resume, this launch continued the most "
            f"recent session in {cwd}, {sid}, which is already named "
            f"'{current}', and it asked for '{requested}'. To open the "
            f"session that is '{requested}', give its id or title with "
            f"--resume; to rename this one, name it with --resume.")


def _session_dir(sid: str, config_dir: str | None) -> str | None:
    """The directory session *sid* ran in, resolved, if it still exists.

    The CLI looks for a session only in its own directory's project, so a
    session is resumed from there.
    """
    session_cwd = find_session_cwd(sid, config_dir)
    if not session_cwd:
        return None
    resolved = str(Path(session_cwd).resolve(strict=False))
    return resolved if Path(resolved).is_dir() else None


def _session_keys_to_hand_over() -> dict[str, str]:
    """Every session's key: the closed ones remembered, and the live ones."""
    keys = dict(_session_api_keys)
    for rt in runtimes.values():
        key = getattr(rt.config, "api_key", None)
        sid = getattr(rt.state, "session_id", None)
        if key and sid:
            keys[sid] = key
    return keys


def _turn_on_confirm_close() -> None:
    """A launch asked for --confirm-close: on for the hub, so for every
    session it opens from now, and for every one it has open.  Never turned
    off by a launch without it: one that leaves a flag out has not asked for
    anything."""
    global config
    # The default runtime's Config is the hub's (_replace_runtime_config).
    for rt in list(runtimes.values()):
        if rt.config is not None and not rt.config.confirm_close:
            _replace_runtime_config(rt, confirm_close=True)
    if config is not None and not config.confirm_close:
        log.info("hub: --confirm-close turned on by a launch")
        config = dataclasses.replace(config, confirm_close=True)


def _replace_runtime_config(rt: "SessionRuntime", **changes: Any) -> None:
    """Give a live session a changed Config.

    The runtime and its bridge share one, and the primary session's is also
    the hub's own ``config``, which /cwd and /resume rebuild from.  Changing
    only some of them would let the old value come back.  A changed API key
    changes what the session is billed to at once, as one in its Config from
    the start does (``init_state_from_config``); its CLI's next init confirms
    or corrects it.
    """
    global config
    new_cfg = dataclasses.replace(rt.config, **changes)
    if rt is _default_runtime:
        config = new_cfg
    rt.config = new_cfg
    if rt.bridge is not None:
        rt.bridge.config = new_cfg
    if "api_key" in changes and rt.state is not None:
        apply_api_key_source(rt.state, OWN_KEY_SOURCE if new_cfg.api_key else "none",
                             new_cfg.config_dir)


def _ensure_logged_in(*, block: bool, api_key: str | None = None,
                      before_login: Callable[[], None] | None = None) -> bool:
    """Auto-login to the Claude account (the way Claude Code does) if needed.

    Runs in the hub's account, adopted by ``main()``.  When not
    signed in, spawns ``claude auth login`` in a visible console.  With
    ``block=True`` (the --detach parent) it then waits until the login
    completes so the headless child starts already authenticated; with
    ``block=False`` it returns immediately and the worker's connect-retry
    picks up the credentials once they land.  A launch with an ``api_key`` of
    its own needs no sign-in: that is what its session is billed to.
    *before_login*, when not signed in, is called first: what may make the
    sign-in needless -- a launch that joins a hub exits there.
    """
    if api_key or auth.is_logged_in():
        return True
    if before_login is not None:
        before_login()
    ok, msg = auth.launch_login()
    print(f"Not signed in to Claude — {msg}")
    if not ok or not block:
        return auth.is_logged_in()
    print("Waiting for Claude login to complete...")
    deadline = time.monotonic() + 300.0
    while time.monotonic() < deadline:
        if auth.is_logged_in():
            print("Login complete.")
            return True
        time.sleep(1.5)
    print("Login not completed in time — continuing anyway.")
    return auth.is_logged_in()

# ---------------------------------------------------------------------------
# Global singletons (initialised in lifespan)
# ---------------------------------------------------------------------------

config: Config | None = None
state: State | None = None
bridge: SDKBridge | None = None
theme: Theme | None = None

# True when --resume was passed without a session ID (picker sentinel).
# The SDK start is deferred until the user picks a session via the UI.
_picker_mode: bool = False

# Connected WebSocket clients.
#
# Multi-session hub: the server can host several live sessions, each a
# ``SessionRuntime`` with its own client set.  ``_ws_clients`` is the canonical
# "all connected tabs" set (every socket, regardless of which runtime it's
# attached to) — used for server-wide broadcasts and shutdown accounting.
# ``_ws_runtime`` maps a socket to the runtime it's currently attached to.
# ``lobby_clients`` holds tabs sitting at the lobby, not attached to any
# session.
from session_runtime import LIVE_STATE_KEYS, SessionRuntime  # noqa: E402
import loop_watchdog  # noqa: E402
import proc_guard  # noqa: E402
import ws_channel  # noqa: E402

_ws_clients: set[WebSocket] = set()
_ws_lock = asyncio.Lock()

runtimes: dict[str, SessionRuntime] = {}
lobby_clients: set[WebSocket] = set()
# Tabs that are attached to a session but have the lobby *overlay* open, so
# they want live ``session_list`` pushes too (viewer counts, busy dots, new
# sessions appearing).  Distinct from ``lobby_clients``, which are detached
# tabs sitting at the lobby with no session.
_lobby_watchers: set[WebSocket] = set()
_ws_runtime: dict[WebSocket, SessionRuntime] = {}
_default_runtime: SessionRuntime | None = None


def _lobby_targets() -> set[WebSocket]:
    """Every tab that should receive live session-list broadcasts."""
    return lobby_clients | _lobby_watchers


def _runtime_for_ws(ws: WebSocket) -> SessionRuntime | None:
    """The session runtime the socket is currently attached to (if any)."""
    return _ws_runtime.get(ws) or _default_runtime


def _live_runtime_for(sid: str | None) -> SessionRuntime | None:
    """The runtime running session *sid* in this hub, if one is."""
    if not sid:
        return None
    return next((r for r in runtimes.values()
                 if getattr(getattr(r, "state", None), "session_id", None) == sid),
                None)


def _runtime_by_rid(rid: str | None) -> SessionRuntime | None:
    """Look up a live runtime by its internal ``rid`` (or None)."""
    if not rid:
        return None
    return runtimes.get(rid)


# ---------------------------------------------------------------------------
# Lobby — the list of joinable sessions (live runtimes + recent on-disk)
# ---------------------------------------------------------------------------

# The recent-on-disk scan hits the filesystem, so cache it briefly: the lobby
# is refreshed every ticker cycle while tabs sit in it, and rescanning every
# couple of seconds is wasteful.
_disk_sessions_cache: tuple[float, list[dict[str, Any]]] | None = None
_DISK_CACHE_TTL = 8.0


def _recent_disk_sessions(limit: int = 40) -> list[dict[str, Any]]:
    """Recent on-disk sessions for this account, excluding ones already live.

    Cached for ``_DISK_CACHE_TTL`` seconds to keep lobby refreshes cheap.
    """
    global _disk_sessions_cache
    now = time.monotonic()
    if _disk_sessions_cache is not None:
        stamp, cached = _disk_sessions_cache
        if now - stamp < _DISK_CACHE_TTL:
            return cached

    # Read once, from a copy: this runs in a worker thread, and the loop may
    # open or close a session meanwhile.
    live_titles = {
        getattr(rt.state, "session_id", None): getattr(rt.state, "session_title", None)
        for rt in list(runtimes.values())
    }
    live_ids = set(live_titles)
    # Scan every Claude account/config dir on this machine — not just the hub's
    # own — so sessions launched under a different account still appear in the
    # lobby.  Each session is tagged with the ``account`` (config dir) it lives
    # under so opening it re-launches the runtime with the right account.
    try:
        from copy_session import discover_claude_dirs
        config_dirs = [str(p) for p in discover_claude_dirs()]
    except Exception:
        log.warning("failed to discover Claude config dirs", exc_info=True)
        config_dirs = [str(account_dir())]

    out: list[dict[str, Any]] = []
    seen_sids: set[str] = set()
    for cdir in config_dirs:
        try:
            for proj in list_projects(config_dir=cdir):
                for sess in list_sessions_for_project(Path(proj["project_dir"])):
                    sid = sess.get("session_id")
                    if not sid or sid in live_ids or sid in seen_sids:
                        continue
                    seen_sids.add(sid)
                    out.append({
                        "session_id": sid,
                        "title": sess.get("title"),
                        "cwd": proj.get("cwd"),
                        "account": cdir,
                        "mtime": sess.get("mtime", 0),
                        "age": _format_age(sess.get("mtime", 0)),
                        "first_user_msg": _truncate(sess.get("first_user_msg"), 100),
                    })
        except Exception:
            log.warning("failed to scan disk sessions in %s", cdir, exc_info=True)
    out.sort(key=lambda s: s.get("mtime", 0), reverse=True)
    out = out[:limit]
    moved = {cdir: moved_ids(cdir) for cdir in config_dirs}
    known = seen_sids | live_ids
    for s in out:
        if s["session_id"] in moved.get(s["account"], ()):
            s["moved_to"] = _moved_to(s, out, live_titles, known)
    # Persist any newly-resolved titles so the next process start is fast.
    try:
        from session import flush_title_index
        flush_title_index()
    except Exception:
        log.debug("title index flush failed", exc_info=True)
    # Stamped after the scan, which can outlast the TTL (see stale_sources).
    _disk_sessions_cache = (time.monotonic(), out)
    return out


def _moved_to(entry: dict[str, Any], listed: list[dict[str, Any]],
              live_titles: dict[str | None, str | None],
              known: set[str | None]) -> dict[str, Any] | None:
    """Where the session of list *entry* was moved: the copy's
    ``session_id``, ``title``, ``cwd`` and ``account`` -- or None, if it was
    not moved (or has been worked in since: forget_moved), or the copy is
    gone: not among *known*, every session id the scan found or running, nor
    on disk where the move put it.  The title is the copy's own now, if it is
    running (in *live_titles*, session id to title) or in *listed* (the
    session list being built), else what the move named it."""
    rec = load_moved_record(entry["session_id"], entry["account"])
    if rec is None:
        return None
    to = rec["to"]
    # An account the scan does not cover is looked in itself.
    if (to["session_id"] not in known
            and find_session_dir(to["session_id"], to["account"]) is None):
        return None
    title = (live_titles.get(to["session_id"])
             or next((s.get("title") for s in listed
                      if s.get("session_id") == to["session_id"]), None)
             or to.get("title"))
    return {"session_id": to["session_id"], "title": title,
            "cwd": to.get("cwd"), "account": to["account"]}


def _forget_disk_sessions() -> None:
    """Have the next session list read the disk again, now, rather than when
    the cache runs out -- after a change the user is waiting to see."""
    global _disk_sessions_cache
    _disk_sessions_cache = None


#: Cache for the foreign-holder process scan.  A cold ``process_iter`` walk
#: measured 13 s on this machine (0.4 s warm), and the lobby ticker refreshes
#: every 2 s while an overlay is open, so this is not optional.
_holders_cache: tuple[float, dict[str, Any]] | None = None
_HOLDERS_CACHE_TTL = 8.0

#: mtime of every project ``.py`` this process has loaded, as of the moment it
#: was first seen.  Python code is read once at import, so a hub goes on
#: running whatever was on disk when it started — indefinitely, and silently.
#:
#: This cost a real misdiagnosis (resolved-issues.md, "A bug fixed on Sep 2 was
#: still happening on Sep 7, because the hub had never restarted"): a
#: background task had completed and not woken the model, and the hub in
#: question had been up since
#: 2026-09-01 22:59, one day before the very bug being reported was fixed, and
#: nothing anywhere said so. The evidence was a log line that no longer exists
#: in the source. Six days of a fixed bug still happening, with the fix sitting
#: on disk unread.
_source_baseline: dict[str, float] = {}
_stale_cache: tuple[float, dict[str, Any]] | None = None
_STALE_CACHE_TTL = 10.0
_PROJECT_ROOT = Path(__file__).resolve().parent
#: ``__file__`` -> its resolved path if it is in this project, else None.
_project_file_memo: dict[str, Path | None] = {}
#: When this process started, so it can say how old the code it runs is.
_started_at = time.time()

#: Cache for the peer-hub `/api/running` probe, keyed by port.  Separate from
#: the holder cache above because the two answer questions with very different
#: volatility: *who owns which session* changes when a session starts or stops,
#: while *is it working right now* changes several times a minute — which is
#: the whole reason to ask.  So this TTL is short.
_hub_probe_cache: dict[int, tuple[float, dict[str, Any] | None]] = {}
_HUB_PROBE_TTL = 2.0
#: A hub that failed to answer is not retried for this long.  Without it, one
#: wedged peer adds `_HUB_PROBE_TIMEOUT` to *every* lobby tick, for everyone —
#: the lobby would be made slow by the very condition it is trying to report.
_HUB_PROBE_FAIL_TTL = 30.0
#: Loopback, so this is generous.  It bounds how long a hung peer can delay
#: the session list; it must stay well under the 2 s lobby tick.
_HUB_PROBE_TIMEOUT = 1.0


def _foreign_holders() -> dict[str, Any]:
    """``{session_id: ForeignHolder}`` for sessions live in *other* processes.

    **Blocking** — only ever called in an executor.  Cached, because the scan
    is expensive and its answer changes on the timescale of starting or
    stopping a session, not of a 2-second UI tick.
    """
    global _holders_cache
    now = time.monotonic()
    if _holders_cache is not None:
        stamp, cached = _holders_cache
        if now - stamp < _HOLDERS_CACHE_TTL:
            return cached
    try:
        holders = proc_guard.map_foreign_session_holders()
    except Exception:
        log.warning("foreign-holder scan failed", exc_info=True)
        holders = {}
    _holders_cache = (time.monotonic(), holders)     # after the scan: see stale_sources
    return holders


def _project_modules() -> list[tuple[str, Path]]:
    """Loaded modules whose source lives in this project.

    Third-party and stdlib modules are excluded deliberately: upgrading them
    does not make *this* hub stale, and their files change for reasons the
    operator did not cause and cannot act on from here.
    """
    root = _PROJECT_ROOT
    out: list[tuple[str, Path]] = []
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None)
        if not f or not f.endswith(".py"):
            continue
        if f not in _project_file_memo:
            # Memoized: resolving is a round trip per module when the tree is
            # on a network share (seconds for all of sys.modules), and this
            # runs on the event loop.  A module's file does not move.
            try:
                p = Path(f).resolve()
            except OSError:
                continue        # the share may answer next time: not memoized
            try:
                p.relative_to(root)
            except ValueError:
                p = None
            _project_file_memo[f] = p
        p = _project_file_memo[f]
        if p is not None:
            out.append((name, p))
    return out


def snapshot_sources() -> int:
    """Record the current mtimes as "what this process is running".

    Called once the serving process has finished importing (``sdk_bridge`` and
    friends load lazily, so an import-time snapshot would miss them).  Anything
    imported even later is baselined on first sighting by ``stale_sources``,
    which is the honest answer for a module whose code we only just read.
    """
    for _name, path in _project_modules():
        try:
            _source_baseline.setdefault(str(path), path.stat().st_mtime)
        except OSError:
            continue
    return len(_source_baseline)


def stale_sources() -> dict[str, Any]:
    """Which loaded source files have changed on disk since we read them.

    **Blocking** (a few dozen ``stat`` calls, and seconds on a network share
    the first time), so callers on the event loop run it in a thread; cached
    for ``_STALE_CACHE_TTL`` because the lobby asks on every tick.

    Only ``.py`` counts. Templates, CSS and JS are re-read per request, so a
    browser refresh picks them up and a restart would be the wrong advice —
    telling someone to restart for a CSS edit trains them to ignore the notice.
    """
    global _stale_cache
    now = time.monotonic()
    if _stale_cache is not None and now - _stale_cache[0] < _STALE_CACHE_TTL:
        return _stale_cache[1]
    changed: list[str] = []
    newest = 0.0
    for _name, path in _project_modules():
        try:
            m = path.stat().st_mtime
        except OSError:
            continue
        key = str(path)
        base = _source_baseline.setdefault(key, m)
        if m > base:
            changed.append(path.name)
            newest = max(newest, m)
    info = {
        "count": len(changed),
        "files": sorted(changed)[:12],
        "newest": newest or None,
        "started_at": _started_at,
    }
    # Stamped after the scan: one slower than the TTL would otherwise be
    # stale the moment it was stored, and every tick would scan again.
    _stale_cache = (time.monotonic(), info)
    return info


def _probe_hub_running(port: int) -> dict[str, Any] | None:
    """Ask the hub on *port* for its live registry: ``{session_id: meta}``.

    **Blocking** — only ever called in an executor.  ``None`` means "could not
    ask", which is different from "asked and it has no sessions" and must stay
    distinguishable: the first is ignorance, the second is knowledge.

    Loopback only, and only of a hub that proves it is this user's
    (_hub_urlopen): another user's program on the port could say anything
    of the sessions it runs, and the lobby would offer to send a tab there.
    The standard library's ``http.client`` (_LocalConnection) rather than a
    new dependency: one tiny GET against 127.0.0.1 does not justify pulling
    in an HTTP client.
    """
    now = time.monotonic()
    hit = _hub_probe_cache.get(port)
    if hit is not None:
        stamp, cached = hit
        ttl = _HUB_PROBE_TTL if cached is not None else _HUB_PROBE_FAIL_TTL
        if now - stamp < ttl:
            return cached
    result: dict[str, Any] | None = None
    try:
        with _hub_urlopen(port, "/api/running", timeout=_HUB_PROBE_TIMEOUT) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
        result = {m["session_id"]: m for m in body.get("running", [])
                  if isinstance(m, dict) and m.get("session_id")}
    except ConnectionNotKept as exc:
        # A peer that proved itself and keeps no connection open: no hub of
        # this version, and not the usual noise of one coming or going.
        log.warning("hub probe on port %s: %s", port, exc)
    except Exception as exc:
        # Expected whenever a peer is starting, stopping, wedged, or simply is
        # not one of ours — debug, not warning, or the log fills with noise
        # about a condition the UI already reports honestly as "unknown".
        log.debug("hub probe on port %s failed: %s", port, exc)
    _hub_probe_cache[port] = (time.monotonic(), result)   # after the probe: see stale_sources
    return result


def _probe_foreign_hubs(holders: dict[str, Any]) -> dict[str, Any]:
    """``{session_id: peer_meta}`` for every foreign session we can ask about.

    **Blocking** — executor only.  Deduplicated **by port**: several sessions
    commonly live in one peer hub, and that is one question, not four.
    """
    live: dict[str, Any] = {}
    ports = {getattr(h, "port", None) for h in holders.values()}
    for port in sorted(p for p in ports if p):
        peer = _probe_hub_running(port)
        if not peer:
            continue
        for sid, meta in peer.items():
            live[sid] = meta
    return live


def _foreign_running_entry(sess: dict[str, Any], holder: Any,
                           live: dict[str, Any] | None = None) -> dict[str, Any]:
    """Shape a disk session held by another hub like a running-card meta.

    Mirrors ``SessionRuntime.meta()`` so the lobby's running renderer needs no
    special case beyond the ``foreign`` flag: this session *is* running, just
    not by us, and showing it under "recent" was the bug.

    A process scan can see that something holds the session and where it runs.
    It cannot see whether a turn is in flight, how many tabs are watching, or
    what the session has since been renamed to.  Those used to be filled in
    with ``busy: False`` / ``viewers: 0`` and rendered as an idle dot and a
    viewer count — placeholders presented as measurements.

    *live* is the owning hub's own meta for this session, from
    ``/api/running``, when it could be reached.  With it, the card states
    facts.  Without it — the holder is not one of our hubs (a bare
    ``claude --resume`` in a terminal has no API), or the hub did not answer —
    the unknowable fields are ``None``, which the UI renders as *unknown*
    rather than inventing a value.
    """
    live = live or {}
    return {
        "rid": None,                      # not ours; nothing here to attach to
        "session_id": sess.get("session_id"),
        "title": (live.get("title")
                  or sess.get("title") or sess.get("first_user_msg")),
        "cwd": live.get("cwd") or sess.get("cwd"),
        "account": sess.get("account"),
        # None means "we could not ask", NOT "no". See the docstring.
        "busy": live.get("busy") if live else None,
        # Its state as its own hub shows it, when that hub is one that says.
        **{k: live.get(k) for k in LIVE_STATE_KEYS},
        "viewers": live.get("viewers") if live else None,
        "created_at": live.get("created_at"),
        "last_activity": live.get("last_activity") or sess.get("mtime", 0),
        "idle_deadline": live.get("idle_deadline"),
        "foreign": True,
        # True once the owning hub has confirmed it; the card says so, because
        # "we asked and it is idle" and "we could not ask" look identical
        # otherwise and only one of them is worth trusting.
        "live_known": bool(live),
        "holder_pid": getattr(holder, "holder_pid", None),
        "port": getattr(holder, "port", None),
        "started": getattr(holder, "started", "") or "",
        "age": sess.get("age"),
    }


#: What the hub's own page puts in a link it builds to open or start a
#: session (``lobby.js``, from ``session_list``'s ``link``), and sends back
#: with the open or new the link's address asks for (``app.js``): proof that
#: the hub's page built the link, which another site's page cannot read --
#: it goes only over the hub's socket, which refuses another site's page
#: (_cross_site) and one at a name the hub does not answer to (_HostNames).
#: Without it the page asks before it acts (_from_the_hubs_page).  One per
#: hub process: a restart reloads the lobby, which gets the new one.
_LINK_TOKEN = secrets.token_urlsafe(24)


async def _session_list_payload(include_recent: bool = True) -> dict[str, Any]:
    """The ``session_list`` message: running runtimes + recent disk sessions,
    the link token (_LINK_TOKEN), and what the hub says of its last
    ⟳ Restart (_restart_notice_payload).

    The recent-disk scan now walks every Claude account on the machine, which
    can touch many JSONL files, so it's run in a thread to avoid blocking the
    event loop (a stalled loop froze every session, not just the lobby).

    ``include_recent=False`` returns just the (in-memory, instant) running list
    with ``recent_pending: True`` — used for the landing lobby so a cold-cache
    disk scan doesn't stall the first paint.  The full list follows once the
    scan finishes; the frontend keeps its "loading sessions…" spinner until
    then.
    """
    running = [rt.meta() for rt in runtimes.values()]
    running.sort(key=lambda m: m.get("last_activity", 0), reverse=True)
    # It rides every payload, including the fast one: a hub running stale code
    # is exactly the thing you want to learn about *before* you start reading
    # its session list for clues.  Off the loop, as a scan of a tree on a
    # network share takes seconds.
    stale = await asyncio.to_thread(stale_sources)
    # The same goes for a halt: it is why the sessions listed are idle.
    halts = await asyncio.to_thread(_halts_payload)
    # The restart's notice (_restart_notice_payload) is read as the payload
    # is made, after the scans: one begun before the notice changed must
    # not send it as it was, after the change's own push.
    if not include_recent:
        return {
            "type": "session_list",
            "running": running,
            "restart": _restart_notice_payload(),
            "recent": [],
            "recent_pending": True,
            "stale": stale,
            "halts": halts,
            "link": _LINK_TOKEN,
        }
    loop = asyncio.get_running_loop()
    recent = await loop.run_in_executor(None, _recent_disk_sessions)

    # A session live in *another* hub process is running — it just isn't ours.
    # ``runtimes`` only knows this process, so those sessions fell through to
    # the disk scan and were listed under "recent" while actively working
    # (reported 2026-09-03: OSb, OSc and Good Photons all shown as recent).
    # Promote them, flagged, so the list tells the truth about what is alive.
    # Not those of the hub a restart is replacing, which open here.
    holders = {sid: holder for sid, holder in
               (await loop.run_in_executor(None, _foreign_holders)).items()
               if not _the_old_hubs(holder)}
    if holders:
        # The scan says *who* holds each session; the owning hub is the only
        # thing that knows what that session is *doing*.  Ask it (one request
        # per peer hub, cached, with a short timeout and a failure backoff so a
        # wedged peer cannot slow this list down).
        live_by_sid = await loop.run_in_executor(
            None, _probe_foreign_hubs, holders)
        mine = {rt.state.session_id for rt in runtimes.values()
                if getattr(rt.state, "session_id", None)}
        still_recent = []
        for sess in recent:
            sid = sess.get("session_id")
            holder = holders.get(sid) if sid else None
            # ``mine`` is belt and braces: proc_guard already excludes our own
            # process tree, but a stale cache entry must never be able to
            # relabel one of our own live sessions as somebody else's.
            if holder is not None and sid not in mine:
                running.append(_foreign_running_entry(
                    sess, holder, live_by_sid.get(sid)))
            else:
                still_recent.append(sess)
        recent = still_recent
        running.sort(key=lambda m: m.get("last_activity", 0), reverse=True)

    return {
        "type": "session_list",
        "running": running,
        "restart": _restart_notice_payload(),
        "recent": recent,
        "stale": stale,
        "halts": halts,
        "link": _LINK_TOKEN,
    }


def _halts_payload() -> list[dict[str, Any]] | None:
    """Every halt in force on the machine, for the lobby's banner.

    **Blocking** (one SQLite read).  ``None`` when the registry cannot be
    read, which the lobby shows as nothing: the session list must not fail
    for want of it.  ``raiser_running`` is
    :func:`agent_comms.raiser_running`'s answer, so the banner can say when
    nobody is left to lift a halt.  ``age`` is worded here, by the clock
    that wrote ``raised_at``, rather than by a phone's in the browser, and
    reads as the halt prompt does.
    """
    try:
        import agent_comms as _ac
        conn = _ac.connect()
        try:
            now = time.time()

            def running(h: Any) -> bool | None:
                # Unknown, not the banner gone: it exists to show the halts.
                try:
                    return _ac.raiser_running(h, conn=conn, now=now)
                except Exception:
                    log.debug("could not ask after halt %s's raiser", h.id, exc_info=True)
                    return None

            return [{
                "id": h.id,
                "scope_kind": h.scope_kind,
                "scope_value": h.scope_value,
                "raised_by": h.raised_by,
                "raised_at": h.raised_at,
                "age": _ac.age_text(h.raised_at, now),
                "reason": h.reason,
                "raiser_running": running(h),
            } for h in _ac.halts_in_force(conn=conn)]
        finally:
            conn.close()
    except Exception:
        log.debug("could not read the halts for the lobby", exc_info=True)
        return None


async def _lift_halt_from_lobby(ws: WebSocket, raw_id: Any) -> None:
    """The lobby banner's Lift: lift halt *raw_id*, then show every lobby."""
    try:
        hid = int(raw_id)
    except (TypeError, ValueError):
        await _lobby_error(ws, f"Not a halt id: {raw_id!r}")
        return
    try:
        import agent_comms as _ac
        n = await asyncio.to_thread(_ac.lift_halt, halt_id=hid)
        log.info("halt %s lifted from the lobby%s", hid,
                 "" if n else " (it was already lifted)")
    except Exception as exc:
        log.exception("could not lift halt %s", hid)
        await _lobby_error(ws, f"Couldn't lift halt {hid}: {exc}")
    # One payload for every lobby and for the tab that clicked, which need
    # not be one of them: building it scans the disk.  Encoded once, too.
    payload = ws_channel.Outgoing(await _session_list_payload())
    await lobby_broadcast(payload)
    if ws not in _lobby_targets():
        await send_to(ws, payload)


async def lobby_broadcast(msg: dict[str, Any] | ws_channel.Outgoing) -> None:
    """Send *msg* to every lobby tab and every tab watching the lobby overlay."""
    targets = _lobby_targets()
    if not targets:
        return
    out = ws_channel.outgoing(msg)          # one encoding for every tab
    for ws in list(targets):
        if ws_channel.send(ws, out):
            continue
        try:
            await ws.send_text(out.text)
        except Exception:
            lobby_clients.discard(ws)
            _lobby_watchers.discard(ws)


async def _push_session_list(target: WebSocket | None = None) -> None:
    """Push the current session list to one tab, or to all lobby tabs."""
    if target is None and not _lobby_targets():
        return   # building it scans every account's disk and every process
    payload = await _session_list_payload()
    if target is not None:
        await send_to(target, payload)
    else:
        await lobby_broadcast(payload)


def _account_email_for(claude_dir: Path) -> str | None:
    """The signed-in email of a ``.claude`` account directory, so ``/move``
    can label each account; None when the CLI's file names none."""
    return detect_account_info(str(claude_dir)).get("email")


async def _propagate_login_to_siblings(
    origin: "SessionRuntime", cfg_dir: str | None, info: dict,
) -> None:
    """Refresh account / auth / rate-limit on sibling sessions sharing a login.

    A ``/login`` rewrites the *shared* ``<config-dir>/.credentials.json``, so
    every other live runtime on the same config dir is re-authenticated to the
    same account.  Update their ``account`` field, clear any sticky auth error
    and stale rate-limit rejection, and push a status refresh — so re-logging in
    one tab fixes them all instead of the user repeating it per session.  The
    limits the hub saw sessions on this config dir stopped by were the
    previous login's, so they go too.
    """
    for other in list(runtimes.values()):
        if other is origin or other.state is None or other.config is None:
            continue
        if not same_account(getattr(other.config, "config_dir", None), cfg_dir):
            continue
        other.state.account = info
        other.state.auth_error = False
        reset_rate_limit(other.state)
        try:
            await other.broadcast(_status_snapshot(other.state, other.config))
        except Exception as exc:
            log.warning("sibling login-propagate broadcast failed: %r", exc)
    # After every sibling's reset: a tick during the broadcasts above would
    # have recorded the old login's limit again from one not yet reset.
    _account_limits.pop(account_key(cfg_dir), None)


#: The usage limits the hub has seen its sessions stopped by, per account
#: (``account_key``) and window (``rateLimitType``): ``{"resets_at", "kind",
#: "at", "utils"}``, ``at`` being when a session last said it is stopped by
#: it.  Kept after the session that reported one closes -- the idle teardown
#: closes exactly those, a session stopped by a limit with no tab -- until the
#: limit resets, or a session it would stop says later that it is not.
_account_limits: dict[str, dict[str, dict[str, Any]]] = {}
#: Per account and window: when a session that window would stop last said it
#: is not stopped (``_account_limits`` dropped an entry for it).  A holder
#: whose rejection is older -- nothing re-tests a stopped session -- does not
#: bring the limit back once the session that said so has closed.
_account_limits_over: dict[str, dict[str, float]] = {}


def _refresh_account_limits() -> None:
    """Bring ``_account_limits`` up to date from the live sessions, and set
    each session's ``account_limit``: the limit its account holds that would
    stop it (``state.stops_model``; a model not known may be stopped), the
    one that holds longest.  The status bar shows it while the session's own
    word is older (``state.shown_account_limit``): a fresh CLI says nothing
    until its first request, so without this a session opened on a stopped
    account -- the copy ``/move`` makes is one -- reads "idle" until it is
    sent a prompt.  Shown only, never acted on.  Not for or from a session
    billed to an API key, which no plan's limit stops.  Once per status
    tick, and as a runtime is made."""
    now = time.time()
    live = []
    for rt in list(runtimes.values()):
        st, cfg = rt.state, rt.config
        if st is None or cfg is None:
            continue
        if billed_to_api_key(st):
            st.account_limit = None
            continue
        if rt.account_key is None:              # a runtime's account is fixed
            rt.account_key = account_key(getattr(cfg, "config_dir", None))
        live.append((st, rt.account_key))
    # What the sessions hold of their own, unless shown over since.
    for st, key in live:
        if not is_rate_limited(st, int(now)):
            continue
        kinds = _account_limits.setdefault(key, {})
        kind = st.rate_limit_type or ""
        at = max(st.rate_limit_hit_at or 0, st.rate_limit_seen_at or 0) or now
        if at <= _account_limits_over.get(key, {}).get(kind, 0):
            continue
        held = kinds.get(kind)
        if held is None or (st.rate_limit_resets_at, at) >= (held["resets_at"], held["at"]):
            kinds[kind] = {"resets_at": st.rate_limit_resets_at,
                           "kind": st.rate_limit_type, "at": at,
                           "utils": dict(st.rate_limit_utils)}
    # What is over: reset, or a session it would stop has said since that it
    # is not -- on a model it stops, so an answer on Sonnet does not end the
    # weekly Opus limit.
    for key, kinds in list(_account_limits.items()):
        for kind, held in list(kinds.items()):
            if held["resets_at"] <= now:
                del kinds[kind]
                continue
            over = max((st.rate_limit_seen_at for st, k in live
                        if k == key and st.rate_limit_status not in (None, "rejected")
                        and (st.rate_limit_seen_at or 0) > held["at"]
                        and stops_model(held["kind"], st.rate_limit_seen_model,
                                        unknown=False)), default=None)
            if over is not None:
                seen = _account_limits_over.setdefault(key, {})
                seen[kind] = max(seen.get(kind, 0), over)
                del kinds[kind]
        if not kinds:
            del _account_limits[key]
    for st, key in live:
        model = st.model or st.active_model
        stopping = [held for held in _account_limits.get(key, {}).values()
                    if stops_model(held["kind"], model, unknown=True)]
        st.account_limit = max(stopping, key=lambda h: h["resets_at"], default=None)


# How long /login's browser sign-in may take, and how often to look.
LOGIN_WATCH_S = 300.0
LOGIN_POLL_S = 2.0


async def _watch_login(rt: "SessionRuntime", method: str = "claudeai") -> None:
    """After ``/login`` launches the browser OAuth, wait for it to finish.

    The interactive login runs in a separate console.  A subscription sign-in
    writes a new login into ``<config-dir>/.credentials.json`` when it
    completes (an MCP server's sign-in, written to the same file, is not
    one); a Console
    sign-in (``method == "console"``) stores a new API key in ``.claude.json``
    instead.  We poll for either (``auth.login_completed``; reliable, unlike
    ``claude auth status``), then refresh ``state.account`` from the
    freshly-written ``.claude.json``, clear any sticky auth error, and
    broadcast: a confirmation naming the account plus a ``status_update`` so
    the toolbar's *account* field updates immediately.
    """
    state = rt.state
    config = rt.config
    cfg_dir = getattr(config, "config_dir", None)

    before = await asyncio.to_thread(auth.login_fingerprint, cfg_dir)
    last = before
    deadline = time.monotonic() + LOGIN_WATCH_S
    while time.monotonic() < deadline:
        await asyncio.sleep(LOGIN_POLL_S)
        # Handed the last reading, so an unchanged config file is not parsed.
        now = await asyncio.to_thread(auth.login_fingerprint, cfg_dir, last)
        last = now
        if auth.login_completed(before, now):
            info = await asyncio.to_thread(detect_account_info, cfg_dir)
            state.account = info
            state.auth_error = False
            # A completed sign-in (typically to a *different* account) makes the
            # previous login's rate-limit state moot — not just a "rejected"
            # lockout but also the per-window utilisation percentages shown in
            # the toolbar's usage display.  Fully reset it so nothing from the
            # old account lingers after re-authenticating.
            reset_rate_limit(state)
            email = info.get("email")
            who = f" as {email}" if email else ""
            billed = (" This account's sessions are now billed per token to "
                      "its Anthropic Console API key."
                      if method == "console" else "")
            await rt.broadcast({
                "type": "system_msg", "subtype": "info",
                "data": {"message": f"Signed in to Claude{who}.{billed} "
                                    f"Run /connect to reconnect this session."},
            })
            await rt.broadcast(_status_snapshot(state, config))
            # The re-login rewrote the *shared* <config-dir>/.credentials.json,
            # so every OTHER live session on the same config dir is now
            # re-authenticated to this account too.  Propagate the account /
            # auth-error / stale-rate-limit refresh to them so the user doesn't
            # have to repeat /login (or /connect) in each sibling tab.
            await _propagate_login_to_siblings(rt, cfg_dir, info)
            return

    await rt.broadcast({
        "type": "system_msg", "subtype": "warning",
        "data": {"message": "Didn't detect sign-in completing within 5 minutes. "
                            "If you finished, run /connect; otherwise /login force."},
    })


def _move_accounts_payload(current_cfg: str | None) -> list[dict[str, Any]]:
    """Build the account list for the ``/move`` picker.

    Each entry: ``{config_dir, name, email, is_current}``.  Scans the same
    ``.claude*`` directories the copy TUI discovers, reusing
    ``copy_session.discover_claude_dirs``.

    *name* is ``account_label``'s: the whole path of an account outside the
    home directory -- the hub's own, say, when it was started on one
    elsewhere -- since two buttons saying ".claude" cannot be told apart.
    """
    from copy_session import discover_claude_dirs
    accounts: list[dict[str, Any]] = []
    for d in discover_claude_dirs():
        accounts.append({
            "config_dir": str(d),
            "name": account_label(str(d)),
            "email": _account_email_for(d),
            "is_current": same_account(str(d), current_cfg),
        })
    return accounts


def _move_dirs_payload(limit: int = 40) -> list[dict[str, Any]]:
    """Directories to offer as ``/move`` destinations, most recent first.

    Every project directory Claude knows about, across *every* account —
    the destination is chosen independently of the account, so scoping the
    list to one of them would hide the obvious targets.  A directory that no
    longer exists is dropped rather than offered: the copy would be refused
    anyway, and a stale entry in a picker reads as an endorsement.

    This is a *convenience* list, not the set of legal destinations — the
    input is free text, so a directory Claude has never been run in is
    perfectly valid and is exactly how a session gets moved somewhere new.
    """
    try:
        from copy_session import discover_claude_dirs
        config_dirs = [str(p) for p in discover_claude_dirs()]
    except Exception:
        log.warning("switch: failed to discover Claude config dirs", exc_info=True)
        config_dirs = [None]

    best: dict[str, dict[str, Any]] = {}
    for cdir in config_dirs:
        try:
            projects = list_projects(config_dir=cdir)
        except Exception:
            log.warning("switch: failed to scan projects in %s", cdir, exc_info=True)
            continue
        for proj in projects:
            cwd = proj.get("cwd")
            if not cwd:
                continue
            key = normalize_path_for_compare(cwd)
            mtime = proj.get("newest_mtime", 0)
            prev = best.get(key)
            # The same directory shows up once per account; keep the entry
            # whose newest session is newest overall so the ordering reflects
            # "where I was working", not "which account I happened to scan".
            if prev is None or mtime > prev["mtime"]:
                best[key] = {"path": cwd, "mtime": mtime}
    out = sorted(best.values(), key=lambda d: d["mtime"], reverse=True)
    alive = [d for d in out if os.path.isdir(d["path"])]
    return alive[:limit]

# Background tasks for periodic updates.
_ticker_task: asyncio.Task | None = None
_model_task: asyncio.Task | None = None
# Logs a stall of the event loop, with its stack (loop_watchdog).
_loop_watchdog: loop_watchdog.LoopWatchdog | None = None


def _model_list_key() -> str | None:
    """The API key the model list is fetched with: the primary session's own.

    None without one, and the fetch uses the account's login.  The launch
    took the key out of the hub's environment, where the fetch would
    otherwise look; without it here, a hub whose only credential is that key
    could not list the models at all.
    """
    return getattr(config, "api_key", None)


async def _model_cache_loop() -> None:
    """Keep the live model list (Anthropic ``/v1/models``) cached and fresh.

    ``/model`` runs on the event loop, so it can only ever read a cache —
    it must never block on the network.  This used to be a single
    fire-and-forget fetch at startup, which was too fragile in two ways:

    * Any transient failure (an OAuth access token that happened to be
      expired at startup, a network blip) pinned the process to the
      hardcoded ``KNOWN_MODELS`` fallback *for its entire lifetime*, so a
      model that genuinely exists silently stopped appearing in ``/model``
      until the server was restarted.
    * With no refresh, a hub left running for days never picked up a model
      released in the meantime.

    So: retry with exponential backoff while it's failing, and re-fetch
    every ``MODEL_CACHE_TTL`` once it's working.
    """
    backoff = 30.0
    while True:
        ok = bool(await asyncio.to_thread(fetch_available_models,
                                          api_key=_model_list_key()))
        if ok:
            backoff = 30.0
            await asyncio.sleep(MODEL_CACHE_TTL)
        else:
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 600.0)

#: How long `/model` waits for a live list before giving up and showing what
#: it already has.  Short enough that the picker still feels instant; long
#: enough that a normal round-trip to /v1/models finishes.
MODEL_SHOW_FETCH_BUDGET = 4.0

#: A fetch this recent counts as "now", so a burst of `/model` from several
#: tabs collapses into one request.  Deliberately seconds, not minutes: the
#: request was "always read the current list when possible", and anything
#: longer starts hiding releases again -- which is the bug being fixed.
MODEL_SHOW_COALESCE_S = 2.0

#: Serialises on-demand refreshes.  Created lazily: a module-level asyncio
#: primitive would bind to whichever loop imported the module.
_model_refresh_lock: asyncio.Lock | None = None


async def _refresh_models_for_show() -> None:
    """Re-read the live model list, so `/model` answers from *now*.

    The old behaviour was to render whatever the hourly background refresh had
    last cached.  That is fine until a model ships mid-hour: reported
    2026-09-22, when Opus 5.5 had been available for forty minutes and `/model`
    still listed eleven models with no indication it was out of date.

    "`/model` must never block the event loop" and "`/model` must never fetch"
    are different rules, and only the first one was ever true.  The fetch runs
    in a thread -- the same way the background refresher already does it -- so
    the loop keeps serving while it waits.

    Failure is not an error: `fetch_available_models` leaves the previous list
    intact and returns None, and the picker reports that it is showing a cached
    list rather than pretending otherwise.
    """
    global _model_refresh_lock
    if _model_refresh_lock is None:
        _model_refresh_lock = asyncio.Lock()
    async with _model_refresh_lock:
        # Checked *inside* the lock: the whole point is that whoever waited
        # behind the fetch gets its result instead of repeating it.  A lock
        # alone would serialise three tabs into three sequential requests,
        # which is not much better than three parallel ones.
        age = model_cache_age()
        if age is not None and age <= MODEL_SHOW_COALESCE_S:
            return
        try:
            await asyncio.wait_for(
                asyncio.to_thread(fetch_available_models,
                                  MODEL_SHOW_FETCH_BUDGET,
                                  api_key=_model_list_key()),
                MODEL_SHOW_FETCH_BUDGET + 1.0,
            )
        except asyncio.TimeoutError:
            log.info("model list: live refresh for /model timed out after "
                     "%.0fs — showing what we have", MODEL_SHOW_FETCH_BUDGET)
        except Exception:
            log.warning("model list: live refresh for /model failed",
                        exc_info=True)


# Auto-shutdown: when all tabs close, shut down after a grace period.
_shutdown_timer: asyncio.Task | None = None
_has_had_clients: bool = False          # True once the first tab connects
_SHUTDOWN_GRACE_SECONDS = 30

# Signalled by the lifespan once the server is fully initialised and ready
# to serve requests.  The browser-open thread waits on this before opening.
import threading as _threading
_server_ready = _threading.Event()

# Set once the SDK bridge has been constructed (and started, when not in
# picker mode).  The WebSocket handler awaits this before touching ``bridge``
# — the bridge is now built off the hot startup path, so there's a brief
# window after the page loads where ``bridge is None``.
_bridge_ready = asyncio.Event()
#: Why that bridge could not be built (_deferred_bridge_startup), as the log
#: has it: what a ⟳ Restart's replacement tells its old hub (lifespan).
#: None unless it failed.
_bridge_failed: str | None = None

# Resume id stashed by lifespan for _deferred_bridge_startup to apply once the
# bridge object exists.
_pending_resume_id: str | None = None


# ---------------------------------------------------------------------------
# Broadcaster — sends a dict to all connected clients
# ---------------------------------------------------------------------------

async def broadcast(msg: dict[str, Any] | ws_channel.Outgoing) -> None:
    """Enqueue *msg* for **every** connected tab, across all runtimes.

    Server-wide only (e.g. ``server_shutdown``).  Per-session updates must go
    through the owning runtime's ``rt.broadcast`` so they reach just that
    session's viewers, not tabs watching other sessions.

    Non-blocking: hands each message to the client's outbound channel (a
    dedicated writer task drains it), so a slow client never stalls the caller
    or the event loop.  See ``ws_channel``.
    """
    if not _ws_clients:
        return
    # Snapshot to avoid mutation during iteration.
    async with _ws_lock:
        clients = list(_ws_clients)
    out = ws_channel.outgoing(msg)          # one encoding for every tab
    for ws in clients:
        if not ws_channel.send(ws, out):
            # No channel yet (socket mid-handshake) — fall back to a direct
            # send so nothing is silently dropped.
            try:
                await ws.send_text(out.text)
            except Exception:
                pass


#: Set once the hub has told its tabs it is going (_broadcast_shutdown).  The
#: status ticker stops then.
_hub_going = False


async def _broadcast_shutdown(reason: str) -> None:
    """Tell every connected browser tab the server is about to exit.

    Reported 2026-09-29: "i shut down the server, and two of my os sessions
    still said they were working."  After the notice, the hub stops every
    session's CLI, which takes seconds, and the status ticker went on sending
    each session's state until the process exited.  A tab applied the last
    "working" it was sent, and nothing after the socket closed corrected it.
    So the ticker stops here.  And each session's tabs first get a last full
    status reading "server stopped", so a page from before that date also
    drops its busy state (and the stop button) rather than keeping it.
    """
    global _hub_going
    _hub_going = True
    for rt in list(runtimes.values()):
        if rt.state is None or not rt.clients:
            continue
        try:
            status = state_to_status_dict(rt.state, rt.config)
        except Exception:
            continue
        status.update(busy_class="shutdown", busy_label="server stopped",
                      busy_prefix=None, busy_since=None, busy=False,
                      connecting=False)
        await rt.broadcast({"type": "status_update", "status": status})
    await broadcast({"type": "server_shutdown", "reason": reason})
    # Give the writer tasks a moment to flush before the process exits.
    await ws_channel.drain_all(1.0)


async def send_to(ws: WebSocket,
                  msg: dict[str, Any] | ws_channel.Outgoing) -> None:
    """Enqueue *msg* for a single WebSocket client (non-blocking)."""
    if ws_channel.send(ws, msg):
        return
    # No channel registered (e.g. an unusual pre-accept send) — send directly.
    out = ws_channel.outgoing(msg)
    try:
        await ws.send_text(out.text)
    except Exception:
        # Log if this was a history payload — those failures are hard to
        # diagnose because the client just sees a blank screen.
        if out.type == "history":
            log.warning("failed to send history message (%d items) to client",
                        len(out.msg.get("messages", [])), exc_info=True)


# Where a prompt ended up.  The sending tab arms a watchdog when it sends a
# prompt and needs to know which resting state to expect, because they are not
# equally benign:
#
#   ``queued``    — parked in ``state.queued_prompts`` behind a running turn or
#                   a connect.  Visible in the pending panel; nothing is wrong.
#   ``enqueued``  — handed to the worker on ``event_queue`` to run *now*.  The
#                   session must therefore go busy shortly; if it doesn't, the
#                   worker is wedged or dead and the tab says so.
#   ``immediate`` — answered inline (an immediate slash command).  Done.
#   ``rejected``  — no runtime/bridge could take it.  The prompt is lost and the
#                   user has to be told.
#
# Silence — no ack at all — is its own signal: the socket is half-open or the
# server is gone.  That is the case the old watchdog handled; the point of the
# ack is that the other four stop being indistinguishable from it.
PROMPT_QUEUED = "queued"
PROMPT_ENQUEUED = "enqueued"
PROMPT_IMMEDIATE = "immediate"
PROMPT_REJECTED = "rejected"


async def _ack_prompt(ws: WebSocket, msg: dict[str, Any],
                      disposition: str) -> None:
    """Tell the sending tab where its prompt landed.

    Correlated by the tab's own ``prompt_id`` rather than by "some traffic
    arrived": a status heartbeat, another session's broadcast, or a background
    notification all prove the server is *running*, which is not the question.
    The old watchdog cleared on any inbound message and so was routinely
    disarmed by the 30s forced status snapshot — see resolved-issues.md.

    No id, no ack: older tabs and non-prompt sends stay unchanged.
    """
    pid = msg.get("prompt_id")
    if not pid:
        return
    msg["_acked"] = True
    await send_to(ws, {"type": "prompt_ack", "prompt_id": pid,
                       "disposition": disposition})


# ---------------------------------------------------------------------------
# Status ticker — periodic status + panel pushes
# ---------------------------------------------------------------------------

# How often the ticker re-sends a snapshot that hasn't changed, purely as a
# liveness heartbeat.  Everything the frontend needs is already on its side, so
# this only has to be often enough that a wedged ticker is noticeable.
_STATUS_HEARTBEAT_SECONDS = 30.0


#: Throttle for the cross-account peer-registry mirror.  Sessions start and
#: stop on a human timescale, so a few seconds of lag costs nothing and a
#: per-tick filesystem walk would.
MIRROR_INTERVAL = 15.0
_mirror_at = 0.0


async def _probe_bg_stalls(rt: SessionRuntime) -> None:
    """Refresh the runtime's background-task liveness signals.

    Driven from the status ticker because that is the one loop guaranteed to
    run for every live runtime; the bridge rate-limits it to
    ``BG_PROBE_INTERVAL_S``, so the 2 s cadence costs nothing on the passes in
    between.  Failures are swallowed -- a liveness probe must never be the
    reason a status tick stops.
    """
    bridge = getattr(rt, "bridge", None)
    if bridge is None:
        return
    try:
        await bridge.probe_bg_stalls()
    except Exception:
        log.exception("bg stall probe error")


async def _tick_runtime(rt: SessionRuntime) -> bool:
    """One ticker pass over a single runtime.  Returns True if it broadcast.

    **Unchanged snapshots are not sent.**  An idle session produces a
    byte-identical status+panels blob every tick, and delivering it still costs
    each viewing tab a WebSocket wake-up, a JSON parse, a panel re-render and a
    repaint of a document with tens of thousands of elements — measured at
    ~2% of a CPU core *per open tab*, forever, on a session doing nothing.
    Suppressing the no-op sends takes idle tabs to roughly zero.  A snapshot is
    still forced every ``_STATUS_HEARTBEAT_SECONDS`` so the stream never goes
    completely silent.

    Split out of the ticker loop so the suppression rule is testable without
    driving an infinite loop.
    """
    st, cfg = rt.state, rt.config
    if st is None or cfg is None or not rt.clients:
        return False

    now = time.monotonic()

    # The status bar's agent name, read from the CLI before the snapshot so a
    # change shows on this tick (the bridge throttles the read itself).
    if rt.bridge is not None:
        try:
            await rt.bridge.refresh_cli_name()
        except Exception:
            log.debug("CLI name refresh failed", exc_info=True)

    # The signature is the text the tabs would be sent, so the snapshot is
    # encoded once whether or not it goes out (a snapshot is not numbered:
    # rt.broadcast sends this very text).
    out = ws_channel.Outgoing(_status_snapshot(st, cfg))
    sig = out.text
    sent = False
    if sig != rt.last_status_sig or (now - rt.last_status_sent) >= _STATUS_HEARTBEAT_SECONDS:
        rt.last_status_sig = sig
        rt.last_status_sent = now
        await rt.broadcast(out)
        sent = True

    # Keep every live session visible from every account (addendum §1).  This
    # is what makes the *already shipped* ListAgents/SendMessage description
    # true -- "other local Claude sessions on this machine" -- rather than
    # adding a second messaging tool nobody would know about.  Cheap and
    # idempotent, but not free (it stats session files), so it is throttled.
    global _mirror_at
    _now = time.monotonic()
    if _now - _mirror_at >= MIRROR_INTERVAL:
        _mirror_at = _now
        try:
            import agent_comms as _ac
            # This hub's own account may live outside ~/.claude*.  Found in the
            # thread too: it stats every ~/.claude* entry.
            account = hub_account()
            added, removed = await asyncio.to_thread(
                lambda: _ac.mirror_peer_registries(_ac.config_dirs([account])))
            if added or removed:
                log.info("peer registry mirror: +%d -%d", added, removed)
        except Exception:
            log.debug("peer registry mirror failed", exc_info=True)

    # Cross-account agent comms: heartbeat, and queue anything a sibling
    # session has sent us (agent-comms' docs/spec.md).  Driven from the ticker
    # because an *idle* agent is at a turn boundary too -- delivering only in
    # _between_turns would leave a halt undelivered until the agent happened to
    # do something, which is the opposite of what a halt is for.  The bridge
    # rate-limits both the heartbeat and the poll internally.
    if rt.bridge is not None:
        try:
            await rt.bridge.poll_agent_comms()
        except Exception:
            log.debug("agent comms poll failed", exc_info=True)

    # Catch-all bell flush: bells rung from sync contexts (e.g. rate-limit
    # hits) set state.pending_bell but have no async path to broadcast it.
    # Flush here so they reach the frontend within one tick instead of
    # waiting for the next turn to end.
    if st.pending_bell:
        event = st.pending_bell
        st.pending_bell = None
        await rt.broadcast({"type": "bell", "event": event})
    return sent


def _status_snapshot(st: Any, cfg: Any) -> dict[str, Any]:
    """A session's whole status snapshot, the ``status_update`` its tabs are
    sent: its status bar, *st* and *cfg*'s, and its panels, *st*'s."""
    return {
        "type": "status_update",
        "status": state_to_status_dict(st, cfg),
        "panels": state_to_panels_dict(st),
    }


async def _status_ticker() -> None:
    """Push status_update + panel_update to each session's viewers every ~2s.

    Iterates every live runtime so, once the hub hosts several sessions, each
    set of viewers gets its own session's status.  In the single-session case
    there's just the default runtime (whose state is the process globals).
    """
    while True:
        await asyncio.sleep(2.0)
        if _hub_going:
            # The tabs have been told the hub is going; see _broadcast_shutdown.
            return
        # Viewers or not: the session list shows each session's state too.
        try:
            _refresh_account_limits()
        except Exception:
            log.exception("account limits refresh error")
        for rt in list(runtimes.values()):
            try:
                await _probe_bg_stalls(rt)
                await _tick_runtime(rt)
            except Exception:
                log.exception("ticker error")
        # What ends a restart's hint called off is its time, which nothing
        # pushes (_restart_hint).
        try:
            await _tell_session_tabs_of_restart()
        except Exception:
            log.exception("restart hint ticker error")

        # Keep lobby tabs' session list live (viewer counts, busy dots).
        if _lobby_targets():
            try:
                await _push_session_list()
            except Exception:
                log.exception("lobby ticker error")


# ---------------------------------------------------------------------------
# Queued-prompt disk persistence
# ---------------------------------------------------------------------------

def _attach_queue_persistence(st, cwd: str, config_dir: str | None = None) -> int:
    """Wire *st.queued_prompts* to disk, restoring this session's own queue.

    Kept in the session's own account, *config_dir* (the hub's without one).

    Persisting the queue lets typed-but-not-yet-run prompts survive a full
    server restart (a browser reload already survives via server-side state).

    **Restoring is gated on the session, not the directory.**  A restored
    prompt is not merely displayed -- ``connect()`` finishes by calling
    ``_poke_for_queued_prompt()``, so the worker pops it and *sends* it as a
    real turn without the user doing anything.  Handed to the wrong session,
    a brand-new session would silently re-run an old one's prompt.

    **``st.session_id`` must already be seeded when this is called.**  It is the
    only thing that decides which queue is eligible: :func:`load_persisted_queue`
    returns nothing at all for a session with no id, and otherwise nothing that
    is not that exact session's own recent work.  So a ``--no-continue`` session
    -- which has no id by definition -- cannot inherit anything, and the call
    sites need no flag to say so; they only need to run *after* seeding, which
    a test pins.

    The save side is always wired, including when nothing was restored: a fresh
    session still deserves to have its own queue survive a restart, from the
    moment it has an identity to restore it into.  Returns the number of
    prompts restored.

    **In a ⟳ Restart's replacement the queue is neither read nor written
    before the old hub has gone** (_previous_hub_gone), which serves the
    session until then -- its turn may end and send the next prompt, a tab
    may queue another -- and writes the same file.  Read now, a prompt would
    be sent twice, or one queued later
    lost; written now, the old hub's would be overwritten.  The attach is
    kept for then (_the_old_hub_left), and 0 returned; what was queued here
    meanwhile goes after what the old hub left.  A State attached again
    meanwhile keeps its last attach alone, as it would have once wired:
    restored then, the first would read the queue by the id it has by
    then -- a picker's session, picked meanwhile -- as the last does, and
    the session would be sent every prompt twice.
    """
    gone = _previous_hub_gone
    if gone is not None and not gone.is_set():
        _queues_after_the_old_hub[:] = [q for q in _queues_after_the_old_hub
                                        if q[0] is not st]
        _queues_after_the_old_hub.append((st, cwd, config_dir))
        return 0
    saved: list[str] = []
    try:
        saved = load_persisted_queue(cwd, st.session_id, config_dir=config_dir)
    except Exception:
        saved = []
    queued_meanwhile = len(st.queued_prompts)
    if saved:
        # Populate before wiring on_change so the initial load doesn't trigger
        # a redundant re-save of what we just read; ahead of anything queued
        # already, which came after.
        st.queued_prompts.extendleft(reversed(saved))
        log.info("restored %d queued prompt(s) for session %s in %s",
                 len(saved), (st.session_id or "?")[:8], cwd)
    # ``st.session_id`` is read at save time, not captured now, so a session
    # that gains an id on its first turn re-keys its file from the "__new" slot
    # to its own instead of stranding it under a name nothing will look up.
    st.queued_prompts.on_change = (
        lambda: save_persisted_queue(cwd, list(st.queued_prompts), st.session_id,
                                     config_dir)
    )
    if queued_meanwhile:
        st.queued_prompts.on_change()
    return len(saved)


# ---------------------------------------------------------------------------
# FastAPI app + lifespan
# ---------------------------------------------------------------------------

import contextlib
from contextlib import asynccontextmanager


def _launch_picker_mode(cfg: Config) -> str | None:
    """Which picker a launch shows before its hub starts: "copy" for
    ``--copy``, "resume" for ``--resume`` with no id, else None.

    A restart's replacement (``--take-over``) still to choose shows none: it
    goes straight to the picker in the tabs it takes over.  Nor does the
    ``--detach`` child of a launch whose own terminal picker could not run
    (``--browser-picker``): it would fail the same way, and a picker that was
    shown, and cancelled, ends its launch instead (``main``).
    """
    if cfg.copy:
        return "copy"
    if cfg.resume == _PICKER_SENTINEL and not cfg.take_over and not cfg.browser_picker:
        return "resume"
    return None


def _seed_primary_session(cfg: Config) -> tuple[Config, str | None, str | None]:
    """Which session the hub's own launch opens, decided before its state.

    Cheap disk reads, so a tab gets the session's history on its first
    connect, before the bridge is up.  Returns the config to run the session
    with -- its API key included -- the id its bridge is to resume, and that
    session's title (None, None for a new session).  The session is
    ``--resume``'s, or the most recent in the directory -- unless
    ``--no-continue``, a picker still to choose (``--resume`` with no id), or
    a restart replacing a new conversation (``--start-fresh``).
    """
    resume_id: str | None = None
    title: str | None = None
    if cfg.resume and cfg.resume != _PICKER_SENTINEL:
        # Resolve the resume value to a real session UUID — it might be a
        # title rather than an ID (e.g. ``--resume fastpyb``).  The same rule
        # as a launch into a running hub (session.resolve_session_ref): the
        # exact title of one session in this directory, never a substring of
        # one, which could open "OS Lane A" for ``--resume "Lane A"``.
        resolved = resolve_session_ref(cfg.resume, cfg.cwd, cfg.config_dir)
        if resolved != cfg.resume:
            cfg = dataclasses.replace(cfg, resume=resolved)
        resume_id = resolved
    else:
        resume_id = _session_to_open(
            None, cfg.cwd, cfg.config_dir,
            continue_recent=(cfg.resume is None and not cfg.no_continue
                             and not cfg.start_fresh))
    if resume_id:
        title = read_session_title(resume_id, cfg.config_dir)
    # A session this launch brought no key for keeps the one it ran with: the
    # replacement ⟳ Restart starts is handed the old hub's keys (main()).
    if not cfg.api_key:
        key = _session_key(resume_id)
        if key:
            cfg = dataclasses.replace(cfg, api_key=key)
    return cfg, resume_id, title


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start background tasks on startup, clean up on shutdown."""
    global config, state, theme, _ticker_task, _model_task, _picker_mode
    global _default_runtime, _loop_watchdog, _previous_hub_gone

    # A ⟳ Restart's replacement starts no CLI, and restores nothing, before
    # the old hub has gone, which serves on until this one is ready
    # (_TakeOver): the event is made here, on this loop, before anything
    # waits on it.
    if _takeover is not None:
        _previous_hub_gone = asyncio.Event()

    # --- Startup ---
    # This runs *before* uvicorn begins accepting connections, so keep it
    # cheap: no heavy imports, no SDK connect.  The single biggest startup
    # cost — importing sdk_bridge (→ claude_agent_sdk → mcp) and spawning the
    # Claude CLI — is pushed into a background task (_deferred_bridge_startup)
    # that runs *after* we yield, so the page serves immediately and shows a
    # "connecting…" status while the SDK finishes wiring up.
    # Install the process reaper FIRST, before anything can spawn a child.
    # Only processes started after this inherit the job object, and the SDK's
    # claude.exe is exactly what we need inside it.  (Only the serving process
    # does this — the --detach parent must not, or it would take its own
    # replacement down with it when it exits.)
    proc_guard.install_process_reaper()
    _loop_watchdog = loop_watchdog.LoopWatchdog(asyncio.get_running_loop())
    _loop_watchdog.start()
    # The names tabs reconnecting after a restart come back by, known before
    # they come (_HostNames).
    if _auth_middleware is not None and _auth_middleware.host_names is not None:
        _auth_middleware.host_names.start_lookup()

    if config is None:
        config = parse_args()
    # The session the hub's own launch opens, before its state is made: the
    # key it runs with comes with it.  The resume id is stashed for
    # _deferred_bridge_startup to apply once the bridge exists.
    global _pending_resume_id
    config, _pending_resume_id, seeded_title = _seed_primary_session(config)
    state = init_state_from_config(config)
    _launch_settings_to_state(config, state)
    state.session_id = _pending_resume_id
    state.session_title = seeded_title
    theme = load_theme()

    # The default session runtime wraps the process-wide globals and is the
    # session tabs auto-attach to on connect.  It has its own ``clients`` set
    # (per-runtime broadcast targets only its viewers); ``_ws_clients`` tracks
    # *all* connected tabs across every runtime + the lobby, for the global
    # ``broadcast()`` (server-wide messages) and auto-shutdown accounting.
    _default_runtime = SessionRuntime(config=config, state=state)
    runtimes[_default_runtime.rid] = _default_runtime

    _ticker_task = asyncio.create_task(_status_ticker(), name="status-ticker")

    # Bring back any loop that was scheduled when the hub last stopped.  In the
    # background: it opens CLIs, and the hub must be serving before it does.
    # These three restore what the hub before this one kept for its next
    # start, which a restart's old hub may still be doing until it exits
    # (_after_the_old_hub).
    asyncio.create_task(_after_the_old_hub(_resurrect_scheduled_wakeups),
                        name="wakeup-restore")
    # And any session that was waiting on a usage limit's reset.
    asyncio.create_task(_after_the_old_hub(_restore_limit_resumes),
                        name="limit-resume-restore")
    # And the deletion of a moved session's original that a stop cut short.
    asyncio.create_task(_after_the_old_hub(_finish_interrupted_deletions),
                        name="move-trash-restore")

    # Keep the live model-list cache warm off the event loop so /model (which
    # runs on the loop) can read it without blocking on a network call.
    _model_task = asyncio.create_task(_model_cache_loop(), name="model-cache")

    # Warm the recent-disk-session cache off the event loop.  The first lobby
    # load scans every Claude config dir's JSONL sessions (head+tail read per
    # file); that per-file parse is cached by (mtime, size), but the cache is
    # empty right after a restart, so the *first* tab to hit the lobby would
    # otherwise stall for seconds on a cold disk read.  Priming it here in the
    # background means it's usually hot before anyone connects.
    asyncio.create_task(
        asyncio.to_thread(_recent_disk_sessions), name="warm-disk-sessions",
    )

    # After the session is decided, never before: it is what selects the queue
    # to restore, and a restored prompt is sent at once -- to a --no-continue
    # session too, were it wired before that one had no id.
    _attach_queue_persistence(state, config.cwd, config.config_dir)

    # If --resume was passed without an argument, defer SDK start until the
    # user picks a session from the graphical picker.
    if config.resume == _PICKER_SENTINEL:
        _picker_mode = True
        log.info("picker mode — waiting for session selection on port %s", config.port)
        # Build the bridge off the hot path (but don't start it — the user
        # picks a session first via /api/resume).  _deferred_bridge_startup
        # sets _bridge_ready once the object exists, so the resume handler's
        # `await _bridge_ready.wait()` unblocks only when bridge is real.
        asyncio.create_task(_deferred_bridge_startup(start=False),
                            name="deferred-bridge")
    else:
        asyncio.create_task(_deferred_bridge_startup(start=True),
                            name="deferred-bridge")

    # The texts the hubs before this one kept for their sessions' States,
    # none of which a restart keeps (text_store): a restart's old hub's
    # too, once it has gone.
    asyncio.create_task(_after_the_old_hub(lambda: asyncio.to_thread(text_store.clean_stale)),
                        name="text-store-clean")

    # A ⟳ Restart's replacement, everything of its start that can fail now
    # done, takes the port from the old hub, which has served it until now;
    # uvicorn serves it once this yields (_TakeOver).  Its bridge is built
    # first: the sdk_bridge import, the heaviest part of a start, runs on
    # this loop, and run once the old hub had stopped accepting it would
    # keep this one from accepting, against _RESTART_SERVE_WAIT.  One that
    # could not be built -- sdk_bridge failing to import, say -- or built
    # and not started runs no session: the old hub, whose bridge does,
    # serves on.
    if _takeover is not None:
        await _bridge_ready.wait()
        if bridge is None or _bridge_failed:
            why = (f"its session bridge could not be {'built' if bridge is None else 'started'}"
                   f" ({_bridge_failed})")
            _takeover.failed(why)
            raise RuntimeError(why)
        await asyncio.to_thread(_takeover.take)
        _takeover.watch_the_old_hub(asyncio.get_running_loop(), _the_old_hub_left)
        _say_restarted()

    _server_ready.set()
    yield

    # --- Shutdown ---
    await _broadcast_shutdown("Server shutting down.")
    if _ticker_task and not _ticker_task.done():
        # asyncio.wait, NOT `await task` inside `except asyncio.CancelledError: pass`:
        # that cannot tell the ticker's cancellation from one aimed at *us*, so it
        # silently swallows our own — which makes an enclosing anyio task group re-deliver
        # cancellation on every event-loop iteration forever and pins a CPU core at 100%.
        # (Same trap as sdk_bridge.cancel_and_join, whose docstring has the full story;
        # inlined here to avoid importing sdk_bridge at shutdown when no bridge ever ran.)
        _ticker_task.cancel()
        _tdone, _ = await asyncio.wait({_ticker_task})
        for _t in _tdone:
            if not _t.cancelled() and _t.exception() is not None:
                log.debug("ticker exited with %r", _t.exception())
    if _model_task and not _model_task.done():
        # Same asyncio.wait pattern as the ticker above — see that comment for
        # why `await task` inside `except CancelledError` is the wrong shape.
        _model_task.cancel()
        _mdone, _ = await asyncio.wait({_model_task})
        for _t in _mdone:
            if not _t.cancelled() and _t.exception() is not None:
                log.debug("model-cache loop exited with %r", _t.exception())
    # Every session, not the primary's alone, as every other exit does; after
    # the ticker, whose session list could still flush a file meanwhile.
    await _stop_sessions_for_exit()
    # Last, so that a shutdown that stalls says where.
    _loop_watchdog.stop()


async def _deferred_bridge_startup(*, start: bool) -> None:
    """Import sdk_bridge, build the bridge and (optionally) start it.

    Runs as a background task scheduled from ``lifespan`` *after* it yields,
    so importing ``sdk_bridge`` (which pulls in claude_agent_sdk → mcp) and
    spawning the Claude CLI don't delay the HTTP server accepting connections.
    Sets ``_bridge_ready`` when done so the WebSocket handler can proceed.
    """
    global bridge, _bridge_failed
    try:
        _bcast = _default_runtime.broadcast if _default_runtime is not None else broadcast
        bridge = _new_bridge(config, state, _bcast)
        if _default_runtime is not None:
            _default_runtime.bridge = bridge
        if _pending_resume_id:
            bridge._initial_resume_id = _pending_resume_id
        if start:
            await bridge.start()
            log.info("server started on port %s, cwd=%s, account=%s",
                     getattr(config, "port", "?"), getattr(config, "cwd", "?"),
                     account_dir())
    except Exception as exc:
        _bridge_failed = f"{type(exc).__name__}: {exc}"
        log.exception("deferred bridge startup failed")
    finally:
        _bridge_ready.set()
        # Everything heavy is now imported, so this is the first moment the
        # snapshot covers the whole process.  Taken here rather than in
        # `lifespan` for exactly that reason: sdk_bridge and its dependencies
        # are loaded *by this function*, and a baseline that missed them would
        # never notice a change to the file where most of the logic lives.
        # Off the loop: on a network share it resolves every module (seconds).
        log.info("source snapshot: %d loaded project modules",
                 await asyncio.to_thread(snapshot_sources))


# ---------------------------------------------------------------------------
# Runtime lifecycle — spin up / tear down live sessions on demand
# ---------------------------------------------------------------------------

async def _why_not_resumable(sid: str) -> str | None:
    """Why the hub's own session cannot switch to session *sid*, or None.

    Open in another of this hub's sessions; held by another process (another
    hub, a stray ``claude --resume``); or being deleted by a move.  Each would
    leave two CLIs on one session file, or one on a file going away.
    """
    live = _live_runtime_for(sid)
    if live is not None and live is not _default_runtime:
        return (f"that session is already open in this hub ({live.rid}); "
                "go to it from Sessions")
    if sid in _trashing_sids:
        return ("that session is being sent to the Recycle Bin, having been "
                "moved -- open its copy instead")
    holder = await _held_by_another(sid)
    if holder is not None:
        return f"another process (pid {holder.holder_pid}) has that session open"
    return None


def _the_old_hubs(holder: Any) -> bool:
    """Whether *holder*, a session's CLI another process runs
    (proc_guard.ForeignHolder), is one the hub a ⟳ Restart is replacing
    has yet to stop: it stops its sessions' CLIs as it leaves, for up to
    _RESTART_EXIT_DEADLINE after this hub serves, and this hub starts the
    session's own once it has gone (SDKBridge.before_connect) -- the
    session is not elsewhere but on its way here."""
    gone = _previous_hub_gone
    return (_takeover is not None and gone is not None and not gone.is_set()
            and holder.server_pid == _takeover.old[0])


async def _held_by_another(sid: str) -> Any:
    """Who else holds session *sid* (proc_guard.find_foreign_session_holder),
    or None -- for anyone, with ``--allow-duplicate-session``, and for the
    hub a ⟳ Restart is replacing (_the_old_hubs)."""
    if config and getattr(config, "allow_duplicate_session", False):
        return None
    holder = await asyncio.to_thread(proc_guard.find_foreign_session_holder, sid)
    if holder is not None and _the_old_hubs(holder):
        return None
    return holder


def _refuse_if_trashing(sid: str | None) -> None:
    """Raise if session *sid* is being sent to the Recycle Bin by a move
    (_trashing_sids): a runtime must not open it meanwhile."""
    if sid and sid in _trashing_sids:
        raise RuntimeError(
            "that session is being sent to the Recycle Bin, having been "
            "moved -- open its copy instead")


async def _create_runtime(
    *,
    cwd: str | None = None,
    resume: str | None = None,
    no_continue: bool = False,
    model: str | None = None,
    effort: str | None = None,
    config_dir: str | None = None,
    bell_on: str | None = None,
    thinking: str | None = None,
    session_note: str | None = None,
    cli_path: str | None = None,
    agent_name: str | None = None,
    agent_labels: dict[str, str] | None = None,
    initial_prompt: str | None = None,
    resume_interrupted_turn: bool | None = None,
    api_key: str | None = None,
    compact_at: int | None = None,
    auto_compact: bool | None = None,
    seed_id: str | None = None,
    resume_after_limit: bool | None = None,
    session_options: dict[str, bool] | None = None,
    unkept_settings: dict[str, str] | None = None,
) -> SessionRuntime:
    """Spin up a fresh live session runtime (config clone + state + bridge).

    * ``resume`` — resume a specific on-disk session id (implies no auto-continue).
    * ``no_continue`` — start empty (a brand-new session).
    * ``model`` / ``effort`` — the model and effort the launch gives this
      session, ``"auto"`` for none: its own (``state.give_setting``), over
      what it kept from before (``_sync_session_settings``).  None: what it
      kept, else the hub's.
    * ``bell_on`` — the bell set the launch gives this session, as ``--bell``
      takes it (``"none"`` for none): its own, like ``model``, over what it
      kept.  None: what it kept, else the hub's.
    * ``thinking`` — ``"on"`` or ``"off"``: extended thinking, as a session
      it is opened from had it (``/thinking``), its own likewise.  Anything
      else: what it kept, else the hub's.
    * ``config_dir`` — ``CLAUDE_CONFIG_DIR`` override for cross-account sessions.
    * ``agent_name`` / ``agent_labels`` — this session's explicit name and
      labels (``--agent-name`` / ``--agent-label`` from the launch that asked
      for it).  Never inherited from the hub.
    * ``session_note`` — one-shot note prepended to this session's next prompt
      (``SDKBridge._with_session_note``).  Used by ``/move`` to tell a copy
      that it moved.  Never inherited from the hub.
    * ``initial_prompt`` — the ``--initial-prompt`` of the launch that asked
      for this session, queued for it once it connects.  Never inherited from
      the hub either.
    * ``resume_interrupted_turn`` — whether opening the session finishes a
      turn its last process cut off.  None keeps the hub's setting.  ``/move``
      passes True: the move itself cut that turn, and the copy carries on.
    * ``resume_after_limit`` — whether a usage limit that stops the session is
      followed by a resume once it resets (``--resume-after-limit``).  None
      keeps the hub's setting.  ``/move`` passes the original's, and the
      reopen of a session that was waiting on a limit passes True.
    * ``session_options`` — the session's own on/off options
      (``config.SESSION_OPTIONS``) the launch gave, by name; one it leaves
      out keeps the hub's setting.  ``/move`` passes all of the original's.
    * ``unkept_settings`` — a model, effort or thinking (by name, as said)
      the session runs on in place of the hub's, but not as its own: what
      it kept by its id wins, as does what this launch gives it, and nothing
      is kept of these (``state.put_setting``).  What a limit
      record from before the per-session store says it ran on, which may
      have been the hub's then (``limit_resume.SETTINGS_BEFORE_THE_STORE``).
    * ``api_key`` — this session's own API key (the launch's
      ``ANTHROPIC_API_KEY``).  Without one, a session the hub remembers a
      key for (``_session_api_keys``) gets that; a launch without a key has
      made the hub forget it first.  Never inherited from the hub.
    * ``compact_at`` / ``auto_compact`` — the auto-compact threshold and
      switch the launch gave this session (``--compact-at``,
      ``--auto-compact``/``--no-compact``), set on its State.  None: not
      given, so what the session kept from before (``_sync_session_settings``),
      else auto-compact off at the default for its model, which leaves the
      CLI to compact at its own default.
    * ``seed_id`` — the on-disk session to open, when the caller has already
      decided it from the arguments above: the launch API, which has checked
      that session's name, must open that session and not whichever one is
      most recent by now.  None: decided here, the same way.
    * otherwise — continue the most recent session in *cwd*.

    Registers the runtime, starts its bridge, and refreshes the lobby.
    """
    for sid in (resume, seed_id):
        _refuse_if_trashing(sid)
    assert config is not None
    resolved_cwd = (
        str(Path(cwd).resolve(strict=False)) if cwd else config.cwd
    )
    # ``resolve(strict=False)`` will happily invent a path rather than fail: on
    # Windows it anchors a POSIX-looking absolute path to the current drive, so
    # "/mnt/d/mypage/inhahe.com" becomes "D:\mnt\d\mypage\inhahe.com".  Handed
    # to the SDK that is only ever seen as "[WinError 267] The directory name is
    # invalid" — an error that doesn't even name the directory — retried ten
    # times.  Refuse it here, where both the requested and resolved forms are
    # still in hand and the caller can fall back to its own server.
    if not Path(resolved_cwd).is_dir():
        detail = repr(resolved_cwd)
        if cwd and str(Path(cwd)) != resolved_cwd:
            detail = f"{cwd!r} (resolved to {resolved_cwd!r})"
        raise NotADirectoryError(
            f"working directory {detail} does not exist on this host "
            f"({_path_namespace()})"
        )
    overrides: dict[str, Any] = {
        "cwd": resolved_cwd,
        "resume": resume,
        "no_continue": no_continue or bool(resume),
        "copy": False,
    }
    if model:
        overrides["model"] = model
    if effort:
        overrides["effort"] = effort
    if config_dir:
        overrides["config_dir"] = config_dir
    if thinking in ("on", "off"):
        overrides["no_thinking"] = thinking == "off"
    # A launch's one-shot inputs are set every time, never inherited.
    # ``config`` is the *hub's*, and the hub's --initial-prompt and
    # --session-note were for the one session the hub's own launch opened.
    # Inherited, every session opened afterwards -- from the lobby, by
    # another launch, by /move -- was sent the hub's launch prompt as soon as
    # it connected.  Reported 2026-09-27: a session opened with no
    # --initial-prompt started working by itself, on another launch's prompt.
    overrides["session_note"] = session_note or None
    overrides["initial_prompt"] = (
        initial_prompt if initial_prompt and initial_prompt.strip() else None)
    if resume_interrupted_turn is not None:
        overrides["resume_interrupted_turn"] = bool(resume_interrupted_turn)
    if resume_after_limit is not None:
        overrides["resume_after_limit"] = bool(resume_after_limit)
    overrides.update(session_options or {})
    # Per-session CLI. Lets one session run a newer Claude Code (for a model
    # the bundled one refuses) while everything else stays on the bundled
    # binary -- which matters when the newer CLI is `latest` rather than
    # `stable`.
    if cli_path:
        overrides["cli_path"] = cli_path
    # Set every time, never inherited.  ``config`` is the *hub's*, so a name
    # the hub was launched with belongs to the one session that launch opened;
    # copying it into every session opened afterwards gave them all one
    # identity -- one inbox, one halt state -- and one ListAgents name.
    overrides["agent_name"] = (agent_name or "").strip() or None
    # Labels the same way: the hub's --agent-label lane=b is not every
    # session's lane.
    overrides["agent_labels"] = dict(agent_labels or {})

    # Decide which on-disk session (if any) seeds this runtime: in the
    # session's own account, whose config dir holds its session files.
    # Decided before the config is: a session reopened keeps the key it had.
    if seed_id is None:
        seed_id = _session_to_open(resume, resolved_cwd, config_dir,
                                   continue_recent=not no_continue)
        # "The most recent in cwd" may be one a move is deleting.
        _refuse_if_trashing(seed_id)
    # Set every time, never inherited, like the name: the hub's config is its
    # launch's session's, and that launch's key is that session's alone.
    overrides["api_key"] = _session_key(seed_id, api_key)
    # Compaction: the Config's is the default, set every time like the name --
    # the hub's --compact-at and --auto-compact were its own launch's, for its
    # session: the threshold for this session's model, and auto-compact off,
    # which leaves the CLI to compact at its own default, near the context
    # limit.  What this launch gives goes on the State below, as the
    # session's own, and what the session kept from before joins it before
    # its CLI starts (``_sync_session_settings``).
    overrides["compact_at"] = default_compact_at(model or config.model)
    overrides["auto_compact"] = False
    overrides["compact_at_given"] = overrides["auto_compact_given"] = False
    cfg = dataclasses.replace(config, **overrides)
    # The state reads the account details from the session's own config dir
    # (cfg.config_dir), not the hub's: a cross-account session shows its own
    # account's email and plan.
    st = init_state_from_config(cfg)
    if compact_at:
        st._compact_at = compact_at  # type: ignore[attr-defined]
    if auto_compact is not None:
        st._auto_compact = auto_compact  # type: ignore[attr-defined]
    # What an old limit record says it ran on is run on, but is not its own:
    # what it kept, or this launch gives it, goes over it.
    for name, value in (unkept_settings or {}).items():
        if name in OWN_SETTINGS and value and (name != "thinking" or value in ("on", "off")):
            put_setting(st, name, value)
    # The model, effort, thinking and bell set this launch gives the session
    # are its own likewise, over what it kept, which joins them the same way.
    for name, value in (("model", model), ("effort", effort), ("thinking", thinking),
                        ("bell_on", bell_on)):
        if value and (name != "thinking" or value in ("on", "off")):
            give_setting(st, name, value)
    rt = SessionRuntime(config=cfg, state=st)
    runtimes[rt.rid] = rt

    br = _new_bridge(cfg, st, rt.broadcast)
    rt.bridge = br

    if seed_id:
        st.session_id = seed_id
        br._initial_resume_id = seed_id
    # After the seeding above, never before: st.session_id is what selects
    # the queue.  ``no_continue`` leaves it None, which is precisely the
    # "start fresh" case that must not inherit an older session's pending
    # prompt -- a restored prompt is *sent*, not merely shown (connect()
    # ends by poking the worker), so inheriting one silently re-runs work.
    _attach_queue_persistence(st, cfg.cwd, cfg.config_dir)

    if seed_id:
        # Read the display title in the background.  Scanning the session's
        # JSONL (which can be hundreds of MB — a 276 MB file takes ~2.7s) would
        # block the event loop right here, delaying this tab's attach + history
        # AND freezing every other tab and the status ticker.  The title isn't
        # needed to render history or interact, so fetch it off the hot path and
        # push a status_update + lobby refresh once it's known.
        asyncio.create_task(
            _load_runtime_title(rt, seed_id, config_dir),
            name=f"title-{rt.rid}",
        )

    # So the first status a tab is sent shows its account's limit.  Never
    # the reason a session does not open.
    try:
        _refresh_account_limits()
    except Exception:
        log.exception("account limits refresh error")
    await br.start()
    log.info("runtime %s started (cwd=%s, resume=%s, %s)",
             rt.rid, resolved_cwd, seed_id,
             "on an API key of its own" if cfg.api_key else "no API key of its own")
    await _push_session_list()   # lobby tabs see the new session appear
    return rt


async def _load_runtime_title(
    rt: SessionRuntime, sid: str, config_dir: str | None
) -> None:
    """Read a runtime's session title off the event loop and publish it.

    Called as a background task from ``_create_runtime`` so the (potentially
    multi-second) JSONL scan never blocks attach/history.  Pushes a fresh
    status_update to the runtime's viewers and refreshes the lobby once known.
    """
    try:
        title = await asyncio.to_thread(read_session_title, sid, config_dir)
    except Exception:
        log.debug("background title read failed for %s", sid, exc_info=True)
        return
    if not title:
        return
    st, cfg = rt.state, rt.config
    if st is None or cfg is None:
        return
    # Don't clobber a title the user set via /rename (or one the SDK-init path
    # already resolved) while we were reading.
    if st.pending_rename or st.session_title:
        return
    st.session_title = title
    try:
        await rt.broadcast(_status_snapshot(st, cfg))
        await _push_session_list()
    except Exception:
        log.debug("title publish failed for %s", sid, exc_info=True)


#: Why each recently torn-down runtime went away, newest last.  A stale tab
#: reconnecting used to be told "the server was restarted (or the session was
#: closed)" -- a guess, and in the reported case both halves were wrong: the hub
#: had been up for days and the user had closed nothing.  The session had been
#: reaped for being idle.  Bounded because this is a courtesy for reconnecting
#: tabs, not a log; the log is the log.
_teardown_reasons: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_TEARDOWN_MEMORY = 32


def _record_teardown(rt: SessionRuntime, reason: str) -> None:
    """Remember why *rt* went away, so its tabs can be told."""
    st = getattr(rt, "state", None)
    _teardown_reasons[rt.rid] = {
        "reason": reason,
        "at": time.time(),
        "title": (getattr(st, "session_title", None)
                  or getattr(st, "session_id", None) or rt.rid),
    }
    while len(_teardown_reasons) > _TEARDOWN_MEMORY:
        _teardown_reasons.popitem(last=False)


def _describe_missing_rid(rid: str) -> str:
    """The banner for a tab whose runtime is gone.

    Says what actually happened when we know, and only falls back to the old
    guess when we genuinely do not -- a hub restart, a reboot that restored old
    tabs, a rid from a different hub.
    """
    rec = _teardown_reasons.get(rid)
    if rec is None:
        return ("This tab's session is no longer running — the server was "
                "restarted (or the session was closed) since the tab was "
                "opened. Pick a session below to continue.")
    when = datetime.datetime.fromtimestamp(rec["at"]).strftime("%Y-%m-%d %H:%M")
    return (f"This tab's session ({rec['title']}) {rec['reason']} at {when}. "
            f"Its conversation is safe — reopen it from the list below to "
            f"carry on.")


#: How long a restored-but-overdue wakeup waits before firing, so the hub
#: finishes coming up (and its tabs connect) before a turn starts by itself.
WAKEUP_RESTORE_SETTLE_S = 20.0


async def _resurrect_scheduled_wakeups() -> None:
    """Bring back sessions that had a loop scheduled when the hub last died.

    **The riskiest thing the hub does, deliberately.**  It starts CLI processes
    and, shortly after, runs turns in them, with nobody necessarily watching.
    That is the point -- asked whether loops are attended, the answer was "i
    guess my loops are mostly unattended", and a schedule that only resumes
    when you next open the session would be decoration for a loop whose whole
    purpose is running while you sleep.

    Every restraint lives in :mod:`wakeup_store`: a record is session-scoped
    and must match its own slot, expires, and may only fire late by its own
    cadence.  This function adds the two that need the hub's view: it never
    opens a second runtime on a session that is *already* running (it re-arms
    the loop in the one that is -- see :func:`_rearm_live_wakeup`), and it
    stops after ``MAX_RESURRECT`` so a boot cannot spawn an unbounded number of
    CLIs on a machine that has exhausted its commit limit before.

    A ``PAUSED`` record -- one that went stale while the hub was down -- is
    deliberately left on disk and *not* run: charging ahead on a plan from
    eight hours ago is the outcome this whole path is written to avoid.  The
    session says so when it is next opened (``SDKBridge._wakeup_on_open``),
    and ``/loop on`` starts the loop again from there.
    """
    try:
        # In a worker thread, where a record Windows refuses for a moment is
        # waited for (record_store._read); on the loop it is tried once.
        records = await asyncio.to_thread(
            lambda: list(wakeup_store.iter_pending_wakeups()))
    except Exception:
        log.exception("wakeup restore: could not read the records")
        return
    if not records:
        return

    live = {
        getattr(getattr(rt, "state", None), "session_id", None): rt
        for rt in runtimes.values()
    }
    revived = 0
    for rec in records:
        sid = rec.get("session_id")
        plan = wakeup_store.plan_restore(rec)
        if plan.action == wakeup_store.DISCARD:
            log.info("wakeup restore: dropping %s — %s",
                     (sid or "?")[:8], plan.reason)
            wakeup_store.clear_wakeup(rec.get("cwd", ""), sid)
            continue
        live_rt = live.get(sid) if sid else None
        if plan.action == wakeup_store.PAUSED:
            log.warning("wakeup restore: %s is paused (%s)", (sid or "?")[:8],
                        plan.reason)
            _pause_restored_loop(rec, plan.reason, live_rt)
            continue
        if live_rt is not None:
            # Already open -- in practice the primary, which the launch itself
            # resumed.  Never a second runtime (two bridges on one
            # conversation), but not skipped either: that dropped the primary's
            # loop on every restart.  Opens no CLI, so it is not capped.
            await _rearm_live_wakeup(live_rt, rec)
            continue
        if revived >= wakeup_store.MAX_RESURRECT:
            why = (f"not reopened: this hub's start had reopened "
                   f"{revived} sessions for their loops, its most")
            log.warning("wakeup restore: %s is paused (%s)", (sid or "?")[:8], why)
            _pause_restored_loop(rec, why)
            continue
        try:
            rt = await _create_runtime(
                cwd=rec["cwd"], resume=sid,
                config_dir=rec.get("config_dir") or None,
            )
        except Exception:
            log.exception("wakeup restore: could not reopen %s", (sid or "?")[:8])
            continue
        revived += 1
        delay = max(0.0, plan.delay) if plan.action == wakeup_store.ARM \
            else WAKEUP_RESTORE_SETTLE_S
        log.warning(
            "wakeup restore: reopened %s as %s and re-armed for %.0fs (%s)",
            (sid or "?")[:8], rt.rid, delay, plan.reason)
        _rearm_restored_wakeup(rt, rec, delay, plan)


#: How long the restore waits for the primary session's bridge, which is built
#: off the startup path (the import behind it is slow on a cold or HDD start).
LIVE_BRIDGE_WAIT_S = 120.0


async def _rearm_live_wakeup(rt: SessionRuntime, rec: dict) -> None:
    """Restore *rec*'s loop in a session that is already running.

    In practice that is the primary: a restart relaunches it itself
    (``--resume``), so the restore always finds it open.  Its bridge is built
    in ``_deferred_bridge_startup``, which may not have finished, so wait for
    it -- and then decide again, because the wait took time and an ``ARM``
    can have become a ``FIRE`` meanwhile.
    """
    if getattr(rt, "bridge", None) is None and rt is _default_runtime:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(_bridge_ready.wait(), LIVE_BRIDGE_WAIT_S)
    sid = (rec.get("session_id") or "?")[:8]
    if getattr(getattr(rt, "state", None), "wakeup_at", None) is not None:
        # It has armed a loop of its own since it opened, which is fresher.
        log.info("wakeup restore: %s already has a loop armed — keeping it", sid)
        return
    plan = wakeup_store.plan_restore(rec)
    if plan.action == wakeup_store.PAUSED:
        # Late by now, the wait for its bridge included.
        log.warning("wakeup restore: %s is paused (%s)", sid, plan.reason)
        _pause_restored_loop(rec, plan.reason, rt)
        return
    if plan.action != wakeup_store.ARM and plan.action != wakeup_store.FIRE:
        log.warning("wakeup restore: %s is %s", sid, plan.reason)
        return
    delay = max(0.0, plan.delay) if plan.action == wakeup_store.ARM \
        else WAKEUP_RESTORE_SETTLE_S
    log.warning("wakeup restore: %s is already open as %s — re-armed its loop "
                "for %.0fs (%s)", sid, getattr(rt, "rid", "?"), delay, plan.reason)
    _rearm_restored_wakeup(rt, rec, delay, plan, reopened=False)


def _pause_restored_loop(rec: dict, why: str,
                         live_rt: SessionRuntime | None = None) -> None:
    """Leave *rec*'s loop paused, for *why*: marked so on disk, unless it is
    already (wakeup_store.mark_paused), and never run.  Its session says so
    as it is next opened (SDKBridge._wakeup_on_open), or now if it is open
    already (*live_rt*), whose open has looked.  Nothing, if the record is
    no longer the one read -- a session armed a loop since, or ended it."""
    if not rec.get("paused") and not wakeup_store.mark_paused(rec, why):
        log.info("wakeup restore: %s's record changed meanwhile — left as it is",
                 (rec.get("session_id") or "?")[:8])
        return
    br = getattr(live_rt, "bridge", None)
    if br is not None:
        asyncio.create_task(br.announce_paused_loop({**rec, "paused": why}),
                            name=f"wakeup-paused-notice-{live_rt.rid}")


def _rearm_restored_wakeup(rt: SessionRuntime, rec: dict, delay: float,
                           plan: "wakeup_store.Plan", *,
                           reopened: bool = True) -> None:
    """Re-arm a restored wakeup once its bridge is ready, and say so.

    Announced in the session rather than only logged: a turn that starts by
    itself, in a session the user did not open, with no explanation, is the
    shape of every "why is it doing that?" report this project has collected.
    *reopened* is False for a session that was already open, which must not
    be told it was reopened automatically.
    """
    br = getattr(rt, "bridge", None)
    if br is None:
        log.warning("wakeup restore: %s has no bridge — cannot re-arm", rt.rid)
        return
    try:
        br._arm_wakeup(delay, rec["prompt"])
    except Exception:
        log.exception("wakeup restore: re-arming %s failed", rt.rid)
        return
    message = (f"This session's scheduled loop survived a hub restart and was "
               f"restored ({plan.reason}).")
    if reopened:
        message += (" It was reopened automatically because it had work "
                    "scheduled — nobody typed anything here.")
    asyncio.create_task(rt.broadcast({
        "type": "system_msg",
        "subtype": "info",
        "data": {"message": message},
    }), name=f"wakeup-restore-notice-{rt.rid}")


# ---------------------------------------------------------------------------
# Sessions waiting on a usage limit (--resume-after-limit)
# ---------------------------------------------------------------------------
#
# A session stopped by a usage limit waits for the reset in its own bridge
# (SDKBridge._arm_limit_resume).  This covers it not being open when it comes
# due: closed by the idle teardown, which does not keep a CLI running for the
# hours or days a limit can last, or by the hub going down.  The record
# (limit_resume.py) says which session and when; the hub reopens it then, and
# its bridge reads the transcript to decide whether anything is left to do.

#: The pending reopen for each session id, at most one.
_limit_reopen_tasks: dict[str, asyncio.Task] = {}
#: Reopens go one at a time, this far apart: every session on an account
#: comes due at the same moment, and each is a CLI and a transcript load.
LIMIT_REOPEN_STAGGER_S = 10.0
_limit_reopen_lock: asyncio.Lock | None = None
#: How many sessions reopened for a limit resume may be open at once, and how
#: long one past that waits for a place.  The wakeup restore's MAX_RESURRECT
#: for the same reason -- this machine has run out of commit before -- but a
#: wait, not a cap: every one of them was asked to carry on.
LIMIT_REOPEN_MAX_OPEN = 6
LIMIT_REOPEN_WAIT_S = 300.0
#: The runtimes the hub reopened for a limit resume.  One counts while no
#: tab is on it, until the idle timer closes it once its work is done.
_limit_reopened: set[str] = set()


def _schedule_limit_reopen(rec: dict, *, delay: float | None = None) -> None:
    """Reopen *rec*'s session when it comes due -- or in *delay* seconds --
    unless the record says it should not be (limit_resume.plan_reopen), when
    the record is dropped."""
    sid = rec.get("session_id") or ""
    plan = limit_resume.plan_reopen(rec)
    if not plan.reopen:
        log.info("limit reopen: dropping %s — %s", sid[:8], plan.reason)
        limit_resume.clear(rec.get("cwd", ""), sid)
        return
    old = _limit_reopen_tasks.pop(sid, None)
    if old is not None and not old.done() and old is not asyncio.current_task():
        old.cancel()
    wait = plan.delay if delay is None else delay
    _limit_reopen_tasks[sid] = asyncio.create_task(
        _reopen_for_limit(rec, wait), name=f"limit-reopen-{sid[:8]}")
    log.info("limit reopen: %s scheduled in %.0fs (%s)", sid[:8], wait, plan.reason)


async def _reopen_for_limit(rec: dict, delay: float) -> None:
    """Wait *delay* seconds, then open *rec*'s session if it is still
    waiting and not open already, with the settings it ran with.  The bridge
    does the rest on connect."""
    global _limit_reopen_lock
    sid = rec["session_id"]
    try:
        await asyncio.sleep(delay)
        if _limit_reopen_lock is None:
            _limit_reopen_lock = asyncio.Lock()
        async with _limit_reopen_lock:
            # Read again: since it was scheduled the session may have been
            # resumed, cancelled, opened by someone, or put off.  In a worker
            # thread, which waits out a moment's refusal (record_store._read):
            # what may change the record meanwhile is only a bridge of the
            # session's, and an open one is found just below.
            now_rec = await asyncio.to_thread(limit_resume.load, rec["cwd"], sid)
            if now_rec is None:
                return
            if _live_runtime_for(sid) is not None:
                log.info("limit reopen: %s is open already — its bridge has it",
                         sid[:8])
                return
            if now_rec["due_at"] > time.time() + 1:
                _schedule_limit_reopen(now_rec)
                return
            _limit_reopened.intersection_update(runtimes)
            # One somebody has opened a tab on is theirs now, and no longer
            # takes a place.
            headless = [r for r in _limit_reopened if not runtimes[r].clients]
            if len(headless) >= LIMIT_REOPEN_MAX_OPEN:
                log.info("limit reopen: %d sessions reopened for a limit are "
                         "still open — %s waits", len(headless), sid[:8])
                _schedule_limit_reopen(now_rec, delay=LIMIT_REOPEN_WAIT_S)
                return
            # Counted before it opens: a session that cannot connect never
            # schedules its resume, which is what writes a fresh record.
            limit_resume.note_reopened(now_rec)
            rt = await _create_runtime(
                cwd=now_rec["cwd"], resume=sid,
                config_dir=now_rec.get("config_dir") or None,
                **{name: now_rec.get(name) for name in limit_resume.SETTINGS},
                unkept_settings={name: now_rec[name] for name in
                                 limit_resume.SETTINGS_BEFORE_THE_STORE
                                 if now_rec.get(name)},
                resume_after_limit=True,
                session_options=_session_options(now_rec.get("session_options")))
            _limit_reopened.add(rt.rid)
            log.warning("limit reopen: reopened %s as %s to resume it after "
                        "its usage limit", sid[:8], rt.rid)
            # Nobody is watching it, so it closes again once it is done.
            _maybe_start_idle_timer(rt)
            await asyncio.sleep(LIMIT_REOPEN_STAGGER_S)
    except asyncio.CancelledError:
        return
    except Exception:
        log.exception("limit reopen: could not reopen %s", sid[:8])
    finally:
        if _limit_reopen_tasks.get(sid) is asyncio.current_task():
            _limit_reopen_tasks.pop(sid, None)


async def _restore_limit_resumes() -> None:
    """At the hub's start: schedule every session that was waiting on a usage
    limit when the hub last went down.  The primary, which the start resumes
    itself, is found open when it comes due, and its bridge has it."""
    try:
        # In a worker thread, which waits out a moment's refusal
        # (record_store._read).
        records = await asyncio.to_thread(lambda: list(limit_resume.iter_records()))
    except Exception:
        log.exception("limit reopen: could not read the records")
        return
    for rec in records:
        try:
            _schedule_limit_reopen(rec)
        except Exception:
            log.exception("limit reopen: could not schedule %s",
                          (rec.get("session_id") or "?")[:8])


async def _teardown_runtime(rt: SessionRuntime, *, force: bool = False,
                            reason: str = "was closed",
                            viewer_message: str | None = None,
                            idle: bool = False) -> None:
    """Stop a runtime's bridge and drop it from the registry.

    *idle* is the idle timer's teardown, which keeps a resume waiting on a
    usage limit for the hub to reopen the session when it is due
    (``SDKBridge.stop``, ``_schedule_limit_reopen``).

    The default runtime is the process's primary session and is never torn
    down by the *automatic* paths (the idle timer) — the server-level
    auto-shutdown handles the whole-process case.

    ``force=True`` is the user explicitly closing a session from the lobby, and
    that does apply to the primary session too.  Refusing there would make the
    close button useless in exactly the common case — a hub launched in one
    folder, hosting one session, which is the session you want to stop.  So the
    primary is instead **demoted**: the hub carries on with no primary, which
    every ``_default_runtime`` consumer already handles (they all guard for
    ``None``), and the two legacy module-level shadows of it are cleared with
    it so nothing is left pointing at a stopped session's state or bridge.

    A forced close can also happen while tabs are watching, so their viewers
    are sent back to the lobby *before* the bridge is stopped: shutting a CLI
    down can take seconds, and a tab left staring at a session that no longer
    exists (still able to type into it) is the worse failure.
    """
    global _default_runtime, state, bridge
    if rt is _default_runtime and not force:
        return
    if runtimes.get(rt.rid) is not rt:
        return  # already gone
    # A tab that reconnects later is owed the reason.  Placed here rather than
    # at the end only for readability: the state it reads survives the whole
    # function, so the position is not load-bearing.
    _record_teardown(rt, reason)
    # Opened again while the hub runs, the session keeps its key.
    _remember_session_key(rt)
    runtimes.pop(rt.rid, None)
    # What it kept on disk was for its State, which goes with it.
    text_store.drop_all(rt.state)
    # Remembered once, above.  A bridge still stopping would otherwise record
    # the key again with the id its last result carries, after a launch
    # without a key had made the hub forget it.
    if rt.bridge is not None:
        rt.bridge.on_session_id = None
    _cancel_idle_timer(rt)
    if rt is _default_runtime:
        _default_runtime = None
        if state is rt.state:
            state = None
        if bridge is rt.bridge:
            bridge = None
    await _evacuate_viewers(rt, viewer_message)
    if rt.bridge is not None:
        try:
            await rt.bridge.stop(idle_teardown=idle)
        except asyncio.CancelledError:
            # Not caught by ``except Exception`` — it is a BaseException — and a
            # task that ends *cancelled* raises no asyncio warning either, so
            # this is the one failure here that would otherwise leave no trace
            # at all.  That silence is what let a self-cancelling teardown leak
            # 19 live CLIs for three weeks.  ``stop()`` is shielded, so the
            # teardown itself still completes; we just say so and propagate.
            log.warning("teardown of runtime %s was cancelled at bridge.stop() "
                        "— shutdown continues in the background", rt.rid)
            raise
        except Exception:
            log.warning("error stopping bridge for runtime %s",
                        rt.rid, exc_info=True)
    log.info("runtime %s torn down", rt.rid)
    await _push_session_list()


async def _evacuate_viewers(rt: SessionRuntime,
                            message: str | None = None) -> None:
    """Send every tab viewing *rt* back to the lobby, and say why.

    *message* replaces the generic "That session was closed" where there is
    something better to say -- a ``/move`` names where the session went.

    Called from ``_teardown_runtime`` once the runtime has already been popped
    from ``runtimes``, so the session list these tabs receive no longer lists
    it.  The idle path never has viewers to move, so in practice this is the
    user-initiated close: the tab that pressed the button (plus any other tab
    on the same session) drops its now-meaningless transcript, leaves landing
    mode, and gets a visible banner instead of silently keeping a chat box
    pointed at a session whose CLI is being killed.
    """
    for ws in list(rt.clients):
        try:
            await send_to(ws, {"type": "clear_screen"})
            await send_to(ws, {
                "type": "session_closed",
                "rid": rt.rid,
                "message": message or (
                    "That session was closed. Pick another below, or "
                    "reopen it from Recent — its history is kept."),
            })
            await _enter_lobby(ws)
        except Exception:
            log.debug("could not return a viewer of %s to the lobby",
                      rt.rid, exc_info=True)
        finally:
            rt.discard_client(ws)


async def close_runtime(rid: str | None) -> dict[str, Any]:
    """Stop one live session by rid — the lobby's per-session close button.

    Distinct from ``/api/shutdown`` (which kills the whole process and every
    session with it): this stops exactly one session's CLI and leaves the hub
    serving the rest.  The session's JSONL is untouched, so the session can be
    reopened later from the lobby's Recent list.
    """
    rt = _runtime_by_rid(rid) if rid else None
    if rt is None:
        return {"ok": False, "error": "no such session"}
    title = (getattr(rt.state, "session_title", None)
             or getattr(rt.state, "session_id", None) or rt.rid)
    log.info("runtime %s (%s) closed on request", rt.rid, title)
    await _teardown_runtime(rt, force=True,
                            reason="was closed from the session list")
    return {"ok": True, "rid": rt.rid, "title": title}


#: Sockets whose client looks like a phone or tablet.  Recorded at accept from
#: the upgrade request's User-Agent, **not** asked of the page: the fact is
#: needed at the moment the socket *dies*, which on a sleeping phone is exactly
#: when the page is no longer running to be asked.
_mobile_ws: set[Any] = set()

#: Messages this hub understands that an older one would answer with
#: "unknown message type" in the chat, and requests an older one has no
#: route for; the page sends them only if listed in ``attached``.
#: ``dismiss-finished``: ``POST /api/bg/dismiss-finished``, which the page's
#: background panel offers only on a hub that takes it.  ``agent-texts``:
#: the hub sends a background agent's texts as its row shows them, and gives
#: them whole on asking (``POST /api/text/page`` and ``/api/text/whole``, kind
#: ``agent``); a page keeps all it is sent from a hub that does not.
#: ``seen``: the hub keeps which of an agent's texts have been on screen
#: (``POST /api/bg/seen``), and refuses a dismissal that would throw away
#: unseen ones unless told it is confirmed.
HUB_HEARS = ["visibility", "leaving", "dismiss-finished", "agent-texts", "seen"]

#: Sockets whose page says "leaving" when it really goes (closed, reloaded,
#: navigated away).  Declared by ``?bye=1`` on the connection URL, so it is
#: known from the moment the socket opens, even when the page is frozen again
#: before it can send anything.  For these, any other ending is a tab the
#: browser put to sleep (_note_how_it_ended).
_says_bye_ws: set[Any] = set()

#: Sockets whose page has said "leaving".
_leaving_ws: set[Any] = set()

#: Sockets whose page last said it was hidden -- a background tab.
_hidden_ws: set[Any] = set()

#: Sockets that ended the way a tab the browser put to sleep ends: hidden, and
#: gone without a close (``_note_how_it_ended``).  The idle timer treats them
#: like a phone.
_asleep_ws: set[Any] = set()

#: Mirrors `lobby.js`'s `_isMobile()` regex, deliberately.  The two decide the
#: same thing about the same client and disagreeing would be worse than either
#: being wrong.  Known blind spot, shared with the frontend: iPadOS Safari
#: reports a desktop UA by default, so an iPad is treated as a desktop.
_MOBILE_UA_RE = re.compile(
    r"Android|iPhone|iPad|iPod|Mobile|Silk|Kindle|BlackBerry|Opera Mini|IEMobile",
    re.I,
)


def _ws_looks_mobile(ws: Any) -> bool:
    """Best-effort: is this socket's client a device that sleeps?

    Never raises — a missing or unreadable header just means "assume desktop",
    which is the conservative answer (the session is still reaped on the
    ordinary clock rather than living forever).
    """
    try:
        ua = ws.headers.get("user-agent") or ""
    except Exception:
        return False
    return bool(_MOBILE_UA_RE.search(ua))


def _cancel_idle_timer(rt: SessionRuntime) -> None:
    """Cancel a runtime's pending idle-teardown timer, if any.

    **Never cancels the calling task.** ``rt.idle_timer`` is the task running
    ``_idle_teardown_after`` → ``_teardown_runtime`` → *here*, so an
    unconditional cancel fires a ``CancelledError`` into the teardown it is
    part of. That lands at the next await — ``await rt.bridge.stop()`` —
    abandoning the bridge half-way through shutdown, before it ever reaches
    ``disconnect()``. The ``claude.exe`` is then never terminated, while the
    runtime has *already* been dropped from ``runtimes``: an invisible live
    agent, still resumed on its session, that the launch-time duplicate check
    can no longer see. A hub up for one day accumulated 19 of them, several
    resuming the same session file.

    It left no trace, which is why it survived three weeks: ``CancelledError``
    is not an ``Exception``, so the ``except Exception`` in ``_teardown_runtime``
    logged nothing, and a task that ends *cancelled* (rather than failed) draws
    no "Task exception was never retrieved" from asyncio either. The only
    symptom was a "tearing down" line with no matching "torn down".
    """
    timer = rt.idle_timer
    rt.idle_timer = None
    rt.idle_deadline = None
    # `idle_mobile` is deliberately *not* reset here.  Its only reader is the
    # `departing is None` branch of `_maybe_start_idle_timer`, which runs only
    # from a deferral -- i.e. only after an arm that just wrote it.  A reset
    # would be code no test could distinguish from its absence, which a sweep
    # duly proved.
    if timer is None:
        return
    try:
        current = asyncio.current_task()
    except RuntimeError:      # no running loop — nothing can be self-cancelled
        current = None
    if timer is not current:
        timer.cancel()


def _maybe_start_idle_timer(rt: SessionRuntime,
                            departing: WebSocket | None = None) -> None:
    """Start the idle-teardown countdown for a viewer-less runtime.

    No-op for the default runtime (never idle-torn-down), for runtimes that
    still have viewers, for runtimes that are no longer registered, or when
    idle teardown is disabled (timeout <= 0).

    The "no longer registered" case is not hypothetical: closing a session
    evacuates its viewers via ``_enter_lobby``, which arms the idle timer of
    the runtime each tab is leaving — the one being torn down.  Arming a
    countdown to tear down something already torn down would leave a live task
    holding a reference to a dead runtime, and log a second "tearing down" for
    a session the user has already closed.

    **A phone going to sleep is not a viewer leaving.**  When the last socket
    to go was a mobile one, the countdown uses ``--mobile-idle-timeout``
    instead, which defaults to *never*.  Phones suspend their browser within
    a minute or two of the screen locking, so the ordinary 5-minute clock
    reaps a session its only viewer is still using — they unlock the phone,
    the tab reconnects (``app.js`` does that on ``visibilitychange``), and the
    session it reconnects to is gone.  "No socket is open" is a bad proxy for
    "nobody is watching" on a device that closes sockets to save battery.
    """
    if rt is _default_runtime or rt.clients:
        return
    if runtimes.get(rt.rid) is not rt:
        return
    # `departing is None` is the re-arm after a deferral, which must keep the
    # grace it was armed with rather than quietly dropping to the short one.
    # A background tab the browser killed is the same case as a phone: a
    # viewer asleep, not gone (_note_how_it_ended).
    mobile = (rt.idle_mobile if departing is None
              else departing in _mobile_ws or departing in _asleep_ws)
    if mobile:
        timeout = int(getattr(config, "mobile_idle_timeout", 0) or 0
                      if config else 0)
    else:
        timeout = getattr(config, "session_idle_timeout", 300) if config else 300
    if timeout <= 0:
        if mobile:
            log.info("runtime %s: last viewer was put to sleep by its browser "
                     "(a phone, or a background tab) — no idle teardown",
                     rt.rid)
        return
    _cancel_idle_timer(rt)
    rt.idle_mobile = mobile
    rt.idle_deadline = time.time() + timeout
    rt.idle_timer = asyncio.create_task(
        _idle_teardown_after(rt, timeout), name=f"idle-{rt.rid}",
    )


#: How many idle passes in a row a viewer-less session that is connecting is
#: given before it is closed like any other.
IDLE_CONNECTING_DEFERS = 2


async def _idle_teardown_after(rt: SessionRuntime, timeout: int) -> None:
    """Wait out the idle grace period, then tear the runtime down.

    **A session that is working is not idle.**  The timer only ever meant "no
    socket is open", so a turn started and then left to run — close the tab,
    lock the phone — was killed mid-edit five minutes later, along with any
    background tasks it had spawned.  That is the opposite of what a
    server-side agent is for: you close the tab *because* it keeps working.
    So a busy runtime re-arms instead of tearing down, and is reaped on the
    first pass after it goes quiet.

    Deliberately unbounded, unlike the wakeup deferral: a wakeup that keeps
    landing mid-turn has already failed at its job, whereas a session that
    keeps working is succeeding at its. A genuinely wedged one is still
    closable from the lobby, and the countdown badge shows it is being
    deferred.
    """
    try:
        await asyncio.sleep(timeout)
    except asyncio.CancelledError:
        return
    if rt.clients or runtimes.get(rt.rid) is not rt:
        return
    st = getattr(rt, "state", None)
    busy = bool(getattr(st, "busy", False)) if st is not None else False
    # Only tasks that are still *doing* something defer a teardown.  The
    # deferral is unbounded by design -- a session that keeps working is
    # succeeding at its job -- which is precisely why a task burning no CPU and
    # writing nothing must not count: it would pin the runtime until the hub
    # died.  See bg_stall.
    bg = len(bg_stall.active_tasks(getattr(st, "background_tasks", None) or {},
                                   now=time.monotonic())) if st is not None else 0
    # **A session with work scheduled is waiting, not idle.**  An autonomous
    # loop between iterations is doing exactly what it was asked to: nothing,
    # until its wakeup fires.  Reaping it there cancels the wakeup outright --
    # ``state.wakeup_at`` lives only in memory -- so the loop stops for good,
    # silently, and the tab reports it days later as "the server was
    # restarted".  Measured 2026-09-18/19: two autonomous-loop sessions killed
    # 95 s and 6 min after arming 1800 s and 1500 s wakeups.
    #
    # Only a wakeup still in the *future* counts.  A stale past timestamp means
    # the wakeup should already have fired, and deferring on it would pin the
    # runtime forever on a schedule nothing will honour.
    wake = getattr(st, "wakeup_at", None) if st is not None else None
    waiting = isinstance(wake, (int, float)) and wake > time.time()
    # A resume after a usage limit is the other way round: one due hours
    # away is better waited for closed (the record reopens the session), but
    # one due before the next look would only close a session to reopen it.
    # And a session still connecting -- a large one reopened for that resume,
    # say -- is about to do something; but only for IDLE_CONNECTING_DEFERS
    # passes, since a connect that cannot succeed (an expired login) with
    # prompts queued retries without end.
    resume_at = getattr(st, "limit_resume_at", None) if st is not None else None
    resuming = (isinstance(resume_at, (int, float))
                and resume_at - time.time() < timeout)
    connecting = bool(getattr(st, "connecting", False)) if st is not None else False
    if connecting:
        rt.idle_connecting_defers = getattr(rt, "idle_connecting_defers", 0) + 1
        connecting = rt.idle_connecting_defers <= IDLE_CONNECTING_DEFERS
    else:
        rt.idle_connecting_defers = 0
    if busy or bg or waiting or resuming or connecting:
        if busy:
            why = "working"
        elif bg:
            why = f"running {bg} background task(s)"
        elif connecting:
            why = "connecting"
        elif resuming:
            why = (f"resuming after a usage limit in "
                   f"{max(0, int(resume_at - time.time()))}s")
        else:
            why = f"waiting on a wakeup in {int(wake - time.time())}s"
        log.info("runtime %s idle for %ds but still %s — deferring teardown",
                 rt.rid, timeout, why)
        rt.idle_timer = None
        _maybe_start_idle_timer(rt, departing=None)
        return
    log.info("runtime %s idle for %ds — tearing down", rt.rid, timeout)
    cwd = getattr(getattr(rt, "config", None), "cwd", None)
    sid = getattr(st, "session_id", None) if st is not None else None
    await _teardown_runtime(
        rt, reason=f"was closed after {timeout // 60} minutes with no tab "
                   f"connected", idle=True)
    # A session waiting on a usage limit's reset is closed rather than kept
    # with a CLI running for hours, and reopened when it is due.  Read in a
    # worker thread, which waits out a moment's refusal (record_store._read).
    rec = await asyncio.to_thread(limit_resume.load, cwd, sid) if cwd and sid else None
    if rec is not None:
        _schedule_limit_reopen(rec)


# ---------------------------------------------------------------------------
# Lazy route registry
# ---------------------------------------------------------------------------
#
# Routes are declared with the lightweight ``@_route(...)`` / ``@_ws_route(...)``
# decorators below, which only *record* the handler (no fastapi import needed).
# ``build_app()`` replays them onto a real FastAPI instance — called only by the
# process that actually serves HTTP (the child / non-detach path), so the
# --detach parent never imports fastapi.

# (method, path, kwargs, handler) for HTTP routes; (path, handler) for WS.
_HTTP_ROUTES: list[tuple[str, str, dict[str, Any], Any]] = []
_WS_ROUTES: list[tuple[str, Any]] = []

# Placeholder; the real FastAPI instance is created by build_app().
app: Any = None


def _route(method: str, path: str, **kwargs: Any):
    """Record an HTTP route without importing fastapi."""
    def deco(fn):
        _check_handler(fn, f"{method.upper()} {path}")
        _HTTP_ROUTES.append((method, path, kwargs, fn))
        return fn
    return deco


def _ws_route(path: str):
    """Record a WebSocket route without importing fastapi."""
    def deco(fn):
        _check_handler(fn, f"WebSocket {path}")
        _WS_ROUTES.append((path, fn))
        return fn
    return deco


def _check_handler(fn: Any, route: str) -> None:
    """Refuse *fn* as *route*'s handler unless it is a public ``async def``.

    Every handler is one, and a helper written between a route's decorator
    and its handler is not -- it is private, and usually not async: the
    decorator then takes the helper, and the route answers every request
    with a validation error for the helper's arguments, silently to a caller
    that ignores the status.
    """
    if fn.__name__.startswith("_") or not inspect.iscoroutinefunction(fn):
        raise TypeError(f"{route} would be handled by {fn.__name__}, which is "
                        "not a public async def: is its decorator above the "
                        "wrong function?")


# ---------------------------------------------------------------------------
# LAN-only authentication middleware
# ---------------------------------------------------------------------------
#
# Connections from private/loopback IPs pass through freely, as --lan-trust
# allows, unless a proxy passed them on.  Connections from public IPs require
# HTTP Basic Auth, once external access is switched on, with the password
# _resolve_external_auth settles on (none blocks ALL external access).  This
# protects the hub from the internet while keeping the LAN workflow
# frictionless.

_LOOPBACK_NETS = [
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
]

_PRIVATE_NETS = [
    *_LOOPBACK_NETS,
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
]

#: The addresses each ``--lan-trust`` level lets in with no password.
_TRUSTED_NETS = {"on": _PRIVATE_NETS, "loopback": _LOOPBACK_NETS, "off": []}

#: Headers a proxy or tunnel adds to a request it passes on, saying whose it
#: is or that it passed it on: RFC 7239's Forwarded, nginx's X-Real-IP, RFC
#: 9110's Via, RFC 8586's CDN-Loop, and the client-address headers of
#: Akamai, Fastly, Azure and others.  A browser that reaches the hub itself
#: sends none of them (_forwarding_header).
_FORWARDING_HEADERS = frozenset({
    b"forwarded", b"via", b"cdn-loop", b"x-real-ip", b"x-client-ip",
    b"x-cluster-client-ip", b"client-ip", b"true-client-ip",
    b"fastly-client-ip", b"x-azure-clientip", b"x-azure-socketip",
    b"forwarded-for", b"x-original-forwarded-for", b"x-proxyuser-ip",
})
#: ...and every header that begins so: X-Forwarded-For, -Host, -Proto and
#: the rest; Cloudflare's CF-Connecting-IP, CF-Ray and the like; IIS ARR's;
#: the identity headers ``tailscale serve`` adds.
_FORWARDING_PREFIXES = (b"x-forwarded", b"cf-", b"x-arr-", b"tailscale-")

#: The header a hub's own launches show it the local token in, which a hub
#: started with ``--lan-trust off`` asks for (_hub_urlopen); the challenge
#: they send first, and the proof such a hub answers it with (_local_proof).
LOCAL_TOKEN_HEADER = "X-Orch2-Local-Token"
LOCAL_CHALLENGE_HEADER = "X-Orch2-Local-Challenge"
LOCAL_PROOF_HEADER = "X-Orch2-Local-Proof"
#: On every refusal of the middleware's (_reject).
REFUSED_HEADER = "X-Orch2-Refused"
_LOCAL_TOKEN_KEY = LOCAL_TOKEN_HEADER.lower().encode("ascii")
_LOCAL_CHALLENGE_KEY = LOCAL_CHALLENGE_HEADER.lower().encode("ascii")


def _forwarding_header(scope: dict) -> str | None:
    """The first header of *scope*'s request that a proxy adds
    (_FORWARDING_HEADERS), named as it is usually written; None if it
    carries none.

    Such a request is an outside one, whatever address it comes from: a
    proxy passes on its visitors from its own address, a LAN or loopback
    one.  uvicorn has already taken the client's address from
    ``X-Forwarded-For`` when the proxy is one it trusts
    (``FORWARDED_ALLOW_IPS``, loopback by default), but a visitor that
    header names on the LAN is still one the proxy passed on, and leaves the
    header in place.  A header can only take trust away, so a forged one
    costs its sender alone.  ASGI gives header names in lower case."""
    for name, _value in scope.get("headers") or ():
        name = bytes(name)
        if name in _FORWARDING_HEADERS or name.startswith(_FORWARDING_PREFIXES):
            return "-".join(p.capitalize() for p in name.decode("latin-1").split("-"))
    return None


#: Tailscale's IPv6 prefix, which no other network uses (_tailnet_view).
_TAILSCALE_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")

#: The addresses Tailscale gives a tailnet's devices.  100.64.0.0/10 is also
#: carrier-grade NAT's range (RFC 6598), and NetBird's and Cloudflare WARP's,
#: so an address there proves nothing by itself (_is_tailnet_connection).
_TAILSCALE_NETS = [
    ipaddress.ip_network("100.64.0.0/10"),
    _TAILSCALE_V6,
]


class _TailnetView(NamedTuple):
    """This machine's network interfaces, as ``--trust-tailscale`` reads
    them (_tailnet_view)."""

    #: The Tailscale interfaces' addresses in Tailscale's ranges.
    own: frozenset
    #: The networks every other interface is on, directly.
    others: tuple


#: Seconds a _tailnet_view is taken as current before it is looked up again
#: (_tailnet_view_now).
_TAILSCALE_RESCAN = 30.0
#: (time.monotonic() of the last lookup, what it found).
_tailscale_seen: tuple[float, _TailnetView] = (
    -math.inf, _TailnetView(frozenset(), ()))


def _parse_ip(ip_str: str) -> Any:
    """The address *ip_str* names, its IPv6 zone left off; None if it names
    none."""
    try:
        return ipaddress.ip_address(ip_str.split("%")[0])
    except ValueError:
        return None


def _ip_in(ip_str: str, nets: list) -> bool:
    """Whether the address *ip_str* is in one of *nets*; False if it is no
    address."""
    addr = _parse_ip(ip_str)
    return addr is not None and any(addr in net for net in nets)


def _is_private_ip(ip_str: str) -> bool:
    """Return True for loopback, LAN, and link-local addresses."""
    return _ip_in(ip_str, _PRIVATE_NETS)


def _is_tailnet_connection(scope: dict) -> bool:
    """Whether the connection *scope* describes came through Tailscale's
    tunnel: from a client at a Tailscale address to this machine's own
    (``scope["server"]``, the local address it arrived on).

    Three checks, each closing a way in.  The client in Tailscale's ranges.
    The local address one of Tailscale's own interface's, not merely in the
    range: a carrier or a hotel network may give the machine itself a 100.x
    address, as NetBird and Cloudflare WARP do, and a guest of it connecting
    to that address would otherwise be trusted.  And the client on none of
    the networks another interface is on: a weak-host system (macOS) takes a
    packet for its Tailscale address in on the Wi-Fi too, from a guest of a
    network numbered from 100.64.0.0/10, and answers it there, the guest's
    network being the nearer route.  A client that is nobody's neighbour is
    answered through the tunnel, so only a tailnet peer completes the
    connection.
    """
    client, server = scope.get("client"), scope.get("server")
    client_ip = _parse_ip(client[0]) if client else None
    server_ip = _parse_ip(server[0]) if server else None
    if client_ip is None or server_ip is None:
        return False
    if not any(client_ip in net for net in _TAILSCALE_NETS):
        return False
    view = _tailnet_view_now()
    return (server_ip in view.own
            and not any(client_ip in net for net in view.others))


def _tailnet_view() -> _TailnetView:
    """This machine's interfaces as ``--trust-tailscale`` reads them, looked
    up now.  Tailscale's are those named for it ("Tailscale" on Windows,
    "tailscale0" on Linux), or a macOS ``utun`` tunnel carrying an address in
    its IPv6 prefix, which no other network uses.  The prefix counts on a
    ``utun`` alone: any device on the Wi-Fi can put an address in it on the
    Wi-Fi interface with one router advertisement.  Of theirs, only the
    addresses in Tailscale's ranges count: a link-local one is there before
    Tailscale is up.  A lookup that fails, psutil missing included, finds
    nothing, so nothing is trusted until the next one."""
    try:
        import psutil
        interfaces = psutil.net_if_addrs()
    except Exception as exc:
        log.warning("--trust-tailscale: could not list the network interfaces "
                    "(%s); trusting no tailnet connection for now", exc)
        return _TailnetView(frozenset(), ())
    own: set = set()
    others: list = []
    for name, addrs in interfaces.items():
        found = [(_parse_ip(a.address), getattr(a, "netmask", None)) for a in addrs
                 if a.family in (_socket.AF_INET, _socket.AF_INET6)]
        found = [(ip, mask) for ip, mask in found if ip is not None]
        if "tailscale" in name.lower() or (
                name.startswith("utun")
                and any(ip in _TAILSCALE_V6 for ip, _ in found)):
            own |= {ip for ip, _ in found
                    if any(ip in net for net in _TAILSCALE_NETS)}
            continue
        for ip, mask in found:
            if mask:
                with contextlib.suppress(ValueError):
                    others.append(ipaddress.ip_network(f"{ip}/{mask}", strict=False))
    return _TailnetView(frozenset(own), tuple(others))


def _tailnet_view_now() -> _TailnetView:
    """_tailnet_view, as looked up at most _TAILSCALE_RESCAN seconds ago:
    Tailscale may come up, or go, while the hub runs.  A lookup takes a few
    milliseconds (3.5-5 ms with six interfaces, measured 2026-12-17), on the
    event loop, and is made only for a connection from a client in
    Tailscale's ranges."""
    global _tailscale_seen
    now = time.monotonic()
    seen_at, view = _tailscale_seen
    if now - seen_at >= _TAILSCALE_RESCAN:
        view = _tailnet_view()
        _tailscale_seen = (now, view)
    return view


# --- The names a browser may reach the hub by (DNS rebinding) ----------------

#: Seconds after looking this machine's names up before an unknown name may
#: have them looked up again (_HostNames).  Long enough that a page asking by
#: name after name costs one lookup a half-minute; short enough that a name
#: that has just become the machine's -- Tailscale up after the hub, a laptop
#: on another network -- is let in on a retry within it.
_HOST_NAMES_RESCAN = 30.0
#: Seconds a request waits on that lookup (a host name through DNS, the
#: Tailscale CLI) before it is told to try again (503; a socket, 1013), not
#: refused: the name may be one the lookup will find.  The lookup goes on,
#: and its names count from when it ends -- unless it has run for
#: _HOST_NAMES_RESCAN, when it is taken for hung and another started, which
#: the request that found it so waits on in its turn: refused, not told to
#: try again, if that one has not ended either.
_HOST_LOOKUP_WAIT = 3.0
#: Seconds between lookups while Tailscale's names are not known, its CLI
#: having failed to answer (_HostNames._unsure): soon, as a tab by the
#: tailnet name is waiting on it.
_HOST_LOOKUP_RETRY = 5.0

#: A Host header's value: a name or an address, an IPv6 one in brackets, and
#: an optional port.  Nothing else -- no userinfo, no path, no spaces.
_HOST_RE = re.compile(r"(\[[0-9A-Fa-f:.%]+\]|[^\s/@\[\]:]+)(?::\d*)?")


class _Misaddressed(NamedTuple):
    """A request sent to a name this hub does not answer to
    (_HostNames.misaddressed)."""

    #: The header that names it, as a refusal may quote it.
    what: str
    #: This machine's names were still being looked up: the name may be one
    #: of them, so the request is to be tried again, not refused.
    pending: bool


def _host_name(value: bytes) -> str | None:
    """The name or address a ``Host`` header's *value* names, as the hub
    compares them: lower case, an IPv6 address without its brackets, the
    port and a trailing dot left off.  None when it is no host."""
    m = _HOST_RE.fullmatch(value.decode("latin-1").strip())
    if not m:
        return None
    host = m.group(1)
    if host.startswith("["):
        return host[1:-1].lower()
    return host.rstrip(".").lower() or None


class _HostNames:
    """The names a browser may reach this hub by, and the check that a
    request was sent to one of them: ``Host``, and a proxy's
    ``X-Forwarded-Host``.

    A page of another site can become the hub's own, to the browser, by DNS
    rebinding: a name its owner controls (``evil.example``) answers first
    with their server, which serves the page, then with ``127.0.0.1`` or a
    LAN address, and the page's requests to ``http://evil.example:8420`` --
    its own origin -- reach the hub.  ``Sec-Fetch-Site`` says ``same-origin``
    and ``Origin`` matches ``Host``, and from a trusted address it needs no
    credential.  Its requests carry its own name in ``Host``, which is what
    is refused here.

    Let in: any IP address, which no DNS answer can turn into another
    site's (a browser connects to the address it names); ``localhost``,
    which browsers resolve themselves; *extra*, the user's
    (``--allowed-host``); and this machine's own names: its host name and
    ``.local`` at once, and, looked up (_machine_host_names), its Tailscale
    names and -- with *full_name*, which ``--lan-trust on`` gives -- its
    full name.  That one comes from the network's DNS, so a network the
    user does not trust (``loopback``, ``off``) could name the machine under
    a domain it serves pages from.  Not ``*.ts.net`` by its pattern: every
    tailnet has a name under it, and with Funnel public DNS answers some of
    them; this machine's own Tailscale name is all the hub needs.  The port
    is not compared: a rebound page's port is the hub's whatever its name,
    and a forwarded port (``ssh -L 9001:...``, a router's) is the user's
    own doing."""

    def __init__(self, extra: tuple[str, ...] | frozenset = (), *,
                 full_name: bool = True) -> None:
        self.extra = frozenset(extra)
        self.full_name = full_name
        # Known from the start: the host name needs no lookup.
        self._own: frozenset[str] = _host_names_at_hand()
        self._tailscale: frozenset[str] = frozenset()
        self._looked_at = -math.inf
        self._lookup: Any = None             # the lookup under way, a future
        self._generation = 0                 # which lookup is the latest
        # Since when Tailscale's CLI has failed to answer, with no names of
        # its found before; None when they are known (_unsure).
        self._tailscale_unknown_since: float | None = None

    def known(self, name: str) -> bool:
        """Whether *name* (as _host_name gives it) is one the hub may be
        reached by, as far as its names were last looked up."""
        return (name == "localhost" or _parse_ip(name) is not None
                or name in self.extra or name in self._own or name in self._tailscale)

    async def misaddressed(self, headers: dict) -> _Misaddressed | None:
        """What a request that carried *headers* names that is no name of
        this hub's, or None.  A name not known looks this machine's names up
        again first, at most every _HOST_NAMES_RESCAN, and one still unknown
        while that lookup is under way is *pending*.  A request with no
        ``Host`` is no browser's, and passes."""
        for header in (b"host", b"x-forwarded-host"):
            raw = headers.get(header, b"").split(b",")[0].strip()
            if not raw:
                continue
            name = _host_name(raw)
            known = (False if name is None
                     else self.known(name) or await self._known_now(name))
            if not known:
                return _Misaddressed(f"{header.decode('ascii').title()}: {_shown(raw)}",
                                     pending=known is None)
        return None

    async def _known_now(self, name: str) -> bool | None:
        """Whether *name* is known once this machine's names are looked up
        again, if they may be by now (_HOST_NAMES_RESCAN), or are being; None
        -- try again -- when the lookup has not ended after
        _HOST_LOOKUP_WAIT, or while Tailscale's names are not known yet
        (_unsure).  A lookup under way for _HOST_NAMES_RESCAN is taken for
        hung, and another started, which what it was asked about waits on as
        on any other: refused only if that one has not ended either."""
        running = self._lookup is not None
        age = time.monotonic() - self._looked_at
        hung = running and age >= _HOST_NAMES_RESCAN
        if hung:
            self.start_lookup()
        elif not running:
            again = _HOST_LOOKUP_RETRY if self._unsure() is None else _HOST_NAMES_RESCAN
            if age < again:
                return self.known(name) or self._unsure()
            self.start_lookup()
        try:
            await asyncio.wait_for(asyncio.shield(self._lookup), _HOST_LOOKUP_WAIT)
        except asyncio.TimeoutError:
            return self.known(name) or (False if hung else None)
        except Exception:                        # failed: logged, and not known
            pass
        return self.known(name) or self._unsure()

    def _unsure(self) -> bool | None:
        """What a name not known is: None -- perhaps the machine's -- while
        Tailscale's names are not known, its CLI having failed to answer
        with none found before, for up to _HOST_NAMES_RESCAN since; else
        False.  A tab reconnecting by the tailnet name to a hub just
        restarted is so not refused for good (4421) by one slow CLI."""
        since = self._tailscale_unknown_since
        if since is not None and time.monotonic() - since < _HOST_NAMES_RESCAN:
            return None
        return False

    def start_lookup(self) -> None:
        """Look this machine's names up, on a thread of its own -- not behind
        the event loop's other work in its default executor, nor behind a
        lookup that hangs.  What it finds replaces what was found before,
        and is logged when it differs; but Tailscale's names stay when its
        CLI could not be asked this time.  The hub's start does it first
        (lifespan), so a tab reconnecting by one of them does not wait."""
        import threading
        loop = asyncio.get_running_loop()
        lookup = loop.create_future()
        self._generation += 1
        generation = self._generation
        self._looked_at = time.monotonic()
        full_name = self.full_name

        def settle(result: Any, error: BaseException | None) -> None:
            if lookup.done():
                return
            if error is not None:
                lookup.set_exception(error)
            else:
                lookup.set_result(result)

        def work() -> None:
            try:
                result, error = _machine_host_names(full_name=full_name), None
            except Exception as exc:
                result, error = None, exc
            with contextlib.suppress(RuntimeError):      # the loop has closed
                loop.call_soon_threadsafe(settle, result, error)

        def done(fut: Any) -> None:
            if generation != self._generation:
                return                      # a later lookup's names count
            self._lookup = None
            if fut.cancelled() or fut.exception() is not None:
                log.warning("could not look up this machine's names: %s",
                            "cancelled" if fut.cancelled() else fut.exception())
                return
            own, tailscale = fut.result()
            if tailscale is not None:
                self._tailscale_unknown_since = None
            elif not self._tailscale and self._tailscale_unknown_since is None:
                self._tailscale_unknown_since = time.monotonic()
            tailscale = self._tailscale if tailscale is None else tailscale
            if own | tailscale != self._own | self._tailscale:
                log.info("this machine's names, which the hub answers to: %s",
                         ", ".join(sorted(own | tailscale)) or "none found")
            self._own, self._tailscale = own, tailscale

        lookup.add_done_callback(done)
        self._lookup = lookup
        threading.Thread(target=work, name="host-names", daemon=True).start()


def _lower_names(names: set[str]) -> frozenset[str]:
    """*names* as _host_name gives them: lower case, no trailing dot."""
    return frozenset(n.rstrip(".").lower() for n in names if n.rstrip("."))


def _host_names_at_hand() -> frozenset[str]:
    """This machine's host name, and with ``.local`` (mDNS): what needs no
    lookup."""
    with contextlib.suppress(OSError):
        host = _socket.gethostname()
        if host:
            return _lower_names({host, f"{host}.local"})
    return frozenset()


def _machine_host_names(*, full_name: bool = True
                        ) -> tuple[frozenset[str], frozenset[str] | None]:
    """This machine's own names, as _host_name gives them: ``(own,
    tailscale)``.  *own*: its host name, with ``.local`` (mDNS), and with
    *full_name* its full name when it has one (the host name with the
    network's DNS suffix).  *tailscale*: its Tailscale names, or None when
    Tailscale's CLI could not be asked this time (_tailscale_names).
    **Blocking**: the full name may ask DNS, and Tailscale's ask its CLI."""
    own = set(_host_names_at_hand())
    if full_name:
        with contextlib.suppress(OSError):
            full = _socket.getfqdn()
            if "." in full:
                own.add(full)
    tailscale = _tailscale_names()
    return _lower_names(own), None if tailscale is None else _lower_names(tailscale)


def _tailscale_cli() -> str | None:
    """The Tailscale CLI, if Tailscale is installed: on the PATH -- never in
    the hub's working directory, a project's (auth.program_on_path) -- or
    where its installer puts it on Windows and macOS."""
    found = auth.program_on_path("tailscale")
    if found:
        return found
    for path in (Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
                 / "Tailscale" / "tailscale.exe",
                 Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")):
        if path.is_file():
            return str(path)
    return None


def _tailscale_names() -> set[str] | None:
    """This machine's MagicDNS names -- its full one in the tailnet's
    ``ts.net`` domain, and the short one MagicDNS also answers -- from
    ``tailscale status --json``; none without Tailscale, or logged out of
    it; None when its CLI is there but could not be asked (it failed, or
    took more than 3 s), which is no news of the names.  **Blocking**."""
    import subprocess
    cli = _tailscale_cli()
    if cli is None:
        return set()
    try:
        done = subprocess.run(
            [cli, "status", "--json"], capture_output=True, timeout=3,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(done.stdout.decode("utf-8", "replace") or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    me = data.get("Self") if isinstance(data, dict) else None
    full = str((me or {}).get("DNSName") or "").rstrip(".").lower()
    return {full, full.split(".")[0]} if full else set()


#: The sign-in cookie's name, to which a hub adds its port
#: (_ExternalAuthMiddleware.cookie_name).
_SIGNIN_COOKIE = "orch2_signin"
#: The cookie hubs set until 2026-12-17, a plain SHA-256 of the password that
#: may have crossed the network unencrypted: it opens nothing, and a browser
#: that still sends it is told to drop it.
_OLD_AUTH_COOKIE = "orch2_auth"
#: How long a browser keeps the sign-in cookie, in seconds: the most it keeps
#: any (400 days, Chrome's cap).  Renewed whenever it is used, so it lasts
#: until the password or the key changes.
_SIGNIN_MAX_AGE = 400 * 86400
#: The length of a sign-in key, in bytes.
_SECRET_BYTES = 32
#: Set in a socket's ASGI scope by the middleware when a browser signed in to
#: open it (a cookie or the password), to the sign-in key's generation, so
#: that /sign-out-all can close it (_signed_out).
SIGNED_IN_SCOPE_KEY = "orch2.signed_in"

#: Close codes a refused outside socket is closed with, so the page can tell a
#: refusal from a network fault and say what would help (``HUB_REFUSALS`` in
#: app.js).  Retrying cannot get past any of them.
WS_CLOSE_SIGN_IN = 4401      # neither a password nor a valid sign-in cookie
WS_CLOSE_DISABLED = 4403     # external access is off, or on with no password
WS_CLOSE_LOCKED_OUT = 4429   # the brute-force throttle's lockout
WS_CLOSE_CROSS_SITE = 4400   # another site's page, as far as the hub can tell
WS_CLOSE_UNKNOWN_HOST = 4421  # sent to a name the hub may not be reached by


def _secret_matches(given: str, secret: bytes) -> bool:
    """Whether *given*, decoded from a request, is *secret* (its UTF-8 bytes),
    in constant time.

    Compared as bytes: ``hmac.compare_digest`` refuses a ``str`` with any
    non-ASCII character, with a TypeError that would turn a request carrying
    one -- which anyone can send -- into a server error that skips the
    throttle, and would make a non-ASCII password unusable.  A lone surrogate
    in *given* encodes to bytes no valid UTF-8 secret contains, so it can
    only fail to match, never fail.
    """
    return hmac.compare_digest(given.encode("utf-8", "surrogatepass"), secret)


def _read_secret(path: Path) -> bytes | None:
    """The secret kept in the file *path*: ``_SECRET_BYTES`` bytes, written
    as hex digits.  None when there is none there: no file, or one that is
    not a regular file or holds anything else.  Raises OSError when the
    file cannot be read -- after about a second, while Windows refuses
    because another process holds it open, or another hub's rename of a
    new one over it is under way (open_retrying), off the event loop."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
    except FileNotFoundError:
        pass            # none -- or missing while renamed over, which the open tells
    try:
        with open_retrying(path, "rb") as f:
            data = f.read(4 * _SECRET_BYTES)
    except FileNotFoundError:
        return None
    try:
        secret = bytes.fromhex(data.decode("ascii").strip())
    except ValueError:              # UnicodeDecodeError among them
        return None
    return secret if len(secret) == _SECRET_BYTES else None


def _write_secret(path: Path, secret: bytes, *, replace: bool) -> bool:
    """Keep *secret* in the file *path*, as hex digits, for its owner alone:
    mode 0600 on POSIX; on Windows the file is in the user's profile, which
    other users cannot read.  Atomic: a reader finds the old file or the new
    one, never half of one.  With *replace* false only if there is none:
    False when another process made one first.  A replacement Windows
    refuses while another process holds the file open is tried again
    (replace_retrying).  Raises OSError."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = secret.hex().encode("ascii") + b"\n"
    tmp = temp_beside(path)
    try:
        _write_new(tmp, data)
        if replace:
            replace_retrying(tmp, path)
            return True
        try:
            os.link(tmp, path)      # fails, rather than replaces, if it is there
        except FileExistsError:
            return False
        except OSError:
            # A file system without hard links (FAT, some network shares):
            # made in place, exclusively, though a reader that comes between
            # the making and the writing finds it empty, and replaces it.
            try:
                _write_new(path, data)
            except FileExistsError:
                return False
        return True
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def _write_new(path: Path, data: bytes) -> None:
    """Make the file *path*, for its owner alone (0600), holding *data*.
    Raises FileExistsError if it is there already, and OSError."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    except OSError:
        # Half a secret is none: a full disk must not leave one behind.
        with contextlib.suppress(OSError):
            os.unlink(path)
        raise


def _secret_in(path: Path, what: str, *, replaced: str, unkept: str) -> bytes:
    """The secret kept in *path*, *what* it is said to be in the log; made
    there now, of ``_SECRET_BYTES`` random bytes, if there is none, or if
    what is there is not one.  When the file can be neither read nor
    written, a secret for this run alone.  The log says what each of those
    costs: *replaced* when a file that held none was replaced, *unkept*
    when a secret of this run's own is used.  The secret itself is never
    logged."""
    try:
        for _ in range(3):
            found = _read_secret(path)
            if found is not None:
                _keep_to_owner(path, what)
                return found
            there = os.path.lexists(path)
            fresh = secrets.token_bytes(_SECRET_BYTES)
            if _write_secret(path, fresh, replace=there):
                if there:
                    log.warning("%s: %s held none; made a new one there, so %s",
                                what, path, replaced)
                return fresh
            # Another hub made one between the look and the write: take it.
        raise OSError("another process keeps replacing it")
    except OSError as exc:
        log.warning("%s: could not keep it in %s (%s); this run uses one of its "
                    "own, so %s", what, path, exc, unkept)
        return secrets.token_bytes(_SECRET_BYTES)


def _keep_to_owner(path: Path, what: str) -> None:
    """Make the secret's file *path* its owner's alone, if other users may
    read or change it (POSIX; on Windows the mode bits say nothing of who
    may)."""
    if os.name != "posix":
        return
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return                      # gone since it was read: nothing to keep
    if not mode & 0o077:
        return
    try:
        os.chmod(path, 0o600)
    except OSError as exc:
        log.warning("%s: %s can be read or changed by other users (%s), and "
                    "could not be made yours alone (%s)",
                    what, path, stat.filemode(mode), exc)
        return
    log.warning("%s: %s could be read or changed by other users (%s); made it "
                "yours alone", what, path, stat.filemode(mode))


def _signin_key() -> bytes:
    """The key this hub signs browsers in under (the sign-in cookie's), the
    one its account keeps (session.signin_key_path), made there on first
    need.  So a restart, a ``--detach`` child and a ⟳ Restart's
    replacement, which are handed the account, sign browsers in under the
    same key, and nobody signs in again; a hub of another account has its
    own."""
    return _secret_in(signin_key_path(), "the sign-in key",
                      replaced="every browser signed in signs in again",
                      unkept="whoever signs in signs in again after a restart")


def _cookie_values(cookie_header: bytes, name: str) -> list[str]:
    """The values of the cookies named *name* in the ``Cookie`` header
    *cookie_header*: a browser sends one of a name for each path it has one
    for."""
    values = []
    for part in cookie_header.decode("utf-8", "replace").split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            values.append(value)
    return values


def _with_header(send: Any, name: bytes, value: bytes) -> Any:
    """*send*, wrapped to add the header *name*: *value* to the HTTP
    response's headers."""
    async def wrapped(message: dict) -> None:
        if message.get("type") == "http.response.start":
            message = dict(message)
            message["headers"] = list(message.get("headers", [])) + [(name, value)]
        await send(message)

    return wrapped


def _came_over_https(scope: dict, headers: dict) -> bool:
    """Whether the browser reached the hub over HTTPS: its scheme, which
    uvicorn takes from ``X-Forwarded-Proto`` when the proxy is one it
    trusts (``FORWARDED_ALLOW_IPS``), or what a proxy says in that header or
    in ``Forwarded``, the first entry, the browser's own.

    A proxy is taken at its word, whoever it is: a request that says HTTPS
    when its browser used plain HTTP gets a ``Secure`` cookie, which that
    browser does not keep, so it costs no one but whoever sent it."""
    if scope.get("scheme") in ("https", "wss"):
        return True
    proto = headers.get(b"x-forwarded-proto", b"").split(b",")[0].strip()
    if proto.lower() in (b"https", b"wss"):
        return True
    first = headers.get(b"forwarded", b"").split(b",")[0]
    for pair in first.split(b";"):
        key, _, value = pair.strip().partition(b"=")
        if key.strip().lower() == b"proto" and value.strip(b' "').lower() == b"https":
            return True
    return False


#: What a page on another site may not have the page it links to do: open,
#: start or switch a session (``index``; ``app.js``'s ``_connect``).
_LINK_ACTIONS = frozenset({"new", "open", "cwd", "account", "resume"})

#: Where a page of the hub's would be shown inside another page, which a page
#: on another site may not do: clickjacking (``Sec-Fetch-Dest``).
_FRAME_DESTS = frozenset({b"iframe", b"frame", b"embed", b"object", b"fencedframe"})


def _cross_site(scope: dict, headers: dict, signed_in: bool) -> str | None:
    """Why the request *scope*, which carried *headers*, is one another
    site's page made that the hub refuses; None if it is not, or may pass.
    *signed_in*: it carries a valid sign-in cookie, and came through a
    proxy.

    A socket has no same-origin rule, so a page anywhere could open one to
    ``localhost`` or a LAN address and drive every session with no
    credential; and a form or a ``no-cors`` fetch can POST to an endpoint
    that takes no body (``/api/shutdown``).  Those are refused.  A GET is
    not: its answer is no other site's to read, and what a GET may set
    going -- an action in the page's address -- is dropped instead
    (_link_actions_dropped).  But a page of the hub's shown in another
    site's frame is refused.

    A browser says where a request comes from in ``Sec-Fetch-Site``: only
    ``same-origin`` (the hub's own pages) and ``none`` (a typed address, a
    bookmark, the launcher) count as the hub's.  It says so only to an
    address it trusts -- HTTPS, ``localhost``, ``127.0.0.1`` -- not to a hub
    at a LAN or tailnet address over plain HTTP.  There, and from a browser
    that never says, a socket or a POST is judged by ``Origin``, which every
    browser sends with them: it must name the host the request was sent to
    (``Host``, or a proxy's ``X-Forwarded-Host``).  A proxy that rewrote
    ``Host`` (nginx's default) would lock the hub's own page out, so a
    request that came through one and carries the sign-in cookie is taken
    for the page's own: ``SameSite`` keeps the cookie from another site's
    socket or POST.  Not one straight from a browser: there ``Host`` is what
    the browser asked for, and ``SameSite`` lets the cookie go with a socket
    from another port of the same host, which is the same site.
    ``Origin: null`` names no host.  A request with neither header is no
    page's (a launch, curl)."""
    is_read = scope["type"] == "http" and scope.get("method") in ("GET", "HEAD")
    site = headers.get(b"sec-fetch-site")
    if site is not None:
        if site in (b"same-origin", b"none"):
            return None
        if is_read and headers.get(b"sec-fetch-dest") not in _FRAME_DESTS:
            return None
        return f"Sec-Fetch-Site: {_shown(site)}"
    origin = headers.get(b"origin")
    if is_read or origin is None or signed_in or _origin_is_host(origin, headers):
        return None
    return f"Origin: {_shown(origin)}"


def _shown(value: bytes) -> str:
    """A header's *value*, as the log and a refusal may quote it: anyone's
    page sets it, so what is not printable ASCII is shown as ``?``, and it
    is cut at 100 characters."""
    text = "".join(c if " " <= c <= "~" else "?" for c in value.decode("latin-1"))
    return text if len(text) <= 100 else text[:100] + "..."


def _top_level_navigation(scope: dict, headers: dict) -> bool:
    """Whether the browser is opening the request *scope* as a page of its
    own (a GET of a document, not one in a frame)."""
    return (scope["type"] == "http" and scope.get("method") in ("GET", "HEAD")
            and headers.get(b"sec-fetch-mode") == b"navigate"
            and headers.get(b"sec-fetch-dest") == b"document")


def _origin_is_host(origin: bytes, headers: dict) -> bool:
    """Whether *origin* is the host the request was sent to: its ``Host``,
    or the first ``X-Forwarded-Host`` a proxy that rewrote that gives;
    a port left out is the scheme's.  (``urlsplit`` gives host names in
    lower case.)"""
    try:
        o = urlsplit(origin.decode("latin-1").strip())
        default = {"http": 80, "https": 443}.get(o.scheme)
        if default is None or not o.hostname:
            return False                    # "null", or no web page's
        want = (o.hostname, o.port or default)
        for header in (b"host", b"x-forwarded-host"):
            given = headers.get(header, b"").split(b",")[0].strip()
            if given:
                h = urlsplit("//" + given.decode("latin-1"))
                if h.hostname and (h.hostname, h.port or default) == want:
                    return True
    except ValueError:                      # a port that is no number
        return False
    return False


def _link_actions_dropped(scope: dict, headers: dict) -> str | None:
    """Where to send a browser that a page on another site sent to a page
    of the hub's with an action in its address (_LINK_ACTIONS: open or
    start a session, switch the hub's): the same page without it.  None
    when the browser says the request is its own or the hub's
    (``Sec-Fetch-Site`` ``none``, ``same-origin``), or does not say, or it
    asks for nothing.  A link to the page is how another app opens the hub;
    what the page does on its own once loaded is not for that app to say.
    Where no browser says, nothing in an address is done before the page
    has asked, unless the hub's own page built the link (index, _ask_first):
    this only spares a page another site's link opens the question.

    ``same-site`` is another program on the same host (on an IP address or
    ``localhost`` the port is not part of the site), and a page of a hub on
    another port is such a program: its lobby sends a tab to the session
    another hub has open, with ``?open=`` and that session's ``cwd`` and
    ``account`` (``lobby.js`` ``onSessionElsewhere``).  So a ``same-site``
    link opening a page at top level keeps an ``open`` with those, and no
    other action: a dev server's page must not switch the hub's session, or
    start one in a directory of its choosing.  Anything else ``same-site``
    -- an ``<img>``, a script -- keeps none.  Any path: the chat page is
    also a static file.  Never a path that would leave the hub: ``//host``
    is another site's address."""
    if scope["type"] != "http" or scope.get("method") not in ("GET", "HEAD"):
        return None
    query = parse_qsl((scope.get("query_string") or b"").decode("latin-1"),
                      keep_blank_values=True)
    site = headers.get(b"sec-fetch-site")
    if site == b"cross-site":
        kept_actions: frozenset = frozenset()
    elif site == b"same-site":
        opens = (_top_level_navigation(scope, headers)
                 and any(k == "open" for k, _ in query))
        kept_actions = frozenset({"open", "cwd", "account"}) if opens else frozenset()
    else:
        return None
    kept = [(k, v) for k, v in query
            if k not in _LINK_ACTIONS or k in kept_actions]
    if len(kept) == len(query):
        return None
    path = "/" + quote(scope.get("path") or "/").lstrip("/")
    return path + ("?" + urlencode(kept) if kept else "")


def _ws_close_reason(text: str) -> str:
    """*text*'s first paragraph, cut to the 123 bytes a close frame's reason
    can hold (a longer one makes the close itself fail)."""
    first = text.split("\n\n", 1)[0].strip()
    return first.encode("utf-8")[:123].decode("utf-8", "ignore")


def _refused_what(scope: dict) -> str:
    """What *scope* was, for a log line: "socket", or "request for <path>".

    The path is quoted and cut short: ASGI hands it over percent-decoded, so
    written raw, a request from anyone could put line breaks and terminal
    escapes into the log, forging lines in it.  The query string is never
    written: it can carry ``?password=``.
    """
    if scope.get("type") == "websocket":
        return "socket"
    path = quote(scope.get("path") or "/", safe="/")
    if len(path) > 200:
        path = path[:200] + "..."
    return f"request for {path}"


#: A ``password`` parameter's value in a request line's query string.
_PASSWORD_IN_QUERY = re.compile(r"([?&]password=)[^&\s\"]*", re.IGNORECASE)


def _hide_passwords(record: logging.LogRecord) -> bool:
    """A filter for uvicorn's access log, which writes each request line
    with its query string: the value of a ``?password=`` in it, the external
    password itself, is written as ``[hidden]``.  Keeps every record."""
    if isinstance(record.args, tuple):
        record.args = tuple(_PASSWORD_IN_QUERY.sub(r"\1[hidden]", a)
                            if isinstance(a, str) else a for a in record.args)
    return True


class _RefusalLog:
    """Writes refused outside connections to the log, without letting a flood
    of them flood it.

    The first refusal from each address is written, so the one connection
    being looked for is there; that address's repeats are not, for
    ``REPEAT_AFTER`` seconds.  Lines are also capped at ``PER_MINUTE`` across
    all addresses, for the throttle's reason: a scan from many addresses must
    not flood the log.  What is held back is counted, and the count written
    ``FLUSH_AFTER`` seconds after the first of it.
    """

    PER_MINUTE = 10
    REPEAT_AFTER = 600.0
    FLUSH_AFTER = 60.0
    _MAX_ADDRESSES = 4096     # remembered for REPEAT_AFTER; the oldest go first

    def __init__(self) -> None:
        self._written: deque[float] = deque()      # when lines went out, last minute
        # (verb, kind, address) -> its last line: a cross-site refusal must
        # not hide an outside one from the same address, nor a redirect a
        # refusal, nor the other way about.
        self._last_from: dict[tuple[str, str, str], float] = {}
        self._held = 0
        self._held_from: set[str] = set()
        self._flush_armed = False

    def note(self, scope: dict, ip: str, why: str, kind: str = "an outside",
             verb: str = "refused") -> None:
        """Record that the request or socket *scope*, from *ip*, was refused
        because *why*: *kind* of one, "an outside" or "a cross-site"; or what
        else was done with it, *verb* ("redirected")."""
        now = time.monotonic()
        while self._written and now - self._written[0] >= 60.0:
            self._written.popleft()
        key = (verb, kind, ip)
        last = self._last_from.get(key)
        if ((last is not None and now - last < self.REPEAT_AFTER)
                or len(self._written) >= self.PER_MINUTE):
            self._hold(ip)
            return
        log.info("%s %s %s from %s: %s", verb, kind, _refused_what(scope), ip, why)
        self._written.append(now)
        self._last_from.pop(key, None)             # re-inserted as the newest
        self._last_from[key] = now
        if len(self._last_from) > self._MAX_ADDRESSES:
            del self._last_from[next(iter(self._last_from))]

    def _hold(self, ip: str) -> None:
        self._held += 1
        if len(self._held_from) < 1000:
            self._held_from.add(ip)
        if not self._flush_armed:
            try:
                asyncio.get_running_loop().call_later(self.FLUSH_AFTER, self.flush)
                self._flush_armed = True
            except RuntimeError:
                pass                    # no loop: whoever calls flush() writes it

    def flush(self) -> None:
        """Write how many refusals were held back since the last such line."""
        self._flush_armed = False
        if not self._held:
            return
        n = len(self._held_from)
        log.info("refused %d more connection(s) from %s address(es) "
                 "without a line each: repeats, or past %d lines a minute",
                 self._held, f"{n}+" if n >= 1000 else n, self.PER_MINUTE)
        self._held = 0
        self._held_from = set()


class _ExternalAuthMiddleware:
    """ASGI middleware: require Basic Auth for non-LAN clients.

    * LAN / loopback → pass through (no credentials needed), as far as
      *lan_trust* allows: "on" both, "loopback" this machine alone, "off"
      neither.  So does a connection between two Tailscale addresses, with
      *trust_tailscale*, and, from this machine, one showing *local_token*:
      one of the hub's own launches.
    * A request a proxy passed on (_forwarding_header) is an external one,
      whatever its address.
    * A request or socket another site's page made is refused, from any
      address, with any credential (_cross_site); a link from another site
      may open the page, but not ask it to open a session
      (_link_actions_dropped).
    * External + correct password → pass through.
    * External + wrong / missing credentials → 401.
    * ``password is None`` → block ALL external access (no password set).

    A successful external HTTP auth also sets a sign-in cookie.  This is what
    makes the WebSocket work from outside the LAN: browsers cache HTTP
    Basic-Auth credentials but do **not** replay the ``Authorization`` header
    on a ``new WebSocket()`` upgrade (iOS Safari never does), so a
    password-protected hub would authenticate the page yet silently reject its
    socket, leaving the app stuck "reconnecting" — which looks exactly like a
    rejected password.  Cookies, by contrast, *are* sent on same-origin WS
    upgrades, so once the page load sets the cookie the socket authenticates
    automatically.  It also keeps the browser signed in, across restarts of
    the hub and of the browser, until the password or the key changes.

    **The cookie is an HMAC**, under *signin_key* (the account's, kept in a
    file: _signin_key), of the password's hash.  Whoever copies it learns
    nothing of the password, and a new password or a new key
    (``/sign-out-all``) signs every browser out.  Its name carries the hub's
    port: browsers keep cookies by host, so two hubs reached at one host
    would otherwise overwrite each other's.

    **Brute-force throttle.**  Wrong-password attempts are counted *globally*
    (one shared counter, NOT per source IP).  Per-IP throttling would be trivial
    to defeat with a botnet — each of thousands of addresses would get its own
    fresh attempt budget — so instead every wrong guess, from wherever, advances
    a single counter.  The first ``_FREE_ATTEMPTS`` failures cost nothing; after
    that the door is locked for an exponentially growing window
    (``_BASE_LOCKOUT * 2**(n-1)`` seconds, capped at ``_MAX_LOCKOUT``) during
    which every external request is refused with ``429`` *before* the password is
    even examined — so the whole hub allows only a handful of guesses per
    escalating window no matter how many machines are trying.  A correct
    password clears the counter, and it wears off by itself, one failure per
    ``_MAX_LOCKOUT`` (``_record_failure``); a sign-in cookie does not clear
    it, being no new success.
    (Trade-off: an attacker can keep the
    lockout armed and lock out the owner's *remote* access — but an address
    *lan_trust* lets in always bypasses the throttle, and the cap keeps any
    single lockout ≤5 min.)
    Password / token comparisons use ``hmac.compare_digest`` so a network
    attacker can't recover the secret via response-timing analysis.

    **A refusal says why, to the page and to the log.**  A refused socket is
    closed with one of the ``WS_CLOSE_*`` codes and a reason (``_reject``),
    and refusals are logged through :class:`_RefusalLog` -- except a page
    request carrying no credential, which is the ordinary password challenge.
    """

    # Throttle tuning.  Small at first (a fat-fingered password shouldn't lock
    # things for long) then grows fast against a sustained guessing campaign.
    _FREE_ATTEMPTS = 5          # failures allowed before lockouts begin
    _BASE_LOCKOUT = 2.0         # seconds for the first lockout past the threshold
    _MAX_LOCKOUT = 300.0        # cap on the lockout window (5 min)
    # The count stops where the window reaches its cap: more would lock for
    # no longer, only take longer to wear off -- and past about a thousand,
    # the window's power of two would no longer fit a float.
    _MAX_FAILS = _FREE_ATTEMPTS + 1 + math.ceil(math.log2(_MAX_LOCKOUT / _BASE_LOCKOUT))

    def __init__(self, app: Any, *, password: str | None,
                 disabled_message: str | None = None,
                 trust_tailscale: bool = False,
                 signin_key: bytes | None = None,
                 lan_trust: str = "on",
                 local_token: bytes | None = None,
                 host_names: _HostNames | None = None) -> None:
        """*signin_key*: the key the sign-in cookie is made under; None, a
        key of this middleware's own (a test's), which no other has.
        *lan_trust*: one of ``config.LAN_TRUST_CHOICES``.  *local_token*:
        what a request from this machine may show instead of a password
        (_local_token); None, nothing.  *host_names*: the names a request
        may be sent to; None, any (a test's middleware: build_app always
        gives them)."""
        self.app = app
        self.host_names = host_names
        self.password = password
        # A connection between two Tailscale addresses counts as the LAN's.
        self.trust_tailscale = trust_tailscale
        self.lan_trust = lan_trust
        self._trusted_nets = _TRUSTED_NETS[lan_trust]
        self._local_token = local_token
        self._local_token_hex = local_token.hex().encode("ascii") if local_token else None
        # Shown to a refused external client when no password is in force.
        # Carries EXTERNAL_HOWTO so someone who reaches the server from outside
        # and gets a wall of "no" is told, on the spot, how to say yes.
        self.disabled_message = disabled_message or (
            "External access is disabled on this server.\n\n" + EXTERNAL_HOWTO)
        # Its first paragraph: what the log says, and a refused socket is told.
        self._disabled_reason = _ws_close_reason(self.disabled_message)
        # Encoded once, so a password that is not text fails here, at
        # startup, rather than as an error on every request from outside.
        try:
            self._password_bytes = (password.encode("utf-8")
                                    if password is not None else None)
        except UnicodeEncodeError as exc:
            raise ValueError("the external-access password is not valid "
                             "text: it cannot be encoded as UTF-8") from exc
        self.replace_signin_key(signin_key or secrets.token_bytes(_SECRET_BYTES))
        # Global failure tracking (shared across all source IPs — see the
        # brute-force note above).  In-process only; a restart forgives.
        self._level = 0.0           # failures not yet forgotten, draining
        self._locked_until = 0.0    # time.monotonic() deadline
        self._last_failure = 0.0    # time.monotonic() of the latest failure
        self._refusals = _RefusalLog()

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope.get("headers", []))
            client = scope.get("client")
            client_ip = client[0] if client else "127.0.0.1"
            # First of all, from any address: a page at a name the hub does
            # not answer to may be another site's, which DNS made this
            # hub's to the browser (_HostNames).
            if self.host_names is not None:
                wrong = await self.host_names.misaddressed(headers)
                if wrong and wrong.pending:
                    await self._try_again_soon(scope, receive, send)
                    return
                if wrong:
                    self._refusals.note(scope, client_ip, f"it was sent to a name "
                                        f"this hub does not answer to ({wrong.what})",
                                        kind="a misaddressed")
                    await self._reject_unknown_host(scope, receive, send, wrong.what)
                    return
            cookies = headers.get(b"cookie", b"")
            if scope["type"] == "http" and _cookie_values(cookies, _OLD_AUTH_COOKIE):
                # From the LAN too: wherever it goes, it goes in every request.
                send = _with_header(send, b"set-cookie", (
                    f"{_OLD_AUTH_COOKIE}=; Max-Age=0; Path=/; HttpOnly; "
                    "SameSite=Lax").encode())
            if scope["type"] == "http":
                # No page of the hub's in another site's frame, from any
                # browser (clickjacking): those that say where a request
                # comes from are refused such a frame anyway (_cross_site).
                send = _with_header(send, b"x-frame-options", b"SAMEORIGIN")
            proxy = _forwarding_header(scope)
            # A launch's or a peer's challenge is answered on whatever this
            # request gets, let in or refused: they send nothing more to a
            # listener that does not prove it holds the local token.
            proof = self._proofs_for(scope, headers, client_ip, proxy)
            for header in proof:
                send = _with_header(send, *header)
            # Another site's page is refused whoever runs it, before any
            # credential is looked at: a LAN's or this machine's browser
            # needs none, and one signed in carries its Basic credentials
            # to a form's POST.
            signed_in = self._cookie_ok(cookies, self.cookie_name(scope))
            cross = _cross_site(scope, headers, signed_in and bool(proxy))
            if cross:
                self._refusals.note(scope, client_ip, f"another site's page "
                                    f"made it ({cross})", kind="a cross-site")
                await self._reject_cross_site(scope, receive, send, cross)
                return
            dropped = _link_actions_dropped(scope, headers)
            if dropped is not None:
                # Not where to: the address can carry ?password=.
                self._refusals.note(scope, client_ip, "another site's page asked "
                                    "it to open or switch a session; sent to the "
                                    "page without that", kind="a cross-site",
                                    verb="redirected")
                await send({"type": "http.response.start", "status": 303,
                            "headers": [(b"location", dropped.encode("ascii")),
                                        (b"content-length", b"0")]})
                await send({"type": "http.response.body", "body": b""})
                return
            if proxy or not (
                    _ip_in(client_ip, self._trusted_nets)
                    or (self.trust_tailscale and _is_tailnet_connection(scope))
                    or self._local_token_ok(client_ip, headers)):
                # External connection — check credentials.  Said why, when
                # its address alone would not have made it one.
                because = self._outside_because(client_ip, proxy)
                why_too = f"; {because}" if because else ""
                if self.password is None:
                    # No password in force → external access is off (either the
                    # default, or "on" with no password, which is refused).
                    # Don't send a Basic-Auth challenge: it would prompt for a
                    # password that can never work.  A launch's challenge,
                    # refused on purpose, is no refusal to log.
                    if not proof:
                        self._refusals.note(scope, client_ip,
                                            self._disabled_reason + why_too)
                    await self._reject(
                        scope, receive, send,
                        (f"This connection counts as an outside one: {because}.\n\n"
                         if because else "") + self.disabled_message,
                        challenge=False, ws_code=WS_CLOSE_DISABLED)
                    return
                auth = headers.get(b"authorization", b"").decode("utf-8", "replace")
                qs = (scope.get("query_string") or b"").decode("utf-8", "replace")
                pw_param = dict(
                    p.split("=", 1) for p in qs.split("&") if "=" in p
                ).get("password")
                if pw_param is not None:
                    pw_param = unquote(pw_param)

                # An already-authenticated client is let through even mid
                # lockout.  Its cookie is proof of a *past success*, not a
                # guess, so honouring it costs an attacker nothing — and it
                # removes the one real bite of a global counter: a stranger
                # guessing from anywhere could otherwise lock the owner out of
                # their own remote session for up to five minutes.  It leaves
                # the count and the lockout alone: being no new success, it
                # must not hand a guesser fresh free attempts every time the
                # owner's browser makes a request.  It is renewed, so a browser
                # in use never comes to the end of its Max-Age.
                if signed_in:
                    if scope["type"] == "http":
                        send = self._send_with_cookie(scope, headers, send)
                    else:
                        scope[SIGNED_IN_SCOPE_KEY] = self.signin_generation
                    await self.app(scope, receive, send)
                    return

                # Locked out? Refuse before comparing the password so a guesser
                # gets nothing (not even a timing signal) during the window.
                retry_after = self._lockout_remaining()
                if retry_after > 0:
                    if not proof:
                        self._refusals.note(scope, client_ip, "locked out after "
                                            "too many wrong passwords" + why_too)
                    await self._reject(
                        scope, receive, send,
                        f"Too many failed password attempts. Try again in "
                        f"{int(retry_after) + 1}s.",
                        challenge=False, status=429, retry_after=retry_after,
                        ws_code=WS_CLOSE_LOCKED_OUT)
                    return

                header_ok = self._check_basic_auth(auth)
                param_ok = pw_param is not None and _secret_matches(
                    pw_param, self._password_bytes)
                if not (header_ok or param_ok):
                    # **Only a wrong credential counts as an attempt.**  A
                    # request that carried none is not a guess — it is a browser
                    # that has not been asked yet, and counting it was this
                    # throttle's central bug: one ordinary first visit fires a
                    # document request, a dozen static assets and (via app.js's
                    # 20-try reconnect loop) a stream of WebSocket upgrades, all
                    # credential-less.  Five of those armed the lockout, so the
                    # user was told "too many failed attempts" while typing the
                    # *correct* password for the first time, and a reload fixed
                    # it only because by then the cookie existed.
                    if auth or pw_param is not None:
                        self._record_failure()
                        self._refusals.note(scope, client_ip,
                                            "wrong password" + why_too)
                    elif scope["type"] == "websocket":
                        # A page asking for the password is the challenge
                        # working; a socket with none is a page that signed in
                        # but whose socket cannot.
                        self._refusals.note(scope, client_ip, "no password "
                                            "and no valid sign-in cookie" + why_too)
                    await self._reject(
                        scope, receive, send, "Authentication required."
                        + (f"\n\nThis connection counts as an outside one: {because}."
                           if because else ""))
                    return
                # Authenticated — forgive all prior failures.
                self._record_success()
                # This HTTP request proved the password via the Basic header or
                # ?password= (a valid cookie returned above), so plant the auth
                # cookie: the follow-up WebSocket upgrade, on which the
                # browser won't resend Basic credentials, carries it.
                if scope["type"] == "http":
                    send = self._send_with_cookie(scope, headers, send)
                else:
                    scope[SIGNED_IN_SCOPE_KEY] = self.signin_generation
        await self.app(scope, receive, send)

    def _lockout_remaining(self) -> float:
        """Seconds remaining on the global lockout window (0 if not locked)."""
        remaining = self._locked_until - time.monotonic()
        return remaining if remaining > 0 else 0.0

    @property
    def _fails(self) -> int:
        """The failures not yet forgotten, a part-forgotten one counting whole."""
        return math.ceil(self._level)

    def _record_failure(self) -> None:
        """Count a failed attempt and (past the threshold) arm the lockout.

        The count drains continuously, one failure per ``_MAX_LOCKOUT``, so it
        wears off however it was run up: a scan that stopped stops costing
        the owner, and guesses that average slower than one per window cannot
        build it up -- the part of a window that has passed counts towards
        the next.  It cannot drain below empty, so a silence banks nothing.
        A guesser can therefore never average more than one try per
        ``_MAX_LOCKOUT``, which the cap allows anyway: waiting gains nothing.

        On the request path the count cannot pass ``_MAX_FAILS``: there the
        lockout is the cap, so the next counted failure comes a full window
        later and drains one.  The ``min`` makes that hold for any caller.
        """
        now = time.monotonic()
        drained = max(0.0, now - self._last_failure) / self._MAX_LOCKOUT
        self._level = min(max(0.0, self._level - drained) + 1, self._MAX_FAILS)
        self._last_failure = now
        over = self._fails - self._FREE_ATTEMPTS
        if over > 0:
            window = min(self._BASE_LOCKOUT * (2 ** (over - 1)), self._MAX_LOCKOUT)
            self._locked_until = now + window

    def _record_success(self) -> None:
        """Clear the failure history after a valid credential."""
        self._level = 0.0
        self._locked_until = 0.0

    def _check_basic_auth(self, auth_header: str) -> bool:
        """Validate ``Authorization: Basic <b64>`` against the configured password."""
        if not auth_header.startswith("Basic "):
            return False
        try:
            raw = base64.b64decode(auth_header[6:])
        except Exception:
            return False
        # UTF-8, which the challenge asks for (RFC 7617's charset).  A client
        # that ignores it sends ISO-8859-1, which is not valid UTF-8 once the
        # password has a non-ASCII character, and decodes from any bytes.
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            decoded = raw.decode("latin-1")
        # Accept any username; only the password matters.
        parts = decoded.split(":", 1)
        return len(parts) == 2 and _secret_matches(parts[1], self._password_bytes)

    def replace_signin_key(self, key: bytes) -> None:
        """Make sign-in cookies under *key* from now on: every one made under
        the key before opens nothing any more, and a socket marked as let in
        under it (SIGNED_IN_SCOPE_KEY) is no longer signed in
        (_signed_out)."""
        #: Counts the keys: what a signed-in socket's scope is marked with.
        self.signin_generation = getattr(self, "signin_generation", 0) + 1
        self._signin_value: str | None = None
        if self._password_bytes is not None:
            # The password's hash, not the password: the key is what keeps
            # the cookie from saying anything of it, and the hash binds the
            # cookie to it, so a new password signs every browser out.
            mac = hmac.new(key, b"orch2 sign-in v1\0"
                           + hashlib.sha256(self._password_bytes).digest(),
                           hashlib.sha256).digest()
            self._signin_value = "v1." + base64.urlsafe_b64encode(
                mac).rstrip(b"=").decode("ascii")

    @staticmethod
    def cookie_name(scope: dict) -> str:
        """The sign-in cookie's name for the hub *scope* reached: with the
        port the browser asked for, which tells apart hubs a browser reaches
        at one host -- the one in ``X-Forwarded-Host``, where a proxy that
        rewrote ``Host`` puts the browser's, else in ``Host``, which a
        forwarded port or a tunnel (``ssh -L``) keeps, else the one the hub
        listens on."""
        port = None
        given = dict(scope.get("headers") or ())
        for name in (b"x-forwarded-host", b"host"):
            value = given.get(name, b"").split(b",")[0].strip()
            if value:
                with contextlib.suppress(ValueError):   # a port that is no number
                    port = urlsplit("//" + value.decode("latin-1")).port
                break
        if port is None:
            server = scope.get("server")
            port = server[1] if server and len(server) > 1 else None
        return f"{_SIGNIN_COOKIE}_{port}" if isinstance(port, int) else _SIGNIN_COOKIE

    def signin_cookie(self, scope: dict | None = None) -> str | None:
        """The sign-in cookie as the hub sets it for, and a browser sends it
        back to, the hub *scope* reached (``name=value``); None without a
        password."""
        if self._signin_value is None:
            return None
        return f"{self.cookie_name(scope or {})}={self._signin_value}"

    def _outside_because(self, client_ip: str, proxy: str | None) -> str | None:
        """Why a connection from *client_ip* is an outside one when its
        address is no outside one: a proxy passed it on (*proxy*, the header
        that says so), or *lan_trust* leaves its LAN or loopback address
        out.  None for an outside address.  Short: a refused socket's reason
        holds 123 bytes."""
        if proxy:
            return f"it came through a proxy (it carries {proxy})"
        if _is_private_ip(client_ip):
            return (f"--lan-trust {self.lan_trust} lets "
                    + ("only this machine" if self.lan_trust == "loopback"
                       else "no address")
                    + " in without the password")
        return None

    def _local_token_ok(self, client_ip: str, headers: dict) -> bool:
        """Whether the request, from *client_ip*, which carried *headers*,
        shows the local token: one of the hub's own launches on this
        machine (_hub_urlopen).  Only from loopback: the token never
        leaves the machine, and one that came from elsewhere is no
        credential.  It matters under ``--lan-trust off`` alone: the other
        levels let loopback in anyway.  A wrong one is not counted as a
        failed password: it cannot be guessed, and is no guess at the
        password."""
        return (self._local_token_hex is not None
                and _ip_in(client_ip, _LOOPBACK_NETS)
                and hmac.compare_digest(headers.get(_LOCAL_TOKEN_KEY, b""),
                                        self._local_token_hex))

    def _proofs_for(self, scope: dict, headers: dict, client_ip: str,
                    proxy: str | None) -> list[tuple[bytes, bytes]]:
        """The headers, (name, value), that answer a launch's, a peer's or a
        ``--detach`` launch's challenge on the response to the request
        *scope*, which carried *headers*, from *client_ip*: proof that this
        hub holds the local token, and, in a ``--detach`` launch's child
        (or a restart's replacement), that it is that launch's (or that
        restart's), with where to open it (_launch_headers),
        for the address the request reached (_proof_header).  None -- an
        empty list -- for a socket, or a
        challenge not of a launch's form; nor for a request from elsewhere
        than this machine, or a proxy's (*proxy*): every challenger is on
        this machine, and to an outside one the proof would only make its
        refusal one the log keeps quiet about."""
        server = scope.get("server")
        if (scope["type"] != "http" or not server or proxy
                or not _ip_in(client_ip, _LOOPBACK_NETS)):
            return []
        nonce = headers.get(_LOCAL_CHALLENGE_KEY, b"")
        local = _proof_header(LOCAL_PROOF_HEADER, _local_proof, self._local_token,
                              nonce, server[0], server[1])
        return ([local] if local else []) + _launch_headers(nonce, server[0], server[1])

    def _cookie_ok(self, cookie_header: bytes, name: str) -> bool:
        """True when the request carries a valid sign-in cookie, *name*."""
        if self._signin_value is None:
            return False
        expected = self._signin_value.encode("ascii")
        return any(_secret_matches(value, expected)
                   for value in _cookie_values(cookie_header, name))

    def _send_with_cookie(self, scope: dict, headers: dict, send: Any) -> Any:
        """Wrap *send* to attach the sign-in ``Set-Cookie`` to the HTTP
        response to the request *scope*, which carried *headers*.

        ``SameSite=Lax``: sent when a link elsewhere opens the hub, so a
        browser signed in is not asked again; never on a request another
        site's page makes, a socket or a POST, which is how anything is
        changed.  ``Strict`` would protect little more -- a browser sends the
        Basic credentials it remembers whatever site starts a navigation --
        and would ask for the password whenever another app opens the hub's
        address.
        ``Secure`` when the browser came over HTTPS (_came_over_https): over
        plain HTTP a browser would not keep it at all.
        """
        cookie = (
            f"{self.signin_cookie(scope)}; "
            f"Max-Age={_SIGNIN_MAX_AGE}; Path=/; HttpOnly; SameSite=Lax"
            + ("; Secure" if _came_over_https(scope, headers) else "")
        ).encode()
        return _with_header(send, b"set-cookie", cookie)

    @staticmethod
    async def _reject_cross_site(scope: dict, receive: Any, send: Any,
                                 why: str) -> None:
        """Refuse a request or socket another site's page made (_cross_site),
        saying *why*.  A socket is accepted and closed with
        WS_CLOSE_CROSS_SITE and the reason, as other refusals are: the page
        may be the hub's own behind a proxy that rewrote ``Host``, whose
        user needs telling what to set.  Nothing is sent in between, so
        accepting lets nobody in."""
        if scope["type"] == "http":
            body = (f"Refused: another site's page made this request ({why}). "
                    "Open the hub's own page instead; if this is it, behind a "
                    "proxy, the proxy must pass on the Host it was asked for "
                    "(nginx: proxy_set_header Host $host;).").encode("utf-8")
            await send({"type": "http.response.start", "status": 403,
                        "headers": [[b"content-type", b"text/plain; charset=utf-8"],
                                    [b"content-length", str(len(body)).encode()]]})
            await send({"type": "http.response.body", "body": body})
        else:
            await receive()  # websocket.connect
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": WS_CLOSE_CROSS_SITE,
                        "reason": _ws_close_reason(
                            f"Refused as another site's page ({why}); a proxy "
                            "must pass on Host")})

    @staticmethod
    async def _reject_unknown_host(scope: dict, receive: Any, send: Any,
                                   what: str) -> None:
        """Refuse a request or socket sent to a name the hub does not answer
        to (_HostNames), *what* being the header that names it, and say how
        to let the name in -- to the hub's own page behind a proxy, say.
        To a rebound page of another site's, which can read the refusal, it
        says nothing of the names the hub does answer to.  A socket is
        accepted and closed with WS_CLOSE_UNKNOWN_HOST, as other refusals
        are; nothing is sent in between."""
        if scope["type"] == "http":
            body = (f"Refused: this hub was asked for by a name it does not answer "
                    f"to ({what}). A web page at a name like that could be another "
                    "site's, which its DNS made point here (DNS rebinding). If it "
                    "is your own name for the hub -- a reverse proxy's, a "
                    "dynamic-DNS name -- start the hub with --allowed-host <name> "
                    "(or ORCH2_ALLOWED_HOSTS=<name>).").encode("utf-8")
            # 403, not 421 (Misdirected Request): a browser may retry a 421
            # on another connection rather than show what it says.
            await send({"type": "http.response.start", "status": 403,
                        "headers": [[b"content-type", b"text/plain; charset=utf-8"],
                                    [b"content-length", str(len(body)).encode()]]})
            await send({"type": "http.response.body", "body": body})
        else:
            await receive()  # websocket.connect
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": WS_CLOSE_UNKNOWN_HOST,
                        "reason": _ws_close_reason(
                            f"Refused: not a name of this hub's ({what}); "
                            "--allowed-host adds one")})

    @staticmethod
    async def _try_again_soon(scope: dict, receive: Any, send: Any) -> None:
        """Answer a request or socket sent to a name not known yet, while
        this machine's names are still being looked up (_HostNames): try
        again in a moment.  A page is a 503 that reloads itself (browsers do
        not retry a 503 on their own); a socket is closed with 1013 (Try
        Again Later), which the page takes for a dropped connection and
        retries."""
        if scope["type"] == "http":
            body = (b'<!DOCTYPE html><meta charset="utf-8">'
                    b'<meta http-equiv="refresh" content="2">'
                    b"<p>This hub is still looking up its own names (its full name, "
                    b"its Tailscale name). Trying again in a moment.</p>")
            await send({"type": "http.response.start", "status": 503,
                        "headers": [[b"content-type", b"text/html; charset=utf-8"],
                                    [b"content-length", str(len(body)).encode()],
                                    [b"retry-after", b"2"]]})
            await send({"type": "http.response.body", "body": body})
        else:
            await receive()  # websocket.connect
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": 1013,
                        "reason": "The hub is still looking up its names; retrying"})

    @staticmethod
    async def _reject(scope: dict, receive: Any, send: Any, message: str,
                      *, challenge: bool = True, status: int = 401,
                      retry_after: float | None = None,
                      ws_code: int = WS_CLOSE_SIGN_IN) -> None:
        """Reject an unauthenticated external connection.

        *challenge* controls whether a ``WWW-Authenticate: Basic`` header is
        sent (which makes browsers show the login prompt).  It's suppressed
        when external access is disabled outright, so users aren't asked for a
        password that can never be accepted.  *status* / *retry_after* let the
        throttle emit a ``429`` with a ``Retry-After`` hint during a lockout.
        *ws_code* is the close code a socket gets instead, with *message*'s
        first paragraph as the reason.  Every refusal says it is one in
        ``X-Orch2-Refused``, which a launch knows the hub's refusal by
        (_a_hub_refused), whatever its words.
        """
        if scope["type"] == "http":
            body = message.encode("utf-8")
            resp_headers = [
                [b"content-type", b"text/plain; charset=utf-8"],
                [b"content-length", str(len(body)).encode()],
                [REFUSED_HEADER.lower().encode("ascii"), b"1"],
            ]
            if challenge:
                resp_headers.append(
                    [b"www-authenticate",
                     b'Basic realm="orchestrator2", charset="UTF-8"'])
            if retry_after is not None:
                resp_headers.append(
                    [b"retry-after", str(int(retry_after) + 1).encode()])
            await send({
                "type": "http.response.start",
                "status": status,
                "headers": resp_headers,
            })
            await send({"type": "http.response.body", "body": body})
        else:
            # Accepted, then closed: a socket closed before it is accepted
            # reaches the page as a failed handshake -- code 1006, no reason --
            # which it cannot tell from a network fault.  Nothing is sent in
            # between, so accepting lets nobody in.
            await receive()  # websocket.connect
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": ws_code,
                        "reason": _ws_close_reason(message)})


def build_app() -> Any:
    """Construct the FastAPI application (imports fastapi lazily).

    Called only from the serving process.  Populates the fastapi response /
    request classes into module globals so route bodies and FastAPI's
    signature introspection (``get_type_hints``) resolve the string
    annotations left by ``from __future__ import annotations``.
    """
    global app, Request, WebSocket, WebSocketDisconnect
    global FileResponse, HTMLResponse, RedirectResponse, Response
    from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
    from fastapi.responses import (
        FileResponse, HTMLResponse, RedirectResponse, Response,
    )
    app = FastAPI(
        title="Orchestrator 2", docs_url=None, redoc_url=None, lifespan=lifespan,
    )
    for method, path, kwargs, fn in _HTTP_ROUTES:
        app.add_api_route(path, fn, methods=[method.upper()], **kwargs)
    for path, fn in _WS_ROUTES:
        app.add_api_websocket_route(path, fn)

    # Wrap the app with authentication for external connections.
    global _external_auth
    _ext = _external_auth = _resolve_external_auth(config)
    # What /status reports, from this one reading: commands.py cannot ask
    # this module, which in a running hub is __main__ (see
    # hub_external_access).
    commands.hub_external_access = commands.HubExternalAccess(
        _ext.enabled, _ext.warn, _ext.trust_tailscale, _ext.lan_trust)
    for level, line in _external_auth_report(_ext, config):
        log.log(level, "%s", line)
    global _auth_middleware
    app = _auth_middleware = _ExternalAuthMiddleware(
        app, password=_ext.password, trust_tailscale=_ext.trust_tailscale,
        # Only a hub that takes a password signs browsers in, and makes the
        # account's key if it has none yet.
        signin_key=_signin_key() if _ext.password is not None else None,
        lan_trust=_ext.lan_trust,
        # Every hub holds it: its launches and peers send nothing to a
        # listener on its port that does not prove it holds it too, and a
        # hub that trusts no address lets them in by it.
        local_token=_local_token(),
        host_names=_HostNames(getattr(config, "allowed_hosts", ()),
                              full_name=_ext.lan_trust == "on"),
        disabled_message=(
            ("External access is enabled but NO PASSWORD is set, so every "
             "non-LAN connection is refused.\n\n" + EXTERNAL_HOWTO)
            if _ext.warn else
            ("External access is disabled on this server.\n\n"
             + EXTERNAL_HOWTO)))
    commands.sign_everyone_out = _sign_everyone_out

    return app


#: The middleware this hub serves through (build_app); None until it serves.
_auth_middleware: _ExternalAuthMiddleware | None = None


def _local_token() -> bytes:
    """The token every hub of this user holds (session.local_token_path),
    made on first need: a file only this user can read -- 0600 on POSIX; on
    Windows it is in the user's profile, which other users cannot read.  A
    hub proves it holds it before its own launches and peers send it
    anything (_hub_urlopen), so another user's program holding the port
    gets nothing; and a hub started with ``--lan-trust off`` lets them in
    by it, as what they have that a visitor a proxy on this machine passes
    on has not."""
    return _secret_in(local_token_path(), "the local token",
                      replaced="a hub started before now cannot prove itself to "
                               "this user's launches until it restarts",
                      unkept="this user's launches cannot join this hub: they "
                             "cannot read the token it holds")


def _hmac_proof(key: bytes, label: str, nonce: str, host: str, port: int) -> str:
    """Proof that a listener holds *key*, answering a challenge *nonce*
    where it was reached, *host*:*port*, under *label* (what kind of proof
    it is): an HMAC, which tells nothing of the key.  The address is in it,
    so that whoever holds the address a challenger asked (``127.0.0.1``, the
    port) cannot pass on, or redirect the challenger to, the proof of a
    listener reached elsewhere -- the same hub at its LAN address among
    them."""
    return hmac.new(key, f"{label}\0{nonce}\0{host}\0{port}".encode("ascii"),
                    hashlib.sha256).hexdigest()


def _local_proof(token: bytes, nonce: str, host: str, port: int) -> str:
    """What a hub holding the local *token*, reached at *host*:*port*,
    answers a launch's or a peer's challenge *nonce* with
    (LOCAL_PROOF_HEADER): _hmac_proof."""
    return _hmac_proof(token, "orch2 local proof", nonce, host, port)


#: A challenge's nonce, as a hub takes it: hex, as _hub_urlopen makes them.
_NONCE_RE = re.compile(rb"[0-9a-f]{16,64}")


def _proof_header(name: str, prove: Callable[[bytes, str, str, int], str],
                  key: bytes | None, nonce: bytes, host: Any,
                  port: int) -> tuple[bytes, bytes] | None:
    """The header *name*, as (name, value), with which a listener holding
    *key*, reached at *host*:*port*, answers a challenge's *nonce* by
    *prove* (_local_proof, _launch_proof): the hub's middleware
    (_proofs_for) and, for its launch, its startup splash (_splash_proof)
    alike.  None without a key, or for a nonce not of the form a launch
    sends: anyone can send the challenge."""
    if key is None or not _NONCE_RE.fullmatch(nonce):
        return None
    proof = prove(key, nonce.decode("ascii"), str(host), port)
    return name.lower().encode("ascii"), proof.encode("ascii")


#: The variable a ``--detach`` launch hands its headless child a key of its
#: own in, which the child proves it holds (LAUNCH_PROOF_HEADER): the
#: launch opens the browser only at its own child.  A ⟳ Restart hands its
#: replacement one the same way, and leaves only once what answers on the
#: port proves it (_Replacement.serves).  Consumed as the child starts
#: (main), so nothing it starts inherits it.
LAUNCH_KEY_ENV = "ORCH2_LAUNCH_KEY"
LAUNCH_PROOF_HEADER = "X-Orch2-Launch-Proof"
#: That key, in such a child or replacement; None in any other hub.
_launch_key: bytes | None = None


def _launch_proof(key: bytes, nonce: str, host: str, port: int) -> str:
    """What a ``--detach`` launch's child, holding the launch's *key* and
    reached at *host*:*port*, answers the launch's challenge *nonce* with
    (LAUNCH_PROOF_HEADER): _hmac_proof."""
    return _hmac_proof(key, "orch2 launch proof", nonce, host, port)


#: The host a browser on this machine is to open this hub at: ``localhost``
#: only when the hub holds ``[::1]:<port>`` itself, where a browser opening
#: ``localhost`` goes first (_bind_loopback_v6) -- else ``127.0.0.1``, which
#: the hub always serves: another program may hold ``[::1]``, or take it, the
#: hub having found no IPv6 it could bind.  Set with the sockets the hub is
#: to serve (_the_ports_sockets), and said to
#: every launch that opens a browser at it: one that joins it (its
#: ``/api/whoami``) and the ``--detach`` launch that started it
#: (BROWSER_HOST_HEADER, beside its launch proof).
_browser_host = "127.0.0.1"
BROWSER_HOST_HEADER = "X-Orch2-Browser-Host"


def _browser_host_in(said: Any) -> str:
    """Where a launch opens the browser at a hub that said *said* of it
    (_browser_host): ``localhost`` only when the hub says so, else
    ``127.0.0.1``.  A hub that says nothing predates the question, and the
    hub proved itself before anything it said is read."""
    return "localhost" if said == "localhost" else "127.0.0.1"


def _launch_headers(nonce: bytes, host: Any, port: int) -> list[tuple[bytes, bytes]]:
    """The headers, (name, value), with which a ``--detach`` launch's child,
    reached at *host*:*port*, answers that launch's challenge *nonce*: its
    proof (LAUNCH_PROOF_HEADER) and where the launch is to open the browser
    at it (BROWSER_HOST_HEADER) -- on whatever it answers, so that the
    launch learns both from its startup splash and from a hub that refuses
    it (``--lan-trust off``) alike.  None (an empty list) in any other hub,
    or for a nonce not of a launch's form (_proof_header)."""
    proof = _proof_header(LAUNCH_PROOF_HEADER, _launch_proof, _launch_key, nonce, host, port)
    if proof is None:
        return []
    return [proof, (BROWSER_HOST_HEADER.lower().encode("ascii"),
                    _browser_host.encode("ascii"))]


class ConnectionNotKept(ConnectionError):
    """What answered a request's challenge on this machine's *port* said it
    would close the connection after its answer (``Connection: close``),
    so the request that was to follow on it was not sent (_LocalConnection):
    a server that keeps no connection open, which a hub's request cannot go
    through.  One that drops the connection without saying so -- a hub
    exiting -- fails the request as any failure does."""

    def __init__(self, port: int) -> None:
        super().__init__(
            f"what answered on port {port} said it would close the connection "
            "after its answer, so the request that was to follow on it was not "
            "sent: it goes only on the connection the hub proved itself on, "
            "never on another")
        self.port = port


#: The most of an answer a hub's request reads (_LocalConnection): its
#: largest, /api/running, is some kilobytes.
_MAX_ANSWER = 8 << 20


class _Answer:
    """An answer a _LocalConnection read whole, as urllib's ``urlopen``
    gives one, for what the hub's requests use of it: ``status``,
    ``headers``, ``read()``, ``close()``, and a context manager."""

    def __init__(self, status: int, headers: Any, body: bytes) -> None:
        self.status = status
        self.headers = headers
        self._body = io.BytesIO(body)

    def read(self, amount: int = -1) -> bytes:
        return self._body.read(amount)

    def close(self) -> None:
        pass

    def __enter__(self) -> "_Answer":
        return self

    def __exit__(self, *_exc: Any) -> None:
        pass


class _LocalConnection:
    """One HTTP/1.1 connection to the hub on this machine's *port*, at
    ``127.0.0.1``, for requests sent on it one after another -- and never
    another connection: a request after the first goes on the first's, or
    not at all -- refused (ConnectionNotKept) when the listener said it
    would close it, failing when it dropped it.  So a request that follows a
    challenge (_hub_urlopen) reaches only the process that proved itself in
    answering it, not one that took the port from it in between.  Past any
    proxy the environment or the system names
    (``http.client`` asks none; urllib would send ``127.0.0.1`` to a system
    proxy, and a request's API key and local token with it), following no
    redirect: a hub sends none, and whatever holds the port must not send a
    request elsewhere."""

    def __init__(self, port: int, timeout: float) -> None:
        import http.client
        self.port = port
        self._http = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        self._sock: Any = None          # the first connection's, once made

    def __enter__(self) -> "_LocalConnection":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def open(self, req: Any) -> _Answer:
        """Send *req*, a ``urllib.request.Request`` for this port, on the
        connection, and read its answer whole: an _Answer, or, for a status
        other than 2xx -- a redirect among them, which is not followed --
        raised as the HTTPError ``urlopen`` raises.  Raises
        ConnectionNotKept for a request after the first whose connection the
        listener said it would close, and what the connection raises
        otherwise -- a connection dropped included, which is never made
        again: http.client opens another only for one it let go of."""
        import urllib.error
        if self._sock is None:
            self._http.connect()
            self._sock = self._http.sock
        elif self._http.sock is not self._sock:
            # http.client let it go (the answer said Connection: close), and
            # would open another for this request.
            raise ConnectionNotKept(self.port)
        self._http.request(req.get_method(), req.selector, body=req.data,
                           headers=dict(req.header_items()))
        resp = self._http.getresponse()
        body = resp.read(_MAX_ANSWER + 1)
        if len(body) > _MAX_ANSWER:
            self.close()
            raise OSError(f"what answered on port {self.port} sent more than "
                          f"{_MAX_ANSWER} bytes")
        if not 200 <= resp.status < 300:
            raise urllib.error.HTTPError(req.full_url, resp.status, resp.reason,
                                         resp.headers, io.BytesIO(body))
        return _Answer(resp.status, resp.headers, body)


def _local_connection(port: int, timeout: float) -> _LocalConnection:
    """A connection to the hub on this machine's *port* (_LocalConnection),
    which every request of the hub's to a hub goes on -- the suite's
    stand-ins replace this."""
    return _LocalConnection(port, timeout)


class HubNotProved(Exception):
    """What answers on a hub's port did not prove it holds this user's local
    token (_hub_urlopen), so it was sent nothing.  *whoami*: what it said of
    itself, when it answered as an orchestrator2 hub would -- an older hub of
    this user's, which holds no token or another one, a hub of another path
    namespace (WSL's, whose user's home is another), or another user's
    program on the port -- rather than as something else on it: its
    ``/api/whoami``, or ``{}`` for one of a hub's refusals; else None."""

    def __init__(self, port: int, whoami: dict | None) -> None:
        super().__init__(f"what answers on port {port} did not prove it holds "
                         "this user's local token")
        self.port = port
        self.whoami = whoami

    @property
    def claims_hub(self) -> bool:
        return self.whoami is not None


class AnswerOverdue(TimeoutError):
    """The hub on this machine's *port* proved itself, was sent a request on
    that connection, and did not answer it in time (_hub_urlopen): it has
    the request, and may yet act on it -- so it must not be sent again as a
    request that never arrived."""

    def __init__(self, port: int) -> None:
        super().__init__(f"the hub on port {port} was sent the request, and did not "
                         "answer it in time")
        self.port = port


def _challenge(conn: Any, path: str, *,
               headers: dict[str, str] | None = None) -> tuple[Any, bool, str]:
    """GET *path* on the connection *conn* (_local_connection) with a fresh
    challenge (LOCAL_CHALLENGE_HEADER) and *headers*, and nothing more:
    ``(answer, failed, nonce)`` -- the response, or the HTTPError when
    *failed*, and the challenge's nonce, which the answer's proof is to be
    of (_proved_token, _detached_child_serving).  Raises what the connection
    raises but an HTTPError."""
    import urllib.error
    import urllib.request
    nonce = secrets.token_hex(16)
    req = urllib.request.Request(f"http://127.0.0.1:{conn.port}{path}",
                                 headers={**(headers or {}), LOCAL_CHALLENGE_HEADER: nonce})
    try:
        answer, failed = conn.open(req), False
    except urllib.error.HTTPError as exc:
        answer, failed = exc, True
    return answer, failed, nonce


def _hub_urlopen(port: int, path: str, *, timeout: float, data: bytes | None = None,
                 headers: dict[str, str] | None = None) -> Any:
    """Open *path* of the hub on this machine's *port* -- POSTing *data*, if
    given -- once it has proved that it holds the local token
    (_local_proof), as every hub does: what holds the port may be another
    user's program, which would take a launch's API key and prompt, and a
    peer's question is no better answered by it.  The challenge goes first,
    alone, on a GET (of ``/api/whoami`` for a POST), and the body only
    after it, on the same connection (_LocalConnection), so that what
    proved itself is what gets it: a hub that exits in between, its port
    taken by another program, takes the connection with it.  A hub answers
    the challenge on whatever it answers, let in or refused (_challenge).
    The token itself goes only to a hub that proved it and refused the
    challenge (_a_hub_refused): one started with ``--lan-trust off``, which
    lets this machine's launches in by it.  The token is read afresh: a hub
    may have made it since.

    Raises HubNotProved when the answer proves nothing (a starting hub's
    splash among them), ConnectionNotKept when the hub that proved itself
    said it would not keep the connection for what follows, AnswerOverdue
    when what followed went and its answer did not come in time, what a
    proved hub failed with otherwise (an error of its own), and what the
    connection raises -- one dropped in between among them."""
    import urllib.request
    with _local_connection(port, timeout) as conn:
        answer, failed, nonce = _challenge(
            conn, path if data is None else "/api/whoami", headers=headers)
        token = _proved_token(answer, nonce, port)
        if token is None:
            raise HubNotProved(port, _what_answered(answer, failed))
        refused = failed and _a_hub_refused(answer)
        if failed and not refused:
            raise answer
        if not refused and data is None:
            return answer
        try:
            return conn.open(urllib.request.Request(
                f"http://127.0.0.1:{port}{path}", data=data,
                method="POST" if data else "GET",
                headers={**(headers or {}),
                         **({LOCAL_TOKEN_HEADER: token.hex()} if refused else {})}))
        except TimeoutError as exc:
            raise AnswerOverdue(port) from exc


def _not_kept_message(port: int) -> str:
    """What a launch says when the hub on *port* proved itself and then said
    it would not keep the connection for its request (ConnectionNotKept)."""
    return (f"The orchestrator2 hub on port {port} proved it is yours, then said it "
            "would close the connection rather than keep it for this launch's "
            "request, so the request was not sent: a launch sends a hub nothing "
            "but on the connection the hub proved itself on, never on a new one, "
            "which whatever took the port in between could hold. A hub of this "
            "version keeps it open; restart that one (Restart server, in its "
            "lobby), or start this launch with --standalone --port <another port>.")


def _proved_token(answer: Any, nonce: str, port: int) -> bytes | None:
    """The local token, if *answer* -- a response or an HTTPError -- proves
    the hub that sent it, at ``127.0.0.1``:*port*, holds it (_local_proof of
    *nonce*); else None."""
    try:
        token = _read_secret(local_token_path())
    except OSError:
        return None
    if token and _header_proves(answer, LOCAL_PROOF_HEADER,
                                _local_proof(token, nonce, "127.0.0.1", port)):
        return token
    return None


def _header_proves(answer: Any, header: str, proof: str) -> bool:
    """Whether the header *header* of *answer* -- a response or an
    HTTPError -- is the proof *proof* (_local_proof, _launch_proof), in
    constant time."""
    given = str((getattr(answer, "headers", None) or {}).get(header) or "")
    return hmac.compare_digest(given.encode("ascii", "replace"), proof.encode("ascii"))


def _what_answered(answer: Any, failed: bool) -> dict | None:
    """What *answer*, which proved nothing, says of itself as a hub
    (HubNotProved's *whoami*): ``{}`` for one of a hub's refusals
    (_a_hub_refused), a ``/api/whoami`` naming orchestrator2 for itself;
    None for anything else on the port, a starting hub's splash among them.
    Reads at most 64 KiB of it."""
    if failed:
        return {} if _a_hub_refused(answer) else None
    try:
        data = json.loads(answer.read(65536).decode("utf-8", "replace"))
    except Exception:
        return None
    return data if isinstance(data, dict) and data.get("app") == "orchestrator2" else None


def _sign_everyone_out() -> str:
    """``/sign-out-all``: replace the sign-in key, in its file and in this
    hub, and close the sockets browsers signed in to open, so every browser
    signed in with the password signs in again.  What to tell the user.

    A browser that remembers the password itself -- the Basic credentials it
    keeps until it is closed, or a saved password -- signs straight back in:
    the hub cannot reach those, and only a new password locks it out."""
    mw = _auth_middleware
    if mw is None or mw.password is None:
        return ("No browser is signed in to this hub with a password: external "
                "access is off, so none is asked for.")
    key = secrets.token_bytes(_SECRET_BYTES)
    mw.replace_signin_key(key)
    closed = _close_signed_in_sockets()
    remembers = (" A browser that still remembers the password (until it is "
                 "closed, or for good if it saved it) signs straight back in: to "
                 "lock out a lost device for sure, change the password.")
    path = signin_key_path()
    try:
        _write_secret(path, key, replace=True)
    except OSError as exc:
        log.warning("/sign-out-all: could not keep the new sign-in key in %s "
                    "(%s)", path, exc)
        return ("Signed every browser out of this hub until it restarts: the new "
                f"key could not be kept in {path} ({exc}), and the old one there "
                "signs them back in at the next start. Delete that file, or fix "
                "what keeps it from being written, and run /sign-out-all again."
                + remembers)
    log.info("/sign-out-all: a new sign-in key, and %d signed-in connection(s) "
             "closed", closed)
    return (f"Signed every browser out of this hub, and closed the {closed} "
            "connection(s) signed-in browsers had open: each signs in again with "
            "the password." + remembers + " Another hub of this account keeps "
            "taking the old sign-in until it restarts.")


def _close_signed_in_sockets() -> int:
    """Close every socket a browser signed in to open under a key replaced
    since (_signed_out), telling the page it must sign in again; how many.
    Without a running event loop there are no sockets: 0."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return 0
    signed_out = [ws for ws in _ws_clients if _signed_out(ws)]
    for ws in signed_out:
        loop.create_task(_close_signed_out(ws))
    return len(signed_out)


def _signed_out(ws: Any) -> bool:
    """Whether the socket *ws* was let in by a sign-in made under a key the
    hub has replaced since: the middleware marked it with the key's
    generation (SIGNED_IN_SCOPE_KEY).  A socket that signed in to nothing
    (the LAN's) is not."""
    # A socket the tests make has no ASGI scope: it signed in to nothing.
    generation = (getattr(ws, "scope", None) or {}).get(SIGNED_IN_SCOPE_KEY)
    mw = _auth_middleware
    return (generation is not None and mw is not None
            and generation != mw.signin_generation)


#: How long a signed-out socket is given to carry what is already on its way
#: to it -- /sign-out-all's own answer, when it is the one that asked.
_SIGN_OUT_DRAIN = 2.0


async def _close_signed_out(ws: Any) -> None:
    """Close the socket *ws* as one whose sign-in is no longer valid; its
    handler sees the disconnect and tears it down as any other.  Once what
    is queued for it is sent: the tab that ran /sign-out-all is signed out
    too, and must see what the command said first.  As a tab that left, not
    one asleep (_note_how_it_ended), so its session's idle timer runs."""
    _leaving_ws.add(ws)
    await asyncio.sleep(0.25)               # the command's answer, still to queue
    await ws_channel.drain(ws, _SIGN_OUT_DRAIN)
    with contextlib.suppress(Exception):    # gone meanwhile
        await ws.close(code=WS_CLOSE_SIGN_IN,
                       reason="Signed out: sign in again with the password.")


#: How to turn external access on, quoted verbatim wherever we have to explain
#: it — startup log, refusal body, ``/status``.  One string so the instructions
#: cannot drift apart between the places a user might actually read them.
EXTERNAL_HOWTO = (
    "To allow access from outside the LAN, set BOTH the switch and a password,\n"
    "best kept in a file only you can read:\n"
    "  --external-access on --external-password-file \"<file>\"\n"
    "or the equivalent environment variables:\n"
    "  ORCH2_EXTERNAL_ACCESS=on\n"
    "  ORCH2_EXTERNAL_PASSWORD_FILE=<file>\n"
    "(--external-password \"<password>\" or ORCH2_EXTERNAL_PASSWORD=<password>\n"
    "give it as it is; on a command line, any process can read it)"
)

#: Said once, in the startup line that says external access is on: the hub
#: serves plain HTTP, so a remote client's password and everything after it
#: cross the network as they are.
EXTERNAL_PLAIN_HTTP = (
    "Remote connections are unencrypted HTTP: the password and everything on "
    "the page cross the network readable by anyone on the way. Reach the hub "
    "through a VPN such as Tailscale or WireGuard rather than a forwarded "
    "port (README, \"Accessing the hub from other devices\").")


class ExternalAuthPolicy(NamedTuple):
    """The resolved non-LAN access decision.

    *password* is None whenever external access is refused, which is what the
    middleware keys off — so a policy that is off, or on-but-passwordless,
    cannot accidentally authenticate anyone.  *warn* is set only for the
    misconfiguration (on, no password), and says why there is none: "off" is
    the intended default and must not nag.  *caution* is said of a password in
    force that is kept unsafely (_password_file_caution).  *trust_tailscale*:
    a connection between two Tailscale addresses passes as the LAN's do.
    *lan_trust*: which addresses pass with no password (``--lan-trust``),
    and *lan_trust_problem* why it is "off" for a variable that named none.
    """

    enabled: bool
    password: str | None
    warn: str | None
    caution: str | None = None
    trust_tailscale: bool = False
    lan_trust: str = "on"
    lan_trust_problem: str | None = None


#: The policy this hub serves with (build_app); None until it serves.
_external_auth: ExternalAuthPolicy | None = None


def _resolve_external_auth(config: Config | None) -> ExternalAuthPolicy:
    """Decide whether non-LAN clients are allowed in, and with what password.

    Two independent inputs, because the dangerous state has to be *reachable
    and refused* rather than unreachable:

    * the switch — ``--external-access on|off``, else ``ORCH2_EXTERNAL_ACCESS``,
      else **off**, as the Config carries it (config._launch_switch);
    * the password — the value or the file *config* carries
      (config._launch_external_password), else none.  The file is read here,
      and only when the switch is on.  **There is no built-in default.**
      Shipping one (this was ``"uncommon11"``) means every install is
      reachable from the internet with a password published in the source.

    Outcomes:

    * off → refused.  The default, and silent: it is what the user asked for.
    * on + password → allowed.
    * on + no password → **refused, with a warning** saying why: none given,
      or its file unreadable, empty or more than one line.  Turning the switch
      on is a clear statement of intent, so failing open would be indefensible
      and failing silently would be baffling; the operator is told, and stays
      shut.

    Whether a connection between two Tailscale addresses counts as the LAN's
    (``--trust-tailscale``) and which addresses count as the LAN
    (``--lan-trust``) ride along, whatever the switch says.

    Called at startup, once a process: by build_app, whose result is what
    ``/status`` reports rather than a second reading of a file that may have
    changed since, and by a ``--detach`` launch for its terminal.
    """
    enabled = getattr(config, "external_access", False) is True
    trust = getattr(config, "trust_tailscale", False) is True
    who = {"trust_tailscale": trust,
           "lan_trust": getattr(config, "lan_trust", "on"),
           "lan_trust_problem": getattr(config, "lan_trust_problem", None)}

    if not enabled:
        return ExternalAuthPolicy(False, None, None, **who)
    password, why = _configured_password(config)
    if password is None:
        return ExternalAuthPolicy(False, None, (
            f"external access is ON but {why} — refusing all "
            "non-LAN connections.\n" + EXTERNAL_HOWTO), **who)
    path = getattr(config, "external_password_file", None)
    caution = None
    if path and os.name == "posix":
        with contextlib.suppress(OSError):      # gone since: nothing to say
            caution = _password_file_caution(path, os.stat(path).st_mode)
    return ExternalAuthPolicy(True, password, None, caution, **who)


def _configured_password(config: Config | None) -> tuple[str | None, str]:
    """The password *config* gives -- the one in its file, read now, else its
    value -- and, when it gives none, why: ``(password, "")`` or ``(None,
    reason)``, the reason worded to follow "external access is ON but".

    A whitespace-only value counts as no password: it is a typo or an empty
    environment variable, never a deliberate secret.  So does a launch whose
    two variables disagree (Config.external_password_problem).
    """
    problem = getattr(config, "external_password_problem", None)
    if problem:
        return None, problem
    path = getattr(config, "external_password_file", None)
    if path:
        return _read_password_file(path)
    value = getattr(config, "external_password", None)
    password = (value or "").strip() or None
    return password, "" if password else (
        "no password is set (give one with --external-password-file "
        "\"<file>\" or ORCH2_EXTERNAL_PASSWORD_FILE)")


#: The longest password file read: a file longer than this is not one.
_PASSWORD_FILE_MAX = 4096


def _read_password_file(path: str) -> tuple[str | None, str]:
    """The password held in the file *path*, as ``_configured_password``
    returns it.

    The file holds the password and nothing else: UTF-8 (a BOM allowed), or
    UTF-16 with a BOM, which Windows PowerShell 5's ``>`` writes.  Whitespace
    around it -- the newline an editor or ``echo`` ends it with -- is not part
    of it, as for the flag.  A file that cannot be read, is not a regular
    file, is longer than _PASSWORD_FILE_MAX, is not text, is empty, holds
    more than one line or holds control characters, which no browser sends
    (a NUL after each letter: UTF-16 without its BOM), gives no password
    rather than a guess at one, and the reason names the file but never
    quotes it.  Not a regular file: a pipe or
    a device (``/dev/zero``, ``/dev/stdin``) would hang the start or fill
    memory, and a ``--detach`` child or a restart could not read a pipe its
    launch was given.
    """
    try:
        # Checked before it is opened, for a plain reason where a directory
        # cannot be opened at all (Windows); and again on what was opened,
        # without blocking, in case a pipe took the file's place between.
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None, f"its password file {path} is not a regular file"
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None, f"its password file {path} is not a regular file"
            data = f.read(_PASSWORD_FILE_MAX + 1)
    except OSError as exc:
        return None, (f"its password file {path} could not be read "
                      f"({exc.strerror or type(exc).__name__})")
    if len(data) > _PASSWORD_FILE_MAX:
        return None, (f"its password file {path} is longer than any password "
                      f"({_PASSWORD_FILE_MAX} bytes at most)")
    utf16 = data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
    try:
        password = data.decode("utf-16" if utf16 else "utf-8-sig").strip()
    except UnicodeDecodeError:
        return None, (f"its password file {path} is not "
                      f"{'UTF-16' if utf16 else 'UTF-8'} text")
    if not password:
        return None, f"its password file {path} is empty"
    if "\0" in password:
        return None, (f"its password file {path} holds NUL characters "
                      "(UTF-16 saved without a BOM?)")
    if len(password.splitlines()) > 1:
        return None, f"its password file {path} holds more than one line"
    if any(ord(c) < 32 or 0x7F <= ord(c) < 0xA0 for c in password):
        return None, f"its password file {path} holds control characters"
    return password, ""


def _external_auth_report(policy: ExternalAuthPolicy,
                          cfg: Config | None) -> list[tuple[int, str]]:
    """What a hub says at startup of who may reach it from outside, as
    (logging level, line): which of the three states it is in -- silence is
    how an operator ends up believing remote access works when it doesn't,
    or, far worse, not noticing that it does -- what is unsafe about its
    password file, which addresses it trusts (``--lan-trust``, Tailscale), and
    a uvicorn that believes anyone's ``X-Forwarded-For``.  *policy* is what
    _resolve_external_auth made of *cfg*.  build_app logs the lines; a
    ``--detach`` launch prints the warnings in its own terminal
    (_external_auth_notes)."""
    lines: list[tuple[int, str]] = []
    if policy.warn:
        lines.append((logging.WARNING, f"SECURITY: {policy.warn}"))
    elif policy.enabled:
        path = getattr(cfg, "external_password_file", None)
        lines.append((logging.WARNING,
                      "external access: ON — non-LAN clients must supply the "
                      f"password{f' in {path}' if path else ''}. {EXTERNAL_PLAIN_HTTP}"))
    else:
        lines.append((logging.INFO, "external access: off (LAN/loopback only). "
                      + EXTERNAL_HOWTO.replace("\n", " ")))
    if policy.caution:
        lines.append((logging.WARNING, f"SECURITY: {policy.caution}"))
    if policy.lan_trust_problem:
        lines.append((logging.WARNING, f"SECURITY: {policy.lan_trust_problem}"))
    if policy.lan_trust == "loopback":
        lines.append((logging.INFO,
                      "LAN trust: loopback (--lan-trust loopback): only this "
                      "machine connects with no password; the LAN's devices "
                      "sign in as outside ones do"))
    elif policy.lan_trust == "off" and policy.enabled:
        lines.append((logging.INFO,
                      "LAN trust: off (--lan-trust off): every browser signs in "
                      "with the password, this machine's too; this machine's "
                      f"own launches show the local token in {local_token_path()}"))
    elif policy.lan_trust == "off":
        lines.append((logging.WARNING,
                      "SECURITY: --lan-trust off, and external access is "
                      + ("refused" if policy.warn else "off")
                      + ": every browser is refused, this machine's too, as none "
                      "can give a password. Give one: --external-access on "
                      "--external-password-file \"<file>\""))
    extra = tuple(getattr(cfg, "allowed_hosts", ()) or ())
    lines.append((logging.INFO,
                  "Host names: a request is let in sent to localhost, an IP "
                  "address, this machine's own names (its host name, with "
                  ".local, "
                  + ("its full name " if getattr(cfg, "lan_trust", "on") == "on"
                     else "not its full name, which the network's DNS gives, "
                          "under --lan-trust " + str(getattr(cfg, "lan_trust", "on"))
                          + ", ")
                  + "and its Tailscale name, looked up as the hub starts)"
                  + (f", or {', '.join(extra)} (--allowed-host)" if extra else "")
                  + "; one sent to any other name is refused (DNS rebinding). "
                  "--allowed-host NAME lets in another"))
    if getattr(cfg, "allowed_hosts_problem", None):
        lines.append((logging.WARNING, cfg.allowed_hosts_problem))
    allow = _forwarders_trusted_blindly()
    if allow:
        lines.append((logging.WARNING,
                      f"FORWARDED_ALLOW_IPS is {allow!r}, which trusts every "
                      "address: uvicorn takes any client's word for its own "
                      "address (X-Forwarded-For). The hub asks such a request "
                      "for the password all the same, as one a proxy passed on, "
                      "but its log names whatever address the client claimed. "
                      "Name your proxy's address instead"))
    if policy.trust_tailscale:
        own = sorted(str(a) for a in _tailnet_view().own)
        if own:
            lines.append((logging.INFO,
                          "Tailscale trusted (--trust-tailscale): a connection from "
                          "a Tailscale address to this machine's own "
                          f"({', '.join(own)}) passes with no password, as the "
                          "LAN's do"))
        else:
            lines.append((logging.WARNING,
                          "Tailscale trusted (--trust-tailscale), but this machine "
                          "has no Tailscale address yet: until Tailscale is up, a "
                          "tailnet connection is an outside one"))
    return lines


def _forwarders_trusted_blindly() -> str | None:
    """``FORWARDED_ALLOW_IPS``, which uvicorn reads from the hub's
    environment (its ``proxy_headers`` are on), when it trusts every
    address's ``X-Forwarded-For`` -- ``*``, or a network of no prefix;
    else None."""
    value = os.environ.get("FORWARDED_ALLOW_IPS")
    for item in (value or "").split(","):
        item = item.strip()
        if item == "*":
            return value
        with contextlib.suppress(ValueError):
            if item and ipaddress.ip_network(item, strict=False).prefixlen == 0:
                return value
    return None


def _external_auth_notes(cfg: Config) -> list[str]:
    """What a ``--detach`` launch prints in its terminal: the warnings of
    _external_auth_report, which its headless child logs only after its
    console has gone to the null device.  Read as the child will read it,
    from the same file."""
    return [line for level, line in
            _external_auth_report(_resolve_external_auth(cfg), cfg)
            if level >= logging.WARNING]


def _password_file_caution(path: str, mode: int) -> str | None:
    """What to say of the password file *path*, whose permission bits are
    *mode*, when users other than its owner may read it, or change it to a
    password they know; else None.  POSIX only: on Windows the bits say
    nothing of who may read a file, and its ACL is not checked."""
    if mode & (stat.S_IRGRP | stat.S_IROTH | stat.S_IWGRP | stat.S_IWOTH):
        return (f"the external password file {path} can be read or changed by "
                f"other users ({stat.filemode(mode)}); make it yours alone: "
                f"chmod 600 {path}")
    return None


# ---------------------------------------------------------------------------
# Static files — serve the web UI
# ---------------------------------------------------------------------------

STATIC_DIR = Path(__file__).parent / "static"


@_route("get", "/", response_model=None)
async def index(request: Request):
    """Serve the frontend entry point, with theme CSS injected.

    What the address asks for, none of which a GET does itself -- a link or
    an image on any web page can send a browser here, and over plain HTTP
    to a LAN address no browser says which (resolved-issues.md):

    - ``/?resume``             -- the session picker (resume.html).
    - ``/?resume=<id|title>``, ``/?cwd=<dir>`` (or both) -- switch the hub's
      own session: the page that asks first (switch.html), which POSTs
      ``/api/switch``.
    - ``/?open=<id>``, ``/?new=1`` (with ``cwd``, ``account``) -- the chat
      page, which asks the hub over its socket, and the hub asks it to
      confirm unless the link was the hub's own page's (_ask_first).
    - ``/?rid=<rid>``, ``/?lobby=1`` -- the chat page, attaching to a running
      session or the lobby, which sets nothing going.

    A hub waiting in its picker serves the chat page here like any other; a
    tab that attaches to the session still to be picked is sent to the
    picker over its socket (``_send_initial_state``).
    """
    resume_param = request.query_params.get("resume")
    cwd_param = request.query_params.get("cwd")

    # ?open / ?new / ?rid are the page's: it opens, starts or attaches to a
    # runtime of its own, cwd and account being the session's.  Not the hub's
    # own session switched (the hub's default runtime repointed).
    _client_launch = (
        request.query_params.get("open") is not None
        or request.query_params.get("new") is not None
        or request.query_params.get("rid") is not None
    )

    if not _client_launch and resume_param == "":
        return _serve_page("resume.html", fallback="<h1>Session Picker</h1>")
    if not _client_launch and (resume_param or cwd_param):
        return _serve_page("switch.html", fallback="<h1>Switch the hub's session</h1>"
                           "<p>No switch.html here.</p>", csp=CHAT_PAGE_CSP)

    return _serve_page("index.html", fallback="<h1>orchestrator2</h1><p>No index.html yet.</p>",
                       csp=CHAT_PAGE_CSP)


@_route("post", "/api/switch")
async def api_switch(body: dict[str, Any]) -> dict[str, Any]:
    """Switch the hub's own session to another session (*resume*, an id or
    a title), another directory (*cwd*), or both, as an address's
    ``?resume=`` and ``?cwd=`` ask once the page they open has asked the
    user (switch.html).  A POST, which another site's page cannot make
    (_cross_site), with a JSON body.  Answers ``url``, where the tab is to
    go, or ``error``."""
    resume = str(body.get("resume") or "").strip() or None
    cwd = str(body.get("cwd") or "").strip() or None
    if not resume and not cwd:
        return {"ok": False, "error": "Nothing to switch to: no session and no directory."}
    # As the picker's: a switch while another is under way would build two.
    async with _PICK_LOCK:
        ok, err = await _reconfigure(resume=resume, cwd=cwd)
    if not ok:
        return {"ok": False, "error": err}
    return {"ok": True, "url": _THE_HUBS_SESSION}


#: Where a tab is sent to see the hub's own session -- the one ``?resume=``,
#: ``?cwd=`` or the picker has just switched.  Not ``/``: a tab there lands in
#: the lobby, a session list that reads as one more picker.
_THE_HUBS_SESSION = "/?rid=default"

#: The ``--resume`` picker, where a tab for a session still to be picked goes.
_THE_PICKER = "/?resume"


#: The chat page runs only its own script files: no inline script, no
#: ``javascript:`` URL, no event handler written into the page.  It renders
#: what models write, and a model can be led by what it reads into writing
#: markup -- a ``[text](javascript:...)`` link got through once.  The page has
#: none of those itself (tests/test_chat_page_policy.py), so this costs it
#: nothing, and closes the whole class rather than each way in.  Nor may
#: another site's page show it in a frame, to have clicks land on it that
#: were meant for something else: a browser that says where a request comes
#: from is refused such a frame anyway (_cross_site), but over plain HTTP to
#: a LAN address none says.
CHAT_PAGE_CSP = ("script-src 'self'; object-src 'none'; base-uri 'self'; "
                 "frame-ancestors 'self'")


def _serve_page(filename: str, *, fallback: str = "",
                csp: str | None = None) -> HTMLResponse:
    """Read an HTML file from STATIC_DIR, inject theme CSS, and return it,
    under the Content-Security-Policy *csp* if one is given."""
    page = STATIC_DIR / filename
    if not page.exists():
        return HTMLResponse(fallback)
    html = page.read_text(encoding="utf-8")
    if theme:
        css = theme.to_css_overrides()
        if css:
            inject = f'<style id="theme-overrides">\n{css}\n</style>'
            html = html.replace("</head>", f"{inject}\n</head>", 1)
    headers = {"Cache-Control": "no-store, no-cache, must-revalidate"}
    if csp:
        headers["Content-Security-Policy"] = csp
    return HTMLResponse(html, headers=headers)


async def _reconfigure(
    *,
    resume: str | None = None,
    cwd: str | None = None,
) -> tuple[bool, str | None]:
    """Stop the current bridge, update config, and start a new bridge.

    Returns ``(True, None)`` on success or ``(False, error_message)``
    on failure.
    """
    global config, state, bridge, _picker_mode

    if config is None:
        return False, "server not initialised"

    # --- Resolve cwd ---
    new_cwd = config.cwd
    if cwd:
        resolved = str(Path(cwd).resolve(strict=False))
        if not Path(resolved).is_dir():
            return False, f"directory not found: {cwd}"
        new_cwd = resolved

    # --- Resolve resume ---
    new_resume: str | None = None
    if resume:
        # A session id, or the exact title of one session in the new cwd --
        # see session.resolve_session_ref.
        new_resume = resolve_session_ref(resume, new_cwd, config.config_dir)
        if find_session_dir(new_resume, config.config_dir) is None:
            several = sessions_titled(resume, new_cwd, config.config_dir)
            if len(several) > 1:
                # "Not found" is wrong here, and it is what sent the user of
                # three "OS F" sessions to rename the wrong one (2026-09-27).
                return False, (
                    f"{len(several)} sessions here are called '{resume}': "
                    + ", ".join(sid for sid, _t in several)
                    + ". /resume <id> picks one.")
            return False, f"session not found: {resume}"
        # The CLI looks for a session only in its own directory's project, so
        # one from another directory is resumed from there, unless a
        # directory was given with it.
        if not cwd:
            new_cwd = _session_dir(new_resume, config.config_dir) or new_cwd

    # The session about to be shown: the one resumed, or for /cwd the most
    # recent in the new directory; None for a new one.
    target = _session_to_open(new_resume, new_cwd, config.config_dir,
                              continue_recent=bool(cwd) and not config.no_continue)

    # Before anything is torn down, for every way in -- /resume, ?resume=,
    # ?cwd=, the picker: the session already shown is left running rather
    # than cut off mid-turn, and one that another CLI has, or that a move is
    # deleting, is refused.  Two CLIs on one session would both append to it.
    # A hub still in its picker shows none yet, but may have others open.
    if target is not None:
        if not _picker_mode and target == getattr(state, "session_id", None):
            return True, None
        why = await _why_not_resumable(target)
        if why:
            return False, why

    # Into the new directory before anything is torn down: one that has gone
    # (the tab's own, which a session that cannot be followed resumes in) is
    # an error while the tab still has a working session, not a dead tab.
    if new_resume or cwd:
        try:
            os.chdir(new_cwd)
        except OSError as exc:
            return False, f"cannot work in {new_cwd}: {exc.strerror or exc}"

    # --- Stop existing bridge ---
    # The session being left keeps the key it ran with.
    if _default_runtime is not None:
        _remember_session_key(_default_runtime)
    if bridge is not None:
        try:
            await bridge.stop()
        except Exception:
            log.warning("error stopping bridge during reconfigure", exc_info=True)

    # --- Build new config ---
    overrides: dict[str, Any] = {"cwd": new_cwd}
    if new_resume:
        overrides["resume"] = new_resume
    # The launch's --initial-prompt and --session-note were for the session
    # that launch opened.  In picker mode, that is the session being picked
    # now.  Afterwards this is /cwd or /resume moving the primary session
    # somewhere else, which must not be sent the launch's prompt again.
    if not _picker_mode:
        overrides["initial_prompt"] = None
        overrides["session_note"] = None
    # Its API key likewise: a key is its session's, so the session switched
    # to runs with its own, if it ran with one, and never with the one left.
    # The picker's key is for the session it picks.  A new conversation
    # that has not started yet has no id to leave its key with, so if it
    # stays a new conversation (/cwd that continues nothing) the key goes
    # with it; a session it switches to has its own.
    if _picker_mode:
        launch_key = config.api_key
    elif target is None and not getattr(state, "session_id", None):
        launch_key = config.api_key
    else:
        launch_key = None
    overrides["api_key"] = _session_key(target, launch_key)
    # And its own settings: the launch's are for the session it opens -- in
    # picker mode, the one being picked -- and any other session runs on its
    # own, kept by its id, else on the hub's (the launch's --model, --effort
    # and --no-thinking are those too) and at the default compaction.
    if not _picker_mode:
        overrides.update(compact_at=default_compact_at(config.model), auto_compact=False,
                         compact_at_given=False, auto_compact_given=False)
    config = dataclasses.replace(config, **overrides)

    # --- Reinitialise state + bridge ---
    # The State left goes, and what it kept on disk with it.
    text_store.drop_all(state)
    state = init_state_from_config(config)
    if _picker_mode:
        _launch_settings_to_state(config, state)
    _bcast = _default_runtime.broadcast if _default_runtime is not None else broadcast
    bridge = _new_bridge(config, state, _bcast)
    _bridge_ready.set()

    # Keep the default runtime pointing at the fresh config/state/bridge so the
    # ticker (which reads per-runtime state) and per-runtime routing see the
    # reconfigured session.  Its viewers (``_default_runtime.clients``) carry over.
    if _default_runtime is not None:
        _default_runtime.config = config
        _default_runtime.state = state
        _default_runtime.bridge = bridge

    if target is not None:
        state.session_id = target
        state.session_title = read_session_title(target, config.config_dir)
        bridge._initial_resume_id = target

    # Same rule as startup: the queue follows the session, so this has to run
    # once the session (if any) is decided.
    _attach_queue_persistence(state, config.cwd, config.config_dir)

    _picker_mode = False
    await bridge.start()
    log.info("reconfigured: resume=%s cwd=%s", new_resume, new_cwd)
    # Every tab on the hub's own session is shown the one it is on now -- not
    # only the one that asked: one left showing the old would send its
    # prompts to the new.
    if _default_runtime is not None:
        for viewer in list(_default_runtime.clients):
            try:
                await _send_initial_state(viewer)
            except Exception:
                log.debug("could not refresh a tab after reconfigure", exc_info=True)
    return True, None


# Serve static files with explicit no-cache headers.  Using a regular
# route (not app.mount) so the Cache-Control header is guaranteed to
# be set — Starlette middleware doesn't reliably intercept sub-apps.
# Scripts and the stylesheet say they are UTF-8: they hold literal non-ASCII
# characters (panels.js's ✕, …), and a script served without a charset is
# decoded as its page's encoding, or a browser's guess where there is none.
_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".html": "text/html",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".json": "application/json",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
}

@_route("get", "/static/{path:path}")
async def serve_static(path: str, request: Request):
    """Serve a static file with no-cache headers -- except the chat page,
    which is sent to ``/``: served from here it would run without its policy
    (CHAT_PAGE_CSP), and its address unseen by ``index``."""
    file_path = STATIC_DIR / path
    if not file_path.exists() or not file_path.is_file():
        return Response("Not found", status_code=404)
    # Security: ensure the resolved path is inside STATIC_DIR.
    try:
        file_path.resolve().relative_to(STATIC_DIR.resolve())
    except ValueError:
        return Response("Forbidden", status_code=403)
    # As resolved, not by name: Windows finds it as INDEX.HTML too.
    if file_path.resolve() == (STATIC_DIR / "index.html").resolve():
        query = request.url.query
        return RedirectResponse("/" + ("?" + query if query else ""), status_code=307)
    suffix = file_path.suffix.lower()
    media_type = _MIME_TYPES.get(suffix, "application/octet-stream")
    content = file_path.read_bytes()
    return Response(
        content,
        media_type=media_type,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

@_route("post", "/api/shutdown")
async def api_shutdown() -> dict[str, Any]:
    """Gracefully shut down the whole server process (all sessions).

    Used by ``--detach`` when a new server needs to take over the port
    occupied by an old instance, by the lobby "Shut down server" button,
    and for manual cleanup.  Stops *every* runtime's bridge (not just the
    default) so no SDK subprocesses are orphaned, tells connected tabs the
    server is going down, then hard-exits.
    """
    log.info("shutdown requested via /api/shutdown (%d runtimes)", len(runtimes))
    _stop_the_restart_with_the_hub()
    try:
        await _broadcast_shutdown("Server shut down from the lobby.")
    except Exception:
        pass
    await _stop_sessions_for_exit()
    # Schedule a hard exit after a short delay so the response gets sent.
    asyncio.get_event_loop().call_later(0.5, lambda: os._exit(0))
    return {"ok": True, "message": "shutting down"}


def _with_launch_cwd(argv: list[str], cwd: str) -> list[str]:
    """*argv*, the launch command, with its ``--cwd`` value replaced by *cwd*,
    the absolute directory it resolved to at launch.  ``api_restart`` copies
    the launch command, and a relative ``--cwd`` there (``--cwd .``) would be
    resolved again against wherever the hub is by then."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--cwd" and i + 1 < len(argv):
            out += ["--cwd", cwd]
            i += 2
            continue
        out.append("--cwd=" + cwd if a.startswith("--cwd=") else a)
        i += 1
    return out


def _replacement_launch(port: int, base: dict[str, str]
                        ) -> tuple[list[str], dict[str, str]]:
    """What a ⟳ Restart starts its replacement with, from this hub as it
    is now: the command line, serving *port*, and the environment, made
    from *base* (this process's, as the restart found it).  Asked again
    once the replacement is ready (_restart_in_place): this hub serves on
    while it starts, and what the replacement is to take over -- this
    hub's own session, the name and labels it goes by, the sessions' API
    keys -- may change meanwhile."""
    # Rebuild argv from our own launch command, normalising the bits that
    # must change for an in-place restart.  The external password goes in
    # its environment instead (below).
    argv = _without_password_flags(sys.argv)
    # The session the restart resumes.  The new process follows it to its own
    # directory (_settle_launch_resume), so the launch's --cwd is dropped with
    # it: after /cwd or /resume it can name a directory since deleted, which
    # would stop the new process before it got that far.
    sid = state.session_id if state is not None else None
    # A primary with no session id yet is a new conversation, and so is its
    # replacement, in the directory the primary is in now: continuing the most
    # recent session there would swap it for another one.  In picker mode
    # nothing has been chosen yet.
    fresh = state is not None and not sid and not _picker_mode
    child = [sys.executable, argv[0]]
    i = 1
    while i < len(argv):
        a = argv[i]
        if (sid or fresh) and a == "--cwd":
            i += 2
            continue
        if (sid or fresh) and a.startswith("--cwd="):
            i += 1
            continue
        # The launch's compaction is the resumed session's own by now, kept
        # by its id (_sync_session_settings) with any /autocompact since;
        # passed again, the launch's would undo that.  Its --model, --effort
        # and --no-thinking stay, as they are the hub's defaults too: the
        # replacement (--take-over) does not take them for the resumed
        # session's own (_launch_settings_to_state).
        if sid and a in ("--auto-compact", "--no-compact"):
            i += 1
            continue
        if sid and a == "--compact-at":
            i += 2
            continue
        if sid and a.startswith("--compact-at="):
            i += 1
            continue
        if a in ("--detach", "--open", "--copy", "--wait-port", "--start-fresh",
                 "--browser-picker", "--take-over",
                 "--skip-auto-login", "--no-continue", "--continue"):
            i += 1
            continue
        # Said again below as this hub resolved it: --open and --detach, which
        # turned it on, are not passed on, and an older --detach child's line
        # carries it beside the user's --no-auto-shutdown.
        if a == "--auto-shutdown":
            i += 1
            continue
        if a == "--port":
            i += 2
            continue
        if a.startswith("--port="):
            i += 1
            continue
        if a == "--resume":
            i += 1
            if i < len(argv) and not argv[i].startswith("-"):
                i += 1
            continue
        if a.startswith("--resume="):
            i += 1
            continue
        if a in ("--agent-name", "--agent-label"):
            i += 2
            continue
        if a.startswith(("--agent-name=", "--agent-label=")):
            i += 1
            continue
        # The account goes over in the environment, as this process resolved
        # it (below): the flag as typed could be relative, which the
        # replacement refuses, and it would override the environment.
        if a == "--config-dir":
            i += 2
            continue
        if a.startswith("--config-dir="):
            i += 1
            continue
        # The launch's one-shot inputs.  Its prompt went to the session it
        # opened, once; a restart is not that launch again, and kept, it sent
        # the prompt to the primary session after every restart.
        if a in ("--initial-prompt", "-p", "--session-note"):
            i += 2
            continue
        if (a.startswith(("--initial-prompt=", "--session-note="))
                or (a.startswith("-p") and not a.startswith("--"))):
            i += 1              # "-pTEXT", argparse's attached form
            continue
        child.append(a)
        i += 1
    # On by a launch that joined, rather than by this one's own flags: kept
    # (_turn_on_confirm_close never turns it off).
    if config is not None and config.confirm_close and "--confirm-close" not in child:
        child.append("--confirm-close")
    if config is not None and config.auto_shutdown:
        child.append("--auto-shutdown")
    # --take-over (config.take_over), which code of before the hand-over does
    # not know: a restart into such code (checked out to bisect, say) stops
    # at once on an unknown flag, and is called off, rather than run beside
    # this hub -- that code neither takes the port over nor waits to start
    # its sessions until this hub has gone.
    child.extend(["--port", str(port), "--skip-auto-login", "--take-over"])
    # Resume exactly the current primary session on the fresh process.
    if sid:
        child.extend(["--resume", sid])
    elif fresh:
        child.extend(["--start-fresh", "--cwd", config.cwd])
    elif _picker_mode:
        # Still to choose: the replacement is a picker again.
        child.append("--resume")
    # ...under the name it has *now*, rather than whatever the launch command
    # said: one that came from ORCH2_AGENT_NAME is no longer in the
    # environment (config.py consumes it), and the command line's is stale if
    # the session was named since.
    name = getattr(state, "agent_name", None) if state is not None else None
    if name:
        child.extend(["--agent-name", name])
    # ...and labels, likewise: a launch that reached it since may have
    # replaced the ones on the command line.
    for key, value in (getattr(state, "agent_labels", None) or {}).items():
        child.extend(["--agent-label", f"{key}={value}"])

    # Hand the account over: the replacement adopts it, as this one did.
    env = child_env(
        getattr(config, "config_dir", None) if config is not None else None, base=base)
    # The sessions' API keys go to the replacement in its environment, which
    # it empties at once: each by its session's id, the resumed primary's
    # included, for whenever the session is opened there.  A primary with no
    # session id yet -- a new conversation, or a picker still to choose -- is
    # the replacement's own launch again, so its key goes as the launch key.
    launch_key = (getattr(config, "api_key", None)
                  if state is not None and not sid else None)
    if launch_key:
        env["ANTHROPIC_API_KEY"] = launch_key
    # In one order whatever order the sessions gained or closed them in: the
    # restart compares this launch with one made again later (_restart_in_place).
    keys = _session_keys_to_hand_over()
    if keys:
        env[HANDOVER_KEYS_ENV] = json.dumps(keys, sort_keys=True)
    _hand_access_over(env, config)
    return child, env


@_route("post", "/api/restart")
async def api_restart() -> dict[str, Any]:
    """Restart the whole server process in place: the one in-place restart.

    Starts a fresh server that runs this process's launch command (so it
    picks up any code changes) and resumes the current primary session, and
    hands it this hub's port (_restart_in_place): this hub serves until the
    new one is ready, and leaves once it serves the same port -- or, if it
    does not, stops it and serves on, the answer saying why, as every lobby
    is told (_restart_notice).  A restart never moves the hub to another
    port.
    """
    global _restart_notice
    import subprocess

    port = config.port if config is not None else 8420

    # The replacement reads the password file afresh (_hand_access_over).
    # One that gives none now would have it refuse every outside connection,
    # the tab that asked for the restart perhaps among them: say so, and stay.
    _enforced = _external_auth
    if (_enforced is not None and _enforced.enabled
            and getattr(config, "external_password_file", None)):
        _password, _why = _configured_password(config)
        if _password is None:
            return {"ok": False,
                    "error": f"Not restarted: external access is on, but {_why}, "
                             "so the new server would refuse every connection "
                             "from outside the LAN. Fix the file, then restart; "
                             "or, to stop outside access, start the server again "
                             "without --external-access on."}

    base = dict(os.environ)

    # Give the replacement its OWN visible console rather than running it
    # headless.  Two reasons, both learned the hard way:
    #   * The SDK's ``claude`` CLI subprocess inherits the server's console.
    #     A headless (CREATE_NO_WINDOW) server has none, so Windows hands the
    #     child ``claude`` its *own* console window — the stray "claude" window.
    #     A real console for the server means the subprocess draws into it
    #     (no stray window).
    #   * A headless restart that fails to come up dies silently, leaving no
    #     server and no visible error.  A console makes the failure visible.
    # The old parent is about to exit, so the child gets a fresh console
    # (CREATE_NEW_CONSOLE) rather than sharing ours (which would close with us).
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        # CREATE_BREAKAWAY_FROM_JOB is essential: we're in a kill-on-close job
        # object (proc_guard) so our claude.exe children die with us.  The
        # replacement server must NOT — it has to outlive the process that
        # spawned it, or ⟳ Restart would shoot its own replacement the moment
        # we exit.  breakaway_flags() is 0 when no reaper is installed.
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_CONSOLE | proc_guard.breakaway_flags()
        )
    else:
        kwargs["start_new_session"] = True

    # Stdio is inherited, so the server's (and claude's) output shows in the
    # new console -- that's what makes a failed restart debuggable.
    if _restart_lock.locked():
        return {"ok": False, "error": "Not restarted: a restart is already under way."}
    async with _restart_lock:
        # Every lobby is told that one is under way -- why Restart is
        # refused meanwhile -- and every session tab, that a turn started
        # now may be cut off; and then, if it is called off, why
        # (_restart_called_off).  One that goes through reloads every tab
        # (_leave_for_the_replacement), and is left under way until then.
        before = _restart_notice
        starting = _new_restart_notice("starting", _RESTART_STARTING)
        answer: dict[str, Any] | None = None
        try:
            await _tell_tabs_of_restart()
            # This hub a restart's replacement whose old hub is still
            # stopping its CLIs: the next replacement waits only for this
            # one to exit, and would start its own on sessions that hub
            # still runs.
            await _the_old_hub_gone()
            answer = await _restart_in_place(port, kwargs,
                                             launch=lambda: _replacement_launch(port, base))
        finally:
            # Neither called off nor going -- refused, or raised: what every
            # lobby is told is what it was, if it is still to be told
            # (_say_restarted's, its time up meanwhile, is not).
            if _restart_notice is starting and not (answer or {}).get("ok"):
                _restart_notice = None if (before or {}).get("expired") else before
        if not answer.get("ok"):
            await _tell_tabs_of_restart()
        return answer


@_route("get", "/api/status")
async def api_status() -> dict[str, Any]:
    """Return current status bar + panel data."""
    if state is None or config is None:
        return {"status": {}, "panels": {}}
    return {
        "status": state_to_status_dict(state, config),
        "panels": state_to_panels_dict(state),
    }


@_route("get", "/api/ready")
async def api_ready() -> dict[str, Any]:
    """Trivial readiness probe used by the startup splash page.

    The instant-startup splash (served by a stdlib pre-server while
    fastapi/uvicorn load) polls this endpoint; once uvicorn is up it answers
    200 here and the splash redirects to the real app.  The pre-server itself
    answers 503 for this path, so a 200 unambiguously means "uvicorn serving".
    """
    return {"ready": True}


def _path_namespace() -> str:
    """Identity of the filesystem namespace this process interprets paths in.

    Two processes sharing this string resolve any absolute path to the same
    place; two that don't, don't — and hub reuse hands over nothing *but*
    absolute paths (``cwd``, ``config_dir``, session files).

    This is not hypothetical. WSL2 shares ``localhost`` with Windows, so a
    ``python3 server.py`` inside WSL probes port 8240, finds the *Windows* hub,
    and posts it ``cwd=/mnt/d/mypage/inhahe.com``. The Windows hub then does
    ``Path(...).resolve()``, which anchors a POSIX-looking absolute path to the
    current drive and silently invents ``D:\\mnt\\d\\mypage\\inhahe.com`` — a
    directory that has never existed. See resolved-issues.md.

    WSL distributions are separated too: they share ``/mnt/d`` but not ``/home``,
    so a hub in one cannot host a session rooted in another's home directory.
    """
    if sys.platform == "win32":
        return "win32"
    distro = os.environ.get("WSL_DISTRO_NAME")
    if distro:
        return f"wsl:{distro}"
    return sys.platform


@_route("get", "/api/whoami")
async def api_whoami() -> dict[str, Any]:
    """Identify this server so a new launch can decide whether to reuse it.

    A launcher probes this before binding a port: if a live orchestrator2 is
    already serving, the launch joins it — even across accounts — instead of
    starting a second server. Accounts are shareable; *path namespaces* are not,
    hence ``namespace``.  ``browser_host``: where that launch opens the
    browser at this hub (_browser_host).
    """
    return {
        "app": "orchestrator2",
        "pid": os.getpid(),
        "account": hub_account() or "",
        "port": getattr(config, "port", None) if config else None,
        "sessions": len(runtimes),
        "namespace": _path_namespace(),
        "browser_host": _browser_host,
    }


@_route("get", "/api/running")
async def api_running() -> dict[str, Any]:
    """This hub's live session registry — the metas the lobby renders.

    Exists so *another* hub can ask.  A machine runs one hub per account/port,
    and a session live in one of the others is invisible to
    ``runtimes``: the lobby learns it exists from a process scan
    (``proc_guard.map_foreign_session_holders``), which can see the cwd and the
    holder's pid but nothing about the conversation.  Everything a scan cannot
    observe — whether a turn is running, how many tabs are watching, the
    current title — used to be filled in with placeholders and rendered as
    fact.  Asking the hub that actually owns the session is the only way to
    know, and it already has the answer in memory.

    Deliberately no disk access and no locks: it is polled by peer hubs on
    their lobby tick, so it must be trivially cheap and must never be able to
    block on anything the caller can't see.  ``/api/status`` is not a
    substitute — it reports the *primary* session only, not the registry.
    """
    return {
        "running": [rt.meta() for rt in runtimes.values()],
        "port": getattr(config, "port", None) if config else None,
    }


@_route("post", "/api/session/close", response_model=None)
async def api_session_close(body: dict[str, Any]) -> dict[str, Any]:
    """Stop one live session by ``rid``, leaving the hub and its other
    sessions running.

    The HTTP twin of the lobby's per-session close button, so a session can
    also be stopped from a script or a terminal::

        curl -X POST http://localhost:8420/api/session/close \\
             -H "Content-Type: application/json" -d '{"rid": "s3"}'

    Contrast ``/api/shutdown``, which stops the whole process.

    **Answers only once the CLI has actually stopped**, so a caller learns the
    process is really gone rather than that a teardown was scheduled.  An idle
    session takes well under a second; one interrupted mid-turn takes around
    five (the turn is cancelled, then the subprocess is disconnected), so give
    the client a generous timeout — ``curl --max-time 5`` reports an empty
    reply for a busy session that is nonetheless closing fine.
    """
    return await close_runtime((body or {}).get("rid"))


@_route("post", "/api/session/launch", response_model=None)
async def api_session_launch(body: dict[str, Any]) -> dict[str, Any]:
    """Spin up (or reuse) a session runtime in this hub; return its ``rid``.

    Called over HTTP by a second launch that found this hub already running.
    Mirrors the WebSocket ``open``/``new`` lobby actions but is reachable
    before any browser tab has attached.  Every launch it handles is logged
    with what became of it, an exception included: one raised in a route
    otherwise reaches only uvicorn's own log, on a console a headless hub
    does not have.
    """
    try:
        return await _session_launch(body)
    except Exception as exc:
        log.exception("hub launch (cwd=%s resume=%s name=%s) failed",
                      body.get("cwd"), body.get("resume"), body.get("agent_name"))
        return {"ok": False, "error": str(exc)}


def _session_options(raw: Any) -> dict[str, bool]:
    """The session options (``config.SESSION_OPTIONS``) a launch's request
    sets, *raw* being what it sent for them: each known name with a true or
    false.  Anything else is ignored, as from a launch older or newer than
    this hub."""
    if not isinstance(raw, dict):
        return {}
    return {name: on for name, on in raw.items()
            if name in SESSION_OPTIONS and isinstance(on, bool)}


async def _session_launch(body: dict[str, Any]) -> dict[str, Any]:
    """``api_session_launch``, less the logging of what it raises."""
    if config is None:
        log.warning("hub launch not handled: the server is not initialised")
        return {"ok": False, "error": "server not initialised"}
    cwd = body.get("cwd")
    resume = (body.get("resume") or "").strip() or None
    no_continue = bool(body.get("no_continue"))
    model = (body.get("model") or "").strip() or None
    effort = (body.get("effort") or "").strip().lower() or None
    # "on" or "off" (a launch's --no-thinking); anything else leaves the
    # session's own, else the hub's.
    thinking = body.get("thinking") if body.get("thinking") in ("on", "off") else None
    config_dir = (body.get("config_dir") or "").strip() or None
    bell_on = (body.get("bell_on") or "").strip() or None
    cli_path = (body.get("cli_path") or "").strip() or None
    agent_name = (body.get("agent_name") or "").strip() or None
    # A JSON object of label -> value; anything else is ignored rather than
    # refusing the launch over the shape of an annotation (as _parse_labels).
    raw_labels = body.get("agent_labels")
    agent_labels = ({str(k).strip(): "" if v is None else str(v)
                     for k, v in raw_labels.items() if str(k).strip()}
                    if isinstance(raw_labels, dict) else {})
    # Not stripped: it is a prompt, sent as typed.  Whitespace alone is none.
    initial_prompt = body.get("initial_prompt")
    if not isinstance(initial_prompt, str) or not initial_prompt.strip():
        initial_prompt = None
    # Only for a session this launch opens: one already open has no cut-off
    # turn to finish.
    resume_interrupted_turn = body.get("resume_interrupted_turn") is True
    # For a session this launch opens -- None, from a launch that said
    # neither, keeps the hub's -- and turned on for one already open: the
    # launch asked for it.  Never turned off there, which would undo a
    # /resume-after-limit on typed in its tab.
    resume_after_limit = body.get("resume_after_limit")
    if not isinstance(resume_after_limit, bool):
        resume_after_limit = None
    # The session options the launch was given, for the session it opens,
    # open already or not; one it was not given keeps what the session has.
    session_options = _session_options(body.get("session_options"))
    confirm_close = body.get("confirm_close") is True
    # The launch's ANTHROPIC_API_KEY, for this session alone (see
    # HANDOVER_KEYS_ENV).
    api_key = body.get("api_key")
    api_key = (api_key.strip() if isinstance(api_key, str) else "") or None
    # This session's auto-compact threshold, in context tokens, and whether
    # the orchestrator compacts it at all; anything but a positive whole
    # number, or a true or false, is ignored, leaving the hub's.
    compact_at = body.get("compact_at")
    if isinstance(compact_at, bool) or not isinstance(compact_at, int) or compact_at <= 0:
        compact_at = None
    auto_compact = body.get("auto_compact")
    if not isinstance(auto_compact, bool):
        auto_compact = None

    # A title is resolved to its session's id first, as the hub's own startup
    # does -- left as the title, it became this runtime's session id until the
    # first turn (no transcript, "/rename: session <title> not found on disk")
    # and the reuse check below could never match the runtime already open.
    if resume:
        resume = await asyncio.to_thread(
            resolve_session_ref, resume, cwd or config.cwd, config_dir)

    # Resolve the on-disk session this launch would land on (an explicit
    # resume id, or — for a plain continue — the most recent session in cwd).
    # If a runtime is already hosting it, reuse that one so we never spin up a
    # second bridge against the same session file.
    target_sid = _session_to_open(resume, cwd or config.cwd, config_dir,
                                  continue_recent=not no_continue)
    # What the launch asked for, on the line that says what became of it.
    asked = (f"cwd={cwd or config.cwd} account={config_dir} resume={resume} "
             f"no_continue={no_continue} name={agent_name}")
    # A launch that did not choose its session may not rename it
    # (_rename_refusal), so the name the session goes by on disk is read
    # first: before the open sessions are searched, since no await may come
    # between that search and the reuse or the new runtime below, or two
    # launches of one closed session would both find it closed and open it
    # twice.
    disk = (await asyncio.to_thread(_disk_names, target_sid, config_dir)
            if agent_name and target_sid and not resume else None)
    # Whether another process holds it, likewise before the search: opened
    # here, its CLI would refuse it and the runtime park "already open
    # elsewhere" -- the launch is sent to the holder instead, as the lobby's
    # open is (_held_elsewhere).  Asked, and every process scanned, only of
    # a session this hub has not open, or has parked so: one it runs is
    # joined, whoever else may hold it.
    seen = _live_runtime_for(target_sid)
    holder = (await _held_by_another(target_sid)
              if target_sid and (seen is None or _parked_elsewhere(seen)) else None)
    existing = _live_runtime_for(target_sid)
    if existing is not None and holder is not None and _parked_elsewhere(existing):
        existing = None                 # a dead end, not a session to join
    note = None
    if existing is None and holder is not None:
        if holder.port is None and not resume and not no_continue:
            # Not a session the launch chose -- the directory's most recent
            # -- and held by what is no hub to send it to (a claude in a
            # terminal): a new one, as the launch is told.
            note = (f"The most recent session here is open in another process "
                    f"(pid {holder.holder_pid}), so this launch starts a new one.")
            log.info("hub launch (%s): %s is held by pid %s, no hub -- a new "
                     "session instead", asked, target_sid, holder.holder_pid)
            no_continue, target_sid, disk = True, None, None
        else:
            log.warning("hub launch (%s): %s is held by pid %s (port %s) — the "
                        "launch is sent there", asked, target_sid, holder.holder_pid,
                        holder.port)
            return {"ok": False, "error": "the session is open in another process",
                    "elsewhere": {"session_id": target_sid,
                                  "holder_pid": holder.holder_pid,
                                  "started": holder.started, "port": holder.port,
                                  "cwd": cwd or config.cwd,
                                  "account": config_dir or ""}}
    # Before anything else is applied, so that a refused launch changes
    # nothing -- not even the key below.
    if disk is not None:
        refusal = _rename_refusal(
            target_sid, _goes_by(disk, existing.state if existing is not None else None),
            agent_name, cwd=cwd or config.cwd)
        if refusal:
            log.warning("hub launch (%s): refused: %s", asked, refusal)
            return {"ok": False, "error": refusal, "refused": True}
    # A preference about tabs, not this session: on for the hub, before the
    # session is opened so that it has it too.
    if confirm_close:
        _turn_on_confirm_close()
    # The launch says what its session is billed to: without a key, that is
    # the account's login, whatever key the session ran with before.
    if target_sid and not api_key:
        if _session_api_keys.pop(target_sid, None):
            log.info("hub launch: session %s is no longer remembered with an "
                     "API key (a launch without one)", target_sid)
    if existing is not None:
        # Apply model/effort/thinking overrides from this launch to the
        # existing runtime so the launcher's --model / --effort /
        # --no-thinking take effect even when the session is already live:
        # as the session's own, on its State alone, where /model, /effort
        # and /thinking put them -- not its Config, which for the hub's own
        # session is the hub's.  Reconnect the bridge so the new options are
        # picked up by the SDK immediately.
        need_reconnect = False
        ex_st = existing.state
        ex_dir = getattr(existing.config, "config_dir", None)
        # Its bell set likewise, which needs no reconnect: it is read each
        # time the bell might ring.
        given = {name: value for name, value in
                 (("model", model), ("effort", effort), ("thinking", thinking),
                  ("bell_on", bell_on)) if value}
        if given and ex_st is not None:
            before = (ex_st.model, ex_st.effort, ex_st.thinking_enabled)
            for name, value in given.items():
                give_setting(ex_st, name, value)
            need_reconnect = (ex_st.model, ex_st.effort, ex_st.thinking_enabled) != before
            keep_own_settings(ex_st, ex_dir)
        # Compaction likewise, on the session alone.  Its CLI takes it with
        # the reconnect below, if there is one, else before the session's
        # next turn (SDKBridge._apply_compaction_before_turn).
        if ex_st is not None:
            if compact_at:
                ex_st._compact_at = compact_at  # type: ignore[attr-defined]
            if auto_compact is not None:
                ex_st._auto_compact = auto_compact  # type: ignore[attr-defined]
            if compact_at or auto_compact is not None:
                log.info("hub launch: auto-compact for rid=%s -> %s at %s",
                         existing.rid, auto_compact, compact_at)
                keep_own_compaction(ex_st, ex_dir)
        # And the CLI binary, which is fixed at connect time like the
        # model.  Config is frozen and shared by the runtime and its
        # bridge, so both get the replacement.
        if cli_path and getattr(existing.config, "cli_path", None) != cli_path:
            _replace_runtime_config(existing, cli_path=cli_path)
            need_reconnect = True
        # And its API key, likewise fixed at connect time.  A launch
        # without one takes the session off the key it has.
        if getattr(existing.config, "api_key", None) != api_key:
            _replace_runtime_config(existing, api_key=api_key)
            need_reconnect = True
            now_on = ("the API key of the launch that just opened it"
                      if api_key else
                      "its account's own login: the launch that just "
                      "opened it had no API key")
            log.info("hub launch: rid=%s session %s now runs on %s",
                     existing.rid, target_sid, now_on)
            # The reconnect cuts whatever the session was doing, so its
            # tabs are told why.
            await existing.broadcast({
                "type": "system_msg", "subtype": "info",
                "data": {"message": f"Reconnecting: this session now "
                                    f"runs on {now_on}."}})
        # And its labels and name: the launch described this session,
        # which happens to be open already.  Applied live, without the
        # reconnect -- see SDKBridge.adopt_agent_labels / adopt_agent_name.
        # Labels first, so a name change re-registers with them.
        if (agent_labels and existing.state is not None
                and existing.state.agent_labels != agent_labels
                and existing.bridge is not None):
            await existing.bridge.adopt_agent_labels(agent_labels)
        if (agent_name and existing.state is not None
                and existing.state.agent_name != agent_name
                and existing.bridge is not None):
            await existing.bridge.adopt_agent_name(agent_name)
        if (resume_after_limit is True and existing.state is not None
                and not existing.state.resume_after_limit
                and existing.bridge is not None):
            said = await existing.bridge.set_resume_after_limit(True)
            await existing.broadcast({"type": "system_msg", "subtype": "info",
                                      "data": {"message": said}})
        # The status ticker tells its tabs, a tick from now.
        if existing.state is not None:
            for name, on in session_options.items():
                set_session_option(existing.state, name, on)
        if need_reconnect and existing.bridge is not None:
            # Route the reconnect through the worker's event queue rather
            # than ``asyncio.create_task(bridge.reconnect())``.  A reconnect
            # run in a *foreign* task **kills the worker**: the SDK's
            # subprocess transport enters an anyio task group for its stderr
            # reader inside whichever task called ``connect()`` (the worker),
            # and its ``close()`` does ``cancel_scope.cancel()`` from
            # whichever task calls ``disconnect()``.  anyio delivers that
            # cancellation to the scope's *host* task — the worker, parked in
            # ``event_queue.get()`` — and the SDK swallows the resulting
            # "exited in a different task" RuntimeError under
            # ``suppress(Exception)``.  Net effect: the reconnect appears to
            # succeed, ``stop_event`` stays clear, the bridge/state/sockets
            # all look healthy, and the worker task is silently dead, so
            # every later prompt sits in the event queue forever and the
            # session shows "idle" while ignoring input.  See resolved-issues.md,
            # "A silently-cancelled worker made a session ignore every prompt".
            existing.bridge.event_queue.put_nowait(("connect", ""))
        # And its prompt.  The launch asked for this session to be sent
        # it, and the session happens to be open already, so it is queued
        # like a prompt typed there: sent when the session is next free,
        # and echoed then.  Not twice, if the same launch runs again
        # before it has gone out.
        if (initial_prompt and existing.state is not None
                and initial_prompt not in existing.state.queued_prompts):
            existing.state.queued_prompts.append(initial_prompt)
            log.info("hub launch: initial prompt queued for rid=%s",
                     existing.rid)
        log.info("hub launch (%s): session %s is already open as %s",
                 asked, target_sid, existing.rid)
        return {"ok": True, "rid": existing.rid, "reused": True}
    try:
        rt = await _create_runtime(cwd=cwd, resume=resume, no_continue=no_continue,
                                   model=model, effort=effort, thinking=thinking,
                                   config_dir=config_dir, bell_on=bell_on,
                                   cli_path=cli_path, agent_name=agent_name,
                                   agent_labels=agent_labels,
                                   initial_prompt=initial_prompt,
                                   resume_interrupted_turn=resume_interrupted_turn,
                                   api_key=api_key, compact_at=compact_at,
                                   auto_compact=auto_compact, seed_id=target_sid,
                                   resume_after_limit=resume_after_limit,
                                   session_options=session_options)
    except Exception as exc:
        log.exception("hub launch (%s) failed", asked)
        return {"ok": False, "error": str(exc)}
    log.info("hub launch (%s): opened as %s (session %s)",
             asked, rt.rid, target_sid or "new")
    return {"ok": True, "rid": rt.rid, **({"note": note} if note else {})}


def _parked_elsewhere(rt: Any) -> bool:
    """Whether runtime *rt* parked, its CLI refusing a session another
    process holds (connect_blocked_msg, set for DuplicateSessionError
    alone)."""
    return bool(getattr(getattr(rt, "state", None), "connect_blocked_msg", None))


@_route("get", "/api/completions")
async def api_completions() -> dict[str, Any]:
    """Return all slash commands for tab-complete."""
    return {"commands": get_command_completions()}


# ---------------------------------------------------------------------------
# Session picker API (for --resume graphical picker)
# ---------------------------------------------------------------------------

def _format_age(mtime: float) -> str:
    """Human-readable age from mtime (e.g. '3h ago', '2d ago')."""
    if mtime <= 0:
        return "?"
    delta = time.time() - mtime
    if delta < 60:
        return "just now"
    if delta < 3600:
        m = int(delta / 60)
        return f"{m}m ago"
    if delta < 86400:
        h = int(delta / 3600)
        return f"{h}h ago"
    d = int(delta / 86400)
    if d == 1:
        return "yesterday"
    if d < 30:
        return f"{d}d ago"
    if d < 365:
        mo = int(d / 30)
        return f"{mo}mo ago"
    y = d / 365
    return f"{y:.1f}y ago"


def _format_size(size: int) -> str:
    """Human-readable file size."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _truncate(s: str | None, max_len: int) -> str:
    """Truncate with ellipsis."""
    if not s:
        return ""
    if len(s) <= max_len:
        return s
    return s[: max_len - 1] + "\u2026"


@_route("get", "/api/sessions")
async def api_sessions() -> dict[str, Any]:
    """Return all projects and their sessions for the picker UI.

    In a thread: it reads every session file of the account, and a hub
    waiting in its picker may be running other sessions meanwhile.
    """
    return await asyncio.to_thread(_sessions_payload)


def _sessions_payload() -> dict[str, Any]:
    """``/api/sessions``'s answer.  **Blocking.**"""
    projects = list_projects()
    result: list[dict[str, Any]] = []
    for proj in projects:
        sessions = list_sessions_for_project(Path(proj["project_dir"]))
        formatted: list[dict[str, Any]] = []
        for s in sessions:
            formatted.append({
                "session_id": s["session_id"],
                "title": s.get("title"),
                "first_user_msg": _truncate(s.get("first_user_msg"), 120),
                "last_user_msg": _truncate(s.get("last_user_msg"), 120),
                "age": _format_age(s.get("mtime", 0)),
                "msg_count": s.get("msg_count", 0),
                "size": _format_size(s.get("size", 0)),
                "mtime": s.get("mtime", 0),
            })
        result.append({
            "project_slug": proj["project_slug"],
            "cwd": proj.get("cwd"),
            "session_count": proj["session_count"],
            "newest_mtime": proj["newest_mtime"],
            "age": _format_age(proj["newest_mtime"]),
            "sessions": formatted,
        })
    # The picker says whose sessions these are: the hub's account only.
    return {"projects": result, "account": account_label()}


@_route("post", "/api/resume")
async def api_resume(body: dict[str, Any]) -> dict[str, Any]:
    """Select a session from the picker and start the SDK bridge.

    The picker in a hub waiting in it, or the one ``/resume`` opens in a
    running hub's own session; the latter switches that session, as
    ``/?resume=<id>`` does.  Answers ``url``, where the tab is to go.
    """
    session_id = (body.get("session_id") or "").strip()
    if not session_id:
        return {"ok": False, "error": "No session_id provided"}
    # One pick at a time: two tabs picking while the bridge is still being
    # built would both pass the picker-mode check, and start it twice.
    async with _PICK_LOCK:
        return await _resume_picked(session_id)


#: Serialises ``api_resume``.
_PICK_LOCK = asyncio.Lock()


async def _resume_picked(session_id: str) -> dict[str, Any]:
    """``api_resume``'s work, under ``_PICK_LOCK``."""
    global _picker_mode

    if not _picker_mode:
        # Open in another session of this hub: that one's tab, as /resume
        # goes to it.
        live = _live_runtime_for(session_id)
        if live is not None and live is not _default_runtime:
            return {"ok": True, "session_id": session_id, "url": f"/?rid={live.rid}"}
        ok, err = await _reconfigure(resume=session_id)
        if not ok:
            return {"ok": False, "error": err}
        return {"ok": True, "session_id": session_id, "url": _THE_HUBS_SESSION}

    why = await _why_not_resumable(session_id)
    if why:
        return {"ok": False, "error": why}

    # In picker mode the bridge is built off the hot path — wait for it.
    if bridge is None:
        await _bridge_ready.wait()
    assert bridge is not None and config is not None and state is not None

    # Verify the session exists on disk (scoped to this runtime's account).
    session_dir = find_session_dir(session_id, config.config_dir)
    if session_dir is None:
        return {"ok": False, "error": f"Session {session_id} not found"}

    # Update state with session info.
    state.session_id = session_id
    title = read_session_title(session_id, config.config_dir)
    if title:
        state.session_title = title
    # The session picked is this launch's: its key, else the one it ran with.
    if not config.api_key and _default_runtime is not None:
        key = _session_key(session_id)
        if key:
            _replace_runtime_config(_default_runtime, api_key=key)

    # Resumed from the directory it ran in: the CLI looks for a session only
    # in its own directory's project, and starts in the Config's cwd.
    resolved = _session_dir(session_id, config.config_dir)
    if resolved and _default_runtime is not None:
        os.chdir(resolved)
        _replace_runtime_config(_default_runtime, cwd=resolved)
        log.info("switched cwd to %s for session %s", resolved, session_id[:8])
    # Its queue, kept for it in that directory, comes back as on any open.
    _attach_queue_persistence(state, config.cwd, config.config_dir)

    # Start the bridge with the selected session.
    bridge._initial_resume_id = session_id
    _picker_mode = False
    await bridge.start()

    log.info("resumed session %s", session_id[:8])
    return {"ok": True, "session_id": session_id, "title": title,
            "url": _THE_HUBS_SESSION}


# ---------------------------------------------------------------------------
# Pending-prompt queue API
# ---------------------------------------------------------------------------

def _resolve_queue_rt(body: dict[str, Any] | None = None,
                      ) -> tuple[SessionRuntime | None, State | None, SDKBridge | None]:
    """Resolve runtime/state/bridge for a queue API call.

    The frontend includes ``rid`` in each request body.  Falls back to the
    module-level globals (= default runtime) when ``rid`` is absent or
    doesn't match a live runtime — backwards-compatible with older clients.
    """
    rid = (body or {}).get("rid") if body else None
    rt = _runtime_by_rid(rid) if rid else None
    if rt is not None:
        return rt, rt.state, rt.bridge
    # Fallback: module-level globals (default runtime).
    return _default_runtime, state, bridge


async def _broadcast_queue_update(rt: SessionRuntime | None = None) -> None:
    """Push a runtime's queue state to that session's viewers.

    Defaults to the default runtime (used by the REST queue endpoints, which
    operate on the primary session).
    """
    rt = rt or _default_runtime
    if rt is None or rt.state is None:
        return
    items = [
        {"index": i, "text": text}
        for i, text in enumerate(rt.state.queued_prompts)
    ]
    await rt.broadcast({"type": "queue_update", "queue": items})


async def _enqueue_prompt(
    rt: SessionRuntime | None,
    prompt: str,
    *,
    echoed_by: Any = None,
) -> bool:
    """Hand a user prompt to a runtime's bridge, echoing it to the transcript.

    Every prompt the user causes to run has to appear as a "you:" message, and
    there is exactly one producer that echoes on its own: the browser's
    optimistic echo in ``app.js send()``, which fires only when it believes the
    session is idle and reports itself via ``client_echoed``; the handler turns
    that into ``echoed_by=<that socket>``.  Everything else
    that puts ``("message", …)`` on the event queue — the queue panel's green
    send arrow and ``/queue send`` (both of which *remove* the prompt from the
    queue, so the panel stops showing it too), ``/graphify``, any command
    forwarding a payload — is a REST call or a server-side synthesis with no
    echo anywhere. Those prompts used to run with no trace of what was asked:
    an answer appearing under no question.

    Echoing here rather than where the bridge *consumes* the prompt is
    deliberate. The event queue carries plain ``(kind, payload)`` tuples with
    nowhere to put an echo flag, and the single ``State`` slot that used to
    stand in for one was overwritten whenever two prompts were in flight.
    Enqueue time is the one moment we still know who produced the prompt.

    Returns False if the runtime has no bridge yet (caller should fall back to
    the pending queue), or if the session is parked unable to connect (the
    prompt is rejected with the real reason rather than dropped onto an
    event_queue nobody is reading).
    """
    if rt is None or rt.bridge is None:
        return False
    # Session refused to connect (e.g. already open in another process) and is
    # parked waiting for /connect.  Enqueuing here would land the prompt on an
    # event_queue the parked worker isn't draining as a turn, so the tab's
    # watchdog would wrongly report "worker may be wedged".  Reject it and
    # re-surface the actual reason (also covers a tab that attached after the
    # original broadcast and never saw it).
    _blocked = getattr(rt.state, "connect_blocked_msg", None) if rt.state else None
    if _blocked:
        await rt.broadcast({
            "type": "system_msg",
            "subtype": "error",
            "data": {"message": _blocked},
        })
        return False
    # If the previous turn ended on a compaction its "Turn N completed" marker
    # is still pending; emit it before this prompt so the transcript doesn't
    # read "you: … / Turn N completed".  See SDKBridge.flush_pending_turn_end.
    await rt.bridge.flush_pending_turn_end()
    # Tell every viewer about the prompt, skipping only the socket that already
    # drew it optimistically.  This used to be a boolean ``client_echoed`` that
    # suppressed the broadcast outright, which meant "the sender rendered it"
    # was read as "everyone has it": with the session open in two tabs the
    # prompt appeared only where it was typed, while both tabs went on to show
    # the reply to it (reported 2026-09-06).
    #
    # One socket rather than a flag, so "echoed, but by whom?" — the state that
    # made that bug expressible — cannot be represented at all.
    await rt.broadcast({"type": "user_message", "content": prompt},
                       exclude=echoed_by)
    rt.bridge.event_queue.put_nowait(("message", prompt))
    return True


async def _forward_cli_command(rt: SessionRuntime, text: str) -> None:
    """Hand a CLI-native slash command to this session's own CLI.

    Not echoed as something the user said to the model: the user typed our
    `/rename`, which already answered; this is its side effect on the CLI.

    **Not through the prompt queue**, busy or not.  The bridge runs it as a
    short exchange when the CLI is next idle (``request_cli_command``): never
    into a running turn, where the CLI can absorb and drop it
    (``absorbed_mid_turn``, measured 2026-09-16), and not as a queued prompt,
    which is echoed as "You: ..." when sent and which "merge all" would glue
    onto the user's next prompt -- the CLI would take that prompt as part of
    the title.

    Skipped when there is no connected CLI to tell: the name is passed on
    every connect anyway (``CLAUDE_CODE_SESSION_NAME``), so the next CLI starts
    with it.
    """
    st = getattr(rt, "state", None)
    br = getattr(rt, "bridge", None)
    if st is None or br is None or getattr(br, "client", None) is None:
        return
    if getattr(st, "connect_blocked_msg", None):
        return
    br.request_cli_command(text)


@_route("post", "/api/queue/delete")
async def api_queue_delete(body: dict[str, Any]) -> dict[str, Any]:
    """Delete a pending prompt by index."""
    rt, st, br = _resolve_queue_rt(body)
    if st is None:
        return {"ok": False, "error": "not ready"}
    idx = body.get("index")
    if not isinstance(idx, int) or idx < 0 or idx >= len(st.queued_prompts):
        return {"ok": False, "error": f"invalid index: {idx}"}
    removed = st.queued_prompts[idx]
    del st.queued_prompts[idx]
    await _broadcast_queue_update(rt)
    return {"ok": True, "removed": _truncate(removed, 80)}


@_route("post", "/api/queue/send")
async def api_queue_send(body: dict[str, Any]) -> dict[str, Any]:
    """Send a queued prompt by index.

    If idle, pops the prompt and puts it on the event queue so the bridge
    picks it up immediately.  If busy, moves it to the front of the queue
    so it executes next when the current turn ends.
    """
    rt, st, br = _resolve_queue_rt(body)
    if st is None or br is None:
        return {"ok": False, "error": "not ready"}
    idx = body.get("index")
    if not isinstance(idx, int) or idx < 0 or idx >= len(st.queued_prompts):
        return {"ok": False, "error": f"invalid index: {idx}"}
    prompt = st.queued_prompts[idx]
    # Sent by the user now, so theirs, even if the hub queued it: a
    # HubPrompt's text alone, which nothing the hub decides drops.
    if st.busy:
        if idx == 0:
            # Already first in line.
            if isinstance(prompt, HubPrompt):
                st.queued_prompts[0] = str(prompt)
                await _broadcast_queue_update(rt)
            return {"ok": True, "already_next": True}
        # Move to front so it's the next prompt after the current turn.
        del st.queued_prompts[idx]
        st.queued_prompts.appendleft(str(prompt))
        await _broadcast_queue_update(rt)
        return {"ok": True, "moved_to_front": True}
    del st.queued_prompts[idx]
    # REST call — the browser does no optimistic echo for the send arrow, so
    # the backend owes the transcript this one.
    await _enqueue_prompt(rt, str(prompt))
    await _broadcast_queue_update(rt)
    return {"ok": True, "sent": _truncate(prompt, 80)}


@_route("post", "/api/queue/edit")
async def api_queue_edit(body: dict[str, Any]) -> dict[str, Any]:
    """Edit a pending prompt by index.

    Also clears the editing lock atomically so the bridge doesn't send
    the old text before the update arrives.
    """
    rt, st, br = _resolve_queue_rt(body)
    if st is None or br is None:
        return {"ok": False, "error": "not ready"}
    idx = body.get("index")
    text = (body.get("text") or "").strip()
    if not isinstance(idx, int) or idx < 0 or idx >= len(st.queued_prompts):
        return {"ok": False, "error": f"invalid index: {idx}"}
    if not text:
        return {"ok": False, "error": "text cannot be empty"}
    # Update text and clear editing lock in one step.
    st.queued_prompts[idx] = text
    st.queue_editing_index = None
    await _broadcast_queue_update(rt)
    # Wake the bridge if idle so it can send the (now updated) prompt.
    if st.queued_prompts and not st.busy:
        br.event_queue.put_nowait(("wakeup", "queue-edit-done"))
    return {"ok": True}


@_route("post", "/api/bg/kill")
async def api_bg_kill(body: dict[str, Any]) -> dict[str, Any]:
    """Kill a background task's process tree, on the user's say-so.

    Deliberately manual.  We can prove a task is producing nothing and burning
    no CPU, but not that it is *finished* -- a task blocked on something about
    to arrive looks identical to one blocked forever.  So the panel reports
    what it observed and the person reading it decides; nothing here fires on a
    timer.
    """
    rt, st, br = _resolve_queue_rt(body)
    if st is None or br is None:
        return {"ok": False, "error": "not ready"}
    task_id = (body.get("task_id") or "").strip()
    if not task_id:
        return {"ok": False, "error": "task_id required"}
    if task_id not in st.background_tasks:
        return {"ok": False, "error": "no such task"}
    ok = await br.kill_bg_task(task_id)
    return {"ok": ok}


@_route("post", "/api/bg/dismiss")
async def api_bg_dismiss(body: dict[str, Any]) -> dict[str, Any]:
    """Take a finished background agent's row off the panel, with what the
    agent said: kept for the user until they dismiss it.  For the session,
    not the tab: every tab on it drops the row, and a tab that attaches
    later never sees it (SDKBridge.dismiss_bg_rows).  ``seq``, if given, is
    the row's as the tab showed it: a task that has ended again since is
    another ending, and is left."""
    rt, st, br = _resolve_queue_rt(body)
    if st is None or br is None:
        return {"ok": False, "error": "not ready"}
    task_id = (body.get("task_id") or "").strip()
    if not task_id:
        return {"ok": False, "error": "task_id required"}
    rows = [(task_id, _sent_int(body.get("seq")))]
    unread = _unread_refusal(st, rows, body)
    if unread:
        return unread
    if not await br.dismiss_bg_rows(rows):
        return {"ok": False, "error": "no such finished task"}
    return {"ok": True}


@_route("post", "/api/bg/dismiss-finished")
async def api_bg_dismiss_finished(body: dict[str, Any]) -> dict[str, Any]:
    """Take every finished row a tab showed off the background panel, kept
    or still in its grace, with what their agents said: ``rows``, each
    ``{"task_id", "seq"}``, as the tab drew them when the user asked.  The
    rows the tab saw, not whatever has finished by now: a task that ends
    between the click and this has a row, and a report, the user has not
    seen.  A running task is never dismissed.  For the session, as one row
    is (``api_bg_dismiss``).  Answers how many went."""
    rt, st, br = _resolve_queue_rt(body)
    if st is None or br is None:
        return {"ok": False, "error": "not ready"}
    rows = body.get("rows")
    if not isinstance(rows, list):
        return {"ok": False, "error": "rows required"}
    named = [(row["task_id"].strip(), _sent_int(row.get("seq"))) for row in rows
             if isinstance(row, dict) and isinstance(row.get("task_id"), str)
             and row["task_id"].strip()]
    unread = _unread_refusal(st, named, body)
    if unread:
        return unread
    return {"ok": True, "dismissed": await br.dismiss_bg_rows(named)}


def _unread_refusal(st: Any, rows: list[tuple[str, int | None]],
                    body: dict[str, Any]) -> dict[str, Any] | None:
    """The answer refusing a dismissal of *rows* that would throw away texts
    their agents said that were never on screen (``unseen_in_rows``), unless
    the user said to (``confirmed`` true); None to go ahead.  A page that
    asks first sends ``confirmed`` false until the user has said yes, and is
    answered how many and of how many agents, to ask with.  One from before
    this sends nothing, and dismisses as it always did."""
    if body.get("confirmed") is not False:
        return None
    texts, agents = unseen_in_rows(st, rows)
    if not texts:
        return None
    return {"ok": False, "error": "unseen", "unseen": texts, "agents": agents}


@_route("post", "/api/bg/seen")
async def api_bg_seen(body: dict[str, Any]) -> dict[str, Any]:
    """What a tab has had on screen of what background agents said, while
    it was in sight: ``seen``, by agent (its tool use), ranges ``[first k,
    last k]`` of its texts, numbered among its own
    (``tool_manager.mark_agent_seen``).  For the session, so a text read in
    one tab, or on another computer, is read: dismissing a row asks first
    only while its agent said something never seen.  Answers ``unseen``, how
    many are left unseen, by agent; the other tabs' rows say so with the
    next panels the status ticker sends, not one broadcast per report --
    scrolling a list reports as it goes, and it matters only to a click."""
    _rt, st, _br = _resolve_queue_rt(body)
    if st is None:
        return {"ok": False, "error": "not ready"}
    seen = body.get("seen")
    if not isinstance(seen, dict):
        return {"ok": False, "error": "seen required"}
    unseen = {}
    for agent, ranges in seen.items():
        if isinstance(agent, str) and isinstance(ranges, list):
            mark_agent_seen(st, agent, ranges)
            rec = st.bg_agent_texts.get(agent)
            if rec is not None:
                unseen[agent] = agent_unseen(rec)
    return {"ok": True, "unseen": unseen}


def _sent_int(value: Any) -> int | None:
    """A whole number a tab sent -- a background row's ``seq``, a text's
    ``n``, a page's ``cursor`` -- or None for none, or for anything else."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# -- Texts kept on disk, given on asking (text_store) --------------------------
#
# A tab is sent, as things happen and when it attaches, only what is drawn at
# once; what the user opens is asked for then, a page at a time, from the
# session's text store.  Two routes serve every kind: a page, and one text of
# a list whole.  Each answer is one request's, never a broadcast, and at most
# a page of text, or the one text asked for.


def _agent_texts_of(st: Any, key: str) -> dict[str, Any] | None:
    """Whether *st* keeps texts of the background agent *key* (the tool use
    that started it), and what an answer says of it besides the texts: how
    many it said.  None for one it does not: dismissed, cleared, or never
    this session's."""
    rec = st.bg_agent_texts.get(key)
    return None if rec is None else {"count": rec["count"]}


#: The kinds of text kept as lists (text_store.append) a tab may ask for,
#: each with what says whether a key of it is the session's to give (None:
#: it is not), and what the answer carries besides.
_TEXT_KINDS: dict[str, Callable[[Any, str], dict[str, Any] | None]] = {
    text_store.AGENT_TEXTS: _agent_texts_of,
}


def _in_transcript(table: str, reader: Callable[..., Any], st: Any, key: str,
                   *more: Any) -> Callable[[], Any] | None:
    """Where else what a tab asks for of the tool use *key* -- a long result,
    a call's long input fields, an image -- may be read from: the record the
    history found it in, in the session's transcript (``State.<table>``:
    ``history_results`` or ``history_inputs``), by *reader*, a session
    function taking the transcript, the record's offset, *key* and *more*.
    None for what no history the tabs were sent had."""
    where = getattr(st, table).get(key)
    if where is None:
        return None
    return functools.partial(reader, Path(where[0]), where[1], key, *more)


#: What a side panel's row is not sent (state_to_panels_dict) and reads when
#: it is opened, made from the session's state on asking -- the hub holds
#: the input of every tool call a panel shows, and every task's command,
#: whole: a tool call's input as JSON, by its tool use (the tools panel), and
#: a background task's command, by its task (the background panel).
PANEL_TOOL_INPUT = "tool-input"
PANEL_TASK_COMMAND = "task-command"


def _panel_tool_input(st: Any, key: str) -> Callable[[], str] | None:
    """The input of the tool call *key* that the tools panel shows --
    running, or finished and still on it -- as JSON, whole; None for a call
    the panel shows no longer.  The record is found here, on the event loop,
    which is what changes the state; the JSON is made by what this returns,
    once, on the first page asked for, and kept with the record while the
    panel shows the call: a long input is read a page at a time, and made
    again for each page, reading it would cost as its size squared."""
    info = st.active_tools.get(key) or st.completed_panel_tools.get(key)
    if info is None:
        return None

    def made() -> str:
        if "input_json" not in info:
            info["input_json"] = json.dumps(info.get("input"), ensure_ascii=False, default=str)
        return info["input_json"]
    return made


def _panel_task_command(st: Any, key: str) -> Callable[[], str] | None:
    """The whole command of the background task *key* that the background
    panel shows, running or finished; None for one it shows no longer, or
    one with none."""
    info = st.background_tasks.get(key) or st.completed_panel_bg.get(key) or {}
    command = info.get("command")
    if not isinstance(command, str):
        return None
    return lambda: command


#: The kinds of text kept as documents (text_store.put), each one text read
#: from its start a page at a time (text_store.read), with where else a key
#: of it may be read from than the store (None: nowhere) -- for the panels'
#: kinds, the only place.  Any key is the session's to give -- its store is
#: its own State's, and holds only what it kept -- and whether it is kept is
#: found when it is read.  A kind in neither table is refused.
_DOCUMENTS: dict[str, Callable[[Any, str], Callable[[], str | None] | None]] = {
    text_store.TOOL_RESULTS: functools.partial(_in_transcript, "history_results",
                                               tool_result_text),
    text_store.TOOL_INPUTS: functools.partial(_in_transcript, "history_inputs",
                                              tool_input_text),
    text_store.TASK_OUTPUTS: lambda _st, _key: None,
    PANEL_TOOL_INPUT: _panel_tool_input,
    PANEL_TASK_COMMAND: _panel_task_command,
}

#: The documents made from the state, never kept: paged by the route itself.
_PANEL_KINDS = frozenset((PANEL_TOOL_INPUT, PANEL_TASK_COMMAND))


def _text_asked(body: dict[str, Any]) -> tuple[Any, str, str, dict[str, Any]] | dict[str, Any]:
    """(state, kind, key, what the kind says of it) for a request for texts
    of a session, or the answer refusing it."""
    _rt, st, _br = _resolve_queue_rt(body)
    if st is None:
        return {"ok": False, "error": "not ready"}
    kind, key = body.get("kind"), body.get("key")
    known = _TEXT_KINDS.get(kind) if isinstance(kind, str) else None
    document = isinstance(kind, str) and kind in _DOCUMENTS
    if (known is None and not document) or not isinstance(key, str) or not key:
        return {"ok": False, "error": "kind and key required"}
    about = {} if document else known(st, key)
    if about is None:
        return {"ok": False, "error": "not kept"}
    return st, kind, key, about


@_route("post", "/api/text/page")
async def api_text_page(body: dict[str, Any]) -> dict[str, Any]:
    """A page of the texts a session keeps on disk of one thing (text_store),
    for a tab that opens it: ``kind`` and ``key``, and ``cursor``, as the
    page before said.

    Of a list (``agent``, a background agent's texts, for its row's list,
    keyed by the agent's tool use), for an earlier page, ``before``, the
    oldest ``n`` the tab has.  Answers ``items`` -- oldest first, each with
    ``n``, ``text``, ``cut`` (characters left out of a text longer than a
    page) and what else its kind keeps -- ``more`` (whether there are
    earlier ones), ``cursor``, and what the kind says besides (an agent's
    ``count``).

    Of a document (``_DOCUMENTS``: ``result``, a tool's result, keyed by
    its tool use; ``input``, the long fields of a tool call's input, likewise;
    ``output``, a finished task's output or summary, by the key its line was
    sent; ``tool-input`` and ``task-command``, a panel row's whole input or
    command, by its tool use or task), ``after``, the ``n`` of the last page
    the tab has, none for the
    first.  Answers that page, ``items`` (one, or none
    past the end), with ``more`` and ``rest`` (whether characters come
    after it, and how many) -- or ``not kept``."""
    asked = _text_asked(body)
    if isinstance(asked, dict):
        return asked
    st, kind, key, about = asked
    if kind in _PANEL_KINDS:
        # Made from the state, never kept: paged here, off the event loop,
        # not through the store, which would look for its file in vain.
        after = _sent_int(body.get("after"))
        made = _DOCUMENTS[kind](st, key)
        page = None if made is None else await asyncio.to_thread(
            lambda: text_store.page_of(made(), -1 if after is None else after))
        if page is None:
            return {"ok": False, "error": "not kept"}
    elif kind in _DOCUMENTS:
        after = _sent_int(body.get("after"))
        page = await text_store.read(st, kind, key, -1 if after is None else after,
                                     _sent_int(body.get("cursor")),
                                     _DOCUMENTS[kind](st, key))
        if page is None:
            return {"ok": False, "error": "not kept"}
    else:
        page = await text_store.page(st, kind, key, _sent_int(body.get("before")),
                                     _sent_int(body.get("cursor")))
    return {"ok": True, **about, **page}


@_route("post", "/api/text/whole")
async def api_text_whole(body: dict[str, Any]) -> dict[str, Any]:
    """One text a session keeps on disk, whole -- ``kind``, ``key`` and its
    ``n`` -- for a tab that was sent it cut and asks for the rest.  Its size
    is what was said in it: one message of an agent's, as long as a model's
    reply can be."""
    asked = _text_asked(body)
    if isinstance(asked, dict):
        return asked
    st, kind, key, _about = asked
    if kind in _DOCUMENTS:
        # Read a page at a time: whole, one could be as long as anything.
        return {"ok": False, "error": "a document is read a page at a time"}
    n = _sent_int(body.get("n"))
    text = None if n is None else await text_store.whole(st, kind, key, n)
    if text is None:
        return {"ok": False, "error": "not kept"}
    return {"ok": True, "n": n, "text": text}


#: An image is the hub's address's to vouch for only as an image: no other
#: use of it is sniffed, it runs nothing if opened on its own, and it is kept
#: by no cache once its block lets go of it.
_IMAGE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}


@_route("get", "/api/image", response_model=None)
async def api_image(rid: str = "", key: str = "", n: int = -1):
    """Image *n* of the result of the tool use *key*, in the session *rid*:
    its own bytes, as its own media type, for the canvas a tab draws when
    the block is opened -- not base64 in JSON, a third larger and parsed
    twice.  Kept by the session's text store (a live result's), else read
    from the transcript (one in the history); only a PNG, JPEG, GIF or WebP
    is given (``result_images.image_type``).  404 for one that is not
    kept."""
    _rt, st, _br = _resolve_queue_rt({"rid": rid} if rid else None)
    if st is None or not key or n < 0:
        return Response("not kept", status_code=404, headers=_IMAGE_HEADERS)
    data = await text_store.read_bytes(st, text_store.RESULT_IMAGES,
                                       result_images.key(key, n),
                                       _in_transcript("history_results", tool_result_image,
                                                      st, key, n))
    kind = result_images.image_type(data)
    if kind is None:
        return Response("not kept", status_code=404, headers=_IMAGE_HEADERS)
    return Response(data, media_type=kind, headers=_IMAGE_HEADERS)


@_route("post", "/api/queue/editing")
async def api_queue_editing(body: dict[str, Any]) -> dict[str, Any]:
    """Notify the server that the user is editing (or finished editing) a queue item.

    While a queue item is being edited, the bridge will hold off on
    sending it so the user can finish their edit first.
    """
    rt, st, br = _resolve_queue_rt(body)
    if st is None or br is None:
        return {"ok": False, "error": "not ready"}
    idx = body.get("index")  # int to start editing, None to stop
    if idx is not None and not isinstance(idx, int):
        return {"ok": False, "error": "index must be int or null"}
    st.queue_editing_index = idx
    if idx is None and st.queued_prompts and not st.busy:
        # Edit finished and bridge is idle — wake it up to send the prompt.
        br.event_queue.put_nowait(("wakeup", "queue-edit-done"))
    return {"ok": True}


@_route("post", "/api/queue/merge")
async def api_queue_merge(body: dict[str, Any]) -> dict[str, Any]:
    """Merge all queued prompts into one, separated by newlines."""
    rt, st, _br = _resolve_queue_rt(body)
    if st is None:
        return {"ok": False, "error": "not ready"}
    if len(st.queued_prompts) < 2:
        return {"ok": False, "error": "need at least 2 prompts to merge"}
    merged = "\n".join(st.queued_prompts)
    st.queued_prompts.clear()
    st.queued_prompts.append(merged)
    await _broadcast_queue_update(rt)
    return {"ok": True, "count": 1}


# ---------------------------------------------------------------------------
# Todos (plan) API
# ---------------------------------------------------------------------------

@_route("post", "/api/todos/clear")
async def api_todos_clear() -> dict[str, Any]:
    """Remove completed items from the plan panel."""
    if state is None:
        return {"ok": False, "error": "not ready"}
    state.current_todos = [
        t for t in state.current_todos
        if t.get("status") != "completed"
    ]
    _bcast = _default_runtime.broadcast if _default_runtime is not None else broadcast
    await _bcast(_status_snapshot(state, config))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Theme / settings API
# ---------------------------------------------------------------------------

@_route("get", "/api/theme")
async def api_theme() -> dict[str, Any]:
    """Return current theme tokens, grouped for the settings UI."""
    t = theme or load_theme()
    return {
        "groups": t.groups(),
        "saved_colors": load_saved_colors(),
        "presets": list(PRESET_THEMES.keys()),
    }


@_route("post", "/api/theme")
async def api_theme_update(body: dict[str, Any]) -> dict[str, Any]:
    """Update one or more theme tokens and persist to theme.conf."""
    global theme
    if theme is None:
        theme = load_theme()

    changes = body.get("tokens", {})
    errors: list[str] = []
    for name, value in changes.items():
        if not theme.set_token(name, value):
            errors.append(f"invalid: {name}={value}")

    save_theme(theme)
    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "css": theme.to_css_overrides(),
    }


@_route("post", "/api/theme/preset")
async def api_theme_preset(body: dict[str, Any]) -> dict[str, Any]:
    """Apply a preset theme."""
    global theme
    name = body.get("name", "default")
    overrides = PRESET_THEMES.get(name)
    if overrides is None:
        return {"ok": False, "error": f"unknown preset: {name}"}
    theme = Theme(overrides)
    save_theme(theme)
    return {"ok": True, "css": theme.to_css_overrides(), "groups": theme.groups()}


@_route("post", "/api/theme/reset")
async def api_theme_reset() -> dict[str, Any]:
    """Reset all tokens to defaults."""
    global theme
    theme = Theme()
    save_theme(theme)
    return {"ok": True, "css": "", "groups": theme.groups()}


@_route("post", "/api/theme/saved-colors")
async def api_saved_colors(body: dict[str, Any]) -> dict[str, Any]:
    """Add or remove a saved colour swatch."""
    action = body.get("action", "add")
    color = body.get("color", "")
    if action == "add":
        ok = save_color(color)
    elif action == "remove":
        ok = remove_saved_color(color)
    else:
        return {"ok": False, "error": f"unknown action: {action}"}
    return {"ok": ok, "saved_colors": load_saved_colors()}


@_route("get", "/settings", response_model=None)
async def settings_page():
    """Serve the theme settings page."""
    page = STATIC_DIR / "settings.html"
    if page.exists():
        return FileResponse(page, media_type="text/html")
    return HTMLResponse("<h1>Settings</h1><p>settings.html not found.</p>")


# ---------------------------------------------------------------------------
# Auto-shutdown — exit when all browser tabs have closed
# ---------------------------------------------------------------------------

def _cancel_shutdown_timer() -> None:
    global _shutdown_timer
    if _shutdown_timer is not None and not _shutdown_timer.done():
        _shutdown_timer.cancel()
        _shutdown_timer = None


def _maybe_start_shutdown_timer() -> None:
    global _shutdown_timer
    if _ws_clients:
        return  # still have connected tabs
    if not _has_had_clients:
        return  # never had a tab yet (startup / picker mode)
    if config is None or not config.auto_shutdown:
        return  # only auto-shutdown when enabled (--open, --detach, --auto-shutdown)
    _cancel_shutdown_timer()
    _shutdown_timer = asyncio.create_task(
        _shutdown_after_grace(), name="shutdown-timer"
    )


#: The longest a hub about to exit waits for its files' lanes
#: (file_replace.drain): each write or removal there waits out a refusal for
#: about a second at most, and a removal that failed for good is tried again.
_SETTLE_FILES_S = 5.0


async def _settle_files() -> None:
    """Let what this hub asked of its files' lanes -- a wakeup's record
    cleared, a queue emptied -- be made before it exits: ``os._exit`` ends
    the lanes' threads where they are, and a record cleared but not yet
    removed is acted on again at the next start (file_replace.drain)."""
    if not await asyncio.to_thread(file_replace.drain, _SETTLE_FILES_S):
        log.warning("exiting with writes or removals of the hub's files not made "
                    "after %.0fs", _SETTLE_FILES_S)


async def _stop_sessions_for_exit() -> None:
    """Stop every session's bridge as the hub exits -- the lobby's Shut down,
    the auto-shutdown, a restart's old hub, Ctrl+C -- its scheduled loop
    restored at the next start (SDKBridge.stop), one that fails to stop
    costing only itself; then let what their stops asked of the files'
    lanes be made (_settle_files).  All at once: each reaps a CLI, which can
    take seconds, and a restart's old hub is ended at
    _RESTART_EXIT_DEADLINE, which one after another a hub of many sessions
    would outrun -- its later sessions never stopped, nor their files
    settled."""
    stopping = [rt for rt in runtimes.values() if rt.bridge is not None]
    outcomes = await asyncio.gather(*(rt.bridge.stop(hub_exiting=True) for rt in stopping),
                                    return_exceptions=True)
    for rt, outcome in zip(stopping, outcomes):
        if isinstance(outcome, BaseException):
            log.error("could not stop %s's bridge as the hub exits", rt.rid,
                      exc_info=outcome)
    await _settle_files()


async def _shutdown_after_grace() -> None:
    """Wait for the grace period, then exit if no tabs reconnected -- for
    good once it begins: a tab that connects while the sessions stop does
    not call it off (_cancel_shutdown_timer), which would leave a hub with
    its sessions stopped that refuses every restart as shutting down."""
    global _shutdown_timer
    await asyncio.sleep(_SHUTDOWN_GRACE_SECONDS)
    if not _ws_clients:
        log.info(
            "no browser tabs connected for %ds — shutting down",
            _SHUTDOWN_GRACE_SECONDS,
        )
        if _shutdown_timer is asyncio.current_task():
            _shutdown_timer = None
        _stop_the_restart_with_the_hub()
        # Let every runtime's bridge clean up, then hard-exit.  os._exit
        # avoids blocking on uvicorn's graceful-shutdown timeout.
        await _stop_sessions_for_exit()
        os._exit(0)


# ---------------------------------------------------------------------------
# Attach / detach — move a tab between the lobby and a session runtime
# ---------------------------------------------------------------------------

async def _attach_ws(ws: WebSocket, rt: SessionRuntime) -> None:
    """Attach *ws* to runtime *rt* and send it that session's initial state.

    Detaches from any previous runtime first (arming that runtime's idle
    timer if it's now viewer-less) and refreshes the lobby viewer counts.
    """
    old = _ws_runtime.get(ws)
    if old is not None and old is not rt:
        old.discard_client(ws)
        _maybe_start_idle_timer(old, departing=ws)
    lobby_clients.discard(ws)
    _cancel_idle_timer(rt)
    rt.add_client(ws)
    _ws_runtime[ws] = rt
    await _send_initial_state(ws)
    await _push_session_list()   # viewer counts changed


def _missed_since(ws: WebSocket,
                  rt: SessionRuntime) -> list[ws_channel.Outgoing] | None:
    """What a reconnecting tab missed of *rt*'s stream, from its ``?resume=``
    (``<epoch>.<seq>``) -- or None when it has to be sent the full history."""
    try:
        epoch, _dot, seq = (ws.query_params.get("resume") or "").partition(".")
        position = int(seq)
    except (ValueError, AttributeError):
        return None
    if not epoch:
        return None
    return rt.replay_since(epoch, position)


async def _resume_ws(ws: WebSocket, rt: SessionRuntime,
                     missed: list[ws_channel.Outgoing]) -> None:
    """Reattach a tab whose socket dropped, sending only what it missed.

    No ``clear_screen`` and no history: it still shows everything up to the
    drop.  Fresh snapshots, because state moved on meanwhile, then the missed
    messages in order, as the text the replay kept.  Everything from here to
    the last enqueue is
    synchronous -- ``ws_channel.send`` does not await -- so no broadcast can
    land between the replay and the live stream after it, and none is lost or
    doubled: the tab joins ``rt.clients`` at the same instant as the replay's
    last message is queued.
    """
    old = _ws_runtime.get(ws)
    if old is not None and old is not rt:
        old.discard_client(ws)
    lobby_clients.discard(ws)
    _cancel_idle_timer(rt)
    state, config = rt.state, rt.config
    ws_channel.send(ws, {"type": "attached", "session": rt.meta(),
                         "epoch": rt.epoch, "seq": rt.seq, "resumed": True,
                         "hears": HUB_HEARS})
    if state is not None and config is not None:
        ws_channel.send(ws, _status_snapshot(state, config))
    ws_channel.send(ws, {"type": "restart_hint", "hint": _restart_hint()})
    for msg in missed:
        ws_channel.send(ws, msg)
    rt.add_client(ws)
    _ws_runtime[ws] = rt
    log.info("tab resumed %s at #%d: %d missed message(s), no history reload",
             rt.rid, rt.seq, len(missed))
    await _push_session_list()   # viewer counts changed


def _log_reconnect_reason(ws: WebSocket, rid: str | None) -> None:
    """Record why a tab is connecting again, when it says.

    A socket can be dropped by the browser for a tab it has put to sleep;
    the tab reports the close code, how long it had been hidden, whether the
    page was frozen, and whether it was discarded and reloaded -- which
    together say which of those it was.
    """
    try:
        q = ws.query_params
        why, discarded = q.get("why"), q.get("discarded")
        if not why and not discarded:
            return
        if discarded:
            log.info("tab for %s was discarded by the browser and reloaded", rid or "lobby")
            return
        log.info("tab for %s reconnecting: socket closed with %s after %ss "
                 "hidden; page frozen meanwhile: %s", rid or "lobby", why,
                 q.get("hidden") or "0", "yes" if q.get("frozen") == "1" else "no")
    except Exception:
        pass


async def _enter_lobby(ws: WebSocket, notice: str | None = None) -> None:
    """Detach *ws* from its runtime (if any) and send it the session list.

    *notice*, when given, is delivered as a ``lobby_notice`` message the
    frontend shows as a visible banner *on the lobby overlay* — unlike a chat
    ``system_msg``, which would be hidden behind the overlay.
    """
    old = _ws_runtime.pop(ws, None)
    if old is not None:
        old.discard_client(ws)
        _maybe_start_idle_timer(old, departing=ws)
    lobby_clients.add(ws)
    # Paint the lobby immediately with the running sessions (in-memory, instant)
    # and mark the recent list pending; a cold-cache disk scan can take seconds,
    # and blocking the landing on it is what left the tab stuck on "loading
    # sessions".  The full list (with recent) is pushed from a background task
    # once the scan completes.
    await send_to(ws, await _session_list_payload(include_recent=False))
    if notice:
        await send_to(ws, {"type": "lobby_notice", "message": notice})
    asyncio.create_task(_push_session_list(ws))
    if old is not None:
        await _push_session_list()   # others see the viewer count drop


def _cleanup_ws(ws: WebSocket) -> None:
    """Remove a disconnected socket from all registries (no I/O)."""
    old = _ws_runtime.pop(ws, None)
    lobby_clients.discard(ws)
    _lobby_watchers.discard(ws)
    if old is not None:
        old.discard_client(ws)
        _maybe_start_idle_timer(old, departing=ws)
    _mobile_ws.discard(ws)
    _hidden_ws.discard(ws)
    _asleep_ws.discard(ws)
    _says_bye_ws.discard(ws)
    _leaving_ws.discard(ws)


#: Close codes a page sends when it goes away on purpose: 1000 its own
#: ``ws.close()``, 1001 the page unloading (the tab closed, reloaded or
#: navigated).  A page the browser kills sends nothing, and the disconnect
#: reports 1006.
_DELIBERATE_CLOSES = frozenset({1000, 1001})


def _note_how_it_ended(ws: WebSocket, code: int | None) -> None:
    """Mark *ws* asleep when it ended the way a sleeping tab's socket ends.

    Asked 2026-09-27: "what i would like is for orchestrator2 not to
    automatically kill a process after n seconds when a tab disconnects due
    to chrome forcing it".  Chrome only discards or freezes *background* tabs,
    and a tab closed by hand says goodbye (1001) even from the background.  So
    a socket whose page last said it was hidden, gone without a close, is a
    tab the browser put to sleep: its viewer has not left, and the idle timer
    treats it like a sleeping phone.  (Any abnormal close was rejected as too
    broad -- a crashed or cut-off tab you are looking at still counts as
    leaving; this is only the background ones.)

    **A page that says when it leaves is asleep unless it said so.**  Reported
    2026-09-28: "i never closed my 'Good Photons' tab", and its session was
    idled out.  Chrome had frozen the tab, briefly woke it at 18:02, and let
    it reconnect; its socket then went again a minute later, and the rule
    above missed it.  The two facts it rests on had failed.  The hub never
    heard the page was hidden (a page frozen again moments after
    reconnecting never gets to say so).  And real Chrome ends a sleeping
    tab's socket with 1005 as well as 1006, not only as measured.  So a page
    now says "leaving" on ``pagehide``: closed, reloaded or navigated away.
    It declares that it does with ``?bye=1``, and for such a page any other
    ending is a tab asleep, whatever the close code and visibility.  A tab
    you close while Chrome has it frozen says nothing either, so its session
    stays until closed from the lobby: keeping a session is the failure
    that costs nothing you can't undo.
    """
    rt = _ws_runtime.get(ws)
    where = getattr(rt, "rid", None)
    shown = code if code is not None else "none"
    if ws in _says_bye_ws:
        if ws in _leaving_ws:
            if where:
                log.info("tab for %s left (it said so; close code %s)", where, shown)
            return
        _asleep_ws.add(ws)
        if where:
            log.info("tab for %s went without saying it was leaving (close "
                     "code %s): asleep, so its session is not idled out",
                     where, shown)
        return
    # A page from before 2026-09-28 says nothing when it goes: judge it, as
    # before, by what it last said about being hidden, and the close code.
    if code in _DELIBERATE_CLOSES or ws not in _hidden_ws:
        if where:
            log.info("tab for %s left (close code %s%s)", where, shown,
                     "" if ws in _hidden_ws else "; last said it was visible, "
                     "or never said")
        return
    _asleep_ws.add(ws)
    log.info("tab for %s was dropped in the background (close code %s): the "
             "browser put it to sleep, so its session is not idled out",
             where or "lobby", shown)


# ---------------------------------------------------------------------------
# WebSocket endpoint — main real-time channel
# ---------------------------------------------------------------------------

@_ws_route("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    """Handle one WebSocket client connection."""
    await ws.accept()

    # Recorded now, while the request is in hand: when this socket dies the
    # page may already be suspended, and a phone's disappearance is precisely
    # the case the idle timer must treat differently.
    if _ws_looks_mobile(ws):
        _mobile_ws.add(ws)
    # Likewise whether the page will say when it leaves: a page frozen again
    # moments after reconnecting never gets to say anything else.
    if ws.query_params.get("bye") == "1":
        _says_bye_ws.add(ws)

    global _has_had_clients
    _cancel_shutdown_timer()
    _has_had_clients = True
    # Give this socket its own outbound channel before any send, so every
    # fan-out (broadcast / send_to / rt.broadcast) is a non-blocking enqueue.
    ws_channel.register(ws)
    async with _ws_lock:
        _ws_clients.add(ws)
    # Let in under a key /sign-out-all replaced while it was on its way here,
    # where it closes the sockets it finds: it is closed all the same.
    if _signed_out(ws):
        asyncio.get_running_loop().create_task(_close_signed_out(ws))

    try:
        # Landing behaviour:
        #   * ``/?rid=<rid>``  → attach straight to that session.  The
        #     sentinel ``default`` resolves to the hub's primary session.
        #   * ``/`` (no rid)   → auto-attach to the most recently active
        #     runtime (so a bare ``localhost:8420`` shows the session
        #     immediately with its scrollback).  Falls back to the default
        #     runtime, then to the lobby.
        # Either way the lobby-aware frontend can switch sessions afterwards.
        requested_rid: str | None = None
        try:
            requested_rid = ws.query_params.get("rid")
        except Exception:
            requested_rid = None
        # ?lobby=1 forces the lobby (used by the ☰ Sessions button).
        force_lobby = False
        try:
            force_lobby = ws.query_params.get("lobby") == "1"
        except Exception:
            pass

        _log_reconnect_reason(ws, requested_rid)
        if requested_rid:
            # The sentinel ``default`` resolves to the hub's primary session
            # (used by launches that join a running hub without a specific rid).
            if requested_rid == "default":
                target = _default_runtime
            else:
                target = _runtime_by_rid(requested_rid)
            # A tab reconnecting to the session it was showing picks up where
            # it left off; only a first visit, or one that cannot resume, is
            # sent the full history.
            missed = _missed_since(ws, target) if target is not None else None
            if missed is not None:
                await _resume_ws(ws, target, missed)
            elif target is not None:
                await _attach_ws(ws, target)
            else:
                # The rid is stale (session was torn down, hub was restarted,
                # the computer rebooted and restored old tabs, etc.).  Land in
                # the lobby with a *visible* banner so the user understands why
                # this tab didn't reopen its old session.
                await _enter_lobby(ws, notice=_describe_missing_rid(
                    requested_rid))
        elif force_lobby:
            await _enter_lobby(ws)
        elif _picker_mode and _default_runtime is not None:
            # A hub waiting in its picker: the address it printed is bare, and
            # its session still to be picked is what that tab is for.  Its
            # initial state sends it on to the picker.
            await _attach_ws(ws, _default_runtime)
        else:
            # No ?rid= — always land in the lobby.  A bare
            # ``localhost:8420`` (typed manually, or opened in a new tab)
            # is the hub's front door: show the session list so the user
            # picks which session to view.  Auto-attaching to the primary
            # session here was confusing — every new tab silently reopened
            # the default session instead of the hub.  Launches that want
            # to drop straight into a session open ``/?rid=<rid>`` (or the
            # ``default`` sentinel) instead of a bare URL.
            await _enter_lobby(ws)

        # --- Message loop ---
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await send_to(ws, {"type": "system_msg", "subtype": "error",
                                   "data": {"message": "invalid JSON"}})
                continue

            await _handle_ws_message(ws, msg)

    except WebSocketDisconnect as exc:
        _note_how_it_ended(ws, getattr(exc, "code", None))
    except Exception:
        log.exception("websocket error")
        # Usually the send side finding the socket already gone -- an ending
        # without a close, like the one a disconnect with 1006 reports.
        _note_how_it_ended(ws, None)
    finally:
        async with _ws_lock:
            _ws_clients.discard(ws)
        ws_channel.unregister(ws)
        _cleanup_ws(ws)
        _maybe_start_shutdown_timer()


#: How many of the newest history messages are sent in the first frame.  The
#: rest follow as ``history_prepend`` and are inserted above.  Sized to cover a
#: tall screen several times over, so the visible transcript is complete before
#: the backfill lands.
HISTORY_FIRST_SLICE = 200


async def _handle_loop(ws: WebSocket, bridge, payload: str) -> None:
    """``/loop`` -- show, stop or arm the autonomous wakeup loop.

    The loop had no operator surface at all.  It exists because the CLI does
    not honour ``ScheduleWakeup`` in streaming mode, so orchestrator2 runs the
    timer itself and injects the prompt -- which means the loop is *outside*
    the agent's conversation, and until now outside anybody's view.  An agent
    reported wakeups it could not stop and asked the operator to "end the /loop
    on your end"; the operator had no way to do that either.
    """
    arg = (payload or "").strip().lower()

    def _fmt(st: dict) -> str:
        if not st["enabled"]:
            return "Wakeup loop: disabled for this session (--no-wakeup)."
        if not st["armed"]:
            if st.get("paused"):
                return (f"Wakeup loop: paused ({st['paused']}), so not run. "
                        f"/loop on starts it again, with the prompt it had; "
                        f"/loop off forgets it.")
            return ("Wakeup loop: not armed"
                    + (" (stopped)." if st["stopped"] else "."))
        left = st["seconds_left"] or 0.0
        extra = ""
        if st["defers"]:
            extra = (f", deferred {st['defers']}/{st['max_defers']} times "
                     f"while a turn was running")
        return (f"Wakeup loop: armed, fires in {left:.0f}s{extra}.\n"
                f"Stop it with /loop off.")

    if arg in ("", "status", "show"):
        await send_to(ws, {"type": "system_msg", "subtype": "info",
                           "data": {"message": _fmt(bridge.loop_status())}})
        return

    if arg in ("off", "stop", "cancel", "end", "0"):
        paused = bridge.loop_status()["paused"]
        was = bridge.stop_loop()
        await bridge.broadcast({
            "type": "system_msg", "subtype": "info",
            "data": {"message": (
                "Wakeup loop stopped — no further scheduled prompts will be "
                "injected." if was else
                "The paused loop is forgotten; the wakeup loop is now "
                "explicitly off." if paused else
                "No wakeup loop was armed; it is now explicitly off.")},
        })
        return

    if arg in ("on", "start"):
        seconds = WAKEUP_DEFAULT_DELAY
    else:
        try:
            seconds = float(arg)
        except ValueError:
            await send_to(ws, {"type": "system_msg", "subtype": "error",
                               "data": {"message": (
                                   "usage: /loop [status|off|on|<seconds>]")}})
            return
    if not bridge.loop_status()["enabled"]:
        # What the status says, and what the model's own scheduling heeds.
        await send_to(ws, {"type": "system_msg", "subtype": "error",
                           "data": {"message": (
                               "Wakeup loop: disabled for this session "
                               "(--no-wakeup), so nothing was armed.")}})
        return
    if arg in ("on", "start"):
        d = bridge.start_loop(seconds)
        await bridge.broadcast({"type": "system_msg", "subtype": "info",
                         "data": {"message": f"Wakeup loop armed: fires in {d:.0f}s."}})
        return
    d = bridge.start_loop(seconds)
    note = ""
    if abs(d - seconds) > 0.5:
        note = (f" (clamped from {seconds:.0f}s to the tool's documented "
                f"{WAKEUP_MIN_DELAY:.0f}-{WAKEUP_MAX_DELAY:.0f}s range)")
    await bridge.broadcast({"type": "system_msg", "subtype": "info",
                     "data": {"message": f"Wakeup loop armed: fires in {d:.0f}s{note}."}})


async def _handle_resume_after_limit(ws: WebSocket, bridge, payload: str) -> None:
    """``/resume-after-limit [on|off]`` -- whether this session carries on by
    itself once a usage limit that stopped it resets.  On or off is broadcast,
    since it changes what the session does next; the status only to *ws*."""
    arg = (payload or "").strip().lower()
    if arg in ("", "status", "show"):
        await send_to(ws, {"type": "system_msg", "subtype": "info",
                           "data": {"message": bridge.limit_resume_status()}})
        return
    if arg in ("on", "off"):
        said = await bridge.set_resume_after_limit(arg == "on")
        await bridge.broadcast({"type": "system_msg", "subtype": "info",
                         "data": {"message": said}})
        return
    await send_to(ws, {"type": "system_msg", "subtype": "error",
                       "data": {"message": "usage: /resume-after-limit [on|off]"}})


async def _say(ws: WebSocket, text: str, level: str = "info") -> None:
    """Show *ws* a system message of subtype *level*."""
    await send_to(ws, {"type": "system_msg", "subtype": level,
                       "data": {"message": text}})


async def _session_jsonl(state: State, config: Config) -> Path | None:
    """The transcript of *state*'s session, or None if it has none on disk,
    or none could be looked for (a projects folder that cannot be listed,
    which is logged).

    Looked up under the session's own account (``config.config_dir``), so a
    cross-account session's is found, and passed explicitly rather than
    through the environment, which the worker thread shares.
    """
    sid = state.session_id
    if not sid:
        return None
    try:
        found = await asyncio.to_thread(find_session_dir, sid,
                                        getattr(config, "config_dir", None))
        jsonl = found / f"{sid}.jsonl" if found is not None else None
        return jsonl if jsonl is not None and jsonl.exists() else None
    except OSError as exc:
        log.warning("[history] could not look for the transcript of %s: %s",
                    sid, exc)
        return None


def _transcript_read_slot(jsonl: Path, sid: str | None):
    """What a read of all of *jsonl* waits its turn on: the lock the CLI's
    resume reads take (``sdk_bridge._heavy_lock``) when the file is large,
    else nothing, so the ordinary case never waits.

    Large transcripts read at once thrash the disk: on a three-session
    launch, six readers moving ~4 GB together stretched a 5 s attach to 42 s.
    """
    lock = None
    try:
        # Imported here, not at module scope: sdk_bridge pulls in the Agent
        # SDK (and mcp), which the deferred-startup design keeps off the
        # ``import server`` path.  A transcript is read only once a bridge
        # runs, so by then this is a sys.modules hit.
        import sdk_bridge as _sb
        if jsonl.stat().st_size >= _sb.HEAVY_CONNECT_BYTES:
            lock = _sb._heavy_lock()
    except (OSError, ImportError):
        pass
    if lock is None:
        return contextlib.nullcontext()
    if lock.locked():
        log.info("[history] waiting for a large session read to finish "
                 "before reading %s", sid)
    return lock


async def _send_session_history(ws: WebSocket, state: State, jsonl: Path, *,
                                max_history: int | None = None,
                                replace: bool = False,
                                ) -> tuple[str, str] | None:
    """Send *ws* the history in *jsonl*, the transcript of *state*'s session.

    "loading session…" goes first.  Besides keeping the tab from looking
    blank while a large transcript is read, it makes the tab hold the live
    messages that arrive meanwhile until the history is drawn (chat.js
    ``handleMessage``), so none is drawn above the history or wiped by it.
    The read runs in a thread, behind ``_transcript_read_slot``.

    *max_history* caps the records rendered; None leaves
    ``render_session_history``'s default.  *replace*: the history takes the
    place of what the tab shows, rather than following a ``clear_screen``
    sent before it; the messages the tab holds are kept either way.  Not
    cleared first, a view whose history cannot be read stays as it was.

    Returns None once history has been sent, else the system message
    subtype and text that say why none was; loading is turned off then.
    """
    sid = state.session_id
    await send_to(ws, {"type": "session_loading", "on": True})
    cap = {} if max_history is None else {"max_history": max_history}
    try:
        async with _transcript_read_slot(jsonl, sid):
            count, history_msgs, _orphans, todos = await asyncio.to_thread(
                functools.partial(render_session_history, jsonl, **cap,
                                  agent_reports=state.verbatim_agent_reports))
    except Exception as exc:
        log.warning("[history] failed to load history for %s: %s",
                    sid, exc, exc_info=True)
        await send_to(ws, {"type": "session_loading", "on": False})
        return "error", f"History load failed: {exc}"
    # Seed the plan panel from the transcript.  ``current_todos`` is
    # otherwise written only by a *live* TodoWrite, so after a restart the
    # panel sat empty until the agent happened to rewrite its list, though
    # the CLI had rebuilt its own todo state from this same transcript.
    # Don't clobber a list a live TodoWrite has already provided.
    if todos and not state.current_todos:
        state.current_todos = todos
        log.info("[history] seeded %d todo(s) for %s", len(todos), sid)
    log.info("[history] rendered %d msgs (%d records) for %s",
             len(history_msgs), count, sid)
    # Where each result, or tool call's input, too long to send is, for the
    # tab that opens its block to read it (api_text_page); the offset is the
    # hub's, not sent.
    for m in history_msgs:
        if "at" in m:
            where = (state.history_inputs if m["type"] == "tool_use"
                     else state.history_results)
            where[m["tool_use_id"]] = (str(jsonl), m.pop("at"))
    if not history_msgs:
        await send_to(ws, {"type": "session_loading", "on": False})
        return "info", "No history to display."
    # Newest first, older backfilled above.  Reading the transcript is only
    # half the wait: building a thousand-odd DOM nodes takes real time too.
    # Only the last screenful is worth anything at that moment, so it goes
    # on its own and the rest arrives behind it.
    tail = history_msgs[-HISTORY_FIRST_SLICE:]
    head = history_msgs[:-len(tail)]
    await send_to(ws, {"type": "history", "messages": tail,
                       "more_above": len(head), "replace": replace})
    if head:
        await send_to(ws, {"type": "history_prepend", "messages": head})
    log.info("[history] sent %d history messages for %s "
             "(%d immediate, %d backfilled)",
             len(history_msgs), sid, len(tail), len(head))
    return None


async def _handle_history(ws: WebSocket, rt: SessionRuntime,
                          payload: str) -> None:
    """``/history [N]``: redraw the session from its transcript, its last N
    records (``render_session_history``'s default without N).

    Drawn the way an attach draws it (``_send_session_history``), so what
    the session says while a large transcript is read is drawn after the
    history rather than wiped by it, and replacing the view rather than
    clearing it first, so a history that cannot be read leaves it alone.
    """
    limit = None
    arg = payload.strip()
    if arg:
        try:
            limit = int(arg)
        except ValueError:
            await _say(ws, "Usage: /history [N]", "error")
            return
        if limit <= 0:
            await _say(ws, "N must be positive.", "error")
            return
    state = rt.state
    if not state.session_id:
        await _say(ws, "No active session.", "warning")
        return
    jsonl = await _session_jsonl(state, rt.config)
    if jsonl is None:
        await _say(ws, f"Session {state.session_id[:8]} not found on disk.",
                   "error")
        return
    trouble = await _send_session_history(ws, state, jsonl, max_history=limit,
                                          replace=True)
    if trouble is not None:
        level, text = trouble
        await _say(ws, text, level)


async def _handle_export(ws: WebSocket, rt: SessionRuntime,
                         payload: str) -> None:
    """``/export [path]``: write the conversation out as markdown
    (``commands.export_session``).  In a thread, and in its turn among the
    large reads: it reads the whole transcript."""
    state = rt.state
    sid = state.session_id
    if not sid:
        await _say(ws, "No active session yet.", "warning")
        return
    jsonl = await _session_jsonl(state, rt.config)
    if jsonl is None:
        await _say(ws, f"Session {sid[:8]} not found on disk.", "error")
        return
    async with _transcript_read_slot(jsonl, sid):
        said = await asyncio.to_thread(export_session, jsonl, sid, payload,
                                       rt.config.cwd)
    await send_to(ws, said)


async def _send_initial_state(ws: WebSocket) -> None:
    """Send session history, status, panels, and completions on attach.

    Scoped to the runtime *ws* is attached to, so each tab receives the
    status/history of the session it's actually viewing.
    """
    rt = _runtime_for_ws(ws)
    if rt is None or rt.state is None or rt.config is None:
        return
    state = rt.state
    config = rt.config

    # A hub waiting in its picker: its own session is still to be picked, and
    # a tab that reaches it -- the launch's, the lobby's, one attached in place
    # on a phone -- is sent to the picker.
    if _picker_mode and rt is _default_runtime:
        await send_to(ws, {"type": "navigate", "url": _THE_PICKER})
        return

    # Tell the tab which session it's now viewing (rid + meta), and where in
    # that session's numbered stream it joins -- what it resumes from if its
    # socket later drops (_resume_ws).
    await send_to(ws, {"type": "attached", "session": rt.meta(),
                       "epoch": rt.epoch, "seq": rt.seq, "hears": HUB_HEARS})

    # Status + panels; and what the hub says of a ⟳ Restart, which every tab
    # is sent again whenever it changes (_tell_session_tabs_of_restart).
    await send_to(ws, _status_snapshot(state, config))
    await send_to(ws, {"type": "restart_hint", "hint": _restart_hint()})
    # What the background agents have said, for their rows (--bg-agent-
    # messages): first nothing, so that a tab that showed another session
    # drops that one's; then each agent's latest, as its row shows it, a
    # message each -- none grows with how many agents there are, nor with
    # how much they said, which a row's list loads on asking.  Never with the
    # panels the ticker sends.
    await send_to(ws, {"type": "bg_agent_texts", "agents": {}})
    for said in agent_texts_snapshot(state.bg_agent_texts):
        await send_to(ws, {"type": "bg_agent_text", **said})

    # Tab-completions.
    await send_to(ws, {
        "type": "completion_list",
        "commands": get_command_completions(),
    })

    # Clear any stale chat content from a previously-viewed session.
    await send_to(ws, {"type": "clear_screen"})

    # Session history (if this session continues an on-disk one).
    if state.session_id:
        log.info("[history] loading for session_id=%s rt=%s",
                 state.session_id, rt.rid)
        # At once, so the tab is not blank while the transcript is found.
        await send_to(ws, {"type": "session_loading", "on": True})
        jsonl = await _session_jsonl(state, config)
        log.info("[history] transcript: %s", jsonl)
        if jsonl is None:
            await send_to(ws, {"type": "session_loading", "on": False})
        else:
            trouble = await _send_session_history(ws, state, jsonl)
            # A history with nothing in it needs no word; one that could not
            # be read does, or the chat is just blank.
            if trouble is not None and trouble[0] == "error":
                await _say(ws, trouble[1], "error")
    else:
        log.info("[history] no session_id on state (rt=%s)", rt.rid)

    # If this session is parked unable to connect (already open elsewhere), the
    # reason was broadcast once when the worker gave up — a tab that attaches
    # afterward would otherwise never see it and, on sending a prompt, get only
    # the generic "worker may be wedged" watchdog.  Replay it last so it sits
    # below the history as the most recent, actionable message.
    _blocked = getattr(state, "connect_blocked_msg", None)
    if _blocked:
        await send_to(ws, {
            "type": "system_msg",
            "subtype": "error",
            "data": {"message": _blocked},
        })
    # Likewise what the session said when it was opened -- its last turn was
    # cut off and waits, its background tasks died -- until a turn starts.
    # The tab that opened it is often not attached yet when it is said: a
    # --resume launch's browser tab, a tab reloading after a hub restart.
    for notice in list(getattr(state, "open_notices", None) or []):
        await send_to(ws, {"type": "system_msg", **notice})


async def _do_move(ws: WebSocket, msg: dict[str, Any]) -> None:
    """Copy this tab's session to another account and/or directory, and attach.

    The ``/move`` flow: copy the live session into the chosen account's
    projects tree under a *fresh* session id (so it never collides with an
    existing one), set the entered name as its custom title, spin up a
    runtime bound to that account resuming the copy, and attach THIS socket to
    it — so the conversation seamlessly continues in the current window.
    The copy is ``copy_session.copy_whole_session``: the transcript (its
    ``sessionId`` fields rewritten so the copy resumes cleanly) and the files
    the CLI keeps beside it.

    The destination is an **account and a directory**, either of which may be
    left as it is.  Moving directory is not just a matter of where the copy is
    written: the project *slug* is derived from the cwd, and the records carry
    the cwd (and git branch) themselves, so both have to be rewritten or the
    copy would contradict the directory it lives in — see
    ``copy_session_file``.

    The original is stopped, and then either kept -- marked in the session
    list as moved, pointing at the copy -- or, when the message says
    ``delete_original``, sent to the Recycle Bin once the copy is up
    (``_trash_moved_original``).
    """
    import uuid
    from copy_session import copy_whole_session, git_branch_for, _sanitize_cwd

    rt = _ws_runtime.get(ws) or _runtime_for_ws(ws)
    if rt is None or rt.state is None or rt.config is None \
            or not rt.state.session_id:
        await send_to(ws, {"type": "move_error",
                           "message": "No active session to switch."})
        return

    target_cfg = (msg.get("config_dir") or "").strip()
    new_name = (msg.get("new_name") or "").strip()
    want_cwd = (msg.get("cwd") or "").strip()
    # Only a real true deletes: anything else a client sends keeps it.
    delete_original = msg.get("delete_original") is True
    if not target_cfg:
        await send_to(ws, {"type": "move_error",
                           "message": "No target account selected."})
        return
    if not new_name:
        await send_to(ws, {"type": "move_error",
                           "message": "Please enter a name for the new session."})
        return

    src_cfg = getattr(rt.config, "config_dir", None)
    sid = rt.state.session_id
    cwd = rt.config.cwd
    loop = asyncio.get_running_loop()

    # Resolve the destination directory.  Blank means "leave it where it is",
    # which is the old behaviour and still the common case.
    dest_cwd = cwd
    if want_cwd:
        try:
            resolved = Path(os.path.expanduser(os.path.expandvars(want_cwd)))
            resolved = resolved.resolve(strict=False)
        except OSError as exc:
            await send_to(ws, {"type": "move_error",
                               "message": f"Bad directory: {exc}"})
            return
        if not await asyncio.to_thread(resolved.is_dir):
            await send_to(ws, {"type": "move_error",
                               "message": (f"No such directory: {resolved}\n"
                                           "Create it first, then switch.")})
            return
        dest_cwd = str(resolved)
    dir_changed = normalize_path_for_compare(dest_cwd) \
        != normalize_path_for_compare(cwd)

    # Locate the source JSONL under the current account.
    src_dir = await loop.run_in_executor(None, find_session_dir, sid, src_cfg)
    if src_dir is None:
        await send_to(ws, {"type": "move_error",
                           "message": "Couldn't find this session's file on disk."})
        return
    src_jsonl = src_dir / f"{sid}.jsonl"
    # Staying put reuses the source dir's *actual* name, which is not always
    # the sanitised cwd (a session found by the cwd-sniffing fallback can live
    # under a slug that no longer matches).  A move has no such history to
    # preserve, so it uses the slug the CLI will compute for the new cwd —
    # which is the only place `claude --resume` will look from there.
    slug = _sanitize_cwd(dest_cwd) if dir_changed else src_dir.name
    dest_proj = Path(target_cfg) / "projects" / slug
    # Fresh session id — regenerate on the (astronomically unlikely) chance the
    # id already exists, so a switch NEVER overwrites an existing session file.
    new_id = str(uuid.uuid4())
    dest_jsonl = dest_proj / f"{new_id}.jsonl"
    while dest_jsonl.exists():
        new_id = str(uuid.uuid4())
        dest_jsonl = dest_proj / f"{new_id}.jsonl"

    new_branch = (await asyncio.to_thread(git_branch_for, dest_cwd)
                  if dir_changed else None)

    account_changed = not same_account(target_cfg, src_cfg)
    where = _move_where(dest_cwd if dir_changed else None,
                        target_cfg if account_changed else None)

    # **A move stops the original.**  Until 2026-09-27 it did not: the copy
    # was started, this tab attached to it, and the original was left to the
    # idle timer -- which never fires on a session that is busy, has
    # background tasks running or a loop scheduled.  Reported: "it apparently
    # never killed the old session. now both versions of the session are
    # running."  Two agents on one conversation, both acting.
    #
    # Stopped *before* the copy is taken, so the transcript the copy starts
    # from is final.  A turn in flight is cut, and the copy's CLI picks it back
    # up (CLAUDE_CODE_RESUME_INTERRUPTED_TURN).  What would otherwise be lost
    # with it is read first and carried across: queued prompts, the loop's
    # pending wakeup (the stop erases its record), the background-task record
    # (so the copy is told which tasks died), and its explicit name and labels.
    carry = _move_carry(rt, cwd, sid)
    # This tab goes with the conversation, not back to the lobby with any
    # other tab still watching the original.
    _detach_ws(ws, rt)
    await _teardown_runtime(
        rt, force=True,
        reason=f"was moved {where} as '{new_name}' -- open that from the "
               f"session list",
        viewer_message=(f"That session was moved {where} as '{new_name}', and "
                        f"carries on there. Open it from the list below."))

    async def _move_failed(why: str) -> None:
        # The original is already stopped: put it back rather than leave the
        # user with nothing running.  Its transcript is on disk untouched; the
        # loop needs re-arming, the stop having erased it, and the queue may
        # need putting back (below).
        try:
            orig = await _create_runtime(
                cwd=cwd, resume=sid, config_dir=src_cfg,
                agent_name=carry["agent_name"],
                agent_labels=carry["agent_labels"],
                resume_interrupted_turn=True, api_key=carry["api_key"],
                compact_at=carry["compact_at"],
                auto_compact=carry["auto_compact"],
                resume_after_limit=carry["resume_after_limit"],
                session_options=carry["session_options"],
                **carry["settings"])
        except Exception:
            log.exception("move: could not reopen the original session")
            await send_to(ws, {"type": "move_error", "message": (
                f"{why}\nThe original session was stopped for the move and "
                f"could not be reopened -- open it from the session list.")})
            # To that list, then: this tab was detached for the move and is
            # still showing -- and able to type into -- a stopped session.
            await _enter_lobby(ws)
            return
        _rearm_carried_wakeup(orig, carry["wakeup"])
        # Its queue normally comes back from its own file, as on any reopen.
        # Should that restore find nothing, put it back by hand.
        q = getattr(orig.state, "queued_prompts", None)
        if carry["queue"] and q is not None and not q:
            q.extend(carry["queue"])
        await send_to(ws, {"type": "move_error", "message": (
            f"{why}\nThe original session was reopened; nothing was lost.")})
        await _attach_ws(ws, orig)

    # Copy (rewrites sessionId → new_id, and cwd/gitBranch on a move) off the
    # event loop — the JSONL can be hundreds of MB, which would otherwise
    # freeze every tab and the ticker.  The whole session, its folder with it,
    # so the copy stands on its own if the original is deleted.
    try:
        await loop.run_in_executor(
            None,
            functools.partial(copy_whole_session, src_jsonl, dest_jsonl, new_id,
                              src_cfg=account_dir(src_cfg), dest_cfg=target_cfg,
                              new_cwd=dest_cwd if dir_changed else None,
                              new_branch=new_branch))
    except OSError as exc:
        await _move_failed(f"Copy failed: {exc}")
        return

    # Name the copy (append a custom-title record) under the target account.
    try:
        await asyncio.to_thread(
            write_session_title, new_id, new_name, target_cfg)
    except Exception:
        log.warning("switch: failed to set title on copied session",
                    exc_info=True)

    # A copy keeps every absolute path in its transcript, and on a same-machine
    # move those paths still *resolve* — the source tree is still there.  So
    # nothing about the copy reveals that it moved, and the model has no reason
    # to suspect it.  On a drive migration that produced the same one-line fix
    # twice (committed on the new drive, left uncommitted on the old) and an
    # agent answering a peer's question by running git against the stale copy.
    # Tell it, once, at the top of its next turn.
    note = None
    if dir_changed or account_changed:
        parts = []
        if dir_changed:
            parts.append(f"from {cwd} to {dest_cwd}")
        if account_changed:
            parts.append(f"into the {account_label(target_cfg)} account")
        note = (
            "This session was copied " + " and ".join(parts) + ". "
            "Absolute paths earlier in this transcript refer to the old "
            "location, which still exists — re-check any path you carry "
            "forward from before this line. The original session was stopped "
            "by the move: this is where the work continues."
        )

    # The copy's connect reports background tasks that died with the
    # original, from this record -- the same notice a session cut off by a
    # restart gets.  Filed where the copy's bridge will look: its cwd, its id.
    if carry["bg_tasks"]:
        await asyncio.to_thread(
            save_persisted_bg_tasks, dest_cwd, carry["bg_tasks"], new_id,
            target_cfg)
    # What it spent on API keys, which only the hub keeps: the copy's CLI
    # restores its whole cost from the transcript, which does not hold this.
    # Read now the original has stopped: a result its cut turn sent is in it.
    key_spent = getattr(rt.state, "key_cost_usd", 0.0)
    if key_spent:
        await asyncio.to_thread(save_session_cost, new_id,
                                {"key_spent": key_spent}, target_cfg)
    # Which accounts the transcript was written in: a usage limit it ends in
    # that another account reported is set aside when the copy opens
    # (SDKBridge._read_open_tail) -- with it the resume --resume-after-limit
    # would arm for that account's reset, and the hint -- and the copy shows
    # what the hub knows of its own account (_refresh_account_limits).  Carried
    # by a move within the account too, which keeps the transcript as it is.
    # The option itself comes along (carry["resume_after_limit"]).
    await asyncio.to_thread(note_copy, new_id, sid, src_cfg, target_cfg)

    # Spin up a runtime bound to the target account *and directory*, resuming
    # the copy.  `dest_cwd` is `cwd` unless the move moved it.
    try:
        # The move cut the original's turn, if it had one going; the copy
        # finishes it, as the original would have.
        new_rt = await _create_runtime(
            cwd=dest_cwd, resume=new_id, config_dir=target_cfg,
            session_note=note, agent_name=carry["agent_name"],
            agent_labels=carry["agent_labels"],
            resume_interrupted_turn=True, api_key=carry["api_key"],
            compact_at=carry["compact_at"], auto_compact=carry["auto_compact"],
            resume_after_limit=carry["resume_after_limit"],
            session_options=carry["session_options"],
            **carry["settings"])
    except Exception as exc:
        log.exception("move: failed to start runtime for copied session")
        # Nobody has seen the copy, and left there it would be a second
        # session under the move's name.
        left = await asyncio.to_thread(discard_session, dest_jsonl, target_cfg)
        if left:
            log.warning("move: could not remove the copy that did not start: %s",
                        "; ".join(left))
        await _move_failed(f"Couldn't start the moved session: {exc}")
        return
    # What was waiting in the original now waits here.  (The deque persists it
    # under the copy's id and pokes the copy's worker, as any writer does.)
    if carry["queue"] and getattr(new_rt.state, "queued_prompts", None) is not None:
        new_rt.state.queued_prompts.extend(carry["queue"])
        # ...and so it no longer waits *there*.  The stop leaves the original's
        # queue file on disk -- deliberately, a closed session keeps its queue
        # -- and reopening the original restores that file and *sends* it, so
        # the prompts would run twice.  Only now, once the copy has them: a
        # move that failed reopens the original from this same file.
        await asyncio.to_thread(save_persisted_queue, cwd, [], sid, src_cfg)
    loop_moved = _rearm_carried_wakeup(new_rt, carry["wakeup"])
    log.info("switch: %s → %s (account %s, cwd %s)", sid[:8], new_id[:8],
             account_label(target_cfg), dest_cwd)

    # Reflect the just-written title immediately (the background title read in
    # _create_runtime may not have completed the JSONL scan yet).
    if new_rt.state is not None and not new_rt.state.session_title:
        new_rt.state.session_title = new_name

    # The original says where the work went, whether it is to be deleted or
    # not: a deletion that does not happen leaves it marked all the same, and
    # one that does takes the record with it.
    await asyncio.to_thread(functools.partial(
        save_moved_record, sid, {
            "session_id": new_id, "title": new_name, "cwd": dest_cwd,
            "account": target_cfg}, src_cfg, delete=delete_original,
        deleter=_this_hub() if delete_original else None))
    _forget_disk_sessions()
    await _push_session_list()
    if delete_original:
        task = asyncio.create_task(
            _trash_moved_original(new_rt, src_jsonl, dest_jsonl, src_cfg),
            name=f"move-trash-{sid[:8]}")
        _move_trash_tasks.add(task)
        task.add_done_callback(_move_trash_tasks.discard)

    await send_to(ws, {"type": "move_done", "rid": new_rt.rid})
    # Attach THIS socket to the new runtime → history + status flow into the
    # current window, continuing the conversation under the new account.
    await _attach_ws(ws, new_rt)
    said = [f"Moved {where}. The original session was stopped"
            + (", and goes to the Recycle Bin once this copy is up."
               if delete_original else
               "; the session list marks it as moved.")]
    if carry["queue"]:
        n = len(carry["queue"])
        said.append(f"{n} queued prompt{'s' if n != 1 else ''} came along.")
    if loop_moved:
        said.append("Its scheduled loop came along too.")
    await send_to(ws, {"type": "system_msg", "subtype": "info",
                       "data": {"message": " ".join(said)}})


#: How long a move that deletes the original waits for the copy's CLI to come
#: up first.  Generous, because resuming a large transcript is given minutes
#: (sdk_bridge's connect budget), and running out only keeps the original.
_MOVE_TRASH_WAIT_S = 900.0
_MOVE_TRASH_POLL_S = 0.5
#: The deletions waiting on a copy, held so none is collected mid-wait.
_move_trash_tasks: set[asyncio.Task] = set()
#: The sessions a move is sending to the Recycle Bin right now, by id: none
#: of them may be opened meanwhile (_create_runtime refuses).
_trashing_sids: set[str] = set()


async def _trash_moved_original(new_rt: SessionRuntime, src_jsonl: Path,
                                dest_jsonl: Path, src_cfg: str | None) -> None:
    """Send the original of a move to the Recycle Bin, once its copy is up.

    *new_rt* is the copy's runtime, *src_jsonl* and *dest_jsonl* the two
    transcripts, *src_cfg* the original's account.  Deleting waits for the
    copy's CLI to have resumed it -- proof the copy is a session and not only
    a file -- and then goes as ``_delete_moved_original`` allows.  A refused
    or failed deletion keeps the original, marked as moved (``_do_move``
    saved the record), and the copy's tabs are told why either way.
    """
    why = await _wait_for_the_copy(new_rt)
    left: list[str] = []
    if why is None:
        why, left = await _delete_moved_original(src_jsonl, dest_jsonl, src_cfg)
    if why is None:
        text = "The original session went to the Recycle Bin."
        if left:
            text += " Some of its files could not be removed:\n" + "\n".join(left)
    else:
        log.info("move: kept the original %s: %s", src_jsonl, why)
        await asyncio.to_thread(_keep_moved_original, src_jsonl.stem, src_cfg)
        text = (f"The original session was kept: {why}. The session list "
                f"marks it as moved.")
    # Files left behind are the user's to clear up: a warning, as a refusal is.
    await new_rt.broadcast({"type": "system_msg",
                            "subtype": "info" if why is None and not left else "warning",
                            "data": {"message": text}})
    _forget_disk_sessions()
    await _push_session_list()


async def _wait_for_the_copy(new_rt: SessionRuntime) -> str | None:
    """Wait for the copy's CLI, *new_rt*'s, to have resumed the copy; why
    the original must be kept after all, in words for the user, if it does
    not; None once it has."""
    deadline = time.monotonic() + _MOVE_TRASH_WAIT_S
    while True:
        if runtimes.get(new_rt.rid) is not new_rt:
            return "the copy was closed before it had started"
        br, st = new_rt.bridge, new_rt.state
        if getattr(br, "client", None) is not None and not st.connecting:
            return None
        if not st.connecting:
            return "the copy did not start"
        if time.monotonic() >= deadline:
            return (f"the copy had not started after "
                    f"{_MOVE_TRASH_WAIT_S / 60:.0f} minutes")
        await asyncio.sleep(_MOVE_TRASH_POLL_S)


async def _delete_moved_original(src_jsonl: Path, dest_jsonl: Path,
                                 src_cfg: str | None) -> tuple[str | None, list[str]]:
    """Send the original of a move, *src_jsonl* in account *src_cfg*, to the
    Recycle Bin -- unless its copy *dest_jsonl* holds fewer records than it,
    or something has it open, here or in another process.

    Returns (why it was kept, in words for the user, or None if it went;
    what of it could not be removed).  From the moment the checks pass until
    the deletion is over, the session cannot be opened here: the last check,
    and the mark that keeps it shut, come with no await between them.
    """
    from copy_session import count_records
    sid = src_jsonl.stem
    try:
        theirs, ours = await asyncio.to_thread(
            lambda: (count_records(src_jsonl), count_records(dest_jsonl)))
    except OSError as exc:
        return f"the two could not be compared ({exc})", []
    if ours < theirs:
        return f"the copy holds {ours} records and the original {theirs}", []
    try:
        holders = await asyncio.to_thread(functools.partial(
            proc_guard.find_foreign_claude_for_session, sid, strict=True))
    except proc_guard.ForeignScanFailed as exc:
        return f"other Claude processes could not be checked for it ({exc})", []
    if holders:
        return "another Claude process has it open", []
    if _live_runtime_for(sid) is not None:
        return "it was opened again", []
    _trashing_sids.add(sid)
    try:
        # The record goes to the Recycle Bin with the session, and comes back
        # with it: it must not say to delete it again.
        await asyncio.to_thread(_keep_moved_original, sid, src_cfg)
        left = await asyncio.to_thread(trash_session, src_jsonl, src_cfg)
    except Exception as exc:
        log.warning("move: could not trash the original %s", src_jsonl,
                    exc_info=True)
        return f"it could not be sent to the Recycle Bin ({exc})", []
    finally:
        _trashing_sids.discard(sid)
    log.info("move: the original %s went to the Recycle Bin", src_jsonl)
    return None, left


def _this_hub() -> dict[str, Any]:
    """This hub's process, as a moved record names the hub deleting an
    original: its pid, and its start time, which a reused pid does not share
    (None if psutil cannot say)."""
    try:
        import psutil
        return {"pid": os.getpid(), "started": psutil.Process().create_time()}
    except Exception:
        return {"pid": os.getpid(), "started": None}


def _another_hub_running(deleter: dict[str, Any] | None) -> bool:
    """Whether *deleter* -- a moved record's, see _this_hub -- names a hub
    process other than this one that is running still.  When that cannot be
    told, it is taken to be: the deletion waits for a start that can."""
    if not isinstance(deleter, dict) or not isinstance(deleter.get("pid"), int):
        return False
    if deleter["pid"] == os.getpid():
        return False
    try:
        import psutil
    except ImportError:
        return True
    try:
        started = psutil.Process(deleter["pid"]).create_time()
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True
    want = deleter.get("started")
    return not isinstance(want, (int, float)) or abs(started - want) < 0.01


def _keep_moved_original(sid: str, config_dir: str | None) -> None:
    """Keep the original of a move after all: its record no longer says it
    is to be deleted, so no restart tries again."""
    rec = load_moved_record(sid, config_dir)
    if rec is not None:
        save_moved_record(sid, rec["to"], config_dir)


async def _finish_interrupted_deletions() -> None:
    """Finish what a move that was to delete its original had not, when the
    hub stopped first: the copy may never have come up under it, so it is
    taken as the complete copy it is, and the rest is as before -- a copy
    short of records, or an original open somewhere, keeps it."""
    from copy_session import discover_claude_dirs
    for cfg in [str(p) for p in await asyncio.to_thread(discover_claude_dirs)]:
        for sid in await asyncio.to_thread(moved_ids, cfg):
            rec = await asyncio.to_thread(load_moved_record, sid, cfg)
            if rec is None or not rec["delete"]:
                continue
            if await asyncio.to_thread(_another_hub_running, rec["deleter"]):
                # Not cut short: that hub is waiting for its copy still.
                log.info("move: the deletion of %s is another hub's, under way",
                         sid[:8])
                continue
            to = rec["to"]
            src_dir = await asyncio.to_thread(find_session_dir, sid, cfg)
            dest_dir = await asyncio.to_thread(
                find_session_dir, to["session_id"], to["account"])
            if src_dir is None or dest_dir is None:
                log.info("move: an interrupted deletion of %s has nothing to "
                         "finish (%s)", sid[:8],
                         "the original is gone" if src_dir is None else "no copy")
                await asyncio.to_thread(_keep_moved_original, sid, cfg)
                continue
            why, left = await _delete_moved_original(
                src_dir / f"{sid}.jsonl", dest_dir / f"{to['session_id']}.jsonl", cfg)
            if why is not None:
                log.info("move: kept the original %s after a restart: %s",
                         sid[:8], why)
                await asyncio.to_thread(_keep_moved_original, sid, cfg)
            elif left:
                log.warning("move: parts of %s could not be removed: %s",
                            sid[:8], "; ".join(left))
    _forget_disk_sessions()


def _move_where(dest_cwd: str | None, target_cfg: str | None) -> str:
    """Where a move went, in words: "to D:\\x", "into the account-b account"."""
    parts = []
    if dest_cwd:
        parts.append(f"to {dest_cwd}")
    if target_cfg:
        parts.append(f"into the {account_label(target_cfg)} account")
    return " and ".join(parts) or "to a new session"


def _move_carry(rt: SessionRuntime, cwd: str, sid: str) -> dict[str, Any]:
    """What ``/move`` must take from the original before stopping it.

    Read defensively: every field has a harmless empty value, so a runtime
    missing one moves without it rather than failing the move.
    """
    st = rt.state
    queue = list(getattr(st, "queued_prompts", None) or [])
    bg_tasks = dict(getattr(st, "background_tasks", None) or {})
    try:
        wakeup = wakeup_store.load_wakeup(cwd, sid)
    except Exception:
        wakeup = None
    return {
        "queue": queue,
        "bg_tasks": bg_tasks,
        "wakeup": wakeup,
        "agent_name": getattr(st, "agent_name", None),
        "agent_labels": dict(getattr(st, "agent_labels", None) or {}),
        # The session's own API key: the moved session is the same work, and
        # stays billed as it was.
        "api_key": getattr(rt.config, "api_key", None),
        # And compacts as it did: what a launch or /autocompact set on it,
        # which is on its state; what it did not set stays the default.
        "compact_at": own_compaction(st)[0],
        "auto_compact": own_compaction(st)[1],
        # And carries on after a usage limit, or not, as it did.  The copy's
        # transcript ends where the original's did, so a copy in the same
        # account of a session waiting on a limit is found waiting on it when
        # it opens; one in another account is not (session.note_copy).
        "resume_after_limit": bool(getattr(st, "resume_after_limit", False)),
        # And its own options (SESSION_OPTIONS), as it had them.
        "session_options": {name: bool(getattr(st, name, default))
                            for name, default in SESSION_OPTIONS.items()},
        # And runs on the model, effort, Claude Code binary, bell set and
        # thinking it ran with -- what /model, /effort, /bell and /thinking
        # made them, not the hub's.  A model the copy's account cannot use is let go of on the
        # first turn it refuses (SDKBridge._let_go_of_refused_model).
        "settings": session_settings(st, rt.config),
    }


def _detach_ws(ws: WebSocket, rt: SessionRuntime) -> None:
    """Take *ws* off *rt* without sending it anywhere or arming an idle timer
    -- for a tab that is about to be attached somewhere else."""
    if _ws_runtime.get(ws) is rt:
        _ws_runtime.pop(ws, None)
    discard = getattr(rt, "discard_client", None)
    if callable(discard):
        discard(ws)


def _rearm_carried_wakeup(rt: SessionRuntime, rec: dict | None) -> bool:
    """Arm *rec* -- a wakeup record read from another session -- on *rt*,
    due when it was due there.  True if it was armed.

    Never sooner than :data:`WAKEUP_RESTORE_SETTLE_S`, for the reason the
    restart path waits that long: *rt*'s CLI has only just been started.  A
    wakeup that fires while it is still connecting finds the session "not
    busy" and injects its prompt -- alongside the interrupted turn the CLI is
    about to resume, which the original would have deferred it behind.
    """
    br = getattr(rt, "bridge", None)
    if not rec or br is None:
        return False
    if rec.get("paused"):
        # Carried as it was: paused, said in the copy, which /loop on starts
        # again there.
        sid = getattr(getattr(rt, "state", None), "session_id", None)
        wakeup_store.carry_wakeup(rec, rt.config.cwd, sid,
                                  getattr(rt.config, "config_dir", None))
        asyncio.create_task(br.announce_paused_loop({**rec, "session_id": sid}),
                            name=f"wakeup-paused-notice-{rt.rid}")
        return False
    delay = max(WAKEUP_RESTORE_SETTLE_S,
                float(rec.get("due_at", 0)) - time.time())
    try:
        br._arm_wakeup(delay, rec["prompt"])
    except Exception:
        log.exception("move: could not carry the loop to %s",
                      getattr(rt, "rid", "?"))
        return False
    return True


async def _lobby_error(ws: WebSocket, message: str,
                       notice: str | None = None) -> None:
    """Report a failed lobby action both in the chat and on the lobby overlay.

    A plain ``system_msg`` lands in the chat, which is *behind* the lobby
    overlay — and on mobile the overlay stays open across a session switch
    (there's no second tab to hand off to), so a chat-only error is invisible
    and the tap just looks ignored.  Pair it with a ``lobby_notice`` banner.
    """
    await send_to(ws, {"type": "system_msg", "subtype": "error",
                       "data": {"message": message}})
    await send_to(ws, {"type": "lobby_notice", "message": notice or message})


async def _handle_lobby_message(ws: WebSocket, msg: dict[str, Any]) -> bool:
    """Handle lobby / session-switching messages.  Returns True if handled.

    These don't need a bridge and must not reference the per-session
    ``bridge``/``state``/``config``/``broadcast`` shadows, so they live in
    their own function (Python would otherwise treat those names as locals
    across the whole function once ``_handle_ws_message`` rebinds them).
    """
    msg_type = msg.get("type", "")

    # The page saying it went to the background or came back.  Sent only to a
    # hub whose ``attached`` said it hears it -- an older one answers an
    # unknown type in the chat.  See _note_how_it_ended.
    if msg_type == "visibility":
        if msg.get("hidden"):
            _hidden_ws.add(ws)
        else:
            _hidden_ws.discard(ws)
        return True

    # The page going for real: closed, reloaded or navigated away.  Sent from
    # its ``pagehide``; see _note_how_it_ended.
    if msg_type == "leaving":
        _leaving_ws.add(ws)
        return True

    if msg_type == "list":
        await _push_session_list(ws)
        return True

    if msg_type == "lobby_watch":
        # The tab opened/closed its lobby overlay while staying attached to its
        # session.  While open it joins ``_lobby_watchers`` for live pushes.
        if msg.get("on"):
            _lobby_watchers.add(ws)
            await _push_session_list(ws)   # immediate snapshot
        else:
            _lobby_watchers.discard(ws)
        return True

    if msg_type == "detach":
        await _enter_lobby(ws)
        return True

    if msg_type == "move_list":
        # /move step 1: send the available accounts (name + email) and the
        # directories worth offering, marking the account and cwd this tab's
        # session currently runs under.
        cur = _ws_runtime.get(ws) or _runtime_for_ws(ws)
        cur_cfg = getattr(cur.config, "config_dir", None) if cur and cur.config else None
        cur_sid = getattr(cur.state, "session_id", None) if cur and cur.state else None
        cur_title = getattr(cur.state, "session_title", None) if cur and cur.state else None
        cur_cwd = getattr(cur.config, "cwd", None) if cur and cur.config else None
        accounts = await asyncio.to_thread(_move_accounts_payload, cur_cfg)
        dirs = await asyncio.to_thread(_move_dirs_payload)
        await send_to(ws, {
            "type": "move_accounts",
            "accounts": accounts,
            "dirs": dirs,
            "current_session_id": cur_sid,
            "current_title": cur_title,
            "current_cwd": cur_cwd,
            "has_session": bool(cur_sid),
        })
        return True

    if msg_type == "move_do":
        await _do_move(ws, msg)
        return True

    if msg_type == "lift_halt":
        await _lift_halt_from_lobby(ws, msg.get("id"))
        return True

    # Sent only for a notice the hub gave (session_list's ``restart``): an
    # older hub sends none, and would answer the type in the chat.
    if msg_type == "dismiss_restart_notice":
        await _dismiss_restart_notice(msg.get("id"))
        return True

    if msg_type == "attach":
        rt = _runtime_by_rid(msg.get("rid"))
        if rt is None:
            await _lobby_error(
                ws, "That session is no longer running.",
                "That session is no longer running — it may have been closed. "
                "Pick another below.")
            await _push_session_list(ws)
            return True
        await _attach_ws(ws, rt)
        return True

    if msg_type == "close":
        result = await close_runtime(msg.get("rid"))
        if not result.get("ok"):
            # Already gone (idle teardown, a second click, a stale list).  Not
            # an error worth a banner — the refreshed list below says so.
            await _push_session_list(ws)
            return True
        # The teardown broadcast a new list to every lobby target; this tab may
        # not be one (it could be viewing another session with the overlay up),
        # so make sure *it* sees the session disappear.
        await _push_session_list(ws)
        return True

    if msg_type == "new":
        cur = _runtime_for_ws(ws)
        default_cwd = cur.config.cwd if cur and cur.config else (
            config.cwd if config else None)
        cwd = msg.get("cwd") or default_cwd
        if not _from_the_hubs_page(msg):
            await _ask_first(ws, msg, "start a new session in "
                             + (_said(_link_dir(cwd)) if cwd else "?"))
            return True
        try:
            rt = await _create_runtime(cwd=cwd, no_continue=True)
        except Exception as exc:
            log.exception("failed to create new session")
            await _lobby_error(ws, f"Couldn't start a new session: {exc}")
            return True
        await _attach_ws(ws, rt)
        return True

    if msg_type == "open":
        sid = (msg.get("session_id") or "").strip()
        if not sid:
            await _lobby_error(ws, "No session_id provided.")
            return True
        account = (msg.get("account") or "").strip() or None
        if not _from_the_hubs_page(msg):
            live = _live_runtime_for(sid)
            if live is not None:
                # Showing a session already running sets nothing going: a
                # hub's lobby sends a tab so to one another hub runs
                # (lobby.js onSessionElsewhere), knowing no token of ours.
                await _attach_ws(ws, live)
            else:
                await _ask_first(ws, msg, await _what_opening_does(
                    sid, account, msg.get("cwd") or None))
            return True
        try:
            rt, gone, held = await _open_session(
                ws, sid, account=account, cwd=msg.get("cwd") or None)
        except Exception as exc:
            log.exception("failed to open session %s", sid)
            await _lobby_error(ws, f"Couldn't open that session: {exc}")
            return True
        if gone:
            await _enter_lobby(ws, notice=(
                "That session could no longer be found on disk — it may have "
                "been deleted or moved. Pick a session below to continue."))
        elif held:
            await _push_session_list(ws)      # so declining lands on the list
        else:
            await _attach_ws(ws, rt)
        return True

    return False


def _from_the_hubs_page(msg: dict[str, Any]) -> bool:
    """Whether the lobby message *msg*, an ``open`` or a ``new``, is one the
    hub may act on at once: it carries the token the hub gives its own page
    (``link`` is _LINK_TOKEN) -- a click in the lobby, or a link the lobby
    built -- or the user said yes to it (``confirmed``).  Anything else may
    be what an address asked for that any site's page can send a browser
    to, and the hub asks the page to confirm it first (_ask_first)."""
    if msg.get("confirmed") is True:
        return True
    given = msg.get("link")
    return isinstance(given, str) and _secret_matches(given, _LINK_TOKEN.encode("ascii"))


def _said(text: str, limit: int = 300) -> str:
    """*text*, which a link's address gave, as a question to the user may
    quote it: what is no visible character -- a line break, a control
    character, a direction override that would turn a path around -- as
    ``?``, and longer than *limit* characters cut in the middle: the end
    of a path is what says where it goes."""
    import unicodedata
    shown = "".join(c if c == " " or unicodedata.category(c)[0] not in "CZ" else "?"
                    for c in str(text))
    if len(shown) <= limit:
        return shown
    keep = limit // 3
    return shown[:keep] + " ... " + shown[-(limit - keep):]


def _link_dir(cwd: str) -> str:
    """The directory *cwd*, which a link gave, made absolute and normal by
    its text alone (``os.path.abspath``): ``..`` taken out, which a long run
    of spaces before it could hide.  Nothing is asked of the disk or the
    network for it: a path a link made may be a UNC one, or under an
    automounted ``/net``, which the hub must not reach before the user has
    answered, nor wait on in its event loop (_what_opening_does).  On POSIX
    a ``..`` after a link undoes the link's target, not its name, so a path
    resolved later could be another directory than this one: the hub asks
    about this form and is sent it back (_ask_first), and works where it
    said."""
    try:
        return os.path.abspath(cwd)
    except (ValueError, OSError):           # a NUL in it: no path
        return cwd


async def _what_opening_does(sid: str, account: str | None, cwd: str | None) -> str:
    """What opening session *sid* of *account* in *cwd* does, as
    _ask_first says it: the session, where it would run, and whose.  By its
    title only when *sid* is a session id's shape and *account* the hub's:
    the link gave both, and a path made of them -- a UNC one, on Windows --
    would have the hub reach a machine of the link's choosing, sending it
    the user's credentials, before the user has answered."""
    title = None
    if account is None and _UUID_RE.fullmatch(sid):
        with contextlib.suppress(Exception):
            title = await asyncio.to_thread(read_session_title, sid, None)
    what = (f"open the session \"{_said(title, 120)}\" ({_said(sid, 60)})" if title
            else f"open the session {_said(sid, 60)}")
    if cwd:
        what += f" in {_said(_link_dir(cwd))}"
    if account:
        what += f", of the account {_said(account)}"
    return what


async def _ask_first(ws: WebSocket, msg: dict[str, Any], what: str) -> None:
    """Ask the page *ws* whether to do what its address asked: *msg*, an
    ``open`` or a ``new`` a link the hub's own page did not build asked
    for (_from_the_hubs_page), which does *what*.  Over plain HTTP to a LAN
    address no browser says which page sent it there, so a link on any
    page could otherwise start a session where it likes -- its CLI then
    running that directory's hooks and settings.  The page asks the user
    (``link_confirm`` in app.js) and sends it again ``confirmed``, its
    directory as *what* says it (_link_dir)."""
    request = {k: msg[k] for k in ("type", "session_id", "cwd", "account")
               if isinstance(msg.get(k), str) and msg[k]}
    if "cwd" in request:
        request["cwd"] = _link_dir(request["cwd"])
    await send_to(ws, {
        "type": "link_confirm",
        "request": request,
        "message": (f"This page's address asks the hub to {what}.\n\n"
                    "A link on any web page can ask that, so the hub asks you "
                    "first. Do it?"),
    })


async def _held_elsewhere(ws: WebSocket, sid: str, *, account: str | None,
                          cwd: str | None) -> bool:
    """Whether another process (another hub, a stray ``claude --resume``)
    holds session *sid*; if so *ws* is sent ``session_elsewhere``, which
    offers to go there.  Resuming it here would only hit DuplicateSessionError
    on connect and park unable to run."""
    holder = await _held_by_another(sid)
    if holder is None:
        return False
    await send_to(ws, {
        "type": "session_elsewhere",
        "session_id": sid,
        "holder_pid": holder.holder_pid,
        "started": holder.started,
        "port": holder.port,          # None => not a focusable hub
        "cwd": cwd or "",
        "account": account or "",
    })
    return True


async def _open_session(ws: WebSocket, sid: str, *, account: str | None,
                        cwd: str | None) -> tuple[SessionRuntime | None, bool, bool]:
    """The runtime for session *sid* of *account* (None: the hub's), opened
    if it is not open already -- what the lobby's open and ``/resume`` do.

    Returns ``(runtime, gone, held)``.  *gone*: there is no such session on
    disk any more, so nothing was opened.  *held*: another process holds it
    (``_held_elsewhere``), so nothing was opened.  A runtime that cannot be
    created raises.  The session runs in *cwd*, or in its own directory.
    """
    existing = _live_runtime_for(sid)
    if existing is not None:
        return existing, False, False
    # Gone from disk: without this a stale ?open=<sid> (a browser-restored tab
    # pointing at a deleted or moved session) would create an empty runtime
    # that sits idle with no history, which looks broken with no explanation.
    if await asyncio.to_thread(find_session_dir, sid, account) is None:
        return None, True, False
    if await _held_elsewhere(ws, sid, account=account, cwd=cwd):
        return None, False, True
    cur = _runtime_for_ws(ws)
    default_cwd = cur.config.cwd if cur and cur.config else (
        config.cwd if config else None)
    where = cwd or await asyncio.to_thread(find_session_cwd, sid, account) or default_cwd
    return await _create_runtime(cwd=where, resume=sid, config_dir=account), False, False


async def _handle_resume(ws: WebSocket, rt: SessionRuntime, ref: str) -> None:
    """``/resume <id|title>`` -- the session, in whatever directory or account
    it is in.

    Resolved as a launch's ``--resume`` is (``_settle_launch_resume``): an id
    anywhere on this machine; a title in this session's directory and account
    first, then anywhere, and when several sessions share it, a list of them
    to choose from by id.  The hub's own session, given one in its own
    account, switches to it in place as ``/resume`` always has
    (``_reconfigure``).  Any other tab, or a session in another account, opens
    it as the session list does -- or goes to it, if it is open -- leaving the
    session it was on running.  Never a session another process holds.  Where
    it was found is said once the tab shows it, since showing it clears the
    chat.
    """
    tab_account = str(account_dir(getattr(rt.config, "config_dir", None)))
    cfg = dataclasses.replace(rt.config, resume=ref)
    try:
        found, note, err = await asyncio.to_thread(functools.partial(
            _settle_launch_resume, cfg, how="/resume"))
    except Exception as exc:
        log.exception("/resume %s: could not look it up", ref)
        err, found, note = f"Couldn't look for that session: {exc}", None, None

    async def say(subtype: str, text: str) -> None:
        await send_to(ws, {"type": "system_msg", "subtype": subtype,
                           "data": {"message": text}})

    if err:
        await say("error", f"Resume failed: {err}")
        return
    sid = found.resume
    account = found.config_dir or tab_account
    if sid == getattr(rt.state, "session_id", None):
        await say("info", "That is the session this tab is on.")
        return
    live = _live_runtime_for(sid)
    if live is not None:
        await _attach_ws(ws, live)
    elif rt is _default_runtime and _same_path(account, tab_account):
        if await _held_elsewhere(ws, sid, account=account, cwd=found.cwd):
            return
        await say("info", f"Resuming {ref} ...")
        ok, why = await _reconfigure(resume=sid)
        if not ok:
            await say("error", f"Resume failed: {why}")
            return
    else:
        try:
            # found.cwd is the session's own directory: the resolver follows
            # it there (_follow).
            target, gone, held = await _open_session(
                ws, sid, account=account, cwd=found.cwd)
        except Exception as exc:
            log.exception("/resume %s: could not open it", ref)
            await say("error", f"Resume failed: {exc}")
            return
        if gone:
            await say("error", f"Resume failed: session {sid} is no longer on disk.")
            return
        if held:
            return
        await _attach_ws(ws, target)
    if note:
        await say("info", note)


async def _do_interrupt(bridge: Any, broadcast: Any) -> None:
    """Interrupt the running turn and report it *accurately*.

    ``run_turn`` owns the announcement for a live turn: it emits "Interrupting…"
    the moment the interrupt is noticed, then defers the visible ``turn_end``
    interrupted marker until the CLI actually stops — after its wind-down
    output.  Broadcasting "Turn interrupted." here as well was both a duplicate
    and a lie: it declared the turn over the instant the user pressed Ctrl-C,
    while the CLI was still streaming.  From a report: "it says it's interrupted
    but then it keeps working and outputting text."  So only speak up when no
    live ``run_turn`` will — a ghost turn, or an idle session.

    ``turn_active`` is sampled *before* the await: ``bridge.interrupt()`` can
    return after ``run_turn`` has already exited and cleared it.
    """
    live = bridge.turn_active.is_set()
    await bridge.interrupt()
    if not live:
        await broadcast({"type": "system_msg", "subtype": "interrupted",
                         "data": {"message": "Interrupting…"}})


async def _handle_ws_message(ws: WebSocket, msg: dict[str, Any]) -> None:
    """Dispatch an incoming WebSocket message, then ack it if it was a prompt.

    The ack is applied **here**, once, rather than at each of the dispatcher's
    two dozen early returns.  A tab that sent a ``prompt_id`` has a watchdog
    running against it, so a branch that forgets to ack doesn't fail safe — it
    produces a spurious "no response from the server" and closes a healthy
    socket.  Defaulting the un-dispositioned case to ``immediate`` (the branch
    answered inline: an immediate command, ``/mcp``, an interrupt, an error
    reply) makes the protocol total by construction, so a *future* early return
    can't reintroduce that.
    """
    try:
        await _dispatch_ws_message(ws, msg)
    finally:
        if not msg.get("_acked"):
            await _ack_prompt(ws, msg, PROMPT_IMMEDIATE)


async def _dispatch_ws_message(ws: WebSocket, msg: dict[str, Any]) -> None:
    """Dispatch an incoming WebSocket message."""
    # Lobby / session-switching messages route independently of any bridge.
    if await _handle_lobby_message(ws, msg):
        return

    # Everything below operates on the runtime this tab is attached to.
    # Use the *genuine* attachment (``_ws_runtime``) rather than
    # ``_runtime_for_ws``, whose default-runtime fallback would silently route
    # a message from an unattached (lobby) socket into the default session's
    # queue — where the sender, not being in that runtime's client set, never
    # sees the resulting ``queue_update`` and the prompt appears to vanish.
    rt = _ws_runtime.get(ws)
    if rt is None:
        # Socket isn't attached to any session (e.g. it reloaded into the
        # lobby).  A session op (message/command) means the user wants to act
        # on a session, so attach them to the default runtime first — that
        # sends the session's initial state and, crucially, registers the
        # socket as a viewer so it actually receives queue/status updates.
        rt = _default_runtime
        if rt is None:
            await send_to(ws, {"type": "system_msg", "subtype": "warning",
                               "data": {"message": "No session attached."}})
            return
        await _attach_ws(ws, rt)
    # The default runtime's bridge is built off the hot startup path, so a very
    # fast message can arrive before it exists.  Rather than blocking (which
    # hides the prompt from the queue panel), queue user messages immediately
    # so they're visible, then let the bridge drain them once ready.
    if rt.bridge is None:
        state = rt.state
        if state is not None and msg.get("type") == "message":
            text = (msg.get("text") or "").strip()
            if text:
                kind, _payload = classify(text)
                if kind == "message":
                    state.queued_prompts.append(text)
                    await _broadcast_queue_update(rt)
                    # Tell the user their prompt isn't running yet — otherwise a
                    # message queued against a not-yet-connected (or wedged)
                    # bridge just sits there with no "working" state and no
                    # error, looking like it vanished.
                    await send_to(ws, {
                        "type": "system_msg", "subtype": "warning",
                        "data": {"message":
                            "Session is still starting — your prompt is queued "
                            "and will run once it connects."},
                    })
                    await _ack_prompt(ws, msg, PROMPT_QUEUED)
                    return
        # For non-message types, wait for the bridge.
        if rt is _default_runtime:
            await _bridge_ready.wait()

    bridge = rt.bridge
    state = rt.state
    config = rt.config
    broadcast = rt.broadcast
    if bridge is None or state is None or config is None:
        await send_to(ws, {"type": "system_msg", "subtype": "error",
                           "data": {"message": "Session not ready yet — try again."}})
        await _ack_prompt(ws, msg, PROMPT_REJECTED)
        return
    msg_type = msg.get("type", "")

    # --- User message ---
    if msg_type == "message":
        text = (msg.get("text") or "").strip()
        if not text:
            return

        # Check if it's a slash command.
        kind, payload = classify(text)

        if kind == "empty":
            return

        if kind == "error":
            await send_to(ws, {"type": "system_msg", "subtype": "error",
                               "data": {"message": payload}})
            return

        if kind == "interrupt":
            await _do_interrupt(bridge, broadcast)
            return

        if kind == "loop":
            await _handle_loop(ws, bridge, payload)
            return

        if kind == "resume-after-limit":
            await _handle_resume_after_limit(ws, bridge, payload)
            return

        if kind in ("quit", "force-quit"):
            await bridge.stop()
            await send_to(ws, {"type": "system_msg", "subtype": "shutdown",
                               "data": {"message": "Shutting down."}})
            return

        if kind in ("switch-cwd", "resume-pick") and rt is not _default_runtime:
            # These reconfigure the *default* runtime in place; from a
            # secondary session, the way to change folder is the lobby
            # (Sessions → open/new), or /resume <id|title>.
            await send_to(ws, {"type": "system_msg", "subtype": "info",
                               "data": {"message": "Use Sessions to open a different folder or session."}})
            return

        if kind == "switch-cwd":
            await send_to(ws, {"type": "system_msg", "subtype": "info",
                               "data": {"message": f"Switching to {payload} ..."}})
            ok, err = await _reconfigure(cwd=payload)
            if not ok:
                await send_to(ws, {"type": "system_msg", "subtype": "error",
                                   "data": {"message": f"Move failed: {err}"}})
            return

        if kind == "resume-pick":
            # Open the session picker in the browser.
            await send_to(ws, {"type": "navigate", "url": _THE_PICKER})
            return

        if kind == "resume":
            await _handle_resume(ws, rt, payload)
            return

        # /mcp — list/manage MCP servers.  Needs the live SDK client
        # (async control requests), so it can't be a synchronous immediate
        # command; handle it here like the other bridge-backed commands.
        if kind == "mcp":
            await _handle_mcp(ws, rt, payload)
            return

        # /usage -- the account's plan limits.  A network fetch, so it can't
        # be a synchronous immediate command either.
        if kind == "usage":
            await _handle_usage(ws, rt)
            return

        if kind == "history":
            await _handle_history(ws, rt, payload)
            return

        if kind == "export":
            await _handle_export(ws, rt, payload)
            return

        # /apikey -- the session's own API key, in a Config only this module
        # can replace.
        if kind == "apikey":
            await _handle_apikey(ws, rt, payload)
            return

        # `/model` with no argument is "what can I switch to?", so it must
        # answer from the API rather than from an hour-old cache.  Awaited, not
        # fired-and-forgotten: the whole point is that the list rendered a line
        # below is the refreshed one.
        if kind == "model-show":
            await _refresh_models_for_show()

        # Try immediate command.
        result = await run_immediate_command(kind, payload, state, config)
        if result is not None:
            for m in result.messages:
                await send_to(ws, m)
            if result.state_updates:
                await broadcast(_status_snapshot(state, config))
            if result.forward_to_sdk and result.forward_payload:
                if kind == "rename":
                    await _forward_cli_command(rt, result.forward_payload)
                else:
                    # e.g. /queue send, which pops a pending prompt and runs it —
                    # a prompt nobody has echoed yet.
                    await _enqueue_prompt(rt, result.forward_payload)
            if result.login_launched:
                # Browser OAuth completes asynchronously; watch for it, then
                # refresh the account field / status bar for this runtime.
                asyncio.create_task(_watch_login(rt, result.login_launched))
            return

        # /graphify explain|path|diagnose — read-only queries against the
        # existing graph.  Run the graphify CLI directly (fast, deterministic,
        # no LLM turn) and stream its output back into the transcript.
        if kind == "graphify-cli":
            await _run_graphify_cli(ws, payload)
            return

        # /graphify — build the prompt here so we can give feedback and
        # route as a plain message (handled everywhere in the bridge).
        if kind == "graphify":
            path_arg = payload.strip() or "."
            await broadcast({"type": "system_msg", "subtype": "info",
                             "data": {"message": f"/graphify {path_arg} — loading skill..."}})
            from sdk_bridge import _build_graphify_prompt
            prompt = _build_graphify_prompt(payload)
            if state.busy:
                state.queued_prompts.append(prompt)
                await _broadcast_queue_update(rt)
            else:
                await _enqueue_prompt(rt, prompt)
            return

        # User messages while busy or connecting go to the pending queue
        # (displayed in the queue panel).  The bridge's _between_turns()
        # drains state.queued_prompts between turns; worker_loop() also
        # checks queued_prompts after the initial connect completes.
        if kind == "message" and (state.busy or state.connecting):
            state.queued_prompts.append(payload)
            await _broadcast_queue_update(rt)
            await _ack_prompt(ws, msg, PROMPT_QUEUED)
            return

        # Everything else (commands, messages while idle) → event queue.
        # A plain message goes through _enqueue_prompt so it lands in the
        # transcript exactly once: the frontend echoes optimistically only when
        # its ``_isBusy`` is false at send time, and it reports which way it
        # went via ``client_echoed``.
        if kind == "message":
            ok = await _enqueue_prompt(
                rt, payload,
                echoed_by=ws if msg.get("client_echoed") else None)
            await _ack_prompt(
                ws, msg, PROMPT_ENQUEUED if ok else PROMPT_REJECTED)
            return
        # /btw forks the conversation and answers alongside the live turn, so
        # it must not go near the worker -- the worker is busy being the turn.
        # Falls through to the event queue when there is nothing to fork (a
        # session with no id yet), where it behaves as it always did: an
        # ordinary prompt at the front of the queue.
        if kind == "btw" and await bridge.run_btw(payload):
            await _ack_prompt(ws, msg, PROMPT_IMMEDIATE)
            return

        bridge.event_queue.put_nowait((kind, payload))
        await _ack_prompt(ws, msg, PROMPT_IMMEDIATE)

    # --- Explicit command (alternative to prefixed message) ---
    elif msg_type == "command":
        text = (msg.get("text") or "").strip()
        if text and not text.startswith("/"):
            text = "/" + text
        if text:
            # Re-dispatch as a message.  Mutate in place rather than building a
            # new dict: the ack bookkeeping lives on the message, so a copy
            # would be acked by the inner call and then acked *again* by this
            # one's wrapper, and the tab would see two answers for one prompt.
            msg["type"] = "message"
            msg["text"] = text
            await _handle_ws_message(ws, msg)

    # --- Interrupt ---
    elif msg_type == "interrupt":
        await _do_interrupt(bridge, broadcast)

    # --- Permission response ---
    elif msg_type == "permission_response":
        allow = bool(msg.get("allow", False))
        bridge.resolve_permission(allow)

    else:
        await send_to(ws, {"type": "system_msg", "subtype": "warning",
                           "data": {"message": f"unknown message type: {msg_type}"}})


# ---------------------------------------------------------------------------
# graphify read-only CLI subcommands
# ---------------------------------------------------------------------------

def _build_graphify_cli_argv(payload: str) -> tuple[list[str] | None, str | None]:
    """Parse ``/graphify <sub> ...`` into an argv for ``python -m graphify``.

    Only the read-only subcommands (explain / path / diagnose) are handled
    here.  Returns ``(argv, None)`` on success or ``(None, usage_error)``.
    """
    import shlex

    parts = payload.strip().split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    base = [sys.executable, "-m", "graphify"]

    if sub == "explain":
        if not rest:
            return None, "usage: /graphify explain <node>"
        # Single node label — honour surrounding quotes, otherwise pass the
        # whole remainder as one argument (labels may contain spaces).
        toks = shlex.split(rest)
        label = toks[0] if len(toks) == 1 else rest
        return base + ["explain", label], None

    if sub == "path":
        toks = shlex.split(rest)
        if len(toks) != 2:
            return None, "usage: /graphify path <A> <B>  (quote names with spaces)"
        return base + ["path", toks[0], toks[1]], None

    if sub == "diagnose":
        toks = shlex.split(rest) if rest else []
        if not toks:
            toks = ["multigraph"]
        return base + ["diagnose", *toks], None

    return None, f"unknown graphify subcommand: {sub!r}"


async def _handle_mcp(ws: WebSocket, rt: "SessionRuntime", payload: str) -> None:
    """Handle the ``/mcp`` command: list or manage MCP servers.

    ``/mcp``                     — list servers with status + tool counts
    ``/mcp tools [server]``      — list tools (all servers or one)
    ``/mcp reconnect <server>``  — reconnect a failed / disconnected server
    ``/mcp enable  <server>``    — enable (reconnect) a server
    ``/mcp disable <server>``    — disable (disconnect) a server
    ``/mcp auth <server>``       — sign a remote server in (OAuth in a browser)
    ``/mcp callback [server] <address>`` — finish that sign-in from another
                                   machine's browser
    """
    bridge = rt.bridge
    if bridge is None or getattr(bridge, "client", None) is None:
        await send_to(ws, {"type": "system_msg", "subtype": "error",
                           "data": {"message": "MCP: SDK not connected yet."}})
        return

    parts = payload.split()
    sub = parts[0].lower() if parts else ""

    if sub == "callback":
        _run_mcp_signin_step(_finish_mcp_signin(ws, rt, bridge, parts[1:]))
        return

    if sub in ("auth", "reconnect", "enable", "disable"):
        name = " ".join(parts[1:]).strip()
        if not name:
            await _say(ws, f"usage: /mcp {sub} <server>", "error")
            return
        if sub == "auth":
            _run_mcp_signin_step(_start_mcp_signin(ws, rt, bridge, name))
            return
        try:
            if sub == "reconnect":
                await bridge.reconnect_mcp_server(name)
                verb = "reconnected"
            else:
                await bridge.toggle_mcp_server(name, enabled=(sub == "enable"))
                verb = "enabled" if sub == "enable" else "disabled"
            await send_to(ws, {"type": "system_msg", "subtype": "info",
                               "data": {"message": f"MCP server '{name}' {verb}."}})
        except Exception as exc:  # noqa: BLE001 — surface any control failure
            await send_to(ws, {"type": "system_msg", "subtype": "error",
                               "data": {"message": f"MCP {sub} failed for '{name}': {exc}"}})
        return

    # Default: list servers (optionally the full tool list via `/mcp tools`).
    tools_mode = sub == "tools"
    filter_name = " ".join(parts[1:]).strip() if tools_mode else ""
    try:
        servers = await bridge.get_mcp_status()
    except Exception as exc:  # noqa: BLE001 — surface connection/API failures
        await send_to(ws, {"type": "system_msg", "subtype": "error",
                           "data": {"message": f"MCP status unavailable: {exc}"}})
        return

    content = format_mcp_status(
        servers, tools_mode=tools_mode, filter_name=filter_name,
        signing_in=_mcp_signins_in(rt),
    )
    await send_to(ws, {"type": "modal", "title": "MCP Servers", "content": content})


# -- Signing an MCP server in -------------------------------------------------
#
# A remote server that answers 401 (WordPress.com's, for one) is "needs auth"
# until someone signs in. The CLI runs the OAuth flow when asked
# (``SDKBridge.authenticate_mcp_server``). It hands back the address to open,
# then waits up to 5 minutes for the browser to come back to
# ``localhost:<port>``. When it does, the CLI stores the tokens and reconnects
# the server by itself (for an address pasted with ``/mcp callback``, we
# reconnect it). Nothing tells us when the browser comes back, so a watcher
# polls the server's status and says so in the session.
#
# Both commands run beside the tab's message loop, not in it: each waits on the
# CLI, which waits on the remote server, up to a minute a request, and the
# tab's next messages (an interrupt, a permission answer) must not queue behind.

#: How long a sign-in is watched: the CLI's own 5 minutes, plus time for the
#: token exchange and the reconnect after it.
MCP_SIGNIN_WATCH_S = 330.0
MCP_SIGNIN_POLL_S = 5.0

#: Each sign-in being watched, by (runtime id, server name). A second
#: ``/mcp auth`` for a server replaces its watcher, as the CLI replaces its
#: flow. The keys are also the sign-ins ``/mcp callback`` can finish.
_mcp_signin_watchers: dict[tuple[str, str], asyncio.Task] = {}

#: The ``/mcp auth`` and ``/mcp callback`` commands running, held so that none
#: is collected half done.
_mcp_signin_steps: set[asyncio.Task] = set()


def _run_mcp_signin_step(step: Any) -> None:
    """Run coroutine *step* as a task of its own, off the tab's message loop."""
    task = asyncio.create_task(step)
    _mcp_signin_steps.add(task)
    task.add_done_callback(_mcp_signin_steps.discard)


def _mcp_signins_in(rt: "SessionRuntime") -> list[str]:
    """The servers whose sign-in is in progress in session *rt*."""
    return [n for (rid, n) in _mcp_signin_watchers if rid == rt.rid]


async def _mcp_server_status(bridge: Any, name: str) -> dict[str, Any] | None:
    """Server *name*'s entry in the CLI's MCP status, or None when the status
    cannot be read or does not list it."""
    try:
        servers = await bridge.get_mcp_status()
    except Exception:  # noqa: BLE001 -- a busy or restarting CLI
        return None
    return next((s for s in servers if s.get("name") == name), None)


async def _start_mcp_signin(ws: WebSocket, rt: "SessionRuntime", bridge: Any,
                            name: str) -> None:
    """``/mcp auth <server>``: start the sign-in, give the asking tab its link."""
    # The CLI that will hold the flow, taken before anything is awaited: if the
    # session reconnects meanwhile, the flow goes with the CLI it was in.
    client = bridge.client
    before = (await _mcp_server_status(bridge, name) or {}).get("status")
    # Nothing in a status reading would show a sign-in finishing on these: a
    # connected server stays connected, and the CLI does not reconnect a
    # disabled one after it.
    if before == "connected":
        await _say(ws, f"MCP server '{name}' is already signed in and connected.")
        return
    if before == "disabled":
        await _say(ws, f"MCP server '{name}' is disabled: run /mcp enable {name} first.",
                   "error")
        return
    try:
        resp = await bridge.authenticate_mcp_server(name)
    except Exception as exc:  # noqa: BLE001 -- the CLI's wording is the explanation
        await _say(ws, f"MCP sign-in failed for '{name}': {exc}", "error")
        return
    if rt.bridge is not bridge or bridge.client is not client:
        await _say(ws, f"The session reconnected while the sign-in for '{name}' was "
                       f"starting. Run /mcp auth {name} again.", "error")
        return
    url = resp.get("authUrl")
    log.info("MCP sign-in started for %r (rt=%s, needs the browser: %s)",
             name, rt.rid, bool(url))
    if not isinstance(url, str) or not url:
        await _say(ws, f"MCP server '{name}' signed in without a browser step; "
                       "reconnecting it.")
        _watch_mcp_signin(rt, bridge, client, name, before)
        return
    port = resp.get("callbackPort")
    page = f"localhost:{port}" if port else "localhost"
    message = (
        f"Sign in MCP server '{name}': open the link below and approve access.\n\n"
        "If that browser is on the hub's machine, nothing more is needed: the "
        "sign-in finishes by itself, and this session says so.\n\n"
        "If it is on another device (a phone, another computer), the browser ends "
        f"on a {page} page that will not load. Copy that page's address and send:\n"
        f"/mcp callback {name} <address>\n\n"
        "The link stops working after 5 minutes."
    )
    data: dict[str, Any] = {"message": message}
    if url.lower().startswith(("https://", "http://")):
        data["link"] = {"url": url, "label": f"Sign in {name}"}
    else:
        # The page makes anchors of web addresses only; anything else is shown.
        data["message"] = f"{message}\n\n{url}"
    await send_to(ws, {"type": "system_msg", "subtype": "info", "data": data})
    _watch_mcp_signin(rt, bridge, client, name, before)


async def _finish_mcp_signin(ws: WebSocket, rt: "SessionRuntime", bridge: Any,
                             args: list[str]) -> None:
    """``/mcp callback [server] <address>``: finish a sign-in whose browser
    could not reach the hub's ``localhost``. *args* are the words after
    ``callback``; the server can be left out when this session has only one
    sign-in in progress."""
    if not args or not args[-1].lower().startswith(("http://", "https://")):
        await _say(ws, "usage: /mcp callback [server] <address the browser ended on>",
                   "error")
        return
    address = args[-1]
    name = " ".join(args[:-1]).strip()
    if not name:
        pending = _mcp_signins_in(rt)
        if len(pending) != 1:
            await _say(ws, "usage: /mcp callback <server> <address>"
                       + (f" (sign-ins in progress: {', '.join(pending)})" if pending
                          else " (no sign-in is in progress: run /mcp auth <server> first)"),
                       "error")
            return
        name = pending[0]
    try:
        await bridge.submit_mcp_oauth_callback(name, address)
    except Exception as exc:  # noqa: BLE001 -- the CLI's wording is the explanation
        await _say(ws, f"MCP sign-in failed for '{name}': {exc}", "error")
        return
    # Reported from here on, not by the watcher: the outcome is known now.
    watcher = _mcp_signin_watchers.pop((rt.rid, name), None)
    if watcher is not None:
        watcher.cancel()
    try:
        await bridge.reconnect_mcp_server(name)
    except Exception as exc:  # noqa: BLE001 -- the CLI's wording is the explanation
        await rt.broadcast(_mcp_signin_notice(name, {"status": "failed", "error": str(exc)}))
        return
    # The reconnect raises unless the server came up, so an unreadable status
    # here still means connected.
    await rt.broadcast(_mcp_signin_notice(name, await _mcp_server_status(bridge, name))
                       or {"type": "system_msg", "subtype": "info",
                           "data": {"message": f"MCP server '{name}' is signed in "
                                               "and reconnected."}})


def _mcp_signin_notice(name: str, server: dict[str, Any] | None) -> dict[str, Any] | None:
    """What to tell the session about *server*, its status entry, once a
    sign-in has moved it, or None while its status (or its absence) does not
    settle the sign-in."""
    status = (server or {}).get("status")
    if status == "connected":
        n = len(server.get("tools") or [])
        tools = f"{n} tool{'s' if n != 1 else ''}"
        return {"type": "system_msg", "subtype": "info",
                "data": {"message": f"MCP server '{name}' is signed in and connected "
                                    f"({tools}). The next turn can use them."}}
    if status == "failed":
        why = f": {server['error']}" if server.get("error") else ""
        return {"type": "system_msg", "subtype": "warning",
                "data": {"message": f"MCP server '{name}' failed to connect after "
                                    f"signing in{why}. Try /mcp reconnect {name}."}}
    return None


def _watch_mcp_signin(rt: "SessionRuntime", bridge: Any, client: Any, name: str,
                      before: str | None) -> None:
    """Start watching *name*'s sign-in in session *rt*, held by *client*;
    *before* is the server's status when it started."""
    key = (rt.rid, name)
    old = _mcp_signin_watchers.pop(key, None)
    if old is not None:
        old.cancel()
    task = asyncio.create_task(_await_mcp_signin(rt, bridge, client, name, before),
                               name=f"mcp-signin-{name}")
    _mcp_signin_watchers[key] = task

    def forget(t: asyncio.Task) -> None:
        if _mcp_signin_watchers.get(key) is t:
            del _mcp_signin_watchers[key]
    task.add_done_callback(forget)


async def _await_mcp_signin(rt: "SessionRuntime", bridge: Any, client: Any,
                            name: str, before: str | None) -> None:
    """Poll *name*'s status until the sign-in shows, then say so in the session.

    A reading counts only once the status has moved from *before*: a server
    that was failing already is still failing until the sign-in lands, which
    says nothing about it. A reading that cannot be had, or that leaves the
    server out, is tried again. Stops without a word if the session reconnects
    meanwhile: the flow lived in the CLI that went, and the new CLI reports the
    server's state anew.
    """
    status, moved = before, False
    deadline = time.monotonic() + MCP_SIGNIN_WATCH_S
    while time.monotonic() < deadline:
        await asyncio.sleep(MCP_SIGNIN_POLL_S)
        if rt.bridge is not bridge or bridge.client is not client:
            return
        server = await _mcp_server_status(bridge, name)
        if server is None:
            continue
        status = server.get("status")
        moved = moved or status != before
        notice = _mcp_signin_notice(name, server) if moved else None
        if notice is not None:
            await rt.broadcast(notice)
            return
    now = f" (its status: {status})" if status else ""
    await rt.broadcast({"type": "system_msg", "subtype": "warning",
                        "data": {"message": f"MCP server '{name}' was not seen to finish "
                                            f"signing in within 5 minutes{now}. If you "
                                            "finished in a browser, try /mcp reconnect "
                                            f"{name}; otherwise /mcp auth {name} again."}})


async def _handle_apikey(ws: WebSocket, rt: "SessionRuntime", payload: str) -> None:
    """``/apikey``: whether this session has an API key of its own.

    A session's own key is the ``ANTHROPIC_API_KEY`` of the launch that opened
    it (``Config.api_key``; see ``HANDOVER_KEYS_ENV``).  ``/apikey off`` drops
    it, here and in what the hub remembers, and reconnects the session's CLI
    on its account's own login.  The key itself is never shown.
    """
    arg = payload.strip().lower()
    key = getattr(rt.config, "api_key", None)
    level = "info"
    if arg not in ("", "off"):
        # Never repeated back: what was typed may be a key, pasted in hope.
        level = "error"
        text = ("/apikey takes nothing but off: it says whether this session "
                "has an API key of its own, and /apikey off drops it. A key is "
                "never typed here. Set ANTHROPIC_API_KEY in the environment of "
                "the launch that opens the session, or put the key in the "
                "account's settings.json.")
    elif arg == "" and key:
        text = ("This session has its own API key, from the launch that opened "
                "it, and is billed per token to that key. /apikey off drops it.")
    elif arg == "":
        text = ("This session has no API key of its own, so it uses its "
                "account's login (and a key in the account's settings.json, if "
                "there is one). A launch with ANTHROPIC_API_KEY set gives the "
                "session it opens a key of its own.")
    elif not key:
        text = "This session has no API key of its own."
    else:
        _replace_runtime_config(rt, api_key=None)
        sid = getattr(rt.state, "session_id", None)
        if sid:
            _session_api_keys.pop(sid, None)
        if rt.bridge is not None:
            # Through the worker, never a task of its own: see the note on
            # the reconnect in api_session_launch.
            rt.bridge.event_queue.put_nowait(("connect", ""))
        text = ("This session no longer has an API key of its own: reconnecting "
                "on its account's own login.")
    await send_to(ws, {"type": "system_msg", "subtype": level,
                       "data": {"message": text}})


async def _handle_usage(ws: WebSocket, rt: "SessionRuntime") -> None:
    """Handle ``/usage``: show the session's account's plan limits in a modal.

    Two ``command_data`` messages go to the asking tab only.  The first,
    ``{"loading": true}``, goes at once, so the modal opens before the
    network answers.  The second carries the limits or an ``error``
    (``plan_usage.usage_report``).  The fetch blocks, so it runs in a thread.
    It uses the *runtime's* account: a session on another account shows that
    account's limits.  A session billed to an API key has none, even on an
    account with a subscription, and is told so instead.  static/usage.js
    draws them.
    """
    config_dir = getattr(rt.config, "config_dir", None)
    await send_to(ws, {"type": "command_data", "label": "usage",
                       "data": {"loading": True}})
    try:
        if billed_to_api_key(rt.state):
            data = await asyncio.to_thread(
                plan_usage.api_key_report, config_dir, rt.state.api_key_source)
        else:
            data = await asyncio.to_thread(plan_usage.usage_report, config_dir)
    except Exception:  # noqa: BLE001 -- a bug; say so rather than hang "Loading"
        log.exception("/usage: building the report failed")
        data = {"error": "Failed to load usage data (see the hub log)."}
    await send_to(ws, {"type": "command_data", "label": "usage", "data": data})


async def _run_graphify_cli(ws: WebSocket, payload: str) -> None:
    """Run a read-only graphify subcommand and stream its output to ``ws``."""
    argv, err = _build_graphify_cli_argv(payload)
    if err:
        await send_to(ws, {"type": "system_msg", "subtype": "error",
                           "data": {"message": err}})
        return

    sub_label = payload.strip().split(None, 1)[0]
    await send_to(ws, {"type": "system_msg", "subtype": "info",
                       "data": {"message": f"/graphify {sub_label} — running..."}})

    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=config.cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
        text = out.decode("utf-8", "replace").rstrip()
        rc = proc.returncode
    except asyncio.TimeoutError:
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        await send_to(ws, {"type": "system_msg", "subtype": "error",
                           "data": {"message": "graphify timed out after 60s"}})
        return
    except Exception as e:  # noqa: BLE001 — surface any launch/IO failure
        await send_to(ws, {"type": "system_msg", "subtype": "error",
                           "data": {"message": f"graphify failed: {e}"}})
        return

    if not text:
        text = f"(no output, exit code {rc})"
    elif rc:
        text = f"{text}\n\n(exit code {rc})"
    await send_to(ws, {"type": "command_data", "data": text})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

# Third-party modules the serving process cannot start without, mapped to the
# distribution that provides them.  ``graphifyy`` is deliberately absent: it is
# named in a prompt for the agent to run, never imported here.
_REQUIRED_MODULES = {
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
    "websockets": "websockets",
    "psutil": "psutil",
    "claude_agent_sdk": "claude-agent-sdk",
    "agent_comms": "agent-comms",
}

#: The oldest release of a dependency whose interface this code uses, by
#: distribution.  agent-comms is installed from a git URL, which pip counts as
#: satisfied by whatever release is already installed: without a floor, a hub
#: updated by ``git pull`` would run against an older package and lose its
#: halts to errors logged at DEBUG.
_MIN_VERSIONS = {
    "agent-comms": (1, 0, 0),
}


def _release(version: str) -> tuple[int, ...]:
    """The release numbers of *version* (``"1.2.0.dev3"`` -> ``(1, 2, 0)``)."""
    out = []
    for part in version.split("."):
        digits = re.match(r"\d+", part)
        if not digits:
            break
        out.append(int(digits.group()))
    return tuple(out)


def _older_than(version: str, floor: tuple[int, ...]) -> bool:
    """Whether *version* is a release before *floor*, missing numbers read as
    0: ``1.1`` is ``1.1.0``, where tuples alone would put ``(1, 1)`` first."""
    have = _release(version)
    width = max(len(have), len(floor))
    return have + (0,) * (width - len(have)) < floor + (0,) * (width - len(floor))


def _requirement_line(requirements: Path, dist: str) -> str:
    """*dist*'s line in the requirements file *requirements*, which says where
    it comes from (a git tag, for agent-comms); the bare name without one."""
    try:
        lines = requirements.read_text(encoding="utf-8").splitlines()
    except OSError:
        return dist
    for line in lines:
        line = line.strip()
        if re.match(rf"{re.escape(dist)}(?![\w.-])", line, re.IGNORECASE):
            return line
    return dist


def _require_dependencies(*, dialog: bool = False) -> None:
    """Fail with an actionable message, not a traceback, if deps are missing.

    *dialog*: show the failure in a dialog as well, for a launch that meant to
    open a tab (see ``_report_launch_failure``).

    ``fastapi``/``uvicorn`` are imported deep inside ``main()`` (see the note at
    the top of this file), so a Python without them gets ~40 lines of startup
    output and then a bare ``ModuleNotFoundError: No module named 'uvicorn'`` —
    with nothing to say *which* interpreter lacked it. That is the whole
    question when several Pythons can run this file: a WSL ``python3`` and a
    Windows ``D:\\python314\\python.exe`` are different environments, and until
    the path-namespace check was added a WSL launch never reached this code at
    all, because it silently joined the Windows hub and exited (see
    resolved-issues.md). "It worked yesterday" was that join, not a working
    install.

    Checked with ``find_spec``, which locates without importing, so this costs
    nothing measurable and does not undo the lazy-import optimisation. All
    missing packages are reported at once — fixing them one traceback at a time
    is several minutes of nothing.  So is a package older than
    :data:`_MIN_VERSIONS` allows, by its installed metadata.
    """
    import importlib.metadata
    import importlib.util

    missing: list[str] = []
    for mod, dist in _REQUIRED_MODULES.items():
        try:
            found = importlib.util.find_spec(mod) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            missing.append(dist)
    stale: dict[str, str] = {}      # distribution -> what to say of it
    for dist, floor in _MIN_VERSIONS.items():
        try:
            have = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            continue    # missing above, or on the path without metadata
        if _older_than(have, floor):
            stale[dist] = f"{dist} {have} (needs {'.'.join(map(str, floor))} or newer)"
    if not missing and not stale:
        return

    requirements = Path(__file__).resolve().parent / "requirements.txt"
    lines: list[str] = []
    if missing:
        lines.append(f"orchestrator2 can't start: missing {len(missing)} required "
                     f"package(s): {', '.join(missing)}")
    if stale:
        lines.append(f"orchestrator2 can't start: too old: {', '.join(stale.values())}")
    lines.append(f"  Interpreter: {sys.executable}")
    if missing:
        lines.append(f"  Install with: {sys.executable} -m pip install -r {requirements}")
    for dist in stale:
        # That one alone: --upgrade -r would move every package listed to its
        # newest release as well.
        lines.append(f'  Upgrade with: {sys.executable} -m pip install --upgrade '
                     f'"{_requirement_line(requirements, dist)}"')
    if sys.platform != "win32":
        lines.append("  (This is not the Windows Python. If you meant to use the "
                     "Windows install, run it from Windows — a server started here "
                     "cannot share paths or sessions with that one.)")
    # Also to launch-error.log, the --log-file and a dialog: a tray launch's
    # console and a failed restart's are gone or unseen.
    _stop_launch("\n".join(lines), dialog=dialog, code=1)


def _probe_hub(port: int) -> "dict | _HubOfAnotherNamespace | None":
    """Return a running orchestrator2 hub's ``/api/whoami`` on *port*, or
    None when none is there to join -- yet: one may come up -- or
    OTHER_NAMESPACE when a hub of another path namespace holds it, which this
    launch can never join (_of_another_namespace).

    Any orchestrator2 hub on the port is eligible — different accounts share
    the same hub, with each session spawning its own bridge subprocess in
    the launcher's account.

    Retries the HTTP request a few times on *timeout* (the hub is up but its
    event loop was momentarily busy).  Without this, a transient stall would
    make the probe fail, and the launcher would then spin up a whole *second*
    server on a different port — a slow full SDK startup that also litters the
    browser with duplicate/stray tabs.

    Asked of a port the launch found held (main, _port_for_launch): a free
    one its bind tells at once, where this would take a second.  The retries
    are gated behind a TCP-listening check, so that a port held with nothing
    listening -- one the system keeps, or a holder just gone -- costs at most
    the check's 1 s rather than three HTTP timeouts.  The OS accepts a
    loopback connection to a listening socket in well under a millisecond
    even when the app's event loop is blocked; but Windows refuses one to a
    port nothing listens on only after about 2 s (it retries the SYN), so
    there the check takes its whole timeout.

    What answers must prove it holds this user's local token (_hub_urlopen).
    One that answers as a hub does and proves nothing -- an older hub, or
    another user's program on the port -- raises LaunchRefused, and so does
    a hub that refuses the launch: left to start a hub of its own, the
    launch would ask for half a minute (main) and then serve the user's
    next session on another port, beside a hub it could not join.
    Anything else on the port is no hub: None.
    """
    import urllib.error

    # Is anything listening at all?  (Loopback connect is instant for a live
    # server regardless of how busy its event loop is.)
    probe_sock = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    probe_sock.settimeout(1.0)
    try:
        probe_sock.connect(("127.0.0.1", port))
    except OSError:
        return None
    finally:
        probe_sock.close()

    last_exc: Exception | None = None
    for _attempt in range(3):
        try:
            with _hub_urlopen(port, "/api/whoami", timeout=2.0) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            if not isinstance(data, dict) or data.get("app") != "orchestrator2":
                return None
            # Reuse is only sound if the hub reads paths the way we write them.
            # A WSL launch reaching the Windows hub over shared loopback would
            # otherwise hand it a POSIX cwd it can only mis-resolve — see
            # _path_namespace().  An older hub predates the key; treat it as
            # matching so a routine same-OS relaunch isn't split onto a second
            # port, and rely on the server-side cwd check in _create_runtime()
            # to reject the cross-namespace case.
            return OTHER_NAMESPACE if _of_another_namespace(port, data) else data
        except HubNotProved as exc:
            # A hub of another path namespace (WSL's) holds another home's
            # token, and is no hub to join, proved or not.
            if exc.claims_hub and _of_another_namespace(port, exc.whoami):
                return OTHER_NAMESPACE
            if exc.claims_hub:
                raise LaunchRefused(_unproved_hub_message(port)) from exc
            last_exc = exc              # a hub's splash, or no hub at all
        except ConnectionNotKept as exc:
            raise LaunchRefused(_not_kept_message(port)) from exc
        except urllib.error.HTTPError as exc:
            if _a_hub_refused(exc):
                raise LaunchRefused(
                    f"The orchestrator2 hub on port {port} proved it is yours, "
                    f"but refused this launch ({exc.code}). Restart that hub, or "
                    "start this launch with --standalone to run a hub of its "
                    "own.") from exc
            last_exc = exc
        except Exception as exc:
            last_exc = exc
    if last_exc is not None:
        log.info("hub probe on port %d gave up after retries: %s", port, last_exc)
    return None


def _of_another_namespace(port: int, whoami: dict) -> bool:
    """Whether the hub on *port*, whose ``/api/whoami`` is *whoami*, reads
    paths in another namespace than this launch (_path_namespace), and so
    cannot be joined; if so the launch says it does not join it (and then,
    its port busy, what it does instead: _port_for_launch).  One that says
    no namespace predates the check, and is taken to match."""
    theirs = whoami.get("namespace")
    ours = _path_namespace()
    if theirs is None or theirs == ours:
        return False
    print(f"A different orchestrator2 ({theirs}) is on port {port}; "
          f"this one is {ours} and can't share its paths, so it does not "
          f"join it.")
    log.info("hub on port %d is namespace %r, we are %r — not joining",
             port, theirs, ours)
    return True


class _HubOfAnotherNamespace:
    """What _probe_hub finds on a port a hub of another path namespace holds
    (_of_another_namespace): no hub this launch can join, however long it
    waits -- so main, having said so once, asks no more.  False, as no hub
    to join is."""

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "OTHER_NAMESPACE"


#: The one such answer.
OTHER_NAMESPACE = _HubOfAnotherNamespace()


def _unproved_hub_message(port: int) -> str:
    """Why a launch stops when what answers on *port* as a hub does proves
    nothing (HubNotProved)."""
    return (f"Something on port {port} answers as an orchestrator2 hub, but it "
            "did not prove it is yours: it holds no copy of your local token "
            f"({local_token_path()}), so this launch sent it nothing -- not "
            "its API key, nor its prompt. It may be your hub started by an "
            "older orchestrator2, or before that file was last replaced: "
            "restart it (Restart server, in its lobby). Or it is another user's "
            "program holding the port, and not your hub at all. To run a hub "
            f"of your own beside it: --standalone --port <another port>.")


def _a_hub_refused(exc: Any) -> bool:
    """Whether the HTTP error *exc* is a hub's refusal of a launch with no
    credential -- the password challenge, or, with no password in force or
    during a lockout, a refusal without one: each says it is a refusal
    (REFUSED_HEADER)."""
    return exc.code in (401, 429) and bool((exc.headers or {}).get(REFUSED_HEADER))


def _hub_on(port: int, dialog: bool) -> "dict | _HubOfAnotherNamespace | None":
    """What _probe_hub finds on *port*: the ``/api/whoami`` of a hub this
    launch may join, or else something false -- OTHER_NAMESPACE for a hub
    it never can.  One that refuses the launch stops it, saying why (in a
    dialog too, with *dialog*), rather than leave it to start a hub of its
    own beside."""
    try:
        return _probe_hub(port)
    except LaunchRefused as exc:
        _stop_launch(str(exc), dialog=dialog)


_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def _same_path(a: str | None, b: str | None) -> bool:
    return bool(a and b) and normalize_path_for_compare(a) == normalize_path_for_compare(b)


def _when(mtime: float, now: float | None = None) -> str:
    """When a session was last active, as a person reads it."""
    t = datetime.datetime.fromtimestamp(mtime)
    today = datetime.datetime.fromtimestamp(time.time() if now is None else now).date()
    if t.date() == today:
        return f"{t:%H:%M} today"
    if (today - t.date()).days == 1:
        return f"yesterday {t:%H:%M}"
    return f"{t:%b} {t.day} {t:%H:%M}"


def _session_line(s: dict[str, Any], account: str, *, title: bool = False) -> str:
    """One session, as a launch error lists it: enough to tell copies apart."""
    line = f"  {s['session_id']}"
    if title and s.get("title"):
        line += f"  '{s['title']}'"
    line += f"  last active {_when(s.get('mtime') or 0)}"
    if s.get("cwd"):
        line += f"  in {s['cwd']}"
    if s.get("config_dir") and not _same_path(s["config_dir"], account):
        line += f"  on account {account_label(s['config_dir'])}"
    return line


def _settle_launch_resume(cfg: Config, *, how: str = "--resume"
                          ) -> tuple[Config, str | None, str | None]:
    """Settle ``--resume <title|id>`` before the launch goes anywhere.

    Returns ``(config, note, error)``.  ``config`` is what to launch with: the
    session's id in place of its title, and the session's own directory and
    account.  ``note`` is a line to print on the way.  ``error`` means the
    launch must not go ahead.

    Reported 2026-09-27: ``py server.py --resume "OS F old 2"``, run from the
    orchestrator2 checkout, printed "Joined running orchestrator2 hub on port
    8420 (session s12)." and nothing else.  The session is in
    ``E:\\visual studio projects\\os``, and a title resolves only in the
    launch's own directory, so the hub opened a session that could never
    connect.  It said so only inside that session, in a tab that was never
    opened.  The same day, three sessions were called "OS F", one of them on
    another account, and nothing said which two ``--resume "OS F"`` meant.
    Now the terminal is told, before the hub is asked for anything:

    * A title that is one session's in the launch directory is that session.
    * Several there: an error naming each, when it was last active, and any
      session of that name elsewhere, which is not one of them.
    * None there: every directory and account on this machine is searched.
      Exactly one session of that name, and the launch follows it to its
      directory and account, and says so.  Several: those on the launch's
      account, then those in its directory, are preferred, each only when
      some are.  Still several: an error listing them.  None: what the
      launch directory does have.

    An id is followed the same way; the terminal picker has always done that
    ("resume is cwd-scoped").  A session is followed whatever ``--cwd`` or
    account the launch was given: the CLI resumes one only in its own
    directory, under its own account, so those could only have refused it.
    Except that the launch stays where a CLI started in its directory would
    find the transcript anyway: one copied there by hand still records the
    directory it came from.

    *how* is the command the messages tell the user to use: ``--resume`` for
    a launch, ``/resume`` in a tab (``_handle_resume``).
    """
    ref = (cfg.resume or "").strip()
    if not ref or ref == _PICKER_SENTINEL:
        return cfg, None, None
    # main() has adopted an inherited CLAUDE_CONFIG_DIR into cfg.config_dir.
    account = str(account_dir(cfg.config_dir))
    everything: list[dict[str, Any]] | None = None

    def _all() -> list[dict[str, Any]]:
        nonlocal everything
        if everything is None:
            everything = sessions_anywhere()
        return everything

    def _follow(s: dict[str, Any]) -> tuple[Config, str | None, str | None]:
        new = dataclasses.replace(cfg, resume=s["session_id"])
        moved = []
        where = s.get("cwd")
        found_here = (project_dir_for_cwd(cfg.cwd, s.get("config_dir"))
                      / f"{s['session_id']}.jsonl").is_file()
        if where and not _same_path(where, cfg.cwd) and not found_here:
            if not Path(where).is_dir():
                return cfg, None, (
                    f"Session {s['session_id']} is in {where}, which does not "
                    f"exist on this machine any more.")
            new = dataclasses.replace(new, cwd=str(Path(where).resolve()))
            moved.append(f"in {where}")
        if not _same_path(s.get("config_dir"), account):
            new = dataclasses.replace(new, config_dir=s["config_dir"])
            moved.append(f"on account {account_label(s['config_dir'])}")
        if not moved:
            return new, None, None
        what = f"'{s['title']}'" if s.get("title") else f"Session {s['session_id']}"
        return new, f"{what} is {' and '.join(moved)}: resuming it there.", None

    # --- An id ---
    project = find_session_dir(ref, account)
    if project is not None:
        return _follow({"session_id": ref, "config_dir": account, "title": None,
                        "cwd": recorded_cwd(project / f"{ref}.jsonl")})
    # Elsewhere only if it is shaped like one: for a title, the whole-machine
    # scan waits until the launch directory has been looked in.
    holders = ([s for s in _all() if s["session_id"] == ref]
               if _UUID_RE.fullmatch(ref) else [])
    if holders:
        return _follow(holders[0])

    # --- A title: in the launch directory first, as the CLI looks ---
    here = sessions_titled(ref, cfg.cwd, account)
    if len(here) == 1:
        return dataclasses.replace(cfg, resume=here[0][0]), None, None
    want = ref.casefold()
    named = [s for s in _all()
             if s["title"] and s["title"].strip().casefold() == want]
    if len(here) > 1:
        ids = {sid for sid, _t in here}
        mine = [s for s in named if s["session_id"] in ids]
        # A session the index had not seen yet: still list it, by id.
        mine += [{"session_id": sid, "mtime": 0, "cwd": cfg.cwd,
                  "config_dir": account}
                 for sid in ids - {s["session_id"] for s in mine}]
        mine.sort(key=lambda s: s.get("mtime") or 0, reverse=True)
        lines = [f"More than one session in {cfg.cwd} is called '{ref}', so "
                 f"none was resumed:"]
        lines += [_session_line(s, account) for s in mine]
        lines.append(f"Resume one by its id ({how} <id>), or rename the "
                     "others first.")
        others = [s for s in named if s["session_id"] not in ids]
        if others:
            lines.append(f"Also called '{ref}', but somewhere else, so not one "
                         f"of those:")
            lines += [_session_line(s, account) for s in others]
        return cfg, None, "\n".join(lines)
    # Several elsewhere: the launch's account, then its directory, picks one
    # if it can.  The account first: a --cwd is often only where a launcher
    # ran, and an account is chosen.
    usable = named
    if len(usable) > 1:
        usable = [s for s in usable
                  if _same_path(s.get("config_dir"), account)] or usable
    if len(usable) > 1:
        usable = [s for s in usable
                  if _same_path(s.get("cwd"), cfg.cwd)] or usable
    if len(usable) == 1:
        return _follow(usable[0])

    # --- Nothing to follow: say what there is ---
    if _UUID_RE.fullmatch(ref):
        return cfg, None, f"There is no session {ref} on this machine."
    lines = [f"No session in {cfg.cwd} is called '{ref}'."]
    if usable:
        # Several, and the launch's account and directory do not settle
        # which.  An id is followed to its own directory and account
        # (_follow).
        lines.append(f"Sessions called '{ref}':")
        lines += [_session_line(s, account) for s in usable]
        if len(usable) < len(named):
            lines.append(f"(and {len(named) - len(usable)} more on other "
                         "accounts or in other directories)")
        lines.append(f"Resume one by its id ({how} <id>).")
        return cfg, None, "\n".join(lines)
    similar = [s for s in _all() if s["title"] and want in s["title"].casefold()]
    if similar:
        lines.append("Sessions with a title like it:")
        lines += [_session_line(s, account, title=True) for s in similar[:8]]
    else:
        here_all = resumable_sessions(cfg.cwd, account)
        if here_all:
            lines.append("Sessions here: " + ", ".join(
                f"'{t}' ({sid[:8]})" if t else sid[:8] for sid, t in here_all) + ".")
        else:
            lines.append("There are no sessions in that directory.")
    return cfg, None, "\n".join(lines)


def _hub_launch_kwargs(cfg: Config, config_dir: str | None) -> dict[str, Any]:
    """Everything a launch that joins a running hub hands over.

    One place, because the two call sites that join a hub each listed the
    flags by hand -- and ``--cli-path`` was missing from both, silently: a
    joining launch never builds a ``Config`` of its own, so a flag left out of
    here is simply dropped.
    """
    return {
        "cwd": cfg.cwd,
        "resume": cfg.resume,
        "no_continue": cfg.no_continue,
        "model": cfg.model,
        "effort": cfg.effort,
        "thinking": "off" if cfg.no_thinking else None,
        "config_dir": config_dir,
        # Given, it is the session's own set; filled in from the default, it
        # would undo the session's own /bell.
        "bell_on": cfg.bell_on if cfg.bell_on_given else None,
        "cli_path": cfg.cli_path,
        "agent_name": cfg.agent_name,
        "agent_labels": dict(cfg.agent_labels or {}),
        "initial_prompt": cfg.initial_prompt,
        "resume_interrupted_turn": cfg.resume_interrupted_turn,
        "resume_after_limit": (cfg.resume_after_limit
                               if cfg.resume_after_limit_given else None),
        "session_options": {name: getattr(cfg, name)
                            for name in cfg.session_options_given},
        "api_key": cfg.api_key,
        # What the launch was given, and only that: a value filled in from a
        # default is not this session's to impose.
        "compact_at": cfg.compact_at if cfg.compact_at_given else None,
        "auto_compact": cfg.auto_compact if cfg.auto_compact_given else None,
        "confirm_close": cfg.confirm_close,
    }


def _detach_child_argv(argv: list[str], cfg: Config, actual_port: int) -> list[str]:
    """The command line for the headless child a ``--detach`` launch hands off to.

    The same launch, finished in another process -- so it gets what *this*
    one resolved (port, cwd, the picked session, the agent name) rather than
    what was typed.
    """
    # Rebuild argv: drop --detach, --open, override --port with actual.
    # --open is stripped because the PARENT opens the browser (the child
    # runs with CREATE_NO_WINDOW and webbrowser.open() doesn't reliably
    # work from a hidden-console process on Windows).  The external password
    # goes in its environment instead (_detach_child_env).
    argv = _without_password_flags(argv)
    child_argv = [sys.executable, argv[0]]
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in ("--detach", "--open", "--auto-shutdown"):
            i += 1
            continue
        if a == "--port":
            i += 2  # skip --port and its value
            continue
        if a.startswith("--port="):
            i += 1
            continue
        # --copy / --resume were consumed by the launch picker above; the
        # resolved session id is re-added from cfg.resume below so the
        # headless child doesn't try to open a picker it has no terminal
        # for.
        if a == "--copy":
            i += 1
            continue
        if a == "--resume":
            i += 1
            if i < len(argv) and not argv[i].startswith("-"):
                i += 1  # also skip its optional value
            continue
        if a.startswith("--resume="):
            i += 1
            continue
        # --cwd may have been overridden by the picker (adopting the picked
        # session's project dir); strip any inherited --cwd and re-add the
        # resolved cfg.cwd below.
        if a == "--cwd":
            i += 2
            continue
        if a.startswith("--cwd="):
            i += 1
            continue
        # Re-added below from what this launch resolved.
        if a in ("--agent-name", "--config-dir"):
            i += 2
            continue
        if a.startswith(("--agent-name=", "--config-dir=")):
            i += 1
            continue
        child_argv.append(a)
        i += 1
    # Auto-shutdown as this launch resolved it: on for --detach, unless the
    # user's --no-auto-shutdown, which stays on the line above, said
    # otherwise -- so the child's line does not say both.
    child_argv.extend(["--port", str(actual_port)]
                      + (["--auto-shutdown"] if cfg.auto_shutdown else [])
                      + ["--skip-auto-login", "--cwd", cfg.cwd])
    # Re-add the (possibly picker-resolved) resume target for the child.
    if cfg.resume == _PICKER_SENTINEL:
        # Bare: the child is still to choose.  Its picker is the browser's
        # when this launch's terminal one could not run (main).
        child_argv.append("--resume")
        if cfg.browser_picker:
            child_argv.append("--browser-picker")
    elif cfg.resume:
        child_argv.extend(["--resume", cfg.resume])
    # The name this launch resolved, which is not always on the command line:
    # one taken from ORCH2_AGENT_NAME was consumed by parse_args, and the
    # child inherits the environment as it is now.
    if cfg.agent_name:
        child_argv.extend(["--agent-name", cfg.agent_name])
    # And the account: --resume may have followed the session to another one.
    if cfg.config_dir:
        child_argv.extend(["--config-dir", cfg.config_dir])
    return child_argv


def _announce_joined(port: int, rid: str, open_browser: bool, hub: dict) -> None:
    """Say where the joined session *rid* is, and open it if asked to: at
    the host the hub said a browser is to open it at (*hub*, its
    ``/api/whoami``; _browser_host_in), as ``localhost`` may be another
    program's on ``[::1]``.

    The address is printed either way.  Without --open, "(session s12)" was
    all a launch said, and nothing on screen led to the session -- reported
    2026-09-27 as "nothing ever loaded in a new tab".
    """
    url = f"http://{_browser_host_in(hub.get('browser_host'))}:{port}/?rid={rid}"
    print(f"Joined running orchestrator2 hub on port {port}: session {rid} at {url}")
    if open_browser:
        _open_in_browser(f"{url}&t={int(time.time())}")
    else:
        print("(Not opened in a tab; --open does that.)")


def _go_to_holder(holder: dict, cfg: Config, join_account: str) -> NoReturn:
    """Send a launch whose session another process holds (LaunchElsewhere)
    to it: the hub that holds it is joined, as a launch joins the hub on its
    port (_join_hub), so that what the launch carries -- its prompt, model,
    name -- reaches the session there and the tab opens where that hub's
    are; one it cannot join is named, with its address for opening the
    session (``/?open=``, as the lobby's ``session_elsewhere`` offers).
    Held by what is no hub (a ``claude --resume`` in a terminal): say which
    process, and stop.  *cfg*: the launch's; *join_account*: the account it
    sends."""
    from urllib.parse import quote
    since = f", running since {holder['started']}" if holder.get("started") else ""
    port = holder.get("port")
    if not port:
        _stop_launch(
            f"This launch's session is already open in another process (pid "
            f"{holder.get('holder_pid', '?')}{since}), which is no orchestrator2 "
            f"hub this launch can send you to. Close it, then launch again.",
            dialog=cfg.open_browser)
    hub = None
    if port != cfg.port:
        try:
            hub = _probe_hub(port)
        except LaunchRefused:
            hub = None
        if hub:
            # Exits once that hub has opened -- reused -- the session.
            _join_hub(dataclasses.replace(cfg, port=port), join_account, hub)
    host = _browser_host_in(hub.get("browser_host") if isinstance(hub, dict) else None)
    url = (f"http://{host}:{port}/?open={quote(str(holder.get('session_id') or ''))}"
           + (f"&cwd={quote(holder['cwd'])}" if holder.get("cwd") else "")
           + (f"&account={quote(holder['account'])}" if holder.get("account") else ""))
    print(f"This launch's session is already open in the orchestrator2 hub on "
          f"port {port}{since}, which this launch could not join; it is there: {url}")
    if cfg.open_browser:
        _open_in_browser(url)
    else:
        print("(Not opened in a tab; --open does that.)")
    sys.exit(0)


def _launch_into_hub(
    port: int, *, cwd: str, resume: str | None, no_continue: bool,
    model: str | None = None, effort: str | None = None,
    thinking: str | None = None,
    config_dir: str | None = None, bell_on: str | None = None,
    cli_path: str | None = None, agent_name: str | None = None,
    agent_labels: dict[str, str] | None = None,
    initial_prompt: str | None = None,
    resume_interrupted_turn: bool = False,
    resume_after_limit: bool | None = None,
    session_options: dict[str, bool] | None = None,
    api_key: str | None = None,
    compact_at: int | None = None,
    auto_compact: bool | None = None,
    confirm_close: bool = False,
) -> str | None:
    """Ask a running hub to open a session; return its ``rid``.

    None when the hub answered that it could not open it, saying why --
    an HTTP error of its own among those answers; ``JoinUnanswered`` when no
    hub answered, the session never sent or the connection dropped;
    ``LaunchRefused`` when the hub declined it on purpose, what answers as
    a hub did not prove it is this user's (_hub_urlopen), or the hub was
    sent the session and did not answer in time (AnswerOverdue), and the
    launch must stop; ``LaunchElsewhere`` when another process holds the
    session, for the launch to go there (_go_to_holder).  What the hub notes
    of the launch (a new session, as the one it would have continued is
    held) is printed.

    ``bell_on`` is forwarded for the same reason ``model``/``effort`` are: a
    launch that finds a hub already running never builds its own ``Config``,
    so any flag *not* in this payload is silently dropped and the session
    inherits whatever the hub process was started with.  That makes
    ``--bell`` a lie whenever the hub predates it.

    ``cli_path`` likewise: the hub's endpoint accepted it from the day
    ``--cli-path`` existed, but nothing sent it, so ``--cli-path`` on a launch
    that joined a running hub was dropped and the session ran the hub's CLI --
    the one that refuses the model the flag was passed to reach.  And
    ``agent_name`` / ``agent_labels``, which were dropped the same way.

    ``initial_prompt`` too, until 2026-09-27.  A launch that joined a hub lost
    its --initial-prompt, and its session was sent the prompt of whichever
    launch had started the hub instead, because sessions inherited that.
    And ``resume_interrupted_turn``: whether the session this launch opens
    finishes a turn that was cut off.  And ``api_key``, the launch's
    ``ANTHROPIC_API_KEY``, for that session alone; it goes only to the hub on
    this machine, over loopback, once it has proved it is this user's.  And
    ``compact_at`` and ``auto_compact``,
    the launch's ``--compact-at`` and ``--auto-compact``/``--no-compact``, so
    that one session can compact earlier than the rest (None: not given).
    And ``resume_after_limit``, the launch's ``--resume-after-limit`` (True)
    or ``--no-resume-after-limit`` (False), or None for neither, which leaves
    the hub's; True also turns it on for a session the hub already has open.
    And ``session_options``, the session options
    (``config.SESSION_OPTIONS``) the launch was given, on or off, by name,
    for the session it opens, open already or not.
    And ``confirm_close``, which a launch can only turn on, for the whole hub
    (_turn_on_confirm_close).  And ``thinking``, ``"off"`` for the launch's
    ``--no-thinking``, which was dropped the same way until 2026-12-16; like
    the model and effort, it is the session's own.
    """
    payload = json.dumps({
        "cwd": cwd,
        "resume": resume,
        "no_continue": no_continue,
        "model": model,
        "effort": effort,
        "thinking": thinking,
        "config_dir": config_dir,
        "bell_on": bell_on,
        "cli_path": cli_path,
        "agent_name": agent_name,
        "agent_labels": agent_labels or {},
        "initial_prompt": initial_prompt,
        "resume_interrupted_turn": bool(resume_interrupted_turn),
        "resume_after_limit": resume_after_limit,
        "session_options": session_options or {},
        "api_key": api_key,
        "compact_at": compact_at,
        "auto_compact": auto_compact,
        "confirm_close": bool(confirm_close),
    }).encode("utf-8")
    import urllib.error
    try:
        with _hub_urlopen(port, "/api/session/launch", data=payload,
                          timeout=_JOIN_ANSWER_S,
                          headers={"Content-Type": "application/json"}) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except HubNotProved as exc:
        # The port changed hands since the probe proved it.  As there: one
        # that answers as a hub would leave a server of this launch's own
        # beside a hub it could not join.
        if exc.claims_hub:
            raise LaunchRefused(_unproved_hub_message(port)) from exc
        log.warning("hub session launch failed: %s", exc)
        raise JoinUnanswered(str(exc)) from exc
    except ConnectionNotKept as exc:
        raise LaunchRefused(_not_kept_message(port)) from exc
    except AnswerOverdue as exc:
        # The hub has the request and may open the session yet -- a new one,
        # its prompt sent, for a --no-continue launch -- so it is neither
        # asked again nor started beside.
        raise LaunchRefused(_overdue_message(port)) from exc
    except (urllib.error.HTTPError, ValueError) as exc:
        # The hub answered -- an error of its own, or what is no answer of a
        # hub's -- as one that could not open the session does: said, and
        # not asked again.
        log.warning("hub session launch failed: %s", exc)
        print(f"Hub could not open the session: {exc}")
        return None
    except Exception as exc:
        log.warning("hub session launch failed: %s", exc)
        raise JoinUnanswered(str(exc)) from exc
    if isinstance(data, dict) and not data.get("ok") and data.get("refused"):
        raise LaunchRefused(str(data.get("error") or "The hub refused the launch."))
    if isinstance(data, dict) and not data.get("ok") \
            and isinstance(data.get("elsewhere"), dict):
        raise LaunchElsewhere(data["elsewhere"])
    if not isinstance(data, dict) or not data.get("ok"):
        log.warning("hub session launch rejected: %s", data)
        # The caller only prints a generic "couldn't open the session", which
        # hides the one sentence that explains why — e.g. that the hub can't
        # see this directory at all.
        reason = (data or {}).get("error") if isinstance(data, dict) else None
        if reason:
            print(f"Hub refused the session: {reason}")
        return None
    rid = data.get("rid")
    if isinstance(data.get("note"), str):
        print(data["note"])
    _file_log(logging.INFO, "launch: joined the hub on port %d, which %s %s "
              "(cwd=%s resume=%s name=%s)", port,
              "already had it open as" if data.get("reused") else "opened it as",
              rid, cwd, resume, agent_name)
    return rid


#: Seconds a launch that finds its port held waits for a hub of the user's
#: to answer there, and joins it (main): one still in its startup splash
#: cannot be joined yet.
_JOIN_WAIT = 30.0
#: Seconds a launch waits for the hub's answer to its session
#: (_launch_into_hub), its whole start: what the hub does before it answers.
_JOIN_ANSWER_S = 60.0


def _overdue_message(port: int) -> str:
    """What a launch says when the hub on *port* was sent its session and
    did not answer in time (AnswerOverdue)."""
    return (f"The orchestrator2 hub on port {port} was asked to open this launch's "
            f"session and did not answer within {_JOIN_ANSWER_S:.0f} seconds, so the "
            "launch stops: the hub may open it yet, and asking again, or starting a "
            "server beside it, could open it twice -- and send its --initial-prompt "
            f"twice. Look for it in the hub's lobby (http://localhost:{port}) before "
            "launching again.")
#: Seconds a ``--detach`` launch waits for its headless child to start
#: serving the port it handed it.
_DETACH_START_WAIT = 20.0


class PortUnavailable(OSError):
    """The port asked of _bind_port could not be bound: another program
    holds it, or the system refused it (*reason*, what bind raised).
    *port*: the port asked."""

    def __init__(self, port: int, reason: OSError) -> None:
        super().__init__(reason.errno, f"port {port} could not be bound: {reason}")
        self.port = port
        self.reason = reason


def _tries(wait_secs: float, pause: float = 0.0) -> Iterator[float]:
    """The tries of a wait of up to *wait_secs* seconds for something to
    come -- a port let go, a process gone, an answer -- for a loop to make,
    one for each value: the seconds left as the try begins, then 0.0 for
    the last, after which there are no more.  The last is one begun once
    the wait is over: whoever waits may be held up past it, its thread or
    its loop late on a busy machine, having last tried in time, and what it
    waits for may have come meanwhile, which a wait read off the clock
    after a try would never see.  With no wait, one try.  *pause*: the
    seconds slept between tries, in the thread that loops, and never after
    the last; a coroutine pauses on its event loop itself (``if left:``)."""
    deadline = time.monotonic() + max(0.0, wait_secs)
    while True:
        left = deadline - time.monotonic()
        yield max(left, 0.0)
        if left <= 0:
            return
        if pause:
            time.sleep(pause)


def _bind_port(host: str, port: int, wait_secs: float = 0.0) -> tuple[_socket.socket, int]:
    """Bind *port* on *host* -- that port and no other, or with 0 one the
    system picks: ``(the listening socket, the port it is on)``.  Raises
    PortUnavailable when the port cannot be had, and each caller says what
    then: a launch joins the hub there, refuses to start, or moves to a port
    the system picks (_port_for_launch); a restart's replacement or a
    ``--detach`` launch's child stops (main), as the port is the one it was
    started for.

    On Windows, ``SO_REUSEADDR`` silently allows multiple processes to
    bind the same port — the OS then routes connections unpredictably.
    We use ``SO_EXCLUSIVEADDRUSE`` instead so the bind properly fails
    when the port is already occupied, and so that no program can bind
    ``127.0.0.1:<port>`` beside the hub's ``0.0.0.0:<port>`` once it has it,
    which Windows otherwise allows: another user's would then take the
    hub's own launches (tests/test_proxy_trust.py).  On other platforms, the
    standard ``SO_REUSEADDR`` is used to allow reusing TIME_WAIT addresses.
    Linux lets no other user bind beside a listening wildcard socket; where
    a system does (BSD's ``SO_REUSEADDR``), a launch still sends nothing to
    a listener that cannot prove it is the user's hub (_hub_urlopen).

    With *wait_secs*, tries again that long while the port is held: a hub
    letting it go (a restart's replacement binding it again), the last try
    one begun after them (_tries).

    The socket listens at once: Linux lets a second ``SO_REUSEADDR`` socket
    bind beside one that does not listen yet, whatever its user, and only a
    listening one keeps it out.  What arrives before the hub serves waits in
    the backlog.
    """
    for left in _tries(wait_secs, pause=0.2):
        sock = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        if sys.platform == "win32":
            sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
        else:
            sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            # Here too: Linux lets two such sockets bind before either
            # listens, and the second's listen is the one refused.
            sock.listen(128)
        except OSError as exc:
            sock.close()
            if not left:
                raise PortUnavailable(port, exc) from exc
            continue
        actual = sock.getsockname()[1]
        sock.set_inheritable(True)
        return sock, actual


def _port_holder(port: int) -> str | None:
    """What holds this machine's TCP *port*, as the user can act on it:
    each process listening there by name and pid ("node.exe (pid 1234)"),
    or by pid alone when its name is not this user's to read; "another
    user's program" where the system names no process (Linux names only
    this user's, and macOS none without root); "a program the system
    would not name" where it may not be asked (macOS).  None where no
    program could be found listening there: the system refused the port
    for a reason of its own (a privileged port, one Windows reserved)."""
    try:
        import psutil
        conns = psutil.net_connections(kind="tcp")
    except Exception:               # psutil not let look (macOS), or missing
        return "a program the system would not name"
    pids: list[int] = []
    unnamed = False
    for conn in conns:
        if conn.status != psutil.CONN_LISTEN or not conn.laddr or conn.laddr.port != port:
            continue
        if conn.pid is None:
            unnamed = True
        elif conn.pid not in pids:
            pids.append(conn.pid)
    names = []
    for pid in pids:
        try:
            names.append(f"{psutil.Process(pid).name()} (pid {pid})")
        except psutil.Error:
            names.append(f"process {pid}")
    if unnamed:
        names.append("another user's program")
    return ", ".join(names) or None


def _how_busy(holder: str | None) -> str:
    """What follows "Port N is" of a port found busy: held by *holder*
    (_port_holder's), or, for None, that no program could be found
    listening on it."""
    return (f"busy, held by {holder}" if holder is not None
            else "busy, but no program could be found listening on it")


def _launch_keeps_its_port(cfg: Config) -> str | None:
    """Why a launch whose port is busy, with no hub of the user's there to
    join, must not start on another port (_port_for_launch), or None when it
    may.  Whoever reaches the hub by its port from elsewhere -- from outside,
    through a router's port forward and a firewall's exception, or over a
    tailnet -- could neither see a hub on another port nor get through to
    it; and a port given with ``--port`` is where the hub was asked to be.
    A plain launch on this machine opens the browser wherever it serves."""
    if cfg.external_access:
        return ("external access is on, and whoever reaches this hub from outside "
                "-- through a router's port forward and the firewall's exception -- "
                f"comes to port {cfg.port}, and could neither see nor reach a hub "
                "on another")
    if cfg.trust_tailscale:
        return (f"--trust-tailscale is on, and the tailnet's devices come to port "
                f"{cfg.port}, and would not find a hub on another")
    if cfg.port_given:
        return (f"port {cfg.port} was given with --port, and a hub on another is not "
                "where it was asked to be")
    return None


def _join_hub(cfg: Config, join_account: str, hub: dict) -> bool:
    """Open the session this launch is for in *hub*, the user's hub on its
    port (_hub_on's), and exit, as a launch that joins one does.  Returns
    whether the hub answered: True when it could not open the session,
    which it has said why, and is asked no more; False when no answer came
    (JoinUnanswered), for the launch to wait for it as for a hub starting.
    *join_account*: the account the launch sends.  A hub that refuses the
    launch stops it (_stop_launch)."""
    try:
        rid = _launch_into_hub(cfg.port, **_hub_launch_kwargs(cfg, join_account))
    except LaunchRefused as exc:
        _stop_launch(str(exc), dialog=cfg.open_browser)
    except LaunchElsewhere as exc:
        _go_to_holder(exc.holder, cfg, join_account)
    except JoinUnanswered:
        return False
    if rid:
        _announce_joined(cfg.port, rid, cfg.open_browser, hub)
        sys.exit(0)
    return True


def _look_and_join(cfg: Config, join_account: str) -> Any:
    """Look for a hub on *cfg*'s port (_hub_on) and join it if it is the
    user's -- exiting, once it has opened the session (_join_hub).  What is
    left for _port_for_launch: the hub, when it answered that it could not
    open the session; None when it never answered, to be waited for as a
    hub starting is; else what the look found, something false -- nothing
    there, or a hub this launch can never join (OTHER_NAMESPACE)."""
    hub = _hub_on(cfg.port, cfg.open_browser)
    if not hub:
        return hub
    if not _join_hub(cfg, join_account, hub):
        return None
    _file_log(logging.WARNING, "launch: the hub on port %d could not open the session",
              cfg.port)
    return hub


def _join_moved_hub(cfg: Config, join_account: str, port: int) -> bool:
    """Join the hub a plain launch started on *port* when *cfg*'s was held
    (_port_for_launch recorded it: session.save_moved_hub), if it answers
    there as the user's hub -- waited for while it may be starting, up to
    _JOIN_WAIT, as one on the port itself is -- exiting once it has opened
    the session (_join_hub).  True if it answered that it could not, so
    that the record of it stays; False when no hub of the user's answers
    there -- nothing listens, or what does never proves itself the user's,
    or is no hub by the wait's end -- and the record is forgotten."""
    for left in _tries(_JOIN_WAIT):
        try:
            there = _probe_hub(port)
        except LaunchRefused:
            there = False               # never a hub of the user's
        if there:
            _file_log(logging.WARNING, "launch: port %d has no hub of the user's; "
                      "joining the one that moved to port %d", cfg.port, port)
            if _join_hub(dataclasses.replace(cfg, port=port), join_account, there):
                return True
        elif there is not None or _port_holder(port) is None:
            break
        if not left:
            break
        time.sleep(0.5)
    _file_log(logging.INFO, "launch: no hub of the user's answers on port %d, where "
              "the hub for port %d moved -- forgotten", port, cfg.port)
    forget_moved_hub(cfg.port, port)
    return False


def _port_for_launch(cfg: Config, hub: Any, join_account: str
                     ) -> tuple[_socket.socket, Config]:
    """The listening socket a launch that starts a hub serves when its
    first bind found the port held (main) -- not a restart's replacement
    nor a ``--detach`` launch's child, which serve the port they were
    started for -- and its Config, on the port that is.  *hub*: what the
    look after that bind found on the port (_hub_on) -- a hub of the user's
    there only if it answered that it could not open the session, as main
    exits once one has opened it; *join_account*: the account a launch that
    joins a hub sends.  Never ``--port 0``, the system's pick, which is not
    held.

    The port is held by something: a hub of the user's still in its startup
    splash, which that look could not join yet, or one whose answer to the
    join never came, is waited for, up to _JOIN_WAIT, and joined -- the
    launch exits then -- and a holder that lets the port go meanwhile (a hub
    still exiting) leaves it to this launch, which binds it again before
    each look, so that a port let go is taken with no look at it (one
    Windows takes a second over: _probe_hub).  A hub of the user's that
    answers and cannot open the session is asked no more: it has said why
    (_join_hub).  Otherwise a launch that must keep its port
    (_launch_keeps_its_port) refuses to start, naming what holds it
    (_port_holder), and any other starts on a port the system picks, saying
    so (README).  ``--standalone`` and the browser picker join no
    hub."""
    looked = not cfg.standalone and cfg.resume != _PICKER_SENTINEL
    # The hub an earlier launch started elsewhere, the port being held then
    # too, if one did: looked for first -- the port's holder is what made
    # it move -- by a launch that may serve elsewhere itself
    # (_launch_keeps_its_port) and found no hub of the user's on the port.
    moved = (load_moved_hub(cfg.port)
             if looked and not hub and not _launch_keeps_its_port(cfg) else None)
    moved_live = moved is not None and _join_moved_hub(cfg, join_account, moved)
    # Waited out only while nothing has answered: neither a hub of the
    # user's that could not open the session, nor one of another path
    # namespace, which comes to no hub to join however long it is waited
    # on, and has been said.  The last bind is one begun after the wait
    # (_tries), with no look after it.
    for left in _tries(_JOIN_WAIT if looked and hub is None else 0.0):
        with contextlib.suppress(PortUnavailable):
            sock, _bound = _bind_port("0.0.0.0", cfg.port)
            return sock, cfg
        if not left:
            break
        hub = _hub_on(cfg.port, cfg.open_browser)
        if hub:
            if _join_hub(cfg, join_account, hub):
                break
            hub = None                  # no answer: not one that could not open it
        elif hub is OTHER_NAMESPACE:
            break
        time.sleep(0.5)
    holder = _port_holder(cfg.port)
    busy = _how_busy(holder)
    if holder is None:
        then = "Give another port with --port"
    elif hub:
        # A hub of the user's that could not open the session, and said why:
        # freeing its port would be stopping it, every session in it.
        busy += ", your hub there, which could not open the session"
        then = "Launch again once it can, or give another port with --port"
    else:
        busy += ", and no hub of yours there could be joined" if looked else ""
        then = "Free the port and launch again, or give another with --port"
    why = _launch_keeps_its_port(cfg)
    if why:
        _stop_launch(f"Port {cfg.port} is {busy}, so orchestrator2 does not start: "
                     f"{why}. {then}"
                     + (" (and move the port forward and the firewall's exception to "
                        "it)" if cfg.external_access else "") + ".",
                     dialog=cfg.open_browser, code=1)
    sock, actual = _bind_port("0.0.0.0", 0)
    print(f"Port {cfg.port} is {busy}, so orchestrator2 starts on port {actual} instead.")
    _file_log(logging.WARNING, "launch: port %d is %s, so the hub serves on port %d "
              "instead", cfg.port, busy, actual)
    # Where a later launch for that port looks, as it finds it held too
    # (_join_moved_hub): otherwise it would start yet another hub.  Not over
    # a record of a hub of the user's that answered there (it could not
    # open this session): that one stays the one to find.
    if not moved_live:
        try:
            save_moved_hub(cfg.port, actual)
        except OSError as exc:
            _file_log(logging.WARNING, "launch: could not record port %d as where "
                      "the hub for port %d serves: %s", actual, cfg.port, exc)
    return sock, dataclasses.replace(cfg, port=actual)


# Lightweight "starting…" page served by the stdlib pre-server (below) while
# fastapi/uvicorn load.  Its JS polls /api/ready and redirects to the real app
# the moment uvicorn takes over the socket.
_SPLASH_HTML = ("""<!doctype html>
<html><head><meta charset="utf-8"><title>orchestrator2 - starting\u2026</title>
<style>
  html,body{height:100%;margin:0}
  body{background:#0a0a14;color:#cdd6f4;font-family:system-ui,'Segoe UI',sans-serif;
       display:flex;align-items:center;justify-content:center;flex-direction:column;gap:22px}
  .spin{width:46px;height:46px;border-radius:50%;border:4px solid #23233a;
        border-top-color:#7aa2f7;animation:r .8s linear infinite}
  @keyframes r{to{transform:rotate(360deg)}}
  .t{font-size:15px;letter-spacing:.3px;color:#9aa2c0}
  .b{font-size:12px;color:#565b7a}
</style></head>
<body>
  <div class="spin"></div>
  <div class="t">starting orchestrator2\u2026</div>
  <div class="b" id="b">warming up the server</div>
<script>
  let n=0;
  async function poll(){
    n++;
    if(n===12){document.getElementById('b').textContent='still starting - hang tight';}
    try{
      const r=await fetch('/api/ready',{cache:'no-store'});
      if(r.ok){location.replace('/'+location.search);return;}
    }catch(e){}
    setTimeout(poll,400);
  }
  poll();
</script>
</body></html>""").encode("utf-8")


#: Seconds the startup splash gives a connection to send its request's head,
#: again to take the answer, and again, once it has, to close
#: (_answer_as_splash): a client on a machine busy with other work can be
#: held up seconds between connecting and sending, and one that never sends
#: (a browser's speculative preconnect) is let go after them.
_SPLASH_WAIT = 30.0
#: Connections the splash serves at once, each on a thread of its own; the
#: rest wait in the backlog (_serve_splash_until).
_SPLASH_CONNECTIONS = 32
#: Bytes of a request's head the splash reads, at most: more than any
#: client sends, a browser's cookies for localhost with them.  A longer one
#: is answered from what was read.
_SPLASH_HEAD_MAX = 65536


def _serve_splash_until(sock: _socket.socket, stop_event: "_threading.Event",
                        ready_event: "_threading.Event",
                        more: tuple[_socket.socket, ...] = ()) -> None:
    """Serve the startup splash on *sock*, and on the sockets *more* (the
    hub's ``[::1]`` one: _bind_loopback_v6), until *stop_event* is set.

    Runs in a thread on the already-bound socket so the browser tab can open in
    ~0.3s while the heavy fastapi/uvicorn stack imports on the main thread.
    Answers every path with the splash HTML except ``/api/*`` (503) — the
    real app answers 200 at ``/api/ready`` once uvicorn is up, which is the
    splash's cue to redirect.  The socket is left *listening* the whole time
    and handed to uvicorn afterwards, so connections that arrive during the
    brief handoff sit in the kernel backlog and get served by uvicorn (never
    refused).

    Each connection it accepts is served on a thread of its own
    (_answer_as_splash), up to _SPLASH_CONNECTIONS at once, the rest left in
    the backlog: one slow to send its request, or that sends none, holds up
    no other, nor the hand-over.  Where no thread can be had (none left, or
    the interpreter exiting) a connection is served on this one, rather than
    dropped.  Once *stop_event* is set it stops accepting within a poll
    (0.25 s), its threads all busy or not; a connection it accepted is still
    its own to answer, within its own wait, and what it asks then is sent
    back to ask again, which uvicorn answers (_answer_as_splash).
    """
    import select
    listening = [sock, *more]
    for s in listening:
        s.listen(128)
    ready_event.set()  # socket is now listening; safe to open the browser

    def serve(conn: _socket.socket, peer: Any) -> None:
        try:
            _answer_as_splash(conn, peer, stop_event)
        finally:
            with contextlib.suppress(OSError):
                conn.close()

    serving: list[_threading.Thread] = []
    while not stop_event.is_set():
        serving = [t for t in serving if t.is_alive()]
        if len(serving) >= _SPLASH_CONNECTIONS:
            serving[0].join(0.25)   # the next connection waits in the backlog
            continue
        try:
            readable = select.select(listening, [], [], 0.25)[0]
        except OSError:
            readable = []
        for s in readable:
            try:
                conn, peer = s.accept()
            except OSError:
                continue  # gone between select and accept, or transient
            thread = _threading.Thread(target=serve, args=(conn, peer),
                                       name="splash-connection", daemon=True)
            try:
                thread.start()
            except RuntimeError:    # no thread to be had
                serve(conn, peer)
            else:
                serving.append(thread)
            break


def _splash_reads(conn: _socket.socket) -> Iterator[bytes]:
    """What the client on *conn* sends, a chunk at a time, until it closes
    the connection, the connection fails, or _SPLASH_WAIT seconds are over
    -- over only once a read begun after them has found nothing (_tries):
    the splash's thread may be held up past them on a busy machine, while
    what it waits for came."""
    for left in _tries(_SPLASH_WAIT):
        try:
            conn.settimeout(left)       # 0.0, the last: a look that waits for nothing
            chunk = conn.recv(65536)
        except (TimeoutError, BlockingIOError):
            continue
        except OSError:
            return
        if not chunk:
            return
        yield chunk


def _answer_as_splash(conn: _socket.socket, peer: Any,
                      stopped: "_threading.Event") -> None:
    """Answer one connection the splash (_serve_splash_until) accepted, from
    *peer*, once it has sent its request's head: the splash page, or for
    ``/api/*`` a 503 JSON.  Then read on until the client closes, what it
    sends after the head (a body) thrown away: closed with that unread, the
    connection would be reset, and a reset throws away the answer the client
    has not read yet.  Each wait _SPLASH_WAIT seconds (_splash_reads): a
    connection that sends no whole head within it is closed unanswered.

    *stopped*: the splash's stop event, set as it hands its sockets to
    uvicorn.  A request read after that is answered with a 307 to its own
    path, which the client asks again on a connection of its own, and
    uvicorn answers: a browser's spare connection, opened ahead and idle
    until then, would otherwise carry the real app's script or API call to
    the splash, and be given its page or its 503.  Closed instead, it would
    reset a request on its way."""
    data = b""
    for chunk in _splash_reads(conn):
        data += chunk
        if b"\r\n\r\n" in data or len(data) >= _SPLASH_HEAD_MAX:
            break
    else:
        return          # closed, failed, or no whole head in time: unanswered
    head = data.split(b"\r\n\r\n", 1)[0].split(b"\r\n")
    parts = head[0].decode("latin-1", "replace").split(" ")
    path = parts[1] if len(parts) >= 2 else "/"
    if stopped.is_set():
        # One leading slash: "//host/..." would be a URL of that host.
        resp = (b"HTTP/1.1 307 Temporary Redirect\r\nLocation: /"
                + path.lstrip("/").encode("latin-1") +
                b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    elif path.startswith("/api/"):
        # The real HTTP API isn't up yet.  Answer every /api/* path
        # (not just /api/ready) with a clean 503 JSON so a *concurrent*
        # launcher probing /api/whoami or POSTing /api/session/launch
        # during this splash window sees "not ready" and retries,
        # instead of parsing the splash HTML as JSON, concluding "no
        # hub here", and spinning up a second independent server.
        body = b'{"ready": false}'
        resp = (b"HTTP/1.1 503 Service Unavailable\r\n"
                b"Content-Type: application/json\r\n"
                + _splash_proof(head[1:], conn, peer) +
                b"Content-Length: " + str(len(body)).encode() +
                b"\r\nConnection: close\r\n\r\n" + body)
    else:
        body = _SPLASH_HTML
        resp = (b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/html; charset=utf-8\r\n"
                b"Content-Length: " + str(len(body)).encode() +
                b"\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n" +
                body)
    with contextlib.suppress(OSError):
        conn.settimeout(_SPLASH_WAIT)   # not the last read's, which may be none
        conn.sendall(resp)
        conn.shutdown(_socket.SHUT_WR)
        for _ in _splash_reads(conn):
            pass


def _splash_proof(lines: list[bytes], conn: Any, peer: Any) -> bytes:
    """The header lines, CRLF-ended, with which the splash answers its
    ``--detach`` launch's challenge among the request's header *lines*, as
    the hub's middleware does (_proofs_for): proof that this process is
    that launch's child, for the address *conn* reached, and where to open
    it (_launch_headers).  Nothing for a request from elsewhere than this
    machine (*peer*), nor one with no challenge of a launch's form."""
    if not (peer and _ip_in(str(peer[0]), _LOOPBACK_NETS)):
        return b""
    for line in lines:
        name, _, value = line.partition(b":")
        if name.strip().lower() == _LOCAL_CHALLENGE_KEY:
            with contextlib.suppress(OSError):
                headers = _launch_headers(value.strip(), *conn.getsockname()[:2])
                return b"".join(h + b": " + v + b"\r\n" for h, v in headers)
            return b""
    return b""


def _detached_child_serving(port: int, key: bytes) -> str | None:
    """Where the ``--detach`` launch holding *key* is to open the browser at
    its headless child, once that serves this machine's *port* -- its
    startup splash or the hub: the host the child says (_launch_headers,
    _browser_host_in), when what answers at ``127.0.0.1`` there proves it
    holds the launch's own *key*, handed to the child in its environment
    (_launch_proof), whatever it answers -- a refusal under ``--lan-trust
    off`` too.  None until then: the child not serving yet, or what answers
    not the child -- where a system lets another program listen on
    ``127.0.0.1:<port>`` beside the child's socket (BSD's ``SO_REUSEADDR``;
    _bind_port), which the launch handed it and never let go.  Asked with a
    2 s timeout, and asked again by whoever waits on it: the splash serves
    each connection by itself (_serve_splash_until), so no other connection
    holds its answer up.  A ⟳ Restart's old hub asks it of its replacement the same way, the
    key one it handed that alone (_Replacement.serves)."""
    try:
        with _local_connection(port, 2.0) as conn:
            answer, _failed, nonce = _challenge(conn, "/api/whoami")
    except Exception:               # nothing there, not HTTP, or no answer in time
        return None
    try:
        if not _header_proves(answer, LAUNCH_PROOF_HEADER,
                              _launch_proof(key, nonce, "127.0.0.1", port)):
            return None
        return _browser_host_in(answer.headers.get(BROWSER_HOST_HEADER))
    finally:
        with contextlib.suppress(Exception):
            answer.close()


def _bind_loopback_v6(port: int, wait_secs: float = 0.0) -> _socket.socket | None:
    """A socket of the hub's on ``[::1]:<port>``, beside its IPv4 one
    (_bind_port), bound as that is for its own use.  The hub serves IPv4,
    and a browser opening ``localhost`` tries ``::1`` first, where another
    program -- another user's -- could listen in the hub's place and be
    sent its cookies.  Listening at once, as _bind_port's is, for the same
    reason.  With *wait_secs*, tries again that long while something holds
    it (a restart's old hub, letting go), the last try one begun after them
    (_tries).  None where IPv6 is not to be had, or when another program
    holds it, which is said as a SECURITY warning: the hub then opens the
    browser at ``127.0.0.1`` instead, and says to (_the_ports_sockets,
    _browser_host)."""
    import errno
    if not _socket.has_ipv6:
        return None
    for _ in _tries(wait_secs, pause=0.2):
        try:
            sock = _socket.socket(_socket.AF_INET6, _socket.SOCK_STREAM)
        except OSError:
            return None
        try:
            sock.setsockopt(_socket.IPPROTO_IPV6, _socket.IPV6_V6ONLY, 1)
            if sys.platform == "win32":
                sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
            else:
                sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
            sock.bind(("::1", port))
            sock.listen(128)
            return sock
        except OSError as exc:
            sock.close()
            held = (exc.errno in (errno.EADDRINUSE, errno.EACCES)
                    or getattr(exc, "winerror", None) in (10048, 10013))
            if not held:
                log.debug("no [::1]:%d for this hub: %s", port, exc)
                return None
    log.warning("SECURITY: another program listens on [::1]:%d, where a "
                "browser opening localhost:%d may reach it instead of this "
                "hub, and send it this hub's cookies. Open "
                "http://127.0.0.1:%d/ instead, or stop that program and "
                "restart the hub.", port, port, port)
    return None


def _the_ports_sockets(port: int, four: _socket.socket, wait_secs: float = 0.0, *,
                       six: _socket.socket | None = None) -> list[_socket.socket]:
    """The listening sockets a hub serves on *port*: IPv4's, *four*, and
    ``[::1]``'s beside it -- *six*, else bound where it can be
    (_bind_loopback_v6), trying again up to *wait_secs* while it is held.
    Sets _browser_host to match: ``localhost`` only with ``[::1]``'s."""
    global _browser_host
    if six is None:
        six = _bind_loopback_v6(port, wait_secs)
    _browser_host = "localhost" if six is not None else "127.0.0.1"
    return [four] + ([six] if six is not None else [])


# --- A hub's port is handed over, never let go ---------------------------------

#: The variable a ⟳ Restart, or a ``--detach`` launch, names the listening
#: sockets it hands its new hub in (_inherit_sockets); taken out of the
#: environment as that hub starts (main), so that nothing it starts inherits
#: it.
HANDED_SOCKETS_ENV = "ORCH2_HANDED_SOCKETS"
#: The hub's listening sockets as it serves -- its port's, and ``[::1]``'s
#: if it has one: what a restart hands its replacement.  Set by main, or by
#: a replacement once it has taken the port (_TakeOver), and by a restart
#: that stops accepting, to the copies it keeps (_stop_accepting).
_listening: tuple[_socket.socket, ...] = ()
#: The uvicorn server the hub serves through (main): what a ⟳ Restart stops
#: accepting on while its replacement takes the port, and accepts on again
#: if the restart is called off.  None until it serves.
_uvicorn_server: Any = None
#: In a ⟳ Restart's replacement, set once the old hub that started it has
#: exited (_the_old_hub_left); made by its lifespan, on its loop.  None in
#: any other hub, which waits for no hub (_the_old_hub_gone).  A
#: replacement serves the port before the old hub has stopped its sessions'
#: CLIs, so until then it starts no CLI (SDKBridge.before_connect) and
#: restores nothing the old one kept for its next start (lifespan), nor any
#: session's queue (_attach_queue_persistence): those sessions are still
#: the old hub's.
_previous_hub_gone: asyncio.Event | None = None
#: The queues a ⟳ Restart's replacement restores once its old hub has
#: gone: _attach_queue_persistence's arguments, kept until then.
_queues_after_the_old_hub: list[tuple[Any, str, str | None]] = []
#: In a ⟳ Restart's replacement, how it takes the port from the old hub
#: (main, lifespan); None in any other hub.
_takeover: "_TakeOver | None" = None
#: ``NtSetInformationFile``'s FileReplaceCompletionInformation (Windows 8.1
#: and later): with no port, removes a file's completion-port association.
_FILE_REPLACE_COMPLETION_INFORMATION = 61


def _inherit_sockets(env: dict[str, str], socks: tuple[_socket.socket, ...] | list,
                     *, control: _socket.socket | None = None) -> dict[str, Any]:
    """The ``Popen`` arguments that hand the process they start the
    listening sockets *socks* -- a port's, and ``[::1]``'s beside it -- to
    serve, so that the port is never let go: between the giver's letting go
    and a bind of the new hub's own, another program could take it, and be
    what browsers and launches reach.  The sockets are inherited -- on
    Windows by their handles and no others (``handle_list``; Popen adds the
    standard handles), on POSIX by their descriptors (``pass_fds``) -- and
    named in *env*, the new hub's environment (HANDED_SOCKETS_ENV), which
    takes them (_take_handed_sockets).  *control*: a restart's
    replacement's end of their control channel (_Control), handed the same
    way, beside the sockets; with it this process is a hub that is to exit,
    and its id and start time go with them: the replacement serves them
    once this hub has stopped accepting (_TakeOver).  Without, the new hub
    serves them at once (a ``--detach`` launch's child, whose launch waits
    for it).  Raises what keeps them from being handed over -- *socks*
    empty among it."""
    if not socks:
        raise OSError("no listening socket to hand over")
    every = [*socks, *([control] if control is not None else [])]
    for s in every:
        s.set_inheritable(True)
    handles = [s.fileno() for s in every]
    handed: dict[str, Any] = {"sockets": [s.fileno() for s in socks]}
    if control is not None:
        import psutil
        handed.update({"control": control.fileno(), "from": os.getpid(),
                       "started": psutil.Process().create_time()})
    if sys.platform == "win32":
        import subprocess
        info = subprocess.STARTUPINFO()
        info.lpAttributeList = {"handle_list": handles}
        args: dict[str, Any] = {"startupinfo": info}
    else:
        args = {"pass_fds": tuple(handles)}
    env[HANDED_SOCKETS_ENV] = json.dumps(handed)     # last: named only if handed
    return args


def _start_handing_over(args: list[str], env: dict[str, str],
                        socks: tuple[_socket.socket, ...] | list, *, what: str,
                        **popen: Any) -> Any:
    """Start a ``--detach`` launch's child -- ``subprocess.Popen(args,
    env=env, **popen)``, named *what* in the log -- handed the listening
    sockets *socks* to serve at once (_inherit_sockets).  When they cannot
    be handed over -- none, not made inheritable, or a spawn that refuses
    them (a handle list) -- it is started without them, to bind the port
    again itself, and the log says the port is unguarded until it has.  (A
    restart's replacement is started with them or not at all:
    _restart_in_place.)  Returns the process; raises what Popen raises
    without them, having started nothing and so said nothing is
    unguarded."""
    import subprocess
    try:
        return subprocess.Popen(args, env=env, **popen, **_inherit_sockets(env, socks))
    except Exception as exc:
        # Perhaps for the hand-over, perhaps not: without it, the spawn says
        # which.
        log.warning("%s could not be started with the port's sockets (%s); "
                    "starting it without them", what, exc)
        env.pop(HANDED_SOCKETS_ENV, None)
    proc = subprocess.Popen(args, env=env, **popen)
    log.warning("%s binds the port again itself, and until it has, the port is "
                "unguarded", what)
    return proc


def _handed_sockets_in_env() -> dict | None:
    """What a ⟳ Restart's old hub or a ``--detach`` launch handed this
    process (HANDED_SOCKETS_ENV, _inherit_sockets), taken out of the
    environment; None in any other."""
    raw = os.environ.pop(HANDED_SOCKETS_ENV, None)
    try:
        handed = json.loads(raw) if raw else None
    except ValueError:
        log.warning("%s is no hand-over: %r", HANDED_SOCKETS_ENV, raw)
        return None
    return handed if isinstance(handed, dict) else None


def _take_handed_sockets(handed: dict, port: int, wait_secs: float = 20.0, *,
                         now: bool = True
                         ) -> tuple[_socket.socket, _socket.socket | None] | None:
    """The listening sockets this hub was handed -- by a ⟳ Restart's old hub
    or a ``--detach`` launch -- as *handed* describes them
    (_handed_sockets_in_env): ``(IPv4's, [::1]'s or None)``, each listening
    on *port*.  With *now*, ready to serve: at once, or, from a hub that
    said it is exiting -- one of before 2026-12-18, whose replacement takes
    no part in a hand-over, and which exits whatever that does -- once it
    has, waited for here as long as _bind_port would wait for its port
    (*wait_secs*), so that one hub serves it at a time; and on Windows freed
    of the giver's completion port.  When they cannot be served -- not this
    port's listening sockets, the old hub not gone, or their completion port
    not let go of -- every one of them listening on *port* is closed,
    whichever failed, so that none is left holding the port with nothing to
    accept on it; then None, and the gap is said in the log: this hub binds
    the port itself.  Without *now*, only checked, and what keeps them from
    being served raised: a restart's replacement serves them once its old
    hub has stopped accepting on them, and frees them then, and one that
    cannot take them calls the restart off (_TakeOver.prepare), the old hub
    serving on, rather than bind the port in a gap of its own."""
    socks: list[_socket.socket] = []
    try:
        failed = None
        for number in handed.get("sockets") or ():
            try:
                sock = _socket.socket(fileno=int(number))
            except (OSError, ValueError, TypeError) as exc:     # no socket here
                failed = failed or f"{number!r} is no socket: {exc}"
                continue
            try:
                ours = (sock.type == _socket.SOCK_STREAM
                        and sock.getsockname()[1] == port
                        and sock.getsockopt(_socket.SOL_SOCKET, _socket.SO_ACCEPTCONN))
            except (OSError, IndexError, TypeError):    # unbound, not IP
                ours = False
            if ours:
                socks.append(sock)
            else:
                sock.detach()               # someone else's: not to be closed
                failed = failed or f"{number} is no socket listening on port {port}"
        if failed:
            raise OSError(failed)
        four = [s for s in socks if s.family == _socket.AF_INET]
        six = [s for s in socks if s.family == _socket.AF_INET6]
        if len(four) != 1 or len(six) > 1 or len(socks) != len(four) + len(six):
            raise OSError(f"not the port's sockets: {[s.family for s in socks]}")
        if now and "from" in handed:
            _await_old_hub(int(handed["from"]), float(handed["started"]), wait_secs)
        if now:
            _free_of_completion_ports(socks)
    except Exception as exc:
        for sock in socks:
            with contextlib.suppress(OSError):
                sock.close()
        # As text: the exception's frames would keep the sockets alive in any
        # handler that keeps its records.
        if not now:
            raise OSError(str(exc)) from None
        log.warning("the sockets handed over could not be taken (%s); binding port "
                    "%d again, which no hub holds until then", str(exc), port)
        return None
    log.info("took the sockets handed over, port %d's", port)
    return four[0], (six[0] if six else None)


def _free_of_completion_ports(socks: list | tuple, wait_secs: float = 0.0) -> None:
    """_let_go_of_completion_port for each of *socks*, all of them tried
    again for up to *wait_secs* while one is still bound -- as a socket
    stays bound to the completion port of a hub that has just stopped
    accepting on it until that hub's loop has turned (_free_kept_sockets)
    -- the last try one begun after them (_tries).  Raises what the last
    try raised."""
    for left in _tries(wait_secs, pause=0.02):
        try:
            for sock in socks:          # one freed already is freed again
                _let_go_of_completion_port(sock)
            return
        except OSError:
            if not left:
                raise


async def _free_kept_sockets(kept: list) -> None:
    """Free *kept* -- the copies of its port's sockets a ⟳ Restart's old
    hub kept as it stopped accepting (_stop_accepting) -- of its own
    completion port (Windows), before it says go, so that its replacement
    serves them at once, waiting on no other process's loop.  Each stays
    bound until this hub's loop has taken the completion of the accept it
    cancelled off its port (checked 2026-12-20: a bare poll of the port
    frees it, and 2.5 s without one does not), so each try follows a turn
    of the loop: a loop held up holds the next try up with it.  Raises
    what the last try raised, one begun once 3 s are over (_tries): a
    socket nothing can free (Windows before 8.1), whose restart could
    never go through.  Elsewhere at once: nothing to free, and nobody
    accepts on the port until go."""
    if sys.platform != "win32":
        return
    for left in _tries(3.0):
        await asyncio.sleep(0.02)       # the loop turns, polling its port
        try:
            _free_of_completion_ports(kept)
            return
        except OSError:
            if not left:
                raise


def _await_old_hub(pid: int, started: float, wait_secs: float) -> None:
    """Wait up to *wait_secs* for the hub that handed this replacement its
    sockets -- process *pid*, which started at *started* -- to exit; at
    once if it has.  Raises TimeoutError if it has not.

    On POSIX the old hub is this process's parent until it exits: a
    process is given another parent as its own exits, not once that is
    reaped, whatever either reads of the clock (psutil's start time is the boot
    time plus ticks, and the boot time each process reads moves when the
    clock is stepped); looked at again and again, the last look one begun
    after *wait_secs* (_tries).  On Windows a process's start time is its
    own, the same read from any, and tells it from another given its pid
    since; the system waits for it, to the end of *wait_secs*."""
    if sys.platform != "win32":
        for _ in _tries(wait_secs, pause=0.05):
            if os.getppid() != pid:
                return
        raise TimeoutError(f"the old hub, pid {pid}, has not exited in {wait_secs:.0f} s")
    import psutil
    try:
        old = psutil.Process(pid)
        if old.create_time() != started:
            return
        old.wait(timeout=wait_secs)
    except psutil.NoSuchProcess:
        return
    except psutil.TimeoutExpired as exc:
        raise TimeoutError(f"the old hub, pid {pid}, has not exited in "
                           f"{wait_secs:.0f} s") from exc


def _let_go_of_completion_port(sock: _socket.socket) -> None:
    """Free *sock*, a listening socket served with asyncio's proactor -- by
    another process, or by this one until it stopped accepting on it -- of
    that I/O completion port, so that a proactor can take it: on Windows
    the association outlives the process and its port, and while it stands
    the proactor's ``CreateIoCompletionPort`` fails (WinError 87; checked
    2026-12-18).
    Removed by ``NtSetInformationFile`` with no port -- which fails the same
    way (STATUS_INVALID_PARAMETER) for a socket with none to remove; so the
    socket is then given a port of this function's own, which only a free
    one can take, and freed of that.  Raises OSError if it cannot be.
    Nothing to do elsewhere: an epoll or kqueue registration goes with its
    process."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    class _IoStatus(ctypes.Structure):
        _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_void_p)]

    class _Completion(ctypes.Structure):
        _fields_ = [("Port", wintypes.HANDLE), ("Key", ctypes.c_void_p)]

    set_information = ctypes.WinDLL("ntdll").NtSetInformationFile
    set_information.argtypes = [wintypes.HANDLE, ctypes.POINTER(_IoStatus),
                                ctypes.c_void_p, wintypes.ULONG, ctypes.c_int]
    set_information.restype = ctypes.c_long
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_port = kernel32.CreateIoCompletionPort
    create_port.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.c_size_t,
                            wintypes.DWORD]
    create_port.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def free() -> int:
        status, none = _IoStatus(), _Completion(None, None)
        return set_information(sock.fileno(), ctypes.byref(status), ctypes.byref(none),
                               ctypes.sizeof(none), _FILE_REPLACE_COMPLETION_INFORMATION)

    free()                          # the old hub's, if it has one
    trial = create_port(wintypes.HANDLE(-1), None, 0, 1)
    if not trial:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not create_port(sock.fileno(), trial, 0, 0):
            raise OSError(f"socket {sock.fileno()} is still bound to a completion port "
                          f"(WinError {ctypes.get_last_error()})")
        result = free()
        if result != 0:
            raise OSError(f"socket {sock.fileno()} could not be freed of its completion "
                          f"port (NTSTATUS {result & 0xFFFFFFFF:#x})")
    finally:
        kernel32.CloseHandle(trial)


# --- ⟳ Restart: the old hub serves until its replacement does -------------------
#
# A restart never changes the port: whoever reaches the hub from elsewhere --
# a router's port forward, a firewall's exception, a tailnet, a bookmark --
# could not find it on another.  It ends with the replacement serving the
# same port, or is called off with the old hub serving it still:
#
#   1. The old hub starts the replacement (api_restart, _restart_in_place),
#      handing it the port's listening sockets and its end of a control
#      channel (_Control), and serves on.
#      Sockets that cannot be handed over call the restart off: a
#      replacement that bound the port itself would leave it unguarded
#      between the old hub's letting go and its bind.
#   2. The replacement starts up as any hub does -- the imports, the app
#      built, its lifespan run -- accepting nothing, and says it is ready
#      (_TakeOver).  Sockets handed that it cannot take stop it, as any
#      failure to start does.
#   3. The old hub stops accepting (_stop_accepting), keeping a copy of
#      each socket, frees them of its completion port (Windows:
#      _free_kept_sockets), and says go.  From here what arrives waits in
#      the socket's backlog.
#   4. The replacement takes the sockets, free already, and serves.
#   5. The old hub asks the port for the replacement's launch proof, under a
#      key handed it alone (LAUNCH_KEY_ENV, _detached_child_serving).
#      Answered, it tells its tabs, stops its sessions' CLIs and exits
#      (_leave_for_the_replacement); the replacement starts its own once it
#      has (_previous_hub_gone).
#
# Anything else -- the replacement exits, says it cannot, or neither says
# nor proves it in time -- calls the restart off: the old hub stops the
# replacement by its pid, accepts again if it had stopped (_accept_again),
# and tells the tab that asked why, and every lobby and session tab
# (_restart_notice).

#: Seconds a ⟳ Restart's replacement has to say it is ready, the old hub
#: serving meanwhile: it starts as any hub does, imports and all, on a
#: machine that may be busy with other work.
_RESTART_READY_WAIT = 120.0
#: Seconds it has, once the old hub has stopped accepting, to prove it
#: serves the port; what arrives meanwhile waits in the socket's backlog.
_RESTART_SERVE_WAIT = 20.0
#: The longest the old hub stays once its replacement serves, stopping its
#: sessions' CLIs: it exits by then whatever they do.
_RESTART_EXIT_DEADLINE = 30.0
#: Seconds a replacement, ready, waits for its old hub to say go.
_TAKEOVER_GO_WAIT = 60.0
#: Seconds a replacement, serving, waits for its old hub to exit before it
#: starts its sessions' CLIs all the same.
_OLD_HUB_EXIT_WAIT = 120.0
#: One restart at a time: a second, asked while one is under way, is refused.
_restart_lock = asyncio.Lock()
#: What every lobby is told of this hub's last ⟳ Restart, until a lobby
#: dismisses it (_dismiss_restart_notice): None, or a dict -- ``id``, its
#: own, which the dismissal names; ``state``, "starting" while one is under
#: way (api_restart), "called_off" once one has been (_restart_called_off),
#: or "restarted" in the replacement one made (lifespan); ``at``, when, in
#: epoch seconds; ``since``, when, by the event loop's clock; ``message``
#: and ``detail``, what it says; ``lasting``, whether the tabs' hint of it
#: lasts until it is dismissed.  In memory: the hub that serves on is the
#: one that knows, and a replacement knows nothing of its old hub's.
#: Lobbies read it through _restart_notice_payload, every tab through
#: _restart_hint.
_restart_notice: dict[str, Any] | None = None
_restart_notice_ids = itertools.count(1)
#: What of a notice a lobby is sent, with ``when`` (_restart_notice_payload).
_RESTART_NOTICE_SENT = ("id", "state", "at", "message", "detail")
#: The longest a notice's message, or its detail, may be: it rides every
#: session_list, which every lobby is sent every two seconds.
_RESTART_NOTICE_CHARS = 1000
#: What a session tab says while a restart is under way (_restart_hint): a
#: turn running when the new server takes over is cut off.
_RESTART_HINT_STARTING = ("Restarting the server… a turn started now may be cut off "
                          "when the new one takes over.")
#: Seconds a session tab says why a restart was called off (_restart_hint),
#: by the event loop's clock: briefly, the lobbies' band keeping the whole
#: notice until it is dismissed -- unless the notice is ``lasting``.
_RESTART_HINT_SECS = 60.0
#: The longest a session tab's hint may be: a line or two above its status
#: bar, the lobbies' band saying it whole.
_RESTART_HINT_CHARS = 200
#: What every tab was last sent of the restart's hint
#: (_tell_session_tabs_of_restart): it is sent again when it changes.
_restart_hint_told: dict[str, str] | None = None
#: Seconds a replacement's lobbies say it is the new server (_say_restarted):
#: the old hub's tabs, reloaded onto it, see it; a lobby opened later has no
#: need to.
_RESTARTED_NOTICE_SECS = 60.0
#: What every lobby says while a restart is under way.
_RESTART_STARTING = "Starting the new server… this one serves until it is ready."
#: The old hub's leaving (_leave_for_the_replacement), kept from the
#: garbage collector while it runs.
_leaving: set[asyncio.Task] = set()
#: The replacement a ⟳ Restart is handing the port to, until it serves or
#: the restart is called off: stopped with this hub should it exit at the
#: user's word meanwhile (_stop_the_restart_with_the_hub).
_handing_over_to: "_Replacement | None" = None
#: Set once this hub exits at the user's word: a restart is refused, or
#: called off without accepting again, saying _SHUTTING_DOWN.
_exiting = False
_SHUTTING_DOWN = "this server is shutting down"


def _new_restart_notice(state: str, message: str, detail: str = "", *,
                        lasting: bool = False) -> dict[str, Any]:
    """Make the notice every lobby is told (_restart_notice) one of *state*,
    saying *message* and *detail*, cut to _RESTART_NOTICE_CHARS each, whose
    hint every tab says until it is dismissed if *lasting* (_restart_hint);
    the notice before it, if any, goes.  Returns it."""
    global _restart_notice
    _restart_notice = {"id": next(_restart_notice_ids), "state": state,
                       "at": time.time(), "since": time.monotonic(),
                       "message": _truncate(message, _RESTART_NOTICE_CHARS),
                       "detail": _truncate(detail, _RESTART_NOTICE_CHARS),
                       "lasting": lasting}
    return _restart_notice


def _say_restarted() -> None:
    """A replacement that has taken the port says it is the new server, so
    that the old hub's tabs, reloaded onto it, see the restart happened: for
    _RESTARTED_NOTICE_SECS by the event loop's clock, which a change of the
    wall clock does not move -- unless a newer notice has replaced it.  One
    that newer notice was to give back (api_restart) is not given back once
    its time is up."""
    notice = _new_restart_notice("restarted", "Restarted: this is the new server.")

    def forget() -> None:
        global _restart_notice
        notice["expired"] = True
        if _restart_notice is notice:
            _restart_notice = None

    asyncio.get_running_loop().call_later(_RESTARTED_NOTICE_SECS, forget)


def _restart_notice_payload() -> dict[str, Any] | None:
    """The restart's notice as every lobby is sent it (session_list's
    ``restart``): _restart_notice, with ``when``, its time of day by the
    hub's clock, worded as it is sent so that a notice of yesterday says
    so; None for none."""
    notice = _restart_notice
    if notice is None:
        return None
    return {**{key: notice[key] for key in _RESTART_NOTICE_SENT},
            "when": fmt_reset_time(int(notice["at"]))}


def _restart_hint() -> dict[str, str] | None:
    """What every tab says of the restart's notice above its status bar
    (``restart_hint``'s ``hint``): ``state`` and ``text``, cut to
    _RESTART_HINT_CHARS.  One under way says that a turn started now may be
    cut off; one called off, why, for _RESTART_HINT_SECS by the event loop's
    clock -- the lobbies' band says it all until dismissed -- or until then,
    if ``lasting``; else None, the new server's "Restarted" among them: the
    old hub's tabs reloaded onto it have nothing to be warned of."""
    notice = _restart_notice
    if notice is None:
        return None
    if notice["state"] == "starting":
        return {"state": "starting", "text": _RESTART_HINT_STARTING}
    if (notice["state"] == "called_off"
            and (notice["lasting"]
                 or time.monotonic() - notice["since"] < _RESTART_HINT_SECS)):
        return {"state": "called_off",
                "text": _truncate(notice["message"], _RESTART_HINT_CHARS)}
    return None


async def _tell_session_tabs_of_restart() -> None:
    """Send every tab the restart's hint (``restart_hint {hint}``,
    _restart_hint) unless it is the one they were last sent: a message of
    its own, which no status_update queued after it for a slow tab can
    replace (ws_channel's coalescing), and one encoding for them all.  It is
    taken for told once broadcast has queued it for every tab, so the
    ticker sends again one whose broadcast raised; a socket that then fails
    to take it is closing, and its tab is sent the hint again as it
    attaches or resumes on its next."""
    global _restart_hint_told
    hint = _restart_hint()
    if hint == _restart_hint_told:
        return
    await broadcast({"type": "restart_hint", "hint": hint})
    _restart_hint_told = hint


async def _tell_tabs_of_restart() -> None:
    """Show every tab the restart's notice now, rather than at the next
    tick: every tab its hint (_tell_session_tabs_of_restart), and then every
    lobby its band (the session list), which waits on scans of every
    account's disk.  A failure to tell either is logged, and the restart and
    the other go on: a hint not sent is sent by the ticker."""
    try:
        await _tell_session_tabs_of_restart()
    except Exception:
        log.exception("could not tell the tabs of the restart")
    try:
        await _push_session_list()
    except Exception:
        log.exception("could not tell the lobbies of the restart")


async def _dismiss_restart_notice(notice_id: Any) -> None:
    """A lobby's Dismiss of the restart's notice *notice_id*: gone, for
    every lobby and every session tab still saying it -- unless a newer one
    has replaced it, which stays to be dismissed in turn, or it is one under
    way, which ends by itself."""
    global _restart_notice
    notice = _restart_notice
    if notice is None or notice["id"] != notice_id or notice["state"] == "starting":
        return
    _restart_notice = None
    await _tell_tabs_of_restart()


def _stop_the_restart_with_the_hub() -> None:
    """This hub exits at the user's word -- Shut down server, auto-shutdown,
    Ctrl+C or a stop signal: a ⟳ Restart under way goes with it.  Its
    replacement is stopped by its pid, as it would otherwise take the port
    as from a hub that crashed (_TakeOver.take), and be the hub the user
    shut down, back; and the restart is called off without accepting again
    (_restart_in_place).  Safe in a signal handler."""
    global _exiting
    _exiting = True
    rep = _handing_over_to
    if rep is not None and rep.proc.poll() is None:
        with contextlib.suppress(OSError):
            rep.proc.kill()


def _stop_the_restart_on_exit_signal(server: Any) -> None:
    """Have uvicorn *server*'s handler of an exit signal (Ctrl+C, a stop
    signal) first stop a ⟳ Restart under way (_stop_the_restart_with_the_hub):
    uvicorn's shutdown waits for the restart's request, which would let the
    hand-over finish, or, forced, ends the old hub before it says go."""
    handle_exit = server.handle_exit

    def handle(sig: int, frame: Any) -> None:
        _stop_the_restart_with_the_hub()
        handle_exit(sig, frame)

    server.handle_exit = handle


class _Control:
    """One end of a ⟳ Restart's control channel: a connected socket pair
    between the old hub and its replacement, which inherits its end by
    handle as it does the listening sockets (_inherit_sockets), so that
    nothing else can speak on it.  Each says on it what it has done, a JSON
    object a line."""

    def __init__(self, sock: _socket.socket) -> None:
        self.sock = sock
        self._buf = b""

    def send(self, **message: Any) -> None:
        """Say *message*; raises OSError when the other end has gone."""
        self.sock.settimeout(5.0)
        self.sock.sendall(json.dumps(message).encode("utf-8") + b"\n")

    def receive(self, timeout: float | None) -> dict | None:
        """The next thing said: a dict, ``{}`` for a line that is none; None
        once the other end has gone -- closed, or its process ended.  Raises
        TimeoutError when nothing was said within *timeout* seconds (0:
        nothing said yet; None: waits as long as it takes).  Each read takes
        all that has been said by then, up to the 64 KiB no hub of ours says
        unread: the lines after the one returned wait (buffered)."""
        while b"\n" not in self._buf:
            self.sock.settimeout(timeout)
            try:
                chunk = self.sock.recv(65536)
            except (TimeoutError, BlockingIOError):
                raise TimeoutError("nothing said") from None
            except OSError:             # reset: the other end's process ended
                return None
            if not chunk or len(self._buf) > 65536:     # gone, or no hub of ours
                return None
            self._buf += chunk
        return self._line()

    def buffered(self) -> list[dict]:
        """The lines read that receive has not returned, each as it would,
        in order: what was said by the time of the read that brought the
        last line it returned.  Reads nothing more."""
        return [self._line() for _ in range(self._buf.count(b"\n"))]

    def _line(self) -> dict:
        line, self._buf = self._buf.split(b"\n", 1)
        try:
            message = json.loads(line)
        except ValueError:
            return {}
        return message if isinstance(message, dict) else {}

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.sock.close()


class _TakeOver:
    """A ⟳ Restart's replacement taking the port from the old hub that
    started it (the protocol above): *handed*, what that hub handed it
    (_handed_sockets_in_env), *port*, the port.  Made by main as soon as
    the command line is read, so that what stops the start from then on is
    said to the old hub (_stop_launch); the port is taken in the lifespan,
    once everything of the start that can fail has been done."""

    def __init__(self, handed: dict, port: int) -> None:
        sock = _socket.socket(fileno=int(handed["control"]))
        sock.set_inheritable(False)     # nothing this hub starts speaks on it
        self.control = _Control(sock)
        self.port = port
        self.handed = handed
        self.old = (int(handed["from"]), float(handed["started"]))
        #: What uvicorn is to serve (prepare).
        self.sockets: list[_socket.socket] = []

    def prepare(self) -> list[_socket.socket]:
        """Check the sockets handed (_take_handed_sockets, which serves none
        of them yet): the list uvicorn is to serve.  [::1]'s is bound now
        where the old hub held none: nobody's to hand over.  Raises OSError
        for sockets handed that are not the port's, or none: main stops
        this hub saying so, which calls the restart off."""
        four, six = _take_handed_sockets(self.handed, self.port, now=False)
        self.sockets = _the_ports_sockets(self.port, four, six=six)
        return self.sockets

    def take(self) -> None:
        """Take the port: say this hub is ready, wait for the old one to stop
        accepting ("go"), and free the sockets of whatever completion port
        they are still bound to.  Blocking: the lifespan runs it in a thread.
        Raises what keeps it from the port, having told the old hub, which
        then calls the restart off."""
        global _listening
        try:
            self.control.send(ready="handed")
            said = self.control.receive(_TAKEOVER_GO_WAIT)
        except TimeoutError:
            self.failed(f"the old hub did not say go within {_TAKEOVER_GO_WAIT:.0f} s")
            raise
        except OSError:                 # gone before it could be told this one is ready
            said = None
        if said is None:
            # The old hub went without saying go -- it crashed, or was
            # killed: nobody serves the port, and this hub may.
            _await_old_hub(*self.old, wait_secs=5.0)
            log.warning("the old hub went before it said go; taking port %d", self.port)
        elif said.get("go") is not True:
            self.failed(f"the old hub said {said!r}, not go")
            raise OSError(f"the old hub said {said!r}, not go")
        try:
            # The old hub frees them of its completion port before it says
            # go (_free_kept_sockets): the first try takes them.  Tried again
            # for 3 s for one of before 2026-12-20, which says go with them
            # bound until its loop has taken the completion of the accept it
            # cancelled, and for one gone without a word, which may have left
            # them so.
            _free_of_completion_ports(self.sockets, wait_secs=3.0)
        except Exception as exc:
            self.failed(str(exc))
            raise
        _listening = tuple(self.sockets)
        print(f"orchestrator2 starting on http://{_browser_host}:{self.port}, taking "
              "over from the hub before it")
        log.info("took port %d over from the old hub, pid %d", self.port, self.old[0])

    def failed(self, why: str) -> None:
        """Tell the old hub this one cannot take the port, and *why* --
        having first written it to launch-error.log and the --log-file
        (_record_launch_failure), where the old hub sends the user, and
        which it would not be there to write once told: the old hub stops
        it then."""
        _record_launch_failure(why)
        with contextlib.suppress(OSError):
            self.control.send(failed=why)

    def watch_the_old_hub(self, loop: asyncio.AbstractEventLoop,
                          then: Callable[[], None]) -> None:
        """Call *then* (_the_old_hub_left), on *loop*, once the old hub has
        exited -- or after _OLD_HUB_EXIT_WAIT all the same, which it should
        not need: the old hub exits within _RESTART_EXIT_DEADLINE."""
        def wait() -> None:
            try:
                _await_old_hub(*self.old, wait_secs=_OLD_HUB_EXIT_WAIT)
            except Exception as exc:
                log.warning("%s; this hub starts its sessions all the same", exc)
            # Its loop closed meanwhile, this hub has stopped: nothing to start.
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(then)

        _threading.Thread(target=wait, name="old-hub-exit", daemon=True).start()


def _the_old_hub_left() -> None:
    """A ⟳ Restart's replacement, once the old hub has gone: what waited
    for it starts (_previous_hub_gone), and the queues kept for then are
    restored (_attach_queue_persistence) -- before anything that waited
    resumes, as those resume only once this returns, and a bridge's
    connect ends by sending what its queue holds."""
    _previous_hub_gone.set()
    while _queues_after_the_old_hub:
        _attach_queue_persistence(*_queues_after_the_old_hub.pop(0))


async def _the_old_hub_gone() -> None:
    """Return once the hub that started this one by ⟳ Restart has exited
    (_previous_hub_gone): at once in any other hub."""
    gone = _previous_hub_gone
    if gone is not None:
        await gone.wait()


async def _after_the_old_hub(start: Callable[[], Any]) -> Any:
    """Run *start* -- something a hub does as it starts that the hub before
    it may still be doing, or have kept for this one -- once that hub has
    exited (_the_old_hub_gone)."""
    await _the_old_hub_gone()
    return await start()


class _CalledOff(Exception):
    """Why a ⟳ Restart is called off, the old hub staying (_restart_in_place).
    *logged*: whether the new server's own record may say more of it."""

    def __init__(self, why: str, *, logged: bool = True) -> None:
        super().__init__(why)
        self.logged = logged


def _wait_quietly(proc: Any, timeout: float) -> None:
    """Wait up to *timeout* seconds for *proc* to end, and say nothing of it
    if it does not."""
    with contextlib.suppress(Exception):
        proc.wait(timeout)


class _Replacement:
    """The old hub's side of a ⟳ Restart (the protocol above): the
    replacement it started, *proc*, and its own end of their control
    channel, *control*."""

    def __init__(self, proc: Any, control: _Control) -> None:
        self.proc = proc
        self.control = control

    def _ended(self, before: str) -> _CalledOff:
        rc = self.proc.poll()
        how = "went" if rc is None else f"stopped (exit {rc})"
        return _CalledOff(f"the new server {how} before {before}")

    async def _heard(self, timeout: float, before: str) -> list[dict]:
        """What the replacement has said by the end of a look waiting up to
        *timeout* seconds for it to say something: every line the read that
        ended the wait brought, all it had said by then (_Control.receive),
        in order, each a dict, ``{}`` for one that is none; [] while it says
        nothing.  Raises _CalledOff once it has gone with nothing more to
        say -- *before*: what it went before doing.  What it said comes
        first: its exit counts only once a look begun after the exit was
        seen finds nothing, however late this hub is to look, so one that
        says why it stops, then stops, is read saying it.  That look waits a
        moment for the rest of what it said, or for the end of the channel,
        which its exit closes."""
        exited = self.proc.poll() is not None
        try:
            said = await asyncio.to_thread(self.control.receive,
                                           max(timeout, 2.0) if exited else timeout)
        except TimeoutError:
            if exited:
                raise self._ended(before) from None
            return []
        if said is None:
            await asyncio.to_thread(_wait_quietly, self.proc, 2.0)
            raise self._ended(before)
        return [said, *self.control.buffered()]

    async def ready(self, wait: float) -> None:
        """Return once the replacement says it is ready to serve the sockets
        it was handed, within *wait* seconds.  Raises _CalledOff for
        anything else.  The wait is over only once a look begun after it
        finds no ready (_tries), as this hub may be held up past it, its
        loop or its thread late on a busy machine: a ready or a failure said
        by then is the answer, not the wait, whatever it said before it.
        Each look is one read, so one that keeps saying other things is
        waited on no longer."""
        for left in _tries(wait):
            for said in await self._heard(min(left, 0.5), "it was ready to serve"):
                if "failed" in said:
                    raise _CalledOff(f"the new server could not start: {said['failed']}")
                if said.get("ready") == "handed":
                    return
        raise _CalledOff(f"the new server did not say it was ready within {wait:.0f} s")

    def go(self) -> None:
        """Tell the replacement this hub has stopped accepting, for it to
        take the sockets."""
        try:
            self.control.send(go=True)
        except OSError as exc:
            raise self._ended("it was told to serve") from exc

    async def serves(self, port: int, key: bytes, wait: float) -> None:
        """Return once the replacement proves it serves *port*: what answers
        a challenge there proves it holds *key*, handed to it alone
        (_detached_child_serving), and this hub accepts nothing there now.
        Raises _CalledOff if it exits, says it cannot, or proves nothing
        within *wait* seconds: over, as ready's, only once a look begun after
        it -- a probe, then what it said meanwhile -- finds nothing."""
        for left in _tries(wait):
            if await asyncio.to_thread(_detached_child_serving, port, key):
                return
            for said in await self._heard(0.0, f"it served port {port}"):
                if "failed" in said:
                    raise _CalledOff(f"the new server could not take port {port}: "
                                     f"{said['failed']}")
            if left:
                await asyncio.sleep(0.1)
        raise _CalledOff(f"the new server did not prove it serves port {port} within "
                         f"{wait:.0f} s")

    async def stop(self) -> None:
        """Stop the replacement, by its pid, and wait for it to be gone: then
        it neither holds the port nor accepts on it."""
        if self.proc.poll() is None:
            with contextlib.suppress(OSError):
                self.proc.kill()
        await asyncio.to_thread(_wait_quietly, self.proc, 10.0)


class _Stopped(NamedTuple):
    """What _stop_accepting leaves _accept_again: *kept*, copies of the
    port's sockets; *factory*, what uvicorn makes each connection's
    protocol with; *backlog*, its listen backlog."""
    kept: list
    factory: Any
    backlog: int


def _stop_accepting() -> _Stopped:
    """Stop this hub accepting connections on its port, for a ⟳ Restart's
    replacement to accept them: one process accepts at a time, as two
    accepting on one socket would split the connections between them, a
    tab's reconnect landing on the hub about to exit.  Its asyncio servers
    close, cancelling their accepts -- on Windows a connection accepted in
    that very turn of the loop goes with the cancel, which asyncio drops:
    the one window of the hand-over, a moment wide, and the tab's reconnect
    tries again -- and what arrives from then waits in the socket's
    backlog.  This hub keeps a copy of each socket, so that the port is
    never let go, and to accept on again should the restart be called off
    (_accept_again).  Its idle HTTP
    connections are closed, and the busy ones once answered, so that a
    browser's next request goes to the replacement; its WebSockets stay
    until it exits, its tabs told then."""
    global _listening
    srv = _uvicorn_server
    servers = list(getattr(srv, "servers", None) or ())
    factory = servers[0]._protocol_factory if servers else None
    kept = [s.dup() for s in _listening if s.fileno() != -1]
    for server in servers:
        server.close()              # and the sockets it serves, _listening's
    _listening = tuple(kept)
    for conn in list(getattr(getattr(srv, "server_state", None), "connections", None) or ()):
        if type(conn).__module__.startswith("uvicorn.protocols.http."):
            with contextlib.suppress(Exception):
                conn.shutdown()
    return _Stopped(kept, factory, getattr(getattr(srv, "config", None), "backlog", 2048))


async def _accept_again(stopped: _Stopped, port: int) -> str | None:
    """Accept connections on this hub's *port* again, a ⟳ Restart called off
    once it had stopped (_stop_accepting): on the copies it kept, freed of
    the replacement's completion port (Windows).  None once it accepts, or
    once it has been told to exit meanwhile (_exiting), which it then does
    not; else why it cannot."""
    try:
        await asyncio.to_thread(_free_of_completion_ports, stopped.kept, 3.0)
        loop = asyncio.get_running_loop()
        for sock in stopped.kept:
            server = await loop.create_server(stopped.factory, sock=sock,
                                              backlog=stopped.backlog)
            # Told to exit while it waited (Ctrl+C): uvicorn's shutdown has
            # closed, or is to close, only the servers it had by then.
            if _exiting:
                server.close()
                return None
            if _uvicorn_server is not None:
                _uvicorn_server.servers.append(server)
    except Exception as exc:
        log.exception("restart called off: port %d could not be served again", port)
        return str(exc)
    return None


def _restart_called_off(port: int, why: str, *, trouble: str | None = None,
                        started: bool = False) -> dict[str, Any]:
    """The answer for the tab that asked for a ⟳ Restart called off for
    *why* -- *trouble*: why this hub then could not accept on *port* again
    -- the log's record of it, and the notice every lobby is told
    (_restart_notice), which the answer carries as lobbies are sent it
    (``restart``).  *started*: the replacement got as far as starting,
    whose own record of why it stopped is in the log files."""
    if trouble:
        # Nothing new reaches it: no page loads, and no request -- Shut down
        # server's and Restart's among them -- each a connection left waiting
        # in the port's backlog; only its open sockets do.  So what to do is
        # done outside every page, and is said first, as every tab's hint of
        # it is cut short; then why it cannot accept, before why the restart
        # was called off, which may be the replacement's own words of any
        # length: the notice is cut too (_RESTART_NOTICE_CHARS).
        error = (f"Restart called off, and this server could not accept on port {port} "
                 "again, so nothing new reaches it, not even Shut down server: end "
                 f"process {os.getpid()} (or Ctrl+C in its console) and start it again. "
                 f"Its open tabs keep their connections meanwhile. Could not accept: "
                 f"{trouble}. Called off: {why}.")
    else:
        error = f"Restart called off: {why}. This server goes on serving port {port}."
    log.error("%s", error)
    answer: dict[str, Any] = {"ok": False, "error": error}
    if started:
        logs = " and ".join(str(p) for p in (getattr(config, "log_file", None),
                                             LAUNCH_ERROR_LOG) if p)
        answer["detail"] = f"What the new server said of it is in {logs}."
    # One that leaves this hub out of reach of anything new is said in every
    # tab until it is dismissed: it is no better a minute later.
    _new_restart_notice("called_off", error, answer.get("detail", ""), lasting=bool(trouble))
    answer["restart"] = _restart_notice_payload()
    return answer


async def _restart_in_place(port: int, popen: dict[str, Any], *,
                            launch: Callable[[], tuple[list[str], dict[str, str]]]
                            ) -> dict[str, Any]:
    """⟳ Restart: start the replacement as *launch* makes it -- its command
    line and environment, from this hub as it is then (_replacement_launch)
    -- with Popen's other arguments *popen*, handed this hub's *port*, and
    hand the port over (the protocol above), or call the restart off.
    *launch* is asked again once the replacement is ready, the hub having
    served on meanwhile: a replacement started for what this hub has no
    longer would take over the wrong session, or not every key, and the
    restart is called off.  The answer for the tab that asked."""
    import subprocess
    global _handing_over_to
    if _exiting:
        return {"ok": False, "error": f"Not restarted: {_SHUTTING_DOWN}."}
    launched = launch()
    args, env = list(launched[0]), dict(launched[1])    # added to below; launched is not
    key = secrets.token_bytes(_SECRET_BYTES)
    env[LAUNCH_KEY_ENV] = key.hex()     # what it proves it holds once it serves
    mine, theirs = _socket.socketpair()
    try:
        # With the port's sockets or not at all: one that bound the port
        # itself would leave it unguarded between this hub's letting go
        # and its bind.
        handover = _inherit_sockets(env, [s for s in _listening if s.fileno() != -1],
                                    control=theirs)
        proc = subprocess.Popen(args, env=env, **popen, **handover)
    except Exception as exc:
        mine.close()
        log.exception("restart: failed to spawn replacement")
        return _restart_called_off(port, f"the new server could not be started ({exc})")
    finally:
        theirs.close()                  # the replacement's own, if it started
    rep = _handing_over_to = _Replacement(proc, _Control(mine))
    stopped = None
    try:
        # This hub shut down by now (_stop_the_restart_with_the_hub) calls
        # the restart off: before it waits for the replacement, as an exit
        # signal handled while the replacement was being started found none
        # to stop; and after each answer of the replacement's, which is read
        # all the same if it was sent before the shutdown stopped it.  Acted
        # on, its ready would have the hub stop accepting and say go to a
        # process it stopped; its proof that it serves, leave for it, telling
        # its tabs the restart happened.
        if _exiting:
            raise _CalledOff(_SHUTTING_DOWN)
        await rep.ready(_RESTART_READY_WAIT)
        if _exiting:
            raise _CalledOff(_SHUTTING_DOWN)
        if launch() != launched:
            raise _CalledOff(
                "what the new server was started to take over changed while it started "
                "-- this server's own session, the name or labels it goes by, or a "
                "session's API key -- so restart again", logged=False)
        stopped = _stop_accepting()
        await _free_kept_sockets(stopped.kept)
        rep.go()
        await rep.serves(port, key, _RESTART_SERVE_WAIT)
        # Let go of it before the last check, not after: an exit signal's
        # handler, which may run between any two of these lines, then either
        # finds it, stops it and is seen by the check, or finds none to stop,
        # leaving it to serve -- or to the call-off, if the check is still to
        # come.  Never a replacement stopped that this hub leaves for.
        _handing_over_to = None
        if _exiting:
            raise _CalledOff(_SHUTTING_DOWN)
    except Exception as exc:
        # Whatever stops the hand-over calls it off: this hub neither
        # leaving nor accepting would leave nobody to accept on the port.
        # The new server's own record says more only of what it said or did.
        called_off = isinstance(exc, _CalledOff)
        if not called_off:
            log.exception("restart: the hand-over failed")
        why = str(exc) if called_off else f"the hand-over failed ({exc!r})"
        await rep.stop()
        rep.control.close()
        trouble = (await _accept_again(stopped, port)
                   if stopped is not None and not _exiting else None)
        if _exiting:
            log.info("restart: called off, as this hub is shutting down")
            return {"ok": False, "error": f"Restart called off: {_SHUTTING_DOWN}."}
        return _restart_called_off(port, why, trouble=trouble,
                                   started=called_off and exc.logged)
    finally:
        _handing_over_to = None
    log.info("restart: the replacement (pid %s) serves port %s; this hub leaves",
             proc.pid, port)
    task = asyncio.create_task(_leave_for_the_replacement(), name="restart-leave")
    _leaving.add(task)
    task.add_done_callback(_leaving.discard)
    return {"ok": True, "message": "restarting", "port": port}


async def _leave_for_the_replacement() -> None:
    """A ⟳ Restart's old hub, its replacement serving the port: tell its
    tabs, stop its sessions' CLIs -- the replacement starts theirs once
    this hub has gone (_previous_hub_gone) -- and exit, within
    _RESTART_EXIT_DEADLINE whatever they do."""
    deadline = _threading.Timer(_RESTART_EXIT_DEADLINE, os._exit, (0,))
    deadline.daemon = True
    deadline.start()
    try:
        await broadcast({"type": "server_restart", "reason": "Server restarting…"})
    except Exception:
        pass
    # The replacement restores every scheduled loop -- the case the restore
    # was built for -- and reads the files once this hub has exited.
    await _stop_sessions_for_exit()
    # Time for the restart's answer to reach the tab that asked.
    asyncio.get_running_loop().call_later(0.5, lambda: os._exit(0))


# Every record in the --log-file carries its PID: several orchestrator2
# processes -- the hub, and every launch that joins it -- write to one file.
_FILE_LOG_FMT = "%(asctime)s [pid %(process)d] [%(name)s] %(levelname)s: %(message)s"


def _log_file_in_argv(argv: list[str]) -> str | None:
    """The ``--log-file`` on a command line argparse has not read: None if
    there is none, or if what follows it is another flag, as argparse would
    also say."""
    for i, arg in enumerate(argv):
        if arg == "--log-file" and i + 1 < len(argv):
            value = argv[i + 1]
        elif arg.startswith("--log-file="):
            value = arg.split("=", 1)[1]
        else:
            continue
        return value if value and not value.startswith("-") else None
    return None


def _file_log(level: int, msg: str, *args: Any) -> None:
    """Write one record to the ``--log-file`` alone, not the console.

    For what became of a launch: whether it joined a hub, was refused,
    started a server, or failed to start.  The console has said so in words
    already, but it is gone once its window closes, and the log is where the
    launch's outcome sits beside the hub's side of it.  A launch that failed
    before its flags were read has no file handler yet, so the
    ``--log-file`` on its command line is opened for the one record.
    """
    handlers = [h for h in logging.getLogger().handlers
                if isinstance(h, logging.FileHandler)]
    temporary = None
    if not handlers:
        path = _log_file_in_argv(sys.argv[1:])
        if not path:
            return
        try:
            target = Path(path).resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = logging.FileHandler(str(target), encoding="utf-8")
        except OSError:
            return
        temporary.setFormatter(logging.Formatter(_FILE_LOG_FMT))
        handlers = [temporary]
    record = log.makeRecord(log.name, level, __file__, 0, msg, args, None)
    try:
        for handler in handlers:
            if record.levelno >= handler.level:
                handler.handle(record)
    finally:
        if temporary is not None:
            temporary.close()


def _setup_file_logging(log_path: str, fmt: str) -> None:
    """Attach a file handler to the root logger and wire up crash logging.

    - Appends to *log_path* (created if missing).
    - Installs ``sys.excepthook`` so uncaught exceptions are logged to
      the file before the process dies.
    - Registers an ``atexit`` handler that logs a clean-shutdown line.

    The caller has already stamped ``%(process)d`` into the format
    string in ``main`` so records from concurrent instances writing
    to the same file can be disambiguated by PID.
    """
    path = Path(log_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)

    handler = logging.FileHandler(str(path), encoding="utf-8")
    handler.setFormatter(logging.Formatter(fmt))
    logging.getLogger().addHandler(handler)

    _flog = logging.getLogger("orchestrator2")
    _flog.info("--- log file opened: %s ---", path)

    # Log uncaught exceptions so they survive a closed terminal.
    _original_excepthook = sys.excepthook

    def _excepthook(exc_type: type, exc_value: BaseException, exc_tb: Any) -> None:
        _flog.critical(
            "Uncaught exception — process terminating",
            exc_info=(exc_type, exc_value, exc_tb),
        )
        _original_excepthook(exc_type, exc_value, exc_tb)

    sys.excepthook = _excepthook

    # A thread's, which only reaches stderr otherwise: a --detach hub's stderr
    # is the null device once it serves (_release_detach_output).
    _original_thread_hook = _threading.excepthook

    def _thread_excepthook(args: Any) -> None:
        if args.exc_type is not SystemExit:
            _flog.error("Uncaught exception in thread %s",
                        getattr(args.thread, "name", "?"),
                        exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        _original_thread_hook(args)

    _threading.excepthook = _thread_excepthook

    atexit.register(lambda: _flog.info("--- server shut down (pid %d) ---", os.getpid()))


def _stdin_is_tty() -> bool:
    """True when stdin is an interactive terminal (needed for the TUI picker).

    Guarded because ``sys.stdin`` can be ``None`` (pythonw / detached child)
    or raise on ``isatty()`` for exotic stream replacements.
    """
    try:
        return bool(sys.stdin) and sys.stdin.isatty()
    except Exception:
        return False


def _console_is_visible() -> bool:
    """True when this process owns a *visible* console window (Windows).

    A process launched by tray_minimizer has a real console (so stdin is a
    tty) but its window is hidden with SW_HIDE — drawing a full-screen TUI
    there would be invisible.  This distinguishes "usable terminal" from
    "hidden console".
    """
    if sys.platform != "win32":
        return _stdin_is_tty()
    try:
        import ctypes
        k = ctypes.windll.kernel32
        u = ctypes.windll.user32
        k.GetConsoleWindow.restype = ctypes.c_void_p
        hwnd = k.GetConsoleWindow()
        if not hwnd:
            return False
        return bool(u.IsWindowVisible(ctypes.c_void_p(hwnd)))
    except Exception:
        return False


#: The exit code of a process whose console window was closed under it,
#: STATUS_CONTROL_C_EXIT, as ``Popen.wait`` gives it (an unsigned DWORD).
_CONSOLE_CLOSED = 0xC000013A


def _run_launch_picker(mode: str, launch_cwd: str | None = None) -> dict | None:
    """Run the `--resume` / `--copy` TUI picker and return its result.

    Returns ``{"session_id": str | None, "cwd": str | None, "message": str |
    None}``, or ``None`` when no picker could run, or it crashed.
    ``session_id`` None is a picker shown and left without a choice (Esc, its
    window closed, or nothing to pick, which ``message`` says).  ``cwd`` is the picked session's working directory —
    the server adopts it because resume is cwd-scoped (the CLI only finds a
    session under its own project directory).

    The picker is ALWAYS run in a **child process** (`copy_session.py
    --pick`), never in-process — so the server process never hosts a
    full-screen Textual app whose terminal teardown could wedge the
    subsequent uvicorn startup.  On Windows:

    * if our own console is visible, the child shares it (the TUI draws in
      the current terminal);
    * if our console is hidden (tray_minimizer launch) or absent (IDE run /
      double-click), the child gets its own **fresh, visible** console via
      CREATE_NEW_CONSOLE — so the picker is always something the user can
      actually see, while the server itself stays hidden in the tray.

    The chosen id is passed back through a temp JSON file.  The child is
    given our account (``child_env``), so it lists the same one.
    """
    import subprocess
    import tempfile
    import json as _json

    if sys.platform != "win32":
        # POSIX: only a real terminal can host the TUI; run it in-process.
        if _stdin_is_tty():
            try:
                # The TUI half lives in its own module so importing the
                # discovery half never drags `textual` in — see
                # copy_session_tui's docstring.
                from copy_session_tui import pick_session_for_launch
                return pick_session_for_launch(mode, launch_cwd)
            except Exception:
                log.exception("launch picker failed")
            return None
        print(
            f"--{mode} needs an interactive terminal; run orchestrator2 from a "
            f"terminal to use the session picker.",
            file=sys.stderr,
        )
        return None

    def _read_result(path: str) -> dict | None:
        try:
            with open(path, encoding="utf-8") as f:
                data = _json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        sid = data.get("session_id")
        cwd = data.get("cwd")
        message = data.get("message")
        return {
            "session_id": sid if isinstance(sid, str) and sid else None,
            "cwd": cwd if isinstance(cwd, str) and cwd else None,
            "message": message if isinstance(message, str) and message else None,
        }

    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", delete=False, encoding="utf-8",
    )
    out_path = tmp.name
    tmp.close()

    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "copy_session.py")
    argv = [sys.executable, script, "--pick", mode, "--out", out_path]
    if launch_cwd:
        argv.extend(["--cwd", launch_cwd])

    # Share the current console when it's visible; otherwise pop a fresh,
    # visible one (the hidden/tray or no-console case).
    creationflags = 0 if _console_is_visible() else subprocess.CREATE_NEW_CONSOLE
    try:
        proc = subprocess.Popen(
            argv,
            creationflags=creationflags,
            cwd=os.path.dirname(script) or None,
            env=child_env(),
        )
        code = proc.wait()
    except Exception:
        log.exception("failed to launch picker process")
        try:
            os.unlink(out_path)
        except OSError:
            pass
        return None

    try:
        result = _read_result(out_path)
        # Its window closed with X: Windows ends the process with this code,
        # before it could answer.  The user left it, as with Esc.
        if result is None and code == _CONSOLE_CLOSED:
            return {"session_id": None, "cwd": None, "message": None}
        if result is None:
            # Its traceback, if any, was in its window, gone with it.
            log.warning("the %s picker gave no answer (exit code %s)", mode, code)
        return result
    finally:
        try:
            os.unlink(out_path)
        except OSError:
            pass


#: Where a launch that fails writes why (_report_launch_failure): beside
#: this file, unless ``ORCH2_LAUNCH_ERROR_LOG`` names another file -- as the
#: suite does for the launches it fails on purpose, so that it never touches
#: the record a real failed launch left.
LAUNCH_ERROR_LOG_ENV = "ORCH2_LAUNCH_ERROR_LOG"
LAUNCH_ERROR_LOG = Path(os.environ.get(LAUNCH_ERROR_LOG_ENV)
                        or Path(__file__).resolve().parent / "launch-error.log")

#: What a secret on the command line is written down as.
_REDACTED = "<redacted>"


def _is_secret_flag(arg: str) -> bool:
    """Whether *arg* (``--flag`` or ``--flag=value``) is ``--external-password``,
    a prefix of it, or a flag that looks meant for it: one mistyped
    (``--external-passwrd``), or a prefix, which ``--external-password-file``
    makes ambiguous, fails the launch, and is written down then.
    ``--external-password-file`` is taken too: its path is no secret, but
    hiding it costs nothing."""
    name = arg.split("=", 1)[0].lower()
    if not name.startswith("--"):
        return False
    return "passw" in name or (len(name) > len("--external-")
                               and "--external-password".startswith(name))


def _is_password_flag(arg: str) -> bool:
    """Whether *arg*, in a command line argparse accepted, is one of the
    external password's flags as argparse reads it: ``--external-password``,
    or ``--external-password-file`` or a prefix only it has, either with its
    value attached by ``=`` or not.

    Narrower than _is_secret_flag, which also takes what a failed launch may
    have meant.  Here an argument that only looks like one is another flag's
    value -- argparse takes ``-p "--password reset is broken"``, a value with
    a space -- and must stay, as must the argument after it.
    """
    name = arg.split("=", 1)[0]
    return name == "--external-password" or (
        name.startswith("--external-password-")
        and "--external-password-file".startswith(name))


def _without_password_flags(argv: list[str]) -> list[str]:
    """*argv*, a launch's command line, without the external password's
    flags and their values: the command line of a hub this one starts, who
    is given the password in its environment instead (_hand_access_over).
    Every other argument stays as it was."""
    kept: list[str] = []
    its_value = False
    for arg in argv:
        if its_value:
            its_value = False
        elif _is_password_flag(arg):
            its_value = "=" not in arg
        else:
            kept.append(arg)
    return kept


def _shown_launch(argv: list[str], text: str) -> tuple[str, str]:
    """*argv* as a command line, and *text* (what argparse said of it), as
    they may be written down -- in launch-error.log, the --log-file, a
    dialog: the external password's value replaced wherever it appears.  Any
    process on the machine can read a command line; no file should keep
    it."""
    shown: list[str] = []
    secrets: list[str] = []
    hide = False
    for arg in argv:
        if hide:
            secrets.append(arg)
            shown.append(_REDACTED)
            hide = False
        elif _is_secret_flag(arg):
            if "=" in arg:
                flag, value = arg.split("=", 1)
                secrets.append(value)
                shown.append(f"{flag}={_REDACTED}")
            else:
                shown.append(arg)
                hide = True
        else:
            shown.append(arg)
    for secret in secrets:
        if secret:
            text = text.replace(secret, _REDACTED)
    return " ".join(shown), text


def _report_launch_failure(message: str, *, dialog: bool = False) -> None:
    """Make a startup argument error visible when nothing else can be.

    ``orch2.bat`` starts the server via ``start /MIN`` + ``tray_minimizer``,
    which gives it a real console and then hides the window.  argparse writes
    "unrecognized arguments" to *that* console and exits with status 2 —
    before ``--log-file`` has even been read, so there is no log line either.
    The net effect is that a mistyped flag makes the launch do **nothing, in
    complete silence**.

    Reported 2026-09-03: ``orch2c --noresume`` (the real flag is
    ``--no-continue``) appeared to "not resume", when in fact that launch never
    started at all — the session the user ended up looking at came from a
    different launch, under an account with no session for that directory. An
    invisible failure is worse than a loud one precisely because it gets
    attributed to whatever *did* happen next.

    So: always leave a file, and pop a dialog when the console is hidden, which
    is exactly the case where stderr goes nowhere a human will look -- or when
    the caller says so (*dialog*), for a launch that meant to open a tab.
    """
    body = _record_launch_failure(message)
    if dialog or _console_is_hidden():
        _show_error_dialog("orchestrator2 — launch failed", body)


def _record_launch_failure(message: str) -> str:
    """Write *message*, why this launch could not start, to
    ``launch-error.log`` and the ``--log-file``, with its command line (its
    secrets hidden): the record _report_launch_failure leaves, and the body
    it shows."""
    command, text = _shown_launch(sys.argv, message.strip() or "Invalid command-line arguments.")
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    body = f"orchestrator2 could not start.\n\n{text}\n\nCommand line:\n  {command}"
    try:
        with open(LAUNCH_ERROR_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"--- {stamp} ---\n{body}\n\n")
    except OSError:
        pass
    # And in the --log-file, beside everything else this launch did.
    _file_log(logging.ERROR, "launch failed: %s\n    command line: %s",
              text.replace("\n", "\n    "), command)
    return body


def _tell_launch(message: str, *, dialog: bool) -> None:
    """Say *message* about this launch where it will be read: its console,
    the ``--log-file``, and a dialog if *dialog* -- for what a terminal
    picker that had a console of its own, gone with it, would have shown."""
    print(message)
    _file_log(logging.INFO, "launch: %s", message)
    if dialog:
        _show_error_dialog("orchestrator2", message)


def _stop_launch(message: str, *, dialog: bool, code: int = 2) -> NoReturn:
    """End a launch that must not go ahead, saying why on its console, in
    ``launch-error.log`` and the ``--log-file``, and in a dialog if *dialog*
    (see ``_report_launch_failure``); the process exits with *code*.  A
    restart's replacement says it to the old hub instead of in a dialog
    (_TakeOver.failed, which records it first): the old hub calls the
    restart off and tells the tab that asked, sending it to the record."""
    print(message, file=sys.stderr)
    if _takeover is not None:
        _takeover.failed(message)
    else:
        _report_launch_failure(message, dialog=dialog)
    sys.exit(code)


def _console_is_hidden() -> bool:
    """True only for the tray case: a console exists, but its window is hidden.

    Deliberately *narrower* than ``not _console_is_visible()``.  "No console at
    all" — a piped/redirected run, a test harness, CI — also has no visible
    console, but it is not a human sitting in front of a launcher, and popping
    a modal dialog there hangs the process until somebody clicks it.  (Which is
    exactly what happened the first time this was written: a piped run blocked
    forever on a MessageBox nobody was looking for.)
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        u = ctypes.windll.user32
        k.GetConsoleWindow.restype = ctypes.c_void_p
        hwnd = k.GetConsoleWindow()
        if not hwnd:
            return False                      # no console: not the tray case
        return not bool(u.IsWindowVisible(ctypes.c_void_p(hwnd)))
    except Exception:
        return False


def _show_error_dialog(title: str, body: str, timeout_ms: int = 120_000) -> None:
    """Modal error box that cannot wedge the process forever.

    Prefers ``MessageBoxTimeoutW`` (present in user32 since XP, undocumented
    but stable) so an unattended launch eventually gives up and exits instead
    of leaving an invisible process pinned on a dialog nobody sees.  None at
    all under ORCH2_NO_DIALOG (_no_window).
    """
    if _no_window():
        return
    try:
        import ctypes
        u = ctypes.windll.user32
        flags = 0x10 | 0x10000               # MB_ICONERROR | MB_SETFOREGROUND
        fn = getattr(u, "MessageBoxTimeoutW", None)
        if fn is not None:
            fn(None, body, title, flags, 0, timeout_ms)
        else:
            u.MessageBoxW(None, body, title, flags)
    except Exception:
        pass


def _no_window() -> bool:
    """Whether this process may show the user no window -- no dialog, no
    browser tab: ORCH2_NO_DIALOG, which the suite and a mutation sweep set
    for every process they start, and automation may."""
    return bool(os.environ.get("ORCH2_NO_DIALOG"))


def _open_in_browser(url: str) -> None:
    """Open *url* in the user's browser, unless no window is to be shown
    (_no_window)."""
    if not _no_window():
        webbrowser.open(url)


def _parse_args_or_report():
    """``parse_args()``, but a rejected argument does not die unseen.

    argparse's own message is still written to stderr unchanged (a visible
    console keeps behaving exactly as before); it is *also* captured so
    :func:`_report_launch_failure` can put it somewhere a hidden-console launch
    can actually be read from.  ``--help`` / ``--version`` exit 0 and are not
    failures, so they pass straight through.
    """
    buf = io.StringIO()
    try:
        with contextlib.redirect_stderr(_Tee(sys.stderr, buf)):
            return parse_args()
    except SystemExit as exc:
        if exc.code not in (0, None):
            _report_launch_failure(buf.getvalue())
        raise


class _Tee:
    """Write to two streams at once (real stderr + a capture buffer)."""

    def __init__(self, *streams):
        self._streams = streams

    def write(self, s):
        for st in self._streams:
            try:
                st.write(s)
            except Exception:
                pass
        return len(s)

    def flush(self):
        for st in self._streams:
            try:
                st.flush()
            except Exception:
                pass


def main() -> None:
    """Launch the server."""
    global config, _launch_key, _takeover

    # A --detach launch's key, which this child proves it holds to it
    # (_launch_proof) -- or a restart's, which its replacement proves it
    # holds once it serves -- and the sockets a restart's old hub or a
    # --detach launch handed over: taken out of the environment before
    # anything here starts a process that would inherit them.
    with contextlib.suppress(ValueError):
        _launch_key = bytes.fromhex(os.environ.pop(LAUNCH_KEY_ENV, "") or "") or None
    handed_over = _handed_sockets_in_env()

    # Written to a file, the null device or a pipe -- a --detach child's
    # output, a launch's redirected -- stdout's encoding is the code page's
    # (on Windows), which may lack a character printed (a session's title,
    # a --config-dir): escaped, as stderr escapes it, rather than end the
    # launch.  A --detach child's stdout and stderr share the file its
    # parent relays if it dies starting: block-buffered, stdout would land
    # after the traceback that ended it, so a notice would read as coming
    # after it.
    try:
        sys.stdout.reconfigure(errors="backslashreplace")
        if os.environ.get(DETACH_OUTPUT_ENV):
            sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass

    # Parse args early so we can get the port and store for startup().
    # Via _parse_args_or_report so a bad flag cannot fail silently under the
    # tray launcher — see _report_launch_failure.  It also takes the external
    # password's variables out of the environment, before anything here
    # starts a process that would inherit them.
    config = _parse_args_or_report()
    if config.cwd_given:
        sys.argv[:] = _with_launch_cwd(sys.argv, config.cwd)
    # A --detach launch's child (it holds its launch's key, and is no
    # restart's replacement) serves the port its launch bound, and no other:
    # that is the port the launch opens.
    detach_child = _launch_key is not None and not config.take_over
    # Served only by the processes they are handed to, which say so: a
    # restart's replacement (--take-over) and a --detach launch's child --
    # not a launch whose environment a variable was left in.
    handed_to_me = handed_over if config.take_over or detach_child else None
    # A restart's replacement handed a control channel takes the port from
    # the old hub by the hand-over (_TakeOver), and starts no CLI before
    # that hub has gone; made now, so that what stops it from here on is
    # said to the old hub, which calls the restart off.  One handed none
    # was started by a hub of before 2026-12-18, which exits whatever it
    # does: it takes the port once that hub has (_take_handed_sockets).
    if config.take_over and handed_to_me and "control" in handed_to_me:
        _takeover = _TakeOver(handed_to_me, config.port)

    # This launch's API key is the session's it opens (see HANDOVER_KEYS_ENV),
    # and a restarting hub's are the sessions' it handed over.
    config = dataclasses.replace(config, api_key=_take_launch_api_key())
    _session_api_keys.update(_take_handed_over_keys())
    notice = _env_api_key_notice(config.api_key)
    if notice:
        print(notice)

    # The account, before any CLI or session lookup: --config-dir, else the
    # CLAUDE_CONFIG_DIR inherited, which comes out of the environment here so
    # that no CLI inherits it (see account.py).  The primary session carries
    # it in its Config from now on.
    try:
        adopted = adopt_from_environment(config.config_dir)
    except ValueError as exc:
        _stop_launch(str(exc), dialog=config.open_browser)
    config = dataclasses.replace(config, config_dir=adopted)

    # Console: keep the short, PID-less format.  File: prefix every
    # record with the PID so concurrent orchestrator2 instances
    # writing to the same log file can be told apart.  Without the
    # PID, interleaved records from two processes are effectively
    # indistinguishable and bridge / dispatcher / turn diagnosis
    # becomes nearly impossible.
    console_fmt = "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
    logging.basicConfig(level=logging.INFO, format=console_fmt)

    if config.log_file:
        _setup_file_logging(config.log_file, _FILE_LOG_FMT)

    # A ⟳ Restart replacement (--take-over) joins no hub, so nothing argues
    # for checking late (see the general pre-flight below), and it checks
    # first, before the session search and its wait for the port: what it
    # lacks is said to the old hub at once, which calls the restart off.
    if config.take_over:
        _require_dependencies(dialog=config.open_browser)

    # --resume (no id) / --copy: show the full-screen terminal picker so the
    # user can choose a project + session to resume (or copy in from another
    # account) before the server starts, in the account adopted just above.
    # _run_launch_picker draws the TUI in
    # this terminal when we have one, or pops a fresh console window when we
    # don't (IDE run / hidden launcher).  In --detach the *parent* runs here
    # and passes the resolved id to the child via argv below.  The headless
    # --detach child skips this (its resume id is already concrete).
    picker_mode = _launch_picker_mode(config)
    if picker_mode:
        # The picker gets a console of its own when ours is not visible
        # (_run_launch_picker); what it would have said is then said here
        # in a dialog, its console having closed with it.
        own_console = not _console_is_visible()
        result = _run_launch_picker(picker_mode, config.cwd)
        chosen = result.get("session_id") if isinstance(result, dict) else None
        chosen_cwd = result.get("cwd") if isinstance(result, dict) else None
        if chosen:
            config = dataclasses.replace(config, resume=chosen, copy=False)
            # Resume is cwd-scoped: adopt the picked session's own working
            # directory so the CLI finds it (a session picked from another
            # project — or a just-copied one — lives under that project's
            # slug, not the launch cwd's).  Only if the dir still exists.
            if chosen_cwd and os.path.isdir(chosen_cwd):
                config = dataclasses.replace(
                    config, cwd=str(Path(chosen_cwd).resolve())
                )
        elif config.copy:
            # Copy cancelled, declined ("open it now?" → No), or copied into a
            # different account (unresumable here).  In every case nothing was
            # chosen to open, so start a FRESH empty session rather than
            # silently auto-continuing the launch cwd's most-recent session
            # (which is unrelated to the copy the user was doing).  A copy
            # that failed says so, its own console being gone.
            if isinstance(result, dict) and result.get("message"):
                _tell_launch(result["message"], dialog=own_console)
            config = dataclasses.replace(
                config, copy=False, resume=None, no_continue=True
            )
        elif result is not None:
            # A resume picker shown and left with Esc (or its window closed),
            # or with nothing to pick: the launch was for opening a session,
            # so it ends here, with nothing started.  Any other picker would
            # show the list the user has just left.
            if result.get("message"):
                _tell_launch(result["message"], dialog=own_console)
            else:
                print("No session was picked, so nothing was started.")
                _file_log(logging.INFO, "launch: no session was picked")
            sys.exit(0)
        else:
            # No terminal picker could run at all: the in-browser one is left,
            # and a --detach child must go straight to it.
            _tell_launch("The terminal session picker could not run, so it opens "
                         "in the browser instead.", dialog=False)
            config = dataclasses.replace(config, browser_picker=True)

    # --- Settle --resume before anything is started or joined --------------
    # A title that names no session here, or several, used to reach the CLI
    # unresolved: the launch "joined" the hub with a session that could never
    # connect, and said so only in a tab nobody had opened.  See
    # _settle_launch_resume.
    config, _note, _err = _settle_launch_resume(config)
    if _err:
        # A launch that meant to open a tab gets a dialog too: no tab is
        # coming, and its console may close before anyone reads it.
        _stop_launch(_err, dialog=config.open_browser)
    if _note:
        print(_note)
    # The session may be on another account: the hub works in it, as above.
    set_hub_account(config.config_dir)
    # What a launch that joins a hub sends as its account: by name, the
    # default as ~/.claude, since the hub may work in another one.
    join_account = config.config_dir or str(default_dir())

    # --- The port, and central-hub reuse ------------------------------------
    # A launch that starts a hub binds its port before anything else.  Bound,
    # nothing holds the port, so no hub is there to join: the socket is the
    # one this launch serves (or a --detach launch hands its child), kept
    # from here on so that no other program can take the port first, and no
    # hub is looked for: the look would take a second there, as Windows
    # refuses a connect to a port nothing listens on only after about 2 s
    # (_probe_hub).  With --port 0 the Config takes the port the system
    # picked, and a system with none to pick fails the launch at once:
    # nothing will come up on "port 0" to join, nor let it go.
    #
    # Held, the launch looks for an orchestrator2 hub serving there and
    # joins it -- opens the launched session there and points a browser at
    # it -- instead of starting a second, independent server.  Different
    # accounts are fine: each session spawns its own bridge subprocess in the
    # launcher's account, sent by name (the default as ~/.claude).  Not
    # joined, the port is waited on, refused or moved off (_port_for_launch).
    # --standalone and the in-browser resume picker join no hub.  Before
    # --detach, so that a hub short-circuits the spawn.
    #
    # Neither binds nor looks: a restart's replacement (config.take_over),
    # whose whole job is to take the port over from the old hub, which
    # serves it until this one is ready -- joined as a hub session there, it
    # would exit 0, and the old hub would call the restart off -- and a
    # --detach launch's child, whose launch bound the port for it: what
    # answers there now is itself.  Each serves the port it was started for
    # (below).
    #
    # A --detach launch signs in first, blocking, in this visible terminal,
    # so that the headless child it starts is signed in and pops no login
    # window of its own (it skips this, with --skip-auto-login) -- before
    # its port is bound: held through a sign-in, minutes, with nothing
    # serving it, the port would turn another launch away meanwhile to wait
    # on a hub that never answers, and then start a second one elsewhere.
    # Not signed in, it looks for a hub on its port first, and joins one
    # there -- which signs the session in -- rather than wait minutes in its
    # terminal on a sign-in a hub would not need: the look's second is
    # nothing beside them.  A hub found there that could not open the
    # session is not looked for again after the sign-in, but left for
    # _port_for_launch.
    sock: _socket.socket | None = None
    hub = None
    if not config.take_over and not detach_child:
        joins = not config.standalone and config.resume != _PICKER_SENTINEL
        if config.detach:
            def join_first() -> None:
                nonlocal hub
                hub = _look_and_join(config, join_account)

            _ensure_logged_in(block=True, api_key=config.api_key,
                              before_login=join_first if joins and config.port else None)
        if not hub:
            try:
                sock, actual = _bind_port("0.0.0.0", config.port)
                config = dataclasses.replace(config, port=actual)
            except PortUnavailable:
                if config.port == 0:
                    raise
            if sock is None and joins:
                hub = _look_and_join(config, join_account)

    # A server of this launch's own opens the session the hub would have, and
    # under this launch's name, so the hub's refusal to rename a session the
    # launch did not choose applies here too (_rename_refusal).
    if (config.agent_name and not config.resume and not config.no_continue
            and not config.start_fresh):
        _sid = _session_to_open(None, config.cwd, config.config_dir,
                                continue_recent=True)
        _disk = _disk_names(_sid, config.config_dir) if _sid else None
        if _disk is not None:
            _refusal = _rename_refusal(_sid, _goes_by(_disk), config.agent_name,
                                       cwd=config.cwd)
            if _refusal:
                _stop_launch(_refusal, dialog=config.open_browser)
        # The server opens the session that was checked, not whichever one is
        # most recent by the time it starts (or its --detach child does).
        if _sid:
            config = dataclasses.replace(config, resume=_sid)

    # A --detach launch signed in before its bind, above; any other launch
    # signs in without blocking: the login window opens and startup goes
    # on, and the worker's connect-retry succeeds once the credentials
    # appear.
    if config.detach:
        # The child logs these too, but nobody sees its console.
        for note in _external_auth_notes(config):
            print(note, file=sys.stderr)
    elif not config.skip_auto_login:
        _ensure_logged_in(block=False, api_key=config.api_key)

    # The socket this server serves, bound by this process before uvicorn
    # starts, so the actual port is known for --open and the startup message
    # -- or, in a --detach launch, before its headless child starts, which is
    # handed it.  A launch that starts a hub bound its port above, or found
    # it held, and here waits for it, refuses it or moves off it
    # (_port_for_launch).  A restart child (--take-over) and a --detach
    # launch's child serve the sockets they were handed, so the port is
    # never free for another program to take (_take_handed_sockets) -- a
    # restart's once the old hub has stopped accepting (_TakeOver), or, the
    # old hub being of before the hand-over, once it has exited; failing
    # that, a restart child of such a hub retries the same port while it
    # finishes exiting, so the browser can reload in place, and a --detach
    # launch's child binds that port again or stops.  A restart child has
    # pre-flighted already, before anything slow (see after the log setup).
    handed = (_take_handed_sockets(handed_to_me, config.port)
              if handed_to_me and _takeover is None else None)
    if _takeover is not None:
        sock = None         # the old hub's until this one is ready (lifespan)
    elif handed:
        sock = handed[0]
    elif config.take_over or detach_child:
        # The port this server was started for, and no other: a restart's
        # replacement, the old hub's -- tabs reload there, and whoever comes
        # from elsewhere comes back there -- riding out the old one's exit;
        # a --detach launch's child, its launch's, which that launch opens.
        # Held, it stops, saying why: a hub elsewhere is one nobody finds,
        # and one joined there exits as if this had failed to start.
        try:
            sock, _bound = _bind_port("0.0.0.0", config.port,
                                      wait_secs=20.0 if config.take_over else 0.0)
        except PortUnavailable:
            busy = _how_busy(_port_holder(config.port))
            _stop_launch(
                f"Port {config.port}, which this server's --detach launch bound for "
                f"it, is {busy}, so it does not start: the launch opens that port "
                "and no other. Run the launch again." if detach_child else
                f"Port {config.port}, which this server was started to take over in "
                f"a restart, is {busy}, so it does not start: a restart never moves "
                "the hub to another port, where nobody who reaches it by this one "
                "would find it.", dialog=False, code=1)
    elif sock is None:
        # Held at the launch's bind: joined, refused or moved (_port_for_launch).
        sock, config = _port_for_launch(config, hub, join_account)
    actual_port = config.port

    # --detach: everything validated here (errors visible in the terminal),
    # the port bound, then the headless child started and handed it.
    if config.detach:
        # [::1]'s beside it, where a browser opening localhost tries first;
        # one another program holds is said here, in this visible terminal.
        # Both listen from their bind: what arrives before the child serves
        # waits in the backlog.
        socks = tuple(_the_ports_sockets(actual_port, sock))
        child_argv = _detach_child_argv(sys.argv, config, actual_port)

        import subprocess
        import tempfile

        # Send child stderr to a temp file so we can check for
        # immediate crashes without broken-pipe issues.
        err_file = tempfile.NamedTemporaryFile(
            mode="w", suffix=".log", delete=False,
        )
        err_path = err_file.name

        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            # CREATE_NO_WINDOW gives the child a hidden console that
            # the Claude CLI subprocess inherits (no blank terminal).
            # CREATE_NEW_PROCESS_GROUP prevents Ctrl+C from the parent
            # console propagating to the child.
            # Do NOT combine with DETACHED_PROCESS — they conflict and
            # cause the CLI to allocate a visible console then crash.
            kwargs["creationflags"] = (
                subprocess.CREATE_NO_WINDOW
                | subprocess.CREATE_NEW_PROCESS_GROUP
            )
        else:
            kwargs["start_new_session"] = True

        # Both streams: a child that says why it is stopping on stdout is as
        # worth relaying as one that says so on stderr.
        child_env_vars = _detach_child_env(config)
        child_env_vars[DETACH_OUTPUT_ENV] = err_path
        # What the child proves it holds, so that the browser is opened at
        # it and nowhere else (_detached_child_serving).
        launch_key = secrets.token_bytes(_SECRET_BYTES)
        child_env_vars[LAUNCH_KEY_ENV] = launch_key.hex()
        # The port is never let go: the child inherits this launch's sockets
        # and serves them at once, binding none of its own, so no other
        # program can take the port between the two -- or, where they cannot
        # be handed over, binds that port itself (_start_handing_over).
        try:
            proc = _start_handing_over(
                child_argv, child_env_vars, socks,
                what="launch: the headless server",
                stdin=subprocess.DEVNULL,
                stdout=err_file,
                stderr=subprocess.STDOUT,
                close_fds=True,
                **kwargs,
            )
        except Exception as exc:
            # Not started even without the sockets: a failed start like any
            # other, and no file left for output nothing will write.
            err_file.close()
            with contextlib.suppress(OSError):
                os.unlink(err_path)
            for s in socks:
                s.close()
            _stop_launch(f"Failed to start: the headless server could not be started "
                         f"({exc}).", dialog=config.open_browser, code=1)
        err_file.close()
        for s in socks:
            s.close()       # the child's now, or its to bind again

        # Poll until the child is actually serving HTTP, then open the browser
        # immediately — rather than sleeping a fixed 2s and hoping.  This opens
        # the tab the instant the child's splash answers (usually well under a
        # second once imports finish) and still catches an early crash.  The
        # SDK connect happens *after* the child starts serving, so the page
        # loads right away and shows a "connecting…" status while it finishes.
        # The last look is one begun once the wait is over (_tries): this
        # launch may be held up past it, its child serving by then.  A child
        # that ended during that look ended before serving: it is asked once
        # more after it, so as not to be called slow.
        waited = _DETACH_START_WAIT
        open_at = None
        for _ in _tries(waited, pause=0.1):
            if proc.poll() is not None:
                break
            open_at = _detached_child_serving(actual_port, launch_key)
            if open_at:
                break
        rc = None if open_at else proc.poll()
        if rc is not None:
            try:
                err = Path(err_path).read_text(errors="replace").strip()
            except OSError:     # it got as far as serving and released it
                err = ""
            # Its command line holds this one's flags: what it said of
            # them is written down as _report_launch_failure writes them.
            err = _shown_launch(sys.argv, err)[1]
            print(f"Failed to start (exit {rc}):", file=sys.stderr)
            if err:
                for line in err.splitlines()[-20:]:
                    print(f"  {line}", file=sys.stderr)
            # The child may have died before opening the log itself.
            _file_log(logging.ERROR, "launch: the headless server (pid %d) "
                      "exited with %s while starting; its last output:%s",
                      proc.pid, rc, "".join(
                          f"\n    {line}" for line in err.splitlines()[-20:])
                      or " none")
            with contextlib.suppress(OSError):
                os.unlink(err_path)
            sys.exit(rc or 1)

        # Serving → open the browser from the parent (which has a visible
        # console), where the child says to (_browser_host).  The child's
        # CREATE_NO_WINDOW environment makes webbrowser.open() unreliable on
        # Windows.  Not serving by the deadline, the child alive and the port
        # its own, it is slow or stuck: said, at an address no other program
        # can hold, opening nothing.
        _file_log(logging.INFO if open_at else logging.WARNING,
                  "launch: started a headless server, pid %d, on port %d%s",
                  proc.pid, actual_port,
                  "" if open_at else f", which was not serving after {waited:.0f} s")
        url = f"http://{open_at or '127.0.0.1'}:{actual_port}"
        if not open_at:
            print(f"orchestrator2 is starting (pid {proc.pid}) on port {actual_port}, "
                  f"but has not proved it is serving there within {waited:.0f} s, so "
                  f"no browser was opened. If it is only slow, it will be at {url}; "
                  "its --log-file says more.")
        else:
            print(f"orchestrator2 launched on {url}")
        if open_at and config.open_browser:
            # Attach straight to the just-launched primary session (bare URLs
            # now land in the lobby).  ``default`` resolves to the hub primary.
            _open_in_browser(f"{url}/?rid=default&t={int(time.time())}")

        sys.exit(0)

    # Pre-flight the heavy dependencies HERE — after every path that exits
    # without serving (the hub join above, --detach, and the port-in-use
    # re-join), and before the splash pre-server thread starts.  Joining a hub
    # needs none of these (see the lazy-import NOTE at the top of this file),
    # so checking earlier would reject launches that would have worked; and
    # checking later would leave a splash page listening on a bound socket
    # while the real import dies with a traceback behind it.
    if not config.take_over:
        _require_dependencies(dialog=config.open_browser)
    _prepare_agent_comms_env()

    if _takeover is not None:
        # A restart's replacement accepts nothing until the old hub has
        # stopped (_TakeOver.take, from the lifespan): no splash, and the
        # sockets it is to serve only checked now.
        try:
            serving = _takeover.prepare()
        except OSError as exc:
            _stop_launch(f"The sockets the old hub handed over could not be taken "
                         f"({exc}), so this server does not start.", dialog=False, code=1)
        _serve_with_uvicorn(serving, actual_port, splash=None)
        return

    # And [::1] beside it, where a browser opening localhost tries first;
    # without it -- another program holding it already, or no IPv6 to bind
    # -- the hub is said and opened at 127.0.0.1 instead, by this launch and
    # every one that opens a browser at it (_browser_host).  Before the
    # splash, which says it too.  A restart's old hub handed it over, if it
    # had it.
    more_socks = tuple(_the_ports_sockets(actual_port, sock,
                                          20.0 if config.take_over else 0.0,
                                          six=handed[1] if handed else None)[1:])
    url = f"http://{_browser_host}:{actual_port}"
    msg = f"orchestrator2 starting on {url}"
    if config.config_dir:
        msg += f"  (config-dir: {config.config_dir})"
    print(msg)

    # Instant-startup splash.  fastapi/uvicorn take ~1.5s+ to import and build
    # (occasionally much longer under Windows process-launch overhead); binding
    # a port is instant, but the browser can't be pointed at it until *something*
    # answers there.  So we spin up a stdlib pre-server on the already-bound,
    # listening socket (answering in ~0.3s), open the browser at it
    # immediately, and load the heavy stack on this thread meanwhile.  The
    # pre-server shows a "starting…" splash whose JS polls /api/ready; once we
    # hand the (still listening) socket to uvicorn, that poll returns 200 and
    # the page redirects to the real UI.  This makes the tab appear
    # near-instantly instead of after the framework import, and eliminates the
    # "can't connect" race entirely.
    _splash_stop = _threading.Event()
    _splash_ready = _threading.Event()
    _splash_thread = _threading.Thread(
        target=_serve_splash_until, args=(sock, _splash_stop, _splash_ready, more_socks),
        name="splash-preserver", daemon=True,
    )
    _splash_thread.start()
    # Ensure the socket is listening first.  A --detach parent stops reading
    # our output once the splash answers; one that never answered leaves the
    # parent waiting on that output, so it is kept.
    if _splash_ready.wait(timeout=5):
        _release_detach_output()

    if config.open_browser:
        # Cache-buster forces a fresh navigation instead of re-focusing a stale
        # tab with the same URL.  Attach straight to the primary session
        # (``default`` sentinel) since bare URLs now land in the lobby.
        _open_in_browser(f"{url}/?rid=default&t={int(time.time())}")

    _serve_with_uvicorn([sock, *more_socks], actual_port,
                        splash=(_splash_stop, _splash_thread))


def _serve_with_uvicorn(serving: list[_socket.socket], port: int,
                        splash: tuple[Any, Any] | None) -> None:
    """Build the app and serve *serving*, the hub's listening sockets on
    *port*, with uvicorn, until the hub stops.  *splash*: the startup
    splash's stop event and thread, which hands the sockets over first; a
    restart's replacement has none, as it accepts nothing until it has
    taken the port, in its lifespan (_TakeOver)."""
    global _uvicorn_server, _listening
    # Build the FastAPI app now (imports fastapi lazily) — only the serving
    # process pays this cost; the --detach parent returned long ago.  This is
    # the slow part the splash is covering for.
    import uvicorn
    fastapi_app = build_app()

    # Disable WebSocket keepalive pings.  The default (20s ping, 20s
    # timeout) is far too aggressive for a localhost server under heavy
    # CPU/IO load — the browser can't respond in time, the connection
    # drops, and auto-shutdown fires.  Keepalive pings exist to detect
    # dead connections through NATs/proxies; localhost doesn't need them.
    #
    # asyncio's own loop, never uvloop, which uvicorn takes wherever it is
    # installed (uvicorn[standard], which fastapi[standard] brings): a ⟳
    # Restart stops and starts accepting through asyncio's servers
    # (_stop_accepting, _accept_again), and uvloop's have no protocol
    # factory to start again with, so no restart there could go through.
    uvi_config = uvicorn.Config(
        fastapi_app, host="0.0.0.0", port=port, log_level="info",
        ws_ping_interval=None, ws_ping_timeout=None, loop="asyncio",
    )
    # uvicorn's config (applied just above) gives its "uvicorn" logger a
    # console handler of its own and stops it propagating, so its errors --
    # an ASGI app's traceback among them -- never reached the --log-file.
    uvicorn_log = logging.getLogger("uvicorn")
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.FileHandler):
            uvicorn_log.addHandler(handler)
    logging.getLogger("uvicorn.access").addFilter(_hide_passwords)
    server = uvicorn.Server(uvi_config)
    _stop_the_restart_on_exit_signal(server)
    # What a ⟳ Restart stops accepting on, and accepts on again if it is
    # called off (_stop_accepting, _accept_again).
    _uvicorn_server = server

    # Stop the splash pre-server and hand the still-listening socket to uvicorn.
    # Any connection that arrived during this handoff is queued in the kernel
    # backlog and gets served by uvicorn, so nothing is refused; one the
    # splash accepted before is still the splash's to answer, on its own
    # thread (_serve_splash_until), so the join waits for none of them, and
    # what it asks now is sent back to ask uvicorn (_answer_as_splash).
    if splash is not None:
        stop, thread = splash
        stop.set()
        thread.join(timeout=5)

    # What a ⟳ Restart hands its replacement (_restart_in_place); a
    # replacement's, once it has taken the port (_TakeOver.take).
    if _takeover is None:
        _listening = tuple(serving)
    server.run(sockets=serving)


if __name__ == "__main__":
    main()
