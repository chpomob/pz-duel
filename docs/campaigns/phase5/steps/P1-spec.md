---
name: phase5-p1
step: P1
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P1 — Validate the independent guest wait setting
## Problème
Ship `guest_wait_s = 900` in runtime.json and add `guest_wait_seconds(runtime)` to enforce `0 < guest_wait_s <= 3600`, returning the default when absent. Leave the existing three-key `GO_TIMING_DEFAULTS`/`go_timing_seconds` return shape unchanged. Reuse exact numeric-type checks and finite checks, including OverflowError handling for enormous integers. Preserve all three existing timing defaults, countdown configuration and nonmutation of injected mappings. `load_runtime` and `Engine.__init__` must both call the new validator and enforce identical rules; save its result on the engine without mutating supplied configuration. Errors identify the key without interpolating rejected values. This adds validated configuration only; invitation schema migration occurs in P8.
## Exigences de la spec couvertes
- **R4** — A newly generated guest launcher waits independently of the service's informative windows. Add `guest_wait_s` to `runtime.json`, default 900 seconds when absent, accepting finite numeric values strictly greater than 0 and at most 3600 seconds, including fractional seconds, and rejecting booleans and nonnumeric values in both loaded and injected configuration. Save this budget in the generated invitation context. The single attempt's elapsed-time budget starts immediately before readiness submission, after successful local preparation and any optional code verification, and covers the POST, status requests and intervening waits. Neither service `remaining_s`, response timing, polling count nor guest wall-clock changes may extend it. The first status GET follows a successful readiness response immediately if budget remains; each subsequent GET waits at least the saved polling interval after the preceding status response. Every request is bounded by both the saved request timeout and the remaining attempt budget. Continue through valid expired-but-pending replies; launch once only on current valid authorization received before the local limit. On limit exhaustion, network/HTTP/validation failure, cancellation or replacement, do not launch; report a clear reason and distinguish retrying the current file from requesting a new file. Preserve existing local installation, failure recovery, optional-code and secret-redaction guarantees.
- **R8** — Deliver regression coverage and consistent English/French operational documentation for this contract. The default suite must pass on Linux and Windows with Python 3.12, 3.13 and 3.14, retaining the existing six CI combinations and build gates. Production remains standard-library-only; default tests use doubles and loopback, with no external network or real game, and preserve explicit real-game integration opt-in. Replace only the obsolete behavioral assertions identified in the allowlist with meaningful new coverage, preserving their unrelated security, race and lifecycle guarantees. Keep archived phase-4 artifacts and recorded hashes unchanged; historical tree-integrity checks must evaluate the frozen historical revision instead of requiring today's production/tests to equal the historical tree. Update the READMEs and both live architecture documents to describe service windows, forcing, guest waiting, recovery, rematch and legacy compatibility consistently; do not claim new real-duel evidence or change `PauseEmpty=true`, in-game announcements or game balance.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC8: missing/default, 0.05, 900 and 3600; reject 0, negative values, 3600.01, both booleans, null, strings, NaN, both infinities and unrepresentably large integers for loaded and injected runtimes. Verify an injected mapping remains byte-for-byte/value-equivalent unchanged. Retain all existing timing-validation assertions and `countdown_s = 3`. Run `python -m pytest -q tests/test_rules.py tests/test_rules_load.py`.

Critères de la spec cités, texte intégral :
- **AC8** — Missing `guest_wait_s` resolves to 900 seconds without mutating injected configuration; 0.05, 900 and 3600 are accepted. Values 0, -1, 3600.01, true, false, null, numeric strings, NaN, either infinity and integers too large to represent finitely are rejected with an error naming the configuration key but no secret value. Existing defaults remain `go_timeout_s = 120`, `go_poll_s = 1`, `go_request_timeout_s = 5` and `countdown_s = 3`.

## Risques
Python bool is numeric unless checked explicitly; conversion can overflow before a useful error is emitted. Keep the guest validator separate from the existing three-key mapping so existing exact go-timing assertions and invitation generation remain valid before P8.

## Dépendances
[]

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    service/rules.py, service/runtime.json, service/engine.py, tests/test_rules.py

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
