# Known issues / tech debt — orchestrator2

What is still open: unsolved bugs and technical debt. Each entry ends by
saying what its fix is blocked on -- a decision of the user's, a
dependency, a date, something only the user can do -- or that nothing
blocks it. Once an issue is settled, its entry moves to the top of
`resolved-issues.md`, the log of every issue fixed or otherwise settled,
saying how. An entry split off one there names it as its history.

Mutant numbers in an entry are those of `tools/mutate.py` as it was at the
commit the entry was written in (the count of anchors beside them says
which list): a mutant inserted since shifts the numbers after it, as
f009327's did to f9852f8's ("40 to 80" there is 41 to 81 in f009327's
list, whose entry says 91, 95 and 96). To sweep a mutant an entry names,
give its name rather than its number: `tools/mutate.py <target> --name
"<words of its name>"` (design.md §10, "Sweeping only some mutants").

## Before a hub's first start, a program on its port is talked to by the browser — KEPT, the user's choice (2026-12-18)

Another user's program that takes the hub's port (8420) before the hub's
first start is what the browser talks to when the user opens
`localhost:8420`: it can show a page that looks like the hub's and read
what is typed into it, and it is sent every cookie the browser keeps for
`localhost`, the sign-in cookie among them. A launch sends it nothing,
since it cannot prove it holds the local token, but a browser cannot ask
for that proof. A ⟳ Restart no longer opens such a window (it hands the
port on and never lets it go), and a hub warns at startup of a program
that holds `[::1]` before it. On a machine with one user it is nothing.
design.md §9, "A restart never changes the port, and never lets it go".

**Blocked on:** the user's decision. The user chose on 2026-12-18 to keep
this window; the one fix, TLS with a certificate the user's browser trusts
(a local CA, as `mkcert` makes), is a design of its own. History:
resolved-issues.md, "A program that takes the hub's port while no hub
holds it is talked to by the browser".

## .pytest_cache in the live tree cannot be removed without an administrator — OPEN (2026-12-17)

The directory was made by another account's SID, most likely this drive's
earlier Windows install, and has an ACL of its own that admits neither this
account nor Users. So every pytest run in the live tree warns
`PytestCacheWarning: cache could not write path ...` (the run itself
passes; `--lf` and `--ff` have no cache to read). Git no longer looks
inside it (`.gitignore`). Still unreadable on 2026-12-21. Removing it needs
the DELETE right its ACL withholds, so it takes an elevated prompt:

```
takeown /f "D:\visual studio projects\orchestrator2\.pytest_cache" /r /d y
icacls "D:\visual studio projects\orchestrator2\.pytest_cache" /reset /t /q
rd /s /q "D:\visual studio projects\orchestrator2\.pytest_cache"
```

The next pytest run makes a new one, this account's. Other directories on
D: made by that install the same way would be alike.

**Blocked on:** an administrator: the user, at an elevated prompt. History:
resolved-issues.md, ".pytest_cache in the live tree belongs to another
account".

## The external password is still in plain text in the hub's log and in its launcher — OPEN, for the user (2026-12-17)

Two copies outlived the fixes that stopped the hub writing it and taking
it on a command line:

* `orchestrator2.log` in the project directory (the running hub's
  `--log-file`; not tracked) still holds the "command line:" lines of
  launch failures from before 2026-12-17 that carry it as typed (24 on
  2026-12-21). Scrub those lines, or delete the file, once that hub has
  stopped -- and change the password if the file has been anywhere but
  this machine.
* The launcher, `D:\utils\orch2.bat`, still passes it with
  `--external-password` (checked 2026-12-21), so it is on that launch's
  command line, readable by every local process, while the launch runs.
  The running hub's own command line no longer has it. Give the launcher
  `--external-password-file` instead.

**Blocked on:** the user: the log is the running hub's to write until it
stops, and the launcher is the user's own file, outside the repository.
History: resolved-issues.md, "A launch failure wrote the external password
into the logs" and "The external password comes only from the command line
or an inherited environment variable".

## Limit records from before the per-session store are still read for model, effort, thinking and bell — OPEN, until 2026-12-25

A session's own model, effort, thinking and bell set are kept by its id now
(`session.save_session_settings`, design.md §4), so the record of a session
waiting on a usage limit no longer holds them (`limit_resume.SETTINGS` is the
binary alone). Kept there too, as they stood when the record was
written, they would undo a `/model` or `/bell` made while the session waits. A
record written by a hub from before that (the bell joined the store later the
same day, 2026-12-16) still has them, and nothing is kept by
that session's id yet, so `server._reopen_for_limit` runs the session on
them (`limit_resume.SETTINGS_BEFORE_THE_STORE`), though not as its own
(`_create_runtime`'s `unkept_settings`): such a record cannot tell the
session's own from the hub's of the day. Otherwise such a session would
reopen once on the hub's model. A record lasts at most `MAX_AHEAD_S` +
`LATE_S` (8.5 days), so no such record can be left after 2026-12-25. Then
delete `SETTINGS_BEFORE_THE_STORE` and `unkept_settings` with their use in
`_reopen_for_limit` and `_create_runtime`, the tests of them
(`test_a_record_from_before_the_store_reopens_it_as_it_ran`, the three
`unkept` tests in `test_settings_per_session.py`, the assertion in
`test_session_settings.py`), and their mutants ("a record from before the
per-session store loses the model it kept", "what an old limit record
says ..."). It is open only because that date has not come.

**Blocked on:** a date: 2026-12-25, after which no such record can be
left.

## A ghost turn taken back as a /rename's answer may already have said what a connect's first turn says — OPEN, for the user (found 2026-12-22)

When the first output of a ghost turn an `init` began is the answer to a
`/rename` (`_withdraw_ghost_turn`, design.md §6, "CLI-native commands are
an exchange, not a turn"), what `_begin_ghost_turn_if_needed` does once
per connect has been done for it: the notice that the CLI is finishing a
cut-off turn (`_unprompted_resume_pending`), the notifications the CLI
carried on resume (`_show_carried`), and the clearing of what the session
said when it was opened (`open_notices`). The answer comes between turns
after the turn the command waited behind, which did them already -- except
after an exchange that heard nothing at all for its whole wait
(`CLI_COMMAND_TIMEOUT_S`, 30 s), right after a connect that lets the CLI
finish a cut-off turn. If the CLI had none to finish, the notice then says
it is finishing one, and the carried notifications show at the answer
rather than with the turn that takes them to the model. No exchange in the
hub's log had ever run out of time (none of 38, to 2026-12-22). The fix is
one of two: do those three at a ghost turn's first output rather than at
its beginning -- for every turn the CLI starts by itself, which shows the
resumed-turn notice the whole first thought later than now -- or keep them
where they are and accept this.

**Blocked on:** the user's choice between those two.

## Five tests of a ghost turn's quiet fail starved of the GIL — OPEN (found 2026-12-22)

In `tests/test_background_agent_stream.py`:
`test_a_cli_with_a_turn_open_is_not_taken_for_idle`,
`test_ctrl_c_ends_a_ghost_turn_nothing_will_end`,
`test_a_ghost_turn_that_answers_the_interrupt_ends_on_its_result`,
`test_any_message_of_the_turn_shows_it_alive` and
`test_a_second_ctrl_c_counts_the_quiet_from_itself` fail in nearly every run
under `tools/stress.py --mode gil` (9 of 10 at `35ee9f7`, 2 runs; the same
under the follow-up to its reviews), and pass unstarved. Reproduce:
`python tools/stress.py --mode gil --runs 2` with those five node ids. Each
measures the bridge's real clock against windows the module's fixture sets
short (`INTERRUPT_QUIET_S` 0.3 s, `TURN_END_SETTLE_S` 0.2 s): it sends a
message every `QUIET / 3` and expects the turn kept, or waits `QUIET * 0.6`
and expects it still open. Starved, its own sleeps and sends run long, the
window lapses between them, and the watch (`_close_ghost_turn_if_quiet`,
`_cli_running_unseen`) does what a real lapse calls for: the code is right,
the test cannot hold its timing. The fix: drive these from a clock the test
moves, for `sdk_bridge`'s `time.monotonic` and its sleeps alone, as
`hubkit.a_hub_clock` does for `server` (design.md §10, "A test makes up the
hub's time"), so a window lapses only when the test says so.

**Blocked on:** nothing; it is the next task (see "Three tests of the
moment after a task's end fail starved of the GIL" below). Found while stressing
the follow-up to the reviews of `fe35d28..35ee9f7`.

## Three tests of the moment after a task's end fail starved of the GIL — OPEN (found 2026-12-22)

In `tests/test_cli_turns.py`:
`test_a_queued_prompt_waits_for_the_turns_the_cli_runs_by_itself` and
`test_a_turn_of_ours_waits_out_the_instant_after_a_tasks_end` fail in every
run under `tools/stress.py --mode gil` (3 of 3 at `9d2a10a`, 3 of 3 at
`b558626`, and 3 of 3 at `b6e63de`), and pass unstarved. Reproduce: `python tools/stress.py --mode
gil --runs 3` with those two node ids. Each starts the bridge's real settle
(`TURN_END_SETTLE_S`, set to 0.2 s by the module's fixture) and then sleeps
(0.1 s and 0.05 s) before routing the CLI's "running" and `init`, which
are what should hold the prompt. Starved, the sleep and the routing run
long -- the turn's prompt went 17 s before the task's turn ended -- the
settle lapses first, and the prompt goes, as a real lapse calls for: the
code is right, the test cannot hold its timing. The fix, as for the
entries around this one: drive them from a clock the test moves --
`sdk_bridge`'s `time.monotonic` and sleeps alone -- so the settle lapses
only when the test says so. The tests that 6698a7a added beside the
second one route the CLI's turn inside an await of the bridge's instead,
and pass starved.

The third, `test_not_when_the_turn_was_interrupted`, the same way with
bg-done's grace (`BG_DONE_BELL_GRACE`, 0.3 s by the fixture): it is to
lapse only after the `init` of the turn the CLI begins for the task, which
withdraws the ring, and starved it lapses first (the task's end at 9.4 s,
the `init` handled at 10.9 s, the ring at 10.5 s) and the ring goes. It
failed 1 of 3 whole-file runs at `e8a362c`, and alone 3 of 38 there and
0 of 38 at `4c547bf`, interleaved; with DEBUG logging, more work between
the messages, 19 of 20 at `e8a362c` and 7 of 8 at `4c547bf`: the same
test, as fragile at both. (The ring asks only `in_bg_wait`, not the CLI's
"running", which came before it there; with the real 10 s grace and the
`init` milliseconds after "running" that never matters.)

**Blocked on:** nothing; it is the next task, with the two entries beside it
(one clock the test moves, for `sdk_bridge`, closes all ten), after the
follow-up to the reviews of `9d2a10a..4c547bf` (resolved-issues.md, "What
the Opus and Fable reviews of 9d2a10a..4c547bf changed"). Found while
stressing the fix for "A turn of ours asks whether the CLI is free, then
awaits before it sends" (resolved-issues.md).

## Two tests of the stderr drain fail starved of the GIL — OPEN (found 2026-12-22)

In `tests/test_dead_cli_recovery.py`:
`test_a_crash_report_still_in_the_pipe_is_not_cut_off` and
`test_lines_arriving_during_the_drain_extend_it` fail in every run under
`tools/stress.py --mode gil` (3 of 3 at `7f17b81`, and 3 of 3 at
`16b3562`), and pass unstarved and under `cores`. Reproduce:
`python tools/stress.py --mode gil --runs 3` with those two node ids. Each
races `_drain_stderr`'s real quiet window (`STDERR_DRAIN_QUIET`, 0.3 s)
against a writer task that sleeps before each line (0.05 s, and
`STDERR_DRAIN_QUIET * 0.4`). Starved, the writer wakes late, the window
lapses with no line read, and the drain returns, as a real lapse calls for:
the code is right, the test cannot hold its timing. The fix, as for the
five tests of the entry above: drive these from a clock the test moves --
`sdk_bridge`'s `time.monotonic` and sleeps alone -- so the window lapses
only when the test says so.

**Blocked on:** nothing; it is the next task (see "Three tests of the
moment after a task's end fail starved of the GIL" above). Found while stressing
the follow-up to the Opus review of `60e71bf..7f17b81`.

## The hub exiting while a resume is on its way leaves the session stopped — OPEN (found 2026-12-22)

A resume after a usage limit is on its way (design.md §6, "What the hub
sends by itself is a `HubPrompt`, queued") from its timer's queueing it to
`run_turn`'s sending it. That is milliseconds, unless the turn waits out a
turn the CLI begins in that instant. Should the hub exit in that window,
the timer has already erased the record (`limit_resume.clear`, by
`_cancel_limit_resume`), so the hub's next start does not reopen the
session for it (`_restore_limit_resumes`). Since `HubPrompt` (the Opus
review of `5fb81d4..c30f0c5`) the resume waits among the queued prompts
even when the session is idle, so the queue file keeps it, and it is sent
when the session opens again -- but as the user's prompt (the file keeps
text), and only if something opens the session: a session reopened anyway
is resumed by itself only if the option is on for it without the record
(`_limit_on_open`). Otherwise it stays stopped by the limit until the user
looks.

Found by reading the code while handling the reviews of `9d2a10a..4c547bf`;
not seen in the hub's log. The fix: keep the record while the resume is on
its way (the timer cancels with `forget=False`) and erase it as the resume
leaves its way -- sent, dropped, or taken out of the queue by the user,
which nothing tells the bridge of now (`_on_their_way` reads the queue), so
the record would have to be judged against the queue wherever it is read;
and have the queue file keep a `HubPrompt`'s origin, so that the resume it
gives back is known for one on its way and the reopen's `_limit_on_open`
arms no second beside it (the file's format changes, read by older hubs as
nothing for those items).

**Blocked on:** a decision: it is new design (what the hub sends by itself
outliving the hub, in two records that must agree), found in a follow-up
confined to the reviews' findings and pushed unreviewed, so it is to be its
own task with a review of its own, after the next one (the test-moved
clock, above). The other half of this entry -- a resume or a wakeup on its
way going into the conversation a `/clear` started -- is fixed
(resolved-issues.md, "What the Opus review of 5fb81d4..c30f0c5 changed").

## `_between_turns` takes the turn's text, and nothing reads it — OPEN (found 2026-12-23)

`SDKBridge._between_turns(assistant_text, interrupted)` never reads
`assistant_text`; the worker loop unpacks it from `run_turn`'s result only
to pass it there, and `_after_unsent_prompt` passes `""`. Found while
making `_owed_after_turn` a flag (the Opus review of `5fb81d4..c30f0c5`,
which named only that). The fix: drop the parameter, and the worker's
`assistant_text` with it (`run_turn` keeps returning it); mechanical, but
it rewrites some 28 calls in seven test files (`test_cli_compaction`,
`test_cli_recycle`, `test_halt_surfacing`, `test_model_refused`,
`test_queue_drain`, `test_reconnect_bg_tasks`, `test_session_name`), each
of which is then to be stressed like any touched suite.

**Blocked on:** a decision: kept out of the round it was found in, which
was pushed unreviewed and confined to the review's findings; it fits the
next round that touches the worker (the test-moved clock, above).

## A foreground agent's steps show live but not after a reload — OPEN (found 2026-12-15)

`run_turn` draws every message of a foreground agent (one the turn waits on)
in the chat: its tool calls as top-level tool cards, like the session's own,
and its words as blocks of their own. History (`session.py`) renders only
non-sidechain records, so after a reload none of it is there. Needs a
decision: either draw a foreground agent's steps nested under its Agent tool
card, live and from its transcript (`subagents/agent-*.jsonl`) in history; or
draw only its result, as history does and as interactive Claude Code does.
Its words no longer join the session's streamed reply, nor the text the
API-error and sign-in checks read (they did until 2026-12-15: an agent's own
failed call marked the session's turn an API error). Background agents are no
longer drawn at all (resolved-issues.md, "A background agent held its
session "working", and Ctrl+C left it so for good"), which matches history.

**Blocked on:** the user's decision between the two ways of drawing it
above.

## A CLI that does not report its state cannot be kept from folding a prompt into its own turn — OPEN (2026-10-23)

What holds a prompt back from a turn the CLI starts by itself (for a finished
background task, a peer's message) is the CLI's own `session_state_changed`,
sent only by a build that knows `CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS` (see
design.md, "The CLI says when it is working"). A session given an older CLI
(`cli_path`) gets none, and has only the settle after a turn's or a task's end
(`_wait_out_cli_turn_start`), which covers the 20-80 ms before the CLI would say
"running" but not the seconds before its turn's first output. So a prompt sent
then can go into that turn, unanswered. (A turn of ours asks again just before
it sends, with nothing awaited between: for such a CLI that covers the settle
and a turn that has shown itself, not one yet to; resolved-issues.md, "A turn
of ours asks whether the CLI is free, then awaits before it sends".) The hub
says so once in the session (`_say_the_cli_is_wordless`) after a turn of ours
with no word from the CLI.
The fix is a newer CLI; a fallback (a task's end taken as the start of a turn
until its first output, as before 9cbf9ab) would be a second mechanism kept
for builds that may not be in use.

**Blocked on:** a dependency: the fix is a CLI build that reports its
state, which is the session's to be given (`--cli-path`), not the hub's to
supply. The fallback above would be a second mechanism, kept for builds
that may not be in use.

## Two `/model` tests failed on a slow run and on a quiet one, and nobody found why — OPEN (2026-10-21)

`tests/test_model_list.py::test_a_hanging_api_does_not_hang_the_command`
(blocked 53 s against a 2 s budget) and
`::test_a_second_show_moments_later_does_not_refetch` (fetched twice)
failed on 2026-10-21 in a full run from the loopback share, which took
2 h 20 min, and again on a quiet run outside the full suite. Nobody looked
into it, and they have not failed since: they pass in every full suite,
and the file passed 3 runs of 3 from `D:` on 2026-12-21. 53 s is far
beyond any load, so the fault may be the command's rather than the test's:
something `/model` waits on outside its fetch's budget that is slow only
where those runs were.

**Blocked on:** nothing. Running the file from the share, as another
machine runs this tree, is the first step. History: resolved-issues.md,
"Three tests fail on a slow or long run".

## Hidden tabs reconnect once a minute — OPEN (found 2026-10-02)

The hub's log on 2026-10-02 shows 1,237 tab reconnects by 15:00. Each hidden
tab cycles once a minute. The hub sees the socket close with 1001 (sent by
Chrome, not by the page, which closes its socket only from the prompt
watchdog). About 1.9 s later the page reconnects, reporting 1006 and "page
frozen meanwhile: yes". s7's tab did this 289 times in a day of being hidden.
Each cycle is a cheap resume, but it writes four log lines (the log is 168 MB
and does not rotate), pushes the session list to the lobby, and wakes the
page. Each cycle is also a chance for the race in resolved-issues.md, "A
session showed everything twice".

The cause looks like Chrome's freezing of background tabs, not anything the
hub or page does. Worth finding out before changing anything: whether Chrome's
energy-saver or Memory Saver settings change it, and whether the page could
stay connected through a freeze. Until then, the cheap mitigation is to log a
repeat of the same tab's drop at debug level.

**Blocked on:** nothing. The look into Chrome's freezing above comes first;
the repeat drop is still logged at info level (2026-12-21).

## A loop too late to run is never mentioned — OPEN (found 2026-09-27)

A restored loop whose wakeup is later than its own cadence (1 min–1 h) is
*paused*: left on disk and not run, which is right, because a plan that stale
should not run unattended. `_resurrect_scheduled_wakeups`'s docstring says
"opening that session is what surfaces it", but nothing does. No code reads a
paused record when a session is opened. So after a long shutdown the loop is
simply gone, with nothing in the session to say so; the only trace is a log
line. Now that a restart actually keeps records, this is the path a slow
restart takes.

**Blocked on:** nothing.

## A rolling context trim drops the session's chosen name — OPEN (2026-09-22)

`--max-context-tokens` (off by default) trims into a **new** session id
whose file carries no `custom-title` record (`session.trim_session` copies
only the `permission-mode` one), so after a trim the next connect finds no
title, and the CLI comes up with an auto name: the name other sessions
address it by, as well as the one it is listed under. Rename again after a
trim if it matters. Still so on 2026-12-21. The likely fix is to carry the
title record into the trimmed transcript, as the permission mode is.

**Blocked on:** nothing. History: resolved-issues.md, "`/rename` set the
title but not the name other sessions address".

## Upstream: Anthropic's bundled `claude.exe` leaks committed memory per turn — WORKED AROUND (2026-09-01)

**Not our bug, and not fixable here** — the leak is inside the `claude.exe` the
Agent SDK spawns. What is ours is that a long-lived orchestrator session keeps
that process alive for days, so the leak has time to take the machine down.
Recycling (design.md §6c) is a **workaround**; the entry stays open because the
underlying defect is still there and a future SDK/CLI release could change its
shape (or fix it, at which point the threshold should be revisited rather than
silently kept).

**Why it is worse than an ordinary leak.** It grows
`PROCESS_MEMORY_COUNTERS_EX.PrivateUsage` — *committed* memory, i.e. Task
Manager's "Commit size", psutil's `memory_info().private` — not the working set.
Two properties of Windows commit make that far more damaging than RSS growth:

1. **Commit is a promise, not storage.** A page is deducted from the system
   commit limit at `VirtualAlloc(MEM_COMMIT)` and does not reach RAM until
   touched, nor the pagefile until touched *and* evicted. So the leaked memory is
   counted **nowhere** you would think to look.
2. **Windows never overcommits.** The limit (RAM + pagefile) is a hard credit
   limit, so allocations start failing machine-wide while gigabytes of RAM sit
   free.

**Measured 2026-09-01.** System commit 254.60 GiB of a 255.95 GiB limit — in RAM
49.29, in pagefile 20.60, **NOWHERE 184.71**. By image:

| image | procs | private | working set | ratio |
|---|---|---|---|---|
| `claude` | 5 | 173.57 GiB | 12.21 GiB | **14.2x** |
| `chrome` | 45 | 7.26 GiB | 6.12 GiB | 1.19x |
| `python` (incl. this orchestrator) | 20 | 1.34 GiB | -- | -- |

The orchestrator's own parent process was 0.55 GiB private after 88.9 hours, so
the Python side is not implicated. A 25 s idle sample showed flat/negative
deltas for every idle `claude` process and **+21.85 MiB for the one taking a
turn** — hence "per turn", and hence the rate range of 0.08--0.65 GiB/h
depending on how hard a session is driven.

**The measurement above is against bundled CLI 2.1.105 and is now stale.** On
2026-09-02 the SDK was updated 0.1.59 → 0.2.151, which carries CLI
**2.1.105 → 2.1.258**. The leak may have changed shape or been fixed outright;
nobody has re-measured. **Do that before trusting the 8 GiB default** — as this
entry already said, a fixed leak means the threshold should be revisited rather
than silently kept. The `/recycle` command reports live private bytes and the
recycle count, so a session left running for a day answers it: if `cli_recycles`
stays 0 and `cli` stays near its baseline, the leak is gone.

**Diagnostic note for future investigation:** RSS/working-set monitoring cannot
see this leak *at all*. Anything that samples `memory_info().rss` will report a
healthy process right up to the moment the machine stops being able to allocate.
Use `private` (or `PrivateMemorySize64` in PowerShell).

**Cost of the workaround.** A recycle is a `disconnect()` + `connect(resume=…)`,
and the resume budget scales with the session JSONL — a 1.29 GB transcript takes
minutes to re-read. That is why recycling is gated on a cooldown *and* on the
process having grown at least `cli_recycle_min_reclaim` GiB past the baseline
sampled after connect: without the growth check, a session whose transcript is
honestly large would pay that resume cost every turn and reclaim nothing.

**Residual limitation.** The CLI's background-task registry is in-memory
(`AppStateStore.ts:470` `tasks: {}`) and is *not* rehydrated by `--resume`, so a
recycle loses the harness's view of any running background task. Actual OS
processes survive (no job object; `gracefulShutdown.ts` reaps no children) and
their outputs stay on disk under `%TEMP%\claude\<project>\<session-uuid>\tasks\`.
This is why `_maybe_recycle_cli()` refuses while `state.background_tasks` is
non-empty — including for a forced `/recycle now`.

**Blocked on:** a dependency, for the leak itself: only a release of
Anthropic's CLI can fix it. The re-measurement above needs nothing: the
hub now runs SDK 0.2.180, whose bundled CLI is 2.1.321 (checked
2026-12-21).

## The old default password is still in the public repository's history — OPEN, for the user (2026-09-03)

Until 2026-09-03 `config.DEFAULT_EXTERNAL_PASSWORD = "uncommon11"` was the
external password of every install that set none, so every install with
external access on was reachable from the internet with it. The constant is
gone and the live password was rotated, but the string is in the history
of the public repository, https://github.com/inhahe/orchestrator2:
f13ee5f (2026-07-17) and 278b256 (2026-07-19) are in `origin/main`'s
history (checked 2026-12-21; the project pushes there itself now, and the
mirror `D:\github\orchestrator2` the history entry describes is gone). So
treat `uncommon11` as burned, and change it wherever else it is used.

**Blocked on:** the user's decision. Purging it needs a history rewrite
(`git filter-repo` or BFG) and a force-push of `main`: a destructive
rewrite of published history, and pushing is the user's to do here.
Rotating was what protected anything; the purge is worth doing only if the
string itself must go. History: resolved-issues.md, "Shipped with a
hardcoded internet password, and a throttle that punished the first
visit", part 2a.

## A second launch of a session another hub holds parks there instead of sending the user to it — OPEN (2026-08-28)

Opening such a session from the lobby offers to go to the window that holds
it (`session_elsewhere`, design.md §8). A launch from a terminal, which
posts `/api/session/launch` (`api_session_launch`) and is how the case was
first met, does not look: the runtime it opens parks with the
connect-blocked message ("already open elsewhere") until the other holder
is closed and `/connect` is run. Still so on 2026-12-21. What is left is to
wire the same check (`_held_by_another`) into the launch's answer and the
launcher's browser-open.

**Blocked on:** nothing. History: resolved-issues.md, "Duplicate-session
refusal surfaced as "worker may be wedged"".

## A plain launch that finds its port busy serves on another, where no later launch finds it — OPEN (2026-08-28)

When the hub's port is held and no hub of the user's there can be joined, a
plain launch on this machine -- no external access, no `--trust-tailscale`,
no `--port` -- serves on a port the system picks, opens the browser there,
and says where and why. Every other launch refuses instead, and a restart
never changes the port. But discovery is still only "probe the configured
port", so no later launch finds that hub, and each that meets the same busy
port starts another. The proper fix: the serving hub writes a small record
(port, pid, namespace, account) to a well-known file, and `_probe_hub`
consults it when the configured port has no hub, checking that the pid is
alive before trusting it. design.md §4, "A busy port".

**Blocked on:** nothing. History: resolved-issues.md, "A server that falls
back to a random port is orphaned forever".

## A bell may ring for another session's turn, and the page does not say whose — OPEN, unconfirmed (2026-08-16)

Reported: the bell rang when no turn had just completed, no task had
finished and no limit was hit. One cause was fixed then (a launch into a
running hub dropped its `--bell`), and another that rang the hub's bell set
on a session that had chosen its own on 2026-12-16 (a session's `/bell` set
was lost on reopen, and undone by a launch without `--bell`). The suspect
left is a turn completing in another session, ringing in its tab while the
user watches a different one: the page plays the bell without saying whose
it is (`chat.js`, `_playBell`), though the message carries `session_id` and
`session_title`. Every ring and suppressed ring is logged as `bell:` with
its event and session, so the next stray bell settles it. If it is
cross-session, the fix is the page's: say whose bell it was, or mute it per
session.

**Blocked on:** a report: the next stray bell, whose `bell:` line in
`orchestrator2.log` says whose it was -- or the user's choice to have the
page say whose bell it was regardless. History: resolved-issues.md, "Bell
rings when nothing bell-worthy happened" and "A session's `/bell` set was
lost on reopen, and a launch without `--bell` undid it".

## Bundled-CLI cache_control TTL-ordering 400 on long resumed sessions

- **What:** A resumed turn fails with
  `API Error: 400 ... messages.N.content.M.cache_control.ttl: a ttl='1h'
  cache_control block must not come after a ttl='5m' cache_control block`. This is
  **not** an orchestrator2 bug and **not** an auth bug — it's the bundled `claude`
  CLI (`claude_agent_sdk/_bundled/claude.exe`) mis-ordering prompt-cache
  breakpoints. The 1h TTL is gated by an eligibility check
  (`should1hCacheTTL` in Claude Code's `services/api/claude.ts`) that depends on
  `!currentLimits.isUsingOverage`; when that flips mid-session (e.g. you cross
  into rate-limit overage) some blocks get `ttl='1h'` and others `ttl='5m'`, and
  the API rejects the mixed ordering. Claude Code's own
  `promptCacheBreakDetection.ts` comments say a fix is being verified upstream, so
  it's a known CLI-side race.
- **Where:** entirely inside the bundled CLI; orchestrator2 sets no cache_control.
- **Symptom vs auth:** because it's a *400* reaching the API, it actually proves
  auth is working (a dead session 401s or shows "Not logged in" first).
  `detect_api_error` catches it (`API Error: 400`) and, after two identical
  repeats, breaks the auto-continue loop with a recovery hint.
- **Workaround (implemented):** `--disable-prompt-cache` sets `DISABLE_PROMPT_CACHING=1`
  in the CLI subprocess env (`_make_options`), so the CLI emits **no** cache_control
  blocks and the ordering error can't occur (at the cost of prompt-cache savings).
  You can also just export `DISABLE_PROMPT_CACHING=1` before launch — orchestrator2
  inherits the environment through to the CLI. `/compact` sometimes clears the
  specific poisoned request too.
- **Proper fix:** update `claude-agent-sdk` (pip) to pull a bundled CLI where the
  TTL-flip latch is fixed; then the flag can be dropped.
- **2026-09-02:** the SDK was updated (0.1.59 → 0.2.151, bundled CLI
  2.1.105 → 2.1.258). Whether that fixed the TTL-flip latch has **not** been
  verified — the way to check is to run without `--disable-prompt-cache` and
  cross into overage. Until someone does, keep the flag.

**Blocked on:** an occasion: the check above needs a session that crosses
into usage overage without `--disable-prompt-cache`, which cannot be
arranged at will. The hub now runs SDK 0.2.180, whose bundled CLI is
2.1.321 (2026-12-21), so that is the build to check.

## Frontend/backend version skew after code edits

- **What:** Static JS/CSS is served live from disk, but the Python backend only
  changes on process restart. Editing both leaves a running server with new
  frontend + old backend, producing confusing behavior (e.g. bare `/` URLs
  auto-attaching to the default session instead of landing in the lobby).
- **Mitigation:** use the ⟳ Restart button (or relaunch) after backend edits;
  hard-refresh browser tabs (especially mobile, which caches aggressively).
- **Possible improvement:** add a build/version stamp the frontend checks against
  the backend and surfaces a "reload / restart" hint on mismatch.

**Where it stands (2026-12-21):** static files are served `no-store`
(`serve_static`), so a reload always gets the current scripts; and a hub
running Python older than what is on disk says so in a band in the lobby
(`stale_sources`, design.md "A hub says when it is running code that has
since changed"). What is left is a tab opened before an edit: it runs the
old scripts against the hub until it is reloaded, and nothing tells it.

**Blocked on:** nothing.
