---
name: phase4-real-duel
spec: phase4-out-of-world-start
version: "1.0"
requirements: [R8]
acceptance: [AC17, AC18]
steps: [P16, P18]
status: incomplete
---

# Phase 4 — Real-duel evidence record

**AC18: INCOMPLETE. Actual attempts executed: 0 / 3.** P16 creates this record; P18 must supply
actual two-human observations. No phase-4 verification duel was executed during P16. The procedure,
empty slots and automated documentation checks below are not evidence of a completed round.
Historical failures remain in [BRIEF.md](BRIEF.md) and [findings.json](findings.json); they have not
been rewritten or relabelled as successful phase-4 attempts.

This record follows [R8, AC17 and AC18 in the approved spec](spec.md) and [P16/P18 in the plan](plan.md).
The spec identity is `phase4-out-of-world-start`, version `1.0`; its original `status: draft` metadata
is preserved byte for byte rather than silently changing the approved artifact. The archived plan
retains steps P1–P19, including its P10 review follow-up. Both archives already occupied their required
paths before P16. The hashes in the executable AC17 checks pin those exact archives and the accepted
brief/findings. No root copy needs replacement.

No verification-only sandbox/balance or protection changes were made by P16. P18 must confirm the
actual configuration/mod identity separately for every attempt. A common go cannot prevent different
loading times: the first connection makes its world run and injury before countdown remains possible.
An absent damage journal line alone is insufficient evidence of an uninjured player.

## Bounded P18 procedure — not executed

Use the normal build, sandbox, balance and mod with two human players. Permit at most **3 actual
verification attempts**; stop after the **first qualifying completed round with zero pre-countdown
injuries**. Record every actual attempt, including launch/connection failures, incomplete rounds and
pre-countdown injuries. Never discard an unsuccessful attempt when a later one qualifies. Historical
pre-phase-4 evidence is retained in the brief/findings; the three slots below are for P18 execution.

1. Record build/commit, game version, both players, host/referee mode, launcher verification mode,
   match id, journal path and the unchanged configuration/mod identity. Do not copy passwords,
   invitation tokens or private links into this report.
2. Deliberately hold the second readiness signal. Observe both worlds with **0 connected players**
   and both supported paths with **0 `+connect` invocations**. Record the observation interval and
   evidence for each path/world; a readiness flag alone is insufficient.
3. Record readiness A and B, common go, first connection A and B and countdown start where reached,
   with timestamp sources and journal locations. Calculate connection skew from comparable timestamps.
   Record any timeout, late readiness, cancel/continue decision, bypass approval and degraded cause.
4. Observe each player's health/damage from first arrival through countdown start. Identify the
   observer or health telemetry, timestamps and any recording references; record injuries even if
   the player recovers. No injury protection may be added for verification.
5. Play the round to completion. Record the result, reason, end timestamp and journal evidence.
   Qualify it only if the outside-world wait was observed, the round completed and **neither player
   suffered injury before countdown**. Missing observations leave the attempt unqualified.

If participants/runtime or required evidence are unavailable, or no attempt qualifies within the
budget, leave AC18 incomplete and stop for **operator review** before further attempts. A fourth
attempt is not authorized by this specification. Do not relax the injury criterion, change balance,
add protection or substitute simulation. P18 records actual outcomes here, updates the attempt count
and replaces the P16-only empty-record assertions in the documentation checks as evidence arrives.

## Attempt evidence slots

All cells below are pending actual execution; “not observed” does not mean “no injury”.

| Required evidence (R8 / AC18 / P18) | Attempt 1 — NOT EXECUTED | Attempt 2 — NOT EXECUTED | Attempt 3 — NOT EXECUTED |
|---|---|---|---|
| Date/time, time zone and timestamp sources | Pending | Pending | Pending |
| Tested build/commit and game version | Pending | Pending | Pending |
| Two human players/observers; host or referee mode | Pending | Pending | Pending |
| Checked/unchecked launcher mode and path per side | Pending | Pending | Pending |
| Match id, journal path and entry/line references | Pending | Pending | Pending |
| Configuration/mod identity; no verification-only changes | Pending | Pending | Pending |
| Deliberate readiness-wait start/end and duration | Pending | Pending | Pending |
| Observed zero connections in world A and world B | Pending | Pending | Pending |
| Observed zero pre-go `+connect` invocations, both paths | Pending | Pending | Pending |
| Explicit readiness A timestamp/evidence | Pending | Pending | Pending |
| Explicit readiness B timestamp/evidence | Pending | Pending | Pending |
| Common go timestamp/evidence (or not reached) | Pending | Pending | Pending |
| First connection A timestamp/evidence (or not reached) | Pending | Pending | Pending |
| First connection B timestamp/evidence (or not reached) | Pending | Pending | Pending |
| Connection skew, calculation and timestamp uncertainty | Pending | Pending | Pending |
| Countdown start timestamp/evidence (or not reached) | Pending | Pending | Pending |
| A health/damage observations from arrival through countdown | Pending | Pending | Pending |
| B health/damage observations from arrival through countdown | Pending | Pending | Pending |
| Every pre-countdown injury: side, time, nature, evidence | Pending | Pending | Pending |
| Timeout/late readiness, bypass and cancel/continue decisions | Pending | Pending | Pending |
| Persistent degraded causes and observed behavior | Pending | Pending | Pending |
| Round completion/result/reason/end time, or failure | Pending | Pending | Pending |
| Qualifying outcome and supporting evidence, or missing proof | Pending | Pending | Pending |
| Stop decision: first qualification, next budgeted attempt or review | Pending | Pending | Pending |

## P16 documentation verification (R8 / AC17)

The four documents cover the same implemented flow:
[English README](../../../README.md), [French README](../../../README.fr.md),
[English architecture](../../design/en/02-two-server-architecture.md) and
[French architecture](../../design/fr/02-archi-deux-serveurs.md).

| Contract compared with implementation | References |
|---|---|
| Host prerequisites/`Ready`, referee invitations, both launcher modes and common go | R1–R3, R6; AC1–AC6, AC14; `Engine._open_game`, launcher `Wait-Go`, UI `primaryAction` |
| Observed connections plus contract/probes, recheck before running | R1, R7; AC3; `RealMatch._start_allowed` |
| Service deadlines, latched timeout, late readiness, renewed arrival intervals | R4, R6; AC7–AC10; `Engine._reconcile_start`, `submit_ready`, `continue_start` |
| Explicit cancel/continue and bypass approval before go, persistent causes | R4, R6; AC9, AC11, AC14; `Engine._observe_start`, `continue_start` |
| Timeout exit/reopen, network failure, expired invitation and rematch file/code renewal | R2–R4; AC5, AC7–AC11; launcher `Wait-Go`, `service.engine.REMATCH_NOTE_TEXT` |
| Empty-server pause and possible activity/injury from first connection | R5; AC12–AC13; runtime `managed_ini`, removed hold controls |
| Exact archived spec/plan identity and unchanged accepted brief/findings | R8; AC17; SHA-256 checks below |
| Actual two-player qualifying round | R8; AC18; **incomplete**, reserved for P18 evidence above |

The executable checks began before the documentation edits: **6 of 31 doctest examples failed**
against the original documents/missing report (flow, recovery cases, durations, stale copy,
missing incomplete status and missing evidence slots). They use only Python's standard library and
live runtime defaults. They check all four documents and archive hashes; the existing behavior tests
exercise the coordinator, API, UI and generated launchers. These checks are documentation evidence
for AC17 only and cannot satisfy AC18.

Local validation on 2026-12-01, Linux / Python 3.14.7: **31 doctest examples passed**; the complete
default gate below finished with **4458 passed, 6 skipped in 851.45 s**. The final documentation checks
also reproduce the six expected failures against the pre-P16 documents. Local links resolve and
`git diff --check` passes. No existing test was modified. This local run does not establish P17's
cross-platform matrix or supply the missing P18 observations.

From the repository root, run:

```sh
.venv/bin/python -m doctest docs/campaigns/phase4/real-duel.md
/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider
```

<!-- AC17-AUDIT -->

The following doctests are retained here because P16 permits only documentation files to change.
When P18 records actual attempts, update the final two template assertions against the real evidence.

```pycon
AC17 documentation contract (run from repository root).

>>> import hashlib, json, re
>>> from pathlib import Path
>>> root = Path.cwd()
>>> paths = ('README.md', 'README.fr.md', 'docs/design/en/02-two-server-architecture.md', 'docs/design/fr/02-archi-deux-serveurs.md')
>>> docs = {p: ' '.join((root / p).read_text(encoding='utf-8').split()) for p in paths}
>>> runtime = json.loads((root / 'service/runtime.json').read_text(encoding='utf-8'))
>>> sources = {p: (root / p).read_text(encoding='utf-8') for p in ('service/engine.py', 'service/guest_launcher.py', 'service/share.py', 'ui/app.js')}

UI/API and both launcher variants must agree with the documented flow (R1–R3, R6).

>>> shared = ('Ready', 'Waiting for opponent readiness', 'Starting the game', 'Continue in degraded mode', 'Cancel start', 'no_local_player', 'POST /api/action', '`ready`', '`open_game`', '`continue_start`', '`cancel`', 'POST /<token>/ready', 'GET /<token>/start', '/api/state', 'PauseEmpty=true', '+connect', 'SHA-256', 'phase-4', 'legacy')
>>> for path, doc in docs.items():
...     for text in shared:
...         assert text in doc, (path, text)
>>> for label in ('Ready', 'Waiting for opponent readiness', 'Starting the game', 'Continue in degraded mode', 'Cancel start'):
...     assert label in sources['ui/app.js'], label
>>> for action in ('ready', 'open_game', 'continue_start', 'cancel'):
...     assert f'"{action}"' in sources['service/engine.py'], action
>>> assert 'function Wait-Go' in sources['service/guest_launcher.py'] and 'POWERSHELL_DIRECT' in sources['service/guest_launcher.py']

Each language must cover the same connection gate, latches, recovery and renewal cases (R1–R6, R8).
The phrases below are checked in each README and its architecture counterpart.

>>> cases = (
...     ('both players are currently observed connected', 'deux joueurs sont actuellement observés connectés'),
...     ('before entering running', 'avant de passer en running'),
...     ('with and without code verification', 'avec et sans vérification du code'),
...     ('late readiness', 'préparation tardive'),
...     ('original readiness deadline', 'échéance initiale de préparation'),
...     ('another host decision', 'nouvelle décision de l’hôte'),
...     ('same current-lobby file', 'même fichier du lobby courant'),
...     ('network failure', 'erreur réseau'),
...     ('does not recall', 'ne rappelle pas'),
...     ('retained game credentials', 'identifiants de jeu conservés'),
...     ('new file and optional code', 'nouveau fichier et le code optionnel'),
...     ('no injury protection', 'aucune protection contre les blessures'),
...     ('signal is recorded but never clears the latch or starts the game automatically', 'sans lever le verrou ni lancer automatiquement le jeu'),
...     ('stays degraded even if everyone became ready late', 'reste dégradé même si tout le monde est devenu prêt entre-temps'),
...     ('from that decision and restores access to the **same go**', 'depuis cette décision et redonne accès au **même go**'),
...     ('never issues another go or repeats a service-managed client launch', "n'émet jamais un autre go et ne répète aucun lancement de client géré par le service"),
...     ('implicitly ready only while connected', 'implicitement prêt que pendant sa connexion'),
...     ('even with two explicit readiness signals', 'même avec deux préparations explicites'),
...     ('any pending bypass still needs its own approval', 'tout contournement en attente exige encore son approbation propre'),
...     ('without a new go or renewed arrival interval', "sans nouveau go ni renouvellement de l'intervalle d'arrivée"),
...     ('cannot make loading times identical', 'sans rendre leurs temps de chargement identiques'),
...     ('Opening a launcher later does not start a new readiness budget', 'Ouvrir le lanceur plus tard ne redonne pas un délai de préparation entier'),
...     ('Old phase-4 files refuse the ended lobby', 'Les anciens fichiers phase-4 refusent le lobby terminé'),
...     ('Only legacy files/manual joins can reuse', 'Seuls les fichiers legacy ou les connexions manuelles réutilisent'),
... )
>>> for path, doc in docs.items():
...     lang = int(path == 'README.fr.md' or '/fr/' in path)
...     for pair in cases:
...         assert pair[lang] in doc, (path, pair[lang])

Default durations are read from runtime, including countdown; the same timeout bounds both waits.

>>> assert {key: runtime[key] for key in ('go_timeout_s', 'go_poll_s', 'go_request_timeout_s', 'countdown_s')} == {'go_timeout_s': 120, 'go_poll_s': 1, 'go_request_timeout_s': 5, 'countdown_s': 3}
>>> for path, doc in docs.items():
...     for key in ('go_timeout_s', 'go_poll_s', 'go_request_timeout_s', 'countdown_s'):
...         assert f'`{key}` = `{runtime[key]} s`' in doc, (path, key)
>>> assert runtime['managed_ini']['PauseEmpty'] == 'true'

Reject superseded presence-driven UI, connected-player protection and unrestricted file reuse claims.

>>> stale = (r'Waiting for your opponent…', r'Open the game`', r'Starting the duel…', r'PauseEmpty=false', r'guest can simply run the same', r'invité peut simplement relancer le même', r'Typing the previous password.*keeps the old', r"Saisir l[’']ancien mot de passe.*garde l[’']ancien", r'(?:connected players?|first arrivals?) (?:is|are|remains?) (?:frozen|invisible|invulnerable|protected)', r'joueurs? connectés? (?:est|sont|restent?) (?:figés?|invisibles?|invulnérables?|protégés?)')
>>> for path, doc in docs.items():
...     for pattern in stale:
...         assert not re.search(pattern, doc.replace('**', ''), re.I), (path, pattern)

Accepted evidence and approved archives retain their exact bytes, identity and step ids.

>>> campaign = root / 'docs/campaigns/phase4'
>>> hashes = {'BRIEF.md': '260c0a4902e1e77020d95bbebe8e444cfb497a97d7f21efb82bbe3c8157aa15f', 'findings.json': '73eb152ccd5741a97e2dfc4bbf2f3fd59d84f9e66bdfaf2a971bfe34498a099d', 'spec.md': 'b092d4cabe7240acdb4fd619553e51a3dc9d71c45b3bfcba7b811297e1ea0647', 'plan.md': '5bd0de431d3bf63d19664502324669ec237d72ae48b6951a7b990a324c9c9205'}
>>> for name, digest in hashes.items():
...     assert hashlib.sha256((campaign / name).read_bytes()).hexdigest() == digest, name
>>> spec, plan = ((campaign / name).read_text(encoding='utf-8') for name in ('spec.md', 'plan.md'))
>>> assert 'name: "phase4-out-of-world-start"' in spec and 'spec: "phase4-out-of-world-start"' in plan
>>> assert 'version: "1.0"' in spec and 'version: "1.0"' in plan
>>> assert re.findall(r'^### P(\d+):', plan, re.M) == [str(n) for n in range(1, 20)]
>>> assert re.findall(r'^- R(\d+):', spec, re.M) == [str(n) for n in range(1, 9)]
>>> assert re.findall(r'^- AC(\d+) \(R\d+\):', spec, re.M) == [str(n) for n in range(1, 19)]
>>> report = (campaign / 'real-duel.md').read_text(encoding='utf-8').split('<!-- AC17-AUDIT -->', 1)[0] if (campaign / 'real-duel.md').exists() else ''
>>> assert 'AC18: INCOMPLETE' in report and 'Actual attempts executed: 0 / 3' in report
>>> assert all(label in report for label in ('R8', 'AC17', 'P16', 'P18', 'Attempt 1', 'Attempt 2', 'Attempt 3', 'health/damage', 'operator review', 'No verification-only sandbox/balance or protection changes'))

```
