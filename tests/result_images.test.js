/* The images in a tool's result are drawn when its block is opened, and let
 * go of entirely when it is closed.
 *
 * A tool_result says what its images are (`images`: each `n`, its type,
 * size and dimensions).  The block, when it opens, fetches each from
 * GET /api/image, decodes it at the size it is shown at (createImageBitmap)
 * and hands the bitmap to a <canvas>'s bitmap renderer -- a few at a time,
 * counted against the list's budget as what showing it costs -- and empties
 * the canvases when it closes.  Not an <img>: Chromium keeps an <img>'s
 * decoded pixels after the element is gone.
 *
 * Drives util.js and chat.js as the page loads them, in jsdom, which has no
 * canvas, no decoder and no network: fetch, createImageBitmap and a canvas's
 * context are stood in for, and what is checked is what the page asks of
 * them, and what it does when an image comes or fails.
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

/** Let every promise the page is waiting on run on. */
function settle() { return new Promise(r => setImmediate(r)); }

/** A page whose image list is *room* CSS pixels wide (jsdom lays nothing
 *  out: 0 is a list not laid out) on a screen of *dpr* device pixels a CSS
 *  pixel, in a browser that decodes an image at the size asked for -- or,
 *  *resizes* false, whole regardless. */
function makePage({ room = 0, dpr = 1, resizes = true } = {}) {
  const dom = new JSDOM('<!doctype html><html><body><div id="messages"></div></body></html>',
                        { url: 'http://localhost:8420/?rid=s1', runScripts: 'outside-only' });
  const win = dom.window;
  const frames = [];
  win.setTimeout = (fn) => { frames.push(fn); return frames.length; };
  win.clearTimeout = () => {};
  win.requestAnimationFrame = (fn) => { frames.push(() => fn(0)); return frames.length; };
  win.cancelAnimationFrame = () => {};
  win.HTMLElement.prototype.scrollIntoView = () => {};
  win.devicePixelRatio = dpr;
  // The list is *room* wide, with an image's border (2 px) on top.
  Object.defineProperty(win.HTMLElement.prototype, 'clientWidth', {
    configurable: true,
    get() { return this.classList.contains('image-list') && room ? room + 2 : 0; },
  });
  // The JSON routes, and the images, each answered by the test.
  const asked = [];
  const images = [];
  win.fetch = (url, opts = {}) => new Promise((resolve, reject) => {
    if (String(url).startsWith('/api/image')) {
      const req = { url, signal: opts.signal, resolve, reject };
      if (opts.signal) {
        opts.signal.addEventListener('abort', () => reject(new win.DOMException('aborted', 'AbortError')));
      }
      images.push(req);
    } else {
      asked.push({ url, body: JSON.parse(opts.body), resolve, reject });
    }
  });
  // Decoding, from the bytes or from a bitmap: a bitmap of the size asked
  // for, or of the source's own; each waits for the test (decodeAll) and
  // says whether it was closed, and handed to a canvas.
  const decoding = [];
  const decodes = [];
  const bitmaps = [];
  win.createImageBitmap = (source, opts = {}) => new Promise((resolve, reject) => {
    decoding.push({ source, opts, resolve, reject });
    decodes.push({ source, opts });
  });
  // A canvas's contexts: which were asked for, and what the bitmap renderer
  // shows (`_showing`).
  win.HTMLCanvasElement.prototype.getContext = function (kind) {
    const canvas = this;
    (canvas._asked || (canvas._asked = [])).push(kind);
    if (kind !== 'bitmaprenderer') return null;
    return canvas._ctx || (canvas._ctx = {
      transferFromImageBitmap(bitmap) {
        canvas._showing = bitmap;
        if (bitmap) bitmap.handed = true;
      },
    });
  };
  win.eval(UTIL_JS + '\n;window.Util = Util;\n' + CHAT_JS + '\n;window.Chat = Chat;');
  win.Chat.init();
  const el = win.document.getElementById('messages');
  const page = {
    win, el, asked, images, decoding, decodes, bitmaps,
    hear(msg) {
      win.Chat.handleMessage(msg);
      for (let g = 0; frames.length && g < 1000; g++) frames.shift()();
      return page;
    },
    block(id) { return el.querySelector(`.msg-tool[data-tool-use-id="${id}"]`); },
    canvases(id) { return [...page.block(id).querySelectorAll('canvas.result-image')]; },
    toggle(block) {
      block.querySelector('.tool-header').dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
    },
    click(block, sel) {
      block.querySelector(sel).dispatchEvent(new win.MouseEvent('click', { bubbles: true }));
    },
    /** Answer image fetch *i*: its bytes, an image of *w* x *h*. */
    async serve(i, w, h) {
      page.images[i].resolve({ ok: true, status: 200, blob: () => Promise.resolve({ w, h }) });
      await settle();
    },
    /** Answer image fetch *i* with *status*. */
    async fail(i, status) {
      page.images[i].resolve({ ok: false, status, blob: () => Promise.reject(new Error('no body')) });
      await settle();
    },
    /** Decode all that wait: each at the size asked for, else its own --
     *  and what is asked of them meanwhile. */
    async decodeAll() {
      while (page.decoding.length) {
        for (const d of page.decoding.splice(0)) {
          const own = d.source.width !== undefined ? d.source : { width: d.source.w, height: d.source.h };
          const b = { width: (resizes && d.opts.resizeWidth) || own.width,
                      height: (resizes && d.opts.resizeHeight) || own.height,
                      closed: false, handed: false, close() { b.closed = true; } };
          page.bitmaps.push(b);
          d.resolve(b);
        }
        await settle();
      }
    },
    /** Serve and decode image fetch *i*, an image of *w* x *h*. */
    async show(i, w, h) {
      await page.serve(i, w, h);
      await page.decodeAll();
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

// What the page counts an image drawn w x h for: the canvas's pixels, four
// bytes each, held three times over (chat.js _CANVAS_COPIES), at the
// renderer's costliest bytes a character.
const weight = (w, h) => Math.ceil(w * h * 4 * 3 / 34);
const WEIGHT = weight(1280, 720);

test('a closed block fetches no image, and its header says it has one', () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));

  assert(!p.block('s1').querySelector('canvas') && !p.images.length, 'an image is drawn closed');
  const hint = p.block('s1').querySelector('.tool-size-hint').textContent;
  assert(hint === '1 line · 1 image', hint);
});

test('opening it fetches the image, decodes it and hands it to a canvas, which copies none of it', async () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  const before = p.held();

  p.toggle(p.block('s1'));

  const [canvas] = p.canvases('s1');
  assert(canvas, 'no canvas');
  assert(p.images.length === 1 && p.images[0].url === '/api/image?rid=s1&key=s1&n=0', p.images[0].url);
  assert(!p.asked.length, 'it went through the JSON route');
  // Its place is kept before it comes.
  assert(canvas.width === 1280 && canvas.height === 720, `${canvas.width}x${canvas.height}`);
  assert(canvas.style.width === '1280px', canvas.style.width);
  assert(canvas.closest('.loading'), 'not marked as on its way');
  const detail = p.block('s1').querySelector('.tool-detail').textContent.length;
  assert(p.held() === before + detail + WEIGHT, `counts ${p.held() - before - detail}`);

  await p.show(0, 1280, 720);

  assert(p.decodes.length === 1, `decoded ${p.decodes.length} times`);
  assert(canvas._showing === p.bitmaps[0], 'not shown');
  assert(p.bitmaps[0].width === 1280 && p.bitmaps[0].height === 720,
         `decoded ${p.bitmaps[0].width}x${p.bitmaps[0].height}`);
  // A bitmap renderer, never a 2D context: that would be a copy of its own.
  assert(canvas._asked.join() === 'bitmaprenderer', canvas._asked.join());
  assert(!canvas.closest('.loading'), 'still marked as on its way');
  assert(p.held() === before + detail + WEIGHT, `counts ${p.held() - before - detail} drawn`);
});

test('it is decoded and drawn at the size it is shown at, not its own', async () => {
  const p = makePage({ room: 640 }).hear(use('s1')).hear(shots('s1', 1));
  const before = p.held();

  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');
  await p.serve(0, 1280, 720);

  const asked = p.decoding[0].opts;
  assert(asked.resizeWidth === 640 && asked.resizeHeight === 360 && asked.resizeQuality === 'high',
         JSON.stringify(asked));
  await p.decodeAll();
  assert(p.decodes.length === 1, `decoded ${p.decodes.length} times`);
  assert(canvas.width === 640 && canvas.height === 360, `${canvas.width}x${canvas.height}`);
  assert(canvas.style.width === '640px', canvas.style.width);
  assert(canvas._showing === p.bitmaps[0] && p.bitmaps[0].width === 640, 'not shown as decoded');
  const detail = p.block('s1').querySelector('.tool-detail').textContent.length;
  assert(p.held() === before + detail + weight(640, 360), `counts ${p.held() - before - detail}`);
});

test('on a screen of more pixels it is drawn in them, but never past its own', async () => {
  const p = makePage({ room: 500, dpr: 2 }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');
  assert(canvas.width === 1000 && canvas.height === 563 && canvas.style.width === '500px',
         `${canvas.width}x${canvas.height} shown ${canvas.style.width}`);

  const q = makePage({ room: 1000, dpr: 2 }).hear(use('s1')).hear(shots('s1', 1));
  q.toggle(q.block('s1'));
  await q.serve(0, 1280, 720);
  const [whole] = q.canvases('s1');
  assert(whole.width === 1280 && whole.style.width === '1000px', `${whole.width} shown ${whole.style.width}`);
  assert(q.decoding[0].opts.resizeWidth === 1280, JSON.stringify(q.decoding[0].opts));
});

test('closing it lets go of the canvas, and of what it counted', async () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  const before = p.held();
  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');
  await p.show(0, 1280, 720);

  p.toggle(p.block('s1'));

  assert(canvas._showing === null, 'it still shows the bitmap');
  assert(canvas.width === 0 && canvas.height === 0, `still ${canvas.width}x${canvas.height}`);
  assert(!canvas.isConnected, 'still in the block');
  assert(p.held() === before, `counts ${p.held() - before} closed`);
});

test('closing it while the image is on its way stops it', async () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  const before = p.held();
  p.toggle(p.block('s1'));

  p.toggle(p.block('s1'));
  await settle();

  assert(p.images[0].signal.aborted, 'it goes on coming');
  assert(!p.decoding.length, 'it is decoded for nobody');
  assert(p.held() === before, `counts ${p.held() - before}`);
});

test('one decoded after its block was closed is let go of, not drawn, and counts nothing', async () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  const before = p.held();
  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');
  await p.serve(0, 1280, 720);

  p.toggle(p.block('s1'));
  await p.decodeAll();

  assert(p.bitmaps[0].closed && !p.bitmaps[0].handed, 'the decoded copy is kept');
  assert(canvas._showing === undefined, 'shown in a canvas let go of');
  assert(p.held() === before, `counts ${p.held() - before}`);
});

test('an image whose size the hub did not say is shown at its size once it comes', async () => {
  const p = makePage({ room: 900 }).hear(use('s1')).hear({
    ...shots('s1', 1), images: [{ n: 0, type: 'image/jpeg', bytes: 5000 }] });
  p.toggle(p.block('s1'));
  const opened = p.held();
  const [canvas] = p.canvases('s1');
  assert(canvas.width === 0 && canvas.height === 0, 'given a size before it is known');

  await p.serve(0, 1920, 1080);
  assert(!p.decoding[0].opts.resizeWidth, 'asked for a size not known');
  await p.decodeAll();

  // Decoded whole, then to the size it is shown at, and the whole let go of.
  const [whole, fit] = p.bitmaps;
  assert(p.decodes.length === 2 && p.decodes[1].source === whole, 'not decoded again from the first');
  assert(whole.closed && !whole.handed, 'the whole is kept');
  assert(canvas.width === 900 && canvas.height === 506, `${canvas.width}x${canvas.height}`);
  assert(canvas._showing === fit && fit.width === 900 && fit.height === 506,
         `shows ${canvas._showing && canvas._showing.width}`);
  assert(p.held() === opened + weight(900, 506), `counts ${p.held() - opened} more`);
});

test('a browser that decodes it whole regardless has it fitted from what it decoded', async () => {
  const p = makePage({ room: 640, resizes: false }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');

  await p.show(0, 1280, 720);

  assert(p.decodes.length === 2 && p.decodes[1].source === p.bitmaps[0]
         && p.decodes[1].opts.resizeWidth === 640, JSON.stringify(p.decodes.map(d => d.opts)));
  assert(p.bitmaps[0].closed && !p.bitmaps[0].handed, 'the whole is kept');
  assert(canvas._showing === p.bitmaps[1] && canvas.width === 640, 'not shown');
});

test('a block of images opened is the one being read, though another opened since', () => {
  const p = makePage();
  const budget = p.win.Chat.held().budget;
  for (let i = 0; i < 3; i++) {
    p.hear({ type: 'assistant_text', delta: false, content: `${i}:` + 'w'.repeat(budget / 10) });
  }
  p.hear(use('x')).hear({ ...shots('x', 1),
                          images: [{ n: 0, type: 'image/png', bytes: 9, width: 2000, height: 1500 }] });
  p.toggle(p.block('x'));
  p.hear({ type: 'tool_use', tool_use_id: 'y', name: 'Read', input: { file_path: 'a' },
           status: 'running', header: { name: 'Read' } });
  p.toggle(p.block('y'));

  for (let i = 3; i < 12; i++) {
    p.hear({ type: 'assistant_text', delta: false, content: `${i}:` + 'w'.repeat(budget / 10) });
  }

  assert(p.block('x') && p.canvases('x').length === 1, 'the block being read let go of its image');
  assert(p.block('y').querySelector('.tool-detail.open'), 'the block opened last was closed');
  assert(p.win.Chat.held().trimmed === 3, `${p.win.Chat.held().trimmed} went, not the 3 before it`);
});

test('one that comes for a block trimmed away meanwhile is let go of and counts nothing', async () => {
  // Review: the trim took off what the block held, and the image, coming
  // after, added its weight back for an element no longer in the list.
  const p = makePage();
  p.win.Chat.setMaxDomMessages(5);
  p.hear(use('s1')).hear({ ...shots('s1', 1), images: [{ n: 0, type: 'image/jpeg', bytes: 9 }] });
  p.toggle(p.block('s1'));
  const fetching = p.images[0];
  for (let i = 0; i < 10; i++) p.hear({ type: 'assistant_text', delta: false, content: `m${i}` });
  assert(!p.block('s1'), 'the block is still there');
  const held = p.held();

  await settle();

  assert(fetching.signal.aborted, 'an image of a block gone goes on coming');
  assert(p.held() === held, `counts ${p.held() - held} for a block gone`);
});

test('nor one for a view cleared meanwhile', async () => {
  const p = makePage().hear(use('s1')).hear({
    ...shots('s1', 1), images: [{ n: 0, type: 'image/jpeg', bytes: 9 }] });
  p.toggle(p.block('s1'));
  await p.serve(0, 1920, 1080);

  p.hear({ type: 'clear_screen' });
  await p.decodeAll();

  assert(p.bitmaps[0].closed, 'the decoded copy is kept');
  assert(p.held() === 0, `counts ${p.held()} in an empty view`);
});

test('one the hub no longer keeps says so, and counts nothing', async () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  const opened = p.held();
  const [canvas] = p.canvases('s1');

  await p.fail(0, 404);

  assert(!p.canvases('s1').length && canvas.width === 0, 'the canvas stays');
  assert(/no longer keeps this image/.test(p.block('s1').textContent), p.block('s1').textContent);
  assert(p.held() < opened - WEIGHT + 100, 'what it no longer shows is still counted');
});

test('one that cannot be fetched or decoded says so', async () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 2));
  p.toggle(p.block('s1'));

  await p.fail(0, 500);
  await p.serve(1, 1280, 720);
  p.decoding[0].reject(new Error('cannot decode'));
  await settle();

  assert(!p.canvases('s1').length, 'a canvas stays');
  const said = p.block('s1').querySelectorAll('.kept-gone');
  assert(said.length === 2 && [...said].every(s => s.textContent === 'this image could not be shown'),
         [...said].map(s => s.textContent).join('|'));
});

test('it says what it is, opens at its own size, and can be saved', () => {
  const p = makePage().hear(use('s1')).hear({
    ...shots('s1', 2), images: [{ n: 0, type: 'image/png', bytes: 160000, width: 1280, height: 720 },
                                { n: 1, type: 'image/jpeg', bytes: 9000 }] });
  p.toggle(p.block('s1'));

  const [first, second] = p.block('s1').querySelectorAll('.result-image-box');
  const link = first.querySelector('a.result-image-link');
  assert(link.getAttribute('href') === '/api/image?rid=s1&key=s1&n=0' && link.target === '_blank'
         && link.rel === 'noopener', link.outerHTML);
  assert(link.contains(first.querySelector('canvas')), 'the image is not what opens it');
  const save = first.querySelector('a.result-image-save');
  assert(save.getAttribute('href') === '/api/image?rid=s1&key=s1&n=0', save.getAttribute('href'));
  assert(save.download === 's1-1.png', save.download);
  assert(first.querySelector('.result-image-about').textContent === '1280×720 png, 156 KB · save',
         first.querySelector('.result-image-about').textContent);
  assert(second.querySelector('a.result-image-save').download === 's1-2.jpg');
  assert(second.querySelector('.result-image-about').textContent === 'jpeg, 9 KB · save',
         second.querySelector('.result-image-about').textContent);
});

test('a block of many images draws a few, and more at a click', () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 6));
  p.toggle(p.block('s1'));

  assert(p.canvases('s1').length === 4 && p.images.length === 4, `${p.canvases('s1').length} drawn`);
  assert(/Images \(6\)/.test(p.block('s1').textContent), 'it does not say how many');
  assert(/show 2 more images/.test(p.block('s1').textContent), p.block('s1').textContent);
  const before = p.held();
  p.click(p.block('s1'), '.image-next');

  assert(p.images.map(r => r.url.slice(-1)).join() === '0,1,2,3,4,5');
  assert(!p.block('s1').querySelector('.image-next'), 'still offers more');
  assert(p.held() > before + 2 * WEIGHT - 50, `counts ${p.held() - before} more`);
});

test('a result with images that comes while its block is open shows them at once', () => {
  const p = makePage().hear(use('s1'));
  p.toggle(p.block('s1'));

  p.hear(shots('s1', 1));

  assert(p.canvases('s1').length === 1 && p.images.length === 1);
  assert(p.block('s1').querySelector('.tool-result pre').textContent === 'Took the viewport screenshot');
});

test('a result that comes again for an open block lets go of the images it drew', async () => {
  // Review, 2026-12-17: drawing the result again threw its part away with
  // the canvases in it still fetching and decoding.
  const p = makePage().hear(use('s1')).hear(shots('s1', 2));
  p.toggle(p.block('s1'));
  const [first] = p.canvases('s1');
  await p.show(0, 1280, 720);

  p.hear(shots('s1', 1));

  assert(first._showing === null && first.width === 0, 'the drawn image is kept');
  assert(p.images[1].signal.aborted, 'the image on its way goes on coming');
  assert(p.images.length === 3 && p.canvases('s1').length === 1, `${p.images.length} fetched`);
});

test('one in the history is fetched the same way', () => {
  const p = makePage().hear({ type: 'history', more_above: 0, messages: [
    { ...use('h1'), status: 'complete', is_history: true },
    { ...shots('h1', 1), is_history: true }] });

  assert(!p.block('h1').querySelector('canvas') && !p.images.length);
  p.toggle(p.block('h1'));
  assert(p.images[0].url === '/api/image?rid=s1&key=h1&n=0', p.images[0].url);
});

test('what is no image the hub described is not asked for', () => {
  const p = makePage().hear(use('s1')).hear({
    ...shots('s1', 1), images: [{ type: 'image/png' }, { n: -1 }, { n: 1.5 }, null] });

  p.toggle(p.block('s1'));

  assert(!p.canvases('s1').length && !p.images.length, 'drew an image with no place');
});

test('the images of the blocks opened longest ago go first, past the budget', () => {
  const p = makePage();
  const budget = p.win.Chat.held().budget;
  // Images of 2000x1500: each counts for about a sixth of the budget.
  const big = (id) => ({ ...shots(id, 1),
                         images: [{ n: 0, type: 'image/png', bytes: 9, width: 2000, height: 1500 }] });
  const ids = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i'];
  for (const id of ids) p.hear(use(id)).hear(big(id));
  const first = () => p.images[0];
  for (const id of ids) p.toggle(p.block(id));
  p.hear({ type: 'assistant_text', delta: false, content: 'done' });

  assert(!p.canvases('a').length && first().signal.aborted, 'the first opened still holds its image');
  assert(p.canvases('i').length === 1, 'the one being read let go');
  assert(p.held() - weight(2000, 1500) <= budget, `holds ${p.held()}`);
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
