# orchestrator2 — design

Living record of what orchestrator2 *is* and how it's put together. Update it in
the same change whenever a feature or the architecture moves.

Companion docs:

- `README.md` — user-facing: setup, CLI flags, slash commands, feature list.
- `known-issues.md` — what is still open: unsolved bugs and tech debt, each
  entry saying what its fix is blocked on.
- `resolved-issues.md` — the log of issues settled (fixed, repaired,
  removed, found not to be bugs, or kept by the user's decision), newest
  first; an entry moves there from `known-issues.md` once settled.
- `roadmap.md` / `multisession-plan.md` — forward-looking notes.

---

## 1. What it is

A web front-end for the Claude Agent SDK. A single Python server (Starlette +
uvicorn) drives the same bundled `claude` CLI that Claude Code uses — sharing
its session store, login and config dir — and exposes it in a browser: live
chat, streaming tool calls, side-by-side diffs, a status bar, tool/background
panels, and a session lobby.

It is a **multi-session hub**: one server process hosts many concurrent
sessions, and any number of browser tabs (local or on the LAN) can attach to
any of them.

Run with `python server.py` from the directory you want Claude to work in.
Everything is in-process — no database, no build step; the frontend is plain
ES modules served straight from `static/`.

---

## 2. Process & runtime model

```
                        ┌──────────────── server.py (Starlette/uvicorn) ─────────────┐
                        │                                                             │
  browser tab ══WS══════╪══▶ websocket_endpoint ──▶ _handle_ws_message                │
  browser tab ══WS══════╪══▶      │                    ├─▶ immediate cmd (sync)       │
  browser tab ══WS══════╪══▶      │                    ├─▶ lobby msg (attach/open/…)  │
                        │         │                    └─▶ enqueue → bridge           │
                        │         ▼                                                   │
                        │   ws_channel.ClientChannel  (one writer task per socket)    │
                        │         ▲                                                   │
                        │         │ broadcast / send_to / lobby_broadcast             │
                        │   ┌─────┴──────────────────────────────────────────┐        │
                        │   │ runtimes: dict[rid, SessionRuntime]            │        │
                        │   │   each: config · state · SDKBridge · clients   │        │
                        │   └─────┬──────────────────────────────────────────┘        │
                        └─────────┼───────────────────────────────────────────────────┘
                                  ▼
                          SDKBridge.worker_loop  ──▶ ClaudeSDKClient ──▶ `claude` CLI
```

Three layers, deliberately separated:

1. **Transport** (`server.py`, `ws_channel.py`) — HTTP routes, WebSocket
   lifecycle, auth, fan-out. Knows nothing about turns.
2. **Session** (`session_runtime.py`, `state.py`, `config.py`) — one live
   conversation's identity, configuration and mutable state.
3. **Agent** (`sdk_bridge.py`, `tool_manager.py`, `commands.py`) — the turn
   loop, SDK message handling, and command semantics.

### Key invariants

- **All fan-out is non-blocking.** Nothing on the event loop ever `await`s a
  socket write directly (see §5). A wedged client cannot stall a turn, the
  receive loop, or another tab.
- **Broadcast is per-runtime.** `rt.broadcast()` reaches only the tabs viewing
  that session. Cross-session leakage is a bug.
- **State lives on the server.** The browser is a renderer. A tab can be closed
  and reopened at any point and gets a full replay (`history`) plus a status
  snapshot; nothing is lost.
- **Immediate commands never touch the SDK, and never stall the loop.**
  `/help`, `/cls`, `/status` etc. are synchronous handlers, so they work
  mid-turn. The few that wait on I/O are marked `commands._off_loop`:
  `/login` and `/logout` run `claude auth`, and `/rename` can scan a whole
  transcript. `run_immediate_command` runs those in a worker thread, so the
  other sessions keep running meanwhile. They may read `state` but never
  write it. What they change comes back as the result's `state_writes`
  (each must name an attribute State has) and is made on the loop, and not
  at all if the session changed while they ran (a `/clear` or `/resume` from
  another tab). Title writes take turns per transcript, since two `/rename`s
  can now overlap; a rename queued before the session started is written in
  a thread too.
- **`/history` and `/export` read a whole transcript, so the hub runs them**
  (`server._handle_history`, `_handle_export`): in a thread, each in its turn
  among the large reads (`_transcript_read_slot`). `/history` is drawn the
  way an attach draws it (`_send_session_history`): "loading session…" before
  the read, so the tab holds what the session says meanwhile and draws it
  after the history, then a `history` with `replace`, which takes the place
  of the view and keeps what is held. Not cleared first, a view whose
  history cannot be read stays as it was. An attach that cannot read its
  history says so rather than leaving a blank chat.
- **The SDK connection is owned by the worker task.** `bridge.connect()`,
  `disconnect()` and `reconnect()` may only be called *from* `worker_loop`'s
  task. Anything else — a route handler, a timer, an `asyncio.create_task` —
  must push an event onto `bridge.event_queue` (`("connect", "")` for a
  reconnect) and let the worker do it. This is not style: the SDK's subprocess
  transport enters an anyio task group inside whoever calls `connect()` and
  cancels its scope inside whoever calls `disconnect()`, and anyio delivers that
  cancellation to the task that *entered* the scope. A disconnect from any other
  task therefore **kills the worker**, silently — the SDK's `suppress(Exception)`
  eats the "different task" `RuntimeError` and the reconnect reports success.
  `SDKBridge._warn_if_foreign_task()` logs a stack if this is ever violated, and
  `_spawn_worker()` restarts a worker cancelled with `stop_event` clear. See
  resolved-issues.md, "A silently-cancelled worker made a session ignore every
  prompt". The one exemption is `_shutdown()`, which disconnects only after it
  has joined the worker.

---

## 3. Files

| File | Role |
|---|---|
| `server.py` | Starlette app, routes, WebSocket endpoint, startup/shutdown lifespan, hub registry (`runtimes`), lobby protocol, `_send_initial_state`, restart/shutdown, session picker |
| `session_runtime.py` | `SessionRuntime` — one live session: `rid`, `config`, `state`, `bridge`, `clients`, `meta()` for the lobby, `broadcast()`, idle timer |
| `ws_channel.py` | Per-socket outbound queue + writer task; snapshot coalescing; `Outgoing`, a message encoded once for every tab; logs a message over `LARGE_MESSAGE_BYTES` |
| `loop_watchdog.py` | Logs a stall of the event loop of a second or more, with the loop thread's stack (§5). Stdlib only |
| `sdk_bridge.py` | `SDKBridge`: SDK connection, `worker_loop`, `_message_dispatcher`, turn management, the wakeup loop, the resume after a usage limit (§6h) |
| `limit_resume.py` | `--resume-after-limit` without the bridge (§6h): what stopped a session, read from its transcript; its last prompt; the resume prompt; and the on-disk schedule the hub reopens sessions from |
| `record_store.py` | `RecordStore`: one small JSON record per session, kept across hub restarts, read back only into its own slot, moved when the session's id changes; written and cleared through the record's lane (`file_replace.write_whole`, `remove`: in order, off the event loop), and an emptied record read as none. Under `wakeup_store` and `limit_resume` |
| `file_replace.py` | How the hub writes, removes and reads back the files it keeps whole, as Windows allows. **Writing:** every file kept whole -- a secret, a session record, the queue, background tasks, the title, rename-pin and integrity indexes, a record store's record, a copied transcript -- is written beside its place and renamed over it (`replace_retrying`; a temporary file of each write's own, `temp_beside`, removed if the write fails, `discard`: the pin, title and integrity files are every hub's of the user's, and until 2026-12-18 two writers at once shared one `.tmp`, one renaming the other's into place half-written. Its name is the file's, 8 random hex digits and `.tmp`, 13 characters more: a queue, background-task or schedule record is named for its session's whole working directory, and the 32 hex digits of a uuid4 it had at first made a deep directory's temporary file overrun the 260 characters of a path that the record itself fit -- Fable and Opus reviews of `e2e3bbc..5c68577`). The rename has POSIX semantics (`_rename`: `SetFileInformationByHandle` with `FileRenameInfoEx` and `FILE_RENAME_FLAG_POSIX_SEMANTICS`, the name sized in UTF-16 units with room for the NUL Windows reads it to, whatever `FileNameLength` says -- a character past the BMP, an emoji in the home folder's name, takes two units: sized by characters until the Opus and Fable reviews of `e2e3bbc..5c68577`, such a path was renamed onto a name read past the buffer, the file itself never updated, or refused; `os.replace` where the file system does not know it, FAT and some network shares, which answer `ERROR_INVALID_FUNCTION`, `_NOT_SUPPORTED` or `_INVALID_PARAMETER`), which only a handle that does not share deletion refuses -- one that does reads on in the old file. `os.replace` (`MoveFileExW`) is refused by any handle at all on the file it renames over, however it shares it (measured 2026-12-18, build 26300). The repair tool's rewrite of a transcript is the exception: renamed over it with `os.replace`'s own semantics (`replace_unless_open`), which on Windows any handle on the transcript refuses (elsewhere none does, and the tool's SAFETY note is all there is) -- a running CLI holds it open sharing deletion, as Node opens files, and a POSIX rename would pass it, the CLI appending on, unseen, to the file renamed away (until the Opus and Fable reviews of `e2e3bbc..5c68577` it did); the tool then says the rewrite was not put in place, as it does when the hub, reading the transcript, holds it. Its temporary file has a fixed name of the tool's own (`<id>.jsonl.repair.tmp`, `.relink.tmp`): one run at a time, and a rewrite a killed run left, as large as the transcript, is written over by the next rather than kept beside it. **Reading:** `open_retrying` opens sharing reading, writing *and deletion* (`open_shared`: `CreateFileW` through `_winapi`, `msvcrt.open_osfhandle`, then an ordinary file object; reading only), which `open()` never does, so no hub's read refuses another's rename or removal. Every read of a transcript opens through `open_shared` as well, not tried again -- a move sends the original to the Recycle Bin, a copy that cannot start is deleted, the repair tool renames a rewrite over one, and the hub reads transcripts at length meanwhile: `session`'s title, record, tail, cost, integrity and history scans, `copy_session`'s copy and count, `limit_resume.last_prompt_in`, a background agent's reply (`tool_manager`). Until 2026-12-18 every read was `open()`'s: another hub reading a record refused its rename and its removal, and a removal's refusal was swallowed -- a wakeup's record outlived its clear, a turn the next start ran again. Measured then, a reader and a writer renaming without pause: with `open()` and `os.replace`, a quarter of the reads and two thirds of the renames refused; with both changed, none. **Refusals that pass:** what is left -- a virus scanner, a hub of older code, holding a file as `open()` does -- lets go a moment later, and a rename, removal or read is tried again for about a second (`_retrying`), on Windows' held-open refusals alone (`held_open`: `ERROR_SHARING_VIOLATION`, or `ERROR_ACCESS_DENIED` unless the file named is a folder or read-only, which Windows refuses so for good -- Opus review: those cost the second too; elsewhere a refusal is for good; every call it waits out carries Windows' own error, where `open()`'s C runtime said `EACCES` alone), and only off an event loop: on a thread running one, once, since a wait would stall all the loop serves. **A rename under way:** while a rename over a file is under way the file is missing, under either semantics -- one read in about 80,000 under a writer renaming without pause, for up to 30 ms on a busy machine, the write's temporary file beside it until the rename is done (measured 2026-12-18; a writer's own look right after its rename never missed it). A read that misses with a temporary file written within ten seconds of now beside it -- either side of now, so that one left before the clock was set back is not taken for fresh until the clock catches up (`_replace_under_way`: `temp_beside`'s names, and older hubs', `<name>.tmp` for a record store's records, the queue, background tasks and copies, `<stem>.tmp` for the three indexes -- `.orchestrator2_renames.tmp`, which until the Opus review of `e2e3bbc..5c68577` was not looked for) takes it for the rename under way (`BeingReplaced`, an `OSError` that is not `FileNotFoundError`): waited out like a refusal, and raised at once on a loop, where a reader takes it for a file it cannot read -- the rename pins are not saved over (§8a) -- never for no file. With none beside it, it opens once more (the rename may have ended before the look), and a file not there is `FileNotFoundError` at once. Whose writes a folder's temporary files are is told by their names alone (`temporary_files` lists a folder's `*.tmp` once, `writes_of` picks a file's from them), so that a caller judging by age itself lists each folder once: the pruning of the title index, pins and integrity index (§8a), for which one of the last day counts, and a folder it cannot list keeps the file's entry. A reader takes a folder it cannot list for one with no rename under way. Each try of a rename stamps its temporary file as written as it begins (`_rename`: `SetFileTime` through the handle it renames by, opened with `FILE_WRITE_ATTRIBUTES` as well, which no sharing limits -- or, where an ACL or a share allows the rename and not that right, without it, the file renamed unstamped and that warned of once per folder: the stamp is the reader's safeguard, not the write, and until the Opus and Fable reviews of `61262e8..ee21575` such a file was refused for a second and the write lost; the reader asks the temporary file its time, `os.stat`, rather than taking the copy its folder's listing holds, which the file system may keep behind the file's own -- NTFS does for a write through a handle still open, until it closes, though a stamp showed in the listing at once, the handle still open, on C:, D: and through a loopback SMB share (measured 2026-12-20, build 26300); until the Opus and Fable reviews of `61262e8..ee21575` the listing's copy was taken, its freshness measured on NTFS alone), so the ten seconds count from the rename, which takes milliseconds, not from the write: a writer may come to its rename well after its write -- a virus scanner reading the file waited out, its thread late after each wait on a loaded machine, as the tries are counted, not timed -- and until 2026-12-20 a rename begun more than ten seconds after it left a reader that missed the file meanwhile to take it for none. Elsewhere a rename never leaves the file missing, and there is no stamp. Until 2026-12-18 such a read found no file: a record dropped, a table saved over with one entry. **Lanes:** a file the hub also removes -- a record store's record (a wakeup's, a usage-limit resume's), the queue, background tasks, a session record (moved: `forget_moved`; arrived: `note_copy`) -- is written and removed through a lane of its own (`write_whole`, `remove`): a thread of the file's own while it has work makes its writes and removals one at a time, in the order asked, each refusal waited out, so a removal is never overtaken by an earlier write nor overtakes a later one. Each is the file's whole or its removal, so the lane makes the last of those waiting for them all, and each ends with it, answered as it went (`_Lanes._make_all`): a file refused for a second a rename -- a virus scanner on each write -- is a second behind at most, where making each in turn (until the Fable review of `e2e3bbc..5c68577`) fell a second behind per write asked meanwhile, and a hub exiting with five seconds to drain left an older state than its last. The last removal among them is made first, though, for the ops up to it, and answered with what it found: made for by the write after it alone (until the Opus review of `5c68577..d27429f`), a removal was answered with that write's outcome, and a write that failed left the file as it was before the removal -- a record cleared, read back and acted on again. That ordering is what had kept these writes and clears on the event loop, tried once, until 2026-12-18 -- a refused clear lost there for good, a usage-limit resume's write lost to a restart -- and the one `session._off_the_loop` kept for a session's settings and compaction records (last asked wins), which is gone: those records are written through their lanes too. Off a loop, `write_whole` and `remove` return once done, raising what failed (`remove` says whether there was a file); on one, or on a lane's own thread, which would wait for itself, at once, a failure logged. What a lane is asked and has not made is what this hub reads (`open_retrying`: an in-memory file, or `FileNotFoundError` for a removal), so a read on the loop -- a re-key's, `/move`'s of the wakeup, a session's queue on open -- finds the file as it will be. A removal still refused after the lane's second empties the file in place instead (`_emptied`: a holder sharing writing, as `open()` does, allows that), which every reader of these files takes for none (an empty file is not JSON), and says so in the log; one that can be neither is logged as an error, taken for made by this hub until the file is written again (`_Lanes._unremoved`), and asked once more as the hub exits. The lanes' threads are daemons, so one stuck on a file that does not answer keeps no process from exiting; every hub exit waits for them, five seconds at most, after stopping every session's bridge (`server._stop_sessions_for_exit`, `_settle_files`, `file_replace.drain`: the lobby's Shut down, the auto-shutdown, a restart's old hub before its replacement reads the files, Ctrl+C), since `os._exit` ends them where they are and a record cleared and not yet removed is acted on again at the next start. The title, rename-pin and integrity indexes, which are never removed, are written through their lanes too (`flush_title_index`, `_save_rename_pins`, `_keep_integrity_entry`), each refusal waited out off the loop -- by hand until the Opus review of `e2e3bbc..5c68577`, three copies of the write-and-rename, a pin dropped on the loop tried once. Every reader of those files reads through `read_json` (`open_retrying`, then `json.load`: None for no file or one that holds no JSON, an emptied one among them; `OSError` for one there that cannot be read, which a reader that saves what it read must never take for none): a session record (`_load_session_record`), a record store's (`RecordStore.load`, `.records`), the queue and background tasks (`_load_scoped`, under `load_persisted_queue` and `load_persisted_bg_tasks`, which share it and their writer `_keep_scoped`), and the title, rename-pin and integrity indexes (`_read_title_index`, `_read_rename_pins`, `_read_integrity_index`), none of which is ever saved over a file there it could not read (§8a); a secret through `open_retrying` itself (`server._read_secret`, read before the loop starts), which alone tells a key missing while another hub renames a new one over it from none -- a look at the file first (`os.stat`) took that gap for none until the Fable review of `e2e3bbc..5c68577`, and the hub made a key of its own there that the other's rename then replaced. The hub reads a record store's records in a worker thread wherever only the session's own bridge could change them meanwhile: the wakeups and the usage-limit resumes at its start, a due resume's record read again before it reopens the session, the idle teardown's, and the check on open's (`_limit_on_open`). These reads stay on the loop, tried once: a re-key's (`RecordStore.rekey`), which reads what the loop asked of the record's lane; `/move`'s of the original's wakeup (`_move_carry`), a snapshot of the live session taken with its queue and background tasks; the queue's and background tasks' on a session's open, which the restart's hand-over orders (`_attach_queue_persistence`, `_report_lost_bg_tasks`); and a title index or rename pins first read there -- neither taken for an empty table and saved over for that (§8a). What still writes on the loop, tried once, without a lane: `/sign-out-all`, which says the new key was not kept. Tests: `tests/test_file_replace.py` (real handles where it says so: a reader of the hub's, one sharing as `open()` does, one sharing reading alone); a suite-wide guard waits for every test's lanes (`tests/conftest.py`, `_file_lanes_settled`). Stdlib only |
| `state.py` | `State` dataclass + `state_to_status_dict()` / `state_to_panels_dict()` serialisers, rate-limit helpers |
| `config.py` | `Config` dataclass, `parse_args()`, constants (`CONTINUE_PROMPT`, `MARKERS`, …) |
| `account.py` | Which Claude account (config dir) the hub and each CLI use: the hub's, adopted out of its environment at startup; where an account's files are; and what `CLAUDE_CONFIG_DIR` a child is given — none for the default ("Central-hub reuse": "A CLI on the default account runs with `CLAUDE_CONFIG_DIR` unset"). Stdlib only |
| `commands.py` | `classify(line)` → `(kind, payload)`, immediate-command dispatch, completions |
| `plan_usage.py` | `/usage`: fetches the account's plan limits from the usage endpoint (§6f), or says why a session billed to an API key has none (§6g) |
| `session.py` | Session discovery, JSONL parsing, `render_session_history`, titles, trim, export |
| `tool_manager.py` | Tool-use / tool-result rendering helpers, registries; what a finished background task's row shows of its output; what a background agent says, kept for its row; what of a tool's input and result a tab is sent, and what is kept for it to read (§7) |
| `text_store.py` | Texts a session keeps on disk and gives a tab only when it asks: a background agent's texts, and a tool's long result, input fields and a task's output (§7, "A tool's output is read when its block is opened"); and the images in a tool's result, as blobs |
| `result_images.py` | The images in a tool's result: which blocks they are, what each is (type, size, dimensions, from its bytes' header), and their bytes; only PNG, JPEG, GIF and WebP (§7, "Images in a tool's result are shown when its block is opened"). Stdlib only |
| `theme.py` | CSS-variable theme system, `load_theme()` |
| `auth.py` | Claude sign-in through the `claude auth` CLI: status, `/login`'s subscription or Console flow, and what its watcher compares to see it finish (§6g). The LAN-vs-external classification and the external password are in `server.py` (§9) |
| `proc_guard.py` | Job object tying `claude.exe` children to the server's lifetime; duplicate-session detection |
| `copy_session.py` | Account/session discovery + the JSONL copy-and-rewrite. Imports nothing heavier than the stdlib on purpose — see §8 |
| `copy_session_tui.py` | The full-screen `textual` wizards (`--resume` / `--copy` picker, standalone copy wizard). The only module that needs `textual` |
| `static/` | Frontend ES modules — see §7 |
| `tests/` | Pytest suite (offline; no real SDK) |
| `tools/` | Diagnostics run by hand, not part of the suite: `measure_tab_cpu.py`, `probe_mutations.py`, `probe_animations.py`, `profile_idle_tab.py` (against a live hub; see §7 "An idle tab must cost nothing"), `probe_lobby_card.py` (renders the lobby's cards standalone and measures the title box — jsdom does no layout; §8), `probe_mobile_sidebar.py` (loads the real page at a phone viewport against a live hub and measures whether the panels are reachable; §8), `mutate.py` (the mutation sweep; §10), `starve.py` and `stress.py` (starving the tests of CPU on purpose -- a pytest plugin, and a runner that repeats tests under it and counts what fails -- to flush out the tests that pass only when given the CPU on time; §10, "Starving the tests on purpose"), `npm_install.py` (installs the JS suites' dependencies where `node_modules`' junction points; §10), `lowprio.py` (runs a heavy job -- the suite, a mutation sweep, a browser measurement, a review -- at idle CPU, very low I/O and very low memory priority, its whole process tree, on a machine busy with other work), `agents.py` (the old path to agent-comms' command line, `python -m agent_comms`; §9a). The Playwright ones need an interpreter with Playwright and its Chromium: `C:\python314` (§10, "The Playwright tools") |

---

## 4. Session lifecycle

### Startup

`server.py` lifespan → `parse_args()` → `init_state_from_config()` → seed
`state.session_id` from `find_most_recent_session_for_cwd()` → build
`_default_runtime` → `SDKBridge.start()` → `worker_loop` as a background task.

**`fastapi`/`uvicorn` are imported inside `main()`, not at module top**, so a
`--detach` parent — or a launch that only joins a hub — never pays the ~1.5 s to
import a stack it will not serve with. The cost of that is a
`ModuleNotFoundError` arriving hundreds of lines into startup with nothing in it
to say *which* interpreter lacked the package, which is the whole question when
a Windows Python and a WSL `python3` can both run this file.
`_require_dependencies()` closes that: it `find_spec`s every required
distribution (locating without importing, so the lazy imports stay lazy) and
reports all the missing ones at once, `sys.executable`, and the exact
`pip install -r requirements.txt` line to run: on stderr and through
`_report_launch_failure` (§10a), then exits 1. A package older than
`_MIN_VERSIONS` allows is refused the same way, with the upgrade of that one
package (`pip install --upgrade "<its requirements line>"`; `--upgrade -r`
would move every package to its newest release too): agent-comms comes from a
git tag, which pip counts as satisfied by any installed release, so a hub
updated by `git pull` alone would otherwise run against an older one and lose
its halts to errors logged at DEBUG. Releases compare with missing numbers read
as 0 (`_older_than`: `1.1` is `1.1.0`). It is called **after every path
that exits without serving and before the splash pre-server starts** — earlier
would reject hub joins that need none of those packages, later would leave a
splash listening on a bound socket with a traceback behind it. A ⟳ Restart
replacement (`--wait-port`), which joins no hub, checks as soon as its log is
set up, before the session search (which can span every directory and
account): what it lacks then stops it through `_stop_launch`, which tells
the old hub, and the old hub, still serving, calls the restart off saying
so (§9, "A restart never changes the port"). Until 2026-12-18 the old hub
handed the port over once the replacement had stayed alive ~3 s, and only a
check inside that window kept it up.

**The startup splash serves each connection by itself.** fastapi and uvicorn
take 1.5 s and more to import, so `main` first serves the port's socket, and
`[::1]`'s beside it, from a stdlib pre-server on a thread of its own
(`_serve_splash_until`), opens the browser there, and imports meanwhile. It
answers every path with a "starting…" page whose script polls `/api/ready`,
and every `/api/*` path with a 503 `{"ready": false}`, which a launch takes
for a hub still starting and asks again after, carrying a `--detach`
launch's proof to its challenge (`_splash_proof`, §10a). Each connection it
accepts is served on a thread of its own (`_answer_as_splash`), up to
`_SPLASH_CONNECTIONS` (32) live at once, the rest waiting in the backlog
until one of them ends; where no thread can be started (none left, or the
interpreter exiting) the connection is served on the accepting thread
rather than dropped. A connection's request head is read for up to `_SPLASH_WAIT`
(30 s), a wait over only once a read begun after it has found nothing
(`_splash_reads`, `_tries`: §9, "Every wait"), and up to `_SPLASH_HEAD_MAX`
(64 KiB, more than any client sends; a longer one is answered from what was
read), and only then answered, the answer sent under a wait of its own. One
that sends no whole head in that time -- a browser's speculative
preconnect, a launch's bare look whether anything listens (`_probe_hub`),
and a head no client of the hub's sends (bare-LF line ends, HTTP/0.9, a TLS
hello, which the hub's own parser refuses or waits on for ever) -- is closed
unanswered, and holds up no other meanwhile. Once it has answered, the
splash shuts its side and reads on until the client closes, again for up
to `_SPLASH_WAIT`: closed with something unread -- a body, a stale tab's
POST -- the connection would be reset, and a reset throws away the answer
the client has not read yet. At the hand-over `_serve_with_uvicorn` sets
the splash's stop event and joins its accepting thread, which ends within a
poll (0.25 s), its connections' threads all busy or not, and uvicorn serves
the same listening sockets; what arrives in between waits in the backlog.
A connection the splash had accepted is still its own to answer, on its own
thread, but a request read on it from then on is answered with a 307 to its
own path (one leading slash: `//host/...` would name another host), which
the client asks again on a connection of its own, and uvicorn answers. A
browser opens a spare connection ahead of need and keeps it idle; answered
by the splash, the real app's script or API call sent on it would get the
splash's page or its 503, and closed under it, a request on its way would
be reset. A `--detach` launch whose ask lands there asks again, and has its
proof from uvicorn (§10a). Until 2026-12-21 the splash served
one connection at a time, on its accepting thread, read each for a second
and then answered it as if asked for `/`, read or not, and closed it: a
client held up a second between connecting and sending -- a browser, or a
`--detach` launch asking for its proof, on the user's machine, often loaded
by other work -- sent its request to a closed socket, and the reset that
drew threw the answer away (a browser showed its "connection was reset"
page); a head over 4 KiB, a browser's cookies for localhost, was answered
half read and reset the same way (resolved-issues.md, "The startup splash
answers a request it has not read"). Tests: `tests/test_splash.py`;
mutation target `splash`.

### Central-hub reuse

A launch binds its port first (below, "A launch binds its port before it
looks"); only a port it finds held is asked `/api/whoami`. If a hub for the **same account
(`CLAUDE_CONFIG_DIR`) and port** is already up there, it POSTs `/api/session/launch`
instead of starting a second server. It prints the session's address,
`/?rid=<rid>`, and opens it in the browser if `--open` was given.
`--standalone` opts out. If 8420 is held by something that isn't such a hub, it
moves to a free port, or refuses to start when moving would strand whoever
reaches the hub by its port (below, "A busy port"). The hub must first prove it is the user's own,
holding the user's local token, or it is sent nothing; one that answers as a
hub and proves nothing stops the launch (§9, "A launch sends nothing to a hub
that has not proved it holds the token").

**A busy port: join, refuse, or move** (`_port_for_launch`, asked
2026-12-18). The user reaches the hub from the LAN, from outside through a
router's port forward and a firewall exception, and over Tailscale; a hub
on another port is one none of those can see or reach. `_bind_port` binds the
port asked and no other -- until 2026-12-18 it picked a free one itself when
the port was held, which is how a restart's replacement could end up on a
port nobody knew -- and raises `PortUnavailable`; each caller says what then.
A launch that starts a hub (not a restart's replacement nor a `--detach`
child, which serve the port they were started for and stop if it is held,
`main`) and finds its port held first waits up to `_JOIN_WAIT` for a hub of
the user's to come up there and joins it (one still in its splash at the
first look), unless `--standalone` or the browser picker -- and binds the
port again before each look, so that a holder that lets it go meanwhile (a
hub just stopped, still exiting) leaves it to this launch rather than have
it refused or moved off as held by nothing (Fable review), and with no
look at the port once it is free, which Windows takes a second over (below);
its last bind is one begun once the wait is over (`_tries`, §9, "Every
wait"), so a launch held up past it binds a port let go meanwhile. It waits only while
nothing has answered: a hub of the user's that answers and cannot open the
session -- it says why, `_launch_into_hub` -- is asked once, at the first
look or while waiting, and the launch goes on as below (it used to ask it
again every half-second for the whole wait, after printing that it started
"a separate server", which a launch that must keep its port then refused
to do); one of another path namespace likewise. A join that got no answer
at all -- the connection dropped, or timed out before the session was
sent, or what answered by then was no hub (`JoinUnanswered`): the hub
stopped, or restarting, as the launch asked it -- is no hub's refusal:
`_join_hub` says so (False), and the launch waits for the hub there,
joining it, as for one in its splash, and says no hub of the user's could
be joined if none answers by the end (Opus and Fable reviews of
`d6364fe..e2e3bbc`: from 2026-12-18 it was taken for one that could not
open the session, and a plain launch started a second hub beside it). Two
failures are not that. A session sent on the proved connection whose
answer did not come in 60 s (`_JOIN_ANSWER_S`; `_hub_urlopen` raises
`AnswerOverdue`, a `TimeoutError`): the hub has it and may open it yet, so
the launch stops (`LaunchRefused`, `_overdue_message`), pointing at the
hub's lobby, rather than ask again every half-second or start a server
beside it -- either could open the session twice, and a `--no-continue
--initial-prompt` launch's prompt with it. And an HTTP error of the
hub's, or an answer that is no JSON: the hub answered, as one that could
not open the session does -- said, and asked no more (both until the Opus
and Fable reviews of `e2e3bbc..5c68577` were `JoinUnanswered`, asked
again for half a minute). Not joined: a launch that must keep its
port (`_launch_keeps_its_port`) -- external access on, `--trust-tailscale`,
or `--port` given (`Config.port_given`: argparse's default is None, so
`--port 8420` typed is given; there is no environment variable for the port)
-- refuses to start, exit 1 through `_stop_launch`, naming what holds the port
(`_port_holder`: every process listening there, by name and pid from
`psutil.net_connections`, by pid alone when its name is not the user's to
read, "another user's program" where the system names none -- Linux to a
user not root -- or "a program the system would not name" where psutil may
not look, macOS; and where no program listens there at all -- the system
keeps the port for itself, a privileged one or one Windows reserved -- the
port is "busy, but no program could be found listening on it" (`_how_busy`),
and the refusal says to give another port rather than free it; it said "held
by nothing this launch can see listening there"). Held by a hub of the user's that could not open the
session, the refusal names it as "your hub there, which could not open
the session" and says to launch again once it can -- not, as it did, that
no hub of the user's could be joined and to free the port, which would be
stopping that hub and every session in it (Opus review); a plain launch
says the same as it moves. `--trust-tailscale` is not in the brief of 2026-12-18
(external access or `--port`), but its devices come by the port just the
same. Any other launch -- on this machine, opening the browser wherever it
serves -- starts on a port the system picks and says so, on the console and
in the `--log-file`, with what held its port -- and records where it went,
under the port it moved off (`session.save_moved_hub`, in the default
account's folder beside the local token, as a launch knows the port, not the
account). A later launch that finds the port held, no hub of the user's
on it, and may serve elsewhere itself (not one `_launch_keeps_its_port`
keeps) looks there first (`_join_moved_hub`, from `_port_for_launch`): it
joins the hub that moved if it proves itself the user's, waiting up to
`_JOIN_WAIT` while it may be starting (its splash answers as no hub yet, as
one on the port itself does). The record is forgotten (`forget_moved_hub`)
when nothing listens there, what does proves nothing (`LaunchRefused` from
`_probe_hub`, which does not stop the launch), or nothing has become a hub
by the wait's end; and a launch that moves in its turn records its own port
over it, but not over one of a hub that answered (it could not open that
launch's session). Nothing else is trusted of it, so nothing erases it as
the hub exits: a ⟳ Restart keeps the port, and a hub gone leaves a record
the next look forgets. A `--detach` launch does all
this itself before starting its child (§10a). **`--port 0`** is a port the
system picks: no port is busy and no hub is looked for, and the Config takes
the port given, which a restart and a `--detach` child are then handed; a
system with no port to give fails the launch at once (`PortUnavailable`,
uncaught as before), as nothing will come up on "port 0" to join or let go.
Tests: `tests/test_busy_port.py`; mutation targets `busy-port`,
`busy-port-config`.

**A launch binds its port before it looks** (`main`, 2026-12-18). The
look (`_probe_hub`) begins with a plain `connect` to `127.0.0.1`, timed
out at 1 s, to tell a port nothing listens on from one a hub's busy event
loop is slow to answer on. But Windows refuses a loopback connect to a
port nothing listens on only after retrying the SYN, about 2 s (measured
2.03 s, build 26300), so the look took its whole second on every launch
that found no hub -- every one that started a hub, the first of the day
among them. Now a launch that starts a hub binds its port first, as
`_bind_port` binds (`SO_EXCLUSIVEADDRUSE`, listening at once). Bound,
nothing holds the port, so there is no hub to join and nothing is looked
for: from `main()`'s start to serving, a launch on a free port took
~1010 ms and now under 1 ms (stood-in serving, the real bind and look,
measured once; `tests/test_busy_port.py` fails any look on a port the
launch bound, rather than time the launch -- a wall-clock bound failed
under a sweep at idle priority with nothing wrong, Fable review of
`e2e3bbc..5c68577`). The socket is kept and is the one
served -- or handed to a `--detach` launch's child -- never let go of for a
second bind another program could beat. Only a port found held is looked
at, joined, waited on, refused or moved off (`_port_for_launch`, which no
longer binds first itself). A bind fails only for something holding the
port: a server-side TIME_WAIT of a hub just gone does not make a
`SO_EXCLUSIVEADDRUSE` bind fail (checked on build 26300). Since the port
is held from that bind, it is held through everything the launch does
before serving -- the session check under its name, the dependency
pre-flight -- and a launch started meanwhile finds it held and waits for
this hub to come up, as for one in its splash (up to `_JOIN_WAIT`, then
refusing or moving as for any busy port). But not through the sign-in a
`--detach` launch waits for in its terminal (up to 5 min, when not signed
in), which minutes long would send such a launch elsewhere, or refuse it,
having waited for a hub that does not answer: a `--detach` launch signs in
before its bind (Fable review of `e2e3bbc..5c68577`; a launch signed in
costs a file's look, `auth.is_logged_in`). Not signed in, it first looks
for a hub on its port and joins one there, which signs the session in,
rather than wait minutes on a sign-in that hub would not need (the look's
second is nothing beside them; `_ensure_logged_in`'s `before_login`,
`_look_and_join`): signed in before its bind, until the Opus review of
`5c68577..d27429f`, it waited on the sign-in first. A hub found there that
could not open the session is not asked again. Any other launch signs in
after it, without blocking. A restart's
replacement and a `--detach` child neither bind early nor look. The
suite binds the default port nowhere, IPv4 or `[::1]`, not even to see
whether it is free (`tests/conftest.py`, `_no_bind_of_the_default_port`),
as a launch test that reached the real bind would take the developer's own
hub's port, or, with that hub up, be refused and go down the busy path
unseen. Mutation targets `busy-port`, `detach-identity`, `proxy-server`.

**The port is the hub's identity, which is how you get a second one.** Since
the probe targets `config.port`, `--standalone --port N` starts an independent
hub on N and any later `--port N` launch *joins it* rather than the default
hub on 8420 — so a second hub with several sessions in it needs no new
mechanism, just a port. (From inside that hub's lobby, **+ New session** with a
working directory does the same thing without touching the command line.)

**Accounts are shareable across a hub; path namespaces are not.** Reuse hands
over nothing but absolute paths — `cwd`, `config_dir`, the resume id's project
directory — so it is only sound between processes that resolve a path to the
same place. `_path_namespace()` names that: `win32`, `wsl:<distro>`, or the bare
platform. WSL2 shares `localhost` with Windows, so without the check a
`server.py` run inside WSL joins the *Windows* hub and posts it
`cwd=/mnt/d/mypage/inhahe.com`, which `Path.resolve()` does not reject but
anchors to the current drive — inventing `D:\mnt\d\mypage\inhahe.com`. WSL
distributions are separated for the same reason: they share `/mnt/d` but not
`/home`. `_probe_hub` declines a foreign-namespace hub and the launch starts its
own server; a hub that reports no `namespace` predates the check and is still
joined, so an upgrade doesn't split same-OS relaunches onto a second port.

**What a joining launch hands over is one list**, `_hub_launch_kwargs(cfg,
config_dir)`, used by both call sites that join a hub. A launch that joins
never builds a `Config` of its own, so any flag left out of that list is simply
dropped — which is how `--cli-path` went missing from both hand-written lists
while the hub's endpoint had accepted it all along, and `--agent-name` with it.
A test pins the list's keys to `_launch_into_hub`'s parameters. A launch that
lands on a session the hub already has open applies `--model`, `--effort`,
`--bell`, `--cli-path` (reconnecting, as the model does) and `--agent-name`
(live, §9a) to it, and queues its `--initial-prompt` there (§6, *A launch's
`--initial-prompt`*). `--cli-path` is made absolute at parse
time for the same hand-over: the hub would read a relative path against its own
directory. `--compact-at` and `--auto-compact`/`--no-compact` go over too, but
only when given (`Config.compact_at_given`, `auto_compact_given`): they set the
compaction of the session the launch opens or lands on, overriding a
`/autocompact` there, so one session can compact earlier than the others. A
session already open takes them on its state, where `/autocompact` puts them,
never on its `Config`, which for the hub's own session is the hub's. Like the
name, they are never inherited from the hub's launch: a session opened without
them gets its own model's default threshold with auto-compact off, which
leaves the CLI to compact at its own default.
`/move` carries them. A session's own settings -- a launch's or a
`/autocompact`'s -- live on its State (`_compact_at`, `_auto_compact`), over
its Config's defaults, and are kept by session id in
`<account>/orchestrator2/compaction/<id>.json` (`session.save_session_compaction`).
The first time a State is given an id, `_sync_session_settings` merges the two
(the State's winning) onto the State and into the record, off the event loop:
before the CLI that resumes the id starts (the bridge's `sync_settings` hook,
awaited in `connect`), or when a new CLI names a new session. The bridge reports
the id every turn, so it is once per id, not per turn; a merge that fails is
tried again at the next report, as until it is done nothing is kept. The
records are only read off the loop; back on it, the State takes what was kept
wherever it has nothing of its own -- so what was set while they were read
wins -- and the records are written from the State where they differ. After
that, a launch onto the session or `/autocompact` rewrites the record from the
State (`session.keep_own_compaction`, `keep_own_settings`) -- only once the
merge is done (`state.settings_merged_for`): written from a State that has not
taken what was kept yet, a record would lose it. So a
session reopened without its launch -- from the session list,
revived by a hub restart, after a reboot -- keeps them; a launch that gives
them overrides what was kept; a trim's or `/clear`'s new id carries them; and
⟳ Restart drops the launch's compaction flags when it resumes a session, whose
record speaks for it. The hub's own launch is its own session's: `/resume` and
`/cwd` in its tab put the next session on that session's record, else the
defaults. Ending a session's earlier compaction therefore takes `--no-compact`
(or `/autocompact off`), not just dropping the flags.

**A session's model, effort, thinking and bell set are kept the same way.**
Until 2026-12-16 they went back to the hub's `--model`, `--effort`,
`--no-thinking` and `--bell` whenever a session was reopened. Now what a
session is given for itself (`state.OWN_SETTINGS`; `State.given_settings`
names which, and `state.give_setting` gives one) -- by a launch that opens it
or lands on it (`_create_runtime`'s and `api_session_launch`'s `model`,
`effort`, `thinking`, `bell_on`; a launch that joins a hub hands over its
`--no-thinking` too, which until 2026-12-16 was dropped), by `/model`,
`/effort` and `/thinking` (`SDKBridge._take_setting`) and `/bell`
(`commands._cmd_bell`), or by its record -- is kept in
`<account>/orchestrator2/settings/<id>.json` (`session.save_session_settings`),
each only if given, as said: a model or a level, `auto` for none, which must
be kept as `auto` or the hub's would come back; `on` or `off` for thinking;
the bell's events (`config.bell_spec`, `none` for none, for the same reason).
The same merge reads and writes both records, so the order of what wins is
compaction's: what a launch gives the session, then what it kept, then the
hub's. What a session takes from the hub is not kept as its own: kept, the
hub's model of the day would stay the session's after the hub's changed. The
hub's own launch gives its session its `--model`, `--effort`, `--no-thinking`
and a `--bell` it was given (`Config.bell_on_given`) too
(`_launch_settings_to_state`), which are also the hub's defaults for every
session it opens later -- so a ⟳ Restart, which runs the launch's command
line again, cannot drop them as it drops the compaction flags; its
replacement (`--wait-port`) instead does not take them as the resumed
session's own, whose record speaks for it. A launch that joins a hub hands
over its `--bell` only when given, like `--compact-at`: until 2026-12-16 it
always handed over a set, the default when it had none, which went over the
`/bell` of a session open already. The bell set reaches the session at once
(it is read each time the bell might ring), so a launch onto an open session
that changes only it does not reconnect. `/move` and the reopen after a usage
limit carry it through the same path as the model (`state.session_settings`,
below), and the limit record no longer keeps it. A model the API refuses, or an
effort level the CLI does not know, is let go of for `auto`, given as the
session's own, so a reopen does not ask for it again -- not even when it was
the hub's (§6). The records are written through their lanes
(`file_replace.write_whole`, §3): off the event loop, one write at a time in
the order asked -- worker threads can run two out of order, and a `/model`
and an `/effort` a moment apart left the record without the effort (found by
this change's tests; `/autocompact` twice in quick succession had the same
race) -- and each file in a lane of its own, so a write that retries a
refused rename holds up no other session's. Until 2026-12-18
`session._off_the_loop` did this for these records alone.
Tests: `tests/test_settings_per_session.py`; mutation targets
`ownsettings-state`, `ownsettings-session`, `ownsettings-server`,
`ownsettings-bridge`, `ownsettings-cmd` (`/bell`), `ownsettings-config`.

**The CLI does the compacting; orchestrator2 only tells it where.** A session
with auto-compact on starts its CLI with `CLAUDE_CODE_AUTO_COMPACT_WINDOW` set
to the threshold plus 33k, the room the CLI keeps below its window: 20k for the
summary's output and a 13k buffer. Below 67k, the smallest window the CLI
accepts (100k) is too large, and `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` lowers the
threshold to the exact value (`config.compaction_env`, whose constants are
Claude Code 2.1.280's). A session with it off gets neither variable, and
`_make_options` removes them from the hub's own environment, as it does the
session name, so none is inherited from whatever started the hub. The CLI
counts the context from each API response, before every call, so it compacts
mid-turn too. A session with auto-compact on also overrides whatever turned the
CLI's own auto-compact off: `DISABLE_AUTO_COMPACT` and `DISABLE_COMPACT` are
set empty in its environment, and `autoCompactEnabled: true` is passed as a flag
setting (`--settings`), which outranks the user's, project's and local settings
files. Both were checked against the real CLI.

The CLI reads the variables only when it starts, so a change reaches it as a new
CLI. `_make_options` records what it gave the CLI (`state.cli_compaction`), and
`_compaction_changed` compares that with the session's own. A change comes from
`/autocompact`, a launch onto an open session, or a kept record merged in only
after the CLI started. The restart happens in exactly one place:
`_apply_compaction_before_turn`, called by `run_turn` just before sending its
prompt, once it has found the CLI free to send to (`_turn_may_send`: no
interrupt winding down, no ghost turn, not the CLI's word, nor the instant
after a turn's or a task's end), with nothing awaited since; then it asks
again (`_make_ready_to_send`). At most once a turn.

Every other moment risks killing a turn the CLI is starting by itself, before
that turn's first output shows it: a finished background task's notification
being delivered, a peer's message, the continuation after its own compaction.
Restarts tried at quiet points were found by review to do exactly that: at
`bg-all-done`, at the end of a turn, and at the end of a ghost turn. Even at the
start of our own turn, the restart waits for a later turn while the CLI says it
is `running`, in a turn that found a compaction-closed turn pending, which may
go on (`pending_compact_turn_end`), while a background task runs (whose notices it
would orphan), or while the transport is dead (the recovery's new CLI takes the
change anyway). Nothing is held between turns: each one compares the State with
the CLI again, so a change undone in between costs nothing. The cost is one CLI
start before the turn, once per change. `/autocompact` reports what the CLI
still has while a change waits (`commands._compaction_report`).

Until 2026-10-21 orchestrator2 compacted by itself, sending `/compact` between
turns when `state.context_tokens` passed the threshold. That count was the
`ResultMessage`'s usage, which the CLI sums over every API call of the turn.
It reached 110 million on a 1M-token model, so a session with
`--compact-at 300000` compacted every fourth turn, whatever its size.
`state.context_tokens` is now the input of the main thread's latest API call
(`state.call_context_tokens`, taken in `_message_dispatcher` from each
`AssistantMessage` without a `parent_tool_use_id`); the status bar and the
`--max-context-tokens` trim read it. A compaction's boundary empties it in the
dispatcher too, not where the boundary is rendered, because the dispatcher
sees messages in the order the CLI sent them, and the rendering can lag behind
the next call.

The trim (`session.trim_session`) forks the session's last turns into a new
transcript under a new id, which the CLI then resumes, and carries what the
session *is* with them, the last record of each as the CLI reads it: its
permission mode ahead of the kept turns, and its chosen name (`custom-title`)
after them, where a rename is appended -- without it the trimmed session
came up under an auto name, the one other sessions address it by
(`tests/test_trim_session.py`).

**The hub can refuse a launch** (`"refused": true` in its answer, raised as
`LaunchRefused` by `_launch_into_hub`), and that stops the launch with an
error (`_stop_launch`). This is unlike a hub that could not open the session,
after which the launch goes on as with any busy port (§4, "A busy port"):
a plain one starts a server of its own on another port, one that must keep
its port refuses. A refused launch
must not fall back, because its own server would do what was refused. The one
refusal so far is renaming a session the launch did not choose (§9a).

**Every launch logs what became of it in the `--log-file`**, through
`_file_log`, which writes to the file handlers alone because the console has
said so in words already. The cases are: joined the hub, and which session it
opened or already had open; failed, with the message `launch-error.log` gets
(`_report_launch_failure`; a failed dependency pre-flight is one); started a headless server, with its pid, or saw it
die while starting, with its last output; and fell back to a separate server.
A launch that argparse refuses has not set up its log yet, so `_file_log`
opens the `--log-file` on its command line for that one record. The hub logs
one line per `/api/session/launch`, giving what was asked (directory,
account, resume, name; never the prompt or a key) and what it did: opened the
session as a new runtime, found it already open, refused, or failed. Failures
include an exception, which `api_session_launch` catches around
`_session_launch`. Uncaught, a route's exception reaches only uvicorn's own
logger, which writes to a console that a headless hub does not have. Before
2026-10-21, a launch left only "log file opened" and "server shut down" in the
log. Four lanes refused before reaching the hub looked exactly like launches
that had worked, and the hub said nothing about a launch that landed on a
session already open.

**`--resume <title>` is resolved to a session id before anything keys on
it**, by `session.resolve_session_ref`: the whole title, ignoring case, of
exactly one session in the launch directory's project, in the launch's
account — the CLI's own rule (2.1.280 resolves `--resume` titles with
`{exact: true}` and refuses one several sessions carry). The hub's startup
path and `/api/session/launch` both call it; before 2026-09-24 only the
startup path resolved titles, and through a helper that fell back to a
*substring* match across every project. A launch that joined a running hub
passed the title through: the CLI resumed the right session, but the runtime
was seeded with the title as its session id until the first turn — no
transcript, "OS Lane" in the status bar, `/rename` looking for a session
called "OS Lane A" on disk — and the reuse check could never match the
runtime already open on it. At the hub, an unknown or ambiguous title is
handed through unchanged for the CLI to refuse; the connect loop reports
either, each in its own words.

**The launch settles `--resume` before it starts or joins anything**
(`_settle_launch_resume`, in `main()` after the terminal picker). Reported
2026-09-27. `py server.py --resume "OS F old 2"`, run from the orchestrator2
checkout, printed "Joined running orchestrator2 hub on port 8420 (session
s12)." The session was in the Slate OS directory, so the runtime could never
connect, and it said so only inside itself, in a tab never opened. The same
afternoon, three sessions were called "OS F". They were copies of one
transcript, two on the default account and one on account-c. The CLI's "two of
that name" meant the first two, and the user renamed the third. Now:

- A title that is one session's in the launch directory is that session.
- If several sessions there have it, the launch stops with an error that
  gives each one's id and when it was last active. It also names any session
  of that name elsewhere, which "is not one of those".
- If none there has it, every account's sessions are searched
  (`session.sessions_anywhere`: the lobby's scan, through the title index,
  0.5 s). If exactly one session has the title, the launch follows it to its
  directory and account, prints a note saying so, and pins the account. If
  several do, the launch's own account (given with `--config-dir` or
  `CLAUDE_CONFIG_DIR`, or the default) and then its directory, given or not,
  pick between them, each only when some match. The account first: a `--cwd`
  is often only where a launcher ran, and an account is chosen. Still
  several, the launch stops and lists them. None: it says which titles are
  like it, or what the directory has.
- An id is followed the same way. The terminal picker always did this ("resume
  is cwd-scoped").
- A session is followed whatever `--cwd` or account the launch was given. The
  CLI looks for a transcript only under the launch directory's project
  (`getProjectDir(getOriginalCwd())`), in its own account's tree, so those
  could only have refused it. Until 2026-10-21 they did, and a launcher that
  passes `--cwd` every time could not resume a session from another directory.
  The one exception: where a CLI started in the launch's directory would find
  the transcript anyway, the launch stays. A transcript copied there by hand
  still records the directory it came from.

The error goes to stderr, `launch-error.log` and the `--log-file`
(`_stop_launch`). A dialog also appears when the console is hidden, or when the
launch has `--open`, since no tab is coming. ⟳ Restart drops the launch's `--cwd` when it resumes a session. The new
process follows the session to its own directory anyway, and after `/cwd` or
`/resume` that `--cwd` can name a directory since deleted, which would stop
the new process first. `--detach` hands its child the
account the launch followed. In a session, `/resume <title>` that several
sessions share now says so, listing them, instead of "session not found".

**`/resume <id|title>` in a tab looks where `--resume` looks**
(`_handle_resume`, asked for 2026-10-21: "a command to resume a session from
any directory ... maybe also ... from any claude account"). It worked only in
the hub's own session, only on its account, and found a title only in that
session's directory; from any other tab it said "Use Sessions". Now it runs the
launch's resolver, `_settle_launch_resume(how="/resume")`, with the tab's
session's Config as a launch's, so an id is followed anywhere, a title is
found in the tab's directory and account first and then anywhere, the tab's
account and directory pick between several, and a title they do not settle
is answered with the list. The hub's own session, given one on
its own account, still switches in place (`_reconfigure`), stopping the one it
left. Any other tab, or a session on another account (a runtime runs on one
account for life), opens it as the session list does — or goes to it, when
it is open — and the session it was on carries on, to the idle timer: the
lobby's *open* and `/resume` share `_open_session`. Neither way resumes a
session another process holds (`_held_elsewhere` sends `session_elsewhere`),
which in place would stop the working session for one that can only park.
Where the session was found is said once the tab shows it: showing a session
begins by clearing the chat.

**`_create_runtime` refuses a working directory it cannot see**, raising
`NotADirectoryError` naming both the requested and resolved forms. It is the
single funnel for every way a session is born — the launch API and the lobby's
*open*/*new* — so it also covers a plain typo and the old-hub window above.
`/api/session/launch` turns that into `{"ok": false, "error": …}`, and the
launcher prints the reason before falling back to its own server.

**A session resumed from another directory runs there.** The CLI looks for a
session only in its own directory's project, and is started in the session's
`Config.cwd`. So `/resume <id>` in the primary tab (`_reconfigure`) and the
browser picker's choice (`/api/resume`) set that cwd to the directory the
session ran in (`find_session_cwd`), unless a directory was given with the
resume. Changing the hub process's directory alone left the CLI where it was.

**`--resume` with no session shows one picker, and Esc ends the launch.**
`main()` runs the terminal picker (`_run_launch_picker`, a `copy_session.py
--pick` process that answers in a file). A picker that was shown and left
without a choice answers `session_id: null`, with a `message` when it was not
the user's choice ("No sessions found in …"). Its window closed with X counts
the same: Windows ends the process with STATUS_CONTROL_C_EXIT
(`_CONSOLE_CLOSED`) before it can answer. The launch says the message
(`_tell_launch`) and ends with nothing started. It says it in its console and
the log, and in a dialog when the picker had a console of its own, which
closed with it: whenever the launch's own is not visible, hidden or absent,
the same test `_run_launch_picker` uses. A picker that could not run, or
crashed, writes nothing: Textual returns from a crash with a non-zero
`return_code` rather than raising, and `pick_session_for_launch` returns None
for it. The launch logs its exit code, since its traceback was in its own
window. Only then does the browser picker take over, and the launch says so.
The launch
sets `browser_picker`, its `--detach` child is given `--browser-picker`, and
`_launch_picker_mode` shows that child no terminal picker. Before, a cancelled
picker left the sentinel and went on. The detach child then ran the terminal
picker itself in a new console window, and after a second Esc waited in the
browser one, three pickers for one launch. With a hub already running, that
also left a picker-mode server on a port of its own, since a picker never
joins a hub. The restart replacement drops the marker. It shows its picker in
the tabs it takes over (`--wait-port`). A `--copy` whose copy failed says so
in the same way, then starts a new conversation as before.

**A hub waiting in its picker still opens other sessions.** Launches join it,
and their tabs ask for `/?rid=sN`. `index()` serves the chat page to every tab
in picker mode as at any other time, and the picker only at bare `/?resume`
(`_THE_PICKER`). A tab whose socket attaches to the hub's own session, the one
still to be picked, is sent there by `_send_initial_state` (`navigate`). That
covers every way of reaching it: the launch's `/?rid=default`, the lobby's
card, a phone attaching in place, and bare `/`, the address the hub prints,
whose socket a picking hub attaches to its own session rather than the lobby.
A joined session's tab is not sent: only the hub's own session is still to be
picked. Serving the picker to every page request
had a joined session open another picker instead of itself. Once a session is
picked (`/api/resume`), or switched to by an address's `?resume=` / `?cwd=`
(once its page has asked: `/api/switch`, §9), the tab goes to
`/?rid=default` (`_THE_HUBS_SESSION`), not to `/`, because a tab at `/`
lands in the lobby, a list of sessions that reads as another picker.
`/api/resume` answers with that address, and resumes outside picker mode too,
as `/api/switch` does for `?resume=<id>`. A session open in
another of the hub's sessions is gone to (`/?rid=sN`), as `/resume <id>` goes
to it. Picks are serialised (`_PICK_LOCK`): two tabs picking while the bridge
is still being built would both pass the picker-mode check and start it twice.
Both pickers list only
the launch's account (the hub's). `/api/sessions` names it for the browser
picker's heading, as the terminal picker's already did, and reads the session
files in a thread, since a hub waiting in its picker may be running other
sessions meanwhile.

**Every way of switching the hub's own session makes the same checks.**
`/resume <id>`, `/api/switch` (an address's `?resume=` and `?cwd=`) and the
picker all switch it through `_reconfigure`, so the checks are there, before
anything is torn down. The
session already shown is left running (`(True, None)`), not stopped
mid-turn and started again. A session open in another of this hub's
sessions, held by another process, or being deleted by a move
(`_why_not_resumable`) is refused, since any of those would put a second CLI
on one session file. `_handle_resume` still checks the first two itself, to
go to the session or to offer the window that holds it. A hub still in its
picker has no session shown, but may have others open, and is checked too.
Once switched, every tab viewing the hub's session is sent its new state, not
only the tab that asked: one left showing the old session would send its
prompts to the new one.

**A route's handler is a public `async def`, and `_route` refuses anything
else.** On 2026-10-21 a helper, `_with_launch_cwd`, was written between
`@_route("post", "/api/restart")` and `api_restart`. The decorator took the
helper, and POST `/api/restart` answered every request with a 422 for the
helper's missing arguments. The lobby then read only `ok: false` as a failure,
so it showed "restarting…", found the hub that never stopped answering, and
reloaded. ⟳ Restart restarted nothing for three weeks (resolved-issues.md).
`_check_handler` makes the mistake an import-time error, by refusing a handler
that is private (helpers are) or not async. The lobby now takes only `ok:
true` from a 2xx as a restart under way, so a bad route, an error status or a
500 page is reported instead.

**A session on another account is opened in that account by name, never
through the hub's environment.** The hub has no `CLAUDE_CONFIG_DIR` in its
environment at all (below); its own account is fixed at launch
(`account.hub_account`). Everything about a session takes
its config dir explicitly: `find_most_recent_session_for_cwd`,
`project_dir_for_cwd` (the context trim's too), `init_state_from_config`'s
account details and plan, and the files a session keeps, its queued prompts
and its record of background tasks, which live in its own account so they
follow it to whichever hub opens it. Pointing the environment at the session's
account for a moment instead would show any worker thread reading it then --
the sign-in watcher, a model-list fetch -- another account.

**A CLI on the default account runs with `CLAUDE_CONFIG_DIR` unset**
(`account.py`). The CLI reads the variable for two things: where an account's
files are (`$CLAUDE_CONFIG_DIR`, else `~/.claude`), and where its *global*
config is -- user-scope MCP servers, trusted projects, the account's details
-- which is `$CLAUDE_CONFIG_DIR/.claude.json` when the variable is set and
`~/.claude.json` when it is not (`getGlobalClaudeFile` in Claude Code's
`utils/env.ts`). So `~/.claude` named outright is the default account with a
second global config that a plain `claude` never sees. The SDK starts a CLI
with the hub's environment plus what the session adds, and cannot take a
variable away, so `main()` takes `CLAUDE_CONFIG_DIR` out of the hub's
environment at once (`account.adopt_from_environment`, `--config-dir`
winning) and puts the account in the primary session's Config. From then on:

- every lookup that means "the hub's account" asks `account.hub_account()` /
  `account.account_dir()`, not the environment;
- every CLI -- a session's (`SDKBridge._make_options`), a side question's
  (`btw.py`), a sign-in's (`auth._auth_env`) -- is given the variable only
  for an account that is not the default (`account.cli_config_dir`), so the
  default, by name or not, finds it unset;
- a process of ours that needs the account -- the `--resume` picker, the
  `--detach` child, the ⟳ Restart replacement -- is handed it
  (`account.child_env`) and adopts it in turn.

A launch joining a hub still sends its account by name, `~/.claude` for the
default, because the hub may run on another one; the name only becomes
"unset" where a CLI is started. Before `adopt_from_environment` runs -- a
tool, a test -- the environment is the account, as for the CLI.

**A launch given a relative account stops** (`adopt_from_environment` raises,
`main()` calls `_stop_launch`). The CLI reads a relative `CLAUDE_CONFIG_DIR`
against its own directory. Inside a project, `.claude` is then the project's
settings folder, which nearly every project has. On 2026-11-13 a shell with
`CLAUDE_CONFIG_DIR=.claude` launched from `forward raytracer`, and later from
`D:\visual studio projects`. Each launch made that folder a new, empty account
without a word: the hub's sessions started there, and a sign-in put
credentials in the project. `/move` then listed the folder as ".claude" beside
the real one. A session moved to the wrong one vanished from the account it
was meant for, and the original had gone to the Recycle Bin. A hub's CLIs run
in many directories, so no relative account is ever what was meant, whether it
names an existing folder or not. The refusal names the folder the path would
have meant, and says whether it is an account or would become a new, empty
one. It suggests the home-directory folder of that name, the anchor of a
root-relative `\.claude` dropped, unless that is the same folder. When the
value came from the environment, it says how to remove it in cmd, in
PowerShell, and from the user's environment variables. A value wrapped in
quotes (cmd's `set CLAUDE_CONFIG_DIR="C:\..."` keeps them) is refused for its
quotes rather than called relative. A path written with `~` is absolute once
expanded, and is taken. Only the account chosen is checked: with
`--config-dir` given, an inherited `CLAUDE_CONFIG_DIR` is removed unread.
`normalize` still makes a per-session account absolute, for a child that runs
elsewhere. ⟳ Restart drops `--config-dir` from the replacement's command line
and hands over the account it resolved, in the environment as before. The
flag as typed could be relative, which the replacement would now refuse, and
it would override that environment.

**An account is named to a person by `account_label`**: its folder's name in
the home directory, and its whole path anywhere else. The hub's own account
is offered by `/move` wherever it is, and one elsewhere may well be called
`.claude` too. The picker, a move's result and its note to the model, the log,
and `--resume`'s "on account …" all use it. It compares the account's parent
with the home directory resolved on both sides, since the listing's paths are
resolved and `Path.home()` may come through a junction. The "server started"
log line names the hub's account, which would have shown the stray one in a
single line.

### Connecting

`connect()` wraps the SDK handshake in `asyncio.wait_for(..., CONNECT_TIMEOUT)`.
**That ceiling is a backstop against a hang, not a performance budget**, and it
is sized from measurement: over 580 logged connects the handshake ran p50 5.3 s,
p90 20.4 s, p99 38.2 s, max 44.7 s — against what was then a 45 s limit, which
timed out 5.5% of attempts. Successes running continuously into the ceiling with
no gap is the signature of a cutoff slicing a live distribution, and the retries
confirmed it: every timed-out connect succeeded on the next attempt in ~11–22 s,
against a warm file cache after the first spawn had paid to read the bundled
`claude.exe` past Windows Defender. A short ceiling therefore made startup
*slower* — it bought a teardown, a backoff and a second spawn to reach a
handshake that was nearly done — and hub startup compounds it by spawning
several CLIs at once. `CONNECT_TIMEOUT` is **180 s** (~4.7× p99) — the floor of
the budget below; a genuinely hung handshake is still torn down, since the
alternative is a UI stuck on "connecting…" with no way out but a restart.
`connect()` logs the handshake cost on success as well as failure, so the
distribution stays observable.

**The 180 s was not the deadline that fired.** `ClaudeSDKClient.connect()` has
its own, smaller one: it waits on the `initialize` control request for
`max(int(os.environ.get("CLAUDE_CODE_STREAM_CLOSE_TIMEOUT", "60000"))/1000, 60)`
seconds — read from *this process's* `os.environ`, never from `options.env` — so
out of the box the SDK abandons the handshake at 60 s and ours never runs. The
symptom is a session that retries forever with `Control request timeout:
initialize`, each failure a fixed 65.3 s after its spawn.
`_raise_sdk_initialize_ceiling()` sets that variable at import to just above
`CONNECT_TIMEOUT_MAX`, so it exists only to never be the deadline that fires. An
already-larger value is left alone.

**The budget is sized from the session file, because the handshake is.** A
resume makes the CLI re-read and re-parse the whole JSONL, so the cost is
O(size) — measured at ~115 s/GB: 348 MB → ~58 s, 452 MB → ~58 s, 1293 MB →
**148 s**. Against a 60 s ceiling that last one was not slow, it was impossible,
and no number of retries could have changed that. `connect_timeout_for(bytes)`
returns `CONNECT_TIMEOUT + 360 s/GB`, capped at `CONNECT_TIMEOUT_MAX` (1800 s) —
~3× the measured slope, because the downside is asymmetric (too long costs a
slow failure, too short costs the session entirely). A fresh session, or one
whose file can't be found, gets the flat 180 s: nothing to re-read, nothing to
wait for. The size comes from `_resume_jsonl_size()`, which resolves through
`find_session_dir(sid, config_dir)` — **account-scoped**, since in a hub the
three sessions sharing a cwd routinely live under three different
`.claude-account-*` trees, and searching the hub's own account would hand the
largest session the smallest budget.

**Large resumes are serialised.** Two whole-file reads at once don't go twice as
fast; they halve each other and push both towards their deadline. In the report
that prompted this, all three CLIs spawned within 0.1 s and the two that
finished landed at 58.5 s and 58.3 s — near-identical, and both a hair under the
ceiling they were racing. A process-wide `asyncio.Lock` (created lazily, so it
binds to the running loop) is taken only by sessions at or above
`HEAVY_CONNECT_BYTES` (128 MB); the disk does the same total work either way, so
queueing strictly helps and small connects stay concurrent. The connect clock
starts *after* the lock — charging queue time to the budget would time sessions
out for being second — while `state.connect_started_at` is set *before* it, so
a queued session's "connecting (Ns)" timer still runs rather than looking frozen.

Connect failures name their cause. `str(asyncio.TimeoutError())` is the empty
string, so interpolating the exception produced "SDK connection failed" with
nothing after the colon; `worker_loop` computes a `_why` (timeout + duration, or
the exception's class name when it too has no text) and threads it through all
three user-visible messages. The duration reported is the budget that actually
applied, not the constant — "timed out after 180 s" on a session granted 613 s
would send the user looking for a deadline that never elapsed.
`tests/test_connect_timeout.py`.

**Not every connect failure is transient, and the loop's optimism is expensive
when it's wrong.** Ten attempts with backoff, then — if the user has queued a
prompt — retry forever, which is precisely what a user does when a session won't
start. So failures that a retry cannot cure short-circuit both: `connect()`
raises `UnusableCwd` before spawning anything when `config.cwd` isn't a
directory, and `_fatal` skips straight to the give-up branch with a message
naming the path and the one action that helps. Without this a missing directory
respawned `claude.exe` every 30 s for nine minutes, reporting only "[WinError
267] The directory name is invalid" — an error that doesn't contain the
directory, because the SDK never sees a name it could print.
`tests/test_cwd_namespace.py`.

### Tab attach

`_attach_ws(ws, rt)` detaches from any previous runtime (arming that one's idle
timer if it's now viewer-less), binds the socket, then `_send_initial_state()`
sends, in order: `attached` → `status_update` → `bg_agent_texts` (empty) and
one `bg_agent_text` per background agent, its latest as its row shows it (§6)
→ `completion_list` → `clear_screen` → `history`.  When a runtime is torn down
its State's text store goes with it (`text_store.drop_all`, §6).

### Teardown

A runtime with zero viewers is torn down after `--session-idle-timeout`
(default 300 s; `0` disables). `_default_runtime` is exempt — the hub always
keeps its primary session.

**"Zero viewers" is a proxy for "nobody cares about this session", and it was
wrong in two directions.** Both fixed 2026-09-14; `tests/test_idle_teardown.py`
(22) and the `idle` target (`server.py` × 12) pin them.

*A session that is working is not idle.* The timer checked `rt.clients` and
nothing else, so a turn started and then left to run — close the tab, lock the
phone — was killed mid-edit five minutes later, taking its background tasks
with it. That is the opposite of what a server-side agent is for: you close the
tab *because* it keeps working. `_idle_teardown_after` now re-arms instead of
tearing down when `state.busy` or `background_tasks` is non-empty, **or when a
wakeup is scheduled in the future**, and reaps on the first pass after the
session goes quiet.

*A session with work scheduled is waiting, not idle.* The wakeup half was
missing until 2026-09-20 and cost two autonomous loops, reaped 95 s and 6 min
after arming 1800 s and 1500 s wakeups. A loop between iterations is idle by
definition — waiting is the entire activity — and `state.wakeup_at` lives only
in memory, so reaping cancelled the loop outright with nothing left to restore
it from. Only a *future* wakeup defers: a stale past timestamp means the wakeup
should already have fired, and deferring on it would pin the runtime forever on
a schedule nothing will honour.

*The countdown is armed mid-turn, on purpose.* `ScheduleWakeup` is a **tool**
the model calls during its turn, so a session can legitimately show `working`
and a loop countdown at once: it has already committed to the next iteration
while finishing this one. Asked whether that was a contradiction — it is not,
but the bare number over-promises, because a wakeup never fires mid-turn. It
defers by `WAKEUP_MIN_DELAY`, and the status bar now says `· after this turn`
while busy rather than implying an injection at zero.

*A dropped loop says so.* After `WAKEUP_MAX_DEFERS` deferrals the wakeup is
discarded — the turn has outlasted the loop's whole cadence, so the schedule
has stopped describing anything real. That used to be a log line only: the
countdown simply vanished from the status bar. It is now announced in the
session, with how to start it again. A loop that stops without saying it
stopped is the failure this project spent a week removing from the idle
teardown, and reproducing it inside the loop's own code would be indefensible.

*A schedule outlives the hub.* `wakeup_store.py` mirrors each armed wakeup to
`<config-dir>/orchestrator2/wakeups/`, keyed by cwd and session id, and erases
it at every exit from the armed state — a record that outlives its wakeup is a
turn waiting to run twice. At startup `_resurrect_scheduled_wakeups()` reopens
those sessions and re-arms them, because the loops that need this are
unattended by definition; restoring only on open would be decoration.
`/move` is the one other reader: it stops the session holding the loop, which
erases the record, so it reads it first (`load_wakeup`) and re-arms the loop in
the copy due when it was (§8, `/move`).

*A session waiting on a usage limit is the other way round* (§6h): a limit can
last hours or days, so the session is closed rather than kept with a CLI
running, keeps its record (`stop(idle_teardown=True)`), and the hub reopens it
when the resume comes due. The timer defers only when that resume is due
within its own timeout, since closing would just mean reopening; and a session
still connecting gets two more passes (`IDLE_CONNECTING_DEFERS`), not an
unbounded wait.

**The hub exiting is not an exit from the armed state.** Stopping a session
cancels its wakeup (`SDKBridge._shutdown` → `_cancel_wakeup`), and until
2026-09-27 that always erased the record too. The hub's own ways of going down
all stop their sessions cleanly: the lobby's Shut down and ⟳ Restart
(`api_shutdown`, `api_restart`), the no-tabs auto-shutdown, and Ctrl+C
(`lifespan`). So the record was gone before the restart finished,
and the restore only ever had anything to restore after a crash, although "you
restart the hub to pick up a change" was the case it was built for. Now
`stop(hub_exiting=True)` leaves the record, and exactly those four exits pass
it, all through one function that stops every session's bridge and then lets
the files settle (`_stop_sessions_for_exit`): written out in each until the
Opus review of `e2e3bbc..5c68577`, Ctrl+C's stopping the primary session's
alone, every other session's last saves never asked for. The bridges stop all
at once: each reaps a CLI, which can take seconds, and a restart's old hub is
ended at `_RESTART_EXIT_DEADLINE` (30 s), which one after another a hub of many
sessions would outrun (Opus review of `5c68577..d27429f`). Every other stop is a session ending (the lobby's ×, the idle timer,
`/move`, `/quit`, `/cwd` or `/resume` leaving a session) and still erases it,
because keeping it would bring back, at the next start, a session the user
shut. `test_loops_survive_restart.py` pins the split by walking `server.py`'s
AST, so a new stop site must pick a side.

The other half: a restart relaunches the primary itself (`--resume`), so the
restore always finds it already open. Skipping it was right about not opening a
second runtime, but it dropped the primary's loop, so now the loop is re-armed
in the running session instead (`_rearm_live_wakeup`). That waits for the
primary's bridge, which is built off the startup path, and then plans again. It
leaves alone a loop the session has armed for itself since opening. And it does
not claim the session was "reopened automatically".

It is the riskiest path in the hub — it starts CLIs and then runs turns in
them, unwatched — so the restraints are the design: session-scoped records that
must match their own slot, a freshness cap, a cap on how many sessions one boot
may revive, never opening a second runtime on one that is already running, a
settling delay before an overdue wakeup fires, and an announcement in the
session saying nobody typed anything. The **lateness budget** is the load-bearing rule: a wakeup may fire
late by at most its own cadence (bounded 1 min–1 h), and past that it is left
*paused* on disk rather than run, because an eight-hour-late loop is acting on
a plan that has gone stale. So is a record older than a day, and one past the
cap on reopens. The hub's start is the one place that judges a record stale:
it marks it (`wakeup_store.mark_paused`, a `paused` field saying why), and
the mark stays the judgement at every later start -- a marked record is never
run -- until it is a month old, when it goes. The session says so as it is
opened, not at a reconnect (`SDKBridge._wakeup_on_open`, from
`_announce_on_open`: an open notice, kept for a tab that attaches later), by
reading the mark alone; an open session the start marks a record for is told
directly (`server._pause_restored_loop` → `announce_paused_loop`). It is not
said while the bridge runs a loop of its own, armed or on its way, nor with
`--no-wakeup`. The record stays on disk, so a turn, an idle teardown, a
restart or a `/move` (which carries it whole, `wakeup_store.carry_wakeup`)
keeps it, and it is said at each open -- put back among the open notices
after a connect empties them, but not said twice -- until `/loop on` starts
the loop again with its prompt (the arm's record replaces it) or something
ends it on purpose (`_forget_paused_loop`): `/loop off`,
`ScheduleWakeup(stop=true)`, a `/clear`, or its user closing the session.
That rests on `_cancel_wakeup` erasing only a record its bridge armed, as a
turn's start, a re-arm and every stop call it. `/loop` shows the loop as
paused meanwhile. The start marks a record only while it is still the one it
read (`mark_paused` compares it): one a session armed meanwhile is fresher.
The month counts from the pausing (`paused_at`), which saving the record
again -- a trim's rekey, a move's carry -- does not restart.

*A stale tab is told what actually happened.* Teardowns record their reason
(bounded at 32 entries) and the lobby banner reads it, because the old wording
— "the server was restarted (or the session was closed)" — was a guess, and in
the reported case both halves were false. The guess survives only for a rid we
genuinely cannot explain: one from a previous hub, or a reboot that restored
old tabs. Deliberately unbounded, unlike the
wakeup deferral (§6): a wakeup that keeps landing mid-turn has already failed
at its job, whereas a session that keeps working is succeeding at its, and a
genuinely wedged one is still closable from the lobby.

*A sleeping phone is not a viewer leaving.* Phones suspend their browser within
a minute or two of the screen locking, well inside the 5-minute default, so the
session its only viewer is still using was reaped — and `app.js` reconnects on
`visibilitychange`, so the user unlocks the phone and watches the tab reconnect
to nothing. The socket's `User-Agent` is read **at accept** into `_mobile_ws`
(not asked of the page: when the socket dies the page is already suspended),
and `_maybe_start_idle_timer` takes its timeout from the *last viewer to leave*
— `--mobile-idle-timeout`, default **0 = never**. `_MOBILE_UA_RE` mirrors
`lobby.js`'s `_isMobile()` regex deliberately; the two decide the same thing
about the same client and disagreeing would be worse than either being wrong.
Shared blind spot: iPadOS Safari reports a desktop UA, so an iPad is treated as
a desktop.

*Nor is a background tab the browser put to sleep.* Asked 2026-09-27: *"what
i would like is for orchestrator2 not to automatically kill a process after n
seconds when a tab disconnects due to chrome forcing it"*. Chrome's Memory
Saver discards background tabs, which kills the page. The hub's log records
the browser resetting their connections (WinError 10054), and the session was
reaped five minutes later although its tab was still open.

"Any abnormal close" was rejected earlier as too broad: a tab that crashes, or
flaky wifi, would be exempt too. The signal used is narrower, and matches how
Chrome behaves. It only discards or freezes **background** tabs, and a tab
closed by hand sends a Close frame (1001) even from the background, while a
killed page sends none. Measured against this uvicorn: a clean close reaches
the endpoint as 1001, a reset as 1006.

So the page tells the hub when it is hidden (`{type: "visibility"}`), which
tracks `_hidden_ws`. `_note_how_it_ended` marks a socket asleep (`_asleep_ws`)
when it was hidden and ended without a deliberate close. That covers both a
`WebSocketDisconnect` other than 1000/1001, and the "websocket error" path,
where the send side found the socket gone first. `_maybe_start_idle_timer`
treats an asleep socket exactly like a phone's: `--mobile-idle-timeout`,
never by default. A tab that crashes or loses its connection while you are
looking at it still counts as leaving.

The page sends `visibility` only after `attached.hears` lists it
(`HUB_HEARS`), because an older hub answers an unknown message type in the
chat.

The cost is the same as for phones: a discarded tab that is then closed never
says so. The page is already dead, so its session stays up until closed from
the lobby or the hub restarts. That was judged the right side to err on here
as well.

*And a page that says when it leaves is asleep unless it said so.* The rule
above failed within a day. Reported 2026-09-28: *"i never closed my 'Good
Photons' tab"*, and its session was idled out at 18:08. Chrome had the tab
frozen, woke it at 18:02, and let it reconnect and resume; its socket went
again a minute later. Neither signal the rule rests on held:

- A page frozen again moments after reconnecting never gets to say it is
  hidden, because `visibility` goes out only once `attached` is handled.
- Real Chrome ends a sleeping tab's socket with **1005** (a Close frame with
  no code) as well as 1006. The 1001/1006 split above was measured with a
  test client, not with Chrome. Every drop the hub had spared was a 1005.

So the question is turned round. Instead of recognising sleep, the hub is
told about leaving. The page sends `{type: "leaving"}` from `pagehide`, which
fires when a tab is closed, reloaded or navigated away, and never when it is
frozen or discarded. It declares that it will with `?bye=1` on the connection
URL, recorded at accept (`_says_bye_ws`) like the phone check, since a page
may never send anything after connecting. For such a page,
`_note_how_it_ended` counts any ending without `leaving` as asleep, whatever
its close code and visibility. That also covers the laptop suspending with its
tab in the foreground, and a network drop. A page without `bye=1` is from
before the change, and keeps the rule above.

The cost grows: a tab closed while Chrome has it frozen runs no `pagehide`,
and neither does a crashed one, so their sessions stay until closed from the
lobby or the hub restarts. Keeping a session is still the failure that costs
nothing you cannot undo. Every tab ending is now logged, with its close code
and the verdict, because nothing said why the Good Photons session went.

Tests: `tests/test_asleep_tab.py` (each close kind hidden and visible, the
timer, the real endpoint, and a page that says bye), plus the visibility and
leaving tests in `reconnect_on_show.test.js`; mutation targets
`asleep-server`, `asleep-app`, `bye-server` and `bye-app`.

The runtime remembers whether its countdown is the mobile one (`idle_mobile`),
so a deferral re-arms with the grace it was armed with rather than quietly
dropping to the short clock.

`_teardown_runtime` pops the runtime from `runtimes`, cancels its idle timer,
then `await rt.bridge.stop()` — and that last step is the one that actually
kills `claude.exe`, so everything here exists to guarantee it runs.

**`_cancel_idle_timer` never cancels the calling task.** `rt.idle_timer` *is*
the task running `_idle_teardown_after` → `_teardown_runtime` → the cancel, so
an unconditional `timer.cancel()` fires a `CancelledError` into the teardown it
is part of, landing at the next await: `bridge.stop()`. It therefore skipped
the shutdown entirely and left the CLI alive — while the runtime had *already*
been popped, so nothing listed the orphan and the launch-time duplicate check
could not see it, and relaunching the session started a second agent on the
same conversation. `CancelledError` is not an `Exception`, so the handler in
`_teardown_runtime` never saw it and a task that ends *cancelled* raises no
asyncio warning: the leak was completely silent for three weeks (19 live
subprocesses; see `resolved-issues.md`). The fix compares against
`asyncio.current_task()`.

Three guarantees now stand behind that, so no future variant can cost a
subprocess:

- **`SDKBridge.stop()` is shielded** (`asyncio.shield(self._shutdown())`). A
  cancellation aimed at the caller is re-raised to it, but the teardown
  continues on its own task. A `finally` alone would survive only the *first*
  cancel; a caller that retries lands the second one inside `disconnect()`.
- **`disconnect()` is unconditional and verifies the kill.** It runs in a
  `finally` around the worker join (a wedged worker must not also cost the
  subprocess), and the join in a `finally` around the steps before it (the
  timers' and records' cancels, the registry's leave: one that raises must
  not cost the worker or the CLI either), and it snapshots the CLI's pid + `create_time` *before*
  disconnecting, then reaps it if it is still alive rather than trusting the
  SDK. An SDK failure is logged, not swallowed.
- **`cancel_and_join` is bounded** by `CANCEL_JOIN_TIMEOUT` (10 s) and on
  expiry logs the stuck task's own stack via `traceback.format_stack(
  task.get_coro().cr_frame)` — a parked coroutine appears in no thread dump, so
  `py-spy` shows only an idle loop.

Covered by `tests/test_bridge_shutdown.py` (real child processes, not a mocked
`psutil` — a fake that reports death cannot fail the way production did) and
`test_multisession.py::test_teardown_from_its_own_idle_timer_still_stops_the_bridge`.

---

## 5. Fan-out: `ws_channel`

Every socket gets a `ClientChannel` holding a `deque` and a dedicated writer
task. `send()` enqueues and returns immediately; only the writer task awaits
`ws.send_text`.

**Snapshot coalescing.** `status_update`, `panel_update`, `queue_update`,
`session_list` and `restart_hint` are full-state snapshots, so a newer one
supersedes any still queued: `send()` replaces the pending message *in place*
(preserving relative ordering) rather than appending. A slow client therefore
never accumulates a stale backlog of status frames ahead of real content. A
snapshot replaces only one of its own type, so whatever one type says, no
other type can drop -- why a restart's hint is a message of its own, not a key
of the `status_update`s the bridge and the hub send in many shapes (§9, *And
every session tab*).

Content messages (`assistant_text`, `tool_use`, `history`, …) are never
coalesced — they're append-only and ordering matters.

Shutdown calls `ws_channel.drain_all(timeout)` so the goodbye actually lands.

*Why:* before this, fan-out `await`ed each socket inline. One phone on flaky
Wi-Fi applying TCP backpressure would stall the whole event loop, which is what
made `/help` and `/cls` appear to hang for minutes mid-turn.

**A message is encoded once, however many tabs it goes to.** Every send path
(`rt.broadcast`, the hub-wide `broadcast`, `lobby_broadcast`, `send_to`)
queues a `ws_channel.Outgoing`, which makes the message's JSON text the first
time it is asked for and keeps it. `rt.broadcast` hands one `Outgoing` to every
viewer's channel, so the first writer to reach it encodes it and the others
send that string; the replay buffer's measure (`_record`) is that same
encoding, and a tab that resumes is sent what the replay kept, not a fresh
encoding. The status ticker's change check (`last_status_sig`) is the text the
tabs are sent too. Until 2026-12-16 each tab's writer serialised its own copy,
and `_record` one more only to measure it: five encodings of every message on a
session with four tabs. A snapshot superseded in every queue before a writer
reached it is never encoded. An `Outgoing`'s message must not change once it
is handed over (nothing does; the text may already be made). Per-tab
differences stay separate messages: the `{type: "seq"}` sent instead of an
echo to the tab that drew it, `attached`, and each tab's history.

**What a message costs grows with its size, on the event loop.** uvicorn's
websockets compresses each message for each socket (permessage-deflate, which
browsers negotiate) synchronously, on the loop: about 1 s per tab for 60 MB.
That part cannot be shared: each socket's compressor keeps the window of what
it sent before (context takeover, the default of websockets'
`ServerPerMessageDeflateFactory`), so the same text compresses to different
bytes on each socket, and websockets has no way to be handed a frame
compressed already. The tab then parses it on its main thread before anything
else it was sent. So nothing broadcast may be unbounded. Reported 2026-12-16 ("the webpage keeps hanging for a few
seconds at a time"): every completion of a background agent sent its whole
transcript (§6, "What a finished background task's row shows"), and the loop
stopped for 4.8 s with four tabs on the session, each tab for 0.8 s more.

Two diagnostics make the next such stall a log line rather than a probe and
py-spy from outside:

- `ws_channel` logs a message over `LARGE_MESSAGE_BYTES` (4 MB, the size of
  a session's replay buffer, which one such message empties) with its type,
  once, when it is encoded.
- `loop_watchdog.LoopWatchdog`, started by the lifespan: a callback on the
  loop beats every 0.25 s, handing each beat (the one before, this one) to a
  daemon thread through a deque, and the thread looks every 0.25 s. A loop
  silent for 1 s is logged once per stall, with the loop thread's stack as
  it is then (`sys._current_frames`), and again with the stall's length once
  the loop answers. A stall the thread did not catch while it lasted -- it
  was not given the CPU, or the stall ended before the first look past its
  second -- is logged with its length and no stack when the beat that ends
  it reaches the thread, so every silence of 1 s is said, and each on its
  own (unless the thread falls `BACKLOG` beats, four minutes, behind, when
  the oldest are dropped). Each look reads whether the loop runs, then the
  time, then the beats: a beat taken in the look is no part of the silence
  counted to that time, and a loop seen stopped has handed over every beat
  it made. A loop that is not running is not stuck, and its silence starts
  again when it runs (a stop the thread did not look during is taken for a
  stall; the hub's loop is not stopped while watched); a closed one ends
  the thread. The thread needs the GIL to look, so a stall inside one C
  call that holds it is seen as the call returns, with its caller's stack.
  It is stopped last at shutdown, which is when the hub's slowest awaits
  run, and `stop()` on the loop cancels the beat's timer and is a last
  beat, so a shutdown stall it ends is still said, even when the loop stops
  in the middle of a look. From another thread `stop()` leaves the timer
  alone, which asyncio lets only the loop's thread touch, and the next beat
  is the last.

Tests: `tests/test_loop_watchdog.py` (the watchdog goes by a clock the test
moves, and the test waits for its thread's looks and words, holding the
thread back to stand for a starved one, so no timing of the machine's
decides them), `tests/test_broadcast_encoding.py`
(each send path encodes a message once for three tabs, counted at
`json.dumps`); mutation targets `loopwatch`, `bigmsg`, `encode-channel`,
`encode-runtime`, `encode-server`.

---

## 6. Turn flow (`sdk_bridge.py`)

`worker_loop` pulls from the event queue and runs turns. `_message_dispatcher`
receives SDK messages and routes them either into the in-turn queue or, between
turns, to the async handler (background-task completions, notifications).

Message types handled: `SystemMessage` (init, api_retry, task_notification,
compact_boundary), `AssistantMessage` (`TextBlock`, `ToolUseBlock`,
`ThinkingBlock`), `ResultMessage`, `UserMessage` (replay).

**The worker task is supervised (`_spawn_worker`).** `start()` doesn't create
the task directly; `_spawn_worker(skip_connect=…)` does, and it treats a
`CancelledError` arriving while `stop_event` is *clear* as a fault rather than a
shutdown: it logs an error with a stack, clears `busy`/`connecting`, and creates
a **replacement task**. It has to be a new task — anyio re-delivers a scope's
cancellation via `call_soon` to every task still inside it, so a worker that
merely swallowed the cancellation would be re-cancelled at its next `await`
forever. The replacement is passed `skip_connect=self.client is not None`, which
`worker_loop` uses to skip both the connect phase (a second `claude.exe` on one
session is exactly what `proc_guard` exists to prevent) and
`config.initial_prompt` (already delivered). This exists because a worker that
dies has no symptom: the runtime, state, bridge, sockets and status bar all stay
healthy while prompts pile up unread in `event_queue`.

**A dead CLI subprocess is recovered from unconditionally.** When `claude.exe`
exits, `bridge.client` points at a corpse: every later prompt in that session
fails identically forever, and between failures the status bar reads an ordinary
"idle", so nothing on screen distinguishes a healthy session from a dead one.
That is not a preference, so it is not gated on `--auto-reconnect` (which
defaults off and now means only "reconnect after *any* failed turn", its
original "auto-continue" half having been removed in 2026-08-14).

Two detectors, because the CLI can die at either end of the pipe and which one
fires depends only on what we were doing:

| | Where | Fires when |
|---|---|---|
| read side | `_message_dispatcher` — `receive_messages()` raises with the exit code | any time, **including while parked** |
| write side | `run_turn` — `client.query()` raises `CLIConnectionError` synchronously | only on the next prompt |

Both funnel into `_note_transport_death()`, which sets `_transport_dead` and —
if no turn is live — pushes `("connect", "transport-dead")` onto `event_queue`.
It cannot reconnect itself: the dispatcher is not the worker task, and the SDK
transport's anyio scope belongs to whoever entered it (see §2). The read-side
detector is the important one; it is the only signal available while the session
is idle, and discarding it is what let a session sit dead for **5h21m** and
survive a restart (`resolved-issues.md`).

`_recover_dead_transport()` does the reconnect on the worker task, announces
both the attempt and the outcome, and is **bounded** by
`TRANSPORT_DEATH_MAX_RECOVERIES` (3) within `TRANSPORT_DEATH_WINDOW` (600 s) —
a CLI that aborts on startup would otherwise be respawned forever, which is
worse than the zombie because it burns the machine too. On giving up it names
`/connect` as the way back, and `/connect` clears the budget. `_transport_dead`
is cleared by a *successful* `connect()` only, so a failed reconnect leaves the
session still known-dead rather than restarting the budget on the next crash.
`_is_transport_death()` matches on the message text, not just
`CLIConnectionError`, so an ordinary turn error never costs a healthy CLI.
`tests/test_dead_cli_recovery.py`.

**A message too large to read is a death too — so the limit is far above any
file.** Reported 2026-10-01: *"i got two claude cli errors in a short amount of
time ... its status says 'working', but it doesn't seem to be doing
anything."* A lane edited a 10.4 MB `known-issues.md`. An `Edit` result
carries the whole file it changed (`originalFile` — on the stream, though the
transcript keeps it only for small files), so the CLI's message describing
the edit was over the 10 MB `max_buffer_size` the SDK had been given; the SDK's
reader gave up on the stream, and the CLI had to be replaced. The new CLI
picked the turn back up, made the same edit (its predecessor had died before
saving the first one, so the transcript did not show it), and died the same
way. The limit is now `config.MAX_SDK_MESSAGE_BYTES` (256 MB) for the session
and its `/btw` forks: one message's worth of memory, held only while it is
read.

Three things the recovery said or did were wrong, and are fixed with it:

- **The reason shown was the turn's, not the death's.** A death mid-turn
  reaches `_recover_dead_transport` as `run_turn`'s "SDK dispatcher died
  mid-turn". `_note_transport_death` now keeps what the first detector saw
  (`_death_reason`), and `_death_explained` turns the buffer error into
  words: one message over the limit, usually a tool result carrying a whole
  file.
- **A ghost turn outlived its CLI.** The second death came during the turn the
  CLI had picked back up — a ghost turn, which only its `ResultMessage` ends.
  The result never came, so the session read "working" with nothing running.
  `disconnect()` now closes a ghost turn whose CLI it stops
  (`_abandon_ghost_turn`: the state reset every close of a ghost turn shares,
  `_close_ghost_turn`, without booking a turn that never finished), once it
  has joined the dispatcher, so that nothing more of that CLI's can begin
  one after, and stopped the CLI (`_stop_cli`), which a failure of the close
  cannot then cost. A reconnect, `/clear` and the bridge stopping all let go
  of the CLI through it, and a ghost turn can begin while `/clear` awaits --
  a task's notification, the `init` of a command's answer. A turn of ours is
  left alone: `run_turn`'s own `finally` unwinds it. Until 2026-12-22 the
  close was `reconnect()`'s, and a copy of it `/clear`'s.
- **"Re-send your last prompt to continue" was said after every recovery** —
  including when the CLI was about to finish the turn itself, and when the
  turn had been one it started, with no prompt of the user's behind it. Now,
  after a death mid-turn (`_last_reconnect_recovered`, §6e): the new CLI has
  been asked to pick the turn back up, and says so when it does; if nothing
  starts, send "continue"; and its last steps may not have been saved, so it
  may repeat one already done — the report's edit landed twice. After a death
  between turns: "Reconnected."

Tests: `tests/test_dead_cli_recovery.py`; mutation targets `deadcli-recovery`,
`deadcli-limit`, `deadcli-btw`.

**The dying CLI's stderr is drained before the transport is closed.** Why
`claude.exe` aborts is only ever explained on its stderr — the exit code is
Bun's panic handler, and the panic report carries a `bun.report` URL that
decodes to a stack trace. The SDK loses that report by default: it raises
`ProcessError` as soon as stdout closes and `wait()` returns non-zero (with the
placeholder "Check stderr output for details", *without* draining stderr), and
`close()` then cancels the stderr reader's task group. Recovering promptly makes
this strictly worse, since it calls `close()` sooner.

So `_on_sdk_stderr` keeps a `STDERR_TAIL_LINES`-deep ring buffer with an arrival
timestamp, and `_recover_dead_transport()` awaits `_drain_stderr()` and logs
`_log_stderr_tail()` **before** anything that could close the transport —
including the give-up path, which is the run of crashes most worth explaining.
The drain ends after `STDERR_DRAIN_QUIET` with no new line, restarting that
window per line so a multi-line report isn't truncated, and is capped by
`STDERR_DRAIN_MAX` so evidence-gathering can never postpone the reconnect. The
quiet period is measured from the later of the last line and the drain's start,
so an *empty* tail still waits one window: an empty tail is the lost-report case
itself (the dump sitting unread in the pipe), not proof of a silent CLI.
`connect()` clears the buffer so a fresh subprocess is never logged with its
predecessor's dying words.

**Effort levels are the CLI's to judge.** `--effort` and `/effort` pass any
level through (lowercased), because which levels exist depends on the CLI and
the model — `xhigh` came with Opus 5.5 — and a list kept here only falls behind.
`config.EFFORT_LEVELS` is what `/effort`'s list offers, not a limit. A level
the CLI does not know it ignores, warning on stderr ("Unknown --effort value
'x' … Valid values: …"); `_on_sdk_stderr` spots that line
(`_EFFORT_UNKNOWN_RE`), shows it in the tab, and sets the session back to
`auto` — what the CLI is running at, given as the session's own and kept by
its id (§4, "A session's model, effort, thinking and bell set are kept the same way"),
so a reopen does not pass the level again — unless the user has since picked
another level, which a warning from the CLI started before it does not undo. Through
`on_effort_refused` the hub drops the level from the session's Config too
(`server._drop_refused_effort`), so a bad `--effort` does not come back with
`/cwd`, `/resume` or ⟳ Restart, which build from it. Tests:
`tests/test_effort_levels.py`; mutation targets `effort-config`, `effort-cmd`,
`effort-bridge`, `effort-server`.

**`auto` is no model, as it is no effort.** `--model auto`, `/model auto` and
a launch's `--model auto` at an open session leave the session on the model
Claude Code picks for its account (`State.model` None); sent to the CLI as a
model id, `auto` would only be refused. It is also how a session put on no
model says so to a runtime opened from it (`state.session_settings`, below),
and to its record (§4): unsaid, that runtime, or the session reopened, would
take the hub's `--model`.
`State.active_model`, what the status bar and `/model` show for a session with
no model of its own, is the model of the session's latest reply -- not the
CLI's own messages (`<synthetic>`), not an agent's (`SDKBridge._note_model`).

**A model the account cannot use is let go of.** The CLI starts with any
`--model` (its `init` names it); the API refuses the first turn's request, HTTP
404, and the CLI ends the turn with a message of its own, `error=
"model_not_found"`: "There's an issue with the selected model (<id>). It may not
exist or you may not have access to it." It does not retry, and every turn
after it is refused the same way (measured against 2.1.321 on 2026-12-16, with
a model id no account has). That is what a `/move` into an account whose plan
lacks the session's model would come to, and a mistyped `/model`. So
`_note_model` (in `_route`, for the session's own messages only: an agent's
refusal is in its tool result) asks the worker once, `("model-refused",
<model>)` -- the model the running CLI was started with (`_cli_model`, set
in `_make_options`), not `State.model`, which a `/model` typed since already
holds -- and `_let_go_of_refused_model` -- unless a `/model` has changed it
since -- unpins the model, giving the session `auto` as its own and keeping
that by its id (§4), so a reopen does not ask for the refused model again,
not even when it is the hub's `--model` -- warns the tab which model was
refused, and reconnects as `/model` does (waiting for background tasks to drain, which
the warning says: until then turns are still refused). `/clear` forgets a
refused turn waiting to run again; it was the wiped conversation's. The
reconnect is a recovery (`_rerun_refused_turn`, §6e): the CLI skips its own
error message when it looks for a cut-off turn, so it runs the refused turn
again on the account's default -- measured, a session resumed so on another
model answered the prompt the API had refused. The resumed-turn notice is not
given: the warning said it. The runtime's Config is left alone, unlike a
refused effort's: a model is refused per account, and the hub's `--model`
(which `/cwd` and `/resume` rebuild the primary from, and new sessions start
from) may suit other accounts; a session given it on an account without it is
let go of the same way, one refused turn later. Tests:
`tests/test_model_refused.py`; mutation target `modelrefused`.

**`run_turn`'s `try` opens *before* the session is marked working.** Everything
that claims the session — `state.busy = True`, `state.turn_started_at`,
`turn_active.set()`, the `client.query()` that sends the prompt, and the
`turn_start` broadcast after it (after, so that nothing is awaited between the
CLI found free and the send: "A turn the CLI runs by itself ...") — must all
sit inside the `try`, because the `finally` is the only thing
that guarantees they are undone. The rule is not academic: those statements used
to sit one line *above* the `try`, and `client.query()` on a dead CLI raises
`CLIConnectionError` **synchronously on the caller's stack**
(`subprocess_cli.write()`), so the single failure mode that occurs before the
turn reads a message was the single failure mode the guard missed. A session hit
by it read "working" for 16 hours, and — worse — kept `turn_active` set, so
`_message_dispatcher` filed every later SDK message into a `turn_msg_queue` with
no reader. Cleanup must not become suppression either: the `finally` re-raises,
because `worker_loop` needs the exception to show "Turn failed: …" and to
reconnect. The `finally` also captures `state.turn_started_at` into `_started_at`
*before* clearing it — both synthetic `turn_end` markers it can emit need the
start time, and reading it afterwards made every abnormal turn report `0:00`.
`tests/test_turn_start_failure.py`.

**Auto-continue — removed (2026-08-14).** The web orchestrator has no
auto-continue loop. Every completed turn returns control to the user in
`_between_turns`:

- Background tasks running → park in `_await_next_prompt()` until they drain.
- Otherwise → ring the `turn-done` bell and wait for the user.

It had been dead long before removal: the loop sat behind a `config.auto_continue`
flag that defaulted to `False` and that no flag, command, or assignment ever set,
and this codebase never had a `[WAITING]` / `[DONE]` sentinel scan or burst
counter at all. Deleted with it: `CONTINUE_PROMPT`, `WAITING_SENTINEL` /
`DONE_SENTINEL`, the `continue_response_delay` / `continue_burst_*` knobs,
`state.continue_prompt`, `_is_auto_turn`, and the `"waiting"` / `"done"` /
`"burst"` status-bar branches. `needs_user_attention` is now only ever `None` or
`"api-error"`.

**The bell, and being able to attribute one.** `ring_bell()` records
`state.pending_bell` only if the event is in `state.bell_events` (from
`--bell`); `_flush_bell()` broadcasts it as a `bell` WS message, which every
tab attached to that runtime plays. Ring sites: `turn-done` (a turn that
completed — *not* an interrupted one, which returns early and rings
`interrupt`), `bg-done` (see below), `requires-action`, `interrupt`,
and `rate-hit` (edge-triggered on the status *transitioning* to `rejected`).

**`bg-done` is deferred, not immediate.** `in_bg_wait()` (not `busy`, not
`connecting`, not rate-limited) is necessary but not sufficient: the CLI feeds a
finished background task's `<task-notification>` straight to the model, which
resumes streaming seconds later, so the completion instant is exactly when a
working session *looks* parked. Measured: all nine `bg-done` rings in the log
were followed by a `ghost turn begin` in the same session 2.3–5.0 s later.
`_announce_bg_completion` therefore calls `_arm_bg_done_bell()`, which starts a
`BG_DONE_BELL_GRACE` (10 s) timer and rings only if the session is *still* in
`in_bg_wait()` when it fires. `_cancel_bg_done_bell()` withdraws the ring
wherever `busy` flips True — `run_turn` and `_begin_ghost_turn_if_needed` — so a
resumption that both starts *and* ends inside the grace still silences it (a
ghost turn that proves to be a `/rename`'s answer, which is no turn, arms it
again: `_withdraw_ghost_turn`). One pending timer at a time, so a burst of
completions is one bell.

**Since 2026-10-23 bg-done rings when the CLI is done with the task.** The
grace proved too short: 5% of those turns streamed their first output more than
10 s after the task ended. The CLI says "running" within 80 ms of a task's end,
which begins the turn and cancels the timer (§ "A turn the CLI runs by itself
is a turn from the moment it says so"). The bell rings at its next "idle", after
a turn its result says was for a task. It does not ring if that turn was
interrupted, if a prompt waits to go, or if background work is still running.
The timer is left for a task whose end starts no turn.

Both the ring and the flush log — including *suppressed* rings — with the
event, session id and title. Before that, a bell left no trace anywhere, and in
a hub hosting several sessions a bell from a background tab is indistinguishable
by ear from one for the session you're looking at, so "why did it just ring?"
could not be answered even in principle. Grep `bell:` in the log.

The `bell` message carries `session_id`/`session_title` for the same reason.
And `--bell` is forwarded in the `/api/session/launch` payload: a launch that
finds a hub already running never builds its own `Config`, so **any flag not in
that payload is silently dropped** and the session inherits the hub process's
value. `bell_on` joins `model`/`effort`/`config_dir` there -- when the launch
was given one: the default filled in would undo the session's own `/bell` --
and is applied to an already-live runtime too, as the session's own (§4, "A
session's model, effort, thinking and bell set are kept the same way"; no
reconnect needed — `bell_events` is read at ring time).

One piece was deliberately **kept**: `session.py`'s prefix match on the old
prompt text ("If you need input from me before continuing…"). History replay
still needs it — old transcripts, and any from the single-file
`Python Agent/orchestrator.py` which does implement auto-continue, contain that
text and would otherwise render as ordinary user bubbles. See `resolved-issues.md`.

**The pending-prompt queue.** A prompt typed while `state.busy` (or
`connecting`) is appended to `state.queued_prompts` by `server.py` instead of
going on the event queue, so it shows up in the queue panel. The bridge drains
it at four points — `_between_turns`, the interrupt branch, and the `wakeup`
and config-command branches of `_await_next_prompt` — and **all four go
through `_pop_queued_prompt()`**. Doing it by hand at each site is what caused
the "it sent the prompt but it was still in the queue" bug: the panel renders
from a *snapshot* (`queue_update`, or the `panels` blob on `status_update`), so
a pop that doesn't publish a new snapshot leaves the row on screen until the
2 s status ticker overwrites it. The helper does the three things that must
always happen together: dequeue, echo the prompt to the transcript, publish a
fresh `queue_update`. Anything mutating `queued_prompts` from the bridge owes
the frontend a snapshot; the server-side REST endpoints have their own twin,
`_broadcast_queue_update`.

**Attaching to a session costs a bounded amount, however long the session is.**
Three things used to make opening a large session take ~42 s to show anything:

- `_tail_read_jsonl` derived its average line size *from the file size*, which
  made the "tail" exactly half the file at any size (724 MB of a 1.4 GB
  transcript). The estimate is now a lower bound capped by `MAX_TAIL_BYTES`
  (32 MB); measured 1448 MB -> 3.0 s where the *smallest* of the three files
  previously took 4.9 s.
- the history read raced the CLI's own resume read of the same file. The CLI
  reads already queue against each other; the history read now joins that same
  queue, instead of adding a second unserialised reader per session (a
  three-session launch had ~4 GB in flight).
- rendering is the other half of the wait, so the newest `HISTORY_FIRST_SLICE`
  messages are sent as `history` and the remainder as `history_prepend`, which
  `chat.js` renders into a detached container and inserts above, re-anchoring
  `scrollTop` by exactly the height added.

**What arrives before the history waits for it.** A tab is a client of its
session from the moment it attaches, so live messages reach it while its
history is still being read -- and a large session's history waits behind its
CLI's own read of the same file (the queue above), so everything the connect
says arrives first. Drawn at once, it ended up *above* the history, scrolled
out of sight: found 2026-09-29 with the notice that a session's last turn was
cut off and is waiting (§6e), the one thing the user must see on opening it.
So while "loading session…" shows, `chat.js` holds live chat messages as it
already did during the batched replay (`_pendingMessages`), and draws them
after the history -- or when loading ends without one, or the history is
empty. A `clear_screen` drops what was held for the view it wipes. A
`history` with `replace` (a `/history`) clears the view itself and keeps what
is held, since what was said during its read belongs after it.
Tests: `history_backfill.test.js`; mutation targets `cutoff-chat`, `backfill`.

The cost of that boundedness: a `TodoWrite` further back than the cap is not
found, so a very stale plan seeds nothing rather than seeding something wrong.

**The plan panel is seeded from the transcript on attach.**
`state.current_todos` is otherwise written only by a *live* `TodoWrite`, so a
restarted session showed a blank panel while the CLI — which rebuilds its own
todo state from the same transcript — still knew the plan.
`last_todos_from_records()` returns the list as of the most recent `TodoWrite`,
handed back as a fourth element of `render_session_history()` so it rides on
the read that already happens (600 MB transcripts take ~40 s; a second pass for
a side panel is not worth it). Applied only when `current_todos` is empty, so a
live write is never clobbered.

`TodoWrite` is the **only** writer and each call is a full replace — every item
carries its own `pending`/`in_progress`/`completed` status, and the panel's
strikethrough *is* that status. There is no separate completion tool
(`TaskOutput`/`TaskStop` are the background-task system), so the last write is
authoritative and the list is seeded verbatim; `/api/todos/clear` already
exists for dropping finished items.

**A prompt echo skips one viewer, never the broadcast.** The frontend renders a
prompt optimistically when it isn't busy at send time and reports that as
`client_echoed`; `_enqueue_prompt` turns it into `echoed_by=<socket>` and
passes it to `rt.broadcast(..., exclude=…)`. It used to be a boolean that
suppressed the send outright, which read "the sender drew it" as "everyone has
it": with a session open in two tabs the prompt appeared only where it was
typed, while both tabs showed the reply to it. The boolean and the socket are
deliberately **one** parameter — "echoed, but by whom?" is the state that made
the bug expressible, so it is not representable.

**The queue is persisted, and it belongs to a *session*, not to a directory.**
`_attach_queue_persistence()` mirrors `queued_prompts` to
`<config-dir>/orchestrator2/queues/<cwd>__<session-id>.json` so typed-but-not-yet-run
prompts survive a server restart. The subtlety that made this dangerous is that
a restored prompt is **not merely shown — it is sent**: `connect()` finishes by
calling `_poke_for_queued_prompt()`, so the worker pops it and runs it as a real
turn with no user action. Handing that to the wrong session means silently
re-running old work, which is exactly what happened when the file was keyed by
cwd alone and restored unconditionally (see `resolved-issues.md`, "A new session
inherited an old session's queued prompt"). Three rules now hold:

- **Keyed by session id**, so two sessions open on the same directory — routine,
  the hub hosts several — cannot overwrite each other's queue.
- **Restored only into that same session**: the id in the filename *and* the id
  recorded inside must match, and the queue must be under `QUEUE_MAX_AGE_S`
  (24 h). A queue exists to survive a restart, not a fortnight.
- **No session id, no queue — enforced in the loader, not at the call sites.**
  `load_persisted_queue()` returns nothing for `session_id is None`, and
  `save_persisted_queue()` writes nothing. A `--no-continue` session has no id
  by definition, so it cannot inherit anything, and it cannot leave a
  directory-shaped crumb for the next one either.

  The call sites therefore need no flag; they need only run **after** the
  session id is seeded, which is the ordering the original bug got wrong and
  which `test_every_call_site_seeds_the_session_first` pins textually. An
  earlier draft of this fix did add a `restore=` gate to each caller — the
  mutation sweep showed the safety did not depend on it, so it was removed
  rather than kept as unverified ceremony (§10's rule: a surviving mutation is
  a fact about the code).

Saving is wired for every session including a fresh one, and reads
`st.session_id` at save time, so a session starts persisting the moment it has
an identity to restore into.

**There is exactly one idle wait, and a config command must drain the queue
before returning to it.** `/model`, `/effort`, `/thinking`, `/connect` and
`/clear` all take effect by reconnecting (they're fixed at connect time), and
`connect()` holds `state.connecting` True for the seconds that takes — which is
*precisely* the condition that makes `server.py` route a typed prompt into
`queued_prompts`. So a prompt typed during a model switch is always queued, and
an idle wait that applies the command and goes straight back to blocking on
`event_queue.get()` strands it: idle status bar, prompt visible in the panel,
nothing left to poke the worker. Hence the drain in `_apply_idle_config_command`'s
caller. Checking after the await is race-free — `connect()` clears `connecting`
in a `finally` before `reconnect()` returns, so a prompt is either already
queued (and popped) or routes to the event queue we're about to block on.

`worker_loop` used to hand-roll a *second* idle wait for the first prompt, and
every divergence from `_await_next_prompt` was a latent bug that fired only when
the user happened to be parked at that one: it dropped `/compact`, `/btw` and
wakeups outright, and had this same stranding hole. It now calls
`_await_next_prompt()`, so idle behaviour can't depend on which wait point you
are standing in. The between-turns path was never affected — `_between_turns`
reconnects at the top and drains further down — which is why the same keystrokes
worked or didn't purely on whether a turn happened to be ending.

**Transcript echo happens at enqueue time.** Every prompt that runs has to show
up as a "you:" message, and exactly one producer echoes on its own: the
browser's optimistic echo in `app.js send()`, which fires only when it believes
the session is idle and reports which way it went via `client_echoed` on the
wire. Everything else that starts a turn — the queue panel's send arrow
(`/api/queue/send`), `/queue send`, `/graphify`, any command forwarding a
payload — is a REST call or a server-side synthesis that echoes nowhere. So
`server.py`'s **`_enqueue_prompt(rt, prompt, *, client_echoed)`** is the single
choke point: it echoes unless the client already did, then puts the message on
the event queue. Prompts that go via `queued_prompts` instead are echoed by
`_pop_queued_prompt` (above); between them every path is covered exactly once.
The launch's `--initial-prompt` went to `run_turn` by neither route until
2026-09-27, and was never shown. It is queued now (§6, *A launch's
`--initial-prompt`*).

Echoing at *enqueue* rather than where the bridge consumes the prompt is
deliberate: the event queue carries plain `(kind, payload)` tuples with nowhere
to hang an echo flag. The old design used a single `State` slot
(`initial_prompt_client_echoed`) as a stand-in, which only ever described the
last message the WebSocket handler saw — wrong whenever two prompts were in
flight, and never set at all by the REST producers. That field is gone.

**An interrupt drains the queue.** Ctrl-C followed by a queued prompt is the
"stop — do this instead" gesture, so `_between_turns` sends it rather than
parking. This used to depend on a race: `interrupted` is only True when
`run_turn` spots the interrupt before the SDK's `ResultMessage`, and on a short
turn the `ResultMessage` wins — so the same keypress either drained the queue
(via the normal path) or stranded it forever (nothing pokes the worker after an
interrupt). The interrupt branch still returns immediately after the drain: an
interrupted turn must never reach the auto-continue or compaction logic. Note
the decision order inside `_between_turns` — `interrupted` is checked well
before `if state.background_tasks:` (the bg-wait park), so background work never
holds a queued prompt back.

`interrupt()` has two mutually exclusive pokes, chosen on `turn_active`:

- **Live turn** (`turn_active` set, i.e. inside `run_turn`) → `INTERRUPT_SENTINEL`
  on `turn_msg_queue`, so the loop ticks even when the SDK isn't streaming.
- **Parked** (idle or bg-wait) → `("wakeup", "interrupt")` on the event queue.
  `turn_active` is set *only* by `run_turn`, so while a **ghost turn** streams
  (a background task producing output) `state.busy` is True — server.py routes
  typed prompts into `queued_prompts` — yet the worker is parked and
  `_between_turns` never runs. Without the wakeup, Ctrl-C there did nothing at
  all. The wakeup branch drains the queue; with an empty queue it falls through
  to the auto-resume check, which ignores an `"interrupt"` payload, so it's a
  no-op rather than a spontaneous turn.

**…but the next turn must wait for the wind-down.** Interrupting a *ghost* turn
creates a hazard the live-turn path doesn't have: the CLI answers
`client.interrupt()` with a `[Request interrupted by user]` UserMessage and a
terminating `ResultMessage`, and with no `run_turn` running there is nobody to
absorb them. The parked-worker poke makes the worker drain and start a turn in
a millisecond or two, so that terminator lands *inside the new turn* — which
ends ~40 ms after starting, on a result that was never its own. The prompt is
consumed, the session goes idle, and the user has to send it again.

So `interrupt()` clears `_interrupt_settled` when — and only when — it
interrupts a stream nobody is consuming (`state.busy` and not `turn_active`),
issues `client.interrupt()` *before* poking the worker, and `run_turn` waits on
that event (5 s cap) **before setting `turn_active`**. Ordering is the whole
point: while it waits, the dispatcher still routes to `_handle_async_message`,
which closes the ghost turn properly and sets the event. Waiting also means the
prompt only ever reaches a quiesced CLI — swallowing the stray result inside the
message loop instead would leave us guessing whether the `query()` we'd already
sent had been discarded along with the interrupt. Interrupting an *idle*
session doesn't clear the event (no stream, no terminator, so waiting would
stall every later turn), and `run_turn`'s `finally` re-sets it unconditionally
so a stale clear can never outlive a turn. A ghost turn whose terminator never
comes is closed once it has been quiet for `INTERRUPT_QUIET_S` ("Ctrl+C on a
ghost turn the CLI is not running"), which sets the event too.

**Output continuing after an interrupt is a background task, not a runaway —
and we render it.** From a report: *"often when i hit ctrl-c to interrupt a
turn, it says it's interrupted but then it keeps working and outputting text,
and i have to hit ctrl-c once or maybe twice more to get it to stop."* The log
shows `run_turn` doing everything right — it drained the wind-down and exited on
the CLI's terminating `ResultMessage` at `23:05:11,153` — and then the SDK
streaming again at `23:05:22,033` (a `ThinkingBlock`) with no `query()` from us
in between, which `_begin_ghost_turn_if_needed()` rendered as a ghost turn.

The session JSONL identifies the cause exactly: a **background Bash task
completed at `23:05:15`** and enqueued a `<task-notification>`, which the CLI
fed to the model. The mechanism is in the CLI source — `drainCommandQueue`
creates its `abortController` **per dequeued command** (`print.ts:2133`), and
the SDK `interrupt` control request only calls `abortController.abort()`; it
never clears the command queue, so anything dequeued afterwards runs with a
fresh, un-aborted controller. `print.ts:2010-2013` states that feeding
notifications to the model this way *"matches TUI behavior where
useQueueProcessor always feeds notifications to the model regardless of
coordinator mode"* — so **interactive Claude Code does the same thing**.

Consequences for us:

- **The delay is the task's own runtime**, not interrupt latency. Across 20
  logged interrupts, 3 were followed by more output, at 2.1 s / 8.5 s / 10.9 s
  — each matching when its background task finished.
- **We must not suppress it.** The CLI writes that output to the session JSONL
  either way, so hiding it live would make the transcript disagree with itself
  on reload — a background task's result would silently vanish and then
  reappear. `_begin_ghost_turn_if_needed()` therefore returns `False` only when
  a live `run_turn` already owns the stream.
- **We must not auto-re-assert the interrupt.** Firing extra control requests
  at a legitimately woken model would cancel work the user can see, and the
  next dequeued command would get a fresh controller anyway.

Interactive mode has *additional* gestures: Esc pops queued commands, and
`ctrl+x ctrl+k` (`handleKillAgents`) calls `clearCommandQueue()` and kills
running agents. The deliberate way to stop background work here is the ✕ on
its row in the background panel, which for a task with no process we know --
a background agent -- asks the CLI to stop it (`stop_task`; "Background tasks
that never end"). (Measured against 2.1.321: an interrupt while the session
is idle and a background agent works stops that agent too.)

**A completed background task must always be visible — `_announce_bg_completion()`.**
The reason the wake-up above looks causeless is that the row explaining it can
go missing. `task_notification` and `task_updated` both route through
`_announce_bg_completion()`, which broadcasts `bg_complete` (rendered as a
"Background task completed" row by `chat.js:_addBgComplete`). Both call sites
used to be `if entry: <broadcast>` with no `else`, and `complete_bg_task()`
returns `None` for **two different reasons**: a duplicate (the same completion
arriving as both a notification and a patch) *and* a task that was never
registered. The second happens for real — the CLI keeps background tasks
running across a `--continue`/`--resume`, so a bridge that attached afterwards
never received their `task_started`, and their completion was dropped with no
broadcast and no log line at all.

So the helper distinguishes them: a duplicate stays silent (and logs that it
did) -- told by the task's ended entry in `State.current_turn_bg`, which keeps
the `BG_TASKS_ENDED_KEPT` (256) tasks that ended last, as a duplicate comes a
millisecond after its end (until 2026-12-16 it kept every task the session
ever ran, until `/clear`) -- while an unregistered task is rendered from whatever the notification
itself carries (`task_id`, `status`, `summary`, `output`; `name`/`task_seq`/`command`
are `None`). The bg-wait bell and the `bg-all-done` wakeup stay gated on a
*known* entry — an unregistered task was never in `background_tasks`, so "no
tasks left" would be vacuously true and would inject a wakeup prompt for work
nobody was tracking. `task_started`, `task_notification` and `task_updated` now
all log, so a completion with no matching start line identifies this case
directly.

**What a finished background task's row shows of its output file —
`tool_manager.read_task_output`.** The two messages that end a task name its
output file, and the helper reads it only for the first of them, after the
duplicate check, in a thread. What it reads is bounded, because the file is
not: a shell task's is its whole stdout, and a background agent's is its whole
transcript, screenshots and all, growing each time the agent is resumed. Both
handlers used to read the whole file on the event loop and send all of it in
`output`; in the session that reported "the webpage keeps hanging", the agent's
transcript was 60 MB, and every one of its completions stopped the hub's loop
for 4.8 s and each tab's main thread for 0.8 s (§5). Now:

- A background agent's file (task type `local_agent`; for a task never seen
  to start, a file whose first record carries `isSidechain`) shows the
  agent's last reply: the text of its last assistant message with any,
  looked for in the last 8 MB (`AGENT_REPLY_SCAN_BYTES`), the text of every
  record of that message joined, up to the user record before it. It is
  what the CLI hands the model as the agent's result, and the only part of
  the transcript a person wants here. No reply there, and the row shows no
  output: raw records never. A shell task's file is output whatever it
  holds (`cat agent.jsonl`).
- Any other file shows its last 64 KB (`TASK_OUTPUT_SHOWN_BYTES`) from its
  first whole line (a line break is also progress output's lone CR) or, with
  none, its first whole character. A reply longer than that is cut at its end.
- What is left out, and the file that has all of it, is said in
  `output_note`, beside the output rather than in it, where `chat.js` would
  also take it for the row's one-line header.
- The file the ending message names is read, else, or if it cannot be, the
  one the task's start stated. A read that fails costs only the output: the
  completion is booked before it, and its row, bell and wakeup still come.
  For a background agent that is the one its start stated: measured against
  2.1.321, the `task_updated` that ends it names no file, and the
  notification that does is its duplicate. Its launch result names it
  ("output_file: …"); until 2026-12-16 only the shell's wording was read, so
  an agent's row had its file only once the stall probe had searched it
  out, and one that ended before the first probe showed no reply.
- A task never seen to start is shown once, though its end too comes twice
  (`_unknown_tasks_ended`); it used to be drawn twice.

Tests: `tests/test_bg_task_output.py`, `tests/bg_complete.test.js`; mutation
targets `bgoutput`, `bgoutput-bridge`, `bgchat`.

**The server no longer announces an interrupt it can't vouch for.** The other
half of *"it says it's interrupted but then it keeps working"* was literal:
`server.py` broadcast `"Turn interrupted."` the instant Ctrl-C arrived, before
the control request had even been sent. For a live turn `run_turn` already owns
the reporting — `"Interrupting…"` when it notices, then the visible
`turn_end` *interrupted* marker deferred to the point the CLI actually stops —
so `_do_interrupt()` stays quiet there and speaks only when no `run_turn` will
(a ghost turn, or an idle session), and says `"Interrupting…"` rather than
claiming it's already done. It samples `turn_active` *before* awaiting
`bridge.interrupt()`, since `run_turn` can exit during that await.

**A compact-closed turn's `turn_end` is deferred — and must be flushed before
the next prompt is echoed.** When a turn ends because the CLI auto-compacted,
`run_turn` doesn't broadcast `turn_end`; it parks it in
`state.pending_compact_turn_end` and arms a 10 s timer, because a post-compact
*ghost turn* may continue the same logical turn and should own the marker
(`_claim_pending_compact_turn_end`). Three things can emit it: that ghost-turn
claim, the timer, or `run_turn`'s own flush at the **start** of the next turn.

That third backstop is the one that reads wrong. By the time the next turn
starts, its prompt has already been echoed, so the transcript shows
`you: …` followed by `Turn 102 completed (0:26:41) — success` — the previous
turn appearing to finish after the prompt that follows it. So both echo sites —
`_pop_queued_prompt()` and `server.py`'s `_enqueue_prompt()` — call
**`SDKBridge.flush_pending_turn_end()`** first. It's a pure reordering:
`run_turn` would have flushed the same marker milliseconds later, and flushing
with nothing pending is a no-op. A *held-back* pop (the queue head is being
edited) doesn't flush — nothing is being echoed, so there's nothing to get ahead
of, and the ghost-turn claim keeps its chance.

Queued prompts hit this every time (they start the next turn well inside the
10 s grace, so they always lose the race to it); hand-typed ones only when the
user types within 10 s, which is why it looked intermittent. For a prompt the
browser echoed optimistically the server still flushes, but can't get ahead of
an echo that already happened client-side.

**The pending-prompt queue pokes the worker — from the container, not the
callers.** A prompt typed while `state.busy` or `state.connecting` is routed by
`server.py` to `state.queued_prompts` (the visible queue panel) instead of the
worker's `event_queue`. The worker, meanwhile, is parked on
`event_queue.get()`. Nothing connects the two but hand-placed drain
checkpoints — and *every* "I typed a prompt and it just sat there" report in
this project's history has been the same shape: a transition that queues a
prompt and then ends without reaching one.

The instances, in order: a prompt typed during a `/model` reconnect (fixed by
draining in `_await_next_prompt` after a config command); a prompt typed during
a ghost turn that ended on `bg-all-done` rather than `queue-edit-done` (fixed by
draining on that wakeup too); and a prompt typed during the reconnect
`api_session_launch` fires when a second launch reuses a live session to apply
`--model`/`--effort`. That last one is an `asyncio.create_task(bridge.reconnect())`
from the *server*, with nothing awaiting it and no worker checkpoint anywhere
after it — measured at **33 s** of `connecting` in one real case, which is a
generous window in which to type. No care at the call site could have prevented
it: the call site is in `server.py` and the park point is in `sdk_bridge.py`.

Each of those fixes closed one instance and left the class open, so the poke is
now wired to the **container**. `PersistentDeque` grew a listener list
(`add_listener`, additive — `on_change` is a single slot already owned by disk
persistence), and `SDKBridge.__init__` subscribes `_poke_for_queued_prompt`,
which puts `("wakeup", QUEUE_POKE)` on the event queue whenever the deque
changes and is left non-empty. Every writer — present, and any added later —
gets it without knowing it exists.

Two rules keep the poke from causing its own bugs:

- **It is declined while `state.connecting`.** `connect()` assigns
  `self.client` *before* awaiting the handshake, so acting on the poke would
  hand a prompt to `run_turn` and call `query()` on a client that is non-None
  and unusable at the same time. Declining is only safe because `connect()`
  re-pokes on the way out — that re-poke is the half that fixes reconnects
  nobody awaits, and it lives inside `connect()` precisely because that is the
  one place every reconnect, whoever launched it, must pass through.
- **It is the lowest-priority signal.** Everything else on the event queue is
  something the user explicitly asked for, so a poke that finds other events
  pending steps aside — otherwise a `/model` typed just after a prompt was
  queued had its reconnect deferred until *after* the prompt had run on the old
  model, and `/btw` (whose entire purpose is to jump the queue) lost to the
  queue head it is meant to jump. The same promise is kept on the other path:
  a `/btw` typed *during* a turn is drained by `_between_turns`, which pushes
  it to the **front** of `queued_prompts` (in typed order, so two asides do not
  come out reversed) rather than appending it behind everything already
  pending. It cannot be answered any sooner than that — a turn owns the single
  CLI — but "the moment this turn ends" is the whole of what that `/btw` can
  mean. Only a `/btw` with nothing to fork (a session with no id yet) comes
  this way, an ordinary prompt in the *main* context; every other one is
  answered at once in a fork of the conversation (`/btw` — a forked side
  conversation, below). See resolved-issues.md, "`/btw` waited behind the
  queue it exists to jump". The poke **re-queues** rather than drops, because
  dropping would strand the prompt for any pending event whose handler doesn't
  itself drain — the same bug, reintroduced by its own fix. `QUEUE_POKE_DEFERRED`
  bounds the yielding to one hop, so a queue full of pokes still terminates.

`tests/test_queue_poke.py` (14 tests) pins all of it, including the reported
sequence end to end against a fake SDK client with a deliberately slow
`connect()` — a zero-cost connect cannot reproduce the bug at all.

**A compaction is long, silent, and now says so.** An auto-compaction is one
summarisation call over the entire context, and it happens *inside* a turn.
Measured on a real run: `durationMs: 140989` — 141 seconds, 167,897 tokens in,
5,941 out, and no model output whatsoever for the duration. The status bar said
`working` the whole time with nothing being printed, which is indistinguishable
from a wedged session. That is what produced the report *"it said what it had to
say and then scheduled a wakeup, but the client shows still 'working'"*: the
status was not stuck, it was **accurate** — the turn genuinely had not ended.

The CLI already tells us. `services/compact/compact.ts` calls
`setSDKStatus('compacting')` before the call and `setSDKStatus(null)` after,
which arrives as `{type: 'system', subtype: 'status', status: …}` →
`SystemMessage(subtype='status')`. We were dropping it on the floor.
`_handle_system_message` now records it in `state.cli_status` /
`cli_status_started_at` and pushes a status update; `state_to_status_dict` ranks
`compacting` **above `busy`** — both are true at once, and `compacting` is the
one that explains the silence — and times it, because during a two-minute silent
stretch the only interesting question is how long it has been going on. A
compaction cannot span a turn boundary, so `run_turn` clears the flag
unconditionally at its start: a CLI that dies mid-compaction never sends the
clearing status, and without that reset the bar would read `compacting` for the
rest of the session. The label carries through `theme.py`
(`indicator-compacting`), `styles.css`, `status.js` (which runs its own 1 s
local timer for it, as for `working`/`connecting`) and `app.js`, where it counts
as busy — a prompt typed during a compaction queues exactly as it would during
any other part of a turn.

**A wakeup that fires mid-turn is deferred, not injected.** The second half of
the same report. ScheduleWakeup is a *tool*, so the assistant message carrying
it has `stop_reason: "tool_use"` and the harness must make another API call —
the turn cannot end there. In the observed run that next step tripped the
compaction above, and the post-compaction continuation prompt restarted the work,
so the turn ran on well past the scheduled time. `_wakeup_timer` then fired into
that live turn and injected `"Resume work now…"` as a user message the model had
to obey, mid-thought.

`_wakeup_timer` now waits out the instant after a turn's or a task's end,
before the CLI says whether it began a turn (`_wait_out_cli_turn_start`), and
then checks that no turn runs (`_cli_busy`: `state.busy`, or the CLI's own
word that it is working). A
running turn means the loop is not stalled, so it needs no nudge. It **re-arms** for `WAKEUP_MIN_DELAY` rather
than dropping — a turn that ends without the model re-arming would otherwise
strand the loop for good, with no pending wakeup and a model that considers its
ScheduleWakeup call already made. The re-arm is **bounded** by
`WAKEUP_MAX_DEFERS` (10); see "A loop that could not be stopped" below for why
an unbounded one was a bug rather than a courtesy. That re-arm is why
`_cancel_wakeup` grew the
same self-cancel guard as `server._cancel_idle_timer` (§4): `_arm_wakeup` begins
by cancelling the pending timer, which at that moment *is* the calling task.
An unconditional `.cancel()` there would mark the running task cancelled and
silently truncate everything after the re-arm — the exact shape that cost this
hub 19 live CLI subprocesses, and left no trace when it did.

**What the hub sends by itself is a `HubPrompt`, queued.** A loop's wakeup
and a resume after a usage limit (§6h) are the only prompts nobody typed or
sent. Each is a `state.HubPrompt`: a `str` -- so it waits and goes as any
prompt does -- that also carries what made it (`origin`: `"wakeup"`,
`"limit-resume"`) and why it is no longer to go, once something says so
(`unwanted`). Its timer appends it to `state.queued_prompts`, as agent comms
does a peer's message (§9a), and the queue pokes the worker wherever it is
parked (`_poke_for_queued_prompt`). The hub knows its own by what they are,
never by their words: a prompt typed in a wakeup's words, a resume merged
with the queue behind it (one prompt beginning with the resume's prefix),
one the queue panel's edit rewrote -- each a plain `str` -- are the user's
(the queue's dedup in `_between_turns` compares a typed prompt with the
user's own only). So is one the user sends from the queue (its arrow,
`/queue send`: the text alone, put first in line during a turn). The
queue file keeps none of the hub's (`session.save_persisted_queue`), which
it would give back as text, to go as the user's: what carries one across a
restart is its record -- the loop's (`wakeup_store`), the resume's
(`limit_resume`) -- which stays on disk while it is on its way and wanted,
and from which the hub's next start reopens the session and re-arms it,
judged as it is then. One function keeps it so (`_records_follow_their_way`),
called wherever that can change -- as a listener of the queue, from
`_judge`, from `run_turn` as it lets go of what it took (sent or not: nothing
is awaited between that and the send), and from `_take_session_id` -- and
it remembers the session each record was kept under
(`_wakeup_kept_under`, `_limit_kept_under`): off its way (sent, dropped,
taken out of the queue by the panel's delete, edit, merge or send or by
`/queue`, judged unwanted, superseded, or cleared with its conversation),
the record is erased under that session, not the one the bridge runs by
then; across a trim's new id it moves with the conversation; a resume
wanted again (`/resume-after-limit on`) has it written again, from the
reset it carries (`HubPrompt.resets_at`). A record a timer has pending is
the timer's, left be. The queue pop names what it takes (`_prompt_taken`)
before taking it out, which the listener reads. A bridge that is stopping
erases none: a hub's exit keeps them (`forget=False`), and a session's own
stop erases them as it cancels. A crash in the moment between a prompt's
send and its record's removal landing (a file lane, settled on every clean
exit) leaves the record, and the next start sends it once more: for a
resume, `_limit_on_open`'s look at the transcript drops it; a loop's
wakeup goes again. Nor
does one keep a failing connect retrying past its attempts, which only a
prompt somebody queued does. What is shown of it in the chat is
shown as it is sent (`run_turn`, an `injected_prompt` after the send, not a
`user_message` at the pop), so one dropped on its way was never shown and
needs no word; while it waits it is in the queue panel. Nor does taking one
for a turn clear the "api-error" flag (`_take_attention`), which only the
user's message does.

It is **on its way** while it is among the queued prompts or taken from
them by a turn of ours that has yet to send it (`_prompt_taken`, from the
queue pop, whose own awaits are moments a turn of the CLI's can end in, to
the send or the drop) -- read there, at the point of use
(`_on_their_way`), not kept beside the queue: whatever takes one out of the
queue (the panel's delete, edit or merge, `/queue drop`, `/queue clear`)
takes it off its way without telling anything, as the queue's own pokes
need no writer to remember them. Its turn's waits (`_make_ready_to_send`)
can wait out a turn the CLI runs by itself, in which the model may go on
with the loop and schedule the next wakeup, or carry the session on past a
resume. So `run_turn` reads what was said of it (`_unwanted`) as it comes
up, before anything is done for it, and again after the waits, with
nothing awaited between that and the send; and `_make_ready_to_send`
restarts nothing for a compaction for one that is not to go. A wakeup on
its way is "superseded" wherever the pending one is cancelled
(`_cancel_wakeup`): a turn of ours starting -- if the model still wants
the loop it schedules the next in that turn, so one queued behind the
user's prompt does not go after it -- the loop armed again, or stopped
(`/loop off`, `ScheduleWakeup(stop=true)`), or the session closed; not the
hub going down (`forget=False`), which ends neither the wakeup nor its
loop. An interrupt while one is on its way puts it off a deferral (it is
armed again for `WAKEUP_MIN_DELAY`, which supersedes it) rather than have
it go straight after the interrupt -- unless something superseded it
already: an interrupt takes the session over, though not the loop, which
`/loop off` ends. A `/clear`, or a CLI that starts another session, takes
what is on its way out of the queue (by place: the user's prompt in the
same words stays) and marks one a turn of ours has taken "cleared"
(`_new_conversation`): neither is sent into a conversation it was not made
for -- a resume would repeat the wiped one's last prompt.

`tests/test_compacting_status.py` pins both halves (13 tests, each verified
against a mutant: the ranking removed, the change-guard removed, the stale-clear
removed, the deferral removed, the deferral turned into a drop, and the
self-cancel guard removed).

**A loop that could not be stopped — by the agent or the operator.** An agent
reported: *"No cron job exists and I've stopped the dynamic loop twice, so these
wakeups are coming from outside my control — you may need to end the /loop on
your end."* It was right on both counts, and neither party had a way out.

The premise is that the CLI does not act on `ScheduleWakeup` in streaming mode,
so orchestrator2 runs the timer itself: it intercepts the tool call, arms an
`asyncio` timer, and later injects the prompt as a user message. That makes the
loop a piece of *hub* state sitting outside the conversation — the agent sees
only its own tool call, and the operator saw nothing at all. Two bugs followed
from that arrangement, both in `_maybe_arm_wakeup` / `_wakeup_timer`:

- **`stop: true` armed a loop instead of ending one.** The tool documents that
  stopping means calling it with `stop: true` and *every other field omitted*.
  The handler read `delaySeconds` and `prompt` and never read `stop`, so the
  omitted delay fell to its 60 s default and the omitted prompt resolved to
  `WAKEUP_RESOLVED_PROMPT`. Asking to stop armed a fresh 60 s wakeup. The agent
  stopping "twice" armed it twice — its own escape hatch was the accelerator.
- **The mid-turn deferral re-armed forever.** The deferral above re-armed
  unconditionally, so a session that stayed busy re-armed every 60 s with no
  limit. `orchestrator2.log` carried the matching pair (`wakeup fired mid-turn —
  deferring 60s` / `wakeup armed: delay=60s`) on repeat.

Both are fixed, and the second fix has a shape worth stating: a deferral is a
*courtesy to a working session*, not a promise to deliver. After
`WAKEUP_MAX_DEFERS` (10) consecutive deferrals the wakeup is **dropped** and
logged, because ten straight busy checks mean the session is working, which is
the very condition the loop exists to restore. `_arm_wakeup` takes
`_keep_defers=True` on the deferral path so re-arming does not reset the counter
it is supposed to be bounded by — without that the bound is unreachable, which
is the mutation `loop`/#5 pins.

The surfacing half is **`/loop`** (`server._handle_loop`, `commands.classify`,
`sdk_bridge.loop_status`/`stop_loop`/`start_loop`):

| `/loop` | show whether one is armed, when it fires, how many times it has been deferred, and how to stop it |
| `/loop off` (also `stop`, `cancel`, `end`, `0`) | cancel it, and record that it was cancelled |
| `/loop on` | arm one at `WAKEUP_DEFAULT_DELAY` |
| `/loop <seconds>` | arm one, clamped to the tool's documented 60–3600 s and **saying so** when it clamps |

Two details are load-bearing rather than cosmetic. `0` is a stop word, not a
duration — read as a duration it would clamp *up* to the 60 s floor, so the
plainest way to ask for no loop would arm the fastest one available. And
`stop_loop` sets `_loop_stopped`, which `/loop` reports as `not armed
(stopped)`: an operator who just typed `/loop off` needs to distinguish a loop
they ended from one that was never there, since removing exactly that doubt is
the command's purpose. Stopping and arming **broadcast** (they change what the
session will do next, so every viewer must see it); a status query answers only
the tab that asked.

`tests/test_loop_control.py` (39 tests) and two mutation targets, `loop`
(`sdk_bridge.py`, 11 mutations) and `loop-server` (`server.py`, 8), pin all of
it — including both original bugs restored verbatim. The `loop-server` sweep
was worth its own run: five of its eight mutations survived the first pass,
each a real gap (`/loop 0` arming, the audience of every reply, the
stopped/never-armed distinction, and the `--no-wakeup` message), and the tests
that close them were written from the survivors.

**Thinking blocks.** Models newer than `claude-opus-4-6` return *encrypted*
reasoning: the `thinking` block carries a `signature` but an empty `thinking`
string, and no `thinking_delta` ever streams. Those blocks are still surfaced —
rendered as `💭 Thinking (hidden by model)`, non-expandable — in the live turn
(both dispatcher and `run_turn` paths), in history replay (`session.py`), and in
the tool-detail view (`tool_manager.py`), so the three stay consistent.

*Why it's empty, and whether it can be recovered* (checked against the Claude
Code source and measured, 2026-08-14): this is an API-side policy, not an SDK
artefact and not a missing option on our side. The raw chain of thought is
withheld and the signature becomes a short handle — 764–792 B for
`opus-4-8`/`opus-5` versus ~4200 B for `opus-4-6`, whose text *does* arrive — so
the model can resume its own reasoning without the client ever seeing it.
Measured across 51 session files: ~101 000 thinking blocks on `opus-4-8`,
`opus-5`, `sonnet-5` and `fable-5`, none with text; only `opus-4-5`/`opus-4-6`
have any. Two live checks against CLI 2.1.228 both came back empty: plain
`claude -p`, and `CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING=1 MAX_THINKING_TOKENS=4000`
(so it isn't the adaptive-vs-budget thinking switch either).

The readable path that does exist upstream is a *summary*, not the CoT:
Claude Code sends the `redact-thinking-2026-02-12` beta to skip an API-side
summariser, but only for **interactive** sessions and only when settings.json
doesn't set `showThinkingSummaries: true` (`src/utils/betas.ts`). Print/SDK
sessions — ours — never send that header and still get empty blocks, so there is
no header we're failing to ask for.

What *is* reliably available is the fact and duration of thinking: the block
still arrives, and the TUI drives its `thinking…` / `thought for Ns` spinner
purely off `content_block_start` (`src/utils/messages.ts`), never off content.
If we ever want parity with what a TUI user actually sees, that's the signal to
use — not the text.

---

## 6e. A turn the CLI reports as interrupted

When the CLI resumes a session whose last turn was cut off mid-flight, its
conversation-recovery layer appends a **synthetic** user message —
`"Continue from where you left off."`, flagged `isMeta` — plus an assistant
sentinel, `"No response requested."`, so the transcript stays API-valid if
nothing acts on it. `CLAUDE_CODE_RESUME_INTERRUPTED_TURN` makes it act: remove
the pair, run the turn. (Interactively the user is offered the choice;
non-interactively there is no chooser.) The CLI reads it as a boolean.

**Who finishes the turn: whoever was watching it run.** From 2026-09-06 the
variable was set on every connect: without it, history drew the pair as a
prompt the user never typed answered by a refusal, and the work was abandoned.
But it meant that *opening* a session set it working with nobody having asked.
Reported 2026-09-29: *"sessions would often start working automatically when
i resumed them, when i don't think they had had anything scheduled, and
without showing me the prompt that caused it"*. The hub log said why: 17
sessions opened by one hub were sent another launch's `--initial-prompt` (§ *A
launch's `--initial-prompt`*), and 11 cut-off turns were finished by the CLI,
none of them announced — the prompt went out first and disarmed the notice
below. Asked what a resumed session should do: *wait for me*.

So `_make_options(resume_id, recovering=)` sets it to `"1"` only for:

- a **recovery**: `reconnect()` when a turn was running here as the CLI went —
  it died under the turn, or a stuck turn is reconnected (`/connect`). The
  turn is one the user was watching run, and nobody opened anything. A death
  is recorded when it is noticed (`_note_transport_death` sets
  `_turn_cut_short`), because the turn has unwound by the time the reconnect
  runs. `/model`, `/effort` and a CLI recycle reconnect too, but they wait for
  a quiet moment, so they are not recoveries: a turn left waiting when the
  session was opened is not finished by a model switch;
- a **`/move`** (`_create_runtime(resume_interrupted_turn=True)`), which cut
  the turn itself, and the original reopened when a move fails;
- the reconnect that **lets go of a model the API refused**
  (`_rerun_refused_turn`, §6 "A model the account cannot use"): the turn was
  refused, not run, and is run again on the account's default;
- an open under **`--resume-interrupted-turn`**, the old behaviour, for a hub
  or for one launch (it is in the hand-over, `_hub_launch_kwargs`).

Everything else — the runtime's first connect, a `/resume` switch — sets it to
`"0"`, explicitly, so an inherited `"1"` cannot turn it back on.

**The tab says the turn is waiting.** Before the new CLI starts,
`connect()` reads the transcript's end (`session.cut_off_turn`), and once the
connect has worked `_announce_on_open` says what it found through
`_post_open_notice` (§ *Background work that died with the session*):
*"This session's last turn was cut off at 2:45 AM, while running Write. It
began when a background task finished (Sep 28, 7:29 PM). It won't carry on by
itself: send "continue" to pick it up where it stopped."*

The CLI's own test cannot be asked: it runs inside the CLI and says nothing on
the stream, and with the variable off it writes its pair only **when the next
prompt goes out**, stamped with the resume's time (measured on the 2026-08-29
transcripts). So `cut_off_turn` reads the tail the way the CLI's test does,
simplified: the last word is a tool call with no result (`phase: "tool"`), a
tool result or prompt the model never answered (`phase: "reply"`), or a prompt
queued mid-turn. A finished reply, a turn that ended on an API error (the user
saw it; the CLI would have re-run it — OS C and OS D on 2026-09-27 re-ran into
the weekly limit), a meta message (a peer's), a compaction summary, and a
command's records are not cut off. What an *earlier* resume wrote — its
placeholder pair, its report of dead tasks — is looked past, so a session
opened and closed again without a word still says so. The prompt that started
the turn is found further back when the tail does not hold it (a lane's turn
can run for hours; `TURN_START_SEARCH_BYTES`, parsing only user records):
~100 ms on a 160 MB transcript. Run on the report's 11 pickups, it flags the 3
that were cut off mid-turn, and none of the 8 that had ended on the weekly
limit -- which the CLI re-ran every time the session was opened, straight into
the limit again.

**History draws the pair as what it is.** The transcript is left verbatim — an
earlier fix that filtered the pair out of the replay was reverted on request:
hiding records makes the next diagnosis harder. But the `isMeta` prompt is
drawn as the harness's (a collapsed injected prompt), and the `<synthetic>`
placeholder as a note — *"The session was cut off here, before this was
answered, and the turn was not picked back up."* — not as the model refusing.
A prompt the user typed, or a reply the model wrote, that happens to say the
same is untouched.

**Counter-intuitive when diagnosing:** the pair is the *last* thing in the
transcript, so it reads as a parting shot from the dying process. It is
written by the *new* one — as its connect completes when it runs the turn, or
with the next prompt when it does not — and carries the resume's time either
way. Aligning the transcript's UTC stamps against `orchestrator2.log`'s local
ones takes the four-hour offset into account. See `resolved-issues.md`,
*A phantom "Continue from where you left off." on resume*.

**A finished turn is announced.** When the CLI does finish one, a session
starts producing output with nobody having typed anything. Reported
2026-09-16 as "it was apparently still doing a turn, even though the tab had
been closed for a long time". `_begin_ghost_turn_if_needed()` emits a one-time
`system_msg` — *"Continuing a turn that was interrupted before this session
was last closed. Nothing was sent from here…"* — and names the interrupt
button, because the work may be old and no longer wanted.

The signal is `_unprompted_resume_pending`, a single flag with three
touchpoints: `_make_options()` arms it when the connect carries `resume=` *and
finishes a cut-off turn*, `run_turn()` clears it the moment a prompt goes out
-- as it sends, not as it starts: its waits can wait out the very turn the CLI
is finishing, which must still be announced -- and the ghost-turn path
consumes it. So it is true in exactly one window —
*connected to finish a turn, have not asked for anything yet* — and a stream
arriving in that window has no other possible author. That distinction matters
because the **common** ghost turn is a background task's `<task-notification>`
waking the model mid-session, and telling that user their turn had been
interrupted would be a lie repeated several times a session; for the same
reason an opened session, which finishes nothing, never arms it. A reconnect
re-arms it, since transport death mid-turn produces the same surprise and owes
the same explanation. The `ghost turn begin` log line carries
`resumed_interrupted_turn=`, and `connect:` says whether a cut-off turn is
finished or waits.

Tests: `tests/test_resume_interrupted_turn.py`, `tests/test_cut_off_turn.py`,
`tests/test_resumed_turn_notice.py`; mutation targets `resumeturn`,
`resumenotice`, `cutoff-session`, `cutoff-bridge`, `cutoff-server`,
`cutoff-config`.

### Background tasks that never end

A background task leaves the panel when the CLI says it finished. When the CLI
never says so the row stays forever, and **every hub process accumulates them**
— measured across the log, 12 of 5,577 started in one, 7 of 13,074 in another,
2 within the first 277 of a freshly restarted one. Roughly one task in a
thousand, permanent and cumulative, which is why the panel is reliably wrong by
a row or two even though the per-task rate is tiny. *An event rate is the wrong
statistic for an error that never self-heals.*

**The rows are not stale bookkeeping — they are real hung processes.** Reported
2026-09-16 against a session the model considered finished; the task was still
there in the OS:

```
pid 34752  started 16:27:15  cpu_time=0.0s  status=running
    grep -rliE "[d]:.github" --include=*.bat ... .
```

Zero CPU in twenty minutes, output file frozen at 50 bytes since three seconds
before the task was even registered. The CLI sent no completion because there
was none; the model had read the partial output file directly and moved on. The
panel, the CLI and the model were each telling the truth about different
things, and the disagreement was an abandoned hung process nobody could see.

`bg_stall.py` therefore does **not** decide a task is finished — it never
removes a row or invents a completion. It decides whether a task is still
*doing* anything, which is answerable from these signals:

- **output** — the CLI streams a shell task's stdout to
  `<temp>/claude/<project folder>/<session>/tasks/<task id>.output`; a
  size/mtime that has not moved is a task producing nothing. The path is the
  one the task's starting tool result states ("Output is being written to:
  …", or for a background agent's launch "output_file: …",
  `bg_stall.stated_output_path`), recorded once on the entry
  (`output_path`): by `tool_manager.complete_tool` when the result arrives
  after `task_started`, by the `task_started` handler from `tool_history` when
  it arrived before. It is the CLI's own word, right whatever its temp root
  and folder naming — even under a `CLAUDE_CODE_TMPDIR` set only in an
  account's `settings.json`, which the hub cannot see. A task whose result
  states none (a monitor), or a path with no file there, is searched for
  (`bg_stall.find_task_output`): the project folder's name cannot be derived
  from the cwd (current builds use an opaque hash, older ones the sanitised
  cwd, and a cwd on a drive mapped to a share resolves to a name the CLI never
  used), so any folder is accepted, and the session id and task id together
  pick the file out, even where one session has a folder under two names.
  `<temp>` is chosen as the CLI chooses it: `CLAUDE_CODE_TMPDIR`, else Node's
  `os.tmpdir()` on Windows (`TEMP`, `TMP`, `%SystemRoot%\temp`, names matched
  without regard to case — not Python's order, which reads `TMPDIR` first),
  else `/tmp` and `claude-<uid>`. The search lists every project folder the
  CLI ever made — once per probe, for all the tasks it looks for — so a task
  is searched for on its first `OUTPUT_SEARCH_PROBES` (4) probes only: the
  CLI creates the file as the task starts. A background agent's output file
  is no use here: it is an empty placeholder until the CLI links it to the
  agent's transcript, after the agent stops;
- **progress** — the CLI's `task_progress` messages (`last_progress_at`),
  which it sends for a background agent at every tool call. Counted only for
  a task with no process to sample: an agent has no command line to match a
  process by and no live output file, so without these the panel would call
  a working agent silent, while for a task whose process we can see, CPU and
  I/O decide, and a progress report must not keep a hung one from being
  called stalled;
- **CPU** — the task's process tree, summed. The descendants matter: what we
  match is the task's *shell*, and a shell sleeps while a child compiles or
  runs tests, so reading it alone reports a flat zero for a task working hard.
- **Disk I/O** — read/write *operation counts* for the same tree. CPU misses a
  whole class of work: copying a large file, walking a huge tree or pulling
  over the network burns almost no CPU and may write nothing to the task's own
  output file for minutes. Counted in operations rather than bytes, because a
  task re-reading the same cached page makes no byte progress but is
  unmistakably alive. This is also what separates *doing* I/O from being
  *blocked* on it — the reported grep was the latter, and its counters were as
  still as its CPU.

The process is found among the CLI's descendants by matching the recorded
command, **normalised on both sides** — the CLI wraps it in shell-snapshot
sourcing and `eval 'cd "..." && <command>'`, and those layers strip quotes,
flip slashes and flatten newlines. When several processes match they are the
task's own wrapper chain, and the *outermost* is taken: the activity sample
sums a subtree, so the ancestor covers every layer exactly once.

All three of those facts came from probing live tasks rather than fixtures. A
fixture-only suite had the shell at fault (single process, so the descendant
sum looked unnecessary), the match passing (hand-written command lines are not
wrapped), and the outermost-vs-innermost choice backwards.

Only when **every signal** has been still for `STALL_AFTER_S` (300 s, the same
bar as the idle grace) is a task `STALLED`. If the process cannot be identified the
CPU half is unprovable, so the worst said is `QUIET`, which annotates and
changes nothing — "I lost track of it" is a statement about us, not the task.
Guessing the other way would reintroduce the failure this project keeps
re-learning: a session that *is* working, reaped because it looked idle.

A background agent (`task_type` `local_agent`) is always in that position: it
has no command line, so it is never `STALLED`, only `QUIET` when its progress
messages have stopped. Its row exists only while it is taking steps (model
requests and tool calls), not while it waits for a job of its own: when it
stops to wait for a background job, the CLI reports the agent *completed*, the
job's own row holds the gates meanwhile (and is judged like any other job),
and the agent is reported *started* again, under the same task id, when the
job's end wakes it. The Agent tool's own result, which for a background agent
arrives at once ("Async agent launched…"), must not end that row:
`complete_tool` clears the rows left under a Task or Agent tool use when it
finishes, but not after a launch, when the row under it is the live agent's.
The CLI sends that result as a list of text blocks, which the SDK passes on as
dicts (`{"type": "text", "text": …}`), as it does an MCP tool's result. One
reader takes the text out of such content for the live chat and for history
alike, `tool_manager.content_text`, so the two cannot disagree about a shape.
Read as nothing (until 2026-12-15), the launch went unrecognised and the row
with it, at once, and every such result was drawn empty live while a reload
showed it.

A running row also says what the task is doing, in the CLI's words: its
latest `task_progress` description (`activity`, e.g. "Running
mcp__playwright__browser_close"), on a line of its own under the row, so that
neither it nor the task's name squeezes the other out of a narrow panel. It
stays beside any stall note -- what a quiet task was last doing is the useful
half of the note. It changes at every step of an agent, so it is written
into its line in place (`panels.js _patchBgActivity`) and kept out of the
signature whose change rebuilds the panel, which would lose a selection in
an open command and a click in flight. For a background agent this and what
it says (`--bg-agent-messages`) are all the session shows of its work (see
"A background agent's messages are not a turn of the session"). A task ends at whichever comes first of its
`task_notification` and a `task_updated` with an ending status
(`TASK_END_STATUSES`, the SDK's terminal ones: "killed" is what the CLI
sends for a task it was asked to stop, and the notification after it is
sometimes left out). The later of the two is a duplicate, so what a task
wrote, when the message that ended it names no output file (a patch never
does), is read from the one its start stated, bounded as "What a
finished background task's row shows" says. An ended task is drawn as it
ended, in the panel (✓, ✗, or ◼ for a stop, "killed" included, with how long
it ran: the hub sends seconds, which `panels.js _ranFor` writes as the page's
clock, and nothing under a second, which would read as a stopped clock) and
in the chat ("Background task stopped").

**What STALLED changes is holds, not rows.** Nine places let background work
defer something. Eight are in the bridge — the CLI restart for a new
compaction, a CLI recycle, a deferred reconnect (`/model`) and its flush, the
bg-done bell at the end of a task's turn, the `bg-all-done` wakeup, the rolling
context trim and bg-wait parking — and all eight go through
`SDKBridge._active_bg_tasks()`, with a test pinning the count so another
reading the raw registry can't quietly appear. The ninth, the hub's idle
teardown, calls `bg_stall.active_tasks` directly. This matters most for the idle
teardown, whose deferral is deliberately *unbounded*: "a session that keeps
working is succeeding at its job" is right, and exactly why a task burning no
CPU must not count — it would pin the runtime until the hub died.

The row itself stays, annotated with what was observed (`no output or CPU for
20m`) rather than a verdict (`hung`) — the first is checkable by the reader,
the second is a conclusion we cannot reach for a task that may be blocked on
something about to arrive. Every running row has a ✕ (`POST /api/bg/kill`,
`SDKBridge.kill_bg_task`), and the row's `stop_with` says how it stops the
task. A row whose process was identified (`"process"`) has its process tree
killed, after checking the recorded `create_time` so a recycled pid can't be
shot. Any other (`"cli"`) -- a background agent has no process of its own --
is stopped by the CLI: the SDK's `stop_task` control request, which ends an
agent with its own jobs, and reports the end on the stream, which closes the
row (measured: the same millisecond). The row reads "stopping" meanwhile,
with no ✕ to ask the CLI again -- though a process found meanwhile can be
killed -- or "the CLI could not stop it"; still there `STOP_GRACE_S` (30 s)
later, it reads "the CLI has not stopped it" and has its ✕ back
(`_stop_not_landed`). The ✕ asks first: what the task has not reported is
lost with it, and the button, shown on hover, is easy to hit unseen with a
tap. **Nothing kills on a timer**: the panel reports and the
person reading it decides.

The 2 s status ticker drives the probe, rate-limited to `BG_PROBE_INTERVAL_S`
(15 s) and run in a thread — the Windows process-tree walk is not free, and it
shares an event loop with token streaming.

Tests: `tests/test_bg_stall.py`, and for the row's activity and ✕
`tests/test_background_agent_stream.py`, `tests/bg_panel.test.js` and
`tests/bg_complete.test.js`; mutation targets `bgstall`, `bgstall-probe`,
`bgstall-tools`, `bgstall-wire`, `bgagent-state`, `bgpanel`, `bgchat`.

### `/btw` — a forked side conversation

`/btw <question>` asks something **while** the session works. A turn owns the
one main CLI, so the answer cannot come from it; instead a second
`ClaudeSDKClient` is connected with `resume=<current sid>` and
`fork_session=True`, which the SDK documents as *"resumed sessions fork to a
new session ID rather than continuing the previous one"*. Same context, new
session id, original transcript untouched, and genuinely concurrent — a
separate CLI process the live turn never learns about.

Verified end-to-end against a throwaway session rather than trusting the flag:
the fork got a new id, answered from context (it recalled a codeword planted in
the base conversation), and the base transcript was **byte-identical** before
and after.

It runs off the worker entirely (`SDKBridge.run_btw` → an `asyncio.Task`), so
nothing about it touches the turn in flight. `server.py` routes `btw` straight
there; it falls back to the old event-queue path only when there is nothing to
fork (a session with no id yet), where it behaves as it always did — an
ordinary prompt at the front of the queue.

**The fork may not change anything.** Two agents in one working tree at the same
time is the hazard: the live turn may be mid-edit on the very files an aside
would touch, and neither would know. So `BTW_DISALLOWED_TOOLS` removes the
mutating set — including `Bash`, despite its read-only uses, because it is the
one tool that can write anything at all. Read/Grep/Glob stay, since answering
"which file did you mean?" is the point. With nothing dangerous left to
approve, it runs `bypassPermissions`: nobody is watching a fork, and a
permission prompt it cannot deliver would hang the aside forever.

**That block is by tool name, and is not airtight.** `disallowed_tools` names
the built-ins; MCP tools loaded from the user's own settings (`setting_sources`
is inherited so the fork sees the same project context) are not covered, and a
write-capable MCP server would still be reachable. Restricting to a whitelist
would not help: `allowed_tools` is a permission *auto-approve* list in this
CLI, not a restriction. So the accurate claim is "cannot edit files or run
Bash", not "read-only".

**It is told what it is.** `BTW_PREAMBLE` says the real session is still
running and that it must not continue, resume or redo the task it can see. A
fork of a session mid-task otherwise reads its own transcript, concludes there
is a job in progress, and starts doing it — in a context whose edits are
disabled, so it would fail confusingly instead of answering. It also carries
`CLAUDE_CODE_RESUME_INTERRUPTED_TURN=0`, because the main session's opt-in to
finishing interrupted turns is the last thing an aside should inherit.

**A fork is not a holder.** The forked CLI is launched with
`--resume <the same session id>`, which is exactly what
`proc_guard.find_foreign_claude_for_session` scans for to detect "something
else is already driving this conversation" — and that scan is what *stops a
session opening*, so a false positive is not cosmetic. Our own tree is
excluded, so a hub never trips its own guard; but another hub scanning during
the seconds an aside lives would have seen the session as held elsewhere. Both
scanners (the duplicate check and the holder map the lobby reads) now skip
processes carrying `--fork-session`, via `_is_session_fork`. It is matched as
an *argument*, never as a substring of the joined line — same rule the
`--resume` pair match follows, so a session whose prompt happens to discuss the
flag is not waved through. The flag name is pinned against the SDK source
(`cmd.append("--fork-session")`) rather than assumed, because a filter watching
for the wrong spelling fails silently and looks like it works.

**Housekeeping.** A fork is a real session on disk, so its transcript is deleted
once it answers — otherwise every aside leaves a stub conversation in `/resume`
and the lobby forever. The delete refuses to touch anything whose id matches
the live session's. Only one `/btw` runs at a time: each is a CLI process and a
full transcript load, on a runtime that already recycles the CLI for leaking
memory.

**In the UI** it renders inline, where it was asked, but visually apart — an
accented block labelled `/btw`, with the question and the streamed answer, and
a note that the session itself never saw it. Folding a fork's reply into the
transcript unmarked would be worse than not having the feature: you would be
reading answers to a question the session never received. It is live-only —
nothing of it is in this session's history, so there is nothing to replay.

Tests: `tests/test_btw_fork.py`; mutation target `btwfork`.

### A prompt sent during a ghost turn

A ghost turn sets `state.busy` but **not** `turn_active`, which means the
worker is parked in `_await_next_prompt()` — looking idle — while the CLI is
mid-answer. That gap swallowed a prompt (reported 2026-09-16: *"it showed it
sent as a 'You:' message, but it just kept working and never answered me"*).

Routing was never the problem. `server.py` checks `state.busy` and correctly
queued the prompt. The queue poke then woke the parked worker, which popped it
— echoing it as `You:` — and started a turn on top of the live stream. That
turn consumed the **ghost turn's** terminating ResultMessage (logged with the
ghost turn's 1159 s elapsed, not its own) and exited "normally" having answered
nothing.

The prompt itself was **discarded by the CLI**, not merely delayed: its
transcript shows `queue-operation enqueue` at 12:59:14.189Z and
`queue-operation remove` with `reason: "absorbed_mid_turn"` at 13:06:17.594Z,
and no `user` record for it anywhere. A prompt handed to a CLI that is already
streaming can be absorbed into the running turn and dropped — which is why the
fix is to not send it, rather than to send it and wait.

`_await_interrupt_settled` already guarded this exact race when an *interrupt*
caused it. Nothing guarded it when a background task did.

The fix is one decline: **do not pop a queued prompt while `state.busy`**.
It was first made in the `wakeup` branch of `_await_next_prompt()`, beside
the `state.connecting` one. Since 2026-10-23 it lives in the pop itself
(`_held_by_a_turn`, asked before and after the settle), so every caller gets
it. Asking first means a worker poked during a ghost turn declines at once,
instead of sleeping out the settle while a quit or a `/model` waits behind it.
At a park point a real `run_turn` cannot be active (the worker would be inside
it, not parked), so `state.busy` there means "a ghost turn is streaming".
Declining leaves the prompt in the queue pane, visibly pending, instead of
echoing it into the transcript and losing it.

Declining is safe because `_end_ghost_turn()` **already** poked the worker with
`queue-edit-done` for exactly this case; that poke was written for ghost turns
that stream briefly and works unchanged for one that runs nineteen minutes. The
missing half was never the resume — it was the decline.

`run_turn` also waits on `_await_ghost_settled()` (a `_ghost_settled` event,
cleared on ghost-turn begin, set on end) next to the interrupt guard, covering
every other way in. Its timeout is 1800 s rather than the interrupt guard's 5 s
because a ghost turn is real work and starting early *is* the bug; it is finite
only so a terminator that never lands cannot wedge the session, and that case
logs loudly.

Tests: `tests/test_prompt_during_ghost_turn.py`; mutation target `ghostqueue`.

### A prompt sent as the CLI starts a turn of its own

The neighbouring race, from the other side: the ghost turn has *ended*, so
`state.busy` is False and the decline above no longer applies. But the CLI
keeps a queue of its own, separate from ours: messages from peer sessions and
background-task notifications. It starts the head of that queue the instant a
turn ends. Reported 2026-09-27 (session "OS D"), from the hub log plus the
transcript:

1. 11:41:50 — a message from peer session Lane-A arrives, and the CLI queues it.
2. 11:41:52 — the user types a prompt during a ghost turn, and we hold it.
3. 11:41:53.947 — the user's interrupt ends the ghost turn.
4. Same second — the CLI starts Lane-A's turn.
5. 11:41:53.959 — 12 ms later, we send the held prompt.
6. The CLI folds it into Lane-A's turn as a `queued_command` attachment
   ("The user sent a new message while you were working…").
7. The model answers Lane-A ("Reply sent."), and the user's question is never
   answered.

On top of that, the user saw neither half. Live, Lane-A's message was dropped.
After a reload, it appeared as a `You:` message, and the user's own message was
gone.

- **The race.** `_pop_queued_prompt`, the single exit for a queued prompt,
  waits until `TURN_END_SETTLE_S` (1.5 s) has passed since `_turn_ended_at`,
  which `_end_ghost_turn` and `run_turn`'s `finally` both set, and so does
  `connect()` (next section). A turn the CLI
  starts announces itself within milliseconds: its first message begins a
  ghost turn. The pop then returns None, which every caller treats as "wait for
  a poke", and `_end_ghost_turn` pokes when that turn is over, so the prompt gets
  a turn of its own after it.

  A prompt typed at an idle session goes straight to the worker and does not
  wait. Holding it would mean echoing it twice, and the collision needs both
  events inside the same instant.
- **Whose turn it was.** `ResultMessage.origin` is absent (or `human`) for a
  turn we started, and names the trigger otherwise (`peer`,
  `task-notification`, …). If `run_turn` ends on a result that isn't ours,
  `_announce_if_not_our_turn` says so. The wording is hedged on purpose. The CLI
  folds a waiting prompt in at the running turn's next tool call, but runs it as
  the next turn if that one ends first, and nothing on the stream says which.
- **Showing the peer's message.** `_classify_user_text` only knows harness
  prefixes, and a peer's message has none, so it was taken for the user's own
  text and skipped as an echo that never existed. It is now recognised by
  provenance (`origin.kind == "peer"`) and broadcast as `peer_message
  {name, body}`, using the decoded body the CLI provides. That happens between
  turns (where it begins the ghost turn) and inside `run_turn` alike.
  `chat.js` draws it as "✉ From <name>", as text, never markup. It is a
  boundary for activity collapsing, since it starts a turn.
- **History.** `render_session_history` reads the same `origin` from the
  record, so a peer's message is no longer drawn as the user's. It also renders
  the `queued_command` attachment — the only record the CLI keeps of a prompt it
  folded into a running turn — as the user's message, marked `mid_turn`, where
  the model saw it. Only `commandMode == "prompt"` is shown, and one whose
  `source_uuid` is also a user record is skipped so nothing shows twice.

`--replay-user-messages` would have announced the fold-in on the stream, but it
echoes every user message and changes batching. That is too broad a change to
make for this signal.

Tests: `tests/test_cli_queue_race.py`, `tests/peer_message.test.js`; mutation
targets `cliqueue-bridge`, `cliqueue-history`, `cliqueue-chat`.

### A turn the CLI runs by itself is a turn from the moment it says so

The section above assumed that a turn the CLI starts shows itself within
milliseconds. That holds for a peer's message, which the CLI streams. It does
not hold for the turn the CLI runs when a background task finishes between
turns. The CLI streams nothing at that turn's start, neither the
`<task-notification>` it gives the model nor anything else, until the model's
first output exists. Measured over 2868 such turns on 2026-10-23, that took
3.5 s at the median, 27 s at p99 and 82 s at most. For that long the session
looked idle, and everything that waits for an idle session went through the
gap into the CLI's turn:

- **The queued prompt the task's end released.** The `bg-all-done` wakeup pops
  the queue, and the settle counted only from the last turn's end.
- **A typed prompt.** `server.py` routes by `state.busy`, so it went straight
  to the CLI.
- **A loop's wakeup.** It deferred only while `state.busy`.
- **A `/model` (or `/effort`, `/thinking`) switch deferred until the tasks
  were done.** It was applied on `bg-all-done`, and its reconnect cut the task's
  turn off.

The CLI folded the prompt into the task's turn as a `queued_command`, or ran it
after that turn, and `run_turn` ended on the task's result. The hub log has
twelve of these ("run_turn ended on a turn that was not ours:
origin=task-notification"). In the 2026-10-20 one the prompt went out 0.56 s
after the task ended. Reported 2026-10-23: *"sometimes when a background task
completes and it sends a queued prompt, the background task eats up the prompt
and the model never sees it."* The bg-done bell rang into the same gap: its
10 s wait was shorter than 5% of those turns, so it rang while the model was
working.

**The CLI says when it is working, and its word is what holds things back.**
With `CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS`, which `_make_options` sets, its
`session_state_changed` says "running" the moment it starts working and
"idle" only once it has nothing left to run. Every turn it starts opens with an
`init`. Measured against CLI 2.1.280 on 2026-10-23:

- A task ends between turns: `task_updated`, then `task_notification`, then
  "running" 20 to 80 ms later, then `init`. The first output comes 3.3 s after
  that.
- Two task turns and a queued prompt, one after another: each turn's result is
  followed straight by the next one's `init`, with no "idle" in between. One
  "idle" comes at the end.
- An interrupted turn: its result (`error_during_execution`), then "idle".

So:

- **A turn of the CLI's own begins at its `init`**, between turns, while the
  CLI says "running", rather than at its first output. The `init` follows
  "running" within milliseconds, and opens each later turn too, which come with
  no "idle" between them. A ghost turn the CLI goes idle on without a result is
  closed (`_on_cli_idle`).
- **Nothing is sent to the CLI while it says "running".** That covers a queued
  prompt (`_held_by_a_turn`), a turn of ours (`_await_ghost_settled`, which
  waits on `_cli_quiet` as well as `_ghost_settled`), a deferred reconnect
  (`_reconnect_blocked`), and the reconnects that come between turns: a
  `/model`, `/effort` or `/thinking` typed during one of its turns (deferred
  by `_reconnect_or_defer` until it is idle), the memory recycle and the
  context trim (skipped until after the next turn). All three ask `_cli_free`,
  which just after a turn of ours waits a moment first, because that turn's
  "idle" may be on its way; the recycle asks again (`_cli_busy`) after
  announcing itself, before it reconnects. A loop's wakeup and the resume
  after a usage limit put themselves off for it too (`_cli_busy`), once
  they have waited out the instant after a turn's or a task's end
  (`_wait_out_cli_turn_start`; the resume asks of that instant again after
  its read of the last prompt): `run_turn` would hold either behind the
  CLI's turn, but each is for a session that is not working, and the
  wakeup's nudge would follow a turn that is the loop going on, the resume
  one the session carried on in. Waited out rather than counted as busy, the
  instant costs a second and a half, not a minute's deferral counted towards
  dropping them. Both are judged again as they would be sent, after
  `run_turn`'s waits (`_unwanted`: §6, "What the hub sends by itself", and
  §6h).
- **Nor in the instant after a task ends.** The CLI's "running" comes 20 to
  80 ms after. A turn of ours waits out `_wait_out_cli_turn_start` first, as
  a queued prompt does, so a prompt typed in that instant is not folded into
  the task's turn.
- **A turn of ours asks again with nothing awaited before it sends.** After
  its waits (an interrupt's wind-down, the settle, a turn of the CLI's) it
  awaits more before the send: the thread hop that drops a `/move`'s record
  (`_note_worked_in`), a restart for a changed compaction, the flushes of a
  pending turn end and of what came after the last result
  (`_flush_after_result`, which may hand on a task's end). A background task
  can end in any of them and the CLI begin a turn for it, or a peer's message
  begin one, and the prompt went into that turn (found 2026-12-22, looking
  for paths with the `/rename` exchange's exposure). So `run_turn` loops: the
  waits, those awaits, then `_turn_may_send` -- exactly what the waits wait
  for, so it can only fail for what came since, and they wait that out from
  the top -- and from that asking to `client.query()` it awaits nothing:
  `turn_active` is set in between, and the `turn_start` and status
  broadcasts come after the send. The compaction's restart comes after the
  asking, since it would cut off a turn the CLI is beginning, and the loop
  asks again after it; at most once a turn, and not in one that found a
  compaction-closed turn pending, which the CLI may still be continuing. A
  message the dispatcher is handed while `_flush_after_result` is under way
  joins that flush rather than wait for it, so a task's end in it is seen by
  the asking that follows. And the loop gives up, sending nothing, once the
  bridge is stopping. What is left is what no asking can reach:
  the CLI reading its own queue in the milliseconds between our write and
  its reading it (`_announce_if_not_our_turn`), and a CLI that does not say
  it is working (below), for which the asking again covers the settle and a
  turn that has shown itself, not one that has yet to.
- **A turn of the CLI's is open from its `init` to its result** (`_track_stream`,
  `_cli_turn_open`), kept by the dispatcher in stream order, and every hold
  above asks it too (`_cli_working`: "running", or a turn open; `_cli_quiet`
  is set only when neither). The CLI can go straight from one of our results
  to a turn of its own -- a background task ended during ours -- with no word
  between: that turn's `init` then reaches our turn's queue, which is no
  longer read, and the turn shows here only at its first output, seconds
  later. Without this, a prompt went into it in that gap. Its result -- with
  a ghost turn or without one -- lets what waited go, from a settle as after
  any turn's end; so does the CLI's own "idle". Nothing else is sure to end
  it: a result we stopped waiting for (an interrupt `run_turn` gave up on, a
  `/rename` that timed out) may never come, and under an inferred idle no
  "idle" will. So a turn of the CLI's open with nothing of it shown (no ghost
  turn, none of ours) is taken for over after `CLI_RUNNING_UNSEEN_S`, by the
  same watch as below -- started by an open turn as well as a "running" --
  past the first output of any turn measured. Its state and an open turn are
  forgotten together (`_forget_cli_state`: a new CLI, a wait that gave up).
- **A "running" no turn comes of is taken for "idle".** Every turn opens with
  an `init` within milliseconds of its "running", or of the result before it.
  "Running" with no turn open (no ghost turn, none of ours, none of the CLI's
  open, no connect) is the CLI waiting for its background agents: it stays in
  its run loop (`waiting_for_agents` in its source), says nothing, and says
  "idle" only when the last of them has ended (measured against 2.1.321 on
  2026-12-15: a background agent worked on after the turn that launched it,
  with no "idle" until it was gone). A background shell does not keep it so
  (the 2.1.280 measurements: "running" after a task's end means it had gone
  idle). So `_cli_running_unseen`, started by `_note_cli_state` at each
  "running", takes it for "idle" once no turn has been open for
  `TURN_END_SETTLE_S` while a background task that keeps the CLI waiting is
  open -- any but a shell: an agent is the measured one, and other kinds
  (workflows, remote agents) are not known not to -- long past any `init`
  that could be coming, and for `CLI_RUNNING_UNSEEN_S` (30 s, with a warning)
  otherwise, a path the measurements did not reach; then it runs
  `_on_cli_idle`. Everything held back would otherwise wait for every agent,
  or for good. **Taken, not said** (`_cli_idle_inferred`): the CLI is still in
  its run loop, so a turn it starts from there -- for a task's end, or for a
  prompt of ours -- opens with an `init` and no new "running"; that `init`
  still begins a ghost turn, and opens a turn of the CLI's. Only the CLI's own
  "idle" or "running" ends the inference; a "requires_action" comes in the
  middle of a run and leaves it. The log says each word the CLI says (`the
  CLI says …`).
- **After its own "idle", a message opens no turn** (`_after_cli_idle`). The
  CLI runs nothing until it says "running" again, so an assistant or user
  message then belongs to no turn: it is logged ("… after the CLI said it was
  idle, in no turn: not shown") and dropped, rather than opening a ghost turn
  nothing would end. After an *inferred* idle it does open one: the CLI is in
  its run loop, and the turn's `init` may have gone into a turn of ours. The
  message is judged as it arrives, in `_route`, and only between turns: what
  a turn's queue hands on later -- a `/rename` that met a turn of the
  model's -- came before the CLI's later words, and a turn of ours always
  gets its own output.
- **Its "idle" lets them go.** `_on_cli_idle` wakes the worker for queued
  prompts, a deferred reconnect and a `/rename`.
- **The word is noted as it arrives, whoever reads it.** `_route`, the
  dispatcher's routing, calls `_note_cli_state` for every message, and only it
  sets the state. An "idle" that comes with one of our results goes to that
  turn's queue, which stops being read at the result; and a turn reads its
  queue late, by which time the CLI may have said something newer.
  `_handle_system_message` only acts on the word, between turns (`_cli_word`
  reads it for both).
- **What a CLI that says nothing still has.** `_wait_out_cli_turn_start` waits
  `TURN_END_SETTLE_S` past the later of a turn's end and a background task's
  end (`_task_ended_at`), re-checking after each wait. Nothing holds a prompt
  back from a turn such a CLI starts by itself, so a whole turn of ours with
  no word from it is said once, as a warning in the session
  (`_say_the_cli_is_wordless`); see `known-issues.md`.
- **bg-done.** A ghost turn whose result says it was for a task
  (`origin.kind == "task-notification"`) and was not interrupted marks
  `_turn_for_task`. The bell rings at the CLI's next "idle", unless a prompt
  waits to go (not one being edited, which waits for the user) or background
  work is still running. By then the model has dealt
  with the task and the session waits for the user. The 10 s timer remains for
  a task whose end starts no turn, because "running" cancels it at once.

`_announce_if_not_our_turn` stays, for what cannot be seen coming: the
milliseconds between a prompt leaving and the CLI reading it.

Tests: `tests/test_cli_turns.py`, whose message sequences are the measured
ones, delivered through `_route`; mutation target `cliturn`.

### A background agent's messages are not a turn of the session

The CLI streams a subagent's messages on the session's own stream, each
naming the tool use that started the agent (`parent_tool_use_id`). Measured
against 2.1.321 on 2026-12-15 (a probe in a scratch directory): the turn that
launches a background agent gets the Agent tool's result ("Async agent
launched") at once and ends; the CLI then says nothing -- no "idle" -- while
the agent works, and the agent's messages keep coming, naming that tool use.
A foreground agent's tool use, by contrast, runs until the agent is done, and
the turn that started it waits on it.

Reported 2026-12-15 from two sessions. In "Unreal room 2" a background agent's
`browser_evaluate` hung on an endless loop in its own test page for 30
minutes, and the `browser_close` after it for 29 more. Its messages had been
taken for a ghost turn of the session ("SDK streaming without active
run_turn"), so for those 64 minutes the session read "working", its stuck
call was drawn as the session's own, and the user's prompt sat in the queue
("queued prompt held: a turn is under way"). In "Good Photons c" an agent the
session had just launched did the same for 94 s. In both, Ctrl+C then stopped
the agent; and the CLI, after saying "idle", sent the agent's last two
messages -- a rejected tool result and `[Request interrupted by user for tool
use]`, both naming the Agent tool use. Those opened a second ghost turn, which
nothing would ever end: no result comes for an agent, and the CLI had said
its last word. "Working" for good, the queue held for good, and seven more
presses of Ctrl+C each said "Interrupting…" and nothing else. After a reload
the page showed only the session's own history, which has none of the
agent's work (the CLI keeps that in the agent's own transcript), so the text
was the turn's closing report -- under a status still reading "working".
The same mechanism made every background agent hold its session "working"
until it finished: the session that ran this fix read so for as long as the
fix's own agent worked.

So **a subagent's message whose parent tool use is not running is taken out
of the session's stream** (`_route` → `_from_background_agent`): it neither
begins, joins nor ends a turn, and is not drawn. Which tool uses are running
is kept by the dispatcher itself, in stream order (`_track_stream`): a tool
use starts at its block, ends at its result, and a turn's result ends every
tool use in it -- an interrupted foreground agent's last words come after it.
Keeping it where `run_turn` renders tool uses would not do: a turn reads its
queue later than the dispatcher routes, so a foreground agent's first message
could be judged before its parent had been seen. Each parent whose messages
are taken out is logged once ("taking the messages of a subagent whose tool
use is over (under …)").

**Its command-running tool uses are still kept** (`_take_background_agent_message`,
at most `BG_AGENT_TOOL_USES_KEPT`, the command and the output file its result
states only -- not the result, as the session's own tool history keeps no
result either (`stated_output`; until 2026-12-16 both kept every result
whole, a file read or a build's output, to read that one path from it): a
background job the agent starts -- a dev server, a build -- is a row of the
session's background panel, reported on the session's stream, naming the
agent's own Bash tool use (measured against 2.1.321), and the row's command
and output file come from that tool use and its result (`_bg_task_history`,
`note_stated_output`). Without them its process is never found, so a hung
one could never be called STALLED and would hold idle teardown, `/model`,
the recycle and the trim for good. The row takes what it needs when the job
starts -- its command, and `agent_job` -- so nothing about it depends on the
tool use still being kept when the job ends, many of the agent's tool calls
later.

**The bg-done bell is for the session's own tasks.** It is armed only for a
task that completed or failed -- not one that was stopped, which nothing
dealt with -- and not for a job a background agent started (`agent_job`),
whose end goes to the agent, which works on. The CLI runs a turn of its own
about a stopped agent too (measured: `task_updated` "killed", `task_notification`
"stopped", then a turn for the notification): that turn rings the bell at the
next idle only if a task of the session's completed or failed since the CLI
was last idle (`_dealt_task_ends`). (The agent no longer being a ghost turn,
the session reads idle while it works, and either would otherwise ring.)

What the session shows of the agent instead is its row in the background
panel, below, with what the agent says (next). And with nothing holding the
session, a prompt sent while the agent works goes to the session at once --
once the CLI is taken for idle (the "running" bullet above): the CLI, waiting
for the agent, runs it as a turn of its own.

#### What a background agent says, in its row (`--bg-agent-messages`)

Taken out of the session's stream, the agent's **text** messages go to its row
instead (`_show_background_agent_text`, on by default): word for word, one
`bg_agent_text` message per text as the agent says it, keyed by the tool use
that started the agent (`agent`, the row's `tool_use_id`). Its thinking (a
block with no text, as the CLI sends it), its tool calls and their results are
not shown; its tool calls are counted, and each text says how many came
before it (`tools`). Measured against 2.1.321 on 2026-12-16: each of an
agent's messages carries one block; and an agent that a background agent
launched is reported as one of the session's (a `task_started` naming its own
Agent tool use, with `parent_task_id`; its end goes to the session, not to the
agent that launched it), so its texts go to a row of its own.

**What is sent, and what is kept where.** A tab is sent of each text what
the row's line shows (`tool_manager.said_preview`): its first three lines, and
no more characters than three lines of the sidebar at its widest can hold --
`SAID_PREVIEW_CHARS`, 300, worked out from `styles.css` (the sidebar's
`max-width`, the panel body's and the line's padding, the line's 11px
monospace font, whose characters are never narrower than half the font size,
and its three-line clamp; `tests/test_bg_agent_texts.py` reads each from the
stylesheet, so the two cannot drift apart) -- with `cut`, the characters left
out, and `k`, its number among the agent's own. The hub keeps in memory only
that, the agent's latest (`State.bg_agent_texts`: `last`, `count`, `tools`,
`seen`), and every text whole on disk, in the session's text store (below,
"Texts given on asking"), which a row's list reads a page at a time when it
is opened. So nothing bounds how many agents or texts are kept: none is
given up for another. Until 2026-12-16 the hub kept each agent's newest 200
texts within 64 KB, each cut at 16,000 characters, for at most 16 agents,
and sent all of it to every tab that attached; past 16 it dismissed the
oldest kept row itself, with a note in the chat -- a row "kept until
dismissed" went behind the user's back. Each text is numbered (`n`) across
the session's agents (`State.bg_agent_text_seq`), never twice -- not when an
agent's record is dropped and made again, nor after the option is turned off
and on, either of which, numbered per agent from 0, had a tab take the new
texts for ones it had and drop them. `first` and `dropped` are still sent,
for a page from before the store, which keeps what it is sent from `first`
on and says `dropped` earlier ones are not kept: it is sent the latest alone
(`first` its own `n`), and shows that and the count. The record is keyed by
the agent's tool use, not its row, and lives while the panel has a row for
the agent: an agent that stops to wait on a job of its own ends and starts
again under the same task id and tool use, its finished row kept if it said
anything; one that said nothing has a record only of its tool calls, which
goes when its finished row does (`state_to_panels_dict`). Only an agent with
a task of its own, running or ended, is kept: a foreground agent that a
background agent runs comes as a background agent's too (no turn of the
session's tracks its tool use) and has no row unless the CLI reported it a
task. `/clear` drops them, in memory and on disk (`forget_agent_texts`), and
tells the tabs to drop theirs (an empty `bg_agent_texts`).

**A finished agent that said something keeps its row until it is
dismissed.** A finished row goes at the end of its grace period,
`tool_manager.PANEL_GRACE_S` (10 s) from when it started -- at once, for a
task that ran longer --
and what an agent said went with it, its report among it. Now a finished
agent's row whose texts are kept stays (`state.bg_row_kept`, read where
finished rows expire: `state_to_panels_dict`, which the status ticker's
snapshot goes through too), marked
`kept` in the panels, until the user dismisses it with its ✕ (`POST
/api/bg/dismiss`, `SDKBridge.dismiss_bg_row`, `tool_manager.dismiss_bg_row`),
which drops its texts too. Rows that said nothing keep the grace. Dismissal is
the session's, not the tab's: the hub's state, so every tab drops the row
(`bg_agent_dismissed`, then the panels at once), a tab that attaches or
reloads never sees it, and a tab that resumes is replayed the dismissal -- a
row kept per tab would come back on every reload, and two tabs would disagree.
Nothing but the user dismisses a kept row: no bound makes room by it.
A text that comes after its agent's end puts its row
back (`show_ended_agent_row`) -- unless the user dismissed it, which is marked
on the task's record of its end, and then the text is not kept at all: kept
for no row, nothing would ever dismiss it; an agent that starts again under its old
task id loses its finished row, running again (`register_bg_task`). A
reconnect, which orphans running tasks and clears finished rows, leaves the
kept ones, and an agent it stops that said something ends there, `stopped`,
kept like any other;
`/clear` clears them; `/bg-agent-messages off`, which drops the texts, lets
them go with their grace; a hub restart keeps none of a session's State, and
these go with it. A page offers the ✕ only on a row the hub says it keeps: a
page newer than its hub sees no `kept`, and its hub has no route to dismiss
with.

**Every finished row at once.** The panel's title offers *dismiss finished*
(`.bg-dismiss-all`, made by `panels.js` just before the count, so the
counts of the panels stay in line; its clicks are not the title's, which folds
the panel) while the panel shows a finished row, kept or still in its grace,
and the hub says it can take it: `dismiss-finished` in `HUB_HEARS`, which
`attached` carries (`Panels.hubHears`) -- said once, not in every snapshot
of the panels the ticker sends.

**It asks first, in its own place, when something would be lost unread.**
Asked for 2026-12-16: a confirmation, with no threshold ("ask above N rows" is
a number to guess at and to remember) and nothing timed (a question that
takes itself back, or an undo that expires, acts on its own); and then, at the
user's suggestion, only when the dismissal would throw away something an
agent said that has never been on screen (below, "What has been on screen").
So a finished row whose agent said nothing unread goes at the first click of
its ✕, and *dismiss finished* goes at once when none of its rows' agents did;
otherwise what was clicked turns into the question (`_ask`), which says what
would be lost: "Dismiss 3 finished? 7 unread messages from 2 agents" in the
panel's title, "Dismiss? 2 unread messages" in the row, Yes / No. Only Yes
sends. The question is taken back (`_stopAsking`) by No, Escape, a press
anywhere outside it -- the two document listeners are added when it is asked
and removed when it is taken back, so an idle tab pays nothing -- and by what
it asked about changing: the set of finished rows it counted, or its row
ending again (`_offerDismissAll`, which every drawing of the panel goes
through, compares them by task and `seq` with what it counted); the question
would then not say what Yes does. What is read meanwhile, in this tab or
another, only changes the count it says -- down to none (the hub's count
from a refusal is said until the next panels, which say it too). Yes
dismisses the rows the question named, as it named them, at once: it waits
on nothing, so no row that came since can slip into it. A row's question
survives the panel being drawn again. The second click of a double click (`detail` > 1) is no
answer, as it began on the button the question took the place of; the
keyboard goes to No. No modal: it asks where the user is looking and blocks
nothing else. Considered and not taken: an undo, which needs the hub to keep
what was dismissed until something ends the undo -- a timer, or a rule about
what ends it -- and is the harder thing to explain.

The hub decides too, on what it knows (`server._unread_refusal`,
`tool_manager.unseen_in_rows`): a page that asks first sends `confirmed`,
false until the user said Yes, and a dismissal not confirmed that would throw
away unseen texts is refused, with how many and of how many agents
(`{"error": "unseen", "unseen", "agents"}`), which the page then asks with --
the rows the tab drew may be a tick behind. The page waits, before deciding
on a click, for what it has seen to be told (`_afterSeenTold`), so a text
read a moment ago does not ask -- telling again first what the hub did not
take -- and asks if the rows changed while it waited. A page from before this sends no `confirmed`, and is
dismissed for as it always was. A hub that does not keep what was seen
(`seen` not in `HUB_HEARS`) cannot say: the page then asks before every
*dismiss finished*, as the first version of this did, and a row's ✕ is one
click, as before. Tests in `tests/bg_panel.test.js` and
`tests/test_text_store.py`; mutation targets `dismissconfirm-panel`,
`textstore-server`.

One request, `POST /api/bg/dismiss-finished`, names the finished rows the tab
shows, each by task and `seq`; the hub dismisses them as the ✕ does, through
the same state (`SDKBridge.dismiss_bg_rows`, which the ✕'s route uses too):
one `bg_agent_dismissed` per row, so every tab drops it and a resuming tab is
replayed it, then the panels once. **Which rows: those the tab saw, not
whatever has finished when the hub handles the request.** A task that ends
between the click and the hub has a row the user never saw, and an agent's
report with it; dismissed unseen, the report would be lost from the panel
without having been read. A running task is never dismissed: a task that has
started again under its old id since is running, and one that has ended again
since is another ending, with another `seq` (`register_bg_task` gives each
start its own), so it is left too -- the ✕ sends its row's `seq` for the
same reason, and a page older than that sends none, which dismisses
whichever ending the task has. What a click names is what is drawn: a row's
`seq` is in the signature that decides whether the panel is drawn again, so
a task that started and ended again between two updates is drawn again. The
rows are decided at once, before anything is sent, so the tabs see them go
together; each is its own `bg_agent_dismissed`, which a page open from before
this change understands too: a message a row, each as small as the rows the
panels already carry. The control is not offered to a hub that
does not hear it, which has no route for it. Tests:
`tests/test_bg_dismiss_finished.py`, `tests/bg_panel.test.js`,
`tests/bg_agent_texts.test.js`; mutation targets `bgdismiss-tools`,
`bgdismiss-bridge`, `bgdismiss-server`, `bgdismiss-page`, `bgdismiss-panel`.

**Never with the panels.** The status ticker serialises the panels every two
seconds (`state_to_panels_dict`), an agent's row among them; the texts are
not in it, or every tick would send them again. A tab that attaches is sent,
after the `status_update` (§4, "Tab attach"), an empty `bg_agent_texts`, so
that a tab that showed another session drops that one's, then one
`bg_agent_text` an agent, its latest as its row shows it: no message grows
with how many agents there are or how much they said -- the lesson of the
60 MB `bg_complete`. Then each new text, numbered in the session's stream, so
a tab that resumes is replayed what it missed. A finished row carries its
`tool_use_id` too, so its texts stay in it while it is shown, whether it is
`kept`, and `unseen`, how many of its agent's texts have never been on screen
-- numbers, never the texts.

`panels.js` writes a new text into its row in place (`_patchAgentText`): the
latest under the row (`.panel-item-said`, cut to three lines by CSS, "…"
after it when the hub cut it), and appended to the row's list when that is
open (`.agent-log`). The line under the row stands in for the list: it is
`hidden` while the list is open, whose last item it is -- reported 2026-12-16,
the latest showed twice -- and kept up to date meanwhile, for when it closes.
An agent's row has its line and its list from the start, empty and
hidden while it has said nothing, so its first text only makes the row
open (`_canOpen`): a tab attaching to many agents, a text each, draws the
panel once, not once an agent (review: N rebuilds of N rows). Before, only
an agent's first text rebuilt the panel, to give its row the line and
the list. The list is loaded when it is opened (`_openLog`, a
`Util.TextPager`, below): the newest page, then "load earlier (N more)" at
its head, from where the last page stopped; a text said while it is open is
added, and read whole if it came cut; a text longer than a page shows its
start and "show the rest"; a page that could not be had says so and can be
asked for again. Closing the list lets go of what it loaded (`_closeLog`): a
tab holds of each agent only its row's line until a list is opened. A kept
row's ✕ (`.bg-dismiss-btn`) is always in sight, quietly. The tab keeps what
an agent said while the panel has a row for it (`_renderBg`), as the hub
does, and drops it on `bg_agent_dismissed` (`Panels.agentDismissed`):
before, it kept what 32 agents said, twice the hub's old 16. `app.js` routes
both messages to `Panels`, past the chat (whose history hold would keep them
back), and drops this tab's copy when it attaches anywhere but where it
resumes; `status.js` drops it when the status says the option is off. From a
hub that does not keep the texts on disk (`agent-texts` not in `HUB_HEARS`),
the page keeps all it is sent, as before, and its list draws from that; a
page newer than a hub with no texts at all hears neither message and shows
the rows as before; an older page drops them as unknown.

**Texts given on asking (`text_store.py`).** What a tab is sent as things
happen stays small; what the user opens is asked for then. The store is the
session State's, on disk: `<hub account>/orchestrator2/texts/<pid>-<start>-<id>/`
(the hub's pid and its process's start time, so a later process given the
same pid is not taken for it), a
directory a *kind* (`agent` for an agent's texts), a JSON-lines file a *key*
(the agent's tool use), a line a text (`n`, `k`, `text`, `tools`). Every read,
write and delete runs on one worker thread (`_IO`), in the order asked: a
page asked for after an append sees it, a delete comes after the appends
before it, and none of it holds up the event loop. A page
(`POST /api/text/page`: `kind`, `key`, and for an earlier one `before`, the
oldest `n` the tab has, and `cursor`) is the newest texts below `before` that
fit in `PAGE_CHARS` (64 K characters), read back from the end of the file a
chunk at a time -- or from `cursor`, where the page before stopped, so a page
costs what it holds, not what was said after it; a cursor that is not at a
line's start is not used. `PAGE_CHARS` is a transport bound, not a retention
one: what one answer holds, so it is parsed and drawn without a pause, and
several times what the open list (at most 40% of the window's height) shows at
once, so a second page is seldom needed; it decides how often "load earlier"
is clicked, never what is kept. A single text longer than a page comes cut,
saying by how much, and `POST /api/text/whole` (`kind`, `key`, `n`) gives it
whole -- as long as a model's reply can be, on the user's asking. Each is one
answer to one request, never a broadcast, and a key is given only if the
kind says it is the session's (`server._TEXT_KINDS`: an agent's only while
the session keeps its record). Its lifetime is the State's: a key's file
goes with its dismissed row, a kind with `/clear` and with
`/bg-agent-messages off`, the directory with its runtime's teardown and when
the hub's own tab moves to another session (`_reconfigure`) -- closing the
store at once (`TextStore.closed`), as the bridge, still stopping, may yet
take an agent's text, which would make the directory again for nothing ever
to delete; and at the hub's
start (`text_store.clean_stale`), the directories of hubs no longer running
-- a running hub's, this one's among them, are left, so it does not matter
whether a session has written before the clean runs --
as a hub restart keeps none of a session's State (the start's clean is
tested through the hub's own `lifespan`, with what else it starts made
inert: `test_the_hub_cleans_them_when_it_starts`). The page's side is
`Util.TextPager` (`static/util.js`): one list of one kind and key -- its
loaded run of texts, oldest first; `loadNewest`, `loadEarlier`, `loadWhole`;
`add` for a text said meanwhile, which a page coming later does not double.
Dropping the pager lets go of what it loaded. The store's second user is the
chat: a tool's result, or a finished task's output, too long to send with
its line is kept as a *document* -- one text, read from its start a page at a
time, by `Util.TextReader` -- §7, "A tool's output is read when its block is
opened".

Why the hub's own file and not the CLI's transcript of the agent, measured
against Claude Code 2.1.321 on 2026-12-16: the CLI keeps each subagent's
transcript at `<account>/projects/<cwd>/<session id>/subagents/agent-<task
id>.jsonl`, beside a `.meta.json` naming the Agent tool use that started it,
and the task's temporary `output_file` is a hard link to it; it outlives the
session and the temporary file. But it is the CLI's storage, laid out as one
version lays it out (an older `.meta.json` names no tool use); it is mostly
tool results -- one agent's ran to 6.6 MB, of screenshots -- so a page of an
agent's words would mean reading megabytes back; and its records are not
numbered as the hub numbers what a tab was sent, so a page could not be told
from what the tab has. The store holds exactly what the row showed, numbered
as the tab has it.

**What has been on screen.** A text counts as seen once it has been on
screen -- in its row's line or in its row's open list -- in a tab that was
itself in sight (`document.visibilityState`): at any moment, not now, as a
row shows only its latest and a text read and scrolled past is read. The
line counts only for a text the hub sent it whole: a long report's first
three lines are not the report read, and asking before it is thrown away
is the point (a deliberate narrowing of "in the row's line"). An
`IntersectionObserver` watches the lines and the list's items; in sight at
all is seen -- no dwell time, no share of it in view. A line whose text is
replaced in place while on screen sees the new one (the observer says
nothing then); what is on screen while the tab is out of sight is seen when
it comes back into sight. A line's latest seen says nothing of the texts
before it: seen is kept per text, by `k`, the text's number among its
agent's own, as ranges (`[[3, 6], [10, 10]]`: texts are only appended, so a
few ranges cover them). The page tells the hub (`POST /api/bg/seen`, by agent,
batched in a microtask, each text once), which keeps it for the session
(`tool_manager.mark_agent_seen`), so a text read in another tab, or on the
other computer, counts; the other tabs hear it with the next panels the
status ticker sends (each report broadcast, a scroll through a list would
send the panels as often, for a count that matters only to a click),
and every row says how many of its agent's texts are still `unseen`
(`state.agent_unseen`). A text never loaded into the page is unseen. Tests:
`tests/bg_panel.test.js`, `tests/test_text_store.py`; mutation targets
`seen-panel`, `seen-bridge`.

The option is per session (`State.bg_agent_messages`), one of
`config.SESSION_OPTIONS`, a session's own on/off options, which share their
plumbing: each is a field of `Config` and of `State` alike, set from the
hub's flag (`--bg-agent-messages`, `--no-bg-agent-messages`); a launch that
joins a hub hands over, in `session_options`, only those it was given
(`Config.session_options_given`), for the session it opens, open already or
not (`_hub_launch_kwargs`, `_session_options`, `api_session_launch`), and a
hub ignores a name it does not know; a slash command sets one for one
session (`state.set_session_option`, `commands._session_option_cmd`); and
`/move` takes them all along, as does the reopen of a session closed to wait
on a usage limit (its `limit_resume` record keeps them; §6h). A hub restart
does not keep them, as it keeps none of a session's State.
`/bg-agent-messages off` drops the hub's copy and, through the status
update, every tab's.

Tests: `tests/test_bg_agent_texts.py`, `tests/test_bg_agent_rows_kept.py`,
`tests/test_text_store.py`, `tests/bg_panel.test.js`,
`tests/bg_agent_texts.test.js` (the whole page); mutation targets `bgtexts`,
`bgtexts-bridge`, `bgtexts-state`, `bgtexts-config`, `bgtexts-cmd`,
`bgtexts-server`, `bgtexts-panel`, `bgtexts-page`, `bgtexts-statusjs`, for
the kept rows `bgkept`, `bgkept-state`, `bgkept-server`, `bgkept-bridge`,
`bgkept-panel`, `bgkept-page`, and for the store `textstore`,
`textstore-server`, `pager`.

#### A background agent's report, word for word (`--verbatim-agent-reports`)

Each time a background agent stops -- finished, failed, stopped, or waiting on
background work of its own -- the CLI hands the session's model a
`<task-notification>` whose `<result>` is the agent's last reply, and runs a
turn for it; the user saw only the model's account of it. With this session
option on (`config.SESSION_OPTIONS`, off by default), the hub draws the report
itself, as a block of the agent's (`agent_report`: its description, how it
stopped, whether it is interim, the text), before the model's turn about it.
Drawn by the hub rather than asked of the model: deterministic, word for word,
and free. What the hub sees, measured against 2.1.321 on 2026-12-16 (probes
in a scratch directory):

- The notification's text never comes on the stream as a message (nor, in the
  hub's whole log, as an "unclassified" user text).
- The `task_notification` system message's `summary` is, for an agent, its
  last reply, whole and word for word: 3,513 characters with `<`, `>` and `&`
  in them, equal to the agent's own last text. For a shell task it is the
  CLI's line ("Background command … completed (exit code 0)"), and no report.
- It comes a millisecond after a `task_updated` that ended the task, so it is
  the duplicate `_announce_bg_completion` ignores: the report is taken from it
  past that check (`_show_agent_report`, after the completion), for every
  stop of the agent, interim ones included.
- Nothing in it says the result is interim. The transcript's record does
  (`<summary>Agent "…" is waiting on its own background work</summary>`, and
  a `<note>`); and the CLI says so exactly when the agent stopped with a job
  of its own still running: one whose `task_started` named the agent as its
  `parent_task_id`, which the job's row now keeps. An agent the agent launched
  does not count: it reports to the session, and the record says "finished".
- The session's transcript keeps the notification as a user record
  (`origin.kind` "task-notification"), its `<result>` XML-escaped.

So the live block comes from the notification (an agent's by its row's task
type, or, for one never seen to start, by its Agent tool use in the tool
history), and the history's from the record (`session.agent_report_from_record`,
unescaped: `render_session_history(..., agent_reports=...)`, from the session's
option when the history is drawn). History reads it as the model got it
(`agent_report_from_text`): an agent's by the summary naming it, interim by
the words after its description ("is waiting on …") or the note -- not by the
description, which may say anything -- and one stopped before it said
anything, with no `<result>`, drawn empty as it is live. A notification the
CLI handed a turn that was running is recorded as a `queued_command`
attachment (`commandMode` "task-notification", from the CLI's source, not
measured), as a prompt sent then is, and drawn from there. The two are built
by one `session.agent_report`
and drawn by one `chat.js _addAgentReport`, rendered as the session's replies
are and kept out of any group of activity. A notification the CLI carried to
the next prompt without a turn of its own (`queueTranscriptOnly`) is drawn as
before. Bounded at `AGENT_REPORT_SHOWN_CHARS` (64 KB of text), `cut` saying how
much went. A page older than the hub drops the live block as unknown and skips
it in history; a page newer than its hub is sent none.

Considered and not taken: having the model quote each notification's result
in full, by an instruction appended to the system prompt. It costs tokens at
every report, and a model can paraphrase, cut or forget it.

Tests: `tests/test_agent_reports.py`, `tests/agent_report.test.js`; mutation
targets `reports`, `reports-bridge`, `reports-server`, `reports-cmd`,
`reports-config`, `reports-chat`.

A **foreground** agent's messages are its turn's, but its words are not the
session's reply: `run_turn` draws them as blocks of their own (`assistant_text`
with `delta: false`, blank ones not at all), outside the turn's streamed
reply, which the API-error and sign-in checks read -- an agent's own failed
call used to mark the session's turn an API error. Nor is its plan the
session's: a TodoWrite of an agent's does not replace the plan panel's, in a
turn of ours or one of the CLI's. How a foreground agent's steps should be
drawn (nested under its tool call, or only its result, as history does) is
open; see `known-issues.md`.

Tests: `tests/test_background_agent_stream.py`, whose sequences are the
probe's, and the shared message builders in `tests/cli_stream.py`; mutation
target `bgagent`.

### Ctrl+C on a ghost turn the CLI is not running

The CLI answers the interrupt of a turn it is running with that turn's
result, and `run_turn` stops waiting for one of ours after `INTERRUPT_QUIET_S`
(5 s) with nothing arriving. A ghost turn had no such bound: if the CLI was
not running it -- the case above, or any other way a ghost turn can be left
without its result -- an interrupt changed nothing, however often it was
pressed. Now `interrupt()` of a ghost turn has `_close_ghost_turn_if_quiet`
watch it: once nothing has shown it alive for `INTERRUPT_QUIET_S`
(`_ghost_quiet_since`: the interrupt, or a message of a turn the dispatcher
routes -- an assistant, user or result message, or a turn's own system
message, `_TURN_SYSTEM_SUBTYPES`; not a background task's news, which an
agent sends every few seconds whatever the turn does), it is closed as
abandoned, marked "interrupted", and the prompt waiting behind it is sent.
While the CLI has a turn open (`_cli_turn_open`) the wait is
`CLI_RUNNING_UNSEEN_S` instead: that turn's result would end it, however
slowly the interrupt acts, and closing it early would let the late result
end the next turn of ours -- but a result that late is not coming, and the
CLI's turn is forgotten with the ghost turn. A turn still winding down is
left alone, and so is the next one the CLI starts, which is not interrupted
(`_ghost_interrupted`, which also tells the watch, already running, which
turn it watches); one interrupted while the watch was closing another is
watched in turn. Every interrupt is logged with what it hit ("interrupt: a
ghost turn (the CLI says idle; 1 prompt(s) queued)"). `run_turn`'s wait for
an interrupted stream's end before a new turn (`_await_interrupt_settled`)
has the same bound.

### What comes after a turn's result

A turn of ours stops reading its queue at its result, but holds the stream
(`turn_active`) a moment longer while it books the turn -- a thread hop for
the cost, broadcasts. Whatever the CLI sent in that moment went into the
queue nobody would read again, and the next turn's start discarded it: a
background task's `task_updated`/`task_notification` there left its row
"running" for good (never STALLED if it was an agent, so holding `/model`,
the idle teardown and the trim), the CLI's next turn lost its `init`, and an
"idle" was only noted. So `_route` keeps what comes after a turn's result in
`_after_result` while the turn still holds the stream, and
`_flush_after_result` hands it to the between-turns path, in the order it
came, once the turn lets go: at the end of `run_turn`'s `finally` (after the
turn's own end is shown), after a `/rename` exchange, before anything claims
the stream (`run_turn`'s last await before `turn_active`, and the `/rename`
exchange's), and by `_route` itself for a message that finds it waiting. One
flush at a time (`_after_result_lock`): what arrives during one joins it, at
the end of what it hands on, so nothing overtakes what came before it -- and
nothing waits in the dispatcher's hand, unseen, while a turn of ours that
flushed asks whether it may send (it used to wait for the flush to end, and
the prompt went in the instant after a task's end it held). A message after the result is
between turns already, and judged as one as it arrives (`_after_cli_idle`).
A `/rename` exchange that meets a turn of the model's leaves what it had read
of that turn there too, ahead of the rest (*CLI-native commands are an
exchange, not a turn*). And a result a turn of ours reads that is not its own
-- the answer to a command the CLI ran before the turn's prompt -- gives back
what was set aside after it (`_reclaim_after_result`): queued for the turn
again, in order, with no await between.
Tests: `tests/test_background_agent_stream.py` ("What comes after a turn of
ours' result"); mutation target `bgagent`.

### A launch's `--initial-prompt`

Reported 2026-09-27, after the Slate OS lanes were started with
`--initial-prompt "Continue. If any background processes were running they
may be gone."`. Some lanes showed the prompt, some showed only the lost-work
notice, and a session opened with no initial prompt at all started working
on the lanes' "Continue..." (resolved-issues.md has the log).

**It belongs to the launch that gave it.** The hub's Config carries the prompt
of the launch that *started* the hub, and every other session is built from a
copy of that Config, so `_create_runtime` sets `initial_prompt` (and
`session_note`, the other one-shot input) every time, like `agent_name`. It
is never inherited. A launch that joins a running hub hands its prompt over
(`_hub_launch_kwargs`). If the session it lands on is already open, the
prompt is queued there, like a prompt typed in it: sent when the session is
next free, and not queued twice. `_reconfigure` (`/cwd`, `/resume`) clears
both one-shot inputs, except in picker mode, where the session being picked is
the launch's own. `api_restart` drops `--initial-prompt`/`-p`/`--session-note`
from the command line it re-runs. The `--detach` child keeps them, because it
is the same launch finishing in another process.

**It goes through the pending queue.** `worker_loop` appends it to
`state.queued_prompts` before connecting, rather than handing it to `run_turn`
afterwards. So it is on the panel while the session connects, and
`_pop_queued_prompt` sends it with the echo. Handed over directly, it
bypassed both echo points, and a tab that attached before the CLI wrote it to
the transcript never showed it. Prompts typed during the connect go after it.
It is not queued by a restarted worker (`skip_connect`, already delivered),
and not when the queue restored from disk already holds it (a launch that
never finished connecting, run again).

**A connect starts the settle.** A fresh CLI can start a turn of its own at
once: it re-runs a turn that was cut off, on a connect that lets it
(`CLAUDE_CODE_RESUME_INTERRUPTED_TURN`, §6e). The lanes' prompt went out
30-100 ms after connecting, into that turn. So `connect()` sets
`_turn_ended_at` exactly as a turn end does. The first queued prompt after
*any* connect waits `TURN_END_SETTLE_S`, and waits for a turn the CLI starts
inside it. That includes a reconnect, which is where the CLI still finishes a
cut-off turn. (The lost-work notice that used to collide the same way is gone:
see *Background work that died with the session*.)

Tests: `tests/test_initial_prompt.py`; mutation targets `initprompt-bridge`,
`initprompt-server`.

### CLI-native commands are an exchange, not a turn

`/rename` has to reach the running CLI (§8a, *A title is not the name…*), and
the CLI answers it by itself — measured, in under 0.1 s: `session_state_changed
running`, `init`, `AssistantMessage(model='<synthetic>', "Session renamed to:
X")`, a zero-cost `ResultMessage`, then `session_state_changed idle` *after*
the result. Neither of the two existing ways to send the CLI text fits:

* **As a turn** (`run_turn`), it would cancel a scheduled loop wakeup — a turn
  starting means the model's plan was superseded, and a rename supersedes
  nothing, in loops that run unattended — ring the turn-done bell and book a
  turn.
* **As a queued prompt**, it would be echoed as `You: /rename …` when sent, and
  *merge all* would glue the user's next prompt onto it, which the CLI would
  then take as part of the title.

So `server._forward_cli_command` calls `SDKBridge.request_cli_command(text)`:
one slot (`_pending_cli_command`, newest wins) plus a `cli-command` poke. The
slot holds a `CliCommand`: the command, and whether it is being sent again
(`resent`), which no writer can then set apart from it. The worker runs it
in `_run_pending_cli_command()` at its idle points — the top of every
`_await_next_prompt` iteration, and in `_between_turns` right after the
reconnect handling, ahead of anything that starts a turn. It reads the slot
after its last await before claiming the stream, so a rename asked for
during that await is the one sent. Until 2026-12-22 it read the command
before that await and emptied the slot after, so a rename asked for during
it was dropped. It claims the stream exactly as `run_turn` does
(`turn_active`, so the dispatcher routes the reply to it rather than
starting a ghost turn), sends the command, handles SystemMessages as a turn
would (the `init` of a session the command itself created lands here),
keeps the CLI's reply for the log, and stops at the result after it. The
reply is known by where it comes, not by its words: the first words of the
CLI's own after the command (`_cli_said`: `<synthetic>`, carrying no
`error`), so a build that words it otherwise changes nothing here -- and
it is the reply only once its result, which reports no error, says so. A
turn that got there first can open with the CLI's words too: a notice of an
API error that does not say its error (its `query.ts` makes some without).
Such a turn ends on a result that does (`ResultMessage.is_error`: both the
source and 2.1.321's bundle set it for a turn whose last message is the
CLI's notice of an API error, bar a trailing one 2.1.321 decides to skip,
its `tengu_trailing_api_error_notice_skipped`), or goes on with the model's
words; either way the words were that turn's, and go with it to the
ghost-turn path. Until 2026-12-22 the first such words were taken
for the reply whatever followed: a notice whose result reported the error
was swallowed with that result, and one the model went on after was
swallowed, the rest of its turn handed over with the command no longer owed.
The CLI's news, which is no turn (a `RateLimitEvent`), is handled as
`run_turn` handles it.

**Only when the CLI is free**: never with `state.busy` (a turn, or a ghost
turn), `state.connecting`, `turn_active`, a dead transport — or
`_cli_state == "running"`. That last one is the CLI's own
`session_state_changed`, which it sends the moment it starts *any* turn,
including one a background task's notification started — seconds before that
turn's first output flips `state.busy`. Its "idle", though, cannot be relied
on to arrive: the CLI sends it in the **same instant** as the result (measured),
so for a turn we are reading, the dispatcher routes it into `turn_msg_queue` —
which the next turn start drains unread. Waiting for it left every rename made
after a real turn pending forever; the unit tests delivered it a step later
and passed, and only the end-to-end run against the real CLI caught it. So the
result itself ends "running", in `run_turn` and in the exchange. An "idle"
that does arrive through the async path (after a ghost turn) pokes the worker
when a command is waiting, as `_end_ghost_turn` does. A connect in between is
harmless: the new CLI already starts with the name.

**A turn that got there first is handed over, not swallowed.** A turn can
reach the CLI in the instant after the exchange found it idle: a background
task's notification, a peer's message. Anything else before the reply is that
turn: the model's words, the CLI's notice of an error in it (a usage limit:
`<synthetic>` too, but carrying its `error`), or its result with nothing
before it (a turn cut off before its first output). Until 2026-12-22 any
`<synthetic>` message was taken for the reply and any result for the
command's, so a limit notice in such a turn was swallowed, and the real answer
after it drawn as the model's. The exchange lets go of the stream
(`_hand_over_the_stream`), and that message, what is
queued behind it and what came after a result among them wait, in the order
the CLI sent them, where what comes after a turn of ours' result waits
(`_after_result`, *What comes after a turn's result*), set in the same step as
the stream is let go. Whatever the dispatcher routes from then on is handled
after them. Until 2026-12-22 they were handed to `_handle_async_message` one
by one, and what the dispatcher routed during each await went straight to the
ghost path: the turn's result could end its ghost turn before the rest of
what had been handed over was drawn, and that rest opened a ghost turn
nothing ended. However else the exchange ends -- its result, its wait run
out, a failure -- what is still queued is handed over the same way, and so
are words of the CLI's it read whose result had not come: between turns
they are judged by their words. Until then it was left for the next claim
to drop: a turn's output queued as the wait ran out (Python's `wait_for`
cancels a get that has no time left before it runs, item or no item), or a
dying dispatcher's `DISPATCHER_DEAD` queued just after the result, which
then reconnected nothing.

**The command is still answered, after that turn.** The CLI drains no slash
command into a turn (its source's `query.ts` keeps them out of what a turn
takes from its queue on the way), and runs what it holds straight after the
turn, before it says "idle" (`print.ts`, `drainCommandQueue`; a prompt from
the SDK is queued `next`, ahead of a task's notification, `later`). So its
answer -- an `init`, "Session renamed to: X", a result -- comes between turns,
where it used to be drawn as the model's reply, in a ghost turn of its own.
Now an exchange that ends without reading its reply -- it met a turn, its
`CLI_COMMAND_TIMEOUT_S` ran out (a turn that got there first may show nothing
for that long: a long first thought), or it failed once the command was out
-- leaves its answer to come after. Then:

* an `init` between turns opens a ghost turn, as it does whatever is owed:
  the session shows working from it, and the turn can be interrupted and is
  closed as any ghost turn is. What it opens may be the answer, which is no
  turn: when its first output is the answer, the ghost turn is taken back
  (`_withdraw_ghost_turn`) -- not booked, no `turn_end`, the tabs told only
  that the session is not working -- and the answer's result ends the CLI's
  work as any result does. What its beginning took is given back
  (`GhostStart`): a `bg-done` ring waiting out its grace, and the `turn_end`
  a compaction left for the turn after it, its timer armed again. What the
  turn before it left stands: the bg-done it rings at idle
  (`_turn_for_task`). The CLI answers a command only between its turns, so
  the ghost turn open then is the one the answer's `init` began, and only
  such a turn, which has shown nothing yet (`_ghost_unshown`), is taken
  back: an answer amid a turn that has shown something leaves the turn to
  its result, and says so in the log. Until 2026-12-22 any ghost turn open
  was taken back, and what its beginning took was lost;
* the CLI's own words answering `/rename` (`_cli_said`, beginning "Session
  renamed to:", `_CLI_RENAMED`, or "Session is named:" when a newer rename
  landed first, `_CLI_KEPT_NEWER`: 2.1.321's two) are an answer wherever
  they come outside an exchange (`_take_late_cli_answer`): logged, not
  drawn. Whether or not one is owed, since nothing else says them: one
  still in flight when `/clear` forgot what was owed is an answer all the
  same. Here the words decide: between turns nothing else tells the answer
  from the CLI's notices, of which only some carry their `error`. An answer
  worded otherwise is drawn, as before 2026-12-22, and the command sent
  again once; a notice taken for the answer would be lost. The CLI's other
  words and the model's are drawn as ever;
* the newest command sent whose answer is unread is owed
  (`_cli_command_owed`), to be sent again should the CLI lose it -- unless
  it was sent again already, or its wait ran out: the CLI may only be slow
  to answer it, and one that never answers would hold the stream for another
  whole wait. An answer settles it (`_cli_answer_settles`) by naming its
  name -- as the one the session took, or as the one asked for that another
  session holds -- or by saying a rename newer than the command it answers
  landed first, which sending it again would undo. Named exactly: "Session
  renamed to: NAME", alone or followed by ". " and one of the CLI's warnings
  (`_CLI_RENAME_WARNINGS`), so that a longer name beginning with NAME does
  not settle it; until 2026-12-22 any name beginning "NAME. " or "NAME ("
  did. Whichever command the
  answer answers: a command the CLI lost is still sent again when an older
  one's answer comes after the exchange, and one answered is not sent again
  because an older one was lost. A name the CLI changed (it drops invisible
  characters) is not named, and is sent again once. Until 2026-12-22 the
  answers owed were a deque of commands matched to the answers by order
  alone, of which only the last entry could ever be sent again, and an
  answer was taken only while one was owed, so one in flight as `/clear`
  ran was drawn;
* the CLI's own "idle" means the answers it owes are lost: it says it only
  once it has run all it holds (`_cli_answers_lost`). An inferred one does
  not, since it may be a turn slow to show, which it still holds the
  command behind; nor does a turn of the model's, which may be the one the
  command waits behind, slow to begin -- the CLI runs its prompt hooks
  before a turn's `init`, which can then come after the exchange's wait --
  or one the CLI ran before it. Lost, the command owed is pending again,
  unless a newer one is: once, and never a third time (`CliCommand.resent`),
  since a CLI that does not answer -- a build that hands `/rename` to the
  model, a paid turn each time -- would be asked forever. The exchange
  heeds that "idle" too: one after the "running" the CLI said for the
  command ends the exchange at once, and goes with the stream, first of
  what is handed over after the words it read, for the between-turns path
  to act on -- the command lost, `_on_cli_idle` -- in the order the CLI sent
  it: what came after it, a task's end and the turn the CLI starts for it,
  is handled after it. Until 2026-12-22 the exchange acted on it itself,
  after all that, and so closed that turn unrung. An
  "idle" before any "running" is not that: a CLI taken for idle while still
  in its run loop says it once its tasks end, and only then takes the
  command up. Until 2026-12-22 the exchange held the stream for its whole
  wait there, every prompt and ghost turn with it, and then owed a command
  it never sent again; and every `init` opened no ghost turn while anything
  was owed, the count able to stay up, so a turn of the model's went
  unshown until its first output and could be taken for over before it.
  For a while after, such an `init` was held back only until its first
  output (`_cli_turn_may_be_answer`), and a turn of the model's after the
  one the command waited behind was taken for the answers' loss: the held
  turn showed idle for the whole of its first thought, could not be
  interrupted, and nothing bounded it; and a turn the CLI ran before the
  command had what was owed forgotten and the command sent again, the
  answer after it drawn;
* an answer that reaches a turn of ours is taken there too, and its result is
  not that turn's (`_reclaim_after_result`, *What comes after a turn's
  result*): an exchange that heard nothing for its whole wait (a CLI slow to
  take its input), then a prompt, which the CLI runs after the command.

A new CLI owes nothing (`connect`): the old one's queue went with it, and the
new one starts with the name. A dead dispatcher during the exchange, or met
while it hands the stream over, queues the transport-death reconnect itself,
because with `turn_active` set the dispatcher left recovery to "the turn in
progress". `/clear` drops a waiting command, and the one owed, before it
awaits anything: they named the session being wiped, and the old CLI's
"idle" meanwhile would put the one owed back. An answer that comes
meanwhile is still known by its words, and not drawn.

The exchange does not wait out the settle after a turn's or a task's end
(`_wait_out_cli_turn_start`), as a prompt does: a turn that gets there first
costs it nothing now.

Tests: `tests/test_session_name.py`; mutation targets `sessionname`,
`sessionname-cmd`, `sessionname-server`, `sessionname-disk`.

### Background work that died with the session

Recovering the turn is only half of it. If the session was running background
tasks when it was cut off, the model resumes believing they are still out
there — waiting for `<task-notification>`s that nothing can send and holding
`TaskOutput` handles that no longer resolve. Reported 2026-09-16: *"the agent
has no idea that any background tasks it had been running were aborted."*

`State.background_tasks` mirrors the CLI's registry and dies with the process,
which left three holes. `_orphan_bg_tasks()` had told the **browser** about
orphaned tasks since 2026-08 and never told the **model**; a *teardown* told
nobody at all, being wired only to the reconnect paths; and after a teardown we
did not even know, because `session.py` persisted the prompt queue and nothing
else.

So the live set is now mirrored to `<config-dir>/orchestrator2/bgtasks/`, keyed
by cwd **and** session id, written on every task start and finish
(`_save_bg_tasks`). `connect()` reads it back once for the session being
resumed (`_report_lost_bg_tasks`), announces it, and erases it — reported
once, never again. `_orphan_bg_tasks()` erases it too, so a loss announced live
is not re-announced at the next resume.

**Three save sites, and no clear site.** The record exists to outlive the
process that wrote it, so the paths that wipe the in-memory registry on the way
out — `_teardown_runtime`, `_clear_context` — must *not* save. That inversion
is the whole mechanism, and `tests/test_lost_bg_tasks.py` pins the call-site
count so a fourth save cannot quietly appear.

**It says "unknown", never "aborted".** Asked whether the registry could even be
trusted, the log says yes — 50,886 starts against 50,841 completions, ~4
unexplained — but *"running when we last heard"* is still not *"failed"*: at
04:01:34,445 on 2026-09-16 a teardown began and two tasks logged **completed**
1 s and 2 s into it. So the notice names the tasks, says the results are gone
and whether they finished is unknown. Claiming an outcome we cannot know is the
one thing that would make it worth ignoring.

**It tells the user; the CLI tells the model.** Until 2026-09-29 the loss also
went to the model, as a prompt at the head of the queue (`appendleft`). Sent
as a turn of its own, it set a session that had merely been *opened* working —
one of the causes of *"sessions would often start working automatically when i
resumed them"* (§6e). And by then it was a second account: the CLI itself now
reports, on resume, every background task the previous process left
unfinished — `<task-notification>` records with `status: stopped`, "didn't
finish before the previous session ended" — queued with `shouldQuery: false`,
so they go with the next prompt instead of starting a turn. Both CLIs in use
do it (2.1.258, bundled with the SDK, and 2.1.280). So `_report_lost_bg_tasks`
now only tells the tab, through `_post_open_notice` (below), and
`_orphan_bg_tasks` only the browser, as it always had. `/clear` is covered by
the same fact: its new CLI starts a new session, so it reports nothing to a
model that has lost all memory of starting those tasks — the browser is told.

**Said to whoever looks, when they look.** An opened session's notices — these,
and a turn left waiting (§6e) — go into `state.open_notices` as well as out to
the tabs, and `_send_initial_state` replays them after the history to any tab
that attaches later: the one that opened the session often is not there yet (a
`--resume` launch's browser tab, a tab reloading after a hub restart). A new
connect replaces them, and the next turn — ours or a ghost turn — clears them,
since from then on they are history.

**What the CLI tells the model is shown with the prompt it goes with.**
Reported 2026-10-21: the notice says the session "is told along with the next
prompt it gets", and the "You" line of that prompt showed only what was typed.
The CLI's report is a `<task-notification>` user record it writes into the
conversation on resume with `queueTranscriptOnly` (measured on 2.1.301: written
13 s before the next prompt), so it reaches the model as part of that prompt's
request; and history drops every `<task-notification>`. Such a record
(`session.is_carried_notification`) is now drawn as an injected prompt under
`CARRIED_NOTE` — in history where it sits, and live by `_show_carried` at the
first turn after a resuming connect (`_carried_unseen`), right after that
turn's prompt, or at a ghost turn's start when the CLI's own turn takes it
first. Only those after the model last spoke are shown live
(`carried_notifications`): an earlier one went with an earlier turn.

Tests: `tests/test_lost_bg_tasks.py`, `tests/test_cut_off_turn.py`,
`tests/test_carried_notifications.py`; mutation targets `lostbg`,
`lostbg-session`, `cutoff-bridge`, `cutoff-server`, `carried`,
`carried-history`.

## 6y. A resume that cannot happen

A requested resume id (`SDKBridge._initial_resume_id`, seeded by
`_create_runtime`) is consumed **only when a connect succeeds**. It used to be
cleared as soon as the options were built, which meant the first-connect retry
loop — a bare `connect()` — rebuilt options with no resume and, because an
explicit resume implies `no_continue`, opened a brand-new empty session. Every
lobby-opened session was one failed first attempt away from being silently
swapped for a blank one. `reconnect()` was never affected: it passes
`resume_id=sid` explicitly.

A resume target that does not exist is a **settled** failure, classified from
the CLI's own wording (`_is_unknown_session_error`) and handled like
`UnusableCwd`: one attempt, no retry loop, and a message listing what *can* be
resumed here (`session.describe_resumable_sessions` — newest first, capped,
scoped to the session's own account). The bogus id is cleared from
`state.session_id` so nothing keys on a session that does not exist.

`_make_options`' fresh-session branch also clears `state.expected_resume_sid`,
so a deliberately new session (`/clear`) is not reported as a failed resume.

## 6z. Which Claude Code binary runs

The Agent SDK **pins a CLI version and ships that binary in the wheel**, and
the CLI refuses models newer than itself:

```
Claude Code 2.1.259 does not support this model;
version 2.1.280 or newer is required.
```

Upgrading the SDK is the obvious response and is not reliably the answer. On
2026-09-22, when Opus 5.5 shipped, the newest SDK (0.2.157) pinned
`__cli_version__ = "2.1.277"` — still short. The `latest` release channel had
2.1.280 the same day; `stable` was on 2.1.267.

`ClaudeAgentOptions.cli_path` overrides the bundled binary and always has;
orchestrator2 simply never set it. `--cli-path PATH` now does, and
`_create_runtime(cli_path=...)` / the launch API accept a **per-session**
override — which matters because the CLI that unblocks a new model is
typically `latest` rather than `stable`, and this project has been bitten by
CLI-side behaviour repeatedly (the cache-TTL 400s, the committed-memory leak,
`absorbed_mid_turn`). One session can run the new binary while everything else
stays on the bundled one. (Until 2026-09-22 `--cli-path` on a launch that
*joined* a running hub was dropped — see §4, *Central-hub reuse*.)

**A missing binary falls back to bundled rather than failing.** A typo in a
path must not leave a session unable to connect at all; running the model an
older CLI supports is a much better outcome. It logs a warning, because
silently ignoring it presents as "my new model is *still* refused" with
nothing to explain why.

Installing a CLI by hand: the release channel is
`https://downloads.claude.ai/claude-code-releases`, with `/latest` and
`/stable` returning a bare version, `/<version>/manifest.json` carrying a
SHA-256 per platform, and `/<version>/win32-x64/claude.exe` the binary.
**Check the manifest checksum** — `claude.exe` is ~226 MiB and a truncated
download runs far enough to be confusing.

## 6a. The model list

`/model` must never **block** the event loop — which is not the same as never
fetching, though it was implemented as though it were until 2026-09-22.
`config.py` holds the cache (`_model_cache`, `_model_cache_at`), filled from
Anthropic `/v1/models` using `ANTHROPIC_API_KEY` when set, otherwise the Claude
Code OAuth token from `<config-dir>/.credentials.json`.

**`/model` with no argument refreshes before it answers.** The question it
asks is "what can I switch to?", so answering from an hour-old cache is
answering the wrong question: reported when Opus 5.5 had been out for forty
minutes and the picker still listed eleven models with no hint it was behind.
`server._refresh_models_for_show()` runs the fetch in a thread — the same way
`_model_cache_loop` already does — and is **awaited**, so the list rendered a
line later is the refreshed one. It costs at most `MODEL_SHOW_FETCH_BUDGET`
(4 s); past that, or on any error, the previous list is shown and labelled as
such.

Concurrent shows **coalesce** rather than merely serialise: the lock is held
across a freshness check (`MODEL_SHOW_COALESCE_S`, 2 s), so three tabs running
`/model` at once make one request. A lock alone would have made three
sequential requests, which is barely an improvement — caught by a test that
counted fetches rather than trusting the lock.

`server.py::_model_cache_loop()` keeps it warm: retry with exponential backoff
(30 s → 10 min) while fetching fails, then re-fetch every `MODEL_CACHE_TTL`
(1 h). Both halves matter — without retry, one transient failure at startup
pinned the process to the stale hardcoded `KNOWN_MODELS` for its whole
lifetime; without the TTL, a hub left up for days never saw a newly released
model.

**Three provenances, not two** (`config.model_list_source()`): `live` (fetched
within `MODEL_LIST_FRESH_S`, 60 s), `cache` (a real list from the API, old
enough that a release since would be missing), `builtin` (`KNOWN_MODELS`; the
API has never answered this process). `live` used to mean merely "the cache has
not aged out" — a much weaker claim, and **True in exactly the case that
misled**, which is why the picker stayed silent while showing a 41-minute-old
list.

The two failures get different warnings, because "showing the built-in list" is
alarming and correct for one and simply wrong for the other — saying it anyway
teaches the reader to ignore the banner. A silent fallback is worse than
either: it is indistinguishable from "that model doesn't exist".

Note that `/model <id>` never validates the id against the list, so any model
can be selected by name regardless of what the picker shows.

Caveat: the cache is process-global, but credentials are per config dir.
It is fetched with the hub's account (`account.account_dir()`), so the list
reflects the *hub's* account even for a runtime opened under a different one.

## 6f. Plan limits: `/usage` (`plan_usage.py`, `static/usage.js`)

Asked 2026-09-27: "the claude code TUI has a /usage command that tells you in
ascii all about your usage, including what percentage of the 5-hr limit and
7-day limit's been used and when they reset. can you implement /usage in
orchestrator2?"

**Where the numbers come from.** The data is the same as Claude Code's:
`GET https://api.anthropic.com/api/oauth/usage`, with the account's OAuth
token as a bearer token and `anthropic-beta: oauth-2025-04-20`. The reply has
`five_hour` and `seven_day` (plus `seven_day_sonnet`), each with a
`utilization` percentage and a `resets_at`. It also carries a generic `limits`
list, whose `weekly_scoped` entries are the per-model weekly limits;
`extra_usage` (usage credits); `cinder_cove` (a one-time credit); and
`seven_day_breakdown` (which products the week's usage went to). The
endpoint does not report the plan. `subscriptionType` and `rateLimitTier`
come from the login record, which is also how the TUI decides whether there
is a Sonnet-only limit.

**Whose limits.** They are the *runtime's* account's:
`plan_usage.usage_report(rt.config.config_dir)`, falling back to the hub's
account like everything else (§6a's model list is the exception,
because it is process-global). A session moved to another account shows that
account's limits, and the report names the account (email, or the config
dir's folder) because one hub runs several.

**Why not ask the session's CLI.** The bundled CLI (2.1.258) has a
`get_usage` control request, and it would renew an expired token itself.
Tried on 2026-09-27, it never answered, twice: not in 30 s, not in 170 s. It
builds its answer from the same endpoint *plus* a "what's contributing to your
limits" breakdown made by scanning every local transcript, and the caller
cannot switch that part off. The endpoint alone answers in well under a
second.

**The hub never renews the token.** Access tokens last about eight hours, and
the CLI renews one when an API call finds it expired. Renewal rotates the
refresh token, and Claude Code serialises renewals across its processes with
a lock file in the config dir (`lockfile.lock(claudeDir)` in its
`auth.ts`). A renewal from the hub would not take that lock, so it could race
a session's and sign the account out. An expired token (`expiresAt`, in ms)
is therefore reported without asking the endpoint, together with what renews
it: the next API call from any session on that account, or `/login`. The same
goes for a login without the `user:profile` scope, which Claude Code also
skips.

**The token goes nowhere but the request.** It is not logged and not put in
an error. Errors are raised `from None`, because the chain would lead back to
the `Request` that holds the token. Text that repeats something the server
said has the token scrubbed out (`_scrub`). Only an API error body's
`error.message` is repeated, trimmed to 200 characters, because a proxy's
HTML page is not an explanation. A 429 and a 401 get their own wording.

**Two messages, to the asking tab only.** `server._handle_usage` sends
`command_data` `usage` `{loading: true}` at once, runs the blocking fetch in
a thread, then sends the report or `{error}`. It is special-cased next to
`/mcp` rather than put in the synchronous immediate table, which must not
block. A bug in building the report is logged and still answered, so the
modal is never left on "Loading".

**Drawn in the browser, as the TUI draws it.** `static/usage.js` renders the
report as the modal's text. Reset times belong in the *viewer's* time zone,
and the hub's zone is not necessarily that when the tab is on a phone. It
follows Claude Code 2.1.258's Usage screen, read out of the bundled binary:

- The same sections, in the same order.
- `Math.floor` percentages.
- A 50-cell bar once the layout has 62 columns (the modal is measured in
  cells, less 2 as the TUI subtracts); below that, the narrow layout, with the
  bar across the width.
- The same reset wording (`formatResetTime`): the time alone within 24 hours,
  and the date past that. The weekly limits and the credits always show the
  date. A lower-case am/pm, and the IANA zone in brackets.

It differs in four places. The empty part of the bar is `░`, where the TUI uses
a background colour that plain text cannot carry. Every per-model weekly limit
is shown; the TUI shows only those named in a server-side feature flag. The
account and plan head the report. The product breakdown is an addition.

A report that arrives after the user closed the loading modal, or replaced it
with another, is dropped. Only the answer to that one loading is dropped,
though: a later report is shown. Without a modal on the page, `show()`
returns false and chat.js prints the report instead of losing it.

Tests: `tests/test_usage.py` (the fetch, what it says instead, the token),
`tests/test_usage_hub.py` (the handler: kept apart because importing
`server.py` is slow and the fetch tests do not need it), `tests/usage.test.js`
(the drawing), and `tests/reconnect_on_show.test.js` (the modal, and that the
harness loads the same scripts as `index.html`). Mutation targets:
`usage-py`, `usage-server`, `usage-cmd`, `usage-config`, `usage-js`,
`usage-page`, `usage-chat`, `usage-index`.

## 6g. Billing: a subscription or an API key

Asked 2026-10-10: *"Does orchestrator2 support using API keys? if so, tell me
how to use them. if not, implement it?"*. The CLI always could; the hub could
not tell which a session was using.

**The CLI decides, and a key wins.** The SDK starts each session's CLI with
the hub's environment plus the session's account, and runs it
non-interactively, where the CLI uses an API key without asking and turns its
subscription login off. Measured against CLI 2.1.280 with fake credentials (a
401 names the credential that was sent):

| The account has | A turn uses |
|---|---|
| a subscription login | the subscription |
| `ANTHROPIC_API_KEY` in the environment | the key |
| a subscription login, and the key in the environment | the key |
| a subscription login, and the key in `settings.json`'s `env` | the key |
| a subscription login, and an `apiKeyHelper` | the key |

So the CLI takes a key from where its environment and its account give it. An
account's `settings.json` gives it to that account's sessions; the hub's
environment would give it to every session on every account, which is why a
launch's key is now its session's alone (below).
`claude auth login --console` is the CLI's own way to get one: it signs the
account out, signs in to an Anthropic Console account, creates an API key, and
keeps it in `.claude.json` as `primaryApiKey` (not on macOS, where it goes to
the keychain). That file is in the config dir when `CLAUDE_CONFIG_DIR` is set,
and in the home directory, beside `~/.claude`, when it is not; a legacy
`.config.json` in the config dir wins over both. `state.global_config_path`
is the one place that knows this: the account details (`detect_account_info`,
and through it `/usage`'s header and `/move`'s account names) and the login
fingerprint all read the file it names. It names it for the CLI as the hub
starts it, so for the default account -- `~/.claude` by name included, which
its CLI finds unset (see "A CLI on the default account runs with
`CLAUDE_CONFIG_DIR` unset") -- `~/.claude.json`.

**What the session is billed to comes from its `init` message.** Each turn's
`init` carries `apiKeySource`: `ANTHROPIC_API_KEY` (the environment or
`settings.json`), `apiKeyHelper`, `/login managed key` (a Console sign-in), or
`none` (a subscription, a cloud provider, or a token). It is the CLI's own
answer, from the same resolver that picks the credential, so the hub reads it
instead of guessing. `state.apply_api_key_source` records it on every init, not
only the first: a key can appear between turns. While a key is in use the
session is not a subscription (`is_subscription` False, whatever the account
also has), so:

- the status bar's plan field reads `API $<spent> spent`, its tooltip naming
  the key's source and the session's whole cost (`plan_title`): what the
  session's turns on a key have cost, `State.key_cost_usd`, not the whole
  cost. Asked 2026-10-14, *"orchestrator2 said my api balance was over $1900,
  but i started at $200"*: the whole cost counts every turn the session ever
  ran, on its subscription too, and read beside "API" it was taken for the
  key's balance, which nothing in the hub can know. It is measured on each
  CLI's own total, never across CLIs: `take_cost` adds what the running
  CLI's total rose by since its last report (`key_cost_base`) while that
  CLI is billed to a key (`state.cli_bills_key`: what its init said,
  `cli_on_key`, else what the hub expects -- one rule for the settle and for
  each report). `cli_on_key` is set only from an init and cleared by
  `connect()`, so a key the hub gives or drops mid-turn leaves that turn
  billed where its CLI ran it. A new CLI's base is set when it settles:
  what it starts from, the transcript's last saved total if it restores
  one, else nothing; looked up only for a CLI on a key. Unknown -- a
  settle that failed, or the session `connect()` asked to resume
  (`_cost_resume_target`) when the hub cannot find its transcript -- it is
  None and the first report is not counted, since it may be the restored
  total. What a CLI on a key spent after its last report, and saved on its
  way out, is added at the next settle, by that CLI's billing
  (`_cost_prev_on_key`): taken at a connect only when no settle is
  pending, so connects that never reach an init keep the CLI that ran the
  last turn, and kept in the record (`cli_on_key`) for a settle a later
  hub makes. The record keeps the spend (`key_spent`) but not the base,
  which belongs to a CLI. `/move` files the spend under the copy's id,
  read once the original has stopped so a result its cut turn sends is
  in it; the copy's CLI restores only the whole cost, from the transcript.
  The cost record is read and renamed into place again when Windows
  refuses either while another hub or thread has it. Turns before
  2026-10-14 are not in the figure
  (`KEY_COST_COUNTED_SINCE`, which the tooltip names);
- `/usage` sends a `note` that plan limits do not apply, instead of fetching
  the account's subscription limits (`plan_usage.api_key_report`);
- `/status` has a `billing` line;
- a subscription-type rate-limit event does not mark it a subscription again.

When the key goes, the account's plan is read back from the session's own
config dir.

Until the first `init`, a session given its own key (below) is taken at its
word: `init_state_from_config` records `apiKeySource` as `ANTHROPIC_API_KEY`
(`OWN_KEY_SOURCE`, what its CLI will call it), so the status bar and `/usage`
treat it as billed to the key from the start. A live session whose key
changes -- handed one by a launch, given its own by the picker, `/apikey off`
-- is billed accordingly at once by `_replace_runtime_config`, through which
every such change goes; each `init` confirms or corrects these. For
every other session, `detect_subscription()`, from the hub's environment, is
the guess until the first `init`, and it is the only judge of a cloud
provider, which `apiKeySource` does not name.

**The cost is what each of the session's CLIs spent, counted once.**
`total_cost_usd` in a result is the CLI's running total for the session:
nothing resets it between turns. The hub had been adding each result's figure
to the last, so it counted every earlier turn again; it takes the latest
(`state.take_cost`), plus what it carried over from the CLIs before.

What a CLI resuming the session starts from depends on the CLI. Measured where
the SDK runs them, against a local stand-in for the API with a fake key, at
$0.0105 a turn:

- 2.1.280 saves its total in the transcript, a `cost-state` record looked up
  by session id, when it exits cleanly, as the SDK's disconnect lets it (stdin
  closed, then five seconds' grace). The next starts from the last one saved:
  $0.021, resumed, $0.0315, resumed, $0.042. Killed outright, it saves
  nothing, and its successor starts from the save before it ($0.042 shown,
  $0.0525 spent).
- 2.1.259, the SDK's own and the default, neither saves nor restores: every
  new process starts from $0, after a clean stop or a kill alike. Resumed
  after a 2.1.280 that saved $0.021, it started from $0, and a 2.1.280 after
  it restored the $0.021 again, missing 2.1.259's turn.

So taking the latest figure alone dropped the session's cost on every
`/model`, `/effort` or `/connect` on the default CLI. When a new CLI's first
`init` says which CLI it is, `SDKBridge._settle_cost` carries over what the CLIs
before it spent that it will not count (`state.carry_cost`, into
`cost_carried`): what the last one ended at (what it saved on its way out, if
it saves totals and the transcript has one past the mark, else what it last
reported) less what the new one starts from (`state.restores_saved_cost`: the
transcript's last saved total, `session.saved_cost`, or nothing). That can be
negative, when a restoring CLI picks up a total that was carried already. A
CLI that never reported -- replaced before its first turn ended -- ended where
it started (nothing, or the total it restored) unless it saved more on its
way out, and is carried like any other: left out, a total the next CLI
restores again was counted twice, or one it does not restore was lost. The
mark (`cost_mark_size`) is where in the transcript the running CLI started:
the transcript is read only past it, and before it only once, when a CLI that
restores follows ones that saved nothing. The figure is what the first CLI
the hub saw counted, and everything spent since. A restoring CLI with no
transcript to read restores nothing, so everything before it is carried. The
context trim replaces the transcript, so it drops the mark (the new one is
read from its start) but keeps the figure. A CLI that started another session
than the one asked for starts the figure over (`state.forget_cost`, as
`/clear` does) -- a new CLI's, not an id that changes inside one running CLI,
whose next result is that process's running total; the settle runs only once
the init's id is the state's, so
what is kept goes under the session it describes. That look-back reads the
whole transcript in a thread while the turn's dispatcher waits: once per
session at most, and just after the CLI has itself parsed that file to resume
it. Running it in the background instead would race the new CLI's first
result for `cost_reported`.

The hub keeps what it knows per session (`session.save_session_cost`, beside
the session's queue, after every result and settle; asked on the loop by
`_keep_cost` and written off it by the record's lane, in the order asked -- a
thread and a lock of its own until the Opus review of `e2e3bbc..5c68577`), and a
state made from scratch -- reopened from the
lobby, or after a restart -- starts from it, so the figure survives both.
Spend a hub saw only after its last kept result is lost if the hub itself is
killed.

**`/login console`** launches `claude auth login --console` for the session's
account. It always starts, signed in or not, and says first that it replaces
the account's login, a subscription included, once the browser sign-in
completes. Words `/login` does not know are refused, because a mistyped
`console`, ignored, would start the subscription sign-in instead, and they
are not repeated back, since one may be a key pasted in hope. Completion
can't be seen as a new `.credentials.json`, because the Console flow writes no
subscription token. So `_watch_login` compares `auth.login_fingerprint`
readings: a digest of that file's Claude login (its `claudeAiOauth` entry),
and a digest of `primaryApiKey`. Both are read only to be digested. A login or
a key that differs from before counts as completion. A login or key removed on
the way, when the sign-in signs out the old login, does not. The file's mtime
was the signal until 2026-11-13, but the CLI keeps MCP servers' OAuth tokens
in that file too (`mcpOAuth`, §6i), so an MCP sign-in read as a Claude one. It
cleared the session's auth error and usage-limit state, and told every
sibling session it was signed in. Each reading is handed the one before, and
parses the CLI's config file only when its mtime or size has moved: the file
holds every project's history, and the watcher reads every two seconds.

**A launch's key bills that launch's session alone.** Asked 2026-10-10:
*"can you make ANTHROPIC_API_KEY only work for the session that was loaded
with that key set? i think there's another key that was already made to
behave that way?"* The other is the agent name (§9a), and the key goes the
same way. Left in the hub's environment, it reached every session's CLI on
every account, so:

- **The launch takes it out of its environment** (`_take_launch_api_key`),
  first thing in `main()`, and keeps it as `Config.api_key`. That field is
  `repr=False`, so no log line of a `Config` carries it. `config_to_dict`,
  which nothing called, is gone: it would have sent a `Config` to the
  browser, the external-access password included. The live model list
  (`/model`), which looked for a key in the environment, is fetched with the
  primary session's own key instead (`_model_list_key`), else the account's
  login: a hub whose only credential is a launch's key can still list them.
- **The session's CLI is given it** in `_make_options`, and its `/btw` fork
  too, so a side question is billed as its session is. The hub's own
  `Config` is its launch's session's, so `_create_runtime` sets every other
  session's key explicitly, never inheriting it, as it does the name.
- **A launch that joins a running hub hands it over** in its request to
  `/api/session/launch`, over loopback. A session already open takes it and
  reconnects, since the key is fixed when the CLI starts.
- **A launch says what its session is billed to, so one without a key takes
  the session off the key it had.** Asked 2026-10-12, after a launcher meant
  for the subscription had once carried a key and every later launch of the
  same sessions stayed on it: *"can you change it so that it doesn't remember
  a key per session even when you don't launch it with a key?"*
  `api_session_launch` drops the session's id from `_session_api_keys`, and a
  session already open has the key taken out of its `Config` and reconnects.
  That reconnect cuts whatever the session was doing, so its tabs are told
  why, and the hub's log says which session changed and to what, never the
  key. A runtime being closed stops reporting session ids once its key is
  remembered (`_teardown_runtime`): its bridge takes seconds to stop, and the
  result of the turn that cut would otherwise record the key again after a
  launch had dropped it. Only a launch does this: the lobby, `/resume`, `/cwd` and ⟳ Restart name no
  key of their own, and keep the session's. A hub's own first launch needs no
  such step, since a hub that has just started remembers nothing but what a
  restart handed it.
- **The key is the session's, not the tab's, and the hub remembers it while
  it runs.** A session's key is recorded by its id in `_session_api_keys` the
  moment the session has one, and again as it leaves: every id a CLI gives
  its bridge (an init, a result, a trim's new transcript) goes through
  `SDKBridge._take_session_id`, which reports it and the id it replaces to
  `on_session_id`, and `/clear` reports the id it drops. Every hub bridge
  (`_new_bridge`) points `on_session_id` at `_note_session_key`. The hub's own
  departures (teardown, `/cwd`, `/resume`) also record it
  (`_remember_session_key`). So an id a runtime leaves keeps the key it ran
  with, a session the hub seeded and its CLI never named included: a session
  closed, or left by `/clear` or `/resume`, however soon. A tab that has not
  started a session (the picker, or a new conversation before its first
  turn) has no id to leave its key with: the picker gives it to the session
  it picks, and a new conversation keeps it if `/cwd` leaves it a new
  conversation; a session it switches to otherwise runs with its own. Every path that opens a session asks `_session_key`:
  the opening launch's own key if it brought one, else the one the session
  ran with. So a session reopened from the lobby, resumed with `/resume`,
  continued by `/cwd`, picked in the picker, or brought back by ⟳ Restart
  runs with its own key, and a tab that switches sessions leaves its key
  behind (`_reconfigure`). `/clear` keeps it: the new conversation is the
  same launch's work. `/move` carries it to the copy.
- **⟳ Restart hands the keys to the replacement in its environment,** never
  its command line: all of them by session id, as JSON in
  `ORCH2_SESSION_API_KEYS`, which the replacement takes out at once
  (`_take_handed_over_keys`) and looks up when it seeds the session it opens
  (`_seed_primary_session`). A primary with no session id yet is a new
  conversation, which no id can carry: its key goes as the replacement's
  launch key, the replacement being that launch again, with `--start-fresh`
  and the primary's current directory, so it starts a new conversation there
  rather than continuing whatever is most recent. `--start-fresh` acts only at
  startup, where `--no-continue` would stay in the replacement's `Config` and
  make every later `/cwd` and connect start new conversations too. A picker
  still to choose stays one: the replacement gets a bare `--resume` and the
  key, and shows its picker in the tabs it takes over rather than in a console
  window (`_launch_picker_mode`). Picker mode seeds no session at all: the
  directory's most recent one, which nobody chose, would otherwise be
  remembered as running with the launch's key. After the hub shuts down,
  nothing is left: nothing was written to disk.
- **The rest of the launch knows it.** A launch with a key needs no
  subscription sign-in, so `_ensure_logged_in` skips it. A `--detach` child is
  given the key in its environment (`_detach_child_env`), being the same
  launch. The launch says once that only its session is billed to the key.
- **`/apikey` says whether a session has a key of its own; `/apikey off`
  drops it,** from the session and from what is remembered, and reconnects.
  The handler changes the session's `Config` through
  `_replace_runtime_config`. The runtime, its bridge and, for the primary,
  the hub's own `config` share one, and `/cwd` rebuilds from the last: a key
  dropped from fewer would come back. A key is never typed: anything after
  `/apikey` but `off` is refused without being repeated, since it may be a
  key pasted in hope. The browser keeps such a line out of its prompt
  history, which `localStorage` writes to disk, and any line holding text
  shaped like an Anthropic key (`commands.js`, `_mayHoldKey`); the line is
  still sent, for the hub to refuse. Such lines already in a stored history
  are not brought back from it, and the history every session once shared,
  which may hold one, is removed when the page loads.

An account's own key wins over a session's: the CLI applies `settings.json`'s
`env` over the environment it was started with. Measured by pointing the CLI
at a local stand-in for the API, both keys fake: every request carried the
`settings.json` key.

Tests: `tests/test_api_key_billing.py` (state, the bridge, `/status`, the
report, `auth` and its resolver, `/login`), `tests/test_api_key_hub.py`
(`/usage`, the watcher, `/move`'s account names),
`tests/test_session_api_key.py` (a key for one session, following it),
`tests/test_session_cost.py` (the cost across a CLI being replaced),
`tests/test_move_stops_original.py` (the key going with `/move`),
`tests/test_model_list.py` (the model list's key), `tests/usage.test.js` (the
note) and `tests/reconnect_on_show.test.js` (the tooltip, the prompt history).
Mutation targets: `apikey-state`, `apikey-bridge`, `apikey-auth`,
`apikey-cmd`, `apikey-server`, `apikey-usagejs`, `apikey-statusjs`,
`apikey-history`, `apikey-resolver`, `apikey-resolver-server`,
`sessionkey-server`, `sessionkey-move`, `sessionkey-bridge`, `sessionkey-btw`,
`sessionkey-config`, `sessionkey-state`, `sessionkey-cmd`, `cost-session`,
`cost-state`, `cost-bridge`.

## 6h. A usage limit, and carrying on after it (`--resume-after-limit`)

**What the CLI does.** A subscription usage limit (the 5-hour session limit,
a weekly one, the weekly Opus or Sonnet one) ends a turn with a
`RateLimitEvent` (`status: "rejected"`, `resets_at`), then a synthetic
assistant message (`model: "<synthetic>"`, the SDK's `error: "rate_limit"`,
text "You've hit your session limit · resets 9pm (America/New_York)"), then a
result with `api_error_status` 429. Its transcript record carries
`isApiErrorMessage`, `error: "rate_limit"` and the API's quota headers as
`quotaLimits` (2.1.301 adds `apiErrorParams.rate_limit_info`), `resetsAt`
among them, a Unix time. Every turn after it runs into the same limit,
whatever starts it (a background task's notification, a peer's message, the
user's "continue", a `/compact`), and adds another record: a `/compact` adds
a `local_command` system record, "Error during compaction: You've hit your
session limit · resets 9:30am (America/New_York)", with no quota headers and no
synthetic message at all. The CLI sends a `RateLimitEvent` only when its limit
state *changes* (`emitStatusChange` compares with `isEqual`, per process), so
those later hits carry none. The CLI's own auto-compaction, failing, writes
nothing to the transcript: it logs, and the turn's next call hits the limit.

**What has the session stopped is the State's rejection** — what
`apply_rate_limit_info` sets from that event and the status bar's "rate
limited" reads (asked for: re-use the detection that was there rather than
write a second). The model answering clears it: an `AssistantMessage` that
is not the CLI's own (`_is_synthetic`: `<synthetic>` model or an `error`), as
proof the API took the request (`_note_assistant_message`), and that is also
the one thing that ends a pending resume. A `/login` (`reset_rate_limit`) or
the CLI reporting the limit lifted (a `/compact` after the reset) clears the
rejection too, with the session still stopped, so the resume, once armed,
waits on the limit it was armed for (`_limit_armed_stop`), not on the State. The CLI's messages prove
nothing: before this, the limit message arriving just after the event wiped
the rejection and its reset time, and a session locked out until 9pm read
"idle"; and a background task's turn failing on "API Error: Connection error"
would have cancelled the resume. Keying on the State also catches the
`/compact` that runs into the limit, which sends only the event. The State
records when the rejection began (`rate_limit_hit_at`) and its window
(`rate_limit_type`).

**Off by default**, for the reason in §6e: a session that starts working with
nobody having typed anything was the whole complaint there. On with
`--resume-after-limit` (for every session a hub opens; a launch joining a
hub hands over only what it said -- `--resume-after-limit` or
`--no-resume-after-limit` for the session it opens, nothing for neither, so
that session takes the hub's -- and with it turns it on for a session the hub
already has open, but never off), or per session with
`/resume-after-limit on|off`, on `State.resume_after_limit`. `/move` carries it
to the copy. With it off, the first limit a session hits — live or found on
open, while it still holds — says once that `/resume-after-limit on` would
carry it on. Turned on while a limit has the session stopped, it schedules at
once, whenever the limit was hit, before or after this connect; turned on
before, the next limit is scheduled as it happens; turned on while connecting,
the open's check finds it on.

**Live.** At the end of every turn, ours or a ghost's, `_after_limit_turn`
arms the resume if the State is rejected (`_arm_limit_resume`): due a minute
after the reset (`MARGIN_S`: the API judges when a window has rolled over).
The reset is the plan's `resetsAt`, not the earlier extra-usage reset the
CLI's text names when both are refused: extra usage is billed, and resuming
onto it would spend money nobody chose to spend (`effective_reset`). A turn
the user interrupted arms nothing: they took the session over. The notice
goes out as an open notice, and is put back among them while the resume waits
(`_remind_limit_notice`: a turn or a connect clears them, and the resume is
not announced twice), so a tab attaching during the wait is told; the status
label reads `rate limited · resumes 9:01pm`, then `idle · resumes …` for the
minute after the reset. When due, `_limit_resume_timer` waits out the instant
after a turn's or a task's end (`_wait_out_cli_turn_start`), then waits a
minute at a time (`MAX_DEFERS` 30, then drops it, and says so) while a turn
runs (`_cli_busy`: one the CLI says it runs and has yet to show among them),
a connect is in flight or there is no CLI; reads the last prompt; checks
again, since the read took time; and then does what a wakeup does: queues
it as a `HubPrompt` (§6, "What the hub sends by itself is a `HubPrompt`,
queued"), shown as it is sent.

**Once queued, the resume is on its way** (`_on_their_way`): among the
queued prompts, or taken by a turn of ours that has yet to send it, whose
waits (`_make_ready_to_send`) can wait out a turn the CLI runs by itself.
What is said of it meanwhile goes with it (`HubPrompt.unwanted`):

| Said | When | Then |
|---|---|---|
| nothing | -- | sent by `run_turn`; its turn running (`_limit_resume_running`) until its end |
| `"moot"` | the model answered meanwhile (`_note_limit_over`): the session carried on -- also after `"cancelled"` | dropped by `run_turn`, which says so rather than ask a working session to pick its work back up, and arms a resume for a limit that has the session stopped again since |
| `"cancelled"` | `/resume-after-limit off`, or an interrupt, took the session over (both say so) | dropped by `run_turn`; `/resume-after-limit on` meanwhile takes it back, unless the session has made it moot since |
| `"cleared"` | a `/clear` ended the conversation it was for, after a turn of ours took it (one still queued is removed) | dropped; no longer on its way |

Its record stays on disk while it is on its way and wanted (§6, "What the
hub sends by itself is a `HubPrompt`, queued"): a hub that exits meanwhile
reopens the session for it (`_restore_limit_resumes`, `_limit_on_open`). One
judged unwanted loses it (`_judge`), as the hub would otherwise send it after
a restart; one wanted again regains it.

Taken out of the queue -- the panel's delete, edit or merge, `/queue drop`,
`/queue clear` -- it is no longer on its way, with nothing to tell: it is
not where `_on_their_way` looks. One at a time: none is armed while one is
on its way or running (`_arm_limit_resume`): a background task's turn into
the limit while one waited armed a second, due at once, and both went.
What ends one arms the next: its turn's end (`_after_limit_turn`, with the
backoff below), its drop as moot, or its failure. A dropped one is not
sent: `run_turn` returns None, and the worker goes on as if it had not been
there (`_after_unsent_prompt`): the between-turns path whose queue pop
handed it out finishes -- the turn-done bell, the trim, the recycle, which
wait for the turn a popped prompt starts (`_owed_after_turn`) -- or the
worker waits again. And `/resume-after-limit` says when one is on its way
(still to go, cancelled, or moot) or running.

A resume whose turn fails -- before its prompt went, or after
(`_handle_turn_failure`) -- is a turn's end like any other: it counts as an
attempt, as one that ran back into the limit, and is tried again with the
backoff ("The resume failed (1 of 5); trying again at …"), so a session
nobody watches is not left stopped by a CLI that died under its resume.
Not if the user interrupted it, or the session while it waited (counted by
`_interrupts`): any turn the user stops arms nothing, failed or not. And one
no longer wanted by the time it failed goes as its drop would have: a moot
one is no attempt and arms only for a limit that came back, a cancelled or
cleared one nothing. A resume that runs straight back into the *same* reset
is an attempt -- which turn is a resume, its prompt says (a `HubPrompt` of
that origin), so a background task's turn ending first is not taken for it;
the next waits 2, 4, 8, 16 minutes, and after `MAX_ATTEMPTS` (5) the session
stops resuming by itself, says so, and remembers the reset it gave up on
(`_limit_gave_up_for`), so the next notification's turn into it does not start
the count again; a *later* reset (the weekly limit after the session limit), or
`/resume-after-limit on`, does.

**The prompt** (`limit_resume.build_resume_prompt`) begins with
`PROMPT_PREFIX`, which is one of session.py's harness prefixes, so history
draws it as an injected prompt and `last_prompt_in` passes over an earlier
resume. (A one-shot session note — `/move`'s — goes after it rather than in
front, so it still begins so; and is stripped from a prompt it went in front
of, so it is not repeated.) It says which limit stopped the session and when,
that nobody typed it, to pick the work back up and check what is done before
redoing anything, and that whatever arrived meanwhile is in the conversation
(the CLI drops its synthetic error messages from the API request, so those
notifications reach the model as user messages). Then the last thing the session was asked to do,
word for word -- the user's last prompt, or another session's message when
that came later (a lane's work is often assigned by a peer), with who sent
it -- in `<repeated-prompt sent="…">`, framed as a repeat and not a
new request; capped at `REPEAT_MAX_CHARS` (20,000). Repeated every time, as
asked. Measured on this machine's transcripts (2.1.280 and 2.1.301): an
auto-compaction keeps word for word only the turn's in-flight tail
(`compactMetadata.preservedMessages`, 3 to 6 records: the last tool call, its
result, attachments) and summarises the rest — the prompt that started the
turn included, even one sent six minutes before. So the premise that "the
current prompt is always sent, even after a compaction" does not hold mid-turn,
and a long turn's prompt is very likely only in a summary by the time a limit
stops it; the rolling trim of `--max-context-tokens` can drop it too. The
repeat is not safe from the *next* compaction either, but that summary is
written with the prompt in full and recent. It is the last user record that is
a typed prompt or a peer's message (`session.user_record_kind`, the one
classifier of user records that `_turn_start` uses too; not harness text),
read backwards in 2 MB chunks for up to 32 MB.

**On open.** `connect()` reads the transcript's end once (`session.read_tail`,
`_read_open_tail`) for both `cut_off_turn` and `limit_resume.limit_stop_in`,
before the new CLI writes anything, and `_announce_on_open` hands the second
to `_limit_on_open`, which can never fail the connect. A transcript's last word
is a limit when, looking back past what arrives while a session is stopped —
notifications, peers' messages, meta and command records and their output,
the CLI's resume bookkeeping, queue operations, the CLI's other errors (a
dropped connection) — the first thing found is a limit error or a `/compact`
that ran into one, with a reset that can be read.
A typed prompt after it, or any reply, means the session moved on. The latest
report decides the reset (a later limit is the one that holds), but a reset
read from text (`reset_from_text`, the CLI's `formatResetTime` forms, in the
IANA zone it names — on Windows only with `tzdata`, else local time) gives way
to an earlier report of the same limit with headers. The limit found is put on
the State as its `RateLimitEvent` would have been (`_adopt_limit_stop`) -- on
the session's first connect only: a reconnect reads the same transcript, and
the State may since have been cleared on purpose by a `/login` -- so
the bar says `rate limited` before the fresh CLI has said anything — unless
its reset is more than `LATE_S` (12 h) past: the plan is half a day old, and
opening a session to look at it should not set it going, so it is only
reported, and kept aside for an explicit `/resume-after-limit on`. A record
(below) turns the option on for its session: it is being reopened for that.
A report written while the session was in another account, before a copy
brought it here, is that account's, and is looked past like the CLI's other
errors (§8, "`/move`", *The old account's usage limit stays behind*). A
limit another session on the account holds is only shown
(`State.account_limit`), never put on the State as this session's.
Run on real transcripts — a session stopped, then a task notification and the
limit again; the same with a typed prompt after; a lane stopped mid-turn
after a tool result with peers' messages after; a lane whose `/compact` ran
into the limit — it found the first, third and fourth, not the second, in
about 30 ms each.

**Closed while waiting.** The schedule is mirrored to
`<hub account>/orchestrator2/limit-resumes/<cwd>__<sid>.json` (`cwd`,
`session_id`, `config_dir`, `due_at`, `resets_at`, `reopens`, `attempts`, and
the Claude Code binary it runs with (`limit_resume.SETTINGS`, of
`state.session_settings`) -- and its own options, `session_options`
(`config.SESSION_OPTIONS`, as it has them). Its model, effort, thinking and
bell set are not in it: they are kept by the session's id, which the reopen
reads like any other (§4), and kept here too, as they stood when the record
was written, they would undo a `/model` or `/bell` made while the session
waits. A record written before that store (2026-12-16) has them, and nothing
is kept by its id yet,
so the reopen still runs on them -- but not as the session's own
(`_create_runtime`'s `unkept_settings`): the record cannot say whether they
were the session's or the hub's then, and given as its own they would stay
the session's for good; what the session has kept by its id since wins
(`limit_resume.SETTINGS_BEFORE_THE_STORE`; such a record is gone after
`MAX_AHEAD_S` + `LATE_S`, by 2026-12-25). The attempts go with it so a session closed
between retries, once a backoff outlasts the idle timeout, goes on counting
when it is reopened instead of retrying for ever. It shares its store
with the wakeup loop's (`record_store.RecordStore`: atomic writes, a record
read back only into the slot it names), and like it moves with the session
when its id changes (`rekey`, from `_take_session_id`: the rolling trim starts
a new transcript, and a record left under the old id would be cleared by
nothing and acted on at the next start, in the transcript the session left).
It is erased when the resume is sent, when the limit ends, by `/clear`, by the
option going off, and by every stop of the session but two: the hub exiting
and the idle teardown (`stop(idle_teardown=True)`). The idle timer closes a
session waiting on a limit rather than keep a CLI alive for the hours or days
a limit can last (§6c is why CLIs are not free), unless the resume is due
within its timeout; a session still connecting is given `IDLE_CONNECTING_DEFERS`
(2) more passes, and no more, since a connect that cannot succeed with prompts
queued retries without end. After an idle teardown, `_schedule_limit_reopen`
takes the record; at the hub's start, `_restore_limit_resumes` takes them all.
When one comes due, `_reopen_for_limit` reads it again, leaves a session that
is open already to its own bridge (the primary, which a restart resumes
itself), reschedules one put off, waits `LIMIT_REOPEN_WAIT_S` while
`LIMIT_REOPEN_MAX_OPEN` (6) sessions it reopened are still open with no tab on
them (one somebody is watching is theirs) — the
wakeup restore's `MAX_RESURRECT`, for the same commit limit, but a wait rather
than a cap, since each was asked to carry on — counts the reopen
(`note_reopened`), and opens it with its own settings and the option on, one at
a time, `LIMIT_REOPEN_STAGGER_S` apart, starting its idle timer so a session
nobody watches closes again when done. A session that cannot connect never
schedules its resume, which is what writes a fresh record, so `plan_reopen`
drops a record reopened `MAX_REOPENS` (2) times, as it does one more than 12 h
overdue or more than 8 days ahead, or whose counters are not numbers (which
would otherwise stop the restore of every record after it); the bridge's open
check drops a record whose session has moved on.

Tests: `tests/test_resume_after_limit.py`, `tests/test_cut_off_turn.py` (through
a real connect); mutation targets `limitresume`, `limitresume-server`,
`limitresume-commands`, `limitresume-module`, `recstore`.

## 6i. Signing an MCP server in: `/mcp auth`, `/mcp callback`

Asked for 2026-11-13: get WordPress.com's MCP server working. It is a remote
HTTP server (`https://public-api.wordpress.com/wpcom/v2/mcp/v1`) whose only
sign-in is OAuth 2.1 with PKCE and dynamic client registration. It answers
401 until then, so the CLI lists it as `needs-auth`. Its docs say to
`claude mcp add --transport http wpcom-mcp <url>` and then authenticate from
Claude Code's `/mcp` menu. That menu is the TUI's, and a CLI under the SDK has
none. Before this, our `/mcp` told the user to run `/mcp reconnect`, which only
connects again and gets another 401.

**The CLI already runs the flow when asked.** Its control channel takes
`mcp_authenticate {serverName}` (`cli/print.ts`). The CLI does discovery and
client registration, starts a listener on `http://localhost:<port>/callback`,
and answers at once with `authUrl` and `requiresUserAction`. The bundled
2.1.321 also sends `callbackPort`, `callbackExpected`, `redirectScheme` and
`state`, and we use only `callbackPort`. When the browser comes back to the
listener, the CLI exchanges the code, stores the tokens in the account's
secure storage, and reconnects the server. On Windows that storage is
`<config-dir>/.credentials.json`, under `mcpOAuth`. The reconnect updates
`dynamicMcpState`, which is what the next turn reads. It gives up after 5
minutes (`auth.ts`). A second request for the same server aborts the first
flow.

**A browser elsewhere cannot reach that listener.** With external access on,
the tab may be on a phone, whose `localhost` is the phone. For that the CLI
takes `mcp_oauth_callback_url {serverName, callbackUrl}`. It refuses an
address without `code`/`error`, and in 2.1.321 one whose `state` belongs to
another attempt. Otherwise it answers once the tokens are exchanged. It
**leaves the reconnect to the caller** (VS Code's extension follows with
`mcp_reconnect`). So `server._finish_mcp_signin` reconnects next. Without
that, the server would stay on `needs-auth` with good tokens until the session
reconnected. The two steps are reported apart: a reconnect that fails comes
after a sign-in that worked, and it says *failed to connect after signing in*,
not *sign-in failed*.

**The SDK has no method for either request.** `claude_agent_sdk` 0.2.180 has
only status, reconnect and toggle. `SDKBridge._mcp_control` reaches the
private `client._query._send_control_request` those three use, and says so
plainly when an SDK lacks it.

**Nothing reports the end of the flow**, so `server._await_mcp_signin` polls
`get_mcp_status` every 5 s for 330 s (the CLI's 5 minutes plus the exchange
and reconnect). It broadcasts *signed in and connected (N tools)* or *failed
to connect*, or after the deadline its last status and a hint to retry. A
status counts only once it has moved from the one `/mcp auth` read before
starting. A server failing already is still failing until the browser step,
and that says nothing about the sign-in. That reading is also why `/mcp auth`
refuses two cases. A connected server would never show the sign-in finishing.
A disabled one the CLI does not reconnect after it. A reading that fails, or
leaves the server out, is tried again. The CLI that holds the flow is taken
before `/mcp auth` awaits anything. If the session reconnects while the flow
starts, the user is told to run it again. If it reconnects later, the watcher
goes quietly, since the flow lived in the CLI that went. The watchers, by
(runtime, server), are also the sign-ins `/mcp callback` may finish without a
server name. A callback that succeeds cancels its watcher and reports itself,
so the session hears once.

**Both commands run beside the tab's message loop** (`_run_mcp_signin_step`).
A tab's messages are handled one after another. Each step waits on the CLI,
which waits on a remote server, for up to the SDK's 60 s a request, and an
interrupt or a permission answer sent meanwhile must not queue behind it.

**The link is an anchor, not text.** The authorize address runs to several
hundred characters, and system messages were `textContent` only. A
`system_msg` may now carry `data.link {url, label}`, which `chat.js` appends
as an `<a target=_blank rel=noopener>` for `http:`/`https:` addresses only.
A loopback authorization server may be plain `http:`. An address of any other
kind the hub puts in the text instead, so it is never dropped. It goes to the
asking tab alone, like `/usage`'s report. That message is not part of the
transcript, so a reloaded tab loses it. So while a sign-in is in progress,
`/mcp`'s list gives the `/mcp callback` line in place of the *run /mcp auth*
hint (`format_mcp_status(signing_in=...)`). It is not logged, though it is
only a PKCE challenge and a state.

**Servers are per account.** User-scope servers live in the account's global
config (§2: `~/.claude.json` for the default, `<dir>/.claude.json` for the
others), and so do the tokens. So each account needs its own `claude mcp add`
and its own sign-in. A plain `claude` signed in on the same account shares
them, and `/mcp reconnect` picks them up.

**The tokens share a file with the Claude login.** Writing them rewrites
`.credentials.json`, which `_watch_login` once took, by its mtime, for a
`/login` finishing. It now compares the file's Claude login alone (§6g).

Tried against the bundled 2.1.321 and the real server, from a throwaway
config dir: the server at user scope shows `needs-auth`; `mcp_authenticate`
returns a `public-api.wordpress.com/oauth2-1/authorize` address with a
`localhost` redirect; a pasted address with the wrong state is refused with
the CLI's own explanation. The browser half needs a person. Pinned by
`tests/test_mcp_signin.py` (the requests, the link and instructions, the
watcher's endings and what it does not count, the refused cases, the steps
off the message loop, the callback with and without a server) and
`tests/test_mcp_command.py` (the hints in `/mcp`'s list, `/help`); mutation
target `mcp-signin`.

## 6b. Subprocess ownership (`proc_guard.py`)

The SDK spawns `claude.exe` as a child process, and Windows does **not** tear
down a process tree when the parent dies. Left alone, every server that gets
killed leaks a live agent that keeps editing files and committing — invisible
to the lobby, because it belongs to no `SessionRuntime`.

Three nets:

- **Job object.** `lifespan` calls `install_process_reaper()` before anything
  spawns, putting the serving process in a job with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. Children inherit membership, so the
  kernel reaps the whole tree however the server dies — including `taskkill
  /F`, where no shutdown code runs. That "no shutdown code runs" case is the
  entire reason this is a job object and not an `atexit` handler.
- **Duplicate-session guard.** `connect()` refuses (`DuplicateSessionError`)
  when another `claude` process outside our tree already holds the same
  session id, since two agents would share one session JSONL and one working
  tree. Overridable with `--allow-duplicate-session`. Which session a process
  holds is the one it advertises (`<config>/sessions/<pid>.json`, checked
  against the live process's creation time), else the `--resume` on its
  command line, in any of its forms (§8, *A session running in another hub*).
- **Per-session descendant reap.** `SDKBridge.disconnect()` snapshots the
  CLI's descendants *before* stopping it, then kills any survivors. This
  covers the gap the job object cannot: when only `claude.exe` dies and the
  server lives on, the job object won't collect anything until the server
  itself exits.
- **Per-session job.** Each CLI runs in a kill-on-close job of its own that
  allows no breakaway, ended last in `disconnect()`. It catches what the
  descendant walk cannot see: programs whose parents have exited, and native
  programs Git Bash lets out of the hub's job (below).
- **The CLI itself is verified dead.** `snapshot_process(pid)` pins the CLI's
  own pid + `create_time` alongside its descendants, and after
  `client.disconnect()` returns, a survivor is killed directly (and logged at
  WARNING). The SDK's teardown is a best effort — `wait(5) → terminate() →
  wait(5) → kill()` — that this used to treat as a guarantee, inside a bare
  `except Exception: pass`.

Note the blind spot the duplicate-session guard has *by construction*: it
excludes `_own_tree_pids()`, so it can never catch an orphan we created
ourselves — a leaked CLI is a child of our own hub. That is why the teardown
path (§4) has to be airtight rather than relying on the guard to notice
afterwards.

### Why the reap is a pid list and not a nested job

The obvious design — give each `claude.exe` its own nested job — does not
work here, and the reason is worth recording so nobody retries it. **Job
membership is inherited only at process creation.** Assigning an
already-running process to a job does not retroactively pull in the children
it has already spawned (measured: assign-then-spawn reaps the grandchild,
spawn-then-assign leaves it running). Since the SDK spawns `claude.exe` and
`claude.exe` spawns its MCP servers during its own init, we could only ever
assign *after* the processes we care about already exist.

An explicit list is sufficient *for what the CLI starts during its own init*,
precisely because of the division of labour: the only scenario where no
cleanup code can run is the server dying, and the job object already covers
that. Whenever a *session* is torn down, the server is by definition alive and
able to run code. It was not sufficient for what the CLI starts *later*, which
is where the next section comes in.

### Each session's CLI runs in a job of its own anyway

Reported 2026-10-09: *"after closing my os sessions, it didn't stop those
sessions' background processes, should it have?"* It should have. OS A's close
killed 16 processes found by the tree walk. But a QEMU its fast boot had
started (`qemu … 2> file &` from a Git Bash script) kept writing its serial log
for three more minutes, until Windows restarted. Two things hide such a program
from the walk, both measured under the real CLI:

- **Its chain of parents breaks.** A native program Git Bash backgrounds can
  end up under a bash whose parent has exited, so its parents no longer lead
  back to `claude.exe`. It happened with the task's output going to a file,
  as the CLI's background tasks do.
- **It leaves the hub's job.** MSYS starts native programs with
  `CREATE_BREAKAWAY_FROM_JOB` whenever the job allows it (a workaround for the
  Program Compatibility Assistant), and the hub's job does allow it, for ⟳
  Restart. The orphaned program was in no job at all, so it would have
  outlived the hub too.

A job is blind to neither. Membership is inherited when a process is created
and kept whatever happens to its parent, and in a job that does not allow
breakaway, MSYS does not ask for it. Measured both ways, three trials each.
Git Bash's program left a job that allowed breakaway every time and survived
the job closing. It stayed in a session job every time and died with it. So
`proc_guard.SessionJob` puts `claude.exe` in a kill-on-close job, no breakaway,
on the line after `client.connect()` returns. A turn is what starts background
work, and none can run before `connect()` returns. `disconnect()` ends the job
**last**, after the SDK's graceful stop has let the CLI finish its transcript
and after the tree reap. Anything it still finds is logged as background work
the tree walk could not see.

That is the nested job dismissed above, and the dismissal was right only for
the MCP servers. The background tasks that escaped start long after the CLI
can join a job. So both nets stay: the pid list for what the CLI started during
its handshake, the job for everything after. The session job nests inside the
hub's, so the hub's exit still takes everything in it.

Two consequences:

- **The job is ended at every disconnect, not only a close.** `/connect`,
  `/clear`, a memory recycle, and the reconnect after a crash all end the
  previous CLI's background processes. §6d already made a reconnect cost the
  task *registry*. The tree reap already killed the processes it could see on
  any disconnect. The job only extends that to the ones it could not see, which
  include a crashed CLI's whole tree, since nothing can walk a dead parent.
  Reconnects a user can wait on (`/model`, `/effort`, `/thinking`) are already
  deferred while tasks run. *Decided by: Claude (autonomous).* The alternative,
  letting a dead CLI's work run on, leaves boots and builds running with nobody
  waiting on them, which is how this report began.
- **A program that insists on breaking away cannot start inside a session.**
  MSYS, Python and Node ask only when the job allows it, so they are
  unaffected. Something that requests `CREATE_BREAKAWAY_FROM_JOB`
  unconditionally gets access denied.

Tests: `tests/test_session_job.py` (13) uses real processes, a real Git Bash
and real jobs: the gap, the job holding and ending what the walk cannot see,
the job's terms, the bridge's order of events, and connect adopting before
anything else can run. Mutation targets: `sessionjob` (`proc_guard.py` × 4) and
`sessionjob-bridge` (`sdk_bridge.py` × 6). The first sweep found a test passing
for the wrong reason. The stand-in CLI carried the program's marker on its own
command line, so the search for the program could return the stand-in. A
process is never its own descendant, and killing the stand-in "killed the
program". The same mix-up had skewed two of the probes behind this section; the
measurements quoted above are from ones that could not make it.

Snapshot ordering and pid identity both matter. The snapshot must happen
while the CLI is alive, because orphaning destroys the parent links needed to
walk the tree; and each entry stores a creation time, because Windows recycles
pids and the gap between snapshot and reap is exactly when the CLI's pid
becomes available for reuse. Killing on a bare pid could shoot an unrelated
process — a worse bug than the leak.

`_cli_pid()` reads SDK-private attributes (`client._transport._process.pid`)
and fails soft to `None`. Because a silent `None` would quietly restore the
leak, `test_sdk_still_exposes_the_cli_process_we_reach_for` asserts those
attributes still exist.

**Invariant:** any child that must outlive the server — currently only the ⟳
Restart replacement — has to pass `proc_guard.breakaway_flags()` in its
`creationflags`. Forgetting it means the restart kills its own replacement.
The job sets `JOB_OBJECT_LIMIT_BREAKAWAY_OK` to make that possible;
`breakaway_flags()` returns 0 when no reaper is installed, so it's always safe
to add.

The `--detach` parent and the picker console intentionally do *not* install a
reaper: the parent exits immediately and would otherwise take the real server
down with it.

## 6c. CLI memory recycling (`SDKBridge._maybe_recycle_cli`)

Anthropic's bundled `claude.exe` leaks **committed** memory per turn. Measured
2026-09-01 on a host running five sessions:

| | commit charged | in RAM | in pagefile | nowhere |
|---|---|---|---|---|
| system | 254.60 GiB of a 255.95 GiB limit | 49.29 | 20.60 | **184.71** |

| image | procs | private | working set | ratio |
|---|---|---|---|---|
| `claude` | 5 | **173.57 GiB** | 12.21 GiB | **14.2x** |
| `chrome` | 45 | 7.26 GiB | 6.12 GiB | 1.19x |
| `python` (incl. this server) | 20 | 1.34 GiB | 0.40 GiB | 3.3x |

Sampling those processes across a 25 s idle gap gave flat-to-negative deltas
for the idle ones and **+21.85 MiB for the one taking a turn**, which places
the growth in per-turn work inside the CLI — not in this orchestrator (its
parent `python.exe` held 0.55 GiB after 88.9 h) and not in the browser.

Two things about *commit* make this worse than an ordinary leak, and both are
why the gauge reads `PrivateUsage` rather than working set:

- **It is invisible to RSS.** 184.71 GiB of the charge was reserved and never
  touched, so it lived in neither RAM nor the pagefile. A monitor watching
  working set would have shown 12 GiB and called the machine healthy.
- **Windows does not overcommit.** The charge is deducted from a system-wide
  limit at `VirtualAlloc(MEM_COMMIT)` whether or not anything is stored, so it
  starves *unrelated* programs. Observed: a 6.95 GiB render allocation refused
  on a box with 20.97 GiB of RAM free.

We can't fix it upstream, but a process's leak is bounded by its lifetime, so
we end the lifetime: `reconnect()` — disconnect, reap, `--resume <session>`.
That is the identical path `/model` and `/effort` take on every use, so the
session id, transcript, cwd and context all survive; the replacement starts at
its baseline.

**The whole design is in *when* it is allowed to fire.** A recycle at the wrong
moment is not a slow session, it is lost work:

- **No turn in flight** — the in-flight tool result would be discarded. Given
  by the call site: the check sits at the very bottom of `_between_turns()`,
  after the interrupt, `/compact`, queued-prompt and background-task branches
  have all had their chance to return. It is the one quiescent point in the
  loop.
- **No background tasks** — the CLI's task registry is in-memory
  (`AppStateStore`: `tasks: {}`) and `--resume` does not rehydrate it, so a
  recycle orphans the bookkeeping for anything still running: no completion
  notification, no `TaskOutput`, no `Monitor`. The OS processes themselves
  survive (they are in no job object, and the CLI's `gracefulShutdown` reaps no
  children), so this costs tracking rather than work — but the leak is slow
  (0.08–0.65 GiB/h), so waiting it out is free by comparison.
- **On the worker task** — a `disconnect()` from any other task cancels the
  worker through the SDK transport's anyio cancel scope, and the SDK's
  `suppress(Exception)` eats the evidence. See `_warn_if_foreign_task`. Hence
  `/recycle now` is an event-queue kind (`recycle`) the worker drains, never
  something a WebSocket handler does inline.
- **Growth above the baseline** (`cli_recycle_min_reclaim`, 1 GiB). `connect()`
  records `state.cli_mem_baseline` right after the resume is read, so it
  includes the transcript. Without this, a session whose *honest* fresh-CLI
  cost already exceeds the limit — a 1.29 GB JSONL will do it — would recycle
  on every single turn and never once get under it, paying a full multi-minute
  `connect_timeout_for()` resume each time to reclaim nothing.
- **Cooldown** (`--cli-recycle-cooldown`, 600 s) as a hard backstop on the same
  cost.

A failed recycle is caught and reported, never raised: this is awaited from
`_between_turns`, so an escaping exception would end the worker and leave the
session reading "idle" while every later prompt lands in a queue nobody reads.

Surface area: `--cli-recycle-at GIB` (default 8, 0 disables),
`--no-cli-recycle`, `--cli-recycle-cooldown SECS`; `/recycle` reports,
`/recycle <GiB>|off|on` retargets at runtime (via `state.cli_recycle_at`,
shadowing the flag the same way `_max_context_tokens` does), and `/recycle now`
forces one — skipping the threshold and the cooldown, which pace an *automatic*
policy, but **not** the safety conditions, which protect work in flight. The
status bar shows a `cli` field, hidden until the process passes half the
threshold so it stays silent in the common case.

## 6d. A reconnect is not free while background tasks are running

The bullet above — "no background tasks" — was, for a while, `_maybe_recycle_cli`'s
*private* virtue. There are eight callers of `reconnect()` and it was the only
one that checked. `/model`, `/effort`, `/thinking`, `/connect`, the
transport-death recovery, the `auto_reconnect`-after-a-failed-turn path and the
context trim all cleared a live `state.background_tasks` and recorded it with a
`log.info` nobody reads.

The lost `TaskOutput` handle was the smaller half. The larger half:
`_between_turns()` parks the session in bg-wait **only** while
`state.background_tasks` is non-empty, and leaves that park on the
`bg-all-done` wakeup `_complete_bg_task` sends when the dict drains. Clearing
the dict from underneath it skips the park entirely — so an autonomous session
waiting on background work dropped straight to idle, was never woken, and said
nothing, while the processes it had spawned carried on unattended.

So the knowledge moved down into `reconnect()`:

- **`_orphan_bg_tasks(why)`** clears the registry *and broadcasts a warning
  naming the tasks* (first five, then "and N more"). Losing the bookkeeping is
  sometimes unavoidable; losing it silently never is. A task we failed to parse
  falls back to `task <id>` rather than an empty string — the unparseable one is
  exactly the one worth naming.
- **`_reconnect_or_defer(reason)`** is what the *discretionary* commands call.
  `/model`, `/effort` and `/thinking` want a new CLI, but not at the price of
  orphaning running work, so with tasks in flight the request is recorded in
  `_deferred_reconnect` and the user is told — including that `/connect`
  overrides. This is the same trade `_maybe_recycle_cli` already makes.
- **`_flush_deferred_reconnect()`** applies it at the two points the session can
  become quiescent: the top of `_between_turns()` (tasks drained during a turn —
  placed *above* the queued-prompt branch, so the next prompt runs under the new
  settings rather than one turn late) and the wakeup branch of
  `_await_next_prompt()` (`bg-all-done`, which is the common case, since a
  parked session has no turn boundary coming).
- **Any `reconnect()` clears `_deferred_reconnect`.** The new CLI is built from
  current state, so a pending switch has already applied; leaving the flag set
  would reconnect twice.

What is deliberately *not* deferred:

- **`/connect`** — the user overruling us on purpose, having been told the cost.
  It sets `reconnect_forced` in the `_between_turns` drain.
- **A dead transport** (`_CONNECT_TRANSPORT_DEAD`) — there is no CLI left
  holding the registry, so waiting protects nothing. Goes to
  `_recover_dead_transport`, which is bounded and announced.
- **The context trim** is *skipped*, not deferred: `trim_session()` mints a new
  session id before the reconnect would happen, so postponing the reconnect
  would leave `state.session_id` pointing at a session the live CLI is not
  resumed on. Declining keeps the two in agreement and costs nothing — a session
  parked in bg-wait is not accumulating context, and the check runs again after
  the next turn.
- **`/clear`** wipes the registry along with everything else, which is what it
  means — but it now names what went with it, and drops any deferred reconnect
  (its own `connect()` applies the settings).

Pinned by `tests/test_reconnect_bg_tasks.py` (37 tests) and the `reconnect`
target of `tools/mutate.py` — 20 mutations, each undoing one part of the above,
all caught.

## 7. Frontend (`static/`)

Plain ES modules, no bundler. One WebSocket, opened by `app.js`, which owns
reconnection and dispatches every inbound message type to a module:

| Module | Responsibility |
|---|---|
| `app.js` | WS connect/reconnect, message router, URL/`?rid=` handling, global keys |
| `chat.js` | Message stream: text, tool calls, thinking blocks, results |
| `status.js` | Top status bar from `status_update`, and the line above it saying a hub restart is under way (§9, *And every session tab*) |
| `favicon.js` | The tab's icon: a dot in the colour of the session's state (below) |
| `panels.js` | Live tool / background-task / todo panels from `panel_update` |
| `lobby.js` | `☰ Sessions` overlay (§8) |
| `move.js` | `/move` — move this session to another account and/or directory (§8) |
| `diff.js` | Side-by-side edit diffs |
| `usage.js` | `/usage`: draws the plan limits in the modal, as Claude Code does (§6f) |
| `commands.js` | Slash-command input + completions |
| `util.js` | Shared helpers |

Styling: `styles.css` holds layout/structure; `theme.py` generates the CSS
variables it consumes, so themes never require CSS edits.

The hub serves `static/` from disk on every request (`serve_static`,
`no-store`), so a tab loaded after an edit runs the new page against
whatever hub is running. Scripts go out as `text/javascript; charset=utf-8`
and the stylesheet as `text/css; charset=utf-8` (`_MIME_TYPES`): they hold
literal non-ASCII characters (`panels.js`'s ✕), and a script served without
a charset is read in its page's encoding, or a browser's guess. Until
2026-12-17 scripts went out as `application/javascript` with none. Tests in
`test_chat_page_policy.py`; mutation target `pagepolicy`.

### How the chat renders what the model writes

`chat.js`'s `_md` turns an assistant message into HTML with **markdown-it**
(14.3.3, MIT, vendored as `static/vendor/markdown-it.min.js` with its licence
beside it, and loaded by `index.html` before `chat.js`). It is a CommonMark
parser, and CommonMark is what models write. Asked for on 2026-10-23, in
place of a hand-written renderer whose every CommonMark corner (nesting,
fences, emphasis inside links) had been a bug report of its own.

`_markdown` configures it once:

- **The line breaks the model wrote are kept** (`breaks`), so a `**Label**`
  line over its paragraph stays two lines. Blank lines make paragraphs.
- **Raw HTML is shown as text** (`html: false`), and **an image is a link to
  it**, never fetched (`image` disabled).
- **Addresses written out are links** (`linkify`), but nothing is guessed
  (`fuzzyLink`/`fuzzyEmail` off): `server.py` is a file, not a site in
  Paraguay.
- **The chat's own markup**: `code.md-code` for a code span; a
  `div.code-block` with `data-lang` and a `span.code-lang` label for a code
  block, the info string's first word its language; `div.md-h.md-hN` for a
  heading; `md-list`, `md-table`, `md-hr` and `md-quote` on the rest.
- **Links go to the web or an address only** (`_neuterLinks`, a core rule;
  `SAFE_HREF`: `http(s):`, `mailto:`). A model can be led by what it reads
  into writing `[text](javascript:...)`. Any other target, including a file
  path, which would resolve against the hub, is shown as its text with the
  target in a tooltip (`.md-link-inert`), as written rather than as encoded
  (`normalizeLinkText`). `validateLink` passes everything so that such a link
  is parsed, and shown as its text rather than as the markdown it was written
  in. A web link opens in a new tab, `noopener`.
- **A Windows path in prose is shown as written** (`_windowsPath`, an inline
  rule before `escape`): after a drive's `C:` or starting a share's `\\`, to
  the end of its last segment (`WIN_PATH`). CommonMark would take the `\.` in
  `C:\Users\me\.claude` for an escaped `.`, and its `_`s for emphasis. A
  segment may hold spaces when another `\` follows it, and none of what a
  Windows name may not, so a path stops at the next drive and at markup; what
  closes around it (`**`, `_`, a sentence's `.`) is not its (`PATH_TAIL`).
- **A dunder name is a name** (`_dunder`, before `emphasis`): `__init__` is not
  `init` in bold.

Before parsing, `_asMeant` rewrites the few things CommonMark reads otherwise
than a model means them, line by line. The lines markdown-it reads as code
(`_codeLines`, a block-level parse of the text first: a fenced or indented
block's, but for a list item's own line its code starts on, `- ```sh` or
`-      x`, which is the item's to read) are left as written, tabs and all,
only moved in with a sub-list they are under:

- **A sub-list written short of its item's text nests.** CommonMark nests a
  line under an item only if it reaches the item's text, three columns under
  `1. `, and a sub-list two spaces in ends the list instead: the flattening
  that was reported. A list item at least two columns past its parent's
  marker but short of its text is moved in, with everything under it (`shifts`).
- **Text at the margin straight after a list ends it.** CommonMark would read
  it as the last item's paragraph going on ("lazy continuation"); a blank
  line goes before it, unless code is before it, whose block the line ends.
- **A numbered sub-list starting past 1 starts.** CommonMark lets only a list
  starting at 1 interrupt its item's text. Such an item is written as `1.`
  (`01.` for `12.`, keeping its width), and `_listStarts`, a core rule, puts
  its number back from the line it was on. A blank line would have done it
  too, but would make the whole list loose, every item a spaced paragraph.
- **Tabs** in a line's indentation and after its markers become the spaces
  they stand for, to the next multiple of four, as CommonMark reads them. An
  item's text is where CommonMark has it: one past the marker for an empty
  item, or one followed by five spaces or more (code in the item).
- **Markers stacked past 16 on one line** (`- - - - … x`) are text from there
  on: markdown-it drops what is nested past its own limit. The 17th marker is
  escaped (`\-`, `12\.`). `STACKED` matches the indentation once, so that no
  two of its parts compete for the same spaces: a line of markers spaced six
  apart took the old pattern 32 s.

Should the library fail to load, a message is shown as its text, escaped,
and the console says so once.

The page that renders all this, `index.html`, is served under a
Content-Security-Policy, `CHAT_PAGE_CSP`: `script-src 'self'`, so only its own
script files run. That closes the whole class (inline script, `javascript:`
URLs, event handlers written into the page) rather than each way in. The page
needs none of those itself, which a test pins. So is `switch.html`, the page
`?resume=<id>` and `?cwd=` open (§9), which shows what the address asks as
text alone. Other pages (`resume.html`, `settings.html`) have inline script
and no policy.

Tests: `markdown_lists.test.js`, `markdown_code.test.js`,
`markdown_links.test.js` and `markdown_text.test.js` (jsdom, through
`tests/md_harness.js`, which loads the library and `chat.js` as the page does
(`tests/chat_source.js`) and fails a test on any warning or error the renderer
logs), and `test_chat_page_policy.py`. Mutation targets: `md-lists`,
`md-code`, `md-links`, `md-text`, `pagepolicy`.

### The tab's icon shows the session's state

Asked for so that a session can be read from the tab strip without switching
to it. A tab viewing a session shows **one dot filling the icon**, in the
colour the status bar writes its state in. `Status.update` hands every
snapshot to `Favicon.update`. The table of which CSS variable each state
(`busy_class`) is written in is `Util.STATE_COLOUR_VARS`, shared by the status
bar's text and the dot so the two cannot disagree:

| Dot | State |
|---|---|
| red | `error` (rate limited, not authed, api error, open elsewhere), `shutdown` (disconnected for good, or the server shut down) |
| yellow | `compacting`, `connecting`, `reconnecting` |
| green | `working` |
| purple | `bg-wait` |
| grey | `idle`, but purple while background tasks run (`bg_count`), a loop is scheduled (`wakeup_at`), or a resume after a usage limit is (`limit_resume_at`): work to come, which the status bar shows in fields of its own |

The status bar shows one state, and the hub chooses it (`state_to_status_dict`),
so the dot needs no precedence of its own: a turn with background tasks
running is `working`, green ("green takes precedence over purple", as asked),
and compacting during bg-wait is `compacting`, yellow. The hub's order also
means the dot is purple, not red, for an auth error, an API error or a session
open elsewhere while background tasks run, because the status bar then shows
`bg-wait` too; only rate limiting outranks them.

The dot replaced a rack of three small LEDs, one fact each, which could show
several states at once but could not be read at the size of a tab icon. What
the dot gives up is telling apart states that share a colour: compacting and a
dropped connection are both yellow, and an error and a server that has gone
are both red. The status bar still says which. The dot has a dark rim, so a
pale colour stays visible on a pale tab strip.

- **Colours are read, not copied.** `getComputedStyle` on the page's CSS
  variables resolves through `var()` chains (checked in Edge), so a theme that
  changes `--green` changes the dot. Only plain colour syntax is used; a
  theme value that is anything else falls back to the default theme's colour
  rather than being written into the SVG.
- **The icon only changes when the state does.** Snapshots arrive every
  couple of seconds, and rewriting the `<link>` each time makes some browsers
  refetch it.
- **A tab with no session shows the app's own icon and keeps it.** That is
  `favicon.svg`, the rack, which is also what a tab shows before its session
  attaches. `lobby.js`'s `_setLanding` switches back to it, and updates are
  ignored until the tab attaches again. A lobby tab gets no status updates,
  so any dot it showed would be stale, including the yellow a socket drop
  would otherwise show with nothing ever to clear it.

Limit: a background tab that the browser has *frozen* runs no script, so its
icon catches up only when the tab is shown. A throttled tab still handles
socket messages, and so still updates.

Pinned by `tests/favicon.test.js` (27: each state alone and with others, not
connected, each state's own variable under a theme that tells them apart, the
dot's size and rim, sanitising, rewrite suppression, the lobby) and seven tests
in `reconnect_on_show.test.js` that drive the real page: status updates, green
over purple, a dropped socket, an exhausted reconnect, a closed session.
Mutation targets are `favicon` (`favicon.js` × 16), `favicon-util` (the shared
table × 7), `favicon-status` and `favicon-lobby` (the two wiring lines).

### Closing a tab can ask first (`--confirm-close`)

Asked for on 2026-10-27: "confirm with a popup before the user can close a tab
that's in any state other than idle (and maybe waiting for a loop)". With
`--confirm-close`, a tab asks before it closes unless its session is **resting
idle**: the grey dot above. `Util.restsIdle` is that rule, and `Favicon` and
`LeaveGuard` (`static/leave_guard.js`) both use it, so they cannot disagree. So
it asks while the session is working, connecting or compacting, runs
background tasks, waits on a scheduled loop or a resume after a usage limit,
or shows an error, and while the hub cannot be reached, since the session may
be busy. It does not ask once the hub has shut down, when there is nothing left
to watch, nor in a tab with no session. Closing one tab of several stops none
of this. Closing the last can: with auto-shutdown (on under `--open` and
`--detach`) the hub shuts down 30 s later, and its turns and background tasks
with it, and a session no tab is left on is closed by the idle teardown once
nothing keeps it busy.

- **The browser asks, in its own words.** A page can only ask for the question,
  by cancelling `beforeunload` (both `preventDefault` and `returnValue`, which
  different browsers read), and cannot word it. Browsers ask only once the user
  has clicked or typed in the page, so a tab opened and only watched closes
  without a question; mobile browsers may not ask at all.
- **`beforeunload` cannot tell closing from navigating**, so the page marks its
  own navigations as on purpose (`LeaveGuard.leavingOnPurpose`, for 3 s from
  the latest): a server's `navigate`, the reload after a hub restart, the
  Reload button of a refused connection, the "go to the window that has it"
  redirect, a popup blocked into an in-place open, and a window name that is
  this tab's own (`lobby.js`'s `_navigate`, `_openInTab`). Opening another
  session or the lobby normally leaves this tab where it is.
- **What the page says of its own connection** (`connection: true`:
  reconnecting, shut down) carries only that, so the guard lays it over the
  last snapshot the hub sent, keeping `confirm_close`.
- **For the whole hub.** The flag reaches the tab in every status snapshot
  (`confirm_close`, from the session's `Config`). A launch that joins a running
  hub hands it over (`_hub_launch_kwargs`), and the hub turns it on for itself
  and every session it has open (`_turn_on_confirm_close`), since it is a
  preference about tabs rather than about one session -- after the launch's
  refusal checks, so that a refused launch changes nothing. A launch without
  the flag never turns it off, and a Restart passes it on to the hub that
  replaces this one (`api_restart`).

Pinned by `tests/leave_guard.test.js`, five tests in
`reconnect_on_show.test.js` on the real page, and `tests/test_confirm_close.py`;
mutation targets `leaveguard`, `leaveguard-util`, `leaveguard-status`,
`leaveguard-lobby`, `leaveguard-app`, `leaveguard-server` and
`leaveguard-state`.

### Ctrl+Up recalls the session's own prompts

Asked for on 2026-10-27: "make ctrl+up history specific to that
session/window, not global to all sessions". `commands.js` keeps a history per
session, in `localStorage` under `prompt-history:<session id>`, so it outlives
the tab and a reload. `prompt-history-sessions` orders the histories by use,
and only the 100 most recently used are kept, fewer while the storage is full.
The tab learns its runtime from `attached` (`Commands.setRuntime`) and its
session's id from each status snapshot (`Commands.setSessionId`):

- **Another runtime, another history.** A tab that switches session in place
  (a phone) leaves the old one's history behind.
- **Another session, another history**, in the same runtime too: `/resume`
  and `/cwd` open one there, and `attached` says which.
- **A new id in the same runtime keeps it.** That covers a context trim (the
  same conversation under a new id), a `/clear` in the tab, and a `/move`'s
  copy, which `move_done` marks as carrying the history over. What the tab
  holds joins the new id's stored history, less what is there already
  (another tab on the session may have carried it over first). So does a
  prompt typed before a new session had its id.
- **Two tabs on one session share it.** The stored history is read again
  before a prompt is added to it and when recalling starts, and what the tab
  holds that the storage lacks (a line there was no room for) is kept.
- **A full storage** gives up at most five other histories for one save: full
  of something else, it would otherwise be emptied of all of them for nothing.
- **The one history every session used to share** (`prompt-history`) is left
  as it was and not read. It has no line that may hold a key, which that
  history kept out too.

Pinned by the prompt history tests in `reconnect_on_show.test.js`; mutation
targets `history`, `history-status`, `history-app` and `apikey-history`.

### A sent prompt is tracked by id, not by "did anything come back"

Each prompt the tab echoes optimistically carries a `prompt_id`, and the server
answers with `prompt_ack {prompt_id, disposition}` — `queued`, `enqueued`,
`immediate` or `rejected` — sent to that socket alone. The tab's 8s watchdog
does not clear on the ack; it *reads* it at the deadline and asks whether the
session's state is consistent with it. Only `enqueued` obliges a turn to start,
and only its violation escalates ("the server accepted your prompt but this
session never started running it"). No ack at all keeps the original meaning:
half-open socket or dead server → close and reconnect.

**The session's state is read from the status's own facts, not its label.**
The status snapshot carries `busy` (a turn is running) and `connecting` (its
CLI is connecting): what the hub routes a prompt by (a prompt sent during
either is queued). The tab takes `_isBusy` (whether to draw a prompt itself
and watch it, the stop button) from the two, and the watchdog's "it started"
latch from `busy`. Until 2026-12-16 both were read off `busy_class`, where
"rate limited" outranks "working" and "connecting". Reported: *"two out of two
or so times I /move'd a session to a new account and then told it to continue
there, it took a few seconds, then I got 'The server accepted your prompt but
this session never started running it — its worker may be wedged' … and then
the message worked anyway eventually."* The log and the copy's transcript
show the sequence for the 05:14 move ("Opal Studio banner Alice round-trip",
a 4 MB session): the prompt was taken at once (`run_turn start` 05:15:17.538,
the CLI's enqueue 10:15:17.542Z), but the copy had taken the old account's
weekly limit for its own (§8, "The old account's usage limit stays behind"),
so the bar read "rate limited · resets Dec 20 5:00pm" while the turn ran, until
the model's first message, 17 s later (10:15:34.596Z), cleared the rejection.
At 8 s the tab, having seen no "working", called it wedged. A live limit does
the same to any prompt sent into it: the turn runs straight into the limit, under
a bar that never stops saying "rate limited". It also left the
stop button down during such a turn, and drew a prompt typed then, which the
hub queued and drew again when it sent it. The 2026-12-16 guess that the
prompt sat queued behind the copy's connect was wrong: a runtime is
`connecting` from `br.start()` on, and a prompt sent then is acked `queued`.

**A prompt waiting on a connect is not called wedged.** An `enqueued` prompt
whose session is connecting at the deadline -- its worker found the CLI dead,
or gave up connecting and was woken by the prompt -- waits for the connect,
which the bar shows as "connecting (Ns)", and the deadline starts again when
the connect is over: a turn that has not started 8 s after that is reported,
as a prompt the session has not started since its connect ended, not as a
wedged worker -- the connect failed, and said so itself, or came up without
running it. A connect cannot hang: it has a budget (§6). Before, `connecting`
set the "started" latch, so a session that came out of its connect idle,
never running the prompt, was never reported.

**A watch ends when the tab attaches elsewhere** (an `attached` that is not
a resume of the same stream, on a socket that had attached before): a prompt
sent to one session is not judged by another's status. Waiting on a connect
made the window long enough to matter. A socket's first attach keeps the
watch: on a new socket the old one's watch is gone already (`_connect`), and
the prompts typed while it was down are sent, and watched, as the hub first
answers, just before that attach is read (`_flushPending`).

**A hub that does not send `busy` and `connecting`** -- one started before
the page's code, which the hub serves from disk, so any tab loaded after an
update and before a hub restart -- is read by its label as before:
`working` and `compacting` are a turn, `connecting` a connect. `status.js`
reads the loop field's "after this turn" from `busy` the same way.

Tests: the watchdog cases in `reconnect_on_show.test.js` (a turn under a
limit's label, one that ran into the limit inside the deadline, typing under
a limit and during a connect, a slow connect, a connect that ends idle, a
watch on another session, an older hub, a real wedge, a loop's wakeup during
a turn under a limit); `test_prompt_ack.py` (the status's facts under a
limit, and the ack agreeing with them); `test_shutdown_status.py` (the last
status says nothing runs). Mutation targets `watchdog-app`,
`watchdog-status`, `watchdog-state`, `watchdog-server`.

The ack is emitted once, by a wrapper around `_dispatch_ws_message` that
defaults to `immediate` for any branch that didn't disposition the prompt. A
missing ack does not fail safe — it closes a healthy socket — so totality is
enforced structurally rather than per-branch.

A session parked unable to connect (`state.connect_blocked_msg` set — currently
only a refused duplicate-session resume) is a deliberate `rejected`: enqueuing
would strand the prompt on an `event_queue` the parked worker isn't draining as
a turn, which is exactly the `enqueued`+idle case the watchdog escalates. So
`_enqueue_prompt` rejects it, re-surfacing the real reason, and the worker parks
in `_wait_for_reconnect_trigger()` (alive, so `/connect` can recover once the
other holder is gone) rather than exiting. `_send_initial_state` replays the
reason to a tab that attaches after the original broadcast. See resolved-issues.md.

*Why:* the watchdog used to clear on *any* inbound message, which the 30s forced
status heartbeat disarmed for free. A session whose worker had been silently
cancelled kept the tab on "idle" indefinitely with no complaint. See
resolved-issues.md.

### An idle tab must cost nothing

The status ticker fires every 2s per runtime, whether or not anything changed.
That looks free and isn't: each delivery wakes every viewing tab for a socket
read, a JSON parse, four panel renders and — if any of them touches the DOM —
a style recalc, layout and repaint of a document holding **tens of thousands of
elements** (a replayed session is ~48 DOM elements per message, so the default
`max_dom_messages: 2000` caps a tab at ~95k). Measured against the real UI with
Playwright, a session doing *nothing* cost **~2.7% of a CPU core per open tab,
forever**; with four tabs open orchestrator2 was the heaviest thing in the
browser. Main-thread JS was only 0.02% of that — the cost was almost entirely
the repaint pipeline, which is why a JS profile alone made the tab look idle.

Two independent rules keep it near zero, and both are load-bearing:

1. **The server doesn't send unchanged snapshots.** `_tick_runtime()` serialises
   status+panels, compares against `rt.last_status_sig`, and broadcasts only on
   a difference — plus a forced resend every `_STATUS_HEARTBEAT_SECONDS` (30s)
   so a wedged ticker is still distinguishable from a quiet one. Safe because
   `state_to_status_dict()` has no per-tick clock fields when idle: the elapsed
   "working (0:00:04)" label only ticks while `busy`, and `status.js` runs its
   own 1s local timer for that anyway. The bell flush deliberately sits
   *outside* the suppression.
2. **Every renderer is idempotent.** Panels and status bar compare before they
   write. The subtle traps, all of which were real:
   - a guard that `return`s *after* the write (the empty-state `innerHTML` in
     `_renderTools`/`_renderBg` was rewritten every tick);
   - no guard at all (`_renderTodos` rebuilt its whole list, re-ran a
     `querySelector` and re-attached a listener every 2s forever — the single
     largest offender);
   - `textContent = x` with an identical `x`, which still replaces the text
     node (hence `_setText`/`_setHTML` in `panels.js`, `_set` in `status.js`);
   - `classList.add`/`remove` of a token already in / not in the set, which
     re-serialises and re-sets the whole `class` attribute. `classList.toggle`
     with an explicit force argument does *not*, so prefer it. `Commands.setBusy`
     hit this and was, after everything else was fixed, still repainting the
     whole document every 2s on its own.

The regression tests are `tests/test_status_ticker.py` (mutation target
`status-ticker`). The end-to-end check is
`tools/probe_mutations.py`, which watches a live tab with a `MutationObserver`:
**an idle tab must report zero DOM mutations.** That assertion is far easier to
reason about than a CPU number, and it's what caught the `setBusy` write.

> Measurement notes, because two earlier attempts here were wrong. Chrome's
> *renderer* CPU is what matters and `Performance.getMetrics` can't see it —
> `TaskDuration` covers only the main thread, so paint/raster/composite are
> invisible. Do not leave the CDP sampling profiler running while measuring
> process CPU: its sampling thread lives inside the renderer and made an idle
> tab read 8.9% instead of 1.7%. And never measure "no WebSocket" by *closing*
> the socket — that trips `app.js`'s reconnect and replays the entire history.
> `tools/measure_tab_cpu.py` handles all three pitfalls.

### Nothing that must keep working may be gated on an animation frame

A **hidden** window — minimised, fully covered by another window, or a
background tab — gets **zero** `requestAnimationFrame` callbacks, and its
`setTimeout` is clamped to one second, then to one *minute* once Chrome's
"intensive throttling" starts five minutes in. WebSocket delivery is **not**
throttled. So messages keep arriving and keep being appended while everything
scheduled on a frame is frozen — and any *"already scheduled, skip"* latch
guarding an rAF stays latched for the entire time the window is hidden.

`_maybeTrimOldMessages` was exactly such a latch: `_trimPending` went true, its
frame never ran, `max_dom_messages` silently stopped being enforced, and the
list grew without bound. Meanwhile every append still did
`scrollTop = scrollHeight`, which forces a synchronous layout of the whole
list — O(nodes) — so the append rate decayed as the list grew and **stayed**
decayed after the window was shown, because the DOM was still enormous. That is
the reported *"it only adds a few lines per second"*. History replay was a
second route to the same symptom: it yields with `setTimeout(_renderBatch, 0)`
between 50-message batches, and 1s-per-50 is a drip-feed.

It also explains the *"sometimes it's already up to date"*: a window that is
merely **unfocused but still visible** keeps getting frames, so none of this
happens. Focus is not the relevant fact; `document.hidden` is.

The rule, and how `chat.js` holds it:

- **`_onNextFrame(fn)`** runs `fn` immediately when `_hidden()`, otherwise on a
  frame. `_maybeTrimOldMessages` uses it, so the cap holds while hidden — which
  is precisely when the list grows fastest and with nobody watching.
- **`_scrollToBottom()`** returns early while hidden, setting
  `_scrollPendingOnShow`. One catch-up scroll on `visibilitychange` settles the
  whole backlog instead of one forced layout per message.
- **`visibilitychange`** also cancels the two collapse gaps
  (`_cancelGap`/`_cancelShortGap`). Those exist to hold a *visible* reading
  position steady, and `_maybeTrimOldMessages` returns early while either is
  open — a gap left open across a hide is the unbounded-growth bug by another
  route. For the same reason a collapse in a hidden window opens none, and so
  reads no layout for one.
- **A collapse holds still only text that is on screen.** The gap keeps the
  text above a collapsing run of tools where it was, by holding the space the
  run gave up open at the bottom. When the run started at or above the top
  edge of the view (`_textAboveShown`), none of that text was showing and
  there is nothing to keep still. Before 2026-10-27 the gap then held the view
  on the space the run had left, and a run that had filled the screen left it
  blank ("the tool list fills the view and then when they all collapse, the
  view is blank"), until enough new text came to fill it. Now following goes
  on, and the view shows the bottom: the collapsed line and what came after.
  Pinned by `tests/collapse_view.test.js`, with a small layout model; mutation
  target `collapse-view`.
- **`_reclaimStrandedTrim()`**, also on the hide side, closes the *other* door
  into the same bug: `_onNextFrame` only helps when the cap is crossed while
  already hidden. Cross it while **visible** and the trim is correctly parked on
  a frame — then hiding the window strands that frame, and `_trimPending` is
  latched exactly as before. So hiding runs any pending trim synchronously.
  (Mutation testing found this; the tests and the original fix had both missed
  it.) The show side needs no counterpart: a trim that survives to the next
  `_maybeTrimOldMessages` is re-armed there anyway.
- **`_trimNow()` is idempotent on purpose** — it re-reads the child list and
  re-checks the cap. That is what makes the frame orphaned by
  `_reclaimStrandedTrim` harmless when it finally fires, and it is why no
  `cancelAnimationFrame` bookkeeping exists here: a `_trimFrame` id would be
  code no test could distinguish from its absence. Without the re-check a late
  frame would compute a removal count against a list already under the cap and
  delete *live* messages.
- **`_replayHistory`** wraps its batch in `do { … } while (idx < n && _hidden())`
  — a **loop**, not a recursive call, so a large history doesn't nest a stack
  frame per batch. It still yields normally while visible, which is the only
  case where responsiveness is worth anything.
- **The trim removes with one `Range.deleteContents()`**, not `remove`
  successive `removeChild` calls.
- **What the trim removes is let go.** `_toolBlocks` (tool use id → block,
  to pair a result with its tool) used to keep every block ever drawn, so a
  trimmed one stayed alive, its result's text with it, for as long as the tab
  was open: the cap bounded the DOM but not the memory. `_forgetToolBlocks`
  drops the removed ones; a result that still comes for one is drawn on its
  own, as for any tool the tab never saw. So do the opened blocks' list
  (`_opened`), and the text they held is taken off the list's count
  (below, "The list is bounded by its text").
- **`_scheduleStreamRender` deliberately stays a bare rAF** and must not be
  "fixed" to match. It re-renders the *entire* accumulated `_streamingText`, so
  the one frame that runs on becoming visible produces fully caught-up text,
  whereas running it eagerly would re-render the whole markdown body once per
  delta for nobody. `_flushStreaming` cancels it and renders synchronously, so a
  turn ending while hidden still lands its text.

**A frozen tab is the other half.** Everything above assumes the hidden
window still *runs script*, so messages are appended as they arrive. A
background tab the browser has **frozen** (Chrome/Edge freeze eligible
background tabs to save power) runs none at all: its WebSocket messages wait,
and are handed over together the moment it is shown — when `_hidden()` is
already false. Reported 2026-09-26: *"the recent history being replayed at a
certain rate when i switch to a tab ... the bg-wait time quickly catching up
to present ... i can't read the backscroll because it keeps stealing the
scroll down to the bottom."* Each message did its own `scrollTop =
scrollHeight`, a forced layout of up to ~95k elements, with paints in
between: the drip, and the view pinned to the bottom throughout. Now:

- **`_scrollToBottom()` scrolls once per frame**, not once per call: it requests
  one `_scrollNow` frame (latched by `_scrollFrame`), which does the gap
  maintenance and the scroll. Only the last scroll before a paint is ever
  seen, so nothing visible is lost, and a whole backlog costs one layout. A
  scroll may wait for a frame where the trim may not: it matters only when
  something is painted, which is when frames exist. Hiding releases the latch
  into `_scrollPendingOnShow`, so a frame a browser discards cannot leave it
  set — the `_trimPending` bug's shape.
- **User intent stops following at once** — wheel up, a touch drag down,
  PageUp/ArrowUp/Home, a press on the scrollbar. The throttled scroll check
  decided 60 ms after the fact, and a message landing inside those 60 ms had
  already scrolled back to the bottom, so it saw "at the bottom" and kept
  following. Coming back down re-arms it through that check, as before. The
  check itself no longer reads a burst as the user leaving (§7, *A resumed
  backlog is drawn in one go*).
- **A resize of the list's box scrolls as a message does** (`chat.js` `init`,
  a `ResizeObserver` on `#messages` calling `_scrollToBottom`). The box
  changes size with what is around it -- a prompt grown to several lines,
  the line above the status bar saying a restart is under way (§9), the
  window, a side panel -- and the scroll position kept as it was left the
  newest lines below the fold until the next message (Opus review of
  `851f4ed..a38abe3`, for the restart's line). A follower stays at the
  bottom, a reader where they are. It watches the **border box**
  (`box: 'border-box'`), which the list's flex parent sets, so neither a
  message nor the padding the collapse gaps write calls it: the content
  box, the default, is what that padding changes under the global
  `box-sizing: border-box`, and watched, each gap write called the scroll
  back, one more frame and whole-list layout a write (checked in headless
  Chromium against a fake socket, 2026-12-19: six padding writes, six
  calls and six frames; none on the border box, which the hint's line and
  the window still resize; Opus review of `a38abe3..2e70d61`). **A phone's
  keyboard is not among the resizes:** the viewport meta has no
  `interactive-widget=resizes-content`, and without it Chrome on Android
  (from 108) and Safari on iOS shrink only the visual viewport, leaving the
  list's box as it was, by their documentation -- not checked on a phone.
  `tests/hidden_window.test.js`; mutation target `chat-resize`.
- **Only a prompt typed in this tab forces the view down.** `app.js` marks its
  echo `local`; every other `user_message` — a queued prompt starting, a
  loop wakeup, a peer's message, another tab's prompt, any of them from a
  backlog — follows only a reader already at the bottom.
- **Timers count from when the state began.** The clock in `busy_label` is
  the time the snapshot was *sent*, so a backlog of bg-wait snapshots counted
  through old times. `state_to_status_dict` now also sends `busy_since` (epoch
  seconds, rounded so an unchanged state still serialises identically and the
  ticker still suppresses it) and `busy_prefix`, and `status.js` counts from
  the start for connecting, compacting, working and bg-wait. "working" gains
  too: it counted from the tab's first sight of the state, so a tab opened
  mid-turn read 0:0:00. A hub too old to send `busy_since` gets the old
  behaviour — static files are re-read per request, so a page can be newer
  than its hub.

The same reasoning applies to the **transport**, not just the rendering, and
that half is the more damaging one. `app.js` runs its reconnect backoff on a
`setTimeout`, so a hidden window retries on the throttled clock: the 20-attempt
budget that spans ~7.5 minutes while visible burns down over ~20 minutes of
1/minute ticks with nobody watching, and then latches auto-reconnect off
**permanently** (`_serverShutdown`), leaving a dead transcript that only a typed
`/connect` can revive. A laptop suspend/resume drops the socket while hidden
essentially by definition, so this is the ordinary case, not an exotic one.

`_onVisibilityChange` in `app.js` therefore reconnects on show whenever the
socket is not up — which also short-circuits an ordinary backoff that still has
up to 30s to run, since the user is present and waiting out a timer helps
nobody. Two distinctions make it safe:

- **An OPEN socket returns early**, because `reconnect()` treats that case as a
  *server-side* SDK-bridge reconnect and sends `/connect`. Firing that on every
  tab focus would be a command the user never typed. (A CONNECTING socket needs
  no check — `reconnect()` already refuses to open a second one.)
- **`_retriesExhausted` is tracked separately from `_serverShutdown`.** Both a
  deliberate `server_shutdown` and a `server_restart` latch `_serverShutdown`,
  and neither is ours to overrule — the first would just fail noisily, the
  second would race the Lobby reload-poll that is already running. Only our own
  patience running out is reversible. The flag is cleared in `reconnect()`; left
  stale it would make the *next* genuine shutdown look retryable.
- **Nothing says "working" after the hub has gone.** Reported 2026-09-29: *"i
  shut down the server, and two of my os sessions still said they were
  working"*. After `server_shutdown`, the hub stops every session's CLI, which
  takes seconds, and its status ticker went on sending each session's state
  until the process exited. The tab applied the last "working" it was sent, and
  with `_serverShutdown` latched nothing afterwards touched the bar. The input
  also kept its stop button, because only a status update ever cleared
  `_isBusy`. Now:
  - The page ignores `status_update` once the hub has said it is going.
  - `_nothingRunning()` takes the input and queue out of busy on
    `server_shutdown` and when retries run out.
  - On the hub side, `_broadcast_shutdown` stops the ticker (`_hub_going`), and
    first sends each session's tabs a last full status reading "server
    stopped", with `busy` and `connecting` false (what a page takes its busy
    state from since 2026-12-16; an older one read the label). A page loaded
    before the fix drops its busy state too, and gets every field, so a page
    older than the connection-only status keeps its title.

  Tests: `tests/test_shutdown_status.py` and three in
  `reconnect_on_show.test.js`; mutation targets `shutstatus-server`,
  `shutstatus-app`.

Tested in `tests/hidden_window.test.js` (16 tests) and
`tests/reconnect_on_show.test.js` (11 tests), which drive the real `chat.js` and
the real `app.js` in jsdom — the first with `document.hidden` **tied to** rAF
suppression (a harness that let frames run while claiming to be hidden would
test nothing), the second against a fake WebSocket and a manual clock so the
backoff is steppable. `pytest tests/` picks up every `tests/*.test.js`
automatically via `tests/test_frontend_js.py` (skipped if `node` or
`node_modules/` is absent; `python tools/npm_install.py` provides jsdom, the
repo's only JS dependency and a test-only one: section 10). A suite passes
there, and in the mutation sweep (`mutate.run`), only if it exits 0 *and*
its last line of output is its "<n>/<n> passed" summary, every test
passed: a test that awaits what never settles stops the runner before its
summary, and node, with nothing left to wait on, exits 0 all the same.

Every mechanism above is pinned by a **mutation sweep**, `tools/mutate.py`
(targets `chat` and `app`; the `reconnect` target of section 6d rides the same
tool, which is why it runs pytest as well as node): each of 23 mutations undoes
one part of the fix, and all 23 are caught. That
sweep is the reason this section can claim the tests verify the fix rather than
merely accompany it. It has repeatedly been the thing that found the real bug —
a vacuous gap test, a missing second `visibilitychange`, the stranded-visible-latch
hole above, a focus-triggered `/connect` nobody asked for, and a three-valued
`_shutdownCause` whose extra values no branch could ever read (replaced by the
boolean the logic actually used). **A mutation that survives is a fact about the
code, not a gap in the tests to paper over:** twice now the right answer was to
delete the unverifiable code rather than write a test that could not distinguish
its presence from its absence.

### A tab that loses its socket resumes; it does not reload

Reported 2026-09-27: *"often, a tab randomly changes its name from the session
name to 'orchestrator2', and when i click on it, it reloads the history …
tabs from other things than orchestrator2 never change their names OR have to
reload anything due to the tab falling asleep."*

Neither end closes a sleeping tab's socket. The hub runs uvicorn with
WebSocket pings off (`ws_ping_interval=None`), and its per-tab channel queues
and coalesces for a slow reader but never gives up on one. The page closes its
own socket only from the prompt watchdog. The hub's log shows the other side
already gone ("WebSocket is not connected"), followed by a burst of
full-history sends as the user clicks through tabs. **The browser drops the
socket of a tab it has put to sleep.** Two faults followed from that, both
ours:

- **The rename.** `app.js` reports a dropped, reconnecting or abandoned socket
  through `Status.update({busy_label, busy_class})`. `status.js` read the
  session fields that update doesn't carry as "no session": the tab title
  became `orchestrator2`, and the session and cwd fields became `--`. These
  updates are now marked `connection: true`, and `Status.update` stops after
  the state text for them. The session hasn't changed, only the connection to
  it, and the favicon already shows the drop (a yellow dot). The
  title is also kept in `sessionStorage` per `rid`, so a tab the browser
  discards and reloads, or one refreshed, shows its name before the socket is
  back.
- **The reload.** Every reconnect went through `_attach_ws` →
  `_send_initial_state`, which is `clear_screen` plus the whole history
  re-rendered from the transcript: a thousand-odd messages and seconds of work,
  to show the tab what it already had plus the few it missed. Now each runtime
  numbers what it broadcasts (`seq`, under a per-runtime `epoch`) and keeps
  the recent part: up to 4 MB, or 20,000 messages. It keeps them even with no
  tab attached, since a tab whose socket has dropped is exactly who needs
  them. `attached` tells a tab where in the stream it joins, the tab tracks
  every numbered message it shows, and a reconnect to the same `rid` sends
  `?resume=<epoch>.<seq>`. If `replay_since` can still cover it,
  `_resume_ws` sends fresh snapshots and then only the missed messages: no
  clear, no history. Otherwise it is the full attach as before: a first visit,
  a hub restart (a new epoch), a position the stream never had, or a gap that
  was trimmed.

The details that make the resume exact:

- **Snapshots and bells are not numbered** (`NOT_REPLAYED`). A resumed tab gets
  a fresh snapshot of each, and an old bell would ring late.
- **The tab that sent a prompt is skipped by its echo's broadcast** (`exclude`),
  so it is sent a bare `{type: "seq"}` instead. Otherwise its position would lag
  one message, and a resume would hand it its own prompt again.
- **`_resume_ws` is synchronous** from the first enqueue to adding the socket to
  `rt.clients`, so no broadcast can fall between the replay and the live stream.
- **A resumed `attached` does not move the tab's position.** The replay after it
  does, message by message, so a socket that drops again mid-replay asks again
  for what it has not yet shown. `attached`'s `seq` is also never read as a
  message the tab has shown; a test caught exactly that bug.

**One socket per tab.** Reported 2026-10-02: a session *"is showing a lot of
things twice"*. Every prompt, tool call, thinking block and "Turn completed"
line was drawn twice, and streamed text was written twice into one paragraph.
The hub's log showed the tab resuming twice, a second apart, and from then on
its sockets always closing in pairs. The page held two live sockets on one
session, and the hub sent everything to both.

The second socket came from waking. When Chrome wakes a tab it froze, the
page's socket can already read as not open (`readyState` past OPEN) while its
close *event* is still queued. `_onVisibilityChange` saw a socket that was not
open and reconnected at once, as designed. Then the queued close arrived. Its
handler assumed every close was the current socket's, and scheduled a second
reconnect a second later. Every wake after that did the same, so the doubling
never cleared. The log shows the pattern for two tabs that afternoon: a close,
an unlogged resume within 110 ms (no `why`, because the page had not yet heard
the close), and a second resume about a second after.

- **A replaced socket has no say.** `_connect` wraps each handler in `own()`,
  which acts only while that socket is still `ws`. A replaced socket's late
  close is not news, so it neither reconnects nor shows "disconnected". What
  it still delivers is ignored, because it is older than the new socket's
  fresh snapshots and its messages come again in the resume. Its `error` is
  not logged either.
- **The replacement ends the old socket's prompt watch.** A `prompt_ack` goes
  only to the socket that sent the prompt, so it can never come on the new
  one. The old socket's close used to clear the watchdog. Now that close is
  ignored, so `_connect` clears it instead. Otherwise the watchdog would close
  the new, healthy socket for want of an ack.
- **A numbered message is drawn at most once.** `_dispatch` drops any message
  whose `seq` is at or before the tab's position. The hub numbers each
  broadcast once, so a number seen twice is one message delivered twice. This
  turns any future double delivery into nothing, not a duplicate. `attached`
  is exempt, as before, and a new stream (another session, or a restarted hub)
  resets the position, so its lower numbers are news.

A page loaded before this fix keeps its doubled sockets until it is reloaded.
Static files are served `no-store`, so F5 is enough. Tests: 12 under "one
socket per tab" in `reconnect_on_show.test.js`. The fake socket's
`dropUnheard()`/`hearClose()` model Chrome's ordering. Mutation target:
`onesocket-app` (7, all caught).

**A resumed backlog is drawn in one go.** Reported 2026-10-10: *"sometimes
clicking on a tab again that's working still replays the recent history fairly
slowly, usaully it's instant ... i think it was a bit scrolled up when i
clicked on it"*. That tab had been hidden for 25 minutes, and frozen by
Chrome, while its session worked. The resume sent it 1,294 messages, each its
own WebSocket message. The page drew them one per task, and the browser may
paint between tasks. Each also forced a layout or more: `_collapseActivity`
measured the list for every run of activity a message ended, and
`_addThinking` measured one-line summaries. Replayed in headless Chrome, a
backlog that size took about 1 s with tool runs collapsed, and 10 to 16 s
without, where the page is bigger and every paint costs more. "Usually
instant" is the size of the backlog: most hidden tabs are woken and resumed
about once a minute (known-issues.md, *Hidden tabs reconnect once a minute*),
so they catch up a little at a time, and that tab had stayed frozen
throughout.

- **The backlog is held, then drawn at once.** A resumed `attached` carries
  the hub's position, so `app.js` knows which message ends the backlog. It
  calls `Chat.beginCatchUp()`, and `Chat.endCatchUp()` once that message is
  in. In between, `chat.js` holds what arrives, as it already did behind a
  history replay or "loading session…". A catch-up also ends when its socket
  closes or is replaced, since the resume position has already moved past what
  that socket delivered, and after `CATCH_UP_MAX_MS` (5 s) if its end never
  comes. A resume with nothing missed holds nothing. Status snapshots are not
  chat messages, so they show at once. Drawn together, each held message
  still fails alone (`_flushPending`), as it did in a task of its own, so one
  that throws does not lose the rest.
- **Drawn in bulk, nothing is measured per message.** `endCatchUp` draws with
  `_drawingInBulk` set. `_collapseActivity` then skips its collapse gap, which
  exists for a reader watching at the bottom and was the only reason for its
  layout reads. One-line thinking summaries get their size hint and are fitted
  together afterwards (`_fitThinking`): a couple of layouts in all, not one
  each. A history replay fits its summaries the same way. A summary inside a
  collapsed group cannot be measured, so it keeps its hint until the group is
  opened at its header (`fitThinking`). Then the view follows to the bottom at once, not on
  the next frame, so a scroll check due before that frame cannot find it out
  of place.
- **A burst is not the user scrolling away.** "A bit scrolled up" was the
  effect, not the cause. The scroll check, 60 ms after a scroll, set
  `_autoScroll = atBottom`. A burst adds content below between a scroll and
  that check, so a view exactly where following had left it read as one the
  user had left. In eight replays, following stopped within the first
  two-fifths of the backlog. Now the check stops following only when the
  view has moved *up* from where following last put it (`_followedTop`,
  recorded by `_followToBottom`, and after a trim, which lowers `scrollTop`
  by what it removes). Wheel, touch, keys and the scrollbar still stop
  following at once; anything else that moves the view up, such as find in
  page or a link, stops it through the check.

The same backlog now draws in 0.15 to 0.3 s, over three to five frames, and
ends at the bottom; a reader scrolled up stays where they were. Tests: 15 in
`history_backfill.test.js` under "following through a burst", and 10 in
`reconnect_on_show.test.js` under "a resumed tab's backlog is drawn in one
go". Mutation targets: `catchup-chat` (22) and `catchup-app` (7), all caught.

**Why it dropped, from now on.** A reconnecting tab adds the close code, how
long it had been hidden, whether the page was frozen (the `freeze` event), or
that the browser discarded and reloaded it (`document.wasDiscarded`). The hub
logs this as "tab for sN reconnecting: socket closed with 1006 after 312s
hidden; page frozen meanwhile: yes". The next occurrence will say which of
Chrome's mechanisms did it.

**Not covered: a discarded tab.** Chrome's Memory Saver throws away a
background tab's page entirely and reloads it on click. Nothing of the page
survives to resume from, so it gets the full history; only its title is
restored at once. Chrome's Settings → Performance → "Always keep these sites
active" exempts the hub's address.

Tests: `tests/test_resume_stream.py` (the stream, `_resume_ws`, and the real
`websocket_endpoint` choosing resume or full history), and 15 tests in
`reconnect_on_show.test.js` (the position and resume in the reconnect URL, the
close report, and the name kept through a drop and a reload). Mutation
targets: `resume-runtime`, `resume-server`, `resume-app`, `resume-status`.

### A tool's output is read when its block is opened

Three tabs on one session ran out of memory on 2026-12-16 (resolved-issues.md,
"Tabs on one session ran out of memory"). The hub had sent each finished
background agent's whole transcript, and the page kept every result and
output it was sent, whole, in its collapsed block, opened or not. `28cc4d1`
bounded what a finished task sends; this makes the page hold of a tool's
output only what is open, from a hub of any age.

**What a tab is sent.** A tool's result goes with its line in the chat only
when it is short: `tool_manager.RESULT_SENT_CHARS`, 1,000 characters. Of
87,522 results in 14 of this machine's largest transcripts (2026-12-17),
77% were that short, and they were 19% of all the results' text: three
blocks in four open with no request, for a fifth of what was sent before. A
longer one comes as `kept`, its length (`tool_manager.sent_result`), its
`size_hint` still the whole text's; `content` then holds `kept_note`, the
words a page from before this shows instead ("reload it to read them
here"), which a page that knows `kept` never draws. A finished background
task's `summary` and `output` go the same way, each on its own
(`task_end_texts`): kept under one key per ending (`key`, `bg-` and a random
id; `.summary`, `.output`), their lengths as `summary_kept` and
`output_kept`; and `headline`, the line's one-liner -- the summary's start,
else the output's, run together and cut at 120 characters -- so a page
draws the line without either text. An error's text is no exception: shown
in its block, as it always was, and opened at once when it is short, which
most are. Not drawn open unasked: every failing `grep` would then put its
"exit code 1" in the reading flow.

**Where a kept one is.** A live result is put in the session's text store
as it comes (`text_store.put`, a *document*: a JSON line a page of it,
`PAGE_CHARS`, each with `rest`, how many characters follow). One sent with
the history is not copied anywhere: it is in the transcript already. The
history reader keeps each record's byte offset (`session._tail_read_jsonl`,
`_records_from`), marks a long result `at` it, and `_send_session_history`
keeps that offset on the State (`State.history_results`, tool use id ->
(transcript, offset)) and sends the tab none of it. Opening the block reads
that one line back (`session.tool_result_text`), and takes it only if it is
a record holding that tool use's result (a file rewritten since puts the
offset in some other line, or in the middle of one, whose rest is no
record) -- never a scan of the file, which can be 600 MB. The index is one
entry per long result in a history the tabs were sent, no more than the
records drawn; it keeps the transcript's path, so a result drawn before a
context trim, which starts a new transcript, still reads from the old one.
A result longer than a page is read again from its record for each page;
results that long are about one in 10,000 (none of the 87,522 measured
passed 70,075 characters: two pages), so it is not kept in the store
meanwhile. The store keeps of a State's documents the newest
`DOCUMENTS_KEPT_BYTES` (64 MB, oldest first out): some 18,000 results at
the measured mean of the long ones, 3,500 characters, many times what a
tab's 2,000 messages can still show; an older one says the hub keeps it no
longer, and one in a reloaded history is read from the transcript again. A
text with a lone surrogate -- half of a pair, from an output the CLI cut in
the middle of an emoji -- is kept and sent with U+FFFD in its place
(`text_store._well_formed`), as a browser shows one: as it was, it could be
neither written nor answered in UTF-8. The same holds for an agent's texts.

**Reading it.** `POST /api/text/page` with a document kind
(`server._DOCUMENTS`: `result`, keyed by the tool use; `output`, by the
key its ending was sent) and `after`, the number of the last page the tab
has (none: the first), answers that page, `rest` and `more`, and a `cursor`
to start the next read from. A result is read from the store first, else
from the transcript (`text_store.read`, whose *elsewhere* is that read; all
of it on the store's one thread, off the event loop), else is "not kept".
`/api/text/whole` refuses a document: whole, one could be as long as
anything. The page's side is `Util.TextReader` (`static/util.js`): it asks
for the next page, keeps none of the text itself, and says when there is
more, how much, or that the hub keeps it no longer. `chat.js` gives a kept
text a section of its block (`_keptSection`: its label, a note such as the
output's "the first N bytes are not shown", a `<pre>`, and a line under it),
drawn with the rest of the block's detail when it opens (next section).
Opening the block (`_setOpen` -> `_build` -> `_readKept`) reads its first
page; "load more (N more characters)" reads the next, from where the last
stopped; a page that could not be had says so and can be asked for again;
one the hub no longer keeps (its runtime gone; a transcript rewritten) says
that. Closing the block lets go of what it read (`_empty`): an answer still
on its way reaches nobody. A block open when its result comes reads it at
once; a result that comes again takes the first one's place, read again.

**Edge cases.**

- *Reconnect and replay* carry the same small messages; a replayed `kept`
  draws the same section.
- *`/clear`* keeps the session's documents and the history index: the hub's
  `/clear` leaves the old conversation on screen in every tab, and those
  blocks still open. They go with the State (its runtime's teardown, a hub
  restart). The previous batch's advice was to drop the kind on `/clear`;
  that would have broken the blocks still shown.
- *Foreground agents* draw their steps as the session's own tool blocks,
  so their results are kept and read the same way; an agent's *verbatim
  report* (`agent_report`) is meant to be read at once and stays inline,
  bounded by the hub at 64 K characters.
- *Images* in a result (screenshots) are not in its text: `content_text`
  reads text blocks only, live and in history, and the size hint counts the
  text alone. They are fetched on their own when the block opens (below,
  "Images in a tool's result are shown when its block is opened").
- *Copying* copies what is loaded: all of almost every result, which fits
  in one page; past it, "load more" first. *Search*: the page has no search
  of its own, and the browser's Ctrl+F never found text in a closed block
  (`display: none`), loaded or not; an opened one is searchable as far as it
  has loaded.
- *A page and a hub of different ages.* A page that knows `kept` asks only
  when a message says so, and only a hub that keeps a text says it: no
  `HUB_HEARS` entry is needed. A page from before this, on a hub of this
  code, shows `kept_note` in the block, saying to reload. A page of this
  code on a hub from before it is sent every result whole, however long:
  it keeps the first `_SENT_WHOLE_MAX` (64 K) characters of one
  (`_sentWhole`, drawn by `_showSent`) and says how many more it let go, so
  a 60 MB output can no longer swell it either. What it keeps is a copy, not
  a slice: V8 keeps alive the whole of a string a slice of it was taken
  from. Measured (`--scenario results --hub old --count 40`, 860 M
  characters sent whole): kept as slices, the JS heap held 862 MB; as
  copies, 4.8 MB, the renderer staying at an empty tab's 46 MB.

Tests: `tests/test_kept_results.py` (what is sent and kept, the document
pages, the bridge, a foreground agent's, a task's ending, the history's
offsets, the route), `tests/kept_results.test.js` (the page, against a
fake hub), and the updated `test_bg_task_output.py` and
`test_history_read.py`. Mutation targets `lazyresults-tools`,
`lazyresults-bridge`, `lazyresults-store`, `lazyresults-history`,
`lazyresults-server`, `lazyresults-reader`, `lazyresults-chat`.

### A tool block's detail is drawn when it is opened

With the output kept on the hub, what was left of a session's tools in a
tab was their input, drawn whole into every block as it came, closed or
not: an Edit's side-by-side diff -- a row a line on each side, three
elements a row -- worked out by an LCS over its lines (O(m·n), as the
history was drawn), a Write's whole content, a long command, an agent's
prompt.

Measured 2026-12-17 (`tools/measure_tab_memory.py --scenario history`, the
history as a hub of each code sends it, `--dump`): a real session's (1,044
messages, 102 Edits, 22 Writes), and one of the 400 largest Edits in the
14 largest transcripts (5-31 K characters each, 2.9 M in all):

| | page before, hub before | this page, hub before | this page, this hub |
|---|---|---|---|
| real: elements / Blink nodes | 19,938 / 43,939 | 5,737 / 13,956 | 5,737 / 13,956 |
| real: renderer | 61.5 MB | 55.2 MB | 54.4 MB |
| real: text sent / held | 0.6 / 0.53 M | 0.6 / 0.52 M | 0.5 / 0.34 M |
| 400 Edits: elements / nodes | 377,992 / 657,656 | 3,760 / 9,257 | 3,760 / 9,257 |
| 400 Edits: renderer | 132.4 MB | 51.1 MB | 48.5 MB |
| 400 Edits: text sent / held | 3.3 / 3.22 M | 3.3 / 3.14 M | 0.4 / 0.17 M |
| 400 Edits: drawn in | 391 ms | 70 ms | 93 ms |

from an empty tab's 46-49 MB; the JS heap stayed under 6 MB. With the
newest 20 blocks opened, the 400 Edits' tab was at 168 MB before, and
89-96 MB now: it draws what is open, and a diff of 30 K characters is
large. (Run at idle priority beside other work, the times are rough.)

**The page.** A tool block keeps what it was sent and draws its detail
only when it is opened (`_expandable`'s *build*: `_setOpen` -> `_build`),
and empties it when it is closed (`_empty`): `el._tool` -- the tool's
name, its input as sent, which fields the hub keeps (`input_kept`), and
the result once it comes, its text as much as the tab keeps of it
(`_sentWhole`). A background task's started and finished rows are built
the same way (`el._task`), so every section a kept text is read into lives
in a drawn detail and goes with it. The detail is two parts, the input
(`.tool-input`) and the result (`.tool-result`): a result that comes while
the block is open is drawn into its part at once (`_redrawResult`),
in place of one that came before. A question (AskUserQuestion) is drawn
open at once, as before, but is not among the blocks the user opened
(`_opened`), which the budget closes oldest first; its "answer in the
message box" line is drawn from `el._tool.asking`. A closed block holds its
header and what it keeps, which counts toward the budget (`_keep`,
`el._keeps`), and a drawn detail counts while it is drawn (`_reweigh`, after
every change to it). A Write's lines are counted as the hub counts them
(`_lineCount`, Python's `splitlines`), in its header and in its detail
alike: the hub's `line_count` when the content is kept.

Of the blocks opened, the one *being read* -- which the budget neither
closes nor counts, nor trims past (next section) -- is the last opened that
reads from the hub as the user clicks: a kept text, a page at a time, or
images, a few at a time (`_reading`). One that holds only what it drew is
not: left open near the top, it would stop the trim there (review,
2026-12-17). The budget closes the others oldest first, but for the one
opened last. And a message trimmed away, or cleared, counts nothing more
(`_letGo`: `el._gone`, which `_hold` heeds): a page or an image still on its
way for it added back what the trim had taken off (review), and so did an
answer to a question it asked (review, 2026-12-17). Its images stop coming
besides (`_releaseImages`), as do those of a result drawn again over them,
and a page read whole for a block no longer in the list asks for no more
(`_onKeptPage`). A reply still streaming is never trimmed (next section).

**The hub.** An input's field longer than `tool_manager.INPUT_SENT_CHARS`
(1,000 characters: a string's own, else its JSON's -- a long list of todos)
is not sent: `sent_input` sends `kept_note` in its place and names it in
`input_kept`, with its length. Measured on the same 14 largest transcripts
as the results (2026-12-17): of 111,392 tool calls, 16% had a field that
long, holding 63% of all the input's characters, so 84% go whole and a tab
is sent 37% of what it was. The kept fields are one document, a JSON
object of them (`kept_input`), kind `input` keyed by the tool use: live,
`format_tool_use_msg` puts it in the session's text store; in the history,
`render_session_history` marks the call with `at`, its assistant record's
offset, and `_send_session_history` keeps it in `State.history_inputs` --
not `history_results`: the result is on another line -- for
`session.tool_input_text` to read back (`_block_at`, which
`tool_result_text` now shares), through `_DOCUMENTS["input"]`. A question's
input is never kept: it is drawn open at once, and read at once. The header
is drawn from the whole input on the hub, and says what the page cannot
see of a kept field: a command's size (`command_chars`, `command_lines`,
new), a Write's lines and a list's todos (`line_count`, `todo_count`). A
kept field the header shows itself (a Grep's pattern) reads "(N
characters)".

**Reading it.** The page reads the kept fields *whole*: `_keptSection`
with a *whole* callback asks for each page as soon as the one before it
comes, says "loading…" meanwhile, and on the last parses the JSON, lays it
over the input as sent and draws the detail as from a whole input: an
Edit's diff needs both its texts. A page that fails says so and resumes
from where it stopped. One the hub no longer keeps is drawn from what the
tab has, the kept fields reading "(N characters)", and says so under it.
Whole is
bounded: an input is what the model wrote in one reply. The longest field
in the 111,392 calls was a Write's content of 51,744 characters, one page.

**A page and a hub of different ages.** No `HUB_HEARS` entry: a page asks
only when a message names a field kept. A page from before this, on a hub
of this code, draws `kept_note` in place of the field, saying to reload. A
page of this code on a hub from before it is sent every input whole, keeps
it, and draws it when the block opens.

Tests: `tests/tool_detail.test.js` (the page: drawn on opening, let go of
on closing, the counts, a result while open, a question, a task's row, the
kept fields read page after page, failures, history, the budget),
`tests/test_kept_inputs.py` (what is sent and kept, the header, the bridge,
the history's offsets, the route), and the updated `kept_results.test.js`,
`bg_complete.test.js` and `activity_collapse.test.js`, whose blocks now
open before their detail is looked at. Mutation targets
`keptinputs-tools`, `keptinputs-history`, `keptinputs-server`,
`keptinputs-bridge`, `lazydetail-chat`; `lazyresults-chat`,
`scrollback-chat`, `bgchat`, `activity-collapse`, `lazyresults-history`
and `lazyresults-server` re-anchored.

### Images in a tool's result are shown when its block is opened

A tool's result can carry images beside its text: a browser's screenshot
(Playwright's `browser_take_screenshot`), a picture file read. They were
never shown: the hub read a result's text only. Of 2,041 such results in
the 14 largest transcripts (2026-12-17), each held one image: PNG or JPEG,
162 KB at the median, 512 KB at most, most often 1280x720 or 1920x1080.

**The hub** (`result_images.py`). A result's image blocks are its content's
`{"type": "image", "source": {"type": "base64", ...}}`, live (the SDK hands
the CLI's blocks on as dicts) and in a transcript alike (`sources`); an
image is asked for by its place among them, `n`. A `tool_result` says what
each is -- `images`: its `n`, `type`, `bytes`, `width` and `height` -- and
carries none of it. Each is described from the start of its base64 alone
(`describe_source`: its size from the base64's length, its kind and
dimensions from its first 4 K characters, or 256 K for a JPEG whose frame
comes after a camera's EXIF). A live one's bytes are kept in the session's
text store, a *blob* (kind `image`, key `<tool use>.<n>`, a `.bin` file),
decoded on the store's thread, off the event loop; blobs are counted apart
from the texts, the newest 128 MB kept (`BLOBS_KEPT_BYTES`), so that a
session of screenshots never pushes a kept text out (review: counted
together, 340 screenshots took all 64 MB). One in the history stays in
its transcript: the result is sent with `at` as a kept one is, so the hub
keeps where its record is (`State.history_results`). Only a PNG, JPEG, GIF or WebP is
described or given, each known by how its bytes begin, whatever its block
calls it (`image_type`): served from the hub's own address, anything else
-- an SVG can carry script -- would be a page the hub vouches for.

**The route.** `GET /api/image?rid=&key=&n=` answers the image as its own
bytes, its media type the one its bytes say -- not base64 in JSON, a third
larger and parsed twice -- from the store, else from its transcript record
(`session.tool_result_image`), else 404. With `Cache-Control: no-store`
(the browser keeps no copy of a screenshot once its block lets go of it, on
disk or off), `nosniff`, and `Content-Security-Policy: default-src 'none';
sandbox` (opened on its own, it runs nothing). A GET, so the page's `fetch`,
a link opening it in a tab and a download all send the page's own sign-in
cookie, as any request.

**The page.** The result's images are kept with it (`el._tool.result.images`)
and drawn into its part of the detail when the block opens (`_drawImages`):
the first four, and "show N more images" for each next four
(`_IMAGES_AT_ONCE`), as a long text grows a page a click. The header's size
hint says how many images the result holds ("1 line · 1 image"). Each image
is a `<canvas>` (`_image`, `_showImage`):

- *Sized as it is shown* (`_drawnSize`): as wide as its own width, or the
  list's if that is less -- as an `<img>` with `max-width: 100%` is shown --
  in the screen's pixels (`devicePixelRatio`), never more than its own. The
  canvas is given that size and CSS width before the image comes, so it
  takes its place (`max-width: 100%; height: auto` keep it in a narrower
  column later); one whose size the hub did not say takes none until then.
- *Fetched, decoded at that width, and handed over.* `fetch` reads the bytes
  (`GET /api/image`, with an `AbortController`), `createImageBitmap` decodes
  them at the drawn width (`resizeWidth` alone, quality `high`), and the
  bitmap goes to the canvas's `bitmaprenderer` context
  (`transferFromImageBitmap`): the canvas shows the bitmap itself and keeps
  no copy to draw it into, as a 2D context would. Its height is the
  image's to say: the hub reads a JPEG's size from its frame, before the
  EXIF turn decoding applies, and a phone's portrait photo decoded to the
  hub's width *and* height came out squashed into a landscape (review;
  checked in Chromium: a 400x300 JPEG of orientation 6 decodes 300x400,
  and to width 200 alone 200x267). One that comes out the other way round
  (`_turned`) has its own size turned (`canvas._natural`), and one decoded
  whole (its size not said) or at a width that is not the one wanted for
  its shape is decoded again from its bytes at that width, the first
  closed; the canvas takes the size decoded (a browser that decodes whole
  regardless has it scaled). Whether the block was closed meanwhile is
  looked at after each step.
- *Drawn again when its list's width changes* (`_refit`): a
  `ResizeObserver` on the list, once the width has held still
  `_REFIT_WAIT_MS` (250 ms), draws again each image the width it was drawn
  for (`canvas._drawnFor`) is more than `_REFIT_CHANGE` (a tenth) off --
  the window resized, a side panel opened or closed, or a list not laid
  out when it was drawn (drawn then at its own size). By the width drawn
  for, not the canvas's: a browser that decodes whole regardless has every
  canvas wider than that, and would draw again at every change. The size
  decoding found (`canvas._natural`: turned, or not said by the hub) goes
  with it. One still on its way is started again at once; one shown stays
  until the new one, drawn out of the list, is shown in its place (its
  `_next`), and stays if that cannot be -- the hub may keep it no longer --
  rather than turning into an error line. A second change lets go of a
  redraw still on its way, as closing the block does. Its watch goes with
  its images.
- *Let go of entirely on closing* (`_releaseImages`, from `_empty`, from
  `_letGo` for one trimmed away or cleared, and from `_drawResult` for a
  result drawn again over it): its `_release` aborts a fetch on its way,
  takes the bitmap back (`transferFromImageBitmap(null)`), and zeroes the
  canvas; a bitmap decoded after that is closed, not shown.
- *What it is, and the image itself.* Under each, its size, type and bytes
  and a **save** link (`download`, named `<tool use>-<n>.<ext>`, the hub's
  bytes); the canvas sits in a link to the image (`target="_blank"`), so a
  click opens it at its own size in a tab of its own -- where the browser's
  own handling of an image (zoom, copy, save) has it, and closing that tab
  lets go of it. The route's `Content-Security-Policy: default-src 'none';
  sandbox` still shows it there (checked in Chromium: 1920x1080, whole).
  Chromium's own context menu on a canvas offers "Save image as" and "Copy
  image" too, of what is drawn (not checked here: headless, no context menu
  opens).
- *What it is.* The line under it says its size -- the one decoding found,
  once it has (a photo its EXIF turns is shown, and said, the right way
  round) -- type and bytes (`_aboutText`).
- *One that moves* -- which the hub says (`result_images.animated`: a
  WebP's extended header's animation flag; a PNG's animation control chunk
  before its data, an APNG; a GIF of two frames or more, counted by walking
  its blocks, read further than other images' starts for that -- or, where
  what was read ends first, a looping extension) -- is shown still, its
  first frame, as a bitmap is one, and its line says so and to open it to
  see it move.
- *One the hub no longer keeps* (404) says so in its place; any other
  failure says it could not be shown.

Not an `<img>`: Chromium keeps an `<img>`'s decoded pixels in an image cache
of its own after the element is gone, out of the page's reach (measured
below: ~590 MB kept after 100 screenshots were opened and closed, through a
critical memory-pressure signal). A canvas's pixels are the page's.

**Counted against the budget** as what showing it costs (`_imageWeight`):
the canvas's pixels, four bytes each, three times over (`_CANVAS_COPIES`:
measured, the bitmap in the renderer, and the compositor's shared copy,
mapped by the renderer and the GPU process both), at the 34 bytes a
character costs the renderer at worst. A 1920x1080 screenshot shown 1020
pixels wide counts some 207,000 characters, so the budget's 8 M hold some 38
open, the 270 MB it was worked out for. Weighed from the size it will be
drawn at when it is made, and again once it is drawn.

Measured 2026-12-17 (`tools/measure_tab_memory.py --scenario screenshots
--count 100 --over-http --by-process`: 1920x1080 PNGs fetched from a local
server as from a hub, shown 1020x574, headless Chromium with software
rendering; working set summed over the browser's processes, after a
garbage collection; `<img>` is this page at `2368a38`):

| | `<img>` | canvas |
|---|---|---|
| each shown, the first 10 | 11.2 MB | 10.1 MB |
| each shown, from 10 to 30 | 9.0 MB | 7.3 MB |
| 100 opened (the budget's ~33/38 open) | 1,083 MB | 813 MB |
| all closed, 2 s on | 1,085 MB | 626 MB |
| then a critical memory-pressure signal | 1,085 MB | 535 MB |
| the closed blocks alone (no image) | 493 MB | 491 MB |

- *Shown*, a canvas costs less than an `<img>` did: it is decoded at the size
  shown (1020x574, 2.3 MB of pixels), not its own (1920x1080, 8.3 MB). A 2D
  canvas drawn at the same size cost 13.6 MB each (its own surface, and two
  shared copies); one drawn at the image's own size, ~34 MB.
- *Closed*, the renderer lets go of the canvases' pixels at the next
  garbage collection (forced here; unforced, V8's own came within 30 s of
  idle). The GPU process kept the shared copies of the last ~38 shown
  (~90 MB) for 10 s and more after they closed, garbage collected or not;
  they were gone 30 s on, and at once under a memory-pressure signal. An
  `<img>`'s decoded copies stayed through all of it.
- *Legibility*: a screenshot of 13 px text decoded at 1020 pixels wide reads
  as Chromium's own `<img>` scaling of it does (mean difference 3.1 of 255).

**A page and a hub of different ages.** No `HUB_HEARS` entry: a page fetches
an image only when a result says it has one, which only a hub of this code
says. A page from before this ignores `images`. A page of this code on a hub
from before it is told of none, as before.

Tests: `tests/test_result_images.py` (what an image is, the formats, one
that moves, a
result's live images kept and described, the bridge both ways, the store's
blobs, the history's, the route and its headers, an SVG refused),
`tests/result_images.test.js` (the page: fetched only when opened, decoded
at the size shown and in the screen's pixels, handed to a bitmap renderer
and never copied, a photo its EXIF turns, drawn again at a new width,
counted, let go of -- on its way, decoded or shown --,
a few at a time, failures, the links, history, the budget).
Mutation targets `images-module`, `images-tools`, `images-bridge`,
`images-store`, `images-history`, `images-server`, `images-chat`.
`tools/measure_tab_memory.py --scenario screenshots` drives either page:
it waits for an `<img>` to decode, or a canvas's box to stop loading.

### A tool's row in the side panel is its summary line

The panels go to every tab in every status update (`state_to_panels_dict`,
sent by `server._tick_runtime` whenever the snapshot changes -- every two
seconds while anything runs, as a running session's clock changes it). A
running or just-finished tool's row carried the call's whole input, so a
long Write's content or an agent's prompt went to every tab again on every
tick for as long as it ran: with six calls of 1 M characters running, each
update was 9.5 M characters.

**The hub** sends a row what it draws and no more: its `tool_use_id`, `seq`,
`name`, times, and `header` -- the header its block in the chat shows
(`format_tool_header`), each text in it cut to `ROW_TEXT_CHARS` (200) with an
ellipsis, and any value that is not a plain number written as text and cut
the same (`tool_manager.row_header`). It is made once, when the call is
registered (`register_tool_use`), and kept on its record; a record with none
is sent `{"name": ...}`. The update a tab is sent is then the same length
for an input of 10 K characters as of 1 M (pinned by
`tests/test_panel_rows.py`, through `_tick_runtime`). Every sender of the
panels gets the header now: `server._enrich_panels`, which made it from the
input for some of them, is gone.

**The page** (`panels.js` `_renderTools`) draws the row from its header --
its title the same line, no longer the input's JSON. Opening a row reads its
detail from the hub (`_readToolDetail`): `POST /api/text/page`, kind
`tool-input` (`server.PANEL_TOOL_INPUT`), keyed by its tool use, read whole
(`Util.readWhole`). The hub makes it from its own state when asked
(`_panel_tool_input`: the input in `active_tools`, or in
`completed_panel_tools` while the finished row is shown), as JSON made
once, on the first page asked for, and kept with the call's record
(`input_json`) -- made again for each 64 K page, a long input would cost
as its size squared (review). The route pages these kinds itself, off the
event loop (`_PANEL_KINDS`), not through the store, which never holds
them. It
holds the input whole for as long as the panel shows the call, so the
detail never depends on the chat: an earlier version read it from the
chat's block of the call, which a trim may have taken while the call still
ran, or a catch-up not drawn yet (review, 2026-12-17). "loading…" stands in
its place meanwhile, through a rebuild of the panel too; closing the row
lets go of it, and a read that comes after it closed is drawn nowhere. The
detail is the command for Bash, else the input's JSON; failing that (a call
the panel shows no longer), the row's own line, and a read that failed says
so. `Panels.held()` says how many details (and whole background commands,
below) the open rows hold: none for a closed row, which the tests check.
Both kinds of row read through one helper (`_readDetail`).

**A page and a hub of different ages.** A hub from before this sends each
row its `input` (and a `header` to some) and refuses the kind: this page
then draws the input the row came with. A page from before this on a hub of
this code draws the row's line, and as its detail the same line.

**A background task's row** carried its whole Bash command the same way,
for as long as the task ran -- minutes, hours -- and in a finished agent's
row while it is kept. Now a command goes with its row whole up to
`ROW_COMMAND_CHARS` (1,000); a longer one goes cut, with `command_more`,
how many characters are left out (`state._row_command`) -- counted by the
hub, in its strings' units, not by the page in UTF-16's (review). Opening
the row reads the whole (`_readBgCommand`: kind `task-command`,
`server.PANEL_TASK_COMMAND`, keyed by the task), which the hub gives from
the task's entry, running or finished (`_panel_task_command`) -- whoever
started it: a background agent's own job is in no input the hub kept of a
call it broadcast (review). Until then, and closed again, the detail shows
the start and "… (N more characters)", with why where it could not be had.
The `bg_started`/`bg_complete` messages, sent once each, still carry it
whole. A hub from before this sends it whole, which this page shows as it
is.

Tests: `tests/test_panel_rows.py` (the update's size for a tool's input and
for a task's command, running and finished, the row's line, the cut, a
record without a header, and the two reads from the hub, running, finished
and gone), `tests/tool_panel.test.js` (the tool row, its detail read on
opening, through a rebuild, let go of, a read too late, gone, a failure, an
older hub; a task's command cut, read whole on opening, through a rebuild,
let go of, too late, not kept, not sent cut), `tests/tool_detail.test.js`
(`Util.readWhole`). Mutation targets `panelrows-tools`, `panelrows-state`,
`panelrows-panels`, `panelreads-server`, `readwhole-util`, `bgrows-state`,
`bgrows-panel`.

### The list is bounded by its text, not only by its count

The chat's list (`#messages`) is trimmed from its oldest end by two rules,
for two costs (`chat.js` `_trimNow`):

- **How many** (`--max-dom-messages`, default 2,000; 0 turns it off): a
  forced layout is O(elements), some dozens a message; at 2,000 a layout
  measured 12 ms. It removes a batch of 400 past the cap.
- Neither takes a reply still streaming (`_streamingEl`), nor what came
  after it: a system message does not end the stream, and what streams on
  into a reply taken away would be drawn into an element nobody sees
  (review, 2026-12-17).
- **How much text** (`SCROLLBACK_CHARS`, 8,000,000 characters; always on).
  The page counts what each message drew (`_weigh`: its `textContent`'s
  length, once drawn; a streamed reply when it ends; a `/btw` answer as it
  comes), what a block keeps, not drawn, to draw its detail from when it
  opens (`_keep`, also kept as `el._keeps`), and an opened block's detail
  as drawn -- what it read with it -- recounted whenever it changes
  (`_reweigh`), on the message's own element (`el._held`), less what it let
  go. So a trim takes off
  exactly what it removed (`_heldIn`: the element's and those of the
  messages inside it, a group's). Past the budget, the blocks opened longest
  ago close first (`_opened`, in the order they were opened; a block
  closed leaves it; never the one opened last), then the oldest messages
  go, down to a fifth under the budget. The block opened last of those that
  read from the hub (`_reading`: a kept text, or images) is the one being
  read: the budget neither closes it nor takes it, nor anything after it,
  and does not count what it holds (`_counted`) -- that grows only by a page
  a click, and one huge block at the bottom would otherwise take the whole
  list with it. The count still takes it, like any message, when it is
  among the oldest. (Review, 2026-12-17: first written, the message trim
  could take the block being read, and an open block whose result came
  twice was in the order twice, so the trim closed it as "opened longest
  ago". Then, once every tool block was drawn on opening, any block opened
  last was taken for the one being read, and a small one near the top
  stopped the trim.)

One rule cannot do both: 2,000 messages of a few hundred characters hold
little and still cost the layout; one message of 60 MB costs memory, not
layout.

**The number.** Measured 2026-12-17 in headless Chromium against a scripted
socket (`tools/measure_tab_memory.py`): a character of text drawn as a reply
(markdown, a line break every 80 characters, on screen) costs the renderer
about 34 bytes; one in an opened result's `<pre>`, about 25; one in a closed
block (`display: none`), about 1. The costliest form sets the bound: 8 M
characters is about 270 MB above an empty tab's 45 MB, at worst. What a
session's real history holds is far below it: drawn from 10 of this
machine's largest transcripts, 500-900 messages held 0.2-0.47 M characters,
so a full 2,000 is about 1 M -- the budget binds only on what no ordinary
session draws, and the count stays the rule that trims day to day.

**What the user sees.** The first trim puts a line at the top of the list
(`_noteTrimmed`, `.msg-trimmed`, a boundary no group takes): "N earlier
messages are no longer shown, to keep this tab's memory bounded. /export
saves the whole conversation as markdown." It stays first, and counts on.
There is no "load earlier": the history the hub sends is the transcript's
last records, read whole at attach; paging back through it while the bottom
stays live would need the list to drop its newest end, which is not this
list's shape. A history backfill (`history_prepend`) that comes after the
list has let messages go is older still: counted, not drawn.

**History** is drawn through the same builders, so the same counting and
trims apply as it is drawn.

Measured before and after, the session that crashed (107 finished tasks,
1.18 GB of output, the largest 60 MB), and 40 results of 1-60 MB:

| | page before | this page, old hub | this page, this hub |
|---|---|---|---|
| the 107 tasks | 1,264 MB | 69 MB | 46 MB |
| 40 results | 903 MB | 46 MB | 49 MB |

renderer private memory after the last message, from an empty tab's
45-50 MB (measured again on the code as committed, after the review); the
JS heap stayed under 30 MB throughout. Every one of 160 results of 1-60 MB
opened and "load more" clicked 30 times on each (2 M characters read into
each, 320 M in all) held 9.1 M characters from the 32nd on -- 7.1 M
counted, and the 2 M of the block being read -- and the renderer was at
275 MB then and 346 MB at the 160th, with the JS heap at 2.4 MB and Blink's
nodes only those of the messages still listed. What it gained meanwhile,
under 1 MB a result, is not text or nodes the page holds; Chromium's own
caches are the likely holder. (Measured first with `/api/text/page` answered over
the DevTools protocol, the renderer kept every response body it saw and
read 610 MB; the probe now answers it in the page.)

Tests: `tests/kept_results.test.js` (the count kept exact, through groups,
streamed replies and the opened blocks; the order of what goes; the line;
the backfill; clearing) and `tests/hidden_window.test.js` (the count trim,
now past the line). Mutation target `scrollback-chat`.

### A run of activity collapses, but not what you are reading

Tools, thinking blocks and notices are drawn one by one as they stream in.
When the next **boundary** arrives (Claude's text, a user or peer message, an
injected prompt, the turn's end), `_collapseActivity` wraps everything since
the previous boundary into one group, collapsed to a summary line ("3 tools,
1 thinking"). A group is itself a boundary, so no collapse reaches back into
an older one.

- **A run holding a block the user has open is grouped open.** Every block
  that opens at a click on its header (a tool's detail, a thinking block, a
  background task's output, an injected prompt) is built by `_expandable`, and
  `_setOpen` marks one the user has open with `data-user-open`. A run holding
  such a block becomes a group with its header showing ▼, so nothing being
  read folds away; the header still collapses it. Held open only for that
  (`data-held-open`), the group folds once nothing in it is open; folded or
  opened at its header, it stays as the user left it. A block *drawn* open
  (`--show-thinking`, a question) is not one the user opened, and does not
  count.
- **What the user asked for, or must answer, stands apart** (`_standApart`):
  a question, a `/btw` exchange, a command's output, the warning that Claude
  wrote a tool call as text. Each is marked `activity-boundary`, so no group
  takes it, and the activity before it collapses as it is drawn, since no
  later collapse reaches back past a boundary.
- **A question is shown once, and reads as waiting for its reply.** The hub
  cannot run AskUserQuestion, so `_handle_tool_permission` denies it with
  `tool_manager.ASK_DENIAL` and Claude goes on in plain text. The questions are
  shown from the tool call itself, which `_addToolUse` draws open. They are
  shown only there: a copy as a notice would be ordinary activity, and fold
  away with the thinking after it. The denial's result carries
  `awaiting_reply` (`tool_manager.awaits_reply`, recognised by the denial's
  opening words, live in `format_tool_result_msg` and from history in
  `session.render_session_history`), and a question's block draws it as
  waiting: a **?**, and where to answer, in place of a red failure and the
  text meant for Claude. The next prompt the user sends is the reply, and
  marks every question waiting answered (`_answerAsks`), in history too; a
  backfill of older history counts one at its end answered when a prompt is
  shown below it.

Pinned by `tests/activity_collapse.test.js` and
`tests/test_ask_user_question.py`; mutation targets `activity-collapse`,
`ask-bridge`, `ask-tools`, `ask-history`.

### Display options are backend state, not frontend state

Anything that changes how the stream *looks* (`collapse_tools`,
`show_thinking`, `collapse_threshold`, `max_dom_messages`) lives in `State`,
ships inside `state_to_status_dict()`, and is applied by `status.js` calling a
setter on the owning module. That gives one source of truth for every tab and
makes each option settable three ways — CLI flag, slash command, and (where
one exists) a UI control — without any of them drifting apart. An immediate
command returning `state_updates` triggers a full `status_update` broadcast, so
a change made in one tab lands in all of them.

`collapse_tools` additionally lets `localStorage` win over the backend, because
it has a checkbox and a per-browser preference should stick. `show_thinking`
has no checkbox, so the backend is authoritative and there's no override.

**Ordering constraint:** `_send_initial_state()` must send `status_update`
*before* `history`. Replayed thinking blocks are rendered by the same
`_addThinking()` as live ones, so if history arrived first it would render
against a stale default and `--show-thinking` would appear not to work on
resume.

> `--show-thinking` spent a long time as dead config — parsed, stored on
> `State`, read by nothing — precisely because the `State → status dict →
> `status.js` → `chat.js`` chain was never completed. `tests/test_show_thinking.py`
> asserts every hop, including grepping the frontend for the setter call.

---

## 8. The lobby

The `☰ Sessions` overlay browses every session on the hub: those running live
(cwd, viewer count, state dot) and recent on-disk ones, scanned across **all**
Claude accounts on the machine and tagged with their account so a session
started under a different `CLAUDE_CONFIG_DIR` still reopens correctly.

A running card's dot is the tab's icon's dot: the state its status bar shows,
in that state's colour (`Util.stateColourVar`, which `favicon.js` draws in
too), so a session in bg-wait is purple, not the grey of idle. The card
carries the status snapshot's own fields, under its own names
(`session_runtime.LIVE_STATE_KEYS`): the state, `busy_class` and `busy_label`
(from `state.busy_state`, the part of `state_to_status_dict` that chooses
them), and what the dot reads besides, `bg_count`, `wakeup_at` and
`limit_resume_at`. A session another hub runs carries the same keys as that
hub said them (`_foreign_running_entry`). A hub too old to say its state, or
one saying a state this page does not know (`Util.knowsState`, which ignores
names every object inherits), is told by `busy` alone: green or grey. The
same fields tell the close button's confirmation what closing cuts off: a
turn in flight (`busy`, so a compacting turn counts), background tasks, a
loop, a resume after a usage limit. Pinned by
`tests/lobby_running_card.test.js` and `tests/test_lobby_state.py`; mutation
targets `lobbydot`, `lobbydot-util`, `lobbydot-runtime` and `lobbydot-server`.

**Wire protocol** — client → server: `list`, `lobby_watch {on}`, `detach`,
`attach {rid}`, `open {session_id, cwd, account, link?, confirmed?}`,
`new {cwd, link?, confirmed?}`, `close {rid}`,
`move_list`, `move_do {config_dir, new_name, cwd, delete_original}`,
`lift_halt {id}` (§9a), `dismiss_restart_notice {id}` (§9, "A restart
never changes the port", *Every lobby is told*). An `open` or `new` with `link` is one the tab's
address asked for, done at once only with the hub's link token or once
`confirmed` (§9, "Nothing an address asks is done by a GET").
Server → client:
`session_list {running, restart, recent, recent_pending, stale, halts, link}`,
`attached {session}`,
`session_closed {rid, message}`, `lobby_notice {message}`,
`session_elsewhere {session_id, holder_pid, started, port, cwd, account}`,
`link_confirm {request, message}`, and to every tab, `restart_hint {hint}`,
what it says of the hub's last restart above its status bar (§9, "A restart
never changes the port", *And every session tab*).

The lobby's links that open or start a session carry the hub's link token
(`session_list`'s `link`; `lobby.js` `_withLink`), so the tab they open does
it without asking.

While the overlay is open the socket joins `_lobby_watchers` and gets live
`session_list` pushes.

**Opening a session already live in another hub.** A machine often runs several
hubs (one per `--cwd`). Before `open` forks a runtime to resume a session, it
asks `proc_guard.find_foreign_session_holder(sid)` whether another `claude` is
already resuming it. If so, resuming here would only hit `DuplicateSessionError`
and park unable to run (§ the connect-blocked path), so the server sends
`session_elsewhere` instead of creating the doomed runtime. When the holder's
parent is one of our servers, the payload carries that hub's listening `port`;
`lobby.js` offers to go there (a same-tab nav to `http://host:<port>/?open=<sid>`,
which attaches to that hub's existing runtime, without the question a link
not built by that hub's own page gets, as it only shows a running session).
When the holder isn't a
focusable hub (a `claude --resume` in a terminal, an orphan), `port` is `None`
and the UI explains rather than offering a dead link. `--allow-duplicate-session`
bypasses the check. A launch from a terminal (`POST /api/session/launch`) is
checked the same way (`_session_launch`, before its search for a runtime
here, as no await may come between that and the open), the process scan
paid only for a session this hub has not open or has parked
(`_parked_elsewhere`, which is no session to join): a session another
process holds answers `elsewhere` with the same payload rather than
opening a runtime to park. The launch (`LaunchElsewhere`, `_go_to_holder`)
joins the holder hub as it joins the hub on its port (`_join_hub`), so its
prompt, model and name reach the session there and the tab opens at that
hub's browser host; one it cannot join it names, with its `/?open=<sid>`.
Held by what is no hub: a launch that named the session says which process
and stops (exit 2); one that did not choose it -- the directory's most
recent -- gets a new session instead, the hub's answer noting why (`note`,
printed).

### `/move` — a session's destination is an account *and* a directory

The command began as `/move`: "copy this conversation into another Claude account and
carry on here". Copying it into another **project directory** is the same
operation along a second axis, so it is the same command: pick an account
(the current one included), then a directory (the current one included), then
a name. Leaving either alone gives you each single-axis move; changing both
does them together. `move.js` drives it, `server._do_move` performs it.

**It was called `/switch` until the directory axis existed**, because "switch"
named the account and nothing else — and for most commands the one-line entry
in `/help` is the only documentation anyone reads. The rename went all the way
through: the module (`Move`), its file, its CSS classes, the `move_*` wire
messages and the `movecopy`/`moveserver`/`moveui`/`movecmd` mutation targets.
No alias was kept.

That was a deliberate reversal. The first pass kept `/switch` working and left
the internals alone, on the grounds that renaming them would churn `server.py`,
`app.js`, the stylesheet, three test files and every mutation anchor for no
user-visible gain — and wrote *this paragraph* to explain the mismatch.
Needing a paragraph to explain why a name is wrong is the argument for fixing
the name: the explanation is a permanent tax on every future reader, while the
churn is paid once and is fully covered by the suite.

The directory half is the harder one, because a session's directory is not
merely where it runs — it is encoded in three places that have to agree:

1. **The project slug** the JSONL lives under, `<cfg>/projects/<slug>/`. The
   CLI derives it from its own cwd, so a copy filed under the *old* slug is
   invisible to `--resume` from the new directory. A move therefore files the
   copy under `_sanitize_cwd(dest_cwd)`. Staying put deliberately keeps
   `src_dir.name` instead: a session located by the cwd-sniffing fallback can
   live under a slug that no longer matches its cwd, and recomputing would
   relocate it as a side effect of an *account* switch nobody asked to be a
   move.
2. **The `cwd` field on every record.** `sniff_session_cwd` reads it to decide
   which directory a session belongs to, and the hub's "switch cwd to match the
   session's recorded cwd" step on resume would otherwise drag the session
   straight back where it came from.
3. **`gitBranch`**, which named a branch in a tree the copy has now left.
   Recomputed from the destination (`git_branch_for`), `""` when it isn't a
   repo — and `""` is a real answer, not "leave it alone".

So `copy_session_file` grew `new_cwd=` / `new_branch=`, and one rule that
matters more than any of them: **only the top-level fields are rewritten.**
Paths inside `message` and `toolUseResult` are a record of what happened — that
a Read really did read a file under the old path is a *fact*, and rewriting it
would falsify the transcript rather than relocate it. The rewrite also applies
to *every* record rather than only those matching the old value, because a
session that used `/cwd` mid-flight has records from two directories while the
copy lands in exactly one project dir; leaving the odd one out would make which
directory "wins" depend on record order, since `sniff_session_cwd` reads only
the first few.

Two smaller decisions, both load-bearing: a destination that does not exist is
**refused** rather than created (a typo and a genuinely new directory look
identical from here), and the directory field is free text with the directories
Claude already knows about offered as one-click fills — the suggestion list is
a convenience, not the set of legal destinations, since moving a session
somewhere Claude has never run is exactly the interesting case.

Pinned by `tests/test_move_directory.py` (35), `tests/move_overlay.test.js`
(19, jsdom) and four mutation targets: `movecopy` (`copy_session.py` × 8),
`moveserver` (`server.py` × 20), `moveui` (`static/move.js` × 13) and
`movecmd` (`static/commands.js` × 5, how the command name is matched).
`moveserver` (then `switchserver`) found three weak tests on its first run — a slug test whose
fixture made both implementations agree, a spelling test whose input
`Path.resolve()` had already canonicalised before the comparison it was meant
to exercise, and a dedupe test whose newest entry was also its last — all three
rewritten from the survivors. The browser half is worth testing separately
because a missing `cwd` field in `move_do` is, server-side, indistinguishable
from a deliberate "stay where you are".

#### A move stops the original

Until 2026-09-27 it did not. `_do_move` copied the transcript, started a runtime
on the copy and attached the tab to it — and never touched the original, leaving
it to the idle timer. That reaps an idle original with no viewers, but the idle
teardown rightly refuses a session that is *working* (busy, running background
tasks, holding a scheduled loop), so the sessions most worth moving were exactly
the ones never stopped. Reported: *"i did a /move to move a session to another
account, and it apparently never killed the old session. now both versions of
the session are running."* That is two agents on one conversation, both acting,
one of them in the account being moved away from. The copy's own note said as
much ("the original session is still there and may still be running"), which
documented the defect instead of fixing it.

The move now stops the original through the same forced close as the card's ×
(`_teardown_runtime(force=True)`, "Closing one session" below). Three things
about how it does so matter:

* **The original is stopped before the copy is taken**, so the copy starts from
  its final transcript, not a snapshot it then wrote past. A turn in flight is
  cut. The copy's CLI picks it back up (`CLAUDE_CODE_RESUME_INTERRUPTED_TURN`,
  which the move asks for: `_create_runtime(resume_interrupted_turn=True)`,
  since an ordinary open leaves a cut-off turn waiting -- §6e).
* **This tab is detached first** (`_detach_ws`), so the evacuation does not send
  it to the lobby along with the tabs left behind: it follows the conversation.
  Any other tab still on the original is evacuated with a message naming where
  the session went (`viewer_message=`), not the generic "closed".
  While detached it is attached to nothing, and an unattached socket that
  sends a prompt is attached to the *default* runtime and the prompt runs there
  (`_dispatch_ws_message`). That cannot happen here only because a socket's
  messages are handled one at a time. The receive loop awaits each dispatch, so
  anything this tab sends during the move is read after `_do_move` returns,
  once the tab is attached to the copy (or to the reopened original). **Making
  dispatch concurrent would break this.** If both the move and the reopen fail,
  the tab is sent to the lobby rather than left on a stopped session.
* **Whatever the stop would destroy is read first** (`_move_carry`) and handed
  to the copy:
  - *Queued prompts.* They are also taken *away* from the original. A closed
    session keeps its queue file on purpose, and reopening one restores that
    file and sends it, so opening the original from Recent would otherwise run
    those prompts a second time. The file is emptied only once the copy is
    running, since a failed move reopens the original from it.
  - *The loop's pending wakeup.* The stop erases its record, so
    `wakeup_store.load_wakeup` reads it beforehand, and `_rearm_carried_wakeup`
    re-arms it in the copy due when it was, rather than restarting the
    interval. It is never re-armed sooner than `WAKEUP_RESTORE_SETTLE_S`
    (20 s), the restart path's settle time, for the same reason: the copy's
    CLI has only just started. A wakeup that fires while it is still
    connecting finds it "not busy" and injects its prompt next to the
    interrupted turn the CLI is about to resume. The original would have
    deferred it behind that turn.
  - *The background-task record.* Those tasks were the original CLI's processes
    and cannot move. The record is filed under the copy's cwd and id, so the
    copy's connect reports which tasks died, the same notice a restart gives.
  - *Its explicit agent name and labels.* It is the same agent carrying on, and
    the original's registration left with it.
  - *Whether it resumes after a usage limit* (`--resume-after-limit`): the
    setting, not a schedule.
  - *What it runs on*: its model, effort, Claude Code binary, bell set and
    extended thinking, as `/model`, `/effort`, `/bell`, `/thinking` and its
    launch left them, not the hub's
    (`state.session_settings`; `auto` for no model or effort, `none` for no
    bell, which said keeps the copy off the hub's). Of the model, effort,
    thinking and bell set only what the session was given for itself, which
    the copy is given likewise and keeps under its own id when it gets one
    (§4): what the original took from the hub, the copy takes from the hub. Logged
    2026-12-16: a session switched with `/model` went on in its copy on the
    hub's `--model`. The binary goes with the model, a session's own binary
    being for a model the bundled one refuses. A model the copy's account
    cannot use is let go of on the first turn the API refuses (§6, "A model
    the account cannot use is let go of"), and that turn run again.
    The original reopened after a failed move gets the same.

* **The old account's usage limit stays behind.** Reported 2026-12-16: after
  moving a session stopped by its account's weekly limit into another account,
  the copy's status line still read "rate limited · resets Dec 20 5:00pm". Its
  transcript ends where the original's did, in the CLI's "You've hit your
  weekly limit" message, and the copy's open (§6h, *On open*) took it for its
  own: the State was rejected, with
  `--resume-after-limit` on a resume was armed for the old account's reset,
  and with it off the copy was told `/resume-after-limit on` would carry it
  on. The stale rejection also outranked "working" on the status bar while
  the user's next prompt ran, which the tab's watchdog took for a wedged
  worker (§7, "A sent prompt is tracked by id").

  So every copy records which accounts its transcript was written in
  (`session.note_copy`: the hub's `arrived` record of the copy's id, in its
  account, a list of `stints`, each an account and when the session left
  it). A copy into another account adds the account it left; a copy within
  one carries the source's record as it is, so a copy moved again to another
  directory before its first prompt still knows. Every open of a session
  sets aside a limit reported while it was in another account
  (`session.written_elsewhere`, handed to `limit_stop_in` as `elsewhere`
  from `SDKBridge._read_open_tail`, which logs it) -- every open, not only
  the first: a hub restarted before the copy's first turn reopens it from the
  same transcript. A report of no known time is set aside too. What was
  written in this account before a round trip (A → B → A) is this account's
  again, and a limit the copy itself runs into is its own, with its own hit
  time. The session picker's copy (`copy_session_tui.note_copy`) records
  the same.

  What the copy shows instead is what the hub knows of its own account.
  The hub keeps the usage limits it has seen its sessions stopped by, per
  account (`account.account_key`, worked out once per runtime) and window
  (`server._account_limits`): each session's own rejection, dated by the
  last time a session said it is stopped by it (`at`: its rejection's start
  or its CLI's later report, or when it was first seen if neither is known),
  the latest per window, its windows' use following that session. An entry
  outlives the session that reported it -- the idle teardown closes exactly
  such a session, one stopped by a limit with no tab -- and goes when its
  reset passes, when a session it would stop says later than `at` that it is
  not stopped (`rate_limit_seen_at`: its CLI's report, or its model
  answering), or when a `/login` puts another login in the config dir (after
  the siblings' resets, or a tick between them records the old login's limit
  again). An entry ended that way is remembered as over
  (`_account_limits_over`), so a holder whose older rejection nothing
  re-tests does not bring it back once the session that said so has closed.
  A weekly Opus or Sonnet limit stops only sessions on that model
  (`state.stops_model`): it is shown to a session whose model is not known
  (a copy on a hub run without `--model` may well be on Opus), but ended only
  by an answer from that model (`rate_limit_seen_model`; the CLI's word names
  none). Answers given on an API key say nothing of the plan, so a session
  coming off a key starts with no word. Each session gets the entry that
  would stop it, the one that holds longest, as `account_limit`: display
  only, separate from its own rate-limit fields, so nothing that acts on a
  limit (resumes, hints, the bell) ever reads it. The status bar shows it,
  with its windows' use, while the session's own word is older
  (`state.shown_account_limit`): its own rejection ranks above it, and
  anything its CLI or model said after `at` hides it -- the model answering
  sets the session's own status to "allowed", and refreshes the bar when
  that hides it. It ranks below everything the session itself is doing
  ("working", "connecting", an error of its own). `_refresh_account_limits`
  runs once per status tick, viewers or not, since the session list shows
  each session's state, and as a runtime is made (never the reason one does
  not open), so the first status a tab is sent has it. Not for or from a
  session billed to an API key, which no plan's limit stops. With nothing
  held for its account, the copy reads idle until its CLI says otherwise.

Stopping first has a cost: a failure *after* the stop (the copy cannot be
written, or its runtime will not start) would otherwise leave nothing running.
So `_move_failed` reopens the original — same id, account and name, loop
re-armed — and says so. The reopen restores the queue from its own file,
which the move clears only once the copy has the prompts. Should that restore
find nothing, the carried queue is put back by hand. It is never added on top
of a restored queue, which would run each prompt twice. If even the reopen fails, the user is told the
original was stopped and has to be opened from the list. Failures *before* the stop (no session, no
target, a bad directory, a missing source file) change nothing and just report.

The copy's note and the user's confirmation both say the original *was
stopped*, and the confirmation lists what came along.

Pinned by `tests/test_move_stops_original.py` (28). It drives the real
`_do_move` and `_teardown_runtime` against a runtime registered with the hub,
faking only the SDK side. Mutation targets: `movestop` (`server.py` × 19) and
`movestop-wakeup` (`wakeup_store.py` × 1). Stop-before-copy is an ordering, not
a line a string swap can move, so a test pins it rather than a mutant. The old
account's limit staying behind: `tests/test_move_account_limit.py` (51), and
`movelimit-module`, `-session`, `-bridge`, `-server`, `-state` and `-tui`
(56 mutants). Not mutated: the session picker's two calls of `note_copy`,
in flows no test drives; the record step's `is_rate_limited`, whose reset
check the entry's expiry repeats; and where a `/login` forgets the old
login's limits, an ordering a test pins (a tick during the siblings'
broadcasts).

#### The original afterwards: kept and marked, or deleted

Asked for 2026-10-23: the option to delete the old conversation after moving.
Built with it, because a kept original otherwise looks in the session list just
as it did before the move: a mark saying where the work went.

**The copy is the whole session** (`copy_session.copy_whole_session`), so that
it stands without the original. Beside the transcript the CLI keeps a folder of
the same name: `subagents/`, the transcripts of the agents it ran, which record
the session's id and cwd like the main one, and `tool-results/`, where output
too large to keep inline goes, *with the transcript saying where*. The account
also holds `file-history/<id>`, the backups `/rewind` restores from. All of it
is copied under the new id, the subagent transcripts rewritten as the main one
is, except the folder's `custom-title.json`: it holds the original's name,
which the CLI would stamp back on the copy. Only `subagents/` transcripts are
rewritten; a `.jsonl` a tool's output was saved as is copied byte for byte.
Rewritten files keep the CLI's LF line ends (`newline=""`). A copy that fails
partway removes what it wrote, and one whose session then fails to start is
removed too (`session.discard_session`), since nobody has seen it.

That needed one exception to "only the top-level fields are rewritten" (above).
The paths into the session's folder, and a compaction summary's pointer to the
transcript beside it, are the CLI's storage, not the user's files.
`copy_session_file(relocate=(old, new))` points them at the copy's, matched
with either separator and, on Windows, in any case (the CLI writes the path
from its config dir as it was given it). A replacement keeps the separators of
what it replaces, so a path inside JSON a tool printed stays escaped. Only a
line that names the folder (its id followed by a separator or `.jsonl`) is
walked, so the cost on a large transcript is a substring test per line.
Without this, deleting the original would leave the copy's model reading tool
output that is no longer there.

**The record.** A successful move saves `orchestrator2/moved/<id>.json` in the
original's account (`session.save_moved_record`). It holds the copy's id, name,
cwd and account, and, while a deletion is still to happen, `delete` and the
`deleter`: the hub process doing it (`_this_hub`: pid and start time).
`_recent_disk_sessions` lists the `moved/` folder once per account and attaches
`moved_to` to those entries (`_moved_to`). The mark is dropped if the copy is
gone: its id is not among those the scan just found, nor on disk in the account
the move put it in (`find_session_dir`, for an account the scan does not
cover). A turn of ours run in the original drops the record itself
(`SDKBridge._note_worked_in`, `session.forget_moved`, once per session id): an
original carried on in is a session of its own. Only a turn does, not the
transcript's mtime, which opening the session to look, or a backup tool, also
moves. The mark uses the copy's current title where it can see one. The lobby (`lobby.js`
`_recentItem`) dims such an item, says "moved → copy" (the account too, when
the copy is in another), and opens the copy. The original stays a smaller
"open the original" link away, which the copy's name gives way to on a narrow
card. The delegated click handler takes the nearest `[data-sid]`, so that link
wins over its item.

**The deletion** is `move_do`'s `delete_original`, which only a real `true`
turns on. The overlay's checkbox is remembered in `localStorage`, so the button
then reads "Copy, continue & delete the original", in red: a remembered
deletion is never a surprise at the moment of pressing. The deletion runs as a
task, `_trash_moved_original`, after the move has answered. `_wait_for_the_copy`
waits for the copy's CLI to have resumed the copy (`bridge.client` set and
`state.connecting` clear). That is the proof the copy is a session and not only
a file. It waits for up to `_MOVE_TRASH_WAIT_S` (15 min, since a large resume is
given minutes). Then `_delete_moved_original` keeps the original if:

- the copy was closed first, its connect gave up, or the wait ran out;
- the copy holds fewer records than the original (`count_records`);
- another process has it open (`proc_guard.find_foreign_claude_for_session(
  strict=True)`). A scan that cannot look (psutil missing, the walk failing)
  raises `ForeignScanFailed`, which keeps the original as well: "could not look"
  is not "nobody has it";
- it is running here again (`_live_runtime_for`). This is asked last, with no
  await between it and adding the id to `_trashing_sids`. That set makes
  `_create_runtime` refuse to open the session until the deletion is over, as
  named or as the most recent in its directory (`_refuse_if_trashing`).

Otherwise `session.trash_session` sends the transcript to the Recycle Bin
(`send2trash`) and, only if that worked, its folder, its `file-history` and
every hub record named for the id (`orchestrator2/*/*<id>*.json`: cost,
compaction, queue, background tasks, the moved record) -- gathered once the
files' lanes have made what was asked of them (`_session_files`,
`file_replace.drain`, five seconds at most, a wait not met said in the log;
off the event loop, which the wait would stall, and refused on it), as the
session's bridge, stopped on the loop, asked its last saves and did not wait:
gathered first, a save landing after was left behind, a record of a session
gone (Opus and Fable reviews of `e2e3bbc..5c68577`; `discard_session` the
same). Restoring the session
from the bin restores all of that. The moved record is first saved again
without `delete`, so that a session restored from the bin is not deleted again
at the next start. The CLI's `session-env/<id>`, of no use
without it, is deleted outright. A refused or failed deletion keeps the
original, marked, with `delete` cleared, and the copy's tabs are told why. A
successful one is told too, as a warning if files were left behind.

A deletion the hub's stop cut short is finished at the next start
(`_finish_interrupted_deletions`, from the moved records still marked
`delete`). Not one whose `deleter` is a hub still running
(`_another_hub_running`: that pid alive with that start time, or no way to
tell): a second hub started while the first waits for its copy leaves the
deletion to it. The copy may never have come up under the old hub, so its
complete transcript stands in for that proof; every other check is as before.

Pinned by `tests/test_move_delete_original.py`, `tests/lobby_moved.test.js`
and `tests/move_overlay.test.js`'s last four, with mutation targets
`movewhole-copy` (`copy_session.py`), `movewhole-trash` (`session.py`),
`movewhole-server` (`server.py`), `movewhole-bridge` (`sdk_bridge.py`),
`movewhole-lobby` (`static/lobby.js`) and `movewhole-ui` (`static/move.js`).

#### `copy_session.py` no longer imports `textual`

Its first section has been headed *"Discovery / parsing (no TUI dependency —
importable & testable on its own)"* for as long as it has existed, and a
module-scope `from textual import work` further down made that false. The cost
was invisible until the hub moved to an interpreter without `textual`
installed: `_recent_disk_sessions` imports `discover_claude_dirs` inside a
broad `except Exception`, so the **lobby silently narrowed to a single
account**, and `/move` — which has no such guard — failed outright.

The TUI now lives in `copy_session_tui.py`; `copy_session.main()` imports it
only when the wizard is actually going to run, and reports the missing package
by name rather than raising. A missing TUI dependency should cost you the TUI
and nothing else. `textual` is in `requirements.txt` with that scope written
next to it.

**Every session is reachable as a URL, so the browser can open it in a tab.**
The cards were `<div>`s with click handlers, and a click handler has no "open
in new tab" — long-press offers nothing on a phone, and neither does
ctrl/middle-click on a desktop. The in-place switch was therefore the *only*
route to a session on mobile, so **one tab was all you could have** (reported
2026-09-14). The card and recent-item titles, and the ☰ Sessions control, are
now anchors carrying the URL the click handler would navigate to
(`?rid=` for a local runtime, `?open=&cwd=&account=` otherwise). The delegated
handlers `preventDefault()` a *plain* click so the existing in-place path is
unchanged, and deliberately keep their hands off a modified one
(`_plainClick`: ctrl / cmd / shift / alt / middle) — swallowing those would
take back the very capability the anchors exist to provide.

Handing the job to the browser rather than inventing a control: the affordance
already exists on every platform, is the one users already know, and works in
contexts a page-level button cannot (long-press, drag to a bookmark bar,
copy-link). A one-line hint in the lobby makes it discoverable on mobile, where
nothing else advertises it.

**The side panels on a phone.** Below 768px the sidebar becomes a fixed
overlay behind a toggle in the status bar, with a backdrop that closes it.
That mechanism was always correct — measured end to end with
`tools/probe_mobile_sidebar.py`: the toggle is on screen, tapping it puts a
350×915 sidebar in front, all four panels render. What was wrong was that
nobody could tell (reported 2026-09-14, "i can't see any of the side panes
including queued prompts"):

* it was an **unlabelled 30×25 cog** sitting next to a labelled "☰ Sessions",
  which is how it read — as decoration. It now says **"⚙ Panels"** and is a
  real touch target. Every other control in that media-query block had already
  been sized for a finger; this one was simply missed;
* **nothing gave a reason to tap it.** The status bar announces `bg wait (1)`
  out loud but has never mentioned queued prompts, so the one panel with
  something in it was the one panel with no outward sign. The toggle now
  carries the queue count when it is non-zero — the queue only, because a
  single number standing for several different things is a number you cannot
  act on, and hidden at zero, because a badge that is always there stops being
  a signal.

The investigation is worth recording because two plausible theories were wrong
and the probe killed both: the status bar does **not** overflow on a phone (the
mobile rules hide the labels and separators, so `scrollWidth == clientWidth`)
so the toggle cannot scroll out of reach; and a bare `/` landing in the lobby
rather than a session is *deliberate* — the hub's front door — not a failure
to attach.

**A tab's name is a claim, and it has to be given up.** `onAttached` stamps
`window.name = 'orch2-sess-<sid>'` so other tabs raise this one rather than
duplicating it. Two rules keep that honest, both learned from a tab that could
not reopen its own session (2026-09-16): `_focusOrOpen` treats `w === window`
as "navigate here", because browsing-context lookup by name resolves the
current context first and focusing the already-focused tab is a silent no-op;
and `showNotice` relinquishes the name, because a notice forces the lobby in
front, so the tab is demonstrably not showing that session any more.

**Desktop vs mobile.** On desktop each session gets its own tab, keyed by a
stable window name (`orch2-sess-<sid>`), so picking a session focuses its
existing tab rather than reloading it. Mobile browsers can't do either half of
that — `window.focus()` is a no-op on another tab, and `window.open('', name)`
won't find a tab opened outside this browsing-context group. So `lobby.js`
detects mobile (`navigator.userAgentData.mobile`, UA-regex fallback) and
switches the **current** tab in place over the existing WebSocket
(`attach` / `open` / `new`), with a busy notice and a 12 s watchdog for
feedback. `app.js` rewrites the URL to `?rid=<rid>` on `attached` so a refresh
returns to the same session instead of forking it.

Because the mobile overlay stays open across the switch and covers the chat,
every failure path in the lobby handler reports through `_lobby_error()`, which
sends a chat `system_msg` **and** a visible `lobby_notice` banner.

The lobby header also carries **⟳ Restart server** (spawns a replacement
process in its own console window, resumes the primary session, reloads the
tab) and **⏛ Shut down server**.

### A session running in another hub is running, not "recent"

`running` is built from `runtimes.values()` — **this process's** registry. The
hub reuses one server per account/port, so a machine driving several accounts
has several hub processes, and a session live in any of the others is absent
from `runtimes`. It fell through to the on-disk scan and was listed under
*recent* while actively working (reported 2026-09-03: three sessions, held by
hubs on ports 63978/51842/51843 while this hub had 8420).

**Which session a process holds** was read from `--resume <id>` on its command
line, and that stopped working without anyone noticing. The SDK passes
`--resume=<id>`, one argument, so that a dash-leading value cannot be read as a
flag. Every test fixture used the two-token form. So the scan saw no session any
hub had opened. Reported 2026-10-09: *"'sessions' was showing 'os b' under
'recent' and not under 'running' even though it was 'working' right then."* OS
B was the primary session of a second hub started alongside this one. Clicked
from Recent, it opened here as well (s10, then s11), and the duplicate guard,
reading the same scan, let a second CLI resume it. Pressing × closed those
copies, while the real OS B worked on in its own tab. Now
`_resumed_session` reads `--resume=<id>`, `--resume <id>` and `-r`. A test
builds the SDK's real command line, so a change of form fails a test instead of
blinding the lobby. Ahead of the command line comes the session the process
**advertises**: each live CLI names its `sessionId` in
`<config>/sessions/<pid>.json`, the file peers use to find each other. That is
the only source for a session started fresh, or picked from a terminal's menu,
neither of which has `--resume` at all. A crashed CLI leaves its file behind and
pids are reused, so an advertisement counts only while its pid is a live
`claude` created at its `procStart`. That FILETIME was measured equal to
psutil's creation time to the millisecond, and a file without it is not
trusted. Mutation target `holders` (`proc_guard.py` × 9).

`proc_guard.map_foreign_session_holders()` answers "who else holds a session"
in **one** `process_iter` walk. The pre-existing `find_foreign_session_holder()`
scans per session id, which is right for the one-shot open path and hopeless
for a list: a cold walk measured 13 s on this machine (0.4 s warm), so forty of
them per 2-second lobby tick was never viable. Parent lookups (which give the
hub's port, at the cost of a `net_connections` call) are cached per holder pid.

`_session_list_payload` promotes matching disk sessions into `running` with
`foreign: True`, plus `port`/`holder_pid`/`started`. Two guards: the scan is
cached for `_HOLDERS_CACHE_TTL` (8 s), and anything in this process's own
`runtimes` is excluded even if it appears in the map — `proc_guard` already
skips our own process tree, but a *cached* map outlives the scan that made it
and must never be able to relabel one of our own sessions as somebody else's.

In the UI the card is dashed and dimmed with an `other window :<port>` tag, and
has **no ×** — this window can neither drive nor close it. Clicking routes
through the same `?open=<sid>` path a "recent" row uses (shared
`_openSessionById`, so the two cannot drift), which the server answers with
`session_elsewhere`. That mattered: the click handler bails on `!rid`, and a
foreign card has no rid, so without an explicit branch the card would silently
do nothing — the same dead end the feature exists to remove.

**`rid: None` is load-bearing, and it bit twice.** The click handler above was
the first time. The second was `m.rid === _currentRid`, which decides the
"current" badge: `_currentRid` is also `null` in a tab that hasn't attached to
a session — a standalone `?lobby=1` tab — so `null === null` labelled every
foreign card **current**, the exact opposite of what the same card said two
badges later. It is now `!!m.rid && m.rid === _currentRid && !m.foreign`, one
value used for both the badge and the highlight so they cannot disagree. The
`!m.foreign` clause is redundant against today's payload and survived its
mutation; it was kept and tested rather than trimmed, because rids are per-hub
and sequential, so two hubs on one machine routinely mint the same `s3` and the
day a foreign card gains a rid the bug returns against a session in another
process entirely.

**A card's title outranks its annotations.** `.lobby-card-title` was `flex: 1`
— a *zero* basis — beside badges at `flex: 0 0 auto`, so the badges took their
natural width and the title got the remainder. Next to `other window :63978`
in a ~275px card that was almost none, and "Good Photons" rendered as "Goo…".
The title is now `flex: 1 1 auto; min-width: 0` and carries a `title=` tooltip,
and the foreign tag left the header entirely — the dashed border and dimming
already signal "not yours" pre-attentively, so the tag is detail rather than
identity. The header holds only the dot, the title, the "current" badge and
the ×.

The tag did not go into the meta row either. It is a bordered pill, not a field
in that row's `a · b · c` run, and at ~120px it pushed the run past the card
width and wrapped it — stranding a separator at the end of the first line with
nothing after it. It gets its own `.lobby-card-tags` row between the cwd and
the meta line, the same shape the countdown badge already uses, emitted only
when there is a tag to put in it.

### A hub says when it is running code that has since changed

Python is read once at import, so a server goes on executing whatever was on
disk when it started — for as long as it lives, and silently. That is normally
harmless and occasionally very expensive: a background-task bug was reported
against a hub whose process had started **2026-09-01 22:59:30**, one day before
that exact bug was fixed. The decisive evidence was a log line
(`cleared N stale bg task(s) on reconnect`) that exists nowhere in the current
source — it could only have come from a process still running the pre-fix
version. Six days of a fixed bug still happening, with the fix on disk unread.

`snapshot_sources()` records the mtime of every loaded **project** `.py` once
`_deferred_bridge_startup` has finished importing — deliberately there and not
in `lifespan`, because that function is what imports `sdk_bridge`, and a
baseline taken before it would never notice a change to the file holding most
of the logic. It is in the `finally`, so a hub whose bridge failed to start
still gets a baseline; that hub is still running code, and is the case where
someone is most likely to be editing and restarting.

`stale_sources()` re-stats and reports what has moved forward. Two exclusions
keep it from crying wolf, and both are pinned:

- **Only project files.** A `pip install` does not make *this* hub stale, and
  third-party files change for reasons the operator did not cause.
- **Only `.py`.** JS and CSS are re-read per request, so a browser refresh
  picks them up. Telling someone to restart the server for a CSS edit teaches
  them to ignore the notice, which costs more than the notice ever saves.

A module imported *after* the snapshot is baselined on first sighting rather
than flagged: a genuinely late import is running current code, so calling it
stale would be exactly backwards.

It rides `session_list` — including the fast landing payload, before the disk
scan, because "this hub is running old code" is what you want *before* you
start reading its session list for clues — and `lobby.js` renders it as a
warning band directly above the lobby's notice bar, next to ⟳ Restart, which
is the entire remedy. Not dismissable: it is a fact about the code you are
looking at, and it stops being true the moment you act on it.

Over a network share the scan is slow: resolving a module's path is a round
trip, seconds for all of `sys.modules`. So each module's resolved path is
memoized (a failed resolve is not, so a passing SMB error cannot hide a
module for the hub's life), the scan and the snapshot run in a thread, and
the 10 s cache is stamped when the scan *ends*. Stamped at its start, a scan
slower than the TTL expired as it was stored. The disk-session, foreign-holder
and hub-probe caches stamp after their work for the same reason.

Pinned by `tests/test_stale_sources.py` (18) and the `stale` mutation target
(`server.py` × 17), plus the banner half in `lobby_running_card.test.js`. The
sweep's one survivor is worth recording: removing the *call site* of
`snapshot_sources` was invisible, because every test established its own
baseline. Without it the first check baselines whatever it finds and nothing is
ever stale — the feature silently absent rather than broken, which is the same
shape as the bug it exists to catch.

### Ask the hub that owns it, and say so when you can't

A process scan can see *that* something holds a session and *where* it runs.
It cannot see whether a turn is in flight, how many tabs are watching, or what
the session has since been renamed to. `_foreign_running_entry` filled those in
with `busy: False` / `viewers: 0`, and the lobby rendered them as an idle dot
and a viewer count — **placeholders presented as measurements**. A session
hammering away in another window looked idle, which is the opposite of what the
foreign card exists to tell you.

The hub that owns the session does know, and it already has the answer in
memory. `GET /api/running` returns this hub's `rt.meta()` list; peers call it.
(`/api/status` is not a substitute — it reports the *primary* session, not the
registry.) `_probe_foreign_hubs` asks **one request per peer hub**, not per
session, and merges the answer in: real `busy`, `viewers`, `last_activity`, and
a live `title` that beats the disk one because a rename reaches the owning
hub's memory before it reaches the JSONL.

Three guards, because the thing being asked may itself be the thing that's
wrong:

- **Loopback only** (`127.0.0.1`), which is also what lets it skip the
  external-auth middleware — no credentials, and it can never leave the machine.
- **A bounded deadline** (`_HUB_PROBE_TIMEOUT`, 1 s, well under the 2 s lobby
  tick). A peer that accepts the connection and never answers would otherwise
  hold the executor thread and stall the session list for every tab here.
- **A failure backoff** (`_HUB_PROBE_FAIL_TTL`, 30 s, against a 2 s success
  TTL). Without it one wedged peer adds its timeout to *every* lobby tick — the
  lobby made slow by exactly the condition it is trying to report. The two TTLs
  differ because they answer questions of different volatility: *who owns what*
  changes when a session starts or stops, *is it working* changes by the
  minute, and *is this hub dead* changes rarely.

When the answer can't be had — no port at all (a bare `claude --resume` in a
terminal has no API), the hub didn't answer, or it answered without this
session (a closing-session race) — `busy` and `viewers` are **`None`**, and
`live_known` is false. `None` is not `False`: the card renders a third dot
state, a hollow ring, whose tooltip distinguishes *"the hub on port N didn't
answer"* from *"that isn't an orchestrator2 hub, so there is nothing to ask"*.
An empty answer (`{}`) stays distinct from no answer (`None`) for the same
reason — an idle hub and a dead one are not the same fact.

The meta row is assembled from a list and joined with separators, so an absent
part — a foreign session's missing rid, or an unknowable viewer count — takes
its separator with it instead of leaving a dangling `·`. Note the viewer check
is `typeof m.viewers === 'number'`, not `m.viewers || …`: `0` is falsy, and
"nobody is watching" and "we have no idea" mean opposite things.

Pinned by `tests/lobby_running_card.test.js` (28), the `lobbycard` mutation
target (`static/lobby.js` × 23), and on the server side
`tests/test_foreign_running_sessions.py` (30) with the `foreign` target
(`server.py` × 25). jsdom does no layout, so the markup tests
cannot tell you whether the title actually *fits* — which was the entire
complaint. `tools/probe_lobby_card.py` renders the real cards with the real
CSS in Chromium and measures the title box; `--legacy` undoes the three fixes
in memory to show the measurement reproduces the report (title box **40px**
for text needing 91px, i.e. "Goo…", against **237px** after).

### Closing one session (the card's ×)

Each running card carries a **×** that stops *that* session and leaves the hub
and its other sessions running (`close {rid}` → `close_runtime()`, also exposed
as `POST /api/session/close {rid}` for scripts). This exists because closing a
browser tab deliberately does **not** stop a session — the server keeps it (and
its `claude.exe`) alive so you can come back — and until now the only ways to
stop one were the idle timer, killing the whole hub, or hunting for a PID.

Three things separate it from the idle teardown it shares plumbing with:

* **It applies to the primary session.** `_teardown_runtime` refuses
  `_default_runtime` on the automatic path (an idle primary must survive the
  night), so the close passes `force=True`. Refusing there would make the
  button useless in the commonest case — a hub launched in one folder hosting
  exactly one session. The primary is **demoted** instead: `_default_runtime`
  and its two legacy module-level shadows (`state`, `bridge`) are set to
  `None`, which every consumer of them already guards for, and the hub carries
  on with no primary.
* **It can fire while tabs are watching.** `_evacuate_viewers()` sends each
  viewer `clear_screen` + `session_closed` and then `_enter_lobby()`, *before*
  `bridge.stop()` — stopping a CLI takes seconds, and a tab still showing (and
  accepting typing into) a session being killed is the worse failure. `app.js`
  drops the stale `?rid=` from the URL so a refresh lands in the lobby cleanly.
* **`_maybe_start_idle_timer` skips unregistered runtimes.** `_enter_lobby`
  arms the idle timer of the runtime each tab is *leaving* — during a close
  that is the runtime being torn down, which would leave a live task holding a
  dead runtime.

Closing also ends every process the session started, its background work
included, wherever that has got to in the process tree (§6b, *Each session's
CLI runs in a job of its own*). A session another hub holds has no × here: only
the hub that runs it can stop it.

The session's JSONL is untouched, so a closed session reopens from **Recent**.

`/move` is the other caller of this forced close (see `/move` above): it stops
the session it moved, after detaching the tab doing the move, and passes
`viewer_message=` so any other tab is told where the conversation went rather
than only that it closed.

---

## 8a. Session titles (`session.py`)

A session's display name comes from `custom-title` (a user rename) / `ai-title`
(an auto summary) records appended to its JSONL. Two things make this harder
than "read the last record".

### Reading: the incremental title index

A rename done early, followed by heavy use, buries the `custom-title` deep in a
file that can be hundreds of MB, so head/tail peeking is wrong — correctness
needs a full scan. Doing that for every session on every lobby refresh froze
the UI for seconds. Since JSONLs are append-only, `_resolve_title_raw` scans
each file once, records `(size, custom, ai)` in `~/.orchestrator2_title_index.json`,
and thereafter rescans only the bytes appended since — which is exactly where a
new rename lands. The index is a pure cache: deleting it costs one rescan.
Every hub of the user's keeps its titles in that one file, so a flush writes
the entries this hub has scanned since its last flush over what the file
holds then (`flush_title_index`, `_title_index_dirty`), not its whole table
over the whole of it -- an entry it only loaded, written back, would be
older than one another hub has scanned on since, which that hub's next
start then scans again from there (its whole table until the Opus review
of `5c68577..d27429f`); and a file there that cannot be read -- refused on the
event loop, where the first lookup usually is, or another hub's flush
renaming over it -- is empty for this run's lookups, each title scanned once
more, and never saved over: a flush that cannot read it writes nothing and
is tried again next time. Until the Opus and Fable reviews of
`e2e3bbc..5c68577` such a read cached an empty table and the next flush
saved this hub's few titles over every hub's, a full rescan for each.

**After a flush, the entries of transcripts that are gone are dropped**
from the file, whichever hub's they are (`_prune`, `_gone_transcripts`);
the rename pins and the integrity index drop theirs by the same rule after
each rename and each check (below, §8b). Transcripts get deleted -- by the
user, or by the CLI's clean-up of those older than `cleanupPeriodDays` (30
days by default), which removes a project folder it empties as well -- and
until 2026-12-21 the file only ever grew. But a transcript may be missing
only for now, so what is missing must be the transcript, and the ground it
stands on there. It is gone when it is missing from its project folder
while that folder is there and no rename over it may be under way or yet
to come; or missing with its project folder while the account's `projects`
is there, as the CLI's clean-up leaves it, or with `projects` too while the
account's folder is there (`_ground`: the nearest of the three that is not
missing). It is not while the account's folder is missing too: moved away
for a while, on a drive not mounted or a share offline, or on a drive whose
letter names another volume for now -- whose root is there whatever volume
is mounted -- none of which can be told from an account deleted, and a pin
is the only record of a rename. An account deleted for good keeps its
entries, as many as it held then and no more. (Between the Fable review of
`2c86ec6..a17e5f7` and the Opus review of `a17e5f7..d76eedf` any folder up
to the drive's root counted, and such an account's pins were dropped; the
reason given, a test's temporary account, the suite now keeps off the
user's files, §10.) Nor is it gone while one of those folders cannot be
looked at (`_there`: only `FileNotFoundError` is missing -- and a name no
file can have, a NUL in it -- while a refusal or a device not ready cannot
tell). A link -- a junction, a symlink -- whose target is not there is
judged by where it led (`os.stat` follows it, `os.readlink` reads it): as a
folder deleted when the folder that held its target is there, as one that
cannot be told when that is missing too, as on a drive not mounted, or is
the root of a drive or share. (Until the Opus review of `a17e5f7..d76eedf`
every link whose target was not there could not be told, and a link to a
folder deleted kept its entries for good.) A
rename over a transcript leaves it missing for up to 30 ms with the write's
temporary file beside it (§3 `file_replace.py`), and the repair tool's
rewrite goes in unstamped (`replace_unless_open`) after a verification that
can take minutes, so a temporary file of the transcript's written in the
last day counts (`_a_write_beside`, `_DIED_WRITE_S`) -- an older one is a
write that died, a repair killed or a copy cut off, whose leftover would
otherwise keep the entry for good -- and so does a folder that cannot be
listed; and the transcript is looked at once more after that, since the
rename may have ended between the looks. A leftover is not removed: the
repair tool leaves its verified rewrite beside the transcript on purpose
when it cannot put it in place, and beside one deleted since it may be the
only copy left. One sighting is enough, rather than two flushes apart: what
passes in milliseconds is caught by the temporary file, and what lasts days,
a drive not mounted, by the folders, which a second flush would not catch
any better. A wrong drop costs a rescan of that transcript, once it is back,
for the title and integrity indexes, and for a pin, the rename it kept.

**Pruning is cheap, rare, and outside the window a write can lose another
hub's in** (the Opus and Fable reviews of `2c86ec6..a17e5f7`). A pass looks
at each folder once (`functools.cache` over `_there`), at a folder's
transcripts only if their ground is there -- none on a drive not mounted,
whose every look may take seconds on a share offline -- and
lists a folder transcripts are missing from once
(`file_replace.temporary_files`), after the first look at each and before
the second, so that a rename under way at a transcript's first look is seen
beside it or has ended by its second. A pruning is a write of its own
(`_prune`), asked by each writer -- a flush, a rename, a check -- after its
own write, once it has let go of the locks it writes under: a rename's pin
lock, which a title looked up off the event loop waits for, and its
transcript's title lock; the lock every session's check takes turns on as
it connects. (Until the Opus review of `a17e5f7..d76eedf` it was made inside
them, and a share slow to answer held them for all its looks.) It makes
its looks, then reads the file and writes it without the entries found
gone: made between that read and that write, the looks would widen the
window in which another hub's write is lost from microseconds to the whole
pass. The pin file's read and write are made under the pin lock, so that a
pin this hub makes or drops meanwhile is kept. A pruning is made at a
writer's first ask and then once an hour has passed since the last made
(`_PRUNE_EVERY_S`, per file, `_pruned_at`); one that could not read or
write the file is not taken for made, and is made again at the next ask.
It is never made on the event loop, and asserts so at every ask, made or
not, so that a writer called there fails every time rather than once an
hour -- and only once what that writer wrote is on its way, so a flush's
scans are not lost to the assert. The flush is the lobby's scan's, on a
worker thread; a rename and a check run off the loop too.

### Writing: renames are pinned, because we are not the only writer

**We cannot win an append race against the CLI, so we don't try.**

Claude Code holds the title in memory (`currentSessionTitle`) and re-appends it
at EOF from `reAppendSessionMetadata()` on **every compaction** and again on
**resume**. It absorbs a rename written by anyone else only if that record is
still inside the last **64 KiB** of the file when it next looks
(`readFileTailSync` / `LITE_READ_BUF_SIZE`) — and the resume path stamps with
`skipTitleRefresh`, so it doesn't look at all. On a busy session 64 KiB is
seconds wide, so a `/rename` usually scrolls out of the window before the CLI
reads it; the CLI then re-stamps the *old* title at EOF forever, and "last
record wins" hands it the vote. Measured on a real 845 MB session: **933
`custom-title 'OS'` records against 46 `'OSc'`**.

So `write_session_title` records the intent on our side as a **pin** in
`~/.orchestrator2_renames.json` — `{title, stale[], at}` keyed by JSONL path:

* `title` — what the user asked for.
* `stale` — every title we have previously seen or set for that file,
  accumulated across a chain of renames (A → B → C keeps both A and B).

`_apply_rename_pin` overlays it on the raw scan result: a JSONL title in
`stale` (or absent) means the CLI is re-stamping something the user already
replaced, so the pin wins. A title we have **never** seen is a genuine newer
intent — someone typed `/rename` inside the CLI — so we yield to it and delete
the pin. Known limitation: renaming *back* to a previously-used title from
outside orchestrator2 is indistinguishable from a stale re-stamp and gets
overridden; the escape hatch is to rename from orchestrator2.

Unlike the title index, the pin file is the **only** record of a user decision,
so it is written through immediately rather than batched behind a dirty flag
(through its lane, `file_replace.write_whole`: a refusal waited out off the
event loop, even for a pin dropped while a title is resolved on it).
After a rename, the pins of transcripts that are gone are dropped from the
file, by the title index's rule (`_prune`, above: outside the rename's
locks, at most once an hour), off the event loop as renames are; a pin
dropped while a title is resolved --
which may be on the event loop -- drops no other. Until 2026-12-21 a rename dropped every pin
whose transcript was not there that moment (`os.path.exists`): one made
while a drive was not mounted, or as a transcript was renamed over, lost
the pins of every transcript there, and the CLI's next stamps put the old
titles back.
Every hub of the user's keeps its pins in that one file, so a pin is made, or
dropped, in the table as the file has it then (`_read_rename_pins`), not as
this hub first read it, which would lose the pins another hub made since. A
pin is dropped only if the file's pin for the session is the one judged: one
made since -- another hub's rename, judged against this hub's older pin --
is judged in its turn, and never dropped unseen (until the Opus and Fable
reviews of `e2e3bbc..5c68577` it was, and the CLI's next stamp undid that
rename in both hubs); the table read then becomes this hub's. And a rename
holds the pin lock (`_rename_pin_lock`, reentrant) from its record's append
to its pin, so a title looked up between the two, finding the new title
against the old pin, waits for the new pin rather than drop the old one with
the titles it held stale -- off the event loop. On it, the lookup does not
wait (the rename, off the loop, may be waiting out a refused pin file for a
second or two): it shows the title the file has and leaves the pin to the
next lookup (waited for until the Opus review of `5c68577..d27429f`). And
a file that is there but cannot be read -- Windows refusing it for a moment on
the event loop, where `open_retrying` waits nothing out, or missing there
while another hub's rename over it is under way (`file_replace.BeingReplaced`,
§3) -- is never taken for an empty table: the rename is not pinned (a warning says so), nothing is saved
over the file, and title resolution reads it again at its next call rather
than keep an empty table for the run -- or, refused through the whole second
waited out off the loop, at the first call 30 s on (`_PINS_REREAD_S`), since
the session list resolves a title per session and a second each would make
every refresh take a second per session (Fable review). Until 2026-12-18 such a read cached an
empty table, and the next rename saved over every pin. A hub still resolves
titles from the table as it first read it, or last read to drop a pin:
another hub's pins reach it then, at its next rename, or at its next start.

Two smaller rules fall out of the same interop:

* The manual-append fallback serialises with `separators=(",", ":")`, byte-identical
  to the CLI's `JSON.stringify`. Its external-writer check is
  `line.startsWith('{"type":"custom-title"')` — whitespace-sensitive — so a space
  after the colon would defeat it outright.
* The SDK `rename_session` path is preferred when the target account matches the
  process env, because it goes *through* the running CLI and updates that
  process's in-memory title, so its next compaction stamp agrees with us. We pin
  anyway: that process gets replaced on resume and loses the memory.

### A title is not the name other sessions address it by

Reported 2026-09-22 from a SlateOS lane: `/rename Lane A`, then the model
checked and "the session is still named os-f5". SlateOS's `which-lane.py`
reads the lane from the first line of `ListAgents`, which is the session's
**addressable name** — what `SendMessage` targets — and that belongs to the
running **CLI**, not to the transcript. Measured against CLI 2.1.280:

| What was done | `ListAgents` said |
|---|---|
| nothing | an auto name (`nameprobe-qqmoa2tw-ab`) |
| `CLAUDE_CODE_SESSION_NAME=Lane Test` at startup | `Lane Test` |
| our `custom-title` record, then resume | an auto name |
| an `agent-name` record (what the CLI's own `/rename` writes), then resume | an auto name |
| the CLI's own `/rename Lane Live`, sent live | `Lane Live`, immediately — also as a brand-new CLI's first input |

So the name exists only at runtime and nothing on disk restores it. Two halves
follow:

* **Every connect passes it** (`_make_options` → `CLAUDE_CODE_SESSION_NAME`),
  from `SDKBridge._addressable_name`: the session's explicit name
  (`state.agent_name`, from `--agent-name` — §9a) if it has one, else a
  `/rename` made before the session existed (`pending_rename`), else
  `state.human_title`. `connect()` loads
  `human_title` from disk with `session.read_human_title` — the custom title
  with the rename pin applied, **never the AI title** (the CLI itself withholds
  names not chosen by a human from this role). It re-reads only when the
  session the connect lands on (`_resume_target`, the same rule `_make_options`
  resumes by) differs from `state.human_title_sid`, so `/model` reconnects
  don't rescan the transcript, `/clear` comes up unnamed, and one session's
  name never carries over to another.
* **`/rename` is handed to the live CLI** (`request_cli_command`), as a short
  exchange rather than a turn — see §6, *CLI-native commands*.

**The title shown** (`state.session_title`) is set by `/rename`, and read from
the transcript again at each turn's `init`, and at a turn's result when none
is known (`_reread_title`, off the event loop). A `/rename`, off the loop too,
that sets it while such a read runs is newer than what the read finds, and
the read leaves it be. Renames are counted (`State.session_title_gen`, by
`commands._apply_writes`), so a rename and one back to the title shown are
seen too, which comparing the title was not; a title otherwise changed
meanwhile (`/clear`) is left be as well. Until 2026-12-22 a read begun before
the rename and ended after it put the old title back until the next turn's
read. A late answer to an older `/rename` has the CLI append that older
title after the hub's newer one; the rename pin reads it as the newer
(§8b, *renames are pinned*: the older is among the pin's stale titles).

**An explicit name outranks the title**, so a session launched with
`--agent-name Lane-D` answers to `Lane-D` in both registries whatever its tab
is called, and `/rename` there changes only the title: handing the CLI that
`/rename` would take it off its agent name until the next reconnect put it
back. This was briefly the other way round, while `--agent-name` still
belonged to the hub and every session would have shared one address; it is
per session now (§9a).

`_make_options` also pops an **inherited** `CLAUDE_CODE_SESSION_NAME` from
`os.environ`: the SDK starts the CLI with the hub's whole environment
underneath `options.env`, which can add a variable but not remove one, and a
hub launched from a named session's Bash tool would otherwise name every
unnamed session after it.

**The status bar shows the name as the CLI advertises it** (the `agent`
field, 2026-09-24). Every running CLI keeps a registry file,
`<config dir>/sessions/<pid>.json`, whose `name` is exactly what `ListAgents`
prints and `SendMessage` addresses; `SDKBridge.refresh_cli_name` reads it into
`state.cli_name` from the ticker, at most every `CLI_NAME_REFRESH_S`, just
before the status snapshot is built. It is read rather than predicted because
orchestrator2 knows the name only when it set it — an `--agent-name`, a title
— and not the one the CLI makes up for a session nobody named ("os-71"), which
is the case the field is most needed for. Until the file has been read the
field is hidden, not guessed. Its tooltip adds `state.agent_registry_name`,
mirrored from `SDKBridge.agent_identity` (a property, so every assignment
reaches the status bar): the session's name in orchestrator2's own registry,
the same one only when `--agent-name` set both, or a note that the session is
not in that registry and so receives no halts.

---

## 8b. Session-file integrity (`session.py`)

**A session JSONL is a tree, and we read it as a list.** Every record carries a
`parentUuid`; the CLI rebuilds the model's context by walking that link
*backwards from the last message*, so what the model can see is one root-to-leaf
chain. We render history by walking the file *top to bottom*, so the browser
shows every record in it. While the chain is intact the two agree and the
distinction never surfaces. When it breaks they diverge **silently, and in the
worst direction**: the transcript still looks complete, so nothing appears
wrong, while the model has actually lost everything before the break.

That is not hypothetical. A run of NUL bytes in the middle of a session file
stops the CLI's reader there, so every resume afterwards re-attached to the last
record it could parse and grew a **new branch** off it. Three weeks later one of
those files had 27 sibling branches hanging off a single July-24 node — with a
browser transcript that showed all of it.

**We were causing the holes.** The first explanation here was "a lost write,
one machine-level event"; it was wrong. All three holes in the 1.29 GB SlateOS
session sat *immediately before* a 93-byte `custom-title` record — the only
thing this process ever appends to a session file — and each was at an idle
boundary where a CLI had been shut down. A CLI killed mid-write leaves the file
size extended past its valid data, so the tail reads back as zeros; our
`O_APPEND` then wrote *after* the zeros and moved them from the end of the file
into the middle of it, where they do permanent damage.

`heal_tail_before_append()` closes that, and is called on **both** title-write
paths. Before appending it drops a trailing NUL run and a trailing half-written
record; both are at EOF so nothing can reference them, and a *complete* last
line is never touched. Note this is **not** fixed by routing the write through
the SDK's `rename_session` — that helper is `os.open(O_WRONLY | O_APPEND)` +
`os.write` of the same 93 bytes, so it lands in exactly the same place.

**`total − chain` is not the damage, and reading it that way is the trap.** A
compaction re-roots the conversation: the `compact_boundary` record is written
with `parentUuid: null`, a brand-new root, so everything before it is off-chain
*by design*. These files reach hundreds of roots — 361 of the raytracer's 362
are compact boundaries, the 362nd being the session's original first prompt — so
a perfectly healthy long session also shows a tiny chain and an enormous
"stranded" count. The first version of this code reported that artifact as loss:
it called a 99.7% catastrophe on a session that had abandoned 1.4%, and would
have raised a 318,916-record false alarm on a session that was fine. The honest
measure is **work abandoned at a fork** — sibling subtrees hanging off a node on
the live chain, which is what a re-attaching resume actually leaves behind.

Compaction is also what *heals* this: once a session compacts, new work chains
from the fresh root and the corrupt region stops mattering. So the question is
never "does this file contain a hole" but "does the chain the model is on right
now fork away from abandoned work" — which is why `check_session_integrity`
requires both a hole *and* a non-zero abandoned count before it says anything.

The failure is therefore a **resume-point** bug, not data loss. Barely anything
was destroyed: each abandoned branch is just the opening records of a session
that then compacted, and its work lives on in the segments that follow. What
actually hurt was that every resume opened with three-week-old context instead
of continuing from the newest segment.

So `check_session_integrity()` runs on **every connect**, not at startup only.
Every one of `/model`, `/effort`, `/thinking`, `/connect` and `/clear` takes
effect by tearing down and re-resuming the CLI, and *a resume is exactly the
moment a broken chain costs the model its history* — which is why the reports
that led to this all arrived as "I changed the model and it forgot everything".

The scan is index-backed for the same reason the title index is: these files
reach hundreds of MB and corruption, like everything else, lives in the
append-only prefix, so a byte range once known clean is never read again.
`find_nul_holes()` does a chunked raw-byte scan from the last clean offset and
returns the start offset of **every** NUL run it finds, not just the first — the
SlateOS file had three, and a scanner that stopped at one reported the file as
half-fixed forever. Runs that straddle a chunk boundary are stitched back
together rather than counted twice. Only if the scan hits does
`analyze_session_chain()` walk the tree.

Findings are cached in `~/.orchestrator2_integrity_index.json`, keyed by
transcript path as the title index and the pins are, each with a
`(size, mtime_ns)` fingerprint, and a cached verdict — positive *or* negative —
is only reused while that fingerprint is unchanged. Size alone is not enough:
`--relink` repairs a file by rewriting one `parentUuid` in place, and both uuids
are 36 characters, so the file is fixed without changing length by a single
byte. Under a size-only key the tool would have kept warning about a session it
had already repaired. When the file has only *grown* the previously-scanned
prefix is still trusted and the known holes are carried forward, so the
incremental scan stays incremental; anything else forces a full re-walk. Like
the title index it is a pure cache — deleting it costs a rescan, nothing more.
And as it is every hub's, a check sets its session's entry in the index as
the file has it then (`_keep_integrity_entry`), never over a file it could
not read; until the Opus review of `e2e3bbc..5c68577` it saved the index it
had read when it began, over another hub's scans made meanwhile, or over
every scan when that read had failed. After each check, the entries of
transcripts that are gone are dropped from it (`_prune`, §8a), outside the
lock the checks take turns on. Until 2026-12-21 the index was
keyed by session id, which cannot say which account's transcript an entry
was of, so no entry was ever dropped; a hub of older code still keys it so,
and while it runs writes the entries of the sessions it checks afresh. A
key that is not an absolute path is therefore never looked for as a file
(it would be judged against the hub's working directory), and is dropped
only once its transcript was last written, as its fingerprint says, over 30
days ago, or it has no fingerprint (`_older_hubs_done`, `_OLDER_HUBS_S`):
an older hub keeps its cache while it may use it, and the keys go once none
is left. That rule is the integrity index's alone: in the title index and
the pins, which hold no session ids, a key that is not an absolute path is
kept (until the Opus review of `a17e5f7..d76eedf` it was dropped, a pin with
it). An older hub's entry says nothing of when it was written, only when
its transcript was, so the entry such a hub has just written for a
transcript idle over 30 days -- `cleanupPeriodDays` raised -- goes at the
next pruning, and costs that hub one more scan; this lasts only while hubs
of older code run beside this one, until their restart.

`analyze_session_chain()` reports `chain` / `stranded` / `rooted`, the
`truncated_at` timestamp of the branch point, and the branch count. Two parsing
rules matter and both are defensive:

* A record's own uuid is the **last** one on its line (the CLI writes
  `parentUuid` in the head and `uuid` at the tail), so a payload that quotes a
  uuid cannot hijack a record's identity.
* The leaf is the last non-sidechain `user`/`assistant` record — a subagent
  transcript or a trailing `custom-title` at EOF must not be mistaken for the
  end of the conversation. (The trailing `custom-title` case is real and
  observed; the other two are guards.)

`SDKBridge._report_session_integrity()` broadcasts the finding **once per
bridge**, not once per reconnect: the condition is permanent and cannot be
fixed mid-session, so repeating it on every `/model` switch would just bury the
transcript. It runs in a thread off the connect path and swallows its own
exceptions — it is a diagnostic and must never be able to take a session down.

The related guard that catches the *other* failure mode — the SDK silently
starting a fresh session instead of resuming the one we asked for — compares
`state.expected_resume_sid` against the id in the init message. This used to be
gated on `first_init` as well, but `init_seen` is set once and never cleared, so
after the very first init it could never fire again: disabled for precisely the
reconnect case that matters most. `_make_options()` sets
`expected_resume_sid` fresh on every connect, so checking it every time is
correct.

### Repairing a damaged session — `tools/repair_session_jsonl.py`

The detector only reports; the repair is a deliberately separate offline tool,
run against a session the CLI does **not** have open. It has two modes, both
of which take a backup, write a temp file, verify it, and only then
`os.replace()`.

Default mode fixes *lines*: it drops NUL runs and unparseable fragments. That
is enough when the damage is confined to bytes.

`--relink` fixes the *chain*, which is what actually cost history. The CLI
reconstructs a conversation by electing a leaf — the newest non-sidechain
terminal record, ties going to the first one in the file — and walking
`parentUuid` back to a root (verified against `sessionStorage.ts`:
`loadTranscriptFile` / `findLatestMessage` / `buildConversationChain`). The
failure mode is a **misattached tail**: a handful of records written after the
newest compact boundary but hanging off an ancient node. Being newest they win
the leaf election, so every resume opens five-week-old context while the
current segment sits unread. `--relink` finds the newest `compact_boundary`,
takes its component as the live segment, and re-parents each stray head onto
the segment's newest leaf, chaining multiple strays in write order. On the real
SlateOS file that was **one** `parentUuid`, out of 453,845 lines.

What it deliberately does **not** do is splice the older abandoned branches
back in. They are not loss — each is the opening of a session that then
compacted, and its work survives in the segments that follow. Chaining all 15
would push ~3,700 stale records into the live context, and the first thing the
CLI would do is compact them away, taking the current state with them.

The byte patcher is surgical: it edits `parentUuid` in place and re-parses the
result, requiring that every other field is byte-identical, so a `parentUuid`
nested inside a `toolUseResult` payload cannot be mistaken for the record's own
field. If no occurrence passes that check it raises rather than guess. `--apply`
is opt-in; without it the tool prints the plan and touches nothing.

---

## 9. Auth & networking

The server binds `0.0.0.0`, so any device on the LAN can reach it.
`_ExternalAuthMiddleware` in `server.py` classifies each connection as LAN or
external; external clients require a password (HTTP Basic, which sets a
sign-in cookie the WebSocket then presents, below; a `?password=` query param
also works). LAN clients pass without credentials, as far as `--lan-trust`
allows, unless a proxy passed the request on (below).

### External access is off until you turn it on, with a password

`_resolve_external_auth()` reads **two independent knobs** and returns an
`ExternalAuthPolicy(enabled, password, warn)`:

| switch | password | result |
|---|---|---|
| off (**default**) | — | refused, silently — this is what the user asked for |
| on | set | allowed |
| on | missing/blank | **refused, with a warning** |

The switch is `--external-access on|off` / `ORCH2_EXTERNAL_ACCESS`; the secret
is given as a file holding it or as the value itself (below). A
whitespace-only value is not a password (an empty env var and a fat-fingered
flag both land there).

**There is no built-in default password.** There used to be —
`DEFAULT_EXTERNAL_PASSWORD = "uncommon11"`, applied automatically whenever the
flag and env var were unset — which meant every install was reachable from the
internet with a secret published in the source. A password nobody chose is not
a password.

The third row is the point of splitting the knobs. "On with no password" has to
be *reachable and refused*: failing open would be indefensible, and failing
silently would leave the operator with remote access that doesn't work and no
clue why. So it warns (startup log, `/status`, and the body served to the
refused client) and stays shut.

Discoverability is deliberate, because a refusal the user can't act on is just
a wall: `EXTERNAL_HOWTO` is defined once and quoted in all three places, so the
instructions can't drift apart.

### The password: best in a file

Until 2026-12-17 the password came only from `--external-password` or
`ORCH2_EXTERNAL_PASSWORD`, and a command line is readable by every process on
the machine (`Win32_Process`, `ps`). Now four sources, the first given winning
(`config._launch_external_password`):

1. `--external-password PW`
2. `--external-password-file PATH` (both flags at once is an argparse error:
   one mutually exclusive group)
3. `ORCH2_EXTERNAL_PASSWORD`
4. `ORCH2_EXTERNAL_PASSWORD_FILE`

A blank flag is given, and means no password; a blank variable is not given,
as an empty one is unset in a shell. Both variables at once, with no flag,
take neither (review: one is surely left over, and the file was silently
ignored): `Config.external_password_problem` says so, and
`_configured_password` refuses outside clients with it as the reason. Not the
launch, as for both flags: left in a user's environment, the conflict would
stop every launch, the LAN's and joining ones too. A hub this one starts is
told the conflict in `ORCH2_EXTERNAL_PASSWORD_PROBLEM`, not given either
variable, so it refuses for the same reason (third review). A variable of
quotes alone is unset: cmd's `set VAR=""` keeps them. The `Config` carries the winner and only
it: `external_password` (the value, kept out of `repr`) or
`external_password_file`, `~` expanded and made absolute at parse time
against the directory the launch runs in, since the hub changes directory
later (`/cwd`) and hands the path on (below).

`_resolve_external_auth` reads the file, and only when the switch is on
(`_configured_password`, `_read_password_file`). The file holds the password
and nothing else: UTF-8, a BOM allowed, or UTF-16 with a BOM, which Windows
PowerShell 5's `>` writes. Whitespace around it, the newline an editor ends it
with included, is not part of it, as for the flag. A file that cannot be read,
is not a regular file, is longer than `_PASSWORD_FILE_MAX` (4 KiB), is not
text, is empty, holds more than one line, or holds a control character, which
no browser sends (a NUL after each letter is UTF-16 saved without its BOM),
is **no password**: the policy is
refused, never a guess at one, and the warning's first line says why, naming
the file but never quoting it ("external access is ON but its password file X
is empty — refusing all non-LAN connections"). Not a regular file, and no
more than 4 KiB of it read (review): a pipe or a device (`/dev/zero`,
`/dev/stdin`, a shell's `<(...)`) would hang the start or fill memory. On
POSIX a file its group or others can read or write gets a `caution` in the
policy, logged at startup as a `SECURITY:` warning with the `chmod 600` that
fixes it (`_password_file_caution`); on Windows the mode bits say nothing of
who may read a file, and its ACL is not checked. A `--detach` launch, whose
child's console nobody sees (its output goes to the null device once the
splash answers), prints the refusal's reason, or that outside clients connect
unencrypted, and the caution, in its own terminal (`_external_auth_notes`).
Quotes around `ORCH2_EXTERNAL_PASSWORD_FILE`'s path are dropped: cmd's
`set VAR="..."` keeps them.

The file is read **once**, at startup (`build_app`). `/status` reports that
reading, which `build_app` hands to `commands.hub_external_access`: the
parts it shows (`HubExternalAccess`), not the policy with its password. The
policy itself stays in `server._external_auth`, which `api_restart` reads. It used to
resolve the policy again, through `import server` -- which in a running hub,
whose module is `__main__`, loaded a second copy of `server.py` -- and would
now have re-read a file that may have changed since: a password rotated in
the file takes effect at the next start or ⟳ Restart, and `/status` says what
is enforced until then. Its "ON BUT REFUSED" line gives the reason and the
flag that fixes it.

A ⟳ Restart reads the file again before it starts anything (`api_restart`):
when the hub serves outside clients and the file gives no password now --
deleted, emptied, two lines -- the replacement would refuse every outside
connection, perhaps the phone's that asked for the restart. So the restart
is refused, saying why, and the hub stays (review, 2026-12-17). To stop
outside access on purpose, the hub is started again without `--external-access
on`, as the refusal says: a restart copies the launch's flags. The file is
checked before it is opened, and what was opened again, without blocking, so
a pipe put in its place between the two cannot hang the start.

`_external_auth_report` says, as (level, line) pairs, what a hub says at
startup of who may come in from outside: the state, the caution, the
Tailscale line. `build_app` logs them; a `--detach` launch prints the
warnings among them in its own terminal (`_external_auth_notes`), one text
for both. The switches count as on only when they are `True`.

**Nothing the hub starts inherits it.** `_launch_external_password` *pops*
both variables, whichever wins, as `ORCH2_AGENT_NAME` and
`ANTHROPIC_API_KEY` are popped, and `parse_args` calls it first thing, before
`main()` starts any process. The two switches' variables,
`ORCH2_EXTERNAL_ACCESS` and `ORCH2_TRUST_TAILSCALE`, are consumed beside it
(`_launch_switch`; review, 2026-12-17): inherited, they brought up a hub an
agent started with this one's settings, the tailnet trusted, or external
access on with no password. So is `ORCH2_LAN_TRUST` (`_launch_lan_trust`).
The `Config` carries them resolved, so `_resolve_external_auth` reads no
environment at all. Every process the hub starts gets its
environment as it is then, or a copy (`account.child_env`): the SDK merges
`os.environ` under `options.env` when it starts each session's CLI (and the
`/btw` fork's), and the CLI passes it on to its hooks, MCP servers and every
command an agent runs; the login, logout and picker processes, `git` and
graphify likewise, and the next hub, which is handed the password on its
own (below). Left there, one `env` or `set`
in a session printed the password into a transcript. The value lives on in
the `Config` and in the policy `build_app` resolves, and nothing reads the
variables again: `_resolve_external_auth` reads the `Config`, and `/status`
the policy. (What this stops is inheritance. A process of the same user that
goes looking can still read the hub's memory, or the file.)

**The next hub is given it in its environment, never on its command line.**
A `--detach` launch hands off to a headless child, and ⟳ Restart to a
replacement, both started with the launch's own flags (§10a). Those flags
used to carry `--external-password` and its value. Now both command lines
are built from `_without_password_flags(argv)`, which drops the two flags and
their values, and `_hand_access_over` puts the password in that one
child's environment: `ORCH2_EXTERNAL_PASSWORD_FILE` with the file's absolute
path when it came from a file, so the new hub reads it afresh and a password
changed in the file takes effect at the restart; else
`ORCH2_EXTERNAL_PASSWORD` with the value. It also removes the variable that
did not win, so the new hub, reading them in its order, takes the one this
hub took, and sets `ORCH2_EXTERNAL_ACCESS`, `ORCH2_TRUST_TAILSCALE` and
`ORCH2_LAN_TRUST` to what this hub resolved, as their variables are no
longer there to inherit (`_hand_access_over`). Every other flag goes as it did. A hub given it so hands it on the
same way at its own restart.

Which arguments are the flags is `_is_password_flag`'s question, answered as
argparse reads them: `--external-password`, or `--external-password-file` or
a prefix only it has, with or without `=value`. It is narrower than
`_is_secret_flag`, which redacts a failed launch's record and also takes
what such a launch may have meant (`--external-passwrd`, any word with
"passw"). In a command line argparse accepted, an argument that only looks
like a flag is another flag's value: argparse takes `-p "--password reset is
broken"`, a value with a space in it, and the broad test would have dropped
it and the argument after it.

Tests: `tests/test_external_password.py`; mutation targets `extpass-config`,
`extpass-server` and `extpass-commands`.

### A tailnet can count as the LAN (`--trust-tailscale`)

Over Tailscale the hub works with no help: a phone connects to the PC's
100.x address through an encrypted WireGuard tunnel, the middleware takes
that address for an outside one, and asks for the password inside the
tunnel. Asked 2026-12-17, as the user moved from a forwarded port to
Tailscale: `--trust-tailscale` / `--no-trust-tailscale`, else
`ORCH2_TRUST_TAILSCALE` (on/1/true/yes), else **off** (`config._launch_switch`),
lets such a connection pass as the LAN's do, whatever the external-access
switch says. Off by default because a tailnet can hold devices shared with
its owner, or other people's.

A connection counts only when **both** its ends are Tailscale addresses
(`_is_tailnet_connection`): the client in `100.64.0.0/10` or
`fd7a:115c:a1e0::/48` (`_TAILSCALE_NETS`), and the local address it arrived
on, `scope["server"]` (uvicorn fills it from the accepted socket's
`getsockname`, which on a `0.0.0.0` bind is the address that connection
reached), too. `100.64.0.0/10` is also carrier-grade NAT's range (RFC 6598),
so a client there alone could be an internet customer reaching the forwarded
port, arriving on the LAN or public address. And the local address must be
one of the machine's own Tailscale interface's (`_own_tailscale_address`),
not merely in the range: a carrier or a hotel network may give the machine
itself a 100.x address, as NetBird and Cloudflare WARP do, and a guest of it
would otherwise be trusted (review, 2026-12-17). And the client must be on
none of the networks the machine's other interfaces are on (third review): a
weak-host system (macOS; Linux without Tailscale's netfilter rules) takes a
packet for its Tailscale address in on the Wi-Fi too, and answers a guest of
a Wi-Fi numbered from 100.64.0.0/10 there, that network being the nearer
route. A client that is no interface's neighbour is answered through the
tunnel, so only a tailnet peer completes the connection.

`_tailnet_view` reads the interfaces through psutil into a `_TailnetView`:
`own`, the Tailscale interfaces' addresses in Tailscale's ranges (a
link-local one is there before Tailscale is up), and `others`, the networks
every other interface is on, from its address and netmask. An interface is
Tailscale's by its name ("Tailscale" on Windows, "tailscale0" on Linux), or,
a macOS `utun` alone, by an address in Tailscale's IPv6 prefix: any device on
the Wi-Fi can put an address in it on the Wi-Fi interface with one router
advertisement (second review). It takes a few milliseconds (3.5-5 ms with six
interfaces), on the event loop, only for a connection from a client in the
ranges, at most every `_TAILSCALE_RESCAN` (30 s): Tailscale may come up after
the hub (`_tailnet_view_now`). A lookup that fails, psutil missing included,
finds nothing, so nothing is trusted until the next. The startup line names
the addresses, or warns that there is no Tailscale address yet. A scope with
no `server` is not trusted.

Matching addresses is a heuristic, patched three times in review. The source
of truth is tailscaled itself (`tailscale whois`, or its local API), which
would also tell the owner's devices from shared ones, the reason the switch
is off by default; that is a suggestion for the user, not built.

The hub listens on IPv4 only (`_bind_port("0.0.0.0", ...)`), so the IPv6
half of the ranges takes effect only if that changes; a phone given the PC's
Tailscale name falls back from its IPv6 address to the 100.x one. A device
relayed by a source-NATing subnet router carries the router's LAN address,
and passes as the LAN does, trusted or not, unless `--lan-trust loopback`
(next sections). A connection a proxy passed on is an outside one before the
tailnet is asked about, so `tailscale serve`'s HTTPS mode needs the
password.

The decision is part of `ExternalAuthPolicy` (`trust_tailscale`), handed to
the middleware by `build_app`, said once at startup, and shown by `/status`
(a `tailscale` line, only when on). The flag stays on a restart's command
line; the variable, consumed at parse time like `ORCH2_EXTERNAL_ACCESS`, is
handed to the next hub with the password (`_hand_access_over`). Tests: `tests/test_trust_tailscale.py`; mutation targets
`tailscale-server`, `tailscale-config`, `tailscale-commands`.

### Remote connections are unencrypted, and the hub says so

The hub serves plain HTTP; there is no TLS in it (2026-12-17: not added; the
user has not decided on it). A remote sign-in sends the password with every
request (Basic auth), and the sign-in cookie after it, which lets whoever
copies it in until the password or the key changes (below), though it tells
nothing of the password; everything on the page crosses the network as it
is. So when external access
is on, `build_app`'s one startup line that says so is a warning, and ends with
`EXTERNAL_PLAIN_HTTP`: unencrypted, and use a VPN rather than a forwarded
port. Once per start, in that line, rather than a line of its own or a
repeat per connection. `/status` says it too. The README says it at length,
recommending a VPN (Tailscale, WireGuard) or an HTTPS proxy or tunnel.

A proxy or tunnel can be a trap, which the next section closes as far as the
request allows, and the README spells out.

### A request a proxy passed on is an outside one; `--lan-trust`

A proxy passes its visitors on from its own address: loopback when it runs
on the hub's machine, a LAN address on another. Until 2026-12-17 the
middleware judged a connection by `scope["client"]` alone, which uvicorn's
`ProxyHeadersMiddleware` (on by default; `FORWARDED_ALLOW_IPS` defaults to
loopback) replaces with `X-Forwarded-For`'s address when the peer is
loopback. So a proxy on the machine that sent that header left the visitor's
address to judge; one that sent none (nginx's default), one on another LAN
machine, and a source-NATing subnet router made every visitor look local,
and local visitors passed with no password. The user chose, that day, the
fix below.

**A forwarding header makes a request an outside one**, whatever its
address (`_forwarding_header`): RFC 7239's `Forwarded`, the `X-Forwarded-*`
family (by prefix: `-For`, `-Host`, `-Proto`, `-Port`, `-Server` and the
rest), nginx's `X-Real-IP`, `Via`, `CDN-Loop`, the client-address headers
of Cloudflare (`CF-*`), Akamai (`True-Client-IP`), Fastly, Azure and others,
IIS ARR's (`X-ARR-*`), and the identity headers `tailscale serve` adds
(`Tailscale-*`). It is checked before the address, the tailnet and the local
token, for sockets as for requests. No browser sends one to a hub it reaches
itself, and a header can only take trust away, so a forged one costs its
sender alone. uvicorn's rewrite stays: the visitor's address is what the
refusal log names, and the header is left in place, so a visitor it names on
the LAN, or a forged `127.0.0.1`, still came through a proxy. A proxy that
serves the LAN's devices makes them sign in, once each (the cookie keeps
them). An extension that adds `X-Forwarded-For` to every request would make
its browser sign in too.

**`FORWARDED_ALLOW_IPS=*`** (or a `/0` network) lets any client name any
address in `X-Forwarded-For`. With the rule above that gains it nothing, as
the header itself makes it an outside one, but the log then names whatever
it claimed; `_forwarders_trusted_blindly` makes the startup say so, as a
warning.

**What no request shows** -- a proxy that adds no header -- the user says,
with `--lan-trust on|loopback|off` / `ORCH2_LAN_TRUST`, else `on`
(`config._launch_lan_trust`; `_TRUSTED_NETS`):

- `on`: the LAN's private and link-local addresses, and loopback.
- `loopback`: this machine's alone. For a proxy on another machine that
  says nothing, a subnet router, or a LAN not trusted.
- `off`: none. For a proxy or tunnel on this machine that says nothing.

Three levels rather than a list of networks: the cases are these three, a
list (with exceptions for a router's address) would be one more thing to get
wrong, and with the sign-in cookie lasting, a LAN device left out signs in
once. A variable that names none of them is read as `off`, the safest, and
the startup says so (`lan_trust_problem`): someone setting it meant to trust
less. The variable is consumed and handed to the next hub, as the switches'
are, and the problem with it, in `ORCH2_LAN_TRUST_PROBLEM` (as
`ORCH2_EXTERNAL_PASSWORD_PROBLEM` is; review), so the next hub's startup says
why it trusts nothing rather than "off" as though it were chosen.
`--trust-tailscale` applies whatever the level: a tailnet connection is no
proxied one.

**Every hub holds the local token.** 32 random bytes, kept like the sign-in
key (`_secret_in`) in `local-token` in the *default* account's
`orchestrator2` folder (`session.local_token_path`), not the hub's: a
launch joining a hub knows its port, not its account, and several accounts'
hubs serve one user. Every hub makes or reads it at `build_app`
(`_local_token`), whatever `--lan-trust` says (until 2026-12-17 only a hub
started with `off` did). On POSIX the file is 0600, made so again if others
can read it; on Windows it lives in the user's profile, whose inherited ACL
admits the user, SYSTEM and Administrators alone, and its own ACL is not
checked. It has two uses: a hub proves it holds it, below, and under `off`
it lets the hub's own launches in. A file that cannot be written leaves the
hub a token of its own for the run, and the log says the user's launches
cannot join it.

**Under `off` the hub itself still needs a way in.** The local browser signs
in with the password like any other (once), so `off` needs external access on
with a password; without one every browser is refused, and the startup says
so as a `SECURITY:` warning. A hub's own launches -- a launch joining it
(`_probe_hub`'s `/api/whoami`, `_launch_into_hub`'s `/api/session/launch`)
and a peer hub asking which sessions it runs (`_probe_hub_running`) -- show
the local token. It is taken only from loopback and with no forwarding
header: it never leaves the machine, so one that came from elsewhere is no
credential (`_local_token_ok`). A wrong one is not a failed password: it
cannot be guessed, and is no guess at the password. What it proves is that
the caller can read a file of this user's -- what a proxy's visitor cannot.

**A launch sends nothing to a hub that has not proved it holds the token**
(`_hub_urlopen`). What holds the port may be another user's program: one
that took it before the hub did, or -- where a system allows it -- bound
`127.0.0.1:8420` beside the hub's `0.0.0.0:8420`. A launch used to send it
the session (directory, `--initial-prompt`, `ANTHROPIC_API_KEY`) under `on`
and `loopback`, and under `off` the token (reviews of 2026-12-17). Each
request first goes as a GET carrying `X-Orch2-Local-Challenge`, a fresh hex
nonce, and no token -- and no body: a POST's challenge is a GET of
`/api/whoami`, and its body goes only after. A hub answers it on whatever it
answers, let in or refused, with `X-Orch2-Local-Proof`, an HMAC under the
token of the nonce and the address the request reached, host and port
(`_local_proof`, `_proofs_for`; the HMAC is `_hmac_proof`, which a
`--detach` launch's proof shares under a label of its own). The splash a
starting hub serves holds no token and proves nothing: a launch takes it
for no hub (`HubNotProved` with no `whoami`), as it took its 503 before.
The launch, reading the token afresh (a hub may have made it since),
checks the proof against `127.0.0.1` and the port it asked (`_challenge`,
`_proved_token`). Proved, a GET's answer is the answer, and a POST goes
after it with no token; only a request the hub refused (`_a_hub_refused`:
`off`) goes again with the token in `X-Orch2-Local-Token` (Opus review: it
went with every POST, and to a hub that failed otherwise -- an error of
its own, which is now raised as it came). Not proved, nothing more is
sent: `HubNotProved`. **What follows the proof goes on the proof's own
connection** (`_LocalConnection`: `http.client`, HTTP/1.1 kept alive):
the POST's body, and under `off` the request with the token, so that it
reaches only the process that proved itself in answering the challenge. A
hub that exits between the two, its port taken at once by another
program, takes the connection with it, and nothing follows (until
2026-12-18 each went on a connection of its own, which that program would
have got -- resolved-issues.md, "The local token is a bearer secret"). A
connection is never opened again. One the listener said it would close
after its answer (`Connection: close`, which has `http.client` let it go
and open another for the next request) refuses the request
(`ConnectionNotKept`): a server that keeps none open cannot be sent one,
and a launch stops saying so (`_not_kept_message`), a peer's question is
logged as a warning. One dropped -- a hub exiting or restarting -- fails
the request as any failure does, as does an answer that never comes after
the request went (fourth Opus review: such a request may have been
delivered, and was said to have been sent nowhere): a launch goes on as
for a hub that could not open its session (main then finds the port held,
by a restart's replacement, and joins it once it answers), a probe asks
again from the challenge, on a connection of its own, and a peer's
question is the usual noise. The hub keeps it: uvicorn keeps an
HTTP/1.1 connection, a refusal of the middleware's included, and the
middleware asks for no close. The address is in the proof so that whoever holds the one a
launch asked cannot pass on the proof of a hub elsewhere: another port, or
the real hub at its LAN address (second review). For the same reason
`_LocalConnection` follows no redirect: one is answered as urllib answers
any status but 2xx, with an `HTTPError`. A challenge that is not of that form
gets no proof, and no error. The middleware does not log a refusal that
carried a challenge it answered: launches and peers send one every time.

What answers but proves nothing is told apart by what it answers
(`_what_answered`, HubNotProved's `whoami`): a refusal of the middleware's
(`_a_hub_refused`), or a `/api/whoami` naming orchestrator2, answers as a
hub does. One of another path namespace (`_of_another_namespace`: a WSL
launch reaching the Windows hub, whose token is another home's) is no hub
to join, and the launch starts its own, as before (Opus review): `_probe_hub`
answers `OTHER_NAMESPACE` for it -- a third answer beside a hub's whoami and
None (no hub yet), false like None -- and `main`, which otherwise asks again
and again for up to `_JOIN_WAIT` (30 s) while the port is held, asks no more,
having said it once (second Opus review: it said it every time; third: a
module-wide set of such ports had done that, kept across launches and
tests). A hub of another namespace that leaves inside that half-minute,
the user's own taking its port, is not waited for: the launch has started
on a port of its own. Any other
-- a hub of the user's started by older code or before the token file was
last replaced, or another user's hub or program -- stops the launch, saying so and how to
run beside it (`LaunchRefused`, `_unproved_hub_message`): falling back to a
hub of its own would leave the user two. Anything
else -- a starting hub's splash (503), another web server -- is no hub, and
the launch serves the session from a hub of its own on another port, as the
README has said of a busy port since 2026-04-28 (when the old
`_try_shutdown_old_server` stopped being called) -- or, since 2026-12-18,
refuses to start where moving would strand whoever reaches the hub by its
port (§4, "A busy port"); a `--detach` launch does so itself, and hands its
child the port it bound (§10a). A peer that proves
nothing is one the lobby could not ask: its sessions' cards show the hollow
"unknown" ring.

**The port is the hub's alone.** `_bind_port` sets `SO_EXCLUSIVEADDRUSE` on
Windows (since 2026-07-19), which refuses a bind of `127.0.0.1:<port>` beside
the hub's `0.0.0.0:<port>`, by any user: without it Windows allows one
(checked 2026-12-17, with and without `SO_REUSEADDR` on either socket), and
connections to `127.0.0.1` go to the more specific socket. Linux refuses one
beside a listening wildcard socket to another user -- but lets any
`SO_REUSEADDR` socket bind beside one that does not listen yet, so
`_bind_port` and `_bind_loopback_v6` listen at once, and what arrives before
the hub serves waits in the backlog (Fable review: a launch listened only
once its splash, or its `--detach` child, was about to serve); where a
system allows a bind beside a listening one
(BSD's `SO_REUSEADDR`), the proof above is what keeps a launch's secrets
from it. An entry of 2026-12-17 (resolved-issues.md, "A launch takes
whatever answers on the hub's port for its hub") said `_bind_port` set no
`SO_EXCLUSIVEADDRUSE`; it did. The hub serves IPv4, and a browser opening
`localhost` tries `::1` first, where another program could listen in the
hub's place and be sent its cookies (Fable review): so the hub also binds
`[::1]:<port>` for its own use (`_bind_loopback_v6`: `IPV6_V6ONLY`,
exclusive on Windows; a restart hands it over with the IPv4 one, or the
replacement binds it as it binds that), serves it from the splash on (`_serve_splash_until`'s *more*, served
with `select`) and hands it to uvicorn beside the IPv4 socket. Where IPv6
is not to be had it does without; one another program holds already is
said at startup, as a `SECURITY:` warning naming `127.0.0.1:<port>` to use
instead, and the browser the hub opens itself goes there (Opus review). So
does every browser a launch opens at it (`_browser_host`, set with the
sockets the hub is to serve, before the splash, by `_the_ports_sockets`,
which `main`, a restart's replacement and a `--detach` launch all make them
with, from the IPv4 socket each has: `localhost` only when the hub holds `[::1]` itself,
else `127.0.0.1` -- another program may hold `[::1]`, or take it where the
hub found none it could bind (fourth Opus review); third Opus review: a
launch that joined the hub still opened `localhost`, the commonest launch
of all). The hub says it in its `/api/whoami`
(`browser_host`), which a joining launch has from `_probe_hub` once the hub
proved itself, and to the `--detach` launch that started it beside its
launch proof (`X-Orch2-Browser-Host`, `_launch_headers`, below); a launch
opens `localhost` only when told to, else `127.0.0.1`, which the hub
always serves (`_browser_host_in`): a hub that says nothing predates it. The
proofs answer only this machine's own requests, from
loopback with no forwarding header (`_proofs_for`; Fable review): every
challenger is on this machine, and to an outside one a proof would only
make its refusal one the log keeps quiet about.

**A restart never changes the port, and never lets it go.** Asked
2026-12-18: a hub on another port is useless to whoever reaches it from
elsewhere -- they cannot see the new port, and it is in neither the
router's port forward nor the firewall's exception -- so a restart done
over the internet could strand the user. ⟳ Restart (`api_restart`, the one
in-place restart; `_restart_in_place`) ends with the replacement serving
the same port, or is called off with the old hub serving it still.

*What is handed.* The old hub hands its replacement the hub's listening
sockets, the port's and `[::1]`'s (`_listening`, which `main` and
`_serve_with_uvicorn` set as it serves), and its end of a control channel,
a connected socket pair (`_Control`: a JSON object a line), through
`_inherit_sockets`: inherited by their handles
alone on Windows (`STARTUPINFO.lpAttributeList["handle_list"]`, so no
other handle goes with them) or their descriptors on POSIX (`pass_fds`),
and named in `ORCH2_HANDED_SOCKETS` (`sockets`, `control`, the old hub's
pid and start time), which the replacement takes out of its environment
first thing (`main`); and a key of its own in `ORCH2_LAUNCH_KEY`, which it
proves it holds once it serves, as a `--detach` child does (§10a; a
replacement holding it is no `--detach` child: `detach_child` is the key
without `Config.take_over`). Only the processes they are for take what they
were handed (`main`'s `handed_to_me`: the replacement's flag, the
child's launch key); a launch that a variable left in its environment
names sockets for binds its port as ever. **Sockets that cannot be handed
over call the restart off**, the old hub serving on: none to hand, not
made inheritable, or a spawn that refuses them in its handle list. A
replacement started without them would bind the port itself, leaving it
unguarded between the old hub's letting go and its bind (below, "No
fallback").

*The replacement's flag* is `--take-over` (`_replacement_launch`), which
this code takes as `--wait-port`, the flag hubs of before 2026-12-18 start
their replacements with (both `Config.take_over`). Code of before does
not know `--take-over`: a restart into it -- checked out to bisect, say --
stops at once on an unknown flag (its `launch-error.log` says so), and is
called off, the old hub serving on. Started with `--wait-port`, such code
took no part in the hand-over: it waited 20 s for the old hub to exit,
which never came, then served on a port of its own and ran the sessions'
restores -- loops, limit resumes, the text store's cleaning -- beside the
old hub's, until stopped at `_RESTART_READY_WAIT`, two minutes on (Opus
review). The cost: a restart into code of 2026-12-18 before this flag,
which would have taken part, is called off too.

*The hand-over* (the comment above `_RESTART_READY_WAIT` in `server.py`
draws it):

1. The replacement (`Config.take_over` with a `control` handed: `_TakeOver`,
   made in `main` as soon as the command line is read) starts up as any
   hub does -- the pre-flight, the session search, the imports, the app
   built, uvicorn's config, the lifespan's startup -- accepting nothing:
   no splash, and the sockets handed only checked
   (`_take_handed_sockets(now=False)`, which wraps and checks every one,
   and when any fails closes every one listening on the port and raises:
   sockets handed that are not the port's, or none, stop the replacement through
   `_stop_launch`, calling the restart off, rather than have it bind the
   port in a gap of its own). At the end of its lifespan's startup, its
   bridge built (`_bridge_ready`: `_deferred_bridge_startup` imports
   sdk_bridge, the heaviest part of a start, on the event loop, and run
   once the old hub had stopped accepting it would keep this one from
   accepting, against `_RESTART_SERVE_WAIT`; Fable review), it says it is
   ready (`_TakeOver.take`, in a thread). A bridge that could not be built
   -- sdk_bridge failing to import, a syntax error there, which
   `_deferred_bridge_startup` catches and logs (`_bridge_failed`) -- or was
   built and could not start (`bridge.start()` raising, which it catches
   the same way) runs no session: the lifespan says it failed, with why,
   and raises, so the old hub, whose bridge runs them, serves on (Opus
   review of `d6364fe..e2e3bbc`: it took the port, and the old hub exited;
   the bridge built and not started, Fable review of `e2e3bbc..5c68577`). Its old
   hub gone before it could even say so (a send that fails, as on POSIX's
   socketpair) is taken for gone without saying go, below.
2. The old hub, serving all the while (up to `_RESTART_READY_WAIT`, 120 s:
   the replacement may start slowly on a busy machine; the lobby says the
   old one serves meanwhile), first asks again what it would start the
   replacement with (`_replacement_launch`, the part of `api_restart` that
   makes the command line and environment, from a copy of the environment
   taken when asked): serving on, its own session, the name and labels it
   goes by, or the sessions' API keys may have changed -- a new
   conversation's first prompt gives it its id, `/clear` or `/resume` swaps
   it, a launch opens a session with a key of its own -- and a replacement
   started for what it no longer has would open the wrong session, or run
   one without its key. Anything different calls the restart off, saying
   to restart again (Fable review). The keys go as JSON with sorted keys:
   in their insertion order, a keyed session closing -- its key moving
   among the ones remembered -- read as a change (reviews of
   `d6364fe..e2e3bbc`). `_restart_in_place` is given the maker itself
   (`launch`), and makes what it starts and what it compares with by two
   calls, so that the key and the sockets it adds to the one are not in
   the other. Then it stops accepting (`_stop_accepting`): it
   closes uvicorn's asyncio servers (asyncio's always: `_serve_with_uvicorn`
   gives uvicorn `loop="asyncio"`, since uvloop's servers, which uvicorn
   takes wherever uvloop is installed -- `uvicorn[standard]`, which
   `fastapi[standard]` brings -- have no protocol factory to accept again
   with, and every restart there was called off; Opus review), keeping a `dup` of each socket, so
   that the port is never let go, to accept on again; and
   closes its idle HTTP connections (and the busy ones once answered:
   uvicorn's protocol `shutdown`), so that a browser's next request goes
   to the replacement; its WebSockets stay until it leaves. One process
   accepts at a time: two accepting on one socket would split the
   connections, a tab's reconnect landing on the hub about to exit. It
   frees its copies of its own completion port (step 3), and says go.
3. The sockets are freed of the old hub's I/O completion port (Windows:
   the old hub's proactor tied each to its completion port, and while
   that stands the replacement's proactor fails every accept, WinError 87,
   checked 2026-12-18; `_let_go_of_completion_port` removes it with
   `NtSetInformationFile`, FileReplaceCompletionInformation and no port,
   Windows 8.1 and later, and checks it removed by a trial port only a
   free socket can take). An association stays bound until the old hub's
   loop has taken the completion of the accept it cancelled off its port
   (checked 2026-12-20: a bare poll of the port frees it, and 2.5 s
   without one does not). So the old hub frees them itself before it says
   go (`_free_kept_sockets`, each try after a turn of its loop, for up to
   3 s; off Windows at once, with nothing to free): the replacement's
   first try takes them, waiting on no other process. Until 2026-12-20
   the replacement freed them after go, trying for up to 3 s while the
   old hub's loop got round to it -- a bound on another process's loop,
   which a loop held up longer, on a busy machine, turned into a restart
   called off as "still bound to another process's completion port"
   (the Opus and Fable reviews of `5392c00..f009327`; the real-process
   test whose old hub's loop is held up from go reproduces it against
   that code). The replacement still tries for 3 s, for an old hub of
   before that, and for one gone without saying go. Go says nothing
   more (`{"go": true}`): a `freed` key, which cut the replacement to one
   try, changed nothing once the old hub had freed them -- the first try
   takes them either way -- and was dropped before it shipped (the Opus
   and Fable reviews of `f009327..e45abf5`).
   The lifespan yields, and uvicorn serves the list main handed it
   (`_TakeOver.prepare`'s). What
   arrived since the old hub stopped waits in the socket's backlog.
4. The old hub asks the port for the replacement's launch proof
   (`_Replacement.serves`, `_detached_child_serving`, up to
   `_RESTART_SERVE_WAIT`, 20 s): this hub accepts nothing there now, so
   what answers proving it holds the key is the replacement, accepting on
   the port for real. It answers the tab that asked `ok`, and leaves
   (`_leave_for_the_replacement`): tells its tabs (`server_restart`),
   stops every session's CLI keeping its loops (`hub_exiting=True`), and
   exits, within `_RESTART_EXIT_DEADLINE` (30 s, a timer thread) whatever
   the CLIs do.
5. The replacement starts no CLI, and restores nothing the old hub kept
   for its next start -- scheduled loops, usage-limit resumes, a moved
   session's deletion cut short, the text store's cleaning, any session's
   queue -- until the old hub has exited (`_previous_hub_gone`, an event
   its lifespan makes on its own loop, set by `_the_old_hub_left`, which a
   thread calls on the loop once `_await_old_hub` sees the old hub gone:
   on POSIX until this process's parent is no longer it, whatever the
   clock; on Windows by `psutil`, a pid whose start time is another's
   having gone; or after `_OLD_HUB_EXIT_WAIT` all the same). Every bridge
   waits in `connect` (`SDKBridge.before_connect`, `_the_old_hub_gone`),
   the restores in `_after_the_old_hub`: the old hub's CLIs may be on the
   same sessions until it has stopped them, and a tab that reaches the
   replacement meanwhile sees "connecting". A session whose CLI the old
   hub is still stopping is not held elsewhere (`_held_by_another`, which
   `_held_elsewhere` and `_why_not_resumable` ask: a holder whose hub is
   the old one, while it has not gone): opened from the lobby, `/resume`
   or the picker, it waits with the rest, where it was refused as open in
   another process -- "go there", to a hub on this very port (Opus
   review); and the lobby lists it with the recent sessions, not as
   running in another window at this very port (`_the_old_hubs`, which
   filters the scan, `_session_list_payload`; Opus review of
   `d6364fe..e2e3bbc`). **A session's queue**
   (`_attach_queue_persistence`, the primary's in the lifespan and any a
   tab opens meanwhile) is neither read nor wired before then: the old hub
   serves the session until it goes -- its turn may end and send the next
   prompt, a tab may queue another -- and writes the same file, so a queue
   read early sent a prompt twice, or lost one queued later, and its saves
   overwrote the old hub's (Fable review). The attach is kept
   (`_queues_after_the_old_hub`) and made by `_the_old_hub_left`, which
   sets the event first and restores after, both before anything that
   waited resumes -- a bridge's connect ends by sending what its queue
   holds; what was queued in the replacement meanwhile goes after what the
   old hub left, and the merged queue is saved. A State attached again
   meanwhile keeps its last attach alone, as wiring it would have: a
   picker's replacement attaches its State in the lifespan, nothing picked,
   and again once a session is picked, and both, restored by the id the
   State had by then, sent every prompt twice (reviews of
   `d6364fe..e2e3bbc`).

*Called off.* The replacement exits, says it cannot (`failed`: whatever
stops its start goes through `_stop_launch`, which tells the old hub --
sockets handed that are not the port's among them; a completion port it
cannot free is said as it failed -- once it has written its record to
`launch-error.log` and the `--log-file` (`_record_launch_failure`), where
the answer sends the user, as the old hub stops it as soon as it is told;
and in no dialog, the tab being told; Opus review -- `_TakeOver.failed`
writes the record itself, so that what stops it once told go, in `take`,
is recorded too: Opus review of `d6364fe..e2e3bbc`), or neither says it is
ready nor proves it serves in time: the old hub stops it by its pid
(`Popen.kill`, and waits for it to be gone, so that it neither holds the
port nor accepts on it), accepts again if it had stopped (`_accept_again`:
the copies it kept, freed of whatever completion port the replacement
tied them to), and answers the tab that asked
with why (`_restart_called_off`: "Restart called off: <why>. This server
goes on serving port N.", with where the new server's own record is),
which every lobby is told (*Every lobby is told*, below); the
log has it too. Where the new server's record cannot say more -- a hub
changed while it started -- the answer does not send the user there
(`_CalledOff.logged`). What a replacement says comes before its exit
(`_Replacement._heard`): its exit, asked before a look, counts only if
that look then finds nothing, so one that says why and stops is reported
saying it -- even when it stops just after a look of the hub's found
nothing, where the exit, asked after that look, used to win (Fable
review of `5392c00..f009327`) -- and once seen gone it is heard out, the
look waiting up to 2 s for the rest of what it said or for the channel's
end, which its exit brings. Each wait, for the ready and for the proof,
is over only once a look begun after it has found nothing (`_tries`,
below): the old hub may be held up past it, its loop or its thread late
on a busy machine, having last looked in time. So a ready or a proof the
replacement gave by then is taken, and a failure it said is the answer,
not the wait; for the proof, so is a failure said during that last look.
Each look reads all the replacement has said by then: one read, which
takes what has come up to the 64 KiB no hub of ours says unread
(`_Control.receive`), and every line in it (`_Control.buffered`), so a
ready or a failure behind other lines -- a later version's -- is read in
the same look, the last one too (it read one line a look, and the answer
waited unread behind another; the Opus and Fable reviews of
`f009327..e45abf5`). A read is a look, so a replacement that keeps
saying other things is waited on no longer (the version of f9852f8
waited on it without end; Opus and Fable reviews).
Before f9852f8 the wait ended on the clock alone: GIL-starved, a `failed`
said 0.6 s into a 1 s wait lay unread when the hub called the restart off
as "did not prove it serves port N within 1 s" (the stress sweep,
resolved-issues.md), and a replacement that began to serve after the
hub's last look but within the wait was stopped.

*Every wait is over only once a try begun after it has found nothing*
(`_tries`, which yields the seconds left before each try, and 0.0 for the
last, one begun once the wait is over, and sleeps a thread's pause
between tries, on the module's one clock, never after the last; a
coroutine pauses on its event loop): the old hub's for the ready and
the proof, the freeing of the sockets on both sides, a replacement's for
its old hub to exit (POSIX; on Windows the system waits) and for the port
and `[::1]` of a hub of before, a launch's for a port held (§4, "A busy
port") and a `--detach` launch's for its child (§10a). Each used to read
the clock after a try and give up, so whoever was held up between a try
begun in time and that reading gave up on what had come meanwhile -- a
port let go, a child serving -- which on the user's machine, often loaded
by other work, is no rarity (the reviews of `5392c00..f009327`; a test
for each, its try moving a made-up clock past the wait). Waits of minutes
that end in a notice keep their shape -- a sign-in watched, an MCP
server's sign-in, a moved session's copy starting -- as being late there
misjudges only what came in those last moments, and costs a notice.
Whatever else is raised in the hand-over calls it off the same way,
logged: no trigger is known, but the old hub neither accepting nor
leaving would leave nobody to accept on the port (Fable review). Such a
failure is the old hub's own, and the answer sends the user to no new
server's record (Opus review of `d6364fe..e2e3bbc`). A
second restart asked while one is under way is refused (`_restart_lock`).
One asked of a replacement whose own old hub has not yet gone waits for
it (`_the_old_hub_gone`, in `api_restart`, before the launch is made),
then goes ahead: the next replacement waits only for the hub that started
it (`handed["from"]`), and would start its CLIs on sessions the hub
before that still runs (Opus review).

*The tab that asked* gets the answer only at the end, which can be two
minutes away and more; a request lost before then -- a connection
dropped, a phone that suspended the tab -- or a proxy that gave up
waiting (502, 504, Cloudflare's 524) is said as such: no answer came, so
the tab cannot tell how it went; one that goes through tells every tab
(`server_restart`), which then reloads, and one called off leaves the old
hub serving, every lobby saying why (below; a hub of before: its log
alone). It used to be read as done, and the
"restarting..." page's poll, which the old hub answers at once, reloaded
the tab onto it mid-restart (Fable review).

*Every lobby is told.* Until 2026-12-18 why a restart was called off
reached only the tab whose request got the answer, and the log: a tab
whose request was lost, and every other tab -- a second user, the same
user on a phone -- never heard, nor that one was under way. The hub that
serves on is the one that knows, so it keeps the notice of its last
restart in memory (`_restart_notice`: `id`, `state`, `at`, `message`,
`detail`, and for the session tabs' hint below, `since`, when by the event
loop's clock, and `lasting`; `_new_restart_notice` makes one, replacing the
one before) and every `session_list` carries it (`restart`,
`_restart_notice_payload`: its `_RESTART_NOTICE_SENT` fields, `since` and
`lasting` not among them, and `when`, the time of day by the hub's clock, worded as it is
sent -- `state.fmt_reset_time`, so one of yesterday says its date -- as
a halt's age is): pushed to every lobby when it changes
(`_tell_tabs_of_restart`, by the session list's own push, whose failure
is logged and stops nothing), and so in the first list of every lobby
that opens or reconnects after, the quick landing one included. It is
read as the payload is made, after the scans it waits on: a tick's list
begun before a change and sent after the change's own push would put the
old notice back in every lobby for two seconds. Each `message` and
`detail` is cut to `_RESTART_NOTICE_CHARS` (1000): the list goes to
every lobby every two seconds, and a replacement's reason is its
`_stop_launch` message, of any length.
- **Under way** (`starting`, `_RESTART_STARTING`): `api_restart` sets it
  once it holds `_restart_lock`, before it waits for its own old hub or
  starts the replacement, and pushes it -- why a second restart is
  refused. A restart that goes through leaves it so until the hub leaves:
  its tabs reload (`server_restart`) onto the new one. One refused inside
  the lock (the hub exiting) or one that raised puts back the notice of
  before it -- a request cancelled as it pushes included, the push being
  inside the `try`: left under way, the notice could be neither dismissed
  nor ended.
- **Called off** (`called_off`): `_restart_called_off` sets it, the answer's
  `error` and `detail` as its message and detail, and the answer carries
  it (`restart`), as lobbies are sent it; `api_restart` pushes it. It stays
  until a lobby dismisses it (`dismiss_restart_notice {id}`,
  `_dismiss_restart_notice`, which clears it and pushes, so every lobby
  drops it) or the next restart replaces it. A dismissal naming another
  notice -- a newer one given since the lobby drew it -- leaves the newer
  one, and one under way cannot be dismissed: it ends by itself.
- **Restarted** (`restarted`): a replacement, once it has taken the port
  (lifespan, after `_TakeOver.take`), says it is the new server
  (`_say_restarted`), so that the old hub's tabs, reloaded onto it, see
  the restart happened; for `_RESTARTED_NOTICE_SECS` (60 s) by the event
  loop's clock (`call_later`, which drops it unless a newer notice has
  replaced it: by the wall clock, a clock put back kept it that much
  longer; Opus review of `d6364fe..e2e3bbc`), and dismissable. Its time up,
  it is marked so (`expired`), and a second restart refused or failing
  after that -- which gives back the notice it found -- gives back none
  rather than one that nothing would take down again (Opus and Fable
  reviews of `e2e3bbc..5c68577`). The old hub's notices are not handed
  over.

The page (`lobby.js`, `_reflectRestart`) draws it in a band of its own
above the session lists (`lobby-restart-notice`, beside the stale-code,
halt and connection bands; amber called off, the accent otherwise),
updated in place so that a click on its Dismiss is not lost, with
Dismiss withheld while one is under way. Under way, Restart is disabled
and reads "Restarting…" in every lobby. The tab that asked draws its own
restart as under way at once (`_restartAsked`), the hub's push being on
its way, and called off, the notice its answer carries, saying nothing in
its notice bar: the band says both, as in every other lobby. (Asked
before the hub's first list, the tab cannot tell the hub keeps a notice
and says "Starting..." in its bar, as for a hub of before; an answer that
carries the notice empties the bar: reviews of `d6364fe..e2e3bbc`.) A refusal
(`Not restarted: …`), an error status, or a lost answer is still said in
the tab's notice bar (`_say`, which only says, unlike `showNotice`, whose
other effects are for a tab that lost its session: it renamed a tab still
on its session `orch2-lobby`; Fable review), the lost answer saying that
the reason comes "here". **A hub of before** sends no `restart`: the page
(`_restartNotice` undefined, as `_restartNoticeFrom` reads a missing key)
draws no band, sends no dismissal -- such a hub would answer the type in
the chat -- and says its own restart in its notice bar as before; a
`session_list` without the key drops the band, as when such a hub has
taken over. A notice it cannot read is none. Pinned by
`tests/test_restart_notice.py` and `tests/lobby_restart_notice.test.js`;
mutation targets `restart-notice` and `restart-notice-lobby`.

*And every session tab.* A turn running when the replacement takes over
is cut off, and Restart lives in the lobby: until 2026-12-18 a session tab
said nothing of a restart under way (asked for that day). Now every tab is
told the notice as a short hint (`_restart_hint`: `state` and `text`, cut
to `_RESTART_HINT_CHARS`, 200, a line or two), in a message of its own,
`restart_hint {hint}`, None for nothing to say: sent as a tab attaches
(`_send_initial_state`) or resumes (`_resume_ws`), after the session's
status snapshot, and to every tab (the hub-wide `broadcast`, one encoding
for all) whenever it changes (`_tell_session_tabs_of_restart`, which sends
nothing when the hint is the one last sent, `_restart_hint_told`, and
records it once `broadcast` has queued it for every tab, so the ticker
sends again a push whose `broadcast` raised; a tab's own send fails later,
in its channel's writer, which `broadcast` does not see, and only on a
socket that is closing, whose tab is sent the hint as its next one
attaches or resumes).
A change of the notice is pushed at once (`_tell_tabs_of_restart`: the
tabs' hint first, then the lobbies' session list, whose scans can take
seconds; a failure of either is logged and stops neither the other nor the
restart), and the ticker tells the tabs each pass, which is what ends a
hint called off. It was a key of the status snapshot at first (`restart`),
and a review (Opus `xhigh`, of `851f4ed..a38abe3`) found what that cost: a
slow tab's queue keeps one `status_update`, the newest (§5), and the
bridge and the hub send them in many shapes without the key, so the
snapshot that carried the hint could be replaced by one that did not, and
the ticker, its signature matched, sent nothing more for up to 30 s; the
page then dropped the hint on every `attached`, for a hub of before, which
a session switched in place could run after the next session's snapshot
had been moved ahead of it (§5's in-place coalescing); and each push built
and encoded every session's snapshot, tabs or none.
- Under way: "Restarting the server… a turn started now may be cut off
  when the new one takes over." (`_RESTART_HINT_STARTING`), until the tab
  reloads onto the new server or the restart is called off.
- Called off: its message, why, for `_RESTART_HINT_SECS` (60 s) by the
  event loop's clock (`since`; the ticker's next pass drops it), or until a
  lobby dismisses the notice (pushed) or a new restart replaces it:
  briefly, as the lobbies' band says it all until dismissed. A restart
  refused that gives back the notice of before gives the tabs back its
  hint, if its minute is not up.
- Called off, and this hub could not accept on its port again (`_accept_again`'s
  trouble): the notice is `lasting`, and its hint stays until a lobby
  dismisses it, the hub being no better a minute later. Nothing new
  reaches the hub then, only its open sockets: no page load -- a desktop's
  ☰ Sessions, which opens `/?lobby=1` -- and no request -- Shut down
  server, Restart -- each a new connection left waiting in the port's
  backlog (checked in headless Chromium, 2026-12-19: a page load and a
  POST to a port nobody accepts on are never answered). An open lobby, or
  a phone's in-page one, still shows the notice and can dismiss it, over
  its socket. So its message says what to do first, outside every page
  ("end process <pid> (or Ctrl+C in its console) and start it again",
  `os.getpid()`), so that the hint, cut short, still says it whole; then
  why the hub could not accept, the socket's error; and last why the
  restart was called off, which may be the replacement's own words of any
  length, so that the notice, cut to `_RESTART_NOTICE_CHARS`, still says
  why it could not accept. Until the Opus review of `a38abe3..2e70d61` it
  said "stop it (Shut down server)", which cannot reach such a hub, and
  put the socket's error last, where a long reason cut it off.
- The new server's "Restarted" is none: the old hub's tabs reloaded onto
  it have nothing to be warned of.

The page (`status.js`, `restart`; `app.js`, `restart_hint`) shows it on a
line of its own above the status bar (`#restart-hint`; the status bar
scrolls sideways on a phone and would hide it), in the band's colours, and,
called off, says in words that the whole notice is in ☰ Sessions (a phone
shows no tooltip). The hint is the hub's, the same for every session: a
session switched in place keeps it. It goes with the socket it came on --
`_connect` drops it, as it drops what the hub hears, so **a hub of before**,
which never sends one, shows none, nor leaves one standing when it takes
over without a reload -- and with a hub gone (`_stopReconnecting`: shut
down, refusing the page, given up on), after which, as for `status_update`,
nothing more of it is heard until `/connect`. An old page ignores the type
(chat.js warns of it in the console). A hint it cannot read is none. Pinned
by `tests/test_restart_hint.py` and `tests/session_restart_hint.test.js`;
mutation targets `restart-hint`, `restart-hint-channel`,
`restart-hint-status` and `restart-hint-app`.

*A hub shut down meanwhile.* A replacement reads any end of its old hub
before go as a crash and takes the port, so that a hub that dies
mid-restart is replaced. A deliberate exit is no crash: Shut down server
(`api_shutdown`), auto-shutdown (`_shutdown_after_grace`) and an exit
signal (uvicorn's `handle_exit`, which `_serve_with_uvicorn` wraps:
`_stop_the_restart_on_exit_signal`; uvicorn's own graceful shutdown waits
for the restart's request, which would let the hand-over finish) each
stop the replacement still being handed the port (`_handing_over_to`), by
its pid, there and then (`_stop_the_restart_with_the_hub`), and the
restart is called off without accepting again (`_exiting`); one asked of
a hub already exiting is refused. Until then the hub the user shut down
came back as its replacement (Fable review). The Opus review of
`d6364fe..e2e3bbc` found three ways round it, closed: an exit signal
handled while the replacement's process is being started finds none to
stop, so `_restart_in_place`, once it holds it, calls the restart off
before it waits for it if the hub is exiting by then, which stops it; one
handled while a restart called off frees the
sockets it kept would have `_accept_again` add a server after uvicorn's
shutdown had closed those it had, so it closes what it made and serves
nothing then; and an auto-shutdown, once it begins, is no longer called
off by a tab that connects while the sessions stop (`_shutdown_after_grace`
lets go of `_shutdown_timer`, which `_cancel_shutdown_timer` cancels):
cancelled, it left a hub with its sessions stopped and `_exiting` set,
refusing every restart as shutting down. The starved sweep (§10) found a
fourth. The replacement may have sent an answer before it was stopped,
and the hub reads it all the same. So `_restart_in_place` checks
`_exiting` after each await of one (its `ready`, and its proof that it
serves) before it acts on it. Until 2026-12-20 it did not. A `ready` on
its way had the hub, which was shutting down, stop accepting and say go
to the process it had stopped. A proof on its way had it answer
"restarting" and leave for the dead replacement. Its tabs were then told
`server_restart`, and waited for a new server that never comes. A kill
from outside -- Task Manager, the console window closed -- cannot be told
from a crash, and is taken over.

Only an exit signal can come between a check and what follows it. CPython
runs its handler in the event loop's thread wherever that thread next
looks for one (at calls, backward jumps and a coroutine's resuming, among
others): between two lines of the restart, not only at an await, where
Shut down server and the auto-shutdown run. Handled after the check that
follows `ready`, it stops the replacement, and the hub may still stop
accepting and say go to it before the restart is called off: harmless, as
uvicorn's shutdown stops accepting anyway. After the proof, the hub lets
go of `_handing_over_to` before its last check, not after, so wherever
the handler runs the outcome is consistent. Run before the letting go, it
stops the replacement, and the check sees `_exiting` and calls the
restart off. Run after, it finds no replacement to stop: if the check is
still to come, it calls the restart off, which stops the replacement;
if not, the replacement serves on as the new hub. Until the Opus and
Fable reviews of `5ebbb13..e2a9d6f` the check came first, and a signal
handled between it and the letting go stopped a replacement that the hub
then left for.
`test_an_exit_signal_handled_anywhere_in_a_restart_calls_it_off_or_lets_it_be`
runs the handler at each line of `_restart_in_place` in turn
(`sys.monitoring` line events), and requires one of three outcomes:
refused, called off with the replacement stopped, or through with it
untouched. `test_a_hub_shut_down_during_a_restart_takes_its_replacement_with_it`
runs each of the three shutdowns at four moments, before and after each
answer of the replacement's; Shut down server and the auto-shutdown run
as tasks of their own there, as in the hub, and each step they take after
stopping the restart must find the replacement stopped already.

*The windows left.* Handed the sockets, none: from the old hub's stop to
the replacement's first accept nobody accepts, but nothing is refused --
what arrives waits in the backlog, and the replacement has done all its
startup before the stop, so the wait is the hand-off itself. On Windows a
connection whose accept completed in the very turn of the old hub's loop
that stopped accepting is dropped with the cancel (asyncio closes the
socket it accepted into): at most one per socket, a moment wide, and a
tab's reconnect tries again. Nothing ever moves to another port:
`_bind_port` binds the port asked or raises (§4, "A busy port"). The
asking again of step 2 leaves a moment: what changes
between it and the old hub's telling its tabs, a moment later, is not
caught.

*No fallback.* Until the Opus review of 2026-12-18 a restart whose sockets
could not be handed over started its replacement with the control channel
alone, let the port go once it was ready, and had it bind the port itself
-- and bound it again if the replacement did not serve. That fallback is
gone. Nothing known makes a hand-over fail in a serving hub (`_listening`
holds its sockets from its first accept on, and a spawn refuses a handle
list only for a handle that is not inheritable, which `_inherit_sockets`
makes each); where one did, the fallback opened the very gap the
hand-over closes; and the old hub keeps its accepted connections
throughout -- its tabs' WebSockets, the restart's own request -- while
Microsoft documents `SO_EXCLUSIVEADDRUSE` as refusing a new bind of a
port while a connection accepted on it is active. Windows 11, build 26300,
does not refuse it (checked 2026-12-18), but a Windows that did would have
failed the replacement's bind and then the old hub's own, leaving a hub
nothing new could reach: the stranding the hand-over is there to prevent.
A restart called off leaves the old hub serving the port; the user can
shut it down and launch it again. (The two-process tests' old hub still
holds such a connection throughout, as a hub does.)

*A replacement of a hub of before.* A hub started by code of before
2026-12-18 hands the sockets with no control channel, waits ~3 s and
exits, whatever the replacement does. The replacement (`--wait-port`
without `control`, `_TakeOver` not made) takes them as before: waits up to
20 s for the old hub to exit (`_take_handed_sockets(now=True)`), frees
them of its completion port, and serves them, the splash first; failing
that, binds the port, waiting 20 s, and if it is still held stops, saying
what holds it -- never another port. So the first restart onto this code
works as the last one of the old code did.

The replacement holds the same secrets as before: it reads the token and
the sign-in key from their files, and is handed the access settings and
the sessions' API keys in its environment (`_hand_access_over`,
`HANDOVER_KEYS_ENV`), which it empties, and the password off its command
line (§9, "The password: best in a file"); what is new is the control
channel and the launch key, which it takes out of its environment first
thing, so nothing it starts inherits it, and the control socket is made
not inheritable as it is taken. (Until 2026-12-18 the old hub exited ~3 s
after starting the replacement, whatever became of it: a replacement that
failed after that left no hub, and one that could not take the sockets
bound the port again and, held, took a port the system picked, which
nobody knew; before that day the port was free between the two --
resolved-issues.md.) Tests: `tests/test_restart_handover.py` (two real
processes running the hand-over's own code: a restart that works, a
probe binding the port throughout, from a thread of its own so that no
connect of the test's blinds it -- a free port counted only before the
test lets the old hub of a called-off restart go, and while it is still
there a quarter-second later, as its own exit is no gap; one whose
replacement never serves,
one that cannot start, one whose old hub's loop is held up from go until
it serves (longer than the 3 s an old hub of before is given); a hub of
before's hand-over, and the control that
shows the probe sees a gap it does not time, a replacement letting the
port go 50 ms at a time on its own clock; and
the protocol's steps and their order with the replacement made up: a hub
changed meanwhile, shut down meanwhile by each of the three, an
unforeseen failure, a ready, a proof or a failure seen in a last look
begun once the wait was over (a made-up clock the test moves), a
replacement that keeps saying other things, one that says why and stops
just after a look, an answer said behind other lines read in the last
look, the sockets freed of the old hub's completion port before go and
taken by the first try (or, from a hub of before, waited for),
each of the replacement's own waits given a last try, the
queue restored once the old hub has gone, the
bridge built before ready, and one that could not be built; an exit
signal as the replacement starts, or as a restart called off would
accept again; an auto-shutdown a tab connects into; a picked session's
queue restored once; the old hub's sessions in the lobby),
`tests/lobby_restart.test.js`; mutation targets `restart-handover`,
`restart-handover-bridge`, `restart-lobby`.

What remains: a listener that takes the port before a hub's very first
start gets nothing from a launch, but a browser sent to that port talks
to it -- known-issues.md, "Before a hub's first start, a program on its
port is talked to by the browser".

**The hub's own requests go past any proxy** (`_LocalConnection`:
`http.client` asks none; review): urllib sends even `127.0.0.1` to a proxy
the environment (`HTTP_PROXY`) or the Windows settings name (it bypasses only
`<local>` names without a dot), and with it the launch's API key and the
token -- and a local proxy that adds `Via` would make the launch an outside
one. Every request of the hub's to a hub -- a launch's, a peer's question,
a `--detach` launch's of its child -- goes on a `_local_connection`, which
the suite stands in with a refusing one for every test (conftest
`_no_real_hub`), so no test can reach the developer's own hub; `hubkit`'s
stand-ins number their connections, so a test can see what went on which.

A launch that a hub refuses -- one that proves nothing, above, or one that
proved itself and refused all the same -- is stopped, saying why
(`_probe_hub` raises `LaunchRefused`; `_hub_on`), rather than left to retry
for half a minute and then serve the session from a hub of its own on
another port. A refusal is the hub's when it says so: every refusal of the
middleware's carries `X-Orch2-Refused` (`_reject`; `_a_hub_refused`), with
no password in force or in a lockout as much as with the Basic challenge,
whatever its words (second review: it went by the words). A script calling
the HTTP API gives the password.

**Said where it is refused.** When a connection is an outside one though its
address is not (`_outside_because`), the page refused for want of a password
is told why first ("This connection counts as an outside one: it came
through a proxy (it carries X-Forwarded-For)", or that `--lan-trust`
leaves its address out), which is also a refused socket's close reason, short
enough for a close frame; the 401 body says it after "Authentication
required."; and the refusal log adds it to the reason. The startup says what
`loopback` and `off` mean, and `/status` gives a `lan_trust` line when it is
not `on`.

Tests: `tests/test_proxy_trust.py`; mutation targets `proxy-server`,
`proxy-config`, `proxy-commands`, `proxy-session`.

### The sign-in cookie: an HMAC under a key the account keeps

Until 2026-12-17 the cookie was `sha256("orch2-auth:" + password)`: unsalted,
never expiring, valid across restarts, and -- the hub serving plain HTTP --
one copy of it off the network could be cracked offline, outside the
throttle, for the password itself. Asked that day, the user chose a key kept
in a file over one made at each start, and no expiry: a device stays signed
in until the password changes or the key is replaced.

**The key** is 32 bytes from `secrets`, kept as hex in
`<hub account>/orchestrator2/sign-in-key` (`session.signin_key_path`; the
hub account's state directory, where its other files are). `_signin_key`
reads it, or makes it on first need, at `build_app`, and only for a hub that
takes a password. `_secret_in` does the reading and making: a file that holds
anything but 64 hex digits (or is not a regular file) is replaced, with a
warning, since it signs nobody in; one that can be neither read nor written
(its place taken by a folder, a read-only disk) gives this run a key of its
own, with a warning that a restart will sign browsers out. The key is never
logged. `_write_secret` writes a temporary file with `O_EXCL` and mode 0600,
then `os.link`s it into place, which fails rather than replaces if another
hub of the account made one meanwhile (the loser takes the winner's key), or
renames it over the old one for a replacement (`replace_retrying`, §3's
`file_replace.py`: a rename Windows refuses while another process holds the
file open is tried again for about a second, off the event loop; until
2026-12-18 the first refusal gave the run a key of its own, found by a suite
run): a reader finds a whole file or none. `/sign-out-all` runs on the event
loop, so its rename is tried once there, and a refusal is said ("the new key
could not be kept"), as before. Where hard links are not to be had (FAT, exFAT, some network shares) it is
made in place with `O_EXCL` instead (`_write_new`; review), where a hub
reading between the making and the writing finds it empty and replaces it,
signing out the other's browsers at its next start. On
POSIX a key file others can read or change is made 0600 again, with a warning
(`_keep_to_owner`); on Windows the file is in the user's profile, which other
users cannot read, and its ACL is not checked. A `--detach` child and a
⟳ Restart's replacement are handed the account (`child_env`), so they read the
same file and sign nobody out; a hub of another account has its own.

**The cookie** is `v1.` and the base64url of `HMAC-SHA256(key, "orch2 sign-in
v1\0" + SHA256(password))` (`replace_signin_key`). The HMAC covers the
password's hash, so a new password signs every browser out; under a key
nobody else has, the cookie says nothing of the password. It is compared in
constant time (`_secret_matches`). It carries no time and no device: the
server keeps no list of sign-ins, and every browser gets the same value. Its
name is `orch2_signin_<port>`, because browsers keep cookies by host: two
hubs reached at one host would overwrite each other's under one name. The
port is the one the browser asked for: `X-Forwarded-Host`'s, where a proxy
that rewrote `Host` puts the browser's (Apache's `ProxyPass`; second
review), else `Host`'s, which a forwarded port or a tunnel keeps (two
machines' hubs, both on 8420, reached as `home:8420` and `home:8421`, or
through `ssh -L 9001` and `9002`; review), else, with no port there (a
proxy's default port), the one the hub listens on (`scope["server"]`;
`cookie_name`). Attributes:

- `Max-Age` of 400 days, the most Chrome keeps one, and **renewed** on every
  HTTP request it signs in, so a browser in use never reaches the end of it.
  A cookie without one used to last only until the browser closed.
- `HttpOnly`; `Path=/`.
- `SameSite=Lax`, not `Strict`. Lax sends it when a link elsewhere (a chat
  message, another app) opens the hub, so a signed-in browser is not asked
  again; it is never sent on another site's subrequest, socket or POST,
  which is how anything is changed (a GET only loads a page). Strict would
  protect little more, since a browser sends the Basic credentials it
  remembers whatever site starts the navigation, and would ask for the
  password whenever another app opened the hub's address. The tabs and the
  lobby open each other on one origin, where either works. (What a link
  from another site may have the page do is limited for every browser,
  cookie or not: "Another site's page is refused", below.)
- `Secure` when the browser came over HTTPS (`_came_over_https`): the scheme,
  which uvicorn sets from `X-Forwarded-Proto` for a proxy it trusts, or what
  `X-Forwarded-Proto` or `Forwarded`'s first entry (the browser's own hop)
  says, from any proxy. A false claim gets its sender a `Secure` cookie its
  plain-HTTP browser does not keep, which costs nobody else.

**The old cookie**, `orch2_auth`, opens nothing, under its own name or the
new one. An HTTP response to any request that carries it, the LAN's too,
deletes it (`Max-Age=0`): it went with every request, unencrypted. Each
device signs in once more after the upgrade.

**Sign out everywhere: `/sign-out-all`** (`commands._cmd_sign_out_all`,
through `commands.sign_everyone_out`, which `build_app` sets, for the reason
`hub_external_access` is handed over). `_sign_everyone_out` makes a new key,
puts it in the running middleware (`replace_signin_key`) and in the file, and
closes the sockets browsers signed in to open (review: a lost phone's open
tab kept its socket, admitted before, for as long as it stayed open). The
middleware marks such a socket in its ASGI scope (`SIGNED_IN_SCOPE_KEY`), when
a cookie or the password let it in, with the generation of the key it came in
under (`signin_generation`, counted by `replace_signin_key`); a socket under
an older one is signed out (`_signed_out`). `_close_signed_in_sockets` closes
those of `_ws_clients`, and `websocket_endpoint` one that registers after
the command looked (second review: admitted just before, it was still on its
way). Each is closed with `WS_CLOSE_SIGN_IN`, so the page says to sign in
again, and its handler tears it down as any other -- but as a tab that left,
not one asleep (`_leaving_ws`), so its session's idle timer runs (second
review) -- and only once what is queued for it has gone (`_close_signed_out`:
a quarter of a second, then its channel drained): the tab that ran the
command is signed out too, and must see what it said first. A LAN socket,
which signed in to nothing, stays. What the hub cannot reach is a browser that remembers the
password itself -- Basic credentials, kept until the browser closes, or a
saved password -- which signs straight back in on its next page load; the
command says so, and that only a new password locks such a device out. If
the file cannot be written, the running hub has signed everyone out and says
that the old key comes back at the next start. Another hub of the account
keeps the old key in memory until it restarts; it says so. Deleting the file
does the same at the next start. A hub that takes no password says there is
nothing to sign out, and makes no key.

The brute-force throttle's treatment of a cookie is unchanged (next
section): proof of a past success, honoured during a lockout, clearing
nothing. Tests: `tests/test_signin_cookie.py`; mutation targets
`signin-server` and `signin-commands`.

### Another site's page is refused

Found 2026-12-17, beside the two fixes above: nothing looked at where a
request came from. A WebSocket has no same-origin rule, so any page, in any
browser on the machine or the LAN, could open `ws://localhost:8420/ws` and,
the hub seeing a loopback or LAN address, read every session and send prompts
the agents act on -- commands run on the machine by visiting a web page. A
form or a `no-cors` fetch could POST to the endpoints that take no body
(`/api/shutdown`, `/api/restart`, `/api/todos/clear`, `/api/theme/reset`); an
`<img>` could GET `/?cwd=`, which stops the hub's session and starts it in
another directory (`index`, `_reconfigure`); a link could open
`/?new=1&cwd=<dir>`. (A JSON body was safe: FastAPI's `strict_content_type`
parses one only under `Content-Type: application/json`, which another site
cannot send without a preflight nobody answers.)

**Sockets and writes** (`_cross_site`). The middleware refuses first of all --
from any address, with any credential, since the LAN needs none and a browser
sends the Basic credentials it remembers with a form's POST from anywhere --
a socket or a request other than GET or HEAD that another site's page made:

- **`Sec-Fetch-Site`**, which the browser sets and no page can: only
  `same-origin` (the hub's own pages) and `none` (a typed address, a
  bookmark, the launcher's `webbrowser.open`) pass. `same-site` does not: on
  an IP address or `localhost` the port is no part of the site, so another
  program's page on the same host would count.
- **`Origin`** where the browser sends no `Sec-Fetch-Site`. It sends it only
  to an address it trusts -- HTTPS, `localhost`, `127.0.0.1` -- not to a hub
  at a LAN or tailnet address over plain HTTP (review: the first version
  took the missing header for Safari's age alone), and every browser sends
  `Origin` with a socket and a POST. It must name the host the request was
  sent to: `Host`, or the first `X-Forwarded-Host` of a proxy that rewrote
  it; a port left out is the scheme's (`_origin_is_host`). `Origin: null`
  names none. **Unless the request came through a proxy and carries a valid
  sign-in cookie** (review): a proxy that rewrote `Host` (nginx's default
  `proxy_pass`) would otherwise lock the hub's own page out, and
  `SameSite=Lax` keeps the cookie from another site's socket or POST. Only
  through a proxy (second review): straight to the hub, `Host` is what the
  browser asked for, and `SameSite` lets the cookie go with a socket from
  another port of the same host, which is the same site. A header-less proxy
  that rewrites `Host` therefore leaves the hub's page refused, as it cannot
  be told from another site's: the refusal says to make the proxy pass on
  `Host`. A request with neither header is no page's (a launch, curl), and
  passes.

A refused request gets a 403 saying why, and what a proxy must pass on. A
refused socket is accepted and closed with `WS_CLOSE_CROSS_SITE` (4400) and
the reason (second review: it was closed unaccepted, and the hub's own page
behind such a proxy sat on "reconnecting" with no word of why); `app.js` maps
it in `HUB_REFUSALS` ("refused as another site", and the nginx line), and
stops retrying. The refusal log writes "refused a cross-site socket from
<ip>: another site's page made it (Sec-Fetch-Site: cross-site)", quoting the
header safely (`_shown`), under the same caps, and keyed by what was done,
its kind and the address (`_RefusalLog.note`'s `verb` and `kind`), so one
line does not hide another of a different kind from the same address for
ten minutes (review).

**Reads pass** (review: refusing every cross-site GET also refused a sibling
hub's reachability probe, and logged it each time). A GET's answer is no
other site's to read. What a GET could set going is an action in the page's
address, which is dropped instead (below). A page of the hub's in another
site's frame is refused (`Sec-Fetch-Dest` `iframe`, `frame`, `embed`,
`object`, `fencedframe`: clickjacking); where no browser says, every answer
the middleware passes carries `X-Frame-Options: SAMEORIGIN` (second review:
the picker and the settings were framable), and the chat page's policy
`frame-ancestors 'self'` besides.

**A link may open a page, not have it act** (`_link_actions_dropped`). A GET
another site's page sent the browser to (`Sec-Fetch-Site: cross-site`), or a
`same-site` one that is not a top-level navigation (an image, a script), whose
address asks for an action -- `new`, `open`, `cwd`, `account`, `resume`
(`_LINK_ACTIONS`) -- is
redirected (303) to the same path without them, on any path (review: the
chat page was also served as
`/static/index.html`, which now redirects to `/` with its query, where the
page has its policy and `index` sees its address; compared as resolved, so
`INDEX.HTML` on Windows too, and a missing index.html breaks no other file).
`?rid=` stays, and a bare `/` is the lobby. The path is made one that cannot
leave the hub (second review: `//evil.example/x` was a Location of another
site's address). A `same-site` top-level navigation keeps an `open`, with
its `cwd` and `account`, and no other action: a hub's lobby sends a tab to
the session a hub on another port of the host has open (`lobby.js`
`onSessionElsewhere`), and a dev server's page on another port must not
switch the hub's session or start one where it likes (second review). The
browser's own links (`none`) keep them all, as the launcher and the lobby
use them. The redirect is logged as "redirected", without its address,
which can carry `?password=` (review). Where the browser does not say, the
next section's rule does the work; this one spares a page another site's
link opens the question.

DNS rebinding, which makes another site's page the hub's own to the browser,
is two sections on.

Tests: `tests/test_cross_site.py`; mutation target `crosssite-server`.

### Nothing an address asks is done by a GET, nor before the user says so

Where the browser sends no `Sec-Fetch-Site` -- plain HTTP to a LAN or tailnet
address, the phone's usual way in -- a GET another site's page sent it to
cannot be told from the hub's own, and a GET carries no `Origin`. Until
2026-12-17 the actions in such an address ran: an `<img>` of `/?cwd=<dir>`
on any web page a LAN device visited switched the hub's own session there,
and a link to `/?new=1&cwd=<dir>` started a session in a directory of the
link's choosing, its CLI running that directory's settings and hooks. Both
reviews named the root, an action carried by a GET, and the user chose the
fix that day. What the hub's address may ask for (`index`'s docstring lists
it): `?resume=` bare (the picker, a page), `?resume=<id|title>` and `?cwd=`
(switch the hub's own session), `?open=` and `?new=` with `cwd` and
`account` (open or start a session the tab shows), `?rid=` and `?lobby=1`
(show a running session, or the lobby: nothing set going), and `?password=`
(sign in). The socket's own query (`rid`, `lobby`, `resume=<epoch.seq>`,
`why`, `bye`...) is a socket's, which another site's page cannot open; no
other GET route acts.

**`?resume=<id>` and `?cwd=` open a page that asks** (`switch.html`,
`switch.js`, under the chat page's policy): it says what the address asks --
the session and the directory, as text -- and switches only on its button,
by a POST of `/api/switch` (`api_switch`: `_reconfigure` as the GET did,
under `_PICK_LOCK`), which another site's page cannot make (`_cross_site`,
and a JSON body), and then goes where the answer says (`/?rid=default`).
Cancel goes to `/`. An error is shown on the page: the route's, or, for a
refusal of the middleware's, which is plain text, its status and text. What
the address asks is shown with control and format characters as `?`, as
`_said` does (Fable review), and any space but a plain one too (a no-break
or an ideographic space, which could make one name look like another;
second Opus review). A typed address with
`?cwd=` therefore asks once; nothing the hub or the lobby builds uses these
addresses any more (`/resume` runs `_handle_resume`; the picker POSTs
`/api/resume`).

**`?open=` and `?new=` are asked about, unless the hub's own page built the
link.** The page does them over its socket (`app.js` `_connect`, once the hub
has answered), with the link's `link` parameter, or an empty one. The hub
gives its own page a token, `_LINK_TOKEN` (random, one per hub process), in
every `session_list`; the lobby puts it in each link it builds to open or
start a session (`lobby.js` `_withLink`: a recent session's and a foreign
card's links and hrefs, `+ New session`), and sends it with what it opens
or starts in place (on a phone). An `open` or a `new` is done at once only
when its `link` is that token (`_from_the_hubs_page`, compared in constant
time), or the user said yes to it (`confirmed: true`); anything else is
asked about, so that no sender that forgets the token can act unasked
(Fable review: a message with no `link` at all was taken for a click).
The hub sends `link_confirm` (`_ask_first`): what it would do -- "open the
session "<title>" (<id>) in <dir>, of the account <dir>", or "start a new
session in <dir>", each part the link gave quoted with control and format
characters (a line break, a direction override) as `?`, cut in the middle
past 300 characters so that a path's end shows (`_said`), and a directory
made absolute and normal, so that `..`s a run of spaces hid show where it
goes (`_link_dir`; Fable review) -- by its text alone (`os.path.abspath`),
asking nothing of the disk or the network before the user has answered, on
every system: a path the link made may be a UNC one, or under macOS's
automounted `/net/<host>`, which a lookup would reach, and a hung mount
would stall the event loop (third Opus review: the second had it resolved
with `realpath` on POSIX). As on POSIX a `..` after a link undoes the
link's target, not its name, the link's own path resolved later could be
another directory than the one said: so the request to send again carries
the directory as said, not as the link gave it, and a yes opens or starts
the session there (second and third Opus reviews). The title is read only for an id
of a session id's shape on the hub's own account (`_what_opening_does`):
the link gave both, and a path made of them -- a UNC one, on Windows --
would have the hub reach a machine of the link's choosing, with the user's
credentials, before the user had answered (Opus review). The page asks in
the page (`_askAboutLink`, in a modal of its own, `#link-modal`: in the
detail modal it shared, a permission dialog's answer closed it as a no,
and it took the place of a permission request still waiting there; second
Opus review), not with `confirm()`, which a browser may answer no to unseen
in a background tab (Fable review). Yes sends the request again
`confirmed` -- if the socket went meanwhile (a phone locked), it is kept
(`_linkAnswer`), the page reconnects at once, and it goes when the hub next
answers; no, or closing the
question, drops it from the address and shows the lobby with a notice. An `open` of a
session already running is done at once: showing it sets nothing going, and
a hub's lobby sends a tab so to the session another hub on the machine runs
(`onSessionElsewhere`), knowing no token of that hub's. The token cannot be
read by another site's page: it goes only over the socket, which refuses
another site's page and one at a name the hub does not answer to (next
section). It rides in the address of the tab it opens until that tab
attaches, when `app.js` takes it out (`_dropLaunchParams`), with `open`,
`new`, `cwd` and `account`. A link from a lobby served by an older hub
carries none, and the page from an older hub sends none: an older hub acts
on any link, as before.

Every way the hub and its page open a tab still works without a question:
the lobby's links carry the token; a launch that joins the hub, `--open`,
`--detach` and the restart's reload open `/?rid=<rid>` or `/?rid=default`,
which only show a session; `/move`, `/resume` and the lobby's cards switch
over the socket or open `?rid=`.

Tests: `tests/test_link_actions.py`, `reconnect_on_show.test.js` (the page
and the lobby), `switch_page.test.js`, `test_chat_page_policy.py`; mutation
targets `linkactions-server`, `linkactions-app`, `linkactions-lobby`,
`switchpage`, `pagepolicy`.

### A request sent to a name the hub does not answer to is refused

Found by the reviews of 2026-12-17, decided that day: everything above takes
the browser's word for which site a page is, and DNS rebinding makes another
site's page the hub's own. A name its owner controls (`evil.example`)
answers first with their server, which serves the page, then with
`127.0.0.1` or a LAN address; the page's requests to
`http://evil.example:8420` -- its own origin, so `Sec-Fetch-Site` says
`same-origin` and `Origin` matches `Host` -- reach the hub, from an address
it trusts, needing no credential. (Browsers' private-network rules narrow
this, unevenly.) What gives it away is the name: such a request carries
`Host: evil.example:8420`.

So the middleware asks every request and socket, first of all and from any
address, for the name it was sent to (`_HostNames.misaddressed`): `Host`,
and the first entry of a proxy's `X-Forwarded-Host`, each parsed by
`_host_name` (lower case, an IPv6 address unbracketed, the port and a
trailing dot left off; a value with userinfo, a path or a space is no host).
A name is let in if it is (`_HostNames.known`):

- **any IP address** -- a browser connects to the address it names, which no
  DNS answer can change. The machine's own interfaces' addresses alone were
  considered; any address is as safe, and keeps a forwarded port's public
  address, a WSL or container port-forward and the like working with
  nothing to configure, or to look up again when DHCP or Wi-Fi changes them.
- **`localhost`**, which browsers resolve themselves.
- **this machine's own names**: `socket.gethostname()`, with `.local`
  (mDNS), known from the start (`_host_names_at_hand`: no lookup); and,
  looked up (`_machine_host_names`, off the event loop), the Tailscale names,
  from `tailscale status --json`'s `Self.DNSName` (`mypc.tail1234.ts.net`,
  and `mypc`, which MagicDNS also answers), and under `--lan-trust on` the
  full name, `getfqdn()` when it has a dot (the host name with the network's
  DNS suffix: `logoplex4.attlocal.net` here). Not the full name under
  `loopback` or `off` (Fable review): the network's DNS gives it, and a
  network the user does not trust could name the machine under a domain it
  serves pages from, then rebind it; under `on` the LAN is trusted anyway.
  The Tailscale CLI is the one on the PATH's own directories, never the
  hub's working directory, a project's (`auth.program_on_path`: on Windows
  `shutil.which` looks there first; Fable review), or where the installer
  puts it (`_tailscale_cli`); asked within 3 s. One that could not be asked
  this time (it failed, or took longer) is no news of the names
  (`_tailscale_names` gives None), and the Tailscale names last found stay;
  one logged out, or no Tailscale, has none. Not `*.ts.net` by its
  pattern: every tailnet has a domain there, and with Funnel public DNS
  answers names in it that another tailnet's owner serves; the exact name of
  this machine is all the hub needs.
- **the user's**: `--allowed-host NAME`, repeatable, else
  `ORCH2_ALLOWED_HOSTS` (comma- or space-separated), made what a browser
  sends by `config.host_name_given` (a port, a scheme and a trailing dot left
  off, an IPv6 address bare, an international name made the `xn--` form a
  browser sends, by UTS #46 -- the `idna` package; Python's own codec is
  IDNA 2003, which makes `faß` another name (Opus review) -- the trailing
  dot left off after that, as UTS #46 makes an ideographic or fullwidth full
  stop one (third Opus review). Without `idna`, an international name is
  said to need it, or its `xn--` form (`_without_idna`), not to be no name.
  A pattern, a
  path or a user is no name: the flag's is an argparse error, the
  variable's is left out and warned of at startup, since a variable left in
  the environment would otherwise stop every launch). Consumed at parse time
  and handed to the next hub (`_hand_access_over`), as the other settings
  for who reaches the hub are, with what the variable left out
  (`ORCH2_ALLOWED_HOSTS_PROBLEM`), which that hub's startup says too.

**The names are looked up as the hub starts** (`lifespan` calls
`start_lookup`), so tabs reconnecting after a restart by the machine's name
find them known (Opus review: the first lookup waited for the first such
request), **and again when an unknown one comes**, at most every
`_HOST_NAMES_RESCAN` (30 s): Tailscale may come up after the hub, and a
laptop's network suffix changes. A request whose name is not known starts a
lookup if the last is that old, and waits for it up to `_HOST_LOOKUP_WAIT`
(3 s; `getfqdn` may ask DNS, and has no timeout); requests that come
together share it, and one that took longer counts from when it ends. Each
lookup runs on a thread of its own, not behind the lobby's scans in the
event loop's default executor, nor behind a lookup that hangs: one under
way for `_HOST_NAMES_RESCAN` is taken for hung, and another is started,
which the request that found it so waits on as on any (`_HOST_LOOKUP_WAIT`;
third Opus review: refused at once, a name the new lookup found in
milliseconds was refused with 4421, for good); only if that one has not
ended either is the name refused rather than told to try again (second Opus
review: told to, a page would wait on lookup after hung lookup for good).
Only the latest lookup's names count. A name still unknown while a lookup is
under way is not refused but told to try again (`_Misaddressed.pending`,
`_try_again_soon`): a 503 page that reloads itself after 2 s (browsers do
not retry a 503 on their own), or a socket closed with 1013, which `app.js`
takes for a dropped connection and retries -- 4421 it never retries. So a
page asking by name after name costs one lookup a half-minute, and a name
the machine has just taken is let in on a retry after one. What a lookup
finds replaces what the last found, and is logged when it differs; the
startup logs what is let in (`_external_auth_report`).

**A Tailscale CLI that could not be asked, with no Tailscale names found
before, leaves a name unsure, not unknown** (`_unsure`; Opus review): the
hub just restarted, tailscaled slow to answer, a tab reconnecting by the
tailnet name would otherwise be refused with 4421, which the page never
retries. For up to `_HOST_NAMES_RESCAN` from the first such lookup, a name
not known is told to try again, and the names are looked up again every
`_HOST_LOOKUP_RETRY` (5 s) rather than every 30 s; past that, or once the
CLI answers, a name not known is refused.

**The port is not compared.** A rebound page is served on the hub's port
whatever its name, so a port says nothing of it; and a port that differs is
the user's own doing -- `ssh -L 9001:localhost:8420`, a router forwarding
another external port. (Requiring the hub's port was considered, and left
out for those reasons.)

A refused request gets a 403 -- not 421, which a browser may retry on
another connection rather than show -- saying which header named what, why,
and that `--allowed-host` lets a name in; it does not list the names the hub
answers to, since the rebound page can read it. A refused socket is accepted
and closed with `WS_CLOSE_UNKNOWN_HOST` (4421), which `app.js` maps in
`HUB_REFUSALS` ("not a name of the hub"). The refusal log writes "refused a
misaddressed request for / from <ip>: it was sent to a name this hub does
not answer to (Host: ...)". A request with no `Host` (no browser's) passes;
the launch and peers ask by `127.0.0.1`. `build_app` always gives the
middleware its `_HostNames`; a test's middleware without one asks nothing.

What is left: a LAN device can answer for this machine's own names on the
LAN (mDNS, LLMNR) and so rebind them, from a phone's point of view; it is on
the LAN, which `--lan-trust on` trusts anyway. For `loopback` or `off`
with phones on a LAN not trusted, reach the hub by its IP address or its
Tailscale name.

Tests: `tests/test_host_names.py`; mutation targets `hostnames-server`,
`hostnames-config`, `hostnames-app`.

### Only a wrong password is a failed attempt

The brute-force throttle counts failures *globally* (per-IP would be defeated
by a botnet). It used to increment on **any** request without valid
credentials, which is not the same thing as a guess: one ordinary first visit
fires a document request, a dozen static assets and — via `app.js`'s 20-try
reconnect loop — a stream of WebSocket upgrades, all credential-less. Five of
those armed the lockout, so the user was told *"Too many failed attempts. Try
again in 9s"* while typing the correct password for the first time, and a
reload only appeared to fix it because by then the auth cookie existed.

Now a failure is recorded only when a credential was **presented and wrong**
(`if auth or pw_param is not None`). A request carrying none gets a plain 401
challenge and costs nothing. The protection is unchanged — a real guess always
presents something.

A **valid cookie is also honoured during a lockout**. It proves a past success
rather than a guess, so accepting it gives an attacker nothing, and it removes
the one real bite of a global counter: a stranger guessing from anywhere could
otherwise lock the owner out of their own remote session for up to five
minutes. It **leaves the count and the lockout alone**, though. It used to
clear both, as a success, and then every request the owner's browser made
(each page, asset and socket) handed a guesser five fresh free tries. Only a
correct password clears them.

**The count wears off, one failure per `_MAX_LOCKOUT`.** It used to fall only
on a correct password or a restart, so a scan that ran it up left the owner's
next typo, however much later, the full five-minute lockout. The count is now
a level, `_level`, that drains continuously at one failure per `_MAX_LOCKOUT`
and cannot drain below empty. `_fails` reads it whole, rounding a
part-forgotten failure up, which gives exactly the counts of forgetting whole
windows while carrying the part of a window that has passed into the next with
no bookkeeping:

- After a scan stops, the owner's first typo is free once ten windows have
  passed (50 minutes), and all five free attempts are back after fourteen
  (70 minutes). A typo sooner than that can still cost up to the full
  lockout.
- Guesses that average slower than one per window cannot build the count up
  over time, since the part of a window that has passed always counts toward
  the next. A version that forgot whole windows since the last failure, and
  threw the rest away at each one, let gaps of 150s then 460s, averaging
  slower than a window, climb to the cap. Gaps that average only barely
  slower are a random walk with almost no drift, and wander a few failures up
  and back down under any rule.
- An empty count banks nothing, since the level stops at zero. Otherwise a
  long silence would buy that many free tries.
- A guesser at the cap stays there. Each try comes a full window after the
  last, forgets one, and adds one.
- No way of guessing averages more than one try per window, the rate the cap
  already allows. Each try adds one to a count that cannot go below zero, and
  at most one is forgotten per window, so tries number at most the windows
  elapsed plus one burst's worth. Waiting therefore gains a guesser nothing,
  by construction rather than by tuning.

An earlier version of the decay, written on 2026-11-06, zeroed the count after
two silent hours, and every failure restarted the two hours. That shielded
the owner from a scan only once it fell silent: one guess every 90 minutes was
never forgotten, held the count at the cap for good, and left the owner's typo
the full lockout.

**The count stops at `_MAX_FAILS`** (14), the first count whose window is the
cap. On the request path the decay already keeps it there. At 14 the lockout
is the cap, so the next counted failure comes a full window later and forgets
one. The `min` is the guard that makes this hold for any caller. Counting on
would lock no longer, only take longer to wear off, and past about a thousand
the window's `2.0 * 2**n` would not fit a float. With no decay that once
happened: the `OverflowError` left `_locked_until` unset, and every later
guess went unthrottled.

`test_external_auth.py` drives the real methods on a hand-moved clock: a
stopped scan wearing off on time and not a window sooner, a slow trickle,
uneven gaps (alternating, and seeded random), a steady guesser held at the
cap, every way of pausing over a week against the bound, and the count's cap
and where it sits.

**Secrets are compared as bytes** (`_secret_matches`). `hmac.compare_digest`
refuses a `str` with any non-ASCII character by raising `TypeError`. A
request carrying one, which anyone can send, then got a server error and a
traceback instead of a refusal, outside both the throttle and the refusal
log's cap. A non-ASCII password could never be used at all. What a request
carries is encoded as UTF-8 and compared with the password's and the token's
bytes. Those are encoded once, in `__init__`, so a password that is not text
fails at startup with a clear error rather than on every outside request. A
non-ASCII credential is then simply a wrong one. The Basic challenge says
`charset="UTF-8"` (RFC 7617), so a client knows how to encode a non-ASCII
password. One that ignores it sends ISO-8859-1, which is not valid UTF-8 once
the password has a non-ASCII character, and `_check_basic_auth` then reads
the bytes as Latin-1. Without that, the owner's correct password would count
as a wrong guess, and five of them would lock the owner out.

### A refusal says why, to the page and to the log

The session list, and everything live, arrive over the page's WebSocket, so a
page can load while its socket fails. Reported 2026-10-27: a phone's lobby
sat on "loading sessions" for good, and nothing anywhere said why. The cause
was a router whose hairpin NAT dropped some connections at random. Three
gaps made it undiagnosable:

- **The page could not tell a refusal from a network fault.** `_reject`
  closed a refused socket *before* accepting it, and per ASGI that is an HTTP
  403 on the upgrade. The browser reports a failed handshake, code 1006 and no
  reason, whatever code the hub sent. Now it accepts and then closes with one
  of `WS_CLOSE_SIGN_IN` (4401), `WS_CLOSE_DISABLED` (4403) or
  `WS_CLOSE_LOCKED_OUT` (4429), with the message's first paragraph as the
  reason, cut to the 123 bytes a close frame holds (`_ws_close_reason`).
  Nothing is sent between accept and close, so accepting lets nobody in.
- **The page retried a refusal.** It went through all twenty retries with the
  same missing credential. `app.js` maps the three codes in `HUB_REFUSALS`,
  each with its status-bar label and its advice, and on one calls `_refused`.
  A reload asks the browser for the password and gets the cookie, so the
  advice is to reload. For a lockout it is to wait first, since a reload
  during the lockout gets only the 429 page. A test in
  `test_external_auth.py` reads `HUB_REFUSALS` out of `app.js`, so the two
  sides cannot drift apart. A reload also discards the prompts queued while
  disconnected (`_pendingSends`), so the message counts them and says to copy
  them first. They are not carried across the reload: a hub restarted with a
  new password numbers its sessions afresh, and the tab's `?rid=` could then
  name another session.
- **Three ways of stopping reconnecting, one sequence.** Giving up, a
  refusal and a `server_shutdown` all go through `_stopReconnecting(label,
  message, band, subtype)`: latch `_serverShutdown`, the status bar, the input
  out of busy, the chat, the lobby band. They differ only in
  `_retriesExhausted`, which the give-up branch alone sets. Only that latch
  lets showing the window retry. `/connect` (`reconnect()`) reverses either.
- **The lobby said "loading sessions" while there was nothing to load from.**
  `Lobby.showConnection` keeps a band above the lists whenever the socket is
  down: retrying with attempt *n* of 20 and **Retry now**, given up with
  **Try again**, refused with the hub's reason and **Reload**, or, after a
  `server_shutdown`, stopped with **Try again**. `app.js` drives it from
  `_scheduleReconnect`, `_refused` and the `server_shutdown` handler. The
  band is updated in place, like the halt rows, so a click is not lost to a
  rebuild.

**Connected means the hub has spoken.** A refused socket now *opens* before it
closes, and everything `onopen` used to do would then go into a socket the hub
never reads: the prompts queued while disconnected (`_flushPending`) and the
one-shot `?open=` / `?new=` request, both lost for good. So `onopen` only
logs. What assumes a listening hub runs in `hubAnswered`, on the socket's first
message: every accepted tab gets `attached` or `session_list` at once, and a
refused one gets nothing. That also covers resetting the retry count, the
lobby's resubscription and clearing the band. A loss is reported (`why=`)
until a socket is *answered*, not merely opened.

**A handshake that hangs is given up.** A network that drops a connection
attempt (the hairpin case) leaves the socket CONNECTING until the OS gives up:
about 20 seconds on Windows, about two minutes on Android. With no close there
is no retry and no band. `_connect` closes a socket still CONNECTING after
`CONNECT_TIMEOUT_MS` (10s), which counts as a failed attempt. It does not
touch an open socket that is slow to send its first message: attaching a large
session can take longer than that. When someone asks for the socket back
(`reconnect()`: the band's Retry, showing the window, `/connect`), a handshake
under `HANDSHAKE_STUCK_MS` (3s) old is left to finish, since a second socket
would orphan it. An older one is closed and replaced. Its close event arrives
after its replacement, so `own` ignores it. The band's Retry goes through
`App.retryNow`, which does nothing on an *open* socket: that is the hub on its
way to answering, and `reconnect()` would take an open socket for `/connect`,
restarting the session's CLI. The test harness's fake socket closes as a
browser does, asynchronously and with 1006 for a socket that never opened, so
the tests exercise `own` rather than a close that lands while the socket is
still the tab's.

**Refusals are logged** by `_RefusalLog` (`refused an outside socket from
<ip>: <why>`), except a page request with no credential, which is just the
password challenge. A socket with no credential *is* logged: it is a page that
signed in but whose socket cannot. Each address's first refusal is written,
and that address again only after `REPEAT_AFTER` (10 min). A single global
cap of one line a minute could have hidden the very refusal being looked for
behind a bot's. Across addresses the cap is `PER_MINUTE` (10), global for the
throttle's reason. What is held back is counted, and `flush` writes the count
`FLUSH_AFTER` (60s) after the first of it, on a `call_later` timer, so the
count does not wait for a refusal that may never come.
`_refused_what` quotes the path and cuts it at 200 characters. ASGI hands the
path over percent-decoded, so written raw, `%0A` and `%1B` from anyone on the
internet would forge lines and escape codes in the log. The query string is
never written, since it can carry `?password=`. So a phone that loaded the
page and never got its list either left a line, and was refused, or left none,
and its socket never reached the hub.

uvicorn's own console line for a refused socket now reads `[accepted]`, since
it was. That line is not ours and not in `--log-file`; `_RefusalLog`'s line
is the authority on what was refused. uvicorn's access lines carry the query
string, though, and so a `?password=`: `main` gives the `uvicorn.access`
logger a filter that writes its value as `[hidden]` (`_hide_passwords`;
2026-12-17).

Pinned by `test_external_auth.py` (the codes and reasons, the codes' parity
with `app.js`, what is and is not logged, per-address and global caps, the held
count and its timer, forged and long paths), `reconnect_on_show.test.js` (the
band in each state, Retry and Reload, no retry after a refusal, showing the
window, the queue and the launch request surviving an open-then-refused socket,
the connect timeout, Retry replacing a stuck handshake, a hub that shut
down), and mutation targets `extauth`, `connband-app` and `connband-lobby`.

---

## 9a. Cross-account agent comms (the agent-comms package)

Several Claude sessions work one machine and one repository at once and
**cannot address each other**, because the session registry is scoped per
`CLAUDE_CONFIG_DIR` and they run under different accounts. The fix is the
[agent-comms](https://github.com/inhahe/agent-comms) package, which
orchestrator2 requires: a machine-wide registry, messages and halts; its command
line, `python -m agent_comms` (`check-halt` among it, the hard layer of a halt);
the halt tools `RaiseHalt` and `LiftHalt`, an MCP server; the mirror that makes
`ListAgents` cross accounts; and a hook that tells a Claude Code session
orchestrator2 does not run about a halt. It grew here, as `agent_comms.py`,
`agent_tools.py` and `tools/agents.py`, and was moved out on 2026-10-22 so that
sessions orchestrator2 does not run can have it too. Its `design.md` and
`docs/spec.md` carry that design: the store, why identity is assigned and an
ambiguous one refused rather than guessed, why a halt is not a message and never
expires, repository scope keyed on git's common directory, the surfacing rules,
and a halt nobody is left to lift. `tools/agents.py` stays as the old path to
the same command line, for the command lines already shown to sessions.

This section is orchestrator2's side: naming each session, registering it,
delivering to it at turn boundaries, the tools it is given, and the lobby.

**Identity is a name, set per launch** with `--agent-name` (or
`ORCH2_AGENT_NAME`) and stable across restarts; agent-comms' `resolve_identity`
decides it, and a session in a directory with several registered identities and
no name is refused one rather than given a guess. A refusal is not fatal: the
session runs, it is simply not addressable, and says so.

**A name belongs to one session, not to the hub.** It used to be the hub's:
`Config.agent_name` was parsed once, for the hub process, `_create_runtime`
built every session from `dataclasses.replace(config, …)`, and
`register_agent` also read `ORCH2_AGENT_NAME` from the hub's environment — so
every session a named hub opened registered as that one identity (one inbox,
one halt state), while a launch that *joined* a running hub never handed its
name over at all. Now:

* `parse_args` resolves `--agent-name`, else `ORCH2_AGENT_NAME`, for the
  launch that was given it, and **consumes** the variable
  (`_launch_agent_name`): left in the environment, every CLI the hub starts
  would inherit it — a test hub an agent starts claiming the identity.
* `_create_runtime` sets `agent_name` on every runtime it builds, from its own
  argument — never the hub's. `_hub_launch_kwargs` hands it over, and
  `/api/session/launch` passes it on; a launch that lands on a session already
  open calls `SDKBridge.adopt_agent_name`, which re-registers the identity,
  records the name and hands the running CLI its own `/rename` — live, with no
  reconnect to end its background tasks, though that command also sets the
  session's title. The in-place restart passes the primary session's current
  name, and `--detach` the resolved one, since neither child sees the consumed
  variable.
* It lives in `state.agent_name`, and it is the session's name in **both**
  registries: `register_agent`'s explicit identity and the name `ListAgents`
  shows (§8a). A name the registry refuses — `"Lane A"`, with its space — is
  said so in the transcript rather than only logged, and still names the
  session in `ListAgents`, which allows it.
* **It is remembered by session id** in a `session_names` table, separate
  from `agents` because that row is deleted on clean exit (§4.2).
  `_remember_agent_name` records it from the ticker once the session id is
  known (and again after `/clear` changes it); `connect()` looks it up for an
  unnamed session it is about to resume, once per session. So a session opened
  with `--agent-name` is still that agent when it comes back from the lobby or
  after a hub restart, with no flag. A session `/move`d elsewhere is a new
  session id but the same agent carrying on: the move stops the original, whose
  registration leaves with it, and hands its explicit name and labels to the
  copy (§8, `/move`).
* **`--agent-label` works the same way** — it had the same fault: a hub
  started with `--agent-label lane=b` put `lane=b` on every session it opened.
  Labels live in `state.agent_labels` (published by `_agent_labels`), are set
  per runtime by `_create_runtime`, handed over by `_hub_launch_kwargs`,
  replaced live on a session that is already open (`adopt_agent_labels`, which
  re-writes the registry entry under the same identity), re-applied by the
  restart, and remembered in the same `session_names` row (a `labels` column,
  added to older stores by `connect()`'s migration). What a launch does give
  beats the record; what it does not is restored — name and labels
  independently.
* **A launch that did not choose its session does not rename it**
  (`_rename_refusal`). Without `--resume`, a launch continues the most recent
  session in its directory, and which session that is depends on which one
  last wrote to disk. A name given with such a launch describes the session
  the user meant, which need not be the one reached. So if that session
  already goes by a different name, the launch is refused, with neither the
  name nor anything else it brought applied. The error names the session, its
  name and `--resume`.
  * **The name a session goes by** is whatever renaming it would replace,
    which is its `ListAgents` name. `state.addressable_name` is the one place
    the order is written: the agent name, else a pending `/rename`, else the
    title a person gave it (never the AI summary). `SDKBridge._addressable_name`
    hands that name to the CLI. The launch check (`_goes_by`) fills in the
    parts from the disk (`_disk_names`: the name remembered in
    `session_names`, and `session.read_human_title`) and, for an open session,
    from its state. It combines them part by part, so an open session whose
    connect has read its title but not yet its remembered name still goes by
    the name. A session with only a title counts, because naming it renames
    that title (`adopt_agent_name` hands the CLI `/rename`). The lanes had
    been titled "OS A" … "OS F" long before any had an agent name.
  * **A registry that cannot be read refuses nothing.** Whether the session
    has an agent name is then unknown, and refusing on its title alone could
    turn an agent away from its own session.
  * **Where it runs.** The check runs in `/api/session/launch` before anything
    else. It also runs in `main()` before a launch starts a hub of its own,
    which would open the same session under the same name, and `main()` then
    pins that session (`config.resume`) so the server, or its `--detach`
    child, opens the session that was checked. `main()` skips the check when
    the launch opens a new conversation (`--no-continue`, or `--start-fresh`
    from ⟳ Restart).
  * **What is not a rename.** A launch that names its session (`--resume`, or
    a picker) still renames it, which is how a misnamed session is put right.
    Naming a session that goes by no name, or giving one its own name again,
    is no rename either.
  * **Two constraints in the hub keep the check and the open in agreement.**
    First, the disk read (`_disk_names`, in a thread) comes **before** the
    search of the open sessions. The search and the reuse or the new runtime
    have no await between them. If they did, two launches of one closed
    session would both find it closed and open it twice on one transcript.
    Second, `_create_runtime` is handed the session that was checked
    (`seed_id`), rather than looking for the most recent session again. By
    then another session, named something else, may have written to disk.
  * Found 2026-10-20: six lane launches from one directory, with no
    `--resume` and on an account holding two of the lanes, renamed those two
    over and over, ending with Lane E's session called Lane-D.

**Two live sessions under one name** are possible — an explicit name is taken
at face value (§3.3) — and used to fail silently and badly. Found 2026-09-24:
one launch opened an empty session as `Lane-A`, the next opened the real lane
session as `Lane-A`, and when the empty one was torn down for idleness its
`deregister` deleted the shared row, leaving the lane session out of the
registry while it went on believing it was in. Three things now:

* agent-comms' `deregister(identity, session_id=…)` deletes the row only while
  it is still that session's (or has no session id yet); the bridge always
  passes its own.
* A heartbeat that finds no row (`heartbeat()` returns False) restores it
  under the **same** identity (`_republish_agent`) — not by re-resolving,
  which could hand the session a different address.
* Registering an explicit name that another live session holds (heartbeat
  within `AGENT_TTL`, a different session id) says so in the transcript
  (`_warn_if_name_in_use`). It is not refused — replacing a session on
  purpose is legitimate — but it is no longer silent.

Tests never touch the machine's registry: `tests/conftest.py` points
`AGENT_COMMS_DB` at a temp file for every test. Before it, a test that only
meant to exercise a connect reached the real store — which is how that store
got a `session_names` table on the day the table was written, and very
probably how it got the two `orchestrator2` identities that one process
registered seven seconds apart on 2026-09-06 and never heartbeated.

**Delivery is the hard part, not transport.** A file-based scheme already
existed and still failed: a message sat in the addressee's own working tree for
two days and it still lost a 7783-second job. So pending traffic is appended to
`state.queued_prompts` by `SDKBridge.poll_agent_comms()`, driven from the
status ticker. Queuing rather than injecting is what makes the spec's "at turn
boundary, not mid-turn" true for free — a queued prompt is drained by
`_between_turns` at a turn's end and by `_await_next_prompt` when idle, shows
in the queue panel, and can never land in the middle of a half-finished edit.
The ticker (not just `_between_turns`) drives it because an *idle* agent is at
a turn boundary too; delivering only between turns would leave a halt
undelivered until the agent happened to do something.

The halt's text, and its once-only record, are agent-comms'
(`take_pending_halt`): the text is built before the halt is marked told, so a
failure in between loses nothing, and the same words reach a session whether
this bridge tells it or the package's hook does. A halt taken is returned even
when the messages after it fail (`_collect_agent_messages` logs and goes on):
dropped with the poll, it would never be offered again.

**Once per conversation, by this bridge alone.** A halt is told once to each
conversation, recorded under its session key (`_halt_key`), not under the
agent: a `/clear`, or a CLI that started another session than the one the
bridge ran, is a context that has never seen it. Two moves keep one
conversation one: before its first session id it is told under a key of its
own (`agent_comms.conversation_key`), and when the id arrives, or a context
trim starts a new transcript (`_take_session_id(…, same_conversation=True)`),
the next poll carries what it was told to the new key (`carry_told`) before it
tells anything, at the next tick rather than the next poll. When the
conversation ends (`_new_conversation`: a /clear, a CLI that started another
session), a halt prompt still queued for it is dropped, and one a poll in
flight brings back for it is not queued (`_conversation_epoch`): the next
conversation is told under its own key, and would otherwise hear it twice. A
halt the session's agent raised is never told to it. The hub sets
`AGENT_COMMS_TOLD_BY=orchestrator2:<its pid>` in its environment at start
(`server._prepare_agent_comms_env`), which every CLI it runs inherits, so the
package's hook, if the account has it, leaves these sessions to the bridge: it
would otherwise tell a new conversation a second time in its first turn, before
the bridge had heard of its session id. The pid lets the hook tell them from a
`claude` an agent starts from its Bash tool, a `claude -p` review say, which
inherits the variable but which no bridge tells. The same start removes
`AGENT_COMMS_NAME`, which names one caller and would sign every session's CLI
halts and messages. A new session id also makes the next tick heartbeat, so the
registration, by which the halt server finds whose halt it raises, carries the
new id within two seconds rather than thirty.

**A halt nobody is left to lift** is recognisable as one: the prompt says how
old the halt is and whether its raiser is still registered here, and offers
the lift of that one halt by id (agent-comms' `halt_prompt`; its design.md
tells the 2026-10-17 halt that made this necessary). orchestrator2 adds the
lobby:

* **The lobby lists every halt in force, each with a Lift button.**
  `session_list` carries `halts` (`server._halts_payload`, from
  `agent_comms.halts_in_force()`), the fast landing payload included, for the
  reason `stale` rides it: a halt is why the sessions listed are idle.
  `lift_halt {id}` lifts that one halt by id and pushes the list to every
  lobby. The rows are updated in place, never rebuilt, because the list is
  re-sent every two seconds and a button replaced between mousedown and
  mouseup loses the click; their text is written only when it changes, so a
  refresh does not end a selection. Each halt's `age` is worded by the hub,
  so a browser whose clock is off cannot contradict the prompt.

What is not done, deliberately for now: a lift tells nobody. The sessions
that stopped stay stopped until the operator speaks to them, and a halt
prompt still queued in a busy session is delivered after the lift. A
one-time "halt N was lifted" notice to every identity in `halt_deliveries`,
and dropping a queued prompt whose halt has gone, would close both.

A halt an agent raises with the CLI from its own shell is recorded as the
operator's, because the hub consumes `ORCH2_AGENT_NAME` (above), gives its
sessions no `AGENT_COMMS_NAME`, and so the CLI has no identity: `raiser_running` cannot speak for such a halt, and only its
age shows that it has been forgotten. `RaiseHalt` records the agent.

**The tools and the mirror.** Every session is given the halt tools:
agent-comms' MCP server, `agent-halt`, a stdio process run as agent-comms says
(`sdk_bridge.halt_server_config`, from `agent_comms.server_command()`: the
hub's interpreter as `python`, not `pythonw`, whose stdio a server cannot use,
with `-P`, so an older checkout of this tree, holding its own `agent_comms.py`,
cannot shadow the package in a session working there). A `--mcp-config`, a
JSON file or inline JSON, is read (`mcp_servers_of`; the CLI's
`{"mcpServers": …}` or a bare map, a relative file from the session's
directory), and the halt tools go beside the servers it names; one of theirs
called `agent-halt` wins. Only a value this cannot read is passed on as given,
without the tools, and a warning says so. The server learns which agent it works for from
the registration this bridge makes, by the session's id, on every call, since
the identity is settled only after the session starts. The mirror
(`agent_comms.mirror_peer_registries`) runs from the ticker, throttled, over
every config directory plus this hub's own account, which may live outside
`~/.claude*`.

**Tell a copied session that it moved** (an item of
`agent-comms-improvements-checklist.md`, the defect list from a day of real
use; its other items are agent-comms'):

2. **Tell a copied session that it moved.** See §8, `/move`: the copy's
   absolute paths still *resolve*, so nothing reveals the move. A one-shot note
   is prepended to the copy's next prompt (`SDKBridge._with_session_note`) —
   to the model, not the browser, because the model is the one holding stale
   paths.

**Delivered traffic must be *visible*, not merely queued.** Peer messages are
appended to `state.queued_prompts`, whose container notifies persistence and
the worker poke -- and, until 2026-09-07, nothing that told the *browser*. So a
message was queued, drained at the next turn boundary and acted on while never
appearing in the pane it sat in; `SDKBridge._broadcast_queue`, written for
exactly this, had zero callers. The panel push is now a second
`add_listener` beside the poke, for the reason `PersistentDeque`'s own
docstring gives about the poke: hooking the container means a writer added
tomorrow gets it for free and cannot reintroduce the bug. It schedules rather
than awaits (`_fire` is synchronous and may run with no loop) and coalesces a
burst into one broadcast.

Pinned by `tests/test_agent_comms.py` (registration and delivery through the
bridge), `tests/test_agent_comms_surfacing.py` (the tools every session is
given), `tests/test_agent_comms_checklist.py` (labels published, and the panel
push, with the `queuepanel` target of `tools/mutate.py`),
`tests/test_halt_surfacing.py` and `tests/lobby_halts.test.js` (the halt
prompt a session queues, and the lobby, with the `halt-server` and
`halt-lobby` targets), and `tests/test_agent_name_per_session.py` and
`tests/test_resume_by_title.py` (names per session). The package has its own
suite and its own mutation sweep for everything else.

## 10. Testing

`tests/` runs fully offline — no `claude` process, no network. Notable
coverage: hub registry / idle teardown / lobby protocol
(`test_multisession.py`), fan-out and coalescing (`test_ws_channel.py`),
external auth (`test_external_auth.py`), API-error and rate-limit detection,
session titles, cancellation, shutdown/subprocess reaping with *real* child
processes (`test_bridge_shutdown.py`), CLI-status surfacing and wakeup deferral
(`test_compacting_status.py`), pending-prompt delivery (`test_queue_poke.py`,
`test_queue_drain.py`, `test_idle_config_reconnect_queue.py`), worker-task
ownership and restart-after-foreign-cancel (`test_worker_survival.py`),
prompt-ack dispositions (`test_prompt_ack.py`), how a session registers with
agent-comms and is delivered to (`test_agent_comms.py`, section 9a), what a reconnect does to
running background tasks (`test_reconnect_bg_tasks.py`, section 6d), and whose
queued prompts a starting session may adopt (`test_queue_persistence.py`,
section 6), which sessions the lobby calls running
(`test_foreign_running_sessions.py`, section 8), external-access policy and the
auth throttle (`test_external_access_policy.py`, section 9), what the sign-in
cookie is and where its key is kept (`test_signin_cookie.py`, section 9), that
a request a proxy passed on is an outside one and what `--lan-trust` lets in
(`test_proxy_trust.py`, section 9), that another site's page cannot drive
the hub (`test_cross_site.py`, section 9), that a request sent to a name the
hub does not answer to is refused (`test_host_names.py`, section 9), that
nothing an address asks is done by a GET, nor before the user says so
unless the hub's own page built the link (`test_link_actions.py` +
`switch_page.test.js`, section 9), that the
self-paced wakeup loop can be stopped from either side
(`test_loop_control.py`, section 6), that it survives the hub restarting but
not the session being closed (`test_loops_survive_restart.py`, section 4), what
a session carries with it when
`/move` moves it to another directory (`test_move_directory.py` +
`move_overlay.test.js`, section 8) and that the move stops the original
(`test_move_stops_original.py`, section 8), what `/usage` asks for and
how it draws the answer (`test_usage.py`, `test_usage_hub.py` +
`usage.test.js`, section 6f), which session a launch's `--initial-prompt`
goes to, and that it is shown and kept out of the CLI's own turns
(`test_initial_prompt.py`, section 6), that `--resume` is settled before a
launch starts or joins anything (`test_launch_resume.py`, section 4), and that a
mistyped launch flag leaves a trace instead of
evaporating (`test_launch_errors.py`, section 10a).

**The JS suites' `node_modules` is on C:.** The project's `node_modules` is a
directory junction to `%LOCALAPPDATA%\orchestrator2-node_modules\node_modules`
(made 2026-12-17; a `README.txt` beside it says what it is and how to remake
it): D: is a spinning disk the machine's video jobs keep saturated, C: the
NVMe drive (checked: `Get-Partition` puts them on different physical disks),
and jsdom's 1,840 files loading from D: made the JS suites crawl. `node`
resolves through the junction to the real path, as does the mutation
sweep's copy (`make_scratch` copies what the junction points to), and git
ignores it either way (`node_modules/`). **Don't run `npm install` in the
project:** npm does not install through a junction -- it removes it
("Removing non-directory") and makes a real folder on D: in its place.
`python tools/npm_install.py` runs npm where the junction points, with the
project's `package.json` and lock copied there (each brought back if npm
changed it: npm rewrote the lock's stale name the first time), and remakes
the junction if it is missing, points elsewhere, or npm replaced it.
On a machine without the junction a plain `npm install` still works, on the
project's own drive.

Both interpreters need the dependencies in `requirements.txt`. `textual` is
listed there but only the session-picker TUI uses it; `test_move_directory.py`
runs a subprocess with `textual` blocked to prove the rest of the code still
works without it, because it once silently did not.

**Convention:** pytest-asyncio is *not* installed. Async tests define an inner
`async def go(): …` and call `asyncio.run(go())`.

**A bound that is there only so a hang fails is `hubkit.HANG_S`** (60 s), not
a couple of seconds: starved of the GIL (`tools/stress.py`), the thread hops
of a 10 ms worker call took past 2 s. A bound a test expects to run out stays
short.

**A test makes up the hub's time, never the time module's.**
`tests/hubkit.py`'s `a_hub_clock(monkeypatch, at)` replaces `server.time`,
for the test, by the time module but for a `monotonic` that reads a list
the test moves (with `sleep_moves=True` server's `sleep` moves it too, at
once, rather than sleeping), and `a_hub_time(monkeypatch, time=...)` any
other of its functions -- server's, or with `of=` another module's of the
hub: the tests of `file_replace`'s retries count its waits with
`a_hub_time(monkeypatch, of=file_replace, sleep=...)` (`tests/refusals.py`).
Only the module made up reads them: asyncio's loop, pytest and every other
module and thread keep the real clock and the real `sleep`. Patching the
time module itself (`time.monotonic`, or `server.time.monotonic`, the same
object unless one of these replaced it) makes up every module's clock:
stood still, an `asyncio.sleep` or a `call_later` on a loop never ends; and
a `sleep` made up to count one module's waits counts every thread's,
ending each at once.

**The bridge's clock, too, when a test holds that a window has not yet
lapsed.** `hubkit.a_bridge_clock(monkeypatch)` makes up `sdk_bridge`'s
`monotonic` (`a_hub_time`) and gives it an `asyncio` that is the module
itself for every name, looked up as asked for, but for the waits measured on
the clock: each `sleep`, and each `wait_for`'s and `wait`'s timeout, ends
only when the test moves the clock past it (`await clock.move(seconds)`).
So a settle, a quiet or a grace lapses when the test says, however late its
thread runs: on the real clock, a test starved of the CPU (`tools/stress.py
--mode gil`) saw the window lapse between its own steps, and the bridge did
what a real lapse calls for. `wait_for` is what asyncio's has been since
3.12, `asyncio.timeout` around an await in the caller's own task (the SDK
opens its task group in whichever task calls `connect()`): the task is
cancelled when the clock passes the timeout and `TimeoutError` raised in the
cancel's place -- unless a cancel of the caller's own came too, which stays
a cancel, as `cancel_and_join` relies on. `asyncio.timeout` and
`timeout_at` refuse, so the bridge's first use of one fails a test on the
clock rather than measures a window on the real clock again; the bridge uses
no `call_later`. A move first lets what is ready run at the clock as it was
(a task made just before the move begins its wait then, as on a real clock),
then ends the waits due in the order they are due, the clock reading each
time as it does and never going back, and after each lets the loop run --
and waits for the bridge's threads (`to_thread`, counted) to come back,
so that what a thread hands back waits again at the clock's reading as it
was, not one moved on meanwhile. Every positive wait ends later than it
began, and a move ends what is due within `SLACK` (1 µs) of its target: the
bridge's own arithmetic on the clock's floats (a window less what passed)
can put a deadline an ulp past it. 10,000 waits in a row that each pass less
than that are a spin, and fail the test rather than hang it. The clock is
made before the bridge, which stamps it from its start; a test on it moves
the clock past every wait it lets run out, a settle after the last turn
included, and asserts what it expects done right after the move, as
everything due has run by then. Its own sleeps, `cli_stream.send`'s gaps and
asyncio's loop keep the real clock. `tests/test_bridge_clock.py` pins what
it promises.

**No test shows a window.** `tests/conftest.py`'s `_no_window_shown` sets
`ORCH2_NO_DIALOG` for every test, and so for every process a test starts,
under which the hub shows no window at all (`_no_window`: its one dialog,
`_show_error_dialog`, and its one way to open a browser tab,
`_open_in_browser`, ask it themselves, rather than each caller; the
browser opens did not, so a process a test started could open a real
tab: Opus review of `d6364fe..e2e3bbc`), and makes user32's message
boxes and `webbrowser`'s opens fail the test (one reached in a thread
fails it at teardown); a test of the dialog path stands in a `_show_error_dialog` of
its own. `tools/mutate.py` gives every run the variable too. A mutant of
`detach-identity` once sent a `--detach` launch down a refusal that shows
a dialog, and it waited on the user's desktop. Two more suite-wide guards
of the same kind: no test, nor any process it starts, writes the record a
real failed launch leaves beside `server.py` (`_no_real_launch_record`:
`ORCH2_LAUNCH_ERROR_LOG` and `server.LAUNCH_ERROR_LOG`, a file of each
test's own -- a made-up replacement that cannot go on writes it before it
tells its old hub), and none starts with another's restart notice
(`_no_restart_notice`). Nor does a test leave a file's lane working
(`_file_lanes_settled`, §3 `file_replace.py`): what it asked on an event loop
is made before the next test starts, and a removal that failed for good is
not taken for made by the next. Nor does a test bind the default port, the
developer's own hub's, on IPv4 or `[::1]` (`_no_bind_of_the_default_port`,
§4 "A launch binds its port before it looks"): a test of a launch on that
port stands in a bind of its own. Nor does a test read or write the user's
title index, rename pins or integrity index (`_indexes_of_its_own`: a folder
of each test's own in pytest's temporary directory, the tables read afresh,
`tests/test_suite_guard.py`): until the Fable review of `2c86ec6..a17e5f7`
a test that renamed a session through the real lookup
(`test_move_directory.py`) pinned a transcript of its temporary account in
the user's own pin file. Nor does a thread a test leaves working -- the
lifespan's warm scan of the disk sessions, which flushes the title index --
once the test's own paths are put back: between tests and after the last
they are the suite's own (`_no_index_of_the_users`, session-wide and never
put back; until the Opus review of `a17e5f7..d76eedf` they were the
user's).

Run with the interpreter that has the SDK installed.  **Use the C: one**:
D: is a spinning disk and C: is NVMe, so the same suite takes ~4 min there
against ~7 min on D:, and `import server` alone costs 0.4 s instead of 12 s
cold.  Both interpreters are Python 3.14 with the same dependencies but
Playwright (below); see resolved-issues.md, "Launching was slow because the
interpreter lived on a hard disk".

```
"$LOCALAPPDATA/Python/pythoncore-3.14-64/python.exe" -m pytest tests/ -q
```

**The Playwright tools** (`tools/measure_tab_memory.py`, `measure_tab_cpu.py`,
`profile_idle_tab.py`, `probe_*.py`) need `playwright` and `psutil` (and
Pillow, for `--over-http`), which the suite's interpreter above does not
have. Two here do, both Playwright 1.61.0: `C:\python314` -- on the NVMe
drive; use it -- and `D:\python314` (checked 2026-12-17). Each Playwright
expects its own Chromium build (1.61.0: revision 1228, Chrome 149), kept per
user in `%LOCALAPPDATA%\ms-playwright`, so one install serves both:
`C:\python314\python.exe -m playwright install chromium`, again after
upgrading Playwright. Until 2026-12-17 only revision 1248 was there (Chrome
156, another project's Node Playwright's), and every tool that calls
`launch()` failed ("Executable doesn't exist"); `measure_tab_memory.py`
worked, as it launches the newest full Chromium there by its path
(`_chromium()`), still 1248.

(In Git Bash; the profile directory is not named here, as it is not the same
on every machine this runs on -- `C:/Users/inhah/...`, written here before,
does not exist on the current one.)

**The mutation sweep works in a copy.** `tools/mutate.py` undoes one part of
a fix at a time and checks that a test notices. Until 2026-10-02 it wrote each
mutant into the live tree and put the original back afterwards. That cost a
file: a backup taken during a sweep captured `copy_session.py` with a mutation
in it, and when the file was later deleted by accident, the backup restored
the mutant. A live tree has other readers too. The hub serves `static/` fresh
to every tab that loads, so a tab reloaded during a sweep of `app.js` ran a
mutant. And the restore wrote back the file as it was read at the start,
undoing any edit made to it while the sweep ran.

Now a run copies the project and works there:

- **What is copied:** what git tracks, the untracked files it would add, and
  `node_modules`. Ignored files stay behind, including a 170 MB log and a
  stray `nul`.
- **Where it goes:** the system temp directory, or `ORCH2_MUTATE_SCRATCH`.
  Here that is the NVMe drive, outside what backups cover. A location inside
  the project is refused.
- **Cleanup:** the copy is deleted on the way out, interrupted or not. A run
  killed outright can't delete its own copy, so each run first deletes any
  copy (`orchestrator2-mutate-<pid>-…`) whose process has gone.
- **No stale bytecode:** Python runs with `PYTHONDONTWRITEBYTECODE` and the
  copy has no `__pycache__`. Python trusts a cached `.pyc` whose recorded
  source mtime (whole seconds) and size match, so a mutant the same size as
  the version before it, written within the same second, could otherwise run
  the old code. Compiling every module from source costs under half a second
  a run.
- **Each mutant changes one thing:** it is written whole from the original,
  with the original's line endings. The file is put back byte for byte for the
  next target in the same copy.
- **Old leftovers:** a `<source>.mutbak` in the project means the old in-place
  sweep was killed mid-mutation, so the source beside it may be a mutant. A
  run refuses to start until that is resolved.
- **A mutant that would fail everywhere is not run:** a Python mutant that
  does not compile (compiled, not only parsed: a `break` outside a loop
  parses), or that uses a name pyflakes finds undefined in it but not in the
  original, fails every test that loads the file, so its being caught proves
  nothing. It is reported as a survivor, with the reason. Eight of the
  project's own mutants were like that when this was added (2026-10-21), one
  of them hiding an untested fallback. Without pyflakes only the compile check
  runs, and the sweep says so. A JavaScript mutant is only parsed, as the
  page parses a `<script>` (node's `vm.Script`, not `node --check`, which
  assumes a CommonJS module and passes a top-level `return`), and refused if
  it does not parse; nothing checks its names. A target whose own source does
  not compile or parse, or a mutant node cannot check (node missing, or
  failing for reasons of its own), is run unchecked, the output says so, and
  the run goes on.
- **Its output is UTF-8:** run as a program (`cli`), it writes stdout and
  stderr as UTF-8 whatever they are. Windows gives a pipe or a file cp1252,
  where a mutation name with "✕" raised `UnicodeEncodeError` mid-sweep and the
  summary was lost (2026-12-15). A failing baseline's output is read as UTF-8
  (node; a Python suite told so), else in the locale's encoding, which is what
  a Python suite writes its pipe in (`_decoded`). The suites themselves run
  with the environment they were given: forcing their stdio to UTF-8 would
  change what a test that reads a subprocess's output sees.

The suite does not depend on which drive it runs from. One test did (it
expected `D:` in a path Windows resolves against the *current* drive), and was
fixed so that it could run from the copy. `tests/test_mutate_tool.py` (55)
drives the tool against small throwaway projects. Its mutation target,
`mutate-tool` (95), sweeps the tool itself.

**A failing baseline tries nothing.** A target whose suite fails on the
original prints `BASELINE FAILS` and none of its mutants is run. The overall
count leaves them out, the summary names the target, and the run exits 1.
(Until 2026-12-21 the count took them as tried, and all but one as caught.)

**Sweeping only some mutants.** A whole target can take hours at idle
priority (`restart-handover` has about 150 mutants), and agents kept writing
throwaway drivers to sweep a part of one. The tool takes the choice itself
(`select`):

```
python tools/mutate.py restart-handover:43-74              # by index
python tools/mutate.py restart-handover:40-80,86-91,94 restart-hint:2
python tools/mutate.py restart-handover --name "port"      # by name
python tools/mutate.py --name "called off" --name stamp    # any target
python tools/mutate.py --changed-since main~3              # what changed
python tools/mutate.py restart-hint --changed-since HEAD   # uncommitted
```

- **By index:** `TARGET:INDICES`, numbered from 1 as the sweep prints them:
  single indices, ranges, comma lists. A target named twice gets both
  choices; named alone as well, it is swept whole. Indices drift when a
  mutant is inserted, so for anything kept, prefer names.
- **By name:** `--name TEXT` keeps the mutants whose name contains it, in any
  case. It may be given again, and keeps those that match any one.
- **Changed since a revision:** `--changed-since REV` keeps three kinds of
  mutant: those added or changed in the tool's tables since REV (its name,
  anchor or mutant, or its target's source or suites named anew), those
  anchored on a line of the source that differs from REV's, and those whose
  anchor no longer appears exactly once (a change may be what lost it). The
  working tree counts, committed or not, and a file git did not have at REV
  is changed throughout. The tables are built with `+` and `+=`, so the tool
  at REV is run to read them (`_targets_at`): every version only defines
  things unless run as a program. It does not choose mutants beside a
  changed line, nor any for a changed suite or test helper, though either
  change can let mutants survive. It names each changed suite and its
  targets instead, and each changed helper (a file under `tests/` not named
  as a suite, `test_*.py` or `*.test.js`: `hubkit.py`, `conftest.py`), so
  whoever reads the result can sweep those targets whole. The project may
  lie below its repository's top, and a `diff.interHunkContext` setting does
  not widen what counts as changed.
- **Each choice narrows the one before:** targets and indices, then names,
  then changes. With no target named, the choice is made from every target,
  and a target left with nothing chosen is not swept; one the names left
  nothing of is not looked at for changes, nor its suites named.
- **Strict:** an unknown target, an index out of range (or 0, or a range
  that runs backwards), a `--name` that matches no mutant, a revision git
  does not know (any other failure of git is said in git's words), or a
  choice of nothing at all is an error (exit 2) before
  anything is copied or run, never a "0/0 caught". A narrowed run lists
  what it chose before the sweep and again under its summary: each target
  as `label:1,3-4  (3 of 6)`, which can be pasted back as an argument, then
  each mutant by index and name. A target's heading and count say which of
  its mutants were tried. A run that narrows nothing prints what it did
  before; only a target named twice, once swept twice, is now swept once.

**Starving the tests on purpose.** A test that passes only when it is given
the CPU on time passes when run alone, and fails now and then in a full run
at idle priority on a machine busy with other work, where nobody can make it
fail again. Three were found in a row on 2026-12-19 (resolved-issues.md: the
loop watchdog's stall test, and the restart hand-over's port tests twice),
each by a throwaway plugin that starved the tests on purpose.
`tools/starve.py` and `tools/stress.py` are those made permanent.

`tools/starve.py` is a pytest plugin that does nothing unless loaded and
asked (`-p tools.starve`, from the project's root). It has two kinds of
starvation, used one at a time:

- **GIL** (`--starve-gil`, `--starve-interval S`, default 0.2,
  `--starve-phases`, default `call`): through each test's call, a thread
  of the test process spins in pure Python and the GIL's switch interval
  is 0.2 s instead of 5 ms. Each time one of the test's threads comes back
  for the GIL after a blocking call, it may wait up to 0.2 s, and never
  less than a tick of the Windows timer (15.6 ms), however small the
  interval. Nothing outside the process is loaded: this is what a busy
  machine does to a test's threads, without the busy machine. After each
  phase the thread ends and the interval is put back. Three things are
  left unstarved, each for what it cost starved:
  - *Setup and teardown*, unless `--starve-phases` names them. Each
    `tmp_path` and `mktemp` scans the session's temporary directory with
    one blocking call per entry, and the directory gains entries with
    every test. Starved through setup, this suite's tests took 10 to 30 s
    each, more as the run went on, against a few milliseconds.
  - *Imports and pytest's own code*: the spinning thread pauses while
    another thread is inside `importlib`, or the innermost of its frames
    not the standard library's is pytest's (it looks every 5 ms): pytest's
    `mktemp` waits in its own loop, or in `Path.mkdir` beneath it, and a
    test's thread waits in `Event.wait` beneath the test's code. A thread
    of the standard library's alone (a server a test started) counts as
    the test's. Neither imports nor pytest's code is a test's, and both can
    be thousands of blocking calls. A module that lists the installed
    distributions' entry points stats each one's metadata, and one such
    import starved took minutes. A `mktemp` that a test's code asks for
    (this suite's conftest makes its `hub-state` directory so) scans the
    session's temporary directory; 2,700 tests into a run, one took
    minutes starved. (Until 2026-12-20 only the innermost frame was
    looked at, so pytest's code waiting in the standard library's was
    starved: Opus review.)
  - *The making of a phase's report*: pytest's formatting of a failure
    stats a file for each loaded module, and one starved report took
    minutes.

  What it costs, measured on this machine: at 0.2 s a test pays 1.5 to
  3 s for a handful of blocking calls (path resolution), so a file of 50
  tests takes minutes and the whole suite 3 to 4 hours. At
  `--interval 0.01`, below the timer's tick, each blocking call still
  waits about 15.6 ms, three times the default interval, and a test pays
  about 0.4 s. Use 0.01 for the whole suite (roughly half an hour to an
  hour) and 0.2 for a file or a test. `--starve-interval` and
  `--starve-phases` without `--starve-gil` are refused: they would starve
  nothing, and the passes would look like starved ones.
- **Cores** (`--starve-cores N`, `--starve-cpu C`; Windows): from the
  first test to the session's end, the test process is pinned to one
  logical CPU (by default the last it may use) at idle priority, and N
  processes spin there at idle priority too. The hubs and CLIs the tests
  start inherit both. The tests get about 1/(N+1) of that CPU, and none of
  what the machine's other work wants. Collection, every test module's
  imports, is no test's and goes unstarved: it would take N+1 times as
  long on every run. A CPU the tests may not use is refused before then,
  as an option. At the session's end the spinners are killed, each
  whatever becomes of the others, and the process's affinity and priority
  are put back; a spinner that will not die within 10 s is then an error.
  A test process killed outright takes its spinners with it: each is in a
  kill-on-close job of its own (`proc_guard.SessionJob`) that only the
  test process holds, and each also exits by itself once its stdin, a pipe
  from the test process, closes. The spinners have no console
  (`DETACHED_PROCESS`), so each has no `conhost.exe` either. Each is the
  interpreter itself (`sys._base_executable`): a venv's `python.exe` is
  only a launcher, which runs the interpreter as a child of its own, given
  a console of its own; its pid, job and CPU time were the launcher's
  (Opus review; the same launcher as `--detach`'s, §10a, which proves
  itself instead, as it needs the venv's packages and a spinner none).

**Not both at once.** The plugin refuses `--starve-gil` with
`--starve-cores`, and the runner has no such mode, because together they
starve less than GIL alone. Pinned to one CPU, the spinning thread can
take the GIL only by preempting the test's thread during a call too quick
to block it (a stat, a socket read with data waiting), and Windows does
not let it, at any priority. Measured 2026-12-19: 200 stats took 0.00 s
pinned against 21.6 s with the thread free to run elsewhere, and 20
hand-offs between two of the test's threads 0.00 s against 4.1 s. Raising
the spinning thread to above normal, then highest, changed nothing. Only
real waits, a sleep say, left it room. In a run of the seven timing-sensitive
files both ways at once, the spinning thread had 46 s of CPU against
2,512 s with GIL alone, and none of the six tests that fail GIL-starved
failed. The earlier entries in resolved-issues.md that count runs "with both"
therefore prove less than they seem.

`--starve-report FILE` appends a JSON line per test (outcome, and duration
from setup to teardown) and one naming the spinners, as the first test
begins. The runner reads it.

`tools/stress.py` runs the given tests K times under each mode asked. Each
run is one pytest process at idle priority through `tools/lowprio.py`. The
modes take turns, so a change in the machine's load falls on all of them
alike:

```
"$LOCALAPPDATA/Python/pythoncore-3.14-64/python.exe" tools/stress.py --runs 10 --mode none,gil,cores tests/test_busy_port.py
"$LOCALAPPDATA/Python/pythoncore-3.14-64/python.exe" tools/stress.py --runs 1 --mode none,gil --interval 0.01 tests/
```

The second command runs the whole suite once unstarved and once
GIL-starved, at the interval a whole suite can afford. The runner prints
a line per run as it ends. Then, per mode, it
prints how many runs failed and how long a run and its tests took (medians,
and against the first mode), and each test that failed in any run, with
its passes and median duration under each mode. **Read the durations**: a
mode under which they did not grow starved nothing, and its passes prove
nothing. A run fails if a test in it failed or errored, pytest exited
non-zero, it timed out (`--timeout`, default an hour; its whole process
tree is killed), or a spinner outlived it. Such a spinner is killed by its
pid and creation time, never a process that got the pid since. Each run
is started suspended, put in a kill-on-close job only the runner holds,
and only then let run: whatever it starts, however and wherever (a
process a test detached, one whose parent exited), is in the job, and is
killed when the run ends or times out, or when the runner itself is
killed outright or interrupted. Until 2026-12-20 a run's tree was found
by walking it from lowprio.py, which missed such processes, and a runner
killed outright left its run going on unseen, spinners and all, to its
end (Opus review). A failing run's output is kept in
`%TEMP%\orchestrator2-stress-*`: pytest's output, lowprio's log and the
report, with `summary.json`, which is written after every run, whole
beside it and renamed over it (`file_replace.write_whole`): a runner
killed outright leaves the summary of the runs it finished. Runs cut
short, by Ctrl+C or an error in the runner, keep their output too, the
run under way's with it, which is not counted. A run pytest refused (exit
4, no test run: an option it or starve.py does not take) ends the runner
at once, with pytest's message and exit status 2, rather than failing
every run alike. The last line printed is the verdict, whatever
happened, and the exit status is 1 if any run failed or the runs were cut
short.

Reach for it in three cases: a test failed once in a full run and passes
alone; a new test waits on threads, subprocesses, sockets or timers; or
such a test was just fixed, and the fix must be shown to hold (N of N
under each mode, durations grown). A test that fails only when starved
assumes its threads are given the CPU on time. The hub shares the machine
too, so the fix is in what the test or the code waits for, not in a longer
wait. `tests/test_stress_tool.py` (39) checks the tool, and the
mutation targets `starve` (39) and `stress` (27) sweep it. Three of
`starve`'s mutants, which leave a priority unset or not put back, are
caught only when the sweep runs outside `tools/lowprio.py`: under it every
process is idle already. The tool's own tests time nothing the scheduler
decides: whether the GIL starver pauses is read from its thread's frames,
and which code a thread runs from frames made of real code's file names.
Until 2026-12-20 two of them compared the time blocking calls took each
way, which an idle test process on a busy machine, or one run by the tool
itself, can lose to the scheduler (Opus review); they pass under every
mode of the tool now (`stress.py --mode none,gil,cores`).

---

## 10a. Startup failures must be visible

`orch2.bat` launches the server via `start /MIN` + `tray_minimizer`, which
gives the process a real console and then hides its window. Anything written
to stderr before logging is configured therefore goes nowhere a human will
look — and argparse errors are exactly that: `parse_args()` runs before
`--log-file` has been read, and exits 2.

So `main()` parses through **`_parse_args_or_report()`**, which tees argparse's
stderr into a buffer and, on a non-zero exit, calls `_report_launch_failure()`:
append the message plus the full command line to `launch-error.log` beside
`server.py` (`LAUNCH_ERROR_LOG`; `ORCH2_LAUNCH_ERROR_LOG` names another
file, as `tests/test_launch_errors.py` does for each test, and for the
servers it starts to fail on purpose -- a suite run in the live tree used to
delete the real record), and pop a dialog **only** when
`_console_is_hidden()`. The
dependency pre-flight (§4, Startup) reports through it too. The command line
and the message are written with the external password's value replaced
(`_shown_launch`: `--external-password X`, `=X`, a prefix argparse takes
for the flag, or a flag with "passw" in it -- a mistyped one is what fails
the launch; and X wherever argparse's message repeats it), and so is what
a `--detach` child said before it died (below). Until 2026-12-17 every
launch failure wrote it into `launch-error.log`, the `--log-file` and the
dialog.

A `--detach` launch hands off to a `CREATE_NO_WINDOW` child, whose console no
one sees. The parent captures the child's stdout **and** stderr in one temp
file and, if the child dies before its port answers, prints the last 20 lines
and logs them (`launch: the headless server ... exited`). A child that cannot
be started at all -- the spawn fails with the sockets and again without them
(`_start_handing_over`) -- is a failed start too: said through `_stop_launch`
(stderr, `launch-error.log`, the `--log-file`), exit 1, the launch's sockets
closed and the temp file removed (until 2026-12-18 it ended in a traceback
and left the file, empty, in `%TEMP%`).

**The port is the child's from the parent's bind on.** The parent binds the
port as any launch that serves does, before anything else (`main`, §4) -- and
holds it from then on, through the sign-in it waits for -- riding out
one held (`_port_for_launch`), joining the hub that comes up there (another launch's, still in
its splash) or, after `_JOIN_WAIT`, refusing to start where the port must be
kept (external access, `--trust-tailscale`, `--port` given), else taking a
port the system picks, said on the console and in the `--log-file`
(`launch: port P is busy (held by X), so the hub serves on port N instead`)
-- and `[::1]`'s beside it, both listening from their bind (§9), and hands
them to the child it starts (`_inherit_sockets`, as ⟳ Restart hands its replacement its
sockets, §9, but with no control channel and no "wait until I stop
accepting": the launch accepts nothing on them, and waits for the
child). The child, taking them (`_take_handed_sockets`; only a restart's
replacement or a child holding a launch key does, never a launch a stray
variable names sockets for), asks no hub on the port -- what answers there
is itself -- binds nothing, and serves them. Connections that arrive before
it serves wait in the backlog. So no other program can take the port in
between, and the child never ends up on another port. A probe meanwhile --
another launch's `_probe_hub`, this one's `_detached_child_serving` --
connects into that backlog and waits out its timeout rather than being
refused, and each connection it gives up on the splash answers, quickly,
once it serves; a launch started then waits a few seconds longer, and joins
the hub once it is up rather than start a second one. A child stuck before
its splash holds the port as a hung hub would, which its launch reports
with the child's pid. Both accepted (Opus and Fable reviews): a port bound
and not listening, which probes would find refused, is one Linux lets
another program bind beside (§9, "The port is the hub's alone"). Where the sockets
cannot be handed over (not made inheritable, or a spawn that refuses the
handle list), the parent starts the child without them
(`_start_handing_over`; a restart never does, above), with the warning that the port is unguarded until
the child binds it. A child that was handed nothing, or could not take
what it was handed, binds that port again itself -- and only that port:
held by then, it stops, saying why and what holds it (`main`, `detach_child`), which the
parent relays as a failed start. It never moves to another port, nor joins
a hub there: its launch opens that port alone, and a child elsewhere was a
hub at an address nothing served, and one that joined a hub and exited 0
was reported as a failed start (Opus and Fable reviews). Until 2026-12-18 the
parent bound the port, let it go, and the child bound it again: another
program could take it in that moment, the child then went on to a random
port, which the parent could not follow (for a day it did, by reading the
child's "starting on" line out of its output -- the Opus review's altitude
finding replaced that with the hand-over); and a second `--detach` launch a
few seconds after a first found the first child's splash on the port, no hub
yet, and gave its own child another port at once: two hubs, the second
undiscoverable (that review's other finding).

The parent then opens the browser once what answers on the port proves it is
this launch's child (`_detached_child_serving`); until 2026-12-17 it took
anything that accepted a connection for the child. The parent hands the
child a key of its own (`ORCH2_LAUNCH_KEY`, 32 random bytes, which the
child takes out of its environment first thing in `main`, so nothing it
starts inherits it), and the child answers a challenge from this machine
with `X-Orch2-Launch-Proof`, an HMAC under the key of the nonce and the
address it was reached at (`_launch_proof`): its splash (`_splash_proof`)
and, once that has handed over, its middleware (`_proofs_for`), on whatever
it answers -- a refusal under `--lan-trust off` too. With the port handed
over, the proof is how the parent knows the child serves, and where to open
it; and it still keeps out a listener on `127.0.0.1:<port>` beside the
child's, where a system lets one bind (BSD's `SO_REUSEADDR`, §9). (Opus and
Fable reviews: a pid compared had stood for it, but a Windows venv's
`python.exe` is a launcher whose pid is not the interpreter's.) The parent
asks with a 2 s timeout, and again until its wait is over: the splash
serves each connection by itself (§4, "The startup splash serves each
connection by itself"), so no other connection holds its answer up, and
waits for the request as long as a busy machine may hold it up
(`_SPLASH_WAIT`). Beside its proof the child says where to open the browser at it
(`X-Orch2-Browser-Host`, `_launch_headers`: `localhost`, or `127.0.0.1`
when it holds no `[::1]` of its own -- `_browser_host`, §9, "The port is the
hub's alone"), and the parent opens it there (third Opus review: the parent
had asked `[::1]` itself, `_browser_address`, while a launch that joined a
hub opened `localhost` unasked; now every launch opens where the hub says,
and that second probe, with its own reading of a timeout, is gone). The
child joins no hub, so one that exits at all before serving failed to start,
and is reported so. The parent waits `_DETACH_START_WAIT` (20 s) for it, its
last look one begun once the wait is over (`_tries`, §9, "Every wait"), and
whether it has ended asked once more after that look, so that one that
ended during it is reported as failed to start, its output with it; not
answered by then, the child alive and the port its own, it is slow or
stuck, and the parent says so, with the address at `127.0.0.1`, opening
nothing. Tests: `tests/test_detach_identity.py` (two real processes: the
parent hands, the child serves, and a probe binding the port as another
program would never can; the parent's side and the child's, a held port
ridden out, a hand-over refused, and a child without its sockets binding
the port again or stopping); mutation target `detach-identity`. Until the child serves,
its stdout is that file, line-buffered (so a notice lands before the
traceback that follows it) and in the code page's encoding, so a character
the code page lacks -- a session's title in another script, a
`--config-dir` -- is written escaped (`errors="backslashreplace"`, as
stderr does) rather than raised (Opus review: it ended the child before it
served). Every launch's stdout escapes so, not only the child's (`main`,
first thing): any launch's written to a file, a pipe or the null device is
in the code page's encoding too (Opus review of that fix). Once the
port answers, which the splash pre-server makes happen right after the
pre-flight, the parent has gone and nothing reads the file. So the child, told the file's
path in `ORCH2_DETACH_OUTPUT`, calls `_release_detach_output()` as soon as the
splash listens: fds 1 and 2 go to the null device (the CRT's `dup2` repoints
the std handles too, so the Claude CLI inherits valid ones) and the file is
deleted. Otherwise every console log record of a hub's lifetime piled up in
`%TEMP%`, one file per launch. It keeps the file if the splash never
answered, as the parent is then still waiting on it. After the release, the
`--log-file` is the record: `_setup_file_logging` hooks uncaught exceptions
of the process and of its threads, and `main()` gives the file handler to the
`uvicorn` logger, which uvicorn's own config stops from propagating (its
errors, an ASGI app's traceback among them, had never reached the file).
Without a `--log-file` a detached hub keeps no record, as before, when its
only record was a randomly named temp file nobody knew to read.

The child's command line (`_detach_child_argv`) is the user's own flags, but
the external password's (which go in its environment: §9, "The password: best
in a file"), then
what the launch resolved: its port, `--skip-auto-login`, its directory, the
session, the agent name and the account -- and `--auto-shutdown` only when
the launch resolved it on (`--detach` turns it on unless
`--no-auto-shutdown`). Until 2026-12-17 it was appended whatever the launch
said, so a hub started with `--detach --no-auto-shutdown` ran with both on
its line. It did what the user asked -- `parse_args` lets
`--no-auto-shutdown` win -- but the line said two things. An in-place
restart (`api_restart`) passes the flags on but `--auto-shutdown`, which it
says again only if the hub resolved it on: `--open` and `--detach`, which
turn it on, are not passed on (review, 2026-12-17: a hub launched with
`--open` lost its auto-shutdown on its first restart), and an older
`--detach` child's line carries it beside the user's `--no-auto-shutdown`,
which that child's next restart then says alone. Tests:
`tests/test_launch_flags.py`; mutation target `launchflags`.

`_console_is_hidden()` is deliberately narrower than `not _console_is_visible()`
(which the picker uses for a different question — "can a TUI be seen here?").
It requires a console to *exist* and be hidden. "No console at all" — a piped
run, a test, CI — is not a human at a launcher, and a modal dialog there hangs
the process until someone clicks it. That is not hypothetical: the first
version of this used the looser test and wedged a piped run until it was
killed. `_show_error_dialog()` uses `MessageBoxTimeoutW` for the same reason,
and `ORCH2_NO_DIALOG=1` disables it outright for automation -- it and every
browser tab the hub would open (`_no_window`).

Why this earns a section: the silent failure did not merely hide itself, it
*misattributed* a real bug. A typo'd `--noresume` evaporated, the user
reasonably assumed the session they were then looking at was the one they had
just launched, and a stale-queue injection (§6, `resolved-issues.md`) got
explained away as a flag doing something. An invisible failure is worse than a
loud one because it gets credited to whatever happened next.

## 11. Operational notes

- Any Python edit needs a `python server.py` restart (or the lobby's ⟳ Restart).
- Any `static/` edit needs a browser hard refresh — these files are cached, and
  a stale frontend against a new backend is a recurring source of confusion
  (see `known-issues.md`, "Frontend/backend version skew").
