---
name: phase5-p4
step: P4
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P4 — Restrict continuation to real readiness forcing and bypass approval
## Problème
Revise `continue_start`, `_pending_bypass` and `_observe_start`. Resolve one pending pre-go bypass per continuation before considering a separate missing-readiness force. Allow force only for the current readiness-phase lobby, after its original deadline, with live effective readiness still missing and no pending bypass. Snapshot the sides missing at the decision, append the persistent `timeout_continuation` readiness cause and `continue` fact, then issue go if approved; do not fabricate explicit readiness or renew any window. A bypass approval supplies implicit readiness only while its side remains connected. Preserve post-go `legacy_bypass` recording for a side connected without actual go delivery, with no pending approval and unchanged go/deadline. Reject early, stale, repeated, already-progressed and arrival continuation without decision mutation or a continuation fact; reconciling an independently due timeout is still required. Keep cancel available without approval.
## Exigences de la spec couvertes
- **R2** — The normal path progresses without host continuation at any elapsed service-window time. Issue exactly one common go per lobby when both sides have effective readiness and no bypass decision remains; explicit readiness is idempotent and an approved bypass supplies implicit readiness only while its side is connected. Allow current authorized clients to retrieve that same go after arrival expiration. Start countdown on observation of both connected players after go and the existing contract/probe checks; recheck current presence and start authority before running. Preserve no launch before go, at most one service-managed client, launch deduplication, host/referee distinctions and existing retry after a failed spawn. An informative expiration encountered during preparation, process inspection, dispatch or journal writing cannot itself stop this progression.
- **R3** — Host continuation represents an actual exceptional approval. A readiness force is available only in the current lobby, after its readiness deadline expires, while effective readiness is still missing; record `continue` with the existing `timeout_continuation` cause, `phase: readiness` and the sides missing at the decision, retain that degraded cause, and permit go without fabricating explicit readiness. Existing pre-go manual/legacy bypasses still require their own per-side approval and persistent cause, independently of expiration; resolve pending bypass approvals before a separate missing-readiness force. Preserve the existing post-go distinction: a side observed connected without actual go delivery records a per-side `legacy_bypass` fact and persistent degraded cause, but creates no pending decision and requires no approval. It preserves the same go and arrival deadline, does not suppress other current invitation authority or connection-based progression, and cannot authorize a duplicate local launch; arrival expiration does not change this treatment. A connection after actual go delivery is not a new bypass. No continuation can force or renew arrival, bypass the two-connection prerequisite, or emit a second go. Reject non-applicable and stale continuation without a continuation fact or other decision mutation. Cancellation remains available while waiting in either phase.
- **R6** — Preserve journal and replay compatibility and atomic lifecycle boundaries. Keep the existing vocabulary and meaning of `ready`, `timeout`, `continue`, `go` and `start_invalidated`, including phase/missing-side data and actual transition order; remove only continuations no longer required by normal expiration. Concurrent reads and duplicate actions cannot duplicate facts, go or launches. Persist real degraded causes in journal and current projection until lifecycle reset, without secrets. Cancellation, invalidation, rematch and shutdown cannot return or apply authority from a replaced lobby, including work delayed by I/O. Previously recorded journals must retain identical replay outputs, commands, summaries and validation results. Do not change `MatchCore` or rewrite historical journals to achieve compatibility.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC6/AC7/AC22: force with A ready/B missing at 120 and exact `continue` then go, B remains explicitly unready and degradation persists. Cover all refusal branches, two independently approved bypasses, both explicit signals late with only bypass approval needed, and bypass approval followed by a separate force when readiness remains missing. Test post-go A connection at 10 and 130 with B's actual delivery, one bypass fact, no pending decision, same deadline, no second go/spawn and zero bypasses after actual delivery. Preserve the audited `test_p4_post_go_bypass_keeps_go_and_arrival_interval` and `test_p4_early_approval_preserves_deadline_and_requires_current_presence`; P4 owns `test_p4_timeout_and_bypass_each_require_a_decision`, `test_p4_bypass_approval_does_not_extend_readiness_expiration` and `test_p3_readiness_continuation_renews_while_another_decision_blocks_go`: replace timeout-first approval/renewal expectations with per-side bypass approval, automatic late go when ready, and a separate readiness force only if still missing. Preserve both timeout-discovery orders, current-presence gating and exact persistent causes.

Critères de la spec cités, texte intégral :
- **AC6** — At elapsed second 120 with B still missing readiness and A ready, a host force records exactly 1 `continue` with `cause: timeout_continuation`, `phase: readiness`, `missing: [B]`, followed by exactly 1 go; B remains explicitly unready and the cause remains projected after both connect. Repeat forcing, force before expiry, force after automatic late go, force during arrival, and force for an invalidated lobby are each refused with 0 additional continuation facts and no renewed deadline.
- **AC7** — A pre-go manual connection without go delivery still creates a `legacy_bypass` decision even if both explicit signals arrive late. With both explicit signals present, exactly 1 bypass approval clears a single-side bypass and permits go without a timeout approval or `timeout_continuation` cause. If readiness is still missing after bypass approvals and expiry, a separate force is required. With 2 bypasses, both sides require their own approval; no timeout substitutes for either. Cancellation in readiness or arrival invalidates the start without needing approval.
- **AC22** — With go at elapsed 0, actual go delivery to B but none to A, observe A connected manually at 10 and, in a separate run, at 130 seconds. Each run records exactly 1 A `bypass` fact with `cause: legacy_bypass`, retains that degraded cause, leaves `pending_decision` null, and preserves the same go and arrival deadline of 120 elapsed seconds. At 10 the remaining time is 110; at 130 it is 0 with informative expiration. B's contract-2 authority remains valid while arrival is incomplete; both current connections and passing checks permit countdown without approval even after expiry. Repeated A telemetry creates 0 additional bypass facts, and a connection after actual go delivery creates 0 bypass facts. Continuation is refused with 0 `continue` facts and 0 new managed spawns; a connected local side is never launched again.

## Risques
Treating expiry as a pending approval again blocks normal play. Reusing the first-time timeout snapshot for a later force misstates the actual decision. Dropping post-go bypass accounting loses a real degraded cause; treating it as pre-go approval blocks valid arrival.

## Dépendances
[P3]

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
