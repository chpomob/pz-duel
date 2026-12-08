---
name: phase5-p15
step: P15
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P15 — Render truthful waiting and actionable host controls
## Problème
Update `startNotice`, `primaryAction`, side/invitation/referee rendering and the delegated continuation action to consume informative expiration. Display service remaining seconds while active, then “Still waiting” plus current missing effective readiness or current connections, rather than the first-time timeout snapshot. Offer bypass approval only for a pending `legacy_bypass`; otherwise offer readiness force only after readiness expiry with effective readiness missing. Render no arrival continuation. Show cancellation throughout both waiting phases, before and after expiry. Retain actual degraded causes, escaping, connected-world injury warnings and current readiness submission/primary-action behavior. Ordinary late progress must not claim a host decision is required.
## Exigences de la spec couvertes
- **R3** — Host continuation represents an actual exceptional approval. A readiness force is available only in the current lobby, after its readiness deadline expires, while effective readiness is still missing; record `continue` with the existing `timeout_continuation` cause, `phase: readiness` and the sides missing at the decision, retain that degraded cause, and permit go without fabricating explicit readiness. Existing pre-go manual/legacy bypasses still require their own per-side approval and persistent cause, independently of expiration; resolve pending bypass approvals before a separate missing-readiness force. Preserve the existing post-go distinction: a side observed connected without actual go delivery records a per-side `legacy_bypass` fact and persistent degraded cause, but creates no pending decision and requires no approval. It preserves the same go and arrival deadline, does not suppress other current invitation authority or connection-based progression, and cannot authorize a duplicate local launch; arrival expiration does not change this treatment. A connection after actual go delivery is not a new bypass. No continuation can force or renew arrival, bypass the two-connection prerequisite, or emit a second go. Reject non-applicable and stale continuation without a continuation fact or other decision mutation. Cancellation remains available while waiting in either phase.
- **R7** — The UI describes informative waiting truthfully. Display the service's remaining time while a window is active, its expiration as “Still waiting” with the current missing readiness/connections, and the difference between an ordinary delay and a genuinely degraded start. Offer readiness force only when R3 permits it and show bypass approval only when one is pending; omit arrival continuation. Keep cancellation visible throughout readiness and arrival, including before expiration. Normal late readiness/arrival cannot display a requirement for a host decision. Retain the warning that a connected player's world runs and can injure them; no UI or documentation may claim connected players are frozen or protected.
- **R8** — Deliver regression coverage and consistent English/French operational documentation for this contract. The default suite must pass on Linux and Windows with Python 3.12, 3.13 and 3.14, retaining the existing six CI combinations and build gates. Production remains standard-library-only; default tests use doubles and loopback, with no external network or real game, and preserve explicit real-game integration opt-in. Replace only the obsolete behavioral assertions identified in the allowlist with meaningful new coverage, preserving their unrelated security, race and lifecycle guarantees. Keep archived phase-4 artifacts and recorded hashes unchanged; historical tree-integrity checks must evaluate the frozen historical revision instead of requiring today's production/tests to equal the historical tree. Update the READMEs and both live architecture documents to describe service windows, forcing, guest waiting, recovery, rematch and legacy compatibility consistently; do not claim new real-duel evidence or change `PauseEmpty=true`, in-game announcements or game balance.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC18/AC19: use actual service snapshots at readiness and arrival 119/120/130, including ordinary late go, current missing-side changes, both host/referee modes, two pending bypasses and real force causes. Assert controls and labels, cancellation before expiry, zero arrival continue controls, escape hostile user content and retain the Windows locale test. Preserve the warning in every readiness/arrival rendering and reject protection/frozen-world claims. Replace only the two allowlisted phase-3 timeout-label cases and the allowlisted phase-4 timeout UI flow; retain normal/bypass/cancel UI checks.

Critères de la spec cités, texte intégral :
- **AC18** — Render actual service snapshots at readiness seconds 119, 120 and 130 and arrival seconds 119, 120 and 130. Active windows show the projected remaining seconds; expired windows show “Still waiting” and the current missing sides, without latch/failure/degraded wording caused only by expiration. The force control appears only for expired missing readiness; pending bypasses retain an approval control; arrival has 0 continue controls. Cancellation is visible in both waiting phases before and after expiration. Late normal readiness updates the primary action without saying a host decision is required.
- **AC19** — Actual forced/bypassed start snapshots retain their degraded causes and escaped user content in the UI, including under the existing Windows locale test. Every readiness/arrival rendering retains the connected-world injury warning; the rendered UI and updated operational docs contain 0 claims of freezing, invisibility, invulnerability or injury protection for connected players. Existing in-game waiting announcements and `PauseEmpty=true` remain unchanged.

## Risques
Using `timeout_missing` for current guidance becomes stale after one side arrives. Combining the force and bypass controls without priority can approve the wrong exception. Rendering a hidden cancel only after timeout violates ordinary waiting cancellation.

## Dépendances
[P14]

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    ui/app.js, tests/test_phase3_p9f21.py, tests/test_phase4.py, tests/test_phase5.py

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
