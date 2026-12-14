# Archange “two servers” — detailed design

*English — [version française](../fr/02-archi-deux-serveurs.md)*

Decision: **architecture B**. One computer runs two dedicated PZ servers (one world per player)
and the local referee. It may also play side A (host mode), or host two remote players (referee mode).
The following phase-5 start contract describes current behavior (R1–R8; AC1–AC22).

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

Implementation: `service/engine.py` coordinates decisions and countdown; `service/share.py` serves
side-bound invitations; `service/guest_launcher.py` gates both generated variants; `ui/app.js`
renders the start projection. See the [English user guide](../../../README.md) for installation
and network setup and the [campaign evidence record](../../campaigns/phase4/real-duel.md) for
R8/AC17–AC18. The [approved spec](../../campaigns/phase4/spec.md),
[plan](../../campaigns/phase4/plan.md), brief and findings remain together. AC18 is incomplete
until actual P18 play supplies evidence; automated checks and this procedure cannot prove it.
No new real-duel evidence is claimed for phase-5.

The numbered sections retain the original design exploration and estimates, except the configuration
and clock notes updated below. Proposed pause/restart options and spike timings are historical
planning, not implemented guarantees. Current start/recovery behavior is specified above and in the user guide.

---

## 1. Why this choice really simplifies the concept

| Concept constraint | In solo (arch. A) | With two servers (arch. B) |
|---|---|---|
| Forbid time acceleration | Must be enforced by a mod (`setGameSpeed` in a loop) | **Free**: in multiplayer, the client's speed/pause UI is disabled. Proof in the installed game: `media/lua/client/ISUI/SpeedControlsHandler.lua` line 5 — `if isClient() then return; end` |
| Synchronise the clocks | Master clock + permanent freeze/unfreeze of both games | Both servers start from the same date/time (`StartYear/Month/Day/Time`) and the same `DayLength` → same configured rate; arrival skew can offset clocks. Empty servers pause; see §5 |
| Install the mod on players' machines | Mod + agent on every PC | The launcher stages the bundled mod, waits for go, installs it and connects; no Workshop publication required |
| Prevent save editing | Impossible in solo | The host owns the saves; players do not touch them |
| Mid-match pause | Native (menu) but must be propagated | No connected-player pause; see the phase-5 start contract above and historical options in §6 |
| Machine powered on during the match | Two player PCs | The host PC must stay on (SPOF accepted among friends) |

What it costs in exchange: two server processes to operate, the known fragility of mods in B42 multiplayer, and two new cases — server-side kill attribution and pause.

---

## 2. Topology

```
        Host PC (Ryzen 7 7700 / 31 GB / 1 Gb)                     Player 2 PC
┌──────────────────────────────────────────────────────┐  ┌──────────────────┐
│  Server A  (servername=duelA, Port=17261)            │  │ PZ client        │
│   world A ── duel mod ── duelA_status.txt            │  │ + duelcore       │
│                              duelA_out.txt ◄─────────┼──┤                  │
│  Server B  (servername=duelB, Port=17271)            │  │                  │
│   world B ── duel mod ── duelB_status.txt            │  │                  │
│                              duelB_out.txt ◄─────────┼──┤                  │
│                                                      │  │                  │
│  Referee (Python, localhost)                         │  │                  │
│   • tails out_A/out_B, writes in_A/in_B              │  │                  │
│   • match clock, score, rules, caps, logs            │  │                  │
│   • RCON localhost (save, quit, createhorde…)        │  │                  │
└──────────────────────────────────────────────────────┘  └──────────────────┘
```

- Both servers run on the same PC, with distinct save folders (`-servername`) and distinct ports.
- The arbiter is the only one talking to both worlds: it applies the rules (1 kill → 2 zombies, caps, combos), keeps the score and the clock, and logs the match.
- Traffic between the two servers never leaves the machine: only the two clients connect from outside.

### Variant without an arbiter (keep in mind)

The two server mods can exchange directly through files in a shared folder (mod A writes `in_B.txt`, mod B reads it). This is the shortest possible MVP (~2 days less), but you lose the logs, the central score, the clock and the possibility of moving the match onto a VPS later. Recommendation: keep the arbiter, it costs ~4 days and it is the future match dashboard.

---

## 3. Concrete configuration of the two servers

Files `~/Zomboid/Server/duelA.ini` and `duelB.ini` (created by `-servername`), with **identical** values except ports and name:

```
# duelA.ini                    # duelB.ini
PublicName=Duel A              PublicName=Duel B
Port=17261                     Port=17271
RCONPort=27015                 RCONPort=27016
RCONPassword=<fort, différent> RCONPassword=<fort, différent>
PauseEmpty=true                PauseEmpty=true
UPnP=false                     UPnP=false
Mods=duelcore                  Mods=duelcore
WorkshopItems=                 WorkshopItems=
```

`SandboxVars` (the critical point for fairness) — same values on both sides, starting with:

- `DayLength` (4 by default in Apocalypse = 1 in-game day per 1 h 30 of real time)
- `StartYear`, `StartMonth`, `StartDay`, `StartTime` (they set the start date and time, hence the clock)
- population, loot rarity, vehicles, electricity/water, zombie difficulty

Worth knowing: these options are **numbered presets** (`DayLength = 4`), not free values. Any divergence creates an invisible but real asymmetry.

Startup (Linux, SteamCMD dedicated server app 380870):

```
./start-server.sh -servername duelA -port 17261
./start-server.sh -servername duelB -port 17271
```

Both servers are prepared before the playable lobby. They remain empty with `PauseEmpty=true`
while supported clients await go. Their first connections can occur at different times; starting
the servers together does not guarantee identical active clocks. See §5 for drift handling.

Network: 4 UDP ports to open/forward (17261/17262 and 17271/17272). Behind a CGNAT you need a VPS or a tunnel; plan for that case from the documentation stage.

---

## 4. What the server mod sees and does

### Observation (server side, authoritative)

| Game fact | Source | Note |
|---|---|---|
| Kill | `OnZombieDead` + `IsoZombie:getAttackedBy()` (javadoc 42.x) | `OnZombieDead` only provides the zombie: you have to read the last attacker. `OnHitZombie` provides `attacker` → keep a small “zombie → last attacker” table and purge it |
| Player damage / injury | `OnPlayerGetDamage`, `OnPlayerDeath` | Marks the end of combo, and the end of match |
| Shots / noise | `OnWeaponHitCharacter`, firearm events | Feeds the “noise” events on the opponent's side |
| Position / zone | `getPlayer():getX()/getY()/getZ()` | To place spawns at a safe distance |
| Clock | `getGameTime():getWorldAgeHours()` | Written to the status file every 10-30 s |
| Connection state | `OnPlayerConnect/Disconnect` | Pause/abandon policy |

The mod writes compact lines into `duelX_out.txt` (one per event, buffered and flushed every ~1 s), and re-reads `duelX_in.txt` at the same rate. No networking in Lua: the arbiter does the transport.

### Injection (server side, authoritative)

- `addZombiesInOutfit(x, y, z, n, outfit, chance)` and `addZombiesInOutfitArea(x1,y1,x2,y2,z,n,outfit)` — used by the vanilla tutorial, therefore stable; server-authoritative spawn confirmed by Zombie Spawn Manager on B42 (to be re-tested on 42.20.4 during the spike).
- Server-side “free” effects: weather (`startrain`/`stoprain`), noise (`gunshot`, `alarm`), helicopter (`chopper`), items (`additem`, or ground spawn), danger acceleration (`createhorde`).
- B42 limitation documented by Zombie Spawn Manager: no more reliable public per-zombie setters for sight/hearing/memory/strength. So “sprinter” yes (public walk type), “stronger / more perceptive zombie” no without a runtime controller.

### What the server mod cannot do

- No pause: the server does not pause because a player opens a menu.
- No `setGameSpeed`: speed is a solo notion.
- No networking: everything goes through the arbiter.

---

## 5. Clock: what is guaranteed, what drifts

Both sides share configured start date/time and `DayLength`. With `PauseEmpty=true`, a world pauses
while empty and runs on its first connection. Arrival skew, disconnects, server restarts and host load
can offset their clocks; common go is not clock synchronization or injury prevention.

The referee opens the drift baseline at `running`, suspends the affected side on disconnect or
restart and rebases it on return. It does not depend on a hold/release command and does not restore
world time or health. The match timer and the two world clocks are separate. Historical proposals
for clock setters or save-based rollback below are not promises of current recovery behavior.

---

## 6. Pause, resume, abandonment

In multiplayer there is no pause. Three mechanisms, to choose from:

- **(a) No pause at all** — the world keeps running, a player who steps away leaves their survivor exposed. Simple, brutal, consistent with a duel. Recommended for v1.
- **(b) Pause = clean shutdown of both servers** — the arbiter sends `save` then `quit` to both (RCON), and restarts both processes on resume. The worlds resume exactly where they were, and so does the clock. Cost: 30-60 s to resume, and mod re-init must be idempotent.
- **(c) Timeout/(dis)connection** — a player drops: match freeze (not the servers) with a 2-5 min grace period, then abandonment = defeat, or match suspended in friendly mode.

Recommendation: (a) + (c) in v1, (b) as a comfort option. Never (b) without testing save resume under mods.

---

## 7. Sequence of one event, end to end

```
t+0.0   player A kills a zombie
t+0.1   mod A: OnZombieDead + getAttackedBy → buffer "kill 7421 1"
t+1.0   mod A flushes the buffer into duelA_out.txt
t+1.1   the referee reads the line, increments A's counter,
        applies the rule (1 kill → 2 zombies), checks caps/cooldowns
t+1.2   the referee writes into duelB_in.txt: "spawn 2 near_player safe=40"
t+1.3   mod B (0.5-1 s poll) reads it, computes a position 40 tiles away,
        addZombiesInOutfit(x,y,z,2,nil,nil) + sound/HUD warning
t+2.2   both zombies exist on server B
```

Realistic latency 1-3 s. “Batched garbage” (accumulate 10-15 s then send one packet) remains preferable for readability and for performance — the pipeline above does not change, only the send rate changes.

---

## 8. Revised budget

| Item | Days |
|---|---|
| Go/no-go spikes (see §9) | 2-3 |
| Industrialising the 2 servers (ini, sandbox, ports, launch script, resume) | 2-3 |
| Server mod `duelcore` (capture, attribution, injection, status, HUD data) | 6-8 |
| Client mod `duelhud` (score, clock, alert, end screen) | 3-4 |
| Python arbiter (protocol, clock, rules, caps, logs, match states) | 4-6 |
| Balancing (conversion table, combos, anti-snowball, victory) | 4-8 |
| Docs + Workshop page + error messages | 2-3 |
| QA (crash, reload, disconnection, B42 patch, 2 instances) | 4-8 |
| **Total** | **27-43 days** |

The total stays close to architecture A, but the riskiest part (time gating, an agent on every player's machine) disappears, and installation becomes “subscribe to the mod, connect”. The remaining uncertainty is concentrated on **the stability of mods in B42 multiplayer** and on balancing.

---

## 9. Revised go/no-go spike (2-3 days)

The risk is no longer the clock, it is multiplayer.

1. **J1 — Server mod in MP.** A server-side Lua mod on 42.20.4: counts kills with `OnZombieDead` + `getAttackedBy()`, writes to a file. Criterion: 100 kills, 100 % correct attribution, no perceptible lag, file readable by an external process.
2. **J2 — Server spawn.** `addZombiesInOutfit` at 40 tiles from a player, triggered by an external file. Criterion: 20 spawns, no crash, no zombie at the player's back, stable FPS, zombies visible on the client side.
3. **J3 — Two servers + clock.** Both servers on the same machine, same SandboxVars, 30 minutes with two players connected. Criterion: measured clock drift < 10 s of game time, and a `setTimeOfDay` correction test of +2 min to see whether it is clean.

If J1 or J2 fails → we fall back to architecture A (solo + IPC) or C (Java). If J3 fails only on correction, we keep B with “drift accepted + match invalid beyond threshold”.

---

## 10. Risks specific to this architecture

| Risk | Mitigation |
|---|---|
| Unstable B42 multiplayer mods (Workshop loading, Lua reload that kills the session — reports on 42.20) | Version the mods, no `reloadlua` during a match, clean restart, test every point release |
| Host = administrator of both worlds → temptation to cheat | Dedicated admin account held by the arbiter (RCON password not shared), host player without admin rights; otherwise accept “among friends” |
| Host PC off/asleep = match lost | Save policy every 5 min + resume; clear docs; VPS later |
| 4 UDP ports, CGNAT | Port forwarding docs + tunnel/VPS option |
| Non-identical start date/time (worlds created at different moments) | Create both worlds in the same installation session, check `worldAgeHours` is identical before the first match |
| Drift after restarting a single server | The arbiter refuses to start a match if the two clocks differ by more than X; otherwise correction or world replayed |
| Unfair spawn (back, room, sleeping, driving) | Warning, minimum distance, blacklist of contexts, per-minute cap |

---

## 11. Remaining decisions

1. **Pause** — (a) none, the world keeps running *(reco)* · (b) stop/restart both servers · (c) match freeze on the arbiter side only.
2. **Host** — (a) player 1's PC, admin held by the arbiter *(reco)* · (b) rented VPS · (c) both, configurable.
3. **Arbiter ↔ mods transport** — (a) files + RCON *(reco)* · (b) server-side Java agent (pzJBridge-like) from the start.
4. **Event granularity** — (a) 10-15 s batches *(reco)* · (b) real time, event by event.
5. **Clock correction** — (a) none, invalidation beyond ±60 s *(reco v1)* · (b) automatic `setTimeOfDay` if the spike validates it.

---

## 12. Settled decisions (04/11/2026) and “short match” consequences

| # | Decision | Chosen |
|---|---|---|
| 1 | Pause | **1a** — no pause; short matches, the world keeps running |
| 2 | Host | **2a** — a player's PC for the POC; separate server planned in the final architecture |
| 3 | Arbiter ↔ mods transport | **3a** — files + localhost RCON |
| 4 | Granularity | **4a** at MVP (10-15 s batches); **4b** (real time) eventually |
| 5 | Clock drift | **5a** — no correction, invalidation beyond ±60 s |

### 12.1 The short format changes three settings, not the architecture

`DayLength` is a numbered preset (verified in `media/lua/shared/Translate/EN/Sandbox.json`):

| Value | One in-game day |
|---|---|
| 1 | 15 min of real time |
| 2 | 30 min |
| 3 | 1 h |
| 4 (Apocalypse default) | 1 h 30 |
| 5 / 6 / 7 | 2 h / 3 h / 4 h |

Consequence: a **20-30 min match = 1 to 2 in-game days** with `DayLength=1 or 2`. The match clock becomes a simple real-time timer displayed on the HUD, and time drift over 30 min will be on the order of a second: rule 5a will practically never trigger. The clock monitor remains useful as a diagnostic, not as a game mechanism.

### 12.2 What must be settled with short matches

1. **World, not arena.** Players never cross paths: there is neither contact nor PvP. The world only has to be survivable and a **generator of actions** (zombies, loot, materials); the map is a density-of-opportunities setting, not a meeting setting. See `03-mechanisms-and-telemetry.md`.
2. **Reset between matches.** Two persistent worlds degrade (loot consumed, zombies killed, buildings wrecked). To chain duels, you need a **snapshot of both save folders taken at creation**, restored with the servers stopped between two matches (~1-2 min). That is a real work item (+2-3 d) and an operational step, not a detail.
3. **End of match.** With 1a (no pause) and a short format: timer + score, and **death = immediate defeat** (sudden death). The timer must be visible on both sides and identical (it lives in the arbiter, not in the game).
4. **Disconnection.** 1a implies that a player who drops cannot freeze the match: 2 min grace then forfeit, match saved and result recorded. To be written in black and white in the displayed rules.
5. **4b later.** The protocol must be transport-agnostic: timestamped, idempotent event lines, with a sequence number. Switching from “10-15 s batch” to “event by event” then becomes a rate change + a server-side Java agent, without touching the rules.
6. **2a → separate server.** The arbiter and the mods must only know `localhost`. The day the servers move to a VPS, only the file paths and the ports change.

### 12.3 Adjusted budget

Add 2-3 d for the world snapshot/reset, remove ~1 d of clock monitoring that has become cosmetic: **total 28-45 d** for the MVP, excluding a dedicated map and excluding real-time mode.
