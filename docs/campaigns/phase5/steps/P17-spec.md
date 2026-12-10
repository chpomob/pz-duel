---
name: phase5-p17
step: P17
based-on: docs/campaigns/phase5/plan.md
spec: docs/campaigns/phase5/spec.md
---
# P17 — Evaluate phase-4 integrity against its frozen git tree
## Problème
Revise only the allowlisted `test_p21_reviewed_tree_integrity_and_scope` to use the unchanged `P21-GATE` manifest's `validated_implementation` (`de0c3fac56cd00bbc48c90bc22d4a7842d79bfd3`, the tree the `v0.0.0-phase4-test1` tag ships) and its `base` for historical diff scope, tracked-path enumeration, blob bytes, digests and historical test-name removal analysis. The manifest's recorded digests and path list match `validated_implementation`, not `reviewed_head` (`7c3310d…`, whose production/tests blobs differ and whose scope includes `pytest.ini` and lacks `tests/test_phase4_archive.py`) — see Amendment A3. Use explicit revision-to-revision git commands and `git show revision:path`/tree object reads with normalized POSIX paths and exact bytes; never hash today's production/tests as the old tree. Retain live archive byte/hash checks, recorded blocked/evidence status and current selector-presence checks. Do not edit phase-4 manifests, evidence, hashes or any historical campaign file.
## Exigences de la spec couvertes
- **R8** — Deliver regression coverage and consistent English/French operational documentation for this contract. The default suite must pass on Linux and Windows with Python 3.12, 3.13 and 3.14, retaining the existing six CI combinations and build gates. Production remains standard-library-only; default tests use doubles and loopback, with no external network or real game, and preserve explicit real-game integration opt-in. Replace only the obsolete behavioral assertions identified in the allowlist with meaningful new coverage, preserving their unrelated security, race and lifecycle guarantees. Keep archived phase-4 artifacts and recorded hashes unchanged; historical tree-integrity checks must evaluate the frozen historical revision instead of requiring today's production/tests to equal the historical tree. Update the READMEs and both live architecture documents to describe service windows, forcing, guest waiting, recovery, rematch and legacy compatibility consistently; do not claim new real-duel evidence or change `PauseEmpty=true`, in-game announcements or game balance.

## Critères d'acceptation de cette étape
Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :
AC21: frozen scope/digests match the original recorded values even with legitimate phase-5 edits in today's tree. Recompute the same byte recipe and assert it rejects a locally altered blob stream; preserve recorded path allowlists and historical renamed-test checks. Existing fixed archive hashes must continue detecting altered on-disk historical artifact bytes. Missing git history must fail clearly rather than skip or replace expected hashes. Run the entire `tests/test_phase4_archive.py` module and ensure archived traceability names still exist.

Critères de la spec cités, texte intégral :
- **AC21** — Both READMEs and both live architecture documents agree on the 120-second informative windows, 900-second default/3600-second maximum guest attempt, readiness-only forcing, per-side pre-go bypass approval, post-go bypass recording without approval, absence of arrival continuation, old-file eligibility within a fresh arrival window after late go, current-file retry versus new-file recovery, and rematch refresh. None instructs normal late arrivals to obtain continuation or presents pre-phase-5 files as supporting the extended wait. Historical campaign spec/evidence bytes and recorded hashes remain unchanged; historical scope/hash tests pass against their frozen revision and still detect altered historical bytes.

## Risques
Using an unqualified `git diff base --` still compares the current tree. Mixing historical path lists with present-day file bytes silently corrupts the integrity check. CRLF conversion or path-order differences must not change the recorded digest recipe.

## Dépendances
[P16]

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    tests/test_phase4_archive.py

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
