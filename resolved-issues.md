# Resolved issues — orchestrator2

The log of issues that are settled: fixed, repaired, removed, found not to
be bugs, or kept as they are by the user's decision. What is still open is
in `known-issues.md`; when an issue there is settled, its entry moves to the
top of this file, saying how.

Every entry here was moved from `known-issues.md` on 2026-12-21 with the
text it had there, newest first in the order they were written. So "this
file", "the entry above" and "the entry at the top" in them mean
`known-issues.md` as it stood when they were written. An entry moved while
part of it was still open -- a heading that says OPEN or KEPT for part of
it, or a "Still open" or "Still to do" in its text -- has that part as an
entry of its own in `known-issues.md`, which names this one.

Mutant numbers in an entry are those of `tools/mutate.py` as it was at the
commit the entry was written in (the count of anchors beside them says
which list): a mutant inserted since shifts the numbers after it, as
f009327's did to f9852f8's ("40 to 80" there is 41 to 81 in f009327's
list, whose entry says 91, 95 and 96).

## A plain launch that finds its port busy serves on another, where no later launch finds it — FIXED (found 2026-08-28, fixed 2026-12-23)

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

**Fixed** (2026-12-23), as planned but with the port's answer as the only
proof: a hub that moves records where it went, under the port it left
(`session.save_moved_hub`, in the default account's folder beside the local
token). A later launch that finds the port held, and may serve elsewhere
itself, looks there first (`_join_moved_hub`, from `_port_for_launch`) and
joins the hub if it proves itself the user's, waiting for it while it may be
starting; a record where nothing listens, what does proves nothing, or no
hub comes up in the wait is forgotten, and one of a hub that answered is not
recorded over. Not the pid: a ⟳ Restart keeps the port under a new one, and
a pid can be reused. The Opus review of `1112305..d176c7e` found the first
version forgetting a hub still in its splash, a launch that keeps its port
joining it, an unproved answer stopping the launch, and a live hub's record
overwritten. Tests: tests/test_busy_port.py's last section; mutants in
`busy-port`.

## A second launch of a session another hub holds parks there instead of sending the user to it — FIXED (found 2026-08-28, fixed 2026-12-23)

Opening such a session from the lobby offers to go to the window that holds
it (`session_elsewhere`, design.md §8). A launch from a terminal, which
posts `/api/session/launch` (`api_session_launch`) and is how the case was
first met, does not look: the runtime it opens parks with the
connect-blocked message ("already open elsewhere") until the other holder
is closed and `/connect` is run. Still so on 2026-12-21. What is left is to
wire the same check (`_held_by_another`) into the launch's answer and the
launcher's browser-open.

**Fixed** (2026-12-23): the launch's answer checks it (`_session_launch`,
`_held_by_another`, before the search for a runtime here): a session
another process holds, and this hub has not open, is not opened but
answered `elsewhere`, with what the lobby's `session_elsewhere` carries.
The launch (`LaunchElsewhere`, `_go_to_holder`) joins the holder hub as it
joins the hub on its port, so its prompt, model and name go with it, and
names one it cannot join, with its `/?open=<sid>`. Held by what is no hub, a
launch that named the session says which process and stops; one that did
not choose it gets a new session. A runtime parked on the held session is no
session to join; the process scan is not paid for one open here. (The first
version printed the link and dropped the rest of the launch; the Opus review
of `1112305..d176c7e`.) Tests: tests/test_launch_elsewhere.py (new), mutate
target `launchelsewhere`.

## A rolling context trim drops the session's chosen name — FIXED (found 2026-09-22, fixed 2026-12-23)

`--max-context-tokens` (off by default) trims into a **new** session id
whose file carries no `custom-title` record (`session.trim_session` copies
only the `permission-mode` one), so after a trim the next connect finds no
title, and the CLI comes up with an auto name: the name other sessions
address it by, as well as the one it is listed under. Rename again after a
trim if it matters. Still so on 2026-12-21. The likely fix is to carry the
title record into the trimmed transcript, as the permission mode is.

**Fixed** (2026-12-23): `trim_session` carries the session's chosen name
into the trimmed transcript, after the kept turns, where a rename is
appended and the CLI looks for it: the name the hub reads
(`read_human_title`'s, the file's custom title with the rename pin over it),
not the file's last record, which can be a stale name the CLI stamped again
or an empty one (the Opus review of `f947bdc..c97e8b0`), read from the
records the trim has read rather than the file again, and its pin looked up
under the project directory as it is on disk (the review of
`c97e8b0..4268249`). Found with it: the
trim carried the session's *first* `permission-mode` record, so a session
switched to plan mode, say, went back to its first mode after a trim; it
carries the last now. Tests: tests/test_trim_session.py (new), mutate target
`trim`.

## A loop too late to run is never mentioned — FIXED (found 2026-09-27, fixed 2026-12-23)

A restored loop whose wakeup is later than its own cadence (1 min–1 h) is
*paused*: left on disk and not run, which is right, because a plan that stale
should not run unattended. `_resurrect_scheduled_wakeups`'s docstring says
"opening that session is what surfaces it", but nothing does. No code reads a
paused record when a session is opened. So after a long shutdown the loop is
simply gone, with nothing in the session to say so; the only trace is a log
line. Now that a restart actually keeps records, this is the path a slow
restart takes.

**Fixed** (2026-12-23): the hub's start marks the record paused, saying why
(`wakeup_store.mark_paused`) -- for a wakeup too late, a record over a day
old (which it used to delete, with a log line), and a loop past the cap on
reopens (left as it was, armed by nothing) -- and never runs it. The
session says so as it is opened, by reading the mark
(`SDKBridge._wakeup_on_open`, from `_announce_on_open`, not again at a
reconnect; an open session the start marks a record for is told directly):
an open notice, kept for a tab that attaches later, with when the wakeup was
due and why it was paused, that nothing was sent, and that `/loop on`
starts it again with its prompt and `/loop off` forgets it. Not while the
bridge runs a loop of its own, nor with `--no-wakeup`, where `/loop on` now
refuses to arm. The record stays until one of those, so a turn, an idle
teardown, a restart or a `/move` (which carries it as paused) keeps it, and
it is said at each open; `/loop` shows it paused; a `/clear` or its user's
close lets it go; a month after it was paused, it goes. A first version
(1d7af55) erased the record as it said so and judged staleness again in the
bridge; the Opus review of `f947bdc..c97e8b0` showed the notice could go
unseen and the loop be lost again, and the two judgements disagree --
calling the bridge's own fired wakeup paused, mid-connect. The Opus review of
`c97e8b0..4268249` then found every turn's start and the idle teardown still
erasing the paused record (`_cancel_wakeup` erased the session's slot
whether or not its bridge had armed it; it erases only its own now), a mark
that could overwrite a record armed meanwhile, and a notice said before the
connect lost from the open notices. Tests: tests/test_loop_control.py's last
section, tests/test_wakeup_store.py's last.

## The hub exiting while a resume is on its way leaves the session stopped, and a wakeup on its way loses the loop — FIXED (found 2026-12-22, fixed 2026-12-23)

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

**Fixed** (2026-12-23), more simply than the plan above, and for a loop's
wakeup on its way as well, which lost its loop the same way (its record
erased as it fired). What the hub sends by itself is carried across a
restart by its record alone, never by the queue file: the record stays on
disk while the prompt is on its way and wanted, and the queue file keeps no
`HubPrompt` (`session.save_persisted_queue`), so there are not two records
to agree. The hub's next start reopens the session from the record and
re-arms the loop or the resume, judged as it is then -- a resume by
`_limit_on_open`, which drops a record whose session has moved on. One
function keeps the record exactly while its prompt is on its way and
wanted (`_records_follow_their_way`, a listener of the queue, called too
from `_judge`, from run_turn as it lets go of what it took, and from
`_take_session_id`), under the session it was kept under: erased under
that one as the prompt leaves its way, moved with a trim's new id, written
again for a resume wanted again. A bridge that is stopping erases none: a
hub's exit keeps them, and a session's own stop erases them as it cancels.
`PersistentDeque.persist`, which wrote the queue file again as a prompt on
its way was judged (816f4c2), went with it. Design: design.md §6 ("What
the hub sends by itself is a `HubPrompt`, queued") and §6h.

## Five tests of a ghost turn's quiet fail starved of the GIL — FIXED (found 2026-12-22, fixed 2026-12-23)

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

**Fixed** (2026-12-23): the tests run on the bridge's clock, which only the test moves (`hubkit.a_bridge_clock`: design.md §10, "The bridge's clock, too"; pinned by `tests/test_bridge_clock.py`), so the window lapses when the test moves the clock past it and not because its thread ran late. All ten passed 3 of 3 runs under `tools/stress.py --mode gil`, and the mutation targets of their suites were swept whole after the change (`bgagent`, `bgagent-state`, `cliturn`, `deadcli-btw`, `deadcli-limit`, `deadcli-recovery`: 139 of 139 caught).

## Three tests of the moment after a task's end fail starved of the GIL — FIXED (found 2026-12-22, fixed 2026-12-23)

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

**Fixed** (2026-12-23): the tests run on the bridge's clock, which only the test moves (`hubkit.a_bridge_clock`: design.md §10, "The bridge's clock, too"; pinned by `tests/test_bridge_clock.py`), so the window lapses when the test moves the clock past it and not because its thread ran late. All ten passed 3 of 3 runs under `tools/stress.py --mode gil`, and the mutation targets of their suites were swept whole after the change (`bgagent`, `bgagent-state`, `cliturn`, `deadcli-btw`, `deadcli-limit`, `deadcli-recovery`: 139 of 139 caught). `test_not_when_the_turn_was_interrupted` now also moves the clock four graces on after the turn, so it holds that no bell rings at all rather than ending before one could.

## Two tests of the stderr drain fail starved of the GIL — FIXED (found 2026-12-22, fixed 2026-12-23)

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

**Fixed** (2026-12-23): the tests run on the bridge's clock, which only the test moves (`hubkit.a_bridge_clock`: design.md §10, "The bridge's clock, too"; pinned by `tests/test_bridge_clock.py`), so the window lapses when the test moves the clock past it and not because its thread ran late. All ten passed 3 of 3 runs under `tools/stress.py --mode gil`, and the mutation targets of their suites were swept whole after the change (`bgagent`, `bgagent-state`, `cliturn`, `deadcli-btw`, `deadcli-limit`, `deadcli-recovery`: 139 of 139 caught).

## What the Opus review of dcd642f..c2f0284 changed — FIXED (2026-12-23)

Opus, at `xhigh`, reviewed `dcd642f..c2f0284` -- what the hub sends by
itself made a `HubPrompt`, queued, and judged as it comes up: 8 findings,
all real once checked against the code. Fixed in `816f4c2..1638d0f`.
Design: design.md §6 ("What the hub sends by itself is a `HubPrompt`,
queued") and §6h ("Once queued, the resume is on its way").

- **A wakeup queued behind the user's prompt went after that prompt's
  turn**, even when the turn did not re-arm the loop: "superseded" was
  computed from a wakeup armed since or the loop stopped, while the turn
  starting -- `run_turn`'s own reason to cancel the pending wakeup --
  did not count. `_cancel_wakeup` now marks a wakeup on its way
  "superseded" wherever it cancels the pending one, except on the hub
  going down (`816f4c2`).
- **What the hub had judged unwanted was saved in the queue file** and
  came back after a restart or a reopen as the user's prompt: a
  cancelled resume, a wakeup of a session the user closed, and, after an
  interrupt re-armed a wakeup on its way, both its record and its text
  (two nudges). The file keeps only what is to go, and every judgement
  writes it again (`_judge`, `816f4c2`).
- **`/clear` left the hub's queued prompts in the queue, marked
  "cleared"**: shown in the panel, editable into the new conversation's
  prompt, counted as queued work by the bell and the recycle. They leave
  the queue now; only one a turn of ours has taken is marked
  (`816f4c2`).
- **The hub's own wakeup kept a failing connect retrying for good**: the
  give-up check counted any queued prompt, and the wakeup's timer queues
  during a connect. Only a prompt somebody queued counts (`20d796e`).
- **A hub prompt sent from the queue panel during a turn stayed the
  hub's**, and was dropped as it came up if the hub had judged it
  unwanted, despite the click. It waits first in line as the user's text
  (`6746508`).
- **The OPEN entry "`_between_turns` takes the turn's text, and nothing
  reads it" was blocked on scope**, which the global rules do not accept.
  Fixed: the parameter is gone (`9677096`).
- **27 test docstrings told how their bug was found**, and a test helper
  was defined twice: restated as what each test holds, and the helper is
  `hubkit.settle_left_at_the_queueing` (`0da956e`).

Verified: each commit's tests on its own snapshot; the full suite; the
mutants of every change, each seen caught (the one survivor, an
interrupt re-cancelling a moot resume, caught by a test added for it);
and a whole sweep of the targets whose suites changed, 174 of 174 once
`1638d0f` tested what `_on_their_way`'s "cleared" exception is still for
(a resume a `/clear` left a turn of ours holding holds back no resume of
the new conversation). Not reviewed again, as these are a review's
follow-ups.

The full suite then failed three shutdown tests: their stand-in State had
no queue, which `_cancel_wakeup` now reads, and the AttributeError skipped
the worker's cancel and the disconnect (`ccfe276` gives the stand-in a
queue). That a failing early step of `_shutdown` -- a timer's or a
record's cancel, the registry's leave -- could leave `claude.exe` running
was a trap of its own, though none raises on a real State: the worker's
cancel and the disconnect run in a `finally` around them now
(`ae775d0`).

## What the Opus review of 5fb81d4..c30f0c5 changed — FIXED (2026-12-23)

Opus, at `xhigh`, reviewed `5fb81d4..c30f0c5` -- the resume after a usage
limit made one state (`_limit_resume`), and what the hub sends by itself
judged again at the send: 14 findings, each checked against the code at
`dcd642f`. Fixed in `17e6dfd..b6e63de`, one commit per change. Design:
design.md §6 ("What the hub sends by itself is a `HubPrompt`, queued") and §6h
("Once queued, the resume is on its way").

**The root of five findings** (the first commit): the hub knew its own
prompts by their text -- a wakeup by equality with `_wakeup_on_its_way`,
a resume by its prefix -- and kept "on its way" beside the queue, in
fields its writers had to keep in step. What it sends by itself is a
`state.HubPrompt` now: a `str` with its origin and why it is no longer to
go (`unwanted`), queued as agent comms queues a peer's message; on its
way is read where it is (`_on_their_way`: the queue, and `_prompt_taken`
from the queue pop to the send or the drop). Fixed by it:

- **A prompt typed in a wakeup's words was taken for it**: dropped beside
  it as a turn ended (`_between_turns`' dedup), then the wakeup dropped as
  superseded. And the queue panel's merge with a resume first made the
  user's prompt a resume: counted as an attempt, the api-error flag kept.
- **On its way was told by the queue panel's endpoints**
  (`queued_prompts_withdrawn`), against the codebase's own rule for the
  queue (hook the container); `/queue drop` and `/queue clear` did not
  tell, and stranded a resume as before. Gone, with its three calls.
- **`_wakeup_on_its_way` went stale**: cleared only where `run_turn`
  judged it, so one whose turn failed first, or that the user deleted,
  stayed for good, and an interrupt long after armed it.
- **`/clear` left a resume or a wakeup on its way to go into the new
  conversation**, the resume repeating the wiped one's last prompt, and
  the stale wakeup to be armed again by an interrupt: a new conversation
  marks them "cleared". This was the second half of the OPEN entry "A
  resume on its way is lost when the hub exits, and goes into the
  conversation a /clear started"; its first half stays OPEN in
  known-issues.md ("The hub exiting while a resume is on its way leaves
  the session stopped").
- **An interrupt armed the wakeup on its way again after `/loop off`**
  (or `ScheduleWakeup(stop=true)`): saved to disk and counting down, so a
  hub restart ran the stopped loop again. Not once the loop is stopped.

Fixed with it, in the same commit, as the redesign made them one line
each:

- **Taking a wakeup for a turn cleared the api-error flag**, which only
  the user's message is to; only a resume left it. Any `HubPrompt` does.
- **A superseded wakeup was dropped without a word after it had been
  shown** -- as an injected prompt when its timer fired, and again as the
  user's when it came through the queue. A `HubPrompt` is shown as it is
  sent, so one dropped on its way was never shown.
- **A cancelled resume stayed cancelled when the model answered**, and
  `/resume-after-limit on` -- which the interrupt's notice offers -- then
  sent it into a session that had carried on. The model answering makes
  it moot, cancelled or not.

The others, each a commit of its own:

- **The timers put themselves off a whole minute for the instant after a
  task's end** (reuse finding): `_cli_busy_or_starting` counted it as busy,
  and each such deferral counted towards dropping them. They wait it out
  (`_wait_out_cli_turn_start`) and ask `_cli_busy` then; the function is
  gone.
- **`_owed_after_turn` kept a turn's text and interruption that nothing
  read** (simplification): a flag.
- **`/resume-after-limit` had no word for a resume on its way that was
  cancelled or moot**, and offered `on` to schedule one, which it then
  refused: it says which.
- **A failed turn was told nothing of an interrupt**, so one the user
  stopped -- a resume's included, tried again two minutes later -- armed a
  resume; and a resume taken off its way while its turn waited was tried
  again as a failed attempt. The worker counts interrupts across a turn
  (`_interrupts`); a resume no longer wanted fails as its drop would have
  gone.
- **The drop came after the turn's waits had done their work** -- a
  `/move` record dropped, a restart for a changed compaction -- for a
  prompt then dropped. It is judged as it comes up too, and the restart is
  skipped for one not to go.

Dismissed:

- **`_cli_busy_or_starting` "nearly duplicates" `not _turn_may_send()`,
  which also covers an interrupt winding down**: the timers must count a
  turn of ours running (`state.busy`), which `_turn_may_send` does not;
  and an interrupted ghost turn holds `state.busy` until the wind-down's
  result ends it, which `run_turn`'s own wait covers besides. The function
  went for the other half of the finding.
- **The drop deciding before every side effect of the waits**: one made
  unwanted during them still has their flushes made -- the waits are what
  reveal it, and the flushes are the previous turn's, due anyway; only the
  restart is skipped.
- **The convention finding** (`c30f0c5` carried several changes): noted;
  this round's are a commit each.

Tests, each failing with its fix reverted: `tests/test_resume_after_limit.py` 8 new
(12 cases), 2 new cases of the queue-panel test (`/queue drop`, `/queue
clear`), 2 rewritten (the instant after a task's end, now waited out and
the last prompt read once; the api-error flag, now for a wakeup too), and
the rest moved onto `HubPrompt` and the queue; `tests/test_cli_turns.py` 5
new (7 cases) and the instant-after-a-task's-end test rewritten, the
CLI's word now arriving as the wakeup waits rather than on a timer that
could lose to the settle starved; `tests/test_compacting_status.py`'s
wakeup tests read the queue. The structural findings -- the wakeup the
user deleted, the prompt typed in a wakeup's words, the merged queue,
`/clear` for a resume and for a wakeup, `/queue drop` -- were also written
against `dcd642f`'s API and run there: all six fail.

Mutants: 36 new, 25 re-anchored, 15 removed with what they
undid (limitresume 27, 16 and 10; limitresume-server 1 new, 3 removed --
the endpoints' calls; the new target limitresume-commands 1, for `/queue
send`; cliturn 7, 6 and 2; resumenotice, loop and cutoff-bridge 1
re-anchored each).

Swept whole, the targets whose suites changed (limitresume,
limitresume-server, limitresume-commands, limitresume-module,
ratelimit-state, recstore, settings-state, cliturn), with the changed
mutants of resumenotice, loop and cutoff-bridge: 162 of 163, the one
survivor (the resume's timer not waiting out the instant after a task's
end: its after-read check alone held it there, re-reading the transcript
through the instant) caught once the test counts the reads -- the three
mutants of that instant then 3 of 3. Full suite 4266 passed, 3 skipped.
`tools/stress.py` on the three touched files: none 3/3 and cores 3/3 (225
tests); gil 3/3 for `test_resume_after_limit.py` and
`test_compacting_status.py` (171 tests), and for `test_cli_turns.py` 52
of 54 in each of 3 runs, the two failing every run being those of the
OPEN entry "Three tests of the moment after a task's end fail starved of
the GIL", untouched here (the new tests of that file are driven by the
bridge's own calls, not by sleeps against the settle, and pass starved).

## What the Opus and Fable reviews of 9d2a10a..4c547bf changed — FIXED (2026-12-22)

Opus and Fable, each at `xhigh`, reviewed `9d2a10a..4c547bf`, the round the
entry below made: 11 and 10 findings, 19 once the same ones are merged,
each checked against the code at `4c547bf`. Fixed in `e9602c1..e8a362c`.
Design: design.md §6 ("A turn of ours asks again with nothing awaited
before it sends", "What comes after a turn's result", "A wakeup that has
fired is judged again as it would be sent") and §6h ("Once queued, the
resume is in one state").

The resume's lifecycle was three booleans (on its way, moot, running),
which let invalid combinations through and leaked. It is one state now
(`_limit_resume`: queued, moot, cancelled, running), one resume at a time
(`c30f0c5`). Fixed with it:

- **A second resume while one was on its way** (both): a turn into the
  limit -- a task's turn the resume's turn waited out -- armed one due at
  once; queued, it un-mooted the first, and both went, back to back. None
  is armed while one is on its way or running; what ends it arms the next:
  its turn's end, its drop as moot (for a limit that came back meanwhile),
  its failure.
- **`/resume-after-limit off` left one on its way to go** (Opus): it cancels
  it now, and `on` sends it after all.
- **One taken out of the queue panel stayed on its way for good** (Fable):
  deleted, edited or merged, so nothing armed a resume again. The queue's
  endpoints say so (`queued_prompts_withdrawn`).
- **One whose turn failed was dropped without a word but "Turn failed"**
  (Opus): a failed turn is a turn's end (`_handle_turn_failure`), and a
  resume's counts as an attempt, tried again with the backoff ("The resume
  failed (1 of 5); trying again at …").
- **An interrupt of the turn it waited behind did not stop it** (Fable): it
  cancels it now, and says so.
- **A moot one a turn's queue pop handed out sent the worker straight to
  wait** (Fable): that turn's turn-done bell, trim and recycle never came;
  the worker goes back to them (`_after_unsent_prompt`). Not the other half
  of the finding: prompts queued behind it were not stranded, since the pop
  poked the worker for them (`_poke_for_queued_prompt`).
- **A moot one cleared the "api-error" flag** (both): a resume, which nobody
  typed, no longer clears it at all.
- **`/resume-after-limit` said "nothing is scheduled" while one was on its
  way or running**, which then refused `on`: it says which.

A loop's wakeup (`c30f0c5`):

- **Its timer, and the resume's, did not wait out the instant after a
  task's end** (Fable), before the CLI says it is running: they do now
  (`_cli_busy_or_starting`).
- **It was judged only as its timer fired** (Opus): on its way, its turn
  can wait out a turn the CLI runs, in which the model goes on with the
  loop and schedules the next wakeup; it then nudged a loop not stalled,
  and its turn cancelled that wakeup. `run_turn` drops one on its way once
  another is armed or the loop was stopped, and an interrupt puts one on
  its way off a deferral (Fable).

A turn of ours between its waits and its send (`5fb81d4`, with its tests'
follow-ups `09e2b4e` and `e8a362c`):

- **The compaction's restart came before the asking** (both): it could cut
  off a turn the CLI was beginning in the instant after a task's end; and a
  second pass of the loop restarted in a turn whose first pass had held the
  restart for a pending compaction end (Fable). It comes after
  `_turn_may_send` now, at most once a turn, and not in a turn that found
  one pending.
- **It went on when the bridge was stopping** (Opus), into a wait of up to
  30 minutes, then the send: it gives up, sending nothing.
- **A message the dispatcher held while the turn's flush ran was unseen by
  the asking** (Fable): it waited on `_after_result_lock`, and a task's end
  there let the prompt go the instant after it. It joins the flush now.
- **The resumed-turn notice was disarmed at `run_turn`'s top** (Opus), before
  waits that can wait out the very turn the CLI is finishing: at the send
  now, as are the open notices, which a prompt not sent no longer wipes.

Tidying (`e9602c1`): `_held_by_a_turn` and `_reconnect_blocked` ask
`_cli_busy` rather than spell it out (Opus); `run_turn`'s comment on its
`try` says only what holds (Fable); design.md's lines on the wakeup's
deferral are current (Fable).

Dismissed:

- **One predicate for "nothing may be sent to the CLI now"** (Fable), for
  the timers, the restart and `_turn_may_send`: they differ for reasons --
  a turn of ours asks it holding no turn of its own, the timers must count
  a turn of ours that runs, `_cli_free` waits a moment first -- so they
  share their parts (`_cli_busy`, `_settle_left`, `_turn_may_send`, which
  now gates the restart) instead.
- **A send-time check making the timers' own checks redundant** (Opus): the
  timers defer a busy session's nudge a minute at a time, within a bound,
  which a hold in `run_turn` behind a running turn is not.
- **The OPEN entry for two tests starved of the GIL** (Opus, under the rule
  that a found bug is fixed): it is the next task, with the seven of its
  kind beside it (known-issues.md).

Found on the way, by reading: a resume on its way is lost when the hub
exits, and goes into the conversation a `/clear` started, as does a
wakeup on its way (known-issues.md, OPEN).

Tests, each failing with its fix reverted: `tests/test_resume_after_limit.py`
14 new (17 cases) and 8 moved onto the state; `tests/test_cli_turns.py` 6
new (8 cases); `tests/test_cli_compaction.py` 2 new, and its `_turn` times
out rather than hang; `tests/test_resumed_turn_notice.py` and
`tests/test_cut_off_turn.py` 1 new each, and their source checks of where
`run_turn` disarms the notice and clears the open notices are behaviour
now. Mutants: 35 new and 21 re-anchored (limitresume 19 and 8,
limitresume-server 3 new, cliturn 9 and 5, compaction-bridge 2 and 3,
resumenotice 1 and 1, cutoff-bridge 1 and 1, ghostqueue 2 re-anchored,
bgagent 1 re-anchored);
the targets whose suites changed swept whole, with the changed mutants of
the others: 224 of 225, the one survivor ("sending a prompt no longer
disarms it": 5fb81d4's test had the CLI's finishing turn disarm the
notice by itself) caught by a test of its own (`09e2b4e`), resumenotice
then 10 of 10. Full suite 4245 passed, 3 skipped. `tools/stress.py` on
the five touched files: none 3/3 and cores 3/3 (301 tests); gil 3/3 for
`test_resume_after_limit.py` and `test_cut_off_turn.py` (188 tests), and
for the other three files but three tests of `test_cli_turns.py`, all
from before this round and as fragile at `4c547bf` (known-issues.md,
"Three tests of the moment after a task's end fail starved of the
GIL"). One new test failed starved too: the turn that gives up as the
bridge stops set its settle on the real clock, which lapsed before the
turn began, and the prompt went; it counts the settle itself now
(`e8a362c`), and still fails without the fix.

## A turn of ours asks whether the CLI is free, then awaits before it sends — FIXED (2026-12-22)

`run_turn` holds its prompt back while a turn runs in the CLI or may be
starting (`_wait_out_cli_turn_start`, then `_await_ghost_settled`, which
waits for `_cli_quiet`). Then it awaits more before `client.query` sends the
prompt, and asks nothing again: `_note_worked_in` (a thread hop, at a
session's first turn), `_apply_compaction_before_turn` (a reconnect, when the
compaction changed), `_flush_pending_compact_turn_end`, `_flush_after_result`
(which hands messages to the between-turns path), and, once `turn_active` is
set, the `turn_start` and status broadcasts. A background task that ends in
those milliseconds starts a turn of the CLI's, and the prompt goes into it:
folded into that turn, or run after it, with `run_turn` ending on that turn's
result (design.md, "The CLI says when it is working"). Found looking for
other paths with the exposure of the `/rename` exchange's (the entry "A
/rename that meets a turn of the model's ..." below). The exchange now gets
through such a turn, but a turn of ours cannot hand it over that way: it
reads the CLI's turn and its own from one queue. The fix: ask again, the
settle and then `_cli_working()`, after the last of those awaits, with none
between the asking and the send (the broadcasts after `client.query`, or
before the asking), and go back to the waits if the CLI started working
meanwhile.

Reproduced with the dispatcher's own routing (`tests/test_cli_turns.py`),
by events rather than timing: in the thread hop of `_note_worked_in` the
CLI says "running" and sends the `init` of a turn of its own -- for a
task's end, and for a peer's message -- and the prompt reached the fake CLI
while that turn was open (`[True] == []`); a task's end handed on by
`_flush_after_result` let the prompt go 0.2 s inside the settle after it;
and a turn the CLI began during the `turn_start` broadcast took it too.

Fix (`6698a7a`; design.md, "A turn of ours asks again with nothing awaited
before it sends"): the waits and those awaits are a loop
(`_make_ready_to_send`) that ends only when `_turn_may_send` holds after the
last of them. That is exactly what the waits wait for -- an interrupt's
wind-down, the settle, a ghost turn or the CLI working -- so it fails only
for what came since, which the waits then wait out from the top, and the
loop cannot spin. From that asking to the send nothing is awaited:
`turn_active` is set in between, and the `turn_start` and status
broadcasts go after `client.query` (a send that fails shows no
`turn_start`). What no asking can reach is unchanged: the CLI taking a turn
of its own in the milliseconds between our write and its reading it
(`_announce_if_not_our_turn`), and a CLI that does not say it is working,
for which this covers the settle and a turn that has shown itself
(known-issues.md, "A CLI that does not report its state ...").

The other senders of prompts. Every one reaches the CLI only through
`run_turn`'s `client.query`, so the fold is closed for all of them by the
one fix: the queue's pop (`_pop_queued_prompt`, which checks, then echoes
and returns, and `run_turn` asks again), `/btw`'s fallback with nothing to
fork (an ordinary prompt, at the front of the queue or returned from the
idle wait), a loop's wakeup and the resume after a usage limit (both
`("message", ...)` on the event queue), `/compact`, and the launch's
initial prompt. `/btw` itself runs a CLI of its own, and the `/rename`
exchange already asks with no await before its send. Two senders made a
check of their own that had the same gap:

- **The resume's moot check** (`14aa710`): "the session carried on, so do
  not ask it to carry on" was decided where the parked worker took the
  resume off the event queue, before `run_turn`'s waits, which can wait out
  a turn of the CLI's the model answers in; it then went out anyway. And a
  resume that reached `run_turn` through the queued prompts was never
  checked, and its flag stayed set for good, so `/resume-after-limit on`
  armed nothing after it. Now `run_turn` decides it after its waits, a
  resume is on its way until then and running only once sent, and a moot
  one is not sent (`run_turn` returns None, and the worker waits again).
- **The wakeup's and the resume's "a turn is running"** (`0624a5a`): both
  asked `state.busy` alone, which a turn of the CLI's not yet shown does
  not set. `run_turn` would now hold either behind that turn, but then send
  it after: a loop's nudge to a loop going on, a resume to a session that
  carried on. They ask `_cli_busy` now, the resume again after its read of
  the last prompt.

Tests: `tests/test_cli_turns.py`, 5 new for the turn (a turn begun in the
thread hop, for a task's end and for a peer's message; a task's end the
flush hands on; an interrupt still winding down; a turn begun in the
broadcasts) and 1 for the wakeup; `tests/test_resume_after_limit.py`, 3
new and 2 moved onto `run_turn` for the moot check, and 2 new for the
resume's put-off; each fails on the code before its commit, or without
the part it guards. `test_turn_start_failure.py` and
`test_carried_notifications.py` pin the new order of `turn_start` and the
send, and `test_prompt_during_ghost_turn.py`'s source check looks into
`_make_ready_to_send`. One of the new tests was itself racy (`fe5f1a7`):
a callback a thread schedules with `call_soon_threadsafe` before returning
does not always run before `to_thread`'s awaiter resumes (5 times in
2000), so its read now waits until the loop has applied it. Mutants: 12
new (6 `cliturn`, 6 `limitresume`) and 8 re-anchored; the 20 caught, and
the 10 targets whose suites changed, swept whole, 123 of 123. Full suite
4216 passed, 3 skipped. `tools/stress.py` on the five touched files: none
3/3, cores 3/3, gil 3/3 for every test but two that also fail at
`9d2a10a` (known-issues.md, "Two tests of the settle after a task's end
fail starved of the GIL").

## What the Opus review of 60e71bf..7f17b81 changed — FIXED (2026-12-22)

Opus, at `xhigh`, reviewed `60e71bf..7f17b81`, the round the entry below
made: 9 findings, each checked against the code at `7f17b81`, and the
answer's wording against 2.1.321's bundle. Fixed in `86747df..bc54564`.
Design: design.md §6, "CLI-native commands are an exchange, not a turn",
and "A ghost turn outlived its CLI".

- **The exchange acted on the CLI's "idle" out of order** (two findings:
  the order, and the copy of the between-turns handling of that idle it
  took). It broke on the "idle" that follows its "running" and acted on it
  only after the flush had handled what came after it: a task's end and
  the `init` of the turn the CLI starts for it, queued behind the idle,
  were handled first, and the idle then closed that turn and forgot the
  task, so the turn rang no bg-done. The idle now goes with the stream and
  the between-turns path acts on it in order; `went_idle` and the copy
  are gone.
- **`_withdraw_ghost_turn` did not give back what the answer's `init`
  took**: a bg-done ring waiting out its grace, and the `turn_end` a
  compaction left for the turn after it, with its timer. Both were lost.
  The beginning keeps them now (`GhostStart`), and a turn taken back gives
  them back, armed again.
- **It took back whatever ghost turn was open**, so an answer amid a turn
  that had shown something closed that turn unbooked, its result then read
  as no turn's. Now only a turn its `init` began that has shown nothing
  (`_ghost_unshown`) is taken back; any other is left to its result.
- **Three ways to close a ghost turn, each resetting a hand-picked part of
  the state**: they share `_close_ghost_turn` now.
- **`_cli_answer_settles` matched by prefix**, so an answer naming "Lane A
  (old)" or "Lane A. Beta" settled the command for "Lane A", never then
  sent again if the CLI had lost it. It matches the name exactly now, or
  followed by ". " and one of the CLI's warnings (`_CLI_RENAME_WARNINGS`).
  Not taken up from the same finding: stripping the answer first -- the
  CLI builds it with no space around it.
- **`/clear` copied `reconnect()`'s close of the old CLI's ghost turn.** The
  close is `disconnect()`'s now, which every path that lets go of the CLI
  goes through: after the dispatcher is joined, as the reviewer had it, but
  also after the CLI is stopped (`_stop_cli`). Before the kill, it cost the
  subprocess whenever it failed: `test_bridge_shutdown.py`'s bridge, whose
  state has no `busy`, left its CLI running.
- **Four test docstrings told the code's history**: they say what holds.

Dismissed: **words of the CLI's read before the exchange's wait ran out,
whose result came after it, are judged by their wording** (since
`a274edc`), so an answer worded otherwise would be drawn as the model's.
That needs both a build that words its answer otherwise and a wait that
runs out between the answer and its result, which the CLI sends back to
back for a command it runs itself (0.1 s for the whole exchange,
measured). Taking such words for the answer, as before `a274edc`, would
swallow instead a turn's notice of an API error whose result is the late
one -- the likelier case, as retrying a failing call is what stretches a
turn past the wait. Without a result, `a274edc`'s rule -- the words are the
answer only once an error-free result says so -- leaves only their
wording, and an answer worded otherwise fails safe: drawn, and the command
sent again once.

Left as it is, for the user's decision: what a withdrawn turn's beginning
shows (`known-issues.md`).

Tests: 6 new and 3 new cases -- `tests/test_session_name.py` (the ring and
the compaction's `turn_end` given back, an answer amid a turn that has
shown something in two cases, the idle's order, three settle cases),
`tests/test_dead_cli_recovery.py` (`disconnect()` closes the ghost turn)
and `tests/test_bridge_shutdown.py` (a failing close still lets the CLI be
killed). Each fails with its part of the fix reverted. The tests of the
close through a reconnect and `/clear` run the real `disconnect()`;
`test_bridge_shutdown.py`'s and `test_session_job.py`'s states say they are
not busy (`16b3562`, found by the full suite). Mutation targets
`sessionname` (11 new, 9 re-anchored), `reconnect`, `ghostqueue`,
`cliqueue-bridge`, `deadcli-recovery`, `cliturn` and `bgagent`
re-anchored; every target whose suite changed swept whole, 148 of 148
caught, and `reconnect`, `account-trim` and `deadcli-*` again once the
close moved after the kill, 38 of 38. The five touched test files passed
3 of 3 runs under `tools/stress.py` `none`, `cores` and `gil`, but for two
stderr-drain tests that fail every `gil` run at `7f17b81` too
(`known-issues.md`). The full suite: 4205 passed, 3 skipped.

## The no-console test asked its own runner's console — FIXED (2026-12-22)

`tests/test_launch_errors.py::test_no_console_is_not_the_tray_case` is to
prove that `server._console_is_hidden()` is False for a process with no
console at all, so a piped run never gets a modal dialog. It asked the
pytest process itself, so a suite run from a process whose console exists
but is hidden -- the tray case -- failed it: found when the full suite ran
after a background job of an agent's had been stopped, and reproduced by
starting pytest with `Start-Process -WindowStyle Hidden`. The test now asks
a child started with no console (`DETACHED_PROCESS`), which is the case it
names, whatever console its runner has.

## What the Opus review of 4168339..90a523d changed — FIXED (2026-12-22)

Opus, at `xhigh`, reviewed `90a523d`, which narrowed which `init` is held
back while a `/rename`'s answer is owed (the entry below): 12 findings,
each checked against the code at `60e71bf` and against the CLI, its source
and 2.1.321's bundle. Design: design.md §6, "CLI-native commands are an
exchange, not a turn".

- **Altitude: the held-back `init` imitated a ghost turn**
  (`_cli_turn_may_be_answer`, `_cli_owed_turn_over`, an exception in
  `_cli_running_unseen`). Adopted: an `init` between turns opens a ghost
  turn whatever is owed, and the answer, when it is the turn's first
  output, takes it back (`_withdraw_ghost_turn`): not booked, no
  `turn_end`. Both flags and the exception are gone, and with them three
  findings that were their symptoms: a held turn showed idle for its whole
  first thought, could not be interrupted and was never taken for over; a
  held turn that became a ghost turn and closed without its result left the
  flag set, so the CLI was never taken for idle again; and a turn of the
  model's after the one the command waited behind was taken for the
  answers' loss -- what was owed forgotten, the command queued again, the
  answer after it drawn and booked. Only the CLI's own "idle" says the
  answers are lost now.
- **The answers owed were matched to the commands by order alone**, though
  the answer says which name it settled, and **only the deque's last entry
  could ever be sent again**. The answers are known by their words wherever
  they come, owed or not, so nothing counts them: what is owed is one slot
  (`_cli_command_owed`), settled by an answer that names its name or says a
  newer rename landed first (`_cli_answer_settles`), whichever command it
  answers.
- **`/clear` forgot what was owed before awaiting**, so an answer still in
  flight was drawn into the session being wiped, and the ghost turn its
  `init` opened stayed open into the new one if `disconnect` came first.
  The answer is known by its words now; and `/clear` closes a ghost turn
  its old CLI had open, as `reconnect()` does -- which no ghost turn had
  had from it before.
- **`_pending_cli_command` and `_pending_cli_command_again` were paired by
  convention**: one `CliCommand` now. Checking the pairing found it broken
  already: the exchange read the command before its last await and the
  flag, and emptied the slot, after it, so a rename asked for during that
  await was dropped and the older one sent with the newer one's flag.
- **The exchange knew its reply by position alone**: some of the CLI's
  notices of an API error carry no `error`, and a turn that got there first
  and failed at once had its notice swallowed as the reply; and a turn that
  went on after such words went to the ghost path with the command no
  longer owed. The CLI's words are the reply now only once an error-free
  result follows: a turn that ends on such a notice ends on a result with
  `is_error`, set by the CLI from the notice itself, so no wording is read
  for it.
- **The exchange ignored the CLI's own "idle"**: one that said running and
  then idle without answering held the stream for the whole wait and then
  owed a command never sent again. That "idle" ends the exchange now, the
  command lost, sent again once.

Dismissed: **`_take_late_cli_answer`'s docstring claims `run_turn` calls
it.** At `90a523d` it did not; `5eb3404` wired it in, so at the tip it was
true. It was rewritten for the new rules anyway.

## A test of the ghost turn's quiet watch never let the watch see the next turn — FIXED (2026-12-22)

`tests/test_background_agent_stream.py::test_the_watch_is_for_the_turn_it_was_started_on`
is to prove that `_close_ghost_turn_if_quiet`, started by an interrupt of
one ghost turn, leaves the next one alone. Mutant `bgagent` 43, which drops
the watch's `not self._ghost_interrupted`, survived it at `35ee9f7` as well
as since: found sweeping `bgagent` whole after the follow-up below changed
that suite. The test's `send` sleeps 5 ms after each message, so the watch
first looked after the interrupted turn's result, found no ghost turn open
and ended, before the next turn began: with the check or without it, there
was nothing left to watch. Now the watch has looked and sleeps when the
result and the next turn come, and wakes to the next turn open.

## What the Opus and Fable reviews of fe35d28..35ee9f7 changed — FIXED (2026-12-22)

Opus and Fable, each at `xhigh`, reviewed the fix for a `/rename` that meets
a turn of the model's (the two entries below): 13 findings and 9, merged
here, each checked against the code and the CLI. Design: design.md §6,
"CLI-native commands are an exchange, not a turn".

- **The exchange took any `<synthetic>` message for its reply and any result
  for its own** (both). A turn that got there first and ran into the usage
  limit had its notice swallowed as the reply, its result taken for the
  command's, and the real answer after it drawn as the model's and booked; so
  did one with no output before its result. Now the reply is the CLI's first
  words of its own carrying no `error` (`_cli_said`), and anything else
  before it -- a notice that says its error, a result -- is that turn, handed
  over, with the answer owed.
- **The answers owed were counted by how the exchange ended, not by whether
  it had read the answer** (both). An answer read and then a
  `RateLimitEvent`, or its result later than the wait, was owed all the same,
  and sent again. Now an answer is owed only if the command went out and its
  answer was not read, however the exchange ended -- a failure after sending
  too (Fable), whose answer was then drawn. The count and the resend slot are
  one deque of the commands owed (Opus's suggestion), each the command if it
  may be sent again. A `RateLimitEvent` in the exchange is news, not a turn.
- **While anything was owed, no `init` between turns opened a ghost turn**
  (Opus), and the count could stay up: every turn of the model's then went
  unshown until its first output, and `_cli_running_unseen` could take it for
  over and send a prompt into it. Now an `init` while owed is held back only
  until its turn's first output (`_cli_turn_may_be_answer`): the answer is
  taken; anything else is a turn of the model's, which the CLI runs only once
  it has run what it holds, so the answers owed were lost
  (`_cli_answers_lost`) -- once the turn the command waited behind is over
  (`_cli_owed_turn_over`). Before, the held turn is that one, slow to begin:
  the CLI runs its prompt hooks before a turn's `init`. A GIL-starved run
  (`tools/stress.py`) found that, its 0.05 s wait running out before the
  `init` came. The held turn counts as shown for the watch.
- **`/clear` could be undone** (both): it dropped the waiting command but not
  what was owed, so the old CLI's "idle" during its awaits put the command
  back, to name the new session. It forgets both now, before awaiting.
- **A command was sent again without bound** (Fable): a CLI that hands
  `/rename` to the model, a paid turn each time, would be asked forever. Now
  once (`_pending_cli_command_again`); a rename asked for afresh is a new one.
- **A late answer was recognised only between turns** (Opus). Not by the
  path described, where the prompt goes while the turn the command waits
  behind still runs: that turn's result reaches `run_turn` first and ends it,
  and the answer comes between turns, where it was already taken. It is
  reachable another way: an exchange that hears nothing for its whole wait (a
  CLI slow to take its input), then a prompt, which the CLI runs after the
  command. Now `run_turn` takes the answer, skips its result, and gives back
  what `_route` set aside after that result (`_reclaim_after_result`).
- **The answer was known by English words** (Opus). No structural mark
  exists between turns: the CLI's error notices are `<synthetic>` too and not
  all carry `error` (its source's `query.ts` makes some without), and the
  result's `terminal_reason`, absent for a local command, comes after the
  words and not at all from older CLIs. Opus's suggested mark,
  `num_turns == 0`, `duration_api_ms == 0`, is not one: a local command's
  result reports the session's running totals, zero only on a fresh CLI. So
  in the exchange, where order tells, the reply is known by where it comes,
  whatever its words; between turns the words decide, failing safe -- an
  answer worded otherwise is drawn, as before, and sent again once, where a
  notice taken for an answer would be lost. The words read are 2.1.321's
  (its bundle): "Session renamed to:", and "Session is named:" for a rename
  a newer one overtook, which the prefix missed.
- **`_reread_title` compared the title, not a count** (Opus), so a rename
  and one back during a read put the read's stale value up. Renames are
  counted (`State.session_title_gen`, by `commands._apply_writes`); the
  comparison stays for `/clear`.
- **Smaller:** the comments of `_after_result` and `_flush_after_result`
  named only a turn's result (Opus); the text extraction is one helper,
  `_cli_said` (Opus); `HANG_S` is `tests/hubkit.py`'s, and the 29 other 2 s
  hang bounds in seven test files use it (Fable; the entry below had counted
  nine); the OPEN entry for a turn of ours that awaits after asking says it
  is the next task rather than only "nothing" (both: its text is accurate).

Dismissed: **the late answer's own title record** (Opus), appended by the
CLI after the hub's newer rename, is read as the newer: the rename pin lists
the older title among its stale ones (§8b). Two tests that put a turn of its
own between the turn that got there first and the answer, an order the CLI
never sends, have their API error and the model's words in that turn
instead.

Tests: `tests/test_session_name.py`, 18 new, 17 of them failing with their
part of the fix reverted, and a guard that passed before as well (the
exchange's reply known whatever its words); mutation targets `sessionname`
(38 of its 68 mutants new or changed) and `sessionname-cmd` (1 new), and
`limitresume`, `cliturn` and `bgagent` re-anchored (1, 3 and 1). Every
target whose suite changed was swept whole, all caught but one mutant that
survived at `35ee9f7` too ("A test of the ghost turn's quiet watch never let
the watch see the next turn").

## Two /rename tests failed starved of the GIL: a 2 s bound on what takes 10 ms — FIXED (2026-12-22)

`tests/test_session_name.py::test_the_parked_worker_runs_it_and_keeps_waiting`
and `::test_a_rename_typed_during_a_turn_runs_when_it_ends` failed in every
GIL-starved run (`tools/stress.py --mode gil`), on the code before the entry
below as well as after it. Each bounds a worker call with
`asyncio.wait_for(..., 2)`, there only so that a hang fails rather than
hangs the suite. The call takes 10 ms, but its thread hops alone, starved,
took past 2 s (16 s for the whole test). Nothing in the code waited on a
timer there. Fix: the bound is `HANG_S`, 60 s. The other 2 s bounds of
`asyncio.wait_for` -- 29 in seven other test files, not the nine in four this
entry first said (that count missed the `timeout=` form) -- are each only a
hang's bound too, none expected to run out: the follow-up to the reviews of
this batch (the entry above) made them `HANG_S` as well, which is now
`tests/hubkit.py`'s.

## A /rename that meets a turn of the model's can have its hand-off overtaken — FIXED (2026-12-22)

`_run_pending_cli_command` (sdk_bridge.py), on meeting a non-synthetic
message, clears `turn_active`, collects what is in the turn's queue
(`handoff`) and only then hands it to `_handle_async_message` one by one.
Messages the dispatcher routes during those awaits go straight to the
between-turns path and can be handled before the rest of `handoff`, out of
the order the CLI sent them. Rare (a `/rename` sent in the instant a turn of
the model's starts). The proper fix is the one `_after_result` uses for a
turn's result (design.md, "What comes after a turn's result"): put the
handed-off messages in that list and flush it, so later messages queue
behind them. Left open only because this batch's review budget ran out
(the account was at 94% of its week).

Reproduced (`test_the_rest_of_the_turn_waits_behind_what_was_handed_over`):
with the drawing of the first message handed over held, the dispatcher read
the turn's result, which ended the ghost turn at once. The second message
handed over then opened a ghost turn of its own that nothing ended, and the
session read "working" until the CLI's "idle" abandoned it. Fix (design.md
§6, "CLI-native commands are an exchange, not a turn"): the entry's.
`_hand_over_the_stream` leaves what the exchange had read of the turn, what
is queued behind it and what came after a result among them in
`_after_result`, in the CLI's order, in the same step as it lets go of the
stream. The exchange's flush hands them on, and whatever the dispatcher
routes meanwhile waits for it.

Its first starved run (`tools/stress.py`, GIL) found the exchange's other
endings stranded what was queued the same way. Starved, a wait could run
out while the exchange handled an `init`, and Python's `wait_for` cancels a
get that has no time left before it runs, so the turn's output already
queued behind stayed there for the next claim to drop, never drawn. A dying
dispatcher's `DISPATCHER_DEAD` queued just after the result stayed there too,
and nothing reconnected: with the stream claimed, the death handler leaves
recovery to the exchange. Now the exchange hands over what is still queued
however it ends (`test_what_is_queued_as_the_wait_runs_out_is_handed_over_too`,
`test_a_dead_cli_just_after_the_answer_is_recovered`).

Reading the CLI's source for how it treats a command sent into a turn found
two more ways the rename's outcome hung on the timing:

- **Its answer was drawn as a reply, and booked as a turn.** The CLI drains
  no slash command into a turn (`query.ts`) and runs what it holds straight
  after it, before it says "idle" (`print.ts`, `drainCommandQueue`). So
  "Session renamed to: X" came between turns, after the model's turn; its
  `init` opened a ghost turn, it was drawn as the model's words, and the
  turn was booked. Now the exchange counts the answer owed
  (`_cli_answers_owed`): an `init` then opens no ghost turn, the CLI's own
  answer to `/rename` is taken and not drawn (`_take_late_cli_answer`), and
  a CLI that says "idle" still owing it -- a build that dropped it -- is sent
  the command again (`_cli_idle_with_answers_owed`), unless a newer one is
  pending or was sent since. An exchange whose wait ran out is owed its
  answer too, and not sent again. A new CLI owes nothing.
- **A turn's read of the title could undo the rename.** Each `init` reads
  the title from the transcript, off the event loop; a read begun before a
  `/rename` and ended after it put the old title back until the next turn's
  read. `_reread_title` leaves a title that was set while it read (design.md
  §8a, "A title is not the name other sessions address it by").

Other paths that hand the CLI something between turns: a turn of ours
(`run_turn`'s prompt) asks whether the CLI is free and then awaits before it
sends, which is a turn's mechanism rather than the exchange's, so it is
logged in known-issues.md ("A turn of ours asks whether the CLI is free,
then awaits before it sends"). An interrupt is a control request, which the
CLI's queue never holds; `/btw` runs a CLI of its own; and the reconnects
between turns (`/model`, the recycle, the trim) ask `_cli_free` with no
await before they reconnect, or ask again (`_cli_busy`) after one.

Tests: `tests/test_session_name.py`, 17 new, 10 of them failing on the code
before (the other 7 guard parts of the fix, which their mutants show);
mutation target `sessionname` (20 new mutants, 3 re-anchored), and `cliturn`
and `bgagent` re-anchored (2 each).

## The title and integrity indexes only ever grew, and a rename dropped the pins of every transcript not there that moment — FIXED (2026-12-21)

The title index (`~/.orchestrator2_title_index.json`) kept an entry for
every transcript any hub had titled, and the integrity index
(`~/.orchestrator2_integrity_index.json`) one for every session ever
checked. Neither dropped the entry of a transcript deleted since, by the
user or by the CLI's clean-up of transcripts older than
`cleanupPeriodDays`, which removes a project folder it empties too, so both
files that every hub of the user's shares only ever grew. The title
index's growth was noted and kept in "The review fixes, reviewed" below.
The integrity index could not have dropped one: it was keyed by session
id, which does not say which account's transcript an entry is of. The
rename pins did drop theirs, at every rename, but by `os.path.exists`
alone. A rename made while a drive was not mounted or a share offline, or
while a transcript was being renamed over (`file_replace.BeingReplaced`'s
gap), dropped the pins of every transcript there, and once those
transcripts were back the CLI's stamps put their old titles back.

Fix (design.md §8a): one rule for all three, `session._transcript_gone`
through `_kept_transcripts`. An entry goes when its transcript is missing
from its project folder while that folder is there, with no write's
temporary file beside it however old (`file_replace.rename_may_be_under_way`,
new), and is still missing at a second look; or when it is missing with its
project folder from the folder above, which is there. It is never dropped
while neither folder is there, nor while any of them cannot be looked at. A
title index flush drops such entries from the table as the file has it
then, whichever hub's they are. A rename drops them from the pin table it
saves, and a check from the integrity index it writes, which is keyed by
transcript path now: the old session-id keys go at the first check, a
rescan of each session once. A file that cannot be read is still never
written. `tests/test_session_titles.py`, `tests/test_session_integrity.py`,
`tests/test_file_replace.py`; mutation targets `indexes`, `pins`,
`file-replace`.

After the Opus and Fable `xhigh` reviews of `2c86ec6..a17e5f7`
(`session._gone_transcripts`, `_to_prune` now, design.md §8a): `_there`
followed links, so a project or account folder that is a junction to a
drive not mounted read as deleted while the folder above it was there, and
every entry in it was dropped; a link found missing is looked at once more
with `os.lstat`, and one that is there cannot tell. The looks sat between
each writer's read of the shared file and its write, widening from
microseconds to the whole pass the window in which another hub's write is
lost; each writer now makes them before it reads the file it writes over.
Every write looked at every entry again, a folder listed once per
transcript missing from it, entries kept for now (a drive not mounted)
looked at for ever: a pass now looks at each folder once, lists a folder
once, after the first look at each of its missing transcripts and before
the second, looks at no transcript whose ground cannot be told, and runs at
a writer's first write of the file and then at most once an hour. The
integrity index's session-id keys, which hubs of older code still write,
were judged as paths against the hub's working directory and dropped at
every check, an older hub's cache lost each time: such a key is never
looked for as a file, and goes once its transcript was last written over 30
days ago. The pass asserts it is off the event loop, and the one test that
wrote the title and integrity indexes there is the pins' alone. Entries
whose project folder and the folder above were both gone were never
dropped; an entry missing with its project folder is now dropped when a
folder above it, up to its drive's root, is there (an account's folder
deleted), and kept only while none is. A write's temporary file of any
age kept its transcript's entries for good; one older than a day is a
write that died. Leftover temporary files are not removed: the repair tool
leaves its verified rewrite beside a transcript on purpose, and beside one
deleted since it may be the only copy left. The suite wrote the user's real
indexes: `tests/test_move_directory.py` renamed a session of a temporary
account through the real lookup, pinning that transcript in
`~/.orchestrator2_renames.json`, kept there for good under the old rule once
pytest removed the account, and dropped by the next rename's pruning
under this one;
`conftest._indexes_of_its_own` now gives every test a folder of its own for
the three files. The flush test's "renamed over as it is looked at" case
never reached the second look (another key's look made the transcript
again first): it has a folder of its own. `file_replace`'s `however_old`
flag, which switched both the age a temporary file counts at and the answer
for a folder that cannot be listed, is gone: `temporary_files` and
`writes_of` say whose writes a folder's temporary files are, and each
caller judges age and an unlistable folder itself. The test docstrings say
what holds, not what used to. Dismissed: on POSIX a mount point left empty
is an ordinary folder, which cannot be told from one emptied, and
transcripts below it are taken for deleted; the hub runs on Windows, where
the folder a volume is mounted on is a reparse point of a junction's kind,
looked at as one.
Commits `b5e5e24` (the suite's guard) and `f8d0d15`. Evidence: each new
test failing with its fix reverted; `indexes` 32, `pins` 3, `file-replace` 7
and `file-replace-session` 2 touched mutants, all caught;
`tools/stress.py --runs 3 --mode none,gil,cores` over the 50 touched
tests: 9 of 9 runs passed. Full suite: 4118 passed, 3 skipped.

After the Opus `xhigh` review of `a17e5f7..d76eedf` (`session._prune`
now, design.md §8a, §8b, §10): the looks still ran under locks -- inside a
rename's pin lock, which a title looked up off the event loop waits for,
and its transcript's title lock, and inside the lock every session's check
takes turns on as it connects -- so a share slow to answer held them for
the whole pass. A pruning is now a write of its own, asked by each writer
after its own write, once it has let its locks go; it looks, then reads the
file and writes it without the gone entries, the pin file under the pin
lock. A pruning was taken for made before its write, and one that failed
was lost for an hour: it is taken for made once written. The rule that a
key that is no absolute path is an older hub's session id applied to the
title index and the pins too, where such an entry was dropped at once: it
is the integrity index's alone, and elsewhere such keys are kept. The
off-loop assert fired only when a pass was due, and in a flush escaped after
the scans were taken off the dirty set, never written: it fires at every
ask, after the writer's own write. The climb to the drive's root counted an
account's folder moved away for a while, or a drive letter naming another
volume for now, as deleted, and dropped its pins: the ground is now the
nearest of the project folder, `projects` and the account's folder, and an
account deleted for good keeps its entries, as many as it held. A link
whose target was not there could never be told, so one to a folder deleted
kept its entries for good: it is judged by where it led (`os.readlink`),
deleted when the folder that held its target is there, unknown when that is
missing too or is a drive's root. The suite's guard held only while a test
ran, and a thread a test left -- the lifespan's warm scan, which flushes the
title index -- could write the user's index after: the suite's own paths
are set for the whole session and never put back. Dismissed: judging an
older hub's entry by when it was written (it records no such time; the cost
is one more scan by that hub, while it runs), one helper for
`_a_write_beside` and `file_replace._replace_under_way` (they differ in
window, clock skew and a failed stat), and one look cache shared by the
three indexes (a stat a transcript an hour; a cache outliving a pass needs
an expiry of its own). Under `tools/stress.py --mode gil`,
`test_a_title_looked_up_on_the_event_loop_does_not_wait_for_a_rename`
failed 3 of 3 runs: its rename held the pin lock for five seconds, and a
lookup starved of its GIL took about that long to find the lock free and
drop the pin. The hold lasts until the test has looked now, a minute at
most. Commits `ab198d7`, `f0674b3`, `6c41119`, `6accce8`. Evidence: each
new test failing with its fix reverted; `indexes` 50, `pins` 14 and
`file-replace-session` 14 mutants, the three targets swept whole, all
caught; `tools/stress.py --runs 3 --mode none,gil,cores` over
`tests/test_session_titles.py`, `test_session_integrity.py` and
`test_suite_guard.py`: 9 of 9 runs passed. Full suite: 4137 passed, 3
skipped.

## The startup splash answers a request it has not read, and resets a client a second slow — FIXED (2026-12-21)

Found by `tools/stress.py --mode gil` on `tests/test_detach_identity.py`:
`test_the_splash_serves_ipv6s_loopback_too` failed in one of three starved
runs of the file (0.2 s), reading the splash's answer to its `GET /` on
`[::1]` with `ConnectionResetError: [WinError 10054]`; it passed in every
run unstarved and under cores, and in ten starved runs of it alone.
`_answer_as_splash` (server.py) reads a connection's request with a 1 s
timeout (`conn.settimeout(1.0)`), and when none has come by then answers as
if asked for `/` and closes. The request, arriving after, reaches a closed
socket, which Windows answers with a reset, and the reset throws away the
answer the client had not read yet. Checked 2026-12-21: a client that
sends `GET /` 1.5 s after connecting reads nothing, its connection aborted
(`WinError 10053`) three times of three, where one that sends at once reads
the splash's page. In the test the client is a thread of
the splash's own process, starved with it. In use it is a browser, or a
`--detach` launch or a ⟳ Restart's old hub asking for proof
(`_detached_child_serving`), on a machine busy enough to hold one up a
second between connecting and sending. A launch takes the reset for no
answer and looks again, but a browser shows its "connection was reset"
page instead of the splash.

The timeout is short because the splash serves its connections one at a
time, on one thread, so it also bounds how long a connection that sends
nothing (a browser's speculative preconnect) holds up the ones behind it.
The fix: serve each accepted connection by itself (a thread each, or the
select loop watching accepted connections too, with a buffer each), read
its request for several seconds, and close a connection whose request never
came without answering it.

**Fixed:** the splash serves each connection it accepts on a thread of its
own, up to `_SPLASH_CONNECTIONS` (32) at once, the rest left in the backlog;
reads its request's head for up to `_SPLASH_WAIT` (30 s), over only once a
read begun after it has found nothing (`_splash_reads`, `_tries`), and up to
`_SPLASH_HEAD_MAX` (64 KiB); answers only a head that came, and closes one
that never did unanswered; and, once it has answered, shuts its side and
reads on until the client closes, so that a body sent after the head is
read rather than reset. The thread that accepts serves nothing, so at the
hand-over it stops within a poll, and a connection it accepted before is
answered by the splash after uvicorn has taken the sockets (design.md §4,
"The startup splash serves each connection by itself"). Two more cases of
the same reset came out of the tests written for it, both checked against
`acc1864`: a request head over 4 KiB (a browser's cookies for localhost)
was answered from its first 4 KiB and the connection closed with the rest
unread, and a body after the head likewise; each was reset
(`WinError 10054`). One part of the entry above was wrong: a ⟳ Restart's
replacement serves no splash (it accepts nothing until it has taken the
port, `_TakeOver`), so its old hub's proof never went through one.

Evidence: `tests/test_splash.py` (new, 13). Against `acc1864` its slow
client (sending 1.5 s after connecting, for the page and for the proof) was
aborted (`WinError 10053`), the long head and the body reset (`10054`), the
connection accepted before the hand-over aborted, and the head in pieces
answered without its proof. With the fix, `tools/stress.py --runs 10 --mode
none,gil,cores tests/test_splash.py tests/test_detach_identity.py`: 30 of 30
runs passed, 66 tests each; GIL-starved the tests took 22.8 times as long,
under cores 1.2 times (they wait on sockets more than on the CPU). The
splash's mutants are a target of their own, `splash`: 14 of 14 caught,
among them the bug's own ways (served one at a time, a second's wait, an
unread request answered as for `/`, 4 KiB of head); `detach-identity`'s six
about the splash still caught.

After the Opus `max` and Fable `xhigh` reviews of `d12a2ad..5267017`: a
connection the splash had accepted before the hand-over and that was idle
until then (a browser's spare one) stayed its own for up to 30 s, and a
request on it got the splash's page or its 503 though uvicorn served the
port. One read after the stop now gets a 307 to its own path, which the
client asks again of uvicorn on a connection of its own; closing it
instead would reset the slow client this fix waits for. A failed
`Thread.start()` had ended the accepting thread and dropped the
connection: the connection is now served on the accepting thread. The
answer had been sent under the last read's timeout, none when the head
came on the wait's last look: it has `_SPLASH_WAIT` of its own. The
semaphore of slots, taken before each look and given back when the look
found nothing, gave way to a count of the live connection threads, which
has nothing to give back. The bound that lets the hand-over end with
every connection busy (a 0.25 s join) has a test and a mutant, and the
tests' `_splash` fails a stop that leaves the splash accepting. In the
tests, the half-a-head case, whose real client had 0.5 s to send against
a 0.5 s wait, runs on a made-up connection and clock; `child` is
test_detach_identity.py's; the docstrings say what holds, not what used
to. Dismissed: a request with no CRLFCRLF (bare LF, HTTP/0.9, a TLS
hello) is still closed unanswered after its wait, because the hub's own
parser (httptools) refuses the first and last and waits on the second for
ever; and the head buffer is still copied and searched whole for each
chunk, which costs a few microseconds a chunk at the 64 KiB cap.
Evidence: `tests/test_splash.py` 16, each new test failing with its fix
reverted; `splash` 18 of 18 mutants caught, `detach-identity` 43 of 43;
`tools/stress.py --runs 10 --mode none,gil,cores` over it and
`test_detach_identity.py`: 30 of 30 runs passed, 69 tests each. Full
suite: 4078 passed, 3 skipped.

## Tests that made up the time module's own clock, asyncio's and pytest's with it — FIXED (2026-12-21)

Found after `hubkit.a_hub_clock` replaced the three copies of a made-up hub
clock (the entries below): six more test files patched the time module
itself -- `time.monotonic`, `time.sleep` or `time.time`, directly or as
`server.time.<name>`, which is the same module unless something replaced
it -- so asyncio's loop and pytest read the made-up clock too. Stood still,
an `asyncio.sleep` or a `call_later` on a loop in such a test never ends;
none hung, as none awaited a timer while its clock stood still. Each now
makes up server's clock alone, through `tests/hubkit.py`, which gained two
things:

- `a_hub_clock(..., sleep_moves=True)`: server's `time.sleep` moves the
  made-up clock on at once instead of sleeping. Used by
  `test_busy_port.py`'s `_launch` (every launch there, whose held-up bind
  now sleeps on the hub's clock), `test_detach_identity.py`'s `_detach`
  (which had a copy of its own) and two tests of main's joins, and
  `test_restart_handover.py`'s POSIX parent wait. That test's second half
  moved its clock on each read of it; now each look takes a second of the
  clock, so a mutant that dropped the pause between looks would not hang
  it.
- `a_hub_time(monkeypatch, **functions)`: any of server's time functions
  made up, on top of what is made up already. `test_restart_notice.py`'s
  wall clock put back a day uses it: that test needs the loop's real clock
  to move, as the new server's notice ends by `call_later`. So do
  `test_restart_hint.py`'s wall clock and `test_restart_handover.py`'s
  recorded pauses, which patched the made-up module already, but only
  because a fixture had replaced it first.
- A still clock, as before: `test_stale_sources.py`'s slow scan, from 1e9,
  putting back the stamp it makes server leave (`_stale_cache`);
  `test_restart_handover.py`'s replacement waits, from 0; and every test of
  `test_status_ticker.py`, below.

A throwaway probe wrapping the time module's own functions showed no
module of the project's read the real `monotonic` or `sleep` in any of
the moved tests.

Found on the way: under `tools/stress.py --mode gil`,
`test_status_ticker.py`'s `test_an_idle_session_stops_sending_after_the_first_tick`
failed in both starved runs it had (five snapshots, not one). Only its
heartbeat test made up the clock; on the real one, ten ticks starved took
past the 30 s heartbeat, and each tick ran the peer registries' mirror
once 15 s had gone by, a few hundred blocking calls. Every test of the
file now runs on a still hub clock from 1e9 (the autouse fixture
`clock`), with the mirror stamped as run then and put back after: starved,
each test took 5 s, against 27 to 205 s before.

Left alone:

- The tests of `file_replace`'s retries: `tests/refusals.py`'s three
  helpers, eight places in `test_file_replace.py`, and one each in
  `test_repair_session_jsonl.py`, `test_session_cost.py`,
  `test_signin_cookie.py` and `test_wakeup_store.py`. They replace the time
  module's `sleep` through `file_replace.time` to count the waits. The code
  they test reads `file_replace`'s time, not server's, so the hub's clock
  is not theirs; they stand no clock still, and no module of the project's
  but `file_replace` and `server` sleeps with it. (`test_file_replace.py`'s
  `_a_clock` already replaces `file_replace.time` whole.)
- Four tests that replace `asyncio.sleep` itself (`server.asyncio.sleep` in
  `test_move_account_limit.py`, `test_restart_hint.py` and
  `test_shutdown_status.py`; `asyncio.sleep` in
  `test_resume_after_limit.py`), to run the ticker or the idle teardown's
  loop a set number of times: not the time module, and outside this fix.

New mutants: the target `status-ticker` (7), as `test_status_ticker.py`
had none; and restart-notice's 22nd, a new server's notice forgotten only
once the wall clock passes its stamp. The test catches it with its
made-up wall clock and lets it through without one, so that clock is
what catches it.

The moved tests fail under the mutants they guard: 19 of 19, each run
with the moved test alone (15) or its file (4), by a throwaway script that
put each mutant in and the source back. Whole targets:
status-ticker 7, stale 17, busy-port 39, busy-port-config 4,
detach-identity 43, restart-notice 22, restart-hint 27,
restart-hint-channel 2, extauth 40, hostnames-app 1, restart-handover 147,
restart-handover-config 1 and restart-handover-bridge 1: 351 of 351
caught. Under `tools/stress.py`, 3 runs of each of none, gil (0.2 s) and
cores: `test_status_ticker.py`, `test_restart_handover.py` (30 minutes a
run starved), `test_busy_port.py`, `test_stale_sources.py`,
`test_restart_notice.py`, `test_restart_hint.py` and
`test_external_auth.py` passed every run. `test_detach_identity.py`
passed every run but one starved, where
`test_the_splash_serves_ipv6s_loopback_too`, which this fix did not touch,
was reset by the splash: known-issues.md, "The startup splash answers a
request it has not read". Full suite: 4054 passed, 3 skipped.

After the Opus xhigh review of `012a5af..acc1864`: the mirror's stamp
let it in after all in the heartbeat test, whose clock moves 32 s, past
its 15 s, so `test_status_ticker.py`'s fixture makes `MIRROR_INTERVAL`
endless instead. The tests of `file_replace`'s retries, left alone above,
counted every thread's sleeps through the time module's own (a thread
sleeping through each test made three of them fail), so `a_hub_time`
takes the module, `of=file_replace`, and they make up `file_replace`'s
time alone: design.md section 10's rule has no exception left. And the
slow-scan test no longer resets `_stale_cache` itself: its file's `_clean`
does, before and after every test.

## Choosing mutants, reviewed: a failing baseline counted as tried, a changed helper unnamed, git's own errors lost — FIXED (2026-12-21)

Found by an Opus `xhigh` review of `3431d62..dc3b04a`, which let
`tools/mutate.py` sweep only chosen mutants (`target:indices`, `--name`,
`--changed-since`); each finding checked against the code before it was
fixed or dismissed.

- **A target whose baseline fails had its mutants counted as tried**, all
  but one as caught: `restart-handover:43-74` with its suite failing read
  "31/32 caught overall". Older than the commit, which reworked that
  count. `sweep` returns None for a failing baseline now: the overall count
  leaves the target out, the summary names it (`BASELINE FAILS: label, so
  none of its mutants was tried`), and the run exits 1.
- **`--changed-since` said nothing of a changed test helper**
  (`tests/hubkit.py`, which `conftest.py` and 31 suites import): after a
  change to one alone it said "nothing to sweep". It names each changed
  file under `tests/` not named as a suite (`test_*.py`, `*.test.js`)
  now, as it names a changed suite, in a refusal too.
- **Every failure of `rev-parse` was said to be an unknown revision**: git
  missing, a directory that is no repository, one git refuses as of
  dubious ownership. `rev-parse --quiet` says nothing of an unknown
  revision and something of every other failure, which is passed on now.
- **With `--name`, a target the names left nothing of** was still diffed
  for `--changed-since`, and its changed suites named. It is dropped first.
- **Below its repository's top** `--changed-since` failed: `ls-tree` names
  paths from where it runs, `git diff --name-only` and `git show
  <rev>:path` from the top, so the tool at the revision was not found
  (exit 2), and without that every source read as unchanged. It runs
  `diff --relative` and `show <rev>:./path` now. Not this project's
  layout, but the copy (`make_scratch`) already copes with it.
- **A `diff.interHunkContext` setting** fused `-U0` hunks a few lines
  apart, so the unchanged lines between them read as changed, and their
  mutants were chosen. `--inter-hunk-context=0` now.
- **design.md gave `mutate-tool` 79 mutants**, of 80.
- **The `--bogus` case asserted `"" in out`**, which always holds; it
  reads argparse's "unrecognized arguments: --bogus" from stderr now.
- **The tests' commits obeyed the user's `commit.gpgsign` and hooks**:
  `_commit` turns both off now. Under a global config signing with a
  program that does not exist and a hook refusing every commit, 8 tests
  failed before and none after.

Dismissed:

- **`_targets_at` runs the tool as it was at the revision, in-process.**
  The tables are built from literals with `+` and `+=` today, so a small
  AST evaluator could read them without running anything, but it would
  break the first time a table is built any other way, as running the
  file does not. A version that fails to load is an exit 2 naming the
  revision and the error, not a wrong choice; loading one needs only the
  standard library (psutil and pyflakes are imported where used); and the
  revision is one the user names in their own repository, whose working
  tree the sweep then runs in full.
- **"Whole target" carried as None** through `select`, `_describe`, `sweep`
  and `main`, with the count `len(mutations) if only is None else
  len(only)` written twice. A simplification, not a bug: the None says
  "nothing narrowed", which decides whether the choice is listed at all
  and whether a heading names the mutants, and explicit lists would have
  each re-derive that by comparing lengths. Not reworked in a fix that is
  not reviewed again.

`tests/test_mutate_tool.py`: 7 new tests (55 in all). Each fixed finding's
test failed with its fix put back, the `--bogus` case under an argparse
made silent. The seventh covers what `select`'s last filter still guards,
a target `--changed-since` chose nothing of: the new filter after `--name`
had left it untested, and mutant 60 survived the first whole sweep.
Mutants: `mutate-tool` 15 new and 3 re-anchored, 95 in all.
`--changed-since dc3b04a` chose those 18: 18/18 caught. The whole target
94/95, then mutant 60 caught once its test was in. Full suite: 4062
passed, 3 skipped.

## Five external-auth tests failed with the test's thread starved — FIXED (2026-12-20)

Found while stressing `tests/test_external_auth.py` for the review fixes
below. Under `tools/stress.py --mode gil`, five of its tests failed in
each of three runs, and passed in every run under none and cores:
`test_lockout_after_free_attempts` and `test_lockout_is_global_across_ips`
were let in (200, not 429), `test_socket_during_a_lockout_is_told_so` was
told to sign in rather than that it was locked out,
`test_lockout_window_grows` found no lockout left (`0 < 0.0`), and
`test_lines_are_capped_across_addresses` found 13 lines where the cap is
10. Each timed the middleware on the real clock. The first lockout lasts
2 s (`_BASE_LOCKOUT`), and the refusal log's cap counts a minute; starved,
each `_drive` (an event loop made and closed) took seconds, so a lockout
was over before the test looked for it, and the minute moved on during
the scan. The hub was not at fault: a lockout is meant to end, and the
cap to count lines per minute.

The fixture `mw` now runs every test of it on the hub's made-up clock
(`clock`, `hubkit.a_hub_clock`), still unless the test moves it, as the
file's tests of the count wearing off already did. The middleware waits on
nothing, so a still clock cannot hold a test up.

Under `tools/stress.py`, 10 runs of each mode: the five, and
`test_success_clears_failures` (whose lockout must still be the whole
cap as the test reads it), each passed 10 of 10 under none, gil (0.2 s)
and cores, taking 36 to 85 s each starved. The whole file, with
`test_restart_hint.py`, passed 3 of 3 under each mode. Mutants: extauth's
40 and hostnames-app's 1, all caught. Full suite: 4016 passed, 3 skipped.

## Test 4's fix, reviewed: a still clock every test shared, started at 0, in three copies — FIXED (2026-12-20)

Found by an Opus `xhigh` review of `b2265aa..13c31d0`, test 4's fix
below (`tests/test_restart_hint.py` on a made-up hub clock); each finding
checked against the code before it was fixed or dismissed.

- **The still clock was every test's** (an autouse fixture), so a wait
  in server that reads `time.monotonic` -- `_tries`, and the `while
  time.monotonic() < deadline` loops -- could never end in any test of
  the file. A test of the reviewed file calling `_tries(0.2, pause=0.05)`
  was still going after 30 s; here it passes in 0.5 s. No test reaches
  such a wait today (`_restart_in_place` is stood in for). The fixture
  `clock` is now asked for by the seven tests that read a hint called
  off; the rest run on the real clock and read no hint whose age
  matters.
- **It started at 0**, where a notice stamped 0 reads as one made now.
  With `since` 0 every test of the file passed, though on a hub up a
  minute one called off would be said for no time. It starts at a
  billion seconds now. That is also later than any reading of the real
  clock, so a stamp an earlier test left in server's caches
  (`_disk_sessions_cache` and the like) reads as long past, not as one
  from the future that never goes out of date: a third finding, latent,
  as no test here builds a session list. New restart-hint mutant, a
  notice stamped 0: the reviewed file passes it, this one fails it in
  five tests.
- **Three copies of one made-up clock**: `_a_clock` in
  `test_restart_handover.py`, `clock` here, and `test_external_auth.py`'s
  `clock`, which patched the time module's own `monotonic`, so asyncio's
  and pytest's too. One now, `hubkit.a_hub_clock(monkeypatch, at)`, each
  file starting it where its tests read times from: handover 0.0,
  external auth 1e6, this file 1e9.
- **Two tests aged a notice by moving its `since` back**; they move the
  clock now, as the rest do.
- **"cleared before its time" was said of a hint sent again too**: each
  pass now asserts the whole list of hints, which under the sent-again
  mutant shows the one sent twice.
- **The boundary was measured from the clock as read before the restart,
  not from the notice's stamp** (in part). A stamp more than 1 ms off that
  reading, either way, fails the test, rather than letting a mutant
  through as the review feared, but at a pass that blames the hint's
  time. Measuring from the stamp, as suggested, would let a stamp from
  any other clock through this test. The test now asserts the stamp is
  the clock's reading, and fails there first: "not stamped as the hub's
  clock read" under the wall-clock stamp mutant.

Dismissed: **"the event loop's clock" in a test's name and docstring**,
which the review read as `loop.time()`. The server's own docs call the
monotonic clock that, as the loop reads it; the made-up clock has to
stand in for the call the code makes, as the test of that name did
before the reviewed commit. Test 4's docstring says "the hub's monotonic
clock" now, as in this file the made-up clock and the loop's real one
are two.

Under `tools/stress.py`, 10 runs of each mode: the seven tests here that
ask for the clock (nine cases), the eight of `test_external_auth.py` and
the seven of `test_restart_handover.py` (fourteen cases) on `a_hub_clock`
each passed 10 of 10 under none, gil (0.2 s) and cores; test 4 took
0.01 s, 15.1 s and 0.02 s (medians). Whole files, 3 of 3 under each mode:
this one and `test_external_auth.py` together (73 tests, once the entry
above was fixed), and `test_restart_handover.py` (110 tests, 30 minutes a
run starved). Mutants: restart-hint's 27 (one new), restart-hint-channel's
2, restart-notice's 21, extauth's 40, hostnames-app's 1, and
restart-handover's 147 with its config and bridge targets' 1 each: 240 of
240 caught. Full suite: 4016 passed, 3 skipped.

## shutstatus-app's second mutant had lost its anchor — FIXED (2026-12-20)

Found while checking every mutant's anchor for the review fixes below:
shutstatus-app 2, "the notice, giving up or a refusal leaves the stop
button up", matched nothing in `static/app.js` since 0efffc2
(2026-12-19) put `Status.restart(null)` between its two lines, so every
sweep since skipped it ("anchor appears 0x") and nothing checked that
`_stopReconnecting` still lets go of the stop button. Anchored on the
line before `_nothingRunning()` now: the target's 4 of 4 caught, and
every anchor of every target is unique.

## The waits' fix, reviewed again: the last look read one line, and five lesser findings — FIXED (2026-12-20)

Found by the Opus `max` and Fable `xhigh` reviews of `f009327..e45abf5`
(the `_tries` waits, the old hub freeing its sockets before go, and the
`--detach` last look, above); each finding checked against the code
before it was fixed or dismissed.

- **The last look of `ready()` and `serves()` read one line** (both;
  Fable's first). Each look read one line, and the wait ended after the
  last look begun past it, so a ready or a failure said in time behind
  another line -- a later version's -- was left unread: the restart
  called off as "did not say it was ready within 120 s" (or "did not
  prove it serves"), the replacement stopped though it had said ready.
  Now each look reads all said by then: one read, of up to the 64 KiB no
  hub of ours says unread (`_Control.receive`, which read 4 KiB at a
  time), and every line in it (`_Control.buffered`; `_heard` returns the
  lines). A read is a look, so a replacement that keeps talking is still
  waited on no longer.
  `test_an_answer_said_in_time_behind_other_lines_is_read_in_the_last_look`
  (ready and serves; one line before the answer, or 6 KiB of them) fails
  against the code before: "did not say it was ready within 120 s", and
  serves' "could not take port" never raised; with 4 KiB reads, the
  6 KiB cases fail.
- **A `freed` key that changed nothing** (Fable; Opus on `go()` saying
  it whatever its caller had done). Told `{"go": true, "freed": true}`
  the replacement made one try where it otherwise tries for 3 s; but the
  old hub says go only once it has freed the sockets, and the first try
  takes them either way. Dropped before it shipped: go is `{"go": true}`
  and the replacement tries for 3 s whoever said it.
  `test_a_replacement_tries_to_free_its_sockets_for_3_s` pins the 3 s,
  and the hand-over test whose replacement reads go pins the message.
- **Off Windows, `_free_kept_sockets` slept 20 ms between stopping
  accepting and go** (both), nobody accepting meanwhile, before a call
  that does nothing there. It returns at once there now.
  `test_off_windows_the_old_hub_has_nothing_to_free_and_says_go_at_once`
  fails against the code before ("no running event loop": it awaited a
  turn of the loop).
- **`_bind_port` kept the refusal past its handler** (Fable): `refused =
  exc` held the exception, whose traceback held `_bind_port`'s frame,
  which held the socket returned after a retry until the cycle collector
  ran (and a closed one on every refusal). The last try now raises from
  its handler. `test_a_port_bound_after_a_refusal_is_held_by_nothing_else`
  fails against the code before: "held after its taker let go".
- **The `--detach` wait paused on a second time module** (both): its
  `import time as _time` for the sleep, while `_tries` read server's
  `time`, so a test that made up server's clock, as `_a_clock` (now
  `hubkit.a_hub_clock`) does,
  would never see the wait end. Gone with the pause below. `_detach`
  (tests/test_detach_identity.py) now makes up server's clock alone and
  fails a launch that pauses between looks on any other: against the
  code before, "the launch paused between looks on a clock other than
  server's".
- **The synchronous waits each paused by hand, `if left:
  time.sleep(x)`** (Opus): `_tries` takes a pause now, slept between
  tries and never after the last, which `_bind_port`,
  `_bind_loopback_v6`, `_await_old_hub`, `_free_of_completion_ports` and
  the `--detach` wait pass. `test_a_wait_is_over_only_after_a_try_begun_once_it_is_over`
  checks the pauses.
- **The `--detach` wait's for-else** (Opus): `rc = None if open_at else
  proc.poll()` after the loop now, `rc` set in one place.
- **The `_bind_loopback_v6` case of
  `test_a_replacement_gives_up_on_what_its_old_hub_lets_go_only_after_a_last_try`
  skipped only without IPv6** (Fable), and failed where Python has IPv6
  but `::1` cannot be bound. It skips where `_bind_loopback_v6` gives no
  socket now, as the suite's other IPv6 tests do. Run with every
  AF_INET6 bind refused (a pytest plugin), the case as it was fails
  "given up on" and now skips.

Dismissed:

- **`serves()` probes before it looks at the channel or the exit**
  (Opus): a replacement already gone when the proof wait starts costs a
  2 s probe nobody answers. Only one that died between saying ready and
  go, a race no order closes (it may die during any probe), and it costs
  2 s of a restart already being called off. Looking first would also
  lose what the last try is for: a failure said during its probe.
- **A ready from a replacement seen exited is acted on** (Opus). The
  same race: `serves()` calls the restart off a few seconds later, and
  refusing such a ready would narrow the window without closing it, as
  the replacement may exit just after the check.
- **`_heard` runs `receive(0.0)` in a worker thread** (Opus): up to
  about 200 thread hops in a 20 s proof wait, microseconds each, against
  a branch to save them.

Each new test was run against its fix put back, and failed as said
above. Mutants: the three targets on the code touched, swept whole at
the batch's last commit, every one caught: restart-handover 147 of 147
(five new -- a look reads only the first line, a read takes 4 KiB, a
pause after the last try, no pause between tries, off Windows the old
hub awaits its loop; two gone with `freed`; eleven anchored again),
detach-identity 43 of 43 (one new, the wait pausing on the time module;
two anchored again), busy-port 39 of 39 (one new, `_bind_port` keeping
the refusal; two anchored again). Every anchor of every target is
unique but shutstatus-app's second, lost since 0efffc2 (the entry
below). Under `tools/stress.py`, 10 runs of each of none, gil (0.2 s)
and cores, in four groups, every run passed: the 44 unit-level tests of
the hand-over's waits and steps (5.7 s, 743 s and 8.3 s a run,
medians), the 20 of the launch's and `--detach`'s waits (1.0 s, 141 s,
1.5 s), the 12 shutdown cases with the 12 real-process hand-overs and
`--detach` launches (26 s, 315 s, 34 s), and the
exit-signal-at-every-line test (2.7 s, 431 s, 5.6 s). One cores run of
the first group never started -- pytest exited 0xC0000142, its log
empty -- as it was launched after the shell holding the runner's console
had been stopped at its two-hour limit; run again, it passed. Full
suite: 4013 passed, 3 skipped.

## A --detach child that ended during its launch's last look was called slow — FIXED (2026-12-20)

Found while giving the `--detach` launch's wait a last look past its
20 s (the entry below). The launch asked whether its child had ended
before each look for it, never after the last: a child that ended during
that look, the wait over, was reported as "is starting ... but has not
proved it is serving there within 20 s ... If it is only slow, it will
be at ...", its output unshown and its file left in the temp directory.
Now the child is asked once more after the last look, and one that ended
is reported as failed to start, with what it said, as one that ends
earlier is. `test_a_child_that_ended_during_its_launchs_last_look_failed_to_start`
fails against the code before (the launch exits 0, saying it is slow).
A new detach-identity mutant pins it; all 42 of the target's caught, and
launchlog-server's mutant re-anchored to the block's new indentation
(caught). Under `tools/stress.py` the test and the wait's other five
passed 10 of 10 under none, gil (0.2 s) and cores. Full suite: 4008
passed, 3 skipped.

## The waits' fix, reviewed: the same flaw in five more waits, a ready wait without end, an exit read over a failure, and the 3 s bound on another process's loop — FIXED (2026-12-20)

Found by the Opus and Fable `xhigh` reviews of `5392c00..f009327` (the
fix of the stress sweep's test 2, and of `_free_of_completion_ports`,
below); each finding checked against the code before it was fixed or
dismissed. Both reviews agreed on the first four.

- **Five more waits gave up on a try begun in time, read off the clock
  after it** (both). A waiter held up between such a try and the clock
  reading gave up on what had come meanwhile. `_await_old_hub` on POSIX
  (a replacement whose old hub went before go: the `TimeoutError` left
  `take()` and the replacement exited, leaving no hub);
  `_bind_loopback_v6` (a hub of before's replacement: a false SECURITY
  warning and the browser at 127.0.0.1); the `--detach` launch's wait for
  its child ("has not proved it is serving there within 20 s" with the
  child serving); `_port_for_launch` (a port let go refused or moved off
  as held). And `_bind_port`'s own wait, which no review named (a hub of
  before's replacement, 20 s). The reviews also said the rule was written
  by hand three ways in the fix itself. Now it is written once, in
  `_tries` (design.md section 9, "Every wait"), and every such wait is
  made of it, the three of the fix among them. Tests, each with a try
  that moves a made-up clock past the wait: one for `_tries`, one each
  for `_bind_port`, `_bind_loopback_v6` and `_await_old_hub`
  (`test_a_replacement_gives_up_on_what_its_old_hub_lets_go_only_after_a_last_try`),
  `test_a_port_let_go_as_the_launch_was_held_up_past_its_wait_is_bound`
  and `test_a_child_that_served_as_its_launch_was_held_up_past_its_wait_is_opened`.
  Against f009327's `server.py` each fails: the port's `PortUnavailable`,
  [::1] given up on, "the old hub, pid 4242, has not exited in 5 s", the
  launch moving to port 0 (and refusing with `--port`), "has not proved it
  is serving there within 20 s". Not changed: waits of minutes that end
  in a notice (a sign-in watched, an MCP server's sign-in, a moved
  session's copy starting), where being late misjudges only the last
  moments and costs a notice; and the Windows wait for the old hub, the
  system's own.
- **`_Replacement.ready` had lost its bound** (both). It gave up only when
  a read timed out with no time left, so a replacement saying lines that
  are neither ready nor failed, as fast as they are read, kept it waiting
  without end, the restart lock held and every lobby saying the new
  server is starting. Now each line read is a look, and the wait ends
  after the last look begun past it, whatever that look read.
  `test_a_replacement_that_keeps_saying_other_things_is_waited_on_no_longer`
  fails against f009327 at its guard of 100 reads.
- **An exit read over the failure said before it** (Fable). `ready()` and
  `_still_taking` asked whether the replacement had exited after a read
  that found nothing: one that said why and exited between the two was
  reported as "stopped (exit 3)". Now `_Replacement._heard`, which both
  waits use, asks before the look, and counts the exit only once a look
  begun after it finds nothing; seen gone, the replacement is heard out,
  the look waiting up to 2 s for the rest of what it said or for the
  channel's end, which its exit brings. That also makes
  `test_a_replacement_that_cannot_take_the_port_says_why_and_the_hub_accepts_again`
  (test 2 below) deterministic, which Fable found still raced its
  replacement's thread through that window. Tests:
  `test_why_a_replacement_stops_is_read_though_it_stopped_as_the_hub_looked`
  (ready, serves) and `test_a_replacement_seen_gone_is_heard_out`, each
  "stopped (exit 3)" against f009327.
- **The 3 s bound on another process's loop** (both, and this file's
  entry below, which had parked it). Told go, the replacement waited up
  to 3 s, on its own clock, for the old hub's loop to take the completion
  of the accept it cancelled off its completion port; until then the
  socket could not be freed of it (checked 2026-12-20: a bare poll of
  the old hub's port frees it, and 2.5 s without one does not). An old
  hub's loop held up longer than 3 s right after go -- a loaded machine
  -- called the restart off. Fixed at the root: the old hub frees its
  kept copies itself before it says go (`_free_kept_sockets`, each try
  after a turn of its loop, so a loop held up holds the try up with it),
  and says so (`{"go": true, "freed": true}`); told that, the replacement
  takes them with one try. The 3 s stay only for an old hub of before,
  which says go without `freed` -- the first restart onto this code is
  from one -- and for one gone without saying go.
  `test_a_replacement_serves_at_once_though_the_old_hubs_loop_is_held_up_from_go`
  (two real processes, the old hub's loop held up from go until the
  replacement serves, up to 10 s) fails against f009327's code with the
  very failure: "could not take port N: socket 540 is still bound to
  another process's completion port (WinError 87)". Unit tests: the old
  hub's copies free the moment it says go, with no turn of its loop
  since (Windows), its tries until a last one past its 3 s, and the
  replacement's one try or 3 s by what go says. The completion-port
  error no longer says "another process's": the old hub frees its own.
- **The last look's probe in `serves` costs 2 s** (Opus). Dismissed: the
  extra look runs only once the wait is over, so it delays only a
  restart being called off, by at most the probe's 2 s answer wait. A
  shorter last probe would misjudge a replacement slow to answer on a
  loaded machine, the case the look is there for; a `serving` message on
  the channel would add to the protocol, with a fallback for
  replacements of before, to save those 2 s in a failure.
- **The made-up-clock tests took a socketpair's line to be readable one
  thread hop after it was sent** (Fable), which Windows' loopback-TCP
  pair does not promise. `_said` now sends and waits until the line is
  readable at the hub's end.
- **`ready()`'s made-up-clock tests covered only a ready said in time**
  (Opus). Now also a failure read past the wait, the exit paths above,
  and `_free_of_completion_ports` with two sockets, the second freed only
  by a try begun after the wait.
- **`_a_clock`'s (now `hubkit.a_hub_clock`'s) docstring said it made up
  the clock of `_Replacement`'s waits** (Opus); it replaces `server.time` whole for the test, so every
  wait in server sees it while asyncio's loop keeps the real clock. Said
  so now.
- **Mutant numbers recorded on the same day disagree** (Fable). Both were
  right for their commit's list; the note at the top of this file says
  how to read them.

Mutants: all 144 of restart-handover's swept, 143 caught. The survivor,
34, "a launch that is no restart takes what a variable names", is a gap
older than this work: since the bind-first launch (2026-12-18) `main`
binds the port before it reaches `_take_handed_sockets`, and
`test_only_a_restart_takes_what_it_was_handed`'s made-up bind raises
there, before the mutant could take anything. Fixed in the commit after
this one. Busy-port's five touched (7, 8, 14 to 16), detach-identity's
new one (41) and proxy-server's re-anchored one (39, its anchor gone
with `_bind_loopback_v6`'s reshaping): 7 of 7 caught. Every anchor of
every target on `server.py` is unique. Under `tools/stress.py`, 10 runs
of each of none, gil (0.2 s) and cores, in three groups, every run
passed: the 54 unit-level tests of the waits and the hand-over's steps
(5.7 s, 518 s and 8.7 s a run, medians), the 12 shutdown cases and the
six real-process hand-over tests (26 s, 285 s, 33 s; the never-proves
test 13.0 s unstarved, as before, the held-up-from-go one 1.2 s), and
the exit-signal-at-every-line test (2.8 s, 423 s, 5.8 s). Full suite:
4007 passed, 3 skipped.

## A socket freed while its taker was held up past the wait was given up on — FIXED (2026-12-20)

Found while fixing the stress sweep's test 2 (below), the same flaw as
the old hub's waits there, in `_free_of_completion_ports`. A replacement
told go tries for up to 3 s to free the handed sockets of the old hub's
completion port, which stays until the old hub's loop has finished the
accept it cancelled. After a failed try it read the clock, and gave up
once the 3 s had passed. A thread held up between a try begun in time and
that reading (preempted on a busy machine) gave up without trying again,
though the old hub's loop may have freed the socket meanwhile: "the
completion port stayed", and the restart called off. `_accept_again`
uses the same function. Now whether the wait is over is read before each
try, so the last try is one begun after the wait (with no wait, one try,
as before). `test_a_socket_freed_while_its_taker_was_held_up_past_its_wait_is_taken`
(a made-up clock, which the first try moves past the 3 s) fails against
the old code with the made-up "still bound" `OSError`. A new mutant pins
it; restart-handover's completion-port mutants (14 to 17, 91, 95, 96)
are 7 of 7 caught; all 134 anchors unique. Under `tools/stress.py`, the
test and the three real-process hand-over tests that go through the
function (a restart that works, one whose replacement never proves
itself, a hub of before's) each passed 10 of 10 under none, gil (0.2 s)
and cores. Full suite: 3988 passed, 3 skipped.

Not changed then: the 3 s itself, a bound on another process's loop
turning (the old hub said go right after it stopped accepting, and its
loop finished the cancelled accept at its next turn), which a stall of
the old hub's loop of over 3 s at that moment tripped. FIXED since (the
entry above): the old hub frees its kept sockets itself before it says
go, and the replacement takes them with one try.

## The starved-restart fix, reviewed: an exit signal's last window, shutdowns run inside the restart, a made-up kill that left the channel open — FIXED (2026-12-20)

Found by the Opus and Fable `xhigh` reviews of `5ebbb13..e2a9d6f`, the
fix of entry 1 in the section below; each finding checked against the
code before it was fixed or dismissed.

- **An exit signal handled just after the hub's last check stopped a
  replacement the hub then left for** (both reviews). Once the
  replacement had proved it serves, `_restart_in_place` checked
  `_exiting`, and only then, in its `finally`, let go of
  `_handing_over_to`. A Ctrl+C handled between the two found the
  replacement and stopped it, and the hub answered "restarting" and told
  its tabs `server_restart`: the failure the fix was for, in a window
  design.md had accepted, as no test could pin it. Now the hub lets go
  before the check. A handler run before the letting go stops the
  replacement and is seen by the check; one run after finds none to stop.
  Deferring the handler's kill to the event loop (`call_soon_threadsafe`)
  would have closed the window too, but a hub whose loop was held up
  would then leave the replacement running until the loop turned again,
  and it needs a loop to be running at all: the handler stops it at once.
  `test_an_exit_signal_handled_anywhere_in_a_restart_calls_it_off_or_lets_it_be`
  pins it deterministically: it runs the handler at each line of
  `_restart_in_place` in turn (`sys.monitoring` line events, 31 lines)
  and requires one of three outcomes: refused, called off with the
  replacement stopped, or through with it untouched. With the old order
  it fails at the `finally`'s line: "restarting", and the events
  `["stopped", "go", "killed", "leaving"]`. A new mutant pins the order.
- **design.md said the handler runs "between any two bytecodes"**
  (Opus). CPython runs it wherever the thread next looks for a signal:
  calls, backward jumps, a coroutine's resuming. Reworded; the order
  holds under either.
- **The spawn window was handled roundabout** (Opus). An exit signal
  handled while the replacement's process was being started had the hub
  kill it, wait for its `ready` from a dead process, and only then call
  the restart off. Now the hub checks `_exiting` before it waits and
  calls the restart off there and then, which stops the replacement. The
  spawn test requires that `ready` is never awaited; with the old code it
  fails (`[-9] == []`).
- **The 12 shutdown cases ran every shutdown inline in the restart's own
  task** (Opus), **and checked the replacement only after the whole
  shutdown** (Fable). Shut down server and the auto-shutdown now run as
  tasks of their own, started as the hub starts them (`api_shutdown` as
  a task, `_maybe_start_shutdown_timer`), the restart going on beside
  them once they have stopped it; the exit signal's handler stays inline,
  where the loop's thread is. Each step a shutdown takes after stopping
  the restart -- telling the tabs, stopping the sessions, telling uvicorn
  -- records whether the replacement is stopped by then. With
  `_stop_the_restart_with_the_hub()` moved after `_stop_sessions_for_exit()`
  in both paths (Fable's scenario), the new test fails all eight of those
  cases ("the replacement was left", `[False, False] == [True, True]`),
  where the old one passed all 12. Two new mutants pin it.
- **The made-up replacement's kill left its end of the control channel
  open** (Opus), so the hub waited out a 0.5 s read and polled its exit,
  where a real kill ends the channel and the hub reads that end. The kill
  in `_in_place` now shuts the replacement's end for writing: the
  "starting" cases take the hub's own path, in 0.07 s rather than 0.6 s.
  A made-up replacement stopped before it spoke now ends quietly, rather
  than raise in its thread.
- **The wrapper passed on only positional arguments, and a failure of
  its own was reported as "the replacement was left"** (Opus). It passes
  keywords on too. The test asserts the answer first, which says a
  failure of the test's own that the restart's catch-all took for a
  hand-over failed; a shutdown task's own failure is raised from the
  task.
- **The shutting-down wording was written in three places, two of them
  never shown** (both). It is `_SHUTTING_DOWN` now, used by the refusal,
  the three call-offs and the answer. Not made: Fable's helper that awaits
  an answer and then checks `_exiting`. The last check must follow the
  letting go, which such a helper would put back between the await and
  the check.
- **The stress-sweep section of this file still said four open
  failures** (Fable): its heading, intro and table now say three open,
  one fixed.

Mutants: restart-handover's 43 to 74 -- the hand-over, all 20 of the
shutdown's (three new) and the leaving -- 32 of 32 caught; all 129
anchors unique. Under `tools/stress.py`, 10 runs of each mode: the 12
shutdown cases, the spawn test and the other three shutdown tests each
passed 10 of 10 under none, gil (0.2 s) and cores, the median case
taking 0.07 s, 11 to 16 s and 0.24 to 0.32 s; the new sweep test passed
10 of 10 under each, in 2.0 s, 409 s and 4.9 s. Full suite: 3983
passed, 3 skipped.

## Four tests failed with the test's thread starved and passed without — all four FIXED (found 2026-12-19)

Found by the first sweep of `tools/starve.py` and `tools/stress.py`
(design.md section 10, "Starving the tests on purpose"). Each passed every
unstarved run, alone and in a full suite. Each failed under `--starve-gil`,
because it took for granted that its own threads get the CPU, or the
GIL, within a fixed time. Tests 1 and 2 were the hub's faults as well;
test 3 was the test's, and the look into it found a narrower fault of the
hub's beside it; test 4 was the test's alone. All four are FIXED
(2026-12-20), each in a task of its own: nothing in this section is open.
Rerun any of them with, for example:

```
python tools/stress.py --runs 5 --mode none,gil "tests/test_restart_hint.py::test_a_restart_called_off_says_why_briefly_then_clears"
```

What was run, every run at idle priority through `tools/lowprio.py` on a
machine busy with other work:

- The whole suite once unstarved: 3954 passed, 3 skipped, 370 s.
- The whole suite once GIL-starved at `--interval 0.01`, the call phase
  (0.2 s would have taken hours: design.md). The run went in two parts,
  2,781 tests and then the remaining 1,176, because the first part
  showed a cost the tool then stopped paying (pytest's own `mktemp`).
  Summed test time grew x19.6 (247 s to 4,846 s for the first 2,781),
  and the median test from 18 ms to 0.57 s. Only the first test below
  failed (its three "told go" cases).
- The seven timing-sensitive files (`test_restart_handover.py`,
  `test_loop_watchdog.py`, `test_detach_identity.py`, `test_busy_port.py`,
  `test_file_replace.py`, `test_restart_notice.py`, `test_restart_hint.py`,
  342 tests), three runs each of none, gil (0.2 s, the call) and cores
  (six idle spinners on one CPU), taking turns. None: 342 of 342 passed
  in each, 45 s of tests. Gil: 336 passed and the same six failed in each
  (the three cases of 1 and tests 2 to 4 below), 2,513 to 2,535 s of tests
  (x56). Cores: 342 of 342 passed in each, 65 to 135 s of tests (x1.4 to
  x3); the spinners had the CPU (62 s of it in a 68 s run, the tests'
  process 3 s), but these tests need little CPU and are scheduled ahead
  of the spinners when their waits end. (The gil run 3 was killed with
  its runner 272 tests in, and the three files it had not finished, 156
  tests, were run again on their own; a background job's time limit took
  the runner's whole tree, which is why `stress.py` now writes its
  summary after every run.) One more
  run with gil and cores at once passed all 342 in 381 s. It showed that
  together they starve less than gil alone, which the plugin now refuses
  (design.md, "Not both at once").

  Each test below, in those runs (each before its fix; since, each
  passes 10 of 10 under each mode, below):

  | test | none | gil 0.2 s | cores |
  |---|---|---|---|
  | 1, each "told go" case (before its fix) | 3 of 3, 0.3 to 0.4 s | 0 of 3, 15 to 16 s | 3 of 3, 0.4 s |
  | 2 (before its fix) | 3 of 3, 0.17 s | 0 of 3, 16 s | 3 of 3, 0.30 s |
  | 3 (before its fix) | 3 of 3, 0.01 s | 0 of 3 (and 0 of 1 more), 12 s | 3 of 3, 0.05 s |
  | 4 (before its fix) | 3 of 3, 0.01 s | 0 of 3, 11 s | 3 of 3, 0.07 s |

**1. `test_restart_handover.py::test_a_hub_shut_down_during_a_restart_takes_its_replacement_with_it`,
its three "told go" cases — FIXED (2026-12-20), in the test and in the
hub.** The cause was both. The test shut the hub down after a fixed
0.2 s, taking for granted that the hub had said go by then. And what
the starved runs showed was a fault of the hub's own:
`_restart_in_place` acted on an answer of the replacement's that was on
its way when a shutdown stopped the replacement. A `ready` read after the
shutdown had the hub, which was shutting down, stop accepting and say go
to the process it had stopped (harmless, but the
hub was unreachable for the rest of its exit, while its sessions
stopped). The same race at the other await was worse. A proof that it
serves, in flight while the shutdown stopped it, had the hub answer
"restarting" and leave for the dead replacement, telling its tabs
`server_restart`: they then wait to reload onto a new server that never
comes, where they should say the server shut down. Now `_restart_in_place`
checks `_exiting` after each of the two awaits (`rep.ready`, `rep.serves`)
and calls the restart off as shutting down. The test no longer waits a
time. It runs the shutdown exactly at each of four moments: before
each of the two answers comes, and once it has come but before the hub
acts on it (`_SHUT_DOWN_WHEN`, by wrapping `_Replacement.ready` and
`.serves`). That makes 12 cases. Without the fix, the six "on its way"
cases fail, and so does
`test_a_hub_told_to_exit_as_its_replacement_is_started_stops_it`,
which until now tolerated the stale `ready` and now requires
`events == ["killed"]`. Two mutants pin the two checks. The sweep of the
old hub's mutants found two weaknesses in the first version of this.
First, the test asserted "the replacement was left" inside the wrapped
await. That runs within `_restart_in_place`, whose catch-all took the
failed assertion for a hand-over that failed, and stopped the replacement
itself. So two mutants that leave the replacement running survived: the
kill taken out of `_stop_the_restart_with_the_hub`, and
`_handing_over_to` never set. The test now records the check and
asserts it afterwards. Second, the new check after `ready` also calls off
a restart whose exit signal came while the replacement was being
started, but only once the replacement says it is ready, and the hub may
have exited by then. So removing the stop made there and then survived
too. The test now requires that the replacement be stopped already when
the hub begins to wait for it.

Under `tools/stress.py`, the 12 cases and the spawn test each passed 10
of 10 runs under each of none, gil (0.2 s) and cores, and all passed 10
of 10 under gil at 0.01 s. The median case took 0.06 s under none (0.6 s
for "starting", which waits out one 0.5 s read), 13 to 17 s under gil at
0.2 s, and 0.2 to 0.8 s under cores. What the entry said:

Each fails with `events == ["killed",
"stopped", "go"]` where the test expects `["stopped", "go", "killed"]`.
The answer is still the right one ("Restart called off: this server is
shutting down."). The three "starting" cases pass however starved.

| case | none | gil 0.01 s | gil 0.2 s |
|---|---|---|---|
| Ctrl+C, told go | 5 of 5 | 2 of 5 | 1 of 5 |
| Shut down server, told go | 5 of 5 | 0 of 5 | 1 of 5 |
| auto-shutdown, told go | 5 of 5 | 0 of 5 | 0 of 5 |

Each case takes 0.3 s unstarved, 1.2 s at 0.01 and 14 to 16 s at 0.2.
`_in_place` awaits a fixed `asyncio.sleep(0.2)` before `during()` shuts
the hub down. It takes for granted that by then the made-up replacement's
thread has sent `{"ready": "handed"}` and the hub has stopped accepting
and said go. Starved, it has not. The shutdown kills the replacement
first; then the hub still acts on the `ready` that was on its way: it
stops accepting and tells the replacement, already killed, to go. (All
three events are recorded on the event loop's thread, so their order is
the order things happened in.) The fix should make the test wait for the
state it means, `go` in the events, rather than a time. It should also
settle whether `_restart_in_place` ought to act on a `ready` that arrives
after a shutdown has killed its replacement. As far as seen that is
harmless (a hub shutting down stops accepting; a dead process is told to
go), but it is not what the test's docstring describes.

**2. `test_restart_handover.py::test_a_replacement_that_cannot_take_the_port_says_why_and_the_hub_accepts_again`
— FIXED (2026-12-20), in the test and in the hub.** The cause was both.
The test raced its made-up replacement's thread against a 1 s wait for
the proof. And the hub's wait ended on the clock alone.
`_Replacement.serves` read the control channel only at the top of each
pass (read, probe the port, sleep 0.1 s) and stopped once the clock ran
out, without looking again. On 2026-12-20 the failure came back 1 time
in 10 GIL-starved runs, not the sweep's 3 in 3. A probe test that timed
the wait caught it in 1 of 15 more: `serves` began at 0, the replacement
said `failed` at 0.616 s, and the hub called the restart off at 1.343 s
as "did not prove it serves port 8431 within 1 s", the `failed` still
unread in the channel. One pass of the loop took over 0.7 s starved, and
the deadline passed inside it.

That is the hub's fault, not only the test's: the hub may be held up
past its wait (its loop or its thread late on a busy machine) having
last looked in time. Then it gave the user the wrong reason. And a
replacement that began to serve after the hub's last probe but within
the wait was stopped, a restart that would have worked called off
because the hub was late to look. In the real hub each pass takes up
to 2.1 s (the probe waits 2 s for an answer while nobody accepts), so
a failure said in the last 2 s of the 20 s was misreported whatever
the load. `_Replacement.ready` had the same flaw, more narrowly: a ready
said between two of its reads, the hub then held up past the 120 s, was
never read.

Now each wait is over only once a look begun after it has found
nothing. `serves` notes whether the wait is over before each look
(read, then probe), gives up only after such a look, and reads once more
after it, so a failure said during that last probe is the answer too.
`ready` gives up only when a read begun with no time left (a read with no
wait) finds nothing. The cost: a replacement that never proves itself is
called off up to 2 s later, as the last look's probe waits its 2 s for an
answer nobody gives. The real-process never-proves test, with its 3 s
wait, went from 11.0 s to 13.0 s. The test's waits are now bounds that only a failure
waits out: `_in_place` waits 60 s for the ready and, by default, 60 s for
the proof. `test_a_replacement_that_never_proves_itself_...` passes its
1 s, as its timeout is what it tests. The test's own wait now ends on
the replacement's `failed`.

New regression tests, each with a made-up clock that the test moves
(`_a_clock`, now `hubkit.a_hub_clock`): `test_the_old_hub_gives_its_replacement_up_only_after_a_look_begun_once_its_wait_is_over`
(three cases: the replacement serves, said why in time, or says why in
the last look; each time the clock jumps past the 20 s wait during the
first probe), and `test_a_ready_said_in_time_is_taken_though_the_hub_reads_it_past_its_wait`.
Against the old hub all four fail: "did not prove it serves port 8431
within 20 s" three times, "did not say it was ready within 120 s" once.
Four new mutants pin it; two were re-anchored into `_still_taking`.

Under `tools/stress.py`, 10 runs of each mode: the test, the never-proves
test, the four new cases and `serves`' and `ready`'s own two unit tests
each passed 10 of 10 under none, gil (0.2 s) and cores. The test took
0.19 s, 12.1 s and 0.36 s (medians). Alone, it fails against each of
three mutants: the failure not passed on, the exit read first (both
"stopped (exit 3) before it served port 8431"), and no accepting again.
Mutants: restart-handover's 40 to 80, 86 to 91, 94 and 95 (the
hand-over, the waits, the call-offs, the shutdowns, stopping and
accepting again, the completion port) -- 49 of 49 caught; all 133
anchors unique. Full suite: 3987 passed, 3 skipped.

**3. `test_file_replace.py::test_a_rename_under_way_that_does_not_end_is_given_up_on`
— FIXED (2026-12-20), in the test; and a narrower fault of the hub's,
found beside it, fixed in `file_replace`.** The test wrote its temporary
file and then made its 20 tries on the real clock, taking for granted
that they end within `_FRESH_TMP_S` (10 s) of the write. Starved, each
try's blocking calls (the open, the folder's listing, the stat) wait
for the GIL behind the 0.2 s switch interval: a try took about 0.6 s in
the test, and 1.0 s in a probe that timed each look (2026-12-20). The
probe's first nine looks found the temporary file fresh, 0.8 s to 9.0 s
old; the tenth found it 10.06 s old and took it for a write that died,
opened once more, and raised `FileNotFoundError` -- at the tenth try,
not the twentieth. By `file_replace`'s own rule that answer was right: a
temporary file still there more than 10 s after its write is a write
that died, and the file is not there. The reader's wait has no flaw of
the restart's kind (its last look begun before the deadline, design.md
§9, "Every wait"). It counts its tries rather than reading a clock, and
its last try comes after its last pause however late its thread is: held
up, it only waits longer. Nor need it count the window from its own first
look: a reader slow enough to see the temporary file go stale is answered
as a reader looking then would be. So it needs no `_tries`.

The test now stands `file_replace`'s clock where the temporary file was
written (`_a_clock`: `file_replace.time` replaced by the time module but
for `time` and `sleep`), so every look finds it fresh however long the
tries take. It still proves that a rename that does not end is given up
on after `_TRIES` tries, as `BeingReplaced`. Run alone, it fails against
each of three mutants: the rename not waited out, taken for no file, and
tried once more than a second's worth.

The hub's fault: the window counted from the temporary file's write, but
the rename it stands for may begin long after. The writer's tries are
counted, not timed. A virus scanner reading the file just written, waited
out, and the writer's thread late after each wait on a loaded machine,
could put the rename more than 10 s after the write. A reader in another
hub that missed the file during that rename (it is missing for up to
30 ms) then took it for none: a record acted on as absent, a table saved
over. Now each try of `_rename` stamps the temporary file as written as
it begins: `SetFileTime` through the handle it renames by, which now also
asks for `FILE_WRITE_ATTRIBUTES`, a right no sharing limits. Measured
2026-12-20 on C: and D: (build 26300): the folder's listing, which
`_replace_under_way` reads, and `os.stat` both show the stamp at once,
the handle still open. Two cases remain: a hub of older code, whose
`<name>.tmp` is not stamped, and a rename that itself takes more than
10 s (a share that does not answer), which no stamp can cover. New
regression test, Windows only:
`test_a_rename_made_long_after_its_write_is_a_rename_under_way`. A
scanner holds the file, each of the writer's waits moves the made-up
clock 5 s, the third lets the scanner go, and a look made as the rename
begins must find it under way. Without the stamp it finds
`FileNotFoundError`. Four new mutants pin the stamp: none made, counted
from 1970, in microseconds, and the handle without
`FILE_WRITE_ATTRIBUTES`. Each fails the new test alone.

The Opus and Fable `xhigh` reviews of `61262e8..ee21575` found that the
stamp, a safeguard for readers, could refuse the write itself. An ACL or a
share may allow a file's rename and not the setting of its times. It then
refused the handle that asked for both, and the write was refused for a
second and lost. Measured 2026-12-20 with an ACL denying everyone
`FILE_WRITE_ATTRIBUTES` (`icacls /deny *S-1-1-0:(WA)`): a handle asking for
`DELETE` alone opens; one asking for the right as well is refused
(`ERROR_ACCESS_DENIED`); and `_rename` raised where `os.replace` renamed.
Now a handle refused so is opened again without the right, the stamp is
refused, and the file is renamed unstamped. A stamp that cannot be made was
logged at debug level, so the fault it guards against came back unseen. It
is now a warning, once per folder (`_unstamped_in`). Regression test,
Windows only, with an ACL made for real:
`test_a_file_that_may_be_renamed_but_not_stamped_is_put_in_place`. It fails
with either fix undone. Four new mutants: the refusal raised, the write
ended at the failed stamp, the warning never made, and the warning made at
every write.

The same reviews found that the stamp helped only where the folder's
listing showed it at once. `_replace_under_way` took the temporary file's
age from the listing (`DirEntry.stat()`, the copy of each file's times
that `FindNextFile` returns), and that had been measured on NTFS alone.
Measured 2026-12-20 (build 26300): on C: and through a loopback SMB share
(`\\localhost\C$`), a stamp showed in the listing and in `os.stat` at
once, the handle still open. But the listing does lag the file's own
times on NTFS itself: after a write through a handle still open, the
listing held the time from 21 s before and `os.stat` the write's, until
the handle closed. ReFS and other shares are not measured. The reader now
asks the file (`os.stat`), which costs one call per temporary file of the
right name beside a file found missing: rare. Regression test, Windows
only, with that lag made for real:
`test_a_temporary_file_is_taken_for_as_old_as_it_says_not_as_its_folder_lists_it`.
With the listing's copy taken again it finds `FileNotFoundError`. One new
mutant: the age taken from the listing.

Under `tools/stress.py`, 10 runs of each mode: the test, the new test and
the rest of the rename-under-way tests (12 in all) each passed 10 of 10
under none, gil (0.2 s) and cores. The test took 0.01 s, 20.6 s and
0.02 s (medians): twice, starved, the 10 s it used to have to finish in;
the new test 0.01 s, 2.6 s and 0.06 s. Mutants: file-replace's 62
(four new) and file-replace-wakeup's one, 63 of 63 caught; all 63
anchors unique. Full suite: 4014 passed, 3 skipped.

After the reviews' follow-ups, under `tools/stress.py`, 10 runs of each
mode: the rename-under-way tests with the two new ones (14 in all) each
passed 10 of 10 under none, gil (0.2 s) and cores. The new tests took
0.02 s, 13.6 s and 0.13 s (the stamp refused), and 0.01 s, 27.3 s and
0.01 s (the listing behind). Starved, the listing still lagged for all
27 s of a run: the premise holds while the handle stays open. Mutants:
file-replace's 67 (five new) and file-replace-wakeup's one, 68 of 68
caught. Full suite: 4016 passed, 3 skipped. `_FRESH_TMP_S` stays 10 s,
though the stamp now dates a temporary file from its rename. The window
must outlast the time from the stamp to the rename's end, which a loaded
machine or a slow share can stretch, and hubs of older code do not stamp.
Too long costs only this: a file whose first write died before its rename
reads as one that cannot be read, not as none, for 10 s.

**4. `test_restart_hint.py::test_a_restart_called_off_says_why_briefly_then_clears`
— FIXED (2026-12-20), in the test; the hub was not at fault.** Each
failure was "cleared before its time" (`assert 3 == 2`). The test moved
the notice's `since` back to 5 s short of `_RESTART_HINT_SECS` and
expected the next pass to keep the hint, on the real clock: it took for
granted that under 5 s went by between the notice being made (in
`api_restart`) and that pass. A probe that timed each step, run three
times GIL-starved (2026-12-20), found where the time went. The hint was
pushed at once, 0.0 s after the notice. Then the first `asyncio.run` took
1.9 to 2.5 s to close its loop, and the second 2.5 to 3.3 s to make one,
so the pass came 4.7 to 5.8 s after the notice. That was over 5 s once in
three, and the test itself, run again that day, failed 1 of 3 starved
(the sweep's 0 of 3 came on another day's load). The time went to closing
one event loop and making the next, each blocking call waiting for the
GIL, none of it in the hub's code.

The hub was not at fault. The hint's age is read on the monotonic clock
(the event loop's), which a change of the wall clock does not move. The
push follows the notice with no await between: `_restart_in_place`
returns the call-off's answer, and `api_restart` tells the tabs at once,
the hint first. A starved hub's ticker, late, only keeps the hint past its
minute until its next pass, which is all "briefly" promises; a tab that
attaches meanwhile is sent the hint as it then is. So no hint lingers or
vanishes wrongly on a loaded machine, and the hub needed no change.

Now every test in the file runs on a made-up hub clock, which stands
still unless the test moves it: the autouse fixture `clock` replaces
`server.time` by the time module but for `monotonic`, as
`test_restart_handover`'s `_a_clock` does. (Since reviewed, at the top
of this file: the clock is asked for by the tests that read a hint
called off, starts at a billion seconds, and is `hubkit.a_hub_clock`,
which `_a_clock` became.) The test calls the restart
off, sets the clock 1 ms short of `_RESTART_HINT_SECS` after the notice
was made, where the pass must keep the hint, and then to
`_RESTART_HINT_SECS`, where it must clear it. That leaves no margin and
pins the exact boundary. The file's other hints read soon after their
notice had a 60 s margin of the same kind, which the still clock ends
too: a dismissal's, the short hint's, a refusal's giving back one called
off, and a slow tab's newest. `test_its_time_is_the_event_loops` now
moves the made-up clock instead of the time module's own `monotonic`,
which asyncio's loop and pytest read too.

Run alone, the test fails against each of eight mutants: one called off
said for ever, for half its time, a moment past it (`<=`), or not at all;
timed by the wall clock; stamped by the wall clock; a hint sent again
though nothing changed; and a refusal leaving the tabs saying one is
under way. Two of those mutants are new (half its time, and a moment
past it); the old test's margins could not catch the second (the old file
let it through, checked).

Under `tools/stress.py`, 10 runs of each mode: the test and
`test_its_time_is_the_event_loops` each passed 10 of 10 under none, gil
(0.2 s) and cores. The test took 0.01 s, 15.6 s and 0.01 s (medians).
Cores grew nothing, as in the sweep: the test needs little CPU. The whole
file, 22 tests, each on the still clock, passed 3 of 3 under each mode
(its tests 0.26 s, 128 s and 0.48 s).
Mutants: restart-hint's 26 (two new) and restart-hint-channel's 2, 28 of
28 caught. Full suite: 4016 passed, 3 skipped.

## The port tests' fix, reviewed: a control that could not miss, a probe blind while the test connected, a replacement killed by a bare pid — FIXED (2026-12-19)

Found by an Opus `xhigh` review of `0223efa..461ae04`, the fix below;
each finding checked against the code before it was fixed or dismissed.
All in `tests/test_restart_handover.py`.

- **The bind-again control could not fail for a probe that misses a brief
  gap.** Its replacement bound again only once the probe had found the
  port free, so the gap lasted until it was seen. Now it binds again once
  the old hub has let the port go, as a replacement of before did, and
  then lets the port go itself, 50 ms at a time on its own clock, holding
  it between for a random 10 to 50 ms (a steady one let a probe keep step
  with the gaps, missing each), until the test has seen it free (the file
  `seen`; 30 s bounds only a failure). Only how many gaps there are waits
  for the probe, never how long one lasts. With a probe that sees no gap
  shorter than 0.3 s, the control now fails, where the reviewed one
  passed. Unstarved, the probe catches the old hub's own exit-and-rebind
  (at most 0.2 s, `_bind_port`'s retry) and the replacement never lets
  go; with the test's thread starved, in a scratch run of 12 it took 12
  to 38 of the replacement's gaps (110 once, the test's main thread held
  up in an import meanwhile).
- **The probe shared a thread with the test's connects**, and was blind
  through each: in `_restart`, a connect while nobody listens takes its
  whole 2 s on Windows; in `_hand_over`, `_who_answers` waits up to 5 s for
  an answer while nobody accepts, the hand-over's own critical moment.
  Both probe from a thread of their own now (`_probing`), as
  `tests/test_detach_identity.py` did, whose port test uses `_probing` now
  too (a probe made to find the port always free fails it).
- **The failure messages reached two assertions of four**, and were built
  on every run, a system-wide `net_connections` scan among it. `_restart`
  and `_hand_over` are context managers now, yielding with the
  replacement still there, and every assertion of the five tests asks
  `got.why()`, which runs only on a failure.
- **The cleanup could leak both processes**: `old.wait(10)` timing out
  skipped the replacement's kill, and nothing killed the old hub; and the
  watch was set up outside the `try`. Both helpers kill the replacement
  first now, then the old hub if it has not left within 10 s (`_end`),
  everything after the spawn inside the `try`.
- **The replacement was killed by a bare pid**, which on POSIX may by then
  be another process's. `_owning` kills it by the handle it holds on
  Windows, and elsewhere by the `psutil.Process` made while it ran, which
  refuses a pid reused; it no longer makes a `psutil.Process` on Windows
  that it never used, and on POSIX it takes a zombie for ended, where
  `is_running()` called it running. `_hand_over` killed its replacement by
  a pid read once the test had ended, after the old hub had stopped it, in
  two of its three tests: it is held from the moment it writes its pid.
- **The replacement's output could be lost or misread**: block-buffered,
  and in the code page's encoding, read as UTF-8. The made-up hubs run
  with `PYTHONUNBUFFERED=1` and `PYTHONIOENCODING=utf-8`, which their
  replacements inherit (`_child_env`).
- **`_hand_over`'s replacement printed to nowhere** (`CREATE_NO_WINDOW`
  and no standard handles), as `_restart`'s did before the fix below: its
  output goes to a file too, which the messages of its three tests
  report.
- **`_on_port` repeated `server._port_holder`**: the message uses
  `_port_holder`, which names what listens on the port; why a bind failed
  the replacement's own output says.
- **`looked.touch()` ran on every turn of the loop**: gone with
  `_restart`'s `looked`; `seen` is touched once.

Found meanwhile: **`test_a_replacement_that_never_proves_itself_leaves_the_old_hub_serving`
could not see a replacement left running.** It looked for the
replacement's pid after `_hand_over`'s cleanup had killed whatever had
that pid. With the old hub made to leave its replacement running, the
test failed only by chance: `NoSuchProcess`, from the process the cleanup
was killing. It asks `got.fate()` now, before the cleanup.

And two the probe's own thread brought, with the test's thread starved
(a spinning thread, switch interval 0.2 s; now `tools/starve.py`'s
`--starve-gil`, run again and again by `tools/stress.py`: design.md
section 10, "Starving the tests on purpose"):

- `test_a_replacement_that_cannot_start_leaves_the_old_hub_as_it_was`
  failed 2 runs of 5, having seen nobody answer while the old hub served
  on: the made-up old hub served for 3 s after a restart called off, and
  the test, sharing the GIL with one thread more, looked only once, as the
  hub left (the reviewed tests passed 10 of 10 so). The made-up hub serves
  on now until the test has seen it answer since (the file `looked`; 30 s
  bounds only a failure).
- `test_a_replacement_that_never_proves_itself_leaves_the_old_hub_serving`
  then failed 1 run of 15 on a free port: the old hub's own exit, which
  had let the port go and was still not over 0.25 s on (its event loop
  shutting down), where the quarter-second was all that told an exit from
  a gap. A probe every 5 ms finds that moment where one every few seconds
  seldom did. A free port counts now only if the test had not yet let
  the old hub go when the probe found it (`looked`, read after the probe),
  and the quarter-second stays for an old hub that leaves of itself.

Runs at idle priority through `tools/lowprio.py`, after the fixes: of
each port test, 30 of 30 unstarved, 20 of 20 pinned to one core beside
six idle spinners and 12 of 12 beside twelve, 10 of 10 with the test's
thread starved, 10 of 10 with both; of each hand-over test, 10 of 10
unstarved, 4 of 4 beside twelve spinners, 8 of 8 starved, 5 of 5 with
both. Each test fails when what it guards is broken: a blind probe, or
one that sees no gap under 0.3 s, fails the control, the replacement
having let the port go some 370 times in its 30 s; an old hub that hands
no sockets over fails the never-free test, with the replacement's own
warning in the message; and an old hub that leaves its replacement
running fails the never-proves test on `got.fate()`.

Not acted on: the review held that FIXED entries do not belong in this
file. That is the user's decision for the whole file: `design.md` calls it
"unsolved bugs, tech debt, and a log of notable fixes", and code, tests
and `design.md` name eight FIXED entries by their titles.

## `test_without_the_hand_over_the_port_is_free_for_a_moment` failed once in a full suite run — FIXED (2026-12-19)

`tests/test_restart_handover.py`. Seen once, in a full `pytest tests/` run
through `tools/lowprio.py` (idle priority, the machine busy with other
work): `assert answered == b"new"` failed with `answered` still `None`,
so within `_restart`'s 40 s nothing answered `new` on the port. It passed
five runs out of five straight after. The test itself was at fault, twice
over; the restart code was not.

- **The replacement died before it bound.** `NEW`, the made-up
  replacement that binds the port again, waited for the old hub with
  `psutil.Process(os.getppid()).wait(30)`. `OLD` exits 1 s after starting
  it, and psutil raises `NoSuchProcess` for a process that has exited,
  even while the test still holds a handle to it (checked): a replacement
  slow to get through `import server`, as one at idle priority on a busy
  machine can be, died there. Its traceback went nowhere, as it was
  started with `CREATE_NO_WINDOW` and no standard handles. Reproduced with
  the test pinned to one core beside six idle-priority spinning processes:
  1 run in 8 failed so, with the traceback in the new message. (The hub's
  own wait for an old hub, `_await_old_hub`, takes `NoSuchProcess` for
  gone.)
- **The probe could miss the gap.** It ran before the test read the old
  hub's exit, so an exit between the two sent the loop into a connect,
  which on Windows takes its whole 2 s timeout while nobody listens on
  the port; the replacement bound 0.3 s after the exit, unseen, and
  `assert taken` failed. With the test's own thread starved (a spinning
  thread and `sys.setswitchinterval(0.2)`, now `tools/starve.py`'s
  `--starve-gil`), 16 runs in 20 failed so.
- **Not the ephemeral-port reading:** Windows hands out its dynamic ports
  in order, `bind` to port 0 and `connect` alike from one pool (63860,
  63861, ... in a row, measured), so a port just let go comes round again
  only after some 16,000 others.

Now the replacement binds again only once the test's probe has looked at
the port with the old hub gone: the test reads the exit before it probes,
and once a probe after it has found the port free it writes a file the
replacement waits for (`looked`; a 10 s bound on the one side and 30 s on
the other bound only a failure). The gap lasts until it is seen, however
slowly either runs, and the test still fails where the port is never
free. The replacement's output goes to a file, and both port tests'
messages say what answered, what the replacement said, whether it still
runs or how it exited (a handle held to it, on Windows), what holds the
port, and what the replacement printed. (The review above replaced the
handshake: it let the probe set how long the gap lasted.)

Runs at idle priority through `tools/lowprio.py`, after the fix: 30 of 30
of each port test unstarved; 20 of 20 of each with the test pinned to one
core beside six spinners, and 12 of 12 of the bind-again test beside
twelve, where the old replacement failed 3 of 12, each time with
`NoSuchProcess`; 10 of 10 with the test's thread starved; 5 of 5 with
both. With the probe made blind, the bind-again test fails at `assert
taken`, as it does when the restart is a hand-over, which leaves no gap;
and the never-free test fails on the exit-and-rebind.

## The loop watchdog's rewrite, reviewed: a timer `stop()` left running, a near stall taken for one, a stall's end lost at shutdown — FIXED (2026-12-19)

Found by an Opus `xhigh` review of `10c3804..58629db`, the watchdog's
rewrite and the two file-replace test fixes above; each finding checked
against the code before it was fixed or dismissed.

- **`stop()` left the beat's timer running.** It beat before it set the
  stop, so its beat set a new timer going, and the cancel that followed
  cancelled that one: the timer already pending ran up to 0.25 s later, on
  the stopped watch. `stop()` now cancels the pending timer first, and its
  beat sets none going. `test_a_stop_on_the_loop_ends_its_heartbeat`.
- **`stop()` from another thread cancelled the loop's timer there**, which
  asyncio does not allow off the loop's thread: it races the beat that
  replaces the timer, and the loop's count of cancelled timers. It leaves
  the timer alone now, and the next beat sees the stop and is the last.
  `test_a_stop_anywhere_but_on_the_running_loop_is_no_beat` records the
  thread every cancel runs on.
- **A silence just short of a stall could be reported as one.** A look took
  the beats, then read the time: a beat that came between (the loop
  answering at 0.99 s) went unseen, and the silence was counted on past it,
  with the stack of whatever the loop did next. The time is read before the
  beats now. A beat the loop has timed but not yet handed over can still be
  missed, but the loop is then inside the beat, and the stack says so.
  `test_a_beat_that_comes_as_the_thread_takes_the_beats_is_no_stall`.
- **The end of a stall that `stop()` said could be lost** when the loop
  stopped, or was closed, in the middle of a look: the look took the beats
  before `stop()`'s came, then found the loop stopped and dropped the stall
  it had reported, or closed, and left without the last beats. Whether the
  loop runs is read first now: a loop seen stopped has handed over every
  beat it made, and the last beat of one seen running is taken by the
  stopped thread. `test_a_stall_stop_ends_is_logged_though_the_loop_ends_as_the_thread_looks`
  (stopped, and closed).
- **"Over before the watchdog looked"** was said of a stall the thread had
  looked in, too early to see a stall: the usual case, a stall of 1.0 to
  1.25 s. It says "over before the watchdog caught it" now.
  `test_a_stall_the_thread_looked_in_too_early_is_said_uncaught`.
- **The tests' handler took every watchdog's words**, a hub's left running
  by another test among them. It takes its own dog's thread's alone.
  `test_a_watch_hears_its_own_dog_alone`.
- **`_the_rename_ends_at_the_first_wait`** (`tests/test_file_replace.py`)
  still renamed the temporary file it had just written with a bare
  `os.replace`: the scanner race fixed in the two tests above, on the
  source this time (`WinError 32`), raised from inside the faked wait. It
  renames with `replace_retrying` on real waits now. Proved with a plugin
  that holds each `*.tmp` written open for 0.3 s: the bare rename fails all
  three tests that use it with `WinError 32`, the new one passes them.

Dismissed: a stall the loop is stopped in, by the stalled callback, is not
said to end, but the hub's loop is not stopped while watched; a full
backlog would drop the beat that ended a stall, but only after the thread
was kept off the CPU for four minutes while its own process's loop thread
ran, which the GIL hands over to within 5 ms of being asked (design.md now
states the limit); and the `os.replace` fallback test checks
`set(replaced) == {kept}` on purpose, as under `replace_retrying` a
refused try is tried again.

## Two file-replace tests renamed over a file a scanner was reading — FIXED (2026-12-19)

Found by a full suite run: `test_a_file_system_that_cannot_rename_so_is_renamed_by_os_replace[1]`
failed with `PermissionError: [WinError 5]` renaming `kept.123.tmp` over
`kept`, and passed five runs out of five straight after. The test writes
`kept`, then at once calls `file_replace._rename`, whose fallback here is
plain `os.replace`, which Windows refuses while any process holds the
target open without sharing deletion, as a virus scanner reading a file
just written does. The hub never calls `_rename` bare: `replace_retrying`
and the write lanes wait such a refusal out (`_retrying`). The test was
at fault, not the code.

The test, and `test_a_path_with_characters_past_the_bmp_is_renamed_to_its_own_name`,
which also renames files it has just written, now go through
`replace_retrying`, as the hub does. `test_any_other_refusal_of_the_rename_is_raised_naming_both_files`
stays bare: the refusal it fakes is one `_retrying` would wait out. Proved
with a pytest plugin that opens `kept` with `open()` as soon as it is
written and lets go 0.3 s later. The old tests fail under it with the same
`WinError 5`, the new ones pass.

## `test_a_stall_is_logged_with_the_stack_it_is_in` fails under load, and the watchdog misses a stall it does not look during — FIXED (2026-12-19)

`tests/test_loop_watchdog.py`. Seen once in a full suite run through
`tools/lowprio.py` (idle CPU priority) while the machine was busy with
other work: the watchdog logged nothing at all (`said == []`). The test
stalled the loop for a fixed 0.9 s with a 0.3 s threshold, and the
watchdog's thread had to be given the CPU and the GIL inside that window;
starved through it, it looked only after the loop had beaten again.

The module had the same blind spot, not only the test:

- **A stall the thread did not look during was never said at all.** The
  thread was not starved only under test load: the hub shares the machine.
  And a stall between `stall` and `stall + beat` long (1.0 to 1.25 s in the
  hub) was said only if one of the thread's looks, 0.25 s apart, happened
  to land in it.
- **Two stalls with no look between them were taken for one.** The
  second's stack was never logged, and the "answering again" length
  spanned both and the time between.

Fixed in `loop_watchdog.py`: each beat hands (the beat before, this one)
to the thread through a deque, and the thread reads every beat. A stall it
did not see is logged with its length and no stack once the beat that ends
it arrives, and each stall's end is its own. `stop()` on the running loop
is a last beat, and the stopped thread takes the beats left, so a shutdown
stall that `stop()` ends is said too. The thread no longer writes the
loop's beat time; the loop thread alone does. What stays as documented:
a loop stopped and run again while the thread did not look is taken for a
stall, as after the fact a stop and a block look the same. The hub's loop
is not stopped while watched.

Fixed in the tests: the watchdog takes a `clock`. Each test moves a fake
one itself and waits on the thread's looks and log lines, bounded by
`WAIT_S`, which only a failure waits out, instead of sleeping fixed
lengths. A test holds the thread back to stand for a starved one. The
module's other tests had the same timing assumption: "a loop that answers"
failed if the loop thread itself was starved for 0.2 s, "not running"
needed the thread gone within 0.2 s of the close, and "run again" needed
the thread to look during a 0.6 s stop. One test keeps the real clock and
asserts only that a held loop is said to be blocked.

Checked under starvation made on purpose, without load on the machine: a
pytest plugin that, during each test, spins a thread in pure Python with a
0.2 s GIL switch interval (now `tools/starve.py`'s `--starve-gil`, and
`tools/stress.py` to run it again and again: design.md section 10,
"Starving the tests on purpose"). That fails the old tests at once:
`said == []` exactly as first seen, plus "a loop that answers" reported
and the "not running" thread still alive. Under it the new tests passed
20 runs out of 20, and 40 out of 40 at idle priority with the machine at
37 to 63% CPU. Mutation target `loopwatch`: 15 of 15 caught, `bigmsg` 2 of
2.

## The restart hint's redesign, reviewed: an instruction no page could follow, a socket error cut off, a resize watch on the wrong box — FIXED (2026-12-19)

Found by an Opus `xhigh` review of `a38abe3..2e70d61`, which made the
restart's hint a message of its own and kept the chat at its bottom when
its box changes size; each finding checked against the code, and the
browser's part in headless Chromium against a fake socket, before it was
fixed or dismissed.

- **The chat's resize watch was called by the collapse gap's own padding**
  (`chat.js` `init`). A `ResizeObserver` watches the content box unless
  told otherwise, and under the global `box-sizing: border-box` the
  padding the gap code writes changes that box: in Chromium, six padding
  writes made six calls and six more frames, each laying out the whole
  list to find the gap already right. It watches the border box now, which
  the list's flex parent sets and which the hint's line and the window
  still resize. `tests/hidden_window.test.js` (its fake observer now calls
  a content-box watcher on a padding change, as Chromium does; proved to
  fail with the fix reverted); mutation target `chat-resize`.
- **A phone's keyboard was said to be handled**, in the comment,
  design.md and the section below. The viewport meta has no
  `interactive-widget=resizes-content`, without which Chrome on Android
  and Safari on iOS shrink only the visual viewport, by their
  documentation, so the list's box does not change. Headless Chromium has
  no keyboard to check it with, so the claim is gone rather than made true;
  design.md §7 says so.
- **A hub that could not accept again told the user to stop it with Shut
  down server** (`_restart_called_off`), which cannot reach it: nothing
  new does, no page load and no request, each a connection left in the
  port's backlog -- in Chromium, a page load and a POST to a port nobody
  accepts on were never answered. So a desktop's ☰ Sessions, where the
  hint sends a session tab for the whole notice, opens a tab that hangs,
  and the lobby's Shut down server and Restart buttons hang too. The
  message now says to end the hub's process, giving its pid, or press
  Ctrl+C in its console, then start it again -- whole within the hint's
  200 characters, the port and the pid as long as they come.
  `tests/test_restart_hint.py`, `tests/test_restart_handover.py` (proved
  to fail with the old wording); mutation target `restart-hint`.
- **A long reason cut why the hub could not accept off the lobbies'
  notice.** The message ended "Called off: {why}. Could not accept:
  {trouble}.", and is cut to 1000 characters: a replacement's reason,
  its own words of any length, pushed the socket's error out. The error
  comes first now, the reason last. `tests/test_restart_hint.py` (proved
  to fail with the old order); mutation target `restart-hint`.
- **"Records it only once sent, so a push that failed is not taken for
  sent"** (design.md, and the section below) overstated it: the hub-wide
  `broadcast` only queues a message for each tab, and a tab's send fails
  later in its channel's writer, unseen. The order still covers a
  `broadcast` that raises; a send that fails is a socket closing, whose
  tab is sent the hint as its next socket attaches or resumes. The
  docstring, design.md and the test's docstring say so now; no code
  change.

Checked and not changed:

- **"`lasting` belongs to the hub's condition, not to one notice"**: a
  second restart, called off before the hand-over, would replace the
  lasting notice with one saying the hub goes on serving its port. Not
  reachable as described: Restart is a POST, which a hub accepting on
  nothing never receives (above). Only a hub that served one of its two
  sockets (`0.0.0.0` and `[::1]`) again could hear it -- `_accept_again`
  frees both of the completion port before it serves either, so only a
  `create_server` failing on the second after the first would leave that
  -- and that hub does serve its port on the other. Not worth a hub-wide
  state.
- **The lasting hint still says the whole notice is in ☰ Sessions**,
  which on a desktop with no lobby open opens a tab that hangs. Left: the
  hint now carries what to do whole, an open lobby or a phone's in-page
  one does show the notice and can dismiss it, and the hint's own words
  say nothing new reaches the hub. A Dismiss, or a shutdown, sent over a
  session tab's socket would serve such a hub; that is a feature to ask
  for, not a fix.
- **Three copies of `{"type": "restart_hint", "hint": _restart_hint()}`**
  (`_resume_ws`, `_send_initial_state`, `_tell_session_tabs_of_restart`).
  One line each, beside three different sends, the last of which needs
  the hint itself to compare: a helper would save no lines.
- **`test_the_ticker_tells_the_tabs` patches the global `asyncio.sleep`**,
  as the ticker tests of `test_move_account_limit.py` and
  `test_shutdown_status.py` do. It cannot pass falsely: `_hub_going` is
  read at the top of the loop, so a stray call ending the ticker early
  still lets the pass tell the tabs, and a pass that did not tell them
  fails. A sleep of the ticker's own, for tests, is code it does not need.
- **The ticker, not a timer, ends a hint called off**: a dict compared
  each two-second pass, which also sends again a push whose `broadcast`
  raised; a `call_later` would need its task kept, and cancelled when a
  notice is dismissed or replaced, to end the hint at most two seconds
  sooner.

## The session tabs' restart hint, reviewed: lost to the next status_update, dropped by an attach, left on a hub gone — FIXED (2026-12-19)

Found by an Opus `xhigh` review of `851f4ed..a38abe3`, which put the
restart's hint on every session tab, each finding checked against the
code before it was fixed or dismissed. The first five share a cause: the
hint was a key of the status snapshot (`status_update`'s `restart`). It is
a message of its own now, `restart_hint {hint}`, which ws_channel
coalesces only with its own kind, sent with every attach and resume and
to every tab when it changes; design.md §9, *And every session tab*.

- **A slow tab lost the hint to the next status_update.** ws_channel keeps
  one `status_update` waiting per tab, the newest, and the bridge and the
  hub send them in many shapes without the key: queued after the snapshot
  that carried the hint, one replaced it, and the ticker, its signature
  matched, sent nothing more for up to 30 s -- "Restarting…" never shown,
  or left up after a call-off. `tests/test_restart_hint.py` (proved
  against `a38abe3`); mutation targets `restart-hint`,
  `restart-hint-channel`.
- **A session switched in place could lose the hint** (`app.js`). The page
  dropped it on every `attached`, for a hub of before, and in-place
  coalescing could move the next session's snapshot ahead of that
  `attached`. The hint is the hub's, the same for every session: an attach
  keeps it, and a new socket (`_connect`) drops it instead.
  `tests/session_restart_hint.test.js`; mutation target `restart-hint-app`.
- **A hub gone left "Restarting the server…" up** (`app.js`). After
  `server_shutdown` the page ignores every `status_update`, so a shutdown
  mid-restart, a refusal or a gave-up left the hint beside "server stopped".
  `_stopReconnecting` drops it, and after it nothing more of it is heard.
  `tests/session_restart_hint.test.js`; mutation target `restart-hint-app`.
- **A push that failed was taken for sent** (`_send_status` set the
  signature before its broadcast), so the ticker did not retry for 30 s.
  `_tell_session_tabs_of_restart` records the hint only once its
  `broadcast` returns (once queued, not sent: see the section above).
  `tests/test_restart_hint.py`; mutation target `restart-hint`.
- **Every push built and encoded every session's snapshot**, tabs or none,
  on the event loop. One message now, one encoding, nothing per session.
  `tests/test_restart_hint.py` (proved against `a38abe3`).
- **The tabs waited for the lobbies' session list** (`_tell_tabs_of_restart`),
  whose scans of every account's disk can take seconds. The tabs are told
  first. `tests/test_restart_hint.py`; mutation target `restart-hint`.
- **A hub that could not accept again cut its instruction off the hint, and
  stopped saying it after a minute.** The 200-character hint ended inside
  the socket error, before "stop it (Shut down server) and start it
  again", and went after 60 s while the hub stayed out of reach of
  anything new. The message says what to do first now, and its notice is
  `lasting`: every tab says it until a lobby dismisses it. (What it said
  to do could not reach such a hub: corrected in the section above.)
  `tests/test_restart_hint.py`, `tests/test_restart_handover.py`; mutation
  target `restart-hint`.
- **Where the whole notice is was said only in a tooltip**, which a phone
  does not show. It is in the hint's words now.
  `tests/session_restart_hint.test.js`; mutation target
  `restart-hint-status`.
- Cleanups: the test module's docstring no longer narrates history; the
  `.restart-hint[hidden]` rule, which the browser's own `[hidden]` already
  made, is gone, and the hint's state is set through status.js's `_set`.
- **Nothing re-pinned the chat when the hint changed the input bar's
  height** -- nor at any other change of `#messages`' size: a prompt grown
  to several lines, the window, a side panel. The newest lines went below
  the fold until the next message. A resize scrolls as a message does now
  (a `ResizeObserver`), in a commit of its own. (It also claimed a phone's
  keyboard, wrongly: see the section above.) `tests/hidden_window.test.js`;
  mutation target `chat-resize`.
- **Five copies of the status snapshot's dict in server.py**, pre-dating
  the batch, call `_status_snapshot` now, in a commit of their own. That
  they would have carried the hint no longer matters.

Checked and not changed:

- **The status-only `status_update`s** (the bridge's at a connect's start,
  the hub's last at shutdown) can still take a full snapshot's place in a
  slow tab's queue, its panels with it. Not worth a change: the connect's
  sets `connecting`, so the ticker's next snapshot differs and goes out,
  panels and all, within two seconds; the shutdown's is the last.

## The review fixes, reviewed: a removal a failed write skipped, and more — FIXED (2026-12-18)

Found by an Opus `xhigh` review of `5c68577..d27429f`, the fixes of the
section below, each finding checked against the code before it was fixed
or dismissed:

- **A removal a failed write was to make for was never made**
  (`file_replace._Lanes._make_all`). A lane makes the last of the ops
  waiting, for them all. A record cleared and saved again before its lane
  got to them was made as the save alone, and when that failed -- a full
  disk, a temporary name past the 260 characters of a path -- the record
  was left as it had been before the clear, with nothing to say this hub
  had removed it: read back and acted on again, a wakeup's turn run once
  more. Made in turn, the clear leaves none. And the removal was answered
  with the write's outcome, so `forget_moved` could say it removed a
  record that was never there (a second finding). The last removal
  waiting is made first now, for the ops up to it, and answered with what
  it found. `tests/test_file_replace.py`; mutation target `file-replace`.
- **A path with a lone surrogate could not be written**
  (`file_replace._rename`). NTFS allows an unpaired UTF-16 surrogate in a
  name, which Python keeps as one; the rename's name was sized by an
  encoding that refuses it, and its `UnicodeEncodeError` -- a `ValueError`
  -- went past every caller's `except OSError`. Sized with `surrogatepass`
  now, one unit, as ctypes hands it on. `tests/test_file_replace.py`;
  mutation target `file-replace`.
- **A temporary file's name is 13 characters longer than its file's, not
  14** (`.`, 8 hex digits, `.tmp`), as `temp_beside`, design.md, this
  file, b506de3's message and its test said; the test, bounding it at 14,
  would have passed one more. It asks for 13 exactly now. And it drew 1000
  names of 32 random bits and asserted them all distinct, which fails with
  nothing wrong once in about 8,600 runs -- a catch, to a mutation sweep:
  100 now, once in about 870,000. Mutation target `file-replace`.
- **`replace_unless_open` promised what only Windows gives**: any handle
  on the file refuses its rename there alone; elsewhere a rename passes an
  open writer, as the repair tool's always did. Its docstring,
  `put_in_place`'s and design.md say so: there, the tool's SAFETY note
  (shut the hub down, and with it the CLI) is all there is.
- **A session deleted on the event loop would stall every tab, and a wait
  not met said nothing** (`session._session_files`). Its wait for the
  files' lanes, up to five seconds, was kept off the loop by its two
  callers' `asyncio.to_thread` and a docstring's word; and when the wait
  ran out, it gathered the records all the same in silence, a save landing
  later left behind unseen. Refused on the loop now, and a wait not met is
  logged. `tests/test_move_delete_original.py`; mutation target
  `movewhole-trash`.
- **A hub's exit stopped its sessions one after another**
  (`server._stop_sessions_for_exit`). Each stop reaps a CLI, which can take
  seconds, and a restart's old hub is ended at its 30 s deadline: a hub of
  many sessions could outrun it, its later sessions never stopped nor
  their last saves settled. The lobby's Shut down, the auto-shutdown and
  the restart did so before this batch; Ctrl+C, which stopped the primary
  alone, joined them in it. They stop all at once now, one failing still
  costing only itself, and said in the log.
  `tests/test_loops_survive_restart.py`; mutation targets `settle-files`,
  `loopkeep-server`.
- **A signed-out `--detach` launch waited on a sign-in to join a hub**
  (`main`). Signing in before its bind (eb672b8) put the blocking sign-in,
  up to five minutes, ahead of the look for a hub on its port too: a
  launch that would have joined the hub there, which signs the session in,
  sat in its terminal first. Before the batch it looked first. Signed out,
  it looks first again and joins; with nothing to join it signs in and
  then binds, and a hub found that could not open the session is not asked
  again. `tests/test_busy_port.py`; mutation target `busy-port`.
- **A title index flush put back entries the hub had only loaded**
  (`session.flush_title_index`). It wrote this hub's whole table over the
  file's entries (2f06e2f): an entry loaded at its start and never touched
  since went back over a newer one another hub had scanned and flushed,
  and that hub's next start scanned the transcript again from the old size
  -- hundreds of MB, for a busy session, the scan the index exists to
  spare. A flush writes only the entries this hub has scanned since its
  last now. `tests/test_session_titles.py`; mutation target `indexes`.
- **A title looked up on the event loop could wait on a rename**
  (`session._apply_rename_pin`). A rename holds the pin lock from its
  append to its pin (e129bef), off the loop, and there waits out a refused
  pin file -- its read, then its lane's write -- for a second or two; a
  lookup on the loop that found the new title against the old pin waited
  for that lock, every tab frozen. On the loop it no longer waits: it shows
  the file's title and leaves the pin to the next lookup.
  `tests/test_session_titles.py`; mutation target `pins`.

Checked and not changed:

- **A session's deletion waits for every lane in the hub, not its own
  records' alone**, and re-asks every removal that failed for good. A lane
  holds work for milliseconds -- a refusal waited out a second at most --
  so every lane is empty at once almost always, and the wait is off the
  loop, five seconds at most, and logged now when not met. Waiting on the
  session's own paths would guarantee no more: a lane of its own stuck on
  a file that does not answer fails it the same way. A removal re-asked is
  one more chance for it, costing about a second.
- **The integrity index is read twice per check, and the title index again
  at each flush.** The second read is what keeps the entries another hub
  wrote meanwhile (2f06e2f); passing the first on would lose them. It
  comes only after a transcript scan, which costs far more than parsing
  the index, or with a title to flush; an mtime check would be code for a
  small file's parse.
- **The title index never shrinks.** It never did: entries of deleted
  transcripts were never pruned, before this batch or since, and cost only
  their bytes.

## The file-sharing and bind-first batch, reviewed: a rename onto garbage, a join sent twice, and more — FIXED (2026-12-18)

Found by an Opus `max` and a Fable `xhigh` review of `e2e3bbc..5c68577`,
each finding checked against the code (and, where it could be, by
experiment) before it was fixed or dismissed:

- **A path with a character past the BMP was renamed onto garbage**
  (`file_replace._rename`, both reviews). The `FILE_RENAME_INFO` name was
  sized by characters, and an emoji in the home folder's name, or the
  account's, takes two UTF-16 units. Measured (build 26300): Windows reads
  the name to its NUL, whatever `FileNameLength` says, and with one such
  character the buffer had no room for that NUL -- where the structure had
  no padding after it, the rename landed on the name followed by whatever
  lay past the buffer (`rrrr.json䈘皇翽`), reporting success, the file itself
  never updated, or was refused (WinError 123); with two, ctypes raised
  `ValueError`, which no caller's `except OSError` catches. Every file kept
  whole -- records, the queue, the pins, the indexes, secrets, copies --
  went through it. Now sized in UTF-16 units, with room for the NUL.
  `tests/test_file_replace.py` (each padding, one and two such characters,
  and what Windows is handed); mutation target `file-replace`.
- **An older hub's rename over an index was not seen as under way**
  (`file_replace._replace_under_way`, Opus). Hubs of code from before
  2026-12-18 -- the one serving the user now among them -- write the title,
  rename-pin and integrity indexes through `<stem>.tmp`
  (`.orchestrator2_renames.tmp`), not the `<name>.tmp` the look matched and
  this file, design.md and a test said they used: a read in that gap took
  the pins for no file. Both names count now.
- **A temporary file left before the clock was set back counted as fresh**
  (Opus): the age had no floor, and a missing file beside one written "in
  the future" waited a second and then read as unreadable on every read
  until the clock caught up. Ten seconds either side of now, now.
- **A deep working directory's records could no longer be written** (both
  reviews). The queue, background-task, wakeup and usage-limit records are
  named for the session's whole working directory, and `temp_beside` made
  their temporary files 37 characters longer than the record where the
  fixed `.tmp` had made them 4: for a directory of 135 to 165 characters,
  without long paths turned on, the record fit the 260 characters of a path
  and its temporary file did not, and every write failed, only logged.
  Now 8 random hex digits, 13 characters more; the sign-in key and local
  token, which named theirs by pid and 8 hex digits, use `temp_beside` too.
- **A lane made every write asked of it, though only the last counts**
  (Fable). A file refused for a second a rename -- a scanner on each write
  -- fell a second behind per write asked meanwhile (a session's cost and
  queue are saved often), and a hub exiting with five seconds to drain
  left an older record than its last: stale cost figures, or a queue whose
  sent prompts are sent again at the next start. `session._off_the_loop`,
  which the lanes replaced, had skipped superseded writes. Each op is the
  file's whole or its removal, so the lane now makes the last of those
  waiting for them all, each answered with its outcome; never out of order.
  `write_whole`'s and `remove`'s docstrings now say so, and that a failed
  write leaves the hub reading the file as it is (Opus: "find *data* from
  now on" promised more than a failed write keeps).
- **Cleanups the Opus review named.** The write-beside-and-rename was
  written out by hand three times in `session.py` (the title, rename-pin
  and integrity indexes), and a pin dropped on the event loop was tried
  once there, its refusal losing the drop: all three go through their
  lanes now (`write_whole`). Seven readers repeated `open_retrying` +
  `json.load` with their own idea of what a failure means: one reader,
  `file_replace.read_json`, tells a file not there or holding no JSON
  (None) from one that cannot be read (`OSError`). And
  `save_persisted_queue` / `save_persisted_bg_tasks` and their loaders were
  copies of each other: `_keep_scoped` and `_load_scoped` now.
- **A hub dropped another hub's newer pin** (`session._apply_rename_pin`,
  both reviews). It judged the file's title against the pin it had cached,
  and dropped the session's pin from the file as the file had it then --
  whatever pin that was. Another hub's rename to B2, judged against this
  hub's A1, was "a rename from outside", and B2's pin went; the CLI's next
  stamp of A1 undid the rename in both hubs. Within one hub, a title looked
  up between a rename's append and its pin could drop the new pin the same
  way, or drop the old one first with every title it held stale (Opus).
  Now a pin is dropped only if the file's is the one judged -- one made
  since is judged in its turn -- and a rename holds the pin lock from its
  append to its pin. `tests/test_session_titles.py`; mutation target `pins`.
- **A pin file refused for good was waited on for every title** (Fable).
  An unreadable pin file is read again at the next title, so that a
  moment's refusal on the event loop does not leave every pin ignored for
  the run; but off the loop each read waits a refusal out for a second, and
  the session list resolves a title per session, so an ACL or a holder that
  never lets go made every refresh take a second per session. A read
  refused through that whole second now leaves the file unread for 30 s;
  one refused on the loop is still read again at once.
- **A launch's session sent to a hub that answered late was sent again**
  (`_launch_into_hub`, both reviews). Every failure of the join became
  `JoinUnanswered`, which the launch answers by asking again every
  half-second for up to 30 s -- right for a hub exiting before the request
  reached it, wrong for one that took the session and did not answer
  within 60 s (its loop held up): it opened the session when it got to it,
  and the next ask opened another, a `--no-continue --initial-prompt`
  launch's prompt sent twice. A hub's HTTP error (422, 500) was asked
  again the same way. Now a session sent whose answer timed out stops the
  launch, saying the hub may open it yet (`AnswerOverdue`); an HTTP error,
  or an answer that is no JSON, is the hub's answer, said once.
  `tests/test_proxy_trust.py`; mutation target `proxy-server`.
- **A signed-out `--detach` launch held its port, unserved, through its
  sign-in** (`main`, Fable; the comment saying "Signed in before anything is
  bound", Opus). Binding first (5c68577) moved the bind ahead of the
  blocking sign-in, up to five minutes: a launch meanwhile found the port
  busy, waited half a minute for a hub that never answered, and moved or
  refused. A `--detach` launch signs in before its bind now.
  `tests/test_busy_port.py`; mutation target `busy-port`.
- **A test timed a real launch against a wall-clock second** (Fable):
  under a mutation sweep at idle priority it could fail with nothing wrong,
  which the sweep counts as a mutant caught. The test beside it already
  fails on any look at a port the launch bound, which is what the second
  stood for; the timed one is gone.
- **A restart's replacement whose bridge did not start took the port**
  (Fable). The lifespan called the restart off only for a bridge that could
  not be built; one built whose `start()` raised set `_bridge_failed` all
  the same, and the replacement took the port with its primary session
  never started -- the case the README says calls a restart off. Either
  failure calls it off now. `tests/test_restart_handover.py`; mutation
  target `restart-handover`.
- **A restart made the replacement's command line twice to start it**
  (Fable, cost only): `_restart_in_place` called `launch()` twice back to
  back for a copy to add to, re-reading `sys.argv`, copying the
  environment and collecting every session's key again. A copy of the
  first now.
- **A "Restarted" notice given back after its minute never went away**
  (both reviews). The new server's notice is taken down by one
  `call_later`, which does nothing if another notice is showing then; a
  second restart asked within the minute and refused or failing after it
  gave the old notice back, and every lobby said "Restarted: this is the
  new server." until someone dismissed it. Its time up, it is marked so,
  and not given back. `tests/test_restart_notice.py`; mutation target
  `restart-notice`.
- **A sign-in key or local token read in another hub's rename gap was
  taken for none** (`server._read_secret`, Fable; the Opus review dropped
  it, taking the rename for atomic -- this project measured the name
  missing while a rename over it is under way). Its `os.stat` before the
  read answered "no file" in that gap, so the hub made a key of its own,
  linked it into the gap, and the other hub's rename landed over it: this
  hub signed browsers in under a key no other hub, nor its own next start,
  accepts. The open decides now, as for every file kept whole.
  `tests/test_signin_cookie.py`; mutation target `signin-server`.
- **A title or integrity index that could not be read was saved over**
  (both reviews for the title index; Opus for the integrity index). The
  title index's first read is usually on the event loop, tried once:
  refused there, or met mid-rename by another hub's flush, it was cached
  as empty, every transcript was scanned again -- the lobby freeze the
  index exists to spare -- and the next flush saved this hub's few titles
  over every hub's. The integrity check read the index when it began and
  saved it whole when it ended: over another hub's scans made meanwhile,
  or, its read refused, over all of them. Now a flush writes this hub's
  table over what the file holds then, and writes nothing when it cannot
  read it; a check sets its one entry in the index as the file has it.
  `tests/test_session_titles.py`, `tests/test_session_integrity.py`; new
  mutation target `indexes`.
- **A session deleted just after its bridge stopped could leave a record
  behind** (`trash_session`, `discard_session`, both reviews). The bridge,
  stopped on the event loop, asks its last saves (queue, background tasks,
  cost) of their lanes and does not wait; the deletion gathered the
  session's records with a glob at once, and a save landing after it was
  left behind -- a record of a session that is gone, which a restore from
  the Recycle Bin then collides with. These writes were synchronous before
  the lanes. The deletion lets the lanes finish first now (five seconds at
  most). `tests/test_move_delete_original.py`; mutation target
  `movewhole-trash`.
- **The repair tool put its rewrite in place under a running CLI**
  (`tools/repair_session_jsonl.py`, both reviews). Its `put_in_place`
  relied on the rename being refused while anything held the transcript
  open ("a CLI or another program holding it open"); renamed with POSIX
  semantics, as every file kept whole now is, a writer sharing deletion --
  Node's default -- no longer refused it, and the CLI went on appending to
  the file renamed away, everything it wrote after lost unseen. The tool
  renames with `os.replace`'s semantics now (`file_replace.replace_unless_open`),
  waiting a moment's hold out as before. design.md no longer says its
  temporary file is named by `temp_beside` (Opus): it keeps its fixed
  name, which the next run writes over rather than leave a second
  transcript-sized file beside the first. `tests/test_repair_session_jsonl.py`,
  `tests/test_file_replace.py`; mutation targets `file-replace-repair`,
  `file-replace`.
- **Ctrl+C stopped the primary session's bridge alone** (found with the
  Opus review's cleanup of the four hub exits, each of which wrote out
  "stop every session, then let the files settle"). The lobby's Shut down,
  the auto-shutdown and a restart's old hub stopped every session; Ctrl+C's
  lifespan stopped `bridge`, the primary's, and no other session's last
  saves were asked for. All four call `_stop_sessions_for_exit` now, the
  lifespan after cancelling its ticker (whose session list could still
  flush a file). And `_keep_cost`'s thread and lock, which kept its writes
  in order, went: asked on the loop, its writes go through the record's
  lane, in the order asked. `tests/test_loops_survive_restart.py`,
  `tests/test_session_cost.py`; mutation targets `settle-files`,
  `loopkeep-server`, `restart-handover`, `cost-bridge`, `cost-session`.

Checked and not changed:

- **Reads that stay on the event loop, tried once** (Opus, rated
  "plausible"): a re-key after a trim, `/move`'s read of the original's
  wakeup, and a session's queue read as it opens after a restart each take
  a refused read for "nothing there". Every hub's reads of these files
  share everything, this hub's own pending writes are read as asked
  (`open_retrying`), and each record is written by its session's bridge
  alone, the restart's hand-over ordering the old hub's: only a third
  program locking the file for reading at that moment would trigger it,
  which the review's own verifier rated less likely still. design.md lists
  these reads as on the loop on purpose; should one need it, `read_json`
  now tells unreadable from absent.
- **A re-key's write and clear can land in either order** (Opus): two
  files, two lanes. Only a hard kill in the milliseconds between them
  matters -- every orderly exit drains both -- and then either order loses
  something (both records: the old loop run in the transcript the session
  left; neither: the wakeup dropped), so no order is the safe one to
  impose, and imposing one would put a wait on the loop.
- **`open_shared` can close a descriptor twice** (Opus, a finder's, not in
  its final list): only when `open()` fails after taking the descriptor,
  for an invalid encoding or newline argument; every caller passes fixed,
  valid ones.
- **Writes a hub's exit can still lose** (Opus, rated low): every exit
  drains the lanes for five seconds, and a lane now makes only the last of
  what waits; what is left is a hard kill (the restart's exit deadline)
  cutting a write short, which only writing everything synchronously on
  the loop would avoid.
- **The other `asyncio.to_thread` wrappers around saves** (Opus cleanup):
  only `_keep_cost`'s went. The rest -- a move's record of the original
  kept, its queue cleared, its copy's cost record -- make a move's steps
  wait for their writes in order, which a hub stopped between two steps
  relies on (the moved record must be down before the original goes to
  the Recycle Bin), and cost nothing worth the change.

Every fix's test was run with that fix undone and failed. Full suite at
idle priority: 3892 passed, 3 skipped (3861 and 3 before). Mutation sweep
at idle priority, whole targets file-replace, -session, -store, -wakeup,
-repair, pins, indexes, queue, lostbg-session, recstore, cost-session,
cost-bridge, movewhole-trash, busy-port, settle-files, loopkeep-server and
restart-notice, and the added or re-anchored mutants of restart-handover,
proxy-server, signin-server and apikey-bridge: 243/244, the survivor
recstore's "one unreadable file costs every other session its schedule"
-- rewritten for `read_json`, which took over the corrupt-file case its
test covered, and nothing read a record that cannot be read. A test of
one (a folder where a record should be) now does: recstore 4/4.

## A record cleared while another process reads it outlives its clear — FIXED (2026-12-18)

Found with the reads below. `RecordStore.clear` (a wakeup's record when it
fires or is cancelled, a usage-limit resume's when it resumes),
`forget_moved`, and the queue's and background tasks' removal when emptied
delete the file with `unlink`, and Windows refuses to delete a file another
process holds open without sharing its deletion -- which Python's `open()`
never shares: another hub of the account reading its records at that
moment (`records()` at its start), say. The refusal is swallowed, and the
record outlives what it recorded; a wakeup's record left behind is a turn
the next start runs again (`wakeup_store`'s warning). Not fixed with the
reads: those clears run on the event loop, ordered there with the saves and
re-keys of the same file (design.md §3 `file_replace.py`), so a retry would
try once, as the loop's saves do. **Fix, two ways to choose from:** wait
the clears out off the loop, extending `session._off_the_loop`'s ordering
of one file's writes to its clears; or make the hub's own reads share
deletion -- `open_retrying` opening through `CreateFile` with
`FILE_SHARE_DELETE` on Windows -- so that no hub's read ever refuses
another hub's rename or delete (a virus scanner's still can).

**Fixed, both ways, and the renames too.** Measured first (build 26300):
`os.unlink` removes with POSIX semantics, so a reader sharing deletion does
not refuse it, but `os.replace` (`MoveFileExW`) is refused by *any* handle
on the file it renames over, sharing deletion or not -- the reads' sharing
alone would have left every write refused by every read. So:

- **The hub's reads share deletion** (`file_replace._open_shared`:
  `CreateFileW`, `msvcrt.open_osfhandle`, a file object), and **its renames
  have POSIX semantics** (`file_replace._rename`:
  `SetFileInformationByHandle(FileRenameInfoEx)`, `os.replace` where the
  file system does not know it). A reader and a writer renaming without
  pause, 320,000 reads: with `open()` and `os.replace`, a quarter of the
  reads and two thirds of the renames refused; with both changed, none.
  Every read of a transcript shares deletion too (`file_replace.open_shared`),
  so a move's Recycle Bin, or the repair tool's rename, is not refused by a
  title or history scan under way.
- **A clear is made through the record's lane** (`file_replace.remove`; the
  writes through `write_whole`): off the event loop, one at a time in the
  order asked, so a clear is never overtaken by an earlier write nor
  overtakes a later one, and a refusal -- a virus scanner, a hub of older
  code, holding the file as `open()` does -- is waited out. This hub's reads
  find what it asked, landed or not. A clear still refused after the
  second empties the record in place, which every reader takes for none, so
  the next start runs nothing; it is logged. One that can be neither removed
  nor emptied is logged as an error, taken for made by this hub, and asked
  again as it exits. Every exit of the hub waits for its lanes
  (`server._settle_files`).
- `session._off_the_loop`, which ordered a session's settings and
  compaction writes, is gone: those go through their lanes as well.

design.md §3 `file_replace.py`. Tests (`tests/test_file_replace.py`, real
handles): a clear and a write while one of the hub's own reads holds the
record; a record's writes and clears in order through a hold, on the loop,
for each file cleared (record store, queue, background tasks, moved record);
the loop never waits; a clear refused for good empties and logs, one that
can be neither is taken for made and asked again; `tests/test_wakeup_store.py`:
a wakeup cleared through such a hold is not run again at the next start;
`tests/test_loops_survive_restart.py`: every hub exit waits for its lanes.
Each fails with its fix undone. Mutation sweep, at idle priority: 237/240
across the 22 targets touched at `ca4909c`; the three survivors (a lane
making its newest op first, which leaves the same file, so a test now
checks every op is made; a test refusing a call the removal no longer
makes; a mutant that no longer compiled) were handled in `27b1ad4`, whose
targets then caught 76/76. restart-handover's one re-anchored mutant was
checked alone (caught). Full suite: 3858 passed, 3 skipped.

## A launch with no hub to join waited a second on Windows before it started one — FIXED (2026-12-18)

`_probe_hub` first checks whether anything listens on the port with a
plain `connect` to `127.0.0.1`, timed out at 1 s, on the belief that a
closed port refuses at once. On Windows it does not: a connect to a
loopback port nothing listens on is refused only after the SYN has been
retried, about 2 s (measured 2.03 s, build 26300), so the check took its
whole 1 s timeout there, and every launch that found no hub -- every one
that started a hub but a `--standalone` one -- started a second late.
(`TCP_MAXRTMS`, socket option 14, cuts the 2 s to 0.5 s, and
`SIO_TCP_INITIAL_RTO` with no SYN retransmissions, through `WSAIoctl`,
which Python's `socket.ioctl` does not offer, to nothing.) Found by the
Opus `max` review of `d6364fe..e2e3bbc`.

**Fixed** by binding first rather than looking first, and keeping what
the bind gave: a launch that starts a hub binds its port before anything
else (`main`). Bound, nothing holds the port, so no hub is looked for, and
that socket is the one served -- or handed to a `--detach` launch's child
-- never let go of for a second bind another program could beat. Held, the
launch looks for a hub there, joins it, waits on the port, refuses it or
moves off it as before (`_port_for_launch`, which now binds again *before*
each look of its wait, so that a port let go is taken with no look at it
either). `--port 0`'s pick is made by that first bind, and a system with
none to give fails the launch at once, as before. From `main()`'s start to
serving, a launch on a free port took 1001-1015 ms (five runs) and now
under 1 ms (scratch measurement, serving stood in, the real bind and look).
The proposed fix's other premise, that connections of a hub just gone in
TIME_WAIT make the bind fail, did not hold: a `SO_EXCLUSIVEADDRUSE` bind
succeeds beside a server-side TIME_WAIT on build 26300 (checked). The
port is held from the first bind on: a launch started while a `--detach`
launch waits for its sign-in (up to 5 min, when not signed in) finds it
held, and waits for that hub as for one in its splash (half a minute,
then it refuses or moves, as for any busy port).

The rest that connects to a port, checked: `_probe_hub` is asked only
after a bind found the port held. A peer's question
(`_probe_hub_running`) goes to the port a peer hub was found listening on,
so its connect is instant; a peer that has died since costs its 1 s
(`_HUB_PROBE_TIMEOUT`), in an executor, then 30 s of backoff, as designed
(design.md §8) -- a bind there would race that hub's restart or the
user's next launch. A `--detach` launch's poll of its child
(`_detached_child_serving`) asks the port it handed over, listening from
its bind; only in the fallback where the sockets could not be handed over
(logged as the port unguarded) does it meet a closed port until the child
binds it, and wait up to its 2 s per poll -- a bind there would beat the
child to its port, and the child would stop. A restart's replacement takes
the old hub's sockets, and asks no free port. All left as they are.

Tests (`tests/test_busy_port.py`): a launch on a free port, for real,
binds it once, looks for no hub, and serves that socket; with the real
look it serves in under the look's second (1.01 s with the fix undone);
each look of the busy port's wait follows a bind that found the port
held (one look more with the fix undone); a `--port 0` the system has no
port for is not waited on. Each of the first three fails with the fix
undone. `tests/conftest.py` (`_no_bind_of_the_default_port`) fails any
test that binds port 8420, IPv4 or `[::1]`: the launch tests that reached
the look on that port now stand in a bind that finds it held (none bound
it before this change, checked with the guard on the old code).
Mutation targets re-anchored (`busy-port`, `detach-identity`,
`proxy-server`, and `movewhole-server`, whose `time.monotonic() >=
deadline` anchor the new loop repeated). Four mutants are new: the look
before the bind (the bug), a second bind beside the first, a restart's
replacement binding and looking as a launch, and a look before each bind
of the wait. Three are rewritten for the code that replaced theirs:
`--port 0` served as 0, a `--port 0` with no port to give waited on, and
a `--detach` child binding and looking. Sweep at idle priority: 229/229
caught over `busy-port`, `busy-port-config`, `detach-identity`,
`proxy-server`, `movewhole-server` and `launchresume-server`. Full suite:
3861 passed, 3 skipped (baseline 3858 and 3, 411 s; now 427 s, both under
the machine's video jobs).

## The restart's hand-over, reviewed a third time: eight holes, a join taken for a refusal, and the lobby's loose ends — FIXED (2026-12-18)

Found by an Opus `max` and a Fable `xhigh` review of `d6364fe..e2e3bbc`
(the two reviews' fixes, the restart notice), each checked against the
code as `e2e3bbc..850a0ca` left it:

- **A replacement whose session bridge could not be built took the port**
  -- a syntax error in `sdk_bridge.py`, caught and only logged -- and the
  old hub, whose bridge worked, exited. It now tells the old hub why and
  stops; the restart is called off.
- **An exit signal during the replacement's spawn** found nothing to
  stop, and the replacement took the port of the hub the user stopped. It
  is stopped once the hub holds it.
- **Ctrl+C while a restart called off freed the sockets it kept** added a
  server after uvicorn's shutdown had closed the others: it served on in a
  hub exiting. It is closed at once now.
- **An auto-shutdown that a tab connected into was cancelled half done**:
  sessions stopped, the hub serving on, and every later Restart refused as
  "shutting down" (`_exiting` was never cleared). Once begun it finishes.
- **A picker's replacement restored a picked session's queue twice**, so
  every prompt was sent twice: its State was attached once in the lifespan
  and again once picked, and both ran after the old hub had gone. A State
  keeps its last attach alone.
- **The same API keys in another order called a restart off** as a
  change. They go sorted.
- **A replacement that failed once told go** (in `_TakeOver.take`) told the
  old hub before writing its launch record, and was stopped before it could:
  the answer pointed at a record that was not there. `_TakeOver.failed`
  writes it first, for every caller.
- **A failure of the old hub's own** in the hand-over sent the user to the
  new server's record, which says nothing of it. It no longer does.
- **A launch whose join got no answer** -- the hub exiting or restarting
  mid-request, a dropped connection -- was taken for a hub that answered it
  could not open the session: a plain launch started a second hub beside
  it, and one that keeps its port refused it. No answer (`JoinUnanswered`)
  is waited for and asked again, as before the first review's change.
- **The lobby**: asked before the hub's first list, the tab that asked kept
  "Starting the new server..." in its notice bar beside the band saying the
  restart was called off; a request cancelled while it told the lobbies left
  "under way" for good, Restart disabled everywhere; the new server's notice
  expired by the wall clock; and the old hub's sessions were listed as
  running in another window at the hub's own port while opening one opened
  it here. Each fixed.

Cleanups the reviews listed: `--wait-port` was `Config.wait_port` (now
`take_over`, `--take-over`'s); `ORCH2_NO_DIALOG` is asked by
`_show_error_dialog` and the one browser opener, `_open_in_browser`, rather
than by each caller -- browser opens never asked it, so a process a test
started could open a real tab; `_restart_in_place` takes the launch's maker
alone; `_inherit_sockets` tells a restart by its control channel;
`_the_ports_sockets` no longer binds the IPv4 socket (no caller let it), and
the `--detach` launch makes its pair with it; the notice's own truncation is
`_truncate`; comments that narrated history say the constraint; the suite
resets the restart notice for every test, and writes no test's launch record
beside `server.py`.

Dismissed, each checked: Ctrl+C in the replacement's own console during the
hand-over (stopping the new server is what the user asked; that the old one
has gone too by then is what stopping the server does); the agent name
filling itself in on the first connect calling a restart off (only in the
second or two after a fresh launch, before the remembered name is looked
up, and "restart again" works -- telling which name the replacement would
find for itself would cost more than it saves); a restart waiting for its
own old hub delaying Ctrl+C (at most the old hub's 30 s exit deadline, and a
second Ctrl+C forces uvicorn out); a timed-out send of "go" reported as the
replacement gone (20 bytes on a fresh socket pair do not time out); only
the first holder of a session checked against the old hub (a second holder
behind the old hub's CLI is still caught by the bridge's duplicate check,
so no second agent reaches the session); the restart's session-list push
under the lock (the lobby's ticker keeps its caches warm: one ordinary
tick); the busy port's probe before its bind (logged above, as what it
really is). design.md §4 "A busy port", §9 "A restart never changes the
port", §10; `tests/test_restart_handover.py`, `tests/test_restart_notice.py`,
`tests/lobby_restart_notice.test.js`, `tests/test_busy_port.py`,
`tests/test_proxy_trust.py`, `tests/test_launch_errors.py`.

## The rename pins were saved over by a hub that could not read them, or had read them before another hub pinned — FIXED (2026-12-18)

Found with the entry below. `~/.orchestrator2_renames.json` -- the only
record of the user's renames, which keeps the CLI from putting old titles
back -- was read once per hub and kept, and an unreadable file was kept as
an empty table. Its first read is usually on the event loop (the primary
session's title, in `lifespan`), where a moment's refusal is not waited
out: refused, the hub ignored every pin for the run, and its next rename
saved over the file with that one pin. And every hub of the user's keeps
its pins in that one file, so a hub's rename also dropped every pin another
hub had made since it read the table.

Now a pin is made, or dropped, in the table as the file has it then
(`_read_rename_pins`); a file there that cannot be read is never taken for
an empty table -- the rename is not pinned, with a warning, and title
resolution reads it again at its next call. A hub still resolves titles
from the table as it first read it, so another hub's pin reaches it at its
own next rename or start. design.md §8a; `tests/test_session_titles.py`;
mutation target `pins`.

## Files every hub shares were written through one fixed temporary name — FIXED (2026-12-18)

Found with the entry above. The rename pins, the title index and the
integrity index (`~/.orchestrator2_*.json`, one file for every hub of the
user's) were each written to `<stem>.tmp` beside the file
(`.orchestrator2_renames.tmp`) and renamed over it, and a record store's
records (two hubs on one account), the queue, background tasks and a
session's copy to `<name>.tmp`. Two writers at once wrote
into the one temporary file: one renamed the other's into place, perhaps
half-written -- a pin table cut off mid-JSON is read as empty, and the next
pin saves over the rest -- and the other's rename found nothing, so its
write was lost. `session._save_session_record` had met the same race and
wrote a file of its own per write.

Now every one of them writes a temporary file of that write's own
(`file_replace.temp_beside`) and removes it if the write fails
(`discard`), which a fixed name had made unnecessary. design.md §3
`file_replace.py`; `tests/test_file_replace.py` (each keeper, with another
writer between its write and its rename, and given up on); mutation
targets `file-replace`, `-session`, `-store`, `-copy`, `cost-session`.

## A file kept whole that another process held for a moment was read as none -- a wakeup, a usage-limit resume, a key, an index — FIXED (2026-12-18)

`RecordStore.load` and `.records` read with a bare `open()`, and Windows
refuses a read while the file is being renamed over (another hub of the
account writing its records, a ⟳ Restart's old hub) or held without sharing
(a virus scanner). The refusal was taken for no record: a loop not brought
back at the hub's start, a usage-limit resume never scheduled, or a session
reopened for its resume opened without it. The session record's reader
already waited this out, with a loop of its own.

Every other reader of a file the hub keeps whole had the same gap: the
queue, background tasks, the title, rename-pin and integrity indexes, and
the secrets (the sign-in key, the local token), whose read refused at the
hub's start gave the run a key of its own -- every browser signed in again
after the next restart, or the user's launches could not join the hub.

Now every reader opens through `file_replace.open_retrying`, the same loop
as `replace_retrying`: tried again for about a second on Windows' held-open
refusals alone, never for a folder or a read-only file, and never waited on
an event loop, where it tries once. The session record's own loop is gone.
And since the hub read every record store's record on its loop, where
nothing is waited out, it now reads them in a worker thread wherever only
the session's own bridge could change the record meanwhile: at its start
(wakeups, usage-limit resumes), a due resume's read again, the idle
teardown's and the check on open's. A re-key's read, `/move`'s read of the
original's wakeup, and the queue's and background tasks' reads on a
session's open stay on the loop, tried once, as design.md §3
`file_replace.py` says why. `tests/test_file_replace.py`,
`test_session_cost.py`, `test_wakeup_store.py`, `test_resume_after_limit.py`,
`test_signin_cookie.py`; mutation targets `file-replace`,
`file-replace-store`, `file-replace-session`, `recstore`, `cost-session`,
`wakerevive`, `limitresume`, `limitresume-server`, `signin-server`.

## On a phone the lobby's Shut down server button ran off the page — FIXED (2026-12-18)

Seen in a screenshot of the restart band at 390 px wide: the lobby header
(`.lobby-header`) kept its title and its buttons on one line, so the
buttons ran past the right edge, ⏻ Shut down server cut off -- and more of
it in a tab on a session, whose × comes after it. The header and its
buttons now wrap, the buttons under the title, right-aligned
(`static/styles.css`); a desktop width looks as before. Checked by
screenshot at 360, 412 and 1100 px, with and without the ×.

## The reason a restart was called off reached only the tab whose request got the answer — FIXED: every lobby is told, the user's choice (2026-12-18)

A tab whose request to `/api/restart` was lost (its connection dropped, a
phone suspended it, a proxy gave up) said it could not tell how the
restart went, and reloaded if the new server took over (every tab is told
`server_restart`). But when the restart was called off, why was said only
in the answer that never reached it, and in the hub's log; and no other
tab -- a second user, the same user on a phone -- knew one was under way,
nor why a second was refused.

Now the hub keeps its last restart's notice in memory and every
`session_list` carries it (`restart`): pushed to every lobby when it
changes, and so in the first list of any lobby that opens or reconnects
after. One under way says so, with its time, and keeps Restart disabled
in every lobby; one called off says why until a lobby dismisses it, which
clears it for all of them, or the next restart replaces it; and the new
server's lobbies say for a minute that it is the new one. The tab that
asked shows what every lobby is told rather than a notice of its own. A
page against a hub of before shows none of it, as before. design.md §9,
"A restart never changes the port", *Every lobby is told*;
`tests/test_restart_notice.py`, `tests/lobby_restart_notice.test.js`.

## The restart's hand-over, reviewed again: eight more holes, and a fallback gone — FIXED (2026-12-18)

Found by an Opus `max` review of the hand-over (`e0d2174..d6364fe`),
each checked against the code as the Fable review's fixes left it
(`d6364fe..32ee891`, the entry below):

- **A session record's read was never tried again on Windows.** The retry
  went by the refusal's Windows error, and `open()` carries none: its C
  runtime says a file held without sharing as `EACCES` (checked). A record
  being renamed over was read as none and saved over with a session's
  fresh figures. `file_replace.held_open` now takes that `EACCES` too.
- **Restart never worked where uvloop is installed** (`fastapi[standard]`
  brings it, on Linux and macOS): uvicorn takes it, and its servers have no
  protocol factory for the old hub to accept again with. The hub now runs
  on asyncio's loop.
- **A session the old hub was still stopping was "held elsewhere"** in its
  replacement: reopened from the lobby, `/resume` or the picker in the
  half-minute the old hub takes to stop its CLIs, it was refused -- "go
  there", to a hub on this very port. It now opens, its CLI waiting with
  the rest.
- **A restart into code of before the hand-over** (checked out to bisect)
  ran beside the old hub for two minutes, its restores beside the old
  hub's, before being called off. The replacement's flag is now
  `--take-over`, which such code refuses at once.
- **A replacement restarted again** before its own old hub had gone
  started the next one's CLIs on sessions that hub still ran. The restart
  now waits for it.
- **A replacement that stopped told the old hub before writing its
  record**, and was killed before it could: the tab was sent to a record
  that was not there. It writes first.
- **A launch that must keep its port, held by the user's own hub**, said
  to free the port -- to stop that hub and its sessions. It says the hub
  could not open the session, and to launch again once it can.
- **A refused `listen`** escaped every caller that handles a busy port as a
  plain `OSError`. It is a port held, as a refused bind is.

And **the no-sockets fallback is gone**: a restart whose sockets cannot be
handed over is called off, the old hub serving on, rather than let the
port go for the replacement to bind -- nothing known makes a hand-over
fail in a serving hub, and where one did, the fallback opened the very gap
the hand-over closes, and on a Windows that refuses a bind while accepted
connections are open it would have left the old hub deaf. Also: the
replacement's watcher of its old hub raised in its thread once the
replacement had stopped; a launch's join is one helper. The review's
findings on the queue restored early, the launch fixed at the click, a
shutdown during a restart, the lobby's lost answer, the busy port's wait,
the import in the gap, and the unforeseen failure were the Fable review's
fixes already; that the fallback could not bind on Windows was dismissed
there, and is moot now.

Found while sweeping these: **a mutation sweep put a "launch failed" dialog
on the user's desktop** -- a mutant sent a `--detach` launch down a refusal
that shows one, and nothing set `ORCH2_NO_DIALOG` for the sweep's runs.
The suite now sets it for every test, and fails any test that reaches a
dialog, a message box or a browser tab (`tests/conftest.py`); the sweep
sets it for its runs. And **"held by nothing this launch can see
listening there"**, said of a port the system keeps for itself, is now
"busy, but no program could be found listening on it".

design.md §9, "A restart never changes the port", §4 "A busy port", §10;
`tests/test_restart_handover.py`, `tests/test_busy_port.py`,
`tests/test_session_cost.py`, `tests/test_file_replace.py`,
`tests/test_launch_errors.py`.

## A read racing a rename finds the file missing for as long as the rename takes — FIXED (2026-12-18)

Checking the session-record retry above, a probe that read a file in a
loop while another thread renamed over it (`os.replace`) saw, besides the
refusals the retry is for, `FileNotFoundError` on about 1 read in 100 in
two runs of 20,000 -- and never again in thirteen more runs of 20,000 to
60,000 (Windows 11, build 26300, under load from the suite at first).
`session._load_session_record` reads a missing record as none, so such a
read would start a session's cost afresh, as the refused one did.

**Reproduced, 2026-12-18** (the Opus review of `d6364fe..e2e3bbc` asked why
the entry stayed open), with writer threads renaming fresh copies over one
file and a reader opening it, all at idle priority on a busy machine: the
miss comes in runs, not single reads -- one run of 203 reads over 4.9 ms,
ended by the next rename, and, of 180 misses in another run, every one
missed an immediate re-read too. It came in about one 40,000-read run in
five, with one writer or two; a writer's own check right after its rename
(made or refused) never found the file gone. So the name is missing while
a rename over the file is under way -- stretched to milliseconds when the
renaming thread is preempted mid-rename -- not for a moment between two
calls, and **the fix proposed here, one immediate re-read, would not
help.** Left for the work on these reads (the entry at the top, which
already questions how the hub's reads share the file): what would help is
waiting out a missing file only while a rename over it is under way, which
`file_replace` can tell -- a write's temporary file (`temp_beside`,
`<name>.<hex>.tmp`) sits beside the file until its rename is done -- at the
cost of a directory listing on a miss alone, never on a file that is
simply absent.

**Why the file is missing, measured 2026-12-18:** the rename takes the old
file's name away before it gives it to the new one, and a lookup between
the two finds neither -- under `MoveFileExW`'s classic semantics and a
POSIX rename alike, and whether the reader shares deletion or not. Of
320,000 reads in each of five arrangements (one writer, idle priority):
2 to 5 misses, each with the file missing from a listing taken at once and
the writer's temporary file still in it. Holding a handle changes nothing
but whether the rename is refused. So the gap is not ours to close, and
readers handle it: **a miss with a write's temporary file of the last ten
seconds beside it is a rename under way** (`file_replace.BeingReplaced`):
waited out off the event loop like a refusal, raised as one on it -- the
rename pins are then not saved over -- never as no file. A miss with none
beside it opens once more, in case the rename ended before the look, and is
no file at once. Older hubs' `<name>.tmp` and `<stem>.tmp` count too (the
latter, the indexes', only since the Opus review of `e2e3bbc..5c68577`). 600,000 reads through
`open_retrying` against a writer renaming without pause: none missed (nine
misses waited out), and no rename refused. design.md §3 `file_replace.py`;
`tests/test_file_replace.py` (the file missing with a temporary file beside
it is read once the rename ends; on the loop it is a refusal; a stale one,
or another file's, is no file at once; the rename pins read on the loop
mid-rename are not saved over), each failing with the fix undone.

## The restart's hand-over had seven holes of its own — FIXED (2026-12-18)

Found by a Fable `xhigh` review of the hand-over below (`e0d2174..d6364fe`),
each checked against the code before it was fixed:

- **A hub shut down during a restart came back.** The replacement reads
  its old hub's end before "go" as a crash and takes the port; Shut down
  server, auto-shutdown or Ctrl+C while it started was one, and the hub
  the user stopped came back as its replacement (one Ctrl+C simply let
  the hand-over finish: uvicorn's graceful shutdown waits for the
  restart's request). Each now stops the replacement by its pid, there
  and then, and the restart is called off without accepting again.
- **A queued prompt could be sent twice, or lost.** The replacement read
  the primary session's queue as it started, while the old hub still
  served the session and might send the next prompt or have another
  queued. It now reads, and saves, a session's queue only once the old
  hub has gone.
- **The session resumed could be the wrong one.** The command line and
  keys were fixed when Restart was clicked, and the old hub serves for up
  to two minutes after: a new conversation's first prompt, `/clear`,
  `/resume`, or a session opened with a key meanwhile, and the
  replacement took over what was no longer there. It is now asked again
  once the replacement is ready, and a change calls the restart off.
- **The heaviest import ran in the gap.** The replacement said it was
  ready before importing sdk_bridge on its event loop, which then kept it
  from accepting once the old hub had stopped. It builds its bridge first.
- **A replacement whose old hub was gone before it could say "ready"
  exited** (POSIX: the send fails), leaving no hub. Now taken over, as a
  crash a moment later is.
- **Anything unforeseen raised in the hand-over** left the old hub neither
  accepting nor leaving. It now calls the restart off like any other.
- **The lobby read a lost answer as a restart done**, and reloaded onto
  the old hub mid-restart (or, behind a proxy that gave up, said "Restart
  failed: HTTP 504." while it went on); and a restart called off renamed
  a session tab `orch2-lobby`. Both said as they are now.

Dismissed: that the no-sockets fallback cannot work on Windows, because
`SO_EXCLUSIVEADDRUSE` refuses a new bind of a port while a connection
accepted on it is open -- checked on Windows 11, it does not (design.md
§9); the two-process tests now hold such a connection. design.md §9, "A
restart never changes the port"; `tests/test_restart_handover.py`,
`tests/lobby_restart.test.js`.

## A launch waiting for its hub never took the port when it was let go — FIXED (2026-12-18)

From the same review. A launch whose first bind failed polled only for a
hub for half a minute: a hub just stopped, still exiting, let the port go
a moment later, and the launch then refused it (external access,
`--trust-tailscale`, `--port`) or moved off it, as held by "nothing this
launch can see listening there". It binds the port again at each look
that finds nothing. A hub of the user's that answered and could not open
the session was asked again every half-second for the whole wait, after
the launch said it was "starting a separate server" -- which a launch that
must keep its port then refused to do; it is asked once. And `--port
eighty` said "invalid _port_number value". design.md §4, "A busy port";
`tests/test_busy_port.py`.

## A two-process restart test saw the old hub's own exit as a gap in the port — FIXED (2026-12-18)

`test_a_replacement_that_never_proves_itself_leaves_the_old_hub_serving`
failed about one run in six, also on the code before: its probe bound the
port in the moment after the stand-in old hub exited (at the end of a
called-off restart, a few seconds after its answer) and before the loop's
`poll()` saw it, and counted that as "another program could have taken
the port". A free port now counts only while the old hub is still running
a quarter-second later.

## A ⟳ Restart could leave no hub, or one on a port nobody knew — FIXED: the old hub serves until the replacement serves the same port, the user's choice (2026-12-18)

Raised by the user: a hub on another port is useless to whoever reaches it
remotely -- they can't see the new port, and it is in neither the router's
port forward nor the firewall's exception -- so a restart done over the
internet could strand them. Until now `api_restart` started the replacement
handed the hub's sockets, waited ~3 s for it to crash, and exited whatever
it did next. A replacement that failed after those 3 s -- an import, the
session search, the lifespan -- left no hub at all; one that could not take
the sockets bound the port again for 20 s and, held, took a port the system
picked (`_bind_port`'s fallback), which no tab, launch or forward knew.

Now a restart ends with the replacement serving the same port, or is called
off with the old hub serving it still. The old hub hands its replacement
the sockets and a control channel, and serves on while the replacement
starts up -- imports, app, lifespan, accepting nothing -- and says it is
ready. Then the old hub stops accepting (keeping copies of its sockets),
the replacement frees them of the old one's completion port and serves, and
the old hub leaves only once the port answers with the replacement's launch
proof; the replacement starts its sessions' CLIs only once the old hub has
exited. Anything else -- it exits, says it cannot, or neither says nor
proves it in time -- calls the restart off: the old hub stops it by its
pid, accepts again, and the tab that asked is told why in the lobby's
notice bar (and the log). A replacement handed no sockets binds the port
itself once the old hub has let it go, and the old hub binds it again if it
does not serve: the one window left, a moment wide, in a fallback nothing
here triggers but a spawn that refuses a handle list. `_bind_port` never
picks a free port by itself any more. A replacement started by a hub of
before this change takes the port the old way, but never moves either.
design.md §9, "A restart never changes the port, and never lets it go";
`tests/test_restart_handover.py` (five two-process tests running the
hand-over's own code, and its steps with the replacement made up),
`tests/lobby_restart.test.js`; mutation targets `restart-handover`,
`restart-handover-bridge`, `restart-lobby`.

## A --detach launch whose child could not be started at all ended in a traceback — FIXED (2026-12-18)

`main`'s `--detach` path starts its headless child through
`_start_handing_over`, which tries again without the sockets when the spawn
refuses them, and raises what the second spawn raises. That went uncaught:
a child that could not be started either way -- no such interpreter, say --
ended the launch in a traceback, left the port's sockets to the process's
exit, and left the temp file the child's output was to go in, empty, in
`%TEMP%`. Now it is a failed start like a child that dies starting: said
through `_stop_launch` (stderr, `launch-error.log`, the `--log-file`), exit
1, the sockets closed and the file removed. design.md §10a;
`tests/test_detach_identity.py`; mutation target `detach-identity`.

## A ?password= in a page's address was printed in the hub's console — FIXED (2026-12-17)

The middleware takes the external password from `?password=` as well as from
Basic auth, and never writes the query string to the log (`_refused_what`).
uvicorn's own access log did: its `uvicorn.access` logger prints every
request line, query and all (`GET /?password=... HTTP/1.1`), to the hub's
console (not to `--log-file`: that logger does not propagate). So a sign-in
by address left the password in the console window's scrollback, and in
whatever captured it. Found while working on the sign-in cookie.

Now `main` gives that logger a filter (`_hide_passwords`) that writes a
`password` parameter's value as `[hidden]`, in either case.
`tests/test_external_auth.py`; mutation target `extauth`. The filter's
attachment, in `main` after uvicorn configures its logging, has no test.

## A launch takes whatever answers on the hub's port for its hub — FIXED: every hub proves it holds the local token, the user's choice (2026-12-17)

A launch that joins a hub (`_probe_hub`, `_launch_into_hub`) asked
`127.0.0.1:<port>` whether a hub was there and, if what answered said so,
sent it the session: its directory, its `--initial-prompt`, and its
`ANTHROPIC_API_KEY`. Under `--lan-trust off` the hub had to prove it held the
local token first (`_hub_urlopen`); under `on` and `loopback` a hub held no
secret to prove itself with, so another user of the machine whose program
held the port got the launch's key and prompt. Found by the second review of
2026-12-17. On a machine with one user it was nothing.

Now every hub holds the token (made at its first start, whatever
`--lan-trust`), and answers a challenge on whatever it answers; a launch and
a peer hub send nothing to a listener that does not prove it holds it. One
that answers as a hub and proves nothing -- a hub started by older code, or
another user's -- stops the launch, saying so; anything else on the port is
no hub, and the launch starts its own on a free port, as the README has said
since 2026-04-28. **A hub started before this change proves nothing**, so a
launch of the new code refuses to join it until it is restarted.

The entry's third part was mistaken: `_bind_port` has set
`SO_EXCLUSIVEADDRUSE` on Windows since 2026-07-19, which refuses a bind
beside the hub's (checked: without it, Windows allows one). A test now pins
it. design.md §9, "Every hub holds the local token" and "A launch sends
nothing to a hub that has not proved it holds the token";
`tests/test_proxy_trust.py`; mutation target `proxy-server`.

## The local token is a bearer secret, sent on a connection the proof does not cover — FIXED: one connection for the proof and the request, the user's choice (2026-12-17, 2026-12-18)

Found by the Opus review of the batch that made every hub prove itself.
`_hub_urlopen` checks the hub's proof on the challenge's connection, then
sends the request on a new one, which nothing checks. Under `--lan-trust
off` that request carries the token itself (`X-Orch2-Local-Token`), the
credential the hub lets this machine's launches in by. Should the hub exit
between the two connections and another user's program take the port in
that moment, it gets the launch's body and the token, and with the token
it can prove itself to every later launch of the user's until the file is
replaced. (Under `on` and `loopback` the token is no longer sent at all,
since that review; the body would be.) Nothing a third party can do starts
that window: a hub exits by itself (⟳ Restart, auto-shutdown).

Options: send both requests on one kept-alive connection (`http.client`,
which `_local_urlopen`'s seam and the suite's stand-ins would follow), so
that what proved itself is what gets the body; or make the token
proof-of-possession -- the hub's refusal carries a nonce of its own, and the
launch answers with an HMAC of it rather than the token -- which changes
what an older launch can show a newer hub under `off`. Either is a change to
the hub-to-launch protocol the user would choose.

The user chose the first (2026-12-18). Every request of the hub's to a hub
-- a launch's probe and session, a peer's question, a `--detach` launch's
of its child -- goes on one `_LocalConnection` (`http.client`, HTTP/1.1),
and what follows the challenge goes on the challenge's own connection or
nowhere: a connection is never opened again. One the listener said it
would close (`Connection: close`) refuses the request (`ConnectionNotKept`),
and the launch stops, saying so; one dropped -- a hub exiting -- fails it
as any failure does. Nothing else in the
protocol changed: the headers, the proof and the token are as they were,
and a hub of the last version already kept the connection. design.md §9,
"What follows the proof goes on the proof's own connection";
`tests/test_proxy_trust.py` (stand-ins that number their connections, a
real HTTP/1.1 listener that keeps or closes it, and uvicorn with the
middleware under `off` and `on`); mutation target `proxy-server`.

## A program that takes the hub's port while no hub holds it is talked to by the browser — FIXED for restarts, the user's choice; before the first start KEPT (2026-12-17, 2026-12-18)

Left over from the entry above. A launch now sends nothing to a listener on
the port that cannot prove it holds the user's local token, but the user's
*browser* cannot ask for such proof. Another user's program that holds 8420
-- taken before the hub's first start, or in the moment between a hub's exit
and its replacement's bind (⟳ Restart, whose replacement waits up to 20 s
for the port and then takes a random one) -- is what the browser talks to
when the user opens `localhost:8420` or a tab reloads after a restart. It can
show a page that looks like the hub's and read what is typed into it, and it
is sent every cookie the browser keeps for `localhost`, which a browser does
not keep apart by port: the sign-in cookie among them, which then signs it
in to the real hub wherever that listens. On a machine with one user it is
nothing.

Options: TLS with a certificate the user's browser trusts (a local CA, as
`mkcert` makes), which a squatter cannot present; or a restart that keeps the
socket rather than closing and binding again (the replacement inherits the
listening socket), which closes the restart's window only. Each is a design
the user would choose. (While a hub runs, its port is its own on IPv4 and on
`[::1]`, which a browser opening `localhost` tries first, since the Fable
review of 2026-12-17; one that holds `[::1]` before the hub starts is warned
of at startup.)

The user chose the restart that keeps the socket (2026-12-18). ⟳ Restart
hands the replacement the hub's listening sockets, the port's and
`[::1]`'s, by handle (Windows) or descriptor (POSIX), and the replacement
serves them once the old hub has exited: the port is never let go
(`_socket_handover`, `_take_handed_sockets`). On Windows the old hub's
completion port has to be let go of first, or the replacement's proactor
accepts nothing (`_let_go_of_completion_port`). A hand-over that fails
falls back to exiting and binding again, with a warning that the port is
unguarded until then. The window before a hub's very first start stays,
as the user chose: no hub holds the port then to hand it on, and TLS, the
one fix for it, is a design of its own. design.md §9, "A restart never
lets the port go"; `tests/test_restart_handover.py` (two real processes
restarting, a probe binding the port throughout; and the same probe seeing
the gap without the hand-over); mutation target `restart-handover`.

Since the same day the old hub serves until the replacement is ready and
leaves only once it serves the same port (entry at the top, "A ⟳ Restart
could leave no hub"), and a hand-over that fails no longer exits and binds
again: the old hub lets the port go only once the replacement is ready,
which binds it at once, and binds it again itself if the replacement does
not serve -- a moment's window, not the old one of a second or more.
design.md §9, now "A restart never changes the port, and never lets it
go".

## What waits out a held file waited on a folder in the way, skipped the session picker, and left the repair tool's rewrite behind — FIXED (2026-12-18)

Found by the Opus and Fable reviews of the entry below:

- **ERROR_ACCESS_DENIED is also Windows' refusal for good**, for a folder or
  a read-only file where the file goes: every save of such a file still
  waited out a second for nothing, though the entry below said that was
  gone. `file_replace.held_open` now takes a code-5 refusal for a passing
  one only when neither file named is a folder or read-only.
- **The session picker copies on its screens' event loop** (Textual), where
  `replace_retrying` tries once: the copy's arrival record, which retried
  before, lost it, and the transcript's rename never had it. The copy and
  its note now run in a worker thread (`_copy_off_the_loop`), which keeps
  the screens drawing during a large copy too.
- **A session record's read retried any `PermissionError`**, on every
  platform: a record unreadable for good on POSIX cost four waits on every
  load. It now retries only `held_open`'s refusals.
- **The repair tool's rename that gave up** -- the transcript held longer
  than the wait -- ended in a traceback and left the rewrite, as large as
  the transcript, beside it. It now removes it and says so
  (`put_in_place`), as its other failures do.

And the entry below said every save left on the hub's event loop is made
again at the next change: not so of a usage-limit resume's record, nor of
`/sign-out-all`, which says the key was not kept. They stay on the loop,
which also clears and re-keys those files (design.md §3, `file_replace.py`,
says why). design.md §3; `tests/test_file_replace.py`,
`tests/test_session_cost.py`, `tests/test_repair_session_jsonl.py`, their
held-open fakes now one (`tests/refusals.py`); mutation targets
`file-replace`, `-picker`, `-repair`, `cost-session`.

## Every file kept whole dropped its write when another process held it open for a moment — FIXED (2026-12-18)

Left over from the entry below, by the Opus review of its fix. That fix
retried the secret's rename inside `_write_secret`, on any
`PermissionError`, on every platform, and `/sign-out-all` ran it on the
event loop: a held key file stalled every session on the hub for up to a
second, and a refusal that would never pass (POSIX's, a folder in the
file's place) cost that second too. And it was a second copy of the loop
`session._save_session_record` already had, while the hub's other whole-file
writes -- the queue, background tasks, the title, rename-pin and integrity
indexes, `RecordStore`'s records (wakeups, usage-limit resumes), a copied
transcript, the repair tool's output -- kept the plain `os.replace` and
dropped their write, or stopped, at the first refusal.

Now every one of them renames through `file_replace.replace_retrying`: tried
again for about a second on Windows' held-open refusals alone
(`ERROR_ACCESS_DENIED`, `ERROR_SHARING_VIOLATION`), raised at once for any
other, and given up on after that second, raising what Windows said. It
waits only off the event loop: on a thread running one it tries once, as
before, so the queue's and a bridge's saves and `/sign-out-all` never stall
the hub; those saves are made again at the next change, and moving them to
worker threads would let an older one land after a newer one.
`session._save_session_record`'s own loop is gone (its reads keep theirs).
design.md §3, `file_replace.py`; `tests/test_file_replace.py` (each keeper
waiting a refusal out, and the helper giving up, raising at once, and never
waiting on a loop), `tests/test_repair_session_jsonl.py`,
`tests/test_signin_cookie.py`, `tests/test_session_cost.py`; mutation
targets `file-replace`, `-session`, `-store`, `-copy`, `-repair`, and
`signin-server` and `cost-session` re-anchored.

## A secret's file held open for a moment left the hub with a key of its own — FIXED (2026-12-18)

Found by a full suite run: `test_a_key_file_that_holds_no_key_is_replaced`
failed once (and passed alone five times out of five). `_write_secret`
replaces a file that holds no key with `os.replace`, which Windows refuses
(`WinError 5`, a `PermissionError`) while another process holds the file
open -- a virus scanner reading the file just written, as here. `_secret_in`
then gave the run a key of its own: for the sign-in key every browser signed
in signed in again after the next restart; for the local token, the user's
launches could not join that hub. Only a replacement could hit it (a file
there that holds no key, or `/sign-out-all`); a key made where there was
none is linked into place, whose failure falls back to making it in place.

Now a refused rename is tried again for about a second, as
`session._save_session_record` already did for its records -- since done for
every whole-file write by one helper (entry above). design.md §9, the
sign-in key's file; `tests/test_signin_cookie.py`; mutation target
`signin-server`.

## A --detach child died printing a character its code page lacks — FIXED (2026-12-18)

Found by the Opus review of 87b1ea4. A `--detach` child's stdout is the file
its launch relays if it dies starting, and a file's encoding is the code
page's (cp1252 here, cp932 in Japan) with Python's strict errors: printing a
character outside it -- a session title in another script in the note
`_settle_launch_resume` prints, a `--config-dir` in the "starting on" line,
an em dash under cp932 -- raised `UnicodeEncodeError` and ended the child
before it served. Its stderr already escapes such characters. Now `main`
gives the child's stdout `errors="backslashreplace"` too -- and, since the
Opus review of that fix, every launch's: one whose stdout is redirected to
a file or a pipe died the same way. design.md §10a;
`tests/test_detach_identity.py`; mutation target `detach-identity`.

## `--port 0` is taken for a busy port, and waits half a minute to join a hub on port 0 — FIXED: a port the system picks (2026-12-18)

Found by the Fable review of the `--detach` hand-over. `main` takes a port
`_bind_port` returns that differs from `config.port` for a busy one: with
`--port 0` (the system's pick) every launch does, polls `_hub_on(0)` for
`_JOIN_WAIT` (30 s), says "Port 0 in use but couldn't join the hub", and
binds another port the system picks. A plain launch always did; a
`--detach` one does since it binds the port itself (before, it printed one
line and went on). The fix: `--port 0` is no busy port -- take the port the
system gave, and set `config.port` to it, without the join loop. Left to
the task that makes a launch with an explicit `--port` refuse a busy port
instead of moving (2026-12-18), which rewrites that block and must say what
`--port 0` means there.

Done there: `--port 0` is any free port, chosen by the system. No port is
busy then, so `_port_for_launch` binds port 0 and takes the Config to the
port given, with no join loop and no refusal (external access on or not),
and `main` skips the look for a hub before the bind, since nothing answers
on port 0. A restart and a `--detach` child are handed the port picked.
design.md §4, "A busy port"; `tests/test_busy_port.py`; mutation target
`busy-port`.

## On Linux a program could bind beside a hub's port until the hub listened — FIXED (2026-12-18)

Found by the Fable review of the `--detach` hand-over. Linux lets a second
`SO_REUSEADDR` socket bind an address beside one that does not listen yet,
whatever its user; only a listening one keeps it out. `_bind_port` and
`_bind_loopback_v6` bound the port and left it, and a launch listened only
once its splash started (after the pre-flight), a `--detach` launch just
before starting its child: in between, another program could bind beside it,
and the launch's own `listen` then failed. The two-process test of the
hand-over could fail there for the same reason. Now both listen as they
bind, and what arrives before the hub serves waits in the backlog. Windows
was never open to it (`SO_EXCLUSIVEADDRUSE`). design.md §9, "The port is the
hub's alone"; `tests/test_proxy_trust.py`; mutation target `proxy-server`.

## A --detach hand-over that failed left the launch stuck, or its child on a port it never knew — FIXED (2026-12-18)

Found by the Opus and Fable reviews of the hand-over below. Three ways for
it to fail had no way out:

- **The launch could not hand the sockets over** -- not made inheritable, or
  a spawn that refuses the handle list, which ⟳ Restart already falls back
  from: the launch died with a traceback, having bound the port, and
  started no hub.
- **The child could not take them**, and bound the port again as any launch
  does: held, it rode out the join loop and served a random port (the
  launch then gave an address nothing served), or joined the hub there and
  exited 0 (the launch said it failed to start, and opened no tab).
- **`_take_handed_sockets` stopped at the first socket that failed** its
  check, leaving those after it open and listening: the port held, with
  nothing to accept on it, and the hub's own bind of it failing.

Now `_start_handing_over` starts the new hub without the sockets when they
cannot be handed over, for a restart and a `--detach` launch alike, saying
the port is unguarded until it binds it; a `--detach` child (`detach_child`:
it holds its launch's key) never asks for or joins a hub, and serves the
port its launch bound or none -- bound again itself, or, held by then, it
stops, saying why, which the launch relays; and the take wraps and checks
every socket handed, and on any failure closes every one listening on the
port. design.md §9 and §10a; `tests/test_detach_identity.py`,
`tests/test_restart_handover.py`; mutation targets `detach-identity` and
`restart-handover`.

## A --detach launch's child could end up on a port its launch never knew — FIXED: the launch hands it the port (2026-12-18)

Left over from the entry below, which made a `--detach` launch open only a
server that proves it is its child. The launch bound the port to see that
it was free, let it go, and its headless child bound it again. Another
program that took it in that moment left the child on a random port, and
the launch, asking only the port it gave, said after 50 s that nothing had
proved itself there and that the hub might be on a port of its own, which
its `--log-file` named. And a second `--detach` launch a few seconds after
a first found the first child's splash on the port -- no hub to join yet --
and gave its own child another port at once: two hubs, the second found by
no later launch (the Opus review of the first fix, below).

The first fix (87b1ea4) had the launch follow the child, reading its
"starting on" line out of its output as it waited. The Opus review found the
gap itself was the thing to close: now the launch binds the port as any
launch that serves does -- riding out one held, joining the hub that comes
up there, or after `_JOIN_WAIT` taking a port the system picks, said on its
console and in the `--log-file` -- and hands it, and `[::1]`'s beside it, to
the child, which serves them (`_inherit_sockets`, as ⟳ Restart hands its
replacement its sockets, without the wait for the giver to exit). The port
is never let go, the child never moves, and the launch opens the port it
bound once the child proves itself there. The output-reading follow, its
pattern and its raw Windows handle are gone. design.md §10a, "The port is the
child's from the parent's bind on"; `tests/test_detach_identity.py` (two
real processes, and a probe that would bind the port throughout);
mutation targets `detach-identity` and `restart-handover`.

## A --detach launch can open the browser at another program's port — FIXED (2026-12-17)

`main`'s `--detach` path binds the port to see that it is free, closes it,
and starts the headless child, which binds it again; the parent then waited
until something accepted a TCP connection on the port and opened the browser
there. If another program took the port in between, the child fell back to a
random port (`_bind_port`), and the parent, seeing the port answer, opened
the browser at the other program. Now the parent waits until what answers
proves it holds a key the parent handed this child alone
(`ORCH2_LAUNCH_KEY`, `_detached_child_serving`), which the child's startup
splash (`_splash_proof`) and then its hub (`_proofs_for`) do, and otherwise
prints the address without opening it. It opens it where the child says
beside its proof (`X-Orch2-Browser-Host`): `127.0.0.1` rather than
`localhost` when another program held `[::1]` as the child started, as
every launch that joins a hub now does too (its `/api/whoami`'s
`browser_host`; the third Opus review found such launches opening
`localhost` regardless). A child that joined a hub a second launch started
at once is no failure: its "Joined" line is said and its session's address
opened (`_detached_child_joined`), and the parent waits for as long as the
child may wait to join (`_JOIN_WAIT`); a child that ends well without
saying it joined failed to start. design.md §9 and §10a;
`tests/test_detach_identity.py`; mutation target `detach-identity`.

## DNS rebinding can make another site's page the hub's own — FIXED: a request sent to a name the hub does not answer to is refused, the user's choice (2026-12-17)

A name an attacker controls (`evil.example`) can be made to resolve first to
their server, then to `127.0.0.1` or a LAN address. Their page, loaded from
the first, then talked to the hub as `http://evil.example:8420`: to the
browser that is the page's own origin, so `Sec-Fetch-Site` said
`same-origin` and `Origin` matched `Host`, and the cross-site check (below)
let it in. On a hub that trusts loopback or the LAN it needed no credential,
and could do what the hub's own page can.

Now every request and socket must be sent (`Host`, and a proxy's
`X-Forwarded-Host`) to any IP address, `localhost`, this machine's own names
(its host name, with `.local`, its full name, its Tailscale names from
`tailscale status --json`), or a name `--allowed-host` / `ORCH2_ALLOWED_HOSTS`
adds; any other gets a 403, or a socket close 4421, saying how to allow it.
The machine's names are looked up again when an unknown one comes, at most
every 30 s. Not `*.ts.net` by its pattern (other tailnets' names, some in
public DNS through Funnel), and the port is not compared (a rebound page's
port is the hub's anyway; a forwarded one is the user's). **Who reaches the
hub by another name -- a proxy's domain, a router's name for the PC that is
not its full name -- adds it with `--allowed-host`.** design.md §9, "A
request sent to a name the hub does not answer to is refused";
`tests/test_host_names.py`; mutation targets `hostnames-server`,
`hostnames-config`, `hostnames-app`.

## Over plain HTTP to a LAN address, a GET from another site's page still acts — FIXED: nothing an address asks is done before the user says so, the user's choice (2026-12-17)

What a request carried in its address the hub, or its page, acted on:
`index` stopped the hub's session and started it elsewhere for `/?cwd=<dir>`
and `/?resume=<id>`, and the page opened or started a session for `?open=`
and `?new=&cwd=` (`app.js` `_connect`). A browser says whether another
site's page sent it there (`Sec-Fetch-Site`) only to an address it trusts,
and to a hub at a LAN or tailnet address over plain HTTP, the phone's usual
way in, it says nothing; a GET carries no `Origin`. So an `<img>` on any
page a LAN device visited could switch the hub's session to another
directory, and a link could start a session in one. Found by both reviews
of 2026-12-17.

Now no GET acts. `?cwd=` and `?resume=<id>` open a page that says what they
ask and switches on its button, by a POST (`/api/switch`). `?open=` and
`?new=` are done by the page over its socket, at once only when the link
carries the token the hub gives its own page (`session_list`'s `link`, which
the lobby puts in its links), else after the page asks (`link_confirm`) --
but for opening a session already running, which only shows it. A
`document.referrer` check, the other option, was not taken: a link in the
chat itself, which a model can be led to write, would pass it. The launch,
`--open`, `--detach` and ⟳ Restart open `?rid=`, which acts on nothing.
design.md §9, "Nothing an address asks is done by a GET, nor before the user
says so"; `tests/test_link_actions.py`, `reconnect_on_show.test.js`,
`switch_page.test.js`; mutation targets `linkactions-server`,
`linkactions-app`, `linkactions-lobby`, `switchpage`, `pagepolicy`.

## Another site's page could drive the hub — FIXED (2026-12-17)

Nothing checked where a request came from (`Origin`, `Sec-Fetch-Site`):

* **A WebSocket has no same-origin rule.** Any page, in any browser on the
  machine or on a LAN device, could open `ws://localhost:8420/ws` (or the LAN
  address). The hub saw a loopback or LAN address and let it in with no
  credential: it could read every session and send prompts, which the agents
  act on, running commands on the machine. The sign-in cookie is
  `SameSite`, so another site's socket did not carry it, but the LAN needs
  none.
* **POSTs without a body** (`/api/shutdown`, `/api/restart`,
  `/api/todos/clear`, `/api/theme/reset`) could be sent by any page, a form
  or a `fetch` in `no-cors` mode. (A JSON body is refused without
  `Content-Type: application/json`, FastAPI's strict content type, which
  another site cannot send without a preflight the hub never answers.)
* **A GET from any page**, an `<img>`, to `/?cwd=<dir>` or `/?resume=<id>`
  stopped the hub's session and started it elsewhere.
* **A link from anywhere** to `/?new=1&cwd=<dir>` opened a session there.

Now the middleware refuses, from any address and with any credential, a
socket or a POST the browser says another site's page made
(`Sec-Fetch-Site` other than `same-origin` or `none`), or, where it does not
say, whose `Origin` is not the host it was sent to and which carries no
sign-in cookie; and a page of the hub's in another site's frame. A GET
another site's page sent the browser to, whose address asks the page to open
or switch a session, is redirected to the page without that, on any path;
the chat page is served at `/` only. design.md §9, "Another site's page is
refused"; `tests/test_cross_site.py`; mutation target `crosssite-server`.
What was left, a GET's actions where the browser does not say and DNS
rebinding, is fixed too (the two entries above).

## A proxy that does not say who its visitor is lets everyone in as local — FIXED: a forwarding header makes a request an outside one, and --lan-trust, the user's choice (2026-12-17)

`_ExternalAuthMiddleware` judged a connection by `scope["client"]`. Before
it runs, uvicorn's `ProxyHeadersMiddleware`, on by default in the hub's
`uvicorn.Config` (`proxy_headers=True`; `FORWARDED_ALLOW_IPS`, read from the
environment, defaults to `127.0.0.1,::1`), replaces that with the address in
`X-Forwarded-For` when the peer is loopback. So a proxy or tunnel on the same
machine that sends the header (Caddy, cloudflared, ngrok) leaves the
visitor's own address to judge, and the password is asked. What is left:

* a proxy on the same machine that sends no `X-Forwarded-For` (nginx, unless
  told to): every visitor is `127.0.0.1`, and gets in with no password;
* a proxy on another machine of the LAN: its address is private, and uvicorn
  believes its header only if `FORWARDED_ALLOW_IPS` names it;
* a subnet router (Tailscale's, on a NAS or router) that source-NATs: the
  devices it relays carry its LAN address, `--trust-tailscale` or not;
* `FORWARDED_ALLOW_IPS=*` in the hub's environment lets any client claim any
  address in `X-Forwarded-For`, `127.0.0.1` among them.

The README says all of it (a VPN first; how to make a proxy say who its
visitor is). An earlier version of this entry, and of the README, took every
proxy on the machine for a bypass; the Opus review of 2026-12-17 pointed at
uvicorn's middleware. Options:

* A request from a private address other than loopback that carries a
  forwarding header (`Forwarded`, `X-Forwarded-For`, `X-Real-IP`,
  `CF-Connecting-IP`) is an outside one: it is asked for the password. A
  header can only take trust away, so a forged one costs its sender alone.
  A LAN proxy that now serves LAN devices would start asking them for it.
  Nothing at the hub can tell a proxy that sends no header from a browser.
* Warn at startup when `FORWARDED_ALLOW_IPS` is `*`, or pin it to loopback in
  the hub's `uvicorn.Config`, which takes the LAN-proxy route away.

The user chose the first and the warning, and an explicit opt-out of LAN
trust for what no request shows. Now a request carrying any header a proxy
adds (`Forwarded`, `X-Forwarded-*`, `X-Real-IP`, `Via`, `CF-*`,
`True-Client-IP` and others) is an outside one from any address, loopback
included, sockets too; `FORWARDED_ALLOW_IPS=*` is warned of at startup; and
`--lan-trust on|loopback|off` (`ORCH2_LAN_TRUST`) says which addresses pass
at all: `loopback` for a header-less proxy on another machine or a subnet
router, `off` for one on this machine. Under `off` every browser signs in,
this machine's too, and the hub's own launches show a local token kept in
`~/.claude/orchestrator2/local-token`. design.md §9, "A request a proxy passed
on is an outside one"; `tests/test_proxy_trust.py`; mutation targets
`proxy-server`, `proxy-config`, `proxy-commands`, `proxy-session`.

## The sign-in cookie is a plain hash of the password — FIXED: an HMAC under a key kept in a file, the user's choice (2026-12-17)

`_ExternalAuthMiddleware.token` was `sha256("orch2-auth:" + password)`. The
cookie never expired and survived restarts, so whoever copied it (a browser
extension, a shared HAR file, a screenshot of the developer tools, or the
network while the hub serves plain HTTP) was in until the password changed;
and as an unsalted fast hash it could be brute-forced offline, outside the
throttle, for the password itself. Options were an HMAC under a key made at
each start, or one kept in a file; the user chose the file, and no expiry.

Now the cookie is an HMAC, under 32 random bytes kept in
`<account>/orchestrator2/sign-in-key` (0600 on POSIX), of the password's
hash: it tells nothing of the password, and a new password or a new key
signs every browser out. A restart, `--detach` and ⟳ Restart read the same
file; a hub of another account has its own. The cookie lasts (400 days,
renewed in use), is `HttpOnly` and `SameSite=Lax`, `Secure` behind a proxy
that says HTTPS, and is named for the hub's port. `/sign-out-all` replaces
the key. The old cookie opens nothing and is deleted from a browser that
sends it, so every device signs in once more. design.md §9, "The sign-in
cookie"; `tests/test_signin_cookie.py`; mutation targets `signin-server`,
`signin-commands`.

## The mutation sweep counted a JS suite that stopped short as passing — FIXED (2026-12-17)

`tools/mutate.py` `run` judged a suite by its exit code alone. A JS suite's
runner awaits each test in turn and then prints "<n>/<n> passed" and exits
with its count of failures; a test that awaits what never settles leaves
node nothing to wait on, so node exits 0 before the summary, whatever the
tests before it printed as FAIL. A mutant that made a test hang so was
counted as surviving: `lazydetail-chat`'s "a tool block's detail is drawn
as it comes" survived with eight tests failing. `run` now also requires the
summary, every test passed, as the suite's last line of output; so does
`tests/test_frontend_js.py`, which took the first such line anywhere
(review: a test may print one of its own), with stderr read apart.

Found beside it: `scrollback-chat`'s mutants of the block being read, of
images and of a cleared view (seven, added 2026-12-17) have their tests in
`tests/result_images.test.js`, which the target did not run; it does now.

## .pytest_cache in the live tree belongs to another account — git FIXED; the directory OPEN, needs an administrator (2026-12-17)

`git status` warned "could not open directory '.pytest_cache/': Permission
denied", and every pytest run in `D:\visual studio projects\orchestrator2`
warns `PytestCacheWarning: cache could not write path ...\.pytest_cache\v\
cache\nodeids: [Errno 13] Permission denied` (the run itself passes; `--lf`
and `--ff` have no cache to read). The directory was made on 2026-07-17 and
has an ACL of its own, not inherited, that admits neither this account
(LOGOPLEX4\Computer) nor Users: its ACL cannot even be read, and `dir /q`
shows its owner as `...`, a SID that resolves to no account here. Every
other directory in the project inherits the project's ACL (Authenticated
Users: Modify). Since Python 3.13, pytest makes its cache with
`tempfile.mkdtemp`, which on Windows gives the directory an ACL for its
creator alone; so this one was made by another account's SID, most likely
the one of this drive's earlier Windows install.

* Fixed: `.gitignore` lists `.pytest_cache/`, so git does not look inside it,
  and `git status` is quiet.
* Open: removing it needs the DELETE right on the directory itself, which its
  ACL withholds (the project's Modify grant gives no right to delete a
  child), so it waits for an elevated prompt:

  ```
  takeown /f "D:\visual studio projects\orchestrator2\.pytest_cache" /r /d y
  icacls "D:\visual studio projects\orchestrator2\.pytest_cache" /reset /t /q
  rd /s /q "D:\visual studio projects\orchestrator2\.pytest_cache"
  ```

  The next pytest run makes a new one, this account's. Other directories on
  D: made by that install the same way would be alike.

## An image let go of stayed in Chromium's image cache — FIXED: drawn into a canvas, the user's choice (2026-12-17)

Images in a tool's result were shown as `<img>`s when the block opened, and
taken away when it closed. The page then held nothing of them, but Chromium
kept each decoded copy in its own image cache: 100 1920x1080 screenshots
opened and closed in headless Chromium left ~590 MB of working set, through a
critical memory-pressure signal (the cache stopped growing past ~70).

The user chose the canvas (2026-12-17). Each image is now fetched, decoded at
the size it is shown at (`createImageBitmap` with `resizeWidth`), and handed
to a canvas's `bitmaprenderer`, which shows the bitmap without a copy of its
own; closing the block takes it back and zeroes the canvas. Decoded at the
size shown rather than its own, it costs less while shown than the `<img>`
did (7.3 MB a 1920x1080 screenshot shown 1020 wide, against 9.0; a 2D canvas
cost 13.6, one at the image's own size ~34), and after the 100 were closed
the browser was back to +44 MB over the closed blocks, against +592 MB. A
click opens one at its own size in a tab of its own; "save" downloads it.
design.md §7, "Images in a tool's result are shown when its block is
opened"; tests `tests/result_images.test.js`.

## A launch failure wrote the external password into the logs — FIXED; old lines remain (2026-12-17)

`server._report_launch_failure` wrote the whole command line --
`--external-password` and its value with it -- into `launch-error.log`, the
`--log-file` and the dialog it pops. Now the value is written as
`<redacted>` (`_shown_launch`), in the flag's `=` form and under a prefix
argparse accepts too, and wherever argparse's message repeats it. design.md
§10a; tests `tests/test_launch_errors.py`, mutation target `launchsecret`.

Still to do, by the user: `orchestrator2.log` in the project directory (the
running hub's `--log-file`; not tracked) holds 26 "command line:" lines
from launch failures between them carrying the password as typed. Nothing
was changed in it: the running hub writes to it. Scrub those lines, or
delete the file, once that hub has stopped -- and change the password if
the file has been anywhere but this machine.

## The external password comes only from the command line or an inherited environment variable — FIXED (2026-12-17)

`server._resolve_external_auth` takes the password from
`--external-password`, else `ORCH2_EXTERNAL_PASSWORD`; there is no file
option. A command-line password is readable by every local process (its
`Win32_Process` command line), and a `--detach` launch passes it on to its
headless child's command line, which an in-place restart passes on again.
The environment variable is not readable that way, but the hub reads it
with `os.environ.get` and never removes it, so every CLI it starts, and
every command Claude runs in those sessions, inherits it (an agent's `env`
or `set` would print it into a transcript). Options: pop it from the
environment after reading it, as `ANTHROPIC_API_KEY` is; and take it from a
file (`--external-password-file`, readable by the user alone), handing it
to a detached child or a restart in its environment rather than its
command line.

* Fixed: the file. `--external-password-file` / `ORCH2_EXTERNAL_PASSWORD_FILE`
  name a file holding it, read once at startup; one that is missing,
  unreadable, empty or more than one line is no password, and the warning
  says which. `/status` reports what the hub read rather than reading again
  (it went through `import server`, a second copy of the module in a running
  hub). design.md §9, "The password: best in a file"; tests
  `tests/test_external_password.py`.
* Fixed: the hand-off. A `--detach` child's and a ⟳ Restart replacement's
  command lines leave both password flags off, and the new hub is given the
  file's path, else the value, in its environment.
* Fixed: inheritance. `parse_args` takes `ORCH2_EXTERNAL_PASSWORD` and
  `ORCH2_EXTERNAL_PASSWORD_FILE` out of the environment first thing,
  whichever wins, so no CLI, hook, MCP server or agent's command gets them;
  and, since the reviews, `ORCH2_EXTERNAL_ACCESS` and `ORCH2_TRUST_TAILSCALE`
  too, which a hub an agent started would otherwise come up with.
* Since the reviews: a ⟳ Restart whose password file gives no password now
  is refused; a `--detach` launch says in its own window why outside clients
  will be refused; a pipe, a device, a file over 4 KiB or one with control
  characters is no password.

Still to do, by the user: a hub started before this fix has the password on
its command line for as long as it runs, and a ⟳ Restart of it, run by its
old code, puts it on the replacement's once more (that replacement's own
restarts no longer do). Relaunch it with `--external-password-file`, and
take the password out of the launcher that starts it.

## A detached hub's command line said both --no-auto-shutdown and --auto-shutdown — FIXED (2026-12-17)

The running hub's command line read `... --no-auto-shutdown ... --port 8420
--auto-shutdown --skip-auto-login --cwd ... --config-dir ...`: a `--detach`
launch hands off to a headless child whose line is the user's flags, then
what the launch resolved, and `_detach_child_argv` appended
`--auto-shutdown` whatever the launch said. It did not override the user:
`config.parse_args` makes `--no-auto-shutdown` win over `--auto-shutdown`
and `--detach`, in any order, so that hub never shut down with its tabs.
But the line said two things. Now the child is given `--auto-shutdown` only
when the launch resolved it, and an in-place restart drops one an older
child's `--no-auto-shutdown` overrides. design.md §10a; tests
`tests/test_launch_flags.py`.

## Images in a tool's result were never shown — FIXED (2026-12-17)

`tool_manager.content_text` reads a result's text blocks only, so a
screenshot (Playwright's `browser_take_screenshot`) or a picture file read
showed nothing, live or in history. Now a result says what its images are,
the hub keeps their bytes (a live one in the session's text store, one in
the history in its transcript), and the block fetches them as their own
bytes (`GET /api/image`) when it is opened, a few at a time, counted against
the budget as their decoded pixels, and lets go of them when it is closed.
design.md §7, "Images in a tool's result are shown when its block is
opened"; tests `tests/test_result_images.py`, `tests/result_images.test.js`.

## Tabs on one session ran out of memory — FIXED: cause, and both hardening items settled (2026-12-16, 2026-12-17)

Three tabs on "Unreal room 2" (s2) crashed with out-of-memory on 2026-12-16:
two on this machine (07:12, 19:44) and one on 192.168.1.186 (12:21), which
took the lobby tab with it. A hub started before `28cc4d1` sent every tab
the whole output file of each background agent that finished (`bg_complete`):
107 of them to s2 between 00:18 and 19:21, 1.18 GB in all, the largest 60 MB
of transcript with base64 screenshots. The page keeps each as text in a
collapsed `.tool-detail` block, and stays under its 2,000-message trim, so a
long-lived s2 tab held 670-740 M characters. What then ran out was not
orchestrator2's code: the TraceMind browser extension reads the whole page's
text (`innerText`, a clone run through Readability, four regex replaces) on
load, hide and unload before cutting it to 50,000 characters. Chrome's own
crash dumps show its `sanitizeText` in the failing stack (07:12) and the
`textContent` getter failing a 1.15 GB allocation with 14.7 GB committed
(19:44). Measured with a scripted fake socket: the old and the current page
both grow to 1.4 GB on the old hub's messages; the current page against the
current hub's capped messages (`read_task_output`) stays at 140-170 MB over
80,000 messages, with no other leak. So the cause is fixed by `28cc4d1` once
the hub is restarted and the tabs reloaded; reloading against the old hub
does nothing.

The two hardening items, settled:

* **The page bounded how many messages it kept, not how much text — FIXED
  2026-12-17.** `chat.js` `_addBgComplete` and `_addToolResult` put a
  result's whole text in a collapsed block. Now a result or a task's output
  longer than 1,000 characters stays on the hub (`kept`) and its block reads
  it a page at a time when it is opened, and lets go of it when it is
  closed: a live one from the session's text store, one from the history
  from the transcript, by the offset of its record. A page on a hub from
  before this keeps 64 K characters of anything sent whole. And the list
  counts the text it holds: past 8 M characters, the blocks opened longest
  ago close (not the one being read), then the oldest messages go, and a
  line at the top says how many. Measured on this incident's messages, the
  renderer went from 1,264 MB to 46 MB (69 MB on an old hub). The hub keeps
  the newest 64 MB of such texts a session; a lone surrogate in one is kept
  as U+FFFD (review). design.md §7, "A tool's output is
  read when its block is opened" and "The list is bounded by its text";
  tests `tests/test_kept_results.py`, `tests/kept_results.test.js`.
* **A tool's input was drawn into every block, opened or not — FIXED
  2026-12-17.** With the output kept on the hub, a tab's largest remaining
  part was every tool call's detail, drawn as it came: an Edit's diff (an
  LCS over its lines, then three elements a line on each side), a Write's
  content, a long command. Now a tool block draws its detail only when it is
  opened and lets go of it when it is closed, and an input field longer than
  1,000 characters stays on the hub until then (16% of 111,392 calls had
  one, 63% of the input's text). design.md §7, "A tool block's detail is
  drawn when it is opened"; tests `tests/tool_detail.test.js`,
  `tests/test_kept_inputs.py`.
* **The lobby and the session tabs it opens share one renderer — WON'T
  FIX, the user's decision (2026-12-17).** `lobby.js` `_openInTab` /
  `_focusOrOpen` call `window.open(url, name)` without `noopener`, so Chrome
  runs both in one process and one crash takes both. `noopener` would
  separate them, but `window.open('', name)` could then no longer find and
  focus a session's open tab. The user decided against the change; closed.

Outside orchestrator2: excluding its addresses from TraceMind's site access
on each computer removes the multiplier.

## Seven display options do nothing — KEPT: the user's decision (2026-12-17)

Decided 2026-12-17: the user chose to keep them -- the seven options below,
`/collapse-threshold` and `inline_all_tools` stay as they are, and the code
is left alone. What follows is the finding as it was made.

Found while looking for how the page draws tool output. These are parsed,
stored, and read by nothing (leftovers of the terminal orchestrator this
one grew from); README.md documents most of them as if they worked:

* `--show-full-commands`, `--show-tool-output`, `--show-tool-everything`
  (`Config.show_full_commands`, `show_tool_output`; read in `config.py`
  only).
* `--show-tasks`, `--show-edits` (`Config`/`State.show_tasks`,
  `show_edits`: set on the State, never read).
* `--ascii-only` (`Config.ascii_only`), and `state.mark`, the marker table
  it was for, which nothing calls.
* `--collapse-threshold` and `/collapse-threshold`
  (`State.collapse_threshold`): the command sets and reports a number and
  sends it in `state_updates`, but no page reads it; the chat's collapse
  has its own rule (two or more items after a boundary, one after a turn's
  end).
* `inline_all_tools` (`Config`/`State`), shown only in `/debug`.

The fix proposed was to delete them, with their README rows. It waited on a
decision because deleting a flag makes a launch that passes it fail
(`unrecognized arguments`): if a launch script or shortcut passes one,
they should stay accepted and be ignored, with a line in the log, instead.
`--show-tool-output`'s idea -- results drawn open -- would now mean every
long result read from the hub as it is drawn, against reading them when
opened.

## The tests deleted a real launch-error.log — FIXED (2026-12-17)

`tests/test_launch_errors.py`'s autouse fixture `_clean_log` deleted
`server.LAUNCH_ERROR_LOG` -- `launch-error.log` beside `server.py` -- before
and after every test, and its subprocess tests wrote there (and put a
`--log-file` of their own beside it). Run in the live tree, the suite
deleted the record a real failed launch left, which is what the file is
for. Now `ORCH2_LAUNCH_ERROR_LOG` names the file when set, and each test
points it, and the servers it starts, at a file in its `tmp_path`; a guard
test checks a failed launch there leaves the real record as it was
(design.md §10a). The other tests that fail a launch already pointed
`server.LAUNCH_ERROR_LOG` at `tmp_path` in-process.

## A background task's row sent its whole command in every update — FIXED (2026-12-17)

Found beside the next entry: `state_to_panels_dict` put each background
task's `command` -- the whole Bash command that started it -- into its row,
running or finished, so a long one went to every tab in every status update
for as long as the task ran (minutes to hours), and in a finished agent's
row for as long as the row was kept. Now a command longer than 1,000
characters goes cut, saying how much is left out, and opening the row reads
the whole from the task's own entry on the hub (kind `task-command`).
design.md §7, "A tool's row in the side panel is its summary line";
tests `tests/test_panel_rows.py`, `tests/tool_panel.test.js`.

## The side panel sent a running tool's whole input every time it was sent — FIXED (2026-12-17)

`state.state_to_panels_dict` put each running tool's `input`, and each
just-finished one's, whole into every panel broadcast -- every two seconds
while anything runs -- and `panels.js` showed it (`_toolDetail`, the title
attribute): a long Write or an agent's prompt went whole to every tab on
every tick (six calls of 1 M characters made each update 9.5 M). Now a row
is sent its header alone, each text in it cut to 200 characters
(`tool_manager.row_header`), and opening a row reads its input whole from
the hub, which holds it while the panel shows the call (kind `tool-input`).
design.md §7, "A tool's
row in the side panel is its summary line"; tests
`tests/test_panel_rows.py`, `tests/tool_panel.test.js`.

## The first JS suite of a full run can take minutes on a busy D: — runner FIXED; the slowness FIXED (2026-12-17)

In one full run (`pytest tests/`, with a `claude -p` review starting beside
it and the machine's video upscaling running) `tests/test_frontend_js.py`
reported `activity_collapse.test.js` timed out after 300 s, though the
`Popen` it waited on had exited (with 1) -- and what node printed was lost.
In the next full run the same suite, the first of the JS suites, ran for
minutes at 0.6 s of CPU, reading files at about 57 KB/s: node loading
jsdom's files from `node_modules` on D:, a spinning disk, which the other
work had at 960% busy. Alone, with the files in the cache, it takes 1 s.

* Fixed: the runner sent node's output to a pipe, and a pipe whose handle a
  process started meanwhile inherits stays open after node exits, so the
  run waited out its timeout and lost the output. It now writes to a file
  and reads it once node has exited (`_run`), as UTF-8.
* Fixed: a cold `node_modules` on a saturated D: made the first suite slow
  enough to near the 300 s limit. `node_modules` is now a junction to
  `%LOCALAPPDATA%\orchestrator2-node_modules\node_modules` on C:, the NVMe
  drive (design.md §10; `tools/npm_install.py` installs there). Why node
  exited with 1 that once is unknown: its output was the part lost.

## Scripts were served without a charset; the start's text-store clean had no test — FIXED (2026-12-17)

Found while building the text store (2026-12-16):

* `serve_static` sent scripts as `application/javascript`, with no charset,
  and `panels.js` holds literal non-ASCII characters (✕, …). A browser reads
  such a script in its page's encoding (here UTF-8, from `<meta charset>`), or
  a guess where a page says none, so it worked by the page's grace. Now
  `text/javascript; charset=utf-8`; the stylesheet's `text/css` was given
  the charset by Starlette already, and now says it itself. Tests in
  `tests/test_chat_page_policy.py`; mutation target `pagepolicy`.
* The hub's start deletes the text stores of hubs no longer running
  (`text_store.clean_stale`, from `lifespan`); the function was tested, its
  call from the start was not. `tests/test_text_store.py` now drives the
  start; mutation target `textstore-server`.

## Two small traps found with the tab crash — FIXED (2026-12-16)

* `tool_manager.summarize_tool_result`'s doc comment said "Extract and
  truncate", but the function does not truncate. Its callers do not want it
  to: the live chat is sent the whole result. The comment now says it is the
  whole text, and that a caller that keeps or sends it bounds it itself --
  which two do not (next entry).
* `bg_started`, `bg_complete`, `tool_use` and `tool_result` carried a field
  named `seq` (the task's or tool call's number) that `session_runtime._record`
  overwrites with the stream's sequence number. Nothing read it, so nothing
  was wrong yet; and the background panel's rows, which "dismiss finished"
  and a row's ✕ name by task and `seq`, come inside the panels snapshot,
  which `_record` neither numbers nor reaches into, so the dismissals were
  never affected. But the page's stream check (`app.js`) reads every
  message's `seq` as its place in the stream: one of these sent unnumbered
  (the hub-wide `broadcast`, which a bridge falls back to when the hub has
  no primary session) would have been dropped as already had, or moved the
  place a resume starts from to a task's number. Renamed `tool_seq` and
  `task_seq`; no page read the old field. Tests: `tests/test_task_seq.py`;
  mutation targets `taskseq-tools`, `taskseq-bridge`.

## A background agent's row "kept until dismissed" could be dismissed by the hub — FIXED (2026-12-16)

The hub kept what at most 16 background agents said (each agent's newest 200
texts within 64 KB, each cut at 16,000 characters), because every tab that
attached was sent all of it. Past 16 it made room by dismissing the oldest
finished row kept for what its agent said, with a note in the chat -- so a
row promised to stay until the user dismissed it could go behind their back,
its report with it. Now the hub keeps in memory only what each row draws (its
latest text cut to the row's three lines, and counts) and every text whole on
disk in the session's text store (`text_store.py`), which a row's list loads
a page at a time when opened; a tab that attaches is sent one small message
an agent. No count bounds what is kept, and only the user dismisses a kept
row. The bounds that remain are derived and said: the row's preview from the
stylesheet, a page (64 K characters) as a transport chunk. design.md §6, "What
a background agent says, in its row"; tests in
`tests/test_text_store.py`, `tests/test_bg_agent_texts.py`,
`tests/test_bg_agent_rows_kept.py`, `tests/bg_panel.test.js`.

## Every tool result was kept whole in the hub's memory, to read one path from — FIXED (2026-12-16)

`State.tool_history` (the last 200 tool calls) and
`SDKBridge._bg_agent_tool_uses` (up to `BG_AGENT_TOOL_USES_KEPT`, 256, of the
background agents' command calls) kept each call's whole `result_text`: a
`Read` of a large file, a build's output, a page's HTML. The only reader was
`_bg_task_history` -> `stated_output_path`, which wants the output file a
background launch's result names. So a session could hold hundreds of MB of
results it never read again. Now each record keeps `stated_output`, that path
or None, taken from the result as it comes, and the task's row reads it from
there. Found while answering the "Extract and truncate" comment above. Tests
in `tests/test_bg_stall.py` (failing before the fix); mutation targets
`keptresults-tools`, `keptresults-bridge`.

## A session's `/bell` set was lost on reopen, and a launch without `--bell` undid it — FIXED (2026-12-16)

`/bell` changed `state.bell_events` and nothing else: a session reopened from
the session list, by a hub restart or with `/resume` rang the hub's `--bell`
again. Worse, a launch that joined a running hub always handed over a bell
set -- `Config.bell_on`, the default when it was given no `--bell` -- and the
hub put it on the session it landed on, so relaunching an open session
silently undid its `/bell`. `/move` and the limit reopen carried the bell set
on a path of their own (`state.session_settings` read `bell_events` whatever
set them, and `limit_resume.SETTINGS` kept it), handing the hub's set on as if
it were the session's. Now the bell set is one of the session's own settings
(`state.OWN_SETTINGS`, `bell_on`), kept by its id with its model, effort and
thinking, with their rules: kept only when the session set it (`/bell`, or a
launch's `--bell` for it); a launch's own `--bell` wins over what was kept,
which wins over the hub's; a launch hands `--bell` over only when given
(`Config.bell_on_given`). `/move`, `/clear`, a trim and the limit reopen carry
it the same way as the model, and the limit record no longer keeps it. Tests
in `tests/test_settings_per_session.py`; mutation targets `ownsettings-cmd`,
`ownsettings-config` and additions to the `ownsettings-*` and
`settings-state` targets.

## Two writes of one session record off the event loop could land out of order — FIXED (2026-12-16)

`/autocompact` (and now `/model`, `/effort`, `/thinking`, a launch onto an
open session, and the merge of a session's kept settings) wrote the session's
record in a worker thread, not waited for (`save_session_compaction_soon`). Two
such writes a moment apart went to two threads, which can run them in either
order, so the record could be left with the earlier one. Found when a test of
`/model` then `/effort` then `/thinking` left the record with the model alone.
Now every such write goes through `session._off_the_loop`: one record write
at a time, and a write that a later request for the same record has overtaken
is skipped. Each record is left with the last write asked for it. Test:
`test_settings_per_session.py::test_of_writes_asked_for_one_record_the_last_is_what_it_keeps`.

## More code that nothing calls — FIXED (2026-12-16)

Found by a scan for top-level functions no other file names, while deleting
`tool_manager`'s `/show` helpers; left out of that batch, as asked, for a
batch of its own. Called by nothing at all: `server._try_shutdown_old_server`,
`session.list_sessions`, `session.session_cost_file`. Called only by tests,
which pin code the hub never runs: `config.model_cache_is_stale`,
`proc_guard.reaper_active`, `server._resolve_external_password` and
`wakeup_store.wakeup_file_for`. And configurability nothing sets:
`Config.panel_delay` and `Config.panel_grace` had no flag, so `panel_delay`
was always 0 -- every task's `first_shown_at` was set at once, and its None
branches never ran.

Fixed: each was traced to where it lost its last caller, and none was a lost
wire-up, so all are deleted. Nothing reaches any of them by name.

- `_try_shutdown_old_server`: a `--detach` launch on a busy port shut the old
  server down and took the port. 800f68c (2026-04-28) removed its only call
  on purpose -- the README was rewritten the same day to say a busy port now
  picks a free one -- and left the function behind. The central hub has since
  replaced the whole idea.
- `list_sessions`: never called, even in the initial commit; it came over
  from the single-file orchestrator. `list_sessions_for_project` does the job.
- `session_cost_file`: adb61a0 (2026-10-16) moved its callers onto
  `_session_record_file`, which the cost and compaction records share.
- `model_cache_is_stale`: f544fc1 (2026-09-22) replaced it on purpose with
  `model_list_source`, because "the cache has not aged out" had shown a
  41-minute-old list as live. Its tests now check `model_list_source`, which
  is what `/model` reads.
- `reaper_active`: unused from the day the module entered git. The hub ignores
  `install_process_reaper`'s result, and `breakaway_flags` reads the flag
  itself.
- `_resolve_external_password`: a copy, not a lost wire-up. 8572a6c
  (2026-09-07) moved `create_app` onto `_resolve_external_auth`, whose
  `.password` the middleware is given and which also logs the three states.
  The wrapper stayed for one test. That test's precedence cases (flag over
  environment, an empty flag is none) now run against `_resolve_external_auth`,
  as `test_external_access_policy.py` does: the property was not covered
  anywhere else.
- `wakeup_file_for`: c6315e3 (2026-10-21) moved the wakeup files into
  `RecordStore`, and with that its callers inside `wakeup_store`. The tests
  that damage a record on purpose now ask the store for its path.
- `panel_delay` / `panel_grace`: 1994780 (2026-04-28, day one) removed their
  flags on purpose, with the other panel flags, when the web page got panels
  of its own. They are now `tool_manager.PANEL_GRACE_S` (10 s from when a
  task or tool started), and `first_shown_at` is gone with its None branches.
  `/debug` no longer reports `panel_delay`. The tools panel's grace, untested
  until now, has `tests/test_panel_grace.py` and the mutation target
  `panelgrace`.

## `/thinking off` was lost by `/move` and by the reopen after a usage limit — FIXED (2026-12-16)

Both carry what a session runs with to the runtime they open -- its model,
effort, Claude Code binary and bell set (`state.session_settings`, the limit
record's `SETTINGS`) -- but not `State.thinking_enabled`, which `/thinking`
changes: a session with thinking turned off went on with it on in its copy,
or when the hub reopened it after its limit reset, as the hub's
`--no-thinking` had it. Found while carrying the model and effort for
`/move`. Fixed: `thinking` ("on"/"off") is one of the settings, and
`_create_runtime(thinking=)` sets `no_thinking` from it (anything else keeps
the hub's). `tests/test_session_settings.py`, `tests/test_move_stops_original.py`,
`tests/test_resume_after_limit.py`; mutation targets `settings-state`,
`settings-server`, `limitresume-server`.

## `tool_manager`'s `/show` and summary helpers are called by nothing — FIXED (2026-12-16)

`get_tool_detail` (the old TUI's `/show t<seq>|b<seq>|k<seq>`) with its
helpers (`_parse_show_tokens`, `_get_recent_each_type`, `_bg_entry_index`,
`_tool_detail`, `_bg_detail`, `_thinking_detail`), and `get_active_tools_summary`,
`get_tasks_summary`, `get_bg_tasks_summary` and `get_todos`, are called from
nowhere: orchestrator2 has no `/show` or `/bg` command. Found when a review
asked what bounding `State.current_turn_bg` did to `/show b<seq>`. Fixed:
deleted, and with them what only they read -- `State.thinking_history`
(up to 200 thinking blocks, kept for `/show k<seq>`) with
`register_thinking` and `next_thinking_seq`, whose number went out in each
`thinking` message and was read by no page, and `State.current_turn_tool_seqs`
(for `/tasks`). No test or mutation target named any of them.

## Every background task a session ran was kept until `/clear` — FIXED (2026-12-16)

`State.current_turn_bg`, despite its name, was never cleared by a turn: each
task's entry was put there when it started and kept after it ended, to tell
its end from the duplicate end the CLI sends a moment later
(`complete_bg_task`, `_announce_bg_completion`). Only `/clear` emptied it, so
a long session kept an entry for every task it ever ran (a hub has seen
thousands in a day). Found reading who keeps an ended agent's type for
`--verbatim-agent-reports`. Fixed: the 256 tasks that ended last are kept
(`BG_TASKS_ENDED_KEPT`), a running one always, and an agent that ends again
under its old id counts as ending last. A task a reconnect took out of the
registry without an end counts as no longer running (review, the same day). `tests/test_bg_task_fields.py`;
mutation target `bgended`.

## A background agent that ended quickly showed no reply in its row — FIXED (2026-12-16)

A finished background task's row in the chat shows what it wrote; for a
background agent, its last reply, read from its transcript (the task's output
file). Measured against 2.1.321 while building `--verbatim-agent-reports`:
the `task_updated` that ends an agent names no output file, and the
`task_notification` that does comes a millisecond later as its duplicate,
which is ignored (the hub log shows every agent completing "via
task_updated"). So the row read the file the task's start had stated, and
`bg_stall.stated_output_path` knew only a shell's wording ("Output is being
written to: …"), not the agent's launch ("output_file: …"). The file was
known only once the stall probe had searched it out, which runs every 15 s
at most: an agent that ended before that showed no reply. Fixed: the launch's
wording is read too, so the row has the file from the agent's start.
`tests/test_bg_task_output.py` (the measured sequence, through the bridge),
`tests/test_bg_stall.py`; mutation target `bgstall`.

## `/move` does not take the session's model or effort to the copy — FIXED (2026-12-16)

`_move_carry` (server.py) reads the queue, wakeup, background tasks, name,
labels, API key, compaction and `--resume-after-limit` off the original, and
`_do_move` passes them to `_create_runtime` -- but not `state.model` or
`state.effort`, and nothing keeps them per session. So a session switched
with `/model` or `/effort` and then moved goes on in the copy on the hub's
`--model`/`--effort` (or the CLI's default), without saying so. Found while
checking which model a moved copy is shown the weekly Opus limit for. The
user confirmed the copy should keep them. Fixed: `/move` carries what the
limit reopen already kept -- model, effort, Claude Code binary (which goes
with the model) and bell set -- from one place, `state.session_settings`, to
the copy and to the original a failed move reopens; "auto" says a session has
no model or effort of its own, so the copy does not take the hub's. A model
the destination account cannot use is let go of on the first turn the API
refuses, with a warning in the tab, and the turn run again on the account's
default (`SDKBridge._let_go_of_refused_model`). The other paths that open a
session from another were checked: the limit reopen keeps them (its record);
reconnects keep the State; `/resume`, `/cwd` and the session-picker TUI's
copy open a session of its own, on the hub's settings, as a session reopened
from the list or after a restart does (a hub restart keeps none of a
session's State). `tests/test_session_settings.py`,
`tests/test_move_stops_original.py`, `tests/test_model_refused.py`.

## A test of when a limit stopped the session could not fail — FIXED (2026-12-16)

`test_resume_after_limit.py` checked that `limit_stop_in`'s `hit_at` is the
first report of a run of limit errors, "not the last retry", with
`pytest.approx(NOW - 800)` against a retry at `NOW - 590`. `approx`'s default
tolerance is relative (1e-6), which at epoch times is some 30 minutes, so the
two compared equal and the test passed whichever it got; no mutant covered the
line either. Found writing the same kind of assertion for the `/move` limit
fix. Fixed: the two epoch comparisons there are absolute (`abs=0.01`), and
`limitresume-module` has the mutant that takes the last retry's time, caught
now and not before. No other `approx` in the suite compares epoch times.

## A prompt run under a usage limit was called "worker may be wedged" — FIXED (2026-12-16)

Reported: "two out of two or so times I /move'd a session to a new account and
then told it to continue there, it took a few seconds, then I got 'The server
accepted your prompt but this session never started running it — its worker
may be wedged …', and then the message worked anyway eventually." Not a
queued prompt behind a slow connect, as first guessed: a runtime is
`connecting` from its start, and a prompt sent then is acked `queued`. The
hub log and the copy's transcript for the 05:14 move show the prompt taken at
once (`run_turn start` 05:15:17.538; the CLI's enqueue 10:15:17.542Z) and the
model's first message 17 s later (10:15:34.596Z). Meanwhile the copy held the
old account's weekly limit (the entry below), and the status bar ranks "rate
limited" above "working", so it read "rate limited · resets Dec 20 5:00pm"
throughout; the tab took its busy state from that label (`busy_class`), saw
nothing start, and at 8 s called the running turn wedged. A live limit did the
same to any prompt sent into it, left the stop button down during such a turn,
and drew a prompt typed then twice (once here, once when the hub sent it from
its queue). Fixed: the status carries the hub's own `busy` and `connecting`,
which the tab reads instead of the label (and reads the label from a hub that
sends neither: one still running from before the update serves the new page);
an `enqueued` prompt whose session is connecting at the deadline waits for
the connect, then gets the usual 8 s and, if nothing ran, is reported as not
started since the connect rather than as a wedged worker (before, `connecting`
counted as started, so a session that came out of a connect without running
the prompt was never reported); and a watch ends when the tab attaches to
another session. design.md §7,
"A sent prompt is tracked by id"; tests in `reconnect_on_show.test.js`,
`test_prompt_ack.py`, `test_shutdown_status.py`; mutation targets `watchdog-*`.

## A session moved to another account kept the old account's usage limit — FIXED (2026-12-16)

Reported: after a `/move` to another account, the status line still said
"rate limited · resets dec 20 5:00pm", the old account's weekly limit. Seen
in the hub log and the copies' transcripts: "Opal Studio banner Alice
round-trip" (05:14, `.claude-account-b` → `.claude`) and "Unreal room 2"
(00:18, the same) both moved from an account stopped by its weekly limit, and
each copy's transcript ends in the CLI's `<synthetic>` "You've hit your weekly
limit · resets Dec 20, 5pm". The copy's open (`_read_open_tail` →
`_limit_on_open`) took that for its own: the State was rejected; with
`--resume-after-limit` on (which `/move` carries) a resume would have been
armed for the old account's reset, and with it off the copy was told
`/resume-after-limit on` would carry it on. The stale rejection also caused the
false "worker may be wedged" above. Fixed: every copy (`/move`, the session
picker) records which accounts its transcript was written in
(`session.note_copy`, carried copy to copy), and every open sets aside a
limit reported in another account (`limit_stop_in(elsewhere=)`). The hub
keeps the limits it saw its sessions stopped by, per account and window,
past the session that reported one, until the reset, a later word from a
session it would stop, or a `/login`; a session is shown the one that would
stop it (a weekly Opus or Sonnet limit only on that model) while its own word
is older -- display only (`State.account_limit`), so nothing resumes on it.
So the copy shows the new account's own limit when the hub knows one, and
idle otherwise. design.md §8, "The old account's usage limit stays behind";
`tests/test_move_account_limit.py`; mutation targets `movelimit-*`.

## Every broadcast was encoded once per tab, and once more for the replay — FIXED (2026-12-16)

Seen while measuring the 60 MB `bg_complete` hang below: each tab's writer
(`ws_channel.ClientChannel._run`) serialised its own copy of every message,
and `SessionRuntime._record` serialised one more only to measure it for the
replay buffer; the status ticker serialised each snapshot once more (sorted)
for its change check. Five encodings of every message on a session with four
tabs, all on the event loop. Fixed: a message is queued as a
`ws_channel.Outgoing`, which makes its text once; every tab, the replay's
measure, a resumed tab and the ticker's check use that text (design.md §5).
Compression cannot be shared: each socket's deflate keeps its own window
(context takeover), and websockets takes no frame compressed already.
`tests/test_broadcast_encoding.py`; mutation targets `encode-channel`,
`encode-runtime`, `encode-server`.

## A background task never seen to start was drawn twice when it ended — FIXED (2026-12-16)

Found by the review of the hang fix below. A task's end comes twice, as a
`task_updated` patch and as a `task_notification`; the second is a duplicate
because `complete_bg_task` recorded the first. For a task the bridge never saw
start (one that outlived a `--resume`) nothing recorded it, so each message
drew its own "Background task completed" row, and read its output file again.
`_announce_bg_completion` now keeps the last 64 such ids
(`_unknown_tasks_ended`); `tests/test_bg_task_output.py`, mutation target
`bgoutput-bridge`.

## A tab kept every tool block it ever drew alive — FIXED (2026-12-16)

Found reading `chat.js` while measuring the hang below. `_toolBlocks`, which
pairs a tool result with its tool's block, was emptied only by `clear()`, so a
long-lived tab kept every tool block it had drawn, and the result text in it,
after the trimmer had removed it from the page: `max_dom_messages` bounded
the DOM but not the memory. Fixed: the trim lets go of what it removes
(`_forgetToolBlocks`); `tests/hidden_window.test.js`, mutation target `chat`.

## A finished tool or background task broke the side panels — FIXED (2026-12-16)

Seen in the console of a tab on "Unreal room 2" while measuring the hang
below: `TypeError: s.replace is not a function` at `panels.js _esc`, from
`_renderBg`, on every status update. The hub sends how long a finished tool
or background task ran as seconds, a float (`state_to_panels_dict`), and the
panel escaped it as text. For as long as any finished row was in its grace
period, its panel kept the row drawn as running (the signature was saved
before the throw), and the queue and plan panels, drawn after it in the same
update, were not drawn at all. The tests passed strings ("0:40") where the hub
sends numbers. Fixed: `_ranFor` writes the seconds as the page's clock
("0:01:15"); `tests/bg_panel.test.js` now loads `util.js` as the page does,
uses numbers, and checks the panels after a finished row.

## Each finished background agent froze the hub for seconds — FIXED (2026-12-16)

Reported in "Unreal room 2": "the webpage keeps hanging for a few seconds at a
time". Measured with a probe polling `/api/ready` every 100 ms and py-spy dumps
taken during the stall: at 07:09:11, when the session's background agent
finished, the hub's event loop stopped answering for 4.8 s, every dump in
`websockets ... permessage_deflate.encode` under `ws_channel.ClientChannel._run`.
Two instrumented tabs on the session each received one 60.5 MB `bg_complete`
message and spent 0.8 s of main thread on it (receive, `JSON.parse`, then
`_addBgComplete`'s regex passes and `innerHTML`). No other stall in 25
minutes of probing, and a long-lived tab with 1,840 messages (41k elements)
lays out in 12 ms: neither the DOM nor the history replay was the cause.

The message was the agent's output file, which for a background agent is its
whole transcript: 60 MB, 125 lines of base64 screenshots, growing each time
the agent was resumed (ten completions since 05:57). Both completion handlers
read the whole file on the event loop (the duplicate one too) and sent it to
every tab on the session, where the hub serialised and compressed it once per
tab (~1.2 s each); a message that size also empties the session's 4 MB
replay buffer, so a tab that reconnected after it reloaded its whole history.

Fixed in `tool_manager.read_task_output`, read in a thread and only for the
first completion: an agent's row shows its last reply; any other task's
shows its last 64 KB, saying what is left out (design.md, "What a finished
background task's row shows"). The next stall says itself in the log:
`loop_watchdog` logs a loop silent for 1 s with its stack, and `ws_channel`
logs a message over 4 MB with its type (design.md §5).

## `tools/mutate.py` crashes on a mutation name the console cannot print — FIXED (2026-12-16)

`sweep` prints each mutation's name to stdout, which on this machine is
cp1252 when it is a pipe or a file; a name with "✕" or "✓" raised
`UnicodeEncodeError` halfway through a sweep and lost its summary. The
suggested `errors="backslashreplace"` would only have printed the name as
escapes. Fixed: run as a program (`cli`), the tool writes stdout and stderr as
UTF-8, which encodes every name. Its other output path had the mirror fault: a
failing baseline's output, which a Python suite writes to its pipe in cp1252,
was decoded as UTF-8, so an em dash came out as U+FFFD; it is now decoded as
UTF-8 and, failing that, in the locale's encoding (`_decoded`). The lossy
`_print_safely` went with it. Its file reads and writes were already bytes
with explicit UTF-8. `tests/test_mutate_tool.py` (the tool run as a process
with stdout a cp1252 pipe; a cp1252 baseline failure); mutation target
`mutate-tool`.

## What the CLI sent just after a turn's result was lost — FIXED (2026-12-15)

A turn of ours stops reading its queue at its result but holds the stream a
moment longer while it books the turn; the dispatcher kept filing messages
into that queue, which the next turn's start discarded unread. A background
task that ended in that moment kept its row "running" for good -- likely part
of the "background tasks that never end" rate (design.md) -- the CLI's next
turn lost its `init`, and its "idle" was only noted. Found by the second
review of the background-agent batch (Fable, "altitude"). Fixed by keeping
what comes after the result and handing it to the between-turns path, in
order, once the turn lets go (design.md, "What comes after a turn's result").

## A background agent held its session "working", and Ctrl+C left it so for good — FIXED (2026-12-15)

Reported from two sessions. "Unreal room 2" (2026-12-15): a background agent's
`browser_evaluate` hung on an endless loop in its own test page (04:05-04:35,
until the CLI's 1800 s MCP idle timeout), then its `browser_close` hung too
(04:35-05:04). The session read "working" from 04:00:20 to 05:04:20 with the
user's prompt held ("queued prompt held: a turn is under way"); Ctrl+C at
05:04:18 stopped the agent, and the session then read "working" for good, the
prompt still held. "Good Photons c" (2026-12-14 02:28-02:34): an agent the
session had just launched streamed for 94 s; the first Ctrl+C stopped it, the
seven after it said "Interrupting…" and nothing else, and after a reload the
page showed the turn's closing report under a status still "working", with
no prompt going out.

Causes (design.md, "A background agent's messages are not a turn of the
session" and "Ctrl+C on a ghost turn the CLI is not running"): the CLI
streams a background agent's messages on the session's stream, naming the
Agent tool use, and the hub took them for a ghost turn. When an interrupt
stops the agent, the CLI says "idle" and only then sends the agent's last two
messages, which opened a second ghost turn that no result or state change
would end; and an interrupt of a ghost turn had no bound on waiting for a
result. The reload showed different text because the session's history does
not have the agent's work (it is in the agent's own transcript). The same
mechanism held every session "working" for as long as any background agent
of its worked.

Fixed by taking a subagent's message whose parent tool use is not running out
of the session's stream (its tool uses still kept, for the jobs it starts),
taking a CLI that waits silently for its background agents for idle after
`TURN_END_SETTLE_S` (its next `init` still a turn of its own, and a turn of
the CLI's held open from its `init` to its result), opening no turn for a
message after the CLI's own "idle", and closing an interrupted ghost turn the
CLI has no turn open for once it has gone quiet for `INTERRUPT_QUIET_S`. The
agent's row in the background panel shows its current step and stops it
(`stop_task`). The log now has every interrupt and every word the CLI says
about its state, which the diagnosis had to infer from "queued prompt held"
lines.

## A background agent's row vanished at its launch, and MCP results were drawn empty — FIXED (2026-12-15)

`summarize_tool_result` read a tool result's content blocks only as objects
with `.text`, but the SDK passes the CLI's blocks on as dicts. An Agent
launch's result ("Async agent launched…") therefore read as "", so
`complete_tool` took it for a finished agent and dropped the agent's row the
moment it was launched (15f1646's fix was tested with a string, which the CLI
does not send): no progress, no stall watch, no "bg wait", and none of the
gates background work holds. Every MCP tool result was drawn empty in the
live chat the same way. Fixed: text blocks given as dicts are read.

## Another machine on the `D:` share could not start: agent-comms was "missing" — FIXED (2026-11-15)

Logoplex3 reaches this tree through a `D:` mapped to `\\Logoplex4\D`, and so
runs Logoplex4's `D:\python314`. There, agent-comms is an editable install
(`pip install -e ../agent-comms`), and setuptools' finder,
`site-packages/__editable___agent_comms_1_0_0_finder.py`, had recorded the
package under the resolved UNC name `\\DESKTOP-T84VAT6\D\...` (the name `D:`
resolved to when it was installed; see the stall-probe entry below). That host
name is not reachable from Logoplex3, so `import agent_comms` failed and the
pre-flight refused to start. The finder's `MAPPING` was edited back to
`D:\visual studio projects\agent-comms\agent_comms`, which is right on every
machine that sees the share as `D:`. **A future `pip install -e` of agent-comms
will write the UNC form again**: re-edit the finder afterwards, or install it
non-editable.

The failure was also silent under `--detach`: the pre-flight printed to
stdout, which the `--detach` parent discarded, so the log said only "server
shut down". It now reports on stderr and through `_report_launch_failure`, and
the parent captures both streams (design.md §10a).

## The stall probe looks for a `D:` session's output under the UNC name — FIXED (2026-12-15)

Fixed with a wider one: by 2026-11 the CLI no longer named the folder after the
cwd at all (current builds use an opaque hash), so the probe found no output
file for *any* session, and every background agent's row read "no output for
N m" while it worked. The probe now reads the path a task's starting tool
result states, and for a task whose result states none searches every
project folder for the session and task id, never computing the folder from
the cwd; design.md, "Background tasks that never end". An agent's row is kept
honest by its progress messages, which were recorded but never read. The
original report:

`bg_stall.task_output_path` resolves the session's cwd (`Path.resolve`) before
turning it into the CLI's project directory name. On this machine `D:`
resolves to the loopback share `\\DESKTOP-T84VAT6\D`, so a session started in
`D:\visual studio projects\backup` is looked for under
`claude/--DESKTOP-T84VAT6-D-visual-studio-projects-backup/`, while the CLI
writes it under `claude/D--visual-studio-projects-backup/` (both exist side by
side in `%TEMP%\claude`; the CLI keeps a cwd as given). So the probe that
notices a stalled background task finds no output file for any `D:` session
here. `tests/test_bg_stall.py::test_the_output_path_matches_the_cli_layout`
fails on this machine for that reason, on `HEAD` as well. The likely fix is to
stop resolving (`os.path.abspath` keeps the drive letter); first find out why
it resolves at all: a junction such as `D:\bl` may be the reason.

## Three tests fail on a slow or long run — OPEN (2026-10-21)

All three fail on `HEAD` as well; found by a full run from the loopback share,
which took 2 h 20 min.

* `tests/test_resume_after_limit.py` (9 tests) computes `RESET = int(NOW) +
  3600` once, at import. A run that reaches them more than an hour after
  collection starts finds the reset in the past, and the bridge (correctly)
  schedules from the clamp instead. They pass when run alone. Fix: compute the
  reset inside each test, or in a fixture.
* ~~`tests/test_stale_sources.py::test_the_check_is_cached`~~ — FIXED
  (2026-11-15, 923b020). Not the test: `stale_sources()` stamped its cache
  with the time before the scan, and a scan over the share (a `resolve()` per
  loaded module, 3-5 s) outlasted the 10 s TTL on a slow run, so the entry was
  stale as it was stored. It is now stamped after the scan, resolved paths are
  memoized, and the scan runs off the event loop.
* `tests/test_model_list.py::test_a_hanging_api_does_not_hang_the_command`
  (blocked 53 s against a 2 s budget) and
  `::test_a_second_show_moments_later_does_not_refetch` (fetched twice) fail
  on this machine on a quiet run too, outside the full suite. Not yet
  investigated: 53 s is far beyond any load, so this may be a real defect in
  the budget rather than in the test.

**Moved here (2026-12-21):** the first item is fixed too (8a9093e,
2026-10-22: `test_resume_after_limit.py` takes the reset as each test
starts). The third, the two `/model` tests, has not failed since and was
never explained; it is open in known-issues.md, "Two `/model` tests failed
on a slow run and on a quiet one, and nobody found why".

## ⟳ Restart restarted nothing for three weeks — FIXED (2026-11-14)

From 1f013a6 (2026-10-21) to f2acf42 (2026-11-14), POST `/api/restart` was
handled by `_with_launch_cwd`, a helper written between the route's decorator
and `api_restart`. Every request got a 422 for the helper's missing
arguments. The lobby counted anything but `ok: false` as success, so it
showed "restarting…", polled `/api/ready`, got an answer at once from the hub
that never stopped, and reloaded. Every "restart to pick up the change" in
those weeks kept the old code running, and the stale-code band in the lobby
said so to nobody who believed it. Found by a code review of the `--resume`
picker work.

Fixed in three places. The decorator is back on `api_restart`.
`_check_handler` makes `_route` and `_ws_route` refuse a handler that is not a
public `async def`, which is what a helper is, at import. And the lobby takes
only `ok: true` from a 2xx as a restart under way, reporting anything else,
the status included (`tests/lobby_restart.test.js`, mutation target
`lobbyrestart`).

## A halt nobody was left to lift told every new session to stop — FIXED (2026-10-21)

Lane-F raised a machine halt for a PC migration on 2026-10-17 and moved with
SlateOS to the new PC; the halt was never lifted here, and for four days every
new session opened to the same "HALT … stop taking new work" prompt (20
deliveries). Lifted by hand on 2026-10-21. Three defects made it hard to see
and to clear: the prompt never said how old the halt was or that its raiser
was gone; nothing outside the CLI listed halts; and both commands the prompt
and `check-halt` printed were wrong somewhere: `python tools/agents.py` is a
relative path that exists only in this project, and `check-halt`'s bare
`agents.py lift` takes the repo scope by default, so it lifts nothing when
the halt is machine-wide. Every lift offered is now one halt, by id
(`agents.py lift --id N`). See design.md §9a, "A halt nobody is left to
lift". Tests: `tests/test_halt_surfacing.py`, `tests/lobby_halts.test.js`;
mutation targets `halt-server`, `halt-lobby` (and, since the code moved to the
agent-comms package on 2026-10-22, `halt-comms`, `halt-prompt` and `halt-cli`
there).

## `--resume` refused a session in another directory when `--cwd` was given — FIXED (2026-10-21)

> "this contradicts what you said earlier, that a resume can be done from any
> folder or account"

A launch with `--cwd "D:\visual studio projects" --resume "OS A c"` stopped
with "No session in D:\visual studio projects is called 'OS A c'", naming the
one session of that name, in `C:\visual studio projects\os`, and saying to
resume it with that `--cwd`. `_settle_launch_resume` followed a session to its
own directory and account only when the launch had chosen neither, and a
launcher passes `--cwd` every time; an account from `CLAUDE_CONFIG_DIR`
counted as chosen too. `/resume` in a tab passes neither, which is why it
worked from anywhere. The refusals protected nothing: the CLI resumes a
session only in its own directory, under its own account. Now a launch always
follows it there and says so. Between several sessions of one name, the
launch's account and then its directory choose. Tests: `tests/test_launch_resume.py`;
mutation target `launchresume-server`.

## A session locked out by a usage limit read "idle" — FIXED (2026-10-21)

`run_turn` clears a rate-limit rejection on the first `AssistantMessage` of a
turn, as proof that the API took the request (the 2026-07-22 fix for a stale
"rate limited" after `/login`, below). When a usage limit stops a turn, the
CLI sends the `RateLimitEvent` that sets the rejection and its reset time, and
then, a moment later, its own synthetic message ("You've hit your session
limit · resets 9pm", `model: "<synthetic>"`, `error: "rate_limit"`). That
message counted as the API taking the request, so the rejection and its reset
time were wiped as soon as they arrived. The status bar showed "rate limited"
for a moment and then "idle" until the reset, and nothing held the reset time.
Every later hit left it that way: the CLI sends the event only when its limit
state changes. Found while building `--resume-after-limit` (design.md §6h),
which needs that time.

Fixed by `SDKBridge._note_assistant_message`, which clears the rejection only
for the model answering: never for one of the CLI's own messages
(`_is_synthetic`, a `<synthetic>` model or an `error` -- the first version
excluded only the limit message, so a background task's turn failing on
"API Error: Connection error" would still have cleared it, as the review
found). It runs on the ghost-turn path too, which never cleared a stale
rejection at all.
`tests/test_resume_after_limit.py::test_the_limit_message_does_not_wipe_the_rejection`
fails with `'allowed' == 'rejected'` when the old behaviour is put back
(mutation target `limitresume`).

## A loop's wakeup record was left under the session's old id — FIXED (2026-10-21)

`wakeup_store` keys a loop's record on the session id, and every clear names
the current one. The rolling context trim (`--max-context-tokens`) gives the
session a new id, so a loop armed before a trim left its record under the old
id: nothing cleared it, and the next hub start reopened the *old* transcript
and fired the loop there -- a second agent on stale history in the same
working tree. Found by the review of `--resume-after-limit`, whose records had
the same flaw. Both now move with the id (`record_store.RecordStore.rekey`,
from `SDKBridge._take_session_id`). Test:
`test_a_new_session_id_takes_the_schedules_with_it`; mutation targets
`limitresume` (both moves) and `recstore`.

## What the CLI tells the model on resume was never shown — FIXED (2026-10-21)

Reported: the lost-task notice said the session "is told along with the next
prompt it gets", and that prompt's "You" line showed only what was typed. The
CLI writes its report as a `<task-notification>` with `queueTranscriptOnly`
into the conversation on resume, and it reaches the model with the next
request; history dropped every `<task-notification>`, and nothing showed it
live. Now drawn as an injected prompt, live after the first prompt (or ghost
turn) after a resume, and in history (design.md, "Background work that died
with the session"). `tests/test_carried_notifications.py`; mutation targets
`carried`, `carried-history`.

## `--resume`'s "pick one by id" said it needed --cwd and --config-dir — FIXED (2026-10-21)

When several sessions shared a title and the launch had fixed neither
directory nor account, the list ended "Resume one by its id (--resume <id>),
with the --cwd and --config-dir it needs." An id is followed to its own
directory and account in that case, so no flag is needed; it now says so
only when one was given. Found while making `/resume` use the same resolver.

## `/loop`'s messages went to every tab of every session — FIXED (2026-10-21)

`_handle_loop` in server.py sent "Wakeup loop stopped" and "armed" with the
module-level `broadcast`, which reaches every tab connected to the hub, in
every session. design.md §2 counts cross-session leakage as a bug. It now uses
the session's own broadcast (`bridge.broadcast`, which is `rt.broadcast`). The
tests in `tests/test_loop_control.py` that check the channel used to patch the
hub-wide `broadcast`, so they passed against the leak. They now watch the
session's broadcast, and five of them fail when the hub-wide one is put back.

## A deferred `/model` can lose a finished background task's notification — FIXED (2026-10-23)

Fixed differently from the plan below. Nothing is sent to the CLI while it says
"running", and the CLI says so within 80 ms of a task's end (design.md, "A turn
the CLI runs by itself is a turn from the moment it says so"). So the
`bg-all-done` flush finds `_reconnect_blocked()` true, and the deferred switch
is applied when the CLI says "idle", after the task's turn: `_on_cli_idle`
wakes the worker for it, and `_flush_deferred_reconnect` checks again after
its announcement. A switch typed during one of the CLI's own turns is deferred
the same way (`_reconnect_or_defer`). Pinned by `tests/test_cli_turns.py`.
The original report follows.

`/model`, `/effort` and `/thinking` issued while a background task runs are
held by `_reconnect_or_defer` and applied by `_flush_deferred_reconnect`. One
of its call sites is the `bg-all-done` wakeup in `_await_next_prompt`, which
fires the moment the last task finishes. That is when the CLI is about to start
a turn of its own to deliver the task's `<task-notification>` to the model. It
has not said `running` yet, and `state.busy` is still False, so the reconnect
goes ahead. The new CLI resumes with `CLAUDE_CODE_RESUME_INTERRUPTED_TURN=0`,
and the notification, which lived only in the old CLI's memory, never reaches
the model. An autonomous session waiting on that task then stalls with nothing
running.

Found by the second review of the compaction change, whose first design
restarted the CLI at the same point (see the FIXED entry below). The fix there
is the fix here too: apply a deferred reconnect in `run_turn`, after
`_await_interrupt_settled` and `_await_ghost_settled`, just before the prompt
is sent, under the same conditions as `_apply_compaction_before_turn`. Then
the `bg-all-done` and `_between_turns` flushes go, and the prompt still runs
under the new settings. `tests/test_reconnect_bg_tasks.py` pins the current
flush points and would change with it.

## The context count was a running total, so `--auto-compact` compacted every few turns — FIXED (2026-10-21)

`state.context_tokens` was taken from `ResultMessage.usage` (falling back to
`model_usage`) by `extract_context_tokens` (state.py), at sdk_bridge.py's two
`ResultMessage` handlers. The CLI builds that `usage` by adding up every API
call's usage (`accumulateUsage` on each `message_stop`, QueryEngine.ts in
claude-code-mod); `model_usage` is a total for the whole session. The figure
grew with the number of API calls, not with the size of the context. The
log's `compact_boundary received: ... pre_tokens=` showed that figure (see
below) and reached 110,583,841 on 2026-10-20, far beyond any context window.

Consequence: with `--auto-compact --compact-at 300000`, as the SlateOS lanes
ran from 2026-10-12, the count passed the threshold after nearly every turn.
The check near the end of the turn loop then sent `/compact` every
`compact_cooldown_turns + 1` (4) turns, however small the context really was.
The `--max-context-tokens` trim read the same count, and the status bar showed
it. The CLI's own auto-compact still ran at its default threshold too.

A second bug in the same place: the `compact_boundary` handler read
`msg.compact_metadata`, but the SDK's `SystemMessage` has only `subtype` and
`data`, so the metadata was never found. Every boundary was logged and shown as
`trigger=sdk`, with orchestrator2's own count in place of the CLI's
`pre_tokens`.

> "Want me to make that change?" — "yes"

Fixed by letting the CLI do the compacting (design.md, *The CLI does the
compacting*). A session with auto-compact on starts its CLI with
`CLAUDE_CODE_AUTO_COMPACT_WINDOW` = compact_at + 33,000, plus
`CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` below 67k (`config.compaction_env`). A
change restarts the CLI just before the session's next turn. orchestrator2's
own check, its cooldown and `--compact-cooldown-turns` are gone. The count is
now the main thread's latest API call's input (`state.call_context_tokens`),
and the boundary reads `msg.data["compact_metadata"]`.
`tests/test_cli_compaction.py`; mutation target `compaction-bridge`.

Checked against the real CLI 2.1.280 the same day.
`ClaudeSDKClient.get_context_usage()` reported `autoCompactThreshold` 300,000,
160,000 and 950,000 for those thresholds, and 967,000 for anything above.
Below 67k it reports 67,000, because that report leaves out the percentage
override, but the trigger applies it. Run with `--debug-to-stderr` on Haiku
with a threshold of 40,000, the CLI logged `autocompact: ... level=compact`
once the context passed 40k, and compacted (`trigger: auto`) every second
turn after that.

Still to know: the constants are Claude Code 2.1.280's. If a later CLI changes
its formula, the threshold drifts silently. `get_context_usage()` is the way
to check, within the limit above. It costs count-tokens API calls, so nothing
calls it routinely.

## A launch that did not choose its session renamed it — FIXED (2026-10-21)

Found 2026-10-20, checking SlateOS after its move to a new PC. Six lanes were
launched from one directory with `--agent-name Lane-A` … `Lane-F`, no
`--resume`, and all on account C, which holds only Lanes E and F. Each launch
continued the directory's most recent session, Lane E's or Lane F's,
whichever had last been written, and gave it its name. Lane E's session went
through Lane-E, -A, -B and -C to Lane-D. No message or halt for Lane E could
reach it, and Lanes A–D were never opened. Nothing said so: the hub logged
nothing about a launch that landed on a session already open.

> "do 1" (refuse a launch that would replace a session's agent name)

Now a launch without `--resume` that reaches a session already named
something else is refused. The message names the session it reached and that
session's name, and says to use `--resume`. The refusal stops the launch
instead of falling back to a server of its own, which would have done the
same thing in a second hub. A launch that is about to start its own hub
checks the session it would open the same way. With `--resume`, a name
renames the session on purpose, as before. design.md §9a.

A session with no agent name but a title a person gave it (`/rename`) counts
as named too (asked for 2026-10-21, "fix the remaining gap"). Its title is
its `ListAgents` name, and naming it would rename that title.

### What became of a launch was not in the log

Earlier the same evening, the same six launches ran with `--resume "OS A"`
… `"OS F"`, all through the account-C launcher. Four were refused before they
reached the hub, because those titles were on other accounts. The reasons
went to `launch-error.log` and a dialog. `orchestrator2.log` showed each of
them only as "log file opened" and "server shut down". Now every launch
writes what became of it to the `--log-file`, and only there, since its
console says so already. The hub logs one line per `/api/session/launch`
saying what it did. design.md *Central-hub reuse*.

## A session resumed from another directory started its CLI in the old one — FIXED (2026-10-10)

Found while fixing the picker's restart. `/resume <id>` in the primary tab,
and a session chosen in the browser picker, which lists every project's
sessions, only changed the hub process's directory to the one the session ran
in. The CLI is started in the session's `Config.cwd`, which stayed where it
was, and the CLI looks for a session only in its own directory's project. So
a session from another directory could not be resumed. Both now set the
session's `Config.cwd` to the directory it ran in, unless a directory was
given with the resume. The picker also restores the queue kept for the
session it opens, which nothing loaded before. design.md §4.

## A session billed to an API key was shown as a subscription — FIXED (2026-10-10)

Found while answering *"Does orchestrator2 support using API keys?"*. The CLI
the SDK runs uses an API key without asking, even on an account signed in to
a subscription: a key in the hub's environment, in the account's
`settings.json` (`env`), or from an `apiKeyHelper` all beat the login. Measured
against CLI 2.1.280 with fake credentials. The hub judged billing from its own
environment alone. So a session on an account whose `settings.json` held a key
showed the subscription's plan and limits in the status bar, and `/usage`
fetched limits that did not apply to it. `/login` could only start a
subscription sign-in.

Fixed: the hub takes the CLI's own word, the `apiKeySource` in each turn's
`init`. A key-billed session's plan field reads `API $<cost>`, and `/usage`
says plan limits don't apply. `/status` says what the session is billed to.
`/login console` signs an account in to an Anthropic Console account, billed
per token.

And a launch's `ANTHROPIC_API_KEY`, which stayed in the hub's environment and
so billed every session on every account, now bills only the session that
launch opens (*"can you make ANTHROPIC_API_KEY only work for the session that
was loaded with that key set?"*). The hub keeps it with that session in
memory, and `/apikey off` drops it. design.md §6g.

And a session relaunched without a key stayed on the key an earlier launch had
brought, because the hub remembered it by session id (2026-10-12: a launcher
that should have been subscription-only had carried a key once, and every
later launch of those sessions kept billing it). Fixed: a launch without a key
takes its session off the key, whether the session is open or closed.

And the plan field's `API $<cost>` was the session's whole cost, every turn
it had run on its subscription included, and read as the key's balance
(2026-10-14: "API $1997" on a key that had held $200). Fixed: it reads
`API $<spent> spent`, what the session's turns on a key have cost, with the
whole cost and a word on the balance in its tooltip. Turns before 2026-10-14
are not counted. design.md §6g.

And the whole cost figure itself went wrong when a CLI was replaced before it
ever reported: nothing carried it, so a total the next CLI restored was
counted twice, or one it did not restore was lost. Found by the review of the
key figure; fixed in `SDKBridge._settle_cost_sync`. design.md §6g.

## Tests saved session costs into a real account — FIXED (2026-10-14)

A test whose bridge was told a session id saved that session's cost into the
`orchestrator2/costs` folder of whichever account ran the suite; `sid-1`,
`5e55-0000-rename` and `a11-0000-key` were found in two real accounts.
`tests/conftest.py` now sends those files to a temporary folder.

## Five timing tests failed under heavy load — FIXED (2026-10-10)

Full `pytest tests/` runs, made while a mutation sweep or a CLI probe ran on
a machine already at 100% CPU, failed five tests that pass alone and as whole
files:

- `test_bridge_shutdown.py::test_disconnect_kills_the_cli_even_when_the_sdk_raises`
  and `::test_stop_finishes_the_shutdown_even_if_the_caller_is_cancelled`
  waited for a child process to die within their time limit, and it hadn't.
- `test_initial_prompt.py::test_it_waits_out_a_turn_the_cli_starts_as_it_connects`,
  `::test_a_prompt_left_from_an_earlier_run_goes_before_it` and
  `::test_a_queue_restored_from_disk_does_not_get_it_twice` found no prompt
  sent yet when they looked.

Each waited a fixed few seconds for something another process or task does.
Each already polled, so the limit is now an outer one of 60 s, which a
passing run never reaches (`died`, `_run_worker`). The tests that check a
prompt goes out only once wait for the first, then 3 s more for a second.

## The session's cost counted every earlier turn again — FIXED (2026-10-10)

`total_cost_usd` in a result is the CLI's running total for the session, not
the turn's cost. The hub added each result's figure to the last, so after
three turns costing $1 each it showed $6, not $3. Subscription sessions showed
the figure only in `/status`; API-key sessions show it in the status bar,
where it is money. The hub now takes the latest figure, as Claude Code itself
shows it.

Taking the latest figure was not the whole fix: what a new CLI starts from
depends on the CLI. The SDK's own, 2.1.259 and the default, starts every new
process from $0, so on it the figure dropped to nothing at every `/model`,
`/effort` or `/connect`, and on every reopen. 2.1.280 starts from the total
its predecessor saved at a clean exit, but one killed outright saves nothing
($0.042 shown for $0.0525 spent), and a session switching between the two
was miscounted either way. When a new CLI's first init says which CLI it is,
the hub now carries over what the CLIs before it spent that it will not
count (`state.carry_cost`), and keeps that per session, so the figure
survives a reopen and a restart too. design.md §6g.

## A tab woken from a freeze still drew what it missed slowly — FIXED (2026-10-10)

> "sometimes clicking on a tab again that's working still replays the recent
> history fairly slowly, usaully it's instant. i don't know why or what makes
> the difference. it just played it slowly on my "OS F" session that's
> currently running. i think it was a bit scrolled up when i clicked on it,
> which is the only difference i know of."

OS F's tab had been hidden for 25 minutes, and frozen by Chrome, while the
session worked. On waking, the resume sent it 1,294 messages. The 2026-09-26 fix (below) made the
scroll once per frame. But each message was still drawn in a task of its own,
with the browser free to paint between, and each still forced a layout or
more: collapsing a run of activity measured the list, and so did each one-line
thinking summary. Replayed in headless Chrome, that backlog took about 1 s
with tool runs collapsed, and 10 to 16 s without. "Usually instant" is the size
of the backlog. Most hidden tabs are woken and resumed about once a minute
(*Hidden tabs reconnect once a minute*, below), so they catch up a little at a
time. OS F's tab stayed frozen instead, and resumed with 1,066 missed messages
at 05:06 and 1,294 at 05:32.

"A bit scrolled up" was the effect, not the cause. The scroll check judged
following by position alone. A burst adds content below between a scroll and
the check 60 ms later, so the view, exactly where following had left it, read
as one the user had scrolled away from. In eight replays, following stopped
within the first two-fifths of the backlog, and the rest was drawn below the
view.

Fixed: `app.js` knows where a resume's backlog ends, because the resumed
`attached` carries the hub's position. `chat.js` holds the backlog until then
and draws it in one go, measuring nothing per message. The same backlog draws
in 0.15 to 0.3 s and ends at the bottom, and a reader scrolled up stays put.
The scroll check now stops following only when the view has moved up from
where following left it. design.md §7, *A resumed backlog is drawn in one go*.

Not verified in a real frozen tab, as before. The benchmark replays the
backlog into a visible page.

## A session working in another hub was listed as recent, and opened twice — FIXED (2026-10-09)

> "'sessions' was showing 'os b' under 'recent' and not under 'running' even
> though it was 'working' right then.  closing a session in the sessions tab
> didn't stop it working in the session's own tab. should it have?"

Two hubs were running: pid 23824 on port 8420, and pid 15396, started three
seconds later on another port, whose primary session was OS B (`0b04cedd`).
The Sessions tab belonged to hub 23824, whose scan for other hubs' sessions
could not see OS B. It looked for `--resume <id>`, and the SDK passes
`--resume=<id>`. Every test fixture had the two-token form, so nothing noticed
that the lobby had stopped listing other hubs' sessions as running.

The duplicate-session guard reads the same scan. So OS B, clicked from Recent,
opened in hub 23824 as well: s10 at 23:39:15 and s11 at 23:39:56. Each time a
second CLI resumed a session another CLI was working in. Each was closed with
× within seconds, and that × closed the copy. The real OS B worked on in its
own tab, because no × anywhere could reach another hub's session.

Fixed in `proc_guard`. The session a process holds is the one it advertises
(`<config>/sessions/<pid>.json`, checked against the live process's creation
time), else the `--resume` on its command line in any form. A test builds the
SDK's real command line. design.md §8, *A session running in another hub is
running, not "recent"*.

## Closing a session left its background processes running — FIXED (2026-10-09)

> "after closing my os sessions, it didn't stop those sessions' background
> processes, should it have?"

It should have. OS A's close at 23:39:54 reaped 16 processes found by walking
its CLI's process tree. A QEMU its fast boot had started (pid 2288,
`fastboot.sh` running `qemu … 2> file &`) kept writing its serial log until
23:43:14, when Windows was restarted. The walk could not see it. Measured under
the real CLI:

- **Broken chain:** a program Git Bash backgrounds can end up under a bash
  whose parent has exited, so its parents no longer lead back to the CLI.
- **Breakaway:** MSYS starts native programs with `CREATE_BREAKAWAY_FROM_JOB`
  whenever the job allows it, and the hub's job allows it for ⟳ Restart. The
  orphan was in no job at all, so it would have outlived the hub too.

Fixed: each session's CLI joins a kill-on-close job with no breakaway as soon
as it connects (`proc_guard.SessionJob`), and `disconnect()` ends the job
last. That holds at every disconnect, so a crashed CLI's background work no
longer runs on with nothing waiting for it. design.md §6b, *Each session's CLI
runs in a job of its own anyway*.

Still not covered: what a CLI starts during its handshake (MCP servers,
SessionStart hooks) is outside its job. The tree walk still reaps those, but
one that Git Bash backgrounds could still escape both.

## A backup restored copy_session.py as a mutant — FIXED (2026-10-02)

`copy_session.py` was deleted by accident and restored from a backup. The
backup was 43 bytes short of the deleted file. It had been taken while a
mutation sweep had the file mutated in place (move-copy's "the plain-copy
shortcut is keyed on the id again"). The mutant was written at 2026-09-06
20:16, and the real file was not back until 02:09 the next morning. The
restored file had `if not rewrite_id:` where the real one has `if not
rewrite_id and new_cwd is None and new_branch is None:`. With that, `/move`
to another directory under the same session id copies the transcript without
rewriting its `cwd` and `gitBranch`. The file was repaired from the cached
bytecode of the deleted version: the result compiles identically and is the
same 15,516 bytes.

The cause was `tools/mutate.py` writing mutants into the live tree. Any
reader in that window could take one: a backup, the hub serving `static/` to
a tab that reloads, an agent's editor. Its restore also wrote back the file
as read at the start, undoing any edit made meanwhile. The sweep now copies
the project to the temp directory and works only there. design.md §10, *The
mutation sweep works in a copy*.

Found on the way: `test_cwd_namespace.py` expected `D:` in a path that
Windows resolves against the current drive, so the suite passed only from the
D: checkout. It now compares against the path Windows actually invents.

## A session showed everything twice — FIXED (2026-10-02)

> "session 'Hindsight integration with OS project' is showing a lot of things
> twice"

The screenshot showed every prompt, tool call, thinking block and "Turn 21
completed" line twice, and one paragraph of streamed text written twice end to
end. The tab (s9) had two live sockets on its session, and the hub sent
everything to both. The log has the moment it started, 13:03:26: a close, a
resume 50 ms later that carried no `why`, and a second resume 1.04 s after.
From then on its sockets closed in pairs (13:32:00) and came back in pairs. s4's
tab went the same way at 14:47:48.

Cause, in `app.js`: when Chrome wakes a tab it froze, the page can find its
socket no longer open before it is handed the close event. (The log shows it.
The backoff waits at least a second, so the resume 50 ms after the close came
from showing the tab. That path reconnects only a socket that is not open, and
the resume carried no `why`, so the page had not yet heard the close.)
Showing the tab reconnected at once, as designed. Then the old close arrived.
Its handler took it for the current socket's and scheduled a reconnect of its
own, a second later. Each socket's handlers acted for the tab even after the
tab had replaced that socket.

Fixed: a replaced socket's events are ignored (`own()` in `_connect`). The
replacement clears the prompt watchdog that the old close used to clear. A
numbered message at or before the tab's position is dropped, so no route to a
double delivery can draw anything twice. Tabs loaded before the fix keep their
doubled sockets until reloaded (F5). design.md §7, *One socket per tab*.

## A default-account session's CLI read a second global config — FIXED (2026-10-11)

The CLI keeps its global config (user-scope MCP servers, project trust,
onboarding, `oauthAccount`) in `$CLAUDE_CONFIG_DIR/.claude.json` when that
variable is set, and in `~/.claude.json` when it is not
(`getGlobalClaudeFile` in Claude Code's `utils/env.ts`). Setting it to the
default `~/.claude` gave a CLI a second, separate global config.

The hub did that for every session it opened on the default account by name:
a launch joining a running hub sent `config_dir = ~/.claude` when it had none,
and `SDKBridge._make_options` passed any `config_dir` to the CLI as
`CLAUDE_CONFIG_DIR`. On this machine `~/.claude/.claude.json` existed beside
`~/.claude.json`, with 6 projects against 30 and `numStartups` 1, so such
sessions could miss the user's `claude mcp add` servers and trusted projects.

Fixed by `account.py`: the hub takes `CLAUDE_CONFIG_DIR` out of its own
environment at startup (the SDK can only add to a CLI's environment, never
remove), every "the hub's account" lookup asks `account.hub_account()`, and a
CLI is given the variable only for an account that is not the default. See
design.md, "A CLI on the default account runs with `CLAUDE_CONFIG_DIR` unset".
`~/.claude/.claude.json` is now unused; it was left in place, not merged.
Checked on this machine before deciding: it held no MCP servers and no
`primaryApiKey`, and its only project setting missing from `~/.claude.json`
was trust for `D:/youtube/philosophy/images/avatar`, which the SDK's CLI does
not ask about. On another machine, `claude mcp add` run from such a session,
or a `/login console` key, would have to be redone, or the entries copied
across by hand.

## A lane's CLI died twice in a minute, then the session read "working" with nothing running — FIXED (2026-10-01)

> "i got two claude cli errors in a short amount of time, not sure why, this
> didn't used to happen ... the last message says 're-send your last prompt to
> continue', but its status says 'working', but it doesn't seem to be doing
> anything."

OS C, 2026-09-30 03:04. The log has the cause both times: `Failed to decode
JSON: JSON message exceeded maximum buffer size of 10485760 bytes`. The lane
was adding a paragraph to its `known-issues.md`, which had grown to 10.4 MB
(176,751 lines; the main repo's copy was 9.9 MB on 2026-09-26, which is why
this "didn't used to happen"). An `Edit` result carries the whole file it
changed, so the CLI's message describing the edit was over the 10 MB the SDK
was told to read. The reader gave up, and the CLI was replaced. The new CLI
picked the turn back up, made the same edit, and died the same way.

The edit landed both times: the first CLI died before it saved the edit to the
transcript, so the turn it picked back up did not know. The lane's
`known-issues.md` gained the same status paragraph twice, in two wordings
(uncommitted in `os-lane-c-wip`).

The second death came in a turn the CLI had started itself, which only its
result ends. The result never came, so the status read "working" with nothing
running. And "Re-send your last prompt to continue" was what every recovery
said, with no prompt of the user's behind this one.

Fixed:

- The limit is 256 MB (`config.MAX_SDK_MESSAGE_BYTES`), for the session and its
  `/btw` forks.
- The tab says what killed the CLI, in words: one message was over the limit,
  usually a tool result carrying a whole file.
- A reconnect closes a turn the CLI had started by itself.
- After a death mid-turn, the message says the new CLI was asked to pick the
  turn back up, that "continue" does it if nothing starts, and that a step may
  be repeated. After a death between turns, it says "Reconnected."

design.md, *A message too large to read is a death too*.

## Resumed sessions started working by themselves, without showing why — FIXED (2026-09-29)

> "sessions would often start working automatically when i resumed them, when
> i don't think they had had anything scheduled, and without showing me the
> prompt that caused it to start working again."

Three causes, from the hub log and the sessions' transcripts:

- **Another launch's prompt.** The hub that ran from 2026-09-27 16:44 to
  2026-09-29 02:45 had been started for Lane A with `--initial-prompt
  "Continue. If any background processes were running they may be gone."`.
  Every session it opened inherited that prompt: 17 sends, to OS C, OS D, OS F
  and others, this session included. None was shown in the tab. Fixed
  2026-09-27; see "A launch's `--initial-prompt` went to sessions that never
  asked for it" below.
- **The CLI finishing a cut-off turn.** `CLAUDE_CODE_RESUME_INTERRUPTED_TURN`
  was set on every connect, so a session cut off mid-turn picked the turn back
  up the moment it was opened. That happened 11 times in the same stretch. The
  notice meant to explain it never appeared, because the inherited prompt went
  out first and disarmed it. Only 3 of those 11 were turns cut off mid-flight.
  The other 8 had ended on the weekly limit, and were re-run straight into it
  again, every time the session was opened.
- **orchestrator2's lost-work message.** A session cut off with background
  tasks running was sent "[orchestrator2] this session was cut off…" as a
  prompt, which started a turn. It was visible, but it was still the session
  starting work on its own. It also repeated what the CLI already tells the
  model.

Asked what a resumed session should do, the answer was "wait for me". Now:

- Opening a session leaves a cut-off turn waiting. The tab says which turn it
  was (when it stopped, what it was doing, what started it) and that
  "continue" picks it up. A tab opened later is told too.
- The model hears about dead background tasks from the CLI, along with the
  next prompt. Nothing is sent to it just for this.
- A session whose CLI dies in the middle of a turn still finishes that turn,
  with the notice, and so does one moved with `/move`. A reconnect between
  turns (`/model`, a CLI recycle) leaves a waiting turn waiting.
- `--resume-interrupted-turn` brings the old behaviour back.
- History shows the CLI's "Continue from where you left off." as the CLI's
  own, and its "No response requested." as a note, not a refusal.

Found on the way: in a large session, what the connect says arrived before
the history did, so it was drawn above the history and scrolled out of sight.
The page now holds live messages until the history is in place.
design.md §6e.

## Tabs still said "working" after the hub shut down — FIXED (2026-09-29)

> "i shut down the server, and two of my os sessions still said they were
> working. and i think the one that said the server may have shut down also
> said it was still working."

- **The status bar.** After telling its tabs it was shutting down, the hub
  stopped every session's CLI, which takes seconds. Its status ticker went on
  sending each session's state until the process exited. A tab applied the
  last "working" it was sent. Once the socket closed nothing touched the bar
  again, because the page stops reconnecting after a shutdown notice. The
  local timer kept counting the turn up.
- **The stop button.** Only a status update ever cleared the page's busy
  flag. A tab told the hub was going, or one that gave up reconnecting
  ("Lost connection to server (not running)"), kept ■ in place of send, as
  if a turn were running.

Now the page ignores status once the hub has said it is going, and takes
itself out of busy on the notice and when it gives up. The hub stops its
ticker at the notice, and first sends each session's tabs a last full status
reading "server stopped", so a page loaded before the fix also drops its
busy state. design.md §7, *Nothing says "working" after the hub has gone*.

## A tab still open had its session idled out anyway — FIXED (2026-09-28)

> "i never closed my 'Good Photons' tab,, but it now says 'This tab's session
> (Good Photons) was closed after 5 minutes with no tab connected at
> 2026-09-28 18:08.'"

The day-old sleeping-tab rule missed it. Chrome had frozen the tab, woke it at
18:02, and let it reconnect and resume with nothing missed. A minute later its
socket went again, and the hub took that for the viewer leaving. The rule rests
on two facts, and neither held:

- **The hub never heard the tab was hidden.** The page says so only after
  handling `attached`, and a page frozen again moments after reconnecting
  never gets that far.
- **The close code was no guide.** Real Chrome ends a sleeping tab's socket
  with 1005 as well as 1006. The 1001-versus-1006 split was measured with a
  test client, not with Chrome. Every drop the hub had spared was a 1005.

The same probably closed this orchestrator2 session's own tab at 18:57 the day
before.

Now the page says "leaving" on `pagehide`, when it is closed, reloaded or
navigated away. It declares that it will with `?bye=1` when it connects. For
such a page, any other ending is a tab asleep: frozen, discarded, the
computer sleeping, the network dropping, even in the foreground. Every tab
ending is logged with its close code and the verdict. design.md §4, *And a
page that says when it leaves is asleep unless it said so*.

Cost: a tab closed while Chrome has it frozen, or one that crashes, says
nothing either. Its session stays until it is closed from the lobby or the
hub restarts.

## `--resume` of a name that meant something else, or nothing, "joined" anyway — FIXED (2026-09-27)

> "i tried to --resume "OS F" and it said there were two of that name. so i
> picked the old one and renamed it "OS F old". then i tried to --resume
> "OS F" again and i got the same message again. so i checked sessions again.
> and it lists two "OS F"s again"
>
> "i tried `D:\visual studio projects\orchestrator2>py server.py --resume "OS
> F old 2"`, it said `Joined running orchestrator2 hub on port 8420 (session
> s12).`, and nothing ever loaded in a new tab."

- **Three sessions were called "OS F"**, not two. They were copies of one
  transcript that split on Sep 26: `13d470f2` and `c2b5d5b6` on the default
  account, and `87a51d5c` on account-c. A title resolves in the launch's
  directory on the launch's account, so "two of that name" meant the first two.
  Nothing said which two, and the session list showed three. The one renamed
  first was the account-c copy.
- **The launch that "joined" had no session to show.** It ran from the
  orchestrator2 checkout, and a title resolves only in the launch's own
  directory; "OS F old 2" is in the Slate OS one. The hub opened a session that
  could never connect. It said so only inside that session, and without
  `--open` no tab was opened; the launch printed "(session s12)" and no
  address.

Now the launch settles `--resume` before it starts or joins anything. It
follows a session it can find to that session's directory and account, unless
those were asked for, and says so. Otherwise it stops at the terminal, and in
`launch-error.log`, with each candidate's id, last activity, directory and
account. A joining launch prints its session's address. `/resume <title>` in a
session names the sessions that share a title rather than saying "not found".
design.md §4, *The launch settles `--resume`*.

## A launch's `--initial-prompt` went to sessions that never asked for it — FIXED (2026-09-27)

> "i just started a bunch of Slate OS sessions with an --initial-prompt, and
> in some of the sessions i saw only my initial prompt sent, in some i didn't
> and saw only this sent: [the lost-background-work notice] ... and when i
> restarted this session, it automatically started working again and i have
> no idea why. i didn't start it with any --initial-prompt."

The lanes were launched with `--initial-prompt "Continue. If any background
processes were running they may be gone."`. The first launch started the hub,
and the rest joined it. Five faults:

- **Every session got the hub's prompt.** `_create_runtime` builds a session
  from a copy of the hub's Config, and the hub's Config carried the prompt of
  the launch that started it. So every session opened later was sent it as
  soon as it connected. That includes this orchestrator2 session (opened
  16:46, with no `--initial-prompt`, sent "Continue..." 7 s later). The same
  was true of `--session-note`.
- **A joining launch dropped its own.** `_hub_launch_kwargs` had no
  `initial_prompt`. The lanes that joined got the hub's prompt by
  inheritance, which happened to be the same text, so this one did not show.
- **It was never shown.** It went straight to `run_turn`, bypassing both
  places a prompt is echoed. A tab that attached before the CLI had written it
  to the transcript never showed it.
- **It went into the CLI's own turn.** A lane that came back with lost
  background tasks has a CLI that starts a turn of its own the moment it is
  up, to report them stopped. The prompt was sent 30-100 ms after
  connecting, into that turn, and `run_turn` ended on the CLI's result ("not
  ours"). In one lane the CLI later merged the prompt with the lost-work
  notice into a single message. In the browser only the notice was echoed,
  hence "saw only this sent".
- **It came back.** `/cwd` and `/resume` rebuilt the primary session from the
  hub's Config, and ⟳ Restart re-ran the launch command, so both re-sent it.

Now the prompt belongs to the launch that gave it. A session gets one only
from its own launch: it is handed over by a launch that joins the hub, and
queued on the session if that one is already open. It is queued like any
prompt typed during the connect, so it is on the panel while the session
connects, and it is shown when it goes out. A connect starts the same
1.5 s settle a turn end does, so the first prompt after any connect waits for
a turn the CLI starts by itself. That covers the lost-work notice too, which
had the same collision with no initial prompt at all. The notice still goes
first. `/cwd`, `/resume` and restarts no longer re-send the prompt. design.md
§6, *A launch's `--initial-prompt`*.

Separately, the first round of launches (16:43:48) failed outright, "unrecognized
arguments: If any background processes were running they may be gone.", which
is what an unquoted prompt looks like. `launch-error.log` has them.

## A session was idled out when Chrome discarded its tab — FIXED (2026-09-27)

> "what i would like is for orchestrator2 not to automatically kill a process
> after n seconds when a tab disconnects due to chrome forcing it"

When Chrome's Memory Saver discarded a background tab, the hub saw its last
viewer leave and started the 5-minute idle teardown. The session's CLI was
stopped although the tab was still open, only asleep.

Now the page tells the hub when it is in the background. A socket that was
hidden and then ended without a close is a tab the browser put to sleep, and
it is treated like a sleeping phone: `--mobile-idle-timeout`, never by
default. A tab closed by hand says goodbye (1001) even from the background,
and still starts the ordinary countdown, as does a tab that crashes while
visible. Measured: a clean close reaches the hub as 1001, a killed page as
1006. design.md §4, *Nor is a background tab the browser put to sleep*.

Cost, as for phones: a discarded tab that is then closed never tells the hub,
so its session stays up until closed from the lobby or the hub restarts.

## A sleeping tab renamed itself "orchestrator2" and reloaded its history — FIXED (2026-09-27)

> "often, a tab randomly changes its name from the session name to
> 'orchestrator2', and when i click on it, it reloads the history ... tabs
> from other things than orchestrator2 never change their names OR have to
> reload anything due to the tab falling asleep."

The browser drops the socket of a tab it has put to sleep. Neither end closes
it: the hub has WebSocket pings off and never gives up on a slow tab, and the
page closes its own socket only from the prompt watchdog. After the drop, two
things were ours:

- **The rename.** The page's own "disconnected" status update carries no
  session, and `status.js` read that as "no session": the title became
  `orchestrator2`, and the session and cwd fields became `--`. Those updates
  are now marked connection-only and leave everything but the state alone.
  The title is also kept for a reload of the tab.
- **The reload.** Every reconnect was a first visit: the tab was cleared and
  the whole history re-rendered from disk. Now a session numbers what it
  sends, and keeps the last 4 MB or so. A tab reconnecting to the same
  session gets only what it missed, appended. A hub restart, a gap past what
  was kept, or a first visit still gets the full history.

The hub now also logs, for each reconnect, the close code, how long the tab
was hidden, and whether the browser froze or discarded it. That should
settle which of Chrome's mechanisms does this. Not fixed: a tab Chrome
*discards* (Memory Saver) reloads the whole page, so there is nothing to
resume from. Chrome's Settings → Performance → "Always keep these sites
active" exempts the hub's address. design.md §7, *A tab that loses its socket
resumes*.

## A message sent as the session started answering a peer went into that turn — FIXED (2026-09-27)

> "in session 'OS D', i interrupted it, sent a message, it showed my message,
> the ai responded with 'reply sent' and never showed me anything. then just
> by accident i reloaded the page, and i didn't see my message shown, instead
> i saw a message sent from another agent that wasn't showing before the
> reload."

The hub's log and the transcript show a race with the CLI's *own* queue.
Lane A's message arrived and was queued inside the CLI. The user's prompt was
held by the hub during a ghost turn. The interrupt ended that turn, and in the
same instant the CLI started Lane A's turn. The hub sent the prompt 12 ms
later, and the CLI folded it into Lane A's turn as a `queued_command` ("the
user sent a new message while you were working"). The model answered Lane A
("Reply sent.") and moved on.

The user saw neither half. Live, Lane A's message was dropped: it has no
harness prefix, so it was taken for the user's own text. On reload, it was
drawn as a "You:" message, and the user's real message was gone, because the
CLI records a folded-in prompt only as an attachment.

Fixed (design.md §6, *A prompt sent as the CLI starts a turn of its own*):
- a queued prompt waits 1.5 s after any turn ends, so a turn the CLI starts is
  seen and waited for;
- peer messages are recognised by `origin` and shown as "✉ From Lane-A", live
  and in history;
- a folded-in prompt shows in history, marked "sent while it was working";
- if a turn the hub started still ends on someone else's result, the user is
  told.

Checked against the real transcript: history now reads interrupt → From
Lane-A → ToolSearch → the user's message (mid-turn) → "Reply sent." Not
exercised against a live CLI. The model's own thinking shows it took the
user's point in and still didn't reply, and nothing here can make it.

## Restarting the hub ended every scheduled loop — FIXED (2026-09-27)

Found while answering *"if i restart the server, the old session will die,
then how will i /move it again?"*. It was never reported: it removes a loop
without a trace, which is how it survived.

`wakeup_store` keeps each armed loop on disk so that it outlives the hub. Its
own tests call "you restart the hub to pick up a change" the case it exists
for. But `SDKBridge._shutdown` cancelled the wakeup *and erased the record* on
every stop. All four of the hub's ways of going down stop their sessions
cleanly:
- the lobby's Shut down (also used by `--detach` to take over the port);
- ⟳ Restart;
- the no-tabs auto-shutdown;
- Ctrl+C, which stops only the primary.

So the record was gone before the restart finished, and at the next start
`_resurrect_scheduled_wakeups` found nothing. The restore could only ever act
after a crash. Checked against the real bridge: armed, stopped, record erased.

Fixed in two parts:

1. **`stop(hub_exiting=True)` leaves the record, and only those four callers
   pass it.** Closing a session (×, idle, `/move`, `/quit`, `/cwd` and
   `/resume` leaving one) still erases it; keeping it there would bring back a
   session the user shut. A test walks `server.py`'s AST, so a new stop site
   has to pick a side.
2. **The primary's loop comes back too.** A restart relaunches the primary
   itself, so the restore always found it already running and skipped it.
   Not opening it twice was right; dropping its loop was not. The loop is now
   re-armed in the running session.

Checked by `tests/test_loops_survive_restart.py`, which runs the real bridge,
`api_shutdown` and `close_runtime`, plus five new tests in
`test_wakeup_store.py`. It has not been checked across a real restart. Loops
that exist when a hub still running the old code is shut down are erased by
that shutdown; this fix applies from the restart after it.

## `/move` left the original session running — FIXED (2026-09-27)

> "i did a /move to move a session to another account, and it apparently
> never killed the old session. now both versions of the session are running."

`_do_move` copied the transcript, started a runtime on the copy and attached
the tab to it. It never touched the original; the idle timer was left to deal
with it. The idle timer does reap an idle original with no viewers. But it
correctly refuses to close a session that is busy, running background tasks or
holding a scheduled loop, and those are the sessions a user is most likely to
move. So they kept running alongside their copies, both acting on one
conversation. The copy was even told so: its one-shot note said "the original
session is still there and may still be running".

Fixed: the move stops the original through the same forced close as the
card's ×. It does so *before* taking the copy, so the copy starts from the
final transcript. A turn in flight is cut and resumed by the copy's CLI, as
after a restart.

What the stop would destroy comes across:
- queued prompts. They are also removed from the original's queue file,
  because reopening the original from Recent would otherwise send them again;
- the loop's pending wakeup, still due when it was, though never sooner than
  20 s while the copy's CLI starts;
- the background-task record, so the copy is told which tasks died with the
  original;
- the session's explicit name and labels.

The tab doing the move follows the conversation. Any other tab on the original
is told where it went. If anything fails after the stop, the original is
reopened with its loop, and the user is told. design.md §8, *A move stops the
original*.

Not exercised against a live hub. `tests/test_move_stops_original.py` drives
the real `_do_move` and `_teardown_runtime`, with only the SDK side faked.

## Another account's session never gets its queue back — FIXED (2026-10-10)

Found while fixing `/move`. It was not reported, and it has not been checked
live: this comes from reading the code.

`_create_runtime` called `_attach_queue_persistence` inside
`_env_config_dir(config_dir)`. So a session in an account other than the hub's
*loaded* its queue from `<that account>/orchestrator2/queues/`. Every *save*
happened later, from the deque's `on_change`, outside that context, and landed in
`<hub account>/orchestrator2/queues/`. Nothing ever wrote where the load looked,
so that session's queued prompts survived neither a hub restart nor a reopen.
Nothing went to the wrong session: the files are keyed by session id.

Fixed when `_env_config_dir` went (2026-10-10; it showed worker threads another
account in the hub's environment, design.md §6g): the queue, and the
background-task record with it, are kept in the session's own account for both
the load and the save, so they follow the session to whichever hub opens it.
`/move`'s failure path still puts the queue back itself should the reopen find
nothing (design.md §8, *A move stops the original*). A cross-account session's
queue saved by an older hub, in the hub's account, is not looked for there.

## Switching to a tab replayed what it missed, visibly, and stole the scroll — FIXED (2026-09-26)

> "i still sometimes see the recent history being replayed at a certain rate
> when i switch to a tab, while sometimes the recent history seems to come up
> instantly. once i even saw the bg-wait time quickly catching up to present.
> also, while the recent history is being replayed (meaning what's being
> updated since last view), i can't read the backscroll because it keeps
> stealing the scroll down to the bottom."

The hidden-window work (2026-09-14) assumed a hidden tab still runs script,
so messages are appended while hidden and settled with one scroll on show. A
tab the browser has **frozen** runs none: its WebSocket messages wait and are
all handed over the moment it is shown — when it is visible, so none of that
applied. The "sometimes" is whether the browser froze the tab or merely
throttled it.

Three things then happened per message. `scrollTop = scrollHeight` forced a
layout of the whole transcript (up to ~95k elements), with paints in between:
the drip. Every one of those scrolls pinned the view; the check that should
have noticed the user scrolling up ran 60 ms late, after the next message had
already scrolled back down. And every `user_message` in the backlog — queued
prompts, wakeups, peers, other tabs — forced following back on by itself.
Separately, bg-wait's clock was baked into each snapshot when it was sent, so
a backlog of snapshots counted through old times.

Fixed: one scroll per frame; following stops the instant the user wheels,
drags, pages or grabs the scrollbar upward; only a prompt typed in this tab
forces the view down; and the status bar counts from when the state began
(`busy_since`), which also fixes "working" reading 0:0:00 in a tab opened
mid-turn. design.md §7, *A frozen tab is the other half*.

Not verified in a real frozen tab — no browser automation here can freeze
one. The tests model what freezing produces: a burst of messages delivered to
a visible page.

## `--resume <title>` into a running hub kept the title as the session id — FIXED (2026-09-24)

> "i tried '/rename OS A' and I got "Rename failed: session OS Lane A not found
> on disk". also, 'session' in the status bar shows 'OS Lane' even though the
> session should be OS Lane A"

```
19:22:19  runtime s3 started (cwd=E:\visual studio projects\os, resume=OS Lane A)
19:22:20  connect: resume=OS Lane A
19:22:20  [history] session_dir not found for OS Lane A
19:22:23  SDK connected in 3.0s
```

`orch2 --resume "OS Lane A"` joined the running hub, and the hub opened a
runtime with the *title* as its resume target. The CLI accepts a title for
`--resume` and resumed the right session — but orchestrator2 had seeded the
runtime's session id with the title, where it stayed until the first turn's
init: no transcript, the status bar showing the id's first eight characters
("OS Lane"), and `/rename` looking on disk for a session called "OS Lane A".
The reuse check could never match either, so launching it twice would have
opened it twice.

Only the hub's *own* startup resolved titles, and through a helper that fell
back to a substring match across every project — `--resume "Lane A"` could
have opened "OS Lane A". Both now use `session.resolve_session_ref`: the exact
title (any case) of one session in the launch directory, as the CLI itself
does. A title two sessions share opens neither, and says so rather than
reporting that no such session exists.

### And two sessions under one name

The same log showed the launch before it opening an empty session as
`Lane-A`, and this one taking `Lane-A` too. Nothing said so. When the empty
one was torn down for idleness, its `deregister` deleted the shared registry
entry, and the real lane session dropped out of the registry — no halts, not
addressable — while believing itself registered. Now a session only removes
its own entry, a heartbeat that finds its entry gone restores it under the
same name, and taking a name another live session holds is said in the
transcript. design.md §9a.

## `/rename` set the title but not the name other sessions address — FIXED (2026-09-22)

> "i did `/rename Lane A` and then sent `test` and it said: ... I checked again
> and the session is still named os-f5, so I still don't know which lane this
> is."

The model was right. SlateOS's `which-lane.py` reads the lane from the first
line of `ListAgents` — the session's **addressable name**, what `SendMessage`
targets — and that is held by the running CLI. Our `/rename` wrote a
`custom-title` record, which the running CLI never reads, and nothing on disk
restores the name on resume either: measured, neither our record nor the
`agent-name` record the CLI's own `/rename` writes survives a resume. The name
comes only from `CLAUDE_CODE_SESSION_NAME` at startup or the CLI's own
`/rename`, live.

So now both: every connect passes the person-chosen title as
`CLAUDE_CODE_SESSION_NAME`, and `/rename` is also handed to the live CLI. The
second half is sent as a short exchange at the CLI's next idle moment, **not**
as a turn (which would have cancelled a scheduled loop wakeup and rung the
turn-done bell) and not as a queued prompt (echoed on send, and mergeable into
the next prompt, which the CLI would take as part of the title). design.md §6,
*CLI-native commands*, and §8a.

### What the first version of the fix got wrong

It let `--agent-name` / `ORCH2_AGENT_NAME` win over the title, to make
SlateOS's documented `--agent-name "Lane A"` work. At the time both belonged
to the *hub*, and every session the hub opened inherited them — so a hub
started with `--agent-name orchestrator2`, which was advice given the same
day, would have named all six lanes "orchestrator2". It was taken out before
it shipped, and came back once the flag was made per session (next entry).

### Not handled: the rolling-window context trim

`--max-context-tokens` (off by default) trims into a **new** session id whose
file carries no `custom-title`, so after a trim the next connect finds no title
and the CLI comes up with an auto name. Rename again after a trim if it
matters.

## `--agent-name` belonged to the hub, not to a session — FIXED (2026-09-22)

Found while fixing the entry above. `Config.agent_name` was parsed once, for
the hub process, and `_create_runtime` builds every session from
`dataclasses.replace(config, …)` — so every session the hub later opened
inherited it, as they all read `ORCH2_AGENT_NAME` from the hub's environment.
`resolve_identity()` takes an explicit name at face value, so all of them
registered as that one identity: one inbox, one halt state, whichever session
polled first got the message. The other direction was dropped silently: a
launch that *joined* a running hub never handed `--agent-name` over, so it
registered nothing by that name.

> "yes, make --agent-name apply per session"

Now it names the session its launch opens and nothing else, including through
a running hub; it is that session's `ListAgents` name as well as its registry
identity; and it is remembered by session id, so the session keeps it when it
comes back from the lobby or a hub restart without the flag. That last part
needed its own table: the registry row an identity lives in is deleted on a
clean exit, so until now a named session closed normally and reopened without
the flag came back re-identified by its directory instead. design.md §9a.

`--agent-label` had the same fault — a hub started with `--agent-label
lane=b` put lane=b on every session it opened, which is worse than no label
in exactly the case labels exist for (telling lanes apart) — and got the same
fix: per session, handed over, remembered.

### Tests were writing to the real registry

Found while doing this: a test that only meant to exercise a connect reached
the machine's `agents.db`, which is how it came to have a `session_names`
table before this code ever ran in a hub. Nothing was written into it, but
the same path very probably explains the two identities `orchestrator2` and
`orchestrator2-2`: registered by one process seven seconds apart on
2026-09-06, no session id, never a heartbeat, nothing ever sent to them — and
the reason every session opened in this directory since has *refused* an
identity ("several agent identities are registered"). `tests/conftest.py` now
gives every test a private registry. The two rows are still in the real one.

### Two things it could not keep

* **`ORCH2_AGENT_NAME` no longer reaches a session's own processes.** The
  launch that reads it removes it, because left in place it reached *every*
  session's processes: `tools/agents.py` defaulting to one session's inbox in
  all of them, and a test hub an agent starts claiming that identity. It was
  never visible to a session opened in a running hub anyway.
* **Naming a session that is already open also retitles it.** The only live
  way to change the running CLI's name is its own `/rename`, which sets its
  title too. A reconnect would avoid that, at the cost of the session's
  background tasks.

## A failed resume silently became a blank session — FIXED (2026-09-22)

> "i did --resume with a nonexistent session name, and now it won't let me
> /rename the session"

```
SDK connection failed (attempt 1/10: ... Provided value "OS A" is not a UUID
and does not match any session title. (exit code: 1)), retrying in 2s…
Rename failed: session OS A not found on disk
SDK connected.
Rename failed: session OS A not found on disk
```

"SDK connected" is the misleading line. What it connected *to*:

```
20:54:56  SDK connect failed (attempt 1): ... "OS A" ...
20:54:58  connect: resume=None            <- the retry dropped the resume
20:55:00  agent identity: os-2 (created)  <- and minted a new identity
20:55:00  SDK connected after 1 retries
```

### The typo was the harmless trigger for a general hazard

The requested resume id was "one-time use" — cleared the moment
`_make_options` had built the options, so a first attempt that **failed** had
already spent it. The retry loop calls a bare `connect()`; `_create_runtime`
sets `no_continue = no_continue or bool(resume)`; so the retry took the
fresh-session branch. `reconnect()` never had the problem because it passes
`resume_id=sid` explicitly — only the first-connect retry relied on the
one-time id.

That applied to **every lobby-opened session**, not just typos: any whose
first connect attempt failed for a transient reason was silently swapped for a
blank one. Proven offline before writing a fix:

```
attempt 1 resume : 43ee6a50-real
retry     resume : None | continue_conversation = False
```

The resume id is now consumed only once a connect succeeds.

### A missing session is settled, not transient

With the resume kept across retries, a typo would have been retried ten times
over minutes of backoff — safe, but useless. The CLI's own wording for a
nonexistent target (`does not match any session title` / `requires a valid
session ID or session title`) is now classified like `UnusableCwd`: one
attempt, then a message that names what was asked for **and what exists**:

> There is no session called 'OS A' here — it is neither a session id nor any
> session's title. Sessions here: 'E OSc' (1aa74fb0). Open one of those from
> the session list, or start a new session.

Matched on the CLI's words rather than pre-validated: the CLI accepts titles as
well as ids, and reimplementing its resolution would eventually disagree with
it. If the wording changes, the match fails safe — back to retrying, which now
keeps the right id.

The bogus id is also cleared from `state.session_id`. That was the reported
symptom: nothing was resumed, but history, `/rename` and the persisted queue
all went on keying on "OS A" until the blank session's first turn.

### And a false alarm on `/clear`

`/clear` starts a new session on purpose, but `_make_options`' fresh branch
never reset `state.expected_resume_sid`. Its first turn therefore reported
*"Expected to resume X but SDK started Y — prior context may not be loaded"* —
the only other occurrence of that warning in the whole log was exactly this, on
the Lithic session on 2026-09-20.

**Verified:** `tests/test_resume_unknown_session.py` (18), driven through the
real `worker_loop` with a fake client rather than asserted against source, and
the `resumefail` (`sdk_bridge.py` × 8) and `resumelist` (`session.py` × 4)
mutation targets, 12/12; neighbouring targets re-swept 21/21; full suite 1,157
passed. One assertion in my first draft was wrong — `continue_conversation`
is False on *every* resume (dataclass default; `resume` takes precedence), so
it cannot distinguish a resume from a fresh session. `resume` is the whole
question.

## A new model was refused by the SDK's bundled CLI — FIXED (2026-09-22)

> "Claude Code 2.1.259 does not support this model; version 2.1.280 or newer
> is required." — "maybe we need to update the sdk?"

Reasonable guess, and **not sufficient**. The Agent SDK pins a CLI version and
ships that binary inside the wheel:

| | version |
|---|---|
| Installed SDK 0.2.152 bundles | 2.1.259 |
| **Newest SDK 0.2.157 bundles** | **2.1.277** ← still short |
| Opus 5.5 requires | 2.1.280 |
| Standalone `claude` on PATH | 2.1.232 (older still) |

Read out of the 0.2.157 *sdist* (`__cli_version__ = "2.1.277"`) rather than by
installing it — upgrading in place under a running hub is what left the
`~laude_agent_sdk` directories the last time, and the answer turned out to be
"upgrading would not have fixed it" anyway.

2.1.280 did exist: the release channel serves `/latest` (2.1.280 that day) and
`/stable` (2.1.267) as bare version strings, with a per-platform SHA-256 in
`/<version>/manifest.json`.

### The override was always there

`ClaudeAgentOptions.cli_path` takes priority over the bundled binary.
orchestrator2 had simply never set it — `grep cli_path sdk_bridge.py config.py`
returned nothing. So the fix is `--cli-path`, plus the same override on
`_create_runtime` and the launch API so a **single session** can run the newer
CLI while the rest stay on the bundled one. That split matters: the binary that
unblocks a new model is `latest`, not `stable`, and CLI-side behaviour has
burned this project repeatedly.

A path that does not exist falls back to the bundled CLI with a warning.
Failing the session over a typo would be much worse than running the model an
older CLI supports, and a *silent* fallback would present as "my new model is
still refused" with nothing to explain it.

### Verified both directions

```
cli 2.1.280 + opus-5-5 : ('ok', 'OK')
bundled     + opus-5-5 : ('ok', 'API Error: 400 Claude Code 2.1.259 ...')
```

The second line is the control. Without it the first proves only that a session
can start, not that the override is what made the model work. Note also that
the refusal arrives as *response text*, not an exception — the SDK does not
raise, which is why this presented as a chat message rather than a connect
failure.

Installed to `~/.claude-cli/2.1.280/claude.exe` (checksum-verified against the
manifest), deliberately **not** over the existing `~/.local/bin/claude`, so the
change is reversible by deleting one directory and unsetting one flag.

**Verified:** `tests/test_cli_path.py` (10) and the `clipath` (`sdk_bridge.py`
× 4) and `clipath-cfg` (`config.py` × 2) mutation targets, 6/6; full suite
1,139 passed.

**Still open:** the SDK itself is 0.2.152 and 0.2.157 is out. Worth taking, but
it buys nothing for this problem and wants a quiet moment — it rewrites
site-packages under a hub that has live sessions holding the old CLI open.

## `/model` answered from an hour-old cache — FIXED (2026-09-22)

> "/model currently doesn't show opus 5.5, so it must be using an old cached
> /model. i want /model to always read the current list when possible."

Correct diagnosis. `/model` never fetched — it rendered whatever
`_model_cache_loop` had last cached, and that loop runs hourly. Opus 5.5 went
live between 11:59 and 12:40; the hub's 11:59 refresh had cached eleven models,
and a fetch at 12:40 returned twelve:

```
claude-opus-5-5   Claude Opus 5.5 — 1M context    ← listed first
claude-fable-5-1  Claude Fable 5.1 — 200k context
claude-opus-5     Claude Opus 5 — 1M context
...
```

### "Must not block the loop" is not "must not fetch"

The design note said *"`/model` runs on the event loop, so it can only ever
read a cache — it must never block on a network call"*, and the second clause
was treated as implying the first. It does not. `_model_cache_loop` had been
doing `await asyncio.to_thread(fetch_available_models)` all along — the
off-loop pattern was already there, just not wired to the command.

`/model` with no argument now awaits a threaded refresh before rendering
(`MODEL_SHOW_FETCH_BUDGET`, 4 s). On timeout or error the previous list is
shown, labelled. The WS router already had precedent for this: `/mcp` sits a
few lines above, handled in the async context "because it can't be a
synchronous immediate command".

### The picker's own staleness signal was the thing that hid it

The UI has had a "couldn't reach the model API" banner for a while, shown when
`live === false`. But `live` meant `not model_cache_is_stale()` — *the cache
has not aged out in an hour* — which is a far weaker claim than *this is what
the API says now*, and was **True in precisely the case that misled**. A
41-minute-old list missing a released model reported itself live.

There are now three provenances — `live` (fetched within 60 s), `cache` (real
but old), `builtin` (the hardcoded fallback) — and the two failure states get
different warnings. "Showing the built-in list" is alarming and true for one of
them and simply wrong for the other; saying it anyway trains the reader to
ignore the banner.

`KNOWN_MODELS` itself was missing both `claude-opus-5-5` and
`claude-fable-5-1`, so a hub that lost API auth would have silently dropped
them from the picker. (That hub had 1,676 `HTTP 401 from /v1/models` lines
across the preceding days, so this was not hypothetical.) Both added, newest
first, and pinned by a test.

**Verified:** `tests/test_model_list.py` (24, up from 6) and the `modellive`
(`server.py` × 6) and `modelfresh` (`config.py` × 5) mutation targets, 11/11;
full suite 1,129 passed. **Correction (2026-10-21):** the "a failed refresh
propagates" mutant was caught only by a NameError: it named an `_NeverRaised`
that does not exist. Made honest, it survived, because the `except Exception:`
after the timeout handler caught the timeout anyway. It is now two mutants,
one per handler, and a fetch that raises has a test. The router tests drive the real `_handle_ws_message`
rather than grepping for the call — a source-level assertion survives the
mutation that deletes it, which is how four wakeup-restore tests passed while
the guard they checked had been replaced by `if False`.

Two defects the tests caught in the first implementation: the lock **serialised
but did not coalesce**, so three tabs running `/model` made three sequential
requests rather than one (fixed with a freshness check *inside* the lock); and
the hang test's own `asyncio.run` teardown joins executor threads, so a fixed
`sleep` in the fake was paid at teardown and hid what was being measured — the
fake now blocks on an event released once the measurement is taken. The second
is worth remembering beyond the test: a hung fetch thread will delay loop
shutdown, which matters little for a server that runs for days but would matter
for anything short-lived.

## Autonomous loops were reaped between iterations — FIXED (2026-09-20)

> "for two sessions i had going, OSc and OSa, they now say 'This tab's session
> is no longer running — the server was restarted (or the session was closed)
> since the tab was opened.', even though i never closed them."

Both halves of that banner were wrong, and the real cause was worse than
either.

**The hub had not restarted.** It was pid 21996, up since 2026-09-16. The two
"log file opened" entries from today are a second `server.py` launch detecting
the running hub and bowing out 360 ms later:

```
17:54:12,570 [pid 15336] --- log file opened ---
17:54:12,930 [pid 15336] --- server shut down (pid 15336) ---
```

**And the user had closed nothing.** Both sessions were reaped by the idle
timer, days earlier — and reaped *between loop iterations*:

```
22:25:10  wakeup armed: delay=1800s  'Autonomous-loop wakeup (scheduled by you)...'
22:26:45  runtime s5 idle for 300s — tearing down            <- 95 seconds later

01:30:15  wakeup armed: delay=1500s  'Autonomous-loop wakeup (scheduled by you)...'
01:31:50  runtime s6 idle for 300s but still running 1 background task(s) — deferring
01:36:48  bg task buj4ncnuw completed
01:36:50  runtime s6 idle for 300s — tearing down            <- 19 minutes still to run
```

For s6 the background task was the *only* thing holding it open; the moment it
finished, the runtime went.

### A session with work scheduled is waiting, not idle

`_idle_teardown_after` was taught in September that "a session that is working
is not idle" — it defers on `state.busy` and on running background tasks. **A
pending wakeup was never part of that**, and an autonomous loop between
iterations is idle by definition: waiting is the whole activity. Worse,
`state.wakeup_at` lives only in memory, so reaping cancels the loop outright
and leaves nothing to restore it from. The loops stopped days ago, silently.

The guard now also defers on a wakeup — but only one still in the *future*. A
stale past timestamp means the wakeup should already have fired, and deferring
on it would pin the runtime forever on a schedule nothing will honour.

*This is the third time this teardown has been found reaping something it
should not, and the second time my own fix for it was incomplete: the entry
above it cites an autonomous-loop session as the worst case and still only
covered the mid-turn half.*

### The banner was guessing

"The server was restarted (or the session was closed)" was a guess offered as
an explanation, and it sent the user looking for a restart that never happened.
Teardowns now record why, and the banner reads them:

> This tab's session (E OSc) was closed after 5 minutes with no tab connected
> at 2026-09-19 01:36. Its conversation is safe — reopen it from the list
> below to carry on.

The old wording survives only for a rid we genuinely cannot explain — one from
a previous hub, or a reboot that restored old tabs. The record is bounded at 32
entries: it is a courtesy for reconnecting tabs, not a log.

**Verified:** `tests/test_idle_teardown.py` (+10) and the `wakeupidle` mutation
target (`server.py` × 8), 8/8 after repair; `idle` re-swept 12/12; full suite
1,074 passed. Two survivors on the first sweep: one was a real gap (nothing
checked that the *idle* path passes its own reason, so "was closed" would have
read as an ordinary close and hidden the five-minute rule), and one was
equivalent — moving the record below `runtimes.pop` changes nothing, since
popping the registry entry does not touch `rt.state`. A comment claiming that
position was load-bearing has been corrected.

### The restart half — also fixed

A wakeup lived only in memory, so a hub restart cancelled every schedule just
as quietly as the reaper did. Asked which behaviour a user would expect, the
answer settled it: *"i guess my loops are mostly unattended."* Restoring a
schedule only when someone next **opens** the session would have been the safe,
queue-shaped design — and decoration, for a loop whose entire purpose is
running while nobody watches. So `wakeup_store.py` persists them and the hub
resurrects the sessions itself at startup.

**That is the most dangerous thing the hub does, and every restraint on it is
deliberate.** A wakeup carries a prompt that is *sent as a real turn*,
unattended, in a session the user did not open — the same shape as the harm the
persisted prompt queue once caused. So a record is session-scoped and must
match its own slot; it expires; only `MAX_RESURRECT` sessions come back per
boot (each is a CLI and a transcript load, on a machine that has exhausted its
commit limit before); a session already running is never revived on top of
itself; an overdue one waits `WAKEUP_RESTORE_SETTLE_S` so tabs can reconnect
before a turn starts; and the session announces why it woke up.

The interesting rule is the **lateness budget**: a wakeup may fire late by at
most its own cadence (`due_at - armed_at`, floored at 1 min and capped at 1 h).
A loop that ticks every twenty minutes has no business firing eight hours late
on a plan that has gone stale, so past that budget it is left *paused* — the
record stays on disk, and opening the session is what surfaces it. Derived
rather than configured, so a fast loop tolerates little lateness and a slow one
more, with no knob to get wrong.

**Verified:** `tests/test_wakeup_store.py` (34) and the `wakestore`
(`wakeup_store.py` × 12) and `wakerevive` (`server.py` × 5) mutation targets,
17/17 after repair. **Four of the five `wakerevive` mutants survived the first
sweep**, and all four for the same reason: the tests were source-greps. One
asserted the source contained `live_sids` — which it still did after the guard
became `if False:` — and another looked for `system_msg` in a function whose
broadcast had been redirected to nowhere. They are behavioural now: fake
runtimes, real resurrection, assertions on what was created, armed and sent.
The fifth survivor was equivalent (a negative-interval guard the `max()` floor
already covers) and was removed with a note.

**Correction (2026-10-21):** one source-grep was kept beside its behavioural
rewrite, under the same name (`test_a_revived_session_says_why_it_woke_up`)
and later in the file, so it replaced the rewrite, which never ran. The mutant
meant for it was caught only because it called a `_noop_broadcast` that does
not exist. The source-grep is gone, and the mutant now deletes the broadcast,
which the behavioural test catches.

## `/btw` waited behind the queue it exists to jump — FIXED (2026-09-18)

> "I did a /btw and it didn't send it and show me the result until after the
> turn ended. That seems to defeat the purpose of a /btw?"

Two separate things, and only one of them was fixable.

### The bug: it went to the back of the queue

A `/btw` typed *during* a turn lands on the event queue and is drained by
`_between_turns` when the turn ends. That branch did:

```python
elif kind == "btw":
    # Side question — for now, queue as regular message.
    state.queued_prompts.append(payload)
```

**Appended.** So an aside typed during a turn waited behind every prompt already
queued — while the *idle* path returns the `/btw` text immediately, ahead of the
queue. The same gesture made three seconds earlier was silently demoted, and
design.md had been asserting the opposite all along: "`/btw`, whose entire
purpose is to jump the queue". It now goes to the front.

It goes there *in the order typed*: pushing each aside as it arrives reverses
two typed in one turn, which the first draft of the fix did and a test caught
immediately.

### The part that is not a bug: it cannot answer mid-turn

**A turn owns the single CLI.** Nothing can be answered while one is running —
and shoving a prompt at a busy CLI is not merely late but unsafe: measured
2026-09-16, a prompt sent into a live stream was removed by the CLI itself with
`reason: "absorbed_mid_turn"` and never reached the model. So "the moment the
turn ends, ahead of everything else" is the best available behaviour, and it is
what `/btw` now does.

### The documentation was promising something that was never built

`/btw` was advertised as "side question in **separate context**" in both the
README and `/help`, and the implementation comment admitted the gap — *"for
now, queue as regular message. Full /btw implementation would run in a separate
context."* It has always been an ordinary prompt in the main conversation.

### What it is supposed to be — NOW BUILT (2026-09-18)

Asked to confirm: *"I think /btw is supposed to create a new conversation
instance with the same context but copied so it doesn't interfere with the
original, that runs as the current turn is running."* That is the intent, and
**the SDK supports it directly**:

```python
fork_session: bool = False
"""When true, resumed sessions fork to a new session ID rather than
continuing the previous one."""
```

So `resume=<current sid>, fork_session=True` on a second `ClaudeSDKClient` is
the whole mechanism: same context, new session id, original untouched, and
genuinely concurrent with the live turn because it is a separate CLI process.
No transcript copying, no synthetic bookkeeping.

An earlier note here proposed copying the session file with `copy_session.py`
and called a second CLI a workaround. That was wrong — it was written without
checking whether the SDK could fork natively, which it can. Corrected rather
than deleted, because the wrong version is the more instructive one: the
"expensive hack" framing came from only ever looking at our own code.

Built. `SDKBridge.run_btw` spawns it as an `asyncio.Task` so it never touches
the worker, and `server.py` routes `btw` straight there — reaching the event
queue at all is what made it wait for the turn.

**Verified end-to-end rather than on the flag's say-so**, and deliberately
against a throwaway session: had `fork_session` not behaved as documented, the
fork would have appended to a live conversation mid-turn. A base session was
created, told a codeword, then forked:

```
base session: b18aaa20…   base transcript bytes: 16124
fork session: cfc2fc45…   answer: TANGERINE
NEW SESSION ID: True
base transcript unchanged: True (16124 -> 16124)
HAS CONTEXT: True
```

New id, byte-identical original, and it answered from context.

The costs are real and unchanged: a CLI process per aside, a transcript load
before it can answer, and a full context's worth of tokens. Hence one at a
time.

**The foreign-holder hazard — also fixed.** The forked CLI is launched with
`--resume <the same session id>`, which is exactly the pattern
`proc_guard.find_foreign_claude_for_session` scans for, and that scan is what
stops a session opening. Our own tree is excluded so a hub never trips its own
guard, but another hub scanning during the seconds a fork lives would have seen
the session as held elsewhere. Both scanners — the duplicate check and the
holder map the lobby reads — now skip `--fork-session` processes.

Two things that test would have missed if written carelessly, and did not:
a **control** proving a plain foreign `--resume` is still detected (without it
the skip test passes because the harness matches nothing), and the mutation
sweep's survivor — nothing pinned that the flag is matched as an *argument*
rather than a substring of the joined line, so a session whose prompt discussed
`--fork-session` would have been waved through and the duplicate guard disabled
for a conversation something really was driving.

**Verified:** `tests/test_proc_guard.py` (+8) and the `forkskip` mutation target
(`proc_guard.py` × 5), 5/5 after that gap was closed. The flag name itself is
pinned against the SDK source, since a filter watching for the wrong spelling
fails silently and looks like it works.

**Verified:** `tests/test_queue_drain.py` (+3) and the `btw` mutation target
(`sdk_bridge.py` × 4), 4/4. One full-suite run showed
`test_frontend_js_suite[hidden_window.test.js]` timing out; the run took 586 s
against its usual ~85 s (a loaded machine), and the test passes on its own.
1,031 passed otherwise.

## Background tasks that never end, and the statistic that hid them — FIXED (2026-09-16)

> "it still happens all the time that i still see a background task in the pane
> but the model claims it's done with everything. for example, right now, the
> 'lithic' session is completely done, but background tasks shows 'Find every
> script that writes into D:\github'"

**My earlier answer to this was wrong, and wrong in an instructive way.** Asked
whether the task registry could be trusted, I measured 44 unmatched starts out
of 50,886 and reported ~0.1%. True, and beside the point: *a stuck row never
clears*, so an event rate of 0.1% is a panel that is permanently wrong. The
question was about standing state; I answered with a rate. Measured properly,
per hub process:

| hub pid | stuck | started |
|---|---|---|
| 104628 | 12 | 5,577 |
| 3640 | 7 | 13,074 |
| 128856 | 6 | 6,823 |
| 132168 | 3 | 1,427 |
| 21996 (fresh) | 2 | 277 |

**Twelve of twelve hub processes had them.** A freshly restarted hub had two
within its first 277 tasks.

The supporting claim was worse. I said "almost all the rest are accounted for
by an announced orphan, a teardown or a reconnect" — that classifier searched
the next 600 lines of a log where a dozen sessions interleave, so it matched
*something* nearly always. It was noise dressed as evidence, and it let me
dismiss exactly the population being asked about.

### The rows are real hung processes

The reported task was still there:

```
pid 34752  started 16:27:15  cpu_time=0.0s  status=running
    grep -rliE "[d]:.github" --include=*.bat ... .
```

Zero CPU in twenty minutes, output file frozen at 50 bytes since three seconds
*before* the task was registered. Its transcript record explains where it came
from: `"Command did not complete within its 420s timeout and was moved to the
background (ID: bnexix9sl)"` — a foreground Bash auto-promoted on timeout, not
a task the model chose to background. The model then read the partial output
file directly and moved on, which is why it considered itself done.

So the panel, the CLI and the model were each telling the truth about different
things. The panel was the *only* thing reporting an abandoned hung process.

### What was built

`bg_stall.py` never decides a task is finished — it decides whether one is
still *doing* anything, from three signals over the task's process tree:
output-file movement, CPU time, and disk-I/O operation counts. All three still
for 300 s ⇒ `STALLED`. I/O is there because CPU misses a whole class of work —
a copy, a tree walk, a network pull burns almost no CPU and may write nothing
to its own output file for minutes — and because it is what distinguishes
*doing* I/O from being *blocked* on it, which is what the reported grep was. Process unidentifiable ⇒ at worst
`QUIET`, which annotates and changes nothing, because "I lost track of it" is a
statement about us rather than the task.

`STALLED` changes *holds*, not rows. Six places let background work defer
something — idle teardown, a deferred `/model`, its flush, the `bg-all-done`
wakeup, the context trim, bg-wait parking — and all six now ask
`_active_bg_tasks()`. That matters most for the teardown, whose deferral was
made deliberately unbounded on the reasoning that "a session that keeps working
is succeeding at its job": a task burning no CPU isn't working, and would have
pinned the runtime until the hub died.

The row stays, annotated with the observation (`no output or CPU for 20m`), not
a verdict (`hung`) — the first is checkable, the second is a conclusion we
cannot reach about a task that may be blocked on something imminent. Rows with
an identified process get a kill button (`POST /api/bg/kill`), which re-checks
`create_time` before killing so a recycled pid cannot be shot. Nothing kills on
a timer.

**Verified:** `tests/test_bg_stall.py` (40), mutation targets `bgstall`
(`bg_stall.py` × 23) and `bgstall-wire` (`state.py` × 3), 26/26 after repair;
full suite 1,029 passed. The path derivation and process matching were then
checked against a *live* background task rather than only fixtures, which is
what caught the last defect: `process_cpu_seconds` measured the task's shell
alone, and a shell sleeps while its child does the work — so a task compiling
quietly would have read as zero CPU, zero output, and been declared stalled.
It now sums the process tree. Probing a live task again, after
adding the I/O signal, caught two more: the command match was defeated by the
CLI's wrapping (quotes stripped, slashes flipped, newlines flattened), so every
such task was unidentifiable and kept its gate holds forever; and the
wrapper-chain tie-break took the *innermost* match, left over from when only
the matched process was measured rather than its subtree. Two survivors on the first sweep: one aimed at a
*duplicated* copy of the quiet-clock computation (`stall_state` and `quiet_for`
each had one — now a single implementation), and one equivalent guard, deleted
with a note. The first sweep also caught a real bug in the first draft: I had
used `min` where the meaning is "the most recent evidence of activity", which
called a task stalled while its output file was still growing.

## A prompt sent during a ghost turn was echoed and then swallowed — FIXED (2026-09-16)

> "I sent this prompt to the Good Photons session [...] it showed it sent as a
> 'You:' message, but it just kept working and never answered me."

The log has all of it:

```
08:55:01  run_turn exit: normal (turns=62)          <- real turn ends
08:56:07  bg task bheyhqc8u completed
08:56:17  ghost turn begin: SDK streaming without active run_turn
08:59:14  run_turn start: ta.is_set=False queue_size=0 state.busy=True
          prompt='You said the 5x map bought 25%...'
09:18:33  run_turn ResultMessage: subtype=success elapsed=1159.1s
09:18:33  run_turn exit: normal (turns=63)
```

A background task woke the model into a **ghost turn** — a stream with no
`run_turn` consuming it. Ghost turns set `state.busy` but not `turn_active`, so
the worker was parked in `_await_next_prompt()`, looking idle while the CLI was
three minutes into an answer.

**Routing was correct.** `server.py` saw `state.busy` and queued the prompt. The
queue poke then woke the parked worker, which popped it — that pop is what
emits the `You:` echo — and started a turn on top of the live stream. That turn
consumed the *ghost* turn's terminating ResultMessage (note `elapsed=1159.1s`:
that is the ghost turn's duration measured from its own start, not this turn's)
and exited "normally" with `turns=63`, having answered nothing.

**The prompt was not merely delayed — the CLI discarded it.** Its own
transcript records the whole life of it:

```
12:59:14.189Z  queue-operation  enqueue  "You said the 5x map bought 25%..."
13:06:17.594Z  queue-operation  remove   reason: "absorbed_mid_turn"
```

(UTC; 08:59:14 and 09:06:17 local.) There is **no `user` record for it
anywhere in the session** — it never became a message the model could see. We
handed it to a CLI that was already mid-stream, and seven minutes later, when a
background task's notification landed, the CLI concluded the running turn had
absorbed it and removed it. So the question was never asked, and no amount of
waiting would have produced an answer.

`_await_interrupt_settled` already guarded this identical race when an
*interrupt* caused it, and its docstring describes the same mechanism
("the dispatcher handed the *previous* stream's terminator to the *new* turn").
Nothing guarded it when a background task caused it instead.

**The park point's own comment carried the bad assumption:** *"A queued user
prompt is always sendable once we're back to waiting."* True for a ghost turn
that streams briefly. False for one that runs nineteen minutes.

### The fix is a decline, not a resume

One check in the `wakeup` branch of `_await_next_prompt()`, next to the
identical `state.connecting` one: **don't pop while `state.busy`**. A real
`run_turn` can never be active at that park point — the worker would be inside
it — so `state.busy` there means exactly "a ghost turn is streaming". The
prompt stays in the queue pane, visibly pending, instead of being echoed into
the transcript and lost.

The resume half already existed: `_end_ghost_turn()` has poked the worker with
`queue-edit-done` all along, for precisely this case. It was written for ghost
turns that stream briefly and works unchanged for long ones. **An early draft
of this fix added a second poke there; the mutation sweep caught it as
redundant** — the new mutation removes the *existing* poke instead, which is
the line actually holding the contract up.

`run_turn` also waits on `_await_ghost_settled()` next to the interrupt guard,
covering every other path in. Timeout 1800 s, not the interrupt guard's 5 s,
because a ghost turn is real work and starting early is the bug; finite only so
a terminator that never lands can't wedge the session.

**Verified:** `tests/test_prompt_during_ghost_turn.py` (13) and the
`ghostqueue` mutation target (`sdk_bridge.py` × 8), 8/8. The one survivor on
the first sweep was the redundant poke described above — a test passing because
the *old* code was already correct, which is the useful kind of survivor. Full
suite 989 passed.

## A resumed session had no idea its background tasks were gone — FIXED (2026-09-16)

> "if the session is automatically continued, the agent has no idea that any
> background tasks it had been running were aborted. is there any way to tell
> it? i guess not because the resume was done by the cli?"

Half right. We can't get **in front of** the resumed turn — the CLI's
conversationRecovery re-enqueues it during session load, before our `connect()`
returns, so anything we send is behind it in the CLI's command queue. But the
reason the model was never told had nothing to do with the CLI. Three holes,
all ours:

1. **`_orphan_bg_tasks()` told the browser and not the model.** It has named
   orphaned tasks in the UI since 2026-08. The model — the thing actually
   waiting on those `TaskOutput` handles — was never in the loop, on any
   orphan path.
2. **A teardown told nobody.** `_orphan_bg_tasks()` is wired only to the
   reconnect paths; `_teardown_runtime` never calls it. There are **zero**
   orphan announcements in the entire 2026-09-16 log, including the 04:01
   teardown that started all of this.
3. **After a teardown we didn't even know.** `State.background_tasks` mirrors
   the CLI's registry in memory; `session.py` persisted the prompt queue and
   nothing else. A fresh runtime started empty, so there was nothing to report
   even if someone had asked for it.

### Could the record even be trusted?

Asked directly — *"i think that knowledge might often be incorrect, because
the client seems to often have bg tasks showing that were already finished"* —
and worth measuring before building on it, because a stale claim is worse than
no claim: the model *acts* on it.

Across 715,914 log lines: **50,886** tasks started, **50,841** completed. Of
the 44 unmatched, 4 had started within the hour (still running), and almost all
the rest are accounted for by an announced orphan, a teardown or a reconnect —
leaving about **4 in 50,886** unexplained. There is one registration site,
keyed by the CLI's own `task_id`, so there is no second key that could strand a
phantom row. Completed tasks do linger in the panel, deliberately, for
`panel_grace` = 10 s.

**The remembered behaviour was real, and is what produced those numbers.**
`_orphan_bg_tasks`'s own docstring records it: the loss "used to be a bare
`log.info` into a file nobody reads", so tasks orphaned by a reconnect stayed
in the panel forever, dead. 14 of the unmatched starts are that fix working.

### But "running when we last heard" is not "failed"

At 04:01:34,445 a teardown began; two background tasks logged **completed** at
04:01:35,327 and 04:01:36,182 — one and two seconds into it. (The bg log lines
carry no runtime id, so whether those two were OSc's can't be proven from the
log; the race is real either way.) So the record is a list of tasks whose
outcome is **unknown**, and the notice says exactly that: it names them, says
how long each had been running, says the results and notifications are gone,
and tells the model to check for effects before re-running and not to wait on
them. It never says "aborted".

### What was built

The live set is mirrored to `<config-dir>/orchestrator2/bgtasks/`, keyed by cwd
and session id, written on every start and finish. `connect()` reads it back
once for the session being resumed, announces it, and erases it.
`_orphan_bg_tasks()` erases it too, so a loss announced live isn't re-announced
later. The paths that clear the in-memory registry on shutdown deliberately do
**not** save — the record's whole job is to outlive them — and the test suite
pins the save-site count so a fourth one can't quietly appear.

`/clear` is deliberately exempt from telling the model: it wipes the
conversation, so the notice would land in a context that has no memory of
starting the work it describes. The browser is still told there too.

Delivery is a **queued prompt at the front of the queue**, as asked: visible in
the left pane, sent immediately if nothing is running. Front rather than back
because it is context for whatever the session does next — appended, a prompt
queued earlier would be answered by a model that still thought its background
work was alive. Merging it into your own next prompt is deliberately not
automatic; `merge all` already does that on request.

**Verified:** `tests/test_lost_bg_tasks.py` (31), mutation targets `lostbg`
(`sdk_bridge.py` × 8) and `lostbg-session` (`session.py` × 10), 18/18 after
repair; full suite 976 passed. Four survivors on the first sweep and three were the same shape — *a
test that passed for the wrong reason*. `test_another_sessions_record_is_never_read`
loaded with a different session id, which changes the **filename**, so it never
exercised the recorded-id gate at all; it now writes a mismatched id into the
right path, the way a reused slot would. The fourth was equivalent (an early-out
guarding a call that has the same gate inside) and was deleted with a note
rather than covered.

## A resumed session finished its old turn without telling anyone — FIXED (2026-09-16)

> "E OSc showed under recents, but when i loaded it, it was apparently still
> doing a turn. even though it was under recents, and even though the tab had
> been closed for a long time."

Two claims, and only one of them was a bug.

**The lobby was right.** The session genuinely was not running. `/api/running`
listed it as runtime `s13` created 06:23:00, and the only `claude.exe` holding
that session id (pid 52792, `--resume 1aa74fb0-…`) started 06:23:**01** — one
second *after* the runtime, with a parent chain leading back to the hub. That
is s13's own CLI, not a survivor of the old tab. Recents was correct.

*(An intermediate reading said otherwise: a `--resume` scan missed the flag
because the command lines were truncated at 230 characters, which briefly
looked like broken foreign-holder detection. Re-reading the full command lines
found `--resume <sid>` on all five live CLIs. `proc_guard` is fine.)*

**It really was mid-turn, and we started it.** The chain, from the log:

```
09-11 19:24:24  runtime s3 started (cwd=E:\...\os, resume=1aa74fb0-…)
09-16 04:01:32  bg task bpj3iib57 started: during_turn=True      <- working
09-16 04:01:34  runtime s3 idle for 300s — tearing down
09-16 04:01:34  run_turn finally: normal_completion=False exit_exc=CancelledError
09-16 04:01:39  reaped 7 orphaned MCP/tool process(es)
09-16 06:23:00  runtime s13 started (resume=1aa74fb0-…)          <- user opens it
09-16 06:23:30  ghost turn begin: SDK streaming without active run_turn
```

The turn was killed at 04:01 by the idle teardown of a *working* runtime — the
fourth occurrence of that bug, in a hub too old to have the fix. At 06:23 the
session was opened, and `CLAUDE_CODE_RESUME_INTERRUPTED_TURN=1` (which we set
on every connect, deliberately — see design.md §6) made the CLI pick the
unfinished turn back up. Thirty seconds later it was streaming.

**So the defect is the silence.** Recovering the turn is the behaviour we
want; doing it with no announcement means output appears with nobody having
typed anything, and the only trace is a `WARNING` in a log the user is not
reading. The session now says so, once, in the transcript: *"Continuing a turn
that was interrupted before this session was last closed. Nothing was sent
from here — the CLI picked the unfinished turn back up on resume. Use the
interrupt button (Ctrl+C) to stop it."*

The hard part is **not** saying it the rest of the time. Most ghost turns are
a background task's `<task-notification>` waking the model mid-session, and
announcing an interruption there would be a lie told several times a session.
The discriminator is `_unprompted_resume_pending`: armed at connect only when
the connect carries `resume=`, cleared the instant `run_turn` sends a prompt,
consumed by the ghost-turn path. True in exactly one window — *resumed, and we
have not asked for anything yet* — in which no other author is possible.

**Verified:** `tests/test_resumed_turn_notice.py` (15) and the `resumenotice`
mutation target (`sdk_bridge.py` × 9), all caught on the first sweep. The
mutations that matter are the two opposite failures: never announcing (the
reported bug) and always announcing (the lie). Both die.

## A tab that lost its session could never reopen it — FIXED (2026-09-16)

**Reported:** *"my E OSc session somehow turned into a sessions window. so i
clicked on 'E OSc' in the recents list to try to reload it. every time i click
on it, it does nothing."*

Both halves were one bug, and "every time" was the tell: nothing about the
situation changed by clicking again, because the click was a **self-focus**.

`onAttached` stamps a tab `window.name = 'orch2-sess-<sid>'` so other tabs can
raise it instead of opening a duplicate. When that session's runtime went away,
the server pushed a `lobby_notice`, and `showNotice` forces the lobby in front
— but left `_hasSession` true, so the landing path that resets the name never
ran. (`onSessionClosed` *does* reset it; that is a different route, and not the
one this took.) The tab was then a lobby wearing a session's name.

Then `_focusOrOpen(url, 'orch2-sess-<sid>')` ran `window.open('', name)`.
**Browsing-context lookup by name checks the current context first**, so the
tab got *itself* back — found it non-blank, and called `focus()` on the window
that already had focus. That was the click's entire effect.

Two fixes, because the two halves fail independently:

* `_focusOrOpen` now returns early when `w === window` and navigates here.
  Navigating is also the *right* answer: "focus the tab showing this session",
  when that tab is this one, means show it. This holds however the name went
  stale.
* `showNotice` relinquishes the per-session name. A notice forces the lobby in
  front, so whatever the tab was showing, it is not showing it now — and
  keeping the name makes this tab the target of every *other* tab's "focus the
  tab with this session", handing them a lobby. That is the same bug seen from
  outside, which the first fix does not address.

`E OSc`'s runtime was indeed gone: `/api/running` showed `E OSb`, `E OSa`,
`Good Photons` and `orchestrator2c`, and no OSc.

**Verified:** 4 tests and the `staletab` mutation target (`static/lobby.js`
× 4), all caught.

### The test passed for the wrong reason, twice

Worth recording, because both mistakes are invisible without a sweep:

1. **The harness had no page URL.** jsdom cannot resolve a relative href
   against `about:blank`, so assigning one *throws*, and a throw escaping
   mid-handler hid what the handler would have done next — masking the
   difference between fixed and mutant entirely. `makePage` now builds its
   JSDOM with a real `url`, where jsdom merely declines to navigate.
2. **`render()` reset the very name under test.** Rendering into a
   never-attached tab is itself a landing, which sets `window.name` to
   `orch2-lobby`; the test set the stale name *before* rendering, so by the
   time it clicked there was no stale name left. It is now applied after the
   render — matching the real sequence: attach, session dies, notice, name left
   behind.

Both were only exposed by the mutation surviving. The tests were green
throughout.

## The side panels were unreachable on mobile — in practice, not in code — FIXED (2026-09-14)

**Reported:** *"on mobile, i can't see any of the side panes including queued
prompts."*

The mechanism was **already correct**, which is why reading the CSS and the JS
got nowhere. `tools/probe_mobile_sidebar.py` (new) loads the real page at a
412×915 phone viewport against a live hub and measures: the toggle is on screen
at (8, 801), tapping it puts a 350×915 sidebar in front, all four panels
render. The panes were one tap away the whole time.

What was wrong was that nothing made that tap findable:

* **An unlabelled 30×25 cog next to a labelled "☰ Sessions".** Beside a
  labelled sibling, a bare glyph reads as decoration. It now says
  **"⚙ Panels"**, at 73×32. Notably the *same* media-query block already
  sizes `#send-btn`, `#input-box` and the lobby's buttons for a finger — the
  toggle was simply missed when that pass was done.
* **Nothing gave a reason to tap it.** The status bar says `bg wait (1)` out
  loud but has never mentioned queued prompts, so the one panel with something
  in it was the one panel with no outward sign. The toggle now carries the
  queue count when non-zero.

Two design choices inside that badge: it counts **the queue only**, not a sum
across panels, because a single number standing for several different things
is a number you cannot act on; and it is **hidden at zero**, because a badge
that is always present stops being a signal.

### Two plausible theories the probe killed

Worth recording, because both were confident guesses that reading the source
supported and measurement refused:

1. *"The status bar scrolls horizontally, so the toggle scrolls out of reach."*
   It does not overflow on a phone — the mobile rules hide the labels and
   separators, so `scrollWidth == clientWidth == 396`. The toggle is still at
   x=8 after scrolling to the far end.
2. *"A bare `/` never attaches, so the lobby covers everything."* The lobby
   does stay up on a bare `/` — **deliberately**, as the hub's front door
   (`websocket_endpoint`'s landing branch says so). With `?rid=` it attaches in
   under a second.

**Verified:** 8 tests in `tests/reconnect_on_show.test.js` (toggle label, badge
appears/clears/explains itself, open/close, backdrop-closes) and the
`panelstoggle` mutation target (`static/status.js` × 6), all caught.

## Only one orchestrator2 tab was possible on mobile — FIXED (2026-09-14)

**Reported:** *"on mobile (android chrome at least) i seem to only be able to
have one orchestrator2 tab open at a time. i go to sessions, it replaces the
current tab with sessions. i click on a session, it replaces the tab with that
session."*

Accurate, and the cause was structural rather than a bug in the mobile path.
The lobby's cards were `<div>`s with click handlers, and **a click handler has
no "open in new tab"**: long-press offers nothing, and neither does
ctrl/middle-click on a desktop. Combined with the (correct) mobile decision to
switch the current tab in place — a page cannot raise or focus another tab on
Android Chrome or iOS Safari, so opening one would strand the user on a
background tab — the in-place switch was the *only* route to a session. One
tab was all you could have.

**Fix: hand the job to the browser.** The card and recent-item titles, and the
☰ Sessions control, are now anchors carrying the URL the click handler would
navigate to (`?rid=` for a local runtime, `?open=&cwd=&account=` otherwise).
The delegated handlers `preventDefault()` a *plain* click, so every existing
flow is byte-for-byte unchanged, and deliberately **do not touch a modified
one** — ctrl, cmd, shift, alt or middle-click is the user asking the browser
for a new tab, and swallowing it would take back the capability the anchors
exist to provide.

Not a new control, because the platform already has one: it is the affordance
users know, it works in contexts a page-level button cannot (long-press, drag
to bookmarks, copy link), and it costs no UI. A one-line hint in the lobby
makes it discoverable on mobile, where nothing else advertises it.

**Verified:** 12 tests across `tests/lobby_running_card.test.js` and
`tests/reconnect_on_show.test.js`, and a new `newtab` mutation target
(`static/lobby.js` × 12), all caught — including "a modified click is
swallowed too, so no new tab ever opens" and one per modifier key, since
missing any single one silently removes the gesture for a whole platform.

Two things came out of the sweep:

* **`newtab` needs two test files.** The markup is checkable against the module
  alone in jsdom, but what a *click* does needs the whole app in the real page.
  `tools/mutate.py`'s node runner took one file; it now runs several and
  requires all to pass, the way the pytest runner already did.
* **Two `lobbycard` mutations went stale** the moment the title stopped being a
  `<span>`, and reported as `anchor not unique` rather than passing silently —
  which is the sweep catching a change to the code it pins. Re-anchored.

## A session was torn down for having no socket open, not for being idle — FIXED (2026-09-14)

**Reported:** *"i think if the only web connection to a session is via mobile,
it shouldn't have a session timeout for the web connection because phones often
go to sleep"*. Correct, and reading that path turned up a second, worse case in
the same three lines.

`_idle_teardown_after` tested exactly one thing: `not rt.clients`. "No socket is
open" was standing in for "nobody cares about this session", and it is a bad
proxy twice over.

### 1. A sleeping phone is not a viewer leaving

Phones suspend their browser a minute or two after the screen locks — well
inside the 300 s default. So the session whose *only* viewer is a phone gets
reaped while that viewer is still using it. Worse, the frontend already
reconnects on `visibilitychange`, so the user unlocks the phone and watches the
tab reconnect to a session that no longer exists.

The socket's `User-Agent` is recorded **at accept** into `_mobile_ws`, and
`_maybe_start_idle_timer` picks its timeout from the *last viewer to leave*:
`--mobile-idle-timeout`, default **0 = never**.

Read at accept rather than asked of the page on purpose: the fact is needed at
the moment the socket *dies*, which on a sleeping phone is exactly when the page
is no longer running to answer. `_MOBILE_UA_RE` mirrors `lobby.js`'s
`_isMobile()` regex deliberately — the two decide the same thing about the same
client, and disagreeing would be worse than either being wrong. Shared blind
spot: iPadOS Safari reports a desktop UA, so an iPad counts as a desktop.

**Known limitation, stated rather than papered over.** A *laptop* suspending has
the same shape and is not covered. Generalising to "any abnormal close" would
catch it, but 1006 is common enough — a crashed tab, flaky wifi — that almost
every session would become exempt, so the narrower and more stable signal won.

### 2. A session that is working is not idle

This one was not reported and is the more damaging of the two: **a turn left
running was killed mid-edit**, along with any background tasks it had spawned,
five minutes after the last tab closed. Closing the tab is precisely what you do
*because* a server-side agent keeps working without you.

**It happened four times, and the log records all four.** Asked afterwards
"which session was closed mid-write?", so the claim was checked rather than
left as a reading of the code. Across 686,310 log lines there are 206 idle
teardowns; exactly four are followed, in the *same process*, by a turn dying
of `CancelledError` within milliseconds:

| when | runtime | hub pid | gap |
|---|---|---|---|
| 2026-07-18 21:00:24 | `s6` | 8808 | +1 ms |
| 2026-08-15 18:36:44 | `s3` | 6760 | +3 ms |
| 2026-09-08 05:51:57 | `s4` | 132168 | +2 ms |
| 2026-09-16 04:01:34 | `s3` | 20276 | +1 ms |

The fourth landed **two days after the fix was written**, and is not a
regression: hub pid 20276 started 2026-09-11 19:24 and had never been
restarted, so it was still running pre-fix code. A fix on disk is not a fix in
the process -- which is the entire reason the lobby grew a staleness banner,
and that banner was not running in that hub either. It cost that session a
turn and 7 orphaned MCP processes, and it is what produced the resumed-turn
report below.

The last one is fully reconstructable and is the worst case the design allows:

```
04:52:45  run_turn start  bridge=78c0  'Autonomous-loop wakeup (scheduled by
                                        you). Resume work now: ...'
05:51:26  bg task bubqawmqp (Fix import and test) started  during_turn=True
05:51:57,730  runtime s4 idle for 300s - tearing down
05:51:57,732  run_turn finally: normal_completion=False exit_exc=CancelledError
05:51:57,733  run_turn cancelled - worker_loop exiting
05:51:57,733  dispatcher cancelled: gen=1 msgs=14824
05:52:02,906  reaped 13 orphaned MCP/tool process(es)
```

A **59-minute** turn, thirty-one seconds after it started a task called "Fix
import and test", killed for having no viewer. It was an *autonomous-loop*
session -- which is the shape most exposed to this, because working unattended
with no tab open is exactly what it is for, and "no tab open" was the entire
test.

`_idle_teardown_after` now re-arms when `state.busy` or `background_tasks` is
non-empty, and reaps on the first pass after the session goes quiet. Unbounded,
unlike the wakeup deferral (which *is* capped): a wakeup that keeps landing
mid-turn has already failed at its job, whereas a session that keeps working is
succeeding at its, and a genuinely wedged one is still closable from the lobby.

The runtime remembers whether its countdown is the mobile one (`idle_mobile`),
so a deferral re-arms with the grace it was armed with instead of quietly
dropping onto the short clock — which would have reaped the phone-viewed
session after all, just five minutes later.

**Verified:** `tests/test_idle_teardown.py` (22) and the `idle` mutation target
(`server.py` × 12), all caught.

Two survivors on the first sweep, and they are the usual two shapes. *The
production registration line was untested* — every test went through a helper
that **replicated** what `websocket_endpoint` does at accept, so deleting the
real line changed nothing observable; there is now a test that drives the
endpoint itself with a socket that disconnects immediately. And clearing
`rt.idle_mobile` in `_cancel_idle_timer` was **unreachable**: its only reader is
the deferral re-arm, which always follows an arm that just wrote it. Deleted
rather than covered, with a comment saying why.

## A peer message ran as a turn without ever appearing in the queue pane — FIXED (2026-09-07)

**Reported:** *"when one agent sends a message to another agent, does that show
up in the queue in the left pane? it doesn't seem to?"* It did not.

`poll_agent_comms` appends delivered peer traffic straight to
`state.queued_prompts`. That container notifies two subscribers — persistence
(`on_change`) and the worker poke (`add_listener`) — and **neither pushes
anything to the browser**. The queue panel is refreshed by `queue_update`
broadcasts issued *by the call sites*, and `server.py`'s five writers all do it;
the bridge's own writer did not.

`SDKBridge._broadcast_queue` — written for exactly this, and documented as "the
twin of server.py's `_broadcast_queue_update`" — had **zero callers**.

So a peer message was queued, drained at the next turn boundary and *acted on*,
while never appearing in the pane it was sitting in. That is the worst
arrangement of the three possibilities: the session does something the operator
cannot see waiting to happen. `poll_agent_comms`'s own docstring even claimed it
"is visible in the queue panel".

**Fix, and where it was put.** Not a call in `poll_agent_comms` — wired to the
**container**, as a second listener beside the worker poke:

```python
state.queued_prompts.add_listener(self._poke_for_queued_prompt)
state.queued_prompts.add_listener(self._schedule_queue_push)
```

`PersistentDeque`'s docstring already gives the reason, one level up: *"every
'the prompt didn't send' bug in this project's history has been a writer that
forgot to poke. A writer added tomorrow gets it for free and cannot reintroduce
the bug."* This was the same class of bug with "broadcast" in place of "poke",
so it belongs in the same place. `server.py`'s explicit pushes stay — they
cover runtimes whose bridge is not wired yet, and a duplicate full-state push is
harmless.

Two details: `_fire` is **synchronous** and can run with no event loop at all (a
test, a worker thread), so the listener *schedules* and silently does nothing
when there is no loop — a missing panel refresh must never break a queue
operation. And a latch coalesces a burst, so an agent-comms poll delivering
three messages costs one broadcast rather than three.

**Verified:** the before/after was measured rather than assumed — with the
listener removed, one message produced `queue_update` broadcasts: 0 while
`queued_prompts` held 1. Pinned by 5 tests in
`tests/test_agent_comms_checklist.py` and the `queuepanel` mutation target
(`sdk_bridge.py` × 5, all caught).

## A scheduled wakeup was invisible in the status bar — FIXED (2026-09-07)

Requested alongside the agent-comms checklist: *"i'd like a status indicator
added to the status bar that indicates whether a wakeup or loop is scheduled
and maybe in how many seconds"*.

`/loop` made the wakeup loop **askable**; the bar makes it **visible**, which
is the difference between noticing a scheduled wakeup and having to suspect
one. A `loop` field appears with a live countdown when one is armed and is
hidden the rest of the time — most sessions never use the loop, and a
permanent `loop --` would be noise in a bar that is already full.

Three details that are not decoration:

- **The deadline crosses as a wall-clock epoch**, not the bridge's
  `time.monotonic()` value. The browser can only compare it against its own
  clock; a monotonic number would render as an arbitrary duration.
- **The countdown ticks locally.** Status pushes are ~2 s and can stall while
  the SDK blocks the event loop, and a countdown that freezes is worse than
  none.
- **The deferral count is shown.** "Armed" on its own implies it will fire; a
  non-zero count means the wakeup keeps landing mid-turn and is being pushed
  back, and past `WAKEUP_MAX_DEFERS` it is dropped rather than fired.

Cleared on every exit from the armed state — cancel, `/loop off`, fire, and
the deferral-cap drop — because a countdown that outlives its wakeup promises
a prompt that is not coming. Each of those four has its own mutation.

**Verified:** `tests/test_loop_control.py` (47) with the `loop` target
(`sdk_bridge.py` × 17), and `tests/reconnect_on_show.test.js` (34) with a new
`statusloop` target (`static/status.js` × 8).

Two things came out of that sweep. The harness stubbed `setInterval` to a
no-op, so "does the countdown tick" was unaskable — it now records intervals
and fires them explicitly against a controllable `Date.now`, since firing them
from `advance()` would run a 1 s ticker six hundred thousand times under the
existing `advance(600000)`. And `Math.max(0, deadline - now)` **survived**:
`left < 1` already covers a past deadline, so the clamp was unreachable. It was
deleted rather than covered, per the sweep's own rule that a mutation nothing
can distinguish is a fact about the code.

## Six `if (window.X)` guards were permanently false, silently — FIXED (2026-09-07)

**Reported:** *"i did /move and it's stuck on 'loading accounts'."*

The server was fine — both halves of the reply build in under 0.1 s and return
correct data. The account list arrived and was thrown away by this, in
`app.js`:

```js
if (window.Switch) Switch.renderAccounts(msg);
```

Every frontend module is `const Switch = (() => {…})()` at the top level of a
classic script. A top-level `const` creates a binding in the global
**declarative** environment record; only `var` and function declarations become
properties of `window`. So `window.Switch` was `undefined` — always. The guard
reads as caution and means *never*.

`commands.js` calls `Switch.open()` directly, so the overlay opened and said
"Loading accounts…" — and then nothing, forever.

**There were six**, every one of them dead:

| guard | what never happened |
|---|---|
| `window.Switch` (×3) | account list never rendered; switch errors never surfaced; the overlay never closed after a successful switch |
| `window.Lobby && Lobby.onReconnect` | a reconnected lobby never resubscribed to live updates |
| `window.Lobby && Lobby.showReloadingAndPoll` | the restart-in-progress UI never ran |
| `window.App && typeof App.openModal` (chat.js) | **every modal** — `/help`, `/status`, `/debug` — took the "App is not available" fallback and rendered inline |

That last one had been degrading `/help` for as long as the guard existed, and
quietly enough to read as a design choice.

**Fix:** `typeof X !== 'undefined'`, which is the correct test for a possibly
absent *lexical* binding (it does not throw when the name was never declared,
which is exactly the case the guard was written for).

### Why no test caught it

The jsdom harness ended with:

```js
+ '\n;window.App = App; window.Lobby = Lobby; window.Chat = Chat;'
```

**The fixture assigned the very properties the guards looked for.** It
manufactured a world the browser never provides, and made six dead branches
look alive. It did not assign `window.Switch` at all, which is why that path
was never exercised even by accident.

Now `window.__mods = {…}` — a deliberately test-only name that production code
cannot satisfy by accident — plus a test asserting that **no** module is
reachable as a `window` property, so a future `if (window.Chat)` fails loudly
instead of silently.

**Verified:** 7 new tests in `tests/reconnect_on_show.test.js`, and mutations
that restore each original guard verbatim: `app` (13/13) and a new `chat-modal`
target (2/2). The latter's first run had a survivor worth keeping — the modal
test asserted the modal opened but not that the content was not *also* echoed
inline, so "do both" slipped past.

**Standing lesson:** a test fixture that reaches into the module namespace must
do it under a name production never looks for. Anything else can accidentally
satisfy a production lookup, and then the test proves the opposite of what it
claims.

## `/switch` renamed to `/move`, internals included (2026-09-07)

Once the command could change **directory** as well as account, "switch" named
only half of what it did — and for most commands the one-line entry in `/help`
is all the documentation anyone reads. It is now `/move` (`/move <path>`
prefills the directory).

**No alias, and the rename goes all the way through**: the module (`Move`),
`static/move.js`, every `.move-*` CSS class, the `move_*` wire messages,
`_do_move` / `_move_accounts_payload` / `_move_dirs_payload`,
`tests/move_overlay.test.js`, `tests/test_move_directory.py`, and the
`movecopy` / `moveserver` / `moveui` / `movecmd` mutation targets.

**This reversed a decision made an hour earlier.** The first pass kept
`/switch` as an alias and left the internals alone, reasoning that renaming
them would churn `server.py`, `app.js`, the stylesheet, three test files and
every mutation anchor for no user-visible gain — and wrote a paragraph in
design.md explaining the mismatch so it was "documented rather than merely
tolerated".

Two things were wrong with that. The alias was justified by *other people's*
muscle memory, and there are no other people (`"i don't think anybody else uses
orchestrator2"`). And needing a paragraph to explain why a name is wrong is the
argument for fixing the name, not for keeping it: the explanation is a
permanent tax on every future reader, while the churn is paid once. "It's a lot
of mechanical edits" is not a reason — especially with 864 tests and 26
mutation targets to catch a slip.

**The one real hazard, and how it was handled.** `switch-cwd` is *both* a CSS
class in the overlay and the command kind for `/cwd` in `commands.py` /
`server.py`. A blanket `s/switch/move/` would have silently broken `/cwd`. The
rename script therefore worked from explicit per-file identifier lists, never a
global substitution, and the two uses were confirmed to live in disjoint files
first. Prose uses of the word ("a `/model` switch", "the external-access
switch") were left alone for the same reason.

Verified by re-resolving **every anchor of all 26 mutation targets** after the
rename (0 broken), then the full suite.

## A bug fixed on Sep 2 was still happening on Sep 7, because the hub had never restarted — FIXED (2026-09-07)

**Reported:** *"isn't the client supposed to wake up the model any time a
background task completes? one just completed in my Good Photons session and
didn't wake it up, it happened right after i did a model change."*

Accurate in every detail, including the connection to the model change — and
the bug was `A /model switch silently orphaned running background tasks, and
dropped the session out of bg-wait`, **fixed 2026-09-02**, five days earlier.

### How it was pinned down

The log had the answer, in a line that cannot be produced by the current source:

```
2026-09-07 00:25:58,177 [pid 81672] [sdk_bridge] INFO: cleared 1 stale bg task(s) on reconnect
2026-09-07 00:26:03,280 [pid 81672] [sdk_bridge] INFO: connect: resume=8d532b0a…, cwd=D:\visual studio projects\forward raytracer
```

`grep "stale bg task" sdk_bridge.py` → nothing. That string survives only in
`known-issues.md`, quoted as the code the 2026-09-02 fix **deleted**. Then:

```
>>> psutil.Process(81672).create_time()
2026-09-01 22:59:30
```

The hub holding that session started the day *before* its own fix. Python is
read once at import, so it had been executing the pre-fix `reconnect()` for six
days: clearing `background_tasks` silently, so `_between_turns` never parked in
bg-wait and the `bg-all-done` wakeup — which counts the tasks it just erased —
could never fire.

Current behaviour, for contrast: `/model` goes through `_reconnect_or_defer`,
which **defers** the switch while background tasks are running and says so; a
reconnect that does happen calls `_orphan_bg_tasks`, which warns *the user*
rather than logging an INFO line nobody reads.

### The actual defect: nothing said the hub was stale

The session bug was already fixed. What was not fixed is that **a running hub
had no way to tell you it was running old code**, and no way for anyone else to
tell either without comparing process start times against a changelog. Six days
of a fixed bug still happening, with the fix on disk unread.

So: `snapshot_sources()` records the mtime of every loaded project `.py` once
`_deferred_bridge_startup` has finished importing (in the `finally`, so a hub
whose bridge failed to start still gets a baseline — that hub is still running
code, and is the case where someone is most likely to be editing). The lobby's
`session_list` carries the result and `lobby.js` renders a warning band above
the notice bar, next to ⟳ Restart:

> **This hub is running older code.** 14 loaded source files changed on disk
> since it started 6d ago. Restart to pick them up.
> `sdk_bridge.py, server.py, session.py, …`

Two exclusions keep it from crying wolf, and both are pinned by mutations:

- **Only project files.** A `pip install` does not make *this* hub stale.
- **Only `.py`.** JS and CSS are re-read per request, so a browser refresh
  picks them up. Telling someone to restart the server for a CSS edit trains
  them to ignore the notice, which costs more than the notice ever saves.

A module imported *after* the snapshot is baselined on first sighting rather
than flagged — a genuinely late import (`sdk_bridge` and friends load lazily)
is running current code, so calling it stale would be exactly backwards.

**Verified:** `tests/test_stale_sources.py` (16) with the `stale` mutation
target (`server.py` × 15), and the banner half in
`tests/lobby_running_card.test.js` (37) / `lobbycard` (`static/lobby.js` × 29).

The sweep's one survivor is worth recording: deleting the **call site** of
`snapshot_sources` was invisible, because every test established its own
baseline first. Without that call the first check baselines whatever it finds
and nothing is ever stale — the feature *silently absent* rather than broken,
which is precisely the shape of the bug it exists to catch. Now tested by
driving `_deferred_bridge_startup` with the heavy import forced to fail.

## A session working away in another window was drawn as idle — FIXED (2026-09-07)

**Not reported — opened from the entry below**, which noticed that `viewers: 0`
on a foreign card was a placeholder printed as a fact, and recorded that
`busy: False` was the same kind of lie and still being drawn as the idle dot.

`_foreign_running_entry` builds a running-card meta for a session held by
*another* hub process. A process scan (`proc_guard.map_foreign_session_holders`)
can see that something holds the session and where it runs. It cannot see
whether a turn is in flight, how many tabs are watching, or what the session has
since been renamed to. Those were filled in:

```python
"busy": False,        # another process owns the turn state
"viewers": 0,
```

and `lobby.js` did `m.busy ? 'busy' : 'idle'`, so **a session hammering away in
another window was drawn with the grey idle dot** — the precise opposite of what
the foreign card exists to tell you. The comment beside `busy` even said why it
was unknowable, and the value said `False` anyway.

### The fix: ask the hub that owns it

The owning hub knows, and already has the answer in memory. New endpoint
`GET /api/running` returns this hub's `rt.meta()` list; `_probe_foreign_hubs`
calls it on peers and merges the result — real `busy`, `viewers`,
`last_activity`, and a live `title` that beats the disk one (a rename reaches
the owning hub's memory well before it reaches the JSONL).

**One request per peer hub, not per session** — three sessions in one hub is one
question.

Three guards, because the thing being asked may itself be what's wrong:

| guard | value | why |
|---|---|---|
| loopback only | `127.0.0.1` | peers are local by definition; also what skips the external-auth middleware, so no credentials |
| deadline | `_HUB_PROBE_TIMEOUT` 1 s | a peer that accepts the connection and never answers would hold the executor thread and stall the session list for **every tab here** |
| failure backoff | `_HUB_PROBE_FAIL_TTL` 30 s vs a 2 s success TTL | otherwise one wedged peer adds its timeout to *every* lobby tick — the lobby made slow by the exact condition it is reporting |

### The other half: `None` is not `False`

When the answer can't be had — no port (a bare `claude --resume` in a terminal
has no API), the hub didn't answer, or it answered without this session (a
closing-session race) — `busy`/`viewers` are **`None`** and `live_known` is
false. The dot has a **third state**: a hollow ring, whose tooltip distinguishes
*"the hub on port N didn't answer"* from *"that isn't an orchestrator2 hub, so
there is nothing to ask"*.

Two distinctions that are easy to collapse and were deliberately kept:

- **`{}` vs `None` from the probe.** "Asked, it has no sessions" and "couldn't
  ask" are different facts; an idle hub is not a dead one.
- **`typeof m.viewers === 'number'`, not `m.viewers || …`.** `0` is falsy, so
  the usual idiom cannot tell "nobody is watching" from "we have no idea", and
  those mean opposite things.

**Verified:** `tests/test_foreign_running_sessions.py` (30) with the `foreign`
mutation target (`server.py` × 25), and `tests/lobby_running_card.test.js` (28)
with `lobbycard` (`static/lobby.js` × 23) — all caught.

One survived the first server sweep and is worth recording: *"the probe has no
timeout, so a hung peer hangs the session list."* The stub was
`def fake(url, timeout=None)` — it *accepted* the timeout and dropped it, so
nothing could observe whether one was passed. A fake that swallows the argument
under test makes the test vacuous. It now records `(url, timeout)` and asserts
the deadline is both present and the configured one.

## A lobby card claimed to be "current" and squeezed out its own title — FIXED (2026-09-06)

**Reported** with a screenshot: *"Good Photons is showing with its title mostly
blocked by other things on the same line. and why is 'current' there anyway,
when none of the other ones say 'current'?"* Two independent bugs in one card,
both on the **foreign** path (a session running in another hub process).

### 1. `null === null`

```js
if (m.rid === _currentRid) card.classList.add('current');
...
${m.rid === _currentRid ? '<span class="lobby-current-tag">current</span>' : ''}
```

`_foreign_running_entry()` sets `"rid": None` — there is nothing in *this* hub
to attach to. `_currentRid` is `null` in a tab that has not attached to a
session, which is exactly what a standalone `?lobby=1` tab is. So the
comparison was `null === null`, and **every foreign card in that tab labelled
itself current**.

Worth stating plainly because it is the opposite of the truth: a session
running in another hub is the one session this tab is definitely *not*
attached to — which the same card said two badges later with *"other window
:63978"*.

Now `const isCurrent = !!m.rid && m.rid === _currentRid && !m.foreign;`, used
for both the class and the badge so they cannot disagree.

The `!m.foreign` clause looks redundant today (a foreign rid is always null)
and duly **survived its mutation on the first sweep**. It was kept and given a
test rather than trimmed, because rids are per-hub and sequential (`s1`, `s2`,
…): two hubs on one machine routinely mint the same ones, so the day a foreign
card gains a rid, `s3 === s3` resurrects this bug against a session in a
different process entirely.

### 2. The title lost the space fight to its own annotations

```css
.lobby-card-title { flex: 1; }        /* = flex: 1 1 0% — a ZERO basis */
.lobby-foreign-tag { flex: 0 0 auto; } /* never shrinks */
```

With a zero basis the title got only what the badges left over, and the badges
never shrink. In a three-across grid a card is ~275px and *"other window
:63978"* is roughly half of it, so **"Good Photons" rendered as "Goo…"**.

Two changes:

- `flex: 1 1 auto; min-width: 0` — the title starts at its natural width and
  shrinks proportionally instead of last.
- The foreign marker left the header. A card's title is its identity and
  outranks every annotation on it; the dashed border and dimming already say
  "not yours" before any text is read, so the tag is explanatory detail. The
  header now holds only the status dot, the title, the "current" badge and the
  close button.

It did not go into the meta row: a bordered pill is not a field in that row's
`a · b · c` run, and at ~120px it pushed the run past the card width and
wrapped, stranding a separator at the end of the first line. It has its own
row, like the countdown badge.

The title also gained a `title=` tooltip, so an elided one is still readable.

### 3. Two things found in the same code path

- **A dangling separator.** The meta row emitted the rid unconditionally, so a
  foreign card (no rid) rendered `… · <empty> · .claude-account-b`. The row is
  now assembled from a list and joined, so an absent part takes its separator
  with it.
- **"0 viewers" was a fabrication.** `viewers: 0` in a foreign entry is a
  placeholder — another process owns the session, so we have no way to count
  its viewers — and the card printed it as fact. (`busy: false` was the same
  kind of placeholder, rendered as an idle dot. Both are fixed properly in the
  next entry, which was opened from here.)

**Verified:** `tests/lobby_running_card.test.js` (20, jsdom) and the
`lobbycard` mutation target (`static/lobby.js` × 16), all caught. Two survived
the first sweep — the `!m.foreign` clause above, and a "no dangling separator"
assertion that was equally satisfied by having *no* separators at all, so
`join('')` slipped past it.

jsdom does no layout, so none of that could confirm the title actually *fits*.
`tools/probe_lobby_card.py` renders the real cards with the real CSS in
Chromium and measures: **40px of title box for text needing 91px** with the
three fixes undone (`--legacy`), i.e. exactly the reported "Goo…", against
**237px, unclipped** after.

## Moving the interpreter to C: silently narrowed the lobby to one account, and broke `/move` — FIXED (2026-09-06)

**Found while adding the directory half of `/move`**, not reported — which is
the point of the entry. It had been live since the interpreter switch earlier
the same day and produced no error anywhere.

`copy_session.py` has had this section header for as long as it has existed:

```python
# ---------------------------------------------------------------------------
# Discovery / parsing (no TUI dependency — importable & testable on its own)
# ---------------------------------------------------------------------------
```

…and, 300 lines further down, a module-scope `from textual import work`. The
claim was false the whole time; it just never cost anything, because every
interpreter that ran the hub happened to have `textual` installed. `D:\python314`
did. The C: interpreter the hub moved to for the launch-speed fix did not.

**What that produced.** Two failures, neither of which announced itself:

1. **The lobby quietly showed one account.** `_recent_disk_sessions` does
   `from copy_session import discover_claude_dirs` inside a broad
   `except Exception`, whose fallback is *a list containing only the current
   config dir*. So the "scan every Claude account on this machine" feature
   degraded to "scan the one we're already using", logged a warning nobody was
   reading, and looked exactly like having no other sessions.
2. **`/move` failed outright.** `_move_accounts_payload` and `_do_move`
   import from `copy_session` with no guard at all.

Both are the same defect: an optional, cosmetic dependency was load-bearing for
code that has nothing to do with it.

**Fix.** The TUI moved to `copy_session_tui.py`. `copy_session.py` keeps the
discovery/parsing half plus a `main()` that imports the wizard *only when the
wizard is about to run*, and reports the missing package by name and how to
install it instead of raising:

```
The session picker needs the 'textual' package: No module named 'textual'
Install it with:  pip install textual
```

`textual` was also missing from `requirements.txt` entirely, which is how the
C: interpreter came to be set up without it — `pip install -r requirements.txt`
was run and did the right thing by its own lights. It is in there now, with its
scope written next to it.

**Verified:** `tests/test_move_directory.py` runs a subprocess with a
`MetaPathFinder` that raises on any `textual` import, and asserts (a) the pure
half imports and works anyway, and (b) `main()` exits 2 with a message naming
the package rather than a traceback. Note the first attempt at that probe used
the `find_module`/`load_module` finder protocol, **removed in Python 3.12** — it
was silently inert, textual imported normally, and the check "passed" by
launching the real wizard. Blockers written for this must implement `find_spec`.

**Standing lesson:** a comment asserting a module has no heavy dependency is
worth nothing unless something imports it that way. The test above is the
cheapest possible enforcement.

## The wakeup loop could not be stopped — by the agent or the operator — FIXED (2026-09-06)

**Reported**, by the agent trapped in it, relayed by the operator:

> "No cron job exists and I've stopped the dynamic loop twice, so these wakeups
> are coming from outside my control — you may need to end the /loop on your
> end. Still stopped for the migration: nothing uncommitted, nothing unpushed,
> no build processes running."

Every clause was accurate, including the diagnosis. The wakeups *were* coming
from outside its control, and there was no `/loop` to end on the operator's end
either. The agent had done the correct thing twice and been punished for it.

**Why the loop is hub state at all.** The CLI does not act on `ScheduleWakeup`
in streaming mode, so orchestrator2 implements it: `_maybe_arm_wakeup`
intercepts the tool call, arms an `asyncio` timer, and `_wakeup_timer` later
injects the prompt as a user message. The loop therefore lives *outside* the
conversation — invisible to the agent, which sees only its own tool call, and
until now invisible to the operator, who saw nothing.

### 1. `ScheduleWakeup(stop=true)` armed a wakeup instead of ending one

`_maybe_arm_wakeup` read `delaySeconds` and `prompt`. It never read `stop`. The
tool documents that stopping means calling it with `stop: true` and **every
other field omitted** — so on the stop call `delaySeconds` was absent and fell
to its 60 s default, and `prompt` was absent and resolved to
`WAKEUP_RESOLVED_PROMPT`. The request to stop was indistinguishable from a
request to arm the fastest loop the tool allows.

This is why "I've stopped the dynamic loop twice" made things worse rather than
better: each stop armed another 60 s wakeup. The one control the agent had was
wired backwards.

**Fix:** `stop` is read first and short-circuits — cancel, set `_loop_stopped`,
log, return. `bool(inp.get("stop"))` rather than `"stop" in inp`, so an explicit
`stop: false` still arms (pinned as its own mutation).

### 2. A wakeup that landed mid-turn re-armed itself forever

Deferring a wakeup that fires during a live turn is correct and deliberate
(design.md §"A wakeup that fires mid-turn is deferred"). But the re-arm was
unconditional:

```python
if self.state.busy:
    self._arm_wakeup(WAKEUP_MIN_DELAY, prompt)   # every 60s, forever
    return
```

A session that stayed busy — exactly the long autonomous runs the loop is for —
re-armed every 60 s with no limit. `orchestrator2.log` already carried the
evidence: `wakeup fired mid-turn — deferring 60s` followed by `wakeup armed:
delay=60s`, on repeat, for as long as the session worked.

**Fix:** the deferral is bounded by `WAKEUP_MAX_DEFERS` (10, in `config.py`).
After ten consecutive deferrals the wakeup is dropped with a log line saying
why — ten straight busy checks mean the session is working, which is the
condition the loop exists to restore, so there is nothing left to nudge. The
deferral path passes `_arm_wakeup(..., _keep_defers=True)`; without that the
re-arm resets the counter and the bound can never be reached, which is a
mutation in its own right.

### 3. Nobody could see it, so `/loop` — FIXED

A background process that injects prompts into someone's conversation has to be
inspectable by the person whose conversation it is. `/loop` reports armed /
next-fire / deferral count / how to stop; `/loop off` (also `stop`, `cancel`,
`end`, `0`) cancels; `/loop on` and `/loop <seconds>` arm one, clamped to the
tool's documented 60–3600 s and saying so when clamped.

Two decisions inside it are load-bearing:

- **`0` is a stop word, not a duration.** Read as a duration it clamps *up* to
  the 60 s floor, so the plainest possible way to ask for no loop would arm the
  fastest one available — the same inversion as bug 1, in the operator's UI.
- **A stopped loop reads differently from one that was never armed.** Both are
  "not armed", but only one is a decision, and an operator who just typed
  `/loop off` needs to see that it took. Removing that doubt is the whole point
  of the command.

Stopping and arming **broadcast**; a status query answers only the asking tab.

**Verified:** `tests/test_loop_control.py` (39) plus two mutation targets,
`loop` (`sdk_bridge.py` × 11) and `loop-server` (`server.py` × 8), both 100%
caught — including bugs 1 and 2 restored verbatim. The `loop-server` sweep
earned its keep: **five of eight mutations survived the first run**, each a real
gap (`/loop 0` arming a loop, the audience of every reply, the
stopped-vs-never-armed distinction, the `--no-wakeup` message), and the tests
that close them were written from those survivors rather than guessed at.

**Caveat, operational:** the fix is in `sdk_bridge.py` and `server.py`, so
already-running sessions keep the old behaviour until the hub is restarted with
`python server.py`. An agent reporting uncontrollable wakeups right now is still
running the broken code.

## Launching was slow because the interpreter lived on a hard disk — FIXED (2026-09-06)

**Reported:** "there's still a long time between launching orchestrator2 and
the tab opening. I've tried to have that settled many times... I was told it's
due to the antivirus scanning, but why would it scan something each time that
it's already scanned?"

**The scepticism was right — it was not antivirus.**

```
D:  disk 0  HDD  WDC WD2004FBYZ-01YCBB2      <- 7200rpm platter
C:  disk 1  SSD  Samsung SSD 980 PRO NVMe
```

`D:\python314` — the interpreter `orch2.bat` launched the server with, plus its
**92,240** site-package files — was on the spinning disk.

**Measured.** The same Python 3.14 exists on both drives (pymanager installed
the C: one), which makes a clean A/B:

| | `pass` | `import asyncio` |
|---|---|---|
| D: python314 | 0.07 s | **4.14 s** |
| C: pythoncore-3.14-64 | 0.06 s | **0.23 s** |

Bare interpreter start is identical, so it is not the interpreter — it is
reading the library. Raw per-file reads of the `.pyc` files an import actually
loads: **D: 37.4 ms/file median (p90 156 ms) against C: 0.66 ms/file** — 57x.
`import asyncio` pulls 143 modules with no single one dominating (`heapq`
0.176 s, `__future__` 0.124 s, `_weakrefset` 0.108 s); a flat ~23 ms per file
regardless of content is seek latency, not code.

**Why the antivirus explanation fails.** The same import was run **nine times
in a row**: if a scan result were cached, runs 2-9 would collapse. The
*minimum* stayed at 2.95 s. And `json` (0.06 s) and `logging` (0.13 s) on the
same drive were fine, so it was not blanket interception either. Defender's
real-time protection is on for both drives; only the platter is slow.

It also explains two side observations from the report: the only other
slow-launching program was `qtpyrc` — Qt has a large import graph and also
lives on D: — and everything that launches fine is everything with a small one.

**Fix.** `orch2.bat` now launches with the C: interpreter (and drops
`pymanager exec -3.14`, whose resolution added ~0.7 s per launch, in favour of
the exe it resolves to). `requirements.txt` was installed there; it already had
most of it. Backup at `D:\utils\orch2.bat.bak-20260906`.

| | before (D:) | after (C:) |
|---|---|---|
| `server.py --help` (imports + parse) | 2.89 s warm, ~9 s cold | **0.72 s** |
| `import server` | 2.99 s warm, 11.75 s cold | **0.81 s** |
| full test suite | ~7 min | **~3 min 50 s** |

A side benefit: the SDK's bundled `claude.exe` is 220 MB and is read on every
CLI spawn. It now comes off the SSD too.

**Notes.** The in-app restart uses `sys.executable`, so it follows
automatically. The C: interpreter picked up claude-agent-sdk **0.2.152** (one
newer than D:'s 0.2.151). Tool usage strings and design.md's documented test
command were updated to the new path.

**Left alone, and why:** `_manual_restart.py` still hardcodes the D: path, but
it is dead scaffolding from a past incident (`OLD_PID = "12544"`, plus a
session id and cwd from that repair) and is on no live path — worth deleting,
but that is a separate decision.

## Opening a session took ~42 s to show its transcript — FIXED (2026-09-06)

**Asked:** "when does that 41 s read happen? is that why it takes so long
between launching a session and the tab opening?"

**Measured answer.** The tab's *shell* appears in ~5 s; what takes ~42 s is the
**transcript**. From the log of a three-session launch:

```
+ 0.0s  runtime s38 started, connect begins
+ 5.4s  [history] loading begins        <- tab UI is already up
+47.0s  [history] rendered 1726 msgs, sent
```

Three independent causes, all fixed:

**1. The "tail" read was half the file.** `_tail_read_jsonl` derived its
average line size *from the file size*:

```py
avg_line_bytes = file_size // (max_records * 8)     # 2000 * 8 = 16000
seek_bytes     = max_records * avg_line_bytes * 4   # = file_size / 2, always
```

```
1448 MB transcript -> 724 MB read      603 MB -> 302 MB
 588 MB transcript -> 294 MB read      ... always exactly 50%
```

It also undershot its own target — 294 MB yielded 693 records against a
`max_records` of 2000, because these transcripts carry enormous tool results.
The estimate is now a *lower* bound, capped at `MAX_TAIL_BYTES` (32 MB).
Measured after, machine idle: **1448 MB → 3.0 s, 603 MB → 1.4 s, 588 MB →
1.3 s**, against 4.9 s for the *smallest* of them before.

**2. Six readers, one disk.** The history read ran concurrently with the CLI's
own resume read of the same file. The CLI reads take turns via a lock; the
history reads did not, so a three-session launch had ~4.0 GB in flight at once
(1448+603+588 CLI, 724+302+294 history) — which is why an operation that costs
~5 s alone took ~41 s. The history read now takes a turn in the same queue.

**3. Rendering is the other half.** Building a thousand-odd DOM nodes takes
real time, and the user watches an empty chat throughout. The server now sends
the newest `HISTORY_FIRST_SLICE` (200) messages as `history`, then the rest as
`history_prepend`, which `chat.js` renders into a detached container and
inserts *above* — re-anchoring `scrollTop` by exactly the height added so a
reader partway up is not thrown backwards.

**Trade-off, stated plainly:** the bounded read means a `TodoWrite` further
back than 32 MB is no longer found, so one of the three test sessions now seeds
an empty plan panel. That list was 4 days and ~700 MB stale; an empty panel
beats a confidently wrong one. Nothing short of reading most of the file would
have recovered it.

**Tests:** `tests/test_history_read.py` (8), `tests/history_backfill.test.js`
(13, jsdom). Mutation-checked via `histread` (3) and `backfill` (6), all
caught. Four survivors along the way:

- the byte-counting in the "not read in full" test measured nothing —
  `for raw in fb:` uses buffered reads and never touched the wrapped
  `fh.read`, so removing the cap left the test green. Rewritten to assert on
  *records returned*, which is a faithful proxy for a fixed-size fixture.
- the re-anchoring test never left the bottom: `_autoScroll` is set by a
  *debounced* scroll listener, so assigning `scrollTop` alone left the view
  pinned and the assertion vacuous.
- two mutations were **equivalent** and were removed rather than papered over:
  queuing `history_prepend` through `_pendingMessages` changes when it renders,
  not what; and `_replayInProgress` inside `_prependHistory` was inert — the
  function is synchronous, so nothing can interleave with it. That flag was
  deleted, along with a comment claiming a protection it could not provide.

## The plan panel was empty after a restart — FIXED (2026-09-06)

**Asked:** do TodoWrite lists survive a session/hub restart, and if not, should
they?

They did not. `state.current_todos` was written only by a *live* `TodoWrite`
tool call, and nothing seeded it from the transcript — `render_session_history`
had no TodoWrite handling at all. So after a restart the panel sat blank until
the agent happened to rewrite its list.

The asymmetry that made it worth fixing: the CLI rebuilds **its own** todo
state from the transcript on resume (the SDK is non-interactive, so todo v1
applies and `sessionRestore.ts` reconstructs `AppState.todos`). Claude still
knew the plan; only the user's view of it was missing.

**There is one writer, and each write is a full replace.** Checked before
building, against three live transcripts: their tails contain `TodoWrite` and
nothing else touching todos — `TaskOutput` (1085x) and `TaskStop` (52x) belong
to the background-task system. Every `TodoWrite` carries the *entire* list,
each item `{content, activeForm, status}` with status in
`pending`/`in_progress`/`completed`. **The strikethrough in the panel is that
`completed` status being rendered, not a separate "mark it done" call**, so the
last write is authoritative on its own — including which items are struck out —
and there is nothing further to scan for.

Because of that, the list is seeded **verbatim**, completed items included:
that is exactly what the panel showed before the restart, it matches what the
agent believes, and `/api/todos/clear` already exists for anyone who wants the
finished ones gone. (Filtering them here would have made the panel disagree
with the agent for no gain.)

**Fix.** `last_todos_from_records()` in `session.py`, returned as a fourth
element from `render_session_history()` and applied in `_send_initial_state`
only when `current_todos` is empty, so a live TodoWrite is never clobbered. It
rides along on the read the renderer already does: these transcripts reach
600 MB and take ~40 s to walk, so a second pass just to recover a side panel
would cost more than the panel is worth.

**An earlier worry, discharged:** I had flagged that a `/compact` could strand
the todos. It doesn't — compaction changes *context*, not the CLI's in-memory
todo state; only a restart loses that, and then both the CLI and this code read
the same transcript. Gating on `compact_boundary` would have blanked the panel
after every compaction for no benefit.

**Tests:** `tests/test_todo_seeding.py` (23). Mutation-checked via the
`todoseed` target — 7 mutations, all caught. Three survivors first time, each a
real gap:

- the tool-name check was untested, because none of the "other tool" fixtures
  carried a `todos` key — matching on payload shape alone would make the panel
  hostage to any tool using that parameter name;
- `isinstance(items, list)` looked redundant (a string filters to empty) until
  a non-iterable payload: `for t in 5` raises, inside the session load, where a
  side panel must never be why a transcript fails to open;
- the OSError branch was never reached — neither a missing file nor a directory
  provokes it — so the first version of that test named the error path and
  pinned nothing. Its own "the error path was not taken" guard is what caught
  that.

## A prompt reached only the tab that typed it — FIXED (2026-09-06)

**Reported:** a session open in two tabs; a turn interrupted, then a new prompt
typed. It appeared only in the tab it was typed in — yet *both* tabs showed the
agent start working and reply. One tab displayed an answer to a question it had
never shown.

**Cause.** The frontend echoes a prompt optimistically when it isn't busy at
send time, and reports that to the server as `client_echoed`. `_enqueue_prompt`
read that as "the prompt is already on screen" and skipped the broadcast
entirely — but it only ever meant "*the sender* drew it". Every other viewer was
left without it, while the reply, broadcast normally like all turn output,
arrived regardless. That asymmetry is the whole reported shape.

**Fix.** `SessionRuntime.broadcast(..., exclude=<socket>)` skips one *viewer*
rather than the whole send, and `_enqueue_prompt` takes `echoed_by=<socket>`.

The boolean and the socket were briefly separate parameters, and a mutation
sweep showed why that was wrong: `client_echoed=True` with no known origin is a
meaningless state, and the branch handling it was redundant (`exclude=None` is
already "send to everyone"). Collapsing the two into one `echoed_by` socket
makes the state that caused the bug **unrepresentable** rather than merely
handled.

**Tests:** `tests/test_multi_tab_echo.py` (11), plus two pre-existing tests in
`test_prompt_echo.py` updated to the new signature — they encoded the correct
property ("don't double-echo the sender") and still do. Mutation-checked via
two targets, `tabecho` (server.py, 4) and `tabecho-rt` (session_runtime.py, 2),
all caught. Two lessons from survivors:

- the suite exercised the helper but never the **call site**, so dropping the
  origin from `_handle_ws_message` restored the exact bug with every test
  green. Now pinned. (The naive version of that test also sliced from the
  *first* of three `_enqueue_prompt` calls in the handler and asserted against
  the wrong one.)
- `ws is exclude` → `ws == exclude` is an **equivalent mutant**: neither
  Starlette's WebSocket nor the test double defines `__eq__`, so no test could
  ever distinguish them. The mutation was removed rather than "covered" by a
  test contriving an `__eq__` real sockets don't have.

## A phantom "Continue from where you left off." on resume, which nothing acted on — FIXED (2026-09-06)

**Reported:** three restarted SlateOS sessions showed a prompt the user never
typed — *"Continue from where you left off."* — answered by *"No response
requested."*, and the interrupted work was not picked up.

**Not orchestrator2's text.** `grep` finds it nowhere in this repo. It is the
**CLI's own** conversation recovery (`src/utils/conversationRecovery.ts`): when
a resumed session's last turn was cut off mid-flight, it appends a *synthetic*
user message with `isMeta: true`, plus an assistant sentinel, so the transcript
stays API-valid if nothing acts on it. The transcript records name their own
origin: `entrypoint: "sdk-py"`, `isMeta: true`, `version: 2.1.258`, bracketed
by `queue-operation` entries.

**Why nothing happened.** In an interactive terminal the user is offered the
choice; accepting makes the CLI delete that pair and re-enqueue it as a real
prompt. Non-interactively there is no chooser, so the pair just *stays* — a
prompt nobody typed, a refusal to answer it, and abandoned work.

**When it happened — the counter-intuitive part.** It looks like a parting shot
from the dying process, because it is the *last* thing in the transcript. It is
actually the *first* thing the **new** process wrote. Aligning the transcript
(UTC) against `orchestrator2.log` (local) puts every pair inside its own
resume, ~0.7 s before that session's connect completed:

| session | resume began | pair written | connect done |
|---|---|---|---|
| 2e281cb3 | 09:11:51.86 | **09:12:06.47** | 09:12:07.19 |
| 7baa01e0 | 09:11:52.80 | **09:12:31.25** | 09:12:31.96 |
| c108f948 | 09:11:53.62 | **09:12:40.85** | 09:12:41.62 |

It reads as "the end" only because the CLI answers "No response requested." and
stops, so nothing follows it. All **three** sessions got it, not two.

**Fix** (`sdk_bridge.py`): set `CLAUDE_CODE_RESUME_INTERRUPTED_TURN=1` in the
CLI subprocess env. That is the supported opt-in for exactly this path
(`src/cli/print.ts`): remove the synthetic pair and re-enqueue it once, so the
agent actually finishes the turn. Of the available behaviours — finish the
work, or keep the noise *and* abandon the work — only one has any upside, so it
defaults on. `--no-resume-interrupted-turn` opts out, for opening an
interrupted session without it immediately starting to act.

**Not caused by the SDK upgrade:** both the old (2.1.105) and new (2.1.258)
bundled CLIs contain the string, so the injection predates it — though the new
one carries far more auto-resume plumbing (15 references to the env var vs 3).

**The transcript is left verbatim, deliberately.** A first version of this fix
also filtered the pair out of the replayed history — classifying the
continuation as an injected prompt and dropping the sentinel. That was reverted
at the user's request, and they were right: this project has spent a lot of
effort on failures that were invisible, and hiding records from the transcript
makes the next diagnosis harder. The pair stays visible; the env var means
future resumes act on it instead of abandoning it.

**Tests:** `tests/test_resume_interrupted_turn.py` (10). Mutation-checked via
the `resumeturn` target of `tools/mutate.py` — 5 mutations, all caught. One
survivor: `getattr(config, ..., True)`'s fallback was unverified because
`parse_args` always sets the field; it is load-bearing for hand-built configs,
so it is pinned by a test rather than deleted.

## Sessions running in another hub were listed under "recent" — FIXED (2026-09-03)

**Reported:** "my sessions view is showing OSb, OSc, and Good Photons under
'recents' rather than currently running, and they're both currently running."

**Cause.** `_session_list_payload()` built its running list from
`runtimes.values()` — *this process's* registry. The hub reuses one server per
account/port, so a machine driving several accounts runs several hub processes;
a session live in any of the others is not in `runtimes`, falls through to the
on-disk scan, and is presented as merely recent.

Confirmed on the reporter's machine before changing anything — all three were
held by foreign `claude` processes under hubs on their own ports:

| title | holder pid | hub port |
|---|---|---|
| OSb | 46320 | 51842 |
| Good Photons | 34092 | 63978 |
| OSc | 116872 | 51843 |

(this hub was on 8420). Those high ports are the OS-assigned fallback when 8420
is taken — which is *also* why a remote client can't reach a sibling hub, the
thing the mobile "switch to that window" fix now probes for.

**Fix.** New `proc_guard.map_foreign_session_holders()`: one `process_iter`
walk returning `{session_id: ForeignHolder}`. The existing
`find_foreign_session_holder()` scans per id — fine for the one-shot open path,
useless for a list, since a cold walk measured **13 s** here (0.4 s warm) and
the lobby ticks every 2 s. `_session_list_payload` promotes matching sessions
into `running` with `foreign: True`, `port`, `holder_pid`, `started`; the scan
is cached for 8 s and anything in this process's own `runtimes` is excluded
regardless of what the (possibly stale) map says.

In the UI the card is dashed/dimmed with an `other window :<port>` tag and no
× — this window can neither drive nor close it.

**A dead end avoided while fixing this:** the running-card click handler starts
`if (!rid) return;`, and a foreign card has no rid, so the new cards would have
been *completely unclickable* — the same silent-nothing failure as the last
three reports. They now route through the same `?open=<sid>` path a "recent"
row uses, via a shared `_openSessionById()` so the two can't drift.

**Tests:** `tests/test_foreign_running_sessions.py` (10). Mutation-checked via
the new `foreign` target of `tools/mutate.py` — 9 mutations, all caught. One
test is deliberately tolerant of a holder exiting mid-check: process turnover
was observed for real during this investigation (OSb's and OSc's CLIs turned
over between two probes), and a test that treats that as a failure would cry
wolf.

## Shipped with a hardcoded internet password, and a throttle that punished the first visit — FIXED (2026-09-03)

Three reports, one investigation.

### 1. "Every time I put in my password it says wait 9 seconds, then I reload and it works"

The password was **correct** the whole time. `_ExternalAuthMiddleware` recorded
a brute-force failure for *any* request without valid credentials:

```py
if not (header_ok or param_ok or cookie_ok):
    self._record_failure()
```

A credential-less request is not a guess — it is a browser that has not been
asked yet. One cold page load fires the document, ~12 static assets, and a run
of WebSocket upgrades from `app.js`'s 20-try reconnect loop, none carrying
credentials. Five of those armed the lockout (2s → 4s → **8s**, reported as
"9s" via `int(8.x)+1`), so the user was told "too many failed attempts" while
entering the right password for the first time. Reloading "fixed" it only
because the auth cookie existed by then.

**Fix:** count a failure only when a credential was *presented and wrong*. A
real guess always presents something, so the protection is unchanged. Also:
a **valid cookie now passes during a lockout** — it is proof of a past success,
not a guess, which removes the one real bite of a global counter (a stranger
guessing from anywhere could lock the owner out of their own session for five
minutes). And the 429 body now says "failed **password** attempts", because
"too many attempts" was indistinguishable from "your password is wrong" — which
is precisely why the reporter could not tell which had happened.

### 2. A default password, in the source

`config.DEFAULT_EXTERNAL_PASSWORD = "uncommon11"` was applied automatically
whenever neither `--external-password` nor `ORCH2_EXTERNAL_PASSWORD` was set.
Every install was therefore reachable from the internet with a password that is
not a secret. Worse than a blank one, because it looks like security.

**Fix:** the constant is gone with no replacement, and external access is now
**off by default** behind two independent knobs — `--external-access on|off` /
`ORCH2_EXTERNAL_ACCESS` and `--external-password` / `ORCH2_EXTERNAL_PASSWORD`.
On + password → allowed. On + no password → **refused, with a warning** rather
than left open or silently ignored. A whitespace-only password is not a
password. See design.md §9.

Discoverability, since a refusal you cannot act on is just a wall:
`EXTERNAL_HOWTO` is written once and quoted in the startup log, in `/status`,
and in the body served to the refused external client.

### 2a. ...and that source is a public repository — OPEN (action needed)

`copy_to_github.bat` mirrors this project to `D:\github\orchestrator2`, whose
remote is **https://github.com/inhahe/orchestrator2 — public**. So the default
was not merely "in the source", it was published:

* introduced **2026-07-17** (`f13ee5f`, as the dataclass default), refactored
  into a named constant **2026-07-19** (`278b256`); **48 days public**;
* still present in the mirror's current `config.py` at the time of writing, and
  in the history of two commits.

**Removing it from the working tree does not un-publish it.** Once the fixed
files are copied over and pushed, HEAD will be clean, but those two commits
still contain the string, and GitHub keeps unreferenced objects reachable by
SHA for a long time — quite apart from forks, clones and caches nobody
controls.

**So treat `uncommon11` as burned.** If it is used anywhere else — and its shape
suggests a person chose it rather than a placeholder a tool invented — it should
be changed there too. The live orchestrator2 password has already been rotated
to a fresh 59-bit value held only in `D:\utils\orch2.bat`, which
`copy_to_github.bat` does **not** publish (verified).

**Open action, operator only:** purging it from published history needs a
rewrite (`git filter-repo` / BFG) plus a force-push of `main`. That is a
destructive rewrite of shared history, and pushing is the user's action in this
project, so it has deliberately **not** been done. It is also of limited value
by itself — rotation is the part that actually protects anything. Worth doing
only if the string itself must go.

### 3. Mobile: "already open in another window" → "yes" → nothing

`lobby.js:onSessionElsewhere()` navigated to
`location.hostname + ':' + msg.port`. That fires only for a session held by a
*foreign process* — a second hub on another port (same-hub sessions already
attach as extra viewers, so a PC and a phone can share one session fine).

Two ways that navigation goes nowhere, both silent: on a phone the "window that
already has it" is on a **different machine**, and a remote client normally
reaches the hub through a **single forwarded port**, so a sibling hub on another
port is not routable. The code already had `_isMobile()` special-casing in
`openHub()` and the session-click handler; this path never got it.

**Fix:** probe the target with `fetch(..., {mode:'no-cors'})` and a 2.5 s
timeout before offering to navigate, and skip the offer entirely on mobile.
When it isn't reachable, explain *why* and say what to do (close it in the
window that holds it) instead of steering into a blank page.

**Tests:** `tests/test_external_access_policy.py` (25), plus the existing
`test_external_auth.py` (12). Mutation-checked via the new `extauth` target of
`tools/mutate.py` — 10 mutations, all caught.

## A mistyped launch flag failed in total silence — FIXED (2026-09-03)

**Reported:** "when i passed `--noresume`, it didn't resume it even though it's
not the correct parameter for that, as it didn't show the history playback or
continuing working as the current session had been."

**The flag did nothing whatsoever — including starting the server.** Verified:
`parse_args(["--noresume"])` exits 2 ("unrecognized arguments"). The real flag
is `--no-continue`.

**Why nobody could tell.** `orch2c.bat` -> `orch2.bat` -> `start /MIN ""
pymanager ... tray_minimizer.py ... cmd /c python server.py ... %*`. The
process gets a real console whose window is then hidden, argparse writes to
*that* console, and it exits **before `--log-file` has been read** — so there
is no console output anyone sees and no log line either. The launch simply
evaporated.

**Why that was actively misleading, not just unhelpful.** The session the user
was looking at came from a *different* launch. Log, same minute:

```
23:43:36  runtime s12 started (cwd=...forward raytracer, resume=8d532b0a-...)
23:48:03  runtime s13 started (cwd=...forward raytracer, resume=None)
23:48:34  run_turn start: prompt="i tried release.bat and it says the version hasn't changed..."
23:49:17  run_turn start: prompt='er, that was an old prompt, n/m tha'
```

`s13` had `resume=None` — no history playback — because it ran under the
**default account**, which has **zero** sessions for that directory:

| account | raytracer sessions |
|---|---|
| `.claude` | **0** |
| `.claude-account-b` | 1 |
| `.claude-account-c` | 1 |

So "it didn't resume" was an *account* effect, and the silent failure of the
typo'd flag got the credit for it. Meanwhile the genuine bug sitting right next
to it — that fresh session inheriting a stale queued prompt (entry below) — was
harder to see for the false explanation stacked on top.

**Fix** (`server.py`): `main()` now parses through `_parse_args_or_report()`.
argparse's message still goes to stderr unchanged, and is *also* captured so
`_report_launch_failure()` can:

- append it, with the full command line, to `launch-error.log` beside
  `server.py` — always, so there is a trace even when nothing was watching;
- pop a dialog **only** when `_console_is_hidden()` — a console that exists but
  whose window is hidden, i.e. exactly the tray launcher.

`--help` exits 0 and is not treated as a failure.

**A trap worth recording, because the first version of this fix fell into it.**
The dialog was originally gated on `not _console_is_visible()`. "No console at
all" — a piped run, a test, CI — also has no visible console, so a piped
invocation popped a *modal* `MessageBoxW` and pinned the process until it was
killed. Hence the narrower `_console_is_hidden()` (console exists **and** is
hidden), `MessageBoxTimeoutW` so it can never wedge indefinitely, and an
`ORCH2_NO_DIALOG` escape hatch for automation. All three are pinned by tests.

**Tests:** `tests/test_launch_errors.py` (8), including one that exists purely
to catch a re-introduced hang.

## A new session inherited an old session's queued prompt — and sent it — FIXED (2026-09-03)

**Reported:** "I ran a second session in a directory using `--noresume`, and it
injected a prompt that I'd already given it before, I had to abort it."

**The flag is `--no-continue`** (there is no `--noresume`; argparse would have
rejected it), but the flag was never the problem — it worked. The queue did not.

**Cause.** `State.queued_prompts` is mirrored to disk so typed-but-not-yet-run
prompts survive a server restart. The file was keyed by **cwd alone**
(`<config-dir>/orchestrator2/queues/<sanitized-cwd>.json`) and
`_attach_queue_persistence()` restored it **unconditionally** — before
`state.session_id` was even seeded, with no way for a caller to decline. So
*any* session started in a directory adopted whatever an older session had left
queued there.

**And a restored prompt is not merely displayed — it is sent.** `connect()`
ends by calling `_poke_for_queued_prompt()`, so the worker pops the inherited
prompt and runs it as a real turn with no user action. That is the "it injected
a prompt" in the report.

Three defects in one:

1. **A fresh session inherited an old one's queue.** `--no-continue` means
   "start fresh"; nothing consulted it.
2. **Two sessions in one directory clobbered each other.** The hub hosts
   several at once and both wrote to the same path — last writer won, the
   other's queue vanished.
3. **Nothing ever expired.** Found still armed on disk during this
   investigation, 18 days old:
   `~/.claude-account-c/orchestrator2/queues/D--visual-studio-projects-forward-raytracer.json`,
   `saved_at 2026-08-16`, holding a prompt about `release.bat`. It would have
   fired on the next session opened in that directory.

**Fix** (`session.py`, `server.py`): **a queue belongs to a session, not to a
directory.**

- The file is keyed by session id (`<cwd>__<session-id>.json`, `__new` for a
  session that has not taken a turn yet), which fixes (2) by construction.
- `load_persisted_queue()` refuses anything that is not that session's own
  recent work: the id in the filename *and* the id recorded inside must match,
  and the queue must be younger than `QUEUE_MAX_AGE_S` (24 h). Legacy cwd-only
  files are unreachable under the new naming, so the landmine above is inert
  without anyone having to delete it.
- **No session id, no queue**, enforced in the loader rather than at each
  caller: `load_persisted_queue()` returns nothing when `session_id is None`
  and `save_persisted_queue()` writes nothing. `--no-continue` has no id by
  definition, so it can neither inherit a queue nor leave a directory-shaped
  one behind for the next session.
- All three call sites moved to **after** the session id is seeded — the
  ordering the original code got wrong — and that ordering is now pinned by a
  test that reads `server.py` itself.
- Saving is wired for every session and reads `st.session_id` at save time, so
  a session begins persisting the moment it has an identity to restore into.

**Tests:** `tests/test_queue_persistence.py` (26). No test covered queue
*restoration* before — which is exactly why this shipped. Mutation-checked via
the `queue` and `queue-server` targets of `tools/mutate.py`.

**Two survivors on the first sweep, both worth having.** One was a *test*
defect: the age test computed its own timestamp from `QUEUE_MAX_AGE_S`, so it
passed for any value of the constant — including a 1-second cap that would
discard the queue on every ordinary restart. Rewritten against absolute
durations (30 s, 5 min, 2 h) that a real restart actually spans. The other was
a *design* defect: the fix originally put a `restore=` gate on each call site,
and the sweep showed the safety did not depend on it. Rather than write a test
for the flag, the rule moved into the loader and the flag was deleted — see
design.md §10 on why a survivor is a fact about the code, not a gap to paper
over.

**Residual:** a restored queue still auto-sends on connect. That is the
feature's point (survive a restart), and it is now bounded to the same session
within 24 h — but if it ever surprises anyone again, the fix is to show the
restored prompts in the queue panel *without* poking the worker, and let the
user press send.

## A `/model` switch silently orphaned running background tasks, and dropped the session out of bg-wait — FIXED (2026-09-02)

**Found while checking** whether the CLI-recycle feature (entry above)
"took the task list into account". It did: `_maybe_recycle_cli()` refuses while
`state.background_tasks` is non-empty, `force` does not skip that, and the guard
cannot latch because `tool_manager.complete_bg_task()` pops finished tasks. The
recycle was fine. **Nothing else was.**

`reconnect()` has eight callers. Only the recycle checked. `/model`, `/effort`,
`/thinking`, `/connect`, `_recover_dead_transport`, the
`auto_reconnect`-after-a-failed-turn path and the context trim all ran:

```py
n_stale = len(self.state.background_tasks)
if n_stale:
    self.state.background_tasks.clear()
    self.state.completed_panel_bg.clear()
    log.info("cleared %d stale bg task(s) on reconnect", n_stale)
```

**The lost `TaskOutput` handle was the smaller half.** `_between_turns()` parks
the session in bg-wait *only* while `state.background_tasks` is non-empty, and
leaves the park on the `bg-all-done` wakeup `_complete_bg_task` sends when the
dict drains. Clearing the dict from underneath it means the park is skipped, the
wakeup can never fire (the tasks it counted are gone), and **an autonomous
session waiting on background work drops straight to idle** — while the OS
processes it spawned keep running, untracked. The user is told nothing; the only
record is an INFO line in a log file.

The `_apply_idle_config_command` site is the worse of the two, because it is
reached from `_await_next_prompt()` *while the session is parked in bg-wait* —
so a `/model` typed at exactly the moment the wait matters is the one that
breaks it.

**Fix** (`sdk_bridge.py`, design.md §6d): push the recycle's knowledge down into
`reconnect()` so being careful stops being one caller's private virtue.

- `_orphan_bg_tasks(why)` clears the registry **and broadcasts a warning naming
  the tasks**. Losing the bookkeeping is sometimes unavoidable; losing it
  quietly never is.
- `_reconnect_or_defer(reason)` — `/model`, `/effort`, `/thinking` are
  discretionary, so with tasks running they record `_deferred_reconnect` and
  tell the user (including that `/connect` overrides).
- `_flush_deferred_reconnect()` applies it at the top of `_between_turns()`
  (above the queued-prompt branch, so the next prompt runs under the new
  settings rather than one turn late) and on the `bg-all-done` wakeup in
  `_await_next_prompt()` — the common case, since a parked session has no turn
  boundary coming.
- Not deferred: `/connect` (the user overruling us on purpose), a dead transport
  (no CLI left to protect), and the context trim, which is **skipped** instead
  because `trim_session()` mints the new session id before the reconnect would
  happen — deferring would leave `state.session_id` pointing at a session the
  live CLI is not resumed on.

**Not a bug, checked while here:** the CLI *does* revive the todo list across a
resume. The SDK runs non-interactive, so `isTodoV2Enabled()` is false and
`sessionRestore.ts` rebuilds `AppState.todos` from the transcript. **Caveat
worth remembering:** it rebuilds from the resumed *messages*, so a `/compact`
that drops the `TodoWrite` calls can lose them — and this orchestrator
auto-compacts. Not observed; logged so the next person to see an empty todo
panel after a compact does not start from zero.

**Tests:** `tests/test_reconnect_bg_tasks.py` (37 tests). Mutation-checked via
the new `reconnect` target of `tools/mutate.py` (renamed from
`mutate_frontend.py`, which now also drives pytest) — 20 mutations, all caught.

## A socket that died while the window was hidden never came back — FIXED (2026-08-31)

**Found while auditing** the rest of the frontend against the rule the entry
below established (*nothing that must keep working may be gated on an animation
frame*). Not separately reported, but it produces the same symptom as that
report — a window that "isn't updated" — by a different and more damaging
mechanism, and the fix below would not have addressed it.

**Cause.** `app.js` runs its reconnect backoff on a `setTimeout`, which a hidden
window clamps to 1 s and then to 1/minute under intensive throttling. The
20-attempt budget spans ~7.5 minutes while visible; hidden, it burns down over
~20 unattended minutes and then sets `_serverShutdown = true`, which **latches
auto-reconnect off permanently**. The tab then sits on a dead transcript that
nothing will refill — recoverable only by typing `/connect`, which requires
knowing that is what happened.

A laptop suspend/resume drops the socket, and does it while the window is
hidden, essentially by definition. So this is the ordinary case rather than an
exotic one, and `app.js` had **no `visibilitychange` handler at all**.

**Fix** (`static/app.js`): `_onVisibilityChange()` reconnects on show whenever
the socket is not up, which also short-circuits an ordinary backoff still
holding up to 30 s — the user is here; waiting out a timer helps nobody. Two
guards keep it safe: an **OPEN** socket returns early (`reconnect()` would treat
that as a server-side bridge reconnect and send `/connect`, a command the user
never typed — firing it on every tab focus is its own bug), and
**`_retriesExhausted`** is tracked separately from `_serverShutdown` so that a
deliberate `server_shutdown` (reconnecting fails noisily) or `server_restart`
(Lobby is already polling and will reload the page) is never overruled. Only our
own impatience is reversible. Clearing that flag in `reconnect()` is
load-bearing: left stale, the *next* genuine shutdown would look retryable.

**Tests:** `tests/reconnect_on_show.test.js` (11 tests, jsdom, real `app.js` in
the real `index.html`, against a fake WebSocket and a manual clock so the
backoff is steppable). Mutation-checked, 8/8 caught.

**Two survivors here were code smells, not test gaps.** A three-valued
`_shutdownCause` (`'exhausted' | 'shutdown' | 'restart'`) had two values no
branch could ever read, so mutating them changed nothing — replaced by the
boolean the logic actually used. A `CONNECTING` check in the visibility handler
duplicated one `reconnect()` already makes — removed. See design.md §7.

## A hidden window stopped trimming its transcript, then crawled when shown — FIXED (2026-08-31)

**Report:** *"It seems sometimes the window isn't updated while it's not in
focus, and once it's put into focus, it takes a long time to get up to speed
because it only adds a few lines per second. Though sometimes it seems it's
already up to date when I put focus on the window."*

**Cause.** A hidden window (minimised, fully covered, or a background tab) gets
**no** `requestAnimationFrame` callbacks at all, and its `setTimeout` is clamped
to 1 s — then to 1/minute once Chrome's intensive throttling starts five minutes
in. WebSocket delivery is not throttled, so messages kept arriving and kept
being appended while everything scheduled on a frame stayed frozen.

`_maybeTrimOldMessages` set `_trimPending = true` and scheduled the actual trim
on a frame that never came. The latch never cleared, so **`max_dom_messages`
stopped being enforced entirely** and the list grew without bound. Every append
meanwhile still ran `scrollTop = scrollHeight`, which forces a synchronous
layout of the whole list — O(nodes) — so the append rate decayed as the list
grew and *stayed* decayed after the window was shown, because the DOM was still
enormous. That is the "few lines per second", and it is why it persisted after
focus rather than clearing instantly.

Four secondary routes to the same symptom, all fixed with it:

- **A trim stranded by hiding.** `_onNextFrame` only helps when the cap is
  crossed while *already* hidden. Cross it while **visible** and the trim parks
  on a frame correctly — then hiding the window strands that frame and
  `_trimPending` is latched exactly as in the primary bug. Found by mutation
  testing after the first fix was written and believed complete; fixed by
  `_reclaimStrandedTrim()` on the hide side.
- **History replay** yields `setTimeout(_renderBatch, 0)` between 50-message
  batches. Clamped to 1 s that is 50 messages/second; under intensive throttling
  it is 50 a *minute*.
- **The two collapse gaps** (`_gapActive` / `_shortGapActive`) make
  `_maybeTrimOldMessages` return early. A gap open at the moment the window was
  hidden wedged the trimmer shut for the whole hidden period — unbounded growth
  again, by another route.
- **Trimming removed nodes one `removeChild` at a time**, which is what turned
  the eventual catch-up on a 30k-node list into a visible freeze.

**Why "sometimes".** A window that is merely **unfocused but still visible**
keeps getting frames, so none of this happens — that is the case where the
transcript was already up to date. Focus was never the relevant fact;
`document.hidden` is.

**Fix** (`static/chat.js`): `_onNextFrame()` runs its callback immediately when
hidden and on a frame otherwise, and the trimmer uses it; `_scrollToBottom()`
defers while hidden and a single `visibilitychange` catch-up settles the
backlog; `visibilitychange` also releases both collapse gaps; `_replayHistory`
consumes every batch in one **loop** (not recursion) while hidden; the trim is
one `Range.deleteContents()`; and `_reclaimStrandedTrim()` runs a
frame-parked trim synchronously on hide. `_trimNow()` is idempotent — it
re-reads the list and re-checks the cap — which is what makes the frame it
orphans harmless, and is why there is no `cancelAnimationFrame` bookkeeping (a
`_trimFrame` id survived two mutations, i.e. no test could tell it from its
absence, so it was removed rather than kept unverified).
`_scheduleStreamRender` is deliberately left as a bare rAF — see design.md §7
for why making it eager would be worse.

**Tests:** `tests/hidden_window.test.js` (16 tests, jsdom, `document.hidden`
tied to rAF suppression), run from `pytest tests/` via
`tests/test_frontend_js.py`. Mutation-checked with 15 mutations that each undo
one part of the fix — **all 15 caught** (`tools/mutate.py chat`).
Requires `npm install` (jsdom — the repo's only JS dependency, test-only); the
pytest wrapper skips when it is absent.

## A 1.29 GB session could never connect: the SDK's own 60 s deadline pre-empted ours — FIXED (2026-08-29)

**Report:** *"i resumed three sessions under ..\os, two of them took a long time
to connect, the third hasn't connected yet and is on its 8th attempt."*

**What the log showed.** Three sessions in `D:\visual studio projects\os`, all
spawned within 0.1 s of each other at 03:37:11:

```
03:37:11  START  2e281cb3 / c108f948 / 7baa01e0
03:38:13  OK     (58.5s)
03:38:22  FAIL   attempt 1: Control request timeout: initialize
03:39:22  OK     (58.3s)
03:39:30  FAIL   attempt 2: Control request timeout: initialize
   … eight more, every one 65.3s ± 0.1s after its spawn …
03:51:11  FAIL   attempt 10 — gave up
```

A fixed interval to within 100 ms across nine failures is a cutoff, not a fault.

**Cause 1 — the deadline was not ours.** `CONNECT_TIMEOUT` had already been
raised to 180 s, and it never fired, because `ClaudeSDKClient.connect()` has a
smaller one:

```python
initialize_timeout_ms = int(os.environ.get("CLAUDE_CODE_STREAM_CLOSE_TIMEOUT", "60000"))
initialize_timeout = max(initialize_timeout_ms / 1000.0, 60.0)
```

Read from **this process's `os.environ`**, not from `options.env`, and evaluated
on every `connect()`. Unset, the SDK gives up at 60 s regardless of what we
allow. 65.3 s = that 60 s plus spawn and teardown.

**Cause 2 — the work is O(file), and the file was 1.29 GB.** Resuming makes the
CLI re-read and re-parse the entire session JSONL. The three sessions live under
three *different* accounts, which is why they are easy to mistake for one:

| session | account | size | result |
|---|---|---|---|
| `c108f948` | `.claude-account-b` | 333 MB | connected, 2nd attempt (~58 s) |
| `2e281cb3` | `.claude` | 431 MB | connected (~58 s) |
| `7baa01e0` | `.claude-account-c` | **1233 MB** | never — 10 attempts, all cut at 65.3 s |

Measured directly with the ceiling lifted and nothing else running:
**148 s**. ~115 s/GB. It was not hung and not slow; at a 60 s ceiling it was
*impossible*, and retrying could not have helped. The two that did connect
landed at 58.5 s and 58.3 s — a hair under the ceiling they were racing.

**Cause 3 — they were racing each other for the disk.** Three whole-file reads
started simultaneously don't finish in a third of the time; they contend, and
each is pushed towards its deadline by the other two. That is why even the
333 MB session needed a retry.

**Fixes** (all in `sdk_bridge.py`, tests in `tests/test_connect_timeout.py`):

1. `_raise_sdk_initialize_ceiling()` sets `CLAUDE_CODE_STREAM_CLOSE_TIMEOUT` at
   import to just above `CONNECT_TIMEOUT_MAX`, so the SDK's deadline exists only
   to never be the one that fires. An already-larger value is respected.
2. `connect_timeout_for(bytes)` = `CONNECT_TIMEOUT + 360 s/GB`, capped at
   `CONNECT_TIMEOUT_MAX` (1800 s). ~3× the measured slope: too long costs a slow
   failure, too short costs the session permanently. A fresh session, or one
   whose file can't be located, keeps the flat 180 s backstop. Size comes from
   `_resume_jsonl_size()` via `find_session_dir(sid, config_dir)` — account-scoped,
   or the largest session would have been handed the smallest budget.
3. Sessions ≥ `HEAVY_CONNECT_BYTES` (128 MB) take a process-wide `asyncio.Lock`
   around the handshake, so large reads queue instead of contending. The connect
   clock starts *after* the lock (queue time is not hang time), while
   `state.connect_started_at` is set before it so the UI timer keeps running.
4. The timeout message reports the budget that actually applied, not the
   constant.

Result: 1233 MB → 613 s budget (vs 148 s measured), 431 MB → 332 s, 333 MB →
297 s, all serialised. 451 tests pass; 13/13 mutations of these fixes are caught.

**Note for future tuning:** `CONNECT_TIMEOUT` is now the *floor* of a curve, not
the ceiling. Raising it raises every session's budget; the per-GB slope is the
knob for large ones.

## The persisted prompt queue is keyed by cwd alone, so it fires into the wrong session — FIXED (found 2026-08-28, fixed 2026-09-03)

Noticed while smoke-testing the per-session close button. A throwaway server
started with **`--no-continue`** (a deliberately fresh, empty session) in
`D:\visual studio projects\orchestrator2` immediately ran a prompt left over
from an *earlier, different* session in that folder:

```
run_turn start: ... prompt='"Say the word and I\'ll do the re-link ...'
```

`_attach_queue_persistence(st, cwd)` (`server.py:715`) loads
`load_persisted_queue(cwd)` — **cwd is the whole key**. It is called from all
three places a session's state is built (`server.py:766` startup,
`:982` `_create_runtime`, `:1686` `_reconfigure`), so:

- **`--no-continue` inherits the queue anyway.** A prompt written for a session
  with context runs blind in a fresh one — and costs a real turn.
- **Two live sessions in one folder share one queue file.** Both load it (so
  the same prompt runs twice, in two sessions, against one working tree) and
  both write it back through their own `on_change`, so whichever saves last
  wins and the other's pending prompts are silently dropped.

Proper fix: key the persisted queue by **session id** (falling back to cwd only
for a session that has no id yet), drop the load entirely under `--no-continue`,
and have `_create_runtime` refuse to adopt a queue another live runtime has
already claimed. The file lives via `load_persisted_queue`/`save_persisted_queue`
in `session.py`.

**Done 2026-09-03** — this entry sat marked OPEN until 2026-09-07 describing a
fix that had already shipped, which is its own small defect in a tracking file:
a stale OPEN is read as work outstanding.

`queue_file_for_cwd(cwd, session_id)` puts the id in the *filename*, so two
sessions on one directory cannot overwrite each other, and `load_persisted_queue`
applies three independent gates:

* the file is session-scoped, so another session reads a different path;
* the id recorded *inside* must still match, catching a file left in a reused
  slot;
* the queue must be younger than `QUEUE_MAX_AGE_S` (24 h) — a queue exists to
  survive a restart, not a week.

`session_id is None` returns `[]` before any of that, which is the load-bearing
half: `--no-continue` has no id by definition, so it cannot inherit anything, and
the three call sites need no flag to say so — they only need to run *after* the
id is seeded. That ordering is what the original bug got wrong and is pinned by
its own test. The third clause of the proposed fix (refusing a queue another
live runtime claimed) became unnecessary rather than skipped: with the id in the
filename, two live runtimes cannot address the same file at all.

The save side is wired on every mutation (`queued_prompts.on_change`), not at
shutdown, so the file is already current when the process dies — including a
`taskkill`, where no shutdown code runs. Emptying the queue deletes the file
rather than leaving a stale empty.

Verified by `tests/test_queue_persistence.py` (27) and the `queue`
(`session.py` × 10) / `queue-server` (`server.py` × 5) mutation targets.

## Session-file NUL holes are caused by OUR title write, not a "lost write" — FIXED (2026-08-28)

Second report of the amnesia warning on the SlateOS session
(`7baa01e0-…`, `.claude-account-c`, 1.29 GB, 443,902 records). The
existing explanation in `session.py` §"silent-amnesia detector" was **wrong**.

- **All three holes end in the same 93 bytes — our own record:**

  ```
  [NUL x 124834]{"type":"custom-title","customTitle":"OS","sessionId":"7baa01e0-…"}
  [NUL x 13564] {"type":"custom-title","customTitle":"OS","sessionId":"7baa01e0-…"}
  [NUL x 893]   {"type":"custom-title","customTitle":"OS","sessionId":"7baa01e0-…"}
  ```

  `write_session_title()` (`session.py:595`) appends that with
  `jsonl.open("a")` into a file the CLI holds open. NTFS zero-fills the gap
  when a write lands past the valid data length, so the NULs are **inserted**,
  not overwritten. Three for three is not a coincidence.
- **Nothing was destroyed.** 442,371 parent links contain only 4 dangling
  references, and *none* at a hole — a zeroed record would leave its children
  pointing at a uuid that no longer exists. The repair is therefore lossless.
- **Ruled out, with evidence:** crash zero-fill (last boot 2026-08-20 19:33;
  hole 3 is 23:33 the same evening with no reboot since) and the Bun
  `2147483651` deaths (07-16, 08-01, 08-20 03:06, 08-25, 08-27 — none match a
  hole).
- **The damage mechanism is parse truncation, not loss.** The CLI stops
  reading at the first NUL line (byte 186,499,053 of 1,292,919,911), so every
  resume since 2026-07-24 re-attached at node `c8290a41` and started a sibling.
  All **15** branches hang off that one node — one per resume, 3,740 records.
  The browser reads linearly, so it kept showing everything.
- **Done:** `tools/repair_session_jsonl.py` (+ `tests/test_repair_session_jsonl.py`,
  17 tests). Streams the file, strips NUL padding, and **verifies every
  surviving record is byte-identical and in order** before replacing anything;
  refuses outright if a corrupt line's remainder isn't complete JSON (that
  would be real loss, not filler). Run on the real file: 139,291 bytes removed
  from 3 lines, 453,845 lines in and out, 0 unparseable lines afterwards.
  Backups in `~/.claude-session-backups/`.
### Follow-ups, all now closed (2026-08-28)

**1 — the fork: `--relink`, but not the one that was planned.** The plan above
("chain all 15 branches in chronological order") was **wrong**, and surveying
the file properly is what showed it. The session has **1,535 components**, one
per compaction: a compact boundary is written with `parentUuid: null`, so each
compaction starts a disjoint tree and the CLI's chain stops there *by design*.
The 453,756 records "off-chain" are ordinary pre-compaction history, not loss.

The actual fault was a single **misattached tail**: 4 records written
2026-08-28 15:36 that hung off the July-24 node instead of off the current
segment. Being newest in the file, they won the CLI's leaf election, so the
resume chain was 89 records rooted at a *five-week-old* compact summary while
the current segment (68 records, boundary 14:13) sat unread. That is the
amnesia.

Chaining the other 14 branches would have made it worse, not better: ~3,700
stale records spliced into the live context, blowing past the compaction
threshold, so the first thing the CLI would do is compact them — taking the
current state with them. They stay in the file and stay readable.

`--relink` therefore re-parents only records that postdate the newest
compaction segment, onto that segment's newest leaf. On the real file: one
`parentUuid` changed, chain 89 → 72 records, now rooted at the 2026-08-28
14:13 boundary. Seam verified clean (assistant-ending-in-text → user prompt, no
unanswered `tool_use`). Backup at `…jsonl.prerelink.bak`.

**2 — stop causing it. NOT via `rename_session`.** That was checked and the
premise is false: `claude_agent_sdk/_internal/session_mutations.py` implements
`rename_session` as `os.open(O_WRONLY | O_APPEND)` + `os.write` of the same 93
bytes. It lands in exactly the same place, so switching to it fixes nothing.

The real mechanism, from the three holes' surroundings: each sits at a
session-*idle* boundary where a CLI had been shut down, and each is followed by
our title record and then, minutes-to-hours later, the next prompt. So the CLI
was killed mid-write, Windows had already extended the file size but the data
never became valid, and the tail read back as zeros — then our `O_APPEND` wrote
*after* the zeros and moved them from the end of the file into the middle of it.

Fixed by `heal_tail_before_append()` (`session.py`), called on both write paths:
before appending, drop a trailing NUL run and a trailing half-written record.
Both are at EOF, so nothing can reference them, and a *complete* last line is
never touched. 7 tests in `tests/test_session_titles.py`.

**3 — the detector caches a positive forever.** Fixed. A cached verdict is now
only reused while `(size, mtime_ns)` is unchanged — size alone is not enough,
because a relink rewrites one `parentUuid` in place and both uuids are 36
characters, so the file is repaired *without changing length by a byte*. The
index now stores `holes` (a list) via a new `find_nul_holes()`, so a file with
several holes no longer looks like a file with one, and an incremental scan
that resumes past a repaired first hole can no longer report the rest as clean.
6 tests in `tests/test_session_integrity.py`.

Verified on the real file afterwards: `find_nul_holes` → `[]`, and
`check_session_integrity(..., force=True)` → clean, no warning.
All 11 mutations of these fixes are caught by the tests.

## Duplicate-session refusal surfaced as "worker may be wedged" — FIXED (2026-08-28)

- **Reported:** resumed the `orchestrator2c` session (account-c) into the hub and
  sent a prompt; got *"The server accepted your prompt but this session never
  started running it — its worker may be wedged. Try /connect, or ☰ Sessions →
  ↻ Restart server."* Neither remedy was the right one.
- **Actual cause — not a wedge at all.** That session was already open in a
  *second* orchestrator2 server (a separate `--cwd …\orchestrator2` hub, live
  since earlier that morning) via a live `claude.exe --resume 424654f8…`. When
  the current hub tried to resume the same session as a new runtime, the
  duplicate-session guard (`sdk_bridge.connect` → `find_foreign_claude_for_session`)
  correctly **refused** — two agents on one JSONL commit over each other.
- **Why the message was misleading — three compounding gaps:**
  1. `worker_loop`'s `DuplicateSessionError` branch broadcast the real reason and
     then **`return`ed — the worker task exited.**
  2. With no worker draining the `event_queue`, `_enqueue_prompt` happily put the
     prompt on it (`rt.bridge is not None`), the ack said `enqueued`, no turn
     started, and the frontend's 8 s watchdog fired the generic wedge text.
  3. The real explanation had been broadcast once, at connect time. A tab that
     attached *after* that (the lobby attaches slightly after the runtime spins
     up) never received it — `_send_initial_state` didn't replay it. So the user
     only ever saw the generic watchdog.
  - Bonus breakage: the refusal message told the user to "reconnect with
    /connect", but with the worker exited nothing drained the `event_queue`, so
    `/connect` was a no-op. The advice couldn't work.
- **Fix:**
  - New `State.connect_blocked_msg`. Set in the `DuplicateSessionError` branch;
    cleared in `connect()`'s success block (covers every connect path).
  - The worker no longer exits — it parks in `_wait_for_reconnect_trigger()`
    until an explicit `/connect` (or a message), then re-attempts. So once the
    other process is closed, `/connect` actually recovers (as the message says).
    Still no backoff spin — it only retries on a real trigger.
  - `_enqueue_prompt` rejects a prompt while `connect_blocked_msg` is set,
    re-surfacing the real reason and returning False → the tab acks `rejected`
    (which the watchdog ignores) instead of `enqueued`.
  - `_send_initial_state` replays `connect_blocked_msg` (after history) so a
    late-attaching tab sees the reason.
  - Status bar shows `already open elsewhere` (error class), not `idle`.
  - Tests: `test_prompt_echo.py::test_enqueue_rejects_and_resurfaces_reason_when_connect_blocked`
    and five `_wait_for_reconnect_trigger` cases in `test_queue_drain.py`. Suite
    365 passed.
- **Note for users:** the underlying situation (a session genuinely open in two
  places) is still a real thing you have to resolve — switch to the other
  server's window, or `taskkill /PID <pid> /T /F` the orphaned `claude.exe` and
  `/connect`. The fix only makes the orchestrator *say so correctly* instead of
  blaming a phantom wedge.
- **Caveat re: killing the child `claude.exe`:** if its parent server is still
  alive, that server auto-reconnects and **respawns a replacement within a
  second**, re-grabbing the session — so killing the child alone doesn't free it.
  The lever is the *owning server* (or use its window). Observed 2026-08-28:
  killing the holder immediately produced a new `claude.exe` from the same
  parent server.
- **Follow-up enhancement — DONE (2026-08-28):** the lobby now detects this
  *before* forking a doomed runtime. `open` calls
  `proc_guard.find_foreign_session_holder(sid)`; if the session is already held
  elsewhere it sends `session_elsewhere` (with the owning hub's port when the
  holder is one of our servers) and `lobby.js` offers to go to that window
  instead. See design.md § 8. Still open: the `POST /api/session/launch` path
  (a second launcher, which is how this was originally hit) doesn't yet redirect
  — it parks with the connect-blocked message. Wiring the same detector into the
  launch response + the launcher's browser-open is the remaining piece.

## A server that falls back to a random port is orphaned forever — OPEN for a plain launch; a launch reached from elsewhere refuses instead, and a restart never moves (found 2026-08-28; 2026-12-18)

Found while checking a user's control experiment ("I started a session from
Windows, then tried WSL again, same problem"). It didn't test what it looked
like it tested, and this is why.

- **Observed:** four `server.py` processes alive at once, listening on **57645,
  53935, 51177, 51176** — every one an ephemeral port, **none on the default
  8420**, and none of them passed `--port` or `--standalone`. Two were 8 days
  old. Meanwhile 8420 was completely free and bound fine on the first try.
- **How they get there.** `_bind_port` falls back to an auto-picked free port
  when the requested one is held (`server.py` ~4191): a launch arriving while
  the outgoing hub still owns 8420 retries `_probe_hub` for 30 s, and if the
  dying hub never answers it prints *"Port 8420 in use but couldn't join the
  hub — starting a separate server"* and binds a random port. Confirmed here:
  hub pid 3640's last activity was 10:19:01, and the launch at 10:19:54 landed
  on 57645.
- **Why it's permanent.** Discovery is *only* "probe the configured port".
  A server on 57645 is undiscoverable: it never migrates to 8420 when 8420 frees
  up, and no later launch can ever find it. So the fallback isn't a graceful
  degradation, it's a one-way door — every subsequent launch repeats the whole
  dance and adds another orphan. Hub reuse is effectively dead on this machine
  and each session pays a full separate server (and its own SDK startup).
- **It also masks the namespace check.** A WSL launch probing 8420 finds
  nothing at all, so it never reaches the win32-vs-`wsl:*` comparison — it goes
  straight to serving. That is why the control experiment above could not
  reproduce a hub join regardless of the code.
- **Proper fix:** discovery must not be "one hard-coded port". Have the serving
  process write a small hub record (port, pid, namespace, account) to a
  well-known file and have `_probe_hub` consult it when the configured port has
  no hub, validating the pid is alive before trusting it. Then a server that
  had to take 57645 is still findable. Secondary: when the fallback fires,
  consider re-trying the canonical port briefly after the outgoing hub exits,
  so the common "restart" case lands back on 8420 rather than drifting.
- **Since 2026-12-18** a `--detach` launch hands its child the port it bound,
  so the child never moves on its own, and rides out a held port as any
  launch does (entry above, "A --detach launch's child could end up on a
  port its launch never knew"); every hub that leaves a busy port says
  where it went in its `--log-file`. No later launch finds it all the same.
- **Since 2026-12-18 a launch that would strand someone refuses instead.**
  A hub on another port is useless to whoever reaches it from elsewhere:
  they cannot see the new port, and it is in neither the router's port
  forward nor the firewall's exception. So a launch with external access
  on, with `--trust-tailscale`, or given `--port` refuses to start when its
  port is busy and no hub of the user's there can be joined, exiting 1 and
  naming what holds the port (`_port_for_launch`, `_port_holder`); and
  `_bind_port` no longer picks a free port by itself, so nothing moves but
  where a caller says so. A plain launch on this machine still moves -- it
  opens the browser wherever it serves, and says where and why -- and that
  hub is still found by no later launch: what is left of this entry, for
  the hub record the "Proper fix" above describes. design.md §4, "A busy
  port"; `tests/test_busy_port.py`; mutation targets `busy-port`,
  `busy-port-config`.
- **The restart part is closed (2026-12-18).** "When the fallback fires,
  consider re-trying the canonical port ... so the common restart case lands
  back on 8420": a restart now never changes the port. The old hub serves
  until its replacement serves the same one, or calls the restart off and
  serves on (entry at the top, "A ⟳ Restart could leave no hub").

**Moved here (2026-12-21):** what is still open of this, the hub record, is
in known-issues.md, "A plain launch that finds its port busy serves on
another, where no later launch finds it".

## A WSL launch joined the Windows hub and got an invented `D:\mnt\d\…` cwd — FIXED (2026-08-28)

- **Symptom:** *"i ran server.py from within WSL, then went to localhost:8240
  from windows, went into the session, and it says SDK connection failed
  (attempt 1/10: Failed to start Claude Code: [WinError 267] The directory name
  is invalid), retrying in 2s…"*
- **What happened.** WSL2 shares `localhost` with Windows, so the WSL launch
  probed port 8240, found the **Windows** hub (pid 3640), and POSTed
  `/api/session/launch` with `cwd=/mnt/d/mypage/inhahe.com`. It never started a
  server of its own — there isn't a single Linux-side line in the log.
- **`Path.resolve()` doesn't reject a POSIX path on Windows, it fabricates one.**
  It anchors the leading `/` to the current drive, so `_create_runtime`'s
  `Path(cwd).resolve(strict=False)` produced `D:\mnt\d\mypage\inhahe.com` — a
  directory that has never existed:

  ```
  09:56:47  runtime s17 started (cwd=D:\mnt\d\mypage\inhahe.com, resume=None)
  09:56:47  connect: resume=None, cwd=D:\mnt\d\mypage\inhahe.com
  09:56:51  SDK connect failed (attempt 2): Failed to start Claude Code: [WinError 267] ...
  ```

- **Then it retried for nine minutes.** Attempt 1 at 09:56:47, still going at
  10:05:11 — one `claude.exe` spawn every 30 s that could not possibly start.
  The connect loop assumes failures are transient: 10 attempts with backoff, and
  then, if the user has queued a prompt, retry *forever*. And the only thing the
  user was ever told is `[WinError 267] The directory name is invalid`, which
  does not contain the directory.
- **Fix — three independent defects, three fixes** (`server.py`, `sdk_bridge.py`):
  - **Reuse now checks the path namespace.** `_path_namespace()` returns
    `win32`, `wsl:<distro>`, or the bare platform; `/api/whoami` reports it and
    `_probe_hub` refuses a hub whose namespace differs, printing both sides and
    falling through to starting its own server. This is the earliest possible
    point and protects every path in the handover — `config_dir` and the
    resume id's project directory as much as `cwd`. A hub with no `namespace`
    key predates the check and is still joined, so a routine same-OS relaunch
    isn't split onto a second port after the upgrade.
  - **`_create_runtime` rejects a cwd it can't see**, raising
    `NotADirectoryError` naming *both* the requested and the resolved form
    (showing only `D:\mnt\d\…` would send the user hunting for a path they
    never typed). This is the funnel for every way a session is born — the
    launch API and the lobby's *open*/*new* — and it covers the old-hub window
    that the namespace check can't. `_launch_into_hub` now prints the hub's
    rejection reason instead of swallowing it.
  - **A missing directory is a fatal connect failure, not a transient one.**
    `connect()` raises `UnusableCwd` before spawning anything, and the loop's
    new `_fatal` flag skips both the attempt cap and the retry-forever branch,
    replacing "Send a message to retry" — which was false — with the one action
    that works.
- **Tests:** `tests/test_cwd_namespace.py` (14). Mutation-verified against 10
  mutations — dropping the namespace check, collapsing WSL and Windows into one
  namespace, treating a missing `namespace` key as a mismatch, removing the cwd
  validation, naming only the resolved path, skipping the pre-spawn check, and
  each half of the fatal-failure short-circuit — all caught. The two connect-loop
  cases drive the real `worker_loop` and assert **one** attempt, not ten.
- **Residual:** running orchestrator2 in WSL now starts a *separate* server on
  another port rather than joining the Windows hub. That is correct — they can't
  share paths — but it does mean two hubs and two browser tabs if you work in
  both. Sharing a session across the boundary would need path translation
  (`/mnt/d/x` ↔ `D:\x`) and a CLI binary per namespace; not attempted.
  **That residual produced the next entry immediately.**

## A WSL launch died with a bare `ModuleNotFoundError: No module named 'uvicorn'` — FIXED (2026-08-28)

- **Symptom:** *"when i ran server.py from wsl the first time, it worked, then
  after i shut the server down and ran server.py from wsl again, it says
  'ModuleNotFoundError: No module named 'uvicorn''"*
- **The first run never started a server**, so "it worked" is not evidence that
  anything was installed. It joined the Windows hub (the entry above) and
  `sys.exit(0)`'d at `server.py:3983` — several hundred lines above `import
  uvicorn`, which sits inside `main()` because the `--detach` parent must not
  pay ~1.5 s to import a stack it never serves with. The second run, with that
  hub shut down, fell through to serving for the first time and met a WSL
  `python3` that genuinely has none of the dependencies.
- **The namespace fix made this the permanent WSL path.** A WSL launch now
  always declines to join a Windows hub, so it always reaches the lazy imports
  — meaning a bare traceback, with nothing in it to say *which* of the several
  Pythons on this machine lacked the package, became the standard WSL first-run
  experience. That is a usability regression introduced by the previous fix,
  not a pre-existing one.
- **Fix:** `_require_dependencies()` (`server.py`) pre-flights `fastapi`,
  `uvicorn`, `websockets`, `psutil` and `claude-agent-sdk` with
  `importlib.util.find_spec` — which *locates without importing*, so the lazy
  imports it is protecting stay lazy — and on failure prints every missing
  distribution at once (fixing five one traceback at a time is five restarts),
  the interpreter's own `sys.executable`, and the exact
  `<that python> -m pip install -r <abs path>/requirements.txt` to run. On a
  non-Windows launch it adds that this is not the Windows Python and that a
  server started here can't share paths or sessions with that one.
  `graphifyy` is deliberately *not* required: it is named in a prompt for the
  agent to run, never imported by us.
- **Where it is called matters.** It runs immediately before the startup
  message, which is after every path that exits without serving (the hub join,
  `--detach`, and the port-in-use re-join) and before the splash pre-server
  thread starts. Earlier would reject launches that only ever join a hub and
  need none of these packages; later would leave a splash page listening on a
  bound socket with a traceback behind it.
- **Tests:** `tests/test_dependency_preflight.py` (16). Mutation-verified
  against 11 mutations — removing the call, hoisting it above the hub join,
  making a miss non-fatal, short-circuiting the check, printing the module name
  instead of the distribution, reporting only the first miss, letting a broken
  spec raise, dropping the interpreter line / the install command / the
  non-Windows hint, and reporting everything as installed — all caught. The two
  call-site tests drive the real `main()`.

## A dead `claude.exe` left the session unusable for 5 hours, and survived a restart — FIXED (2026-08-25)

- **Symptom:** *"in my 'OSb' session, I got 'Turn ended without a result message
  (CLIConnectionError: Cannot write to terminated process (exit code:
  2147483651))' … i closed the window, ran orchestrator2 in that directory
  again, told claude to continue, and got the same api error again."*
- **Not the drive this time.** The same exit code as the 2026-08-20 entry
  (`0x80000003`, `STATUS_BREAKPOINT`) but with 79 GB free on `D:` and 577 GB on
  `C:`, so the earlier full-disk explanation doesn't apply — it's a Bun panic
  inside the bundled CLI (see "Root cause of the crash itself" below). The next
  several bullets are about what we did *after* it aborted, which was the worse
  half of the bug.
- **We saw it die and did nothing.** At 15:03:25 the SDK reported the exit code
  straight out of the message reader:

  ```
  15:03:25,172  Fatal error in message reader: Command failed with exit code 2147483651
  15:03:25,194  dispatcher crashed: gen=1 Command failed with exit code 2147483651
  15:03:25,566  run_turn failed: SDK dispatcher died mid-turn
  ```

  `worker_loop`'s handler then reached `if config.auto_reconnect:` — which
  defaults to `False` and wasn't set — and fell through to "await next input".
- **So the runtime became a zombie for 5h21m.** State clean, `busy` False,
  status bar reading a perfectly ordinary "idle" — indistinguishable from a
  healthy session — while `bridge.client` pointed at a corpse. The next log
  entry for that runtime is the user typing "Continue" at **20:24:48**, which
  failed on the first write.
- **And restarting couldn't fix it.** The relaunch is visible in the log as
  pid 107816 starting at 20:24:38 and shutting down 0.3 s later: standard hub
  reuse. It reattached to the *same* runtime `s3`, holding the *same* dead
  client, so the second "Continue" at 20:25:24 failed identically. There was no
  user-reachable route to recovery at all short of knowing about `/connect` or
  killing the hub.
- **Root cause:** recovery from a dead subprocess was opt-in. But a dead
  subprocess is not a preference — there is nothing left to talk to and no
  prompt can ever succeed again, so "leave it broken" is not a policy anyone
  would choose. The one thing that genuinely needed a knob (reconnecting after
  *any* failed turn, including ones where the CLI is fine) had been conflated
  with it under one flag whose help text still promised an "auto-continue" that
  was removed in 2026-08-14.
- **Fix** (`sdk_bridge.py`):
  - Two detectors, because the CLI can die at either end of the pipe:
    `_message_dispatcher` (read side — `receive_messages()` raises with the exit
    code, and this is the **only** one that fires while the session is parked,
    i.e. the entire 5-hour window) and `run_turn`'s `query()` (write side —
    `CLIConnectionError`, what a typed prompt hits). Both call
    `_note_transport_death()`.
  - That sets `_transport_dead` and, when no turn is live, pushes
    `("connect", "transport-dead")` onto `event_queue` — it can't reconnect
    itself, since the SDK transport's anyio scope belongs to the worker task.
  - `_recover_dead_transport()` reconnects on the worker task and *says so* in
    the transcript, both on the attempt and on the outcome. Silence was half the
    bug: after "Turn failed" the UI looks normal whether or not the session can
    ever work again.
  - Bounded by `TRANSPORT_DEATH_MAX_RECOVERIES` (3) in
    `TRANSPORT_DEATH_WINDOW` (600 s), because unconditional recovery of a CLI
    that dies *on every connect* would respawn it forever. On giving up it names
    `/connect`, and `/connect` clears the budget.
  - `_is_transport_death()` matches the transport's message text rather than
    just `CLIConnectionError`, so an ordinary turn error never tears down a
    healthy CLI. `_transport_dead` clears only on a *successful* `connect()`, so
    a failed reconnect can't restart the budget.
  - `worker_loop`'s handler moved into `_handle_turn_failure()` so the decision
    is directly testable; its `except Exception: pass` around the reconnect is
    now logged.
- **Root cause of the crash itself: a Bun panic.** `0x80000003` is not a
  debugger break here — the bundled `claude.exe` is a Bun standalone
  executable, and `STATUS_BREAKPOINT` is how Bun's panic handler aborts. An
  earlier occurrence (2026-08-11 15:30:22) got its report into our log before
  the race below started winning:

  ```
  [cli stderr] oh no: Bun has crashed. This indicates a bug in Bun, not your code.
  [cli stderr] https://bun.report/1.3.13/e_11b55f1dmgggEuhogC2qj71Co1/...
  ```

  That URL decodes to a stack trace, so it is the whole diagnosis — and it only
  ever appears on the CLI's stderr. Nothing we can fix from outside the process;
  what we *can* do is stop losing the report.
- **The 2026-08-25 death logged zero stderr lines** — though `_on_sdk_stderr`
  has been wired via `_make_options` the whole time. A race inside the SDK: it
  raises `ProcessError` the moment stdout closes and `wait()` returns non-zero,
  with the placeholder text "Check stderr output for details" and *without*
  draining stderr; `SubprocessCLITransport.close()` then does
  `self._stderr_task_group.cancel_scope.cancel()`, discarding every line the
  reader hadn't reached. A panic report is several KB, so it loses that race
  essentially always. **The recovery fix above tightened the race**, because it
  calls `close()` sooner than a human would — it would have destroyed the
  evidence for the bug it recovers from.
- **Fix (2026-08-25, part 2 — `sdk_bridge.py`):** `_on_sdk_stderr` now also
  appends to a `STDERR_TAIL_LINES` (60) ring buffer with an arrival timestamp;
  `_recover_dead_transport` awaits `_drain_stderr()` and logs
  `_log_stderr_tail()` **before** anything that could close the transport,
  including the give-up path. The drain returns after `STDERR_DRAIN_QUIET`
  (0.30 s) with no new line, restarting that window on each line so a burst
  isn't truncated, capped at `STDERR_DRAIN_MAX` (3 s) so evidence-gathering can
  never postpone the reconnect. The quiet period is measured from the later of
  the last line and the drain's start, so an *empty* tail still waits — that is
  the exact lost-report case, not a silent CLI. `connect()` clears the buffer so
  a new subprocess is never logged with the corpse's dying words, and the tail
  goes out as one log record rather than N.
- **Tests:** `tests/test_dead_cli_recovery.py` (29). Mutation-verified —
  including re-gating recovery behind `--auto-reconnect`, silencing either
  detector, dropping the budget, treating every exception as a death, returning
  immediately from the drain on an empty tail, draining after the reconnect
  instead of before, removing the drain's cap, and not clearing the tail on
  connect — all caught.
- **Residual:** the Bun crash is not reproducible on demand (three occurrences,
  all during long sessions with heavy background-task use). The orchestrator now
  recovers from it and preserves the `bun.report` URL; acting on that URL is a
  Bun / Claude-CLI matter, not ours.

## A turn that died before its first message said "working" for 16 hours — FIXED (2026-08-20)

- **Symptom:** *"i got 'Turn failed: Cannot write to terminated process (exit
  code: 2147483651)' in session OSa, that may have been due to a full drive, but
  the problem is that after that it still said 'working' for 16 hours."*
- **The CLI's death is not ours.** Exit code 2147483651 is `0x80000003`,
  `STATUS_BREAKPOINT` — the bundled `claude.exe` aborting. (Originally read as
  the drive filling up underneath it; the 2026-08-25 entry above identifies it
  as a Bun panic instead, from a `bun.report` URL the CLI printed on stderr.
  The drive was not full in either case.) What *is* ours is the state it left
  behind.
- **What the log showed** was two lines two milliseconds apart with nothing
  between them:

  ```
  03:09:52,548  run_turn enter: turns=234 drained=0 ta.is_set=True prompt=...
  03:09:52,550  run_turn failed: Cannot write to terminated process (exit code: 2147483651)
  ```

  **No `run_turn finally` line.** That block exists precisely to make this
  impossible — its own comment says it "ensures state.busy can never get stuck
  True" — but it was never reached.
- **Root cause** (`sdk_bridge.py`, `run_turn`): the statements that mark the
  session working — `state.busy = True`, `state.turn_started_at`,
  `self.turn_active.set()`, the `turn_start` broadcast — and the
  `await self.client.query(prompt_text)` that follows them all sat **above** the
  `try:`. The SDK's `subprocess_cli.write()` raises `CLIConnectionError`
  *synchronously* on the caller's stack when the process is gone
  (`claude_agent_sdk/_internal/transport/subprocess_cli.py:513`), so the one
  failure mode that happens before the turn has read a single message was the
  one failure mode the guard did not cover.
- **The status bar was the lesser half.** `turn_active` stayed set too, and
  `_message_dispatcher` uses that flag to choose between `turn_msg_queue` and
  `_handle_async_message`. Left set, every subsequent SDK message was filed into
  a queue with no reader: the session was not merely mislabelled, it was deaf,
  and no later prompt could have recovered it.
- **Fix:** move the whole block inside the `try:`, so the `finally` covers the
  turn from the instant it claims the session. Also fixed a latent bug found
  while testing it — the `finally` nulled `state.turn_started_at` and *then*
  computed the synthetic `turn_end` duration from it, so every abnormal turn
  reported `0:00`; the start time is now captured into `_started_at` first and
  passed to `_finish_interrupt()`, which grew an optional parameter for it.
- **Tests:** `tests/test_turn_start_failure.py` (6). Mutation-verified —
  restoring the old `try:` placement fails 4 of them, reproducing the report.

## `CONNECT_TIMEOUT` was cutting live connects at 45 s — FIXED (2026-08-20)

> **Superseded 2026-08-29.** The 180 s this landed on was never actually
> reached: the SDK's own 60 s `initialize` deadline pre-empted it, and the
> budget needed to scale with session size anyway. See the entry at the top of
> this file.

- **Symptom:** *"i often get 'sdk connetion failed' one or more times when
  starting up a session, like this time. maybe it times out too quickly?"* —
  which was right.
- **Measured, over 580 connects** in `orchestrator2.log` (`connect: resume=` to
  the `dispatcher start` that follows a completed handshake): p50 **5.3 s**, p90
  **20.4 s**, p98 **34.9 s**, p99 **38.2 s**, max **44.7 s** — against a ceiling
  of 45 s. And 32 timeouts, **5.5% of attempts**.
- **That shape is diagnostic.** A genuinely hung connect and a merely slow one
  would form two populations with a gap between them. Instead the successes run
  continuously into the ceiling and stop dead there. That is a cutoff slicing a
  live distribution, not a threshold catching a distinct failure.
- **The retries confirm it.** Both logged startup failures look like this:

  ```
  19:10:50  connect: resume=424654f8..., cwd=D:\...\orchestrator2
  19:11:36  SDK connect timed out after 45s - retrying
  19:11:43  connect: resume=424654f8...      (attempt 2)
  19:12:05  SDK connected after 1 retries    (21.9s)
  ```

  The second attempt does nothing the first wasn't; it just runs against a warm
  file cache after the first paid to read the bundled `claude.exe` past Windows
  Defender. Timing the first one out therefore *costs* a teardown, a backoff and
  a whole second spawn to reach a handshake that was nearly done — so the short
  timeout made startup slower on average, not faster. Hub startup compounds it
  by spawning several CLIs within seconds of each other.
- **Fix** (`sdk_bridge.py`): `CONNECT_TIMEOUT` 45 s → **180 s** (~4.7× p99,
  4× the slowest observed success). It remains a backstop against a hang, not a
  performance budget — a hung handshake still gets torn down, just not a live
  one. `connect()` now also logs the handshake cost on *success*, so the
  distribution stays observable instead of having to be reconstructed from
  surrounding lines.
- **And the message said nothing.** `str(asyncio.TimeoutError())` is the empty
  string, which is why the log read `SDK connect failed (attempt 1): ` and the
  user saw an unexplained "SDK connection failed". All three connect-failure
  messages now interpolate a `_why` that names the timeout and its duration, or
  falls back to the exception's class name when it too has no text.
- **Tests:** `tests/test_connect_timeout.py` (6). Mutation-verified — restoring
  45 s fails the margin test.

## The `bg-done` bell rang three seconds before the model carried on — FIXED (2026-08-16)

- **Symptom:** *"i seem to still be hearing bells when no turn is starting or
  stopping, even though i have `--bell turn-done bg-done rate-hit`"*.
- **The filter was innocent.** The per-ring logging added for the previous
  report answered this one directly: all 20 rings in the log were `turn-done` or
  `bg-done`, and the only *suppressed* rings were two `interrupt`s — correctly
  filtered. Nothing outside the `--bell` set ever reached the browser.
- **What the log did show** was a correlation with no exceptions. Every one of
  the nine `bg-done` rings was followed by a `ghost turn begin` **in the same
  session**, 2.3–5.0 s later:

  ```
  22:49:06,679  bg task bb1hiiw91 (Benchmark boot test (background)) completed: status=completed (via task_updated)
  22:49:06,681  bell: bg-done rung session=2e281cb3-47e title='OSa' busy=False turns=7
  22:49:10,233  ghost turn begin: SDK streaming without active run_turn (session_id=2e281cb3-47e)
  ```

  Same shape at 19:58:16→19:58:20, 20:20:51→20:20:54, 22:24:02→22:24:05,
  22:32:23→22:32:26, 23:02:12→23:02:17, 23:03:29→23:03:33, 23:21:56→23:22:00,
  23:23:37→23:23:40. Nine for nine.
- **Root cause.** That gap is the CLI's documented behaviour, already described
  in the "Why output can continue after an interrupt" comment at the top of
  `sdk_bridge.py`: a finished background task becomes a `<task-notification>`
  fed to the model, which resumes streaming. So at the completion instant
  `run_turn` has exited and `state.busy` is False — the session *looks* parked —
  but it is about to keep working on its own. `in_bg_wait()` samples exactly
  that instant, so "the model is between tool calls" was read as "the user is
  waiting on this task".
  The bell means *come and look, this is finished and nothing else is
  happening*; ringing three seconds before the model picks the result up
  inverts it. Worse, a false ring is indistinguishable by ear from a real one,
  so it devalues every other bell.
- **Fix** (`sdk_bridge.py`): defer the *judgement*, not the bell.
  `_announce_bg_completion` now calls `_arm_bg_done_bell()`, which starts a
  `BG_DONE_BELL_GRACE` (10 s, comfortably above the observed 5.0 s worst case)
  timer; `_ring_bg_done_after_grace` re-checks `in_bg_wait()` at the deadline and
  logs `bell: bg-done withdrawn` if the session resumed.
  `_cancel_bg_done_bell()` is called wherever `busy` flips True — `run_turn` and
  `_begin_ghost_turn_if_needed` — so a ghost turn that both begins *and* ends
  inside the grace (2.1 s ones are logged) still withdraws the ring, which the
  fire-time re-check alone would miss. One pending timer at a time, so a burst of
  completions rings once; `_shutdown` cancels it.
- **Tests:** `tests/test_bg_done_bell_grace.py` (9). Mutation-verified — removing
  the coalescing, the ghost-turn cancel, or the deferral each fails a test.
- **Residual:** the ghost turns themselves are a separate, still-open issue
  (`turn_active` is set only by `run_turn`; see the entry further down). This
  fix makes the bell correct *given* ghost turns rather than depending on them
  going away.

## A silently-cancelled worker made a session ignore every prompt — FIXED (2026-08-16)

- **Symptom:** *"in the same session, i manually entered the prompt again while
  it was idle since it didn't send, and it didn't do anything. it showed the
  prompt coming from me, but stayed idle."* Same session as the entry below
  (rid `s5`, forward raytracer), but a **different bug** — and this one is not
  in the "prompt didn't send" class at all: the prompt was routed *correctly*.
- **How it was found.** Every observable signal said the session was healthy, so
  the log alone could not settle it. The chain was:
  1. `bell: turn-done -> browser` at 21:30:29.161 proves the worker reached
     `_await_next_prompt` and parked (that log line is its first statement).
  2. The persisted queue file
     (`…/orchestrator2/queues/D--visual-studio-projects-forward-raytracer.json`)
     still held exactly **one** entry with `saved_at` = 21:39:24 and was never
     touched again. `PersistentDeque` mirrors on *every* mutation and does not
     dedup — so the second prompt never reached `queued_prompts`, i.e. `busy`
     and `connecting` were both False and it went to `event_queue`.
  3. No `run_turn start` for bridge `6d70` ever followed ⇒ nobody consumed it.
  4. A live probe attached to `ws://…/ws?rid=s5` and sent `/connect`: **nothing
     happened at all.** The worker was gone.
  5. `sys.remote_exec` (PEP 768) into the running hub dumped every runtime's
     worker task. For `s5`: `"stop_event": false`, `"busy": false`,
     `"viewers": 1`, `"event_queue_size": 3`, and
     `"worker_repr": "<Task cancelled name='sdk-worker' …>"`.
- **Root cause — a cross-task anyio cancel scope inside the SDK.**
  `claude_agent_sdk`'s `SubprocessCLITransport.connect()` does
  `self._stderr_task_group = anyio.create_task_group(); await …__aenter__()`
  in whichever task calls it — the **worker**. Its `close()` does
  `cancel_scope.cancel(); await …__aexit__(...)` in whichever task calls
  `disconnect()`. anyio delivers a scope's cancellation to the task that
  *entered* it, so a disconnect from any other task **cancels the worker**; and
  `close()` wraps the whole thing in `with suppress(Exception)`, which also eats
  the "cancel scope exited in a different task" `RuntimeError`. The offender was
  `api_session_launch`'s `asyncio.create_task(existing.bridge.reconnect())`.
- **Why it was invisible.** The reconnect *succeeds* (`dispatcher start: gen=3`
  is in the log), `stop_event` stays clear, the client, state, runtime and
  sockets are all fine, and the status bar reads "idle" — which is true. The old
  `_safe_worker` re-raised `CancelledError`, so the task just vanished with no
  log line. Every prompt afterwards landed in an `event_queue` nobody was
  reading, forever.
- **Fixed in three layers:**
  1. *The trigger* — `api_session_launch` now pushes `("connect", "")` onto
     `bridge.event_queue` so the reconnect runs **on the worker task**. This
     also matches what a user-typed `/model` mid-turn already did.
  2. *Detection* — `SDKBridge._warn_if_foreign_task()` logs an error with a
     stack from `connect()`/`disconnect()` whenever they run off the worker
     while it is alive. `_shutdown()` is exempt by construction: it has already
     joined the worker, so `_worker_task.done()` is True.
  3. *Recovery* — `SDKBridge._spawn_worker()` replaces `start()`'s inline task.
     A `CancelledError` arriving with `stop_event` clear is never legitimate, so
     it now logs loudly and **respawns a fresh worker task**. It must be a fresh
     task, not a retry inside the existing one: anyio's
     `CancelScope._deliver_cancellation` re-arms via `call_soon` for every task
     still in the scope, so a worker that swallowed the cancellation would be
     cancelled again at its next await forever. The restart passes
     `skip_connect=self.client is not None` so it cannot fork a second
     `claude.exe` onto the session, skips `config.initial_prompt`, and clears
     stale `busy`/`connecting`.
- **Covered by** `tests/test_worker_survival.py` (10 tests), including one that
  pins the *upstream* anyio behaviour — if a future anyio/SDK release stops
  cancelling the host task, that test fails and tells us the workaround can be
  revisited.

## The 8s prompt watchdog was disarmed by ambient traffic — FIXED (2026-08-16)

- **Was:** `PROMPT_WATCHDOG_MS = 8000` in `static/app.js` was cleared by **any**
  inbound message, on the theory that traffic proves the prompt is being
  handled. It doesn't. `_tick_runtime` force-sends a status snapshot every
  `_STATUS_HEARTBEAT_SECONDS = 30.0` whether or not anything changed, and bells,
  panel updates and background-task notices arrive independently of any prompt.
  A backend that had stopped processing prompts entirely kept re-disarming the
  watchdog meant to notice exactly that. It didn't *cause* the wedged-worker
  outage above, but it is why the tab sat on "idle" for an hour without a word.
- **Now — a correlated ack.** The tab tags each watched prompt with a
  `prompt_id` (`TAB_ID + '-' + seq`); the server replies
  `{"type": "prompt_ack", "prompt_id", "disposition"}` **to that socket only**,
  naming where the prompt landed:

  | disposition | meaning | watchdog verdict |
  |---|---|---|
  | `queued` | parked in `state.queued_prompts` behind a turn/connect | benign — it's visible in the panel |
  | `enqueued` | handed to the worker on `event_queue` to run *now* | a turn **must** start, else escalate |
  | `immediate` | answered inline (immediate command, `/mcp`, interrupt) | done |
  | `rejected` | nothing took it | already explained by the server |
  | *(no ack)* | the server never took it | half-open socket / dead server — close and reconnect |

  Only `enqueued` carries an obligation, and it is the disposition the outage
  produced. Its failure gets its own message — reconnecting wouldn't help,
  because the server is fine and the *session* isn't.
- **Two subtleties worth keeping:**
  - The check is "did a turn ever start", not "is it busy now" — a short turn
    can start *and finish* inside the 8s window, and accusing a session that did
    exactly what it was asked is worse than not checking. `_watchedPrompt.started`
    latches the busy transition.
  - "A turn visibly ran" also satisfies the *no-ack* branch, so a cached tab
    talking to a pre-ack backend behaves as before rather than closing healthy
    sockets. Frontend/backend version skew is a recurring reality here.
- **The ack is applied in one place**, a wrapper around `_dispatch_ws_message`
  that defaults to `immediate` when no branch dispositioned the prompt. The
  dispatcher has ~two dozen early returns and a missing ack does *not* fail
  safe: it produces a spurious "no response from the server" and closes a
  working socket. `{type:'command'}` re-dispatches the **same dict** so the ack
  bookkeeping isn't duplicated.
- **Covered by** `tests/test_prompt_ack.py` (14 tests), each mutation-verified.

## "The prompt didn't send", 4th instance — CLASS CLOSED (2026-08-16)

- **Symptom:** *"i started a session, sent a prompt while it was connecting, it
  queued it, after it connected, the prompt didn't send. it seems there's
  always another 'the prompt didn't send' bug since the beginning."*
- **This trigger:** `api_session_launch` (server.py) reuses a live runtime when
  a second launch targets a session already hosted, and applies the launcher's
  `--model`/`--effort` by firing `asyncio.create_task(existing.bridge.reconnect())`
  — from the server, unawaited, with no worker checkpoint after it. Confirmed in
  `orchestrator2.log`: launcher pid 97544 POSTed at 21:38:55, the hub reconnected
  runtime s5 (forward raytracer), and `connect` → `dispatcher start` spans
  **21:38:55.646 → 21:39:28.847 = 33 s** of `state.connecting`. A prompt typed in
  that window went to `queued_prompts`, and no `run_turn` for that bridge ever
  followed.
- **The class, not the instance.** Prompts typed while `busy`/`connecting` go to
  `state.queued_prompts`; the worker parks on `event_queue.get()`; the two are
  joined only by hand-placed drain checkpoints. Previous instances (`/model`
  reconnect, `bg-all-done` ghost turn) were each fixed by adding one more
  checkpoint, which is why there was always another one.
- **Fixed structurally:** the poke is wired to the *container*
  (`PersistentDeque.add_listener` → `SDKBridge._poke_for_queued_prompt`), so
  every writer pokes the parked worker automatically and a future writer cannot
  reintroduce the bug. Plus `connect()` re-pokes on the way out (covering
  reconnects nobody awaits), the poke is declined while `connecting` (the client
  is assigned before its handshake completes), and it yields — by re-queueing,
  not dropping — to any event already pending, so it can't preempt `/model` or
  `/btw`.
- **Covered by** `tests/test_queue_poke.py` (14 tests), each mutation-verified;
  the end-to-end one reproduces the report against a fake SDK client with a slow
  `connect()`, and fails with a timeout when the `connect()` re-poke is removed.
- **Two existing tests changed meaning** and were rewritten rather than deleted:
  `test_btw_while_idle_sends_the_btw_text_not_the_queue_head` used a premise that
  is now unreachable (a prompt sitting in the queue while the worker is parked
  and unpoked), and now models the reachable race instead — both signals landing
  together as a turn ends — which pins the priority rule as well as the original
  `/btw` bug.

## A 141-second compaction looked like a hung session — FIXED (2026-08-16)

- **Symptom** (reported as *"in 'OSc' it said what it had to say and then
  scheduled a wakeup, but the client shows still 'working'"*): the status bar
  read `working` for minutes with no output, after the model had visibly
  finished speaking.
- **Not a stuck status.** The status was accurate — the turn genuinely had not
  ended. Reconstructed from the session JSONL (`7baa01e0…`) and
  `orchestrator2.log` (bridge `be00`): `run_turn start` at 19:28:05 with no
  ResultMessage ever, so `state.busy` stayed True. At 23:30:22Z the model
  emitted its closing text **plus a `ScheduleWakeup` tool call** — a tool, so
  `stop_reason: "tool_use"`, so the harness had to make another API call and the
  turn could not end there. That next step tripped an auto-compaction:
  `durationMs: 140989` (141 s), `preTokens: 167897 → postTokens: 5941`,
  `trigger: "auto"`, zero output for the whole window. The post-compaction
  continuation prompt then restarted the work, so the turn ran on (still going
  at 23:35:54).
- **Two real defects behind it:**
  1. The compaction was invisible. The CLI *does* emit
     `{type:'system', subtype:'status', status:'compacting'}`
     (`services/compact/compact.ts` → `setSDKStatus`); orchestrator2 ignored
     the `status` subtype entirely.
  2. Our own wakeup fired at 19:34:22 into that still-live turn and injected
     `"Resume work now…"` as a user message the model had to obey, mid-thought.
- **Fixed:** `_handle_system_message` records `state.cli_status` /
  `cli_status_started_at` and pushes a status update; `state_to_status_dict`
  ranks `compacting` above `busy` and times it; `run_turn` clears the flag at
  turn start so a CLI that dies mid-compaction can't strand the label;
  `_wakeup_timer` defers (re-arms for `WAKEUP_MIN_DELAY`) instead of injecting
  when `state.busy`; and `_cancel_wakeup` gained the same self-cancel guard as
  `_cancel_idle_timer` below, since the re-arm path makes the timer its own
  caller.
- **Covered by** `tests/test_compacting_status.py` (13 tests), each verified
  against a mutant with the corresponding line removed or inverted.
- **Remaining gap (accepted):** the deferral is time-based, not event-based —
  a wakeup that fires during a very long turn re-checks every
  `WAKEUP_MIN_DELAY` rather than waking on the turn-end edge. Cheap and
  self-correcting; worth revisiting only if the re-arm log line gets noisy.

## Idle teardown cancelled itself and leaked 19 live agents — FIXED (2026-08-16)

- **Symptom:** a hub up for one day had **19 `claude.exe` children still
  running**, several resuming the *same* session file (`424654f8`×3,
  `2af9ba44`×2, `7baa01e0`×2, `fd903a58`×2). These are not stray handles: each
  is a live agent, still resumed on its session, still able to edit files and
  commit — two of them on one conversation is exactly the hazard `proc_guard`
  exists to prevent.
- **Root cause** (`server.py`, `_cancel_idle_timer`): `rt.idle_timer` *is* the
  task running `_idle_teardown_after` → `_teardown_runtime` → `_cancel_idle_timer`,
  so the unconditional `timer.cancel()` fired a `CancelledError` into its own
  teardown. It landed at the next await — `await rt.bridge.stop()` — so
  `disconnect()` never ran and the CLI survived. `_teardown_runtime` had
  *already* popped the runtime from `runtimes`, so nothing listed the orphan
  and `api_session_launch`'s duplicate check could not see it either; that is
  why relaunching a session spawned a second and third agent on it.
- **Why it was silent for three weeks.** `CancelledError` is not an
  `Exception` (3.8+), so `except Exception` never saw it; and a task that ends
  *cancelled* rather than failed produces no `Task exception was never
  retrieved`. `py-spy dump` showed an idle event loop — correct and useless,
  because the dead teardown left nothing running. The only trace was in the
  log's counters: `tearing down` 126 vs `torn down` **58**, `reaped` **0**,
  last successful teardown **2026-07-27**.
- **Fixed in three layers:**
  1. `_cancel_idle_timer` compares against `asyncio.current_task()` and never
     cancels the caller (root cause).
  2. `SDKBridge.stop()` = `await asyncio.shield(self._shutdown())`, and
     `disconnect()` moved into a `finally` around the worker join, so neither a
     cancellation nor a wedged worker can skip it. `disconnect()` now snapshots
     the CLI (`proc_guard.snapshot_process`, pid + `create_time`) and kills it
     if it outlived the SDK's teardown, logging instead of swallowing.
  3. `cancel_and_join` is bounded by `CANCEL_JOIN_TIMEOUT` (10 s) and logs the
     stuck task's own stack, so the next variant of this diagnoses itself.
- **Tests:** `tests/test_bridge_shutdown.py` (5, real child processes) and
  `test_multisession.py::test_teardown_from_its_own_idle_timer_still_stops_the_bridge`.
  All mutation-verified: reverting the backstop fails 4 tests; reverting the
  shield fails `test_stop_survives_a_caller_that_keeps_cancelling`.
  `FakeBridge.stop()` in `test_multisession.py` was also fixed to `await` — with
  no await point it ran atomically and could never be interrupted, which is
  what hid this bug from the suite.
- **Still open (accepted):** `find_foreign_claude_for_session` excludes
  `_own_tree_pids()`, so it can never catch an orphan of our own making.
  Narrowing it risks a reconnect false-positiving against its own still-dying
  CLI; the three fixes above prevent the orphan at source instead.

## A lost write made every resume restart from July 24 — REPAIRED (2026-08-16)

- **Reported:** "after i changed the model, claude seemed not to remember any of
  the conversation that just happened."
- **It is a resume-point bug, not data loss.** On 2026-07-24 a lost write left
  NUL runs mid-file in two session JSONLs three minutes apart (size committed,
  data never reached disk). The record in the hole was a `tool_result`, so from
  then on every resume re-attached at the last intact node and grew a new branch
  there. Each new session therefore opened with three-week-old context. It had
  been doing this silently for weeks; a `/model` switch (which reconnects, and a
  reconnect is a resume) is what finally made it visible mid-conversation.
- **Corrected numbers.** An earlier version of this entry said "112,022 records
  (99.7%) unreachable". That was wrong and the metric behind it was wrong: a
  compaction writes `parentUuid: null`, so all pre-compaction history is
  off-chain *by design*. 361 of the raytracer's 362 roots are compact
  boundaries. Real abandoned work: **26 branches / 1,581 records** (raytracer),
  **10 branches / 2,695 records** (SlateOS) — and even those are mostly session
  prefixes whose work continued in later compaction segments.
- **Files:** `~/.claude-account-b/…/8d532b0a-….jsonl` (623 MB, 3 corrupt lines:
  15326 / 46927 / 49223) and `~/.claude-account-c/…/7baa01e0-….jsonl` (914 MB,
  2 corrupt lines: 68164 / 106218). Whole-corpus scan: exactly 2 of 48 files
  (2.92 GB) contain NULs — one machine-level event, not a per-session bug.
- **SlateOS needed no repair.** It compacted after the damage, so its live chain
  is rooted at a fresh boundary and forks away from nothing.
- **Repaired (raytracer), 2026-08-16:** dropped the 3 corrupt lines and
  re-parented *only* the live branch root onto the leaf of the newest preceding
  compaction segment (2026-08-16T14:00) — where the user actually left off.
  Verified: 112,309 records before and after (nothing lost), 0 corrupt lines, no
  NUL hole, chain 375 rooted at the 14:00 boundary, 0 abandoned. Backups and the
  repair script are in `D:\session-backups\`.
  - **The obvious repair would have been wrong.** Chaining all 27 sibling
    branches into one line looks right until you check the roots: they are
    compactions, so the branches are not a severed conversation and stitching
    them would fabricate an order that never happened.
  - Old branches were deliberately left in place — they are history, and
    rewriting history to look tidier destroys the evidence of what happened.
  - The stale `~/.orchestrator2_title_index.json` entry was dropped, since it is
    keyed on file size and the rewrite changed it.
- **Detector:** `check_session_integrity()` runs on every connect, warns once per
  bridge, and requires a hole *and* abandoned work. Two bugs found and fixed in
  it while validating against the real files: it reported the misleading
  `total − chain`, and `_REC_TYPE_RE` took the first `"type":"…"` on the line —
  which on a real assistant record is the message's own `"type":"message"`, so
  it never matched `assistant` at all. Tests: `tests/test_session_integrity.py`
  (20), both fixes mutation-verified. The first attempt at the metric test did
  *not* catch its mutation, because every fixture lacked pre-compaction history
  and so made the right and wrong metrics numerically identical.

## Why the browser kept showing a transcript the model could not see

- We render history by walking the JSONL top-to-bottom; the CLI rebuilds context
  by walking `parentUuid` backwards from the last message. While the chain is
  intact they agree, so the difference is invisible — and when it breaks they
  diverge in the worst direction: the transcript still looks complete.
- Our one guard against a bad resume (`expected_resume_sid`) was gated on
  `first_init`, and `init_seen` is set once and never cleared, so it could never
  fire on a *reconnect* — the only case that matters. Gate removed 2026-08-16.

## A prompt typed during a `/model` switch was never sent — FIXED (2026-08-16)

- **Reported:** "i changed the model, and while it was reconnecting to switch
  models, i typed in a prompt, which it queued, and when it finished changing
  the model, it sat there idle without sending the queued prompt."
- **Confirmed in `orchestrator2.log`** (bridge `6990`, session
  `8d532b0a`, forward-raytracer): turn ends 16:57:11 → worker parks in
  `_await_next_prompt()` → `/model` at 16:57:17 → `dispatcher cancelled gen=2`,
  `connect: resume=8d532b0a…`, `dispatcher start: gen=3` at 16:57:25 → and then
  **nothing for that bridge, ever again**. No `run_turn start` follows.
- **Cause — the two halves.** (1) `server.py` routes a typed message to
  `state.queued_prompts` whenever `state.busy or state.connecting`, and every
  config command (`/model`, `/effort`, `/thinking`, `/connect`, `/clear`)
  reconnects, holding `connecting` True for seconds. So a prompt typed in that
  window is *always* queued. (2) `_await_next_prompt` applied the command and
  went straight back to `await self.event_queue.get()`. Nothing else pokes it →
  idle forever with the prompt sitting in the panel.
- **Why it looked intermittent:** `_between_turns` reconnects at the top and
  drains `queued_prompts` further down, so the identical keystrokes worked when
  a turn happened to be ending and stranded the prompt when the session was
  already parked.
- **Fixed:** `_await_next_prompt` pops a queued prompt after
  `_apply_idle_config_command` returns True. Race-free because `connect()`
  clears `connecting` in a `finally` before `reconnect()` returns.
- **Also fixed, same family:** `worker_loop`'s initial-prompt wait was a second,
  hand-rolled copy of the idle loop that additionally dropped `/compact`,
  `/btw` and wakeups before the first turn. It now calls `_await_next_prompt()`,
  so there is exactly one idle wait.
- **Tests:** `tests/test_idle_config_reconnect_queue.py` (9). Mutation-tested
  both halves; removing the drain reproduces the hang as a `TimeoutError`.

## Bell rings when nothing bell-worthy happened — INSTRUMENTED, one cause fixed (2026-08-16)

- **Reported:** "it seems i often hear it when a turn wasn't just completed and
  no task just finished and there was no rate-hit, even though i start it with
  `--bell turn-done bg-done rate-hit`."
- **Ruled out by reading the code:** `parse_bell_events("turn-done bg-done
  rate-hit")` is REPLACE mode and yields exactly those three, so
  `requires-action` / `interrupt` are filtered at ring time. An *interrupted*
  turn returns early and rings `interrupt` (disabled), never `turn-done`. Ghost
  turns don't ring at all. `rate-hit` is edge-triggered on the status
  transitioning to `rejected`. The live hub (pid 6760) was verified to have
  been started with the reported flags.
- **Fixed — `--bell` is dropped when a launch reuses a running hub.**
  `_launch_into_hub()` forwarded only `cwd`/`resume`/`no_continue`/`model`/
  `effort`/`config_dir`, so a session launched into an existing hub inherited
  the *hub process's* bell set. Start the hub without `--bell` and every later
  `--bell ...` launch is silently ignored — precisely "even though i start it
  with". `bell_on` is now in the payload, in `_create_runtime()`'s overrides,
  and applied to an already-live runtime.
- **Instrumented — a bell used to leave no trace at all.** Neither the ring,
  the suppression, nor the broadcast logged anything, and the `bell` WS message
  carried no session identity. In a hub hosting several sessions, a bell from a
  background tab sounds identical to one for the session you're watching, so
  the report could not be confirmed *or* refuted. `ring_bell()` now logs every
  ring **and** every suppressed ring with event + session; `_flush_bell()` logs
  the broadcast; the message carries `session_id`/`session_title`.
- **Still open:** the remaining suspect is exactly that cross-session case — a
  turn completing in another session ringing while the user looks at a
  different tab. Next occurrence, grep `bell:` in the log: the line names the
  event and the session, which settles it. If it is cross-session, the fix is
  UI (attribute or mute per session), not the ring sites.
- **Tests:** 6 in `tests/test_bell_attribution.py`, verified against three
  reintroductions (payload field dropped; ring log dropped; suppression log
  dropped).

**Moved here (2026-12-21):** the suspect still open is in known-issues.md,
"A bell may ring for another session's turn, and the page does not say
whose".

## Ctrl-C said "interrupted" but the turn kept talking — PARTLY FIXED, partly not-a-bug (2026-08-15)

- **Reported:** "often when i hit ctrl-c to interrupt a turn, it says it's
  interrupted but then it keeps working and outputting text, and i have to hit
  ctrl-c once or maybe twice more to get it to stop."
- **The "it says it's interrupted" half was a real bug — FIXED.** `server.py`
  broadcast `"Turn interrupted."` the instant Ctrl-C arrived, *before* the
  control request was even sent, and on top of `run_turn`'s own reporting. So
  the UI asserted the turn had stopped while the CLI was demonstrably still
  streaming. `_do_interrupt()` now stays quiet when a live turn will report for
  itself, and otherwise says `"Interrupting…"` — a claim it can actually vouch
  for.
- **The "keeps working" half is not a bug, and the guard written for it was
  reverted.** From `orchestrator2.log` (pid 6760, bridge=6990):

  ```
  23:05:11,152  UserMessage during turn: '[Request interrupted by user for tool use]'
  23:05:11,153  run_turn exit: normal (turns=2)
  23:05:22,033  async AssistantMessage between turns: ... blocks=['ThinkingBlock']
  23:05:22,033  ghost turn begin: SDK streaming without active run_turn
  23:05:24,087  async UserMessage between turns: '[Request interrupted by user]'
  ```

  The matching session JSONL fills in the gap: at `23:05:15.371` a background
  Bash task ("Find light area usage in scenes", exit code 0) completed and
  enqueued a `<task-notification>`, which the CLI fed to the model. The CLI
  builds its `abortController` **per dequeued command** (`print.ts:2133`) and
  the SDK `interrupt` control request only calls `abortController.abort()` — it
  never clears the command queue, so the notification dequeued afterwards ran
  with a fresh controller. `print.ts:2010-2013` states this "matches TUI
  behavior", so interactive Claude Code does the same. The variable delay
  (2.1 s / 8.5 s / 10.9 s across the 3 resurrections in 20 logged interrupts) is
  each background task's own runtime plus the API round trip.
- **Why the guard was reverted rather than kept:** it discarded a completed
  background task's result that the CLI had already written to the session
  JSONL, so the live view would disagree with the history on reload — output
  vanishing and then reappearing. It also re-asserted `client.interrupt()` at a
  legitimately woken model, cancelling work the user could see.
- **Tests:** 7 in `tests/test_interrupt_ghost_turn.py` (replacing the deleted
  `test_interrupt_guard.py`), verified against three reintroductions —
  suppression guard restored, auto-re-assert restored, unconditional server
  announcement restored. Each fails a distinct subset.
- **Open, if the user wants it:** the SDK has no equivalent of interactive
  mode's `ctrl+x ctrl+k` (`handleKillAgents` → `clearCommandQueue()` + kill
  running agents) or Esc-pops-queued-commands. A deliberate "stop background
  tasks too" control would give the user the "stop *everything*" reading of
  Ctrl-C honestly, instead of inferring it.

## A completed background task could vanish without a trace — FIXED (2026-08-15)

- **Found while answering:** "why wouldn't it say 'background task x
  completed'? there's already a mechanism that shows when a background task
  completes." There is, and it's wired end to end
  (`task_notification` → `bg_complete` → `chat.js:_addBgComplete`) — but it had
  a silent hole.
- **Root cause:** `_handle_system_message`'s `task_notification` and
  `task_updated` branches were both `if entry: <broadcast>` with **no `else`**,
  and `complete_bg_task()` returns `None` for two unrelated reasons — a
  duplicate completion (fine to ignore) *and* a task that was never registered.
  The latter is real: the CLI keeps background tasks running across a
  `--continue`/`--resume`, so a bridge that attached afterwards never receives
  their `task_started`. Such a completion produced **no broadcast and no log
  line**, so the model would wake an idle session with no visible cause and
  nothing afterwards could say whether the notification had even arrived.
- **Fix:** both branches now call `_announce_bg_completion()`, which separates
  the two cases — duplicates stay silent but log it; an unregistered task is
  rendered from the notification's own fields. The bg-wait bell and the
  `bg-all-done` wakeup remain gated on a known entry, so an unregistered task
  can't fire a wakeup for work nobody tracked. `task_started`,
  `task_notification` and `task_updated` all log now, so a completion with no
  matching start line identifies the case directly.
- **Tests:** 6 in `tests/test_bg_completion_announce.py`, verified against
  three reintroductions (silent drop restored; wakeup ungated; dedupe removed).
  Each fails a distinct test.
- **Note on the 2026-08-15 interrupt case above:** it is *not* established that
  this hole is what hid the notification there — that path logged nothing at
  the time, so the log simply cannot say. It is now loggable.

## `/rename` reverted to the old title on every reload — FIXED (2026-08-15)

- **Reported:** "i keep doing `/rename OSc` in the project for
  `d:\visual studio projects\os` under `c:\users\inhahe\.claude-account-c`, but
  every time i load it later, it's `OS` again."
- **Root cause — we were losing an append race we can't win.** Claude Code keeps
  the title in memory (`currentSessionTitle`) and re-appends it at EOF from
  `reAppendSessionMetadata()` on **every compaction** and again on **resume**
  (`adoptResumedSessionFile`). It only notices a rename written by anyone else
  if that record is still inside the last **64 KiB** of the file when it next
  looks (`readFileTailSync` / `LITE_READ_BUF_SIZE = 65536`), and the resume path
  passes `skipTitleRefresh` so it doesn't look at all. orchestrator2 resolved
  titles as "last `custom-title` in the file wins", so the CLI's stale stamp
  always had the last word.
- **Evidence** (from the reporter's own 845 MB session
  `7baa01e0…jsonl`, dumped with a throwaway script):
  - 979 `custom-title` records: **933 `'OS'` vs 46 `'OSc'`**, recurring every
    ~700 KB–1.3 MB — the compaction cadence.
  - Neither the first nor the last 64 KiB of the file contains *any*
    `custom-title` record, so the CLI's external-writer refresh is a permanent
    no-op on a file this size.
  - Rename #912 at offset 794,639,953 → reverted by a compaction stamp at
    794,733,905, i.e. **94 KB later**, just outside the 64 KiB window.
  - Rename #932 at 811,000,930 landed <64 KiB before a compaction, was absorbed,
    and survived 45 stamps — then was reverted at 844,841,088 by a *resume*
    stamp (recognisable by having no `last-prompt` before it and a 6-hour gap).
- **Fix:** `session.py` now records a **rename pin** in
  `~/.orchestrator2_renames.json` (`{title, stale[], at}` keyed by JSONL path) and
  `_apply_rename_pin` overlays it on the raw scan. A JSONL title in `stale` is
  treated as the CLI re-stamping something the user already replaced; a title we
  have never seen is a genuine newer rename and drops the pin. See design.md §8a.
- **Also fixed here:** the manual-append fallback serialised with default
  `json.dumps` separators (`{"type": "custom-title", …}`), which the CLI's
  `startsWith('{"type":"custom-title"')` check could never match — so that path
  was invisible to the CLI even inside the 64 KiB window. Now compact.
- **Tests:** 6 in `tests/test_session_titles.py`; each verified to fail when its
  fix is reverted (3 on the pin overlay, 1 on write-through persistence, 1 on
  cross-session leakage, 1 on the separators).
- **Known limitation (documented, not a bug):** renaming *back* to a
  previously-used title from outside orchestrator2 looks identical to a stale
  re-stamp and will be overridden. Rename from orchestrator2 to escape.

## Idle tabs burned CPU forever — FIXED (2026-08-15)

- **Reported:** "my four open orchestrator2 tabs are taking the most cpu of all
  my chrome tabs by far, even though they're doing nothing at all atm."
- **Measured** with Playwright against the live hub (`tools/measure_tab_cpu.py`):
  one visible, *idle* tab cost **~2.7% of a core**, against 0.4% for
  `about:blank` in the same browser. Four tabs ≈ 10% of a core, permanently.
- **Root cause:** the 2s status ticker broadcast a `status_update` even when the
  snapshot was byte-identical, and several renderers wrote the DOM
  unconditionally on receipt. Each write forced a style recalc + layout +
  repaint of a **53,000-element** document. Main-thread JS was 0.02% of a core,
  so a JS profile showed the page as 99% idle — the cost was entirely in the
  paint/raster/composite path, which `Performance.getMetrics` cannot see.
- **Offenders, in order of size:** `_renderTodos` (no change guard at all — full
  `innerHTML` rebuild + `querySelector` + listener re-attach every 2s);
  `_renderTools`/`_renderBg` (guard placed *after* the empty-state `innerHTML`
  write); unconditional `textContent`/`title`/`style.color` assignments in
  `status.js`; and `Commands.setBusy`, whose `classList.add('hidden')` on an
  element that already had the class still re-set the whole `class` attribute.
- **Fix:** (a) `server._tick_runtime()` compares the serialised snapshot against
  `rt.last_status_sig` and sends only on a real change, with a 30s heartbeat;
  (b) `_setText`/`_setHTML` helpers, a signature guard on the todos panel,
  guards moved before the empty-state writes, and `setBusy` made idempotent in
  both `commands.js` and `panels.js`.
- **Result:** an idle tab now performs **zero DOM mutations**
  (`tools/probe_mutations.py`); measured cost fell to 1.5% with the old server
  still ticking, of which 0.7% is just Chrome holding the large DOM on screen.
- **Tests:** `tests/test_status_ticker.py` (7 tests; verified by reintroducing
  the unconditional broadcast — 5 fail).
- **Residual, not a bug:** ~0.7% of a core per tab is the static cost of the
  message DOM itself and scales with `--max-dom-messages` (default 2000,
  ~48 elements per message). Lowering it trades scrollback for idle cost.

## Interrupt sent the queued prompt but the turn died instantly — FIXED (2026-08-14)

- **Reported:** "i just had a queued prompt and then ctrl+c'd the turn and then
  it sent the queued prompt (or at least showed it as coming from me) but it
  didn't start working again, it stayed idle, i had to send the prompt again."
- **Regression from the 2026-08-07 parked-worker interrupt poke** — before that,
  Ctrl-C during a ghost turn did nothing at all, so there was no race to lose.
- **Root cause:** `interrupt()` queued the parked-worker wakeup *before*
  awaiting `client.interrupt()`. The worker drained the queue, echoed the
  prompt and entered `run_turn` (setting `turn_active`) while the CLI's
  wind-down was still in flight, so the dispatcher delivered the *previous*
  stream's terminator into the *new* turn. From `orchestrator2.log`:
  ```
  20:02:34 ghost turn begin: SDK streaming without active run_turn
  20:05:36,935 run_turn enter: turns=37 drained=0 ta.is_set=True
  20:05:36,972 UserMessage during turn: '[Request interrupted by user]'
  20:05:36,973 run_turn ResultMessage: error_during_execution elapsed=0.0s
  20:05:36,974 run_turn exit: normal (turns=38)
  ```
  A 40 ms turn, killed by a result belonging to the stream it replaced. The
  ghost turn's own `ghost turn end` never logged either — same message, eaten
  by the same turn.
- **Fix:** `SDKBridge._interrupt_settled` (`asyncio.Event`, set by default).
  `interrupt()` clears it only when interrupting a stream nobody is consuming
  (`state.busy` and not `turn_active`), issues `client.interrupt()` before the
  wakeup poke, and `run_turn` awaits it (5 s cap) *before* setting
  `turn_active` — so the terminator still reaches `_handle_async_message`,
  which closes the ghost turn and sets the event. Released again in
  `run_turn`'s `finally` so a stale clear can't outlive a turn.
- **Why wait rather than swallow the stray result:** waiting guarantees the
  prompt is sent to a quiesced CLI. Swallowing it after `query()` would leave
  us unable to tell whether that query had been discarded along with the
  interrupt — a hung turn instead of a dead one.
- **Tests:** `tests/test_queue_drain.py` —
  `test_interrupting_a_ghost_turn_holds_the_next_turn_until_it_winds_down`,
  `test_interrupting_an_idle_session_does_not_hold_anything_back`,
  `test_interrupting_a_live_turn_does_not_hold_anything_back`,
  `test_the_wind_down_result_releases_the_next_turn`,
  `test_a_starting_turn_waits_for_the_wind_down`,
  `test_the_wait_gives_up_rather_than_stalling_forever`.

## Auto-continue deleted entirely — REMOVED (2026-08-14)

- **Was:** `config.auto_continue` defaulted to `False` and nothing ever set it —
  no `--auto-continue` flag (argparse had only `--auto-compact` /
  `--auto-reconnect` / `--auto-shutdown`), no `/auto` command, no assignment to
  `state._auto_continue`. The single gate in `_await_next_prompt` was therefore
  unreachable, and it was the **only** site that returned
  `state.continue_prompt` — so `CONTINUE_PROMPT` never reached the model, and the
  model was never asked to emit `[WAITING]` / `[DONE]` at all. Meanwhile
  `README.md` and `design.md` described the loop as running every turn and
  checking sentinels and burst limits: prose for behaviour that could not happen,
  which is exactly how a reader ends up "fixing" a bug that isn't there. (The
  first version of this entry did precisely that — it diagnosed a missing
  sentinel scan inside a live loop. There was no live loop.)
- **Removed:** `CONTINUE_PROMPT`, `WAITING_SENTINEL` / `DONE_SENTINEL`,
  `CONTINUE_RESPONSE_DELAY_SECONDS` / `CONTINUE_BURST_LIMIT` /
  `CONTINUE_BURST_WINDOW_SECONDS` plus the four `Config` fields built on them,
  `Config.auto_continue`, `State.continue_prompt`, `SDKBridge._is_auto_turn`
  (write-only), the auto-resume gate in `_await_next_prompt`, and the
  `"waiting"` / `"done"` / `"burst"` branches in `state_to_status_dict`.
  `needs_user_attention` is now only ever `None` or `"api-error"`. `README.md`,
  `design.md`, and the stale code comments (the `config.py` bell-events note,
  `_between_turns`, and `_surface_api_error_loop`'s "Auto-continue has been
  paused" banner) were updated to match. Suite green: 155 passed.
- **This is already-known, acted-on design:** `config.py:117-120` records that
  the `'done'` / `'waiting'` / `'stalled'` bell events were *removed* because the
  loop is dead, along with `'api-stall'` ("it only existed to halt that dead
  auto-continue loop"). Every completed turn returns control to the user
  (`sdk_bridge.py:2738-2749`).
- **Not "broken if enabled" — just far narrower than documented.** Flipping
  `auto_continue` to `True` would *not* restore the documented per-turn loop: no
  such path exists. `_between_turns` returns `_await_next_prompt()` on turn
  completion (`sdk_bridge.py:2749`), and `state.continue_prompt` is returned from
  exactly one place in the whole file (`:2853-2855`). Enabling the flag would buy
  only a one-shot auto-resume on `bg-all-done` / `rate-limit reset` /
  `api-status-recovered`. That path works mechanically — being event-driven and
  one-shot, it can't hammer, which is why it never needed the burst knobs. Its
  one incoherence: `CONTINUE_PROMPT` still instructs the model to emit
  `[WAITING]`/`[DONE]`, and nothing reads them.
- **Deliberately KEPT — `session.py`'s prefix match** on "If you need input from
  me before continuing, pause and include". It classifies *replayed* history:
  old transcripts, and any from the single-file `Python Agent/orchestrator.py`
  (which does still implement auto-continue), contain that text, and dropping the
  match would re-render them as ordinary user bubbles instead of collapsed
  injected-prompt boxes. It is a literal string, so deleting `CONTINUE_PROMPT`
  did not break it. Do not "finish the cleanup" by removing it — the comment
  there says so too.
- **If it is ever revived:** the sentinel scan must run over *visible assistant
  text only* and must **not** include `ThinkingBlock` content — reasoning
  routinely discusses the sentinels by name, so scanning thinking would let a
  turn trip its own stop condition just by thinking about it. (Moot on models
  newer than opus-4-6, whose thinking text is returned encrypted and empty — see
  the encrypted-reasoning entry below — but live again on opus-4-6.)

## "Turn N completed" appeared *after* the next turn's prompt — FIXED (2026-08-12)

- **Reported:** "sometimes it says `Turn 102 completed (0:26:41) — success` not
  after the turn completes but after the prompt for the next turn. maybe only
  when the prompt was queued."
- **Root cause:** a turn that ends on a compaction deliberately does *not*
  broadcast `turn_end`. `run_turn` parks it in `state.pending_compact_turn_end`
  and arms a 10 s timer, so a post-compact ghost turn can claim the marker
  instead (`_claim_pending_compact_turn_end`). The last-resort backstop is
  `run_turn`'s own flush at the **start** of the following turn
  (`sdk_bridge.py`, top of `run_turn`) — which runs after `_between_turns` →
  `_pop_queued_prompt()` has already echoed the next prompt. Hence:
  1. turn N ends on a compaction → pending armed, no marker;
  2. `_pop_queued_prompt()` broadcasts `user_message` ← the prompt appears;
  3. next `run_turn` flushes ← "Turn 102 completed" appears *below* it.
- **Why "only when queued" was a correlation, not a rule:** a queued prompt
  starts the next turn immediately, always inside the 10 s grace, so it always
  loses the race to the timer. A hand-typed prompt usually takes longer than
  10 s, letting the timer win — but typing within 10 s reproduces the same
  inversion through `server.py::_enqueue_prompt`.
- **Fix:** new public `SDKBridge.flush_pending_turn_end()`, called before the
  echo at both echo sites — `_pop_queued_prompt()` (bridge) and
  `_enqueue_prompt()` (server). Pure reordering: `run_turn` would have flushed
  the same marker moments later, and flushing with nothing pending early-returns.
  A held-back pop (queue head being edited) doesn't flush — nothing is echoed
  there, so the ghost-turn claim keeps its chance at the marker.
- **Residue (cosmetic, unfixed):** when the browser echoes a prompt
  *optimistically* (`client_echoed`), the echo has already been painted
  client-side before the server sees the message, so the flushed marker still
  lands below it. Fixing that would need the frontend to insert `turn_end`
  above a trailing unconfirmed echo. Not worth the machinery: the deferred
  marker only exists in the seconds after a compaction.
- **Tests:** `tests/test_queue_drain.py`
  (`test_pop_closes_out_a_deferred_turn_end_before_echoing`,
  `test_pop_with_nothing_pending_emits_no_turn_end`,
  `test_held_back_pop_does_not_flush_the_turn_end`) and
  `tests/test_prompt_echo.py`
  (`test_enqueue_closes_out_a_deferred_turn_end_first`,
  `test_send_arrow_closes_out_a_deferred_turn_end_first`,
  `test_enqueue_flushes_even_when_the_client_echoed`,
  `test_enqueue_with_nothing_pending_emits_no_marker`).

## Prompts sent by the queue's send arrow never appeared as "you:" — FIXED (2026-08-07)

- **Reported:** after an interrupt failed to send a queued prompt, the user hit
  the green ▶ arrow next to it — "then it answered the prompt, but my prompt
  never showed up as a message from 'you:'." An answer under no question.
- **Root cause:** only *one* producer of `("message", …)` on the event queue
  echoes the prompt to the transcript — the browser's optimistic echo in
  `app.js send()`, which fires only when it believes the session is idle and
  reports itself via `client_echoed`. Every other producer echoed nowhere:
  `/api/queue/send` (the ▶ arrow), `/queue send` via `forward_payload`, and
  `/graphify` while idle. All three are REST calls or server-side syntheses.
  The consumer end (`_await_next_prompt`'s `kind == "message"` branch) never
  echoed either — it just returned the payload.
- **Why the existing flag didn't cover it:** `State.initial_prompt_client_echoed`
  was a *single slot* set only by the WebSocket handler and read only by
  `worker_loop`'s initial-prompt wait. It described the last message that
  handler happened to see, so it was wrong whenever two prompts were in flight,
  and the REST producers never set it at all.
- **Fix:** `server.py::_enqueue_prompt(rt, prompt, *, client_echoed)` — one
  choke point that echoes unless the client already did, then enqueues. All
  four producers routed through it; the `worker_loop` fallback echo and the
  `initial_prompt_client_echoed` field both deleted (the fallback would now
  double-echo). Prompts arriving via `queued_prompts` are still echoed by
  `_pop_queued_prompt`, so every path is covered exactly once.
- **Note the ordering:** the echo is awaited *before* the `put_nowait`, so the
  question reaches the transcript before the answer starts streaming into it.
- **Regression tests:** `tests/test_prompt_echo.py` (7). Verified by reverting
  the send-arrow call site — 2 of the 7 fail.

## Sent prompt stayed listed in the pending-prompt queue — FIXED (2026-08-07)

- **Reported:** "i entered a prompt while it was working, it queued it, then i
  ctrl-c interrupted it, it sent the prompt, but then the prompt was still also
  in the queue."
- **Confirmed in the log** (`orchestrator2.log`, bridge `d400`, session
  forward-raytracer): turn `'add the fur creature from fur_creature_gi.png…'`
  starts 22:57:37; `[Request interrupted by user]` at 23:15:37,474; queued
  prompt `'sorry, i toldy ou the wrong gallery'` starts 23:15:38,669. Sent
  exactly once — so the model never saw a duplicate; the duplication was
  purely what the panel showed.
- **Root cause 1 (the visible one):** the queue panel renders from a snapshot
  (`queue_update`, or the `panels` blob on `status_update`). `_between_turns`
  popped the prompt and echoed a `user_message` but **never published a new
  snapshot**, so the row stayed on screen — running in the transcript and
  pending in the panel at the same time — until the 2 s status ticker in
  `server.py` happened to overwrite it. That self-healing 2 s window is why it
  survived so long: it looked like a glitch, not a bug. The initial-prompt path
  *did* publish one, which is what showed the omission was accidental.
- **Root cause 2 (latent, worse):** `_between_turns` returned
  `await self._await_next_prompt()` from the `if interrupted:` branch **before**
  the queued-prompt drain. Nothing pokes the worker after an interrupt, so on
  that path the queued prompt sat unsent indefinitely. Which symptom you got
  was a race — `interrupted` is only True when `run_turn` notices the interrupt
  before the SDK's `ResultMessage`, and on a short turn the `ResultMessage`
  wins (that's why this incident took the working path). Same keypress, two
  behaviours.
- **Root cause 3 (found next door):** the `btw` branch of `_await_next_prompt`
  did `queued_prompts.append(payload); return queued_prompts.popleft()` — a
  no-op only when the queue is empty. With anything already pending it sent
  *that* prompt and left the `/btw` text behind.
- **Fix:** one `_pop_queued_prompt()` helper that all four drain sites funnel
  through (initial-prompt wait, `_between_turns`, the `wakeup` branch, and the
  interrupt branch), doing dequeue + transcript echo + `queue_update` together;
  a `_broadcast_queue()` twin of the server's `_broadcast_queue_update`; the
  interrupt branch now drains before parking (and still returns immediately, so
  an interrupted turn can't reach auto-continue/compaction); `/btw` returns its
  own payload.
- **Root cause 4 (the parked-worker case, found by follow-up question "shouldn't
  it send the prompt if i interrupt it and it goes to bg-wait?"):**
  `interrupt()` only poked `turn_msg_queue` when `turn_active` was set, and
  `turn_active` is set *only* by `run_turn`. While a **ghost turn** streams (a
  background task producing output) `state.busy` is True — so server.py routes
  typed prompts into `queued_prompts` — but the worker is parked in
  `_await_next_prompt` and `_between_turns` never runs. Ctrl-C in that window
  did nothing whatsoever: no sentinel (no live turn), no wakeup, no drain.
- **Fix:** `interrupt()` now has two mutually exclusive pokes — sentinel when a
  turn is live, `("wakeup", "interrupt")` on the event queue when parked. The
  wakeup branch drains the queue; on an empty queue it falls through to the
  auto-resume check, which ignores an `"interrupt"` payload, so it can't
  conjure a turn.
- **Regression tests:** `tests/test_queue_drain.py` (14). Verified by
  reintroducing each bug in turn — 5 of 14 fail without the drain/broadcast
  fixes, 1 without the parked-worker poke — and the interrupt cases fail on a
  bounded `wait_for` rather than hanging the suite.

## Background tasks registered with a blank name — FIXED (2026-08-07)

- **Was:** every background task in the bg panel showed an unlabelled row.
- **Root cause:** the `task_started` branch read
  `getattr(msg, "name", None) or ""`, but the SDK's `TaskStartedMessage` has
  no `name` field — the human-readable label is **`description`**. `getattr`
  with a default swallowed the mismatch, so it failed silently and forever.
  Verified against the live SDK:
  `TaskStartedMessage -> [subtype, data, task_id, description, uuid,
  session_id, tool_use_id, task_type]`.
- **Fix:** read `description`, falling back to `name` in case a future SDK
  renames it back. `tests/test_bg_task_fields.py` pins the SDK field names so
  the next rename fails loudly instead of blanking the panel again.
- **Found while investigating a false alarm** (see below) — worth noting that
  the reported symptom was not itself a bug.

## `TaskOutput` events are not background-task completions — NOT A BUG (2026-08-07)

- **Reported:** two `TaskOutput` events appeared, one rendered under *tools*,
  and two background tasks stayed listed as running — suspicion was that
  `TaskOutput` signals a task *finishing* and orchestrator2 was misreading it.
- **Actually:** `TaskOutput` is a genuine tool the model calls to poll or block
  on a background task's output. From the session JSONL (`Good Photons`,
  `8d532b0a`): `tool_use {"name":"TaskOutput","input":{"task_id":"bmhmsjzig",
  "block":true,"timeout":600000}}`. Rendering it under tools is correct.
- **And the tasks really were still running** — the tool results say so
  outright: `<retrieval_status>not_ready</retrieval_status> … <status>running
  </status>`, then a second call returning `<retrieval_status>timeout</…>` with
  `<status>running</status>` after blocking the full 600 s. The panel was
  right. The reason only one of the two showed as a completed tool row is that
  the other was still in flight — a blocking `TaskOutput` occupies the active
  tools panel for up to ten minutes.
- **Keep in mind for future reports:** completion arrives as a `task_notification`
  (or a `task_updated` patch with a terminal status), never as `TaskOutput`.
  The SDK models only `task_started`, `task_progress`, `task_notification`;
  `task_updated` / `task_output` reach the handler as generic `SystemMessage`s
  via the parser's `case _` fallback, so those branches are forward-compat for
  CLI-level subtypes, **not** dead code — don't delete them.

## `--show-thinking` was dead config — FIXED (2026-08-06)

- **Was:** the flag was parsed (`config.py`), copied onto `State`
  (`state.py:553,597`) — and read by nothing. Passing `--show-thinking` did
  exactly nothing, silently, and had for a long time. Its help text
  ("Print full thinking blocks (default: collapsed snippet)") described
  behaviour that did not exist.
- **Root cause:** the chain `Config → State → status dict → WebSocket →
  chat.js` was only built for its first two hops. Nothing serialised the value
  and nothing on the frontend consumed it.
- **Fix — completed the chain, as a display gate rather than a content gate.**
  The considered alternative was gating the *emitters* (the two `sdk_bridge`
  `ThinkingBlock` branches + the `session.py` replay branch) so thinking text
  wasn't sent unless the flag was on. Rejected: the frontend already renders
  thinking as a collapsed, click-to-expand block, so suppressing the text would
  have *removed* a working feature to implement a flag. Instead
  `show_thinking` now rides in `state_to_status_dict()`, `status.js` pushes it
  to `Chat.setShowThinking()`, and `_addThinking()` starts the block open. Full
  text is always sent; the flag only picks the initial state.
- **Also added:** `/show-thinking [on|off]` (immediate command, mirrors
  `/collapse`) so it's changeable at runtime, plus tab-completion. Kept
  deliberately distinct from `/thinking`, which is API-level and forces a
  reconnect — conflating them would mean a display toggle silently disabling
  reasoning.
- **Ordering constraint worth remembering:** `_send_initial_state()` sends
  `status_update` before `history`. Replayed thinking blocks go through the
  same `_addThinking()`, so the reverse order would make the flag silently
  fail on resume.
- **Tests:** `tests/test_show_thinking.py` (10) pins every hop, including
  grepping `status.js`/`chat.js` for the setter and the `if (_showThinking)`
  gate — a string check, but that missing wire is exactly how this became dead
  config. Suite 111 → 121.

## Dead sessions leak their MCP servers under a live hub — FIXED (2026-08-06)

- **Was:** found while sweeping for orphans after the `claude.exe` fix below —
  three parentless process stacks on the machine: two `npx ue-mcp` (Unreal MCP,
  started 08-04 13:45 and 08-06 00:07) and one `bash --norc p6.sh`. The 00:07
  one predates the then-current hub (started 00:32:42), so its parent was an
  earlier, killed server generation.
- **Root cause:** the same Windows "no process-tree teardown" rule, one level
  further down. Real shape, measured on the live hub — each stdio MCP server is
  a five-deep stack under the CLI:

  ```
  python server.py
    +- claude.exe
         +- cmd.exe -> node npx-cli -> cmd.exe -> node ue-mcp
         +- cmd.exe -> node npx-cli -> cmd.exe -> node photoshop-mcp
  ```

  The SDK stops the CLI with `terminate()`/`kill()` — both `TerminateProcess`
  on Windows — which kills only `claude.exe` itself and orphans that entire
  stack. The server's job object *does* eventually collect them, but not until
  the **server** exits, so a long-lived hub cycling through sessions (idle
  teardown, `/cwd`, reconnects, crashes) accumulates a full MCP stack per dead
  session.
- **Fix:** `SDKBridge.disconnect()` — the single choke point all teardown paths
  funnel through (`reconnect()`, `stop()`, the connect-error path) — now calls
  `proc_guard.snapshot_descendants(cli_pid)` *before* stopping the client and
  `proc_guard.reap_descendants()` after. Killing these is unambiguously safe: a
  stdio MCP server speaks to exactly one client over the pipes it was born
  with, so once that client is dead it can never serve anyone again. Remote
  HTTP/SSE MCP servers are not our children and are untouched.
- **Rejected design — nested job objects.** Giving each `claude.exe` its own
  nested job looks like the natural extension of the fix below, but it cannot
  work, and the measurement is worth keeping so nobody retries it: **job
  membership is inherited only at process creation.** Assigning an
  already-running process to a job does not retroactively capture the children
  it already spawned. Measured both ways — assign-then-spawn reaps the
  grandchild; spawn-then-assign leaves it running. Since the CLI spawns its MCP
  servers during its own init, we could only ever assign too late. (En route,
  `AssignProcessToJobObject` also returned `ACCESS_DENIED` until the
  `OpenProcess` mask included `PROCESS_SET_QUOTA | PROCESS_TERMINATE`;
  `PROCESS_SET_INFORMATION` is not enough. Nesting itself works fine.)
- **Why a pid list is sufficient:** the only case where no cleanup code can run
  is the *server* dying, and the job object already covers that. Whenever a
  session is torn down, the server is by definition alive.
- **Two subtleties in the implementation:** the snapshot must be taken while
  the CLI is alive (orphaning destroys the parent links needed to walk the
  tree), and each entry records a creation time because Windows recycles pids —
  the window between snapshot and reap is exactly when the CLI's pid becomes
  available, so killing on a bare pid could shoot an unrelated process.
- **Fragility guarded:** `_cli_pid()` reads SDK-private
  `client._transport._process.pid` and fails soft to `None`. Since a silent
  `None` would quietly restore the leak,
  `test_sdk_still_exposes_the_cli_process_we_reach_for` asserts those
  attributes still exist.
- **Tests:** 6 new in `tests/test_proc_guard.py`, including one that reproduces
  the leak for real (spawn a CLI-like process with a child, kill the parent,
  assert the child *survives*, then reap it) and one asserting a recycled pid
  is spared. Suite 105 → 111.

## Killed servers orphan their `claude.exe`, giving two agents one repo — FIXED (2026-08-06)

- **Was:** after killing all Python processes and starting one session back up,
  the agent in that session reported — correctly — that *another live agent* was
  working the same repo: HEAD advancing while it ran only read-only commands,
  a source file growing 96 → 165 insertions over 40 s with no edits of its own,
  and a corpus case appearing for an issue logged minutes earlier. The Sessions
  lobby showed only one instance of that project.
- **Root cause:** on Windows, killing a process does **not** kill its children —
  there is no automatic process-tree teardown. The SDK spawns `claude.exe` as a
  child, so every orchestrator2 server that died left its `claude.exe` children
  running, still resumed on their sessions, still editing files and committing.
  They belong to no `SessionRuntime`, so the lobby can't see them — hence "only
  one instance" while two were running.

  Measured on the live machine: `claude.exe` PID 34480,
  `--resume 7baa01e0…` (the `os` project), parent python PID 39380 **gone**.
  Started 8/2, still alive 8/6 — **four days**, 15,814 s of CPU (4.4 h), 1.9 GB
  RSS, and it spawned a fresh `bash.exe` *while the diagnosis was running*.
  Meanwhile PID 80900 was a second `claude.exe --resume 7baa01e0…` under the
  current server. Two agents, one 548 MB session JSONL, one working tree.
  (The three processes that started together at 00:33 were a red herring —
  three different projects, one per tab, all legitimate.)
- **Fix — `proc_guard.py`, two independent nets:**
  1. **Job object.** `install_process_reaper()` puts the server process in a
     Windows Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. Children
     inherit job membership, so when the server dies *by any means* — clean
     exit, crash, `taskkill /F` — the kernel terminates every `claude.exe`
     under it. This is the only mechanism that survives a hard kill, because
     no shutdown handler runs for one. Installed at the top of `lifespan`, i.e.
     in the serving process only and before anything can spawn.
  2. **Duplicate-session guard.** `find_foreign_claude_for_session()` looks for
     a `claude` process already resuming the same session id *outside our own
     process tree*; `sdk_bridge.connect()` raises `DuplicateSessionError`
     rather than becoming the second writer. This catches orphans that predate
     the reaper, a second hub, or a user's own `claude --resume` in a terminal.
     The error names the PID and the exact `taskkill` command. Override with
     `--allow-duplicate-session`.
- **Restart interaction (important):** the job would otherwise kill the ⟳
  Restart replacement server, since it's spawned as a child. The job sets
  `JOB_OBJECT_LIMIT_BREAKAWAY_OK` and `_restart_server` adds
  `CREATE_BREAKAWAY_FROM_JOB` (via `proc_guard.breakaway_flags()`, which is 0
  when no reaper installed, so it's safe to add unconditionally). The
  `--detach` parent and the picker console deliberately don't install a reaper.
- **Verified, not assumed:** `tests/test_proc_guard.py` spawns a real parent
  that installs the reaper plus two children, then `taskkill /F /PID <parent>`
  **without `/T`** — the in-job child is reaped, the breakaway child survives.
  Also confirmed end-to-end against a real server: log shows `process reaper:
  active`, and hard-killing that server's PID alone took its `claude.exe` with
  it.
- **Files:** `proc_guard.py` (new), `server.py` (lifespan install + restart
  breakaway), `sdk_bridge.py` (`connect` guard, non-retryable in the connect
  loop), `config.py` (`--allow-duplicate-session`), `requirements.txt`
  (`psutil`).
- **Note:** existing orphans from *before* this fix are not cleaned up
  automatically — the guard will refuse to connect and tell you which PID to
  kill.

## A real model (`claude-fable-5`) missing from `/model` — FIXED (2026-08-05)

- **Was:** `/model` listed only a short, out-of-date set of models.
  `claude-fable-5` had shown up there before and definitely exists —
  `/model claude-fable-5` selected it fine — but it stopped being listed.
- **Root cause:** two failures compounding.
  1. The list comes from Anthropic `/v1/models`, cached in-process because
     `/model` runs on the event loop and must never block on the network. That
     cache was filled by a **single fire-and-forget fetch at startup**
     (`server.py`, task `warm-model-cache`), and `fetch_available_models()`
     swallowed *every* failure with a bare `except Exception: return None` —
     no log line. So one transient failure at startup (an OAuth access token
     that happened to be expired right then → 401, or a network blip) pinned
     that server process to the hardcoded fallback **for its entire lifetime**,
     with nothing anywhere saying why.
  2. The fallback, `KNOWN_MODELS`, was stale: opus-4-8 / opus-4-6 /
     sonnet-4-6 / haiku-3-5 — no fable-5, opus-5 or sonnet-5.

  It looked like the model didn't exist, while typing the id worked, because
  `/model <id>` never validates against the list.
- **Verified, not assumed:** calling `fetch_available_models()` directly
  returns 10 models including `claude-fable-5` — so the API was fine and the
  running process's cache was the problem.
- **Fix:**
  - `config.py`: every failure path now logs *why* (HTTP status, with a
    "token expired? re-login with /login" hint on 401/403; network error;
    unexpected response shape; missing credentials).
  - `config.py`: added `_model_cache_at`, `MODEL_CACHE_TTL` (1 h) and
    `model_cache_is_stale()`.
  - `server.py`: the one-shot warm became `_model_cache_loop()` — retry with
    exponential backoff (30 s → 10 min) while failing, re-fetch every TTL once
    working (so a hub left up for days picks up newly released models),
    cancelled at shutdown with the same `asyncio.wait` pattern as the ticker.
  - `KNOWN_MODELS` refreshed (opus-5, sonnet-5, fable-5, opus-4-7, …).
  - `/model` now reports `live: false` when serving the fallback, and
    `chat.js` renders a note saying the list may be out of date and that any
    id still works when typed. A silent fallback is what made this invisible.
- **Files:** `config.py`, `server.py`, `commands.py` (`_cmd_model_show`),
  `static/chat.js`, `static/styles.css`.
- **Tests:** `tests/test_model_list.py` (+6) — caching, staleness before first
  fetch, TTL expiry, a 401 not wiping a good cache, network-error fallback, and
  a guard that `KNOWN_MODELS` contains the current models.

## Tapping a session in the lobby does nothing on mobile — FIXED (2026-08-05)

- **Was:** on Chrome for Android (and iOS Safari), tapping a session card in the
  `☰ Sessions` overlay never switched sessions. The lobby just stayed open and
  kept live-refreshing that card every ~2 s (the `lobby_watch` push), so the tap
  looked completely ignored.
- **Root cause:** `static/lobby.js` was desktop-only in how it opened a session.
  Every click path went through `_focusOrOpen()` / `_openInTab()`, which relies
  on two things mobile browsers don't provide:
  1. `window.focus()` cannot raise another tab to the foreground on Android
     Chrome / iOS Safari — it's a silent no-op there.
  2. `window.open('', name)` only reuses a named window inside the same
     browsing-context group. A tab the user opened separately isn't related to
     this one, so the lookup misses and the browser spawns a *new blank tab*
     instead of re-using the session's tab.

  Compounding it: a phone typically has a single tab in *landing* mode (no
  session bound), so `_currentRid` is `null` and the "this session is already
  what you're viewing — just close the lobby" short-circuit never fired either.
  Net effect: a stray blank tab in the background, and the phone still parked on
  the lobby.
- **Fix:** detect mobile (`navigator.userAgentData.mobile`, falling back to a UA
  regex) and, on mobile, switch **in place over the existing WebSocket** rather
  than trying to juggle tabs. The server already spoke this protocol — the
  lobby just wasn't using it:
  - running card → `attach {rid}`
  - recent item → `open {session_id, cwd, account}`
  - new-session button → `new {cwd}`

  The server replies `attached {session}`, and `app.js` rewrites the URL to
  `?rid=<rid>` + clears the chat, so a later refresh re-attaches instead of
  forking the session. `openHub()` also just opens the overlay on mobile instead
  of spawning a hub tab.
- **Also fixed (feedback):** the tap used to be silent while the switch was in
  flight. `_setBusyNotice('Opening session…')` now shows immediately, is cleared
  by `onAttached`, and has a 12 s watchdog that turns into "That session didn't
  open — it may have stopped running." `showNotice()` clears the watchdog first
  so a genuine server notice can't be clobbered by it later. And the server's
  `attach`-to-a-dead-rid path now sends a `lobby_notice` in addition to the
  `system_msg` — on mobile the overlay covers the chat, so a `system_msg` alone
  would have been invisible.
- **Files:** `static/lobby.js` (`_isMobile`, `_setBusyNotice`,
  `_clearBusyNotice`, `_attachInPlace`, `_openInPlace`, the three click
  handlers, `openHub`, `onAttached`, `showNotice`);
  `server.py` `_handle_lobby_message` (`attach` failure branch).
- **Note:** picking this up needs a `python server.py` restart *and* a hard
  refresh on the phone (`lobby.js` is cached).

## No thinking blocks shown for models newer than opus-4-6 — FIXED (2026-07-27)

- **Was:** `/thinking` was on and the models were reasoning, but orchestrator2
  displayed no thought blocks at all when running `claude-opus-4-8` or
  `claude-opus-5` (the launcher's `--model`). opus-4-6 showed them fine.
- **Root cause (measured, not guessed):** counting content blocks straight out
  of the live session JSONL:

  | model | thinking blocks | empty text | median chars |
  |---|---|---|---|
  | `claude-opus-4-6` | 111 | 0 | 1162 |
  | `claude-opus-4-8` | 1242 | **1242 (all)** | 0 |
  | `claude-opus-5` | 27 | **27 (all)** | 0 |

  Models newer than 4-6 return **encrypted reasoning**: the `thinking` block
  carries a `signature` but an empty `thinking` string. Confirmed against the
  bundled CLI directly — with `--include-partial-messages` the stream shows
  `content_block_start{type:thinking}` → a single `signature_delta` →
  `content_block_stop`, with **zero `thinking_delta` events**, so the text is
  never sent to *any* client. `--thinking-display summarized` doesn't change it.
  Both of orchestrator2's handlers then did `if thinking_text.strip():` and
  dropped the block outright, so the user saw no sign the model had reasoned.
- **Fix:** treat "empty text + signature" as a real (encrypted) thinking block
  instead of discarding it — `sdk_bridge.run_turn()` and `_message_dispatcher`
  both broadcast `{"type":"thinking","content":"","encrypted":true}`;
  `session.render_session_history` emits the same for replayed transcripts so
  scrollback matches the live view; `chat.js _addThinking` renders a
  non-expandable `💭 Thinking (hidden by model)` row (styled via
  `.msg-thinking-encrypted`); `tool_manager.register_thinking(..., encrypted=)`
  records the flag so `/show #k<seq>` says
  "(reasoning returned encrypted by the model — no text available)" rather than
  showing blank content.
- **Not a bug:** the *content* genuinely cannot be recovered for these models —
  this is an API-side property, not a client limitation. Also note adaptive
  thinking means even 4-6 skips thinking entirely on easy prompts.

## Server burns 100% of one CPU core indefinitely (anyio cancellation spin) — FIXED IN SOURCE (2026-07-26; a running server must be restarted to pick it up)

- **Observed:** a long-lived `server.py` process (PID 17172, started 7/24 05:40, flags
  `--cwd "D:\visual studio projects\forward raytracer" --open --effort max --model
  claude-opus-4-8 --bell turn-done bg-done rate-hit --no-auto-shutdown`) had accumulated
  **60.8 CPU-hours over ~63 wall-clock hours**, i.e. one full core pinned continuously. A
  direct probe on an otherwise idle machine measured **101.4% of one core** (8.11 CPU-s
  over 8 s). The UI was responsive throughout — the spin is invisible from the browser,
  which is why it went unnoticed for days.
- **Why it matters beyond waste:** it silently steals a core from everything else on the
  machine. It corrupted raytracer benchmark measurements twice (the same 4 M-photon mode-M
  render measured 351 s clean vs 813–918 s while contending), and cost several wasted
  render hours chasing "machine throughput drift" that was actually this.
- **Root cause (identified, sampled with py-spy — already installed at
  `D:\python314\Scripts\py-spy.exe`):** the event loop is stuck in anyio's cancellation
  delivery retry loop. Repeated `py-spy dump --pid <pid>` samples show the one active
  thread alternating between a **zero-timeout** `select` (`asyncio\windows_events.py:446`
  via `base_events.py:2018`) and
  `_deliver_cancellation (anyio\_backends\_asyncio.py:611)`. That line is the self-re-arm:

      if should_retry:
          self._cancel_handle = get_running_loop().call_soon(
              self._deliver_cancellation, origin)

  `should_retry` is set `True` for **every** task still in `TaskGroup._tasks`, so once a
  cancel scope has been cancelled and one of its child tasks never finishes exiting, anyio
  reschedules the delivery callback on *every* loop iteration forever. A permanently-ready
  callback means the loop never sleeps in `select`, hence exactly 100% of one core.
- **Narrowing it down from the live process:** `py-spy dump --locals` on the spinning frame
  gave `should_retry=True`, `current=None`, `task=<_asyncio.Task ...>`, **`waiter=None`**.
  `waiter` is `task._fut_waiter`, so the surviving task is **not** parked on a future — it
  is runnable, and anyio therefore calls `task.cancel()` on it again on every single loop
  iteration. That rules out the "blocked in an un-cancellable worker thread" theory (all
  other threads sampled idle: `concurrent.futures` `_worker`s plus anyio's `WorkerThread`
  on `queue.get`) and points squarely at a task that **swallows its own `CancelledError`
  and keeps going**.
- **Prime suspects — three sites that catch their own cancellation:** `sdk_bridge.py:411`
  (`connect`, awaiting an orphan dispatcher), `sdk_bridge.py:494` (`disconnect`, awaiting
  `self._dispatcher_task`) and `sdk_bridge.py:2820` (`stop`, awaiting `self._worker_task`)
  all do:

      try:
          await other_task
      except (asyncio.CancelledError, Exception):
          pass

  That `except` is meant to absorb the *awaited task's* cancellation, but it also absorbs a
  `CancelledError` delivered to **the awaiting task itself** — so if the enclosing scope is
  cancelled here, the coroutine swallows it and carries on to its next `await` (in
  `disconnect`: `await self.client.disconnect()`, itself wrapped in `except Exception`).
  Re-cancelled at that await on the next loop iteration, it never gets to finish, never
  leaves `TaskGroup._tasks`, and anyio retries forever. Proper fix: separate the two cases
  everywhere this pattern appears — `except asyncio.CancelledError: raise if it's ours`, or
  more simply use `await asyncio.wait([other_task])` / `contextlib.suppress` around a
  shielded await so only the *awaitee's* cancellation is absorbed:

      try:
          await asyncio.shield(other_task)      # or: await asyncio.wait({other_task})
      except asyncio.CancelledError:
          if not other_task.cancelled():
              raise                              # our own cancellation — propagate
      except Exception:
          pass

  (`ws_channel.py` was audited too — its writer tasks are stopped with a sentinel, never
  cancelled, so it never had this shape.)
- **Fix as applied:** new `sdk_bridge.cancel_and_join(task, what)` — `task.cancel()` then
  `await asyncio.wait({task})`, which *reports* the awaitee's outcome instead of re-raising
  it, so the awaitee's cancellation/exception is absorbed while a cancellation aimed at us
  propagates normally out of the `await`. Its docstring carries the full rationale. All
  three trap sites now call it (`connect` orphan-dispatcher kill, `disconnect`, `stop`), and
  `server.py`'s lifespan-shutdown `_ticker_task` join uses the same `asyncio.wait` idiom
  inline (avoids importing `sdk_bridge` at shutdown when no bridge ever ran).
- **Regression test:** `tests/test_cancel_and_join.py` pins the two-rule contract — the
  awaitee's cancellation *and* a real exception it died of are absorbed; a cancellation
  aimed at the caller propagates. A fourth test asserts the *old* naive pattern still does
  swallow the caller's cancellation, so the third test can't silently stop discriminating if
  asyncio semantics change.
- **Still worth adding (not done):** the idle-CPU self-check described above. Nothing in the
  product would have reported this spin; it was found only because it was stealing a core
  from unrelated benchmarks.
- **How to pin it down next time (before restarting the process — a restart destroys the
  evidence):** `py-spy dump --pid <pid> --locals` to see `_deliver_cancellation`'s `origin`
  scope and the surviving `self._tasks`; that names the stuck coroutine directly. Failing
  that, add a debug endpoint dumping `asyncio.all_tasks()` with `task.get_coro()` so a
  wedged task group can be identified from the browser.
- **Detection worth adding regardless:** the server already tracks its own state for the
  toolbar — sample `process_time()` vs wall clock periodically and log/surface a warning
  when idle CPU usage stays near a full core. A spin that the UI can't show is a spin
  nobody reports.

## Immediate commands (`/help`, `/cls`) hang for a long time during a turn / bg-wait — FIXED (2026-07-23)

- **Was:** Typing `/help` mid-turn, or `/cls` while a session was in the
  `bg-wait` state, appeared to do nothing for a long time before the command
  "finally" ran. The command classification/dispatch itself was already
  synchronous and fast (`try_immediate_command` runs before the busy-queue
  check); the delay was in *delivery*. `broadcast` / `send_to` / `rt.broadcast`
  each did `await ws.send_text(...)` **inline on the event loop**, per client.
  During a turn (or while a background task streams output), high-volume
  `status_update` / `panel_update` snapshots flood a client whose socket drains
  slowly (a tablet on a weak link, or just a browser tab busy rendering). TCP
  backpressure then made every awaiting send suspend, the write buffer filled
  with a backlog of stale snapshots, and the response to the immediate command
  (the `/help` modal payload, the `/cls` `clear_screen`) queued *behind* that
  backlog. Worse, when an immediate-command handler awaited its own `send_to`
  behind the congested buffer, the per-connection WebSocket **receive loop**
  blocked too, so even the next command couldn't be read until the buffer
  drained.
- **Fix — per-client outbound channel (`ws_channel.py`):** every socket now gets
  a `ClientChannel` (registered at `ws.accept()`, torn down on disconnect) with
  its own outbound `deque` drained by a dedicated writer task. `broadcast`,
  `send_to`, `rt.broadcast` and `lobby_broadcast` now call `ws_channel.send(ws,
  msg)` — a **non-blocking enqueue** — so no fan-out and no receive loop ever
  waits on a slow client. The writer task owns the only `await ws.send_text`.
  Snapshot message types (`status_update`, `panel_update`, `queue_update`,
  `session_list`) **coalesce in place** while queued (newest content wins,
  position preserved), so a client that has fallen behind never accumulates a
  long backlog of stale snapshots — real ordered content (chat text, tool
  output, `clear_screen`, `history`, the `/help` modal, bells) flows out right
  behind at most one pending snapshot of each type. Shutdown does a best-effort
  `ws_channel.drain_all(1.0)` after broadcasting `server_shutdown` so the
  goodbye frame isn't lost to the async enqueue.
- **Tests:** `tests/test_ws_channel.py` (5 tests) — snapshot coalescing while
  the writer is stalled, non-blocking enqueue under a blocked client, ordered
  content preserved, send-after-close ignored, unregistered-socket fallback.

## Lobby "loading sessions…" slow on first connect after restart — FIXED (2026-07-22)

- **Was:** The first tab to open the lobby after a server restart stalled for
  several seconds on "loading sessions…". Cause: `_recent_disk_sessions` scans
  every Claude config dir's JSONL sessions (head+tail read per file). The
  per-file parse is cached by `(mtime, size)` in `_session_info_cache`, but that
  cache is empty right after a restart, so the first scan pays a full cold read —
  and `_enter_lobby` *awaited* that scan before painting the lobby, so the tab
  showed only the spinner until it finished.
- **Fix (three parts):**
  1. **Startup warm** (`server.lifespan`) — a background `asyncio.to_thread(
     _recent_disk_sessions)` task primes `_session_info_cache` right after the
     server starts accepting connections, so the cache is usually hot before the
     first tab connects.
  2. **Two-phase landing** (`server._enter_lobby` + `_session_list_payload(
     include_recent=False)`) — the lobby is painted immediately with the running
     sessions (in-memory, instant) plus `recent_pending: True`; the full list
     (with the disk-scanned recent sessions) is pushed from a background task
     once the scan finishes. The landing no longer blocks on the disk scan.
  3. **Frontend** (`static/lobby.js` `render`) — while `recent_pending` is set,
     it renders the running list but keeps the "loading sessions…" spinner up
     (instead of flashing an empty "recent" placeholder), then fills recent in
     when the full list arrives. Landing/visibility logic was factored into
     `_finishRenderLanding` so both phases share it.
- **Note:** the LAN/loopback auth bypass (a tablet on the same router hitting the
  public hostname arrives with a private source IP via NAT hairpin, so it skips
  the external password) is **working as intended** — not a bug. Watch out only
  if a reverse proxy is ever put in front: every external client would then look
  like `127.0.0.1` and skip the password (no `X-Forwarded-For` handling).

## Stale "rate limited" status after re-login / mid-turn — FIXED (2026-07-22)

- **Was:** After hitting a rate limit, the user logged out and back in (often to
  a different account), sent a prompt, and the turn streamed output — but the
  status bar stayed on **"rate limited"** for a while before flipping to
  "working". Cause: `state_to_status_dict` gives the rate-limit label precedence
  over `busy`, and the "rejected" state (`rate_limit_status` + a future
  `rate_limit_resets_at`) only cleared when a `RateLimitEvent`/`ResultMessage`
  carrying `status="allowed"` arrived *partway through the turn*. Nothing cleared
  the previous account's stale rejection promptly.
- **Fix (two spots):**
  1. `sdk_bridge.run_turn` — the first `AssistantMessage` of a turn proves the
     API accepted the request, so if `rate_limit_status == "rejected"` it's
     cleared right then (→ `allowed`, `resets_at=None`) and a status refresh is
     broadcast. Status now flips to "working" the instant content streams.
  2. `server._watch_login` — on detected sign-in completion, do a **full**
     rate-limit reset via `state.reset_rate_limit()` (not just the "rejected"
     lockout, but also the per-window `rate_limit_utils` utilisation percentages
     that drive the status bar's usage display). A re-login usually switches to
     a *different* account, so the previous account's usage numbers are stale
     too; fixes the window *after* `/login` + `/connect` but *before* the next
     prompt.
  3. **Sibling propagation** (`server._propagate_login_to_siblings`) — a
     `/login` rewrites the *shared* `<config-dir>/.credentials.json`, so every
     other live session on the same config dir is re-authenticated to the same
     account. On login completion the fix now pushes the refreshed `account`,
     cleared `auth_error`, and a full `reset_rate_limit()` to all sibling
     runtimes sharing that config dir (matched via
     `config_dir_path(...).resolve()`), so re-logging in *one* tab fixes them
     all — the user no longer has to repeat `/login` per session.
- **`reset_rate_limit` vs. stale-only clear:** the earlier
  `_clear_stale_rate_limit` helper only cleared when `rate_limit_status ==
  "rejected"`, so after switching accounts the old account's utilisation
  percentages could linger in the bar. It was replaced by `state.reset_rate_limit`
  (unconditional full wipe) on the account-switch paths. The mid-turn clear (spot
  1) still only clears an active rejection, since live utilisation there still
  describes the current account.

## `/model` (and `/effort`, `/thinking`) silently dropped before the first turn — FIXED (2026-07-22)

- **Was:** On a brand-new session with no turn started yet, `worker_loop` parks
  in its *initial-prompt* wait loop, which only recognised `message` and
  `quit`/`force-quit` events — every other kind was explicitly dropped ("Other
  kinds: drop and wait again"). So `/model <name>` (also `/effort`, `/thinking`,
  `/connect`) issued before the first prompt did **nothing**. The same commands
  worked once parked *between* turns because `_await_next_prompt` handled them.
- **Fix:** factored the idle config-change handling into
  `SDKBridge._apply_idle_config_command(kind, payload)` (sets state, tells the
  user, reconnects so the change takes effect) and called it from **both** idle
  wait points — the initial-prompt loop and `_await_next_prompt` — so a config
  command is applied the same way regardless of which one is parked. Side
  benefit: changing model/effort/thinking while parked between turns now also
  emits a `model → …` / `effort → …` / `thinking → …` confirmation (previously
  silent on that path).

## External-password brute-force protection — FIXED (2026-07-21)

- **Was:** `_ExternalAuthMiddleware` (server.py) had **no** attempt tracking — a
  public-IP attacker could guess the password thousands of times per second with
  no penalty, and password/token checks used plain `==` (timing-attackable).
- **Fix:** a **global** failure throttle in the middleware (deliberately NOT
  per-IP — per-IP would let a botnet get a fresh attempt budget per address).
  First `_FREE_ATTEMPTS` (5) failures are free; past that the hub is locked for
  `_BASE_LOCKOUT * 2**(n-1)` seconds (2 s doubling, capped at `_MAX_LOCKOUT` =
  300 s), during which every external request is refused with `429` +
  `Retry-After` **before** the password is examined. A successful auth clears
  the counter (`_record_success`). All secret comparisons now use
  `hmac.compare_digest`. Tracking is in-process only (a restart forgives).
  - **Accepted trade-off:** a global lockout means an attacker can keep the door
    armed and deny the owner's *remote* access. Mitigated because LAN/loopback
    bypasses the throttle entirely and any single lockout is capped at 5 min.
- **Tests:** `tests/test_external_auth.py` (12 cases) drives the ASGI middleware
  directly — LAN bypass, correct/incorrect password paths, lockout arming,
  global (cross-IP) lockout, counter reset on success, growing window, cookie auth.

## Oversized WebSocket `history` frame (>1 MB)

- **What:** On attach, the server sends the whole session scrollback as a single
  `history` WebSocket message. For long-lived sessions this frame can exceed
  1 MiB. The Python `websockets` client rejects it with close code 1009
  ("message too big", default `max_size=1048576`); browsers have higher/other
  limits but a large frame still means a slow, memory-heavy attach and a
  needless re-send on every reconnect.
- **Where:** `_send_initial_state()` in `server.py` builds and sends the
  `history` payload; `render_session_history()` in `session.py` produces it.
- **Repro:** attach a WS client with default limits to a session that has a very
  large scrollback (e.g. the default runtime after a long conversation) — the
  socket closes with 1009 before the app can render.
- **Proper fix:** cap/trim the initial history to a sane tail (it already has a
  `max_history` arg) *and/or* chunk the history across multiple frames so no
  single frame is huge. Also consider that clicking the already-viewed session
  in the lobby used to trigger a full reconnect + history re-send (fixed
  2026-07-18: lobby now just closes the overlay for the current session).

**Settled by later work (noted 2026-12-21):** history is capped at 2,000
records (`render_session_history`'s `max_history`) and sent as the last 200
first, then the rest above them (`HISTORY_FIRST_SLICE`,
`history_prepend`); a tool's result or input longer than 1,000 characters
stays on the hub until its block is opened (`RESULT_SENT_CHARS`, design.md
"A tool's output is read when its block is opened"); and a tab that
reconnects resumes rather than being sent the history again. A frame can
still pass 1 MiB on a session of long replies, which only a client with
the `websockets` library's default limit refuses; the page is not one.

## `/login` reports "already signed in" for a fully-expired OAuth session — FIXED 2026-07-21

- **What:** `auth.is_logged_in()` fast-paths on `_has_credentials_file()`, which
  only checks that an `accessToken` string exists in `<config-dir>/.credentials.json`
  — not that the session can still authenticate. When *both* the access token and
  the refresh token have expired (the CLI fails with "OAuth session expired and
  could not be refreshed"), the file still contains a token, so `/login` replied
  "Already signed in … Use /logout to switch accounts" while every turn 401s
  (`authentication_error: Invalid authentication credentials`). The user was stuck:
  the app insisted they were signed in, but nothing worked. Note `claude auth
  status` was *also* unreliable here — it reported `loggedIn: true` for the dead
  session — so it can't be the sole authority.
- **Where:** `auth.py` (`is_logged_in`), `_cmd_login()` in `commands.py`.
- **Fix:** use the authoritative signal — the API's own auth failures.
  `state.auth_error` (sticky bool, added to the `State` dataclass) is set from two
  places in `sdk_bridge.py`: (1) per-turn, when a ResultMessage carries
  `err_code == "401"` (`detect_api_error`); and (2) at *connect* time, when the CLI
  prints an auth failure to stderr — `_on_sdk_stderr` matches `_AUTH_FAIL_RE`
  ("OAuth session expired", "could not be refreshed", "Failed to authenticate",
  "Invalid authentication credentials", "authentication_error"). It's cleared on a
  successful `connect()` and on the next clean turn. `_cmd_login()` treats
  `state.auth_error` (or an explicit `/login force`) as "must re-authenticate" and
  launches the OAuth flow instead of stonewalling; the "already signed in" message
  points at `/login force`. Connect-failure messages now say "run /login to
  re-authenticate", and the connect give-up loop wakes on a `/connect` event (not
  just a user message) so re-auth → `/connect` restarts the SDK cleanly.
- **Follow-up 1 — codeless "Not logged in" banner + false-positive fix (2026-07-21):**
  the CLI can also refuse a turn with a *codeless* banner ("Not logged in · Please
  run /login") emitted as the turn's assistant text while still closing the turn
  `subtype="success"`. `detect_api_error` only matches `API Error: <code>`, so this
  slipped through and the ResultMessage `else` branch actively *cleared*
  `state.auth_error` — `/login` kept saying "already signed in".
  **First attempt (buggy):** matched "Not logged in" / "Please run /login" as a
  *loose substring* of the assistant/result text. That backfired immediately: in a
  debugging conversation *about* the auth code, the model's own response contains
  those phrases (and "API Error: 401"), so a perfectly good turn was flagged
  `auth_error=True` and the status showed "not authed".
  **Proper fix:** the CLI's error/refusal banners are always the *leading* content
  of the turn output, whereas the model quoting them never *begins* its whole
  response with them. So detection is now **anchored to the start** of the stripped
  turn output: `detect_api_error` uses `_API_ERROR_RE.match(text.lstrip())` (not
  `.search`), and a dedicated anchored `_AUTH_BANNER_RE` (`.match`) catches the
  codeless banner. `_AUTH_FAIL_RE` stays a loose match but is used **only for
  stderr** (the CLI subprocess's output, never model prose). Regression test:
  `tests/test_api_error_detect.py` (real banners detected; quoted-mid-prose not).
- **Follow-up 2 — auth checks were account-blind (2026-07-21):** every `auth.py`
  helper (`is_logged_in`, `account_email`, `auth_status`, `launch_login`) operated
  on the *process* `CLAUDE_CONFIG_DIR`, so `/login`/`/logout` for a cross-account
  hub runtime checked and re-authed the wrong account. Fix: all four now take an
  optional `config_dir` and run the CLI subprocess with `CLAUDE_CONFIG_DIR` pinned
  to it (new `_auth_env()` helper); `_cmd_login`/`_cmd_logout` pass the runtime's
  `config.config_dir`. Startup `_ensure_logged_in()` still uses the pinned env
  default (correct for the default account).

## Frontend gives up reconnecting and can't recover without a page reload — FIXED 2026-07-21

- **What:** After the browser↔server WebSocket dropped (e.g. server restart), the
  frontend auto-reconnected for up to `MAX_RECONNECT_ATTEMPTS` (20, ~8 min with
  backoff), then latched `_serverShutdown = true` and stopped trying. In that
  latched state the tab was permanently dead: typed prompts hit `send()` → socket
  not open → "Not connected to server" and were **dropped** (not queued); `/connect`
  also failed because it was a command sent *over* the dead socket. Only a manual
  page reload recovered. A slow restart (e.g. while re-logging in) easily exceeded
  the 8-min budget, stranding the tab even though the server was back up.
- **Fix (static/app.js, static/commands.js):** added `App.reconnect()` which clears
  the `_serverShutdown`/attempt latch and rebuilds the socket client-side (or, if the
  socket is alive, forwards `/connect` as a server-side SDK reconnect). `/connect`
  /`/reconnect` are now intercepted in `commands.js` `_send()` and routed through it,
  so they work with a dead socket. Prompts typed while disconnected are queued in
  `_pendingSends` and flushed on the next `ws.onopen` (`_flushPending`). The
  give-up message now tells the user to type `/connect`.
- **Possible further improvement:** surface a visible "Reconnect" button in the
  "server stopped" status instead of relying on the `/connect` command.

## `/history` & `/export` report "not found on disk" for a cross-account session — FIXED 2026-07-21

- **What:** In the multi-session hub each `SessionRuntime` may run under a
  *different* Claude account (its own `config.config_dir` / `CLAUDE_CONFIG_DIR`),
  and its session JSONL lives under *that* account's `projects/` tree. But
  `_cmd_history` and `_cmd_export` called `find_session_dir(sid)` with **no**
  `config_dir`, so the lookup fell back to the hub process's own env account and
  searched the wrong tree. For a session belonging to another account (e.g.
  `5cd4115d` under `.claude-account-b/...forward-raytracer/`) the file was never
  found and the command replied "Session 5cd4115d not found on disk."
- **Where:** `_cmd_history`, `_cmd_export` in `commands.py`; also the
  `find_session_dir` calls in `server.py` (`_reconfigure`, the launch/attach
  endpoint, and the startup `--resume` resolve).
- **Fix:** pass the runtime's `config.config_dir` to `find_session_dir(sid, ...)`
  everywhere. `_cmd_history`/`_cmd_export` use `getattr(config, "config_dir", None)`;
  the server.py call sites use `config.config_dir` (the title reads there already
  did). `find_session_dir(session_id, config_dir)` → `claude_projects_dir` scopes
  the scan to the correct account tree.
