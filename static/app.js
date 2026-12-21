/* app.js — Application entry point and WebSocket manager
 *
 * Connects to the server's WebSocket, dispatches incoming messages
 * to the appropriate module, and provides the global App namespace
 * for cross-module communication.
 */

const App = (() => {
  let ws = null;
  let wsUrl = null;
  let reconnectTimer = null;
  let reconnectDelay = 1000;
  let reconnectAttempt = 0;
  // A prompt sent now is queued by the hub: a turn is running, or its CLI is
  // connecting.  From the status's `busy` and `connecting`, never its label.
  let _isBusy = false;
  let _isConnecting = false;       // the session's CLI is (re)connecting
  let _turnRunning = false;        // a turn is running (the status's `busy`)
  let _socketAttached = false;     // the current socket has been attached once
  let _serverShutdown = false;
  // Did _we_ give up, as opposed to the server telling us it was going away?
  // Both latch _serverShutdown, but only our own impatience is ours to reverse
  // when the window is shown again.  See _onVisibilityChange.
  let _retriesExhausted = false;
  let _didLaunchRequest = false;   // sent the one-shot ?open/?new request?
  let _promptWatchdog = null;      // detects a prompt that got no server reply
  let _promptSeq = 0;              // per-tab counter behind each prompt_id
  // { id, disposition, started, waitingForConnect } for the in-flight prompt
  let _watchedPrompt = null;
  let _pendingSends = [];          // user messages typed while disconnected
  // Where this tab is in its session's numbered stream: { rid, epoch, seq }.
  // Sent back on reconnect, so the hub sends only what was missed instead of
  // clearing the tab and re-sending the whole history (server._resume_ws).
  let _stream = null;
  // Where a reconnect's backlog ends: until that message is in, chat.js holds
  // what arrives, then draws it in one go (Chat.beginCatchUp).
  let _catchUpTo = null;
  let _catchUpTimer = null;
  // Longest a catch-up is held waiting for its last message.  The hub sends
  // the whole backlog at once, so this only bounds one that stalls.
  const CATCH_UP_MAX_MS = 5000;
  // Why the last socket went away, for the hub's log: { code, hiddenAt }.
  let _lastClose = null;
  let _frozen = false;             // the browser froze this page since then
  let _hiddenAt = null;            // when the page was last hidden
  let _discardReported = false;    // told the hub this page was reloaded from a discard
  // Messages and requests the hub on this socket said it understands
  // (`attached.hears`).  An older hub answers an unknown type in the chat,
  // or has no route for a request, so nothing optional is sent until it
  // says so.  Panels is told too: it offers to dismiss every finished row
  // only to a hub that takes it.
  let _hubHears = [];
  const MAX_RECONNECT_DELAY = 30000;
  const MAX_RECONNECT_ATTEMPTS = 20;
  // Longest a socket may take to open before the attempt is given up.  A
  // handshake takes well under a second on a LAN and a few over a slow
  // phone connection.
  const CONNECT_TIMEOUT_MS = 10000;
  // A handshake this old is taken for stuck when someone asks for the socket
  // back (reconnect): replaced rather than waited on.
  const HANDSHAKE_STUCK_MS = 3000;
  let _handshakeStuck = false;     // the current socket has handshaken that long
  // Close codes the hub refuses an outside socket with (server.WS_CLOSE_*):
  // what the status bar says for each, and what would help.  Retrying sends
  // the same missing credential again, so none of them is retried.
  const HUB_REFUSALS = {
    4401: { label: 'sign-in needed',
            advice: 'Reload the page to sign in again.' },
    4403: { label: 'outside access off',
            advice: 'Reload the page for how to turn it on.' },
    4429: { label: 'locked out',
            advice: 'Wait for the lockout to end, then reload the page to sign in again.' },
    4400: { label: 'refused as another site',
            advice: 'If you reach the hub through a proxy, make it pass on the Host '
                    + 'it was asked for (nginx: proxy_set_header Host $host;).' },
    4421: { label: 'not a name of the hub',
            advice: 'The hub does not answer to the name in this page’s address. '
                    + 'If it is your own name for it, start the hub with '
                    + '--allowed-host and that name.' },
  };
  const PROMPT_WATCHDOG_MS = 8000; // ~how long a turn should take to start
  // Tab-unique so two tabs on one session can't collide on an id.
  const TAB_ID = Math.random().toString(36).slice(2, 10);

  function init() {
    // Init all modules.
    Status.init();
    Panels.init();
    Commands.init();
    Chat.init();
    Lobby.init();

    // Modal.
    document.getElementById('modal-close').addEventListener('click', closeModal);
    document.querySelector('#detail-modal .modal-backdrop').addEventListener('click', closeModal);
    // The hub's question about a link: closing it, however, is a no.
    document.getElementById('link-yes').addEventListener('click', () => _answerLink(true));
    for (const el of [document.getElementById('link-no'),
                      document.getElementById('link-close'),
                      document.querySelector('#link-modal .modal-backdrop')]) {
      el.addEventListener('click', () => _answerLink(false));
    }
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (_linkQuestion) _answerLink(false);
      else closeModal();
    });

    // Sidebar resize.
    _initSidebarResize();

    // Sidebar toggle (mobile).
    _initSidebarToggle();

    // Connect WebSocket.
    _connect();

    // Recover a socket that died while nobody was looking. See
    // _onVisibilityChange.
    document.addEventListener('visibilitychange', _onVisibilityChange);
    // Chrome freezes a background tab to save power; whether it did so before
    // a socket dropped is the first thing to know about the drop.
    document.addEventListener('freeze', () => { _frozen = true; });
    // Going for real -- closed, reloaded, navigated away.  See _sayLeaving.
    window.addEventListener('pagehide', _sayLeaving);

    // Focus input.
    Commands.focus();
  }

  // --- Sidebar toggle (mobile) ---

  function _initSidebarToggle() {
    const btn = document.getElementById('sidebar-toggle');
    const sidebar = document.getElementById('sidebar');
    if (!btn || !sidebar) return;

    // Create a backdrop overlay for closing the sidebar on mobile.
    const backdrop = document.createElement('div');
    backdrop.id = 'sidebar-backdrop';
    document.body.appendChild(backdrop);

    function toggleSidebar() {
      const visible = sidebar.classList.toggle('mobile-visible');
      backdrop.classList.toggle('visible', visible);
    }
    function closeSidebar() {
      sidebar.classList.remove('mobile-visible');
      backdrop.classList.remove('visible');
    }

    btn.addEventListener('click', toggleSidebar);
    backdrop.addEventListener('click', closeSidebar);
  }

  // --- Sidebar resize ---

  function _initSidebarResize() {
    const sidebar = document.getElementById('sidebar');
    const handle = document.getElementById('sidebar-resize');
    if (!sidebar || !handle) return;

    // Restore persisted width.
    const saved = localStorage.getItem('sidebar-width');
    if (saved) {
      const w = parseInt(saved, 10);
      if (w >= 180 && w <= 600) {
        sidebar.style.width = w + 'px';
      }
    }

    let dragging = false;
    let startX = 0;
    let startW = 0;

    handle.addEventListener('mousedown', (e) => {
      e.preventDefault();
      dragging = true;
      startX = e.clientX;
      startW = sidebar.offsetWidth;
      handle.classList.add('dragging');
      document.body.style.cursor = 'col-resize';
      document.body.style.userSelect = 'none';
    });

    document.addEventListener('mousemove', (e) => {
      if (!dragging) return;
      const delta = e.clientX - startX;
      let newW = Math.max(180, Math.min(600, startW + delta));
      sidebar.style.width = newW + 'px';
    });

    document.addEventListener('mouseup', () => {
      if (!dragging) return;
      dragging = false;
      handle.classList.remove('dragging');
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
      // Persist.
      localStorage.setItem('sidebar-width', String(sidebar.offsetWidth));
    });
  }

  // --- WebSocket ---

  // Draw a held catch-up: its last message is in, or will not come -- the
  // socket went, or it took too long.
  function _endCatchUp() {
    if (_catchUpTimer) { clearTimeout(_catchUpTimer); _catchUpTimer = null; }
    if (_catchUpTo === null) return;
    _catchUpTo = null;
    Chat.endCatchUp();
  }

  // Take what asked this tab to open or start a session out of the address
  // *u* (a URL): once done -- or declined -- a reload must not ask again.
  function _dropLaunchParams(u) {
    for (const name of ['open', 'new', 'cwd', 'account', 'link']) u.searchParams.delete(name);
  }

  function _connect() {
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const params = new URLSearchParams(location.search);
    // Forward a ?rid=<rid> from the page URL so a tab launched into a running
    // hub attaches to that specific session instead of the hub's default one.
    const rid = params.get('rid');
    // ?open=<sid> / ?new[=1] launch a tab straight into a disk session or a
    // fresh one: the tab lands in the lobby, then sends open/new on connect.
    const openSid = params.get('open');
    const newFlag = params.get('new');
    const cwd = params.get('cwd');
    const account = params.get('account');
    // The token the hub's own page put in the link, if it built it
    // (lobby.js): sent back with the request, which the hub acts on at once
    // only with it -- a link on any web page could have asked.
    const linkToken = params.get('link') || '';
    const lobbyFlag = params.get('lobby');
    wsUrl = `${protocol}//${location.host}/ws`;
    const q = [];
    if (rid) q.push(`rid=${encodeURIComponent(rid)}`);
    else if (lobbyFlag) q.push('lobby=1');
    // Back to the session this tab was already showing: resume, not reload.
    if (rid && _stream && _stream.rid === rid) {
      q.push(`resume=${encodeURIComponent(_stream.epoch + '.' + _stream.seq)}`);
    }
    // Why the last socket went away -- the browser drops a sleeping tab's
    // socket, and the hub logs which way.
    if (_lastClose) {
      q.push(`why=${_lastClose.code}`, `frozen=${_frozen ? 1 : 0}`);
      if (_lastClose.hiddenAt) {
        q.push(`hidden=${Math.round((Date.now() - _lastClose.hiddenAt) / 1000)}`);
      }
    } else if (document.wasDiscarded && !_discardReported) {
      _discardReported = true;
      q.push('discarded=1');
    }
    // This page says "leaving" when it really goes, so the hub can take any
    // other ending for a tab asleep.  Declared here rather than in a message:
    // a page frozen again moments after connecting never sends one.
    q.push('bye=1');
    if (q.length) wsUrl += '?' + q.join('&');
    _hubHears = [];                // until this socket's hub says otherwise
    Panels.hubHears(_hubHears);
    // Likewise what the hub said of a restart (restart_hint), which a hub of
    // before never says.
    Status.restart(null);

    // Don't flash the landing lobby while we wait for the open/new to attach.
    if (!rid && (openSid || newFlag)) Lobby.expectSession();

    // A prompt sent on the socket this one replaces is waiting for an ack
    // that can only come on that socket.  Its close used to end the watch,
    // but a replaced socket's close is ignored now (below), so the replacing
    // ends it: left armed, the watchdog would close the new, healthy socket
    // for want of an ack sent to the old one.
    _clearPromptWatchdog();
    // Likewise a catch-up that socket was delivering: drawn as far as it got.
    // The resume position has already moved past it, so it must be on screen.
    _endCatchUp();

    _socketAttached = false;
    const sock = new WebSocket(wsUrl);
    ws = sock;

    // One socket per tab.  A socket's handlers speak for the tab only while
    // it *is* the tab's socket, and one that has been replaced can still
    // fire.  Chrome can wake a tab it froze with its socket's readyState no
    // longer OPEN and the close event still to come, so `visibilitychange`
    // reconnects first and the old close arrives after.  Its handler took
    // that for the tab's socket dropping and reconnected again: two live
    // sockets on one session, and a tab that drew everything twice
    // (reported 2026-10-02).  So a replaced socket's close is not news, and
    // what it still delivers -- older snapshots, messages the new socket's
    // resume sends again -- is not the session's.
    const own = (handler) => (e) => { if (sock === ws) handler(e); };

    // A handshake that never finishes is abandoned, and counts as a failed
    // attempt: a network that drops a connection attempt leaves the socket
    // CONNECTING until the OS gives up, which can be minutes.
    setTimeout(() => {
      if (sock === ws && sock.readyState === WebSocket.CONNECTING) sock.close();
    }, CONNECT_TIMEOUT_MS);
    _handshakeStuck = false;
    setTimeout(() => {
      if (sock === ws && sock.readyState === WebSocket.CONNECTING) _handshakeStuck = true;
    }, HANDSHAKE_STUCK_MS);

    sock.onopen = own(() => {
      console.log('WebSocket connected');
    });

    // Connected means the hub has spoken on this socket, not merely that it
    // opened: a refused socket is opened and then closed without a word
    // (server._reject), and every accepted one gets `attached` or
    // `session_list` at once.  So what assumes a hub is listening waits for
    // its first message -- above all the prompts queued while disconnected,
    // and the one launch request, which a refused socket would swallow.
    let answered = false;
    const hubAnswered = () => {
      answered = true;
      reconnectDelay = 1000;
      reconnectAttempt = 0;
      _lastClose = null;
      _frozen = false;
      // The server drops this ws from its lobby-watcher set on disconnect, so
      // forget any prior subscription — the next render()/show() must re-send
      // lobby_watch to resume live updates on this fresh socket.
      Lobby.onReconnect();
      Lobby.showConnection(null);
      // Flush any prompts the user typed while the socket was down.
      _flushPending();
      // Drive an open/new request once (only on the first connect, not on
      // reconnects — by then the tab has a ?rid= URL and re-attaches normally).
      // A yes to the hub's question about this address, given while the
      // socket was down.
      if (_linkAnswer) {
        const answer = _linkAnswer;
        _linkAnswer = null;
        send(answer);
      }
      if (!rid && !_didLaunchRequest) {
        _didLaunchRequest = true;
        if (openSid) {
          const openMsg = { type: 'open', session_id: openSid, link: linkToken };
          if (cwd) openMsg.cwd = cwd;
          if (account) openMsg.account = account;
          send(openMsg);
        } else if (newFlag) {
          send(cwd ? { type: 'new', cwd, link: linkToken }
                   : { type: 'new', link: linkToken });
        }
      }
    };

    sock.onclose = own((e) => {
      console.log('WebSocket closed:', e.code, e.reason);
      // Kept from the first close of a run of retries, so the report says
      // how the connection was lost, not how the last retry failed.
      if (!_lastClose) {
        _lastClose = { code: e.code, hiddenAt: document.hidden ? (_hiddenAt || Date.now()) : null };
      }
      // The drop *is* the answer the watchdog was waiting for, and the
      // reconnect banner says it better than "no response from the server".
      // Leaving it armed would also have it close an already-closed socket.
      _clearPromptWatchdog();
      _endCatchUp();
      if (HUB_REFUSALS[e.code]) {
        _refused(e.code, e.reason);
        return;
      }
      _showConnectionStatus('disconnected');
      _scheduleReconnect();
    });

    sock.onerror = own((e) => {
      console.error('WebSocket error:', e);
    });

    sock.onmessage = own((e) => {
      if (!answered) hubAnswered();
      let msg;
      try {
        msg = JSON.parse(e.data);
      } catch (err) {
        console.error('Invalid JSON from server:', e.data);
        return;
      }
      _dispatch(msg);
      if (_catchUpTo !== null && _stream && _stream.seq >= _catchUpTo) _endCatchUp();
    });
  }

  function _scheduleReconnect() {
    if (_serverShutdown) return;
    if (reconnectTimer) return;
    reconnectAttempt++;

    if (reconnectAttempt > MAX_RECONNECT_ATTEMPTS) {
      _retriesExhausted = true;
      _stopReconnecting('disconnected',
                        'Lost connection to server (not running). '
                        + 'Type /connect to retry once it\u2019s back up.',
                        { state: 'gave-up', attempts: MAX_RECONNECT_ATTEMPTS });
      return;
    }
    Lobby.showConnection({ state: 'retrying', attempt: reconnectAttempt,
                           max: MAX_RECONNECT_ATTEMPTS });

    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      _connect();
      reconnectDelay = Math.min(reconnectDelay * 2, MAX_RECONNECT_DELAY);
    }, reconnectDelay);
  }

  /* Nothing will reconnect on its own any more: the hub went, refused this
   * page, or we gave up on it.  The status bar shows *label*, the chat
   * *message* (as *subtype*), and the lobby the band *band*.  The latch is
   * reversed only by reconnect(); who else may reverse it depends on
   * _retriesExhausted, which the caller sets. */
  function _stopReconnecting(label, message, band, subtype = 'error') {
    _serverShutdown = true;
    Status.update({ busy_label: label, busy_class: 'shutdown', connection: true });
    Status.restart(null);          // a hub gone, or out of reach, restarts nothing
    _nothingRunning();
    Chat.handleMessage({ type: 'system_msg', subtype, data: { message } });
    Lobby.showConnection(band);
  }

  /* The hub refused this socket with *code*, one of HUB_REFUSALS: say why and
   * stop.  Only a reload signs the page in again -- it asks the browser for
   * the password and gets the cookie a socket needs -- so showing the window
   * does not retry it.  /connect still tries.  A reload also discards the
   * prompts queued meanwhile, so the message says so: re-sending them after
   * it could reach another session, since a hub restarted with a new
   * password numbers its sessions afresh. */
  function _refused(code, reason) {
    const refusal = HUB_REFUSALS[code];
    let why = (reason || refusal.label).trim();
    if (!/[.!?]$/.test(why)) why += '.';
    const n = _pendingSends.length;
    const queued = !n ? ''
      : n === 1 ? ' A prompt typed while disconnected was not sent, and '
                  + 'reloading discards it: copy it first.'
      : ` ${n} prompts typed while disconnected were not sent, and `
        + 'reloading discards them: copy them first.';
    const message = 'The hub refused this page’s connection: ' + why + ' '
      + refusal.advice + queued;
    _stopReconnecting(refusal.label, message, { state: 'refused', message });
  }

  /* Nothing is running any more: the hub has gone, or we gave up on it.  The
   * bar says so; this takes the input and the queue out of "busy" as well,
   * so the stop button is not left up for a turn that no longer exists. */
  function _nothingRunning() {
    _isBusy = false;
    _isConnecting = false;
    _turnRunning = false;
    Commands.setBusy(false);
    Panels.setBusy(false);
  }

  function _showConnectionStatus(status) {
    if (_serverShutdown) return;
    if (status === 'disconnected') {
      // Immediate drop reads "disconnected"; once retries are under way show
      // the attempt counter so the user sees it's actively reconnecting.
      const label = reconnectAttempt > 1
        ? `disconnected — reconnecting (${reconnectAttempt}/${MAX_RECONNECT_ATTEMPTS})`
        : 'disconnected';
      Status.update({ busy_label: label, busy_class: 'reconnecting', connection: true });
    }
  }

  function send(msg) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      // Show user message immediately (optimistic) — but only when not
      // busy.  When busy, the prompt goes to the pending queue panel
      // and gets echoed to chat by the backend when it's actually
      // processed.  Tag the wire payload with the echo decision so the
      // backend knows whether it needs to echo too — without this flag
      // the backend can't tell whether a stale ``_isBusy=true`` caused
      // us to skip the echo (in which case it must echo) or whether
      // we already did it (in which case it must not, to avoid a
      // duplicate).
      const willEcho = (
        msg.type === 'message' &&
        msg.text &&
        !msg.text.startsWith('/') &&
        !_isBusy
      );
      // Only prompts that arm a watchdog carry an id — the server no-ops the
      // ack without one, so slash commands and control frames are unaffected.
      const promptId = willEcho ? (TAB_ID + '-' + (++_promptSeq)) : null;
      if (msg.type === 'message') {
        msg = Object.assign({}, msg, { client_echoed: !!willEcho });
        if (promptId) msg.prompt_id = promptId;
      }
      ws.send(JSON.stringify(msg));
      if (willEcho) {
        // `local`: typed here, just now -- the one user message that may pull
        // the view to the bottom (see Chat._addUserMessage).
        Chat.handleMessage({ type: 'user_message', content: msg.text, local: true });
        // Watchdog: a prompt must reach a state that *explains* it within a few
        // seconds — running, or visibly parked in the pending queue.  See
        // _armPromptWatchdog for why "any reply arrived" is not that state.
        _armPromptWatchdog(promptId);
      }
    } else if (msg.type === 'message') {
      // Socket is down — don't drop the user's prompt.  Queue it and flush
      // once a hub answers on a socket (hubAnswered → _flushPending), and kick
      // a fresh reconnect in case auto-reconnect had latched off.
      _pendingSends.push(msg);
      Chat.handleMessage({
        type: 'system_msg',
        subtype: 'info',
        data: { message: 'Not connected \u2014 queued; will send on reconnect: '
                         + msg.text },
      });
      reconnect();
    } else {
      // Non-prompt control messages (interrupt, permission_response) are stale
      // after a drop, so there's nothing useful to queue — just report.
      Chat.handleMessage({
        type: 'system_msg',
        subtype: 'error',
        data: { message: 'Not connected to server.' }
      });
    }
  }

  // Flush prompts queued while disconnected, in order.  Re-runs them through
  // send() so the normal optimistic-echo / watchdog logic applies once.
  function _flushPending() {
    if (!_pendingSends.length) return;
    const queued = _pendingSends.slice();
    _pendingSends = [];
    for (const m of queued) send(m);
  }

  // Re-establish the browser\u2194server WebSocket on demand (e.g. from /connect).
  // If the socket is alive this is a *server-side* SDK-bridge reconnect, so
  // forward the command as usual.  If it's down \u2014 possibly latched off after
  // auto-reconnect gave up \u2014 clear the latch and rebuild the socket so the
  // user isn't stuck needing a manual page reload.
  function reconnect() {
    if (ws && ws.readyState === WebSocket.OPEN) {
      send({ type: 'message', text: '/connect' });
      return;
    }
    _serverShutdown = false;
    _retriesExhausted = false;
    reconnectAttempt = 0;
    reconnectDelay = 1000;
    if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
    // A socket already handshaking will flush the queue once the hub answers
    // on it, so a fresh one is left to finish: a second would orphan it.  One
    // handshaking for HANDSHAKE_STUCK_MS is replaced instead -- on a network
    // that drops connection attempts it may never finish.  Its close event
    // arrives once the new socket has replaced it, so it is not the tab's
    // (`own`).
    if (ws && ws.readyState === WebSocket.CONNECTING) {
      if (!_handshakeStuck) return;
      ws.close();
    }
    Status.update({ busy_label: 'reconnecting', busy_class: 'reconnecting', connection: true });
    _connect();
  }

  /* The lobby band's Retry.  An open socket is the hub on its way to
   * answering, so there is nothing to retry -- and reconnect() would take it
   * for /connect, restarting the session's CLI. */
  function retryNow() {
    if (ws && ws.readyState === WebSocket.OPEN) return;
    reconnect();
  }

  /* Reconnect the moment the window is shown, rather than on the backoff's
   * schedule.
   *
   * A hidden window is the worst possible place to run a retry budget.  Its
   * setTimeout is clamped to one second, then to one *minute* once Chrome's
   * intensive throttling starts five minutes in, so the 20-attempt budget that
   * spans ~7.5 minutes while visible can burn down over ~20 minutes of throttled
   * ticks with nobody watching -- and then latch off permanently.  A laptop
   * suspend/resume drops the socket almost by definition, and it happens while
   * hidden almost by definition, so this is the common case and not an exotic
   * one.  The user comes back to a dead transcript that will never refill, which
   * looks exactly like "the window isn't updated while it's not in focus".
   *
   * So: on becoming visible with a socket that is not up, reconnect now.  This
   * also short-circuits an ordinary backoff that still has up to 30s to run --
   * the user is here, waiting out a timer helps nobody.
   *
   * The one thing it must not do is overrule the *server*.  A server_shutdown
   * means the server deliberately went away and reconnecting would just fail
   * noisily; a server_restart means Lobby is already polling and will reload the
   * page itself, so opening a socket underneath it would race that.  Both latch
   * _serverShutdown.  Only _retriesExhausted -- our own patience running out --
   * is ours to reverse.
   *
   * An OPEN socket returns early because reconnect() treats that case as a
   * *server-side* SDK-bridge reconnect and sends /connect; firing that on every
   * tab focus would be a command the user never typed.  A CONNECTING socket
   * needs no check here -- reconnect() already refuses to open a second one.
   */
  /* Tell the hub whether this tab is in the background.  A background tab is
   * the only kind Chrome discards or freezes, so if its socket then dies
   * without a close the hub knows the browser put it to sleep -- and does not
   * idle out its session as if its viewer had left (server._note_how_it_ended).
   */
  function _sendVisibility() {
    if (!_hubHears.includes('visibility')) return;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    try {
      ws.send(JSON.stringify({ type: 'visibility', hidden: !!document.hidden }));
    } catch (e) { /* the socket is going; the next one will say */ }
  }

  /* Tell the hub this tab is really going: closed, reloaded or navigated
   * away.  Only then may it idle out the session.  Any other way a socket
   * ends -- Chrome freezing or discarding the tab, the machine sleeping, the
   * network dropping -- is a tab asleep, not a viewer gone
   * (server._note_how_it_ended).  Reported 2026-09-28: "i never closed my
   * 'Good Photons' tab", and its session was idled out. */
  function _sayLeaving() {
    if (!_hubHears.includes('leaving')) return;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    try {
      ws.send(JSON.stringify({ type: 'leaving' }));
    } catch (e) { /* going anyway */ }
  }

  function _onVisibilityChange() {
    _sendVisibility();
    if (document.hidden) { _hiddenAt = Date.now(); return; }
    if (ws && ws.readyState === WebSocket.OPEN) return;
    if (_serverShutdown && !_retriesExhausted) return;
    reconnect();
  }

  /* Watch one specific prompt until the session reaches a state that explains it.
   *
   * This used to be a plain timer cleared by *any* inbound message, on the
   * theory that traffic proves the server is handling the prompt.  It doesn't.
   * The server pushes a forced status snapshot every 30s
   * (`_STATUS_HEARTBEAT_SECONDS`) whether or not anything changed, plus panel
   * updates, bells and background-task notices — so a backend that had stopped
   * processing prompts entirely kept re-disarming the very watchdog meant to
   * notice that.  When a session's worker task was silently cancelled (see
   * resolved-issues.md), the tab sat on "idle" indefinitely and never once
   * complained.
   *
   * So the check is now correlated and outcome-based.  The server acks the
   * prompt by id with where it landed, and at the deadline we ask what that
   * disposition implies:
   *
   *   no ack            → the server never took it.  Half-open socket or dead
   *                       server; close and reconnect (the old behaviour, now
   *                       reached only when it's actually true).
   *   'queued'          → parked behind a running turn, visible in the pending
   *                       panel.  Benign.
   *   'immediate'       → answered inline.  Done.
   *   'rejected'        → the server said no.  It already explained why.
   *   'enqueued' + busy → the worker picked it up.  Working as intended.
   *   'enqueued' + connecting
   *                     → the session's CLI is (re)connecting before it can
   *                       run it, which the bar shows as "connecting (Ns)".  A
   *                       slow start is not a wedge: the deadline starts again
   *                       once the connect is over.  A connect that fails says
   *                       so itself, and one cannot hang: it has a budget.
   *   'enqueued' + idle → the failure this exists for: the server accepted the
   *                       prompt for immediate execution and the session never
   *                       started.  Reconnecting won't help (the server is
   *                       fine, the session isn't), so say so plainly instead.
   *
   * "busy" and "connecting" are the status's own facts (`busy`, `connecting`),
   * not read off the state the bar shows (`busy_class`): there "rate limited"
   * outranks "working" and "connecting", so a turn run under a usage limit
   * would read as idle, and its prompt be called wedged while it ran.
   */
  function _armPromptWatchdog(promptId) {
    _clearPromptWatchdog();
    _watchedPrompt = { id: promptId, disposition: null, started: false,
                       waitingForConnect: false, afterConnect: false };
    _promptWatchdog = setTimeout(_promptDeadline, PROMPT_WATCHDOG_MS);
  }

  /* The watched prompt's deadline: is what the session did consistent with
   * where the prompt landed?  See _armPromptWatchdog. */
  function _promptDeadline() {
    _promptWatchdog = null;
    const watched = _watchedPrompt;
    _watchedPrompt = null;
    if (!watched || _serverShutdown) return;   // nothing, or already handled
    const disposition = watched.disposition;
    const started = watched.started || _turnRunning;

    if (disposition === 'queued' || disposition === 'immediate'
        || disposition === 'rejected') return;

    if (disposition === 'enqueued') {
      if (started) return;                      // the turn ran
      if (_isConnecting) {                      // a slow start: wait it out
        watched.waitingForConnect = true;
        _watchedPrompt = watched;
        return;
      }
      if (watched.afterConnect) {
        // The connect it waited on is over and the turn has not started: it
        // failed, and said so itself, or it came up without running the
        // prompt.  Neither is the worker's to answer for.
        Chat.handleMessage({
          type: 'system_msg',
          subtype: 'error',
          data: { message:
            'The server accepted your prompt, but this session has not started '
            + 'it since its connect ended. If the connect failed, its message '
            + 'says why; try /connect.' },
        });
        return;
      }
      Chat.handleMessage({
        type: 'system_msg',
        subtype: 'error',
        data: { message:
          'The server accepted your prompt but this session never started '
          + 'running it \u2014 its worker may be wedged. Try /connect, or '
          + '\u2630 Sessions \u2192 \u21bb Restart server.' },
      });
      return;
    }

    // No ack at all.  A turn that visibly ran still proves the server heard
    // us, which covers a tab talking to a pre-ack backend (version skew is a
    // recurring reality here — see known-issues.md).
    if (started || _isBusy) return;
    Chat.handleMessage({
      type: 'system_msg',
      subtype: 'error',
      data: { message:
        'No response from the server \u2014 it may have stopped. '
        + 'Reconnecting\u2026' },
    });
    // Force the socket to notice it's dead: closing triggers onclose, which
    // flips the status bar to "reconnecting" and drives the reconnect loop.
    // If the server is actually alive, the reconnect re-attaches cleanly.
    try { if (ws) ws.close(); } catch (e) {}
  }

  /* A status update, for the watched prompt: a turn running is its start, and
   * a connect it was waiting on that is over gives the turn the usual time. */
  function _watchStatus() {
    const watched = _watchedPrompt;
    if (!watched) return;
    if (_turnRunning) watched.started = true;
    if (watched.waitingForConnect && !_isConnecting) {
      watched.waitingForConnect = false;
      watched.afterConnect = true;
      _promptWatchdog = setTimeout(_promptDeadline, PROMPT_WATCHDOG_MS);
    }
  }

  function _clearPromptWatchdog() {
    if (_promptWatchdog) { clearTimeout(_promptWatchdog); _promptWatchdog = null; }
    _watchedPrompt = null;
  }

  // --- Message dispatch ---

  function _dispatch(msg) {
    const type = msg.type;

    // How far into its session's stream this tab has got (see _stream).  Not
    // from `attached`: its seq is where the stream stands, not a message this
    // tab has shown -- the attached handler below decides what it means.
    // A numbered message at or before that point has been drawn already, so
    // it is dropped: the stream is numbered once, by the hub, and a number
    // seen twice is one message delivered twice.  That is what two sockets on
    // one session did (see _connect), and this keeps any route to it from
    // drawing anything twice.
    if (type !== 'attached' && typeof msg.seq === 'number' && _stream) {
      if (msg.seq <= _stream.seq) return;
      _stream.seq = msg.seq;
    }
    // A broadcast this tab drew itself (its own prompt's echo): only the
    // position moves.
    if (type === 'seq') return;

    // The server telling us where the prompt we're watching landed.  This does
    // *not* disarm the watchdog — it decides what the watchdog will check for.
    // Only the id we're actually waiting on counts, so a late ack for a prompt
    // that has already been resolved can't vouch for the current one.
    if (type === 'prompt_ack') {
      if (_watchedPrompt && _watchedPrompt.id === msg.prompt_id) {
        _watchedPrompt.disposition = msg.disposition || null;
      }
      return;
    }

    // Lobby: the server's list of running + recent sessions.
    if (type === 'session_list') {
      Lobby.render(msg);
      return;
    }

    // Lobby: a visible banner (e.g. "this tab's session is no longer running").
    // Forces the lobby open so the message isn't hidden behind the chat.
    if (type === 'lobby_notice') {
      Lobby.showNotice(msg.message || '');
      return;
    }

    // Lobby: the session this tab tried to open is already live in another hub
    // window (opening it here would fork a duplicate).  Offer to go there.
    if (type === 'session_elsewhere') {
      // Async now (it probes whether the other hub is reachable before
      // offering to navigate). Fire-and-forget, but never as an
      // unhandled rejection.
      Promise.resolve(Lobby.onSessionElsewhere(msg)).catch(() => {});
      return;
    }

    // Lobby: the session this tab was viewing has been closed (its × was
    // pressed here or in another tab).  Drop the ?rid= from the URL first —
    // it now names a session that no longer exists, so a refresh would land
    // in the lobby with a confusing "the server was restarted" banner instead
    // of simply showing the session list.
    if (type === 'session_closed') {
      try {
        const u = new URL(location.href);
        u.searchParams.delete('rid');
        history.replaceState(null, '', u.toString());
      } catch (_) {}
      Lobby.onSessionClosed(msg.rid || '', msg.message || '');
      return;
    }

    // Lobby: this tab is now attached to (viewing) a specific session.
    // Clears any leftover chat before the fresh history/status arrives.
    if (type === 'attached') {
      // Update the URL to ?rid=<rid> so a refresh re-attaches directly
      // (instead of re-opening, which would fork the session).
      const s = msg.session || {};
      // Where in this session's stream the tab now stands.  A hub that does
      // not number its stream sends no epoch, and the tab then reloads on
      // reconnect as it always did.
      // A resumed attach keeps the position the tab resumed *from*: the
      // replay that follows moves it on message by message, so a socket that
      // drops again mid-replay resumes from what was actually shown.
      const resumedHere = msg.resumed && _stream && _stream.rid === s.rid
                          && _stream.epoch === msg.epoch;
      if (!resumedHere) {
        _stream = (s.rid && msg.epoch)
          ? { rid: s.rid, epoch: msg.epoch, seq: msg.seq || 0 }
          : null;
        // A prompt still watched was sent to the session this socket showed
        // before: this one's status says nothing about it.  Not on a
        // socket's first attach, whose watch is for what it has just sent
        // -- the prompts typed while it was down (_flushPending).
        if (_socketAttached) _clearPromptWatchdog();
        // What the background agents of the session shown before said: this
        // session's come next, from a hub that keeps them.
        Panels.agentTexts({});
      }
      _socketAttached = true;
      // A resumed attach is followed by everything this tab missed, back to
      // back, up to the hub's position now (msg.seq).  Drawn a message at a
      // time, a long backlog takes seconds, repainting all the way, so
      // chat.js holds it and draws it in one go when the last of it is in
      // (onmessage), the socket goes (_connect, onclose), or the timer runs
      // out.  The hub resumes only a socket's first attach, so no catch-up is
      // under way here already.
      if (resumedHere && msg.seq > _stream.seq) {
        _catchUpTo = msg.seq;
        Chat.beginCatchUp();
        _catchUpTimer = setTimeout(_endCatchUp, CATCH_UP_MAX_MS);
      }
      // What this hub understands; then where this tab stands now -- it may
      // be attaching in the background.
      _hubHears = Array.isArray(msg.hears) ? msg.hears : [];
      Panels.hubHears(_hubHears);
      _sendVisibility();
      if (s.rid) {
        try {
          const u = new URL(location.href);
          _dropLaunchParams(u);
          u.searchParams.set('rid', s.rid);
          history.replaceState(null, '', u.toString());
        } catch (_) {}
      }
      Lobby.onAttached(msg.session);
      // Ctrl+Up's history is the session's: another runtime, or another
      // session in this one (/resume, /cwd), another history.
      Commands.setRuntime(s.rid || null, { sessionId: s.session_id || null });
      // A /move that finished lands here (server re-attached this socket to
      // the copied session's runtime) — close the move overlay.
      if (typeof Move !== 'undefined') Move.close();
      return;
    }

    // /move: account list for the picker overlay.
    if (type === 'move_accounts') {
      if (typeof Move !== 'undefined') Move.renderAccounts(msg);
      return;
    }

    // /switch: the copy/move failed — show it in the overlay.
    if (type === 'move_error') {
      if (typeof Move !== 'undefined') Move.error(msg);
      return;
    }

    // /move: server accepted the copy; `attached` will follow and close the
    // overlay.  The conversation goes on in the copy, and so does Ctrl+Up's
    // history: this tab's, kept under the copy's id when it comes.
    if (type === 'move_done') {
      Commands.setRuntime(msg.rid || null, { carry: true });
      return;
    }

    // Status updates go to the status bar + panels.
    if (type === 'status_update') {
      // A hub that said it is shutting down has nothing more to say about
      // what is running.  Its status ticker goes on until the process exits,
      // and an update from it put "working" back on the bar for good: the
      // socket closes next, and nothing after that touches the bar.
      // Reported 2026-09-29.  /connect clears the latch for the next hub.
      if (_serverShutdown) return;
      if (msg.status) {
        Status.update(msg.status);
        // Track busy state for queue routing and input styling, by the rule
        // the hub routes a prompt by -- a turn running (compacting is inside
        // one) or a connect in flight queues it -- and from its own facts,
        // not the state the bar shows: "rate limited" outranks "working".
        // A hub that does not send them -- one started before this page's
        // code, which the hub serves from disk -- is read by its label.
        const s = msg.status;
        _turnRunning = ('busy' in s) ? !!s.busy
          : s.busy_class === 'working' || s.busy_class === 'compacting';
        _isConnecting = ('connecting' in s) ? !!s.connecting
          : s.busy_class === 'connecting';
        _isBusy = _turnRunning || _isConnecting;
        // A short turn can start *and finish* inside the watchdog window, so
        // "is busy at the deadline" would wrongly accuse a session that did
        // exactly what it was asked.  What the watchdog actually needs to know
        // is whether the prompt was ever picked up, so latch the transition.
        _watchStatus();
        Commands.setBusy(_isBusy);
        Panels.setBusy(_isBusy);
      }
      if (msg.panels) {
        Panels.update(msg.panels);
      }
      return;
    }

    // What the hub says of a restart (server._restart_hint), above the status
    // bar: sent with every attach and whenever it changes, the same for every
    // session, so a switch to another keeps it.  A hub that said it is going
    // has nothing more to say, as for status_update.
    if (type === 'restart_hint') {
      if (!_serverShutdown) Status.restart(msg.hint);
      return;
    }

    // Panel updates (standalone).
    if (type === 'panel_update') {
      Panels.update(msg.panels || msg);
      return;
    }

    // What background agents say, for their rows of the background panel:
    // all the hub kept, on attaching, then each new text as it is said.
    if (type === 'bg_agent_texts') {
      Panels.agentTexts(msg.agents || {});
      return;
    }
    if (type === 'bg_agent_text') {
      Panels.agentText(msg);
      return;
    }
    // A finished agent's row the user dismissed, here or in another tab.
    if (type === 'bg_agent_dismissed') {
      Panels.agentDismissed(msg);
      return;
    }

    // Queue update (pending prompts changed).
    if (type === 'queue_update') {
      Panels.updateQueue(msg.queue || []);
      return;
    }

    // Completion list.
    if (type === 'completion_list') {
      Commands.setCommands(msg.commands || []);
      return;
    }

    // Permission request — show a dialog.
    if (type === 'permission_request') {
      _showPermissionDialog(msg);
      return;
    }

    // The hub asks before doing what this page's address asked -- open or
    // start a session -- when the link was not built by its own page: a
    // link on any web page could have asked (server._ask_first).  Yes sends
    // it again, confirmed; no leaves the address without it.
    if (type === 'link_confirm') {
      _askAboutLink(msg);
      return;
    }

    // Server-initiated page navigation (e.g. /resume opening the picker).
    if (type === 'navigate') {
      // On purpose: no "leave site?" for it (leave_guard.js).
      if (typeof LeaveGuard !== 'undefined') LeaveGuard.leavingOnPurpose();
      window.location.href = msg.url;
      return;
    }

    // Server is restarting — show a "restarting…" splash and reload once the
    // fresh process is serving (rather than treating it as a hard shutdown).
    if (type === 'server_restart') {
      if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
      _serverShutdown = true;  // suppress the normal auto-reconnect
      Lobby.showReloadingAndPoll();
      return;
    }

    // Server is shutting down — show permanent status and stop reconnecting.
    if (type === 'server_shutdown') {
      _stopReconnecting('server stopped', msg.reason || 'Server shut down.',
                        { state: 'stopped' }, 'info');
      return;
    }

    // Everything else → chat rendering.
    Chat.handleMessage(msg);
  }

  // --- Permission dialog ---

  function _showPermissionDialog(msg) {
    const toolName = msg.tool_name || 'Unknown tool';
    const toolInput = msg.tool_input || {};

    const body = document.getElementById('modal-body');
    const title = document.getElementById('modal-title');
    title.textContent = `Permission: ${toolName}`;

    let inputHtml = '';
    if (toolName === 'Bash') {
      inputHtml = `<div style="margin-bottom:8px;"><strong>Command:</strong></div>
                   <pre style="background:#0a0a1a; padding:8px; border-radius:4px; margin-bottom:12px;">${_esc(toolInput.command || '')}</pre>`;
    } else {
      inputHtml = `<pre style="background:#0a0a1a; padding:8px; border-radius:4px; margin-bottom:12px;">${_esc(JSON.stringify(toolInput, null, 2))}</pre>`;
    }

    body.innerHTML = `
      <div style="margin-bottom:12px;">
        <strong>${_esc(toolName)}</strong> wants to execute:
      </div>
      ${inputHtml}
      <div style="display:flex; gap:12px; margin-top:16px;">
        <button id="perm-allow" style="flex:1; padding:8px 16px; background:var(--green-dim); color:#fff; border:none; border-radius:4px; cursor:pointer; font-size:14px;">Allow</button>
        <button id="perm-deny" style="flex:1; padding:8px 16px; background:var(--red-dim); color:#fff; border:none; border-radius:4px; cursor:pointer; font-size:14px;">Deny</button>
      </div>`;

    document.getElementById('perm-allow').addEventListener('click', () => {
      send({ type: 'permission_response', allow: true });
      closeModal();
    });
    document.getElementById('perm-deny').addEventListener('click', () => {
      send({ type: 'permission_response', allow: false });
      closeModal();
    });

    document.getElementById('detail-modal').classList.remove('hidden');
  }

  // The hub's question about what this page's address asked (link_confirm):
  // in the page, not window.confirm, which a browser may answer no to unseen
  // in a background tab, and in a modal of its own (index.html #link-modal),
  // which no other dialog replaces or closes.  Yes sends the request again,
  // confirmed -- at once, or, the socket being down, when the hub next
  // answers, a reconnect being asked for; no, or closing the question,
  // leaves the address without it and shows the lobby.
  let _linkQuestion = null;      // the request the open question is about
  let _linkAnswer = null;        // a yes waiting for a socket

  function _askAboutLink(msg) {
    _linkQuestion = Object.assign({}, msg.request || {});
    document.getElementById('link-question').textContent =
      msg.message || 'This page’s address asks the hub to open a session.';
    document.getElementById('link-modal').classList.remove('hidden');
  }

  function _answerLink(yes) {
    const request = _linkQuestion;
    if (!request) return;
    _linkQuestion = null;
    document.getElementById('link-modal').classList.add('hidden');
    if (yes) {
      request.confirmed = true;
      if (ws && ws.readyState === WebSocket.OPEN) {
        send(request);
      } else {
        _linkAnswer = request;
        reconnect();
      }
      return;
    }
    try {
      const u = new URL(location.href);
      _dropLaunchParams(u);
      history.replaceState(null, '', u.toString());
    } catch (_) {}
    Lobby.showNotice('Nothing was opened: you said no to what this page’s '
                     + 'address asked.');
  }

  // --- Modal ---

  function openModal(title, content) {
    document.getElementById('modal-title').textContent = title;
    document.getElementById('modal-body').textContent = content;
    document.getElementById('detail-modal').classList.remove('hidden');
  }

  function closeModal() {
    document.getElementById('detail-modal').classList.add('hidden');
  }

  function _esc(s) {
    if (!s) return '';
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  // --- Boot ---

  document.addEventListener('DOMContentLoaded', init);

  return { send, reconnect, retryNow, openModal, closeModal };
})();
