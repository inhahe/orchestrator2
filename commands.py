"""Slash command parser and dispatcher.

Ports ``classify()`` and the immediate-command dispatch table from the
original orchestrator, adapted for the web: commands return structured
``CommandResult`` dicts instead of printing ANSI to stdout.
"""

from __future__ import annotations

import asyncio
import subprocess
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from config import (
    BELL_EVENT_NAMES,
    EFFORT_CHOICES,
    SLASH_COMMANDS,
    Config,
    bell_spec,
    compaction_env,
    get_known_models,
    model_cache_age,
    model_list_source,
)
from state import (
    State,
    api_key_source_name,
    billed_to_api_key,
    give_setting,
    session_compaction,
    set_session_option,
    state_to_status_dict,
)
from session import (
    read_session_title,
    render_session_markdown,
    keep_own_compaction,
    keep_own_settings,
    write_session_title,
)
import auth
from account import child_env


# ---------------------------------------------------------------------------
# Command result dataclass
# ---------------------------------------------------------------------------

@dataclass
class CommandResult:
    """Structured response from executing a slash command."""

    # What to render in the frontend.
    messages: list[dict[str, Any]] = field(default_factory=list)

    # Partial state update to send as ``status_update`` WS message.
    state_updates: dict[str, Any] | None = None

    # If True, ``forward_payload`` should be queued as a turn prompt.
    forward_to_sdk: bool = False
    forward_payload: str | None = None

    # Set when an interactive login flow (browser OAuth) was just launched: its
    # method, "claudeai" or "console" (``auth.LOGIN_METHODS``).  The caller
    # watches for its async completion, then refreshes the account info /
    # status bar.  Set by ``_cmd_login``.
    login_launched: str | None = None

    # State attributes to set, and to what: how a handler that runs off the
    # event loop (``_off_loop``) changes state, since it may not write it
    # itself.  Applied on the loop once the handler has returned.
    state_writes: dict[str, Any] = field(default_factory=dict)


def _msg(text: str, *, level: str = "info") -> dict[str, Any]:
    """Helper: build a simple system message dict."""
    return {"type": "system_msg", "subtype": level, "data": {"message": text}}


def _data_msg(data: Any, *, label: str = "data") -> dict[str, Any]:
    """Helper: build a data-carrying system message."""
    return {"type": "command_data", "label": label, "data": data}


# ---------------------------------------------------------------------------
# classify() — command parser
# ---------------------------------------------------------------------------

# Read-only graphify subcommands that run directly against an existing
# graphify-out/graph.json — fast, deterministic, no LLM turn.  Anything else
# after ``/graphify`` is treated as a build request routed to the SDK skill.
_GRAPHIFY_CLI_SUBCOMMANDS = frozenset({"explain", "path", "diagnose"})


def classify(line: str) -> tuple[str, str]:
    """Parse a line of user input into ``(kind, payload)``.

    Returns one of:
    - ``("message", text)`` — plain user message for Claude
    - ``("empty", "")`` — blank input
    - ``("error", reason)`` — parse error
    - ``(command_kind, payload)`` — a slash command
    """
    s = line.strip()
    if not s:
        return "empty", ""
    if not s.startswith("/"):
        return "message", s

    parts = s[1:].split(None, 1)
    if not parts:
        return "error", "empty slash command (try /help)"
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd in ("i", "interrupt"):
        return "interrupt", ""
    if cmd in ("q", "quit", "exit"):
        return "quit", ""
    if cmd in ("quit!", "exit!", "q!"):
        return "force-quit", ""
    if cmd == "compact":
        return "compact", ""
    if cmd == "status":
        return "status", ""
    if cmd == "debug":
        return "debug", ""
    if cmd == "help":
        return "help", ""

    if cmd == "effort":
        if not arg:
            return "effort-show", ""
        val = arg.lower()
        if len(val.split()) == 1:
            return "effort", val
        return "error", "effort takes one level, e.g. " + ", ".join(EFFORT_CHOICES)

    if cmd in ("model", "models"):
        return ("model", arg) if arg else ("model-show", "")

    if cmd == "rename":
        return "rename", arg

    if cmd == "thinking":
        val = arg.lower()
        if val in ("on", "true", "1", "yes", "enable"):
            return "thinking", "on"
        if val in ("off", "false", "0", "no", "disable"):
            return "thinking", "off"
        if val in ("", "toggle"):
            return "thinking", ""
        return "error", "usage: /thinking [on|off|toggle]"

    if cmd == "export":
        return "export", arg
    if cmd == "btw":
        if not arg:
            return "error", "usage: /btw <question>"
        return "btw", arg
    if cmd in ("show-thinking", "showthinking"):
        return "show-thinking", arg
    if cmd in ("collapse", "collapse-tools"):
        return "collapse", arg
    if cmd in ("collapse-threshold",):
        return "collapse-threshold", arg
    if cmd == "bg-agent-messages":
        return "bg-agent-messages", arg
    if cmd == "verbatim-agent-reports":
        return "verbatim-agent-reports", arg
    if cmd in ("autocompact", "auto-compact"):
        return "autocompact", arg
    if cmd in ("max-context", "maxcontext", "max-ctx"):
        return "max-context", arg
    if cmd == "recycle":
        # ``now`` is the only form that needs the SDK, so it is the only one
        # that gets queued for the worker; the rest are settings/reporting and
        # answer immediately.
        if arg.strip().lower() in ("now", "!"):
            return "recycle", ""
        return "recycle-show", arg
    if cmd == "bell":
        return "bell", arg
    if cmd == "mcp":
        return "mcp", arg
    if cmd == "queue":
        return "queue", arg
    if cmd == "loop":
        # Needs the *bridge* (the wakeup timer lives there, not on State), so
        # unlike /queue it is handled in server.py rather than by the immediate
        # dispatch table below.
        return "loop", arg
    if cmd == "resume-after-limit":
        # The bridge's too: it arms or cancels the resume.
        return "resume-after-limit", arg
    if cmd == "graphify":
        sub = arg.split(None, 1)[0].lower() if arg.strip() else ""
        if sub in _GRAPHIFY_CLI_SUBCOMMANDS:
            return "graphify-cli", arg
        return "graphify", arg
    if cmd == "history":
        return "history", arg
    if cmd == "clear":
        return "clear-context", ""
    if cmd == "cls":
        return "clear-screen", ""
    if cmd == "cost":
        return "status", ""
    if cmd == "usage":
        # Plan limits -- a network fetch, so handled in server.py (like /mcp)
        # rather than by the synchronous immediate dispatch table below.
        return "usage", ""
    if cmd == "apikey":
        # The session's own API key lives in its runtime's Config, which only
        # server.py can replace.
        return "apikey", arg
    if cmd == "cwd":
        if arg:
            return "switch-cwd", arg
        return "status", ""
    if cmd == "login":
        return "login", arg
    if cmd == "logout":
        return "logout", ""
    if cmd == "sign-out-all":
        return "sign-out-all", ""
    if cmd in ("connect", "reconnect"):
        return "connect", ""
    if cmd == "resume":
        return ("resume", arg) if arg else ("resume-pick", "")

    return "error", f"unknown command /{cmd} (try /help)"


# ---------------------------------------------------------------------------
# Immediate commands — execute synchronously, return result
# ---------------------------------------------------------------------------

# Map of kind → handler function name (on this module).
_IMMEDIATE_HANDLERS: dict[str, str] = {
    "status":          "_cmd_status",
    "help":            "_cmd_help",
    "debug":           "_cmd_debug",
    "clear-screen":    "_cmd_clear_screen",
    "rename":          "_cmd_rename",
    "show-thinking":   "_cmd_show_thinking",
    "collapse":        "_cmd_collapse",
    "collapse-threshold": "_cmd_collapse_threshold",
    "bg-agent-messages": "_cmd_bg_agent_messages",
    "verbatim-agent-reports": "_cmd_verbatim_agent_reports",
    "autocompact":     "_cmd_autocompact",
    "max-context":     "_cmd_max_context",
    "recycle-show":    "_cmd_recycle_show",
    "bell":            "_cmd_bell",
    "queue":           "_cmd_queue",
    "effort-show":     "_cmd_effort_show",
    "model-show":      "_cmd_model_show",
    "login":           "_cmd_login",
    "logout":          "_cmd_logout",
    "sign-out-all":    "_cmd_sign_out_all",
}


def try_immediate_command(
    kind: str,
    payload: str,
    state: State,
    config: Config,
) -> CommandResult | None:
    """Execute an immediate command if ``kind`` matches.

    Returns ``None`` if this is not an immediate command (should be
    queued for the SDK worker instead).
    """
    handler = _handler_for(kind)
    if handler is None:
        return None
    return _apply_writes(handler(payload, state, config), state)


async def run_immediate_command(
    kind: str,
    payload: str,
    state: State,
    config: Config,
) -> CommandResult | None:
    """``try_immediate_command``, with the ``_off_loop`` handlers run in a
    worker thread so the hub's other sessions keep running meanwhile."""
    handler = _handler_for(kind)
    if handler is None or not getattr(handler, "off_loop", False):
        return try_immediate_command(kind, payload, state, config)
    sid = state.session_id
    result = await asyncio.to_thread(handler, payload, state, config)
    if result is not None and sid is not None and state.session_id != sid:
        # The session changed while it ran (a /clear or /resume from another
        # tab): what it would change, or tell the CLI, was for the old one.
        result.state_writes = {}
        result.forward_to_sdk = False
        result.forward_payload = None
    return _apply_writes(result, state)


def _handler_for(kind: str):
    """The handler of immediate command *kind*, or None if it is not one."""
    name = _IMMEDIATE_HANDLERS.get(kind)
    return None if name is None else globals()[name]


def _apply_writes(result: CommandResult | None,
                  state: State) -> CommandResult | None:
    """Make *result*'s ``state_writes``; returns *result*.

    Each must name an attribute *state* already has: a misspelt one would
    otherwise add a new attribute and leave the real one as it was.  A
    title set is counted (``State.session_title_gen``).
    """
    if result is not None:
        for name, value in result.state_writes.items():
            if not hasattr(state, name):
                raise AttributeError(f"state_writes names {name!r}, "
                                     "which State does not have")
            setattr(state, name, value)
        if "session_title" in result.state_writes:
            state.session_title_gen += 1
    return result


def _off_loop(handler):
    """Mark *handler* as one that waits on I/O: a ``claude auth`` subprocess,
    or a scan of a whole transcript, seconds on a large one.  On the event
    loop it would stall every session on the hub meanwhile, so
    ``run_immediate_command`` runs it in a worker thread.  It may read state
    but never write it: what it changes goes in its ``state_writes``."""
    handler.off_loop = True
    return handler


def get_command_completions() -> list[str]:
    """Return all slash command names for tab-complete."""
    return sorted(SLASH_COMMANDS)


# ---------------------------------------------------------------------------
# Individual command handlers
# ---------------------------------------------------------------------------

def _cmd_help(_payload: str, _state: State, _config: Config) -> CommandResult:
    rows: list[tuple[str, str]] = [
        ("/help",                        "this help"),
        ("/status, /cost",               "session info, cost, usage"),
        ("/usage",                       "plan limits: how much of the 5-hour and weekly limits is used, and when they reset"),
        ("/cwd [path]",                  "show or switch working directory"),
        ("/clear",                       "start a fresh session (wipes context)"),
        ("/cls",                         "clear the output area"),
        ("/history [N]",                 "replay session history (last N records)"),
        ("/interrupt, /i",               "stop the current turn"),
        ("/effort <level>",              f"e.g. {', '.join(EFFORT_CHOICES)}"),
        ("/thinking [on|off|toggle]",    "enable/disable extended thinking"),
        ("/show-thinking [on|off]",      "expand thinking blocks by default"),
        ("/model [name]",                "show/set model; no arg lists available"),
        ("/login [force|console]",       "sign in to your Claude account (force = re-auth even if it thinks you're signed in; console = an Anthropic Console account, billed per token to an API key)"),
        ("/logout",                      "sign out of your Claude account"),
        ("/apikey [off]",                "whether this session has its own API key (a launch's ANTHROPIC_API_KEY); off = drop it"),
        ("/sign-out-all",                "sign out every browser that signed in to this hub with its password"),
        ("/connect",                     "reconnect (revives a dropped browser socket, or the SDK)"),
        ("/resume [id|title]",           "resume a session (or open picker)"),
        ("/rename <name>",               "set the session title -- also the name other sessions address it by"),
        ("/move [path]",                 "move this session to another account and/or directory (the original is stopped)"),
        ("/export [path]",               "save conversation as markdown"),
        ("/btw <question>",              "side question, answered in a fork"),
        ("/graphify [path] [flags]",     "build a knowledge graph (graphify)"),
        ("/graphify explain <node>",     "explain a graph node (instant, no turn)"),
        ("/graphify path <A> <B>",       "shortest path between two nodes"),
        ("/graphify diagnose",           "report multigraph edge-collapse risk"),
        ("/collapse [on|off]",           "toggle collapsing of repeated blocks"),
        ("/collapse-threshold N",        "blocks shown before collapsing"),
        ("/bg-agent-messages [on|off]",  "show what each background agent says in its row of the background panel"),
        ("/verbatim-agent-reports [on|off]", "show each background agent's report in the chat, word for word"),
        ("/autocompact [on|off|N]",      "auto-compact threshold"),
        ("/max-context [off|N]",         "cap context tokens"),
        ("/loop [off|on|<seconds>]",     "show/stop/arm the self-paced wakeup loop"),
        ("/resume-after-limit [on|off]", "carry on by itself once a usage limit that stopped it resets"),
        ("/recycle [now|off|<GiB>]",     "swap the CLI subprocess for a fresh one (reclaims its memory leak)"),
        ("/bell ...",                    "ring on these events (see /bell for details)"),
        ("/mcp [auth|reconnect|enable|disable <server>]", "list/manage MCP servers; auth signs one in"),
        ("/mcp callback [server] <address>", "finish an MCP sign-in from another device"),
        ("/queue [N|send|drop N|clear]", "manage queued prompts"),
        ("/quit, /exit",                 "graceful exit"),
        ("/quit!, /exit!",                "force exit"),
    ]
    # Pick a uniform left-column width that accommodates the widest entry
    # plus a small gutter.  Guarantees the description column is aligned
    # in any monospace font (ligature-free or otherwise).
    cmd_w = max(len(cmd) for cmd, _ in rows) + 2
    lines = ["Commands:"]
    for cmd, desc in rows:
        lines.append(f"  {cmd:<{cmd_w}}{desc}")
    lines.extend([
        "",
        "Input: Enter submits.  Shift+Enter for newline.  Ctrl+C: interrupt/clear.",
        "       Ctrl+Up/Down: prompt history.",
    ])
    return CommandResult(messages=[{
        "type": "modal",
        "title": "Help",
        "content": "\n".join(lines),
    }])


def _cmd_status(_payload: str, state: State, config: Config) -> CommandResult:
    status = state_to_status_dict(state, config)
    lan = getattr(hub_external_access, "lan_trust", "on")
    info = {
        "session_id": state.session_id,
        "session_title": state.session_title or "(unnamed)",
        "cwd": str(Path(config.cwd).resolve()),
        "turns": state.turns,
        "context_tokens": state.context_tokens,
        "cost": f"${state.total_cost_usd:.4f}",
        "spent_on_api_keys": f"${state.key_cost_usd:.4f}",
        "billing": _billing_summary(state),
        "effort": state.effort or "auto",
        "model": state.model or state.active_model or "(auto)",
        "thinking": "on" if state.thinking_enabled else "off",
        "last_result": state.last_result_subtype,
        "last_usage": state.last_usage,
        # Whether this hub is reachable from outside the LAN, and if not, how to
        # make it so.  Surfaced here because /status is where people actually
        # look; --help only helps someone who already suspects the flag exists.
        "external_access": _external_access_summary(),
        # Said only when on: most hubs never see a Tailscale address.
        **({"tailscale": "trusted: a Tailscale address reaching this "
                         "machine's own needs no password"}
           if getattr(hub_external_access, "trust_tailscale", False) else {}),
        # Said only when not the default, like Tailscale's.
        **({"lan_trust": _LAN_TRUST_SAID[lan]} if lan != "on" else {}),
        "status": status,
    }
    return CommandResult(messages=[_data_msg(info, label="status")])


def _billing_summary(state: State) -> str:
    """What the session's turns are billed to, in one line."""
    if billed_to_api_key(state):
        return (f"an API key ({api_key_source_name(state.api_key_source)}), "
                f"per token")
    if state.is_subscription:
        return f"a Claude subscription ({state.subscription_plan or 'plan unknown'})"
    if state.api_key_source is None:
        return "not known until the session's CLI has started"
    return "neither an API key nor a subscription: a cloud provider, or a token"


class HubExternalAccess(NamedTuple):
    """What /status says of who may reach the hub from outside the LAN: the
    parts of the hub's ``server.ExternalAuthPolicy`` it shows."""

    enabled: bool
    warn: str | None
    trust_tailscale: bool
    lan_trust: str = "on"


#: What /status says of each --lan-trust level but the default.
_LAN_TRUST_SAID = {
    "loopback": "loopback: only this machine connects with no password; the "
                "LAN's devices sign in as outside ones do",
    "off": "off: every browser signs in with the password, this machine's too",
}


#: The hub's, as its middleware enforces it: set once, by
#: ``server.build_app``; None in a process that serves no hub.  Handed here
#: rather than asked of ``server``: a running hub's module is ``__main__``, so
#: ``import server`` would load a second copy, with none of the hub's state,
#: and resolving the policy again would read a password file that may have
#: changed since.
hub_external_access: HubExternalAccess | None = None


def _external_access_summary() -> str:
    """One line describing non-LAN reachability, with the fix when it's off."""
    policy = hub_external_access
    if policy is None:
        return "unknown"
    if policy.enabled:
        return ("on (password required for non-LAN clients; the connection "
                "is unencrypted HTTP)")
    if policy.warn:
        # Its first line says why there is no password, and how to give one
        # when none was given; the rest says it at length.
        return "ON BUT REFUSED — " + policy.warn.split("\n", 1)[0]
    return ("off (LAN/loopback only). Enable with --external-access on "
            "--external-password-file \"<file>\"")


#: Replaces the hub's sign-in key and says what came of it: set by
#: ``server.build_app``, for the reason ``hub_external_access`` is; None in a
#: process that serves no hub.
sign_everyone_out: Callable[[], str] | None = None


def _cmd_sign_out_all(_payload: str, _state: State, _config: Config) -> CommandResult:
    """Sign out every browser signed in to the hub with its password: a new
    sign-in key, which no cookie made before is valid under."""
    if sign_everyone_out is None:
        return CommandResult(messages=[_msg("This process serves no hub.",
                                            level="error")])
    return CommandResult(messages=[_msg(sign_everyone_out())])


_LOGIN_FORCE_WORDS = frozenset({"force", "relogin", "-f", "--force"})
_LOGIN_CONSOLE_WORDS = frozenset({"console", "--console", "api"})


@_off_loop
def _cmd_login(payload: str, state: State, config: Config) -> CommandResult:
    """Show login status, and start a Claude login flow when needed.

    ``/login`` signs this session's account in to a Claude subscription.
    ``/login console`` signs it in to an Anthropic Console account instead:
    the CLI creates an API key for it, and every session on the account is
    billed per token to that key.  Asked for by name, it always starts.

    ``is_logged_in()`` only checks that a credential file exists — it can't tell
    a still-valid session from one whose OAuth tokens (access *and* refresh) have
    fully expired.  In the latter case the app keeps insisting "already signed
    in" while every turn 401s.  So we treat two things as "must re-authenticate":
    (a) a turn actually failed with a 401 (``state.auth_error``), or (b) the user
    forced it with ``/login force``.  Either way we launch the OAuth flow instead
    of stonewalling.

    An argument it does not know is refused rather than ignored: a mistyped
    ``console`` would otherwise start a subscription sign-in, the opposite.
    It is not repeated back, since it may be an API key pasted in hope.

    All the auth checks are scoped to *this* runtime's account
    (``config.config_dir``) — a cross-account hub session must be checked and
    re-authed against its own account, not the hub's.
    """
    cfg_dir = getattr(config, "config_dir", None)
    words = set(payload.strip().lower().split())
    unknown = words - _LOGIN_FORCE_WORDS - _LOGIN_CONSOLE_WORDS
    if unknown:
        return CommandResult(messages=[_msg(
            "/login takes only force or console: use /login, /login force, or "
            "/login console. An API key is never typed here; /apikey says "
            "where one goes.", level="error")])
    method = "console" if words & _LOGIN_CONSOLE_WORDS else "claudeai"
    force = bool(words & _LOGIN_FORCE_WORDS)
    needs_reauth = force or state.auth_error or method == "console"

    if auth.is_logged_in(cfg_dir) and not needs_reauth:
        email = auth.account_email(cfg_dir)
        who = f" as {email}" if email else ""
        return CommandResult(messages=[{
            "type": "system_msg",
            "subtype": "info",
            "data": {"message": f"Already signed in to Claude{who}. "
                                f"Use /logout to switch accounts, or /login force "
                                f"to re-authenticate if you're seeing auth errors."},
        }])

    ok, msg = auth.launch_login(method=method, config_dir=cfg_dir)
    hint = ("The current session's login has expired — "
            if state.auth_error and method == "claudeai" else "")
    what = ""
    if ok and method == "console":
        what = (" Signing in replaces this account's current login, a Claude "
                "subscription included: every session on the account is then "
                "billed per token to an API key the Claude CLI creates for it. "
                "Close the window without signing in and nothing changes.")
    return CommandResult(
        messages=[{
            "type": "system_msg",
            "subtype": "info" if ok else "error",
            "data": {"message": f"{hint}{msg}{what}" + (
                " Waiting for sign-in to complete — I'll confirm the account "
                "here, then run /connect." if ok else "")},
        }],
        # Tell the caller to watch for the async browser-OAuth completion and
        # then refresh the account info / status bar.
        login_launched=method if ok else None,
        # Optimistic: a fresh 401 sets it again.
        state_writes={"auth_error": False} if ok else {},
    )


@_off_loop
def _cmd_logout(_payload: str, _state: State, config: Config) -> CommandResult:
    """Sign this runtime's account out of Claude (scoped to its config dir)."""
    cli = auth.find_claude_cli()
    if not cli:
        return CommandResult(messages=[_msg(
            "could not find the `claude` CLI to log out.", level="error")])
    env = child_env(getattr(config, "config_dir", None))
    try:
        done = subprocess.run([cli, "auth", "logout"], capture_output=True,
                              text=True, timeout=20, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        return CommandResult(messages=[_msg(f"logout failed: {exc}",
                                            level="error")])
    if done.returncode != 0:
        # The CLI says "Failed to log out." on stderr and exits 1.
        why = ((done.stderr or "").strip() or (done.stdout or "").strip()
               or f"`claude auth logout` exited {done.returncode}")
        return CommandResult(messages=[_msg(f"logout failed: {why}",
                                            level="error")])
    return CommandResult(messages=[_msg(
        "Signed out. Run /login to sign in again.")])


def _cmd_debug(_payload: str, state: State, _config: Config) -> CommandResult:
    info = {
        "busy": state.busy,
        "connecting": state.connecting,
        "needs_user_attention": state.needs_user_attention,
        "active_tools": len(state.active_tools),
        "background_tasks": len(state.background_tasks),
        "queued_prompts": len(state.queued_prompts),
        "pending_bell": state.pending_bell,
        "rate_limit_status": state.rate_limit_status,
        "inline_all_tools": state.inline_all_tools,
    }
    return CommandResult(messages=[_data_msg(info, label="debug")])


def _cmd_clear_screen(_payload: str, _state: State, _config: Config) -> CommandResult:
    return CommandResult(messages=[{"type": "clear_screen"}])


def _title_only(title: str, agent_name: str, what: str) -> str:
    """The /rename reply for a session that has an explicit name."""
    return (f"'{title}' {what}.  Other sessions still address it as "
            f"'{agent_name}', the name it was given with --agent-name; "
            f"/rename changes only the title.")


@_off_loop
def _cmd_rename(payload: str, state: State, config: Config) -> CommandResult:
    """Show or set the session's title.  Off the loop: reading or writing a
    title scans the transcript the first time it is seen."""
    sid = state.session_id
    cfg_dir = getattr(config, "config_dir", None)
    new_title = payload.strip()
    if not new_title:
        if state.pending_rename:
            return CommandResult(messages=[_msg(f"Pending title: {state.pending_rename} (waiting for session)")])
        if sid:
            current = read_session_title(sid, cfg_dir)
            if current:
                return CommandResult(messages=[_msg(f"Current title: {current}")])
        return CommandResult(messages=[_msg("No title set. Usage: /rename <name>", level="warning")])
    if not sid:
        # No session yet — stash the title and apply it once the
        # session_id arrives (handled in sdk_bridge init).
        stash = {"pending_rename": new_title, "session_title": new_title}
        if state.agent_name:
            return CommandResult(
                messages=[_msg(_title_only(new_title, state.agent_name,
                                           "will be applied when the session starts"))],
                state_updates={"session_title": new_title},
                state_writes=stash,
            )
        # Forwarded all the same: the CLI is usually already running, and its
        # own /rename as the first thing it is sent names it and starts the
        # session (measured: ListAgents then reports the new name).  With no
        # CLI yet, pending_rename is the name it starts with -- see
        # SDKBridge._addressable_name.
        return CommandResult(
            messages=[_msg(f"Title '{new_title}' will be applied when the session "
                           f"starts; other sessions will address it by this name.")],
            state_updates={"session_title": new_title},
            forward_to_sdk=True,
            forward_payload=f"/rename {new_title}",
            state_writes=stash,
        )
    try:
        write_session_title(sid, new_title, cfg_dir)
    except (OSError, ValueError) as e:
        return CommandResult(messages=[_msg(f"Rename failed: {e}", level="error")])
    titled = {"session_title": new_title, "human_title": new_title,
              "human_title_sid": sid}
    if state.agent_name:
        # A session with an explicit name keeps it: that name is its identity
        # in both registries, and handing the CLI this /rename would put the
        # two out of step until the next reconnect put it back.
        return CommandResult(
            messages=[_msg(_title_only(new_title, state.agent_name,
                                       f"is now the title of session {sid[:8]}"))],
            state_updates={"session_title": new_title},
            state_writes=titled,
        )
    # **And tell the CLI.**  A title written to the transcript is only a title:
    # the name other Claude sessions address this one by (``ListAgents``,
    # ``SendMessage``) is held by the running CLI, and the CLI never learns
    # about a record we append.  Reported 2026-09-22: `/rename Lane A` set the
    # title while the session went on calling itself `os-f5`.  Forwarding the
    # command lets the CLI rename itself live -- measured: "Session renamed to:
    # Lane Live", then ListAgents reports Lane Live -- without a reconnect,
    # which would reload the whole transcript.  It runs when the CLI is next
    # idle (SDKBridge._run_pending_cli_command).
    when = " once the current turn ends" if state.busy else ""
    return CommandResult(
        messages=[_msg(f"Renamed session {sid[:8]} → '{new_title}' "
                       f"(other sessions will address it by this name{when})")],
        state_updates={"session_title": new_title},
        forward_to_sdk=True,
        forward_payload=f"/rename {new_title}",
        state_writes=titled,
    )


def export_session(jsonl: Path, sid: str, path_arg: str,
                   cwd: str) -> dict[str, Any]:
    """``/export [path]``'s work: write transcript *jsonl*, of session *sid*,
    out as markdown, and return the message that says where or why not.

    *path_arg* is the path the user gave: a file, or a directory to put a
    stamped file in; empty means a stamped file in *cwd*.  Reads the whole
    transcript, so the hub runs it in a thread (``server._handle_export``).
    """
    stamped = f"claude-{sid[:8]}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
    path_arg = path_arg.strip()
    if path_arg:
        out_path = Path(path_arg).expanduser()
        if out_path.is_dir():
            out_path = out_path / stamped
    else:
        out_path = Path(cwd) / stamped
    try:
        markdown = render_session_markdown(jsonl)
    except Exception as e:
        return _msg(f"Export failed: {e}", level="error")
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
    except OSError as e:
        return _msg(f"Export write failed: {e}", level="error")
    size = out_path.stat().st_size
    return _msg(f"Exported → {out_path.resolve()} ({size} bytes)")


def _on_off(word: str) -> bool | None:
    """*word*, a command's argument, as on (True) or off (False), or None
    when it is neither."""
    word = word.strip().lower()
    if word in ("on", "true", "enable", "1"):
        return True
    if word in ("off", "false", "disable", "0"):
        return False
    return None


def _cmd_show_thinking(payload: str, state: State, _config: Config) -> CommandResult:
    """Expand thinking blocks by default (the runtime twin of --show-thinking).

    Purely a display gate: the full text is always sent and every block stays
    click-to-toggle either way.  This only decides whether it starts open.
    Existing blocks are left as they are — re-rendering the backscroll would
    discard whatever the user had already expanded or collapsed by hand.
    """
    p = payload.strip().lower()
    if not p:
        label = "ON" if state.show_thinking else "OFF"
        return CommandResult(messages=[_msg(f"show thinking: {label}")])
    on = _on_off(p)
    if on is True:
        state.show_thinking = True
        return CommandResult(
            messages=[_msg("show thinking ON — new thinking blocks start expanded")],
            state_updates={"show_thinking": True},
        )
    if on is False:
        state.show_thinking = False
        return CommandResult(
            messages=[_msg("show thinking OFF — new thinking blocks start collapsed")],
            state_updates={"show_thinking": False},
        )
    return CommandResult(messages=[_msg("Usage: /show-thinking [on|off]", level="error")])


def _cmd_collapse(payload: str, state: State, _config: Config) -> CommandResult:
    p = payload.strip().lower()
    if not p:
        label = "ON" if state.collapse_tools else "OFF"
        return CommandResult(messages=[_msg(f"collapse repeats: {label}")])
    on = _on_off(p)
    if on is True:
        state.collapse_tools = True
        return CommandResult(
            messages=[_msg("collapse repeats ON")],
            state_updates={"collapse_tools": True},
        )
    if on is False:
        state.collapse_tools = False
        return CommandResult(
            messages=[_msg("collapse repeats OFF")],
            state_updates={"collapse_tools": False},
        )
    return CommandResult(messages=[_msg("Usage: /collapse [on|off]", level="error")])


def _session_option_cmd(payload: str, state: State, name: str, what: str,
                        on_says: str, off_says: str) -> CommandResult:
    """``/<command> [on|off]`` for the session option *name*
    (``config.SESSION_OPTIONS``): with no argument, whether it is on; with
    one, set it for this session and say so (*on_says*, *off_says*).  *what*
    names it in the answer.  A status update goes to every tab with the
    change."""
    p = payload.strip().lower()
    if not p:
        label = "ON" if getattr(state, name) else "OFF"
        return CommandResult(messages=[_msg(f"{what}: {label}")])
    on = _on_off(p)
    if on is not None:
        set_session_option(state, name, on)
        return CommandResult(
            messages=[_msg(f"{what} {'ON' if on else 'OFF'} -- "
                           f"{on_says if on else off_says}")],
            state_updates={name: on},
        )
    command = name.replace("_", "-")
    return CommandResult(messages=[_msg(f"Usage: /{command} [on|off]", level="error")])


def _cmd_bg_agent_messages(payload: str, state: State, _config: Config) -> CommandResult:
    """Whether what each background agent says is shown in its row of the
    background panel, for this session (the runtime twin of
    --bg-agent-messages).  Off drops what was kept, and every tab drops its
    copy at the status update."""
    return _session_option_cmd(
        payload, state, "bg_agent_messages", "background agents' messages",
        "what each one says from now on is shown in its row of the background "
        "panel", "their rows show only what each is doing")


def _cmd_verbatim_agent_reports(payload: str, state: State,
                                _config: Config) -> CommandResult:
    """Whether each report a background agent makes is shown in the chat,
    word for word, for this session (the runtime twin of
    --verbatim-agent-reports)."""
    return _session_option_cmd(
        payload, state, "verbatim_agent_reports", "verbatim agent reports",
        "each background agent's report from now on is shown in the chat "
        "word for word, and so are those in the history when it is drawn "
        "again", "a background agent's report reaches you as the session "
        "tells it")


def _cmd_collapse_threshold(payload: str, state: State, _config: Config) -> CommandResult:
    p = payload.strip()
    if not p:
        return CommandResult(messages=[_msg(f"collapse-threshold: {state.collapse_threshold}")])
    try:
        n = int(p)
    except ValueError:
        return CommandResult(messages=[_msg("Usage: /collapse-threshold <N>", level="error")])
    if n < 1:
        return CommandResult(messages=[_msg("Threshold must be at least 1.", level="error")])
    state.collapse_threshold = n
    return CommandResult(
        messages=[_msg(f"collapse-threshold → {n}")],
        state_updates={"collapse_threshold": n},
    )


def _compaction_report(state: State, config: Config) -> str:
    """What ``/autocompact`` says of the session's compaction: the session's
    own, and, while its CLI still runs on another (it takes a change only by
    restarting, before the session's next turn), that one too."""
    at, on = session_compaction(state, config)
    text = (f"auto-compact ON: the CLI compacts at ~{at} tok" if on
            else "auto-compact OFF: the CLI compacts at its own default")
    cli = getattr(state, "cli_compaction", None)
    if cli is not None and compaction_env(*cli) != compaction_env(at, on):
        now = f"~{cli[0]} tok" if cli[1] else "its own default"
        text += (f" -- from the session's next turn, which restarts the CLI "
                 f"to take it; until then, at {now}")
    return text


def _cmd_autocompact(payload: str, state: State, config: Config) -> CommandResult:
    """Show or set the session's compaction.  The CLI does the compacting, at
    the threshold its environment gives it, so a change reaches it as a new
    CLI, started before the session's next turn
    (``SDKBridge._apply_compaction_before_turn``)."""
    p = payload.strip().lower()
    if not p:
        return CommandResult(messages=[_msg(_compaction_report(state, config))])
    if p in ("on", "true", "enable", "1"):
        state._auto_compact = True  # type: ignore[attr-defined]
        keep_own_compaction(state, getattr(config, "config_dir", None))
        return CommandResult(
            messages=[_msg(_compaction_report(state, config))],
            state_updates={"auto_compact": True},
        )
    if p in ("off", "false", "disable", "0"):
        state._auto_compact = False  # type: ignore[attr-defined]
        keep_own_compaction(state, getattr(config, "config_dir", None))
        return CommandResult(
            messages=[_msg(_compaction_report(state, config))],
            state_updates={"auto_compact": False},
        )
    try:
        n = int(p.replace(",", "").replace("_", ""))
    except ValueError:
        return CommandResult(messages=[_msg("Usage: /autocompact [on|off|N]", level="error")])
    if n <= 0:
        return CommandResult(messages=[_msg("/autocompact N must be positive", level="error")])
    state._compact_at = n  # type: ignore[attr-defined]
    state._auto_compact = True  # type: ignore[attr-defined]
    keep_own_compaction(state, getattr(config, "config_dir", None))
    return CommandResult(
        messages=[_msg(_compaction_report(state, config))],
        state_updates={"auto_compact": True, "compact_at": n},
    )


def _cmd_max_context(payload: str, state: State, config: Config) -> CommandResult:
    p = payload.strip().lower()
    if not p:
        cur = config.max_context_tokens
        status = "unlimited" if not cur else f"~{cur} tok"
        return CommandResult(messages=[_msg(f"max context: {status}")])
    if p in ("off", "none", "unlimited", "0"):
        state._max_context_tokens = 0  # type: ignore[attr-defined]
        return CommandResult(
            messages=[_msg("max context: unlimited")],
            state_updates={"max_context_tokens": 0},
        )
    try:
        n = int(p.replace(",", "").replace("_", ""))
    except ValueError:
        return CommandResult(messages=[_msg("Usage: /max-context [off|N]", level="error")])
    if n <= 0:
        return CommandResult(messages=[_msg("/max-context N must be positive", level="error")])
    state._max_context_tokens = n  # type: ignore[attr-defined]
    return CommandResult(
        messages=[_msg(f"max context → ~{n} tok (rolling-window trim)")],
        state_updates={"max_context_tokens": n},
    )


def _fmt_gib(n: int | None) -> str:
    return "?" if n is None else f"{n / (1024 ** 3):.2f} GiB"


def _cmd_recycle_show(payload: str, state: State, config: Config) -> CommandResult:
    """View or change the CLI-recycling threshold.

    Recycling swaps the bundled ``claude.exe`` for a fresh one resumed on the
    same session, to reclaim the upstream per-turn commit leak.  See
    ``SDKBridge._maybe_recycle_cli``.  ``/recycle now`` is handled by the
    worker, not here, because it needs the SDK connection.
    """
    p = (payload or "").strip().lower()
    cur = state.cli_recycle_at
    if cur is None:
        cur = float(getattr(config, "cli_recycle_at", 0.0) or 0.0)

    if not p:
        limit = "off" if cur <= 0 else f"{cur:g} GiB"
        base = state.cli_mem_baseline
        grown = ""
        if state.cli_mem is not None and base is not None:
            grown = f", +{_fmt_gib(state.cli_mem - base)} above baseline"
        when = ""
        if state.cli_recycled_at:
            when = time.strftime(" at %H:%M:%S",
                                 time.localtime(state.cli_recycled_at))
        return CommandResult(messages=[_msg(
            f"CLI recycling: limit {limit} · now {_fmt_gib(state.cli_mem)} "
            f"(baseline {_fmt_gib(base)}{grown}) · "
            f"{state.cli_recycles} recycle(s) this session{when}\n"
            f"Usage: /recycle [now|off|<GiB>]"
        )])

    if p in ("off", "none", "0", "never"):
        state.cli_recycle_at = 0.0
        return CommandResult(
            messages=[_msg("CLI recycling: off")],
            state_updates={"cli_recycle_at": 0.0},
        )
    if p in ("on", "auto", "default"):
        state.cli_recycle_at = None
        d = float(getattr(config, "cli_recycle_at", 0.0) or 0.0)
        return CommandResult(
            messages=[_msg(f"CLI recycling → {d:g} GiB (startup default)")],
            state_updates={"cli_recycle_at": d},
        )
    num = p
    for suffix in ("gib", "gb", "g"):
        if num.endswith(suffix):
            num = num[: -len(suffix)].strip()
            break
    try:
        gib = float(num)
    except ValueError:
        return CommandResult(messages=[_msg(
            "Usage: /recycle [now|off|<GiB>]", level="error")])
    if gib <= 0:
        return CommandResult(messages=[_msg(
            "/recycle <GiB> must be positive (use /recycle off to disable)",
            level="error")])
    state.cli_recycle_at = gib
    return CommandResult(
        messages=[_msg(f"CLI recycling → {gib:g} GiB")],
        state_updates={"cli_recycle_at": gib},
    )


def _cmd_bell(payload: str, state: State, config: Config) -> CommandResult:
    """View or change which events ring the bell.

    Semantics:
      /bell                   — show current settings + usage
      /bell all               — ring on every event
      /bell none              — disable the bell entirely
      /bell <e1> <e2> ...     — REPLACE: ring on ONLY these events
      /bell +<e>              — add to current set (preserve others)
      /bell -<e>              — remove from current set
      Mixed +/- tokens use modify mode; bare names in mixed mode add.

    A set it makes is the session's own (``state.give_setting``), kept by
    its id like ``/model``'s, over the hub's ``--bell``.  One that names no
    event it knows changes nothing and is not kept.
    """
    payload = (payload or "").strip()
    avail = ", ".join(sorted(BELL_EVENT_NAMES))

    def _usage_message() -> str:
        if not state.bell_events:
            current = "disabled (no events)"
        else:
            current = ", ".join(sorted(state.bell_events))
        usage_rows = [
            ("/bell <event> [<event>...]", "ring on ONLY these events (replaces current set)"),
            ("/bell all",                  "ring on every event"),
            ("/bell none",                 "disable the bell entirely"),
            ("/bell +<event> ...",         "add events to the current set"),
            ("/bell -<event> ...",         "remove events from the current set"),
        ]
        example_rows = [
            ("/bell turn-done",         "-- only 'turn-done' rings, all others silenced"),
            ("/bell turn-done bg-done", "-- only these two ring, all others silenced"),
            ("/bell +bg-done",          "-- add 'bg-done' to whatever's already enabled"),
            ("/bell -bg-done",          "-- turn off 'bg-done' only, leave the rest alone"),
        ]
        event_rows = [
            ("turn-done",       "a turn ended -- Claude is waiting for you"),
            ("bg-done",         "a background task finished"),
            ("requires-action", "the session needs action (e.g. a permission prompt or question)"),
            ("interrupt",       "a turn was interrupted"),
            ("rate-hit",        "a rate limit was hit"),
        ]
        cmd_w = max(
            len(c) for c, _ in (usage_rows + example_rows + event_rows)
        ) + 2
        lines = [
            f"bell currently rings on: {current}",
            f"  available events: {avail}",
            "  events:",
        ]
        for name, desc in event_rows:
            lines.append(f"    {name:<{cmd_w}}{desc}")
        lines.append("  usage:")
        for cmd, desc in usage_rows:
            lines.append(f"    {cmd:<{cmd_w}}{desc}")
        lines.append("  examples:")
        for cmd, desc in example_rows:
            lines.append(f"    {cmd:<{cmd_w}}{desc}")
        return "\n".join(lines)

    if not payload:
        return CommandResult(messages=[_msg(_usage_message())])

    before = set(state.bell_events)
    after = set(before)
    invalid: list[str] = []
    # Whether the command named anything it knows: only then is the set it
    # leaves the session's own.
    named = True

    p = payload.lower()
    if p in ("all", "*"):
        after = set(BELL_EVENT_NAMES)
    elif p in ("none", "off", "disable"):
        after = set()
    else:
        # Tokenize, accepting both commas and whitespace as separators.
        tokens = [t for t in p.replace(",", " ").split() if t]
        has_mod_prefix = any(t.startswith(("+", "-")) for t in tokens)

        if has_mod_prefix:
            # MODIFY mode — each token operates on the current set.
            for tok in tokens:
                if tok.startswith("+"):
                    name = tok[1:]
                    op = "add"
                elif tok.startswith("-"):
                    name = tok[1:]
                    op = "remove"
                else:
                    # Bare name in modify mode = add.
                    name = tok
                    op = "add"
                if not name:
                    invalid.append(tok)
                    continue
                if name not in BELL_EVENT_NAMES:
                    invalid.append(tok)
                    continue
                if op == "add":
                    after.add(name)
                else:
                    after.discard(name)
            named = len(invalid) < len(tokens)
        else:
            # REPLACE mode — only the listed events stay on.
            new_set: set[str] = set()
            for tok in tokens:
                if tok in BELL_EVENT_NAMES:
                    new_set.add(tok)
                else:
                    invalid.append(tok)
            if not new_set:
                return CommandResult(messages=[_msg(
                    f"bell: no valid events in '{payload}'\n"
                    f"  unknown: {', '.join(invalid)}\n"
                    f"  available: {avail}\n"
                    f"  (use /bell none to disable the bell entirely)",
                    level="error",
                )])
            after = new_set

    if named:
        give_setting(state, "bell_on", bell_spec(after))
        keep_own_settings(state, getattr(config, "config_dir", None))
    added = sorted(after - before)
    removed = sorted(before - after)
    current_str = ", ".join(sorted(after)) or "(none -- bell disabled)"

    parts: list[str] = []
    if added:
        parts.append(f"added: {', '.join(added)}")
    if removed:
        parts.append(f"removed: {', '.join(removed)}")
    if not parts:
        parts.append("no change")
    summary = "; ".join(parts)

    msg_lines = [f"bell {summary}", f"  bell now rings on: {current_str}"]
    if invalid:
        msg_lines.append(f"  ignored unknown: {', '.join(invalid)}")
    return CommandResult(messages=[_msg("\n".join(msg_lines))])


def format_mcp_status(
    servers: list[dict[str, Any]],
    *,
    tools_mode: bool = False,
    filter_name: str = "",
    signing_in: Collection[str] = (),
) -> str:
    """Render ``client.get_mcp_status()`` output as plain text for the modal.

    Mirrors Claude Code's ``/mcp`` view: each configured MCP server with its
    connection status, handshake info, transport, tool count (or full tool
    list in ``tools_mode``), and any error / auth hint.  *signing_in* names
    the servers with a ``/mcp auth`` in progress, whose hint is how to finish
    it: the message that said so may be gone from a tab reloaded meanwhile.
    """
    if not servers:
        return (
            "No MCP servers configured.\n\n"
            "Add one to this account with: claude mcp add --scope user ... "
            "and then /connect this session. Or start the orchestrator with "
            "--mcp-config <file-or-json>."
        )

    if filter_name:
        wanted = filter_name.lower()
        servers = [
            s for s in servers if str(s.get("name", "")).lower() == wanted
        ]
        if not servers:
            return f"No MCP server named '{filter_name}'."

    _status_label = {
        "connected": "connected",
        "pending": "pending…",
        "failed": "failed",
        "needs-auth": "needs auth",
        "disabled": "disabled",
    }

    n = len(servers)
    lines = [f"{n} MCP server{'s' if n != 1 else ''}", ""]

    for s in servers:
        name = str(s.get("name", "?"))
        status = str(s.get("status", "?"))
        label = _status_label.get(status, status)
        scope = s.get("scope")
        scope_str = f"  [{scope}]" if scope else ""
        lines.append(f"{name} — {label}{scope_str}")

        info = s.get("serverInfo") or {}
        if info.get("name"):
            ver = info.get("version")
            lines.append(f"    server: {info['name']}" + (f" v{ver}" if ver else ""))

        cfg = s.get("config") or {}
        ctype = cfg.get("type")
        if ctype:
            loc = cfg.get("url") or cfg.get("command") or ""
            lines.append(f"    transport: {ctype}" + (f" — {loc}" if loc else ""))

        if status == "failed" and s.get("error"):
            lines.append(f"    error: {s['error']}")
        if status == "needs-auth":
            if name in signing_in:
                lines.append("    sign-in in progress: finish it in the browser, or from "
                             f"another device send /mcp callback {name} <address>")
            else:
                lines.append(f"    run /mcp auth {name} to sign in")

        tools = s.get("tools") or []
        if tools:
            def _tname(t: Any) -> str:
                return t.get("name", "?") if isinstance(t, dict) else str(t)

            count = f"{len(tools)} tool{'s' if len(tools) != 1 else ''}"
            if tools_mode:
                lines.append(f"    {count}:")
                for t in tools:
                    desc = t.get("description", "") if isinstance(t, dict) else ""
                    first = desc.splitlines()[0] if desc else ""
                    lines.append(
                        f"      - {_tname(t)}" + (f"  {first}" if first else "")
                    )
            else:
                names = ", ".join(_tname(t) for t in tools[:8])
                more = f", +{len(tools) - 8} more" if len(tools) > 8 else ""
                lines.append(f"    {count}: {names}{more}")
        elif status == "connected":
            lines.append("    (no tools)")

        lines.append("")

    if not tools_mode:
        lines.append(
            "Manage: /mcp auth <server> · /mcp reconnect <server> · "
            "/mcp enable <server> · /mcp disable <server>"
        )
        lines.append("Tools:  /mcp tools [server]")
    return "\n".join(lines).rstrip()


def _cmd_queue(payload: str, state: State, _config: Config) -> CommandResult:
    payload = (payload or "").strip()
    q = state.queued_prompts
    if not payload:
        if not q:
            return CommandResult(messages=[_msg("Queued prompts: none")])
        items = []
        for i, prompt in enumerate(q, start=1):
            first = prompt.splitlines()[0] if prompt else ""
            n_lines = len(prompt.splitlines())
            more = f" (+{n_lines - 1} lines)" if n_lines > 1 else ""
            items.append({"index": i, "preview": first, "extra": more})
        return CommandResult(messages=[_data_msg(items, label="queue")])

    parts = payload.split()
    if parts[0].lower() in ("send", "next"):
        if not q:
            return CommandResult(messages=[_msg("Queue is empty", level="error")])
        if state.busy:
            return CommandResult(messages=[_msg(
                "Claude is working — queued prompts will send after the current turn",
                level="warning",
            )])
        prompt = q.popleft()
        first = prompt.splitlines()[0][:80] if prompt else ""
        return CommandResult(
            messages=[_msg(f"Sending: {first}")],
            forward_to_sdk=True,
            # Sent by the user now, so theirs, even if the hub queued it.
            forward_payload=str(prompt),
        )
    if parts[0].lower() == "clear":
        n = len(q)
        q.clear()
        return CommandResult(messages=[_msg(f"Queue cleared ({n} removed)")])
    if parts[0].lower() == "drop" and len(parts) >= 2:
        try:
            idx = int(parts[1]) - 1
        except ValueError:
            return CommandResult(messages=[_msg("/queue drop N — N must be integer", level="error")])
        if idx < 0 or idx >= len(q):
            return CommandResult(messages=[_msg(
                f"/queue drop {idx + 1} — out of range (queue has {len(q)})",
                level="error",
            )])
        removed = q[idx]
        del q[idx]
        first = removed.splitlines()[0][:60] if removed else ""
        return CommandResult(messages=[_msg(f"Dropped #{idx + 1}: {first}")])
    try:
        idx = int(parts[0]) - 1
    except ValueError:
        return CommandResult(messages=[_msg("Usage: /queue [N|send|drop N|clear]", level="error")])
    if idx < 0 or idx >= len(q):
        return CommandResult(messages=[_msg(
            f"/queue {idx + 1} — out of range (queue has {len(q)})",
            level="error",
        )])
    return CommandResult(messages=[_data_msg({"index": idx + 1, "text": q[idx]}, label="queue_detail")])


def _cmd_effort_show(_payload: str, state: State, _config: Config) -> CommandResult:
    current = state.effort or "auto"
    descs = {
        "auto": "no override — model picks its default",
        "low": "minimal thinking budget",
        "medium": "moderate thinking budget",
        "high": "generous thinking budget",
        "xhigh": "more than high, short of max",
        "max": "maximum thinking budget",
    }
    names = list(EFFORT_CHOICES)
    if current not in names:
        names.append(current)
    levels = [{"name": lv, "description": descs.get(lv, ""), "current": lv == current}
              for lv in names]
    data = {"current": current, "levels": levels}
    return CommandResult(messages=[_data_msg(data, label="effort")])


def _cmd_model_show(_payload: str, state: State, _config: Config) -> CommandResult:
    pinned = state.model
    active = state.active_model
    if pinned:
        current = f"{pinned} (pinned)"
    elif active:
        current = f"{active} (CLI-picked)"
    else:
        current = "(auto — no AssistantMessage received yet)"
    models = [{"id": m, "description": d} for m, d in get_known_models()]
    # **Say where this list came from.**  Showing a stale list as if it were
    # live is how "a model I know exists is missing from /model" goes
    # unnoticed — reported 2026-09-22, when Opus 5.5 had been out for forty
    # minutes and the picker showed an hour-old list with no hint of it.
    #
    # ``live`` used to mean "the cache has not aged out", which is a much
    # weaker claim than "this is what the API says now" and was True in
    # exactly the case that misled.  It now means the latter; ``source``
    # distinguishes a real-but-old list from the hardcoded fallback, because
    # those two deserve different warnings.  Any model id still works when
    # typed directly, whatever this list says.
    source = model_list_source()
    age = model_cache_age()
    data = {"current": current, "models": models,
            "live": source == "live", "source": source,
            "age_s": None if age is None else int(age)}
    return CommandResult(messages=[_data_msg(data, label="model")])
