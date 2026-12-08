---
name: phase5-p3
step: P3
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P3 — Replace latched expiry with phase-local reconciliation
## Problème
Update `_open_start`, `_reset_start`, `_reconcile_start`, `_project_start`, `_maybe_issue_go` and presence admission in `_change_state`. Reconcile expiration from the already admitted state before readiness, presence or decisions. Record one `timeout` per expired active phase, preserving ordered A/B missing-side snapshots separately from live flags. Set expiration metadata without a timeout decision, degradation, renewal or authorization revocation. Retain fixed UTC conversion and monotonic elapsed timing. On readiness-to-go, clear readiness-local metadata and open a fresh arrival window; on arrival completion or invalidation, clear timing and timeout snapshot. Once complete, do not reopen arrival on countdown disconnection. Readiness can expire while a real bypass still blocks go, even with no effective-readiness sides missing.
## Exigences de la spec couvertes
- **R1** — Service deadlines are informative. Keep `go_timeout_s` (default 120 seconds) as the readiness window measured from playable-lobby opening and the independent arrival window measured from the unique go. Reconcile expiration before admitting late readiness, presence or host decisions; publish expiration and journal one `timeout` fact per expired active phase, with the phase and sides missing from the already admitted state. Expiration does not set a blocking latch, create a pending host decision, mark a start degraded, renew a window, or revoke otherwise valid authorization. Wall-clock changes cannot change elapsed-time behavior or the published UTC deadline of an already active window. A completed or invalidated phase has no active deadline; reconnecting during countdown does not open a new arrival window or reauthorize an already completed launch path.
- **R2** — The normal path progresses without host continuation at any elapsed service-window time. Issue exactly one common go per lobby when both sides have effective readiness and no bypass decision remains; explicit readiness is idempotent and an approved bypass supplies implicit readiness only while its side is connected. Allow current authorized clients to retrieve that same go after arrival expiration. Start countdown on observation of both connected players after go and the existing contract/probe checks; recheck current presence and start authority before running. Preserve no launch before go, at most one service-managed client, launch deduplication, host/referee distinctions and existing retry after a failed spawn. An informative expiration encountered during preparation, process inspection, dispatch or journal writing cannot itself stop this progression.
- **R6** — Preserve journal and replay compatibility and atomic lifecycle boundaries. Keep the existing vocabulary and meaning of `ready`, `timeout`, `continue`, `go` and `start_invalidated`, including phase/missing-side data and actual transition order; remove only continuations no longer required by normal expiration. Concurrent reads and duplicate actions cannot duplicate facts, go or launches. Persist real degraded causes in journal and current projection until lifecycle reset, without secrets. Cancellation, invalidation, rematch and shutdown cannot return or apply authority from a replaced lobby, including work delayed by I/O. Previously recorded journals must retain identical replay outputs, commands, summaries and validation results. Do not change `MatchCore` or rewrite historical journals to achieve compatibility.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC1–AC4/AC15: UTC origin 1000, elapsed 119/120/240, ±3600 wall shifts, exact one-time snapshots; go at 150 and arrival deadline 270; clear timing on completion and emit no timeout for early completion. Test A/B readiness orders at 10/130, twelve duplicate submissions/polls and connected/disconnected approved implicit readiness. Retain `test_p2_partial_arrival_keeps_same_go_and_original_arrival_budget` and `test_p3_each_entry_reconciles_expiration`. Replace the allowlisted phase-4 boundary, late-readiness, two-late-presence and journal-delay expiry expectations with automatic progression assertions. Countdown-disconnection migration belongs to P6 in `tests/test_match.py`, as listed in the ownership table. P3 owns `test_p2_pending_decision_prevents_go_even_with_two_ready`: replace its synthetic timeout blocking branch with automatic go while retaining real pending-bypass blocking. Other migrations follow the explicit ownership table below. Keep archived selector names stable.

Critères de la spec cités, texte intégral :
- **AC1** — With a fake elapsed clock and initial UTC time 1000 seconds, a lobby opened at elapsed 0 reports readiness `deadline = 1120`, `remaining_s = 1` at 119 and `0` at 120; repeated reads at 120 and 240 produce exactly 1 readiness `timeout`, with the exact missing sides at first reconciliation, `deadline_expired = true`, `timeout_latched = false`, no timeout pending decision and no new degraded cause. Forward and backward wall-clock shifts of 3600 seconds leave both `deadline = 1120` and the elapsed-time, expiration, journal and authority results unchanged throughout that window.
- **AC2** — If go is issued at elapsed second 150, the arrival window ends at 270, independently of the readiness window. At 270 it emits exactly 1 arrival `timeout` if arrival is incomplete; reads at 390 do not emit another or renew the deadline. On completion the active deadline and remaining time become null, expiration becomes false and the phase's timeout snapshot clears; the journal retains the historical timeout. Completion before expiration produces 0 timeouts for that phase, and subsequent countdown disconnection does not reopen a window.
- **AC3** — In both readiness orders, with A ready at 10 seconds and the other side ready at 130 seconds after lobby opening, the late readiness yields exactly 1 go without continuation, no delay-only degradation and a fresh 120-second arrival window. Repeating each submission and polling 12 times produces no additional `ready` or `go` fact. Run the same case with an approved, currently connected implicit-ready side, and confirm a disconnected implicitly ready side cannot substitute for missing readiness.
- **AC4** — With go at 0, A connected at 110 and B at 130 seconds, both paths retain the same go across the 120-second expiration, and B's arrival permits countdown on the next coordinator pass without continuation when checks pass. At 130 seconds, 0 or 1 connected players, a failed contract, or incomplete probes each prevents countdown; disconnecting either player before running prevents running. A completed start never reauthorizes another client launch after a later disconnect. If both connections completed arrival before 120 seconds and one disconnects during countdown, crossing elapsed second 120 leaves timing null and emits 0 arrival timeouts; running waits for current presence and proceeds after reconnection with passing checks, without continuation or a new arrival window.
- **AC15** — For A ready at 10 seconds and B ready at 130, then arrival expiration followed by both connections, the ordered start facts are `ready(A), timeout(readiness, [B]), ready(B), go, timeout(arrival, [A,B])`, with 0 `continue` facts. Repeated and concurrent observations, including 12 simultaneous reads at an expiration, retain exactly 1 timeout per phase and 1 go. A late mutation first discovered at the deadline journals its timeout before its `ready` or `go` consequence. Facts keep their originating lobby and side while disk writes are delayed.

## Risques
Replacing the latch without a separate per-phase once-only condition duplicates timeout facts. Computing missing sides after admitting a late event corrupts evidence order. Clearing phase metadata must not remove historical journal facts or allow a completed path to authorize another launch.

## Dépendances
[P2]

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/engine.py, tests/test_phase5.py, tests/test_phase4.py

- Ne modifier aucun autre fichier. Si un fichier hors liste doit changer, tu t'arrêtes et tu l'écris
  dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les sélecteurs listés dans la « Test failure
  allowlist » de `docs/campaigns/phase5/spec.md` peuvent être remplacés, par la garantie de
  remplacement décrite dans la table d'appropriation (`docs/campaigns/phase5/plan.md`).
- **`MatchCore` ne change pas** : aucun fichier de `service/rules.py` hors la validation
  `guest_wait_s` de P1, aucun changement de protocole de jeu, d'intégration ou de rejeu.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucune connexion réseau réelle dans la suite par défaut ; les doubles et la boucle locale suffisent.
- Les documents bilingues se mettent à jour dans les deux langues, sans affirmer qu'un joueur
  connecté est figé, invisible, invulnérable ou protégé.
- Avant de rendre : suite complète `/home/chpo/pz-duel/.venv/bin/python -m pytest -q` verte, ou l'échec nommé dans le rapport.

## Rappel de campagne

- Spec : `docs/campaigns/phase5/spec.md` (amendement A1 inclus). Plan : `docs/campaigns/phase5/plan.md`.
- L'étape est approuvée par la revue adversariale ; un APPROVE ne remplace pas la suite complète.
- Journal de campagne : `docs/campaigns/phase5/campaign.log`.
