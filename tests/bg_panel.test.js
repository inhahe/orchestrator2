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

// Loaded as the page loads them: util.js first.
const UTIL_JS = fs.readFileSync(
  path.join(__dirname, '..', 'static', 'util.js'), 'utf8');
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
  const asked = [];
  win.fetch = (url, opts) => {
    posts.push({ url, body: JSON.parse(opts.body) });
    return Promise.resolve({ json: () => Promise.resolve({ ok: true }) });
  };
  const page = {
    win, posts, asked, answer: true,
    show(tasks, completed, more) {
      this.Panels.update({ background_tasks: tasks, completed_bg: completed || [],
                           ...more });
      return this;
    },
    row(id) {
      return win.document.querySelector(`#panel-bg-body .panel-item[data-bg-id="${id}"]`);
    },
    activity(id) {
      return win.document.querySelector(
        `#panel-bg-body .panel-item-activity[data-bg-activity="${id}"]`);
    },
  };
  win.confirm = (text) => { asked.push(text); return page.answer; };
  win.eval(UTIL_JS + '\n' + PANELS_JS + '\n;globalThis.__Panels = Panels;');
  page.Panels = win.__Panels;
  page.Panels.init();
  return page;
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
  const act = p.activity('a1');
  assert(act, 'no activity line under the row');
  assert(act.textContent === AGENT.activity, `activity reads "${act.textContent}"`);
});

test('what it is doing is a line of its own, not a part of the row', () => {
  const p = makePage().show([AGENT]);
  assert(!p.row('a1').contains(p.activity('a1')),
         'the activity shares the row with the name, and squeezes it out');
  assert(p.row('a1').nextElementSibling === p.activity('a1'),
         'the activity line is not right under its row');
});

test('a new step replaces the old one', () => {
  const p = makePage().show([AGENT]);
  p.show([{ ...AGENT, activity: 'Running npm test' }]);
  assert(p.activity('a1').textContent === 'Running npm test',
         'the row kept showing the step before');
});

test('a new step does not rebuild the panel', () => {
  const p = makePage().show([AGENT, SHELL]);
  const before = p.row('b1');
  p.show([{ ...AGENT, activity: 'Running npm test' }, SHELL]);
  assert(p.row('b1') === before,
         'every step rebuilt every row: a selection in an open command is lost');
});

test('a task that has said nothing yet has an empty line, to be filled in place', () => {
  const p = makePage().show([{ ...AGENT, activity: null }]);
  assert(p.activity('a1') && p.activity('a1').textContent === '',
         'no empty line, or it says something');
  p.show([AGENT]);
  assert(p.activity('a1').textContent === AGENT.activity, 'its first step was not shown');
});

test('a quiet task keeps what it was last doing beside the stall note', () => {
  const p = makePage().show([{ ...AGENT, stall_note: 'no progress for 29m' }]);
  assert(p.activity('a1').textContent === AGENT.activity, 'the last step went missing');
  const note = p.row('a1').querySelector('.item-note');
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

test('stopping an agent asks first, then asks the hub for it, in this session', () => {
  const p = makePage().show([AGENT]);
  p.row('a1').querySelector('.bg-kill-btn').click();
  assert(p.asked.length === 1 && p.asked[0].includes(AGENT.name),
         `asked: ${JSON.stringify(p.asked)}`);
  assert(p.posts.length === 1, `${p.posts.length} requests`);
  assert(p.posts[0].url === '/api/bg/kill', p.posts[0].url);
  assert(p.posts[0].body.task_id === 'a1' && p.posts[0].body.rid === 's7',
         JSON.stringify(p.posts[0].body));
});

test('a stop the user declines is not sent', () => {
  const p = makePage().show([AGENT]);
  p.answer = false;
  p.row('a1').querySelector('.bg-kill-btn').click();
  assert(p.posts.length === 0, 'stopped without the user agreeing');
});

test('a task being stopped is not offered a second stop', () => {
  const p = makePage().show([{ ...AGENT, kill_note: 'stopping' }]);
  assert(!p.row('a1').querySelector('.bg-kill-btn'),
         'a second stop would be sent, and its failure would hide the first');
  assert(p.row('a1').querySelector('.item-note').textContent === 'stopping');
});

test('but its process, found meanwhile, can still be killed', () => {
  const p = makePage().show([{ ...SHELL, kill_note: 'stopping' }]);
  const btn = p.row('b1').querySelector('.bg-kill-btn');
  assert(btn && /process tree/.test(btn.title),
         'a hung task the CLI did not stop cannot be stopped at all');
});

test('an ended task is drawn as it ended', () => {
  const p = makePage().show([], [
    { task_id: 'c1', name: 'build', status: 'completed', duration: 40.2 },
    { task_id: 'k1', name: 'stopped agent', status: 'killed', duration: 12.9 },
    { task_id: 'f1', name: 'tests', status: 'failed', duration: 5.0 },
  ]);
  const icon = (id) => p.row(id).querySelector('.item-icon').textContent;
  assert(icon('c1') === '✓', `completed: ${icon('c1')}`);
  assert(icon('k1') === '◼' && p.row('k1').classList.contains('stopped'),
         `a stopped task is drawn as completed: ${icon('k1')}`);
  assert(icon('f1') === '✗' && p.row('f1').classList.contains('error'),
         `a failed task is drawn as completed: ${icon('f1')}`);
});

// The hub sends how long a finished task or tool ran as seconds, a float
// (state_to_panels_dict).  Escaped as text, it threw: the row stayed drawn as
// running, and the panels after it in the same update (queue, plan) were not
// drawn at all, for as long as any finished row was in its grace period.
test('a finished row says how long it ran, and the panels after it are drawn', () => {
  const p = makePage().show([], [{ task_id: 'c1', name: 'build', status: 'completed',
                                   duration: 75.6 }], {
    completed_tools: [{ tool_use_id: 't1', name: 'Read', duration: 3.2 }],
    todos: [{ content: 'ship it', status: 'pending' }],
  });
  const time = p.row('c1').querySelector('.item-time').textContent;
  assert(time === '0:01:15', `the bg row's time reads ${JSON.stringify(time)}`);
  const tool = p.win.document.querySelector('#panel-tools-body .panel-item[data-tool-id="t1"]');
  assert(tool && tool.querySelector('.item-time').textContent === '0:00:03',
         'the finished tool is not drawn with its time');
  assert(/ship it/.test(p.win.document.getElementById('panel-todos-body').textContent),
         'the plan after a finished row is not drawn');
});

test('a tool done in under a second shows no time, rather than 0:00:00', () => {
  const p = makePage().show([], [], {
    completed_tools: [{ tool_use_id: 't1', name: 'Read', duration: 0.3 }] });
  const tool = p.win.document.querySelector('#panel-tools-body .panel-item[data-tool-id="t1"]');
  assert(tool.querySelector('.item-time').textContent === '',
         tool.querySelector('.item-time').textContent);
});

test('a field that is not text is drawn, not thrown on', () => {
  const p = makePage().show([], [{ task_id: 'c1', name: 1234, status: 'completed',
                                   duration: 5 }], {
    todos: [{ content: 'ship it', status: 'pending' }] });
  assert(p.row('c1').querySelector('.item-name').textContent === '1234',
         'the row is not drawn');
  assert(/ship it/.test(p.win.document.getElementById('panel-todos-body').textContent),
         'the plan after it is not drawn');
});

test('a finished task has neither a button nor a step', () => {
  const p = makePage().show([], [{ ...AGENT, status: 'completed', duration: 12.0 }]);
  const row = p.row('a1');
  assert(row, 'the finished row is not shown');
  assert(!row.querySelector('.bg-kill-btn'), 'a finished task offers a stop');
  assert(!p.activity('a1'), 'a finished task shows a step');
});

console.log(`\n${ran - failures}/${ran} passed`);
process.exit(failures ? 1 : 0);
