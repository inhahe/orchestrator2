"""What a chat tab holds in memory as a session's tool output pours in.

Loads the real page (``static/``, as the hub serves it, or a git revision's)
in headless Chromium with a scripted WebSocket in place of the hub's, feeds it
a session's worth of messages, and after each batch reports the tab's JS heap
(after a garbage collection), its renderer process's private memory, how many
elements the page has, how many nodes Blink holds (detached ones too: what a
leak would keep), and how much text the chat says it holds (``Chat.held``,
where the page has it).  No hub runs: ``/api/text/page`` is answered in the
page, with a page of what was asked for -- answered over the DevTools
protocol, the renderer keeps every response body it saw, which read as a
leak of 560 MB (2026-12-17).

Scenarios (``--scenario``):

* ``incident`` -- what the hub sent "Unreal room 2" on 2026-12-16: 107
  finished background tasks whose output came whole, 1.18 GB in all, the
  largest 60 MB (resolved-issues.md, "Tabs on one session ran out of memory").
  ``--hub old`` sends them whole, as that hub did; ``--hub new`` as a hub of
  this code does, kept on the hub and read when opened.
* ``results`` -- tool results of 1-60 MB each, likewise, ``--count`` of them.
* ``opened`` -- the hub keeps them, and the user opens every one and clicks
  "load more" ``--more`` times in it: what the blocks read is the page's to
  bound.
* ``chars`` -- the cost of one character held: ``--count`` replies of
  ``--size`` characters of markdown, drawn and on screen, then as many tool
  results sent whole into collapsed blocks (run it with an older ``--page``,
  which bounds neither).  What SCROLLBACK_CHARS in ``static/chat.js`` is
  worked out from.
* ``history`` -- a real session's history, as a hub sends it on attach: the
  messages in ``--history FILE`` (which ``--dump`` makes from a transcript,
  with the hub's code of ``--rev``), the newest 200 as ``history`` and the
  rest as ``history_prepend``.  Reports once it is drawn, with how long that
  took, then again with the newest ``--open`` tool blocks opened -- what the
  hub keeps of their input answered in the page from the file.
* ``screenshots`` -- ``--count`` results of one ``--image`` screenshot each
  (made in the page, a PNG of flat panels and text), all closed; then each
  opened in turn, its image decoded and on screen; then all closed again.
  What an image costs the renderer, and what the budget lets a tab hold.

Usage (an interpreter with ``playwright`` and ``psutil``; it runs the newest
full Chromium Playwright has installed)::

    python tools/measure_tab_memory.py --scenario incident --hub old --page db0bcd7
    python tools/measure_tab_memory.py --scenario incident --hub new
    python tools/measure_tab_memory.py --scenario opened --count 160 --more 30 --every 16
    python tools/measure_tab_memory.py --scenario chars --page db0bcd7 --count 40
    python tools/measure_tab_memory.py --dump SESSION.jsonl --rev 0031c11 --history old.json
    python tools/measure_tab_memory.py --scenario history --history old.json --page 0031c11
    python tools/measure_tab_memory.py --scenario screenshots --count 60 --every 5

``--page`` is a git revision whose ``static/`` to load (default: the working
tree's).  Prints a table; nothing is written but the revision's files, to a
temporary directory, and ``--dump``'s file.  Chromium runs with
``--disable-gpu``: what is measured is the renderer's own memory, and the GPU
is left alone.
"""
from __future__ import annotations

import argparse
import io
import json
import mimetypes
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import psutil
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
URL = "http://hub.test/?rid=s1"
MB = 1_000_000

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# The socket the page opens: kept for the probe to speak through.  The texts
# are made in the page from a size, so that a 60 MB one is not carried over
# the DevTools protocol.
FAKE_SOCKET = r"""
(() => {
  class FakeSocket {
    constructor(url) {
      this.url = url; this.readyState = 0; window.__ws = this;
      setTimeout(() => { this.readyState = 1; this.onopen && this.onopen({}); }, 0);
    }
    send() {}
    close() { this.readyState = 3; }
  }
  FakeSocket.CONNECTING = 0; FakeSocket.OPEN = 1; FakeSocket.CLOSING = 2; FakeSocket.CLOSED = 3;
  window.WebSocket = FakeSocket;
  window.__say = (msg) => window.__ws.onmessage({ data: JSON.stringify(msg) });
  // A text of *n* characters, lines of 80, different each time.
  let made = 0;
  window.__text = (n) => {
    made++;
    const line = (`${made} ` + 'output of a tool, as it printed it '.repeat(3)).slice(0, 79) + '\n';
    return line.repeat(Math.ceil(n / 80)).slice(0, n);
  };
  // The hub's images (GET /api/image), made here as blobs (__images[key],
  // by the tool use) and put in place of the hub's address -- as a page
  // fetches one, or sets an <img>'s src (a page from before the canvas):
  // fetched over the network, the renderer would keep each response for
  // DevTools, as it does a page of text.
  window.__images = {};
  const imageAt = (v) => {
    const m = typeof v === 'string' && /^\/api\/image\?.*[?&]key=([^&]+)/.exec(v);
    return m && (window.__imageBase ? window.__imageBase + v
                                    : window.__images[decodeURIComponent(m[1])]);
  };
  const srcOf = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
  Object.defineProperty(HTMLImageElement.prototype, 'src', {
    configurable: true,
    get() { return srcOf.get.call(this); },
    set(v) { srcOf.set.call(this, imageAt(v) || v); },
  });
  // The hub's pages of what it keeps (POST /api/text/page), answered here
  // rather than over the network: a browser driven over DevTools keeps the
  // bodies of the responses it saw, which is not the page's memory.
  // __kept[key] is the length of the text kept under it, made up here;
  // __keptText['kind:key'], a real text kept under it (the history's).
  window.__kept = {};
  window.__keptText = {};
  const realFetch = window.fetch.bind(window);
  window.fetch = (url, opts) => {
    const image = imageAt(url);
    if (image) return realFetch(image, opts);
    if (url !== '/api/text/page') return realFetch(url, opts);
    const asked = JSON.parse(opts.body);
    const real = window.__keptText[`${asked.kind}:${asked.key}`];
    const size = real !== undefined ? real.length : (window.__kept[asked.key] || 0);
    const PAGE = 64 * 1024;
    const n = (asked.after ?? -1) + 1;
    const len = Math.min(PAGE, Math.max(0, size - n * PAGE));
    const rest = Math.max(0, size - n * PAGE - len);
    const text = real !== undefined ? real.slice(n * PAGE, n * PAGE + len) : __text(len);
    const body = { ok: true, more: rest > 0, rest, cursor: n + 1,
                   items: len ? [{ n, text, rest }] : [] };
    return Promise.resolve(new Response(JSON.stringify(body),
                                        { headers: { 'Content-Type': 'application/json' } }));
  };
})();
"""


def _tree_of(rev: str, part: str | None = None) -> Path:
    """Revision *rev* of the project (or of its *part*, a directory),
    unpacked into a temporary directory, which is returned."""
    tar = subprocess.run(["git", "-C", str(ROOT), "archive", rev] + ([part] if part else []),
                         capture_output=True, check=True).stdout
    where = Path(tempfile.mkdtemp(prefix="o2-rev-"))
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(where, filter="data")
    return where


def _static_of(rev: str | None) -> Path:
    """The ``static/`` to serve: the working tree's, or revision *rev*'s,
    unpacked into a temporary directory."""
    if not rev:
        return ROOT / "static"
    return _tree_of(rev, "static") / "static"


# Run with the hub's code of a revision: the history it sends for a
# transcript, and the input fields it keeps (where it has such a thing).
_DUMP = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import session
path = Path(sys.argv[2])
_n, msgs, _o, _t = session.render_session_history(path)
kept = {}
for m in msgs:
    at = m.pop("at", None)
    if at is not None and m["type"] == "tool_use":
        kept["input:" + m["tool_use_id"]] = session.tool_input_text(path, at, m["tool_use_id"])
with open(sys.argv[3], "w", encoding="utf-8") as f:
    json.dump({"messages": msgs, "kept": kept}, f, ensure_ascii=False)
print(f"{len(msgs)} messages, {len(kept)} inputs kept")
"""


def _dump(transcript: str, rev: str | None, out: str) -> int:
    """Write to *out* the history a hub of revision *rev* (the working tree's
    code, without one) sends a tab for *transcript*: ``messages``, and
    ``kept``, the input fields it keeps of them, by ``input:<tool use>``."""
    code = _tree_of(rev) if rev else ROOT
    try:
        return subprocess.run([sys.executable, "-c", _DUMP, str(code), transcript, out]).returncode
    finally:
        if rev:
            shutil.rmtree(code, ignore_errors=True)


def _chromium() -> str | None:
    """A full Chromium Playwright installed, the newest -- the renderer a
    user's Chrome runs, rather than the headless shell -- or None for
    Playwright's own choice."""
    import os
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    found = sorted(base.glob("chromium-*/chrome-win64/chrome.exe"))
    return str(found[-1]) if found else None


def _browser_proc() -> psutil.Process:
    for proc in psutil.Process().children(recursive=True):
        try:
            cmd = " ".join(proc.cmdline())
            if "chrome" in proc.name().lower() and "--type=" not in cmd:
                return proc
        except psutil.Error:
            continue
    raise RuntimeError("could not find the browser process")


def _renderer_mb(browser: psutil.Process) -> float:
    """The private memory of the largest renderer: the chat's."""
    best = 0
    for proc in browser.children(recursive=True):
        try:
            if "--type=renderer" in " ".join(proc.cmdline()):
                best = max(best, proc.memory_info().private)
        except psutil.Error:
            continue
    return best / MB


def _all_mb(browser: psutil.Process) -> tuple[float, float]:
    """The private memory of the whole browser, and its working set: where
    an image is decoded and drawn is not the renderer alone (the GPU process
    rasterises, even in software), and Chromium keeps decoded images in
    shared memory, which is no process's private memory."""
    private = resident = 0
    for proc in [browser] + browser.children(recursive=True):
        try:
            info = proc.memory_info()
            private += info.private
            resident += info.rss
        except psutil.Error:
            continue
    return private / MB, resident / MB


def _by_process(browser: psutil.Process) -> str:
    """Each of the browser's processes, by type: private / working set, MB."""
    out = []
    for proc in [browser] + browser.children(recursive=True):
        try:
            kind = next((a[7:] for a in proc.cmdline() if a.startswith("--type=")), "browser")
            info = proc.memory_info()
            out.append(f"{kind} {info.private / MB:.0f}/{info.rss / MB:.0f}")
        except psutil.Error:
            continue
    return ", ".join(out)


def _route(static: Path):
    """The hub's files, from *static*; any other request answered ``{}``
    (the page's pages of kept texts are answered in it: FAKE_SOCKET)."""
    def handle(route):
        url = route.request.url
        path = url.split("hub.test", 1)[1].split("?", 1)[0]
        if path == "/":
            body = (static / "index.html").read_bytes()
            return route.fulfill(status=200, body=body, content_type="text/html; charset=utf-8")
        if path.startswith("/static/"):
            f = static / path[len("/static/"):]
            if f.is_file():
                ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                if f.suffix == ".js":
                    ctype = "text/javascript; charset=utf-8"
                return route.fulfill(status=200, body=f.read_bytes(), content_type=ctype)
            return route.fulfill(status=404, body="")
        return route.fulfill(status=200, body="{}", content_type="application/json")
    return handle


def _incident_sizes() -> list[int]:
    """107 outputs, 1.18 GB in all, the largest 60 MB, most of them small."""
    raw = [60 * MB * (1 - i / 107) ** 3 + 0.3 * MB for i in range(107)]
    scale = 1180 * MB / sum(raw)
    return [int(s * scale) for s in raw]


def _messages(scenario: str, hub: str, count: int, size: int):
    """Batches of what the hub says, as JS expressions the page evaluates
    (``__text(n)`` makes a text there): (label, chars sent, [expr, ...])."""
    if scenario == "incident":
        sizes = _incident_sizes()
        for i, n in enumerate(sizes):
            if hub == "old":
                out = f"__text({n})"
                extra = ""
            else:
                out = json.dumps(f"[{n:,} characters, kept by the hub]")
                extra = f", output_kept: {n}, key: 'bg-{i}', headline: 'step {i}'"
            yield (f"task {i + 1}", n, [
                f"__say({{type: 'bg_complete', task_id: 'a{i}', name: 'agent {i}', "
                f"status: 'completed', summary: null, output: {out}{extra}}})"])
        return
    for i in range(count):
        if scenario == "chars":
            yield (f"reply {i + 1}", size, [
                f"__say({{type: 'assistant_text', delta: false, "
                f"content: '**{i}** ' + __text({size})}})"])
            continue
        n = size if scenario != "results" else [MB, 5 * MB, 20 * MB, 60 * MB][i % 4]
        use = (f"__say({{type: 'tool_use', tool_use_id: 'tu{i}', name: 'Bash', "
               f"input: {{command: 'build {i}'}}, status: 'running', header: {{name: 'Bash'}}}})")
        if hub == "old":
            res = (f"__say({{type: 'tool_result', tool_use_id: 'tu{i}', name: 'Bash', "
                   f"is_error: false, status: 'complete', content: __text({n}), size_hint: 'big'}})")
        else:
            res = (f"__say({{type: 'tool_result', tool_use_id: 'tu{i}', name: 'Bash', "
                   f"is_error: false, status: 'complete', content: '[kept]', kept: {n}, "
                   f"size_hint: 'big'}})")
        said = f"__say({{type: 'assistant_text', delta: false, content: 'step {i} done'}})"
        yield (f"result {i + 1}", n, [use, res, said])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--scenario", default="incident",
                    choices=("incident", "results", "opened", "chars", "history", "screenshots"))
    ap.add_argument("--over-http", action="store_true",
                    help="screenshots: fetch the images from a server, as from a hub, "
                         "not as blobs made in the page (the renderer then keeps each "
                         "response for DevTools too)")
    ap.add_argument("--linger", type=float, default=2.0,
                    help="screenshots: seconds to wait once all are closed")
    ap.add_argument("--by-process", action="store_true",
                    help="say each browser process's memory at each report")
    ap.add_argument("--image", default="1920x1080",
                    help="screenshots: each image's width x height")
    ap.add_argument("--history", help="history: the file --dump wrote")
    ap.add_argument("--open", type=int, default=0,
                    help="history: how many of the newest tool blocks to open")
    ap.add_argument("--dump", metavar="TRANSCRIPT",
                    help="write the history a hub sends for TRANSCRIPT to --history, and stop")
    ap.add_argument("--rev", default=None, help="--dump: the hub's code of this git revision")
    ap.add_argument("--hub", choices=("old", "new"), default="new")
    ap.add_argument("--page", default=None, help="git revision of static/ (default: working tree)")
    ap.add_argument("--count", type=int, default=40)
    ap.add_argument("--size", type=int, default=1_000_000)
    ap.add_argument("--every", type=int, default=10, help="report after every N batches")
    ap.add_argument("--stop-mb", type=float, default=3000, help="stop past this renderer memory")
    ap.add_argument("--more", type=int, default=0,
                    help="opened: how many times each block's \"load more\" is clicked")
    args = ap.parse_args()
    if args.dump:
        return _dump(args.dump, args.rev, args.history)
    static = _static_of(args.page)
    try:
        return _measure(args, static)
    finally:
        if args.page:
            shutil.rmtree(static.parent, ignore_errors=True)


def _history(args: argparse.Namespace, page, report) -> None:
    """The history scenario: draw the file's history as a hub sends it, then
    open the newest --open tool blocks."""
    with open(args.history, encoding="utf-8") as f:
        dumped = json.load(f)
    msgs = dumped["messages"]
    tail, head = msgs[-200:], msgs[:-200]
    took = page.evaluate("""async ([tail, head, kept]) => {
      Object.assign(__keptText, kept);
      for (const m of tail.concat(head)) {
        if (m.type === 'tool_result' && m.kept > 0) __kept[m.tool_use_id] = m.kept;
      }
      const t0 = performance.now();
      __say({type: 'history', messages: tail, more_above: head.length, replace: false});
      if (head.length) __say({type: 'history_prepend', messages: head});
      // The newest come in batches, a timer apart: drawn once the end is.
      const done = () => [...document.querySelectorAll('.msg-system.activity-boundary')]
        .some(e => e.textContent === '--- End of history ---');
      while (!done()) await new Promise(r => setTimeout(r, 2));
      return performance.now() - t0;
    }""", [tail, head, dumped.get("kept") or {}])
    chars = sum(len(json.dumps(m, ensure_ascii=False)) for m in msgs)
    print(f"({len(msgs)} messages, {chars / MB:.1f} M characters of JSON, "
          f"drawn in {took:.0f} ms)")
    report("drawn", chars)
    if args.open:
        page.evaluate("""async (n) => {
          const blocks = [...document.querySelectorAll('.msg-tool[data-tool-use-id] .tool-header')];
          for (const h of blocks.slice(-n)) {
            h.click();
            for (let w = 0; w < 400 && h.parentElement.querySelector('.kept-loading'); w++) {
              await new Promise(r => setTimeout(r, 5));
            }
          }
        }""", args.open)
        report(f"{args.open} opened", chars)


def _blobs(page, count: int, w: int, h: int) -> None:
    """*count* screenshots of *w* x *h*, made in the page as PNG blobs, for
    __images: flat panels, boxes and lines of text, each its own."""
    page.evaluate("""async ([n, w, h]) => {
      for (let i = 0; i < n; i++) {
        const c = new OffscreenCanvas(w, h);
        const g = c.getContext('2d');
        g.fillStyle = `hsl(${i * 37 % 360}, 30%, 92%)`;
        g.fillRect(0, 0, w, h);
        for (let k = 0; k < 40; k++) {
          g.fillStyle = `hsl(${(i * 37 + k * 11) % 360}, 45%, ${35 + k % 40}%)`;
          g.fillRect((k * 97 + i * 13) % w, (k * 53) % h, 240, 48);
        }
        g.fillStyle = '#222';
        g.font = '18px sans-serif';
        for (let y = 24; y < h; y += 26) g.fillText(`shot ${i}: line ${y}, as a page might read`, 16, y);
        __images[`shot${i}`] = URL.createObjectURL(await c.convertToBlob({ type: 'image/png' }));
      }
    }""", [count, w, h])


def _image_server(w: int, h: int) -> str:
    """A server on this machine answering GET /api/image as the hub does
    (its own bytes, no-store), with a screenshot of *w* x *h* of its own for
    each key, made with Pillow; its address.  Runs until the process ends."""
    import http.server
    import threading
    from urllib.parse import parse_qs, urlparse
    from PIL import Image, ImageDraw

    made: dict[str, bytes] = {}

    def shot(key: str) -> bytes:
        if key not in made:
            i = sum(key.encode())
            img = Image.new("RGB", (w, h), ((i * 37) % 200 + 40, 220, 230))
            draw = ImageDraw.Draw(img)
            for k in range(40):
                x, y = (k * 97 + i * 13) % w, (k * 53) % h
                draw.rectangle([x, y, x + 240, y + 48], fill=((i + k * 11) % 256, 90, 140))
            for y in range(24, h, 26):
                draw.text((16, y), f"{key}: line {y}, as a page might read", fill=(30, 30, 30))
            buf = io.BytesIO()
            img.save(buf, "PNG")
            made[key] = buf.getvalue()
        return made[key]

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            key = (parse_qs(urlparse(self.path).query).get("key") or [""])[0]
            body = shot(key)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            # The page is at another address (hub.test) and reads the bytes
            # with fetch, which an <img> does not need.
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


def _screenshots(args: argparse.Namespace, page, report, cdp) -> None:
    """The screenshots scenario: --count results of one --image screenshot
    each, all closed; then each opened, its image fetched, decoded and on
    screen; then all closed again; then the browser told memory is short, as
    the system tells it, so that it lets go of what it keeps only as a
    cache (decoded images it may need again)."""
    w, h = (int(v) for v in args.image.lower().split("x"))
    if args.over_http:
        page.evaluate("(base) => { window.__imageBase = base; }", _image_server(w, h))
    else:
        _blobs(page, args.count, w, h)
    for i in range(args.count):
        page.evaluate(f"""() => {{
          __say({{type: 'tool_use', tool_use_id: 'shot{i}', name: 'mcp__playwright__browser_take_screenshot',
                  input: {{}}, status: 'running', header: {{name: 'mcp__playwright__browser_take_screenshot'}}}});
          __say({{type: 'tool_result', tool_use_id: 'shot{i}', name: 'x', is_error: false,
                  status: 'complete', content: 'Took the viewport screenshot', size_hint: '1 line',
                  images: [{{n: 0, type: 'image/png', bytes: 200000, width: {w}, height: {h}}}]}});
        }}""")
    report("closed", 0)
    loaded = 0
    for i in range(args.count):
        # Opened, its image come, decoded, and on screen, as a user opens one.
        # An <img> (a page from before the canvas) is waited for with
        # decode(); a canvas, until its box no longer says it is loading.
        loaded += page.evaluate(f"""async () => {{
          const b = document.querySelector('.msg-tool[data-tool-use-id="shot{i}"]');
          b.querySelector('.tool-header').click();
          const shown = b.querySelector('.result-image');
          if (!shown) return 0;
          if (shown.tagName === 'IMG') {{
            try {{ await shown.decode(); }} catch (e) {{}}
          }} else {{
            for (let w = 0; w < 4000 && shown.closest('.loading'); w++) {{
              await new Promise(r => setTimeout(r, 5));
            }}
          }}
          shown.scrollIntoView();
          await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
          return shown.tagName === 'IMG' ? (shown.naturalWidth > 0 ? 1 : 0)
                                         : (shown.isConnected && !shown.closest('.loading') ? 1 : 0);
        }}""")
        if (i + 1) % args.every == 0:
            report(f"{i + 1} opened", 0)
    print(f"({loaded} of {args.count} images came and were drawn)")
    print("(" + page.evaluate("""() => {
      const c = document.querySelector('canvas.result-image');
      const i = document.querySelector('img.result-image');
      return c ? `the last canvas drawn: ${c.width}x${c.height}, shown ${c.clientWidth}x${c.clientHeight}`
               : i ? `the last image: ${i.naturalWidth}x${i.naturalHeight}, shown ${i.clientWidth}x${i.clientHeight}`
                   : 'none shown';
    }""") + ")")
    page.evaluate("""() => {
      for (const b of document.querySelectorAll('.msg-tool .tool-detail.open')) {
        b.parentElement.querySelector('.tool-header').click();
      }
    }""")
    page.wait_for_timeout(int(args.linger * 1000))
    report("all closed", 0)
    cdp.send("Memory.simulatePressureNotification", {"level": "critical"})
    page.wait_for_timeout(2000)
    report("pressure", 0)


def _measure(args: argparse.Namespace, static: Path) -> int:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=_chromium(),
                                     args=["--js-flags=--expose-gc", "--disable-gpu"]
                                     # The page's made-up address is not this
                                     # machine's, whose server it then asks.
                                     + (["--disable-features=LocalNetworkAccessChecks,"
                                         "BlockInsecurePrivateNetworkRequests"]
                                        if args.over_http else []))
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        page.add_init_script(FAKE_SOCKET)
        page.route("http://hub.test/**", _route(static))
        page.goto(URL)
        page.wait_for_function("window.__ws && window.__ws.readyState === 1")
        page.evaluate("""() => {
          __say({type: 'attached', session: {rid: 's1'}, epoch: 'e1', seq: 0, hears: []});
          __say({type: 'status_update', status: {busy: false, collapse_tools: true},
                 panels: {background_tasks: [], completed_bg: []}});
        }""")
        cdp = page.context.new_cdp_session(page)
        chrome = _browser_proc()

        def report(label: str, sent: int) -> float:
            page.wait_for_timeout(200)
            cdp.send("HeapProfiler.collectGarbage")
            heap = cdp.send("Runtime.getHeapUsage")["usedSize"] / MB
            rend = _renderer_mb(chrome)
            nodes, held = page.evaluate(
                "() => [document.getElementsByTagName('*').length,"
                " (typeof Chat !== 'undefined' && Chat.held) ? Chat.held().chars : null]")
            # Every node Blink has, detached ones too: what a leak would keep.
            alive = cdp.send("Memory.getDOMCounters")["nodes"]
            held_s = f"{held / MB:8.2f}" if held is not None else "       -"
            every, resident = _all_mb(chrome)
            print(f"{label:>12} {sent / MB:10.1f} {heap:9.1f} {rend:10.1f} "
                  f"{every:8.1f} {resident:8.1f} {nodes:8d} {alive:8d} {held_s}", flush=True)
            if args.by_process:
                print("             " + _by_process(chrome), flush=True)
            return rend

        print(f"scenario {args.scenario}, hub {args.hub}, page {args.page or 'working tree'}")
        print(f"{'after':>12} {'sent M ch':>10} {'heap MB':>9} {'render MB':>10} "
              f"{'all MB':>8} {'all ws':>8} {'elements':>8} {'nodes':>8} {'held M ch':>8}")
        report("start", 0)
        if args.scenario in ("history", "screenshots"):
            if args.scenario == "history":
                _history(args, page, report)
            else:
                _screenshots(args, page, report, cdp)
            browser.close()
            return 0
        sent = 0
        scenario = "results" if args.scenario == "opened" else args.scenario
        t0 = time.monotonic()
        for k, (label, chars, exprs) in enumerate(_messages(scenario, args.hub,
                                                            args.count, args.size), 1):
            for e in exprs:
                page.evaluate(f"() => {{ {e}; }}")
            sent += chars
            if args.scenario == "opened":
                # Opened, and "load more" clicked --more times, each page let
                # in before the next is asked for.
                page.evaluate(f"""async () => {{
                  __kept['tu{k - 1}'] = {chars};
                  const b = document.querySelector('.msg-tool[data-tool-use-id="tu{k - 1}"]');
                  const idle = async () => {{
                    for (let w = 0; w < 400 && b.querySelector('.kept-loading'); w++) {{
                      await new Promise(r => setTimeout(r, 5));
                    }}
                  }};
                  b.querySelector('.tool-header').click();
                  for (let j = 0; j < {args.more}; j++) {{
                    await idle();
                    const next = b.querySelector('.kept-next');
                    if (!next) break;
                    next.click();
                  }}
                  await idle();
                }}""")
            if k % args.every == 0 and report(label, sent) > args.stop_mb:
                print(f"stopped: the renderer passed {args.stop_mb:.0f} MB")
                break
        else:
            report("end", sent)
        print(f"({time.monotonic() - t0:.0f} s)")
        if args.scenario == "chars":
            # Then as many results, sent whole into collapsed blocks.
            page.evaluate("() => __say({type: 'clear_screen'})")
            report("cleared", 0)
            for i in range(args.count):
                page.evaluate(f"""() => {{
                  __say({{type: 'tool_use', tool_use_id: 'c{i}', name: 'Bash', input: {{}},
                          status: 'running', header: {{name: 'Bash'}}}});
                  __say({{type: 'tool_result', tool_use_id: 'c{i}', name: 'Bash',
                          is_error: false, status: 'complete',
                          content: __text({args.size}), size_hint: 'x'}});
                }}""")
                if (i + 1) % args.every == 0:
                    report(f"collapsed {i + 1}", (i + 1) * args.size)
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
