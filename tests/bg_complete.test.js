/* A background task's end, in the chat, says how it ended.
 *
 * "killed" is what the CLI says of a task it was asked to stop -- by the
 * panel's ✕, or an interrupt -- and since the task now ends at that word, it
 * reaches the chat: a stopped task drawn as "Background task completed" with
 * a ✓ would say it finished its work.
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
  const dom = new JSDOM('<!doctype html><html><body><div id="messages"></div></body></html>',
                        { runScripts: 'outside-only' });
  const win = dom.window;
  const pending = [];
  win.setTimeout = (fn) => { pending.push(fn); return pending.length; };
  win.clearTimeout = () => {};
  win.requestAnimationFrame = (fn) => { pending.push(() => fn(0)); return pending.length; };
  win.cancelAnimationFrame = () => {};
  win.HTMLElement.prototype.scrollIntoView = () => {};
  win.eval(CHAT_JS + '\n;window.Chat = Chat;');
  win.Chat.init();
  return {
    /** The row drawn for *msg*, a bg_complete as the hub sends it. */
    row(msg) {
      win.Chat.handleMessage({ type: 'bg_complete', ...msg });
      for (let g = 0; pending.length && g < 200; g++) pending.shift()();
      return win.document.querySelector(`[data-bg-task-id="${msg.task_id}"]`);
    },
    end(status) {
      const el = this.row({ task_id: `t-${status}`, name: 'sleeper', status });
      return {
        label: el.querySelector('.tool-name').textContent,
        icon: el.querySelector('.tool-status-icon'),
      };
    },
  };
}

test('a completed task says so', () => {
  const r = makePage().end('completed');
  assert(r.label === 'Background task completed', r.label);
  assert(r.icon.classList.contains('complete'));
});

for (const status of ['killed', 'stopped', 'cancelled']) {
  test(`a task ended "${status}" says it was stopped, not completed`, () => {
    const r = makePage().end(status);
    assert(r.label === 'Background task stopped', r.label);
    assert(r.icon.classList.contains('stopped'), r.icon.className);
    assert(r.icon.textContent === '◼', r.icon.textContent);
  });
}

test('a failed task says so', () => {
  const r = makePage().end('failed');
  assert(r.label === 'Background task failed', r.label);
  assert(r.icon.classList.contains('error'));
});

// The hub sends a long output's end only, and says so in output_note
// (tool_manager.read_task_output) -- beside the output, not in it, where it
// would also be the row's one-line header.
test('an output cut short says so above it, and its header is the output', () => {
  const el = makePage().row({
    task_id: 'b1', name: 'dev server', status: 'killed',
    output: 'GET / 200\nGET /x 404\n',
    output_note: 'The first 1,934,211 bytes are not shown; all of the output is in C:\\t\\b1.output.',
  });
  // Its detail is drawn when it is opened.
  el.querySelector('.tool-header').dispatchEvent(new el.ownerDocument.defaultView.MouseEvent('click'));
  const note = el.querySelector('.tool-detail .detail-field');
  assert(note && /1,934,211 bytes are not shown/.test(note.textContent), 'no note');
  assert(note.nextElementSibling.tagName === 'PRE', 'the note is not above the output');
  const header = el.querySelector('.tool-summary').textContent;
  assert(/GET \/ 200/.test(header) && !/not shown/.test(header), header);
});

console.log(`\n${ran - failures}/${ran} passed`);
process.exit(failures ? 1 : 0);
