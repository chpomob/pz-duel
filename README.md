# PZ Duel

*English — [version française](README.fr.md)*

> ⚠️ **Concept prototype — no qualifying phase-4 two-player round has been verified yet.**
> The servers, mod and contract have been tested against the real game on Linux. The complete phase-4
> flow with two players and real Windows desktop play still require verification.
> No new real-duel evidence is claimed for phase-5.

A local referee links two separate Project Zomboid games. **The duel rules determine how
your actions affect your opponent’s world.** With the Pression preset, three builds in two
minutes followed by a kill within 30 seconds send a horde to the other player.

Think of it as a Tetris-style duel transposed to survival: each world is its own board, and the only
thing that travels is the consequence of what you do on yours.

## Where the idea comes from

The concept — two separate Project Zomboid games linked so that each side's actions become threats on
the other — was described by **Harumate**, a French Project Zomboid streamer, on his channel:
[twitch.tv/harumate](https://www.twitch.tv/harumate). This repository is an independent
implementation of that idea, not affiliated with him; the idea itself is his.

## How it works

```
        ┌──────────────┐                      ┌──────────────┐
        │   PZ server  │  out (JSONL)         │   PZ server  │
        │      A       │ ─────────┐   ┌────── │      B       │
        │  world A     │          │   │       │  world B     │
        └──────────────┘          ▼   ▼       └──────────────┘
                              ┌──────────────┐
                              │   Referee    │  relation table
                              │   (Python)   │  clock, score, journal
                              └──────────────┘
```

- The `duelcore` mod runs on each server, captures what happens there and **publishes** atoms
  (`zombie_kill`, `damage_taken`, `build`, `player_death`…).
- The referee reads those atoms, applies a configurable **relation table**, and writes commands into
  the opposing world (`spawn_pop`, `hurt_supply`, `weather_rain`…).
- No connection between the two players, no mirrored world: two separate saves, hence different loot
  and vehicles. Fairness lives in the rules and the starting conditions, not in identical worlds.

## Streaming a duel

[One-page quick start](docs/quickstart.md) · [Windows beta v0.1.0-beta.4](https://github.com/chpomob/pz-duel/releases/tag/v0.1.0-beta.4)

Prepare the duel off air. Enable **Streamer mode** and check the green indicator before capturing
the page. Players appear as A and B. Access details, QR codes, paths, logs and detailed errors
stay hidden. The host can still control the start. In referee mode each player has a separate
copy button. Treat copied links and codes as secrets and send them over separate private channels.
Stop capture before confirming that you want to reveal the setup again. The browser remembers
this preference for the local address when storage is available. Check the indicator on each visit.

The setting covers the rendered page only. Keep game menus, the launcher, notifications, clipboard,
developer tools and other windows out of capture.

**Export diagnostics** downloads `pz-duel-diagnostics.json` in either mode. The report summarizes
the last known state, startup steps, server status, probes and scores. A `recent_state` value of
`false` means the last service reading is missing or at least ten seconds old. It excludes names,
addresses, passwords, invitations, paths, free text and raw logs. No upload takes place.
Review the report before sharing.

## Getting started on Windows

> ⚠️ CI tests the Windows executable. A complete two-player round on this version still needs
> verification on real Windows desktops. See the [known limits of phase 2](docs/campaigns/phase2/limites-connues.md).

You never need a terminal. Both players need Project Zomboid **42.23.0 or newer** from Steam, on Windows.
Use the same game version on both computers.

**Upgrading to beta 4?** Close the game and the previous PZ Duel. Open beta 4, click
**Install mod** under **Setup** if prompted, then send a new invitation. Starting weapons and
vehicle kill detection require the updated DuelCore mod.

The host runs both servers and needs about 6 GB of free RAM. Nothing else to install: PZ Duel starts the two servers with the JRE the game
ships (`jre64\bin\java.exe`) and uses `StartServer64.bat` when that script is present.

### Host

1. **Download** `pz-duel.exe` from the [Releases page](https://github.com/chpomob/pz-duel/releases).
   There is nothing to install.
2. **Double-click it.** The file is not signed, so **SmartScreen** may show "Windows protected your
   PC". Click **More info**, then **Run anyway**.
3. **Check the Setup card** in the page that opens. For any line marked ✕, use the button offered:
   `Install mod`, `Choose folder` or `Check again`.
4. **Start a duel**: `Configurer un duel`, pick a preset, adjust the settings if you want (see
   [Settings before the start](#settings-before-the-start)), then `Launch duel`.
5. **Answer the Windows Firewall prompt.** Windows may ask whether PZ Duel or the game's server can use
   the network: click **Allow access**. PZ Duel cannot do this for you. If you dismissed the prompt,
   your guest will not get in: open *Windows Security*, *Firewall & network protection*, *Allow an app
   through firewall*.
6. **Invite your opponent** from the lobby: `Copy link`, or `Save launcher` to get
   `pz-duel-join.bat`. By default the launcher asks nothing: your guest runs it, it prepares the mod,
   waits for the common go, then installs the mod and opens the game on the duel.
   **That file contains the server password**: send it through a private channel, and delete it
   after the game. Nothing checks it either: see
   [The launcher code](#the-launcher-code-optional-off-by-default) for what that leaves unprotected.
   If you ticked *Check the launcher code (paranoid)* before launching, the lobby also shows a
   **verification code**: **read it aloud** to your guest, by voice, **separately from the link**,
   never in the same message as the link or the file. It is the only protection against a file
   replaced on the way. The lobby then shows two different secrets, each in its own block: the
   **launcher code** (the start of the `.bat`'s SHA-256), that the guest types when their launcher
   asks for it, and the **server password**, only for a guest who types the address by hand in
   Project Zomboid. **The launcher code is not the server password**: typed into the launcher, the
   password is refused (`This is not the code of this file`).
   The lobby card reads top to bottom in the order you use it: **one primary button** (what you do
   now), then, when the option is on, the **launcher code** in large type (what you read aloud —
   click it to copy it), then the link with `Copy link` and `Save launcher` (what you send). The QR
   code is folded away behind
   *Show the QR code (phone)*: it only helps a phone. The invitation token is no longer shown.
   Click `Ready` to record your readiness and wait for the common go; the detailed
   [readiness and recovery flow](#readiness-go-and-recovery-phase-5) below applies to both players.
7. **Leave with `Quit`** in the page. If you just close the browser tab, PZ Duel closes by itself
   once nobody has looked at it for `idle_quit_s` (120 s by default, set in `service/runtime.json`;
   `0` turns it off): closing the tab is enough to start that countdown. It **never** happens during
   a launch or a duel — from the checks (`preflight`) to the end of the lobby, then countdown and
   match — even with no tab open: the first real duel was cut short in `preflight` for want of a tab.
   It only fires at rest, after a duel, or on an error screen; the countdown starts over, whole, when
   a duel or a launch ends. An open page keeps PZ Duel running, even in the background, unless the browser puts the
   tab to sleep: then, in the last 30 s, the page warns that PZ Duel is about to close for want of
   anyone watching, and a click anywhere in the page is enough to stay. It closes the same way as
   `Quit`: servers stopped and, if ports were opened, their mappings removed from the router.

If `Launch duel` ends on an error, use `Try again`. If the screen tells you to, quit and reopen PZ Duel.

**Where the files are.** `pz-duel.exe` is a single file: at every launch it unpacks what it carries,
mod included, into a temporary folder `%LOCALAPPDATA%\Temp\_MEI…\`, deleted when it exits normally (a
forced stop can leave it behind). That copy is not the mod the game uses. `Install mod` copies it to
`%USERPROFILE%\Zomboid\mods\duelcore`: that is the installed mod, the folder the game loads.
`%LOCALAPPDATA%\PZDuel` only holds PZ Duel's log (`pz-duel.log`), the `matches` folder and the
single-instance lock (with the port it listens on).

### Guest

1. **Get the `.bat`** on the Windows PC that has the game: open the host's link there, or save the file
   the host sent. The link only works while the host is in the lobby. Scanning the QR code with a phone
   puts the file on the phone, where it is no use.
2. **If the host announced a launcher code, check the file before opening it.** The code is an
   option, off by default: without one there is nothing to compare, nothing proves the file is the
   one the host made, and you go to step 3. With one, ask the host for the verification code they
   read aloud. In the folder that holds the file, right-click an empty spot, choose **Open in Terminal** (on Windows 10,
   hold Shift while right-clicking to get the same kind of window), and type
   `certutil -hashfile pz-duel-join.bat SHA256`. **Do not open the file if the result does not start
   with that code**: it was replaced on the way. Delete it and ask the host for a new one.
3. **Only then, double-click `pz-duel-join.bat`.** **SmartScreen** may warn here too: **More info**,
   then **Run anyway**. Only do this for a file from someone you trust. By default it asks nothing.
   If the host announced a code, it asks for the code again: type it, then press Enter; in that
   case, a launcher that does not ask for it was replaced.
4. It finds the game, validates/stages the mod, records readiness and displays waiting for the host
   outside the worlds. After go, it installs the mod, starts the game connected to the host, and
   waits a few seconds to check that the game keeps running. If it cannot find the game, it asks
   for the folder. If anything fails, or the game closes at once, your existing mod is put back as
   it was and the window stays open long
   enough to read why: 30 seconds by default, until you press a key when the code is on. When
   it succeeds, the `duelcore` mod it replaced is not deleted: it is kept in
   `Zomboid\duelcore.previous`, in your user folder, and the window says how to go back to it.
   After an interruption, also check the `Zomboid/.duelcore-<id>/previous` path printed by the
   launcher. Close the game before restoring this copy to `Zomboid/mods/duelcore`.
5. **Delete `pz-duel-join.bat` after the game**: it contains the server password.

### Readiness, go and recovery (phase-5)

In host mode, click **`Ready`** even if the guest is not connected. It checks the local game and
installed mod, then records side A's readiness. The button becomes `Waiting for opponent readiness`,
then `Starting the game` after the common go. In referee mode the operator sends a separate invitation
to A and B, watches both readiness states and handles exceptional approvals; there is no local launch
(`no_local_player`).

New phase-5 launchers, **with and without code verification**, find the game and validate/stage the
mod, submit readiness, then visibly wait outside the worlds for the service's go. No supported path
runs `+connect` before authorization. The optional SHA-256 check stays off by default; when enabled,
a wrong code is refused before installation, readiness or launch. Readiness, permission to launch,
a running process and an observed connection are separate facts.

The countdown starts only when **both players are currently observed connected**, the common go is
issued, current invitation/start authority is valid, contract/probe checks pass and no decision is
pending. Presence and start authority are checked again **before entering running**. Go releases both
paths; it cannot make loading times identical.
**Once a player connects, their world runs and can injure them before countdown.**
`PauseEmpty=true` pauses only an empty server: there is **no injury protection** for a connected
player, during arrival or countdown. The old movement/health/time hold has been removed. Completion
clears active timing; a countdown disconnect still requires current presence but opens no new arrival
window and authorizes no replacement launch.

Defaults in `service/runtime.json` (the service computes remaining time with its monotonic clock):

- `go_timeout_s` = `120 s`: two independent 120-second informative windows, readiness from playable
  lobby opening and arrival from the unique go. Opening a launcher later does not start a new readiness budget.
- `go_poll_s` = `1 s`: saved start-status polling interval.
- `go_request_timeout_s` = `5 s`: saved limit for each readiness/status request; separate from UPnP's timeout.
- `guest_wait_s` = `900 s`: independent guest attempt, default also when absent, maximum `3600 s`.
  Configuration accepts finite numbers with `0 < guest_wait_s <= 3600`, including fractional seconds
  (for example `0.05`); booleans and nonnumeric values are rejected, both on load and when injected.
- `countdown_s` = `3 s`: countdown after the connection and start checks above.

During an active window the lobby displays service remaining seconds; after expiration it displays
`Still waiting` with the **current** missing readiness or connections. The timeout fact preserves the
sides missing at expiration, but expiration alone is not degradation, creates no pending decision and
does not revoke current authority. When both sides have effective readiness and no bypass is pending,
late readiness automatically permits the unique go;
go at 150 seconds opens arrival until 270 seconds. Late connections progress automatically when the
checks above pass: no host decision is required for normal late progress. Further waiting never
requires another host decision. An expiry **does not recall** a client launch already authorized.

`Cancel start` stays available throughout readiness and arrival, before and after expiration.
`Continue in degraded mode` is exceptional: under `Force readiness`, the host can force only missing
readiness in the current lobby after its deadline, without fabricating explicit readiness. It records
`continue` with cause `timeout_continuation`, phase `readiness` and the sides missing **at the decision**.
A forced start stays degraded even if everyone became ready late; any pending bypass still needs its own approval.
The host must approve each pre-go bypass separately before any readiness force. The force does not
renew timing, bypass the two-connection prerequisite or emit a second go. In particular,
arrival continuation is unavailable and cannot renew the window. It never issues another go or repeats a service-managed client launch.
Non-applicable or stale continuation is refused without a continuation fact or decision mutation.

A manual join or pre-phase-4 (**legacy**) launcher can connect early. The service accepts the
connection without kicking solely for bypass, and retains a per-side `legacy_bypass` degraded cause.
Before go it blocks supported launches pending that side's explicit approval, even with two explicit readiness signals
and regardless of expiration. `Approve bypass for side A` (or B) labels the pending approval above
`Continue in degraded mode`. Approving bypass counts that side as implicitly ready only while connected,
leaves explicit readiness unchanged and does not reset the **original readiness deadline**.
A post-go bypass is recorded without approval: a side observed connected without actual go delivery
has no pending decision, including after arrival expiration. It keeps other current invitation authority
and connection-based progression, without a new go or renewed arrival interval, and cannot authorize a duplicate local launch;
a connection after actual go delivery is not a new bypass. Real forced/bypass causes persist through
the match and remain in its journal; ordinary delay creates none.

The guest budget, polling interval and request timeout are saved in the generated invitation.
One attempt starts immediately before readiness submission, after successful local preparation and
any optional code check, and covers the POST, status requests and intervening waits. The first status GET is immediate
after a successful readiness response if budget remains. Each later GET waits at least the saved
`go_poll_s` after the preceding status response. Every request is bounded by the saved request timeout and remaining attempt budget;
service timing, response timing, polling count and wall-clock changes cannot extend the attempt.
New launchers continue through valid expired-but-pending replies and launch once only on current valid
authorization received before their local limit. They display waiting for the host, not a service-window launch cutoff.

On local limit exhaustion, a **network failure**, HTTP error or invalid response, the launcher explains
why and does not launch: check with the host, then reopen the **same current-lobby file** to retry with
a new independent attempt while that invitation remains valid. Readiness submission is idempotent.
Cancellation, end, failure, shutdown or replacement invalidates the invitation: request the **new file and optional code**.
An incompatible service also requires a service update and new file; do not use a malformed or replaced file.

Older gated phase-4 files and callers omitting selection keep limited compatibility: old phase-4 files retain the fast path
on valid authority before expiration, but refuse an expired active window or invalid invitation.
Expiration is assessed per active phase: a fresh arrival window after late go can authorize a
still-polling or retried old file. However, an exited invocation is never resumed automatically, and
pre-phase-5 files do not support the extended guest wait. Ask for a newly generated file to get that budget.

On **every rematch**, download and send the newly generated phase-5 file and optional code for each remote side.
Invitation authority, file bytes and optional verification code refresh, even with **retained game credentials**.
Old phase-4 files refuse the ended lobby; old phase-5 files also cannot authorize the replacement lobby.
Only legacy files/manual joins can reuse those credentials while address/ports still match, with the
bypass handling above. Re-entering an old password on a new duel cannot revive an ended invitation.

Local controls and their API actions (decision labels appear above `Continue in degraded mode`):

| Control / decision | Request | Action |
| --- | --- | --- |
| `Ready` | `POST /api/action` | `ready` |
| `Force readiness` / `Continue in degraded mode` | `POST /api/action` | `continue_start` |
| `Approve bypass for side A` / `Continue in degraded mode` | `POST /api/action` | `continue_start` |
| `Approve bypass for side B` / `Continue in degraded mode` | `POST /api/action` | `continue_start` |
| `Cancel start` | `POST /api/action` | `cancel` |

The page sends `lobby_id` to identify the current start. For `continue_start`, also send
`decision` with the value of `pending_decision` or, to force missing readiness,
`{"cause":"timeout_continuation","missing":["B"]}` with the current list of missing sides.
The service refuses stale decisions. Once connected, a guest cannot launch a second client
from the invitation. If local process creation fails, the host can use `Retry launch`.
During countdown, a stale presence suspends the start. The page identifies the missing side
and offers `Cancel start`.

For API users: protected `POST /api/action` action `ready` records local readiness; compatibility
`open_game` uses the same host gate. `continue_start` performs only the applicable exceptional approval
or readiness force; `cancel` cancels waiting in either phase. Invitation-scoped `POST /<token>/ready`
requires exactly `side` and `lobby_id`; `GET /<token>/start` has no body. Neither offers host continuation.
New launchers send one `X-PZDuel-Start-Contract: 2` on both readiness and status operations. A caller
omitting selection receives the legacy 18-key shape; contract 2 has 19 keys including `deadline_expired`.
Other or duplicate selectors are refused. Selection grants no authority: token, side, lobby, route,
HTTP method/body limits and cancellation/replacement checks remain mandatory. Validators reject inconsistent
identity, shape, types and authority; `remaining_s = 0` can authorize arrival only with valid current contract-2 authority.
Legacy replies hide go/authorization during an expired active window, keep `timeout_latched = false`
and `timeout_missing = []`, and do not count a concealed go as delivered.
Readiness POST and status GET responses can both deliver go: a response with `launch_authorized = true`
and go counts as actual delivery for bypass detection, including the readiness POST that issues go.
Phase-5 launchers ignore go in the POST response and require a confirming status GET before launching;
older phase-4 launchers and API callers can act on the POST authorization.
`/api/state` exposes the 17 common fields, with A/B maps for explicit/approved implicit readiness and
current presence, plus `lobby_id`, phase, go, deadline, remaining time, expiration, false compatibility latch,
timeout missing-side snapshot, pending decision, `degraded`, persistent degraded causes, eligibility and polling/request settings.
The guest-only fields are `side` and `launch_authorized`. Readiness, go, timeout, bypass and exceptional
continuation transitions are journaled without invitation secrets; polling does not repeat them.

### The launcher code (optional, off by default)

The launcher code is the start of the SHA-256 of the `.bat`, read aloud by the host and compared by
the guest. It is **off by default**: for a one-off duel between two people who talk to each other,
dictating sixteen hexadecimal characters costs more than the server password of a single game is
worth.

- **To turn it on:** tick *Check the launcher code (paranoid)* on the start screen, next to
  *Who plays*. Through the API: `"launcher_check": true` in the body of
  `POST /api/action {"action":"start", …}` (`false` when absent). `/api/state` reports what was
  kept under `config.launcher_check`, and a rematch keeps it.
- **What it protects, when on:** a file **replaced** on the way (the link is plain `http://`). Only
  the `certutil` comparison made *before* opening the file stops an attacker; the question the
  launcher asks is inside the file, and a replaced file simply leaves it out.
- **What it never protects, on or off:** an **intercepted** link or file. Whoever gets it holds the
  address and the server password: they can start the game and connect in the guest's place. The
  code does nothing about that; only a private channel does.
- **What is lost when it is off:** everything above. Nothing compares the file to the one the host
  made. **A replaced file runs**, on the guest's PC, with the guest's rights, and nothing in the
  lobby or in the launcher will say so. The lobby shows no code, only the link, `Copy link`,
  `Save launcher`, the server password for a manual join, and one sentence: the file contains the
  server password, send it through a private channel and delete it after the game.

### What the player sees in the game

> ⚠️ **Not yet observed in the game.** The floating text is tested on the real Lua of the mod,
> outside the game, against the method signatures read in the game's jar. Nobody has checked on
> screen yet that it shows up, that it can be read at a glance, nor that it does not hide the
> action. The earlier channel, `servermsg`, was checked in a real session (15 Nov): the command
> answers `Message sent.` and **nothing appears on the player's screen**.

During a duel nobody watches the page, and the guest never sees it. So PZ Duel says what matters
inside each player's game, as **floating text above the character** — the one the game uses for
experience gains. It shows in the middle of the action, without opening the chat. Each server has
a single player: what is said there is read by that player only.

- **While waiting for the opponent**: "PZ Duel: waiting for your opponent. Your world is running.",
  said again every 45 s.
- **At the start**: the opponent, the length, and the basic rule when it is a simple one ("Duel
  against naylo: 25 min. 1 kill = 10 zombies on them.").
- **When zombies are sent to you**: "naylo sends you 30 zombies! You 12 - 9. 18 min left".
  Sendings add up: at most one announcement every 10 s per player, sent when the command leaves,
  so before the spawn warning runs out.
- **A medical crate** dropped near you, and **the time left** at 10, 5 and 1 minute.
- **At the end**: won, lost, draw or void match, with the reason ("naylo died") and the score. If
  an announcement was shown during the duel, the servers wait 8 s before closing, time enough to
  read it; `Quit` or `Annuler` cut that wait short.

Each kind of announcement has its colour (waiting, start, zombies received, crate, time mark,
end). A text is **80 characters at most**, without accents: floating text is read in a second and
a half, and nothing guarantees how an accent is encoded on its way to the screen. A long nickname
is cut to 16 characters. The detail stays on the page and in the match journal.

**How it travels.** The service decides each announcement and writes an `announce` command in the
match's command queue; the mod relays it to the player's game; the client part of the mod
(`media/lua/client/DuelHud.lua`) shows it and answers. That client file does nothing until such a
message arrives: outside a duel the mod stays inert.

**If the game cannot show it.** When the mod does not declare the `hud` capability, or when the
player's game answers that it has no floating-text function (`no_hud_api`), the announcements of
that side fall back to the game's server message (`servermsg`, over RCON). **That only writes in
the chat, which nobody reads during a duel**: the lobby says so in red, with the reason, and the
page logs keep the line. An announcement in the chat beats none, as long as nobody pretends it is
visible.

An announcement that cannot be delivered (busy server, silent client, silent RCON) is lost with
no consequence: it touches neither the score, nor the journal, nor the replay.

Settings, in `service/runtime.json`, key `announce`: `enabled` (`false` turns everything off),
`lang` (`fr` or `en`), `wave_gap_s` (10), `waiting_repeat_s` (45, `0`: said once), `end_notice_s`
(8, `0`: no wait). An invalid value turns the announcements off and says so in the page logs; it
never refuses a duel.

### Two guests (referee mode)

The PC that runs PZ Duel does not have to play. In `Configurer un duel`, **Who plays** offers
`Me and a guest` (the default, everything above) or `Two guests: this computer only hosts and
referees`. The choice travels in the start request (`"mode": "host"` or `"referee"`) and reads back
in `/api/state` under `config.mode` (the top-level `mode` already says simulated or real). A rematch
keeps it.

In referee mode:

- the lobby shows **two complete invitations**, *Player A* and *Player B*, each with its own link,
  `Save launcher` (`GET /api/invite/launcher?side=A` or `?side=B`; without `side`, B), server
  password and, when [the launcher code](#the-launcher-code-optional-off-by-default) is on, its own
  launcher code. Send each one to its player, and read each code aloud to its own player only;
- there is **no game button**: nobody plays on this computer, and `open_game` answers
  `refused, reason: no_local_player`;
- `Open ports` opens **six** mappings, three per side, all described `PZ Duel`: B's as before
  (49271 and 49272 UDP, 49280 TCP by default) and A's, ten lower (49261 and 49262 UDP, 49270 TCP),
  towards A's game ports and A's own share listener (`share_port` + 1, 17281 by default). A failure
  on A is shown on its own line and leaves B's mappings in place;
- **side A's server password goes into A's invitation.** In the default mode it is the host's own
  access and never leaves the machine; in referee mode it is a player's access, like B's;
- the first guest's world keeps running while they wait for the other: they can move and remain
  exposed to the game's dangers. The countdown waits for both players and the completion of the
  start checks.

### Playing over the Internet

On the same local network, there is nothing more to do. Otherwise the host forwards these ports on
their router to their PC:

- ports **17271** and **17272** in **UDP**, to play;
- the share port **17280** in **TCP** for downloads and start coordination. The launcher
  contacts the service even if you send the `.bat` by message.

Then enter your public address in the lobby, under *Public address*, and click `Use this address`
before sending anything. PZ Duel cannot test that address, and it provides no relay.

#### Open ports from the lobby (UPnP)

If your router supports UPnP, the lobby of a real duel can open these ports for you. It never does so
on its own: only when the host clicks the button under *Public address*. Before the click, the button
names what it will open and for how long, for example
`Open ports 17271/UDP, 17272/UDP, 17280/TCP for 2 h`. It asks for exactly three port mappings and
nothing else: 17271 and 17272 in UDP, to play, and the share port 17280 in TCP, for the link. No port
range, no DMZ, no other port.

- **The lease and its expiry.** Each mapping is opened for a bounded lease (2 h by default, never
  more). After a successful opening the lobby shows `Ports … are open until` followed by the expiry
  time. A duel lasts at most one hour, so if you stayed long in the lobby since the click, click again
  before launching. Same thing at a rematch: the next lobby does not open anything by itself. Clicking
  again on the same router replaces its three mappings, it does not add new ones. If, between two
  clicks, your PC moved to another network and so to another router, the second click opens three
  mappings on that router too: those of the first router are not replaced, they stay there until
  PZ Duel exits cleanly and removes them, or until their lease runs out.
- **No automatic renewal.** PZ Duel never extends the lease without you. When it runs out, the router
  removes the mappings.
- **Closing.** The mappings are removed when PZ Duel exits cleanly, with `Quit` or when it closes by
  itself after `idle_quit_s` with nobody watching. There is no separate
  button to close them. If PZ Duel is killed or crashes, only the lease bounds them: they stay open on
  the router until it runs out.
- **The public address.** The router also reports its public address. When it is a real public
  address, the lobby shows `Public address read from the router:` and puts it in the *Public address*
  field, unless you already typed something there. It is only a suggestion: click
  `Use this address` yourself, as above. The address stays on your PC: it is not written to the match
  journal or the logs.
- **A non-public address.** If the router reports an address that cannot be reached from the
  Internet (a private address, or one from the `100.64.0.0/10` shared space), the lobby says so and
  proposes nothing. Your router is itself behind another router (double NAT) or your provider shares
  one public address between customers (CGNAT, carrier-grade NAT). The ports may be open on your
  router, but a guest outside your network will likely not get in through it: ask your provider or
  open the ports on the upstream router.
- **When it fails.** If no compatible router answers, or the router refuses, the lobby shows
  `Ports could not be opened automatically` with the reason, then the manual instruction: `Open these
  ports by hand in your router's settings and forward them to this computer`, followed by the three
  ports and protocols. Do that as described above, then enter your public address. A failed opening
  never blocks the duel: you can still launch it.

#### French routers and the high port range

French routers (Freebox, SFR, Bbox; Livebox with a shared IPv4) reserve the ports below 49152: a
Freebox answers `718 ConflictInMappingEntry` to any UPnP request under 49152, even on a free port.
So PZ Duel does not ask the router for 17271, 17272 and 17280: it opens **external** ports in the
high range, by default **49271/UDP, 49272/UDP and 49280/TCP** (`upnp_ports.external_ports` in
`service/runtime.json`), and forwards them to the ports the game keeps listening on (17271, 17272,
17280). If the router still answers `718`, PZ Duel tries once more with three ports from
`upnp_ports.fallback_range` (49152-50175 by default), never more; a port in that range already
used by another device on the router is skipped, never overwritten. Once an opening was tried, the
invitation, the link and the `.bat` carry the external ports really opened. If your router refuses
anyway, the lobby shows the correspondence to type in by hand: `49271 -> 17271/UDP`,
`49272 -> 17272/UDP`, `49280 -> 17280/TCP`. A configured external port under 49152 is accepted but
the lobby warns that most French routers will refuse it. If the address you entered, or the one the
router reports, is private or shared (`10.0.0.0/8`, `100.64.0.0/10`, `192.168.0.0/16`…), the lobby
says so above the button: no port forwarding will make the duel reachable from the Internet.

### Never share the `.bat` publicly

**Do not post or distribute the `.bat`.** It holds your address and the password of the guest's server,
so anyone who has it can join. Send it to your opponent only, in a private message.

### Settings before the start

`Configurer un duel` shows every setting, flat, in two blocks: **Monde** (written to the servers'
`SandboxVars`) and **Règles** (applied to the played preset). No file to edit. The page knows no
setting: it reads the catalogue served by `GET /api/settings` (`?preset=` gives that preset's
defaults), and `Valeurs par défaut` puts them back.

- **Monde**: base population (`Zombies`, 1 Hardcore … 6 None, default 5 *Faible*, with the
  `ZombieConfig` multipliers, the ones a dedicated server reads), zombie sight, hearing, strength,
  toughness (default *Normaux*), cognition, memory, infection (unchanged: blood and saliva), start
  hour (9 h), start month (July), day length (4 h, 15 min to 4 h), and **Monde neuf** (on by default).
- **Règles**: zombies per kill (10, up to 30), type of zombie sent (*Policier* by default), sprinters
  (3%), pop distance (12–20 tiles), aggressiveness (0.6), spacing (4), warning (6 s), healing crate on
  injury (on), match length (25 min).
- **Arme de départ** (`start_weapon`, starting weapon) defaults to *Aucune* (none). Choose a
  crowbar, baseball bat, hunting knife, hammer, hand axe, axe, nightstick or machete. Each player
  gets the same weapon on the ground at their feet when they first spawn, before the countdown.
  Reconnecting or restarting a server during the duel does not give out another weapon.
- **Compter les kills en véhicule** (`count_vehicle_kills`) is off by default. If the player
  is driving or riding in a vehicle when the zombie dies, the kill awards no points, sends
  no wave and does not advance combos. Enable this option to count those kills as usual,
  including collisions and shots fired from a vehicle.
- **Type of zombie sent** (`zombie_outfit`): a list of outfits for the zombies sent to the opponent —
  coloured shell suits (pink, blue, green, teal, black), hazmat suit, inmate, fireman, police, doctor,
  nurse, prison guard, then the stripper costumes (the last one, *nue*, is labelled as not advised on
  stream). The outfit applies to the first target, waves, sprinters and hordes. If the game registry
  lacks the police uniform, the default falls back to *Aléatoire* and the game picks each outfit.
  The value must be exactly one of the list: anything else refuses the start, and the message gives
  the key and the accepted list. The name asked for is written in every pop command of the journal
  (`outfit`). An outfit name the installed game does not know raises **no error**: the zombies come
  out dressed at random — read the journal to tell that case from a setting that was not applied.
- **Refusals**: a value out of bounds, of the wrong type or an unknown key refuses the start before
  anything happens, with a message naming the key, the bound and the value received. Nothing is
  silently clamped.
- **Monde neuf** moves both duel worlds, their databases and snapshots to
  `Zomboid/duel-backup-<id>`. The service removes this backup once both servers pass the contract
  checks. If startup fails before validation, stop both servers and recover the data from the path
  in the logs. The page remembers this setting across preset changes.
- **Démo 90 s** allows a 90-second match. Other presets keep a five-minute minimum in settings.
  Aggressiveness sets targeting intensity. At zero the game chooses the target. At positive
  values the mod tries to direct every zombie at the player.
- A wave warning signals a request. The mod can refuse a wave while the player is asleep or in
  a vehicle. It does not retry the wave. The supply announcement waits for confirmed delivery.

- **Locked**: `ZombieLore.Speed = 4` and `ZombieLore.SprinterPercentage = 0` are written on every
  set start and never offered: sprinters come only from the mod's deterministic count.
- The settings are sealed with the table and written as is in the journal (`settings` and `sandbox`
  in `match_start`); `service/presets/*.json` is never rewritten. `/api/state` gives a one-line
  `config.settings_summary`, shown under the panel.

### Rematch or new duel

- **Rematch** (`Revanche`): game credentials are retained, and a new phase-5 invitation is generated
  for each remote side. Download and send the new `.bat`
  and optional verification code to every remote player. The old link and phase-4 file no longer authorize launch.
  Old phase-5 files also cannot authorize the new lobby.
- **New duel** (`Nouveau duel`): send the new phase-5 file and optional code too. Reusing the previous
  server password does not restore an ended lobby's authority.
- **Legacy compatibility only**: a legacy `.bat` you already sent stays valid while its
  address, ports and retained credentials still match. For legacy files, a new duel can make a
  `.bat` you already sent stale by changing the server password; then send the new `.bat` again.
  Manual joins can also reuse
  retained credentials. These bypasses stay visibly degraded and need approval before go.
  This reuse never applies to invitation-bound phase-4/phase-5 files.

The [phase-4 campaign archive](docs/campaigns/phase4/plan.md) keeps the approved spec/plan beside the
unchanged brief/findings and the [real-duel evidence record](docs/campaigns/phase4/real-duel.md)
(R8, AC17–AC18). AC18 remains incomplete until P18 records actual two-human play; a procedure or
passing automated tests cannot establish an injury-free completed round.

## Try it from source (no Project Zomboid needed)

`mock` mode replays the whole flow — preflight, servers, contract, countdown, score — without
launching a single process.

```bash
git clone https://github.com/chpomob/pz-duel.git && cd pz-duel
python3 -m service.main            # opens http://127.0.0.1:8765/
```

Python **≥ 3.12**, no dependencies: the service is standard library only.

Flow: `Configurer un duel` → preset **Démo 90 s** → `Launch duel` → in the lobby,
`Ready` and `Simuler l'adversaire` in either order → common go → simulated arrivals and countdown.
Anything simulated is labelled as such.

## Real mode from source

Requires Project Zomboid **42.23.0 or newer** (the headless server launcher ships with the game; the mod
declares `versionMin=42.23.0`), six free
ports (game 17261/17271, UDP 17262/17272, RCON 27015/27016) and about 6 GB of free RAM — each
server takes 2.

```bash
python3 -m service.main --install-mod     # copies mods/duelcore into ~/Zomboid/mods/
python3 -m service.main --mode real       # automatic Steam detection
python3 -m service.main --mode real --pz-dir /path/to/ProjectZomboid
```

- `--install-mod` only touches `~/Zomboid/mods/duelcore/`. Re-run it after every mod change: the
  preflight compares the installed fingerprint with the repository one and refuses any mismatch.
- The servers run **without Steam** (`-Dzomboid.steam=0`), and so does the client: the lobby can
  launch `projectzomboid.sh -nosteam +connect … +password …`. If the script is missing, or the client
  exits within two seconds, the button returns a failure naming the cause and the command to run by
  hand.
- Each side has its own password; the host's appears only in the lobby, the guest's travels in the
  invitation (QR code or link).
- **Single-user machine only**: the local API has no token, so any local process can read
  `/api/state` and drive the duel. Passwords also show up in `ps`.

What real mode writes into `~/Zomboid`: `Server/duelA.ini` and `duelB.ini` (`0600`, since
`RCONPassword` sits there in clear text), `duel-snapshots/`, `Saves/Multiplayer/duelA|duelB`
(restored on every launch), and the transport files `mod_storage/duelcore/duel_{A,B}_*.txt`. Redacted
logs and server output go to `matches/<match_id>/`.

## Synchronisation cadence

Values from the code (`service/runtime.json`, `mods/duelcore/…/DuelCore.lua`), not from the design
document.

| Step | Cadence |
|---|---|
| Mod → `out` file | **1 s** buffer, flushed **immediately** on a concluding fact (death, score) |
| Referee reads `out` | every **250 ms** |
| Match core tick | **250 ms** |
| Mod reads `in` | every **1 s** |
| Presence `ack` / `beat` | **5 s** / **10 s** (30 s timeout) |
| Effects | served on every tick, FIFO per side, 30-unit slices, `cap_per_min` caps (max 120/min) |
| Conclusion | **+1.5 s** after the last read (see known limits) |
| Tolerated drift | 60 s, world-age gap × DayLength × 2.5 |

Typical event latency, from a kill in game to the command written on the other side: **~2.3 s**
(1 s flush + 250 ms read + 1 s mod read), excluding any cap wait.

## What is proven, and what is not

The Linux integration suite (`pytest -m pz_integration`) verified the following on **42.23.0**.

- two real servers boot, the `duelcore` mod loads, `caps` is published and the contract is fully
  verified (`verify(caps) == []`);
- shutdown through **RCON**, ports released, `.ini` files in `0600`, **no secret** in any match file,
  no leftover process;
- the command reader reads a line at most once, including a cut line or a missing `\n`;
- over 6,000 tests outside the game cover the protocol, the relation table, scoring, the journal, replay,
  the local API and the UI (suite green on Python 3.12 and 3.14).

**Still to verify in a two-player round with this version**

- a duel **with two players**: kill attribution in multiplayer (`OnZombieDead` + `getAttackedBy`),
  client-side visibility of a server-initiated spawn, building through `OnProcessAction`;
- a `-nosteam` client connecting to a server launched by `start-server.sh`;
- whether a player's health actually changes server-side, the condition for the `damage_taken` atom;
- what a dead player becomes in the real game (stays online, respawns, disconnects).

The 15-minute procedure that settles these points is described [below](#in-game-verdict-procedure);
until it has been run, those boxes stay open — and the documents say so.

## Tests

Run the suite from a full-history Git checkout. The P11 launcher compatibility tests
load `service/guest_launcher.py` from commit `aa8681f883b7e640a14388a164acd2dd0f1d6c5e`
and verify its SHA-256 digest. Missing history causes a test error; there is no fallback
to the current generator. For a shallow clone, run `git fetch --unshallow` first;
for a source tarball, use a full Git clone instead.

```bash
python3 -m pytest -q                          # without the game (excluding integration)
python3.12 -m pytest -q                       # declared version floor
python3 -m pytest -m pz_integration           # real servers, ~2 min 30
```

`-m pz_integration` **writes into the real `~/Zomboid`** (mod, settings, snapshots, world restore).
Do not run it during a duel: the preflight would refuse the ports.

## In-game verdict procedure

This is the only proof for the points above. It needs two people, the host on A and the guest on B,
and the **Duel rapide** preset (`zombie_kill`, `damage_taken`, `spawn_pop` at 12-20 tiles, where the
first real duel saw them). By default the zombies wear police uniforms. For every 100 zombies sent
to each side, the 34th, 67th and 100th are sprinters (`sprinter_percent` set to 3).
A game day lasts 240 min (`day_length` 7) and the duel starts at 9 am, so 25 min of play are
about 2.5 in-game hours, in daylight.

1. Launch in `--mode real`, short duration, connect both players. Note whether the guest joins with
   the mod copied over, and whether a guest without the mod is refused.
2. The countdown starts once both players are in and the spawn probes have answered. One zombie
   appears 30-60 tiles from each player: a first target, and already a spawn observation.
3. On A, kill a zombie. B must receive a `spawn_pop`: **it is player B who checks that the zombies
   appear on screen**; the journal only proves what the API returns.
4. Get hurt by a zombie after 5 s without bleeding: the `damage_taken` event must appear with `hp`,
   `attacker` and `source`. Note what `source` carries, and whether an `OnPlayerGetDamage` `hook_seen`
   follows.
5. Fall asleep or get into a vehicle while the other player kills: the command received meanwhile
   must end `refused` (`asleep`, `in_vehicle`).
6. Let the match run to its end, then check the traces:

```bash
curl -s http://127.0.0.1:8765/api/state > state.json
PZ_LIVE_JOURNAL=matches/<match_id>/journal.jsonl PZ_LIVE_STATE=state.json \
  python3 -m pytest -m pz_integration tests/test_integration_pz.py::test_live_journal_checklist
```

A `skip` is not proof: the point stays open until the procedure has been run.

## Replaying a match

```bash
python3 -m service.replay matches/<match_id>/journal.jsonl            # 0 if the replay yields the same decisions
python3 -m service.replay --summary matches/<match_id>/journal.jsonl  # per-side telemetry
python3 -m service.verdict matches/<match_id>/journal.jsonl           # attribution, spawn, hooks seen
```

Replay compares commands and late events. It recomputes the score, winner and end time for
deaths and timer expiry. Once a death is observed, later events wait for the verdict and events
after the decisive death no longer score. The service supplies forfeits and invalidations.
Without `match_end`, verification is partial. New journals identify the binary in
`match_start.build` (`dev` when running from source).

## Layout

```
service/          referee: preflight, servers, RCON, protocol, file transport,
                  relation table, match core, journal, replay, verdict, local API
mods/duelcore/    server-side mod (Lua): captures facts, publishes capabilities, applies commands
ui/               local interface (HTML/CSS/JS, no dependency beyond a vendored QR encoder)
packaging/        Windows binary: PyInstaller entry point and spec, smoke test
tests/            over 6,000 tests; server, mod and a reduced Lua interpreter as doubles
docs/campaigns/   spec (77 criteria), plan (24 steps), 4 branch reviews, 15 fix steps
docs/design/      ten design notes, English and French (see the index)
```

## Known limits

The dated detail lives in [`docs/campaigns/phase1/limites-connues.md`](docs/campaigns/phase1/limites-connues.md),
and for Windows in [`docs/campaigns/phase2/limites-connues.md`](docs/campaigns/phase2/limites-connues.md).
The important ones:

- **Damage detection relies on a server-side health reading** that has not been observed working for a
  connected player. If it does not, the atom is withdrawn and the wound rule disappears — the lobby
  announces it, the journal records it.
- **The conclusion waits 1.5 s**: the match keeps running for a moment with a death already journaled.
  Deliberate, so an older death still sitting in the mod's buffer can win.
- **No automatic restart of a hung server**, no recovery of orphaned servers if the referee dies
  abruptly, no token on the local API.
- **No anti-cheat**: the player owns their files. A leaderboard only means anything among friends.
- **Opening ports (UPnP) and shutdown**: if you quit while an opening is still running, the exit
  waits at most the discovery window plus one router request timeout (5 s by default) for it to
  finish and record what it placed, then goes on. The whole removal takes at most the discovery
  window plus `(3 mappings + 2)` request timeouts — 17 s with the shipped settings — so a router that
  went silent cannot hold `Quit` open. Every mapping recorded during the session is
  removed, including those placed on a second, different router: the exit no longer needs to
  rediscover a router, it keeps the address of each one it used. A mapping the router refuses to
  delete — or one whose ownership is uncertain, because the lease may have expired — is still
  attempted, and a refusal is accepted: it then stays until its lease runs out. PZ Duel never
  assumes the router honours that lease.
- **When some ports could not be closed**: after a partial failure, the lobby names the couples that
  may still be open (`Ports 17271/UDP may still be open on your router: their removal was not
  confirmed`) and says the rest of the truth: PZ Duel tries again when it stops, otherwise they close
  when their lease ends, *if your router honours it*. Check your router's port forwarding page if
  you are unsure.

## Thanks

**Naylo** was the first person to run this on a Windows desktop with the real game installed — and the
first to break it usefully: his Setup card named a `StartServer64.bat` that a healthy 42.22 install does
not ship. That report is why the service now starts the servers with the JRE the game embeds instead of
requiring that script. He is a contributor to this project, not a footnote to it.

## Licence

WTFPL v2 — see [`LICENSE`](LICENSE). Credits for the mods and authors this project draws on are in
[`CREDITS.md`](CREDITS.md), to be read before reusing any code.
