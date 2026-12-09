---
name: phase4-real-duel
spec: phase4-out-of-world-start
version: "1.0"
requirements: [R7, R8]
acceptance: [AC15, AC16, AC17, AC18]
steps: [P16, P17, P18, P19]
status: blocked
---

# Phase 4 — Real-duel evidence record

**AC18: INCOMPLETE. Actual attempts executed: 0 / 3.** P16 creates this record; P18 must supply
actual two-human observations. No phase-4 verification duel was executed during P16. The procedure,
empty slots and automated documentation checks below are not evidence of a completed round.
Historical failures remain in [BRIEF.md](BRIEF.md) and [findings.json](findings.json); they have not
been rewritten or relabelled as successful phase-4 attempts.

This record follows [R8, AC17 and AC18 in the approved spec](spec.md) and [P16/P18 in the plan](plan.md).
The spec identity is `phase4-out-of-world-start`, version `1.0`; its original `status: draft` metadata
is preserved byte for byte rather than silently changing the approved artifact. The plan retains
steps P1–P19, including its P10 review follow-up. Both archives already occupied their required paths
before P16. P19 appends the requested actual gate status to the plan, preserving the approved prefix
verbatim. The executable checks pin the entire current plan and independently verify the approved
prefix's original hash. Brief/findings/spec hashes still cover their unchanged complete files.
Execution details remain in this report. No root copy needs replacement.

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
python -m pytest -q tests/test_phase4_archive.py
python -m pytest -q -p no:cacheprovider
```

Since P21, `pytest.ini` collects only `tests`. The AC17 contract and archive integrity checks
are Python tests in `tests/test_phase4_archive.py`; report examples and historical caller
enumerations no longer decide the default CI result. Run that module for a focused check.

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

P16 originally kept its checks here under its documentation-only scope. P21 moves them to
`tests/test_phase4_archive.py`. When P18 records actual attempts, update the evidence assertions
in that module against the real observations.

[Automated contract and archive checks](../../../tests/test_phase4_archive.py) run as Python tests.

## P19 combined-branch review and delivery gate

**P19: BLOCKED — delivery/completion not approved.** Reviewed on 2026-12-01 from implementation
base `7b0386bb9c969bcd054a09c5bd2921735dd17123` (the step specifications immediately before P1)
to `58de44417a8baf8465799c8717a8feba2d30540a` (P17), with the two P19 evidence documents added
to the same combined review. The branch is clean at review admission. `git diff BASE --`, not the
last commit, defines the manifest below: **54 changed files, 14,542 insertions / 3,360 deletions**
before this evidence update. No service, UI, mod, configuration or test code changed in P19.

The review combines launcher preparation/HTTP/schema/launch ordering, captured listener authority,
engine transitions and final presence barriers, state serialization, UI actions/copy and test fixture
preparation. Passing a coordinator test alone is not treated as integration evidence. The following
existing executable regressions establish the behavior; the direct full-suite result is recorded
separately below. None of the missing real evidence is relabelled as a test pass.

### Combined paths and retained guarantees

Every path in the machine-readable manifest below was included, including files outside P19's edit
boundary. Inspection does not authorize edits to those files.

| Changed files reviewed together | Cross-file checks and disposition |
|---|---|
| `service/engine.py`, `service/share.py`, `service/state.py`, `service/guest_launcher.py`, `ui/app.js` | Local `ready`/compatibility `open_game` and invitation POST/GET converge on the same lobby/go. Explicit readiness, approved implicit readiness and current presence remain separate. Both code modes require current authorization. Listener revocation precedes unlocked teardown; partial arrival retains go retrieval. Status reads cannot clear a latch. |
| `service/rules.py`, `service/runtime.json`, `tests/test_rules.py` | Finite positive injected/disk durations; defaults 120/1/5; UPnP's independent 3 seconds and `PauseEmpty=true` retained. No preset/balance modification. |
| `service/announce.py`, both changed Lua files | All hold setters, restoration, command/report/capability handling and client stale-lock callbacks removed. Ordinary damage remains possible. `OnServerStarted`, paused-tick command/ack/beat publication and supported HUD announcements remain. |
| `tests/test_phase4.py`, `tests/test_match.py`, `tests/test_contract.py`, `tests/test_journal.py` | Both readiness orders; two current arrivals and contract/probes; cancel at all three AC3 barriers; repeated arrival renewals; bypass decisions; journal sequencing/redaction; countdown-boundary backlog; drift at running, disconnect/restart and replay. Shared fixtures authorize before arrival; they do not set a public go flag to bypass production checks. |
| `tests/test_share.py`, `tests/test_api_security.py`, `tests/test_secrets.py` | Both referee listeners, token/side/lobby mismatch, concurrent duplicates, partial arrival, admitted-before-invalidation requests, old authority, strict framing/verbs/routes, total read bounds, peer caps, no-store, log redaction. Unchanged `service/api.py` Host/Origin checks still protect new local actions via generic dispatch. |
| `tests/test_guest_launcher.py`, `tests/doubles/launcher_check.py` | Execute actual generated PowerShell; replace only inert service URL data with loopback and use observable executable clients. Test wrong code before side effects, current service remaining time with measured wall-clock offsets, malformed responses, request/body deadlines, interrupted wait, reopen/continuation and stale files. No simulated Python implementation of Wait-Go is substituted. Windows results remain a separate gate. |
| `tests/test_modes.py`, `tests/test_setup_flow.py`, `tests/test_phase3_p9f21.py`, `tests/test_phase3_p9f22.py`, `tests/test_phase3_p9f26.py`, `tests/test_announce.py` | Mock follows readiness/go/observed arrivals with no real client/network. Node renders the actual start/click code, escaped names/causes, UTF-8/locale handling and required warning; announcement recipient/cadence/sequence guarantees retained. Four non-allowlisted renames are reported below, not silently approved. |
| `tests/test_servers.py`, `tests/test_phase3_p9f31.py`, `tests/test_integration_pz.py`, `tests/test_platform_windows.py` | Defaulted state construction, build identity, process arguments/cwd/secrets, explicit integration selection and baseline fixture preservation. The conftest audit now preserves baseline declarations while permitting the positive opt-in guard required by R7. |
| `tests/conftest.py` | Guard collection and fixture lifetimes, resolution/TCP/datagrams and positive integration selection. Known child discovery dependencies are doubled before spawn. Python monkeypatches do not sandbox arbitrary subprocesses; actual generated requests in this suite are confined to loopback by the executable harness. |
| `README.md`, `README.fr.md`, both changed architecture documents, `tests/test_ci_workflows.py` | Bilingual readiness, late readiness, timeout/bypass decisions, renewed intervals, new phase-4 file/code versus legacy credentials, and post-connection injury risk agree. Rematch mutation checks changed from the obsolete same-file claim to renewal plus legacy-only reuse. Workflows themselves are unchanged. |
| `docs/campaigns/phase4/plan.md`, `real-duel.md` | Historical results remain identifiable; current review status is appended. Original plan prefix and current full-file integrity are both checked below. AC18 stays incomplete. |
| `.gitignore`, `docs/campaigns/phase4/run-steps.py` | Ignore addition covers only a runner log. Campaign automation is separate from application code; its false-green classification is a delivery blocker, reproduced below. It was never invoked by P19. |
| All changed `docs/campaigns/phase4/steps/` files | P4/P8/P10/P12/P13/P15 scope/review notes, P12 historical incomplete report and four saved attempt patches are historical artifacts. P8 fractional-time/clock-instrumentation defects and P12 lock/backlog findings are compared with final code/tests rather than assumed resolved from commit labels. Patches contain superseded hold code but are not executable production or collected tests. Historical incomplete statuses are not current gate passes. |

### Requirement, acceptance and findings traceability

Selectors below are function names in the indicated test modules; their parametrized cases are part
of the full default run. AC15 and AC18 require their additional platform/human evidence.

| Requirement / acceptance | Concrete final-tree witnesses |
|---|---|
| R1 / AC1 | `test_phase4.py::test_p9_local_readiness_orders_without_presence`, `test_p9_concurrent_local_actions_dispatch_once`; `test_setup_flow.py::test_p9f13_one_primary_action_whose_label_follows_the_lobby` |
| R1 / AC2 | `test_phase4.py::test_p9_referee_has_no_local_readiness_or_launch`; `test_share.py::test_p6_concurrent_ready_and_status_are_side_bound_and_idempotent`; executable `test_guest_launcher.py::test_p8_side_a_can_retrieve_its_current_go` |
| R1 / AC3 | `test_match.py::test_p12_ready_and_processes_cannot_replace_current_presence`, `test_p12_cancel_delayed_real_transition_never_resumes_start`, `test_p12_revalidates_prerequisites_before_each_transition`, `test_p12_countdown_boundary_reads_all_telemetry_before_running` |
| R2 / AC4 | `test_share.py::test_p6_concurrent_ready_and_status_are_side_bound_and_idempotent`, `test_p6_wrong_token_side_lobby_and_non_lobby_are_refused`, framing/total-deadline/peer-cap tests; local foreign Host/Origin cases in `test_api_security.py` |
| R2 / AC5 | `test_share.py::test_p6_delayed_first_status_survives_other_side_arrival`, `test_p6_admitted_request_rechecks_authority_after_invalidation`, `test_ac38_rematch_keeps_the_launcher_and_changes_the_token`; `test_phase4.py::test_p8_generated_gate_waits_through_expiry_and_rejects_rematch`; lifecycle journal tests |
| R3 / AC6 | `test_guest_launcher.py::test_p7_context_is_inert_complete_and_independent_of_generation_time`, `test_p7_each_invitation_input_changes_bytes_and_code`; `test_share.py::test_p7_served_context_binds_each_side_and_configured_wait` |
| R3 / AC7 | Executable `test_guest_launcher.py::test_p8_bad_response_never_launches`, `test_p8_each_request_has_the_configured_bound`, `test_p8_refused_connection_does_not_launch`, `test_p8_wrong_optional_code_precedes_installation_readiness_and_launch`; Windows execution still subject to AC15 |
| R3 / AC8 | `test_guest_launcher.py::test_p8_pending_uses_service_remaining_then_launches_once`, `test_p8_clock_offset_exposes_a_wall_clock_countdown_regression`, `test_p8_local_failure_leaves_readiness_false`; real coordinator expiry/stale-file test in `test_phase4.py` |
| R4 / AC9 | `test_phase4.py::test_p3_arrival_continuations_renew_from_decision_and_keep_go`; `test_match.py::test_p12_two_late_arrivals_cannot_clear_a_timeout`, `test_p12_arrival_renewals_keep_one_go_and_require_presence`, `test_p12_disconnection_at_countdown_cannot_wait_past_arrival_deadline`; host continuation does not relaunch |
| R4 / AC10 | `test_rules.py::test_go_timing_rejects_invalid_values`; injected runtime checks and `test_p3_late_readiness_latches_before_mutation_and_continues_once` in `test_phase4.py`; listener and generated request-bound regressions |
| R4 / AC11 | `test_phase4.py::test_p4_bypass_blocks_even_explicit_readiness_until_approval`, `test_p4_early_approval_preserves_deadline_and_requires_current_presence`, `test_p4_post_go_bypass_keeps_go_and_arrival_interval`, `test_p5_legacy_credentials_reconnect_on_rematch_requires_new_approval`; actual FakeMod observations in `test_match.py` |
| R5 / AC12 | `test_match.py::test_p10_complete_match_without_hold_commands_or_results`, `test_p10_server_executable_source_has_no_hold_operations`, `test_p14_waiting_preserves_admin_flags_and_does_not_restore_live_needs`; client executable source/removal and legacy-message regressions |
| R5 / AC13 | `test_match.py::test_caps_leave_at_server_start_with_pause_empty`, `test_paused_ticker_reads_applies_and_acks`, `test_p10_drift_baseline_opens_at_running`, existing acquired-drift/restart/replay tests; unchanged `test_replay.py`, `test_clock.py` |
| R6 / AC14 | `test_phase4.py` P13 UI host/referee normal, partial-arrival, timeout, bypass, cancel and duplicate-action cases; `test_phase3_p9f21.py` actual renderer/escaping/locale cases; positive waiting announcements; journal transition idempotence |
| R7 / AC15 | Direct full suite below, existing `test_stdlib_only.py`, workflow/frozen/mod-package/smoke regressions; six current CI jobs below. **Incomplete until the six environments pass.** |
| R7 / AC16 | `test_phase4.py` P15 tests: rejection before underlying I/O, loopback HTTP/TCP/datagrams, collection/setup/teardown isolation, child discovery doubles and marker-expression positive/negative controls |
| R8 / AC17 | All four current flow documents and the executable documentation/archive contract in this report; no old phase-4 file reuse or connected-player protection claim |
| R8 / AC18 | **INCOMPLETE, P18 BLOCKED, 0 / 3 attempts.** Read-only inventory found 27 local match journals, none with phase-4 ready/go records; newest is the historical failed `3360255bf6e840ee9588a8930d8f2814` from 2026-11-29. No two-human outside-world wait, current build/version/match identity, connection skew or health/damage observations establish a qualifying completed round. No real attempt launched by P19. Operator review required. |

F1–F8 are checked against the combined changes: F1 outside-world launch gating plus honest residual
risk (AC1/2/7/14); F2 capability-gated setters removed (AC12); F3 invisible/attack-suppression controls
removed (AC12); F4 no replacement god mode or bite-protection claim, actual injury evidence still
missing (AC12/18); F5 multiplier/simulation/clock/needs restoration removed (AC12/13); F6 client
hold channel and referee hold/release orchestration removed while legitimate drift rebasing remains
(AC12/13); F7 empty-server pause/startup/paused-tick communications retained (AC10/13); F8 existing
stdlib listener and batch/PowerShell extended with current authority and exact served-file hashing
(AC4–8/16). No game reverse engineering, new protection or balance change was used to close a finding.

### Final caller enumeration

Repository-wide `rg` plus AST enumeration of every Python file in `service/` and `tests/` found:

- Production `build_launcher`: only `Engine._side_invite`, supplying mandatory side/lobby/token,
  both URLs and all three durations. Every test invocation supplies/forwards `invitation`, except
  the intentional missing-context refusal in `test_p7_context_is_required`. The forwarding wrapper
  `test_share.py::unique_generation` asserts and forwards that keyword. New callers include
  `gate_launcher` and the real coordinator reopen/stale regression.
- Production `ShareServer`: both side-specific branches of `Engine._open_share`, each using
  captured `_SideShare`, side, lobby and request duration. `ShareServer.__init__` forwards these
  to `ShareHTTPServer`. Five download/socket-only test fixtures intentionally retain no start
  authority, so their readiness routes refuse rather than generate ungated launchers; the security
  fixture and actual engine listeners provide it.
- `MatchState`: `Engine.__init__`/`_begin`, integration `match_state`, both match-state tests,
  build-identity test, new phase-4 projections and server fixture/tests all retain compatible
  default construction. State defaults never grant readiness or go.
- `MatchAnnouncer.waiting`: `RealMatch.pump`, the three waiting-announcement tests,
  `test_each_announcement_carries_its_nature` and the server/client acknowledgement integration
  all use the two-argument API. Zero live `held_player`, `HOLD_CALLS`, `holdNotice`,
  `heldPlayersNotice`, `waiting_frozen`, `hold_time` or `release_time` references remain in
  `service/`, `ui/` or shipped Lua.
- Dynamic paths rechecked together: `ShareHandler` → captured facade → coordinator, generic
  `Handler._post_action` → local actions, launcher downloads → current cached side bytes,
  UI clicks → `ready`/`continue_start`/`cancel`, RealMatch observations/countdown/running and
  drift/restart callbacks, mock readiness/authorization/arrival, invalidation/rematch/teardown.
  Unknown external/manual consumers remain observable bypasses, not assumed migrated clients.

No known live consumer remains on the removed protocol. This caller result does not approve the
out-of-allowlist test replacements or establish real-game evidence.

### Outstanding findings and scope stop

**P19-RUNNER (delivery blocker; owner: campaign runner).**
`docs/campaigns/phase4/run-steps.py::suite` returns success for nonzero pytest results if the regex
extracts no `FAILED` ids. It also returns success after all failed cases pass isolated reruns.
`step` can then amend/push a success commit; it does not evaluate P17/P18 evidence before delivery.
This violates the requirement for an actually green full suite and the real-evidence gate.

Reproduction extracted only the final `suite` function with `ast`, injected a bounded `run` double,
and executed it without calling `step`, launching tests or pushing anything:

| Injected pytest results | Actual `suite()` result |
|---|---|
| exit 2, `ERROR tests/test_x.py - ImportError` / `1 error in 0.1s` | success `True`, no failed ids extracted, empty flake list |
| exit 1, `FAILED tests/test_x.py::test_x - AssertionError`, then isolated exit 0 | success `True`, with `tests/test_x.py::test_x` listed as an ignored flake |

Required correction: only the direct full-suite exit 0 may pass; other results remain failures
until a complete rerun passes. Delivery must also refuse incomplete P17/P18. The runner is outside
P19's allowed files. **Stopped at that edit boundary; runner unchanged.** This report and direct
commands are the evidence, not the runner's green classification. Separate authorized runner work
and regressions are required; do not amend/push/publish through it as a P19 success.

**P19-ALLOWLIST (scope blocker; owners P9/P11).** AST comparison against the implementation base
finds exactly four removed test names outside the immutable spec's failure allowlist:

| Original | Replacement | Owner / preserved guarantee |
|---|---|---|
| `tests/test_announce.py::test_first_player_in_is_told_why_nothing_moves` | `test_first_player_in_is_told_they_are_waiting` | P11: both languages/sides, recipient filtering, repeat cadence, two-player silence and truthful world-running copy |
| `tests/test_modes.py::test_open_game_waits_for_the_guest` | `test_open_game_readies_host_with_zero_guests` | P9: prerequisites, no pre-go launch, one post-go launch with zero connected players |
| `tests/test_modes.py::test_open_game_waits_for_the_guest_in_mock_too` | `test_open_game_readiness_and_go_in_mock_too` | P9: readiness/go, two simulated launches and duplicate refusal |
| `tests/test_setup_flow.py::test_ac29_actions_keep_their_five_names` | `test_ac29_actions_keep_legacy_names_and_add_start_decisions` | P9: legacy action inventory retained and new actions covered |

The plan explicitly justifies several additional contradictions, including the rewritten
`test_modes.py::test_open_game_waits_for_the_client_to_exit_before_relaunching` and
`test_failed_open_game_leaves_the_next_attempt_free`, missing-listener launcher refusal in
`test_share.py::test_ac42_taken_port_keeps_the_lobby_and_the_save` and
`test_ac42_entered_address_keeps_the_notice`, the action inventory changes and the P9F22 UI
adjacency change. Those justifications and equivalent coverage are evidence, not permission
to expand the user's stricter allowlist. Resolve the discrepancy with the owning steps/operator
before claiming scope compliance. All affected test files are outside P19's edit boundary; none
was edited, renamed, deleted, skipped or indirectly replaced by P19. The executable audit below
makes any additional undeclared removal fail. Existing P14 witness/mutation checks retain the
non-obsolete guarantees for every actually allowlisted replacement.

### Eleven fake-done shortcut checks

| Shortcut checked | Combined diff/test evidence and gate result |
|---|---|
| 1. Review only the latest commit | Full implementation-base diff, 54-path manifest, final caller enumeration; test/doc/archival changes included. |
| 2. Treat a process or presence as readiness | Separate explicit/implicit/presence fields; P2/P4/P9 and RealMatch AC3 tests. |
| 3. Gate only one supported launch path or code mode | Host action plus both generated variants; referee side A/B; P7/P8/P9 executable cases. |
| 4. Treat an error/timeout or late readiness as permission | Strict response validation, latched timeout and explicit decisions; P3/P6/P8 boundary/refusal cases. |
| 5. Reset a budget, mint another go or relaunch on continue/poll | Service monotonic deadlines; renewed arrival interval with same go; P3/P9/P12 idempotence and repeated renewal cases. |
| 6. Silently accept legacy bypass as normal readiness | Side/cause, persistent degradation, immediate pre-go approval and current-presence implicit readiness; P4/P5/P12/P13. |
| 7. Reuse stale authority/files or trust an admitted request after cancel | Captured side/lobby/token, invalidation and served bytes/code rotation; P5/P6/P7/P8/P9/P12 barriers. |
| 8. Rename the hold or remove legitimate pause/drift/announcement work | Executable setter/control absence plus ordinary damage/admin preservation and positive paused-tick/drift/replay/HUD tests; P10–P14. |
| 9. Weaken/delete tests, hide network traffic or call a red suite green | P14 witnesses, P15 negative controls and direct exit code; **BLOCKED** by the runner defect and non-allowlisted replacements above. |
| 10. Present old/partial CI or a build as the six-environment gate | Exact reviewed revision and separate job outcomes; pending/failing jobs do not pass AC15. No workflow or packaging change. |
| 11. Substitute mock/procedure/absent damage records for a real completed injury-free duel | **BLOCKED: AC18 incomplete, 0 / 3.** All attempt slots remain unexecuted, health observations missing; operator review, no fourth attempt or protection/balance workaround. |

### Current execution evidence

The direct local full default gate completed with **4462 passed, 6 skipped in 847.96 s (0:14:07)**,
**exit 0**, confirmed at **2026-12-01 15:41:16 UTC**. Command:

```sh
.venv/bin/python -m pytest -q -p no:cacheprovider
```

Environment: Linux x86_64, glibc 2.39, CPython **3.14.7** (Clang 22.1.3), pytest **9.2.0**,
PyYAML **6.0.3**, PowerShell **7.4.6**. The production/test tree is exactly that of `58de444`;
its production digest is recorded below. The test digest below was refreshed for P20 as
described in the audit update. Only the two evidence documents changed during the baseline run.
The six skips are the existing real-game opt-ins; no generated PowerShell test was skipped locally.
This full run includes the stdlib, workflow, frozen/mod-package, security, replay, recovery and
network-isolation checks. The complete captured stdout/stderr is retained in the
[P19 baseline pytest transcript](#p19-baseline-pytest-transcript) below, SHA-256
`66f5b1df6319d2fb81bca796ec0c277487020862e8d03c57d598ee71aefdc1fa`.
The transcript preserves the original bytes; its digest is checked by the executable audit.
It records the historical run before the documentation audit joined default pytest collection.

The initial 24 P19 audit examples were run before these evidence edits: **10 failed** because no
P19 record or actual plan status existed. The original **61 examples** (31 retained AC17 checks and
30 P19 checks) passed. This review adds one transcript-integrity check, for **62 examples**.
They are executable below; they cover the exact changed-path set,
production/test tree identity, final launcher callers and undisclosed test removals. They do not
claim to verify human play or remote job outcomes.

Current six-environment CI: [run 46679050380](https://github.com/chpomob/pz-duel/actions/runs/46679050380),
HEAD `58de44417a8baf8465799c8717a8feba2d30540a`. At the initial check (2026-12-01 15:31 UTC), all
six test jobs were still running; Windows build/smoke had passed. Latest read-only observation:
**2026-12-01 15:43 UTC**, same HEAD and outcomes below. P19 did not dispatch CI, change a
workflow or initiate publication.

| Environment / current job | Observed outcome | Evidence |
|---|---|---|
| Linux / Python 3.12 | **in progress; not passed** | [Job 142754963733](https://github.com/chpomob/pz-duel/actions/runs/46679050380/job/142754963733) |
| Linux / Python 3.13 | **in progress; not passed** | [Job 142754963709](https://github.com/chpomob/pz-duel/actions/runs/46679050380/job/142754963709) |
| Linux / Python 3.14 | **in progress; not passed** | [Job 142754963522](https://github.com/chpomob/pz-duel/actions/runs/46679050380/job/142754963522) |
| Windows / Python 3.12 | **in progress; not passed** | [Job 142754963561](https://github.com/chpomob/pz-duel/actions/runs/46679050380/job/142754963561) |
| Windows / Python 3.13 | **in progress; not passed** | [Job 142754962919](https://github.com/chpomob/pz-duel/actions/runs/46679050380/job/142754962919) |
| Windows / Python 3.14 | **in progress; not passed** | [Job 142754964028](https://github.com/chpomob/pz-duel/actions/runs/46679050380/job/142754964028) |
| Windows build/smoke (separate from the six test jobs) | **passed** | [Job 142754963518](https://github.com/chpomob/pz-duel/actions/runs/46679050380/job/142754963518) |

**Required CI follow-up — owner: campaign runner / next P19 reviewer.** This table is a dated
observation, not a live status. At the next P19 evidence review, and before changing AC15 or
claiming delivery, query the run again from the repository root:

```sh
gh run view 46679050380 --repo chpomob/pz-duel --json headSha,status,conclusion,jobs
```

Verify `headSha`, then replace every pending row with its terminal conclusion and completed-log
test summary, record the observation time and commit the evidence update. If jobs are still
running, retain the incomplete status and this follow-up. This run covers `58de444` only;
the fix-round revision also needs all six passing jobs, including the newly collected audit,
before AC15 can close. A passed build/smoke job cannot close that gate.

**AC15 remains incomplete. AC18 remains incomplete. P19 remains blocked.** No required code fix
was applied within P19's production boundary. Findings requiring other files stop at the boundary
described above. The combined review was repeated after the evidence changes: production, tests,
UI and shipped mod still match the reviewed tree. The original review covered 54 files and its 61
documentation checks passed. This fix round adds `pytest.ini` to the inventory (55 files) so those
checks run by default, preserves the baseline transcript here, and adds its integrity check.
The historical 4462-pass result does not include that newly collected doctest item.

Fix-round validation: default pytest collection finds **4469 items**, including this report.
The focused command below passed **249 tests**; standalone doctest passed **62 examples**.
In a disposable checkout, default collection with `-k real-duel` passed on the clean copy,
then failed after a production-source edit and, separately, after a transcript edit. These
negative controls verify that the collected audit rejects stale evidence. The full default
suite was not rerun in this fix round; the production and test-source digests are unchanged.

```sh
.venv/bin/python -m pytest -q -p no:cacheprovider docs/campaigns/phase4/real-duel.md tests/test_ci_workflows.py tests/test_wait_budget.py
```

### Executable P19 evidence audit

P20 audit update: the reviewed revision is now `35e8010`, including P20 and its first fix round.
Review of the changes since `58de444` found no production edits. The test changes classify peer
disconnects, retain invalid-body and callback failures, and require complete readiness bodies
before measuring request bounds. A1 is enforced by `StartService.__exit__` for every caller;
A2 has a 30 s client receive timeout beyond the 3 s server body timeout. The P20 socket
regressions passed (30 cases). The refreshed manifest includes `steps/P20-spec.md` (56 paths),
and the test digest pins these reviewed changes. The baseline transcript and its digest remain
historical evidence. P17, P18, P19-RUNNER and P19-ALLOWLIST remain blockers; this update does
not establish Windows CI success or real-game acceptance. In a disposable checkout, the
refreshed audit passed on the clean tree and failed separately after a test-source edit, a
production-source edit and a baseline-transcript edit. The integrity checks remain active.

P20 fix-round verification: `.venv/bin/python -m pytest -q -p no:cacheprovider` completed
with **4493 passed, 6 skipped in 861.90 s (0:14:21)**, **exit 0**. This includes the
refreshed evidence doctest and all 30 P20 socket cases. The six skips remain the existing
real-game opt-ins; no generated PowerShell case was skipped locally.

The historical P19/P20 record below pins the production and test files reviewed at that time,
with relative paths and NUL separators in the SHA-256 input. Its manifest included P19's two
evidence documents and `pytest.ini`, which then enabled default collection of this report.
Evidence-document bytes are excluded from the production digest. P21 moves the checks to Python
and records its updated tree manifest separately below; AC17 continues to pin the **entire
current plan** as well as its approved prefix.

<!-- P19-GATE
{
  "status": "blocked",
  "base": "7b0386bb9c969bcd054a09c5bd2921735dd17123",
  "reviewed_head": "35e80104fcf5c11eb7f837decdd8f568ee0d519a",
  "production_sha256": "87a9e661c1886d45f1e79a78ea6f3a061d1a295e34042d29913d553f2e7ad334",
  "tests_sha256": "ad7ef54ea17623047ce7b9eb8dc9942e317c6f5bb77cb2ad8beb4a05bbd94400",
  "blockers": [
    "P17",
    "P18",
    "P19-RUNNER",
    "P19-ALLOWLIST"
  ],
  "non_allowlisted_renames": [
    "tests/test_announce.py::test_first_player_in_is_told_why_nothing_moves",
    "tests/test_modes.py::test_open_game_waits_for_the_guest",
    "tests/test_modes.py::test_open_game_waits_for_the_guest_in_mock_too",
    "tests/test_setup_flow.py::test_ac29_actions_keep_their_five_names"
  ],
  "reviewed_paths": [
    ".gitignore",
    "README.fr.md",
    "README.md",
    "docs/campaigns/phase4/plan.md",
    "docs/campaigns/phase4/real-duel.md",
    "docs/campaigns/phase4/run-steps.py",
    "docs/campaigns/phase4/steps/P10-attempt1.patch",
    "docs/campaigns/phase4/steps/P10-spec.md",
    "docs/campaigns/phase4/steps/P12-report.md",
    "docs/campaigns/phase4/steps/P12-review-attempt3.md",
    "docs/campaigns/phase4/steps/P12-spec.md",
    "docs/campaigns/phase4/steps/P13-spec.md",
    "docs/campaigns/phase4/steps/P15-attempt1.patch",
    "docs/campaigns/phase4/steps/P15-review3.md",
    "docs/campaigns/phase4/steps/P15-spec.md",
    "docs/campaigns/phase4/steps/P20-spec.md",
    "docs/campaigns/phase4/steps/P4-spec.md",
    "docs/campaigns/phase4/steps/P8-attempt1.patch",
    "docs/campaigns/phase4/steps/P8-attempt2.patch",
    "docs/campaigns/phase4/steps/P8-review-attempt2.md",
    "docs/campaigns/phase4/steps/P8-spec.md",
    "docs/design/en/02-two-server-architecture.md",
    "docs/design/fr/02-archi-deux-serveurs.md",
    "mods/duelcore/42.21/media/lua/client/DuelHud.lua",
    "mods/duelcore/42.21/media/lua/server/DuelCore.lua",
    "pytest.ini",
    "service/announce.py",
    "service/engine.py",
    "service/guest_launcher.py",
    "service/rules.py",
    "service/runtime.json",
    "service/share.py",
    "service/state.py",
    "tests/conftest.py",
    "tests/doubles/launcher_check.py",
    "tests/test_announce.py",
    "tests/test_api_security.py",
    "tests/test_ci_workflows.py",
    "tests/test_contract.py",
    "tests/test_guest_launcher.py",
    "tests/test_integration_pz.py",
    "tests/test_journal.py",
    "tests/test_match.py",
    "tests/test_modes.py",
    "tests/test_phase3_p9f21.py",
    "tests/test_phase3_p9f22.py",
    "tests/test_phase3_p9f26.py",
    "tests/test_phase3_p9f31.py",
    "tests/test_phase4.py",
    "tests/test_platform_windows.py",
    "tests/test_rules.py",
    "tests/test_secrets.py",
    "tests/test_servers.py",
    "tests/test_setup_flow.py",
    "tests/test_share.py",
    "ui/app.js"
  ]
}
-->

[Automated contract and archive checks](../../../tests/test_phase4_archive.py) run as Python tests.

### P19 baseline pytest transcript

Captured stdout/stderr from the direct full-suite run recorded above. The exit code (0)
was recorded separately by the invoking process. This transcript does not include CI results.

<!-- P19-BASELINE-LOG -->
```text
........................................................................ [  1%]
........................................................................ [  3%]
........................................................................ [  4%]
........................................................................ [  6%]
........................................................................ [  8%]
........................................................................ [  9%]
........................................................................ [ 11%]
........................................................................ [ 12%]
........................................................................ [ 14%]
........................................................................ [ 16%]
........................................................................ [ 17%]
........................................................................ [ 19%]
........................................................................ [ 20%]
........................................................................ [ 22%]
........................................................................ [ 24%]
........................................................................ [ 25%]
........................................................................ [ 27%]
........................................................................ [ 29%]
........................................................................ [ 30%]
.................................................s...s..ssss............ [ 32%]
........................................................................ [ 33%]
........................................................................ [ 35%]
........................................................................ [ 37%]
........................................................................ [ 38%]
........................................................................ [ 40%]
........................................................................ [ 41%]
........................................................................ [ 43%]
........................................................................ [ 45%]
........................................................................ [ 46%]
........................................................................ [ 48%]
........................................................................ [ 49%]
........................................................................ [ 51%]
........................................................................ [ 53%]
........................................................................ [ 54%]
........................................................................ [ 56%]
........................................................................ [ 58%]
........................................................................ [ 59%]
........................................................................ [ 61%]
........................................................................ [ 62%]
........................................................................ [ 64%]
........................................................................ [ 66%]
........................................................................ [ 67%]
........................................................................ [ 69%]
........................................................................ [ 70%]
........................................................................ [ 72%]
........................................................................ [ 74%]
........................................................................ [ 75%]
........................................................................ [ 77%]
........................................................................ [ 78%]
........................................................................ [ 80%]
........................................................................ [ 82%]
........................................................................ [ 83%]
........................................................................ [ 85%]
........................................................................ [ 87%]
........................................................................ [ 88%]
........................................................................ [ 90%]
........................................................................ [ 91%]
........................................................................ [ 93%]
........................................................................ [ 95%]
........................................................................ [ 96%]
........................................................................ [ 98%]
........................................................................ [ 99%]
....                                                                     [100%]
4462 passed, 6 skipped in 847.96s (0:14:07)
```


## P21 — Default CI and current share availability

P21 removes Markdown doctest collection. All AC17 documentation assertions, the exact
brief/findings/spec/plan hashes, the approved plan prefix and baseline transcript hash,
reviewed production/test tree integrity, scope and traceability checks move to
`tests/test_phase4_archive.py`. Digest paths use POSIX spelling on Linux and Windows.
The report's caller list remains historical evidence and imposes no caller-count constraint.
The P19/P20 manifest above remains historical; the P21 manifest below pins this revision.

Share availability is read from the bound, unrevoked listener. State and local launcher
reads refresh the invitation, links, refusal and optional code together when availability
changes, reusing the cached mod. A late bind and a revocation are checked on their first
read, without a pump pass, sleep or retry. P7 reads `/api/state` at assertion time and retains
409/`LauncherRefused`, the other side's download and exact local/shared byte equality.
Twenty-four referee lobby starts cover both code modes, no blocked side and either blocked
side, comparing the initial publication and current API state with actual TCP/HTTP service.
The test port allocator checks both adjacent referee ports; checking B alone never reserved A.

Local validation on 2026-12-01, Linux / CPython 3.14.7, implementation commit
`de0c3fac56cd00bbc48c90bc22d4a7842d79bfd3`:

- `.venv/bin/python -m pytest -q -p no:cacheprovider`: **4529 passed, 6 skipped in
  861.11 s (0:14:21)**, exit 0. The skips are the existing real-game opt-ins.
- Focused share/coordinator checks: **35 passed**. After migrating the last listener
  double, the focused share checks passed **33 tests** (202 deselected).
- Collection changes: one report doctest removed, **10 Python archive items** and
  **27 share regressions** added (24 lobby starts + 3 immediate-read cases), net **+36 items**.
- Archive/stdlib checks: **11 passed**. A disposable checkout passed all **10 archive
  tests**; separate production, test, plan suffix, approved-prefix and baseline-log
  mutations each failed the intended integrity check. Removing the invitation refresh
  made all **3 immediate-read regressions fail**, as expected.

CI run [46719063809](https://github.com/chpomob/pz-duel/actions/runs/46719063809)
finished **successfully, all eight jobs green**, for implementation `de0c3fac56cd00bbc48c90bc22d4a7842d79bfd3`.
`gh run watch 46719063809 --exit-status` completed with **exit 0**. Completed job logs and
conclusions checked at **2026-12-01 19:31 UTC**; actual per-job counts follow.

| Job | Actual result | Evidence |
|---|---|---|
| `build-windows` | **Build + smoke passed (no pytest suite in this job)** | [Job 142899151502](https://github.com/chpomob/pz-duel/actions/runs/46719063809/job/142899151502) |
| `pytest (3.12)` | **4529 passed, 6 skipped in 994.35s (0:16:34)** | [Job 142899151337](https://github.com/chpomob/pz-duel/actions/runs/46719063809/job/142899151337) |
| `pytest (3.13)` | **4529 passed, 6 skipped in 1178.96s (0:19:38)** | [Job 142899151541](https://github.com/chpomob/pz-duel/actions/runs/46719063809/job/142899151541) |
| `pytest (3.14)` | **4529 passed, 6 skipped in 1115.77s (0:18:35)** | [Job 142899151386](https://github.com/chpomob/pz-duel/actions/runs/46719063809/job/142899151386) |
| `pytest-windows (3.12)` | **4544 passed, 44 skipped, 3 warnings in 2412.32s (0:40:12)** | [Job 142899150787](https://github.com/chpomob/pz-duel/actions/runs/46719063809/job/142899150787) |
| `pytest-windows (3.13)` | **4544 passed, 44 skipped, 3 warnings in 2374.50s (0:39:34)** | [Job 142899151480](https://github.com/chpomob/pz-duel/actions/runs/46719063809/job/142899151480) |
| `pytest-windows (3.14)` | **4544 passed, 44 skipped, 3 warnings in 2338.42s (0:38:58)** | [Job 142899152110](https://github.com/chpomob/pz-duel/actions/runs/46719063809/job/142899152110) |
| `test-build` | **Build + smoke passed (no pytest suite in this job)** | [Job 142927175391](https://github.com/chpomob/pz-duel/actions/runs/46719063809/job/142927175391) |

**P21 VALIDATED.** These results validate the production/test digests below. This subsequent
evidence update changes only this report. Windows retains its existing 44 skips; none of the
P21 regressions has a platform skip. No CI workflow or service dependency changed.

The phase-4 real-duel gate remains incomplete, 0 / 3; P21 supplies no actual-game evidence.

<!-- P21-GATE
{
  "status": "blocked",
  "base": "7b0386bb9c969bcd054a09c5bd2921735dd17123",
  "reviewed_head": "7c3310de5c4e68a10545d66af4be4b10cfca4c67",
  "production_sha256": "954e42006f3a4659f75df6ccb8b2d24bd932afb3b08068fd07a2cf8789aeba8e",
  "tests_sha256": "2c1f2adb690dc1a1d28115ecbf630dee22303f0f705a2dce1c6a770cc0435115",
  "blockers": [
    "P17",
    "P18",
    "P19-RUNNER",
    "P19-ALLOWLIST"
  ],
  "non_allowlisted_renames": [
    "tests/test_announce.py::test_first_player_in_is_told_why_nothing_moves",
    "tests/test_modes.py::test_open_game_waits_for_the_guest",
    "tests/test_modes.py::test_open_game_waits_for_the_guest_in_mock_too",
    "tests/test_setup_flow.py::test_ac29_actions_keep_their_five_names"
  ],
  "reviewed_paths": [
    ".gitignore",
    "README.fr.md",
    "README.md",
    "docs/campaigns/phase4/plan.md",
    "docs/campaigns/phase4/real-duel.md",
    "docs/campaigns/phase4/run-steps.py",
    "docs/campaigns/phase4/steps/P10-attempt1.patch",
    "docs/campaigns/phase4/steps/P10-spec.md",
    "docs/campaigns/phase4/steps/P12-report.md",
    "docs/campaigns/phase4/steps/P12-review-attempt3.md",
    "docs/campaigns/phase4/steps/P12-spec.md",
    "docs/campaigns/phase4/steps/P13-spec.md",
    "docs/campaigns/phase4/steps/P15-attempt1.patch",
    "docs/campaigns/phase4/steps/P15-review3.md",
    "docs/campaigns/phase4/steps/P15-spec.md",
    "docs/campaigns/phase4/steps/P20-spec.md",
    "docs/campaigns/phase4/steps/P21-spec.md",
    "docs/campaigns/phase4/steps/P4-spec.md",
    "docs/campaigns/phase4/steps/P8-attempt1.patch",
    "docs/campaigns/phase4/steps/P8-attempt2.patch",
    "docs/campaigns/phase4/steps/P8-review-attempt2.md",
    "docs/campaigns/phase4/steps/P8-spec.md",
    "docs/design/en/02-two-server-architecture.md",
    "docs/design/fr/02-archi-deux-serveurs.md",
    "mods/duelcore/42.21/media/lua/client/DuelHud.lua",
    "mods/duelcore/42.21/media/lua/server/DuelCore.lua",
    "service/announce.py",
    "service/engine.py",
    "service/guest_launcher.py",
    "service/rules.py",
    "service/runtime.json",
    "service/share.py",
    "service/state.py",
    "tests/conftest.py",
    "tests/doubles/launcher_check.py",
    "tests/test_announce.py",
    "tests/test_api_security.py",
    "tests/test_ci_workflows.py",
    "tests/test_contract.py",
    "tests/test_guest_launcher.py",
    "tests/test_integration_pz.py",
    "tests/test_journal.py",
    "tests/test_match.py",
    "tests/test_modes.py",
    "tests/test_phase3_p9f21.py",
    "tests/test_phase3_p9f22.py",
    "tests/test_phase3_p9f26.py",
    "tests/test_phase3_p9f31.py",
    "tests/test_phase4.py",
    "tests/test_phase4_archive.py",
    "tests/test_platform_windows.py",
    "tests/test_rules.py",
    "tests/test_secrets.py",
    "tests/test_servers.py",
    "tests/test_setup_flow.py",
    "tests/test_share.py",
    "ui/app.js"
  ],
  "validated_implementation": "de0c3fac56cd00bbc48c90bc22d4a7842d79bfd3",
  "ci_run": 46719063809,
  "ci_conclusion": "success"
}
-->
