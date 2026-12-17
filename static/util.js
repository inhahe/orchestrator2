/* util.js — Shared frontend helpers
 *
 * Loaded before the other modules so they can all reuse the same
 * formatting logic instead of each rolling their own.
 */

const Util = (() => {
  /**
   * A duration as the clock every time in the page is written in, counting
   * up or down: "H:MM:SS" (e.g. "0:02:25", "6:09:26"), minutes and seconds
   * zero-padded, as the hub's state.fmt_duration writes it.
   *
   * @param {number} totalSecs  Duration in seconds (negatives clamp to 0;
   *                            fractions are dropped).
   * @returns {string}
   */
  function formatDuration(totalSecs) {
    totalSecs = Math.max(0, Math.floor(totalSecs || 0));
    const h = Math.floor(totalSecs / 3600);
    const m = Math.floor((totalSecs % 3600) / 60);
    const s = totalSecs % 60;
    return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }

  /**
   * The CSS variable each status state (``busy_class``) is written in: by
   * the status bar's state text, and by the tab icon's dot (favicon.js),
   * which must agree with it.  A state not here (idle) is written in the
   * default text colour.
   */
  const STATE_COLOUR_VARS = {
    working:      '--indicator-working',
    connecting:   '--indicator-connecting',
    reconnecting: '--system-warning',
    shutdown:     '--system-error',
    error:        '--system-error',
    'bg-wait':    '--indicator-bg-wait',
    compacting:   '--indicator-compacting',
  };

  /**
   * Whether the session of a status snapshot is resting idle -- the grey dot:
   * idle, with no background task running and nothing scheduled to start it
   * again, neither a loop's wakeup nor a resume after a usage limit.  The
   * tab's icon (favicon.js) and the guard on closing it (leave_guard.js)
   * agree on it through here.
   */
  function restsIdle(status) {
    const s = status || {};
    return (s.busy_class || 'idle') === 'idle'
      && !(s.bg_count > 0) && typeof s.wakeup_at !== 'number'
      && typeof s.limit_resume_at !== 'number';
  }

  /** Whether *cls* is a state (``busy_class``) this page knows: idle, or one
   *  of STATE_COLOUR_VARS' own -- not a name it merely inherits, such as
   *  "constructor", which a newer or broken hub's card could carry. */
  function knowsState(cls) {
    return cls === 'idle' || Object.prototype.hasOwnProperty.call(STATE_COLOUR_VARS, cls);
  }

  /**
   * The CSS variable a session's dot is drawn in, for a status snapshot or a
   * session-list card (which carries the same fields, SessionRuntime.meta):
   * its state's colour, else grey resting idle and purple idle with work to
   * come.  The tab's icon (favicon.js) and the session list's dot (lobby.js)
   * are drawn in it.  A state it does not know is taken for idle: the caller
   * that may meet one says what it knows instead (lobby.js).
   */
  function stateColourVar(status) {
    const s = status || {};
    const cls = s.busy_class || 'idle';
    if (cls !== 'idle' && knowsState(cls)) return STATE_COLOUR_VARS[cls];
    return restsIdle({ ...s, busy_class: 'idle' }) ? '--indicator-idle' : '--indicator-bg-wait';
  }

  /** The session this page shows: its runtime id (``?rid=``), which every
   *  request about the session names. */
  function rid() {
    try { return new URL(location.href).searchParams.get('rid') || ''; }
    catch (_) { return ''; }
  }

  /** POST *body* as JSON to *url* on the hub; the promise of its JSON
   *  answer. */
  function postJSON(url, body) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).then(r => r.json());
  }

  /**
   * One list of texts the hub keeps on disk and gives only on asking
   * (text_store.py; ``POST /api/text/page`` and ``/api/text/whole``): those of
   * one *kind* and *key* -- a background agent's, ``'agent'`` and the tool
   * use that started it -- each numbered ``n``, rising.  What a page is sent
   * as things happen stays small; what the user opens is loaded here, then.
   *
   * ``items`` is the run of texts loaded so far, oldest first: ``loadNewest``
   * fetches the newest page, ``loadEarlier`` the page before the oldest held
   * (from where the last page stopped, ``cursor``; ``more`` says there is
   * one), ``loadWhole(n)`` the whole of one text a page sent cut (``cut``
   * characters left out).  ``add`` takes a text said meanwhile, which a page
   * coming later does not duplicate.  Dropped, it keeps nothing: an answer
   * still on its way then reaches *onChange*, which tells it by the pager
   * it names.  One load at a time; *onChange(pager, how, answer)* after
   * each, *how* ``'newest'``, ``'earlier'``, ``'whole'`` or ``'failed'``.
   * Nothing here waits on a timer.
   */
  function TextPager(kind, key, onChange) {
    this.kind = kind;
    this.key = key;
    this.onChange = onChange || (() => {});
    this.items = [];
    this.more = false;
    this.cursor = null;
    this.loading = false;
    this.loaded = false;        // the newest page has come
    this.failed = false;
  }

  TextPager.prototype.loadNewest = function () { return this._load(false); };
  TextPager.prototype.loadEarlier = function () {
    return this.loaded ? this._load(true) : this._load(false);
  };

  TextPager.prototype._load = function (earlier) {
    if (this.loading) return Promise.resolve();
    this.loading = true;
    this.failed = false;
    const body = { rid: rid(), kind: this.kind, key: this.key };
    if (earlier && this.items.length) {
      body.before = this.items[0].n;
      if (this.cursor !== null) body.cursor = this.cursor;
    }
    return postJSON('/api/text/page', body).then(page => {
      this.loading = false;
      if (!page || !page.ok || !Array.isArray(page.items)) {
        this.failed = true;
        this.onChange(this, 'failed', page);
        return;
      }
      const got = page.items.filter(i => i && typeof i.n === 'number'
                                     && typeof i.text === 'string');
      if (earlier) {
        const first = this.items.length ? this.items[0].n : Infinity;
        this.items = got.filter(i => i.n < first).concat(this.items);
      } else {
        // What was added while it came, and is newer, stays.
        const newest = got.length ? got[got.length - 1].n : -Infinity;
        this.items = got.concat(this.items.filter(i => i.n > newest));
        this.loaded = true;
      }
      this.more = !!page.more;
      this.cursor = typeof page.cursor === 'number' ? page.cursor : null;
      this.onChange(this, earlier ? 'earlier' : 'newest', page);
    }, () => {
      this.loading = false;
      this.failed = true;
      this.onChange(this, 'failed', null);
    });
  };

  /** Take *item*, a text said since the list was loaded; false for one it
   *  holds already. */
  TextPager.prototype.add = function (item) {
    const last = this.items[this.items.length - 1];
    if (last && item.n <= last.n) return false;
    this.items.push(item);
    return true;
  };

  TextPager.prototype.loadWhole = function (n) {
    return postJSON('/api/text/whole', { rid: rid(), kind: this.kind, key: this.key, n })
      .then(res => {
        if (!res || !res.ok || typeof res.text !== 'string') return;
        const item = this.items.find(i => i.n === n);
        if (!item) return;
        item.text = res.text;
        item.cut = 0;
        this.onChange(this, 'whole', res);
      }, () => {});
  };

  /**
   * One text the hub keeps and gives only on asking, read from its start a
   * page at a time (text_store.py, a document; ``POST /api/text/page`` with
   * ``after``): a tool's result, *kind* ``'result'`` and *key* its tool
   * use, or a finished task's output or summary, ``'output'``.  A list of
   * texts read newest first is a TextPager's.
   *
   * ``next()`` asks for the page after the last one read -- the first, at
   * first, from where the last stopped (``cursor``) -- and hands it to
   * *onPage(reader, how, page)*: *how* ``'page'`` (``page.items``, the page,
   * or none past the end), ``'gone'`` (the hub keeps it no longer) or
   * ``'failed'`` (asked again by ``next()``).  It keeps none of the text:
   * whoever shows it does.  ``more`` and ``rest``: whether characters come
   * after what was read, and how many (null until a page has said).  One
   * load at a time; nothing here waits on a timer.
   */
  function TextReader(kind, key, onPage) {
    this.kind = kind;
    this.key = key;
    this.onPage = onPage;
    this.last = -1;             // the n of the last page read
    this.cursor = null;
    this.more = true;
    this.rest = null;
    this.loading = false;
    this.failed = false;
    this.gone = false;
  }

  TextReader.prototype.next = function () {
    if (this.loading || !this.more) return Promise.resolve();
    this.loading = true;
    this.failed = false;
    const body = { rid: rid(), kind: this.kind, key: this.key, after: this.last };
    if (this.cursor !== null) body.cursor = this.cursor;
    return postJSON('/api/text/page', body).then(page => {
      this.loading = false;
      if (page && page.ok === false && page.error === 'not kept') {
        this.gone = true;
        this.onPage(this, 'gone', page);
        return;
      }
      if (!page || !page.ok || !Array.isArray(page.items)) {
        this.failed = true;
        this.onPage(this, 'failed', page);
        return;
      }
      const got = page.items.filter(i => i && typeof i.n === 'number' && i.n > this.last
                                     && typeof i.text === 'string');
      if (got.length) this.last = got[got.length - 1].n;
      this.more = !!page.more;
      this.rest = typeof page.rest === 'number' ? page.rest : null;
      this.cursor = typeof page.cursor === 'number' ? page.cursor : null;
      this.onPage(this, 'page', { ...page, items: got });
    }, () => {
      this.loading = false;
      this.failed = true;
      this.onPage(this, 'failed', null);
    });
  };

  /** The whole of a text the hub keeps (a TextReader's *kind* and *key*),
   *  read from its start page after page: a Promise of it, or of null if
   *  the hub keeps it no longer; rejected if a page could not be read. */
  function readWhole(kind, key) {
    return new Promise((resolve, reject) => {
      let got = '';
      new TextReader(kind, key, (reader, how, page) => {
        if (how === 'gone') {
          resolve(null);
        } else if (how === 'failed') {
          reject(new Error(`could not read ${kind} ${key}`));
        } else if (reader.more && !page.items.length) {
          // More is said to come, after a page that brought none: asking
          // again would ask for the same page for ever.
          reject(new Error(`no progress reading ${kind} ${key}`));
        } else {
          got += page.items.map(i => i.text).join('');
          if (reader.more) reader.next();
          else resolve(got);
        }
      }).next();
    });
  }

  return { formatDuration, STATE_COLOUR_VARS, restsIdle, stateColourVar, knowsState,
           rid, postJSON, TextPager, TextReader, readWhole };
})();
