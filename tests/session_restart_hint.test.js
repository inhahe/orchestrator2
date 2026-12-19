/* Every session tab says when a restart is under way.
 *
 * A turn started while a ⟳ Restart is under way is cut off when the new
 * server takes over, and Restart lives in the lobby.  The hub sends every
 * tab what it says of its last restart (`restart_hint {hint}`,
 * server._restart_hint): with every attach, and whenever it changes; null
 * for nothing to say.  The page shows it on a line of its own above the
 * status bar (#restart-hint, status.js restart).  The hint is the hub's,
 * the same for every session: a switch to another keeps it, a new socket
 * starts without it -- so a hub of before, which never sends one, shows
 * none -- and a hub gone (shut down, refusing the page, given up on) takes
 * it with it.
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
const REST = 'The whole notice is in ☰ Sessions until it is dismissed there.';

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
           + '\n;window.__mods = { Lobby, App };');
  win.__mods.Lobby.showReloadingAndPoll = () => {};
  win.document.dispatchEvent(new win.Event('DOMContentLoaded'));
  const page = {
    win, errors, sockets,
    get socket() { return sockets[sockets.length - 1]; },
    deliver(msg) {
      page.socket.onmessage({ data: JSON.stringify(msg) });
      return page;
    },
    attach(rid = 'R1') {
      return page.deliver({ type: 'attached', session: { rid, session_id: 'abc' },
                            epoch: 'e1', seq: 0, hears: [] });
    },
    snapshot() {
      return page.deliver({ type: 'status_update', status: STATUS, panels: {} });
    },
    // What the hub says of a restart.
    tell(hint) {
      return page.deliver({ type: 'restart_hint', hint });
    },
    open() {
      page.socket.readyState = 1;
      page.socket.onopen({});
      return page;
    },
    // The socket closes with *code*, as the browser reports it.
    drop(code = 1006) {
      page.socket.readyState = 3;
      page.socket.onclose({ code, reason: '' });
      return page;
    },
    hint() { return win.document.getElementById('restart-hint'); },
    shown() {
      const el = page.hint();
      return el && !el.hidden ? el.textContent : '';
    },
  };
  return page.open().attach();
}

console.log('\nsession restart hint\n');

test('a restart under way is shown above the status bar', (p) => {
  p.snapshot();
  assert(p.shown() === '', 'a hint before any: ' + p.shown());
  p.tell(UNDER_WAY);
  assert(p.shown() === UNDER_WAY.text, JSON.stringify(p.shown()));
  assert(p.hint().dataset.state === 'starting', p.hint().dataset.state);
  const bar = p.win.document.getElementById('status-bar');
  assert(p.hint().nextElementSibling === bar, 'not on its own line above the status bar');
});

test('a status_update says nothing of it', (p) => {
  p.tell(UNDER_WAY);
  p.snapshot();
  p.deliver({ type: 'status_update', status: STATUS });   // the bridge's own
  assert(p.shown() === UNDER_WAY.text, 'dropped by a status_update');
});

test('called off, it says why and where the whole notice is, then goes', (p) => {
  p.tell(UNDER_WAY);
  const el = p.hint();
  p.tell(CALLED_OFF);
  assert(p.hint() === el, 'made afresh');
  // In words, not a tooltip: a phone shows none.
  assert(p.shown() === CALLED_OFF.text + ' ' + REST, JSON.stringify(p.shown()));
  assert(el.dataset.state === 'called_off', el.dataset.state);
  p.tell(null);
  assert(p.shown() === '', 'still says: ' + p.shown());
  assert(el.dataset.state === '', 'kept its state: ' + el.dataset.state);
  // ...and one under way after it is not drawn as called off.
  p.tell(UNDER_WAY);
  assert(el.dataset.state === 'starting' && p.shown() === UNDER_WAY.text,
         el.dataset.state + ' ' + p.shown());
});

test('a switch to another session keeps it', (p) => {
  p.tell(UNDER_WAY);
  p.attach('R2').snapshot();
  assert(p.shown() === UNDER_WAY.text, 'lost on a switch: ' + p.shown());
  // The hub's hint, queued for a tab behind on its socket, can come before
  // the attach it was sent after: a newer one waiting replaces the older in
  // its place.
  p.tell(CALLED_OFF).attach('R1').snapshot();
  assert(p.shown().startsWith(CALLED_OFF.text), 'lost to the attach after it: ' + p.shown());
});

test('a hub of before: no hint, nothing broken', (p) => {
  p.snapshot();
  p.deliver({ type: 'status_update', status: STATUS });
  assert(p.shown() === '', 'a hint from a hub that sent none');
  assert(p.hint().hidden, 'shown');
});

test('a new socket starts without it: a hub of before taking over shows none', (p) => {
  // The tab reconnected rather than reloaded, onto older code.
  p.tell(UNDER_WAY).drop();
  p.win.__mods.App.reconnect();
  assert(p.sockets.length === 2, 'no new socket');
  p.open().attach().snapshot();
  assert(p.shown() === '', 'a hint from a hub now gone: ' + p.shown());
  // Its own hub, reconnected to, says it again.
  p.tell(UNDER_WAY);
  assert(p.shown() === UNDER_WAY.text, 'not shown on the new socket');
});

test('a hub shut down takes it with it, and says no more', (p) => {
  p.tell(UNDER_WAY);
  p.deliver({ type: 'server_shutdown', reason: 'Server shut down.' });
  assert(p.shown() === '', 'still restarting a hub that stopped: ' + p.shown());
  p.tell(UNDER_WAY);
  assert(p.shown() === '', 'shown by a hub that said it is going');
});

test('a hub that refuses the page takes it with it', (p) => {
  p.tell(UNDER_WAY).drop(4400);
  assert(p.shown() === '', 'still says: ' + p.shown());
});

test('a hub given up on takes it with it', (p) => {
  p.tell(UNDER_WAY);
  // Each close schedules a retry, which never runs here: MAX_RECONNECT_ATTEMPTS
  // of them, and one more.
  for (let i = 0; i <= 20; i++) p.drop();
  const dot = p.win.document.getElementById('status-indicator');
  assert(/shutdown/.test(dot.className), 'not given up on: ' + dot.className);
  assert(p.shown() === '', 'still says: ' + p.shown());
});

test('a hint the page cannot read is none', (p) => {
  for (const bad of ['under way', 7, { state: 'starting' }, { text: 3 }, [], { text: '' }]) {
    p.tell(UNDER_WAY);
    p.tell(bad);
    assert(p.hint().hidden && p.shown() === '',
           'shown for ' + JSON.stringify(bad) + ': ' + JSON.stringify(p.hint().textContent));
  }
});

console.log(`\n${ran - failures}/${ran} passed`);
process.exit(failures ? 1 : 0);
