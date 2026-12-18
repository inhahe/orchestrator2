/* The lobby's Restart says when the restart did not happen.
 *
 * Only an answer of ok:true means the hub is going.  Anything else -- an
 * error status, a body that is not the restart's, ok:false -- leaves the hub
 * up, and the "restarting..." page would find it answering at once and
 * reload as if it had restarted.  It is said in the lobby's notice bar, where
 * the hub's other notices go: a restart called off says why, and that this
 * server goes on.
 */

const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const UTIL_JS = fs.readFileSync(
  path.join(__dirname, '..', 'static', 'util.js'), 'utf8');
const LOBBY_JS = fs.readFileSync(
  path.join(__dirname, '..', 'static', 'lobby.js'), 'utf8');

let failures = 0;
let ran = 0;

async function test(name, fn) {
  ran++;
  try {
    await fn();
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
  'lobby', 'lobby-running', 'lobby-running-empty', 'lobby-running-count',
  'lobby-recent', 'lobby-recent-empty', 'lobby-recent-count',
  'lobby-recent-loading', 'lobby-new-cwd', 'lobby-new-btn', 'lobby-close',
  'sessions-btn', 'lobby-shutdown', 'lobby-restart', 'lobby-notice',
  'lobby-notice-text', 'lobby-notice-close',
];

/* A lobby whose POST /api/restart answers *status* with *body* (an object,
 * or a string that is not JSON) -- or, *status* 'lost', never answers, the
 * request failing; with *attached*, in a tab viewing a session.  Returns
 * what the user was shown: the alerts, whether the restarting page, the
 * notice bar's text while the answer was awaited and after it, whether the
 * Restart button is back, and the tab's window name after it. */
async function restartAnswered(status, body, { attached = false } = {}) {
  // The notice bar starts hidden, as on the page (index.html).
  const html = IDS.map((id) => (id === 'lobby-notice'
    ? `<div id="${id}" class="lobby-notice hidden"></div>` : `<div id="${id}"></div>`)).join('');
  const dom = new JSDOM(`<!doctype html><html><body>${html}</body></html>`,
                        { url: 'http://localhost:8240/', runScripts: 'outside-only' });
  const win = dom.window;
  win.App = { send() {}, isConnected: () => true };
  win.eval('window.Util = (function () {' + UTIL_JS + ';return Util; })();');
  win.confirm = () => true;
  const alerts = [];
  win.alert = (m) => alerts.push(m);
  let waiting = null;
  win.fetch = async (url) => {
    if (url === '/api/restart') {
      const bar = win.document.getElementById('lobby-notice');
      waiting = bar.classList.contains('hidden') ? ''
        : win.document.getElementById('lobby-notice-text').textContent;
      if (status === 'lost') throw new TypeError('Failed to fetch');
      return {
        ok: status >= 200 && status < 300,
        status,
        json: async () => {
          if (typeof body === 'string') throw new SyntaxError('not JSON');
          return body;
        },
      };
    }
    // The reload poll: the hub answers, as one that never stopped does.
    return { ok: true, status: 200, json: async () => ({}) };
  };
  win.setTimeout = () => 0;            // the poll is not followed
  win.eval(LOBBY_JS + '\n;globalThis.__Lobby = Lobby;');
  win.__Lobby.init();
  if (attached) win.__Lobby.onAttached({ rid: 's1', session_id: 'abc' });
  win.document.getElementById('lobby-restart').click();
  for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r));
  const splash = /restarting orchestrator2/.test(win.document.body.textContent);
  const bar = win.document.getElementById('lobby-notice');
  const notice = !bar || bar.classList.contains('hidden') ? ''
    : win.document.getElementById('lobby-notice-text').textContent;
  const button = win.document.getElementById('lobby-restart');
  const back = !!button && !button.disabled;
  const name = win.name;
  dom.window.close();
  return { alerts, splash, waiting, notice, back, name };
}

(async () => {
  console.log('\nlobby restart\n');

  await test('a restart under way shows the restarting page', async () => {
    const got = await restartAnswered(200, { ok: true, message: 'restarting' });
    assert(got.splash && got.alerts.length === 0, JSON.stringify(got));
  });

  await test('while the new server starts, the lobby says this one serves on', async () => {
    const got = await restartAnswered(200, { ok: true, message: 'restarting' });
    assert(/this one serves until it is ready/.test(got.waiting), JSON.stringify(got));
  });

  await test('a restart called off is said in the notice bar, with why', async () => {
    const error = 'Restart called off: the new server did not prove it serves port 8420 '
      + 'within 20 s. This server goes on serving port 8420.';
    const got = await restartAnswered(200, { ok: false, error,
                                             detail: 'What the new server said of it is in x.log.' });
    assert(!got.splash, 'showed the restarting page');
    assert(got.alerts.length === 0, 'an alert, not the notice bar: ' + JSON.stringify(got.alerts));
    assert(got.notice === error + ' What the new server said of it is in x.log.',
           JSON.stringify(got.notice));
  });

  await test('a request that never reached the restart is reported', async () => {
    // 422: the route called something else.
    const got = await restartAnswered(422, { detail: [{ msg: 'Field required' }] });
    assert(!got.splash, 'a 422 was taken for a restart');
    assert(got.notice.startsWith('Restart failed: HTTP 422.'), JSON.stringify(got.notice));
  });

  await test('a server error is reported', async () => {
    const got = await restartAnswered(500, 'Internal Server Error');
    assert(!got.splash, 'a 500 was taken for a restart');
    assert(got.notice === 'Restart failed: HTTP 500.', JSON.stringify(got.notice));
  });

  const NOT_KNOWN = 'No answer came from the restart, so this tab cannot tell how it went. '
    + 'If the new server takes over, this tab reloads onto it; if not, this server goes '
    + 'on, and its log says why.';

  await test('a restart request lost before the answer is not taken for one done', async () => {
    // The old hub serves on until the new server is ready, and would answer
    // the reload poll at once: the tab reloaded onto it mid-restart, and a
    // restart then called off said why to nobody.
    const got = await restartAnswered('lost');
    assert(!got.splash, 'showed the restarting page');
    assert(got.notice === NOT_KNOWN, JSON.stringify(got.notice));
    assert(got.back, 'the Restart button stayed disabled');
  });

  await test('a proxy that stopped waiting for the answer is not taken for a failure', async () => {
    for (const status of [502, 504, 524]) {
      const got = await restartAnswered(status, '<html>Gateway Timeout</html>');
      assert(!got.splash, status + ': showed the restarting page');
      assert(got.notice === NOT_KNOWN, status + ': ' + JSON.stringify(got.notice));
    }
  });

  await test('a restart called off in a tab viewing a session leaves its name alone', async () => {
    // The tab's name is how another lobby's "open this session" finds it.
    const got = await restartAnswered(200, { ok: false, error: 'Restart called off: x.' },
                                      { attached: true });
    assert(got.notice === 'Restart called off: x.', JSON.stringify(got.notice));
    assert(got.name === 'orch2-sess-abc', 'the tab was renamed ' + JSON.stringify(got.name));
    assert(got.back, 'the Restart button stayed disabled');
  });

  console.log(`\n${ran - failures}/${ran} passed`);
  process.exit(failures ? 1 : 0);
})();
