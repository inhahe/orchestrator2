# orchestrator2

A web-based orchestrator for the Claude Agent SDK. Wraps Claude Code's agentic capabilities in a multi-file async Python server with a browser UI featuring live status, tool panels, side-by-side diffs, background task tracking, and a fully configurable color theme system.

## How to Set Up & Use This

**1. Prerequisites**

- **Python 3.11+, installed on an SSD.** orchestrator2 launches much more quickly when Python is on an SSD, and is intolerably slow when Python is on a spinning hard disk: startup imports thousands of small library files, and from an HDD every one of them pays a seek. Measured with the same Python 3.14 on both drives, `import server` took about 12 s cold (3 s warm) from a 7200 rpm HDD and 0.8 s from an NVMe SSD. What counts is where the interpreter *and its site-packages* live, not where orchestrator2 or your project is. The Agent SDK's bundled ~220 MB `claude.exe` sits in site-packages too, and is read every time a session starts. If you have Python on both kinds of drive, launch orchestrator2 with the one on the SSD. (Details: `resolved-issues.md`, "Launching was slow because the interpreter lived on a hard disk".)
- **Claude Code CLI** — install it from <https://claude.com/claude-code> (the `claude` command must be on your `PATH`). orchestrator2 drives the same CLI the Claude Code app uses, and shares its session store and login.

**2. Install dependencies**

```bash
pip install -r requirements.txt
```

After pulling a newer orchestrator2, run it again. The agent-comms package
comes from a git tag, and pip keeps an installed one however old it is: when
the one installed is too old, orchestrator2 says so at start, with the command
that upgrades it.

**3. Sign in to your Claude account**

You need to be logged in to Claude. orchestrator2 checks this automatically on startup and, if you're not signed in, opens the normal Claude login window for you. You can also do it yourself any time:

```bash
claude auth login          # from a terminal, or
/login                     # from inside orchestrator2 (then /connect)
```

To pay per token with an Anthropic API key instead of a Claude subscription, for one session or for every session on an account, see [Using an Anthropic API key](#using-an-anthropic-api-key).

**4. Run it**

From the project directory you want Claude to work in:

```bash
python server.py --cwd . --open
```

- `--cwd .` — the working directory Claude operates in: the one you are in. Leaving `--cwd` out does the same. A session opened with `--resume` runs in its own directory either way. Don't write `--cwd "%cd%"`: at the root of a drive that is `"C:\"`, whose backslash escapes the closing quote and swallows the arguments after it (orchestrator2 refuses a path with a quote in it, on Windows, for `--cwd`, `--config-dir`, `--log-file` and `--cli-path`).
- `--open` — open the browser automatically. Otherwise browse to the printed URL (default `http://localhost:8420`; if 8420 is busy, see *When the port is busy*, below). A launch that joins a hub that is already running prints its session's own address (`http://localhost:8420/?rid=s12`), and opens it only with `--open`.

The server starts serving and the browser opens **immediately**; the status bar shows **`connecting…`** while the Claude SDK finishes loading in the background, then flips to `idle` when it's ready to take your first message.

**5. Use it**

- Type a message and press **Enter** to send (**Shift+Enter** for a newline).
- Type while Claude is busy to **queue** follow-up prompts (they run in order).
- The **status bar** (above the input) shows state, **config dir**, account, session, **agent** (the name other Claude sessions address this one by — what their `ListAgents` shows — read from the session's CLI; hover it for the session's name in the orchestrator2 agent registry, or a note that it isn't in that registry and so gets no halts), **working directory (full path)**, turns, model, effort, context usage, and rate limits. A **`loop`** field appears with a live countdown (`h:mm:ss`, the clock "working" and "bg wait" count up in) whenever a self-paced wakeup is scheduled — and says so if it has been deferred because a turn was running — and is hidden the rest of the time. See `/loop`.
- The **browser tab's icon** is a dot in the colour of the state the status bar shows, so you can read a session from the tab strip: **red** for an error, or a connection that has given up or a server that shut down; **yellow** for compacting, or not connected (connecting, or disconnected and reconnecting); **green** for working; **purple** for waiting on background tasks; **grey** for idle, but purple while background tasks run, a loop is scheduled, or the session waits to resume after a usage limit. So a turn with background tasks running is green, and compacting during bg-wait is yellow. A tab showing the session list has the app's own icon.
- The **sidebar panels** show active tools, background tasks, the pending queue, and the current plan/todos. On a phone they live behind the **⚙ Panels** button in the status bar (tap outside to close); it shows a count when prompts are queued.
- **Slash commands** start with `/` — type `/help` for the full list. Common ones: `/status`, `/usage` (how much of your plan's 5-hour and weekly limits is used, and when they reset), `/cwd <path>` (switch project), `/model`, `/effort`, `/resume`, `/rename`, `/move` (move this session to another account and/or another project directory), `/login`, `/clear`, `/interrupt`.

Sessions are stored the same way Claude Code stores them — under `<config-dir>/projects/<cwd>/` — so a conversation is interchangeable with `claude --continue` / `claude --resume` **as long as both use the same `CLAUDE_CONFIG_DIR`** (account). See [Choosing a Claude account](#choosing-a-claude-account).

## Quick Start

```bash
pip install -r requirements.txt
python server.py --cwd . --open
```

## Running Multiple Sessions (central hub)

The server is a **central hub**: the first launch starts it on port 8420, and
every later launch from another directory *joins that hub* as a new session
rather than starting a second server. The launch opens a browser tab attached
to its own session, and all tabs viewing the same session stay in live sync.
A launch takes its port before anything else: when it can, no hub is running
there, so it starts one at once, holding the port from that moment; only a
port already held is asked whether a hub of yours is on it.

```
C:\project-a> orch
orchestrator2 starting on http://localhost:8420

C:\project-b> orch
Joined running orchestrator2 hub on port 8420 (session s2).
```

Click **☰ Sessions** in the status bar to open the **lobby** — a browser for
every session on the hub. It lists the sessions running live (with their
working directory, viewer count and a dot in the colours of the tab's icon: green working, purple waiting on background tasks, a scheduled loop or a resume after a usage limit, yellow connecting or compacting, red for an error, grey idle; hover it for the state) plus recent on-disk sessions
you can reopen, and has a **New session** button (optionally pointed at a
different working directory). Picking a running session attaches this tab to
it; opening a recent one spins up a fresh live session for it. The lobby
overlay closes as soon as the session loads; the tab stays attached to
whatever it's viewing. Recent on-disk sessions are scanned across **every**
Claude account on the machine (each is tagged with its account), so a session
started under a different `CLAUDE_CONFIG_DIR` still shows up and reopens under
the right account.

A session running in **another orchestrator2 window** (the hub reuses one
server per account/port, so a machine driving several accounts has several)
is listed as running too, on a dashed card tagged `other window :<port>`. This
window can't drive or close it, so it has no **×**; clicking it offers to go to
the window that does. Its dot and viewer count come from *that* hub —
orchestrator2 asks it directly — so a session working away in another window
looks busy here. When the owning hub can't be asked (it didn't answer, or the
session is held by a bare `claude --resume` in a terminal, which has no API),
the dot becomes a **hollow ring** meaning *unknown* rather than claiming the
session is idle; hover it for which of the two it is. A session held by a
`claude` in a terminal is listed the same way. Launching such a session from a
terminal sends you to the window that has it, printing its address and, with
`--open`, opening it; one held by a `claude` in a terminal says which process,
and the launch stops.

On a desktop browser each session gets its **own tab** — picking one focuses
that tab, or opens a new one. On **mobile** (where a page can't raise another
tab to the foreground) the lobby instead switches the *current* tab to the
session you picked, updating the address bar to `?rid=<rid>` so a refresh
returns to the same session.

Session names in the lobby (and the **☰ Sessions** control itself) are real
links, so the browser's own **open in new tab** works on them — long-press on
a phone, ctrl/cmd or middle-click on a desktop. That is how you get more than
one orchestrator2 tab on mobile, where a page cannot raise or focus another
tab itself. A plain tap keeps the in-place behaviour described above.

If the hub has been running long enough that its own source has changed on disk
since it started, the lobby says so in a band above the session lists — **"This
hub is running older code"** — naming the changed files and how long it has been
up. Python is loaded once at import, so a long-lived server keeps executing the
version it started with; restart to pick changes up. Only `.py` files count: JS
and CSS are re-read per request, so those just need a browser refresh.

The lobby header also has **⟳ Restart server** and **⏛ Shut down server**
buttons. Restart spawns a fresh server process (picking up code changes) that
resumes the primary session and reloads your tab once it's serving; the
replacement gets its **own console window** so the `claude` subprocess draws
into it (no stray window) and any startup failure is visible rather than
silent.

**A restart never changes the port**, so a phone or laptop reaching the hub
from outside (through your router's port forward, or over Tailscale) finds it
again where it was. The old server goes on serving while the new one starts
and hands it the port only once it is ready; the new
one starts its sessions once the old one has stopped theirs. Meanwhile
**every lobby says a restart is under way** -- in a band above the session
lists, "Starting the new server… this one serves until it is ready.", with
the time it began -- and its Restart button waits, in every tab and on every
device: a second restart would be refused. **Every session tab says so too**,
on a line above its status bar: "Restarting the server… a turn started now
may be cut off when the new one takes over." -- a turn still running when
the new server takes over is cut off. If the new
server fails to start (it has two minutes) -- an error in its code, say,
even in the part that runs the sessions -- can't take the port, or doesn't
prove it is serving it within 20 seconds of being handed it, the restart is
**called off**: the new server is
stopped, the old one goes on serving the same port, and **every lobby says
why** in that band ("Restart called off: the new server could not start: …
This server goes on serving port 8420."), as does the log -- not only the
tab that asked, but every other tab, and any lobby opened later, until
someone clicks **Dismiss**, which clears it in all of them. Every session
tab says why on that line above its status bar for a minute (or until the
Dismiss), and that the whole notice is in ☰ Sessions. Should the old server
fail to accept on its port again once the restart is called off -- its open
tabs keep working, but nothing new reaches it: no new tab loads, and not
even its own Shut down server or Restart button gets through -- the notice
says to stop it from outside the browser (Ctrl+C in its console, or end its
process, whose pid it gives) and start it again, and every session tab
keeps saying so until the Dismiss. The next restart
replaces it; the server keeps it in memory, so shutting it down forgets it.
It is called off too
if what the new server was started to take over changed while it started
-- the old server's own session (a new conversation's first prompt, say,
or `/clear`), the name it goes by, or a session's API key: restart again.
**Shut down server** (or Ctrl+C, or the auto-shutdown) while a restart is
under way stops the new server too. A restart into code from before
2026-12-18 (a commit checked out to bisect, say) is called off at once, as
that code cannot take the port over: shut the server down and launch it
instead. If the tab that asked loses the
restart's answer -- its connection drops, or a proxy stops waiting -- the
notice bar says it cannot tell how the restart went: if the new server
takes over, the tab reloads onto it, and if the restart is called off, the
band says why. Once a restart goes through, the new server's lobbies say
"Restarted: this is the new server." for a minute. (A server from before
2026-12-18 says none of this: only the tab that asked hears how its restart
went, in its notice bar.)

A launch only reuses a hub with the **same account** (`CLAUDE_CONFIG_DIR`) on
the same port. Notes:

- **`--standalone`** forces a separate, independent server instead of joining
  the hub (on 8420; if that is busy, see *When the port is busy*, below).
- If port 8420 is occupied by something that *isn't* an orchestrator2 hub for
  this account, the launch starts its own server on a free port -- or refuses
  to start, when moving would strand whoever reaches the hub by its port (see
  *When the port is busy*, below).
  A hub must prove it is yours before a launch sends it anything; one that
  answers like a hub but can't -- a hub started by an older orchestrator2, or
  another user's program -- stops the launch with a message saying so (see
  *The local token*, below).
- A session with zero viewers is torn down after `--session-idle-timeout`
  seconds (default 300; `0` disables); the hub itself keeps running. Two things
  it will **not** do:
  - **Tear down a session that is working.** A turn still running (or a
    background task still going) defers the teardown until it finishes — you
    close the tab *because* it keeps working.
  - **Start the clock when the last viewer was a phone or tablet, or a
    background tab the browser put to sleep.** Phones suspend their browser a
    minute or two after the screen locks, well inside the 5-minute default,
    and Chrome discards background tabs to save memory. Either way the
    ordinary clock would reap a session its viewer is still using. So these
    use `--mobile-idle-timeout`, which defaults to **0 (never)**; set a
    positive value to reap them too.
    
    A tab counts as asleep whenever its connection ends without the tab
    saying it is leaving. Closing, reloading or navigating a tab away says
    so, and starts the ordinary clock. Chrome freezing or discarding it, the
    computer sleeping, or the network dropping does not, so the session
    stays, even if the tab was in front. The one thing that looks the same
    as sleep: a tab you close while Chrome has it frozen, or one that
    crashes. Its session stays until you close it from the lobby. (Tabs
    loaded before this change don't say when they leave, and are judged the
    old way until they reload. An iPad is treated as a desktop, since iPadOS
    Safari reports a desktop User-Agent.)

### When the port is busy

A launch that finds its port held by something other than a hub of yours
(waiting up to half a minute for one that is still starting there, or that
never answered its request -- stopped or restarting as it asked -- and
joining it; or for the port to be let go, by a hub still shutting down,
say, and taking it) either moves to a free port or refuses to start:

- **It refuses** when whoever reaches the hub by its port would be stranded
  on another: with **external access on** (a phone or laptop outside comes in
  through your router's port forward and the firewall's exception, both for
  this port, and could neither see nor reach a hub elsewhere), with
  **`--trust-tailscale`** (the tailnet's devices come to this port), or when you
  gave **`--port`** yourself (that is where you asked the hub to be). It exits
  with an error naming what holds the port:

  ```
  Port 8420 is busy, held by node.exe (pid 1234), and no hub of yours there
  could be joined, so orchestrator2 does not start: external access is on,
  and whoever reaches this hub from outside -- through a router's port forward
  and the firewall's exception -- comes to port 8420, and could neither see
  nor reach a hub on another. Free the port and launch again, or give another
  with --port (and move the port forward and the firewall's exception to it).
  ```

  Where the system won't say which process it is (another user's, on Linux),
  it says "another user's program". Where no program listens on the port at
  all -- the system keeps it for itself (a port below 1024 on Linux, or one in
  a range Windows reserved: `netsh interface ipv4 show excludedportrange
  protocol=tcp` lists them) -- it says that no program could be found
  listening on it, and to give another port. Where it is a hub of yours that could
  not open the session (it says why first), it says so, and to launch again
  once it can. A `--detach` launch refuses the same way,
  in its own terminal, before starting anything.
- **It moves** otherwise -- a plain launch on this machine, which opens the
  browser wherever its hub is -- to a port the system picks, and says so,
  with what held its port. It remembers where it went, so a later launch
  that finds the port still busy joins that hub rather than start another.

A hub of yours that took the launch's session and did not answer within a
minute (busy, say) may still open it: the launch then stops and says so,
rather than ask again or start a server of its own, either of which could
open the session -- and send its `--initial-prompt` -- twice. Look for it in
that hub's lobby before launching again.

`--port 0` asks for any free port, chosen by the system: no port is busy then,
and no hub is looked for on it. ⟳ Restart never moves a hub to another port:
the new server serves the same one, or the restart is called off and the old
server goes on (see the lobby's buttons, above).

### A second hub, with several sessions in it

The **port is the hub's identity** — a launch looks for a hub on `--port` and
joins it if there is one. So starting a second hub and filling it needs no
special mechanism, just a port of its own:

```bash
python server.py --standalone --port 8421 --cwd D:\projA   # new hub on 8421
python server.py --port 8421 --cwd D:\projB                # joins that hub
python server.py --port 8421 --cwd D:\projC                # …and again
```

The original hub on 8420 is untouched throughout. Without `--port 8421` the
second and third launches would join **8420** instead, which is the default and
usually what you want.

Simpler, if you're already looking at the new hub in a browser: its lobby's
**+ New session** button (with a working directory) adds a session to *that*
hub — same result, no command line.

### Session safety

A Claude session is a single conversation file plus a single working tree. Two
agents driving one session at the same time is silent corruption: they append
interleaved turns to the same JSONL, edit the same files without seeing each
other's changes, and commit over each other. Three mechanisms keep that from
happening.

**Killed servers no longer leave `claude.exe` behind.** Windows has no automatic
process-tree teardown — killing a parent orphans its children — so a server that
was closed with Task Manager, `taskkill /F`, or a crash used to leave its
`claude` subprocess alive and still resumed on its session. One such orphan
survived four days and 4.4 CPU-hours, committing into a repo, while a newly
started server resumed the same session on top of it. The server now puts itself
in a Windows **Job Object** with `KILL_ON_JOB_CLOSE`, so the kernel reaps every
child the moment the server process dies — no shutdown code has to run, which is
the whole point. (The ⟳ Restart replacement server is spawned with
`CREATE_BREAKAWAY_FROM_JOB` so it deliberately outlives the process that started
it.)

**Resuming a session someone else is already running is refused.** Before
connecting, the server looks for a `claude` process *outside its own tree*
that holds the same session: the session it advertises to its peers, or else
the `--resume` on its command line. That covers another orchestrator2 window,
a `claude` in a terminal, and an orphan. If it finds one, the session doesn't
start; you get an error naming the offending PID, when it started, and the exact
`taskkill` command to clear it. The check only ever blocks on a positive match —
if the process scan fails for any reason it lets the session through. Pass
`--allow-duplicate-session` to override it, accepting that both agents will be
writing to the same session file and the same files on disk. (Until 2026-10-09
the check read only `--resume <id>`, while the SDK passes `--resume=<id>`, so it
never saw a session another hub had opened, and the lobby listed such a
session as *recent*.)

**Ending a session ends everything it started.** Closing a session (its **×**,
the idle timeout, `/move`, `/clear`) stops its `claude` process and every
process that process started: its MCP servers, and its background work, such as
builds and test runs. The same happens when the session's `claude` is replaced,
by `/connect`, `/model`, a memory recycle or a crash recovery. Each session's
`claude` runs in a Windows job of its own, so nothing it starts can slip out.
Before this, a program a background task started with `&` from Git Bash could
lose its place in the process tree. Git Bash also lets such programs leave the
server's job, so they outlived the session and even the server. A QEMU
boot-test ran on after its session was closed. MCP servers you reach over
HTTP/SSE aren't child processes and are never affected.

### Accessing the hub from other devices (LAN)

The server binds `0.0.0.0`, so it's reachable from other machines on your
network at `http://<host-ip>:8420` (find `<host-ip>` with `ipconfig`). Every
tab — local or remote — lands on the same hub and can browse the lobby, so a
laptop or phone on the same Wi-Fi can watch or drive any session live.

Windows Firewall blocks the inbound port by default. To allow it, run once in
an **elevated** PowerShell/Command Prompt:

```powershell
netsh advfirewall firewall add rule name="orchestrator2" ^
  dir=in action=allow protocol=TCP localport=8420
```

Remove it later with:

```powershell
netsh advfirewall firewall delete rule name="orchestrator2"
```

Use `localport=<port>` to match a non-default `--port`.

**Authentication.** Connections from LAN/loopback addresses (`10.x`, `172.16–31.x`,
`192.168.x`, `127.x`, IPv6 link-local) pass through with no credentials — the
LAN workflow stays frictionless — and so, with `--trust-tailscale`, do
connections over your tailnet (below). Connections from any other address
require a password, entered in the browser's sign-in prompt (leave the username
blank; only the password is checked). So does a request that came through a
reverse proxy or tunnel, whatever address it comes from, and `--lan-trust` can
narrow which addresses pass at all (see *Proxies, tunnels and `--lan-trust`*,
below).

**Other websites can't use your hub through your browser.** A page on
another site, open in a browser on this machine or your LAN, could otherwise
reach the hub at `localhost` or its LAN address and drive your sessions with
no password at all. The hub refuses any connection, or any request that
changes something, that a browser says another site's page made (the
browser's `Sec-Fetch-Site` header, or an `Origin` that isn't the hub's own
address), and won't be shown inside another site's page. A link from another
site — a chat message, another app — still opens the hub's page, but if its
address asks the page to open or switch a session (`?new=`, `?open=`, `?cwd=`,
`?resume=`), the hub drops that and opens the session list instead, where the
browser says the link came from another site. Where it doesn't -- over plain
HTTP to a LAN or tailnet address, the phone's usual way in -- **nothing an
address asks is done before you say so**:

- `?cwd=<dir>` and `?resume=<session>` open a page saying that the hub's own
  session would be switched, and to what, with a **Switch** button.
- `?open=` and `?new=` first ask *"This page's address asks the hub to open
  the session ... Do it?"*, unless the link was the lobby's own (its links
  carry a token the hub gives it) or the session is already running, which
  only shows it.

Nothing the hub opens by itself asks: the lobby's links, a launch joining the
hub, `--open`, `--detach`, ⟳ Restart.

**Names the hub answers to.** A web site can make a name of its own point at
your machine (*DNS rebinding*), and its page then talks to the hub as though
it were the hub's own. So the hub answers only requests sent to a name it
knows is its own: `localhost`, any IP address, this machine's name (with
`.local`, and its full name, with your network's suffix: `mypc.lan`, say),
and its Tailscale name (`mypc.<tailnet>.ts.net`, and `mypc`), which it asks
the `tailscale` command for when Tailscale is installed. A page or connection
sent to any other name is refused, with a message saying how to allow it. If
you reach the hub by another name -- a reverse proxy's domain, a dynamic-DNS
name, a name your router gives the PC that isn't its full name -- add it with
`--allowed-host NAME` (once per name) or `ORCH2_ALLOWED_HOSTS=name1,name2`.
Under `--lan-trust loopback` or `off` the hub does not take the full name
your network's DNS gives the machine (`mypc.lan`), as that network may be
one you don't trust: add it with `--allowed-host` if you use it. A name the
machine takes later (Tailscale started after the hub) is let in on a reload
half a minute after its first use; while the hub is still looking its names
up, a page waits a moment and tries again by itself. The port doesn't
matter: `ssh -L 9001:localhost:8420` reaches it as `localhost:9001`. An
international name may be given as it is written (`bücher.example`) or in
its `xn--` form; written, it needs the `idna` package, which the hub's
requirements bring.

**External access is off by default, and there is no built-in password.** To
reach the hub from outside the LAN you must set *both* the switch and a
password. Keep the password in a file only you can read, and name it:

```
--external-access on --external-password-file "<path to the file>"
```

or, as environment variables (handy from a launcher script):

```
ORCH2_EXTERNAL_ACCESS=on
ORCH2_EXTERNAL_PASSWORD_FILE=<path to the file>
```

The file holds the password and nothing else, as UTF-8 text; the newline
after it doesn't count. Write it with an editor rather than an `echo` in a
shell, which keeps the command in its history. On Windows, put it in your
user folder (`C:\Users\<you>`), which other users of the machine can't read; a
folder on a shared drive or inside the project may be readable by everyone.
On Linux or macOS, `chmod 600` it: the hub warns at startup if others can read
or change it. The file is read when the hub starts, and again by ⟳ Restart,
so after changing the password in it, restart the hub. Keep the file there: a
⟳ Restart that would find no password in it is refused, rather than leave a
hub that turns everyone outside away, you included.

You can also give the password itself, `--external-password "<password>"` or
`ORCH2_EXTERNAL_PASSWORD=<password>`, but a command line can be read by every
program running on the machine. A flag wins over the variables. Giving both
flags is an error; setting both variables, with no flag to settle it, takes
neither and refuses outside clients, saying so, as one of them is surely left
over. The hub
takes both variables out of its environment as it starts, `ORCH2_EXTERNAL_ACCESS`,
`ORCH2_TRUST_TAILSCALE` and `ORCH2_LAN_TRUST` with them, so nothing it runs inherits them: not
Claude, not the commands Claude runs, not an MCP server, not another hub one of
them starts. However it was given, `--detach` and ⟳ Restart pass the
password to the hub they start without putting it on that hub's command line.
A `--detach` launch says in its own window why outside clients will be
refused, if they will be, or that they connect unencrypted.

Setting only one keeps external access **disabled**: turning it on without a
password is refused with a warning (in the startup log, in `/status`, and in
the page served to the refused client) rather than left open. So is a password
file that is missing, can't be read, is empty, holds more than one line, or
holds characters no browser can send (a file saved as UTF-16 without its
byte-order mark reads that way), and the warning says which. A blank or whitespace-only password does not count as
one. `/status` always reports the current state and how to change it.

**The connection is not encrypted.** The hub serves plain HTTP, not HTTPS.
Reached from outside your network, the password you type, and everything on
the page after it (your sessions, their prompts and output, and the sign-in
cookie, which lets whoever copies it in until you sign everyone out), cross
the internet as plain text that anyone along the way can read: a public
Wi-Fi, a router, an internet provider. The hub says so in its startup log
whenever external access is on. So rather than forwarding the port on your
router and connecting to it directly:

- **Use a VPN** such as [Tailscale](https://tailscale.com) or
  [WireGuard](https://www.wireguard.com). Your phone or laptop then reaches
  the hub through an encrypted tunnel, and nothing outside your own devices
  can reach it at all. With a VPN you can remove the port forward
  altogether. See [Reaching the hub from your phone with
  Tailscale](#reaching-the-hub-from-your-phone-with-tailscale).
- **A reverse proxy or tunnel that adds HTTPS** (Caddy, nginx, Cloudflare
  Tunnel, ngrok) encrypts the connection, but check how it reaches the hub:
  see the next paragraph.

**Proxies, tunnels and `--lan-trust`.** A proxy passes its visitors on from
its own address: `127.0.0.1` when it runs on the hub's machine, a LAN
address when it runs on another. Most proxies add a header saying whom they
passed on (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`, `Via`,
`CF-Connecting-IP`, `True-Client-IP` and the like), and the hub takes any
request carrying one for an outside one: it asks for the password, whatever
address the request comes from. A proxy that serves your LAN devices
therefore makes them sign in too, once each, as they stay signed in.

A proxy that adds **none** of those headers can't be told from a browser:
every visitor it passes on looks like the proxy itself, at `127.0.0.1` or a
LAN address, and is let in **without the password**. The best fix is to make
it say whom it passes on; for nginx, add
`proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`. Make it pass on
the address the browser asked for, too (nginx:
`proxy_set_header Host $host;`): without it, the page's connections look like
another site's and are refused (the page says so). Where you can't, tell the
hub which addresses to trust with `--lan-trust` (or `ORCH2_LAN_TRUST`):

| Your setup | Use |
|---|---|
| Nothing between your devices and the hub, or proxies that send `X-Forwarded-For` | `--lan-trust on`, the default: the LAN and this machine need no password |
| A proxy on **another** machine of your LAN that sends no such header; a Tailscale *subnet router* (on a NAS or router) that relays devices with its own LAN address; a LAN you don't trust (a shared flat, a dorm, a café) | `--lan-trust loopback`: only this machine needs no password; your LAN devices sign in once each |
| A proxy or tunnel on **this** machine that sends no such header: nginx's default, `tailscale serve` or `funnel` in TCP mode, an SSH tunnel that publishes the port elsewhere (`ssh -R`) | `--lan-trust off`: no address passes without the password, this machine included |

Under `--lan-trust off`, every browser signs in with the password, this
machine's too (once, as it stays signed in), so external access must be on
with a password; the hub warns at startup if it isn't, as it would then let
no browser in. The hub's own launches on this machine (a `python server.py`
that joins the running hub, another hub asking which sessions it runs) prove
they are yours with the local token (below). A script of your own that calls
the hub's HTTP API gives the password (`curl -u :<password> ...`).
`--detach` and ⟳ Restart keep the setting.

**The local token, and another user's program on the port.** Every hub keeps
a token in `~/.claude/orchestrator2/local-token`, readable by your user alone
(on Windows it is in your profile folder, which other users can't read). A
launch that joins a hub, and a hub asking another which sessions it runs,
first asks the hub to prove it holds the same token, and sends it nothing
until it does -- not the launch's `ANTHROPIC_API_KEY`, nor its
`--initial-prompt` -- and then only on the connection the hub proved itself
on, so a hub that exits in between, its port taken by another program,
leaves that program nothing. So on a machine other people use, a program of theirs
that took port 8420 gets nothing from your launches: if it answers like a
hub, the launch stops and says so; if it doesn't, the launch starts a hub of
its own on a free port. A hub started by an older orchestrator2 can't prove
anything either: **restart it** (⟳ Restart server, in its lobby) before
launching into it with this version. Delete the file and restart the hub to
make a new one. The hub also binds its port for its own use alone, on
`127.0.0.1` and on IPv6's `[::1]`, which a browser opening `localhost` tries
first, so no other program can listen there beside it; if one already does
when the hub starts, the hub warns you to open `http://127.0.0.1:8420`
instead. Whenever it holds no `[::1]` of its own, it opens the browser at
`127.0.0.1` itself, as does every launch that
opens one at it: a launch that joins it, and a `--detach` one. A `--detach`
launch, too, opens the browser only once the hub it started has proved it
is that one. It binds the port itself and hands it to that hub, which
serves it, so no other program can take the port in between; if the port
is busy, it waits for a hub of yours coming up there and joins it, as any
launch does, or else takes a free port, saying which and why -- or refuses to
start, as any launch does when moving would strand whoever reaches the hub by
its port (*When the port is busy*). ⟳ Restart hands the port to the new hub without ever letting
it go, so no program can take it in between, and leaves only once the new
hub has proved it is the one serving there; the one moment another program
can be on the port first is before a hub's very first start. (Should the
sockets ever fail to be handed over, the restart is called off and the old
hub serves on.) (The hub's own requests
to a hub on this machine never go through a proxy your system or
environment names.)

`--trust-tailscale` applies whatever `--lan-trust` says: a connection over
your tailnet is no proxied one. uvicorn, which serves the hub, takes the
visitor's address from `X-Forwarded-For` only when the proxy runs on this
machine (`127.0.0.1`), or on an address you name in the `FORWARDED_ALLOW_IPS`
environment variable; that address then shows in the hub's log. Never set it
to `*`: anyone could then name any address, and the hub warns at startup if
it is.

> Earlier versions shipped a default password of `uncommon11`, used whenever
> the flag and env var were unset. That made every install reachable from the
> internet with a password published in the source; it has been removed.

**Staying signed in.** Once a browser has given the password, the hub sets a
sign-in cookie, which carries the sign-in to the WebSocket (browsers don't
resend the password on socket upgrades) and keeps the browser signed in, across
restarts of the hub and of the browser, until the password changes or you sign
everyone out. The cookie is a keyed hash (an HMAC) of the password, made with
a random key the hub keeps in `orchestrator2/sign-in-key` in its account's
folder (`~/.claude/orchestrator2/sign-in-key` for the default account). It
gives nothing away about the password, even to someone who copies it, and it
can't be worked out without the key. Copying it does let the copier in, as the
password would, which is another reason to use an encrypted connection
(above). The file is readable by your user alone: on Linux and macOS the hub
creates it with mode 600 (and makes it so if it finds it otherwise); on
Windows it sits in your user folder, which other users can't read. Each Claude
account's hubs have a key of their own; `--detach` and ⟳ Restart use the same
one, so they sign nobody out.

To **sign every device out** — a lost phone, a borrowed computer — run
`/sign-out-all` in any session: the hub makes a new key and closes the
connections signed-in browsers have open, and every browser signs in again
with the password. A browser that still remembers the password itself signs
straight back in, though: browsers keep it until they are closed, or for
good if you let them save it. To lock out a device that may still have it,
**change the password**. Changing the password signs everyone out at the
next start, and so does deleting the key file before one. Another hub on the
same account takes the new key when it next starts. The cookie is `HttpOnly`
(scripts on the page can't read it) and `SameSite=Lax` (another site's page
can't send it), and `Secure` when the browser reaches the hub over HTTPS
through a proxy that says so (`X-Forwarded-Proto` or `Forwarded`). Its name
carries the port the browser asked for, so hubs reached at one address, on
different ports, keep apart.

Until December 2026 the cookie was a plain hash of the password, which
someone who copied it could have cracked for the password itself. Those
cookies no longer sign anyone in, and the hub tells a browser that still has
one to drop it, so each device signs in once more after the upgrade.

Wrong-password attempts are rate-limited with a single **global** counter (not
per source IP — per-IP throttling would let a botnet get a fresh budget per
address): the first five failures are free, after which the hub is locked out
for an exponentially growing window (2 s, doubling each further failure up to
5 min) during which every external request is refused with `429` before the
password is even checked — so the whole hub allows only a handful of guesses per
escalating window no matter how many machines are trying. A single correct
password clears the counter, and it also wears off by itself: one wrong
password is forgotten for every 5 minutes that pass. After a scan stops, your
first typo is free again within about 50 minutes, and all five free tries are
back within 70. A typo sooner than that can still cost a lockout of up to 5
minutes. Guesses that average slower than one every 5 minutes can't build the
count up over time. No way of guessing gets more than one try per 5 minutes on
average, which the lockout's cap allows anyway, so waiting gains a guesser
nothing. (An address that needs no password bypasses the throttle, so a
lockout only affects remote access, and the 5-min cap bounds it. Under
`--lan-trust off` it affects this machine's browser too, unless it is
already signed in.)

Only a password that is **presented and wrong** counts as an attempt. A request
carrying no credentials at all — the first hit on a page, its static assets, a
WebSocket retry — is not a guess and costs nothing; counting those used to make
an ordinary first visit report "too many failed attempts" while the *correct*
password was being typed. An already-authenticated cookie is also honoured
during a lockout, so a stranger guessing from elsewhere can't shut the owner
out of their own remote session. Using the cookie doesn't reset the counter,
so your own browsing gives a guesser no fresh tries. Password and
cookie-token comparisons run in constant time (`hmac.compare_digest`) so the
secret can't be recovered by response-timing analysis. The password may contain
any characters, not only ASCII.

**When the page can't connect, it says so.** The session list and everything
live arrive over the page's WebSocket, so a page can load while that
connection fails. The lobby then shows a band saying the hub isn't connected,
which attempt it's on, and a **Retry now** button, in place of an endless
"loading sessions". A connection attempt that hasn't opened after 10 seconds
is given up and retried. **Retry now**, showing the window, and `/connect` all
replace an attempt that has been trying for 3 seconds instead of waiting on it.
When the retries run out, or the hub shuts down, the button reads **Try again**.
A connection the hub *refused* (no valid sign-in, a lockout, or external access
off) is not retried: the band and the chat give the hub's reason, what would
help, and a **Reload** button, since reloading the page is what signs it in
again. During a lockout, wait it out before reloading. A prompt typed while
disconnected waits for a connection the hub actually answers on. If the hub
refuses instead, the message says how many such prompts a reload would
discard, so you can copy them first.

Every refused outside connection is written to the log (`--log-file`) with its
address and the reason, except the browser's ordinary password prompt. Only
the first refusal from each address is written, and repeats again after 10
minutes. Across all addresses, at most 10 lines a minute are written, so a scan
of the port can't flood the log. What is held back is counted in a line written
a minute later. A phone that
loads the page but never gets its session list leaves a line here if the hub
refused it. If nothing appears, its connection never reached the hub at all.
For example, a router with unreliable *hairpin NAT* passes some connections
from inside your network to your own public address and drops others. On your
own Wi-Fi, use the hub's LAN address instead.

### Reaching the hub from your phone with Tailscale

[Tailscale](https://tailscale.com) gives each of your devices an address on
a private network of your own, a *tailnet*, and carries everything between
them through an encrypted tunnel. That makes it the simplest safe way to use
the hub from your phone away from home:

1. Install Tailscale on the PC that runs the hub and on the phone, and sign
   in to the same Tailscale account on both.
2. On the phone, open `http://<the PC's Tailscale name or 100.x address>:8420`
   (the Tailscale app lists both).
3. Out of the box the hub treats a Tailscale address as an outside one: it
   needs `--external-access on` and a password, which it asks for inside the
   tunnel. If you would rather not type one within your own tailnet, start
   the hub with `--trust-tailscale` (or `ORCH2_TRUST_TAILSCALE=1`): a
   connection from a Tailscale address to the PC's own Tailscale address is
   then let in like one from your LAN, whether external access is on or off.
4. Remove your router's port forward for 8420, so the hub can't be reached
   from the internet at all.

External access then needs to stay on only for whatever still comes in from
public addresses; with `--trust-tailscale` and nothing else, leave it off.

`--trust-tailscale` is off by default because a tailnet can hold more than
your own devices: machines shared with you, or other people's in a shared
tailnet. With it on, any of them that can reach the PC gets in without a
password (Tailscale's access controls can limit who reaches port 8420). The
hub checks both ends of a connection, not just the phone's address: the
range Tailscale numbers devices from, `100.64.0.0/10`, is also used by
internet providers' carrier-grade NAT, by some hotel and mobile networks, and
by other VPNs (NetBird, Cloudflare WARP). So the connection must also arrive
on the address of the PC's own Tailscale interface, and come from an address
on none of the networks the PC's other interfaces are on: on a Mac, a guest
of a Wi-Fi numbered from that range could otherwise reach the Tailscale
address over the Wi-Fi.

Either way, a device that reaches your LAN through a Tailscale *subnet
router* (on a NAS or a router of your home network) arrives with that
router's LAN address, and is let in as the LAN is, unless you start the hub
with `--lan-trust loopback` (see *Proxies, tunnels and `--lan-trust`*, above).
If you share a subnet route, use that, or limit who may use the route in
Tailscale's access controls.

Connect to the hub's port directly, as above, at the 100.x address or the
PC's Tailscale name (the hub listens on IPv4, so a phone that tries the
name's IPv6 address first falls back to it). Don't put the hub behind
`tailscale serve`, and never behind `tailscale funnel`, which publishes it on
the internet. They pass connections on from `127.0.0.1`. In their HTTPS mode
they say who the visitor is, so the hub asks the password of a tailnet
device too (`--trust-tailscale` no longer applies) and refuses everyone while
external access is off. In their TCP mode they say nothing, and every
visitor is let in without a password, with Funnel anyone on the internet,
unless the hub runs with `--lan-trust off` (see *Proxies, tunnels and
`--lan-trust`*, above).

### Choosing a Claude account

orchestrator2 uses the config dir given by `CLAUDE_CONFIG_DIR` (or `~/.claude` when that's unset), the same as the `claude` CLI. Sessions live under `<config-dir>/projects/<cwd>/`, so `claude --continue` / `--resume` only share a conversation with orchestrator2 when both are pointed at the **same** config dir. To pin a specific account regardless of the environment, pass `--config-dir` (with `--resume`, a session on another account is still followed to it: a session can be resumed only on its own account):

```bash
orch --config-dir "C:\Users\me\.claude-alt"
```

Give the account's full path (or `~\.claude-alt`). A relative one in `--config-dir`, or in `CLAUDE_CONFIG_DIR` when no `--config-dir` is given, stops the launch with an explanation (as does one wrapped in quotes): it would be read against the directory you launched from, where `.claude` is a project's own settings folder, and that folder would quietly become a new, empty account.

A session on the default account runs its `claude` with `CLAUDE_CONFIG_DIR` unset, however it was named (`--config-dir ~/.claude` included), so it sees the same user-level MCP servers, trusted projects and settings in `~/.claude.json` as a plain `claude` does. Named outright, the CLI would read a separate `~/.claude/.claude.json` instead.

Switch accounts at runtime with `/logout` then `/login` (then `/connect` to reconnect). The active account is shown in the status bar's **account** field (hover for the config dir).

### Using an Anthropic API key

A session can be billed per token to an Anthropic API key instead of a Claude subscription, either one session at a time or every session on an account.

**One session: set `ANTHROPIC_API_KEY` where you launch it.** Only the session that launch opens is billed to the key. Every other session keeps its account's own login, in the same hub too:

```bat
set ANTHROPIC_API_KEY=sk-ant-api03-...
python server.py --cwd . --open
```

That works whether the launch starts the hub or joins one already running; a joining launch hands the key to the hub on this machine. The key belongs to the session, not to the tab showing it, and the hub keeps it with the session while it runs: closed and reopened from the session list, switched back to with `/resume`, moved with `/move`, or brought back by ⟳ Restart, the session still has it. A tab that switches to another session with `/resume` or `/cwd` leaves the key behind, and the session it switches to runs with its own key, if it has one. A session started fresh with `/clear` keeps the key, as the same launch's work. The key is held in memory only, never written to disk, so after the hub shuts down, launch the session with the key again. `/apikey` says whether a session has a key of its own, and `/apikey off` drops it; the session then reconnects on its account's login. Launching the session again without `ANTHROPIC_API_KEY` set does the same: a launch says what its session is billed to, so one without a key takes the session off the key it had, open or closed.

**Every session on an account:** give the account a key. A key there wins over the account's subscription login, and over a session's own key too, so give a key an account of its own to keep your subscriptions for everything else. Two ways:

- **`/login console`** in a session on that account. It opens the Anthropic Console sign-in; the Claude CLI then creates an API key and keeps it in the account's config. This replaces the account's current login, a subscription included, once you finish signing in (close the window instead and nothing changes). `/login force` signs it back in to a subscription.
- **Your own key, in the account's `settings.json`.** Add an `env` entry to `<config-dir>\settings.json` (keep whatever else the file holds):

  ```json
  {
    "env": {
      "ANTHROPIC_API_KEY": "sk-ant-api03-..."
    }
  }
  ```

  Or have a command print the key, so it isn't stored in the file: `"apiKeyHelper": "<command>"`. Remove the entry to go back to the account's subscription.

A session picks up an account's new key when its CLI starts: run `/connect` in one that was already open. To start sessions on a new account, launch with `--config-dir <dir>`; once it has sessions, `/move` can move others there.

You can see which a session uses. The status bar's plan field reads **`API $1.23 spent`** instead of the plan name: what the session's turns on an API key have cost since orchestrator2 began counting them (no turns before 2026-10-14), as Claude Code estimates them. It is not the key's balance, which orchestrator2 can't see: the Anthropic Console is the place for that, and for the actual bill. Hover for the key's source and the session's whole cost, subscription turns included; `/status` shows both figures too. `/status` says what the session is billed to, and `/usage` explains that plan limits don't apply to a session billed to a key.

## Features

- **Live WebSocket UI** -- real-time streaming of assistant messages, tool calls, and results
- **Config-dir display** -- a dedicated **config** field (just before **account**) shows the active `CLAUDE_CONFIG_DIR` this session uses, as its trailing folder name (e.g. `.claude-account-b`); hover for the full path. Makes it obvious which config dir / account store a session is on when running several side by side
- **Plan usage (`/usage`)** -- the same report as Claude Code's `/usage`: how much of the 5-hour session limit and of the weekly limits (all models, Sonnet only on Max and Team, and any per-model weekly limit) the session's account has used, each as a bar with `N% used` and when it resets, in your browser's time zone. Also shown: usage credits, and which products this week's usage went to. It is for the account *that session* runs on, so sessions on different accounts each show their own. It needs a Claude subscription login (Pro, Max, Team or Enterprise). If the account's sign-in token has expired, it says so rather than renewing it; the token renews the next time a session on that account talks to the API
- **Account display** -- the status bar shows the signed-in account (the email address from `<config-dir>/.claude.json`, falling back to the config-dir name when no email is stored). Hover it to see the display name, organization, plan type, role, and the active `CLAUDE_CONFIG_DIR` — handy when running multiple accounts/config dirs side by side
- **Working-directory display** -- the status bar shows the full working-directory path Claude is operating in
- **Auto-login** -- checks your Claude sign-in on startup and opens the standard Claude login window if you're not authenticated (the same flow Claude Code uses). Sign in / out at runtime with `/login` and `/logout`
- **Side-by-side diff viewer** -- UltraCompare-style edit comparisons with configurable colors
- **Two-layer activity collapse** -- every tool call, tool result, and thinking block renders as its own one-line collapsed row with a summary (path, command, pattern, item count, etc.); click any row to expand the full details (diff, output, command body, thinking text). Once Claude speaks again after a run of activity, the whole run between the two messages auto-collapses into a single grouped summary line ("N tools") that can also be expanded to reveal the individual rows underneath. A run holding a row you opened is grouped but left open, so nothing you are reading folds away; it folds once you close that row, and its header still collapses it. Never collapsed: a question Claude asks, a `/btw` exchange, a command's output
- **A row's detail is drawn when you open it, and long tool output and input load then** -- a tool's detail (an Edit's diff, a Write's content, a command, its result) is drawn only while its row is open; closing the row lets go of it again. A tool's result of more than 1,000 characters, and a finished background task's long output or summary, stay on the hub until you open the row: then the first 64K characters come, and **load more (N more characters)** under them brings the next. Shorter ones (three in four) come with the row. So does a tool call's input, but for any field of it longer than 1,000 characters (an Edit's text, a Write's content, a long command, an agent's prompt): that comes whole when you open the row, "loading…" until it has. An old result or input from the history is read back from the session's transcript the same way. A tab opened before the hub was updated shows "kept by the hub … reload it" in place of such a text: reload it
- **Screenshots and other images in a tool's result** -- a result that carries images (a browser screenshot, a picture file read) says so in its row's header ("1 line · 1 image"); opening the row shows them, four at a time (**show N more images** brings the next), each at its own size or the width of the chat, with its size and type under it; click one to open it at full size in a tab of its own, or **save** to download it (an animated one is shown still: open it to see it move). Closing the row lets go of them entirely. They are fetched from the hub only then, from the hub's own copy or the session's transcript; only PNG, JPEG, GIF and WebP images are shown
- **Bounded scrollback** -- a tab's chat keeps the newest 2,000 messages (`--max-dom-messages`) and no more than 8 million characters of text in them, whichever is less; past that, the rows you opened longest ago close first, then the oldest messages go, and a line at the top says how many. The text limit leaves the row you opened last alone, with the messages after it, and does not count what it holds: it grows only as you click **load more**. A session's whole conversation is still in its transcript: `/export` saves it as markdown
- **Anchored collapse (no lurch)** -- when a run of tools auto-collapses while you're following at the bottom, the text already on screen stays put instead of jerking upward. The reclaimed vertical space is held open as a temporary gap that the next streamed lines fill from the top down; once real content reaches the bottom, normal bottom-following resumes (scrolling up at any time releases the gap)
- **Sidebar panels** -- live views of active tools, background tasks, pending queue, and TodoWrite plan. Click a tool or background task to expand its full detail (the Bash command line, or the tool's input) inline within the panel; click again to collapse. Expanded rows stay open across live updates
- **Draggable sidebar** -- resize handle with width persisted across sessions
- **Auto-compact at a threshold you choose** -- per session (`--auto-compact --compact-at N`, `/autocompact N`). Claude Code does the compacting itself: the threshold is handed to its CLI, which counts the context from each API response before every call, mid-turn included. A change reaches the CLI by restarting it, just before the session's next turn. The status bar's context figure is the latest API call's
- **Readable post-compact summary** -- after a compact, the harness-injected summary that becomes the new conversation's starting context is shown as a collapsed box you can click to expand and read in full (Claude Code hides this prompt from the user)
- **Messages from other sessions are shown** -- a message another Claude session sends this one appears in the chat as "✉ From *name*", live and in history, so a reply such as "Reply sent." has its context.
- **A tab that loses its connection keeps its place** -- when the browser puts a background tab to sleep and drops its connection, the tab keeps its name (the icon's three yellow LEDs say it's disconnected), and when it reconnects it is sent only what it missed rather than reloading the whole history. What it missed appears all at once, not message by message, and a view that was following the bottom stays at the bottom. A hub restart, or a very long sleep, still reloads it. A tab Chrome *discards* outright reloads the page itself; to stop that, add the hub's address under Chrome's Settings → Performance → "Always keep these sites active".
- **Your message waits for the session's own turn** -- a message you send just as the session starts a turn of its own (for another session's message, or a finished background task) is held until that turn ends, then runs as a turn of its own. If it does get folded into the other turn anyway, you're told, and the history shows it marked "sent while it was working".
- **Background tasks** -- track and inspect agent-spawned background work. Each running task's row says what it is doing, on a line under its name, and its ✕ stops it, after asking: a process the hub identified is killed, anything else -- a background agent, which has no process of its own -- Claude Code is asked to stop. A background agent's work is not a turn of the session: the session stays free for your prompts while it works, its steps show on its row rather than in the chat (the session's history does not have them either), and its report comes when it finishes. What it says shows on its row too, as it says it (`--bg-agent-messages`, on by default): the latest under its row, cut to three lines (“…” when there is more), and everything it has said, word for word, when you click the row (the list then takes the line's place), with how many tool calls came between its messages -- its text only, not its tool calls, their results or its thinking. The list loads when you open it, its newest messages first and earlier ones with **load earlier**, and a message too long for one load shows its start and **show the rest**; closing the list lets it go. Nothing is cut or thrown away to make room: the hub keeps everything an agent said on disk, for as long as its row is there, and only what the row shows in memory. When an agent that said something ends, or a reconnect stops it, its row stays, with what it said, until you dismiss it -- for the session, so it goes from every tab, and does not come back on a reload. Nothing else dismisses it, however many there are. A finished row whose agent said nothing goes after a few seconds, as before. A message counts as read once it has been on screen -- in its list, or in the row's line if that showed all of it -- in a tab you could see, in any tab or on any computer. The row's ✕ dismisses at once if everything its agent said has been read; if not, it turns into “Dismiss? 2 unread messages -- Yes / No” first. **dismiss finished**, in the panel's title while it shows a finished row, dismisses every finished row it shows at once, the same way: at once if nothing unread would be lost, else after asking “Dismiss 3 finished? 7 unread messages from 2 agents -- Yes / No”. No, Escape or a click anywhere else takes a question back, and so does what it asked about changing (the finished rows, or its row ending again); it never takes itself back on a timer. Running tasks stay, and so does a task that finishes after you click, whose row you have not seen. A reloaded tab gets what is shown back. An agent that another agent launched has a row of its own. A finished task's row in the chat shows what it wrote: a background agent's final reply, or the last 64 KB of any other task's output, saying which file holds the rest
- **A background agent's report, word for word** (`--verbatim-agent-reports`, or `/verbatim-agent-reports on` for one session; off by default) -- each time a background agent stops (finished, failed, stopped, or waiting on background work of its own, when it reports what it has so far), the report it makes is shown in the chat, as a block of the agent's own -- its description, how it stopped, and "interim" while it waits on work of its own and will report again -- before the session's reply to it. Otherwise you see only what the session makes of it. The hub draws it from what Claude Code hands the session, so it costs no tokens, and draws it again from the session's history after a reload. A report is cut after 64 KB of text, saying so
- **Ctrl+C ends a turn that has stopped** -- a turn the session started by itself (for a finished background task, say) that reads "working" with nothing more coming: if nothing of it arrives within 5 seconds of the interrupt, it is marked interrupted and the next queued prompt goes. While Claude Code still has the turn open, whose end would come with its result, that wait is 30 seconds. A background agent's progress does not count as the turn arriving
- **Autonomous-loop heartbeat** -- honours the model's `ScheduleWakeup` tool calls: when the agent schedules a self-paced wake-up (e.g. a 60s autonomous-loop tick), the orchestrator re-injects the scheduled prompt as a fresh turn after the requested delay, even while a background task is still running. `ScheduleWakeup(stop=true)` ends the loop, and a wakeup that keeps landing mid-turn is deferred at most 10 times before being dropped rather than re-arming forever. One that fired while the CLI was beginning a turn of its own, and waited for it, is not sent if the model scheduled the next wakeup in that turn, or the loop was stopped meanwhile; nor is one waiting behind a prompt of yours, since the turn it starts cancels the loop's wakeup, as any turn of yours does, and the model schedules the next if it still wants the loop; interrupting the session while one waits to go puts it off a minute rather than send it straight after (unless the loop was stopped). While a wakeup waits to go it is in the queue panel, and it shows in the chat as an injected prompt as it is sent, so one that is not sent is never shown; edited in the queue panel, or sent from it, it is your own prompt, and `/clear` drops one waiting to go. Inspect and control it from either side with **`/loop`**; disable it for the whole session with `--no-wakeup`. **A scheduled loop survives restarting the hub**, even once its wakeup is waiting to go. That covers the lobby's Shut down and ⟳ Restart, the no-tabs auto-shutdown, and Ctrl+C. When the hub comes back, it re-arms each loop due when it was: in the session it resumed itself, and in sessions it reopens because they had a loop (at most 4 per start). A session it reopens says so, and says that nobody typed anything. A loop that would now fire later than its own interval (1 min–1 h) is not run, because a plan that late is stale; nor is one scheduled over a day ago, nor one past the cap on reopened sessions. It is paused instead: the session says so each time it is opened, and `/loop on` starts it again with the prompt it had, or `/loop off` forgets it (`/loop` shows it as paused until then; a paused loop nobody comes back to goes after a month). Closing a session yourself (the lobby's ×, `/quit`, `/move`) ends its loop for good
- **Pending queue** -- type messages while Claude is busy; they queue and execute in order. Interrupting (Ctrl+C, the ■ button, or `/interrupt`) sends the next queued prompt straight away -- typing a correction and then hitting Ctrl+C is the "stop, do this instead" gesture. This holds whether a turn was running or the session was parked waiting on background tasks. An interrupt never triggers auto-continue, and with an empty queue it won't start a turn on its own
- **Queue management** -- edit or delete queued prompts from the sidebar
- **Prompt history** -- Ctrl+Up/Down to recall the prompts and commands typed in this session (each session has its own, kept by the browser across reloads; a `/move` takes it to the copy)
- **Permission dialogs** -- allow/deny tool execution from the browser
- **AskUserQuestion fallback** -- Claude's interactive multiple-choice tool (`AskUserQuestion`) has no picker widget in the web UI, so instead of silently failing, its questions and options are shown in their own block, open and never collapsed, marked **?** as waiting for your reply until you send one, and Claude is told to continue the exchange in plain text — you just type your answer
- **Session resume** -- automatically continues the most recent session for the working directory
- **Bring your own Claude Code binary** (`--cli-path`) -- the Agent SDK pins a CLI version and bundles that binary, and the CLI refuses models newer than itself (*"Claude Code 2.1.259 does not support this model; version 2.1.280 or newer is required"*). Upgrading the SDK does not always help: when Opus 5.5 shipped, the newest SDK still pinned 2.1.277. Point `--cli-path` at a newer binary and the model works; it can be set per session, so one session runs the newer CLI while the rest stay on the bundled one — including when the launch joins a hub that is already running. A path that does not exist falls back to the bundled CLI with a warning rather than failing the session
- **A resumed session waits for you** -- if a session's last turn was cut off (the hub stopped or restarted, the machine rebooted, an idle teardown), opening it again -- from the session list, with `--resume`, or after a restart -- does not make it carry on by itself. The tab says which turn was cut off: when it stopped, what it was doing, and what started it. Send "continue" to pick it up where it stopped, or anything else to do something different. (`--resume-interrupted-turn` has it finish the turn by itself instead, as it did before 2026-09-29.) When a session's CLI dies in the middle of a turn, or you `/connect` a turn that is stuck, the new CLI finishes that turn, and so does the copy of a session cut by `/move`; since output then starts with nobody having typed anything, the session says so once and points at the interrupt button. `/model` and other reconnects between turns leave a waiting turn waiting. In history, the CLI's own "Continue from where you left off." is shown as the CLI's, and its placeholder "No response requested." as a note that the session was cut off there
- **Carrying on after a usage limit** (`--resume-after-limit`, or `/resume-after-limit on` for one session) -- when the 5-hour session limit or a weekly limit stops a session, it carries on by itself a minute after the limit resets. The reset time is the one the CLI reports, or, for a `/compact` that ran into the limit ("Error during compaction: You've hit your session limit · resets 9:30am"), the one its message names; the status bar reads `rate limited · resumes 9:01pm`, and the session is sent a prompt that says the limit has reset and nobody typed it, and repeats your last prompt word for word -- or another session's message, if that came last and set the work -- marked as a repeat, in case compaction has summarised it away (it keeps only the last tool call and its result word for word, so the prompt that started a long turn is usually only in its summary). A session already stopped by a limit when it is opened is picked up too -- looking past the background-task notifications, other sessions' messages and failed `/compact`s that ran into the limit after it -- unless the reset is more than 12 hours past. A session waiting on a reset is closed by the idle teardown rather than kept running for hours, and reopened when it is due, on the model, effort and Claude Code binary it had; it survives a hub restart too, even once its resume is waiting to go. A resume that runs straight back into the same limit tries again after 2, 4, 8 and 16 minutes, then stops and says so, and so does one whose turn fails (its CLI died, say): "The resume failed (1 of 5); trying again at …". Interrupting a resume stops it there, even if its turn then fails; interrupting the session while a resume waits to go -- behind a background task's turn, say -- or `/resume-after-limit off` then, cancels it, and `/resume-after-limit on` sends it after all, unless the session has carried on past it meanwhile. One that the session made unneeded by carrying on before it went out is not sent, and says so. Like a loop's wakeup, a resume waiting to go is in the queue panel and shows in the chat as it is sent; edited there, merged with the rest of the queue, or sent from it, it is your own prompt, and `/clear` drops one waiting to go. It resumes at the plan's reset, never onto billed extra usage. Off by default: a session stopped by a limit waits for you, the status bar reading `rate limited · resets 9:00pm`, and says once that `/resume-after-limit on` would carry it on. A session opened on an account that another open session has seen stopped by a limit shows that limit from the start, rather than idle until its first prompt, until the limit resets, a session it would stop is answered, or the session's own word says otherwise (the weekly Opus or Sonnet limit only on a session using that model, or one whose model is not known); it is not resumed on, since it did not stop that session
- **A CLI that dies is replaced, and says why** -- if the Claude CLI behind a session exits, or sends a single message too large to read (the limit is 256 MB, far above any file it edits -- an edit's result carries the whole file), the hub starts a new one and says what happened. If it died in the middle of a turn, the new one is asked to finish that turn; if nothing starts, send "continue". Its last steps may not have been saved before it died, so it may repeat one that was already done. A session never reads "working" afterwards with nothing running
- **Lost background work is reported** -- background tasks die with the CLI process. The live task set is kept on disk, so a session cut off while they were running comes back saying, in the tab, which tasks were running, that their results are lost, and that whether they finished is *unknown* rather than claiming they failed -- a task can finish in the seconds while a session is being torn down. The session itself is told by the CLI, along with the next prompt it gets; nothing is sent to it just for this, so opening a session does not set it working. What the CLI tells it is shown right after that prompt's "You" line, and in history. A tab opened after the session came back is told too
- **Stalled background tasks are called out** -- a background task whose completion the CLI never reports would otherwise sit in the panel forever, and (worse) keep deferring idle teardown, `/model` switches and the context trim. Tasks are probed for output-file movement, CPU time and disk-I/O operations across their whole process tree; one that has done none of the three for five minutes is annotated in the panel ("no output or CPU for 20m") and stops holding those gates open. It is never removed or reported as finished -- usually it is a real process hung on I/O, and the panel is the only thing that can see it. Its ✕ kills it (or has Claude Code stop it); nothing is killed automatically
- **Session picker** -- interactive full-screen terminal session selection with `--resume` (no id); `--copy` copies a session in from another account first
- **Switch projects** -- change working directory and session with `/cwd <path>`
- **Multi-tab support** -- multiple browser tabs receive synchronized updates
- **Bell notifications** -- configurable audible alerts for key events
- **API stall detection** -- monitors retry patterns and polls Anthropic's status page
- **CLI memory recycling** -- Anthropic's bundled `claude.exe` leaks *committed* memory once per turn (measured at 0.08--0.65 GiB/h per session, private bytes ~14x its working set). Because Windows never overcommits, that leak eats the system-wide commit limit without ever appearing in RAM or the pagefile, and eventually allocations start failing machine-wide while gigabytes of RAM sit free. The orchestrator watches the subprocess's private bytes and, once past `--cli-recycle-at` (8 GiB by default), swaps it for a fresh CLI that resumes the same session. It only fires at a genuinely quiet moment -- no turn in flight, no background task, no queued prompt -- so it never interrupts work, and it declines when the process is merely holding a large transcript rather than leaking. Inspect or override per-session with `/recycle`
- **API-error loop breaker** -- a turn that ends in an inline API error (e.g. `API Error: 400 …`) is now marked `error` in the turn marker instead of the misleading `success`, and the status bar shows `api error`. When the *same* error repeats two turns in a row — the classic "poisoned history" case where a bad block deep in the resumed conversation (e.g. an unsupported image) is re-sent every turn and never clears — the orchestrator posts a one-time recovery hint (start a fresh session, or trim the conversation) and pauses auto-continue so it won't keep hammering the failing request
- **Theme system** -- 70+ color tokens configurable via file, presets, or the settings page
- **Export** -- save conversations as markdown

## CLI Options

### Session

| Flag | Default | Description |
|------|---------|-------------|
| `--initial-prompt`, `-p` | -- | First message for the session this launch opens. It waits in the queue panel while the session connects, then is sent (and shown) in a turn of its own, after anything the session starts by itself on resuming. It goes only to this launch's session, including when the launch joins a hub that is already running (if that session is already open there, it is queued there). Other sessions the hub opens don't get it, and `/cwd`, `/resume` and restarts don't re-send it. Quote it: an unquoted prompt makes the launch fail with "unrecognized arguments" (see `launch-error.log`) |
| `--no-continue` | off | Start a fresh session instead of resuming the most recent one |
| `--no-replay` | off | When resuming, don't replay prior messages into backscroll |
| `--resume-interrupted-turn` | off | When a session whose last turn was cut off is opened, have it finish that turn by itself (the behaviour before 2026-09-29). Off, it waits, and the tab says which turn was cut off. Applies to every session a hub opens when the hub is started with it, or to the one session a launch opens when the launch joins a running hub. `--no-resume-interrupted-turn` is the default |
| `--resume-after-limit` | off | When a usage limit stops a session, have it carry on by itself a minute after the limit resets, with a prompt that says so and repeats the last prompt it was given. Also picks up a session already stopped by a limit when it is opened, unless the reset is more than 12 hours past. Applies to every session a hub opens when the hub is started with it. A launch that joins a running hub with it, or with `--no-resume-after-limit`, sets it for the session it opens (and with it turns it on for that session if the hub already has it open); with neither, that session takes the hub's setting. `/resume-after-limit` changes it for one session |
| `--allow-duplicate-session` | off | Connect even when another Claude process is already resuming the same session id. Off by default because two agents sharing one session file and working directory commit over each other — see [Session safety](#session-safety) |
| `--disable-prompt-cache` | off | Turn off Claude prompt caching in the CLI (sets `DISABLE_PROMPT_CACHING`). Workaround for the bundled CLI's `ttl='1h' cache_control must not come after ttl='5m'` API 400 on long resumed sessions; costs cache savings, so leave off unless you hit that error |
| `--resume [SESSION_ID\|TITLE]` | -- | Resume a specific session by ID or by its title — the whole title, in any case, of one session in this directory (as `claude --resume` accepts; part of a title does not count, and a title two sessions share opens neither and says so) — or omit it to open a full-screen terminal picker (grouped by project) before the server starts. The picker lists the launch's account only (`orch2c --resume` lists account-c's sessions), and says which in its heading. Esc in it ends the launch with nothing started. Only when no terminal picker can run does the same list open in the browser instead. Works the same whether the launch starts a hub or joins one that is already running. It is checked before anything starts. If this directory has no session by that name but exactly one session elsewhere does, the launch follows it to its directory and account, whatever `--cwd`, `--config-dir` or `CLAUDE_CONFIG_DIR` you gave, and says so (a session can be resumed only where it lives). When several sessions elsewhere share the name, those on the launch's account, then those in its directory, are preferred. Otherwise, and for a name several sessions share, the launch stops and lists each candidate's id, last activity, directory and account, so you can pass the right id |
| `--copy` | off | Open a full-screen terminal wizard to copy a session between Claude accounts: pick source account + session, destination account, and a name. If copied into the current account it asks whether to open it now. Whenever nothing gets opened (cancelled, declined, or a cross-account copy) it then asks what to open — the current directory's most-recent session (the default), pick another, or a fresh empty session |
| `--cwd PATH` | `.` | Working directory Claude operates in. A `--resume`d session runs in its own directory regardless |

### Model & Effort

| Flag | Default | Description |
|------|---------|-------------|
| `--model NAME` | auto | Model to use (see `--list-models` for available models). The default for every session the hub opens that has none of its own; the session the launch opens takes it as its own, over what it had (see *Each session keeps its own model, effort, thinking and bell*). Likewise `--effort` and `--no-thinking` |
| `--list-models` | -- | List available models and exit |
| `--effort LEVEL` | auto | Thinking effort: `auto`, `low`, `medium`, `high`, `xhigh`, `max`, or any other level the CLI knows (see `/effort`) |
| `--no-thinking` | off | Disable extended thinking entirely |

### Context & Compaction

| Flag | Default | Description |
|------|---------|-------------|
| `--auto-compact` | off | Have Claude Code compact the context when it reaches `--compact-at`, even where its own auto-compact is turned off (`autoCompactEnabled: false` in a settings file, `DISABLE_AUTO_COMPACT`, `DISABLE_COMPACT`). Per session, like `--compact-at` |
| `--no-compact` | on | (Default.) Leave Claude Code to compact at its own default, near the end of the model's context window |
| `--compact-at N` | auto | Context size, in tokens, at which Claude Code compacts (default: 950k for 1M-context models, 160k otherwise). Does nothing without `--auto-compact`. Exact from 1 to 967k; above that it compacts at 967k, the latest Claude Code allows, and a model with a smaller window compacts where its own window makes it. Below what a session takes up straight after compacting (its system prompt, tools and the summary: tens of thousands of tokens), Claude Code compacts again at once, until its own breaker stops it after three in a row. Passed to the CLI as `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (N + 33k, plus `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` below 67k). A session without auto-compact gets neither variable, even when the hub inherited them; to set one threshold for every session, use `autoCompactWindow` in settings.json. Per session: a launch that joins a running hub sets it, and `--auto-compact`, for the session it opens or lands on, so one session can compact earlier than the rest; sessions opened without them never take the hub's. A session already open takes a changed one by restarting its CLI just before its next turn, or a later one while a background task is running; `/autocompact` says what the CLI still has until then. Remembered by session id, with `/autocompact`'s: the session keeps them when reopened without its launch, so turning them off takes `--no-compact` |
| `--max-context-tokens N` | 0 | Cap context via rolling-window trim (0 = disabled) |

### Tools & Permissions

| Flag | Default | Description |
|------|---------|-------------|
| `--permission-mode` | `bypassPermissions` | Permission mode: `bypassPermissions`, `acceptEdits`, `default`, `plan` |
| `--allowed-tool TOOL` | all | Restrict to specific tools (repeatable) |
| `--disallowed-tool TOOL` | none | Block specific tools (repeatable) |

### MCP & System Prompt

| Flag | Default | Description |
|------|---------|-------------|
| `--append-system-prompt TEXT` | -- | Extra instructions appended to the system prompt |
| `--mcp-config PATH_OR_JSON` | -- | MCP servers config — a JSON file path or inline JSON string. Lets the orchestrator act as an MCP client. Every session also gets the halt tools (`agent-halt`) beside these. Use the `/mcp` command at runtime to inspect and manage the configured servers |

Sessions also see the MCP servers their account has at user scope (`claude mcp add --scope user …`, with `CLAUDE_CONFIG_DIR` set to the account's config dir, or unset for the default account). Each account has its own servers and sign-ins, so add a server to each account you run it on. A session picks up a new server when it next connects (`/connect`, or opening it again).

**Remote servers that need a sign-in.** A server reached over HTTP that uses OAuth, such as WordPress.com's (`https://public-api.wordpress.com/wpcom/v2/mcp/v1`), shows as *needs auth* in `/mcp` until you sign in:

1. `/mcp auth <server>` puts a sign-in link in the session. Open it and approve access.
2. If that browser is on the hub's machine, that is all: the session says when the server is connected, and the next turn can use its tools.
3. If the browser is on another device (a phone, another computer), it ends on a `localhost:<port>` page that won't load. Copy that page's address and send `/mcp callback <server> <address>`. The server can be left out when only one sign-in is in progress.

The link expires after 5 minutes. While a sign-in is in progress, `/mcp` shows how to finish it, in case the message with the link is gone from a reloaded tab. A server that is already connected needs no sign-in, and a disabled one must be enabled first (`/mcp enable`). The sign-in is kept in the account's credentials, so later sessions on that account connect without it.

### Display

| Flag | Default | Description |
|------|---------|-------------|
| `--bg-agent-messages` | on | Show what each background agent says, word for word, in its row of the background panel: the latest under the row, and everything so far when you click it. `--no-bg-agent-messages` shows only what it is doing. Applies to every session a hub opens when the hub is started with either. A launch that joins a running hub with either sets it for the session it opens, open already or not; with neither, that session keeps what it has. `/bg-agent-messages` changes it for one session |
| `--verbatim-agent-reports` | off | Each time a background agent stops -- finished, failed, stopped, or waiting on background work of its own -- show the report it makes, word for word, in the chat, as a block of the agent's own, before the session's reply to it; again from the history after a reload. `--no-verbatim-agent-reports` is the default. Applies to every session a hub opens when the hub is started with either. A launch that joins a running hub with either sets it for the session it opens, open already or not; with neither, that session keeps what it has. `/verbatim-agent-reports` changes it for one session |
| `--show-thinking` | off | Start thinking blocks expanded instead of collapsed to a one-line summary. Purely a display choice — the full text is always available, and blocks stay click-to-toggle either way. Change it at runtime with `/show-thinking` |
| `--show-full-commands` | off | Display Bash command body inline |
| `--show-tool-output` | off | Print full tool result content inline |
| `--show-tool-everything` | off | Shorthand for `--show-full-commands` + `--show-tool-output` |
| `--show-tasks` | `compact` | Non-Bash tool display: `off`, `compact`, `full`, `full+output` |
| `--show-edits` | `compact` | Edit tool display: `off`, `compact`, `full` |
| `--ascii-only` | off | Use ASCII markers instead of Unicode |
| `--collapse-tools` / `--no-collapse-tools` | on | Auto-collapse activity between messages |
| `--max-dom-messages N` | 2000 | The most messages a tab's chat keeps; past it the oldest go, 400 at a time, and a line at the top says how many. 0 keeps any number. Whatever it is, a tab also keeps no more than 8 million characters of text in its chat (see *Bounded scrollback*) |
| `--confirm-close` | off | Ask before a tab closes while its session is not resting idle: working, connecting or compacting, running background tasks, waiting on a scheduled loop or a resume after a usage limit, or showing an error — whatever gives the tab a coloured dot rather than a grey one. The browser asks in its own words ("Leave site?"), and only once you have clicked or typed in the tab; a phone's browser may not ask at all. Closing one tab stops nothing, but closing the last can: with auto-shutdown (on under `--open` and `--detach`) the hub shuts down with it, and a session no tab is left on is closed after the idle timeout once nothing keeps it busy. For the whole hub: a launch that joins a running hub turns it on there too, and a ⟳ Restart keeps it |

### Bell Notifications

| Flag | Default | Description |
|------|---------|-------------|
| `--bell EVENTS` | `turn-done,bg-done,requires-action,rate-hit` | Comma- or space-separated bell events to ring on. Shortcuts: `all`, `none`. The default for every session the hub opens that has no bell set of its own; the session the launch opens takes it as its own. (`--bell-on` is accepted as an alias.) |

Valid events: `turn-done`, `interrupt`, `bg-done`, `requires-action`, `rate-hit`

`bg-done` rings when a background task that finished **while the session was
parked waiting on it** (the "bg wait" status) has been dealt with: the model's
turn about it is over, it left no further background work running, and no
prompt of yours is waiting to go. It does not ring when the model spawned the
task mid-turn and kept working, since a routine mid-turn completion isn't worth
alerting you about.

The flag accepts the same three forms as the `/bell` command:

- **Replace** — bare event names ring on *only* those events, given as separate words or one quoted string: `--bell turn-done bg-done` or `--bell "turn-done bg-done"`
- **Modify** — `+`/`-` prefixed tokens start from the defaults, then add or remove: `--bell +interrupt` (defaults **plus** `interrupt`), `--bell=-bg-done` (defaults **minus** `bg-done`; use the `=` form for a leading `-` so it isn't parsed as a flag)
- **Shortcuts** — `--bell all` (every event) or `--bell none` (disable the bell)

At runtime, use the `/bell` slash command to view or change the bell events without restarting. What it sets is that session's own, and is remembered by the session's id, as its `/model` is (see *Each session keeps its own model, effort, thinking and bell*); the hub's `--bell` is the default for sessions that never set theirs, and a launch's `--bell` is the bell of the session it opens:

- `/bell` — show current settings and usage
- `/bell <e1> <e2>...` — REPLACE: ring on **only** these events (e.g. `/bell turn-done` silences everything except `turn-done`)
- `/bell +<event>` — add an event to the current set
- `/bell -<event>` — remove an event from the current set
- `/bell all` — ring on every event
- `/bell none` — disable the bell entirely

### API Stall Detection

| Flag | Default | Description |
|------|---------|-------------|
| `--api-stall-limit N` | 5 | Enter stall state after N retries in window (0 = disable) |
| `--api-stall-window N` | 60.0 | Sliding window (seconds) for stall detection |
| `--status-url URL` | Anthropic statuspage | Status feed URL to poll during stalls |

### Resilience

| Flag | Default | Description |
|------|---------|-------------|
| `--auto-reconnect` | off | Also reconnect after a turn fails for any other reason. A CLI that dies is always reconnected, with or without this |
| `--cli-recycle-at GIB` | 8.0 | Swap `claude.exe` for a fresh one once its committed (private) memory passes this many GiB |
| `--no-cli-recycle` | off | Never recycle the CLI subprocess, however large it grows |
| `--cli-recycle-cooldown SECS` | 600 | Minimum seconds between automatic recycles |
| `--no-wakeup` | off | Disable honouring the model's `ScheduleWakeup` tool calls (autonomous-loop heartbeat) |

**Why `--cli-recycle-at` exists.** Anthropic's bundled `claude.exe` leaks *committed*
memory once per turn — measured at 0.08–0.65 GiB/h per session, with private bytes
running ~14× its working set. Commit is a promise Windows never overcommits, so the
leak consumes the system commit limit (RAM + pagefile) without ever touching RAM or
the pagefile, and eventually allocations start failing machine-wide while gigabytes
of RAM sit free. Recycling swaps the subprocess for a fresh one that resumes the same
session, reclaiming the leak. It only fires when nothing is in flight — no turn, no
background task, no queued prompt — so it never interrupts work, and it declines when
the process is merely holding a genuinely large transcript rather than leaking.
The status bar grows a `cli` field once memory approaches the threshold.

### Server

| Flag | Default | Description |
|------|---------|-------------|
| `--port N` | 8420 | HTTP server port. Busy, and not a hub of yours: given with `--port` (or with external access on, or `--trust-tailscale`), the launch refuses to start, naming what holds it; otherwise it moves to a free port. `0`: a free port the system picks (see *When the port is busy*) |
| `--open` | off | Open browser automatically on startup |
| `--detach` | off | Launch the server in the background and exit the terminal (implies `--open`) |
| `--auto-shutdown` | off | Shut the server down when all browser tabs close (auto-set by `--open`/`--detach`) |
| `--no-auto-shutdown` | off | Never auto-shut-down when tabs close, even under `--open`/`--detach`; the server runs until stopped explicitly |
| `--standalone` | off | Start a separate server instead of joining a running hub on the same port/account |
| `--external-access on\|off` | off | Allow connections from outside the LAN, with a password (see [Accessing the hub from other devices](#accessing-the-hub-from-other-devices-lan)). Env: `ORCH2_EXTERNAL_ACCESS` |
| `--external-password-file PATH` | -- | A file holding the password outside connections must give, read at startup and by ⟳ Restart. Env: `ORCH2_EXTERNAL_PASSWORD_FILE` |
| `--external-password PW` | -- | The password itself. A command line can be read by every program on the machine: prefer the file. Env: `ORCH2_EXTERNAL_PASSWORD` |
| `--trust-tailscale` / `--no-trust-tailscale` | off | Let a connection from a Tailscale address to this machine's own Tailscale address in without a password, as from the LAN (see [Reaching the hub from your phone with Tailscale](#reaching-the-hub-from-your-phone-with-tailscale)). Env: `ORCH2_TRUST_TAILSCALE` |
| `--lan-trust on\|loopback\|off` | on | Which addresses connect without the password: the LAN's and this machine's, this machine's alone, or none. For a proxy, tunnel or subnet router that doesn't say whom it passes on (see *Proxies, tunnels and `--lan-trust`* under [Accessing the hub from other devices](#accessing-the-hub-from-other-devices-lan)). A request a proxy passed on, saying so, needs the password whatever this says. Env: `ORCH2_LAN_TRUST`; a value it doesn't know is taken as `off`, with a warning |
| `--allowed-host NAME` | -- | A name a browser may reach the hub by besides the ones it knows itself (`localhost`, any IP address, this machine's name, its `.local` and full names, its Tailscale name): a reverse proxy's domain, a dynamic-DNS name, a name your router gives the PC. Repeat it for each. A request sent to any other name is refused (see *Names the hub answers to* under [Accessing the hub from other devices](#accessing-the-hub-from-other-devices-lan)). Env: `ORCH2_ALLOWED_HOSTS`, names separated by commas or spaces |
| `--session-idle-timeout SECS` | 300 | Seconds a session with zero viewers lingers before teardown (`0` disables) |
| `--mobile-idle-timeout SECONDS` | `0` | Idle teardown when the last viewer was put to sleep by its browser: a phone or tablet, or a tab whose connection ended without it saying it was leaving (Chrome freezing or discarding it, the computer sleeping, the network dropping). `0` = never — a sleeping viewer is not one who left |
| `--config-dir PATH` | -- | Override `CLAUDE_CONFIG_DIR` (session/credential storage). Use to run under a different Claude account. Give the full path, or one starting with `~`. A relative path, here or in `CLAUDE_CONFIG_DIR` when this is not given, stops the launch: inside a project, `.claude` is the project's settings folder, which would quietly become a new, empty account |
| `--debug` | off | Print extra diagnostic messages |

## Slash Commands

Type these in the input box. Commands starting with `/` are processed by the orchestrator, not sent to Claude.

### Session

| Command | Description |
|---------|-------------|
| `/clear` | Start a fresh session (wipes context) |
| `/cls` | Clear the chat output area |
| `/history [N]` | Clear output and replay session history (last N records; default 2000) |
| `/cwd [path]` | Show current working directory, or switch to a new one and reconnect |
| `/rename [name]` | Set a custom session title — which is also the name other Claude sessions address it by (`ListAgents` / `SendMessage`), live and across reconnects, unless the session was given one with `--agent-name`. During a turn the new name takes effect when the turn ends |
| `/move` | Move this session to another Claude account **and/or another project directory**, and continue it in the same window. The conversation is copied under a new session id and **the original is stopped**. Its queued prompts, scheduled loop, agent name and `/resume-after-limit` setting come along, and so do its model and effort as `/model` and `/effort` left them, its own Claude Code binary, its `/bell` set and whether it thinks (`/thinking`): the copy does not fall back to the hub's. If the account it moves into cannot use its model, the copy switches to that account's default model on the first turn the API refuses, says so, and runs that turn again. Background tasks it was running cannot, and you are told which ones died. A usage limit the original was stopped by stays with its account: a copy in another account shows that account's state instead, which is its own limit if another session on it has hit one, and otherwise idle, and nothing is scheduled for the old account's reset. The whole session is copied, including its subagents' transcripts, the tool output it saved outside the transcript, and its `/rewind` backups. The original stays on disk, and the session list marks it as moved: clicking it opens the copy, and a smaller "open the original" link opens the original. Sending the original a prompt makes it a session of its own again, and the mark goes. Tick **Delete the original afterwards** to send it to the Recycle Bin instead. That waits until the copy is up, and the original is kept anyway if it has been opened again, if another Claude process has it, or if the copy holds fewer records; the copy's tab tells you which happened. The checkbox stays as you last left it, and the button says when this move will delete. A deletion a hub restart interrupted is finished when the hub starts again. If the move fails after the original has stopped, the original is reopened, and the copy that could not start is removed. Opens a picker: choose the account (the current one included, if you only want to change directory; an account outside your home folder is shown by its full path), then the destination directory and a name for the copy. Leave either as-is to change only the other. Directories Claude already knows about are offered as one-click fills, but any existing directory works |
| `/move <path>` | Same, with the destination directory prefilled |
| `/export [path]` | Save conversation as markdown |
| `/login [force\|console]` | Show sign-in status, or launch the Claude login flow. Automatically re-authenticates when the last turn failed with a 401; `/login force` re-authenticates even when it thinks you're already signed in (use this if you hit auth errors but it insists you're logged in). `/login console` signs the session's account in to an Anthropic Console account instead, billed per token to an API key the Claude CLI creates for it; see [Using an Anthropic API key](#using-an-anthropic-api-key). After you finish signing in the browser, it confirms the signed-in account by email and updates the status bar's **account** field, then prompts you to `/connect`. |
| `/logout` | Sign the active account out |
| `/apikey [off]` | Say whether this session has an API key of its own: the `ANTHROPIC_API_KEY` of the launch that opened it. `/apikey off` drops the key and reconnects the session on its account's own login. A key is never typed here; see [Using an Anthropic API key](#using-an-anthropic-api-key). |
| `/sign-out-all` | Sign out every browser that signed in to the hub with its external password (a lost phone, a borrowed computer), closing the connections they have open: each signs in again with the password. A browser that still remembers the password signs straight back in; to lock a device out for sure, change the password. Devices on your LAN need no password and are not affected. See [Accessing the hub from other devices](#accessing-the-hub-from-other-devices-lan) |
| `/connect` | Reconnect. If the browser↔server WebSocket has dropped (e.g. server restart), revives it client-side even after auto-reconnect has given up; if the socket is alive, reconnects the SDK bridge. Prompts typed while disconnected are queued and sent once reconnected. |
| `/resume [id\|title]` | Resume a session from any tab: an id anywhere on this machine, a title in this directory first and then in every directory and account (several sharing it are listed, to pick one by id). In the hub's own session, a session on its account switches in place; otherwise it opens beside, as the session list does, or goes to it if it is open. Without an argument, open the session picker |
| `/quit`, `/exit`, `/q` | Graceful exit |
| `/quit!`, `/exit!`, `/q!` | Force exit |
| `/interrupt`, `/i` | Stop the current turn |

### Info

| Command | Description |
|---------|-------------|
| `/help` | Show all commands |
| `/status` | Session info, cost, and usage |
| `/usage` | Plan limits: how much of the 5-hour and weekly limits the session's account has used, and when each resets (see *Plan usage* under Features) |
| `/debug` | Internal state diagnostics |

### Model & Behavior

| Command | Description |
|---------|-------------|
| `/model` | List available models and show current. The list is fetched live from the Anthropic API and refreshed hourly; if it can't be reached, a built-in fallback list is shown and labelled as such |
| `/model <name>` | Switch to a different model. Any model id works, whether or not it appears in the list. One the session's account cannot use (the API answers that it does not exist or that the account has no access to it) is let go of on the first turn it refuses: the tab says so, the session goes on on the account's default model, and the refused turn is run again |
| `/model auto` | Go back to the account's default model, the one Claude Code picks for it |
| `/models` | Alias for `/model` |
| `/effort [level]` | Show or set effort (`auto`/`low`/`medium`/`high`/`xhigh`/`max`). Any level is passed to the CLI as given; one it does not know it ignores, and the tab shows its warning, which lists the levels it does know, and the session goes back to `auto` |
| `/thinking [on\|off]` | Toggle extended thinking (API-level — reconnects) |

`/model`, `/effort` and `/thinking` take effect by reconnecting the CLI, and a
reconnect loses the harness's view of any **running background task** (the CLI's
task registry is in-memory and `--resume` does not restore it). So while
background tasks are running, these three are **applied when the tasks finish**
rather than immediately — you're told so, and `/connect` reconnects right away
if you'd rather not wait. Any reconnect that does orphan tasks now says which.

**Each session keeps its own model, effort, thinking and bell.** What `/model`,
`/effort`, `/thinking` and `/bell` set -- `auto` and `/bell none` included --
is remembered by the session's id, like its `/autocompact`: opened again from
the session list, after a hub restart or with `/resume`, it runs on them
again, not on the hub's `--model`, `--effort`, `--no-thinking` and `--bell`.
So does what a launch's own `--model`, `--effort` and `--bell` gave it, which
win over what it had; a launch without `--bell` leaves the session's bell as
it is. A trim, `/clear` and `/move` carry them. A session that never set one
follows the hub's. A
model the session's account cannot use, or an effort level the CLI does not
know, is remembered as `auto`, so the session is not refused again each time
it is reopened.

| `/show-thinking [on\|off]` | Show or set whether thinking blocks start expanded (display only, no reconnect) |
| `/verbatim-agent-reports [on\|off]` | Show or set whether each report a background agent makes is shown in the chat word for word, live and in the history when it is drawn again |
| `/bg-agent-messages [on\|off]` | Show or set whether what each background agent says is shown in its row of the background panel. Off drops what was kept, from every tab on the session |
| `/btw <question>` | Side question answered **while the session keeps working**. Forks the conversation (same context, new session id) into a second CLI, so the live turn is untouched and never sees it. Renders inline as a distinct side exchange. The fork cannot run Bash, Write or Edit, because it runs concurrently with a turn that may be mid-edit on the same files (the block is by tool name, so a write-capable MCP server from your settings would still be reachable). Its throwaway transcript is deleted once it answers. One at a time |
| `/graphify [path] [flags]` | Build a knowledge graph ([graphify](https://github.com/safishamsi/graphify)) |
| `/graphify explain <node>` | Explain a graph node + neighbors (runs directly, no LLM turn) |
| `/graphify path <A> <B>` | Shortest path between two graph nodes (quote names with spaces) |
| `/graphify diagnose` | Report multigraph edge-collapse risk in the graph |

### Talking to the other sessions on this machine

Several Claude sessions can now address each other **across accounts** — the
session registry was scoped per `CLAUDE_CONFIG_DIR`, so sessions under
different accounts were mutually invisible to one another. The registry, the
messages and the halts are the [agent-comms](https://github.com/inhahe/agent-comms)
package, which orchestrator2 requires (`requirements.txt`); it also works in
Claude Code sessions orchestrator2 does not run.

```
python -m agent_comms list                        # live sessions, all accounts
python -m agent_comms send "stop soon" --to lane-b
python -m agent_comms broadcast "tree is moving"  # everyone in this repo
python -m agent_comms halt "migrating to E:"      # ask everyone to stop
python -m agent_comms lift --id 7                 # lift halt 7: explicit, never a timer
python -m agent_comms lift --scope machine        # ... every machine-wide one
python -m agent_comms lift                        # ... nothing: lists the halts in force
python -m agent_comms check-halt --scope repo     # 0 = clear, non-zero = halted
```

(`python tools/agents.py …`, the old path, still runs the same command line.)

**If you used orchestrator2 before agent-comms became a package of its own,**
you may need to run `python -m agent_comms migrate-store` once. The store stays
where orchestrator2 created it, `%LOCALAPPDATA%\orchestrator2\agents.db`, and
goes on working there. But should a command warn that two stores exist, a halt
raised in one is not seen in the other: stop any hub still running the older
code, then run it.

Agents themselves need none of that: their existing `ListAgents` and
`SendMessage` tools now simply work across accounts. The registry the CLI uses
(`<config-dir>/sessions/*.json`) was per-account, so sessions under different
accounts were invisible to each other even though the peer transport — a named
pipe — is machine-global. orchestrator2 mirrors each live session's entry into
every config directory, which makes the tool description agents already have
("other local Claude sessions on this machine") true. Measured here:
`ListAgents` went from 1 peer to 4.

Agents can also raise and lift a halt through `RaiseHalt` / `LiftHalt`, which
appear in their tool list: agent-comms' MCP server, which orchestrator2 gives
every session it runs.

The commands above are the operator/script surface. Messages arrive at the
addressee's **next turn boundary**, as a queued prompt — never mid-turn, so
they cannot interrupt a half-finished edit. A halt is told the same way, once
to each conversation: a session `/clear`ed while a halt is up is told again.
If your accounts have agent-comms' hook installed, it leaves the sessions
orchestrator2 runs to orchestrator2.

`check-halt` is the enforcement half: a long job calls it before starting and
refuses if a halt is in force. Nothing tries to guess which jobs are expensive
— the job about to spend three hours is the one that knows, and it alone knows
where its safe abort points are. It is cooperative by design: a job that does
not check cannot be stopped.

Nothing lifts a halt on a timer, so a halt whose raiser has finished, or has
moved to another machine with its project, stays up until somebody lifts it,
and every new session is told to stop meanwhile. To make such a halt easy to
spot, the lobby shows a band for each halt in force, above the session lists:
who raised it, how long ago and why, and, when the raiser is no longer
registered as running on this machine, that nobody may be left to lift it.
**Lift** beside it lifts that one halt. The prompt each session receives
about a halt gives the same facts, and its commands work from whatever
project the session is in; the lift it and `check-halt` offer is
`lift --id`, which leaves any other halt in force.

A session's identity is a **name**, not something derived from its account or
directory: set it with `--agent-name` (or `ORCH2_AGENT_NAME`). The name belongs
to the one session that launch opens — also when the launch joins a hub that is
already running, and never to the other sessions a hub opens — and the session
keeps it when reopened from the lobby or after a hub restart. It is also the
name other Claude sessions see in `ListAgents`; a session without one is listed
by its title (`/rename`). Without `--resume`, a launch continues the most
recent session in its directory, so if that session already goes by a
**different** name (its agent name, or its `/rename` title if it has none), the
launch is refused rather than taking that name from it. The error says which
session the launch reached. To open a particular agent's session, or to rename
one on purpose, name the session with `--resume`. Use letters, digits, `.`,
`-` and `_` (`Lane-D`, not `Lane D`): the registry refuses anything else and
says so. If a session starts in a directory where several identities are
registered and none was given, it **refuses and lists them** rather than
guessing — adopting the wrong one would silently inherit another agent's
messages and halt state, and neither session could tell.

Sessions can carry free-form **labels** (`--agent-label lane=b
--agent-label role=reviewer`, repeatable), shown by `python -m agent_comms list`. Like the
name, they belong to the one session the launch opens and stay with it when it
is reopened. They exist
because a listing of names and start times meant one agent had to be identified
by elimination on a timestamp, and two sessions once claimed the same lane and
made the same one-line fix on different trees with nothing able to notice. The
registry never interprets a label — "lane" is your word, not its. `list` also
warns outright when two live sessions share a directory.

`python -m agent_comms status <id>` answers the question a bare "sent OK" cannot:
**queued** (nobody has been shown it — wait), **delivered** (it has been read;
silence now means read-and-not-acted-on — chase it), or **expired**. It also
records whether the addressee was even up when you sent it, since a message
queued for a restarting agent and one queued for an agent that never starts
look identical otherwise.

**A peer message is never the operator's instruction**, however it is worded.
A relay is unverifiable and reads the same whether it is accurate, a good-faith
misreading, or wrong. There is deliberately no way to mark a message
"operator-originated": such a flag would not be verifiable either, and would be
worse than nothing because it would look like authority.

`python -m agent_comms --self-test` exercises the whole thing (31 fixtures,
both directions of every rule).

### Display

| Command | Description |
|---------|-------------|
| `/collapse [on\|off]` | Toggle activity collapsing (tools, thinking, turn markers between messages) |
| `/autocompact [on\|off\|N]` | Show or set the session's auto-compact (see `--compact-at`). The CLI reads it only when it starts, so a change takes effect from the session's next turn, which restarts the CLI first; until then the answer also says what the CLI still has. Claude Code's own `/autocompact`, which changes its `autoCompactWindow` setting, is not reachable from here |
| `/max-context [off\|N]` | Cap context tokens |
| `/loop` | Show whether a self-paced wakeup loop is armed, when it next fires, and how many times it has been deferred because a turn was running |
| `/loop off` | Stop it (`stop`, `cancel`, `end` and `0` all work). Said to every tab on this session, since it changes what the session does next |
| `/loop on` / `/loop <seconds>` | Arm one yourself, clamped to the 60–3600s range the `ScheduleWakeup` tool documents (it tells you when it clamped) |
| `/resume-after-limit` | Whether this session carries on by itself once a usage limit that stopped it resets, and when it will |
| `/resume-after-limit on` / `off` | Turn it on or off for this session. On while a limit has the session stopped schedules the resume at once (even when the reset is long past); off cancels a pending one, or one already on its way |
| `/recycle` | Report CLI subprocess memory, threshold and recycle count |
| `/recycle now` | Recycle the CLI subprocess immediately (waits for a quiet moment if busy) |
| `/recycle off` / `/recycle on` | Disable recycling for this session / restore the `--cli-recycle-at` default |
| `/recycle <GiB>` | Set this session's recycle threshold |
| `/bell` | Show current bell events and usage |
| `/bell <events>` | Ring on ONLY these events (replaces current set) |
| `/bell all` / `/bell none` | Enable every event / disable the bell |
| `/bell +<event>` / `/bell -<event>` | Add or remove a single event from the current set |
| `/mcp` | List configured MCP servers with connection status and tool counts |
| `/mcp tools [server]` | List the tools each MCP server provides (optionally one server) |
| `/mcp auth <server>` | Sign in a remote server that shows *needs auth*: posts a sign-in link, then says when the server is connected (see *Remote servers that need a sign-in*) |
| `/mcp callback [server] <address>` | Finish that sign-in from a browser on another device: the address of the `localhost` page it ended on |
| `/mcp reconnect <server>` | Reconnect a failed / disconnected server. It also picks up a sign-in made elsewhere, such as in a plain `claude` on the same account |
| `/mcp enable <server>` / `/mcp disable <server>` | Enable (reconnect) or disable (disconnect) a server |
| `/queue [N\|send\|drop N\|clear]` | Manage queued prompts |

## Theme System

All UI colors are defined as named tokens. Override them via a `theme.conf` file placed next to `server.py`, or use the built-in settings page.

### Theme file format

Create `theme.conf` in the orchestrator2 directory:

```ini
# Custom colors
bg = #1e1e2e
accent = #cba6f7
green = #a6e3a1
red = #f38ba8

# Tokens can reference other tokens
user-label = $cyan
tool-name = $blue
```

- Lines starting with `#` are comments
- Format: `token-name = value`
- Values: hex colors (`#rgb`, `#rrggbb`, `#rrggbbaa`), `rgba(...)`, `transparent`, or `$token-name` references
- Only non-default tokens need to be listed

### Built-in presets

- `default` -- dark theme with ANSI terminal colors
- `solarized-dark`
- `monokai`
- `github-dark`
- `light`

### Color tokens

There are 70+ configurable tokens organized into groups:

**Backgrounds** -- `bg`, `bg-panel`, `bg-chat`, `bg-input`, `bg-msg-user`, `bg-msg-assistant`, `bg-tool`, `bg-tool-hover`, `bg-modal`, `bg-status`, `bg-code`

**Text** -- `text`, `text-dim`, `text-bright`, `text-muted`

**Palette (ANSI)** -- `green`, `green-dim`, `red`, `red-dim`, `yellow`, `yellow-dim`, `cyan`, `blue`, `purple`, `accent`, `accent-dim`

**Borders** -- `border`, `border-light`

**Messages** -- `user-label`, `user-border`, `assistant-text`, `system-text`, `system-warning`, `system-error`, `system-done`, `system-waiting`, `turn-marker`

**Tools** -- `tool-name`, `tool-summary`, `tool-duration`, `thinking-color`

**Panels** -- `panel-title`, `panel-count-bg`, `panel-count-active-bg`, `todo-pending`, `todo-in-progress`, `todo-completed`, `todo-done-text`

**Status indicators** -- `indicator-idle`, `indicator-working`, `indicator-waiting`, `indicator-done`, `indicator-error`, `indicator-connecting`, `indicator-bg-wait`

**Icons** -- `icon-running`, `icon-complete`, `icon-error`

**Diff viewer** -- `diff-changed-bg`, `diff-changed-char`, `diff-changed-text`, `diff-del-bg`, `diff-del-char`, `diff-ins-bg`, `diff-ins-char`, `diff-gap-bg`

**Input** -- `send-btn-bg`, `interrupt-btn-bg`

**Modal / scrollbar** -- `modal-backdrop`, `scrollbar-thumb`, `scrollbar-hover`

## Architecture

```
server.py          FastAPI app, WebSocket, startup/shutdown
sdk_bridge.py      SDK connection, worker loop, message dispatcher, auto-continue
state.py           Mutable session state, status/panel serializers
config.py          Config dataclass, argparse, constants
commands.py        Slash command parsing and dispatch
plan_usage.py      /usage: fetches the account's plan limits
session.py         Session discovery, JSONL parsing, history replay, export
tool_manager.py    Tool-use/result rendering helpers
theme.py           Color token system, theme file I/O, CSS generation

static/
  index.html       Page structure
  styles.css       Base styles and CSS variables
  app.js           WebSocket manager, sidebar resize, modal
  chat.js          Message rendering, tool collapse, diff viewer
  status.js        Status bar updates
  panels.js        Sidebar panel rendering
  diff.js          Side-by-side diff computation
  usage.js         /usage: draws the plan limits in the modal
  vendor/          markdown-it (MIT), which renders the model's markdown
```

### Key flows

1. **Startup**: `server.py` lifespan -> `parse_args()` -> `init_state_from_config()` -> find/resume session -> `SDKBridge.start()` -> `worker_loop`
2. **Browser connects**: sends `status_update`, `completion_list`, then session `history`
3. **User message**: browser -> WebSocket -> event queue -> `worker_loop` -> SDK turn -> streamed results back via WebSocket
4. **Turn end**: every completed turn returns control to you -- there is no auto-continue loop (removed 2026-08-14; see `resolved-issues.md`). Background tasks still running park the session until they drain

## License

MIT
