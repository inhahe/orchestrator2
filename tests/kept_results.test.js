/* A tool's result, or a finished task's output, the hub keeps instead of
 * sending is read when its block is opened.
 *
 * Three tabs on one session ran out of memory on 2026-12-16 (known-issues.md,
 * "Tabs on one session ran out of memory"): a tab kept every result it was
 * sent, whole, in its collapsed block.  Now a long result comes as `kept`,
 * its length; its
 * block reads it a page at a time when it is opened (Util.TextReader, against
 * POST /api/text/page, faked here), and lets go of it when it is closed.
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

test('what an open block has read is not read again when another result comes', async () => {
  const p = makePage().hear(use('t1'));
  p.toggle(p.block('t1'));
  p.hear(kept('t1'));
  await p.answer(page(0, 'once', 0, 5));

  p.hear(kept('t1'));

  assert(p.asked.length === 2, `asked ${p.asked.length} times`);
  await p.answer(page(0, 'again', 0, 6));
  assert(p.shown(p.block('t1')) === 'once|again', p.shown(p.block('t1')));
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
  assert(block.querySelector('.kept-text .detail-label').textContent === 'Result (error)');
  p.toggle(block);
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

test('a short result is shown at once', () => {
  const p = makePage().hear(use('t1'));

  p.hear(whole('t1', 'short and whole'));

  assert(p.block('t1').querySelector('.tool-detail pre:last-of-type').textContent
         === 'short and whole');
  assert(!p.asked.length);
});

test('an older hub\'s long result keeps its start and says what went', () => {
  const p = makePage().hear(use('t1'));

  p.hear(whole('t1', 'z'.repeat(5 * 1024 * 1024)));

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
