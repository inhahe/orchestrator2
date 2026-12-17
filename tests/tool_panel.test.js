/* The side panel's tool rows: a row is sent its summary line, and its detail
 * -- the call's input -- is read when the row is opened.
 *
 * The panels go to every tab in every status update, every two seconds while
 * anything runs, and a row carried its tool's whole input: a long Write's
 * content went to every tab again and again for as long as it ran.  Now the
 * hub sends a row its header only (state.py state_to_panels_dict, tool_manager
 * .row_header), and the page reads the detail from the chat's block of the
 * call (Chat.toolInput), which had the input once, with the call, and reads
 * the fields the hub keeps of it when asked.  A hub older than this page
 * still sends the input with the row: that is drawn where the chat has none.
 */

const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const UTIL_JS = fs.readFileSync(path.join(__dirname, '..', 'static', 'util.js'), 'utf8');
const PANELS_JS = fs.readFileSync(path.join(__dirname, '..', 'static', 'panels.js'), 'utf8');

let failures = 0;
let ran = 0;
const queue = [];

function test(name, fn) { queue.push([name, fn]); }

function assert(cond, msg) {
  if (!cond) throw new Error(msg || 'assertion failed');
}

function settle() { return new Promise(r => setImmediate(r)); }

const IDS = [
  'panel-tools-body', 'panel-tools-count', 'panel-bg-body', 'panel-bg-count',
  'panel-queue', 'panel-queue-body', 'panel-queue-count', 'panel-todos-body',
  'panel-todos-count',
];

/** A page with the panels, and a chat (Chat.toolInput) whose answers the
 *  test gives: each read waits in `reads` until it is resolved. */
function makePage({ chat = true } = {}) {
  const body = IDS.map((id) => `<div id="${id}"></div>`).join('');
  const dom = new JSDOM(`<!doctype html><html><body>${body}</body></html>`,
                        { url: 'http://localhost:8420/?rid=s7', runScripts: 'outside-only' });
  const win = dom.window;
  win.fetch = () => Promise.resolve({ json: () => Promise.resolve({ ok: true }) });
  const reads = [];
  if (chat) {
    win.Chat = {
      toolInput(id) {
        return new Promise((resolve, reject) => reads.push({ id, resolve, reject }));
      },
    };
  }
  win.eval(UTIL_JS + '\n' + PANELS_JS + '\n;globalThis.__Panels = Panels;');
  const Panels = win.__Panels;
  Panels.init();
  const page = {
    win, reads,
    show(active, completed = []) {
      Panels.update({ active_tools: active, completed_tools: completed });
      return page;
    },
    row(id) {
      return win.document.querySelector(`#panel-tools-body .panel-item[data-tool-id="${id}"]`);
    },
    detail(id) {
      return win.document.querySelector(
        `#panel-tools-body .panel-item-detail[data-tool-detail="${id}"]`);
    },
    click(id) {
      page.row(id).dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
      return page;
    },
    async answer(input) {
      reads.shift().resolve(input);
      await settle();
    },
  };
  return page;
}

const WRITE = { tool_use_id: 'w1', name: 'Write', started_at: 1,
                header: { name: 'Write', file_path: 'notes.md', line_count: 3, char_count: 9 } };
const BASH = { tool_use_id: 'b1', name: 'Bash', started_at: 1,
               header: { name: 'Bash', command_preview: 'make all', description: 'Build' } };

test('a row draws its summary line, and says it rather than an input as its title', () => {
  const p = makePage().show([WRITE, BASH]);

  assert(p.row('w1').querySelector('.item-name').textContent === 'Write notes.md',
         p.row('w1').querySelector('.item-name').textContent);
  assert(p.row('w1').title === 'Write notes.md', p.row('w1').title);
  assert(p.row('b1').title === 'Bash make all', p.row('b1').title);
  assert(!p.reads.length, 'a closed row read its input');
  assert(p.detail('w1').textContent === '', 'a closed row holds a detail');
});

test('opening a row reads its input from the chat, and shows it', async () => {
  const p = makePage().show([WRITE, BASH]);

  p.click('w1');
  assert(p.reads.length === 1 && p.reads[0].id === 'w1', JSON.stringify(p.reads));
  assert(p.detail('w1').textContent === 'loading…', p.detail('w1').textContent);
  await p.answer({ file_path: 'notes.md', content: 'a\nb\nc' });

  const shown = JSON.parse(p.detail('w1').textContent);
  assert(shown.content === 'a\nb\nc' && shown.file_path === 'notes.md', p.detail('w1').textContent);

  p.click('b1');
  await p.answer({ command: 'make all\nmake test', description: 'Build' });
  assert(p.detail('b1').textContent === 'make all\nmake test', p.detail('b1').textContent);
});

test('the detail stays through a rebuild of the panel, read once', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');
  await p.answer({ file_path: 'notes.md', content: 'kept' });

  p.show([WRITE, BASH]);

  assert(!p.reads.length, 'read again');
  assert(p.detail('w1').classList.contains('open'), 'closed by the rebuild');
  assert(JSON.parse(p.detail('w1').textContent).content === 'kept', p.detail('w1').textContent);
});

test('a row rebuilt while its input is being read gets it when it comes', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');

  p.show([WRITE, BASH]);
  assert(p.detail('w1').textContent === 'loading…', p.detail('w1').textContent);
  assert(p.reads.length === 1, `read ${p.reads.length} times`);
  await p.answer({ content: 'late' });

  assert(JSON.parse(p.detail('w1').textContent).content === 'late', p.detail('w1').textContent);
});

test('closing a row lets go of its detail; opened again, it is read again', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');
  await p.answer({ content: 'first' });

  p.click('w1');
  assert(p.detail('w1').textContent === '', 'a closed row keeps its detail');
  p.click('w1');

  assert(p.reads.length === 1, 'not read again');
  await p.answer({ content: 'second' });
  assert(JSON.parse(p.detail('w1').textContent).content === 'second');
});

test('an input that comes after its row closed is drawn nowhere', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');
  p.click('w1');

  await p.answer({ content: 'late' });

  assert(p.detail('w1').textContent === '', p.detail('w1').textContent);
});

test('a call the chat has no block of shows its line', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');

  await p.answer(null);

  assert(p.detail('w1').textContent === 'Write notes.md', p.detail('w1').textContent);
});

test('an input that could not be read says so', async () => {
  const p = makePage().show([BASH]);
  p.click('b1');

  p.reads.shift().reject(new Error('down'));
  await settle();

  assert(/Bash make all\n\(its input could not be read from the hub\)/.test(p.detail('b1').textContent),
         p.detail('b1').textContent);
});

test('from a hub older than the page, the input the row came with is shown', async () => {
  const p = makePage({ chat: false }).show([{ ...BASH, input: { command: 'make old' } }]);

  p.click('b1');
  await settle();

  assert(p.detail('b1').textContent === 'make old', p.detail('b1').textContent);
});

test('a finished row opens the same way', async () => {
  const p = makePage().show([], [{ ...WRITE, duration: 2, is_error: false }]);

  p.click('w1');
  await p.answer({ content: 'done' });

  assert(JSON.parse(p.detail('w1').textContent).content === 'done');
});

(async () => {
  for (const [name, fn] of queue) {
    ran++;
    try {
      await fn();
      console.log(`  ok    ${name}`);
    } catch (e) {
      failures++;
      console.log(`  FAIL  ${name}\n        ${e && e.message}`);
    }
  }
  console.log(`\n${ran - failures}/${ran} passed`);
  process.exit(failures ? 1 : 0);
})();
