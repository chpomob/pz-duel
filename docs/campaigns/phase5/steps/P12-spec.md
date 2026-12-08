---
name: phase5-p12
step: P12
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P12 — Exercise atomic lifecycle and durable journal ordering across expiry
## Problème
Add targeted races around real ready/status/continuation/local-dispatch calls and the existing durable journal queue; correct any remaining stale-return or reset gaps in their production paths. Revalidate original lobby authority after waits and immediately before returning/applying authority. Preserve record ownership and transition order outside the engine state lock, writer responsiveness and observable journal errors. Invalidation clears phase clocks, expiry, go, degraded causes, deliveries and reservations once, while frozen queued records retain the old lobby/journal. Extend `test_p5_invalidation_is_once_secret_free_and_preserves_history` with informative expiry without replacing its real bypass approval. P12 owns the obsolete latch projections in `test_p3_callers_wait_for_their_records_when_snapshot_is_writing`, `test_p3_concurrent_expiration_reads_and_continuations_are_idempotent`, `test_p3_timeout_cancellation_stays_available` and `test_p5_termination_discards_live_state_and_new_lobby_is_fresh`. Replace those projections with informative expiration while retaining caller-owned durable record waits and readable locks, twelve-reader/force idempotence, cancellation/invalidation availability and fresh-lobby reset respectively.
## Exigences de la spec couvertes
- **R1** — Service deadlines are informative. Keep `go_timeout_s` (default 120 seconds) as the readiness window measured from playable-lobby opening and the independent arrival window measured from the unique go. Reconcile expiration before admitting late readiness, presence or host decisions; publish expiration and journal one `timeout` fact per expired active phase, with the phase and sides missing from the already admitted state. Expiration does not set a blocking latch, create a pending host decision, mark a start degraded, renew a window, or revoke otherwise valid authorization. Wall-clock changes cannot change elapsed-time behavior or the published UTC deadline of an already active window. A completed or invalidated phase has no active deadline; reconnecting during countdown does not open a new arrival window or reauthorize an already completed launch path.
- **R2** — The normal path progresses without host continuation at any elapsed service-window time. Issue exactly one common go per lobby when both sides have effective readiness and no bypass decision remains; explicit readiness is idempotent and an approved bypass supplies implicit readiness only while its side is connected. Allow current authorized clients to retrieve that same go after arrival expiration. Start countdown on observation of both connected players after go and the existing contract/probe checks; recheck current presence and start authority before running. Preserve no launch before go, at most one service-managed client, launch deduplication, host/referee distinctions and existing retry after a failed spawn. An informative expiration encountered during preparation, process inspection, dispatch or journal writing cannot itself stop this progression.
- **R3** — Host continuation represents an actual exceptional approval. A readiness force is available only in the current lobby, after its readiness deadline expires, while effective readiness is still missing; record `continue` with the existing `timeout_continuation` cause, `phase: readiness` and the sides missing at the decision, retain that degraded cause, and permit go without fabricating explicit readiness. Existing pre-go manual/legacy bypasses still require their own per-side approval and persistent cause, independently of expiration; resolve pending bypass approvals before a separate missing-readiness force. Preserve the existing post-go distinction: a side observed connected without actual go delivery records a per-side `legacy_bypass` fact and persistent degraded cause, but creates no pending decision and requires no approval. It preserves the same go and arrival deadline, does not suppress other current invitation authority or connection-based progression, and cannot authorize a duplicate local launch; arrival expiration does not change this treatment. A connection after actual go delivery is not a new bypass. No continuation can force or renew arrival, bypass the two-connection prerequisite, or emit a second go. Reject non-applicable and stale continuation without a continuation fact or other decision mutation. Cancellation remains available while waiting in either phase.
- **R6** — Preserve journal and replay compatibility and atomic lifecycle boundaries. Keep the existing vocabulary and meaning of `ready`, `timeout`, `continue`, `go` and `start_invalidated`, including phase/missing-side data and actual transition order; remove only continuations no longer required by normal expiration. Concurrent reads and duplicate actions cannot duplicate facts, go or launches. Persist real degraded causes in journal and current projection until lifecycle reset, without secrets. Cancellation, invalidation, rematch and shutdown cannot return or apply authority from a replaced lobby, including work delayed by I/O. Previously recorded journals must retain identical replay outputs, commands, summaries and validation results. Do not change `MatchCore` or rewrite historical journals to achieve compatibility.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC15/AC16: assert exact `ready(A), timeout(readiness,[B]), ready(B), go, timeout(arrival,[A,B])`, zero continuation facts and retained old-lobby fact identity. Run twelve simultaneous expiration reads, duplicate readiness, concurrent force/action/polling and repeated cancellation with one fact per transition and one spawn/go. Block readiness response, go journaling, continuation response and dispatch across cancel/rematch/shutdown, then assert no stale authorization/spawn or readiness mutation in the replacement. Repeat delay barriers with deadline crossing only and retain valid authority. For the four named migrated tests, verify exact per-operation durable order, one successful applicable readiness force, cancellation before/after expiry and cleared expiry/go/causes/reservations in every termination/new-lobby case. Verify readable snapshots while I/O waits, propagated journal errors, exact durable ordering, persistent real causes and absence of marked tokens/passwords.

Critères de la spec cités, texte intégral :
- **AC15** — For A ready at 10 seconds and B ready at 130, then arrival expiration followed by both connections, the ordered start facts are `ready(A), timeout(readiness, [B]), ready(B), go, timeout(arrival, [A,B])`, with 0 `continue` facts. Repeated and concurrent observations, including 12 simultaneous reads at an expiration, retain exactly 1 timeout per phase and 1 go. A late mutation first discovered at the deadline journals its timeout before its `ready` or `go` consequence. Facts keep their originating lobby and side while disk writes are delayed.
- **AC16** — Delay readiness response, go journaling, continuation response and local dispatch across cancellation, rematch and shutdown. There are 0 stale authorization responses, 0 readiness mutations to the replacement and 0 spawns for the invalidated lobby; new lobby state has no inherited go, expiry, degradation or launch reservation. Repeated cancellation emits no duplicate `start_invalidated`. State remains readable while disk I/O waits, and journal errors remain observable. Merely crossing a service deadline during the same delays preserves valid current-lobby authorization.

## Risques
Revalidation before an out-of-lock final flush may still leave a stale-return gap after that flush. Holding the engine state lock over disk writes sacrifices required readability. A refused force may still legitimately reconcile a timeout, but must never add a continuation fact or decision mutation.

## Dépendances
[P11]

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    tests/test_phase5.py, tests/test_phase4.py, tests/test_journal.py, service/engine.py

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
