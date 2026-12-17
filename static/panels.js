/* panels.js — Sidebar panel rendering
 *
 * Renders the four sidebar panels: Tools, Background Tasks, Pending Queue,
 * and Todos.
 * Updated whenever a panel_update or status_update arrives via WebSocket.
 */

const Panels = (() => {
  let elToolsBody, elToolsCount;
  let elBgBody, elBgCount;
  // Beside the background panel's count: dismisses every finished row
  // (_makeDismissAll).  The control, its button, and the question that takes
  // the button's place when it asks first.
  let elBgDismissAll = null, elBgDismissAllBtn = null, elBgDismissAllAsk = null;
  // Whether the hub can take that ('dismiss-finished' in what it hears).
  let _hubDismissesAll = false;
  let elQueueSection, elQueueBody, elQueueCount;
  let elTodosBody, elTodosCount;
  let _busy = false;

  /** The current runtime ID, from the page URL (?rid=...). */
  const _rid = () => Util.rid();

  function init() {
    elToolsBody  = document.getElementById('panel-tools-body');
    elToolsCount = document.getElementById('panel-tools-count');
    elBgBody     = document.getElementById('panel-bg-body');
    elBgCount    = document.getElementById('panel-bg-count');
    elQueueSection = document.getElementById('panel-queue');
    elQueueBody  = document.getElementById('panel-queue-body');
    elQueueCount = document.getElementById('panel-queue-count');
    elTodosBody  = document.getElementById('panel-todos-body');
    elTodosCount = document.getElementById('panel-todos-count');
    elBgDismissAll = _makeDismissAll();
    // "load earlier", "show the rest" in an agent's list.
    if (elBgBody) elBgBody.addEventListener('click', _onLogClick);
    // What is on screen while the tab is out of sight is seen when it is
    // back in sight.
    document.addEventListener('visibilitychange', _onVisibility);

    // Toggle panel collapse on title click.
    document.querySelectorAll('.panel-title').forEach(el => {
      el.addEventListener('click', () => {
        const body = el.nextElementSibling;
        body.classList.toggle('hidden');
      });
    });
  }

  function update(panels) {
    if (!panels) return;

    // Merge active + grace-period completed tools.
    if (panels.active_tools != null || panels.completed_tools != null) {
      const active = (panels.active_tools || []).map(t => ({
        ...t, status: 'running'
      }));
      const grace = (panels.completed_tools || []).map(t => ({
        ...t, status: t.is_error ? 'error' : 'complete'
      }));
      _renderTools([...active, ...grace]);
    }

    // Merge running + grace-period completed bg tasks.
    if (panels.background_tasks != null || panels.completed_bg != null) {
      const running = (panels.background_tasks || []).map(t => ({
        ...t, status: 'running'
      }));
      // An ended task as it ended: a stop (the CLI says "killed" of a task
      // it was asked to stop) is not a completion.
      const STOPPED = ['stopped', 'killed', 'cancelled'];
      const grace = (panels.completed_bg || []).map(t => ({
        ...t, status: t.is_error || t.status === 'failed' ? 'error'
                    : STOPPED.includes(t.status) ? 'stopped' : 'complete'
      }));
      _renderBg([...running, ...grace]);
    }

    if (panels.queued_prompts != null) _renderQueue(panels.queued_prompts);
    if (panels.todos != null) _renderTodos(panels.todos);
  }

  /** What the hub this tab's socket reaches understands (``attached.hears``,
   *  or none until it says): it is offered to dismiss every finished row at
   *  once only if 'dismiss-finished' is among them; an agent's texts are
   *  loaded on asking only from one that says 'agent-texts', and what has
   *  been on screen is told only to one that says 'seen'. */
  function hubHears(list) {
    const hears = Array.isArray(list) ? list : [];
    _hubDismissesAll = hears.includes('dismiss-finished');
    _hubLoadsTexts = hears.includes('agent-texts');
    _hubKeepsSeen = hears.includes('seen');
    _offerDismissAll(_lastBgTasks.some(t => t.status !== 'running'));
  }

  /** Called directly by App when a queue_update WS message arrives. */
  function updateQueue(queue) {
    _renderQueue(queue || []);
  }

  /** An attribute selector for *attr* equal to *id*, escaped. */
  function _sel(attr, id) {
    return `[${attr}="${window.CSS && CSS.escape ? CSS.escape(id) : id}"]`;
  }

  /** Write text only when it differs.
   *
   * Assigning `textContent` always tears down and rebuilds the text node even
   * when the string is identical, which dirties style and layout.  The status
   * ticker calls every renderer on a fixed interval, so on an idle session
   * these writes are pure waste — and they're paid on a document with tens of
   * thousands of elements. */
  function _setText(el, val) {
    if (el && el.textContent !== val) el.textContent = val;
  }

  /** Same idea for the innerHTML of a panel body (empty-state placeholders). */
  function _setHTML(el, html) {
    if (el && el.innerHTML !== html) el.innerHTML = html;
  }

  /** How long a finished row ran (its ``duration``, seconds), as the page
   *  writes times; nothing for one that took under a second, which would
   *  read as a stopped clock, nor for a running row, whose ``started_at`` is
   *  the hub's monotonic clock and means nothing here. */
  function _ranFor(t) {
    return typeof t.duration === 'number' && t.duration >= 1
      ? Util.formatDuration(t.duration) : '';
  }

  // ----- Tools panel -----

  // tool_use_ids whose detail is currently expanded inline.  Persisted across
  // the frequent status_update re-renders so an open tool stays open.
  const _expandedTools = new Set();
  // The detail of each open row: its text once read (_readToolDetail), null
  // while it is read.  A row is sent its summary line only, never its input
  // (state.py state_to_panels_dict): the detail is read from the hub when
  // the row opens, and let go of when it closes.
  const _toolDetails = new Map();
  let _lastToolsSig = null;

  function _renderTools(tools) {
    const running = tools.filter(t => t.status === 'running');

    _setText(elToolsCount, String(running.length));
    elToolsCount.classList.toggle('active', running.length > 0);

    if (tools.length === 0) {
      _expandedTools.clear();
      _toolDetails.clear();
      _setHTML(elToolsBody, '<div class="panel-empty">No active tools</div>');
      _lastToolsSig = '';
      return;
    }

    // Drop expanded ids for tools that have disappeared.
    const liveIds = new Set(tools.map(t => t.tool_use_id || ''));
    for (const id of [..._expandedTools]) {
      if (!liveIds.has(id)) {
        _expandedTools.delete(id);
        _toolDetails.delete(id);
      }
    }

    // Skip rebuilding when nothing material changed (see _renderBg for the
    // rationale — avoids clobbering a selection inside an expanded detail).
    const sig = tools.map(t =>
      `${t.tool_use_id || ''}:${t.status || ''}`
    ).join('|');
    if (sig === _lastToolsSig) return;
    _lastToolsSig = sig;

    const rows = new Map();
    let html = '';
    for (const t of tools) {
      const statusCls = t.status || 'running';
      const icon = statusCls === 'running' ? '\u25B6' :
                   statusCls === 'error' ? '\u2717' : '\u2713';
      const name = t.name || '?';
      const summary = _toolSummary(t);
      const dur = _ranFor(t);
      const tid = t.tool_use_id || '';
      const expandable = !!tid;
      const open = expandable && _expandedTools.has(tid);
      if (expandable) rows.set(tid, t);

      const itemCls = statusCls
        + (expandable ? ' expandable' : '')
        + (open ? ' expanded' : '');
      const caret = expandable
        ? `<span class="item-caret">${open ? '\u25BC' : '\u25B6'}</span>`
        : '';

      html += `<div class="panel-item ${itemCls}" data-tool-id="${_esc(tid)}"
                    title="${_esc(`${name} ${summary}`.trim())}">
        <span class="item-icon">${icon}</span>
        <span class="item-name">${_esc(name)} ${_esc(summary)}</span>
        <span class="item-time">${_esc(dur)}</span>
        ${caret}
      </div>`;
      if (expandable) {
        const detail = open ? (_toolDetails.get(tid) ?? 'loading\u2026') : '';
        html += `<div class="panel-item-detail${open ? ' open' : ''}" data-tool-detail="${_esc(tid)}"><pre>${_esc(detail)}</pre></div>`;
      }
    }
    elToolsBody.innerHTML = html;

    // Click to expand/collapse the tool's detail inline.
    elToolsBody.querySelectorAll('.panel-item[data-tool-id]').forEach(el => {
      el.addEventListener('click', () => {
        const tid = el.dataset.toolId;
        if (!tid) return;
        const detail = elToolsBody.querySelector(
          '.panel-item-detail' + _sel('data-tool-detail', tid)
        );
        if (!detail) return;  // no detail to show
        const nowOpen = !detail.classList.contains('open');
        detail.classList.toggle('open', nowOpen);
        el.classList.toggle('expanded', nowOpen);
        const caret = el.querySelector('.item-caret');
        if (caret) caret.textContent = nowOpen ? '\u25BC' : '\u25B6';
        if (nowOpen) {
          _expandedTools.add(tid);
          _readToolDetail(rows.get(tid));
        } else {
          _expandedTools.delete(tid);
          _toolDetails.delete(tid);
          detail.querySelector('pre').textContent = '';
        }
      });
    });
  }

  /** Read, for the row *tid* of a panel, just opened, what its row was not
   *  sent: the text the hub makes of it on asking, *kind* and *key*
   *  (server.py PANEL_TOOL_INPUT, PANEL_TASK_COMMAND; Util.readWhole), and
   *  draw what *shown* makes of it -- given the text, or null if the hub has
   *  none, or undefined if it could not be read -- into the row's <pre>
   *  (*pre*()) if the row is still open (*open*()); *loading* meanwhile.
   *  *details* keeps it, null while it is read, for a rebuild of the panel.
   *  Both kinds of row read so (_readToolDetail, _readBgCommand). */
  function _readDetail(details, tid, open, pre, kind, key, shown, loading) {
    const show = (text) => {
      const el = pre();
      if (el) el.textContent = text;
    };
    details.set(tid, null);
    show(loading);
    const draw = (text) => {
      // Closed since: whatever was read is no row's.
      if (!open() || details.get(tid) !== null) return;
      details.set(tid, text);
      show(text);
    };
    Util.readWhole(kind, key).then(text => draw(shown(text)), () => draw(shown(undefined)));
  }

  /** Read the detail of the tool row *t*, just opened: the call's input,
   *  whole, which the hub holds while its panel shows it -- or, from a hub
   *  older than this page (it knows no such text), the input its row was
   *  sent with. */
  function _readToolDetail(t) {
    const tid = t.tool_use_id;
    _readDetail(_toolDetails, tid, () => _expandedTools.has(tid),
                () => elToolsBody.querySelector(
                  '.panel-item-detail' + _sel('data-tool-detail', tid) + ' pre'),
                'tool-input', tid, (text) => {
                  let input = null;
                  try { input = typeof text === 'string' ? JSON.parse(text) : null; } catch (_) { /* none */ }
                  return _toolDetail(t, input) + (text === undefined && !t.input
                    ? '\n(its input could not be read from the hub)' : '');
                }, 'loading\u2026');
  }

  /** The inline detail of the tool row *t*, from its *input* (null: none to
   *  hand): the command for Bash, else the input; failing both, the row's
   *  own line. */
  function _toolDetail(t, input) {
    const inp = input || t.input;
    const name = t.name || (t.header && t.header.name) || '';
    if (name === 'Bash' && inp && inp.command) return String(inp.command);
    if (inp && typeof inp === 'object' && Object.keys(inp).length) {
      try { return JSON.stringify(inp, null, 2); } catch (e) { /* fall through */ }
    }
    return `${name} ${_toolSummary(t)}`.trim();
  }

  function _toolSummary(t) {
    if (!t.header) return '';
    const h = t.header;
    if (h.name === 'Bash') return h.command_preview || h.description || '';
    if (h.name === 'Edit' || h.name === 'Write' || h.name === 'Read')
      return h.file_path || '';
    if (h.name === 'Grep') return h.pattern || '';
    if (h.name === 'Glob') return h.pattern || '';
    if (h.name === 'WebSearch') return h.query || '';
    if (h.name === 'WebFetch') return h.url || '';
    if (h.name === 'Agent' || h.name === 'Task') return h.description || '';
    return '';
  }

  // ----- Background tasks panel -----

  // task_ids whose command detail is currently expanded inline.  Persisted
  // across the frequent status_update re-renders so an open task stays open.
  const _expandedBg = new Set();
  // The whole command of each open row whose row came with its start only
  // (``command_more``, state.py _row_command): its text once read
  // (_readBgCommand), null while it is read; let go of when it closes.
  const _bgCommands = new Map();
  let _lastBgSig = null;

  /** What the detail of the background row *t* shows of its command short
   *  of the whole: the command as the row came with it, and, for one sent
   *  cut, how much more there is -- and *why* (if anything) it is not shown. */
  function _shownCommand(t, why) {
    const cmd = t.command || '';
    const more = t.command_more || 0;
    if (!(more > 0)) return cmd;
    return `${cmd}… (${more.toLocaleString('en-US')} more characters${why ? `: ${why}` : ''})`;
  }

  /** Read the whole command of the background row *t*, just opened, if its
   *  row came with its start only (``command_more``): the hub holds it in
   *  the task's entry while its panel shows it. */
  function _readBgCommand(t) {
    const tid = t.task_id || '';
    if (!(t.command_more > 0)) return;
    _readDetail(_bgCommands, tid, () => _expandedBg.has(tid),
                () => elBgBody.querySelector(
                  '.panel-item-detail' + _sel('data-bg-detail', tid) + ' pre'),
                'task-command', tid,
                (text) => typeof text === 'string' ? text
                  : _shownCommand(t, text === null ? 'the hub no longer keeps the rest'
                                                   : 'the rest could not be read from the hub'),
                _shownCommand(t, 'loading\u2026'));
  }
  // The rows last drawn: a background agent's new text is written into its
  // row between status updates.
  let _lastBgTasks = [];

  // What each background agent has said (--bg-agent-messages), by the tool
  // use that started it -- its row's tool_use_id:
  //  - last: its latest text as its row's line shows it ({n, k, text, tools,
  //    cut}); from a hub that keeps texts on disk ('agent-texts' among what
  //    it hears) cut to the line's three lines, `cut` saying how much is left.
  //  - count: how many texts it has said; each is numbered `k` among its own.
  //  - pager: while its row's list is open, the texts the list shows, loaded
  //    from the hub a page at a time (Util.TextPager); none while it is
  //    closed, as nobody reads it.
  //  - items, dropped: from a hub that does not keep them on disk, every text
  //    it sent, as it kept them, and how many it no longer keeps.
  //  - seen: the texts this tab has had on screen, as [first k, last k]
  //    ranges, told to the hub (_markSeen).
  //  - shown: whether the panel has drawn the agent's row yet.
  // A text's `n` is never given twice in the session, so a text with an `n`
  // the tab has had is one it has.  Never in the panels snapshot, which comes
  // every few seconds.  Kept while the panel shows the agent's row -- from
  // its text on, if that comes before the panels with the row -- and no
  // longer (_renderBg): a finished row the hub keeps for what its agent said
  // (``kept``) goes when the user dismisses it, in every tab
  // (bg_agent_dismissed), and the next drawing of the panel lets its texts go.
  const _agentTexts = new Map();
  // Whether the hub gives an agent's texts on asking ('agent-texts'), and
  // keeps which have been on screen ('seen'): what it said it hears.
  let _hubLoadsTexts = false;
  let _hubKeepsSeen = false;

  function _newAgentRec() {
    return { last: null, count: 0, pager: null,
             items: _hubLoadsTexts ? null : [], dropped: 0, seen: [], shown: false };
  }

  /** Take the hub's copy, *agents*: {} to drop all, as a tab attaching is
   *  sent first; from a hub that does not keep texts on disk, all it kept
   *  of each agent ({items, dropped}). */
  function agentTexts(agents) {
    const keys = Object.keys(agents || {});
    if (!keys.length && !_agentTexts.size) return;
    _agentTexts.clear();
    for (const key of keys) {
      const got = agents[key];
      if (got && Array.isArray(got.items) && got.items.length) {
        const rec = _newAgentRec();
        rec.items = got.items.map(_item);
        rec.last = rec.items[rec.items.length - 1];
        rec.dropped = got.dropped || 0;
        rec.count = rec.dropped + rec.items.length;
        _agentTexts.set(key, rec);
      }
    }
    _lastBgSig = null;          // which rows have texts may have changed
    _renderBg(_lastBgTasks);
  }

  function _item(m) {
    return { n: m.n, k: typeof m.k === 'number' ? m.k : null, text: m.text,
             tools: m.tools || 0, cut: m.cut || 0 };
  }

  /** Take a background agent's new text, *msg* (a bg_agent_text): as it
   *  is said, or its latest when the tab attaches. */
  function agentText(msg) {
    const key = msg && msg.agent;
    if (!key || typeof msg.text !== 'string' || typeof msg.n !== 'number') return;
    let rec = _agentTexts.get(key);
    // A text the tab has had: replayed, or sent again.
    if (rec && rec.last && msg.n <= rec.last.n) return;
    if (!rec) {
      rec = _newAgentRec();
      _agentTexts.set(key, rec);
    }
    const item = _item(msg);
    rec.last = item;
    rec.count = typeof msg.count === 'number' ? msg.count : rec.count + 1;
    let gone = 0;
    let added = false;
    if (rec.items) {
      // A hub without the store sends all it keeps, from `first` on.
      rec.items.push(item);
      added = true;
      const first = typeof msg.first === 'number' ? msg.first : 0;
      while (rec.items.length > 1 && rec.items[0].n < first) { rec.items.shift(); gone++; }
      if (typeof msg.dropped === 'number') rec.dropped = msg.dropped;
    } else if (rec.pager) {
      // Its list is open: it takes the text, read whole if it came cut.
      added = rec.pager.add({ ...item });
      if (added && item.cut > 0) rec.pager.loadWhole(item.n);
    }
    _patchAgentText(key, rec, gone, added);
  }

  /** A finished row is off the panel, and what its agent said with it:
   *  *msg* (a bg_agent_dismissed) names its task and its agent's tool use.
   *  The panels that follow it drop the row; it goes from here at once. */
  function agentDismissed(msg) {
    if (!msg) return;
    if (_asking && _asking.tid === msg.task_id) _stopAsking(false);
    _lastBgTasks = _lastBgTasks.filter(t => (t.task_id || '') !== msg.task_id);
    _lastBgSig = null;
    _renderBg(_lastBgTasks);
  }

  /** The ``seq`` of the row drawn for task *taskId*, which names the start
   *  of the task it shows; null if it has none. */
  function _seqOf(taskId) {
    const t = _lastBgTasks.find(x => (x.task_id || '') === taskId);
    return t && typeof t.seq === 'number' ? t.seq : null;
  }

  // ----- What has been on screen ---------------------------------------------
  //
  // A text counts as seen once it has been on screen -- in its row's line or
  // in its row's open list -- in a tab that was itself in sight
  // (document.visibilityState): at any moment, not now, as a row shows only
  // its latest, and a text read and scrolled past is read.  No dwell time,
  // no share of it in view: in sight at all is seen.  Told to the hub, which
  // keeps it for the session (POST /api/bg/seen), so a text read in another
  // tab, or on the other computer, is read here too.  A text never loaded
  // into the page is unseen; the line's latest seen says nothing of the
  // texts before it.

  // What is on screen now, as the observer last said: told again when the
  // tab comes back into sight, as the observer says nothing then.
  const _inSight = new Set();
  const _seenObserver = typeof IntersectionObserver === 'function'
    ? new IntersectionObserver((entries) => {
        for (const e of entries) {
          if (e.isIntersecting) {
            _inSight.add(e.target);
            _noteSeen(e.target);
          } else {
            _inSight.delete(e.target);
          }
        }
      })
    : null;
  // Seen here, not yet told: by agent, [k, k] ranges; and the telling under
  // way, which a dismissal waits for, so the hub decides on all of it.
  let _seenToTell = new Map();
  let _seenTelling = Promise.resolve();
  let _tellsUnderWay = 0;
  let _tellQueued = false;

  function _observe(el) {
    if (_seenObserver && el) _seenObserver.observe(el);
  }

  function _unobserve(el) {
    if (_seenObserver && el) _seenObserver.unobserve(el);
    _inSight.delete(el);
  }

  function _onVisibility() {
    if (document.visibilityState !== 'visible') return;
    for (const el of _inSight) _noteSeen(el);
  }

  /** *el*, a row's line or an item of its list, is on screen: what it shows
   *  is seen, if the tab is in sight.  The line shows a text whole only if
   *  the hub sent it whole: a long report's first three lines are not the
   *  report read, and its list has it all. */
  function _noteSeen(el) {
    if (document.visibilityState !== 'visible' || !el.isConnected) return;
    if (el.classList.contains('panel-item-said')) {
      const rec = _agentTexts.get(el.dataset.agent);
      if (!el.hidden && rec && rec.last && typeof rec.last.k === 'number'
          && !rec.last.cut) {
        _markSeen(el.dataset.agent, rec.last.k);
      }
      return;
    }
    const log = el.closest('.agent-log');
    const k = Number(el.dataset.k);
    if (log && log.dataset.agent && el.dataset.k) _markSeen(log.dataset.agent, k);
  }

  /** Whether *k* is within the ranges *seen*. */
  function _covered(seen, k) {
    return seen.some(([lo, hi]) => lo <= k && k <= hi);
  }

  /** *ranges* with [k, k] added, merged into as few as cover them. */
  function _withSeen(ranges, k) {
    const all = ranges.concat([[k, k]]).sort((a, b) => a[0] - b[0]);
    const out = [];
    for (const [lo, hi] of all) {
      const last = out[out.length - 1];
      if (last && lo <= last[1] + 1) last[1] = Math.max(last[1], hi);
      else out.push([lo, hi]);
    }
    return out;
  }

  /** Text *k* of the agent *key* has been on screen: told to the hub with
   *  whatever else is seen now, once this task is done. */
  function _markSeen(key, k) {
    const rec = _agentTexts.get(key);
    if (!_hubKeepsSeen || !rec || !Number.isInteger(k) || _covered(rec.seen, k)) return;
    rec.seen = _withSeen(rec.seen, k);
    _seenToTell.set(key, _withSeen(_seenToTell.get(key) || [], k));
    if (_tellQueued) return;
    _tellQueued = true;
    queueMicrotask(_tellSeen);
  }

  function _tellSeen() {
    _tellQueued = false;
    if (!_seenToTell.size) return;
    const seen = Object.fromEntries(_seenToTell);
    _seenToTell = new Map();
    // What the hub did not take is told again, with what is seen next, or
    // before a dismissal is decided.
    const again = () => {
      for (const [key, ranges] of Object.entries(seen)) {
        let merged = _seenToTell.get(key) || [];
        for (const [lo, hi] of ranges) {
          for (let k = lo; k <= hi; k++) merged = _withSeen(merged, k);
        }
        _seenToTell.set(key, merged);
      }
    };
    _tellsUnderWay++;
    _seenTelling = Util.postJSON('/api/bg/seen', { seen, rid: _rid() }).then(res => {
      if (!res || !res.ok) { again(); return; }
      // Its rows say so at once, as the panels the ticker sends next will.
      for (const t of _lastBgTasks) {
        if (t.tool_use_id && res.unseen && typeof res.unseen[t.tool_use_id] === 'number') {
          t.unseen = res.unseen[t.tool_use_id];
        }
      }
      if (_asking) _asking.hubLost = null;
      _refreshQuestion();
    }, again).then(() => { _tellsUnderWay--; });
  }

  /** Run *fn* once the hub has been told all this tab has seen -- at once
   *  if it has: a dismissal is decided, here and by the hub, on it. */
  function _afterSeenTold(fn) {
    if (_tellQueued || _seenToTell.size) _tellSeen();
    if (_tellsUnderWay) _seenTelling.then(fn);
    else fn();
  }

  // ----- Dismissing, and asking first ------------------------------------------
  //
  // A finished row is dismissed at once when everything its agent said has
  // been on screen, and only after asking when something has not: the
  // question takes the place of what was clicked -- the row's ✕, or
  // "dismiss finished" in the panel's title -- and says what would be lost
  // ("Dismiss 3 finished? 7 unread messages from 2 agents", Yes / No).  Only
  // Yes sends.  Nothing but the user takes it back -- No, Escape, a click
  // anywhere else -- or what it asked about changing: the rows it counted, or
  // its row ending again.  No threshold, no timer, no modal.  The hub decides
  // too, on what it knows: told nothing is confirmed, it refuses a dismissal
  // that would throw away texts never seen, and says how many, to ask with.
  // A hub that does not keep what was seen is always asked before every
  // finished row goes, and a row's ✕ is one click, as before.

  // The question being asked: {what: 'all'|'row', tid, sig}, or null.
  let _asking = null;

  /** The finished rows this tab shows, each by its task and seq: what
   *  dismissing them all names. */
  function _finishedRows() {
    return _lastBgTasks
      .filter(t => t.status !== 'running' && t.task_id)
      .map(t => ({ task_id: t.task_id, seq: typeof t.seq === 'number' ? t.seq : null }));
  }

  function _rowsSig(rows) {
    return rows.map(r => `${r.task_id}:${r.seq}`).join('|');
  }

  /** What dismissing the rows of *tids* would throw away unread: {texts,
   *  agents}, as the rows last said; null when the hub does not say. */
  function _unseenIn(tids) {
    if (!_hubKeepsSeen) return null;
    let texts = 0, agents = 0;
    for (const t of _lastBgTasks) {
      if (!tids.includes(t.task_id || '') || t.status === 'running') continue;
      const u = typeof t.unseen === 'number' ? t.unseen : 0;
      if (u > 0) { texts += u; agents++; }
    }
    return { texts, agents };
  }

  function _plural(n, word) {
    return `${n} ${word}${n === 1 ? '' : 's'}`;
  }

  /** What the question asks, for *what* ('all' or 'row'), *rows* the rows it
   *  would dismiss, and *lost* what that throws away unread (or null). */
  function _questionText(what, rows, lost) {
    const unread = lost && lost.texts
      ? `${_plural(lost.texts, 'unread message')}`
        + (what === 'all' ? ` from ${_plural(lost.agents, 'agent')}` : '')
      : '';
    if (what === 'row') return `Dismiss?${unread ? ' ' + unread : ''}`;
    return `Dismiss ${rows.length} finished?${unread ? ' ' + unread : ''}`;
  }

  /** Make the control that dismisses every finished row, hidden, just
   *  before the background panel's count: in its title, as the page has
   *  it, where the count stays in line with the other panels'.  Its clicks
   *  are not the title's, which folds the panel.  Its question takes its
   *  button's place. */
  function _makeDismissAll() {
    if (!elBgCount || !elBgCount.parentNode) return null;
    const box = document.createElement('span');
    box.className = 'bg-dismiss-all';
    box.hidden = true;
    box.innerHTML = '<button type="button" class="bg-dismiss-all-btn"'
      + ' title="Dismiss every finished task shown here, and what its agent'
      + ' said, in every tab. Running tasks stay.">dismiss finished</button>'
      + '<span class="bg-dismiss-all-ask bg-ask" hidden><span class="bg-dismiss-all-q bg-ask-q"></span>'
      + '<span class="bg-ask-answers">'
      + '<button type="button" class="bg-dismiss-all-yes bg-ask-yes">Yes</button>'
      + '<button type="button" class="bg-dismiss-all-no bg-ask-no">No</button></span></span>';
    elBgDismissAllBtn = box.querySelector('.bg-dismiss-all-btn');
    elBgDismissAllAsk = box.querySelector('.bg-dismiss-all-ask');
    box.addEventListener('click', (e) => e.stopPropagation());
    elBgDismissAllBtn.addEventListener('click', _dismissAll);
    box.querySelector('.bg-dismiss-all-yes').addEventListener('click', (e) => {
      // The second click of a double click, which began on the button the
      // question took the place of, is not an answer.
      if (e.detail > 1) return;
      _answerYes();
    });
    box.querySelector('.bg-dismiss-all-no').addEventListener('click',
      () => _stopAsking(true));
    elBgCount.parentNode.insertBefore(box, elBgCount);
    return box;
  }

  /** The question's element now: the title's, or the row's. */
  function _questionEl() {
    if (!_asking) return null;
    if (_asking.what === 'all') return elBgDismissAllAsk;
    return elBgBody.querySelector('.bg-row-ask' + _sel('data-bg-ask', _asking.tid));
  }

  /** Ask, in the place of what was clicked: *what* 'all', or 'row' for the
   *  row of task *tid*.  The rows it names are those drawn now, and Yes
   *  dismisses those.  *hubLost*: what the hub said would be lost unread,
   *  when it refused -- said until the next panels, which say it too. */
  function _ask(what, tid, hubLost) {
    _stopAsking(false);
    const rows = what === 'all' ? _finishedRows()
      : _finishedRows().filter(r => r.task_id === tid);
    if (!rows.length) return;
    _asking = { what, tid, rows, sig: _rowsSig(rows), hubLost };
    if (what === 'all') {
      elBgDismissAllBtn.hidden = true;
      elBgDismissAllAsk.hidden = false;
    } else {
      const btn = elBgBody.querySelector('.bg-dismiss-btn' + _sel('data-bg-dismiss', tid));
      if (!btn) { _asking = null; return; }
      btn.outerHTML = _rowQuestionHtml(tid);
      _wireRowQuestion(tid);
    }
    _refreshQuestion();
    // Listened for only while it asks: an idle tab pays nothing for them.
    document.addEventListener('pointerdown', _onPointerWhileAsking, true);
    document.addEventListener('keydown', _onKeyWhileAsking, true);
    // The safe answer has the keyboard.
    const no = _questionEl() && _questionEl().querySelector('.bg-ask-no');
    if (no) no.focus();
  }

  function _rowQuestionHtml(tid) {
    return `<span class="bg-row-ask bg-ask" data-bg-ask="${_esc(tid)}">`
      + '<span class="bg-ask-q"></span>'
      + '<span class="bg-ask-answers">'
      + '<button type="button" class="bg-row-yes bg-ask-yes">Yes</button>'
      + '<button type="button" class="bg-row-no bg-ask-no">No</button></span></span>';
  }

  function _wireRowQuestion(tid) {
    const q = elBgBody.querySelector('.bg-row-ask' + _sel('data-bg-ask', tid));
    if (!q) return;
    // The row itself opens what the agent said; answering is not that.
    q.addEventListener('click', (e) => e.stopPropagation());
    q.querySelector('.bg-row-yes').addEventListener('click', (e) => {
      if (e.detail > 1) return;
      _answerYes();
    });
    q.querySelector('.bg-row-no').addEventListener('click', () => _stopAsking(true));
  }

  /** Write what the question asks, as the rows say now: how many unread
   *  falls as the user reads, here or elsewhere. */
  function _refreshQuestion() {
    const el = _questionEl();
    if (!el) return;
    const tids = _asking.rows.map(r => r.task_id);
    // What the hub answered, until the rows say it; then the rows.
    const lost = _asking.hubLost || _unseenIn(tids);
    const text = _questionText(_asking.what, _asking.rows, lost);
    _setText(el.querySelector('.bg-ask-q'), text);
    const yes = el.querySelector('.bg-ask-yes');
    if (yes) yes.title = 'Dismiss, and what the agents said, in every tab.'
      + (lost && lost.texts ? ` ${_plural(lost.texts, 'message')} will be lost unread.` : '');
  }

  /** Take the question back, the button in its place; *refocus*: give the
   *  button the keyboard, if the question had it. */
  function _stopAsking(refocus) {
    if (!_asking) return;
    const asked = _asking;
    const el = _questionEl();
    const hadFocus = !!el && el.contains(document.activeElement);
    _asking = null;
    document.removeEventListener('pointerdown', _onPointerWhileAsking, true);
    document.removeEventListener('keydown', _onKeyWhileAsking, true);
    let back = null;
    if (asked.what === 'all') {
      elBgDismissAllAsk.hidden = true;
      elBgDismissAllBtn.hidden = false;
      back = elBgDismissAllBtn;
    } else if (el) {
      el.outerHTML = _rowDismissHtml(asked.tid);
      back = _wireRowDismiss(asked.tid);
    }
    if (refocus && hadFocus && back) back.focus();
  }

  function _onPointerWhileAsking(e) {
    const el = _questionEl();
    if (!el || !el.contains(e.target)) _stopAsking(false);
  }

  function _onKeyWhileAsking(e) {
    if (e.key === 'Escape') _stopAsking(true);
  }

  /** Offer the control while the panel shows a finished row (*any*) and
   *  the hub can take it, and take back a question whose rows are no
   *  longer the ones shown.  Written only when it changes: the ticker
   *  redraws every few seconds. */
  function _offerDismissAll(any) {
    if (!elBgDismissAll) return;
    const hide = !(any && _hubDismissesAll);
    if (_asking) {
      const rows = _asking.what === 'all' ? _finishedRows()
        : _finishedRows().filter(r => r.task_id === _asking.tid);
      if ((hide && _asking.what === 'all') || _rowsSig(rows) !== _asking.sig) {
        _stopAsking(false);
      } else {
        _asking.hubLost = null;
        _refreshQuestion();
      }
    }
    if (elBgDismissAll.hidden !== hide) elBgDismissAll.hidden = hide;
    if (hide && elBgDismissAllBtn.disabled) elBgDismissAllBtn.disabled = false;
  }

  /** "dismiss finished" was clicked: every finished row this tab shows goes
   *  at once if nothing their agents said is unseen, else it asks first.
   *  Decided once the hub has been told what this tab has seen, so it
   *  decides on that too; asked, too, if the rows changed meanwhile, as
   *  they are then not the ones clicked. */
  function _dismissAll() {
    const clicked = _rowsSig(_finishedRows());
    _afterSeenTold(() => {
      const rows = _finishedRows();
      if (!rows.length) return;
      const lost = _unseenIn(rows.map(r => r.task_id));
      if (!lost || lost.texts > 0 || _rowsSig(rows) !== clicked) {
        _ask('all', null, null);
        return;
      }
      _sendDismissAll(rows, false);
    });
  }

  /** A row's ✕ was clicked: it goes at once if everything its agent said
   *  has been seen, else it asks first, in the ✕'s place -- and asks, too,
   *  if it ended again meanwhile.  A hub that does not keep what was seen
   *  dismisses it at once, as before. */
  function _dismissRow(tid) {
    const clicked = _seqOf(tid);
    _afterSeenTold(() => {
      const t = _lastBgTasks.find(x => (x.task_id || '') === tid);
      if (!t || t.status === 'running') return;
      const lost = _unseenIn([tid]);
      if ((lost && lost.texts > 0) || _seqOf(tid) !== clicked) {
        _ask('row', tid, null);
        return;
      }
      _sendDismissRow(tid, clicked, false);
    });
  }

  /** Yes: dismiss what the question named, as it named them -- not rows
   *  that came since, which it did not ask about. */
  function _answerYes() {
    const asked = _asking;
    if (!asked) return;
    _stopAsking(true);
    if (asked.what === 'all') _sendDismissAll(asked.rows, true);
    else _sendDismissRow(asked.tid, asked.rows[0].seq, true);
  }

  /** Ask the hub to dismiss *rows*, each by its task and seq, in one
   *  request; *confirmed*: the user said Yes.  These rows, not whatever has
   *  finished when the hub gets it: a task that ends meanwhile has a row,
   *  and a report, the user has not seen.  The hub's answer is the rows
   *  going, in every tab (bg_agent_dismissed each); its reply only frees
   *  the control, or says what is unseen, to ask with. */
  function _sendDismissAll(rows, confirmed) {
    const btn = elBgDismissAllBtn;
    btn.disabled = true;
    const body = { rows, rid: _rid() };
    if (_hubKeepsSeen) body.confirmed = confirmed;
    Util.postJSON('/api/bg/dismiss-finished', body).then(res => {
      btn.disabled = false;
      if (res && res.error === 'unseen') {
        _ask('all', null, { texts: res.unseen || 0, agents: res.agents || 0 });
      }
    }).catch(err => {
      console.error('bg dismiss-finished error:', err);
      btn.disabled = false;
    });
  }

  /** Ask the hub to dismiss the row of task *tid* as ended *seq*: one that
   *  has ended again since is left (a hub older than this ignores it). */
  function _sendDismissRow(tid, seq, confirmed) {
    const btn = elBgBody.querySelector('.bg-dismiss-btn' + _sel('data-bg-dismiss', tid));
    if (btn) btn.disabled = true;
    const body = { task_id: tid, seq, rid: _rid() };
    if (_hubKeepsSeen) body.confirmed = confirmed;
    // The hub's answer is the row going, from every tab on the session.
    Util.postJSON('/api/bg/dismiss', body).then(res => {
      if (res && res.error === 'unseen') {
        if (btn) btn.disabled = false;
        _ask('row', tid, { texts: res.unseen || 0, agents: res.agents || 0 });
      } else if (!res || !res.ok) {
        if (btn) btn.disabled = false;
      }
    }).catch(err => {
      console.error('bg dismiss error:', err);
      if (btn) btn.disabled = false;
    });
  }

  function _rowDismissHtml(tid) {
    return `<button class="bg-dismiss-btn" data-bg-dismiss="${_esc(tid)}"`
      + ' title="Dismiss: take this finished agent and what it said off the panel, in every tab">\u2715</button>';
  }

  /** Give the row's ✕ its click; returns it. */
  function _wireRowDismiss(tid) {
    const btn = elBgBody.querySelector('.bg-dismiss-btn' + _sel('data-bg-dismiss', tid));
    if (btn) {
      btn.addEventListener('click', (e) => {
        // The row itself opens what the agent said; dismissing is not that.
        e.stopPropagation();
        _dismissRow(tid);
      });
    }
    return btn;
  }

  // ----- What an agent said, in its row -----------------------------------------

  /** The row drawn for the agent that tool use *key* started, or null. */
  function _taskOfAgent(key) {
    return _lastBgTasks.find(t => t.tool_use_id === key) || null;
  }

  /** The texts the list of *rec*'s row shows: loaded on asking, or all the
   *  hub sent. */
  function _listed(rec) {
    return rec.pager ? rec.pager.items : (rec.items || []);
  }

  /** Write a new text into its agent's row, *gone* of the oldest dropped:
   *  the latest under the row, and, *added*, appended to the list of all of
   *  them when that is open.  An agent's row has its line and its list from
   *  the start (_renderBg), so its first text only makes the row open its
   *  list: a tab attaching to many agents, a text each, rebuilds nothing. */
  function _patchAgentText(key, rec, gone, added) {
    const t = _taskOfAgent(key);
    if (!t) return;                         // no row for it now
    rec.shown = true;
    const tid = t.task_id || '';
    const said = elBgBody.querySelector('.panel-item-said' + _sel('data-bg-said', tid));
    _canOpen(tid);
    _fillSaid(said, rec);
    const log = elBgBody.querySelector('.agent-log' + _sel('data-agent-log', tid));
    if (!log || !log.dataset.filled || !added || (rec.pager && !rec.pager.loaded)) return;
    // Followed to its end if the reader was there.
    const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
    for (let i = 0; i < gone; i++) {
      const oldest = log.querySelector('.agent-said-item');
      if (oldest) { _unobserve(oldest); oldest.remove(); }
    }
    _setLogHead(log, rec);
    const items = _listed(rec);
    log.insertAdjacentHTML('beforeend', _logItemHtml(items[items.length - 1]));
    _observe(log.lastElementChild);
    if (atEnd) log.scrollTop = log.scrollHeight;
  }

  /** Make the row of task *tid* one that opens, with its caret, if it is
   *  not yet: an agent's row that has just said its first. */
  function _canOpen(tid) {
    const row = elBgBody.querySelector('.panel-item' + _sel('data-bg-id', tid));
    if (!row || row.classList.contains('expandable')) return;
    row.classList.add('expandable');
    row.insertAdjacentHTML('beforeend', '<span class="item-caret">\u25B6</span>');
  }

  /** The latest of an agent's texts, under its row; "…" if cut.  Seen, if
   *  the line is on screen in a tab in sight: a new latest replaces the
   *  last in place, where the observer says nothing. */
  function _fillSaid(el, rec) {
    if (!el) return;
    const item = rec.last;
    _setText(el, item ? item.text + (item.cut > 0 ? '\u2026' : '') : '');
    if (_inSight.has(el)) _noteSeen(el);
  }

  /** The head of an agent's list: how to load earlier texts, or that a
   *  hub without the store no longer keeps them. */
  function _setLogHead(log, rec) {
    const head = log.querySelector('.agent-log-head');
    if (!head) return;
    const p = rec.pager;
    let html = '';
    if (p) {
      const earlier = Math.max(0, rec.count - p.items.length);
      if (p.failed) {
        html = '<button type="button" class="agent-earlier">could not load what it said'
          + ' \u2014 try again</button>';
      } else if (p.loading && !p.items.length) {
        html = 'loading\u2026';
      } else if (p.more) {
        html = `<button type="button" class="agent-earlier">load earlier`
          + `${earlier ? ` (${earlier.toLocaleString('en-US')} more)` : ''}</button>`;
      }
    } else if (rec.dropped > 0) {
      html = _esc(`${_plural(rec.dropped, 'earlier message')} not kept`);
    }
    _setHTML(head, html);
  }

  function _logItemHtml(item) {
    const steps = item.tools > 0
      ? `<div class="agent-steps">· ${_plural(item.tools, 'tool call')}</div>`
      : '';
    // The rest of a text cut short: read on asking, from a hub that keeps
    // it; one that does not kept no more.
    const cut = item.cut > 0
      ? (_hubLoadsTexts
         ? `<button type="button" class="agent-rest" data-n="${item.n}">show the rest`
           + ` (${item.cut.toLocaleString('en-US')} more characters)</button>`
         : `<div class="agent-cut">\u2026 ${item.cut.toLocaleString('en-US')} more characters not kept</div>`)
      : '';
    const k = typeof item.k === 'number' ? ` data-k="${item.k}"` : '';
    return `<div class="agent-said-item" data-n="${item.n}"${k}>${steps}`
      + `<div class="agent-said">${_esc(item.text)}</div>${cut}</div>`;
  }

  /** Draw what an agent has said into its list, *log*, keeping the reader's
   *  place: *at* 'end' scrolls to the newest, 'kept' keeps the distance
   *  from the end (earlier texts came in above), else stays put.  The items
   *  drawn are watched for being on screen. */
  function _fillLog(log, rec, at) {
    if (!log) return;
    const fromEnd = log.scrollHeight - log.scrollTop;
    log.querySelectorAll('.agent-said-item').forEach(_unobserve);
    log.innerHTML = '<div class="agent-log-head"></div>' + _listed(rec).map(_logItemHtml).join('');
    _setLogHead(log, rec);
    log.dataset.filled = '1';
    if (at === 'end') log.scrollTop = log.scrollHeight;
    else if (at === 'kept') log.scrollTop = log.scrollHeight - fromEnd;
    log.querySelectorAll('.agent-said-item').forEach(_observe);
  }

  /** Open the list of the agent *key*, *log*: from a hub with the store,
   *  its newest page is loaded now, and earlier ones on asking.  *place*:
   *  where its reader was in it before the panel was drawn again --
   *  {fromEnd}, or none for at its end. */
  function _openLog(key, rec, log, place) {
    if (_hubLoadsTexts && !rec.pager) {
      rec.pager = new Util.TextPager('agent', key,
                                     (p, how, got) => _onPage(key, p, how, got));
      rec.pager.loadNewest();
    }
    _fillLog(log, rec, 'end');
    if (place && log) log.scrollTop = log.scrollHeight - place.fromEnd;
  }

  /** Close the list *log*: what it loaded goes. */
  function _closeLog(rec, log) {
    if (log) {
      log.querySelectorAll('.agent-said-item').forEach(_unobserve);
      log.innerHTML = '';
      delete log.dataset.filled;
    }
    if (rec) rec.pager = null;
  }

  /** A page, or a whole text (*got*, its answer), came for the list of the
   *  agent *key*. */
  function _onPage(key, pager, how, got) {
    const rec = _agentTexts.get(key);
    if (!rec || rec.pager !== pager) return;
    const t = _taskOfAgent(key);
    const log = t && elBgBody.querySelector('.agent-log' + _sel('data-agent-log', t.task_id || ''));
    if (!log || !log.dataset.filled) return;
    if (how === 'whole') {
      // In place of its start, the reader kept at the end if there.
      const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
      const item = pager.items.find(i => i.n === got.n);
      const el = log.querySelector('.agent-said-item' + _sel('data-n', String(got.n)));
      if (!item || !el) return;
      _unobserve(el);
      el.outerHTML = _logItemHtml(item);
      _observe(log.querySelector('.agent-said-item' + _sel('data-n', String(got.n))));
      if (atEnd) log.scrollTop = log.scrollHeight;
      return;
    }
    _fillLog(log, rec, how === 'newest' ? 'end' : how === 'earlier' ? 'kept' : null);
  }

  /** A click in an open list: "load earlier", "try again", "show the rest". */
  function _onLogClick(e) {
    const btn = e.target.closest && e.target.closest('.agent-earlier, .agent-rest');
    if (!btn) return;
    const log = btn.closest('.agent-log');
    const rec = log && _agentTexts.get(log.dataset.agent);
    if (!rec || !rec.pager) return;
    if (btn.classList.contains('agent-rest')) {
      btn.disabled = true;
      rec.pager.loadWhole(Number(btn.dataset.n));
    } else if (rec.pager.items.length && rec.pager.loaded) {
      rec.pager.loadEarlier();
    } else {
      rec.pager.loadNewest();
    }
    _setLogHead(log, rec);
  }

  function _renderBg(tasks) {
    _lastBgTasks = tasks;
    const running = tasks.filter(t => t.status === 'running');
    _setText(elBgCount, String(running.length));
    elBgCount.classList.toggle('active', running.length > 0);
    _offerDismissAll(running.length < tasks.length);
    // What an agent said is kept while the panel shows its row -- from the
    // first time it does: a text can come before the panels with its row.
    const rowsOf = new Set(tasks.map(t => t.tool_use_id).filter(Boolean));
    for (const [key, rec] of [..._agentTexts]) {
      if (rowsOf.has(key)) rec.shown = true;
      else if (rec.shown) _agentTexts.delete(key);
    }

    if (tasks.length === 0) {
      _expandedBg.clear();
      _bgCommands.clear();
      if (_seenObserver) _seenObserver.disconnect();
      _inSight.clear();
      _setHTML(elBgBody, '<div class="panel-empty">No background tasks</div>');
      _lastBgSig = '';
      return;
    }

    // Drop expanded ids for tasks that have disappeared.
    const liveIds = new Set(tasks.map(t => t.task_id || ''));
    for (const id of [..._expandedBg]) {
      if (!liveIds.has(id)) {
        _expandedBg.delete(id);
        _bgCommands.delete(id);
      }
    }

    // Skip rebuilding when the task set/commands are unchanged — status_update
    // fires many times per second and an innerHTML rebuild wipes any text the
    // user is selecting inside an expanded command.  (Expand/collapse toggles
    // the DOM directly, so it doesn't depend on a re-render.)  Expansion state
    // is deliberately excluded from the signature: after a click we've already
    // updated the DOM, and keeping the sig stable prevents a needless rebuild.
    // The stall and kill notes are part of the signature: they change on a
    // running row without the task set changing, rarely, and a row that
    // silently stopped updating is the bug this whole feature exists for.
    // What a task is doing is not: it changes at every step of an agent, so
    // it is written into its line in place (_patchBgActivity).  Nor what an
    // agent says, written in place too (_patchAgentText), which rebuilds the
    // panel itself when a row needs a line and a list it was drawn without.
    // A row's seq is in it too: a task that started and ended again between
    // two updates is another ending, and what a dismissal names (its seq)
    // must be the one drawn.  How many of its texts are unseen is not: it
    // decides only what a click does, read when clicked.
    const sig = tasks.map(t =>
      `${t.task_id || ''}:${t.status || ''}:${(t.command || '').length}`
      + `:${t.stall_note || ''}:${t.kill_note || ''}:${t.stop_with || ''}`
      + `:${t.kept ? 1 : 0}:${t.seq ?? ''}`
    ).join('|');
    if (sig === _lastBgSig) {
      _patchBgActivity(tasks);
      return;
    }
    _lastBgSig = sig;

    let html = '';
    for (const t of tasks) {
      const isRunning = t.status === 'running';
      const ICONS = { running: '\u25B6', error: '\u2717', stopped: '\u25FC',
                      complete: '\u2713' };
      const cls = ICONS[t.status] ? t.status : 'complete';
      const icon = ICONS[cls];
      const name = t.name || t.command || '(unnamed)';
      const dur = _ranFor(t);
      const tid = t.task_id || '';
      const cmd = t.command || '';
      const said = _agentTexts.has(t.tool_use_id);
      const expandable = !!cmd || said;
      const open = expandable && _expandedBg.has(tid);

      // What we observed, never what it means: "no output or CPU for 20m" is
      // checkable by the reader, where "hung" is a conclusion we cannot prove
      // for a task that may be blocked on something about to arrive.
      const note = t.kill_note || t.stall_note || '';
      const itemCls = cls
        + (expandable ? ' expandable' : '')
        + (open ? ' expanded' : '')
        + (t.stalled ? ' stalled' : '');
      const caret = expandable
        ? `<span class="item-caret">${open ? '\u25BC' : '\u25B6'}</span>`
        : '';
      const noteHtml = note
        ? `<span class="item-note">${_esc(note)}</span>` : '';
      // A process we identified is killed; anything else -- a background
      // agent has no process of its own -- the CLI is asked to stop.  While
      // the CLI's stop is under way it is not asked again; a process found
      // meanwhile can still be killed.
      const killTitle = t.stop_with === 'process'
        ? "Kill this task's process tree"
        : 'Have Claude Code stop this task';
      const killHtml = (isRunning
                        && (t.kill_note !== 'stopping' || t.stop_with === 'process'))
        ? `<button class="bg-kill-btn" data-bg-kill="${_esc(tid)}"
                   data-bg-kill-name="${_esc(name)}"
                   title="${_esc(killTitle)}">\u2715</button>`
        : '';
      // A finished agent's row the hub keeps for what it said, until the
      // user is done with it: for the session, so every tab drops it.  Its
      // question, while one is asked about it.
      const asked = _asking && _asking.what === 'row' && _asking.tid === tid;
      const dismissHtml = (!isRunning && t.kept)
        ? (asked ? _rowQuestionHtml(tid) : _rowDismissHtml(tid))
        : '';

      html += `<div class="panel-item ${itemCls}" data-bg-id="${_esc(tid)}"
                    title="${_esc(t.summary || t.task_type || '')}">
        <span class="item-icon">${icon}</span>
        <span class="item-name">${_esc(name)}</span>
        ${noteHtml}
        <span class="item-time">${_esc(dur)}</span>
        ${killHtml}
        ${dismissHtml}
        ${caret}
      </div>`;
      // What it is doing, in the CLI's words, on a line of its own under the
      // name: a background agent's steps are shown nowhere else, and what a
      // quiet task was last doing is the useful half of its stall note.
      if (isRunning) {
        html += `<div class="panel-item-activity" data-bg-activity="${_esc(tid)}"></div>`;
      }
      // What a background agent last said, under that, running or ended;
      // everything it has said is in its detail -- the latest at its end, so
      // the line is hidden while the detail is open, not shown twice.
      // An agent's row has them from the start, empty and hidden until it
      // says something: its first text then fills them in place.
      const agent = !!t.tool_use_id;
      const agentAttr = agent ? ` data-agent="${_esc(t.tool_use_id)}"` : '';
      if (agent) {
        html += `<div class="panel-item-said" data-bg-said="${_esc(tid)}"${agentAttr}`
          + `${open ? ' hidden' : ''}></div>`;
      }
      if (cmd || agent) {
        const whole = open ? _bgCommands.get(tid) : null;
        html += `<div class="panel-item-detail${open ? ' open' : ''}" data-bg-detail="${_esc(tid)}">`
          + (cmd ? `<pre>${_esc(typeof whole === 'string' ? whole
                                : _shownCommand(t, open ? 'loading…' : ''))}</pre>` : '')
          + (agent ? `<div class="agent-log" data-agent-log="${_esc(tid)}"${agentAttr}></div>` : '')
          + '</div>';
      }
    }
    // Where the reader of each open list was, kept through the rebuild.
    const places = {};
    elBgBody.querySelectorAll('.agent-log[data-filled]').forEach(log => {
      if (log.scrollTop + log.clientHeight < log.scrollHeight - 4) {
        places[log.dataset.agentLog] = { fromEnd: log.scrollHeight - log.scrollTop };
      }
    });
    if (_seenObserver) _seenObserver.disconnect();
    _inSight.clear();
    elBgBody.innerHTML = html;
    _patchBgActivity(tasks);
    for (const t of tasks) {
      const rec = _agentTexts.get(t.tool_use_id);
      if (!rec) continue;
      const tid = t.task_id || '';
      const line = elBgBody.querySelector('.panel-item-said' + _sel('data-bg-said', tid));
      _fillSaid(line, rec);
      _observe(line);
      if (_expandedBg.has(tid)) {
        _openLog(t.tool_use_id, rec,
                 elBgBody.querySelector('.agent-log' + _sel('data-agent-log', tid)),
                 places[tid]);
      }
    }
    if (_asking && _asking.what === 'row') {
      if (_questionEl()) { _wireRowQuestion(_asking.tid); _refreshQuestion(); }
      else _stopAsking(false);
    }

    elBgBody.querySelectorAll('.bg-kill-btn[data-bg-kill]').forEach(btn => {
      btn.addEventListener('click', (e) => {
        // The row itself toggles the command detail; killing is not that.
        e.stopPropagation();
        const bid = btn.dataset.bgKill;
        if (!bid) return;
        // Its result is lost with it, and the button is easy to hit unseen
        // (it shows only on hover, and a tap is both).
        if (!window.confirm(`Stop the background task "${btn.dataset.bgKillName || bid}"? `
                            + 'Whatever it has not reported yet is lost.')) return;
        btn.disabled = true;
        fetch('/api/bg/kill', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({task_id: bid, rid: _rid()}),
        }).catch(err => {
          console.error('bg kill error:', err);
          btn.disabled = false;
        });
      });
    });

    elBgBody.querySelectorAll('.bg-dismiss-btn[data-bg-dismiss]').forEach(btn => {
      _wireRowDismiss(btn.dataset.bgDismiss);
    });

    elBgBody.querySelectorAll('.panel-item[data-bg-id]').forEach(el => {
      el.addEventListener('click', () => {
        const bid = el.dataset.bgId;
        if (!bid) return;
        const detail = elBgBody.querySelector(
          '.panel-item-detail' + _sel('data-bg-detail', bid)
        );
        if (!detail || !el.classList.contains('expandable')) return;  // nothing to show
        const nowOpen = !detail.classList.contains('open');
        detail.classList.toggle('open', nowOpen);
        el.classList.toggle('expanded', nowOpen);
        const caret = el.querySelector('.item-caret');
        if (caret) caret.textContent = nowOpen ? '\u25BC' : '\u25B6';
        const task = _lastBgTasks.find(t => (t.task_id || '') === bid);
        if (nowOpen) {
          _expandedBg.add(bid);
          if (task) _readBgCommand(task);
        } else {
          _expandedBg.delete(bid);
          // A whole command read for it goes; what the row came with stays.
          if (_bgCommands.delete(bid) && task) {
            const pre = detail.querySelector('pre');
            if (pre) pre.textContent = _shownCommand(task, '');
          }
        }
        // Its latest text is the list's last: one or the other.
        const saidEl = elBgBody.querySelector('.panel-item-said' + _sel('data-bg-said', bid));
        if (saidEl) saidEl.hidden = nowOpen;
        // What the agent has said, drawn now that it is read.
        const log = detail.querySelector('.agent-log');
        const rec = task && _agentTexts.get(task.tool_use_id);
        if (nowOpen && log && rec) _openLog(task.tool_use_id, rec, log);
        else _closeLog(rec, log);
      });
    });
  }

  /** Write each running task's activity into its line, where it differs:
   * the line stays empty, and hidden, until the task says what it is doing. */
  function _patchBgActivity(tasks) {
    for (const t of tasks) {
      if (t.status !== 'running') continue;
      const tid = t.task_id || '';
      const el = elBgBody.querySelector(
        '.panel-item-activity' + _sel('data-bg-activity', tid)
      );
      if (!el) continue;
      const text = t.activity || '';
      _setText(el, text);
      if (el.title !== text) el.title = text;
    }
  }

  // ----- Pending prompt queue panel -----

  let _editingIndex = -1;         // index being edited, or -1
  let _editingOriginalText = '';  // original text for matching after queue shifts
  let _lastQueueSig = null;       // signature of last-rendered queue
  // After an optimistic save, we've shown the new text but the server hasn't
  // confirmed yet.  Until it does, incoming queues that still carry the OLD
  // text are stale and must be ignored — otherwise a status_update that beats
  // the server's queue_update broadcast rebuilds the panel with the old text,
  // making the edit visibly "revert".  {oldText, newText} or null.
  let _pendingEdit = null;
  let _pendingEditTimer = null;

  /** Arm the pending-edit guard until the server confirms (or times out). */
  function _setPendingEdit(oldText, newText) {
    _pendingEdit = { oldText, newText };
    if (_pendingEditTimer) clearTimeout(_pendingEditTimer);
    // Safety net: if the server never confirms (dropped broadcast, failed
    // request), don't block queue renders forever.
    _pendingEditTimer = setTimeout(() => { _pendingEdit = null; }, 5000);
  }

  function _clearPendingEdit() {
    _pendingEdit = null;
    if (_pendingEditTimer) { clearTimeout(_pendingEditTimer); _pendingEditTimer = null; }
  }

  /** Hash the queue + busy-state into a tiny signature for change detection. */
  function _queueSignature(queue) {
    // Include busy because the first item's send-button enabled state
    // depends on it.
    return _busy + '|' + queue.map(q => q.index + ':' + (q.text || '')).join('\u0001');
  }

  function _renderQueue(queue) {
    const n = queue.length;
    _setText(elQueueCount, String(n));
    elQueueCount.classList.toggle('active', n > 0);

    // Pending optimistic edit: hold back renders that still show the old text
    // (the server hasn't caught up yet) so the edit doesn't visibly revert.
    if (_pendingEdit) {
      if (queue.some(q => q.text === _pendingEdit.newText)) {
        _clearPendingEdit();       // server confirmed — proceed to render
      } else if (queue.some(q => q.text === _pendingEdit.oldText)) {
        return;                    // stale queue — ignore to avoid flicker
      } else {
        _clearPendingEdit();       // item gone (sent/deleted) — render normally
      }
    }

    // Bail out early when nothing has actually changed.  Re-running
    // innerHTML wipes the user's text selection mid-copy — annoying
    // because panels.update() fires on every status_update broadcast,
    // which is many times per second while a turn is running.
    const sig = _queueSignature(queue);
    if (sig === _lastQueueSig && _editingIndex < 0) {
      return;
    }
    _lastQueueSig = sig;

    // If the user is editing an item, check whether it's still in the queue.
    if (_editingIndex >= 0) {
      const newIdx = queue.findIndex(q => q.text === _editingOriginalText);
      if (newIdx < 0) {
        // The item was sent or deleted — close the editor.
        _editingIndex = -1;
        _editingOriginalText = '';
        // Clear server-side editing lock too.
        fetch('/api/queue/editing', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({index: null}),
        }).catch(() => {});
        // Flash a notice so the user knows why the editor closed.
        const item = elQueueBody.querySelector('.queue-item-editing');
        if (item) {
          item.innerHTML = '<div class="queue-sent-notice">Prompt was already sent</div>';
          setTimeout(() => _renderQueue(queue), 1500);
          return;
        }
      } else {
        // Still in queue — update tracked index in case it shifted.
        _editingIndex = newIdx;
        return;  // don't clobber the editor DOM
      }
    }

    // Show/hide the entire panel section based on whether there are items.
    elQueueSection.classList.toggle('hidden', n === 0);

    if (n === 0) {
      elQueueBody.innerHTML = '';
      return;
    }

    // Render in queue order (first-in at top, next to execute).
    let html = '';
    for (let i = 0; i < n; i++) {
      const item = queue[i];
      const text = item.text || '';
      const sendDisabled = _busy && i === 0;
      const disabledAttr = sendDisabled ? ' disabled' : '';
      const disabledCls = sendDisabled ? ' disabled' : '';
      const sendTitle = sendDisabled ? 'Will send after current turn' : 'Send now';
      html += `<div class="queue-item" data-index="${item.index}">
        <div class="queue-item-text" title="${_esc(text)}">${_esc(text)}</div>
        <div class="queue-item-actions">
          <button class="queue-send-btn${disabledCls}" data-index="${item.index}" title="${sendTitle}"${disabledAttr}>\u25B6</button>
          <button class="queue-edit-btn" data-index="${item.index}" title="Edit">\u270E</button>
          <button class="queue-delete-btn" data-index="${item.index}" title="Delete">\u2715</button>
        </div>
      </div>`;
    }
    // Merge button (only when 2+ items).
    if (n >= 2) {
      html += `<div class="queue-merge-row">
        <button class="queue-merge-btn" title="Combine all prompts into one">Merge all</button>
      </div>`;
    }

    elQueueBody.innerHTML = html;

    // Bind merge button.
    const mergeBtn = elQueueBody.querySelector('.queue-merge-btn');
    if (mergeBtn) {
      mergeBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        _mergeQueue();
      });
    }

    // Bind send buttons.
    elQueueBody.querySelectorAll('.queue-send-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        _sendQueueItem(parseInt(btn.dataset.index));
      });
    });

    // Bind delete buttons.
    elQueueBody.querySelectorAll('.queue-delete-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        _deleteQueueItem(parseInt(btn.dataset.index));
      });
    });

    // Bind edit buttons.
    elQueueBody.querySelectorAll('.queue-edit-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        _startEditQueueItem(parseInt(btn.dataset.index));
      });
    });
  }

  async function _mergeQueue() {
    try {
      const resp = await fetch('/api/queue/merge', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({rid: _rid()}),
      });
      const result = await resp.json();
      if (!result.ok) console.warn('queue merge failed:', result.error);
    } catch (err) {
      console.error('queue merge error:', err);
    }
  }

  async function _sendQueueItem(index) {
    try {
      const resp = await fetch('/api/queue/send', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({index, rid: _rid()}),
      });
      const result = await resp.json();
      if (!result.ok) console.warn('queue send failed:', result.error);
    } catch (err) {
      console.error('queue send error:', err);
    }
  }

  async function _deleteQueueItem(index) {
    try {
      const resp = await fetch('/api/queue/delete', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({index, rid: _rid()}),
      });
      const result = await resp.json();
      if (!result.ok) console.warn('queue delete failed:', result.error);
    } catch (err) {
      console.error('queue delete error:', err);
    }
  }

  function _exitEditing(notifyServer = true) {
    _editingIndex = -1;
    _editingOriginalText = '';
    if (notifyServer) {
      // Tell the server we're done editing so it can send the prompt.
      fetch('/api/queue/editing', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({index: null, rid: _rid()}),
      }).catch(() => {});
    }
  }

  function _notifyEditingStart(index) {
    fetch('/api/queue/editing', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({index, rid: _rid()}),
    }).catch(() => {});
  }

  function _startEditQueueItem(index) {
    const item = elQueueBody.querySelector(`.queue-item[data-index="${index}"]`);
    if (!item) return;
    const textEl = item.querySelector('.queue-item-text');
    // Find the full text from the title attribute.
    const fullText = textEl.title || textEl.textContent;

    _editingIndex = index;
    _editingOriginalText = fullText;
    item.classList.add('queue-item-editing');
    _notifyEditingStart(index);

    // Replace with a textarea + save/cancel.
    const original = item.innerHTML;
    item.innerHTML = `
      <textarea class="queue-edit-textarea" rows="3">${_esc(fullText)}</textarea>
      <div class="queue-edit-controls">
        <button class="queue-save-btn" title="Save">\u2713</button>
        <button class="queue-cancel-btn" title="Cancel">\u2715</button>
      </div>`;

    const textarea = item.querySelector('.queue-edit-textarea');
    textarea.focus();
    textarea.setSelectionRange(textarea.value.length, textarea.value.length);

    item.querySelector('.queue-save-btn').addEventListener('click', () => {
      const newText = textarea.value.trim();
      if (!newText) { _exitEditing(); return; }
      const currentIndex = _editingIndex;
      // Close editor and show the new text immediately (optimistic).
      // Don't notify server here — /api/queue/edit handles the lock.
      _exitEditing(false);
      // Guard the optimistic text against stale queue broadcasts (which would
      // otherwise revert the edit) until the server confirms the new text.
      _setPendingEdit(fullText, newText);
      item.classList.remove('queue-item-editing');
      const textEl = document.createElement('div');
      textEl.className = 'queue-item-text';
      textEl.title = newText;
      textEl.textContent = newText;
      item.innerHTML = '';
      item.style.flexWrap = 'wrap';
      item.appendChild(textEl);

      // This optimistic DOM has no action buttons — they're restored by the
      // full re-render triggered by the server's queue_update broadcast.  But
      // _renderQueue short-circuits when the queue signature is unchanged
      // (e.g. saving without altering the text), which would leave this item
      // permanently button-less.  Invalidate the cached signature so the next
      // render always rebuilds and brings the buttons back.
      _lastQueueSig = null;

      // Animated dots indicator while the edit API call is in flight.
      const indicator = document.createElement('div');
      indicator.className = 'queue-saving-indicator';
      indicator.textContent = '.';
      item.appendChild(indicator);
      let dotCount = 1;
      const dotInterval = setInterval(() => {
        if (!indicator.isConnected) { clearInterval(dotInterval); return; }
        dotCount = (dotCount % 3) + 1;
        indicator.textContent = '.'.repeat(dotCount);
      }, 350);

      // Fire API call in the background — server broadcast will re-render.
      fetch('/api/queue/edit', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({index: currentIndex, text: newText, rid: _rid()}),
      }).catch(err => {
        console.error('queue edit error:', err);
      }).finally(() => {
        clearInterval(dotInterval);
        if (indicator.isConnected) indicator.remove();
      });
    });

    item.querySelector('.queue-cancel-btn').addEventListener('click', () => {
      _exitEditing();
      item.innerHTML = original;
      item.classList.remove('queue-item-editing');
      // Re-bind the buttons since we replaced innerHTML.
      _rebindQueueItem(item, index);
    });

    // Save on Enter (without Shift).
    textarea.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        item.querySelector('.queue-save-btn').click();
      }
      if (e.key === 'Escape') {
        item.querySelector('.queue-cancel-btn').click();
      }
    });
  }

  function _rebindQueueItem(item, index) {
    const sendBtn = item.querySelector('.queue-send-btn');
    const editBtn = item.querySelector('.queue-edit-btn');
    const deleteBtn = item.querySelector('.queue-delete-btn');
    if (sendBtn) {
      sendBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        _sendQueueItem(index);
      });
    }
    if (editBtn) {
      editBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        _startEditQueueItem(index);
      });
    }
    if (deleteBtn) {
      deleteBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        _deleteQueueItem(index);
      });
    }
  }

  // ----- Todos panel -----

  let _lastTodosSig = null;

  function _renderTodos(todos) {
    const pending = todos.filter(t => t.status !== 'completed');
    _setText(elTodosCount, String(todos.length));
    elTodosCount.classList.toggle('active', pending.length > 0);

    // Bail out when the plan is unchanged.  This panel used to rebuild its
    // entire innerHTML (plus a querySelector and a fresh listener) on *every*
    // status_update — i.e. every 2s forever, on a session doing nothing —
    // which was the single largest source of idle repaint work in the tab.
    const sig = todos.map(t =>
      `${t.status || 'pending'}:${t.content || ''}`
    ).join('|');
    if (sig === _lastTodosSig) return;
    _lastTodosSig = sig;

    if (todos.length === 0) {
      _setHTML(elTodosBody, '<div class="panel-empty">No plan yet</div>');
      return;
    }

    let html = '';
    for (const t of todos) {
      const status = t.status || 'pending';
      let mark;
      if (status === 'completed') mark = '\u2713';       // ✓
      else if (status === 'in_progress') mark = '\u25B6'; // ▶
      else mark = '\u2022';                               // •

      html += `<div class="todo-item ${status}">
        <span class="todo-check">${mark}</span>
        <span class="todo-text">${_esc(t.content || '')}</span>
      </div>`;
    }

    // Show "Clear done" button when any items are completed.
    const done = todos.length - pending.length;
    if (done > 0) {
      html += `<div class="todo-clear-row">
        <button class="todo-clear-btn" title="Clear completed items">Clear done</button>
      </div>`;
    }

    elTodosBody.innerHTML = html;

    const clearBtn = elTodosBody.querySelector('.todo-clear-btn');
    if (clearBtn) {
      clearBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        _clearTodos();
      });
    }
  }

  async function _clearTodos() {
    try {
      const resp = await fetch('/api/todos/clear', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
      });
      const result = await resp.json();
      if (!result.ok) console.warn('todo clear failed:', result.error);
    } catch (err) {
      console.error('todo clear error:', err);
    }
  }

  // ----- Helpers -----

  // Any value: one that is not a string must not take the panels down.
  function _esc(s) {
    if (!s) return '';
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function setBusy(busy) {
    busy = !!busy;
    // Called on every status_update.  Queue items are always rendered with the
    // current `_busy`, so when the flag hasn't changed there is nothing to
    // reconcile and the DOM query below is pure waste.
    if (busy === _busy) return;
    _busy = busy;
    // Update send-button state on existing queue items.
    elQueueBody.querySelectorAll('.queue-send-btn').forEach((btn, i) => {
      btn.disabled = _busy && i === 0;
      btn.classList.toggle('disabled', _busy && i === 0);
    });
  }

  /** What the panels hold of what their open rows read from the hub: how
   *  many tool details, and whole background commands (read, or being
   *  read).  A closed row holds none. */
  function held() {
    return { toolDetails: _toolDetails.size, bgCommands: _bgCommands.size };
  }

  return { init, update, updateQueue, setBusy, agentTexts, agentText,
           agentDismissed, hubHears, held };
})();
