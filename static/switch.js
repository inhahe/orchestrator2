/* The page an address's ?resume=<id> or ?cwd=<dir> opens: it says what the
 * address asks -- that the hub switch its own session -- and does it only
 * when the user says so, by a POST of /api/switch.  Any web page can send a
 * browser to an address, so opening one sets nothing going (server.index).
 *
 * What the address holds is shown as text, never as markup: it is whatever
 * the link's author wrote. */
const Switch = (() => {
  function init() {
    const params = new URLSearchParams(location.search);
    const resume = params.get('resume') || '';
    const cwd = params.get('cwd') || '';
    const go = document.getElementById('switch-go');
    const cancel = document.getElementById('switch-cancel');
    const error = document.getElementById('switch-error');

    // A line break, a control character, a direction override or a run of
    // other spaces would make what is shown say something else than what
    // the address asks: shown as ?, as the hub's own questions show them
    // (server._said).
    function show(id, value) {
      const el = document.getElementById(id);
      el.querySelector('code').textContent =
        value.replace(/[\p{C}\p{Z}]/gu, (c) => (c === ' ' ? c : '?'));
      el.hidden = !value;
    }
    show('switch-session', resume);
    show('switch-cwd', cwd);

    function fail(text) {
      error.textContent = text;
      error.hidden = false;
      go.disabled = false;
    }

    go.addEventListener('click', async () => {
      go.disabled = true;
      error.hidden = true;
      let resp, text;
      try {
        resp = await fetch('/api/switch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ resume, cwd }),
        });
        text = await resp.text();
      } catch (e) {
        fail('The hub did not answer: ' + (e && e.message ? e.message : e));
        return;
      }
      // A refusal of the hub's (sign-in, another site, a name it does not
      // answer to) is plain text, not the route's JSON.
      let result = null;
      try { result = JSON.parse(text); } catch (e) { result = null; }
      if (result && result.ok && result.url) location.replace(result.url);
      else if (result && result.error) fail('Not switched: ' + result.error);
      else fail('Not switched: the hub answered ' + resp.status
                + (text ? ': ' + text.slice(0, 300) : '.'));
    });
    cancel.addEventListener('click', () => { location.replace('/'); });
  }

  return { init };
})();

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', Switch.init);
} else {
  Switch.init();
}
