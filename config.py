"""CLI argument parsing, constants, and runtime configuration.

Single source of truth for all startup flags and compile-time defaults.
The Config dataclass is read-only after parse_args() returns — runtime
mutations (from slash commands like /effort, /model) flow through State
in state.py.
"""

from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from account import account_dir, credentials_path

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# The effort levels offered by /effort's list.  They are suggestions, not a
# limit: any level is passed to the CLI as given, because which levels exist
# depends on the CLI and the model, and the CLI is the one that knows.  One it
# does not know it ignores with a warning on stderr, which the bridge shows.
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
# "auto" means "don't pass effort — let the model pick its default".
EFFORT_CHOICES = ("auto",) + EFFORT_LEVELS

DEFAULT_COMPACT_THRESHOLD = 160_000
DEFAULT_COMPACT_THRESHOLD_1M = 950_000

# ---------------------------------------------------------------------------
# ScheduleWakeup / autonomous-loop heartbeat
# ---------------------------------------------------------------------------
#
# The model drives self-paced autonomous loops by calling the ``ScheduleWakeup``
# tool: "resume in N seconds with this prompt".  In Claude Code's interactive
# REPL the harness implements that timer.  But orchestrator2 talks to the CLI in
# streaming mode, where the CLI never re-injects a scheduled prompt on its own —
# so ScheduleWakeup is a silent no-op and the autonomous loop stalls (most
# visibly while waiting on a background task, when little context is produced and
# even compaction-driven continuations don't fire).  We therefore honour
# ScheduleWakeup ourselves: intercept the tool call, arm a timer, and re-inject
# the prompt as a fresh turn when it fires — even while background tasks run.
WAKEUP_MIN_DELAY = 60.0
WAKEUP_MAX_DELAY = 3600.0
WAKEUP_DEFAULT_DELAY = 60.0

# How many times a fired wakeup may be pushed back because a turn is still
# running before it is dropped.  The deferral exists so a wakeup that lands
# mid-turn is not lost; it is not a licence to re-arm forever.  Unbounded, it
# produced a loop nothing could end -- a busy session re-armed itself every 60s
# indefinitely (reported 2026-09-06).  A working session is not a stalled one,
# so after this many tries the nudge is simply unnecessary.
WAKEUP_MAX_DEFERS = 10

# Prompts the model passes verbatim to ScheduleWakeup for an autonomous loop with
# no user task.  The runtime is expected to "resolve" these sentinels back to the
# autonomous-loop instructions at fire time; since orchestrator2 owns the timer,
# we resolve them to a concrete continue instruction (the model already carries
# the full autonomous-loop policy from its CLAUDE.md).
WAKEUP_SENTINELS = ("<<autonomous-loop-dynamic>>", "<<autonomous-loop>>")
WAKEUP_RESOLVED_PROMPT = (
    "Autonomous-loop wakeup (scheduled by you). Resume work now: first check "
    "on any in-flight background task, then continue the next task per your "
    "project's CLAUDE.md / roadmap. If — and only if — you are genuinely "
    "blocked on a human decision and no other task is unblocked, stop and do "
    "NOT schedule another wakeup; otherwise keep the loop alive by calling "
    "ScheduleWakeup again at the end of this turn."
)

# All recognised slash commands — used for frontend tab-completion.
SLASH_COMMANDS = [
    "/help", "/history", "/status", "/debug", "/cost", "/usage", "/cwd", "/clear", "/cls",
    "/interrupt", "/i", "/compact", "/effort", "/thinking", "/model",
    "/login", "/logout", "/apikey", "/sign-out-all",
    "/connect", "/reconnect", "/resume", "/rename", "/move", "/export",
    "/models",
    "/btw", "/graphify", "/autocompact", "/max-context", "/recycle", "/bell", "/mcp",
    "/collapse", "/collapse-threshold", "/show-thinking", "/bg-agent-messages",
    "/verbatim-agent-reports",
    "/queue", "/loop", "/resume-after-limit", "/quit", "/exit",
    "/quit!", "/exit!",
]

#: A session's own on/off options, with their defaults: fields of Config and
#: State alike, each a flag and its --no- twin, and a slash command that sets
#: it for one session (state.set_session_option).  A launch that joins a hub
#: hands over those it was given, for the session it opens, open already or
#: not; those it was not given are left as that session has them, the hub's
#: for a new one (server._hub_launch_kwargs, server.api_session_launch).
SESSION_OPTIONS: dict[str, bool] = {
    "bg_agent_messages": True,
    "verbatim_agent_reports": False,
}

# Fallback model list — (id, description).  Used only when the live list
# from the Anthropic API can't be fetched (see fetch_available_models).
# This goes stale as new models ship, so the live list is preferred; the
# cache is refreshed periodically (see _model_cache / MODEL_CACHE_TTL) so a
# transient fetch failure no longer pins the process to this list.
KNOWN_MODELS = [
    ("claude-opus-5-5", "Opus 5.5 — 1M context, max capability"),
    ("claude-fable-5-1", "Fable 5.1 — 200k context"),
    ("claude-opus-5", "Opus 5 — 1M context"),
    ("claude-sonnet-5", "Sonnet 5 — 200k context"),
    ("claude-fable-5", "Fable 5 — 200k context"),
    ("claude-opus-4-8", "Opus 4.8 — 1M context"),
    ("claude-opus-4-7", "Opus 4.7 — 1M context"),
    ("claude-opus-4-6", "Opus 4.6 — 1M context"),
    ("claude-sonnet-4-6", "Sonnet 4.6 — 200k context, fast"),
    ("claude-haiku-4-5-20251001", "Haiku 4.5 — 200k context, fastest"),
]

# Terminal bell event system.
#
# Only events that are actually rung somewhere in the program are listed.
# (The auto-continue loop was removed from the web orchestrator outright — it
# was permanently disabled and unreachable — so its 'done'/'waiting'/'stalled'
# events went with it, along with 'api-ok'/'rate-reset' which never had a ring
# site.  'api-stall' went too: it only existed to halt that loop.)
BELL_EVENT_NAMES = frozenset({
    "turn-done", "bg-done", "requires-action",
    "interrupt", "rate-hit",
})

DEFAULT_BELL_EVENTS = "turn-done,bg-done,requires-action,rate-hit"

# Subscription rate-limit bucket types.
SUBSCRIPTION_RL_TYPES = frozenset(
    {"five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet"}
)

RL_TYPE_LABEL = {
    "five_hour": "5h",
    "seven_day": "7d",
    "seven_day_opus": "7d opus",
    "seven_day_sonnet": "7d sonnet",
}

# Status markers — (unicode, ascii) pairs.
MARKERS: dict[str, tuple[str, str]] = {
    "start":        ("▶", ">"),
    "completed":    ("✓", "v"),
    "failed":       ("✗", "x"),
    "stopped":      ("◼", "!"),
    "cancelled":    ("◼", "!"),
    "check":        ("✓", "v"),
    "arrow_result": ("→", ">"),
    "arrow_cur":    ("→", ">"),
    "bullet":       ("·", "."),
    "unknown":      ("•", "*"),
}

# Sentinel for the --resume interactive picker.
_PICKER_SENTINEL = "<picker>"

# Sentinel pushed on turn_msg_queue when the dispatcher crashes.
DISPATCHER_DEAD = object()

# The largest single message read from the CLI (the SDK's ``max_buffer_size``).
# An ``Edit`` result carries the whole file it changed (``originalFile``) -- on
# the stream, not in the transcript, which stores it only for small files -- so
# this has to be larger than any file the agent edits.  It was 10 MB until
# 2026-10-01, when a lane editing a 10.4 MB known-issues.md lost its CLI twice
# in a minute: the message describing the edit was over the limit, the SDK's
# reader gave up on the stream, and the CLI had to be replaced.  Bounded all the
# same: it is one message's worth of memory, held only while it is read.
MAX_SDK_MESSAGE_BYTES = 256 * 1024 * 1024

# Sentinel pushed on turn_msg_queue by ``SDKBridge.interrupt()`` so the
# run_turn loop's ``await turn_msg_queue.get()`` wakes up immediately
# even when the SDK isn't streaming.  Without this, an interrupt can
# leave ``state.busy=True`` forever because ``client.interrupt()``
# alone doesn't guarantee a follow-up SDK message and the loop is
# blocked waiting on the queue.
INTERRUPT_SENTINEL = object()

# Default server port.
DEFAULT_PORT = 8420

# External (non-LAN) access is OFF unless the operator turns it on *and* sets a
# password.  There is deliberately **no built-in default password**: shipping one
# means every install is reachable from the internet with a secret that is not a
# secret -- it is in the source.  This used to be ``"uncommon11"``, applied
# automatically whenever the flag and env var were unset.
#
# Two independent knobs, because "on with no password" has to be a *refusal*
# rather than an accident:
#   * ``--external-access on|off`` / ``ORCH2_EXTERNAL_ACCESS`` -- the switch.
#   * the secret: ``--external-password-file PATH`` / ``ORCH2_EXTERNAL_PASSWORD_FILE``
#     (a file holding it), or ``--external-password PW`` / ``ORCH2_EXTERNAL_PASSWORD``
#     (see _launch_external_password for which wins).
# On + a password  -> allowed.  On + no password -> warned, and kept disabled.
# Off (the default) -> blocked, quietly; that is the intended state.
# LAN/loopback clients need neither, unless --lan-trust says otherwise, or a
# proxy passed the request on (server._forwarding_header).
EXTERNAL_ACCESS_CHOICES = ("on", "off")
#: --lan-trust: which addresses need no password -- the LAN's and this
#: machine's, this machine's alone, or none.
LAN_TRUST_CHOICES = ("on", "loopback", "off")
LAN_TRUST_ENV = "ORCH2_LAN_TRUST"
#: Set by a hub for the hub it starts, beside ORCH2_LAN_TRUST=off, when it
#: read its own variable as off for naming no level (Config.lan_trust_problem).
LAN_TRUST_PROBLEM_ENV = "ORCH2_LAN_TRUST_PROBLEM"
EXTERNAL_PASSWORD_ENV = "ORCH2_EXTERNAL_PASSWORD"
EXTERNAL_PASSWORD_FILE_ENV = "ORCH2_EXTERNAL_PASSWORD_FILE"
#: Set by a hub for the hub it starts alone: its two variables disagreed
#: (Config.external_password_problem), and the new hub is told so, not given
#: either.
EXTERNAL_PASSWORD_PROBLEM_ENV = "ORCH2_EXTERNAL_PASSWORD_PROBLEM"
EXTERNAL_ACCESS_ENV = "ORCH2_EXTERNAL_ACCESS"
TRUST_TAILSCALE_ENV = "ORCH2_TRUST_TAILSCALE"
#: Names a browser may reach the hub by besides the ones it knows itself
#: (--allowed-host): a reverse proxy's, a dynamic-DNS name.  Comma- or
#: space-separated.
ALLOWED_HOSTS_ENV = "ORCH2_ALLOWED_HOSTS"
#: Set by a hub for the hub it starts, beside ORCH2_ALLOWED_HOSTS: what its
#: own variable held that names no host (Config.allowed_hosts_problem).
ALLOWED_HOSTS_PROBLEM_ENV = "ORCH2_ALLOWED_HOSTS_PROBLEM"
#: What an on/off environment variable says when it says on.
ON_WORDS = ("on", "1", "true", "yes")

# ---------------------------------------------------------------------------
# Model / context-window helpers
# ---------------------------------------------------------------------------

def model_context_window(model: str | None) -> int | None:
    """Best-effort context-window size (tokens) for the given model id.

    Returns None when the window can't be determined (unknown model).
    Explicit 1M-context variants → 1M.  Opus 4+ → 1M.  Other known
    Claude models → 200k.  Unknown → None.
    """
    if not model:
        return None
    m = model.lower()
    if "[1m]" in m or "-1m" in m or m.endswith("1m"):
        return 1_000_000
    if "opus" in m and ("4" in m or "5" in m or "6" in m):
        return 1_000_000
    if "claude" in m or "sonnet" in m or "haiku" in m:
        return 200_000
    return None


def _positive_int(text: str) -> int:
    """An argparse type: a whole number above zero. 0 or less as a compaction
    threshold would compact after every turn."""
    try:
        n = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if n <= 0:
        raise argparse.ArgumentTypeError(f"must be above zero: {n}")
    return n


def _port_number(text: str) -> int:
    """``--port``'s value: a TCP port, 0 to 65535 (0: one the system picks).
    Out of range, argparse refuses it, rather than the bind failing with an
    OverflowError hundreds of lines into the launch."""
    try:
        port = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"{port} is no TCP port: 0 to 65535")
    return port


def _unmangled_path(text: str) -> str:
    """An argparse type for a path option: *text* as given, unless, on
    Windows, it has a quote in it, which no Windows path has.  There a quote
    means the command line had a backslash right before a closing quote --
    "%cd%" at the root of a drive is "C:\\", and "%~dp0" always ends in one --
    which escapes the quote, so the value swallowed the arguments after it.
    A type, so the refusal comes as the value is read, before argparse
    stumbles over what was left of those arguments."""
    if os.name == "nt" and '"' in text:
        raise argparse.ArgumentTypeError(
            f'{text!r} has a quote in it: a backslash right before a closing '
            f'quote, as in "%cd%" at the root of a drive (C:\\), escaped the '
            f'quote and swallowed the arguments after it. Leave the backslash '
            f'off, or for the directory you are in use --cwd .')
    return text


def default_compact_at(model: str | None) -> int:
    """Pick a sensible auto-compact trigger based on the selected model."""
    window = model_context_window(model)
    if window is not None and window >= 1_000_000:
        return DEFAULT_COMPACT_THRESHOLD_1M
    return DEFAULT_COMPACT_THRESHOLD


# How the CLI turns its auto-compact settings into a threshold, read from
# Claude Code 2.1.280.  It fires when the context reaches
#
#     W - CLI_SUMMARY_RESERVE - CLI_COMPACT_BUFFER
#
# where W is ``CLAUDE_CODE_AUTO_COMPACT_WINDOW`` (accepted from
# CLI_WINDOW_MIN to CLI_WINDOW_MAX, and capped at the model's own window).
# The reserve is the room it keeps for the summary's output (less only for a
# model whose output limit is lower, which no current model's is).
# ``CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`` can only lower the threshold, to that
# percentage of ``W - CLI_SUMMARY_RESERVE``.
CLI_SUMMARY_RESERVE = 20_000
CLI_COMPACT_BUFFER = 13_000
CLI_WINDOW_MIN = 100_000
CLI_WINDOW_MAX = 1_000_000
# The threshold variables compaction_env sets.  A session that does not set
# them must not inherit them either: see SDKBridge._make_options.
CLI_COMPACTION_VARS = ("CLAUDE_CODE_AUTO_COMPACT_WINDOW",
                       "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE")
# The CLI does not auto-compact at all while either of these is true, or
# while the ``autoCompactEnabled`` setting is false.  A session that asked
# for auto-compact sets them empty, and the setting true as a flag setting,
# which outranks the user's, project's and local ones (SDKBridge).
CLI_COMPACTION_DISABLERS = ("DISABLE_AUTO_COMPACT", "DISABLE_COMPACT")


def compaction_env(compact_at: int, auto_compact: bool) -> dict[str, str]:
    """The environment that makes a session's CLI compact at *compact_at*
    context tokens, whatever turned the CLI's auto-compact off elsewhere;
    or, with *auto_compact* False, nothing: the CLI then compacts at its
    own default, near the end of the model's window, if at all.

    Exact up to ``CLI_WINDOW_MAX - CLI_SUMMARY_RESERVE - CLI_COMPACT_BUFFER``
    (967k); above it, the CLI fires at 967k.  Below ``CLI_WINDOW_MIN`` less
    the same (67k), the smallest window is still too large, and the
    percentage override lowers the threshold the rest of the way.  A model
    whose window is smaller than the one asked for compacts at its own
    window's threshold, as it would without orchestrator2.
    """
    if not auto_compact:
        return {}
    window = compact_at + CLI_SUMMARY_RESERVE + CLI_COMPACT_BUFFER
    window = max(CLI_WINDOW_MIN, min(window, CLI_WINDOW_MAX))
    env = {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(window)}
    env.update(dict.fromkeys(CLI_COMPACTION_DISABLERS, ""))
    if window - CLI_SUMMARY_RESERVE - CLI_COMPACT_BUFFER > compact_at:
        # The CLI takes floor(effective * pct / 100): half a token over, so
        # that the rounding of the percentage cannot land it one below.
        effective = window - CLI_SUMMARY_RESERVE
        env["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] = repr(
            100 * (compact_at + 0.5) / effective)
    return env


# ---------------------------------------------------------------------------
# Live model list (Anthropic /v1/models) with hardcoded fallback
# ---------------------------------------------------------------------------

# Cache of the live model list.  /model runs on the event loop, so it must
# never block on a network call — it reads this cache (kept warm by the
# server's model-cache loop) via get_known_models().  None until first fetch.
_model_cache: list[tuple[str, str]] | None = None
# time.monotonic() of the last *successful* fetch (0.0 = never).
_model_cache_at: float = 0.0

# How long a fetched model list is considered fresh.  Re-fetching matters:
# a hub can stay up for days, and a model released in the meantime would
# otherwise never appear in /model without a restart.
MODEL_CACHE_TTL = 3600.0


def _read_oauth_token(config_dir: str | None = None) -> str | None:
    """The OAuth access token of account *config_dir* (None: the hub's), if
    it has a subscription login."""
    path = credentials_path(config_dir)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    if isinstance(oauth, dict):
        tok = oauth.get("accessToken")
        if isinstance(tok, str) and tok:
            return tok
    return None


def _fmt_window(n: int) -> str:
    if n >= 1_000_000:
        return f"{n // 1_000_000}M"
    if n >= 1000:
        return f"{n // 1000}k"
    return str(n)


def fetch_available_models(timeout: float = 6.0,
                           api_key: str | None = None,
                           config_dir: str | None = None,
                           ) -> list[tuple[str, str]] | None:
    """Fetch the live model list from the Anthropic API (blocking).

    Returns a list of ``(model_id, description)`` tuples in the order the API
    returns them (newest first), or ``None`` when the list can't be fetched
    (no credentials, network error, unexpected response).  On success the
    result is cached for later non-blocking reads via ``get_known_models``.

    Auth uses *api_key* when given -- the hub passes its primary session's
    own key, which it keeps out of its environment -- else
    ``ANTHROPIC_API_KEY`` when set, otherwise the OAuth token of account
    *config_dir* (None: the hub's), with the oauth beta header the
    subscription API expects.

    This blocks on the network, so off the event loop only (startup warm or
    the synchronous --list-models path).
    """
    global _model_cache, _model_cache_at
    headers = {"anthropic-version": "2023-06-01"}
    api_key = (api_key or os.environ.get("ANTHROPIC_API_KEY", "")).strip()
    if api_key:
        headers["x-api-key"] = api_key
    else:
        token = _read_oauth_token(config_dir)
        if not token:
            log.warning("model list: no credentials (no ANTHROPIC_API_KEY and "
                        "no OAuth token in %s) — using the fallback list",
                        account_dir(config_dir))
            return None
        headers["Authorization"] = f"Bearer {token}"
        headers["anthropic-beta"] = "oauth-2025-04-20"
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/models?limit=100", headers=headers,
    )
    # Failures are logged, not silent: a silent failure here is invisible and
    # shows up much later as "a model I know exists is missing from /model".
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.load(resp)
    except urllib.error.HTTPError as exc:
        log.warning("model list: HTTP %s from /v1/models — using the fallback "
                    "list%s", exc.code,
                    " (token expired? re-login with /login)"
                    if exc.code in (401, 403) else "")
        return None
    except Exception as exc:
        log.warning("model list: fetch failed (%r) — using the fallback list", exc)
        return None
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        log.warning("model list: unexpected /v1/models response shape — "
                    "using the fallback list")
        return None
    out: list[tuple[str, str]] = []
    for m in data:
        if not isinstance(m, dict):
            continue
        mid = m.get("id")
        if not isinstance(mid, str) or not mid:
            continue
        name = m.get("display_name") or mid
        window = model_context_window(mid)
        desc = f"{name} — {_fmt_window(window)} context" if window else str(name)
        out.append((mid, desc))
    if not out:
        log.warning("model list: /v1/models returned no usable models — "
                    "using the fallback list")
        return None
    _model_cache = out
    _model_cache_at = time.monotonic()
    log.info("model list: cached %d models from /v1/models", len(out))
    return out


#: How recently the list must have been fetched to count as *live*.
#: Deliberately much shorter than MODEL_CACHE_TTL: "the cache has not aged
#: out" and "this is what the API says right now" are different claims, and
#: conflating them is how a 41-minute-old list hid a model released in the
#: meantime while the picker cheerfully reported itself live.
MODEL_LIST_FRESH_S = 60.0


def model_cache_age() -> float | None:
    """Seconds since the live list was last fetched, or None if never."""
    if _model_cache is None:
        return None
    return max(0.0, time.monotonic() - _model_cache_at)


def model_list_source() -> str:
    """Where the list `get_known_models` would return actually comes from.

    ``"live"``    - fetched within MODEL_LIST_FRESH_S, so it is what the API
                    says now;
    ``"cache"``   - a real list from the API, but old enough that something
                    released since would be missing;
    ``"builtin"`` - the hardcoded KNOWN_MODELS fallback; the API has never
                    answered this process.
    """
    age = model_cache_age()
    if age is None:
        return "builtin"
    return "live" if age <= MODEL_LIST_FRESH_S else "cache"


def get_known_models() -> list[tuple[str, str]]:
    """Best available model list for display — non-blocking, event-loop safe.

    Returns the cached live list when present, otherwise the hardcoded
    ``KNOWN_MODELS`` fallback.
    """
    return _model_cache if _model_cache else KNOWN_MODELS


# ---------------------------------------------------------------------------
# Bell-event parsing
# ---------------------------------------------------------------------------

def parse_bell_events(spec: str) -> set[str]:
    """Parse the --bell / --bell-on startup spec into the enabled-event set.

    Mirrors the ``/bell`` slash-command semantics so the CLI flag behaves the
    same way as the runtime command:

    * ``all`` / ``*``            -> every known event
    * ``none`` / ``off``         -> no events (bell disabled)
    * bare names (``turn-done bg-done``) -> REPLACE: only those events
    * ``+``/``-`` prefixed tokens -> MODIFY the default set (``+`` adds,
      ``-`` removes).  A bare name mixed in with prefixed tokens is treated
      as an add.  This is what ``--bell +turn-done`` relies on.

    Unknown event names are silently ignored.
    """
    p = (spec or "").strip().lower()
    if not p:
        return {e for e in DEFAULT_BELL_EVENTS.split(",") if e in BELL_EVENT_NAMES}
    if p in ("all", "*"):
        return set(BELL_EVENT_NAMES)
    if p in ("none", "off", "disable"):
        return set()

    tokens = [t for t in p.replace(",", " ").split() if t]
    has_mod_prefix = any(t.startswith(("+", "-")) for t in tokens)

    if has_mod_prefix:
        # MODIFY mode: start from the defaults, then apply add/remove tokens.
        result = {e for e in DEFAULT_BELL_EVENTS.split(",") if e in BELL_EVENT_NAMES}
        for tok in tokens:
            if tok.startswith("-"):
                name, op = tok[1:], "remove"
            elif tok.startswith("+"):
                name, op = tok[1:], "add"
            else:
                name, op = tok, "add"
            if name not in BELL_EVENT_NAMES:
                continue
            if op == "add":
                result.add(name)
            else:
                result.discard(name)
        return result

    # REPLACE mode: only the explicitly-listed valid events stay on.
    return {tok for tok in tokens if tok in BELL_EVENT_NAMES}


def bell_spec(events: set[str]) -> str:
    """The spec ``parse_bell_events`` reads back as exactly *events*: their
    names, sorted, or ``"none"`` for no event -- what a session's own bell set
    is kept and handed on as."""
    return " ".join(sorted(events)) or "none"


# ---------------------------------------------------------------------------
# Config dataclass
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Config:
    """Immutable configuration parsed from CLI arguments."""

    # Session
    initial_prompt: str | None = None
    no_continue: bool = False
    resume: str | None = None          # None, _PICKER_SENTINEL, or session UUID/name
    copy: bool = False                 # --copy: TUI to copy a session from another account, then resume it
    no_replay: bool = False
    # Escape hatch for the duplicate-session guard (see proc_guard.py).  By
    # default a session whose id is already being resumed by another claude
    # process refuses to connect, because two agents sharing one session file
    # and working tree commit over each other.
    allow_duplicate_session: bool = False
    cwd: str = "."
    # Whether ``cwd`` came from --cwd rather than the directory the launch ran
    # in.  A given one is made absolute in the launch command, which a
    # restart copies (``server._with_launch_cwd``).
    cwd_given: bool = False
    # Workaround for a bundled-CLI prompt-cache bug: when the 1h-vs-5m
    # cache_control TTL flips mid-session (e.g. rate-limit overage toggles
    # eligibility) the request is rejected with "API Error: 400 ... a ttl='1h'
    # cache_control block must not come after a ttl='5m' cache_control block".
    # Setting DISABLE_PROMPT_CACHING in the CLI env stops it emitting any
    # cache_control blocks, sidestepping the ordering error (at the cost of
    # prompt-cache savings).  Opt-in.
    disable_prompt_cache: bool = False

    # Model & effort
    model: str | None = None
    effort: str | None = None          # None means "auto"
    no_thinking: bool = False

    # Tools & permissions
    permission_mode: str = "bypassPermissions"
    allowed_tools: list[str] = field(default_factory=list)
    disallowed_tools: list[str] = field(default_factory=list)

    # Context / compaction.  The CLI does the compacting: see compaction_env.
    compact_at: int = DEFAULT_COMPACT_THRESHOLD
    max_context_tokens: int = 0        # 0 = disabled
    auto_compact: bool = False
    # Whether --compact-at, and --auto-compact or --no-compact, were given on
    # the command line rather than filled in: a launch that joins a hub hands
    # over only what it was given, for its own session (as ``cwd_given``).
    compact_at_given: bool = False
    auto_compact_given: bool = False

    # ScheduleWakeup / autonomous-loop heartbeat.  When True (default), the
    # bridge honours the model's ScheduleWakeup tool calls by re-injecting the
    # scheduled prompt as a fresh turn after the requested delay — including
    # while background tasks are still running.
    wakeup_enabled: bool = True

    # API status polling
    status_url: str = "https://status.claude.com/api/v2/summary.json"
    status_poll_interval: float = 30.0
    no_status_poll: bool = False

    # Display
    show_thinking: bool = False
    show_full_commands: bool = False
    show_tool_output: bool = False
    show_tool_everything: bool = False
    inline_all_tools: bool = True
    show_tasks: str = "compact"        # "off"|"compact"|"full"|"full+output"
    show_edits: str = "compact"        # "off"|"compact"|"full"
    ascii_only: bool = False
    collapse_tools: bool = True        # auto-collapse consecutive tool/thinking blocks
    collapse_threshold: int = 3        # tools shown before collapsing
    max_dom_messages: int = 2000       # 0 = never trim old messages from the DOM
    # Closing a tab whose session is not resting idle asks first (--confirm-close).
    confirm_close: bool = False

    # Bell.  ``bell_on`` is the hub's default for every session it opens;
    # given (``bell_on_given``), it is also the own bell set of the session
    # the launch opens, which a launch that joins a hub hands over only then
    # (as ``compact_at_given``).
    bell_on: str = DEFAULT_BELL_EVENTS
    bell_on_given: bool = False

    # CLI memory recycling.
    #
    # Anthropic's bundled ``claude.exe`` leaks committed private bytes per
    # turn: measured 2026-09-01, five idle-to-busy sessions held 173.6 GiB of
    # *private* bytes against 12.2 GiB of working set (14.2x), and the excess
    # was charged against Windows' commit limit while living neither in RAM
    # nor in the pagefile.  Idle sampling showed flat deltas for idle
    # processes and +21.9 MiB over 25 s for the one taking turns, so the
    # growth is per-turn work in the CLI, not the orchestrator and not the
    # browser.  Since the charge is against the *system* commit limit it
    # starves unrelated programs (it blocked a 7 GiB render allocation on a
    # box with 21 GiB of RAM free).
    #
    # The workaround is to periodically disconnect the CLI and reconnect with
    # ``--resume <session>``, which starts a fresh process at its baseline.
    # Only ever done at a turn boundary with no background tasks outstanding
    # -- see SDKBridge._maybe_recycle_cli().
    cli_recycle_at: float = 8.0        # GiB of CLI private bytes; 0 disables
    cli_recycle_cooldown: int = 600    # min secs between recycles
    # Don't recycle unless at least this much is expected back, measured
    # against the private bytes seen just after the last connect.  Stops a
    # session whose *baseline* already exceeds the limit (a huge transcript)
    # from recycling on every single turn and never getting under it.
    cli_recycle_min_reclaim: float = 1.0   # GiB

    # Misc
    append_system_prompt: str | None = None
    mcp_config: str | None = None
    auto_reconnect: bool = False
    debug: bool = False
    log_file: str | None = None         # path to a persistent log file

    # Server
    port: int = DEFAULT_PORT
    # --port was given, rather than the default taken: a launch whose port is
    # busy then refuses to start rather than move (server._launch_keeps_its_port).
    port_given: bool = False
    open_browser: bool = False
    detach: bool = False               # re-launch headless and exit terminal
    auto_shutdown: bool = False        # shut down when all browser tabs close
    session_idle_timeout: int = 300
    # Idle teardown when the last viewer was mobile; 0 = never.
    mobile_idle_timeout: int = 0    # secs a viewer-less session lingers before teardown
    standalone: bool = False           # don't reuse a running hub; force a separate server
    # The non-LAN password as this launch was given it: the value itself, or
    # the file holding it (absolute), never both (_launch_external_password).
    # None = not given; a blank value = no password.  The value is kept out
    # of repr() so no log line can carry it.
    external_password: str | None = field(default=None, repr=False)
    external_password_file: str | None = None
    # Why the launch's password sources give none whatever they hold: both
    # variables set, no flag to settle it.  External access is refused for
    # it, not the launch.
    external_password_problem: str | None = None
    # Outside clients may come in, with the password (_launch_switch).
    external_access: bool = False
    # A connection from a Tailscale address to this machine's own counts as
    # the LAN (server._is_tailnet_connection; _launch_switch).
    trust_tailscale: bool = False
    # Which addresses connect without the password, one of LAN_TRUST_CHOICES
    # (_launch_lan_trust), and why it is "off" when ORCH2_LAN_TRUST named
    # none of them.
    lan_trust: str = "on"
    lan_trust_problem: str | None = None
    # Names a browser may reach the hub by besides those it knows itself
    # (server._HostNames), as host_name_given made them; and what
    # ORCH2_ALLOWED_HOSTS held that names no host, which is left out.
    allowed_hosts: tuple[str, ...] = ()
    allowed_hosts_problem: str | None = None
    # Opening a session whose last turn was cut off finishes that turn by
    # itself.  Off: the tab says it was cut off and waits (see
    # SDKBridge._make_options).  A CLI that dies under a running turn always
    # has the turn finished by its replacement.
    resume_interrupted_turn: bool = False
    # A session a usage limit stops carries on by itself once the limit has
    # reset (limit_resume.py, SDKBridge._arm_limit_resume).  Off: it waits.
    # And whether the launch said either way, which is all a launch that
    # joins a hub hands over: not saying leaves the hub's setting.
    resume_after_limit: bool = False
    resume_after_limit_given: bool = False
    # SESSION_OPTIONS.  What each background agent says is shown in its row of
    # the background panel (SDKBridge._show_background_agent_text).
    bg_agent_messages: bool = SESSION_OPTIONS["bg_agent_messages"]
    # Each report a background agent makes is shown in the chat word for
    # word (SDKBridge._show_agent_report, session.agent_report_from_record).
    verbatim_agent_reports: bool = SESSION_OPTIONS["verbatim_agent_reports"]
    # Which of SESSION_OPTIONS the launch was given, on or off.
    session_options_given: tuple[str, ...] = ()
    agent_name: str | None = None          # cross-account agent identity (agent-comms spec §3)
    # One-shot note prepended to the next prompt (see SDKBridge._with_session_note).
    session_note: str | None = None
    # Free-form labels for the agent registry (see --agent-label).
    agent_labels: dict[str, str] = field(default_factory=dict)
    config_dir: str | None = None      # CLAUDE_CONFIG_DIR override
    cli_path: str | None = None        # claude.exe to run instead of the bundled one
    # The API key this session's CLI is given: the one in the environment of
    # the launch that opened the session, or one the hub remembered for it.
    # Never inherited by another session (server._create_runtime), never put
    # on a command line, and kept out of repr() so no log line can carry it.
    api_key: str | None = field(default=None, repr=False)
    skip_auto_login: bool = False      # internal: child skips the login check
    wait_port: bool = False            # internal: retry binding --port while an old instance releases it (restart)
    start_fresh: bool = False          # internal: open a new conversation, as --no-continue does, but only at startup (restart)
    browser_picker: bool = False       # internal: --resume's picker in the browser, the terminal one having failed (--detach child)


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def _launch_agent_name(flag: str | None) -> str | None:
    """``--agent-name``, else ``ORCH2_AGENT_NAME`` -- read once, by this launch.

    The variable is **consumed**, not just read.  Left in the environment it
    would be inherited by every CLI this process starts, and so by every
    session's own processes: a hub an agent starts for a test would parse it
    as *its* name and take over the registration.  That is the hub-wide
    naming ``--agent-name`` used to have, through the back door.  A blank
    value means "not given", as it does for the flag.
    """
    env = os.environ.pop("ORCH2_AGENT_NAME", None)
    return (flag or "").strip() or (env or "").strip() or None


def _launch_external_password(
        flag: str | None, file_flag: str | None,
) -> tuple[str | None, str | None, str | None]:
    """The non-LAN password as this launch was given it -- ``(value, None,
    None)``, ``(None, file, None)``, ``(None, None, None)``, or ``(None, None,
    problem)`` -- from the first given of
    ``--external-password``, ``--external-password-file``,
    ``ORCH2_EXTERNAL_PASSWORD`` and ``ORCH2_EXTERNAL_PASSWORD_FILE``.  The file
    is made absolute here, ``~`` expanded, against the directory the launch
    runs in: the hub changes directory later, and hands the path to the hubs
    it starts.  Quotes around the variable's path are dropped: cmd's ``set
    VAR="C:\\..."`` keeps them.

    *flag* and *file_flag* are the two flags as argparse gave them (None: not
    given).  A blank flag is given, and means no password; a blank variable is
    not, as an empty one is unset in a shell.  When no flag is given and both
    variables are, one is left over from before and nothing says which, so
    *problem* says so and neither is taken: external access is refused for
    it (server._configured_password), as argparse refuses both flags, but a
    launch for the LAN alone goes ahead.

    Both variables are **consumed**, whichever wins, as ``ORCH2_AGENT_NAME``
    is, and before main() starts anything.  Left in the environment, the
    password would be inherited by everything the hub starts -- each session's
    CLI, its hooks and MCP servers, every command an agent runs -- and one
    ``env`` or ``set`` would print it into a transcript.  The file's path
    would point the way to it.  A hub this one starts is handed the one that
    won in its own environment instead (server._hand_access_over), or,
    when the two disagreed, ``ORCH2_EXTERNAL_PASSWORD_PROBLEM``, consumed
    here too.  A value of quotes alone is none: cmd's ``set VAR=""`` keeps
    them.
    """
    env_value = os.environ.pop(EXTERNAL_PASSWORD_ENV, None)
    env_file = (os.environ.pop(EXTERNAL_PASSWORD_FILE_ENV, None) or "").strip().strip("\"'")
    handed_problem = os.environ.pop(EXTERNAL_PASSWORD_PROBLEM_ENV, None)
    if flag is not None:
        return flag, None, None
    if file_flag is None and handed_problem:
        return None, None, handed_problem
    # cmd's `set VAR=""` keeps the quotes: a value of quotes alone is none.
    if not (env_value or "").strip().strip("\"'"):
        env_value = None
    if file_flag is None and env_value:
        if env_file:
            return None, None, (
                f"{EXTERNAL_PASSWORD_ENV} and {EXTERNAL_PASSWORD_FILE_ENV} are "
                "both set (unset the one you no longer use)")
        return env_value, None, None
    path = file_flag if file_flag is not None else env_file
    if not path.strip():
        return None, None, None
    return None, os.path.abspath(os.path.expanduser(path)), None


def _launch_switch(flag: bool | None, env_name: str) -> bool:
    """One of the launch's on/off settings for outside clients: the flag
    (None: not given), else the variable *env_name* (on/1/true/yes), else
    off.  The variable is consumed, as the password's are: inherited, it
    would bring up a hub an agent starts with this one's settings -- the
    tailnet trusted, or external access on with no password to go with it.
    The next hub is handed it (server._hand_access_over)."""
    env = os.environ.pop(env_name, None)
    if flag is not None:
        return flag
    return (env or "").strip().lower() in ON_WORDS


def _launch_lan_trust(flag: str | None) -> tuple[str, str | None]:
    """``--lan-trust`` as this launch was given it, and why, if it is "off"
    for a variable that named none of LAN_TRUST_CHOICES: the flag (None: not
    given), else ``ORCH2_LAN_TRUST``, else "on".  A variable that names
    none is read as "off", the safest reading: a launch meant to stop
    trusting the LAN must not trust it for a typo.  Quotes around it are
    dropped, as cmd's ``set VAR="..."`` keeps them.  The variable is
    consumed, as the switches' are, and the next hub handed it
    (server._hand_access_over), with the problem, in
    ``ORCH2_LAN_TRUST_PROBLEM``, when there was one."""
    env = os.environ.pop(LAN_TRUST_ENV, None)
    handed_problem = os.environ.pop(LAN_TRUST_PROBLEM_ENV, None)
    if flag is not None:
        return flag, None
    value = (env or "").strip().strip("\"'").strip().lower()
    if not value:
        return "on", None
    if value in LAN_TRUST_CHOICES:
        return value, (handed_problem or None) if value == "off" else None
    return "off", (f"{LAN_TRUST_ENV} is {env.strip()!r}, which is none of "
                   f"{', '.join(LAN_TRUST_CHOICES)}: no address is trusted, "
                   "the safest reading")


def host_name_given(value: str) -> str | None:
    """The host name or address *value* gives, as a browser sends it in
    ``Host`` and the hub compares it (server._HostNames): lower case (as
    ``urlsplit`` gives it), an IPv6 address without its brackets, and any
    scheme, port and trailing dot left off, and an international name in
    the ASCII (``xn--``) form browsers send, by UTS #46 (the ``idna``
    package; Python's own codec is IDNA 2003, which makes ``faß`` another
    name).  None when it names no host: with a path or a user in it, or a
    pattern (``*``, ``*.example.org``) -- names are let in one by one, as
    each one let in is a name another site's page could be served from were
    its DNS someone else's -- or an international name the ``idna`` package
    is not there to convert."""
    text = value.strip()
    with contextlib.suppress(ValueError):    # an address, bracketed or not
        return str(ipaddress.ip_address(text.strip("[]")))
    try:
        parts = urlsplit(text if "://" in text else "//" + text)
        host = parts.hostname
    except ValueError:
        return None
    if not host or parts.username is not None or parts.path not in ("", "/"):
        return None
    host = host.rstrip(".")
    if not host.isascii():
        try:
            import idna
            host = idna.encode(host, uts46=True).decode("ascii")
        except Exception:                     # no idna, or no such name
            return None
        # Again: UTS #46 makes an ideographic or a fullwidth full stop one.
        host = host.rstrip(".")
    return host if re.fullmatch(r"[a-z0-9._:-]+", host) else None


def _without_idna(value: str) -> bool:
    """Whether *value*, which host_name_given took for no host name, may be
    one all the same: an international name, which the ``idna`` package,
    not installed, would have made the ``xn--`` form."""
    import importlib.util
    return not value.isascii() and importlib.util.find_spec("idna") is None


#: What a launch says of an international name it could not take for want
#: of the idna package (_without_idna).
_IDNA_WANTED = ("an international name, which the idna package makes the "
                "xn-- form a browser sends, and it is not installed: install it "
                "(pip install idna), or give that form")


def _allowed_host_arg(value: str) -> str:
    """argparse's type for ``--allowed-host``: host_name_given, or an error
    saying what is wanted."""
    host = host_name_given(value)
    if host is None:
        raise argparse.ArgumentTypeError(
            f"{value!r} is {_IDNA_WANTED}" if _without_idna(value) else
            f"{value!r} is no host name: give the name a browser reaches the "
            "hub by, such as hub.example.org, once per --allowed-host")
    return host


def _launch_allowed_hosts(flags: list[str] | None) -> tuple[tuple[str, ...], str | None]:
    """The names this launch lets a browser reach the hub by besides those
    it knows itself, and what in ``ORCH2_ALLOWED_HOSTS`` names no host:
    the ``--allowed-host`` flags (*flags*, made by _allowed_host_arg; None:
    none given), else the variable's names, comma- or space-separated.  A
    variable's entry that names no host is left out, and said at startup,
    rather than stopping the launch: left in a user's environment, it
    would stop every launch, joining ones too.  The variable is consumed,
    as the other settings for who may reach the hub are, and the next hub
    handed what was resolved (server._hand_access_over), with what was left
    out in ``ORCH2_ALLOWED_HOSTS_PROBLEM``, so that its startup says so
    too."""
    env = os.environ.pop(ALLOWED_HOSTS_ENV, None)
    handed_problem = os.environ.pop(ALLOWED_HOSTS_PROBLEM_ENV, None)
    if flags is not None:
        return tuple(dict.fromkeys(flags)), None
    names, bad = [], []
    for item in re.split(r"[\s,]+", (env or "").strip().strip("\"'")):
        if not item:
            continue
        host = host_name_given(item)
        (names if host else bad).append(host or item)
    problem = (f"{ALLOWED_HOSTS_ENV} holds what names no host, left out: "
               + ", ".join(repr(b) + (f" ({_IDNA_WANTED})" if _without_idna(b) else "")
                           for b in bad)) if bad else handed_problem or None
    return tuple(dict.fromkeys(names)), problem


def _parse_labels(pairs: list[str] | None) -> dict[str, str]:
    """``["lane=b", "role=x"]`` -> ``{"lane": "b", "role": "x"}``.

    A bare word with no ``=`` becomes ``{word: ""}`` rather than an error: the
    labels are for humans and peers to read, and refusing to start a session
    over the shape of an annotation would be out of all proportion.
    """
    out: dict[str, str] = {}
    for raw in pairs or []:
        k, sep, v = str(raw).partition("=")
        k = k.strip()
        if k:
            out[k] = v.strip() if sep else ""
    return out


def parse_args(argv: list[str] | None = None) -> Config:
    """Parse CLI flags and return an immutable Config."""

    ap = argparse.ArgumentParser(
        description="GUI-based Claude orchestrator with a web interface."
    )

    # -- Session --
    ap.add_argument(
        "--initial-prompt", "-p",
        default=None,
        help=(
            "First message for the session this launch opens, sent once it "
            "has connected (and after anything it starts by itself on "
            "resuming). Also when the launch joins a running hub; never to "
            "the other sessions a hub opens, and not re-sent by /cwd, /resume "
            "or a restart. Quote it."
        ),
    )
    ap.add_argument(
        "--no-continue",
        action="store_true",
        help="Start a fresh session instead of resuming the most recent one in cwd.",
    )
    ap.add_argument(
        "--allow-duplicate-session",
        action="store_true",
        help=(
            "Connect even when another Claude process is already resuming the "
            "same session id. Off by default: two agents sharing one session "
            "file and working tree overwrite each other's commits."
        ),
    )
    ap.add_argument(
        "--disable-prompt-cache",
        action="store_true",
        help=(
            "Disable Claude prompt caching in the CLI (sets DISABLE_PROMPT_CACHING). "
            "Workaround for the bundled CLI's 'ttl=1h cache_control must not come "
            "after ttl=5m' API 400 that can hit long resumed sessions. Costs cache "
            "savings; leave off unless you hit that error."
        ),
    )
    ap.add_argument(
        "--no-replay",
        action="store_true",
        help=(
            "When resuming, do NOT replay prior user/assistant messages into "
            "the backscroll."
        ),
    )
    ap.add_argument(
        "--resume",
        nargs="?",
        const=_PICKER_SENTINEL,
        default=None,
        metavar="SESSION_ID",
        help=(
            "Resume a specific session by id. Pass --resume with no value to "
            "open an interactive picker (a full-screen TUI in the terminal, "
            "or the in-browser picker when not run from a terminal)."
        ),
    )
    ap.add_argument(
        "--copy",
        action="store_true",
        help=(
            "Open a full-screen TUI to copy a session from another Claude "
            "account (.claude directory) into the current one, then resume it. "
            "The destination is the account of the current CLAUDE_CONFIG_DIR."
        ),
    )

    # -- Model & effort --
    ap.add_argument(
        "--effort",
        type=str.lower,
        default=None,
        metavar="LEVEL",
        help=(
            f"Thinking effort level, e.g. {', '.join(EFFORT_LEVELS)}; any "
            "level the CLI knows is accepted. 'auto' (or omit) means don't "
            "pass an effort parameter; the model uses its own default."
        ),
    )
    ap.add_argument(
        "--model",
        default=None,
        help="Model id to use (e.g. claude-opus-4-8). "
             "Run --list-models for the current list.",
    )
    ap.add_argument(
        "--list-models",
        action="store_true",
        help="List available models and exit.",
    )
    ap.add_argument(
        "--cwd",
        type=_unmangled_path,
        default=None,
        help=(
            "Working directory Claude operates in. Default: the directory "
            "you launch from. A --resume'd session runs in its own "
            "directory regardless."
        ),
    )
    ap.add_argument(
        "--no-thinking",
        action="store_true",
        help="Disable extended thinking entirely at the API level.",
    )

    # -- Context / compaction --
    ap.add_argument(
        "--compact-at",
        type=_positive_int,
        default=None,
        help=(
            f"With --auto-compact, the CLI compacts when the context reaches "
            f"this many tokens. Default derived from model: "
            f"{DEFAULT_COMPACT_THRESHOLD_1M} for 1M-context, "
            f"{DEFAULT_COMPACT_THRESHOLD} otherwise."
        ),
    )
    ap.add_argument(
        "--auto-compact",
        dest="no_compact",
        action="store_false",
        # None, not True: a launch must tell "--no-compact given" from "neither
        # given" to hand over only what it was given. Resolved to True below.
        # Set here, on the first action with this dest: argparse takes the
        # default from that one.
        default=None,
        help="Have the CLI compact at --compact-at (off by default).",
    )
    ap.add_argument(
        "--no-compact",
        dest="no_compact",
        action="store_true",
        default=None,
        help="(Default.) Leave the CLI to compact at its own default, near "
             "the end of the model's context window.",
    )
    ap.add_argument(
        "--max-context-tokens",
        type=int,
        default=0,
        help=(
            "Cap context window at ~N tokens via rolling-window trim. "
            "0 = disabled."
        ),
    )

    # -- Tools & permissions --
    ap.add_argument(
        "--permission-mode",
        choices=["bypassPermissions", "acceptEdits", "default", "plan"],
        default="bypassPermissions",
        help="Tool permission mode. Default: bypassPermissions.",
    )
    ap.add_argument(
        "--allowed-tool",
        action="append",
        default=[],
        metavar="NAME",
        help="Restrict to these tools (repeatable). Omit to allow all.",
    )
    ap.add_argument(
        "--disallowed-tool",
        action="append",
        default=[],
        metavar="NAME",
        help="Block specific tools (repeatable).",
    )

    # -- MCP & system prompt --
    ap.add_argument(
        "--append-system-prompt",
        default=None,
        metavar="TEXT",
        help="Extra instructions appended to the system prompt.",
    )
    ap.add_argument(
        "--mcp-config",
        default=None,
        metavar="PATH_OR_JSON",
        help="MCP servers config: a path to a JSON file or an inline JSON "
        "string (lets the orchestrator act as an MCP client).",
    )

    # -- Display --
    ap.add_argument(
        "--show-thinking",
        action="store_true",
        help="Start thinking blocks expanded instead of collapsed to a "
             "one-line summary (they stay click-to-toggle either way).",
    )
    ap.add_argument(
        "--show-full-commands",
        action="store_true",
        help="Display Bash command body inline.",
    )
    ap.add_argument(
        "--show-tool-output",
        action="store_true",
        help="Print full tool result content inline.",
    )
    ap.add_argument(
        "--show-tool-everything",
        action="store_true",
        help="Convenience: --show-full-commands AND --show-tool-output.",
    )
    ap.add_argument(
        "--show-tasks",
        choices=("off", "compact", "full", "full+output"),
        default="compact",
        help="Non-Bash tool activity display. Default: compact.",
    )
    ap.add_argument(
        "--show-edits",
        choices=("off", "compact", "full"),
        default="compact",
        help="Edit tool call display. Default: compact.",
    )
    ap.add_argument(
        "--ascii-only",
        action="store_true",
        help="Use ASCII markers instead of Unicode.",
    )

    ap.add_argument(
        "--collapse-tools",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Auto-collapse consecutive tool/thinking blocks.",
    )
    ap.add_argument(
        "--collapse-threshold",
        type=int, default=3, metavar="N",
        help="Number of blocks to show before collapsing (default: 3).",
    )
    ap.add_argument(
        "--max-dom-messages",
        type=int, default=2000, metavar="N",
        help="Max DOM elements in the chat backscroll before trimming old ones. 0 = never trim. Default: 2000.",
    )
    ap.add_argument(
        "--bg-agent-messages",
        dest="bg_agent_messages",
        action="store_true",
        # None, not True: a launch must tell "not given" from "turned on"
        # to hand over only what it was given (SESSION_OPTIONS).
        default=None,
        help=(
            "The default: what each background agent says is shown word for "
            "word, as it says it, in its row of the background panel -- the "
            "latest under the row, and everything so far when you click it "
            "-- and stays there after it finishes, for as long as the row is "
            "shown.  Its text only: not its tool calls, their results or its "
            "thinking.  Applies to every session a hub opens when the hub is "
            "started with it or --no-bg-agent-messages; a launch that joins "
            "a running hub with either sets it for the session it opens, and "
            "without either leaves the hub's.  /bg-agent-messages turns it "
            "on or off for one session."
        ),
    )
    ap.add_argument(
        "--no-bg-agent-messages",
        dest="bg_agent_messages",
        action="store_false",
        default=None,
        help="A background agent's row shows only its current step, not what "
             "it says.",
    )
    ap.add_argument(
        "--verbatim-agent-reports",
        dest="verbatim_agent_reports",
        action="store_true",
        default=None,           # as --bg-agent-messages's
        help=(
            "Each time a background agent stops -- finished, failed, stopped, "
            "or waiting on background work of its own -- show the report it "
            "makes, word for word, in the chat, as a block of the agent's "
            "own, before the session's reply to it: the user otherwise sees "
            "only what the session makes of it.  Drawn by the hub, so it "
            "costs no tokens, and drawn again when the history is.  Applies "
            "to every session a hub opens when the hub is started with it or "
            "--no-verbatim-agent-reports; a launch that joins a running hub "
            "with either sets it for the session it opens, and without "
            "either leaves the hub's.  /verbatim-agent-reports turns it on or "
            "off for one session."
        ),
    )
    ap.add_argument(
        "--no-verbatim-agent-reports",
        dest="verbatim_agent_reports",
        action="store_false",
        default=None,
        help="The default: a background agent's report reaches you as the "
             "session tells it.",
    )
    ap.add_argument(
        "--confirm-close",
        action="store_true",
        help="Ask before a tab closes while its session is not resting idle: "
             "working, connecting or compacting, running background tasks, "
             "waiting on a scheduled loop, or showing an error -- whatever "
             "gives the tab a coloured dot. For the whole hub: a launch that "
             "joins a running hub turns it on there too.",
    )

    # -- Bell --
    ap.add_argument(
        "--bell", "--bell-on",
        dest="bell_on",
        nargs="+",
        default=DEFAULT_BELL_EVENTS,
        metavar="EVENT",
        help=(
            "Bell events to ring on, as separate words or one comma-/space-"
            "separated string (e.g. '--bell turn-done bg-done' or "
            "'--bell \"turn-done,bg-done\"'). "
            f"Valid: {', '.join(sorted(BELL_EVENT_NAMES))}. "
            "Bare names REPLACE the set; '+event'/'-event' add to / remove "
            "from the defaults (e.g. '+turn-done'). "
            "Shortcuts: 'all' enables every event, 'none' disables the bell. "
            "(--bell-on is accepted as an alias for backward compatibility.)"
        ),
    )

    # -- API status --
    ap.add_argument(
        "--status-url",
        default="https://status.claude.com/api/v2/summary.json",
        help="Anthropic Statuspage.io summary feed.",
    )

    # -- Resilience --
    ap.add_argument(
        "--auto-reconnect",
        action="store_true",
        help=(
            "Reconnect after *any* failed turn. A CLI that exits is always "
            "recovered from automatically; this widens it to turns that "
            "failed for other reasons."
        ),
    )
    ap.add_argument(
        "--cli-recycle-at",
        type=float,
        default=8.0,
        metavar="GIB",
        help=(
            "Recycle the bundled claude.exe (disconnect + resume) once its "
            "private bytes reach this many GiB. Works around an upstream "
            "per-turn commit leak in the CLI. Only ever fires at a turn "
            "boundary with no background tasks running. Default: 8. "
            "0 disables."
        ),
    )
    ap.add_argument(
        "--no-cli-recycle",
        action="store_true",
        help="Never recycle the CLI on memory growth (same as --cli-recycle-at 0).",
    )
    ap.add_argument(
        "--cli-recycle-cooldown",
        type=int,
        default=600,
        metavar="SECS",
        help=(
            "Minimum seconds between CLI recycles. Default: 600 (10 min). "
            "Resuming a large transcript is not free, so this bounds the cost."
        ),
    )
    ap.add_argument(
        "--no-wakeup",
        dest="wakeup_enabled",
        action="store_false",
        default=True,
        help=(
            "Disable honouring the model's ScheduleWakeup tool calls. By "
            "default the orchestrator re-injects a scheduled prompt as a fresh "
            "turn after the requested delay (keeps autonomous loops alive, "
            "including while background tasks run)."
        ),
    )

    # -- Claude Code CLI --
    ap.add_argument(
        "--cli-path",
        type=_unmangled_path,
        default=None,
        metavar="PATH",
        help=(
            "Run this Claude Code binary instead of the one bundled with the "
            "Agent SDK. The SDK pins a CLI version, so a model released after "
            "that pin is rejected with 'does not support this model; version "
            "X or newer is required' until the SDK catches up -- this is the "
            "way out. Unset (the default) uses the bundled CLI."
        ),
    )

    # -- Config directory --
    ap.add_argument(
        "--config-dir",
        type=_unmangled_path,
        default=None,
        metavar="PATH",
        help=(
            "Override CLAUDE_CONFIG_DIR (where sessions and credentials are stored). "
            "Use this to run an instance under a different Claude account. "
            "Give the full path, or one starting with ~: a relative path, here "
            "or in CLAUDE_CONFIG_DIR when this is not given, stops the launch."
        ),
    )

    # -- Debug --
    ap.add_argument(
        "--debug",
        action="store_true",
        help="Print extra diagnostic messages.",
    )
    ap.add_argument(
        "--log-file",
        type=_unmangled_path,
        default=None,
        metavar="PATH",
        help="Write all log output to PATH (appends). Useful for diagnosing crashes when the terminal closes.",
    )

    # -- Server --
    ap.add_argument(
        "--port",
        type=_port_number,
        default=None,
        help=(
            f"HTTP server port. Default: {DEFAULT_PORT}. When it is busy and no "
            "hub of yours there can be joined, a launch given --port, or with "
            "external access on, or --trust-tailscale, refuses to start, naming "
            "what holds the port: whoever reaches the hub by that port could not "
            "find it on another. Any other launch starts on a free port instead, "
            "and says so. 0: a free port the system picks."
        ),
    )
    ap.add_argument(
        "--open",
        action="store_true",
        help="Open the browser automatically after starting.",
    )
    ap.add_argument(
        "--detach",
        action="store_true",
        help=(
            "Launch the server in the background and exit the terminal. "
            "Implies --open."
        ),
    )
    ap.add_argument(
        "--auto-shutdown",
        action="store_true",
        help="Shut down when all browser tabs close (auto-set by --detach).",
    )
    ap.add_argument(
        "--no-auto-shutdown",
        action="store_true",
        help=(
            "Never auto-shut-down when all tabs close, even under --open / "
            "--detach (which normally imply --auto-shutdown). The server keeps "
            "running until stopped explicitly."
        ),
    )
    ap.add_argument(
        "--session-idle-timeout",
        type=int,
        default=300,
        metavar="SECS",
        help=(
            "Seconds a session with zero viewers keeps running before it is "
            "torn down. Default: 300 (5 min). 0 disables idle teardown."
        ),
    )
    ap.add_argument(
        "--mobile-idle-timeout",
        type=int,
        default=0,
        metavar="SECONDS",
        help=(
            "Idle teardown for a session whose last viewer was put to sleep "
            "by its browser: a phone or tablet, or a tab whose connection "
            "ended without it saying it was leaving (Chrome freezing or "
            "discarding it, the computer sleeping, the network dropping). "
            "Default: 0 (never). Phones suspend their browser within a "
            "minute or two of the screen locking, and Chrome discards "
            "background tabs to save memory, so the ordinary "
            "--session-idle-timeout reaps a session its viewer is still "
            "using. Set a positive value to reap those sessions too."
        ),
    )
    ap.add_argument(
        "--standalone",
        action="store_true",
        help=(
            "Start a separate server instead of joining an already-running "
            "hub on the same port/account. By default a launch reuses a "
            "running hub, adding its session there."
        ),
    )
    ap.add_argument(
        "--agent-label",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help=(
            "Attach a label to the registry entry of the session this launch "
            "opens; repeatable. Shown by `python -m agent_comms list`, so a peer can "
            "tell which session is which without messaging it to find out. The "
            "registry never interprets these -- e.g. --agent-label lane=b "
            "--agent-label role=reviewer.  Per session, like --agent-name: "
            "never passed on to the other sessions a hub opens, handed to a hub "
            "that is already running, and remembered with the session."
        ),
    )
    ap.add_argument(
        "--session-note",
        default=None,
        help=(
            "One-line note prepended to this session's NEXT prompt, once. "
            "Used by /move to tell a copied session that it moved: its "
            "transcript still holds absolute paths into the old directory, "
            "and those paths still resolve, so nothing else would reveal it."
        ),
    )
    ap.add_argument(
        "--agent-name",
        default=None,
        metavar="NAME",
        help=(
            "The name of the session this launch opens: its identity in the "
            "cross-account agent registry (see agent-comms' docs/spec.md) and "
            "the name other Claude sessions see in ListAgents / SendMessage.  "
            "Per session -- it names only the session this launch opens, "
            "including one opened in a hub that is already running, never the "
            "other sessions a hub opens -- and remembered with that session, "
            "so it keeps the name when reopened.  Without it the registry "
            "identity is inherited on resume, adopted if exactly one non-live "
            "identity is registered for this directory, or created; if several "
            "are registered the session REFUSES to guess and lists them, "
            "because adopting the wrong one silently inherits another agent's "
            "messages and halt state.  Falls back to the ORCH2_AGENT_NAME "
            "environment variable, which this launch then removes so the "
            "sessions it starts do not inherit it."
        ),
    )
    ap.add_argument(
        "--resume-interrupted-turn",
        dest="resume_interrupted_turn",
        action="store_true",
        default=False,
        help=(
            "When you open a session whose last turn was cut off (the hub "
            "stopped, the machine restarted, an idle teardown), have it "
            "finish that turn by itself, as it did before 2026-09-29.  By "
            "default it waits: the tab says which turn was cut off, and "
            "'continue' picks it up.  A session whose CLI dies in the middle "
            "of a turn always finishes that turn, and so does one moved with "
            "/move."
        ),
    )
    ap.add_argument(
        "--no-resume-interrupted-turn",
        dest="resume_interrupted_turn",
        action="store_false",
        help="The default: an opened session does not finish a cut-off turn "
             "by itself.",
    )
    ap.add_argument(
        "--resume-after-limit",
        dest="resume_after_limit",
        action="store_true",
        # None, not False: a launch must tell "not given" from "turned off"
        # to hand over only what it was given.  Resolved below.
        default=None,
        help=(
            "When a usage limit (the 5-hour session limit, a weekly limit) "
            "stops a session, have it carry on by itself a minute after the "
            "limit resets, with a prompt that says so and repeats the last "
            "prompt it was given.  Also picks up a session that was already "
            "stopped by a limit when it is opened, unless the reset is more "
            "than 12 hours past.  A session waiting on a reset survives the "
            "idle teardown and a hub restart.  Applies to every session a hub "
            "opens when the hub is started with it.  A launch that joins a "
            "running hub with it (or with --no-resume-after-limit) sets it for "
            "the session it opens, and without either leaves the hub's; "
            "/resume-after-limit turns it on or off for one session."
        ),
    )
    ap.add_argument(
        "--no-resume-after-limit",
        dest="resume_after_limit",
        action="store_false",
        default=None,
        help="The default: a session a usage limit stops waits for you.",
    )
    ap.add_argument(
        "--external-access",
        choices=EXTERNAL_ACCESS_CHOICES,
        default=None,
        help=(
            "Allow connections from outside the LAN.  Default: off — public "
            "IPs are refused outright.  Turning it on ALSO requires a password "
            "(--external-password-file or --external-password); on without one is "
            "refused with a warning rather than left open.  Falls back to the "
            "ORCH2_EXTERNAL_ACCESS env var when omitted.  Private/loopback "
            "clients are unaffected and never need a password.  The hub "
            "serves plain HTTP: from outside, the password and everything "
            "after it cross the network unencrypted, so prefer a VPN to a "
            "forwarded port."
        ),
    )
    # Two ways of giving one password: both at once is a mistake.
    password_flags = ap.add_mutually_exclusive_group()
    password_flags.add_argument(
        "--external-password-file",
        default=None,
        metavar="PATH",
        help=(
            "A file holding the password for non-LAN access, required by "
            "--external-access on: the password and nothing else, as UTF-8 "
            "text (whitespace around it, the newline after it included, does "
            "not count).  Read at startup, and again by a restart.  Better "
            "than --external-password, which puts the password on the command "
            "line, where every process on the machine can read it.  Keep the "
            "file where only you can read it.  Falls back to the "
            "ORCH2_EXTERNAL_PASSWORD_FILE env var.  A file that is missing, "
            "unreadable or empty is no password: external access is refused."
        ),
    )
    password_flags.add_argument(
        "--external-password",
        default=None,
        help=(
            "Password for non-LAN access, required by --external-access on.  "
            "Connections from private/loopback IPs are always allowed; public "
            "IPs need HTTP Basic Auth with this password (leave the username "
            "blank).  On the command line any process on the machine can read "
            "it: --external-password-file is better.  Falls back to the "
            "ORCH2_EXTERNAL_PASSWORD env var (with ORCH2_EXTERNAL_PASSWORD_FILE "
            "set too, neither is taken, and outside clients are refused).  "
            "There is no built-in default: a shipped password is not a secret."
        ),
    )
    ap.add_argument(
        "--trust-tailscale",
        action="store_true",
        default=None,
        help=(
            "Let a connection in with no password, as one from the LAN is, "
            "when it comes from a Tailscale address (100.64.0.0/10) to the "
            "address of this machine's own Tailscale interface: your phone "
            "on your tailnet, say.  Both ends are checked, as 100.64.0.0/10 "
            "is also carrier-grade NAT's range.  Off by default: "
            "a tailnet can hold devices shared with you, or other people's.  "
            "Works whether --external-access is on or off.  Falls back to the "
            "ORCH2_TRUST_TAILSCALE env var (on/1/true/yes)."
        ),
    )
    ap.add_argument(
        "--no-trust-tailscale",
        dest="trust_tailscale",
        action="store_false",
        default=None,
        help="The default: a Tailscale address is an outside one, like any "
             "other not on the LAN.  Overrides ORCH2_TRUST_TAILSCALE.",
    )
    ap.add_argument(
        "--lan-trust",
        choices=LAN_TRUST_CHOICES,
        default=None,
        help=(
            "Which addresses connect with no password: 'on' (the default) the "
            "LAN's and this machine's; 'loopback' this machine's alone; 'off' "
            "none -- every browser signs in with the external password, this "
            "machine's too, and the hub's own launches show it a token only "
            "your user can read.  A request a proxy passed on (one carrying "
            "X-Forwarded-For, Forwarded, Via and the like) needs the password "
            "whatever this says.  For a proxy or tunnel that says nothing of "
            "its visitors: 'loopback' when it runs on another machine, or for "
            "a subnet router; 'off' when it runs on this one.  Falls back to "
            "the ORCH2_LAN_TRUST env var."
        ),
    )
    ap.add_argument(
        "--allowed-host",
        action="append",
        type=_allowed_host_arg,
        default=None,
        metavar="NAME",
        help=(
            "A name a browser may reach the hub by besides those it knows "
            "itself (localhost, any IP address, this machine's name, its "
            ".local and full names, and its Tailscale name): a reverse "
            "proxy's domain, a dynamic-DNS name, a name your router gives the "
            "machine.  Repeat it for each.  A page at any other name is "
            "refused, as it could be another site's that its DNS made point "
            "here (DNS rebinding).  Falls back to the ORCH2_ALLOWED_HOSTS "
            "env var (names separated by commas or spaces)."
        ),
    )
    ap.add_argument(
        "--skip-auto-login",
        action="store_true",
        help=argparse.SUPPRESS,  # internal: --detach child, parent already checked
    )
    ap.add_argument(
        # internal: a restart's replacement -- --take-over from a hub that
        # hands the port over (server._TakeOver), --wait-port from a hub of
        # before that, which exits whatever the replacement does
        "--wait-port", "--take-over",
        dest="wait_port",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    ap.add_argument(
        "--start-fresh",
        action="store_true",
        help=argparse.SUPPRESS,  # internal: restart child replacing a new conversation
    )
    ap.add_argument(
        "--browser-picker",
        action="store_true",
        help=argparse.SUPPRESS,  # internal: --detach child of a launch whose terminal picker could not run
    )

    args = ap.parse_args(argv)
    # First: it takes the variables for outside clients out of the
    # environment.
    external_password, external_password_file, external_password_problem = (
        _launch_external_password(args.external_password, args.external_password_file))
    external_access = _launch_switch(
        None if args.external_access is None else args.external_access == "on",
        EXTERNAL_ACCESS_ENV)
    trust_tailscale = _launch_switch(args.trust_tailscale, TRUST_TAILSCALE_ENV)
    lan_trust, lan_trust_problem = _launch_lan_trust(args.lan_trust)
    allowed_hosts, allowed_hosts_problem = _launch_allowed_hosts(args.allowed_host)

    # --list-models: print available models and exit.  Prefer the live list
    # from the API; fall back to the hardcoded set if it can't be fetched.
    if args.list_models:
        # Before main() adopts the account: --config-dir is passed explicitly.
        models = fetch_available_models(config_dir=args.config_dir) or KNOWN_MODELS
        print("Available models:")
        for model_id, desc in models:
            print(f"  {model_id:28s} {desc}")
        raise SystemExit(0)

    # --show-tool-everything is a convenience that flips both detail flags.
    if args.show_tool_everything:
        args.show_full_commands = True
        args.show_tool_output = True

    # Fill compact-at from the model when the user didn't specify.
    compact_at = args.compact_at
    if compact_at is None:
        compact_at = default_compact_at(args.model)
    no_compact = True if args.no_compact is None else args.no_compact

    return Config(
        initial_prompt=args.initial_prompt,
        no_continue=args.no_continue,
        allow_duplicate_session=args.allow_duplicate_session,
        resume=args.resume,
        copy=args.copy,
        no_replay=args.no_replay,
        disable_prompt_cache=args.disable_prompt_cache,
        cwd=str(Path(args.cwd if args.cwd is not None else ".").resolve()),
        cwd_given=args.cwd is not None,
        model=args.model,
        effort=args.effort,
        no_thinking=args.no_thinking,
        permission_mode=args.permission_mode,
        allowed_tools=list(args.allowed_tool),
        disallowed_tools=list(args.disallowed_tool),
        compact_at=compact_at,
        auto_compact=not no_compact,
        compact_at_given=args.compact_at is not None,
        auto_compact_given=args.no_compact is not None,
        max_context_tokens=args.max_context_tokens,
        status_url=args.status_url,
        show_thinking=args.show_thinking,
        show_full_commands=args.show_full_commands,
        show_tool_output=args.show_tool_output,
        show_tool_everything=args.show_tool_everything,
        show_tasks=args.show_tasks,
        show_edits=args.show_edits,
        ascii_only=args.ascii_only,
        collapse_tools=args.collapse_tools,
        collapse_threshold=max(1, args.collapse_threshold),
        max_dom_messages=max(0, args.max_dom_messages),
        confirm_close=bool(args.confirm_close),
        # A list when given (nargs="+"); the default, a string, when not.
        bell_on=(
            " ".join(args.bell_on)
            if isinstance(args.bell_on, list)
            else args.bell_on
        ),
        bell_on_given=isinstance(args.bell_on, list),
        append_system_prompt=args.append_system_prompt,
        mcp_config=args.mcp_config,
        auto_reconnect=args.auto_reconnect,
        cli_recycle_at=(0.0 if args.no_cli_recycle else max(0.0, args.cli_recycle_at)),
        cli_recycle_cooldown=max(0, args.cli_recycle_cooldown),
        wakeup_enabled=args.wakeup_enabled,
        debug=args.debug,
        log_file=args.log_file,
        port=DEFAULT_PORT if args.port is None else args.port,
        port_given=args.port is not None,
        open_browser=args.open or args.detach,
        detach=args.detach,
        auto_shutdown=(
            not args.no_auto_shutdown
            and (args.auto_shutdown or args.open or args.detach)
        ),
        session_idle_timeout=args.session_idle_timeout,
        mobile_idle_timeout=args.mobile_idle_timeout,
        standalone=args.standalone,
        external_password=external_password,
        external_password_file=external_password_file,
        external_password_problem=external_password_problem,
        external_access=external_access,
        trust_tailscale=trust_tailscale,
        lan_trust=lan_trust,
        lan_trust_problem=lan_trust_problem,
        allowed_hosts=allowed_hosts,
        allowed_hosts_problem=allowed_hosts_problem,
        resume_interrupted_turn=args.resume_interrupted_turn,
        resume_after_limit=bool(args.resume_after_limit),
        resume_after_limit_given=args.resume_after_limit is not None,
        # Each at its default unless given, on or off; a launch hands over
        # only those it was given.
        **{name: default if getattr(args, name) is None else getattr(args, name)
           for name, default in SESSION_OPTIONS.items()},
        session_options_given=tuple(name for name in SESSION_OPTIONS
                                    if getattr(args, name) is not None),
        agent_name=_launch_agent_name(args.agent_name),
        session_note=args.session_note,
        agent_labels=_parse_labels(args.agent_label),
        config_dir=args.config_dir,
        # Absolute now, against the directory it was typed in: a launch that
        # joins a running hub hands it over, and the hub would otherwise read
        # a relative path against its own directory.
        cli_path=os.path.abspath(args.cli_path) if args.cli_path else None,
        skip_auto_login=args.skip_auto_login,
        wait_port=args.wait_port,
        start_fresh=args.start_fresh,
        browser_picker=args.browser_picker,
    )
