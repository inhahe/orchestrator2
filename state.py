"""Shared mutable state and status serialisation helpers.

The State dataclass is the single mutable truth for the running session.
Helper functions convert it into JSON-serialisable dicts for the frontend
(status bar, panel data).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import time

import bg_stall
import text_store
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from account import account_dir, cli_config_dir, credentials_path
from config import (
    MARKERS,
    RL_TYPE_LABEL,
    SESSION_OPTIONS,
    SUBSCRIPTION_RL_TYPES,
    Config,
    bell_spec,
    model_context_window,
    parse_bell_events,
)

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Formatting helpers (pure functions, no side-effects)
# ---------------------------------------------------------------------------

def fmt_duration(seconds: float) -> str:
    """Colon-separated elapsed clock: ``0:00:04``, ``0:02:28``, ``6:09:26``.
    The page's ``Util.formatDuration`` writes the same, as it ticks on:
    fractions dropped, and a negative time, or no number at all (NaN), is
    ``0:00:00``."""
    total = int(seconds) if seconds > 0 else 0
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def is_rate_limited(state: "State", now_ts: int | None = None) -> bool:
    """Whether *state*'s session is stopped by a usage limit still in force:
    rejected, with a reset still to come.  *now_ts*: the time to judge by
    (epoch seconds), else now."""
    now = int(time.time()) if now_ts is None else now_ts
    return bool(state.rate_limit_status == "rejected"
                and state.rate_limit_resets_at
                and state.rate_limit_resets_at > now)


def fmt_tok(n: int) -> str:
    """Compact token count: ``42``, ``3k``, ``175k``, ``1M``, ``1.25M``."""
    if n >= 1_000_000:
        whole = n / 1_000_000
        return f"{whole:.0f}M" if whole >= 10 or whole == int(whole) else f"{whole:.2f}M"
    if n >= 1_000:
        return f"{n // 1000}k"
    return str(n)


def fmt_reset_time(ts: int) -> str:
    """Format a unix timestamp as compact local time.

    Same-day → ``H:MMam/pm``.  Other day → ``mmm DD H:MMam/pm``.
    """
    try:
        when = time.localtime(ts)
    except (OverflowError, OSError, ValueError):
        return str(ts)
    now = time.localtime()
    if when.tm_year == now.tm_year and when.tm_yday == now.tm_yday:
        return time.strftime("%I:%M%p", when).lstrip("0").lower()
    return time.strftime("%b %d %I:%M%p", when).replace(" 0", " ").lower()


def mark(key: str, *, ascii_only: bool = False) -> str:
    """Return a status marker, respecting *ascii_only* mode."""
    u, a = MARKERS.get(key, ("?", "?"))
    return a if ascii_only else u


def _get(obj: Any, key: str, default: int = 0) -> int:
    """Read an int key from a dict or SDK object.

    Returns *default* on a missing key **or** an explicit ``None`` value.
    The Anthropic usage payload sends ``null`` for cache fields when there's
    no cache activity, so ``obj.get(key, 0)`` can return ``None`` and the
    subsequent ``None + int`` would crash the turn.
    """
    if isinstance(obj, dict):
        val = obj.get(key, default)
    else:
        val = getattr(obj, key, default)
    return val if isinstance(val, (int, float)) else default


def call_context_tokens(usage: dict[str, Any] | None) -> int:
    """The size of the context one API call was sent, from that call's
    *usage* (an ``AssistantMessage``'s): its input tokens, cached or not.
    0 for a message no call produced (the CLI's own, which carry zeros).

    Not a ``ResultMessage``'s: the CLI adds every call of the turn into that
    one, so it grows with the number of calls, not with the context.  The
    count the CLI compacts by starts from this one, and adds the call's
    output and whatever has been appended since.
    """
    if not usage:
        return 0
    return (_get(usage, "input_tokens")
            + _get(usage, "cache_read_input_tokens")
            + _get(usage, "cache_creation_input_tokens"))


def session_compaction(state: Any, config: Any) -> tuple[int, bool]:
    """(threshold, on): a session's compaction.  What a launch or
    ``/autocompact`` set on its *state* (``_compact_at``, ``_auto_compact``),
    else its *config*'s defaults.  The one rule for what the CLI is started
    with (``SDKBridge._compaction_env``) and what ``/autocompact`` reports."""
    return (getattr(state, "_compact_at", config.compact_at),
            getattr(state, "_auto_compact", config.auto_compact))


def humanize_size(text: str) -> str:
    """Return a human-readable size hint like ``42 lines, 1.2k chars``."""
    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    if lines == 0 and text:
        lines = 1
    chars = len(text)
    char_str = f"{chars / 1000:.1f}k chars" if chars >= 1000 else f"{chars} chars"
    return f"{lines} line{'s' if lines != 1 else ''}, {char_str}"


# ---------------------------------------------------------------------------
# Authentication & subscription detection
# ---------------------------------------------------------------------------

def detect_subscription() -> bool:
    """Best-effort subscription detection.

    Returns True unless an API-mode env var is set (ANTHROPIC_API_KEY,
    CLAUDE_CODE_USE_BEDROCK, CLAUDE_CODE_USE_VERTEX).
    """
    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return False
    for v in ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"):
        val = os.environ.get(v, "").strip().lower()
        if val and val not in ("0", "false", "no"):
            return False
    return True


def detect_subscription_plan(config_dir: str | None = None) -> str | None:
    """Read the plan name from OAuth credentials, distinguishing Max 5x/20x.

    ``config_dir`` is the account to read; without it, the hub's.
    """
    path = credentials_path(config_dir)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    if not isinstance(oauth, dict):
        return None
    plan = oauth.get("subscriptionType")
    if not isinstance(plan, str) or not plan:
        return None
    tier = oauth.get("rateLimitTier")
    if isinstance(tier, str) and plan.lower() == "max":
        m = re.search(r"(\d+x)$", tier)
        if m:
            return f"{plan} {m.group(1)}"
    return plan


def global_config_path(config_dir: str | None = None) -> Path:
    """The Claude CLI's own config file for an account: its ``.claude.json``.

    *config_dir* is the account (a session's own); without one, the hub's.
    The CLI keeps the file in its ``CLAUDE_CONFIG_DIR`` when it is given one,
    and in the home directory -- beside ``~/.claude``, not in it -- when it is
    not, which is how every CLI on the default account is started
    (``account.cli_config_dir``).  A legacy ``.config.json`` in the config dir
    wins over both, as it does for the CLI.
    """
    legacy = account_dir(config_dir) / ".config.json"
    if legacy.is_file():
        return legacy
    cli_dir = cli_config_dir(config_dir)
    return (Path(cli_dir) if cli_dir else Path.home()) / ".claude.json"


def detect_account_info(config_dir: str | None = None) -> dict[str, Any]:
    """Read the signed-in account details from the CLI's ``.claude.json``.

    Returns a dict with whatever could be gathered (all keys optional):
    ``email``, ``display_name``, ``org_name``, ``org_type`` (e.g.
    ``claude_max``), ``org_role``, ``config_dir`` (always present).  The
    ``.claude.json`` file stores these under ``oauthAccount``.  Secrets (the
    OAuth token in ``.credentials.json``) are deliberately never read here.

    ``config_dir`` scopes the read to a specific account (a cross-account hub
    runtime's dir); without it the hub's account is used.  Where the file is:
    ``global_config_path``.
    """
    cfg = account_dir(config_dir)
    info: dict[str, Any] = {"config_dir": str(cfg)}
    try:
        with open(global_config_path(config_dir), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return info
    oauth = data.get("oauthAccount") if isinstance(data, dict) else None
    if not isinstance(oauth, dict):
        return info
    email = oauth.get("emailAddress")
    if isinstance(email, str) and email:
        info["email"] = email
    for src, dst in (
        ("displayName", "display_name"),
        ("organizationName", "org_name"),
        ("organizationType", "org_type"),
        ("organizationRole", "org_role"),
    ):
        val = oauth.get(src)
        if isinstance(val, str) and val:
            info[dst] = val
    return info


#: The ``apiKeySource`` of a key in the CLI's environment, which is where a
#: session's own key (``Config.api_key``) goes.
OWN_KEY_SOURCE = "ANTHROPIC_API_KEY"

#: When the hub began counting what sessions spend on API keys
#: (``State.key_cost_usd``): turns before it are not in the figure.
KEY_COST_COUNTED_SINCE = "2026-10-14"

# How each ``apiKeySource`` is named to the user.
_API_KEY_SOURCE_NAMES = {
    "ANTHROPIC_API_KEY": "ANTHROPIC_API_KEY",
    "apiKeyHelper": "apiKeyHelper",
    "/login managed key": "Anthropic Console sign-in",
}


def addressable_name(agent_name: str | None, pending_rename: str | None,
                     human_title: str | None) -> str | None:
    """The name other Claude sessions know a session by, from its parts.

    What ``ListAgents`` shows and ``SendMessage`` addresses, and so what
    renaming the session would replace.  In order: its explicit agent name
    (``--agent-name``, or remembered for it), else a ``/rename`` still to be
    applied, else the title a person gave it -- never the AI summary, which
    the CLI itself withholds from this role.  The one place this order is
    written: ``SDKBridge._addressable_name`` hands it to the CLI, and a launch
    checks it before renaming a session it did not choose.
    """
    return (agent_name or pending_rename or human_title or "").strip() or None


def billed_to_api_key(state: State) -> bool:
    """True when the session's CLI says it calls the API with an API key."""
    return state.api_key_source not in (None, "none")


def api_key_source_name(source: str | None) -> str:
    """What to call ``source`` (an ``apiKeySource``) in the UI."""
    return _API_KEY_SOURCE_NAMES.get(source or "", source or "unknown")


def apply_api_key_source(state: State, source: Any, config_dir: str | None, *,
                         from_cli: bool = False) -> None:
    """Record what the session's CLI calls the API with: init's ``apiKeySource``.

    Only the CLI can say.  An API key outranks a subscription login: where the
    SDK runs it, the CLI uses a key from its environment or from the account's
    settings.json even while the account is signed in to a subscription, and
    it never asks.  ``config_dir`` is the session's account, whose plan is read
    back when a key the session had is gone.  *from_cli* is True for what an
    init said, False for the hub's own expectation of what the next CLI will
    say (a key given or dropped): only the first says what the running CLI's
    turns are billed to.
    """
    if not isinstance(source, str) or not source:
        return
    had_key = billed_to_api_key(state)
    state.api_key_source = source
    if from_cli:
        state.cli_on_key = source != "none"
    if source != "none":
        if not had_key:
            # The subscription's limits no longer describe this session.
            reset_rate_limit(state)
        state.is_subscription = False
        state.subscription_plan = None
    elif had_key:
        # Nor do the key's -- its answers say nothing of the plan's limits.
        reset_rate_limit(state)
        state.is_subscription = detect_subscription()
        state.subscription_plan = (detect_subscription_plan(config_dir)
                                   if state.is_subscription else None)


def cli_bills_key(state: State) -> bool:
    """Whether the running CLI's turns are billed to an API key: what its init
    said, else -- an init that named nothing -- what the hub expects."""
    if state.cli_on_key is not None:
        return state.cli_on_key
    return billed_to_api_key(state)


def take_cost(state: State, msg: Any) -> None:
    """Record the cost a ResultMessage reports.

    ``total_cost_usd`` is the CLI's running total for the session, not the
    turn's: nothing resets it between turns.  So it replaces the figure
    rather than adding to it, plus what ``carry_cost`` kept of the CLIs
    before this one.  What the CLI's total rose by since its last report, or
    since it started, is added to ``key_cost_usd`` when the CLI runs on a key.
    """
    cost = getattr(msg, "total_cost_usd", None)
    if (isinstance(cost, (int, float)) and not isinstance(cost, bool)
            and math.isfinite(cost) and cost >= 0):
        state.cost_reported = float(cost)
        state.total_cost_usd = state.cost_reported + state.cost_carried
        if cli_bills_key(state) and state.key_cost_base is not None:
            state.key_cost_usd += max(0.0, state.cost_reported - state.key_cost_base)
        state.key_cost_base = state.cost_reported


def restores_saved_cost(version: Any) -> bool:
    """Whether a CLI of *version* (init's ``claude_code_version``) starts
    from the cost total its session's transcript last saved.

    Measured where the SDK runs it: 2.1.259 starts from nothing, 2.1.280 from
    the saved total.  A version not reported, or not understood, is taken to.
    """
    try:
        parts = tuple(int(p) for p in str(version).split(".")[:3])
    except ValueError:
        return True
    return parts > (2, 1, 259)


def forget_cost(state: State) -> None:
    """Start the cost figure over: *state* now runs a session it has no
    figure for (``/clear``, or a CLI that started another session)."""
    state.total_cost_usd = 0.0
    state.cost_reported = None
    state.cost_carried = 0.0
    state.cost_mark_size = None
    state.cost_mark_saved = None
    state.cost_restores = None
    state.key_cost_usd = 0.0
    state.key_cost_base = None


def carry_cost(state: State, final: float, restored: float) -> None:
    """A new CLI has taken the session over: keep what the CLIs before it spent.

    *final* is what the last CLI's total came to: what it saved on its way
    out, or else what it last reported.  *restored* is what the new one
    starts from: the transcript's last saved total, or nothing, depending on
    its version (``restores_saved_cost``).  The difference is what the new
    CLI's figure leaves out, and it can be negative: a CLI that restores
    picks up a total an older one saved, which was carried already.  The
    figure itself stands until the new CLI reports.
    """
    state.cost_carried += final - restored
    state.cost_reported = None


# ---------------------------------------------------------------------------
# Rate-limit helpers
# ---------------------------------------------------------------------------

def apply_rate_limit_info(state: State, info: Any) -> None:
    """Update subscription flag + live utilisation from a rate_limit_info blob."""
    if info is None:
        return
    if isinstance(info, dict):
        rl_type = info.get("rate_limit_type")
        util = info.get("utilization")
        status = info.get("status")
        resets_at = info.get("resets_at")
        overage_resets_at = info.get("overage_resets_at")
    else:
        rl_type = getattr(info, "rate_limit_type", None)
        util = getattr(info, "utilization", None)
        status = getattr(info, "status", None)
        resets_at = getattr(info, "resets_at", None)
        overage_resets_at = getattr(info, "overage_resets_at", None)
    if rl_type in SUBSCRIPTION_RL_TYPES and not billed_to_api_key(state):
        state.is_subscription = True
    if isinstance(util, (int, float)) and isinstance(rl_type, str):
        state.rate_limit_utils[rl_type] = float(util)
    if isinstance(status, str):
        state.rate_limit_seen_at = time.time()
        state.rate_limit_seen_model = None      # the CLI's word names none
        if status == "rejected" and state.rate_limit_status != "rejected":
            state.rate_limit_reset_bell_fired = False
            state.rate_limit_hit_at = time.time()
            ring_bell(state, "rate-hit")
        elif status != "rejected":
            state.rate_limit_hit_at = None
        state.rate_limit_status = status
        if status == "rejected":
            state.rate_limit_type = rl_type if isinstance(rl_type, str) else None
            state.rate_limit_overage_resets_at = (
                int(overage_resets_at)
                if isinstance(overage_resets_at, (int, float)) else None)
    if isinstance(resets_at, (int, float)):
        state.rate_limit_resets_at = int(resets_at)


def reset_rate_limit(state: State) -> bool:
    """Wipe *all* rate-limit state (status, reset time, live utilisation).

    Unlike the "stale rejection" clear (which only fires when the session is
    currently marked ``rejected``), this zeroes everything — including the
    per-window utilisation percentages that drive the status bar's usage
    display.  Used when the account itself changes (a completed ``/login`` to a
    different account, propagated to sibling sessions on the same config dir):
    the previous account's limits and usage numbers no longer describe this
    session, so nothing about them should linger in the toolbar.

    Returns True if anything actually changed, so callers can decide whether a
    status broadcast is worthwhile.
    """
    changed = bool(
        state.rate_limit_status is not None
        or state.rate_limit_resets_at is not None
        or state.rate_limit_reset_bell_fired
        or state.rate_limit_utils
    )
    state.rate_limit_status = None
    state.rate_limit_resets_at = None
    state.rate_limit_type = None
    state.rate_limit_overage_resets_at = None
    state.rate_limit_hit_at = None
    state.rate_limit_reset_bell_fired = False
    state.rate_limit_utils.clear()
    # Its word was about what it ran on before: another login, or a key.
    state.rate_limit_seen_at = None
    state.rate_limit_seen_model = None
    # Until the hub looks again, which after a /login finds nothing of the
    # old login's (server._propagate_login_to_siblings).
    state.account_limit = None
    return changed


#: The windows that hold one model family only, and that family as it appears
#: in a model's name.
_MODEL_WINDOWS = {"seven_day_opus": "opus", "seven_day_sonnet": "sonnet"}


def stops_model(kind: str | None, model: str | None, *, unknown: bool) -> bool:
    """Whether a usage limit of *kind* (a ``rateLimitType``) stops a session
    on *model* (its name): the weekly Opus or Sonnet limit stops only that
    family.  *unknown* is the answer for a model not known -- True to show
    such a limit to a session that may be on it, False not to take an answer
    from it as the limit's end."""
    family = _MODEL_WINDOWS.get(kind or "")
    if family is None:
        return True
    return family in model.lower() if model else unknown


def shown_account_limit(state: State, now_ts: int | None = None) -> dict | None:
    """The usage limit of *state*'s account to show for it, or None: the one
    another session on the account holds (``account_limit``), while it is in
    force, unless the session's own word is newer than the last report of it
    (``at``) -- anything its CLI said, or its model answering, if that model
    is one the limit would stop.  Its own rejection ranks above it on the
    status bar (``busy_state``)."""
    acct = state.account_limit
    now = int(time.time()) if now_ts is None else now_ts
    if not acct or acct["resets_at"] <= now:
        return None
    seen = state.rate_limit_seen_at
    if seen is not None and seen >= acct["at"] and stops_model(
            acct["kind"], state.rate_limit_seen_model, unknown=False):
        return None
    return acct


def ring_bell(state: State, event: str) -> None:
    """Record a bell event.

    Turn-completion events are deferred while bg tasks run.  The web
    frontend receives a ``bell`` WS message instead of ``\\a``.

    Every ring is logged — including the ones filtered out by
    ``state.bell_events``.  From a report: "i often hear it when a turn wasn't
    just completed and no task just finished and there was no rate-hit."  With
    several sessions live in one hub, a bell from *another* session's tab is
    indistinguishable by ear, and nothing anywhere recorded which event fired
    or which session it came from, so the question was unanswerable after the
    fact.  Grep ``bell:`` to attribute one.
    """
    if event not in state.bell_events:
        log.info(
            "bell: %s suppressed (not in --bell set %s) session=%s",
            event, sorted(state.bell_events) or "<empty>",
            (state.session_id or "?")[:12],
        )
        return
    if state.pending_bell and state.pending_bell != event:
        log.info(
            "bell: %s replaced unflushed %s session=%s",
            event, state.pending_bell, (state.session_id or "?")[:12],
        )
    log.info(
        "bell: %s rung session=%s title=%r busy=%s turns=%s",
        event, (state.session_id or "?")[:12], (state.session_title or "")[:40],
        state.busy, state.turns,
    )
    state.pending_bell = event


def in_bg_wait(state: State) -> bool:
    """True when the session is *parked* waiting on background task(s).

    Mirrors the status-bar ``bg-wait`` class: the model is not actively
    producing a turn (``busy``), not (re)connecting, and not rate-limited — it's
    idle-except-for-background-work.  Used to gate the ``bg-done`` bell so it
    only rings when the user is genuinely waiting on the task, not when the
    model spawned it mid-turn and kept right on working (in which case the
    completion is just routine progress, not something to alert about).

    **Necessary but not sufficient for that bell.**  This is a snapshot of one
    instant, and the instant a background task completes is the worst one to
    take it: the CLI immediately feeds the task's ``<task-notification>`` to the
    model, which resumes streaming a few seconds later, so a session that is
    merely *between tool calls* answers True here.  Every ``bg-done`` ring in
    the logged evidence was followed by a ``ghost turn begin`` 2.3-5.0 s later.
    ``SDKBridge._arm_bg_done_bell`` therefore re-asks after a grace period
    instead of trusting the first answer.
    """
    return not (state.busy or state.connecting or is_rate_limited(state))


# ---------------------------------------------------------------------------
# Persistent deque — fires a callback after every mutation
# ---------------------------------------------------------------------------

class PersistentDeque(deque):
    """A ``deque`` that notifies subscribers after any mutation.

    Backs ``State.queued_prompts``.  Two independent things need to know when
    the pending-prompt queue changes, and they must not have to know about each
    other:

    * **persistence** — the queue is mirrored to disk on every change so
      typed-but-not-yet-run prompts survive a server restart (``on_change``,
      wired by ``server._attach_queue_persistence``);
    * **the worker** — a prompt appended while the worker is parked has to
      *poke* it, or it sits unsent forever (``add_listener``, wired by
      ``SDKBridge``).

    ``on_change`` is a single slot, which is why the second subscriber gets a
    list instead of fighting for it.  Hooking the **container** rather than the
    call sites is the point: `queued_prompts` has half a dozen writers spread
    across ``server.py`` and ``sdk_bridge.py``, and every "the prompt didn't
    send" bug in this project's history has been a writer that forgot to poke.
    A writer added tomorrow gets it for free and cannot reintroduce the bug.

    Callbacks take no arguments — they read the current contents from the deque
    itself — and their exceptions are swallowed: neither persistence nor a
    wake-up may break a queue operation.
    """

    on_change = None  # class default; set per-instance once persistence is wired

    def add_listener(self, cb) -> None:
        """Subscribe *cb* to every mutation.  Additive; never clobbers."""
        # Instance attribute created on first use — a class-level mutable
        # default would be shared by every session's queue in the hub.
        if "_listeners" not in self.__dict__:
            self._listeners = []
        self._listeners.append(cb)

    def persist(self) -> None:
        """Mirror the queue to disk again, for a change in what one of its
        items says (``HubPrompt.unwanted``) rather than in the queue: no
        listener is told, as nothing was added."""
        cb = self.on_change
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _fire(self) -> None:
        cb = self.on_change
        if cb is not None:
            try:
                cb()
            except Exception:
                # Persistence must never break queue operations.
                pass
        for listener in self.__dict__.get("_listeners", ()):
            try:
                listener()
            except Exception:
                pass

    def append(self, x):            # type: ignore[override]
        super().append(x); self._fire()

    def appendleft(self, x):        # type: ignore[override]
        super().appendleft(x); self._fire()

    def pop(self):                  # type: ignore[override]
        v = super().pop(); self._fire(); return v

    def popleft(self):              # type: ignore[override]
        v = super().popleft(); self._fire(); return v

    def clear(self) -> None:        # type: ignore[override]
        super().clear(); self._fire()

    def extend(self, it):           # type: ignore[override]
        super().extend(it); self._fire()

    def extendleft(self, it):       # type: ignore[override]
        super().extendleft(it); self._fire()

    def insert(self, i, x):         # type: ignore[override]
        super().insert(i, x); self._fire()

    def remove(self, x):            # type: ignore[override]
        super().remove(x); self._fire()

    def rotate(self, n=1):          # type: ignore[override]
        super().rotate(n); self._fire()

    def __setitem__(self, i, x):
        super().__setitem__(i, x); self._fire()

    def __delitem__(self, i):
        super().__delitem__(i); self._fire()

    def __iadd__(self, other):
        r = super().__iadd__(other); self._fire(); return r


class HubPrompt(str):
    """A prompt the hub sends by itself -- a loop's wakeup (``WAKEUP``), a
    resume after a usage limit (``LIMIT_RESUME``) -- rather than one somebody
    typed or sent: its text, and what made it, *origin*.

    A ``str``, so it waits and goes as any prompt does -- among the queued
    prompts, in the queue panel, into ``run_turn`` -- and reads as one; but
    only this object is the hub's.  A prompt in the same words is not, nor
    is what the queue panel's edit or merge makes of it, nor what the queue
    file gives back after a restart: each is a plain ``str``.

    *unwanted* is why it is no longer to be sent, once something has said so
    while it was on its way (``SDKBridge._on_their_way``), and None while it
    is wanted:

    * ``"moot"`` -- a resume the session made unneeded by carrying on;
    * ``"cancelled"`` -- a resume that ``/resume-after-limit off`` or an
      interrupt took the session over from, which ``/resume-after-limit on``
      revives;
    * ``"superseded"`` -- a wakeup whose loop was armed again, stopped, or
      ended, or that a turn of ours started after (``_cancel_wakeup``);
    * ``"cleared"`` -- either kind, taken by a turn of ours for a
      conversation that ended before it went (a ``/clear``); one still
      queued then is removed instead.

    ``run_turn`` reads it as the prompt comes up and again as it would be
    sent, and drops the prompt if it is set.  The queue file keeps only what
    is to go (``session.save_persisted_queue``).
    """

    WAKEUP = "wakeup"
    LIMIT_RESUME = "limit-resume"

    origin: str
    unwanted: str | None

    def __new__(cls, text: str, origin: str) -> "HubPrompt":
        self = super().__new__(cls, text)
        self.origin = origin
        self.unwanted = None
        return self

    def __getnewargs__(self) -> tuple[str, str]:
        # What copy and pickle rebuild it from: str's own gives the text
        # alone, which __new__ does not take.
        return str(self), self.origin


# ---------------------------------------------------------------------------
# State dataclass
# ---------------------------------------------------------------------------

@dataclass
class State:
    """Mutable session state shared across all backend components."""

    # Session identity
    session_id: str | None = None
    session_title: str | None = None
    # How many times a command has set ``session_title`` (commands._apply_
    # writes): a read of the title from disk begun before one is older than
    # what it set, even when a later one set it back (SDKBridge._reread_title).
    session_title_gen: int = 0
    pending_rename: str | None = None   # title to apply once session_id arrives
    init_seen: bool = False
    expected_resume_sid: str | None = None
    # The title a *person* gave session ``human_title_sid`` (``/rename``),
    # never the AI summary -- it becomes the session's addressable name for
    # other Claude sessions.  The sid says which session it belongs to, so a
    # connect that lands on a different one (/clear, a hub restart) re-reads
    # it instead of carrying one session's name over to another.  See
    # SDKBridge._addressable_name and SDKBridge.connect.
    human_title: str | None = None
    human_title_sid: str | None = None
    # The name this session was given explicitly: ``--agent-name`` on the
    # launch that opened it, or remembered for it from an earlier one
    # (agent_comms.session_name).  When set it is the session's name for both
    # registries -- its agent-comms identity and what ListAgents shows -- and
    # ``/rename`` changes only the title.  Per session: nothing the hub opens
    # later inherits it.
    agent_name: str | None = None
    # Its ``--agent-label``s, the same way: this session's, remembered with it,
    # never the hub's.  Published with its registry entry (_agent_labels).
    agent_labels: dict[str, str] = field(default_factory=dict)
    # The name this session's CLI advertises to other Claude sessions -- what
    # ``ListAgents`` shows and ``SendMessage`` addresses -- read from the CLI's
    # own registry file (SDKBridge.refresh_cli_name).  Read rather than
    # predicted: without --agent-name or a title the CLI makes one up
    # ("os-71"), and only it knows what.
    cli_name: str | None = None
    # This session's identity in orchestrator2's agent registry, mirrored from
    # SDKBridge.agent_identity; None while it is not registered.  Usually the
    # same as cli_name when the session was given --agent-name, and not
    # otherwise -- the two registries name sessions independently.
    agent_registry_name: str | None = None

    # Metrics.  The context as the main thread's latest API call saw it
    # (call_context_tokens): 0 until the first one, and again after a
    # compaction, until the next.
    context_tokens: int = 0
    # The session's cost: the CLI's running total, plus what the CLIs before
    # it spent that it does not count (take_cost, carry_cost).  The mark is
    # where in the transcript the running CLI started, and the last total
    # saved before that point (None: not looked for); cost_restores is
    # whether the running CLI saves and restores such totals.
    total_cost_usd: float = 0.0
    cost_reported: float | None = None    # the running CLI's last total
    cost_carried: float = 0.0
    cost_mark_size: int | None = None
    cost_mark_saved: float | None = None
    cost_restores: bool | None = None
    # What the session's turns on an API key have cost: what each CLI's own
    # total rose by while its init named a key (take_cost).  key_cost_base is
    # the running CLI's total at its last report, or what it started from
    # (SDKBridge._settle_cost_sync); None while that is unknown, and then its
    # next report is not counted.  cli_on_key is whether the running CLI's
    # init named a key (None: not said; cli_bills_key), which a key the hub
    # adds or drops mid-turn does not change.
    key_cost_usd: float = 0.0
    key_cost_base: float | None = None
    cli_on_key: bool | None = None
    turns: int = 0
    last_usage: dict[str, Any] = field(default_factory=dict)

    # Model / effort
    effort: str | None = None
    model: str | None = None
    active_model: str | None = None      # discovered from AssistantMessage.model
    # Which of OWN_SETTINGS (model, effort, thinking, bell set) the session
    # was given for itself -- by its launch, a slash command, or what was kept
    # of them by its id -- rather than taking the hub's (give_setting).
    given_settings: set[str] = field(default_factory=set)

    # Busy flags
    busy: bool = False
    connecting: bool = False
    connect_started_at: float | None = None
    # Set when the worker gave up connecting for a reason the user has to act on
    # (currently only DuplicateSessionError: the session is already open in
    # another process).  Unlike a transient connect failure, the worker parks
    # itself alive waiting for /connect rather than exiting — so this string is
    # both the status-bar reason and what a late-attaching tab is replayed, and
    # what a typed prompt is rejected with, instead of the misleading generic
    # "worker may be wedged" watchdog.  Cleared on the next successful connect.
    connect_blocked_msg: str | None = None
    # What a session that has just been opened has to tell whoever looks at it
    # -- its last turn was cut off and is waiting, its background tasks died --
    # as ``system_msg`` payloads.  Broadcast when found, and replayed to a tab
    # that attaches later, since the tab that opened the session is not always
    # there yet.  Cleared when the next turn starts: from then on it is
    # history.  See SDKBridge._announce_on_open.
    open_notices: list = field(default_factory=list)

    # What the *CLI* says it is doing, from ``system``/``status`` messages.
    # Today the only value is ``"compacting"`` (set when the CLI starts an
    # auto-compaction, cleared with ``None`` when it finishes).  Worth
    # surfacing because an auto-compaction is long and completely silent — one
    # observed run took 141 s during which the model emitted nothing at all,
    # so the status bar said "working" with no output and looked wedged.
    cli_status: str | None = None
    cli_status_started_at: float | None = None   # time.monotonic()

    # Turn/compact state
    last_result_subtype: str | None = None
    compact_during_last_turn: bool = False
    # (threshold, on): the compaction the running CLI was started with, which
    # it keeps until it is replaced -- not necessarily the session's own
    # (session_compaction) after a change.  None before the first CLI.
    cli_compaction: tuple[int, bool] | None = None
    # A compact-induced ResultMessage suppresses run_turn's turn_end on the
    # assumption that a post-compact ghost turn will own it.  When no ghost
    # turn follows (the turn genuinely ended at compaction), this holds the
    # deferred turn_end info {"subtype", "started_at"} so it can still be
    # emitted (by a timer, or the next turn start) instead of being lost.
    pending_compact_turn_end: dict[str, Any] | None = None
    needs_user_attention: str | None = None  # "api-error" or None
    # API-error loop detection.  When a turn ends with a non-retryable API
    # error (e.g. a 400 from a poisoned message deep in history that gets
    # resent on every resume), the same error repeats forever.  Track the
    # last error signature + a consecutive-repeat counter so the worker can
    # break the auto-continue loop and warn the user instead of hammering it.
    last_api_error_signature: str | None = None
    api_error_repeat_count: int = 0
    # Sticky flag: the last turn failed to authenticate (HTTP 401).  Unlike a
    # transient API error this won't clear on its own — the stored OAuth session
    # is dead — so `/login` uses it to force a re-auth instead of falsely
    # reporting "already signed in".  Cleared on the next successful turn.
    auth_error: bool = False
    recent_turn_ends: deque[float] = field(default_factory=deque)
    turn_started_at: float | None = None

    # Active (foreground) tool calls
    active_tools: dict[str, dict[str, Any]] = field(default_factory=dict)

    # Queued prompts: typed while busy, another session's messages, and what
    # the hub sends by itself (a HubPrompt).  A PersistentDeque so the queue
    # can be mirrored to disk on every change (survives a server restart); the
    # save callback is wired up by server.py once the cwd is known.
    queued_prompts: "PersistentDeque[str]" = field(default_factory=PersistentDeque)
    queue_editing_index: int | None = None  # index being edited in the UI

    # (There is deliberately no "was this prompt already echoed?" flag here.
    # There was one — a single slot that only described the last message the
    # WebSocket handler happened to see, so it was wrong whenever two prompts
    # were in flight and unset entirely for the REST producers.  Transcript
    # echoing now happens at enqueue time in server.py's ``_enqueue_prompt``,
    # where the producer is still known.)

    # Background tasks (bg shells + Task subagents)
    background_tasks: dict[str, dict[str, Any]] = field(default_factory=dict)

    # Tool history (ring buffer)
    tool_history: deque[dict[str, Any]] = field(
        default_factory=lambda: deque(maxlen=200)
    )
    next_tool_seq: int = 1

    # Background task history
    current_turn_bg: dict[str, dict[str, Any]] = field(default_factory=dict)
    next_bg_seq: int = 1

    # --bg-agent-messages, for this session: what each background agent says
    # is shown in its row of the background panel.  /bg-agent-messages
    # changes it.
    bg_agent_messages: bool = SESSION_OPTIONS["bg_agent_messages"]
    # What they said, as their rows show it (tool_manager.keep_agent_text):
    # by the tool use that started each agent, its latest text cut to its
    # row's line, and counts; every text whole is in text_store.  Sent to a
    # tab when it attaches, never with the panels.
    bg_agent_texts: dict[str, dict[str, Any]] = field(default_factory=dict)
    # The number of the last text kept there: each gets the next, so none is
    # given twice in the session.
    bg_agent_text_seq: int = 0
    # Where texts too long to keep in memory are kept for this session, on
    # disk (text_store.for_state): made when first needed, and dropped with
    # the session's runtime.
    text_store: Any = None
    # Where each tool result sent with the history as too long to send whole
    # is in its transcript: tool use id -> (the transcript's path, the byte
    # offset of the record), for a tab to read it when it opens its block
    # (server._send_session_history).  One entry a long result in the
    # history the tabs were sent: no more than the records drawn.
    history_results: dict[str, tuple[str, int]] = field(default_factory=dict)
    # The same for each tool call sent with the history with input fields
    # too long to send (tool_manager.sent_input): where its record is.
    history_inputs: dict[str, tuple[str, int]] = field(default_factory=dict)
    # --verbatim-agent-reports, for this session: each report a background
    # agent makes is shown in the chat word for word.  /verbatim-agent-reports
    # changes it.
    verbatim_agent_reports: bool = SESSION_OPTIONS["verbatim_agent_reports"]

    # TodoWrite plan
    current_todos: list[dict[str, Any]] = field(default_factory=list)

    # Subscription / plan
    is_subscription: bool = False
    subscription_plan: str | None = None
    # The API key the session's CLI calls the API with, as its init message
    # names the source (``apiKeySource``): "ANTHROPIC_API_KEY", "apiKeyHelper"
    # or "/login managed key".  "none" means no key -- a subscription login,
    # or a cloud provider.  None until the CLI has said.
    api_key_source: str | None = None

    # Signed-in account (read from the CLI's config file for the account,
    # ``global_config_path``).  Keys:
    # email, display_name, org_name, org_type, org_role, config_dir.
    account: dict[str, Any] = field(default_factory=dict)

    # Display settings (runtime-mutable)
    collapse_tools: bool = True
    collapse_threshold: int = 3
    max_dom_messages: int = 2000       # 0 = never trim
    inline_all_tools: bool = True
    show_edits: str = "compact"
    show_thinking: bool = False
    thinking_enabled: bool = True
    show_tasks: str = "compact"

    # Panel completed-task grace state (tool_manager.PANEL_GRACE_S)
    completed_panel_tools: dict[str, dict[str, Any]] = field(default_factory=dict)
    completed_panel_bg: dict[str, dict[str, Any]] = field(default_factory=dict)

    # Bell events
    bell_events: set[str] = field(default_factory=set)
    pending_bell: str | None = None

    # CLI subprocess memory (see SDKBridge._maybe_recycle_cli).  ``cli_mem``
    # is the newest private-bytes reading of our ``claude.exe``,
    # ``cli_mem_baseline`` what it read just after the last connect, and
    # ``cli_recycles`` how many times this bridge has swapped the process out
    # to reclaim the upstream per-turn commit leak.  None means "not measured"
    # — never zero, which would read as "the CLI uses no memory".
    cli_mem: int | None = None
    cli_mem_baseline: int | None = None
    cli_recycled_at: float | None = None    # wall-clock time.time() of the last
    cli_recycles: int = 0
    # Runtime override of config.cli_recycle_at (GiB), set by /recycle.
    cli_recycle_at: float | None = None

    # Self-paced wakeup loop (SDKBridge._arm_wakeup / /loop).  The timer itself
    # lives on the bridge; these mirror it into State so the status bar can see
    # it, since ``state_to_status_dict`` has no bridge.
    #
    # A **wall-clock epoch**, not the bridge's ``time.monotonic()`` deadline:
    # it crosses to a browser, which can only compare it against its own clock.
    # The frontend then ticks the countdown locally rather than depending on
    # how often a status_update happens to arrive.
    wakeup_at: float | None = None
    # Consecutive mid-turn deferrals. Non-zero means the wakeup keeps landing
    # while a turn is running and is being pushed back; at WAKEUP_MAX_DEFERS it
    # is dropped. Surfaced because "armed" alone would imply it will fire.
    wakeup_defers: int = 0

    # Rate limits
    rate_limit_utils: dict[str, float] = field(default_factory=dict)
    rate_limit_status: str | None = None
    rate_limit_resets_at: int | None = None
    # Which window a rejection is for (the CLI's ``rateLimitType``, e.g.
    # "five_hour"), so the session can say which limit stopped it, and when
    # the rejection began (Unix time).  It is what says a usage limit has the
    # session stopped (--resume-after-limit): set by the CLI's report, and
    # cleared by the model answering (SDKBridge._note_assistant_message), by
    # the CLI reporting the limit lifted, or by a /login (reset_rate_limit).
    rate_limit_type: str | None = None
    rate_limit_overage_resets_at: int | None = None
    rate_limit_hit_at: float | None = None
    rate_limit_reset_bell_fired: bool = False
    # When this session's CLI last said where it stands with the limits, or
    # its model last answered (epoch): its own word, against which another
    # session's report of the account is weighed (shown_account_limit).
    rate_limit_seen_at: float | None = None
    # The model that answered then; None for the CLI's word, which names none.
    rate_limit_seen_model: str | None = None
    # The usage limit another session on this session's account holds
    # (server._refresh_account_limits): {"resets_at", "kind", "at" -- when a
    # session last said it is stopped by it -- and "utils"}, or None.  Shown,
    # never acted on: it did not stop this session.
    account_limit: dict | None = None

    # --resume-after-limit, for this session: /resume-after-limit changes it.
    resume_after_limit: bool = False
    # When the session will be resumed after the limit that stopped it, as a
    # wall-clock epoch for the status bar's label (the timer is the
    # bridge's); None when nothing is pending.
    limit_resume_at: float | None = None

    # Web transport — connected client IDs (supports multiple browser tabs)
    connected_clients: set[str] = field(default_factory=set)


# ---------------------------------------------------------------------------
# State initialisation from Config
# ---------------------------------------------------------------------------

def init_state_from_config(config: Config) -> State:
    """Create a fresh State populated from parsed Config."""
    # "auto" is no override, said: what a session that had none hands on,
    # so that the one it opens does not take the hub's (session_settings).
    initial_effort = None if config.effort in (None, "auto") else config.effort
    config_dir = getattr(config, "config_dir", None)
    sub = detect_subscription()
    state = State(
        effort=initial_effort,
        model=None if config.model in (None, "auto") else config.model,
        is_subscription=sub,
        subscription_plan=detect_subscription_plan(config_dir) if sub else None,
        account=detect_account_info(config_dir),
        collapse_tools=config.collapse_tools,
        collapse_threshold=config.collapse_threshold,
        max_dom_messages=config.max_dom_messages,
        inline_all_tools=config.inline_all_tools,
        show_edits=config.show_edits,
        show_thinking=config.show_thinking,
        thinking_enabled=not config.no_thinking,
        show_tasks=config.show_tasks,
        bell_events=parse_bell_events(config.bell_on),
        agent_name=getattr(config, "agent_name", None),
        agent_labels=dict(getattr(config, "agent_labels", None) or {}),
        resume_after_limit=bool(getattr(config, "resume_after_limit", False)),
        **{name: bool(getattr(config, name, default))
           for name, default in SESSION_OPTIONS.items()},
    )
    if getattr(config, "api_key", None):
        # A session given its own key is billed to it, whatever its account
        # has, from the start: the status bar and /usage say so before the
        # first turn.  Its CLI's init confirms or corrects it.
        apply_api_key_source(state, OWN_KEY_SOURCE, config_dir)
    return state


#: The settings a session can be given for itself -- by its launch, by
#: ``/model``, ``/effort``, ``/thinking`` and ``/bell``, or by what was kept of
#: them by its id -- rather than take the hub's ``--model``, ``--effort``,
#: ``--no-thinking`` and ``--bell``.  ``State.given_settings`` names those it
#: has; they are kept by session id (``session.save_session_settings``), as
#: its compaction is, and merged with its State before the CLI that resumes
#: the id starts (``server._sync_session_settings``).  Named as
#: ``_create_runtime``'s arguments are, which a runtime opened from the
#: session is given them by (``session_settings``).
OWN_SETTINGS = ("model", "effort", "thinking", "bell_on")


def own_settings(state: Any) -> dict[str, str]:
    """What *state*'s session was given for itself of ``OWN_SETTINGS``, by
    name, as said: ``model`` and ``effort``, ``"auto"`` for none;
    ``thinking``, ``"on"`` or ``"off"``; ``bell_on``, the events its bell
    rings on (``config.bell_spec``: ``"none"`` for none).  What it takes from
    the hub is left out.  Read defensively: a state without the fields has
    none."""
    given = getattr(state, "given_settings", None) or ()
    out: dict[str, str] = {}
    if "model" in given:
        out["model"] = getattr(state, "model", None) or "auto"
    if "effort" in given:
        out["effort"] = getattr(state, "effort", None) or "auto"
    if "thinking" in given:
        out["thinking"] = "on" if getattr(state, "thinking_enabled", True) else "off"
    if "bell_on" in given:
        out["bell_on"] = bell_spec(getattr(state, "bell_events", set()))
    return out


def give_setting(state: State, name: str, value: str) -> None:
    """Give *state*'s session *value* for its setting *name*, one of
    ``OWN_SETTINGS``, as its own: over the hub's, and kept by its id.
    *value* as said: a model or an effort level, ``"auto"`` for none (the
    CLI's own default); ``"on"`` or ``"off"`` for thinking; a bell spec, as
    ``--bell`` takes it.  The CLI takes the first three when it next starts;
    the bell set is read each time it might ring."""
    put_setting(state, name, value)
    state.given_settings.add(name)


def put_setting(state: State, name: str, value: str) -> None:
    """Put *value* (as ``give_setting`` takes it) on *state* for its setting
    *name*, without making it the session's own: what it kept by its id, or
    is given, goes over it, and nothing is kept of it."""
    if name == "model":
        state.model = None if value == "auto" else value
    elif name == "effort":
        state.effort = None if value == "auto" else value
    elif name == "thinking" and value in ("on", "off"):
        state.thinking_enabled = value == "on"
    elif name == "bell_on" and isinstance(value, str) and value.strip():
        state.bell_events = parse_bell_events(value)
    else:
        raise ValueError(f"{name}={value!r} is no setting of a session's own")


def settings_merged_for(state: Any) -> str | None:
    """The session id *state*'s own settings are to be kept under when one
    is set: its id, once what the hub kept for it has been merged into it
    (``server._sync_session_settings``).  None until then: written from a
    State that has not taken what was kept yet, a record would lose it, and
    the merge keeps whatever was set meanwhile itself."""
    sid = getattr(state, "session_id", None)
    return sid if sid and getattr(state, "_settings_merged", None) == sid else None


def session_settings(state: State, config: Config) -> dict[str, str | None]:
    """What the session of *state* and *config* runs with of its own -- so
    that a runtime opened from it runs as it did, and not on the hub's
    ``--cli-path``, nor its ``--model``, ``--effort``, ``--no-thinking`` and
    ``--bell`` where the session has its own: the copy ``/move`` makes, the
    original a failed move reopens, and a session the hub reopens when its
    usage limit resets (``limit_resume.SETTINGS``: those of these that are
    not kept by the session's id anyway).

    By ``_create_runtime``'s argument names: each of ``OWN_SETTINGS``, what
    the session was given for itself (``own_settings``: ``"auto"`` for no
    model or effort, ``"none"`` for no bell, which must be said, as unsaid
    the hub's would be taken), None for what it takes from the hub, which
    the runtime opened from it takes too; ``cli_path``, the Claude Code
    binary, or None for the bundled one (a session has the hub's unless its
    launch gave one).  Read defensively, as ``/move`` reads the rest: what a
    state does not have is None, the hub's."""
    own = own_settings(state)
    return {**{name: own.get(name) for name in OWN_SETTINGS},
            "cli_path": getattr(config, "cli_path", None)}


def bg_row_kept(state: State, info: dict[str, Any]) -> bool:
    """Whether the finished background-panel row *info* (an entry of
    ``state.completed_panel_bg``, or any dict with its ``tool_use_id``) is
    kept past its grace period, until the user dismisses it: it is a
    background agent's, and what the agent said is kept for the row
    (--bg-agent-messages).  Rows that said nothing go after their grace, as
    every finished row did."""
    rec = state.bg_agent_texts.get(info.get("tool_use_id") or "")
    return bool(rec and rec["count"])


def agent_unseen(rec: dict[str, Any]) -> int:
    """How many of the texts of an agent's record *rec* (of
    ``State.bg_agent_texts``) have never been on screen in a tab in sight
    (``tool_manager.mark_agent_seen``)."""
    return rec["count"] - sum(hi - lo + 1 for lo, hi in rec["seen"])


def set_session_option(state: State, name: str, on: bool) -> None:
    """Turn the session option *name* (``config.SESSION_OPTIONS``) *on* or
    off for *state*'s session.  --bg-agent-messages turned off drops what
    the background agents said, kept for nothing now: each tab drops its own
    copy when the status update says it is off."""
    if name not in SESSION_OPTIONS:
        raise ValueError(f"{name!r} is not a session option")
    setattr(state, name, on)
    if name == "bg_agent_messages" and not on:
        state.bg_agent_texts.clear()
        text_store.drop_kind(state, text_store.AGENT_TEXTS)


# ---------------------------------------------------------------------------
# Status serialisation (for the frontend status bar)
# ---------------------------------------------------------------------------

def busy_state(state: "State", now_ts: int | None = None
               ) -> tuple[str, str, str | None, float | None]:
    """The state the status bar shows for *state*, and the session list's dot:
    (label, class -- a key of the page's state colours, or "idle" -- the label
    without its clock, and when the timed state began, by time.monotonic(),
    or None).  *now_ts* is the time, in whole seconds, it is read at."""
    if now_ts is None:
        now_ts = int(time.time())
    # For the timed states, also *when* the state began (``busy_since``, epoch
    # seconds) and the label without its clock (``busy_prefix``), so the status
    # bar can compute the elapsed time itself.  Reported 2026-09-26: "once i
    # even saw the bg-wait time quickly catching up to present".  The clock in
    # ``busy_label`` is the time *this snapshot was sent*, and a background tab
    # the browser froze is handed every snapshot it missed at once -- replayed
    # in order, each one's old clock was shown in turn.  A start time is right
    # whenever it is read.  Rounded to the second so an unchanged state
    # serialises identically and the ticker still suppresses it.
    busy_prefix: str | None = None
    since_mono: float | None = None
    # When the limit lifts, on the label: what the session will do next is
    # where one looks for that.  A resume pending after a usage limit
    # (--resume-after-limit) is when the session carries on; with none, it
    # is the reset itself.
    resumes = (f" · resumes {fmt_reset_time(int(state.limit_resume_at))}"
               if state.limit_resume_at else "")
    if is_rate_limited(state, now_ts):
        busy_label = "rate limited" + (
            resumes or f" · resets {fmt_reset_time(int(state.rate_limit_resets_at))}")
        busy_class = "error"
    elif state.connecting:
        if state.connect_started_at is not None:
            elapsed_s = time.monotonic() - state.connect_started_at
            busy_label = f"connecting ({int(elapsed_s)}s)"
        else:
            busy_label = "connecting"
        busy_class = "connecting"
        busy_prefix, since_mono = "connecting", state.connect_started_at
    elif state.cli_status == "compacting":
        # Ranked above ``busy`` on purpose: a compaction happens *inside* a
        # turn, so busy is also true, and "compacting" is the more informative
        # of the two — it is the one that explains why nothing is being
        # printed.  Timed, because the interesting question during a silent
        # two-minute stretch is "how long has this been going on".
        if state.cli_status_started_at is not None:
            elapsed = fmt_duration(time.monotonic() - state.cli_status_started_at)
            busy_label = f"compacting ({elapsed})"
        else:
            busy_label = "compacting"
        busy_class = "compacting"
        busy_prefix, since_mono = "compacting", state.cli_status_started_at
    elif state.busy:
        if state.turn_started_at is not None:
            elapsed = fmt_duration(time.monotonic() - state.turn_started_at)
            busy_label = f"working ({elapsed})"
        else:
            busy_label = "working"
        busy_class = "working"
        busy_prefix, since_mono = "working", state.turn_started_at
    elif state.background_tasks:
        oldest = min(
            (t.get("started_at", time.monotonic())
             for t in state.background_tasks.values()),
            default=None,
        )
        if oldest is not None:
            elapsed = fmt_duration(time.monotonic() - oldest)
            busy_label = f"bg wait ({len(state.background_tasks)}) ({elapsed})"
        else:
            busy_label = f"bg wait ({len(state.background_tasks)})"
        busy_class = "bg-wait"
        busy_prefix = f"bg wait ({len(state.background_tasks)})"
        since_mono = oldest
    elif state.auth_error:
        # The stored Claude login is dead (a turn 401'd, or the CLI reported an
        # auth failure at connect).  Surfaced prominently since nothing works
        # until the user runs /login.  Cleared on the next successful connect or
        # clean turn, so this label goes away on its own once re-authenticated.
        busy_label = "not authed"
        busy_class = "error"
    elif state.needs_user_attention == "api-error":
        busy_label = "api error"
        busy_class = "error"
    elif state.connect_blocked_msg:
        # Parked alive after refusing to connect (session already open
        # elsewhere).  Not "idle" — nothing here can run until the user acts.
        busy_label = "already open elsewhere"
        busy_class = "error"
    elif (acct := shown_account_limit(state, now_ts)) is not None:
        # Its account is stopped, as another session on it says: below
        # everything the session itself is doing, which is its own word.
        busy_label = f"rate limited · resets {fmt_reset_time(int(acct['resets_at']))}"
        busy_class = "error"
    else:
        # The minute between a limit's reset and the resume that follows it.
        busy_label = "idle" + resumes
        busy_class = "idle"
    return busy_label, busy_class, busy_prefix, since_mono


def state_to_status_dict(state: State, config: Config) -> dict[str, Any]:
    """Produce the JSON-serialisable blob that drives the frontend status bar.

    Mirrors the logic of _panel_session() in the original orchestrator.
    """
    now_ts = int(time.time())

    # --- Busy label + class ---
    busy_label, busy_class, busy_prefix, since_mono = busy_state(state, now_ts)
    busy_since = (round(time.time() - (time.monotonic() - since_mono))
                  if since_mono is not None else None)

    # --- Session ---
    session_title = state.session_title

    # --- Plan / cost ---
    rate_limits: dict[str, Any] = {}
    cost = f"${state.total_cost_usd:.4f}"
    cost_note = "What this session has cost, as Claude Code counts it."
    if state.is_subscription:
        plan_field = f"{state.subscription_plan or 'sub'}"
        plan_title = "Claude subscription plan"
        # Each window's share used, in the known windows' order -- while a
        # limit is hit too, when they matter most.  When a hit limit resets
        # is on the state's label (busy_state).  Before its own CLI has said
        # any, those another session on the account reported with the limit.
        acct = shown_account_limit(state, now_ts)
        utils = state.rate_limit_utils or (acct or {}).get("utils") or {}
        known = [w for w in RL_TYPE_LABEL if w in utils]
        others = [w for w in utils if w not in RL_TYPE_LABEL]
        for w in known + others:
            label = RL_TYPE_LABEL.get(w, w)
            rate_limits[label] = {
                "label": label,
                "percent_used": round(utils[w] * 100, 1),
            }
    elif billed_to_api_key(state):
        # What the key was charged, not the session's whole cost, which counts
        # its subscription turns too; and never called a balance, which
        # nothing here can know.
        spent = f"${state.key_cost_usd:.2f}"
        plan_field = f"API {spent} spent"
        plan_title = (f"Billed per token to an API key "
                      f"({api_key_source_name(state.api_key_source)}). {spent} "
                      f"is what this session's turns on an API key have cost "
                      f"since orchestrator2 began counting them (not before "
                      f"{KEY_COST_COUNTED_SINCE}), as Claude Code estimates "
                      f"them. It is not the key's balance: only the Anthropic "
                      f"Console shows that. The session's whole cost, "
                      f"subscription turns included: {cost}.")
    else:
        plan_field = cost
        plan_title = f"Cost: {cost_note}"

    # --- Model ---
    effective_model = state.model or state.active_model or ""
    short_model = (
        effective_model[len("claude-"):]
        if effective_model.startswith("claude-")
        else effective_model
    )
    model_display = short_model or "auto"

    # --- Effort / thinking ---
    effort_display = state.effort if state.effort else "auto"
    thinking_display = "on" if state.thinking_enabled else "off"

    # --- Context ---
    window = model_context_window(effective_model)
    window_str = fmt_tok(window) if window else "?"
    if state.context_tokens:
        resident = min(state.context_tokens, window) if window else state.context_tokens
        context_field = f"~{fmt_tok(resident)}/{window_str} tok"
    else:
        context_field = f"~?/{window_str} tok"

    # --- Todos compact ---
    todos = state.current_todos
    if todos:
        done = sum(1 for t in todos if t.get("status") == "completed")
        in_prog_label = ""
        for t in todos:
            if t.get("status") == "in_progress":
                label = (t.get("activeForm") or t.get("content") or "").strip()
                label = label.replace("\n", " ")
                if len(label) > 50:
                    label = label[:49] + "…"
                in_prog_label = label
                break
        todos_compact = f"{done}/{len(todos)}"
    else:
        todos_compact = None
        in_prog_label = ""

    # --- Assemble ---
    return {
        "session_id": state.session_id,
        "session_title": session_title,
        # The name other sessions address this one by, as its CLI advertises
        # it; None until it has been read.  The registry identity and whether
        # the name was given explicitly go to the field's tooltip.
        "agent_name": state.cli_name,
        "agent_registry": state.agent_registry_name,
        "agent_name_given": state.agent_name,
        "cwd": config.cwd,
        "busy_label": busy_label,
        "busy_class": busy_class,
        "busy_prefix": busy_prefix,
        "busy_since": busy_since,
        # What the hub routes a prompt by (a turn running or a connect in
        # flight queues it), apart from which state the bar shows, where
        # "rate limited" outranks both: a tab's busy state is read from these.
        "busy": bool(state.busy),
        "connecting": bool(state.connecting),
        "turns": state.turns,
        "plan_field": plan_field,
        "plan_title": plan_title,
        "config_dir": str(account_dir(getattr(config, "config_dir", None))),
        "account": state.account,
        "is_subscription": state.is_subscription,
        "rate_limits": rate_limits,
        "model": model_display,
        "effort": effort_display,
        "thinking": thinking_display,
        "context_field": context_field,
        "context_tokens": state.context_tokens,
        "todos_compact": todos_compact,
        "todos_in_progress": in_prog_label,
        "bg_count": len(state.background_tasks),
        "queued_count": len(state.queued_prompts),
        # Self-paced wakeup loop: a wall-clock deadline the frontend counts
        # down against its own clock, so the display stays smooth between
        # status pushes.  None when nothing is armed.
        "wakeup_at": state.wakeup_at,
        "wakeup_defers": state.wakeup_defers,
        # A resume after a usage limit, when one is scheduled: work to come, as
        # a loop's wakeup is (static/util.js restsIdle).
        "limit_resume_at": state.limit_resume_at,
        "collapse_tools": state.collapse_tools,
        "collapse_threshold": state.collapse_threshold,
        "max_dom_messages": state.max_dom_messages,
        # --confirm-close: the tab asks before it closes on a session that is
        # not resting idle (static/leave_guard.js).
        "confirm_close": bool(getattr(config, "confirm_close", False)),
        # Display gate for --show-thinking: thinking blocks are always sent in
        # full, this only decides whether they start expanded.
        "show_thinking": state.show_thinking,
        # --bg-agent-messages: off, a tab drops what background agents said.
        "bg_agent_messages": state.bg_agent_messages,
        # CLI subprocess memory.  Bytes (or None when unmeasured), plus the
        # effective recycle limit in GiB so the UI can say how close it is.
        # See SDKBridge._maybe_recycle_cli / /recycle.
        "cli_mem": state.cli_mem,
        "cli_mem_baseline": state.cli_mem_baseline,
        "cli_recycles": state.cli_recycles,
        "cli_recycle_at": (
            state.cli_recycle_at
            if state.cli_recycle_at is not None
            else float(getattr(config, "cli_recycle_at", 0.0) or 0.0)
        ),
    }


# ---------------------------------------------------------------------------
# Panel serialisation (for the frontend side panels)
# ---------------------------------------------------------------------------

# A background task's command goes with its row whole up to this long.  The
# panels go to every tab in every status update, for as long as the task
# runs (and a finished agent's row while it is kept), so a longer command is
# sent cut, saying how much is left out, and the row reads it whole when it
# is opened (server.PANEL_TASK_COMMAND, from the task's own entry).
ROW_COMMAND_CHARS = 1000


def _row_command(command: Any) -> dict[str, Any]:
    """The fields of a background task's row that carry its *command* (the
    whole Bash command, or None): ``command``, whole if it is short enough,
    else its start, with ``command_more``, how many characters are left
    out -- a count the page need not make itself, in units its strings do
    not share."""
    if not isinstance(command, str) or len(command) <= ROW_COMMAND_CHARS:
        return {"command": command}
    return {"command": command[:ROW_COMMAND_CHARS],
            "command_more": len(command) - ROW_COMMAND_CHARS}


def state_to_panels_dict(state: State) -> dict[str, Any]:
    """Produce the JSON-serialisable blob for the three side panels."""

    # Active (foreground) tools.  A row is what it draws, its summary line
    # (tool_manager.row_header), never the tool's input: this goes to every
    # tab in every status update, and the input reaches a tab once, with the
    # call's block in the chat.
    active_tools_list = []
    for tool_id, info in state.active_tools.items():
        active_tools_list.append({
            "tool_use_id": tool_id,
            "seq": info.get("seq"),
            "name": info.get("name"),
            "header": info.get("header") or {"name": info.get("name")},
            "started_at": info.get("started_at"),
            "is_background": info.get("is_background", False),
        })

    # Background tasks.  Each row carries what we observed about whether it
    # is still doing anything -- see bg_stall: a task the CLI never closes out
    # stays here forever, and the panel is the only place that can say whether
    # it is working or hung.
    bg_tasks_list = []
    _mono = time.monotonic()
    for task_id, info in state.background_tasks.items():
        bg_tasks_list.append({
            "task_id": task_id,
            "seq": info.get("seq"),
            "name": info.get("name"),
            "task_type": info.get("task_type"),
            "started_at": info.get("started_at"),
            "tool_use_id": info.get("tool_use_id"),
            **_row_command(info.get("command")),
            "stalled": bg_stall.stall_state(info, now=_mono) == bg_stall.STALLED,
            "stall_note": bg_stall.describe_stall(info, now=_mono),
            # How its ✕ stops it: killing the process tree we identified, or
            # asking the CLI (SDKBridge.kill_bg_task).
            "stop_with": "process" if info.get("pid") else "cli",
            "kill_note": info.get("kill_note"),
            # What it is doing, in the CLI's words (its task_progress).
            "activity": info.get("activity"),
        })

    # Completed tools still in grace period
    completed_tools_list = []
    now = time.monotonic()
    expired = []
    for tool_id, info in state.completed_panel_tools.items():
        grace_end = info.get("grace_end", 0)
        if now > grace_end:
            expired.append(tool_id)
            continue
        completed_tools_list.append({
            "tool_use_id": tool_id,
            "seq": info.get("seq"),
            "name": info.get("name"),
            "header": info.get("header") or {"name": info.get("name")},
            "duration": info.get("duration"),
            "is_error": info.get("is_error", False),
        })
    for tid in expired:
        state.completed_panel_tools.pop(tid, None)

    # Completed bg tasks still in grace period, or kept for what they said
    completed_bg_list = []
    expired_bg = []
    for task_id, info in state.completed_panel_bg.items():
        kept = bg_row_kept(state, info)
        said = state.bg_agent_texts.get(info.get("tool_use_id") or "")
        if now > info.get("grace_end", 0) and not kept:
            expired_bg.append(task_id)
            continue
        completed_bg_list.append({
            "task_id": task_id,
            "seq": info.get("seq"),
            "name": info.get("name"),
            "status": info.get("status"),
            "duration": info.get("duration"),
            **_row_command(info.get("command")),
            # What a background agent said stays in its row once it ends:
            # its texts are kept under the tool use that started it.
            "tool_use_id": info.get("tool_use_id"),
            # ...and the row with them, until the user dismisses it.  A page
            # offers to dismiss only a row that says so: a hub older than it
            # keeps no row, and has nothing to dismiss one with.
            "kept": kept,
            # How many of them have never been on screen: dismissing the row
            # asks first if any, as it would throw them away unread.
            "unseen": agent_unseen(said) if said else 0,
        })
    for tid in expired_bg:
        gone = state.completed_panel_bg.pop(tid, None) or {}
        # Its agent said nothing (else the row would be kept): its record,
        # a count of tool calls, goes with its row.  One running again under
        # the tool use has a row of its own, and keeps it.
        agent = gone.get("tool_use_id")
        if agent and not any(t.get("tool_use_id") == agent
                             for t in state.background_tasks.values()):
            state.bg_agent_texts.pop(agent, None)

    # Todos
    todos_list = []
    for t in state.current_todos:
        todos_list.append({
            "content": t.get("content", ""),
            "status": t.get("status", "pending"),
            "activeForm": t.get("activeForm"),
        })

    # Pending prompt queue
    queue_list = [
        {"index": i, "text": text}
        for i, text in enumerate(state.queued_prompts)
    ]

    return {
        "active_tools": active_tools_list,
        "background_tasks": bg_tasks_list,
        "completed_tools": completed_tools_list,
        "completed_bg": completed_bg_list,
        "todos": todos_list,
        "queued_prompts": queue_list,
    }
