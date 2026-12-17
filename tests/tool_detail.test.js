/* A tool block's detail is drawn when it is opened, and let go of when it is
 * closed; a tool call's long input fields are kept on the hub and read then.
 *
 * A tab drew every tool block's detail as the block came, closed or not: an
 * Edit's side-by-side diff -- three elements a line, on each side, worked out
 * by an LCS over its lines -- a Write's whole content, a long command.  Of a
 * history of a session that edits a lot, that was most of the page's DOM.
 * Now a block keeps what it was sent and draws its detail from it when it is
 * opened; and an input field longer than the hub sends
 * (tool_manager.sent_input) comes as `input_kept`, read whole -- page after
 * page, against POST /api/text/page, faked here -- when the block opens.
 *
 * Drives util.js, diff.js and chat.js as the page loads them, in jsdom.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const STATIC = path.join(__dirname, '..', 'static');
const CHAT_JS = require('./chat_source');
const UTIL_JS = fs.readFileSync(path.join(STATIC, 'util.js'), 'utf8');
const DIFF_JS = fs.readFileSync(path.join(STATIC, 'diff.js'), 'utf8');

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
  win.eval(UTIL_JS + '\n;window.Util = Util;\n' + DIFF_JS + '\n;window.Diff = Diff;\n'
           + CHAT_JS + '\n;window.Chat = Chat;');
  win.Chat.init();
  const el = win.document.getElementById('messages');
  const page = {
    win, el, asked,
    hear(msg) {
      win.Chat.handleMessage(msg);
      page.frames();
      return page;
    },
    frames() {
      for (let g = 0; frames.length && g < 1000; g++) frames.shift()();
    },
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
    detail(id) { return page.block(id).querySelector('.tool-detail'); },
    toggle(block) {
      block.querySelector('.tool-header').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
      page.frames();
    },
    click(block, sel) {
      block.querySelector(sel).dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
      page.frames();
    },
    held() { return win.Chat.held().chars; },
  };
  return page;
}

function settle() { return new Promise(r => setImmediate(r)); }

function page(n, text, rest, cursor) {
  return { ok: true, items: [{ n, text, rest }], more: rest > 0, rest, cursor };
}

const EDIT = { file_path: 'a.py', old_string: 'one\ntwo\nthree', new_string: 'one\n2\nthree' };

function edit(id, input = EDIT, more = {}) {
  return { type: 'tool_use', tool_use_id: id, name: 'Edit', input, status: 'running',
           header: { name: 'Edit', file_path: input.file_path }, ...more };
}

/** An Edit whose new text the hub keeps (tool_manager.sent_input): sent as the
 *  words for an older page, and named in input_kept. */
function keptEdit(id, chars = 1500) {
  return edit(id, { file_path: 'a.py', old_string: 'one\ntwo\nthree',
                    new_string: `[${chars} characters, kept by the hub: reload]` },
              { input_kept: { new_string: chars } });
}

function result(id, content) {
  return { type: 'tool_result', tool_use_id: id, name: 'Edit', is_error: false,
           status: 'complete', content, size_hint: '1 line' };
}

/** The lines the diff shows on its *side* ('left', 'right'): not the gaps
 *  across from what the other side has alone. */
function side(block, which) {
  return [...block.querySelectorAll(`.diff-pane-${which} .diff-row:not(.diff-line-gap) .diff-text`)]
    .map(t => t.textContent);
}

// --- drawn when opened --------------------------------------------------------

test('a closed tool block draws nothing of its detail, but its header', () => {
  const p = makePage().hear(edit('e1'));

  assert(p.detail('e1').childNodes.length === 0, 'its detail was drawn closed');
  assert(p.block('e1').querySelector('.tool-summary').textContent === 'a.py');
});

test('opening it draws its diff, and closing it lets go of it', () => {
  const p = makePage().hear(edit('e1'));
  const before = p.held();

  p.toggle(p.block('e1'));
  assert(side(p.block('e1'), 'left').join('|') === 'one|two|three', side(p.block('e1'), 'left').join('|'));
  assert(side(p.block('e1'), 'right').join('|') === 'one|2|three');
  assert(p.held() === before + p.detail('e1').textContent.length,
         `counts ${p.held() - before}, drew ${p.detail('e1').textContent.length}`);

  p.toggle(p.block('e1'));
  assert(p.detail('e1').childNodes.length === 0, 'it keeps its detail closed');
  assert(p.held() === before, `counts ${p.held() - before} closed`);

  p.toggle(p.block('e1'));
  assert(side(p.block('e1'), 'right').join('|') === 'one|2|three', 'not drawn again');
});

test('a result that comes while it is closed is drawn when it opens', () => {
  const p = makePage().hear(edit('e1')).hear(result('e1', 'The file was updated.'));

  assert(p.detail('e1').childNodes.length === 0, 'drawn closed');
  p.toggle(p.block('e1'));

  const pres = p.detail('e1').querySelectorAll('.tool-result pre');
  assert(pres.length === 1 && pres[0].textContent === 'The file was updated.');
  assert(p.block('e1').querySelector('.diff-viewer'), 'its input is not drawn');
});

test('a result that comes while it is open is drawn at once, and once', () => {
  const p = makePage().hear(edit('e1'));
  p.toggle(p.block('e1'));

  p.hear(result('e1', 'first')).hear(result('e1', 'second'));

  const pres = [...p.detail('e1').querySelectorAll('.tool-result pre')].map(x => x.textContent);
  assert(pres.join('|') === 'second', pres.join('|'));
  const b = p.block('e1');
  assert(p.held() === b.textContent.length + b._keeps,
         `counts ${p.held()}, holds ${b.textContent.length + b._keeps}`);
});

test('a block is counted for what it keeps to draw from, and for its detail while open', () => {
  const p = makePage();
  const before = p.held();
  p.hear(edit('e1')).hear(result('e1', 'done'));
  const b = p.block('e1');

  assert(b._keeps === JSON.stringify(EDIT).length + 'done'.length, `keeps ${b._keeps}`);
  assert(p.held() - before === b.textContent.length + b._keeps,
         `counts ${p.held() - before}, holds ${b.textContent.length + b._keeps}`);
  p.toggle(b);
  assert(p.held() - before === b.textContent.length + b._keeps, 'its detail is not counted');
});

test('an older hub\'s input, sent whole, is drawn from what it sent', () => {
  const content = 'line\n'.repeat(5000);
  const p = makePage().hear({ type: 'tool_use', tool_use_id: 'w1', name: 'Write',
                              input: { file_path: 'b.txt', content }, status: 'running',
                              header: { name: 'Write', file_path: 'b.txt', line_count: 5000 } });

  assert(p.block('w1').querySelector('.tool-summary').textContent === 'b.txt (5000 lines)',
         p.block('w1').querySelector('.tool-summary').textContent);
  p.toggle(p.block('w1'));
  assert(p.detail('w1').querySelector('pre').textContent === content);
  assert(!p.asked.length, 'asked the hub for what it sent');
});

test('a question is drawn open at once, and drawn again when opened again', () => {
  const questions = { questions: [{ question: 'Which one?', options: [{ label: 'A' }] }] };
  const p = makePage().hear({ type: 'tool_use', tool_use_id: 'q1', name: 'AskUserQuestion',
                              input: questions, status: 'running' });
  p.hear({ type: 'tool_result', tool_use_id: 'q1', is_error: true, awaiting_reply: true,
           content: "AskUserQuestion isn't supported" });

  assert(p.block('q1').textContent.includes('Which one?'), 'not drawn open');
  assert(p.block('q1').querySelector('.ask-reply-hint'), 'not waiting');
  p.toggle(p.block('q1'));
  assert(!p.block('q1').textContent.includes('Which one?'), 'kept drawn closed');
  p.toggle(p.block('q1'));
  assert(p.block('q1').textContent.includes('Which one?'), 'not drawn again');
  assert(p.block('q1').querySelector('.ask-reply-hint'), 'no longer waits');
  assert(!p.block('q1').textContent.includes("isn't supported"), 'the denial is drawn');

  p.hear({ type: 'user_message', content: 'A', local: true });
  assert(!p.block('q1').querySelector('.ask-reply-hint'), 'still waits once answered');
  p.toggle(p.block('q1'));
  p.toggle(p.block('q1'));
  assert(!p.block('q1').querySelector('.ask-reply-hint'), 'waits again when drawn again');
});

test('a task\'s detail is drawn when it opens', () => {
  const p = makePage().hear({ type: 'bg_complete', task_id: 'b1', name: 'build',
                              status: 'completed', command: 'make all', output: 'built',
                              headline: 'built' });
  const row = p.el.querySelector('[data-bg-task-id="b1"]');

  assert(row.querySelector('.tool-detail').childNodes.length === 0, 'drawn closed');
  assert(row._keeps === 'make all'.length + 'built'.length, `keeps ${row._keeps}`);
  p.toggle(row);
  assert([...row.querySelectorAll('pre')].map(x => x.textContent).join('|') === 'make all|built');
  p.toggle(row);
  assert(row.querySelector('.tool-detail').childNodes.length === 0, 'kept closed');
});

// --- fields the hub keeps ------------------------------------------------------

test('fields the hub keeps are read whole when the block opens, page after page', async () => {
  const p = makePage().hear(keptEdit('e1'));

  assert(!p.asked.length, 'read before it was opened');
  assert(!p.block('e1').textContent.includes('kept by the hub'),
         'the words for an older page were drawn');
  p.toggle(p.block('e1'));
  const first = p.asked[0];
  assert(first.url === '/api/text/page', first.url);
  assert(first.body.kind === 'input' && first.body.key === 'e1' && first.body.after === -1,
         JSON.stringify(first.body));
  assert(/loading/.test(p.detail('e1').textContent), 'says nothing while it loads');

  const json = JSON.stringify({ new_string: 'one\nTWO\nthree' });
  await p.answer(page(0, json.slice(0, 12), json.length - 12, 40));
  const second = p.asked[1];
  assert(second && second.body.after === 0 && second.body.cursor === 40,
         'the next page is not asked for at once');
  assert(!p.block('e1').querySelector('.diff-viewer'), 'drawn from half of it');
  await p.answer(page(1, json.slice(12), 0, 80));

  assert(side(p.block('e1'), 'left').join('|') === 'one|two|three');
  assert(side(p.block('e1'), 'right').join('|') === 'one|TWO|three',
         side(p.block('e1'), 'right').join('|'));
  assert(!p.detail('e1').querySelector('.kept-text'), 'the place it was read into stays');
  assert(p.asked.length === 2, `asked ${p.asked.length} times`);
});

test('what was read is counted while open, and goes when it closes', async () => {
  const p = makePage().hear(keptEdit('e1'));
  const before = p.held();
  p.toggle(p.block('e1'));
  await p.answer(page(0, JSON.stringify({ new_string: 'x'.repeat(3000) }), 0, 9));

  assert(p.held() === before + p.detail('e1').textContent.length);
  assert(p.detail('e1').textContent.includes('x'.repeat(3000)));
  p.toggle(p.block('e1'));
  assert(p.held() === before, `counts ${p.held() - before} closed`);
});

test('a result that comes while the input is read does not read it again', async () => {
  const p = makePage().hear(keptEdit('e1'));
  p.toggle(p.block('e1'));

  p.hear(result('e1', 'updated'));
  await p.answer(page(0, JSON.stringify({ new_string: 'B' }), 0, 9));

  assert(p.asked.length === 1, `asked ${p.asked.length} times`);
  assert(side(p.block('e1'), 'right').join('|') === 'B');
  assert(p.detail('e1').querySelector('.tool-result pre').textContent === 'updated');
});

test('nor does one that comes once it has been read', async () => {
  const p = makePage().hear(keptEdit('e1'));
  p.toggle(p.block('e1'));
  await p.answer(page(0, JSON.stringify({ new_string: 'B' }), 0, 9));

  p.hear(result('e1', 'updated'));

  assert(p.asked.length === 1, `asked ${p.asked.length} times`);
  assert(p.detail('e1').querySelector('.tool-result pre').textContent === 'updated');
});

test('opened again, it is read again; an answer for the block closed is dropped', async () => {
  const p = makePage().hear(keptEdit('e1'));
  p.toggle(p.block('e1'));
  p.toggle(p.block('e1'));
  const before = p.held();

  await p.answer(page(0, JSON.stringify({ new_string: 'late' }), 0, 9));
  assert(p.detail('e1').childNodes.length === 0 && p.held() === before, 'a closed block took it');

  p.toggle(p.block('e1'));
  assert(p.asked.length === 2 && p.asked[1].body.after === -1, 'not read again from its start');
});

test('closed while it is read, nothing more of it is asked for', async () => {
  const p = makePage().hear(keptEdit('e1'));
  p.toggle(p.block('e1'));
  p.toggle(p.block('e1'));

  await p.answer(page(0, '{"new_str', 20, 9));

  assert(p.asked.length === 1, `asked ${p.asked.length} times for a closed block`);
});

test('one the hub no longer keeps says so', async () => {
  const p = makePage().hear(keptEdit('e1'));
  p.toggle(p.block('e1'));

  await p.answer({ ok: false, error: 'not kept' });

  assert(/no longer keeps/.test(p.detail('e1').textContent), p.detail('e1').textContent);
  assert(!p.block('e1').querySelector('.kept-next'), 'offers to try again');
  // Review: what the tab has of the input is still drawn.
  assert(p.detail('e1').textContent.includes('a.py'), 'the file it edits is not drawn');
  assert(side(p.block('e1'), 'right').join('|') === '(1,500 characters)',
         side(p.block('e1'), 'right').join('|'));
  assert(!p.block('e1')._kept.length, 'the place it was read into stays');
});

test('one that could not be had is asked for again from where it stopped', async () => {
  const p = makePage().hear(keptEdit('e1'));
  p.toggle(p.block('e1'));
  const json = JSON.stringify({ new_string: 'one\nTWO' });
  await p.answer(page(0, json.slice(0, 5), json.length - 5, 7));

  await p.fail();
  assert(/could not load it/.test(p.detail('e1').textContent), p.detail('e1').textContent);
  p.click(p.block('e1'), '.kept-next');
  assert(p.asked.length === 3 && p.asked[2].body.after === 0, JSON.stringify(p.asked[2].body));
  await p.answer(page(1, json.slice(5), 0, 20));

  assert(side(p.block('e1'), 'right').join('|') === 'one|TWO');
});

test('a command the hub keeps is told of by the header', () => {
  const p = makePage().hear({
    type: 'tool_use', tool_use_id: 'b1', name: 'Bash', status: 'running',
    input: { command: '[1,500 characters, kept by the hub: reload]', description: 'build' },
    input_kept: { command: 1500 },
    header: { name: 'Bash', command_preview: 'cat <<EOF', command_chars: 1500, command_lines: 40 },
  });

  const summary = p.block('b1').querySelector('.tool-summary').textContent;
  assert(summary === '(1500 chars, 40 lines)', summary);

  p.hear({
    type: 'tool_use', tool_use_id: 'b2', name: 'Bash', status: 'running',
    input: { command: '[1,200 characters, kept by the hub: reload]' },
    input_kept: { command: 1200 },
    header: { name: 'Bash', command_preview: 'python -c "…', command_chars: 1200, command_lines: 1 },
  });
  const one = p.block('b2').querySelector('.tool-summary').textContent;
  assert(one === 'python -c "…', one);
});

test('a kept field a header shows stands there for itself, not as the hub\'s words', () => {
  const p = makePage().hear({
    type: 'tool_use', tool_use_id: 'g1', name: 'Grep', status: 'running',
    input: { pattern: '[1,500 characters, kept by the hub: reload]', path: 'src' },
    input_kept: { pattern: 1500 }, header: { name: 'Grep' },
  }).hear({
    type: 'tool_use', tool_use_id: 't1', name: 'TodoWrite', status: 'running',
    input: { todos: '[2,000 characters, kept by the hub: reload]' },
    input_kept: { todos: 2000 }, header: { name: 'TodoWrite', todo_count: 12 },
  });

  const grep = p.block('g1').querySelector('.tool-summary').textContent;
  assert(grep === '"(1,500 characters)" in src', grep);
  const todos = p.block('t1').querySelector('.tool-summary').textContent;
  assert(todos === '12 items', todos);
});

test('a kept field of another tool stands for itself until it is read', async () => {
  const p = makePage().hear({
    type: 'tool_use', tool_use_id: 'a1', name: 'Agent', status: 'running',
    input: { description: 'probe', prompt: '[5,000 characters, kept by the hub: reload]' },
    input_kept: { prompt: 5000 }, header: { name: 'Agent' },
  });
  p.toggle(p.block('a1'));
  await p.answer(page(0, JSON.stringify({ prompt: 'Look into it.' }), 0, 9));

  const shown = JSON.parse(p.detail('a1').querySelector('pre').textContent);
  assert(shown.prompt === 'Look into it.' && shown.description === 'probe', JSON.stringify(shown));
});

test('history is drawn the same way', async () => {
  const p = makePage().hear({ type: 'history', more_above: 0, messages: [
    { ...keptEdit('h1'), status: 'complete', is_history: true },
    { ...result('h1', 'ok'), is_history: true }] });
  p.frames();

  assert(p.detail('h1').childNodes.length === 0, 'drawn closed');
  p.toggle(p.block('h1'));
  assert(p.asked.length === 1 && p.asked[0].body.key === 'h1' && p.asked[0].body.kind === 'input');
  await p.answer(page(0, JSON.stringify({ new_string: 'from the transcript' }), 0, null));
  assert(side(p.block('h1'), 'right').join('|') === 'from the transcript');
});

// --- the budget ------------------------------------------------------------------

test('what the blocks opened longest ago drew goes first, past the budget', () => {
  const p = makePage();
  const budget = p.win.Chat.held().budget;
  // Inputs an older hub sent whole: each block keeps a fifth of the budget,
  // less a little, and draws as much again when it opens.
  const content = 'c'.repeat(Math.floor(budget * 0.19));
  for (const id of ['a', 'b', 'c', 'd']) {
    p.hear({ type: 'tool_use', tool_use_id: id, name: 'Write', status: 'running',
             input: { file_path: `${id}.txt`, content }, header: { name: 'Write' } });
  }
  for (const id of ['a', 'b', 'c', 'd']) p.toggle(p.block(id));

  // None reads from the hub, so none is spared as the one being read (but
  // the one opened last): each opening let the one before it go.
  assert(['a', 'b', 'c'].every(id => !p.detail(id).classList.contains('open')
                                     && !p.detail(id).childNodes.length),
         'one opened before still holds its detail');
  assert(p.detail('d').textContent.includes(content), 'the one opened last let go');
  assert(p.block('a').isConnected, 'a message went before what the blocks drew did');
});

test('a block left open that reads nothing from the hub does not stop the trim', () => {
  const p = makePage();
  const budget = p.win.Chat.held().budget;
  p.hear(edit('top')).hear(result('top', 'ok'));
  p.toggle(p.block('top'));

  for (let i = 0; i < 25; i++) {
    p.hear({ type: 'assistant_text', delta: false, content: `${i}:` + 'w'.repeat(budget / 10) });
  }

  assert(!p.block('top'), 'the trim stopped at it');
  assert(p.held() <= budget, `holds ${p.held()} of ${budget}`);
});

test('a Write\'s lines are counted alike in its header and its detail', () => {
  const p = makePage().hear({ type: 'tool_use', tool_use_id: 'w1', name: 'Write',
                              input: { file_path: 'b.txt', content: 'a\nb\n' },
                              status: 'running', header: { name: 'Write' } });
  const header = p.block('w1').querySelector('.tool-summary').textContent;
  p.toggle(p.block('w1'));

  assert(header === 'b.txt (2 lines)', header);
  assert(p.detail('w1').textContent.includes('Content (2 lines)'), p.detail('w1').textContent);

  // One whose content the hub keeps is counted by the hub.
  p.hear({ type: 'tool_use', tool_use_id: 'w2', name: 'Write', status: 'running',
           input: { file_path: 'c.txt', content: '[9,000 characters, kept by the hub: reload]' },
           input_kept: { content: 9000 }, header: { name: 'Write', line_count: 120 } });
  const kept = p.block('w2').querySelector('.tool-summary').textContent;
  assert(kept === 'c.txt (120 lines)', kept);
});

// --- the side panel's row reads it from here ------------------------------------

test('the side panel is given a call\'s input as its block has it', async () => {
  const p = makePage().hear(edit('e1'));

  const got = await p.win.Chat.toolInput('e1');

  assert(JSON.stringify(got) === JSON.stringify(EDIT), JSON.stringify(got));
  assert(!p.asked.length, 'an input sent whole was read from the hub');
  assert(await p.win.Chat.toolInput('nobody') === null, 'a call this tab has no block of');
});

test('its fields the hub keeps are read whole, page after page, and laid over it', async () => {
  const p = makePage().hear(keptEdit('e1', 6));

  const reading = p.win.Chat.toolInput('e1');
  const doc = JSON.stringify({ new_string: 'B\nC\nD.' });
  const first = await p.answer(page(0, doc.slice(0, 10), doc.length - 10, 4));
  assert(first.body.kind === 'input' && first.body.key === 'e1' && first.body.after === -1,
         JSON.stringify(first.body));
  const second = await p.answer(page(1, doc.slice(10), 0, 9));
  assert(second.body.after === 0 && second.body.cursor === 4, JSON.stringify(second.body));
  const got = await reading;

  assert(got.new_string === 'B\nC\nD.' && got.old_string === EDIT.old_string, JSON.stringify(got));
  assert(p.detail('e1').childNodes.length === 0, 'its block was drawn');
});

/** How the Promise *p* has settled so far: null, or ['ok', value] or
 *  ['failed', error] -- read without waiting on it. */
function outcome(p) {
  const seen = { now: null };
  p.then(v => { seen.now = ['ok', v]; }, e => { seen.now = ['failed', e]; });
  return seen;
}

test('a whole text the hub no longer keeps is read as none', async () => {
  const p = makePage();
  const got = outcome(p.win.Util.readWhole('input', 'x1'));

  await p.answer({ ok: false, error: 'not kept' });

  assert(got.now && got.now[0] === 'ok' && got.now[1] === null, JSON.stringify(got.now));
});

test('a whole text of which a page could not be had is not read', async () => {
  const p = makePage();
  const got = outcome(p.win.Util.readWhole('input', 'x1'));
  await p.answer(page(0, 'first ', 9, 4));

  await p.fail();

  assert(got.now && got.now[0] === 'failed', JSON.stringify(got.now));
});

test('a page that says more comes but brings nothing is not asked for again', async () => {
  const p = makePage();
  const got = outcome(p.win.Util.readWhole('input', 'x1'));

  await p.answer({ ok: true, items: [], more: true, rest: 9, cursor: 0 });

  assert(p.asked.length === 1, `asked ${p.asked.length} times`);
  assert(got.now && got.now[0] === 'failed', JSON.stringify(got.now));
});

test('fields the hub no longer keeps stand for themselves', async () => {
  const p = makePage().hear(keptEdit('e1'));

  const reading = p.win.Chat.toolInput('e1');
  await p.answer({ ok: false, error: 'not kept' });
  const got = await reading;

  assert(got.new_string === '(1,500 characters)', got.new_string);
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
