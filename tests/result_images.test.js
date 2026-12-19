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
 *  out: 0 is a list not laid out; setRoom changes it) on a screen of *dpr*
 *  device pixels a CSS pixel, in a browser that decodes an image at the
 *  width asked for, its height following its shape, as Chromium does -- or,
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
  let width = room;
  Object.defineProperty(win.HTMLElement.prototype, 'clientWidth', {
    configurable: true,
    get() { return this.classList.contains('image-list') && width ? width + 2 : 0; },
  });
  // Each list's watch on its width: told of a change by setRoom.
  const observers = [];
  win.ResizeObserver = class {
    constructor(cb) { this.cb = cb; this.off = false; observers.push(this); }
    observe(target) { this.target = target; }
    disconnect() { this.off = true; }
  };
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
    win, el, asked, images, decoding, decodes, bitmaps, observers,
    /** The list is *w* wide now: each watch on one is told, and its wait
     *  run -- or, *wait* false, left to run (frames). */
    setRoom(w, wait = true) {
      width = w;
      for (const o of observers) if (!o.off && o.target) o.cb([]);
      if (wait) page.frames();
    },
    frames() {
      for (let g = 0; frames.length && g < 1000; g++) frames.shift()();
    },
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
    /** Answer image fetch *i*: its bytes, an image of *w* x *h* -- which
     *  decoding *turns* (its EXIF), if said. */
    async serve(i, w, h, turned = false) {
      page.images[i].resolve({ ok: true, status: 200,
                               blob: () => Promise.resolve({ w, h, turned }) });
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
          const src = d.source;
          const own = src.turned ? { width: src.h, height: src.w } : { width: src.w, height: src.h };
          const rw = resizes && d.opts.resizeWidth;
          const b = { width: rw || own.width,
                      height: rw ? Math.ceil(own.height * rw / own.width) : own.height,
                      closed: false, handed: false, close() { b.closed = true; } };
          page.bitmaps.push(b);
          d.resolve(b);
        }
        await settle();
      }
    },
    /** Decode the first that waits, as decodeAll does. */
    async decodeOne() {
      const d = page.decoding.shift();
      const src = d.source;
      const rw = d.opts.resizeWidth;
      const b = { width: rw || src.w, height: rw ? Math.ceil(src.h * rw / src.w) : src.h,
                  closed: false, handed: false, close() { b.closed = true; } };
      page.bitmaps.push(b);
      d.resolve(b);
      await settle();
    },
    /** Serve and decode image fetch *i*, an image of *w* x *h* (*turned* by
     *  decoding, if said). */
    async show(i, w, h, turned = false) {
      await page.serve(i, w, h, turned);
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

  // By its width alone: its height is the image's to say (EXIF can turn it).
  const asked = p.decoding[0].opts;
  assert(asked.resizeWidth === 640 && asked.resizeHeight === undefined
         && asked.resizeQuality === 'high', JSON.stringify(asked));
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

  // Decoded whole, then again from its bytes at the width it is shown at,
  // and the whole let go of.
  const [whole, fit] = p.bitmaps;
  assert(p.decodes.length === 2 && p.decodes[1].source === p.decodes[0].source
         && p.decodes[1].opts.resizeWidth === 900, 'not decoded again from its bytes');
  assert(whole.closed && !whole.handed, 'the whole is kept');
  assert(canvas.width === 900 && canvas.height === 507, `${canvas.width}x${canvas.height}`);
  assert(canvas.style.width === '900px', canvas.style.width);
  assert(canvas._showing === fit && fit.width === 900, `shows ${canvas._showing && canvas._showing.width}`);
  // And its line says the size decoding found.
  assert(p.held() === opened + weight(900, 507) + '1920×1080 '.length,
         `counts ${p.held() - opened} more`);

  // Drawn for the width it is shown at: a list of about that width draws
  // it no more.
  p.setRoom(905);
  assert(p.images.length === 1, `fetched ${p.images.length} times`);
});

test('a browser that decodes it whole regardless has it fitted from what it decoded', async () => {
  const p = makePage({ room: 640, resizes: false }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');

  await p.show(0, 1280, 720);

  // Asked again from its bytes; given whole again, it is shown as decoded,
  // scaled to the width it is shown at.
  assert(p.decodes.length === 2 && p.decodes[1].opts.resizeWidth === 640,
         JSON.stringify(p.decodes.map(d => d.opts)));
  assert(p.bitmaps[0].closed && !p.bitmaps[0].handed, 'the first is kept');
  assert(canvas._showing === p.bitmaps[1] && canvas.width === 1280 && canvas.style.width === '640px',
         `${canvas.width} shown ${canvas.style.width}`);
});

test('a photo its EXIF turns is shown the right way round, not squashed into the hub\'s shape', async () => {
  // The hub reads a JPEG's size from its frame, before the EXIF turn that
  // decoding applies: decoded to the hub's width and height, a portrait
  // photo would be squashed into a landscape.
  const p = makePage({ room: 800 }).hear(use('s1')).hear({ ...shots('s1', 1),
    images: [{ n: 0, type: 'image/jpeg', bytes: 9, width: 1600, height: 1200 }] });
  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');

  await p.show(0, 1600, 1200, true);

  assert(p.decodes.length === 1, `decoded ${p.decodes.length} times`);
  assert(canvas.width === 800 && canvas.height === 1067, `${canvas.width}x${canvas.height}`);
  assert(canvas._showing === p.bitmaps[0], 'not shown');
});

test('one turned narrower than the room is decoded again at its own width', async () => {
  const p = makePage({ room: 1000 }).hear(use('s1')).hear({ ...shots('s1', 1),
    images: [{ n: 0, type: 'image/jpeg', bytes: 9, width: 800, height: 600 }] });
  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');

  await p.show(0, 800, 600, true);

  // Decoded at 800 wide, it came out 800x1067 -- past its own 600x800.
  assert(p.decodes.length === 2 && p.decodes[1].opts.resizeWidth === 600,
         JSON.stringify(p.decodes.map(d => d.opts)));
  assert(p.bitmaps[0].closed && canvas._showing === p.bitmaps[1], 'the first is shown');
  assert(canvas.width === 600 && canvas.height === 800 && canvas.style.width === '600px',
         `${canvas.width}x${canvas.height} shown ${canvas.style.width}`);
});

test('one closed between its decodings is let go of, its canvas not sized again', async () => {
  // Whether the block was closed is looked at after each step, before
  // another decoding or sizing the canvas.
  const p = makePage({ room: 900 }).hear(use('s1')).hear({
    ...shots('s1', 1), images: [{ n: 0, type: 'image/png', bytes: 5000 }] });
  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');
  await p.serve(0, 1920, 1080);

  p.toggle(p.block('s1'));
  await p.decodeAll();

  assert(p.decodes.length === 1, `decoded ${p.decodes.length} times for a block closed`);
  assert(canvas.width === 0 && canvas.height === 0, `sized ${canvas.width}x${canvas.height}`);
  assert(p.bitmaps[0].closed && !p.bitmaps[0].handed, 'what was decoded is kept');
});

test('one closed between its decodings is not shown when the second comes', async () => {
  const p = makePage({ room: 900 }).hear(use('s1')).hear({
    ...shots('s1', 1), images: [{ n: 0, type: 'image/png', bytes: 5000 }] });
  p.toggle(p.block('s1'));
  const [canvas] = p.canvases('s1');
  await p.serve(0, 1920, 1080);
  await p.decodeOne();
  assert(p.decoding.length === 1, 'not decoded again at its width');

  p.toggle(p.block('s1'));
  await p.decodeOne();

  assert(canvas.width === 0 && canvas._showing === undefined, `shown ${canvas.width} wide`);
  assert(p.bitmaps[1].closed && !p.bitmaps[1].handed, 'the second is kept');
});

test('a list that grows much draws its images again at its new width', async () => {
  const p = makePage({ room: 640 }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  const [first] = p.canvases('s1');
  await p.show(0, 1280, 720);
  const before = p.held();

  p.setRoom(1200);

  // The one shown stays until the new one is.
  assert(p.images.length === 2, `${p.images.length} fetched`);
  assert(p.canvases('s1').length === 1 && p.canvases('s1')[0] === first && first._showing,
         'the one shown went before the new one came');
  await p.show(1, 1280, 720);
  const [again] = p.canvases('s1');
  assert(again !== first && first.width === 0 && first._showing === null, 'the first is kept');
  assert(again._showing && again.width === 1200 && again.style.width === '1200px',
         `${again.width} shown ${again.style.width}`);
  assert(p.held() === before + weight(1200, 675) - weight(640, 360),
         `counts ${p.held() - before} more`);
});

test('one drawn again that cannot be shown leaves the one shown', async () => {
  const p = makePage({ room: 640 }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  const [first] = p.canvases('s1');
  await p.show(0, 1280, 720);
  const before = p.held();

  p.setRoom(1200);
  await p.fail(1, 404);

  assert(p.canvases('s1')[0] === first && first._showing && first.width === 640, 'it went');
  assert(!p.block('s1').querySelector('.kept-gone'), 'it says the hub no longer keeps it');
  assert(p.held() === before, `counts ${p.held() - before}`);
});

test('one decoding turned is drawn again at the width of its turned shape', async () => {
  // Stored 800x600, it is 600x800 shown: drawn again 700 wide, it is decoded
  // at 600, its own width as shown -- not at 700 from the hub's size, and
  // then again at 600.
  const p = makePage({ room: 400 }).hear(use('s1')).hear({ ...shots('s1', 1),
    images: [{ n: 0, type: 'image/jpeg', bytes: 9, width: 800, height: 600 }] });
  p.toggle(p.block('s1'));
  await p.show(0, 800, 600, true);
  assert(p.decodes.length === 1, `decoded ${p.decodes.length} times`);

  p.setRoom(700);
  await p.show(1, 800, 600, true);

  assert(p.decodes.length === 2 && p.decodes[1].opts.resizeWidth === 600,
         JSON.stringify(p.decodes.map(d => d.opts)));
  assert(p.canvases('s1')[0].width === 600, `${p.canvases('s1')[0].width}`);
});

test('a list that changes again before its redraw comes lets that one go', async () => {
  const p = makePage({ room: 640 }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  await p.show(0, 1280, 720);

  p.setRoom(1200);
  p.setRoom(900);

  assert(p.images.length === 3 && p.images[1].signal.aborted, 'the first redraw goes on');
  await p.show(2, 1280, 720);
  assert(p.canvases('s1').length === 1 && p.canvases('s1')[0].width === 900,
         `${p.canvases('s1').map(c => c.width)}`);
});

test('one drawn again whose block closed meanwhile is let go of, not put in its place', async () => {
  const p = makePage({ room: 640 }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  await p.show(0, 1280, 720);
  p.setRoom(1200);
  await p.serve(1, 1280, 720);

  p.toggle(p.block('s1'));
  await p.decodeAll();

  assert(p.images[1].signal.aborted, 'the one drawn again went on');
  assert(p.bitmaps.every(b => b.closed), 'a bitmap is kept');
});

test('a browser that decodes whole regardless is not drawn again for that', async () => {
  // Its canvases are wider than the width they were drawn for: that is what
  // a redraw goes by, else every change of the list's height would draw
  // them again.
  const p = makePage({ room: 640, resizes: false }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  await p.show(0, 1280, 720);
  assert(p.canvases('s1')[0].width === 1280, 'not decoded whole');

  p.setRoom(650);

  assert(p.images.length === 1, `fetched ${p.images.length} times`);
});

test('one decoding turned is drawn again turned, and its line says its size so', async () => {
  const p = makePage({ room: 800 }).hear(use('s1')).hear({ ...shots('s1', 1),
    images: [{ n: 0, type: 'image/jpeg', bytes: 9, width: 1600, height: 1200 }] });
  p.toggle(p.block('s1'));
  await p.show(0, 1600, 1200, true);
  const line = () => p.block('s1').querySelector('.result-image-about span').textContent;
  assert(line() === '1200×1600 jpeg, 0 KB', line());

  p.setRoom(400);
  await p.show(1, 1600, 1200, true);

  const [again] = p.canvases('s1');
  assert(p.decodes.length === 2 && p.decodes[1].opts.resizeWidth === 400,
         JSON.stringify(p.decodes.map(d => d.opts)));
  assert(again.width === 400 && again.height === 534, `${again.width}x${again.height}`);
  assert(line() === '1200×1600 jpeg, 0 KB', line());
});

test('nor a change of less than a tenth, nor a list not laid out', async () => {
  const p = makePage({ room: 640 }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  await p.show(0, 1280, 720);

  p.setRoom(690);
  p.setRoom(0);

  assert(p.images.length === 1, `fetched ${p.images.length} times`);
});

test('one drawn where nothing was laid out is drawn again once it is', () => {
  const p = makePage().hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  assert(p.canvases('s1')[0].width === 1280, 'not drawn at its own size');

  const before = p.held();

  p.setRoom(500);

  assert(p.images.length === 2 && p.canvases('s1')[0].width === 500, `${p.canvases('s1')[0].width}`);
  assert(p.held() === before - weight(1280, 720) + weight(500, 281), `counts ${p.held() - before}`);
});

test('a wait that ends after its block closed draws nothing', () => {
  const p = makePage({ room: 640 }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));

  p.setRoom(1200, false);
  p.toggle(p.block('s1'));
  p.frames();

  assert(p.images.length === 1, `fetched ${p.images.length} times`);
});

test('a closed block stops watching its width', () => {
  const p = makePage({ room: 640 }).hear(use('s1')).hear(shots('s1', 1));
  p.toggle(p.block('s1'));
  // The list's, not the chat's own (chat.js init watches #messages).
  const watch = p.observers.find((o) => o.target && o.target.classList.contains('image-list'));
  assert(watch, 'nothing watches the list');

  p.toggle(p.block('s1'));
  p.setRoom(1200);

  assert(watch.off, 'it still watches');
  assert(p.images.length === 1, `fetched ${p.images.length} times`);
});

test('an image that moves says it is shown still', () => {
  const p = makePage().hear(use('s1')).hear({ ...shots('s1', 1),
    images: [{ n: 0, type: 'image/gif', bytes: 2048, width: 64, height: 64, animated: true }] });
  p.toggle(p.block('s1'));

  const about = p.block('s1').querySelector('.result-image-about').textContent;
  assert(about === '64×64 gif, 2 KB, animated: open it to see it move · save', about);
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
  // The part drawn again is thrown away: its canvases stop fetching and
  // decoding with it.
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
