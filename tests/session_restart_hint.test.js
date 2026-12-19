/* Every session tab says when a restart is under way.
 *
 * A turn started while a ⟳ Restart is under way is cut off when the new
 * server takes over, and Restart lives in the lobby.  The hub puts what it
 * says of its last restart in the status snapshots it sends a session's
 * tabs (`restart`, server._restart_hint): null for nothing to say; a
 * status_update without the key -- the bridge's own, or any from a hub of
 * before -- says nothing of it.  The page shows it on a line of its own
 * above the status bar (#restart-hint, status.js restart), and drops it
 * when the tab attaches, so that a hub of before taking over leaves none.
 *
 * Drives the real index.html and every script it loads, with a fake
 * WebSocket; the hub's side is tests/test_restart_hint.py.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const STATIC = path.join(__dirname, '..', 'static');
const SCRIPTS = ['util.js', 'favicon.js', 'leave_guard.js', 'diff.js', 'status.js', 'panels.js',
                 'commands.js', 'usage.js', 'vendor/markdown-it.min.js', 'chat.js',
                 'lobby.js', 'move.js', 'app.js'];

let failures = 0;
let ran = 0;

function test(name, fn) {
  ran++;
  let page;
  try {
    page = makePage();
    fn(page);
    assert(page.errors.length === 0, 'console errors: ' + page.errors.join(' | '));
    console.log('  ok    ' + name);
  } catch (e) {
    failures++;
    console.log('  FAIL  ' + name + '\n          ' + (e && e.message));
  } finally {
    if (page) page.win.close();
  }
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg || 'assertion failed');
}

const UNDER_WAY = {
  state: 'starting',
  text: 'Restarting the server… a turn started now may be cut off when the new '
    + 'one takes over.',
};
const CALLED_OFF = {
  state: 'called_off',
  text: 'Restart called off: the new server did not say it was ready within 120 s. '
    + 'This server goes on serving port 8420.',
};

const STATUS = { busy_class: 'idle', busy_label: 'idle', session_id: 'abc', busy: false };

/* A session tab, its socket open and attached to session R1. */
function makePage() {
  const html = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
  const dom = new JSDOM(html, { url: 'http://localhost:8240/?rid=R1',
                                runScripts: 'outside-only' });
  const win = dom.window;
  win.setTimeout = () => 0;            // no reconnect, poll or watchdog runs
  win.clearTimeout = () => {};
  win.setInterval = () => 0;
  win.clearInterval = () => {};
  const sockets = [];
  class FakeWebSocket {
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      this.sent = [];
      sockets.push(this);
    }
    send(data) { this.sent.push(data); }
    close() { this.readyState = 3; }
  }
  FakeWebSocket.CONNECTING = 0;
  FakeWebSocket.OPEN = 1;
  FakeWebSocket.CLOSING = 2;
  FakeWebSocket.CLOSED = 3;
  win.WebSocket = FakeWebSocket;
  const errors = [];
  win.console = Object.assign(Object.create(console), {
    error: (...a) => { errors.push(a.join(' ')); },
    warn: (...a) => { errors.push(a.join(' ')); },
    log: () => {},
  });
  win.addEventListener('error', (e) => errors.push(e.message));
  // One eval: each module is a top-level `const`, shared as the page's
  // scripts share it.
  win.eval(SCRIPTS.map((s) => fs.readFileSync(path.join(STATIC, s), 'utf8')).join('\n;\n')
           + '\n;window.__mods = { Lobby };');
  win.__mods.Lobby.showReloadingAndPoll = () => {};
  win.document.dispatchEvent(new win.Event('DOMContentLoaded'));
  const page = {
    win, errors,
    get socket() { return sockets[sockets.length - 1]; },
    deliver(msg) {
      page.socket.onmessage({ data: JSON.stringify(msg) });
      return page;
    },
    attach() {
      return page.deliver({ type: 'attached', session: { rid: 'R1', session_id: 'abc' },
                            epoch: 'e1', seq: 0, hears: [] });
    },
    // A status snapshot; *restart* left out is one that says nothing of it.
    snapshot(restart) {
      const msg = { type: 'status_update', status: STATUS, panels: {} };
      if (arguments.length) msg.restart = restart;
      return page.deliver(msg);
    },
    hint() { return win.document.getElementById('restart-hint'); },
    shown() {
      const el = page.hint();
      return el && !el.hidden ? el.textContent : '';
    },
  };
  page.socket.readyState = 1;
  page.socket.onopen({});
  return page.attach();
}

console.log('\nsession restart hint\n');

test('a restart under way is shown above the status bar', (p) => {
  assert(p.shown() === '', 'a hint before any: ' + p.shown());
  p.snapshot(UNDER_WAY);
  assert(p.shown() === UNDER_WAY.text, JSON.stringify(p.shown()));
  assert(p.hint().dataset.state === 'starting', p.hint().dataset.state);
  const bar = p.win.document.getElementById('status-bar');
  assert(p.hint().nextElementSibling === bar, 'not on its own line above the status bar');
});

test('a status_update that says nothing of it leaves it', (p) => {
  p.snapshot(UNDER_WAY);
  p.snapshot();                                  // the bridge's own
  p.deliver({ type: 'status_update', status: STATUS });
  assert(p.shown() === UNDER_WAY.text, 'dropped by an update without the key');
});

test('called off, it says why, and goes when the hub says nothing more', (p) => {
  p.snapshot(UNDER_WAY);
  const el = p.hint();
  p.snapshot(CALLED_OFF);
  assert(p.hint() === el, 'made afresh');
  assert(p.shown() === CALLED_OFF.text, JSON.stringify(p.shown()));
  assert(el.dataset.state === 'called_off', el.dataset.state);
  assert(/Sessions/.test(el.title), 'no word of where the rest is: ' + el.title);
  p.snapshot(null);
  assert(p.shown() === '', 'still says: ' + p.shown());
  assert(el.dataset.state === '' && el.title === '', 'kept its state: ' + el.dataset.state);
  // ...and one under way after it is not drawn as called off.
  p.snapshot(UNDER_WAY);
  assert(el.dataset.state === 'starting' && el.title === '', el.dataset.state + ' ' + el.title);
});

test('a tab that connects while one is under way shows it with its first snapshot', (p) => {
  // makePage attached; the hub's first snapshot follows.
  p.snapshot(UNDER_WAY);
  assert(p.shown() === UNDER_WAY.text, JSON.stringify(p.shown()));
  // Reconnected, the hub's snapshot after the attach says it still.
  p.attach().snapshot(UNDER_WAY);
  assert(p.shown() === UNDER_WAY.text, 'lost on a reconnect');
});

test('a hub of before: no hint, nothing broken', (p) => {
  p.snapshot();
  p.deliver({ type: 'status_update', status: STATUS });
  assert(p.shown() === '', 'a hint from a hub that sent none');
  assert(p.hint().hidden, 'shown');
});

test('a hub of before taking over from one that told drops it', (p) => {
  // A restart into older code, the tab reconnected rather than reloaded.
  p.snapshot(UNDER_WAY);
  p.attach().snapshot();
  assert(p.shown() === '', 'a hint from a hub now gone: ' + p.shown());
});

test('a hint the page cannot read is none', (p) => {
  for (const bad of ['under way', 7, { state: 'starting' }, { text: 3 }, [], { text: '' }]) {
    p.snapshot(UNDER_WAY);
    p.snapshot(bad);
    assert(p.hint().hidden && p.shown() === '',
           'shown for ' + JSON.stringify(bad) + ': ' + JSON.stringify(p.hint().textContent));
  }
});

console.log(`\n${ran - failures}/${ran} passed`);
process.exit(failures ? 1 : 0);
