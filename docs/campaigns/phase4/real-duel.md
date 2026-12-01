---
name: phase4-real-duel
spec: phase4-out-of-world-start
version: "1.0"
requirements: [R7, R8]
acceptance: [AC15, AC16, AC17, AC18]
steps: [P16, P17, P18]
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
brief/findings. Execution evidence lives only in this report; the full-file archive hashes
include every byte. No root copy needs replacement.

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

P16 reported local validation on 2026-12-01, Linux / Python 3.14.7: **31 doctest examples passed**
and **4458 passed, 6 skipped in 851.45 s** for the default gate. The exact tested tree was not
retained; these historical claims do not establish results for final revision `10085386`. That revision reproduced **3 / 31 doctest failures** in the English
architecture (the French counterpart also delegated the required content to the README).
The review fixes restore that content in both architecture documents; **31 / 31 examples now pass**,
with the full-file archive assertions retained. In a disposable copy, appending bytes to `plan.md`
causes exactly the expected archive-hash failure (30 pass, 1 fails); the clean copy passes all 31.

The four-test difference matches P16's change to `tests/test_ci_workflows.py`:
`git diff 1008538^ 1008538 -- tests/test_ci_workflows.py` replaces one rematch term with three
in each language. `START_TERMS` grows from **7 to 9 terms per language**, adding four parametrized
`test_ac50_ac61_missing_term_is_seen` cases. The final tree collects **4468 tests** and P17's gate
passes **4462**, with six explicit integration skips. P17's docs-only change added no collected
cases. This accounts for the numeric difference, but the earlier run did not retain enough tree
provenance to prove when those cases were added. Its 4458 count is not evidence for the final tree.

From the repository root, with the test environment activated, run:

```sh
python -m doctest docs/campaigns/phase4/real-duel.md
python -m pytest -q -p no:cacheprovider
```

## P17 validation record — AC15/AC16

**P17 incomplete:** AC15 requires a passing six-combination matrix on the corrected tree.
The original revision's job outcomes and the review working-tree checks are recorded separately.
AC17's documentation failures and the known P8/P15 causes are fixed below; Windows execution of
the corrected tree still requires the existing CI matrix after this fix round is committed.

The original P17 evidence targets `10085386f4dea73f2561854fa4cdabb47fb3f8c6` (assembled P1–P16).
The review validation targets the **uncommitted fix-round working tree based on
`61f9b44d8d361ba44ff3d1fba18b7644f637744c`**, including the P8/P15/P16 corrections described below.
These checks run from the repository root on **Ubuntu 24.04.5 LTS, Linux x86_64**, with
**CPython 3.14.7** (Clang 22.1.3), pytest 9.2.0, PyYAML 6.0.3 and PowerShell 7.4.6.
Test tools are not service dependencies. Date: **2026-12-01**, timestamps in UTC.

### Existing default matrix

The existing [tests workflow run](https://github.com/chpomob/pz-duel/actions/runs/46665339714)
started at **14:15:39 UTC**, from an existing push to master of
`10085386f4dea73f2561854fa4cdabb47fb3f8c6`. P17 did not dispatch or change it.
Linux jobs run `python -m pytest -q`; Windows jobs run
`python -m pytest -q -rs`, retaining the existing skip-reason output. The API job conclusions and
completed job logs, rather than the earlier pending snapshot, supply the outcomes below.
They describe the original revision and cannot validate the uncommitted review fixes. All three
Linux jobs used **Ubuntu 26.04.1 LTS**, image `ubuntu-26.04` / `20261122.9.1`; exact CPython
versions are copied from each setup log in the table. The Windows jobs used **Windows Server
2025 Datacenter 10.0.26100**, image `windows-2025-vs2026` / `20261123.321.1`.

Status and all six completed logs checked: **2026-12-01 14:56 UTC**. **Three Linux jobs passed;
three Windows jobs failed. AC15 failed on the original revision.** No original matrix job remains
pending; these outcomes do not establish a pass for the corrected tree.

| OS / existing job | Python | Actual outcome | Evidence |
|---|---|---|---|
| Linux / `pytest (3.12)` | CPython 3.12.16 | **4462 passed, 6 skipped in 1065.63 s**, exit 0 | [Job 142705619189](https://github.com/chpomob/pz-duel/actions/runs/46665339714/job/142705619189) |
| Linux / `pytest (3.13)` | CPython 3.13.18 | **4462 passed, 6 skipped in 1000.71 s**, exit 0 | [Job 142705619539](https://github.com/chpomob/pz-duel/actions/runs/46665339714/job/142705619539) |
| Linux / `pytest (3.14)` | CPython 3.14.10 | **4462 passed, 6 skipped in 985.45 s**, exit 0 | [Job 142705619228](https://github.com/chpomob/pz-duel/actions/runs/46665339714/job/142705619228) |
| Windows / `pytest-windows (3.12)` | CPython 3.12.10 | **6 failed, 4471 passed, 44 skipped, 3 warnings, 6 errors in 2209.92 s**, exit 1 | [Job 142705619550](https://github.com/chpomob/pz-duel/actions/runs/46665339714/job/142705619550) |
| Windows / `pytest-windows (3.13)` | CPython 3.13.17 | **7 failed, 4470 passed, 44 skipped, 3 warnings, 6 errors in 2407.60 s**, exit 1 | [Job 142705619240](https://github.com/chpomob/pz-duel/actions/runs/46665339714/job/142705619240) |
| Windows / `pytest-windows (3.14)` | CPython 3.14.10 | **7 failed, 4470 passed, 44 skipped, 3 warnings, 6 errors in 2192.71 s**, exit 1 | [Job 142705619323](https://github.com/chpomob/pz-duel/actions/runs/46665339714/job/142705619323) |

The completed Windows logs reproduce the same six P8 failures in each interpreter: the ready
POST's header/body timeout measurements in both code modes, and the saved request-bound cases in
both modes. Each job also has six teardown errors from aborted responses or empty readiness bodies.
Python 3.13 and 3.14 additionally fail P15's IPv6 `LOCALHOST.` HTTP case; Python 3.12 passes that case
in this run. The fixes and their local validation are recorded below. All Windows jobs retain 44
explicit skips (including the six game opt-ins, unsupported POSIX operations and the existing
execution-policy probe) and three UTF-8 reader warnings. The P8 generated-script tests executed;
none of those failure cases was skipped. The failed matrix prevents the rolling `test-build` job
from publishing.

### Local execution

The original P17 full local gate `python -m pytest -q -p no:cacheprovider`
finished with **4462 passed, 6 skipped in 845.89 s (14:05)**, **exit 0**. Its six skips are the
explicit real-game opt-in skips verified below; no executable PowerShell case was skipped locally.
This run used the original revision identified above. The following
existing checks were also executed on that revision with `python -m pytest`:

| Arguments after `-m pytest` | Actual outcome |
|---|---|
| `-q -p no:cacheprovider tests/test_stdlib_only.py tests/test_ci_workflows.py` | **238 passed in 22.43 s**, exit 0 |
| `-q -rs -p no:cacheprovider tests/test_phase4.py -k p15` | **95 passed, 508 deselected in 3.50 s**, exit 0 |
| `-q -rs -p no:cacheprovider tests/test_frozen.py tests/test_mod_package.py` | **114 passed in 52.39 s**, exit 0 |
| `-q -rs -p no:cacheprovider tests/test_integration_pz.py` | **12 passed, 6 skipped in 0.71 s**, exit 0 |

AC16 evidence comes from the executed P15 regressions, without adding an external request to
this working tree. `test_p15_blocks_before_underlying_io` verifies HTTP, DNS, connected socket
and datagram attempts against public/documentation, private and named non-loopback targets;
the underlying I/O spies receive **0 calls**. `test_p15_isolated_pytest_default_and_integration_contract`
creates a disposable pytest suite with an accidental HTTP `/ready` request: its default run
fails with `NetworkAccessBlocked`, and the underlying external-I/O sentinel is never created.
Collection/import and fixture setup/teardown are guarded too. Loopback IPv4/IPv6 HTTP `/start`,
TCP and datagrams pass. Explicit integration selections are tested in isolated subprocesses;
the actual game tests above remain skipped with `test du vrai jeu : lancer avec -m pz_integration`
at lines 139, 228, 301, 323, 402 and 527. No real-game test or P18 attempt was executed.

### Existing Windows build, smoke and release checks

The existing [build-windows job](https://github.com/chpomob/pz-duel/actions/runs/46665339714/job/142705618498)
**passed** on Windows Server 2025 Datacenter 10.0.26100, image `windows-2025-vs2026`
`20261123.321.1`, **Python 3.13.17**. It installed the unchanged hash-pinned
`packaging/requirements-build.txt`, ran
`python -m PyInstaller packaging/pz-duel.spec --distpath "$RUNNER_TEMP/dist" --workpath "$RUNNER_TEMP/build"`
and `python packaging/smoke_test.py "$RUNNER_TEMP/dist/pz-duel.exe"`. The log identifies build
`master-1008538`, full SHA above, built at **14:16:07 UTC**. At **14:16:49 UTC**, smoke reported
`Version passed`, `Normal run passed: UI, real mode, build, presets, mod fingerprint, exit code 0`,
`Forced end passed: 1 child process(es) ended with the parent`, and `Smoke test passed`.

Inspected `.github/workflows/tests.yml` and `.github/workflows/release.yml`: both retain the six
default combinations, full-history checkout, pinned action commits, Windows LF checkout, hashed
build requirements, existing PyInstaller/smoke commands and restricted publication permissions.
The tag release waits for both test matrices and keeps build → smoke → checksum → publish ordering.
The rolling `test-build` remains conditional on a master push after both matrices; P17 did not
initiate it. The 238 local workflow/stdlib tests include mutation checks for these protections.
No release workflow was triggered, no tag/release was created by P17, and no CI, packaging,
production, test, sandbox, balance or service-dependency file was changed in the original P17 run.
The review fixes below change the owning P8/P15/P16 files.

### Earlier Windows diagnostic evidence

Earlier Windows failures are available in the completed
[P15 run 46650426941](https://github.com/chpomob/pz-duel/actions/runs/46650426941), dated 2026-12-01,
revision `3cb140c9d1fda47f2196130ca887a4b127d79f78`. These are **historical diagnostic evidence**,
not results for the current matrix. All ran `python -m pytest -q -rs` on Windows Server 2025
10.0.26100:

| Interpreter | Actual earlier outcome | Evidence |
|---|---|---|
| CPython 3.12.10 | **7 failed, 4466 passed, 44 skipped, 3 warnings, 6 errors in 2523.43 s**, exit 1 | [Job 142652807857](https://github.com/chpomob/pz-duel/actions/runs/46650426941/job/142652807857) |
| CPython 3.13.17 | **6 failed, 4467 passed, 44 skipped, 3 warnings, 6 errors in 2445.55 s**, exit 1 | [Job 142652807849](https://github.com/chpomob/pz-duel/actions/runs/46650426941/job/142652807849) |
| CPython 3.14.10 | **7 failed, 4466 passed, 44 skipped, 3 warnings, 6 errors in 2532.25 s**, exit 1 | [Job 142652808056](https://github.com/chpomob/pz-duel/actions/runs/46650426941/job/142652808056) |

The P8 failures include `test_p8_each_request_has_the_configured_bound` (observed ready-request
elapsed times around 1.69–1.71 s violate the retained 1.8 s lower bound) and
`test_p8_response_request_timeout_cannot_enlarge_wait_bounds[request-*]` (one POST with an empty
body instead of the expected two requests). Six teardown errors expose `ConnectionAbortedError`
10053 or `JSONDecodeError` in `tests/doubles/launcher_check.py`. The Python 3.12/3.14 jobs also fail
P15's `test_p15_loopback_tcp_http_and_datagrams[6-LOCALHOST.]` with an HTTP timeout. Three warnings
report UTF-8 decoding errors; the existing execution-policy probe is skipped after
`Microsoft.PowerShell.Security` fails to load. These logs demonstrate actual Windows PowerShell
execution, but do not establish passing executable coverage.

### Review corrections in the owning steps

- **Archive integrity / AC17:** restored `plan.md` byte for byte to SHA-256
  `5bd0de431d3bf63d19664502324669ec237d72ae48b6951a7b990a324c9c9205` and restored the whole-file
  hash assertion. Execution evidence stays in this report; no suffix is excluded from verification.
- **P16 / AC17:** restored the readiness, common-go, recovery, rematch and API contract plus runtime
  durations in both architecture documents. The existing **31 doctest examples pass**; no required
  phrase, case, duration or archive assertion was removed.
- **P8:** set `HttpRequestMessage.Headers.ExpectContinue` to false before sending. The Windows
  .NET Framework `100 Continue` wait otherwise consumes about 350 ms before the service receives
  the readiness body, explaining the roughly 1.7 s observed remainder of a 2 s budget and the empty
  body with a 0.2 s budget. Requests now send that small JSON body immediately. The loopback double
  asserts that readiness POSTs do not request `100 Continue` and handles `ConnectionAbortedError`
  alongside the existing reset/broken-pipe disconnects. Body reads are inside the same error handling;
  malformed JSON still fails validation. The existing request timing bounds remain unchanged.
- **P15:** bind the HTTP test client's source address to the same IPv4/IPv6 family as its listener.
  This prevents Windows' refused IPv4 candidate for `LOCALHOST.` from exhausting the IPv6-only
  server's request interval before the IPv6 retry. Alias resolution and the guarded socket operations
  still execute; both protocol families and all external-network refusal assertions remain covered.

Review validation, run after these changes and before the full gate:

```sh
python -m doctest docs/campaigns/phase4/real-duel.md
python -m pytest -q -p no:cacheprovider tests/test_guest_launcher.py tests/test_phase4.py -k 'p15 or p8_each_request_has or p8_response_request_timeout or p8_response_poll_cannot or p8_tiny_response_poll'
```

Outcomes: **31 doctest examples passed**; **125 passed, 990 deselected in 35.02 s**, exit 0.
This includes both generated launcher modes, the original timeout lower/upper bounds, response
budget clamping, HTTP/TCP/datagram loopback, and the external-network isolation regressions.
No test skip was added or broadened. Windows-specific behavior still needs a corrected-tree CI run;
the Linux PowerShell results are not presented as Windows execution.

The review full gate `python -m pytest -q -rs -p no:cacheprovider` completed on the fix-round
working tree identified above: **4462 passed, 6 skipped in 854.65 s (14:14)**, **exit 0**, with completion
confirmed at **14:49:35 UTC**. The six skips are the existing explicit real-game opt-in cases at lines 139, 228,
301, 323, 402 and 527 of `tests/test_integration_pz.py`; no PowerShell case was skipped locally.
The full gate includes the existing stdlib, workflow, frozen/package and smoke regressions.

Until a corrected-tree matrix passes, **AC15 remains incomplete**. AC16's executed isolation
regressions cannot replace that matrix. AC18 remains **incomplete, 0 / 3**; P17 makes no real-duel
claim. P19 and overall phase-4 delivery remain incomplete.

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
