"""Mutation-check the test suites that guard the trickiest fixes.

Each mutation undoes one part of a fix.  A mutation the suite still *passes* is
a part of that fix nothing actually verifies -- either the test is missing or
the code is dead.  Both kinds have been found here: a vacuous collapse-gap
test, a catch-up test that never fired a second visibilitychange, a real hole
where a trim parked on a frame while visible was stranded by hiding, and a
cancelAnimationFrame that no test could distinguish from its absence (removed
rather than kept unverified).

Targets:

  chat       static/chat.js  x tests/hidden_window.test.js         (node)
             the rendering half -- trimming and scrolling while hidden
  app        static/app.js   x tests/reconnect_on_show.test.js     (node)
             the transport half -- reconnecting a socket that died while hidden
  reconnect  sdk_bridge.py   x tests/test_reconnect_bg_tasks.py    (pytest)
             what a reconnect does to running background tasks
  queue      session.py      x tests/test_queue_persistence.py     (pytest)
  queue-     server.py       x tests/test_queue_persistence.py     (pytest)
   server    whose queued prompts a starting session may adopt
  extauth    server.py       x test_external_access_policy.py +    (pytest)
                               test_external_auth.py
             who may reach the hub from outside the LAN, what counts
             as a failed password attempt, and what a refusal tells
             the page and the log
  extpass-   config.py, server.py, commands.py x test_external_password.py
   config/   where the external password comes from (a file, the flags,
   server/   the variables), what is said of a file that gives none, and
   commands  that nothing the hub starts inherits it, and that the next
             hub gets it in its environment, never on its command line
  tailscale- server.py, config.py, commands.py x test_trust_tailscale.py
   server/   --trust-tailscale: a connection passes as the LAN's only when
   config/   both its ends are Tailscale addresses, and only when asked
   commands
  signin-    server.py, commands.py x test_signin_cookie.py
   server/   the sign-in cookie: an HMAC under the account's key, kept in a
   commands  file, of the password's hash; /sign-out-all replaces the key
  proxy-     server.py, config.py, commands.py, session.py x test_proxy_trust.py
   server/   a request a proxy passed on is an outside one; --lan-trust
   config/   says which addresses pass at all, and under off the hub's
   commands/ own launches show the local token; every hub proves it holds
   session   that token before its launches and peers send it anything,
             and that only on the connection it proved itself on; and
             its port is its alone
  crosssite- server.py x test_cross_site.py
   server    another site's page is refused, from any address, with any
             credential; a link from it opens the page, not a session
  hostnames- server.py, config.py x test_host_names.py; app.js x
   server/   test_external_auth.py
   config/   a request sent to a name the hub does not answer to is
   app       refused (DNS rebinding); --allowed-host adds a name
  linkactions- server.py x test_link_actions.py; app.js, lobby.js x
   server/   reconnect_on_show.test.js
   app/      nothing an address asks is done by a GET, nor before the
   lobby     user says so unless the hub's own page built the link
  switchpage static/switch.js x tests/switch_page.test.js     (node)
             the page ?cwd= and ?resume= open asks, then POSTs
  detach-    server.py x tests/test_detach_identity.py        (pytest)
   identity  a --detach launch opens the browser only at a server that
             proves it is its child, and every launch opens it where
             the hub says (localhost, or 127.0.0.1 if [::1] is held);
             the launch hands its child the port it bound, riding out
             one held as any launch does, and the child serves it
  restart-   server.py, sdk_bridge.py, config.py x
   handover/ tests/test_restart_handover.py; lobby.js x
   handover- tests/lobby_restart.test.js
   bridge/   a restart hands its port to the replacement or is called
   handover- off: the old hub serves until the replacement is ready,
   config/   stops accepting, and leaves once it proves it serves the
   lobby     same port; the port is never free, never another: sockets
             that cannot be handed over call it off; called off too
             if the hub changed
             while the replacement started, or failed in any way; a hub
             shut down meanwhile takes the replacement with it; the
             replacement starts no CLI, and restores no queue, before
             the old hub has gone, and tells its lobbies it is new; the
             lobby says a restart called off in its notice bar, and an
             answer lost as such
  restart-   server.py x tests/test_restart_notice.py; lobby.js x
   notice/   tests/lobby_restart_notice.test.js
   notice-   every lobby is told of the hub's last restart, pushed when
   lobby     it changes and in every list after: one under way, which
             keeps Restart from a second; one called off, and why, till
             a lobby dismisses it for all; nothing from a hub of before
  restart-   server.py x tests/test_restart_hint.py; status.js, app.js x
   hint/     tests/session_restart_hint.test.js
   hint-     every session tab says a restart is under way, above its
   status/   status bar -- in its status snapshot, pushed when it
   hint-app  changes and on every attach -- and why one was called off,
             for a minute; nothing from a hub of before
  busy-port/ server.py, config.py x tests/test_busy_port.py    (pytest)
   busy-     a launch binds its port first, and serves that socket,
   port-     looking for no hub on a port it could bind; one whose port
   config    is busy joins the user's hub there, refuses to start
             (external access, --trust-tailscale, --port given) naming
             what holds it, or moves -- binding it if it is let go
             meanwhile, before any look at it, and asking a hub that
             could not open the session no more; --port 0 is a port the
             system picks
  file-      file_replace.py, session.py, record_store.py,
   replace/  copy_session.py, copy_session_tui.py x test_file_replace.py;
   session/  the repair tool x test_repair_session_jsonl.py
   store/    a file kept whole is put in its place, and read back,
   copy/     while Windows refuses for a moment (another process holds
   picker/   it open): tried again off the event loop, once on it,
   repair    given up on, and a folder or read-only file raised at once
  pins       session.py x tests/test_session_titles.py         (pytest)
             a rename is pinned in the pin file as it is, keeping the
             pins another hub made since; one that cannot be read is
             neither saved over nor kept as an empty table; the pins of
             transcripts gone are dropped, of those missing for now kept
  indexes    session.py x test_session_titles.py + test_session_integrity.py
             the title and integrity indexes, every hub's: one that
             cannot be read is not saved over, a write keeps what the
             file holds, and drops the entries of transcripts that are
             gone -- not of those missing only for now
  connband-  static/app.js, static/lobby.js x reconnect_on_show.test.js
   app/lobby the lobby says when its connection is down, and a
             socket the hub refused is not retried
  foreign    server.py       x test_foreign_running_sessions.py    (pytest)
             a session running in *another* hub is running, not "recent"
  stale      server.py       x tests/test_stale_sources.py      (pytest)
             a hub that has been up for days is running the code it
             started with, and must be able to say so
  status-    server.py       x tests/test_status_ticker.py      (pytest)
   ticker    a session's tabs are sent its status snapshot only when it
             changed, and once a heartbeat whatever, by the hub's
             monotonic clock; a pending bell goes out either way
  lobbycard  static/lobby.js  x tests/lobby_running_card.test.js (node)
             a running card says what it is and only what it knows:
             the title outranks its badges, and a session owned by
             another hub is never "current"
  move-    static/move.js x tests/move_overlay.test.js    (node)
   ui        the overlay sends both axes -- account and directory --
             and leaving one alone does not disturb the other
  move-    copy_session.py x tests/test_move_directory.py     (pytest)
   copy      what a session carries with it when it changes directory:
             the project slug, the per-record cwd and gitBranch -- and
             what it must NOT carry, i.e. the transcript's own paths
  move-    server.py       x tests/test_move_directory.py     (pytest)
   server    where /move files the copy and starts the runtime
  loop       sdk_bridge.py   x tests/test_loop_control.py          (pytest)
             the self-paced wakeup loop can be stopped -- by the agent
             (ScheduleWakeup stop=true) and by the operator (/loop off) --
             and a wakeup that keeps landing mid-turn gives up rather than
             re-arming itself forever
  halt-*     server.py x tests/test_halt_surfacing.py (pytest), and
             static/lobby.js x tests/lobby_halts.test.js (node)
             a halt nobody is left to lift is recognisable as one in the
             lobby, with its Lift; and sdk_bridge.py x the same tests:
             each conversation is told once, nothing lost on the way
  preflight  server.py x tests/test_dependency_preflight.py (pytest)
             a hub refuses to start without the packages it needs, or
             with an agent-comms too old, and leaves its CLIs the
             environment agent-comms reads
  mcpconfig  sdk_bridge.py x tests/test_agent_comms_surfacing.py (pytest)
             the halt tools go beside the servers a --mcp-config gives
  mcp-signin server.py x tests/test_mcp_signin.py  (pytest)
             /mcp auth and /mcp callback: what the watcher counts as the
             sign-in, the CLI that holds the flow, the reconnect the CLI
             leaves to a pasted address (design.md section 6i)
             (The agent-comms package -- identity, registry, messaging, halt,
             its command line and halt tools -- has its own sweep and its own
             mutants: tools/mutate.py there.)
  starve/    tools/starve.py, tools/stress.py x tests/test_stress_tool.py
   stress    starving the tests on purpose: starved only while a test's
             phase runs, spinners idle, pinned and never left behind; the
             runner's counts, kept output and killed trees

The first two are design.md section 7, "Nothing that must keep working may be
gated on an animation frame"; the third is section 6d, "A reconnect is not free
while background tasks are running"; the queue pair is section 6, "The queue is
persisted, and it belongs to a *session*, not to a directory"; extauth is
section 9, "External access is off until you turn it on, with a password";
foreign is section 8, "The lobby".

Both kinds of survivor have shown up in the queue target and both were worth
more than the mutation: an age test that derived its timestamps from the
constant it was meant to pin (so it passed for a 1-second cap), and a
``restore=`` flag on each call site that the sweep proved the safety did not
depend on -- deleted rather than covered.

Run from anywhere:

    python tools/mutate.py             # every target
    python tools/mutate.py app         # one target

Exits 0 only when every mutation is caught.

Or only some of a target's mutants (``select``), each choice narrowing the
one before:

    python tools/mutate.py restart-handover:43-74       # by index, as printed
    python tools/mutate.py restart-handover:40-80,86-91,94 restart-hint:2
    python tools/mutate.py restart-handover --name "port"    # name contains
    python tools/mutate.py --changed-since main~3       # every target

``--name`` matches in any case and may be given again; each must match a
mutant.  ``--changed-since REV`` keeps the mutants added or changed in this
file since REV, those anchored on a line of the source changed since, and
those whose anchor no longer appears exactly once; the working tree counts,
committed or not.  A choice that names a mutant that is not there, or no
mutant at all, is an error (exit 2), and a narrowed run lists what it chose,
by index and name, before the sweep and again in the summary.

**The project itself is never modified.**  A run copies it to a scratch
directory -- every file git tracks, the untracked files it would add, and
node_modules -- mutates the copy, runs the suites there, and deletes it on the
way out.  Until 2026-10-02 the mutants were written into the live tree and
the originals put back afterwards, and that cost a file.  A backup taken
mid-sweep captured copy_session.py with a mutation in it; when the file was
later deleted by accident, the backup restored the mutant.  A live tree has
more readers than the sweep: backups, the hub (which serves static/ fresh to
every tab that loads, so a tab reloaded during a sweep of app.js ran a mutant),
and other agents' editors.  The restore was a hazard too: it wrote back the
file as read at the start, undoing any edit made to it during the sweep.

The copy goes in the system temp directory, or ORCH2_MUTATE_SCRATCH if set,
named orchestrator2-mutate-<pid>-...  A run killed outright cannot delete its
own copy, so each run first deletes any whose process has gone.  Python runs
with PYTHONDONTWRITEBYTECODE and the copy has no __pycache__, so every run
compiles the source as it stands (see ``run``).  A <source>.mutbak left in the
project is from the old in-place sweep killed mid-mutation, and the source
beside it may still be a mutant; a run refuses to start until it is dealt
with.

**A mutant that would fail everywhere is not run.**  A Python one that does
not compile, or that uses a name pyflakes finds undefined in it but not in
the original, or a JavaScript one that does not parse as a page's <script>,
fails every test that loads the file, so its being caught would prove
nothing about what it claims to break.  (JavaScript is only parsed: nothing
checks its names.)  It is reported as a survivor, with the reason
(``_fails_everywhere``, ``_js_parse_error``).
"""
import argparse
import ast
import functools
import importlib.util
import locale
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MOVECMD_MUTATIONS = [
    ("/move is not intercepted, so it goes to the server as an unknown command",
     "    if (text === '/move' || text.startsWith('/move ')) {",
     "    if (false) {"),

    ("a bare prefix match swallows /moved and anything else starting with it",
     "    if (text === '/move' || text.startsWith('/move ')) {",
     "    if (text.startsWith('/move')) {"),

    ("only the bare command is caught, so /move <dir> goes to the server",
     "    if (text === '/move' || text.startsWith('/move ')) {",
     "    if (text === '/move') {"),

    ("the path argument is dropped, so /move <dir> prefills nothing",
     "      Move.open(text.slice('/move'.length).trim());",
     "      Move.open();"),

    ("the command is opened *and* forwarded to the server",
     "      Move.open(text.slice('/move'.length).trim());\n      return;",
     "      Move.open(text.slice('/move'.length).trim());"),
]

PANELSTOGGLE_MUTATIONS = [
    ("the queue count never reaches the toggle, so nothing says the panels "
     "hold anything (the original report)",
     "    _updateAgent(status);\n    _updateToggleCount(status);",
     "    _updateAgent(status);"),

    ("the badge is shown even when the queue is empty, so it stops being a "
     "signal",
     "    elToggleCount.hidden = n === 0;",
     "    elToggleCount.hidden = false;"),

    ("the badge is never shown",
     "    elToggleCount.hidden = n === 0;",
     "    elToggleCount.hidden = true;"),

    ("the badge shows a stale count, because the change-guard latches",
     "    if (_prev.toggleCount === n) return;\n    _prev.toggleCount = n;",
     "    if (_prev.toggleCount !== undefined) return;\n    _prev.toggleCount = n;"),

    ("the count is read from the wrong field",
     "    const n = status.queued_count || 0;",
     "    const n = status.bg_count || 0;"),

    ("the badge is a bare number with nothing saying what it counts",
     "    elToggleCount.title = n === 1 ? '1 queued prompt' : n + ' queued prompts';",
     "    elToggleCount.title = '';"),
]

# The elapsed clock, h:mm:ss, the hub's and the page's alike.
# tests/test_clock_format.py, and the status bar's in reconnect_on_show.test.js.
CLOCK_STATE_MUTATIONS = [
    ("the hub's clock leaves its minutes one digit (6:9:26)",
     '    return f"{h}:{m:02d}:{s:02d}"',
     '    return f"{h}:{m}:{s:02d}"'),

    ("the hub writes a negative time as -1:59:59, where the page writes 0:00:00",
     "    total = int(seconds) if seconds > 0 else 0\n",
     "    total = int(seconds)\n"),
]

CLOCK_UTIL_MUTATIONS = [
    ("the page's clock leaves its minutes one digit (6:9:26)",
     "    return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;",
     "    return `${h}:${m}:${String(s).padStart(2, '0')}`;"),
]

# A hit usage limit says when it resets, and its windows' figures stay.
# tests/test_resume_after_limit.py, tests/reconnect_on_show.test.js.
RATELIMIT_STATE_MUTATIONS = [
    ("a hit limit with no resume armed says nothing of when it lifts",
     "        busy_label = \"rate limited\" + (\n"
     "            resumes or f\" · resets {fmt_reset_time(int(state.rate_limit_resets_at))}\")\n",
     "        busy_label = \"rate limited\" + resumes\n"),

    ("a hit limit drops its windows' figures",
     "        for w in known + others:\n",
     "        for w in ([] if is_rate_limited(state, now_ts) else known + others):\n"),

    ("a limit is still in force at its reset",
     "                and state.rate_limit_resets_at > now)\n",
     "                and state.rate_limit_resets_at >= now)\n"),
]

RATELIMIT_STATUS_MUTATIONS = [
    ("the rate-limit field is left with no tooltip, or a stale one",
     "    _set(elRateLimit, 'title', RATE_LIMIT_TITLE);\n",
     ""),
]

STATUSLOOP_MUTATIONS = [
    ("the loop counts down in another shape than the clocks beside it",
     "    let text = left < 1 ? 'now' : Util.formatDuration(Math.round(left));",
     "    let text = left < 1 ? 'now' : Math.round(left) + 's';"),

    ("the wakeup countdown is never shown (the original gap)",
     "      const show = at !== null;",
     "      const show = false;"),

    ("the field is shown even with no wakeup armed",
     "      const show = at !== null;",
     "      const show = true;"),

    ("a missing field is read as an armed wakeup",
     "    const at = (typeof status.wakeup_at === 'number') ? status.wakeup_at : null;",
     "    const at = status.wakeup_at || 0;"),

    ("the label and separator are left hidden, so a bare number appears",
     "      for (const el of [elLoop, elLoopSep, elLoopLabel]) {",
     "      for (const el of [elLoop]) {"),

    ("the countdown never ticks, so it freezes between status pushes",
     "      if (show && !_loopTimer) _loopTimer = setInterval(_renderLoop, 1000);",
     "      if (false) _loopTimer = setInterval(_renderLoop, 1000);"),

    ("a deferred wakeup looks like an ordinary one",
     "    if (_wakeupDefers) text += ' \u00b7 deferred ' + _wakeupDefers;",
     "    if (false) text += ' \u00b7 deferred ' + _wakeupDefers;"),

    ("every wakeup claims to be deferred",
     "    if (_wakeupDefers) text += ' \u00b7 deferred ' + _wakeupDefers;",
     "    if (true) text += ' \u00b7 deferred ' + _wakeupDefers;"),

    ("the tooltip stops saying how to stop it",
     "         + '  Stop it with /loop off.');",
     "         + '');"),

    ("a wakeup armed during a turn does not say it waits for the turn",
     "    else if (_wakeupBusy) text += ' · after this turn';",
     "    else if (false) text += ' · after this turn';"),

    ("every wakeup says it waits for a turn, idle or not",
     "    else if (_wakeupBusy) text += ' · after this turn';",
     "    else if (true) text += ' · after this turn';"),

    ("a deferred wakeup during a turn says both",
     "    if (_wakeupDefers) text += ' · deferred ' + _wakeupDefers;\n"
     "    else if (_wakeupBusy)",
     "    if (_wakeupDefers) text += ' · deferred ' + _wakeupDefers;\n"
     "    if (_wakeupBusy)"),

    ("the tooltip does not say a wakeup never fires mid-turn",
     "         + (_wakeupBusy && !_wakeupDefers\n",
     "         + (false\n"),

    ("the tooltip says it waits for the turn when it was deferred as well",
     "         + (_wakeupBusy && !_wakeupDefers\n",
     "         + (_wakeupBusy\n"),
]

CHATMODAL_MUTATIONS = [
    ("every modal falls back to inline text again, because a top-level const "
     "is not a property of window (the original bug)",
     "    if (typeof App !== 'undefined' && typeof App.openModal === 'function') {",
     "    if (window.App && typeof App.openModal === 'function') {"),

    ("the modal is opened *and* echoed inline, duplicating every /help",
     "      App.openModal(title, content);\n    } else {",
     "      App.openModal(title, content);\n    }\n    if (true) {"),
]

CHAT_MUTATIONS = [
    ("a trimmed tool block is kept alive to pair results with, its output "
     "with it, for as long as the tab is open",
     "      const node = kids[first + i];\n      _forgetToolBlocks(node);\n",
     "      const node = kids[first + i];\n"),

    ("_onNextFrame always schedules a frame (the original bug)",
     "if (_hidden()) { fn(); return null; }",
     ""),

    ("_hidden() never reports hidden",
     "return typeof document !== 'undefined' && document.hidden === true;",
     "return false;"),

    ("_scrollToBottom pays for layout while hidden",
     "    if (_hidden()) {\n      _scrollPendingOnShow = true;\n      _maybeTrimOldMessages();\n      return;\n    }",
     ""),

    ("becoming visible does not catch up the deferred scroll",
     "    if (_scrollPendingOnShow) {\n      _scrollPendingOnShow = false;\n      if (_autoScroll) _followToBottom();\n    }",
     ""),

    ("the catch-up latch is never cleared, so it fires spuriously",
     "      _scrollPendingOnShow = false;\n",
     ""),

    ("hiding leaves the collapse gaps open (they wedge the trimmer shut)",
     "      _cancelGap();\n      _cancelShortGap();\n"
     "      // Likewise a trim that was already waiting on a frame",
     "      // Likewise a trim that was already waiting on a frame"),

    ("hiding does not reclaim a trim stranded on a frame",
     "      _reclaimStrandedTrim();\n",
     ""),

    ("_trimNow does not re-check the cap, so a stale frame eats live messages",
     "    if (_maxDomChildren && n > _maxDomChildren) {\n",
     "    if (_maxDomChildren) {\n"),

    ("no visibilitychange listener at all",
     "document.addEventListener('visibilitychange', _onVisibilityChange);",
     ""),

    ("history replay yields per batch even while hidden",
     "      } while (idx < messages.length && _hidden());",
     "      } while (false);"),

    ("history replay never yields, even while visible",
     "      } while (idx < messages.length && _hidden());",
     "      } while (idx < messages.length);"),

    ("the do/while degenerates into a plain block",
     "      do {\n        const end = Math.min(idx + BATCH, messages.length);",
     "      {\n        const end = Math.min(idx + BATCH, messages.length);"),

    ("the hidden replay path recurses instead of looping",
     "      } while (idx < messages.length && _hidden());",
     "      } while (false);\n"
     "      if (idx < messages.length && _hidden()) { _renderBatch(); return; }"),

    ("the trim latch is never released",
     "  function _trimNow() {\n    _trimPending = false;",
     "  function _trimNow() {"),

    ("trimming removes from the wrong end (newest go, oldest stay)",
     "    range.setStartBefore(kids[first]);\n    range.setEndBefore(kids[first + remove]);",
     "    range.setStartBefore(kids[first + n - remove]);\n    range.setEndAfter(elMessages.lastChild);"),
]

APP_MUTATIONS = [
    ("the /move account list is dispatched behind window.Move again, "
     "which a top-level const never sets (the original bug)",
     "      if (typeof Move !== 'undefined') Move.renderAccounts(msg);",
     "      if (window.Move) Move.renderAccounts(msg);"),

    ("a failed switch is reported to nobody",
     "      if (typeof Move !== 'undefined') Move.error(msg);",
     "      if (window.Move) Move.error(msg);"),

    ("the switch overlay is never closed, so it covers the session it "
     "switched to",
     "      if (typeof Move !== 'undefined') Move.close();",
     "      if (window.Move) Move.close();"),

    ("a reconnect stops telling the lobby to resubscribe",
     "      Lobby.onReconnect();\n",
     ""),

    ("the restart UI never runs",
     "      Lobby.showReloadingAndPoll();\n",
     ""),

    ("no visibilitychange listener at all (the original bug)",
     "    document.addEventListener('visibilitychange', _onVisibilityChange);",
     ""),

    ("becoming visible does not reconnect, it only checks",
     "    if (_serverShutdown && !_retriesExhausted) return;\n    reconnect();\n  }",
     "    if (_serverShutdown && !_retriesExhausted) return;\n  }"),

    ("hiding reconnects too, so the retry storm runs unattended",
     "    if (document.hidden) { _hiddenAt = Date.now(); return; }\n",
     "    if (document.hidden) { _hiddenAt = Date.now(); }\n"),

    ("an exhausted retry budget is not recorded, so it can never be undone",
     "      _retriesExhausted = true;\n",
     ""),

    ("a deliberate server shutdown is treated as our own impatience",
     "    if (_serverShutdown && !_retriesExhausted) return;",
     ""),

    ("the exhausted-budget exception is dropped, so giving up stays permanent",
     "    if (_serverShutdown && !_retriesExhausted) return;",
     "    if (_serverShutdown) return;"),

    ("showing reconnects over a healthy socket, sending an untyped /connect",
     "    if (document.hidden) { _hiddenAt = Date.now(); return; }\n"
     "    if (ws && ws.readyState === WebSocket.OPEN) return;\n",
     "    if (document.hidden) { _hiddenAt = Date.now(); return; }\n"),

    ("the exhausted flag is never cleared, so it outlives its recovery",
     "    _serverShutdown = false;\n    _retriesExhausted = false;\n    reconnectAttempt = 0;",
     "    _serverShutdown = false;\n    reconnectAttempt = 0;"),
]

RECONNECT_MUTATIONS = [
    ("/clear leaves a ghost turn of the old CLI's open, and the new session "
     "reads working with nothing running",
     "            if self.state.busy and not self.turn_active.is_set():\n"
     '                self._abandon_ghost_turn("its CLI was stopped")\n',
     "            pass\n"),

    ("the orphaned tasks are dropped in silence again (the original bug)",
     '        await self._orphan_bg_tasks("the reconnect")\n',
     ""),

    ("the registry is left populated, so bg-wait parks on a wakeup that can "
     "never come",
     "        self.state.background_tasks.clear()\n",
     ""),

    ("a nameless task warns about nothing",
     '            labels.append(str(label).strip() if label else f"task {task_id}")',
     '            labels.append(str(label).strip() if label else "")'),

    ("the whole list is dumped into the warning",
     '                    len(labels), why, ", ".join(labels))\n        shown = ", ".join(labels[:5])\n        if len(labels) > 5:\n            shown += f", and {len(labels) - 5} more"\n',
     '                    len(labels), why, ", ".join(labels))\n        shown = ", ".join(labels)\n'),

    ("a reconnect with nothing running still warns",
     "        if not labels:\n            return 0\n",
     ""),

    ("/model reconnects regardless, orphaning the tasks it was told about",
     '        if not running:\n            await self.reconnect()\n            return True\n        n = len(running)\n',
     '        await self.reconnect()\n        return True\n        n = len(running)\n'),

    ("the deferred request is never recorded, so it is simply dropped",
     '        self._deferred_reconnect = reason\n        log.info("deferring reconnect (%s): %d bg task(s) running", reason, n)\n',
     '        log.info("deferring reconnect (%s): %d bg task(s) running", reason, n)\n'),

    ("the deferral is silent, so /model looks like it did nothing",
     '                f"{reason} — takes effect once the {n} running background "',
     '                f"— takes effect once the {n} running background "'),

    ("the flush ignores tasks still running, which un-does the deferral",
     "        return bool(self._active_bg_tasks() or self.turn_active.is_set()\n",
     "        return bool(self.turn_active.is_set()\n"),

    ("nothing is ever flushed, so a deferred switch never applies",
     "        reason = self._deferred_reconnect\n        if reason is None:\n"
     "            return False\n",
     "        return False\n        reason = self._deferred_reconnect\n"
     "        if reason is None:\n            return False\n"),

    ("a reconnect does not satisfy the pending one, so it happens twice",
     "        self._deferred_reconnect = None\n"
     "        # The old CLI subprocess is about to die",
     "        # The old CLI subprocess is about to die"),

    ("/connect is deferred too, leaving no way to override the wait",
     "                reconnect_forced = True\n",
     ""),

    ("every between-turns reconnect is forced, so /model orphans again",
     "            elif reconnect_forced:\n                await self.reconnect()\n"
     "            else:\n"
     "                await self._reconnect_or_defer(reconnect_reason)",
     "            else:\n                await self.reconnect()"),

    ("the turn boundary does not flush, so the switch waits for the one after",
     "            await self._flush_deferred_reconnect()\n\n"
     "        # A /rename typed during the turn",
     "            pass\n\n        # A /rename typed during the turn"),

    ("the bg-all-done wakeup does not flush, so a parked session never applies it",
     "                await self._flush_deferred_reconnect()\n"
     "                prompt = await self._pop_queued_prompt()",
     "                prompt = await self._pop_queued_prompt()"),

    ("the context trim runs under a background task and swaps the session id",
     '                and not self._active_bg_tasks() and await self._cli_free()):',
     '                and await self._cli_free()):'),

    ("the trim is skipped unconditionally, disabling the rolling window",
     '                and not self._active_bg_tasks() and await self._cli_free()):',
     '                and not state.session_id):'),

    ("the trim cuts off a turn the CLI went straight on to",
     '                and not self._active_bg_tasks() and await self._cli_free()):',
     '                and not self._active_bg_tasks()):'),

    ("/clear discards the tasks without saying which",
     '        await self._orphan_bg_tasks("/clear")\n',
     ""),

    ("/clear leaves a deferred switch armed, so it reconnects a second time",
     "        self._deferred_reconnect = None\n        self._rerun_refused_turn = False\n",
     "        self._rerun_refused_turn = False\n"),

    ("giving up on a dead CLI leaves the registry pointing at a dead process",
     '            await self._orphan_bg_tasks("the CLI exiting for good")\n',
     ""),
]

# A launch of a session another process holds is sent to it, not parked.
# tests/test_launch_elsewhere.py.
LAUNCHELSEWHERE_MUTATIONS = [
    ("a session held elsewhere is opened here, to park refused",
     "    if existing is None and holder is not None:\n",
     "    if False:\n"),

    ("the launch takes the answer for a session the hub could not open",
     "        raise LaunchElsewhere(data[\"elsewhere\"])\n",
     "        return None\n"),

    ("a launch sent elsewhere goes nowhere",
     "    except LaunchElsewhere as exc:\n"
     "        _go_to_holder(exc.holder, cfg, join_account)\n",
     "    except LaunchElsewhere as exc:\n"
     "        return True\n"),

    ("the holder hub is not joined, so what the launch carries is dropped",
     "            _join_hub(dataclasses.replace(cfg, port=port), join_account, hub)\n",
     "            pass\n"),

    ("a runtime parked on the held session is joined, a dead end",
     "    if existing is not None and holder is not None and _parked_elsewhere(existing):\n",
     "    if False:\n"),

    ("every launch scans every process, the session open here or not",
     "              if target_sid and (seen is None or _parked_elsewhere(seen)) else None)\n",
     "              if target_sid else None)\n"),

    ("a launch that did not choose a held session stops rather than start one",
     "        if holder.port is None and not resume and not no_continue:\n",
     "        if False:\n"),

    ("what the hub notes of the launch is not said",
     "    if isinstance(data.get(\"note\"), str):\n        print(data[\"note\"])\n",
     ""),

    ("the holder's hub is not opened in the browser",
     "        _open_in_browser(url)\n"
     "    else:\n"
     "        print(\"(Not opened in a tab; --open does that.)\")\n"
     "    sys.exit(0)\n",
     "        pass\n"
     "    else:\n"
     "        print(\"(Not opened in a tab; --open does that.)\")\n"
     "    sys.exit(0)\n"),

    ("a holder that is no hub is sent to as if it were one",
     "    if not port:\n        _stop_launch(\n",
     "    if False:\n        _stop_launch(\n"),
]

# What a rolling context trim carries into its new transcript besides the
# kept turns.  tests/test_trim_session.py.
TRIM_MUTATIONS = [
    ("a trim drops the session's chosen name",
     "    if title is not None:\n        output_lines.append(title)\n",
     ""),

    ("nor its permission mode",
     "    if mode is not None:\n"
     "        output_lines.append(json.dumps(mode, separators=(\",\", \":\")))\n",
     ""),

    ("a trim carries the first permission mode, not the last",
     "    mode = next((dict(m, sessionId=new_session_id) for m in reversed(records)\n",
     "    mode = next((dict(m, sessionId=new_session_id) for m in records\n"),

    ("a trim carries the file's last name, not the one the hub reads",
     "    name = _apply_rename_pin(_pin_key(src_path), raw)\n",
     "    name = raw\n"),

    ("nor finds the pin under the directory as it is on disk",
     "    name = _apply_rename_pin(_pin_key(src_path), raw)\n",
     "    name = _apply_rename_pin(str(src_path), raw)\n"),

    ("an empty last name covers the real one",
     "                and isinstance(m.get(\"customTitle\"), str) and m[\"customTitle\"].strip()),\n",
     "                and isinstance(m.get(\"customTitle\"), str)),\n"),
]

QUEUE_MUTATIONS = [
    ("what the hub sends by itself is saved, and comes back as the user's",
     "\"queue\", [str(x) for x in items if not isinstance(x, HubPrompt)])",
     "\"queue\", [str(x) for x in items])"),

    ("the queue is keyed by cwd alone again (the original bug)",
     '    slot = _sanitize_cwd(session_id) if session_id else "new"\n'
     '    return (_orch2_state_dir(config_dir) / "queues"\n'
     '            / f"{_sanitize_cwd(resolved)}__{slot}.json")',
     '    return (_orch2_state_dir(config_dir) / "queues"\n'
     '            / f"{_sanitize_cwd(resolved)}.json")'),

    ("the recorded session id is not checked on load",
     '    if not isinstance(data, dict) or data.get("session_id") != session_id:\n'
     '        return []\n',
     '    if not isinstance(data, dict):\n        return []\n'),

    ("the session id is not recorded, so nothing can be checked against it",
     'json.dumps({"cwd": cwd, "session_id": session_id,\n'
     '                                          key: items,',
     'json.dumps({"cwd": cwd,\n'
     '                                          key: items,'),

    ("a queue never goes stale",
     '    if max_age_s > 0 and (time.time() - saved_at) > max_age_s:\n',
     '    if False:\n'),

    ("an undated file is treated as fresh",
     '    if not isinstance(saved_at, (int, float)):\n        return []\n    if max_age_s > 0',
     '    if False:\n        return []\n    if max_age_s > 0'),

    ("the age cap is so tight an ordinary restart loses the queue",
     "QUEUE_MAX_AGE_S = 24 * 3600",
     "QUEUE_MAX_AGE_S = 1"),

    ("a session with no id restores whatever is in the id-less slot",
     "    if session_id is None:\n"
     "        # No session, nothing to restore *into*.",
     "    if False:\n"
     "        # No session, nothing to restore *into*."),

    ("a queue is saved for a session with no identity to restore it into",
     '    if session_id is None:\n        return\n    _keep_scoped(queue_file_for_cwd(',
     '    _keep_scoped(queue_file_for_cwd('),

    ("non-string queue entries are trusted",
     "    return [x for x in items if isinstance(x, str)]",
     "    return list(items)"),

    ("the session id is not sanitised, so it can escape the queues directory",
     '    slot = _sanitize_cwd(session_id) if session_id else "new"\n    return (_orch2_state_dir(config_dir) / "queues"\n',
     '    slot = session_id if session_id else "new"\n    return (_orch2_state_dir(config_dir) / "queues"\n'),
]

SERVER_QUEUE_MUTATIONS = [
    ("the queue is looked up without a session id at all",
     "        saved = load_persisted_queue(cwd, st.session_id, config_dir=config_dir)",
     "        saved = load_persisted_queue(cwd, config_dir=config_dir)"),

    ("the save captures the id once instead of reading it each time",
     "        lambda: save_persisted_queue(cwd, list(st.queued_prompts), st.session_id,\n"
     "                                     config_dir)",
     "        lambda _sid=st.session_id: save_persisted_queue("
     "cwd, list(st.queued_prompts), _sid,\n"
     "                                     config_dir)"),

    ("a broken queue file takes the whole session down with it",
     "    except Exception:\n        saved = []",
     "    except ValueError:\n        saved = []"),

    ("the runtime never attaches persistence at all",
     "    _attach_queue_persistence(st, cfg.cwd, cfg.config_dir)\n",
     ""),

    ("startup attaches before it knows which session it is on (the ordering bug)",
     "    _attach_queue_persistence(state, config.cwd, config.config_dir)\n\n"
     "    # If --resume was passed without an argument",
     "    # If --resume was passed without an argument"),
]

EXTAUTH_MUTATIONS = [
    ("a credential-less request counts as a failed attempt (the original bug)",
     "                    if auth or pw_param is not None:\n"
     "                        self._record_failure()",
     "                    self._record_failure()\n"
     "                    if auth or pw_param is not None:"),

    ("external access defaults back to on",
     '    enabled = getattr(config, "external_access", False) is True',
     "    enabled = True"),

    ("on with no password silently opens up instead of refusing",
     "    if password is None:\n"
     "        return ExternalAuthPolicy(False, None, (",
     "    if False:\n"
     "        return ExternalAuthPolicy(False, None, ("),

    ("a blank/whitespace password counts as a real one",
     '    password = (value or "").strip() or None',
     '    password = value'),

    ("the misconfiguration is refused but never announced",
     '        return ExternalAuthPolicy(False, None, (\n'
     '            f"external access is ON but {why} — refusing all "\n'
     '            "non-LAN connections.\\n" + EXTERNAL_HOWTO), **who)',
     '        return ExternalAuthPolicy(False, None, None, **who)'),

    ("a password alone switches external access on",
     "    if not enabled:\n"
     "        return ExternalAuthPolicy(False, None, None, **who)\n"
     "    password, why = _configured_password(config)\n",
     "    password, why = _configured_password(config)\n"
     "    if not enabled and password is None:\n"
     "        return ExternalAuthPolicy(False, None, None, **who)\n"),

    ("a refused client is not told how to enable it",
     '        self.disabled_message = disabled_message or (\n'
     '            "External access is disabled on this server.\\n\\n" + EXTERNAL_HOWTO)',
     '        self.disabled_message = disabled_message or "Forbidden."'),

    ("a valid cookie no longer survives someone else's lockout",
     "                if signed_in:\n"
     "                    if scope[\"type\"] == \"http\":\n"
     "                        send = self._send_with_cookie(scope, headers, send)\n"
     "                    else:\n"
     "                        scope[SIGNED_IN_SCOPE_KEY] = self.signin_generation\n"
     "                    await self.app(scope, receive, send)\n"
     "                    return\n",
     ""),
    ("the owner's every request hands a guesser fresh free tries",
     "                if signed_in:\n"
     "                    if scope[\"type\"] == \"http\":\n",
     "                if signed_in:\n"
     "                    self._record_success()\n"
     "                    if scope[\"type\"] == \"http\":\n"),

    ("a correct password no longer clears the throttle",
     "                # Authenticated — forgive all prior failures.\n"
     "                self._record_success()\n",
     ""),

    ("the count is not capped, and overflows",
     "        self._level = min(max(0.0, self._level - drained) + 1, self._MAX_FAILS)",
     "        self._level = max(0.0, self._level - drained) + 1"),

    ("a part-forgotten failure counts as gone",
     "        return math.ceil(self._level)",
     "        return math.floor(self._level)"),

    ("a non-ASCII credential crashes the check",
     '    return hmac.compare_digest(given.encode("utf-8", "surrogatepass"), secret)',
     '    return hmac.compare_digest(given, secret.decode("utf-8"))'),

    ("the challenge leaves the password's encoding to the client",
     """b'Basic realm="orchestrator2", charset="UTF-8"'""",
     """b'Basic realm="orchestrator2"'"""),

    ("a Latin-1 client's correct password is a wrong guess",
     '            decoded = raw.decode("latin-1")',
     '            decoded = raw.decode("utf-8", "replace")'),

    ("a password that is not text fails on every request, not at startup",
     '            self._password_bytes = (password.encode("utf-8")',
     '            self._password_bytes = (password.encode("utf-8", "surrogatepass")'),

    ("the count is capped before the window reaches its own cap",
     "    _MAX_FAILS = _FREE_ATTEMPTS + 1 + math.ceil(",
     "    _MAX_FAILS = _FREE_ATTEMPTS + math.ceil("),

    ("a forged cookie is accepted",
     "            signed_in = self._cookie_ok(cookies, self.cookie_name(scope))",
     "            signed_in = bool(cookies)"),

    ("failures are never forgotten",
     "        drained = max(0.0, now - self._last_failure) / self._MAX_LOCKOUT",
     "        drained = 0.0"),

    ("forgetting counts from before the latest failure",
     "        self._last_failure = now\n",
     ""),

    ("failures are forgotten faster than the cap lets a guesser try",
     "        drained = max(0.0, now - self._last_failure) / self._MAX_LOCKOUT",
     "        drained = max(0.0, now - self._last_failure) / (self._MAX_LOCKOUT / 5)"),

    ("a silence banks free tries: the count drains below empty",
     "min(max(0.0, self._level - drained) + 1,",
     "min((self._level - drained) + 1,"),

    ("wrong passwords stop being counted at all",
     "                    if auth or pw_param is not None:\n"
     "                        self._record_failure()",
     "                    if auth or pw_param is not None:"),

    # A refusal says why, to the page and to the log.
    ("a refused socket is closed before it is accepted -- 1006 and no reason",
     '            await receive()  # websocket.connect\n'
     '            await send({"type": "websocket.accept"})\n'
     '            await send({"type": "websocket.close", "code": ws_code,\n',
     '            await receive()  # websocket.connect\n'
     '            await send({"type": "websocket.close", "code": ws_code,\n'),
    ("every refusal closes with the same code",
     '            await send({"type": "websocket.close", "code": ws_code,',
     '            await send({"type": "websocket.close", "code": WS_CLOSE_SIGN_IN,'),

    ("the whole message goes into the close frame, past its 123 bytes",
     '                        "reason": _ws_close_reason(message)})',
     '                        "reason": message})'),

    ("a reason is cut mid-character",
     '    return first.encode("utf-8")[:123].decode("utf-8", "ignore")',
     '    return first[:123]'),

    ("a socket refused for want of a cookie is not logged",
     '                        self._refusals.note(scope, client_ip, "no password "\n'
     '                                            "and no valid sign-in cookie" + why_too)',
     "                        pass"),

    ("the password challenge itself is logged",
     '                    elif scope["type"] == "websocket":',
     "                    else:"),

    ("an address's repeats are written every time",
     "        if ((last is not None and now - last < self.REPEAT_AFTER)",
     "        if ((False)"),

    ("an address is never written again",
     "        if ((last is not None and now - last < self.REPEAT_AFTER)",
     "        if ((last is not None)"),

    ("the log is not capped across addresses",
     "                or len(self._written) >= self.PER_MINUTE):",
     "                or False):"),

    ("the minute never ends",
     "        while self._written and now - self._written[0] >= 60.0:\n"
     "            self._written.popleft()\n",
     ""),

    ("what was held back is never written",
     "        if not self._held:\n            return\n",
     "        return\n"),

    ("the count of what was held back is never scheduled",
     "                asyncio.get_running_loop().call_later(self.FLUSH_AFTER, self.flush)",
     "                asyncio.get_running_loop()"),

    ("the path is written raw, so a request can forge log lines",
     '    path = quote(scope.get("path") or "/", safe="/")',
     '    path = scope.get("path") or "/"'),

    ("a long path is written whole",
     "    if len(path) > 200:",
     "    if False:"),

    ("uvicorn's access log keeps a ?password= in the address",
     '        record.args = tuple(_PASSWORD_IN_QUERY.sub(r"\\1[hidden]", a)\n',
     "        record.args = tuple(a\n"),
    ("a ?Password= in capitals is kept",
     '_PASSWORD_IN_QUERY = re.compile(r"([?&]password=)[^&\\s\\"]*", re.IGNORECASE)\n',
     '_PASSWORD_IN_QUERY = re.compile(r"([?&]password=)[^&\\s\\"]*")\n'),
    ("the query string, and a ?password= in it, is logged",
     '    return f"request for {path}"',
     """    return f"request for {path}?{(scope.get('query_string') or b'').decode()}\""""),
]

RESUMETURN_MUTATIONS = [
    ("opening a session finishes its cut-off turn again -- the 2026-09-29 report",
     '        finish = recovering or bool(\n'
     '            getattr(self.config, "resume_interrupted_turn", False))',
     "        finish = True"),

    ("a recovery leaves its own turn waiting, abandoning work the user watched run",
     '        finish = recovering or bool(\n'
     '            getattr(self.config, "resume_interrupted_turn", False))',
     '        finish = bool(\n'
     '            getattr(self.config, "resume_interrupted_turn", False))'),

    ("--resume-interrupted-turn is ignored",
     '        finish = recovering or bool(\n'
     '            getattr(self.config, "resume_interrupted_turn", False))',
     "        finish = recovering"),

    ("a config without the field finishes it",
     '            getattr(self.config, "resume_interrupted_turn", False))',
     '            getattr(self.config, "resume_interrupted_turn", True))'),

    ("off is left out, so an inherited 1 turns it back on",
     '        kwargs["env"]["CLAUDE_CODE_RESUME_INTERRUPTED_TURN"] = "1" if finish else "0"',
     '        if finish:\n'
     '            kwargs["env"]["CLAUDE_CODE_RESUME_INTERRUPTED_TURN"] = "1"'),

    ("the env var name is misspelled, so the CLI ignores it",
     '        kwargs["env"]["CLAUDE_CODE_RESUME_INTERRUPTED_TURN"] = "1" if finish else "0"',
     '        kwargs["env"]["CLAUDE_CODE_RESUME_INTERRUPTED"] = "1" if finish else "0"'),

    ("setting it clobbers the rest of the subprocess environment",
     '        kwargs["env"]["CLAUDE_CODE_RESUME_INTERRUPTED_TURN"] = "1" if finish else "0"',
     '        kwargs["env"] = {"CLAUDE_CODE_RESUME_INTERRUPTED_TURN": "1" if finish else "0"}'),

    ("reconnect is never a recovery, so a CLI that died mid-turn abandons it",
     "        await self.connect(resume_id=sid, recovering=recovering)",
     "        await self.connect(resume_id=sid)"),

    ("a death mid-turn is not remembered, so the turn is abandoned",
     "        self._turn_cut_short = self.turn_active.is_set() or bool(self.state.busy)",
     "        self._turn_cut_short = False"),

    ("every reconnect is a recovery, so a /model switch finishes a turn left "
     "waiting when the session was opened",
     "        recovering = (self._turn_cut_short or self._rerun_refused_turn\n"
     "                      or self.turn_active.is_set() or bool(self.state.busy))",
     "        recovering = True"),

    ("reconnecting a stuck turn abandons it",
     "        recovering = (self._turn_cut_short or self._rerun_refused_turn\n"
     "                      or self.turn_active.is_set() or bool(self.state.busy))",
     "        recovering = (self._turn_cut_short or self._rerun_refused_turn)"),

    ("a death is remembered forever, so every later reconnect finishes turns",
     "        self._turn_cut_short = False\n        self._last_reconnect_recovered = recovering\n",
     "        self._last_reconnect_recovered = recovering\n"),

    ("the ghost-turn notice is armed on every resume, calling a peer's message "
     "a recovered turn",
     "        self._unprompted_resume_pending = (bool(kwargs.get(\"resume\")) and finish\n",
     "        self._unprompted_resume_pending = (bool(kwargs.get(\"resume\"))\n"),

    ("the connect is never told whether it finishes one",
     "        self._finishing_cut_off_turn = finish\n",
     ""),
]

BACKFILL_MUTATIONS = [
    ("older history is appended below instead of prepended (the original bug)",
     "    real.insertBefore(scratch.firstChild ? _drain(scratch) : document.createDocumentFragment(),\n"
     "                      real.firstChild);",
     "    real.appendChild(scratch.firstChild ? _drain(scratch) : document.createDocumentFragment());"),

    ("the backfilled nodes are never moved out of the scratch container",
     "    real.insertBefore(scratch.firstChild ? _drain(scratch) : document.createDocumentFragment(),\n"
     "                      real.firstChild);",
     ""),

    ("the viewport is not re-anchored, so the reader is thrown backwards",
     "      real.scrollTop += (real.scrollHeight - before);",
     ""),

    ("the top separator is written before the top has arrived",
     "    if (!_moreAbove) {",
     "    if (true) {"),

    ("the separator is never written at all",
     "    if (!_moreAbove) {",
     "    if (false) {"),

    # Two mutations deliberately absent here, both equivalent -- kept as a note
    # so nobody "fixes the coverage gap" by adding them back:
    #
    #  * routing history_prepend through _pendingMessages instead of straight
    #    to _prependHistory changes *when* it renders, not *what*: the queued
    #    copy is dispatched to the same function afterwards and still inserts
    #    above.  The dispatcher case is kept for directness, not correctness.
    #  * raising _replayInProgress inside _prependHistory was deleted outright.
    #    The function is synchronous, so nothing can interleave with it, and no
    #    test could distinguish the flag from its absence -- reassuring, inert,
    #    and its comment claimed a protection it could not provide.

    ("elMessages is left pointing at the scratch container",
     "      elMessages = real;\n",
     ""),

    ("a /history drops what the tab held during its read",
     "    if (!keepHeld) _pendingMessages = [];",
     "    _pendingMessages = [];"),

    ("a /history is drawn below the view it should replace",
     "        if (msg.replace) clear(true);\n",
     ""),
]

HISTREAD_MUTATIONS = [
    ("the tail read is uncapped again, so it reads half the file",
     "    seek_bytes = min(max_records * avg_line_bytes * 4, file_size, MAX_TAIL_BYTES)",
     "    seek_bytes = min(max_records * avg_line_bytes * 4, file_size)"),

    ("the cap is so large it may as well not exist",
     "MAX_TAIL_BYTES = 32 * 1024 * 1024",
     "MAX_TAIL_BYTES = 32 * 1024 * 1024 * 1024"),

    ("the cap is so tight no history survives",
     "MAX_TAIL_BYTES = 32 * 1024 * 1024",
     "MAX_TAIL_BYTES = 4096"),
]

STALE_MUTATIONS = [
    ("a hub can no longer tell it is running old code (the original gap)",
     "        if m > base:\n            changed.append(path.name)",
     "        if False:\n            changed.append(path.name)"),

    ("every loaded module is called stale, so the notice is permanent noise",
     "        if m > base:",
     "        if True:"),

    ("an older file counts as a change too",
     "        if m > base:",
     "        if m != base:"),

    ("the baseline is overwritten each check, so nothing is ever stale",
     "        base = _source_baseline.setdefault(key, m)",
     "        _source_baseline[key] = m\n        base = m"),

    ("a module imported after the snapshot is flagged rather than baselined",
     "        base = _source_baseline.setdefault(key, m)",
     "        base = _source_baseline.get(key, 0.0)"),

    ("third-party and stdlib files count, so a pip install cries wolf",
     "                p.relative_to(root)\n"
     "            except ValueError:\n"
     "                p = None",
     "                pass\n"
     "            except ValueError:\n"
     "                p = None"),

    ("a module the share once failed to resolve is never tracked again",
     "                continue        # the share may answer next time: not memoized",
     "                p = None"),

    ("non-Python files count, so a CSS edit demands a server restart",
     '        if not f or not f.endswith(".py"):',
     "        if not f:"),

    ("the file list is uncapped, so a checkout floods the banner",
     '        "files": sorted(changed)[:12],',
     '        "files": sorted(changed),'),

    ("the notice cannot say how old the running code is",
     '        "started_at": _started_at,',
     '        "started_at": None,'),

    ("the check is uncached, so it stats on every lobby tick",
     "    if _stale_cache is not None and now - _stale_cache[0] < _STALE_CACHE_TTL:\n"
     "        return _stale_cache[1]",
     ""),

    ("a scan slower than the TTL is stale as it is stored, so every tick scans",
     "    _stale_cache = (time.monotonic(), info)",
     "    _stale_cache = (now, info)"),

    ("the cache never expires, so a change is never noticed",
     "    if _stale_cache is not None and now - _stale_cache[0] < _STALE_CACHE_TTL:",
     "    if _stale_cache is not None:"),

    ("a deleted source file takes the whole check down",
     "        try:\n            m = path.stat().st_mtime\n        except OSError:\n            continue",
     "        m = path.stat().st_mtime"),

    ("the session list no longer carries it, so the lobby cannot show it",
     '        "recent": recent,\n        "stale": stale,',
     '        "recent": recent,'),

    ("the fast landing payload drops it, so it appears only after the disk scan",
     '            "recent_pending": True,\n            "stale": stale,',
     '            "recent_pending": True,'),

    ("the snapshot is never taken, so the first check baselines whatever it "
     "finds and nothing is ever stale",
     '        log.info("source snapshot: %d loaded project modules",\n'
     "                 await asyncio.to_thread(snapshot_sources))",
     ""),
]

# The status ticker sends a session's tabs its snapshot only when it changed,
# and once a heartbeat whatever, by the hub's monotonic clock.
# tests/test_status_ticker.py; design.md §7, "An idle tab must cost nothing".
STATUS_TICKER_MUTATIONS = [
    ("an unchanged snapshot goes out every tick, waking every idle tab",
     "    if sig != rt.last_status_sig or (now - rt.last_status_sent) >= _STATUS_HEARTBEAT_SECONDS:\n",
     "    if True:\n"),

    ("no heartbeat, so a quiet stream reads as a wedged ticker",
     "    if sig != rt.last_status_sig or (now - rt.last_status_sent) >= _STATUS_HEARTBEAT_SECONDS:\n",
     "    if sig != rt.last_status_sig:\n"),

    ("the snapshot sent is not remembered, so every tick sends it again",
     "        rt.last_status_sig = sig\n",
     ""),

    ("the heartbeat's time is not stamped, so every tick after the first sends",
     "        rt.last_status_sent = now\n",
     ""),

    ("the heartbeat is timed by the wall clock",
     "        return False\n\n    now = time.monotonic()\n",
     "        return False\n\n    now = time.time()\n"),

    ("a session no tab views is ticked all the same",
     "    if st is None or cfg is None or not rt.clients:\n        return False\n",
     "    if st is None or cfg is None:\n        return False\n"),

    ("a bell rung where it could not be sent is never sent",
     "    if st.pending_bell:\n        event = st.pending_bell\n",
     "    if False:\n        event = st.pending_bell\n"),
]

STALETAB_MUTATIONS = [
    ("a tab still carrying a session's name focuses itself and does nothing "
     "(the original report)",
     "    if (w === window) { _navigate(url); return; }\n",
     ""),

    ("every target is treated as self, so no other tab is ever focused",
     "    if (w === window) { _navigate(url); return; }",
     "    { _navigate(url); return; }"),

    ("a notice leaves the tab wearing the name of a session it is not showing",
     "    if (!_hasSession) _setLanding(true);\n"
     "    // A notice forces the lobby in front, so whatever this tab was showing, it\n"
     "    // is not showing it now.  Give up the per-session window name: keeping it\n"
     "    // makes this tab the target of every *other* tab's \"focus the tab with\n"
     "    // this session\", which would hand them a lobby instead.\n"
     "    try { window.name = 'orch2-lobby'; } catch (e) {}",
     "    if (!_hasSession) _setLanding(true);"),

    ("an attached tab no longer claims its session name, so nothing can focus it",
     "        if (meta.session_id) window.name = 'orch2-sess-' + meta.session_id;",
     "        if (false) window.name = 'orch2-sess-' + meta.session_id;"),
]

NEWTAB_MUTATIONS = [
    ("the session title goes back to a span, so there is no way to open a "
     "second tab (the original report)",
     '        <a class="lobby-card-title" title="${_esc(title)}"',
     '        <span class="lobby-card-title" title="${_esc(title)}"'),

    ("the link has no href, which is the same as not being a link",
     "           href=\"${_esc(m.rid ? '/?rid=' + encodeURIComponent(m.rid)",
     "           data-href=\"${_esc(m.rid ? '/?rid=' + encodeURIComponent(m.rid)"),

    ("a foreign session is linked by a rid it does not have",
     "           href=\"${_esc(m.rid ? '/?rid=' + encodeURIComponent(m.rid)\n"
     "                              : _sessionHref(m.session_id || '', m.cwd || '',\n"
     "                                             m.account || ''))}\"",
     "           href=\"${_esc('/?rid=' + encodeURIComponent(m.rid || ''))}\""),

    ("the link drops the cwd and account, so opening it resolves against the "
     "wrong account",
     "    if (cwd) url += '&cwd=' + encodeURIComponent(cwd);\n"
     "    if (account) url += '&account=' + encodeURIComponent(account);\n"
     "    return _withLink(url);",
     "    return _withLink(url);"),

    ("a plain click follows the link as well as switching in place, so the "
     "tab navigates out from under the switch",
     "        if (_plainClick(e)) e.preventDefault(); else return;\n"
     "        const rid = card.getAttribute('data-rid');",
     "        const rid = card.getAttribute('data-rid');"),

    ("a modified click is swallowed too, so no new tab ever opens",
     "  function _plainClick(e) {\n"
     "    return !(e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button === 1);",
     "  function _plainClick(e) {\n    return true;"),

    ("every click is treated as modified, so a plain tap navigates instead of "
     "switching in place",
     "  function _plainClick(e) {\n"
     "    return !(e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button === 1);",
     "  function _plainClick(e) {\n    return false;"),

    ("ctrl-click is no longer recognised (the Windows/Linux gesture)",
     "    return !(e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button === 1);",
     "    return !(e.metaKey || e.shiftKey || e.altKey || e.button === 1);"),

    ("cmd-click is no longer recognised (the macOS gesture)",
     "    return !(e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button === 1);",
     "    return !(e.ctrlKey || e.shiftKey || e.altKey || e.button === 1);"),

    ("middle-click is no longer recognised",
     "    return !(e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button === 1);",
     "    return !(e.ctrlKey || e.metaKey || e.shiftKey || e.altKey);"),

    ("the recent list stops swallowing plain clicks",
     "        if (_plainClick(e)) e.preventDefault(); else return;\n"
     "        const sid = item.getAttribute('data-sid');",
     "        const sid = item.getAttribute('data-sid');"),

    ("the title loses the tooltip it needs when elided",
     '        <a class="lobby-card-title" title="${_esc(title)}"',
     '        <a class="lobby-card-title"'),
]

LOBBYCARD_MUTATIONS = [
    ("the closing badge counts down in another shape than the status bar",
     "    return Util.formatDuration(secs);\n",
     "    return secs + 's';\n"),

    ("two nulls compare equal again, so a foreign card claims to be current "
     "(the original bug)",
     "    const isCurrent = !!m.rid && m.rid === _currentRid && !m.foreign;",
     "    const isCurrent = m.rid === _currentRid;"),

    ("a foreign card can be current as long as this tab has no session",
     "    const isCurrent = !!m.rid && m.rid === _currentRid && !m.foreign;",
     "    const isCurrent = !!m.rid && m.rid === _currentRid;"),

    ("nothing is ever current, so the badge is dead weight",
     "    const isCurrent = !!m.rid && m.rid === _currentRid && !m.foreign;",
     "    const isCurrent = false;"),

    ("the current highlight and the current badge disagree",
     "    if (isCurrent) card.classList.add('current');",
     "    if (m.rid === _currentRid) card.classList.add('current');"),

    ("the foreign tag is back in the title row, squeezing the title",
     '        ${isCurrent ? \'<span class="lobby-current-tag">current</span>\' : \'\'}\n',
     '        ${isCurrent ? \'<span class="lobby-current-tag">current</span>\' : \'\'}\n'
     "        ${foreignTag}\n"),

    ("the foreign marker is dropped entirely",
     "      ${foreignTag ? `<div class=\"lobby-card-tags\">${foreignTag}</div>` : ''}\n",
     ""),

    ("the pill goes back into the separator run, where it wrapped the line",
     "    const metaParts = [];\n",
     "    const metaParts = [];\n"
     "    if (foreignTag) metaParts.push(foreignTag);\n"),

    ("an empty tag row is emitted for every card, costing vertical margin",
     "      ${foreignTag ? `<div class=\"lobby-card-tags\">${foreignTag}</div>` : ''}\n",
     "      <div class=\"lobby-card-tags\">${foreignTag}</div>\n"),

    ("the title is truncated in the markup rather than by CSS",
     "                                             m.account || ''))}\"\n"
     "           >${_esc(title)}</a>",
     "                                             m.account || ''))}\"\n"
     "           >${_esc(title.length > 6 ? title.slice(0, 6) + '\\u2026' "
     ": title)}</a>"),

    ("an elided title has no tooltip to fall back on",
     '        <a class="lobby-card-title" title="${_esc(title)}"',
     '        <a class="lobby-card-title"'),

    ("a foreign card reports a viewer count it cannot know",
     "    if (viewers !== null) metaParts.push(`<span>${_esc(viewerLabel)}</span>`);",
     "    metaParts.push(`<span>${_esc(viewerLabel)}</span>`);"),

    ("no card reports its viewers",
     "    if (viewers !== null) metaParts.push(`<span>${_esc(viewerLabel)}</span>`);",
     ""),

    ("a known zero viewer count is mistaken for an unknown one",
     "    const viewers = typeof m.viewers === 'number' ? m.viewers : null;",
     "    const viewers = m.viewers || null;"),

    ("unknown is rendered as the idle dot again (the original bug)",
     "    const dotCls = !known ? 'unknown'\n",
     "    const dotCls = !known ? 'idle'\n"),

    ("unknown is rendered as the busy dot, crying wolf instead",
     "    const dotCls = !known ? 'unknown'\n",
     "    const dotCls = !known ? 'busy'\n"),

    ("a null busy counts as known, so nothing is ever unknown",
     "    const known = m.busy === true || m.busy === false;",
     "    const known = true;"),

    ("every card is unknown, so a state we do know is hedged",
     "    const known = m.busy === true || m.busy === false;",
     "    const known = false;"),

    ("the dot tooltip goes back to the two-state text",
     "        <span class=\"lobby-dot ${dotCls}\"${dotStyle} title=\"${_esc(dotTitle)}\"></span>",
     "        <span class=\"lobby-dot ${dotCls}\"${dotStyle} title=\"${m.busy ? 'working' : 'idle'}\"></span>"),

    ("the two kinds of not-knowing are described identically",
     "      : (m.port\n",
     "      : (false\n"),

    ("an empty rid is emitted anyway, leaving a dangling separator",
     "    if (m.rid) metaParts.push(`<span class=\"lobby-card-rid\">${_esc(m.rid)}</span>`);",
     "    metaParts.push(`<span class=\"lobby-card-rid\">${_esc(m.rid || '')}</span>`);"),

    ("the account is dropped from the meta line",
     "    if (acct) metaParts.push(`<span class=\"lobby-card-acct\">${_esc(acct)}</span>`);",
     ""),

    ("the meta parts run together with no separators at all",
     "        ${metaParts.join('<span class=\"lobby-card-sep\">·</span>')}",
     "        ${metaParts.join('')}"),

    ("a stale hub says nothing, as before",
     "    _renderStale(msg.stale);\n",
     ""),

    ("the notice is rendered but never cleared, so it outlives the restart",
     "    if (!n) {\n      if (el) el.remove();\n      return;\n    }",
     "    if (!n) {\n      return;\n    }"),

    ("a missing staleness field invents a warning",
     "    const n = (stale && stale.count) || 0;",
     "    const n = stale ? stale.count : 1;"),

    ("a fresh banner is appended on every tick",
     "    let el = document.getElementById('lobby-stale');",
     "    let el = null;"),

    ("the notice does not say which files changed",
     "      (files ? '<span class=\"lobby-stale-files\">' + _esc(files) + '</span>' : '');",
     "      '';"),

    ("the notice does not say how long the hub has been up",
     "    const age = stale.started_at ? _fmtAgo(stale.started_at) : '';",
     "    const age = '';"),

    ("a foreign card offers a close button it cannot honour",
     "        ${m.foreign ? '' : `<button class=\"lobby-card-close\" type=\"button\"",
     "        ${false ? '' : `<button class=\"lobby-card-close\" type=\"button\""),
]

MOVEUI_MUTATIONS = [
    ("the directory is never sent, so /move can only change account "
     "(the original gap)",
     "      new_name: name,\n      cwd: cwd,",
     "      new_name: name,"),

    ("the directory field is rendered but never read",
     "    const go = () => _submit(input.value, cwdInput.value, del.checked);",
     "    const go = () => _submit(input.value, undefined, del.checked);"),

    ("the name and the directory are swapped",
     "    const go = () => _submit(input.value, cwdInput.value, del.checked);",
     "    const go = () => _submit(cwdInput.value, input.value, del.checked);"),

    ("the directory starts blank instead of where the session is",
     "    cwdInput.value = _prefillCwd || _currentCwd || '';",
     "    cwdInput.value = _prefillCwd || '';"),

    ("a /move <path> argument is dropped",
     "    _prefillCwd = (prefillCwd || '').trim();",
     "    _prefillCwd = '';"),

    ("Back wipes the cached directory list",
     "    if (Array.isArray(msg.dirs)) _dirs = msg.dirs;",
     "    _dirs = msg.dirs || [];"),

    ("Back forgets where the session currently is",
     "    if (msg.current_cwd != null) _currentCwd = msg.current_cwd;",
     "    _currentCwd = msg.current_cwd || '';"),

    ("the current directory is offered as a destination",
     "    const suggestions = _dirs.filter((d) => !_samePath(d.path, _currentCwd));",
     "    const suggestions = _dirs;"),

    ("the suggestion filter compares paths as raw strings",
     "  function _samePath(a, b) {\n"
     "    const norm = (s) => String(s || '').replace(/\\\\/g, '/')\n"
     "      .replace(/\\/+$/, '').toLowerCase();\n"
     "    return norm(a) === norm(b);",
     "  function _samePath(a, b) {\n    return a === b;"),

    ("a suggestion's tooltip is elided too, so two projects can look alike",
     "html += '<button class=\"move-dir\" data-idx=\"' + i + '\" title=\"' +\n"
     "          _esc(d.path) + '\">' + _esc(_shortPath(d.path)) + '</button>';",
     "html += '<button class=\"move-dir\" data-idx=\"' + i + '\" title=\"' +\n"
     "          _esc(_shortPath(d.path)) + '\">' + _esc(_shortPath(d.path)) + '</button>';"),

    ("a suggestion fills the name field instead of the directory",
     "        cwdInput.value = suggestions[idx].path;",
     "        input.value = suggestions[idx].path;"),

    ("an empty name is accepted",
     "    if (!name) {",
     "    if (false) {"),

    ("Enter only submits from the name field",
     "    [input, cwdInput].forEach((el) => {",
     "    [input].forEach((el) => {"),
]

MOVECOPY_MUTATIONS = [
    ("a move leaves the records naming the old directory (the original gap)",
     '                    if new_cwd is not None and "cwd" in rec:\n'
     '                        rec["cwd"] = new_cwd',
     "                    pass"),

    ("only the first cwd record is moved -- enough to fool sniff_session_cwd, "
     "so a /cwd session ends up split across two directories",
     '                    if new_cwd is not None and "cwd" in rec:\n'
     '                        rec["cwd"] = new_cwd',
     '                    if new_cwd is not None and "cwd" in rec:\n'
     '                        rec["cwd"] = new_cwd\n'
     "                        new_cwd = None"),

    ("every record is given a cwd, including ones that never had one",
     '                    if new_cwd is not None and "cwd" in rec:',
     "                    if new_cwd is not None:"),

    ("the move is done as a blind text replacement, which falsifies the "
     "transcript along with the metadata",
     "            for line in fin:\n"
     "                stripped = line.strip()",
     "            for line in fin:\n"
     '                _old_cwd = _read_session_meta(src_jsonl).get("cwd") if new_cwd else None\n'
     "                if _old_cwd:\n"
     "                    line = line.replace(json.dumps(_old_cwd)[1:-1],\n"
     "                                        json.dumps(new_cwd)[1:-1])\n"
     "                stripped = line.strip()"),

    ("a rewritten copy is written with the platform's line ends, CRLF on "
     "Windows",
     '                tmp.open("w", encoding="utf-8", newline="") as fout:\n',
     '                tmp.open("w", encoding="utf-8") as fout:\n'),

    ("the branch is carried into a tree it has nothing to do with",
     '                    if new_branch is not None and "gitBranch" in rec:\n'
     '                        rec["gitBranch"] = new_branch',
     "                    pass"),

    ('an empty branch is treated as "leave it alone"',
     "                    if new_branch is not None",
     "                    if new_branch"),

    ("the plain-copy shortcut is keyed on the id again, so a same-id move "
     "skips every rewrite",
     "    if not rewrite_id and new_cwd is None and new_branch is None and fix is None:",
     "    if not rewrite_id:"),

    ("nothing is ever plain-copied, so an untouched copy is re-serialised",
     "    if not rewrite_id and new_cwd is None and new_branch is None and fix is None:",
     "    if False:"),
]

MOVESERVER_MUTATIONS = [
    ("a copied session is never told it moved (checklist item 2)",
     "            session_note=note, agent_name=",
     "            session_note=None, agent_name="),

    ("the note fires even when nothing moved, so it becomes noise",
     "    note = None\n    if dir_changed or",
     "    note = None\n    if True or"),

    ("an account-only move is treated as no move at all",
     "    note = None\n    if dir_changed or account_changed:",
     "    note = None\n    if dir_changed:"),

    ("the note omits where the session came from",
     '            parts.append(f"from {cwd} to {dest_cwd}")',
     '            parts.append(f"to {dest_cwd}")'),

    ("the note drops the part that matters -- that the old paths still work",
     '            "location, which still exists — re-check any path you carry "\n'
     '            "forward from before this line. The original session was stopped "',
     '            "location. The original session was stopped "'),

    ("the copy is filed under the old slug, where --resume will never look",
     "    slug = _sanitize_cwd(dest_cwd) if dir_changed else src_dir.name",
     "    slug = src_dir.name"),

    ("staying put recomputes the slug, relocating sessions found by the "
     "cwd-sniffing fallback",
     "    slug = _sanitize_cwd(dest_cwd) if dir_changed else src_dir.name",
     "    slug = _sanitize_cwd(dest_cwd)"),

    ("the runtime starts in the old directory",
     "            cwd=dest_cwd, resume=new_id, config_dir=target_cfg,",
     "            cwd=cwd, resume=new_id, config_dir=target_cfg,"),

    ("a destination that does not exist is accepted",
     "        if not await asyncio.to_thread(resolved.is_dir):",
     "        if False:"),

    ("a file counts as a directory",
     "        if not await asyncio.to_thread(resolved.is_dir):",
     "        if not await asyncio.to_thread(resolved.exists):"),

    ("the records are rewritten even when nothing moved",
     "                              new_cwd=dest_cwd if dir_changed else None,",
     "                              new_cwd=dest_cwd,"),

    ("the same directory spelled differently counts as a move",
     "    dir_changed = normalize_path_for_compare(dest_cwd) \\\n"
     "        != normalize_path_for_compare(cwd)",
     "    dir_changed = dest_cwd != cwd"),

    ("a blank directory is read as a request to move to the filesystem root",
     "    dest_cwd = cwd\n    if want_cwd:",
     "    dest_cwd = cwd\n    if True:"),

    ("the name is no longer required",
     "    if not new_name:",
     "    if False:"),

    ("directories that no longer exist are still offered",
     '    alive = [d for d in out if os.path.isdir(d["path"])]\n'
     "    return alive[:limit]",
     "    return out[:limit]"),

    ("the directory list is oldest first",
     '    out = sorted(best.values(), key=lambda d: d["mtime"], reverse=True)',
     '    out = sorted(best.values(), key=lambda d: d["mtime"])'),

    ("a directory seen under two accounts keeps whichever was scanned last",
     '            if prev is None or mtime > prev["mtime"]:',
     "            if True:"),

    ("one unreadable account aborts the whole scan",
     "        except Exception:\n"
     '            log.warning("switch: failed to scan projects in %s", cdir, exc_info=True)\n'
     "            continue",
     "        except Exception:\n"
     '            log.warning("switch: failed to scan projects in %s", cdir, exc_info=True)\n'
     "            raise"),

    ("the overlay is not sent the directories it is meant to offer",
     '            "dirs": dirs,\n',
     ""),

    ("the overlay is not told where the session currently is",
     '            "current_cwd": cur_cwd,\n',
     ""),
]

LOOP_MUTATIONS = [
    ("a session opened with its loop paused says nothing of it",
     "            try:\n"
     "                await self._wakeup_on_open(resume_sid)\n",
     "            try:\n"
     "                pass\n"),

    ("a reconnect, or the hub, says the paused loop again",
     "        if self._paused_loop is not None \\\n"
     "                and self._paused_loop.get(\"due_at\") == rec.get(\"due_at\"):\n",
     "        if False:\n"),

    ("a notice said before the connect is lost for a later tab",
     "                self.state.open_notices.append(\n"
     "                    {\"subtype\": \"warning\", \"data\": {\"message\": text}})\n"
     "            return\n",
     "                pass\n"
     "            return\n"),

    ("an unmarked record is called paused",
     "        if not rec.get(\"paused\") or not getattr(self.config, \"wakeup_enabled\", True):\n",
     "        if not getattr(self.config, \"wakeup_enabled\", True):\n"),

    ("a loop of the bridge's own, on its way, is called paused",
     "        if self._wakeup_fire_at is not None or self._wakeup_kept_under is not None:\n"
     "            return\n"
     "        if self._paused_loop is not None \\\n",
     "        if self._paused_loop is not None \\\n"),

    ("a session without wakeups is told to start its paused loop",
     "        if not rec.get(\"paused\") or not getattr(self.config, \"wakeup_enabled\", True):\n",
     "        if not rec.get(\"paused\"):\n"),

    ("/loop on starts a paused loop with the autonomous loop's prompt, not "
     "its own",
     "        self._arm_wakeup(delay, prompt or paused or WAKEUP_RESOLVED_PROMPT)\n",
     "        self._arm_wakeup(delay, prompt or WAKEUP_RESOLVED_PROMPT)\n"),

    ("/loop off leaves a paused loop for the next /loop on",
     "        self._loop_stopped = True\n"
     "        self._forget_paused_loop()\n"
     "        log.info(\"wakeup loop stopped by /loop off%s\",",
     "        self._loop_stopped = True\n"
     "        log.info(\"wakeup loop stopped by /loop off%s\","),

    ("nor does the model's own stop",
     "            self._loop_stopped = True\n"
     "            self._forget_paused_loop()\n"
     "            return\n",
     "            self._loop_stopped = True\n"
     "            return\n"),

    ("a loop armed again still reads as paused",
     "            self._paused_loop = None     # the loop goes on, as armed\n",
     ""),

    ("a session the CLI starts keeps the last one's paused loop for /loop on",
     "        # Nor is a loop the last one had paused this one's to start again.\n"
     "        self._paused_loop = self._paused_notice = None\n",
     ""),

    ("a /clear leaves the wiped conversation's paused loop on disk",
     "        # and a loop the hub's start left paused with it.\n"
     "        self._cancel_wakeup()\n"
     "        self._forget_paused_loop()\n",
     "        # and a loop the hub's start left paused with it.\n"
     "        self._cancel_wakeup()\n"),

    ("a turn's start erases the paused loop's record, which it did not arm",
     "            if armed:\n                clear_wakeup(self.config.cwd, self.state.session_id)\n",
     "            clear_wakeup(self.config.cwd, self.state.session_id)\n"),

    ("a session its user closes keeps its paused loop",
     "                if not (hub_exiting or idle_teardown):\n"
     "                    # Its user closing it ends a paused loop too; a teardown\n",
     "                if False:\n"
     "                    # Its user closing it ends a paused loop too; a teardown\n"),

    ("an idle teardown ends a paused loop",
     "                if not (hub_exiting or idle_teardown):\n"
     "                    # Its user closing it ends a paused loop too; a teardown\n",
     "                if not hub_exiting:\n"
     "                    # Its user closing it ends a paused loop too; a teardown\n"),

    ("the status bar can no longer see an armed wakeup",
     "        self.state.wakeup_at = time.time() + delay",
     "        self.state.wakeup_at = None"),

    ("the deadline is published on the monotonic clock, which means nothing "
     "to a browser",
     "        self.state.wakeup_at = time.time() + delay",
     "        self.state.wakeup_at = time.monotonic() + delay"),

    ("a cancelled wakeup leaves its countdown running",
     "        self._wakeup_fire_at = None\n"
     "        self.state.wakeup_at = None\n"
     "        self.state.wakeup_defers = 0\n"
     "        if forget:\n",
     "        self._wakeup_fire_at = None\n"
     "        if forget:\n"),

    ("a fired wakeup leaves its countdown running",
     '        self.state.wakeup_at = None\n'
     '        self.state.wakeup_defers = 0\n'
     '        log.info("wakeup fired: queueing scheduled prompt %r", prompt[:80])',
     '        log.info("wakeup fired: queueing scheduled prompt %r", prompt[:80])'),

    ("a dropped wakeup leaves a countdown to a prompt that is never coming",
     "                self._wakeup_defers = 0\n"
     "                self.state.wakeup_at = None\n"
     "                self.state.wakeup_defers = 0\n"
     "                clear_wakeup(self.config.cwd, self.state.session_id)\n",
     "                self._wakeup_defers = 0\n"
     "                clear_wakeup(self.config.cwd, self.state.session_id)\n"),

    ("the deferral count is not published, so 'armed' implies it will fire",
     "        self.state.wakeup_defers = self._wakeup_defers",
     "        self.state.wakeup_defers = 0"),

    ("ScheduleWakeup(stop=true) is ignored again (the original bug)",
     '        if bool(inp.get("stop")):',
     "        if False:"),

    ("stop arms a fresh wakeup instead of cancelling",
     "            self._cancel_wakeup()\n"
     '            log.info("wakeup loop stopped by ScheduleWakeup(stop=true)%s",',
     "            self._arm_wakeup(WAKEUP_DEFAULT_DELAY, WAKEUP_RESOLVED_PROMPT)\n"
     '            log.info("wakeup loop stopped by ScheduleWakeup(stop=true)%s",'),

    ("any stop value counts, so stop:false ends the loop too",
     '        if bool(inp.get("stop")):',
     '        if "stop" in inp:'),

    ("the mid-turn deferral is unbounded again",
     "            if self._wakeup_defers > WAKEUP_MAX_DEFERS:",
     "            if False:"),

    ("a deferral resets its own counter, so the bound is unreachable",
     "            self._arm_wakeup(WAKEUP_MIN_DELAY, prompt, _keep_defers=True)",
     "            self._arm_wakeup(WAKEUP_MIN_DELAY, prompt)"),

    ("the bound is so tight the first wakeup landing mid-turn is simply lost",
     "            if self._wakeup_defers > WAKEUP_MAX_DEFERS:",
     "            if self._wakeup_defers > 0:"),

    ("the bound is off by one",
     "            if self._wakeup_defers > WAKEUP_MAX_DEFERS:",
     "            if self._wakeup_defers >= WAKEUP_MAX_DEFERS:"),

    ("/loop off does not actually cancel",
     "        was = self._wakeup_fire_at is not None\n"
     "        self._cancel_wakeup()",
     "        was = self._wakeup_fire_at is not None"),

    ("/loop off is not remembered, so the UI cannot tell stopped from never-armed",
     "        self._loop_stopped = True\n"
     "        self._forget_paused_loop()\n"
     '        log.info("wakeup loop stopped by /loop off%s",',
     "        self._forget_paused_loop()\n"
     '        log.info("wakeup loop stopped by /loop off%s",'),

    ("start_loop does not clamp, so a 1-second loop is accepted",
     "        delay = max(WAKEUP_MIN_DELAY, min(WAKEUP_MAX_DELAY, float(delay)))",
     "        delay = float(delay)"),

    ("loop_status always reports armed",
     '            "armed": fire_at is not None,',
     '            "armed": True,'),
]

LOOP_SERVER_MUTATIONS = [
    ("/loop on arms a loop in a session with wakeups off",
     "    if not bridge.loop_status()[\"enabled\"]:\n",
     "    if False:\n"),

    ("/loop does not say the loop is paused",
     "            if st.get(\"paused\"):\n",
     "            if False:\n"),

    ("/loop off is only reported to the tab that typed it",
     "        was = bridge.stop_loop()\n"
     "        await bridge.broadcast({",
     "        was = bridge.stop_loop()\n"
     "        await send_to(ws, {"),

    ("0 is read as a duration, so /loop 0 arms a 60s loop instead of stopping",
     '    if arg in ("off", "stop", "cancel", "end", "0"):',
     '    if arg in ("off", "stop", "cancel", "end"):'),

    ("a typo falls through and arms a loop after reporting the usage",
     '                                   "usage: /loop [status|off|on|<seconds>]")}})\n'
     "            return\n",
     '                                   "usage: /loop [status|off|on|<seconds>]")}})\n'
     "            seconds = WAKEUP_DEFAULT_DELAY\n"),

    ("one tab asking for status interrupts every other tab",
     '        await send_to(ws, {"type": "system_msg", "subtype": "info",\n'
     '                           "data": {"message": _fmt(bridge.loop_status())}})',
     '        await bridge.broadcast({"type": "system_msg", "subtype": "info",\n'
     '                         "data": {"message": _fmt(bridge.loop_status())}})'),

    ("arming is only reported to the tab that typed it",
     "        d = bridge.start_loop(seconds)\n"
     '        await bridge.broadcast({"type": "system_msg", "subtype": "info",\n'
     '                         "data": {"message": f"Wakeup loop armed: fires in {d:.0f}s."}})',
     "        d = bridge.start_loop(seconds)\n"
     '        await send_to(ws, {"type": "system_msg", "subtype": "info",\n'
     '                           "data": {"message": f"Wakeup loop armed: fires in {d:.0f}s."}})'),

    ("a stopped loop reads the same as one that was never armed",
     '            return ("Wakeup loop: not armed"\n'
     '                    + (" (stopped)." if st["stopped"] else "."))',
     '            return "Wakeup loop: not armed."'),

    ("a session with the loop disabled is described as merely unarmed",
     '        if not st["enabled"]:',
     "        if False:"),

    ("clamping happens but is not disclosed",
     "    if abs(d - seconds) > 0.5:",
     "    if False:"),
]

QUEUEPANEL_MUTATIONS = [
    ("a delivered peer message never reaches the queue panel (the original "
     "report: it ran, but nothing showed)",
     "            state.queued_prompts.add_listener(self._schedule_queue_push)\n",
     ""),

    ("the coalescing latch is never set, so a batch of three costs three pushes",
     "        self._queue_push_pending = True\n",
     ""),

    ("the latch is never cleared, so the panel refreshes exactly once ever",
     "            finally:\n                self._queue_push_pending = False",
     "            finally:\n                pass"),

    ("the push is skipped when a previous one is still in flight, so the last "
     "state of a burst is the one nobody sees",
     "        if self._queue_push_pending:\n            return",
     "        return"),

    ("the panel is sent an empty queue regardless of what is in it",
     '                "queue": [{"index": i, "text": t}\n'
     "                          for i, t in enumerate(self.state.queued_prompts)],",
     '                "queue": [],'),
]

IDLE_MUTATIONS = [
    ("a sleeping phone starts the ordinary 5-minute clock again "
     "(the original report)",
     "    mobile = (rt.idle_mobile if departing is None\n"
     "              else departing in _mobile_ws or departing in _asleep_ws)",
     "    mobile = False"),

    ("every session gets the mobile grace, so nothing is ever reaped",
     "    mobile = (rt.idle_mobile if departing is None\n"
     "              else departing in _mobile_ws or departing in _asleep_ws)",
     "    mobile = True"),

    ("a deferral drops a mobile session onto the short desktop clock",
     "    mobile = (rt.idle_mobile if departing is None\n"
     "              else departing in _mobile_ws or departing in _asleep_ws)",
     "    mobile = departing is not None and (departing in _mobile_ws\n"
     "                                        or departing in _asleep_ws)"),

    ("the mobile grace is not remembered, so a deferral cannot preserve it",
     "    rt.idle_mobile = mobile\n",
     ""),

    ("a working session is torn down mid-turn again",
     "    if busy or bg or waiting or resuming or connecting:",
     "    if False:"),

    ("background tasks do not count as work in progress",
     "    if busy or bg or waiting or resuming or connecting:",
     "    if busy or waiting or resuming or connecting:"),

    ("nothing is ever torn down, because everything counts as busy",
     "    if busy or bg or waiting or resuming or connecting:",
     "    if True:"),

    ("a deferred teardown does not re-arm, so the session is never reaped",
     "        rt.idle_timer = None\n"
     "        _maybe_start_idle_timer(rt, departing=None)\n"
     "        return",
     "        return"),


    ("every client is treated as mobile by the sniffer",
     "    return bool(_MOBILE_UA_RE.search(ua))",
     "    return True"),

    ("no client is",
     "    return bool(_MOBILE_UA_RE.search(ua))",
     "    return False"),

    ("an unreadable User-Agent takes the connection down",
     "    try:\n"
     '        ua = ws.headers.get("user-agent") or ""\n'
     "    except Exception:\n"
     "        return False",
     '    ua = ws.headers.get("user-agent") or ""'),

    ("the socket is sniffed at teardown instead of recorded at accept, when "
     "a sleeping page may no longer answer",
     "    if _ws_looks_mobile(ws):\n        _mobile_ws.add(ws)",
     "    pass"),
]

# A halt nobody is left to lift must be recognisable as one: its age, whether
# its raiser still runs here, commands that work from any project, and a Lift
# in the lobby (design.md section 9a, "A halt nobody is left to lift").
HALTSERVER_MUTATIONS = [
    ("the full session list drops the halts",
     '        "stale": stale,\n        "halts": halts,\n        "link": _LINK_TOKEN,\n    }',
     '        "stale": stale,\n        "link": _LINK_TOKEN,\n    }'),

    ("the fast landing payload drops the halts",
     '            "stale": stale,\n            "halts": halts,',
     '            "stale": stale,'),

    ("the lobby is not told whether a raiser is running",
     '                "raiser_running": running(h),',
     '                "raiser_running": None,'),

    ("a failed raiser lookup takes the whole banner down",
     "                except Exception:\n"
     "                    log.debug(\"could not ask after halt %s's raiser\", h.id, exc_info=True)\n"
     "                    return None",
     "                except ImportError:\n                    return None"),

    ("the lobby is not given the age, so it words one by its own clock",
     '                "age": _ac.age_text(h.raised_at, now),\n',
     ""),

    ("an unreadable registry takes the session list down with it",
     '    except Exception:\n'
     '        log.debug("could not read the halts for the lobby", exc_info=True)\n'
     '        return None',
     '    except ImportError:\n        return None'),

    ("Lift lifts every halt, not the one beside it",
     "        n = await asyncio.to_thread(_ac.lift_halt, halt_id=hid)",
     "        n = await asyncio.to_thread(_ac.lift_halt)"),

    ("a bad id lifts every halt",
     '    except (TypeError, ValueError):\n'
     '        await _lobby_error(ws, f"Not a halt id: {raw_id!r}")\n'
     '        return',
     '    except (TypeError, ValueError):\n        hid = None'),

    ("the lobby's lift_halt is not handled, so it reaches the chat",
     '    if msg_type == "lift_halt":\n'
     '        await _lift_halt_from_lobby(ws, msg.get("id"))\n'
     '        return True\n',
     ""),

    ("the other lobbies are not shown the lift",
     "    await lobby_broadcast(payload)\n    if ws not in _lobby_targets():",
     "    if ws not in _lobby_targets():"),

    ("the tab that clicked is not shown the lift",
     "    if ws not in _lobby_targets():\n        await send_to(ws, payload)",
     ""),

    ("the session list is built twice, scanning the disk twice",
     "    await lobby_broadcast(payload)\n"
     "    if ws not in _lobby_targets():\n"
     "        await send_to(ws, payload)",
     "    await lobby_broadcast(payload)\n"
     "    if ws not in _lobby_targets():\n"
     "        await send_to(ws, await _session_list_payload())"),
]

# The bridge tells each conversation once: a key per conversation, carried
# where the conversation goes on under a new one, and nothing lost on the way.
HALTBRIDGE_MUTATIONS = [
    ("a message that fails takes the halt told before it down with it",
     "        except Exception:\n"
     '            log.warning("agent messages for %r could not all be taken", ident,\n'
     "                        exc_info=True)",
     "        except ImportError:\n            pass"),

    ("a conversation told before its first id is told again once it has one",
     "            carry_from = (self._unnamed_conversation if not old",
     "            carry_from = (None if not old"),

    ("a trimmed conversation is told again",
     "                self._take_session_id(new_sid, same_conversation=True)",
     "                self._take_session_id(new_sid)"),

    ("a new CLI's session counts as the old conversation, so it is never told",
     "                          else agent_comms.session_key(old) if same_conversation else None)",
     "                          else agent_comms.session_key(old))"),

    ("the carries are dropped, so every new key is told again",
     "        carries, self._halt_carries = self._halt_carries, []",
     "        carries, self._halt_carries = [], []"),

    ("a conversation cleared before its first id keeps its key",
     "        self._unnamed_conversation = None\n        self._conversation_epoch += 1\n",
     "        self._conversation_epoch += 1\n"),

    ("a halt queued for a conversation that ended is told to the next as well",
     "        for text in [p for p in self.state.queued_prompts\n"
     "                     if isinstance(p, str) and p.startswith(agent_comms.HALT_PROMPT_PREFIX)]:\n"
     "            self.state.queued_prompts.remove(text)",
     "        pass"),

    ("a CLI that started another session keeps the last one's queued halt",
     "        if old and old != sid and not same_conversation:\n            self._new_conversation()",
     "        if False:\n            self._new_conversation()"),

    ("a poll answered after a /clear queues the ended conversation's halt",
     "        if self._conversation_epoch != epoch:",
     "        if False:"),

    ("a carry waits out the poll interval, which a restart can fall in",
     "        if now - self._agent_poll_at < AGENT_POLL_INTERVAL and not self._halt_carries:",
     "        if now - self._agent_poll_at < AGENT_POLL_INTERVAL:"),

    ("the agent is told of the halt it raised",
     "                key, agent=ident, repo=self._agent_repo, conn=conn)",
     "                key, agent=None, repo=self._agent_repo, conn=conn)"),

    ("the halt server signs a halt raised after a new id unknown-agent until the heartbeat",
     '            self._agent_hb_at = float("-inf")',
     "            pass"),
]

# The halt tools beside the servers a --mcp-config gives.
MCPCONFIG_MUTATIONS = [
    ("a --mcp-config takes the halt tools away",
     "                servers.update(theirs)",
     "                kwargs[\"mcp_servers\"] = self.config.mcp_config"),

    ("the CLI's own shape, {\"mcpServers\": ...}, is read as a server named mcpServers",
     '    inner = data.get("mcpServers", data)',
     "    inner = data"),

    ("a relative file is looked for where the hub runs, not the session",
     "(path if path.is_absolute() else Path(cwd) / path)",
     "path"),

    ("a server of theirs named agent-halt is replaced by ours",
     '            servers.setdefault("agent-halt", halt_server_config())',
     '            servers["agent-halt"] = halt_server_config()'),

    ("a --mcp-config this cannot read is dropped",
     '                kwargs["mcp_servers"] = self.config.mcp_config',
     "                pass"),

    ("an unreadable --mcp-config is warned of at every connect",
     "                if self.config.mcp_config not in _UNREADABLE_MCP_CONFIGS:",
     "                if True:"),

    ("the halt server runs without -P, so a checkout's own agent_comms wins",
     "    command = agent_comms.server_command()",
     '    command = [sys.executable, "-m", "agent_comms.server"]'),
]

# What the hub's start leaves for the CLIs it runs, and what it refuses.
PREFLIGHT_MUTATIONS = [
    ("agent-comms is not checked for at the start",
     '    "agent_comms": "agent-comms",\n',
     ""),

    ("an agent-comms too old for this code is let through",
     "        if _older_than(have, floor):",
     "        if False:"),

    ("1.1 reads as older than 1.1.0",
     "    return have + (0,) * (width - len(have)) < floor + (0,) * (width - len(floor))",
     "    return have < floor"),

    ("a stale package is upgraded along with every other",
     "f'\"{_requirement_line(requirements, dist)}\"')",
     "f'-r {requirements}')"),

    ("the hub's sessions get the hook as well as the bridge",
     '    os.environ[agent_comms.TOLD_BY_ENV] = f"orchestrator2:{os.getpid()}"',
     "    pass"),

    ("the teller names no process, so a claude started in a session is never told",
     '    os.environ[agent_comms.TOLD_BY_ENV] = f"orchestrator2:{os.getpid()}"',
     '    os.environ[agent_comms.TOLD_BY_ENV] = "orchestrator2"'),

    ("one caller's name is lent to every session",
     "    os.environ.pop(NAME_ENV, None)\n",
     ""),

    ("the serving path leaves the environment as it found it",
     "        _require_dependencies(dialog=config.open_browser)\n    _prepare_agent_comms_env()\n",
     "        _require_dependencies(dialog=config.open_browser)\n"),

    ("a failed check reaches only the console, gone with a hidden or closed one",
     '    _stop_launch("\\n".join(lines), dialog=dialog, code=1)',
     '    print("\\n".join(lines), file=sys.stderr)\n    sys.exit(1)'),

    ("a failed check goes to stdout, which a --detach parent used to discard",
     '    _stop_launch("\\n".join(lines), dialog=dialog, code=1)',
     '    print("\\n".join(lines))\n    _report_launch_failure("\\n".join(lines))\n    sys.exit(1)'),

    ("a restart replacement checks only after waiting for the old hub's port",
     "    if config.take_over:\n        _require_dependencies(dialog=config.open_browser)\n\n",
     ""),

    ("the --detach child keeps writing into the parent's file for its lifetime",
     "    path = os.environ.pop(DETACH_OUTPUT_ENV, None)",
     "    path = None"),
]

HALTLOBBY_MUTATIONS = [
    ("the lobby never draws the halts",
     "    _renderHalts(msg.halts);\n",
     ""),

    ("every refresh rebuilds the rows, so a click mid-refresh is lost",
     "      let row = Array.from(box.children).find((r) => r.dataset.haltId === id);",
     "      Array.from(box.children).filter((r) => r.dataset.haltId === id)\n"
     "        .forEach((r) => r.remove());\n"
     "      let row = null;"),

    ("a lifted halt stays in the banner",
     "    Array.from(box.children).forEach((row) => {\n"
     "      if (!shown.has(row.dataset.haltId)) row.remove();\n"
     "    });",
     ""),

    ("the banner outlives the last halt",
     "    if (!list.length) {\n      if (box) box.remove();\n      return;\n    }",
     "    if (!list.length) return;"),

    ("a raiser that has gone is never mentioned",
     "    if (h.raiser_running === false) {",
     "    if (false) {"),

    ("a raiser that is nobody (the operator) is called gone",
     "    if (h.raiser_running === false) {",
     "    if (!h.raiser_running) {"),

    ("the age is left out",
     "      + (h.age ? ' ' + h.age : '') + '.';",
     "      + '.';"),

    ("the age is worded by the browser's clock, not the server's",
     "      + (h.age ? ' ' + h.age : '') + '.';",
     "      + (h.raised_at ? ' ' + _fmtAgo(h.raised_at) : '') + '.';"),

    ("every refresh rewrites the text, ending a selection in it",
     "    if (el.textContent !== text) el.textContent = text;",
     "    el.textContent = text;"),

    ("a repository is named by its .git directory",
     r"    const repo = String(h.scope_value || '').replace(/[\\/]\.git$/i, '');",
     "    const repo = String(h.scope_value || '');"),

    ("the reason is parsed as HTML",
     "    _setText(row.querySelector('.lobby-halt-reason'), h.reason || '');",
     "    row.querySelector('.lobby-halt-reason').innerHTML = h.reason || '';"),

    ("Lift does not ask first",
     "    if (!window.confirm(msg)) return;\n    row._liftSentAt = Date.now();",
     "    row._liftSentAt = Date.now();"),

    ("a second click while the first is in flight sends another lift",
     "    btn.disabled = true;\n    btn.textContent = 'Lifting…';",
     "    btn.textContent = 'Lifting…';"),

    ("every refresh re-arms the button at once",
     "    if (!row._liftSentAt || Date.now() - row._liftSentAt > 5000) {",
     "    if (true) {"),

    ("Lift sends another halt's id",
     "    App.send({ type: 'lift_halt', id: h.id });",
     "    App.send({ type: 'lift_halt', id: 1 });"),
]

TODOSEED_MUTATIONS = [
    ("the plan is never recovered from the transcript (the original gap)",
     "    return rendered, messages, [], last_todos_from_records(records)",
     "    return rendered, messages, [], []"),

    ("an earlier TodoWrite wins instead of the latest",
     "                if isinstance(items, list):\n                    todos = [t for t in items if isinstance(t, dict)]",
     "                if isinstance(items, list) and not todos:\n"
     "                    todos = [t for t in items if isinstance(t, dict)]"),

    ("any tool's input is treated as a todo list",
     '                    and block.get("name") == "TodoWrite"):',
     "                    and True):"),

    ("completed items are dropped, so the panel disagrees with the agent",
     "                    todos = [t for t in items if isinstance(t, dict)]",
     "                    todos = [t for t in items if isinstance(t, dict)\n"
     '                             and t.get("status") != "completed"]'),

    ("a malformed todos payload is trusted",
     "                if isinstance(items, list):",
     "                if items is not None:"),

    ("non-dict entries are kept",
     "                    todos = [t for t in items if isinstance(t, dict)]",
     "                    todos = list(items)"),

    ("the error path returns the wrong arity, breaking every caller",
     '            "is_history": True,\n        }], [], []',
     '            "is_history": True,\n        }], []'),
]

TABECHO_MUTATIONS = [
    ("a locally-echoed prompt is not broadcast at all (the original bug)",
     '    await rt.broadcast({"type": "user_message", "content": prompt},\n'
     "                       exclude=echoed_by)",
     '    if echoed_by is None:\n'
     '        await rt.broadcast({"type": "user_message", "content": prompt})'),

    ("the sender is echoed a second time",
     "                       exclude=echoed_by)",
     "                       exclude=None)"),

    ("the handler never says which socket echoed",
     "                echoed_by=ws if msg.get(\"client_echoed\") else None)",
     "                echoed_by=None)"),

    ("the client's own report is ignored, so the sender is double-echoed",
     "                echoed_by=ws if msg.get(\"client_echoed\") else None)",
     "                echoed_by=ws)"),
]

# The broadcast primitive lives in its own module, so it needs its own target:
# a sweep only mutates the one file it is pointed at, and anchors aimed at
# another file silently register as "anchor appears 0x" rather than as passes.
TABECHO_RT_MUTATIONS = [
    ("exclude is ignored, so the sender sees its prompt twice",
     "            if exclude is not None and ws is exclude:",
     "            if False:"),

    # Deliberately NOT mutating ``is`` to ``==``: neither Starlette's WebSocket
    # nor the test double defines ``__eq__``, so the two are the same operation
    # and no test could ever tell them apart.  ``is`` stays because identity is
    # the intent, but pretending a sweep verifies it would be theatre.

    ("exclude swallows the whole broadcast",
     "            if exclude is not None and ws is exclude:",
     "            if exclude is not None:"),
]

FOREIGN_MUTATIONS = [
    ("sessions running in another hub stay under 'recent' (the original bug)",
     "            if holder is not None and sid not in mine:\n"
     "                running.append(_foreign_running_entry(\n"
     "                    sess, holder, live_by_sid.get(sid)))\n"
     "            else:\n"
     "                still_recent.append(sess)",
     "            still_recent.append(sess)"),

    ("the owning hub is never asked, so every foreign card is unknown",
     "        live_by_sid = await loop.run_in_executor(\n"
     "            None, _probe_foreign_hubs, holders)",
     "        live_by_sid = {}"),

    ("an unreachable hub is reported as idle rather than unknown "
     "(the original placeholder)",
     '        "busy": live.get("busy") if live else None,',
     '        "busy": bool(live.get("busy")),'),

    ("an unreachable hub is reported as having no viewers",
     '        "viewers": live.get("viewers") if live else None,',
     '        "viewers": live.get("viewers") or 0,'),

    ("the card cannot tell a confirmed state from a guessed one",
     '        "live_known": bool(live),',
     '        "live_known": True,'),

    ("a peer's live title is ignored, so a rename is invisible until it hits disk",
     '        "title": (live.get("title")\n'
     '                  or sess.get("title") or sess.get("first_user_msg")),',
     '        "title": sess.get("title") or sess.get("first_user_msg"),'),

    ("a peer with no title blanks out the one the disk scan resolved",
     '        "title": (live.get("title")\n'
     '                  or sess.get("title") or sess.get("first_user_msg")),',
     '        "title": live.get("title"),'),

    ("the file mtime wins over the peer's real last-turn time",
     '        "last_activity": live.get("last_activity") or sess.get("mtime", 0),',
     '        "last_activity": sess.get("mtime", 0),'),

    ("each session is probed separately instead of each hub",
     "    ports = {getattr(h, \"port\", None) for h in holders.values()}",
     "    ports = [getattr(h, \"port\", None) for h in holders.values()]"),

    ("a holder with no port is probed anyway",
     "    for port in sorted(p for p in ports if p):",
     "    for port in sorted(ports, key=lambda p: p or 0):"),

    ("a failed probe is cached as briefly as a good one, so a wedged hub "
     "is retried on every tick",
     "        ttl = _HUB_PROBE_TTL if cached is not None else _HUB_PROBE_FAIL_TTL",
     "        ttl = _HUB_PROBE_TTL"),

    ("the probe result is never cached",
     "    _hub_probe_cache[port] = (time.monotonic(), result)",
     ""),

    ("a good probe is cached as long as a failed one, so busy goes stale",
     "        ttl = _HUB_PROBE_TTL if cached is not None else _HUB_PROBE_FAIL_TTL",
     "        ttl = _HUB_PROBE_FAIL_TTL"),

    ("the backoff never expires, so a recovered hub stays unknown forever",
     "        if now - stamp < ttl:\n            return cached",
     "        if cached is None or now - stamp < ttl:\n            return cached"),

    ("a failed probe is indistinguishable from an empty one",
     "    result: dict[str, Any] | None = None",
     "    result: dict[str, Any] | None = {}"),

    ("the probe has no timeout, so a hung peer hangs the session list",
     '        with _hub_urlopen(port, "/api/running", timeout=_HUB_PROBE_TIMEOUT) as resp:',
     '        with _hub_urlopen(port, "/api/running", timeout=None) as resp:'),

    ("the probe leaves the machine",
     '    req = urllib.request.Request(f"http://127.0.0.1:{conn.port}{path}",\n',
     '    req = urllib.request.Request(f"http://0.0.0.0:{conn.port}{path}",\n'),
    ("a promoted session is not flagged, so it looks locally attachable",
     '        "foreign": True,',
     '        "foreign": False,'),

    ("promoted sessions are left in 'recent' as well, so they appear twice",
     "            else:\n                still_recent.append(sess)",
     "            still_recent.append(sess)"),

    ("our own live session can be relabelled as somebody else's",
     "            if holder is not None and sid not in mine:",
     "            if holder is not None:"),

    ("every recent session is promoted, holder or not",
     "            holder = holders.get(sid) if sid else None",
     "            holder = holders.get(sid) if sid else None\n"
     "            holder = holder or object()"),

    ("the promoted card carries no port, so there is nowhere to send the user",
     '        "port": getattr(holder, "port", None),',
     '        "port": None,'),

    ("the running list is no longer sorted after promotion",
     '        running.sort(key=lambda m: m.get("last_activity", 0), reverse=True)\n\n    return {\n        "type": "session_list",',
     '    return {\n        "type": "session_list",'),

    ("the expensive process scan is run on every lobby tick",
     "    if _holders_cache is not None:\n"
     "        stamp, cached = _holders_cache\n"
     "        if now - stamp < _HOLDERS_CACHE_TTL:\n"
     "            return cached\n",
     ""),

    ("a failing scan propagates and breaks the session list",
     "    try:\n        holders = proc_guard.map_foreign_session_holders()\n"
     "    except Exception:\n"
     '        log.warning("foreign-holder scan failed", exc_info=True)\n'
     "        holders = {}",
     "    holders = proc_guard.map_foreign_session_holders()"),
]

RESUMENOTICE_MUTATIONS = [
    ("a session resumes into a turn nobody asked for and says nothing -- "
     "the reported bug, restored",
     "        if unprompted_resume:",
     "        if False:"),

    ("every ghost turn is blamed on a resume, so a background task waking "
     "the model claims the user's turn was interrupted",
     "        unprompted_resume = self._unprompted_resume_pending",
     "        unprompted_resume = True"),

    ("the notice is never disarmed, so it repeats on every ghost turn of "
     "the connection",
     "        # One notice per connection: a later ghost turn in the same "
     "connection\n"
     "        # has some other cause (a background task waking the model).\n"
     "        self._unprompted_resume_pending = False",
     "        # One notice per connection: a later ghost turn in the same "
     "connection\n"
     "        # has some other cause (a background task waking the model).\n"
     "        pass"),

    ("a brand-new session with nothing to resume announces a recovery",
     "        self._unprompted_resume_pending = (bool(kwargs.get(\"resume\")) and finish\n",
     "        self._unprompted_resume_pending = (finish\n"),

    ("sending a prompt no longer disarms it, so the user's own first turn "
     "on a resumed session is labelled a recovery",
     "        # on is not told it again.\n"
     "        self._unprompted_resume_pending = False\n",
     "        # on is not told it again.\n"),

    ("it is disarmed as the turn starts, before its waits, so the CLI's "
     "finishing turn they wait out begins unannounced",
     "        is_resume = (isinstance(prompt_text, HubPrompt)\n"
     "                     and prompt_text.origin == HubPrompt.LIMIT_RESUME)\n\n",
     "        is_resume = (isinstance(prompt_text, HubPrompt)\n"
     "                     and prompt_text.origin == HubPrompt.LIMIT_RESUME)\n"
     "        self._unprompted_resume_pending = False\n\n"),

    ("the notice arrives after the UI has already flipped to working, so the "
     "output starts before the explanation",
     "        if unprompted_resume:\n"
     "            await self._announce_resumed_interrupted_turn()\n"
     "        try:\n"
     "            await self.broadcast({\n"
     '                "type": "status_update",',
     "        try:\n"
     "            await self.broadcast({\n"
     '                "type": "status_update",'),

    ("a correct recovery is styled as an error",
     '                "type": "system_msg",\n                "subtype": "info",\n'
     '                "data": {"message": (\n'
     '                    "Continuing a turn that was interrupted before this "',
     '                "type": "system_msg",\n                "subtype": "error",\n'
     '                "data": {"message": (\n'
     '                    "Continuing a turn that was interrupted before this "'),

    ("the notice stops saying the prompt did not come from the user, which "
     "was the whole question asked",
     '                    "session was last closed. Nothing was sent from here -- "\n'
     '                    "the CLI picked the unfinished turn back up on resume. "',
     '                    "session was last closed. "'),

    ("a failed notice broadcast aborts the ghost turn, so the UI sits idle "
     "while the SDK streams",
     "        except Exception as exc:\n"
     '            log.warning("resumed-turn notice broadcast failed: %r", exc)',
     "        except Exception:\n            raise"),
]


LOSTBG_MUTATIONS = [
    ("a resumed session is told nothing -- the 2026-09-16 report, restored",
     '        await self._post_open_notice("warning", (\n'
     '            f"{len(labels)} background task{plural} {was} running when this "',
     '        (lambda *a: None)("warning", (\n'
     '            f"{len(labels)} background task{plural} {was} running when this "'),

    ("the loss is sent to the model as a prompt again, which sets an opened "
     "session working -- the 2026-09-29 report",
     '            f"prompt."\n        ))\n        return len(labels)',
     '            f"prompt."\n        ))\n'
     '        self.state.queued_prompts.appendleft("[orchestrator2] lost tasks")\n'
     '        return len(labels)'),

    ("the notice claims the tasks failed, which the log disproves: two "
     "completed 1 s and 2 s into a teardown",
     '            f"they finished is unknown. The session is told along with the "',
     '            f"they were aborted. The session is told along with the "'),

    ("a tab that opens after the resume is not told",
     "        self.state.open_notices.append(notice)\n",
     ""),

    ("a reconnect sends the model the loss too, a second account of what the "
     "new CLI reports",
     '                f"completion notices are lost. Re-run anything you still need."\n'
     '            )},\n        })\n        return len(labels)',
     '                f"completion notices are lost. Re-run anything you still need."\n'
     '            )},\n        })\n'
     '        self.state.queued_prompts.appendleft("[orchestrator2] lost tasks")\n'
     '        return len(labels)'),

    ("the record is never written, so a torn-down session comes back knowing "
     "nothing",
     "            # One more task that would be lost if this process died now.\n"
     "            self._save_bg_tasks()",
     "            # One more task that would be lost if this process died now.\n"
     "            pass"),

    ("finished tasks stay in the record and get reported as lost -- the exact "
     "false claim that makes the notice untrustworthy",
     "        if entry is not None:\n"
     "            # One fewer task to report if this process dies now.\n"
     "            self._save_bg_tasks()",
     "        if entry is not None:\n"
     "            # One fewer task to report if this process dies now.\n"
     "            pass"),

    ("the record is not cleared when read, so every resume re-reports the "
     "same dead tasks forever",
     "        try:\n"
     "            save_persisted_bg_tasks(self.config.cwd, {}, resume_sid,\n"
     "                                    getattr(self.config, \"config_dir\", None))\n"
     "        except Exception:\n"
     "            pass",
     "        pass"),

    ("a live orphan announcement leaves the record on disk, so the next "
     "resume reports the same loss a second time",
     "        # Reported here and now, so the on-disk record must not report the same\n"
     "        # loss again at the next resume.\n"
     "        self._save_bg_tasks()",
     "        # Reported here and now, so the on-disk record must not report the same\n"
     "        # loss again at the next resume.\n"
     "        pass"),

    # One mutation deliberately absent here, equivalent -- kept as a note so
    # nobody "fixes the coverage gap" by adding it back:
    #
    #  * deleting `_report_lost_bg_tasks`'s `if not resume_sid: return 0`
    #    changes nothing observable.  The call it guards,
    #    `load_persisted_bg_tasks(cwd, None)`, has the same gate inside and
    #    returns [] -- which is the point of putting it there (see the
    #    prompt-queue loader: "start fresh" is made safe at the one place
    #    that reads the file, not by trusting call sites).  The outer guard
    #    is an early-out, so the only thing its removal costs is a stat().
    #    The gate that actually matters is covered by the session.py target.

]

LOSTBG_SESSION_MUTATIONS = [
    ("monotonic clocks are persisted raw, so every restored duration is "
     "nonsense in the new process",
     "            started_wall = now_wall - max(0.0, now_mono - started)",
     "            started_wall = started"),

    ("another session's record is read, spending a turn on work this session "
     "never started",
     '    if not isinstance(data, dict) or data.get("session_id") != session_id:\n'
     '        return []\n',
     '    if not isinstance(data, dict):\n        return []\n'),

    ("a week-old record is restored and reported as if it just happened",
     '    if max_age_s > 0 and (time.time() - saved_at) > max_age_s:\n',
     '    if False:\n'),

    ("a session with no id reads the shared \"new\" slot, inheriting another "
     "session's dead tasks",
     "    if session_id is None:\n        return []\n    items = _load_scoped(bg_tasks_file_for_cwd(",
     "    items = _load_scoped(bg_tasks_file_for_cwd("),

    ("an emptied registry leaves its file behind, so a session that finished "
     "its work still reports it as lost",
     "        if not items:\n            remove(path)\n",
     "        if not items:\n            pass\n"),

    ("an unnamed task becomes an empty bullet the model cannot act on",
     '    return label or f"task {str(item.get(\'task_id\') or \'?\')[:12]}"',
     "    return label"),
]


GHOSTQUEUE_MUTATIONS = [
    ("a prompt is popped while a ghost turn streams -- the reported bug: "
     "echoed as You:, then the turn dies on the ghost turn's result",
     "        if not (self._cli_busy() or self.turn_active.is_set()):\n"
     "            return False\n",
     "        return False\n"),

    ("the guard asks turn_active, which a ghost turn never sets -- the exact "
     "confusion that caused the bug",
     "        if not (self._cli_busy() or self.turn_active.is_set()):\n",
     "        if not (self.turn_active.is_set() or self._cli_working()):\n"),

    ("a poke during a ghost turn holds the worker for the settle, away from "
     "a quit or a /model",
     "        if self._held_by_a_turn():\n            return None\n"
     "        # Nor in the instant",
     "        # Nor in the instant"),

    ('the poke that makes declining safe is removed, so a prompt deferred past a ghost turn sits in the queue forever -- worse than sending it early',
     '                self.event_queue.put_nowait(("wakeup", "queue-edit-done"))',
     '                pass'),

    ("the ghost turn never reports itself finished, so every later turn waits "
     "out the full timeout",
     "        state.active_tools.clear()\n        self._ghost_settled.set()\n"
     "        self._turn_ended_at = time.monotonic()\n        return elapsed\n",
     "        state.active_tools.clear()\n"
     "        self._turn_ended_at = time.monotonic()\n        return elapsed\n"),

    ("a streaming ghost turn is not recorded, so run_turn's guard never fires",
     "        state.turn_started_at = time.monotonic()\n"
     "        self._ghost_settled.clear()",
     "        state.turn_started_at = time.monotonic()"),

    ("run_turn stops waiting for a streaming ghost turn, so any other path in "
     "still eats its result",
     "            # run_turn.\n            await self._await_ghost_settled()\n",
     "            # run_turn.\n"),

    ("the wait gives up after the usual few seconds, which is shorter than "
     "every ghost turn that matters (the reported one ran 1159 s)",
     "    async def _await_ghost_settled(self, timeout: float = 1800.0) -> None:",
     "    async def _await_ghost_settled(self, timeout: float = 5.0) -> None:"),

    ("a ghost turn that never terminates wedges every later turn, not just "
     "the one that waited for it",
     "        finally:\n"
     "            # Either way the wait is over; a stale clear must not delay every\n"
     "            # future turn.\n"
     "            self._ghost_settled.set()",
     "        finally:\n"
     "            pass"),
]


BGSTALL_MUTATIONS = [
    ("the quiet clock runs from the *older* signal, so a task whose output "
     "file is still growing is called stalled -- the bug the first draft had",
     '    quiet_since = max(signals)',
     '    quiet_since = min(signals)'),

    ("the CLI's progress reports are ignored, so a background agent that is "
     "working -- it has no process to sample -- reads as silent",
     '    if progress_at is not None and not entry.get("proc_known"):\n'
     '        signals.append(progress_at)\n',
     ''),

    ("progress counts for a task whose process we can see, so a heartbeat "
     "keeps a hung shell command from ever being called stalled",
     '    if progress_at is not None and not entry.get("proc_known"):',
     '    if progress_at is not None:'),

    ("a task the CLI never reports progress for has the signal default to "
     "'just now', so nothing is ever quiet and a hung task pins the session",
     '    progress_at = entry.get("last_progress_at")',
     '    progress_at = entry.get("last_progress_at", now)'),

    ("a task we merely lost track of is declared stalled, releasing every "
     "gate holding a session that may well be working",
     '    if not entry.get("proc_known"):\n        return QUIET\n',
     ''),

    # One mutation deliberately absent here, equivalent -- kept as a note so
    # nobody "fixes the coverage gap" by adding it back:
    #
    #  * deleting stall_state's `if not entry.get("stall_probed")` guard
    #    changes nothing observable.  An unprobed entry has no
    #    output_changed_at/cpu_changed_at either, so the `.get(..., now)`
    #    defaults already make quiet_for() zero and the state WORKING.  The
    #    guard stays because it names the invariant -- we do not judge a task
    #    we have not looked at -- and would keep that true if a future caller
    #    populated the timestamps without probing.

    ("CPU that goes *down* counts as progress, so a sampling wobble keeps a "
     "hung task looking healthy forever",
     "    if cpu_s is not None and (prev is None or cpu_s > prev):",
     "    if cpu_s is not None and (prev is None or cpu_s != prev):"),

    ("nothing is ever quiet for long enough, so a hung task pins the session "
     "exactly as before",
     '    if quiet_for(entry, now=now) < stall_after:\n        return WORKING',
     '    if True:\n        return WORKING'),

    ("a quiet task releases the gates too, so a session that is working but "
     "whose process we cannot see gets reaped",
     "    return stall_state(entry, now=now, stall_after=stall_after) != STALLED",
     "    return stall_state(entry, now=now, stall_after=stall_after) == WORKING"),

    ("the filter returns everything, so a proven-hung task keeps its hold",
     "    return {\n"
     "        tid: entry for tid, entry in (tasks or {}).items()\n"
     "        if is_load_bearing(entry, now=now, stall_after=stall_after)\n"
     "    }",
     "    return dict(tasks or {})"),

    ("the note states a conclusion we cannot prove instead of what we saw",
     '        return f"no output, CPU or disk I/O for {age}"',
     '        return "hung"'),

    ("the quiet note claims the CPU half we could not read",
     '    return f"no output for {age}"',
     '    return f"no output or CPU for {age}"'),

    ("long stalls read as an ever-growing minute count",
     "    if mins < 60:\n"
     '        return f"{mins}m"\n'
     '    return f"{mins // 60}h{mins % 60:02d}m"',
     '    return f"{mins}m"'),

    ("a negative age reaches the panel when the clock is read out of order",
     "    return max(0.0, now - quiet_since)",
     "    return now - quiet_since"),

    ("a command too short to identify anything is matched anyway, so the "
     "wrong process's CPU keeps a hung task looking healthy",
     "    if len(needle) < 12:",
     "    if False:"),

    ("an inner wrapper is measured instead of the outermost, so work done by a sibling branch of the task's own process tree is invisible",
     '        return min(hits, key=lambda p: p.create_time())',
     '        return max(hits, key=lambda p: p.create_time())'),

    ("quoting and wrapping defeat the match again, so the CLI's rewritten command line identifies nothing and every task stays unknown",
     '        if needle in _normalise_cmd(cmdline):',
     '        if needle in cmdline:'),

    ("one unreadable process aborts the whole scan, so nothing is ever "
     "identified on a busy tree",
     "        try:\n"
     "            cmdline = \" \".join(proc.cmdline() or [])\n"
     "        except Exception:\n"
     "            continue",
     "        cmdline = \" \".join(proc.cmdline() or [])"),

    ("the project folder is computed from the cwd again, so no session on a "
     "current CLI ever has output information and every agent reads as silent",
     '        return list(cli_temp_root().iterdir())',
     '        return [cli_temp_root() / re.sub(r"[^a-zA-Z0-9]", "-", '
     'str(Path.cwd().resolve()))]'),

    ("the session id no longer picks the file out, so a task is looked for "
     "where no session keeps one",
     '        candidate = folder / session_id / "tasks" / f"{task_id}.output"',
     '        candidate = folder / "tasks" / f"{task_id}.output"'),

    ("the task id no longer picks the folder out, so a session with a folder "
     "under two project names reads the stale one",
     '            if candidate.is_file():',
     '            if candidate.parent.is_dir():'),

    ("a missing temp root raises instead of reporting nothing",
     '    try:\n        return list(cli_temp_root().iterdir())\n'
     '    except OSError:\n        return []',
     '    return list(cli_temp_root().iterdir())'),

    ("CLAUDE_CODE_TMPDIR is ignored, so a CLI told to keep its scratch "
     "elsewhere is looked for in the wrong place",
     '    base = os.environ.get("CLAUDE_CODE_TMPDIR")',
     '    base = None'),

    ("an empty CLAUDE_CODE_TMPDIR counts as set, so the search looks under "
     "the cwd's 'claude' folder",
     '    if not base:',
     '    if base is None:'),

    ("the temp dir is picked in Python's order, TMPDIR first, so a hub "
     "started from a shell that exports it looks where the CLI never writes",
     '    return (up.get("TEMP") or up.get("TMP")',
     '    return (up.get("TMPDIR") or up.get("TEMP") or up.get("TMP")'),

    ("the Windows fallback reads windir before SystemRoot, unlike Node",
     'up.get("SYSTEMROOT") or up.get("WINDIR")',
     'up.get("WINDIR") or up.get("SYSTEMROOT")'),

    ("environment names are matched with their case, so the upper-cased "
     "names of a copy of os.environ on Windows are never found",
     '    up = {k.upper(): v for k, v in env.items()}',
     '    up = dict(env)'),

    ("the stated path ends at the first '.output' anywhere in it, so a temp "
     "root named like build.outputs is cut short",
     '    r"(.+?[\\\\/]tasks[\\\\/][^\\\\/\\s]+\\.output)")',
     '    r"(.+?\\.output)")'),

    ("an agent's launch is not read for its output file, so an agent that "
     "ends before the stall probe finds it shows no reply",
     '    r"(?:Output is being written to|output_file): "',
     '    r"(?:Output is being written to): "'),

    ("the stated path keeps the words around it, so no stated file is ever "
     "found",
     '    return m.group(1) if m else None',
     '    return m.group(0) if m else None'),

    ("a missing output file raises instead of reporting nothing",
     "    try:\n"
     "        st = path.stat()\n"
     "    except OSError:\n"
     "        return None",
     "    st = path.stat()"),

    ("the stall bar drifts away from the idle grace, so the two disagree "
     "about what counts as quiet",
     "STALL_AFTER_S = 300.0",
     "STALL_AFTER_S = 30.0"),

    ("only the task's shell is measured, so a task whose child is compiling reads as zero CPU and gets declared stalled",
     '    try:\n        children = proc.children(recursive=True)\n    except Exception:\n        return cpu_total, io_total\n    for child in children:\n        c_cpu, c_io = _sample(child)\n        cpu_total += c_cpu\n        io_total += c_io\n    return cpu_total, io_total',
     '    return cpu_total, io_total'),

    ("a process whose io_counters are denied loses its whole sample, so a readable process becomes 'unknown' and a hung task holds on forever",
     '        try:\n            io = p.io_counters()\n            ops = int(io.read_count) + int(io.write_count)\n        except Exception:\n            pass',
     '        io = p.io_counters()\n        ops = int(io.read_count) + int(io.write_count)'),

    ('an unreadable process reports zero CPU instead of none, which is indistinguishable from a hung one and releases the gates',
     "    try:\n        proc.cpu_times()          # the liveness check: "
     "can we read it at all?\n    except Exception:\n        return None",
     "    try:\n        proc.cpu_times()          # the liveness check: "
     "can we read it at all?\n    except Exception:\n        pass"),

    ('disk I/O is ignored, so a task copying gigabytes with near-zero CPU is declared stalled mid-copy',
     '    prev_io = entry.get("io_ops")\n    if io_ops is not None and (prev_io is None or io_ops > prev_io):\n        entry["io_changed_at"] = now\n',
     ''),

    ('an I/O counter that goes *down* counts as progress, so a process leaving the tree makes a hung task look alive',
     '    if io_ops is not None and (prev_io is None or io_ops > prev_io):',
     '    if io_ops is not None and (prev_io is None or io_ops != prev_io):'),

    ('I/O is measured in bytes, so a task re-reading the same cached page looks idle',
     '            ops = int(io.read_count) + int(io.write_count)',
     '            ops = int(io.read_bytes) + int(io.write_bytes)'),
]

BGSTALLPROBE_MUTATIONS = [
    ("the path a result that came before task_started states is ignored, so "
     "such a task is searched for, and blind under a root the hub cannot see",
     '                entry["output_path"] = (hist or {}).get("stated_output")',
     '                entry["output_path"] = None'),

    ("the history lookup takes the oldest record for a tool use, not the one "
     "complete_tool wrote the result to",
     '        for h in reversed(self.state.tool_history):',
     '        for h in self.state.tool_history:'),

    ("a found output file is not kept, so the probe searches every project "
     "folder the CLI ever made again on every probe",
     '            if tid in found:\n'
     '                entry["output_path"] = found[tid]\n',
     ''),

    ("the searches are never counted, so an unfound file is searched for "
     "every fifteen seconds for the task's whole life",
     '                entry["output_searches"] = entry.get("output_searches", 0) + 1\n',
     '                pass\n'),

    ("the search limit is ignored, so an unfound file is searched for every "
     "fifteen seconds for the task's whole life",
     '                  entry.get("output_searches", 0) < OUTPUT_SEARCH_PROBES)',
     '                  True)'),

    ("a known output file is searched past, so a stale folder's file can "
     "replace the one the CLI stated",
     '        if sig is None and may_search:',
     '        if may_search:'),

    ("a task whose searches are used up is searched for anyway",
     '        if sig is None and may_search:',
     '        if sig is None:'),

    ("a search is not recorded as one, so its count never reaches the limit",
     '            searched.add(tid)\n',
     ''),

    ("the temp root is listed again for every task searched for",
     '            if folders is None:\n'
     '                folders = project_folders()',
     '            folders = project_folders()'),

    ("the output file is never read, so the output signal stays blind",
     '        sig = (read_output_signature(Path(output_path))\n'
     '               if output_path is not None else None)',
     '        sig = None'),

    ("a found file is not read on the probe that found it",
     '                sig = read_output_signature(hit)\n',
     '                pass\n'),
]

BGSTALLTOOLS_MUTATIONS = [
    ("a tool result sent as text blocks reads as nothing: an agent's launch "
     "is not recognised and its row goes at once, and an MCP tool's result is "
     "drawn empty",
     "        elif isinstance(block, dict):\n"
     "            if isinstance(block.get(\"text\"), str):\n"
     "                parts.append(block[\"text\"])\n",
     ""),

    ("a tool result's content is not read by the one reader history uses, "
     "and its text blocks are lost again",
     "        elif isinstance(content, (str, list)):\n            text = content_text(content)\n",
     "        elif isinstance(content, str):\n            text = content\n"),

    ("a tool result with no content reads as \"None\"",
     "            text = \"\"\n        elif isinstance(content, (str, list)):\n",
     "            text = str(content)\n        elif isinstance(content, (str, list)):\n"),

    ("an agent's launch result ends its live row, so a working background "
     "agent stops holding the session's gates",
     '    launched = (result_text or "").lstrip().startswith(ASYNC_AGENT_LAUNCHED)',
     '    launched = False'),

    ("rows left under a finished Task or Agent tool use are never cleared",
     '    if active and active.get("name") in ("Task", "Agent") and not launched:',
     '    if False:'),

    ("the path a result that came after task_started states is not "
     "recorded, so such a task is searched for, and blind under a root the hub "
     "cannot see",
     '            bg["output_path"] = stated\n',
     '            pass\n'),
]

BGSTALLWIRE_MUTATIONS = [
    ("a stalled task is dropped from the panel, hiding the hung process that "
     "the panel was the only thing reporting",
     "    bg_tasks_list = []\n    _mono = time.monotonic()\n"
     "    for task_id, info in state.background_tasks.items():",
     "    bg_tasks_list = []\n    _mono = time.monotonic()\n"
     "    for task_id, info in bg_stall.active_tasks(\n"
     "            state.background_tasks, now=time.monotonic()).items():"),

    ("the panel stops saying anything is wrong, which is the whole report",
     '            "stall_note": bg_stall.describe_stall(info, now=_mono),',
     '            "stall_note": None,'),

    ("a task with no process identified is to be killed by a pid it does "
     "not have, so its button does nothing",
     '            "stop_with": "process" if info.get("pid") else "cli",',
     '            "stop_with": "process",'),
]


BTW_MUTATIONS = [
    ("a /btw typed during a turn waits behind every prompt already queued -- "
     "the reported bug, restored",
     "        for text in reversed(btw_prompts):\n"
     "            state.queued_prompts.appendleft(text)",
     "        for text in btw_prompts:\n"
     "            state.queued_prompts.append(text)"),

    ("two asides typed in one turn come out backwards",
     "        for text in reversed(btw_prompts):",
     "        for text in btw_prompts:"),

    ("the aside is collected and then never queued at all, so it is silently "
     "dropped instead of merely late",
     "        for text in reversed(btw_prompts):\n"
     "            state.queued_prompts.appendleft(text)\n",
     ""),

    ("an aside is queued as it arrives rather than collected, which reverses "
     "two of them and puts them behind a prompt queued later in the drain",
     '            elif kind == "btw":\n'
     "                # Collected, not queued here: they go to the *front* below, and\n"
     "                # pushing each one as it arrives would reverse two asides typed\n"
     "                # in one turn.\n"
     "                btw_prompts.append(payload)",
     '            elif kind == "btw":\n'
     "                state.queued_prompts.appendleft(payload)"),
]


BTWFORK_MUTATIONS = [
    ("the aside is appended to the live conversation instead of a fork -- the "
     "exact interference the feature exists to prevent, now landing mid-turn",
     '        "fork_session": True,',
     '        "fork_session": False,'),

    ("it forks nothing, so the aside has none of the context it was asked "
     "about",
     '        "resume": state.session_id,',
     '        "resume": None,'),

    ("the fork runs against the wrong account, where the session does not "
     "exist",
     '    if cli_dir:\n'
     '        kwargs["env"]["CLAUDE_CONFIG_DIR"] = cli_dir\n',
     ""),

    ("the fork can run Bash, so an aside can rebuild or commit things while "
     "the real turn is mid-edit on the same tree",
     '    "Bash",\n',
     ""),

    ("the fork can edit files concurrently with the live turn",
     '    "Write",\n    "Edit",\n',
     ""),

    ("the fork loses Read, so it can only guess about the code it is asked "
     "about",
     "BTW_DISALLOWED_TOOLS = [",
     'BTW_DISALLOWED_TOOLS = [\n    "Read",'),

    ("the fork stops to ask a permission nobody is watching for, hanging the "
     "aside forever",
     '        "permission_mode": "bypassPermissions",',
     '        "permission_mode": "default",'),

    ("the fork resumes the interrupted turn it can see in its history, with "
     "its tools disabled, instead of answering",
     '    kwargs["env"]["CLAUDE_CODE_RESUME_INTERRUPTED_TURN"] = "0"',
     '    kwargs["env"]["CLAUDE_CODE_RESUME_INTERRUPTED_TURN"] = "1"'),

    ("the fork is told nothing, so it reads its transcript, decides a job is "
     "in progress, and tries to do it",
     "    return BTW_PREAMBLE + question.strip()",
     "    return question.strip()"),

    ("a session with no transcript claims it can fork, so the aside is asked "
     "of an empty conversation instead of falling back",
     '    return bool(getattr(state, "session_id", None))',
     "    return True"),
]


BTWUI_MUTATIONS = [
    ("the answer replaces itself on every block, so only the last fragment of "
     "a streamed reply is ever shown",
     "    target.textContent += msg.text || '';",
     "    target.textContent = msg.text || '';"),

    ("a delta for an id that is gone throws, killing the message dispatch for "
     "everything after it",
     "    const target = _btwEls.get(msg.id || '');\n    if (!target) return;",
     "    const target = _btwEls.get(msg.id || '');"),

    ("the side exchange renders as an ordinary message, so a fork's answer "
     "reads as something this session said",
     "    el.className = 'msg msg-btw pending';",
     "    el.className = 'msg msg-system';"),

    ("nothing tells the reader the session never saw it",
     '<span class="btw-note">side question — forked conversation, not seen by this session</span>',
     '<span class="btw-note"></span>'),

    ("it claims to still be thinking after it has answered",
     "    if (el) el.classList.remove('pending');",
     "    if (el) el.classList.add('pending');"),

    ("a fork that failed renders as an empty block, reading as 'it had "
     "nothing to say'",
     "      target.textContent = `(no answer — ${msg.error})`;",
     "      target.textContent = '';"),

    ("a failure after partial output is swallowed, so a truncated answer looks "
     "complete",
     "      warn.textContent = `(ended early — ${msg.error})`;\n      el.appendChild(warn);",
     "      warn.textContent = `(ended early — ${msg.error})`;"),

    ("every aside writes into the first one's element",
     "    _btwEls.set(id, el.querySelector('.btw-answer'));",
     "    if (!_btwEls.size) _btwEls.set(id, el.querySelector('.btw-answer'));"),

    ("the question is dropped, leaving an answer with nothing to answer",
     '<div class="btw-question">${_esc(msg.question || \'\')}</div>',
     '<div class="btw-question"></div>'),
]


FORKSKIP_MUTATIONS = [
    # Both scanners -- the duplicate guard and the lobby's holder map -- read
    # one walk (_foreign_holders) since 2026-10-09, so one skip serves both.
    ("a /btw fork counts as a foreign holder, so a session looks held "
     "elsewhere for the seconds an aside takes to answer, the open is refused, "
     "and the lobby shows it running somewhere it is not",
     "            if _is_session_fork(argv):\n"
     "                continue\n"
     "            sid = advertised",
     "            sid = advertised"),

    ("the fork skip swallows the real holder as well, so two agents can drive "
     "one session file",
     '    return "--fork-session" in argv',
     "    return True"),

    ("nothing is ever treated as a fork, restoring the false positive",
     '    return "--fork-session" in argv',
     "    return False"),

    ("the flag is matched as a substring of the whole line rather than an "
     "argument, so a path or prompt mentioning it disables the guard",
     '    return "--fork-session" in argv',
     '    return "--fork-session" in " ".join(argv)'),
]


WAKEUPIDLE_MUTATIONS = [
    ("a session waiting on a wakeup is reaped between loop iterations, "
     "cancelling the loop outright -- the reported bug, restored",
     "    if busy or bg or waiting or resuming or connecting:",
     "    if busy or bg or resuming or connecting:"),

    ("a stale past wakeup pins the runtime forever on a schedule nothing will "
     "honour",
     "    waiting = isinstance(wake, (int, float)) and wake > time.time()",
     "    waiting = isinstance(wake, (int, float))"),

    ("any session at all is treated as waiting, so nothing is ever reaped",
     "    waiting = isinstance(wake, (int, float)) and wake > time.time()",
     "    waiting = True"),

    ("the teardown reason is never recorded, so every stale tab falls back to "
     "blaming a restart that may not have happened",
     "    _record_teardown(rt, reason)\n",
     ""),

    # One mutation deliberately absent here, equivalent -- kept as a note
    # so nobody "fixes the coverage gap" by adding it back:
    #
    #  * moving `_record_teardown(rt, reason)` below `runtimes.pop(...)`
    #    changes nothing observable.  Popping the registry entry does not
    #    touch `rt.state`, so the title and session id the recorder reads
    #    are still there either way.  The call sits early for readability;
    #    an earlier comment claimed the position was load-bearing, which
    #    the sweep disproved.

    ("a stale tab is told a guess even when the real reason is known",
     "    rec = _teardown_reasons.get(rid)\n    if rec is None:",
     "    rec = None\n    if rec is None:"),

    ("the record grows without bound",
     "    while len(_teardown_reasons) > _TEARDOWN_MEMORY:\n"
     "        _teardown_reasons.popitem(last=False)",
     "    pass"),

    ("the newest record is evicted instead of the oldest",
     "        _teardown_reasons.popitem(last=False)",
     "        _teardown_reasons.popitem(last=True)"),

    ('an idle reap is reported as an ordinary close, hiding the five-minute rule the user did not know about',
     '    await _teardown_runtime(\n        rt, reason=f"was closed after {timeout // 60} minutes with no tab "\n                   f"connected", idle=True)',
     '    await _teardown_runtime(rt, idle=True)'),
]


WAKESTORE_MUTATIONS = [
    ("a wakeup that went stale overnight fires anyway, running an unattended "
     "turn on a plan from eight hours ago",
     "    if late <= budget:\n        return Plan(FIRE",
     "    if True:\n        return Plan(FIRE"),

    ("nothing ever fires, so restoring a loop silently does nothing -- the "
     "reported bug wearing a nicer hat",
     "    if late <= budget:",
     "    if False:"),

    ("the freshness cap is gone, so an 18-day-old record can still run a turn",
     '    if max_age_s > 0 and age > max_age_s:\n',
     '    if False:\n'),

    ("a paused record is run, or judged again, rather than kept paused",
     '    if rec.get("paused"):\n',
     '    if False:\n'),

    ("a paused record is kept for ever",
     '        if since > PAUSED_MAX_AGE_S:\n',
     '        if False:\n'),

    ("a paused loop's month restarts as its record is saved again",
     "        since = now - float(paused_at if isinstance(paused_at, (int, float))\n"
     "                            else rec[\"saved_at\"])\n",
     "        since = now - float(rec[\"saved_at\"])\n"),

    ("marking overwrites a record armed since the start read it",
     "    if now is None or any(now.get(k) != rec.get(k)\n"
     "                          for k in (\"due_at\", \"armed_at\", \"prompt\")):\n",
     "    if now is None:\n"),

    ("a record with no prompt or no session is treated as restorable",
     "    if not _valid(rec):\n"
     '        return Plan(DISCARD, 0.0, "not a usable record")\n',
     ""),

    ("a future wakeup is treated as overdue and fires immediately instead of "
     "waiting out its remaining time",
     "    if due > now:\n        return Plan(ARM, due - now",
     "    if False:\n        return Plan(ARM, due - now"),

    ("the lateness budget loses its floor, so a fast loop is declared stale by "
     "a restart that took a few seconds",
     "    return max(MIN_LATE_S, min(MAX_LATE_S, interval))",
     "    return min(MAX_LATE_S, interval)"),

    ("the lateness budget loses its ceiling, so a six-hour loop may fire six "
     "hours late",
     "    return max(MIN_LATE_S, min(MAX_LATE_S, interval))",
     "    return max(MIN_LATE_S, interval)"),

    # One mutation deliberately absent here, equivalent -- kept as a note so
    # nobody "fixes the coverage gap" by adding it back:
    #
    #  * deleting `if interval <= 0: interval = MIN_LATE_S` changes nothing.
    #    The `max(MIN_LATE_S, ...)` on the next line already floors a negative
    #    interval to exactly MIN_LATE_S.  The guard stays because it names the
    #    case (a corrupt or hand-edited record) at the point it arises, rather
    #    than leaving a reader to work out that the floor covers it.

    ("records come back in arbitrary order, so the resurrection cap revives "
     "whichever the filesystem listed first rather than the soonest due",
     '    recs.sort(key=lambda r: r.get("due_at", 0.0))\n',
     ""),

    ("a session with no id, or a wakeup with no prompt, is written to disk "
     "anyway",
     '    if not session_id or not prompt or not isinstance(due_at, (int, float)):\n'
     "        return\n",
     ""),
]

WAKEREVIVE_MUTATIONS = [
    ("a paused record is left unmarked, so its session never says so",
     "    if not rec.get(\"paused\") and not wakeup_store.mark_paused(rec, why):\n",
     "    if not rec.get(\"paused\"):\n"),

    ("an open session is not told its loop is paused",
     "    br = getattr(live_rt, \"bridge\", None)\n"
     "    if br is not None:\n"
     "        asyncio.create_task(br.announce_paused_loop(",
     "    br = None\n"
     "    if br is not None:\n"
     "        asyncio.create_task(br.announce_paused_loop("),

    ("a loop over the reopen cap is left as it was, armed by nothing and "
     "said by nobody",
     "            _pause_restored_loop(rec, why)\n            continue\n",
     "            continue\n"),

    ("a move arms a paused loop in the copy",
     "    if rec.get(\"paused\"):\n"
     "        # Carried as it was: paused, said in the copy, which /loop on starts\n",
     "    if False:\n"
     "        # Carried as it was: paused, said in the copy, which /loop on starts\n"),

    ("a paused loop is reopened and run unattended",
     "        if plan.action == wakeup_store.PAUSED:",
     "        if False:"),

    ("the resurrection cap is gone, so one boot can spawn a CLI per record on "
     "a machine that has exhausted its commit limit before",
     "        if revived >= wakeup_store.MAX_RESURRECT:",
     "        if False:"),

    ("a session that is already running is resurrected a second time, putting "
     "two bridges on one conversation",
     "        if live_rt is not None:",
     "        if False:"),

    ("an overdue wakeup fires the instant the process comes up, before any tab "
     "has reconnected to see it",
     "            else WAKEUP_RESTORE_SETTLE_S",
     "            else 0.0"),

    ("the session never says why it woke up, so a turn starts by itself with "
     "no explanation",
     "    asyncio.create_task(rt.broadcast({\n"
     '        "type": "system_msg",\n'
     '        "subtype": "info",\n'
     '        "data": {"message": message},\n'
     '    }), name=f"wakeup-restore-notice-{rt.rid}")\n',
     ""),

    ("the records are read on the event loop, which waits out no refusal: a "
     "record held for a moment loses its loop",
     "        records = await asyncio.to_thread(\n"
     "            lambda: list(wakeup_store.iter_pending_wakeups()))\n",
     "        records = list(wakeup_store.iter_pending_wakeups())\n"),
]


LOOPDROP_MUTATIONS = [
    ("a dropped loop goes back to being a log line nobody reads, and the "
     "countdown just vanishes from the status bar",
     "                await self._announce_wakeup_dropped()\n",
     ""),

    ("the notice stops saying how to start the loop again",
     '                    f"is done."',
     '                    f"is done.".replace("/loop", "the command")'),

    ("every deferral is announced, turning one recoverable situation into ten "
     "messages",
     "            if self._wakeup_defers > WAKEUP_MAX_DEFERS:",
     "            if True:"),

    ("a failed notice escapes the timer task, where it becomes an asyncio "
     "warning nobody reads rather than anything actionable",
     "        except Exception as exc:\n"
     '            log.warning("wakeup-dropped notice failed: %r", exc)',
     "        except Exception:\n            raise"),
]


MODELLIVE_MUTATIONS = [
    ("/model answers from the cache again, so a model released mid-hour stays "
     "invisible -- the reported bug, restored",
     "        if kind == \"model-show\":\n"
     "            await _refresh_models_for_show()\n",
     ""),

    ("the refresh is fired and forgotten, so the list rendered a line later is "
     "still the old one",
     "            await _refresh_models_for_show()",
     "            asyncio.create_task(_refresh_models_for_show())"),

    ("a hung API hangs the command instead of costing it the budget",
     "            await asyncio.wait_for(\n"
     "                asyncio.to_thread(fetch_available_models,\n"
     "                                  MODEL_SHOW_FETCH_BUDGET,\n"
     "                                  api_key=_model_list_key()),\n"
     "                MODEL_SHOW_FETCH_BUDGET + 1.0,\n"
     "            )",
     "            await asyncio.to_thread(fetch_available_models,\n"
     "                                    MODEL_SHOW_FETCH_BUDGET,\n"
     "                                    api_key=_model_list_key())"),

    ("a refresh that times out propagates instead of falling back to the "
     "list we already have",
     "        except asyncio.TimeoutError:\n"
     '            log.info("model list: live refresh for /model timed out after "\n',
     "        except asyncio.TimeoutError:\n"
     "            raise\n"
     '            log.info("model list: live refresh for /model timed out after "\n'),

    ("a refresh that raises propagates instead of falling back to the list "
     "we already have",
     "        except Exception:\n"
     '            log.warning("model list: live refresh for /model failed",\n',
     "        except Exception:\n"
     "            raise\n"
     '            log.warning("model list: live refresh for /model failed",\n'),

    ("concurrent /model from several tabs each fetch, so the lock only makes "
     "three requests sequential instead of parallel",
     "        age = model_cache_age()\n"
     "        if age is not None and age <= MODEL_SHOW_COALESCE_S:\n"
     "            return\n",
     ""),

    ("the coalescing window grows to cache-TTL scale and starts hiding "
     "releases again",
     "MODEL_SHOW_COALESCE_S = 2.0",
     "MODEL_SHOW_COALESCE_S = 1800.0"),

    ("the list is fetched without the primary session's own key, which is "
     "not in the environment",
     '    return getattr(config, "api_key", None)\n',
     "    return None\n"),
]

MODELFRESH_MUTATIONS = [
    ("\"live\" goes back to meaning \"the cache has not aged out\", which was "
     "True in exactly the case that misled",
     "    return \"live\" if age <= MODEL_LIST_FRESH_S else \"cache\"",
     "    return \"live\""),

    ("a stale cached list is reported as the built-in fallback, so the picker "
     "cries wolf about a perfectly real list",
     "    if age is None:\n        return \"builtin\"",
     "    if age is not None:\n        return \"builtin\""),

    ("the freshness window widens to the cache TTL and the distinction "
     "collapses",
     "MODEL_LIST_FRESH_S = 60.0",
     "MODEL_LIST_FRESH_S = 3600.0"),

    ("a clock that moved backwards renders as \"fetched -3 minutes ago\"",
     "    return max(0.0, time.monotonic() - _model_cache_at)",
     "    return time.monotonic() - _model_cache_at"),

    ("a never-fetched list reports an age, so the picker shows the built-in "
     "list as though it had come from somewhere",
     "    if _model_cache is None:\n        return None\n"
     "    return max(0.0, time.monotonic() - _model_cache_at)",
     "    return max(0.0, time.monotonic() - _model_cache_at)"),

    ("a key given for the model list is ignored",
     '    api_key = (api_key or os.environ.get("ANTHROPIC_API_KEY", "")).strip()\n',
     '    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()\n'),
]


CLIPATH_MUTATIONS = [
    ("the override is ignored, so a model newer than the SDK's pinned CLI is "
     "refused again -- the reported bug, restored",
     '                kwargs["cli_path"] = cli_path\n',
     ""),

    ("a typo in the path makes the session unable to connect at all, instead "
     "of falling back to a CLI that at least works",
     "            if os.path.exists(cli_path):",
     "            if True:"),

    ("the bundled CLI is overridden with nothing when the option is unset, so "
     "the SDK's own resolution never runs",
     '        cli_path = getattr(self.config, "cli_path", None)\n'
     "        if cli_path:",
     '        cli_path = getattr(self.config, "cli_path", None)\n'
     "        if True:"),

    ("a missing binary is swallowed, so \"my new model is still refused\" "
     "comes with nothing to explain it",
     "                log.warning(\n"
     '                    "--cli-path %s does not exist — falling back to the "\n'
     '                    "bundled CLI; models newer than it will be refused",\n'
     "                    cli_path)",
     "                pass"),
]

CLIPATHCFG_MUTATIONS = [
    ("the hub's --cli-path never reaches a session",
     "        cli_path=os.path.abspath(args.cli_path) if args.cli_path else None,\n",
     ""),

    ("a relative --cli-path handed to a running hub is read against the hub's "
     "directory, not the one it was typed in",
     "        cli_path=os.path.abspath(args.cli_path) if args.cli_path else None,\n",
     "        cli_path=args.cli_path,\n"),

    ("the option help stops naming the error it solves, so nobody hitting "
     "that error can find it",
     '            "Agent SDK. The SDK pins a CLI version, so a model released after "\n'
     '            "that pin is rejected with \'does not support this model; version "',
     '            "Agent SDK. "\n'
     '            "\'"'),
]


RESUMEFAIL_MUTATIONS = [
    ("the requested resume is spent before the connect is known to have worked "
     "again, so a failed first attempt silently becomes a blank session -- the "
     "general hazard the report exposed",
     "        # Consumed at the bottom of this method, once the connect succeeds.\n",
     "        # Consumed at the bottom of this method, once the connect succeeds.\n"
     "        self._initial_resume_id = None\n"),

    ("a missing session is retried like a transient failure, ten times over "
     "several minutes of backoff",
     "                _unknown_session = _is_unknown_session_error(_why)",
     "                _unknown_session = False"),

    ("a missing session is recognised but still retried",
     "                if _unknown_session:\n                    _fatal = True\n",
     ""),

    ("the bogus id survives as the session id, so /rename looks for \"OS A\" "
     "on disk -- the reported symptom",
     "                        if state.session_id == requested:\n"
     "                            state.session_id = None\n",
     ""),

    ("the user is told nothing about which sessions do exist",
     '                                f"session\'s title. {listing} Open one of those "',
     '                                f"session\'s title. Open one of those "'),

    ("nothing is recognised as a missing session",
     '    "does not match any session title",\n'
     '    "requires a valid session id or session title",\n',
     ""),

    ("every connect failure is taken for a missing session, so a timeout gives "
     "up on a session the next attempt would have opened",
     "    return any(m in t for m in _UNKNOWN_SESSION_MARKERS)",
     "    return True"),

    ("after /clear the new session's first turn warns that prior context may "
     "not be loaded -- a false alarm on the one occasion a new session is the "
     "point",
     "            self.state.expected_resume_sid = None\n"
     "\n"
     "        # A resumed session whose CLI finishes a cut-off turn starts streaming",
     "\n"
     "        # A resumed session whose CLI finishes a cut-off turn starts streaming"),
]

RESUMELIST_MUTATIONS = [
    ("untitled sessions vanish from the listing",
     "    if untitled:\n        parts.append(f\"{untitled} untitled\")\n",
     ""),

    ("an empty directory is described as though it held sessions",
     "    if not sessions:\n"
     "        return \"There are no sessions in this directory to resume.\"\n",
     ""),

    ("the listing reads the hub's account instead of the session's, so a "
     "cross-account session's siblings are never shown",
     "    project = claude_projects_dir(config_dir) / _sanitize_cwd(resolved)",
     "    project = claude_projects_dir() / _sanitize_cwd(resolved)"),

    ("the newest sessions are no longer the ones shown",
     "    found.sort(key=lambda x: x[1], reverse=True)",
     "    found.sort(key=lambda x: x[1])"),
]

# The name other Claude sessions address this one by (ListAgents /
# SendMessage), and /rename reaching the live CLI.  tests/test_session_name.py.
#
# Not mutated, because equivalent: the explicit ``kind == "cli-command"``
# branches in _await_next_prompt and _between_turns' drain.  An unknown kind is
# already dropped by both loops, which then reach the same flush; the branches
# exist to say so, not to change what happens.
SESSIONNAME_MUTATIONS = [
    ("the name is never passed to the CLI, so every session keeps its auto "
     "name -- the reported 'still named os-f5'",
     '            kwargs["env"]["CLAUDE_CODE_SESSION_NAME"] = name\n',
     "            pass\n"),

    ("a name the hub inherited from whatever launched it reaches every "
     "unnamed session",
     '        os.environ.pop("CLAUDE_CODE_SESSION_NAME", None)\n',
     ""),

    ("a hub restart, which resumes through the initial resume id, brings the "
     "CLI up without its name",
     "        rid = resume_id or self._initial_resume_id\n        if rid:\n"
     "            return rid\n",
     "        rid = resume_id\n        if rid:\n            return rid\n"),

    ("connect never reads the title, so a restarted CLI is nameless",
     "        if target != self.state.human_title_sid:",
     "        if False:"),

    ("connect reads the title only when none is known, so a second session in "
     "the tab inherits the first one's name",
     "        if target != self.state.human_title_sid:",
     "        if self.state.human_title is None:"),

    ("every /model reconnect re-reads the transcript, and a rename made in "
     "this runtime is overwritten by what is on disk",
     "        if target != self.state.human_title_sid:",
     "        if True:"),

    ("a failed read of the title is never retried",
     "                # Left unmatched, so the next connect tries again.\n"
     "                self.state.human_title = None\n",
     "                self.state.human_title = None\n"
     "                self.state.human_title_sid = target\n"),

    ("the worker is not woken for a rename, so it waits for the next prompt",
     '            self.event_queue.put_nowait(("cli-command", ""))\n'
     "        except Exception:\n"
     '            log.debug("could not poke the worker for a CLI command",',
     "            pass\n"
     "        except Exception:\n"
     '            log.debug("could not poke the worker for a CLI command",'),

    ("the first of two renames wins",
     "        self._pending_cli_command = cmd\n        try:\n",
     "        self._pending_cli_command = self._pending_cli_command or cmd\n"
     "        try:\n"),

    ("a rename is dropped, not kept, when the CLI is not free for it",
     "        cmd = self._pending_cli_command\n        state = self.state\n",
     "        cmd, self._pending_cli_command = self._pending_cli_command, None\n"
     "        state = self.state\n"),

    ("a rename asked for while the last turn's end is handed on is dropped, "
     "and the older one sent",
     "        await self._flush_after_result()\n"
     "        # Read after that: a newer rename asked for meanwhile is the one to\n"
     "        # send.\n        cmd = self._pending_cli_command\n",
     "        cmd = self._pending_cli_command\n"
     "        await self._flush_after_result()\n"),

    ("a rename is sent into a running turn, where the CLI can absorb it",
     "        if (self.client is None or state.busy or state.connecting\n",
     "        if (self.client is None or state.connecting\n"),

    ("a rename is sent into a connect in progress",
     "        if (self.client is None or state.busy or state.connecting\n",
     "        if (self.client is None or state.busy\n"),

    ("a rename is sent while the stream is already claimed",
     "                or self.turn_active.is_set() or self._transport_dead\n",
     "                or self._transport_dead\n"),

    ("a rename is written to a CLI already known to be dead",
     "                or self.turn_active.is_set() or self._transport_dead\n",
     "                or self.turn_active.is_set()\n"),

    ("a rename is sent into a turn the CLI has announced but not yet shown "
     "output for -- a background task's notification waking the model",
     "                or self.turn_active.is_set() or self._transport_dead\n"
     '                or self._cli_working() or cmd is None):\n',
     "                or self.turn_active.is_set() or self._transport_dead\n"
     "                or cmd is None):\n"),

    ("the CLI's own report that it started a turn is ignored",
     "        was_inferred = self._cli_idle_inferred\n        self._set_cli_state(value)\n",
     "        was_inferred = self._cli_idle_inferred\n"),

    ("the CLI going idle does not wake a worker that deferred a rename, which "
     "then waits for the next prompt",
     "        if self._pending_cli_command is not None:\n"
     "            try:\n"
     '                self.event_queue.put_nowait(("cli-command", ""))\n'
     "            except Exception as exc:\n"
     '                log.warning("ghost-turn CLI-command poke failed: %r", exc)\n',
     "        if False:\n"
     "            pass\n"),

    ("the CLI's own idle in the exchange is not acted on: the stream is"
     " held for the whole wait, and the command never sent again",
     "                    if word == \"idle\" and ran:\n",
     "                    if False:\n"),

    ("an idle in the exchange before the CLI took the command up is"
     " taken for its loss, and the command sent again",
     "                    if word == \"idle\" and ran:\n",
     "                    if word == \"idle\":\n"),

    ("the CLI's idle that ends the exchange is dropped: the command it lost"
     " is not sent again",
     "                        handed.append(msg)\n"
     "                        break\n"
     "                    # init (which carries",
     "                        break\n"
     "                    # init (which carries"),

    ("the CLI's idle that ends the exchange is acted on after what came after"
     " it: the turn a task's end starts is closed by it, unrung",
     "                        handed.append(msg)\n"
     "                        break\n"
     "                    # init (which carries",
     "                        self.turn_msg_queue.put_nowait(msg)\n"
     "                        break\n"
     "                    # init (which carries"),

    ("the stream is not claimed, so the CLI's reply renders as a ghost turn",
     "        self.turn_active.set()\n        dispatcher_died = False\n",
     "        dispatcher_died = False\n"),

    ("the stream is never released, so the next ghost turn's output goes to a "
     "queue nobody reads",
     "        self._after_result = handed + (self._after_result or [])\n"
     "        self.turn_active.clear()\n        return died\n",
     "        self._after_result = handed + (self._after_result or [])\n"
     "        return died\n"),

    ("the CLI's own reply is taken for the model and rendered as a turn",
     '                or getattr(msg, "model", None) != self._CLI_SYNTHETIC_MODEL\n',
     '                or getattr(msg, "model", None) != "never"\n'),

    ("the model's words are taken for the CLI's: a turn that got to the CLI "
     "first is swallowed as the reply, and words of the model's that read "
     "like an answer owed are taken for it",
     '                or getattr(msg, "model", None) != self._CLI_SYNTHETIC_MODEL\n',
     ""),

    ("the CLI's notice of an error, in a turn that got there first, is taken "
     "for the reply, and the answer after the turn drawn",
     '                or getattr(msg, "error", None) is not None):\n',
     "                or False):\n"),

    ("a turn that got there first and showed nothing is taken for the "
     "command's answer, and the answer after it drawn",
     "                if handed and isinstance(msg, ResultMessage) and not msg.is_error:\n",
     "                if isinstance(msg, ResultMessage):\n"),

    ("a notice that says no error is taken for the reply though its result "
     "reports one: swallowed, and the answer after drawn",
     "                if handed and isinstance(msg, ResultMessage) and not msg.is_error:\n",
     "                if handed and isinstance(msg, ResultMessage):\n"),

    ("the reply the exchange took is handed over as well, and a reply worded"
     " otherwise drawn",
     "                    handed.clear()\n"
     "                    break\n",
     "                    break\n"),

    ("the CLI's words before a turn that went on are dropped, and the notice"
     " the turn opened with is never drawn",
     "                handed.append(msg)\n"
     "                break\n",
     "                handed[:] = [msg]\n"
     "                break\n"),

    ("words of the CLI's own whose result is later than the wait are kept, "
     "and a notice among them is never drawn",
     "            timed_out = True\n",
     "            timed_out = True\n"
     "            handed.clear()\n"),

    ("the CLI's news before the answer is taken for a turn that got there "
     "first, and the answer then known only by its words",
     "                if not isinstance(msg, (AssistantMessage, UserMessage, ResultMessage)):\n"
     "                    # The CLI's news, which is no turn: a RateLimitEvent.\n"
     "                    self._handle_unknown_message(msg)\n"
     "                    continue\n",
     ""),

    ("in the exchange the reply is known by its words, so one worded "
     "otherwise is drawn",
     "                if self._cli_said(msg) is not None:\n",
     '                if (self._cli_said(msg) or "").startswith(self._CLI_RENAMED):\n'),

    ("only the first message of a colliding turn is rendered; what was queued "
     "behind it, or as the exchange's wait ran out, is left for the next "
     "claim to drop",
     "        died = False\n"
     "        while not self.turn_msg_queue.empty():\n",
     "        died = False\n"
     "        while False:\n"),

    ("a CLI that dies during the exchange is never reconnected",
     '            self.event_queue.put_nowait(("connect", _CONNECT_TRANSPORT_DEAD))\n'
     "\n    def _hand_over_the_stream(",
     "            pass\n"
     "\n    def _hand_over_the_stream("),

    ("a CLI that dies while the exchange hands over the stream is never "
     "reconnected",
     "            if msg is DISPATCHER_DEAD:\n                died = True\n"
     "                break\n",
     "            if msg is DISPATCHER_DEAD:\n                break\n"),

    ("a CLI whose death the exchange finds queued as it lets go of the "
     "stream is never reconnected",
     "            if self._hand_over_the_stream(handed):\n"
     "                dispatcher_died = True\n",
     "            self._hand_over_the_stream(handed)\n"),

    ("what came after a result among what is handed over goes before it",
     "        self._after_result = handed + (self._after_result or [])\n",
     "        self._after_result = (self._after_result or []) + handed\n"),

    ("what came after a result among what is handed over is lost",
     "        self._after_result = handed + (self._after_result or [])\n",
     "        self._after_result = handed\n"),

    ("what a turn that got there first sent is handed on one by one, beside "
     "the dispatcher: the rest of the turn overtakes it -- the known issue of "
     "2026-12-15",
     "        self._after_result = handed + (self._after_result or [])\n"
     "        self.turn_active.clear()\n        return died\n",
     "        self.turn_active.clear()\n\n"
     "        async def _one_by_one():\n"
     "            for m in handed:\n"
     "                await self._handle_async_message(m)\n"
     "        self._side_tasks.add(asyncio.ensure_future(_one_by_one()))\n"
     "        return died\n"),

    ("the CLI's answer after a turn that got there first is drawn as the "
     "model's, in a turn of its own",
     "            if self._take_late_cli_answer(msg):\n"
     "                await self._withdraw_ghost_turn()\n"
     "                return\n",
     ""),

    ("the turn the answer's init began is not taken back: it stays open "
     "until the answer's result, which books it",
     "            if self._take_late_cli_answer(msg):\n"
     "                await self._withdraw_ghost_turn()\n"
     "                return\n",
     "            if self._take_late_cli_answer(msg):\n"
     "                return\n"),

    ("the turn taken back still shows working until the answer's result",
     "            self._arm_bg_done_bell()\n"
     "        await self._broadcast_status()\n",
     "            self._arm_bg_done_bell()\n"),

    ("the turn taken back is not closed: it shows working, and a prompt "
     "waits for its end, which never comes",
     "        elapsed = self._close_ghost_turn()\n"
     "        log.info(\"ghost turn withdrawn",
     "        elapsed = 0.0\n"
     "        log.info(\"ghost turn withdrawn"),

    ("the turn taken back does not give back the bg-done ring its init "
     "withdrew",
     "        if took.bell:\n"
     "            self._arm_bg_done_bell()\n",
     ""),

    ("a bg-done ring withdrawn is not said to have been pending, so a turn "
     "taken back has none to give back",
     "        task.cancel()\n"
     "        return True\n",
     "        task.cancel()\n"
     "        return False\n"),

    ("the turn taken back does not give back the turn_end a compaction left",
     "        if took.compact_turn_end is not None:\n"
     "            state.pending_compact_turn_end = took.compact_turn_end\n"
     "            self._schedule_compact_turn_end_flush()\n",
     ""),

    ("the turn_end a turn taken back gives back waits for a prompt: its "
     "timer is not armed again",
     "            state.pending_compact_turn_end = took.compact_turn_end\n"
     "            self._schedule_compact_turn_end_flush()\n",
     "            state.pending_compact_turn_end = took.compact_turn_end\n"),

    ("the turn_end a ghost turn claims is not returned, so a turn taken back "
     "has none to give back",
     "        self._cancel_compact_turn_end_timer()\n"
     "        return pend\n",
     "        self._cancel_compact_turn_end_timer()\n"
     "        return None\n"),

    ("an answer amid a turn that has shown something takes the turn back, "
     "unbooked, its result then read as no turn's",
     "        took = self._ghost_unshown\n"
     "        if took is None:\n",
     "        took = self._ghost_unshown or GhostStart(None, False)\n"
     "        if False:\n"),

    ("a turn its init began is taken for unshown after it shows something",
     "            if not at_init:\n"
     "                # It shows something: a turn, whatever its init began.\n"
     "                self._ghost_unshown = None\n",
     ""),

    ("a turn its output began is taken for unshown, and an answer amid it "
     "takes it back",
     "        self._ghost_unshown = took if at_init else None\n",
     "        self._ghost_unshown = took\n"),

    ("an init while the CLI owes an answer opens no turn: a turn of the "
     "model's looks idle until it shows",
     "                await self._begin_ghost_turn_if_needed(\n"
     "                    cause=\"the CLI started a turn of its own\", at_init=True)\n",
     "                if self._cli_command_owed is None:\n"
     "                    await self._begin_ghost_turn_if_needed(\n"
     "                        cause=\"the CLI started a turn of its own\", at_init=True)\n"),

    ("a turn of the model's while an answer is owed is taken for the "
     "answer's loss: the command is sent again and the answer after drawn",
     "            return True\n"
     "        # This ghost turn IS",
     "            return True\n"
     "        if self._cli_command_owed is not None:\n"
     "            self._cli_answers_lost(\"a turn of the model's\")\n"
     "        # This ghost turn IS"),

    ("a command that met a turn is never sent again when the CLI drops it",
     "                self._cli_command_owed = text\n",
     "                pass\n"),

    ("a command lost again is sent a third time, and on and on",
     "            if sent and not answered and not (again or timed_out):\n",
     "            if sent and not answered and not timed_out:\n"),

    ("a command whose wait ran out, with nothing said, is sent again",
     "            if sent and not answered and not (again or timed_out):\n",
     "            if sent and not answered and not again:\n"),

    ("a command answered is owed still, and sent again when the CLI goes idle",
     "            if sent and not answered and not (again or timed_out):\n",
     "            if sent and not (again or timed_out):\n"),

    ("a command that never went out is owed an answer",
     "            if sent and not answered and not (again or timed_out):\n",
     "            if not answered and not (again or timed_out):\n"),

    ("an exchange that failed once the command was out owes nothing, and the "
     "command is never sent again",
     '            log.warning("CLI command %r failed", text, exc_info=True)\n',
     '            log.warning("CLI command %r failed", text, exc_info=True)\n'
     "            sent = False\n"),

    ("a command older than one sent since is sent again after it",
     "        # sent again.\n        self._cli_command_owed = None\n",
     "        # sent again.\n"),

    ("a rename asked for after one sent again is never sent again itself",
     "        self._queue_cli_command(CliCommand(text))\n",
     "        self._queue_cli_command(CliCommand(text, resent=True))\n"),

    ("a command sent again is not marked so, and is sent on and on",
     "            self._queue_cli_command(CliCommand(text, resent=True))\n",
     "            self._queue_cli_command(CliCommand(text))\n"),

    ("the CLI's other words of its own are taken for the answer",
     "        if said is None or not said.startswith(\n"
     "                (self._CLI_RENAMED, self._CLI_KEPT_NEWER)):\n",
     "        if said is None:\n"),

    ("an answer that kept the name a newer rename gave is drawn",
     "        if said is None or not said.startswith(\n"
     "                (self._CLI_RENAMED, self._CLI_KEPT_NEWER)):\n",
     "        if said is None or not said.startswith(self._CLI_RENAMED):\n"),

    ("an answer is taken only while one is owed: one in flight as /clear "
     "runs is drawn",
     "        said = self._cli_said(msg)\n"
     "        if said is None or not said.startswith(\n",
     "        said = self._cli_said(msg) if self._cli_command_owed else None\n"
     "        if said is None or not said.startswith(\n"),

    ("an answer taken does not settle the command it names, which is sent "
     "again",
     "        if owed is not None and self._cli_answer_settles(said, owed):\n"
     "            self._cli_command_owed = None\n",
     "        if owed is not None and self._cli_answer_settles(said, owed):\n"
     "            pass\n"),

    ("any answer settles the command owed, an older command's too: a newer "
     "one the CLI lost is never sent again",
     "        if owed is not None and self._cli_answer_settles(said, owed):\n",
     "        if owed is not None:\n"),

    ("an answer that kept a newer rename settles nothing: the command sent "
     "again undoes that rename",
     "        if said.startswith(cls._CLI_KEPT_NEWER):\n            return True\n",
     ""),

    ("an answer that names the name followed by the CLI's warnings settles "
     "nothing",
     "                or said.startswith(tuple(f\"{took}. {w}\"\n"
     "                                         for w in cls._CLI_RENAME_WARNINGS))\n",
     "                or False\n"),

    ("an answer that names a longer name settles the command for a shorter "
     "one",
     "        return (said == took\n",
     "        return (said.startswith(took)\n"),

    ("an answer that names a longer name beginning \"NAME. \" settles the "
     "command for NAME",
     "                or said.startswith(tuple(f\"{took}. {w}\"\n"
     "                                         for w in cls._CLI_RENAME_WARNINGS))\n",
     "                or said.startswith(took + \". \")\n"),

    ("an answer that names a longer name beginning \"NAME (\" settles the "
     "command for NAME",
     "        return (said == took\n",
     "        return (said == took or said.startswith(took + \" (\")\n"),

    ("an answer that names the name asked for, held by another session, "
     "settles nothing",
     "                or f'(\"{name}\" is held' in said)\n",
     "                or False)\n"),

    ("an answer owed that reaches a turn of ours is drawn as its reply, and "
     "its result ends the turn",
     "                elif self._take_late_cli_answer(msg):\n"
     "                    answer_results_due += 1\n"
     "                elif isinstance(msg, ResultMessage) and answer_results_due:\n"
     "                    answer_results_due -= 1\n"
     "                    self._reclaim_after_result()\n",
     ""),

    ("a turn of ours that read an owed answer's result never reads its own",
     "                    answer_results_due -= 1\n"
     "                    self._reclaim_after_result()\n",
     "                    answer_results_due -= 1\n"),

    ("the CLI's going idle owing an answer is not acted on: the command is "
     "never sent again",
     '                self._cli_answers_lost("the CLI went idle")\n',
     ""),

    ("a command the CLI dropped is sent again over a newer one",
     "        if self._pending_cli_command is None:\n"
     '            log.warning("%s without answering %r: sending it again", why, text)\n',
     "        if True:\n"
     '            log.warning("%s without answering %r: sending it again", why, text)\n'),

    ("once the CLI is idle, what it lost is owed still",
     "        text, self._cli_command_owed = self._cli_command_owed, None\n",
     "        text = self._cli_command_owed\n"),

    ("a new CLI is taken to owe the old one's command",
     "        self._forget_cli_state()\n        self._cli_command_owed = None\n",
     "        self._forget_cli_state()\n"),

    ("/clear leaves the command owed, and the old CLI's idle puts back the "
     "rename /clear dropped",
     "        self._pending_cli_command = None\n        self._cli_command_owed = None\n",
     "        self._pending_cli_command = None\n"),

    ("a turn's read of the title undoes a /rename made while it read",
     "        if state.session_title_gen == gen and state.session_title == shown:\n"
     "            state.session_title = title\n",
     "        state.session_title = title\n"),

    ("a rename and one back while a turn's read runs are undone by it",
     "        if state.session_title_gen == gen and state.session_title == shown:\n",
     "        if state.session_title == shown:\n"),

    ("an idle, parked worker never runs the rename",
     "            await self._run_pending_cli_command()\n"
     "            kind, payload = await self.event_queue.get()\n",
     "            kind, payload = await self.event_queue.get()\n"),

    ("a rename typed during a turn waits behind the next queued prompt",
     "        # is not a turn, so it goes before anything that starts one.\n"
     "        await self._run_pending_cli_command()\n",
     "        # is not a turn, so it goes before anything that starts one.\n"),

    ("the end of a ghost turn does not wake the worker for a waiting rename",
     "        if self._pending_cli_command is not None:\n            try:\n"
     '                self.event_queue.put_nowait(("cli-command", ""))\n'
     "            except Exception as exc:\n"
     '                log.warning("ghost-turn CLI-command poke failed',
     "        if False:\n            try:\n"
     '                self.event_queue.put_nowait(("cli-command", ""))\n'
     "            except Exception as exc:\n"
     '                log.warning("ghost-turn CLI-command poke failed'),

    ("/clear keeps a waiting rename, which then names the new session",
     "        # still known by its words (_take_late_cli_answer).\n"
     "        self._pending_cli_command = None\n",
     "        # still known by its words (_take_late_cli_answer).\n"),
]

SESSIONNAME_CMD_MUTATIONS = [
    ("a title a command set is not counted: a rename and one back while a "
     "turn's read runs are undone by it",
     '        if "session_title" in result.state_writes:\n'
     "            state.session_title_gen += 1\n",
     ""),

    ("/rename sets only the title; the live CLI is never told",
     "        forward_to_sdk=True,\n"
     '        forward_payload=f"/rename {new_title}",\n'
     "        state_writes=titled,\n    )\n",
     "        state_writes=titled,\n    )\n"),

    ("/rename before the first turn is not handed to the CLI already running",
     "            forward_to_sdk=True,\n"
     '            forward_payload=f"/rename {new_title}",\n'
     "            state_writes=stash,\n        )\n    try:\n",
     "            state_writes=stash,\n        )\n    try:\n"),

    ("the new title is not recorded as the name, so the next reconnect drops it",
     '    titled = {"session_title": new_title, "human_title": new_title,\n'
     '              "human_title_sid": sid}\n',
     '    titled = {"session_title": new_title,\n'
     '              "human_title_sid": sid}\n'),

    ("the new title is not tied to its session, so the next reconnect re-reads "
     "the transcript over it",
     '    titled = {"session_title": new_title, "human_title": new_title,\n'
     '              "human_title_sid": sid}\n',
     '    titled = {"session_title": new_title, "human_title": new_title}\n'),

    ("a rename during a turn claims to have taken effect already",
     '    when = " once the current turn ends" if state.busy else ""',
     '    when = ""'),

    ("the reply does not say the name is now an address",
     'f"(other sessions will address it by this name{when})"',
     'f"({when})"'),
]

SESSIONNAME_SERVER_MUTATIONS = [
    ("/rename goes through the prompt path: echoed, queued, mergeable into "
     "the next prompt, and run as a turn",
     '                if kind == "rename":\n'
     "                    await _forward_cli_command(rt, result.forward_payload)",
     "                if False:\n"
     "                    await _forward_cli_command(rt, result.forward_payload)"),

    ("a session with no CLI is poked anyway",
     '    if st is None or br is None or getattr(br, "client", None) is None:\n'
     "        return\n"
     '    if getattr(st, "connect_blocked_msg", None):\n',
     "    if st is None or br is None:\n"
     "        return\n"
     '    if getattr(st, "connect_blocked_msg", None):\n'),

    ("a session blocked on a duplicate is poked anyway",
     '    if getattr(st, "connect_blocked_msg", None):\n'
     "        return\n"
     "    br.request_cli_command(text)",
     "    br.request_cli_command(text)"),

    ("a launch that joins a running hub drops --cli-path",
     '        "cli_path": cfg.cli_path,\n',
     ""),

    ("the hand-over leaves --cli-path off the wire",
     '        "cli_path": cli_path,\n        "agent_name": agent_name,\n',
     '        "agent_name": agent_name,\n'),

    ("the hub opens the session on its own CLI, not the one asked for",
     "                                   config_dir=config_dir, bell_on=bell_on,\n"
     "                                   cli_path=cli_path, agent_name=agent_name,\n",
     "                                   config_dir=config_dir, bell_on=bell_on,\n"
     "                                   agent_name=agent_name,\n"),
]

# /move stops the session it moves.  tests/test_move_stops_original.py.
#
# Not mutated: stopping the original *before* the copy rather than after -- an
# ordering, not a line that a string swap can move.  The test that pins it
# (test_it_is_stopped_before_the_copy_is_taken) is kept regardless.
MOVESTOP_MUTATIONS = [
    ("the original is never stopped -- the report: both versions running",
     "    await _teardown_runtime(\n        rt, force=True,\n"
     "        reason=f\"was moved {where}",
     "    if False: await _teardown_runtime(\n        rt, force=True,\n"
     "        reason=f\"was moved {where}"),

    ("the tab doing the move is sent to the lobby with the ones left behind",
     "    _detach_ws(ws, rt)\n",
     ""),

    ("a tab left on the original is told only that it was closed",
     "        viewer_message=(f\"That session was moved",
     "        viewer_message=None and (f\"That session was moved"),

    ("the copy is told the original may still be running",
     "\"forward from before this line. The original session was stopped \"",
     "\"forward from before this line. The original session may still be running \""),

    ("the user is not told what happened to the original",
     "    await send_to(ws, {\"type\": \"system_msg\", \"subtype\": \"info\",\n"
     "                       \"data\": {\"message\": \" \".join(said)}})\n",
     ""),

    ("queued prompts are left behind in the stopped original",
     "        new_rt.state.queued_prompts.extend(carry[\"queue\"])\n",
     "        pass\n"),

    ("the loop is left behind, and ends",
     "    loop_moved = _rearm_carried_wakeup(new_rt, carry[\"wakeup\"])\n",
     "    loop_moved = False\n"),

    ("the loop comes along but fires on the settle clock, not when it was due",
     "                float(rec.get(\"due_at\", 0)) - time.time())\n",
     "                0.0)\n"),

    ("a loop due mid-move fires while the copy's CLI is still connecting",
     "    delay = max(WAKEUP_RESTORE_SETTLE_S,\n",
     "    delay = max(1.0,\n"),

    ("the original keeps its queue file, so reopening it re-sends the prompts",
     "        await asyncio.to_thread(save_persisted_queue, cwd, [], sid, src_cfg)\n",
     ""),

    ("the queue is taken from the original even when the move then fails",
     "    return {\n        \"queue\": queue,\n",
     "    save_persisted_queue(cwd, [], sid, rt.config.config_dir)\n"
     "    return {\n        \"queue\": queue,\n"),

    ("a failed move reopens another account's session without its queue",
     "        if carry[\"queue\"] and q is not None and not q:\n"
     "            q.extend(carry[\"queue\"])\n",
     ""),

    ("a reopen that restored its own queue gets it twice",
     "        if carry[\"queue\"] and q is not None and not q:\n",
     "        if carry[\"queue\"] and q is not None:\n"),

    ("the explicit name is left behind",
     "            session_note=note, agent_name=carry[\"agent_name\"],\n",
     "            session_note=note, agent_name=None,\n"),

    ("the copy is never told which background tasks died",
     "    if carry[\"bg_tasks\"]:\n        await asyncio.to_thread(\n",
     "    if False:\n        await asyncio.to_thread(\n"),

    ("a copy that will not start leaves the user with nothing running",
     "        await _move_failed(f\"Couldn't start the moved session: {exc}\")\n",
     "        await send_to(ws, {\"type\": \"move_error\", \"message\": "
     "f\"Couldn't start the moved session: {exc}\"})\n"),

    ("a failed copy leaves the user with nothing running",
     "        await _move_failed(f\"Copy failed: {exc}\")\n",
     "        await send_to(ws, {\"type\": \"move_error\", \"message\": "
     "f\"Copy failed: {exc}\"})\n"),

    ("a tab whose original could not be reopened is left on the stopped session",
     "            # still showing -- and able to type into -- a stopped session.\n"
     "            await _enter_lobby(ws)\n",
     "            # still showing -- and able to type into -- a stopped session.\n"),

    ("the reopened original has lost its loop",
     "        _rearm_carried_wakeup(orig, carry[\"wakeup\"])\n",
     ""),
]

MOVESTOP_WAKEUP_MUTATIONS = [
    ("a recorded wakeup can never be read back, so no loop survives a move",
     "        return rec if rec is not None and self._valid(rec) else None\n",
     "        return None\n"),
]

# The record store under wakeup_store and limit_resume (record_store.py).
# tests/test_wakeup_store.py and tests/test_resume_after_limit.py.
RECSTORE_MUTATIONS = [
    ("a record is restored into whatever session shares its slot, running a "
     "turn in the wrong conversation",
     '            if self.path_for(rec["cwd"], rec["session_id"]).name != path.name:\n'
     "                continue\n",
     ""),

    ("one unreadable file costs every other session its schedule",
     "    try:\n        return read_json(path)\n    except OSError:\n        return None\n",
     "    return read_json(path)\n"),

    ("clearing a record does nothing, leaving one that runs the same turn "
     "again on the next start",
     "        try:\n            remove(self.path_for(cwd, session_id))\n"
     "        except OSError:\n            pass",
     "        pass"),

    ("a session whose id changed keeps its record under the old id, where "
     "nothing clears it and the next start acts on the old transcript",
     '        self.update({**rec, "session_id": new_id})\n        self.clear(cwd, old_id)\n',
     '        self.update({**rec, "session_id": new_id})\n'),
]

# The name other sessions address a session by (state.addressable_name).
# tests/test_session_name.py.
SESSIONNAME_STATE_MUTATIONS = [
    ("a blank title is passed as the name",
     '    return (agent_name or pending_rename or human_title or "").strip() or None',
     "    return (agent_name or pending_rename or human_title or None)"),

    ("a /rename made before the session existed never names the CLI",
     '    return (agent_name or pending_rename or human_title or "").strip() or None',
     '    return (agent_name or human_title or "").strip() or None'),

    ("a session's own --agent-name is not its address, so the two registries "
     "disagree about who it is",
     '    return (agent_name or pending_rename or human_title or "").strip() or None',
     '    return (pending_rename or human_title or "").strip() or None'),
]

# --resume-after-limit (design.md 6h).  tests/test_resume_after_limit.py.
LIMITRESUME_BRIDGE_MUTATIONS = [
    ("the record is not given the session's options",
     "            session_options={name: getattr(st, name) for name in SESSION_OPTIONS},\n",
     ""),

    ("the CLI's own limit message is taken for the model answering, wiping "
     "the rejection and its reset the moment they arrive",
     "        if self._is_synthetic(msg):\n            return False\n"
     "        self._note_limit_over()",
     "        self._note_limit_over()"),

    ("a synthetic error under a model's name ends the limit",
     '                or getattr(msg, "error", None) is not None)\n',
     "                or False)\n"),

    ("a resume the user interrupted counts as running back into the limit, "
     "and is sent again",
     "        if interrupted:\n            return\n        stop = self._stopped_by_limit()",
     "        stop = self._stopped_by_limit()"),

    ("giving up holds only until the next turn into the same limit",
     "        if reset == self._limit_gave_up_for:\n"
     "            return       # given up on this one; a later limit is resumed again\n",
     ""),

    ("a new session id leaves the limit record under the old one",
     "                limit_resume.rekey(self.config.cwd, old, sid)",
     "                pass"),

    ("a new session id leaves the wakeup record under the old one",
     "                rekey_wakeup(self.config.cwd, old, sid)",
     "                pass"),

    ("a tab attaching after a ghost turn is not told the resume is scheduled",
     "            self._remind_limit_notice()\n            return",
     "            return"),

    ("a session note goes in front of a resume, which then reads as typed",
     "        if prompt_text.startswith(limit_resume.PROMPT_PREFIX):",
     "        if False:"),

    ("the check on open can break a connect",
     "            try:\n                await self._limit_on_open(resume_sid, limit_stop)\n"
     "            except Exception:\n",
     "            if True:\n                await self._limit_on_open(resume_sid, limit_stop)\n"
     "            if False:\n"),

    ("an opened session's limit is never put on the State",
     "        if st.rate_limit_status != \"rejected\":\n            self._adopt_limit_stop(stop)",
     "        if False:\n            self._adopt_limit_stop(stop)"),

    ("a /login meanwhile drops the resume, leaving it half-cancelled",
     "            stop = self._limit_armed_stop\n",
     "            stop = self._stopped_by_limit()\n"),

    ("a reconnect puts back the limit a /login cleared",
     "        if sid == self._limit_open_checked:",
     "        if False:"),

    ("a session reopened between retries starts counting again",
     '            self._limit_attempts = int(rec.get("attempts") or 0)',
     "            self._limit_attempts = 0"),

    ("the hint names a reset already past",
     "        if self._limit_hinted_for == reset or reset <= time.time():",
     "        if self._limit_hinted_for == reset:"),

    ("a ghost turn the user interrupted arms a resume",
     "                self._ghost_interrupted = True\n",
     ""),

    ("a resume's own turn is not known for one, so a resume running back "
     "into its limit is never counted",
     "        is_resume = (isinstance(prompt_text, HubPrompt)\n",
     "        is_resume = False and (isinstance(prompt_text, HubPrompt)\n"),

    ("a resume is known by how its text begins, so the user's prompt that "
     "begins as one -- a merged queue -- counts as a resume's attempt",
     "        is_resume = (isinstance(prompt_text, HubPrompt)\n"
     "                     and prompt_text.origin == HubPrompt.LIMIT_RESUME)\n",
     "        is_resume = prompt_text.startswith(limit_resume.PROMPT_PREFIX)\n"),

    ("the resume is queued as the user's prompt, not the hub's",
     "            self.state.queued_prompts.append(resume)\n",
     "            self.state.queued_prompts.append(text)\n"),

    ("what was said of a prompt on its way is not heeded, so a resume moot, "
     "cancelled or cleared is sent anyway",
     "        return prompt.unwanted if isinstance(prompt, HubPrompt) else None\n",
     "        return None\n"),

    ("a fired wakeup's record goes as it is queued, so a hub that exits "
     "before it goes loses the loop",
     "        self._wakeup_kept_under = self.state.session_id\n"
     "        self.state.queued_prompts.append(HubPrompt(prompt, HubPrompt.WAKEUP))",
     "        clear_wakeup(self.config.cwd, self.state.session_id)\n"
     "        self.state.queued_prompts.append(HubPrompt(prompt, HubPrompt.WAKEUP))"),

    ("a turn of ours that lets go of what it held as the bridge stops "
     "erases its record, which the hub's exit was to keep",
     "        if self.stop_event.is_set():\n"
     "            return\n"
     "        cwd, sid = self.config.cwd, self.state.session_id\n",
     "        cwd, sid = self.config.cwd, self.state.session_id\n"),

    ("the queue pop hands out a prompt before it is taken, so leaving the "
     "queue erases its record",
     "        self._prompt_taken = state.queued_prompts[0]\n"
     "        prompt = state.queued_prompts.popleft()\n",
     "        prompt = state.queued_prompts.popleft()\n"
     "        self._prompt_taken = prompt\n"),

    ("a prompt taken out of the queue keeps its record, to be sent after a "
     "restart",
     "            state.queued_prompts.add_listener(self._records_follow_their_way)\n",
     ""),

    ("a prompt a turn of ours lets go of keeps its record",
     "            # Off its way, sent or not: its record goes, as nothing is\n"
     "            # awaited between this and the send.\n"
     "            self._records_follow_their_way()\n",
     ""),

    ("a resume judged unwanted on its way keeps its record, to be sent "
     "after a restart",
     "        wanted = [p for p in self._on_their_way(HubPrompt.LIMIT_RESUME)\n"
     "                  if p.unwanted is None]\n",
     "        wanted = list(self._on_their_way(HubPrompt.LIMIT_RESUME))\n"),

    ("a wakeup superseded on its way keeps its record, which then erases the "
     "next one's",
     "            if not any(p.unwanted is None\n"
     "                       for p in self._on_their_way(HubPrompt.WAKEUP)):\n",
     "            if not self._on_their_way(HubPrompt.WAKEUP):\n"),

    ("a resume wanted again on its way is not recorded again",
     "                self._save_limit_record(time.time(), wanted[0].resets_at)\n"
     "                self._limit_kept_under = sid\n",
     "                pass\n"),

    ("a resume's record stays under the id the conversation left at a trim",
     "        elif kept != sid:\n"
     "            limit_resume.rekey(cwd, kept, sid)\n"
     "            self._limit_kept_under = sid\n",
     "        elif kept != sid:\n"
     "            self._limit_kept_under = sid\n"),

    ("a wakeup's record stays under the id the conversation left at a trim",
     "                rekey_wakeup(cwd, kept, sid)\n"
     "                self._wakeup_kept_under = sid\n",
     "                self._wakeup_kept_under = sid\n"),

    ("an id the session takes leaves its records where they were",
     "        # And what is on its way: its record moves with the conversation,\n"
     "        # or goes with the one that ended (cleared by _new_conversation).\n"
     "        self._records_follow_their_way()\n",
     ""),

    ("a judgement leaves the records as they were",
     "            p.unwanted = why\n"
     "        self._records_follow_their_way()\n",
     "            p.unwanted = why\n"),

    ("a hub going down supersedes the wakeup on its way",
     "            clear_wakeup(self.config.cwd, self.state.session_id)\n"
     "            # A wakeup on its way is superseded as the pending one is: by a\n"
     "            # turn of ours starting, the loop armed again, stopped or ended.\n"
     "            self._judge(",
     "            clear_wakeup(self.config.cwd, self.state.session_id)\n"
     "        if True:\n"
     "            self._judge("),

    ("a session's stop leaves the wakeup on its way wanted, to be sent "
     "when the session is opened again",
     "            self._judge([p for p in self._on_their_way(HubPrompt.WAKEUP)\n"
     "                         if p.unwanted is None], \"superseded\")\n",
     ""),

    ("an interrupt puts off or cancels again what was judged unwanted "
     "already",
     "            if p.unwanted is not None:\n"
     "                continue\n"
     "            if p.origin == HubPrompt.LIMIT_RESUME:\n",
     "            if p.origin == HubPrompt.LIMIT_RESUME:\n"),

    ("whether a resume is on its way is not read from the queue, so one "
     "there is not known, nor one taken out of it",
     "        return [p for p in (*self.state.queued_prompts, taken)\n",
     "        return [p for p in (taken,)\n"),

    ("a resume a /clear left a turn of ours holding is still on its way, "
     "and holds back the new conversation's",
     "                if isinstance(p, HubPrompt) and p.unwanted != \"cleared\"\n",
     "                if isinstance(p, HubPrompt)\n"),

    ("what the hub queued for a conversation a /clear ended stays queued",
     "            if isinstance(queued[i], HubPrompt):\n"
     "                del queued[i]\n",
     "            if isinstance(queued[i], HubPrompt):\n"
     "                pass\n"),

    ("what the hub queued for a conversation a /clear ended is removed by "
     "its text, so a prompt of the user's in the same words goes instead",
     "                del queued[i]\n",
     "                queued.remove(queued[i])\n"),

    ("a prompt a turn of ours took for a conversation a /clear ended goes "
     "into the new one",
     "            self._prompt_taken.unwanted = \"cleared\"\n",
     "            pass\n"),

    ("a prompt a turn of ours takes is not on its way, so the model "
     "answering while the turn waits never makes it moot",
     "        self._prompt_taken = prompt_text\n",
     ""),

    ("a prompt the queue pop hands out is not on its way until its turn "
     "begins, so a resume can be armed beside it",
     "        self._prompt_taken = state.queued_prompts[0]\n",
     ""),

    ("a prompt let go of stays on its way",
     "        finally:\n            self._prompt_taken = None\n",
     "        finally:\n            pass\n"),

    ("a prompt already unwanted as it comes up has its turn's waits done "
     "for it",
     "            why = self._unwanted(prompt_text)\n            if why is None:\n",
     "            why = None\n            if why is None:\n"),

    ("the CLI is restarted for a compaction for a prompt that is not to go",
     "            if may_restart and self._unwanted(prompt_text) is None:\n",
     "            if may_restart:\n"),

    ("what the hub sends by itself is never shown",
     "            if isinstance(prompt_text, HubPrompt):\n"
     "                await self._broadcast_injected_prompt(prompt_text, during_turn=False)\n",
     ""),

    ("a resume's turn that ended leaves it running",
     "            self._limit_resume_running = False\n",
     ""),

    ("the worker takes a resume it did not send for a turn that ran",
     "                if ran is None:\n",
     "                if False:\n"),

    ("a resume goes to a CLI that says it is running a turn not yet shown",
     "            if self._cli_busy() or st.connecting or self.client is None:\n",
     "            if st.busy or st.connecting or self.client is None:\n"),

    ("a resume goes in the instant after a task's end, as the CLI may be "
     "beginning a turn for it",
     "                if not await self._wait_out_cli_turn_start():\n"
     "                    return\n",
     "                pass\n"),

    ("a resume due in the instant after a task's end is put off a minute "
     "for it, a deferral counted towards dropping it",
     "                if not await self._wait_out_cli_turn_start():\n"
     "                    return\n",
     "                if self._settle_left() > 0:\n"
     "                    self._limit_defers += 1\n"
     "                    await asyncio.sleep(limit_resume.DEFER_S)\n"
     "                    continue\n"),

    ("nor asked again after the read of the last prompt",
     "                    or self._cli_busy() or st.connecting:\n",
     "                    or st.busy or st.connecting:\n"),

    ("nor the instant after a task's end asked again after the read",
     "stop is None or self._settle_left() > 0 \\\n",
     "stop is None \\\n"),

    ("the model answering never makes a resume on its way moot",
     "        self._judge(self._on_their_way(HubPrompt.LIMIT_RESUME), \"moot\")\n",
     ""),

    ("the model answering makes moot only a resume still wanted, so on "
     "revives a cancelled one the session carried on past",
     "        self._judge(self._on_their_way(HubPrompt.LIMIT_RESUME), \"moot\")\n",
     "        self._judge([p for p in self._on_their_way(HubPrompt.LIMIT_RESUME)\n"
     "                     if p.unwanted is None], \"moot\")\n"),

    ("/resume-after-limit on while the resume runs arms a second one",
     "        if self._limit_task is None and not on_way and not self._limit_resume_running:\n",
     "        if self._limit_task is None and not on_way:\n"),

    ("a resume is armed while one is on its way, so two go back to back",
     "        if self._limit_resume_running or self._on_their_way(HubPrompt.LIMIT_RESUME):\n"
     "            return\n",
     "        if self._limit_resume_running:\n"
     "            return\n"),

    ("a resume is armed while one runs, beside it",
     "        if self._limit_resume_running or self._on_their_way(HubPrompt.LIMIT_RESUME):\n"
     "            return\n",
     "        if self._on_their_way(HubPrompt.LIMIT_RESUME):\n"
     "            return\n"),

    ("a moot resume dropped leaves a limit that came back meanwhile with "
     "no resume",
     "                \"carried on before it went out.\"))\n"
     "            await self._after_limit_turn()\n",
     "                \"carried on before it went out.\"))\n"),

    ("/resume-after-limit off leaves a resume on its way to go",
     "            self._judge(wanted, \"cancelled\")\n",
     ""),

    ("/resume-after-limit on does not send one cancelled on its way",
     "            self._judge(cancelled, None)\n",
     "            pass\n"),

    ("an interrupt leaves a resume on its way, to go straight after it",
     "                self._judge([p], \"cancelled\")\n"
     "                resume_cancelled = True\n",
     "                resume_cancelled = True\n"),

    ("an interrupt is not counted, so a turn it stopped that then failed "
     "arms a resume",
     "        self._interrupts += 1\n",
     ""),

    ("a resume whose turn failed is tried again by nothing",
     "        await self._after_limit_turn(\n"
     "            sent=resume, interrupted=",
     "        if False: await self._after_limit_turn(\n"
     "            sent=resume, interrupted="),

    ("the worker does not say which prompt failed, so a resume's failure is "
     "not counted as an attempt",
     "                    exc, next_prompt, interrupted=self._interrupts != interrupts)",
     "                    exc, interrupted=self._interrupts != interrupts)"),

    ("a failed turn is not told the user interrupted it, so one they "
     "stopped arms a resume",
     "interrupted=self._interrupts != interrupts)",
     "interrupted=False)"),

    ("a resume no longer wanted when its turn failed counts as a failed "
     "attempt",
     "                  and prompt.origin == HubPrompt.LIMIT_RESUME and why is None)\n",
     "                  and prompt.origin == HubPrompt.LIMIT_RESUME)\n"),

    ("a resume whose conversation ended before its turn failed arms another",
     "interrupted=interrupted or why in (\"cancelled\", \"cleared\"),",
     "interrupted=interrupted,"),

    ("the notice of a failed resume tried again says it ran into the limit",
     "failed=sent and failed)",
     "failed=False)"),

    ("taking a prompt the hub sent by itself for a turn clears the "
     "api-error flag only the user's message is to",
     "        if not isinstance(prompt, HubPrompt):\n"
     "            self.state.needs_user_attention = None\n",
     "        self.state.needs_user_attention = None\n"),

    ("only a resume leaves the api-error flag, not a loop's wakeup",
     "        if not isinstance(prompt, HubPrompt):\n"
     "            self.state.needs_user_attention = None\n",
     "        if not (isinstance(prompt, HubPrompt)\n"
     "                and prompt.origin == HubPrompt.LIMIT_RESUME):\n"
     "            self.state.needs_user_attention = None\n"),

    ("a prompt that begins as a resume leaves the api-error flag, though it "
     "is the user's (a merged queue)",
     "        if not isinstance(prompt, HubPrompt):\n"
     "            self.state.needs_user_attention = None\n",
     "        if not prompt.startswith(limit_resume.PROMPT_PREFIX):\n"
     "            self.state.needs_user_attention = None\n"),

    ("after a prompt a turn's end handed out and did not send, that turn's "
     "duties (its turn-done bell) are skipped",
     "            self._owed_after_turn = True\n",
     ""),

    ("the duties owed by a turn stay owed after a later turn has run",
     "        config = self.config\n        self._owed_after_turn = False\n",
     "        config = self.config\n"),

    ("a stopping bridge does the duties an unsent prompt owed",
     "        if self.stop_event.is_set():\n            return None\n"
     "        if self._owed_after_turn:",
     "        if self._owed_after_turn:"),

    ("the status says nothing is scheduled while a resume is on its way",
     "        if None in on_way:\n",
     "        if False:\n"),

    ("the status says nothing is scheduled while a resume runs",
     "        if self._limit_resume_running:\n"
     "            return f\"{said} The resume after the {limit} is running.\"",
     "        if False:\n"
     "            return f\"{said} The resume after the {limit} is running.\""),

    ("the status says nothing is scheduled while the resume on its way is "
     "cancelled, which on sends after all",
     "        if \"cancelled\" in on_way:\n",
     "        if False:\n"),

    ("the status offers on to schedule a resume while the one on its way is "
     "moot, which on then refuses",
     "        if \"moot\" in on_way:\n",
     "        if False:\n"),

    ("an old ghost interrupt outlives its turn and stops a later resume",
     "        # A new ghost turn is not one the user interrupted earlier: that one's\n"
     "        # result may never have arrived (the CLI died first).\n"
     "        self._ghost_interrupted = False\n",
     ""),

    ("the record keeps none of what the session runs on",
     "            settings=session_settings(st, cfg),\n",
     "            settings={},\n"),

    ("the check on open reads the record on the event loop, which waits out "
     "no refusal: a session reopened for its resume does not resume",
     "        rec = await asyncio.to_thread(limit_resume.load, self.config.cwd, sid)\n",
     "        rec = limit_resume.load(self.config.cwd, sid)\n"),
]

LIMITRESUME_SERVER_MUTATIONS = [
    ("a prompt the hub queued, sent from the queue panel, goes as the hub's "
     "rather than the user's",
     "    await _enqueue_prompt(rt, str(prompt))\n",
     "    await _enqueue_prompt(rt, prompt)\n"),

    ("a prompt the hub queued, sent from the queue panel during a turn, "
     "waits first as the hub's, to be dropped",
     "        st.queued_prompts.appendleft(str(prompt))\n",
     "        st.queued_prompts.appendleft(prompt)\n"),

    ("nor when it is first in line already",
     "            if isinstance(prompt, HubPrompt):\n"
     "                st.queued_prompts[0] = str(prompt)\n",
     "            if False:\n"
     "                st.queued_prompts[0] = str(prompt)\n"),

    ("the hub's start reads the records on the event loop, which waits out "
     "no refusal: a record held for a moment is never scheduled",
     "        records = await asyncio.to_thread(lambda: list(limit_resume.iter_records()))\n",
     "        records = list(limit_resume.iter_records())\n"),

    ("a due session's record is read again on the event loop: held for a "
     "moment, the session is never reopened",
     '            now_rec = await asyncio.to_thread(limit_resume.load, rec["cwd"], sid)\n',
     '            now_rec = limit_resume.load(rec["cwd"], sid)\n'),

    ("the idle teardown reads the record on the event loop: held for a "
     "moment, the session closed to wait is never reopened",
     "    rec = await asyncio.to_thread(limit_resume.load, cwd, sid) if cwd and sid else None\n",
     "    rec = limit_resume.load(cwd, sid) if cwd and sid else None\n"),

    ("a session reopened for its limit loses its own options",
     "                resume_after_limit=True,\n"
     "                session_options=_session_options(now_rec.get(\"session_options\")))\n",
     "                resume_after_limit=True)\n"),

    ("a reopen is not counted, so one that cannot connect is reopened by "
     "every idle teardown",
     "            limit_resume.note_reopened(now_rec)\n",
     ""),

    ("every session that comes due is reopened at once, with no cap",
     "            if len(headless) >= LIMIT_REOPEN_MAX_OPEN:",
     "            if False:"),

    ("a reopened session runs on the hub's CLI and bell",
     "                **{name: now_rec.get(name) for name in limit_resume.SETTINGS},\n",
     ""),

    ("a record from before the per-session store loses the model it kept",
     "                                 limit_resume.SETTINGS_BEFORE_THE_STORE\n"
     "                                 if now_rec.get(name)},\n",
     "                                 ()},\n"),

    ("a session that never connects is never closed",
     "        connecting = rt.idle_connecting_defers <= IDLE_CONNECTING_DEFERS",
     "        connecting = True"),

    ("a resume due in a moment is closed only to be reopened",
     "                and resume_at - time.time() < timeout)",
     "                and False)"),

    ("a launch that says nothing hands over 'off', overriding the hub",
     '        "resume_after_limit": (cfg.resume_after_limit\n'
     '                               if cfg.resume_after_limit_given else None),',
     '        "resume_after_limit": cfg.resume_after_limit,'),

    ("the hub takes a launch that said nothing for one that turned it off",
     "    if not isinstance(resume_after_limit, bool):\n        resume_after_limit = None",
     "    if not isinstance(resume_after_limit, bool):\n        resume_after_limit = False"),

    ("one record that cannot be scheduled stops the restore of the rest",
     "        try:\n            _schedule_limit_reopen(rec)\n        except Exception:",
     "        if True:\n            _schedule_limit_reopen(rec)\n        if False:"),

    ("sessions the user took over keep their places among the reopened",
     "            headless = [r for r in _limit_reopened if not runtimes[r].clients]",
     "            headless = list(_limit_reopened)"),
]

LIMITRESUME_COMMANDS_MUTATIONS = [
    ("a prompt the hub queued, sent by /queue send, goes as the hub's rather "
     "than the user's",
     "            forward_payload=str(prompt),\n",
     "            forward_payload=prompt,\n"),
]

LIMITRESUME_MODULE_MUTATIONS = [
    ("a record does not keep the session's options",
     "    fields[\"session_options\"] = {name: on for name, on in (session_options or {}).items()\n"
     "                                 if isinstance(on, bool)}\n",
     ""),

    ("when the session was stopped is taken from the last retry",
     "        found[\"hit_at\"] = at or found[\"hit_at\"]\n",
     "        found[\"hit_at\"] = found[\"hit_at\"] or at\n"),

    ("a record reopened again and again is never dropped",
     '    if int(rec.get("reopens") or 0) >= MAX_REOPENS:',
     "    if False:"),

    ("a /compact that ran into the limit gives no reset",
     "                report(at, reset_from_text(text, at) if at else None,",
     "                report(at, None,"),

    ("a reset read from text wins over the same limit's exact headers",
     '        same_window = (from_headers and not exact and kind == found["kind"]\n',
     "        same_window = (False\n"),

    ("an older limit's headers win over a later one named only in text",
     "                       and bool(reset) and reset > (text_at or 0))",
     "                       and bool(reset))"),

    ("a session note is repeated as part of the user's prompt",
     "        text = rest.strip() if sep else text",
     "        text = text"),

    ("the resume waits for extra usage's reset, which is billed",
     "    for ts in (resets_at, overage_resets_at):",
     "    for ts in (overage_resets_at, resets_at):"),

    ("a record whose counter is no number is taken as one, and stops the "
     "hub's restore",
     '            and _count(rec.get("reopens")) and _count(rec.get("attempts")))',
     "            and True)"),

    ("another error of the CLI's after the limit reads as the session moving on",
     '                if rec.get("isApiErrorMessage") \\\n'
     '                        or (rec.get("message") or {}).get("model") == "<synthetic>":\n'
     "                    continue          # the CLI's: a dropped connection, say\n",
     ""),

    ("a peer's message that set the work is passed over for an older prompt",
     '    if kind == "peer":',
     "    if False:"),

    ("a clock time already past today is taken as today's",
     "            if when_ <= base:\n                when_ += timedelta(days=1)\n",
     ""),
]

# What the CLI carries to the next message on resume is shown with it.
# tests/test_carried_notifications.py, tests/test_cut_off_turn.py.
CARRIED_MUTATIONS = [
    ("a resume never looks for what the CLI carried",
     "        self._carried_unseen = bool(resume_sid)\n",
     ""),

    ("the first prompt after opening is shown without what went with it",
     "            await self._show_carried(during_turn=True)\n",
     ""),

    ("a turn the CLI starts first never shows it",
     "        await self._show_carried(during_turn=False)\n        return True\n",
     "        return True\n"),

    ("it is shown again with every prompt",
     "        self._carried_unseen = False\n        for text in await asyncio.to_thread(self._read_carried):",
     "        for text in await asyncio.to_thread(self._read_carried):"),
]

CARRIED_HISTORY_MUTATIONS = [
    ("history drops it, as it dropped every task notification",
     "        if is_carried_notification(rec) and isinstance(msg, dict):",
     "        if False:"),

    ("one an earlier turn already took is shown as if it went with this one",
     '        if rec.get("type") == "assistant":\n            break\n'
     "        if is_carried_notification(rec):",
     "        if is_carried_notification(rec):"),
]

# /resume <id|title> from any tab, in any directory and account.
# tests/test_launch_resume.py.
RESUMEANYWHERE_MUTATIONS = [
    ("a tab on any session but the hub's own is told to use Sessions",
     'if kind in ("switch-cwd", "resume-pick") and rt is not _default_runtime:',
     'if kind in ("switch-cwd", "resume", "resume-pick") and rt is not _default_runtime:'),

    ("the hub's session switches in place to another account's session, "
     "which its CLI cannot resume",
     "    elif rt is _default_runtime and _same_path(account, tab_account):",
     "    elif rt is _default_runtime:"),

    ("the hub's own tab resumes in place a session another process holds",
     "        if await _held_elsewhere(ws, sid, account=account, cwd=found.cwd):\n"
     "            return\n        await say(\"info\", f\"Resuming {ref} ...\")",
     "        await say(\"info\", f\"Resuming {ref} ...\")"),

    ("where the session was found is said before the chat is cleared",
     "    if note:\n        await say(\"info\", note)\n",
     ""),

    ("resuming the session the tab is on opens it a second time",
     '    if sid == getattr(rt.state, "session_id", None):',
     "    if False:"),
]

# A background tab Chrome kills is asleep, not gone: its session is kept.
# tests/test_asleep_tab.py and tests/reconnect_on_show.test.js.
ASLEEP_SERVER_MUTATIONS = [
    ("a tab the browser put to sleep is never marked asleep -- the request",
     "    _asleep_ws.add(ws)\n    log.info(\"tab for %s was dropped in the background",
     "    log.info(\"tab for %s was dropped in the background"),

    ("any abnormal close counts: a tab killed as you look at it is kept too",
     "    if code in _DELIBERATE_CLOSES or ws not in _hidden_ws:",
     "    if code in _DELIBERATE_CLOSES:"),

    ("a background tab closed by hand is kept as if asleep",
     "    if code in _DELIBERATE_CLOSES or ws not in _hidden_ws:",
     "    if ws not in _hidden_ws:"),

    ("the page's own ws.close() counts as being killed",
     "_DELIBERATE_CLOSES = frozenset({1000, 1001})",
     "_DELIBERATE_CLOSES = frozenset({1001})"),

    ("the idle timer ignores an asleep tab",
     "              else departing in _mobile_ws or departing in _asleep_ws)",
     "              else departing in _mobile_ws)"),

    ("a disconnect is never classified",
     "        _note_how_it_ended(ws, getattr(exc, \"code\", None))",
     "        pass"),

    ("a socket the hub found gone first is never classified",
     "        _note_how_it_ended(ws, None)\n    finally:",
     "    finally:"),

    ("the hub never hears a tab go to the background",
     "        if msg.get(\"hidden\"):\n            _hidden_ws.add(ws)",
     "        if False:\n            _hidden_ws.add(ws)"),

    ("the hub never hears it come back",
     "        else:\n            _hidden_ws.discard(ws)\n        return True",
     "        else:\n            pass\n        return True"),

    ("a gone socket is left in the sets",
     "    _hidden_ws.discard(ws)\n    _asleep_ws.discard(ws)\n",
     ""),

    ("the hub never says it hears visibility, so no page sends it",
     "HUB_HEARS = [\"visibility\", \"leaving\", \"dismiss-finished\", \"agent-texts\", \"seen\"]\n",
     "HUB_HEARS = [\"leaving\", \"dismiss-finished\", \"agent-texts\", \"seen\"]\n"),
]

ASLEEP_APP_MUTATIONS = [
    ("an older hub is sent it, and answers in the chat",
     "    if (!_hubHears.includes('visibility')) return;\n",
     ""),

    ("the hub is not told when the tab goes to the background",
     "    _sendVisibility();\n    if (document.hidden) { _hiddenAt",
     "    if (document.hidden) { _hiddenAt"),

    ("a tab attaching in the background never says so",
     "      Panels.hubHears(_hubHears);\n      _sendVisibility();",
     "      Panels.hubHears(_hubHears);"),

    ("a new socket keeps what the last hub heard",
     "    _hubHears = [];                // until this socket's hub says otherwise\n",
     ""),

    ("the tab always says it is visible",
     "hidden: !!document.hidden }",
     "hidden: false }"),
]

# A tab whose socket drops resumes; it does not reload, and keeps its name.
# tests/test_resume_stream.py and tests/reconnect_on_show.test.js.
#
# Not mutated: replay_since's `seq < 0` guard and its caught-up `return []`
# (each is also covered by the check after it, so removing either changes
# nothing); document.wasDiscarded, which jsdom does not implement.
RESUME_RUNTIME_MUTATIONS = [
    ("nothing is numbered or kept, so every reconnect reloads",
     "        if out.type not in NOT_REPLAYED:\n            out = self._record(out.msg)",
     "        if False:\n            out = self._record(out.msg)"),

    ("a bell is replayed, ringing late",
     "                          \"session_list\", \"bell\"})",
     "                          \"session_list\"})"),

    ("what is said with nobody watching is not kept -- the tab that dropped",
     "        seq: int | None = None\n        if out.type not in NOT_REPLAYED:",
     "        if not self.clients:\n            return\n"
     "        seq: int | None = None\n        if out.type not in NOT_REPLAYED:"),

    ("the tab that sent a prompt loses its place, and is sent it again",
     "                if seq is not None:\n"
     "                    ws_channel.send(ws, {\"type\": \"seq\", \"seq\": seq})\n",
     ""),

    ("every message gets the same number",
     "        self.seq += 1\n",
     ""),

    ("what is kept is unbounded in size",
     "        while self._replay and (self._replay_bytes > REPLAY_MAX_BYTES\n",
     "        while self._replay and (False\n"),

    ("what is kept is unbounded in count",
     "                                or len(self._replay) > REPLAY_MAX_MESSAGES):",
     "                                or False):"),

    ("a dropped message's size is still counted, so everything goes",
     "            self._replay_bytes -= len(dropped.text)\n",
     ""),

    ("another runtime's stream is resumed -- a hub restart",
     "        if epoch != self.epoch or not isinstance(seq, int) or isinstance(seq, bool):",
     "        if not isinstance(seq, int) or isinstance(seq, bool):"),

    ("True is taken for position 1",
     "        if epoch != self.epoch or not isinstance(seq, int) or isinstance(seq, bool):",
     "        if epoch != self.epoch or not isinstance(seq, int):"),

    ("a position the stream never reached is resumed",
     "        if seq < 0 or seq > self.seq:\n            return None",
     "        if seq < 0:\n            return None"),

    ("a tab is resumed past messages that were dropped, skipping them",
     "        if seq + 1 < oldest:\n            return None\n",
     ""),
]

RESUME_SERVER_MUTATIONS = [
    ("a reconnect's position is never read",
     "    return rt.replay_since(epoch, position)",
     "    return None"),

    ("the hub never resumes",
     "            if missed is not None:\n                await _resume_ws(ws, target, missed)",
     "            if False:\n                await _resume_ws(ws, target, missed)"),

    ("a resumed tab is cleared anyway",
     "    ws_channel.send(ws, {\"type\": \"attached\", \"session\": rt.meta(),\n"
     "                         \"epoch\": rt.epoch, \"seq\": rt.seq, \"resumed\": True,",
     "    ws_channel.send(ws, {\"type\": \"clear_screen\"})\n"
     "    ws_channel.send(ws, {\"type\": \"attached\", \"session\": rt.meta(),\n"
     "                         \"epoch\": rt.epoch, \"seq\": rt.seq, \"resumed\": True,"),

    ("a resumed tab is not told what changed meanwhile",
     "    if state is not None and config is not None:\n"
     "        ws_channel.send(ws, _status_snapshot(state, config))\n",
     "    if False:\n"
     "        ws_channel.send(ws, _status_snapshot(state, config))\n"),

    ("a resumed tab is not sent what it missed",
     "    for msg in missed:\n        ws_channel.send(ws, msg)\n",
     ""),

    ("a resumed tab is not mapped to its session",
     "    _ws_runtime[ws] = rt\n    log.info(\"tab resumed",
     "    log.info(\"tab resumed"),

    ("a full attach does not say where in the stream the tab joins",
     "    await send_to(ws, {\"type\": \"attached\", \"session\": rt.meta(),\n"
     "                       \"epoch\": rt.epoch, \"seq\": rt.seq, \"hears\": HUB_HEARS})",
     "    await send_to(ws, {\"type\": \"attached\", \"session\": rt.meta(),\n"
     "                       \"hears\": HUB_HEARS})"),

    ("why a tab reconnected is never logged",
     "        _log_reconnect_reason(ws, requested_rid)\n",
     ""),

    ("a frozen page is logged as not frozen",
     "\"yes\" if q.get(\"frozen\") == \"1\" else \"no\")",
     "\"no\")"),
]

RESUME_APP_MUTATIONS = [
    ("a reconnect never asks to resume",
     "    if (rid && _stream && _stream.rid === rid) {\n      q.push(`resume=",
     "    if (false) {\n      q.push(`resume="),

    ("the tab never learns how far it got",
     "    if (type !== 'attached' && typeof msg.seq === 'number' && _stream",
     "    if (false && typeof msg.seq === 'number' && _stream"),

    ("the stream's position in attached is taken for a message shown",
     "    if (type !== 'attached' && typeof msg.seq === 'number' && _stream",
     "    if (typeof msg.seq === 'number' && _stream"),

    ("a seq marker reaches the chat",
     "    if (type === 'seq') return;\n",
     ""),

    ("a resumed attach jumps to the latest position, losing a replay cut short",
     "      if (!resumedHere) {",
     "      if (true) {"),

    ("a hub that numbers nothing is asked to resume anyway",
     "      _stream = (s.rid && msg.epoch)",
     "      _stream = (s.rid)"),

    ("why the socket dropped is never reported",
     "    if (_lastClose) {\n      q.push(`why=",
     "    if (false) {\n      q.push(`why="),

    ("a freeze goes unnoticed",
     "    document.addEventListener('freeze', () => { _frozen = true; });",
     "    document.addEventListener('freeze', () => {});"),

    ("a failed retry is reported instead of the loss",
     "      if (!_lastClose) {\n        _lastClose = {",
     "      if (true) {\n        _lastClose = {"),

    ("an old loss is reported after a good connection",
     "      _lastClose = null;\n      _frozen = false;\n",
     ""),

    ("how long it was hidden is not measured from when it hid",
     "    if (document.hidden) { _hiddenAt = Date.now(); return; }",
     "    if (document.hidden) { return; }"),

    ("a dropped socket's update is not marked as connection-only",
     "      Status.update({ busy_label: label, busy_class: 'reconnecting', connection: true });",
     "      Status.update({ busy_label: label, busy_class: 'reconnecting' });"),
]

RESUME_STATUS_MUTATIONS = [
    ("a dropped connection renames the tab -- the report",
     "    if (status.connection) return;\n",
     ""),

    ("the name is not kept for a reload",
     "        try {\n          sessionStorage.setItem(TITLE_KEY, JSON.stringify(",
     "        try {\n          if (false) sessionStorage.setItem(TITLE_KEY, JSON.stringify("),

    ("a reloaded tab still shows the page's own title",
     "        document.title = saved.title;\n",
     ""),

    ("a reloaded tab shows another session's name",
     "      if (saved && saved.title && rid && saved.rid === rid) {",
     "      if (saved && saved.title) {"),
]

# A prompt sent as the CLI starts a turn of its own.  tests/test_cli_queue_race.py
# and tests/peer_message.test.js.
CLIQUEUE_BRIDGE_MUTATIONS = [
    ("a queued prompt goes out the instant a turn ends -- the report",
     "        while True:\n"
     "            wait = self._settle_left()\n",
     "        return True\n        while True:\n"
     "            wait = self._settle_left()\n"),

    ("it waits, but goes into the turn the CLI started anyway",
     "        if self._held_by_a_turn():\n            return None\n"
     "        # Still on its way, now in the hands of the turn this hands it to --",
     "        # Still on its way, now in the hands of the turn this hands it to --"),

    ("a ghost turn's end does not start the settle",
     "        self._ghost_settled.set()\n        self._turn_ended_at = time.monotonic()\n"
     "        return elapsed\n",
     "        self._ghost_settled.set()\n        return elapsed\n"),

    ("our own turn's end does not start the settle",
     "            state.turn_started_at = None\n            self._turn_ended_at = time.monotonic()\n",
     "            state.turn_started_at = None\n"),

    ("a stopped bridge still sends the prompt",
     "            await asyncio.sleep(wait)\n"
     "            if self.stop_event.is_set():\n                return False\n",
     "            await asyncio.sleep(wait)\n"),

    ("a head put under edit during the settle is sent half-typed",
     "        if not state.queued_prompts or state.queue_editing_index == 0:\n"
     "            return None\n        if self._held_by_a_turn():\n            return None\n"
     "        # Still on its way, now in the hands of the turn this hands it to --",
     "        if self._held_by_a_turn():\n            return None\n"
     "        # Still on its way, now in the hands of the turn this hands it to --"),

    ("a peer's message is not recognised as one",
     "        if isinstance(origin, dict) and origin.get(\"kind\") == \"peer\":\n"
     "            return origin",
     "        if isinstance(origin, dict) and origin.get(\"kind\") == \"peer-no\":\n"
     "            return origin"),

    ("between turns, a peer's message is still dropped",
     "                await self._broadcast_peer_message(peer, msg, during_turn=False)\n",
     "                pass\n"),

    ("a peer's turn is shown but not marked running, so a prompt goes into it",
     "            if peer is not None:\n"
     "                if not await self._begin_ghost_turn_if_needed():\n"
     "                    return\n",
     "            if peer is not None:\n"),

    ("inside our turn, a peer's message is still dropped",
     "                        await self._broadcast_peer_message(peer, msg, during_turn=True)\n",
     "                        pass\n"),

    ("with no decoded body, an empty message is shown",
     "            content = getattr(msg, \"content\", None)\n"
     "            if isinstance(content, str):\n                body = content\n",
     "            content = getattr(msg, \"content\", None)\n"
     "            if isinstance(content, str):\n                body = \"\"\n"),

    ("a turn that ended on someone else's result says nothing",
     "                    await self._announce_if_not_our_turn(msg)\n",
     ""),

    ("our own turns are reported as someone else's",
     "        if not kind or kind == \"human\":\n            return\n",
     "        if not kind:\n            return\n"),

    ("the notice does not say who the turn was for",
     "            what = \"a message from \" + (origin.get(\"name\") or \"another session\")",
     "            what = \"a message from another session\""),
]

CLIQUEUE_HISTORY_MUTATIONS = [
    ("a peer's message is drawn in history as the user's own",
     "        if isinstance(origin, dict) and origin.get(\"kind\") == \"peer\" \\\n",
     "        if False and isinstance(origin, dict) \\\n"),

    ("history shows the raw envelope rather than the peer's words",
     "            body = origin.get(\"body\")\n            if not isinstance(body, str) or not body.strip():\n"
     "                body = content_text(msg.get(\"content\"))",
     "            body = None\n            if not isinstance(body, str) or not body.strip():\n"
     "                body = content_text(msg.get(\"content\"))"),

    ("a prompt passed to a running turn vanishes on reload -- the report",
     "            if isinstance(att, dict) and att.get(\"type\") == \"queued_command\" \\\n"
     "                    and att.get(\"commandMode\", \"prompt\") == \"prompt\" \\\n"
     "                    and isinstance(att.get(\"prompt\"), str) \\\n",
     "            if isinstance(att, dict) and att.get(\"type\") == \"queued_command-no\" \\\n"
     "                    and att.get(\"commandMode\", \"prompt\") == \"prompt\" \\\n"
     "                    and isinstance(att.get(\"prompt\"), str) \\\n"),

    ("one that was also a turn is shown twice",
     "                    and not (att.get(\"source_uuid\") in user_uuids):",
     "                    and True:"),

    ("a queued shell command is shown as a prompt",
     "                    and att.get(\"commandMode\", \"prompt\") == \"prompt\" \\\n",
     "                    and True \\\n"),

    ("nothing marks it as sent while the session was working",
     "                        \"mid_turn\": True,\n",
     ""),
]

CLIQUEUE_CHAT_MUTATIONS = [
    ("a live peer_message is not drawn at all",
     "      case 'peer_message':    _addPeerMessage(msg); break;\n",
     ""),

    ("a history peer_message is not drawn",
     "    } else if (type === 'peer_message') {\n      _addPeerMessage(m);\n",
     ""),

    ("the sender is not named",
     "      '\\u2709 From ' + ((msg && msg.name) || 'another session');",
     "      '\\u2709 From another session';"),

    ("a peer's text is rendered as markup",
     "    el.querySelector('.msg-content').textContent = body;",
     "    el.querySelector('.msg-content').innerHTML = body;"),

    ("an empty peer message draws an empty box",
     "    const body = (msg && msg.body) || '';\n    if (!body) return;\n",
     "    const body = (msg && msg.body) || '';\n"),

    ("activity is folded together across a peer's message",
     "          el.classList.contains('msg-peer') ||\n",
     ""),

    ("a mid-turn prompt loses its mark",
     "      _addUserMessage(m.content || m.text || '', false, m.mid_turn === true);",
     "      _addUserMessage(m.content || m.text || '', false, false);"),

    ("every prompt in history is marked mid-turn",
     "    const label = midTurn\n",
     "    const label = true\n"),
]

# The tab's icon shows the session's state.  tests/favicon.test.js.
FAVICON_MUTATIONS = [
    ("the dot is not the state's",
     "    const colour = _resolve(Util.stateColourVar(status));\n",
     "    const colour = _resolve('--indicator-idle');\n"),

    ("compacting has no colour when the theme gives none",
     "    '--indicator-compacting': '#e5e510',\n",
     ""),

    ("the theme is ignored: the dot is always the default colours",
     "    return COLOUR.test(v) ? v : FALLBACK[cssVar];",
     "    return FALLBACK[cssVar];"),

    ("anything a theme says is written into the SVG",
     "    return COLOUR.test(v) ? v : FALLBACK[cssVar];",
     "    return v || FALLBACK[cssVar];"),

    ("the dot is a small one again",
     "cx=\"32\" cy=\"32\" r=\"28\"",
     "cx=\"32\" cy=\"32\" r=\"8\""),

    ("a pale dot has no rim to stand out by",
     " stroke=\"#000\" stroke-opacity=\".35\" stroke-width=\"4\"",
     ""),

    ("the rim is drawn but cannot be seen",
     "stroke-opacity=\".35\"",
     "stroke-opacity=\"0\""),

    ("the icon is rewritten on every status snapshot",
     "    if (colour === _key) return;\n",
     ""),

    ("a new colour does not change the icon",
     "    _show(colour, 'data:image/svg+xml,'",
     "    _show('dot', 'data:image/svg+xml,'"),

    ("a tab with no session still shows a dot",
     "    if (_landing) return;\n",
     ""),

    ("landing leaves the last session's dot",
     "    if (_landing) _show(null, DEFAULT_HREF);",
     "    if (_landing) {}"),

    ("a tab that attaches again keeps the app's icon",
     "    _landing = !!on;",
     "    _landing = _landing || !!on;"),
]

# The colour each state is written in, shared by the status bar and the tab
# icon.  tests/favicon.test.js.
FAVICON_UTIL_MUTATIONS = [
    ("reconnecting is in connecting's colour, not its text's",
     "    reconnecting: '--system-warning',",
     "    reconnecting: '--indicator-connecting',"),

    ("connecting is in compacting's colour",
     "    connecting:   '--indicator-connecting',",
     "    connecting:   '--indicator-compacting',"),

    ("giving up is yellow, though its text is red",
     "    shutdown:     '--system-error',",
     "    shutdown:     '--system-warning',"),

    ("an error reads as idle",
     "    error:        '--system-error',\n",
     ""),

    ("working reads as idle",
     "    working:      '--indicator-working',\n",
     ""),

    ("compacting is green",
     "    compacting:   '--indicator-compacting',",
     "    compacting:   '--indicator-working',"),

]

# Util.restsIdle, which the tab's dot and the guard on closing it share:
# run against each one's tests (favicon-util, leaveguard-util).
RESTS_IDLE_MUTATIONS = [
    ("background tasks running rest idle",
     "      && !(s.bg_count > 0) && typeof s.wakeup_at !== 'number'\n",
     "      && typeof s.wakeup_at !== 'number'\n"),

    ("a loop scheduled rests idle",
     "      && !(s.bg_count > 0) && typeof s.wakeup_at !== 'number'\n",
     "      && !(s.bg_count > 0)\n"),

    ("a resume after a usage limit scheduled rests idle",
     "      && typeof s.limit_resume_at !== 'number';\n",
     "      ;\n"),
]
FAVICON_UTIL_MUTATIONS += RESTS_IDLE_MUTATIONS

# Util.stateColourVar: the colour of a session's dot, in the tab's icon and in
# the session list (favicon-util; lobbydot).
STATE_COLOUR_VAR_MUTATIONS = [
    ("the status bar's state is ignored",
     "    if (cls !== 'idle' && knowsState(cls)) return STATE_COLOUR_VARS[cls];\n",
     ""),

    ("purple takes precedence over green",
     "    if (cls !== 'idle' && knowsState(cls)) return STATE_COLOUR_VARS[cls];\n"
     "    return restsIdle({ ...s, busy_class: 'idle' }) ? '--indicator-idle' : '--indicator-bg-wait';\n",
     "    if (!restsIdle({ ...s, busy_class: 'idle' })) return '--indicator-bg-wait';\n"
     "    if (cls !== 'idle' && knowsState(cls)) return STATE_COLOUR_VARS[cls];\n"
     "    return '--indicator-idle';\n"),

    ("idle is not grey",
     "? '--indicator-idle' : '--indicator-bg-wait';\n",
     "? '--indicator-working' : '--indicator-bg-wait';\n"),

    ("a name every object has is a state it knows",
     "    return cls === 'idle' || Object.prototype.hasOwnProperty.call(STATE_COLOUR_VARS, cls);\n",
     "    return cls === 'idle' || cls in STATE_COLOUR_VARS;\n"),
]
FAVICON_UTIL_MUTATIONS += STATE_COLOUR_VAR_MUTATIONS + [
    # The tab's icon only: the session list hands stateColourVar no state it
    # does not know, having told it by busy first (lobby.js).
    ("a state it does not know is drawn in no colour",
     "    if (cls !== 'idle' && knowsState(cls)) return STATE_COLOUR_VARS[cls];\n",
     "    if (cls !== 'idle') return STATE_COLOUR_VARS[cls];\n"),

    ("a state it does not know is taken for work to come",
     "    return restsIdle({ ...s, busy_class: 'idle' }) ?",
     "    return restsIdle(s) ?"),
]

# The session list's dot is the tab's.  tests/lobby_running_card.test.js.
LOBBYDOT_MUTATIONS = [
    ("a card's dot is grey whatever its state -- the report",
     "    const dotStyle = colourVar ? ` style=\"background: var(${colourVar})\"` : '';\n",
     "    const dotStyle = '';\n"),

    ("a card's state is not read, only whether it is busy",
     "    const s = Util.knowsState(m.busy_class) ? m\n",
     "    const s = false ? m\n"),

    ("a state this page does not know is drawn as if known",
     "    const s = Util.knowsState(m.busy_class) ? m\n",
     "    const s = m.busy_class ? m\n"),

    ("a card whose state is not known reads as idle even working",
     "      : Object.assign({}, m, { busy_class: m.busy === true ? 'working' : 'idle' });\n",
     "      : Object.assign({}, m, { busy_class: 'idle' });\n"),

    ("the dot's tooltip says only working or idle",
     "    const dotTitle = known ? (m.busy_label || (m.busy === true ? 'working' : 'idle'))\n",
     "    const dotTitle = known ? (m.busy === true ? 'working' : 'idle')\n"),

    ("a dot in a state is named as if idle",
     "      : s.busy_class !== 'idle' ? s.busy_class\n",
     ""),

    ("a dot with work to come is called idle",
     "      : Util.restsIdle(s) ? 'idle' : 'waiting';\n",
     "      : 'idle';\n"),

    ("the unknown ring is filled with a state's colour",
     "    const colourVar = known ? Util.stateColourVar(s) : null;\n",
     "    const colourVar = Util.stateColourVar(s);\n"),

    ("closing a compacting card does not say its turn is lost",
     "    if (m.busy === true) card.setAttribute('data-busy', '1');\n",
     "    if (m.busy_class === 'working') card.setAttribute('data-busy', '1');\n"),

    ("nor that its background tasks stop",
     "    if (m.bg_count > 0) card.setAttribute('data-bg', String(m.bg_count));\n",
     ""),

    ("nor that its loop ends",
     "    if (typeof m.wakeup_at === 'number') card.setAttribute('data-loop', '1');\n",
     ""),

    ("nor that it will not resume after the usage limit",
     "    if (typeof m.limit_resume_at === 'number') card.setAttribute('data-resume', '1');\n",
     ""),
]

LOBBYDOT_RUNTIME_MUTATIONS = [
    ("a card does not say its state",
     "            live[\"busy_label\"], live[\"busy_class\"] = busy_state(st)[:2]\n",
     ""),

    ("nor its background tasks",
     "            live[\"bg_count\"] = len(st.background_tasks)\n",
     ""),

    ("nor its loop's wakeup",
     "            live[\"wakeup_at\"] = st.wakeup_at\n",
     ""),

    ("nor its resume after a usage limit",
     "            live[\"limit_resume_at\"] = st.limit_resume_at\n",
     ""),

    ("another hub's card is not asked for one of them",
     "LIVE_STATE_KEYS = (\"busy_class\", \"busy_label\", \"bg_count\", \"wakeup_at\", \"limit_resume_at\")\n",
     "LIVE_STATE_KEYS = (\"busy_class\", \"busy_label\", \"bg_count\", \"wakeup_at\")\n"),
]

LOBBYDOT_SERVER_MUTATIONS = [
    ("another hub's card drops the state that hub said",
     "        **{k: live.get(k) for k in LIVE_STATE_KEYS},\n",
     ""),
]

# The status bar writes each state in its colour.  The tab's dot shows
# bg-wait purple with or without the table's entry (Util.restsIdle), so the
# status bar's text is what needs it.  tests/reconnect_on_show.test.js.
STATE_COLOUR_TEXT_MUTATIONS = [
    ("an older hub's bg-wait reads as idle",
     "    'bg-wait':    '--indicator-bg-wait',\n",
     ""),
]

FAVICON_STATUS_MUTATIONS = [
    ("the status bar never tells the icon",
     "    if (typeof Favicon !== 'undefined') Favicon.update(status);\n",
     ""),
]

# --confirm-close: a tab asks before it closes on a session not resting idle.
# tests/leave_guard.test.js, reconnect_on_show.test.js, test_confirm_close.py.
LEAVEGUARD_MUTATIONS = [
    ("it asks without --confirm-close",
     "    if (!s || !s.confirm_close || s.busy_class === 'shutdown') return false;\n",
     "    if (!s || s.busy_class === 'shutdown') return false;\n"),

    ("it asks with the hub shut down, nothing left to watch",
     "    if (!s || !s.confirm_close || s.busy_class === 'shutdown') return false;\n",
     "    if (!s || !s.confirm_close) return false;\n"),

    ("it asks only browsers that read preventDefault",
     "    e.preventDefault();\n",
     ""),

    ("it asks only browsers that read returnValue",
     "    e.returnValue = '';\n",
     ""),

    ("the page's own navigation asks",
     "    if (_onPurpose || !wouldAsk()) return;\n",
     "    if (!wouldAsk()) return;\n"),

    ("an earlier navigation's mark ends a later one's early",
     "    clearTimeout(_onPurposeTimer);\n",
     ""),

    ("a navigation that did not happen leaves closing unguarded for good",
     "    _onPurposeTimer = setTimeout(() => { _onPurpose = false; }, 3000);\n",
     ""),

    ("a lobby tab asks for the session it had",
     "    if (on) _status = null;\n",
     ""),

    ("a tab the hub cannot reach forgets --confirm-close",
     "    _status = status.connection && _status ? { ..._status, ...status } : status;\n",
     "    _status = status;\n"),
]

LEAVEGUARD_UTIL_MUTATIONS = [
    ("any state rests idle",
     "    return (s.busy_class || 'idle') === 'idle'\n",
     "    return true\n"),
] + RESTS_IDLE_MUTATIONS

LEAVEGUARD_PAGE_STATUS_MUTATIONS = [
    ("the status bar does not tell it the session's state",
     "    if (typeof LeaveGuard !== 'undefined') LeaveGuard.update(status);\n",
     ""),
]

LEAVEGUARD_PAGE_LOBBY_MUTATIONS = [
    ("a tab that has no session any more is not told",
     "    if (typeof LeaveGuard !== 'undefined') LeaveGuard.setLanding(on);\n",
     ""),

    ("the page opening something in this very tab, by its name, asks",
     "    if (name && name === window.name) { _navigate(url); return; }\n",
     ""),

    ("the page opening something in its own tab asks",
     "    if (typeof LeaveGuard !== 'undefined') LeaveGuard.leavingOnPurpose();\n"
     "    if (url === null) location.reload();\n",
     "    if (url === null) location.reload();\n"),
]

LEAVEGUARD_PAGE_APP_MUTATIONS = [
    ("the hub sending the tab elsewhere asks",
     "      if (typeof LeaveGuard !== 'undefined') LeaveGuard.leavingOnPurpose();\n",
     ""),
]

LEAVEGUARD_SERVER_MUTATIONS = [
    ("a joining launch's flag is dropped",
     "        \"confirm_close\": cfg.confirm_close,\n",
     ""),

    ("the hub does not act on it",
     "    confirm_close = body.get(\"confirm_close\") is True\n",
     "    confirm_close = False\n"),

    ("a Restart drops it when a joining launch turned it on",
     "    if config is not None and config.confirm_close and \"--confirm-close\" not in child:\n",
     "    if False:\n"),

    ("a launch the hub refuses turns it on all the same",
     "    confirm_close = body.get(\"confirm_close\") is True\n",
     "    confirm_close = body.get(\"confirm_close\") is True\n"
     "    if confirm_close:\n        _turn_on_confirm_close()\n"),

    ("only sessions opened from now get it",
     "            _replace_runtime_config(rt, confirm_close=True)\n",
     "            pass\n"),

    ("the open sessions get it, not those opened from now",
     "        config = dataclasses.replace(config, confirm_close=True)\n",
     "        pass\n"),
]

LEAVEGUARD_STATE_MUTATIONS = [
    ("the tab is never told",
     "        \"confirm_close\": bool(getattr(config, \"confirm_close\", False)),\n",
     ""),

    ("nor of a resume after a usage limit",
     "        \"limit_resume_at\": state.limit_resume_at,\n",
     ""),
]

# Ctrl+Up recalls the session's own prompts.  tests/reconnect_on_show.test.js.
HISTORY_MUTATIONS = [
    ("a tab that switches session keeps the other's history",
     "    if (!carry) _promptHistory = [];\n",
     ""),

    ("a /move's copy starts with no history",
     "    if (!carry) _promptHistory = [];\n",
     "    _promptHistory = [];\n"),

    ("a session's stored history is never brought back",
     "    _promptHistory = _merged(_loadHistory(sid) || [], _promptHistory);\n",
     "    _promptHistory = _merged([], _promptHistory);\n"),

    ("what the tab held when the id came is lost",
     "    _promptHistory = _merged(_loadHistory(sid) || [], _promptHistory);\n",
     "    _promptHistory = _merged(_loadHistory(sid) || [], []);\n"),

    ("nothing is kept",
     "          localStorage.setItem(HISTORY_KEY(_sid), JSON.stringify(_promptHistory));\n",
     ""),

    ("another session opened in the same runtime keeps the last one's history",
     "    if (rid === _rid && !(sessionId && _sid && sessionId !== _sid)) return;\n",
     "    if (rid === _rid) return;\n"),

    ("a prompt another tab typed is not recalled here",
     "    if (_historyIndex === -1) _refreshHistory();\n",
     ""),

    ("a prompt typed here drops one another tab typed",
     "    _refreshHistory();\n    if (_append(text)) _saveHistory();\n",
     "    if (_append(text)) _saveHistory();\n"),

    ("a line the storage had no room for is lost on the next look",
     "    if (stored) _promptHistory = _merged(stored, _promptHistory);\n",
     "    if (stored) _promptHistory = stored;\n"),

    ("two tabs carrying a history over double it",
     "    for (const t of held) if (!out.includes(t)) out.push(t);\n",
     "    for (const t of held) out.push(t);\n"),

    ("storage full of something else is emptied of every history",
     "          if (!order.length || evicted >= MAX_EVICTIONS) throw e;\n",
     "          if (!order.length) throw e;\n"),

    ("histories pile up without bound",
     "      while (order.length >= MAX_SESSIONS) localStorage.removeItem(HISTORY_KEY(order.shift()));\n",
     ""),

    ("the most recently used goes first",
     "      order.push(_sid);\n",
     "      order.unshift(_sid);\n"),

]

HISTORY_STATUS_MUTATIONS = [
    ("the history is not told which session it is",
     "    if (typeof Commands !== 'undefined') Commands.setSessionId(status.session_id);\n",
     ""),
]

HISTORY_APP_MUTATIONS = [
    ("the history is not told the tab switched session",
     "      Commands.setRuntime(s.rid || null, { sessionId: s.session_id || null });\n",
     ""),

    ("nor which session the runtime holds now",
     "      Commands.setRuntime(s.rid || null, { sessionId: s.session_id || null });\n",
     "      Commands.setRuntime(s.rid || null);\n"),

    ("a /move drops the history",
     "      Commands.setRuntime(msg.rid || null, { carry: true });\n",
     ""),
]

# A session's path is shown whole in the session list.
# tests/lobby_running_card.test.js.
LOBBYPATH_MUTATIONS = [
    ("a path has nowhere to wrap but its spaces",
     "    return _esc(path).replace(/[\\\\/]/g, '$&<wbr>');\n",
     "    return _esc(path);\n"),

    ("a path written with / does not wrap after it",
     "    return _esc(path).replace(/[\\\\/]/g, '$&<wbr>');\n",
     "    return _esc(path).replace(/[\\\\]/g, '$&<wbr>');\n"),

    ("a path is markup",
     "    return _esc(path).replace(/[\\\\/]/g, '$&<wbr>');\n",
     "    return String(path).replace(/[\\\\/]/g, '$&<wbr>');\n"),

    ("a running session's path is not given its places to wrap",
     "      <div class=\"lobby-card-cwd\">${_pathHtml(m.cwd || '--')}</div>\n",
     "      <div class=\"lobby-card-cwd\">${_esc(m.cwd || '--')}</div>\n"),

    ("nor a recent session's",
     "      <div class=\"lobby-item-cwd\">${_pathHtml(s.cwd || '--')}</div>\n",
     "      <div class=\"lobby-item-cwd\">${_esc(s.cwd || '--')}</div>\n"),
]

FAVICON_LOBBY_MUTATIONS = [
    ("a tab whose session closed keeps its last light",
     "    if (typeof Favicon !== 'undefined') Favicon.setLanding(on);\n",
     ""),
]

# A loop survives the hub restarting; closing a session still ends it.
# tests/test_loops_survive_restart.py and tests/test_wakeup_store.py.
LOOPKEEP_BRIDGE_MUTATIONS = [
    ("every stop erases the loop again -- the bug: a restart ends every loop",
     "            self._cancel_wakeup(forget=not hub_exiting)\n",
     "            self._cancel_wakeup()\n"),

    ("the record is erased whatever forget says",
     "        if forget:\n            # Only the record this bridge armed",
     "        if True:\n            # Only the record this bridge armed"),

    ("stop() drops what it was told on the way to _shutdown",
     "        await asyncio.shield(self._shutdown(hub_exiting=hub_exiting,\n"
     "                                            idle_teardown=idle_teardown))\n",
     "        await asyncio.shield(self._shutdown(idle_teardown=idle_teardown))\n"),
]

LOOPKEEP_SERVER_MUTATIONS = [
    # Every hub exit -- the lobby's Shut down, its Restart, the no-tabs
    # auto-shutdown, Ctrl+C -- stops its sessions through one function
    # (_stop_sessions_for_exit), which settle-files checks each calls.
    ("a hub's exit erases every session's loop",
     "rt.bridge.stop(hub_exiting=True) for rt in stopping",
     "rt.bridge.stop() for rt in stopping"),

    ("closing a session from the lobby keeps its loop, so it comes back",
     "            await rt.bridge.stop(idle_teardown=idle)\n        except asyncio.CancelledError:",
     "            await rt.bridge.stop(hub_exiting=True, idle_teardown=idle)\n        except asyncio.CancelledError:"),

    ("/quit keeps the session's loop, so it comes back",
     "            await bridge.stop()\n"
     "            await send_to(ws, {\"type\": \"system_msg\", \"subtype\": \"shutdown\",",
     "            await bridge.stop(hub_exiting=True)\n"
     "            await send_to(ws, {\"type\": \"system_msg\", \"subtype\": \"shutdown\","),

    ("/cwd and /resume keep the session they leave's loop",
     "            await bridge.stop()\n        except Exception:",
     "            await bridge.stop(hub_exiting=True)\n        except Exception:"),
]

LOOPKEEP_RESTORE_MUTATIONS = [
    ("an already-open session's loop is dropped -- the primary's, every restart",
     "            await _rearm_live_wakeup(live_rt, rec)\n",
     ""),

    ("a loop the running session armed itself is overwritten by the old record",
     "    if getattr(getattr(rt, \"state\", None), \"wakeup_at\", None) is not None:\n",
     "    if False:\n"),

    ("an overdue loop in a running session fires before it settles",
     "        else WAKEUP_RESTORE_SETTLE_S\n"
     "    log.warning(\"wakeup restore: %s is already open as %s",
     "        else 0.0\n"
     "    log.warning(\"wakeup restore: %s is already open as %s"),

    ("a session that was already open is told it was reopened automatically",
     "    _rearm_restored_wakeup(rt, rec, delay, plan, reopened=False)\n",
     "    _rearm_restored_wakeup(rt, rec, delay, plan, reopened=True)\n"),

    ("every restored loop claims its session was reopened automatically",
     "    if reopened:\n        message +=",
     "    if True:\n        message +="),
]

# A backlog handed to a visible tab at once (a frozen background tab being
# shown): one scroll per frame, user scroll intent obeyed at once, and only a
# prompt typed here forcing the view down.  tests/hidden_window.test.js.
#
# Not mutated: the scrollbar mousedown.  jsdom has no offsetX, so no test here
# can press on a scrollbar.
SCROLLBURST_MUTATIONS = [
    ("a visible window scrolls once per message again -- the reported drip",
     "      if (typeof requestAnimationFrame === 'function') requestAnimationFrame(_scrollNow);\n",
     "      if (typeof requestAnimationFrame === 'function') _scrollNow();\n"),

    ("every call asks for a frame of its own",
     "    if (!_scrollFrame) {\n      _scrollFrame = true;\n",
     "    if (true) {\n      _scrollFrame = true;\n"),

    ("a scroll frame orphaned by hiding leaves the latch set, and the view "
     "never follows again",
     "      if (_scrollFrame) {\n        _scrollFrame = false;\n"
     "        _scrollPendingOnShow = true;\n      }\n",
     ""),

    ("a scroll owed by an orphaned frame is not made on show",
     "        _scrollFrame = false;\n        _scrollPendingOnShow = true;\n",
     "        _scrollFrame = false;\n"),

    ("wheeling up waits for the throttled check, and the backlog wins the race",
     "      if (e.deltaY < 0) _stopFollowing();\n",
     "      if (false) _stopFollowing();\n"),

    ("dragging the content down with a finger does not stop following",
     "      if (e.touches[0].clientY > _touchY + 8) _stopFollowing();\n",
     "      if (false) _stopFollowing();\n"),

    ("paging back with the keyboard does not stop following",
     "      if (e.key === 'PageUp' || e.key === 'ArrowUp' || e.key === 'Home') {\n",
     "      if (false) {\n"),

    ("every user message drags a reader back to the bottom -- the reported "
     "theft",
     "    if (local) _autoScroll = true;\n",
     "    _autoScroll = true;\n"),

    ("a prompt typed here is left out of view",
     "    if (local) _autoScroll = true;\n",
     ""),

    ("the local mark is dropped on the way in",
     "_addUserMessage(msg.content, msg.local === true)",
     "_addUserMessage(msg.content, false)"),
]

SCROLLBURST_APP_MUTATIONS = [
    ("the echo of a typed prompt is not marked as local, so it no longer "
     "brings the view down",
     "Chat.handleMessage({ type: 'user_message', content: msg.text, local: true });",
     "Chat.handleMessage({ type: 'user_message', content: msg.text });"),
]

# The status bar's timers count from when the state began.
# tests/reconnect_on_show.test.js and tests/test_status_busy_since.py.
STATUSTIMER_MUTATIONS = [
    ("the server's start is ignored, so each tab counts from when it looked",
     "    const start = sinceMs !== null ? sinceMs\n",
     "    const start = false ? sinceMs\n"),

    ("bg-wait shows each snapshot's own old clock -- the reported catch-up",
     "                  || (cls === 'bg-wait' && since !== null);\n",
     "                  || false;\n"),

    ("an older hub's bg-wait is timed from nothing and reads 0:00:00",
     "                  || (cls === 'bg-wait' && since !== null);\n",
     "                  || (cls === 'bg-wait');\n"),

    ("the label loses what it is counting",
     "    const pre = prefix || cls;\n",
     "    const pre = cls;\n"),

    ("a new turn, or a new task count, keeps the old clock",
     "    if (_localTimerClass === cls && _localTimerStart === start\n"
     "        && _localTimerPrefix === pre) return;\n",
     "    if (_localTimerClass === cls) return;\n"),

    ("the clock stops between snapshots",
     "    if (!_localTimerInterval) _localTimerInterval = setInterval(_renderLocalTimer, 1000);\n",
     ""),
]

BUSYSINCE_MUTATIONS = [
    ("the start jitters, so every snapshot differs and none is suppressed",
     "    busy_since = (round(time.time() - (time.monotonic() - since_mono))\n",
     "    busy_since = ((time.time() - (time.monotonic() - since_mono))\n"),

    ("a turn does not say when it began",
     '        busy_prefix, since_mono = "working", state.turn_started_at\n',
     '        busy_prefix, since_mono = "working", None\n'),

    ("bg-wait does not say when it began",
     "        since_mono = oldest\n",
     "        since_mono = None\n"),

    ("bg-wait loses its task count",
     '        busy_prefix = f"bg wait ({len(state.background_tasks)})"\n',
     '        busy_prefix = "bg wait"\n'),

    ("connecting does not say when it began",
     '        busy_prefix, since_mono = "connecting", state.connect_started_at\n',
     '        busy_prefix, since_mono = "connecting", None\n'),

    ("compacting does not say when it began",
     '        busy_prefix, since_mono = "compacting", state.cli_status_started_at\n',
     '        busy_prefix, since_mono = "compacting", None\n'),

    ("the start never reaches the status bar",
     '        "busy_since": busy_since,\n',
     '        "busy_since": None,\n'),
]

# The status bar's agent name.  tests/test_status_agent_name.py and, for the
# field itself, tests/reconnect_on_show.test.js.
STATUSAGENT_JS_MUTATIONS = [
    ("the agent field is never shown",
     "    const show = name !== '';\n",
     "    const show = false;\n"),

    ("a field is shown for a session whose name is not known yet",
     "    const show = name !== '';\n",
     "    const show = true;\n"),

    ("the field is shown without its label and separator",
     "      for (const el of [elAgent, elAgentSep, elAgentLabel]) {\n",
     "      for (const el of [elAgent]) {\n"),

    ("the name itself is never written into the field",
     "    _set(elAgent, 'textContent', name);\n",
     ""),

    ("the field is never updated at all",
     "    _updateAgent(status);\n",
     ""),

    ("the tooltip never gives the registry name",
     "      parts.push('In the orchestrator2 agent registry it is \"' + reg + '\".');\n",
     ""),

    ("the tooltip repeats a registry name that is the same",
     "    } else if (reg !== name) {\n",
     "    } else {\n"),

    ("a session outside the registry is not said to be",
     "    if (!reg) {\n",
     "    if (false) {\n"),

    ("a name given with --agent-name is not said to be",
     "    if (status.agent_name_given && status.agent_name_given === name) {\n",
     "    if (false) {\n"),
]

STATUSAGENT_MUTATIONS = [
    ("the CLI's registry file is never read",
     "            self.state.cli_name = await asyncio.to_thread(read)\n",
     "            pass\n"),

    ("the hub's account is read for a session in another account",
     '        path = (account_dir(getattr(self.config, "config_dir", None))\n',
     "        path = (account_dir(None)\n"),

    ("the file is re-read on every tick",
     "        if now - self._cli_name_read_at < self.CLI_NAME_REFRESH_S:\n"
     "            return\n",
     ""),

    ("a CLI that stopped keeps showing its old name",
     "        if pid is None:\n            self.state.cli_name = None\n"
     "            return\n",
     "        if pid is None:\n            return\n"),

    ("a blank name is shown as the name",
     "            return name.strip() or None\n",
     "            return name\n"),

    ("a name that is not text keeps the last one on screen",
     "            if not isinstance(name, str):\n                return None\n",
     ""),

    ("the registry identity never reaches the status bar",
     "        self.state.agent_registry_name = value\n",
     ""),
]

STATUSAGENT_STATE_MUTATIONS = [
    ("an unknown name is guessed from the title",
     '        "agent_name": state.cli_name,\n',
     '        "agent_name": state.cli_name or state.human_title,\n'),

    ("the registry identity is left out of the status",
     '        "agent_registry": state.agent_registry_name,\n',
     '        "agent_registry": None,\n'),

    ("whether the name was given with --agent-name is left out",
     '        "agent_name_given": state.agent_name,\n',
     '        "agent_name_given": None,\n'),
]

STATUSAGENT_SERVER_MUTATIONS = [
    ("the ticker never reads the name, so the field never appears",
     "            await rt.bridge.refresh_cli_name()\n",
     "            pass\n"),
]

# --resume <title> into a running hub, and two sessions sharing a name.
# tests/test_resume_by_title.py.
#
# Not mutated: the resolver call in the hub's own startup (lifespan).  Driving
# lifespan installs the process reaper and connects a real CLI; the call is one
# line, and what it calls is covered here directly.
RESUMETITLE_MUTATIONS = [
    ("part of a title counts as the title, so --resume 'Lane A' opens 'OS "
     "Lane A'",
     "            if t and t.strip().casefold() == want]\n",
     "            if t and want in t.strip().casefold()]\n"),

    ("the title has to be typed in the same case",
     '    want = (title or "").strip().casefold()\n',
     '    want = (title or "").strip()\n'),

    ("a title two sessions carry is resolved to one of them, silently",
     "    return matches[0][0] if len(matches) == 1 else ref\n",
     "    return matches[0][0] if matches else ref\n"),

    ("only the six newest sessions are searched",
     "    return [(sid, t) for sid, t in resumable_sessions(cwd, config_dir, limit=None)\n",
     "    return [(sid, t) for sid, t in resumable_sessions(cwd, config_dir)\n"),

    ("titles are never resolved -- the reported bug",
     "    matches = sessions_titled(ref, cwd, config_dir)\n"
     "    return matches[0][0] if len(matches) == 1 else ref\n",
     "    return ref\n"),
]

RESUMETITLE_SERVER_MUTATIONS = [
    ("a launch into a running hub keeps the title as the session id -- the "
     "reported bug",
     "    if resume:\n        resume = await asyncio.to_thread(\n"
     "            resolve_session_ref, resume, cwd or config.cwd, config_dir)\n",
     ""),

    ("the title is looked up in the hub's directory, not the launch's",
     "            resolve_session_ref, resume, cwd or config.cwd, config_dir)\n",
     "            resolve_session_ref, resume, config.cwd, config_dir)\n"),

    ("the title is looked up in the hub's account, not the launch's",
     "            resolve_session_ref, resume, cwd or config.cwd, config_dir)\n",
     "            resolve_session_ref, resume, cwd or config.cwd, None)\n"),
]

RESUMETITLE_BRIDGE_MUTATIONS = [
    ("a title several sessions carry is retried ten times as if transient",
     '    "requires a valid session id or session title",\n'
     "    _AMBIGUOUS_SESSION_MARKER,\n)",
     '    "requires a valid session id or session title",\n)'),

    ("a title several sessions carry is reported as no session at all",
     "                        if _AMBIGUOUS_SESSION_MARKER in (_why or \"\").lower():\n",
     "                        if False:\n"),

    ("a closing session deletes the registration another session now holds",
     "                lambda: agent_comms.deregister(ident, session_id=sid))\n",
     "                lambda: agent_comms.deregister(ident))\n"),

    ("a vanished registration is never restored, and the session goes on "
     "believing it is registered",
     "            if not alive:\n",
     "            if False:\n"),

    ("a vanished registration is re-resolved, and can come back under a "
     "different name",
     "                            self.agent_identity)\n"
     "                await self._republish_agent()\n",
     "                            self.agent_identity)\n"
     "                self.agent_identity = None\n"
     "                await self.register_agent()\n"),

    ("a second live session takes the name in silence",
     "        if how == \"explicit\":\n"
     "            await self._warn_if_name_in_use(ident)\n",
     ""),

    ("a session reconnecting is warned about itself",
     "        if held is None or held.session_id in (\"\", self.state.session_id or \"\"):\n",
     "        if held is None:\n"),

    ("a holder that stopped heartbeating long ago counts as live",
     "        if time.time() - held.heartbeat_at > agent_comms.AGENT_TTL:\n"
     "            return\n",
     ""),
]

# --agent-name names one session, not the hub.  tests/test_agent_name_per_session.py.
AGENTNAME_MUTATIONS = [
    ("the identity comes from the environment again, which every session in "
     "the hub shares",
     '        explicit = (self.state.agent_name or "").strip() or None\n',
     '        explicit = (self.state.agent_name or os.environ.get("ORCH2_AGENT_NAME")'
     ' or "").strip() or None\n'),

    ("a name the registry refuses vanishes into the log again",
     "        except agent_comms.AgentCommsError as exc:\n",
     "        except ValueError as exc:\n"),

    ("the refusal names no spelling that would work",
     "                    f\"{re.sub(r'[^A-Za-z0-9._-]+', '-', explicit or '')!r} \"\n",
     "                    f\"{explicit!r} \"\n"),

    ("a session reopened without the flag is never looked up, so it loses its "
     "name on the first reopen",
     "                and target and target != self._agent_name_checked\n",
     "                and False\n"),

    ("a named session takes the record's name, and an old name beats the one "
     "it was launched with",
     "            if remembered and not self.state.agent_name:\n",
     "            if remembered:\n"),

    ("the name is looked up again on every reconnect",
     "                and target and target != self._agent_name_checked\n",
     "                and target\n"),

    ("a remembered name is found but not used",
     "            if remembered and not self.state.agent_name:\n"
     "                self.state.agent_name = remembered\n",
     "            if remembered and not self.state.agent_name:\n"
     "                pass\n"),

    ("the name is never recorded, so nothing is remembered",
     "            await asyncio.to_thread(\n"
     "                lambda: agent_comms.name_session(sid, name, labels=labels))\n",
     "            pass\n"),

    ("the record is rewritten on every tick",
     "        if self._agent_name_recorded == key:\n            return\n",
     ""),

    ("what was recorded is not noted, so the record is rewritten on every tick",
     "            self._agent_name_recorded = key\n",
     ""),

    ("a name the registry refused is not remembered either",
     "        await self._remember_agent_name()\n"
     "        if not self._agent_enabled() or not self.agent_identity:\n",
     "        if not self._agent_enabled() or not self.agent_identity:\n"),

    ("naming a running session leaves it on its old identity, which keeps "
     "the inbox",
     "        if self.agent_identity and self.agent_identity != name:\n"
     "            await self.deregister_agent()\n",
     ""),

    ("naming a running session is not remembered until the next tick",
     "        self.state.agent_name = name\n        await self._remember_agent_name()\n",
     "        self.state.agent_name = name\n"),

    ("the running CLI is not told, so ListAgents changes only at the next "
     "reconnect",
     '        self.request_cli_command(f"/rename {name}")\n',
     ""),

    # --agent-label
    ("the registry entry carries the hub's labels, not the session's",
     '        out.update(getattr(self.state, "agent_labels", None) or {})\n',
     '        out.update(getattr(self.config, "agent_labels", None) or {})\n'),

    ("a session reopened without flags loses its labels",
     "            if remembered_labels and not self.state.agent_labels:\n",
     "            if False:\n"),

    ("remembered labels overwrite the ones this launch gave",
     "            if remembered_labels and not self.state.agent_labels:\n",
     "            if remembered_labels:\n"),

    ("a session launched with only a name never gets its labels back",
     "        if ((not self.state.agent_name or not self.state.agent_labels)\n",
     "        if ((not self.state.agent_name)\n"),

    ("a label change is not remembered",
     "        key = (sid, name, tuple(sorted(labels.items())))\n",
     "        key = (sid, name)\n"),

    ("labels are never recorded",
     "                lambda: agent_comms.name_session(sid, name, labels=labels))\n",
     "                lambda: agent_comms.name_session(sid, name))\n"),

    ("a session given only labels is not remembered",
     "        if not (name or labels) or not sid or not self._agent_enabled():\n",
     "        if not name or not sid or not self._agent_enabled():\n"),

    ("new labels for a running session are not published",
     "        if not self.agent_identity or not self._agent_enabled():\n"
     "            return\n        ident = self.agent_identity\n",
     "        return\n        ident = self.agent_identity\n"),

    ("new labels for a running session are not remembered",
     "        self.state.agent_labels = labels\n        await self._remember_agent_name()\n",
     "        self.state.agent_labels = labels\n"),
]

AGENTNAME_SERVER_MUTATIONS = [
    ("every session the hub opens inherits the hub's name -- the bug",
     '    overrides["agent_name"] = (agent_name or "").strip() or None\n',
     ""),

    ("a launch that joins a running hub drops --agent-name",
     '        "agent_name": cfg.agent_name,\n',
     ""),

    ("the hand-over leaves the name off the wire",
     '        "agent_name": agent_name,\n        "agent_labels": agent_labels or {},\n',
     '        "agent_labels": agent_labels or {},\n'),

    ("the hub opens the handed-over session unnamed",
     "                                   cli_path=cli_path, agent_name=agent_name,\n",
     "                                   cli_path=cli_path,\n"),

    ("naming a session that is already open does nothing",
     "            await existing.bridge.adopt_agent_name(agent_name)\n",
     "            pass\n"),

    ("the same name again re-registers a running session",
     "                and existing.state.agent_name != agent_name\n",
     ""),

    ("--cli-path for a session that is already open is recorded but never "
     "applied",
     "            _replace_runtime_config(existing, cli_path=cli_path)\n"
     "            need_reconnect = True\n",
     "            _replace_runtime_config(existing, cli_path=cli_path)\n"),

    ("the runtime and its bridge disagree about which CLI it runs",
     "    if rt.bridge is not None:\n"
     "        rt.bridge.config = new_cfg\n",
     ""),

    ("a detached child loses a name that came from the environment",
     "    if cfg.agent_name:\n"
     '        child_argv.extend(["--agent-name", cfg.agent_name])\n',
     ""),

    ("a detached child is named twice",
     '        if a in ("--agent-name", "--config-dir"):\n',
     '        if a in ("--config-dir",):\n'),

    ("a restart re-applies the name the launch command once said",
     '        if a in ("--agent-name", "--agent-label"):\n',
     '        if a in ("--agent-label",):\n'),

    ("a restart re-applies the labels the launch command once gave",
     '        if a in ("--agent-name", "--agent-label"):\n',
     '        if a in ("--agent-name",):\n'),

    ("a restart re-applies labels given in --agent-label=K=V form",
     '        if a.startswith(("--agent-name=", "--agent-label=")):\n',
     '        if a.startswith(("--agent-name=",)):\n'),

    ("a restart brings the primary session back unlabelled",
     '    for key, value in (getattr(state, "agent_labels", None) or {}).items():\n'
     '        child.extend(["--agent-label", f"{key}={value}"])\n',
     ""),

    ("every session the hub opens inherits the hub's labels",
     '    overrides["agent_labels"] = dict(agent_labels or {})\n',
     ""),

    ("a launch that joins a running hub drops --agent-label",
     '        "agent_labels": dict(cfg.agent_labels or {}),\n',
     ""),

    ("the hand-over leaves the labels off the wire",
     '        "agent_labels": agent_labels or {},\n',
     ""),

    ("the hub opens the handed-over session unlabelled",
     "                                   agent_labels=agent_labels,\n",
     "\n"),

    ("labels that are not a JSON object are passed on as they are",
     "                    if isinstance(raw_labels, dict) else {})\n",
     "                    if isinstance(raw_labels, dict) else raw_labels)\n"),

    ("labels for a session that is already open are ignored",
     "            await existing.bridge.adopt_agent_labels(agent_labels)\n",
     "            pass\n"),

    ("the same labels again re-publish a running session",
     "                and existing.state.agent_labels != agent_labels\n",
     ""),

    ("a restart brings the primary session back unnamed",
     "    if name:\n"
     '        child.extend(["--agent-name", name])\n',
     ""),

    ('a launch that did not choose its session renames it anyway',
     '        if refusal:\n            log.warning(',
     '        if False:\n            log.warning('),

    ('a launch that named its session is refused too',
     '            if agent_name and target_sid and not resume else None)\n',
     '            if agent_name and target_sid else None)\n'),

    ('the name remembered for a closed session is not consulted',
     '    return addressable_name(getattr(state, "agent_name", None) or remembered,\n',
     '    return addressable_name(getattr(state, "agent_name", None),\n'),

    ('an unnamed session a launch continued is refused its name',
     '    if not sid or not requested or not current or current == requested:\n',
     '    if not sid or not requested or current == requested:\n'),

    ("a session's own name again counts as a rename",
     '    if not sid or not requested or not current or current == requested:\n',
     '    if not sid or not requested or not current:\n'),

    ('the hub opens whichever session is most recent by then',
     'auto_compact=auto_compact, seed_id=target_sid,',
     'auto_compact=auto_compact,'),

    ('a refusal reads as a hub that could not open the session',
     '    if isinstance(data, dict) and not data.get("ok") and data.get("refused"):\n',
     '    if False:\n'),

    ('a refused launch falls back to a server of its own',
     '    except LaunchRefused as exc:\n        _stop_launch(str(exc), dialog=cfg.open_browser)\n'
     '    except LaunchElsewhere as exc:\n',
     '    except LaunchRefused as exc:\n        rid = None\n    except LaunchElsewhere as exc:\n'),

    ('a launch starting its own hub renames the session anyway',
     '            if _refusal:\n                _stop_launch(_refusal, dialog=config.open_browser)\n',
     '            if False:\n                pass\n'),

    ('a restart replacing a new conversation is refused',
     '            and not config.start_fresh):\n',
     '            ):\n'),

    ('the hub says nothing of a launch onto an open session',
     '        log.info("hub launch (%s): session %s is already open as %s",\n                 asked, target_sid, existing.rid)\n',
     ''),

    ('a launch that raises in the hub is not logged',
     '        return await _session_launch(body)\n    except Exception as exc:\n',
     '        return await _session_launch(body)\n    except ZeroDivisionError as exc:\n'),

    ('a title on disk is not a name',
     '                            getattr(state, "pending_rename", None), title)\n',
     '                            getattr(state, "pending_rename", None), None)\n'),

    ('an open session goes by its agent name alone',
     '                            getattr(state, "pending_rename", None), title)\n',
     '                            None, title)\n'),

    ('what is on disk is not consulted for an open session',
     '            target_sid, _goes_by(disk, existing.state if existing is not None else None),\n',
     '            target_sid, getattr(existing.state if existing is not None else None, "agent_name", None),\n'),

    ('the title is read from nowhere',
     '        title = read_human_title(sid, config_dir)\n',
     '        title = None\n'),

    ("a launch starting its own hub ignores the session's title",
     '            _refusal = _rename_refusal(_sid, _goes_by(_disk), config.agent_name,\n',
     '            _refusal = _rename_refusal(_sid, _disk[0], config.agent_name,\n'),

    ('the title outranks the agent name',
     '    return addressable_name(getattr(state, "agent_name", None) or remembered,\n                            getattr(state, "pending_rename", None), title)\n',
     '    return addressable_name(title, getattr(state, "pending_rename", None),\n                            getattr(state, "agent_name", None) or remembered)\n'),

    ("an open session's loaded title outranks its remembered name",
     '    return addressable_name(getattr(state, "agent_name", None) or remembered,\n                            getattr(state, "pending_rename", None), title)\n',
     '    return (addressable_name(getattr(state, "agent_name", None),\n                             getattr(state, "pending_rename", None),\n                             getattr(state, "human_title", None))\n            or addressable_name(remembered, None, title))\n'),

    ('a registry that cannot be read is taken for no agent name',
     '                    sid, exc_info=True)\n        return None\n    try:\n',
     '                    sid, exc_info=True)\n        remembered = None\n    try:\n'),

    ('a launch starting its own hub opens whichever session is most recent then',
     '            config = dataclasses.replace(config, resume=_sid)\n',
     '            pass\n'),
]

AGENTNAME_CFG_MUTATIONS = [
    ("ORCH2_AGENT_NAME stays in the environment, so every session the hub "
     "starts inherits it",
     '    env = os.environ.pop("ORCH2_AGENT_NAME", None)\n',
     '    env = os.environ.get("ORCH2_AGENT_NAME")\n'),

    ("ORCH2_AGENT_NAME is ignored",
     '    return (flag or "").strip() or (env or "").strip() or None\n',
     '    return (flag or "").strip() or None\n'),

    ("the variable beats the flag",
     '    return (flag or "").strip() or (env or "").strip() or None\n',
     '    return (env or "").strip() or (flag or "").strip() or None\n'),

    ("a blank flag hides the variable",
     '    return (flag or "").strip() or (env or "").strip() or None\n',
     '    return (flag or env or "").strip() or None\n'),
]

AGENTNAME_STATE_MUTATIONS = [
    ("the session a launch opens does not start with the launch's name",
     '        agent_name=getattr(config, "agent_name", None),\n',
     ""),

    ("the session a launch opens does not start with the launch's labels",
     '        agent_labels=dict(getattr(config, "agent_labels", None) or {}),\n',
     ""),
]

AGENTNAME_CMD_MUTATIONS = [
    ("/rename in a named session renames the CLI away from its agent name",
     "    if state.agent_name:\n"
     "        # A session with an explicit name keeps it:",
     "    if False:\n"
     "        # A session with an explicit name keeps it:"),

    ("the same before the session exists",
     "        if state.agent_name:\n            return CommandResult(\n",
     "        if False:\n            return CommandResult(\n"),
]

SESSIONNAME_DISK_MUTATIONS = [
    ("an AI summary becomes the name other sessions address this one by",
     "    return _apply_rename_pin(str(jsonl), custom) or None\n\n\n"
     "def title_from_jsonl",
     "    return _apply_rename_pin(str(jsonl), custom) or _ai\n\n\n"
     "def title_from_jsonl"),

    ("the name ignores the rename pin, so it differs from the title the tab "
     "shows",
     "    return _apply_rename_pin(str(jsonl), custom) or None\n\n\n"
     "def title_from_jsonl",
     "    return custom or None\n\n\ndef title_from_jsonl"),
]


# /usage: the account's plan limits.  plan_usage.py, the command, the
# server's handler, and static/usage.js.  tests/test_usage.py,
# tests/usage.test.js and tests/reconnect_on_show.test.js.
USAGE_PY_MUTATIONS = [
    ("the request goes to another endpoint",
     'USAGE_URL = "https://api.anthropic.com/api/oauth/usage"',
     'USAGE_URL = "https://api.anthropic.com/api/oauth/profile"'),

    ("the oauth beta header is not sent",
     '        "anthropic-beta": OAUTH_BETA,\n',
     ''),

    ("the token is not sent as a bearer token",
     '"Authorization": f"Bearer {token}",',
     '"Authorization": token,'),

    ("an account with no login is asked anyway",
     '    if not isinstance(token, str) or not token:\n',
     '    if False:\n'),

    ("a token without the profile scope is sent",
     '    if isinstance(scopes, list) and PROFILE_SCOPE not in scopes:\n',
     '    if False:\n'),

    ("a record that lists no scopes is refused",
     '    if isinstance(scopes, list) and PROFILE_SCOPE not in scopes:\n',
     '    if PROFILE_SCOPE not in (scopes or []):\n'),

    ("an expired token is sent",
     '    if isinstance(expires_ms, (int, float)) and expires_ms / 1000 <= now_s:\n',
     '    if False:\n'),

    ("a token is expired only after its moment",
     'expires_ms / 1000 <= now_s:',
     'expires_ms / 1000 < now_s:'),

    ("the expiry is read as seconds",
     'expires_ms / 1000 <= now_s:',
     'expires_ms <= now_s:'),

    ("a record with no expiry is refused",
     '    if isinstance(expires_ms, (int, float)) and expires_ms / 1000 <= now_s:\n',
     '    if expires_ms is None or expires_ms / 1000 <= now_s:\n'),

    ("the request has no timeout",
     '        with opener(req, timeout=timeout) as resp:',
     '        with opener(req) as resp:'),

    ("the credentials are read from the hub's account",
     '    path = credentials_path(config_dir)\n    try:',
     '    path = credentials_path(None)\n    try:'),

    ("an unreadable credentials file escapes",
     '    except (OSError, ValueError):\n        return None\n    oauth =',
     '    except OSError:\n        return None\n    oauth ='),

    ("a credentials file that is not an object escapes",
     'oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None',
     'oauth = data.get("claudeAiOauth")'),

    ("a login record that is not an object is used",
     '    return oauth if isinstance(oauth, dict) else None',
     '    return oauth'),

    ("rate limiting is not told apart",
     '    if code == 429:\n',
     '    if code == 4290:\n'),

    ("a rejected token is not told apart",
     '    if code == 401:\n',
     '    if code == 4010:\n'),

    ("the API's reason is dropped",
     '        f": {detail}" if detail else ".")',
     '        ".")'),

    ("a long reason is not cut short",
     '    return msg[:200] + ("..." if len(msg) > 200 else "")',
     '    return msg'),

    ("a reason's line breaks are kept",
     '    msg = " ".join(msg.split())\n',
     ''),

    ("an error body that is not the API's is repeated",
     '    msg = err.get("message") if isinstance(err, dict) else None',
     '    msg = err.get("message") if isinstance(err, dict) else err'),

    ("an error body that cannot be read escapes",
     '    except (OSError, ValueError, http.client.HTTPException):\n        return ""',
     '    except ValueError:\n        return ""'),

    ("the token is not scrubbed from an HTTP error",
     '        raise UsageError(_scrub(_http_error_text(exc), token)) from None',
     '        raise UsageError(_http_error_text(exc)) from None'),

    ("an HTTP error chains back to the request",
     '        raise UsageError(_scrub(_http_error_text(exc), token)) from None',
     '        raise UsageError(_scrub(_http_error_text(exc), token))'),

    ("the token is not scrubbed from a network error",
     '            _scrub(f"Failed to load usage data: {reason}", token)) from None',
     '            f"Failed to load usage data: {reason}") from None'),

    ("a network error chains back to the request",
     '            _scrub(f"Failed to load usage data: {reason}", token)) from None',
     '            _scrub(f"Failed to load usage data: {reason}", token))'),

    ("a network failure's reason is wrapped",
     '        reason = getattr(exc, "reason", None) or exc\n',
     '        reason = exc\n'),

    ("a reply cut short escapes",
     '    except (OSError, ValueError, http.client.HTTPException) as exc:\n',
     '    except (OSError, ValueError) as exc:\n'),

    ("a reply that is not JSON escapes",
     '    except ValueError:\n        raise UsageError(',
     '    except KeyError:\n        raise UsageError('),

    ("a reply that is not an object is passed on",
     '    if not isinstance(body, dict):\n',
     '    if False:\n'),

    ("the plan is not reported",
     '"subscription_type": _text(oauth.get("subscriptionType")),',
     '"subscription_type": None,'),

    ("the tier is not reported",
     '"rate_limit_tier": _text(oauth.get("rateLimitTier")),',
     '"rate_limit_tier": None,'),

    ("an empty plan is passed on as a plan",
     '    return value if isinstance(value, str) and value else None',
     '    return value if isinstance(value, str) else None'),

    ("the report does not say whose email",
     'return {"email": info.get("email"), "config_dir": info.get("config_dir")}',
     'return {"email": None, "config_dir": info.get("config_dir")}'),

    ("a failed report does not say whose",
     '        return {"error": str(exc), "account": account}',
     '        return {"error": str(exc)}'),

    ("a report does not say whose",
     '    report["account"] = account\n',
     ''),
]

USAGE_SERVER_MUTATIONS = [
    ("/usage is not handled",
     '        if kind == "usage":\n            await _handle_usage(ws, rt)\n            return\n',
     ''),

    ("no loading message",
     '    await send_to(ws, {"type": "command_data", "label": "usage",\n'
     '                       "data": {"loading": True}})\n',
     ''),

    ("the fetch blocks the hub",
     '        data = await asyncio.to_thread(plan_usage.usage_report, config_dir)',
     '        data = plan_usage.usage_report(config_dir)'),

    ("every session gets the hub's account",
     '    config_dir = getattr(rt.config, "config_dir", None)\n'
     '    await send_to(ws, {"type": "command_data", "label": "usage",',
     '    config_dir = None\n'
     '    await send_to(ws, {"type": "command_data", "label": "usage",'),

    ("a bug leaves it loading",
     '        data = {"error": "Failed to load usage data (see the hub log)."}\n',
     '        return\n'),

    ("a bug is not logged",
     '        log.exception("/usage: building the report failed")\n',
     ''),

    ("every tab gets the answer",
     '    await send_to(ws, {"type": "command_data", "label": "usage", "data": data})',
     '    await rt.broadcast({"type": "command_data", "label": "usage", "data": data})'),

    ("the answer is not sent",
     '    await send_to(ws, {"type": "command_data", "label": "usage", "data": data})\n',
     ''),
]

USAGE_CMD_MUTATIONS = [
    ("/usage is not a command",
     '    if cmd == "usage":\n',
     '    if cmd == "usages":\n'),

    ("/usage is not in /help",
     '        ("/usage",                       "plan limits: how much of the 5-hour'
     ' and weekly limits is used, and when they reset"),\n',
     ''),
]

USAGE_CONFIG_MUTATIONS = [
    ("/usage is not offered for completion",
     '"/cost", "/usage", "/cwd"',
     '"/cost", "/cwd"'),
]

USAGE_JS_MUTATIONS = [
    ("the wide bar is another width",
     "  const WIDE_BAR = 50;", "  const WIDE_BAR = 40;"),

    ("the wide layout starts later",
     "  const WIDE_AT = 62;", "  const WIDE_AT = 63;"),

    ("the default width is narrower",
     "  const DEFAULT_COLS = 80;", "  const DEFAULT_COLS = 60;"),

    ("a half cell needs more than half",
     "(exact - whole >= 0.5 ? HALF : EMPTY)",
     "(exact - whole > 0.5 ? HALF : EMPTY)"),

    ("a full bar runs over",
     "    if (whole >= width) return FULL.repeat(width);\n", ""),

    ("a negative figure is not floored at zero",
     "Math.max(0, Number(ratio) || 0) * width", "(Number(ratio) || 0) * width"),

    ("a figure that is not a number is not zero",
     "Math.max(0, Number(ratio) || 0) * width", "Math.max(0, Number(ratio)) * width"),

    ("exactly a day away shows the date",
     "    if (o.alwaysDate || hoursAway > 24) {",
     "    if (o.alwaysDate || hoursAway >= 24) {"),

    ("a weekly limit's reset today shows no date",
     "    if (o.alwaysDate || hoursAway > 24) {",
     "    if (hoursAway > 24) {"),

    ("dated resets always show minutes",
     "        if (minute !== 0) f.minute = '2-digit';\n      }",
     "        f.minute = '2-digit';\n      }"),

    ("time-only resets always show minutes",
     "timeZone: tz };\n      if (minute !== 0) f.minute = '2-digit';",
     "timeZone: tz };\n      f.minute = '2-digit';"),

    ("minutes are read in UTC",
     "    const minute = Number(_part(d, tz, { minute: 'numeric' }, 'minute'));",
     "    const minute = Number(_part(d, 'UTC', { minute: 'numeric' }, 'minute'));"),

    ("the year is never shown",
     "      if (_part(d, tz, { year: 'numeric' }, 'year')\n"
     "          !== _part(now, tz, { year: 'numeric' }, 'year')) {",
     "      if (false) {"),

    ("the year is read in UTC",
     "      if (_part(d, tz, { year: 'numeric' }, 'year')",
     "      if (_part(d, 'UTC', { year: 'numeric' }, 'year')"),

    ("dated resets always show the time",
     "      if (showTime) {\n", "      if (true) {\n"),

    ("am/pm after a narrow no-break space is left",
     "s.replace(/[ \\u202f]([AP]M)/i,", "s.replace(/ ([AP]M)/i,"),

    ("am/pm stays upper case",
     "(_m, ap) => ap.toLowerCase());", "(_m, ap) => ap);"),

    ("the zone named is always this browser's",
     "    return s + ' (' + (tz || localZone()) + ')';",
     "    return s + ' (' + localZone() + ')';"),

    ("an unreadable time is formatted",
     "    if (isNaN(d.getTime())) return null;\n    const now",
     "    const now"),

    ("epoch seconds are read as milliseconds",
     "typeof when === 'number' ? new Date(when * 1000) : new Date(when)",
     "new Date(when)"),

    ("a limit without a figure is drawn",
     "    if (typeof util !== 'number' || !isFinite(util)) return null;",
     "    if (util === null) return null;"),

    ("the percentage is rounded, not rounded down",
     "    const used = Math.floor(util) + '% used';",
     "    const used = Math.round(util) + '% used';"),

    ("a limit with no reset time is given one",
     "    if (limit.resets_at) {\n", "    if (true) {\n"),

    ("what is spent replaces when it resets",
     "if (o.extra) sub = sub ? o.extra + DOT + sub : o.extra;",
     "if (o.extra) sub = o.extra;"),

    ("the credit's note is not used",
     "    if (o.override !== undefined) sub = o.override;\n", ""),

    ("a wide block with no reset gets an empty line",
     "      if (sub) lines.push(sub);", "      lines.push(sub);"),

    ("a narrow block with no reset says so anyway",
     "title + (sub ? DOT + sub : '')", "title + DOT + sub"),

    ("the narrow bar is the wide one",
     "bar(util / 100, o.maxWidth), used]", "bar(util / 100, WIDE_BAR), used]"),

    ("other kinds of model-scoped limit count as weekly",
     "const model = l && l.kind === 'weekly_scoped' && l.scope && l.scope.model;",
     "const model = l && l.scope && l.scope.model;"),

    ("a Sonnet per-model limit is always skipped",
     "      if (sonnetShown && name.toLowerCase() === 'sonnet') continue;",
     "      if (name.toLowerCase() === 'sonnet') continue;"),

    ("every per-model limit is skipped once Sonnet's is shown",
     "      if (sonnetShown && name.toLowerCase() === 'sonnet') continue;",
     "      if (sonnetShown) continue;"),

    ("the Sonnet match is case-sensitive",
     "name.toLowerCase() === 'sonnet'", "name === 'sonnet'"),

    ("a per-model limit's figure is not its percent",
     "limit: { utilization: l.percent, resets_at: l.resets_at },",
     "limit: { utilization: l.utilization, resets_at: l.resets_at },"),

    ("a currency without cents is divided by 100",
     "    const whole = fmt && fmt.resolvedOptions().maximumFractionDigits === 0;",
     "    const whole = false;"),

    ("an unknown currency drops its cents",
     "code + ' ' + amount.toFixed(2)", "code + ' ' + amount"),

    ("an unknown currency code is shown as typed",
     "    const code = String(currency || 'USD').toUpperCase();",
     "    const code = String(currency || 'USD');"),

    ("no currency is not dollars",
     "String(currency || 'USD')", "String(currency)"),

    ("credits reset on the 1st of this month",
     "Date.UTC(y, m, 1, 12)", "Date.UTC(y, m - 1, 1, 12)"),

    ("the credit's expiry is formatted when unreadable",
     "    if (d && !isNaN(d.getTime())) {", "    if (d) {"),

    ("Enterprise credits are not shown",
     "if (!proOrMax && plan !== 'team' && plan !== 'enterprise') return null;",
     "if (!proOrMax && plan !== 'team') return null;"),

    ("Team's credits are shown when off",
     "    if (!x.is_enabled) return proOrMax ? TITLE + '\\nUsage credits are off' : null;",
     "    if (!x.is_enabled) return TITLE + '\\nUsage credits are off';"),

    ("a missing monthly limit is a limit",
     "    if (x.monthly_limit === null || x.monthly_limit === undefined) {",
     "    if (x.monthly_limit === null) {"),

    ("Pro and Max credits with no limit are not unlimited",
     "      if (proOrMax) return TITLE + '\\nUnlimited';\n", ""),

    ("nothing spent is spent",
     "      if (typeof x.used_credits !== 'number') return null;\n      return TITLE",
     "      return TITLE"),

    ("credits with no spend figure are drawn",
     "    }\n    if (typeof x.used_credits !== 'number') return null;\n    let util",
     "    }\n    let util"),

    ("spending over the limit is not capped",
     "Math.max(0, Math.min(100, x.used_credits / x.monthly_limit * 100))",
     "x.used_credits / x.monthly_limit * 100"),

    ("a zero limit is empty, not full",
     "        : 100;\n", "        : 0;\n"),

    ("the endpoint's null figure is used",
     "    if (typeof util !== 'number') {\n      util = x.monthly_limit > 0",
     "    if (util === undefined) {\n      util = x.monthly_limit > 0"),

    ("products with no share are listed",
     "&& typeof r.percent === 'number' && r.percent > 0) : [];",
     "&& typeof r.percent === 'number' && r.percent >= 0) : [];"),

    ("a product's share is not rounded",
     "Math.round(r.percent) + '%'", "r.percent + '%'"),

    ("a nameless product is listed",
     "&& typeof r.display_name === 'string' && r.display_name\n",
     "&& typeof r.display_name === 'string'\n"),

    ("the plan's size is left off",
     "    if (m) name += ' ' + m[1];\n", ""),

    ("a backslash path is not split",
     "p.split(/[\\\\/]+/)", "p.split('/')"),

    ("a trailing separator names nothing",
     ".split(/[\\\\/]+/).filter(Boolean);", ".split(/[\\\\/]+/);"),

    ("the email is not preferred",
     "    const who = (typeof a.email === 'string' && a.email) || _folder(a.config_dir);",
     "    const who = _folder(a.config_dir);"),

    ("an unknown plan gets no Sonnet-only limit",
     "    if (plan === null || plan === 'max' || plan === 'team') {",
     "    if (plan === 'max' || plan === 'team') {"),

    ("Team gets no Sonnet-only limit",
     "    if (plan === null || plan === 'max' || plan === 'team') {",
     "    if (plan === null || plan === 'max') {"),

    ("a Sonnet-only limit shown does not stop the duplicate",
     "scopedWeeklies(u.limits, sonnet !== null)", "scopedWeeklies(u.limits, false)"),

    ("a per-model weekly limit shows no date today",
     "      add(limitBlock(s.title, s.limit, weekly));",
     "      add(limitBlock(s.title, s.limit, o));"),

    ("the weekly limit shows no date today",
     "    add(limitBlock('Current week (all models)', u.seven_day, weekly));",
     "    add(limitBlock('Current week (all models)', u.seven_day, o));"),

    ("an empty report says nothing",
     "    if (!blocks.length) blocks.push('No plan limits reported for this account.');\n",
     ""),

    ("an error shows the limits anyway",
     "    if (data.error) {\n", "    if (false) {\n"),

    ("no reply at all breaks it",
     "    if (!data || typeof data !== 'object') return 'Error: no usage data came back.';\n",
     ""),

    ("a very narrow modal gets a sliver of a bar",
     "o.maxWidth = Math.max(10, (o.cols || DEFAULT_COLS) - 2);",
     "o.maxWidth = (o.cols || DEFAULT_COLS) - 2;"),

    ("the layout is for the whole width, not less 2",
     "(o.cols || DEFAULT_COLS) - 2);", "(o.cols || DEFAULT_COLS));"),

    ("the probe is left in the modal",
     "    probe.remove();\n", ""),

    ("the padding is counted as room",
     "    const inner = el.clientWidth\n"
     "      - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0);",
     "    const inner = el.clientWidth;"),

    ("cells are counted rounding up",
     "Math.floor(inner / cell) : DEFAULT_COLS", "Math.ceil(inner / cell) : DEFAULT_COLS"),

    ("the credit block is not shown",
     "    add(creditBlock(u.cinder_cove, o));\n", ""),

    ("the product line is not shown",
     "    add(byProduct(u.seven_day_breakdown));\n", ""),
]

USAGE_PAGE_MUTATIONS = [
    ("loading does not open the modal",
     "      App.openModal('Usage', 'Loading usage data\\u2026');\n", ""),

    ("an answer to a closed modal is not recognised",
     "      _awaiting = true;\n", ""),

    ("an answer reopens a modal closed while it loaded",
     "(modal.classList.contains('hidden') || title.textContent !== 'Usage')",
     "(title.textContent !== 'Usage')"),

    ("an answer replaces another modal",
     "(modal.classList.contains('hidden') || title.textContent !== 'Usage')",
     "(modal.classList.contains('hidden'))"),

    ("a dropped answer is still awaited",
     "    const awaited = _awaiting;\n    _awaiting = false;\n",
     "    const awaited = _awaiting;\n"),

    ("the report is measured while hidden",
     "    App.openModal('Usage', '');            // shown, so its width can be measured\n",
     ""),

    ("the report is laid out for 80 columns",
     "render(data, { cols: columnsFor(body) })", "render(data, {})"),

    ("a page without the modal loses the report",
     "        || typeof App === 'undefined' || typeof App.openModal !== 'function') {\n"
     "      return false;",
     "        || typeof App === 'undefined' || typeof App.openModal !== 'function') {\n"
     "      return true;"),
]

USAGE_CHAT_MUTATIONS = [
    ("the report is printed, not drawn",
     "    if (msg.label === 'usage' && typeof Usage !== 'undefined' && Usage.show(msg.data)) {\n"
     "      return;\n    }\n",
     ""),

    ("a report with no modal is lost",
     "&& Usage.show(msg.data)) {\n      return;\n    }",
     ") {\n      Usage.show(msg.data);\n      return;\n    }"),
]

USAGE_INDEX_MUTATIONS = [
    ("the page does not load usage.js",
     '  <script src="/static/usage.js"></script>\n', ""),
]


# A launch's --initial-prompt goes to its own session, once, shown, and in a
# turn of its own.  tests/test_initial_prompt.py.
INITPROMPT_BRIDGE_MUTATIONS = [
    ("a connect does not start the settle",
     "        self._turn_ended_at = time.monotonic()\n\n"
     "        # Anything the user typed during the connect went to",
     "        pass\n\n"
     "        # Anything the user typed during the connect went to"),

    ("the launch's prompt is not queued",
     "            state.queued_prompts.append(config.initial_prompt)\n",
     "            pass\n"),

    ("a restarted worker queues it again",
     "        if (config.initial_prompt and not skip_connect\n",
     "        if (config.initial_prompt\n"),

    ("a restored queue gets it twice",
     "\n                and config.initial_prompt not in state.queued_prompts):",
     "):"),

    ("it jumps ahead of what was queued before it",
     "            state.queued_prompts.append(config.initial_prompt)\n",
     "            state.queued_prompts.appendleft(config.initial_prompt)\n"),

    ("the worker's first pop is not made",
     "        if state.queued_prompts and state.queue_editing_index != 0:\n"
     "            next_prompt = await self._pop_queued_prompt()\n"
     "        if next_prompt is None:",
     "        if False:\n"
     "            next_prompt = await self._pop_queued_prompt()\n"
     "        if next_prompt is None:"),

    ("a popped prompt is dropped for the idle wait",
     "            next_prompt = await self._pop_queued_prompt()\n"
     "        if next_prompt is None:",
     "            next_prompt = await self._pop_queued_prompt()\n"
     "        if True:"),
]

INITPROMPT_SERVER_MUTATIONS = [
    ("a new session inherits the hub's prompt",
     '    overrides["initial_prompt"] = (\n'
     '        initial_prompt if initial_prompt and initial_prompt.strip() else None)\n',
     ''),

    ("a blank prompt is kept",
     'initial_prompt if initial_prompt and initial_prompt.strip() else None)',
     'initial_prompt or None)'),

    ("a new session inherits the hub's note",
     '    overrides["session_note"] = session_note or None\n',
     '    if session_note:\n        overrides["session_note"] = session_note\n'),

    ("the hand-over leaves it out",
     '        "initial_prompt": cfg.initial_prompt,\n',
     ''),

    ("the request leaves it out",
     '        "initial_prompt": initial_prompt,\n'
     '        "resume_interrupted_turn": bool(resume_interrupted_turn),\n',
     '        "resume_interrupted_turn": bool(resume_interrupted_turn),\n'),

    ("the launch API ignores it",
     '    initial_prompt = body.get("initial_prompt")\n',
     '    initial_prompt = None\n'),

    ("anything truthy is taken for a prompt",
     '    if not isinstance(initial_prompt, str) or not initial_prompt.strip():\n',
     '    if not initial_prompt:\n'),

    ("a new session is not given it",
     '                                   initial_prompt=initial_prompt,\n',
     '                                   initial_prompt=None,\n'),

    ("an open session is not sent it",
     '            existing.state.queued_prompts.append(initial_prompt)\n',
     '            pass\n'),

    ("an open session gets it twice",
     '\n                and initial_prompt not in existing.state.queued_prompts):',
     '):'),

    ("/cwd and /resume send it again",
     '    if not _picker_mode:\n'
     '        overrides["initial_prompt"] = None\n'
     '        overrides["session_note"] = None\n',
     ''),

    ("the session picked in the picker loses it",
     '    if not _picker_mode:\n'
     '        overrides["initial_prompt"] = None\n',
     '    if True:\n'
     '        overrides["initial_prompt"] = None\n'),

    ("a restart sends it again",
     '        if a in ("--initial-prompt", "-p", "--session-note"):\n'
     '            i += 2\n'
     '            continue\n',
     ''),

    ("a restart keeps the joined forms",
     '        if (a.startswith(("--initial-prompt=", "--session-note="))\n'
     '                or (a.startswith("-p") and not a.startswith("--"))):\n'
     '            i += 1              # "-pTEXT", argparse\'s attached form\n'
     '            continue\n',
     ''),

    ("a restart keeps -pTEXT",
     '                or (a.startswith("-p") and not a.startswith("--"))):',
     '                or False):'),
]


# --resume is settled before a launch starts or joins anything; a joining
# launch says where its session is.  tests/test_launch_resume.py.
LAUNCHRESUME_SERVER_MUTATIONS = [
    ("the title in the launch directory does not win",
     "    if len(here) == 1:\n        return dataclasses.replace(cfg, resume=here[0][0]), None, None\n",
     ""),

    ("several here are not refused",
     "    if len(here) > 1:\n        ids = {sid for sid, _t in here}\n",
     "    if False:\n        ids = {sid for sid, _t in here}\n"),

    ("a copy elsewhere is not told apart from them",
     "        others = [s for s in named if s[\"session_id\"] not in ids]\n",
     "        others = []\n"),

    ("they are not newest first",
     "        mine.sort(key=lambda s: s.get(\"mtime\") or 0, reverse=True)\n",
     "        mine.sort(key=lambda s: s.get(\"mtime\") or 0)\n"),

    ("a session found elsewhere is not followed",
     "    if len(usable) == 1:\n        return _follow(usable[0])\n",
     ""),

    ("a directory given refuses a session elsewhere rather than follow it",
     "        if where and not _same_path(where, cfg.cwd) and not found_here:\n",
     "        if where and not _same_path(where, cfg.cwd) and not found_here"
     " and not cfg.cwd_given:\n"),

    ("a transcript copied into the launch's directory is sent back to the one "
     "it records, where the CLI will not find it",
     "        if where and not _same_path(where, cfg.cwd) and not found_here:\n",
     "        if where and not _same_path(where, cfg.cwd):\n"),

    ("a session on another account is resumed on the launch's, where it "
     "cannot be",
     "            new = dataclasses.replace(new, config_dir=s[\"config_dir\"])\n",
     "            pass\n"),

    ("a session followed to an account elsewhere names it by its folder alone",
     "            moved.append(f\"on account {account_label(s['config_dir'])}\")\n",
     "            moved.append(f\"on account {Path(s['config_dir']).name}\")\n"),

    ("a listed session's account elsewhere is named by its folder alone",
     "        line += f\"  on account {account_label(s['config_dir'])}\"\n",
     "        line += f\"  on account {Path(s['config_dir']).name}\"\n"),

    ("the environment's account is not a choice",
     "    config = dataclasses.replace(config, config_dir=adopted)\n",
     "    config = dataclasses.replace(config, config_dir=(adopted and None)"
     " or config.config_dir)\n"),

    ("the title elsewhere must match its case",
     "             if s[\"title\"] and s[\"title\"].strip().casefold() == want]",
     "             if s[\"title\"] and s[\"title\"].strip() == ref]"),

    ("the directory is not followed",
     "            new = dataclasses.replace(new, cwd=str(Path(where).resolve()))\n",
     ""),

    ("the account is not followed",
     "            new = dataclasses.replace(new, config_dir=s[\"config_dir\"])\n",
     ""),

    ("a directory that is gone is followed",
     "            if not Path(where).is_dir():\n",
     "            if False:\n"),

    ("following says nothing",
     "        return new, f\"{what} is {' and '.join(moved)}: resuming it there.\", None",
     "        return new, None, None"),

    ("the launch's account does not pick between several elsewhere",
     "                  if _same_path(s.get(\"config_dir\"), account)] or usable\n",
     "                  if True] or usable\n"),

    ("the launch's directory does not pick between several elsewhere",
     "                  if _same_path(s.get(\"cwd\"), cfg.cwd)] or usable\n",
     "                  if True] or usable\n"),

    ("a launcher's habitual directory outranks the account chosen",
     "                  if _same_path(s.get(\"config_dir\"), account)] or usable\n"
     "    if len(usable) > 1:\n"
     "        usable = [s for s in usable\n"
     "                  if _same_path(s.get(\"cwd\"), cfg.cwd)] or usable\n",
     "                  if _same_path(s.get(\"cwd\"), cfg.cwd)] or usable\n"
     "    if len(usable) > 1:\n"
     "        usable = [s for s in usable\n"
     "                  if _same_path(s.get(\"config_dir\"), account)] or usable\n"),

    ("a list of several names those already ruled out",
     "        lines += [_session_line(s, account) for s in usable]\n",
     "        lines += [_session_line(s, account) for s in named]\n"),

    ("a directory given that holds none of them leaves none to pick",
     "                  if _same_path(s.get(\"cwd\"), cfg.cwd)] or usable\n",
     "                  if _same_path(s.get(\"cwd\"), cfg.cwd)]\n"),

    ("an id is not followed to its directory",
     "                        \"cwd\": recorded_cwd(project / f\"{ref}.jsonl\")})\n",
     "                        \"cwd\": None})\n"),

    ("an id on another account is not recognised",
     "    holders = ([s for s in _all() if s[\"session_id\"] == ref]\n"
     "               if _UUID_RE.fullmatch(ref) else [])\n",
     "    holders = []\n"),

    ("a title is looked up as an id across the machine before the launch "
     "directory is looked in",
     "               if _UUID_RE.fullmatch(ref) else [])\n",
     "               if True else [])\n"),


    ("an id nobody has is taken for a title",
     "    if _UUID_RE.fullmatch(ref):\n",
     "    if False:\n"),

    ("no titles like it are offered",
     "    similar = [s for s in _all() if s[\"title\"] and want in s[\"title\"].casefold()]\n",
     "    similar = []\n"),

    ("the directory's own sessions are not listed",
     "        here_all = resumable_sessions(cfg.cwd, account)\n",
     "        here_all = []\n"),

    ("a list of several asks for flags an id does not need",
     "        lines.append(f\"Resume one by its id ({how} <id>).\")\n",
     "        lines.append(f\"Resume one by its id ({how} <id>), with the --cwd \"\n"
     "                     \"and --config-dir it needs.\")\n"),

    ("the picker is settled as a title",
     "    if not ref or ref == _PICKER_SENTINEL:\n        return cfg, None, None\n",
     "    if not ref:\n        return cfg, None, None\n"),

    ("an unsettled launch goes on to the hub",
     "        _stop_launch(_err, dialog=config.open_browser)\n",
     "        pass\n"),

    ("an unsettled launch leaves no log",
     "        _report_launch_failure(message, dialog=dialog)\n    sys.exit(code)\n",
     "        pass\n    sys.exit(code)\n"),

    ("the note is not printed",
     "    if _note:\n        print(_note)\n",
     "    if _note:\n        pass\n"),

    ("a followed account is not pinned",
     "    set_hub_account(config.config_dir)\n",
     ""),

    ("a joined launch prints no address",
     "    print(f\"Joined running orchestrator2 hub on port {port}: session {rid} at {url}\")\n",
     "    print(f\"Joined running orchestrator2 hub on port {port}: session {rid}\")\n"),

    ("a joined launch opens a tab without --open",
     "    if open_browser:\n        _open_in_browser(f\"{url}&t={int(time.time())}\")\n",
     "    if True:\n        _open_in_browser(f\"{url}&t={int(time.time())}\")\n"),

    ("nothing says why no tab opened",
     "        _open_in_browser(f\"{url}&t={int(time.time())}\")\n"
     "    else:\n"
     "        print(\"(Not opened in a tab; --open does that.)\")\n",
     "        _open_in_browser(f\"{url}&t={int(time.time())}\")\n"
     "    else:\n"
     "        pass\n"),

    ("a detached child is not given the account",
     "    if cfg.config_dir:\n        child_argv.extend([\"--config-dir\", cfg.config_dir])\n",
     ""),

    ("a detached child keeps the typed account too",
     "        if a in (\"--agent-name\", \"--config-dir\"):\n",
     "        if a in (\"--agent-name\",):\n"),

    ("a restart keeps the launch's --cwd",
     "        if (sid or fresh) and a == \"--cwd\":\n            i += 2\n            continue\n",
     ""),

    ("a restart drops --cwd with no session to follow",
     "        if (sid or fresh) and a == \"--cwd\":\n",
     "        if a == \"--cwd\":\n"),

    ("a session resumed from another directory runs its CLI in this one",
     "        if not cwd:\n"
     "            new_cwd = _session_dir(new_resume, config.config_dir) or new_cwd\n",
     "        if False:\n"
     "            new_cwd = _session_dir(new_resume, config.config_dir) or new_cwd\n"),

    ("a directory given with a resume is overruled by the session's",
     "        if not cwd:\n"
     "            new_cwd = _session_dir(new_resume, config.config_dir) or new_cwd\n",
     "        if True:\n"
     "            new_cwd = _session_dir(new_resume, config.config_dir) or new_cwd\n"),

    ("a session picked from another directory runs its CLI in this one",
     "        _replace_runtime_config(_default_runtime, cwd=resolved)\n",
     ""),

    ("/cwd takes a file for a directory",
     "        if not Path(resolved).is_dir():\n"
     '            return False, f"directory not found: {cwd}"\n',
     "        if not Path(resolved).exists():\n"
     '            return False, f"directory not found: {cwd}"\n'),
    ("the tab is torn down before its new directory is tried",
     '            return False, f"cannot work in {new_cwd}: {exc.strerror or exc}"\n',
     "            pass\n"),
    ("a session's directory is taken though it no longer exists",
     "    return resolved if Path(resolved).is_dir() else None\n",
     "    return resolved\n"),

    ("a picked session's queue is not brought back",
     "    # Its queue, kept for it in that directory, comes back as on any open.\n"
     "    _attach_queue_persistence(state, config.cwd, config.config_dir)\n",
     ""),

    ("a restart of a new conversation continues another session",
     '        child.extend(["--start-fresh", "--cwd", config.cwd])\n',
     '        child.extend(["--cwd", config.cwd])\n'),

    ("a restart of a new conversation stops later ones continuing for good",
     '        child.extend(["--start-fresh", "--cwd", config.cwd])\n',
     '        child.extend(["--no-continue", "--cwd", config.cwd])\n'),

    ("a restart of a new conversation starts in the launch's directory",
     "    fresh = state is not None and not sid and not _picker_mode\n",
     "    fresh = False\n"),

    ("a replacement passes its own fresh start on to the next restart",
     '        if a in ("--detach", "--open", "--copy", "--wait-port", "--start-fresh",\n',
     '        if a in ("--detach", "--open", "--copy", "--wait-port",\n'),

    ("/resume in a session says a shared title is not found",
     "            if len(several) > 1:\n",
     "            if False:\n"),
]

LAUNCHRESUME_CONFIG_MUTATIONS = [
    ("--cwd is never counted as given",
     "        cwd_given=args.cwd is not None,\n",
     "        cwd_given=False,\n"),
]

LAUNCHRESUME_SESSION_MUTATIONS = [
    ("other accounts are not searched",
     "        dirs = [str(p) for p in discover_claude_dirs()]\n",
     "        dirs = [str(p) for p in discover_claude_dirs()][:1]\n"),

    ("a session is listed once per account that has it",
     "                if not sid or sid in seen:\n",
     "                if not sid:\n"),
]


# A page that says when it leaves is asleep unless it said so.
# tests/test_asleep_tab.py and tests/reconnect_on_show.test.js.
BYE_SERVER_MUTATIONS = [
    ("a page's bye=1 is not recorded",
     "    if ws.query_params.get(\"bye\") == \"1\":\n        _says_bye_ws.add(ws)\n",
     "    if False:\n        _says_bye_ws.add(ws)\n"),

    ("any bye value declares it",
     "ws.query_params.get(\"bye\") == \"1\"",
     "ws.query_params.get(\"bye\")"),

    ("leaving is heard but not recorded",
     "    if msg_type == \"leaving\":\n        _leaving_ws.add(ws)\n        return True\n",
     "    if msg_type == \"leaving\":\n        return True\n"),

    ("leaving is passed on to the chat",
     "    if msg_type == \"leaving\":\n        _leaving_ws.add(ws)\n        return True\n",
     ""),

    ("a page that says bye is judged by the old rule",
     "    if ws in _says_bye_ws:\n        if ws in _leaving_ws:\n",
     "    if False:\n        if ws in _leaving_ws:\n"),

    ("a page that said it was leaving is still asleep",
     "    if ws in _says_bye_ws:\n        if ws in _leaving_ws:\n",
     "    if ws in _says_bye_ws:\n        if False:\n"),

    ("a page that went without a word is not asleep",
     "        _asleep_ws.add(ws)\n        if where:\n            log.info(\"tab for %s went without saying",
     "        if where:\n            log.info(\"tab for %s went without saying"),

    ("the ending of a page that says bye is not explained",
     "log.info(\"tab for %s went without saying it was leaving (close \"",
     "log.info(\"tab for %s went (close \""),

    ("a page that said so is not logged as leaving",
     "log.info(\"tab for %s left (it said so; close code %s)\", where, shown)",
     "pass"),

    ("an old page's leaving is not logged",
     "            log.info(\"tab for %s left (close code %s%s)\", where, shown,\n                     \"\" if ws in _hidden_ws else \"; last said it was visible, \"\n                     \"or never said\")\n",
     "            pass\n"),

    ("a gone page's bye is left behind",
     "    _says_bye_ws.discard(ws)\n    _leaving_ws.discard(ws)\n",
     ""),

    ("the hub does not say it hears leaving",
     "HUB_HEARS = [\"visibility\", \"leaving\", \"dismiss-finished\", \"agent-texts\", \"seen\"]\n",
     "HUB_HEARS = [\"visibility\", \"dismiss-finished\", \"agent-texts\", \"seen\"]\n"),
]

BYE_APP_MUTATIONS = [
    ("the socket does not declare that the tab says bye",
     "    q.push('bye=1');\n",
     ""),

    ("pagehide says nothing",
     "    window.addEventListener('pagehide', _sayLeaving);\n",
     ""),

    ("a hub that does not hear it is sent it",
     "    if (!_hubHears.includes('leaving')) return;\n",
     ""),

    ("a socket already gone is written to",
     "    if (!ws || ws.readyState !== WebSocket.OPEN) return;\n"
     "    try {\n"
     "      ws.send(JSON.stringify({ type: 'leaving' }));",
     "    try {\n"
     "      ws.send(JSON.stringify({ type: 'leaving' }));"),
]


# Nothing says "working" after the hub has gone.
# tests/test_shutdown_status.py and tests/reconnect_on_show.test.js.
SHUTSTATUS_SERVER_MUTATIONS = [
    ("the ticker goes on after the tabs are told",
     "        if _hub_going:\n"
     "            # The tabs have been told the hub is going; see _broadcast_shutdown.\n"
     "            return\n",
     ""),

    ("telling the tabs does not stop the ticker",
     "    global _hub_going\n    _hub_going = True\n",
     "    global _hub_going\n"),

    ("no last status is sent",
     "        await rt.broadcast({\"type\": \"status_update\", \"status\": status})\n"
     "    await broadcast({\"type\": \"server_shutdown\", \"reason\": reason})\n",
     "    await broadcast({\"type\": \"server_shutdown\", \"reason\": reason})\n"),

    ("the last status still says what it was doing",
     "        status.update(busy_class=\"shutdown\", busy_label=\"server stopped\",\n"
     "                      busy_prefix=None, busy_since=None, busy=False,\n"
     "                      connecting=False)\n",
     ""),

    ("the last status keeps its clock",
     "                      busy_prefix=None, busy_since=None, busy=False,\n",
     "                      busy=False,\n"),

    ("a session nobody is viewing is sent one",
     "        if rt.state is None or not rt.clients:\n            continue\n"
     "        try:\n            status = state_to_status_dict(rt.state, rt.config)",
     "        if rt.state is None:\n            continue\n"
     "        try:\n            status = state_to_status_dict(rt.state, rt.config)"),

    ("the last status is sent after the notice",
     "        await rt.broadcast({\"type\": \"status_update\", \"status\": status})\n"
     "    await broadcast({\"type\": \"server_shutdown\", \"reason\": reason})\n",
     "        await broadcast({\"type\": \"server_shutdown\", \"reason\": reason})\n"
     "        await rt.broadcast({\"type\": \"status_update\", \"status\": status})\n"),
]

SHUTSTATUS_APP_MUTATIONS = [
    ("status sent after the notice is applied",
     "      if (_serverShutdown) return;\n      if (msg.status) {\n",
     "      if (msg.status) {\n"),

    ("the notice, giving up or a refusal leaves the stop button up",
     "    Status.restart(null);          // a hub gone, or out of reach, restarts nothing\n"
     "    _nothingRunning();\n",
     "    Status.restart(null);          // a hub gone, or out of reach, restarts nothing\n"),

    ("nothing running still leaves the input busy",
     "    _turnRunning = false;\n    Commands.setBusy(false);\n",
     "    _turnRunning = false;\n"),

    ("/connect after a shutdown still ignores the next hub",
     "    _serverShutdown = false;\n    _retriesExhausted = false;\n    reconnectAttempt = 0;\n",
     "    _retriesExhausted = false;\n    reconnectAttempt = 0;\n"),
]

# --resume with no session: Esc in the terminal picker ends the launch, the
# detach child goes straight to the browser picker, and a hub waiting in its
# picker serves it only to its own session's tab.  tests/test_resume_picker.py.
RESUMEPICKER_SERVER_MUTATIONS = [
    ("Esc in the terminal picker goes on to the browser picker",
     "        elif result is not None:\n"
     "            # A resume picker shown and left with Esc",
     "        elif False:\n"
     "            # A resume picker shown and left with Esc"),

    ("a picker with nothing to pick does not say why",
     "            if result.get(\"message\"):\n"
     "                _tell_launch(result[\"message\"], dialog=own_console)\n"
     "            else:\n",
     "            if False:\n"
     "                _tell_launch(result[\"message\"], dialog=own_console)\n"
     "            else:\n"),

    ("what the picker would have said, in a console of its own, is said nowhere",
     "    if dialog:\n        _show_error_dialog(\"orchestrator2\", message)\n",
     "    if False:\n        _show_error_dialog(\"orchestrator2\", message)\n"),

    ("only a hidden console, not a missing one, gets the dialog",
     "        own_console = not _console_is_visible()\n",
     "        own_console = _console_is_hidden()\n"),

    ("a failed copy says nothing",
     "            if isinstance(result, dict) and result.get(\"message\"):\n"
     "                _tell_launch(result[\"message\"], dialog=own_console)\n",
     ""),

    ("the browser picker opens unexplained",
     "            _tell_launch(\"The terminal session picker could not run, so it opens \"\n"
     "                         \"in the browser instead.\", dialog=False)\n",
     ""),

    ("a picker that gave no answer is not logged",
     "            log.warning(\"the %s picker gave no answer (exit code %s)\", mode, code)\n",
     "            pass\n"),

    ("a launch with no terminal picker does not mark its child",
     "            config = dataclasses.replace(config, browser_picker=True)\n",
     "            pass\n"),

    ("every detach child goes straight to the browser picker",
     "        if cfg.browser_picker:\n            child_argv.append(\"--browser-picker\")\n",
     "        child_argv.append(\"--browser-picker\")\n"),

    ("the detach child shows the terminal picker again",
     "        if cfg.browser_picker:\n            child_argv.append(\"--browser-picker\")\n",
     ""),

    ("the marked child shows the terminal picker anyway",
     "    if cfg.resume == _PICKER_SENTINEL and not cfg.take_over and not cfg.browser_picker:\n",
     "    if cfg.resume == _PICKER_SENTINEL and not cfg.take_over:\n"),

    ("a restart carries the marker",
     '                 "--browser-picker", "--take-over",\n',
     '                 "--take-over",\n'),

    ("the picker's message is lost on its way back",
     '            "message": message if isinstance(message, str) and message else None,\n',
     '            "message": None,\n'),

    ("a picker window closed with X opens the browser picker",
     "        if result is None and code == _CONSOLE_CLOSED:\n",
     "        if False:\n"),

    ("the session still to be picked dead-ends its tab",
     '    if _picker_mode and rt is _default_runtime:\n'
     '        await send_to(ws, {"type": "navigate", "url": _THE_PICKER})\n',
     '    if _picker_mode and rt is _default_runtime:\n'
     '        await send_to(ws, {"type": "system_msg", "subtype": "info",\n'
     '                           "data": {"message": "Select a session to resume."}})\n'),

    ("a joined session's tab is sent to the picker too",
     "    if _picker_mode and rt is _default_runtime:\n",
     "    if _picker_mode:\n"),

    ("the address a picking hub printed lands in the lobby",
     "        elif _picker_mode and _default_runtime is not None:\n",
     "        elif False:\n"),

    ("a session switched to is shown in the lobby",
     '_THE_HUBS_SESSION = "/?rid=default"\n',
     '_THE_HUBS_SESSION = "/"\n'),

    ("the browser picker cannot resume outside picker mode",
     "    if not _picker_mode:\n        # Open in another session of this hub",
     "    if not _picker_mode:\n        return {\"ok\": False, \"error\": \"Not in picker mode\"}\n"
     "        # Open in another session of this hub"),

    ("the picker switches to a session open elsewhere in the hub instead of going to it",
     "        if live is not None and live is not _default_runtime:\n"
     "            return {\"ok\": True, \"session_id\": session_id, \"url\": f\"/?rid={live.rid}\"}\n",
     ""),

    ("a picking hub takes a session open elsewhere in it",
     "    why = await _why_not_resumable(session_id)\n    if why:\n"
     "        return {\"ok\": False, \"error\": why}\n",
     ""),

    ("two picks at once both start the session",
     "    async with _PICK_LOCK:\n        return await _resume_picked(session_id)\n",
     "    return await _resume_picked(session_id)\n"),

    ("the session already shown is torn down and started again",
     "        if not _picker_mode and target == getattr(state, \"session_id\", None):\n"
     "            return True, None\n",
     ""),

    ("a switch puts a second CLI on a session",
     "        why = await _why_not_resumable(target)\n        if why:\n"
     "            return False, why\n",
     ""),

    ("a session open elsewhere in the hub is resumable",
     "    if live is not None and live is not _default_runtime:\n        return (f\"that session",
     "    if False:\n        return (f\"that session"),

    ("a session a move is deleting is resumable",
     "    if sid in _trashing_sids:\n        return (\"that session is being sent",
     "    if False:\n        return (\"that session is being sent"),

    ("a session another process holds is resumable",
     "    if holder is not None:\n"
     "        return f\"another process",
     "    if False:\n"
     "        return f\"another process"),

    ("only the tab that asked is shown the switch",
     "        for viewer in list(_default_runtime.clients):\n",
     "        for viewer in []:\n"),

    ("the browser picker is not told whose sessions it lists",
     '    return {"projects": result, "account": account_label()}\n',
     '    return {"projects": result}\n'),

    ("restart is handled by a helper again",
     '@_route("post", "/api/restart")\nasync def api_restart() -> dict[str, Any]:\n',
     'async def api_restart() -> dict[str, Any]:\n'),

    ("a route takes whatever function its decorator lands on",
     "    if fn.__name__.startswith(\"_\") or not inspect.iscoroutinefunction(fn):\n",
     "    if False:\n"),

    ("a route takes an async helper its decorator lands on",
     "    if fn.__name__.startswith(\"_\") or not inspect.iscoroutinefunction(fn):\n",
     "    if not inspect.iscoroutinefunction(fn):\n"),
]

LOBBYRESTART_MUTATIONS = [
    ("a restart that never ran reads as done (the three weeks)",
     "    if (!resp.ok || !data || data.ok !== true) {\n",
     "    if (data && data.ok === false) {\n"),
]

# The lobby says when its connection is down, and a socket the hub refused is
# not retried with the same missing credential.  tests/reconnect_on_show.test.js,
# "the lobby says when its connection is down".
CONNBAND_APP_MUTATIONS = [
    ("a refused socket is retried like a dropped one",
     "      if (HUB_REFUSALS[e.code]) {\n"
     "        _refused(e.code, e.reason);\n"
     "        return;\n"
     "      }\n",
     ""),

    ("the band outlives the outage",
     "      Lobby.showConnection(null);\n",
     ""),

    ("the lobby is not told a retry is coming",
     "    Lobby.showConnection({ state: 'retrying', attempt: reconnectAttempt,\n"
     "                           max: MAX_RECONNECT_ATTEMPTS });\n",
     ""),

    ("the lobby is not told reconnecting stopped",
     "    Lobby.showConnection(band);\n",
     ""),

    ("the lobby is told the retries ran out as if they had not",
     "                        { state: 'gave-up', attempts: MAX_RECONNECT_ATTEMPTS });",
     "                        { state: 'retrying', attempt: 20, max: 20 });"),

    ("showing the window overrules a refusal",
     "  function _refused(code, reason) {\n",
     "  function _refused(code, reason) {\n    _retriesExhausted = true;\n"),

    ("a reason without a full stop runs into the next sentence",
     "    if (!/[.!?]$/.test(why)) why += '.';\n",
     ""),

    ("the chat is not told when reconnecting stops",
     "    Chat.handleMessage({ type: 'system_msg', subtype, data: { message } });\n",
     ""),

    ("a lockout is told to reload at once",
     "            advice: 'Wait for the lockout to end, then reload the page to sign in again.' },",
     "            advice: 'Reload the page to sign in again.' },"),

    ("a refusal is silent about the prompts a reload discards",
     "      + refusal.advice + queued;",
     "      + refusal.advice;"),

    ("a socket counts as connected on open, so a refused one swallows the queue",
     "      console.log('WebSocket connected');\n",
     "      console.log('WebSocket connected');\n      hubAnswered();\n"),

    ("every message is taken for the hub's first answer",
     "      if (!answered) hubAnswered();",
     "      hubAnswered();"),

    ("a hanging handshake is kept until the OS gives up",
     "      if (sock === ws && sock.readyState === WebSocket.CONNECTING) sock.close();",
     "      if (false) sock.close();"),

    ("the connect timer closes an open socket too",
     "      if (sock === ws && sock.readyState === WebSocket.CONNECTING) sock.close();",
     "      if (sock === ws && sock.readyState !== WebSocket.CLOSED) sock.close();"),

    ("a stuck handshake is waited on",
     "      if (!_handshakeStuck) return;\n      ws.close();\n",
     "      return;\n"),

    ("a fresh handshake is thrown away too",
     "      if (!_handshakeStuck) return;\n",
     ""),

    ("a handshake is never taken for stuck",
     "      if (sock === ws && sock.readyState === WebSocket.CONNECTING) _handshakeStuck = true;",
     "      if (false) _handshakeStuck = true;"),

    ("Retry on an open socket sends /connect, restarting the session's CLI",
     "    if (ws && ws.readyState === WebSocket.OPEN) return;\n    reconnect();",
     "    reconnect();"),

    ("a hub that shut down leaves the lobby showing a live list",
     "                        { state: 'stopped' }, 'info');",
     "                        null, 'info');"),
]

CONNBAND_LOBBY_MUTATIONS = [
    ("Retry reloads the page instead",
     "        else App.retryNow();",
     "        else location.reload();"),

    ("Retry on an open socket sends /connect",
     "        else App.retryNow();",
     "        else App.reconnect();"),

    ("a hub that shut down reads as retrying",
     "    } else if (info.state === 'stopped') {",
     "    } else if (false) {"),

    ("running out of retries reads as still retrying",
     "    } else if (info.state === 'gave-up') {",
     "    } else if (false) {"),

    ("a refusal offers to retry",
     "      label = 'Reload';",
     "      label = 'Retry now';"),

    ("the band never goes",
     "      if (old) old.remove();",
     "      if (old) {}"),
]

# One socket per tab, and a numbered message drawn at most once (2026-10-02:
# a session "is showing a lot of things twice").  tests/reconnect_on_show.test.js,
# "one socket per tab".  There is no mutation for the guard on `onopen`: a
# socket is replaced only once it is closing or closed, and neither ever opens,
# so no test can reach it.  It is there because the rule is "a replaced socket
# has no say", not "no say except", and costs nothing.
ONESOCKET_APP_MUTATIONS = [
    ("a replaced socket still speaks for the tab -- the report",
     "    const own = (handler) => (e) => { if (sock === ws) handler(e); };",
     "    const own = (handler) => handler;"),

    ("a replaced socket's late close opens another socket",
     "    sock.onclose = own((e) => {",
     "    sock.onclose = ((e) => {"),

    ("what a replaced socket still delivers is drawn",
     "    sock.onmessage = own((e) => {",
     "    sock.onmessage = ((e) => {"),

    ("a replaced socket's failure is logged as the tab's",
     "    sock.onerror = own((e) => {",
     "    sock.onerror = ((e) => {"),

    ("a prompt sent on the replaced socket gets the new one closed",
     "    _clearPromptWatchdog();\n    // Likewise a catch-up that socket was delivering",
     "    // Likewise a catch-up that socket was delivering"),

    ("a numbered message delivered twice is drawn twice",
     "      if (msg.seq <= _stream.seq) return;\n",
     ""),

    ("only an older number counts as a repeat, so the latest is drawn twice",
     "      if (msg.seq <= _stream.seq) return;\n",
     "      if (msg.seq < _stream.seq) return;\n"),
]

# Which session a claude process holds (2026-10-09: "'sessions' was showing
# 'os b' under 'recent' and not under 'running' even though it was 'working'
# right then").  tests/test_proc_guard.py.
HOLDERS_MUTATIONS = [
    ("--resume=<id>, the form the SDK passes, is not read -- the report",
     "            if arg.startswith(flag + \"=\"):\n",
     "            if False:\n"),

    ("--resume <id>, the form typed in a terminal, is not read",
     "            if arg == flag and i + 1 < len(argv) and not argv[i + 1].startswith(\"-\"):\n",
     "            if False:\n"),

    ("a dash-leading token after --resume is taken for the session",
     "and i + 1 < len(argv) and not argv[i + 1].startswith(\"-\"):\n",
     "and i + 1 < len(argv):\n"),

    ("-r, --resume's short form, is not read",
     "        for flag in (\"--resume\", \"-r\"):\n",
     "        for flag in (\"--resume\",):\n"),

    ("advertisements are not read, so a fresh session is never held elsewhere",
     "            sid = advertised.get(pid) or _resumed_session(argv)\n",
     "            sid = _resumed_session(argv)\n"),

    ("the command line outranks the advertisement",
     "            sid = advertised.get(pid) or _resumed_session(argv)\n",
     "            sid = _resumed_session(argv) or advertised.get(pid)\n"),

    ("an advertisement whose pid now belongs to another process counts",
     "                if abs(p.create_time() - started) > 1.0:\n",
     "                if False:\n"),

    ("an advertisement whose pid is not a claude counts",
     "                if not p.name().lower().startswith(\"claude\"):\n                    continue\n                started",
     "                if False:\n                    continue\n                started"),

    ("our own CLI is held elsewhere",
     "            pid = proc.info[\"pid\"]\n            if pid in mine:\n                continue\n",
     "            pid = proc.info[\"pid\"]\n"),
    # Skipping forks is the forkskip target's.
]

# Ending a session ends what it started (2026-10-09: "after closing my os
# sessions, it didn't stop those sessions' background processes").
# tests/test_session_job.py.
SESSIONJOB_MUTATIONS = [
    ("the session job allows breakaway, so Git Bash lets programs out",
     "            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE\n",
     "            info.BasicLimitInformation.LimitFlags = (\n"
     "                _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | _JOB_OBJECT_LIMIT_BREAKAWAY_OK)\n"),

    ("the session job is not kill-on-close, so ending it kills nothing",
     "            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE\n",
     "            info.BasicLimitInformation.LimitFlags = 0\n"),

    ("the CLI is never put in the job",
     "                if not k32.AssignProcessToJobObject(job, proc):\n",
     "                if False:\n"),

    ("end() lets go of the job without closing it",
     "        _kernel32().CloseHandle(self._handle)\n        self._handle = None\n",
     "        self._handle = None\n"),
]

SESSIONJOB_BRIDGE_MUTATIONS = [
    ("connect never puts the CLI in a job",
     "                    self._adopt_session_job()\n                    # Log the handshake",
     "                    # Log the handshake"),

    ("the job made is not the CLI's",
     "        self._session_job = proc_guard.SessionJob.adopt(self._cli_pid())\n",
     "        self._session_job = None\n"),

    ("disconnect never ends the job -- the report",
     "        # its transcript: whatever the tree walk could not see.\n        self._end_session_job(cli_pid)\n",
     "        # its transcript: whatever the tree walk could not see.\n"),

    ("the job is ended before the SDK has stopped the CLI",
     "        try:\n            await self.client.disconnect()\n        except Exception:\n"
     "            # Not fatal",
     "        self._end_session_job(cli_pid)\n"
     "        try:\n            await self.client.disconnect()\n        except Exception:\n"
     "            # Not fatal"),

    ("a job whose client is already gone is left running",
     "            # No CLI left to stop, but whatever it started may still run.\n"
     "            self._end_session_job(None)\n",
     ""),

    ("a new CLI keeps the last one's job",
     "        # A job still held belongs to a CLI nothing drives any more.\n"
     "        self._end_session_job(None)\n",
     ""),
]

# The sweep works in a copy, never the project (2026-10-02: a backup taken
# mid-sweep restored copy_session.py as a mutant).  tests/test_mutate_tool.py.
# Every anchor here contains a real newline, which its own entry below spells
# as an escape, so no anchor can match the list that names it.
MUTATE_TOOL_MUTATIONS = [
    ("a node suite passes on its exit code alone",
     "        if p.returncode != 0 or (runner == \"node\" and not _all_passed(_decoded(p.stdout))):\n",
     "        if p.returncode != 0:\n"),
    ("a summary anywhere in a suite's output counts",
     "    m = re.fullmatch(r\"(\\d+)/(\\d+) passed\", lines[-1].strip()) if lines else None\n",
     "    m = re.search(r\"(\\d+)/(\\d+) passed\", output)\n"),
    ("a summary of tests that failed counts",
     "    return bool(m) and int(m.group(1)) == int(m.group(2)) > 0\n",
     "    return bool(m)\n"),

    ("the sweep mutates the project, not the copy -- the report",
     "            missed = sweep(label, src_rel, test_rel, mutations, runner,\n"
     "                           root=scratch, only=only)\n",
     "            missed = sweep(label, src_rel, test_rel, mutations, runner,\n"
     "                           root=ROOT, only=only)\n"),

    ("the copy is never deleted",
     "    finally:\n        _rmtree(scratch)\n",
     "    finally:\n        pass\n"),

    ("a copy that fails halfway is left behind",
     "    except BaseException:\n        _rmtree(scratch)\n        raise\n",
     "    except BaseException:\n        raise\n"),

    ("a killed run's copy is never deleted",
     "        if pid is not None and path.is_dir() and not psutil.pid_exists(pid):\n"
     "            _rmtree(path)\n",
     "        if False:\n            _rmtree(path)\n"),

    ("a running sweep's copy is deleted from under it",
     "and not psutil.pid_exists(pid):\n            _rmtree(path)\n",
     ":\n            _rmtree(path)\n"),

    ("a name with no pid in it is read as having one",
     "    return int(pid) if pid.isdigit() and sep else None\n",
     "    return int(pid) if pid.isdigit() else None\n"),

    ("a read-only file strands the copy",
     "        os.chmod(failed, stat.S_IWRITE)\n        func(failed)\n",
     "        raise OSError(failed)\n"),

    ("ignored files are copied: logs, caches, a stray nul",
     '"ls-files", "-z", "--cached", "--others",\n             "--exclude-standard"],\n',
     '"ls-files", "-z", "--cached", "--others"],\n'),

    ("an untracked new file is left out of the copy",
     '"ls-files", "-z", "--cached", "--others",\n',
     '"ls-files", "-z", "--cached",\n'),

    ("node_modules is left out, so the jsdom suites cannot run",
     '        if (root / "node_modules").is_dir():\n',
     "        if False:\n"),

    ("without git, logs and bytecode are copied",
     '            if name.endswith((".log", ".pyc")) or name.lower() == "nul":\n',
     "            if False:\n"),

    ("without git, .git and the caches are copied",
     "        dirnames[:] = [d for d in dirnames if d not in _NOT_PROJECT_DIRS]\n",
     "        dirnames[:] = list(dirnames)\n"),

    ("a scratch directory inside the project is allowed",
     "    if parent.resolve().is_relative_to(root.resolve()):\n",
     "    if False:\n"),

    ("bytecode is written, so a same-size mutant can run the old code",
     '    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", ORCH2_NO_DIALOG="1")\n',
     '    env = dict(os.environ, ORCH2_NO_DIALOG="1")\n'),
    ("a sweep's runs may show the user a dialog",
     '    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", ORCH2_NO_DIALOG="1")\n',
     '    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")\n'),

    ("a failing baseline does not say why",
     "    if not run(runner, test_rel, root, show_failure=True):\n",
     "    if not run(runner, test_rel, root):\n"),
    ("a failing baseline reads as every mutant of its target caught",
     "        print(\"BASELINE FAILS -- fix that first\")\n        return None\n",
     "        print(\"BASELINE FAILS -- fix that first\")\n        return []\n"),
    ("the mutants of a target whose baseline fails are counted as tried",
     "            if missed is None:\n                failed.append(label)\n"
     "                continue\n"
     "            total += len(mutations) if only is None else len(only)\n",
     "            total += len(mutations) if only is None else len(only)\n"
     "            if missed is None:\n                failed.append(label)\n"
     "                continue\n"),
    ("the summary does not say which target's baseline fails",
     "    for label in failed:\n"
     "        print(f\"  BASELINE FAILS: {label}, so none of its mutants was tried\")\n",
     ""),
    ("a run whose only failure is a baseline exits 0",
     "    return 1 if survivors or failed else 0\n",
     "    return 1 if survivors else 0\n"),

    ("each mutant is built on the one before",
     "            mutant = original.replace(old, new)\n",
     "            original = mutant = original.replace(old, new)\n"),

    ("line endings are not kept",
     '            src.write_bytes((mutant.replace("\\n", "\\r\\n") if crlf\n',
     '            src.write_bytes((mutant.replace("\\n", "\\r\\n") if False\n'),

    ("the source is not put back for the next target",
     "    finally:\n        src.write_bytes(raw)\n",
     "    finally:\n        pass\n"),

    ("a leftover .mutbak is ignored, and a mutant is copied as the source",
     "    left = _left_mutated(ROOT)\n    if left:\n",
     "    left = _left_mutated(ROOT)\n    if False:\n"),

    ("Python mutants are run unchecked, so a SyntaxError counts as a catch",
     "            if py:\n                why = _fails_everywhere(",
     "            if False:\n                why = _fails_everywhere("),

    ("JavaScript mutants are run unchecked, so a SyntaxError counts as a catch",
     "            elif js:\n                try:\n",
     "            elif False:\n                try:\n"),

    ("a node that fails for its own reasons is read as a SyntaxError, and "
     "refuses a mutant that parses",
     "    if p.returncode == _JS_SYNTAX_EXIT:\n",
     "    if True:\n"),

    ("one mutant node cannot check ends the whole run",
     "                except _Unchecked as exc:\n"
     '                    print(f"    run unchecked: {exc}")\n',
     "                except ZeroDivisionError as exc:\n"
     '                    print(f"    run unchecked: {exc}")\n'),

    ("a JavaScript mutant that does not parse is run like any other",
     "    if p.returncode == 0:\n        return None\n",
     "    if True:\n        return None\n"),

    ("a JavaScript target that does not parse has every mutant refused",
     "                      \"so its mutants are run unchecked\")\n"
     "                js = False\n",
     "                      \"so its mutants are run unchecked\")\n"),

    ("a mutant that does not compile is run like any other",
     '        return f"mutant does not compile: {exc.msg}, line {exc.lineno}"\n',
     "        return None\n"),

    ("a mutant only the compiler rejects (a break outside a loop) is run",
     '    compile(tree, filename, "exec")\n',
     ""),

    ("a target that does not compile ends the whole run",
     "                  \"so its mutants are run unchecked\")\n"
     "            py = False\n",
     "                  \"so its mutants are run unchecked\")\n"
     "            raise\n"),

    ("a mutant naming something undefined is run like any other",
     "    return f\"mutant names undefined {', '.join(new)}\" if new else None\n",
     "    return None\n"),

    ("what the original leaves undefined is blamed on every mutant",
     "    new = sorted((now or set()) - (undefined or set()))\n",
     "    new = sorted(now or set())\n"),

    # Its output: a name a cp1252 pipe cannot encode, and a suite's output
    # written in cp1252.
    ("run as a program, it writes what the pipe defaults to",
     "    _utf8_stdio()\n    try:\n        return main(argv)",
     "    try:\n        return main(argv)"),

    ("a name the pipe cannot encode is escaped rather than written",
     "            reconfigure(encoding=\"utf-8\", errors=\"backslashreplace\")",
     "            reconfigure(errors=\"backslashreplace\")"),

    ("a suite's cp1252 output is read as UTF-8",
     "        return output.decode(locale.getpreferredencoding(False), \"replace\")",
     "        return output.decode(\"utf-8\", \"replace\")"),

    # Sweeping only some mutants: by index, by name, or those changed since a
    # revision -- and never a silent "0/0", nor a report that misstates them.
    ("a narrowed sweep tries every mutant of its target",
     "            if wanted is not None and i not in wanted:\n                continue\n",
     ""),
    ("the sweep is not told the choice, and tries every mutant",
     "                           root=scratch, only=only)\n",
     "                           root=scratch)\n"),
    ("a narrowed sweep counts every mutant of its target as tried",
     "    tried = len(mutations) if only is None else len(only)\n",
     "    tried = len(mutations)\n"),
    ("the overall count counts every mutant of a narrowed target",
     "            total += len(mutations) if only is None else len(only)\n",
     "            total += len(mutations)\n"),
    ("a narrowed sweep's heading and count do not say which mutants it tried",
     "    chosen = \"\" if only is None else f\", mutants {_spans(only)} of {len(mutations)}\"\n",
     "    chosen = \"\"\n"),

    ("a range leaves out its last index",
     "        chosen.update(range(first, last + 1))\n",
     "        chosen.update(range(first, last))\n"),
    ("an index past a target's last is taken",
     "        if first < 1 or last > count:\n",
     "        if first < 1:\n"),
    ("index 0 is taken",
     "        if first < 1 or last > count:\n",
     "        if last > count:\n"),
    ("a range that runs backwards is taken, as nothing",
     "        if first > last:\n",
     "        if False:\n"),
    ("an index followed by more is taken as the index",
     "    for part in spec.split(\",\"):\n        m = re.fullmatch(",
     "    for part in spec.split(\",\"):\n        m = re.match("),
    ("the choice is written one index at a time, never as a range",
     "        if runs and runs[-1][1] == i - 1:\n",
     "        if False:\n"),
    ("a target named twice is swept with its last choice alone",
     "        if label in chosen:\n            before = chosen[label]\n",
     "        if False:\n            before = chosen[label]\n"),
    ("a target named alone after a choice of it keeps the choice",
     "            these = (None if before is None or these is None\n",
     "            these = (before if these is None else None if before is None\n"),
    ("targets split by an option are refused",
     "        opts = _parser().parse_intermixed_args(argv[1:])\n",
     "        opts = _parser().parse_args(argv[1:])\n"),
    ("a run that narrows nothing lists every mutant as chosen",
     "    if not names and changed_since is None:\n        return chosen, []\n",
     ""),

    ("--name matches only in its own case",
     "        folded = [n.casefold() for n in names]\n",
     "        folded = list(names)\n"),
    ("a --name that matches no mutant is let pass, even when then nothing is swept",
     "        if missing:\n            raise SelectionError(\n",
     "        if False:\n            raise SelectionError(\n"),
    ("a --name matching nothing of the targets asked for is said to match no "
     "target's",
     "    where = \"of the targets asked for\" if asked else \"of any target\"\n",
     "    where = \"of any target\"\n"),
    ("a target none of whose mutants is chosen is swept with none",
     "    return {label: these for label, these in narrowed.items() if these}, notes\n",
     "    return narrowed, notes\n"),
    ("a target the names left nothing of is looked at for changes, its suites named",
     "        narrowed = {label: these for label, these in narrowed.items() if these}\n",
     ""),

    ("nothing changed since a revision sweeps nothing and calls it a pass",
     "        if not any(narrowed.values()):\n",
     "        if False:\n"),
    ("a revision git does not know is not said to be one, only that git failed",
     "    commit = _git(root, \"rev-parse\", \"--verify\", \"--quiet\", f\"{rev}^{{commit}}\",\n"
     "                  unsaid=f\"--changed-since {rev}: git knows no such revision \"\n"
     "                         f\"in {root}\").decode(\"ascii\").strip()\n",
     "    commit = rev\n"),
    ("a revision git does not know is said in git's words: Needed a single revision",
     "\"rev-parse\", \"--verify\", \"--quiet\", f\"{rev}^{{commit}}\",\n",
     "\"rev-parse\", \"--verify\", f\"{rev}^{{commit}}\",\n"),
    ("a failure git says why of is said to be a revision it does not know",
     "        raise SelectionError(unsaid if unsaid and not said else\n",
     "        raise SelectionError(unsaid if unsaid else\n"),
    ("below its repository's top, the files changed are named from the top",
     "\"--name-only\", \"--relative\", commit)\n",
     "\"--name-only\", commit)\n"),
    ("below its repository's top, the tool at a revision is looked for at the top",
     "    code = _git(root, \"show\", f\"{commit}:./{TOOL_REL}\")\n",
     "    code = _git(root, \"show\", f\"{commit}:{TOOL_REL}\")\n"),
    ("a diff.interHunkContext widens a change to the lines between its hunks",
     "    diff = _git(root, \"diff\", \"-U0\", \"--inter-hunk-context=0\", \"--no-color\",\n",
     "    diff = _git(root, \"diff\", \"-U0\", \"--no-color\",\n"),
    ("the mutants added or changed since are not chosen",
     "            fresh = {i for i in these if tuple(mutations[i - 1]) not in before}\n",
     "            fresh = set()\n"),
    ("the mutants at a revision are read from the tool as it is now",
     "        return dict(module.TARGETS)\n",
     "        return dict(TARGETS)\n"),
    ("where the tool was not, its mutants are taken to have been as now",
     "    then = _targets_at(commit, root) if TOOL_REL in had else {}\n",
     "    then = _targets_at(commit, root) if TOOL_REL in had else TARGETS\n"),
    ("a target pointed at another source keeps its mutants' age",
     "        if old is None or (old[0], old[1]) != (src_rel, test_rel):\n",
     "        if old is None:\n"),
    ("a target given other suites keeps its mutants' age",
     "        if old is None or (old[0], old[1]) != (src_rel, test_rel):\n",
     "        if old is None or old[0] != src_rel:\n"),
    ("a file git did not have is taken as unchanged",
     "        return rel not in had or rel in differ\n",
     "        return rel in differ\n"),
    ("a file changed since is taken as unchanged",
     "        return rel not in had or rel in differ\n",
     "        return rel not in had\n"),
    ("a file git did not have has no line changed",
     "    if not tracked:\n        return text, [(1, text.count(\"\\n\") + 1)]\n",
     "    if not tracked:\n        return text, []\n"),
    ("--changed-since matches anchors against a CRLF file's raw text",
     "        text = (root / rel).read_bytes().decode(\"utf-8\").replace(\"\\r\\n\", \"\\n\")\n",
     "        text = (root / rel).read_bytes().decode(\"utf-8\")\n"),
    ("an anchor no longer found exactly once is not chosen",
     "                if text.count(anchor) != 1:\n                    fresh.add(i)\n",
     "                if text.count(anchor) != 1:\n"),
    ("an anchor is taken to start a line early",
     "                first = text.count(\"\\n\", 0, start) + 1\n",
     "                first = text.count(\"\\n\", 0, start)\n"),
    ("an anchor ending in a newline is taken to reach the line after it",
     "                last = text.count(\"\\n\", 0, start + len(anchor) - 1) + 1\n",
     "                last = text.count(\"\\n\", 0, start + len(anchor)) + 1\n"),
    ("an anchor on a changed line is not chosen",
     "                if any(a <= last and b >= first for a, b in spans):\n",
     "                if False:\n"),
    ("a hunk whose count is not said, one line, is taken for a deletion",
     "        start, n = int(m.group(1)), 1 if m.group(2) is None else int(m.group(2))\n",
     "        start, n = int(m.group(1)), 0 if m.group(2) is None else int(m.group(2))\n"),
    ("a deletion is placed a line early",
     "        spans.append((start, start + n - 1) if n else (start + 1, start))\n",
     "        spans.append((start, start + n - 1) if n else (start, start - 1))\n"),
    ("a suite changed since is not said",
     "            if changed(t):\n                suites.setdefault(t, []).append(label)\n",
     "            if False:\n                suites.setdefault(t, []).append(label)\n"),
    ("a test helper changed since is not said",
     "    if helpers:\n        notes += ",
     "    if False:\n        notes += "),
    ("a node suite is taken for a test helper",
     "_SUITE = re.compile(r\"test_.*\\.py|.*\\.test\\.js\")\n",
     "_SUITE = re.compile(r\"test_.*\\.py\")\n"),
    ("a pytest suite is taken for a test helper",
     "_SUITE = re.compile(r\"test_.*\\.py|.*\\.test\\.js\")\n",
     "_SUITE = re.compile(r\".*\\.test\\.js\")\n"),
    ("a suite's directory is read as part of its name, so it is taken for a helper",
     "                     and not _SUITE.fullmatch(rel.rpartition(\"/\")[2]))\n",
     "                     and not _SUITE.fullmatch(rel))\n"),
    ("a file changed outside tests/ is taken for a test helper",
     "    helpers = sorted(rel for rel in differ if rel.startswith(\"tests/\")\n",
     "    helpers = sorted(rel for rel in differ if rel\n"),

    ("a narrowed run does not list its choice",
     "    if all(these is None for these in chosen.values()):\n        return []\n",
     "    if True:\n        return []\n"),
    ("a whole run lists its targets as a choice",
     "    if all(these is None for these in chosen.values()):\n",
     "    if False:\n"),
    ("the choice is listed without the mutants' names",
     "        lines += [f\"    {i:3}. {mutations[i - 1][0]}\" for i in these]\n",
     ""),
    ("the changed suites are not said with the choice",
     "    return lines + notes\n",
     "    return lines\n"),
    ("what was chosen is not said before the sweep",
     "    described = _describe(chosen, notes)\n    if described:\n"
     "        print(\"\\n\".join(described))\n",
     "    described = _describe(chosen, notes)\n"),
    ("the summary does not say what was chosen",
     "caught overall\")\n    if described:\n        print(\"\\n\".join(described))\n",
     "caught overall\")\n"),
]


# An opened session leaves a cut-off turn waiting, and says so (2026-09-29).
# tests/test_cut_off_turn.py, tests/test_resume_interrupted_turn.py,
# tests/test_lost_bg_tasks.py, tests/history_backfill.test.js.
CUTOFF_SESSION_MUTATIONS = [
    ("a tool call that never came back is not seen",
     "            if pending:\n                stop, tool = i,",
     "            if False:\n                stop, tool = i,"),

    ("a turn that ended on an API error is called cut off",
     "            if rec.get(\"isApiErrorMessage\"):\n                return None",
     "            if False:\n                return None"),

    ("the model's last word is looked past, so a finished session is called cut off",
     "            if said:\n                return None",
     "            if False:\n                return None"),

    ("output that had only begun is taken for the model's last word",
     "            continue                  # thinking, or nothing yet: keep looking",
     "            return None"),

    ("a result the model never answered is not seen",
     "        if _has_tool_result(rec):\n            stop = i                  # a result the model never answered",
     "        if False:\n            stop = i                  # a result the model never answered"),

    ("a slash command is taken for a prompt owed a reply",
     "        if _record_text(msg).startswith(_COMMAND_RECORD_PREFIXES):\n"
     "            continue                  # a command, not a prompt\n",
     ""),

    ("an earlier resume's bookkeeping is taken for the turn",
     "        if _is_cli_resume_bookkeeping(rec):\n            continue\n        t = rec.get(\"type\")",
     "        t = rec.get(\"type\")"),

    ("the CLI's report of dead tasks is not recognised",
     "_CLI_ORPHAN_REPORT = \"didn't finish before the previous session ended\"",
     "_CLI_ORPHAN_REPORT = \"didn't finish before the previous session ended-no\""),

    ("the CLI's placeholder is taken for the model's last word",
     "    if t == \"assistant\" and isinstance(msg, dict) \\\n"
     "            and msg.get(\"model\") == \"<synthetic>\" \\\n"
     "            and _record_text(msg) == CLI_NO_RESPONSE:\n        return True\n",
     ""),

    ("a prompt sent mid-turn is not seen",
     "                stop = i              # a prompt sent mid-turn, never answered\n                break",
     "                continue"),

    ("a skill's text behind its command is taken for the prompt",
     "    if kind in (\"summary\", \"tool_result\", \"bookkeeping\", \"meta\"):",
     "    if kind in (\"summary\", \"tool_result\", \"bookkeeping\"):"),

    ("a command's line is shown as its raw record",
     "            text = _command_line(text) or \"\"",
     "            text = text"),

    ("the prompt of a turn older than the tail is never looked for",
     "    if start > 0:\n        found = _turn_start_before(jsonl, start)",
     "    if False:\n        found = _turn_start_before(jsonl, start)"),

    ("a compaction summary is taken for the prompt",
     "    if rec.get(\"isCompactSummary\"):\n        return \"summary\"\n",
     ""),

    ("a subagent's record is taken for the session's",
     "        if isinstance(rec, dict) and not rec.get(\"isSidechain\") \\\n",
     "        if isinstance(rec, dict) \\\n"),

    ("the notice does not say what to do",
     "    return text + (\" It won't carry on by itself: send ",
     "    return text + (\" send "),

    ("a long prompt is quoted whole",
     "        if len(line) > 80:",
     "        if False:"),

    ("a turn that stopped after its tool finished is said to be running it",
     "    if info.get(\"phase\") == \"tool\" and tool:",
     "    if tool:"),

    ("another day's time reads as today's",
     "    if when.date() == now.date():\n        return clock",
     "    if True:\n        return clock"),

    ("history draws the CLI's prompt as the user's -- the 2026-09-06 report",
     "                if rec.get(\"isMeta\") and text == CLI_CONTINUE_PROMPT:\n"
     "                    classified = \"injected_prompt\"\n",
     ""),

    ("history draws a prompt the user typed as the CLI's",
     "                if rec.get(\"isMeta\") and text == CLI_CONTINUE_PROMPT:",
     "                if text == CLI_CONTINUE_PROMPT:"),

    ("history draws the placeholder as the model refusing",
     "            if msg.get(\"model\") == \"<synthetic>\" \\\n"
     "                    and _record_text(msg) == CLI_NO_RESPONSE:\n                messages.append({",
     "            if False:\n                messages.append({"),

    ("history hides a real reply that happens to say the same",
     "            if msg.get(\"model\") == \"<synthetic>\" \\\n"
     "                    and _record_text(msg) == CLI_NO_RESPONSE:\n                messages.append({",
     "            if _record_text(msg) == CLI_NO_RESPONSE:\n                messages.append({"),
]

CUTOFF_BRIDGE_MUTATIONS = [
    ("an opened session's cut-off turn is never looked for",
     "                cut_off=not self._finishing_cut_off_turn)",
     "                cut_off=False)"),

    ("a recovery announces a turn its CLI is about to finish",
     "                cut_off=not self._finishing_cut_off_turn)",
     "                cut_off=True)"),

    ("the cut-off turn is found and never mentioned",
     "            await self._post_open_notice(\"warning\", describe_cut_off_turn(cut_off))",
     "            pass"),

    ("a tab that attaches later is not told",
     "        self.state.open_notices.append(notice)\n",
     ""),

    ("a new connect keeps what the last one said",
     "        self.state.open_notices = []\n        await self._report_lost_bg_tasks(resume_sid)",
     "        await self._report_lost_bg_tasks(resume_sid)"),

    ("the call to action comes before the dead tasks, above them",
     "        self.state.open_notices = []\n"
     "        await self._report_lost_bg_tasks(resume_sid)\n"
     "        if cut_off:\n"
     "            log.warning(\n"
     "                \"opened with its last turn cut off at %s (%s %s): left waiting\",\n"
     "                cut_off.get(\"stopped\"), cut_off.get(\"phase\"),\n"
     "                cut_off.get(\"tool\") or \"-\")\n"
     "            await self._post_open_notice(\"warning\", describe_cut_off_turn(cut_off))\n",
     "        self.state.open_notices = []\n"
     "        if cut_off:\n"
     "            await self._post_open_notice(\"warning\", describe_cut_off_turn(cut_off))\n"
     "        await self._report_lost_bg_tasks(resume_sid)\n"),

    ("a ghost turn leaves the open's notices to be replayed",
     "        # The session is working again, so what it said when it was opened is\n"
     "        # history -- as in run_turn.\n"
     "        state.open_notices = []\n",
     ""),

    ("a turn of ours leaves the open's notices to be replayed",
     "        self._unprompted_resume_pending = False\n"
     "        state.open_notices = []\n",
     "        self._unprompted_resume_pending = False\n"),

    ("a turn of ours ends them as it starts, so one whose prompt is not "
     "sent leaves a tab attaching later untold",
     "        # A resume after a usage limit is the hub's prompt of that origin.\n",
     "        state.open_notices = []\n"
     "        # A resume after a usage limit is the hub's prompt of that origin.\n"),
]

CUTOFF_SERVER_MUTATIONS = [
    ("a tab that attaches after the open is not told",
     "    for notice in list(getattr(state, \"open_notices\", None) or []):\n"
     "        await send_to(ws, {\"type\": \"system_msg\", **notice})",
     ""),

    ("a runtime ignores what it was opened for",
     "    if resume_interrupted_turn is not None:\n"
     "        overrides[\"resume_interrupted_turn\"] = bool(resume_interrupted_turn)",
     ""),

    ("a launch that joins a hub drops the flag",
     "        \"resume_interrupted_turn\": cfg.resume_interrupted_turn,\n",
     ""),

    ("the flag is not put on the wire",
     "        \"resume_interrupted_turn\": bool(resume_interrupted_turn),\n",
     ""),

    ("the hub ignores the launch's flag",
     "    resume_interrupted_turn = body.get(\"resume_interrupted_turn\") is True",
     "    resume_interrupted_turn = False"),

    ("anything truthy on the wire turns it on",
     "    resume_interrupted_turn = body.get(\"resume_interrupted_turn\") is True",
     "    resume_interrupted_turn = bool(body.get(\"resume_interrupted_turn\"))"),

    ("the hub does not pass it to the session it opens",
     "                                   resume_interrupted_turn=resume_interrupted_turn,\n",
     "                                   resume_interrupted_turn=None,\n"),

    ("a moved session abandons the turn the move cut",
     "            agent_labels=carry[\"agent_labels\"],\n"
     "            resume_interrupted_turn=True, api_key=carry[\"api_key\"],\n",
     "            agent_labels=carry[\"agent_labels\"], api_key=carry[\"api_key\"],\n"),

    ("an original reopened after a failed move abandons it",
     "                agent_labels=carry[\"agent_labels\"],\n"
     "                resume_interrupted_turn=True, api_key=carry[\"api_key\"],\n",
     "                agent_labels=carry[\"agent_labels\"], api_key=carry[\"api_key\"],\n"),
]

CUTOFF_CONFIG_MUTATIONS = [
    ("--resume-interrupted-turn is on by default -- the report",
     "        action=\"store_true\",\n        default=False,\n        help=(\n"
     "            \"When you open a session whose last turn was cut off",
     "        action=\"store_true\",\n        default=True,\n        help=(\n"
     "            \"When you open a session whose last turn was cut off"),

    ("a Config built by hand finishes the turn",
     "    resume_interrupted_turn: bool = False",
     "    resume_interrupted_turn: bool = True"),
]

CUTOFF_CHAT_MUTATIONS = [
    ("what arrives while a session loads is drawn above its history again",
     "    if ((_replayInProgress || _loadingEl || _catchingUp)\n",
     "    if ((_replayInProgress || _catchingUp)\n"),

    ("the end of loading is held too, so loading never ends",
     "    ['history', 'history_prepend', 'session_loading', 'clear_screen']);",
     "    ['history', 'history_prepend', 'clear_screen']);"),

    ("held for a history that is not coming",
     "        if (!msg.on) _flushPending();   // no history is coming after all\n",
     ""),

    ("held behind an empty history",
     "    if (!messages || !messages.length) { _flushPending(); return; }",
     "    if (!messages || !messages.length) return;"),

    ("what was held for a session left behind is drawn in the next",
     "    // Held back for the view being wiped; drawn now, they would land in the\n"
     "    // next one.\n"
     "    if (!keepHeld) _pendingMessages = [];\n",
     ""),

    ("a replay that ends while the next session loads draws its messages early",
     "    if (_replayInProgress || _loadingEl || _catchingUp) return;\n"
     "    const pending = _pendingMessages;",
     "    if (_replayInProgress || _catchingUp) return;\n"
     "    const pending = _pendingMessages;"),
]


# A file too large for the stream, and what the recovery said (2026-10-01).
# tests/test_dead_cli_recovery.py.
DEADCLI_LIMIT_MUTATIONS = [
    ("the limit is back to 10 MB, under the report's 10.4 MB file",
     "MAX_SDK_MESSAGE_BYTES = 256 * 1024 * 1024",
     "MAX_SDK_MESSAGE_BYTES = 10 * 1024 * 1024"),
]

DEADCLI_BTW_MUTATIONS = [
    ("a /btw fork reads at the old limit",
     "        \"max_buffer_size\": MAX_SDK_MESSAGE_BYTES,",
     "        \"max_buffer_size\": 10 * 1024 * 1024,"),
]

DEADCLI_RECOVERY_MUTATIONS = [
    ("the session reads at the old limit",
     "            \"max_buffer_size\": MAX_SDK_MESSAGE_BYTES,",
     "            \"max_buffer_size\": 10 * 1024 * 1024,"),

    ("what the detector saw kill it is not kept",
     "        self._transport_dead = True\n        self._death_reason = why\n",
     "        self._transport_dead = True\n"),

    ("the turn's own failure is shown -- the report",
     "        shown = _death_explained(self._death_reason or why)",
     "        shown = _death_explained(why)"),

    ("the reason is carried on to the next death",
     "        self._death_reason = None\n\n        if not self._may_auto_reconnect():",
     "\n        if not self._may_auto_reconnect():"),

    ("the buffer error is shown in the SDK's words",
     "    if \"exceeded maximum buffer size\" in (reason or \"\"):",
     "    if False:"),

    ("a ghost turn outlives its CLI, reading working for good -- the report",
     "            if self.state.busy and not self.turn_active.is_set():\n"
     "                self._abandon_ghost_turn(\"its CLI was stopped\")",
     "            pass"),

    ("a turn of ours is closed under it",
     "            if self.state.busy and not self.turn_active.is_set():\n"
     "                self._abandon_ghost_turn(\"its CLI was stopped\")",
     "            if self.state.busy:\n"
     "                self._abandon_ghost_turn(\"its CLI was stopped\")"),

    ("closing a ghost turn leaves it busy",
     "        state.busy = False\n"
     "        state.turn_started_at = None\n"
     "        state.active_tools.clear()\n"
     "        self._ghost_settled.set()\n",
     "        state.turn_started_at = None\n"
     "        state.active_tools.clear()\n"
     "        self._ghost_settled.set()\n"),

    ("abandoning a ghost turn does not close it: it reads working, and a "
     "prompt waits on its end",
     "        elapsed = self._close_ghost_turn()\n"
     "        log.warning(\"ghost turn abandoned",
     "        elapsed = 0.0\n"
     "        log.warning(\"ghost turn abandoned"),

    ("a death mid-turn is answered with re-send your last prompt -- the report",
     "        if self._last_reconnect_recovered:\n            text = (",
     "        if False:\n            text = ("),

    ("whether the reconnect finished a turn is not recorded",
     "        self._last_reconnect_recovered = recovering\n",
     ""),

    ("it does not warn that a step may be repeated -- the report's double edit",
     "                    \"Its last steps may not have been saved before it died, \"\n"
     "                    \"so it may repeat one that was already done.\")",
     "                    \"\")"),
]


# A run of tools collapsing leaves something on screen.
# tests/collapse_view.test.js.
COLLAPSE_VIEW_MUTATIONS = [
    ("a run that filled the view is held still on the space it left -- blank",
     "    if (_wasPinned && _textAboveShown) {\n",
     "    if (_wasPinned) {\n"),

    ("no collapse holds the text above it still",
     "    if (_wasPinned && _textAboveShown) {\n",
     "    if (false) {\n"),

    ("a hidden window measures what nobody sees",
     "      && !_hidden();\n",
     "      ;\n"),
]

# A tab Chrome had frozen "replays the recent history fairly slowly" when it is
# shown again (2026-10-10): its backlog was drawn a message at a time, with a
# repaint and a layout or more between, and a view following the bottom
# stopped following partway.  tests/history_backfill.test.js, "following
# through a burst".  No mutation for endCatchUp's `if (!_catchingUp) return;`
# or for clear() emptying _thinkingToFit: one spares a flush that would draw
# nothing, the other frees the summaries of a view already gone, and no test
# can tell either from its absence.
CATCHUP_CHAT_MUTATIONS = [
    ("a burst stops a following view following -- the report",
     "        } else if (elMessages.scrollTop < _followedTop - 2) {\n",
     "        } else {\n"),

    ("a view moved up by anything but wheel or keys keeps following",
     "        } else if (elMessages.scrollTop < _followedTop - 2) {\n",
     "        } else if (false) {\n"),

    ("following does not note where it left the view",
     "    elMessages.scrollTop = elMessages.scrollHeight;\n"
     "    _followedTop = elMessages.scrollTop;\n",
     "    elMessages.scrollTop = elMessages.scrollHeight;\n"),

    ("a trim reads as the user scrolling away",
     "    if (_autoScroll) _followedTop = elMessages.scrollTop;\n",
     ""),

    ("a catch-up is drawn a message at a time -- the report",
     "    if ((_replayInProgress || _loadingEl || _catchingUp)\n",
     "    if ((_replayInProgress || _loadingEl)\n"),

    ("a catch-up is drawn early by whatever else draws what waits",
     "    if (_replayInProgress || _loadingEl || _catchingUp) return;\n",
     "    if (_replayInProgress || _loadingEl) return;\n"),

    ("a catch-up is never drawn",
     "      _flushPending();\n    } finally {\n",
     "    } finally {\n"),

    ("one message that fails to draw loses the rest of a catch-up",
     "      try {\n        _dispatchMessage(m);\n      } catch (e) {\n",
     "      {\n        _dispatchMessage(m);\n      } if (false) {\n"),

    ("a catch-up reads the layout for every run it collapses",
     "    const _wasPinned = !open && _autoScroll && !_replayInProgress && !_drawingInBulk\n",
     "    const _wasPinned = !open && _autoScroll && !_replayInProgress\n"),

    ("a collapse reads the view's top when nothing will use it",
     "    const _beforeTop = _wasPinned ? elMessages.scrollTop : 0;\n",
     "    const _beforeTop = elMessages.scrollTop;\n"),

    ("a collapse reads the list's height when nothing will use it",
     "    const _beforeH = _wasPinned ? elMessages.scrollHeight : 0;\n",
     "    const _beforeH = elMessages.scrollHeight;\n"),

    ("a collapse measures the content when nothing will use it",
     "    const _beforeContentH = _wasPinned ? _contentHeight() : 0;\n",
     "    const _beforeContentH = _contentHeight();\n"),

    ("a catch-up is followed a frame late, after a scroll check may have run",
     "    if (_hidden()) _scrollToBottom(); else _scrollNow();\n",
     "    _scrollToBottom();\n"),

    ("clearing holds what comes next for the view it wiped",
     "    if (!keepHeld) _pendingMessages = [];\n    _catchingUp = false;\n",
     "    if (!keepHeld) _pendingMessages = [];\n"),

    ("a catch-up measures each thinking summary as it is drawn",
     "    if (isSingleLine && nChars > 0 && (_drawingInBulk || _replayInProgress)) {\n",
     "    if (isSingleLine && nChars > 0 && _replayInProgress) {\n"),

    ("a history measures each thinking summary as it is drawn",
     "    if (isSingleLine && nChars > 0 && (_drawingInBulk || _replayInProgress)) {\n",
     "    if (isSingleLine && nChars > 0 && _drawingInBulk) {\n"),

    ("every thinking block asks whether it is visible, a layout each",
     "    } else if (isSingleLine && nChars > 0 && el.offsetParent !== null) {\n",
     "    } else if (el.offsetParent !== null && isSingleLine && nChars > 0) {\n"),

    ("a catch-up's thinking summaries are never fitted",
     "    _fitThinking(_takeThinkingToFit());\n    // Followed now",
     "    // Followed now"),

    ("a history's thinking summaries are never fitted",
     "        _fitThinking(_takeThinkingToFit());\n        _replayInProgress = false;\n",
     "        _replayInProgress = false;\n"),

    ("a summary too wide for its line shows its text anyway",
     "      if (tooWide[i]) s.textContent = hints[i];\n",
     ""),

    ("a summary in a shut group is fitted where nothing can be measured",
     "    const visible = summaries.filter(s => 'fit' in s.dataset && s.offsetParent !== null);\n",
     "    const visible = summaries.filter(s => 'fit' in s.dataset);\n"),

    ("a summary fitted already is fitted again, and emptied",
     "    const visible = summaries.filter(s => 'fit' in s.dataset && s.offsetParent !== null);\n",
     "    const visible = summaries.filter(s => s.offsetParent !== null);\n"),

    ("opening a group leaves the summaries it hid unfitted",
     "        fitThinking(content);\n",
     ""),
]

# The same, from app.js: where a backlog ends, and what else ends one.
# tests/reconnect_on_show.test.js, "a resumed tab's backlog is drawn in one
# go".  No mutation for the `msg.seq > _stream.seq` that starts one: with
# nothing missed, the check after each message ends a catch-up straight after
# the attach that began it, so the guard only spares a begin and an end that
# draw nothing.  (`>=` there survived a sweep, as it must.)
CATCHUP_APP_MUTATIONS = [
    ("a resumed tab draws its backlog a message at a time -- the report",
     "        Chat.beginCatchUp();\n",
     ""),

    ("a backlog is held until the timer, not until its last message",
     "      if (_catchUpTo !== null && _stream && _stream.seq >= _catchUpTo) _endCatchUp();\n",
     ""),

    ("a backlog's last message does not end it",
     "_stream.seq >= _catchUpTo) _endCatchUp();",
     "_stream.seq > _catchUpTo) _endCatchUp();"),

    ("a backlog cut off by a dropped socket stays held",
     "      _clearPromptWatchdog();\n      _endCatchUp();\n",
     "      _clearPromptWatchdog();\n"),

    ("a backlog cut off by a replaced socket stays held",
     "    // The resume position has already moved past it, so it must be on screen.\n"
     "    _endCatchUp();\n",
     "    // The resume position has already moved past it, so it must be on screen.\n"),

    ("a backlog whose end never comes is held for good",
     "        _catchUpTimer = setTimeout(_endCatchUp, CATCH_UP_MAX_MS);\n",
     ""),
]

# A run of activity collapses, but not what the user is reading; what the
# user asked for or must answer stands apart; a question reads as waiting for
# its reply until it has one.  tests/activity_collapse.test.js.
ACTIVITY_COLLAPSE_MUTATIONS = [
    ("a run holding a block the user opened collapses anyway -- the report",
     "    const open = activityEls.some((el) => el.dataset.userOpen);\n",
     "    const open = false;\n"),

    ("opening a block is not remembered",
     "    if (open) el.dataset.userOpen = '1';\n"
     "    else delete el.dataset.userOpen;\n",
     "    delete el.dataset.userOpen;\n"),

    ("closing it again is not remembered either",
     "    else delete el.dataset.userOpen;\n",
     ""),

    ("a thinking block drawn open by --show-thinking counts as opened",
     "    _expandable(el, el.querySelector('.thinking-header'), body, icon);\n",
     "    _expandable(el, el.querySelector('.thinking-header'), body, icon);\n"
     "    if (_showThinking) el.dataset.userOpen = '1';\n"),

    ("a group left open says it is shut",
     "    toggle.textContent = (open ? '\\u25BC ' : '\\u25B6 ') + toggle.dataset.summary;\n",
     "    toggle.textContent = '\\u25B6 ' + toggle.dataset.summary;\n"),

    ("a group's header no longer folds it",
     "      const opening = group.classList.contains('collapsed');\n",
     "      const opening = true;\n"),

    ("a group held open stays open once nothing in it is",
     "      _setGroupOpen(held, false);\n",
     ""),

    ("it folds while something in it is still open",
     "    if (held && !held.querySelector('[data-user-open]')) {\n",
     "    if (held) {\n"),

    ("a group held open is not marked so",
     "    if (open) group.dataset.heldOpen = '1';\n",
     ""),

    ("a group the user opened at its header folds under them",
     "      delete group.dataset.heldOpen;\n",
     ""),

    ("nothing the user asked for stands apart",
     "    _collapseActivity();\n"
     "    el.classList.add('activity-boundary');\n",
     "    _collapseActivity();\n"),

    ("what ran before it is left out of every group",
     "    _collapseActivity();\n"
     "    el.classList.add('activity-boundary');\n",
     "    el.classList.add('activity-boundary');\n"),

    ("a question is collapsed with the rest",
     "    if (isAsk) _standApart(el);\n",
     ""),

    ("a /btw exchange is collapsed with the rest",
     "    _standApart(el);\n"
     "    elMessages.appendChild(el);\n"
     "    _weigh(el);\n"
     "    _btwEls.set(",
     "    elMessages.appendChild(el);\n"
     "    _weigh(el);\n"
     "    _btwEls.set("),

    ("a command's output is collapsed with the rest",
     "    el.className = 'msg msg-command';\n"
     "    _standApart(el);\n",
     "    el.className = 'msg msg-command';\n"),

    ("the warning that a tool call was written as text is collapsed with the tools",
     "    _standApart(warn);\n",
     ""),

    ("a question waiting for its reply reads as a failed tool",
     "    if (el && msg.awaiting_reply && el.classList.contains('msg-ask')) {\n",
     "    if (false) {\n"),

    ("any block a result says waits reads as a question",
     "    if (el && msg.awaiting_reply && el.classList.contains('msg-ask')) {\n",
     "    if (el && msg.awaiting_reply) {\n"),

    ("it is marked as failed",
     "      iconEl.className = 'tool-status-icon asking';\n",
     "      iconEl.className = 'tool-status-icon error';\n"),

    ("nothing says where to answer it",
     "      part.appendChild(hint);\n      return;\n",
     "      return;\n"),

    ("the same result again says it twice",
     "    _releaseImages(part);\n    part.replaceChildren();\n",
     "    _releaseImages(part);\n"),

    ("a question answered still waits",
     "    _collapseActivity();\n"
     "    _answerAsks();\n",
     "    _collapseActivity();\n"),

    ("a question waiting is never noted",
     "      if (!_awaitingAsks.includes(el)) _awaitingAsks.push(el);\n",
     ""),

    ("a question answered still says where to answer it",
     "      el._tool.asking = false;\n      _redrawResult(el);\n",
     "      _redrawResult(el);\n"),

    ("older history answers the question waiting now",
     "    const awaiting = _awaitingAsks;\n"
     "    _awaitingAsks = [];\n",
     "    const awaiting = [];\n"),

    ("a question at the end of older history waits, though answered below",
     "      if (real.querySelector('.msg-user')) _answerAsks();\n",
     ""),

    ("every question at the end of older history counts as answered",
     "      if (real.querySelector('.msg-user')) _answerAsks();\n",
     "      _answerAsks();\n"),

    ("the questions waiting are forgotten by a backfill",
     "      _awaitingAsks = awaiting.concat(_awaitingAsks);\n",
     ""),
]

# The hub shows a question once, by its own block, and marks its denial.
# tests/test_ask_user_question.py.
ASK_BRIDGE_MUTATIONS = [
    ("the question is shown twice again, once as a notice that collapses",
     "            return PermissionResultDeny(message=ASK_DENIAL)\n",
     "            await self.broadcast({\"type\": \"system_msg\", \"subtype\": \"info\",\n"
     "                                  \"data\": {\"message\": \"Claude has a question\"}})\n"
     "            return PermissionResultDeny(message=ASK_DENIAL)\n"),
]

ASK_TOOLS_MUTATIONS = [
    ("a result that is no error is taken for the denial",
     "    return bool(is_error) and (text or \"\").lstrip().startswith(ASK_DENIAL_LEAD)\n",
     "    return (text or \"\").lstrip().startswith(ASK_DENIAL_LEAD)\n"),

    ("only the current wording is known",
     "    return bool(is_error) and (text or \"\").lstrip().startswith(ASK_DENIAL_LEAD)\n",
     "    return bool(is_error) and (text or \"\").strip() == ASK_DENIAL\n"),

    ("a live result does not say it waits for a reply",
     "        \"awaiting_reply\": awaits_reply(text, is_error),\n",
     ""),
]

ASK_HISTORY_MUTATIONS = [
    ("a result from history does not say it waits for a reply",
     "                            \"awaiting_reply\": awaits_reply(text, is_error),\n",
     ""),
]


# Sessions billed to an API key (2026-10-10: "Does orchestrator2 support using
# API keys?").  The CLI's init names the key, and that decides what the status
# bar, /status and /usage say; the cost is the CLI's running total.
# tests/test_api_key_billing.py and tests/test_api_key_hub.py; design.md §6g.
APIKEY_STATE_MUTATIONS = [
    ("a key the CLI names leaves the session a subscription -- the gap",
     "        state.is_subscription = False\n        state.subscription_plan = None\n"
     "    elif had_key:",
     "        state.subscription_plan = None\n    elif had_key:"),

    ("a key session keeps its subscription's plan name",
     "        state.is_subscription = False\n        state.subscription_plan = None\n"
     "    elif had_key:",
     "        state.is_subscription = False\n    elif had_key:"),

    ("the subscription's limits linger on a key session",
     "            reset_rate_limit(state)\n        state.is_subscription = False",
     "            pass\n        state.is_subscription = False"),

    ("a key that goes away leaves the session without its plan",
     "    elif had_key:\n        # Nor do the key's",
     "    elif False:\n        # Nor do the key's"),

    ("the plan comes back from the hub's account, not the session's",
     "detect_subscription_plan(config_dir)\n",
     "detect_subscription_plan()\n"),

    ("an init without a usable source is taken as one",
     "    if not isinstance(source, str) or not source:\n        return\n    had_key",
     "    had_key"),

    ("a source of none counts as a key",
     'return state.api_key_source not in (None, "none")',
     'return state.api_key_source is not None'),

    ("each result's cost is added to the last -- the double count",
     "        state.cost_reported = float(cost)\n",
     "        state.cost_reported = (state.cost_reported or 0.0) + float(cost)\n"),

    ("a negative or boolean cost is taken",
     "    if (isinstance(cost, (int, float)) and not isinstance(cost, bool)\n"
     "            and math.isfinite(cost) and cost >= 0):\n",
     "    if (isinstance(cost, (int, float))\n"
     "            and math.isfinite(cost)):\n"),

    ("a subscription rate limit makes a key session a subscription again",
     "    if rl_type in SUBSCRIPTION_RL_TYPES and not billed_to_api_key(state):\n",
     "    if rl_type in SUBSCRIPTION_RL_TYPES:\n"),

    ("a key session's plan field shows a bare cost",
     "    elif billed_to_api_key(state):\n        # What the key was charged",
     "    elif False:\n        # What the key was charged"),

    # What was spent on API keys, not the session's whole cost (2026-10-14:
    # "it said my api balance was over $1900").
    ("a key session's plan field shows its whole cost as spent -- the report",
     'spent = f"${state.key_cost_usd:.2f}"',
     'spent = f"${state.total_cost_usd:.2f}"'),

    ("what a CLI on a key spends is not counted",
     "            state.key_cost_usd += max(0.0, state.cost_reported - state.key_cost_base)\n",
     "            pass\n"),

    ("a turn is counted where the hub expects the next CLI, not where it ran",
     "    if state.cli_on_key is not None:\n        return state.cli_on_key\n"
     "    return billed_to_api_key(state)\n",
     "    return billed_to_api_key(state)\n"),

    ("a report with nothing to measure it from is counted as spent",
     "        if cli_bills_key(state) and state.key_cost_base is not None:\n"
     "            state.key_cost_usd += max(0.0, state.cost_reported - state.key_cost_base)\n",
     "        if cli_bills_key(state):\n"
     "            state.key_cost_usd += max(0.0, state.cost_reported - (state.key_cost_base or 0.0))\n"),

    ("every report is measured from where the CLI started",
     "        state.key_cost_base = state.cost_reported\n",
     "        if state.key_cost_base is None:\n"
     "            state.key_cost_base = state.cost_reported\n"),

    ("a cost that is no number is taken, and stays in the spend",
     "            and math.isfinite(cost) and cost >= 0):\n",
     "            and cost >= 0):\n"),

    ("an init does not record what the running CLI is on",
     '    if from_cli:\n        state.cli_on_key = source != "none"\n',
     ""),

    ("a new session keeps the old one's key spend",
     "    state.key_cost_usd = 0.0\n    state.key_cost_base = None\n",
     ""),

    ("the plan field's explanation is not sent",
     '        "plan_title": plan_title,\n',
     ""),
]

APIKEY_BRIDGE_MUTATIONS = [
    ("an init's apiKeySource is taken as the hub's expectation, not the CLI's",
     "                                     from_cli=True)\n",
     "                                     from_cli=False)\n"),

    ("the init message's apiKeySource is not read -- the gap",
     "            if isinstance(data_dict, dict):\n                apply_api_key_source(",
     "            if False:\n                apply_api_key_source("),

    ("only the first init is read",
     "            if isinstance(data_dict, dict):\n                apply_api_key_source(",
     "            if isinstance(data_dict, dict) and first_init:\n"
     "                apply_api_key_source("),

    ("results between turns are added up",
     '            take_cost(state, msg)\n'
     '            self._keep_cost()\n'
     '            subtype = getattr(msg, "subtype", None) or "unknown"',
     '            state.total_cost_usd += msg.total_cost_usd or 0\n'
     '            self._keep_cost()\n'
     '            subtype = getattr(msg, "subtype", None) or "unknown"'),

    ("a turn's results are added up",
     "                    # The running total, compaction included.\n"
     "                    take_cost(state, msg)\n",
     "                    state.total_cost_usd += msg.total_cost_usd or 0\n"),
]

APIKEY_AUTH_MUTATIONS = [
    ("/login console starts a subscription sign-in",
     'args = [cli, "auth", "login", f"--{method}"]',
     'args = [cli, "auth", "login", "--claudeai"]'),

    ("a flow it does not know is handed to the CLI",
     "    if method not in LOGIN_METHODS:\n"
     "        raise ValueError(f\"unknown login method {method!r}\")\n",
     ""),

    ("the fingerprint leaves out the Console key",
     "    return LoginFingerprint(_login_token_digest(config_dir), stamp, digest)\n",
     "    return LoginFingerprint(_login_token_digest(config_dir), stamp, None)\n"),

    ("a Console sign-in is never seen to finish",
     "    return now.key_digest is not None and now.key_digest != before.key_digest\n",
     "    return False\n"),

    ("a key removed on the way counts as finishing",
     "    return now.key_digest is not None and now.key_digest != before.key_digest\n",
     "    return now.key_digest != before.key_digest\n"),

    ("the same login counts as finishing",
     "    if now.token_digest is not None and now.token_digest != before.token_digest:\n",
     "    if now.token_digest is not None:\n"),

    ("an MCP sign-in counts as finishing a Claude one",
     '    login = data.get("claudeAiOauth") if isinstance(data, dict) else None\n',
     '    login = data if isinstance(data, dict) else None\n'),

    ("an unchanged config file is parsed on every reading",
     "    if previous is not None and stamp is not None and stamp == previous.config_stamp:\n",
     "    if False:\n"),

    ("a changed config file is taken as unchanged",
     "    if previous is not None and stamp is not None and stamp == previous.config_stamp:\n",
     "    if previous is not None:\n"),
]

# One resolver for the CLI's own config file.  tests/test_api_key_billing.py
# and, for /move's account names and the watcher, tests/test_api_key_hub.py.
APIKEY_RESOLVER_MUTATIONS = [
    ("without CLAUDE_CONFIG_DIR, .claude.json is looked for inside ~/.claude",
     '    return (Path(cli_dir) if cli_dir else Path.home()) / ".claude.json"\n',
     '    return account_dir(config_dir) / ".claude.json"\n'),

    ("a legacy .config.json is passed over, though the CLI reads it",
     "    if legacy.is_file():\n        return legacy\n",
     ""),

    ("the default account's details are read inside ~/.claude",
     '        with open(global_config_path(config_dir), "r", encoding="utf-8") as f:\n',
     '        with open(cfg / ".claude.json", "r", encoding="utf-8") as f:\n'),
]

# A CLI on the default account runs with CLAUDE_CONFIG_DIR unset, and the hub
# keeps none of its own.  tests/test_account.py.
ACCTENV_MODULE_MUTATIONS = [
    ("~/.claude named outright is given to a CLI by name",
     "    if _same_path(path, default_dir()):\n        return None\n",
     ""),
    ("the hub leaves its account in its environment, for every CLI to inherit",
     '    inherited = (os.environ.pop("CLAUDE_CONFIG_DIR", None) or "").strip() or None\n',
     '    inherited = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip() or None\n'),
    ("the environment's account beats --config-dir",
     "    chosen = given or inherited\n",
     "    chosen = inherited or given\n"),
    ("the account adopted is not the hub's",
     "    if _adopted:\n        return _hub\n",
     ""),
    ("the hub's account is kept as named",
     "    _hub = normalize(config_dir)\n",
     "    _hub = config_dir\n"),
    ("a session without its own account has the default, not the hub's",
     "    return normalize(config_dir or hub_account())\n",
     "    return normalize(config_dir)\n"),
    ("a child inherits whatever account the base environment names",
     '    env.pop("CLAUDE_CONFIG_DIR", None)\n',
     ""),
    ("the hub's own files are looked for in the default account",
     "    base = config_dir or hub_account()\n",
     "    base = config_dir\n"),
    ("an adopted hub's account is not given to its sessions' CLIs",
     "        return _hub             # normalized when adopted\n",
     "        return None\n"),
    ("a relative account is handed to a child as relative",
     "    return str(path if path.is_absolute() else path.absolute())\n",
     "    return str(path)\n"),
    ("an account written with ~ is used literally",
     "    return Path(base).expanduser() if base else default_dir()\n",
     "    return Path(base) if base else default_dir()\n"),
    ("accounts are compared as named",
     "    return _same_path(account_dir(a), account_dir(b))\n",
     "    return a == b\n"),
    ("a relative account is taken, and a project's .claude made an account",
     "    if not path.is_absolute():\n",
     "    if False:\n"),
    ("a relative account is refused, but only when it came from the environment",
     "    if not path.is_absolute():\n",
     "    if not path.is_absolute() and not given:\n"),
    ("an account written with ~ is refused as relative",
     "    path = Path(chosen).expanduser()\n",
     "    path = Path(chosen)\n"),
    ("an account in quotes is called relative, and its quotes never mentioned",
     "    if chosen[0] in \"\\\"'\" or chosen[-1] in \"\\\"'\":\n",
     "    if False:\n"),
    ("the refusal blames the wrong source",
     '    source = "--config-dir" if given else "CLAUDE_CONFIG_DIR"\n',
     '    source = "CLAUDE_CONFIG_DIR"\n'),
    ("the refusal does not say which account was probably meant",
     "    if in_home.is_dir() and not _same_path(in_home, meant):\n",
     "    if False:\n"),
    ("the refusal suggests the very folder it refused",
     "    if in_home.is_dir() and not _same_path(in_home, meant):\n",
     "    if in_home.is_dir():\n"),
    ("a root-relative account is looked for at the drive's root, not in home",
     "    in_home = Path.home().joinpath(*path.parts[1:] if path.anchor else path.parts)\n",
     "    in_home = Path.home() / chosen\n"),
    ("an existing account is called a new, empty one",
     '           "another folder." if _is_account(meant) else\n',
     '           "another folder." if False else\n'),
    ("the refusal does not say how to clear the variable",
     '    if source != "CLAUDE_CONFIG_DIR":\n        return ""\n',
     '    if True:\n        return ""\n'),
    ("an account elsewhere is named by its folder alone",
     "    return d.name if _same_path(d.parent, Path.home()) else str(d)\n",
     "    return d.name\n"),
    ("home reached another way is not home",
     "    return d.name if _same_path(d.parent, Path.home()) else str(d)\n",
     "    return d.name if str(d.parent) == str(Path.home()) else str(d)\n"),
]

ACCTENV_STATE_MUTATIONS = [
    ("~/.claude named outright is read inside it, where its CLI no longer writes",
     "    cli_dir = cli_config_dir(config_dir)\n",
     "    cli_dir = str(account_dir(config_dir))\n"),
]

ACCTENV_BRIDGE_MUTATIONS = [
    ("a session's CLI is given its account as named",
     '        cli_dir = cli_config_dir(getattr(self.config, "config_dir", None))\n',
     '        cli_dir = getattr(self.config, "config_dir", None)\n'),
]

ACCTENV_BTW_MUTATIONS = [
    ("a side question's CLI is given its account as named",
     '    cli_dir = cli_config_dir(getattr(config, "config_dir", None))\n',
     '    cli_dir = getattr(config, "config_dir", None)\n'),
]

ACCTENV_AUTH_MUTATIONS = [
    ("a sign-in check inherits whatever account the hub's environment has",
     "            env=child_env(config_dir),\n",
     "            env=None,\n"),
]

ACCTENV_SERVER_MUTATIONS = [
    ("a detached child is not handed the account",
     "    env = child_env(cfg.config_dir)\n",
     "    env = dict(os.environ)\n"),
    ("the launch picker is not handed the account",
     "            env=child_env(),\n",
     ""),
    ("the restart replacement is not handed the account",
     "    env = child_env(\n"
     '        getattr(config, "config_dir", None) if config is not None else None, base=base)\n',
     "    env = dict(base)\n"),
    ("/move takes the default account by name for another",
     '            "is_current": same_account(str(d), current_cfg),\n',
     '            "is_current": str(d) == current_cfg,\n'),
    ("/move names an account elsewhere as if it were the home one of its name",
     '            "name": account_label(str(d)),\n',
     '            "name": Path(d).name,\n'),
    ("where a move went names an account elsewhere by its folder alone",
     '    if target_cfg:\n        parts.append(f"into the {account_label(target_cfg)} account")\n',
     '    if target_cfg:\n        parts.append(f"into the {Path(target_cfg).name} account")\n'),
    ("a restart hands the replacement --config-dir as typed",
     '        if a == "--config-dir":\n            i += 2\n            continue\n',
     ""),
    ("a launch refused its account goes on anyway",
     "        adopted = adopt_from_environment(config.config_dir)\n"
     "    except ValueError as exc:\n"
     "        _stop_launch(str(exc), dialog=config.open_browser)\n",
     "        adopted = adopt_from_environment(config.config_dir)\n"
     "    except ValueError as exc:\n"
     "        adopted = config.config_dir\n"),
]

APIKEY_RESOLVER_SERVER_MUTATIONS = [
    ("the move picker reads an account's email from a file the CLI may not",
     '    return detect_account_info(str(claude_dir)).get("email")\n',
     "    return None\n"),

    ("the watcher hands no reading on, so the config file is parsed each time",
     "        now = await asyncio.to_thread(auth.login_fingerprint, cfg_dir, last)\n",
     "        now = await asyncio.to_thread(auth.login_fingerprint, cfg_dir, None)\n"),
]

APIKEY_CMD_MUTATIONS = [
    ("/status does not say what was spent on API keys",
     '        "spent_on_api_keys": f"${state.key_cost_usd:.4f}",\n',
     ""),

    ("/login console does nothing when signed in -- the gap",
     '    needs_reauth = force or state.auth_error or method == "console"\n',
     '    needs_reauth = force or state.auth_error\n'),

    ("/login console starts a subscription sign-in",
     '    method = "console" if words & _LOGIN_CONSOLE_WORDS else "claudeai"\n',
     '    method = "claudeai"\n'),

    ("a mistyped argument starts a subscription sign-in",
     "    if unknown:\n        return CommandResult(messages=[_msg(\n",
     "    if False:\n        return CommandResult(messages=[_msg(\n"),

    ("/login console does not say it replaces the subscription",
     '    if ok and method == "console":\n        what = (',
     '    if False:\n        what = ('),

    ("the watcher is told every sign-in is a subscription's",
     "        login_launched=method if ok else None,\n",
     "        login_launched=\"claudeai\" if ok else None,\n"),

    ("/status does not say what the session is billed to",
     '        "billing": _billing_summary(state),\n',
     ""),

    ("/status calls a key session a subscription",
     '    if billed_to_api_key(state):\n        return (f"an API key (',
     '    if False:\n        return (f"an API key ('),

    ("a refused argument is repeated back, a pasted key with it",
     '            "/login takes only force or console: use /login, /login force, or "\n',
     '            f"/login doesn\'t know {sorted(unknown)}: use /login, /login force, or "\n'),
]

# A line typed with a key in it is kept out of the browser's prompt history.
# tests/reconnect_on_show.test.js, "a line that may hold an API key is kept
# out of the prompt history" and the two after it.
APIKEY_HISTORY_MUTATIONS = [
    ("a line that may hold a key goes into the history -- the gap",
     "    if (_mayHoldKey(text)) return false;\n",
     ""),

    ("/apikey with something not shaped like a key goes into the history",
     "    return /^\\/apikey\\s+(?!off$)/i.test(text) || /sk-ant-/i.test(text);\n",
     "    return /sk-ant-/i.test(text);\n"),

    ("a key typed after another command goes into the history",
     "    return /^\\/apikey\\s+(?!off$)/i.test(text) || /sk-ant-/i.test(text);\n",
     "    return /^\\/apikey\\s+(?!off$)/i.test(text);\n"),

    ("/apikey off is kept out of the history too",
     "    return /^\\/apikey\\s+(?!off$)/i.test(text) || /sk-ant-/i.test(text);\n",
     "    return /^\\/apikey\\s+/i.test(text) || /sk-ant-/i.test(text);\n"),

    ("a key in a stored history is brought back",
     "        ? all.filter((x) => typeof x === 'string' && !_mayHoldKey(x)).slice(-MAX_HISTORY)\n",
     "        ? all.filter((x) => typeof x === 'string').slice(-MAX_HISTORY)\n"),

]

APIKEY_SERVER_MUTATIONS = [
    ("/usage fetches subscription limits for a key session -- the gap",
     "        if billed_to_api_key(rt.state):\n"
     "            data = await asyncio.to_thread(\n"
     "                plan_usage.api_key_report",
     "        if False:\n"
     "            data = await asyncio.to_thread(\n"
     "                plan_usage.api_key_report"),

    ("a Console sign-in is never seen to finish",
     "        if auth.login_completed(before, now):\n",
     "        if now[0] is not None and (before[0] is None or now[0] > before[0]):\n"),

    ("a finished Console sign-in does not say it bills per token",
     '                      if method == "console" else "")\n',
     '                      if False else "")\n'),

    ("the watcher is not told which sign-in it watches",
     "asyncio.create_task(_watch_login(rt, result.login_launched))",
     "asyncio.create_task(_watch_login(rt))"),

]

# A session's compaction -- a launch's --compact-at and --auto-compact, or a
# /autocompact -- is its own, kept by its id, and survives its being reopened
# without the launch. tests/test_compact_at_per_session.py; design.md, "A
# launch's --compact-at".
COMPACTION_SERVER_MUTATIONS = [
    ("a session's compaction is not merged with what was kept for its id",
     "    if st is not None:\n        _sync_session_settings(sid, cfg, st)\n",
     ""),

    ("the record a session kept is not applied to it",
     "        merge(read())\n        return\n",
     "        read()\n        return\n"),

    ("a merged record is not written back",
     "        if own_compaction(st) != kept_c:\n            save_session_compaction(sid, *own_compaction(st), config_dir)\n",
     ""),

    ("a restart passes the launch's compaction again",
     "        if sid and a in (\"--auto-compact\", \"--no-compact\"):\n",
     "        if False:\n"),

    ("another session in the hub's tab runs on its launch's compaction",
     "    if not _picker_mode:\n        overrides.update(compact_at=default_compact_at(config.model), auto_compact=False,\n",
     "    if False:\n        overrides.update(compact_at=default_compact_at(config.model), auto_compact=False,\n"),

    ("a move carries the defaults as the session's own",
     "        \"compact_at\": own_compaction(st)[0],\n",
     "        \"compact_at\": getattr(rt.config, \"compact_at\", None),\n"),

    ("a title nothing resolved gets a record of its own",
     "    if not _UUID_RE.fullmatch(sid or \"\"):\n        return\n",
     ""),

    ("a session's kept compaction applies only once the CLI has named it",
     "        if getattr(st, \"_settings_sid\", None) != sid:\n            return  # left for another session\n",
     "        if getattr(st, \"session_id\", None) != sid:\n            return  # left for another session\n"),

    ("the merge is not waited for before the CLI starts",
     "    task = getattr(st, \"_settings_merge\", None)\n",
     "    task = None\n"),
]

# The CLI compacts, at the session's threshold, which it reads from its
# environment when it starts; a change restarts it only just before a turn
# orchestrator2 starts, when nothing of the CLI's own is running; the count
# shown is the latest main-thread call's.
# tests/test_cli_compaction.py; design.md, "The CLI does the compacting".
COMPACTION_CONFIG_MUTATIONS = [
    ("auto-compact off still sets the threshold",
     "    if not auto_compact:\n        return {}\n",
     ""),

    ("an inherited DISABLE_AUTO_COMPACT silently turns it off",
     "    env.update(dict.fromkeys(CLI_COMPACTION_DISABLERS, \"\"))\n",
     ""),

    ("a window outside what the CLI accepts",
     "    window = max(CLI_WINDOW_MIN, min(window, CLI_WINDOW_MAX))\n",
     ""),

    ("no percentage below the smallest window",
     "    if window - CLI_SUMMARY_RESERVE - CLI_COMPACT_BUFFER > compact_at:\n",
     "    if False:\n"),

    ("the percentage can round a token below the threshold",
     "            100 * (compact_at + 0.5) / effective)\n",
     "            100 * compact_at / effective)\n"),
]

COMPACTION_BRIDGE_MUTATIONS = [
    ("the CLI is not given the session's threshold",
     "        kwargs[\"env\"].update(cli_env)\n",
     ""),

    ("a threshold the hub inherited reaches a session without one",
     "        for var in CLI_COMPACTION_VARS:\n            os.environ.pop(var, None)\n",
     ""),

    ("a settings file can silently turn the session's auto-compact off",
     "            kwargs[\"settings\"] = json.dumps({\"autoCompactEnabled\": True})\n",
     "            pass\n"),

    ("the CLI starts before the session's kept threshold is known",
     "        if target and self.sync_settings is not None:\n",
     "        if False:\n"),

    ("what the CLI started with is recorded as the hub's default",
     "        self.state.cli_compaction = session_compaction(self.state, self.config)\n",
     "        self.state.cli_compaction = (self.config.compact_at, self.config.auto_compact)\n"),

    ("an unchanged threshold restarts the CLI",
     "        return cli is not None and compaction_env(*cli) != self._compaction_env()\n",
     "        return cli is not None\n"),

    ("a CLI that has not started yet is restarted",
     "        return cli is not None and compaction_env(*cli) != self._compaction_env()\n",
     "        return compaction_env(*(cli or (0, False))) != self._compaction_env()\n"),

    ("a turn does not give the CLI a changed threshold",
     "                if await self._apply_compaction_before_turn():\n"
     "                    continue\n",
     "                pass\n"),

    ("the restart comes before the turn asks whether the CLI is free, so a "
     "turn the CLI is beginning in that instant is cut off",
     "            await self._note_worked_in()\n\n",
     "            await self._note_worked_in()\n"
     "            if may_restart:\n"
     "                may_restart = False\n"
     "                await self._apply_compaction_before_turn()\n\n"),

    ("a turn restarts the CLI for as long as the compaction reads changed",
     "                may_restart = False\n"
     "                if await self._apply_compaction_before_turn():\n",
     "                if await self._apply_compaction_before_turn():\n"),

    ("a change restarts the CLI under a running background task",
     "        if (self._active_bg_tasks() or state.busy or state.connecting\n",
     "        if (state.busy or state.connecting\n"),

    ("a change cuts off a turn the CLI has begun by itself",
     "                or self._cli_working()\n"
     "                or self.client is None or self._transport_dead):\n",
     "                or self.client is None or self._transport_dead):\n"),

    ("a change cuts off what the CLI does after compacting",
     "            if self.state.pending_compact_turn_end is not None:\n"
     "                may_restart = False\n",
     "            if self.state.pending_compact_turn_end is not None:\n"),

    ("a change restarts a CLI that is already gone, past its recovery",
     "                or self.client is None or self._transport_dead):\n",
     "                or self.client is None):\n"),

    ("the context is never counted",
     "        if isinstance(msg, (AssistantMessage, SystemMessage)):\n"
     "            self._note_context(msg)\n",
     ""),

    ("a compaction leaves the old count standing",
     "            if msg.subtype == \"compact_boundary\":\n"
     "                self.state.context_tokens = 0\n",
     "            if False:\n"
     "                self.state.context_tokens = 0\n"),

    ("the calls of a turn are added up again",
     "            self.state.context_tokens = tokens\n",
     "            self.state.context_tokens += tokens\n"),

    ("a subagent's context is taken for the session's",
     "        if getattr(msg, \"parent_tool_use_id\", None) is not None:\n            return\n",
     ""),

    ("a message no call produced zeroes the count",
     "        if tokens:\n            self.state.context_tokens = tokens\n",
     "        self.state.context_tokens = tokens\n"),

    ("the boundary's metadata is looked for where it is not",
     "            meta = (getattr(msg, \"data\", None) or {}).get(\"compact_metadata\") or {}\n",
     "            meta = getattr(msg, \"compact_metadata\", None) or {}\n"),
]

COMPACTION_HUB_MUTATIONS = [
    ("the bridge cannot ask for a session's kept threshold",
     "    br.sync_settings = lambda sid, id_cfg: _await_session_settings(sid, id_cfg, st)\n",
     ""),
]

# A path option whose closing quote a backslash escaped ("%cd%" at a drive's
# root) is refused as it is read; a restart passes the launch's --cwd on as it
# resolved.  tests/test_cwd_arg.py.
CWD_CONFIG_MUTATIONS = [
    ("--cwd is not checked",
     "        \"--cwd\",\n        type=_unmangled_path,\n",
     "        \"--cwd\",\n"),

    ("--config-dir is not checked",
     "        \"--config-dir\",\n        type=_unmangled_path,\n",
     "        \"--config-dir\",\n"),

    ("--log-file is not checked",
     "        \"--log-file\",\n        type=_unmangled_path,\n",
     "        \"--log-file\",\n"),

    ("--cli-path is not checked",
     "        \"--cli-path\",\n        type=_unmangled_path,\n",
     "        \"--cli-path\",\n"),

    ("a quote is refused where it is part of a name",
     "    if os.name == \"nt\" and '\"' in text:",
     "    if '\"' in text:"),
]

CWD_SERVER_MUTATIONS = [
    ("the launch command keeps --cwd as typed",
     "            out += [\"--cwd\", cwd]\n",
     "            out += [\"--cwd\", argv[i + 1]]\n"),

    ("--cwd= keeps its value as typed",
     "        out.append(\"--cwd=\" + cwd if a.startswith(\"--cwd=\") else a)",
     "        out.append(a)"),
]

# The agent's lists keep their nesting, where CommonMark would read them
# otherwise (_asMeant, before markdown-it).  tests/markdown_lists.test.js.
MD_LISTS_MUTATIONS = [
    ("a sub-list written short is not moved in -- the flattening reported",
     "        if (parent && at >= parent.at + 2 && at < parent.text) {\n",
     "        if (false) {\n"),

    ("an item one space in is taken for a sub-list",
     "        if (parent && at >= parent.at + 2 && at < parent.text) {\n",
     "        if (parent && at >= parent.at + 1 && at < parent.text) {\n"),

    ("what is under a sub-list written short is not moved with it",
     "          shifts.push({ from: ind, by: parent.text - at });\n",
     ""),

    ("a short sub-list's move outlives it",
     "      while (shifts.length && ind < shifts[shifts.length - 1].from) shifts.pop();\n",
     ""),

    ("a line under short sub-lists is moved by the innermost alone",
     "      const by = shifts.reduce((n, s) => n + (s.from <= ind ? s.by : 0), 0);\n",
     "      const by = shifts.reduce((n, s) => (s.from <= ind ? s.by : n), 0);\n"),

    ("a line is moved by a sub-list begun to its right",
     "      const by = shifts.reduce((n, s) => n + (s.from <= ind ? s.by : 0), 0);\n",
     "      const by = shifts.reduce((n, s) => n + s.by, 0);\n"),

    ("text at the margin goes on as the last item's paragraph",
     "      if (!m && items.length && at <= items[0].at && out[out.length - 1].trim() !== ''\n"
     "          && !code.has(i - 1)) {\n"
     "        out.push('');\n      }\n",
     ""),

    ("a line continuing an item is set apart from it",
     "      if (!m && items.length && at <= items[0].at && out[out.length - 1].trim() !== ''\n",
     "      if (!m && items.length && out[out.length - 1].trim() !== ''\n"),

    ("an item's own line its code starts on is taken for code, so it opens no item",
     "      const own = before && before.type === 'list_item_open' && before.map[0] === t.map[0];\n",
     "      const own = false;\n"),

    ("items stay open after a line left of them",
     "      while (items.length && at <= items[items.length - 1].at) items.pop();\n",
     ""),

    ("a numbered sub-list starting past 1 runs on as text",
     "        if (parent && m[3] && /^\\d/.test(m[2]) && n !== 1) {\n",
     "        if (false) {\n"),

    ("a bulleted sub-list is renumbered",
     "        if (parent && m[3] && /^\\d/.test(m[2]) && n !== 1) {\n",
     "        if (parent && m[3] && n !== 1) {\n"),

    ("a numbered list at the margin after text is one, as CommonMark has it not",
     "        if (parent && m[3] && /^\\d/.test(m[2]) && n !== 1) {\n",
     "        if (m[3] && /^\\d/.test(m[2]) && n !== 1) {\n"),

    ("an empty numbered item is renumbered: \"2023.\" shown as \"0001.\"",
     "        if (parent && m[3] && /^\\d/.test(m[2]) && n !== 1) {\n",
     "        if (parent && /^\\d/.test(m[2]) && n !== 1) {\n"),

    ("an empty item is taken for text, spacing its list apart",
     "  const LIST_ITEM = /^( *)(\\d{1,9}[.)]|[-*+])(?:( +)\\S| *$)/;",
     "  const LIST_ITEM = /^( *)(\\d{1,9}[.)]|[-*+])( +)\\S/;"),

    ("five spaces after a marker are its gap, moving a sub-list into code",
     "        const gap = m[3] && m[3].length <= 4 ? m[3].length : 1;\n",
     "        const gap = m[3] ? m[3].length : 1;\n"),

    ("a numbered sub-list starts at 1 whatever it was written to start at",
     "          starts.set(out.length, n);\n",
     ""),

    ("its width changes, moving what is under it",
     "          line = m[1] + '1'.padStart(digits, '0') + line.slice(m[1].length + digits);\n",
     "          line = m[1] + '1' + line.slice(m[1].length + digits);\n"),

    ("the numbers are not put back",
     "    md.core.ruler.push('list_starts', _listStarts);\n",
     ""),

    ("every numbered list is given a start",
     "      if (t.type === 'ordered_list_open' && starts.has(t.map[0])) {\n",
     "      if (t.type === 'ordered_list_open') {\n"),

    ("markers stacked thousands deep lose the text after them",
     "        if (stacked) line = stacked[0] + '\\\\' + line.slice(stacked[0].length);\n",
     ""),

    ("a line of markers is read by trying every split of every gap -- the "
     "freeze the review found",
     "    `^ *(?:(?:[-*+]|\\\\d{1,9}[.)]) +){${MAX_STACKED}}\\\\d{0,9}(?=[-*+.)](?: |$))`);\n",
     "    `^(?: *(?:[-*+]|\\\\d{1,9}[.)]) +){${MAX_STACKED}}\\\\d{0,9}(?=[-*+.)](?: |$))`);\n"),

    ("a line of just the depth's markers, then text, gets a stray backslash",
     "    `^ *(?:(?:[-*+]|\\\\d{1,9}[.)]) +){${MAX_STACKED}}\\\\d{0,9}(?=[-*+.)](?: |$))`);\n",
     "    `^ *(?:(?:[-*+]|\\\\d{1,9}[.)]) +){${MAX_STACKED}}`);\n"),

    ("a numbered marker past the depth is escaped before its digits",
     "    `^ *(?:(?:[-*+]|\\\\d{1,9}[.)]) +){${MAX_STACKED}}\\\\d{0,9}(?=[-*+.)](?: |$))`);\n",
     "    `^ *(?:(?:[-*+]|\\\\d{1,9}[.)]) +){${MAX_STACKED}}(?=[-*+]|\\\\d)`);\n"),

    ("a tab is one column",
     "      const next = ch === '\\t' ? col + 4 - (col % 4) : col + 1;\n",
     "      const next = col + 1;\n"),

    ("tabs are left as they are",
     "    if (!lead.includes('\\t')) return line;\n",
     "    return line;\n"),

    ("a tab after a marker is not a gap",
     "  const LEAD = /^[ \\t]*(?:(?:\\d{1,9}[.)]|[-*+])[ \\t]+)*/;",
     "  const LEAD = /^[ \\t]*/;"),

    ("code lines are read as list lines",
     "      if (code.has(i)) {\n",
     "      if (false) {\n"),

    ("an indented code block is read as list lines",
     "      if (t.type !== 'fence' && t.type !== 'code_block') return;\n",
     "      if (t.type !== 'fence') return;\n"),

    ("the line of any item before a block is taken for the item's own",
     "      const own = before && before.type === 'list_item_open' && before.map[0] === t.map[0];\n",
     "      const own = before && before.type === 'list_item_open';\n"),

    ("no line is left to be read, opening lines and all",
     "      for (let i = t.map[0] + (own ? 1 : 0); i < t.map[1]; i++) code.add(i);\n",
     "      for (let i = t.map[0]; i < t.map[1]; i++) code.add(i);\n"),

    ("code under a sub-list written short is left where it was",
     "        out.push(' '.repeat(by) + raw);\n",
     "        out.push(raw);\n"),

    ("a code line's tabs become spaces",
     "        out.push(' '.repeat(by) + raw);\n",
     "        out.push(' '.repeat(by) + line);\n"),

    ("a blank line goes into the code a margin line ends",
     "          && !code.has(i - 1)) {\n",
     "          ) {\n"),

    ("a carriage return alone ends no line",
     "    const text = String(raw).replace(/\\r\\n?/g, '\\n');\n",
     "    const text = String(raw).replace(/\\r\\n/g, '\\n');\n"),
]

# The chat page runs only its own scripts, and error pages do not run the URL's
# markup.  tests/test_chat_page_policy.py.
PAGEPOLICY_MUTATIONS = [
    ("the chat page is served without its script policy",
     "                       csp=CHAT_PAGE_CSP)",
     "                       csp=None)"),

    ("the policy is never sent",
     "        headers[\"Content-Security-Policy\"] = csp\n",
     "        pass\n"),

    ("the policy allows inline script",
     "CHAT_PAGE_CSP = (\"script-src 'self'; object-src 'none'; base-uri 'self'; \"",
     "CHAT_PAGE_CSP = (\"script-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self'; \""),

    ("the page that asks before switching is served without the policy",
     "\"<p>No switch.html here.</p>\", csp=CHAT_PAGE_CSP)",
     "\"<p>No switch.html here.</p>\", csp=None)"),

    ("a script does not say it is UTF-8",
     "    \".js\": \"text/javascript; charset=utf-8\",\n",
     "    \".js\": \"application/javascript\",\n"),
]

# Code is shown as written, in the chat's own markup.
# tests/markdown_code.test.js.
MD_CODE_MUTATIONS = [
    ("a code span loses the chat's markup",
     "    r.code_inline = (tokens, i) => `<code class=\"md-code\">${esc(tokens[i].content)}</code>`;\n",
     ""),

    ("a code block loses the chat's markup",
     "    r.fence = (tokens, i) => codeBlock(tokens[i].content, tokens[i].info.trim().split(/\\s+/)[0]);\n",
     ""),

    ("the whole info string is taken for the language",
     "    r.fence = (tokens, i) => codeBlock(tokens[i].content, tokens[i].info.trim().split(/\\s+/)[0]);\n",
     "    r.fence = (tokens, i) => codeBlock(tokens[i].content, tokens[i].info.trim());\n"),

    ("an indented code block loses the chat's markup",
     "    r.code_block = (tokens, i) => codeBlock(tokens[i].content, '');\n",
     ""),

    ("a code block ends in an empty line",
     "        + `<pre><code>${esc(code.replace(/\\n$/, ''))}</code></pre></div>\\n`;\n",
     "        + `<pre><code>${esc(code)}</code></pre></div>\\n`;\n"),

    ("a code block's language is markup",
     "      const l = esc(lang || '');\n",
     "      const l = lang || '';\n"),

    ("a code block's language is not labelled",
     "        + (l ? `<span class=\"code-lang\">${l}</span>` : '')\n",
     ""),

    ("a code block with no language is labelled with nothing",
     "        + (l ? `<span class=\"code-lang\">${l}</span>` : '')\n",
     "        + `<span class=\"code-lang\">${l}</span>`\n"),

    ("a code line's leading tab is spaces",
     "        out.push(' '.repeat(by) + raw);\n",
     "        out.push(' '.repeat(by) + line);\n"),
]

# A link the agent writes can only navigate.  tests/markdown_links.test.js.
MD_LINKS_MUTATIONS = [
    ("any target becomes a link",
     "          inert = !SAFE_HREF.test(href);\n",
     "          inert = false;\n"),

    ("a scheme anywhere in the target passes",
     "  const SAFE_HREF = /^(https?:|mailto:)/i;",
     "  const SAFE_HREF = /(https?:|mailto:)/i;"),

    ("a scheme in capitals is refused",
     "  const SAFE_HREF = /^(https?:|mailto:)/i;",
     "  const SAFE_HREF = /^(https?:|mailto:)/;"),

    ("an address is refused",
     "  const SAFE_HREF = /^(https?:|mailto:)/i;",
     "  const SAFE_HREF = /^(https?:)/i;"),

    ("a refused link is shown as the markdown it was written in",
     "    md.validateLink = () => true;\n",
     ""),

    ("links are left as they are",
     "    md.core.ruler.push('neuter_links', _neuterLinks);\n",
     ""),

    ("a link opens in this tab",
     "            t.attrSet('target', '_blank');\n",
     ""),

    ("a link's page can reach back into this one",
     "            t.attrSet('rel', 'noopener');\n",
     ""),

    ("a refused link's end is an anchor's, so its span takes the text after it",
     "        } else if (t.type === 'link_close' && inert) {\n",
     "        } else if (false) {\n"),

    ("every link after a refused one ends as a span",
     "        } else if (t.type === 'link_close' && inert) {\n",
     "        } else if (t.type === 'link_close') {\n"),

    ("a refused link's target is not in its tooltip",
     "            t.attrs = [['class', 'md-link-inert'], ['title', state.md.normalizeLinkText(href)]];\n",
     "            t.attrs = [['class', 'md-link-inert']];\n"),

    ("a refused link looks like any text",
     "            t.attrs = [['class', 'md-link-inert'], ['title', state.md.normalizeLinkText(href)]];\n",
     "            t.attrs = [['title', state.md.normalizeLinkText(href)]];\n"),

    ("a refused link's tooltip is its target as encoded, D:%5Cx",
     "            t.attrs = [['class', 'md-link-inert'], ['title', state.md.normalizeLinkText(href)]];\n",
     "            t.attrs = [['class', 'md-link-inert'], ['title', href]];\n"),

    ("a web address written out is not a link",
     "    const md = markdownit({ html: false, linkify: true, breaks: true, typographer: false });\n",
     "    const md = markdownit({ html: false, linkify: false, breaks: true, typographer: false });\n"),

    ("a file name is taken for a web address",
     "    md.linkify.set({ fuzzyLink: false, fuzzyEmail: false });\n",
     ""),

    ("a code span written as a link becomes one",
     "    r.code_inline = (tokens, i) => `<code class=\"md-code\">${esc(tokens[i].content)}</code>`;\n",
     "    r.code_inline = (tokens, i) => tokens[i].content.startsWith('[') ? tokens[i].content"
     " : `<code class=\"md-code\">${esc(tokens[i].content)}</code>`;\n"),
]

# The agent's text is shown as written, and only as text: the line breaks it
# wrote, no markup of its own, no images.  tests/markdown_text.test.js.
MD_TEXT_MUTATIONS = [
    ("a line break the model wrote is joined to the next line",
     "    const md = markdownit({ html: false, linkify: true, breaks: true, typographer: false });\n",
     "    const md = markdownit({ html: false, linkify: true, breaks: false, typographer: false });\n"),

    ("raw HTML is markup",
     "    const md = markdownit({ html: false, linkify: true, breaks: true, typographer: false });\n",
     "    const md = markdownit({ html: true, linkify: true, breaks: true, typographer: false });\n"),

    ("an image is fetched",
     "    md.disable('image');\n",
     ""),

    ("a heading loses the chat's markup",
     "    r.heading_open = (tokens, i) => `<div class=\"md-h md-${tokens[i].tag}\">`;\n"
     "    r.heading_close = () => '</div>\\n';\n",
     ""),

    ("lists, tables, rules and quotes lose the chat's markup",
     "        tokens[i].attrJoin('class', cls);\n",
     ""),

    ("lists lose it",
     "['bullet_list_open', 'md-list'], ['ordered_list_open', 'md-list'],",
     "['bullet_list_open', 'x'], ['ordered_list_open', 'x'],"),

    ("tables lose it",
     "['table_open', 'md-table']",
     "['table_open', 'x']"),

    ("rules lose it",
     "['hr', 'md-hr']",
     "['hr', 'x']"),

    ("quotes lose it",
     "['blockquote_open', 'md-quote']",
     "['blockquote_open', 'x']"),

    ("without the library nothing is shown",
     "    if (!md) return _esc(text).replace(/\\n/g, '<br>');\n",
     "    if (!md) return '';\n"),

    ("without the library the text runs as markup",
     "    if (!md) return _esc(text).replace(/\\n/g, '<br>');\n",
     "    if (!md) return text.replace(/\\n/g, '<br>');\n"),

    ("without the library the text's lines are run together",
     "    if (!md) return _esc(text).replace(/\\n/g, '<br>');\n",
     "    if (!md) return _esc(text);\n"),

    ("without the library the console is told with every message",
     "        _markdownMissing = true;\n",
     ""),

    ("a Windows path is read as markdown: C:\\x\\.y loses a backslash",
     "    md.inline.ruler.before('escape', 'windows_path', _windowsPath);\n",
     ""),

    ("a share's path is",
     "    if (!drive && !share) return false;\n",
     "    if (!drive) return false;\n"),

    ("a path ends at its first space",
     r'''  const WIN_PATH = /^\\(?:[^\s\\`[\]<>:*?"|]+(?: [^\s\\`[\]<>:*?"|]+)*\\)*[^\s\\`[\]<>:*?"|]*/;''',
     r'''  const WIN_PATH = /^\\(?:[^\s\\`[\]<>:*?"|]+\\)*[^\s\\`[\]<>:*?"|]*/;'''),

    ("a path runs on to the next drive, taking the markup between",
     r'''  const WIN_PATH = /^\\(?:[^\s\\`[\]<>:*?"|]+(?: [^\s\\`[\]<>:*?"|]+)*\\)*[^\s\\`[\]<>:*?"|]*/;''',
     r'''  const WIN_PATH = /^\\(?:[^\s\\`[\]<>*?"|]+(?: [^\s\\`[\]<>*?"|]+)*\\)*[^\s\\`[\]<>*?"|]*/;'''),

    ("the markup closing around a path is taken into it",
     "      + src.slice(from).match(WIN_PATH)[0].replace(PATH_TAIL, '');\n",
     "      + src.slice(from).match(WIN_PATH)[0];\n"),

    ("any letter before a backslash is a drive",
     "    const drive = /(?:^|[^A-Za-z0-9])[A-Za-z]:$/.test(src.slice(Math.max(0, pos - 3), pos));\n",
     "    const drive = /[A-Za-z]:$/.test(src.slice(Math.max(0, pos - 3), pos));\n"),

    ("a dunder name is bold",
     "    md.inline.ruler.before('emphasis', 'dunder', _dunder);\n",
     ""),
]

# A failing connect gives up after its attempts unless somebody queued a
# prompt meanwhile.  tests/test_cwd_namespace.py.
CONNECTRETRY_MUTATIONS = [
    ("a prompt the hub queued by itself keeps a failing connect trying for good",
     "                    if not _fatal and any(not isinstance(p, HubPrompt)\n"
     "                                          for p in state.queued_prompts):\n",
     "                    if not _fatal and state.queued_prompts:\n"),

    ("a prompt somebody queued no longer keeps it trying",
     "                    if not _fatal and any(not isinstance(p, HubPrompt)\n"
     "                                          for p in state.queued_prompts):\n",
     "                    if False:\n"),
]

# A turn the CLI runs by itself is a turn from the moment the CLI says so,
# and nothing goes to the CLI while it says "running".
# tests/test_cli_turns.py.
CLITURN_MUTATIONS = [
    ("a turn the CLI starts is not begun at its init, so it looks idle until "
     "it shows -- the report",
     "                await self._begin_ghost_turn_if_needed(\n"
     "                    cause=\"the CLI started a turn of its own\", at_init=True)\n",
     "                pass\n"),

    ("any init between turns begins a turn, the CLI idle or not",
     "                    and (self._cli_state == \"running\" or self._cli_idle_inferred)):\n"
     "                await self._begin_ghost_turn_if_needed(\n",
     "                    ):\n"
     "                await self._begin_ghost_turn_if_needed(\n"),

    ("the CLI going idle is not acted on: nothing waiting is woken",
     "                    and session_state == \"idle\"):\n"
     "                # Its own word only:",
     "                    and False):\n"
     "                # Its own word only:"),

    ("a turn the CLI went idle on without a result stays open",
     "        if state.busy and not self.turn_active.is_set():\n"
     "            self._abandon_ghost_turn(\"the CLI went idle without its result\")\n",
     "        if False:\n"
     "            self._abandon_ghost_turn(\"the CLI went idle without its result\")\n"),

    ("a queued prompt goes to a CLI that says it is running",
     "        if not (self._cli_busy() or self.turn_active.is_set()):\n",
     "        if not (self.state.busy or self.turn_active.is_set()):\n"),

    ("a turn of ours starts while the CLI says it is running",
     "        return self._ghost_settled.is_set() and self._cli_quiet.is_set()\n",
     "        return self._ghost_settled.is_set()\n"),

    ("the dispatcher does not note the CLI's word, so what a turn of ours "
     "hears is never noted -- its 'idle' lands in the turn's queue, read no "
     "further than the result (found end-to-end against CLI 2.1.280)",
     "        self._note_cli_state(msg)\n",
     ""),

    ("the CLI's word, noted, is not kept",
     "        was_inferred = self._cli_idle_inferred\n        self._set_cli_state(value)\n",
     "        was_inferred = self._cli_idle_inferred\n"),

    ("a /model typed during one of the CLI's turns cuts it off",
     "        if not running and not await self._cli_free():\n",
     "        if False:\n"),

    ("the CLI's 'running' is not a turn to a reconnect",
     "        return self.state.busy or self._cli_working()\n",
     "        return self.state.busy\n"),

    ("a recycle cuts off a turn the CLI went straight on to",
     "        if not await self._cli_free():\n            if force:\n",
     "        if False:\n            if force:\n"),

    ("one the CLI began while the recycle was announced",
     "        if self._cli_busy():\n            # A turn of the CLI's began while that was said.\n",
     "        if False:\n            # A turn of the CLI's began while that was said.\n"),

    ("a turn of ours goes in, in the instant after a task's end",
     "            # later.\n"
     "            if not await self._wait_out_cli_turn_start():\n"
     "                return False\n",
     "            # later.\n"),

    ("a turn of ours does not ask again after its last await before the "
     "send, so a turn the CLI began meanwhile takes its prompt",
     "            if not self._turn_may_send():\n                log.info(",
     "            if False:\n                log.info("),

    ("a turn of ours, the bridge stopping in its settle, goes on to wait "
     "out a turn of the CLI's and sends",
     "            # later.\n"
     "            if not await self._wait_out_cli_turn_start():\n"
     "                return False\n",
     "            # later.\n"
     "            await self._wait_out_cli_turn_start()\n"),

    ("a turn of ours sends to a bridge that stopped during its last awaits",
     "            if self.stop_event.is_set():\n                return False\n"
     "            if not self._turn_may_send():",
     "            if not self._turn_may_send():"),

    ("a task's end that comes while what waits is handed on waits for the "
     "hand-on to end, unseen by the turn asking",
     "            if self.turn_active.is_set() or self._after_result_lock.locked():\n",
     "            if self.turn_active.is_set():\n"),

    ("asked again, the instant after a task's end does not hold it",
     "        return (self._interrupt_settled.is_set() and self._settle_left() <= 0\n"
     "                and self._ghost_settled_and_cli_quiet())\n",
     "        return (self._interrupt_settled.is_set()\n"
     "                and self._ghost_settled_and_cli_quiet())\n"),

    ("asked again, a turn the CLI began does not hold it",
     "        return (self._interrupt_settled.is_set() and self._settle_left() <= 0\n"
     "                and self._ghost_settled_and_cli_quiet())\n",
     "        return (self._interrupt_settled.is_set() and self._settle_left() <= 0)\n"),

    ("asked again, an interrupt winding down does not hold it",
     "        return (self._interrupt_settled.is_set() and self._settle_left() <= 0\n"
     "                and self._ghost_settled_and_cli_quiet())\n",
     "        return (self._settle_left() <= 0\n"
     "                and self._ghost_settled_and_cli_quiet())\n"),

    ("the turn is shown starting between the asking and the send",
     "            try:\n"
     "                await self.client.query(self._with_session_note(prompt_text))\n"
     "            except Exception as exc:\n"
     "                if _is_transport_death(exc):\n"
     "                    self._note_transport_death(_exc_reason(exc))\n"
     "                raise\n"
     "\n"
     "            # After the prompt is out, not before: each is an await, in which\n"
     "            # the CLI could begin a turn of its own that took the prompt.\n"
     "            # What the hub sent by itself is shown here, as it goes: one\n"
     "            # dropped on its way was never shown, so needs no word.\n"
     "            if isinstance(prompt_text, HubPrompt):\n"
     "                await self._broadcast_injected_prompt(prompt_text, during_turn=False)\n"
     "            await self.broadcast({\"type\": \"turn_start\", \"prompt\": prompt_text})\n"
     "            # Flip the toolbar to \"working\" now instead of waiting up to ~2s\n"
     "            # for the next status-ticker cycle (state.busy is already True).\n"
     "            await self._broadcast_status()\n",
     "            await self.broadcast({\"type\": \"turn_start\", \"prompt\": prompt_text})\n"
     "            await self._broadcast_status()\n"
     "            try:\n"
     "                await self.client.query(self._with_session_note(prompt_text))\n"
     "            except Exception as exc:\n"
     "                if _is_transport_death(exc):\n"
     "                    self._note_transport_death(_exc_reason(exc))\n"
     "                raise\n"),

    ("a loop's wakeup goes to a CLI that says it is running a turn not yet "
     "shown",
     "        # nudge behind it, into which the loop may go on by itself.\n"
     "        if self._cli_busy():\n",
     "        # nudge behind it, into which the loop may go on by itself.\n"
     "        if self.state.busy:\n"),

    ("a loop's wakeup goes in the instant after a task's end",
     "            await asyncio.sleep(delay)\n"
     "            # Not in the instant a turn or a task has ended, which the CLI may\n"
     "            # begin a turn of its own in, and says so only 20-80 ms later:\n"
     "            # waited out, then asked below.\n"
     "            if not await self._wait_out_cli_turn_start():\n"
     "                return\n",
     "            await asyncio.sleep(delay)\n"),

    ("a loop's wakeup due in the instant after a task's end is put off a "
     "minute for it, a deferral counted towards dropping the loop",
     "            if not await self._wait_out_cli_turn_start():\n"
     "                return\n"
     "        except asyncio.CancelledError:\n"
     "            return\n"
     "        if self.stop_event.is_set():\n"
     "            return\n",
     "        except asyncio.CancelledError:\n"
     "            return\n"
     "        if self.stop_event.is_set():\n"
     "            return\n"
     "        if self._settle_left() > 0:\n"
     "            self._wakeup_defers += 1\n"
     "            self._arm_wakeup(WAKEUP_MIN_DELAY, prompt, _keep_defers=True)\n"
     "            return\n"),

    ("a wakeup on its way goes after the loop was armed again, stopped or "
     "ended, or a turn of ours started",
     "            self._judge([p for p in self._on_their_way(HubPrompt.WAKEUP)\n"
     "                         if p.unwanted is None], \"superseded\")\n",
     ""),

    ("a wakeup that fired is queued as the user's prompt, not the hub's",
     "self.state.queued_prompts.append(HubPrompt(prompt, HubPrompt.WAKEUP))",
     "self.state.queued_prompts.append(prompt)"),

    ("an interrupt leaves a wakeup on its way to go straight after it",
     "            else:\n"
     "                log.info(\"interrupt: the loop's wakeup on its way is put off %.0fs\",\n",
     "            elif False:\n"
     "                log.info(\"interrupt: the loop's wakeup on its way is put off %.0fs\",\n"),

    ("an interrupt puts off the wakeup of a loop stopped meanwhile",
     "            if p.unwanted is not None:\n"
     "                continue\n"
     "            if p.origin == HubPrompt.LIMIT_RESUME:\n",
     "            if p.origin == HubPrompt.LIMIT_RESUME:\n"),

    ("a prompt let go of stays on its way, and a later interrupt puts it off",
     "        finally:\n            self._prompt_taken = None\n",
     "        finally:\n            pass\n"),

    ("what the hub sends by itself is shown as the queue pop hands it out, "
     "as the user's",
     "        if not isinstance(prompt, HubPrompt):\n"
     "            await self.broadcast({\"type\": \"user_message\", \"content\": prompt})\n",
     "        if True:\n"
     "            await self.broadcast({\"type\": \"user_message\", \"content\": prompt})\n"),

    ("what the hub sends by itself is never shown",
     "            if isinstance(prompt_text, HubPrompt):\n"
     "                await self._broadcast_injected_prompt(prompt_text, during_turn=False)\n",
     ""),

    ("a prompt typed in the words of one the hub queued is taken for it, "
     "and dropped beside it",
     "                if not any(q == payload for q in state.queued_prompts\n"
     "                           if not isinstance(q, HubPrompt)):\n",
     "                if payload not in state.queued_prompts:\n"),

    ("a CLI that says nothing of its state is not named",
     "                if self._cli_state is None:\n"
     "                    await self._say_the_cli_is_wordless()\n",
     ""),

    ("it is named after every turn",
     "        if self._said_wordless:\n            return\n",
     ""),

    ("a 'running' no turn comes of holds everything for good",
     "                if time.monotonic() - unseen_since >= limit:\n",
     "                if False:\n"),

    ("its watch is never started",
     "        if value == \"running\":\n            self._watch_cli_working()\n",
     "        if False:\n            self._watch_cli_working()\n"),

    ("a turn the CLI runs, slow to show, is taken for idle",
     "            if self.state.busy or self.turn_active.is_set() or self.state.connecting:\n",
     "            if self.turn_active.is_set() or self.state.connecting:\n"),

    ("taken for idle, what waits for it is not woken",
     "                    self._set_cli_state(\"idle\", inferred=True)\n"
     "                    await self._on_cli_idle()\n",
     "                    self._set_cli_state(\"idle\", inferred=True)\n"),

    ("one typed just after a turn of ours waits for nothing it can see",
     "            try:\n"
     "                await asyncio.wait_for(self._cli_quiet.wait(), TURN_END_SETTLE_S)\n",
     "            try:\n"
     "                pass\n"),

    ("a deferred reconnect runs under a turn the CLI said it is running",
     "                    or self._cli_busy() or self.state.connecting)\n",
     "                    or self.state.busy or self.state.connecting)\n"),

    ("a deferred reconnect does not ask again after its announcement",
     "        # again with nothing awaited before the reconnect.  Its end pokes.\n"
     "        if self._reconnect_blocked():\n            return False\n",
     "        # again with nothing awaited before the reconnect.  Its end pokes.\n"),

    ("a task's end does not start the settle",
     "        if not self.turn_active.is_set():\n            self._task_ended_at = time.monotonic()\n",
     ""),

    ("the settle is not re-checked, so the patch's end slips past it",
     "            if wait <= 0:\n                return True\n",
     "            if True:\n                return True\n"),

    ("a deferred reconnect does not wait out the settle",
     "        if not await self._wait_out_cli_turn_start():\n            return False\n"
     "        reason = self._deferred_reconnect\n",
     "        reason = self._deferred_reconnect\n"),

    ("a ghost turn's end does not wake the worker for a deferred reconnect",
     "                or self._deferred_reconnect is not None):\n",
     "                or False):\n"),

    ("bg-done does not ring when the CLI is done with the task",
     "            ring_bell(state, \"bg-done\")\n            await self._flush_bell()\n"
     "        self._turn_for_task = False\n",
     "            pass\n"
     "        self._turn_for_task = False\n"),

    ("bg-done rings for any turn the CLI ran",
     "                if (isinstance(origin, dict) and origin.get(\"kind\") == \"task-notification\"\n",
     "                if (True\n"),

    ("bg-done rings though a prompt waits to go",
     "        more_work = bool((state.queued_prompts and state.queue_editing_index != 0)\n",
     "        more_work = bool((False)\n"),

    ("bg-done waits for a prompt being edited, which waits for the user",
     "        more_work = bool((state.queued_prompts and state.queue_editing_index != 0)\n",
     "        more_work = bool((state.queued_prompts)\n"),

    ("bg-done rings though the turn left more work running",
     "                         or self._active_bg_tasks())\n",
     "                         )\n"),

    ("bg-done rings for a task's turn that was interrupted",
     "            # Stopped, not dealt with: nothing for bg-done to announce.\n"
     "            self._turn_for_task = False\n",
     "            # Stopped, not dealt with: nothing for bg-done to announce.\n"
     "            pass\n"),
]

# /move copies the whole session and can delete the original, or marks it
# (tests/test_move_delete_original.py).
MOVEWHOLE_COPY_MUTATIONS = [
    ("the copy is the transcript alone, as it was",
     "        if old_folder.is_dir():\n",
     "        if False:\n"),

    ("the original's name is copied, for the CLI to stamp back on the copy",
     '                if path.is_dir() or rel == Path("custom-title.json"):\n',
     "                if path.is_dir():\n"),

    ("a subagent's transcript is copied untouched",
     '                if rel.parts[0] == "subagents" and path.suffix == ".jsonl":\n',
     "                if False:\n"),

    ("every .jsonl in the folder is rewritten, a tool's saved output too",
     '                if rel.parts[0] == "subagents" and path.suffix == ".jsonl":\n',
     '                if path.suffix == ".jsonl":\n'),

    ("a subagent's transcript is rewritten as if it were the session's own",
     "                    copy_session_file(path, dest, new_id, old_id=old_id, **rewrite)\n",
     "                    copy_session_file(path, dest, new_id, **rewrite)\n"),

    ("the rewind backups stay behind",
     "        if old_hist.is_dir():\n",
     "        if False:\n"),

    ("half a copy is left behind",
     "        for p in ours:\n",
     "        for p in []:\n"),

    ("a failed transcript copy leaves its temporary file",
     "        tmp.unlink(missing_ok=True)\n        raise\n",
     "        raise\n"),

    ("paths into the original's folder are left pointing at it",
     "                    if fix is not None and any(m in stripped for m in mentions):\n",
     "                    if False:\n"),

    ("the transcript beside the folder is not relocated",
     '        + r"(?=[\\\\/]|\\.jsonl)",\n',
     '        + r"(?=[\\\\/])",\n'),

    ("only one separator is understood",
     '    split = re.compile(r"[\\\\/]+")\n',
     '    split = re.compile(r"[\\\\]+")\n'),

    ("a path in another case is missed",
     '        re.IGNORECASE if os.name == "nt" else 0)\n',
     "        0)\n"),

    ("a replacement drops the escaping of what it replaces",
     "            lambda m: split.search(m.group(0)).group(0).join(new_parts), s)\n",
     "            lambda m: str(new), s)\n"),

    ("a record is counted with the blank lines",
     "        return sum(1 for line in f if line.strip())\n",
     "        return sum(1 for line in f)\n"),
]

MOVEWHOLE_TRASH_MUTATIONS = [
    ("a session's records are gathered before its bridge's last saves land, one left behind",
     "    if not drain(_SETTLE_RECORDS_S):\n",
     "    if not True:\n"),
    ("a session deleted on the event loop stalls every tab while its files' lanes finish",
     "    assert not on_event_loop(), \"a session's files are gathered off the event loop\"\n",
     ""),
    ("a session's files gathered before its lanes finished, one left behind, says nothing",
     "        log.warning(\"gathering session %s's files with writes or removals of the hub's \"\n",
     "        log.debug(\"gathering session %s's files with writes or removals of the hub's \"\n"),
    ("the folder and the rewind backups stay behind",
     "    for path in restorable[1:]:\n",
     "    for path in []:\n"),

    ("the hub's records of it stay behind, or go for good",
     "    restorable += _orch2_state_dir(config_dir).glob(f\"*/*{_sanitize_cwd(sid)}*.json\")\n",
     ""),

    ("a deletion that half fails says nothing",
     "            except OSError as exc:\n                left.append(f\"{path}: {exc}\")\n"
     "    return left + _delete(disposable)\n",
     "            except OSError as exc:\n                pass\n"
     "    return left + _delete(disposable)\n"),

    ("a copy that did not start keeps its folder and backups",
     "    return _delete(restorable + disposable)\n",
     "    return _delete(restorable[:1] + disposable)\n"),

    ("the rest goes even when the transcript would not",
     "    send2trash(str(jsonl))\n",
     "    try:\n        send2trash(str(jsonl))\n    except OSError:\n        pass\n"),

    ("the hub deleting it is not kept",
     "            record[\"deleter\"] = deleter\n",
     "            pass\n"),
]

# A turn run in a moved original makes it a session of its own again.
MOVEWHOLE_BRIDGE_MUTATIONS = [
    ("a turn in the original leaves it marked as moved",
     "            await self._note_worked_in()\n",
     ""),
]

MOVEWHOLE_SERVER_MUTATIONS = [
    ("asking to delete is ignored",
     "    if delete_original:\n        task = asyncio.create_task(\n",
     "    if False:\n        task = asyncio.create_task(\n"),

    ("anything a client sends deletes",
     '    delete_original = msg.get("delete_original") is True\n',
     '    delete_original = msg.get("delete_original") is not None\n'),

    ("the original is not marked as moved",
     "    await asyncio.to_thread(functools.partial(\n        save_moved_record, sid, {\n",
     "    await asyncio.to_thread(functools.partial(\n        lambda *a, **k: None, sid, {\n"),

    ("the deletion asked for is not recorded, so a restart forgets it",
     "            \"account\": target_cfg}, src_cfg, delete=delete_original,\n",
     "            \"account\": target_cfg}, src_cfg,\n"),

    ("the hub doing it is not named",
     "        deleter=_this_hub() if delete_original else None))\n",
     "        deleter=None))\n"),

    ("the record goes to the bin saying to delete, so a restored session is "
     "deleted again",
     "        await asyncio.to_thread(_keep_moved_original, sid, src_cfg)\n"
     "        left = await asyncio.to_thread(trash_session, src_jsonl, src_cfg)\n",
     "        left = await asyncio.to_thread(trash_session, src_jsonl, src_cfg)\n"),

    ("a hub started meanwhile finishes another's deletion",
     "            if await asyncio.to_thread(_another_hub_running, rec[\"deleter\"]):\n",
     "            if False:\n"),

    ("a stopped hub is taken for a running one",
     "    except psutil.NoSuchProcess:\n        return False\n",
     "    except psutil.NoSuchProcess:\n        return True\n"),

    ("a stopped hub's pid, now another process's, is taken for it",
     "    return not isinstance(want, (int, float)) or abs(started - want) < 0.01\n",
     "    return True\n"),

    ("a refused deletion stays recorded, so a restart tries it again",
     "        await asyncio.to_thread(_keep_moved_original, src_jsonl.stem, src_cfg)\n",
     ""),

    ("a deletion cut short by a restart is never finished",
     "    asyncio.create_task(_after_the_old_hub(_finish_interrupted_deletions),\n"
     "                        name=\"move-trash-restore\")\n",
     ""),

    ("a session being deleted can be opened meanwhile",
     "    if sid and sid in _trashing_sids:\n",
     "    if False:\n"),

    ("a copy that did not start is left behind",
     "        left = await asyncio.to_thread(discard_session, dest_jsonl, target_cfg)\n",
     "        left = []\n"),

    ("a scan that could not look is taken for nobody having it",
     "    except proc_guard.ForeignScanFailed as exc:\n"
     "        return f\"other Claude processes could not be checked for it ({exc})\", []\n",
     "    except proc_guard.ForeignScanFailed as exc:\n"
     "        holders = []\n"),

    ("a deletion that left files behind is reported as plain news",
     "                            \"subtype\": \"info\" if why is None and not left else \"warning\",\n",
     "                            \"subtype\": \"info\" if why is None else \"warning\",\n"),

    ("a copy in an account the scan does not cover is taken for gone",
     "    if (to[\"session_id\"] not in known\n"
     "            and find_session_dir(to[\"session_id\"], to[\"account\"]) is None):\n",
     "    if (to[\"session_id\"] not in known):\n"),

    ("the most recent session in a directory opens while a move deletes it",
     "        # \"The most recent in cwd\" may be one a move is deleting.\n"
     "        _refuse_if_trashing(seed_id)\n",
     ""),

    ("the deletion does not wait for the copy",
     '        if getattr(br, "client", None) is not None and not st.connecting:\n',
     "        if True:\n"),

    ("a copy that never comes up is waited for forever",
     "        if time.monotonic() >= deadline:\n            return (f\"the copy had not started",
     "        if False:\n            return (f\"the copy had not started"),

    ("a copy that gave up is waited for",
     "        if not st.connecting:\n            return \"the copy did not start\"\n",
     ""),

    ("a copy closed before it came up is waited for",
     "        if runtimes.get(new_rt.rid) is not new_rt:\n",
     "        if False:\n"),

    ("an original opened again is deleted under it",
     "    if _live_runtime_for(sid) is not None:\n        return \"it was opened again\", []\n",
     "    if False:\n        return \"it was opened again\", []\n"),

    ("an original another process has open is deleted under it",
     "    if holders:\n        return \"another Claude process has it open\", []\n",
     "    if False:\n        return \"another Claude process has it open\", []\n"),

    ("a copy short of records does not stop the deletion",
     "    if ours < theirs:\n",
     "    if False:\n"),

    ("a refused deletion is not said",
     "    await new_rt.broadcast({\"type\": \"system_msg\",\n"
     "                            \"subtype\": \"info\" if why is None and not left else \"warning\",\n",
     "    (lambda m: None)({\"type\": \"system_msg\",\n"
     "                            \"subtype\": \"info\" if why is None and not left else \"warning\",\n"),

    ("a moved original is not marked in the list",
     '            s["moved_to"] = _moved_to(s, out, live_titles, known)\n',
     "            pass\n"),

    ("a copy that is gone is still pointed at",
     "    if (to[\"session_id\"] not in known\n"
     "            and find_session_dir(to[\"session_id\"], to[\"account\"]) is None):\n",
     "    if False:\n"),

    ("the copy's title is what the move named it, not what it is now",
     "             or next((s.get(\"title\") for s in listed\n",
     "             or next((None for s in listed\n"),

    ("a running copy's title is not looked at",
     '    title = (live_titles.get(to["session_id"])\n',
     "    title = (None\n"),
]

MOVEWHOLE_LOBBY_MUTATIONS = [
    ("a moved original opens itself, not its copy",
     "    const opens = to || s;\n",
     "    const opens = s;\n"),

    ("a moved original is not marked",
     "    if (to) {\n      const where",
     "    if (false) {\n      const where"),

    ("a moved original is not dimmed",
     "    item.className = 'lobby-item' + (to ? ' lobby-item-moved' : '');\n",
     "    item.className = 'lobby-item';\n"),

    ("\"open the original\" opens the copy",
     "        const item = e.target.closest('[data-sid]');\n",
     "        const item = e.target.closest('.lobby-item');\n"),

    ("the copy's account is never named",
     "      if (to.account && _acctName(to.account) !== acct) where.push(_acctName(to.account));\n",
     ""),

    ("the copy's account is named even when it is the original's",
     "      if (to.account && _acctName(to.account) !== acct) where.push(_acctName(to.account));\n",
     "      if (to.account) where.push(_acctName(to.account));\n"),
]

MOVEWHOLE_UI_MUTATIONS = [
    ("the checkbox is never sent",
     "      delete_original: !!deleteOriginal,\n",
     ""),

    ("the checkbox is sent whatever it says",
     "      delete_original: !!deleteOriginal,\n",
     "      delete_original: true,\n"),

    ("the checkbox is not remembered",
     "      _rememberDelete(del.checked);\n",
     ""),

    ("the button does not say a remembered deletion is coming",
     "    del.checked = _deleteWanted();\n    sayWhatGoDoes();\n",
     "    del.checked = _deleteWanted();\n"),

    ("the button does not say a deletion just ticked is coming",
     "      _rememberDelete(del.checked);\n      sayWhatGoDoes();\n",
     "      _rememberDelete(del.checked);\n"),

    ("the checkbox does not start as last left",
     "    del.checked = _deleteWanted();\n",
     ""),
]

COMPACTION_CMD_MUTATIONS = [
    ("/autocompact hides that the CLI has yet to take it",
     "    if cli is not None and compaction_env(*cli) != compaction_env(at, on):\n",
     "    if False:\n"),

    ("/autocompact claims a change the CLI already has is still to come",
     "    if cli is not None and compaction_env(*cli) != compaction_env(at, on):\n",
     "    if cli is not None:\n"),
]

# A launch's ANTHROPIC_API_KEY bills the session that launch opens and no other
# (2026-10-10: "can you make ANTHROPIC_API_KEY only work for the session that
# was loaded with that key set?"), as --agent-name already named one.
# tests/test_session_api_key.py; design.md §6g.
SESSIONKEY_SERVER_MUTATIONS = [
    ("the launch's key stays in the environment, for every CLI -- the report",
     '    return (os.environ.pop("ANTHROPIC_API_KEY", None) or "").strip() or None',
     '    return (os.environ.get("ANTHROPIC_API_KEY") or "").strip() or None'),

    ("a detached child is not given the key its launch took",
     '        env["ANTHROPIC_API_KEY"] = cfg.api_key\n',
     "        pass\n"),

    ("a launch with a key of its own is sent to a subscription sign-in",
     "    if api_key or auth.is_logged_in():\n",
     "    if auth.is_logged_in():\n"),

    ("every session the hub opens inherits its launch's key",
     '    overrides["api_key"] = _session_key(seed_id, api_key)\n',
     ""),

    ("a session reopened forgets the key it had",
     "    return launch_key or (_session_api_keys.get(sid) if sid else None)\n",
     "    return launch_key\n"),

    ("a remembered key beats the one a launch gives now",
     "    return launch_key or (_session_api_keys.get(sid) if sid else None)\n",
     "    return (_session_api_keys.get(sid) if sid else None) or launch_key\n"),

    ("a hub bridge does not report the session ids its CLI gives",
     "    br.on_session_id = lambda sid, id_cfg: _on_session_id(sid, id_cfg, st)\n",
     ""),

    ("a session named with a key is not remembered with it",
     "    key = getattr(cfg, \"api_key\", None)\n    if key:\n"
     "        _session_api_keys[sid] = key\n",
     "    key = getattr(cfg, \"api_key\", None)\n    if key:\n"
     "        pass\n"),

    ("a restart's replacement opens a session without the key it ran with",
     "    if not cfg.api_key:\n        key = _session_key(resume_id)\n",
     "    if False:\n        key = _session_key(resume_id)\n"),

    ("/resume carries the tab's key to the session it switches to",
     '    overrides["api_key"] = _session_key(target, launch_key)\n',
     ""),

    ("/resume gives the session it switches to no key of its own",
     '    overrides["api_key"] = _session_key(target, launch_key)\n',
     '    overrides["api_key"] = _session_key(None, launch_key)\n'),

    ("the session picked in the picker loses the launch's key",
     "    if _picker_mode:\n        launch_key = config.api_key\n",
     "    if False:\n        launch_key = config.api_key\n"),

    ("a tab yet to start a session loses the launch's key on /cwd",
     '    elif target is None and not getattr(state, "session_id", None):\n',
     "    elif False:\n"),

    ("a tab yet to start a session forces its key on a session it switches to",
     "    elif target is None and not getattr(",
     "    elif not getattr("),

    ("/resume forgets the key of the session it leaves",
     "    if _default_runtime is not None:\n"
     "        _remember_session_key(_default_runtime)\n",
     ""),

    ("the picker gives a session the launch brought no key for none",
     "    if not config.api_key and _default_runtime is not None:\n"
     "        key = _session_key(session_id)\n",
     "    if False:\n"
     "        key = _session_key(session_id)\n"),

    ("a joining launch does not hand its key over",
     '        "api_key": cfg.api_key,\n',
     ""),

    ("the key is not put on the wire",
     '        "api_key": api_key,\n        "compact_at": compact_at,\n',
     '        "compact_at": compact_at,\n'),

    ("the hub ignores the key a launch sent",
     '    api_key = (api_key.strip() if isinstance(api_key, str) else "") or None\n',
     "    api_key = None\n"),

    ("a new session is not given the key its launch sent",
     "                                   api_key=api_key, compact_at=compact_at,\n",
     "                                   api_key=None, compact_at=compact_at,\n"),

    ("a session already open ignores a launch's key",
     '        if getattr(existing.config, "api_key", None) != api_key:\n',
     "        if False:\n"),

    ("a launch without a key leaves an open session on the one it has",
     '        if getattr(existing.config, "api_key", None) != api_key:\n',
     '        if api_key and getattr(existing.config, "api_key", None) != api_key:\n'),

    ("a launch that changes no key reconnects the open session anyway",
     '        if getattr(existing.config, "api_key", None) != api_key:\n',
     "        if True:\n"),

    ("a launch without a key leaves the session's key remembered",
     "        if _session_api_keys.pop(target_sid, None):\n",
     "        if _session_api_keys.get(target_sid):\n"),

    ("a launch without a key forgets every session's",
     "        if _session_api_keys.pop(target_sid, None):\n",
     "        if _session_api_keys.clear() or True:\n"),

    ("an open session's tabs are not told why a launch reconnected it",
     "            await existing.broadcast({\n"
     '                "type": "system_msg", "subtype": "info",\n'
     '                "data": {"message": f"Reconnecting: this session now "\n',
     "            await existing.broadcast({\n"
     '                "type": "system_msg", "subtype": "info",\n'
     '                "data": {"message": f"Reconnecting. "\n'),

    ("a session still stopping remembers its key again",
     "    if rt.bridge is not None:\n        rt.bridge.on_session_id = None\n",
     ""),

    ("a launch's key for an open session waits for a reconnect that never comes",
     "            _replace_runtime_config(existing, api_key=api_key)\n"
     "            need_reconnect = True\n",
     "            _replace_runtime_config(existing, api_key=api_key)\n"),

    ("a key a live session is given is not billed until its next turn",
     '    if "api_key" in changes and rt.state is not None:\n',
     "    if False:\n"),

    ("a key a live session drops leaves it billed to one until its next turn",
     '        apply_api_key_source(rt.state, OWN_KEY_SOURCE if new_cfg.api_key else "none",\n',
     "        apply_api_key_source(rt.state, OWN_KEY_SOURCE,\n"),

    ("closing a session forgets its key",
     "    _remember_session_key(rt)\n    runtimes.pop(rt.rid, None)",
     "    runtimes.pop(rt.rid, None)"),

    ("a closing session's key is not kept",
     "        _session_api_keys[sid] = key\n",
     "        pass\n"),

    ("a restart hands no keys over",
     "    if keys:\n        env[HANDOVER_KEYS_ENV] = json.dumps(keys, sort_keys=True)\n",
     ""),

    ("a restart hands over only the closed sessions' keys",
     "    for rt in runtimes.values():\n"
     '        key = getattr(rt.config, "api_key", None)\n',
     "    for rt in []:\n"
     '        key = getattr(rt.config, "api_key", None)\n'),

    ("a new conversation loses its key across a restart",
     '        env["ANTHROPIC_API_KEY"] = launch_key\n',
     "        pass\n"),

    ("a resumed primary's key goes as the launch key as well",
     "                  if state is not None and not sid else None)\n",
     "                  if state is not None else None)\n"),

    ("a closed primary's key goes to whatever session the replacement opens",
     "                  if state is not None and not sid else None)\n",
     "                  if not sid else None)\n"),

    ("a picker still to choose is restarted as a new conversation",
     "    fresh = state is not None and not sid and not _picker_mode\n",
     "    fresh = state is not None and not sid\n"),

    ("a restart while the picker chooses continues a session nobody chose",
     "    elif _picker_mode:\n"
     "        # Still to choose: the replacement is a picker again.\n"
     '        child.append("--resume")\n',
     ""),

    ("a picker still to choose opens the directory's most recent session",
     "            continue_recent=(cfg.resume is None and not cfg.no_continue\n",
     "            continue_recent=(not cfg.no_continue\n"),

    ("a restart's fresh start continues the most recent session after all",
     "                             and not cfg.start_fresh))\n",
     "                             ))\n"),

    ("a restart's replacement still to choose shows a console picker",
     "    if cfg.resume == _PICKER_SENTINEL and not cfg.take_over and not cfg.browser_picker:\n",
     "    if cfg.resume == _PICKER_SENTINEL and not cfg.browser_picker:\n"),

    ("the new hub leaves the handed-over keys in its environment",
     "    raw = os.environ.pop(HANDOVER_KEYS_ENV, None)",
     "    raw = os.environ.get(HANDOVER_KEYS_ENV)"),

    ("a garbled hand-over stops the new hub",
     "    try:\n        data = json.loads(raw)\n    except ValueError:\n        return {}\n",
     "    data = json.loads(raw)\n"),

    ("a launch's key is not announced",
     "    if not key:\n        return None\n    return (\"ANTHROPIC_API_KEY is set:",
     "    if True:\n        return None\n    return (\"ANTHROPIC_API_KEY is set:"),

    ("/apikey off keeps the key",
     "        _replace_runtime_config(rt, api_key=None)\n",
     ""),

    ("/apikey off leaves the key remembered",
     "            _session_api_keys.pop(sid, None)\n",
     "            pass\n"),

    ("/apikey off does not reconnect",
     '            rt.bridge.event_queue.put_nowait(("connect", ""))\n'
     '        text = ("This session no longer',
     '            pass\n'
     '        text = ("This session no longer'),

    ("/apikey with a word it does not know drops the key",
     '    if arg not in ("", "off"):\n',
     '    if arg not in ("", "off") and False:\n'),

    ("a dropped key comes back to the primary session with /cwd",
     "    if rt is _default_runtime:\n        config = new_cfg\n",
     ""),
]

SESSIONKEY_MOVE_MUTATIONS = [
    ("a moved session loses its key",
     '        "api_key": getattr(rt.config, "api_key", None),\n',
     ""),

    ("a moved session's spend on keys starts over",
     "    if key_spent:\n"
     "        await asyncio.to_thread(save_session_cost, new_id,\n",
     "    if False:\n"
     "        await asyncio.to_thread(save_session_cost, new_id,\n"),

    ("a move files a cost record for a session that spent nothing on keys",
     "    if key_spent:\n"
     "        await asyncio.to_thread(save_session_cost, new_id,\n",
     "    if True:\n"
     "        await asyncio.to_thread(save_session_cost, new_id,\n"),

    ("the copy starts without the session's key",
     '            agent_labels=carry["agent_labels"],\n'
     '            resume_interrupted_turn=True, api_key=carry["api_key"],\n',
     '            agent_labels=carry["agent_labels"],\n'
     '            resume_interrupted_turn=True,\n'),

    ("an original put back after a failed move loses its key",
     '                agent_labels=carry["agent_labels"],\n'
     '                resume_interrupted_turn=True, api_key=carry["api_key"],\n',
     '                agent_labels=carry["agent_labels"],\n'
     '                resume_interrupted_turn=True,\n'),
]

SESSIONKEY_BRIDGE_MUTATIONS = [
    ("the session's CLI is not given its key",
     '        if getattr(self.config, "api_key", None):\n'
     '            kwargs["env"]["ANTHROPIC_API_KEY"] = self.config.api_key\n',
     ""),

    ("a session id the CLI gives is not reported",
     "        if self.on_session_id is not None:\n"
     "            self.on_session_id(sid, self.config)\n",
     ""),

    ("the id a new one replaces is not reported",
     "        if old and old != sid:\n            self._report_session_id(old)\n",
     "        if old and old != sid:\n"),

    ("/clear does not report the id it drops",
     "        if state.session_id:\n            self._report_session_id(state.session_id)\n",
     ""),

    ("an init's session id is not reported",
     "            if sid:\n                self._take_session_id(sid)\n",
     "            if sid:\n                self.state.session_id = sid\n"),
]

SESSIONKEY_BTW_MUTATIONS = [
    ("a side question is billed to the account, not the session's key",
     '    if getattr(config, "api_key", None):\n'
     '        kwargs["env"]["ANTHROPIC_API_KEY"] = config.api_key\n',
     ""),
]

SESSIONKEY_CONFIG_MUTATIONS = [
    ("the key shows in the config's repr, and so in any log of it",
     "    api_key: str | None = field(default=None, repr=False)\n",
     "    api_key: str | None = None\n"),
]

SESSIONKEY_STATE_MUTATIONS = [
    ("a session given a key starts out as a subscription",
     "        apply_api_key_source(state, OWN_KEY_SOURCE, config_dir)\n",
     "        pass\n"),

    ("a session given a key reads its plan from the hub's account",
     "        subscription_plan=detect_subscription_plan(config_dir) if sub else None,\n",
     "        subscription_plan=detect_subscription_plan() if sub else None,\n"),
]

SESSIONKEY_CMD_MUTATIONS = [
    ("/apikey goes to the CLI as a command it does not know",
     '    if cmd == "apikey":\n',
     '    if cmd == "apikey-never":\n'),
]

APIKEY_USAGEJS_MUTATIONS = [
    ("a key session's note is drawn as an empty report",
     "    if (typeof data.note === 'string' && data.note) {\n",
     "    if (false) {\n"),
]

APIKEY_STATUSJS_MUTATIONS = [
    ("the plan field's explanation is not shown on hover",
     "    _set(elPlan, 'title', status.plan_title || 'Plan');\n",
     ""),
]

# Any effort level goes to the CLI, which says when it does not know one.
# tests/test_effort_levels.py.
EFFORT_CONFIG_MUTATIONS = [
    ("the command line keeps a list of its own",
     "        type=str.lower,\n",
     '        type=str.lower, choices=["auto", "low", "medium", "high", "max"],\n'),
    ("the command line does not fold case",
     "        type=str.lower,\n",
     "        type=str,\n"),
    ("the list does not offer xhigh",
     'EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")\n',
     'EFFORT_LEVELS = ("low", "medium", "high", "max")\n'),
]

EFFORT_CMD_MUTATIONS = [
    ("/effort keeps a list of its own",
     "        if len(val.split()) == 1:\n",
     "        if val in EFFORT_CHOICES:\n"),
    ("/effort takes several words as a level",
     "        if len(val.split()) == 1:\n",
     "        if True:\n"),
    ("the list does not mark a level it does not offer",
     "        names.append(current)\n",
     "        pass\n"),
]

EFFORT_BRIDGE_MUTATIONS = [
    ("the CLI's refusal is not looked for",
     "            if unknown is not None:\n",
     "            if False:\n"),
    ("a refused level stays the session's",
     "            give_setting(self.state, \"effort\", \"auto\")\n",
     ""),
    ("a refusal of an older level drops the new one",
     "        if self.state.effort == level:\n",
     "        if True:\n"),
    ("the refusal is not shown",
     '            "data": {"message": message},\n',
     '            "data": {"message": ""},\n'),
    ("the status bar keeps showing the refused level",
     '        self._spawn_side_task(self._broadcast_status(), "effort-refused-status")\n',
     ""),
    ("a refused level stays in the Config the session is rebuilt from",
     "        if self.on_effort_refused is not None:\n"
     "            self.on_effort_refused(level)\n",
     ""),
]

EFFORT_SERVER_MUTATIONS = [
    ("a hub bridge does not report a refused level",
     "    br.on_effort_refused = lambda level: _drop_refused_effort(br, level)\n",
     ""),
    ("a refused level is left in the session's Config",
     '    if rt is not None and getattr(rt.config, "effort", None) == level:\n',
     "    if False:\n"),
    ("a launch's level is passed on in the case it came in",
     '    effort = (body.get("effort") or "").strip().lower() or None\n',
     '    effort = (body.get("effort") or "").strip() or None\n'),
]

# What each CLI spent counts once across the session's CLIs and hubs, by
# what each version restores.  tests/test_session_cost.py.
COST_SESSION_MUTATIONS = [
    ("a session record is written there and then, on the event loop its bridge asks on",
     "        write_whole(_session_record_file(kind, session_id, config_dir),\n",
     "        (lambda p, d: p.parent.mkdir(parents=True, exist_ok=True) or p.write_bytes(d))(\n"
     "            _session_record_file(kind, session_id, config_dir),\n"),
    ("a session record is kept without its session's id, and read back as none",
     '                    json.dumps({**record, "session_id": session_id,\n',
     '                    json.dumps({**record,\n'),

    ("a record being replaced is read as none, and saved over",
     "        data = read_json(_session_record_file(kind, session_id, config_dir))\n",
     "        data = json.loads(_session_record_file(kind, session_id, config_dir)\n"
     '                          .read_text(encoding="utf-8"))\n'),

    ("another session's saved total is taken for this one's",
     '            or rec.get("sessionId") != session_id:\n',
     "            or False:\n"),

    ("a total the CLI would refuse is taken",
     "            and math.isfinite(total) and 0 <= total <= _COST_STATE_MAX):\n",
     "            ):\n"),

    ("the first saved total is taken, not the last",
     "            for line in reversed(lines if pos == start else lines[1:]):\n",
     "            for line in (lines if pos == start else lines[1:]):\n"),

    ("a record cut between two reads is lost",
     '            head = lines[0] if pos > start else b""\n',
     '            head = b""\n'),

    ("a range is read past its start",
     "            step = min(chunk, pos - start)\n",
     "            step = min(chunk, pos)\n"),
]

COST_STATE_MUTATIONS = [
    ("what the new CLI does not count is dropped -- the gap",
     "    state.cost_carried += final - restored\n",
     "    pass\n"),

    ("a restore cannot take back what was carried already",
     "    state.cost_carried += final - restored\n",
     "    state.cost_carried += max(0.0, final - restored)\n"),

    ("what was carried is left out of the figure",
     "        state.total_cost_usd = state.cost_reported + state.cost_carried\n",
     "        state.total_cost_usd = state.cost_reported\n"),

    ("a carried CLI's last report is carried again",
     "    state.cost_carried += final - restored\n    state.cost_reported = None\n",
     "    state.cost_carried += final - restored\n"),

    ("the SDK's CLI is taken to restore what it does not",
     "    return parts > (2, 1, 259)\n",
     "    return True\n"),

    ("a figure started over keeps where the old transcript was read to",
     "    state.cost_reported = None\n    state.cost_carried = 0.0\n"
     "    state.cost_mark_size = None\n",
     "    state.cost_reported = None\n    state.cost_carried = 0.0\n"),

    ("a CLI that does not say its version is taken not to restore",
     "    except ValueError:\n        return True\n    return parts",
     "    except ValueError:\n        return False\n    return parts"),
]

COST_BRIDGE_MUTATIONS = [
    # What a session spent on API keys: each CLI's own total, measured from
    # where it started.  tests/test_session_cost.py; design.md §6g.
    ("the transcript is read for a CLI on no key too",
     "        if not cli_bills_key(st):\n            st.key_cost_base = None\n"
     "        elif not restores:\n",
     "        if False:\n            st.key_cost_base = None\n"
     "        elif not restores:\n"),

    ("a CLI that restores nothing is measured from what was saved",
     "        elif not restores:\n            st.key_cost_base = 0.0\n",
     "        elif False:\n            st.key_cost_base = 0.0\n"),

    ("what a key CLI restores is counted as spent on the key",
     "            st.key_cost_base = last_saved\n",
     "            st.key_cost_base = 0.0\n"),

    ("a resumed session the hub cannot find is measured from nothing",
     "            st.key_cost_base = None if self._cost_resume_target == sid else 0.0\n",
     "            st.key_cost_base = 0.0\n"),

    ("a new session without a transcript yet is not counted at first",
     "            st.key_cost_base = None if self._cost_resume_target == sid else 0.0\n",
     "            st.key_cost_base = None\n"),

    ("a session the SDK started instead is taken for the one asked",
     "            st.key_cost_base = None if self._cost_resume_target == sid else 0.0\n",
     "            st.key_cost_base = None if self._cost_resume_target else 0.0\n"),

    ("the settle and each report disagree on an init that names no key",
     "        if not cli_bills_key(st):\n            st.key_cost_base = None\n",
     "        if not st.cli_on_key:\n            st.key_cost_base = None\n"),

    ("what a CLI on a key spent after its last report is not counted",
     "                st.key_cost_usd += max(0.0, final - reported)\n",
     "                pass\n"),

    ("what a CLI spent after its last report goes where the next one runs",
     "            if self._cost_prev_on_key:\n",
     "            if st.cli_on_key:\n"),

    ("a new CLI keeps the last one's billing until its init says",
     "        self.state.cli_on_key = None\n",
     ""),

    ("the CLI before the new one is forgotten",
     "            self._cost_prev_on_key = cli_bills_key(self.state)\n",
     "            self._cost_prev_on_key = None\n"),

    ("a second connect forgets the CLI that ran the last turn",
     "        if not self._cost_settle_due:\n"
     "            self._cost_prev_on_key = cli_bills_key(self.state)\n",
     "        if True:\n"
     "            self._cost_prev_on_key = cli_bills_key(self.state)\n"),

    ("a CLI that resumes is taken for a new session",
     "        self._cost_resume_target = target\n",
     "        self._cost_resume_target = None\n"),

    ("a kept record does not say what its CLI ran on",
     '"key_spent": st.key_cost_usd, "cli_on_key": cli_bills_key(st),',
     '"key_spent": st.key_cost_usd,'),

    ("the billing of the CLI another hub ran is not taken back",
     "        self._cost_prev_on_key = on_key if isinstance(on_key, bool) else None\n",
     ""),

    ("the transcript is read again for where a never-reporting CLI started",
     "                if saved_on_exit is None:\n"
     "                    # Nothing saved since: that is also the transcript's last.\n"
     "                    last_saved = reported\n",
     ""),

    ("a CLI that never reported is not carried -- a total counted twice",
     "        if reported is None and mark is not None and st.cost_restores is not None:\n",
     "        if False:\n"),

    ("a restoring CLI that never reported is taken to have started from nothing",
     "                reported = st.cost_mark_saved\n",
     "                reported = 0.0\n"),

    ("nor when where it started was not looked up",
     "                reported = saved_cost(jsonl, sid, 0, mark) or 0.0\n",
     "                reported = 0.0\n"),

    ("key spend is not kept",
     '            "key_spent": st.key_cost_usd, "cli_on_key"',
     '            "cli_on_key"'),

    ("kept key spend is not taken back",
     '        st.key_cost_usd = max(0.0, number("key_spent") or 0.0)\n',
     ""),

    ("a failed settle measures the new CLI from where the old one was",
     "            self.state.key_cost_base = None\n",
     ""),

    ("a new CLI never settles -- the gap",
     "        self._cost_settle_due = True\n",
     ""),

    ("every init settles again",
     "                self._cost_settle_due = False\n"
     "                await self._settle_cost(",
     "                await self._settle_cost("),

    ("the CLI's version is not asked",
     "        restores = restores_saved_cost(version)\n",
     "        restores = True\n"),

    ("what the last CLI saved on its way out is not looked for",
     "                         if st.cost_restores and mark is not None else None)\n",
     "                         if False else None)\n"),

    ("what a restoring CLI starts from is not looked for",
     "                last_saved = (saved_cost(jsonl, sid, 0, size) or 0.0\n",
     "                last_saved = (0.0\n"),

    ("a restoring CLI with no transcript has what came before dropped",
     "            carry_cost(st, final, last_saved if restores else 0.0)\n",
     "            if restores and jsonl is None:\n"
     "                st.cost_reported = None\n"
     "            else:\n"
     "                carry_cost(st, final, last_saved if restores else 0.0)\n"),

    ("a CLI that started another session keeps the one asked for's figure",
     "            if self._cost_settle_due and sid and old_sid and sid != old_sid:\n",
     "            if False:\n"),

    ("an id that changes inside one CLI starts the figure over",
     "            if self._cost_settle_due and sid and old_sid and sid != old_sid:\n",
     "            if sid and old_sid and sid != old_sid:\n"),

    ("a state from scratch ignores what the hub kept",
     "        if st.cost_reported is None and st.cost_mark_size is None:\n"
     "            self._take_kept_cost(sid, cfg_dir)\n",
     ""),

    ("a turn's result is not kept",
     "                    take_cost(state, msg)\n"
     "                    self._keep_cost()\n",
     "                    take_cost(state, msg)\n"),

    ("a result between turns is not kept",
     "            take_cost(state, msg)\n"
     "            self._keep_cost()\n"
     '            subtype = getattr(msg, "subtype", None) or "unknown"',
     "            take_cost(state, msg)\n"
     '            subtype = getattr(msg, "subtype", None) or "unknown"'),

    ("a settle that fails leaves the old report to be carried again",
     '            log.warning("could not settle the session\'s cost", exc_info=True)\n'
     "            self.state.cost_reported = None\n",
     '            log.warning("could not settle the session\'s cost", exc_info=True)\n'),

    ("/clear keeps the wiped session's figure",
     "        forget_cost(state)\n        state.last_usage = {}\n",
     "        state.last_usage = {}\n"),
]

# A session on another account is opened and kept there, with the hub's
# environment left alone.  tests/test_session_account.py; the trim in
# tests/test_reconnect_bg_tasks.py, and /move in
# tests/test_move_stops_original.py.
ACCOUNT_SERVER_MUTATIONS = [
    ("a session on another account is looked for in the hub's",
     "        recent = find_most_recent_session_for_cwd(cwd, config_dir)\n",
     "        recent = find_most_recent_session_for_cwd(cwd)\n"),

    ("a launch on another account looks for its session in the hub's",
     "    target_sid = _session_to_open(resume, cwd or config.cwd, config_dir,\n",
     "    target_sid = _session_to_open(resume, cwd or config.cwd, None,\n"),

    ("a session opened on another account keeps its queue in the hub's",
     "    _attach_queue_persistence(st, cfg.cwd, cfg.config_dir)\n",
     "    _attach_queue_persistence(st, cfg.cwd)\n"),

    ("a queue is looked for in the hub's account",
     "        saved = load_persisted_queue(cwd, st.session_id, config_dir=config_dir)\n",
     "        saved = load_persisted_queue(cwd, st.session_id)\n"),

    ("a queue is kept in the hub's account",
     "        lambda: save_persisted_queue(cwd, list(st.queued_prompts), st.session_id,\n"
     "                                     config_dir)\n",
     "        lambda: save_persisted_queue(cwd, list(st.queued_prompts), st.session_id)\n"),
]

ACCOUNT_MOVE_MUTATIONS = [
    ("/move clears the original's queue in the hub's account, and it runs twice",
     "        await asyncio.to_thread(save_persisted_queue, cwd, [], sid, src_cfg)\n",
     "        await asyncio.to_thread(save_persisted_queue, cwd, [], sid)\n"),

    ("/move files the copy's record of dead tasks where it will not look",
     "            save_persisted_bg_tasks, dest_cwd, carry[\"bg_tasks\"], new_id,\n"
     "            target_cfg)\n",
     "            save_persisted_bg_tasks, dest_cwd, carry[\"bg_tasks\"], new_id)\n"),
]

ACCOUNT_SESSION_MUTATIONS = [
    ("the account given for a session's own files is ignored",
     '    return account_dir(config_dir) / "orchestrator2"\n',
     '    return account_dir() / "orchestrator2"\n'),

    ("the account given for a project directory is ignored",
     "    return claude_projects_dir(config_dir) / _sanitize_cwd(resolved)\n",
     "    return claude_projects_dir() / _sanitize_cwd(resolved)\n"),
]

ACCOUNT_BRIDGE_MUTATIONS = [
    ("a session's record of running tasks is kept in the hub's account",
     '                self.state.session_id, getattr(self.config, "config_dir", None),\n',
     "                self.state.session_id,\n"),

    ("a session's record of running tasks is read from the hub's account",
     "                self.config.cwd, resume_sid,\n"
     '                config_dir=getattr(self.config, "config_dir", None))\n',
     "                self.config.cwd, resume_sid)\n"),
]

ACCOUNT_TRIM_MUTATIONS = [
    ("a session on another account is trimmed in the hub's",
     "            proj = project_dir_for_cwd(config.cwd,\n"
     '                                       getattr(config, "config_dir", None))\n',
     "            proj = project_dir_for_cwd(config.cwd)\n"),

    ("the trim keeps offsets into the transcript it replaced",
     "                state.cost_mark_size = None\n"
     "                state.cost_mark_saved = None\n"
     "                self._take_session_id(new_sid, same_conversation=True)\n",
     "                self._take_session_id(new_sid, same_conversation=True)\n"),
]


# What became of a launch, in the --log-file (tests/test_launch_logging.py).
LAUNCHLOG_SERVER_MUTATIONS = [
    ('a failed launch is not in the log file',
     '    _file_log(logging.ERROR, "launch failed: ',
     '    (lambda *a: None)(logging.ERROR, "launch failed: '),

    ('a launch that failed before reading its flags is not logged',
     '        path = _log_file_in_argv(sys.argv[1:])\n',
     '        path = None\n'),

    ('a flag after --log-file is taken for its path',
     '        return value if value and not value.startswith("-") else None\n',
     '        return value\n'),

    ("the log's directory is not made",
     '            target.parent.mkdir(parents=True, exist_ok=True)\n',
     ''),

    ('the console is told too',
     '    handlers = [h for h in logging.getLogger().handlers\n                if isinstance(h, logging.FileHandler)]\n',
     '    handlers = list(logging.getLogger().handlers)\n'),

    ('a launch that joined the hub is not logged',
     '    _file_log(logging.INFO, "launch: joined the hub on port %d, which %s %s "',
     '    (lambda *a: None)(logging.INFO, "launch: joined the hub on port %d, which %s %s "'),

    ('a headless server that died starting is not logged',
     '            _file_log(logging.ERROR, "launch: the headless server (pid %d) "',
     '            (lambda *a: None)(logging.ERROR, "launch: the headless server (pid %d) "'),
]


# Slow slash commands off the event loop, /history drawn behind the loading
# hold, and /logout's exit status (tests/test_off_loop_commands.py).
OFFLOOP_CMD_MUTATIONS = [
    ("the slow commands run on the event loop again, so one transcript read "
     "stalls every session on the hub",
     '    if handler is None or not getattr(handler, "off_loop", False):\n',
     "    if True:\n"),

    ("every command runs in a worker thread, the ones that write state "
     "included",
     '    if handler is None or not getattr(handler, "off_loop", False):\n',
     "    if handler is None:\n"),

    ("/rename is left on the loop",
     "@_off_loop\ndef _cmd_rename(",
     "def _cmd_rename("),

    ("what a slow command changes is never made",
     "            setattr(state, name, value)\n",
     "            pass\n"),

    ("what was meant for a session that changed meanwhile is made anyway",
     "    if result is not None and sid is not None and state.session_id != sid:\n",
     "    if False:\n"),

    ("a command run before its session started loses what it changes when "
     "the session starts meanwhile",
     "    if result is not None and sid is not None and state.session_id != sid:\n",
     "    if result is not None and state.session_id != sid:\n"),

    ("a misspelt state write adds an attribute and leaves the real one",
     "            if not hasattr(state, name):\n",
     "            if False:\n"),

    ("/rename writes its title from the worker thread",
     '    titled = {"session_title": new_title, "human_title": new_title,\n',
     "    state.session_title = new_title\n"
     '    titled = {"session_title": new_title, "human_title": new_title,\n'),

    ("/login clears the expired-login flag itself, from the worker thread",
     '    what = ""\n    if ok and method == "console":\n',
     '    if ok:\n        state.auth_error = False\n'
     '    what = ""\n    if ok and method == "console":\n'),

    ("a sign-in that launched leaves the expired-login flag set",
     '        state_writes={"auth_error": False} if ok else {},\n',
     "        state_writes={},\n"),

    ("a failed logout says Signed out",
     "    if done.returncode != 0:\n",
     "    if False:\n"),

    ("a failed logout that printed nothing says nothing about why",
     '               or f"`claude auth logout` exited {done.returncode}")',
     '               or "")'),
]

OFFLOOP_SERVER_MUTATIONS = [
    ("the hub runs the slow commands inline again",
     "        result = await run_immediate_command(kind, payload, state, config)\n",
     "        from commands import try_immediate_command\n"
     "        result = try_immediate_command(kind, payload, state, config)\n"),

    ("/history reads before the tab holds its live view, which the "
     "history then wipes",
     '    await send_to(ws, {"type": "session_loading", "on": True})\n'
     "    cap = ",
     "    cap = "),

    ("/history reads the transcript on the event loop",
     "            count, history_msgs, _orphans, todos = await asyncio.to_thread(\n"
     "                functools.partial(render_session_history, jsonl, **cap,\n"
     "                                  agent_reports=state.verbatim_agent_reports))\n",
     "            count, history_msgs, _orphans, todos = render_session_history(\n"
     "                jsonl, **cap, agent_reports=state.verbatim_agent_reports)\n"),

    ("/history N shows the default number of records",
     "    trouble = await _send_session_history(ws, state, jsonl, max_history=limit,\n",
     "    trouble = await _send_session_history(ws, state, jsonl,\n"),

    ("/history is drawn below the view rather than in its place",
     "                                          replace=True)\n",
     "                                          replace=False)\n"),

    ("/history clears the view before its read, so one that fails leaves "
     "nothing",
     "    trouble = await _send_session_history(ws, state, jsonl, max_history=limit,\n",
     '    await send_to(ws, {"type": "clear_screen"})\n'
     "    trouble = await _send_session_history(ws, state, jsonl, max_history=limit,\n"),

    ("an empty history leaves the tab loading, holding everything after it",
     '        await send_to(ws, {"type": "session_loading", "on": False})\n'
     '        return "info", "No history to display."\n',
     '        return "info", "No history to display."\n'),

    ("a projects folder that cannot be listed ends the attach, leaving the "
     "tab loading",
     "    except OSError as exc:\n"
     '        log.warning("[history] could not look for the transcript of %s: %s",\n',
     "    except ZeroDivisionError as exc:\n"
     '        log.warning("[history] could not look for the transcript of %s: %s",\n'),

    ("an attach whose history cannot be read leaves a blank chat and no word",
     '            if trouble is not None and trouble[0] == "error":\n',
     "            if False:\n"),

    ("an /export never waits its turn among the large reads",
     "    async with _transcript_read_slot(jsonl, sid):\n        said = ",
     "    async with contextlib.nullcontext():\n        said = "),

    ("/export reads the transcript on the event loop",
     "        said = await asyncio.to_thread(export_session, jsonl, sid, payload,\n"
     "                                       rt.config.cwd)\n",
     "        said = export_session(jsonl, sid, payload, rt.config.cwd)\n"),

    ("a large read never queues behind the others",
     "            lock = _sb._heavy_lock()\n",
     "            pass\n"),
]

OFFLOOP_SESSION_MUTATIONS = [
    ("two title writes overlap, and one's tail heal can cut off the other's "
     "record",
     "    with _title_write_lock(jsonl):\n        _append_title(",
     "    if True:\n        _append_title("),

    ("every transcript shares one lock, so a long scan of one holds up "
     "renames of all",
     "        return _title_write_locks.setdefault(jsonl, threading.Lock())\n",
     "        return _title_write_locks.setdefault(None, threading.Lock())\n"),
]

OFFLOOP_BRIDGE_MUTATIONS = [
    ("a queued rename is written on the event loop",
     "            await asyncio.to_thread(write_session_title, sid, title,\n"
     '                                    getattr(self.config, "config_dir", None))\n',
     '            write_session_title(sid, title, getattr(self.config, "config_dir", None))\n'),

    ("a rename queued while one was written is dropped",
     "        if state.pending_rename != title:\n"
     "            return True            # a newer one was queued meanwhile\n",
     ""),
]

# Signing an MCP server in (design.md section 6i).  tests/test_mcp_signin.py.
MCP_SIGNIN_MUTATIONS = [
    ("a status the server had already counts as the sign-in",
     "        moved = moved or status != before\n",
     "        moved = True\n"),

    ("a reading without the server ends the watch",
     "        server = await _mcp_server_status(bridge, name)\n"
     "        if server is None:\n"
     "            continue\n",
     "        server = await _mcp_server_status(bridge, name)\n"
     "        if server is None:\n"
     "            return\n"),

    ("a reconnect while the flow starts goes unnoticed",
     "    if rt.bridge is not bridge or bridge.client is not client:\n"
     "        await _say(ws, f\"The session reconnected while the sign-in for '{name}' was \"\n",
     "    if False:\n"
     "        await _say(ws, f\"The session reconnected while the sign-in for '{name}' was \"\n"),

    ("a connected server is signed in again",
     "    if before == \"connected\":\n",
     "    if False:\n"),

    ("the flag, not the address, decides on a browser step",
     "    if not isinstance(url, str) or not url:\n",
     "    if not resp.get(\"requiresUserAction\") or not isinstance(url, str):\n"),

    ("an address the page cannot link is dropped",
     "        data[\"message\"] = f\"{message}\\n\\n{url}\"\n",
     "        pass\n"),

    ("a pasted address leaves the server on needs-auth",
     "    try:\n"
     "        await bridge.reconnect_mcp_server(name)\n"
     "    except Exception as exc:  # noqa: BLE001 -- the CLI's wording is the explanation\n"
     "        await rt.broadcast(_mcp_signin_notice(",
     "    try:\n"
     "        pass\n"
     "    except Exception as exc:  # noqa: BLE001 -- the CLI's wording is the explanation\n"
     "        await rt.broadcast(_mcp_signin_notice("),

    ("a callback's watcher reports the sign-in a second time",
     "    if watcher is not None:\n"
     "        watcher.cancel()\n",
     ""),

    ("/mcp auth holds up the tab's next messages",
     "            _run_mcp_signin_step(_start_mcp_signin(ws, rt, bridge, name))\n",
     "            await _start_mcp_signin(ws, rt, bridge, name)\n"),
]


BGAGENT_MUTATIONS = [
    ("a background agent's messages are taken for a turn of the session -- "
     "the reported bug: 'working' for as long as it works, a prompt held, and "
     "after Ctrl+C a ghost turn nothing ends",
     "        if self._from_background_agent(msg):\n"
     "            self._take_background_agent_message(msg)\n"
     "            await self._show_background_agent_text(msg)\n            return\n",
     ""),

    ("an agent's last words, which come as user messages after the CLI's "
     "'idle', still open a ghost turn",
     "        if not isinstance(msg, (AssistantMessage, UserMessage)):\n"
     "            return False\n        parent = getattr(msg, \"parent_tool_use_id\", None)\n",
     "        if not isinstance(msg, AssistantMessage):\n"
     "            return False\n        parent = getattr(msg, \"parent_tool_use_id\", None)\n"),

    ("a foreground agent is judged by what its turn has read, so its first "
     "message, routed before the turn has seen its parent, is dropped",
     "        return parent is not None and parent not in self._tool_uses_running\n",
     "        return parent is not None and parent not in self.state.active_tools\n"),

    ("every agent's messages are dropped, a foreground agent's too",
     "        return parent is not None and parent not in self._tool_uses_running\n",
     "        return parent is not None\n"),

    ("nothing keeps which tool uses run, nor whether a turn of the CLI's is "
     "open",
     "        self._track_stream(msg)\n        if self._after_result is not None:",
     "        if self._after_result is not None:"),

    ("a tool result does not end its tool use, so a foreground agent's last "
     "words after its result still count as its turn's",
     "                        self._tool_uses_running.discard(block.tool_use_id)\n",
     "                        pass\n"),

    ("a result does not end its turn's tool uses, so an interrupted foreground "
     "agent's last words open a ghost turn",
     "            self._tool_uses_running.clear()\n            self._set_cli_turn_open(False)\n",
     "            self._set_cli_turn_open(False)\n"),

    ("an init opens no turn of the CLI's: one whose init came into a turn of "
     "ours that was over holds nothing, and a prompt goes into it",
     "        elif isinstance(msg, SystemMessage) and msg.subtype == \"init\":\n"
     "            self._set_cli_turn_open(True)\n",
     ""),

    ("a result does not close the CLI's turn, and what waits holds for good",
     "            self._tool_uses_running.clear()\n            self._set_cli_turn_open(False)\n",
     "            self._tool_uses_running.clear()\n"),

    ("the hold sites do not ask whether a turn of the CLI's is open",
     "        return self._cli_state == \"running\" or self._cli_turn_open\n",
     "        return self._cli_state == \"running\"\n"),

    ("an open turn of the CLI's is not part of the quiet a turn of ours waits for",
     "        self._cli_turn_open = is_open\n        self._sync_cli_quiet()\n",
     "        self._cli_turn_open = is_open\n"),

    ("an open turn of the CLI's is not watched, and one given up on holds "
     "for good",
     "        if is_open:\n            self._watch_cli_working()\n",
     ""),

    ("the watch runs only while the CLI says 'running', so a turn of its "
     "left open under an inferred idle holds for good",
     "        while self._cli_working() and not self.stop_event.is_set():\n",
     "        while self._cli_state == \"running\" and not self.stop_event.is_set():\n"),

    ("a turn of the CLI's taken for over is not forgotten, and still holds",
     "                        self._set_cli_turn_open(False)\n"
     "                    elif waiters:\n",
     "                        pass\n"
     "                    elif waiters:\n"),

    ("waking what waited, at the end of the watch, is left out",
     "                        self._set_cli_state(\"idle\", inferred=True)\n"
     "                    await self._on_cli_idle()\n",
     "                        self._set_cli_state(\"idle\", inferred=True)\n"),

    ("forgetting the CLI's state leaves a turn of its open",
     "        self._set_cli_state(None)\n        self._set_cli_turn_open(False)\n",
     "        self._set_cli_state(None)\n"),

    ("the CLI's own 'idle' leaves a turn of its open",
     "        if value == \"idle\":\n            # Nothing left to run: no turn of its is open either.\n"
     "            self._set_cli_turn_open(False)\n",
     ""),

    ("the end of a turn of the CLI's that showed nothing does not wake what "
     "it held",
     "                self._turn_ended_at = time.monotonic()\n"
     "                self._poke_after_ghost_turn()\n",
     "                self._turn_ended_at = time.monotonic()\n"),

    ("the end of a turn of the CLI's that showed nothing starts no settle, "
     "and a prompt goes into the CLI's next turn",
     "                self._turn_ended_at = time.monotonic()\n"
     "                self._poke_after_ghost_turn()\n",
     "                self._poke_after_ghost_turn()\n"),

    ("the log names a background agent at every message it sends",
     "        if parent in self._bg_agent_parents_logged:\n            return\n",
     ""),

    ("a CLI waiting for its background tasks is taken for idle only after "
     "30 s, so a prompt sent as the agent starts waits that long",
     "                limit = (CLI_RUNNING_UNSEEN_S if self._cli_turn_open or not waiters\n",
     "                limit = (CLI_RUNNING_UNSEEN_S if True\n"),

    ("a CLI saying 'running' with no task that keeps it waiting is taken for "
     "idle as soon, on a path nobody measured",
     "                limit = (CLI_RUNNING_UNSEEN_S if self._cli_turn_open or not waiters\n",
     "                limit = (CLI_RUNNING_UNSEEN_S if self._cli_turn_open\n"),

    ("a turn of the CLI's open, not yet shown, is taken for over as soon as "
     "a 'running' with none",
     "                limit = (CLI_RUNNING_UNSEEN_S if self._cli_turn_open or not waiters\n",
     "                limit = (CLI_RUNNING_UNSEEN_S if not waiters\n"),

    ("a background shell, or a forgotten row, counts as a task the CLI "
     "waits for",
     "                              if t.get(\"task_type\") != \"local_bash\")\n",
     "                              )\n"),

    ("only an agent counts as keeping the CLI waiting",
     "                              if t.get(\"task_type\") != \"local_bash\")\n",
     "                              if t.get(\"task_type\") == \"local_agent\")\n"),

    ("an idle the hub inferred is not marked so, and the CLI's next init -- "
     "a turn of its own -- is missed",
     "                        self._set_cli_state(\"idle\", inferred=True)\n",
     "                        self._set_cli_state(\"idle\")\n"),

    ("an init after an inferred idle begins nothing: a prompt goes into the "
     "turn the CLI starts for the agent's end",
     "                    and (self._cli_state == \"running\" or self._cli_idle_inferred)):\n"
     "                await self._begin_ghost_turn_if_needed(\n",
     "                    and self._cli_state == \"running\"):\n"
     "                await self._begin_ghost_turn_if_needed(\n"),

    ("the CLI's own word does not end the inference",
     "        if value != \"requires_action\":\n            self._cli_idle_inferred = inferred\n",
     "        if value != \"requires_action\":\n"
     "            self._cli_idle_inferred = inferred or self._cli_idle_inferred\n"),

    ("a permission prompt ends the inference, though the CLI is still in its "
     "run loop",
     "        if value != \"requires_action\":\n            self._cli_idle_inferred = inferred\n",
     "        if True:\n            self._cli_idle_inferred = inferred\n"),

    ("the log does not have the CLI's words",
     "        if value != was or was_inferred:\n",
     "        if False:\n"),

    ("a message after the CLI's own 'idle' opens a turn nothing will end",
     "                and self._after_cli_idle(msg)):\n            return\n",
     "                and False):\n            return\n"),

    ("a message of a turn of ours is judged as one between turns, and its "
     "output dropped after a late word",
     "        if (not ours\n"
     "                and isinstance(msg, (AssistantMessage, UserMessage))\n",
     "        if (True\n"
     "                and isinstance(msg, (AssistantMessage, UserMessage))\n"),

    ("an inferred idle is taken for the CLI's own, and a turn whose init was "
     "missed is not shown",
     "        if (self._cli_state != \"idle\" or self._cli_idle_inferred\n",
     "        if (self._cli_state != \"idle\"\n"),

    ("Ctrl+C on a ghost turn nothing will end does nothing, however often "
     "it is pressed -- the seven presses",
     "                self._ghost_interrupted = True\n"
     "                self._watch_interrupted_ghost_turn()\n",
     "                self._ghost_interrupted = True\n"),

    ("an interrupted ghost turn is closed at once, before the CLI can answer",
     "            if left > 0:\n",
     "            if False:\n"),

    ("an interrupted turn the CLI still has open is closed after the short "
     "wait, and its late result goes into the next turn",
     "            limit = CLI_RUNNING_UNSEEN_S if self._cli_turn_open else INTERRUPT_QUIET_S\n",
     "            limit = INTERRUPT_QUIET_S\n"),

    ("an interrupted turn the CLI has open is held for good when its result "
     "never comes",
     "            limit = CLI_RUNNING_UNSEEN_S if self._cli_turn_open else INTERRUPT_QUIET_S\n",
     "            limit = 1e9 if self._cli_turn_open else INTERRUPT_QUIET_S\n"),

    ("a turn the watch closed leaves the CLI's turn open, which holds still",
     "            self._set_cli_turn_open(False)\n            self._ghost_interrupted = False\n",
     "            self._ghost_interrupted = False\n"),

    ("a ghost turn's messages are not noted, so one still answering is cut off",
     "        if (isinstance(msg, (AssistantMessage, UserMessage, ResultMessage))\n"
     "                or (isinstance(msg, SystemMessage)\n"
     "                    and msg.subtype in _TURN_SYSTEM_SUBTYPES)):\n"
     "            self._ghost_quiet_since = time.monotonic()\n",
     ""),

    ("an agent's progress keeps a dead turn alive",
     "        if (isinstance(msg, (AssistantMessage, UserMessage, ResultMessage))\n"
     "                or (isinstance(msg, SystemMessage)\n"
     "                    and msg.subtype in _TURN_SYSTEM_SUBTYPES)):\n",
     "        if True:\n"),

    ("a turn's own system messages do not show it alive",
     "                    and msg.subtype in _TURN_SYSTEM_SUBTYPES)):\n",
     "                    and False)):\n"),

    ("a second Ctrl+C does not restart the quiet",
     "        self._ghost_quiet_since = time.monotonic()\n"
     "        t = self._ghost_quiet_watch\n",
     "        t = self._ghost_quiet_watch\n"
     "        if t is None or t.done():\n"
     "            self._ghost_quiet_since = time.monotonic()\n"),

    ("the watch closes whatever ghost turn is open, the CLI's next one too",
     "            if (self.stop_event.is_set() or not self._ghost_interrupted\n",
     "            if (self.stop_event.is_set()\n"),

    ("the watch ends with the turn it closed, and one interrupted meanwhile "
     "is left open",
     "                # What waited for the turn's end goes, whatever the tabs heard.\n"
     "                self._poke_after_ghost_turn()\n",
     "                # What waited for the turn's end goes, whatever the tabs heard.\n"
     "                self._poke_after_ghost_turn()\n            return\n"),

    ("the closed turn is not marked interrupted",
     "                    \"subtype\": \"interrupted\",\n"
     "                    \"duration\": fmt_duration(elapsed),\n",
     "                    \"subtype\": \"success\",\n"
     "                    \"duration\": fmt_duration(elapsed),\n"),

    ("the prompt waiting behind the closed turn is never sent",
     "                # What waited for the turn's end goes, whatever the tabs heard.\n"
     "                self._poke_after_ghost_turn()\n",
     "                # What waited for the turn's end goes, whatever the tabs heard.\n"
     "                pass\n"),

    ("an interrupt leaves no trace in the log",
     "        log.info(\"interrupt: %s (the CLI says %s; %d prompt(s) queued)\",\n",
     "        log.debug(\"interrupt: %s (the CLI says %s; %d prompt(s) queued)\",\n"),

    ("what a background agent is doing is not kept, and it is shown nowhere",
     "                if activity:\n                    entry[\"activity\"] = activity\n",
     ""),

    ("a task with no process identified cannot be stopped -- a background "
     "agent never can",
     "        if not pid:\n            return await self._stop_bg_task(task_id, entry)\n",
     "        if not pid:\n            return False\n"),

    ("a CLI that would not stop the task is reported as having stopped it",
     "            entry[\"kill_note\"] = \"the CLI could not stop it\"\n"
     "            await self._broadcast_panels()\n            return False\n",
     "            entry[\"kill_note\"] = \"the CLI could not stop it\"\n"
     "            await self._broadcast_panels()\n            return True\n"),

    ("a stop that does not land is never said, and the row's stop button never "
     "comes back",
     "        entry[\"kill_note\"] = \"the CLI has not stopped it\"\n",
     ""),

    ("a task the CLI reports killed stays running",
     "TASK_END_STATUSES = frozenset({\"completed\", \"failed\", \"stopped\", \"killed\",\n",
     "TASK_END_STATUSES = frozenset({\"completed\", \"failed\", \"stopped\",\n"),

    ("a killed task's output is lost with the notification that is dropped "
     "as a duplicate",
     "        paths = [p for p in (output_file, (entry or {}).get(\"output_path\")) if p]\n",
     "        paths = [p for p in (output_file,) if p]\n"),

    ("a job a background agent starts has no command: its process is never "
     "found, and a hung one holds the session's gates for good",
     "        return self._bg_agent_tool_uses.get(tuid)\n",
     "        return None\n"),

    ("a job a background agent starts has no output file stated",
     "                        note_stated_output(state, block.tool_use_id, result)\n",
     ""),

    ("a background agent's tool uses are kept without bound",
     "            while len(self._bg_agent_tool_uses) > BG_AGENT_TOOL_USES_KEPT:\n",
     "            while False:\n"),

    ("every tool use of an agent is kept, a Write's whole file with it, and "
     "pushes out the one that started a job",
     "                if isinstance(inp, dict) and isinstance(inp.get(\"command\"), str):\n",
     "                if isinstance(inp, dict):\n"),

    ("a job is not marked as an agent's when it starts, so its end rings "
     "bg-done once its tool use is forgotten",
     "            if entry and tool_use_id in self._bg_agent_tool_uses:\n"
     "                entry[\"agent_job\"] = True\n",
     ""),

    ("the command kept on the row is not used, and is lost with its tool use",
     "        cmd = (entry.get(\"command\") or self._bg_task_command(entry)) if entry else None\n",
     "        cmd = self._bg_task_command(entry) if entry else None\n"),

    ("a stopped task rings bg-done, for nothing dealt with",
     "        dealt = status in (\"completed\", \"failed\") and not entry.get(\"agent_job\")\n",
     "        dealt = not entry.get(\"agent_job\")\n"),

    ("the end of a background agent's own job rings bg-done while the agent "
     "works on",
     "        dealt = status in (\"completed\", \"failed\") and not entry.get(\"agent_job\")\n",
     "        dealt = status in (\"completed\", \"failed\")\n"),

    ("the turn the CLI runs about a stopped task rings bg-done",
     "                        and self._dealt_task_ends):\n",
     "                        ):\n"),

    ("what was dealt with before the CLI was idle is counted again",
     "        self._turn_for_task = False\n        self._dealt_task_ends = 0\n",
     "        self._turn_for_task = False\n"),

    ("a foreground agent's words join the session's reply, and are read for "
     "its errors",
     "                            if from_agent:\n",
     "                            if False:\n"),

    ("a foreground agent's blank words are drawn, cutting the session's reply",
     "                                if text.strip():\n"
     "                                    await self.broadcast({\n",
     "                                if True:\n"
     "                                    await self.broadcast({\n"),

    ("a foreground agent's plan replaces the session's",
     "                                and not from_agent\n",
     ""),

    ("a foreground agent's plan replaces the session's in a turn of the CLI's",
     "                        and msg.parent_tool_use_id is None\n",
     ""),

    ("what comes after our result goes into a queue the turn no longer reads "
     "-- a task's end there is lost, and its row says running for good",
     "            if isinstance(msg, ResultMessage):\n                self._after_result = []\n",
     ""),

    ("a message after our result is taken for our turn's, and one after the "
     "CLI's 'idle' opens a turn nothing ends",
     "        ours = self.turn_active.is_set() and self._after_result is None\n",
     "        ours = self.turn_active.is_set()\n"),

    ("what came after a turn's result is not handed on when the turn ends",
     "            try:\n                await self._flush_after_result()\n"
     "            except BaseException as bx:\n",
     "            try:\n                pass\n"
     "            except BaseException as bx:\n"),

    ("what waits is not handed on before the next turn claims the stream, "
     "and goes after it has begun",
     "            # which the asking below then sees.\n"
     "            await self._flush_after_result()\n",
     "            # which the asking below then sees.\n"),

    ("a message that finds what waits does not hand it on, and overtakes it",
     "            # It has: what waits goes first.\n"
     "            await self._flush_after_result()\n",
     "            # It has: what waits goes first.\n"),

    ("a CLI command leaves what came after its result waiting",
     "        await self._flush_after_result()\n        if dispatcher_died:\n"
     "            # The dispatcher saw ``turn_active`` set",
     "        if dispatcher_died:\n"
     "            # The dispatcher saw ``turn_active`` set"),
]

BGAGENT_STATE_MUTATIONS = [
    ("a background task's activity never reaches the panel",
     "            \"activity\": info.get(\"activity\"),\n",
     "            \"activity\": None,\n"),
]

BGPANEL_MUTATIONS = [
    ("a finished row's time is the hub's raw seconds",
     "    return typeof t.duration === 'number' && t.duration >= 1\n"
     "      ? Util.formatDuration(t.duration) : '';\n",
     "    return t.duration || '';\n"),

    ("a tool done in under a second reads 0:00:00",
     "    return typeof t.duration === 'number' && t.duration >= 1\n",
     "    return typeof t.duration === 'number'\n"),

    ("a field that is not text throws, and the panels after it go undrawn",
     "    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')\n",
     "    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;')\n"),

    ("what a task is doing is not written into its line",
     "      _setText(el, text);\n",
     "      _setText(el, '');\n"),

    ("what a task is doing is written only when the panel is rebuilt",
     "    if (sig === _lastBgSig) {\n      _patchBgActivity(tasks);\n      return;\n    }\n",
     "    if (sig === _lastBgSig) return;\n"),

    ("every step of an agent rebuilds the panel, losing a selection in an "
     "open command",
     "      + `:${t.stall_note || ''}:${t.kill_note || ''}:${t.stop_with || ''}`\n",
     "      + `:${t.stall_note || ''}:${t.kill_note || ''}:${t.stop_with || ''}`\n"
     "      + `:${t.activity || ''}`\n"),

    ("a task that has said nothing yet has no line to be filled",
     "      if (isRunning) {\n"
     "        html += `<div class=\"panel-item-activity\" data-bg-activity=\"${_esc(tid)}\"></div>`;\n"
     "      }\n",
     "      if (isRunning && t.activity) {\n"
     "        html += `<div class=\"panel-item-activity\" data-bg-activity=\"${_esc(tid)}\"></div>`;\n"
     "      }\n"),

    ("what a task is doing shares the row with its name, and squeezes it out",
     "        <span class=\"item-name\">${_esc(name)}</span>\n",
     "        <span class=\"item-name\">${_esc(name)}</span>\n"
     "        <div class=\"panel-item-activity\" data-bg-activity=\"${_esc(tid)}\"></div>\n"),

    ("only a task with an identified process can be stopped -- never a "
     "background agent",
     "      const killHtml = (isRunning\n"
     "                        && (t.kill_note !== 'stopping' || t.stop_with === 'process'))\n",
     "      const killHtml = (isRunning && t.stop_with === 'process')\n"),

    ("a task being stopped is offered a second stop",
     "      const killHtml = (isRunning\n"
     "                        && (t.kill_note !== 'stopping' || t.stop_with === 'process'))\n",
     "      const killHtml = isRunning\n"),

    ("a process found while the CLI's stop is pending cannot be killed",
     "                        && (t.kill_note !== 'stopping' || t.stop_with === 'process'))\n",
     "                        && t.kill_note !== 'stopping')\n"),

    ("a task is stopped without asking",
     "                            + 'Whatever it has not reported yet is lost.')) return;\n",
     "                            + 'Whatever it has not reported yet is lost.')) {}\n"),

    ("the button does not say how it stops the task",
     "      const killTitle = t.stop_with === 'process'\n",
     "      const killTitle = true\n"),

    ("a task whose process is found later keeps the button it had",
     "      + `:${t.stall_note || ''}:${t.kill_note || ''}:${t.stop_with || ''}`\n",
     "      + `:${t.stall_note || ''}:${t.kill_note || ''}`\n"),

    ("every ended task is drawn as completed",
     "      const cls = ICONS[t.status] ? t.status : 'complete';\n",
     "      const cls = t.status === 'running' ? 'running' : 'complete';\n"),

    ("a stopped task is drawn as completed",
     "                    : STOPPED.includes(t.status) ? 'stopped' : 'complete'\n",
     "                    : 'complete'\n"),

    ("a failed task is drawn as completed",
     "        ...t, status: t.is_error || t.status === 'failed' ? 'error'\n",
     "        ...t, status: t.is_error ? 'error'\n"),
]

BGCHAT_MUTATIONS = [
    ("an output cut short does not say so, nor where the rest is",
     "          _section(el, body, 'Output', task.note, task.output, true, task.outputAt);\n",
     "          _section(el, body, 'Output', '', task.output, true, task.outputAt);\n"),

    ("a task the CLI reports killed is drawn as completed",
     "    const isStopped = msg.status === 'stopped' || msg.status === 'killed'\n",
     "    const isStopped = msg.status === 'stopped'\n"),

    ("a stopped task is labelled completed",
     "                : isStopped ? 'Background task stopped' : 'Background task completed';\n",
     "                : 'Background task completed';\n"),

    ("a stopped task gets a completed task's tick",
     "    const icon = isErr ? '\\u2717' : isStopped ? '\\u25fc' : '\\u2713';\n",
     "    const icon = isErr ? '\\u2717' : '\\u2713';\n"),
]


BGOUTPUT_MUTATIONS = [
    ("a transcript of a task of no known type is shown as output, its end "
     "cut off JSON, and not its reply",
     "                transcript = _is_transcript(f.read(4096))\n",
     "                transcript = False\n"),

    ("a shell task's output is read and sent whole, however large",
     "            want = AGENT_REPLY_SCAN_BYTES if transcript else TASK_OUTPUT_SHOWN_BYTES\n",
     "            want = size\n"),

    ("a cut output does not say that it is cut, or where the rest is",
     "    if left_out <= 0:\n        return text, None\n",
     "    if True:\n        return text, None\n"),

    ("a cut output starts mid-line",
     "        tail, left_out = tail[cut:], left_out + cut\n",
     "        pass\n"),

    ("progress output, redrawn with a lone CR, is cut mid-line",
     "    breaks = [i for i in (tail.find(b\"\\n\"), tail.find(b\"\\r\")) if i >= 0]\n",
     "    breaks = [i for i in (tail.find(b\"\\n\"),) if i >= 0]\n"),

    ("an output cut with no line break starts mid-character",
     "    while cut < min(3, len(tail)) and 0x80 <= tail[cut] < 0xC0:\n",
     "    while False:\n"),

    ("an output's line ends are not read as text mode reads them",
     "    text = text.replace(\"\\r\\n\", \"\\n\").replace(\"\\r\", \"\\n\")\n",
     ""),

    ("the agent's earlier messages are joined to its reply",
     "        if found and msg.get(\"id\") != msg_id:\n",
     "        if False:\n"),

    ("a record of the CLI's among the reply's cuts the reply short",
     "            if found and b'\"type\":\"user\"' in raw:\n",
     "            if found:\n"),

    ("an agent stopped after a tool call shows no reply",
     "                continue        # a tool call after its last words\n",
     "                return None\n"),

    ("an agent's reply is sent whole, however long",
     "        if reply is None or len(reply) <= TASK_OUTPUT_SHOWN_BYTES:\n",
     "        if True:\n"),
]


BGOUTPUT_BRIDGE_MUTATIONS = [
    ("a finished task's output file is read on the event loop",
     "                output, output_note = await asyncio.to_thread(\n"
     "                    read_task_output, path, transcript=agent)\n",
     "                output, output_note = read_task_output(path, transcript=agent)\n"),

    ("a shell task's output that looks like a transcript is taken for one",
     "        agent = \"agent\" in (entry.get(\"task_type\") or \"\") if entry else None\n",
     "        agent = None\n"),

    ("an output file that cannot be read loses the completion, booked already",
     "            except Exception:\n"
     "                log.warning(\"bg task %s: could not read its output file %s\",\n",
     "            except OSError:\n"
     "                log.warning(\"bg task %s: could not read its output file %s\",\n"),

    ("a named output file that is gone leaves the row without output, though "
     "the file the task's start stated is there",
     "            if output is not None:\n                break\n",
     "            break\n"),

    ("a task never seen to start is drawn twice, its file read twice",
     "        if entry is None and (known or task_id in self._unknown_tasks_ended):\n",
     "        if entry is None and known:\n"),
]


LOOPWATCH_MUTATIONS = [
    ("a stall is reported without where the loop is",
     "        return \"\".join(traceback.format_stack(frame)[-STACK_FRAMES:]).rstrip()\n",
     "        return \"\"\n"),

    ("the end of a stall is never said, nor how long it was",
     "            if self._reported:\n",
     "            if False:\n"),

    ("a stall is never said while it lasts, so never with its stack",
     "        if silent >= self.stall and not self._reported:\n",
     "        if False:\n"),

    ("one stall is reported again at every look",
     "        if silent >= self.stall and not self._reported:\n",
     "        if silent >= self.stall:\n"),

    ("the heartbeat beats once, and a loop that answers is reported stuck",
     "            self._handle = self.loop.call_later(self.beat, self._beat)\n",
     "            pass\n"),

    ("a beat does not end the silence the thread counts",
     "            self._since = max(self._since, ended)\n",
     "            pass\n"),

    ("a stall the thread did not catch is never said",
     "            elif ended - began >= self.stall:\n",
     "            elif False:\n"),

    ("a loop between runs is reported stuck",
     "        if not running:\n",
     "        if False:\n"),

    ("the time is read after the beats: a beat taken meanwhile, short of a "
     "stall, leaves the silence counted from before it",
     "        now = self._clock()\n        self._take_beats()\n",
     "        self._take_beats()\n        now = self._clock()\n"),

    ("the loop is looked at after the beats: one stopped meanwhile drops the "
     "end of a stall stop() said",
     "        running = self.loop.is_running()\n"
     "        now = self._clock()\n"
     "        self._take_beats()\n",
     "        now = self._clock()\n"
     "        self._take_beats()\n"
     "        running = self.loop.is_running()\n"),

    ("a loop run again after a stop is reported stuck for the time it was "
     "stopped",
     "            self._since = now\n            self._reported = False\n",
     "            pass\n"),

    ("the beat that ends a stop counts the time stopped as a stall",
     "            began = max(began, self._since)\n",
     "            pass\n"),

    ("the thread outlives its loop",
     "            return not self.loop.is_closed()\n",
     "            return True\n"),

    ("a stall that ends as the watch stops is never said: stop() is no beat",
     "                self._beat(again=False)\n",
     "                pass\n"),

    ("a stopped thread leaves without saying what the last beats told it",
     "                return\n        self._take_beats()\n",
     "                return\n"),

    ("stop() on a stopped loop is a beat, its time stopped a stall",
     "            if self.loop.is_running():\n",
     "            if True:\n"),

    ("stop() from another thread is a beat, as if the stuck loop answered",
     "        if threading.get_ident() == self._loop_thread:\n",
     "        if True:\n"),

    ("stop() leaves the beat's timer to run on a stopped watch",
     "            if self._handle is not None:\n                self._handle.cancel()\n",
     "            pass\n"),

    ("stop()'s beat sets another going, which nothing cancels",
     "                self._beat(again=False)\n",
     "                self._beat()\n"),

    ("stop() from another thread cancels the loop's timer there, which "
     "asyncio allows only on the loop's thread",
     "        if threading.get_ident() == self._loop_thread:\n"
     "            if self._handle is not None:\n",
     "        if self._handle is not None:\n"
     "            self._handle.cancel()\n"
     "        if threading.get_ident() == self._loop_thread:\n"
     "            if self._handle is not None:\n"),

    ("the heartbeat outlives a stop from another thread",
     "        if again and not self._stop.is_set():\n",
     "        if again:\n"),
]


BIGMSG_MUTATIONS = [
    ("a message large enough to stall the loop goes unsaid",
     "            if len(self._text) > LARGE_MESSAGE_BYTES:\n",
     "            if False:\n"),

    ("every message is said to be large",
     "            if len(self._text) > LARGE_MESSAGE_BYTES:\n",
     "            if True:\n"),
]


# A message sent to several tabs is encoded once, and every tab -- a tab that
# resumes from the replay too -- is sent that text.  tests/test_broadcast_encoding.py.
ENCODE_CHANNEL_MUTATIONS = [
    ("every use of the message encodes it again: once per tab",
     "        if self._text is None:\n            self._text = json.dumps(self.msg, default=str)",
     "        if True:\n            self._text = json.dumps(self.msg, default=str)"),

    ("a channel wraps a message it is handed anew, losing its text",
     "    return msg if isinstance(msg, Outgoing) else Outgoing(msg)",
     "    return Outgoing(msg.msg if isinstance(msg, Outgoing) else msg)"),
]

ENCODE_RUNTIME_MUTATIONS = [
    ("the replay measures a message with an encoding of its own",
     "        self._replay_bytes += len(out.text)\n",
     "        self._replay_bytes += len(ws_channel.Outgoing(out.msg).text)\n"),

    ("each tab is handed the bare message, and encodes it itself",
     "            if ws_channel.send(ws, out):\n                continue\n"
     "            # No channel (socket not registered yet)",
     "            if ws_channel.send(ws, out.msg):\n                continue\n"
     "            # No channel (socket not registered yet)"),

    ("a resumed tab is sent what it missed encoded again",
     "        return [out for s, out in self._replay if s > seq]",
     "        return [out.msg for s, out in self._replay if s > seq]"),
]

ENCODE_SERVER_MUTATIONS = [
    ("each lobby tab encodes the session list itself",
     "    for ws in list(targets):\n        if ws_channel.send(ws, out):",
     "    for ws in list(targets):\n        if ws_channel.send(ws, out.msg):"),

    ("each tab encodes a hub-wide message itself",
     "    for ws in clients:\n        if not ws_channel.send(ws, out):",
     "    for ws in clients:\n        if not ws_channel.send(ws, out.msg):"),

    ("the ticker's change check is an encoding of its own",
     "    sig = out.text\n",
     "    sig = json.dumps(out.msg, default=str, sort_keys=True)\n"),

    ("the ticker hands its tabs the bare snapshot, to encode again",
     "        await rt.broadcast(out)\n        sent = True",
     "        await rt.broadcast(out.msg)\n        sent = True"),
]


# A copy's transcript keeps the accounts it was written in, and a usage limit
# reported in another is set aside when it opens; a session shows the limit
# its account holds, as the hub saw its sessions stopped by it, until its own
# word is newer -- shown only, never acted on.
# tests/test_move_account_limit.py, and tests/test_move_stops_original.py for
# what _do_move records.  Not mutated: copy_session_tui's two calls of
# note_copy, in flows no test drives (they need textual's pilot); the record
# step's is_rate_limited, whose reset check the expiry repeats; and where a
# /login forgets the old login's limits (after the siblings' resets), an
# ordering a string swap cannot move, pinned by a test instead.
MOVELIMIT_MODULE_MUTATIONS = [
    ("a limit reported in another account is taken for this account's",
     "            if another_accounts(at):\n                continue\n"
     "            q = _quota_of(rec) or {}",
     "            q = _quota_of(rec) or {}"),

    ("a /compact into another account's limit is taken for this one's",
     "            if text is not None and not another_accounts(at):",
     "            if text is not None:"),
]

MOVELIMIT_SESSION_MUTATIONS = [
    ("a copy within the account loses where its transcript was written",
     "    stints = account_stints(src_id, src_account)\n",
     "    stints = []\n"),

    ("a copy into another account does not record the one it left",
     "    if not same_account(src_account, dest_account):\n        stints.append(",
     "    if False:\n        stints.append("),

    ("it left the old account before anything was written there",
     "                       \"until\": time.time() if at is None else at})",
     "                       \"until\": 0.0 if at is None else at})"),

    ("a copy over a moved session keeps that session's record",
     "            remove(_session_record_file(\"arrived\", new_id, dest_account))\n",
     "            pass\n"),

    ("a record that cannot be removed breaks the copy",
     "        except OSError:\n            log.warning(\"could not remove the account record left for %s\",",
     "        except ValueError:\n            log.warning(\"could not remove the account record left for %s\","),

    ("a session never in another account is said to have been",
     "    if all(same_account(s[\"account\"], config_dir) for s in stints):\n"
     "        return None\n",
     ""),

    ("a report of no known time is taken for this account's",
     "            return True                 # no telling: not taken for this one's",
     "            return False                # no telling: not taken for this one's"),

    ("what it wrote in this account before a round trip is taken for another's",
     "                return not same_account(s[\"account\"], config_dir)",
     "                return True"),

    ("what it wrote here since its last move is taken for another account's",
     "        return False                    # since its last move: this account",
     "        return True                     # since its last move: this account"),
]

MOVELIMIT_BRIDGE_MUTATIONS = [
    ("the copy's open takes another account's limit for its own",
     "            stop = limit_resume.limit_stop_in(jsonl, tail=tail, elsewhere=elsewhere)",
     "            stop = limit_resume.limit_stop_in(jsonl, tail=tail)"),

    ("setting another account's limit aside is not logged",
     "            if elsewhere is not None and stop is None:\n",
     "            if False:\n"),

    ("the model answering is not the session's own word",
     "        st.rate_limit_seen_at = time.time()\n"
     "        st.rate_limit_seen_model = getattr(msg, \"model\", None)\n",
     "        st.rate_limit_seen_model = getattr(msg, \"model\", None)\n"),

    ("the model that answered is not recorded",
     "        st.rate_limit_seen_model = getattr(msg, \"model\", None)\n",
     ""),

    ("a session that never spoke has no word of its own after an answer",
     "            st.rate_limit_status = \"allowed\"\n            return hidden\n",
     "            return hidden\n"),

    ("the bar keeps the account's limit up after an answer",
     "            return hidden\n",
     "            return False\n"),

    ("an answer that hides nothing refreshes the bar",
     "        hidden = shown and shown_account_limit(st) is None\n",
     "        hidden = True\n"),
]

MOVELIMIT_SERVER_MUTATIONS = [
    ("a copy is not told which accounts its transcript was written in",
     "    await asyncio.to_thread(note_copy, new_id, sid, src_cfg, target_cfg)",
     "    pass"),

    ("a new session is not shown its account's limit",
     "    try:\n        _refresh_account_limits()\n    except Exception:\n"
     "        log.exception(\"account limits refresh error\")\n    await br.start()",
     "    await br.start()"),

    ("a failed look stops a session opening",
     "    try:\n        _refresh_account_limits()\n    except Exception:\n"
     "        log.exception(\"account limits refresh error\")\n    await br.start()",
     "    _refresh_account_limits()\n    await br.start()"),

    ("the ticker never brings it up to date",
     "        try:\n            _refresh_account_limits()\n        except Exception:\n",
     "        try:\n            pass\n        except Exception:\n"),

    ("every account's limits are one account's",
     "            rt.account_key = account_key(getattr(cfg, \"config_dir\", None))",
     "            rt.account_key = \"\""),

    ("a runtime's account is worked out on every tick",
     "        if rt.account_key is None:              # a runtime's account is fixed",
     "        if True:              # a runtime's account is fixed"),

    ("a session billed to an API key is shown, and gives, the plan's limit",
     "        if billed_to_api_key(st):\n            st.account_limit = None\n            continue\n",
     ""),

    ("a report is dated by its rejection's start, not its latest word",
     "        at = max(st.rate_limit_hit_at or 0, st.rate_limit_seen_at or 0) or now",
     "        at = st.rate_limit_hit_at or now"),

    ("a report of no known time is dated at the epoch",
     "        at = max(st.rate_limit_hit_at or 0, st.rate_limit_seen_at or 0) or now",
     "        at = max(st.rate_limit_hit_at or 0, st.rate_limit_seen_at or 0) or 0"),

    ("a stale holder brings back a limit shown to be over",
     "        if at <= _account_limits_over.get(key, {}).get(kind, 0):\n            continue\n",
     ""),

    ("of two limits of one window, the one that ends first is kept",
     "        if held is None or (st.rate_limit_resets_at, at) >= (held[\"resets_at\"], held[\"at\"]):",
     "        if held is None or (st.rate_limit_resets_at, at) <= (held[\"resets_at\"], held[\"at\"]):"),

    ("its figures are taken once",
     "        if held is None or (st.rate_limit_resets_at, at) >= (held[\"resets_at\"], held[\"at\"]):",
     "        if held is None or (st.rate_limit_resets_at, at) > (held[\"resets_at\"], held[\"at\"]):"),

    ("a limit that has reset is kept",
     "            if held[\"resets_at\"] <= now:\n                del kinds[kind]\n                continue\n",
     ""),

    ("another account's answer ends this account's limit",
     "                        if k == key and st.rate_limit_status not in (None, \"rejected\")",
     "                        if st.rate_limit_status not in (None, \"rejected\")"),

    ("a session stopped by another window ends this one",
     "                        if k == key and st.rate_limit_status not in (None, \"rejected\")",
     "                        if k == key and st.rate_limit_status is not None"),

    ("an answer from before the limit ends it",
     "                        and (st.rate_limit_seen_at or 0) > held[\"at\"]",
     "                        and True"),

    ("an answer on another model ends a model's limit",
     "                        and stops_model(held[\"kind\"], st.rate_limit_seen_model,\n"
     "                                        unknown=False)), default=None)",
     "                        ), default=None)"),

    ("an answer from a model nobody named ends a model's limit",
     "                                        unknown=False)), default=None)",
     "                                        unknown=True)), default=None)"),

    ("it is not remembered as over",
     "                seen[kind] = max(seen.get(kind, 0), over)\n",
     ""),

    ("an account with none left is kept",
     "        if not kinds:\n            del _account_limits[key]\n",
     ""),

    ("a model's weekly limit is shown on another model",
     "                    if stops_model(held[\"kind\"], model, unknown=True)]",
     "                    ]"),

    ("a model nobody named is not shown a model's limit",
     "                    if stops_model(held[\"kind\"], model, unknown=True)]",
     "                    if stops_model(held[\"kind\"], model, unknown=False)]"),

    ("the limit that ends first is shown",
     "        st.account_limit = max(stopping, key=lambda h: h[\"resets_at\"], default=None)",
     "        st.account_limit = min(stopping, key=lambda h: h[\"resets_at\"], default=None)"),

    ("a login keeps the old login's limits",
     "    _account_limits.pop(account_key(cfg_dir), None)\n",
     ""),
]

MOVELIMIT_STATE_MUTATIONS = [
    ("its CLI's report is not its own word",
     "        state.rate_limit_seen_at = time.time()\n"
     "        state.rate_limit_seen_model = None      # the CLI's word names none\n",
     "        state.rate_limit_seen_model = None      # the CLI's word names none\n"),

    ("the CLI's word keeps the model of an answer before it",
     "        state.rate_limit_seen_model = None      # the CLI's word names none\n",
     ""),

    ("a login or a key keeps the word said before it",
     "    state.rate_limit_seen_at = None\n    state.rate_limit_seen_model = None\n",
     ""),

    ("a key's answers are taken as the plan's after it",
     "        reset_rate_limit(state)\n        state.is_subscription = detect_subscription()",
     "        state.is_subscription = detect_subscription()"),

    ("a login keeps the account's limit shown until the next tick",
     "    state.account_limit = None\n    return changed\n",
     "    return changed\n"),

    ("a model's weekly limit stops every model",
     "    return family in model.lower() if model else unknown",
     "    return True"),

    ("a model nobody named is never taken as stopped",
     "    return family in model.lower() if model else unknown",
     "    return family in model.lower() if model else False"),

    ("a model nobody named is always taken as stopped",
     "    return family in model.lower() if model else unknown",
     "    return family in model.lower() if model else True"),

    ("an account's limit past its reset is shown",
     "    if not acct or acct[\"resets_at\"] <= now:\n        return None\n    seen",
     "    if not acct:\n        return None\n    seen"),

    ("the session's own newer word does not outrank it",
     "    if seen is not None and seen >= acct[\"at\"] and stops_model(\n"
     "            acct[\"kind\"], state.rate_limit_seen_model, unknown=False):\n"
     "        return None\n",
     ""),

    ("its word on another model outranks a model's limit",
     "    if seen is not None and seen >= acct[\"at\"] and stops_model(\n"
     "            acct[\"kind\"], state.rate_limit_seen_model, unknown=False):",
     "    if seen is not None and seen >= acct[\"at\"]:"),

    ("the account's limit is never on the bar",
     "    elif (acct := shown_account_limit(state, now_ts)) is not None:",
     "    elif (acct := None) is not None:"),

    ("its windows' use is not shown",
     "        utils = state.rate_limit_utils or (acct or {}).get(\"utils\") or {}",
     "        utils = state.rate_limit_utils"),
]

# A prompt's watchdog reads what the session did -- the status's own busy and
# connecting -- not the state the bar shows, where a usage limit outranks a
# running turn; a prompt waiting on a connect is not called wedged, nor one
# sent to another session.  tests/reconnect_on_show.test.js,
# tests/test_prompt_ack.py, tests/test_shutdown_status.py.
WATCHDOG_APP_MUTATIONS = [
    ("a running turn is read off the bar's label, where a limit outranks it",
     "        _turnRunning = ('busy' in s) ? !!s.busy\n",
     "        _turnRunning = (false) ? !!s.busy\n"),

    ("a connect is read off the bar's label",
     "        _isConnecting = ('connecting' in s) ? !!s.connecting\n",
     "        _isConnecting = (false) ? !!s.connecting\n"),

    ("an older hub's running turn goes unseen",
     "          : s.busy_class === 'working' || s.busy_class === 'compacting';",
     "          : false;"),

    ("an older hub's connect goes unseen",
     "          : s.busy_class === 'connecting';",
     "          : false;"),

    ("a prompt typed during a connect is drawn here, and again when sent",
     "        _isBusy = _turnRunning || _isConnecting;",
     "        _isBusy = _turnRunning;"),

    ("a turn that ran inside the deadline is not remembered",
     "    if (_turnRunning) watched.started = true;\n",
     ""),

    ("a slow start is called a wedge",
     "      if (_isConnecting) {                      // a slow start: wait it out",
     "      if (false) {                      // a slow start: wait it out"),

    ("the watch is dropped while it waits for the connect",
     "        watched.waitingForConnect = true;\n        _watchedPrompt = watched;\n",
     "        watched.waitingForConnect = true;\n"),

    ("a connect that is over never resumes the watch",
     "    if (watched.waitingForConnect && !_isConnecting) {",
     "    if (false) {"),

    ("the turn is given no time to start once the connect is over",
     "      _promptWatchdog = setTimeout(_promptDeadline, PROMPT_WATCHDOG_MS);\n    }\n  }",
     "      _promptDeadline();\n    }\n  }"),

    ("a connect that ended without the turn is blamed on the worker",
     "      watched.afterConnect = true;\n",
     ""),

    ("a prompt sent to one session is judged by another's status",
     "        if (_socketAttached) _clearPromptWatchdog();\n",
     ""),

    ("a socket's first attach drops the watch of what it has just sent",
     "        if (_socketAttached) _clearPromptWatchdog();",
     "        _clearPromptWatchdog();"),

    ("a socket never counts as attached",
     "      _socketAttached = true;\n",
     ""),

    ("a new socket counts as attached already",
     "    _socketAttached = false;\n    const sock = new WebSocket(wsUrl);",
     "    const sock = new WebSocket(wsUrl);"),
]

WATCHDOG_STATUS_MUTATIONS = [
    ("a loop's wakeup during a turn under a limit is promised at zero",
     "    _wakeupBusy = ('busy' in status) ? !!status.busy\n",
     "    _wakeupBusy = (false) ? !!status.busy\n"),
]

WATCHDOG_STATE_MUTATIONS = [
    ("the status does not say a turn is running",
     "        \"busy\": bool(state.busy),",
     "        \"busy\": False,"),

    ("the status does not say the session is connecting",
     "        \"connecting\": bool(state.connecting),",
     "        \"connecting\": False,"),
]

WATCHDOG_SERVER_MUTATIONS = [
    ("a hub that is going says a turn still runs",
     "        status.update(busy_class=\"shutdown\", busy_label=\"server stopped\",\n"
     "                      busy_prefix=None, busy_since=None, busy=False,\n"
     "                      connecting=False)",
     "        status.update(busy_class=\"shutdown\", busy_label=\"server stopped\",\n"
     "                      busy_prefix=None, busy_since=None)"),
]

MOVELIMIT_TUI_MUTATIONS = [
    ("the picker's copy is not told where its transcript was written",
     "    note(new_id, src_session.stem, str(src_dir), str(dst_dir))",
     "    pass"),
]

# What a background agent says, in its row (--bg-agent-messages).
BGTEXTS_MUTATIONS = [
    ("a session's agent texts are all numbered 0",
     "    state.bg_agent_text_seq += 1\n",
     ""),

    ("a text counts every tool call since the agent began",
     "    rec[\"tools\"] = 0\n",
     ""),

    ("the row's line is the whole text",
     "    preview = said_preview(text)\n",
     "    preview = text\n"),

    ("the line is cut a line short",
     "    for _ in range(SAID_LINES):\n",
     "    for _ in range(SAID_LINES - 1):\n"),

    ("a text of few lines is not cut to what three lines hold",
     "            return text[:SAID_PREVIEW_CHARS]\n",
     "            return text\n"),

    ("a text is not kept on disk",
     "    text_store.append(state, text_store.AGENT_TEXTS, agent,\n",
     "    (lambda *a: None)(state, text_store.AGENT_TEXTS, agent,\n"),

    ("a line cut short does not say by how much",
     "                   \"cut\": len(text) - len(preview)}\n",
     "                   \"cut\": 0}\n"),

    ("an agent's texts are not counted",
     "    rec[\"count\"] = k\n",
     "    rec[\"count\"] = 1\n"),

    ("an agent's texts are all its first",
     "    k = rec[\"count\"] + 1\n",
     "    k = 1\n"),

    ("a page from before the store keeps every text it is sent",
     "            \"first\": last[\"n\"], \"dropped\": rec[\"count\"] - 1}\n",
     "            \"first\": 0, \"dropped\": 0}\n"),

    ("an agent that has said nothing is sent, and the snapshot throws",
     "    return [said_message(agent, rec) for agent, rec in texts.items() if rec[\"last\"]]\n",
     "    return [said_message(agent, rec) for agent, rec in texts.items()]\n"),

    ("a dismissed agent's texts stay on disk",
     "        text_store.drop(state, text_store.AGENT_TEXTS, agent)\n",
     "        pass\n"),

    ("cleared, what the agents said stays on disk",
     "        text_store.drop_kind(state, text_store.AGENT_TEXTS)\n",
     "        pass\n"),

    ("seen ranges are not merged",
     "        if merged and lo <= merged[-1][1] + 1:\n",
     "        if False:\n"),

    ("seen ranges side by side stay apart",
     "        if merged and lo <= merged[-1][1] + 1:\n",
     "        if merged and lo <= merged[-1][1]:\n"),

    ("what was seen of no text of the agent's is kept",
     "        [max(1, lo), min(rec[\"count\"], hi)] for lo, hi in\n",
     "        [lo, hi] for lo, hi in\n"),

    ("a range that is no range throws",
     "        (r for r in ranges if isinstance(r, (list, tuple)) and len(r) == 2\n",
     "        (r for r in ranges if True\n"),

    ("true is taken for text 1",
     "         and all(isinstance(v, int) and not isinstance(v, bool) for v in r))\n",
     "         and all(isinstance(v, int) for v in r))\n"),

    ("seen again is news, and the tabs are told",
     "    changed = merged != rec[\"seen\"]\n",
     "    changed = True\n"),

    ("a row that ended again since counts as unseen",
     "        if entry is None or (seq is not None and entry.get(\"seq\") != seq):\n            continue\n",
     "        if entry is None:\n            continue\n"),

    ("the agents unseen texts are of are not counted",
     "            agents += 1\n",
     ""),

    ("an agent with nothing unseen is counted",
     "        if unseen:\n",
     "        if True:\n"),

    ("a text of many lines is not cut to what three lines hold",
     "    return text[:min(end, SAID_PREVIEW_CHARS)]\n",
     "    return text[:end]\n"),
]

BGTEXTS_BRIDGE_MUTATIONS = [
    ("a background agent's texts are not shown",
     "            await self._show_background_agent_text(msg)\n",
     ""),

    ("they are shown with the option off",
     "        if not state.bg_agent_messages or not isinstance(msg, AssistantMessage):\n",
     "        if not isinstance(msg, AssistantMessage):\n"),

    ("a blank text is shown",
     "            elif isinstance(block, TextBlock) and block.text.strip():\n",
     "            elif isinstance(block, TextBlock):\n"),

    ("its texts are kept but not sent",
     "                await self.broadcast({\"type\": \"bg_agent_text\", **said})\n",
     "                pass\n"),

    ("every agent's texts go to the panel, a foreground one's too",
     "        if self._from_background_agent(msg):\n            self._take_background_agent_message(msg)\n            await self._show_background_agent_text(msg)\n            return\n",
     "        await self._show_background_agent_text(msg)\n        if self._from_background_agent(msg):\n            self._take_background_agent_message(msg)\n            return\n"),

    ("its tool calls are not counted",
     "                note_agent_tool_use(state, agent)\n",
     "                pass\n"),

    ("/clear keeps what the old session's agents said",
     "        state.completed_panel_bg.clear()\n        forget_agent_texts(state)\n",
     "        state.completed_panel_bg.clear()\n"),

    ("an agent with no task of its own is kept",
     "        if not running and (not ended or any(t.get(\"dismissed\") for t in ended)):\n",
     "        if not running and any(t.get(\"dismissed\") for t in ended):\n"),

    ("an agent whose task has ended is no longer kept",
     "        if not running and (not ended or any(t.get(\"dismissed\") for t in ended)):\n",
     "        if not running:\n"),
]

BGTEXTS_STATE_MUTATIONS = [
    ("the ticker's panels carry what agents said",
     "            \"activity\": info.get(\"activity\"),\n        })\n",
     "            \"activity\": info.get(\"activity\"),\n            \"said\": state.bg_agent_texts.get(info.get(\"tool_use_id\")),\n        })\n"),

    ("an ended agent's row does not name its tool use",
     "            # its texts are kept under the tool use that started it.\n            \"tool_use_id\": info.get(\"tool_use_id\"),\n",
     ""),

    ("the status does not say whether it is on",
     "        \"bg_agent_messages\": state.bg_agent_messages,\n",
     ""),

    ("a session does not take its options from the hub's flags",
     "        **{name: bool(getattr(config, name, default))\n           for name, default in SESSION_OPTIONS.items()},\n",
     ""),

    ("turned off, what was kept stays",
     "    if name == \"bg_agent_messages\" and not on:\n        state.bg_agent_texts.clear()\n",
     "    if name == \"bg_agent_messages\" and not on:\n        pass\n"),

    ("a misspelt option is set as asked, as a new attribute",
     "    if name not in SESSION_OPTIONS:\n        raise ValueError(",
     "    if False:\n        raise ValueError("),

    ("turned off, what was kept stays on disk",
     "        text_store.drop_kind(state, text_store.AGENT_TEXTS)\n",
     "        pass\n"),
]

BGTEXTS_CONFIG_MUTATIONS = [
    ("--no-bg-agent-messages does nothing",
     "        **{name: default if getattr(args, name) is None else getattr(args, name)\n",
     "        **{name: default\n"),

    ("a launch that said nothing is taken to have said it",
     "        session_options_given=tuple(name for name in SESSION_OPTIONS\n"
     "                                    if getattr(args, name) is not None),\n",
     "        session_options_given=tuple(SESSION_OPTIONS),\n"),

    ("the command is not completed",
     "\"/show-thinking\", \"/bg-agent-messages\",\n",
     "\"/show-thinking\",\n"),
]

BGTEXTS_CMD_MUTATIONS = [
    ("the command is not known",
     "    if cmd == \"bg-agent-messages\":\n        return \"bg-agent-messages\", arg\n",
     ""),

    ("off keeps what was said",
     "        set_session_option(state, name, on)\n",
     "        setattr(state, name, on)\n"),

    ("a change does not tell the tabs",
     "            state_updates={name: on},\n",
     ""),

    ("a word that is neither on nor off turns it off",
     "    on = _on_off(p)\n    if on is not None:\n        set_session_option(state, name, on)\n",
     "    on = bool(_on_off(p))\n    if on is not None:\n        set_session_option(state, name, on)\n"),
]

BGTEXTS_SERVER_MUTATIONS = [
    ("a joining launch hands over no session option",
     "        \"session_options\": {name: getattr(cfg, name)\n                            for name in cfg.session_options_given},\n",
     ""),

    ("a joining launch hands over the options it was not given",
     "        \"session_options\": {name: getattr(cfg, name)\n                            for name in cfg.session_options_given},\n",
     "        \"session_options\": {name: getattr(cfg, name)\n                            for name in SESSION_OPTIONS},\n"),

    ("they do not go on the wire",
     "        \"session_options\": session_options or {},\n",
     ""),

    ("the hub opens the session without them",
     "                                   resume_after_limit=resume_after_limit,\n                                   session_options=session_options)\n",
     "                                   resume_after_limit=resume_after_limit)\n"),

    ("anything a launch sends is taken as an option",
     "            if name in SESSION_OPTIONS and isinstance(on, bool)}\n",
     "            }\n"),

    ("a request whose options are not a dict throws",
     "    if not isinstance(raw, dict):\n        return {}\n    return {name: on",
     "    return {name: on"),

    ("a launch at an open session leaves it as it was",
     "                set_session_option(existing.state, name, on)\n",
     "                pass\n"),

    ("the runtime is made without them",
     "    overrides.update(session_options or {})\n",
     ""),

    ("/move leaves them behind",
     "        \"session_options\": {name: bool(getattr(st, name, default))\n                            for name, default in SESSION_OPTIONS.items()},\n",
     "        \"session_options\": dict(SESSION_OPTIONS),\n"),

    ("/move's copy is opened without them",
     "            resume_after_limit=carry[\"resume_after_limit\"],\n            session_options=carry[\"session_options\"],\n",
     "            resume_after_limit=carry[\"resume_after_limit\"],\n"),

    ("a tab that attaches is not sent each agent's latest",
     "        await send_to(ws, {\"type\": \"bg_agent_text\", **said})\n",
     "        pass\n"),

    ("a tab that attaches keeps another session's",
     "    await send_to(ws, {\"type\": \"bg_agent_texts\", \"agents\": {}})\n",
     ""),
]

BGTEXTS_PANEL_MUTATIONS = [
    ("every new text rebuilds the panel",
     "    _canOpen(tid);\n    _fillSaid(said, rec);\n",
     "    _lastBgSig = null;\n    _renderBg(_lastBgTasks);\n    return;\n"),

    ("what the hub no longer keeps stays in the tab",
     "    while (rec.items.length > 1 && rec.items[0].n < first) { rec.items.shift(); gone++; }\n",
     ""),

    ("the tab does not take how many the hub dropped",
     "    if (typeof msg.dropped === 'number') rec.dropped = msg.dropped;\n",
     ""),

    ("the tool calls between texts are not shown",
     "    const steps = item.tools > 0\n",
     "    const steps = false\n"),

    ("a text cut short does not say so",
     "    const cut = item.cut > 0\n",
     "    const cut = false\n"),

    ("what an agent said is taken for markup in its list",
     "<div class=\"agent-said\">${_esc(item.text)}</div>",
     "<div class=\"agent-said\">${item.text}</div>"),

    ("an agent's row cannot be opened",
     "      const expandable = !!cmd || said;\n",
     "      const expandable = !!cmd;\n"),

    ("another agent's texts are drawn in this row",
     "    return _lastBgTasks.find(t => t.tool_use_id === key) || null;\n",
     "    return _lastBgTasks[0] || null;\n"),

    ("an open list's latest text is under the row too",
     "        if (saidEl) saidEl.hidden = nowOpen;\n",
     ""),

    ("a rebuild with the list open shows the latest twice again",
     "          + `${open ? ' hidden' : ''}></div>`;\n",
     "          + `></div>`;\n"),

    ("what an agent said is not written under its row",
     "    _setText(el, item ? item.text + (item.cut > 0 ? '\\u2026' : '') : '');\n",
     "    _setText(el, '');\n"),

    ("a line cut short does not say so",
     "    _setText(el, item ? item.text + (item.cut > 0 ? '\\u2026' : '') : '');\n",
     "    _setText(el, item ? item.text : '');\n"),

    ("a text the tab has already is taken again",
     "    if (rec && rec.last && msg.n <= rec.last.n) return;\n",
     ""),

    ("a closed list is still written into",
     "    if (!log || !log.dataset.filled || !added || (rec.pager && !rec.pager.loaded)) return;\n",
     "    if (!log || !added || (rec.pager && !rec.pager.loaded)) return;\n"),

    ("an open list does not take new texts",
     "    log.insertAdjacentHTML('beforeend', _logItemHtml(items[items.length - 1]));\n",
     ""),

    ("an open list keeps what the hub dropped",
     "      if (oldest) { _unobserve(oldest); oldest.remove(); }\n",
     ""),

    ("the list does not say what is not kept",
     "    } else if (rec.dropped > 0) {\n",
     "    } else if (false) {\n"),

    ("its list is not drawn when it is opened",
     "        if (nowOpen && log && rec) _openLog(task.tool_use_id, rec, log);\n",
     "        if (false) _openLog(task.tool_use_id, rec, log);\n"),

    ("an open list comes back empty from a rebuild",
     "      if (_expandedBg.has(tid)) {\n        _openLog(",
     "      if (false) {\n        _openLog("),

    ("a closed row's list is loaded",
     "  function _closeLog(rec, log) {\n",
     "  function _closeLog(rec, log) {\n    return;\n"),

    ("an open list's new text, cut, is not read whole",
     "      if (added && item.cut > 0) rec.pager.loadWhole(item.n);\n",
     ""),

    ("an open list from the store is not loaded",
     "      rec.pager.loadNewest();\n    }\n    _fillLog(log, rec, 'end');\n",
     "    }\n    _fillLog(log, rec, 'end');\n"),

    ("a hub with the store gets no pages asked of it",
     "    if (_hubLoadsTexts && !rec.pager) {\n",
     "    if (false) {\n"),

    ("load earlier is not offered",
     "      } else if (p.more) {\n",
     "      } else if (false) {\n"),

    ("the rest of a text cut short cannot be asked for",
     "      rec.pager.loadWhole(Number(btn.dataset.n));\n",
     ""),

    ("load earlier loads the newest again",
     "    } else if (rec.pager.items.length && rec.pager.loaded) {\n      rec.pager.loadEarlier();\n",
     "    } else if (rec.pager.items.length && rec.pager.loaded) {\n      rec.pager.loadNewest();\n"),

    ("a page that failed says nothing",
     "      if (p.failed) {\n",
     "      if (false) {\n"),

    ("a closed list keeps what it loaded",
     "    if (rec) rec.pager = null;\n",
     ""),

    ("an agent's first text does not open its row",
     "    _canOpen(tid);\n",
     ""),

    ("a silent agent's row opens",
     "        if (!detail || !el.classList.contains('expandable')) return;  // nothing to show\n",
     "        if (!detail) return;  // nothing to show\n"),

    ("a text before its row is forgotten before the row comes",
     "      else if (rec.shown) _agentTexts.delete(key);\n",
     "      else _agentTexts.delete(key);\n"),

    ("an agent whose row went is kept in the tab",
     "      else if (rec.shown) _agentTexts.delete(key);\n",
     "      else if (false) _agentTexts.delete(key);\n"),

    ("a row written into is not taken for drawn",
     "    rec.shown = true;\n    const tid = t.task_id || '';\n",
     "    const tid = t.task_id || '';\n"),

    ("a text read whole draws the list again",
     "    if (how === 'whole') {\n",
     "    if (false) {\n"),
]

BGTEXTS_PAGE_MUTATIONS = [
    ("a new text goes to the chat, not its row",
     "    if (type === 'bg_agent_text') {\n      Panels.agentText(msg);\n      return;\n    }\n",
     ""),

    ("what the hub kept is not shown",
     "    if (type === 'bg_agent_texts') {\n      Panels.agentTexts(msg.agents || {});\n      return;\n    }\n",
     ""),

    ("another session's agents' texts stay",
     "        // session's come next, from a hub that keeps them.\n"
     "        Panels.agentTexts({});\n",
     ""),
]

# The ended background tasks kept to tell an end from its duplicate.
BGENDED_MUTATIONS = [
    ("every task a session ever ran is kept",
     "    state.current_turn_bg[task_id] = entry\n    _forget_old_ends(state)\n",
     "    state.current_turn_bg[task_id] = entry\n"),

    ("a running task is dropped with the ended ones",
     "    ended = [tid for tid in state.current_turn_bg\n"
     "             if tid not in state.background_tasks]\n",
     "    ended = list(state.current_turn_bg)\n"),

    ("a task a reconnect orphaned is taken for running and kept for good",
     "    ended = [tid for tid in state.current_turn_bg\n"
     "             if tid not in state.background_tasks]\n",
     "    ended = [tid for tid, e in state.current_turn_bg.items()\n"
     "             if e.get(\"ended_at\") is not None]\n"),

    ("an agent that ends again keeps its first place, and is dropped first",
     "    state.current_turn_bg.pop(task_id, None)\n"
     "    state.current_turn_bg[task_id] = entry\n",
     "    state.current_turn_bg[task_id] = entry\n"),
]

# A background agent's report, word for word (--verbatim-agent-reports).
REPORTS_MUTATIONS = [
    ("history shows the report XML-escaped, as the CLI wrote it",
     "    result = html.unescape(text[start + len(\"\\n<result>\"):end]) if has_result else \"\"\n",
     "    result = text[start + len(\"\\n<result>\"):end] if has_result else \"\"\n"),

    ("a shell task's notification is drawn as a report",
     "    if named is None and not has_result:\n        return None\n",
     ""),

    ("an agent stopped before it said anything is not drawn again",
     "    if named is None and not has_result:\n",
     "    if not has_result:\n"),

    ("history reads interim from the agent's own description too",
     "                and summary[named.start(2):].startswith(\"is waiting on\"))\n",
     "                and \"is waiting on\" in summary)\n"),

    ("history drops a report the CLI handed a running turn",
     "                and att.get(\"commandMode\") == \"task-notification\" \\\n",
     "                and att.get(\"commandMode\") == \"never\" \\\n"),

    ("history draws a report handed to a running turn with the option off",
     "        if agent_reports and isinstance(att, dict) \\\n",
     "        if isinstance(att, dict) \\\n"),

    ("a record is read as a report by its text, whoever wrote it",
     "    if rec.get(\"type\") != \"user\" or not isinstance(origin, dict) \\\n"
     "            or origin.get(\"kind\") != \"task-notification\":\n        return None\n",
     ""),

    ("a name with quotes in it is cut at the first",
     "    r'Agent \"(.*?)\" (finished|completed|failed|was |is |stopped|has )', re.S)\n",
     "    r'Agent \"(.*?)\"()', re.S)\n"),

    ("an interim report in history is not marked so",
     "               or \"interim\" in tag(\"note\"))\n",
     "               and False)\n"),

    ("a killed agent is not said to have stopped",
     "            \"status\": \"stopped\" if status in (\"killed\", \"cancelled\") else status,\n",
     "            \"status\": status,\n"),

    ("a very long report is sent whole",
     "            \"text\": text[:AGENT_REPORT_SHOWN_CHARS], \"cut\": cut}\n",
     "            \"text\": text, \"cut\": cut}\n"),

    ("a report cut short does not say so",
     "    cut = max(0, len(text) - AGENT_REPORT_SHOWN_CHARS)\n",
     "    cut = 0\n"),

    ("history draws no report",
     "        report = agent_report_from_record(rec) if agent_reports else None\n",
     "        report = None\n"),

    ("history draws reports with the option off",
     "        report = agent_report_from_record(rec) if agent_reports else None\n",
     "        report = agent_report_from_record(rec)\n"),
]

REPORTS_BRIDGE_MUTATIONS = [
    ("no report is shown",
     "            await self._show_agent_report(msg)\n",
     ""),

    ("a report is shown with the option off",
     "        if not state.verbatim_agent_reports:\n            return\n"
     "        task_id = getattr(msg, \"task_id\", None) or \"\"\n",
     "        task_id = getattr(msg, \"task_id\", None) or \"\"\n"),

    ("a shell task's end is drawn as a report",
     "            if \"agent\" not in (entry.get(\"task_type\") or \"\"):\n                return\n",
     ""),

    ("an agent never seen to start is not found by its tool use",
     "            if tool is None or tool.get(\"name\") not in (\"Agent\", \"Task\"):\n",
     "            if True:\n"),

    ("any tool use is taken for an agent's",
     "            if tool is None or tool.get(\"name\") not in (\"Agent\", \"Task\"):\n",
     "            if tool is None:\n"),

    ("a task the CLI ended already is not found",
     "        entry = (state.background_tasks.get(task_id)\n"
     "                 or state.current_turn_bg.get(task_id))\n",
     "        entry = state.background_tasks.get(task_id)\n"),

    ("no report is interim",
     "        interim = any(t.get(\"parent_task_id\") == task_id\n",
     "        interim = False and any(t.get(\"parent_task_id\") == task_id\n"),

    ("another agent's job makes it interim",
     "        interim = any(t.get(\"parent_task_id\") == task_id\n",
     "        interim = any(t.get(\"parent_task_id\")\n"),

    ("an agent it launched makes it interim",
     "                      and \"agent\" not in (t.get(\"task_type\") or \"\")\n"
     "                      for t in state.background_tasks.values())\n",
     "                      for t in state.background_tasks.values())\n"),

    ("a job does not keep which task started it",
     "                entry[\"parent_task_id\"] = (\n"
     "                    (getattr(msg, \"data\", None) or {}).get(\"parent_task_id\"))\n",
     "                entry[\"parent_task_id\"] = None\n"),

    ("the report comes before the end it reports on",
     "                source=\"task_notification\",\n            )\n"
     "            await self._show_agent_report(msg)\n",
     "                source=\"task_notification\",\n            )\n"),
]

REPORTS_CMD_MUTATIONS = [
    ("/verbatim-agent-reports is not known",
     "    if cmd == \"verbatim-agent-reports\":\n        return \"verbatim-agent-reports\", arg\n",
     ""),

    ("/verbatim-agent-reports sets another option",
     "        payload, state, \"verbatim_agent_reports\", \"verbatim agent reports\",\n",
     "        payload, state, \"bg_agent_messages\", \"verbatim agent reports\",\n"),
]

REPORTS_CONFIG_MUTATIONS = [
    ("/verbatim-agent-reports is not completed",
     "    \"/verbatim-agent-reports\",\n",
     ""),

    ("--verbatim-agent-reports does nothing",
     "        \"--verbatim-agent-reports\",\n        dest=\"verbatim_agent_reports\",\n"
     "        action=\"store_true\",\n",
     "        \"--verbatim-agent-reports\",\n        dest=\"verbatim_agent_reports\",\n"
     "        action=\"store_false\",\n"),
]

REPORTS_SERVER_MUTATIONS = [
    ("history is drawn without the session's option",
     "                functools.partial(render_session_history, jsonl, **cap,\n"
     "                                  agent_reports=state.verbatim_agent_reports))\n",
     "                functools.partial(render_session_history, jsonl, **cap))\n"),
]

REPORTS_CHAT_MUTATIONS = [
    ("a live report is not drawn",
     "      case 'agent_report':    _addAgentReport(msg); break;\n",
     ""),

    ("history skips the report",
     "    } else if (type === 'agent_report') {\n      _addAgentReport(m);\n",
     "    } else if (false) {\n      _addAgentReport(m);\n"),

    ("the agent is not named",
     "    const who = msg.name ? ",
     "    const who = false ? "),

    ("an interim report does not say so",
     "    const how = msg.interim\n",
     "    const how = false\n"),

    ("an interim report is not marked",
     "    el.className = 'msg msg-agent-report' + (msg.interim ? ' interim' : '');\n",
     "    el.className = 'msg msg-agent-report';\n"),

    ("a failed or stopped agent is not said to be",
     "      : _REPORT_STOPS[msg.status] ? ",
     "      : false ? "),

    ("the report is shown as raw markdown",
     "    if (msg.text) content.innerHTML = _md(msg.text);\n",
     "    if (msg.text) content.textContent = msg.text;\n"),

    ("markup in the report is the page's",
     "    if (msg.text) content.innerHTML = _md(msg.text);\n",
     "    if (msg.text) content.innerHTML = msg.text;\n"),

    ("a report with no words is drawn blank",
     "    else content.textContent = '(it said nothing)';\n",
     ""),

    ("a report cut short does not say so",
     "    if (msg.cut > 0) {\n      const note = document.createElement('div');\n"
     "      note.className = 'agent-report-cut';\n",
     "    if (false) {\n      const note = document.createElement('div');\n"
     "      note.className = 'agent-report-cut';\n"),

    ("a report is folded into the activity around it",
     "    _standApart(el);\n    elMessages.appendChild(el);\n    _weigh(el);\n"
     "    _scrollToBottom();\n  }\n\n  // --- Injected prompts",
     "    elMessages.appendChild(el);\n    _weigh(el);\n"
     "    _scrollToBottom();\n  }\n\n  // --- Injected prompts"),
]

BGTEXTS_STATUSJS_MUTATIONS = [
    ("turned off, the texts stay",
     "    if (status.bg_agent_messages === false) {\n",
     "    if (false) {\n"),

    ("a hub that does not say drops them",
     "    if (status.bg_agent_messages === false) {\n",
     "    if (!status.bg_agent_messages) {\n"),
]


# What a session runs with, carried to a runtime opened from it: the copy
# /move makes, the original a failed move reopens, the limit reopen's record.
SETTINGS_STATE_MUTATIONS = [
    ("a session put on no model hands on none, and the runtime opened from it takes the hub's",
     "        out[\"model\"] = getattr(state, \"model\", None) or \"auto\"\n",
     "        out[\"model\"] = getattr(state, \"model\", None)\n"),

    ("a session put on no effort hands on none",
     "        out[\"effort\"] = getattr(state, \"effort\", None) or \"auto\"\n",
     "        out[\"effort\"] = getattr(state, \"effort\", None)\n"),

    ("the session's own Claude Code binary stays behind",
     "            \"cli_path\": getattr(config, \"cli_path\", None)}\n",
     "            \"cli_path\": None}\n"),

    ("/thinking off is left behind",
     "    return {**{name: own.get(name) for name in OWN_SETTINGS},\n",
     "    return {**{name: own.get(name) if name != \"thinking\" else None for name in OWN_SETTINGS},\n"),

    ("the bell set /bell made is left behind, and the copy rings the hub's",
     "    return {**{name: own.get(name) for name in OWN_SETTINGS},\n",
     "    return {**{name: own.get(name) if name != \"bell_on\" else None for name in OWN_SETTINGS},\n"),

    ("a state without its own settings fails the move",
     "    given = getattr(state, \"given_settings\", None) or ()\n",
     "    given = state.given_settings\n"),

    ("what a session takes from the hub is handed on as its own",
     "    return {**{name: own.get(name) for name in OWN_SETTINGS},\n",
     "    return {**{name: own.get(name) or getattr(state, name, None) or \"auto\" for name in OWN_SETTINGS},\n"),

    ("--model auto is sent to the CLI as a model id",
     "        model=None if config.model in (None, \"auto\") else config.model,\n",
     "        model=config.model,\n"),
]

SETTINGS_SERVER_MUTATIONS = [
    ("/move reads none of what the session runs on",
     "        \"settings\": session_settings(st, rt.config),\n",
     "        \"settings\": {},\n"),

    ("/move's copy runs on the hub's model, effort, binary and bell",
     "            session_options=carry[\"session_options\"],\n"
     "            **carry[\"settings\"])\n",
     "            session_options=carry[\"session_options\"])\n"),

    ("the original put back after a failed move runs on the hub's",
     "                session_options=carry[\"session_options\"],\n"
     "                **carry[\"settings\"])\n",
     "                session_options=carry[\"session_options\"])\n"),

    ("a launch of --model auto at an open session pins \"auto\"",
     "                give_setting(ex_st, name, value)\n",
     "                setattr(ex_st, name, value)\n"),

    ("a runtime opened from a session thinks as the hub does",
     "    if thinking in (\"on\", \"off\"):\n"
     "        overrides[\"no_thinking\"] = thinking == \"off\"\n",
     ""),

    ("any word for thinking but \"off\" turns it on",
     "    if thinking in (\"on\", \"off\"):\n",
     "    if thinking:\n"),
]

# A model the session's account cannot use is let go of, and the turn the
# API refused run again on the account's default.
MODELREFUSED_MUTATIONS = [
    ("a refused model is never noticed",
     "            return\n        self._note_model(msg)\n",
     "            return\n"),

    ("an agent's refusal lets go of the session's model",
     "        if (not isinstance(msg, AssistantMessage)\n"
     "                or getattr(msg, \"parent_tool_use_id\", None) is not None):\n"
     "            return\n"
     "        if not self._is_synthetic(msg):\n",
     "        if not isinstance(msg, AssistantMessage):\n"
     "            return\n"
     "        if not self._is_synthetic(msg):\n"),

    ("any error of the CLI's lets go of the model",
     "        if (getattr(msg, \"error\", None) != self._MODEL_REFUSED or not model\n",
     "        if (not model\n"),

    ("the worker is asked again for every refused turn",
     "                or self._refused_model == model):\n",
     "                or False):\n"),

    ("the refused model is let go of though another was chosen since",
     "        if st.model != model:\n            return False\n        give_setting(st, \"model\", \"auto\")\n",
     "        give_setting(st, \"model\", \"auto\")\n"),

    ("the session goes on asking for the refused model",
     "        give_setting(st, \"model\", \"auto\")\n        self._keep_own_settings()\n"
     "        # The model that answers next says which one that is.\n",
     "        # The model that answers next says which one that is.\n"),

    ("the status bar goes on naming the refused model",
     "        st.active_model = None\n        self._rerun_refused_turn = True\n",
     "        self._rerun_refused_turn = True\n"),

    ("the refused turn is not run again",
     "        st.active_model = None\n        self._rerun_refused_turn = True\n",
     "        st.active_model = None\n"),

    ("the reconnect does not run it again",
     "        recovering = (self._turn_cut_short or self._rerun_refused_turn\n",
     "        recovering = (self._turn_cut_short\n"),

    ("every later reconnect runs it again",
     "            self._rerun_refused_turn = False\n",
     "            pass\n"),

    ("the rerun is announced as a turn cut off when the session was closed",
     "                                           and not self._rerun_refused_turn)\n",
     "                                           and True)\n"),

    ("the tab is not told which model was refused",
     "                f\"This session's account cannot use the model {model}: the \"\n",
     "                f\"This session's account cannot use the model: the \"\n"),

    ("a refusal at the end of a turn of ours is ignored",
     "            elif kind == \"model-refused\":\n"
     "                if await self._let_go_of_refused_model(payload):\n",
     "            elif kind == \"model-refused\":\n"
     "                if False:\n"),

    ("a refusal while the session is idle is ignored",
     "        if kind == \"model-refused\":\n"
     "            if await self._let_go_of_refused_model(payload):\n",
     "        if kind == \"model-refused\":\n"
     "            if False:\n"),

    ("letting go reconnects at once, orphaning running background tasks",
     "                await self._reconnect_or_defer(\"model → auto\")\n",
     "                await self.reconnect()\n"),

    ("the CLI's own message is taken for the model that answered",
     "        if not self._is_synthetic(msg):\n"
     "            if getattr(msg, \"model\", None):\n",
     "        if True:\n"
     "            if getattr(msg, \"model\", None):\n"),

    ("only the first model that answered is noted",
     "            if getattr(msg, \"model\", None):\n"
     "                self.state.active_model = msg.model\n",
     "            if getattr(msg, \"model\", None) and not self.state.active_model:\n"
     "                self.state.active_model = msg.model\n"),

    ("/model auto is sent to the CLI as a model id",
     "        give_setting(self.state, kind, payload)\n        self._keep_own_settings()\n",
     "        setattr(self.state, kind, payload)\n        self._keep_own_settings()\n"),

    ("/model typed during a turn is not taken",
     "                reconnect_reason = await self._take_setting(kind, payload)\n",
     "                reconnect_reason = f\"{kind} → {payload}\"\n"),


    ("the refusal is put on the model chosen since, not the CLI's",
     "        model = self._cli_model\n",
     "        model = self.state.model\n"),

    ("the model a CLI starts on is not kept",
     "        self._cli_model = self.state.model\n        if self.state.model:\n",
     "        if self.state.model:\n"),

    ("/clear leaves a refused turn to be run again",
     "        self._rerun_refused_turn = False\n        self._refused_model = None\n",
     ""),
]

# A finished background agent that said something keeps its row until the
# user dismisses it; the agents kept are bounded by the rows they are shown in.
BGKEPT_MUTATIONS = [
    ("a finished task gets no finished row",
     "    _show_finished(state, task_id, entry)\n\n    return entry\n",
     "\n    return entry\n"),

    ("an agent that starts again has its finished row as well",
     "    state.completed_panel_bg.pop(task_id, None)\n\n    return seq\n",
     "\n    return seq\n"),

    ("a finished row's grace runs from its end, not from its start",
     "        \"grace_end\": entry[\"started_at\"] + PANEL_GRACE_S,\n",
     "        \"grace_end\": ended + PANEL_GRACE_S,\n"),

    ("a text after its agent's end leaves its row gone",
     "        if entry.get(\"tool_use_id\") == agent and entry.get(\"ended_at\") is not None:\n            _show_finished(state, task_id, entry)\n",
     "        if entry.get(\"tool_use_id\") == agent and entry.get(\"ended_at\") is not None:\n            pass\n"),

    ("a running agent's text shows it finished",
     "        if entry.get(\"tool_use_id\") == agent and entry.get(\"ended_at\") is not None:\n",
     "        if entry.get(\"tool_use_id\") == agent:\n"),

    ("a task with no finished row is dismissed all the same",
     "    if entry is None or (seq is not None and entry.get(\"seq\") != seq):\n        return None\n",
     "    if entry is None or (seq is not None and entry.get(\"seq\") != seq):\n        return \"\"\n"),

    ("a dismissal is not remembered",
     "        ended[\"dismissed\"] = True\n",
     "        pass\n"),

    ("a dismissal keeps what the agent said",
     "        forget_agent_texts(state, agent)\n    return agent\n",
     "        pass\n    return agent\n"),
]

BGKEPT_STATE_MUTATIONS = [
    ("a kept row goes with its grace",
     "        if now > info.get(\"grace_end\", 0) and not kept:\n",
     "        if now > info.get(\"grace_end\", 0):\n"),

    ("the page is not told which rows are kept",
     "            \"kept\": kept,\n",
     ""),

    ("every finished row is kept, said or not",
     "    return bool(rec and rec[\"count\"])\n",
     "    return True\n"),

    ("a row whose agent only made tool calls is kept",
     "    return bool(rec and rec[\"count\"])\n",
     "    return bool(rec)\n"),

    ("a silent agent's count outlives its row",
     "            state.bg_agent_texts.pop(agent, None)\n",
     "            pass\n"),

    ("an agent running again loses its count with its old row",
     "        if agent and not any(t.get(\"tool_use_id\") == agent\n                             for t in state.background_tasks.values()):\n",
     "        if agent:\n"),

    ("a row does not say how many of its texts are unseen",
     "            \"unseen\": agent_unseen(said) if said else 0,\n",
     "            \"unseen\": 0,\n"),

    ("unseen counts the ranges, not the texts in them",
     "    return rec[\"count\"] - sum(hi - lo + 1 for lo, hi in rec[\"seen\"])\n",
     "    return rec[\"count\"] - len(rec[\"seen\"])\n"),
]

BGKEPT_SERVER_MUTATIONS = [
    ("a dismissal the hub could not make is reported made",
     "        return {\"ok\": False, \"error\": \"no such finished task\"}\n",
     "        return {\"ok\": True}\n"),

    ("a tab's dismissal is never made",
     "    if not await br.dismiss_bg_rows(rows):\n",
     "    if False:\n"),

    ("a dismissal that names no task is passed on",
     "        return {\"ok\": False, \"error\": \"task_id required\"}\n    rows = [",
     "        pass\n    rows = ["),
]

BGKEPT_BRIDGE_MUTATIONS = [
    ("a text after its agent's end leaves its row gone",
     "                show_ended_agent_row(state, agent)\n",
     ""),

    ("the tabs are not told a row was dismissed",
     "        await self.broadcast({\"type\": \"bg_agent_dismissed\",\n",
     "        await self.broadcast({\"type\": \"bg_agent_gone\",\n"),

    ("the panels come a tick after a dismissal",
     "        if gone:\n            await self._broadcast_panels()\n        return len(gone)\n",
     "        return len(gone)\n"),

    ("a dismissal from a tab takes nothing off the panel",
     "                if (agent := dismiss_bg_row(self.state, task_id, seq)) is not None]\n",
     "                if (agent := \"\") is not None]\n"),

    ("a reconnect drops the kept rows",
     "            if not bg_row_kept(self.state, row):\n                del self.state.completed_panel_bg[task_id]\n",
     "            del self.state.completed_panel_bg[task_id]\n"),

    ("a reconnect keeps the finished rows that said nothing",
     "            if not bg_row_kept(self.state, row):\n                del self.state.completed_panel_bg[task_id]\n",
     "            if False:\n                del self.state.completed_panel_bg[task_id]\n"),

    ("/clear leaves the tabs what the old agents said",
     "        await self.broadcast({\"type\": \"bg_agent_texts\", \"agents\": {}})\n",
     ""),

    ("an agent a reconnect stops loses its row, said or not",
     "            if bg_row_kept(self.state, entry):\n                complete_bg_task(self.state, task_id, \"stopped\")\n",
     "            if False:\n                complete_bg_task(self.state, task_id, \"stopped\")\n"),

    ("/clear keeps the old conversation's finished rows",
     "        state.completed_panel_bg.clear()\n        forget_agent_texts(state)\n",
     "        forget_agent_texts(state)\n"),

    ("a text after its row's dismissal is kept, for no row",
     "        if not running and (not ended or any(t.get(\"dismissed\") for t in ended)):\n",
     "        if not running and not ended:\n"),
]

BGKEPT_PANEL_MUTATIONS = [
    ("a kept row cannot be dismissed",
     "      const dismissHtml = (!isRunning && t.kept)\n",
     "      const dismissHtml = false\n"),

    ("every finished row offers a dismissal",
     "      const dismissHtml = (!isRunning && t.kept)\n",
     "      const dismissHtml = (!isRunning)\n"),

    ("a row the hub comes to keep is not drawn again",
     "      + `:${t.kept ? 1 : 0}:${t.seq ?? ''}`\n",
     "      + `:${t.seq ?? ''}`\n"),

    ("dismissing opens the row too",
     "        // The row itself opens what the agent said; dismissing is not that.\n        e.stopPropagation();\n",
     ""),

    ("a dismissed row stays until the next panels",
     "    _lastBgTasks = _lastBgTasks.filter(t => (t.task_id || '') !== msg.task_id);\n",
     ""),

    ("a dismissal can be sent twice",
     "    if (btn) btn.disabled = true;\n",
     ""),

    ("the hub is not asked",
     "    Util.postJSON('/api/bg/dismiss', body).then(res => {\n",
     "    Util.postJSON('/api/bg/nothing', body).then(res => {\n"),

    ("a dismissal the hub refused cannot be tried again",
     "      } else if (!res || !res.ok) {\n        if (btn) btn.disabled = false;\n",
     "      } else if (!res || !res.ok) {\n"),
]

BGKEPT_PAGE_MUTATIONS = [
    ("a row dismissed in another tab stays in this one",
     "    if (type === 'bg_agent_dismissed') {\n      Panels.agentDismissed(msg);\n      return;\n    }\n",
     ""),
]

# Every finished row of the background panel dismissed at once: the rows the
# tab showed, each by task and seq, never a running one.
BGDISMISS_TOOLS_MUTATIONS = [
    ("a row that ended again since is dismissed",
     "    entry = state.completed_panel_bg.get(task_id)\n    if entry is None or (seq is not None and entry.get(\"seq\") != seq):\n",
     "    entry = state.completed_panel_bg.get(task_id)\n    if entry is None:\n"),

    ("a row named with its seq is never dismissed",
     "    entry = state.completed_panel_bg.get(task_id)\n    if entry is None or (seq is not None and entry.get(\"seq\") != seq):\n",
     "    entry = state.completed_panel_bg.get(task_id)\n    if entry is None or seq is not None:\n"),
]

BGDISMISS_BRIDGE_MUTATIONS = [
    ("the panels are sent though nothing went",
     "        if gone:\n            await self._broadcast_panels()\n",
     "        await self._broadcast_panels()\n"),

    ("only the first row named goes",
     "        gone = [(task_id, agent) for task_id, seq in rows\n",
     "        gone = [(task_id, agent) for task_id, seq in list(rows)[:1]\n"),

    ("how many went is not said",
     "        return len(gone)\n",
     "        return 0\n"),

    ("the panels go before the tabs are told which rows went",
     "        for task_id, agent in gone:\n            await self.broadcast({\"type\": \"bg_agent_dismissed\",\n                                  \"task_id\": task_id, \"agent\": agent})\n        if gone:\n            await self._broadcast_panels()\n",
     "        if gone:\n            await self._broadcast_panels()\n        for task_id, agent in gone:\n            await self.broadcast({\"type\": \"bg_agent_dismissed\",\n                                  \"task_id\": task_id, \"agent\": agent})\n"),
]

BGDISMISS_SERVER_MUTATIONS = [
    ("a request without rows is taken",
     "    if not isinstance(rows, list):\n        return {\"ok\": False, \"error\": \"rows required\"}\n",
     "    if False:\n        return {\"ok\": False, \"error\": \"rows required\"}\n"),

    ("a hub not ready is asked anyway",
     "        return {\"ok\": False, \"error\": \"not ready\"}\n    rows = body.get(\"rows\")\n",
     "        pass\n    rows = body.get(\"rows\")\n"),

    ("a task id is passed on with its spaces",
     "    named = [(row[\"task_id\"].strip(), _sent_int(row.get(\"seq\"))) for row in rows\n",
     "    named = [(row[\"task_id\"], _sent_int(row.get(\"seq\"))) for row in rows\n"),

    ("a blank task id is passed on",
     "             and row[\"task_id\"].strip()]\n",
     "             ]\n"),

    ("the rows go without their seq",
     "    named = [(row[\"task_id\"].strip(), _sent_int(row.get(\"seq\"))) for row in rows\n",
     "    named = [(row[\"task_id\"].strip(), None) for row in rows\n"),

    ("how many went is not said",
     "    return {\"ok\": True, \"dismissed\": await br.dismiss_bg_rows(named)}\n",
     "    await br.dismiss_bg_rows(named)\n    return {\"ok\": True, \"dismissed\": 0}\n"),

    ("a seq that is no number is passed on",
     "    return value if isinstance(value, int) and not isinstance(value, bool) else None\n",
     "    return value\n"),

    ("true is taken for seq 1",
     "    return value if isinstance(value, int) and not isinstance(value, bool) else None\n",
     "    return value if isinstance(value, int) else None\n"),

    ("the ✕ drops its seq",
     "    rows = [(task_id, _sent_int(body.get(\"seq\")))]\n",
     "    rows = [(task_id, None)]\n"),
]

BGDISMISS_PAGE_MUTATIONS = [
    ("the page does not tell the panel what the hub hears",
     "      Panels.hubHears(_hubHears);\n      _sendVisibility();",
     "      _sendVisibility();"),
]

BGDISMISS_PANEL_MUTATIONS = [
    ("the hub's word comes and the panel does not offer it",
     "    _offerDismissAll(_lastBgTasks.some(t => t.status !== 'running'));\n",
     ""),

    ("a task that ended again is not drawn again",
     "      + `:${t.kept ? 1 : 0}:${t.seq ?? ''}`\n",
     "      + `:${t.kept ? 1 : 0}`\n"),

    ("it is offered to a hub that cannot take it",
     "    const hide = !(any && _hubDismissesAll);\n",
     "    const hide = !any;\n"),

    ("it is offered with nothing finished",
     "    const hide = !(any && _hubDismissesAll);\n",
     "    const hide = !_hubDismissesAll;\n"),

    ("it is not offered again when the rows change",
     "    _offerDismissAll(running.length < tasks.length);\n",
     ""),

    ("a running row is sent",
     "      .filter(t => t.status !== 'running' && t.task_id)\n",
     "      .filter(t => t.task_id)\n"),

    ("the rows go without their seq",
     "      .map(t => ({ task_id: t.task_id, seq: typeof t.seq === 'number' ? t.seq : null }));\n",
     "      .map(t => ({ task_id: t.task_id, seq: null }));\n"),

    ("offered again, it is still disabled",
     "    if (hide && elBgDismissAllBtn.disabled) elBgDismissAllBtn.disabled = false;\n",
     ""),

    ("its clicks fold the panel",
     "    box.addEventListener('click', (e) => e.stopPropagation());\n",
     ""),

    ("it sits after the count, out of line with the others",
     "    elBgCount.parentNode.insertBefore(box, elBgCount);\n",
     "    elBgCount.parentNode.insertBefore(box, elBgCount.nextSibling);\n"),

    ("the hub's word is not read",
     "    _hubDismissesAll = hears.includes('dismiss-finished');\n",
     "    _hubDismissesAll = false;\n"),

    ("any hub is taken to take it",
     "    _hubDismissesAll = hears.includes('dismiss-finished');\n",
     "    _hubDismissesAll = true;\n"),

    ("the hub is not asked",
     "    Util.postJSON('/api/bg/dismiss-finished', body).then(res => {\n",
     "    Util.postJSON('/api/bg/nothing', body).then(res => {\n"),

    ("it can be sent twice",
     "    btn.disabled = true;\n    const body = { rows, rid: _rid() };\n",
     "    const body = { rows, rid: _rid() };\n"),

    ("it stays disabled once the hub has answered",
     "    Util.postJSON('/api/bg/dismiss-finished', body).then(res => {\n      btn.disabled = false;\n",
     "    Util.postJSON('/api/bg/dismiss-finished', body).then(res => {\n"),

    ("it stays disabled after a failed request",
     "      console.error('bg dismiss-finished error:', err);\n      btn.disabled = false;\n",
     "      console.error('bg dismiss-finished error:', err);\n"),

    ("the ✕ sends no seq",
     "    const body = { task_id: tid, seq, rid: _rid() };\n",
     "    const body = { task_id: tid, rid: _rid() };\n"),
]

# A session's own model, effort and thinking: given by its launch or its
# commands, kept by its id, merged back before its CLI starts.
OWNSETTINGS_STATE_MUTATIONS = [
    ("model auto is kept as a model id",
     "        state.model = None if value == \"auto\" else value\n",
     "        state.model = value\n"),

    ("effort auto is kept as a level",
     "        state.effort = None if value == \"auto\" else value\n",
     "        state.effort = value\n"),

    ("thinking is given whatever it is said to be",
     "    elif name == \"thinking\" and value in (\"on\", \"off\"):\n",
     "    elif name == \"thinking\":\n"),

    ("anything at all is given",
     "        raise ValueError(f\"{name}={value!r} is no setting of a session's own\")\n",
     "        return\n"),

    ("a setting given is not the session's own",
     "    state.given_settings.add(name)\n",
     ""),

    ("what the hub gives is the session's own",
     "    if \"model\" in given:\n",
     "    if True:\n"),

    ("thinking off is said to be on",
     "        out[\"thinking\"] = \"on\" if getattr(state, \"thinking_enabled\", True) else \"off\"\n",
     "        out[\"thinking\"] = \"on\"\n"),

    ("a command writes the record before the merge",
     "    return sid if sid and getattr(state, \"_settings_merged\", None) == sid else None\n",
     "    return sid\n"),

    ("a bell set given is not rung on",
     "        state.bell_events = parse_bell_events(value)\n",
     "        pass\n"),

    ("a blank bell set is given, and rings the defaults",
     "    elif name == \"bell_on\" and isinstance(value, str) and value.strip():\n",
     "    elif name == \"bell_on\":\n"),

    ("the bell set a session was given is not its own",
     "    if \"bell_on\" in given:\n",
     "    if False:\n"),

    ("the bell set a session was given is said as none",
     "        out[\"bell_on\"] = bell_spec(getattr(state, \"bell_events\", set()))\n",
     "        out[\"bell_on\"] = \"none\"\n"),
]

OWNSETTINGS_SESSION_MUTATIONS = [
    ("a blank model is read",
     "           if isinstance(rec.get(name), str) and rec[name].strip()}\n",
     "           if isinstance(rec.get(name), str)}\n"),

    ("thinking is read whatever it says",
     "    if rec.get(\"thinking\") in (\"on\", \"off\"):\n",
     "    if \"thinking\" in rec:\n"),

    ("nothing is kept",
     "    _save_session_record(\"settings\", session_id, dict(settings), config_dir)\n",
     "    pass\n"),

    ("a setting is kept before the merge",
     "    sid = settings_merged_for(state)\n    if sid:\n        save_session_settings(",
     "    sid = getattr(state, \"session_id\", None)\n    if sid:\n        save_session_settings("),

    ("an /autocompact is kept before the merge",
     "    sid = settings_merged_for(state)\n    if sid:\n        save_session_compaction(",
     "    sid = getattr(state, \"session_id\", None)\n    if sid:\n        save_session_compaction("),

    ("a kept bell set is not read back",
     "    out = {name: rec[name].strip() for name in (\"model\", \"effort\", \"bell_on\")\n",
     "    out = {name: rec[name].strip() for name in (\"model\", \"effort\")\n"),
]

OWNSETTINGS_SERVER_MUTATIONS = [
    ("what was kept is not read",
     "                load_session_settings(sid, config_dir))\n",
     "                {})\n"),

    ("the merge does not keep them, nor what was given while it read",
     "        if own_settings(st) != kept_s:\n            save_session_settings(sid, own_settings(st), config_dir)\n",
     ""),

    ("what was kept is not applied",
     "                give_setting(st, name, value)\n        st._settings_merged = sid\n",
     "                pass\n        st._settings_merged = sid\n"),

    ("what was kept overrides what was given while it was read",
     "            if name not in st.given_settings:\n",
     "            if True:\n"),

    ("the merge never says it is done",
     "        st._settings_merged = sid\n",
     ""),

    ("a kept compaction overrides an /autocompact made while it was read",
     "        if kept_c[1] is not None and getattr(st, \"_auto_compact\", None) is None:\n",
     "        if kept_c[1] is not None:\n"),

    ("an /autocompact made while the record was read is not kept",
     "        if own_compaction(st) != kept_c:\n            save_session_compaction(sid, *own_compaction(st), config_dir)\n",
     ""),

    ("the record is merged again on every turn",
     "    if getattr(st, \"_settings_sid\", None) == sid:\n        return\n",
     ""),

    ("what a launch gives a new runtime is not its own",
     "            give_setting(st, name, value)\n    rt = SessionRuntime(config=cfg, state=st)\n",
     "            pass\n    rt = SessionRuntime(config=cfg, state=st)\n"),

    ("a launch's thinking of any word is given",
     "        if value and (name != \"thinking\" or value in (\"on\", \"off\")):\n",
     "        if value:\n"),

    ("the hub's launch gives its session nothing of its own",
     "    if getattr(cfg, \"take_over\", False):\n        return\n",
     "    if True:\n        return\n"),

    ("a restart's replacement takes the launch's as the resumed session's own",
     "    if getattr(cfg, \"take_over\", False):\n        return\n",
     "    if False:\n        return\n"),

    ("another session in the hub's tab takes the launch's as its own",
     "    if _picker_mode:\n        _launch_settings_to_state(config, state)\n",
     "    _launch_settings_to_state(config, state)\n"),

    ("a launch onto an open session reconnects it though nothing changed",
     "            need_reconnect = (ex_st.model, ex_st.effort, ex_st.thinking_enabled) != before\n",
     "            need_reconnect = True\n"),

    ("a launch onto an open session is not kept",
     "            keep_own_settings(ex_st, ex_dir)\n",
     ""),

    ("a merge that failed is never tried again",
     "            if getattr(st, \"_settings_sid\", None) == sid:\n                st._settings_sid = None\n",
     "            if False:\n                st._settings_sid = None\n"),

    ("what an old limit record says the session ran on is not run on",
     "            put_setting(st, name, value)\n",
     "            pass\n"),

    ("what an old limit record says is made the session's own",
     "            put_setting(st, name, value)\n",
     "            give_setting(st, name, value)\n"),

    ("what an old limit record says is put on whatever it says",
     "        if name in OWN_SETTINGS and value and (name != \"thinking\" or value in (\"on\", \"off\")):\n",
     "        if value:\n"),

    ("a launch that joins a hub drops --no-thinking",
     "        \"thinking\": \"off\" if cfg.no_thinking else None,\n",
     "        \"thinking\": None,\n"),

    ("--no-thinking does not go on the wire",
     "        \"thinking\": thinking,\n",
     ""),

    ("a launch's thinking of any word is taken",
     "    thinking = body.get(\"thinking\") if body.get(\"thinking\") in (\"on\", \"off\") else None\n",
     "    thinking = body.get(\"thinking\")\n"),

    ("the session a launch opens does not get its thinking",
     "                                   model=model, effort=effort, thinking=thinking,\n",
     "                                   model=model, effort=effort,\n"),

    ("a session open already does not get a launch's thinking",
     "                 ((\"model\", model), (\"effort\", effort), (\"thinking\", thinking),\n                  (\"bell_on\", bell_on)) if value}\n",
     "                 ((\"model\", model), (\"effort\", effort),\n                  (\"bell_on\", bell_on)) if value}\n"),

    ("a session open already does not get a launch's bell",
     "                 ((\"model\", model), (\"effort\", effort), (\"thinking\", thinking),\n                  (\"bell_on\", bell_on)) if value}\n",
     "                 ((\"model\", model), (\"effort\", effort), (\"thinking\", thinking),\n                  ) if value}\n"),

    ("the session a launch opens does not get its bell as its own",
     "    for name, value in ((\"model\", model), (\"effort\", effort), (\"thinking\", thinking),\n                        (\"bell_on\", bell_on)):\n",
     "    for name, value in ((\"model\", model), (\"effort\", effort), (\"thinking\", thinking),\n                        ):\n"),

    ("the hub's launch does not give its session its --bell",
     "                        (\"bell_on\", cfg.bell_on if cfg.bell_on_given else None)):\n",
     "                        (\"bell_on\", None)):\n"),

    ("the hub's launch gives its session the default bell as its own",
     "                        (\"bell_on\", cfg.bell_on if cfg.bell_on_given else None)):\n",
     "                        (\"bell_on\", cfg.bell_on)):\n"),

    ("a launch that joins a hub hands over the default bell, over the session's own",
     "        \"bell_on\": cfg.bell_on if cfg.bell_on_given else None,\n",
     "        \"bell_on\": cfg.bell_on,\n"),
]

OWNSETTINGS_BRIDGE_MUTATIONS = [
    ("a setting is not kept",
     "        give_setting(self.state, kind, payload)\n        self._keep_own_settings()\n",
     "        give_setting(self.state, kind, payload)\n"),

    ("/thinking toggle is taken as a word",
     "        if kind == \"thinking\" and payload not in (\"on\", \"off\"):\n",
     "        if False:\n"),

    ("/thinking toggle turns it on",
     "            payload = \"off\" if self.state.thinking_enabled else \"on\"\n",
     "            payload = \"on\"\n"),

    ("a refused model is let go of but not in the record",
     "        give_setting(st, \"model\", \"auto\")\n        self._keep_own_settings()\n",
     "        give_setting(st, \"model\", \"auto\")\n"),

    ("a refused effort is let go of but not in the record",
     "            give_setting(self.state, \"effort\", \"auto\")\n            self._keep_own_settings()\n",
     "            give_setting(self.state, \"effort\", \"auto\")\n"),

    ("the CLI starts before the session's kept settings are known",
     "        if target and self.sync_settings is not None:\n",
     "        if False:\n"),
]

# /bell makes the session's own bell set, kept by its id (ownsettings).
OWNSETTINGS_CMD_MUTATIONS = [
    ("/bell's set is not the session's own",
     "        give_setting(state, \"bell_on\", bell_spec(after))\n",
     "        state.bell_events = after\n"),

    ("/bell's set is not kept by the session's id",
     "        keep_own_settings(state, getattr(config, \"config_dir\", None))\n    added = sorted(after - before)\n",
     "    added = sorted(after - before)\n"),

    ("a /bell that names nothing it knows is kept as the session's own",
     "    if named:\n",
     "    if True:\n"),

    ("a /bell +x of an unknown x is taken for a choice",
     "            named = len(invalid) < len(tokens)\n",
     "            named = True\n"),

    ("/bell rings as before, whatever it was told",
     "    if named:\n        give_setting(state, \"bell_on\", bell_spec(after))\n",
     "    if False:\n        give_setting(state, \"bell_on\", bell_spec(after))\n"),
]

OWNSETTINGS_CONFIG_MUTATIONS = [
    ("a bell set of no event is said as nothing",
     "    return \" \".join(sorted(events)) or \"none\"\n",
     "    return \" \".join(sorted(events))\n"),

    ("a --bell given is taken for the default",
     "        bell_on_given=isinstance(args.bell_on, list),\n",
     "        bell_on_given=False,\n"),

    ("the default --bell is taken for one given",
     "        bell_on_given=isinstance(args.bell_on, list),\n",
     "        bell_on_given=True,\n"),
]

# "dismiss finished" asks first, on the button itself: no threshold, no timer.
DISMISSCONFIRM_PANEL_MUTATIONS = [
    ("the question counts rows by task alone, so an ending since goes unnoticed",
     "    return rows.map(r => `${r.task_id}:${r.seq}`).join('|');\n",
     "    return rows.map(r => r.task_id).join('|');\n"),

    ("the row's question does not say what would be lost",
     "    if (what === 'row') return `Dismiss?${unread ? ' ' + unread : ''}`;\n",
     "    if (what === 'row') return 'Dismiss?';\n"),

    ("the question does not say what would be lost",
     "    return `Dismiss ${rows.length} finished?${unread ? ' ' + unread : ''}`;\n",
     "    return `Dismiss ${rows.length} finished?`;\n"),

    ("the question does not say how many it would dismiss",
     "    return `Dismiss ${rows.length} finished?${unread ? ' ' + unread : ''}`;\n",
     "    return `Dismiss finished?${unread ? ' ' + unread : ''}`;\n"),

    ("the question does not say from how many agents",
     "        + (what === 'all' ? ` from ${_plural(lost.agents, 'agent')}` : '')\n",
     "        + ''\n"),

    ("No does not take the question back",
     "      () => _stopAsking(true));\n",
     "      () => {});\n"),

    ("the row's No does not take it back",
     "    q.querySelector('.bg-row-no').addEventListener('click', () => _stopAsking(true));\n",
     "    q.querySelector('.bg-row-no').addEventListener('click', () => {});\n"),

    ("Escape does not take the question back",
     "    if (e.key === 'Escape') _stopAsking(true);\n",
     "    if (false) _stopAsking(true);\n"),

    ("a click on the question itself takes it back",
     "    if (!el || !el.contains(e.target)) _stopAsking(false);\n",
     "    _stopAsking(false);\n"),

    ("a click elsewhere does not take the question back",
     "    document.addEventListener('pointerdown', _onPointerWhileAsking, true);\n",
     ""),

    ("the rows changing do not take the question back",
     "      if ((hide && _asking.what === 'all') || _rowsSig(rows) !== _asking.sig) {\n",
     "      if (hide && _asking.what === 'all') {\n"),

    ("an update that changes nothing takes the question back",
     "      if ((hide && _asking.what === 'all') || _rowsSig(rows) !== _asking.sig) {\n",
     "      if (true) {\n"),

    ("a control hidden asks its old question when it comes back",
     "      if ((hide && _asking.what === 'all') || _rowsSig(rows) !== _asking.sig) {\n",
     "      if (_rowsSig(rows) !== _asking.sig) {\n"),

    ("the keyboard is put on Yes",
     "    const no = _questionEl() && _questionEl().querySelector('.bg-ask-no');\n",
     "    const no = _questionEl() && _questionEl().querySelector('.bg-ask-yes');\n"),

    ("a dismissal does not wait for what was seen to be told",
     "    if (_tellsUnderWay) _seenTelling.then(fn);\n",
     "    if (false) _seenTelling.then(fn);\n"),

    ("a rebuild loses the row's question",
     "        ? (asked ? _rowQuestionHtml(tid) : _rowDismissHtml(tid))\n",
     "        ? _rowDismissHtml(tid)\n"),

    ("a rebuilt row's question does nothing",
     "      if (_questionEl()) { _wireRowQuestion(_asking.tid); _refreshQuestion(); }\n",
     "      if (_questionEl()) { _refreshQuestion(); }\n"),

    ("dismissing them all never asks",
     "      if (!lost || lost.texts > 0 || _rowsSig(rows) !== clicked) {\n",
     "      if (false) {\n"),

    ("dismissing them all asks though nothing is unseen",
     "      if (!lost || lost.texts > 0 || _rowsSig(rows) !== clicked) {\n",
     "      if (true) {\n"),

    ("a hub that does not say what was seen is not asked about",
     "      if (!lost || lost.texts > 0 || _rowsSig(rows) !== clicked) {\n",
     "      if ((lost && lost.texts > 0) || _rowsSig(rows) !== clicked) {\n"),

    ("rows that changed since the click go without asking",
     "      if (!lost || lost.texts > 0 || _rowsSig(rows) !== clicked) {\n",
     "      if (!lost || lost.texts > 0) {\n"),

    ("a row with unseen texts goes without asking",
     "      if ((lost && lost.texts > 0) || _seqOf(tid) !== clicked) {\n",
     "      if (_seqOf(tid) !== clicked) {\n"),

    ("a row that ended again since the click goes without asking",
     "      if ((lost && lost.texts > 0) || _seqOf(tid) !== clicked) {\n",
     "      if (lost && lost.texts > 0) {\n"),

    ("dismissing them all is never sent confirmed",
     "    const body = { rows, rid: _rid() };\n    if (_hubKeepsSeen) body.confirmed = confirmed;\n",
     "    const body = { rows, rid: _rid() };\n    if (_hubKeepsSeen) body.confirmed = false;\n"),

    ("a row is never sent confirmed",
     "    const body = { task_id: tid, seq, rid: _rid() };\n    if (_hubKeepsSeen) body.confirmed = confirmed;\n",
     "    const body = { task_id: tid, seq, rid: _rid() };\n    if (_hubKeepsSeen) body.confirmed = false;\n"),

    ("a hub that does not keep what was seen is told it is confirmed",
     "    const body = { rows, rid: _rid() };\n    if (_hubKeepsSeen) body.confirmed = confirmed;\n",
     "    const body = { rows, rid: _rid() };\n    body.confirmed = confirmed;\n"),

    ("the hub's refusal of them all is not asked about",
     "      if (res && res.error === 'unseen') {\n        _ask('all', null,",
     "      if (false) {\n        _ask('all', null,"),

    ("the hub's refusal of a row is not asked about",
     "      if (res && res.error === 'unseen') {\n        if (btn) btn.disabled = false;\n",
     "      if (false) {\n        if (btn) btn.disabled = false;\n"),

    ("the hub's count is said after the rows say otherwise",
     "        _asking.hubLost = null;\n        _refreshQuestion();\n",
     "        _refreshQuestion();\n"),

    ("what is read meanwhile does not change what it says",
     "        _asking.hubLost = null;\n        _refreshQuestion();\n",
     "        _asking.hubLost = null;\n"),

    ("the hub's count is never said",
     "    const lost = _asking.hubLost || _unseenIn(tids);\n",
     "    const lost = _unseenIn(tids);\n"),

    ("the second click of a double click answers Yes",
     "      if (e.detail > 1) return;\n      _answerYes();\n    });\n    box.querySelector",
     "      _answerYes();\n    });\n    box.querySelector"),

    ("the second click of a double click on a row's question answers Yes",
     "      if (e.detail > 1) return;\n      _answerYes();\n    });\n    q.querySelector",
     "      _answerYes();\n    });\n    q.querySelector"),

    ("the question stays after Yes",
     "    if (!asked) return;\n    _stopAsking(true);\n",
     "    if (!asked) return;\n"),
]

# A tool call's or task's number is not the stream's seq (session_runtime).
TASKSEQ_TOOLS_MUTATIONS = [
    ("a tool call's number goes as the stream's, which numbers it over",
     "        \"type\": \"tool_use\",\n        \"tool_seq\": seq,\n",
     "        \"type\": \"tool_use\",\n        \"seq\": seq,\n"),

    ("a tool result's number goes as the stream's",
     "        \"type\": \"tool_result\",\n        \"tool_seq\": seq,\n",
     "        \"type\": \"tool_result\",\n        \"seq\": seq,\n"),
]

TASKSEQ_BRIDGE_MUTATIONS = [
    ("a finished task's number goes as the stream's",
     "            \"task_seq\": (entry or {}).get(\"seq\"),\n",
     "            \"seq\": (entry or {}).get(\"seq\"),\n"),

    ("a started task's number goes as the stream's",
     "                \"task_seq\": seq,\n",
     "                \"seq\": seq,\n"),
]

SEEN_PANEL_MUTATIONS = [
    ("out of sight is seen",
     "    if (document.visibilityState !== 'visible' || !el.isConnected) return;\n",
     "    if (!el.isConnected) return;\n"),

    ("back in sight, nothing on screen is seen",
     "    for (const el of _inSight) _noteSeen(el);\n",
     ""),

    ("going off screen is not noted",
     "            _inSight.delete(e.target);\n",
     ""),

    ("a new latest on a line on screen is not seen",
     "    if (_inSight.has(el)) _noteSeen(el);\n",
     ""),

    ("the line's latest sees every text before it",
     "        _markSeen(el.dataset.agent, rec.last.k);\n",
     "        for (let i = 1; i <= rec.last.k; i++) _markSeen(el.dataset.agent, i);\n"),

    ("a list's items are not watched",
     "    log.querySelectorAll('.agent-said-item').forEach(_observe);\n",
     ""),

    ("what was told is told again",
     "    if (!_hubKeepsSeen || !rec || !Number.isInteger(k) || _covered(rec.seen, k)) return;\n",
     "    if (!_hubKeepsSeen || !rec || !Number.isInteger(k)) return;\n"),

    ("a hub that does not keep it is told",
     "    if (!_hubKeepsSeen || !rec || !Number.isInteger(k) || _covered(rec.seen, k)) return;\n",
     "    if (!rec || !Number.isInteger(k) || _covered(rec.seen, k)) return;\n"),

    ("the hub's answer does not update the rows",
     "          t.unseen = res.unseen[t.tool_use_id];\n",
     ""),

    ("seen texts side by side are told apart",
     "      if (last && lo <= last[1] + 1) last[1] = Math.max(last[1], hi);\n",
     "      if (false) last[1] = Math.max(last[1], hi);\n"),

    ("the hub's word on what was seen is not read",
     "    _hubKeepsSeen = hears.includes('seen');\n",
     "    _hubKeepsSeen = false;\n"),

    ("the hub's word on loading texts is not read",
     "    _hubLoadsTexts = hears.includes('agent-texts');\n",
     "    _hubLoadsTexts = false;\n"),

    ("a hidden line is seen",
     "      if (!el.hidden && rec && rec.last && typeof rec.last.k === 'number'\n",
     "      if (rec && rec.last && typeof rec.last.k === 'number'\n"),

    ("a line cut short is taken for the text seen",
     "          && !rec.last.cut) {\n",
     "          ) {\n"),

    ("what the hub did not take is lost",
     "      if (!res || !res.ok) { again(); return; }\n",
     "      if (!res || !res.ok) { return; }\n"),

    ("what failed to be told is not told before a dismissal",
     "    if (_tellQueued || _seenToTell.size) _tellSeen();\n",
     "    if (_tellQueued) _tellSeen();\n"),
]

PAGER_MUTATIONS = [
    ("an earlier page is asked for without where to read from",
     "      if (this.cursor !== null) body.cursor = this.cursor;\n",
     ""),

    ("an earlier page goes after the texts held",
     "        this.items = got.filter(i => i.n < first).concat(this.items);\n",
     "        this.items = this.items.concat(got.filter(i => i.n < first));\n"),

    ("a text added while the page came is lost",
     "        this.items = got.concat(this.items.filter(i => i.n > newest));\n",
     "        this.items = got;\n"),

    ("a text added while the page came is doubled",
     "        this.items = got.concat(this.items.filter(i => i.n > newest));\n",
     "        this.items = got.concat(this.items);\n"),

    ("earlier texts are never offered",
     "      this.more = !!page.more;\n"
     "      this.cursor = typeof page.cursor === 'number' ? page.cursor : null;\n"
     "      this.onChange(",
     "      this.more = false;\n"
     "      this.cursor = typeof page.cursor === 'number' ? page.cursor : null;\n"
     "      this.onChange("),

    ("a page that could not be had is not said",
     "        this.failed = true;\n        this.onChange(this, 'failed', page);\n",
     "        this.onChange(this, 'failed', page);\n"),

    ("a whole text is not put in place",
     "        item.text = res.text;\n",
     ""),

    ("an earlier page asks for the newest",
     "    if (earlier && this.items.length) {\n",
     "    if (false) {\n"),

    ("a text is taken twice",
     "    if (last && item.n <= last.n) return false;\n",
     ""),
]

TEXTSTORE_MUTATIONS = [
    ("a page is read from the end whatever its cursor",
     "            end = cursor\n",
     "            pass\n"),

    ("a cursor anywhere is used",
     "                    and 0 <= cursor < size and _at_line_start(f, cursor)):\n",
     "                    and 0 <= cursor < size):\n"),

    ("a page goes on past its budget",
     "                if items and used + len(text) > budget:\n",
     "                if False:\n"),

    ("a long text leaves its page empty",
     "                if items and used + len(text) > budget:\n",
     "                if used + len(text) > budget:\n"),

    ("a long text is not cut",
     "                cut = max(0, len(text) - budget)\n",
     "                cut = 0\n"),

    ("earlier texts are not said to be there",
     "                    more = True\n",
     "                    pass\n"),

    ("a page comes newest first",
     "        items.reverse()\n",
     ""),

    ("the cursor is not where the oldest given starts",
     "                used += len(text) - cut\n                oldest = start\n",
     "                used += len(text) - cut\n"),

    ("a key names a path outside its directory",
     "    return re.sub(r\"[^A-Za-z0-9_-]\", \"_\", word) or \"_\"\n",
     "    return word\n"),

    ("a kind is not dropped",
     "        shutil.rmtree(self.directory / _name(kind), ignore_errors=True)\n",
     "        pass\n"),

    ("a key is not dropped",
     "        _queue(store.drop_now, kind, key)\n",
     "        pass\n"),

    ("a line across a chunk's end is broken",
     "        cut = buf.rfind(b\"\\n\", 0, len(buf) - 1)\n",
     "        cut = buf.rfind(b\"\\n\", 0, len(buf) - 1) if pos == 0 else buf.find(b\"\\n\")\n"),

    ("a closed store writes all the same",
     "        if self.closed:\n            return\n        if isinstance(line.get(\"text\"), str):",
     "        if isinstance(line.get(\"text\"), str):"),

    ("a store dropped whole stays open",
     "        store.closed = True\n",
     ""),

    ("a hub's directories are named for its pid alone",
     "    return f\"{os.getpid()}-{int(psutil.Process().create_time())}\"\n",
     "    return f\"{os.getpid()}-0\"\n"),

    ("what is no hub's directory is deleted",
     "        if _running(path.name) is False:\n",
     "        if _running(path.name) is not True:\n"),

    ("a pid's directory is taken for its hub's whenever it started",
     "        return int(psutil.Process(int(pid)).create_time()) == int(start)\n",
     "        return True\n"),

    ("a line whose number is not first is no text",
     "    item = _parsed(raw)\n    return item[\"n\"] if item else None\n",
     "    return None\n"),
]

TEXTSTORE_SERVER_MUTATIONS = [
    ("any kind is given",
     "    known = _TEXT_KINDS.get(kind) if isinstance(kind, str) else None\n",
     "    known = _agent_texts_of\n"),

    ("a key not the session's is given",
     "    if about is None:\n        return {\"ok\": False, \"error\": \"not kept\"}\n",
     "    if False:\n        return {\"ok\": False, \"error\": \"not kept\"}\n"),

    ("a page does not say how many the agent said",
     "    return None if rec is None else {\"count\": rec[\"count\"]}\n",
     "    return None if rec is None else {}\n"),

    ("a dismissal is never refused",
     "    if body.get(\"confirmed\") is not False:\n        return None\n",
     "    if True:\n        return None\n"),

    ("a page from before this is refused",
     "    if body.get(\"confirmed\") is not False:\n        return None\n",
     "    if body.get(\"confirmed\") is True:\n        return None\n"),

    ("a dismissal is refused though nothing is unseen",
     "    if not texts:\n        return None\n",
     "    if False:\n        return None\n"),

    ("the ✕ is not refused",
     "    unread = _unread_refusal(st, rows, body)\n",
     "    unread = None\n"),

    ("dismissing them all is not refused",
     "    unread = _unread_refusal(st, named, body)\n",
     "    unread = None\n"),

    ("the hub does not say it gives agent texts",
     "HUB_HEARS = [\"visibility\", \"leaving\", \"dismiss-finished\", \"agent-texts\", \"seen\"]\n",
     "HUB_HEARS = [\"visibility\", \"leaving\", \"dismiss-finished\", \"seen\"]\n"),

    ("the hub does not say it keeps what was seen",
     "HUB_HEARS = [\"visibility\", \"leaving\", \"dismiss-finished\", \"agent-texts\", \"seen\"]\n",
     "HUB_HEARS = [\"visibility\", \"leaving\", \"dismiss-finished\", \"agent-texts\"]\n"),

    ("a seen report that is no dict throws",
     "    if not isinstance(seen, dict):\n        return {\"ok\": False, \"error\": \"seen required\"}\n",
     ""),

    ("a runtime torn down leaves its texts on disk",
     "    text_store.drop_all(rt.state)\n",
     ""),

    ("the hub's tab moving to another session leaves the last one's texts",
     "    text_store.drop_all(state)\n    state = init_state_from_config(config)\n",
     "    state = init_state_from_config(config)\n"),

    ("the hub's start leaves the texts of hubs gone",
     "    asyncio.create_task(_after_the_old_hub(lambda: asyncio.to_thread(text_store.clean_stale)),\n"
     "                        name=\"text-store-clean\")\n",
     ""),

    ("what a tab saw is not marked",
     "            mark_agent_seen(st, agent, ranges)\n",
     ""),
]

# A tool call's record keeps the output file its result states, not the result.
KEPTRESULTS_TOOLS_MUTATIONS = [
    ("the history keeps every result whole",
     "            h[\"stated_output\"] = stated_output_path(result_text)\n",
     "            h[\"stated_output\"] = result_text\n"),
]

KEPTRESULTS_BRIDGE_MUTATIONS = [
    ("an agent's command keeps its result whole",
     "                        rec[\"stated_output\"] = stated_output_path(result)\n",
     "                        rec[\"stated_output\"] = result\n"),
]

# How long a finished tool stays on its panel: PANEL_GRACE_S from its start.
PANELGRACE_MUTATIONS = [
    ("a completed tool is not shown finished at all",
     "    if active and not active.get(\"parent_id\"):\n        state.completed_panel_tools[tool_use_id] = {\n",
     "    if False:\n        state.completed_panel_tools[tool_use_id] = {\n"),

    ("a tool an agent ran is shown finished on the panel",
     "    if active and not active.get(\"parent_id\"):\n        state.completed_panel_tools[tool_use_id] = {\n",
     "    if active:\n        state.completed_panel_tools[tool_use_id] = {\n"),

    ("a completed tool's grace runs from its end",
     "            \"grace_end\": active[\"started_at\"] + PANEL_GRACE_S,\n",
     "            \"grace_end\": time.monotonic() + PANEL_GRACE_S,\n"),
]

# A tool's output too long to send with its line is kept on the hub and read
# when its block is opened.  tests/test_kept_results.py,
# tests/kept_results.test.js.
LAZYRESULTS_TOOLS_MUTATIONS = [
    ("a long result is sent whole",
     "    if len(text) <= RESULT_SENT_CHARS:\n        return {\"content\": text}\n",
     "    if True:\n        return {\"content\": text}\n"),

    ("a result as long as the bound is kept",
     "    if len(text) <= RESULT_SENT_CHARS:\n        return {\"content\": text}\n",
     "    if len(text) < RESULT_SENT_CHARS:\n        return {\"content\": text}\n"),

    ("a kept result is sent whole as well",
     "    return {\"content\": kept_note(len(text)), \"kept\": len(text)}\n",
     "    return {\"content\": text, \"kept\": len(text)}\n"),

    ("a kept result's line does not say so",
     "    return {\"content\": kept_note(len(text)), \"kept\": len(text)}\n",
     "    return {\"content\": kept_note(len(text))}\n"),

    ("a long result is kept nowhere",
     "        text_store.put(state, text_store.TOOL_RESULTS, tool_use_id, text)\n",
     "        pass\n"),

    ("a kept result's size is what was sent",
     "        \"size_hint\": humanize_size(text),\n",
     "        \"size_hint\": humanize_size(sent[\"content\"]),\n"),

    ("what only repeats the command is the headline",
     "             \"output\": output if output and output != command else None}\n",
     "             \"output\": output}\n"),

    ("the headline is the output's though there is a summary",
     "    shown = texts[\"summary\"] or texts[\"output\"] or \"\"\n",
     "    shown = texts[\"output\"] or texts[\"summary\"] or \"\"\n"),

    ("the headline is not run together",
     "    line = \" \".join(shown.lstrip()[:TASK_HEADLINE_CHARS * 8].split())\n",
     "    line = shown[:TASK_HEADLINE_CHARS * 8]\n"),

    ("a long headline is not cut",
     "                     if len(line) > TASK_HEADLINE_CHARS else line)}\n",
     "                     if False else line)}\n"),

    ("a task's long output is sent whole",
     "        if text is None or len(text) <= RESULT_SENT_CHARS:\n",
     "        if True:\n"),

    ("each ending is kept under one key",
     "        key = key or f\"bg-{uuid.uuid4().hex[:16]}\"\n",
     "        key = \"bg-1\"\n"),

    ("a task's output and summary are kept as one",
     "        text_store.put(state, text_store.TASK_OUTPUTS, f\"{key}.{name}\", text)\n",
     "        text_store.put(state, text_store.TASK_OUTPUTS, key, text)\n"),

    ("a task's long output is kept nowhere",
     "        text_store.put(state, text_store.TASK_OUTPUTS, f\"{key}.{name}\", text)\n",
     "        pass\n"),

    ("how long a kept one is is not said",
     "        fields[f\"{name}_kept\"] = len(text)\n",
     ""),

    ("the key it is kept under is not said",
     "    if key:\n        fields[\"key\"] = key\n",
     ""),
]

# A tool call's long input fields are kept on the hub and read when its block
# is opened.  tests/test_kept_inputs.py.
KEPTINPUTS_TOOLS_MUTATIONS = [
    ("a long field is sent whole",
     "        if chars > INPUT_SENT_CHARS:\n",
     "        if False:\n"),

    ("a field as long as the bound is kept",
     "        if chars > INPUT_SENT_CHARS:\n",
     "        if chars >= INPUT_SENT_CHARS:\n"),

    ("a kept field is sent whole as well",
     "            sent[field_name] = kept_note(chars)\n",
     "            sent[field_name] = value\n"),

    ("a question's long input is kept",
     "    if not isinstance(inp, dict) or name == \"AskUserQuestion\":\n",
     "    if not isinstance(inp, dict):\n"),

    ("a field that is no string is never kept",
     "    return len(json.dumps(value, ensure_ascii=False, default=str))\n",
     "    return 0\n"),

    ("the document holds the whole input",
     "    return json.dumps({name: inp[name] for name in kept},\n",
     "    return json.dumps(inp,\n"),

    ("a long input is kept nowhere",
     "        text_store.put(state, text_store.TOOL_INPUTS, tool_use_id, kept_input(inp, kept))\n",
     "        pass\n"),

    ("the tab is not told what is kept",
     "        msg[\"input_kept\"] = kept\n",
     "        pass\n"),

    ("a header says not how long a command is",
     "                      command_chars=len(cmd), command_lines=len(cmd.split(\"\\n\")))\n",
     "                      command_chars=0, command_lines=len(cmd.split(\"\\n\")))\n"),

    ("a header miscounts a command's lines",
     "                      command_chars=len(cmd), command_lines=len(cmd.split(\"\\n\")))\n",
     "                      command_chars=len(cmd), command_lines=len(cmd.splitlines()))\n"),
]

KEPTINPUTS_HISTORY_MUTATIONS = [
    ("the history sends a long input whole",
     "                    sent, kept = sent_input(name, inp)\n",
     "                    sent, kept = inp, {}\n"),

    ("where it is is not said",
     "                        use[\"at\"] = at\n",
     "                        pass\n"),

    ("the tab is not told what is kept",
     "                        use[\"input_kept\"] = kept\n",
     "                        pass\n"),

    ("an input is read from the first block of its kind",
     "        if (isinstance(block, dict) and block.get(\"type\") == kind\n"
     "                and block.get(id_field) == tool_use_id):\n",
     "        if (isinstance(block, dict) and block.get(\"type\") == kind):\n"),

    ("an input is read back with a question's rules",
     "    _sent, kept = sent_input(block.get(\"name\", \"?\"), inp)\n",
     "    _sent, kept = sent_input(\"AskUserQuestion\", inp)\n"),
]

KEPTINPUTS_SERVER_MUTATIONS = [
    ("the history's inputs are taken for results",
     "            where = (state.history_inputs if m[\"type\"] == \"tool_use\"\n"
     "                     else state.history_results)\n",
     "            where = state.history_results\n"),

    ("an input is read from nowhere but the store",
     "    text_store.TOOL_INPUTS: functools.partial(_in_transcript, \"history_inputs\",\n                                              tool_input_text),\n",
     "    text_store.TOOL_INPUTS: lambda _st, _key: None,\n"),

    ("a tab may not ask for an input",
     "    text_store.TOOL_INPUTS: functools.partial(_in_transcript, \"history_inputs\",\n                                              tool_input_text),\n",
     ""),

    ("an input is looked for among the results",
     "    text_store.TOOL_INPUTS: functools.partial(_in_transcript, \"history_inputs\",\n",
     "    text_store.TOOL_INPUTS: functools.partial(_in_transcript, \"history_results\",\n"),
]

KEPTINPUTS_BRIDGE_MUTATIONS = [
    ("a long input the CLI sends is kept in a store not the session's",
     "                    ws_msg = format_tool_use_msg(\n"
     "                        state, name, inp, block.id, seq,\n",
     "                    ws_msg = format_tool_use_msg(\n"
     "                        State(), name, inp, block.id, seq,\n"),

    ("a long input in a turn is kept in a store not the session's",
     "                            ws_msg = format_tool_use_msg(\n"
     "                                state, name, inp, block.id, seq,\n",
     "                            ws_msg = format_tool_use_msg(\n"
     "                                State(), name, inp, block.id, seq,\n"),
]

# A relaunch keeps the auto-shutdown the launch chose, and says only that.
# tests/test_launch_flags.py.
LAUNCHFLAGS_MUTATIONS = [
    ("a detached child is always told to shut down with its tabs",
     "                      + ([\"--auto-shutdown\"] if cfg.auto_shutdown else [])\n",
     "                      + [\"--auto-shutdown\"]\n"),

    ("a detached child is never told to shut down with its tabs",
     "                      + ([\"--auto-shutdown\"] if cfg.auto_shutdown else [])\n",
     ""),

    ("a restart passes on both flags of an older child",
     "        if a == \"--auto-shutdown\":\n            i += 1\n            continue\n",
     ""),
    ("a restart forgets what --open turned on",
     "    if config is not None and config.auto_shutdown:\n        child.append(\"--auto-shutdown\")\n",
     ""),
]

# What a launch failure writes down keeps no external password.
# tests/test_launch_errors.py.
LAUNCHSECRET_MUTATIONS = [
    ("a launch failure writes the command line as it was",
     "    command, text = _shown_launch(sys.argv, message.strip() or \"Invalid command-line arguments.\")\n",
     "    command, text = \" \".join(sys.argv), (message.strip() or \"Invalid command-line arguments.\")\n"),

    ("a prefix of the flag is not taken for it",
     "    return \"passw\" in name or (len(name) > len(\"--external-\")\n                               and \"--external-password\".startswith(name))\n",
     "    return \"passw\" in name\n"),
    ("a mistyped flag is not taken for it",
     "    return \"passw\" in name or (len(name) > len(\"--external-\")\n",
     "    return (len(name) > len(\"--external-\")\n"),

    ("the flag with its value attached is written as it was",
     "                shown.append(f\"{flag}={_REDACTED}\")\n",
     "                shown.append(arg)\n"),

    ("what argparse said of the password is written as it was",
     "            text = text.replace(secret, _REDACTED)\n",
     "            pass\n"),
]

# Where the external password comes from: which of the two flags and two
# variables wins, the file made absolute, and both variables taken out of the
# environment every child inherits.  tests/test_external_password.py.
EXTPASS_CONFIG_MUTATIONS = [
    ("both flags may be given at once",
     "    password_flags = ap.add_mutually_exclusive_group()\n",
     "    password_flags = ap\n"),

    ("the flag no longer wins",
     "    if flag is not None:\n        return flag, None, None\n",
     ""),
    ("the file flag loses to the variable",
     "    if file_flag is None and env_value:\n",
     "    if env_value:\n"),
    ("a blank variable counts as given",
     "    if not (env_value or \"\").strip().strip(\"\\\"'\"):\n        env_value = None\n",
     ""),
    ("a variable of quotes alone is a password",
     "    if not (env_value or \"\").strip().strip(\"\\\"'\"):\n",
     "    if not (env_value or \"\").strip():\n"),
    ("the next hub is not told the variables disagreed",
     "    if file_flag is None and handed_problem:\n        return None, None, handed_problem\n",
     ""),
    ("the hand-off's conflict is left for every child to inherit",
     "    handed_problem = os.environ.pop(EXTERNAL_PASSWORD_PROBLEM_ENV, None)\n",
     "    handed_problem = os.environ.get(EXTERNAL_PASSWORD_PROBLEM_ENV)\n"),
    ("the file variable is never read",
     "    path = file_flag if file_flag is not None else env_file\n",
     '    path = file_flag if file_flag is not None else ""\n'),
    ("the file is kept as given, relative",
     "    return None, os.path.abspath(os.path.expanduser(path)), None\n",
     "    return None, path, None\n"),
    ("a file under ~ is looked for in a directory named ~",
     "    return None, os.path.abspath(os.path.expanduser(path)), None\n",
     "    return None, os.path.abspath(path), None\n"),
    ("both variables at once are taken, the value winning",
     "        if env_file:\n            return None, None, (\n",
     "        if False:\n            return None, None, (\n"),
    ("the variables' conflict never reaches the Config",
     "        external_password_problem=external_password_problem,\n",
     ""),

    ("the value is written in the Config's repr",
     "    external_password: str | None = field(default=None, repr=False)\n",
     "    external_password: str | None = None\n"),

    ("the password's variable is left for every child to inherit",
     "    env_value = os.environ.pop(EXTERNAL_PASSWORD_ENV, None)\n",
     "    env_value = os.environ.get(EXTERNAL_PASSWORD_ENV)\n"),
    ("the file's variable is left for every child to inherit",
     "    env_file = (os.environ.pop(EXTERNAL_PASSWORD_FILE_ENV, None) or \"\").strip().strip(\"\\\"'\")\n",
     "    env_file = (os.environ.get(EXTERNAL_PASSWORD_FILE_ENV) or \"\").strip().strip(\"\\\"'\")\n"),
    ("a switch's variable is left for every child to inherit",
     "    env = os.environ.pop(env_name, None)\n",
     "    env = os.environ.get(env_name)\n"),
    ("quotes around the variable's path are kept",
     "    env_file = (os.environ.pop(EXTERNAL_PASSWORD_FILE_ENV, None) or \"\").strip().strip(\"\\\"'\")\n",
     "    env_file = (os.environ.pop(EXTERNAL_PASSWORD_FILE_ENV, None) or \"\").strip()\n"),
]

# Reading the external password file, what is said of it, and handing the
# password to the next hub (--detach, ⟳ Restart) in its environment, never on
# its command line.  tests/test_external_password.py.
EXTPASS_SERVER_MUTATIONS = [
    ("the file is never read",
     "    if path:\n        return _read_password_file(path)\n",
     ""),
    ("an unreadable file opens up with an empty password",
     '        return None, (f"its password file {path} could not be read "\n',
     '        return "", (f"its password file {path} could not be read "\n'),
    ("the reason does not name the file",
     '        return None, (f"its password file {path} could not be read "\n',
     '        return None, (f"its password file could not be read "\n'),
    ("the newline after it is part of the password",
     '        password = data.decode("utf-16" if utf16 else "utf-8-sig").strip()\n',
     '        password = data.decode("utf-16" if utf16 else "utf-8-sig")\n'),
    ("a UTF-8 BOM is part of the password",
     '        password = data.decode("utf-16" if utf16 else "utf-8-sig").strip()\n',
     '        password = data.decode("utf-16" if utf16 else "utf-8").strip()\n'),
    ("UTF-16 is read as UTF-8",
     "    utf16 = data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)\n",
     "    utf16 = False\n"),
    ("a file that is not text stops the hub",
     "    except UnicodeDecodeError:\n"
     '        return None, (f"its password file {path} is not "\n',
     "    except ZeroDivisionError:\n"
     '        return None, (f"its password file {path} is not "\n'),
    ("a UTF-16 file that is not text is said not to be UTF-8",
     "                      f\"{'UTF-16' if utf16 else 'UTF-8'} text\")\n",
     '                      f"UTF-8 text")\n'),
    ("a pipe or a device is opened and read",
     "        if not stat.S_ISREG(os.stat(path).st_mode):\n"
     "            return None, f\"its password file {path} is not a regular file\"\n",
     "        if False:\n"
     "            return None, f\"its password file {path} is not a regular file\"\n"),
    ("a file of any length is a password",
     "    if len(data) > _PASSWORD_FILE_MAX:\n",
     "    if False:\n"),
    ("an empty file is an empty password",
     "    if not password:\n"
     '        return None, f"its password file {path} is empty"\n',
     ""),
    ("two lines are one password",
     "    if len(password.splitlines()) > 1:\n",
     "    if False:\n"),

    ("the mode is checked on Windows too",
     '    if path and os.name == "posix":\n',
     "    if path:\n"),
    ("a file its group can read is not cautioned about",
     "    if mode & (stat.S_IRGRP | stat.S_IROTH | stat.S_IWGRP | stat.S_IWOTH):\n",
     "    if mode & (stat.S_IROTH | stat.S_IWGRP | stat.S_IWOTH):\n"),
    ("a file others can change is not cautioned about",
     "    if mode & (stat.S_IRGRP | stat.S_IROTH | stat.S_IWGRP | stat.S_IWOTH):\n",
     "    if mode & (stat.S_IRGRP | stat.S_IROTH):\n"),
    ("a detached launch's terminal is told nothing",
     "            if level >= logging.WARNING]\n",
     "            if False]\n"),
    ("a detached launch's terminal is told the routine lines too",
     "            if level >= logging.WARNING]\n",
     "            if level >= logging.INFO]\n"),
    ("a password no browser can send is taken",
     "    if any(ord(c) < 32 or 0x7F <= ord(c) < 0xA0 for c in password):\n",
     "    if False:\n"),
    ("a restart goes ahead whatever the file says now",
     "        if _password is None:\n            return {\"ok\": False,\n",
     "        if False:\n            return {\"ok\": False,\n"),
    ("a restart of a hub letting no one in from outside checks the file too",
     "    if (_enforced is not None and _enforced.enabled\n",
     "    if (_enforced is not None\n"),
    ("the caution is never said",
     "    if policy.caution:\n"
     '        lines.append((logging.WARNING, f"SECURITY: {policy.caution}"))\n',
     ""),
    ("the startup line does not say remote connections are unencrypted",
     "                      f\"password{f' in {path}' if path else ''}. {EXTERNAL_PLAIN_HTTP}\"))\n",
     "                      f\"password{f' in {path}' if path else ''}.\"))\n"),
    ("that external access is on is said among the routine lines",
     '        path = getattr(cfg, "external_password_file", None)\n'
     "        lines.append((logging.WARNING,\n",
     '        path = getattr(cfg, "external_password_file", None)\n'
     "        lines.append((logging.INFO,\n"),
    ("the startup line does not name the file",
     "                      f\"password{f' in {path}' if path else ''}. {EXTERNAL_PLAIN_HTTP}\"))\n",
     "                      f\"password. {EXTERNAL_PLAIN_HTTP}\"))\n"),
    ("build_app says nothing of it",
     "    for level, line in _external_auth_report(_ext, config):\n"
     '        log.log(level, "%s", line)\n',
     ""),
    ("the reason for no password says not how to give one",
     '        "no password is set (give one with --external-password-file "\n'
     '        "\\"<file>\\" or ORCH2_EXTERNAL_PASSWORD_FILE)")\n',
     '        "no password is set")\n'),
    ("the variables' conflict is not what refuses outside clients",
     "    if problem:\n        return None, problem\n",
     ""),
    ("a switch that is not True turns it on",
     '    enabled = getattr(config, "external_access", False) is True\n',
     '    enabled = bool(getattr(config, "external_access", False))\n'),

    ("/status is not told what the hub enforces",
     "    commands.hub_external_access = commands.HubExternalAccess(\n"
     "        _ext.enabled, _ext.warn, _ext.trust_tailscale, _ext.lan_trust)\n",
     ""),
    ("a restart does not know what the hub enforces",
     "    _ext = _external_auth = _resolve_external_auth(config)\n",
     "    _ext = _resolve_external_auth(config)\n"),
    ("the next hub is given no word of the variables' conflict",
     "    if problem:\n        env[EXTERNAL_PASSWORD_PROBLEM_ENV] = problem\n",
     ""),
    ("a NUL is called just a control character",
     '    if "\\0" in password:\n',
     "    if False:\n"),
    ("DEL and C1 characters are a password",
     "    if any(ord(c) < 32 or 0x7F <= ord(c) < 0xA0 for c in password):\n",
     "    if any(ord(c) < 32 for c in password):\n"),

    ("a detached child is given it on its command line",
     "    argv = _without_password_flags(argv)\n",
     ""),
    ("a restart's replacement is given it on its command line",
     "    argv = _without_password_flags(sys.argv)\n",
     "    argv = sys.argv\n"),
    ("what only looks like a password flag is left off too, and the next "
     "argument with it",
     "        elif _is_password_flag(arg):\n",
     "        elif _is_secret_flag(arg):\n"),
    ("a prefix only the file flag has stays on the next hub's command line",
     '        name.startswith("--external-password-")\n'
     '        and "--external-password-file".startswith(name))\n',
     '        name == "--external-password-file")\n'),
    ("a value that begins with the file flag's name is left off",
     '        name.startswith("--external-password-")\n'
     '        and "--external-password-file".startswith(name))\n',
     '        name.startswith("--external-password-"))\n'),
    ("a flag's value is left on the next hub's command line",
     '            its_value = "=" not in arg\n',
     "            its_value = False\n"),
    ("a flag with its value attached takes the next argument with it",
     '            its_value = "=" not in arg\n',
     "            its_value = True\n"),
    ("a detached child is not given it",
     "    _hand_access_over(env, cfg)\n    return env\n",
     "    return env\n"),
    ("a restart's replacement is not given it",
     "    _hand_access_over(env, config)\n",
     ""),
    ("the next hub is not told the switches",
     '        env[name] = "on" if on is True else "off"\n',
     "        pass\n"),
    ("the next hub is given no file",
     "        env[EXTERNAL_PASSWORD_FILE_ENV] = path\n",
     "        pass\n"),
    ("the value this hub's flag outranked reaches the next hub",
     "    env.pop(EXTERNAL_PASSWORD_ENV, None)\n",
     ""),
    ("the file this hub's flag outranked reaches the next hub",
     "    env.pop(EXTERNAL_PASSWORD_FILE_ENV, None)\n",
     ""),
]

# /status says why external access is refused, and that it is unencrypted
# when on.  tests/test_external_password.py.
EXTPASS_COMMANDS_MUTATIONS = [
    ("/status says only that there is no password",
     '        return "ON BUT REFUSED — " + policy.warn.split("\\n", 1)[0]\n',
     '        return "ON BUT REFUSED — no password set"\n'),
    ("/status does not say the connection is unencrypted",
     '        return ("on (password required for non-LAN clients; the connection "\n'
     '                "is unencrypted HTTP)")\n',
     '        return "on (password required for non-LAN clients)"\n'),
]

# --trust-tailscale: a connection between two Tailscale addresses passes as
# the LAN's do, and only then: 100.64.0.0/10 is also carrier-grade NAT's.
# tests/test_trust_tailscale.py.
TAILSCALE_SERVER_MUTATIONS = [
    ("the client's address alone is taken for proof",
     "    return (server_ip in view.own\n"
     "            and not any(client_ip in net for net in view.others))\n",
     "    return True\n"),
    ("the client need not be in Tailscale's ranges",
     "    if not any(client_ip in net for net in _TAILSCALE_NETS):\n        return False\n",
     ""),
    ("the local address need not be Tailscale's own",
     "    return (server_ip in view.own\n"
     "            and not any(client_ip in net for net in view.others))\n",
     "    return not any(client_ip in net for net in view.others)\n"),
    ("a neighbour on another interface's network is trusted",
     "    return (server_ip in view.own\n"
     "            and not any(client_ip in net for net in view.others))\n",
     "    return server_ip in view.own\n"),
    ("the other interfaces' networks are never noted",
     "                    others.append(ipaddress.ip_network(f\"{ip}/{mask}\", strict=False))\n",
     "                    pass\n"),
    ("an address of Tailscale's interface out of its ranges is its own",
     "            own |= {ip for ip, _ in found\n"
     "                    if any(ip in net for net in _TAILSCALE_NETS)}\n",
     "            own |= {ip for ip, _ in found}\n"),
    ("an interface named for Tailscale is not taken for its",
     '        if "tailscale" in name.lower() or (\n',
     "        if (\n"),
    ("a utun with an address in Tailscale's IPv6 prefix is not taken for its",
     '                name.startswith("utun")\n'
     "                and any(ip in _TAILSCALE_V6 for ip, _ in found)):\n",
     "                False):\n"),
    ("any interface an advertisement gave Tailscale's prefix is taken for its",
     '                name.startswith("utun")\n'
     "                and any(ip in _TAILSCALE_V6 for ip, _ in found)):\n",
     "                any(ip in _TAILSCALE_V6 for ip, _ in found)):\n"),
    ("every interface is taken for Tailscale's",
     '        if "tailscale" in name.lower() or (\n',
     "        if True or (\n"),
    ("a lookup that fails stops the request",
     "    except Exception as exc:\n"
     '        log.warning("--trust-tailscale: could not list the network interfaces "\n',
     "    except ZeroDivisionError as exc:\n"
     '        log.warning("--trust-tailscale: could not list the network interfaces "\n'),
    ("the interfaces are never looked up again",
     "    if now - seen_at >= _TAILSCALE_RESCAN:\n",
     "    if seen_at == -math.inf:\n"),
    ("the interfaces are looked up for every connection",
     "    if now - seen_at >= _TAILSCALE_RESCAN:\n",
     "    if True:\n"),
    ("the IPv6 range is not Tailscale's",
     "    _TAILSCALE_V6,\n",
     ""),
    ("the IPv4 range is taken wider",
     '    ipaddress.ip_network("100.64.0.0/10"),\n',
     '    ipaddress.ip_network("100.0.0.0/8"),\n'),

    ("a tailnet connection passes whatever the hub was told",
     "                    or (self.trust_tailscale and _is_tailnet_connection(scope))\n",
     "                    or _is_tailnet_connection(scope)\n"),
    ("a trusted tailnet connection is still an outside one",
     "                    or (self.trust_tailscale and _is_tailnet_connection(scope))\n",
     "                    or False\n"),

    ("it is trusted only while external access is on",
     '    trust = getattr(config, "trust_tailscale", False) is True\n',
     '    trust = getattr(config, "trust_tailscale", False) is True and enabled\n'),
    ("a hub with external access off forgets it",
     "        return ExternalAuthPolicy(False, None, None, **who)\n",
     "        return ExternalAuthPolicy(False, None, None, **{**who, \"trust_tailscale\": False})\n"),
    ("a hub refusing outside clients forgets it",
     '            "non-LAN connections.\\n" + EXTERNAL_HOWTO), **who)\n',
     '            "non-LAN connections.\\n" + EXTERNAL_HOWTO), **{**who, "trust_tailscale": False})\n'),
    ("a hub letting outside clients in forgets it",
     "    return ExternalAuthPolicy(True, password, None, caution, **who)\n",
     "    return ExternalAuthPolicy(True, password, None, caution, **{**who, \"trust_tailscale\": False})\n"),

    ("the middleware is not told",
     "        app, password=_ext.password, trust_tailscale=_ext.trust_tailscale,\n",
     "        app, password=_ext.password,\n"),
    ("the startup does not say so",
     "    if policy.trust_tailscale:\n"
     "        own = sorted(str(a) for a in _tailnet_view().own)\n",
     "    if False:\n"
     "        own = sorted(str(a) for a in _tailnet_view().own)\n"),
    ("the startup does not say when there is no Tailscale interface yet",
     "        if own:\n",
     "        if True:\n"),
]

TAILSCALE_CONFIG_MUTATIONS = [
    ("the flag never reaches the Config",
     "        trust_tailscale=trust_tailscale,\n",
     ""),
    ("the variable is not read",
     "    return (env or \"\").strip().lower() in ON_WORDS\n",
     "    return False\n"),
    ("only \"on\" in the variable is on",
     "    return (env or \"\").strip().lower() in ON_WORDS\n",
     "    return (env or \"\").strip().lower() == \"on\"\n"),
    ("the flag does not outrank the variable",
     "    if flag is not None:\n        return flag\n",
     ""),
    ("--no-trust-tailscale turns it on",
     '        dest="trust_tailscale",\n        action="store_false",\n',
     '        dest="trust_tailscale",\n        action="store_true",\n'),
]

TAILSCALE_COMMANDS_MUTATIONS = [
    ("/status does not say it",
     '           if getattr(hub_external_access, "trust_tailscale", False) else {}),\n',
     "           if False else {}),\n"),
    ("/status says it whatever the hub was told",
     '           if getattr(hub_external_access, "trust_tailscale", False) else {}),\n',
     "           if True else {}),\n"),
]

# The sign-in cookie is an HMAC under a key the hub's account keeps in a file,
# of the password's hash: it tells nothing of the password, a new password or
# key signs every browser out, a restart signs nobody out, and the cookie of
# before is refused and dropped.  tests/test_signin_cookie.py.
SIGNIN_SERVER_MUTATIONS = [
    ("a key missing while another hub renames a new one over it is taken for none, "
     "and this hub's own made in the gap",
     "    except FileNotFoundError:\n"
     "        pass            # none -- or missing while renamed over, which the open tells\n",
     "    except FileNotFoundError:\n        return None\n"),
    ("a key file that is not there is taken for one that cannot be read",
     "            data = f.read(4 * _SECRET_BYTES)\n    except FileNotFoundError:\n",
     "            data = f.read(4 * _SECRET_BYTES)\n    except ZeroDivisionError:\n"),
    ("the key's read is not tried again, and a run held off it for a moment "
     "signs browsers in under a key of its own",
     '    with open_retrying(path, "rb") as f:\n',
     '    with open(path, "rb") as f:\n'),
    ("the cookie is the password's plain hash again (the original bug)",
     '            mac = hmac.new(key, b"orch2 sign-in v1\\0"\n'
     '                           + hashlib.sha256(self._password_bytes).digest(),\n'
     '                           hashlib.sha256).digest()\n',
     '            mac = hashlib.sha256(b"orch2-auth:" + self._password_bytes).digest()\n'),
    ("the cookie does not depend on the password",
     '            mac = hmac.new(key, b"orch2 sign-in v1\\0"\n'
     '                           + hashlib.sha256(self._password_bytes).digest(),\n',
     '            mac = hmac.new(key, b"orch2 sign-in v1\\0",\n'),
    ("every start makes a key of its own: a restart signs everyone out",
     '    return _secret_in(signin_key_path(), "the sign-in key",\n'
     '                      replaced="every browser signed in signs in again",\n'
     '                      unkept="whoever signs in signs in again after a restart")\n',
     '    return secrets.token_bytes(_SECRET_BYTES)\n'),
    ("the hub signs in under a key of its own, not its account's",
     "        signin_key=_signin_key() if _ext.password is not None else None,\n",
     "        signin_key=None,\n"),
    ("a hub that takes no password makes a key all the same",
     "        signin_key=_signin_key() if _ext.password is not None else None,\n",
     "        signin_key=_signin_key(),\n"),
    ("a file that holds no key is kept, and nothing is kept in its place",
     "            if _write_secret(path, fresh, replace=there):\n",
     "            if _write_secret(path, fresh, replace=False):\n"),
    ("a key of any length is taken",
     "    return secret if len(secret) == _SECRET_BYTES else None\n",
     "    return secret or None\n"),
    ("a key made meanwhile is overwritten",
     "            os.link(tmp, path)      # fails, rather than replaces, if it is there\n",
     "            os.replace(tmp, path)\n"),
    ("a rename Windows refuses while another process holds the file is not tried again",
     "            replace_retrying(tmp, path)\n            return True\n",
     "            os.replace(tmp, path)\n            return True\n"),
    ("a key that cannot be kept stops the hub",
     '    except OSError as exc:\n'
     '        log.warning("%s: could not keep it in %s (%s); this run uses one of its "\n',
     '    except ImportError as exc:\n'
     '        log.warning("%s: could not keep it in %s (%s); this run uses one of its "\n'),
    ("the old cookie is left in the browser, sent with every request",
     '            if scope["type"] == "http" and _cookie_values(cookies, _OLD_AUTH_COOKIE):\n',
     "            if False:\n"),
    ("one cookie name for every hub at a host",
     '        return f"{_SIGNIN_COOKIE}_{port}" if isinstance(port, int) else _SIGNIN_COOKIE\n',
     "        return _SIGNIN_COOKIE\n"),
    ("a cookie in use is not renewed",
     '                if signed_in:\n'
     '                    if scope["type"] == "http":\n'
     '                        send = self._send_with_cookie(scope, headers, send)\n',
     '                if signed_in:\n'
     '                    if scope["type"] == "http":\n'
     '                        pass\n'),
    ("a cookie lasts until the browser closes",
     '            f"Max-Age={_SIGNIN_MAX_AGE}; Path=/; HttpOnly; SameSite=Lax"\n',
     '            f"Path=/; HttpOnly; SameSite=Lax"\n'),
    ("SameSite=Strict",
     '            f"Max-Age={_SIGNIN_MAX_AGE}; Path=/; HttpOnly; SameSite=Lax"\n',
     '            f"Max-Age={_SIGNIN_MAX_AGE}; Path=/; HttpOnly; SameSite=Strict"\n'),
    ("page scripts can read the cookie",
     '            f"Max-Age={_SIGNIN_MAX_AGE}; Path=/; HttpOnly; SameSite=Lax"\n',
     '            f"Max-Age={_SIGNIN_MAX_AGE}; Path=/; SameSite=Lax"\n'),
    ("Secure whatever the browser came over",
     '    if scope.get("scheme") in ("https", "wss"):\n        return True\n',
     "    return True\n"),
    ("a proxy's X-Forwarded-Proto is not believed",
     '    if proto.lower() in (b"https", b"wss"):\n        return True\n',
     ""),
    ("the last proxy's X-Forwarded-Proto, not the browser's",
     '    proto = headers.get(b"x-forwarded-proto", b"").split(b",")[0].strip()\n',
     '    proto = headers.get(b"x-forwarded-proto", b"").split(b",")[-1].strip()\n'),
    ("Forwarded's proto is not believed",
     '        if key.strip().lower() == b"proto" and value.strip(b\' "\').lower() == b"https":\n',
     "        if False:\n"),
    ("/sign-out-all signs out the running hub's browsers only until it restarts",
     "        _write_secret(path, key, replace=True)\n",
     "        pass\n"),
    ("/sign-out-all leaves signed-in sockets open",
     "    closed = _close_signed_in_sockets()\n",
     "    closed = 0\n"),
    ("/sign-out-all closes every socket, the LAN's too",
     "    signed_out = [ws for ws in _ws_clients if _signed_out(ws)]\n",
     "    signed_out = list(_ws_clients)\n"),
    ("a socket that registers after a sign-out stays open",
     "    if _signed_out(ws):\n"
     "        asyncio.get_running_loop().create_task(_close_signed_out(ws))\n",
     ""),
    ("the key's generation is not counted: no socket is ever signed out",
     '        self.signin_generation = getattr(self, "signin_generation", 0) + 1\n',
     "        self.signin_generation = 1\n"),
    ("a signed-out socket is closed before the command's answer can go",
     "    await asyncio.sleep(0.25)               # the command's answer, still to queue\n"
     "    await ws_channel.drain(ws, _SIGN_OUT_DRAIN)\n",
     ""),
    ("a signed-out tab counts as one asleep, its session never idled out",
     "    _leaving_ws.add(ws)\n"
     "    await asyncio.sleep(0.25)               # the command's answer, still to queue\n",
     "    await asyncio.sleep(0.25)               # the command's answer, still to queue\n"),
    ("a socket a cookie let in is not marked as signed in",
     "                    else:\n"
     "                        scope[SIGNED_IN_SCOPE_KEY] = self.signin_generation\n"
     "                    await self.app(scope, receive, send)\n",
     "                    await self.app(scope, receive, send)\n"),
    ("a socket the password let in is not marked as signed in",
     "                else:\n"
     "                    scope[SIGNED_IN_SCOPE_KEY] = self.signin_generation\n"
     "        await self.app(scope, receive, send)\n",
     "        await self.app(scope, receive, send)\n"),
    ("/sign-out-all does not say a browser that remembers the password is back in",
     '    remembers = (" A browser that still remembers the password (until it is "\n',
     '    remembers = ("" and " A browser that still remembers the password (until it is "\n'),
    ("the cookie is named for the port the hub listens on, not the browser's",
     '                    port = urlsplit("//" + value.decode("latin-1")).port\n',
     "                    port = None\n"),
    ("a file system without hard links never keeps a key",
     "            try:\n"
     "                _write_new(path, data)\n"
     "            except FileExistsError:\n"
     "                return False\n",
     "            raise\n"),
    ("/sign-out-all changes the file, not the running hub",
     "    key = secrets.token_bytes(_SECRET_BYTES)\n    mw.replace_signin_key(key)\n",
     "    key = secrets.token_bytes(_SECRET_BYTES)\n"),
]

SIGNIN_COMMANDS_MUTATIONS = [
    ("/sign-out-all is no command",
     '    if cmd == "sign-out-all":\n        return "sign-out-all", ""\n',
     ""),
    ("/sign-out-all says it did, and does nothing",
     "    return CommandResult(messages=[_msg(sign_everyone_out())])\n",
     '    return CommandResult(messages=[_msg("Signed every browser out of this hub.")])\n'),
]

# A request a proxy passed on is an outside one, whatever its address;
# --lan-trust says which addresses pass at all; under "off" the hub's own
# launches show the local token; FORWARDED_ALLOW_IPS=* is warned of.
# tests/test_proxy_trust.py.
PROXY_SERVER_MUTATIONS = [
    ("a proxied request from a local address passes (the original bug)",
     "            if proxy or not (\n",
     "            if not (\n"),
    ("no header is taken for a proxy's",
     "        if name in _FORWARDING_HEADERS or name.startswith(_FORWARDING_PREFIXES):\n",
     "        if False:\n"),
    ("only X-Forwarded-For is taken for a proxy's",
     "        if name in _FORWARDING_HEADERS or name.startswith(_FORWARDING_PREFIXES):\n",
     '        if name == b"x-forwarded-for":\n'),
    ("the families are not matched by their beginnings",
     '_FORWARDING_PREFIXES = (b"x-forwarded", b"cf-", b"x-arr-", b"tailscale-")\n',
     '_FORWARDING_PREFIXES = (b"x-forwarded-for",)\n'),
    ("--lan-trust is not enforced",
     "        self._trusted_nets = _TRUSTED_NETS[lan_trust]\n",
     "        self._trusted_nets = _PRIVATE_NETS\n"),
    ("--lan-trust loopback trusts the LAN",
     '_TRUSTED_NETS = {"on": _PRIVATE_NETS, "loopback": _LOOPBACK_NETS, "off": []}\n',
     '_TRUSTED_NETS = {"on": _PRIVATE_NETS, "loopback": _PRIVATE_NETS, "off": []}\n'),
    ("--lan-trust off trusts this machine",
     '_TRUSTED_NETS = {"on": _PRIVATE_NETS, "loopback": _LOOPBACK_NETS, "off": []}\n',
     '_TRUSTED_NETS = {"on": _PRIVATE_NETS, "loopback": _LOOPBACK_NETS, "off": _LOOPBACK_NETS}\n'),
    ("the policy forgets --lan-trust",
     '           "lan_trust": getattr(config, "lan_trust", "on"),\n',
     '           "lan_trust": "on",\n'),
    ("the local token is taken from any address",
     "                and _ip_in(client_ip, _LOOPBACK_NETS)\n",
     ""),
    ("any local token is taken",
     '                and hmac.compare_digest(headers.get(_LOCAL_TOKEN_KEY, b""),\n'
     "                                        self._local_token_hex))\n",
     "                and True)\n"),
    ("no hub holds the token",
     "        local_token=_local_token(),\n",
     "        local_token=None,\n"),
    ("only a hub that trusts no address holds the token (the gap of 2026-12-17)",
     "        local_token=_local_token(),\n",
     '        local_token=_local_token() if _ext.lan_trust == "off" else None,\n'),
    ("the token is shown to a listener that proved nothing",
     "    if token and _header_proves(answer, LOCAL_PROOF_HEADER,\n"
     '                                _local_proof(token, nonce, "127.0.0.1", port)):\n',
     "    if token:\n"),
    ("any header is taken for the proof",
     '    return hmac.compare_digest(given.encode("ascii", "replace"), proof.encode("ascii"))\n',
     "    return True\n"),
    ("a listener that proves nothing is taken at its word, as under on before",
     "        if token is None:\n"
     "            raise HubNotProved(port, _what_answered(answer, failed))\n",
     "        if token is None:\n"
     "            if failed:\n"
     "                raise answer\n"
     '            token = b""\n'),
    ("a hub proves itself only on its refusals, as before",
     "            for header in proof:\n"
     "                send = _with_header(send, *header)\n",
     ""),
    ("a challenge from anywhere is answered, and its refusal not logged",
     '        if (scope["type"] != "http" or not server or proxy\n'
     "                or not _ip_in(client_ip, _LOOPBACK_NETS)):\n",
     '        if scope["type"] != "http" or not server:\n'),
    ("a challenge a proxy passed on is answered",
     '        if (scope["type"] != "http" or not server or proxy\n',
     '        if (scope["type"] != "http" or not server\n'),
    ("a listener that answers as a hub and proves nothing is no hub, and the launch starts one beside it",
     "            if exc.claims_hub:\n"
     "                raise LaunchRefused(_unproved_hub_message(port)) from exc\n"
     "            last_exc = exc",
     "            last_exc = exc"),
    ("an unproved hub of another path namespace stops the launch (WSL)",
     "            if exc.claims_hub and _of_another_namespace(port, exc.whoami):\n"
     "                return OTHER_NAMESPACE\n",
     ""),
    ("a namespace never differs",
     "    if theirs is None or theirs == ours:\n        return False\n",
     "    return False\n"),
    ("a proved hub of another namespace is joined",
     "            return OTHER_NAMESPACE if _of_another_namespace(port, data) else data\n",
     "            return data\n"),
    ("a hub of another namespace is taken for no hub yet, and waited on",
     "            return OTHER_NAMESPACE if _of_another_namespace(port, data) else data\n",
     "            return None if _of_another_namespace(port, data) else data\n"),
    ("a hub of another namespace is taken for one to join",
     "    def __bool__(self) -> bool:\n        return False\n",
     "    def __bool__(self) -> bool:\n        return True\n"),
    ("the launch waits on a hub of another namespace found at the first look, saying it again",
     "(_JOIN_WAIT if looked and hub is None else 0.0)",
     "(_JOIN_WAIT if looked and not hub else 0.0)"),
    ("the launch waits on a hub of another namespace found while it waits",
     "        elif hub is OTHER_NAMESPACE:\n            break\n",
     ""),
    ("a launch's request met by what is no hub now is taken for the hub's answer",
     "            raise LaunchRefused(_unproved_hub_message(port)) from exc\n"
     "        log.warning(\"hub session launch failed: %s\", exc)\n"
     "        raise JoinUnanswered(str(exc)) from exc\n",
     "            raise LaunchRefused(_unproved_hub_message(port)) from exc\n"
     "        log.warning(\"hub session launch failed: %s\", exc)\n"
     "        return None\n"),
    ("the session's request to a listener that proves nothing falls back to a hub beside it",
     "        if exc.claims_hub:\n"
     "            raise LaunchRefused(_unproved_hub_message(port)) from exc\n"
     '        log.warning("hub session launch failed: %s", exc)\n',
     '        log.warning("hub session launch failed: %s", exc)\n'),
    ("nothing is taken for a hub's answer",
     "    if failed:\n        return {} if _a_hub_refused(answer) else None\n",
     "    return None\n"),
    ("anything on the port is taken for a hub's answer",
     "    if failed:\n        return {} if _a_hub_refused(answer) else None\n",
     "    return {}\n"),
    ("whoami naming another app is taken for a hub's answer",
     '    return data if isinstance(data, dict) and data.get("app") == "orchestrator2" else None\n',
     "    return data if isinstance(data, dict) else None\n"),
    ("the token goes to a hub that lets this machine in, with every POST",
     "                     **({LOCAL_TOKEN_HEADER: token.hex()} if refused else {})}))\n",
     "                     **{LOCAL_TOKEN_HEADER: token.hex()}}))\n"),
    ("a proved hub that fails otherwise is asked again, with the token",
     "        refused = failed and _a_hub_refused(answer)\n"
     "        if failed and not refused:\n"
     "            raise answer\n",
     "        refused = failed\n"),
    ("the hub's requests leave the machine",
     '        self._http = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)\n',
     '        self._http = http.client.HTTPConnection("0.0.0.0", port, timeout=timeout)\n'),
    ("a program may bind the hub's port beside it (Windows)",
     '        if sys.platform == "win32":\n'
     "            sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_EXCLUSIVEADDRUSE, 1)"
     "  # type: ignore[attr-defined]\n",
     '        if sys.platform == "win32":\n'
     "            pass\n"),
    # No mutant takes SO_EXCLUSIVEADDRUSE off the hub's [::1] socket: on
    # Windows 11 (checked 2026-12-18) a bind of the same [::1]:<port> is
    # refused without it too (WSAEACCES, SO_REUSEADDR or not), and a bind of
    # [::]:<port> is allowed with it, so no test here can tell the two apart.
    # It stays, as _bind_port's does, for the Windows builds that do allow it.
    ("the hub does not hold [::1]",
     '            sock.bind(("::1", port))\n            sock.listen(128)\n            return sock\n',
     '            sock.close()\n            return None\n'),
    ("the hub's [::1] listens only once it serves, and may be bound beside till then (Linux)",
     '            sock.bind(("::1", port))\n            sock.listen(128)\n',
     '            sock.bind(("::1", port))\n'),
    ("the hub's port listens only once it serves, and may be bound beside till then (Linux)",
     "            sock.listen(128)\n        except OSError as exc:\n",
     "        except OSError as exc:\n"),
    ("a program on [::1] before the hub is not said",
     '    log.warning("SECURITY: another program listens on [::1]:%d, where a "\n',
     '    log.info("SECURITY: another program listens on [::1]:%d, where a "\n'),
    ("the proof does not say for which port",
     '    return hmac.new(key, f"{label}\\0{nonce}\\0{host}\\0{port}".encode("ascii"),\n',
     '    return hmac.new(key, f"{label}\\0{nonce}\\0{host}".encode("ascii"),\n'),
    ("the proof does not say at which address",
     '    return hmac.new(key, f"{label}\\0{nonce}\\0{host}\\0{port}".encode("ascii"),\n',
     '    return hmac.new(key, f"{label}\\0{nonce}\\0{port}".encode("ascii"),\n'),
    ("the hub proves nothing",
     "        local = _proof_header(LOCAL_PROOF_HEADER, _local_proof, self._local_token,\n"
     "                              nonce, server[0], server[1])\n",
     "        local = None\n"),
    ("any challenge is answered, and one not ASCII fails the request",
     "    if key is None or not _NONCE_RE.fullmatch(nonce):\n",
     "    if key is None or not nonce:\n"),
    ("a launch's challenge is logged as a refusal",
     "                    if not proof:\n"
     "                        self._refusals.note(scope, client_ip,\n"
     "                                            self._disabled_reason + why_too)\n",
     "                    self._refusals.note(scope, client_ip,\n"
     "                                        self._disabled_reason + why_too)\n"),
    ("the body goes with the challenge, before any proof",
     "        answer, failed, nonce = _challenge(\n"
     '            conn, path if data is None else "/api/whoami", headers=headers)\n',
     "        if data is not None:\n"
     "            conn.open(urllib.request.Request(\n"
     '                f"http://127.0.0.1:{port}{path}", data=data, method="POST"))\n'
     "        answer, failed, nonce = _challenge(conn, path, headers=headers)\n"),
    ("a launch's probe asks for no proof and shows no token",
     '            with _hub_urlopen(port, "/api/whoami", timeout=2.0) as resp:\n',
     '            with _local_connection(port, 2.0).open(__import__("urllib.request").request.Request(\n'
     '                    f"http://127.0.0.1:{port}/api/whoami")) as resp:\n'),
    ("a peer's question asks for no proof and shows no token",
     '        with _hub_urlopen(port, "/api/running", timeout=_HUB_PROBE_TIMEOUT) as resp:\n',
     '        with _local_connection(port, _HUB_PROBE_TIMEOUT).open(__import__("urllib.request").request.Request(\n'
     '                f"http://127.0.0.1:{port}/api/running")) as resp:\n'),
    ("a launch's session asks for no proof and shows no token",
     '        with _hub_urlopen(port, "/api/session/launch", data=payload,\n'
     '                          timeout=_JOIN_ANSWER_S,\n'
     '                          headers={"Content-Type": "application/json"}) as resp:\n',
     '        with _local_connection(port, _JOIN_ANSWER_S).open(__import__("urllib.request").request.Request(\n'
     '                f"http://127.0.0.1:{port}/api/session/launch", data=payload,\n'
     '                headers={"Content-Type": "application/json"})) as resp:\n'),
    ("the hub's requests go through the proxy the system names",
     "        self._http.request(req.get_method(), req.selector, body=req.data,\n"
     "                           headers=dict(req.header_items()))\n"
     "        resp = self._http.getresponse()\n",
     '        resp = __import__("urllib.request").request.urlopen(req, timeout=5)\n'),
    ("the hub's requests follow a redirect",
     "        self._http.request(req.get_method(), req.selector, body=req.data,\n"
     "                           headers=dict(req.header_items()))\n"
     "        resp = self._http.getresponse()\n",
     '        _u = __import__("urllib.request").request\n'
     "        resp = _u.build_opener(_u.ProxyHandler({})).open(req, timeout=5)\n"),
    ("the request after the proof goes on a new connection (the gap of 2026-12-17)",
     "        return conn.open(urllib.request.Request(\n",
     "        return _local_connection(port, timeout).open(urllib.request.Request(\n"),
    ("a connection the hub let go of is opened again for what follows",
     "        elif self._http.sock is not self._sock:\n"
     "            # http.client let it go (the answer said Connection: close), and\n"
     "            # would open another for this request.\n"
     "            raise ConnectionNotKept(self.port)\n",
     ""),
    ("a launch whose hub did not keep the connection is not stopped",
     "    except ConnectionNotKept as exc:\n        raise LaunchRefused(_not_kept_message(port)) from exc\n"
     "    except AnswerOverdue as exc:\n",
     "    except AnswerOverdue as exc:\n"),
    ("a session sent and not answered in time is sent again while the launch waits, "
     "and opened twice",
     "    except AnswerOverdue as exc:\n",
     "    except ZeroDivisionError as exc:\n"),
    ("a hub's HTTP error is taken for no answer, and the hub asked again for half a minute",
     "    except (urllib.error.HTTPError, ValueError) as exc:\n",
     "    except ValueError as exc:\n"),
    ("a request sent whose answer timed out is not told from one never sent",
     "        except TimeoutError as exc:\n            raise AnswerOverdue(port) from exc\n",
     "        except ZeroDivisionError as exc:\n            raise AnswerOverdue(port) from exc\n"),
    ("a launch whose hub did not keep the connection takes it for no hub",
     "        except ConnectionNotKept as exc:\n"
     "            raise LaunchRefused(_not_kept_message(port)) from exc\n",
     ""),
    ("a peer that did not keep the connection is not said",
     '        log.warning("hub probe on port %s: %s", port, exc)\n',
     '        log.debug("hub probe on port %s: %s", port, exc)\n'),
    ("a hub that refuses the launch leaves it to start one of its own",
     "            if _a_hub_refused(exc):\n",
     "            if False:\n"),
    ("a refusal without the Basic challenge is not taken for the hub's",
     "    return exc.code in (401, 429) and bool((exc.headers or {}).get(REFUSED_HEADER))\n",
     "    return exc.code == 401 and \"realm\" in str((exc.headers or {}).get(\"WWW-Authenticate\"))\n"),
    ("the hub's refusals are not marked",
     '                [REFUSED_HEADER.lower().encode("ascii"), b"1"],\n',
     ""),
    ("the next hub is not told why it trusts nothing",
     '    if getattr(cfg, "lan_trust_problem", None):\n'
     "        env[LAN_TRUST_PROBLEM_ENV] = cfg.lan_trust_problem\n",
     ""),
    ("a launch a hub refused falls over with a traceback",
     "    except LaunchRefused as exc:\n        _stop_launch(str(exc), dialog=dialog)\n",
     "    except ImportError as exc:\n        _stop_launch(str(exc), dialog=dialog)\n"),
    ("a refused visitor is not told it came through a proxy",
     '                        (f"This connection counts as an outside one: {because}.\\n\\n"\n'
     '                         if because else "") + self.disabled_message,\n',
     "                        self.disabled_message,\n"),
    ("the log does not say why a local address was refused",
     '                why_too = f"; {because}" if because else ""\n',
     '                why_too = ""\n'),
    ("a LAN visitor --lan-trust leaves out is not told why",
     "        if _is_private_ip(client_ip):\n"
     '            return (f"--lan-trust {self.lan_trust} lets "\n',
     "        if False:\n"
     '            return (f"--lan-trust {self.lan_trust} lets "\n'),
    ("the next hub trusts what its variable says, not what this one did",
     '    env[LAN_TRUST_ENV] = getattr(cfg, "lan_trust", "on")\n',
     ""),
    ("FORWARDED_ALLOW_IPS=* is not warned of",
     '        if item == "*":\n            return value\n',
     ""),
    ("a network of no prefix is not warned of",
     "            if item and ipaddress.ip_network(item, strict=False).prefixlen == 0:\n",
     "            if False:\n"),
    ("the startup does not say the LAN signs in",
     '    if policy.lan_trust == "loopback":\n',
     "    if False:\n"),
    ("--lan-trust off with no password is not a warning",
     "        lines.append((logging.WARNING,\n"
     '                      "SECURITY: --lan-trust off, and external access is "\n',
     "        lines.append((logging.INFO,\n"
     '                      "SECURITY: --lan-trust off, and external access is "\n'),
    ("a variable's typo is not said at startup",
     "    if policy.lan_trust_problem:\n",
     "    if False:\n"),
    ("/status is not told the LAN trust",
     "        _ext.enabled, _ext.warn, _ext.trust_tailscale, _ext.lan_trust)\n",
     "        _ext.enabled, _ext.warn, _ext.trust_tailscale)\n"),
]

PROXY_CONFIG_MUTATIONS = [
    ("the variable is not read",
     '    value = (env or "").strip().strip("\\"\'").strip().lower()\n',
     '    value = ""\n'),
    ("quotes around the variable count",
     '    value = (env or "").strip().strip("\\"\'").strip().lower()\n',
     '    value = (env or "").strip().lower()\n'),
    ("the flag does not outrank the variable",
     "    if flag is not None:\n        return flag, None\n",
     ""),
    ("a variable that names no level trusts the LAN",
     '    return "off", (f"{LAN_TRUST_ENV} is {env.strip()!r}, which is none of "\n',
     '    return "on", (f"{LAN_TRUST_ENV} is {env.strip()!r}, which is none of "\n'),
    ("the variable is left for everything the hub starts",
     "    env = os.environ.pop(LAN_TRUST_ENV, None)\n",
     "    env = os.environ.get(LAN_TRUST_ENV)\n"),
    ("the flag never reaches the Config",
     "        lan_trust=lan_trust,\n",
     ""),
    ("the problem a hub is handed is dropped",
     '        return value, (handed_problem or None) if value == "off" else None\n',
     "        return value, None\n"),
]

PROXY_COMMANDS_MUTATIONS = [
    ("/status does not say the LAN trust",
     '        **({"lan_trust": _LAN_TRUST_SAID[lan]} if lan != "on" else {}),\n',
     '        **({"lan_trust": _LAN_TRUST_SAID[lan]} if False else {}),\n'),
]

PROXY_SESSION_MUTATIONS = [
    ("the local token is one per account, which a joining launch cannot find",
     '    return _orch2_state_dir(str(default_dir())) / "local-token"\n',
     '    return _orch2_state_dir() / "local-token"\n'),
]

# A request or socket another site's page made is refused, from any address
# and with any credential; a link from another site may open the page, not
# ask it to open a session.  tests/test_cross_site.py.
CROSSSITE_SERVER_MUTATIONS = [
    ("another site's page is let in (the original hole)",
     "            if cross:\n",
     "            if False:\n"),
    ("a page on the same site counts as the hub's own",
     '        if site in (b"same-origin", b"none"):\n',
     '        if site in (b"same-origin", b"none", b"same-site"):\n'),
    ("another site's frame passes as a read",
     '        if is_read and headers.get(b"sec-fetch-dest") not in _FRAME_DESTS:\n',
     "        if is_read:\n"),
    ("another site's POST passes as a read",
     '    is_read = scope["type"] == "http" and scope.get("method") in ("GET", "HEAD")\n',
     '    is_read = scope["type"] == "http"\n'),
    ("a browser that does not say is let in whatever its origin",
     "    if is_read or origin is None or signed_in or _origin_is_host(origin, headers):\n",
     "    if True:\n"),
    ("a browser that does not say is refused for its origin even when signed in",
     "    if is_read or origin is None or signed_in or _origin_is_host(origin, headers):\n",
     "    if is_read or origin is None or _origin_is_host(origin, headers):\n"),
    ("a read is refused for its origin",
     "    if is_read or origin is None or signed_in or _origin_is_host(origin, headers):\n",
     "    if origin is None or signed_in or _origin_is_host(origin, headers):\n"),
    ("Origin: null passes",
     '        if default is None or not o.hostname:\n'
     '            return False                    # "null", or no web page\'s\n',
     '        if default is None or not o.hostname:\n'
     '            return True\n'),
    ("a port left out is no port",
     "        want = (o.hostname, o.port or default)\n",
     "        want = (o.hostname, o.port)\n"),
    ("a proxy's X-Forwarded-Host is not asked",
     '        for header in (b"host", b"x-forwarded-host"):\n'
     '            given = headers.get(header, b"").split(b",")[0].strip()\n',
     '        for header in (b"host",):\n'
     '            given = headers.get(header, b"").split(b",")[0].strip()\n'),
    ("a link from anywhere may have the page open a session",
     "            dropped = _link_actions_dropped(scope, headers)\n",
     "            dropped = None\n"),
    ("the browser's own link may not ask either",
     '    if site == b"cross-site":\n',
     '    if site in (b"cross-site", b"none"):\n'),
    ("a sibling hub's link may not ask",
     '        kept_actions = frozenset({"open", "cwd", "account"}) if opens else frozenset()\n',
     "        kept_actions = frozenset()\n"),
    ("a same-site page may ask for anything",
     '        kept_actions = frozenset({"open", "cwd", "account"}) if opens else frozenset()\n',
     "        kept_actions = _LINK_ACTIONS\n"),
    ("a same-site image may ask",
     "        opens = (_top_level_navigation(scope, headers)\n"
     '                 and any(k == "open" for k, _ in query))\n',
     '        opens = any(k == "open" for k, _ in query)\n'),
    ("the actions are dropped at / alone",
     '    if scope["type"] != "http" or scope.get("method") not in ("GET", "HEAD"):\n',
     '    if scope["type"] != "http" or scope.get("path") != "/":\n'),
    ("a refusal of one kind hides another's from the address",
     "        key = (verb, kind, ip)\n",
     "        key = ip\n"),
    ("a redirect hides a refusal from the address",
     "        key = (verb, kind, ip)\n",
     "        key = (kind, ip)\n"),
    ("the chat page is served as a static file too, without its policy",
     '    if file_path.resolve() == (STATIC_DIR / "index.html").resolve():\n',
     "    if False:\n"),
    ("the chat page as a static file is matched by name, not as resolved",
     '    if file_path.resolve() == (STATIC_DIR / "index.html").resolve():\n',
     '    if path == "index.html":\n'),
    ("the other files break without the chat page",
     '    if file_path.resolve() == (STATIC_DIR / "index.html").resolve():\n',
     '    if file_path.samefile(STATIC_DIR / "index.html"):\n'),
    ("the hub's other pages may be shown in another site's frame",
     '                send = _with_header(send, b"x-frame-options", b"SAMEORIGIN")\n',
     "                pass\n"),
    ("a signed-in browser straight to the hub passes whatever its origin",
     "            cross = _cross_site(scope, headers, signed_in and bool(proxy))\n",
     "            cross = _cross_site(scope, headers, signed_in)\n"),
    ("a cross-site socket is closed unexplained, before it is accepted",
     '            await send({"type": "websocket.accept"})\n'
     '            await send({"type": "websocket.close", "code": WS_CLOSE_CROSS_SITE,\n',
     '            await send({"type": "websocket.close", "code": WS_CLOSE_CROSS_SITE,\n'),
    ("the redirect may leave the hub, for //host",
     '    path = "/" + quote(scope.get("path") or "/").lstrip("/")\n',
     '    path = quote(scope.get("path") or "/")\n'),
    ("the chat page may be shown in another site's frame",
     "                 \"frame-ancestors 'self'\")\n",
     "                 \"\")\n"),
    ("where a link asked to go is logged, ?password= and all",
     '                self._refusals.note(scope, client_ip, "another site\'s page asked "\n'
     '                                    "it to open or switch a session; sent to the "\n'
     '                                    "page without that", kind="a cross-site",\n',
     '                self._refusals.note(scope, client_ip, "another site\'s page asked "\n'
     '                                    "it to go to " + dropped + " " + scope.get("query_string", b"").decode(), kind="a cross-site",\n'),
    ("everything in the link's address is dropped",
     "    kept = [(k, v) for k, v in query\n"
     "            if k not in _LINK_ACTIONS or k in kept_actions]\n",
     "    kept = []\n"),
    ("a refusal is not logged",
     '                self._refusals.note(scope, client_ip, f"another site\'s page "\n'
     '                                    f"made it ({cross})", kind="a cross-site")\n',
     ""),
]

# A request or socket sent to a name the hub does not answer to is refused:
# another site's page that DNS made the hub's (rebinding).
# tests/test_host_names.py.
HOSTNAMES_SERVER_MUTATIONS = [
    ("a request sent to any name is let in (the hole)",
     "                if wrong:\n",
     "                if False:\n"),
    ("the hub asks no request its name",
     '        host_names=_HostNames(getattr(config, "allowed_hosts", ()),\n'
     '                              full_name=_ext.lan_trust == "on"),\n',
     "        host_names=None,\n"),
    ("the names the user allows are not let in",
     '        host_names=_HostNames(getattr(config, "allowed_hosts", ()),\n',
     "        host_names=_HostNames((),\n"),
    ("the network's full name is trusted whatever --lan-trust says",
     '                              full_name=_ext.lan_trust == "on"),\n',
     "                              full_name=True),\n"),
    ("a proxy's X-Forwarded-Host is not asked",
     '        for header in (b"host", b"x-forwarded-host"):\n'
     '            raw = headers.get(header, b"").split(b",")[0].strip()\n',
     '        for header in (b"host",):\n'
     '            raw = headers.get(header, b"").split(b",")[0].strip()\n'),
    ("an IP address is refused",
     '        return (name == "localhost" or _parse_ip(name) is not None\n',
     '        return (name == "localhost"\n'),
    ("localhost is refused",
     '        return (name == "localhost" or _parse_ip(name) is not None\n',
     "        return (_parse_ip(name) is not None\n"),
    ("every tailnet's name is let in by its pattern",
     '        return (name == "localhost" or _parse_ip(name) is not None\n',
     '        return (name == "localhost" or name.endswith(".ts.net")\n'
     "                or _parse_ip(name) is not None\n"),
    ("the host name waits for a lookup",
     "        self._own: frozenset[str] = _host_names_at_hand()\n",
     "        self._own: frozenset[str] = frozenset()\n"),
    ("this machine's names are never looked up",
     "                return self.known(name) or self._unsure()\n            self.start_lookup()\n",
     "                return self.known(name) or self._unsure()\n"
     "            return self.known(name) or self._unsure()\n"),
    ("the hub does not look its names up as it starts",
     "    if _auth_middleware is not None and _auth_middleware.host_names is not None:\n"
     "        _auth_middleware.host_names.start_lookup()\n",
     ""),
    ("a name not known while the lookup goes on is refused, never retried",
     "            return self.known(name) or (False if hung else None)\n",
     "            return self.known(name)\n"),
    ("what a lookup that hangs was asked about waits on the next, and the next",
     "            return self.known(name) or (False if hung else None)\n",
     "            return self.known(name) or None\n"),
    ("what a lookup that hangs was asked about is refused, not waited on the new one for",
     "        if hung:\n            self.start_lookup()\n",
     "        if hung:\n            self.start_lookup()\n            return self.known(name)\n"),
    ("a request told to try again is refused instead",
     "                if wrong and wrong.pending:\n",
     "                if False:\n"),
    ("a socket told to try again is closed with a code the page never retries",
     '            await send({"type": "websocket.close", "code": 1013,\n',
     '            await send({"type": "websocket.close", "code": WS_CLOSE_UNKNOWN_HOST,\n'),
    ("a page told to try again does not",
     '                    b\'<meta http-equiv="refresh" content="2">\'\n',
     ""),
    ("every unknown name looks them up again",
     "            if age < again:\n",
     "            if False:\n"),
    ("while Tailscale cannot be asked, it is asked no sooner",
     "            again = _HOST_LOOKUP_RETRY if self._unsure() is None else _HOST_NAMES_RESCAN\n",
     "            again = _HOST_NAMES_RESCAN\n"),
    ("a name not known while Tailscale cannot be asked is refused for good",
     "        if since is not None and time.monotonic() - since < _HOST_NAMES_RESCAN:\n"
     "            return None\n",
     "        if since is not None and time.monotonic() - since < _HOST_NAMES_RESCAN:\n"
     "            return False\n"),
    ("a name is waited for as long as Tailscale cannot be asked",
     "        if since is not None and time.monotonic() - since < _HOST_NAMES_RESCAN:\n",
     "        if since is not None:\n"),
    ("Tailscale that cannot be asked as the hub starts is taken for no names",
     "            elif not self._tailscale and self._tailscale_unknown_since is None:\n"
     "                self._tailscale_unknown_since = time.monotonic()\n",
     ""),
    ("Tailscale answering again leaves names waiting",
     "            if tailscale is not None:\n                self._tailscale_unknown_since = None\n",
     "            if tailscale is not None:\n                pass\n"),
    ("a name not known after a lookup is refused while Tailscale cannot be asked",
     "            pass\n        return self.known(name) or self._unsure()\n",
     "            pass\n        return self.known(name)\n"),
    ("they are looked up once, and never again",
     "        self._looked_at = time.monotonic()\n        full_name = self.full_name\n",
     "        self._looked_at = math.inf\n        full_name = self.full_name\n"),
    ("a lookup that hangs is waited on for good",
     "        hung = running and age >= _HOST_NAMES_RESCAN\n",
     "        hung = False\n"),
    ("a request waits on a slow lookup for as long as it takes",
     "            await asyncio.wait_for(asyncio.shield(self._lookup), _HOST_LOOKUP_WAIT)\n",
     "            await asyncio.shield(self._lookup)\n"),
    ("what a lookup finds is not kept",
     "            self._own, self._tailscale = own, tailscale\n",
     ""),
    ("a lookup once done is never done again",
     "            self._lookup = None\n"
     "            if fut.cancelled() or fut.exception() is not None:\n",
     "            if fut.cancelled() or fut.exception() is not None:\n"),
    ("an older lookup's names, coming late, replace a newer one's",
     "            if generation != self._generation:\n"
     "                return                      # a later lookup's names count\n",
     ""),
    ("Tailscale that could not be asked drops its names",
     "            tailscale = self._tailscale if tailscale is None else tailscale\n",
     "            tailscale = tailscale or frozenset()\n"),
    ("the host name's .local is not the machine's",
     '            return _lower_names({host, f"{host}.local"})\n',
     "            return _lower_names({host})\n"),
    ("the full name is not the machine's",
     '            if "." in full:\n                own.add(full)\n',
     ""),
    ("the full name is the machine's whatever the network",
     "    if full_name:\n",
     "    if True:\n"),
    ("the Tailscale names are not the machine's",
     "    tailscale = _tailscale_names()\n",
     "    tailscale = set()\n"),
    ("the short MagicDNS name is not the machine's",
     '    return {full, full.split(".")[0]} if full else set()\n',
     "    return {full} if full else set()\n"),
    ("Tailscale that could not be asked is taken for none",
     "    except (OSError, subprocess.SubprocessError, ValueError):\n        return None\n",
     "    except (OSError, subprocess.SubprocessError, ValueError):\n        return set()\n"),
    ("the Tailscale CLI may be the working directory's",
     '    found = auth.program_on_path("tailscale")\n',
     '    found = __import__("shutil").which("tailscale", path=os.pathsep.join([".", os.environ.get("PATH", "")]))\n'),
    ("a Host's name is compared in the case it came in",
     '    return host.rstrip(".").lower() or None\n',
     '    return host.rstrip(".") or None\n'),
    ("a Host's trailing dot makes it another name",
     '    return host.rstrip(".").lower() or None\n',
     "    return host.lower() or None\n"),
    ("a misaddressed socket is closed unexplained, before it is accepted",
     '            await send({"type": "websocket.accept"})\n'
     '            await send({"type": "websocket.close", "code": WS_CLOSE_UNKNOWN_HOST,\n',
     '            await send({"type": "websocket.close", "code": WS_CLOSE_UNKNOWN_HOST,\n'),
    ("a misaddressed request is not logged",
     "                    self._refusals.note(scope, client_ip, f\"it was sent to a name \"\n"
     "                                        f\"this hub does not answer to ({wrong.what})\",\n"
     "                                        kind=\"a misaddressed\")\n",
     ""),
    ("the next hub is not handed the names",
     '        env[ALLOWED_HOSTS_ENV] = ",".join(hosts)\n',
     "        pass\n"),
    ("the next hub inherits stale names",
     "    else:\n        env.pop(ALLOWED_HOSTS_ENV, None)\n",
     ""),
    ("what the variable left out is not said at startup",
     '    if getattr(cfg, "allowed_hosts_problem", None):\n'
     "        lines.append((logging.WARNING, cfg.allowed_hosts_problem))\n",
     ""),
    ("the next hub is not told what the variable left out",
     '    if getattr(cfg, "allowed_hosts_problem", None):\n'
     "        env[ALLOWED_HOSTS_PROBLEM_ENV] = cfg.allowed_hosts_problem\n",
     ""),
    ("the next hub inherits a stale problem",
     "    env.pop(ALLOWED_HOSTS_PROBLEM_ENV, None)\n",
     ""),
]

HOSTNAMES_CONFIG_MUTATIONS = [
    ("the variable is left for everything the hub starts",
     "    env = os.environ.pop(ALLOWED_HOSTS_ENV, None)\n",
     "    env = os.environ.get(ALLOWED_HOSTS_ENV)\n"),
    ("the variable outranks the flags",
     "    if flags is not None:\n        return tuple(dict.fromkeys(flags)), None\n",
     ""),
    ("what the variable holds that names no host is not said",
     "    problem = (f\"{ALLOWED_HOSTS_ENV} holds what names no host, left out: \"\n"
     "               + \", \".join(repr(b) + (f\" ({_IDNA_WANTED})\" if _without_idna(b) else \"\")\n"
     "                           for b in bad)) if bad else handed_problem or None\n",
     "    problem = None\n"),
    ("what the last hub's variable left out is not said",
     "                           for b in bad)) if bad else handed_problem or None\n",
     "                           for b in bad)) if bad else None\n"),
    ("a variable's international name is not said to want idna",
     "(f\" ({_IDNA_WANTED})\" if _without_idna(b) else \"\")",
     "\"\""),
    ("the flag's international name is said to be none, without idna",
     "            f\"{value!r} is {_IDNA_WANTED}\" if _without_idna(value) else\n",
     ""),
    ("idna is taken for missing, there or not",
     "    return not value.isascii() and importlib.util.find_spec(\"idna\") is None\n",
     "    return not value.isascii()\n"),
    ("an ASCII name is said to want idna",
     "    return not value.isascii() and importlib.util.find_spec(\"idna\") is None\n",
     "    return importlib.util.find_spec(\"idna\") is None\n"),
    ("the trailing dot is left off before UTS #46 only, which makes a full stop one",
     "        # Again: UTS #46 makes an ideographic or a fullwidth full stop one.\n"
     "        host = host.rstrip(\".\")\n",
     ""),
    ("the problem handed over is left for everything the hub starts",
     "    handed_problem = os.environ.pop(ALLOWED_HOSTS_PROBLEM_ENV, None)\n",
     "    handed_problem = os.environ.get(ALLOWED_HOSTS_PROBLEM_ENV)\n"),
    ("a bare IPv6 address is no host",
     "        return str(ipaddress.ip_address(text.strip(\"[]\")))\n",
     "        pass\n"),
    ("a name with a path is taken",
     '    if not host or parts.username is not None or parts.path not in ("", "/"):\n',
     "    if not host or parts.username is not None:\n"),
    ("a name with a user is taken",
     '    if not host or parts.username is not None or parts.path not in ("", "/"):\n',
     '    if not host or parts.path not in ("", "/"):\n'),
    ("a trailing dot is kept",
     '        return None\n    host = host.rstrip(".")\n',
     "        return None\n"),
    ("an international name is refused",
     '            host = idna.encode(host, uts46=True).decode("ascii")\n',
     "            return None\n"),
    ("an international name is made its IDNA 2003 form, another name",
     '            host = idna.encode(host, uts46=True).decode("ascii")\n',
     '            host = host.encode("idna").decode("ascii")\n'),
    ("a pattern is taken for a name",
     '    return host if re.fullmatch(r"[a-z0-9._:-]+", host) else None\n',
     "    return host\n"),
    ("the flag's names are not checked",
     "        type=_allowed_host_arg,\n",
     ""),
    ("the names never reach the Config",
     "        allowed_hosts=allowed_hosts,\n",
     ""),
    ("what the variable left out never reaches the Config",
     "        allowed_hosts_problem=allowed_hosts_problem,\n",
     ""),
]

# Nothing an address asks is done by a GET, nor by the page it opens before
# the user says so, unless the hub's own page built the link.
# tests/test_link_actions.py, reconnect_on_show.test.js, switch_page.test.js.
LINKACTIONS_SERVER_MUTATIONS = [
    ("a GET of ?cwd= or ?resume= switches the hub's session (the hole)",
     "    if not _client_launch and (resume_param or cwd_param):\n",
     "    if not _client_launch and (resume_param or cwd_param):\n"
     "        await _reconfigure(resume=resume_param or None, cwd=cwd_param)\n"),
    ("the switch is a GET",
     '@_route("post", "/api/switch")\n',
     '@_route("get", "/api/switch")\n'),
    ("a switch with nothing to switch to switches the hub's session afresh",
     "    if not resume and not cwd:\n"
     '        return {"ok": False, "error": "Nothing to switch to: no session and no directory."}\n',
     ""),
    ("a link not the hub's starts a session at once",
     "        if not _from_the_hubs_page(msg):\n"
     '            await _ask_first(ws, msg, "start a new session in "\n',
     "        if False:\n"
     '            await _ask_first(ws, msg, "start a new session in "\n'),
    ("a link not the hub's opens a session at once",
     "        if not _from_the_hubs_page(msg):\n"
     "            live = _live_runtime_for(sid)\n",
     "        if False:\n"
     "            live = _live_runtime_for(sid)\n"),
    ("a session running already is asked about too",
     "            if live is not None:\n"
     "                # Showing a session already running sets nothing going: a\n",
     "            if False:\n"
     "                # Showing a session already running sets nothing going: a\n"),
    ("any link is taken for the hub's own",
     '    given = msg.get("link")\n'
     '    return isinstance(given, str) and _secret_matches(given, _LINK_TOKEN.encode("ascii"))\n',
     "    return True\n"),
    ("a message with no link is taken for a click in the page",
     '    if msg.get("confirmed") is True:\n        return True\n',
     '    if msg.get("confirmed") is True or "link" not in msg:\n        return True\n'),
    ("the user's yes is not taken",
     '    if msg.get("confirmed") is True:\n        return True\n',
     ""),
    ("anything called confirmed is a yes",
     '    if msg.get("confirmed") is True:\n        return True\n',
     '    if msg.get("confirmed"):\n        return True\n'),
    ("any token is the hub's",
     '    return isinstance(given, str) and _secret_matches(given, _LINK_TOKEN.encode("ascii"))\n',
     "    return isinstance(given, str)\n"),
    ("the lobby is given no token",
     '        "halts": halts,\n        "link": _LINK_TOKEN,\n    }\n',
     '        "halts": halts,\n    }\n'),
    ("the lobby's first, fast list carries no token",
     '            "halts": halts,\n            "link": _LINK_TOKEN,\n',
     '            "halts": halts,\n'),
    ("what a link gave is quoted as it came",
     '    shown = "".join(c if c == " " or unicodedata.category(c)[0] not in "CZ" else "?"\n'
     "                    for c in str(text))\n",
     "    shown = str(text)\n"),
    ("what a link gave is quoted at any length",
     "    if len(shown) <= limit:\n        return shown\n",
     "    return shown\n"),
    ("a long path is cut at its end, where it says where it goes",
     '    return shown[:keep] + " ... " + shown[-(limit - keep):]\n',
     '    return shown[:limit] + "..."\n'),
    ("a directory is said as the link wrote it, ..s and all",
     "        return os.path.abspath(cwd)\n",
     "        return cwd\n"),
    ("a link's directory is resolved before the user answers (realpath on POSIX)",
     "        return os.path.abspath(cwd)\n",
     '        return os.path.realpath(cwd) if os.name == "posix" else os.path.abspath(cwd)\n'),
    ("a yes is sent back with the directory as the link gave it, not as said",
     '    if "cwd" in request:\n        request["cwd"] = _link_dir(request["cwd"])\n',
     ""),
    ("the question does not say where the session would run",
     '    if cwd:\n        what += f" in {_said(_link_dir(cwd))}"\n',
     ""),
    ("the question does not say whose account",
     '    if account:\n        what += f", of the account {_said(account)}"\n',
     ""),
    ("the question comes with nothing to send again",
     '        "request": request,\n',
     '        "request": {},\n'),
    ("what a link gave reaches the disk before the user answers (a UNC path)",
     "    if account is None and _UUID_RE.fullmatch(sid):\n",
     "    if True:\n"),
    ("a link's account is read from before the user answers",
     "    if account is None and _UUID_RE.fullmatch(sid):\n",
     "    if _UUID_RE.fullmatch(sid):\n"),
]

LINKACTIONS_APP_MUTATIONS = [
    ("the token an open's link carried is not sent back",
     "          const openMsg = { type: 'open', session_id: openSid, link: linkToken };\n",
     "          const openMsg = { type: 'open', session_id: openSid };\n"),
    ("a new's link is sent without the token it carried",
     "          send(cwd ? { type: 'new', cwd, link: linkToken }\n"
     "                   : { type: 'new', link: linkToken });\n",
     "          send(cwd ? { type: 'new', cwd } : { type: 'new' });\n"),
    ("the hub's question is not asked: yes, at once",
     "  function _askAboutLink(msg) {\n"
     "    _linkQuestion = Object.assign({}, msg.request || {});\n",
     "  function _askAboutLink(msg) {\n"
     "    _linkQuestion = Object.assign({}, msg.request || {});\n"
     "    return _answerLink(true);\n"),
    ("the question is asked with window.confirm",
     "  function _askAboutLink(msg) {\n"
     "    _linkQuestion = Object.assign({}, msg.request || {});\n",
     "  function _askAboutLink(msg) {\n"
     "    _linkQuestion = Object.assign({}, msg.request || {});\n"
     "    return _answerLink(window.confirm(msg.message));\n"),
    ("a yes is sent again unconfirmed",
     "      request.confirmed = true;\n",
     ""),
    ("a yes given while the socket is down is lost",
     "        _linkAnswer = request;\n        reconnect();\n",
     "        reconnect();\n"),
    ("a yes given while the socket is down waits for a reconnect that may not come",
     "        _linkAnswer = request;\n        reconnect();\n",
     "        _linkAnswer = request;\n"),
    ("a yes kept for the socket is never sent",
     "      if (_linkAnswer) {\n",
     "      if (false) {\n"),
    ("closing the question leaves it unanswered",
     "    if (_linkQuestion) _answerLink(false);\n",
     ""),
    ("a no leaves the address to ask again on a reload",
     "      _dropLaunchParams(u);\n"
     "      history.replaceState(null, '', u.toString());\n"
     "    } catch (_) {}\n"
     "    Lobby.showNotice('Nothing was opened",
     "      history.replaceState(null, '', u.toString());\n"
     "    } catch (_) {}\n"
     "    Lobby.showNotice('Nothing was opened"),
    ("the token stays in the address",
     "    for (const name of ['open', 'new', 'cwd', 'account', 'link']) u.searchParams.delete(name);\n",
     "    for (const name of ['open', 'new', 'cwd', 'account']) u.searchParams.delete(name);\n"),
]

LINKACTIONS_LOBBY_MUTATIONS = [
    ("the lobby's session links carry no token",
     "    if (account) url += '&account=' + encodeURIComponent(account);\n"
     "    return _withLink(url);\n",
     "    if (account) url += '&account=' + encodeURIComponent(account);\n"
     "    return url;\n"),
    ("the new session's link carries no token",
     "        const url = _withLink(cwd ? '/?new=1&cwd=' + encodeURIComponent(cwd) : '/?new=1');\n",
     "        const url = (cwd ? '/?new=1&cwd=' + encodeURIComponent(cwd) : '/?new=1');\n"),
    ("the token the hub gives is not kept",
     "    if (typeof msg.link === 'string') _linkToken = msg.link;\n",
     ""),
    ("an older hub's lobby links carry an empty token",
     "    return _linkToken ? url + '&link=' + encodeURIComponent(_linkToken) : url;\n",
     "    return url + '&link=' + encodeURIComponent(_linkToken);\n"),
    ("a phone's open in place carries no token",
     "    const m = { type: 'open', session_id: sid, link: _linkToken };\n",
     "    const m = { type: 'open', session_id: sid };\n"),
    ("a phone's new session in place carries no token",
     "          App.send(cwd ? { type: 'new', cwd: cwd, link: _linkToken }\n"
     "                       : { type: 'new', link: _linkToken });\n",
     "          App.send(cwd ? { type: 'new', cwd: cwd } : { type: 'new' });\n"),
]

SWITCHPAGE_MUTATIONS = [
    ("what the address asks is written as markup",
     "      el.querySelector('code').textContent =\n",
     "      el.querySelector('code').innerHTML =\n"),
    ("a line break or a direction override is shown as it came",
     "        value.replace(/[\\p{C}\\p{Z}]/gu, (c) => (c === ' ' ? c : '?'));\n",
     "        value;\n"),
    ("a no-break space, or another that is no line break, is shown as it came",
     "        value.replace(/[\\p{C}\\p{Z}]/gu, (c) => (c === ' ' ? c : '?'));\n",
     "        value.replace(/[\\p{C}\\p{Zl}\\p{Zp}]/gu, (c) => (c === ' ' ? c : '?'));\n"),
    ("the switch is a GET",
     "          method: 'POST',\n",
     "          method: 'GET',\n"),
    ("the switch is sent as the page loads",
     "    go.addEventListener('click', async () => {\n",
     "    setTimeout(async () => {\n"),
    ("a refusal of the route's is not said",
     "      else if (result && result.error) fail('Not switched: ' + result.error);\n",
     ""),
    ("a refusal of the hub's, no JSON, is called no answer",
     "      try { result = JSON.parse(text); } catch (e) { result = null; }\n",
     "      result = JSON.parse(text);\n"),
    ("a failed switch cannot be tried again",
     "      go.disabled = false;\n",
     ""),
]

# A --detach launch opens the browser only at a server that proves it is its
# child, and every launch opens it where the hub says.
# tests/test_detach_identity.py.
DETACH_IDENTITY_MUTATIONS = [
    ("anything that answers on the port is taken for the child (the bug)",
     "        if not _header_proves(answer, LAUNCH_PROOF_HEADER,\n"
     '                              _launch_proof(key, nonce, "127.0.0.1", port)):\n'
     "            return None\n",
     ""),
    ("another launch's child, or any hub of the user's, is taken for this one's",
     "        if not _header_proves(answer, LAUNCH_PROOF_HEADER,\n",
     "        if not _header_proves(answer, LOCAL_PROOF_HEADER,\n"),
    ("any header is taken for the child's proof",
     '    return hmac.compare_digest(given.encode("ascii", "replace"), proof.encode("ascii"))\n',
     "    return True\n"),
    ("the splash proves nothing",
     "                + _splash_proof(head[1:], conn, peer) +\n",
     "                + b\"\" +\n"),
    ("the splash proves it for another address",
     "                headers = _launch_headers(value.strip(), *conn.getsockname()[:2])\n",
     "                headers = _launch_headers(value.strip(), \"0.0.0.0\", 0)\n"),
    ("the splash proves it to anyone",
     "    if not (peer and _ip_in(str(peer[0]), _LOOPBACK_NETS)):\n        return b\"\"\n",
     ""),
    ("the hub proves nothing to its launch once the splash has handed over",
     "        return ([local] if local else []) + _launch_headers(nonce, server[0], server[1])\n",
     "        return [local] if local else []\n"),
    ("the child does not say where to open it",
     "    return [proof, (BROWSER_HOST_HEADER.lower().encode(\"ascii\"),\n"
     "                    _browser_host.encode(\"ascii\"))]\n",
     "    return [proof]\n"),
    ("the child says localhost whatever another program holds",
     "                    _browser_host.encode(\"ascii\"))]\n",
     "                    b\"localhost\")]\n"),
    ("the launch opens whatever host a hub says",
     '    return "localhost" if said == "localhost" else "127.0.0.1"\n',
     '    return said or "127.0.0.1"\n'),
    ("a hub that says nothing is opened at localhost",
     '    return "localhost" if said == "localhost" else "127.0.0.1"\n',
     '    return "127.0.0.1" if said == "127.0.0.1" else "localhost"\n'),
    ("the hub's whoami does not say where to open it",
     '        "browser_host": _browser_host,\n',
     ""),
    ("the hub opens itself at localhost whatever holds [::1]",
     '    _browser_host = "localhost" if six is not None else "127.0.0.1"\n',
     '    _browser_host = "localhost"\n'),
    ("a launch that joins a hub opens localhost, whatever the hub says (the third review's)",
     "    url = f\"http://{_browser_host_in(hub.get('browser_host'))}:{port}/?rid={rid}\"\n",
     "    url = f\"http://localhost:{port}/?rid={rid}\"\n"),
    ("a launch that joins opens where no hub said",
     "        _announce_joined(cfg.port, rid, cfg.open_browser, hub)\n",
     "        _announce_joined(cfg.port, rid, cfg.open_browser, {})\n"),
    ("a launch that joins once the port is found held joins no hub",
     "        if hub:\n            if _join_hub(cfg, join_account, hub):\n                break\n",
     "        if hub:\n            break\n"),
    ("a --detach launch opens localhost, whatever its child says",
     "        url = f\"http://{open_at or '127.0.0.1'}:{actual_port}\"\n",
     "        url = f\"http://localhost:{actual_port}\"\n"),
    ("a --detach launch that cannot tell gives an address another program may hold",
     "        url = f\"http://{open_at or '127.0.0.1'}:{actual_port}\"\n",
     "        url = f\"http://{open_at or 'localhost'}:{actual_port}\"\n"),
    # The launch binds the port, riding out one held as any launch does, and
    # hands it to its child, which serves it: never let go, and never another.
    ("the launch lets the port go for its child to bind",
     "                child_argv, child_env_vars, socks,\n",
     "                child_argv, child_env_vars, (),\n"),
    ("the child is handed its port as a restart's replacement, to wait for its launch to exit",
     "        return subprocess.Popen(args, env=env, **popen, **_inherit_sockets(env, socks))\n",
     "        return subprocess.Popen(args, env=env, **popen,\n"
     "                                **_inherit_sockets(env, socks, control=socks[0]))\n"),
    ("a child whose sockets could not be handed over is not said to be",
     '        log.warning("%s could not be started with the port\'s sockets (%s); "\n',
     '        log.info("%s could not be started with the port\'s sockets (%s); "\n'),
    ("a child started without the port's sockets is not said to leave it unguarded",
     '    log.warning("%s binds the port again itself, and until it has, the port is "\n',
     '    log.info("%s binds the port again itself, and until it has, the port is "\n'),
    ("a child that never started is said to leave the port unguarded",
     "    proc = subprocess.Popen(args, env=env, **popen)\n"
     '    log.warning("%s binds the port again itself, and until it has, the port is "\n'
     '                "unguarded", what)\n',
     '    log.warning("%s binds the port again itself, and until it has, the port is "\n'
     '                "unguarded", what)\n'
     "    proc = subprocess.Popen(args, env=env, **popen)\n"),
    ("the launch hands its child the port's socket, and not [::1]'s",
     "        socks = tuple(_the_ports_sockets(actual_port, sock))\n",
     "        socks = (sock,)\n"),
    ("the launch keeps its own copy of the port",
     "        for s in socks:\n            s.close()       # the child's now, or its to bind again\n",
     ""),
    ("a child that cannot be started at all ends the launch in a traceback",
     "        except Exception as exc:\n            # Not started even without the sockets",
     "        except ZeroDivisionError as exc:\n            # Not started even without the sockets"),
    ("a child that cannot be started leaves its output file behind",
     "            err_file.close()\n            with contextlib.suppress(OSError):\n"
     "                os.unlink(err_path)\n",
     "            err_file.close()\n"),
    ("a child that cannot be started leaves the launch holding the port",
     "            for s in socks:\n                s.close()\n"
     "            _stop_launch(f\"Failed to start: the headless server could not be started \"\n",
     "            _stop_launch(f\"Failed to start: the headless server could not be started \"\n"),
    ("a --detach launch whose port is held does not wait for the hub there",
     "    looked = not cfg.standalone and cfg.resume != _PICKER_SENTINEL\n",
     "    looked = not cfg.standalone and cfg.resume != _PICKER_SENTINEL and not cfg.detach\n"),
    ("a --detach launch's child binds its port again, and asks for a hub there",
     "    if not config.take_over and not detach_child:\n",
     "    if not config.take_over:\n"),
    ("a --detach launch's child does not serve what it was handed",
     "    handed_to_me = handed_over if config.take_over or detach_child else None\n",
     "    handed_to_me = handed_over if config.take_over else None\n"),
    ("a --detach launch's child is taken for any launch",
     "    detach_child = _launch_key is not None and not config.take_over\n",
     "    detach_child = False\n"),
    ("a --detach child whose port is held serves another, or joins the hub there",
     "    elif config.take_over or detach_child:\n",
     "    elif config.take_over:\n"),
    ("a hub's --log-file does not say where it went from a busy port",
     "    _file_log(logging.WARNING, \"launch: port %d is %s, so the hub serves on port %d \"\n"
     "              \"instead\", cfg.port, busy, actual)\n",
     ""),
    ("a launch dies printing a character its code page lacks",
     '        sys.stdout.reconfigure(errors="backslashreplace")\n',
     '        sys.stdout.reconfigure()\n'),
    ("a --detach child's notice lands after the traceback that follows it",
     "            sys.stdout.reconfigure(line_buffering=True)\n",
     "            pass\n"),
    ("every launch's stdout is line-buffered",
     "        if os.environ.get(DETACH_OUTPUT_ENV):\n"
     "            sys.stdout.reconfigure(line_buffering=True)\n",
     "        if True:\n"
     "            sys.stdout.reconfigure(line_buffering=True)\n"),
    ("the child keeps the key in its environment, for all it starts",
     "        _launch_key = bytes.fromhex(os.environ.pop(LAUNCH_KEY_ENV, \"\") or \"\") or None\n",
     "        _launch_key = bytes.fromhex(os.environ.get(LAUNCH_KEY_ENV, \"\") or \"\") or None\n"),
    ("a splash of no launch proves itself all the same",
     "    if key is None or not _NONCE_RE.fullmatch(nonce):\n",
     "    if not _NONCE_RE.fullmatch(nonce):\n"),
    ("the splash does not serve [::1]",
     "    listening = [sock, *more]\n",
     "    listening = [sock]\n"),
    # The wait as it was: over on the clock read after a look begun in time.
    ("a launch held up past its wait opens no browser at a child serving by then",
     "        for _ in _tries(waited, pause=0.1):\n"
     "            if proc.poll() is not None:\n                break\n"
     "            open_at = _detached_child_serving(actual_port, launch_key)\n"
     "            if open_at:\n                break\n",
     "        deadline = time.monotonic() + waited\n"
     "        while time.monotonic() < deadline:\n"
     "            if proc.poll() is not None:\n                break\n"
     "            open_at = _detached_child_serving(actual_port, launch_key)\n"
     "            if open_at:\n                break\n"
     "            time.sleep(0.1)\n"),
    # As before e45abf5: the child asked only before each look.
    ("a child that ended during its launch's last look is taken for one only slow",
     "            if proc.poll() is not None:\n                break\n"
     "            open_at = _detached_child_serving(actual_port, launch_key)\n"
     "            if open_at:\n                break\n"
     "        rc = None if open_at else proc.poll()\n",
     "            rc = proc.poll()\n            if rc is not None:\n                break\n"
     "            open_at = _detached_child_serving(actual_port, launch_key)\n"
     "            if open_at:\n                break\n"),
    # As in e45abf5: the wait's clock server's, its pause the time module's.
    ("the launch's wait for its child pauses on the time module, not server's",
     "        for _ in _tries(waited, pause=0.1):\n"
     "            if proc.poll() is not None:\n                break\n"
     "            open_at = _detached_child_serving(actual_port, launch_key)\n"
     "            if open_at:\n                break\n",
     "        import time as _time\n"
     "        for left in _tries(waited):\n"
     "            if proc.poll() is not None:\n                break\n"
     "            open_at = _detached_child_serving(actual_port, launch_key)\n"
     "            if open_at:\n                break\n"
     "            if left:\n                _time.sleep(0.1)\n"),
]

# The startup splash serves each connection by itself, reads its whole request
# within a wait a busy machine allows, and answers only that.
# tests/test_splash.py.
SPLASH_MUTATIONS = [
    ("connections are served one at a time, on the splash's own thread (the bug's way)",
     "            try:\n                thread.start()\n",
     "            try:\n                serve(conn, peer)\n"),
    ("a request is given the second it once was (the bug)",
     "_SPLASH_WAIT = 30.0\n",
     "_SPLASH_WAIT = 1.0\n"),
    ("a client that never sends is waited on as long as it stays connected",
     "            conn.settimeout(left)       # 0.0, the last: a look that waits for nothing\n",
     "            conn.settimeout(None)\n"),
    ("a connection whose request never comes is answered as if it asked for / (the bug)",
     "    else:\n        return          # closed, failed, or no whole head in time: unanswered\n",
     ""),
    ("a request is answered from its first chunk, its head not all there",
     '        if b"\\r\\n\\r\\n" in data or len(data) >= _SPLASH_HEAD_MAX:\n',
     "        if True:\n"),
    ("the wait for a request is over on the clock read after a read begun in time",
     "    for left in _tries(_SPLASH_WAIT):\n",
     "    deadline = time.monotonic() + _SPLASH_WAIT\n"
     "    while (left := deadline - time.monotonic()) > 0:\n"),
    ("a client's close is not seen, and its thread held until the wait is over",
     "        if not chunk:\n            return\n        yield chunk\n",
     "        yield chunk\n"),
    ("what a client sends after its request's head is left unread, and the answer reset",
     "        conn.shutdown(_socket.SHUT_WR)\n        for _ in _splash_reads(conn):\n"
     "            pass\n",
     "        conn.shutdown(_socket.SHUT_WR)\n"),
    ("the answer is not followed by the connection's end, until the client closes it",
     "        conn.shutdown(_socket.SHUT_WR)\n",
     ""),
    ("only 4 KiB of a request's head is read, as before (the bug)",
     "_SPLASH_HEAD_MAX = 65536\n",
     "_SPLASH_HEAD_MAX = 4096\n"),
    ("a head is read for as long as it goes on",
     '        if b"\\r\\n\\r\\n" in data or len(data) >= _SPLASH_HEAD_MAX:\n',
     '        if b"\\r\\n\\r\\n" in data:\n'),
    ("connections are served past the splash's slots",
     "        if len(serving) >= _SPLASH_CONNECTIONS:\n",
     "        if False:\n"),
    ("a connection still counts once it has been served",
     "        serving = [t for t in serving if t.is_alive()]\n",
     ""),
    ("with every slot taken, the splash waits for one past the hand-over's stop",
     "            serving[0].join(0.25)   # the next connection waits in the backlog\n",
     "            serving[0].join()\n"),
    ("a connection with no thread to be had ends the splash, dropped unanswered",
     "            try:\n                thread.start()\n            except RuntimeError:"
     "    # no thread to be had\n                serve(conn, peer)\n            else:\n"
     "                serving.append(thread)\n",
     "            thread.start()\n            serving.append(thread)\n"),
    ("a request after the hand-over is answered as the splash, not sent to uvicorn",
     "    if stopped.is_set():\n",
     "    if False:\n"),
    ("a 307 to a path that names a host sends the client to that host",
     '                + path.lstrip("/").encode("latin-1") +\n',
     '                + path[1:].encode("latin-1") +\n'),
    ("the answer is sent under the last read's timeout, which may be none",
     "        conn.settimeout(_SPLASH_WAIT)   # not the last read's, which may be none\n",
     ""),
]

# A file kept whole is put in its place, and read back, while Windows refuses
# for a moment: tried again off the event loop, once on it, and given up on in
# the end.  tests/test_file_replace.py, and test_repair_session_jsonl.py for
# the tool.
FILE_REPLACE_MUTATIONS = [
    ("a refusal is not tried again",
     "    for _ in range(_TRIES - 1 if not on_event_loop() else 0):\n",
     "    for _ in range(0):\n"),
    ("a refusal is waited on where an event loop runs, stalling the hub",
     "    for _ in range(_TRIES - 1 if not on_event_loop() else 0):\n",
     "    for _ in range(_TRIES - 1):\n"),
    ("a refusal is tried once more than a second's worth",
     "    for _ in range(_TRIES - 1 if not on_event_loop() else 0):\n",
     "    for _ in range(_TRIES if not on_event_loop() else 0):\n"),
    ("any refusal is taken for a file held open",
     "            if not held_open(exc):\n                raise\n",
     "            pass\n"),
    ("a refusal is waited out on every platform",
     '    if sys.platform != "win32":\n        return False\n',
     ""),
    ("a sharing violation is not taken for a file held open",
     "    return code == 32\n",
     "    return False\n"),
    ("an access denied is not taken for a file held open",
     "    if code == 5:\n",
     "    if code == 0:\n"),
    ("a folder or a read-only file in the way is waited on for a second",
     "        return not any(_denied_for_good(path) for path in (exc.filename, exc.filename2)\n"
     "                       if path is not None)\n",
     "        return True\n"),
    ("only the file renamed is looked at, not the one in its way",
     "for path in (exc.filename, exc.filename2)\n",
     "for path in (exc.filename,)\n"),
    ("a folder in the way is waited on for a second",
     "    return stat.S_ISDIR(st.st_mode) or bool(\n",
     "    return False or bool(\n"),
    ("a read-only file in the way is waited on for a second",
     '        getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY)\n',
     "        False)\n"),
    ("a refused rename is tried again at once",
     "        time.sleep(_WAIT_S)\n    return op(*args, **kwargs)",
     "        pass\n    return op(*args, **kwargs)"),
    ("the last try's refusal is swallowed",
     "    return op(*args, **kwargs)          # the last try: what it raises is raised\n",
     "    try:\n        return op(*args, **kwargs)\n    except OSError:\n        return None\n"),
    ("a refused rename is not tried again",
     "    _retrying(_rename, src, dst)\n",
     "    _rename(src, dst)\n"),
    ("a rename unless open passes a handle that shares deletion, as a POSIX rename does",
     "    _retrying(_replace, src, dst)\n",
     "    _retrying(_rename, src, dst)\n"),
    ("a rename unless open does not wait a moment's hold out",
     "    _retrying(_replace, src, dst)\n",
     "    _replace(src, dst)\n"),
    ("a refused read is not tried again",
     "    return _retrying(_open_whole, file, mode, **kwargs)\n",
     "    return _open_whole(file, mode, **kwargs)\n"),
    ("a kept file that is not there is taken for one that cannot be read",
     "    except FileNotFoundError:\n        return None\n    except ValueError:  ",
     "    except ValueError:  "),
    ("a kept file holding no JSON raises past every reader",
     "    except ValueError:                  # not JSON, UnicodeDecodeError among them\n"
     "        return None\n",
     ""),
    ("a kept file that cannot be read is taken for none, and saved over",
     "    except FileNotFoundError:\n        return None\n    except ValueError:  ",
     "    except OSError:\n        return None\n    except ValueError:  "),
    ("two writes at once share one temporary file",
     '    return path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")\n',
     '    return path.with_name(path.name + ".tmp")\n'),
    ("a temporary file's name is 37 characters longer than its file's, past what a "
     "deep working directory's record leaves",
     '    return path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")\n',
     '    return path.with_name(f"{path.name}.{secrets.token_hex(16)}.tmp")\n'),
    ("a temporary file's name is a character longer than it need be",
     '    return path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")\n',
     '    return path.with_name(f"{path.name}.{secrets.token_hex(4)}..tmp")\n'),
    ("a failed write's temporary file is left beside the file",
     "        tmp.unlink(missing_ok=True)\n",
     "        pass\n"),
    # The hub's reads refuse nobody's rename or removal.
    ("the hub's reads share no deletion, refusing another's rename and removal",
     "    _SHARE_ALL = 0x1 | 0x2 | 0x4       # FILE_SHARE_READ | _WRITE | _DELETE\n",
     "    _SHARE_ALL = 0x1 | 0x2\n"),
    ("a rename is refused by any handle on the file it renames over, as os.replace's is",
     "            info = _Info(_REPLACE_IF_EXISTS | _POSIX_SEMANTICS, None, units * 2, name)\n",
     "            info = _Info(_REPLACE_IF_EXISTS, None, units * 2, name)\n"),
    ("a name with a character past the BMP is sized by its characters, read past "
     "its buffer or refused",
     '            units = len(name.encode("utf-16-le", "surrogatepass")) // 2\n',
     "            units = len(name)\n"),
    ("a lone surrogate in a path is refused by the encoding that sizes it, raising "
     "past every caller's except OSError",
     'name.encode("utf-16-le", "surrogatepass")',
     'name.encode("utf-16-le")'),
    ("the name Windows reads to its NUL has no room for one",
     '                            ("FileName", ctypes.c_wchar * (units + 1))]\n',
     '                            ("FileName", ctypes.c_wchar * units)]\n'),
    ("a file system without POSIX renames is not renamed at all",
     "        if code not in _NO_POSIX_RENAME:\n",
     "        if True:\n"),
    ("any refusal of a POSIX rename is renamed over by os.replace instead",
     "        if code not in _NO_POSIX_RENAME:\n",
     "        if False:\n"),
    ("a refused rename does not name the file renamed over",
     "            raise OSError(None, ctypes.FormatError(code), src_s, code, dst_s)\n",
     "            raise OSError(None, ctypes.FormatError(code), src_s, code)\n"),
    ("a refused open does not name its file",
     "            raise OSError(None, exc.strerror, path, exc.winerror, other) from None\n",
     "            raise\n"),
    # A file missing while a rename over it is under way.
    ("a file missing while a rename over it is under way is taken for no file",
     "        if _replace_under_way(file):\n",
     "        if False:\n"),
    ("a file that is not there is taken for one being renamed over",
     "        if _replace_under_way(file):\n",
     "        if True:\n"),
    ("a rename under way is not waited out",
     "        except BeingReplaced:\n            pass\n",
     ""),
    ("a temporary file a write that died long ago left is taken for a rename under way",
     "            if abs(now - os.stat(tmp).st_mtime) < _FRESH_TMP_S:\n",
     "            if True:\n"),
    ("a rename's temporary file is not stamped as written as it begins: a writer "
     "late to its rename is taken, mid-rename, for one that died",
     "            if not _set_time(handle, None, None, ctypes.byref(now)):\n",
     "            if False:\n"),
    ("a rename's stamp counts from 1970 where a FILETIME counts from 1601, centuries old",
     "            ticks = round(time.time() * 10_000_000) + _FILETIME_1970\n",
     "            ticks = round(time.time() * 10_000_000)\n"),
    ("a rename's stamp is in microseconds where a FILETIME's units are 100 ns",
     "            ticks = round(time.time() * 10_000_000) + _FILETIME_1970\n",
     "            ticks = round(time.time() * 1_000_000) + _FILETIME_1970\n"),
    ("the handle a rename stamps its file through may not set its times",
     "            handle = _create(src_s, _DELETE | _SYNCHRONIZE | _WRITE_ATTRIBUTES,\n",
     "            handle = _create(src_s, _DELETE | _SYNCHRONIZE,\n"),
    ("a file that may be renamed but not have its times set is refused, its write lost",
     "            if exc.winerror != 5:\n                raise\n",
     "            raise\n"),
    ("a stamp that cannot be made ends the write without its rename",
     "                _unstamped_in.add(folder)\n",
     "                return\n"),
    ("a stamp that cannot be made is not warned of",
     "                log.log(logging.DEBUG if folder in _unstamped_in else logging.WARNING,\n",
     "                log.log(logging.DEBUG,\n"),
    ("a stamp that cannot be made is warned of at every write",
     "                log.log(logging.DEBUG if folder in _unstamped_in else logging.WARNING,\n",
     "                log.log(logging.WARNING,\n"),
    ("a temporary file written before the clock was set back is taken for a rename "
     "under way until the clock catches up",
     "            if abs(now - os.stat(tmp).st_mtime) < _FRESH_TMP_S:\n",
     "            if now - os.stat(tmp).st_mtime < _FRESH_TMP_S:\n"),
    # Whose write a temporary file is (writes_of, temporary_files): for
    # readers here, and session._a_write_beside.
    ("another file's temporary file is taken for this one's write",
     "            if os.path.normcase(n) == older or os.path.normcase(n).startswith(name)]\n",
     "            if True]\n"),
    ("an older hub's temporary file for an index is not taken for its write",
     "            if os.path.normcase(n) == older or os.path.normcase(n).startswith(name)]\n",
     "            if os.path.normcase(n).startswith(name)]\n"),
    ("the temporary file of a file whose name begins with this one's is taken for "
     "this one's write",
     '    name = os.path.normcase(p.name) + "."\n',
     "    name = os.path.normcase(p.name)\n"),
    ("a file of any kind beside a file is taken for a write of it",
     '        return [e.name for e in entries if os.path.normcase(e.name).endswith(".tmp")]\n',
     "        return [e.name for e in entries]\n"),
    ("a rename that ended before the look beside it is taken for no file",
     "    # beside it: once more, which raises FileNotFoundError if there is none.\n"
     "    return open_shared(file, mode, **kwargs)\n",
     "    # beside it: once more, which raises FileNotFoundError if there is none.\n"
     '    raise FileNotFoundError(errno.ENOENT, "missing", os.fsdecode(file))\n'),
    ("a reader takes a file missing from a folder it cannot list for one being "
     "renamed over",
     "    except OSError:\n        return False\n    now = time.time()\n",
     "    except OSError:\n        return True\n    now = time.time()\n"),
    # Lanes.
    ("what this hub asked of a lane and is not yet made is not what it reads",
     "    staged = _lanes.staged(file)\n",
     "    staged = None\n"),
    ("a removal that failed for good is not taken for made",
     "            return _REMOVED if key in self._unremoved else None\n",
     "            return None\n"),
    ("a file written after a removal that failed is taken for removed still",
     "                elif error is None:\n                    self._unremoved.pop(key, None)\n",
     "                elif False:\n                    self._unremoved.pop(key, None)\n"),
    ("a removal that failed for good is not tried again as the hub exits",
     "        for path in again:\n            self.submit(path, None)\n",
     "        for path in again:\n            pass\n"),
    ("a removal refused for good leaves the record as it was",
     "        if _emptied(path):\n",
     "        if False:\n"),
    ("a file emptied in place is not emptied",
     "            f.truncate(0)\n",
     "            pass\n"),
    ("a record emptied in place is not said in the log",
     '            log.warning("could not remove %s (%s): emptied it instead, which reads "\n'
     '                        "as none", path, exc)\n',
     ""),
    ("a removal neither made nor emptied is not said as an error",
     '        log.error("could not remove %s, nor empty it (%s): this hub takes it for "\n',
     '        log.debug("could not remove %s, nor empty it (%s): this hub takes it for "\n'),
    ("a write that fails is not said in the log",
     '            log.warning("could not write %s: %s", path, exc)\n',
     ""),
    ("every file is in one lane, and one held up holds up all",
     "        op = _Op(Path(path), data)\n        key = _key(path)\n",
     '        op = _Op(Path(path), data)\n        key = "every file"\n'),
    ("a lane makes each op waiting in its turn, a second each while its file is "
     "refused, the newest state last",
     "                ops = removals[-1] + 1 if removals else len(lane)\n"
     "                op = lane[ops - 1]\n",
     "                ops = 1\n                op = lane[0]\n"),
    ("a removal waiting is made for by the write after it, the file left as it was "
     "before the removal should that write fail, the removal answered with its outcome",
     "                ops = removals[-1] + 1 if removals else len(lane)\n",
     "                ops = len(lane)\n"),
    ("the ops a lane's last made for are never answered, their callers waiting for good",
     "                made = [lane.popleft() for _ in range(ops)]\n",
     "                made = [lane.popleft() for _ in range(ops)][-1:]\n"),
    ("an op asked while the lane makes another is dropped with those it made for",
     "                made = [lane.popleft() for _ in range(ops)]\n",
     "                made = [lane.popleft() for _ in range(len(lane))]\n"),
    ("a write asked off the event loop is not waited for",
     "    if _may_wait():\n        done.result()\n",
     "    pass\n"),
    ("a write asked on a lane's own thread is waited for, by the lane it waits for",
     '    return not on_event_loop() and not getattr(_on_a_lane, "flag", False)\n',
     "    return not on_event_loop()\n"),
    ("a removal that found no file says it removed one",
     "    except FileNotFoundError:\n        return False\n    except OSError as exc:\n        if _emptied",
     "    except FileNotFoundError:\n        return True\n    except OSError as exc:\n        if _emptied"),
]

FILE_REPLACE_SESSION_MUTATIONS = [
    ("a transcript's title is read with open(), refusing a move's Recycle Bin",
     '        with open_shared(jsonl, "rb") as fb:\n            if start > 0:\n',
     '        with jsonl.open("rb") as fb:\n            if start > 0:\n'),
    ("a transcript's records are read with open(), refusing a move's Recycle Bin",
     '    with open_shared(jsonl, "rb") as fb:\n        at = start\n',
     '    with jsonl.open("rb") as fb:\n        at = start\n'),
    ("a transcript's tail is read with open(), refusing a move's Recycle Bin",
     '        with open_shared(jsonl, "rb") as f:\n            start = max(0, size - tail_bytes)\n',
     '        with open(jsonl, "rb") as f:\n            start = max(0, size - tail_bytes)\n'),
    ("a transcript's directory is read with open(), refusing a move's Recycle Bin",
     '        with open_shared(jsonl, "r", encoding="utf-8", errors="replace") as f:\n',
     '        with jsonl.open(encoding="utf-8", errors="replace") as f:\n'),
    ("an emptied queue or background tasks are removed there and then, out of "
     "order with their writes",
     "        if not items:\n            remove(path)\n",
     "        if not items:\n            path.unlink(missing_ok=True)\n"),
    ("a moved record is removed there and then, out of order with its writes",
     '    return bool(remove(_session_record_file("moved", session_id, config_dir)))\n',
     '    _session_record_file("moved", session_id, config_dir).unlink(missing_ok=True)\n'
     "    return True\n"),
    ("the queue and background tasks are written there and then, out of order "
     "with their removal",
     "            write_whole(path, json.dumps({\"cwd\": cwd, \"session_id\": session_id,\n",
     "            (lambda p, d: p.write_bytes(d))(path, json.dumps({\"cwd\": cwd, "
     "\"session_id\": session_id,\n"),
    ("the title index is written there and then, its refusal not waited out",
     '        write_whole(_TITLE_INDEX_PATH, json.dumps(table).encode("utf-8"))\n',
     '        (lambda p, d: p.write_bytes(d))(_TITLE_INDEX_PATH, json.dumps(table).encode("utf-8"))\n'),
    ("the rename pins are written there and then, their refusal not waited out",
     '        write_whole(_RENAME_PIN_PATH, json.dumps(pins, indent=1).encode("utf-8"))\n',
     '        _RENAME_PIN_PATH.write_bytes(json.dumps(pins, indent=1).encode("utf-8"))\n'),
    ("the integrity index is written there and then, its refusal not waited out",
     '        write_whole(_INTEGRITY_INDEX_PATH, json.dumps(index).encode("utf-8"))\n',
     '        (lambda p, d: p.write_bytes(d))(_INTEGRITY_INDEX_PATH, json.dumps(index)'
     '.encode("utf-8"))\n'),
    ("the queue's and background tasks' read is not tried again",
     "        data = read_json(path)\n    except OSError:\n        return []\n",
     '        data = json.loads(path.read_text(encoding="utf-8"))\n'
     "    except OSError:\n        return []\n"),
    ("the title index's read is not tried again",
     "    data = read_json(_TITLE_INDEX_PATH)\n",
     '    data = json.loads(_TITLE_INDEX_PATH.read_text(encoding="utf-8"))\n'),
    ("the rename pins' read is not tried again",
     "        data = read_json(_RENAME_PIN_PATH)\n",
     '        data = json.loads(_RENAME_PIN_PATH.read_text(encoding="utf-8"))\n'),
    ("the integrity index's read is not tried again",
     "    data = read_json(_INTEGRITY_INDEX_PATH)\n",
     '    data = json.loads(_INTEGRITY_INDEX_PATH.read_text(encoding="utf-8"))\n'),
]

FILE_REPLACE_STORE_MUTATIONS = [
    ("a record store's clear is made there and then, out of order with its writes",
     "            remove(self.path_for(cwd, session_id))\n",
     "            self.path_for(cwd, session_id).unlink()\n"),
    ("a record store's record is written there and then, out of order with its clear",
     "            write_whole(self.path_for(cwd, session_id), data.encode(\"utf-8\"))\n",
     "            self.path_for(cwd, session_id).write_bytes(data.encode(\"utf-8\"))\n"),
    ("a record store's read is not tried again, and a wakeup or a resume is "
     "dropped",
     "        return read_json(path)\n",
     '        return json.loads(path.read_text(encoding="utf-8"))\n'),
]

SETTLE_FILES_MUTATIONS = [
    ("the lobby's Shut down stops no session's bridge, nor waits for its files' lanes",
     "        pass\n    await _stop_sessions_for_exit()\n    # Schedule a hard exit",
     "        pass\n    # Schedule a hard exit"),
    ("the auto-shutdown stops no session's bridge, nor waits for its files' lanes",
     "        await _stop_sessions_for_exit()\n        os._exit(0)\n",
     "        os._exit(0)\n"),
    ("a restart's old hub stops no session's bridge, nor waits for its files' lanes",
     "    await _stop_sessions_for_exit()\n    # Time for the restart's answer",
     "    # Time for the restart's answer"),
    ("Ctrl+C stops no session's bridge, its last saves never asked",
     "    await _stop_sessions_for_exit()\n    # Last, so that a shutdown that stalls says where.\n",
     "    await _settle_files()\n    # Last, so that a shutdown that stalls says where.\n"),
    ("the hub's exit waits for its files before its bridges' stops ask their last saves",
     "                      exc_info=outcome)\n    await _settle_files()\n",
     "                      exc_info=outcome)\n"),
    ("one session's bridge that fails to stop leaves the files unsettled, its error "
     "raised past the hub's exit",
     "                                    return_exceptions=True)\n",
     "                                    return_exceptions=False)\n"),
    ("a session's bridge that fails to stop as the hub exits is not said in the log",
     "            log.error(\"could not stop %s's bridge as the hub exits\", rt.rid,\n",
     "            log.debug(\"could not stop %s's bridge as the hub exits\", rt.rid,\n"),
    ("the hub's exit stops its sessions' bridges one after another, a hub of many "
     "outrunning a restart's exit deadline",
     "    outcomes = await asyncio.gather(*(rt.bridge.stop(hub_exiting=True) for rt in stopping),\n"
     "                                    return_exceptions=True)\n",
     "    outcomes = []\n"
     "    for rt in stopping:\n"
     "        outcomes += await asyncio.gather(rt.bridge.stop(hub_exiting=True),\n"
     "                                         return_exceptions=True)\n"),
    ("a hub's exit waits for none of its files' lanes",
     "    if not await asyncio.to_thread(file_replace.drain, _SETTLE_FILES_S):\n",
     "    if not True:\n"),
]

# A wakeup cleared through a hold the clear cannot wait out is not run again
# at the next start.  tests/test_wakeup_store.py.
FILE_REPLACE_WAKEUP_MUTATIONS = [
    ("a removal refused for good leaves the record as it was",
     "        if _emptied(path):\n",
     "        if False:\n"),
]

FILE_REPLACE_COPY_MUTATIONS = [
    ("a copy's source is read with open(), refusing a move's Recycle Bin",
     '        with open_shared(src_jsonl, "r", encoding="utf-8", errors="replace") as fin, \\\n',
     '        with src_jsonl.open(encoding="utf-8", errors="replace") as fin, \\\n'),
    ("a session copy's writes at once share one temporary file",
     "    tmp = temp_beside(dest_jsonl)\n",
     '    tmp = dest_jsonl.with_name(dest_jsonl.name + ".tmp")\n'),
    ("a session copy's rename is not tried again",
     "        replace_retrying(tmp, dest_jsonl)\n",
     "        os.replace(tmp, dest_jsonl)\n"),
]

FILE_REPLACE_REPAIR_MUTATIONS = [
    ("a rewrite's rename is not tried again",
     "        replace_unless_open(tmp, path)\n",
     '        __import__("os").replace(tmp, path)\n'),
    ("a rewrite is put in place while a CLI holds the transcript sharing deletion, "
     "all it writes after lost",
     "        replace_unless_open(tmp, path)\n",
     '        __import__("file_replace").replace_retrying(tmp, path)\n'),
    ("a rename that gives up ends in a traceback",
     "        replace_unless_open(tmp, path)\n    except OSError as exc:\n",
     "        replace_unless_open(tmp, path)\n    except ZeroDivisionError as exc:\n"),
    ("a rewrite not put in place is left beside the transcript",
     "            tmp.unlink(missing_ok=True)\n        except OSError as left:\n",
     "            pass\n        except OSError as left:\n"),
    ("a relink not put in place says it was",
     '    if not put_in_place(tmp, path):\n        return 1\n    print("  verified; replaced.")\n',
     '    put_in_place(tmp, path)\n    print("  verified; replaced.")\n'),
    ("a repair not put in place says it was",
     '    if not put_in_place(tmp, path):\n        return 1\n    print(f"  verified; replaced. ',
     '    put_in_place(tmp, path)\n    print(f"  verified; replaced. '),
]

# The session picker's copy, made on its screens' event loop, waits a
# refusal out all the same.  tests/test_file_replace.py.
# The rename pins are one file for every hub of the user's: a rename is pinned
# in it as it is, and one this hub cannot read is neither saved over nor kept
# as an empty table.  tests/test_session_titles.py.
PINS_MUTATIONS = [
    ("a pin file that cannot be read is taken for an empty table, and saved over",
     "        data = read_json(_RENAME_PIN_PATH)\n    except OSError:\n        return None\n",
     "        data = read_json(_RENAME_PIN_PATH)\n    except OSError:\n        return {}\n"),
    ("a pin file refused once is kept as an empty table for the rest of the run",
     "            return {}\n        _rename_pins = pins\n",
     "            pins = {}\n        _rename_pins = pins\n"),
    ("a pin file refused for good off the event loop is waited on for every title",
     "            if not on_event_loop():\n                _rename_pins_failed_at = time.monotonic()\n",
     ""),
    ("a pin file refused once on the event loop is left unread for a while",
     "            if not on_event_loop():\n",
     "            if True:\n"),
    ("a pin file refused for good is never read again",
     "        if failed is not None and time.monotonic() - failed < _PINS_REREAD_S:\n",
     "        if failed is not None:\n"),
    ("a pin dropped is the file's pin, whatever it is: another hub's newer one",
     "            if kept.get(key) == pin:\n                kept.pop(key)\n",
     "            if True:\n                kept.pop(key, None)\n"),
    ("a pin made since is not judged in its turn: the file's title wins",
     "            _rename_pin_lock.release()\n        pins = kept\n",
     "            _rename_pin_lock.release()\n        return custom\n"),
    ("a title looked up on the event loop waits for a rename's pin lock, every tab "
     "frozen while the rename waits out a refused pin file",
     "        if not _rename_pin_lock.acquire(blocking=not on_event_loop()):\n",
     "        if not _rename_pin_lock.acquire(blocking=True):\n"),
    ("a title looked up between a rename's append and its pin drops the old pin",
     "    with _rename_pin_lock:                  # appended and pinned as one\n",
     "    if True:\n"),
    ("a rename is pinned in this hub's copy of the table, losing the pins "
     "another hub made since",
     "        pins = _read_rename_pins()\n        if pins is None:\n            log.warning(",
     "        pins = _load_rename_pins()\n        if pins is None:\n            log.warning("),
    ("a pin is dropped from this hub's copy of the table, losing the pins "
     "another hub made since",
     "        kept = _read_rename_pins()\n",
     "        kept = _load_rename_pins()\n"),
    ("a rename keeps the pins of transcripts that are gone: the file only ever grows",
     "    _prune(_RENAME_PIN_PATH, _read_rename_pins, indent=1, lock=_rename_pin_lock)\n",
     ""),
    ("a rename looks at the pins' transcripts holding its locks: a title looked up "
     "off the event loop waits out every look",
     "        _append_title(jsonl, session_id, title)\n"
     "    _prune(_RENAME_PIN_PATH, _read_rename_pins, indent=1, lock=_rename_pin_lock)\n",
     "        _append_title(jsonl, session_id, title)\n"
     "        with _rename_pin_lock:\n"
     "            _prune(_RENAME_PIN_PATH, _read_rename_pins, indent=1)\n"),
    ("a rename's pruning reads and writes the pin file without the pin lock: a pin "
     "this hub makes or drops between the two is lost",
     "    _prune(_RENAME_PIN_PATH, _read_rename_pins, indent=1, lock=_rename_pin_lock)\n",
     "    _prune(_RENAME_PIN_PATH, _read_rename_pins, indent=1)\n"),
]

# The title and integrity indexes are every hub's of the user's: one that
# cannot be read is not saved over, a write keeps what the file holds, and
# drops the entries of transcripts that are gone -- not of those missing only
# for now (session._gone_transcripts) -- after its write, outside its locks,
# looked at before the file written over is read, and at most every so often
# (session._prune).
# tests/test_session_titles.py, tests/test_session_integrity.py.
INDEXES_MUTATIONS = [
    ("a title index flush saves this hub's table over every hub's",
     "        table = {**_read_title_index(), **scanned}\n",
     "        table = scanned\n"),
    ("a title index flush keeps the entries of transcripts that are gone: the file "
     "only ever grows",
     "    _prune(_TITLE_INDEX_PATH, _read_title_index)\n",
     ""),
    ("a title index flush looks only at its own scans: the entries of transcripts "
     "other hubs scanned, gone since, stay",
     "    _prune(_TITLE_INDEX_PATH, _read_title_index)\n",
     "    _prune(_TITLE_INDEX_PATH, lambda: dict(scanned))\n"),
    ("a title index flush drops what this hub has not loaded: another hub's titles "
     "flushed since",
     "        table = {**_read_title_index(), **scanned}\n",
     "        table = {k: v for k, v in {**_read_title_index(), **scanned}.items()\n"
     "                 if k in _title_index}\n"),
    ("a title index flush puts back the entries this hub only loaded, older than "
     "another hub's",
     "        scanned = {k: _title_index[k] for k in _title_index_dirty if k in _title_index}\n",
     "        scanned = dict(_title_index)\n"),
    ("a title index flush that cannot be written forgets what it was to write",
     "            _title_index_dirty |= scanned.keys()\n",
     "            pass\n"),
    ("a title scanned is never flushed",
     "        _title_index_dirty.add(key)\n",
     "        pass\n"),
    ("a title index that cannot be read fails every title lookup",
     "    except OSError:\n        _title_index = {}\n",
     "    except ZeroDivisionError:\n        _title_index = {}\n"),
    ("a session's scan is kept in an index of its own, every other session's lost",
     "        index = _read_integrity_index()\n        index[str(path)] = entry\n",
     "        index = {}\n        index[str(path)] = entry\n"),
    ("an integrity index that cannot be read is saved over with one scan",
     "        index = _read_integrity_index()\n        index[str(path)] = entry\n",
     "        try:\n            index = _read_integrity_index()\n        except OSError:\n"
     "            index = {}\n        index[str(path)] = entry\n"),
    ("a check of a session whose index cannot be read fails, unscanned",
     "            entry = _read_integrity_index().get(str(path))\n        except OSError:\n",
     "            entry = _read_integrity_index().get(str(path))\n"
     "        except ZeroDivisionError:\n"),
    ("a check keeps the scans of transcripts that are gone: the file only ever grows",
     "    _prune(_INTEGRITY_INDEX_PATH, _read_integrity_index, done=_older_hubs_done)\n",
     ""),
    ("a check keeps an older hub's scans for good: the keys it no longer writes",
     "    _prune(_INTEGRITY_INDEX_PATH, _read_integrity_index, done=_older_hubs_done)\n",
     "    _prune(_INTEGRITY_INDEX_PATH, _read_integrity_index)\n"),
    ("a check looks at the transcripts holding the lock every check takes turns on",
     "    _prune(_INTEGRITY_INDEX_PATH, _read_integrity_index, done=_older_hubs_done)\n",
     "    with _integrity_lock:\n"
     "        _prune(_INTEGRITY_INDEX_PATH, _read_integrity_index, done=_older_hubs_done)\n"),
    ("a session's scan is kept under its session id, a key no check prunes as "
     "a transcript's, nor finds",
     "        index[str(path)] = entry\n",
     "        index[path.stem] = entry\n"),
    ("a check looks its session's scan up by session id, and walks it again each time",
     "            entry = _read_integrity_index().get(str(path))\n",
     "            entry = _read_integrity_index().get(path.stem)\n"),
    # A pruning (_prune): how often, when taken for made, in what order.
    ("the transcripts are looked at at every write: a stat each, every few seconds "
     "while a lobby is open",
     "    if last is not None and time.monotonic() - last < _PRUNE_EVERY_S:\n",
     "    if False:\n"),
    ("the transcripts are looked at at a hub's first write only",
     "    if last is not None and time.monotonic() - last < _PRUNE_EVERY_S:\n",
     "    if last is not None:\n"),
    ("a pruning that could not read or write its file is taken for made, the next "
     "an hour on",
     "        return\n    try:\n        table = read()\n",
     "        return\n    _pruned_at[index] = time.monotonic()\n    try:\n        table = read()\n"),
    ("a pruning writes back the file as it was before its looks: another hub's "
     "write meanwhile is lost",
     "        if gone:\n            with lock:\n                table = read()\n"
     "                if table is None:\n                    return\n",
     "        if gone:\n            with lock:\n"),
    ("a pruning keeps nothing missing that moment: a drive not mounted, a rename "
     "over it under way",
     "                kept = {k: v for k, v in table.items() if k not in gone}\n",
     "                kept = {k: v for k, v in table.items() if os.path.exists(k)}\n"),
    ("a writer on the event loop fails only when a pruning is due, once an hour",
     "    assert not on_event_loop(), \"an index's transcripts are looked at off the "
     "event loop\"\n    last = _pruned_at.get(index)\n"
     "    if last is not None and time.monotonic() - last < _PRUNE_EVERY_S:\n"
     "        return\n",
     "    last = _pruned_at.get(index)\n"
     "    if last is not None and time.monotonic() - last < _PRUNE_EVERY_S:\n"
     "        return\n"
     "    assert not on_event_loop(), \"an index's transcripts are looked at off the "
     "event loop\"\n"),
    ("a flush on the event loop fails before its write, its scans never flushed",
     "        _title_index_dirty = set()\n    try:\n"
     "        table = {**_read_title_index(), **scanned}\n",
     "        _title_index_dirty = set()\n    _prune(_TITLE_INDEX_PATH, _read_title_index)\n"
     "    try:\n        table = {**_read_title_index(), **scanned}\n"),
    ("a title or a pin under a key that is no path is taken for an older hub's "
     "session id, and dropped",
     "            if done is not None and done(entry):\n",
     "            if done is None or done(entry):\n"),
    # Which transcripts are gone (_gone_transcripts), for all three files.
    ("a transcript that cannot be looked at is taken for one not there",
     "        return True\n    except (FileNotFoundError, ValueError):\n        pass\n"
     "    except OSError:\n        return None\n",
     "        return True\n    except (FileNotFoundError, ValueError):\n        pass\n"
     "    except OSError:\n        return False\n"),
    ("a key that names no file a file can have fails the write",
     "        return True\n    except (FileNotFoundError, ValueError):\n        pass\n",
     "        return True\n    except FileNotFoundError:\n        pass\n"),
    ("a key that names no file a file can have fails the write, at the look at the "
     "link it might be",
     "        target = os.readlink(path)\n    except (FileNotFoundError, ValueError):\n",
     "        target = os.readlink(path)\n    except FileNotFoundError:\n"),
    ("a link whose target is not there -- to a drive not mounted -- is taken for a "
     "folder deleted",
     "    return False if held_in != held_in.parent and _there(held_in) else None\n",
     "    return False\n"),
    ("a link to a folder deleted keeps its entries for good",
     "    return False if held_in != held_in.parent and _there(held_in) else None\n",
     "    return None\n"),
    ("a link to a folder straight under a drive's root is taken for one deleted: the "
     "letter may name another volume for now",
     "    return False if held_in != held_in.parent and _there(held_in) else None\n",
     "    return False if _there(held_in) else None\n"),
    ("a folder on the way that cannot be looked at is taken for one not there",
     "        if found is not False:\n            return bool(found)\n",
     "        if found:\n            return True\n"),
    ("a folder on the way that cannot be looked at is taken for ground that is there",
     "        if found is not False:\n            return bool(found)\n",
     "        if found is not False:\n            return True\n"),
    ("a transcript on a drive not mounted is taken for one deleted with its account",
     "            return bool(found)\n    return False\n",
     "            return bool(found)\n    return True\n"),
    ("a transcript deleted with its project folder is never dropped",
     "    for each in (folder, *folder.parents[:2]):\n",
     "    for each in (folder,):\n"),
    ("a transcript deleted with its account's projects is never dropped",
     "    for each in (folder, *folder.parents[:2]):\n",
     "    for each in (folder, *folder.parents[:1]):\n"),
    ("an account's folder moved away, or a drive letter naming another volume for "
     "now, is taken for an account deleted: its pins dropped",
     "    for each in (folder, *folder.parents[:2]):\n",
     "    for each in (folder, *folder.parents):\n"),
    ("a project folder that cannot be listed is taken for one with no rename under way",
     "    if names is None:\n        return True\n",
     "    if names is None:\n        names = []\n"),
    ("a transcript missing while a rename over it is under way is taken for gone",
     "            if now - os.stat(tmp).st_mtime < _DIED_WRITE_S:\n",
     "            if False:\n"),
    ("a write that died beside a transcript deleted since keeps its entries for good",
     "            if now - os.stat(tmp).st_mtime < _DIED_WRITE_S:\n",
     "            if True:\n"),
    ("the repair tool's rewrite, put in place after minutes of verifying, is taken "
     "for a write that died",
     "            if now - os.stat(tmp).st_mtime < _DIED_WRITE_S:\n",
     "            if now - os.stat(tmp).st_mtime < 10:\n"),
    ("an older hub's scans are dropped while it may still use them",
     "    return time.time() - fingerprint[1] / 1e9 > _OLDER_HUBS_S\n",
     "    return True\n"),
    ("an older hub's scans are kept for good",
     "    return time.time() - fingerprint[1] / 1e9 > _OLDER_HUBS_S\n",
     "    return False\n"),
    ("an older hub's scan with no fingerprint to tell is kept for good",
     "        return True\n    return time.time() - fingerprint[1]",
     "        return False\n    return time.time() - fingerprint[1]"),
    ("a key that is no path is looked for as a file in the hub's working directory",
     "        if not os.path.isabs(key):\n",
     "        if False:\n"),
    ("the transcripts are looked at on the event loop, stalling everything it serves",
     "    assert not on_event_loop(), \"an index's transcripts are looked at off the "
     "event loop\"\n",
     ""),
    ("each folder is looked at once for every transcript in it",
     "    there = functools.cache(_there)\n",
     "    there = _there\n"),
    ("a transcript on ground that cannot be looked at is looked at itself",
     "        if _ground(p.parent, there) and _there(p) is False:\n",
     "        if _there(p) is False and _ground(p.parent, there):\n"),
    ("a folder is listed once for each transcript missing from it",
     "    for folder, keys in missing.items():\n",
     "    for folder, keys in [(f, [k]) for f, ks in missing.items() for k in ks]:\n"),
    ("a transcript deleted with its project folder is taken for one in a folder that "
     "cannot be listed",
     "        if there(folder):\n",
     "        if True:\n"),
    ("a rename over a transcript that ended between the looks is taken for gone",
     "                    if not _a_write_beside(Path(k), names) and _there(Path(k)) is False)\n",
     "                    if not _a_write_beside(Path(k), names))\n"),
]

FILE_REPLACE_PICKER_MUTATIONS = [
    ("the picker's copy is made on its event loop, where nothing is waited out",
     "    await asyncio.to_thread(copy)\n",
     "    copy()\n"),
    ("the picker's copy is not noted",
     "        note_copy(src_session, new_id, src_dir, dst_dir)\n",
     ""),
]

# A launch whose port is busy joins the user's hub there, refuses to start
# (external access on, --trust-tailscale, --port given), or moves, naming
# what holds the port; --port 0 is a port the system picks.
# tests/test_busy_port.py.
BUSY_PORT_MUTATIONS = [
    ("a hub that moves does not say where it went",
     "        save_moved_hub(cfg.port, actual)\n",
     "        pass\n"),

    ("a later launch does not look where it went",
     "    moved_live = moved is not None and _join_moved_hub(cfg, join_account, moved)\n",
     "    moved_live = False\n"),

    ("a launch that keeps its port goes where a hub moved",
     "             if looked and not hub and not _launch_keeps_its_port(cfg) else None)\n",
     "             if looked and not hub else None)\n"),

    ("a record where no hub of the user's answers is kept",
     "    forget_moved_hub(cfg.port, port)\n    return False\n",
     "    return False\n"),

    ("the hub that moved is asked for the session on the port it left",
     "            if _join_hub(dataclasses.replace(cfg, port=port), join_account, there):\n",
     "            if _join_hub(cfg, join_account, there):\n"),

    ("a moved hub still starting is forgotten, not waited for",
     "        elif there is not None or _port_holder(port) is None:\n",
     "        else:\n"),

    ("what proves nothing where the hub moved stops the launch",
     "        except LaunchRefused:\n            there = False               # never a hub of the user's\n",
     "        except LaunchRefused as exc:\n            _stop_launch(str(exc), dialog=False)\n"),

    ("a moved hub that could not open the session is recorded over",
     "    if not moved_live:\n        try:\n            save_moved_hub(cfg.port, actual)\n",
     "    if True:\n        try:\n            save_moved_hub(cfg.port, actual)\n"),

    ("a --detach launch starts its headless child signed out, binding its port with "
     "no sign-in first",
     "            _ensure_logged_in(block=True, api_key=config.api_key,\n"
     "                              before_login=join_first if joins and config.port else None)\n",
     "            pass\n"),
    ("a signed-out --detach launch signs in before it looks for the hub on its port, "
     "minutes in its terminal before it joins",
     "before_login=join_first if joins and config.port else None)\n",
     "before_login=None)\n"),
    ("a hub a signed-out --detach launch found unable to open the session is looked for "
     "and asked again after the sign-in",
     "        if not hub:\n            try:\n",
     "        if True:\n            try:\n"),
    ("a hub of the user's that could not open the session is said as no hub, its port to be freed",
     "    elif hub:\n        # A hub of the user's that could not open the session, and said why:\n",
     "    elif False:\n        # A hub of the user's that could not open the session, and said why:\n"),
    ("a port no program listens on is said held by something",
     "    return \", \".join(names) or None\n",
     "    return \", \".join(names) or \"nothing\"\n"),
    ("a port no program holds is to be freed",
     "    if holder is None:\n        then = \"Give another port with --port\"\n",
     "    if False:\n        then = \"Give another port with --port\"\n"),
    ("a refused listen escapes every caller as a plain OSError",
     "            sock.listen(128)\n        except OSError as exc:\n            sock.close()\n"
     "            if not left:\n                raise PortUnavailable(port, exc) from exc\n"
     "            continue\n",
     "        except OSError as exc:\n            sock.close()\n"
     "            if not left:\n                raise PortUnavailable(port, exc) from exc\n"
     "            continue\n        sock.listen(128)\n"),
    ("a busy port is moved off by _bind_port itself (the old fallback)",
     "                raise PortUnavailable(port, exc) from exc\n",
     "                sock = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)\n"
     "                sock.bind((host, 0))\n                return sock, sock.getsockname()[1]\n"),
    ("a port bound after a refusal is held by _bind_port's finished frame",
     "            if not left:\n                raise PortUnavailable(port, exc) from exc\n",
     "            refused = exc\n"
     "            if not left:\n                raise PortUnavailable(port, refused) from refused\n"),
    ("a launch with external access on moves off its port",
     "    if cfg.external_access:\n        return (\"external access is on",
     "    if False:\n        return (\"external access is on"),
    ("a launch with --trust-tailscale moves off its port",
     "    if cfg.trust_tailscale:\n",
     "    if False:\n"),
    ("a launch given --port moves off it",
     "    if cfg.port_given:\n",
     "    if False:\n"),
    ("a plain launch refuses a busy port too",
     "                \"where it was asked to be\")\n    return None\n",
     "                \"where it was asked to be\")\n    return \"made up\"\n"),
    ("a launch that keeps its port refuses before waiting for its hub there",
     "    looked = not cfg.standalone and cfg.resume != _PICKER_SENTINEL\n",
     "    looked = (not cfg.standalone and cfg.resume != _PICKER_SENTINEL\n"
     "              and not _launch_keeps_its_port(cfg))\n"),
    ("a port let go while the launch waits is not bound, but refused or moved off",
     "        with contextlib.suppress(PortUnavailable):\n"
     "            sock, _bound = _bind_port(\"0.0.0.0\", cfg.port)\n"
     "            return sock, cfg\n"
     "        if not left:\n",
     "        if not left:\n"),
    # Each look follows a bind that found the port held: a port let go is
    # taken with no look at it, which Windows takes a second over.
    ("a port let go while the launch waits is looked at before it is bound",
     "        with contextlib.suppress(PortUnavailable):\n"
     "            sock, _bound = _bind_port(\"0.0.0.0\", cfg.port)\n"
     "            return sock, cfg\n"
     "        if not left:\n"
     "            break\n"
     "        hub = _hub_on(cfg.port, cfg.open_browser)\n",
     "        if not left:\n"
     "            break\n"
     "        hub = _hub_on(cfg.port, cfg.open_browser)\n"
     "        with contextlib.suppress(PortUnavailable):\n"
     "            sock, _bound = _bind_port(\"0.0.0.0\", cfg.port)\n"
     "            return sock, cfg\n"),
    # The wait as it was: over on the clock read after a bind begun in time.
    ("a launch held up past its wait refuses or moves off a port let go meanwhile",
     "    for left in _tries(_JOIN_WAIT if looked and hub is None else 0.0):\n"
     "        with contextlib.suppress(PortUnavailable):\n"
     "            sock, _bound = _bind_port(\"0.0.0.0\", cfg.port)\n"
     "            return sock, cfg\n"
     "        if not left:\n",
     "    deadline = time.monotonic() + (_JOIN_WAIT if looked and hub is None else 0.0)\n"
     "    while True:\n"
     "        with contextlib.suppress(PortUnavailable):\n"
     "            sock, _bound = _bind_port(\"0.0.0.0\", cfg.port)\n"
     "            return sock, cfg\n"
     "        if time.monotonic() >= deadline:\n"),
    ("a hub that could not open the session is asked again as the launch waits",
     "(_JOIN_WAIT if looked and hub is None else 0.0)",
     "(_JOIN_WAIT if looked else 0.0)"),
    ("a hub found as the launch waits is asked again once it could not open the session",
     "            if _join_hub(cfg, join_account, hub):\n                break\n",
     "            if _join_hub(cfg, join_account, hub):\n                pass\n"),
    ("a launch whose hub could not open the session says it starts a server of its own",
     "    _file_log(logging.WARNING, \"launch: the hub on port %d could not open the session\",\n",
     "    print(\"Hub was running but couldn't open the session -- starting a \"\n"
     "          \"separate server.\")\n"
     "    _file_log(logging.WARNING, \"launch: the hub on port %d could not open the session\",\n"),
    # A join that got no answer is no hub's refusal: waited for, and asked again.
    ("a join that got no answer is taken for a hub that could not open the session",
     "    except JoinUnanswered:\n        return False\n",
     "    except JoinUnanswered:\n        return True\n"),
    ("a launch's request that got no answer is taken for the hub's answer",
     "    except Exception as exc:\n        log.warning(\"hub session launch failed: %s\", exc)\n"
     "        raise JoinUnanswered(str(exc)) from exc\n",
     "    except Exception as exc:\n        log.warning(\"hub session launch failed: %s\", exc)\n"
     "        return None\n"),
    ("a join with no answer at the first look is not waited for",
     "    if not _join_hub(cfg, join_account, hub):\n        return None\n",
     "    _join_hub(cfg, join_account, hub)\n"),
    ("a hub that never answered the launch is said as one that could not open the session",
     "            hub = None                  # no answer: not one that could not open it\n",
     ""),
    ("the refusal does not say what holds the port",
     "        _stop_launch(f\"Port {cfg.port} is {busy}, so orchestrator2 does not start: \"\n",
     "        _stop_launch(f\"Port {cfg.port} is busy, so orchestrator2 does not start: \"\n"),
    ("the refusal ends the launch well",
     "                     dialog=cfg.open_browser, code=1)\n    sock, actual = ",
     "                     dialog=cfg.open_browser, code=0)\n    sock, actual = "),
    ("the external-access refusal does not say to move the forward with it",
     "                        \"it)\" if cfg.external_access else \"\") + \".\",\n",
     "                        \"it)\" if False else \"\") + \".\",\n"),
    ("a move does not say what held the port",
     "    print(f\"Port {cfg.port} is {busy}, so orchestrator2 starts on port {actual} instead.\")\n",
     "    print(f\"Port {cfg.port} is busy, so orchestrator2 starts on port {actual} instead.\")\n"),
    ("--port 0 is served as port 0, not the port the system picked",
     "                config = dataclasses.replace(config, port=actual)\n",
     ""),
    ("a --port 0 the system has none to give for is waited on as a port held",
     "                if config.port == 0:\n                    raise\n",
     "                pass\n"),
    # A launch binds its port before anything else: bound, there is no hub
    # to look for, and that socket is the one served.
    ("the launch looks for a hub before it binds its port, and binds it after (the bug)",
     "                sock, actual = _bind_port(\"0.0.0.0\", config.port)\n"
     "                config = dataclasses.replace(config, port=actual)\n",
     "                pass\n"),
    ("the launch binds its port again to serve, beside the socket it bound first",
     "    elif sock is None:\n        # Held at the launch's bind",
     "    else:\n        # Held at the launch's bind"),
    ("a restart's replacement binds its port as a launch does, and looks for a hub there",
     "    if not config.take_over and not detach_child:\n",
     "    if not detach_child:\n"),
    ("a restart's replacement whose port is held is taken for a launch",
     "    elif config.take_over or detach_child:\n",
     "    elif detach_child:\n"),
    ("what holds a port is not named",
     "            names.append(f\"{psutil.Process(pid).name()} (pid {pid})\")\n",
     "            names.append(f\"process {pid}\")\n"),
    ("a listener the system names no process for is not said",
     "    if unnamed:\n        names.append(\"another user's program\")\n",
     ""),
    ("a process listening twice on the port is named twice",
     "        elif conn.pid not in pids:\n",
     "        else:\n"),
    ("a connection on the port is taken for what holds it",
     "        if conn.status != psutil.CONN_LISTEN or not conn.laddr or conn.laddr.port != port:\n",
     "        if not conn.laddr or conn.laddr.port != port:\n"),
    ("a system that will not say ends the launch in a traceback",
     "    except Exception:               # psutil not let look (macOS), or missing\n",
     "    except ZeroDivisionError:\n"),
]

BUSY_PORT_CONFIG_MUTATIONS = [
    ("the default port counts as given",
     "        port_given=args.port is not None,\n",
     "        port_given=True,\n"),
    ("a port given counts as the default",
     "        port_given=args.port is not None,\n",
     "        port_given=False,\n"),
    ("a port out of range reaches the bind",
     "    if not 0 <= port <= 65535:\n",
     "    if False:\n"),
    ("a port that is no number is refused naming the type's function",
     "    try:\n        port = int(text)\n    except ValueError:\n"
     "        raise argparse.ArgumentTypeError(f\"not a whole number: {text!r}\") from None\n",
     "    port = int(text)\n"),
]

# A ⟳ Restart hands its port to the replacement, or is called off: the old
# hub serves until the replacement is ready, stops accepting, and leaves
# once it proves it serves the same port; a replacement handed no sockets
# binds the port once the old hub lets it go.  tests/test_restart_handover.py.
RESTART_HANDOVER_MUTATIONS = [
    ("the restart hands nothing over, and starts no replacement",
     "        handover = _inherit_sockets(env, [s for s in _listening if s.fileno() != -1],\n",
     "        handover = _inherit_sockets(env, [],\n"),
    ("a restart whose sockets cannot be handed over starts the replacement without them",
     "        handover = _inherit_sockets(env, [s for s in _listening if s.fileno() != -1],\n"
     "                                    control=theirs)\n"
     "        proc = subprocess.Popen(args, env=env, **popen, **handover)\n",
     "        try:\n"
     "            handover = _inherit_sockets(env, [s for s in _listening if s.fileno() != -1],\n"
     "                                        control=theirs)\n"
     "            proc = subprocess.Popen(args, env=env, **popen, **handover)\n"
     "        except Exception:\n"
     "            proc = subprocess.Popen(args, env=env, **popen)\n"),
    ("a hub with no sockets starts a replacement handed none",
     "    if not socks:\n        raise OSError(\"no listening socket to hand over\")\n",
     ""),
    ("the hand-over names no sockets",
     '    handed: dict[str, Any] = {"sockets": [s.fileno() for s in socks]}\n',
     '    handed: dict[str, Any] = {"sockets": []}\n'),
    ("the sockets are not inherited (Windows)",
     '        info.lpAttributeList = {"handle_list": handles}\n',
     "        info.lpAttributeList = {}\n"),
    ("the sockets are not made inheritable",
     "    for s in every:\n        s.set_inheritable(True)\n",
     "    for s in every:\n        pass\n"),
    ("the control channel is not inherited",
     "    every = [*socks, *([control] if control is not None else [])]\n",
     "    every = [*socks]\n"),
    ("a --detach child whose spawn refused the hand-over is not started",
     "    except Exception as exc:\n        # Perhaps for the hand-over, perhaps not",
     "    except ZeroDivisionError as exc:\n        # Perhaps for the hand-over, perhaps not"),
    ("the spawn without the hand-over still names the sockets",
     "        env.pop(HANDED_SOCKETS_ENV, None)\n",
     ""),
    ("the hand-over is left in the environment, for all the replacement starts",
     "    raw = os.environ.pop(HANDED_SOCKETS_ENV, None)\n",
     "    raw = os.environ.get(HANDED_SOCKETS_ENV)\n"),
    ("a restart's hand-over does not say the old hub is exiting",
     "        handed.update({\"control\": control.fileno(), \"from\": os.getpid(),\n"
     "                       \"started\": psutil.Process().create_time()})\n",
     "        handed.update({\"control\": control.fileno()})\n"),
    ("a replacement of a hub of before serves while that hub still does",
     '        if now and "from" in handed:\n',
     "        if False:\n"),
    ("a hub that has gone, its pid another's, is waited for",
     "        if old.create_time() != started:\n            return\n",
     ""),
    # Every wait of the hand-over (and of the launch): over only once a try
    # begun after it finds nothing.
    ("a wait is over on the clock read after a try begun in time",
     "        yield max(left, 0.0)\n        if left <= 0:\n            return\n",
     "        yield max(left, 0.0)\n        if deadline - time.monotonic() <= 0:\n"
     "            return\n"),
    ("a wait pauses after its last try too",
     "        if left <= 0:\n            return\n        if pause:\n            time.sleep(pause)\n",
     "        if pause:\n            time.sleep(pause)\n        if left <= 0:\n            return\n"),
    ("a wait does not pause between its tries",
     "        if pause:\n            time.sleep(pause)\n",
     "        pass\n"),
    ("on POSIX a replacement held up past its wait gives up on an old hub gone meanwhile",
     "        for _ in _tries(wait_secs, pause=0.05):\n            if os.getppid() != pid:\n"
     "                return\n",
     "        deadline = time.monotonic() + wait_secs\n        while os.getppid() == pid:\n"
     "            if time.monotonic() > deadline:\n                break\n"
     "            time.sleep(0.05)\n        else:\n            return\n"),
    ("the giver's completion port is not let go of",
     "                _let_go_of_completion_port(sock)\n            return\n",
     "                pass\n            return\n"),
    ("a socket freed while its taker was held up past the wait is given up on",
     "    for left in _tries(wait_secs, pause=0.02):\n        try:\n"
     "            for sock in socks:          # one freed already is freed again\n"
     "                _let_go_of_completion_port(sock)\n            return\n"
     "        except OSError:\n            if not left:\n                raise\n",
     "    deadline = time.monotonic() + wait_secs\n    while True:\n        try:\n"
     "            for sock in socks:          # one freed already is freed again\n"
     "                _let_go_of_completion_port(sock)\n            return\n"
     "        except OSError:\n            if time.monotonic() >= deadline:\n"
     "                raise\n            time.sleep(0.02)\n"),
    # The old hub frees what it kept of its completion port before go.
    ("the old hub says go before it has freed the sockets of its completion port",
     "        await _free_kept_sockets(stopped.kept)\n",
     ""),
    ("the old hub frees what it kept with no turn of its loop",
     "        await asyncio.sleep(0.02)       # the loop turns, polling its port\n",
     "        pass\n"),
    ("off Windows the old hub awaits its loop for nothing, nobody accepting on the port",
     "    if sys.platform != \"win32\":\n        return\n    for left in _tries(3.0):\n",
     "    for left in _tries(3.0):\n"),
    ("the old hub frees nothing of what it kept",
     "            _free_of_completion_ports(kept)\n            return\n",
     "            return\n"),
    ("the old hub gives up freeing what it kept at its first try",
     "        except OSError:\n            if not left:\n                raise\n\n\ndef _await_old_hub",
     "        except OSError:\n            raise\n\n\ndef _await_old_hub"),
    ("a socket still bound to another completion port is taken",
     "        if not create_port(sock.fileno(), trial, 0, 0):\n",
     "        if False:\n"),
    ("a socket the trial port was not taken off is taken",
     "        result = free()\n        if result != 0:\n",
     "        result = free()\n        if False:\n"),
    ("a socket not the port's is closed",
     "                sock.detach()               # someone else's: not to be closed\n",
     ""),
    ("a take stops at a socket not the port's, leaving the rest open on the port",
     '                failed = failed or f"{number} is no socket listening on port {port}"\n',
     '                raise OSError(f"{number} is no socket listening on port {port}")\n'),
    ("a take stops at a handle that is no socket, leaving the rest open on the port",
     '                failed = failed or f"{number!r} is no socket: {exc}"\n'
     "                continue\n",
     "                raise\n"),
    ("a socket not the port's is passed over, and the rest served",
     "        if failed:\n            raise OSError(failed)\n",
     ""),
    ("a listening socket of another port is taken",
     "                        and sock.getsockname()[1] == port\n",
     ""),
    ("a socket not listening is taken",
     "                        and sock.getsockopt(_socket.SOL_SOCKET, _socket.SO_ACCEPTCONN))\n",
     "                        and True)\n"),
    ("a socket whose name cannot be asked is closed, someone else's or not",
     "            except (OSError, IndexError, TypeError):    # unbound, not IP\n",
     "            except ():\n"),
    ("on POSIX the old hub is waited for by its start time and pid",
     "    if sys.platform != \"win32\":\n"
     "        for _ in _tries(wait_secs, pause=0.05):\n",
     "    if False:\n"
     "        for _ in _tries(wait_secs, pause=0.05):\n"),
    ("what could not be taken over is kept, and the port's own bind fails",
     "        for sock in socks:\n"
     "            with contextlib.suppress(OSError):\n"
     "                sock.close()\n"
     "        # As text:",
     "        # As text:"),
    ("a hand-over that failed is not said",
     '        log.warning("the sockets handed over could not be taken (%s); binding port "\n',
     '        log.info("the sockets handed over could not be taken (%s); binding port "\n'),
    ("a launch that is no restart takes what a variable names",
     "    handed_to_me = handed_over if config.take_over or detach_child else None\n",
     "    handed_to_me = handed_over\n"),
    ("the replacement binds its port though it was handed it",
     "    elif handed:\n        sock = handed[0]\n",
     "    elif False:\n        sock = handed[0]\n"),
    ("the replacement binds [::1] though it was handed it",
     "                                          six=handed[1] if handed else None)[1:])\n",
     "                                          six=None)[1:])\n"),
    ("the hub serves on uvloop wherever it is installed, where no restart works",
     "        ws_ping_interval=None, ws_ping_timeout=None, loop=\"asyncio\",\n",
     "        ws_ping_interval=None, ws_ping_timeout=None,\n"),
    ("the hub does not record what it serves, and its restart hands nothing over",
     "        _listening = tuple(serving)\n",
     "        pass\n"),
    # The old hub's side: _restart_in_place, _Replacement.
    # What the replacement was started with, asked again once it is ready.
    ("a restart whose hub changed while the new server started goes ahead",
     "        if launch() != launched:\n",
     "        if False:\n"),
    ("what the replacement was started with is the environment the key and sockets go in",
     "    args, env = list(launched[0]), dict(launched[1])",
     "    args, env = launched"),
    ("a replacement is started with a flag code of before knows, which runs beside this hub",
     "    child.extend([\"--port\", str(port), \"--skip-auto-login\", \"--take-over\"])\n",
     "    child.extend([\"--port\", str(port), \"--skip-auto-login\", \"--wait-port\"])\n"),
    ("a hub that is a replacement passes its own --take-over on beside the new one",
     "                 \"--browser-picker\", \"--take-over\",\n",
     "                 \"--browser-picker\",\n"),
    ("a replacement restarts with its own old hub still there",
     "            await _the_old_hub_gone()\n            answer = await _restart_in_place(",
     "            answer = await _restart_in_place("),
    ("a restart asks the hub afresh no more",
     "                                             launch=lambda: _replacement_launch(port, base))\n",
     "                                             launch=lambda first=_replacement_launch(port, base):\n"
     "                                             (list(first[0]), dict(first[1])))\n"),
    ("the same keys in another order call a restart off",
     "        env[HANDOVER_KEYS_ENV] = json.dumps(keys, sort_keys=True)\n",
     "        env[HANDOVER_KEYS_ENV] = json.dumps(keys)\n"),
    ("what a restart starts its replacement with is made from the environment as it is then",
     "        getattr(config, \"config_dir\", None) if config is not None else None, base=base)\n",
     "        getattr(config, \"config_dir\", None) if config is not None else None)\n"),
    ("a restart called off for a change of the hub sends the user to the new server's log",
     "                \"session's API key -- so restart again\", logged=False)\n",
     "                \"session's API key -- so restart again\")\n"),
    ("every restart called off sends the user to the new server's log",
     "                                   started=called_off and exc.logged)\n",
     "                                   started=True)\n"),
    ("a failure of the old hub's own sends the user to the new server's log",
     "                                   started=called_off and exc.logged)\n",
     "                                   started=getattr(exc, \"logged\", True))\n"),
    ("the old hub leaves once the replacement says it is ready, unproved",
     "        await rep.serves(port, key, _RESTART_SERVE_WAIT)\n",
     ""),
    ("the old hub stops accepting before the replacement is ready",
     "        await rep.ready(_RESTART_READY_WAIT)\n",
     "        stopped = _stop_accepting()\n"
     "        await rep.ready(_RESTART_READY_WAIT)\n"),
    ("the old hub says go before it has stopped accepting, both accepting",
     "        stopped = _stop_accepting()\n        await _free_kept_sockets(stopped.kept)\n"
     "        rep.go()\n",
     "        rep.go()\n        stopped = _stop_accepting()\n"
     "        await _free_kept_sockets(stopped.kept)\n"),
    ("a replacement that never proves itself is left running",
     "        await rep.stop()\n        rep.control.close()\n",
     "        rep.control.close()\n"),
    ("a called-off restart that stopped accepting does not accept again",
     "        trouble = (await _accept_again(stopped, port)\n"
     "                   if stopped is not None and not _exiting else None)\n",
     "        trouble = None\n"),
    ("the old hub accepts again with the replacement still there",
     "        await rep.stop()\n        rep.control.close()\n",
     "        trouble = (await _accept_again(stopped, port)\n"
     "                   if stopped is not None and not _exiting else None)\n"
     "        await rep.stop()\n        rep.control.close()\n"),
    ("a hand-over that fails unforeseen leaves the old hub neither leaving nor accepting",
     "    except Exception as exc:\n        # Whatever stops the hand-over calls it off",
     "    except _CalledOff as exc:\n        # Whatever stops the hand-over calls it off"),
    # A hub that exits at the user's word takes a restart under way with it.
    ("a hub shut down from the lobby leaves its replacement to take the port",
     "    _stop_the_restart_with_the_hub()\n    try:\n"
     "        await _broadcast_shutdown(\"Server shut down from the lobby.\")\n",
     "    try:\n        await _broadcast_shutdown(\"Server shut down from the lobby.\")\n"),
    ("a hub shut down for want of tabs leaves its replacement to take the port",
     "        _stop_the_restart_with_the_hub()\n        # Let every runtime's bridge clean up",
     "        # Let every runtime's bridge clean up"),
    ("a hub shut down from the lobby stops its replacement once its sessions have stopped",
     "    _stop_the_restart_with_the_hub()\n    try:\n"
     "        await _broadcast_shutdown(\"Server shut down from the lobby.\")\n"
     "    except Exception:\n        pass\n    await _stop_sessions_for_exit()\n",
     "    try:\n        await _broadcast_shutdown(\"Server shut down from the lobby.\")\n"
     "    except Exception:\n        pass\n    await _stop_sessions_for_exit()\n"
     "    _stop_the_restart_with_the_hub()\n"),
    ("a hub shut down for want of tabs stops its replacement once its sessions have stopped",
     "        _stop_the_restart_with_the_hub()\n        # Let every runtime's bridge clean up, "
     "then hard-exit.  os._exit\n        # avoids blocking on uvicorn's graceful-shutdown "
     "timeout.\n        await _stop_sessions_for_exit()\n",
     "        # Let every runtime's bridge clean up, then hard-exit.  os._exit\n        # avoids "
     "blocking on uvicorn's graceful-shutdown timeout.\n        await _stop_sessions_for_exit()\n"
     "        _stop_the_restart_with_the_hub()\n"),
    ("Ctrl+C leaves the replacement to take the port",
     "    _stop_the_restart_on_exit_signal(server)\n",
     ""),
    ("the exit signal's handler stops no restart",
     "        _stop_the_restart_with_the_hub()\n        handle_exit(sig, frame)\n",
     "        handle_exit(sig, frame)\n"),
    ("the exit signal's handler keeps uvicorn from exiting",
     "        _stop_the_restart_with_the_hub()\n        handle_exit(sig, frame)\n",
     "        _stop_the_restart_with_the_hub()\n"),
    ("a hub exiting does not stop the replacement",
     "    if rep is not None and rep.proc.poll() is None:\n"
     "        with contextlib.suppress(OSError):\n            rep.proc.kill()\n",
     ""),
    ("a hub exiting does not say so, and a restart called off accepts again",
     "    global _exiting\n    _exiting = True\n",
     "    global _exiting\n"),
    ("a hub exiting is not where a restart's replacement is to be found",
     "    rep = _handing_over_to = _Replacement(proc, _Control(mine))\n",
     "    rep = _Replacement(proc, _Control(mine))\n"),
    ("a restart called off is still held, to be stopped with the hub",
     "    finally:\n        _handing_over_to = None\n",
     ""),
    ("a restart asked of a hub shutting down starts a replacement",
     "    if _exiting:\n"
     "        return {\"ok\": False, \"error\": f\"Not restarted: {_SHUTTING_DOWN}.\"}\n",
     ""),
    ("a restart called off as the hub exits is said as the hub serving on",
     "        if _exiting:\n            log.info(\"restart: called off, as this hub is shutting "
     "down\")\n",
     "        if False:\n            log.info(\"restart: called off, as this hub is shutting "
     "down\")\n"),
    ("a restart called off as the hub exits accepts again",
     "                   if stopped is not None and not _exiting else None)\n",
     "                   if stopped is not None else None)\n"),
    ("an exit signal handled as the replacement is started leaves it running until it is ready",
     "        if _exiting:\n            raise _CalledOff(_SHUTTING_DOWN)\n"
     "        await rep.ready(_RESTART_READY_WAIT)\n",
     "        await rep.ready(_RESTART_READY_WAIT)\n"),
    ("a hub shut down as its replacement's ready was on its way stops accepting and says go",
     "        if _exiting:\n            raise _CalledOff(_SHUTTING_DOWN)\n"
     "        if launch() != launched:\n",
     "        if launch() != launched:\n"),
    ("a hub shut down as its replacement's proof was on its way leaves for it",
     "        _handing_over_to = None\n        if _exiting:\n"
     "            raise _CalledOff(_SHUTTING_DOWN)\n    except Exception as exc:\n",
     "        _handing_over_to = None\n    except Exception as exc:\n"),
    ("a hub leaves for a replacement an exit signal stopped just after the hub's last check",
     "        _handing_over_to = None\n        if _exiting:\n"
     "            raise _CalledOff(_SHUTTING_DOWN)\n    except Exception as exc:\n",
     "        if _exiting:\n            raise _CalledOff(_SHUTTING_DOWN)\n"
     "    except Exception as exc:\n"),
    ("a hub told to exit as it would accept again serves on",
     "            if _exiting:\n                server.close()\n                return None\n",
     ""),
    ("an auto-shutdown begun is called off by a tab that connects",
     "        if _shutdown_timer is asyncio.current_task():\n            _shutdown_timer = None\n",
     ""),
    ("the old hub does not leave once its replacement serves",
     "    task = asyncio.create_task(_leave_for_the_replacement(), name=\"restart-leave\")\n",
     "    task = asyncio.create_task(asyncio.sleep(0), name=\"restart-leave\")\n"),
    ("what answers on the port is taken for the replacement, proved or not",
     "            if await asyncio.to_thread(_detached_child_serving, port, key):\n",
     "            if True:\n"),
    ("the replacement's launch proof is asked under no key of the restart's",
     "    env[LAUNCH_KEY_ENV] = key.hex()     # what it proves it holds once it serves\n",
     ""),
    ("a failure the replacement says before it is ready is not passed on",
     "                if \"failed\" in said:\n"
     "                    raise _CalledOff(f\"the new server could not start: {said['failed']}\")\n",
     ""),
    ("a look reads only the first line of what was said by then",
     "        return [said, *self.control.buffered()]\n",
     "        return [said]\n"),
    ("a read takes only 4 KiB of what was said by then",
     "                chunk = self.sock.recv(65536)\n",
     "                chunk = self.sock.recv(4096)\n"),
    ("the replacement's exit is read before what it said",
     "        exited = self.proc.poll() is not None\n        try:\n",
     "        exited = self.proc.poll() is not None\n        if exited:\n"
     "            raise self._ended(before)\n        try:\n"),
    ("why the replacement stops is lost when it stops just after a look found nothing",
     "            if exited:\n                raise self._ended(before) from None\n",
     "            if self.proc.poll() is not None:\n"
     "                raise self._ended(before) from None\n"),
    ("a replacement seen gone is not heard out",
     "                                           max(timeout, 2.0) if exited else timeout)\n",
     "                                           timeout)\n"),
    ("a ready said in time is not looked for once the wait is over",
     "        for left in _tries(wait):\n"
     "            for said in await self._heard(min(left, 0.5), \"it was ready to serve\"):\n",
     "        deadline = time.monotonic() + wait\n"
     "        while (left := deadline - time.monotonic()) > 0:\n"
     "            for said in await self._heard(min(left, 0.5), \"it was ready to serve\"):\n"),
    ("a replacement that keeps saying other things holds the hub past its wait",
     "        for left in _tries(wait):\n"
     "            for said in await self._heard(min(left, 0.5), \"it was ready to serve\"):\n",
     "        deadline = time.monotonic() + wait\n        while True:\n"
     "            left = max(deadline - time.monotonic(), 0.0)\n"
     "            heard = await self._heard(min(left, 0.5), \"it was ready to serve\")\n"
     "            if not heard and not left:\n                break\n"
     "            for said in heard:\n"),
    ("a failure the replacement says once told go is not passed on",
     "                if \"failed\" in said:\n"
     "                    raise _CalledOff(f\"the new server could not take port {port}: \"\n"
     "                                     f\"{said['failed']}\")\n",
     "                pass\n"),
    ("the wait for the proof is over without a last look",
     "        for left in _tries(wait):\n"
     "            if await asyncio.to_thread(_detached_child_serving, port, key):\n",
     "        deadline = time.monotonic() + wait\n"
     "        while (left := deadline - time.monotonic()) > 0:\n"
     "            if await asyncio.to_thread(_detached_child_serving, port, key):\n"),
    ("what the replacement says as the hub looks for its proof is read before the look",
     "            if await asyncio.to_thread(_detached_child_serving, port, key):\n"
     "                return\n"
     "            for said in await self._heard(0.0, f\"it served port {port}\"):\n"
     "                if \"failed\" in said:\n"
     "                    raise _CalledOff(f\"the new server could not take port {port}: \"\n"
     "                                     f\"{said['failed']}\")\n",
     "            for said in await self._heard(0.0, f\"it served port {port}\"):\n"
     "                if \"failed\" in said:\n"
     "                    raise _CalledOff(f\"the new server could not take port {port}: \"\n"
     "                                     f\"{said['failed']}\")\n"
     "            if await asyncio.to_thread(_detached_child_serving, port, key):\n"
     "                return\n"),
    ("two restarts at once both run",
     "    if _restart_lock.locked():\n",
     "    if False:\n"),
    ("the old hub's tabs are not told it is going",
     "        await broadcast({\"type\": \"server_restart\", \"reason\": \"Server restarting…\"})\n",
     "        pass\n"),
    ("the old hub's leaving stops none of its sessions, which the replacement restores",
     "    await _stop_sessions_for_exit()\n    # Time for the restart's answer",
     "    # Time for the restart's answer"),
    ("the old hub does not exit once it has stopped its sessions",
     "    asyncio.get_running_loop().call_later(0.5, lambda: os._exit(0))\n\n\n# Every record",
     "\n\n# Every record"),
    ("the old hub stays as long as its CLIs take to stop",
     "    deadline.start()\n",
     ""),
    # _stop_accepting, _accept_again.
    ("the old hub keeps no copy of its sockets to accept on again",
     "    kept = [s.dup() for s in _listening if s.fileno() != -1]\n",
     "    kept = []\n"),
    ("the old hub goes on accepting beside its replacement",
     "    for server in servers:\n        server.close()              # and the sockets it serves",
     "    for server in ():\n        server.close()              # and the sockets it serves"),
    ("idle HTTP connections stay with the old hub",
     "            with contextlib.suppress(Exception):\n                conn.shutdown()\n",
     "            pass\n"),
    ("the old hub's WebSockets are closed with its HTTP connections",
     '        if type(conn).__module__.startswith("uvicorn.protocols.http."):\n',
     "        if True:\n"),
    ("a socket kept is not freed of the completion port it was served with",
     "        await asyncio.to_thread(_free_of_completion_ports, stopped.kept, 3.0)\n",
     "        pass\n"),
    ("a called-off restart that cannot accept again says it does",
     "        log.exception(\"restart called off: port %d could not be served again\", port)\n"
     "        return str(exc)\n",
     "        log.exception(\"restart called off: port %d could not be served again\", port)\n"),
    # The replacement's side: _TakeOver, the lifespan, the bridge's gate.
    ("the replacement serves before the old hub says go",
     "            said = self.control.receive(_TAKEOVER_GO_WAIT)\n",
     "            said = {\"go\": True}\n"),
    ("a replacement told nothing serves all the same",
     "            self.failed(f\"the old hub did not say go within {_TAKEOVER_GO_WAIT:.0f} s\")\n"
     "            raise\n",
     "            said = {\"go\": True}\n"),
    ("the replacement does not free the old hub's completion port",
     "            _free_of_completion_ports(self.sockets, wait_secs=3.0)\n",
     "            pass\n"),
    ("a replacement that cannot free its sockets tells the old hub nothing",
     "wait_secs=3.0)\n        except Exception as exc:\n            self.failed(str(exc))\n",
     "wait_secs=3.0)\n        except Exception as exc:\n"),
    ("a replacement takes the sockets of an old hub of before with one try",
     "            _free_of_completion_ports(self.sockets, wait_secs=3.0)\n",
     "            _free_of_completion_ports(self.sockets, wait_secs=0.0)\n"),
    ("a replacement handed no sockets binds the port itself",
     "        four, six = _take_handed_sockets(self.handed, self.port, now=False)\n",
     "        if not self.handed.get(\"sockets\"):\n"
     "            self.sockets = []\n            return self.sockets\n"
     "        four, six = _take_handed_sockets(self.handed, self.port, now=False)\n"),
    ("a replacement whose old hub went before go stops",
     "            _await_old_hub(*self.old, wait_secs=5.0)\n"
     "            log.warning(\"the old hub went before it said go; taking port %d\", self.port)\n",
     "            raise OSError(\"the old hub went\")\n"),
    ("a replacement whose old hub went before it could say it is ready stops",
     "        except OSError:                 # gone before it could be told this one is ready\n"
     "            said = None\n",
     ""),
    ("the replacement's control channel is handed on to what it starts",
     "        sock.set_inheritable(False)     # nothing this hub starts speaks on it\n",
     ""),
    ("the replacement does not record what it serves",
     "        _listening = tuple(self.sockets)\n",
     ""),
    ("a replacement that stops does not say why to the old hub",
     "    if _takeover is not None:\n        _takeover.failed(message)\n    else:\n",
     "    if _takeover is not None:\n        pass\n    else:\n"),
    ("a replacement tells the old hub why before it has recorded it",
     "        _record_launch_failure(why)\n        with contextlib.suppress(OSError):\n"
     "            self.control.send(failed=why)\n",
     "        with contextlib.suppress(OSError):\n"
     "            self.control.send(failed=why)\n        _record_launch_failure(why)\n"),
    ("a replacement that cannot go on records nothing of why",
     "        _record_launch_failure(why)\n        with contextlib.suppress(OSError):\n",
     "        with contextlib.suppress(OSError):\n"),
    ("a replacement that stops says why in a dialog too",
     "        _takeover.failed(message)\n    else:\n"
     "        _report_launch_failure(message, dialog=dialog)\n",
     "        _takeover.failed(message)\n"
     "        _report_launch_failure(message, dialog=dialog)\n"),
    ("the replacement never takes the port in its lifespan",
     "        await asyncio.to_thread(_takeover.take)\n",
     ""),
    ("the replacement says it is ready before its bridge is built",
     "        await _bridge_ready.wait()\n        if bridge is None or _bridge_failed:\n",
     "        if bridge is None or _bridge_failed:\n"),
    ("a replacement whose bridge could not be built takes the port",
     "            _takeover.failed(why)\n            raise RuntimeError(why)\n"
     "        await asyncio.to_thread(_takeover.take)\n",
     "        await asyncio.to_thread(_takeover.take)\n"),
    ("a replacement whose bridge was built and could not start takes the port",
     "        if bridge is None or _bridge_failed:\n",
     "        if bridge is None:\n"),
    ("a replacement whose bridge could not be built does not say why",
     "        _bridge_failed = f\"{type(exc).__name__}: {exc}\"\n",
     ""),
    ("the replacement waits for no old hub",
     "    if _takeover is not None:\n        _previous_hub_gone = asyncio.Event()\n",
     ""),
    ("the replacement never stops waiting for the old hub",
     "            with contextlib.suppress(RuntimeError):\n"
     "                loop.call_soon_threadsafe(then)\n",
     "            pass\n"),
    ("a replacement stopped before its old hub has gone raises in the watcher's thread",
     "            with contextlib.suppress(RuntimeError):\n"
     "                loop.call_soon_threadsafe(then)\n",
     "            loop.call_soon_threadsafe(then)\n"),
    ("the replacement, once the old hub has gone, restores no queue",
     "        _takeover.watch_the_old_hub(asyncio.get_running_loop(), _the_old_hub_left)\n",
     "        _takeover.watch_the_old_hub(asyncio.get_running_loop(), _previous_hub_gone.set)\n"),
    ("a replacement restores a session's queue with the old hub still there",
     "    if gone is not None and not gone.is_set():\n"
     "        _queues_after_the_old_hub[:] = [q for q in _queues_after_the_old_hub\n"
     "                                        if q[0] is not st]\n"
     "        _queues_after_the_old_hub.append((st, cwd, config_dir))\n        return 0\n",
     ""),
    ("a State attached again before the old hub has gone has its queue restored twice",
     "        _queues_after_the_old_hub[:] = [q for q in _queues_after_the_old_hub\n"
     "                                        if q[0] is not st]\n",
     ""),
    ("the queues kept for the old hub's going are never restored",
     "    while _queues_after_the_old_hub:\n"
     "        _attach_queue_persistence(*_queues_after_the_old_hub.pop(0))\n",
     ""),
    ("what was queued meanwhile goes before what the old hub left",
     "        st.queued_prompts.extendleft(reversed(saved))\n",
     "        st.queued_prompts.extend(saved)\n"),
    ("what was queued meanwhile is not saved with what the old hub left",
     "    if queued_meanwhile:\n        st.queued_prompts.on_change()\n",
     ""),
    ("the replacement restores loops with the old hub still there",
     "    asyncio.create_task(_after_the_old_hub(_resurrect_scheduled_wakeups),\n",
     "    asyncio.create_task(_resurrect_scheduled_wakeups(),\n"),
    ("the replacement restores usage-limit resumes with the old hub still there",
     "    asyncio.create_task(_after_the_old_hub(_restore_limit_resumes),\n",
     "    asyncio.create_task(_restore_limit_resumes(),\n"),
    ("nothing waits for the old hub",
     "    await _the_old_hub_gone()\n    return await start()\n",
     "    return await start()\n"),
    ("a session the old hub is still stopping is held elsewhere",
     "    if holder is not None and _the_old_hubs(holder):\n        return None\n",
     ""),
    ("the lobby lists a session the old hub is still stopping as running elsewhere",
     "               if not _the_old_hubs(holder)}\n",
     "               if True}\n"),
    ("--allow-duplicate-session lets no session another process holds be opened",
     "    if config and getattr(config, \"allow_duplicate_session\", False):\n"
     "        return None\n"
     "    holder = await asyncio.to_thread(proc_guard.find_foreign_session_holder, sid)\n",
     "    holder = await asyncio.to_thread(proc_guard.find_foreign_session_holder, sid)\n"),
    ("another hub's CLI is taken for the old hub's",
     "    return (_takeover is not None and gone is not None and not gone.is_set()\n"
     "            and holder.server_pid == _takeover.old[0])\n",
     "    return (_takeover is not None and gone is not None and not gone.is_set())\n"),
    ("a CLI the old hub left is not elsewhere once it has gone",
     "    return (_takeover is not None and gone is not None and not gone.is_set()\n",
     "    return (_takeover is not None and gone is not None\n"),
    ("a session's open asks no notice of the old hub's going",
     "    holder = await _held_by_another(sid)\n    if holder is None:\n",
     "    holder = await asyncio.to_thread(proc_guard.find_foreign_session_holder, sid)\n"
     "    if holder is None:\n"),
    ("/resume takes no notice of the old hub's going",
     "    holder = await _held_by_another(sid)\n    if holder is not None:\n",
     "    holder = await asyncio.to_thread(proc_guard.find_foreign_session_holder, sid)\n"
     "    if holder is not None:\n"),
    ("a bridge starts its CLI with the old hub still there",
     "    br.before_connect = _the_old_hub_gone\n",
     ""),
    ("a replacement handed sockets it cannot take is not told so",
     "        if not now:\n            raise OSError(str(exc)) from None\n",
     ""),
    ("a replacement that cannot take its sockets ends in a traceback, the old hub unknowing",
     "        except OSError as exc:\n"
     "            _stop_launch(f\"The sockets the old hub handed over could not be taken \"\n",
     "        except ZeroDivisionError as exc:\n"
     "            _stop_launch(f\"The sockets the old hub handed over could not be taken \"\n"),
    ("a replacement handed a control channel takes the port as a replacement of before",
     "    if config.take_over and handed_to_me and \"control\" in handed_to_me:\n",
     "    if False:\n"),
    ("a replacement's lobbies are not told it is the new server",
     "        _say_restarted()\n",
     ""),
]

# A restart's replacement is started with --take-over, which code of
# before the hand-over refuses; this code takes it as --wait-port.
# tests/test_restart_handover.py.
RESTART_HANDOVER_CONFIG_MUTATIONS = [
    ("--take-over is no flag of this code's",
     "        \"--wait-port\", \"--take-over\",\n",
     "        \"--wait-port\",\n"),
]

RESTART_HANDOVER_BRIDGE_MUTATIONS = [
    ("a bridge's connect does not wait for what it is told to",
     "        if self.before_connect is not None:\n            await self.before_connect()\n",
     ""),
]

# The lobby's Restart says when the restart did not happen, in its notice
# bar, and that this server serves on while the new one starts.
# tests/lobby_restart.test.js.
RESTART_LOBBY_MUTATIONS = [
    ("a restart called off is alerted, not said in the notice bar",
     "        _say(why + detail);\n",
     "        window.alert(why + detail);\n"),
    ("a restart called off is said as a lost session's notice, renaming the tab",
     "        _say(why + detail);\n",
     "        showNotice(why + detail);\n"),
    ("the hub's own reason is not said",
     "        const why = (data && typeof data.error === 'string' && data.error)\n",
     "        const why = (false)\n"),
    ("nothing is said while the new server starts",
     "    _say(_restartNotice === undefined ? RESTART_STARTING : '');\n",
     "    _say('');\n"),
    ("a restart request lost reads as done (the old hub answers the reload poll)",
     "      // suspended the tab -- while it serves on: neither done nor called off.\n"
     "      _restartNotKnown();\n",
     "      // suspended the tab -- while it serves on: neither done nor called off.\n"
     "      _showReloadingAndPoll();\n"),
    ("a proxy that gave up waiting reads as the restart failing",
     "    if (GATEWAY_GAVE_UP.includes(resp.status)) {\n",
     "    if (false) {\n"),
    ("a restart whose answer never came leaves its buttons disabled",
     "                                         : 'server goes on, and says why here.'));\n"
     "    _restartButtonsBack();\n",
     "                                         : 'server goes on, and says why here.'));\n"),
]

# Every lobby says what the hub says of its last restart (session_list's
# `restart`): one under way, keeping Restart disabled; one called off, and
# why, until a lobby dismisses it for all; and nothing from a hub of before.
# tests/lobby_restart_notice.test.js.
RESTART_NOTICE_LOBBY_MUTATIONS = [
    ("the hub's notice is never read",
     "    _restartNotice = _restartNoticeFrom(msg.restart);\n    _reflectRestart();\n",
     ""),
    ("a restart called off is shown without where the new server's own record is",
     "               [shown.message, shown.detail].filter(",
     "               [shown.message].filter("),
    ("a notice says nothing of when",
     "               typeof shown.when === 'string' ? shown.when : '');\n",
     "               '');\n"),
    ("one under way offers Dismiss",
     "        shown.state === 'starting' || shown.id == null;\n",
     "        shown.id == null;\n"),
    ("one under way leaves Restart enabled in the lobbies that did not ask",
     "      const busy = _restartAsked || underWay;\n",
     "      const busy = _restartAsked;\n"),
    ("Restart says it is restarting once nothing is",
     "      _setText(elRestart, busy ? 'Restarting\\u2026' : '\\u21bb Restart server');\n",
     "      _setText(elRestart, 'Restarting\\u2026');\n"),
    ("Dismiss does not tell the hub, so the other lobbies keep it",
     "    App.send({ type: 'dismiss_restart_notice', id: notice.id });\n",
     ""),
    ("Dismiss leaves the band up until the hub's next list",
     "    App.send({ type: 'dismiss_restart_notice', id: notice.id });\n"
     "    _restartNotice = null;\n",
     "    App.send({ type: 'dismiss_restart_notice', id: notice.id });\n"),
    ("the band is made afresh by every list, losing a click on it",
     "      if (!box) {\n        box = _bannerBox('lobby-restart-notice', 'lobby-restart-notice');\n",
     "      if (box) { box.remove(); box = null; }\n"
     "      if (!box) {\n        box = _bannerBox('lobby-restart-notice', 'lobby-restart-notice');\n"),
    ("the tab that asked says a restart called off twice, in its notice bar too",
     "        _say('');\n      } else {\n",
     "        _say(data.error);\n      } else {\n"),
    ("asked before the first list, a restart called off leaves \"Starting...\" in the bar",
     "        _say('');\n      } else {\n",
     "      } else {\n"),
    ("the tab that asked ignores the notice its answer carries",
     "      const told = data ? _restartNoticeFrom(data.restart) : null;\n",
     "      const told = null;\n"),
    ("the tab that asked shows nothing while its answer is awaited",
     "    const shown = _restartAsked && notice !== undefined && !underWay\n",
     "    const shown = false && notice !== undefined && !underWay\n"),
    ("a hub of before is given a band it will never end, while the answer is awaited",
     "    const shown = _restartAsked && notice !== undefined && !underWay\n",
     "    const shown = _restartAsked && !underWay\n"),
    ("the tab that asked says one under way in its notice bar too",
     "    _say(_restartNotice === undefined ? RESTART_STARTING : '');\n",
     "    _say(RESTART_STARTING);\n"),
    ("a hub of before that took over is shown the notice of the hub before it",
     "    if (notice === undefined) return undefined;\n",
     "    if (notice === undefined) return _restartNotice;\n"),
    ("a notice the page cannot read is drawn",
     "    return notice && typeof notice === 'object' && typeof notice.message === 'string'\n",
     "    return notice && typeof notice === 'object'\n"),
    ("an answer lost sends the user to the log, though every lobby will say why",
     "         + (_restartNotice === undefined ? 'server goes on, and its log says why.'\n",
     "         + (true ? 'server goes on, and its log says why.'\n"),
]

# The hub keeps its last restart's notice, and tells every lobby: pushed
# when it changes, and in every session_list a lobby is sent after.
# tests/test_restart_notice.py.
RESTART_NOTICE_MUTATIONS = [
    ("a restart under way is not pushed, the lobbies learning it at the next tick",
     "        try:\n            await _tell_tabs_of_restart()\n",
     "        try:\n"),
    ("a restart whose request ends as it tells the lobbies is left under way for good",
     "        answer: dict[str, Any] | None = None\n        try:\n"
     "            await _tell_tabs_of_restart()\n",
     "        answer: dict[str, Any] | None = None\n        await _tell_tabs_of_restart()\n"
     "        try:\n"),
    ("a restart under way is no notice at all",
     "        starting = _new_restart_notice(\"starting\", _RESTART_STARTING)\n",
     "        starting = _restart_notice\n"),
    ("a restart called off is not pushed, the lobbies learning it at the next tick",
     "        if not answer.get(\"ok\"):\n            await _tell_tabs_of_restart()\n",
     ""),
    ("a restart called off keeps no notice",
     "    _new_restart_notice(\"called_off\", error, answer.get(\"detail\", \"\"), "
     "lasting=bool(trouble))\n",
     ""),
    ("a restart called off keeps no detail",
     "    _new_restart_notice(\"called_off\", error, answer.get(\"detail\", \"\"), "
     "lasting=bool(trouble))\n",
     "    _new_restart_notice(\"called_off\", error, lasting=bool(trouble))\n"),
    ("the answer carries no notice for the tab that asked",
     "    answer[\"restart\"] = _restart_notice_payload()\n",
     ""),
    ("the quick list a landing tab is painted with carries no notice",
     "            \"running\": running,\n            \"restart\": _restart_notice_payload(),\n",
     "            \"running\": running,\n"),
    ("the full list carries no notice",
     "        \"running\": running,\n        \"restart\": _restart_notice_payload(),\n"
     "        \"recent\": recent,\n",
     "        \"running\": running,\n        \"recent\": recent,\n"),
    ("a dismissal is not heard",
     "    if msg_type == \"dismiss_restart_notice\":\n",
     "    if False:\n"),
    ("a dismissal clears a notice newer than the one dismissed",
     "    if notice is None or notice[\"id\"] != notice_id or notice[\"state\"] == \"starting\":\n",
     "    if notice is None or notice[\"state\"] == \"starting\":\n"),
    ("one under way can be dismissed",
     "    if notice is None or notice[\"id\"] != notice_id or notice[\"state\"] == \"starting\":\n",
     "    if notice is None or notice[\"id\"] != notice_id:\n"),
    ("a dismissal is not pushed, the other lobbies keeping it until the next tick",
     "    _restart_notice = None\n    await _tell_tabs_of_restart()\n",
     "    _restart_notice = None\n"),
    ("a restart refused, or one that raised, is left under way in every lobby, "
     "its Restart disabled for good",
     "            if _restart_notice is starting and not (answer or {}).get(\"ok\"):\n"
     "                _restart_notice = None if (before or {}).get(\"expired\") else before\n",
     "            if _restart_notice is starting and not (answer or {}).get(\"ok\"):\n"
     "                pass\n"),
    ("the new server's notice is given back after its time is up, and shown for good",
     "                _restart_notice = None if (before or {}).get(\"expired\") else before\n",
     "                _restart_notice = before\n"),
    ("the new server's notice is never marked as having had its time",
     "        notice[\"expired\"] = True\n",
     ""),
    ("a restart that goes through is said no longer under way before the tabs reload",
     "            if _restart_notice is starting and not (answer or {}).get(\"ok\"):\n",
     "            if _restart_notice is starting:\n"),
    ("a notice is not cut, however long",
     "                       \"message\": _truncate(message, _RESTART_NOTICE_CHARS),\n",
     "                       \"message\": message,\n"),
    ("a replacement says it is new for ever",
     "    asyncio.get_running_loop().call_later(_RESTARTED_NOTICE_SECS, forget)\n",
     ""),
    ("a restart called off is forgotten as soon as \"restarted\" is",
     "        if _restart_notice is notice:\n            _restart_notice = None\n",
     "        _restart_notice = None\n"),
    ("a notice says nothing of when",
     "    return {**{key: notice[key] for key in _RESTART_NOTICE_SENT},\n"
     "            \"when\": fmt_reset_time(int(notice[\"at\"]))}\n",
     "    return {key: notice[key] for key in _RESTART_NOTICE_SENT}\n"),
    ("a replacement says it is new until the wall clock passes its stamp, so a "
     "clock put back keeps it",
     "        if _restart_notice is notice:\n            _restart_notice = None\n",
     "        if _restart_notice is notice and time.time() >= notice[\"at\"]:\n"
     "            _restart_notice = None\n"),
]

# Every tab is told of a restart under way, and why one was called off: the
# hub's notice as a hint of its own (restart_hint), sent with every attach
# and resume, and to every tab whenever it changes.
# tests/test_restart_hint.py.
RESTART_HINT_MUTATIONS = [
    ("a tab that attaches is not told of a restart under way",
     "    await send_to(ws, {\"type\": \"restart_hint\", \"hint\": _restart_hint()})\n",
     ""),
    ("a tab that resumes is not told of a restart under way",
     "    ws_channel.send(ws, {\"type\": \"restart_hint\", \"hint\": _restart_hint()})\n",
     ""),
    ("the tabs are not pushed a change, learning it at the next tick",
     "    try:\n        await _tell_session_tabs_of_restart()\n",
     "    try:\n        pass\n"),
    ("a failure to tell the tabs stops the restart",
     "    except Exception:\n        log.exception(\"could not tell the tabs of the restart\")\n",
     "    except ZeroDivisionError:\n"
     "        log.exception(\"could not tell the tabs of the restart\")\n"),
    ("the tabs wait for the lobbies' session list, and its scans",
     "    try:\n        await _tell_session_tabs_of_restart()\n    except Exception:\n"
     "        log.exception(\"could not tell the tabs of the restart\")\n"
     "    try:\n        await _push_session_list()\n    except Exception:\n"
     "        log.exception(\"could not tell the lobbies of the restart\")\n",
     "    try:\n        await _push_session_list()\n    except Exception:\n"
     "        log.exception(\"could not tell the lobbies of the restart\")\n"
     "    try:\n        await _tell_session_tabs_of_restart()\n    except Exception:\n"
     "        log.exception(\"could not tell the tabs of the restart\")\n"),
    ("the ticker never tells the tabs, one called off said until something else changes",
     "            await _tell_session_tabs_of_restart()\n        except Exception:\n"
     "            log.exception(\"restart hint ticker error\")\n",
     "            pass\n        except Exception:\n"
     "            log.exception(\"restart hint ticker error\")\n"),
    ("a hint is sent again though nothing changed, every two seconds",
     "    if hint == _restart_hint_told:\n        return\n",
     ""),
    ("a hint that could not be sent is taken for sent, and never sent",
     "    await broadcast({\"type\": \"restart_hint\", \"hint\": hint})\n"
     "    _restart_hint_told = hint\n",
     "    _restart_hint_told = hint\n"
     "    await broadcast({\"type\": \"restart_hint\", \"hint\": hint})\n"),
    ("a restart under way is not pushed to the session tabs",
     "        try:\n            await _tell_tabs_of_restart()\n",
     "        try:\n"),
    ("a restart refused leaves every session tab saying one is under way",
     "        if not answer.get(\"ok\"):\n            await _tell_tabs_of_restart()\n",
     ""),
    ("a dismissal leaves the session tabs saying why it was called off",
     "    _restart_notice = None\n    await _tell_tabs_of_restart()\n",
     "    _restart_notice = None\n"),
    ("one under way gives no hint",
     "    if notice[\"state\"] == \"starting\":\n"
     "        return {\"state\": \"starting\", \"text\": _RESTART_HINT_STARTING}\n",
     ""),
    ("one called off gives no hint",
     "    if (notice[\"state\"] == \"called_off\"\n",
     "    if (False\n"),
    ("the new server's \"Restarted\" is a hint",
     "    if (notice[\"state\"] == \"called_off\"\n",
     "    if (notice[\"state\"] != \"starting\"\n"),
    ("one called off is said for ever",
     "            and (notice[\"lasting\"]\n"
     "                 or time.monotonic() - notice[\"since\"] < _RESTART_HINT_SECS)):\n",
     "            and True):\n"),
    ("one called off is said for half its time",
     "                 or time.monotonic() - notice[\"since\"] < _RESTART_HINT_SECS)):\n",
     "                 or time.monotonic() - notice[\"since\"] < _RESTART_HINT_SECS / 2)):\n"),
    ("one called off is said a moment past its time",
     "                 or time.monotonic() - notice[\"since\"] < _RESTART_HINT_SECS)):\n",
     "                 or time.monotonic() - notice[\"since\"] <= _RESTART_HINT_SECS)):\n"),
    ("one called off is timed by the wall clock",
     "                 or time.monotonic() - notice[\"since\"] < _RESTART_HINT_SECS)):\n",
     "                 or time.time() - notice[\"at\"] < _RESTART_HINT_SECS)):\n"),
    ("a notice is not stamped by the event loop's clock",
     "                       \"at\": time.time(), \"since\": time.monotonic(),\n",
     "                       \"at\": time.time(), \"since\": time.time(),\n"),
    ("a notice is stamped 0, so on a hub up a minute one called off is said for no time",
     "                       \"at\": time.time(), \"since\": time.monotonic(),\n",
     "                       \"at\": time.time(), \"since\": 0.0,\n"),
    ("the hint is not cut, however long",
     "                \"text\": _truncate(notice[\"message\"], _RESTART_HINT_CHARS)}\n",
     "                \"text\": notice[\"message\"]}\n"),
    ("the lobbies are sent the notice's clock too",
     "    return {**{key: notice[key] for key in _RESTART_NOTICE_SENT},\n",
     "    return {**notice,\n"),
    ("a hub that cannot accept again says so for a minute, then nothing",
     "    _new_restart_notice(\"called_off\", error, answer.get(\"detail\", \"\"), "
     "lasting=bool(trouble))\n",
     "    _new_restart_notice(\"called_off\", error, answer.get(\"detail\", \"\"))\n"),
    ("every restart called off is said until it is dismissed",
     "    _new_restart_notice(\"called_off\", error, answer.get(\"detail\", \"\"), "
     "lasting=bool(trouble))\n",
     "    _new_restart_notice(\"called_off\", error, answer.get(\"detail\", \"\"), "
     "lasting=True)\n"),
    ("what a hub that cannot accept again is to do comes last, cut off the hint",
     "        error = (f\"Restart called off, and this server could not accept on port {port} \"\n"
     "                 \"again, so nothing new reaches it, not even Shut down server: end \"\n"
     "                 f\"process {os.getpid()} (or Ctrl+C in its console) and start it again. \"\n"
     "                 f\"Its open tabs keep their connections meanwhile. Could not accept: \"\n"
     "                 f\"{trouble}. Called off: {why}.\")\n",
     "        error = (f\"Restart called off: {why}. And this server could not accept on \"\n"
     "                 f\"port {port} again: {trouble}. Nothing new reaches it, not even \"\n"
     "                 f\"Shut down server: end process {os.getpid()} (or Ctrl+C in its \"\n"
     "                 \"console) and start it again.\")\n"),
    ("a hub that cannot accept again sends the user to Shut down server, which cannot reach it",
     "                 \"again, so nothing new reaches it, not even Shut down server: end \"\n"
     "                 f\"process {os.getpid()} (or Ctrl+C in its console) and start it again. \"\n",
     "                 \"again: stop it (Shut down server) and start it again. \"\n"),
    ("a long reason cuts why the hub cannot accept off the lobbies' notice",
     "                 f\"Its open tabs keep their connections meanwhile. Could not accept: \"\n"
     "                 f\"{trouble}. Called off: {why}.\")\n",
     "                 f\"Its open tabs keep their connections meanwhile. Called off: {why}. \"\n"
     "                 f\"Could not accept: {trouble}.\")\n"),
]

# The hint is a snapshot of its own in a slow tab's queue: the newest waits,
# and no other kind of snapshot takes its place.  tests/test_restart_hint.py.
RESTART_HINT_CHANNEL_MUTATIONS = [
    ("two hints wait for a slow tab, the first saying what no longer holds",
     "    \"session_list\",\n    \"restart_hint\",\n})",
     "    \"session_list\",\n})"),
    ("a snapshot takes the place of one of another kind, a status_update the hint's",
     "                if pending.type == mtype:\n",
     "                if pending.type in _COALESCE_TYPES:\n"),
]

# The page's side: the hint above the status bar.
# tests/session_restart_hint.test.js.
RESTART_HINT_STATUS_MUTATIONS = [
    ("the hint is never shown",
     "    _set(elRestartHint, 'hidden', !ok);\n",
     "    _set(elRestartHint, 'hidden', true);\n"),
    ("the hint, once shown, never goes",
     "    _set(elRestartHint, 'hidden', !ok);\n",
     "    if (ok) _set(elRestartHint, 'hidden', false);\n"),
    ("a hint the page cannot read is drawn",
     "    const ok = !!hint && typeof hint === 'object' && typeof hint.text === 'string'\n"
     "      && hint.text !== '';\n",
     "    const ok = !!hint;\n"),
    ("an empty hint is drawn",
     "      && hint.text !== '';\n",
     "      ;\n"),
    ("the hint's state is not marked, one called off drawn as one under way",
     "    _set(elRestartHint.dataset, 'state', state);\n",
     ""),
    ("one called off does not say where the whole notice is",
     "    const text = !ok ? '' : state === 'called_off' ? hint.text + ' ' + RESTART_HINT_REST\n"
     "      : hint.text;\n",
     "    const text = !ok ? '' : hint.text;\n"),
    ("one under way says the notice is in the lobby too",
     "    const text = !ok ? '' : state === 'called_off' ? hint.text + ' ' + RESTART_HINT_REST\n"
     "      : hint.text;\n",
     "    const text = !ok ? '' : hint.text + ' ' + RESTART_HINT_REST;\n"),
]

RESTART_HINT_APP_MUTATIONS = [
    ("the hub's hint is not heard",
     "      if (!_serverShutdown) Status.restart(msg.hint);\n",
     ""),
    ("a hub that said it is going still puts a hint up",
     "      if (!_serverShutdown) Status.restart(msg.hint);\n",
     "      Status.restart(msg.hint);\n"),
    ("a switch to another session drops the hint, and one queued before the attach",
     "      _socketAttached = true;\n      // A resumed attach",
     "      _socketAttached = true;\n      Status.restart(null);\n      // A resumed attach"),
    ("a new socket keeps the hint of the hub before, a hub of before never ending it",
     "    // before never says.\n    Status.restart(null);\n",
     "    // before never says.\n"),
    ("a hub gone, shut down, refusing the page or given up on, leaves its hint up",
     "    Status.restart(null);          // a hub gone, or out of reach, restarts nothing\n",
     ""),
]

# The chat follows its bottom when its box changes size: the restart's hint
# above the status bar, a prompt grown, the window; not when the gap's
# padding changes the content box inside it.  tests/hidden_window.test.js.
CHAT_RESIZE_MUTATIONS = [
    ("a box that changes size is not followed, the newest lines left below the fold",
     "      new ResizeObserver(() => _scrollToBottom()).observe(elMessages, { box: 'border-box' });\n",
     ""),
    ("a resize pulls a reader down to the bottom",
     "      new ResizeObserver(() => _scrollToBottom()).observe(elMessages, { box: 'border-box' });\n",
     "      new ResizeObserver(() => _followToBottom()).observe(elMessages, { box: 'border-box' });\n"),
    ("the content box is watched, the gap's every padding write called back",
     "      new ResizeObserver(() => _scrollToBottom()).observe(elMessages, { box: 'border-box' });\n",
     "      new ResizeObserver(() => _scrollToBottom()).observe(elMessages);\n"),
]

HOSTNAMES_APP_MUTATIONS = [
    ("the page does not know the refusal of a misaddressed socket",
     "    4421: { label: 'not a name of the hub',\n",
     "    4499: { label: 'not a name of the hub',\n"),
]

# The suite's failed launches write where it says, never over the record a
# real failed launch left.  tests/test_launch_errors.py.
LAUNCHRECORD_MUTATIONS = [
    ("the record's place is not taken from the environment",
     "LAUNCH_ERROR_LOG = Path(os.environ.get(LAUNCH_ERROR_LOG_ENV)\n",
     "LAUNCH_ERROR_LOG = Path(None\n"),
]

# Under ORCH2_NO_DIALOG -- the suite, a mutation sweep, and every process
# they start -- the hub shows no window: its dialog and its browser opens
# ask it themselves.  tests/test_launch_errors.py.
NOWINDOW_MUTATIONS = [
    ("the dialog is shown under ORCH2_NO_DIALOG",
     "    if _no_window():\n        return\n    try:\n",
     "    try:\n"),
    ("a browser tab is opened under ORCH2_NO_DIALOG",
     "    if not _no_window():\n        webbrowser.open(url)\n",
     "    webbrowser.open(url)\n"),
    ("no window is ever shown, ORCH2_NO_DIALOG or not",
     "    return bool(os.environ.get(\"ORCH2_NO_DIALOG\"))\n",
     "    return True\n"),
]

# A tool's row in the side panel is sent its summary line, never its input
# (it goes to every tab in every status update), and its detail is read from
# the chat's block of the call when it is opened.  tests/test_panel_rows.py,
# tests/tool_panel.test.js, tests/tool_detail.test.js.
PANELROWS_TOOLS_MUTATIONS = [
    ("a row is made no header",
     "        \"header\": row_header(name, inp),\n",
     ""),

    ("a long text in a row is not cut",
     "        return text if len(text) <= ROW_TEXT_CHARS else text[:ROW_TEXT_CHARS] + \"…\"\n",
     "        return text\n"),

    ("what is no plain number goes as it is",
     "        if value is None or (isinstance(value, (bool, int, float)) and abs(value) < 1e15):\n",
     "        if not isinstance(value, str):\n"),

    ("a number of any length goes as it is",
     "        if value is None or (isinstance(value, (bool, int, float)) and abs(value) < 1e15):\n",
     "        if value is None or isinstance(value, (bool, int, float)):\n"),
]

PANELROWS_STATE_MUTATIONS = [
    ("a running row is sent its input",
     "            \"header\": info.get(\"header\") or {\"name\": info.get(\"name\")},\n            \"started_at\"",
     "            \"header\": info.get(\"header\") or {\"name\": info.get(\"name\")},\n"
     "            \"input\": info.get(\"input\"),\n            \"started_at\""),

    ("a finished row is sent its input",
     "            \"header\": info.get(\"header\") or {\"name\": info.get(\"name\")},\n            \"duration\"",
     "            \"header\": info.get(\"header\") or {\"name\": info.get(\"name\")},\n"
     "            \"input\": info.get(\"input\"),\n            \"duration\""),

    ("a row whose record has no header is sent none",
     "            \"header\": info.get(\"header\") or {\"name\": info.get(\"name\")},\n            \"started_at\"",
     "            \"header\": info.get(\"header\"),\n            \"started_at\""),
]

PANELROWS_PANELS_MUTATIONS = [
    ("a row's title is its input",
     "                    title=\"${_esc(`${name} ${summary}`.trim())}\">\n",
     "                    title=\"${_esc(JSON.stringify(t.input || {}).substring(0, 200))}\">\n"),

    ("an opened row reads no detail",
     "          _readToolDetail(rows.get(tid));\n",
     ""),

    ("a closed row keeps its detail",
     "          _toolDetails.delete(tid);\n          detail.querySelector('pre').textContent = '';\n",
     "          detail.querySelector('pre').textContent = '';\n"),

    ("a detail that comes after its row closed is drawn",
     "      if (!open() || details.get(tid) !== null) return;\n",
     ""),

    ("a detail read is not kept through a rebuild",
     "      details.set(tid, text);\n",
     ""),

    ("nothing says a detail is on its way",
     "    show(loading);\n",
     ""),

    ("a row's input is asked for as what the hub keeps of a call",
     "                'tool-input', tid, (text) => {\n",
     "                'input', tid, (text) => {\n"),

    ("the input a row came with is never used",
     "    const inp = input || t.input;\n",
     "    const inp = input;\n"),

    ("a Bash row's detail is its input, not its command",
     "    if (name === 'Bash' && inp && inp.command) return String(inp.command);\n",
     ""),

    ("a row the hub has no input for shows nothing",
     "    return `${name} ${_toolSummary(t)}`.trim();\n  }\n",
     "    return '';\n  }\n"),

    ("an input that could not be read is not said to be",
     "                    ? '\\n(its input could not be read from the hub)' : '');\n",
     "                    ? '' : '');\n"),

    ("an older hub's input, drawn, is said to be unread",
     "                  return _toolDetail(t, input) + (text === undefined && !t.input\n",
     "                  return _toolDetail(t, input) + (text === undefined\n"),
]

READWHOLE_UTIL_MUTATIONS = [
    ("only the first page is read",
     "          if (reader.more) reader.next();\n          else resolve(got);\n",
     "          resolve(got);\n"),

    ("a text no longer kept is read as empty",
     "        if (how === 'gone') {\n          resolve(null);\n",
     "        if (how === 'gone') {\n          resolve('');\n"),

    ("a page that could not be had is read as the end",
     "          reject(new Error(`could not read ${kind} ${key}`));\n",
     "          resolve(got);\n"),

    ("a page that brings nothing is asked for again",
     "        } else if (reader.more && !page.items.length) {\n",
     "        } else if (false) {\n"),
]

# A background task's row is sent its command cut, with its length, and the
# row reads the whole when it is opened.  tests/test_panel_rows.py,
# tests/tool_panel.test.js.
BGROWS_STATE_MUTATIONS = [
    ("a long command goes whole",
     "    if not isinstance(command, str) or len(command) <= ROW_COMMAND_CHARS:\n",
     "    if True:\n"),

    ("a cut command does not say how much is left out",
     "    return {\"command\": command[:ROW_COMMAND_CHARS],\n            \"command_more\": len(command) - ROW_COMMAND_CHARS}\n",
     "    return {\"command\": command[:ROW_COMMAND_CHARS]}\n"),

    ("a cut command says its whole length for what is left out",
     "            \"command_more\": len(command) - ROW_COMMAND_CHARS}\n",
     "            \"command_more\": len(command)}\n"),

    ("a running task's row is sent its whole command",
     "            **_row_command(info.get(\"command\")),\n            \"stalled\"",
     "            \"command\": info.get(\"command\"),\n            \"stalled\""),

    ("a finished task's row is sent its whole command",
     "            **_row_command(info.get(\"command\")),\n            # What a background agent said",
     "            \"command\": info.get(\"command\"),\n            # What a background agent said"),
]

BGROWS_PANEL_MUTATIONS = [
    ("an opened row reads no command",
     "          if (task) _readBgCommand(task);\n",
     ""),

    ("a command sent whole is read too",
     "    if (!(t.command_more > 0)) return;\n",
     "    if (false) return;\n"),

    ("a cut command does not say how much more there is",
     "    if (!(more > 0)) return cmd;\n",
     "    return cmd;\n"),

    ("the whole is not shown when it comes",
     "                (text) => typeof text === 'string' ? text\n",
     "                (text) => false ? text\n"),

    ("a command that could not be read is said to be no longer kept",
     "                                                   : 'the rest could not be read from the hub'),\n",
     "                                                   : 'the hub no longer keeps the rest'),\n"),

    ("a command is asked for by the call that started it, not its task",
     "                'task-command', tid,\n",
     "                'task-command', t.tool_use_id,\n"),

    ("the whole read is lost in a rebuild",
     "          + (cmd ? `<pre>${_esc(typeof whole === 'string' ? whole\n",
     "          + (cmd ? `<pre>${_esc(false ? whole\n"),

    ("a closed row keeps the whole",
     "          if (_bgCommands.delete(bid) && task) {\n",
     "          if (false) {\n"),
]

# What a side panel's opened row reads is made from the session's state.
# tests/test_panel_rows.py.
PANELREADS_SERVER_MUTATIONS = [
    ("a call the panel shows no longer is given as nothing",
     "            lambda: text_store.page_of(made(), -1 if after is None else after))\n        if page is None:\n            return {\"ok\": False, \"error\": \"not kept\"}\n",
     "            lambda: text_store.page_of(made(), -1 if after is None else after))\n        if page is None:\n            page = {\"items\": [], \"more\": False}\n"),

    ("an input's JSON is made again for each page",
     "        if \"input_json\" not in info:\n            info[\"input_json\"] = json.dumps(",
     "        if True:\n            info[\"input_json\"] = json.dumps("),

    ("a running tool's input is not given",
     "    info = st.active_tools.get(key) or st.completed_panel_tools.get(key)\n",
     "    info = st.completed_panel_tools.get(key)\n"),

    ("a finished tool's input is not given",
     "    info = st.active_tools.get(key) or st.completed_panel_tools.get(key)\n",
     "    info = st.active_tools.get(key)\n"),

    ("a running task's command is not given",
     "    info = st.background_tasks.get(key) or st.completed_panel_bg.get(key) or {}\n",
     "    info = st.completed_panel_bg.get(key) or {}\n"),

    ("a finished task's command is not given",
     "    info = st.background_tasks.get(key) or st.completed_panel_bg.get(key) or {}\n",
     "    info = st.background_tasks.get(key) or {}\n"),

    ("a panel's reads are refused",
     "    PANEL_TOOL_INPUT: _panel_tool_input,\n    PANEL_TASK_COMMAND: _panel_task_command,\n",
     ""),
]

# The images in a tool's result are kept on the hub, and fetched as their own
# bytes when the block is opened.  tests/test_result_images.py.
IMAGES_MODULE_MUTATIONS = [
    ("a WebP that moves is told still",
     "        return data[12:16] == b\"VP8X\" and len(data) > 20 and bool(data[20] & 0x02)\n",
     "        return False\n"),

    ("a GIF of one frame is told it moves",
     "        return frames >= 2\n",
     "        return True\n"),

    ("a GIF of two frames is told still",
     "        return frames >= 2\n",
     "        return frames >= 3\n"),

    ("a GIF known only by its start is told still, loop or not",
     "            return any(tag in data for tag in _GIF_LOOPS)\n",
     "            return False\n"),

    ("an APNG is told still",
     "        return _png_chunk_before_data(data, b\"acTL\")\n",
     "        return False\n"),

    ("a GIF's second frame is not looked for past its start",
     "                or (\"width\" in about and about[\"type\"] != \"image/gif\")):\n",
     "                or \"width\" in about):\n"),

    ("what moves is not said",
     "    if animated(data):\n        about[\"animated\"] = True\n",
     ""),

    ("what is no image is given out as one",
     "    return None\n\n\ndef dimensions(",
     "    return \"image/png\"\n\n\ndef dimensions("),

    ("a PNG's size is read from the wrong place",
     "            size = struct.unpack(\">II\", data[16:24])\n",
     "            size = struct.unpack(\">II\", data[12:20])\n"),

    ("a JPEG's frame is never found",
     "        if marker in _JPEG_SOF:\n",
     "        if False:\n"),

    ("a JPEG's segments are not stepped over",
     "        i += 2 + length\n",
     "        i += 2\n"),

    ("a lossless WebP's size is one short",
     "        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1\n",
     "        return (bits & 0x3FFF), ((bits >> 14) & 0x3FFF)\n"),

    ("an extended WebP's size is one short",
     "        return (int.from_bytes(data[24:27], \"little\") + 1,\n",
     "        return (int.from_bytes(data[24:27], \"little\"),\n"),

    ("an image whose source is no dict takes no place",
     "    return [b[\"source\"] if isinstance(b.get(\"source\"), dict) else {}\n"
     "            for b in content if isinstance(b, dict) and b.get(\"type\") == \"image\"]\n",
     "    return [b[\"source\"]\n"
     "            for b in content if isinstance(b, dict) and b.get(\"type\") == \"image\"\n"
     "            and isinstance(b.get(\"source\"), dict)]\n"),

    ("a history decodes every image whole to say what it is",
     "    for size in (_SNIFF_FIRST, _SNIFF_B64):\n",
     "    for size in (len(data),):\n"),
    ("a history decodes the most of every image to say what it is",
     "                or (\"width\" in about and about[\"type\"] != \"image/gif\")):\n            break\n",
     "                ):\n            break\n"),

    ("an image in a transcript is as big as its start",
     "        about[\"bytes\"] = len(body) * 3 // 4\n",
     ""),
]

IMAGES_TOOLS_MUTATIONS = [
    ("a result's images are kept nowhere",
     "        text_store.put_bytes(state, text_store.RESULT_IMAGES,\n                             result_images.key(tool_use_id, n),\n                             functools.partial(result_images.decoded, source))\n",
     ""),

    ("the tab is not told of the images",
     "    if shown:\n        msg[\"images\"] = shown\n",
     ""),

    ("an image's place is counted among those given only",
     "        shown.append({\"n\": n, **about})\n",
     "        shown.append({\"n\": len(shown), **about})\n"),
]

IMAGES_BRIDGE_MUTATIONS = [
    ("the CLI's screenshots between turns are dropped",
     "                            result_text, is_err,\n"
     "                            result_images.sources(block.content),\n",
     "                            result_text, is_err,\n"
     "                            (),\n"),

    ("a turn's screenshots are dropped",
     "                                    result_text, is_err,\n"
     "                                    result_images.sources(block.content),\n",
     "                                    result_text, is_err,\n"
     "                                    (),\n"),
]

IMAGES_STORE_MUTATIONS = [
    ("a blob is kept as lines of JSON",
     "        suffix = \".bin\" if kind in _BLOBS else \".jsonl\"\n",
     "        suffix = \".jsonl\"\n"),

    ("a blob is counted with the texts",
     "        ledger = self.blobs if kind in _BLOBS else self.documents\n        ledger.bytes += ",
     "        ledger = self.documents\n        ledger.bytes += "),
    ("a blob dropped is still counted",
     "        ledger = self.blobs if kind in _BLOBS else self.documents\n        ledger.bytes -= ",
     "        ledger = self.documents\n        ledger.bytes -= "),
    ("a blob made on the store's thread is never made",
     "        if callable(data):\n            data = data()\n",
     ""),

    ("a store whose state is gone keeps a blob",
     "        if self.closed:\n            return\n        if callable(data):\n",
     "        if callable(data):\n"),

    ("an image not kept is read from nowhere else",
     "        if data is None and elsewhere is not None:\n            data = elsewhere()\n",
     ""),
]

IMAGES_HISTORY_MUTATIONS = [
    ("the history says nothing of a result's images",
     "                        if images:\n                            sent[\"images\"] = images\n",
     ""),

    ("a result with images is not said to be where it is",
     "                        if \"kept\" in sent or images:\n",
     "                        if \"kept\" in sent:\n"),

    ("an image asked for by a place before the first is the last",
     "    return result_images.decoded(sources[n]) if 0 <= n < len(sources) else None\n",
     "    return result_images.decoded(sources[n]) if n < len(sources) else None\n"),
]

IMAGES_SERVER_MUTATIONS = [
    ("what is no image is given out",
     "    kind = result_images.image_type(data)\n    if kind is None:\n",
     "    kind = result_images.image_type(data)\n    if data is None:\n"),

    ("an image is kept by the browser's cache",
     "    \"Cache-Control\": \"no-store\",\n",
     ""),

    ("an image may be sniffed as something else",
     "    \"X-Content-Type-Options\": \"nosniff\",\n",
     ""),

    ("an image opened on its own may run what it holds",
     "    \"Content-Security-Policy\": \"default-src 'none'; sandbox\",\n",
     ""),

    ("an image from the history is read from nowhere",
     "                                       _in_transcript(\"history_results\", tool_result_image,\n                                                      st, key, n))\n",
     "                                       None)\n"),

    ("an image is looked for under another result",
     "                                                      st, key, n))\n",
     "                                                      st, key, 0))\n"),
]

IMAGES_CHAT_MUTATIONS = [
    ("an opened block draws no image",
     "    if (r.images.length) _drawImages(el, part, r.images);\n",
     ""),

    ("every image is drawn at once",
     "      for (const about of images.slice(shown, shown + _IMAGES_AT_ONCE)) {\n",
     "      for (const about of images) {\n"),

    ("more images are never offered",
     "      const left = images.length - shown;\n",
     "      const left = 0;\n"),

    ("\"show more\" shows nothing",
     "      if (!e.target.closest('.image-next')) return;\n      next();\n",
     "      if (!e.target.closest('.image-next')) return;\n"),

    ("an image is not counted",
     "      for (const c of x.body.querySelectorAll('canvas.result-image')) now += c._weight || 0;\n",
     ""),

    ("an image counts as the hub said, whatever it is drawn at",
     "      canvas._weight = _imageWeight(canvas.width, canvas.height);\n      _reweigh(el);\n",
     "      _reweigh(el);\n"),

    ("a closed block's image goes on coming, and is kept",
     "    _releaseImages(x.body);\n    x.body.replaceChildren();\n",
     "    x.body.replaceChildren();\n"),

    ("an image takes no place until it comes",
     "    _sizeCanvas(canvas, size || { w: 0, h: 0, css: 0 });\n",
     ""),

    ("an image the hub no longer keeps is drawn broken",
     "      box.replaceWith(gone);\n",
     ""),

    ("every failure is the hub no longer keeping it",
     "      gone.textContent = err && err.status === 404 ? 'the hub no longer keeps this image'\n",
     "      gone.textContent = true ? 'the hub no longer keeps this image'\n"),

    ("the header does not say a result has images",
     "                    images.length ? `${images.length} image${images.length === 1 ? '' : 's'}` : '']\n",
     "                    '']\n"),

    ("what is no image the hub described is asked for",
     "      .filter(i => i && Number.isInteger(i.n) && i.n >= 0);\n",
     "      .filter(i => i);\n"),

    ("an image is weighed as nothing until it is drawn",
     "    canvas._weight = size ? _imageWeight(size.w, size.h) : 0;\n",
     "    canvas._weight = 0;\n"),

    ("an image is drawn at its own size, not as it is shown",
     "      const room = Math.max(0, list.clientWidth - 2);\n",
     "      const room = 0;\n"),

    ("an image is drawn in CSS pixels, not the screen's",
     "    const dw = Math.max(1, Math.min(w, Math.round(css * (window.devicePixelRatio || 1))));\n",
     "    const dw = Math.max(1, Math.min(w, Math.round(css)));\n"),

    ("an image is drawn past its own size",
     "    const dw = Math.max(1, Math.min(w, Math.round(css * (window.devicePixelRatio || 1))));\n",
     "    const dw = Math.max(1, Math.round(css * (window.devicePixelRatio || 1)));\n"),

    ("an image is decoded whole",
     "    let bitmap = await createImageBitmap(blob, size ? fit(size) : {});\n",
     "    let bitmap = await createImageBitmap(blob, {});\n"),

    ("one decoded whole is shown whole",
     "      if (bitmap.width !== want.w) {\n",
     "      if (false) {\n"),

    ("one decoded whole is kept once fitted",
     "        bitmap.close();\n        bitmap = await createImageBitmap(blob, fit(want));\n",
     "        bitmap = await createImageBitmap(blob, fit(want));\n"),

    ("a decoded bitmap not shown is kept",
     "      // Handed over, it is the canvas's: closing it then does nothing.\n      bitmap.close();\n",
     ""),

    ("the image is drawn into a 2D context",
     "      const shown = canvas.getContext('bitmaprenderer');\n",
     "      const shown = canvas.getContext('2d');\n"),

    ("a closed canvas still shows its image",
     "      if (canvas._shown) canvas._shown.transferFromImageBitmap(null);\n",
     ""),

    ("a closed canvas keeps its pixels",
     "      canvas.width = 0;\n      canvas.height = 0;\n      canvas._weight = 0;\n",
     "      canvas._weight = 0;\n"),

    ("a closed block's image goes on coming",
     "    canvas._release = () => {\n      job.abort();\n",
     "    canvas._release = () => {\n"),

    ("one drawn is still said to be on its way",
     "      box.classList.remove('loading');\n",
     ""),

    ("an image does not open at its own size",
     "    link.href = url;\n",
     ""),

    ("an image cannot be saved under a name",
     "    save.download = `${el._tool.id}-${about.n + 1}.${_IMAGE_EXT[about.type] || 'png'}`;\n",
     ""),

    ("an image is decoded to the hub's shape, squashing one its EXIF turns",
     "    const fit = (s) => ({ resizeWidth: s.w, resizeQuality: 'high' });\n",
     "    const fit = (s) => ({ resizeWidth: s.w, resizeHeight: s.h, resizeQuality: 'high' });\n"),

    ("a turned image is not seen to be",
     "        : _turned(bitmap, own) ? { w: own.h, h: own.w } : own;\n",
     "        : own;\n"),

    ("one closed during its first decoding is decoded on",
     "    try {\n      if (signal.aborted) return false;\n",
     "    try {\n"),

    ("one closed during its second decoding is shown",
     "        bitmap = await createImageBitmap(blob, fit(want));\n        if (signal.aborted) return false;\n",
     "        bitmap = await createImageBitmap(blob, fit(want));\n"),

    ("one decoded whole regardless is sized as asked, not as decoded",
     "      _sizeCanvas(canvas, { css: want.css, w: bitmap.width, h: bitmap.height });\n",
     "      _sizeCanvas(canvas, want);\n"),

    ("a list's width is not watched",
     "      list._observer.observe(list);\n",
     ""),

    ("a list is drawn again at any change of width",
     "      if (Math.abs(want.w - canvas._drawnFor) <= canvas._drawnFor * _REFIT_CHANGE) continue;\n",
     ""),

    ("a redraw goes by the width decoded, not the width drawn for",
     "      if (Math.abs(want.w - canvas._drawnFor) <= canvas._drawnFor * _REFIT_CHANGE) continue;\n",
     "      if (Math.abs(want.w - canvas.width) <= canvas.width * _REFIT_CHANGE) continue;\n"),

    ("the width an image was drawn for is not kept",
     "      canvas._drawnFor = want.w;\n",
     ""),

    ("an image shown goes before the one drawn again comes",
     "      if (box.classList.contains('loading')) {\n",
     "      if (true) {\n"),

    ("the one shown is kept once the one drawn again takes its place",
     "        old._next = null;\n        old._release();\n",
     "        old._next = null;\n"),

    ("one drawn again goes on coming for a block let go of",
     "      job.abort();\n      if (canvas._next) canvas._next._release();\n",
     "      job.abort();\n"),

    ("a redraw goes on coming once the list changes again",
     "      } else {\n        if (canvas._next) canvas._next._release();\n",
     "      } else {\n"),

    ("an image drawn again forgets the size decoding found",
     "        canvas._next = _image(el, box._about, room, canvas._natural, box)\n",
     "        canvas._next = _image(el, box._about, room, null, box)\n"),

    ("its line keeps the hub's size, not the one decoding found",
     "      line.textContent = _aboutText(about, canvas._natural);\n      canvas._weight",
     "      canvas._weight"),

    ("a list not laid out is drawn again at its own size",
     "    if (!list.isConnected || !room) return;\n",
     "    if (!list.isConnected) return;\n"),

    ("a list gone is drawn again",
     "    if (!list.isConnected || !room) return;\n",
     "    if (!room) return;\n"),

    ("what a list drawn again holds is not counted",
     "          .querySelector('canvas.result-image');\n      }\n    }\n    _reweigh(el);\n",
     "          .querySelector('canvas.result-image');\n      }\n    }\n"),

    ("a closed block's list goes on watching its width",
     "      if (list._observer) list._observer.disconnect();\n",
     ""),

    ("an image that moves does not say it is shown still",
     "      + (about.animated === true ? ', animated: open it to see it move' : '');\n",
     "      + '';\n"),
]

LAZYRESULTS_BRIDGE_MUTATIONS = [
    ("a task's ending is sent whole",
     "            **task_end_texts(state, cmd, summary, output),\n",
     "            \"summary\": summary, \"output\": output,\n"),
]

LAZYRESULTS_STORE_MUTATIONS = [
    ("a document kept again is added to, not replaced",
     "            with open(path, \"wb\") as f:\n",
     "            with open(path, \"ab\") as f:\n"),

    ("a closed store keeps a document",
     "        if self.closed:\n            return\n        self._keep_now(kind, key, \"\".join(",
     "        self._keep_now(kind, key, \"\".join("),

    ("a page is read from the start whatever its cursor",
     "                start = cursor\n",
     "                pass\n"),

    ("the page asked for is the one read last",
     "                if item is not None and item[\"n\"] > after:\n",
     "                if item is not None and item[\"n\"] >= after:\n"),

    ("more is always said to come",
     "                    more = item.get(\"rest\", 0) > 0\n",
     "                    more = True\n"),

    ("the next page is read from the start",
     "                            \"rest\": item.get(\"rest\", 0), \"cursor\": start}\n",
     "                            \"rest\": item.get(\"rest\", 0), \"cursor\": 0}\n"),

    ("a piece runs past its page",
     "    end = at + PAGE_CHARS\n    return {\"n\": n,",
     "    end = at + PAGE_CHARS + 1\n    return {\"n\": n,"),

    ("a piece says the whole text comes after it",
     "\"rest\": max(0, len(text) - end)}\n",
     "\"rest\": len(text)}\n"),

    ("an empty text is no page",
     "    return max(1, -(-len(text) // PAGE_CHARS))\n",
     "    return -(-len(text) // PAGE_CHARS)\n"),

    ("a page past the end of one read elsewhere is the last again",
     "    if n >= _pages_in(text):\n",
     "    if False:\n"),

    ("a lone surrogate is kept as it is",
     "    except UnicodeEncodeError:\n        return re.sub(",
     "    except UnicodeEncodeError:\n        return text\n        return re.sub("),

    ("an agent's text is kept with its lone surrogate",
     "            line = {**line, \"text\": _well_formed(line[\"text\"])}\n",
     "            pass\n"),

    ("a store keeps every document",
     "        while ledger.bytes > bound and len(ledger.entries) > 1:\n",
     "        while False:\n"),

    ("a store past its bound drops the document it has just kept",
     "        while ledger.bytes > bound and len(ledger.entries) > 1:\n",
     "        while ledger.bytes > bound and len(ledger.entries) > 0:\n"),

    ("a document kept again stays where it was in the order",
     "        ledger.bytes += len(data) - ledger.entries.pop((kind, key), 0)\n",
     "        ledger.bytes += len(data) - ledger.entries.get((kind, key), 0)\n"),

    ("a document dropped is still counted",
     "        ledger.bytes -= ledger.entries.pop((kind, key), 0)\n",
     ""),

    ("one kept elsewhere is never read there",
     "            text = elsewhere()\n",
     "            text = None\n"),

    ("the store is not read first",
     "        page = None if store is None else store.read_now(kind, key, after, cursor)\n",
     "        page = None\n"),
]

LAZYRESULTS_HISTORY_MUTATIONS = [
    ("the history sends a long result whole",
     "                        sent = sent_result(text)\n",
     "                        sent = {\"content\": text}\n"),

    ("the history does not say where a kept one is",
     "                            sent[\"at\"] = at\n",
     "                            pass\n"),

    ("a line's offset is where it ends",
     "            line_at, at = at, at + len(raw)\n",
     "            line_at, at = at + len(raw), at + len(raw)\n"),

    ("a tail read counts its offsets from where it began, not the file's start",
     "            at += len(fb.readline())        # the partial line before\n",
     "            fb.readline()\n            at = 0\n"),

    ("another tool's result in the record is taken for it",
     "        if (isinstance(block, dict) and block.get(\"type\") == kind\n"
     "                and block.get(id_field) == tool_use_id):\n",
     "        if (isinstance(block, dict) and block.get(\"type\") == kind):\n"),
]

LAZYRESULTS_SERVER_MUTATIONS = [
    ("the history's offsets go to the tab",
     "            where[m[\"tool_use_id\"]] = (str(jsonl), m.pop(\"at\"))\n",
     "            where[m[\"tool_use_id\"]] = (str(jsonl), m[\"at\"])\n"),

    ("the history's offsets are not kept",
     "            where[m[\"tool_use_id\"]] = (str(jsonl), m.pop(\"at\"))\n",
     "            pass\n"),

    ("a result from the history is not read from its transcript",
     "    text_store.TOOL_RESULTS: functools.partial(_in_transcript, \"history_results\",\n                                               tool_result_text),\n",
     "    text_store.TOOL_RESULTS: lambda _st, _key: None,\n"),

    ("a document is read as a list",
     "    elif kind in _DOCUMENTS:\n        after = _sent_int(body.get(\"after\"))\n",
     "    elif False:\n        after = _sent_int(body.get(\"after\"))\n"),

    ("a document's first page is its second",
     "-1 if after is None else after,",
     "0 if after is None else after,"),

    ("what nothing keeps is given as nothing",
     "                                     _DOCUMENTS[kind](st, key))\n        if page is None:\n            return {\"ok\": False, \"error\": \"not kept\"}\n",
     "                                     _DOCUMENTS[kind](st, key))\n        if page is None:\n            page = {\"items\": []}\n"),

    ("a document is given whole",
     "    if kind in _DOCUMENTS:\n        # Read a page at a time",
     "    if False:\n        # Read a page at a time"),

    ("a task's output is not given",
     "    text_store.TASK_OUTPUTS: lambda _st, _key: None,\n",
     ""),

    ("a document's kind is refused",
     "    document = isinstance(kind, str) and kind in _DOCUMENTS\n",
     "    document = False\n"),
]

LAZYRESULTS_READER_MUTATIONS = [
    ("two pages are asked for at once",
     "    if (this.loading || !this.more) return Promise.resolve();\n",
     "    if (!this.more) return Promise.resolve();\n"),

    ("a page is asked for without the one before it",
     "    const body = { rid: rid(), kind: this.kind, key: this.key, after: this.last };\n",
     "    const body = { rid: rid(), kind: this.kind, key: this.key };\n"),

    ("the next page is asked for without where to read from",
     "after: this.last };\n    if (this.cursor !== null) body.cursor = this.cursor;\n",
     "after: this.last };\n"),

    ("a text not kept is taken for a failure",
     "      if (page && page.ok === false && page.error === 'not kept') {\n",
     "      if (false) {\n"),

    ("an answer that is no page is not a failure",
     "        this.failed = true;\n        this.onPage(this, 'failed', page);\n",
     "        this.onPage(this, 'failed', page);\n"),

    ("a request that failed is not a failure",
     "      this.failed = true;\n      this.onPage(this, 'failed', null);\n",
     "      this.onPage(this, 'failed', null);\n"),

    ("a page already read is taken again",
     "typeof i.n === 'number' && i.n > this.last\n",
     "typeof i.n === 'number'\n"),

    ("the last page read is not remembered",
     "      if (got.length) this.last = got[got.length - 1].n;\n",
     ""),

    ("more is never offered",
     "      this.more = !!page.more;\n      this.rest =",
     "      this.more = false;\n      this.rest ="),

    ("how much is left is not said",
     "      this.rest = typeof page.rest === 'number' ? page.rest : null;\n",
     "      this.rest = null;\n"),

    ("where the next page starts is not kept",
     "      this.cursor = typeof page.cursor === 'number' ? page.cursor : null;\n"
     "      this.onPage(",
     "      this.cursor = null;\n      this.onPage("),
]

LAZYRESULTS_CHAT_MUTATIONS = [
    ("a kept result is not read",
     "               r.kept ? ['result', t.id] : null);\n",
     "               null);\n"),

    ("a kept result keeps the words for an older page",
     "                       sent: _sentWhole(kept ? '' : msg.content) });\n",
     "                       sent: _sentWhole(msg.content) });\n"),

    ("a block open when its result comes does not read it",
     "    _drawResult(el, part);\n    _readKept(el);\n",
     "    _drawResult(el, part);\n"),

    ("opening a block reads nothing",
     "    x.build(x.body);\n    _readKept(el);\n",
     "    x.build(x.body);\n"),

    ("closing a block keeps what it read",
     "    x.body.replaceChildren();\n",
     ""),

    ("what an open block read is read again",
     "      if (sec.reader) continue;\n",
     ""),

    ("an answer for a block closed since is taken",
     "    if (sec.reader !== reader || !sec.el.isConnected) return;\n",
     "    if (!sec.el.isConnected) return;\n"),

    ("what was read into a result replaced is still a section of the block",
     "    el._kept = (el._kept || []).filter(sec => !part.contains(sec.pre));\n",
     ""),

    ("what a closed block was reading goes on being read",
     "    for (const sec of el._kept || []) sec.reader = null;\n",
     ""),

    ("the page that came is not shown",
     "        sec.pre.append(text);\n",
     ""),

    ("a text the hub keeps no longer is not said",
     "    if (r && r.gone) {\n",
     "    if (false) {\n"),

    ("one that could not be had cannot be asked for again",
     "    } else if (r && r.failed) {\n",
     "    } else if (false) {\n"),

    ("more is never offered",
     "    } else if (r && r.more) {\n",
     "    } else if (false) {\n"),

    ("\"load more\" asks for nothing",
     "    sec.reader.next();\n    _setKeptMore(sec);\n    _reweigh(sec.el);\n  }\n",
     "    _setKeptMore(sec);\n    _reweigh(sec.el);\n  }\n"),

    ("an older hub's long result is kept whole",
     "    if (s.length <= _SENT_WHOLE_MAX) return { text: s, cut: 0 };\n",
     "    return { text: s, cut: 0 };\n"),

    ("what an older hub's long result lost is not said",
     "    if (!sent.cut) return;\n",
     "    return;\n"),

    ("a task's kept output is drawn from the words for an older page",
     "    const keptOutput = msg.output_kept > 0 && msg.key;\n",
     "    const keptOutput = false;\n"),

    ("a task's kept summary is drawn from the words for an older page",
     "    const keptSummary = msg.summary_kept > 0 && msg.key;\n",
     "    const keptSummary = false;\n"),

    ("the hub's headline is not taken",
     "    let headerOneLine = typeof msg.headline === 'string' ? msg.headline : null;\n",
     "    let headerOneLine = null;\n"),

    ("a kept output loses its note",
     "      _keptSection(el, body, title, note, keptAs[0], keptAs[1]);\n",
     "      _keptSection(el, body, title, '', keptAs[0], keptAs[1]);\n"),
]

# The list is bounded by the text it holds, not only by its count.
# tests/kept_results.test.js.
SCROLLBACK_CHAT_MUTATIONS = [
    ("the list is not bounded by its text",
     "    if (!tooMany && _counted() <= SCROLLBACK_CHARS) return;\n",
     "    if (!tooMany) return;\n"),

    ("a trim takes nothing for the text",
     "    while (take < last && (take < remove || (over && take < stop && left > target))) {\n",
     "    while (take < last && take < remove) {\n"),

    ("a trim takes all but the newest",
     "    while (take < last && (take < remove || (over && take < stop && left > target))) {\n",
     "    while (take < last && (take < remove || (over && take < stop))) {\n"),

    ("the trim for the text takes the block being read",
     "    while (take < last && (take < remove || (over && take < stop && left > target))) {\n",
     "    while (take < last && (take < remove || (over && left > target))) {\n"),

    ("what the block being read holds counts against the budget",
     "    return _heldChars - (reading ? reading._held || 0 : 0);\n",
     "    return _heldChars;\n"),

    ("what a trim takes is not taken off",
     "    _heldChars -= removed;\n",
     ""),

    ("what the blocks read is never let go of first",
     "      if (!keep.includes(el)) _setOpen(el, false);\n",
     ""),

    ("the block being read lets go too",
     "    const keep = [_reading(), _opened[_opened.length - 1]];\n",
     "    const keep = [_opened[_opened.length - 1]];\n"),
    ("the block opened last lets go too",
     "    const keep = [_reading(), _opened[_opened.length - 1]];\n",
     "    const keep = [_reading()];\n"),
    ("any block opened is the one being read",
     "      if (el.isConnected && ((el._kept && el._kept.length)\n                             || el._expand.body.querySelector('.result-images'))) return el;\n",
     "      if (el.isConnected) return el;\n"),
    ("a block of images is not one being read",
     "                             || el._expand.body.querySelector('.result-images'))) return el;\n",
     "                             )) return el;\n"),
    ("a block trimmed away still counts what comes for it",
     "    if (!n || el._gone) return;\n",
     "    if (!n) return;\n"),
    ("a result drawn again leaves its images coming, or kept",
     "    _releaseImages(part);\n    part.replaceChildren();\n",
     "    part.replaceChildren();\n"),
    ("an image of a block trimmed away goes on coming",
     "    node._gone = true;\n    _releaseImages(node);\n",
     "    node._gone = true;\n"),
    ("a message trimmed away is not marked gone",
     "    node._gone = true;\n    _releaseImages(node);\n",
     "    _releaseImages(node);\n"),
    ("a page that comes for a block trimmed away is taken",
     "    if (sec.reader !== reader || !sec.el.isConnected) return;\n",
     "    if (sec.reader !== reader) return;\n"),
    ("the trim takes a reply still streaming",
     "      last = Math.min(last, Array.prototype.indexOf.call(kids, _streamingEl) - first);\n",
     ""),
    ("a view cleared still counts what comes for it",
     "    for (const node of elMessages.children) _letGo(node);\n",
     ""),

    ("the blocks opened are not kept in order",
     "        _opened.push(el);\n",
     "        _opened.unshift(el);\n"),

    ("a block opened again, or closed, keeps its place in the order",
     "      _opened = _opened.filter(e => e !== el);\n      if (open) {\n",
     "      if (open) {\n"),

    ("a backfill counts its results as messages",
     "      _noteTrimmed(messages.filter(m => (m.type || m.role) !== 'tool_result').length);\n",
     "      _noteTrimmed(messages.length);\n"),

    ("the line that says how many went is trimmed too",
     "    const first = _trimNote && kids[0] === _trimNote ? 1 : 0;\n",
     "    const first = 0;\n"),

    ("the line says the wrong number",
     "    _noteTrimmed(messages);\n",
     "    _noteTrimmed(1);\n"),

    ("history older than what went is drawn",
     "    if (_trimNote) {\n      // Older than what the list has let go of already",
     "    if (false) {\n      // Older than what the list has let go of already"),

    ("clearing keeps the count",
     "    _heldChars = 0;\n",
     ""),

    ("clearing keeps the line",
     "    _trimNote = null;\n",
     ""),

    ("a message's own text is not counted when it goes",
     "    let n = node._held || 0;\n",
     "    let n = 0;\n"),

    ("the text of the messages in a group is not counted when it goes",
     "    for (const m of node.querySelectorAll('.msg')) n += m._held || 0;\n",
     ""),

    ("nothing drawn is counted",
     "    _hold(el, el.textContent.length);\n",
     ""),

    ("a streamed reply is not counted",
     "        _weigh(_streamingEl);\n",
     ""),

    ("a /btw answer is not counted",
     "    if (target.isConnected) _hold(target.closest('.msg'), (msg.text || '').length);\n",
     ""),

    ("a result sent whole is not counted",
     "    _keep(el, r.sent.text.length - (t.result ? t.result.sent.text.length : 0));\n",
     ""),

    ("what an opened block reads is not counted",
     "    _setKeptMore(sec);\n    _reweigh(sec.el);\n    _scrollToBottom();\n",
     "    _setKeptMore(sec);\n    _scrollToBottom();\n"),

    ("what a closed block read is still counted",
     "    x.body.replaceChildren();\n    _reweigh(el);\n",
     "    x.body.replaceChildren();\n"),

    ("what a block draws is counted as it was",
     "    _hold(el, now - x.held);\n    x.held = now;\n",
     "    _hold(el, now - x.held);\n"),
]

# A tool block's detail is drawn when it is opened, from what the block
# keeps, and let go of when it is closed; an input's long fields are read
# whole from the hub then.  tests/tool_detail.test.js.
LAZYDETAIL_CHAT_MUTATIONS = [
    ("a tool block's detail is drawn as it comes",
     "    if (isAsk) _build(el);\n",
     "    _build(el);\n"),

    ("a question is not drawn open",
     "    if (isAsk) _build(el);\n",
     ""),

    ("opening draws nothing",
     "        _opened.push(el);\n        _build(el);\n",
     "        _opened.push(el);\n"),

    ("closing keeps the detail",
     "      } else {\n        _empty(el);\n      }\n",
     "      } else {\n      }\n"),

    ("what a block keeps to draw from is not counted",
     "    _keep(el, JSON.stringify(input).length);\n",
     ""),

    ("a result's size in the header is not counted",
     "          _hold(el, hint.length - hintEl.textContent.length);\n",
     ""),

    ("a kept field is drawn as the hub's words for an older page",
     "      input[field] = `(${Number(kept[field]).toLocaleString('en-US')} characters)`;\n",
     ""),

    ("a kept input is drawn as sent, not read",
     "    if (!t.kept) {\n      draw(t.input);\n",
     "    if (true) {\n      draw(t.input);\n"),

    ("what was read of an input is laid over nothing",
     "      draw(fields && typeof fields === 'object' ? { ...t.input, ...fields } : t.input);\n",
     "      draw(t.input);\n"),

    ("a whole text is drawn from its first page",
     "        if (reader.more) {\n          reader.next();\n",
     "        if (false) {\n          reader.next();\n"),

    ("a whole text is shown a page at a time",
     "      if (sec.whole) {\n",
     "      if (false) {\n"),

    ("the place a whole text was read into stays",
     "    sec.el._kept = sec.el._kept.filter(s => s !== sec);\n",
     ""),
    ("an input the hub keeps no longer draws nothing of it",
     "    } else if (how === 'gone' && sec.whole) {\n",
     "    } else if (false) {\n"),
    ("an input the hub keeps no longer draws only that",
     "        draw(t.input);\n        const gone = document.createElement('div');\n",
     "        const gone = document.createElement('div');\n"),
    ("a Write's lines are counted from its first break",
     "    return text.split(/\\r\\n|\\r|\\n/).length - (/[\\r\\n]$/.test(text) ? 1 : 0);\n",
     "    return text.split(/\\r\\n|\\r|\\n/).length;\n"),

    ("a result that comes again is drawn beside the first",
     "    _releaseImages(part);\n    part.replaceChildren();\n",
     "    _releaseImages(part);\n"),

    ("a result that comes while it is open waits for it to open again",
     "    t.result = r;\n    _redrawResult(el);\n",
     "    t.result = r;\n"),

    ("a question answered still says where to answer it",
     "      el._tool.asking = false;\n      _redrawResult(el);\n",
     "      _redrawResult(el);\n"),

    ("a question answered says where to answer it when drawn again",
     "    if (r.awaiting) {\n      if (!t.asking) return;\n",
     "    if (r.awaiting) {\n"),

    ("the denial meant for Claude is drawn",
     "    if (r.awaiting) {\n",
     "    if (false) {\n"),

    ("a kept command's header says nothing of it",
     "    if (h.name === 'Bash')  return _bashSummary(inp, kept && kept.command ? h : null);\n",
     "    if (h.name === 'Bash')  return _bashSummary(inp, null);\n"),

    ("a kept command of one line is told of by its size",
     "      if (h.command_lines === 1) return `<span class=\"sum-cmd\">${_esc(h.command_preview || '')}</span>`;\n",
     ""),

    ("a Write's lines are counted here, not by the hub",
     "      const lines = typeof h.line_count === 'number' ? h.line_count\n",
     "      const lines = false ? h.line_count\n"),

    ("kept todos are counted as none",
     "        : typeof h.todo_count === 'number' ? h.todo_count : 0;\n",
     "        : 0;\n"),

    ("a task's detail is drawn without its command",
     "        if (task.cmd) _section(el, body, 'Command', '', task.cmd, true);\n",
     ""),

    ("what a task keeps to draw from is not counted",
     "      _keep(el, (t.cmd ? t.cmd.text.length : 0) + (t.summary ? t.summary.text.length : 0)\n",
     "      (0 + (t.summary ? t.summary.text.length : 0)\n"),
]

# tools/starve.py x tests/test_stress_tool.py: starving the tests on purpose
# (design.md section 10, "Starving the tests on purpose").  The three marked
# "outside lowprio.py" survive a sweep run under tools/lowprio.py, where every
# process is idle already, so a priority neither set nor put back shows.
STARVE_MUTATIONS = [
    ("the switch interval is not put back after a phase",
     "        # The interval first: the join would otherwise wait the long one out.\n"
     "        sys.setswitchinterval(self._interval_before)\n",
     ""),
    ("stop() neither stops the spinning thread nor waits for it",
     "        self._stop.set()\n"
     "        # The interval first: the join would otherwise wait the long one out.\n"
     "        sys.setswitchinterval(self._interval_before)\n"
     "        self.thread.join()\n",
     "        sys.setswitchinterval(self._interval_before)\n"),
    ("the thread waits instead of spinning, and starves nothing",
     "        while not stop.is_set():\n            if clock() >= look_at:\n",
     "        while not stop.wait(0.001):\n            if clock() >= look_at:\n"),
    ("the thread never pauses, through imports and pytest's own code alike",
     "                if _in_machinery(me):\n                    stop.wait(self.PAUSE_S)\n"
     "                    continue\n",
     ""),
    ("the thread spins through pytest's own code",
     "    return owner is not None and owner.startswith(_PYTEST_DIR)\n",
     "    return False\n"),
    ("the thread spins through imports",
     "        if name in _IMPORTLIB:\n            return True\n",
     ""),
    ("whose code a thread runs is its innermost frame's, the standard library's too",
     "        if owner is None and not (name.startswith(\"<frozen \") or (\n"
     "                name.startswith(_STDLIB) and not name.startswith(_SITE))):\n",
     "        if owner is None:\n"),
    ("a frozen module's code is taken for a test's",
     "        if owner is None and not (name.startswith(\"<frozen \") or (\n",
     "        if owner is None and not (False or (\n"),
    ("the installed packages are taken for the standard library",
     "                name.startswith(_STDLIB) and not name.startswith(_SITE))):\n",
     "                name.startswith(_STDLIB))):\n"),
    ("a thread of the standard library's alone is taken for pytest's",
     "    return owner is not None and owner.startswith(_PYTEST_DIR)\n",
     "    return owner is None or owner.startswith(_PYTEST_DIR)\n"),
    ("every phase is starved, asked or not",
     "    if gil is None or phase not in item.config.stash[GIL_PHASES_KEY]:\n",
     "    if gil is None:\n"),
    ("GIL and core starvation are taken together",
     "    if count and gil:\n",
     "    if False:\n"),
    ("a phase that is none is taken",
     "        if not asked or not asked <= set(PHASES):\n",
     "        if not asked:\n"),
    ("a phase named with a space before it is none",
     "        asked = frozenset(filter(None, (ph.strip() for ph in phases.split(\",\"))))\n",
     "        asked = frozenset(filter(None, phases.split(\",\")))\n"),
    ("--starve-interval and --starve-phases are taken without --starve-gil",
     "    if not gil and (interval is not None or phases is not None):\n",
     "    if False:\n"),
    ("a test's setup is never starved, asked or not",
     "def pytest_runtest_setup(item: pytest.Item):\n    return (yield from _starving(item, \"setup\"))\n",
     "def pytest_runtest_setup(item: pytest.Item):\n    return (yield)\n"),
    ("a test's call is never starved",
     "def pytest_runtest_call(item: pytest.Item):\n    return (yield from _starving(item, \"call\"))\n",
     "def pytest_runtest_call(item: pytest.Item):\n    return (yield)\n"),
    ("a test's teardown is never starved, asked or not",
     "def pytest_runtest_teardown(item: pytest.Item):\n    return (yield from _starving(item, \"teardown\"))\n",
     "def pytest_runtest_teardown(item: pytest.Item):\n    return (yield)\n"),

    ("a spinner is not pinned of itself",
     "        psutil.Process(p.pid).cpu_affinity([cpu])\n",
     "        psutil.Process(p.pid)\n"),
    ("a spinner is made at normal priority (caught outside lowprio.py)",
     "        creationflags=subprocess.IDLE_PRIORITY_CLASS | subprocess.DETACHED_PROCESS)\n",
     "        creationflags=subprocess.DETACHED_PROCESS)\n"),
    ("a spinner is started by sys.executable, a venv's launcher of the interpreter",
     "        [getattr(sys, \"_base_executable\", sys.executable), \"-I\", \"-S\", \"-c\", SPIN],\n",
     "        [sys.executable, \"-I\", \"-S\", \"-c\", SPIN],\n"),
    ("a spinner ignores the end of its stdin",
     "    \"threading.Thread(target=watch, daemon=True).start()\\n\"\n",
     ""),
    ("a CPU the tests may not use is taken",
     "        elif cpu not in affinity:\n",
     "        elif False:\n"),
    ("the spinners start with the session, and starve its collection",
     "            config.stash[CORES_KEY] = CoreStarver(count, cpu)\n",
     "            config.stash[CORES_KEY] = CoreStarver(count, cpu)\n"
     "            config.stash[CORES_KEY].start()\n"),
    ("the test process is not pinned beside its spinners",
     "            me.cpu_affinity([self.cpu])\n",
     ""),
    ("the test process is not lowered to idle (caught outside lowprio.py)",
     "            me.nice(psutil.IDLE_PRIORITY_CLASS)\n",
     ""),
    ("the spinners are not put in kill-on-close jobs",
     "        spinner.job = proc_guard.SessionJob.adopt(p.pid)\n",
     "        spinner.job = None\n"),
    # The dropped spinner's pipe is closed as it is collected, and it ends
    # of itself a moment later: after the test's look.
    ("the spinners are left running at the session's end",
     "                spinner.end()\n",
     "                pass\n"),
    ("a spinner that will not end leaves the rest running, and the process pinned",
     "            try:\n                spinner.end()\n            except Exception as exc:\n"
     "                failed.append(exc)\n",
     "            spinner.end()\n"),
    ("a spinner that would not end is not said",
     "        if failed:\n            raise failed[0]\n",
     ""),
    ("the test process's affinity is not put back",
     "            me.cpu_affinity(affinity)\n",
     ""),
    ("the test process's priority is not put back (caught outside lowprio.py)",
     "            me.nice(nice)\n",
     ""),

    ("a test's duration is its last phase's alone",
     "        rec[\"duration\"] += report.duration\n",
     "        rec[\"duration\"] = report.duration\n"),
    ("a skipped test is reported passed",
     "        elif report.skipped:\n            rec[\"outcome\"] = \"skipped\"\n",
     ""),
    ("a failure in setup or teardown is reported failed, not an error",
     "            rec[\"outcome\"] = \"failed\" if report.when == \"call\" else \"error\"\n",
     "            rec[\"outcome\"] = \"failed\"\n"),
    ("a failed call whose teardown fails too is reported an error",
     "        if rec[\"outcome\"] in (\"failed\", \"error\"):\n            return\n",
     ""),
    ("a collection error is not reported",
     "    def pytest_collectreport(self, report: pytest.CollectReport) -> None:\n"
     "        if report.failed:\n",
     "    def pytest_collectreport(self, report: pytest.CollectReport) -> None:\n"
     "        if False:\n"),
    ("the report is not flushed as it goes",
     "        self._file.flush()\n",
     ""),
    ("the spinners are not named in the report",
     "        report.write({\"spinners\": cores.identities, \"cpu\": cores.cpu})\n",
     "        pass\n"),
]

# tools/stress.py x tests/test_stress_tool.py: the runner.
STRESS_MUTATIONS = [
    ("a run pytest failed passes when no test it names did",
     "        return self.rc != 0 or self.left > 0 or bool(self.bad_tests())\n",
     "        return self.left > 0 or bool(self.bad_tests())\n"),
    ("a failed test fails its run only through pytest's exit status",
     "        return self.rc != 0 or self.left > 0 or bool(self.bad_tests())\n",
     "        return self.rc != 0 or self.left > 0\n"),
    ("a spinner left behind does not fail its run",
     "        return self.rc != 0 or self.left > 0 or bool(self.bad_tests())\n",
     "        return self.rc != 0 or bool(self.bad_tests())\n"),
    ("the report's spinners are not read",
     "            spinners += [(int(pid), float(created)) for pid, created in rec[\"spinners\"]]\n",
     "            pass\n"),
    ("spinners are not looked for after a run",
     "        run.left = end_spinners(spinners)\n",
     "        run.left = 0\n"),
    ("a process that merely got a spinner's pid is killed",
     "    alive = [p for p in (proc_guard.Descendant(*s).running() for s in spinners)\n",
     "    alive = [p for p in (psutil.Process(s[0]) for s in spinners)\n"),
    ("a run is not put in a job: a runner killed outright leaves it running",
     "        job = proc_guard.SessionJob.adopt(proc.pid)\n",
     "        job = None\n"),
    ("a run runs before it is put in its job",
     "                                creationflags=CREATE_SUSPENDED)\n",
     "                                )\n"),
    ("what a run leaves running is left running",
     "            end_job(job)                    # what else the run left running\n",
     "            pass\n"),
    ("a timed-out run is not killed",
     "            if run.rc is None:              # timed out, or cut short\n",
     "            if False:\n"),
    ("a timed-out run's job is not ended",
     "    if job is not None:\n        end_job(job)\n    else:\n",
     "    if job is not None:\n        pass\n    else:\n"),
    ("a job ended is not ended",
     "    job.end()\n    psutil.wait_procs(doomed, timeout=10)\n",
     "    psutil.wait_procs(doomed, timeout=10)\n"),
    ("a timed-out run with no job leaves its descendants running",
     "        proc_guard.reap_descendants(descendants)\n",
     "        pass\n"),
    ("the modes do not take turns",
     "        for n in range(1, opts.runs + 1):\n            for mode in modes:\n",
     "        for mode in modes:\n            for n in range(1, opts.runs + 1):\n"),
    ("gil's runs are not given the interval",
     "        args += [\"--starve-gil\", \"--starve-interval\", str(interval), \"--starve-phases\", phases]\n",
     "        args += [\"--starve-gil\", \"--starve-phases\", phases]\n"),
    ("gil's runs are not given the phases",
     "        args += [\"--starve-gil\", \"--starve-interval\", str(interval), \"--starve-phases\", phases]\n",
     "        args += [\"--starve-gil\", \"--starve-interval\", str(interval)]\n"),
    ("a passing run's output is kept",
     "                        f.unlink(missing_ok=True)\n",
     "                        pass\n"),
    ("a failing run's output is deleted too",
     "                if not run.failed and not opts.keep_all:\n",
     "                if not opts.keep_all:\n"),
    ("the summary is written only at the end, which a runner killed never reaches",
     "                _write_summary(out, summarize(runs, modes, opts.list_all)[1])\n",
     ""),
    ("the summary is written in place, which a runner killed meanwhile cuts short",
     "    file_replace.write_whole(out / \"summary.json\", json.dumps(data, indent=1).encode(\"utf-8\"))\n",
     "    (out / \"summary.json\").write_bytes(json.dumps(data, indent=1).encode(\"utf-8\"))\n"),
    ("every run a test ran in counts as a pass",
     "                \"passed\": sum(o == \"passed\" for o, _ in ran),\n",
     "                \"passed\": len(ran),\n"),
    ("no mode at all is taken, and no run passes as ok",
     "    if not modes:\n",
     "    if False:\n"),
    ("a timeout of 0 is taken",
     "    if not opts.timeout > 0:\n",
     "    if False:\n"),
    ("a run pytest refused is counted as one more failed run",
     "                if run.rc == PYTEST_USAGE_ERROR and not run.tests:\n",
     "                if False:\n"),
    ("an error in the runner ends it without the verdict",
     "    except Exception:\n        traceback.print_exc()\n        stopped = \"stopped by the error above\"\n",
     ""),
    ("the output of runs cut short is removed with nothing failed",
     "    if failed or stopped or opts.keep_all or opts.out is not None:\n",
     "    if failed or opts.keep_all or opts.out is not None:\n"),
    ("the exit status is 0 whatever failed",
     "    return 1 if failed or stopped else 0\n",
     "    return 0\n"),
]

TARGETS = {
    "chat": ("static/chat.js", "tests/hidden_window.test.js",
             CHAT_MUTATIONS, "node"),
    "bgoutput": ("tool_manager.py", "tests/test_bg_task_output.py",
                 BGOUTPUT_MUTATIONS, "pytest"),
    "bgoutput-bridge": ("sdk_bridge.py", "tests/test_bg_task_output.py",
                        BGOUTPUT_BRIDGE_MUTATIONS, "pytest"),
    "loopwatch": ("loop_watchdog.py", "tests/test_loop_watchdog.py",
                  LOOPWATCH_MUTATIONS, "pytest"),
    "bigmsg": ("ws_channel.py",
               "tests/test_loop_watchdog.py tests/test_broadcast_encoding.py",
               BIGMSG_MUTATIONS, "pytest"),
    "encode-channel": ("ws_channel.py", "tests/test_broadcast_encoding.py",
                       ENCODE_CHANNEL_MUTATIONS, "pytest"),
    "encode-runtime": ("session_runtime.py", "tests/test_broadcast_encoding.py",
                       ENCODE_RUNTIME_MUTATIONS, "pytest"),
    "encode-server": ("server.py", "tests/test_broadcast_encoding.py",
                      ENCODE_SERVER_MUTATIONS, "pytest"),
    "movelimit-module": ("limit_resume.py", "tests/test_move_account_limit.py",
                         MOVELIMIT_MODULE_MUTATIONS, "pytest"),
    "movelimit-session": ("session.py",
                          "tests/test_move_account_limit.py "
                          "tests/test_move_stops_original.py",
                          MOVELIMIT_SESSION_MUTATIONS, "pytest"),
    "movelimit-bridge": ("sdk_bridge.py", "tests/test_move_account_limit.py",
                         MOVELIMIT_BRIDGE_MUTATIONS, "pytest"),
    "movelimit-server": ("server.py",
                         "tests/test_move_account_limit.py "
                         "tests/test_move_stops_original.py",
                         MOVELIMIT_SERVER_MUTATIONS, "pytest"),
    "movelimit-state": ("state.py", "tests/test_move_account_limit.py",
                        MOVELIMIT_STATE_MUTATIONS, "pytest"),
    "movelimit-tui": ("copy_session_tui.py", "tests/test_move_account_limit.py",
                      MOVELIMIT_TUI_MUTATIONS, "pytest"),
    "watchdog-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                     WATCHDOG_APP_MUTATIONS, "node"),
    "watchdog-status": ("static/status.js", "tests/reconnect_on_show.test.js",
                        WATCHDOG_STATUS_MUTATIONS, "node"),
    "watchdog-state": ("state.py", "tests/test_prompt_ack.py",
                       WATCHDOG_STATE_MUTATIONS, "pytest"),
    "watchdog-server": ("server.py", "tests/test_shutdown_status.py",
                        WATCHDOG_SERVER_MUTATIONS, "pytest"),
    "movecmd": ("static/commands.js", "tests/reconnect_on_show.test.js",
                MOVECMD_MUTATIONS, "node"),
    "panelstoggle": ("static/status.js", "tests/reconnect_on_show.test.js",
                     PANELSTOGGLE_MUTATIONS, "node"),
    "clock-state": ("state.py", "tests/test_clock_format.py",
                    CLOCK_STATE_MUTATIONS, "pytest"),
    "clock-util": ("static/util.js", "tests/test_clock_format.py",
                   CLOCK_UTIL_MUTATIONS, "pytest"),
    "ratelimit-state": ("state.py", "tests/test_resume_after_limit.py",
                        RATELIMIT_STATE_MUTATIONS, "pytest"),
    "ratelimit-status": ("static/status.js", "tests/reconnect_on_show.test.js",
                         RATELIMIT_STATUS_MUTATIONS, "node"),
    "statusloop": ("static/status.js", "tests/reconnect_on_show.test.js",
                   STATUSLOOP_MUTATIONS, "node"),
    "chat-modal": ("static/chat.js", "tests/reconnect_on_show.test.js",
                   CHATMODAL_MUTATIONS, "node"),
    "app": ("static/app.js", "tests/reconnect_on_show.test.js",
            APP_MUTATIONS, "node"),
    "reconnect": ("sdk_bridge.py", "tests/test_reconnect_bg_tasks.py",
                  RECONNECT_MUTATIONS, "pytest"),
    "trim": ("session.py", "tests/test_trim_session.py",
             TRIM_MUTATIONS, "pytest"),
    "launchelsewhere": ("server.py", "tests/test_launch_elsewhere.py",
                        LAUNCHELSEWHERE_MUTATIONS, "pytest"),
    "queue": ("session.py", "tests/test_queue_persistence.py",
              QUEUE_MUTATIONS, "pytest"),
    "queue-server": ("server.py", "tests/test_queue_persistence.py",
                     SERVER_QUEUE_MUTATIONS, "pytest"),
    "resumeturn": ("sdk_bridge.py", "tests/test_resume_interrupted_turn.py",
                   RESUMETURN_MUTATIONS, "pytest"),
    "resumenotice": ("sdk_bridge.py", "tests/test_resumed_turn_notice.py",
                     RESUMENOTICE_MUTATIONS, "pytest"),
    "lostbg": ("sdk_bridge.py", "tests/test_lost_bg_tasks.py",
               LOSTBG_MUTATIONS, "pytest"),
    "ghostqueue": ("sdk_bridge.py", "tests/test_prompt_during_ghost_turn.py",
                   GHOSTQUEUE_MUTATIONS, "pytest"),
    "bgstall": ("bg_stall.py", "tests/test_bg_stall.py",
                BGSTALL_MUTATIONS, "pytest"),
    "bgstall-probe": ("sdk_bridge.py", "tests/test_bg_stall.py",
                      BGSTALLPROBE_MUTATIONS, "pytest"),
    "bgstall-tools": ("tool_manager.py", "tests/test_bg_stall.py",
                      BGSTALLTOOLS_MUTATIONS, "pytest"),
    "btw": ("sdk_bridge.py", "tests/test_queue_drain.py",
            BTW_MUTATIONS, "pytest"),
    "btwfork": ("btw.py", "tests/test_btw_fork.py",
                BTWFORK_MUTATIONS, "pytest"),
    "btwui": ("static/chat.js", "tests/btw_exchange.test.js",
              BTWUI_MUTATIONS, "node"),
    "forkskip": ("proc_guard.py", "tests/test_proc_guard.py",
                 FORKSKIP_MUTATIONS, "pytest"),
    "wakeupidle": ("server.py", "tests/test_idle_teardown.py",
                   WAKEUPIDLE_MUTATIONS, "pytest"),
    "wakestore": ("wakeup_store.py", "tests/test_wakeup_store.py",
                  WAKESTORE_MUTATIONS, "pytest"),
    "loopdrop": ("sdk_bridge.py", "tests/test_loop_control.py",
                 LOOPDROP_MUTATIONS, "pytest"),
    "modellive": ("server.py", "tests/test_model_list.py",
                  MODELLIVE_MUTATIONS, "pytest"),
    "modelfresh": ("config.py", "tests/test_model_list.py",
                   MODELFRESH_MUTATIONS, "pytest"),
    "clipath": ("sdk_bridge.py", "tests/test_cli_path.py",
                CLIPATH_MUTATIONS, "pytest"),
    "clipath-cfg": ("config.py", "tests/test_cli_path.py",
                    CLIPATHCFG_MUTATIONS, "pytest"),
    "resumefail": ("sdk_bridge.py", "tests/test_resume_unknown_session.py",
                   RESUMEFAIL_MUTATIONS, "pytest"),
    "resumelist": ("session.py", "tests/test_resume_unknown_session.py",
                   RESUMELIST_MUTATIONS, "pytest"),
    "sessionname": ("sdk_bridge.py", "tests/test_session_name.py",
                    SESSIONNAME_MUTATIONS, "pytest"),
    "sessionname-cmd": ("commands.py", "tests/test_session_name.py",
                        SESSIONNAME_CMD_MUTATIONS, "pytest"),
    "sessionname-server": ("server.py",
                           "tests/test_session_name.py tests/test_cli_path.py",
                           SESSIONNAME_SERVER_MUTATIONS, "pytest"),
    "sessionname-disk": ("session.py", "tests/test_session_name.py",
                         SESSIONNAME_DISK_MUTATIONS, "pytest"),
    "movestop": ("server.py", "tests/test_move_stops_original.py",
                 MOVESTOP_MUTATIONS, "pytest"),
    "movestop-wakeup": ("record_store.py", "tests/test_move_stops_original.py",
                        MOVESTOP_WAKEUP_MUTATIONS, "pytest"),
    "recstore": ("record_store.py",
                 "tests/test_wakeup_store.py tests/test_resume_after_limit.py",
                 RECSTORE_MUTATIONS, "pytest"),
    "sessionname-state": ("state.py", "tests/test_session_name.py",
                          SESSIONNAME_STATE_MUTATIONS, "pytest"),
    "limitresume": ("sdk_bridge.py", "tests/test_resume_after_limit.py",
                    LIMITRESUME_BRIDGE_MUTATIONS, "pytest"),
    "limitresume-server": ("server.py", "tests/test_resume_after_limit.py",
                           LIMITRESUME_SERVER_MUTATIONS, "pytest"),
    "limitresume-commands": ("commands.py", "tests/test_resume_after_limit.py",
                             LIMITRESUME_COMMANDS_MUTATIONS, "pytest"),
    "limitresume-module": ("limit_resume.py", "tests/test_resume_after_limit.py",
                           LIMITRESUME_MODULE_MUTATIONS, "pytest"),
    "carried": ("sdk_bridge.py",
                "tests/test_carried_notifications.py tests/test_cut_off_turn.py",
                CARRIED_MUTATIONS, "pytest"),
    "carried-history": ("session.py", "tests/test_carried_notifications.py",
                        CARRIED_HISTORY_MUTATIONS, "pytest"),
    "resumeanywhere": ("server.py", "tests/test_launch_resume.py",
                       RESUMEANYWHERE_MUTATIONS, "pytest"),
    "asleep-server": ("server.py", "tests/test_asleep_tab.py",
                      ASLEEP_SERVER_MUTATIONS, "pytest"),
    "asleep-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                   ASLEEP_APP_MUTATIONS, "node"),
    "resume-runtime": ("session_runtime.py", "tests/test_resume_stream.py",
                       RESUME_RUNTIME_MUTATIONS, "pytest"),
    "resume-server": ("server.py", "tests/test_resume_stream.py",
                      RESUME_SERVER_MUTATIONS, "pytest"),
    "resume-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                   RESUME_APP_MUTATIONS, "node"),
    "resume-status": ("static/status.js", "tests/reconnect_on_show.test.js",
                      RESUME_STATUS_MUTATIONS, "node"),
    "cliqueue-bridge": ("sdk_bridge.py", "tests/test_cli_queue_race.py",
                        CLIQUEUE_BRIDGE_MUTATIONS, "pytest"),
    "cliqueue-history": ("session.py", "tests/test_cli_queue_race.py",
                         CLIQUEUE_HISTORY_MUTATIONS, "pytest"),
    "cliqueue-chat": ("static/chat.js", "tests/peer_message.test.js",
                      CLIQUEUE_CHAT_MUTATIONS, "node"),
    "favicon": ("static/favicon.js", "tests/favicon.test.js",
                FAVICON_MUTATIONS, "node"),
    "favicon-util": ("static/util.js", "tests/favicon.test.js",
                     FAVICON_UTIL_MUTATIONS, "node"),
    "favicon-status": ("static/status.js", "tests/reconnect_on_show.test.js",
                       FAVICON_STATUS_MUTATIONS, "node"),
    "favicon-lobby": ("static/lobby.js", "tests/reconnect_on_show.test.js",
                      FAVICON_LOBBY_MUTATIONS, "node"),
    "statecolour": ("static/util.js", "tests/reconnect_on_show.test.js",
                    STATE_COLOUR_TEXT_MUTATIONS, "node"),
    "history": ("static/commands.js", "tests/reconnect_on_show.test.js",
                HISTORY_MUTATIONS, "node"),
    "history-status": ("static/status.js", "tests/reconnect_on_show.test.js",
                       HISTORY_STATUS_MUTATIONS, "node"),
    "history-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                    HISTORY_APP_MUTATIONS, "node"),
    "lobbypath": ("static/lobby.js", "tests/lobby_running_card.test.js",
                  LOBBYPATH_MUTATIONS, "node"),
    "lobbydot": ("static/lobby.js", "tests/lobby_running_card.test.js",
                 LOBBYDOT_MUTATIONS, "node"),
    "lobbydot-util": ("static/util.js", "tests/lobby_running_card.test.js",
                      STATE_COLOUR_VAR_MUTATIONS, "node"),
    "lobbydot-runtime": ("session_runtime.py", "tests/test_lobby_state.py",
                         LOBBYDOT_RUNTIME_MUTATIONS, "pytest"),
    "lobbydot-server": ("server.py", "tests/test_lobby_state.py",
                        LOBBYDOT_SERVER_MUTATIONS, "pytest"),
    "leaveguard": ("static/leave_guard.js", "tests/leave_guard.test.js",
                   LEAVEGUARD_MUTATIONS, "node"),
    "leaveguard-util": ("static/util.js", "tests/leave_guard.test.js",
                        LEAVEGUARD_UTIL_MUTATIONS, "node"),
    "leaveguard-status": ("static/status.js", "tests/reconnect_on_show.test.js",
                          LEAVEGUARD_PAGE_STATUS_MUTATIONS, "node"),
    "leaveguard-lobby": ("static/lobby.js", "tests/reconnect_on_show.test.js",
                         LEAVEGUARD_PAGE_LOBBY_MUTATIONS, "node"),
    "leaveguard-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                       LEAVEGUARD_PAGE_APP_MUTATIONS, "node"),
    "leaveguard-server": ("server.py", "tests/test_confirm_close.py",
                          LEAVEGUARD_SERVER_MUTATIONS, "pytest"),
    "leaveguard-state": ("state.py", "tests/test_confirm_close.py",
                         LEAVEGUARD_STATE_MUTATIONS, "pytest"),
    "loopkeep-bridge": ("sdk_bridge.py", "tests/test_loops_survive_restart.py",
                        LOOPKEEP_BRIDGE_MUTATIONS, "pytest"),
    "loopkeep-server": ("server.py", "tests/test_loops_survive_restart.py",
                        LOOPKEEP_SERVER_MUTATIONS, "pytest"),
    "loopkeep-restore": ("server.py", "tests/test_wakeup_store.py",
                         LOOPKEEP_RESTORE_MUTATIONS, "pytest"),
    "scrollburst": ("static/chat.js", "tests/hidden_window.test.js",
                    SCROLLBURST_MUTATIONS, "node"),
    "scrollburst-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                        SCROLLBURST_APP_MUTATIONS, "node"),
    "statustimer": ("static/status.js", "tests/reconnect_on_show.test.js",
                    STATUSTIMER_MUTATIONS, "node"),
    "busysince": ("state.py", "tests/test_status_busy_since.py",
                  BUSYSINCE_MUTATIONS, "pytest"),
    "statusagent-js": ("static/status.js", "tests/reconnect_on_show.test.js",
                       STATUSAGENT_JS_MUTATIONS, "node"),
    "statusagent": ("sdk_bridge.py", "tests/test_status_agent_name.py",
                    STATUSAGENT_MUTATIONS, "pytest"),
    "statusagent-state": ("state.py", "tests/test_status_agent_name.py",
                          STATUSAGENT_STATE_MUTATIONS, "pytest"),
    "statusagent-server": ("server.py", "tests/test_status_agent_name.py",
                           STATUSAGENT_SERVER_MUTATIONS, "pytest"),
    "resumetitle": ("session.py", "tests/test_resume_by_title.py",
                    RESUMETITLE_MUTATIONS, "pytest"),
    "resumetitle-server": ("server.py", "tests/test_resume_by_title.py",
                           RESUMETITLE_SERVER_MUTATIONS, "pytest"),
    "resumetitle-bridge": ("sdk_bridge.py", "tests/test_resume_by_title.py",
                           RESUMETITLE_BRIDGE_MUTATIONS, "pytest"),
    "agentname": ("sdk_bridge.py", "tests/test_agent_name_per_session.py",
                  AGENTNAME_MUTATIONS, "pytest"),
    "agentname-server": ("server.py", "tests/test_agent_name_per_session.py",
                         AGENTNAME_SERVER_MUTATIONS, "pytest"),
    "launchlog-server": ("server.py", "tests/test_launch_logging.py",
                         LAUNCHLOG_SERVER_MUTATIONS, "pytest"),
    "agentname-cfg": ("config.py", "tests/test_agent_name_per_session.py",
                      AGENTNAME_CFG_MUTATIONS, "pytest"),
    "agentname-state": ("state.py", "tests/test_agent_name_per_session.py",
                        AGENTNAME_STATE_MUTATIONS, "pytest"),
    "agentname-cmd": ("commands.py", "tests/test_agent_name_per_session.py",
                      AGENTNAME_CMD_MUTATIONS, "pytest"),
    "wakerevive": ("server.py", "tests/test_wakeup_store.py",
                   WAKEREVIVE_MUTATIONS, "pytest"),
    "bgstall-wire": ("state.py", "tests/test_bg_stall.py",
                     BGSTALLWIRE_MUTATIONS, "pytest"),
    "bgagent": ("sdk_bridge.py", "tests/test_background_agent_stream.py",
                BGAGENT_MUTATIONS, "pytest"),
    "bgagent-state": ("state.py", "tests/test_background_agent_stream.py",
                      BGAGENT_STATE_MUTATIONS, "pytest"),
    "bgpanel": ("static/panels.js", "tests/bg_panel.test.js",
                BGPANEL_MUTATIONS, "node"),
    "bgchat": ("static/chat.js", "tests/bg_complete.test.js",
               BGCHAT_MUTATIONS, "node"),
    "bgtexts": ("tool_manager.py",
                "tests/test_bg_agent_texts.py tests/test_text_store.py "
                "tests/test_bg_agent_rows_kept.py",
                BGTEXTS_MUTATIONS, "pytest"),
    "bgtexts-bridge": ("sdk_bridge.py", "tests/test_bg_agent_texts.py",
                       BGTEXTS_BRIDGE_MUTATIONS, "pytest"),
    "bgtexts-state": ("state.py", "tests/test_bg_agent_texts.py",
                      BGTEXTS_STATE_MUTATIONS, "pytest"),
    "bgtexts-config": ("config.py", "tests/test_bg_agent_texts.py",
                       BGTEXTS_CONFIG_MUTATIONS, "pytest"),
    "bgtexts-cmd": ("commands.py", "tests/test_bg_agent_texts.py",
                    BGTEXTS_CMD_MUTATIONS, "pytest"),
    "bgtexts-server": ("server.py", "tests/test_bg_agent_texts.py",
                       BGTEXTS_SERVER_MUTATIONS, "pytest"),
    "bgtexts-panel": ("static/panels.js", "tests/bg_panel.test.js",
                      BGTEXTS_PANEL_MUTATIONS, "node"),
    "bgtexts-page": ("static/app.js", "tests/bg_agent_texts.test.js",
                     BGTEXTS_PAGE_MUTATIONS, "node"),
    "bgtexts-statusjs": ("static/status.js", "tests/bg_agent_texts.test.js",
                         BGTEXTS_STATUSJS_MUTATIONS, "node"),
    "bgended": ("tool_manager.py", "tests/test_bg_task_fields.py",
                BGENDED_MUTATIONS, "pytest"),
    "reports": ("session.py", "tests/test_agent_reports.py",
                REPORTS_MUTATIONS, "pytest"),
    "reports-bridge": ("sdk_bridge.py", "tests/test_agent_reports.py",
                       REPORTS_BRIDGE_MUTATIONS, "pytest"),
    "reports-server": ("server.py", "tests/test_agent_reports.py",
                       REPORTS_SERVER_MUTATIONS, "pytest"),
    "reports-cmd": ("commands.py", "tests/test_agent_reports.py",
                    REPORTS_CMD_MUTATIONS, "pytest"),
    "reports-config": ("config.py", "tests/test_agent_reports.py",
                       REPORTS_CONFIG_MUTATIONS, "pytest"),
    "reports-chat": ("static/chat.js", "tests/agent_report.test.js",
                     REPORTS_CHAT_MUTATIONS, "node"),
    "lostbg-session": ("session.py", "tests/test_lost_bg_tasks.py",
                       LOSTBG_SESSION_MUTATIONS, "pytest"),
    "backfill": ("static/chat.js", "tests/history_backfill.test.js",
                 BACKFILL_MUTATIONS, "node"),
    "histread": ("session.py", "tests/test_history_read.py",
                 HISTREAD_MUTATIONS, "pytest"),
    "stale": ("server.py", "tests/test_stale_sources.py",
              STALE_MUTATIONS, "pytest"),
    "status-ticker": ("server.py", "tests/test_status_ticker.py",
                      STATUS_TICKER_MUTATIONS, "pytest"),
    "staletab": ("static/lobby.js", "tests/lobby_running_card.test.js",
                 STALETAB_MUTATIONS, "node"),
    "newtab": ("static/lobby.js",
               "tests/lobby_running_card.test.js tests/reconnect_on_show.test.js",
               NEWTAB_MUTATIONS, "node"),
    "lobbycard": ("static/lobby.js", "tests/lobby_running_card.test.js",
                  LOBBYCARD_MUTATIONS, "node"),
    "moveui": ("static/move.js", "tests/move_overlay.test.js",
                 MOVEUI_MUTATIONS, "node"),
    "movecopy": ("copy_session.py", "tests/test_move_directory.py",
                   MOVECOPY_MUTATIONS, "pytest"),
    "moveserver": ("server.py", "tests/test_move_directory.py",
                     MOVESERVER_MUTATIONS, "pytest"),
    "loop": ("sdk_bridge.py", "tests/test_loop_control.py",
             LOOP_MUTATIONS, "pytest"),
    "loop-server": ("server.py", "tests/test_loop_control.py",
                    LOOP_SERVER_MUTATIONS, "pytest"),
    "queuepanel": ("sdk_bridge.py", "tests/test_agent_comms_checklist.py",
                   QUEUEPANEL_MUTATIONS, "pytest"),
    "idle": ("server.py", "tests/test_idle_teardown.py",
             IDLE_MUTATIONS, "pytest"),
    "halt-server": ("server.py", "tests/test_halt_surfacing.py",
                    HALTSERVER_MUTATIONS, "pytest"),
    "halt-bridge": ("sdk_bridge.py", "tests/test_halt_surfacing.py",
                    HALTBRIDGE_MUTATIONS, "pytest"),
    "preflight": ("server.py", "tests/test_dependency_preflight.py",
                  PREFLIGHT_MUTATIONS, "pytest"),
    "mcpconfig": ("sdk_bridge.py", "tests/test_agent_comms_surfacing.py",
                  MCPCONFIG_MUTATIONS, "pytest"),
    "halt-lobby": ("static/lobby.js", "tests/lobby_halts.test.js",
                   HALTLOBBY_MUTATIONS, "node"),
    "todoseed": ("session.py", "tests/test_todo_seeding.py",
                 TODOSEED_MUTATIONS, "pytest"),
    "tabecho": ("server.py", "tests/test_multi_tab_echo.py",
                TABECHO_MUTATIONS, "pytest"),
    "tabecho-rt": ("session_runtime.py", "tests/test_multi_tab_echo.py",
                   TABECHO_RT_MUTATIONS, "pytest"),
    "foreign": ("server.py", "tests/test_foreign_running_sessions.py",
                FOREIGN_MUTATIONS, "pytest"),
    "usage-py": ("plan_usage.py", "tests/test_usage.py",
                 USAGE_PY_MUTATIONS, "pytest"),
    "usage-server": ("server.py", "tests/test_usage_hub.py",
                     USAGE_SERVER_MUTATIONS, "pytest"),
    "usage-cmd": ("commands.py", "tests/test_usage.py",
                  USAGE_CMD_MUTATIONS, "pytest"),
    "usage-config": ("config.py", "tests/test_usage.py",
                     USAGE_CONFIG_MUTATIONS, "pytest"),
    "usage-js": ("static/usage.js", "tests/usage.test.js",
                 USAGE_JS_MUTATIONS, "node"),
    "usage-page": ("static/usage.js", "tests/reconnect_on_show.test.js",
                   USAGE_PAGE_MUTATIONS, "node"),
    "usage-chat": ("static/chat.js", "tests/reconnect_on_show.test.js",
                   USAGE_CHAT_MUTATIONS, "node"),
    "usage-index": ("static/index.html", "tests/reconnect_on_show.test.js",
                    USAGE_INDEX_MUTATIONS, "node"),
    "initprompt-bridge": ("sdk_bridge.py", "tests/test_initial_prompt.py",
                          INITPROMPT_BRIDGE_MUTATIONS, "pytest"),
    "initprompt-server": ("server.py", "tests/test_initial_prompt.py",
                          INITPROMPT_SERVER_MUTATIONS, "pytest"),
    "launchresume-server": ("server.py", "tests/test_launch_resume.py",
                            LAUNCHRESUME_SERVER_MUTATIONS, "pytest"),
    "launchresume-config": ("config.py", "tests/test_launch_resume.py",
                            LAUNCHRESUME_CONFIG_MUTATIONS, "pytest"),
    "launchresume-session": ("session.py", "tests/test_launch_resume.py",
                             LAUNCHRESUME_SESSION_MUTATIONS, "pytest"),
    "bye-server": ("server.py", "tests/test_asleep_tab.py",
                   BYE_SERVER_MUTATIONS, "pytest"),
    "bye-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                BYE_APP_MUTATIONS, "node"),
    "shutstatus-server": ("server.py", "tests/test_shutdown_status.py",
                          SHUTSTATUS_SERVER_MUTATIONS, "pytest"),
    "shutstatus-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                       SHUTSTATUS_APP_MUTATIONS, "node"),
    "onesocket-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                      ONESOCKET_APP_MUTATIONS, "node"),
    "resumepicker-server": ("server.py", "tests/test_resume_picker.py",
                            RESUMEPICKER_SERVER_MUTATIONS, "pytest"),
    "lobbyrestart": ("static/lobby.js", "tests/lobby_restart.test.js",
                     LOBBYRESTART_MUTATIONS, "node"),
    "connband-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                     CONNBAND_APP_MUTATIONS, "node"),
    "connband-lobby": ("static/lobby.js", "tests/reconnect_on_show.test.js",
                       CONNBAND_LOBBY_MUTATIONS, "node"),
    "mutate-tool": ("tools/mutate.py", "tests/test_mutate_tool.py",
                    MUTATE_TOOL_MUTATIONS, "pytest"),
    "starve": ("tools/starve.py", "tests/test_stress_tool.py",
               STARVE_MUTATIONS, "pytest"),
    "stress": ("tools/stress.py", "tests/test_stress_tool.py",
               STRESS_MUTATIONS, "pytest"),
    "offloop": ("commands.py", "tests/test_off_loop_commands.py",
                OFFLOOP_CMD_MUTATIONS, "pytest"),
    "offloop-server": ("server.py", "tests/test_off_loop_commands.py",
                       OFFLOOP_SERVER_MUTATIONS, "pytest"),
    "offloop-session": ("session.py", "tests/test_off_loop_commands.py",
                        OFFLOOP_SESSION_MUTATIONS, "pytest"),
    "offloop-bridge": ("sdk_bridge.py", "tests/test_off_loop_commands.py",
                       OFFLOOP_BRIDGE_MUTATIONS, "pytest"),
    "holders": ("proc_guard.py", "tests/test_proc_guard.py",
                HOLDERS_MUTATIONS, "pytest"),
    "sessionjob": ("proc_guard.py", "tests/test_session_job.py",
                   SESSIONJOB_MUTATIONS, "pytest"),
    "sessionjob-bridge": ("sdk_bridge.py", "tests/test_session_job.py",
                          SESSIONJOB_BRIDGE_MUTATIONS, "pytest"),
    "cutoff-session": ("session.py", "tests/test_cut_off_turn.py",
                       CUTOFF_SESSION_MUTATIONS, "pytest"),
    "cutoff-bridge": ("sdk_bridge.py", "tests/test_cut_off_turn.py",
                      CUTOFF_BRIDGE_MUTATIONS, "pytest"),
    "cutoff-server": ("server.py",
                      "tests/test_cut_off_turn.py tests/test_resume_interrupted_turn.py",
                      CUTOFF_SERVER_MUTATIONS, "pytest"),
    "cutoff-config": ("config.py", "tests/test_resume_interrupted_turn.py",
                      CUTOFF_CONFIG_MUTATIONS, "pytest"),
    "cutoff-chat": ("static/chat.js", "tests/history_backfill.test.js",
                    CUTOFF_CHAT_MUTATIONS, "node"),
    "deadcli-recovery": ("sdk_bridge.py", "tests/test_dead_cli_recovery.py",
                         DEADCLI_RECOVERY_MUTATIONS, "pytest"),
    "deadcli-limit": ("config.py", "tests/test_dead_cli_recovery.py",
                      DEADCLI_LIMIT_MUTATIONS, "pytest"),
    "deadcli-btw": ("btw.py", "tests/test_dead_cli_recovery.py",
                    DEADCLI_BTW_MUTATIONS, "pytest"),
    "extauth": ("server.py",
                "tests/test_external_access_policy.py tests/test_external_auth.py",
                EXTAUTH_MUTATIONS, "pytest"),
    "catchup-chat": ("static/chat.js", "tests/history_backfill.test.js",
                     CATCHUP_CHAT_MUTATIONS, "node"),
    "collapse-view": ("static/chat.js", "tests/collapse_view.test.js",
                      COLLAPSE_VIEW_MUTATIONS, "node"),
    "catchup-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                    CATCHUP_APP_MUTATIONS, "node"),
    "activity-collapse": ("static/chat.js", "tests/activity_collapse.test.js",
                          ACTIVITY_COLLAPSE_MUTATIONS, "node"),
    "ask-bridge": ("sdk_bridge.py", "tests/test_ask_user_question.py",
                   ASK_BRIDGE_MUTATIONS, "pytest"),
    "ask-tools": ("tool_manager.py", "tests/test_ask_user_question.py",
                  ASK_TOOLS_MUTATIONS, "pytest"),
    "ask-history": ("session.py", "tests/test_ask_user_question.py",
                    ASK_HISTORY_MUTATIONS, "pytest"),
    "apikey-state": ("state.py", "tests/test_api_key_billing.py",
                     APIKEY_STATE_MUTATIONS, "pytest"),
    "apikey-bridge": ("sdk_bridge.py", "tests/test_api_key_billing.py",
                      APIKEY_BRIDGE_MUTATIONS, "pytest"),
    "apikey-auth": ("auth.py", "tests/test_api_key_billing.py",
                    APIKEY_AUTH_MUTATIONS, "pytest"),
    "apikey-cmd": ("commands.py", "tests/test_api_key_billing.py",
                   APIKEY_CMD_MUTATIONS, "pytest"),
    "apikey-server": ("server.py", "tests/test_api_key_hub.py",
                      APIKEY_SERVER_MUTATIONS, "pytest"),
    "apikey-usagejs": ("static/usage.js", "tests/usage.test.js",
                       APIKEY_USAGEJS_MUTATIONS, "node"),
    "apikey-statusjs": ("static/status.js", "tests/reconnect_on_show.test.js",
                        APIKEY_STATUSJS_MUTATIONS, "node"),
    "apikey-history": ("static/commands.js", "tests/reconnect_on_show.test.js",
                       APIKEY_HISTORY_MUTATIONS, "node"),
    "apikey-resolver": ("state.py", "tests/test_api_key_billing.py",
                        APIKEY_RESOLVER_MUTATIONS, "pytest"),
    "apikey-resolver-server": ("server.py", "tests/test_api_key_hub.py",
                               APIKEY_RESOLVER_SERVER_MUTATIONS, "pytest"),
    "sessionkey-server": ("server.py", "tests/test_session_api_key.py",
                          SESSIONKEY_SERVER_MUTATIONS, "pytest"),
    "sessionkey-move": ("server.py", "tests/test_move_stops_original.py",
                        SESSIONKEY_MOVE_MUTATIONS, "pytest"),
    "sessionkey-bridge": ("sdk_bridge.py", "tests/test_session_api_key.py",
                          SESSIONKEY_BRIDGE_MUTATIONS, "pytest"),
    "sessionkey-btw": ("btw.py", "tests/test_session_api_key.py",
                       SESSIONKEY_BTW_MUTATIONS, "pytest"),
    "sessionkey-config": ("config.py", "tests/test_session_api_key.py",
                          SESSIONKEY_CONFIG_MUTATIONS, "pytest"),
    "sessionkey-state": ("state.py", "tests/test_session_api_key.py",
                         SESSIONKEY_STATE_MUTATIONS, "pytest"),
    "sessionkey-cmd": ("commands.py", "tests/test_session_api_key.py",
                       SESSIONKEY_CMD_MUTATIONS, "pytest"),
    "compaction-server": ("server.py", "tests/test_compact_at_per_session.py",
                          COMPACTION_SERVER_MUTATIONS, "pytest"),
    "compaction-config": ("config.py", "tests/test_cli_compaction.py",
                          COMPACTION_CONFIG_MUTATIONS, "pytest"),
    "compaction-bridge": ("sdk_bridge.py", "tests/test_cli_compaction.py",
                          COMPACTION_BRIDGE_MUTATIONS, "pytest"),
    "compaction-hub": ("server.py", "tests/test_cli_compaction.py",
                       COMPACTION_HUB_MUTATIONS, "pytest"),
    "compaction-cmd": ("commands.py", "tests/test_cli_compaction.py",
                       COMPACTION_CMD_MUTATIONS, "pytest"),
    "md-lists": ("static/chat.js", "tests/markdown_lists.test.js",
                 MD_LISTS_MUTATIONS, "node"),
    "md-links": ("static/chat.js", "tests/markdown_links.test.js",
                 MD_LINKS_MUTATIONS, "node"),
    "md-code": ("static/chat.js", "tests/markdown_code.test.js",
                MD_CODE_MUTATIONS, "node"),
    "md-text": ("static/chat.js", "tests/markdown_text.test.js",
                MD_TEXT_MUTATIONS, "node"),
    "pagepolicy": ("server.py", "tests/test_chat_page_policy.py",
                   PAGEPOLICY_MUTATIONS, "pytest"),
    "cwd-config": ("config.py", "tests/test_cwd_arg.py",
                   CWD_CONFIG_MUTATIONS, "pytest"),
    "cwd-server": ("server.py", "tests/test_cwd_arg.py",
                   CWD_SERVER_MUTATIONS, "pytest"),
    "cliturn": ("sdk_bridge.py", "tests/test_cli_turns.py",
                CLITURN_MUTATIONS, "pytest"),
    "connectretry": ("sdk_bridge.py", "tests/test_cwd_namespace.py",
                     CONNECTRETRY_MUTATIONS, "pytest"),
    "movewhole-copy": ("copy_session.py", "tests/test_move_delete_original.py",
                       MOVEWHOLE_COPY_MUTATIONS, "pytest"),
    "movewhole-trash": ("session.py", "tests/test_move_delete_original.py",
                        MOVEWHOLE_TRASH_MUTATIONS, "pytest"),
    "movewhole-server": ("server.py", "tests/test_move_delete_original.py",
                         MOVEWHOLE_SERVER_MUTATIONS, "pytest"),
    "movewhole-bridge": ("sdk_bridge.py", "tests/test_move_delete_original.py",
                         MOVEWHOLE_BRIDGE_MUTATIONS, "pytest"),
    "movewhole-lobby": ("static/lobby.js", "tests/lobby_moved.test.js",
                        MOVEWHOLE_LOBBY_MUTATIONS, "node"),
    "movewhole-ui": ("static/move.js", "tests/move_overlay.test.js",
                     MOVEWHOLE_UI_MUTATIONS, "node"),
    "account-server": ("server.py", "tests/test_session_account.py",
                       ACCOUNT_SERVER_MUTATIONS, "pytest"),
    "account-move": ("server.py", "tests/test_move_stops_original.py",
                     ACCOUNT_MOVE_MUTATIONS, "pytest"),
    "account-session": ("session.py", "tests/test_session_account.py",
                        ACCOUNT_SESSION_MUTATIONS, "pytest"),
    "account-bridge": ("sdk_bridge.py", "tests/test_session_account.py",
                       ACCOUNT_BRIDGE_MUTATIONS, "pytest"),
    "account-trim": ("sdk_bridge.py", "tests/test_reconnect_bg_tasks.py",
                     ACCOUNT_TRIM_MUTATIONS, "pytest"),
    "cost-session": ("session.py", "tests/test_session_cost.py",
                     COST_SESSION_MUTATIONS, "pytest"),
    "cost-state": ("state.py", "tests/test_session_cost.py",
                   COST_STATE_MUTATIONS, "pytest"),
    "cost-bridge": ("sdk_bridge.py", "tests/test_session_cost.py",
                    COST_BRIDGE_MUTATIONS, "pytest"),
    "effort-config": ("config.py", "tests/test_effort_levels.py",
                      EFFORT_CONFIG_MUTATIONS, "pytest"),
    "effort-cmd": ("commands.py", "tests/test_effort_levels.py",
                   EFFORT_CMD_MUTATIONS, "pytest"),
    "effort-bridge": ("sdk_bridge.py", "tests/test_effort_levels.py",
                      EFFORT_BRIDGE_MUTATIONS, "pytest"),
    "effort-server": ("server.py", "tests/test_effort_levels.py",
                      EFFORT_SERVER_MUTATIONS, "pytest"),
    "acctenv-module": ("account.py", "tests/test_account.py",
                       ACCTENV_MODULE_MUTATIONS, "pytest"),
    "acctenv-state": ("state.py", "tests/test_account.py",
                      ACCTENV_STATE_MUTATIONS, "pytest"),
    "acctenv-bridge": ("sdk_bridge.py", "tests/test_account.py",
                       ACCTENV_BRIDGE_MUTATIONS, "pytest"),
    "acctenv-btw": ("btw.py", "tests/test_account.py",
                    ACCTENV_BTW_MUTATIONS, "pytest"),
    "acctenv-auth": ("auth.py", "tests/test_account.py",
                     ACCTENV_AUTH_MUTATIONS, "pytest"),
    "acctenv-server": ("server.py", "tests/test_account.py",
                       ACCTENV_SERVER_MUTATIONS, "pytest"),
    "mcp-signin": ("server.py", "tests/test_mcp_signin.py",
                   MCP_SIGNIN_MUTATIONS, "pytest"),
    "settings-state": ("state.py",
                       "tests/test_session_settings.py tests/test_move_stops_original.py "
                       "tests/test_resume_after_limit.py",
                       SETTINGS_STATE_MUTATIONS, "pytest"),
    "settings-server": ("server.py",
                        "tests/test_move_stops_original.py tests/test_session_settings.py",
                        SETTINGS_SERVER_MUTATIONS, "pytest"),
    "modelrefused": ("sdk_bridge.py", "tests/test_model_refused.py",
                     MODELREFUSED_MUTATIONS, "pytest"),
    "bgkept": ("tool_manager.py",
               "tests/test_bg_agent_rows_kept.py tests/test_bg_agent_texts.py",
               BGKEPT_MUTATIONS, "pytest"),
    "bgkept-state": ("state.py",
                     "tests/test_bg_agent_rows_kept.py tests/test_text_store.py",
                     BGKEPT_STATE_MUTATIONS, "pytest"),
    "bgkept-server": ("server.py", "tests/test_bg_agent_rows_kept.py",
                      BGKEPT_SERVER_MUTATIONS, "pytest"),
    "bgkept-bridge": ("sdk_bridge.py", "tests/test_bg_agent_rows_kept.py",
                      BGKEPT_BRIDGE_MUTATIONS, "pytest"),
    "bgkept-panel": ("static/panels.js", "tests/bg_panel.test.js",
                     BGKEPT_PANEL_MUTATIONS, "node"),
    "bgkept-page": ("static/app.js", "tests/bg_agent_texts.test.js",
                    BGKEPT_PAGE_MUTATIONS, "node"),
    "panelgrace": ("tool_manager.py", "tests/test_panel_grace.py",
                   PANELGRACE_MUTATIONS, "pytest"),
    "bgdismiss-tools": ("tool_manager.py", "tests/test_bg_dismiss_finished.py",
                        BGDISMISS_TOOLS_MUTATIONS, "pytest"),
    "bgdismiss-bridge": ("sdk_bridge.py", "tests/test_bg_dismiss_finished.py",
                         BGDISMISS_BRIDGE_MUTATIONS, "pytest"),
    "bgdismiss-server": ("server.py", "tests/test_bg_dismiss_finished.py",
                         BGDISMISS_SERVER_MUTATIONS, "pytest"),
    "bgdismiss-page": ("static/app.js", "tests/bg_agent_texts.test.js",
                       BGDISMISS_PAGE_MUTATIONS, "node"),
    "bgdismiss-panel": ("static/panels.js", "tests/bg_panel.test.js",
                        BGDISMISS_PANEL_MUTATIONS, "node"),
    "ownsettings-state": ("state.py",
                          "tests/test_settings_per_session.py tests/test_session_settings.py",
                          OWNSETTINGS_STATE_MUTATIONS, "pytest"),
    "ownsettings-session": ("session.py", "tests/test_settings_per_session.py",
                            OWNSETTINGS_SESSION_MUTATIONS, "pytest"),
    "ownsettings-server": ("server.py", "tests/test_settings_per_session.py",
                           OWNSETTINGS_SERVER_MUTATIONS, "pytest"),
    "ownsettings-bridge": ("sdk_bridge.py", "tests/test_settings_per_session.py",
                           OWNSETTINGS_BRIDGE_MUTATIONS, "pytest"),
    "ownsettings-cmd": ("commands.py", "tests/test_settings_per_session.py",
                        OWNSETTINGS_CMD_MUTATIONS, "pytest"),
    "ownsettings-config": ("config.py", "tests/test_settings_per_session.py",
                           OWNSETTINGS_CONFIG_MUTATIONS, "pytest"),
    "dismissconfirm-panel": ("static/panels.js", "tests/bg_panel.test.js",
                             DISMISSCONFIRM_PANEL_MUTATIONS, "node"),
    "taskseq-tools": ("tool_manager.py", "tests/test_task_seq.py",
                      TASKSEQ_TOOLS_MUTATIONS, "pytest"),
    "taskseq-bridge": ("sdk_bridge.py", "tests/test_task_seq.py",
                       TASKSEQ_BRIDGE_MUTATIONS, "pytest"),
    "seen-panel": ("static/panels.js", "tests/bg_panel.test.js",
                  SEEN_PANEL_MUTATIONS, "node"),
    "pager": ("static/util.js", "tests/bg_panel.test.js",
             PAGER_MUTATIONS, "node"),
    "textstore": ("text_store.py", "tests/test_text_store.py",
                 TEXTSTORE_MUTATIONS, "pytest"),
    "textstore-server": ("server.py", "tests/test_text_store.py",
                        TEXTSTORE_SERVER_MUTATIONS, "pytest"),
    "keptresults-tools": ("tool_manager.py", "tests/test_bg_stall.py",
                          KEPTRESULTS_TOOLS_MUTATIONS, "pytest"),
    "keptresults-bridge": ("sdk_bridge.py", "tests/test_bg_stall.py",
                           KEPTRESULTS_BRIDGE_MUTATIONS, "pytest"),
    "lazyresults-tools": ("tool_manager.py", "tests/test_kept_results.py",
                          LAZYRESULTS_TOOLS_MUTATIONS, "pytest"),
    "lazyresults-bridge": ("sdk_bridge.py", "tests/test_bg_task_output.py",
                           LAZYRESULTS_BRIDGE_MUTATIONS, "pytest"),
    "lazyresults-store": ("text_store.py", "tests/test_kept_results.py",
                          LAZYRESULTS_STORE_MUTATIONS, "pytest"),
    "lazyresults-history": ("session.py", "tests/test_kept_results.py",
                            LAZYRESULTS_HISTORY_MUTATIONS, "pytest"),
    "lazyresults-server": ("server.py", "tests/test_kept_results.py",
                           LAZYRESULTS_SERVER_MUTATIONS, "pytest"),
    "lazyresults-reader": ("static/util.js", "tests/kept_results.test.js",
                           LAZYRESULTS_READER_MUTATIONS, "node"),
    "lazyresults-chat": ("static/chat.js",
                         "tests/kept_results.test.js tests/tool_detail.test.js",
                         LAZYRESULTS_CHAT_MUTATIONS, "node"),
    "scrollback-chat": ("static/chat.js",
                        "tests/kept_results.test.js tests/tool_detail.test.js "
                        "tests/result_images.test.js",
                        SCROLLBACK_CHAT_MUTATIONS, "node"),
    "keptinputs-tools": ("tool_manager.py", "tests/test_kept_inputs.py",
                         KEPTINPUTS_TOOLS_MUTATIONS, "pytest"),
    "keptinputs-history": ("session.py", "tests/test_kept_inputs.py",
                           KEPTINPUTS_HISTORY_MUTATIONS, "pytest"),
    "keptinputs-server": ("server.py", "tests/test_kept_inputs.py",
                          KEPTINPUTS_SERVER_MUTATIONS, "pytest"),
    "keptinputs-bridge": ("sdk_bridge.py", "tests/test_kept_inputs.py",
                          KEPTINPUTS_BRIDGE_MUTATIONS, "pytest"),
    "lazydetail-chat": ("static/chat.js", "tests/tool_detail.test.js",
                        LAZYDETAIL_CHAT_MUTATIONS, "node"),
    "images-module": ("result_images.py", "tests/test_result_images.py",
                      IMAGES_MODULE_MUTATIONS, "pytest"),
    "images-tools": ("tool_manager.py", "tests/test_result_images.py",
                     IMAGES_TOOLS_MUTATIONS, "pytest"),
    "images-bridge": ("sdk_bridge.py", "tests/test_result_images.py",
                      IMAGES_BRIDGE_MUTATIONS, "pytest"),
    "images-store": ("text_store.py", "tests/test_result_images.py",
                     IMAGES_STORE_MUTATIONS, "pytest"),
    "images-history": ("session.py", "tests/test_result_images.py",
                       IMAGES_HISTORY_MUTATIONS, "pytest"),
    "images-server": ("server.py", "tests/test_result_images.py",
                      IMAGES_SERVER_MUTATIONS, "pytest"),
    "images-chat": ("static/chat.js", "tests/result_images.test.js",
                    IMAGES_CHAT_MUTATIONS, "node"),
    "launchflags": ("server.py", "tests/test_launch_flags.py",
                    LAUNCHFLAGS_MUTATIONS, "pytest"),
    "launchsecret": ("server.py", "tests/test_launch_errors.py",
                     LAUNCHSECRET_MUTATIONS, "pytest"),
    "launchrecord": ("server.py", "tests/test_launch_errors.py",
                     LAUNCHRECORD_MUTATIONS, "pytest"),
    "nowindow": ("server.py", "tests/test_launch_errors.py",
                 NOWINDOW_MUTATIONS, "pytest"),
    "extpass-config": ("config.py", "tests/test_external_password.py",
                       EXTPASS_CONFIG_MUTATIONS, "pytest"),
    "extpass-server": ("server.py", "tests/test_external_password.py",
                       EXTPASS_SERVER_MUTATIONS, "pytest"),
    "extpass-commands": ("commands.py", "tests/test_external_password.py",
                         EXTPASS_COMMANDS_MUTATIONS, "pytest"),
    "tailscale-server": ("server.py", "tests/test_trust_tailscale.py",
                         TAILSCALE_SERVER_MUTATIONS, "pytest"),
    "tailscale-config": ("config.py", "tests/test_trust_tailscale.py",
                         TAILSCALE_CONFIG_MUTATIONS, "pytest"),
    "tailscale-commands": ("commands.py", "tests/test_trust_tailscale.py",
                           TAILSCALE_COMMANDS_MUTATIONS, "pytest"),
    "signin-server": ("server.py", "tests/test_signin_cookie.py",
                      SIGNIN_SERVER_MUTATIONS, "pytest"),
    "signin-commands": ("commands.py", "tests/test_signin_cookie.py",
                        SIGNIN_COMMANDS_MUTATIONS, "pytest"),
    "proxy-server": ("server.py", "tests/test_proxy_trust.py",
                     PROXY_SERVER_MUTATIONS, "pytest"),
    "proxy-config": ("config.py", "tests/test_proxy_trust.py",
                     PROXY_CONFIG_MUTATIONS, "pytest"),
    "proxy-commands": ("commands.py", "tests/test_proxy_trust.py",
                       PROXY_COMMANDS_MUTATIONS, "pytest"),
    "proxy-session": ("session.py", "tests/test_proxy_trust.py",
                      PROXY_SESSION_MUTATIONS, "pytest"),
    "crosssite-server": ("server.py", "tests/test_cross_site.py",
                         CROSSSITE_SERVER_MUTATIONS, "pytest"),
    "hostnames-server": ("server.py", "tests/test_host_names.py",
                         HOSTNAMES_SERVER_MUTATIONS, "pytest"),
    "hostnames-config": ("config.py", "tests/test_host_names.py",
                         HOSTNAMES_CONFIG_MUTATIONS, "pytest"),
    "hostnames-app": ("static/app.js", "tests/test_external_auth.py",
                      HOSTNAMES_APP_MUTATIONS, "pytest"),
    "linkactions-server": ("server.py", "tests/test_link_actions.py",
                           LINKACTIONS_SERVER_MUTATIONS, "pytest"),
    "linkactions-app": ("static/app.js", "tests/reconnect_on_show.test.js",
                        LINKACTIONS_APP_MUTATIONS, "node"),
    "linkactions-lobby": ("static/lobby.js", "tests/reconnect_on_show.test.js",
                          LINKACTIONS_LOBBY_MUTATIONS, "node"),
    "switchpage": ("static/switch.js", "tests/switch_page.test.js",
                   SWITCHPAGE_MUTATIONS, "node"),
    "detach-identity": ("server.py", "tests/test_detach_identity.py",
                        DETACH_IDENTITY_MUTATIONS, "pytest"),
    "splash": ("server.py", "tests/test_splash.py", SPLASH_MUTATIONS, "pytest"),
    "restart-handover": ("server.py", "tests/test_restart_handover.py",
                         RESTART_HANDOVER_MUTATIONS, "pytest"),
    "restart-handover-config": ("config.py", "tests/test_restart_handover.py",
                                RESTART_HANDOVER_CONFIG_MUTATIONS, "pytest"),
    "restart-handover-bridge": ("sdk_bridge.py", "tests/test_restart_handover.py",
                                RESTART_HANDOVER_BRIDGE_MUTATIONS, "pytest"),
    "restart-lobby": ("static/lobby.js", "tests/lobby_restart.test.js",
                      RESTART_LOBBY_MUTATIONS, "node"),
    "restart-notice": ("server.py", "tests/test_restart_notice.py",
                       RESTART_NOTICE_MUTATIONS, "pytest"),
    "restart-notice-lobby": ("static/lobby.js", "tests/lobby_restart_notice.test.js",
                             RESTART_NOTICE_LOBBY_MUTATIONS, "node"),
    "restart-hint": ("server.py", "tests/test_restart_hint.py",
                     RESTART_HINT_MUTATIONS, "pytest"),
    "restart-hint-channel": ("ws_channel.py", "tests/test_restart_hint.py",
                             RESTART_HINT_CHANNEL_MUTATIONS, "pytest"),
    "restart-hint-status": ("static/status.js", "tests/session_restart_hint.test.js",
                            RESTART_HINT_STATUS_MUTATIONS, "node"),
    "restart-hint-app": ("static/app.js", "tests/session_restart_hint.test.js",
                         RESTART_HINT_APP_MUTATIONS, "node"),
    "chat-resize": ("static/chat.js", "tests/hidden_window.test.js",
                    CHAT_RESIZE_MUTATIONS, "node"),
    "busy-port": ("server.py", "tests/test_busy_port.py", BUSY_PORT_MUTATIONS, "pytest"),
    "busy-port-config": ("config.py", "tests/test_busy_port.py",
                         BUSY_PORT_CONFIG_MUTATIONS, "pytest"),
    "file-replace": ("file_replace.py", "tests/test_file_replace.py",
                     FILE_REPLACE_MUTATIONS, "pytest"),
    "file-replace-session": ("session.py", "tests/test_file_replace.py",
                             FILE_REPLACE_SESSION_MUTATIONS, "pytest"),
    "file-replace-store": ("record_store.py", "tests/test_file_replace.py",
                           FILE_REPLACE_STORE_MUTATIONS, "pytest"),
    "file-replace-wakeup": ("file_replace.py", "tests/test_wakeup_store.py",
                            FILE_REPLACE_WAKEUP_MUTATIONS, "pytest"),
    "settle-files": ("server.py", "tests/test_loops_survive_restart.py",
                     SETTLE_FILES_MUTATIONS, "pytest"),
    "file-replace-copy": ("copy_session.py", "tests/test_file_replace.py",
                          FILE_REPLACE_COPY_MUTATIONS, "pytest"),
    "file-replace-picker": ("copy_session_tui.py", "tests/test_file_replace.py",
                            FILE_REPLACE_PICKER_MUTATIONS, "pytest"),
    "file-replace-repair": ("tools/repair_session_jsonl.py",
                            "tests/test_repair_session_jsonl.py",
                            FILE_REPLACE_REPAIR_MUTATIONS, "pytest"),
    "pins": ("session.py", "tests/test_session_titles.py", PINS_MUTATIONS, "pytest"),
    "indexes": ("session.py", "tests/test_session_titles.py tests/test_session_integrity.py",
                INDEXES_MUTATIONS, "pytest"),
    "panelrows-tools": ("tool_manager.py", "tests/test_panel_rows.py",
                        PANELROWS_TOOLS_MUTATIONS, "pytest"),
    "panelrows-state": ("state.py", "tests/test_panel_rows.py",
                        PANELROWS_STATE_MUTATIONS, "pytest"),
    "panelrows-panels": ("static/panels.js", "tests/tool_panel.test.js",
                         PANELROWS_PANELS_MUTATIONS, "node"),
    "readwhole-util": ("static/util.js", "tests/tool_detail.test.js",
                       READWHOLE_UTIL_MUTATIONS, "node"),
    "bgrows-state": ("state.py", "tests/test_panel_rows.py",
                     BGROWS_STATE_MUTATIONS, "pytest"),
    "bgrows-panel": ("static/panels.js", "tests/tool_panel.test.js",
                     BGROWS_PANEL_MUTATIONS, "node"),
    "panelreads-server": ("server.py", "tests/test_panel_rows.py",
                          PANELREADS_SERVER_MUTATIONS, "pytest"),
}


# --- Running: always in a copy of the project ---------------------------------

#: Every scratch copy is named this, then the pid of the run that owns it.  A
#: run killed outright cannot delete its own copy; the next run deletes any
#: whose owner has gone.
SCRATCH_PREFIX = "orchestrator2-mutate-"

#: What a walk leaves out when git cannot say what the project is.
_NOT_PROJECT_DIRS = {".git", "node_modules", "__pycache__", ".pytest_cache",
                     ".claude"}


def _project_files(root: Path) -> list[Path]:
    """The files a copy of *root* needs, relative to it.

    What git tracks, plus the untracked files it would add: a new test not yet
    committed is part of the project.  Ignored files stay behind -- a log that
    runs to hundreds of megabytes, caches, and a stray ``nul`` that Windows
    reads as its null device.  A tracked file deleted from the working tree is
    not copied either: the copy is the project as it stands.
    """
    try:
        listed = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others",
             "--exclude-standard"],
            capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return _walked_files(root)
    names = {name for name in listed.decode("utf-8").split("\0") if name}
    return sorted(Path(n) for n in names if (root / n).is_file())


def _walked_files(root: Path) -> list[Path]:
    """``_project_files`` without git: everything but the usual junk."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _NOT_PROJECT_DIRS]
        for name in filenames:
            if name.endswith((".log", ".pyc")) or name.lower() == "nul":
                continue
            found.append(Path(dirpath, name).relative_to(root))
    return sorted(found)


def _scratch_parent() -> Path:
    """Where copies go: ORCH2_MUTATE_SCRATCH, or else the system temp directory.

    The temp directory rather than beside the project: it is usually on the
    faster drive, and backups skip it.  The suites do not depend on which
    drive they run from.
    """
    return Path(os.environ.get("ORCH2_MUTATE_SCRATCH") or tempfile.gettempdir())


def _owner_pid(name: str) -> int | None:
    """The pid in a scratch copy's name, or None if *name* is not one."""
    if not name.startswith(SCRATCH_PREFIX):
        return None
    pid, sep, _rest = name[len(SCRATCH_PREFIX):].partition("-")
    return int(pid) if pid.isdigit() and sep else None


def _delete_abandoned(parent: Path) -> None:
    """Delete copies whose run has gone: one killed outright runs no
    ``finally``.  A copy whose owner is still running is another sweep's."""
    try:
        import psutil
    except ImportError:   # in requirements.txt; without it, delete them by hand
        return
    for path in parent.glob(SCRATCH_PREFIX + "*"):
        pid = _owner_pid(path.name)
        if pid is not None and path.is_dir() and not psutil.pid_exists(pid):
            _rmtree(path)


def make_scratch(root: Path) -> Path:
    """Copy *root* to a new scratch directory and return the copy.

    It holds the project's files (``_project_files``) and node_modules, which
    the jsdom tests load.  No __pycache__ comes along; see ``run``.
    """
    parent = _scratch_parent()
    if parent.resolve().is_relative_to(root.resolve()):
        # git would list the copies as untracked project files, and the next
        # copy would contain the last one.
        raise SystemExit(f"ORCH2_MUTATE_SCRATCH ({parent}) must be outside "
                         f"the project ({root})")
    parent.mkdir(parents=True, exist_ok=True)
    _delete_abandoned(parent)
    scratch = Path(tempfile.mkdtemp(prefix=f"{SCRATCH_PREFIX}{os.getpid()}-",
                                    dir=parent))
    try:
        for rel in _project_files(root):
            (scratch / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / rel, scratch / rel)
        if (root / "node_modules").is_dir():
            shutil.copytree(root / "node_modules", scratch / "node_modules",
                            ignore_dangling_symlinks=True)
    except BaseException:
        _rmtree(scratch)
        raise
    return scratch


def _rmtree(path: Path) -> bool:
    """Delete *path*, and say so if it cannot be done.

    Retries for a few seconds: on Windows a process that has just exited, or a
    virus scanner reading a file it has just seen written, can hold a handle a
    moment longer.  A read-only file is made writable and tried again.  Never
    raises: only the copy is at stake, and the next run tries again.
    """
    def writable(func, failed, _exc):
        os.chmod(failed, stat.S_IWRITE)
        func(failed)

    for _attempt in range(20):
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=writable)
            else:
                shutil.rmtree(path, onerror=writable)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            time.sleep(0.25)
    print(f"could not delete the scratch copy {path}; the next run will")
    return False


def _cmds(runner: str, test_rel: str, root: Path) -> list[list[str]]:
    """The command(s) that run *test_rel*.  All must pass for the suite to pass.

    ``node`` takes one script at a time, so several files become several
    commands; pytest takes them all at once.  A target needs more than one file
    whenever the behaviour under test is split across harnesses -- e.g. the
    lobby's markup is checked in jsdom against the module alone, while what a
    *click* on it does needs the whole app loaded in the real page.
    """
    if runner == "node":
        node = shutil.which("node") or "node"
        return [[node, str(root / t)] for t in test_rel.split()]
    # -p no:cacheprovider: a mutated run must not leave a .pytest_cache
    # describing a source tree that no longer exists by the time it is read.
    return [[sys.executable, "-m", "pytest"]
            + [str(root / t) for t in test_rel.split()]
            + ["-q", "-x", "-p", "no:cacheprovider"]]


def run(runner: str, test_rel: str, root: Path, timeout: float = 300.0, *,
        show_failure: bool = False) -> bool:
    """True only if the suite *passed*.  A mutant that makes it hang has not
    survived -- it just failed slowly, so a timeout is a False, not a stall.

    A mutant that does not compile or parse fails here, counted as a catch
    though it proves nothing, so ``sweep`` refuses those first
    (``_fails_everywhere``, ``_js_parse_error``).  Some still arrive: those
    of a target whose own source does not compile or parse, and any the
    check could not run on (no pyflakes, node unable to say), each said so
    in the output.

    Python runs with PYTHONDONTWRITEBYTECODE.  The copy has no __pycache__ and
    none is written, so each run compiles the source as it stands.  Python
    trusts a cached .pyc whose recorded source mtime (whole seconds) and size
    match, so a mutant the same size as the version before it, written within
    the same second, would otherwise run the old bytecode.

    A node suite passes only if it also says every test passed
    (``_all_passed``), as ``tests/test_frontend_js.py`` requires.

    *show_failure* prints the end of a failing run's output: a baseline that
    fails is something someone has to go and read.

    And with ORCH2_NO_DIALOG: a mutant can send a launch down a path that
    shows a dialog -- a "launch failed" message box on the desktop of
    whoever is at the machine -- which nothing would close
    (tests/conftest.py guards the suite too).
    """
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", ORCH2_NO_DIALOG="1")
    for cmd in _cmds(runner, test_rel, root):
        try:
            p = subprocess.run(cmd, cwd=str(root), capture_output=True,
                               timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            if show_failure:
                print(f"timed out after {timeout:.0f}s: {' '.join(cmd)}")
            return False
        if p.returncode != 0 or (runner == "node" and not _all_passed(_decoded(p.stdout))):
            if show_failure:
                tail = _decoded(p.stdout) + _decoded(p.stderr)
                print("\n".join(tail.splitlines()[-30:]))
            return False
    return True


def _all_passed(output: str) -> bool:
    """Whether a node suite's standard *output* ends in its "<n>/<n> passed"
    summary, every test passed -- the rule tests/test_frontend_js.py holds a
    suite to.  A suite one of whose tests awaits what never settles stops
    before its summary, yet exits 0 (node exits once nothing is left to wait
    on), whatever it printed failed before; and a test may print such a line
    of its own: the summary is the runner's last line."""
    lines = output.strip().splitlines()
    m = re.fullmatch(r"(\d+)/(\d+) passed", lines[-1].strip()) if lines else None
    return bool(m) and int(m.group(1)) == int(m.group(2)) > 0


def _decoded(output: bytes) -> str:
    """What a suite wrote to a pipe, as text.  node writes UTF-8; Python
    writes a pipe in the locale's encoding (cp1252 here) unless told
    otherwise, and cp1252's non-ASCII bytes are almost never valid UTF-8."""
    try:
        return output.decode("utf-8")
    except UnicodeDecodeError:
        return output.decode(locale.getpreferredencoding(False), "replace")


def _utf8_stdio() -> None:
    """Write this run's output as UTF-8, whatever stdout is.

    A pipe or a file on Windows defaults to cp1252, which has no "✕" or "✓":
    a mutation named with one would raise UnicodeEncodeError halfway through
    a sweep and lose its summary.  UTF-8 encodes every name; a console
    shows it, and the Bash tool and the logs read it.  Only when run as a
    program: a caller's own streams are not this tool's to change.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="backslashreplace")


def _undefined_names(text: str, filename: str) -> set[str] | None:
    """The names Python source *text* uses but never defines, per pyflakes,
    or None when that was not checked: pyflakes is not installed, or failed.

    Raises SyntaxError when *text* does not compile.  Compiled, not only
    parsed: a ``break`` outside a loop, a ``return`` outside a function and
    the like parse, and fail only in the compiler.
    """
    tree = ast.parse(text, filename)
    compile(tree, filename, "exec")
    try:
        from pyflakes import checker, messages
    except ImportError:
        return None
    try:
        found = checker.Checker(tree, filename=filename).messages
    except Exception as exc:              # its bug, not the mutant's
        print(f"    pyflakes failed on {filename} ({exc!r}); not checked")
        return None
    return {m.message_args[0] for m in found
            if isinstance(m, messages.UndefinedName)}


def _fails_everywhere(mutant: str, filename: str,
                      undefined: set[str] | None) -> str | None:
    """Why a Python mutant would fail every test that loads it, or None.

    A mutant that does not parse, or that names something nothing defines,
    fails wherever it runs rather than where it misbehaves, so its being
    caught says nothing about the behaviour its name claims to break.
    *undefined* is what the original already leaves undefined (None: not
    checked, without pyflakes).
    """
    try:
        now = _undefined_names(mutant, filename)
    except SyntaxError as exc:
        return f"mutant does not compile: {exc.msg}, line {exc.lineno}"
    new = sorted((now or set()) - (undefined or set()))
    return f"mutant names undefined {', '.join(new)}" if new else None


#: Parses the file named by its argument the way a page parses a <script>: a
#: classic script, not the CommonJS module ``node --check`` assumes, where a
#: top-level ``return`` passes and the page then rejects it.  A SyntaxError
#: exits ``_JS_SYNTAX_EXIT`` with its message on stdout; any other failure is
#: node's, not the file's.
_JS_SYNTAX_EXIT = 65
_JS_PARSE = (
    "const f = process.argv[1];"
    "try { new (require('vm').Script)(require('fs').readFileSync(f, 'utf8'),"
    " {filename: f}); }"
    "catch (e) { if (e instanceof SyntaxError) {"
    " process.stdout.write(String(e.message));"
    f" process.exit({_JS_SYNTAX_EXIT}); }} throw e; }}"
)


class _Unchecked(Exception):
    """node could not say whether a file parses; the message says why."""


@functools.lru_cache(maxsize=1)
def _node() -> str | None:
    """The node executable, or None if it is not installed."""
    return shutil.which("node")


def _js_parse_error(path: Path) -> str | None:
    """The SyntaxError a page would hit loading *path* as a script, or None
    if it parses.  Raises ``_Unchecked`` when node cannot say: it is not
    installed, does not finish, or fails for a reason of its own."""
    node = _node()
    if node is None:
        raise _Unchecked("node is not installed")
    try:
        p = subprocess.run([node, "-e", _JS_PARSE, str(path)],
                           capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _Unchecked(f"node did not run: {exc}") from exc
    if p.returncode == 0:
        return None
    if p.returncode == _JS_SYNTAX_EXIT:
        return "SyntaxError: " + p.stdout.decode("utf-8", "replace").strip()
    raise _Unchecked(f"node exited {p.returncode}")


def sweep(label: str, src_rel: str, test_rel: str, mutations,
          runner: str = "node", *, root: Path,
          only: list[int] | None = None) -> list[str]:
    """Try each mutation of *src_rel* in the copy at *root*.

    Each mutant is written whole from the original, so none carries over into
    the next, and the file is put back byte for byte at the end: later targets
    test the same files in the same copy.  Line endings are kept as they were,
    so a mutant differs from the original only where the mutation says.

    *only*: the mutants to try, by their 1-based index in *mutations*, which
    is also the number printed beside each; None tries them all.

    Returns the survivors, or None when the suite fails on the original, so
    that no mutant was tried.
    """
    if only is not None:
        assert only and all(1 <= i <= len(mutations) for i in only), (label, only)
    src = root / src_rel
    raw = src.read_bytes()
    crlf = b"\r\n" in raw
    # Anchors are written with \n, so match against the text the same way.
    original = raw.decode("utf-8").replace("\r\n", "\n")

    chosen = "" if only is None else f", mutants {_spans(only)} of {len(mutations)}"
    print(f"\n=== {label}: {src_rel} x {test_rel}{chosen} ===")
    if not run(runner, test_rel, root, show_failure=True):
        print("BASELINE FAILS -- fix that first")
        return None
    py = src_rel.endswith(".py")
    undefined = None
    if py:
        try:
            undefined = _undefined_names(original, src_rel)
        except SyntaxError as exc:
            # Its tests passed without compiling it, so nothing can tell a
            # mutant that does not compile from one that does.
            print(f"{src_rel} does not compile ({exc.msg}, line {exc.lineno}), "
                  "so its mutants are run unchecked")
            py = False
    js = src_rel.endswith(".js")
    if js:
        try:
            bad = _js_parse_error(src)
        except _Unchecked as exc:
            print(f"{src_rel}'s mutants are run unchecked: {exc}")
            js = False
        else:
            if bad:
                print(f"{src_rel} does not parse as JavaScript ({bad}), "
                      "so its mutants are run unchecked")
                js = False

    survivors = []
    wanted = None if only is None else set(only)
    try:
        for i, (name, old, new) in enumerate(mutations, 1):
            if wanted is not None and i not in wanted:
                continue
            n = original.count(old)
            if n != 1:
                print(f"{i:2}. SKIP (anchor appears {n}x) {name}")
                survivors.append(f"{label}: {name}  [anchor not unique]")
                continue
            mutant = original.replace(old, new)
            src.write_bytes((mutant.replace("\n", "\r\n") if crlf
                             else mutant).encode("utf-8"))
            why = None
            if py:
                why = _fails_everywhere(mutant, src_rel, undefined)
            elif js:
                try:
                    bad = _js_parse_error(src)
                except _Unchecked as exc:
                    print(f"    run unchecked: {exc}")
                    bad = None
                why = f"mutant does not parse: {bad}" if bad else None
            if why:
                print(f"{i:2}. SKIP ({why}) {name}")
                survivors.append(f"{label}: {name}  [{why}]")
                continue
            passed = run(runner, test_rel, root)
            print(f"{i:2}. {'SURVIVED' if passed else 'caught  '} {name}")
            if passed:
                survivors.append(f"{label}: {name}")
    finally:
        src.write_bytes(raw)

    tried = len(mutations) if only is None else len(only)
    print(f"{tried - len(survivors)}/{tried} caught{chosen}")
    return survivors


def _left_mutated(root: Path) -> list[Path]:
    """Sources the old in-place sweep may have left mutated.  It kept each
    original beside its source as <source>.mutbak while a mutant was in place,
    and deleted it once the original was back."""
    return [p for p in _project_files(root) if p.name.endswith(".mutbak")]


# --- Choosing which mutants to sweep --------------------------------------------

#: Where this file lies in the project: ``--changed-since`` reads the mutants
#: it held at a revision from there (``_targets_at``).
TOOL_REL = "tools/mutate.py"

#: A hunk header of ``git diff -U0``: where its lines start in the file as it
#: stands, and how many there are (1 when not said; 0 for a deletion, which
#: then lies after that line).
_HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)

#: The name of a suite here: pytest's test_*.py, or a node suite's *.test.js.
#: Any other file under tests/ is a helper or fixture the suites may share:
#: hubkit.py, conftest.py, md_harness.js.
_SUITE = re.compile(r"test_.*\.py|.*\.test\.js")


class SelectionError(Exception):
    """The command line names a target, index or name that is not there, or
    chooses no mutant at all; the message says which."""


def _indices(label: str, spec: str, count: int) -> list[int]:
    """The mutants *spec* names among the *count* of target *label*: 1-based
    indices, sorted, each once.  *spec* is what follows the colon of
    ``label:spec`` -- 43-74, or 40-80,86-91,94."""
    chosen = set()
    for part in spec.split(","):
        m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", part)
        if not m:
            raise SelectionError(
                f"{label}:{spec}: {part.strip()!r} is not an index or a range "
                "of them (as in 43-74,86)")
        first, last = int(m.group(1)), int(m.group(2) or m.group(1))
        if first > last:
            raise SelectionError(f"{label}:{spec}: {part.strip()} runs backwards")
        if first < 1 or last > count:
            raise SelectionError(
                f"{label}:{spec}: {part.strip()} is not there: {label} has "
                f"{count} mutants, 1-{count}")
        chosen.update(range(first, last + 1))
    return sorted(chosen)


def _spans(indices: list[int]) -> str:
    """Sorted *indices* written as the command line takes them: 1-3,5."""
    runs: list[list[int]] = []
    for i in indices:
        if runs and runs[-1][1] == i - 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def select(asked: list[str], names: list[str], changed_since: str | None,
           root: Path) -> tuple[dict[str, list[int] | None], list[str]]:
    """Which mutants of which targets to sweep, and the notes to print with
    the choice.

    *asked*: the targets on the command line, each a label alone or
    ``label:spec`` (``_indices``); none means every target, and a target
    named twice gets both choices.  *names*: keep only the mutants whose name
    contains one of these, in any case.  *changed_since*: keep only those
    changed since that revision of the project at *root*
    (``_changed_since``).

    Returns {label: the 1-based indices of the mutants to sweep, sorted}, in
    the order asked, a target that ends with none left out; None for a
    target swept whole that nothing narrowed.  Raises SelectionError for an
    unknown target, an index out of range, a name no mutant has, or a choice
    of no mutant at all.
    """
    chosen: dict[str, list[int] | None] = {}
    unknown = []
    for arg in asked or list(TARGETS):
        label, colon, spec = arg.partition(":")
        if label not in TARGETS:
            unknown.append(label)
            continue
        these = _indices(label, spec, len(TARGETS[label][2])) if colon else None
        if label in chosen:
            before = chosen[label]
            these = (None if before is None or these is None
                     else sorted(set(before) | set(these)))
        chosen[label] = these
    if unknown:
        raise SelectionError(f"unknown target(s): {', '.join(unknown)}\n"
                             f"available: {', '.join(TARGETS)}")
    if not names and changed_since is None:
        return chosen, []

    narrowed = {label: list(range(1, len(TARGETS[label][2]) + 1))
                if these is None else these for label, these in chosen.items()}
    where = "of the targets asked for" if asked else "of any target"
    if names:
        folded = [n.casefold() for n in names]
        matched: set[str] = set()
        for label, these in narrowed.items():
            mutations = TARGETS[label][2]
            kept = []
            for i in these:
                hits = {f for f in folded if f in mutations[i - 1][0].casefold()}
                if hits:
                    kept.append(i)
                    matched |= hits
            narrowed[label] = kept
        missing = [n for n, f in zip(names, folded) if f not in matched]
        if missing:
            raise SelectionError(
                f"no mutant {where} has a name containing "
                + " or ".join(repr(n) for n in missing))
        # A target the names left nothing of is not looked at for changes,
        # nor its suites named.
        narrowed = {label: these for label, these in narrowed.items() if these}
    notes: list[str] = []
    if changed_since is not None:
        narrowed, notes = _changed_since(changed_since, narrowed, root)
        if not any(narrowed.values()):
            named = (f" whose name contains {' or '.join(map(repr, names))}"
                     if names else "")
            raise SelectionError("\n".join(
                [f"no mutant {where}{named} changed since {changed_since}: "
                 "nothing to sweep"] + notes))
    return {label: these for label, these in narrowed.items() if these}, notes


def _git(root: Path, *args: str, unsaid: str = "") -> bytes:
    """What ``git args`` writes, run in *root*.  Raises SelectionError when
    it fails, with what git said: ``--changed-since`` cannot be answered
    without it.  *unsaid*: what to say instead when git fails without a
    word, as ``rev-parse --quiet`` does for a revision it does not know."""
    try:
        p = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    except OSError as exc:
        raise SelectionError(f"--changed-since needs git, which did not run: {exc}") \
            from exc
    if p.returncode != 0:
        said = _decoded(p.stderr).strip()
        raise SelectionError(unsaid if unsaid and not said else
                             f"--changed-since: git {' '.join(args)} failed: {said}")
    return p.stdout


def _changed_since(rev: str, narrowed: dict[str, list[int]],
                   root: Path) -> tuple[dict[str, list[int]], list[str]]:
    """*narrowed* ({label: indices}), keeping only the mutants changed since
    revision *rev* of the project at *root*, and the notes to print.

    Changed means: added to this file's tables since, or changed there (its
    name, anchor or mutant -- or its target's source or suites named anew);
    anchored on a line of its source that differs from *rev*'s; or anchored
    on text that no longer appears exactly once, where it lies cannot be
    said, and a change may be what lost it.  The working tree counts,
    committed or not; a file git did not have at *rev* is changed throughout.

    Not chosen: a mutant beside a changed line, nor any for a changed suite
    or test helper, though either change can let mutants survive.  The notes
    name each suite of the targets in *narrowed* that changed since, and
    each test helper that did (``_SUITE``).

    Paths are from *root*, which may lie below its repository's top:
    ``ls-tree`` names them from where it runs, and ``diff --relative`` and
    ``show <rev>:./`` are told to.
    """
    commit = _git(root, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}",
                  unsaid=f"--changed-since {rev}: git knows no such revision "
                         f"in {root}").decode("ascii").strip()
    had = set(_git(root, "ls-tree", "-r", "-z", "--name-only", commit)
              .decode("utf-8").split("\0"))
    differ = set(_git(root, "diff", "-z", "--name-only", "--relative", commit)
                 .decode("utf-8").split("\0"))

    def changed(rel: str) -> bool:
        return rel not in had or rel in differ

    then = _targets_at(commit, root) if TOOL_REL in had else {}
    lines: dict[str, tuple[str, list[tuple[int, int]]]] = {}
    kept: dict[str, list[int]] = {}
    suites: dict[str, list[str]] = {}
    for label, these in narrowed.items():
        src_rel, test_rel, mutations, _runner = TARGETS[label]
        old = then.get(label)
        if old is None or (old[0], old[1]) != (src_rel, test_rel):
            fresh = set(these)
        else:
            before = {tuple(m) for m in old[2]}
            fresh = {i for i in these if tuple(mutations[i - 1]) not in before}
        if changed(src_rel):
            if src_rel not in lines:
                lines[src_rel] = _changed_lines(root, commit, src_rel, src_rel in had)
            text, spans = lines[src_rel]
            for i in these:
                anchor = mutations[i - 1][1]
                if text.count(anchor) != 1:
                    fresh.add(i)
                    continue
                start = text.index(anchor)
                first = text.count("\n", 0, start) + 1
                last = text.count("\n", 0, start + len(anchor) - 1) + 1
                if any(a <= last and b >= first for a, b in spans):
                    fresh.add(i)
        kept[label] = sorted(fresh)
        for t in test_rel.split():
            if changed(t):
                suites.setdefault(t, []).append(label)
    notes = []
    if suites:
        notes += [f"Suites changed since {rev}, which can let any of their "
                  "targets' mutants survive, not only those chosen: sweep "
                  "these targets whole to know"] + [
            f"  {t}: {', '.join(labels)}" for t, labels in suites.items()]
    helpers = sorted(rel for rel in differ if rel.startswith("tests/")
                     and not _SUITE.fullmatch(rel.rpartition("/")[2]))
    if helpers:
        notes += [f"Test helpers changed since {rev}, which can let any mutant "
                  "of a suite that uses them survive: sweep those suites' "
                  "targets whole to know"] + [f"  {h}" for h in helpers]
    return kept, notes


def _changed_lines(root: Path, commit: str, rel: str,
                   tracked: bool) -> tuple[str, list[tuple[int, int]]]:
    """File *rel* of *root* as it stands, as ``sweep`` matches anchors in it,
    and the spans of its lines that differ from *commit*'s, each (first,
    last), 1-based.  A deletion is the empty span (n + 1, n) between the
    lines n and n + 1 it lay between, so it touches what spans both.
    *tracked*: whether *commit* had the file; if not, all of it is new."""
    try:
        text = (root / rel).read_bytes().decode("utf-8").replace("\r\n", "\n")
    except OSError as exc:
        raise SelectionError(f"--changed-since: cannot read {rel}: {exc}") from exc
    if not tracked:
        return text, [(1, text.count("\n") + 1)]
    # --inter-hunk-context=0 overrides a diff.interHunkContext, which would
    # fuse nearby hunks into one spanning the lines between them.
    diff = _git(root, "diff", "-U0", "--inter-hunk-context=0", "--no-color",
                "--no-ext-diff", "--no-textconv", commit, "--", rel)
    spans = []
    for m in _HUNK.finditer(diff):
        start, n = int(m.group(1)), 1 if m.group(2) is None else int(m.group(2))
        spans.append((start, start + n - 1) if n else (start + 1, start))
    return text, spans


def _targets_at(commit: str, root: Path) -> dict:
    """TARGETS as this file held it at *commit* of *root*.

    The file is run to get it: its tables are built with ``+`` and ``+=``,
    not written out whole.  That is safe because every version only defines
    things unless run as a program.
    """
    code = _git(root, "show", f"{commit}:./{TOOL_REL}")
    module = types.ModuleType(f"mutate_at_{commit[:12]}")
    module.__file__ = str(root / TOOL_REL)
    try:
        exec(compile(code, f"{commit[:12]}:{TOOL_REL}", "exec"), module.__dict__)
        return dict(module.TARGETS)
    except Exception as exc:
        raise SelectionError(f"--changed-since: cannot read the mutants "
                             f"{TOOL_REL} had at {commit[:12]}: {exc!r}") from exc


def _describe(chosen: dict[str, list[int] | None], notes: list[str]) -> list[str]:
    """What a narrowed run chose, as lines to print: each target, the indices
    as the command line takes them, and each mutant chosen, by index and
    name.  Nothing when every target is swept whole."""
    if all(these is None for these in chosen.values()):
        return []
    lines = ["Sweeping only these mutants:"]
    for label, these in chosen.items():
        mutations = TARGETS[label][2]
        if these is None:
            lines.append(f"  {label}: all {len(mutations)}")
            continue
        lines.append(f"  {label}:{_spans(these)}  ({len(these)} of {len(mutations)})")
        lines += [f"    {i:3}. {mutations[i - 1][0]}" for i in these]
    return lines + notes


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tools/mutate.py", allow_abbrev=False,
        description="Mutation-check the suites that guard the trickiest fixes: "
                    "each mutant undoes one part of a fix, and its suite must "
                    "fail.  The module's docstring says more.")
    parser.add_argument(
        "targets", nargs="*", metavar="TARGET[:INDICES]",
        help="the targets to sweep, every one if none is named; INDICES "
             "narrows one to some of its mutants, numbered from 1 as the sweep "
             "prints them: 43-74, or 40-80,86-91,94")
    parser.add_argument(
        "--name", action="append", default=[], metavar="TEXT",
        help="only the mutants whose name contains TEXT, in any case; may be "
             "given again, and each must match a mutant")
    parser.add_argument(
        "--changed-since", metavar="REV",
        help="only the mutants changed since git revision REV: added or "
             "changed in this file, anchored on a line of the source changed "
             "since, or whose anchor no longer appears exactly once")
    return parser


def main(argv: list[str]) -> int:
    try:
        opts = _parser().parse_intermixed_args(argv[1:])
    except SystemExit as exc:        # argparse has said why, or printed --help
        return exc.code
    try:
        chosen, notes = select(opts.targets, opts.name, opts.changed_since, ROOT)
    except SelectionError as exc:
        print(exc)
        return 2
    described = _describe(chosen, notes)
    if described:
        print("\n".join(described))
    if importlib.util.find_spec("pyflakes") is None:
        print("pyflakes is not installed, so a Python mutant that names "
              "something undefined is run like any other and its NameError "
              "counted as a catch:  pip install pyflakes")
    left = _left_mutated(ROOT)
    if left:
        print("A sweep from before 2026-10-02, which mutated files in place, "
              "was killed mid-mutation and left:")
        for p in left:
            print(f"  {p}")
        print("The file beside each may still be a mutant.  Compare the two, "
              "keep the real one, delete the .mutbak, and run again.")
        return 2

    scratch = make_scratch(ROOT)
    print(f"Working in a copy: {scratch}")
    survivors = []
    failed = []         # the targets whose baseline fails: none of theirs tried
    total = 0
    try:
        for label, only in chosen.items():
            src_rel, test_rel, mutations, runner = TARGETS[label]
            missed = sweep(label, src_rel, test_rel, mutations, runner,
                           root=scratch, only=only)
            if missed is None:
                failed.append(label)
                continue
            total += len(mutations) if only is None else len(only)
            survivors += missed
    finally:
        _rmtree(scratch)

    print(f"\n{total - len(survivors)}/{total} caught overall")
    if described:
        print("\n".join(described))
    for label in failed:
        print(f"  BASELINE FAILS: {label}, so none of its mutants was tried")
    for s in survivors:
        print("  survivor:", s)
    return 1 if survivors or failed else 0


def cli(argv: list[str]) -> int:
    """The tool run as a program: ``main`` with UTF-8 output, and Ctrl-C
    ending it quietly."""
    _utf8_stdio()
    try:
        return main(argv)
    except KeyboardInterrupt:   # the copy is already gone: main's finally
        return 130


if __name__ == "__main__":
    sys.exit(cli(sys.argv))
