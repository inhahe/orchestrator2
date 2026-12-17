/* The background-task panel: what a running task is doing, what a background
 * agent says, and how to stop a task.
 *
 * A background agent's own messages are not drawn in the chat -- they are no
 * turn of the session, and its history does not have them -- so its row is
 * where the user sees what it is doing: the CLI's words for its current step
 * (task_progress), kept beside a stall note, and what the agent says, word for
 * word (--bg-agent-messages).  And it is where the user stops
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

/** A page with the panels' elements.  *titled*: the background panel's count
 *  sits in its title, as index.html has it, whose click folds the panel. */
function makePage({ titled = false } = {}) {
  let body = IDS.filter((id) => !(titled && id.startsWith('panel-bg-')))
    .map((id) => `<div id="${id}"></div>`).join('');
  if (titled) {
    body += '<h3 class="panel-title" data-panel="bg">Background '
      + '<span id="panel-bg-count"></span></h3><div id="panel-bg-body"></div>';
  }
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

// --- What a background agent says (--bg-agent-messages) -------------------
//
// The hub sends a tab all it kept of what each agent said when the tab
// attaches (bg_agent_texts), then each new text as the agent says it
// (bg_agent_text), keyed by the tool use that started the agent: its row's
// tool_use_id.  The latest is under the row; all of it is in the row's
// detail, drawn when it is opened.

const AGENT_TU = 'toolu_agent';
const SAYING = { ...AGENT, tool_use_id: AGENT_TU };

function said(p, id) {
  return p.win.document.querySelector(
    `#panel-bg-body .panel-item-said[data-bg-said="${id}"]`);
}
function log(p, id) {
  return p.win.document.querySelector(`#panel-bg-body .agent-log[data-agent-log="${id}"]`);
}
function logTexts(p, id) {
  return [...log(p, id).querySelectorAll('.agent-said')].map(e => e.textContent);
}
function text(n, t, more) {
  return { type: 'bg_agent_text', agent: AGENT_TU, n, text: t, tools: 0, cut: 0,
           first: 0, ...more };
}

test('what an agent said last is under its row, word for word', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'Looking at <page.js> & its loop.'));
  const el = said(p, 'a1');
  assert(el, 'no line for what it said');
  assert(el.textContent === 'Looking at <page.js> & its loop.', `reads "${el.textContent}"`);
  assert(!el.querySelector('*'), 'what it said was taken for markup');
});

test('a new text replaces the last, in place', () => {
  const p = makePage().show([SAYING, SHELL]);
  p.Panels.agentText(text(0, 'one'));
  const shell = p.row('b1');
  p.Panels.agentText(text(1, 'two'));
  assert(said(p, 'a1').textContent === 'two', said(p, 'a1').textContent);
  assert(p.row('b1') === shell,
         'every text rebuilt the panel: a selection in an open command is lost');
});

test('its row opens to show everything it has said, in order', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'one <b>bold</b>'));
  p.Panels.agentText(text(1, 'two', { tools: 3 }));
  p.row('a1').click();
  assert(log(p, 'a1'), 'no list');
  assert(JSON.stringify(logTexts(p, 'a1')) === '["one <b>bold</b>","two"]',
         JSON.stringify(logTexts(p, 'a1')));
  assert(!log(p, 'a1').querySelector('b'), 'what it said was taken for markup');
  const steps = log(p, 'a1').querySelectorAll('.agent-steps');
  assert(steps.length === 1 && steps[0].textContent.includes('3 tool calls'),
         'the tool calls between its texts are not counted');
  assert(p.row('a1').classList.contains('expanded'), 'the row does not say it is open');
});

// Reported 2026-12-16: with the list open, the latest message showed twice --
// under the row and at the list's end.  The line under the row stands in for
// the list while it is closed.
test('with its list open, the latest is shown once', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'one'));
  p.Panels.agentText(text(1, 'two'));
  assert(!said(p, 'a1').hidden, 'the line is hidden while the list is closed');
  p.row('a1').click();
  assert(said(p, 'a1').hidden, 'the latest is under the row and in the list');
  assert(logTexts(p, 'a1').slice(-1)[0] === 'two', 'the list does not end with it');
  p.row('a1').click();
  assert(!said(p, 'a1').hidden, 'closed, the line does not come back');
});

test('and once still when a new text comes, or the panel is rebuilt', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'one'));
  p.row('a1').click();
  p.Panels.agentText(text(1, 'two'));
  assert(said(p, 'a1').hidden, 'a new text brought the line back');
  p.show([SAYING, SHELL]);                 // a new task: the panel is rebuilt
  assert(said(p, 'a1').hidden, 'a rebuild brought the line back');
  assert(said(p, 'a1').textContent === 'two', 'the hidden line fell behind');
});

test('an open list takes each new text as it comes', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'one'));
  p.row('a1').click();
  p.Panels.agentText(text(1, 'two'));
  assert(JSON.stringify(logTexts(p, 'a1')) === '["one","two"]',
         JSON.stringify(logTexts(p, 'a1')));
});

test('a text cut short says by how much', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'the start', { cut: 12345 }));
  p.row('a1').click();
  const cut = log(p, 'a1').querySelector('.agent-cut');
  assert(cut && cut.textContent.includes('12,345'), cut && cut.textContent);
});

test('what the hub no longer keeps goes, and the list says so', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'one'));
  p.Panels.agentText(text(1, 'two'));
  p.row('a1').click();
  p.Panels.agentText(text(2, 'three', { first: 1, dropped: 1 }));
  assert(JSON.stringify(logTexts(p, 'a1')) === '["two","three"]',
         JSON.stringify(logTexts(p, 'a1')));
  const head = log(p, 'a1').querySelector('.agent-log-head');
  assert(head.textContent === '1 earlier message not kept', head.textContent);
});

test('a text the tab has already is not taken twice', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentTexts({ [AGENT_TU]: { first: 0, items: [
    { n: 0, text: 'one', tools: 0, cut: 0 }, { n: 1, text: 'two', tools: 0, cut: 0 }] } });
  p.Panels.agentText(text(1, 'two'));
  p.row('a1').click();
  assert(JSON.stringify(logTexts(p, 'a1')) === '["one","two"]',
         JSON.stringify(logTexts(p, 'a1')));
});

test('what the hub kept is shown when the tab attaches', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentTexts({ [AGENT_TU]: { first: 40, dropped: 4, items: [
    { n: 40, text: 'kept', tools: 0, cut: 0 }] } });
  assert(said(p, 'a1') && said(p, 'a1').textContent === 'kept', 'not shown');
  p.row('a1').click();
  assert(log(p, 'a1').querySelector('.agent-log-head').textContent.startsWith('4 earlier'),
         'the list does not say what is not kept');
});

test('the hub forgot the agent and heard from it again: its old texts go', () => {
  // Its texts are numbered across the session, so the new one is not taken
  // for one the tab has; the hub's copy starts afresh, and so does the tab's.
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(1, 'one'));
  p.Panels.agentText(text(2, 'two'));
  p.row('a1').click();
  p.Panels.agentText(text(9, 'Found the bug', { first: 9, dropped: 0 }));
  assert(said(p, 'a1').textContent === 'Found the bug', said(p, 'a1').textContent);
  assert(JSON.stringify(logTexts(p, 'a1')) === '["Found the bug"]',
         JSON.stringify(logTexts(p, 'a1')));
  assert(log(p, 'a1').querySelector('.agent-log-head').textContent === '',
         'the list counts texts the hub never said it dropped');
});

test('a closed list is not written into, and is whole when opened again', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(1, 'one'));
  p.row('a1').click();
  p.row('a1').click();                     // closed
  p.Panels.agentText(text(2, 'two'));
  assert(!log(p, 'a1').querySelector('.agent-said'), 'written into while closed');
  p.row('a1').click();
  assert(JSON.stringify(logTexts(p, 'a1')) === '["one","two"]',
         JSON.stringify(logTexts(p, 'a1')));
});

test('texts that come before the row are shown when it comes', () => {
  const p = makePage();
  p.Panels.agentText(text(0, 'early'));
  p.show([SAYING]);
  assert(said(p, 'a1') && said(p, 'a1').textContent === 'early', 'lost');
});

test('the status updates in between keep what it said', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'one'));
  p.row('a1').click();
  p.show([{ ...SAYING, activity: 'Running npm test' }]);
  assert(said(p, 'a1').textContent === 'one', 'the line was lost');
  assert(JSON.stringify(logTexts(p, 'a1')) === '["one"]', 'the open list was lost');
});

test('and so does a rebuild of the panel, with its list still open', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'one'));
  p.row('a1').click();
  p.show([SAYING, SHELL]);                 // a new task: the panel is rebuilt
  assert(said(p, 'a1').textContent === 'one', 'the line was lost');
  assert(log(p, 'a1') && JSON.stringify(logTexts(p, 'a1')) === '["one"]',
         'the open list came back empty');
});

test('what it said stays in its row after it ends', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'Done: the loop is fixed.'));
  p.show([], [{ ...SAYING, status: 'completed', duration: 12.0 }]);
  assert(said(p, 'a1') && said(p, 'a1').textContent === 'Done: the loop is fixed.',
         'gone with the end of the agent');
  p.row('a1').click();
  assert(JSON.stringify(logTexts(p, 'a1')) === '["Done: the loop is fixed."]',
         'the list of an ended agent cannot be opened');
});

test('another agent\'s texts are not drawn in this row', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText({ ...text(0, 'not mine'), agent: 'toolu_other' });
  assert(!said(p, 'a1'), 'drawn in the wrong row');
  p.Panels.agentText(text(0, 'mine'));
  p.Panels.agentText({ ...text(1, 'not mine either'), agent: 'toolu_other' });
  assert(said(p, 'a1').textContent === 'mine', `the row reads "${said(p, 'a1').textContent}"`);
});

test('dropped, they go from every row', () => {
  const p = makePage().show([SAYING]);
  p.Panels.agentText(text(0, 'one'));
  p.Panels.agentTexts({});
  assert(!said(p, 'a1'), 'still shown');
  assert(!p.row('a1').classList.contains('expandable'), 'still opens');
});

// --- A finished agent's row, kept for what it said, until dismissed ----------
//
// The hub keeps a finished agent's row that said something (`kept`) until the
// user dismisses it, for the session: the ✕ asks the hub, which tells every
// tab (bg_agent_dismissed) and sends the panels without it.  A hub older than
// this page keeps no row and sends no `kept`: nothing to dismiss.

const KEPT = { ...SAYING, status: 'completed', duration: 300, kept: true };

function dismissBtn(p, id) {
  return p.win.document.querySelector(`.bg-dismiss-btn[data-bg-dismiss="${id}"]`);
}

test('a finished row kept for what its agent said can be dismissed', () => {
  const p = makePage().show([], [KEPT]);
  p.Panels.agentText(text(0, 'Done.'));
  const btn = dismissBtn(p, 'a1');
  assert(btn, 'no way to dismiss it');
  btn.click();
  assert(p.posts.length === 1 && p.posts[0].url === '/api/bg/dismiss', JSON.stringify(p.posts));
  assert(p.posts[0].body.task_id === 'a1' && p.posts[0].body.rid === 's7',
         JSON.stringify(p.posts[0].body));
  assert(btn.disabled, 'it can be sent twice');
  assert(!p.row('a1').classList.contains('expanded'), 'the click opened the row too');
  assert(p.asked.length === 0, 'asked first: nothing running is lost');
});

test('a row the hub does not keep has no way to dismiss it', () => {
  // Its grace, or a hub older than this page: no `kept`.
  const p = makePage().show([], [{ ...SAYING, status: 'completed', duration: 3 }]);
  p.Panels.agentText(text(0, 'Done.'));
  assert(!dismissBtn(p, 'a1'), 'a dismiss for a row the hub does not keep');
  p.show([SAYING]);
  assert(!dismissBtn(p, 'a1'), 'a running row offers a dismiss');
});

test('a row the hub comes to keep gets the way to dismiss it', () => {
  const p = makePage().show([], [{ ...KEPT, kept: false }]);
  p.show([], [KEPT]);
  assert(dismissBtn(p, 'a1'), 'drawn once, without it');
});

test('dismissed, the row goes, and what its agent said', () => {
  const p = makePage().show([SHELL], [KEPT]);
  p.Panels.agentText(text(0, 'Done.'));
  p.Panels.agentDismissed({ type: 'bg_agent_dismissed', task_id: 'a1', agent: AGENT_TU });
  assert(!p.row('a1'), 'the row is still shown');
  assert(p.row('b1'), 'another row went with it');
  p.show([SAYING]);                        // the same agent, should it come back
  assert(!said(p, 'a1'), 'what it said came back with it');
});

test('a row\'s ✕ names the ending it dismisses', () => {
  // One that ended, started again and ended again since is another ending,
  // with another seq: the hub leaves it.
  const p = makePage().show([], [{ ...KEPT, seq: 3 }]);
  dismissBtn(p, 'a1').click();
  assert(p.posts[0].body.seq === 3, JSON.stringify(p.posts[0].body));
});

// --- Dismissing every finished row at once ----------------------------------
//
// Beside the panel's count, offered only while the panel has a finished row
// and the hub can dismiss them all ('dismiss-finished' in what it said it
// hears when the tab attached): one
// request with the finished rows this tab shows, each by task and seq.  A
// task that finishes after the click -- whose row, and report, the user has
// not seen -- stays; a running row is never sent.

/** A page on a hub that takes the request (attached's `hears`). */
function onAHubThatDismisses(opts) {
  const p = makePage(opts);
  p.Panels.hubHears(['visibility', 'dismiss-finished']);
  return p;
}
const GRACED = { task_id: 'b2', name: 'build', task_type: 'local_bash',
                 status: 'completed', duration: 4, seq: 5 };

/** The control: its button, and the question that takes the button's place. */
function dismissAll(p) {
  return p.win.document.querySelector('.bg-dismiss-all');
}
function allBtn(p) {
  return p.win.document.querySelector('.bg-dismiss-all-btn');
}
function question(p) {
  return p.win.document.querySelector('.bg-dismiss-all-ask');
}
function asking(p) {
  return !question(p).hidden && allBtn(p).hidden;
}
function answer(p, which) {
  p.win.document.querySelector(`.bg-dismiss-all-${which}`).click();
}
/** Dismiss them all: the button, then Yes. */
function confirmAll(p) {
  allBtn(p).click();
  answer(p, 'yes');
}

test('every finished row can be dismissed at once, in one request', () => {
  const p = onAHubThatDismisses().show([SHELL], [{ ...KEPT, seq: 3 }, GRACED]);
  const btn = allBtn(p);
  assert(btn && !dismissAll(p).hidden && !btn.hidden, 'no way to dismiss them all');
  confirmAll(p);
  assert(p.posts.length === 1 && p.posts[0].url === '/api/bg/dismiss-finished',
         JSON.stringify(p.posts));
  const body = p.posts[0].body;
  assert(body.rid === 's7', `sent for session ${body.rid}`);
  assert(JSON.stringify(body.rows)
         === JSON.stringify([{ task_id: 'a1', seq: 3 }, { task_id: 'b2', seq: 5 }]),
         `sent ${JSON.stringify(body.rows)}: a running row, or not the ones shown`);
  assert(btn.disabled, 'it can be sent twice');
  assert(!btn.hidden && question(p).hidden, 'the question stays after its answer');
  assert(p.asked.length === 0, 'asked in a browser dialog');
});

// Asked for 2026-12-16: a confirmation, without a threshold (a count above
// which it asks) and without a timer.  It asks on the button itself, every
// time, and the question stays until the user answers it, goes elsewhere, or
// the rows it counted change.

test('dismissing them all asks first, in the button\'s place, and says how many', () => {
  const p = onAHubThatDismisses().show([SHELL], [{ ...KEPT, seq: 3 }, GRACED]);
  allBtn(p).click();
  assert(p.posts.length === 0, 'sent on the first click');
  assert(asking(p), 'the button did not turn into the question');
  assert(question(p).textContent.includes('Dismiss 2 finished?'),
         `asks "${question(p).textContent}": not the finished rows it would dismiss`);
  assert(p.asked.length === 0, 'asked in a browser dialog');
  assert(p.win.document.activeElement
         === p.win.document.querySelector('.bg-dismiss-all-no'),
         'the keyboard is not on the safe answer');
});

test('it asks however few there are', () => {
  const p = onAHubThatDismisses().show([], [GRACED]);
  allBtn(p).click();
  assert(p.posts.length === 0 && asking(p), 'one row went without asking');
  assert(question(p).textContent.includes('Dismiss 1 finished?'), question(p).textContent);
});

test('No takes the question back, and sends nothing', () => {
  const p = onAHubThatDismisses().show([], [GRACED]);
  allBtn(p).click();
  answer(p, 'no');
  assert(!asking(p) && !allBtn(p).hidden, 'still asking');
  assert(p.posts.length === 0, 'No dismissed them');
  confirmAll(p);
  assert(p.posts.length === 1, 'cannot be asked again');
});

test('Escape takes it back', () => {
  const p = onAHubThatDismisses().show([], [GRACED]);
  allBtn(p).click();
  p.win.document.dispatchEvent(new p.win.KeyboardEvent('keydown', { key: 'Escape',
                                                                   bubbles: true }));
  assert(!asking(p), 'still asking after Escape');
  assert(p.posts.length === 0, 'Escape dismissed them');
});

test('a click anywhere else takes it back, but not one on the question', () => {
  const p = onAHubThatDismisses().show([SHELL], [GRACED]);
  allBtn(p).click();
  const press = (el) => el.dispatchEvent(new p.win.MouseEvent('pointerdown',
                                                              { bubbles: true }));
  press(p.win.document.querySelector('.bg-dismiss-all-q'));
  assert(asking(p), 'a click on the question itself took it back');
  press(p.row('b1'));
  assert(!asking(p), 'still asking after a click elsewhere');
  assert(p.posts.length === 0, 'a click elsewhere dismissed them');
});

test('the rows it counted changing take it back', () => {
  const p = onAHubThatDismisses().show([SHELL], [GRACED]);
  allBtn(p).click();
  p.show([SHELL], [GRACED]);                     // the ticker: the same rows
  assert(asking(p), 'taken back by an update that changed nothing');
  p.show([], [GRACED, { ...SHELL, status: 'completed', duration: 60, seq: 6 }]);
  assert(!asking(p), 'still asking about one row with two finished');
});

test('and so does one of them going, or ending again', () => {
  const p = onAHubThatDismisses().show([], [{ ...KEPT, seq: 3 }, GRACED]);
  allBtn(p).click();
  p.Panels.agentDismissed({ type: 'bg_agent_dismissed', task_id: 'b2', agent: '' });
  assert(!asking(p), 'still asking about a row dismissed in another tab');
  allBtn(p).click();
  p.show([], [{ ...KEPT, seq: 9 }]);             // ended again: another ending
  assert(!asking(p), 'still asking about an ending no longer shown');
});

test('the second click of a double click is no answer', () => {
  const p = onAHubThatDismisses().show([], [GRACED]);
  allBtn(p).click();
  p.win.document.querySelector('.bg-dismiss-all-yes').dispatchEvent(
    new p.win.MouseEvent('click', { bubbles: true, detail: 2 }));
  assert(p.posts.length === 0, 'a double click on the button dismissed them');
  assert(asking(p), 'the question went unanswered');
});

test('with nothing finished left, the question goes with the control', () => {
  const p = onAHubThatDismisses().show([SHELL], [GRACED]);
  allBtn(p).click();
  p.show([SHELL], []);
  assert(dismissAll(p).hidden, 'still offered');
  p.show([SHELL], [GRACED]);
  assert(!asking(p) && !allBtn(p).hidden, 'offered again, still asking the old question');
});

test('a socket that reconnects takes the question back', () => {
  // A new socket's hub has said nothing yet (hubHears([])), which hides the
  // control; the rows are the same when it says it takes it again.
  const p = onAHubThatDismisses().show([], [GRACED]);
  allBtn(p).click();
  p.Panels.hubHears([]);
  p.Panels.hubHears(['visibility', 'dismiss-finished']);
  assert(!dismissAll(p).hidden, 'not offered again');
  assert(!asking(p), 'came back still asking the question from before');
});

test('it is offered only with something finished to dismiss', () => {
  const p = onAHubThatDismisses().show([SHELL], []);
  assert(dismissAll(p).hidden, 'offered with only a running task');
  p.show([SHELL], [GRACED]);
  assert(!dismissAll(p).hidden, 'not offered with a finished row');
  p.show([], []);
  assert(dismissAll(p).hidden, 'still offered on an empty panel');
});

test('a hub that cannot dismiss them all is offered nothing', () => {
  const p = makePage().show([], [{ ...KEPT, seq: 3 }]);
  assert(dismissAll(p).hidden, 'offered against a hub without the route');
});

test('what the hub hears decides it, whenever it comes', () => {
  // The panels can come before `attached`, and another socket reaches
  // another hub: [] until it says.
  const p = makePage().show([], [GRACED]);
  p.Panels.hubHears(['visibility', 'dismiss-finished']);
  assert(!dismissAll(p).hidden, 'not offered once the hub said it takes it');
  p.Panels.hubHears([]);
  assert(dismissAll(p).hidden, 'still offered on a socket whose hub said nothing');
});

test('a task that ended again is drawn again, so a dismissal names what is shown', () => {
  const p = onAHubThatDismisses().show([], [{ ...KEPT, seq: 3 }]);
  const before = p.row('a1');
  p.show([], [{ ...KEPT, seq: 9 }]);          // started and ended between updates
  assert(p.row('a1') !== before, 'the ending drawn is not the one a click names');
  dismissBtn(p, 'a1').click();
  assert(p.posts[0].body.seq === 9, JSON.stringify(p.posts[0].body));
});

test('once the rows have gone, it is not offered', () => {
  const p = onAHubThatDismisses().show([SHELL], [{ ...KEPT, seq: 3 }, GRACED]);
  confirmAll(p);
  p.Panels.agentDismissed({ type: 'bg_agent_dismissed', task_id: 'a1', agent: AGENT_TU });
  assert(!dismissAll(p).hidden, 'gone with a row still finished');
  p.Panels.agentDismissed({ type: 'bg_agent_dismissed', task_id: 'b2', agent: '' });
  assert(dismissAll(p).hidden, 'offered with nothing finished left');
  p.show([SHELL], [GRACED]);
  assert(!allBtn(p).disabled, 'offered again, it cannot be used');
});

test('it sits in the panel\'s title, before the count, and does not fold it', () => {
  const p = onAHubThatDismisses({ titled: true }).show([], [GRACED]);
  const box = dismissAll(p);
  const count = p.win.document.getElementById('panel-bg-count');
  assert(box.parentElement === count.parentElement && box.nextElementSibling === count,
         'not before the count: the counts of the panels no longer line up');
  const body = p.win.document.getElementById('panel-bg-body');
  allBtn(p).click();
  assert(!body.classList.contains('hidden'), 'the first click folded the panel too');
  p.win.document.querySelector('.bg-dismiss-all-q').click();
  assert(!body.classList.contains('hidden'), 'a click on the question folded the panel');
  answer(p, 'no');
  assert(!body.classList.contains('hidden'), 'No folded the panel');
  confirmAll(p);
  assert(!body.classList.contains('hidden'), 'Yes folded the panel');
  assert(p.posts.length === 1, 'nothing was sent');
});

test('a shell task\'s command and nothing else is in its detail', () => {
  const p = makePage().show([SHELL]);
  p.row('b1').click();
  const detail = p.win.document.querySelector('.panel-item-detail[data-bg-detail="b1"]');
  assert(detail.querySelector('pre').textContent === SHELL.command, 'no command');
  assert(!detail.querySelector('.agent-log'), 'a shell has a list of texts');
});

// Run after the rest: these wait for the hub's answer.
async function testAsync(name, fn) {
  ran++;
  try {
    await fn();
    console.log(`  ok    ${name}`);
  } catch (e) {
    failures++;
    console.log(`  FAIL  ${name}\n        ${e && e.message}`);
  }
}

(async () => {
  await testAsync('a dismissal the hub refuses can be tried again', async () => {
    const p = makePage().show([], [KEPT]);
    p.Panels.agentText(text(0, 'Done.'));
    p.win.fetch = (url, opts) => {
      p.posts.push({ url, body: JSON.parse(opts.body) });
      return Promise.resolve({ json: () => Promise.resolve({ ok: false }) });
    };
    const btn = dismissBtn(p, 'a1');
    btn.click();
    for (let i = 0; i < 5; i++) await Promise.resolve();
    assert(!btn.disabled, 'left disabled, with the row still there');
  });

  await testAsync('dismissing them all can be done again once the hub answers', async () => {
    // Nothing gone (each row ended again, or went, before the hub had it):
    // the rows stay and so does the way to dismiss them.
    const p = onAHubThatDismisses().show([], [GRACED]);
    p.win.fetch = (url, opts) => {
      p.posts.push({ url, body: JSON.parse(opts.body) });
      return Promise.resolve({ json: () => Promise.resolve({ ok: true, dismissed: 0 }) });
    };
    const btn = allBtn(p);
    confirmAll(p);
    for (let i = 0; i < 5; i++) await Promise.resolve();
    assert(!btn.disabled, 'left disabled, with the rows still there');
  });

  await testAsync('and after a request that failed', async () => {
    const p = onAHubThatDismisses().show([], [GRACED]);
    p.win.fetch = () => Promise.reject(new Error('the hub is gone'));
    p.win.console.error = () => {};
    const btn = allBtn(p);
    confirmAll(p);
    for (let i = 0; i < 5; i++) await Promise.resolve();
    assert(!btn.disabled, 'left disabled after a failed request');
  });

  console.log(`\n${ran - failures}/${ran} passed`);
  process.exit(failures ? 1 : 0);
})();
