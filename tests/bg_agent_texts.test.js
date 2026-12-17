/* What a background agent says reaches its row, through the page's own
 * socket handling (--bg-agent-messages).
 *
 * bg_panel.test.js drives panels.js alone.  This one drives the whole page,
 * as the browser loads it, with a fake WebSocket: the hub's messages are
 * routed by app.js, and the status update that says the option is off is
 * applied by status.js.  A tab that attaches to another session drops what
 * the last one's agents said.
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
    page = build();
    fn(page);
    console.log(`  ok    ${name}`);
  } catch (e) {
    failures++;
    console.log(`  FAIL  ${name}\n        ${e && e.message}`);
  } finally {
    if (page) page.win.close();
  }
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg || 'assertion failed');
}

function build() {
  const html = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
  const dom = new JSDOM(html, { url: 'http://localhost:8240/?rid=s1',
                                runScripts: 'outside-only' });
  const win = dom.window;
  // Nothing here waits on a timer: keep them from running at all.
  win.setTimeout = () => 0;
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
  win.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
  win.eval(SCRIPTS.map((s) => fs.readFileSync(path.join(STATIC, s), 'utf8'))
                  .join('\n;\n'));
  win.document.dispatchEvent(new win.Event('DOMContentLoaded'));
  const ws = sockets[sockets.length - 1];
  ws.readyState = 1;
  if (ws.onopen) ws.onopen({});
  const page = {
    win,
    hear(msg) { ws.onmessage({ data: JSON.stringify(msg) }); return page; },
    said(id) {
      // The line that says what its agent said last; null while it says nothing.
      const el = win.document.querySelector(`#panel-bg-body .panel-item-said[data-bg-said="${id}"]`);
      return el && el.textContent ? el : null;
    },
  };
  return page;
}

const AGENT_TU = 'toolu_agent';
const ROW = { task_id: 'a1', name: 'Probe the page', task_type: 'local_agent',
              stop_with: 'cli', tool_use_id: AGENT_TU };

function attached(rid, epoch) {
  return { type: 'attached', session: { rid }, epoch: epoch || 'e1', seq: 0 };
}
function status(more) {
  return { type: 'status_update', status: { busy: false, ...more },
           panels: { background_tasks: [ROW], completed_bg: [] } };
}
function text(n, t) {
  return { type: 'bg_agent_text', agent: AGENT_TU, n, text: t, tools: 0, cut: 0,
           first: 0 };
}

test('a text the hub sends goes to its agent\'s row, not the chat', (p) => {
  p.hear(attached('s1')).hear(status()).hear(text(0, 'Found the loop.'));
  assert(p.said('a1') && p.said('a1').textContent === 'Found the loop.',
         'not in the row');
  assert(!/Found the loop/.test(p.win.document.getElementById('messages').textContent),
         'drawn in the chat');
});

test('what the hub kept is shown on attaching', (p) => {
  p.hear(attached('s1')).hear(status()).hear({ type: 'bg_agent_texts', agents: {
    [AGENT_TU]: { first: 0, items: [{ n: 0, text: 'kept', tools: 0, cut: 0 }] } } });
  assert(p.said('a1') && p.said('a1').textContent === 'kept', 'not shown');
});

test('turned off, what was said goes', (p) => {
  p.hear(attached('s1')).hear(status()).hear(text(0, 'one'));
  p.hear(status({ bg_agent_messages: false }));
  assert(!p.said('a1'), 'still shown');
});

test('a hub that does not say keeps what was said', (p) => {
  // One started before this page's code: its status has no such field.
  p.hear(attached('s1')).hear(status()).hear(text(0, 'one'));
  p.hear(status());
  assert(p.said('a1') && p.said('a1').textContent === 'one', 'dropped');
});

test('attaching to another session drops what this one\'s agents said', (p) => {
  p.hear(attached('s1')).hear(status()).hear(text(0, 'one'));
  p.hear(attached('s2', 'e2')).hear(status());
  assert(!p.said('a1'), 'the other session\'s agent text is still shown');
});

test('a finished row dismissed in another tab goes from this one', (p) => {
  const kept = { ...ROW, status: 'completed', duration: 300, kept: true };
  p.hear(attached('s1')).hear({ type: 'status_update', status: { busy: false },
                                panels: { background_tasks: [], completed_bg: [kept] } });
  p.hear(text(0, 'Done.'));
  assert(p.said('a1'), 'the kept row shows nothing');
  p.hear({ type: 'bg_agent_dismissed', task_id: 'a1', agent: AGENT_TU });
  assert(!p.win.document.querySelector('#panel-bg-body .panel-item[data-bg-id="a1"]'),
         'still shown');
  assert(!/Done\./.test(p.win.document.getElementById('messages').textContent),
         'drawn in the chat');
});

test('dismissing every finished row is offered by what the hub hears', (p) => {
  // Said once, when the tab attaches, not in every panels snapshot; a hub
  // older than it says nothing of it, and has no route for it.
  const done = { ...ROW, status: 'completed', duration: 4, seq: 2 };
  const panels = { type: 'status_update', status: { busy: false },
                   panels: { background_tasks: [], completed_bg: [done] } };
  const offered = () => !p.win.document.querySelector('.bg-dismiss-all').hidden;
  p.hear({ ...attached('s1'), hears: ['visibility', 'leaving'] }).hear(panels);
  assert(!offered(), 'offered by a hub without the route');
  p.hear({ ...attached('s1', 'e2'), hears: ['visibility', 'leaving', 'dismiss-finished'] })
    .hear(panels);
  assert(offered(), 'not offered by a hub that takes it');
});

test('a hub that keeps them on disk sends each agent\'s latest on attaching', (p) => {
  // Nothing first, then a message an agent, as its row's line shows it.
  p.hear({ ...attached('s1'), hears: ['dismiss-finished', 'agent-texts', 'seen'] })
    .hear(status())
    .hear({ type: 'bg_agent_texts', agents: {} })
    .hear({ ...text(7, 'the latest, cut'), k: 3, count: 3, cut: 120, first: 7, dropped: 2 });
  assert(p.said('a1') && p.said('a1').textContent === 'the latest, cut…',
         p.said('a1') && p.said('a1').textContent);
});

console.log(`\n${ran - failures}/${ran} passed`);
process.exit(failures ? 1 : 0);
