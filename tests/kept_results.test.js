/* A tool's result, or a finished task's output, the hub keeps instead of
 * sending is read when its block is opened -- and the list keeps no more
 * text than its budget.
 *
 * Three tabs on one session ran out of memory on 2026-12-16 (resolved-issues.md,
 * "Tabs on one session ran out of memory"): a tab kept every result it was
 * sent, whole, in its collapsed block, and bounded how many messages it kept,
 * not how much text.  Now a long result comes as `kept`, its length; its
 * block reads it a page at a time when it is opened (Util.TextReader, against
 * POST /api/text/page, faked here), and lets go of it when it is closed.  And
 * the list counts the text it holds (Chat.held): past SCROLLBACK_CHARS the
 * blocks opened longest ago let go first, then the oldest messages go, and a
 * line at the top says how many.
 *
 * Drives util.js and chat.js as the page loads them, in jsdom.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const STATIC = path.join(__dirname, '..', 'static');
const CHAT_JS = require('./chat_source');
const UTIL_JS = fs.readFileSync(path.join(STATIC, 'util.js'), 'utf8');

let failures = 0;
let ran = 0;
const queue = [];

function test(name, fn) { queue.push([name, fn]); }

function assert(cond, msg) {
  if (!cond) throw new Error(msg || 'assertion failed');
}

/** A page with chat.js on a list of messages, and a fake hub behind fetch:
 *  each request waits until the test answers it. */
function makePage() {
  const dom = new JSDOM('<!doctype html><html><body><div id="messages"></div></body></html>',
                        { url: 'http://localhost:8420/?rid=s1', runScripts: 'outside-only' });
  const win = dom.window;
  const frames = [];
  win.setTimeout = (fn) => { frames.push(fn); return frames.length; };
  win.clearTimeout = () => {};
  win.requestAnimationFrame = (fn) => { frames.push(() => fn(0)); return frames.length; };
  win.cancelAnimationFrame = () => {};
  win.HTMLElement.prototype.scrollIntoView = () => {};
  const asked = [];
  win.fetch = (url, opts) => new Promise((resolve, reject) => {
    asked.push({ url, body: JSON.parse(opts.body), resolve, reject });
  });
  win.eval(UTIL_JS + '\n;window.Util = Util;\n' + CHAT_JS + '\n;window.Chat = Chat;');
  win.Chat.init();
  const el = win.document.getElementById('messages');
  const page = {
    win, el, asked,
    get Chat() { return win.Chat; },
    hear(msg) {
      win.Chat.handleMessage(msg);
      page.frames();
      return page;
    },
    frames() {
      for (let g = 0; frames.length && g < 1000; g++) frames.shift()();
    },
    /** Answer the oldest request still waiting with *body*, and let the
     *  page take it. */
    async answer(body) {
      const req = asked.find(r => !r.done);
      assert(req, 'nothing was asked');
      req.done = true;
      req.resolve({ json: () => Promise.resolve(body) });
      await settle();
      page.frames();
      return req;
    },
    async fail() {
      const req = asked.find(r => !r.done);
      req.done = true;
      req.reject(new Error('down'));
      await settle();
      page.frames();
    },
    block(id) { return el.querySelector(`.msg-tool[data-tool-use-id="${id}"]`); },
    toggle(block) {
      block.querySelector('.tool-header').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
      page.frames();
    },
    shown(block) {
      return [...block.querySelectorAll('.kept-text pre')].map(p => p.textContent).join('|');
    },
    more(block) { return block.querySelector('.kept-more').textContent; },
    clickMore(block) {
      block.querySelector('.kept-next').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
      page.frames();
    },
    held() { return win.Chat.held().chars; },
  };
  return page;
}

function settle() { return new Promise(r => setImmediate(r)); }

const LONG = 70000;

function use(id, name = 'Read') {
  return { type: 'tool_use', tool_use_id: id, name, input: { file_path: 'x' },
           status: 'running', header: { name } };
}
function kept(id, chars = LONG, more = {}) {
  return { type: 'tool_result', tool_use_id: id, name: 'Read', is_error: false,
           status: 'complete', content: `[${chars} characters, kept by the hub: reload]`,
           kept: chars, size_hint: '9 lines, 70.0k chars', ...more };
}
function page(n, text, rest, cursor) {
  return { ok: true, items: [{ n, text, rest }], more: rest > 0, rest, cursor };
}
function whole(id, content) {
  return { type: 'tool_result', tool_use_id: id, name: 'Read', is_error: false,
           status: 'complete', content, size_hint: '1 line' };
}

// --- a result the hub keeps -----------------------------------------------------

test('a kept result is read only when its block is opened', async () => {
  const p = makePage().hear(use('t1')).hear(kept('t1'));

  assert(!p.asked.length, 'read before it was opened');
  assert(!p.block('t1').textContent.includes('kept by the hub'),
         'the words for an older page were drawn');
  assert(p.block('t1')._keeps === JSON.stringify({ file_path: 'x' }).length,
         'it keeps the words for an older page');
  assert(p.shown(p.block('t1')) === '', 'holds text unopened');
  assert(p.block('t1').querySelector('.tool-size-hint').textContent === '9 lines, 70.0k chars');
});

test('opening it reads its first page, and "load more" the next, from where it stopped', async () => {
  const p = makePage().hear(use('t1')).hear(kept('t1'));

  p.toggle(p.block('t1'));
  const first = p.asked[0];
  assert(first.url === '/api/text/page', first.url);
  assert(first.body.kind === 'result' && first.body.key === 't1' && first.body.after === -1
         && first.body.rid === 's1', JSON.stringify(first.body));
  assert(/loading/.test(p.more(p.block('t1'))), 'says nothing while it loads');
  await p.answer(page(0, 'A'.repeat(65536), 4464, 70001));

  assert(p.shown(p.block('t1')) === 'A'.repeat(65536), 'the page is not shown');
  assert(/load more \(4,464 more characters\)/.test(p.more(p.block('t1'))), p.more(p.block('t1')));

  p.clickMore(p.block('t1'));
  const second = p.asked[1];
  assert(second.body.after === 0 && second.body.cursor === 70001, JSON.stringify(second.body));
  await p.answer(page(1, 'B'.repeat(4464), 0, 74600));

  assert(p.shown(p.block('t1')) === 'A'.repeat(65536) + 'B'.repeat(4464));
  assert(p.more(p.block('t1')) === '', `still offers ${p.more(p.block('t1'))}`);
});

test('closing it lets go of what it read, and opening it again reads it again', async () => {
  const p = makePage().hear(use('t1')).hear(kept('t1'));
  p.toggle(p.block('t1'));
  await p.answer(page(0, 'A'.repeat(500), 0, 600));

  p.toggle(p.block('t1'));

  assert(p.shown(p.block('t1')) === '', 'still holds what it read');
  p.toggle(p.block('t1'));
  assert(p.asked.length === 2 && p.asked[1].body.after === -1, 'not read again from the start');
});

test('an answer that comes after its block was closed is dropped', async () => {
  const p = makePage().hear(use('t1')).hear(kept('t1'));
  p.toggle(p.block('t1'));
  p.toggle(p.block('t1'));

  await p.answer(page(0, 'late', 0, 5));

  assert(p.shown(p.block('t1')) === '', 'a closed block took it');
});

test('a block open while its result comes reads it at once', async () => {
  const p = makePage().hear(use('t1'));
  p.toggle(p.block('t1'));
  assert(!p.asked.length);

  p.hear(kept('t1'));

  assert(p.asked.length === 1 && p.asked[0].body.key === 't1', 'not read');
  await p.answer(page(0, 'streamed in', 0, 12));
  assert(p.shown(p.block('t1')) === 'streamed in');
});

test('a result that comes again takes the place of the first, read once', async () => {
  const p = makePage().hear(use('t1'));
  p.toggle(p.block('t1'));
  p.hear(kept('t1'));
  await p.answer(page(0, 'once', 0, 5));

  p.hear(kept('t1'));

  assert(p.asked.length === 2, `asked ${p.asked.length} times`);
  await p.answer(page(0, 'again', 0, 6));
  assert(p.shown(p.block('t1')) === 'again', p.shown(p.block('t1')));
  assert(p.block('t1').querySelectorAll('.kept-text').length === 1, 'drawn twice');
  assert(p.block('t1')._kept.length === 1, 'the first is still read into');
});

test('the first, still on its way when the second comes, is read into nothing', async () => {
  const p = makePage().hear(use('t1'));
  p.toggle(p.block('t1'));
  p.hear(kept('t1'));
  p.hear(kept('t1'));

  await p.answer(page(0, 'late', 4, 5));

  assert(p.block('t1')._kept.length === 1, `${p.block('t1')._kept.length} read into`);
  assert(p.more(p.block('t1')) === 'loading…', p.more(p.block('t1')));
});

test('one the hub no longer keeps says so', async () => {
  const p = makePage().hear(use('t1')).hear(kept('t1'));
  p.toggle(p.block('t1'));

  await p.answer({ ok: false, error: 'not kept' });

  assert(/no longer keeps/.test(p.more(p.block('t1'))), p.more(p.block('t1')));
  assert(!p.block('t1').querySelector('.kept-next'), 'offers to try again');
});

test('one that could not be had can be asked for again', async () => {
  const p = makePage().hear(use('t1')).hear(kept('t1'));
  p.toggle(p.block('t1'));

  await p.fail();
  assert(/could not load it/.test(p.more(p.block('t1'))), p.more(p.block('t1')));
  p.clickMore(p.block('t1'));

  assert(p.asked.length === 2 && p.asked[1].body.after === -1, 'not asked again');
  await p.answer(page(0, 'got it', 0, 7));
  assert(p.shown(p.block('t1')) === 'got it');
});

test('an error kept is read the same, and its block says it failed', async () => {
  const p = makePage().hear(use('t1')).hear(kept('t1', 5000, { is_error: true, status: 'error' }));

  const block = p.block('t1');
  assert(block.querySelector('.tool-status-icon').classList.contains('error'));
  p.toggle(block);
  assert(block.querySelector('.kept-text .detail-label').textContent === 'Result (error)');
  await p.answer(page(0, 'Exit code 1\nboom', 0, 20));
  assert(p.shown(block) === 'Exit code 1\nboom');
});

test('one from the history is read the same way', async () => {
  const p = makePage().hear({ type: 'history', more_above: 0, messages: [
    { ...use('h1'), status: 'complete', is_history: true },
    { ...kept('h1'), is_history: true }] });
  p.frames();

  p.toggle(p.block('h1'));

  assert(p.asked.length === 1 && p.asked[0].body.key === 'h1');
  await p.answer(page(0, 'from the transcript', 0, null));
  assert(p.shown(p.block('h1')) === 'from the transcript');
});

// --- a result sent whole ----------------------------------------------------------

test('a short result is shown when its block opens, with no request', () => {
  const p = makePage().hear(use('t1'));

  p.hear(whole('t1', 'short and whole'));
  assert(!p.block('t1').querySelector('.tool-detail pre'), 'drawn closed');
  p.toggle(p.block('t1'));

  assert(p.block('t1').querySelector('.tool-detail pre:last-of-type').textContent
         === 'short and whole');
  assert(!p.asked.length);
});

test('an older hub\'s long result keeps its start and says what went', () => {
  const p = makePage().hear(use('t1'));

  p.hear(whole('t1', 'z'.repeat(5 * 1024 * 1024)));
  p.toggle(p.block('t1'));

  const pres = p.block('t1').querySelectorAll('.tool-detail pre');
  assert(pres[pres.length - 1].textContent.length === 64 * 1024, 'not cut to a page');
  assert(/5,177,344 more characters not kept/.test(p.block('t1').textContent),
         'does not say what went');
});

// --- a finished task -------------------------------------------------------------

function done(more) {
  return { type: 'bg_complete', task_id: 'b1', name: 'build', status: 'completed', ...more };
}

test('a task\'s kept output and summary are read under the key its ending was sent', async () => {
  const p = makePage().hear(done({
    command: 'make', headline: 'Built 3 targets', summary: '[kept]', summary_kept: 2000,
    output: '[kept]', output_kept: 9000, key: 'bg-abc', output_note: 'The first 10 bytes are not shown',
  }));
  const row = p.el.querySelector('[data-bg-task-id="b1"]');

  assert(row.querySelector('.tool-summary').textContent === 'build — Built 3 targets');
  assert(!row.textContent.includes('[kept]'), 'the words for an older page were drawn');
  p.toggle(row);
  const keys = p.asked.map(r => `${r.body.kind}:${r.body.key}`);
  assert(keys.join() === 'output:bg-abc.summary,output:bg-abc.output', keys.join());
  await p.answer(page(0, 'the summary', 0, 3));
  await p.answer(page(0, 'the output', 0, 3));

  assert(p.shown(row) === 'the summary|the output', p.shown(row));
  const labels = [...row.querySelectorAll('.detail-label')].map(l => l.textContent);
  assert(labels.join() === 'Command,Summary,Output', labels.join());
  const note = row.querySelector('.kept-text:last-child .detail-field');
  assert(note && /not shown/.test(note.textContent)
         && note.nextElementSibling.tagName === 'PRE', 'the note is not above the output');
});

test('its headline is the hub\'s, even when empty', () => {
  const p = makePage().hear(done({ headline: '', output: 'x', command: 'x' }));

  assert(p.el.querySelector('.tool-summary').textContent === 'build');
});

// --- the reader --------------------------------------------------------------------

test('a reader asks for one page at a time', async () => {
  const p = makePage();
  const r = new p.win.Util.TextReader('result', 'k', () => {});

  r.next();
  r.next();
  assert(p.asked.length === 1, `asked ${p.asked.length} times at once`);
  await p.answer(page(0, 'one', 3, 4));
  r.next();
  assert(p.asked.length === 2 && p.asked[1].body.after === 0);
});

test('a reader does not take a page it has again', async () => {
  const p = makePage();
  const got = [];
  const r = new p.win.Util.TextReader('result', 'k', (_r, how, pg) => got.push(pg.items.length));
  r.next();
  await p.answer(page(0, 'one', 3, 4));

  r.next();
  await p.answer(page(0, 'one', 3, 4));

  assert(got.join() === '1,0', got.join());
});

test('a reader takes an answer that is no page for a failure, not for gone', async () => {
  const p = makePage();
  const hows = [];
  const r = new p.win.Util.TextReader('result', 'k', (_r, how) => hows.push(how));
  r.next();

  await p.answer({ ok: false, error: 'not ready' });

  assert(hows.join() === 'failed' && r.failed && !r.gone, hows.join());
});

// --- the budget ------------------------------------------------------------------

function said(i, chars) {
  return { type: 'assistant_text', delta: false, content: `${i}:` + 'w'.repeat(chars) };
}

/** The text of the messages in the list: not the line that says how many
 *  went, nor a group's header -- and what a block keeps, not drawn, to draw
 *  its detail from when it opens (_keeps). */
function listText(p) {
  return [...p.el.querySelectorAll('.msg:not(.msg-trimmed)')]
    .reduce((n, c) => n + c.textContent.length + (c._keeps || 0), 0);
}

test('what an opened block reads is counted, and nothing once it is closed', async () => {
  const p = makePage().hear(use('t1')).hear(kept('t1'));
  const before = p.held();

  // What its detail draws, its input with it, and every page it reads.
  const drawn = () => p.block('t1').querySelector('.tool-detail').textContent.length;
  p.toggle(p.block('t1'));
  assert(p.held() === before + drawn(), `counts ${p.held() - before}, drew ${drawn()}`);
  await p.answer(page(0, 'A'.repeat(65536), 4464, 70001));
  assert(drawn() > 65536 && p.held() === before + drawn(),
         `counts ${p.held() - before}, drew ${drawn()}`);
  p.clickMore(p.block('t1'));
  await p.answer(page(1, 'B'.repeat(4464), 0, 74600));
  assert(drawn() > LONG && p.held() === before + drawn());

  p.toggle(p.block('t1'));
  assert(p.held() === before, `counts ${p.held() - before} closed`);
  p.toggle(p.block('t1'));
  p.toggle(p.block('t1'));
  await p.answer(page(0, 'late', 0, 5));
  assert(p.held() === before, 'an answer for a closed block was counted');
});

test('a result sent whole is counted, of an older hub\'s its start alone', () => {
  const p = makePage().hear(use('t1')).hear(use('t2'));
  const before = p.held();

  p.hear(whole('t1', 'short and whole'));
  assert(p.held() - before >= 'short and whole'.length, 'not counted');
  p.hear(whole('t2', 'z'.repeat(5 * 1024 * 1024)));

  const counted = p.held() - before;
  assert(counted >= 'short and whole'.length + 64 * 1024 && counted < 70 * 1024,
         `counts ${counted}`);
});

test('past its budget the list lets its oldest messages go, and says how many', () => {
  const p = makePage();
  const budget = p.Chat.held().budget;
  const each = Math.floor(budget / 10);

  for (let i = 0; i < 25; i++) p.hear(said(i, each));

  assert(p.held() <= budget, `holds ${p.held()} of a budget of ${budget}`);
  assert(p.held() === listText(p), `counts ${p.held()}, holds ${listText(p)}`);
  const note = p.el.firstElementChild;
  const left = [...p.el.querySelectorAll('.msg-assistant')].map(m => m.textContent.split(':')[0]);
  assert(left[left.length - 1] === '24', 'the newest went');
  assert(note.classList.contains('msg-trimmed')
         && note.textContent.startsWith(`${Number(left[0])} earlier messages`), note.textContent);
  assert(p.Chat.held().trimmed === Number(left[0]));
});

test('a trim leaves the list a fifth under its budget, not empty', () => {
  const p = makePage();
  const budget = p.Chat.held().budget;
  let least = Infinity;

  for (let i = 0; i < 25; i++) {
    p.hear(said(i, Math.floor(budget / 10)));
    if (p.Chat.held().trimmed) least = Math.min(least, p.held());
  }

  assert(least >= budget * 0.7 && least <= budget * 0.8, `held ${least} of ${budget} at least`);
});

test('the block being read keeps what it read, and the trim stops short of it', async () => {
  const p = makePage();
  const budget = p.Chat.held().budget;
  const tenth = Math.floor(budget / 10);
  for (let i = 0; i < 2; i++) p.hear(said(i, tenth));
  p.hear(use('a')).hear(kept('a', budget));
  p.toggle(p.block('a'));
  await p.answer(page(0, 'k'.repeat(budget / 2), 0, 1));

  for (let i = 2; i < 12; i++) p.hear(said(i, tenth));

  assert(p.block('a') && p.shown(p.block('a')).length === budget / 2, 'the one being read went');
  assert(p.Chat.held().trimmed === 2, `${p.Chat.held().trimmed} went, not the 2 before it`);
});

test('a block the user closed is out of the order', async () => {
  const p = makePage();
  const budget = p.Chat.held().budget;
  for (const id of ['a', 'b']) p.hear(use(id)).hear(kept(id, budget));
  p.toggle(p.block('a'));
  await p.answer(page(0, 'k'.repeat(budget / 2), 0, 1));
  p.toggle(p.block('b'));
  await p.answer(page(0, 'k'.repeat(budget / 20), 0, 1));
  p.toggle(p.block('b'));

  for (let i = 0; i < 6; i++) p.hear(said(i, Math.floor(budget / 10)));

  assert(p.shown(p.block('a')).length === budget / 2, 'the block being read let go');
});

test('a reply still streaming is not trimmed away, nor what came after it', () => {
  // A system message does not end the stream: a trim past the count must
  // stop short of the reply, or what streams on into it is seen by nobody.
  const p = makePage();
  p.Chat.setMaxDomMessages(5);
  p.hear(said(0, 10)).hear(said(1, 10));
  p.hear({ type: 'assistant_text', delta: true, content: 's'.repeat(50000) });
  for (let i = 0; i < 10; i++) p.hear({ type: 'system_msg', content: `note ${i}` });
  assert(p.Chat.held().trimmed === 2, `${p.Chat.held().trimmed} went, not the 2 before it`);
  const before = p.held();

  p.hear({ type: 'assistant_text', delta: true, content: 't'.repeat(10) });
  p.hear({ type: 'turn_end', status: 'success' });

  const reply = p.el.querySelector('.msg-assistant');
  assert(reply && reply.textContent === 's'.repeat(50000) + 't'.repeat(10), 'the reply went');
  assert(p.held() - before >= 50010 && p.held() - before < 50100,
         `counted ${p.held() - before} for it`);
});

test('a question trimmed away, answered, counts nothing for it', () => {
  // Its answer draws its block again: one no longer in the list must not
  // take off, or add, what the trim already took off whole (_gone).
  const p = makePage();
  p.Chat.setMaxDomMessages(3);
  p.hear({ type: 'tool_use', tool_use_id: 'q1', name: 'AskUserQuestion', status: 'running',
           input: { questions: [{ question: 'Which one?', header: 'Pick', multiSelect: false,
                                  options: [{ label: 'A', description: 'a' }] }] } });
  p.hear({ type: 'tool_result', tool_use_id: 'q1', is_error: true, awaiting_reply: true,
           content: "AskUserQuestion isn't supported in this interface, so it was not run." });
  for (let i = 0; i < 6; i++) p.hear({ type: 'system_msg', content: `note ${i}` });
  assert(!p.block('q1'), 'the question is still there');

  p.hear({ type: 'user_message', content: 'A' });

  // What the list counts is what it holds: its messages, all of them text.
  const shown = [...p.el.children].filter(c => !c.classList.contains('msg-trimmed'))
    .reduce((n, c) => n + c.textContent.length, 0);
  assert(p.held() === shown, `counts ${p.held()} for ${shown} shown`);
});

test('so the block opened before a closed one is still the one opened last', () => {
  const p = makePage();
  const tenth = Math.floor(p.Chat.held().budget / 10);
  for (let i = 0; i < 9; i++) p.hear(said(i, tenth));
  p.hear(use('c'));
  p.toggle(p.block('c'));
  p.hear(use('b'));
  p.toggle(p.block('b'));
  p.toggle(p.block('b'));
  assert(p.Chat.held().trimmed === 0, 'trimmed before the budget was passed');

  p.hear(said(9, 2 * tenth));

  assert(p.Chat.held().trimmed > 0, 'nothing was trimmed');
  assert(p.block('c').querySelector('.tool-detail.open'), 'the block opened last was closed');
});

test('a block whose result came again is still the one being read', async () => {
  const p = makePage();
  const budget = p.Chat.held().budget;
  p.hear(use('a'));
  p.toggle(p.block('a'));
  p.hear(kept('a', budget));
  await p.answer(page(0, 'once', 0, 1));
  p.hear(kept('a', budget));
  await p.answer(page(0, 'k'.repeat(budget / 2), 0, 1));

  // Past the budget without it: it is still the only one open, being read.
  for (let i = 0; i < 11; i++) p.hear(said(i, Math.floor(budget / 10)));

  assert(p.shown(p.block('a')) === 'k'.repeat(budget / 2), 'the only open block let go');
});

test('each kind of message counts the text it draws', () => {
  const p = makePage();
  const kinds = [
    { type: 'user_message', content: 'a prompt' },
    { type: 'peer_message', name: 'other', body: 'a word from another session' },
    { type: 'agent_report', name: 'probe', status: 'completed', text: '**found** it' },
    { type: 'injected_prompt', content: 'a reminder\nover two lines' },
    { type: 'assistant_text', delta: false, content: 'a reply with `code`' },
    use('t1', 'Write'),
    { type: 'thinking', content: 'thought\nover lines' },
    { type: 'bg_started', task_id: 'b1', name: 'build', command: 'make all' },
    done({ command: 'make', output: 'built', headline: 'built' }),
    { type: 'system_msg', subtype: 'info', data: { message: 'a notice' } },
    { type: 'btw_start', id: 'q', question: 'by the way?' },
    { type: 'command_data', label: 'cost', data: { total: 3 } },
  ];
  for (const msg of kinds) {
    const before = p.held();
    p.hear(msg);
    const all = p.el.querySelectorAll('.msg');
    const el = all[all.length - 1];
    const held = el.textContent.length + (el._keeps || 0);
    assert(p.held() - before === held,
           `${msg.type}: counted ${p.held() - before}, holds ${held}`);
  }
  const before = p.held();
  p.hear({ type: 'btw_delta', id: 'q', text: 'an answer' });
  assert(p.held() - before === 'an answer'.length, 'a /btw answer is not counted');
});

test('a streamed reply is counted when it ends', () => {
  const p = makePage();

  for (const t of ['A streamed ', 'reply, ', 'in parts.']) {
    p.hear({ type: 'assistant_text', delta: true, content: t });
  }
  p.hear({ type: 'turn_end', turns: 1, duration: '1s', subtype: 'success' });

  assert(p.held() === listText(p) && p.held() >= 'A streamed reply, in parts.'.length,
         `counts ${p.held()} of ${listText(p)}`);
});

test('what a trim takes from groups is taken off exactly', () => {
  const p = makePage();
  const budget = p.Chat.held().budget;
  const input = { content: 'i'.repeat(Math.floor(budget / 30)) };

  for (let i = 0; i < 20; i++) {
    p.hear(said(i, 10));
    for (const n of [0, 1, 2]) p.hear({ ...use(`g${i}-${n}`, 'Write'), input });
  }
  p.hear(said(99, 10));

  assert(p.el.querySelector('.activity-group'), 'no run was grouped');
  assert(p.Chat.held().trimmed > 0, 'nothing went');
  assert(p.held() === listText(p), `counts ${p.held()}, holds ${listText(p)}`);
});

test('an answer for a block trimmed away meanwhile is dropped', async () => {
  const p = makePage();
  p.Chat.setMaxDomMessages(5);
  p.hear(use('t1')).hear(kept('t1'));
  p.toggle(p.block('t1'));
  for (let i = 0; i < 10; i++) p.hear(said(i, 10));
  assert(!p.block('t1'), 'the block is still there');
  const held = p.held();

  await p.answer(page(0, 'late'.repeat(1000), 0, 5));

  assert(p.held() === held, `took ${p.held() - held} characters for a block gone`);
});

test('what it read for the blocks opened longest ago goes first', async () => {
  const p = makePage();
  const budget = p.Chat.held().budget;
  const each = Math.floor(budget * 0.45);
  for (const id of ['a', 'b', 'c', 'd']) {
    p.hear(use(id)).hear(kept(id, budget));
    p.toggle(p.block(id));
    await p.answer(page(0, 'k'.repeat(each), 0, 1));
  }

  // Past the budget but for what d, being read, holds: a goes.
  assert(p.shown(p.block('a')) === '', 'the first opened still holds its text');
  assert(!p.block('a').querySelector('.tool-detail').classList.contains('open'), 'left open');
  assert(['b', 'c', 'd'].every(id => p.shown(p.block(id)).length === each), 'more let go');
  assert(p.block('a').isConnected, 'a message went before what the blocks read did');
  assert(p.held() - each <= budget, `holds ${p.held()}`);
});

test('history older than what went is not drawn, only counted', () => {
  const p = makePage();
  const budget = p.Chat.held().budget;
  for (let i = 0; i < 25; i++) p.hear(said(i, Math.floor(budget / 10)));
  const trimmed = p.Chat.held().trimmed;

  p.hear({ type: 'history_prepend', messages: [
    said(-2, 10), use('old'), { ...kept('old'), is_history: true }, said(-1, 10)] });

  assert(!p.el.textContent.includes('-1:'), 'drawn above the line');
  // Three messages: a result is drawn into its call's block.
  assert(p.Chat.held().trimmed === trimmed + 3, `${p.Chat.held().trimmed - trimmed} more`);
  assert(p.el.firstElementChild.classList.contains('msg-trimmed'), 'the line is not first');
});

test('clearing forgets what was held and what went', () => {
  const p = makePage();
  const budget = p.Chat.held().budget;
  for (let i = 0; i < 25; i++) p.hear(said(i, Math.floor(budget / 10)));

  p.hear({ type: 'clear_screen' });

  assert(p.held() === 0 && p.Chat.held().trimmed === 0);
  p.hear(said(1, 5));
  assert(!p.el.querySelector('.msg-trimmed'), 'the line came back');
  // And the next that go have a line of their own, first.
  for (let i = 0; i < 25; i++) p.hear(said(i, Math.floor(budget / 10)));
  assert(p.el.firstElementChild.classList.contains('msg-trimmed'), 'no line for them');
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
