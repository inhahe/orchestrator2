/* status.js — Status bar rendering
 *
 * Reads the status_update messages from the server and updates
 * the persistent status bar above the input field.
 */

const Status = (() => {
  // Element references (cached on init).
  let elIndicator, elState, elConfigDir, elAccount, elSession, elCwd, elTurns, elPlan;
  let elModel, elEffort, elThinking;
  let elContext, elRateLimit;
  let elCliMem, elCliMemSep, elCliMemLabel;
  let elLoop, elLoopSep, elLoopLabel;
  let elAgent, elAgentSep, elAgentLabel;
  let elToggleCount;
  let elCollapseCheck;
  let elRestartHint;

  // This tab's last session title, for a reload of it (see update()).
  const TITLE_KEY = 'orch2.title';

  function init() {
    // A tab the browser discarded and reloaded -- or one refreshed -- shows
    // its session's name from the start, not the page's own <title> until
    // the socket is back.  Only for the session this URL names.
    try {
      const saved = JSON.parse(sessionStorage.getItem(TITLE_KEY) || 'null');
      const rid = new URLSearchParams(location.search).get('rid');
      if (saved && saved.title && rid && saved.rid === rid) {
        document.title = saved.title;
      }
    } catch (e) { /* no storage, or not ours: keep the page's title */ }

    elIndicator = document.getElementById('status-indicator');
    elState     = document.getElementById('status-state');
    elConfigDir = document.getElementById('status-configdir');
    elAccount   = document.getElementById('status-account');
    elSession   = document.getElementById('status-session');
    elCwd       = document.getElementById('status-cwd');
    elTurns     = document.getElementById('status-turns');
    elPlan      = document.getElementById('status-plan');
    elModel     = document.getElementById('status-model');
    elEffort    = document.getElementById('status-effort');
    elThinking  = document.getElementById('status-thinking');
    elContext   = document.getElementById('status-context');
    elRateLimit = document.getElementById('status-ratelimit');
    elCliMem      = document.getElementById('status-climem');
    elCliMemSep   = document.getElementById('status-climem-sep');
    elCliMemLabel = document.getElementById('status-climem-label');
    elLoop        = document.getElementById('status-loop');
    elLoopSep     = document.getElementById('status-loop-sep');
    elLoopLabel   = document.getElementById('status-loop-label');
    elAgent       = document.getElementById('status-agent');
    elAgentSep    = document.getElementById('status-agent-sep');
    elAgentLabel  = document.getElementById('status-agent-label');
    elToggleCount = document.getElementById('sidebar-toggle-count');
    elRestartHint = document.getElementById('restart-hint');
    elCollapseCheck = document.getElementById('collapse-tools-check');
    if (elCollapseCheck) {
      // Restore persisted value.
      const savedCollapse = localStorage.getItem('collapse-tools');
      if (savedCollapse !== null) {
        const on = savedCollapse === 'true';
        elCollapseCheck.checked = on;
        Chat.setCollapseTools(on);
      }
      elCollapseCheck.addEventListener('change', () => {
        const on = elCollapseCheck.checked;
        Chat.setCollapseTools(on);
        localStorage.setItem('collapse-tools', String(on));
        App.send({ type: 'message', text: `/collapse ${on ? 'on' : 'off'}` });
      });
    }
  }

  // Change-detection cache: skip DOM writes when values haven't changed.
  let _prev = {};

  function _set(el, prop, val) {
    // Only touch the DOM if the value actually changed.
    if (el[prop] !== val) el[prop] = val;
  }

  // Local elapsed-time ticker for the timed states: connecting, compacting,
  // working, and bg-wait.  The backend ticker fires every ~2s and can stall
  // when the SDK's connect() blocks the event loop.  The frontend keeps its own
  // 1s interval so the displayed timer never freezes.
  //
  // It counts from when the state *began*, as the server reports it
  // (``busy_since``), not from when this tab happened to hear of it.  Reported
  // 2026-09-26: "once i even saw the bg-wait time quickly catching up to
  // present".  bg-wait showed the server's label, whose clock is the time each
  // snapshot was *sent*; a background tab the browser froze is handed every
  // snapshot it missed at once, and showed each old clock in turn.  "working"
  // had the mirror-image fault: it counted from this tab's first sight of the
  // state, so a tab opened four minutes into a turn read "working (0:0:00)".
  let _localTimerInterval = null;
  let _localTimerClass = null;    // busy_class being timed
  let _localTimerStart = null;    // epoch ms when the state began
  let _localTimerPrefix = null;   // the label before its clock: "bg wait (2)"

  function _renderLocalTimer() {
    if (!_localTimerClass) return;
    const secs = Math.max(0, Math.round((Date.now() - _localTimerStart) / 1000));
    const label = _localTimerClass === 'connecting'
      ? `${_localTimerPrefix} (${secs}s)`
      : `${_localTimerPrefix} (${Util.formatDuration(secs)})`;
    _set(elState, 'textContent', label);
  }

  function _timeState(cls, sinceMs, prefix) {
    // Without a start from the server (a hub older than this page -- static
    // files are re-read per request, so a page can be newer than its hub),
    // count from the moment this tab saw the state begin, as before.
    const start = sinceMs !== null ? sinceMs
      : (_localTimerClass === cls ? _localTimerStart : Date.now());
    const pre = prefix || cls;
    if (_localTimerClass === cls && _localTimerStart === start
        && _localTimerPrefix === pre) return;
    _localTimerClass = cls;
    _localTimerStart = start;
    _localTimerPrefix = pre;
    // Paint the label right away so it flips in the SAME frame as the colour
    // change below — otherwise the colour turns green (working) while the text
    // still reads "idle" until the first 1s interval tick.
    _renderLocalTimer();
    if (!_localTimerInterval) _localTimerInterval = setInterval(_renderLocalTimer, 1000);
  }

  function _stopLocalTimer() {
    if (_localTimerInterval) {
      clearInterval(_localTimerInterval);
      _localTimerInterval = null;
    }
    _localTimerClass = null;
    _localTimerStart = null;
    _localTimerPrefix = null;
  }

  function update(status) {
    if (!status) return;

    // The tab's icon shows the state too, so a background tab can be read
    // from the tab strip.  First, so no early return below can skip it.
    // `typeof`, not `window.Favicon`: a top-level const is not a property of
    // window, so that check would be false in a real browser.
    if (typeof Favicon !== 'undefined') Favicon.update(status);
    // And whether closing the tab asks first (--confirm-close).
    if (typeof LeaveGuard !== 'undefined') LeaveGuard.update(status);
    // Ctrl+Up recalls this session's prompts: which session it is.
    if (typeof Commands !== 'undefined') Commands.setSessionId(status.session_id);

    // Indicator dot + state text.
    const cls = status.busy_class || 'idle';
    const stateLabel = status.busy_label || 'idle';
    const indicatorCls = 'indicator ' + cls;
    if (_prev.indicatorCls !== indicatorCls) {
      elIndicator.className = indicatorCls;
      _prev.indicatorCls = indicatorCls;
    }

    // Start/stop the local timer for the timed states.  bg-wait joins them only
    // when the server says when it began; without that its own label is all
    // there is to show.
    const since = typeof status.busy_since === 'number' ? status.busy_since * 1000 : null;
    const timed = ['connecting', 'working', 'compacting'].includes(cls)
                  || (cls === 'bg-wait' && since !== null);
    if (timed) {
      _timeState(cls, since, status.busy_prefix);
      // Don't overwrite the local timer's label — it updates every 1s.
    } else {
      _stopLocalTimer();
      _set(elState, 'textContent', stateLabel);
    }

    _set(elIndicator, 'title', stateLabel);
    _set(elState, 'title', stateLabel);
    const stateVar = Util.STATE_COLOUR_VARS[cls];
    const stateColor = stateVar ? `var(${stateVar})` : '';
    if (_prev.stateColor !== stateColor) {
      elState.style.color = stateColor;
      _prev.stateColor = stateColor;
    }

    // A connection-only update -- app.js saying the socket dropped, is
    // reconnecting, or gave up (``connection: true``) -- carries just the
    // state.  Reading its missing fields as "no session" is what renamed a
    // sleeping tab to "orchestrator2" and blanked the rest of the bar; the
    // session has not changed, only the connection to it, so everything else
    // keeps its last known value.  Reported 2026-09-27.
    if (status.connection) return;

    // Config dir (the CLAUDE_CONFIG_DIR / account store this session uses).
    // Show the folder name; full path in the tooltip.
    if (elConfigDir) _updateConfigDir(status.config_dir);

    // Account (email if available, else the config dir).  Static per session
    // but cheap; guarded by a change cache like the rest.
    if (elAccount) _updateAccount(status.account);

    // Session.
    const sid = status.session_id;
    const title = status.session_title;
    const sessionKey = (title || '') + '|' + (sid || '');
    if (_prev.sessionKey !== sessionKey) {
      if (title) {
        elSession.textContent = title;
        elSession.title = sid || '';
        document.title = title;
        // Kept for a reload of this tab (the browser discarding it, or F5):
        // the page's own <title> would otherwise show until it reconnects.
        try {
          sessionStorage.setItem(TITLE_KEY, JSON.stringify(
            { rid: new URLSearchParams(location.search).get('rid'), title }));
        } catch (e) { /* storage off or full: only the reload title is lost */ }
      } else if (sid) {
        elSession.textContent = sid.substring(0, 8);
        elSession.title = sid;
        document.title = 'orchestrator2';
      } else {
        elSession.textContent = '--';
        document.title = 'orchestrator2';
      }
      _prev.sessionKey = sessionKey;
    }

    // Working directory (full path).
    if (elCwd && _prev.cwd !== status.cwd) {
      const cwd = status.cwd || '--';
      elCwd.textContent = cwd;
      elCwd.title = cwd === '--' ? 'Working directory' : cwd;
      _prev.cwd = status.cwd;
    }

    // Turns.
    const turns = status.turns ?? 0;
    if (_prev.turns !== turns) {
      elTurns.innerHTML = '<span class="status-label">turns </span>' + turns;
      _prev.turns = turns;
    }

    // Plan / cost.
    const plan = status.plan_field || '--';
    _set(elPlan, 'textContent', plan);
    // What it is billed to, and what the cost figure means.
    _set(elPlan, 'title', status.plan_title || 'Plan');

    // Model.
    if (status.model) {
      let m = status.model.replace('claude-', '').replace('claude_', '');
      _set(elModel, 'textContent', m);
      _set(elModel, 'title', status.model);
    } else {
      _set(elModel, 'textContent', '--');
    }

    // Effort.
    _set(elEffort, 'textContent', status.effort || 'auto');

    // Thinking.
    _set(elThinking, 'textContent', status.thinking || '--');

    // Context tokens.
    if (status.context_tokens != null && status.context_tokens > 0) {
      const ctxText = _fmtTok(status.context_tokens);
      if (_prev.ctxText !== ctxText) {
        elContext.textContent = ctxText;
        elContext.title = status.context_tokens.toLocaleString() + ' tokens';
        _prev.ctxText = ctxText;
      }
    } else {
      _set(elContext, 'textContent', '--');
    }

    // CLI subprocess memory.
    _updateCliMem(status);
    _updateLoop(status);
    _updateAgent(status);
    _updateToggleCount(status);

    // Rate limits.
    _updateRateLimits(status.rate_limits);

    // Collapse-tools settings — localStorage takes precedence over backend.
    if (status.collapse_tools != null) {
      const saved = localStorage.getItem('collapse-tools');
      const val = saved !== null ? (saved === 'true') : status.collapse_tools;
      // Still re-read localStorage each time (that's what keeps a toggle made
      // in another tab in sync), but only touch the DOM when it changed.
      if (_prev.collapseVal !== val) {
        Chat.setCollapseTools(val);
        if (elCollapseCheck) elCollapseCheck.checked = val;
        _prev.collapseVal = val;
      }
    }

    // --show-thinking / "/show-thinking".  No localStorage override here (as
    // collapse-tools has): there's no checkbox for it, so the backend is the
    // only place it can be set and is therefore authoritative.
    if (status.show_thinking != null) {
      Chat.setShowThinking(status.show_thinking);
    }

    // DOM trim limit (0 = never trim).
    if (status.max_dom_messages != null && _prev.maxDom !== status.max_dom_messages) {
      Chat.setMaxDomMessages(status.max_dom_messages);
      _prev.maxDom = status.max_dom_messages;
    }

    // --bg-agent-messages turned off: what the agents said goes from their
    // rows (the hub has dropped its copy, and sends no more).
    if (status.bg_agent_messages === false) {
      Panels.agentTexts({});
    }
  }

  // --- A restart of the hub (server._restart_hint) -------------------------
  //
  // A turn running when a ⟳ Restart's new server takes over is cut off, and
  // Restart lives in the lobby: so while one is under way every session tab
  // says so, on a line of its own above the status bar -- which scrolls
  // sideways on a phone, and would hide it -- until the restart goes through
  // (the tab reloads) or is called off, which it says, and that the lobby's
  // band has the whole notice: in words, as a phone shows no tooltip.  *hint*
  // is the hub's: {state, text}, or null for nothing to say; one this page
  // cannot read is none.
  const RESTART_HINT_REST = 'The whole notice is in ☰ Sessions until it is dismissed there.';

  function restart(hint) {
    if (!elRestartHint) return;
    const ok = !!hint && typeof hint === 'object' && typeof hint.text === 'string'
      && hint.text !== '';
    const state = ok ? String(hint.state || '') : '';
    const text = !ok ? '' : state === 'called_off' ? hint.text + ' ' + RESTART_HINT_REST
      : hint.text;
    _set(elRestartHint, 'textContent', text);
    _set(elRestartHint.dataset, 'state', state);
    _set(elRestartHint, 'hidden', !ok);
  }

  // --- Scheduled wakeup (/loop) -------------------------------------------
  //
  // The loop injects prompts into the conversation on a timer, from outside
  // the conversation.  Until `/loop` existed neither the agent nor the
  // operator could see one was armed -- an agent once reported wakeups it
  // could not stop, and nobody could tell it was still armed.  A background
  // process that types into your session should be visible while it is.
  //
  // Counted down locally against `wakeup_at` (a wall-clock deadline) rather
  // than re-rendered from each status push: pushes are ~2s and can stall, and
  // a countdown that freezes is worse than none.
  let _wakeupAt = null;         // epoch seconds, or null when nothing is armed
  let _wakeupDefers = 0;
  let _wakeupBusy = false;
  let _loopTimer = null;

  // How many prompts are waiting, shown on the panels toggle.
  //
  // On a phone the side panels are behind that toggle, and nothing else on
  // screen says the queue has anything in it -- the status bar announces
  // "bg wait (1)" but has never mentioned queued prompts.  Reported
  // 2026-09-14 as "i can't see any of the side panes including queued
  // prompts": the panes were one tap away, and nothing gave a reason to tap.
  //
  // Only the queue, not a sum across panels: a single number standing for
  // several different things is a number you cannot act on.
  function _updateToggleCount(status) {
    if (!elToggleCount) return;
    const n = status.queued_count || 0;
    if (_prev.toggleCount === n) return;
    _prev.toggleCount = n;
    elToggleCount.hidden = n === 0;
    elToggleCount.textContent = String(n);
    elToggleCount.title = n === 1 ? '1 queued prompt' : n + ' queued prompts';
  }

  function _updateLoop(status) {
    if (!elLoop) return;
    const at = (typeof status.wakeup_at === 'number') ? status.wakeup_at : null;
    _wakeupDefers = status.wakeup_defers || 0;
    // A wakeup cannot fire while a turn is running -- it defers instead.  The
    // countdown is still the truth (the model armed it mid-turn, which is when
    // ScheduleWakeup is called), but on its own it promises an injection at
    // zero that will not happen yet.  The status's own `busy`, not the state
    // shown: a turn runs on under "rate limited" and "compacting" (a hub that
    // does not send it is read by its label).
    _wakeupBusy = ('busy' in status) ? !!status.busy
      : status.busy_class === 'working';
    if (at !== _wakeupAt) {
      _wakeupAt = at;
      const show = at !== null;
      for (const el of [elLoop, elLoopSep, elLoopLabel]) {
        if (el) el.hidden = !show;
      }
      if (show && !_loopTimer) _loopTimer = setInterval(_renderLoop, 1000);
      if (!show && _loopTimer) { clearInterval(_loopTimer); _loopTimer = null; }
    }
    _renderLoop();
  }

  function _renderLoop() {
    if (!elLoop || _wakeupAt === null) return;
    // No clamp: `left < 1` already covers a deadline in the past, and
    // `Math.max(0, ...)` on top of it was unreachable -- a mutation sweep
    // could not tell its presence from its absence, which is the
    // definition of code no test can justify.
    const left = _wakeupAt - Date.now() / 1000;
    let text = left < 1 ? 'now' : Util.formatDuration(Math.round(left));
    // A deferral count is not decoration: it means the wakeup keeps landing
    // mid-turn and is being pushed back, and at the cap it is dropped rather
    // than fired.  "armed" on its own would imply it will happen.
    if (_wakeupDefers) text += ' · deferred ' + _wakeupDefers;
    else if (_wakeupBusy) text += ' · after this turn';
    _set(elLoop, 'textContent', text);
    _set(elLoop, 'title',
         'A wakeup is scheduled: a prompt will be injected into this session '
         + 'in ' + text.split(' · ')[0] + '.'
         + (_wakeupBusy && !_wakeupDefers
              ? '  This session is working, and a wakeup never fires mid-turn '
                + '-- it waits, or is deferred if the turn is still running '
                + 'when it comes due.'
              : '')
         + (_wakeupDefers
              ? '  It has been deferred ' + _wakeupDefers + ' time(s) because a '
                + 'turn was still running; after the cap it is dropped.'
              : '')
         + '  Stop it with /loop off.');
  }

  // The name other Claude sessions address this one by -- what ListAgents
  // shows -- as the session's CLI advertises it.  Hidden until it is known:
  // a guessed name would be wrong in exactly the case that needs the field,
  // a session that was never given one and is going by a name the CLI made up.
  // The tooltip adds the orchestrator2 agent-registry identity, which is a
  // separate name (the same one only when --agent-name set both), or says the
  // session is not in that registry -- and so receives no halts.
  function _updateAgent(status) {
    if (!elAgent) return;
    const name = status.agent_name || '';
    const show = name !== '';
    if (_prev.agentShown !== show) {
      for (const el of [elAgent, elAgentSep, elAgentLabel]) {
        if (el) el.hidden = !show;
      }
      _prev.agentShown = show;
    }
    if (!show) return;
    _set(elAgent, 'textContent', name);

    const reg = status.agent_registry || '';
    const parts = ['Other Claude sessions address this one as "' + name
                   + '" (ListAgents / SendMessage).'];
    if (status.agent_name_given && status.agent_name_given === name) {
      parts.push('Given with --agent-name.');
    }
    if (!reg) {
      parts.push('Not in the orchestrator2 agent registry, so it receives no '
                 + 'halts and the agent-comms command line cannot message it.');
    } else if (reg !== name) {
      parts.push('In the orchestrator2 agent registry it is "' + reg + '".');
    }
    _set(elAgent, 'title', parts.join(' '));
  }

  // CLI subprocess memory.
  //
  // The bundled claude.exe leaks committed private bytes per turn, and the
  // backend recycles it (disconnect + --resume) once it crosses the limit.
  // This field is a gauge on that, but it is *noise* for the 99% of the time
  // the process is small — so it stays hidden until it reaches half the
  // recycle threshold, i.e. only once it's genuinely on its way there.
  function _updateCliMem(status) {
    if (!elCliMem) return;
    const bytes = status.cli_mem;
    const limitGiB = status.cli_recycle_at || 0;
    const gib = bytes != null ? bytes / (1024 ** 3) : null;
    const show = gib != null && limitGiB > 0 && gib >= limitGiB / 2;

    if (_prev.cliMemShown !== show) {
      for (const el of [elCliMem, elCliMemSep, elCliMemLabel]) {
        if (el) el.hidden = !show;
      }
      _prev.cliMemShown = show;
    }
    if (!show) return;

    const text = gib.toFixed(1) + 'G';
    if (_prev.cliMemText !== text) {
      elCliMem.textContent = text;
      _prev.cliMemText = text;
    }
    const base = status.cli_mem_baseline;
    const parts = [
      `CLI subprocess: ${gib.toFixed(2)} GiB committed`,
      `recycles at ${limitGiB} GiB`,
    ];
    if (base != null) parts.push(`baseline ${(base / (1024 ** 3)).toFixed(2)} GiB`);
    if (status.cli_recycles) parts.push(`${status.cli_recycles} recycle(s) so far`);
    const title = parts.join(' · ');
    if (_prev.cliMemTitle !== title) {
      elCliMem.title = title;
      _prev.cliMemTitle = title;
    }
  }

  function _updateConfigDir(cfg) {
    cfg = cfg || '';
    // Display the trailing folder name (e.g. ".claude-account-b"); the full
    // path goes in the tooltip.
    let display = '--';
    if (cfg) {
      const parts = cfg.replace(/[\\/]+$/, '').split(/[\\/]/);
      display = parts[parts.length - 1] || cfg;
    }
    const key = display + '|' + cfg;
    if (_prev.configDirKey !== key) {
      elConfigDir.textContent = display;
      elConfigDir.title = cfg || 'Config dir';
      _prev.configDirKey = key;
    }
  }

  function _updateAccount(acct) {
    acct = acct || {};
    // Display: prefer the email; fall back to the config dir's folder name
    // (e.g. ".claude-account-b"), then to the raw config dir.
    let display = acct.email;
    const cfg = acct.config_dir || '';
    if (!display && cfg) {
      const parts = cfg.replace(/[\\/]+$/, '').split(/[\\/]/);
      display = parts[parts.length - 1] || cfg;
    }
    display = display || '--';

    // Tooltip: everything we could gather.
    const tip = [];
    if (acct.display_name) tip.push('name: ' + acct.display_name);
    if (acct.email) tip.push('email: ' + acct.email);
    if (acct.org_name) tip.push('org: ' + acct.org_name);
    if (acct.org_type) tip.push('org type: ' + acct.org_type);
    if (acct.org_role) tip.push('role: ' + acct.org_role);
    if (cfg) tip.push('config dir: ' + cfg);
    const tipText = tip.join('\n') || 'Account';

    const key = display + '|' + tipText;
    if (_prev.acctKey !== key) {
      elAccount.textContent = display;
      elAccount.title = tipText;
      _prev.acctKey = key;
    }
  }

  // What the rate-limit field is, whether or not it has figures: they say
  // only how much, and "--" says nothing at all.
  const RATE_LIMIT_TITLE = 'Rate limits: how much of each of the plan’s '
    + 'usage windows has been used (5h: the five-hour session window; '
    + '7d: the weekly ones).  When a limit is hit, the state says when it '
    + 'resets.';

  function _updateRateLimits(rl) {
    _set(elRateLimit, 'title', RATE_LIMIT_TITLE);
    if (!rl || Object.keys(rl).length === 0) {
      _set(elRateLimit, 'textContent', '--');
      if (elRateLimit.style.color) elRateLimit.style.color = '';
      return;
    }
    const parts = [];
    for (const [key, info] of Object.entries(rl)) {
      const pct = info.percent_used;
      if (pct != null) parts.push((info.label || key) + ' ' + Math.round(pct) + '%');
    }
    _set(elRateLimit, 'textContent', parts.join(' | ') || '--');

    // Color the rate limit based on max usage.
    const maxPct = Math.max(
      ...Object.values(rl).map(r => r.percent_used ?? 0)
    );
    const color = maxPct >= 90 ? 'var(--system-error)'
                : maxPct >= 70 ? 'var(--system-warning)'
                : '';
    if (elRateLimit.style.color !== color) elRateLimit.style.color = color;
  }

  function _fmtTok(n) {
    if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + 'M';
    if (n >= 1_000) return (n / 1_000).toFixed(1) + 'k';
    return String(n);
  }

  return { init, update, restart };
})();
