---
name: phase4-p18
step: P18
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P18 — Execute and record the bounded two-human verification duel

## Problème

Execute actual end-to-end play with two human players on the tested build. During a deliberate pre-go wait, observe zero players in both worlds and zero `+connect` invocations from either supported path. Record readiness A/B, common go, first connection A/B, countdown start, health/damage observations through countdown, completed-round result, connection skew and any degraded behavior. Identify build/commit, game version, match id and journal references for every attempt, including failures and injuries. Make at most three actual verification attempts and stop after the first completed round with zero pre-countdown injuries. Preserve the normal sandbox/balance and add no verification-only protection. If participants/runtime are unavailable, evidence is missing, or all three attempts fail, mark AC18 incomplete and stop for operator review before further attempts; do not substitute simulation, an unexecuted procedure or a fourth attempt. Retain unsuccessful evidence when a later attempt qualifies.

## Exigences de la spec couvertes

- **R8** — Align the English and French READMEs and architecture documents with the actual host/guest flow, timeout decisions, legacy-launcher compatibility, rematch file renewal and the limits of protection after go. Keep the phase-4 brief/findings, specification, implementation plan and an evidence-based real-duel report together in `docs/campaigns/phase4/`. Completion requires an actual end-to-end duel with two players, including an observable readiness wait outside both worlds and a completed round with no injury before countdown. Allow at most 3 real verification attempts, stopping after the first qualifying completed round; record every attempt, including failures and pre-countdown injuries. If none qualifies, report this criterion incomplete and require operator review before further attempts rather than retrying indefinitely or relaxing the injury criterion. Do not change the sandbox/balance or add protection for this verification, and do not substitute simulated tests or an unexecuted procedure for real evidence.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC18: actual two-player observations establish outside-world waiting and a qualifying injury-free completed round within the budget. Cross-check report timing against journal entries and health/damage telemetry or explicitly identified player observations; absence of a damage record alone without health observation is insufficient. Confirm no verification-only config/mod changes. Automated tests support the run but cannot satisfy this criterion.

Critères de la spec cités, texte intégral :

- **AC18** (R8) — Within at most 3 actual attempts with 2 human players, the report identifies each build/commit, game version, match id, outcome and relevant journal evidence, including unsuccessful attempts. It records each readiness signal, go, first connection on each side and countdown start where reached; during a deliberate pre-go readiness wait both worlds have 0 connected players and neither launch path executes +connect. Stop on the first qualifying completed round, which must have 0 pre-countdown injuries supported by player health/damage observations. If all 3 attempts fail to qualify, record the criterion as incomplete and stop for operator review; do not claim success or attempt a fourth run under this specification. Missing real-run evidence also leaves it incomplete, even if automated tests pass. The report states connection skew and degraded behavior, and confirms no verification-only sandbox/balance or protection changes were made.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    docs/campaigns/phase4/real-duel.md

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Risques identifiés

Common go does not equal simultaneous connection; load skew can still cause injuries and exhaust all attempts. Missing real-run evidence is a completion blocker, not grounds to relax the criterion or continue indefinitely.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P18 — Execute and record the bounded two-human verification duel` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
