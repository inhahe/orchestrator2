/* A background agent's report, word for word, in the chat
 * (--verbatim-agent-reports).
 *
 * The hub draws it each time a background agent stops -- live, and again from
 * the history -- as a block of the agent's own: who it is, how it stopped,
 * whether the report is interim (the agent waits on work of its own and will
 * report again), and the report itself, rendered as the session's replies
 * are.  tests/test_agent_reports.py is the hub's half.
 */

const { JSDOM } = require('jsdom');

const CHAT_JS = require('./chat_source');

let failures = 0;
let ran = 0;

function test(name, fn) {
  ran++;
  try {
    fn();
    console.log(`  ok    ${name}`);
  } catch (e) {
    failures++;
    console.log(`  FAIL  ${name}\n        ${e && e.message}`);
  }
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg || 'assertion failed');
}

function makePage() {
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="messages"></div></body></html>',
    { runScripts: 'outside-only' });
  const win = dom.window;
  const pending = [];
  win.setTimeout = (fn) => { pending.push(fn); return pending.length; };
  win.clearTimeout = () => {};
  win.requestAnimationFrame = (fn) => { pending.push(() => fn(0)); return pending.length; };
  win.cancelAnimationFrame = () => {};
  // An unhandled message type is a console.warn in chat.js -- make it fatal.
  win.console = Object.assign(Object.create(console), {
    warn: (...a) => { throw new Error('chat.js warned: ' + a.join(' ')); },
    error: (...a) => { throw new Error('chat.js errored: ' + a.join(' ')); },
    log: () => {},
  });
  win.eval(CHAT_JS + '\n;window.Chat = Chat;');
  win.Chat.init();
  const doc = win.document;
  return {
    doc,
    send(msg) { win.Chat.handleMessage(msg); this.flush(); },
    flush() {
      for (let guard = 0; pending.length && guard < 200; guard++) pending.shift()();
    },
    all(sel) { return Array.from(doc.querySelectorAll(sel)); },
    report() {
      const [el] = this.all('.msg-agent-report');
      assert(el, 'no report drawn');
      return el;
    },
  };
}

const REPORT = { type: 'agent_report', task_id: 'a1', name: 'Probe the page',
                 status: 'completed', interim: false, cut: 0,
                 text: 'Found it.\n\n- the loop in `page.js` never ends\n- fixed in **a1b2c3**' };

console.log('\nagent reports\n');

test('a report is drawn with whose it is', () => {
  const p = makePage();
  p.send(REPORT);
  const label = p.report().querySelector('.msg-label').textContent;
  assert(label.includes('Report from background agent') && label.includes('Probe the page'),
         `label: "${label}"`);
  assert(!/interim|failed|stopped/.test(label), `label: "${label}"`);
});

test('its words are all there, rendered as the session\'s replies are', () => {
  const p = makePage();
  p.send(REPORT);
  const content = p.report().querySelector('.msg-content');
  assert(content.querySelectorAll('li').length === 2, content.innerHTML);
  assert(content.querySelector('code').textContent === 'page.js', content.innerHTML);
  assert(content.querySelector('strong').textContent === 'a1b2c3', content.innerHTML);
  assert(/Found it\./.test(content.textContent), content.textContent);
});

test('what the agent wrote is not taken for markup of the page', () => {
  const p = makePage();
  p.send({ ...REPORT, text: 'see <img src=x onerror="window.pwned=1"> & <b>this</b>' });
  const content = p.report().querySelector('.msg-content');
  assert(!content.querySelector('img') && !content.querySelector('b'), content.innerHTML);
  assert(content.textContent.includes('<b>this</b>'), content.textContent);
});

test('an interim report says so', () => {
  const p = makePage();
  p.send({ ...REPORT, interim: true, text: 'Waiting on the build.' });
  const el = p.report();
  assert(el.classList.contains('interim'), 'not marked interim');
  assert(/interim/.test(el.querySelector('.msg-label').textContent),
         el.querySelector('.msg-label').textContent);
});

test('a failed or stopped agent says so', () => {
  const p = makePage();
  p.send({ ...REPORT, status: 'failed', text: 'boom' });
  p.send({ ...REPORT, status: 'stopped', text: 'so far' });
  const labels = p.all('.msg-agent-report .msg-label').map(e => e.textContent);
  assert(/failed$/.test(labels[0]) && /stopped$/.test(labels[1]), JSON.stringify(labels));
});

test('a report cut short says by how much', () => {
  const p = makePage();
  p.send({ ...REPORT, cut: 12345 });
  const cut = p.report().querySelector('.agent-report-cut');
  assert(cut && cut.textContent.includes('12,345'), cut && cut.textContent);
});

test('an agent with no name and no words is still shown', () => {
  const p = makePage();
  p.send({ ...REPORT, name: null, text: '' });
  const el = p.report();
  assert(/a background agent/.test(el.querySelector('.msg-label').textContent));
  assert(el.querySelector('.msg-content').textContent === '(it said nothing)');
});

test('it stands apart from the activity before it', () => {
  const p = makePage();
  p.send({ type: 'tool_use', tool_use_id: 't1', seq: 1, name: 'Read',
           header: { name: 'Read', file_path: 'a' }, input: {} });
  p.send({ type: 'tool_use', tool_use_id: 't2', seq: 2, name: 'Read',
           header: { name: 'Read', file_path: 'b' }, input: {} });
  p.send({ type: 'tool_use', tool_use_id: 't3', seq: 3, name: 'Read',
           header: { name: 'Read', file_path: 'c' }, input: {} });
  p.send({ type: 'tool_use', tool_use_id: 't4', seq: 4, name: 'Read',
           header: { name: 'Read', file_path: 'd' }, input: {} });
  p.send(REPORT);
  p.send({ type: 'tool_use', tool_use_id: 't5', seq: 5, name: 'Read',
           header: { name: 'Read', file_path: 'e' }, input: {} });
  p.send({ type: 'assistant_text', content: 'Noted.', delta: false });
  const el = p.report();
  assert(!el.closest('.activity-group'), 'the report was folded into a group');
  assert(el.classList.contains('activity-boundary'), 'a later group can take it');
});

test('history draws it as it was drawn live', () => {
  const p = makePage();
  p.send({ type: 'history', messages: [
    { type: 'user', content: 'go' },
    { ...REPORT, interim: true, is_history: true },
    { type: 'assistant', content: 'noted' },
  ] });
  const el = p.report();
  assert(el.classList.contains('interim'), 'history lost that it was interim');
  assert(el.querySelectorAll('li').length === 2, 'history lost its words');
});

console.log(`\n${ran - failures}/${ran} passed`);
process.exit(failures ? 1 : 0);
