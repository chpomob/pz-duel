---
name: phase5-p6
step: P6
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P6 — Preserve real-match prerequisites after late arrival and countdown disconnect
## Problème
Update `RealMatch._start_allowed`, `_enter_countdown`, `_enter_running`, `_advance` and `_wait_for_start` branches that still treat timeout as a refusal. Require both current connections, current start authority, valid contract and resolved probes before countdown; recheck current presence and start authority before running. A completed arrival remains complete during countdown disconnect, with null timing and no new window or authorization for another launch. Extend `Lobby.authorize_start`/`Duel.authorize_start` coverage through the actual coordinator and preserve their per-side bypass approval loop. Do not edit `MatchCore` or replace real-match logic with mocks.
## Exigences de la spec couvertes
- **R1** — Service deadlines are informative. Keep `go_timeout_s` (default 120 seconds) as the readiness window measured from playable-lobby opening and the independent arrival window measured from the unique go. Reconcile expiration before admitting late readiness, presence or host decisions; publish expiration and journal one `timeout` fact per expired active phase, with the phase and sides missing from the already admitted state. Expiration does not set a blocking latch, create a pending host decision, mark a start degraded, renew a window, or revoke otherwise valid authorization. Wall-clock changes cannot change elapsed-time behavior or the published UTC deadline of an already active window. A completed or invalidated phase has no active deadline; reconnecting during countdown does not open a new arrival window or reauthorize an already completed launch path.
- **R2** — The normal path progresses without host continuation at any elapsed service-window time. Issue exactly one common go per lobby when both sides have effective readiness and no bypass decision remains; explicit readiness is idempotent and an approved bypass supplies implicit readiness only while its side is connected. Allow current authorized clients to retrieve that same go after arrival expiration. Start countdown on observation of both connected players after go and the existing contract/probe checks; recheck current presence and start authority before running. Preserve no launch before go, at most one service-managed client, launch deduplication, host/referee distinctions and existing retry after a failed spawn. An informative expiration encountered during preparation, process inspection, dispatch or journal writing cannot itself stop this progression.
- **R3** — Host continuation represents an actual exceptional approval. A readiness force is available only in the current lobby, after its readiness deadline expires, while effective readiness is still missing; record `continue` with the existing `timeout_continuation` cause, `phase: readiness` and the sides missing at the decision, retain that degraded cause, and permit go without fabricating explicit readiness. Existing pre-go manual/legacy bypasses still require their own per-side approval and persistent cause, independently of expiration; resolve pending bypass approvals before a separate missing-readiness force. Preserve the existing post-go distinction: a side observed connected without actual go delivery records a per-side `legacy_bypass` fact and persistent degraded cause, but creates no pending decision and requires no approval. It preserves the same go and arrival deadline, does not suppress other current invitation authority or connection-based progression, and cannot authorize a duplicate local launch; arrival expiration does not change this treatment. A connection after actual go delivery is not a new bypass. No continuation can force or renew arrival, bypass the two-connection prerequisite, or emit a second go. Reject non-applicable and stale continuation without a continuation fact or other decision mutation. Cancellation remains available while waiting in either phase.
- **R6** — Preserve journal and replay compatibility and atomic lifecycle boundaries. Keep the existing vocabulary and meaning of `ready`, `timeout`, `continue`, `go` and `start_invalidated`, including phase/missing-side data and actual transition order; remove only continuations no longer required by normal expiration. Concurrent reads and duplicate actions cannot duplicate facts, go or launches. Persist real degraded causes in journal and current projection until lifecycle reset, without secrets. Cancellation, invalidation, rematch and shutdown cannot return or apply authority from a replaced lobby, including work delayed by I/O. Previously recorded journals must retain identical replay outputs, commands, summaries and validation results. Do not change `MatchCore` or rewrite historical journals to achieve compatibility.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC4/AC7/AC16/AC22: go at 0, A at 110/B at 130, next coordinator pass counts down automatically with one go. Test 0/1/2 connections, failed contract, unresolved probes and disconnect before running. Complete arrival before 120, disconnect during countdown, cross 120 with no arrival timeout/reopened timing, then reconnect and run. Replace the three allowlisted `test_p12_*` latch/renewal cases while retaining telemetry order, replay, current invitation authority, manual-bypass approvals and zero referee launches. Run `python -m pytest -q tests/test_match.py tests/test_contract.py` and focused phase-5 prerequisites.

Critères de la spec cités, texte intégral :
- **AC4** — With go at 0, A connected at 110 and B at 130 seconds, both paths retain the same go across the 120-second expiration, and B's arrival permits countdown on the next coordinator pass without continuation when checks pass. At 130 seconds, 0 or 1 connected players, a failed contract, or incomplete probes each prevents countdown; disconnecting either player before running prevents running. A completed start never reauthorizes another client launch after a later disconnect. If both connections completed arrival before 120 seconds and one disconnects during countdown, crossing elapsed second 120 leaves timing null and emits 0 arrival timeouts; running waits for current presence and proceeds after reconnection with passing checks, without continuation or a new arrival window.
- **AC7** — A pre-go manual connection without go delivery still creates a `legacy_bypass` decision even if both explicit signals arrive late. With both explicit signals present, exactly 1 bypass approval clears a single-side bypass and permits go without a timeout approval or `timeout_continuation` cause. If readiness is still missing after bypass approvals and expiry, a separate force is required. With 2 bypasses, both sides require their own approval; no timeout substitutes for either. Cancellation in readiness or arrival invalidates the start without needing approval.
- **AC16** — Delay readiness response, go journaling, continuation response and local dispatch across cancellation, rematch and shutdown. There are 0 stale authorization responses, 0 readiness mutations to the replacement and 0 spawns for the invalidated lobby; new lobby state has no inherited go, expiry, degradation or launch reservation. Repeated cancellation emits no duplicate `start_invalidated`. State remains readable while disk I/O waits, and journal errors remain observable. Merely crossing a service deadline during the same delays preserves valid current-lobby authorization.
- **AC22** — With go at elapsed 0, actual go delivery to B but none to A, observe A connected manually at 10 and, in a separate run, at 130 seconds. Each run records exactly 1 A `bypass` fact with `cause: legacy_bypass`, retains that degraded cause, leaves `pending_decision` null, and preserves the same go and arrival deadline of 120 elapsed seconds. At 10 the remaining time is 110; at 130 it is 0 with informative expiration. B's contract-2 authority remains valid while arrival is incomplete; both current connections and passing checks permit countdown without approval even after expiry. Repeated A telemetry creates 0 additional bypass facts, and a connection after actual go delivery creates 0 bypass facts. Continuation is refused with 0 `continue` facts and 0 new managed spawns; a connected local side is never launched again.

## Risques
Confusing coordinator completion with current presence can start running after disconnect. Removing a timeout rollback must preserve genuine contract/probe refusals and lifecycle cancellation. Test helper auto-approval must not mask bypass requirements or authorize a replaced lobby.

## Dépendances
[P5]

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/engine.py, tests/test_match.py, tests/test_contract.py, tests/test_phase5.py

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
