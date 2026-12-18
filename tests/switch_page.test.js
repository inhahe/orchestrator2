/* The page an address's ?resume= or ?cwd= opens (static/switch.html): it
 * says what the address asks, as text, and switches the hub's session only
 * on its button, by a POST of /api/switch.  A GET of the address used to
 * switch it at once, and a link or an image on any web page can send a
 * browser to an address (server.index, tests/test_link_actions.py). */

const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const STATIC = path.join(__dirname, '..', 'static');
const HTML = fs.readFileSync(path.join(STATIC, 'switch.html'), 'utf8');
const SCRIPT = fs.readFileSync(path.join(STATIC, 'switch.js'), 'utf8');

let failures = 0;
let passes = 0;
const pending = [];

function assert(cond, msg) {
  if (!cond) throw new Error(msg || 'assertion failed');
}

function test(name, fn) {
  pending.push(async () => {
    try {
      await fn();
      console.log('  ok    ' + name);
      passes++;
    } catch (e) {
      console.log('  FAIL  ' + name + '\n          ' + (e && e.message));
      failures++;
    }
  });
}

// The page at *query*, with fetch answered by *answer(url, init)* -- a value,
// or a thrown error -- and the requests it was sent.
function page(query, answer) {
  const dom = new JSDOM(HTML, { url: 'http://localhost:8240/?' + query,
                                runScripts: 'outside-only' });
  const win = dom.window;
  const fetched = [];
  win.fetch = async (url, init) => {
    fetched.push({ url, init });
    const result = await answer(url, init);
    return { json: async () => result };
  };
  win.eval(SCRIPT);
  // jsdom is still "loading" here: the page's script waits for
  // DOMContentLoaded, as in a browser, and so does the test.
  const ready = win.document.readyState === 'loading'
    ? new Promise((r) => win.document.addEventListener('DOMContentLoaded', r))
    : Promise.resolve();
  return ready.then(() => ({ win, doc: win.document, fetched }));
}

const settle = () => new Promise((r) => setTimeout(r, 0));

test('what the address asks is shown as text, never markup', async () => {
  const p = await page('resume=%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E&cwd=C%3A%5Cx',
                 () => ({ ok: true, url: '/?rid=default' }));
  assert(p.doc.querySelector('#switch-session code').textContent
         === '<img src=x onerror=alert(1)>', 'the session as given');
  assert(!p.doc.querySelector('img'), 'an element was made of it');
  assert(p.doc.querySelector('#switch-cwd code').textContent === 'C:\\x');
  assert(!p.doc.getElementById('switch-session').hidden
         && !p.doc.getElementById('switch-cwd').hidden);
});

test('what it does not ask is not shown', async () => {
  const p = await page('cwd=C%3A%5Cx', () => ({ ok: true, url: '/?rid=default' }));
  assert(p.doc.getElementById('switch-session').hidden, 'no session was asked for');
  assert(!p.doc.getElementById('switch-cwd').hidden);
});

test('nothing is sent until the button is pressed, then a POST of JSON', async () => {
  const p = await page('resume=abc&cwd=C%3A%5Cx', () => ({ ok: true, url: '/?rid=default' }));
  await settle();
  assert(p.fetched.length === 0, 'sent on load');
  p.doc.getElementById('switch-go').click();
  await settle();
  assert(p.fetched.length === 1, 'sent ' + p.fetched.length);
  const { url, init } = p.fetched[0];
  assert(url === '/api/switch' && init.method === 'POST', url + ' ' + init.method);
  assert(init.headers['Content-Type'] === 'application/json');
  const body = JSON.parse(init.body);
  assert(body.resume === 'abc' && body.cwd === 'C:\\x', init.body);
});

test('cancel sends nothing', async () => {
  const p = await page('cwd=C%3A%5Cx', () => ({ ok: true, url: '/?rid=default' }));
  try { p.doc.getElementById('switch-cancel').click(); } catch (e) { /* jsdom */ }
  await settle();
  assert(p.fetched.length === 0, 'cancel sent a switch');
});

test('a switch the hub refuses says why, and may be tried again', async () => {
  const p = await page('cwd=C%3A%5Cnowhere',
                 () => ({ ok: false, error: 'directory not found: C:\\nowhere' }));
  const go = p.doc.getElementById('switch-go');
  go.click();
  await settle();
  await settle();
  const error = p.doc.getElementById('switch-error');
  assert(!error.hidden && error.textContent === 'Not switched: directory not found: '
         + 'C:\\nowhere', error.textContent);
  assert(!go.disabled, 'the button stays disabled');
});

test('a hub that does not answer is said so', async () => {
  const p = await page('cwd=C%3A%5Cx', () => { throw new Error('offline'); });
  p.doc.getElementById('switch-go').click();
  await settle();
  await settle();
  const error = p.doc.getElementById('switch-error');
  assert(!error.hidden && /did not answer: offline/.test(error.textContent),
         error.textContent);
});

(async () => {
  console.log('\nswitch page\n');
  for (const run of pending) await run();
  console.log(`\n${passes}/${passes + failures} passed`);
  process.exit(failures ? 1 : 0);
})();
