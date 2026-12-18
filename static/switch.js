/* The page an address's ?resume=<id> or ?cwd=<dir> opens: it says what the
 * address asks -- that the hub switch its own session -- and does it only
 * when the user says so, by a POST of /api/switch.  A GET of that address
 * once did it at once, and any web page can send a browser to an address
 * (server.index).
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

    function show(id, value) {
      const el = document.getElementById(id);
      el.querySelector('code').textContent = value;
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
      let result;
      try {
        const resp = await fetch('/api/switch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ resume, cwd }),
        });
        result = await resp.json();
      } catch (e) {
        fail('The hub did not answer: ' + (e && e.message ? e.message : e));
        return;
      }
      if (result && result.ok && result.url) location.replace(result.url);
      else fail('Not switched: ' + ((result && result.error) || 'the hub said no.'));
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
