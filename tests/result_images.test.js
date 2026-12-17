/* The images in a tool's result are fetched when its block is opened, and
 * let go of when it is closed.
 *
 * A screenshot in a result showed nothing: the hub read a result's text
 * only.  Now a tool_result says what its images are (`images`: each `n`,
 * its type, size and dimensions) and the block draws an <img> of each when
 * it opens, from GET /api/image -- a few at a time, sized as the hub said,
 * counted against the list's budget as their decoded pixels -- and drops
 * them when it closes.
 *
 * Drives util.js and chat.js as the page loads them, in jsdom, which fetches
 * no image: what is checked is what the page asks for, and what it does when
 * an image comes or fails.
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
    hear(msg) {
      win.Chat.handleMessage(msg);
      for (let g = 0; frames.length && g < 1000; g++) frames.shift()();
      return page;
    },
    block(id) { return el.querySelector(`.msg-tool[data-tool-use-id="${id}"]`); },
    imgs(id) { return [...page.block(id).querySelectorAll('img.result-image')]; },
    toggle(block) {
      block.querySelector('.tool-header').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
    },
    click(block, sel) {
      block.querySelector(sel).dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
    },
    /** Say *img* came, *width* x *height* as decoded. */
    came(img, width, height) {
      Object.defineProperty(img, 'naturalWidth', { value: width, configurable: true });
      Object.defineProperty(img, 'naturalHeight', { value: height, configurable: true });
      img.dispatchEvent(new win.Event('load'));
    },
    held() { return win.Chat.held().chars; },
  };
  return page;
}

function use(id) {
  return { type: 'tool_use', tool_use_id: id, name: 'mcp__playwright__browser_take_screenshot',
           input: {}, status: 'running', header: { name: 'mcp__playwright__browser_take_screenshot' } };
}

function shots(id, count, more = {}) {
  const images = [];
  for (let n = 0; n < count; n++) {
    images.push({ n, type: 'image/png', bytes: 160000, width: 1280, height: 720 });
  }
  return { type: 'tool_result', tool_use_id: id, name: 'x', is_error: false, status: 'complete',
           content: 'Took the viewport screenshot', size_hint: '1 line', images, ...more };
}

// What the page counts a 1280x720 image for: its decoded pixels, at the
// renderer's costliest bytes a character.
const WEIGHT = Math.ceil(1280 * 720 * 4 / 34);

test('a closed block fetches no image, and its header says it has one', () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));

  assert(!p.block('s1').querySelector('img'), 'an image is drawn closed');
  const hint = p.block('s1').querySelector('.tool-size-hint').textContent;
  assert(hint === '1 line · 1 image', hint);
});

test('opening it fetches the image, sized as the hub says, and counts it', () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  const before = p.held();

  p.toggle(p.block('s1'));

  const [img] = p.imgs('s1');
  assert(img, 'no image');
  assert(img.getAttribute('src') === '/api/image?rid=s1&key=s1&n=0', img.getAttribute('src'));
  assert(img.width === 1280 && img.height === 720, `${img.width}x${img.height}`);
  assert(/1280×720 png, 156 KB/.test(img.title), img.title);
  const detail = p.block('s1').querySelector('.tool-detail').textContent.length;
  assert(p.held() === before + detail + WEIGHT, `counts ${p.held() - before - detail}`);
  assert(!p.asked.length, 'it went through the JSON route');
});

test('closing it lets go of the image, and of what it counted', () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  const before = p.held();
  p.toggle(p.block('s1'));
  const [img] = p.imgs('s1');

  p.toggle(p.block('s1'));

  assert(!img.getAttribute('src') && !img.isConnected, 'it still holds it');
  assert(p.held() === before, `counts ${p.held() - before} closed`);
});

test('an image counts for what it turns out to be once it has come', () => {
  const p = makePage().hear(use('s1')).hear({
    ...shots('s1', 1), images: [{ n: 0, type: 'image/png', bytes: 5000 }] });
  p.toggle(p.block('s1'));
  const opened = p.held();
  const [img] = p.imgs('s1');

  p.came(img, 1920, 1080);

  assert(p.held() === opened + Math.ceil(1920 * 1080 * 4 / 34), `counts ${p.held() - opened} more`);
});

test('one that comes after its block was closed counts for nothing', () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  const before = p.held();
  p.toggle(p.block('s1'));
  const [img] = p.imgs('s1');
  p.toggle(p.block('s1'));

  p.came(img, 4000, 3000);
  img.dispatchEvent(new p.win.Event('error'));

  assert(p.held() === before, `counts ${p.held() - before}`);
});

test('a block of images opened is the one being read, though another opened since', () => {
  const p = makePage();
  const budget = p.win.Chat.held().budget;
  for (let i = 0; i < 3; i++) {
    p.hear({ type: 'assistant_text', delta: false, content: `${i}:` + 'w'.repeat(budget / 10) });
  }
  p.hear(use('x')).hear({ ...shots('x', 1),
                          images: [{ n: 0, type: 'image/png', bytes: 9, width: 4000, height: 3000 }] });
  p.toggle(p.block('x'));
  p.hear({ type: 'tool_use', tool_use_id: 'y', name: 'Read', input: { file_path: 'a' },
           status: 'running', header: { name: 'Read' } });
  p.toggle(p.block('y'));

  for (let i = 3; i < 12; i++) {
    p.hear({ type: 'assistant_text', delta: false, content: `${i}:` + 'w'.repeat(budget / 10) });
  }

  assert(p.block('x') && p.imgs('x').length === 1, 'the block being read let go of its image');
  assert(p.win.Chat.held().trimmed === 3, `${p.win.Chat.held().trimmed} went, not the 3 before it`);
});

test('one that comes for a block trimmed away meanwhile counts for nothing', () => {
  // Review: the trim took off what the block held, and the image, coming
  // after, added its weight back for an element no longer in the list.
  const p = makePage();
  p.win.Chat.setMaxDomMessages(5);
  p.hear(use('s1')).hear({ ...shots('s1', 1), images: [{ n: 0, type: 'image/jpeg', bytes: 9 }] });
  p.toggle(p.block('s1'));
  const img = p.imgs('s1')[0];
  for (let i = 0; i < 10; i++) p.hear({ type: 'assistant_text', delta: false, content: `m${i}` });
  assert(!p.block('s1'), 'the block is still there');
  const held = p.held();

  p.came(img, 1920, 1080);
  img.dispatchEvent(new p.win.Event('error'));

  assert(p.held() === held, `counts ${p.held() - held} for a block gone`);
  assert(!img.getAttribute('src'), 'an image of a block gone goes on coming');
});

test('nor one for a view cleared meanwhile', () => {
  const p = makePage().hear(use('s1')).hear({
    ...shots('s1', 1), images: [{ n: 0, type: 'image/jpeg', bytes: 9 }] });
  p.toggle(p.block('s1'));
  const img = p.imgs('s1')[0];

  p.hear({ type: 'clear_screen' });
  p.came(img, 1920, 1080);

  assert(p.held() === 0, `counts ${p.held()} in an empty view`);
});

test('one the hub no longer keeps says so', () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  const opened = p.held();

  p.imgs('s1')[0].dispatchEvent(new p.win.Event('error'));

  assert(!p.imgs('s1').length, 'the broken image stays');
  assert(/no longer keeps this image/.test(p.block('s1').textContent));
  assert(p.held() < opened - WEIGHT + 100, 'what it no longer shows is still counted');
});

test('a block of many images draws a few, and more at a click', () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 6));
  p.toggle(p.block('s1'));

  assert(p.imgs('s1').length === 4, `${p.imgs('s1').length} drawn`);
  assert(/Images \(6\)/.test(p.block('s1').textContent), 'it does not say how many');
  assert(/show 2 more images/.test(p.block('s1').textContent), p.block('s1').textContent);
  const before = p.held();
  p.click(p.block('s1'), '.image-next');

  assert(p.imgs('s1').map(i => i.getAttribute('src').slice(-1)).join() === '0,1,2,3,4,5');
  assert(!p.block('s1').querySelector('.image-next'), 'still offers more');
  assert(p.held() > before + 2 * WEIGHT - 50, `counts ${p.held() - before} more`);
});

test('a result with images that comes while its block is open shows them at once', () => {
  const p = makePage().hear(use('s1'));
  p.toggle(p.block('s1'));

  p.hear(shots('s1', 1));

  assert(p.imgs('s1').length === 1);
  assert(p.block('s1').querySelector('.tool-result pre').textContent === 'Took the viewport screenshot');
});

test('one in the history is fetched the same way', () => {
  const p = makePage().hear({ type: 'history', more_above: 0, messages: [
    { ...use('h1'), status: 'complete', is_history: true },
    { ...shots('h1', 1), is_history: true }] });

  assert(!p.block('h1').querySelector('img'));
  p.toggle(p.block('h1'));
  assert(p.imgs('h1')[0].getAttribute('src') === '/api/image?rid=s1&key=h1&n=0');
});

test('what is no image the hub described is not asked for', () => {
  const p = makePage().hear(use('s1')).hear({
    ...shots('s1', 1), images: [{ type: 'image/png' }, { n: -1 }, { n: 1.5 }, null] });

  p.toggle(p.block('s1'));

  assert(!p.imgs('s1').length, 'drew an image with no place');
});

test('the images of the blocks opened longest ago go first, past the budget', () => {
  const p = makePage();
  const budget = p.win.Chat.held().budget;
  // Images of 4000x3000: each counts for about a sixth of the budget.
  const big = (id) => ({ ...shots(id, 1),
                         images: [{ n: 0, type: 'image/png', bytes: 9, width: 4000, height: 3000 }] });
  const ids = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i'];
  for (const id of ids) p.hear(use(id)).hear(big(id));
  for (const id of ids) p.toggle(p.block(id));
  p.hear({ type: 'assistant_text', delta: false, content: 'done' });

  assert(!p.imgs('a').length, 'the first opened still holds its image');
  assert(p.imgs('i').length === 1, 'the one being read let go');
  assert(p.held() - Math.ceil(4000 * 3000 * 4 / 34) <= budget, `holds ${p.held()}`);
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
