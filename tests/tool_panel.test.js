/* The side panels' rows: a row is sent what it draws, and what it shows when
 * opened -- a tool call's input, a background task's whole command -- is read
 * from the hub then.
 *
 * The panels go to every tab in every status update, every two seconds while
 * anything runs, and a row carried its tool's whole input, or its task's
 * whole command: a long Write's content went to every tab again and again for
 * as long as it ran.  Now the hub sends a tool's row its header only (state.py
 * state_to_panels_dict, tool_manager.row_header) and a task's row its command
 * cut, saying how much is left out (_row_command); opening a row reads the
 * rest (POST /api/text/page, kinds tool-input and task-command), which the hub
 * makes from its own state: it holds both whole while a panel shows them.  A
 * hub older than this page knows no such kinds, and sent the row its input
 * and command whole: those are drawn.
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

/** A page with the panels and a hub behind fetch: each request recorded
 *  (`posts`), and answered at once by `answers[url]` (a function of its
 *  body) if given, else when the test replies (`reply`). */
function makePage() {
  const body = IDS.map((id) => `<div id="${id}"></div>`).join('');
  const dom = new JSDOM(`<!doctype html><html><body>${body}</body></html>`,
                        { url: 'http://localhost:8420/?rid=s7', runScripts: 'outside-only' });
  const win = dom.window;
  const posts = [];
  const answers = {};
  const waiting = [];
  win.fetch = (url, opts) => {
    const req = JSON.parse(opts.body);
    posts.push({ url, body: req });
    if (answers[url]) return Promise.resolve({ json: () => Promise.resolve(answers[url](req)) });
    return new Promise(resolve => waiting.push({ url, body: req, resolve }));
  };
  win.eval(UTIL_JS + '\n' + PANELS_JS + '\n;globalThis.__Panels = Panels;');
  const Panels = win.__Panels;
  Panels.init();
  const page = {
    win, posts, answers, waiting,
    held() { return Panels.held(); },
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
    /** Answer the oldest request still waiting with *answer*. */
    async reply(answer) {
      waiting.shift().resolve({ json: () => Promise.resolve(answer) });
      await settle();
    },
    showBg(running, completed = []) {
      Panels.update({ background_tasks: running, completed_bg: completed });
      return page;
    },
    bgRow(id) {
      return win.document.querySelector(`#panel-bg-body .panel-item[data-bg-id="${id}"]`);
    },
    bgCommand(id) {
      return win.document.querySelector(
        `#panel-bg-body .panel-item-detail[data-bg-detail="${id}"] pre`).textContent;
    },
    clickBg(id) {
      page.bgRow(id).dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
      return page;
    },
  };
  return page;
}

/** The hub's answer to a read of *text*, whole, one page. */
function doc(text) {
  return { ok: true, items: [{ n: 0, text, rest: 0 }], more: false, rest: 0, cursor: 1 };
}

const WRITE = { tool_use_id: 'w1', name: 'Write', started_at: 1,
                header: { name: 'Write', file_path: 'notes.md', line_count: 3, char_count: 9 } };
const BASH = { tool_use_id: 'b1', name: 'Bash', started_at: 1,
               header: { name: 'Bash', command_preview: 'make all', description: 'Build' } };

// --- a tool call's row -------------------------------------------------------------

test('a row draws its summary line, and says it rather than an input as its title', () => {
  const p = makePage().show([WRITE, BASH]);

  assert(p.row('w1').querySelector('.item-name').textContent === 'Write notes.md',
         p.row('w1').querySelector('.item-name').textContent);
  assert(p.row('w1').title === 'Write notes.md', p.row('w1').title);
  assert(p.row('b1').title === 'Bash make all', p.row('b1').title);
  assert(!p.posts.length, 'a closed row read its input');
  assert(p.detail('w1').textContent === '', 'a closed row holds a detail');
});

test('opening a row reads its input from the hub, and shows it', async () => {
  const p = makePage().show([WRITE, BASH]);

  p.click('w1');
  assert(p.posts.length === 1 && p.posts[0].url === '/api/text/page', JSON.stringify(p.posts));
  const asked = p.posts[0].body;
  assert(asked.kind === 'tool-input' && asked.key === 'w1' && asked.rid === 's7',
         JSON.stringify(asked));
  assert(p.detail('w1').textContent === 'loading…', p.detail('w1').textContent);
  await p.reply(doc(JSON.stringify({ file_path: 'notes.md', content: 'a\nb\nc' })));

  const shown = JSON.parse(p.detail('w1').textContent);
  assert(shown.content === 'a\nb\nc' && shown.file_path === 'notes.md', p.detail('w1').textContent);

  p.click('b1');
  await p.reply(doc(JSON.stringify({ command: 'make all\nmake test', description: 'Build' })));
  assert(p.detail('b1').textContent === 'make all\nmake test', p.detail('b1').textContent);
});

test('the detail stays through a rebuild of the panel, read once', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');
  await p.reply(doc(JSON.stringify({ file_path: 'notes.md', content: 'kept' })));

  p.show([WRITE, BASH]);

  assert(p.posts.length === 1, 'read again');
  assert(p.detail('w1').classList.contains('open'), 'closed by the rebuild');
  assert(JSON.parse(p.detail('w1').textContent).content === 'kept', p.detail('w1').textContent);
});

test('a row rebuilt while its input is being read gets it when it comes', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');

  p.show([WRITE, BASH]);
  assert(p.detail('w1').textContent === 'loading…', p.detail('w1').textContent);
  assert(p.posts.length === 1, `read ${p.posts.length} times`);
  await p.reply(doc(JSON.stringify({ content: 'late' })));

  assert(JSON.parse(p.detail('w1').textContent).content === 'late', p.detail('w1').textContent);
});

test('closing a row lets go of its detail; opened again, it is read again', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');
  await p.reply(doc(JSON.stringify({ content: 'first' })));

  assert(p.held().toolDetails === 1, JSON.stringify(p.held()));
  p.click('w1');
  assert(p.detail('w1').textContent === '', 'a closed row keeps its detail');
  assert(p.held().toolDetails === 0, `a closed row holds ${JSON.stringify(p.held())}`);
  p.click('w1');

  assert(p.posts.length === 2, 'not read again');
  await p.reply(doc(JSON.stringify({ content: 'second' })));
  assert(JSON.parse(p.detail('w1').textContent).content === 'second');
});

test('an input that comes after its row closed is drawn nowhere', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');
  p.click('w1');

  await p.reply(doc(JSON.stringify({ content: 'late' })));

  assert(p.detail('w1').textContent === '', p.detail('w1').textContent);
});

test('a call the hub shows no longer shows its line', async () => {
  const p = makePage().show([WRITE]);
  p.click('w1');

  await p.reply({ ok: false, error: 'not kept' });

  assert(p.detail('w1').textContent === 'Write notes.md', p.detail('w1').textContent);
});

test('an input that could not be read says so', async () => {
  const p = makePage().show([BASH]);
  p.click('b1');

  await p.reply({ ok: false, error: 'down' });

  assert(p.detail('b1').textContent === 'Bash make all\n(its input could not be read from the hub)',
         p.detail('b1').textContent);
});

test('from a hub older than the page, the input the row came with is shown', async () => {
  const p = makePage().show([{ ...BASH, input: { command: 'make old' } }]);

  p.click('b1');
  await p.reply({ ok: false, error: 'kind and key required' });

  assert(p.detail('b1').textContent === 'make old', p.detail('b1').textContent);
});

test('a finished row opens the same way', async () => {
  const p = makePage().show([], [{ ...WRITE, duration: 2, is_error: false }]);

  p.click('w1');
  await p.reply(doc(JSON.stringify({ content: 'done' })));

  assert(JSON.parse(p.detail('w1').textContent).content === 'done');
});

// --- a background task's command -----------------------------------------------
// A background shell task's row is sent its command whole up to 1,000
// characters; a longer one comes cut, saying how many characters are left out
// (state.py _row_command), and opening the row reads the whole.

const START = 'for f in *; do echo $f; done # ' + 'c'.repeat(969);
const WHOLE = START + 'd'.repeat(500);
const LONG = { task_id: 'k1', name: 'Loop', task_type: 'local_bash', stop_with: 'process',
               tool_use_id: 'u1', command: START, command_more: 500 };

test('a command sent cut shows its start, and how much more there is', () => {
  const p = makePage().showBg([LONG]);

  assert(p.bgCommand('k1') === `${START}… (500 more characters)`, p.bgCommand('k1').slice(-40));
  assert(!p.posts.length, 'read while closed');
});

test('opening its row reads the whole from the hub, by its task', async () => {
  const p = makePage();
  p.answers['/api/text/page'] = () => doc(WHOLE);
  p.showBg([LONG]);

  p.clickBg('k1');
  assert(/loading…\)$/.test(p.bgCommand('k1')), p.bgCommand('k1').slice(-40));
  await settle();

  const asked = p.posts[0];
  assert(asked.url === '/api/text/page' && asked.body.kind === 'task-command'
         && asked.body.key === 'k1', JSON.stringify(asked));
  assert(p.bgCommand('k1') === WHOLE, p.bgCommand('k1').slice(-40));
});

test('the whole stays through a rebuild, and goes when the row closes', async () => {
  const p = makePage();
  p.answers['/api/text/page'] = () => doc(WHOLE);
  p.showBg([LONG]);
  p.clickBg('k1');
  await settle();

  p.showBg([{ ...LONG, stall_note: 'no output for 20m' }]);
  assert(p.bgCommand('k1') === WHOLE, 'lost in the rebuild');
  assert(p.posts.length === 1, 'read again');

  p.clickBg('k1');
  assert(p.bgCommand('k1') === `${START}… (500 more characters)`, p.bgCommand('k1').slice(-40));
  assert(p.held().bgCommands === 0, `a closed row holds ${JSON.stringify(p.held())}`);
});

test('a whole that comes after its row closed is drawn nowhere', async () => {
  const p = makePage();
  p.answers['/api/text/page'] = () => doc(WHOLE);
  p.showBg([LONG]);

  p.clickBg('k1');
  p.clickBg('k1');
  await settle();

  assert(p.bgCommand('k1') === `${START}… (500 more characters)`, p.bgCommand('k1').slice(-40));
});

test('what the hub no longer has, or could not give, is said', async () => {
  const p = makePage();
  p.answers['/api/text/page'] = () => ({ ok: false, error: 'not kept' });
  p.showBg([LONG]);
  p.clickBg('k1');
  await settle();
  assert(/500 more characters: the hub no longer keeps the rest\)$/.test(p.bgCommand('k1')),
         p.bgCommand('k1').slice(-60));

  const q = makePage();
  q.answers['/api/text/page'] = () => ({ ok: false, error: 'down' });
  q.showBg([LONG]);
  q.clickBg('k1');
  await settle();
  assert(/500 more characters: the rest could not be read from the hub\)$/.test(q.bgCommand('k1')),
         q.bgCommand('k1').slice(-60));
});

test('a command sent whole is not read, nor one from an older hub', async () => {
  const p = makePage().showBg([{ ...LONG, command: 'make all', command_more: undefined },
                               { ...LONG, task_id: 'k2', command: WHOLE, command_more: undefined }]);

  p.clickBg('k1');
  p.clickBg('k2');
  await settle();

  assert(!p.posts.length, 'read');
  assert(p.bgCommand('k1') === 'make all' && p.bgCommand('k2') === WHOLE);
});

test('a finished row\'s command is read the same way', async () => {
  const p = makePage();
  p.answers['/api/text/page'] = () => doc(WHOLE);
  p.showBg([], [{ ...LONG, status: 'completed', duration: 3 }]);

  p.clickBg('k1');
  await settle();

  assert(p.bgCommand('k1') === WHOLE, p.bgCommand('k1').slice(-40));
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
