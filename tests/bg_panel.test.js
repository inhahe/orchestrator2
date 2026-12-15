/* The background-task panel: what a running task is doing, and how to stop it.
 *
 * A background agent's own messages are not drawn in the chat -- they are no
 * turn of the session, and its history does not have them -- so its row is
 * where the user sees what it is doing: the CLI's words for its current step
 * (task_progress), kept beside a stall note.  And it is where the user stops
 * one: every running row has a ✕, which kills the process tree the hub
 * identified, or, for a task with none (a background agent has no process of
 * its own), asks the CLI to stop it.
 */

const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const PANELS_JS = fs.readFileSync(
  path.join(__dirname, '..', 'static', 'panels.js'), 'utf8');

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

const IDS = [
  'panel-tools-body', 'panel-tools-count', 'panel-bg-body', 'panel-bg-count',
  'panel-queue', 'panel-queue-body', 'panel-queue-count', 'panel-todos-body',
  'panel-todos-count',
];

function makePage() {
  const body = IDS.map((id) => `<div id="${id}"></div>`).join('');
  const dom = new JSDOM(`<!doctype html><html><body>${body}</body></html>`,
                        { url: 'http://localhost:8420/?rid=s7',
                          runScripts: 'outside-only', pretendToBeVisual: false });
  const win = dom.window;
  const posts = [];
  win.fetch = (url, opts) => {
    posts.push({ url, body: JSON.parse(opts.body) });
    return Promise.resolve({ json: () => Promise.resolve({ ok: true }) });
  };
  win.eval(PANELS_JS + '\n;globalThis.__Panels = Panels;');
  const Panels = win.__Panels;
  Panels.init();
  return {
    win, Panels, posts,
    show(tasks, completed) {
      Panels.update({ background_tasks: tasks, completed_bg: completed || [] });
      return this;
    },
    row(id) {
      return win.document.querySelector(`#panel-bg-body .panel-item[data-bg-id="${id}"]`);
    },
  };
}

const AGENT = {
  task_id: 'a1', name: 'Video transport for element designer',
  task_type: 'local_agent', stop_with: 'cli',
  activity: 'Running mcp__playwright__browser_close',
};
const SHELL = {
  task_id: 'b1', name: 'Serve the designer folder', task_type: 'local_bash',
  command: 'python -m http.server 8731', stop_with: 'process',
};

test('a running agent shows what it is doing', () => {
  const p = makePage().show([AGENT]);
  const act = p.row('a1').querySelector('.item-activity');
  assert(act, 'no activity on the row');
  assert(act.textContent === AGENT.activity, `activity reads "${act.textContent}"`);
});

test('a new step replaces the old one', () => {
  const p = makePage().show([AGENT]);
  p.show([{ ...AGENT, activity: 'Running npm test' }]);
  const act = p.row('a1').querySelector('.item-activity');
  assert(act && act.textContent === 'Running npm test',
         'the row kept showing the step before');
});

test('a quiet task keeps what it was last doing beside the stall note', () => {
  const p = makePage().show([{ ...AGENT, stall_note: 'no progress for 29m' }]);
  const row = p.row('a1');
  assert(row.querySelector('.item-activity'), 'the last step went missing');
  const note = row.querySelector('.item-note');
  assert(note && note.textContent === 'no progress for 29m', 'the stall note went missing');
});

test('every running task has a stop button', () => {
  const p = makePage().show([AGENT, SHELL]);
  assert(p.row('a1').querySelector('.bg-kill-btn'), 'an agent cannot be stopped');
  assert(p.row('b1').querySelector('.bg-kill-btn'), 'a shell cannot be stopped');
});

test('the button says how it stops the task', () => {
  const p = makePage().show([AGENT, SHELL]);
  const agentTitle = p.row('a1').querySelector('.bg-kill-btn').title;
  const shellTitle = p.row('b1').querySelector('.bg-kill-btn').title;
  assert(/Claude Code/.test(agentTitle), `agent's button: "${agentTitle}"`);
  assert(/process tree/.test(shellTitle), `shell's button: "${shellTitle}"`);
});

test('a task whose process is found later gets the button for that', () => {
  const p = makePage().show([{ ...SHELL, stop_with: 'cli' }]);
  p.show([SHELL]);
  const title = p.row('b1').querySelector('.bg-kill-btn').title;
  assert(/process tree/.test(title), `still "${title}"`);
});

test('stopping an agent asks the hub for it, in this session', () => {
  const p = makePage().show([AGENT]);
  p.row('a1').querySelector('.bg-kill-btn').click();
  assert(p.posts.length === 1, `${p.posts.length} requests`);
  assert(p.posts[0].url === '/api/bg/kill', p.posts[0].url);
  assert(p.posts[0].body.task_id === 'a1' && p.posts[0].body.rid === 's7',
         JSON.stringify(p.posts[0].body));
});

test('a finished task has neither a button nor a step', () => {
  const p = makePage().show([], [{ ...AGENT, status: 'completed', duration: '0:12' }]);
  const row = p.row('a1');
  assert(row, 'the finished row is not shown');
  assert(!row.querySelector('.bg-kill-btn'), 'a finished task offers a stop');
  assert(!row.querySelector('.item-activity'), 'a finished task shows a step');
});

console.log(`\n${ran - failures}/${ran} passed`);
process.exit(failures ? 1 : 0);
