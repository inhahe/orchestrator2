/* panels.js — Sidebar panel rendering
 *
 * Renders the four sidebar panels: Tools, Background Tasks, Pending Queue,
 * and Todos.
 * Updated whenever a panel_update or status_update arrives via WebSocket.
 */

const Panels = (() => {
  let elToolsBody, elToolsCount;
  let elBgBody, elBgCount;
  // Beside the background panel's count: dismisses every finished row, once
  // asked twice (_makeDismissAll).  The control, its first button, and the
  // question that takes the button's place.
  let elBgDismissAll = null, elBgDismissAllBtn = null, elBgDismissAllAsk = null;
  // Whether the hub can take that ('dismiss-finished' in what it hears).
  let _hubDismissesAll = false;
  // While the question is asked: the finished rows it counted, as
  // _rowsSig says them; null otherwise.
  let _dismissAllArmed = null;
  let elQueueSection, elQueueBody, elQueueCount;
  let elTodosBody, elTodosCount;
  let _busy = false;

  /** Read the current runtime ID from the page URL (?rid=...). */
  function _rid() {
    try { return new URL(location.href).searchParams.get('rid') || ''; }
    catch (_) { return ''; }
  }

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
   *  once only if 'dismiss-finished' is among them. */
  function hubHears(list) {
    _hubDismissesAll = Array.isArray(list) && list.includes('dismiss-finished');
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
  let _lastToolsSig = null;

  function _renderTools(tools) {
    const running = tools.filter(t => t.status === 'running');

    _setText(elToolsCount, String(running.length));
    elToolsCount.classList.toggle('active', running.length > 0);

    if (tools.length === 0) {
      _expandedTools.clear();
      _setHTML(elToolsBody, '<div class="panel-empty">No active tools</div>');
      _lastToolsSig = '';
      return;
    }

    // Drop expanded ids for tools that have disappeared.
    const liveIds = new Set(tools.map(t => t.tool_use_id || ''));
    for (const id of [..._expandedTools]) {
      if (!liveIds.has(id)) _expandedTools.delete(id);
    }

    // Skip rebuilding when nothing material changed (see _renderBg for the
    // rationale — avoids clobbering a selection inside an expanded detail).
    const sig = tools.map(t =>
      `${t.tool_use_id || ''}:${t.status || ''}`
    ).join('|');
    if (sig === _lastToolsSig) return;
    _lastToolsSig = sig;

    let html = '';
    for (const t of tools) {
      const statusCls = t.status || 'running';
      const icon = statusCls === 'running' ? '\u25B6' :
                   statusCls === 'error' ? '\u2717' : '\u2713';
      const name = t.name || '?';
      const summary = _toolSummary(t);
      const dur = _ranFor(t);
      const tid = t.tool_use_id || '';
      const detail = _toolDetail(t);
      const expandable = !!detail;
      const open = expandable && _expandedTools.has(tid);

      const itemCls = statusCls
        + (expandable ? ' expandable' : '')
        + (open ? ' expanded' : '');
      const caret = expandable
        ? `<span class="item-caret">${open ? '\u25BC' : '\u25B6'}</span>`
        : '';

      html += `<div class="panel-item ${itemCls}" data-tool-id="${_esc(tid)}"
                    title="${_esc(JSON.stringify(t.input || {}).substring(0, 200))}">
        <span class="item-icon">${icon}</span>
        <span class="item-name">${_esc(name)} ${_esc(summary)}</span>
        <span class="item-time">${_esc(dur)}</span>
        ${caret}
      </div>`;
      if (expandable) {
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
        if (nowOpen) _expandedTools.add(tid);
        else _expandedTools.delete(tid);
      });
    });
  }

  /** Full inline detail for a tool: the command for Bash, else its input. */
  function _toolDetail(t) {
    const inp = t.input;
    const name = t.name || (t.header && t.header.name) || '';
    if (name === 'Bash' && inp && inp.command) return String(inp.command);
    if (inp && typeof inp === 'object' && Object.keys(inp).length) {
      try { return JSON.stringify(inp, null, 2); } catch (e) { /* fall through */ }
    }
    return _toolSummary(t);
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
  let _lastBgSig = null;
  // The rows last drawn: a background agent's new text is written into its
  // row between status updates.
  let _lastBgTasks = [];

  // What each background agent has said (--bg-agent-messages), by the tool
  // use that started it -- its row's tool_use_id: {items: [{n, text, tools,
  // cut}], dropped}.  The hub keeps a bounded copy and sends it whole when the
  // tab attaches (bg_agent_texts), then each new text (bg_agent_text), with
  // `first`, the oldest text of the agent's it still keeps, and `dropped`,
  // how many went before that; the tab keeps the same.  A text's `n` is never
  // given twice in the session, so a text with an `n` the tab has had is
  // one it has.  Never
  // in the panels snapshot, which comes every few seconds.  An agent's texts
  // outlive its row: one that waits on a job of its own ends, and starts
  // again under the same tool use when the job is done.  A finished row the
  // hub keeps for them (``kept``) goes when the user dismisses it, in every
  // tab (bg_agent_dismissed), and its texts with it.
  const _agentTexts = new Map();
  // Agents whose texts are kept, the agent heard from last kept longest:
  // the hub keeps half as many, so this only bounds a tab left open for days.
  const AGENTS_KEPT = 32;

  /** Take the hub's whole copy, *agents*: on attaching, or {} to drop all. */
  function agentTexts(agents) {
    const keys = Object.keys(agents || {});
    if (!keys.length && !_agentTexts.size) return;
    _agentTexts.clear();
    for (const key of keys) {
      const rec = agents[key];
      if (rec && Array.isArray(rec.items) && rec.items.length) {
        _agentTexts.set(key, { items: rec.items.slice(), dropped: rec.dropped || 0 });
      }
    }
    _lastBgSig = null;          // which rows have texts may have changed
    _renderBg(_lastBgTasks);
  }

  /** Take a background agent's new text, *msg* (a bg_agent_text). */
  function agentText(msg) {
    const key = msg && msg.agent;
    if (!key || typeof msg.text !== 'string' || typeof msg.n !== 'number') return;
    let rec = _agentTexts.get(key);
    const last = rec && rec.items.length ? rec.items[rec.items.length - 1].n : -1;
    // A snapshot sent after this text was said has it already.
    if (msg.n <= last) return;
    if (rec) _agentTexts.delete(key);       // to the end: heard from last
    else rec = { items: [], dropped: 0 };
    _agentTexts.set(key, rec);
    while (_agentTexts.size > AGENTS_KEPT) {
      _agentTexts.delete(_agentTexts.keys().next().value);
    }
    rec.items.push({ n: msg.n, text: msg.text, tools: msg.tools || 0, cut: msg.cut || 0 });
    const first = typeof msg.first === 'number' ? msg.first : 0;
    let gone = 0;
    while (rec.items.length > 1 && rec.items[0].n < first) { rec.items.shift(); gone++; }
    if (typeof msg.dropped === 'number') rec.dropped = msg.dropped;
    _patchAgentText(key, rec, gone);
  }

  /** A finished row is off the panel, and what its agent said with it:
   *  *msg* (a bg_agent_dismissed) names its task and its agent's tool use.
   *  The panels that follow it drop the row; it goes from here at once. */
  function agentDismissed(msg) {
    if (!msg) return;
    if (msg.agent) _agentTexts.delete(msg.agent);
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

  /** Make the control that dismisses every finished row, hidden, just
   *  before the background panel's count: in its title, as the page has
   *  it, where the count stays in line with the other panels'.  Its clicks
   *  are not the title's, which folds the panel.
   *
   *  It asks first, in its own place: its button turns into "Dismiss N
   *  finished? Yes / No", N the rows it would dismiss, and only Yes sends.
   *  Every time, however few: a threshold would be a number to remember
   *  and to guess at, and a timer that took the question back would act
   *  on its own.  So nothing takes it back but the user -- No, Escape, a
   *  click anywhere else -- or the rows it counted changing, as it would
   *  then not be what it said.  No modal: it asks where the user is
   *  looking, and blocks nothing else on the page.  A row's own ✕ does
   *  not ask: it dismisses the one row clicked. */
  function _makeDismissAll() {
    if (!elBgCount || !elBgCount.parentNode) return null;
    const box = document.createElement('span');
    box.className = 'bg-dismiss-all';
    box.hidden = true;
    box.innerHTML = '<button type="button" class="bg-dismiss-all-btn"'
      + ' title="Dismiss every finished task shown here, and what its agent'
      + ' said, in every tab. Running tasks stay.">dismiss finished</button>'
      + '<span class="bg-dismiss-all-ask" hidden><span class="bg-dismiss-all-q"></span>'
      + '<button type="button" class="bg-dismiss-all-yes">Yes</button>'
      + '<button type="button" class="bg-dismiss-all-no">No</button></span>';
    elBgDismissAllBtn = box.querySelector('.bg-dismiss-all-btn');
    elBgDismissAllAsk = box.querySelector('.bg-dismiss-all-ask');
    box.addEventListener('click', (e) => e.stopPropagation());
    elBgDismissAllBtn.addEventListener('click', _armDismissAll);
    box.querySelector('.bg-dismiss-all-yes').addEventListener('click', (e) => {
      // The second click of a double click, which began on the button the
      // question took the place of, is not an answer.
      if (e.detail > 1) return;
      _dismissFinished();
    });
    box.querySelector('.bg-dismiss-all-no').addEventListener('click',
      () => _disarmDismissAll(true));
    elBgCount.parentNode.insertBefore(box, elBgCount);
    return box;
  }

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

  /** Ask whether to dismiss every finished row, in the button's place. */
  function _armDismissAll() {
    const rows = _finishedRows();
    if (!rows.length || !elBgDismissAll) return;
    _dismissAllArmed = _rowsSig(rows);
    _setText(elBgDismissAllAsk.querySelector('.bg-dismiss-all-q'),
             `Dismiss ${rows.length} finished?`);
    const yes = elBgDismissAllAsk.querySelector('.bg-dismiss-all-yes');
    yes.title = `Dismiss ${rows.length === 1 ? 'this finished task' : `these ${rows.length} finished tasks`}`
      + ', and what their agents said, in every tab. Running tasks stay.';
    elBgDismissAllBtn.hidden = true;
    elBgDismissAllAsk.hidden = false;
    // Listened for only while it asks: an idle tab pays nothing for them.
    document.addEventListener('pointerdown', _onPointerWhileAsking, true);
    document.addEventListener('keydown', _onKeyWhileAsking, true);
    // The safe answer has the keyboard.
    elBgDismissAllAsk.querySelector('.bg-dismiss-all-no').focus();
  }

  /** Take the question back, the button in its place; *refocus*: give the
   *  button the keyboard, if the question had it. */
  function _disarmDismissAll(refocus) {
    if (_dismissAllArmed === null) return;
    _dismissAllArmed = null;
    document.removeEventListener('pointerdown', _onPointerWhileAsking, true);
    document.removeEventListener('keydown', _onKeyWhileAsking, true);
    const hadFocus = elBgDismissAllAsk.contains(document.activeElement);
    elBgDismissAllAsk.hidden = true;
    elBgDismissAllBtn.hidden = false;
    if (refocus && hadFocus) elBgDismissAllBtn.focus();
  }

  function _onPointerWhileAsking(e) {
    if (!elBgDismissAll.contains(e.target)) _disarmDismissAll(false);
  }

  function _onKeyWhileAsking(e) {
    if (e.key === 'Escape') _disarmDismissAll(true);
  }

  /** Offer the control while the panel shows a finished row (*any*) and
   *  the hub can take it, and take back a question whose rows are no
   *  longer the ones shown.  Written only when it changes: the ticker
   *  redraws every few seconds. */
  function _offerDismissAll(any) {
    if (!elBgDismissAll) return;
    const hide = !(any && _hubDismissesAll);
    if (hide || (_dismissAllArmed !== null
                 && _rowsSig(_finishedRows()) !== _dismissAllArmed)) {
      _disarmDismissAll(false);
    }
    if (elBgDismissAll.hidden !== hide) elBgDismissAll.hidden = hide;
    if (hide && elBgDismissAllBtn.disabled) elBgDismissAllBtn.disabled = false;
  }

  /** Ask the hub to dismiss the finished rows this tab shows, each by its
   *  task and seq, in one request.  These, not whatever has finished when
   *  the hub gets it: a task that ends meanwhile has a row, and a report,
   *  the user has not seen -- and a question that counted the rows is
   *  taken back when they change, so they are the ones it counted.  The
   *  hub's answer is the rows going, in every tab (bg_agent_dismissed
   *  each); its reply only frees the control. */
  function _dismissFinished() {
    const rows = _finishedRows();
    _disarmDismissAll(true);
    if (!rows.length) return;
    const btn = elBgDismissAllBtn;
    btn.disabled = true;
    fetch('/api/bg/dismiss-finished', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({rows, rid: _rid()}),
    }).then(r => r.json()).then(() => {
      btn.disabled = false;
    }).catch(err => {
      console.error('bg dismiss-finished error:', err);
      btn.disabled = false;
    });
  }

  /** The row drawn for the agent that tool use *key* started, or null. */
  function _taskOfAgent(key) {
    return _lastBgTasks.find(t => t.tool_use_id === key) || null;
  }


  /** Write a new text into its agent's row, *gone* of the oldest dropped:
   *  the latest under the row, and appended to the list of all of them when
   *  that is open.  The first text an agent says rebuilds the panel once,
   *  to give its row the line and the list. */
  function _patchAgentText(key, rec, gone) {
    const t = _taskOfAgent(key);
    if (!t) return;                         // no row for it now
    const tid = t.task_id || '';
    const said = elBgBody.querySelector('.panel-item-said' + _sel('data-bg-said', tid));
    if (!said) {
      _lastBgSig = null;
      _renderBg(_lastBgTasks);
      return;
    }
    _fillSaid(said, rec);
    const log = elBgBody.querySelector('.agent-log' + _sel('data-agent-log', tid));
    if (!log || !log.dataset.filled) return;
    // Followed to its end if the reader was there.
    const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
    for (let i = 0; i < gone; i++) {
      const oldest = log.querySelector('.agent-said-item');
      if (oldest) oldest.remove();
    }
    _setLogHead(log, rec);
    log.insertAdjacentHTML('beforeend', _logItemHtml(rec.items[rec.items.length - 1]));
    if (atEnd) log.scrollTop = log.scrollHeight;
  }

  /** The latest of an agent's texts, under its row. */
  function _fillSaid(el, rec) {
    const item = rec.items[rec.items.length - 1];
    _setText(el, item ? item.text : '');
  }

  /** How many of an agent's earliest texts are no longer kept. */
  function _setLogHead(log, rec) {
    const head = log.querySelector('.agent-log-head');
    if (head) _setText(head, rec.dropped > 0
      ? `${rec.dropped} earlier message${rec.dropped === 1 ? '' : 's'} not kept` : '');
  }

  function _logItemHtml(item) {
    const steps = item.tools > 0
      ? `<div class="agent-steps">· ${item.tools} tool call${item.tools === 1 ? '' : 's'}</div>`
      : '';
    const cut = item.cut > 0
      ? `<div class="agent-cut">… ${item.cut.toLocaleString('en-US')} more characters not kept</div>`
      : '';
    return `<div class="agent-said-item">${steps}<div class="agent-said">${_esc(item.text)}</div>${cut}</div>`;
  }

  /** Draw everything an agent has said into its list, *log*: only once the
   *  list is opened, as nobody reads a closed one. */
  function _fillLog(log, rec) {
    log.innerHTML = '<div class="agent-log-head"></div>'
      + rec.items.map(_logItemHtml).join('');
    _setLogHead(log, rec);
    log.dataset.filled = '1';
    log.scrollTop = log.scrollHeight;
  }

  function _renderBg(tasks) {
    _lastBgTasks = tasks;
    const running = tasks.filter(t => t.status === 'running');
    _setText(elBgCount, String(running.length));
    elBgCount.classList.toggle('active', running.length > 0);
    _offerDismissAll(running.length < tasks.length);

    if (tasks.length === 0) {
      _expandedBg.clear();
      _setHTML(elBgBody, '<div class="panel-empty">No background tasks</div>');
      _lastBgSig = '';
      return;
    }

    // Drop expanded ids for tasks that have disappeared.
    const liveIds = new Set(tasks.map(t => t.task_id || ''));
    for (const id of [..._expandedBg]) {
      if (!liveIds.has(id)) _expandedBg.delete(id);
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
    // must be the one drawn.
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
      // user is done with it: for the session, so every tab drops it.
      const dismissHtml = (!isRunning && t.kept)
        ? `<button class="bg-dismiss-btn" data-bg-dismiss="${_esc(tid)}"
                   title="Dismiss: take this finished agent and what it said off the panel, in every tab">\u2715</button>`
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
      if (said) {
        html += `<div class="panel-item-said" data-bg-said="${_esc(tid)}"`
          + `${open ? ' hidden' : ''}></div>`;
      }
      if (expandable) {
        html += `<div class="panel-item-detail${open ? ' open' : ''}" data-bg-detail="${_esc(tid)}">`
          + (cmd ? `<pre>${_esc(cmd)}</pre>` : '')
          + (said ? `<div class="agent-log" data-agent-log="${_esc(tid)}"></div>` : '')
          + '</div>';
      }
    }
    elBgBody.innerHTML = html;
    _patchBgActivity(tasks);
    for (const t of tasks) {
      const rec = _agentTexts.get(t.tool_use_id);
      if (!rec) continue;
      const tid = t.task_id || '';
      _fillSaid(elBgBody.querySelector('.panel-item-said' + _sel('data-bg-said', tid)), rec);
      if (_expandedBg.has(tid)) {
        _fillLog(elBgBody.querySelector('.agent-log' + _sel('data-agent-log', tid)), rec);
      }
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
      btn.addEventListener('click', (e) => {
        // The row itself opens what the agent said; dismissing is not that.
        e.stopPropagation();
        const bid = btn.dataset.bgDismiss;
        if (!bid) return;
        btn.disabled = true;
        // The hub's answer is the row going, from every tab on the session.
        // Its seq names this ending of the task: one that has ended again
        // since is left (a hub older than this ignores it).
        fetch('/api/bg/dismiss', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({task_id: bid, seq: _seqOf(bid), rid: _rid()}),
        }).then(r => r.json()).then(res => {
          if (!res || !res.ok) btn.disabled = false;
        }).catch(err => {
          console.error('bg dismiss error:', err);
          btn.disabled = false;
        });
      });
    });

    elBgBody.querySelectorAll('.panel-item[data-bg-id]').forEach(el => {
      el.addEventListener('click', () => {
        const bid = el.dataset.bgId;
        if (!bid) return;
        const detail = elBgBody.querySelector(
          '.panel-item-detail' + _sel('data-bg-detail', bid)
        );
        if (!detail) return;  // nothing to show
        const nowOpen = !detail.classList.contains('open');
        detail.classList.toggle('open', nowOpen);
        el.classList.toggle('expanded', nowOpen);
        const caret = el.querySelector('.item-caret');
        if (caret) caret.textContent = nowOpen ? '\u25BC' : '\u25B6';
        if (nowOpen) _expandedBg.add(bid);
        else _expandedBg.delete(bid);
        // Its latest text is the list's last: one or the other.
        const saidEl = elBgBody.querySelector('.panel-item-said' + _sel('data-bg-said', bid));
        if (saidEl) saidEl.hidden = nowOpen;
        // What the agent has said, drawn now that it is read.
        const log = detail.querySelector('.agent-log');
        const task = _lastBgTasks.find(t => (t.task_id || '') === bid);
        const rec = task && _agentTexts.get(task.tool_use_id);
        if (nowOpen && log && rec) _fillLog(log, rec);
        else if (log) { log.innerHTML = ''; delete log.dataset.filled; }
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

  return { init, update, updateQueue, setBusy, agentTexts, agentText,
           agentDismissed, hubHears };
})();
