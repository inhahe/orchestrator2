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
  // The hub: what it answers each route with (a function of the request's
  // body), {ok: true} for one not given.
  const answers = {};
  win.fetch = (url, opts) => {
    const body = JSON.parse(opts.body);
    posts.push({ url, body });
    const answer = answers[url] ? answers[url](body) : { ok: true };
    return Promise.resolve({ json: () => Promise.resolve(answer) });
  };
  // What is on screen, as an IntersectionObserver would say it; and whether
  // the tab is in sight.
  const watched = new Set();
  let observed = null;
  win.IntersectionObserver = class {
    constructor(cb) { observed = cb; }
    observe(el) { watched.add(el); }
    unobserve(el) { watched.delete(el); }
    disconnect() { watched.clear(); }
  };
  let visibility = 'visible';
  Object.defineProperty(win.document, 'visibilityState',
                        { get: () => visibility, configurable: true });
  const page = {
    win, posts, asked, answers, watched, answer: true,
    /** *el* comes on screen (or, *on* false, goes off it). */
    onScreen(el, on = true) {
      observed([{ target: el, isIntersecting: on }]);
      return this;
    },
    /** The tab goes out of sight, or comes back into it. */
    inSight(on) {
      visibility = on ? 'visible' : 'hidden';
      win.document.dispatchEvent(new win.Event('visibilitychange'));
      return this;
    },
    sent(url) { return posts.filter(p => p.url === url).map(p => p.body); },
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
  win.eval(UTIL_JS + '\n' + PANELS_JS
           + '\n;globalThis.__Panels = Panels; globalThis.__Util = Util;');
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
  assert(p.posts[0].body.task_id === 'a1' && p.posts[0].body.rid === 's7'
         && !('confirmed' in p.posts[0].body), JSON.stringify(p.posts[0].body));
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

/** The line under row *id* that says what its agent said last; null while
 *  it says nothing (an agent's row has it from the start, empty). */
function said(p, id) {
  const el = p.win.document.querySelector(
    `#panel-bg-body .panel-item-said[data-bg-said="${id}"]`);
  return el && el.textContent ? el : null;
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
  assert(p.posts[0].body.task_id === 'a1' && p.posts[0].body.rid === 's7'
         && !('confirmed' in p.posts[0].body), JSON.stringify(p.posts[0].body));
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
// (A hub that does not keep which texts were seen: the page asks before
// every dismissal of them all, and a row's ✕ is one click.  Below, under "A
// hub that keeps what agents said on disk", one that does.)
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
  assert(!('confirmed' in body), 'a hub that does not keep what was seen is told it');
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

// --- A hub that keeps what agents said on disk, and what was seen ------------
//
// ('agent-texts' and 'seen' among what it hears.)  It sends each text as the
// row's line shows it, cut to three lines; the row's list loads them whole
// from it when opened, a page at a time (POST /api/text/page), and lets them
// go when closed.  What has been on screen in a tab in sight is told to it
// (POST /api/bg/seen); a finished row is dismissed at once when everything
// its agent said has been seen, and asks first, saying what would be lost,
// when something has not.

const HEARS = ['visibility', 'dismiss-finished', 'agent-texts', 'seen'];

function onANewHub(opts) {
  const p = makePage(opts);
  p.Panels.hubHears(HEARS);
  return p;
}

async function settle() {
  for (let i = 0; i < 20; i++) await Promise.resolve();
}

function said3(n, k, t, more) {
  return { ...text(n, t), k, count: k, ...more };
}

/** The hub's pages of an agent's texts: *all* [{n, k, text}], oldest first,
 *  *size* to a page. */
function pages(p, all, size) {
  p.answers['/api/text/page'] = (body) => {
    const older = all.filter(i => body.before === undefined || i.n < body.before);
    const items = older.slice(-size).map(i => ({ tools: 0, cut: 0, ...i }));
    return { ok: true, items, more: older.length > items.length, cursor: items.length
             ? 100 * items[0].n : 0, count: all.length };
  };
}

const TEXTS = [1, 2, 3, 4, 5].map(k => ({ n: 10 + k, k, text: `text ${k}` }));
const KEPT_UNSEEN = (unseen) => ({ ...KEPT, seq: 3, unseen });

async function tests2() {
  await testAsync('a closed row loads nothing', async () => {
    const p = onANewHub().show([SAYING]);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    await settle();
    assert(p.sent('/api/text/page').length === 0, 'loaded with nobody reading');
    assert(said(p, 'a1').textContent === 'text 5', said(p, 'a1').textContent);
  });

  await testAsync('a line cut to its three lines says so', async () => {
    const p = onANewHub().show([SAYING]);
    p.Panels.agentText(said3(15, 5, 'the start', { cut: 900 }));
    assert(said(p, 'a1').textContent === 'the start…', said(p, 'a1').textContent);
  });

  await testAsync('opening the row loads its newest page, and earlier ones on asking', async () => {
    const p = onANewHub().show([SAYING]);
    pages(p, TEXTS, 2);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.row('a1').click();
    await settle();
    const asked = p.sent('/api/text/page');
    assert(asked.length === 1 && asked[0].kind === 'agent' && asked[0].key === AGENT_TU
           && asked[0].rid === 's7' && asked[0].before === undefined, JSON.stringify(asked));
    assert(JSON.stringify(logTexts(p, 'a1')) === '["text 4","text 5"]',
           JSON.stringify(logTexts(p, 'a1')));
    const earlier = log(p, 'a1').querySelector('.agent-earlier');
    assert(earlier && earlier.textContent.includes('3 more'),
           earlier ? earlier.textContent : 'no way to load earlier');
    earlier.click();
    await settle();
    const second = p.sent('/api/text/page')[1];
    assert(second.before === 14 && second.cursor === 1400, JSON.stringify(second));
    assert(JSON.stringify(logTexts(p, 'a1')) === '["text 2","text 3","text 4","text 5"]',
           JSON.stringify(logTexts(p, 'a1')));
  });

  await testAsync('closing the row lets go of what it loaded', async () => {
    const p = onANewHub().show([SAYING]);
    pages(p, TEXTS, 5);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.row('a1').click();
    await settle();
    p.row('a1').click();                         // closed
    assert(!log(p, 'a1').querySelector('.agent-said'), 'still drawn');
    p.Panels.agentText(said3(16, 6, 'text 6'));
    await settle();
    assert(p.sent('/api/text/page').length === 1, 'loaded while closed');
    p.row('a1').click();
    await settle();
    assert(p.sent('/api/text/page').length === 2, 'opened again, not loaded again');
  });

  await testAsync('an open list takes what is said meanwhile, read whole if it came cut', async () => {
    const p = onANewHub().show([SAYING]);
    pages(p, TEXTS, 5);
    p.answers['/api/text/whole'] = (b) => ({ ok: true, n: b.n, text: 'all of text 6' });
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.row('a1').click();
    await settle();
    p.Panels.agentText(said3(16, 6, 'all of', { cut: 7 }));
    await settle();
    const whole = p.sent('/api/text/whole');
    assert(whole.length === 1 && whole[0].n === 16 && whole[0].key === AGENT_TU,
           JSON.stringify(whole));
    assert(logTexts(p, 'a1').slice(-1)[0] === 'all of text 6',
           JSON.stringify(logTexts(p, 'a1')));
    assert(logTexts(p, 'a1').length === 6, 'a text twice, or one lost');
  });

  await testAsync('a text said while the page was coming is not lost, nor doubled', async () => {
    const p = onANewHub().show([SAYING]);
    let reply;
    p.answers['/api/text/page'] = () => reply;
    p.Panels.agentText(said3(15, 5, 'text 5'));
    // The page is read after text 6 is kept, and comes after the tab has it.
    reply = { ok: true, items: [...TEXTS, { n: 16, k: 6, text: 'text 6' }]
                .map(i => ({ ...i, tools: 0, cut: 0 })), more: false, cursor: 0, count: 6 };
    p.row('a1').click();                         // asked; its answer comes later
    p.Panels.agentText(said3(16, 6, 'text 6'));
    p.Panels.agentText(said3(17, 7, 'text 7'));
    await settle();
    assert(JSON.stringify(logTexts(p, 'a1').slice(-3)) === '["text 5","text 6","text 7"]',
           JSON.stringify(logTexts(p, 'a1')));
    assert(logTexts(p, 'a1').length === 7, JSON.stringify(logTexts(p, 'a1')));
  });

  await testAsync('a text longer than a page is shown in part, the rest on asking', async () => {
    const p = onANewHub().show([SAYING]);
    p.answers['/api/text/page'] = () => ({ ok: true, more: false, cursor: 0, count: 1,
      items: [{ n: 15, k: 1, text: 'the start', tools: 0, cut: 5000 }] });
    p.answers['/api/text/whole'] = () => ({ ok: true, n: 15, text: 'the whole report' });
    p.Panels.agentText(said3(15, 1, 'the start', { cut: 5000 }));
    p.row('a1').click();
    await settle();
    const rest = log(p, 'a1').querySelector('.agent-rest');
    assert(rest && rest.textContent.includes('5,000'), rest ? rest.textContent : 'no way');
    const whole = p.sent('/api/text/whole').length;
    rest.click();
    await settle();
    assert(p.sent('/api/text/whole').length === whole + 1, 'not asked');
    assert(logTexts(p, 'a1')[0] === 'the whole report', JSON.stringify(logTexts(p, 'a1')));
  });

  await testAsync('a page that cannot be had says so, and can be asked for again', async () => {
    const p = onANewHub().show([SAYING]);
    p.answers['/api/text/page'] = () => ({ ok: false, error: 'not kept' });
    p.Panels.agentText(said3(15, 1, 'one'));
    p.row('a1').click();
    await settle();
    const retry = log(p, 'a1').querySelector('.agent-earlier');
    assert(retry && /try again/.test(retry.textContent), retry ? retry.textContent : 'nothing');
    pages(p, [{ n: 15, k: 1, text: 'one' }], 5);
    retry.click();
    await settle();
    assert(JSON.stringify(logTexts(p, 'a1')) === '["one"]', JSON.stringify(logTexts(p, 'a1')));
  });

  // What has been on screen.

  await testAsync('a line on screen in a tab in sight is seen: its text, not those before it', async () => {
    const p = onANewHub().show([SAYING]);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.onScreen(said(p, 'a1'));
    await settle();
    const seen = p.sent('/api/bg/seen');
    assert(seen.length === 1 && JSON.stringify(seen[0].seen) === JSON.stringify({ [AGENT_TU]: [[5, 5]] })
           && seen[0].rid === 's7', JSON.stringify(seen));
  });

  await testAsync('not while the tab is out of sight; when it comes back', async () => {
    const p = onANewHub().show([SAYING]);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.inSight(false);
    p.onScreen(said(p, 'a1'));
    await settle();
    assert(p.sent('/api/bg/seen').length === 0, 'seen out of sight');
    p.inSight(true);
    await settle();
    assert(p.sent('/api/bg/seen').length === 1, 'not seen once back in sight');
  });

  await testAsync('a new latest on a line on screen is seen', async () => {
    const p = onANewHub().show([SAYING]);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.onScreen(said(p, 'a1'));
    await settle();
    p.Panels.agentText(said3(16, 6, 'text 6'));
    await settle();
    const last = p.sent('/api/bg/seen').slice(-1)[0];
    assert(JSON.stringify(last.seen) === JSON.stringify({ [AGENT_TU]: [[6, 6]] }),
           JSON.stringify(p.sent('/api/bg/seen')));
  });

  await testAsync('one gone off screen is not seen by what replaces it', async () => {
    const p = onANewHub().show([SAYING]);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.onScreen(said(p, 'a1')).onScreen(said(p, 'a1'), false);
    await settle();
    p.Panels.agentText(said3(16, 6, 'text 6'));
    await settle();
    assert(p.sent('/api/bg/seen').length === 1, JSON.stringify(p.sent('/api/bg/seen')));
  });

  await testAsync('the items of an open list on screen are seen, each', async () => {
    const p = onANewHub().show([SAYING]);
    pages(p, TEXTS, 5);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.row('a1').click();
    await settle();
    const items = log(p, 'a1').querySelectorAll('.agent-said-item');
    assert(items.length === 5 && [...items].every(i => p.watched.has(i)), 'not watched');
    p.onScreen(items[1]).onScreen(items[2]);
    await settle();
    const seen = p.sent('/api/bg/seen');
    assert(seen.length === 1 && JSON.stringify(seen[0].seen[AGENT_TU]) === '[[2,3]]',
           JSON.stringify(seen));
    p.onScreen(items[2]);
    await settle();
    assert(p.sent('/api/bg/seen').length === 1, 'told twice');
  });

  await testAsync('a line hidden while its list is open is not seen', async () => {
    const p = onANewHub().show([SAYING]);
    pages(p, TEXTS, 5);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.row('a1').click();
    await settle();
    p.onScreen(said(p, 'a1'));
    await settle();
    assert(p.sent('/api/bg/seen').length === 0, JSON.stringify(p.sent('/api/bg/seen')));
  });

  await testAsync('a list takes a text once', async () => {
    const p = onANewHub();
    const pager = new p.win.__Util.TextPager('agent', 'toolu_x');
    assert(pager.add({ n: 3, text: 'a' }) && !pager.add({ n: 3, text: 'a' })
           && !pager.add({ n: 2, text: 'b' }), 'taken twice, or out of order');
  });

  await testAsync('a hub that does not keep it is told nothing', async () => {
    const p = makePage().show([SAYING]);
    p.Panels.hubHears(['dismiss-finished', 'agent-texts']);
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.onScreen(said(p, 'a1'));
    await settle();
    assert(p.sent('/api/bg/seen').length === 0, 'told');
  });

  // Dismissing: at once when all was seen, asking first when not.

  await testAsync('a row whose agent said nothing unseen is dismissed at once', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(0)]);
    dismissBtn(p, 'a1').click();
    await settle();
    const sent = p.sent('/api/bg/dismiss');
    assert(sent.length === 1 && sent[0].confirmed === false && sent[0].seq === 3,
           JSON.stringify(sent));
  });

  await testAsync('one with unseen texts asks first, in its ✕\'s place, saying how many', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(3)]);
    dismissBtn(p, 'a1').click();
    await settle();
    assert(p.sent('/api/bg/dismiss').length === 0, 'dismissed without asking');
    const q = p.win.document.querySelector('.bg-row-ask[data-bg-ask="a1"]');
    assert(q && q.textContent.includes('Dismiss? 3 unread messages'), q ? q.textContent : 'no question');
    assert(!p.row('a1').classList.contains('expanded'), 'the click opened the row');
    q.querySelector('.bg-row-yes').click();
    await settle();
    const sent = p.sent('/api/bg/dismiss');
    assert(sent.length === 1 && sent[0].confirmed === true, JSON.stringify(sent));
  });

  await testAsync('the second click of a double click on the ✕ is no answer', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(2)]);
    dismissBtn(p, 'a1').click();
    await settle();
    p.win.document.querySelector('.bg-row-yes').dispatchEvent(
      new p.win.MouseEvent('click', { bubbles: true, detail: 2 }));
    await settle();
    assert(p.sent('/api/bg/dismiss').length === 0, 'a double click dismissed it');
  });

  await testAsync('No takes the row\'s question back, and its ✕ is there again', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(1)]);
    dismissBtn(p, 'a1').click();
    await settle();
    p.win.document.querySelector('.bg-row-no').click();
    assert(!p.win.document.querySelector('.bg-row-ask'), 'still asking');
    assert(dismissBtn(p, 'a1'), 'no ✕');
    assert(p.sent('/api/bg/dismiss').length === 0, 'No dismissed it');
    dismissBtn(p, 'a1').click();
    await settle();
    assert(p.win.document.querySelector('.bg-row-ask'), 'cannot be asked again');
  });

  await testAsync('so do Escape and a click elsewhere', async () => {
    const p = onANewHub().show([SHELL], [KEPT_UNSEEN(1)]);
    dismissBtn(p, 'a1').click();
    await settle();
    p.win.document.dispatchEvent(new p.win.KeyboardEvent('keydown', { key: 'Escape' }));
    assert(!p.win.document.querySelector('.bg-row-ask'), 'Escape left it');
    dismissBtn(p, 'a1').click();
    await settle();
    p.row('b1').dispatchEvent(new p.win.MouseEvent('pointerdown', { bubbles: true }));
    assert(!p.win.document.querySelector('.bg-row-ask'), 'a click elsewhere left it');
    assert(p.sent('/api/bg/dismiss').length === 0, 'dismissed');
  });

  await testAsync('the row ending again takes it back', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(1)]);
    dismissBtn(p, 'a1').click();
    await settle();
    p.show([], [{ ...KEPT_UNSEEN(1), seq: 9 }]);
    assert(!p.win.document.querySelector('.bg-row-ask'), 'still asking about another ending');
  });

  await testAsync('a rebuilt panel keeps the question, a tick that changes nothing too', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(2)]);
    dismissBtn(p, 'a1').click();
    await settle();
    p.show([], [KEPT_UNSEEN(2)]);
    p.show([SHELL], [KEPT_UNSEEN(2)]);           // rebuilt
    const q = p.win.document.querySelector('.bg-row-ask[data-bg-ask="a1"]');
    assert(q && q.textContent.includes('2 unread'), 'the question went with a rebuild');
    q.querySelector('.bg-row-yes').click();
    await settle();
    assert(p.sent('/api/bg/dismiss').length === 1, 'its Yes does nothing after a rebuild');
  });

  await testAsync('dismissing them all goes at once when nothing is unseen', async () => {
    const p = onANewHub().show([SHELL], [KEPT_UNSEEN(0), GRACED]);
    allBtn(p).click();
    await settle();
    const sent = p.sent('/api/bg/dismiss-finished');
    assert(sent.length === 1 && sent[0].confirmed === false && sent[0].rows.length === 2,
           JSON.stringify(sent));
    assert(!asking(p), 'asked');
  });

  await testAsync('and asks, saying what would be lost, when something is', async () => {
    const two = { ...KEPT_UNSEEN(4), task_id: 'a2', tool_use_id: 'toolu_two', seq: 4 };
    const p = onANewHub().show([SHELL], [KEPT_UNSEEN(3), two, GRACED]);
    allBtn(p).click();
    await settle();
    assert(p.sent('/api/bg/dismiss-finished').length === 0, 'dismissed without asking');
    assert(question(p).textContent.includes('Dismiss 3 finished? 7 unread messages from 2 agents'),
           question(p).textContent);
    answer(p, 'yes');
    await settle();
    const sent = p.sent('/api/bg/dismiss-finished');
    assert(sent.length === 1 && sent[0].confirmed === true, JSON.stringify(sent));
  });

  await testAsync('what is read meanwhile, here or elsewhere, changes what it says', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(3)]);
    allBtn(p).click();
    await settle();
    p.show([], [KEPT_UNSEEN(1)]);                // read in another tab
    assert(asking(p), 'the question went');
    assert(question(p).textContent.includes('1 unread message from 1 agent'),
           question(p).textContent);
  });

  await testAsync('the hub knowing of more unseen than the rows said asks', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(0)]);
    p.answers['/api/bg/dismiss-finished'] = () => ({ ok: false, error: 'unseen',
                                                     unseen: 2, agents: 1 });
    allBtn(p).click();
    await settle();
    assert(asking(p), 'not asked');
    assert(question(p).textContent.includes('2 unread messages from 1 agent'),
           question(p).textContent);
    p.answers['/api/bg/dismiss'] = () => ({ ok: false, error: 'unseen', unseen: 1, agents: 1 });
    answer(p, 'no');
    dismissBtn(p, 'a1').click();
    await settle();
    const q = p.win.document.querySelector('.bg-row-ask');
    assert(q && q.textContent.includes('1 unread message'), q ? q.textContent : 'not asked');
  });

  // The review's findings.

  await testAsync('a text before its row survives a drawing of the panel without it', async () => {
    const p = onANewHub().show([SHELL]);
    p.Panels.agentText(said3(15, 1, 'early'));       // its row not drawn yet
    p.show([SHELL]);                                // a tick from before it
    p.show([SHELL, SAYING]);
    assert(said(p, 'a1') && said(p, 'a1').textContent === 'early', 'forgotten');
    p.show([SHELL]);                                // its row gone, once drawn
    p.show([SHELL, SAYING]);
    assert(!said(p, 'a1'), 'kept after its row went');
  });

  await testAsync('an agent\'s first text opens its row without drawing the panel again', async () => {
    const p = onANewHub().show([SAYING, SHELL]);
    const shell = p.row('b1');
    assert(!p.row('a1').classList.contains('expandable'), 'opens before it said anything');
    p.Panels.agentText(said3(15, 1, 'first'));
    assert(p.row('b1') === shell, 'the panel was drawn again');
    assert(p.row('a1').classList.contains('expandable')
           && p.row('a1').querySelector('.item-caret'), 'it does not open');
    pages(p, [{ n: 15, k: 1, text: 'first' }], 5);
    p.row('a1').click();
    await settle();
    assert(JSON.stringify(logTexts(p, 'a1')) === '["first"]', JSON.stringify(logTexts(p, 'a1')));
  });

  await testAsync('a silent agent\'s row does not open', async () => {
    const p = onANewHub().show([SAYING]);
    p.row('a1').click();
    await settle();
    assert(!p.row('a1').classList.contains('expanded'), 'opened on nothing');
    assert(p.sent('/api/text/page').length === 0, 'loaded for nothing');
  });

  await testAsync('a line cut short on screen is not the text seen', async () => {
    const p = onANewHub().show([SAYING]);
    p.Panels.agentText(said3(15, 1, 'the start of a long report', { cut: 4000 }));
    p.onScreen(said(p, 'a1'));
    await settle();
    assert(p.sent('/api/bg/seen').length === 0, JSON.stringify(p.sent('/api/bg/seen')));
  });

  await testAsync('a text read whole goes in place, the rest of the list untouched', async () => {
    const p = onANewHub().show([SAYING]);
    pages(p, TEXTS, 5);
    p.answers['/api/text/whole'] = (b) => ({ ok: true, n: b.n, text: 'all of text 6' });
    p.Panels.agentText(said3(15, 5, 'text 5'));
    p.row('a1').click();
    await settle();
    const first = log(p, 'a1').querySelector('.agent-said-item');
    p.Panels.agentText(said3(16, 6, 'all of', { cut: 7 }));
    await settle();
    assert(log(p, 'a1').querySelector('.agent-said-item') === first, 'the list was drawn again');
    assert(logTexts(p, 'a1').slice(-1)[0] === 'all of text 6', JSON.stringify(logTexts(p, 'a1')));
    const last = log(p, 'a1').querySelector('.agent-said-item:last-child');
    assert(p.watched.has(last), 'the whole text is not watched');
  });

  await testAsync('Yes dismisses the rows it asked about, at once', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(3), GRACED]);
    let hold;
    p.answers['/api/bg/seen'] = () => new Promise(r => { hold = r; });
    allBtn(p).click();
    await settle();
    p.Panels.agentText(said3(15, 1, 'read now'));
    p.onScreen(said(p, 'a1'));                   // a tell under way, unanswered
    await settle();
    answer(p, 'yes');
    const sent = p.sent('/api/bg/dismiss-finished');
    assert(sent.length === 1 && sent[0].confirmed === true
           && JSON.stringify(sent[0].rows) === JSON.stringify([{ task_id: 'a1', seq: 3 },
                                                               { task_id: 'b2', seq: 5 }]),
           JSON.stringify(sent));
    hold({ ok: true });
  });

  await testAsync('rows that changed while a click waited are asked about, not sent', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(0)]);
    let hold;
    p.answers['/api/bg/seen'] = () => new Promise(r => { hold = r; });
    p.Panels.agentText(said3(15, 1, 'read now'));
    p.onScreen(said(p, 'a1'));                   // a tell under way
    await settle();
    allBtn(p).click();                           // waits for it
    p.show([], [KEPT_UNSEEN(0), GRACED]);         // a row more meanwhile
    hold({ ok: true, unseen: { [AGENT_TU]: 0 } });
    await settle();
    assert(p.sent('/api/bg/dismiss-finished').length === 0, 'sent rows never clicked');
    assert(asking(p), 'not asked');
  });

  await testAsync('and a row that ended again while its click waited', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(0)]);
    let hold;
    p.answers['/api/bg/seen'] = () => new Promise(r => { hold = r; });
    p.Panels.agentText(said3(15, 1, 'read now'));
    p.onScreen(said(p, 'a1'));
    await settle();
    dismissBtn(p, 'a1').click();
    p.show([], [{ ...KEPT_UNSEEN(0), seq: 9 }]);
    hold({ ok: true, unseen: { [AGENT_TU]: 0 } });
    await settle();
    assert(p.sent('/api/bg/dismiss').length === 0, 'sent an ending never clicked');
    assert(p.win.document.querySelector('.bg-row-ask'), 'not asked');
  });

  await testAsync('read to the end, the question says nothing is unread', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(0)]);
    p.answers['/api/bg/dismiss-finished'] = () => ({ ok: false, error: 'unseen',
                                                     unseen: 2, agents: 1 });
    allBtn(p).click();
    await settle();
    assert(/2 unread messages/.test(question(p).textContent), question(p).textContent);
    p.show([], [KEPT_UNSEEN(2)]);                 // the panels say it too
    p.show([], [KEPT_UNSEEN(0)]);                 // and then all is read
    assert(asking(p), 'the question went');
    const q = question(p).querySelector('.bg-ask-q').textContent;
    assert(q === 'Dismiss 1 finished?', q);
  });

  await testAsync('what the hub did not take is told again before a dismissal', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(1)]);
    let fail = true;
    p.answers['/api/bg/seen'] = () => (fail ? { ok: false }
                                       : { ok: true, unseen: { [AGENT_TU]: 0 } });
    p.Panels.agentText(said3(15, 1, 'the only one'));
    p.onScreen(said(p, 'a1'));
    await settle();
    fail = false;
    dismissBtn(p, 'a1').click();
    await settle();
    const urls = p.posts.map(x => x.url);
    assert(JSON.stringify(urls) === '["/api/bg/seen","/api/bg/seen","/api/bg/dismiss"]',
           JSON.stringify(urls));
    assert(JSON.stringify(p.sent('/api/bg/seen')[1].seen) === JSON.stringify({ [AGENT_TU]: [[1, 1]] }),
           JSON.stringify(p.sent('/api/bg/seen')));
    assert(!p.win.document.querySelector('.bg-row-ask'), 'asked about a text read');
  });

  await testAsync('a dismissal waits for what was seen to be told first', async () => {
    const p = onANewHub().show([], [KEPT_UNSEEN(1)]);
    p.answers['/api/bg/seen'] = () => ({ ok: true, unseen: { [AGENT_TU]: 0 } });
    p.Panels.agentText(said3(15, 1, 'the only one'));
    p.onScreen(said(p, 'a1'));                   // seen, being told
    dismissBtn(p, 'a1').click();
    await settle();
    assert(JSON.stringify(p.posts.map(x => x.url)) === '["/api/bg/seen","/api/bg/dismiss"]',
           JSON.stringify(p.posts.map(x => x.url)));
    assert(p.sent('/api/bg/dismiss')[0].confirmed === false, 'asked about a text just read');
    assert(!p.win.document.querySelector('.bg-row-ask'), 'asked about a text just read');
  });
}

(async () => {
  await tests2();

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
