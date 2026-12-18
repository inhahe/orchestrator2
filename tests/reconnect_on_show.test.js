/* A socket that dies while the window is hidden must come back when it is shown.
 *
 * Companion to hidden_window.test.js.  That one covers the *rendering* half of
 * "the window isn't updated while it's not in focus"; this one covers the
 * transport half, which is the more damaging of the two: a hidden window runs
 * its reconnect backoff on a setTimeout that Chrome clamps to 1s and then to
 * 1/minute, so the 20-attempt budget can burn down unattended and latch
 * auto-reconnect off *permanently*.  A laptop suspend/resume drops the socket
 * while hidden essentially by definition, so this is the ordinary case.
 *
 * The harness drives the real app.js inside the real index.html, with two
 * substitutions: a fake WebSocket (so sockets can be failed on demand and
 * counted) and a manual clock (so the backoff can be advanced without waiting
 * out real seconds).  Both are installed before app.js is evaluated.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.join(__dirname, '..');
const STATIC = path.join(ROOT, 'static');
const SCRIPTS = ['util.js', 'favicon.js', 'leave_guard.js', 'diff.js', 'status.js', 'panels.js',
                 'commands.js', 'usage.js', 'vendor/markdown-it.min.js', 'chat.js',
                 'lobby.js', 'move.js', 'app.js'];

let failures = 0;
let passes = 0;

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function test(name, fn, opts) {
  let h;
  try {
    h = build(opts);
    fn(h);
    console.log('  ok    ' + name);
    passes++;
  } catch (e) {
    console.log('  FAIL  ' + name + '\n          ' + e.message);
    failures++;
  } finally {
    if (h) h.dom.window.close();
  }
}

/* ---- harness ---------------------------------------------------------- */

// *opts*: `url` for the page (default the hub's root), `session` for
// sessionStorage entries present before the page's scripts run -- a tab the
// browser reloaded keeps its sessionStorage -- and `local` for localStorage
// ones, which outlive every tab.
function build(opts) {
  const o = opts || {};
  const html = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
  const dom = new JSDOM(html, { url: o.url || 'http://localhost:8240/',
                                runScripts: 'outside-only' });
  const win = dom.window;
  for (const [k, v] of Object.entries(o.session || {})) win.sessionStorage.setItem(k, v);
  for (const [k, v] of Object.entries(o.local || {})) win.localStorage.setItem(k, v);

  // --- manual clock.  app.js's reconnect backoff is the thing under test, so
  // it must be steppable rather than real.
  let now = 0;
  let seq = 0;
  const timers = new Map();
  win.setTimeout = (fn, delay) => {
    const id = ++seq;
    timers.set(id, { fn, at: now + (delay || 0) });
    return id;
  };
  win.clearTimeout = (id) => { timers.delete(id); };

  // Intervals are recorded but never fired by `advance`: a live 1s ticker
  // under `advance(600000)` would run six hundred thousand iterations.  Tests
  // that care about a ticker fire it explicitly with `tickIntervals()`.
  const intervals = new Map();
  win.setInterval = (fn, ms) => {
    const id = ++seq;
    intervals.set(id, { fn, ms: ms || 0 });
    return id;
  };
  win.clearInterval = (id) => { intervals.delete(id); };

  // A controllable `Date.now`, because a countdown is a function of the clock
  // and "does it tick" cannot be asked of a clock that only moves in real
  // time.  Defaults to the real one, so nothing that ignores it changes.
  let fakeNow = Date.now();
  const RealDate = win.Date;
  win.Date = new Proxy(RealDate, {
    get(t, prop, r) {
      if (prop === 'now') return () => fakeNow;
      return Reflect.get(t, prop, r);
    },
  });

  function advance(ms) {
    now += ms;
    // Re-scan after each callback: a fired timer commonly schedules the next.
    for (;;) {
      const due = [...timers.entries()]
        .filter(([, t]) => t.at <= now)
        .sort((a, b) => a[1].at - b[1].at);
      if (!due.length) return;
      const [id, t] = due[0];
      timers.delete(id);
      t.fn();
    }
  }

  // --- fake WebSocket.
  const sockets = [];
  class FakeWebSocket {
    constructor(url) {
      this.url = url;
      this.readyState = FakeWebSocket.CONNECTING;
      this.sent = [];
      this.onopen = this.onclose = this.onerror = this.onmessage = null;
      sockets.push(this);
    }
    send(data) { this.sent.push(data); }
    // As a browser closes one: CLOSING at once, and the close event later, as
    // a task of its own -- by when the page may have replaced the socket.  A
    // socket that never opened reports an abnormal closure.
    close() {
      if (this.readyState >= FakeWebSocket.CLOSING) return;
      const code = this.readyState === FakeWebSocket.CONNECTING ? 1006 : 1000;
      this.readyState = FakeWebSocket.CLOSING;
      win.setTimeout(() => {
        this.readyState = FakeWebSocket.CLOSED;
        if (this.onclose) this.onclose({ code, reason: '' });
      }, 0);
    }
    // -- test controls
    accept() {
      this.readyState = FakeWebSocket.OPEN;
      if (this.onopen) this.onopen({});
    }
    drop(code = 1006, reason = 'test drop') {
      this.readyState = FakeWebSocket.CLOSED;
      if (this.onclose) this.onclose({ code, reason });
    }
    // Gone, as far as readyState says, but the page has not been told: the
    // close event waits behind whatever runs first.  That is how Chrome wakes
    // a tab it froze (see "one socket per tab").  `hearClose` delivers it.
    dropUnheard(code = 1006) {
      this.readyState = FakeWebSocket.CLOSED;
      this.unheardClose = { code, reason: 'test drop' };
    }
    hearClose() {
      const ev = this.unheardClose;
      this.unheardClose = null;
      if (ev && this.onclose) this.onclose(ev);
    }
    deliver(obj) {
      if (this.onmessage) this.onmessage({ data: JSON.stringify(obj) });
    }
  }
  FakeWebSocket.CONNECTING = 0;
  FakeWebSocket.OPEN = 1;
  FakeWebSocket.CLOSING = 2;
  FakeWebSocket.CLOSED = 3;
  win.WebSocket = FakeWebSocket;

  // Surface unexpected breakage instead of letting it pass silently.  console
  // .log is left alone: app.js narrates connect/close on it by design.
  const errors = [];
  win.console = Object.assign(Object.create(console), {
    error: (...a) => { errors.push(a.join(' ')); },
    warn: (...a) => { errors.push(a.join(' ')); },
  });

  // One eval, not one per file: each module is a top-level `const Name = ...`,
  // and `const` inside an eval is scoped to *that* eval.  Evaluating the files
  // separately would hide every module from every other one, which is not how
  // the browser loads them.  Concatenating reproduces the shared script scope.
  // Exposed under a deliberately test-only name.  This used to be
  // `window.App = App; window.Lobby = Lobby; ...`, which made the fixture lie:
  // production guarded itself with `if (window.Lobby)`, and a top-level
  // `const` is NOT a property of `window`, so in a real browser every one of
  // those guards was permanently false.  The harness assigned the very
  // properties the guards looked for, making six dead branches look alive —
  // including the one that renders the `/move` account list.  Exposing under
  // `__mods` lets the tests reach the modules without being able to satisfy
  // production's own lookups by accident.
  win.eval(SCRIPTS.map((s) => fs.readFileSync(path.join(STATIC, s), 'utf8'))
                  .join('\n;\n')
           + '\n;window.__mods = { App, Lobby, Chat, Move, Commands, Status, Usage };');

  // Keep the restart path from starting a real poll loop (it would fetch()).
  let reloadPolls = 0;
  win.__mods.Lobby.showReloadingAndPoll = () => { reloadPolls++; };

  let hidden = false;
  Object.defineProperty(win.document, 'hidden', {
    configurable: true, get: () => hidden,
  });

  // init() runs on DOMContentLoaded, which jsdom already fired while parsing.
  win.document.dispatchEvent(new win.Event('DOMContentLoaded'));

  return {
    dom, win, sockets, advance, errors,
    /* Move the fake clock and fire every registered interval once per step. */
    tickIntervals(times = 1, stepMs = 1000) {
      for (let i = 0; i < times; i++) {
        fakeNow += stepMs;
        for (const t of [...intervals.values()]) t.fn();
      }
    },
    get now() { return fakeNow; },
    get intervalCount() { return intervals.size; },
    get reloadPolls() { return reloadPolls; },
    get live() { return sockets[sockets.length - 1]; },
    setHidden(v) {
      hidden = v;
      win.document.dispatchEvent(new win.Event('visibilitychange'));
    },
    /* Burn the whole retry budget, as an unattended hidden window does. */
    exhaustRetries() {
      for (let i = 0; i < 40; i++) {
        if (this.live && this.live.readyState !== FakeWebSocket.CLOSED) this.live.drop();
        this.advance(60000);          // >= any backoff step
      }
    },
  };
}

/* ---- tests ------------------------------------------------------------ */

console.log('\nreconnect-on-show\n');

test('harness sanity: init opens exactly one socket', (h) => {
  assert(h.sockets.length === 1, `expected 1 socket, got ${h.sockets.length}`);
  assert(/\/ws/.test(h.live.url), 'socket did not target /ws: ' + h.live.url);
  assert(h.errors.length === 0, 'unexpected console noise: ' + h.errors.join(' | '));
});

test('harness sanity: a dropped socket schedules a retry on the clock', (h) => {
  h.live.accept();
  h.live.drop();
  const before = h.sockets.length;
  h.advance(1500);
  assert(h.sockets.length === before + 1,
         'backoff did not open a new socket after its delay');
});

test('showing the window reconnects a socket dropped while hidden', (h) => {
  h.live.accept();
  h.setHidden(true);
  h.live.drop();
  const afterDrop = h.sockets.length;
  // The backoff timer exists but has not come due -- exactly the state a user
  // returns to when the drop was recent.
  h.setHidden(false);
  assert(h.sockets.length === afterDrop + 1,
         'becoming visible did not reconnect (sockets: '
         + `${afterDrop} -> ${h.sockets.length})`);
});

test('showing the window recovers a reconnect that gave up while hidden', (h) => {
  h.live.accept();
  h.setHidden(true);
  h.exhaustRetries();
  const afterGiveUp = h.sockets.length;
  // Latched off: more time alone will never produce another socket.
  h.advance(600000);
  assert(h.sockets.length === afterGiveUp,
         'retry budget was not actually exhausted -- test proves nothing');
  h.setHidden(false);
  assert(h.sockets.length === afterGiveUp + 1,
         'becoming visible did not undo the exhausted-retry latch');
});

test('a server that said it is shutting down is not overruled by showing', (h) => {
  h.live.accept();
  h.live.deliver({ type: 'server_shutdown', reason: 'bye' });
  h.live.drop();
  const before = h.sockets.length;
  h.setHidden(true);
  h.setHidden(false);
  h.advance(600000);
  assert(h.sockets.length === before,
         'showing the window reconnected to a deliberately stopped server');
});

test('a restarting server is left to Lobby, not reconnected underneath it', (h) => {
  h.live.accept();
  h.live.deliver({ type: 'server_restart' });
  h.live.drop();
  const before = h.sockets.length;
  h.setHidden(true);
  h.setHidden(false);
  h.advance(600000);
  assert(h.reloadPolls === 1, 'Lobby reload-poll was not started');
  assert(h.sockets.length === before,
         'showing the window raced Lobby by opening its own socket');
});

test('showing the window with a healthy socket changes nothing', (h) => {
  h.live.accept();
  const before = h.sockets.length;
  const sentBefore = h.live.sent.length;
  h.setHidden(true);
  h.setHidden(false);
  assert(h.sockets.length === before,
         'a spurious socket was opened over a live one');
  assert(h.live.readyState === 1, 'the live socket was disturbed');
  // reconnect() on an OPEN socket means "/connect" -- a command the user never
  // typed.  Merely focusing the tab must not issue it.
  assert(h.live.sent.length === sentBefore,
         'focusing the tab sent an unrequested command: '
         + h.live.sent.slice(sentBefore).join(' | '));
});

test('showing the window mid-handshake does not orphan the pending socket', (h) => {
  h.live.drop();
  h.advance(1500);                 // backoff opens a socket; leave it CONNECTING
  const pending = h.live;
  assert(pending.readyState === 0, 'expected a CONNECTING socket to test against');
  const before = h.sockets.length;
  h.setHidden(true);
  h.setHidden(false);
  assert(h.sockets.length === before,
         'opened a second socket while one was still handshaking');
  // And the pending one still works.
  pending.accept();
  assert(pending.readyState === 1, 'the handshaking socket did not open');
});

test('hiding the window never opens a socket', (h) => {
  h.live.accept();
  h.live.drop();
  const before = h.sockets.length;
  h.setHidden(true);
  assert(h.sockets.length === before, 'hiding opened a socket');
});

test('a reconnect that succeeds clears the latch for next time', (h) => {
  h.live.accept();
  h.setHidden(true);
  h.exhaustRetries();
  h.setHidden(false);
  h.live.accept();                 // the recovery socket connects
  // A later drop must go back to ordinary backoff, not stay latched off.
  h.live.drop();
  const before = h.sockets.length;
  h.advance(1500);
  assert(h.sockets.length === before + 1,
         'auto-reconnect stayed latched off after a successful recovery');
});

test('recovering from an exhausted budget does not license overruling a later '
     + 'server shutdown', (h) => {
  // The exhausted flag is sticky state.  If a recovery forgets to clear it, the
  // *next* deliberate server shutdown looks retryable and the tab reconnects to
  // a server that deliberately went away.
  h.live.accept();
  h.setHidden(true);
  h.exhaustRetries();
  h.setHidden(false);            // recovers; clears the flag
  h.live.accept();
  h.live.deliver({ type: 'server_shutdown', reason: 'bye' });
  h.live.drop();
  const before = h.sockets.length;
  h.setHidden(true);
  h.setHidden(false);
  h.advance(600000);
  assert(h.sockets.length === before,
         'a stale exhausted-retry flag let showing overrule a real shutdown');
});

/* ---- module lookups actually resolve ----------------------------------- *
 *
 * Reported 2026-09-07: "/move is stuck on 'loading accounts'".  The account
 * list arrived and was thrown away, because app.js dispatched it behind
 * `if (window.Move)` and every module here is declared `const Move = …`
 * at the top level of a classic script.  A top-level `const` creates a binding
 * in the global *declarative* record; only `var` and function declarations
 * become properties of `window`.  So `window.Move` was `undefined` — always
 * — and the guard read as caution while meaning "never".
 *
 * Six such guards existed.  Each is a branch that cannot run, wearing the
 * clothes of a branch that runs defensively, and none of them could fail
 * loudly: the fallback is silence.  These tests assert the wiring by making
 * the module observably act, so a guard that stops matching is a failure
 * rather than a quiet nothing.
 */

test('no module is looked up as a property of window', (h) => {
  // The root cause, stated once.  A future `if (window.Chat)` is the same bug.
  const names = Object.keys(h.win.__mods);
  names.forEach((n) => {
    assert(h.win[n] === undefined,
           `window.${n} exists, so a window.${n} guard would work here but `
           + 'not in a browser — the fixture is lying');
  });
});

test('a move_accounts message reaches the Move overlay', (h) => {
  h.live.accept();
  const seen = [];
  h.win.__mods.Move.renderAccounts = (m) => seen.push(m);
  h.live.deliver({ type: 'move_accounts', accounts: [], has_session: true });
  assert(seen.length === 1,
         'the account list was dropped — /move sits on "Loading accounts"');
});

test('a move_error message reaches the Move overlay', (h) => {
  h.live.accept();
  const seen = [];
  h.win.__mods.Move.error = (m) => seen.push(m);
  h.live.deliver({ type: 'move_error', message: 'nope' });
  assert(seen.length === 1, 'a failed switch reported nothing to the user');
});

test('a completed move closes the overlay', (h) => {
  h.live.accept();
  let closed = 0;
  h.win.__mods.Move.close = () => { closed++; };
  h.live.deliver({ type: 'attached', session: { rid: 's1', cwd: 'D:\\x' } });
  assert(closed === 1, 'the overlay stayed up over the switched-in session');
});

test('a reconnect tells the lobby to resubscribe', (h) => {
  // Lobby.onReconnect re-sends `lobby_watch` on the fresh socket; without it a
  // reconnected lobby silently stops receiving live updates.  It waits for
  // the hub's first message, which a refused socket never sends.
  let calls = 0;
  h.win.__mods.Lobby.onReconnect = () => { calls++; };
  h.live.accept();
  assert(calls === 0, 'told before the hub said anything');
  h.live.deliver({ type: 'session_list', running: [], recent: [] });
  assert(calls === 1, 'the lobby was never told the socket is new');
  h.live.deliver({ type: 'session_list', running: [], recent: [] });
  assert(calls === 1, 'told again for a second message');
});

test('/help opens a real modal instead of falling back to inline text', (h) => {
  // chat.js's `_openModal` had the same dead guard (`if (window.App && …)`),
  // so every modal — /help, /status, /debug — silently took the "App is not
  // available" fallback and rendered as a system message.  A fallback that
  // always fires is not a fallback, and this one degraded quietly enough that
  // it read as a design choice.
  h.live.accept();
  const opened = [];
  h.win.__mods.App.openModal = (t, c) => opened.push([t, c]);
  h.win.__mods.Chat.handleMessage({
    type: 'modal', title: 'Help', content: 'Commands:' });
  assert(opened.length === 1, 'fell back to inline text with App right there');
  assert(opened[0][0] === 'Help', opened[0][0]);
  // …and *only* the modal.  The inline render is the fallback for when there
  // is no modal to open; doing both would print the whole of /help twice.
  const msgs = h.win.document.getElementById('messages');
  assert(!(msgs && msgs.textContent.includes('Commands:')),
         'the content was rendered inline as well as in the modal');
});

test('the harness loads the page\'s scripts, in the page\'s order', () => {
  // A script index.html loads but the harness does not (usage.js, say) would
  // be missing from every test here while the real page has it.
  const html = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
  const page = [...html.matchAll(/<script src="\/static\/([^"]+)"/g)].map((m) => m[1]);
  assert(JSON.stringify(page) === JSON.stringify(SCRIPTS),
         'index.html loads ' + page.join(', '));
});

/* ---- /usage ------------------------------------------------------------ */

// Asked 2026-09-27: "the claude code TUI has a /usage command that tells you
// in ascii all about your usage ... can you implement /usage in
// orchestrator2?"  The drawing is tests/usage.test.js; these check the page.

const USAGE_REPORT = {
  usage: { five_hour: { utilization: 18, resets_at: '2026-09-27T21:10:00Z' },
           seven_day: { utilization: 53, resets_at: '2026-10-03T00:00:00Z' } },
  subscription_type: 'max', account: { email: 'someone@example.com' },
};

function usageMsg(h, data) {
  h.win.__mods.Chat.handleMessage({ type: 'command_data', label: 'usage', data });
}

function modal(h) {
  const d = h.win.document;
  return {
    open: !d.getElementById('detail-modal').classList.contains('hidden'),
    title: d.getElementById('modal-title').textContent,
    body: d.getElementById('modal-body').textContent,
  };
}

test('/usage opens the modal at once, loading', (h) => {
  h.live.accept();
  usageMsg(h, { loading: true });
  const m = modal(h);
  assert(m.open && m.title === 'Usage', JSON.stringify(m));
  assert(m.body === 'Loading usage data…', m.body);
});

test('then shows the limits in it, and nothing in the chat', (h) => {
  h.live.accept();
  usageMsg(h, { loading: true });
  usageMsg(h, USAGE_REPORT);
  const m = modal(h);
  assert(m.open && m.title === 'Usage', JSON.stringify(m));
  assert(m.body.startsWith('someone@example.com · Claude Max'), m.body);
  assert(m.body.includes('Current session\n'), m.body);
  assert(m.body.includes(' 18% used') && m.body.includes(' 53% used'), m.body);
  const msgs = h.win.document.getElementById('messages');
  assert(!msgs.textContent.includes('five_hour') && !msgs.textContent.includes('18% used'),
         'printed in the chat as well');
});

test('an error is shown in the modal', (h) => {
  h.live.accept();
  usageMsg(h, { loading: true });
  usageMsg(h, { error: 'This account\'s sign-in token has expired.' });
  const m = modal(h);
  assert(m.open && m.body === 'Error: This account\'s sign-in token has expired.', m.body);
});

test('closed while it loaded, it stays closed', (h) => {
  h.live.accept();
  usageMsg(h, { loading: true });
  h.win.__mods.App.closeModal();
  usageMsg(h, USAGE_REPORT);
  assert(!modal(h).open, 'reopened after being closed');
});

test('another modal opened while it loaded is left alone', (h) => {
  h.live.accept();
  usageMsg(h, { loading: true });
  h.win.__mods.Chat.handleMessage({ type: 'modal', title: 'Help', content: 'Commands:' });
  usageMsg(h, USAGE_REPORT);
  const m = modal(h);
  assert(m.title === 'Help' && m.body === 'Commands:', JSON.stringify(m));
});

test('and the next /usage opens again', (h) => {
  h.live.accept();
  usageMsg(h, { loading: true });
  h.win.__mods.App.closeModal();
  usageMsg(h, USAGE_REPORT);             // dropped: it was closed
  usageMsg(h, { loading: true });
  usageMsg(h, USAGE_REPORT);
  const m = modal(h);
  assert(m.open && m.body.includes(' 18% used'), JSON.stringify(m));
});

test('only the answer to the closed one is dropped', (h) => {
  // The next report is not the answer to that loading, so it is shown.
  h.live.accept();
  usageMsg(h, { loading: true });
  h.win.__mods.App.closeModal();
  usageMsg(h, USAGE_REPORT);             // the answer: dropped
  usageMsg(h, USAGE_REPORT);             // not an answer to it
  assert(modal(h).open, 'a second report was dropped too');
});

test('a report with no loading before it is still shown', (h) => {
  // Nothing sends one today, but a report must never be dropped for want of
  // one: only a modal the user closed is left closed.
  h.live.accept();
  usageMsg(h, USAGE_REPORT);
  assert(modal(h).open && modal(h).body.includes(' 18% used'), JSON.stringify(modal(h)));
});

/* A phone-sized modal: 400px across with 16px padding each side, 7.2px a
 * cell -- 51 cells, too few for the wide layout.  jsdom does no layout, so
 * the page's measurements are stood in for; a hidden modal measures 0, as it
 * does in a browser. */
function phoneModal(h) {
  const win = h.win;
  const box = win.document.getElementById('detail-modal');
  const body = win.document.getElementById('modal-body');
  Object.defineProperty(body, 'clientWidth', {
    get: () => (box.classList.contains('hidden') ? 0 : 400) });
  const realCS = win.getComputedStyle.bind(win);
  win.getComputedStyle = (el) => (el === body
    ? { paddingLeft: '16px', paddingRight: '16px' } : realCS(el));
  win.HTMLElement.prototype.getBoundingClientRect = function () {
    const shown = !box.classList.contains('hidden');
    return { width: shown && this.textContent === '0000000000' ? 72 : 0 };
  };
}

test('the report is laid out for the modal it is shown in', (h) => {
  h.live.accept();
  phoneModal(h);
  usageMsg(h, { loading: true });
  usageMsg(h, USAGE_REPORT);
  const lines = modal(h).body.split('\n');
  const i = lines.findIndex((l) => l.startsWith('Current session'));
  assert(lines[i].startsWith('Current session · Resets '), 'not the narrow layout: ' + lines[i]);
  assert(lines[i + 1].length === 49, 'bar of ' + lines[i + 1].length + ', not 51 - 2');
});

test('even when nothing opened it first', (h) => {
  // Measured once shown: a hidden modal has no width to measure.
  h.live.accept();
  phoneModal(h);
  usageMsg(h, USAGE_REPORT);
  const body = modal(h).body;
  assert(body.includes('Current session · Resets '), 'laid out for 80 columns:\n' + body);
});

test('with no modal on the page, the report is printed instead', (h) => {
  h.live.accept();
  const box = h.win.document.getElementById('detail-modal');
  box.parentNode.removeChild(box);
  usageMsg(h, USAGE_REPORT);
  const msgs = h.win.document.getElementById('messages');
  assert(msgs.textContent.includes('five_hour'), 'the report was lost');
});

/* ---- /move (formerly /switch) ------------------------------------------ */

function typeCommand(h, text) {
  const input = h.win.document.getElementById('input-box');
  input.value = text;
  input.dispatchEvent(new h.win.KeyboardEvent(
    'keydown', { key: 'Enter', bubbles: true, cancelable: true }));
}

/* ---- prompt history ----------------------------------------------------- */

// Ctrl+Up recalls the session's own prompts.  Asked 2026-10-27: "make ctrl+up
// history specific to that session/window, not global to all sessions".

function savedHistory(h, sid) {
  return JSON.parse(h.win.localStorage.getItem('prompt-history:' + (sid || 'S1')) || '[]');
}

/* The tab on runtime *rid*, whose session has id *sid*. */
function onSession(h, rid, sid) {
  h.live.deliver({ type: 'attached', session: { rid, cwd: 'D:/x' } });
  statusOf(h, { busy_class: 'idle', session_id: sid });
}

function recall(h, times) {
  const input = h.win.document.getElementById('input-box');
  for (let i = 0; i < (times || 1); i++) {
    input.dispatchEvent(new h.win.KeyboardEvent(
      'keydown', { key: 'ArrowUp', ctrlKey: true, bubbles: true, cancelable: true }));
  }
  return input.value;
}

const PASTED = 'sk-ant-api03-pasted-in-hope';

test('a line that may hold an API key is kept out of the prompt history', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  typeCommand(h, '/apikey ' + PASTED);
  typeCommand(h, '/apikey not-shaped-like-one');
  typeCommand(h, '/login ' + PASTED);
  typeCommand(h, 'my key is ' + PASTED);
  const saved = savedHistory(h);
  assert(!saved.some(x => x.includes(PASTED) || x.includes('not-shaped')),
         JSON.stringify(saved));
});

test('...but is still sent, for the hub to refuse', (h) => {
  h.live.accept();
  typeCommand(h, '/apikey ' + PASTED);
  const sent = h.live.sent.map(s => JSON.parse(s)).filter(m => m.type === 'message');
  assert(sent.length === 1 && sent[0].text === '/apikey ' + PASTED, JSON.stringify(sent));
});

test('a key already in a stored history is not brought back', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  const saved = savedHistory(h);
  assert(!saved.some(x => x.includes(PASTED)), JSON.stringify(saved));
  assert(saved.includes('an older prompt'), JSON.stringify(saved));
}, { local: { 'prompt-history:S1': JSON.stringify(
  ['an older prompt', '/apikey ' + PASTED, 'my key is ' + PASTED]) } });

test('...and the rest is kept, /apikey off included', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  typeCommand(h, '/apikey off');
  typeCommand(h, '/apikey');
  typeCommand(h, 'an ordinary prompt');
  const saved = savedHistory(h);
  assert(['/apikey off', '/apikey', 'an ordinary prompt'].every(x => saved.includes(x)),
         JSON.stringify(saved));
});

test('Ctrl+Up recalls this session\'s prompts, not another\'s', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  assert(recall(h) === 'asked in S1', recall(h));
}, { local: { 'prompt-history:S1': JSON.stringify(['asked in S1']),
              'prompt-history:S2': JSON.stringify(['asked in S2']) } });

test('what is typed in a session is kept as that session\'s', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  typeCommand(h, 'hello S1');
  assert(JSON.stringify(savedHistory(h)) === '["hello S1"]', JSON.stringify(savedHistory(h)));
  assert(h.win.localStorage.getItem('prompt-history:S2') === null, 'another session got it');
});

test('a tab that switches session switches history with it', (h) => {
  // A phone switches session in place.
  h.live.accept();
  onSession(h, 'r1', 'S1');
  typeCommand(h, 'hello S1');
  onSession(h, 'r2', 'S2');
  assert(recall(h) === 'asked in S2', 'S2 recalled ' + JSON.stringify(recall(h)));
  assert(recall(h, 3) === 'asked in S2', 'S1\'s prompt came up in S2');
}, { local: { 'prompt-history:S2': JSON.stringify(['asked in S2']) } });

test('a prompt typed before the session has its id joins its history', (h) => {
  // A new session's id comes with its first turn.
  h.live.accept();
  h.live.deliver({ type: 'attached', session: { rid: 'r1', cwd: 'D:/x' } });
  typeCommand(h, 'the first prompt');
  statusOf(h, { busy_class: 'working', session_id: 'S1' });
  assert(JSON.stringify(savedHistory(h)) === '["earlier","the first prompt"]',
         JSON.stringify(savedHistory(h)));
}, { local: { 'prompt-history:S1': JSON.stringify(['earlier']) } });

test('the same conversation under a new id keeps its history', (h) => {
  // A context trim gives the session a new id; so does /clear in this tab.
  h.live.accept();
  onSession(h, 'r1', 'S1');
  typeCommand(h, 'before the trim');
  statusOf(h, { busy_class: 'idle', session_id: 'S1b' });
  assert(recall(h) === 'before the trim', recall(h));
  assert(savedHistory(h, 'S1b').includes('before the trim'), JSON.stringify(savedHistory(h, 'S1b')));
});

test('so does a /move\'s copy', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  typeCommand(h, 'before the move');
  h.live.deliver({ type: 'move_done', rid: 'r9' });
  onSession(h, 'r9', 'COPY');
  assert(recall(h) === 'before the move', recall(h));
});

test('the histories kept are bounded, the least recently used going first', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'NEW');
  typeCommand(h, 'x');
  const order = JSON.parse(h.win.localStorage.getItem('prompt-history-sessions'));
  assert(order.length === 100 && order[order.length - 1] === 'NEW', JSON.stringify(order.slice(-3)));
  assert(h.win.localStorage.getItem('prompt-history:old0') === null, 'the oldest was kept');
  assert(h.win.localStorage.getItem('prompt-history:old1') !== null, 'more than one went');
}, { local: Object.fromEntries([
  ['prompt-history-sessions', JSON.stringify(Array.from({ length: 100 }, (_, i) => 'old' + i))],
  ...Array.from({ length: 100 }, (_, i) => ['prompt-history:old' + i, '["p"]'])]) });

test('the history every session once shared is left as it was, unread', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  assert(recall(h) === '', 'it was recalled: ' + recall(h));
  assert(h.win.localStorage.getItem('prompt-history') === '["from before"]', 'it was touched');
}, { local: { 'prompt-history': JSON.stringify(['from before']) } });

test('/resume of another session in the same runtime brings that one\'s history', (h) => {
  // /resume and /cwd open another session in the tab's runtime.
  h.live.accept();
  onSession(h, 'r1', 'S1');
  typeCommand(h, 'asked in S1');
  h.live.deliver({ type: 'attached', session: { rid: 'r1', session_id: 'S2', cwd: 'D:/x' } });
  statusOf(h, { busy_class: 'idle', session_id: 'S2' });
  assert(recall(h, 3) === 'asked in S2', recall(h, 3));
  assert(!savedHistory(h, 'S2').includes('asked in S1'), JSON.stringify(savedHistory(h, 'S2')));
}, { local: { 'prompt-history:S2': JSON.stringify(['asked in S2']) } });

test('a prompt typed in another tab on the session is recalled here, and kept', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  // The other tab saves after this one loaded.
  h.win.localStorage.setItem('prompt-history:S1', JSON.stringify(['from the other tab']));
  assert(recall(h) === 'from the other tab', recall(h));
});

test('and a prompt typed here keeps the one typed there', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  h.win.localStorage.setItem('prompt-history:S1', JSON.stringify(['from the other tab']));
  typeCommand(h, 'mine');
  assert(JSON.stringify(savedHistory(h)) === '["from the other tab","mine"]',
         JSON.stringify(savedHistory(h)));
});

test('two tabs carrying a history to a new id do not double it', (h) => {
  h.live.accept();
  onSession(h, 'r1', 'S1');
  typeCommand(h, 'p1');
  // The other tab carried it to the new id first.
  h.win.localStorage.setItem('prompt-history:S2', JSON.stringify(['p1']));
  statusOf(h, { busy_class: 'idle', session_id: 'S2' });
  assert(JSON.stringify(savedHistory(h, 'S2')) === '["p1"]', JSON.stringify(savedHistory(h, 'S2')));
});

test('storage full of something else does not empty it of every history', (h) => {
  h.live.accept();
  const Storage = h.win.Storage.prototype;
  const setItem = Storage.setItem;
  Storage.setItem = function (k, v) {
    if (k === 'prompt-history:FULL') throw new h.win.DOMException('full', 'QuotaExceededError');
    return setItem.call(this, k, v);
  };
  onSession(h, 'r1', 'FULL');
  typeCommand(h, 'x');
  const left = Array.from({ length: 20 }, (_, i) => 'old' + i)
    .filter((sid) => h.win.localStorage.getItem('prompt-history:' + sid) !== null);
  assert(left.length >= 15, `${20 - left.length} other histories dropped for nothing`);
  assert(recall(h) === 'x', 'not kept in the tab either');
}, { local: Object.fromEntries([
  ['prompt-history-sessions', JSON.stringify(Array.from({ length: 20 }, (_, i) => 'old' + i))],
  ...Array.from({ length: 20 }, (_, i) => ['prompt-history:old' + i, '["p"]'])]) });

test('/move opens the move overlay', (h) => {
  h.live.accept();
  const opens = [];
  h.win.__mods.Move.open = (p) => opens.push(p);
  typeCommand(h, '/move');
  assert(opens.length === 1, 'the command did nothing');
  assert(opens[0] === '', `prefill was ${JSON.stringify(opens[0])}`);
});

test('/move <path> prefills the destination directory', (h) => {
  h.live.accept();
  const opens = [];
  h.win.__mods.Move.open = (p) => opens.push(p);
  typeCommand(h, '/move D:\\visual studio projects\\os');
  assert(opens[0] === 'D:\\visual studio projects\\os', opens[0]);
});

test('a command that merely starts with /move is not swallowed', (h) => {
  // `/moved` is not `/move`. Prefix matching without the space would send it
  // to the overlay instead of the server, where it belongs (as an error).
  h.live.accept();
  const opens = [];
  h.win.__mods.Move.open = (p) => opens.push(p);
  typeCommand(h, '/moved something');
  assert(opens.length === 0, 'swallowed a different command');
});

test('a /move command is not also sent to the server', (h) => {
  // It is a client-driven overlay; forwarding it too would produce an
  // "unknown command" error alongside the overlay.
  h.live.accept();
  h.win.__mods.Move.open = () => {};
  const before = h.live.sent.length;
  typeCommand(h, '/move');
  const sentTexts = h.live.sent.slice(before).map((s) => {
    try { return JSON.parse(s).text || ''; } catch (e) { return ''; }
  });
  assert(!sentTexts.some((t) => t.startsWith('/move')),
         'the command was forwarded as a prompt as well');
});

/* ---- the scheduled-wakeup indicator ------------------------------------ *
 *
 * The loop injects prompts into the session on a timer, from outside the
 * conversation.  `/loop` made that askable; the status bar makes it visible,
 * which is the difference between noticing a scheduled wakeup and having to
 * suspect one.
 */

function statusOf(h, extra) {
  h.live.accept();
  h.live.deliver({ type: 'status_update',
                   status: Object.assign({ busy_class: 'idle',
                                           busy_label: 'idle' }, extra || {}) });
  // Deadlines in these tests are expressed against the harness clock, so
  // `h.now` -- not the wall clock -- is what a countdown is measured from.
  return {
    field: h.win.document.getElementById('status-loop'),
    sep: h.win.document.getElementById('status-loop-sep'),
    label: h.win.document.getElementById('status-loop-label'),
  };
}

test('the rate-limit field says what it is, with figures or without', (h) => {
  // "--" alone said nothing, and the figures' tooltip only repeated them.
  const el = h.win.document.getElementById('status-ratelimit');
  statusOf(h, { rate_limits: {} });
  assert(el.textContent === '--', el.textContent);
  assert(/^Rate limits: how much of each of the plan/.test(el.title), el.title);
  statusOf(h, { rate_limits: { '5h': { label: '5h', percent_used: 100 },
                               '7d': { label: '7d', percent_used: 62 } } });
  assert(el.textContent === '5h 100% | 7d 62%', el.textContent);
  assert(/^Rate limits: how much of each of the plan/.test(el.title), el.title);
});

test('an armed wakeup shows a countdown in the status bar', (h) => {
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 300 });
  assert(!els.field.hidden, 'the field stayed hidden while a wakeup was armed');
  // The same clock as "working" and "bg wait": minutes and seconds two digits.
  assert(els.field.textContent === '0:05:00',
         `expected a 0:05:00 countdown, got ${els.field.textContent}`);
});

test('the label and separator appear with it', (h) => {
  // A bare number in a bar of labelled fields is unreadable.
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 300 });
  assert(!els.label.hidden && !els.sep.hidden, 'field shown without its label');
});

test('no wakeup means no field at all', (h) => {
  // Most sessions never use the loop; a permanent "loop --" would be noise in
  // a bar that is already full.
  const els = statusOf(h, { wakeup_at: null });
  assert(els.field.hidden && els.label.hidden && els.sep.hidden,
         'showed a loop field for a session with no loop');
});

test('a status update without the field at all shows nothing', (h) => {
  const els = statusOf(h, {});
  assert(els.field.hidden, 'invented a countdown from a missing field');
});

test('the countdown disappears when the wakeup is cancelled', (h) => {
  // A countdown that outlives its wakeup promises a prompt that is not coming.
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 300 });
  assert(!els.field.hidden, 'setup failed');
  statusOf(h, { wakeup_at: null });
  assert(els.field.hidden, 'the countdown outlived the wakeup');
});

test('a deferred wakeup says so', (h) => {
  // "armed" alone would imply it will fire; a deferral count means it keeps
  // landing mid-turn and is being pushed back, and at the cap it is dropped.
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 60,
                            wakeup_defers: 3 });
  assert(/deferred 3/.test(els.field.textContent), els.field.textContent);
});

test('an undeferred wakeup does not mention deferrals', (h) => {
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 60,
                            wakeup_defers: 0 });
  assert(!/deferred/.test(els.field.textContent), els.field.textContent);
});

test('a wakeup armed during a turn says it waits for the turn', (h) => {
  // It never fires mid-turn, so a bare countdown would promise a prompt at a
  // time it will not come.
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 60,
                            busy_class: 'working' });
  assert(/after this turn/.test(els.field.textContent), els.field.textContent);
  assert(/never fires mid-turn/.test(els.field.title), els.field.title);
});

test('an idle session\'s wakeup says nothing about a turn', (h) => {
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 60, busy_class: 'idle' });
  assert(!/after this turn/.test(els.field.textContent), els.field.textContent);
  assert(!/mid-turn/.test(els.field.title), els.field.title);
});

test('a wakeup armed during a turn under a usage limit waits for it too', (h) => {
  // The bar shows the limit, not "working", while the turn runs.
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 60, busy: true,
                            busy_class: 'error', busy_label: 'rate limited' });
  assert(/after this turn/.test(els.field.textContent), els.field.textContent);
});

test('a deferral outranks waiting for the turn', (h) => {
  // Deferred already means a turn was running; saying both is noise.
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 60, wakeup_defers: 2,
                            busy_class: 'working' });
  assert(/deferred 2/.test(els.field.textContent), els.field.textContent);
  assert(!/after this turn/.test(els.field.textContent), els.field.textContent);
  assert(!/never fires mid-turn/.test(els.field.title), els.field.title);
});

test('a wakeup already due reads as "now" rather than a negative number', (h) => {
  const els = statusOf(h, { wakeup_at: h.now / 1000 - 5 });
  assert(els.field.textContent === 'now', els.field.textContent);
});

test('the countdown ticks down without a new status update', (h) => {
  // The whole reason for a local ticker: status pushes are ~2s and can stall
  // while the SDK blocks the event loop, and a countdown that freezes is worse
  // than none.  Nothing here delivers a second status_update.
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 300 });
  const before = els.field.textContent;
  h.tickIntervals(60);                       // 60 seconds of clock, no pushes
  const after = els.field.textContent;
  assert(after !== before,
         `the countdown froze at ${before} over a minute of clock`);
  assert(after === '0:04:00', `expected 0:04:00 left, got ${after}`);
});

test('the ticker stops when the wakeup is cancelled', (h) => {
  // An interval left running per armed-then-cancelled wakeup would accumulate
  // one timer per cycle for the life of the tab.
  statusOf(h, { wakeup_at: h.now / 1000 + 300 });
  const armed = h.intervalCount;
  statusOf(h, { wakeup_at: null });
  assert(h.intervalCount < armed,
         'the countdown interval outlived the wakeup it was counting');
});

test('re-arming does not stack a second ticker', (h) => {
  statusOf(h, { wakeup_at: h.now / 1000 + 300 });
  const one = h.intervalCount;
  statusOf(h, { wakeup_at: h.now / 1000 + 600 });
  assert(h.intervalCount === one,
         `intervals grew from ${one} to ${h.intervalCount} on a re-arm`);
});

test('the tooltip says what it is and how to stop it', (h) => {
  const els = statusOf(h, { wakeup_at: h.now / 1000 + 300 });
  const t = els.field.title || '';
  assert(/inject/i.test(t), t);
  assert(/\/loop off/.test(t), 'did not say how to stop it');
});

/* ---- the panels toggle (mobile) --------------------------------------- *
 *
 * Reported 2026-09-14: "on mobile, i can't see any of the side panes including
 * queued prompts."  They were one tap away the whole time, behind an
 * unlabelled 30x25 cog sitting next to a labelled "☰ Sessions" -- which is
 * how it was read: as decoration.  Nothing on screen gave a reason to tap it
 * either: the status bar announces "bg wait (1)" out loud but has never
 * mentioned queued prompts.
 */

function toggleEls(h) {
  return {
    btn: h.win.document.getElementById('sidebar-toggle'),
    count: h.win.document.getElementById('sidebar-toggle-count'),
  };
}

test('the panels toggle says what it is', (h) => {
  const { btn } = toggleEls(h);
  assert(/Panels/.test(btn.textContent), btn.textContent.trim());
});

test('a queue puts a count on the panels toggle', (h) => {
  // The one thing the status bar never surfaced, and the thing the report
  // named.
  statusOf(h, { queued_count: 3 });
  const { count } = toggleEls(h);
  assert(!count.hidden, 'the queue was invisible from outside the panels');
  assert(count.textContent === '3', count.textContent);
});

test('an empty queue shows no badge', (h) => {
  // A permanent "0" is not a reason to look, and a badge that is always there
  // stops being a signal.
  statusOf(h, { queued_count: 0 });
  assert(toggleEls(h).count.hidden, 'showed a zero badge');
});

test('the badge clears when the queue drains', (h) => {
  statusOf(h, { queued_count: 2 });
  assert(!toggleEls(h).count.hidden, 'setup failed');
  statusOf(h, { queued_count: 0 });
  assert(toggleEls(h).count.hidden, 'the badge outlived the queue');
});

test('the badge says what the number means', (h) => {
  // A bare number next to a cog could be anything.
  statusOf(h, { queued_count: 1 });
  assert(/1 queued prompt/.test(toggleEls(h).count.title),
         toggleEls(h).count.title);
});

test('tapping the toggle reveals the sidebar', (h) => {
  const sidebar = h.win.document.getElementById('sidebar');
  assert(!sidebar.classList.contains('mobile-visible'), 'open to begin with');
  toggleEls(h).btn.click();
  assert(sidebar.classList.contains('mobile-visible'),
         'the panels stayed hidden');
});

test('tapping it again hides the sidebar', (h) => {
  const sidebar = h.win.document.getElementById('sidebar');
  const { btn } = toggleEls(h);
  btn.click();
  btn.click();
  assert(!sidebar.classList.contains('mobile-visible'), 'could not close it');
});

test('the backdrop closes the sidebar', (h) => {
  // No hover on touch and the sidebar covers most of the screen; tapping
  // beside it is the gesture people try first.
  const sidebar = h.win.document.getElementById('sidebar');
  toggleEls(h).btn.click();
  h.win.document.getElementById('sidebar-backdrop').click();
  assert(!sidebar.classList.contains('mobile-visible'),
         'tapping outside left the sidebar up');
});

test('a server_restart drives the lobby reload poll', (h) => {
  h.live.accept();
  let polls = 0;
  h.win.__mods.Lobby.showReloadingAndPoll = () => { polls++; };
  h.live.deliver({ type: 'server_restart' });
  assert(polls === 1, 'the restart UI never ran');
});

/* ---- the lobby says when its connection is down ------------------------ *
 *
 * The session lists arrive over the socket.  With it down, "loading
 * sessions" was all the lobby said, for ever: on a phone whose router
 * dropped some connections at random the page loaded and the list never
 * did, and nothing on screen said why.  A refused socket was worse: it was
 * retried twenty times with the same missing credential.
 */

function connBand(h) {
  const el = h.win.document.getElementById('lobby-conn');
  if (!el) return null;
  return { text: el.querySelector('.lobby-conn-text').textContent,
           button: el.querySelector('.lobby-conn-act') };
}

function chatText(h) {
  return h.win.document.getElementById('messages').textContent;
}

// What *sock* was sent, of type *type*.
function sentOfType(sock, type) {
  return sock.sent.map((d) => JSON.parse(d)).filter((m) => m.type === type);
}

// The hub's first message on a socket: what makes the tab count as connected.
function hubSpeaks(h) {
  h.live.deliver({ type: 'session_list', running: [], recent: [] });
}

// A refused socket, as a browser sees it since the hub accepts before
// closing: it opens, then closes with the hub's code.
function refuse(h, code, reason) {
  h.live.accept();
  h.live.drop(code, reason);
}

test('a lobby whose socket fails says so, with the attempt', (h) => {
  assert(connBand(h) === null, 'a band before anything failed');
  h.live.drop();                     // the first socket never opened
  const band = connBand(h);
  assert(band, 'the lobby said nothing about its connection');
  assert(band.text === 'Not connected to the hub, so the session list can’t '
         + 'load. Retrying (attempt 1 of 20).', band.text);
  assert(band.button.textContent === 'Retry now', band.button.textContent);
});

test('the band counts the attempts as they fail', (h) => {
  h.live.drop();
  h.advance(1500);
  h.live.drop();
  assert(/attempt 2 of 20/.test(connBand(h).text), connBand(h).text);
});

test('the band goes once the hub answers, not merely once a socket opens', (h) => {
  h.live.drop();
  h.advance(1500);
  h.live.accept();
  assert(connBand(h) !== null, 'gone before the hub said anything');
  hubSpeaks(h);
  assert(connBand(h) === null, 'the band outlived the outage');
});

test('Retry now opens a socket at once', (h) => {
  h.live.drop();
  const before = h.sockets.length;
  connBand(h).button.click();
  assert(h.sockets.length === before + 1, 'Retry now waited for the backoff');
});

test('a handshake that hangs is given up, and the band says so', (h) => {
  // A network that drops the connection attempt leaves the socket CONNECTING
  // until the OS gives up, which can be minutes.
  const first = h.live;
  h.advance(9000);
  assert(first.readyState !== h.win.WebSocket.CLOSED, 'given up too soon');
  h.advance(1000);
  assert(first.readyState === h.win.WebSocket.CLOSED, 'the hanging attempt was kept');
  assert(/attempt 1 of 20/.test(connBand(h).text), 'no band for a hanging attempt');
  h.advance(1500);
  assert(h.live !== first, 'no new attempt after giving one up');
});

test('a socket that opens is not given up on for being slow to answer', (h) => {
  h.live.accept();
  h.advance(60000);
  assert(h.sockets.length === 1, 'an open socket was closed by the connect timer');
});

test('Retry now leaves a fresh handshake to finish', (h) => {
  h.live.drop();
  h.advance(1500);                         // the retry is handshaking, 0.5s old
  const fresh = h.live;
  connBand(h).button.click();
  assert(h.live === fresh, 'a healthy handshake was thrown away');
});

test('Retry now replaces a handshake that is stuck', (h) => {
  h.live.drop();
  h.advance(1000);                         // the retry opens...
  h.advance(3000);                         // ...and handshakes for 3s
  const stuck = h.live;
  assert(stuck.readyState === h.win.WebSocket.CONNECTING, 'setup: not handshaking');
  connBand(h).button.click();
  assert(h.live !== stuck, 'Retry now waited on the stuck handshake');
  // Its close event comes after its replacement, so it is not the tab's: no
  // band update, and no retry scheduled for it.
  const count = h.sockets.length;
  h.advance(5000);
  assert(stuck.readyState === h.win.WebSocket.CLOSED, 'the stuck one was left open');
  assert(h.sockets.length === count, 'the abandoned attempt scheduled a retry');
});

test('showing the window replaces a handshake that is stuck', (h) => {
  h.live.drop();
  h.advance(1000);
  h.advance(3000);
  const stuck = h.live;
  h.setHidden(true);
  h.setHidden(false);
  assert(h.live !== stuck, 'showing the window waited on a stuck handshake');
});

test('Retry on an open socket the hub has not answered yet sends no /connect', (h) => {
  // /connect restarts the session's CLI: never the band's to send.
  h.live.drop();
  h.advance(1500);
  h.live.accept();                         // open; the hub is still attaching
  connBand(h).button.click();
  assert(sentOfType(h.live, 'message').length === 0,
         'Retry sent ' + JSON.stringify(sentOfType(h.live, 'message')));
  assert(h.sockets.length === 2, 'Retry replaced an open socket');
});

test('a refused socket is not retried, and says to reload', (h) => {
  refuse(h, 4401, 'Authentication required.');
  const before = h.sockets.length;
  h.advance(600000);
  assert(h.sockets.length === before, 'a refusal was retried with the same credential');
  const band = connBand(h);
  const said = 'The hub refused this page’s connection: Authentication '
    + 'required. Reload the page to sign in again.';
  assert(band.text === said, band.text);
  assert(band.button.textContent === 'Reload', band.button.textContent);
  assert(chatText(h).includes(said), 'the chat was not told');
  assert(stateText(h) === 'sign-in needed', stateText(h));
});

test('showing the window does not overrule a refusal', (h) => {
  refuse(h, 4401, 'Authentication required.');
  const before = h.sockets.length;
  h.setHidden(true);
  h.setHidden(false);
  assert(h.sockets.length === before, 'showing the window retried a refusal');
});

test('a lockout and external access being off are refusals too', (h) => {
  refuse(h, 4429, 'Too many failed password attempts. Try again in 3s.');
  assert(stateText(h) === 'locked out', stateText(h));
  h.win.__mods.App.reconnect();      // /connect: the user asked
  refuse(h, 4403, 'External access is disabled on this server.');
  assert(stateText(h) === 'outside access off', stateText(h));
  assert(/disabled on this server\. Reload the page for how to turn it on\.$/
         .test(connBand(h).text), connBand(h).text);
});

test('a lockout says to wait, not to reload at once', (h) => {
  refuse(h, 4429, 'Too many failed password attempts. Try again in 3s.');
  assert(connBand(h).text === 'The hub refused this page’s connection: Too '
         + 'many failed password attempts. Try again in 3s. Wait for the lockout '
         + 'to end, then reload the page to sign in again.', connBand(h).text);
});

test('a refusal says the queued prompts will not survive the reload', (h) => {
  h.win.__mods.App.send({ type: 'message', text: 'one' });
  h.win.__mods.App.send({ type: 'message', text: 'two' });
  refuse(h, 4401, 'Authentication required.');
  assert(/ 2 prompts typed while disconnected were not sent, and reloading discards them: copy them first\.$/
         .test(connBand(h).text), connBand(h).text);
  assert(chatText(h).includes('reloading discards them'), 'the chat was not told');
});

test('...and says it of one prompt in the singular', (h) => {
  h.win.__mods.App.send({ type: 'message', text: 'one' });
  refuse(h, 4401, 'Authentication required.');
  assert(/ A prompt typed while disconnected was not sent, and reloading discards it: copy it first\.$/
         .test(connBand(h).text), connBand(h).text);
});

test('a refusal without a reason still reads as a sentence', (h) => {
  refuse(h, 4401, '');
  assert(connBand(h).text === 'The hub refused this page’s connection: '
         + 'sign-in needed. Reload the page to sign in again.', connBand(h).text);
});

test('a prompt queued while disconnected survives a refused socket', (h) => {
  // The refused socket opens before it closes; sending the queue on open
  // would put the prompt into a socket the hub never reads.
  h.win.__mods.App.send({ type: 'message', text: 'hello' });
  const refused = h.live;
  refuse(h, 4401, 'Authentication required.');
  assert(sentOfType(refused, 'message').length === 0,
         'the queued prompt went into the refused socket');
  h.win.__mods.App.reconnect();      // signed in elsewhere, then /connect
  h.live.accept();
  hubSpeaks(h);
  const sent = sentOfType(h.live, 'message');
  assert(sent.length === 1 && sent[0].text === 'hello', JSON.stringify(sent));
});

test('a ?new=1 tab refused at first still starts its session', (h) => {
  const refused = h.live;
  refuse(h, 4401, 'Authentication required.');
  assert(sentOfType(refused, 'new').length === 0,
         'the one launch request went into the refused socket');
  h.win.__mods.App.reconnect();
  h.live.accept();
  hubSpeaks(h);
  assert(sentOfType(h.live, 'new').length === 1, 'the launch request was spent');
}, { url: 'http://localhost:8240/?new=1' });

test('a hub that shuts down says so in the lobby, and Try again retries', (h) => {
  h.live.accept();
  hubSpeaks(h);
  h.live.deliver({ type: 'server_shutdown', reason: 'bye' });
  h.live.drop(1000);
  const band = connBand(h);
  assert(band && band.text === 'The hub has shut down, so this list is no '
         + 'longer live.', band && band.text);
  assert(band.button.textContent === 'Try again', band.button.textContent);
  const before = h.sockets.length;
  band.button.click();
  assert(h.sockets.length === before + 1, 'Try again did nothing');
});

test('running out of retries says so in the lobby, and Try again retries', (h) => {
  h.exhaustRetries();
  const band = connBand(h);
  assert(band.text === 'Couldn’t reach the hub after 20 tries, so the session '
         + 'list can’t load.', band.text);
  assert(band.button.textContent === 'Try again', band.button.textContent);
  const before = h.sockets.length;
  band.button.click();
  assert(h.sockets.length === before + 1, 'Try again did nothing');
});

test('an ordinary drop is still retried', (h) => {
  h.live.accept();
  h.live.drop(1006);
  const before = h.sockets.length;
  h.advance(1500);
  assert(h.sockets.length === before + 1, 'a network drop was taken for a refusal');
});

/* ---- opening a session in its own tab --------------------------------- *
 *
 * The lobby's session titles and the ☰ Sessions control are anchors so the
 * browser can offer "open in new tab" — a long-press on a phone, ctrl or
 * middle-click on a desktop.  That capability is the whole point, so the
 * delegated handlers must swallow a *plain* click (which takes the in-place
 * path) and keep their hands off a modified one.
 */

function clickOn(el, opts) {
  const ev = new el.ownerDocument.defaultView.MouseEvent(
    'click', Object.assign({ bubbles: true, cancelable: true }, opts || {}));
  el.dispatchEvent(ev);
  return ev;
}

test('the Sessions control is a link', (h) => {
  const el = h.win.document.getElementById('sessions-btn');
  assert(el.tagName === 'A', `expected an anchor, got <${el.tagName}>`);
  assert(/lobby=1/.test(el.getAttribute('href') || ''), el.getAttribute('href'));
});

test('a plain click on Sessions is handled in-page, not followed', (h) => {
  h.live.accept();
  h.win.__mods.Lobby.open = () => {};
  const ev = clickOn(h.win.document.getElementById('sessions-btn'));
  assert(ev.defaultPrevented, 'the plain click was allowed to navigate as well');
});

test('a ctrl-click on Sessions is left to the browser', (h) => {
  // Swallowing it would take back the capability the anchor exists for.
  h.live.accept();
  const ev = clickOn(h.win.document.getElementById('sessions-btn'),
                     { ctrlKey: true });
  assert(!ev.defaultPrevented,
         'preventDefault() on a ctrl-click: no new tab after all');
});

test('a middle-click on Sessions is left to the browser', (h) => {
  h.live.accept();
  const ev = clickOn(h.win.document.getElementById('sessions-btn'),
                     { button: 1 });
  assert(!ev.defaultPrevented, 'swallowed a middle-click');
});

test('a meta-click (macOS) is left to the browser too', (h) => {
  h.live.accept();
  const ev = clickOn(h.win.document.getElementById('sessions-btn'),
                     { metaKey: true });
  assert(!ev.defaultPrevented, 'swallowed a cmd-click');
});

/* ---- the agent name ------------------------------------------------------ *
 *
 * Asked for 2026-09-24 ("update the status bar to include the agent name"),
 * after a session that should have been Lane A turned out to be going by
 * os-71 and only the model, asked, could tell.  The field shows the name other
 * sessions address this one by -- what ListAgents shows -- as the CLI itself
 * advertises it.
 */

function agentOf(h, extra) {
  h.live.accept();
  h.live.deliver({ type: 'status_update',
                   status: Object.assign({ busy_class: 'idle',
                                           busy_label: 'idle' }, extra || {}) });
  const doc = h.win.document;
  return {
    field: doc.getElementById('status-agent'),
    sep: doc.getElementById('status-agent-sep'),
    label: doc.getElementById('status-agent-label'),
  };
}

test('the agent name is shown, labelled', (h) => {
  const els = agentOf(h, { agent_name: 'Lane-A', agent_registry: 'Lane-A' });
  assert(!els.field.hidden && !els.label.hidden && !els.sep.hidden,
         'the field, its label or its separator stayed hidden');
  assert(els.field.textContent === 'Lane-A', els.field.textContent);
});

test('the name the CLI made up is shown as it is', (h) => {
  // The case the field exists for: nothing named the session, so it goes by
  // whatever the CLI chose, and that is what other sessions will call it.
  const els = agentOf(h, { agent_name: 'os-71', agent_registry: 'os-2' });
  assert(els.field.textContent === 'os-71', els.field.textContent);
});

test('an unknown name is not shown at all', (h) => {
  // Not "--": the name is read from the CLI a moment after it starts, and a
  // placeholder would read as "this session has no name".
  const els = agentOf(h, { agent_name: null });
  assert(els.field.hidden && els.label.hidden && els.sep.hidden,
         'showed an agent field with no name in it');
});

test('the field goes away when the name does', (h) => {
  const els = agentOf(h, { agent_name: 'Lane-A' });
  assert(!els.field.hidden, 'setup failed');
  agentOf(h, { agent_name: null });
  assert(els.field.hidden, 'the old name outlived the CLI that had it');
});

test('a renamed session shows its new name', (h) => {
  const els = agentOf(h, { agent_name: 'os-71' });
  agentOf(h, { agent_name: 'OS Lane A' });
  assert(els.field.textContent === 'OS Lane A', els.field.textContent);
});

test('the tooltip gives the registry name when it differs', (h) => {
  // Two registries, two names, unless --agent-name set both.
  const els = agentOf(h, { agent_name: 'os-71', agent_registry: 'os-2' });
  assert(/registry it is "os-2"/.test(els.field.title), els.field.title);
});

test('the tooltip does not repeat a registry name that is the same', (h) => {
  const els = agentOf(h, { agent_name: 'Lane-A', agent_registry: 'Lane-A',
                           agent_name_given: 'Lane-A' });
  assert(!/registry it is/.test(els.field.title), els.field.title);
  assert(/--agent-name/.test(els.field.title),
         `a name given with --agent-name is not said to be: ${els.field.title}`);
});

test('the tooltip says when the session is not in the registry', (h) => {
  // "Lane A" with its space: ListAgents allows it, the registry does not, and
  // a session outside the registry receives no halts.
  const els = agentOf(h, { agent_name: 'Lane A', agent_registry: null });
  assert(/Not in the orchestrator2 agent registry/.test(els.field.title),
         els.field.title);
  assert(/halts/.test(els.field.title), els.field.title);
});

/* ---- only a prompt typed here pulls the view down ----------------------- */

test('the echo of a prompt typed here is marked as local', (h) => {
  // Chat lets exactly this user message force the view to the bottom; every
  // other one -- queued, replayed, from another tab -- follows only a reader
  // who is already there.  The mark is what tells them apart.
  h.live.accept();
  const chat = h.win.__mods.Chat;
  const real = chat.handleMessage;
  const echoes = [];
  chat.handleMessage = (m) => {
    if (m && m.type === 'user_message') echoes.push(m);
    return real(m);
  };
  typeCommand(h, 'hello there');
  assert(echoes.length === 1, `expected one echo, got ${echoes.length}`);
  assert(echoes[0].local === true, 'the echo is not marked as typed here');
});

/* ---- timers count from when the state began ------------------------------ *
 *
 * Reported 2026-09-26: "once i even saw the bg-wait time quickly catching up
 * to present."  bg-wait showed the clock baked into the server's label -- the
 * time each snapshot was *sent* -- and a background tab the browser froze is
 * handed every snapshot it missed at once.  The server now says when the state
 * began (busy_since, epoch seconds), and the bar counts from that.
 */

function stateText(h) {
  return h.win.document.getElementById('status-state').textContent;
}

test('bg-wait counts from when it began, whatever snapshot is shown', (h) => {
  // A snapshot sent five minutes ago, processed now: its label says 0:00:30,
  // but the wait began 5m30s ago -- and that is what must be shown.
  statusOf(h, { busy_class: 'bg-wait', busy_label: 'bg wait (2) (0:00:30)',
                busy_prefix: 'bg wait (2)', busy_since: h.now / 1000 - 330 });
  assert(stateText(h) === 'bg wait (2) (0:05:30)', stateText(h));
});

test('a backlog of old snapshots does not count through old times', (h) => {
  const since = h.now / 1000 - 600;
  for (let i = 0; i < 5; i++) {
    statusOf(h, { busy_class: 'bg-wait', busy_label: `bg wait (1) (0:00:${10 + i})`,
                  busy_prefix: 'bg wait (1)', busy_since: since });
    assert(stateText(h) === 'bg wait (1) (0:10:00)',
           `snapshot ${i} showed ${stateText(h)}`);
  }
});

test('bg-wait keeps ticking between snapshots', (h) => {
  statusOf(h, { busy_class: 'bg-wait', busy_prefix: 'bg wait (1)',
                busy_since: h.now / 1000 - 60 });
  h.tickIntervals(5);
  assert(stateText(h) === 'bg wait (1) (0:01:05)', stateText(h));
});

test('a turn already under way shows how long it has been going', (h) => {
  // "working" counted from this tab's first sight of the state, so a tab opened
  // four minutes into a turn read "working (0:0:00)".
  statusOf(h, { busy_class: 'working', busy_label: 'working (0:04:00)',
                busy_prefix: 'working', busy_since: h.now / 1000 - 240 });
  assert(stateText(h) === 'working (0:04:00)', stateText(h));
});

test('a new turn restarts the clock', (h) => {
  statusOf(h, { busy_class: 'working', busy_prefix: 'working',
                busy_since: h.now / 1000 - 240 });
  statusOf(h, { busy_class: 'working', busy_prefix: 'working',
                busy_since: h.now / 1000 - 3 });
  assert(stateText(h) === 'working (0:00:03)', stateText(h));
});

test('a changed task count is shown without waiting for the next tick', (h) => {
  const since = h.now / 1000 - 60;
  statusOf(h, { busy_class: 'bg-wait', busy_prefix: 'bg wait (2)', busy_since: since });
  statusOf(h, { busy_class: 'bg-wait', busy_prefix: 'bg wait (1)', busy_since: since });
  assert(stateText(h).startsWith('bg wait (1)'), stateText(h));
});

test('an older hub without busy_since still shows its own bg-wait label', (h) => {
  // Static files are re-read per request, so this page can be newer than the
  // hub serving it.
  statusOf(h, { busy_class: 'bg-wait', busy_label: 'bg wait (2) (0:03:00)' });
  assert(stateText(h) === 'bg wait (2) (0:03:00)', stateText(h));
});

/* ---- closing the tab (static/leave_guard.js) --------------------------- */

// Whether closing the page now would ask (leave_guard.test.js checks the
// rule; these check that the page feeds it).
function closeAsks(h) {
  const e = new h.win.Event('beforeunload', { cancelable: true });
  h.win.dispatchEvent(e);
  return e.defaultPrevented;
}

test('with --confirm-close, closing a tab on a working session asks', (h) => {
  attached(h);
  statusOf(h, { busy_class: 'working', busy_label: 'working', confirm_close: true });
  assert(closeAsks(h), 'it did not ask');
  statusOf(h, { busy_class: 'idle', confirm_close: true });
  assert(!closeAsks(h), 'it asked of a session resting idle');
});

test('and not once the tab has no session', (h) => {
  attached(h);
  statusOf(h, { busy_class: 'working', busy_label: 'working', confirm_close: true });
  h.live.deliver({ type: 'session_closed', rid: 's1', message: 'closed' });
  assert(!closeAsks(h), 'a lobby tab asked');
});

test('nor when the hub sends the tab somewhere itself', (h) => {
  attached(h);
  statusOf(h, { busy_class: 'working', busy_label: 'working', confirm_close: true });
  try { h.live.deliver({ type: 'navigate', url: '/static/resume.html' }); } catch (e) { /* jsdom */ }
  assert(!closeAsks(h), "the page's own navigation asked");
});

test('nor when the page opens something in its own tab itself', (h) => {
  // The lobby opens in a tab of its own; with the popup blocked (jsdom has
  // no window.open) it opens in this one, on purpose.
  attached(h);
  statusOf(h, { busy_class: 'working', busy_label: 'working', confirm_close: true });
  try { h.win.document.getElementById('sessions-btn').click(); } catch (e) { /* jsdom */ }
  assert(!closeAsks(h), 'the page’s own navigation asked');
});

/* ---- the tab's icon (static/favicon.js) --------------------------------- */

// The colour of the tab icon's dot, or "plain" for the app's own icon.
// favicon.test.js checks the drawing; these check that the page feeds it.
// The page's stylesheet is not loaded here, so the colours are the module's
// defaults -- the default theme's.
function iconOf(h) {
  const href = h.win.document.getElementById('favicon').href;
  if (href.endsWith('/static/favicon.svg')) return 'plain';
  const svg = decodeURIComponent(href.slice(href.indexOf(',') + 1));
  const dots = [...svg.matchAll(/<circle [^>]*fill="([^"]+)"/g)];
  assert(dots.length === 1, `not one dot in: ${svg.slice(0, 120)}`);
  return dots[0][1];
}

function attached(h) {
  h.live.accept();
  h.live.deliver({ type: 'attached', session: { rid: 's1', cwd: 'D:\\x' } });
}

test('a tab starts with the plain icon', (h) => {
  assert(iconOf(h) === 'plain', iconOf(h));
});

test('the tab icon\'s dot is the colour of the state the status bar shows', (h) => {
  attached(h);
  statusOf(h, { busy_class: 'working', busy_label: 'working' });
  assert(iconOf(h) === '#0dbc79', 'working: ' + iconOf(h));
  statusOf(h, { busy_class: 'bg-wait', busy_label: 'bg wait (1)' });
  assert(iconOf(h) === '#bc3fbc', 'bg-wait: ' + iconOf(h));
  statusOf(h, { busy_class: 'compacting', busy_label: 'compacting' });
  assert(iconOf(h) === '#e5e510', 'compacting: ' + iconOf(h));
  statusOf(h, { busy_class: 'idle', wakeup_at: h.now / 1000 + 600 });
  assert(iconOf(h) === '#bc3fbc', 'waiting to loop: ' + iconOf(h));
  statusOf(h, { busy_class: 'idle' });
  assert(iconOf(h) === '#666666', 'idle: ' + iconOf(h));
});

test('nor when the tab is itself the one the page opens something in', (h) => {
  // A tab opened in place keeps its name, and window.open of that name
  // would take this very tab away.
  attached(h);
  statusOf(h, { busy_class: 'working', busy_label: 'working', confirm_close: true });
  h.win.name = 'orch2-lobby';
  const opened = [];
  h.win.open = (url, name) => { opened.push(name); return { focus() {} }; };
  try { h.win.document.getElementById('sessions-btn').click(); } catch (e) { /* jsdom */ }
  assert(opened.length === 0, 'opened by name: ' + opened.join());
  assert(!closeAsks(h), 'the page’s own navigation asked');
});

test('the status bar writes each state in its own colour', (h) => {
  attached(h);
  const colour = () => h.win.document.getElementById('status-state').style.color;
  for (const [cls, v] of [['working', '--indicator-working'], ['bg-wait', '--indicator-bg-wait'],
                          ['compacting', '--indicator-compacting'], ['error', '--system-error']]) {
    statusOf(h, { busy_class: cls, busy_label: cls });
    assert(colour() === `var(${v})`, `${cls}: ${colour()}`);
  }
  statusOf(h, { busy_class: 'idle', busy_label: 'idle' });
  assert(colour() === '', 'idle: ' + colour());
});

test('a turn with background tasks running is green, not purple', (h) => {
  attached(h);
  statusOf(h, { busy_class: 'working', busy_label: 'working', bg_count: 2 });
  assert(iconOf(h) === '#0dbc79', iconOf(h));
});

test('a dropped socket turns the dot yellow, as the status text is', (h) => {
  attached(h);
  statusOf(h, { busy_class: 'working' });
  h.live.drop();
  assert(iconOf(h) === '#e5e510', iconOf(h));
});

test('a reconnect that has given up turns it red', (h) => {
  attached(h);
  statusOf(h, { busy_class: 'working' });
  h.exhaustRetries();
  assert(iconOf(h) === '#cd3131', iconOf(h));
});

test('a tab whose session is closed goes back to the plain icon', (h) => {
  attached(h);
  statusOf(h, { busy_class: 'working' });
  h.live.deliver({ type: 'session_closed', rid: 's1', message: 'closed' });
  assert(iconOf(h) === 'plain', iconOf(h));
});

test('and keeps it when its socket drops: a lobby tab has no state to show', (h) => {
  // Nothing would ever clear a dot shown here -- a lobby tab gets no status
  // updates -- so a drop must not show one.
  attached(h);
  statusOf(h, { busy_class: 'working' });
  h.live.deliver({ type: 'session_closed', rid: 's1', message: 'closed' });
  h.live.drop();
  assert(iconOf(h) === 'plain', iconOf(h));
});

/* ---- a dropped socket resumes, and the tab keeps its name --------------- */
//
// Reported 2026-09-27: "often, a tab randomly changes its name from the session
// name to 'orchestrator2', and when i click on it, it reloads the history".
// The server half is tests/test_resume_stream.py.

function attachedAt(h, epoch, seq, extra) {
  h.live.accept();
  h.live.deliver(Object.assign(
    { type: 'attached', session: { rid: 's1', cwd: 'D:\\x' }, epoch, seq }, extra || {}));
}

function says(h, seq) {
  h.live.deliver({ type: 'assistant_text', content: 'x', delta: false, seq });
}

// The query of the socket the tab opened most recently.
function asked(h, key) {
  return new URL(h.live.url.replace(/^ws/, 'http')).searchParams.get(key);
}

function reconnects(h, code) {
  h.live.drop(code);
  h.advance(1500);
}

test('a dropped socket comes back asking to resume where the tab left off', (h) => {
  attachedAt(h, 'e1', 5);
  says(h, 6);
  says(h, 7);
  reconnects(h);
  assert(asked(h, 'rid') === 's1', 'reconnected to another session');
  assert(asked(h, 'resume') === 'e1.7', 'asked to resume from ' + asked(h, 'resume'));
});

test('the echo of its own prompt moves its place too', (h) => {
  // The broadcast of a prompt skips the tab that drew it, sending only this.
  attachedAt(h, 'e1', 5);
  h.live.deliver({ type: 'seq', seq: 9 });
  reconnects(h);
  assert(asked(h, 'resume') === 'e1.9', asked(h, 'resume'));
  assert(h.errors.length === 0, 'a seq marker reached the chat: ' + h.errors.join(' | '));
});

test('a tab that never attached does not ask to resume', (h) => {
  h.live.accept();
  reconnects(h);
  assert(asked(h, 'resume') === null, 'asked to resume ' + asked(h, 'resume'));
});

test('a resumed attach keeps the position it resumed from', (h) => {
  // The replay after it moves it on; a socket that drops again mid-replay
  // must ask again for what it has not yet shown.
  attachedAt(h, 'e1', 5);
  says(h, 6);
  reconnects(h);
  attachedAt(h, 'e1', 20, { resumed: true });
  reconnects(h);
  assert(asked(h, 'resume') === 'e1.6', asked(h, 'resume'));
});

test('a restarted hub is a new stream', (h) => {
  attachedAt(h, 'e1', 5);
  reconnects(h);
  attachedAt(h, 'e2', 3);                 // a full attach, not a resume
  reconnects(h);
  assert(asked(h, 'resume') === 'e2.3', asked(h, 'resume'));
});

test('a hub that does not number its stream is never asked to resume', (h) => {
  h.live.accept();
  h.live.deliver({ type: 'attached', session: { rid: 's1', cwd: 'D:\\x' } });
  reconnects(h);
  assert(asked(h, 'resume') === null, asked(h, 'resume'));
});

test('the reconnect says how the last socket was lost', (h) => {
  attachedAt(h, 'e1', 1);
  reconnects(h, 1006);
  assert(asked(h, 'why') === '1006', 'why=' + asked(h, 'why'));
  assert(asked(h, 'frozen') === '0', 'frozen=' + asked(h, 'frozen'));
  assert(asked(h, 'hidden') === null, 'hidden reported for a visible tab');
});

test('and whether the browser froze it, and for how long it was hidden', (h) => {
  attachedAt(h, 'e1', 1);
  h.setHidden(true);
  h.win.document.dispatchEvent(new h.win.Event('freeze'));
  h.tickIntervals(1, 300000);             // five minutes pass on Date.now()
  reconnects(h, 1006);
  assert(asked(h, 'frozen') === '1', 'frozen=' + asked(h, 'frozen'));
  assert(Number(asked(h, 'hidden')) >= 299, 'hidden=' + asked(h, 'hidden'));
});

test('it reports the loss, not how a retry then failed', (h) => {
  attachedAt(h, 'e1', 1);
  reconnects(h, 1006);                    // the loss
  const retry = h.live;
  h.live.drop(1011);                      // a retry that failed differently
  h.advance(60000);                       // >= any backoff step
  // Read from the attempt *after* the failed retry: the retry itself was
  // opened before it failed, so its URL could not have been wrong.
  assert(h.live !== retry, 'no further attempt after the failed retry');
  assert(asked(h, 'why') === '1006', 'why=' + asked(h, 'why'));
});

test('and the latest loss, not an old one', (h) => {
  attachedAt(h, 'e1', 1);
  reconnects(h, 1006);
  attachedAt(h, 'e1', 1);                 // back, and heard: nothing left to report
  reconnects(h, 1001);
  assert(asked(h, 'why') === '1001', 'why=' + asked(h, 'why'));
});

test('a dropped connection keeps the tab\'s name', (h) => {
  // The report.  The page's own "disconnected" update carries no session, and
  // was read as "no session": the tab became "orchestrator2".
  attachedAt(h, 'e1', 1);
  statusOf(h, { session_id: 'sid-1', session_title: 'OS D', cwd: 'E:\\os' });
  assert(h.win.document.title === 'OS D', 'setup: ' + h.win.document.title);
  h.live.drop();
  assert(h.win.document.title === 'OS D', 'renamed to ' + h.win.document.title);
});

test('and the rest of the status bar keeps its values', (h) => {
  attachedAt(h, 'e1', 1);
  statusOf(h, { session_id: 'sid-1', session_title: 'OS D', cwd: 'E:\\os' });
  h.live.drop();
  const doc = h.win.document;
  assert(doc.getElementById('status-session').textContent === 'OS D',
         'session field: ' + doc.getElementById('status-session').textContent);
  assert(doc.getElementById('status-cwd').textContent === 'E:\\os',
         'cwd field: ' + doc.getElementById('status-cwd').textContent);
  assert(stateText(h).startsWith('disconnected'), 'state: ' + stateText(h));
});

test('the name is kept for a reload of the tab', (h) => {
  attachedAt(h, 'e1', 1);
  statusOf(h, { session_id: 'sid-1', session_title: 'OS D' });
  const saved = JSON.parse(h.win.sessionStorage.getItem('orch2.title') || 'null');
  assert(saved && saved.rid === 's1' && saved.title === 'OS D', JSON.stringify(saved));
});

test('a reloaded tab shows its session\'s name at once', (h) => {
  // Before any socket: the browser discarded it and reloaded, or F5.
  assert(h.win.document.title === 'OS D', 'showed ' + h.win.document.title);
}, { url: 'http://localhost:8240/?rid=s1',
     session: { 'orch2.title': JSON.stringify({ rid: 's1', title: 'OS D' }) } });

test('but never another session\'s', (h) => {
  assert(h.win.document.title === 'orchestrator2', 'showed ' + h.win.document.title);
}, { url: 'http://localhost:8240/?rid=s1',
     session: { 'orch2.title': JSON.stringify({ rid: 's2', title: 'OS E' }) } });

/* ---- the hub is told when the tab is in the background ------------------ */
//
// Asked 2026-09-27: "what i would like is for orchestrator2 not to
// automatically kill a process after n seconds when a tab disconnects due to
// chrome forcing it".  Chrome only puts background tabs to sleep, so the hub
// needs to know which tabs those are (server._note_how_it_ended; the server
// half is tests/test_asleep_tab.py).

function visibilitySent(h, sock) {
  return (sock || h.live).sent.map((d) => JSON.parse(d))
    .filter((m) => m.type === 'visibility').map((m) => m.hidden);
}

test('a tab tells the hub when it goes to the background, and back', (h) => {
  attachedAt(h, 'e1', 1, { hears: ['visibility'] });
  h.setHidden(true);
  h.setHidden(false);
  const said = visibilitySent(h);
  assert(said.slice(-2).join() === 'true,false', 'sent ' + JSON.stringify(said));
});

test('and says where it stands as it attaches: it may be in the background', (h) => {
  h.setHidden(true);
  attachedAt(h, 'e1', 1, { hears: ['visibility'] });
  assert(visibilitySent(h).join() === 'true', JSON.stringify(visibilitySent(h)));
});

test('an older hub is never sent it: it would answer in the chat', (h) => {
  attachedAt(h, 'e1', 1);                 // no `hears`
  h.setHidden(true);
  h.setHidden(false);
  assert(visibilitySent(h).length === 0, JSON.stringify(visibilitySent(h)));
});

test('a new socket forgets what the last hub understood', (h) => {
  attachedAt(h, 'e1', 1, { hears: ['visibility'] });
  reconnects(h);
  h.live.accept();                        // open, but not yet attached
  h.setHidden(true);
  assert(visibilitySent(h).length === 0, JSON.stringify(visibilitySent(h)));
});

/* ---- a tab says when it really leaves ------------------------------------ */

// Reported 2026-09-28: "i never closed my 'Good Photons' tab", and its session
// was idled out.  Chrome woke the frozen tab, let it reconnect, and froze it
// again before it could say it was hidden.  So the tab now says "leaving"
// when it really goes, having declared on its connection URL that it will,
// and the hub takes any other ending for a tab asleep (server side:
// tests/test_asleep_tab.py).

function leavingSent(h, sock) {
  return (sock || h.live).sent.map((d) => JSON.parse(d))
    .filter((m) => m.type === 'leaving').length;
}

test('every socket declares that the tab says when it leaves', (h) => {
  assert(asked(h, 'bye') === '1', 'first socket: bye=' + asked(h, 'bye'));
  attachedAt(h, 'e1', 1);
  reconnects(h, 1006);
  assert(asked(h, 'bye') === '1', 'reconnect: bye=' + asked(h, 'bye'));
});

test('closing, reloading or navigating away says "leaving"', (h) => {
  attachedAt(h, 'e1', 1, { hears: ['visibility', 'leaving'] });
  h.win.dispatchEvent(new h.win.Event('pagehide'));
  assert(leavingSent(h) === 1, 'sent ' + leavingSent(h));
});

test('nothing else does: hiding or freezing is not leaving', (h) => {
  attachedAt(h, 'e1', 1, { hears: ['visibility', 'leaving'] });
  h.setHidden(true);
  h.win.document.dispatchEvent(new h.win.Event('freeze'));
  h.setHidden(false);
  assert(leavingSent(h) === 0, 'sent ' + leavingSent(h));
});

test('a hub that does not hear it is not sent it', (h) => {
  attachedAt(h, 'e1', 1, { hears: ['visibility'] });
  h.win.dispatchEvent(new h.win.Event('pagehide'));
  assert(leavingSent(h) === 0, 'sent ' + leavingSent(h));
});

test('a socket already gone is not written to', (h) => {
  attachedAt(h, 'e1', 1, { hears: ['visibility', 'leaving'] });
  const gone = h.live;
  gone.drop(1006);
  h.win.dispatchEvent(new h.win.Event('pagehide'));
  assert(leavingSent(h, gone) === 0 && h.errors.length === 0,
         'wrote to a closed socket: ' + h.errors.join(' | '));
});

/* ---- a hub that has gone leaves nothing saying "working" -------------- */

// Reported 2026-09-29: "i shut down the server, and two of my os sessions
// still said they were working. and i think the one that said the server may
// have shut down also said it was still working."

function shows(h) {
  const d = h.win.document;
  return {
    state: d.getElementById('status-state').textContent,
    indicator: d.getElementById('status-indicator').className,
    stopButton: !d.getElementById('interrupt-btn').classList.contains('hidden'),
  };
}

test('a hub that shut down mid-turn leaves the tab saying so, not "working"', (h) => {
  statusOf(h, { busy_class: 'working', busy_label: 'working', busy: true });
  h.live.deliver({ type: 'server_shutdown', reason: 'Server shut down from the lobby.' });
  // Its status ticker runs on while it stops the sessions, until it exits.
  h.live.deliver({ type: 'status_update',
                   status: { busy_class: 'working', busy_label: 'working', busy: true } });
  h.live.drop(1006);
  h.advance(60000);
  const s = shows(h);
  assert(s.state === 'server stopped', 'state reads ' + JSON.stringify(s.state));
  assert(!/working/.test(s.indicator), 'indicator ' + s.indicator);
  assert(!s.stopButton, 'the stop button is still up: nothing is running');
});

test('so does one that gave up reconnecting mid-turn', (h) => {
  statusOf(h, { busy_class: 'working', busy_label: 'working', busy: true });
  h.exhaustRetries();
  const s = shows(h);
  assert(/disconnected/.test(s.state), 'state reads ' + JSON.stringify(s.state));
  assert(!s.stopButton, 'the stop button is still up: nothing is running');
});

test('and /connect after either lets the next hub say what is running', (h) => {
  statusOf(h, { busy_class: 'working', busy_label: 'working', busy: true });
  h.live.deliver({ type: 'server_shutdown', reason: 'Server shut down.' });
  h.live.drop(1006);                      // the hub exits
  h.win.__mods.App.reconnect();           // /connect, once one is back up
  statusOf(h, { busy_class: 'working', busy_label: 'working', busy: true });
  const s = shows(h);
  assert(s.stopButton && /working/.test(s.indicator), JSON.stringify(s));
});

/* ---- one socket per tab --------------------------------------------------- */

// Reported 2026-10-02: a session "is showing a lot of things twice".  Every
// prompt, tool call, thinking block and "Turn completed" line was drawn
// twice, and streamed text was written twice into one paragraph.  The hub's
// log had the tab resuming twice, a second apart, and from then on its
// sockets always closing in pairs.  The page held two live sockets on one
// session and drew what each of them delivered.
//
// The second socket came from waking.  Chrome drops the socket of a tab it has
// frozen, and a page woken by being shown can find `readyState` CLOSED before
// it is handed the close event.  `visibilitychange` reconnected at once, as it
// should; then the old socket's close arrived, and its handler, which took any
// close for the tab's current socket's, scheduled a reconnect of its own.

function shownTimes(h, text) {
  return h.win.document.getElementById('messages').textContent.split(text).length - 1;
}

// The tab is shown while Chrome wakes it: its socket is already gone, and the
// page hears so only afterwards.  Returns the old socket.
function wakesWithDeadSocket(h) {
  const old = h.live;
  h.setHidden(true);
  old.dropUnheard(1006);
  h.setHidden(false);
  return old;
}

function info(text, seq) {
  const m = { type: 'system_msg', subtype: 'info', data: { message: text } };
  if (seq !== undefined) m.seq = seq;
  return m;
}

function snapshot(state) {
  return { type: 'status_update', status: { busy_class: state, busy_label: state } };
}

test('a close heard only after waking does not open a second socket', (h) => {
  attachedAt(h, 'e1', 5);
  const old = wakesWithDeadSocket(h);
  const fresh = h.live;
  assert(fresh !== old, 'showing the window did not reconnect');
  fresh.accept();
  old.hearClose();
  h.advance(60000);                       // any backoff it scheduled
  assert(h.live === fresh,
         `${h.sockets.length - 2} more socket(s) opened beside the live one`);
});

test('nor does it report the live connection as down', (h) => {
  attachedAt(h, 'e1', 5);
  const old = wakesWithDeadSocket(h);
  h.live.accept();
  h.live.deliver(snapshot('idle'));
  old.hearClose();
  assert(stateText(h) === 'idle', 'state reads ' + JSON.stringify(stateText(h)));
});

test('what a replaced socket still delivers is not shown', (h) => {
  // Anything queued behind its close: snapshots older than the new socket's,
  // and messages the new socket's resume sends again.
  attachedAt(h, 'e1', 5);
  const old = wakesWithDeadSocket(h);
  const fresh = h.live;
  fresh.accept();
  fresh.deliver(snapshot('working'));
  old.deliver(snapshot('idle'));
  assert(/working/.test(stateText(h)),
         'an old snapshot won: ' + JSON.stringify(stateText(h)));
  old.deliver(info('from the old socket'));
  assert(shownTimes(h, 'from the old socket') === 0, 'drew a replaced socket\'s message');
});

test('the resume after waking is drawn once', (h) => {
  // The report's shape: the same live message on both sockets.
  attachedAt(h, 'e1', 5);
  const old = wakesWithDeadSocket(h);
  const fresh = h.live;
  fresh.accept();
  fresh.deliver({ type: 'attached', session: { rid: 's1', cwd: 'D:\\x' },
                  epoch: 'e1', seq: 9, resumed: true });
  old.hearClose();
  h.advance(60000);
  for (const sock of h.sockets) {
    if (sock !== old) sock.deliver(info('Turn 21 completed', 6));
  }
  old.deliver(info('Turn 21 completed', 6));
  assert(shownTimes(h, 'Turn 21 completed') === 1,
         `drawn ${shownTimes(h, 'Turn 21 completed')} times`);
});

test('a replaced socket\'s failure is not logged as the tab\'s', (h) => {
  // Chrome fires `error` before `close` on a socket that ended abnormally.
  // For one already replaced it says nothing about the live connection.
  attachedAt(h, 'e1', 5);
  const old = wakesWithDeadSocket(h);
  h.live.accept();
  if (old.onerror) old.onerror({});
  old.hearClose();
  assert(h.errors.length === 0, 'logged: ' + h.errors.join(' | '));
});

test('a prompt sent on the replaced socket does not condemn the new one', (h) => {
  // Its ack can only come on the socket it went out on.  That socket's close
  // used to clear the watchdog; a close the tab no longer acts on must not
  // leave it armed to close the new, healthy socket for want of that ack.
  attachedAt(h, 'e1', 5);
  typeCommand(h, 'hello there');
  const old = wakesWithDeadSocket(h);
  const fresh = h.live;
  fresh.accept();
  old.hearClose();
  h.advance(10000);                       // past the watchdog's 8s
  assert(fresh.readyState === 1, 'the watchdog closed the new socket');
  assert(shownTimes(h, 'No response from the server') === 0,
         'blamed the server for the old socket\'s silence');
});

test('a socket that closes while handshaking still reconnects', (h) => {
  // The guard is "replaced", not "not yet open": a reconnect attempt that
  // fails before it opens is the tab's socket, and its close is news.
  attachedAt(h, 'e1', 5);
  h.live.drop(1006);
  h.advance(1500);
  const attempt = h.live;
  attempt.drop(1006);                     // refused before it ever opened
  h.advance(60000);
  assert(h.live !== attempt, 'a failed attempt was not retried');
});

/* A numbered message is drawn at most once.  `seq` was added so a tab can say
 * how far it got; it says just as well what the tab has already drawn. */

test('a numbered message delivered twice is drawn once', (h) => {
  attachedAt(h, 'e1', 5);
  h.live.deliver(info('said once', 6));
  h.live.deliver(info('said once', 6));
  assert(shownTimes(h, 'said once') === 1, `drawn ${shownTimes(h, 'said once')} times`);
});

test('a repeat does not move the tab back', (h) => {
  attachedAt(h, 'e1', 5);
  h.live.deliver(info('six', 6));
  h.live.deliver(info('seven', 7));
  h.live.deliver(info('six', 6));
  reconnects(h);
  assert(asked(h, 'resume') === 'e1.7', asked(h, 'resume'));
});

test('unnumbered messages are never taken for repeats', (h) => {
  attachedAt(h, 'e1', 5);
  h.live.deliver(info('said twice'));
  h.live.deliver(info('said twice'));
  assert(shownTimes(h, 'said twice') === 2, `drawn ${shownTimes(h, 'said twice')} times`);
});

test('a session switched to numbers its own stream', (h) => {
  // A position belongs to one session's stream.  After a switch a lower
  // number is the new session's news, not a repeat of the old one's.
  attachedAt(h, 'e1', 500);
  h.live.deliver({ type: 'attached', session: { rid: 's2', cwd: 'D:\\y' },
                   epoch: 'e2', seq: 3 });
  h.live.deliver(info('news from s2', 4));
  assert(shownTimes(h, 'news from s2') === 1, 'took another session\'s message for a repeat');
});

test('as does a restarted hub', (h) => {
  attachedAt(h, 'e1', 500);
  reconnects(h);
  attachedAt(h, 'e2', 3);                 // a full attach: a new stream
  h.live.deliver(info('after the restart', 4));
  assert(shownTimes(h, 'after the restart') === 1, 'took the new stream for a repeat');
});

/* ---- a resumed tab's backlog is drawn in one go -------------------------- */
//
// Reported 2026-10-10: coming back to a tab Chrome had frozen "replays the
// recent history fairly slowly".  The hub sends what the tab missed back to
// back -- 1,294 messages for one tab that morning -- and the page drew
// them a message at a time, the browser repainting in between.  Now chat.js
// holds them until the last is in (the attach says which), then draws them
// at once.

function backlog(h, from, to) {
  for (let s = from; s <= to; s++) h.live.deliver(info('missed ' + s, s));
}

function resumedAt(h, seqBefore, seqNow) {
  attachedAt(h, 'e1', seqBefore);
  reconnects(h);
  attachedAt(h, 'e1', seqNow, { resumed: true });
}

test('a resumed tab holds its backlog until the last of it is in', (h) => {
  resumedAt(h, 5, 9);
  backlog(h, 6, 8);
  assert(shownTimes(h, 'missed') === 0,
         `drew ${shownTimes(h, 'missed')} before the backlog was in`);
  backlog(h, 9, 9);
  assert(shownTimes(h, 'missed') === 4, 'drew ' + shownTimes(h, 'missed'));
});

test('...and draws it in the order it came', (h) => {
  resumedAt(h, 5, 8);
  backlog(h, 6, 8);
  const text = h.win.document.getElementById('messages').textContent;
  const at = [6, 7, 8].map(s => text.indexOf('missed ' + s));
  assert(at.every(i => i >= 0) && at[0] < at[1] && at[1] < at[2], JSON.stringify(at));
});

test('what comes after the backlog is drawn as it arrives', (h) => {
  resumedAt(h, 5, 7);
  backlog(h, 6, 7);
  h.live.deliver(info('live 8', 8));
  assert(shownTimes(h, 'live 8') === 1, 'the next message waited');
});

test('a backlog cut off by a dropped socket is drawn as far as it got', (h) => {
  // The resume position has already moved past it, so it has to be on screen.
  resumedAt(h, 5, 9);
  backlog(h, 6, 7);
  h.live.drop(1006);
  assert(shownTimes(h, 'missed') === 2, 'drew ' + shownTimes(h, 'missed'));
});

test('...and so is one whose socket is replaced before it is heard to close', (h) => {
  // A replaced socket's close is ignored (one socket per tab), so the
  // replacing has to end it.
  resumedAt(h, 5, 9);
  backlog(h, 6, 7);
  wakesWithDeadSocket(h);
  assert(shownTimes(h, 'missed') === 2, 'drew ' + shownTimes(h, 'missed'));
});

test('a backlog whose end never comes is drawn after a while', (h) => {
  resumedAt(h, 5, 9);
  backlog(h, 6, 7);
  h.advance(6000);
  assert(shownTimes(h, 'missed') === 2, 'drew ' + shownTimes(h, 'missed'));
});

// A prompt typed here is drawn by the page itself, at once.  Held, it would
// wait for the hub's next message, or for the timer.
test('a fresh attach holds nothing', (h) => {
  attachedAt(h, 'e1', 5);
  h.win.__mods.App.send({ type: 'message', text: 'typed at once' });
  assert(shownTimes(h, 'typed at once') === 1, 'held');
});

test('nor does a resume with nothing missed', (h) => {
  resumedAt(h, 5, 5);
  h.win.__mods.App.send({ type: 'message', text: 'typed at once' });
  assert(shownTimes(h, 'typed at once') === 1, 'held');
});

test('the status sent with a resume is shown while the backlog comes', (h) => {
  resumedAt(h, 5, 9);
  h.live.deliver(snapshot('working'));
  assert(/working/.test(stateText(h)), 'state reads ' + JSON.stringify(stateText(h)));
});

test('the plan field says on hover what the session is billed to', (h) => {
  attachedAt(h, 'e1', 5);
  const s = snapshot('idle');
  s.status.plan_field = 'API $0.01 spent';
  s.status.plan_title = 'Billed per token to an API key (ANTHROPIC_API_KEY).';
  h.live.deliver(s);
  const el = h.win.document.getElementById('status-plan');
  assert(el.textContent === 'API $0.01 spent', JSON.stringify(el.textContent));
  assert(el.title === s.status.plan_title, JSON.stringify(el.title));
});

test('a group opened at its header fits the thinking it hid', (h) => {
  // A backlog's one-line thinking is measured once it is all in, but not
  // inside a collapsed group, where nothing can be measured.
  const proto = h.win.HTMLElement.prototype;
  Object.defineProperty(proto, 'offsetParent', { configurable: true,
    get() { return this.isConnected && !this.closest('.collapsed') ? this.ownerDocument.body : null; } });
  Object.defineProperty(proto, 'scrollWidth', { configurable: true,
    get() { return (this.textContent || '').length * 7; } });
  Object.defineProperty(proto, 'clientWidth', { configurable: true, get() { return 140; } });
  h.win.Element.prototype.scrollIntoView = () => {};   // jsdom has none
  resumedAt(h, 5, 9);
  h.live.deliver({ type: 'thinking', content: 'short and sweet', seq: 6 });
  h.live.deliver({ type: 'tool_use', tool_use_id: 't1', name: 'Read', input: {}, seq: 7 });
  h.live.deliver({ type: 'thinking', content: 'also short', seq: 8 });
  h.live.deliver({ type: 'assistant_text', content: 'done', delta: false, seq: 9 });
  const summary = () => h.win.document.querySelector('.thinking-summary').textContent;
  assert(summary() === '(15 chars)', 'measured while shut: ' + summary());
  h.win.document.querySelector('.activity-group-toggle').click();
  assert(summary() === 'short and sweet', summary());
});

/* ---- a prompt's watchdog reads what the session did, not the bar's label -- */

// Reported 2026-12-16: "two out of two or so times i /move'd a session to a
// new account and then told it to continue there, it took a few seconds, then
// i got 'The server accepted your prompt but this session never started
// running it -- its worker may be wedged' ... and then the message worked
// anyway eventually."  The copy had taken the old account's usage limit for
// its own (test_move_account_limit.py), and the bar ranks "rate limited"
// above "working": the turn ran for 17 s before the model's first answer
// cleared the limit, and the tab, reading busy off busy_class, saw nothing
// start.  A live limit does the same to any prompt sent into it.

const WEDGED = 'may be wedged';
const NOT_STARTED = 'has not started it since its connect ended';

function sendPrompt(h, text) {
  typeCommand(h, text);
  const sent = JSON.parse(h.live.sent[h.live.sent.length - 1]);
  assert(sent.type === 'message' && sent.text === text, JSON.stringify(sent));
  return sent;
}

function ack(h, sent, disposition) {
  h.live.deliver({ type: 'prompt_ack', prompt_id: sent.prompt_id, disposition });
}

function idleSession(h) {
  attachedAt(h, 'e1', 0);
  statusOf(h, { busy_class: 'idle', busy_label: 'idle', busy: false,
                connecting: false });
}

const LIMITED = { busy_class: 'error',
                  busy_label: 'rate limited · resets Dec 20 5:00pm' };

test('a prompt that runs under a usage limit is not called wedged', (h) => {
  idleSession(h);
  statusOf(h, Object.assign({ busy: false, connecting: false }, LIMITED));
  const sent = sendPrompt(h, 'continue');
  assert(sent.prompt_id, 'no watchdog was armed: the test proves nothing');
  ack(h, sent, 'enqueued');
  // The turn runs; the bar still says rate limited until the model answers.
  statusOf(h, Object.assign({ busy: true, connecting: false }, LIMITED));
  h.advance(8000);
  assert(shownTimes(h, WEDGED) === 0, 'a running turn was called wedged');
  assert(shows(h).stopButton, 'no stop button for the running turn');
});

test('nor is one whose turn ran into the limit and ended inside the deadline', (h) => {
  idleSession(h);
  statusOf(h, Object.assign({ busy: false, connecting: false }, LIMITED));
  const sent = sendPrompt(h, 'continue');
  ack(h, sent, 'enqueued');
  statusOf(h, Object.assign({ busy: true, connecting: false }, LIMITED));
  statusOf(h, Object.assign({ busy: false, connecting: false }, LIMITED));
  h.advance(8000);
  assert(shownTimes(h, WEDGED) === 0, 'a turn that ran was called wedged');
});

test('a prompt typed while a turn runs under a limit is left to the queue', (h) => {
  // The hub queues it (a turn is running) and draws it when it sends it: drawn
  // here too, it would be shown twice.
  idleSession(h);
  statusOf(h, Object.assign({ busy: true, connecting: false }, LIMITED));
  typeCommand(h, 'and then this');
  const sent = JSON.parse(h.live.sent[h.live.sent.length - 1]);
  assert(sent.client_echoed === false && !sent.prompt_id, JSON.stringify(sent));
  assert(shownTimes(h, 'and then this') === 0, 'drawn as if it had been sent');
});

test('a prompt waiting on a connect is not called wedged while it lasts', (h) => {
  idleSession(h);
  const sent = sendPrompt(h, 'go on');
  ack(h, sent, 'enqueued');
  // Its worker found the CLI gone, and connects a new one first.
  statusOf(h, { busy_class: 'connecting', busy_label: 'connecting (3s)',
                busy: false, connecting: true });
  h.advance(60000);
  assert(shownTimes(h, WEDGED) === 0, 'a slow start was called wedged');
  // Connected, and the prompt's turn runs.
  statusOf(h, { busy_class: 'working', busy_label: 'working', busy: true,
                connecting: false });
  h.advance(60000);
  assert(shownTimes(h, WEDGED) === 0, 'a turn that ran was called wedged');
});

test('but is once the connect is over and nothing runs it', (h) => {
  idleSession(h);
  const sent = sendPrompt(h, 'go on');
  ack(h, sent, 'enqueued');
  statusOf(h, { busy_class: 'connecting', busy_label: 'connecting (3s)',
                busy: false, connecting: true });
  h.advance(60000);
  statusOf(h, { busy_class: 'idle', busy_label: 'idle', busy: false,
                connecting: false });
  h.advance(7000);
  assert(shownTimes(h, NOT_STARTED) === 0, 'the turn was not given its time to start');
  h.advance(1000);
  assert(shownTimes(h, NOT_STARTED) === 1, 'a session that never ran it went unreported');
  // The connect failed and said so, or came up without the turn: not a
  // worker to blame.
  assert(shownTimes(h, WEDGED) === 0, 'blamed a wedged worker for a connect');
});

test('a prompt watched on one session is dropped when the tab goes to another', (h) => {
  idleSession(h);
  const sent = sendPrompt(h, 'go on');
  ack(h, sent, 'enqueued');
  statusOf(h, { busy_class: 'connecting', busy_label: 'connecting (3s)',
                busy: false, connecting: true });
  h.advance(60000);
  // The user opens another session in this tab; it is idle.
  h.live.deliver({ type: 'attached', session: { rid: 's2', cwd: 'D:\\y' },
                   epoch: 'e2', seq: 0 });
  statusOf(h, { busy_class: 'idle', busy_label: 'idle', busy: false,
                connecting: false });
  h.advance(60000);
  assert(shownTimes(h, NOT_STARTED) === 0 && shownTimes(h, WEDGED) === 0,
         'the other session was told about a prompt it was never sent');
});

test('a prompt typed while disconnected keeps its watch through the next attach', (h) => {
  // The tab sends it as soon as a hub answers, before the attach it answers
  // with (here a restarted hub's, so not a resume): that attach is not
  // another session's, and must not take the watch away.
  idleSession(h);
  h.live.drop(1006);
  typeCommand(h, 'while it was down');
  h.advance(1500);                          // the backoff's next socket
  h.live.accept();
  h.live.deliver({ type: 'attached', session: { rid: 's1', cwd: 'D:\\x' },
                   epoch: 'e9', seq: 0 });
  const sent = h.live.sent.map((t) => JSON.parse(t))
    .find((m) => m.text === 'while it was down');
  assert(sent && sent.prompt_id, 'it was not sent, or not watched');
  ack(h, sent, 'enqueued');
  statusOf(h, { busy_class: 'idle', busy_label: 'idle', busy: false,
                connecting: false });
  h.advance(8000);
  assert(shownTimes(h, WEDGED) === 1, 'a prompt the session never ran went unreported');
});

test('a hub that does not say busy is read by its label', (h) => {
  // One started before this page's code, which the hub serves from disk.
  idleSession(h);
  statusOf(h, { busy_class: 'working', busy_label: 'working' });
  assert(shows(h).stopButton, 'no stop button for a turn an older hub reports');
  typeCommand(h, 'meanwhile');
  const sent = JSON.parse(h.live.sent[h.live.sent.length - 1]);
  assert(sent.client_echoed === false, 'drawn here, and again when the hub sends it');
  statusOf(h, { busy_class: 'connecting', busy_label: 'connecting (2s)' });
  typeCommand(h, 'once it is up');
  const later = JSON.parse(h.live.sent[h.live.sent.length - 1]);
  assert(later.client_echoed === false, 'a prompt typed during a connect was drawn');
});

test('nor while it connects under a limit, which the bar shows as the limit', (h) => {
  idleSession(h);
  statusOf(h, Object.assign({ busy: false, connecting: false }, LIMITED));
  const sent = sendPrompt(h, 'go on');
  ack(h, sent, 'enqueued');
  statusOf(h, Object.assign({ busy: false, connecting: true }, LIMITED));
  h.advance(60000);
  assert(shownTimes(h, WEDGED) === 0, 'a connect under a limit was called a wedge');
});

test('a prompt typed while the session connects is left to the queue', (h) => {
  idleSession(h);
  statusOf(h, Object.assign({ busy: false, connecting: true }, LIMITED));
  typeCommand(h, 'once it is up');
  const sent = JSON.parse(h.live.sent[h.live.sent.length - 1]);
  assert(sent.client_echoed === false && !sent.prompt_id, JSON.stringify(sent));
});

test('a prompt the session never starts is still called wedged', (h) => {
  idleSession(h);
  const sent = sendPrompt(h, 'hello?');
  ack(h, sent, 'enqueued');
  h.advance(8000);
  assert(shownTimes(h, WEDGED) === 1, 'the wedge this exists for went unreported');
});

/* ---- what an address asks for is asked about, unless the hub's page built it */

// A link on any web page can send a browser to ?open= or ?new=; the hub does
// what it asks at once only with the token its own page put in the link
// (server._from_the_hubs_page), and otherwise asks the page to confirm.

test('a tab sent to ?open= sends back the token its link carried', (h) => {
  h.live.accept();
  hubSpeaks(h);
  const [open] = sentOfType(h.live, 'open');
  assert(open && open.session_id === 'abc' && open.cwd === 'C:\\x'
         && open.link === 'tok-1', JSON.stringify(open));
}, { url: 'http://localhost:8240/?open=abc&cwd=C%3A%5Cx&link=tok-1' });

test('and one whose link carried none sends it empty, which the hub asks about', (h) => {
  h.live.accept();
  hubSpeaks(h);
  const [made] = sentOfType(h.live, 'new');
  assert(made && made.cwd === 'C:\\x' && made.link === '', JSON.stringify(made));
}, { url: 'http://localhost:8240/?new=1&cwd=C%3A%5Cx' });

// The hub's question, asked in the page (never window.confirm, which a
// browser may answer no to unseen in a background tab), in a modal of its
// own: its text, and its buttons.
function linkQuestion(h) {
  const d = h.win.document;
  return { open: !d.getElementById('link-modal').classList.contains('hidden'),
           text: d.getElementById('link-question').textContent,
           yes: d.getElementById('link-yes'), no: d.getElementById('link-no'),
           close: d.getElementById('link-close') };
}

function askAboutNew(h) {
  h.live.deliver({ type: 'link_confirm', message: 'This page’s address asks the hub '
                  + 'to start a new session in C:\\x. Do it?',
                  request: { type: 'new', cwd: 'C:\\x' } });
}

test('the hub asking first: the page asks, and yes sends the request again, confirmed', (h) => {
  h.live.accept();
  hubSpeaks(h);
  h.win.confirm = () => { throw new Error('window.confirm was used'); };
  const before = h.live.sent.length;
  askAboutNew(h);
  const q = linkQuestion(h);
  assert(q.open && /start a new session in C:\\x/.test(q.text), JSON.stringify(q.text));
  assert(h.live.sent.length === before, 'sent before the user answered');
  q.yes.click();
  const again = h.live.sent.slice(before).map((d) => JSON.parse(d));
  assert(again.length === 1 && again[0].type === 'new' && again[0].cwd === 'C:\\x'
         && again[0].confirmed === true, JSON.stringify(again));
  assert(!linkQuestion(h).open, 'the question stayed up');
}, { url: 'http://localhost:8240/?new=1&cwd=C%3A%5Cx' });

test('and no sends nothing, leaves the address without it and shows the lobby', (h) => {
  h.live.accept();
  hubSpeaks(h);
  const before = h.live.sent.length;
  h.live.deliver({ type: 'link_confirm', message: 'Do it?',
                  request: { type: 'open', session_id: 'abc' } });
  linkQuestion(h).no.click();
  const after = h.live.sent.slice(before).map((d) => JSON.parse(d));
  assert(!after.some((m) => m.type === 'open' || m.type === 'new'),
         'sent: ' + JSON.stringify(after));
  const q = new h.win.URL(h.win.location.href).searchParams;
  assert(!q.has('open') && !q.has('cwd') && !q.has('link'), h.win.location.href);
  const notice = h.win.document.getElementById('lobby-notice-text').textContent;
  assert(/Nothing was opened/.test(notice), notice);
}, { url: 'http://localhost:8240/?open=abc&cwd=C%3A%5Cx&link=old' });

test('closing the question is a no', (h) => {
  h.live.accept();
  hubSpeaks(h);
  const before = h.live.sent.length;
  askAboutNew(h);
  linkQuestion(h).close.click();
  const after = h.live.sent.slice(before).map((d) => JSON.parse(d));
  assert(!after.some((m) => m.type === 'new'), 'sent: ' + JSON.stringify(after));
  const notice = h.win.document.getElementById('lobby-notice-text').textContent;
  assert(/Nothing was opened/.test(notice), notice);
  assert(!linkQuestion(h).open, 'the question stayed up');
}, { url: 'http://localhost:8240/?new=1&cwd=C%3A%5Cx' });

test('and so is Escape', (h) => {
  h.live.accept();
  hubSpeaks(h);
  const before = h.live.sent.length;
  askAboutNew(h);
  h.win.document.dispatchEvent(new h.win.KeyboardEvent('keydown', { key: 'Escape' }));
  const after = h.live.sent.slice(before).map((d) => JSON.parse(d));
  assert(!after.some((m) => m.type === 'new'), 'sent: ' + JSON.stringify(after));
  assert(!linkQuestion(h).open, 'the question stayed up');
  const notice = h.win.document.getElementById('lobby-notice-text').textContent;
  assert(/Nothing was opened/.test(notice), notice);
}, { url: 'http://localhost:8240/?new=1&cwd=C%3A%5Cx' });

test('another dialog neither replaces the question nor answers it', (h) => {
  // A tool's permission request, say, which the detail modal shows.
  h.live.accept();
  hubSpeaks(h);
  askAboutNew(h);
  h.win.__mods.App.openModal('Detail', 'something else');
  h.win.document.getElementById('modal-close').click();
  const q = linkQuestion(h);
  assert(q.open && /start a new session/.test(q.text), 'the question went with it');
  assert(!sentOfType(h.live, 'new').some((m) => m.confirmed), 'answered for the user');
  const notice = h.win.document.getElementById('lobby-notice-text').textContent;
  assert(!/Nothing was opened/.test(notice), 'answered no for the user');
}, { url: 'http://localhost:8240/?new=1&cwd=C%3A%5Cx' });

test('a yes given while the socket is down goes when the hub answers again', (h) => {
  h.live.accept();
  hubSpeaks(h);
  askAboutNew(h);
  h.live.drop();                         // the phone locked meanwhile
  linkQuestion(h).yes.click();
  h.advance(1500);                       // the reconnect
  h.live.accept();
  hubSpeaks(h);
  const sent = sentOfType(h.live, 'new');
  assert(sent.length === 1 && sent[0].confirmed === true, JSON.stringify(sent));
}, { url: 'http://localhost:8240/?new=1&cwd=C%3A%5Cx' });

test('and asks for a socket, though reconnecting had given up', (h) => {
  h.live.accept();
  hubSpeaks(h);
  askAboutNew(h);
  h.exhaustRetries();
  const before = h.sockets.length;
  linkQuestion(h).yes.click();
  assert(h.sockets.length === before + 1, 'no reconnect was asked for');
  h.live.accept();
  hubSpeaks(h);
  const sent = sentOfType(h.live, 'new');
  assert(sent.length === 1 && sent[0].confirmed === true, JSON.stringify(sent));
}, { url: 'http://localhost:8240/?new=1&cwd=C%3A%5Cx' });

test('a phone\'s lobby sends the token with what it opens or starts in place', (h) => {
  // A phone: the lobby switches this tab in place, over the socket.
  Object.defineProperty(h.win.navigator, 'userAgentData',
                        { value: { mobile: true }, configurable: true });
  h.live.accept();
  h.live.deliver({ type: 'session_list', running: [], link: 'tok-3',
                   recent: [{ session_id: 'abc', cwd: 'C:\\x', title: 'T', age: '1m' }] });
  h.win.document.querySelector('#lobby-recent .lobby-item').click();
  const [open] = sentOfType(h.live, 'open');
  assert(open && open.session_id === 'abc' && open.link === 'tok-3', JSON.stringify(open));
  h.win.document.getElementById('lobby-new-cwd').value = 'C:\\y';
  h.win.document.getElementById('lobby-new-btn').click();
  const [made] = sentOfType(h.live, 'new');
  assert(made && made.cwd === 'C:\\y' && made.link === 'tok-3', JSON.stringify(made));
});

test('a tab that attached drops the token from its address', (h) => {
  h.live.accept();
  h.live.deliver({ type: 'attached', session: { rid: 's7', cwd: 'C:\\x' } });
  const q = new h.win.URL(h.win.location.href).searchParams;
  assert(q.get('rid') === 's7' && !q.has('link') && !q.has('open'), h.win.location.href);
}, { url: 'http://localhost:8240/?open=abc&link=tok-1' });

// The lobby's links: the token the hub gave its session_list.
function lobbyLinks(h, link) {
  h.live.accept();
  const list = { type: 'session_list', running: [],
                 recent: [{ session_id: 'abc', cwd: 'C:\\x', title: 'T', age: '1m' }] };
  if (link !== undefined) list.link = link;
  h.live.deliver(list);
  return h.win.document.querySelector('#lobby-recent a.lobby-item-title').getAttribute('href');
}

test("the lobby's links carry the token the hub gave it", (h) => {
  const href = lobbyLinks(h, 'tok-2');
  assert(href === '/?open=abc&cwd=C%3A%5Cx&link=tok-2', href);
  const opened = [];
  h.win.open = (url, name) => { opened.push(url); return null; };   // a blocked popup
  try {
    h.win.document.getElementById('lobby-new-cwd').value = 'C:\\y';
    h.win.document.getElementById('lobby-new-btn').click();
  } catch (e) { /* jsdom: the fallback navigation */ }
  assert(opened.length === 1 && opened[0] === '/?new=1&cwd=C%3A%5Cy&link=tok-2',
         opened.join());
});

test('and none from a hub that gives none: an older one acts on any link', (h) => {
  const href = lobbyLinks(h, undefined);
  assert(href === '/?open=abc&cwd=C%3A%5Cx', href);
});

console.log(`\n${passes}/${passes + failures} passed`);
process.exit(failures ? 1 : 0);
