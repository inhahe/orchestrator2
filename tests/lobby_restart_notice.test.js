/* Every lobby says what the hub says of its last restart.
 *
 * Not only the tab whose request got the answer: a tab whose request was
 * lost, and every other tab, hear why too.  The hub keeps its last restart's
 * notice and puts it in every session_list (`restart`): one under way, which
 * keeps Restart disabled in every lobby; one called off, and why, until a
 * lobby dismisses it, for all of them; and, in the new server for a moment,
 * that it is the new one.  A hub of before sends no `restart`, and the page
 * shows nothing of it, its own restart said in its notice bar.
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

const STARTING = 'Starting the new server… this one serves until it is ready.';

const CALLED_OFF = {
  id: 3, state: 'called_off', at: 1766000000, when: '2:07pm',
  message: 'Restart called off: the new server did not say it was ready within '
    + '120 s. This server goes on serving port 8420.',
  detail: 'What the new server said of it is in x.log.',
};

const UNDER_WAY = {
  id: 4, state: 'starting', at: 1766000100, when: '2:09pm', message: STARTING, detail: '',
};

/* A lobby page, its socket's messages in *sent*.  *answer*: what its POST
 * /api/restart answers -- {status, body}, or 'lost' -- once *release* is
 * called (so that a test can look while the answer is awaited). */
function makePage() {
  const html = IDS.map((id) => (id === 'lobby-notice'
    ? `<div id="${id}" class="lobby-notice hidden"></div>`
    : id === 'lobby-restart' ? `<button id="${id}">↻ Restart server</button>`
    : id === 'lobby-shutdown' ? `<button id="${id}"></button>` : `<div id="${id}"></div>`)).join('');
  const dom = new JSDOM(`<!doctype html><html><body>${html}</body></html>`,
                        { url: 'http://localhost:8240/', runScripts: 'outside-only' });
  const win = dom.window;
  const sent = [];
  const errors = [];
  win.addEventListener('error', (e) => errors.push(e.message));
  win.App = { send: (m) => sent.push(m), isConnected: () => true };
  win.eval('window.Util = (function () {' + UTIL_JS + ';return Util; })();');
  win.confirm = () => true;
  win.alert = (m) => errors.push('alert: ' + m);
  win.setTimeout = () => 0;            // the reload poll is not followed
  const page = { win, sent, errors, answer: null, release: null };
  win.fetch = (url) => {
    if (url !== '/api/restart') {
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
    }
    return new Promise((resolve, reject) => {
      page.release = () => {
        const a = page.answer;
        if (a === 'lost') { reject(new TypeError('Failed to fetch')); return; }
        resolve({ ok: a.status >= 200 && a.status < 300, status: a.status,
                  json: async () => a.body });
      };
    });
  };
  win.eval(LOBBY_JS + '\n;globalThis.__Lobby = Lobby;');
  page.Lobby = win.__Lobby;
  page.Lobby.init();
  return Object.assign(page, {
    // A session_list, as the hub pushes one; *restart* left out is a hub
    // of before.
    render(restart) {
      const msg = { running: [], recent: [], recent_pending: false };
      if (arguments.length) msg.restart = restart;
      page.Lobby.render(msg);
      return page;
    },
    band() { return win.document.getElementById('lobby-restart-notice'); },
    bandText() {
      const b = page.band();
      return b ? b.querySelector('.lobby-restart-notice-msg').textContent : '';
    },
    bandWhen() {
      const b = page.band();
      return b ? b.querySelector('.lobby-restart-notice-when').textContent : '';
    },
    dismiss() {
      const b = page.band();
      return b ? b.querySelector('.lobby-restart-notice-dismiss') : null;
    },
    notice() {
      const bar = win.document.getElementById('lobby-notice');
      return bar.classList.contains('hidden') ? ''
        : win.document.getElementById('lobby-notice-text').textContent;
    },
    restartButton() { return win.document.getElementById('lobby-restart'); },
    async settle() {
      for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r));
    },
    // Click Restart; returns once the request has been made.
    async clickRestart(answer) {
      page.answer = answer;
      page.restartButton().click();
      await page.settle();
    },
  });
}

(async () => {
  console.log('\nlobby restart notice\n');

  await test('a restart called off is shown in a lobby that did not ask', async () => {
    const p = makePage().render(CALLED_OFF);
    assert(p.bandText() === CALLED_OFF.message + ' ' + CALLED_OFF.detail,
           JSON.stringify(p.bandText()));
    assert(p.bandWhen() === '2:07pm', JSON.stringify(p.bandWhen()));
    assert(p.dismiss() && !p.dismiss().hidden, 'no Dismiss');
    assert(!p.restartButton().disabled, 'Restart disabled after one called off');
    assert(p.notice() === '', 'said in the notice bar too: ' + p.notice());
  });

  await test('a restart under way is shown in every lobby, and keeps Restart from a second',
             async () => {
    const p = makePage().render(UNDER_WAY);
    assert(p.bandText() === STARTING, JSON.stringify(p.bandText()));
    assert(p.bandWhen() === '2:09pm', JSON.stringify(p.bandWhen()));
    assert(p.dismiss().hidden, 'one under way offered Dismiss');
    assert(p.restartButton().disabled, 'Restart enabled while one is under way');
    assert(p.restartButton().textContent === 'Restarting…', p.restartButton().textContent);
    // ...and once the hub says nothing more, as after one that reloads every
    // tab or one called off and dismissed, it is back.
    p.render(null);
    assert(!p.band(), 'the band stayed');
    assert(!p.restartButton().disabled, 'Restart stayed disabled');
    assert(p.restartButton().textContent === '↻ Restart server',
           p.restartButton().textContent);
  });

  await test('one under way, then called off, is the same band saying so', async () => {
    const p = makePage().render(UNDER_WAY);
    const band = p.band();
    p.render(CALLED_OFF);
    assert(p.band() === band, 'the band was rebuilt, losing a click on it');
    assert(p.bandText().startsWith('Restart called off:'), p.bandText());
    assert(!p.restartButton().disabled, 'Restart stayed disabled');
  });

  await test('Dismiss tells the hub, which every lobby then drops it for', async () => {
    const p = makePage().render(CALLED_OFF);
    p.dismiss().click();
    const told = p.sent.filter((m) => m.type === 'dismiss_restart_notice');
    assert(told.length === 1 && told[0].id === 3, JSON.stringify(p.sent));
    assert(!p.band(), 'the band stayed after Dismiss');
    // Another lobby, told by the hub's next session_list.
    const other = makePage().render(CALLED_OFF);
    other.render(null);
    assert(!other.band(), 'the band stayed in another lobby');
    // A newer notice than the one dismissed, given since: shown.
    p.render(Object.assign({}, CALLED_OFF, { id: 5, message: 'Restart called off: y.' }));
    assert(p.bandText().startsWith('Restart called off: y.'), p.bandText());
  });

  await test('the new server says so a moment, and that can be dismissed', async () => {
    const p = makePage().render({ id: 1, state: 'restarted', at: 1766000200, when: '2:10pm',
                                  message: 'Restarted: this is the new server.', detail: '' });
    assert(p.bandText() === 'Restarted: this is the new server.', p.bandText());
    assert(!p.dismiss().hidden, 'no Dismiss');
    assert(!p.restartButton().disabled, 'Restart disabled in the new server');
  });

  await test('the tab that asked shows what every lobby is told, and no notice of its own',
             async () => {
    const p = makePage().render(null);
    await p.clickRestart({ status: 200, body: {
      ok: false, error: CALLED_OFF.message, detail: CALLED_OFF.detail, restart: CALLED_OFF } });
    // While the answer is awaited: under way, as every lobby will say.
    assert(p.bandText() === STARTING, 'while awaited: ' + JSON.stringify(p.bandText()));
    assert(p.restartButton().disabled, 'Restart enabled while awaited');
    assert(p.notice() === '', 'said in the notice bar while awaited: ' + p.notice());
    p.release();
    await p.settle();
    assert(p.bandText() === CALLED_OFF.message + ' ' + CALLED_OFF.detail,
           JSON.stringify(p.bandText()));
    assert(p.notice() === '', 'said twice, in the notice bar too: ' + p.notice());
    assert(!p.restartButton().disabled, 'Restart stayed disabled');
    assert(p.errors.length === 0, JSON.stringify(p.errors));
  });

  await test('asked before the first list, a restart called off leaves the bar empty',
             async () => {
    // The page cannot yet tell the hub keeps a notice: it says "Starting..."
    // in its bar, as for a hub of before -- and the answer says it does.
    const p = makePage();
    await p.clickRestart({ status: 200, body: {
      ok: false, error: CALLED_OFF.message, detail: CALLED_OFF.detail, restart: CALLED_OFF } });
    assert(p.notice() === STARTING, 'while awaited: ' + JSON.stringify(p.notice()));
    p.release();
    await p.settle();
    assert(p.bandText() === CALLED_OFF.message + ' ' + CALLED_OFF.detail,
           JSON.stringify(p.bandText()));
    assert(p.notice() === '', 'the bar still says: ' + p.notice());
  });

  await test("a restart refused is said to the tab that asked, the hub's notice left as it was",
             async () => {
    const p = makePage().render(CALLED_OFF);
    await p.clickRestart({ status: 200, body: {
      ok: false, error: 'Not restarted: a restart is already under way.' } });
    p.release();
    await p.settle();
    assert(p.notice() === 'Not restarted: a restart is already under way.', p.notice());
    assert(p.bandText().startsWith('Restart called off:'), JSON.stringify(p.bandText()));
  });

  await test('a lost answer, from a hub that tells every lobby, says the reason comes here',
             async () => {
    const p = makePage().render(null);
    await p.clickRestart('lost');
    p.release();
    await p.settle();
    assert(p.notice().endsWith('if not, this server goes on, and says why here.'), p.notice());
    assert(!p.band(), 'a band of its own left up');
    assert(!p.restartButton().disabled, 'Restart stayed disabled');
  });

  await test('a hub of before: no band, nothing broken, its restart said as ever', async () => {
    const p = makePage().render();
    assert(!p.band(), 'a band from a hub that sent no notice');
    await p.clickRestart({ status: 200, body: { ok: false, error: 'Restart called off: x.' } });
    assert(p.notice() === STARTING, 'while awaited: ' + JSON.stringify(p.notice()));
    assert(!p.band(), 'a band while awaited, from a hub that will not say');
    p.release();
    await p.settle();
    assert(p.notice() === 'Restart called off: x.', JSON.stringify(p.notice()));
    assert(!p.band(), 'a band after');
    assert(!p.restartButton().disabled, 'Restart stayed disabled');
    assert(p.sent.every((m) => m.type !== 'dismiss_restart_notice'), JSON.stringify(p.sent));
    assert(p.errors.length === 0, JSON.stringify(p.errors));
  });

  await test('a hub of before taking over from one that told drops the band', async () => {
    // A restart into older code, the tab reconnected rather than reloaded.
    const p = makePage().render(UNDER_WAY);
    p.render();
    assert(!p.band(), 'a band from a hub that sent no notice');
    assert(!p.restartButton().disabled, 'Restart left disabled by a hub now gone');
  });

  await test('a notice the page cannot read is none', async () => {
    for (const bad of ['called off', 7, { state: 'called_off' }, []]) {
      const p = makePage().render(bad);
      assert(!p.band(), 'a band from ' + JSON.stringify(bad));
      assert(!p.restartButton().disabled, 'Restart disabled by ' + JSON.stringify(bad));
      assert(p.errors.length === 0, JSON.stringify(p.errors));
    }
  });

  console.log(`\n${ran - failures}/${ran} passed`);
  process.exit(failures ? 1 : 0);
})();
