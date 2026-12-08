---
name: phase5-p5
step: P5
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P5 — Keep local launch authority valid across informative deadlines
## Problème
Audit `_prepare_local`, `_open_game`, `_start_local_after_go`, `_wait_local_start`, `_dispatch_local_client`, `_require_local_go` and native dispatch callbacks. Remove expiry as a launch blocker while retaining lobby/token/go identity checks and rechecks after every slow operation. Preserve one local waiter/reservation, no spawn before go, no spawn for an already connected side or completed path, host/referee distinctions and retry after an OSError before spawn. Keep native spawn and its final authority check atomic against cancellation. Guidance may mention a host decision only when a real bypass approval remains or a missing-readiness force is actionable.
## Exigences de la spec couvertes
- **R1** — Service deadlines are informative. Keep `go_timeout_s` (default 120 seconds) as the readiness window measured from playable-lobby opening and the independent arrival window measured from the unique go. Reconcile expiration before admitting late readiness, presence or host decisions; publish expiration and journal one `timeout` fact per expired active phase, with the phase and sides missing from the already admitted state. Expiration does not set a blocking latch, create a pending host decision, mark a start degraded, renew a window, or revoke otherwise valid authorization. Wall-clock changes cannot change elapsed-time behavior or the published UTC deadline of an already active window. A completed or invalidated phase has no active deadline; reconnecting during countdown does not open a new arrival window or reauthorize an already completed launch path.
- **R2** — The normal path progresses without host continuation at any elapsed service-window time. Issue exactly one common go per lobby when both sides have effective readiness and no bypass decision remains; explicit readiness is idempotent and an approved bypass supplies implicit readiness only while its side is connected. Allow current authorized clients to retrieve that same go after arrival expiration. Start countdown on observation of both connected players after go and the existing contract/probe checks; recheck current presence and start authority before running. Preserve no launch before go, at most one service-managed client, launch deduplication, host/referee distinctions and existing retry after a failed spawn. An informative expiration encountered during preparation, process inspection, dispatch or journal writing cannot itself stop this progression.
- **R3** — Host continuation represents an actual exceptional approval. A readiness force is available only in the current lobby, after its readiness deadline expires, while effective readiness is still missing; record `continue` with the existing `timeout_continuation` cause, `phase: readiness` and the sides missing at the decision, retain that degraded cause, and permit go without fabricating explicit readiness. Existing pre-go manual/legacy bypasses still require their own per-side approval and persistent cause, independently of expiration; resolve pending bypass approvals before a separate missing-readiness force. Preserve the existing post-go distinction: a side observed connected without actual go delivery records a per-side `legacy_bypass` fact and persistent degraded cause, but creates no pending decision and requires no approval. It preserves the same go and arrival deadline, does not suppress other current invitation authority or connection-based progression, and cannot authorize a duplicate local launch; arrival expiration does not change this treatment. A connection after actual go delivery is not a new bypass. No continuation can force or renew arrival, bypass the two-connection prerequisite, or emit a second go. Reject non-applicable and stale continuation without a continuation fact or other decision mutation. Cancellation remains available while waiting in either phase.
- **R6** — Preserve journal and replay compatibility and atomic lifecycle boundaries. Keep the existing vocabulary and meaning of `ready`, `timeout`, `continue`, `go` and `start_invalidated`, including phase/missing-side data and actual transition order; remove only continuations no longer required by normal expiration. Concurrent reads and duplicate actions cannot duplicate facts, go or launches. Persist real degraded causes in journal and current projection until lifecycle reset, without secrets. Cancellation, invalidation, rematch and shutdown cannot return or apply authority from a replaced lobby, including work delayed by I/O. Previously recorded journals must retain identical replay outputs, commands, summaries and validation results. Do not change `MatchCore` or rewrite historical journals to achieve compatibility.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC5/AC16: delay local preparation, process inspection, dispatch and native authorization across readiness/arrival expiry and expect one valid spawn. Parameterize the same barriers with cancellation, rematch, shutdown, already-connected local player and completed start and expect zero invalid spawns. Exercise concurrent actions/polls and OSError retry using the same go. Explicitly parameterize each preparation/process-inspection/dispatch/native-authorization expiry barrier over host and referee modes: a valid host path spawns once, while referee mode records 0 local managed launches before and after releasing the barrier, including concurrent polling and retry triggers (AC5). Retain `test_p9_local_bypass_needs_protected_continuation`, manual-host-connection, secret-redaction and existing-managed-process checks. Replace only the allowlisted timeout branches of delayed-work, native atomic authorization, failed-spawn retry, same-go renewal and journal-idempotence cases.

Critères de la spec cités, texte intégral :
- **AC5** — Delay each of local preparation, process inspection, dispatch and native spawn authorization across a 120-second service deadline. With a current lobby and satisfied readiness/authority, expiration alone permits the normal launch; cancellation, replacement, an already connected local player and an already completed start each suppress it. Concurrent host actions and polling produce exactly 1 successful managed spawn, and an OSError before spawn remains retryable with the same go. Referee mode produces 0 local managed launches.
- **AC16** — Delay readiness response, go journaling, continuation response and local dispatch across cancellation, rematch and shutdown. There are 0 stale authorization responses, 0 readiness mutations to the replacement and 0 spawns for the invalidated lobby; new lobby state has no inherited go, expiry, degradation or launch reservation. Repeated cancellation emits no duplicate `start_invalidated`. State remains readable while disk I/O waits, and journal errors remain observable. Merely crossing a service deadline during the same delays preserves valid current-lobby authorization.

## Risques
Checking authority only before process inspection creates a stale spawn race. Premature reservation consumption breaks failure retry; clearing it too early permits duplicates. A timeout fix must not relax actual lifecycle invalidation.

## Dépendances
[P4]

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/engine.py, tests/test_phase4.py, tests/test_phase5.py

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
