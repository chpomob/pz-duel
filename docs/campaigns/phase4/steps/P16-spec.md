---
name: phase4-p16
step: P16
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P16 — Align bilingual documentation and archive the approved campaign

## Problème

Document actual host/referee readiness, both launcher verification modes, common go, observed-connections countdown, 120-second readiness and arrival intervals, renewable arrival waits, late readiness with a latched timeout, cancel/continue and bypass approval. Explain timeout exit and reopening the same current-lobby file after continuation, network recovery, and fresh phase-4 file/code distribution on rematch versus retained-credential legacy reuse. State that the first connection makes its world run and injury before countdown remains possible. Archive the approved root spec and this implementation plan beside the existing brief/findings without rewriting accepted evidence. Create `real-duel.md` as an explicitly incomplete evidence record until P18 executes; an unexecuted procedure is never proof of AC18. Include R/AC references and slots for actual attempt evidence, not invented outcomes. No other design-document rewrite is required by this scope.

## Exigences de la spec couvertes

- **R8** — Align the English and French READMEs and architecture documents with the actual host/guest flow, timeout decisions, legacy-launcher compatibility, rematch file renewal and the limits of protection after go. Keep the phase-4 brief/findings, specification, implementation plan and an evidence-based real-duel report together in `docs/campaigns/phase4/`. Completion requires an actual end-to-end duel with two players, including an observable readiness wait outside both worlds and a completed round with no injury before countdown. Allow at most 3 real verification attempts, stopping after the first qualifying completed round; record every attempt, including failures and pre-countdown injuries. If none qualifies, report this criterion incomplete and require operator review before further attempts rather than retrying indefinitely or relaxing the injury criterion. Do not change the sandbox/balance or add protection for this verification, and do not substitute simulated tests or an unexecuted procedure for real evidence.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC17: compare both languages against implemented API/UI/launcher behavior and all specified recovery/rematch cases; confirm campaign files coexist with unchanged BRIEF/findings. Check exact spec identity and step ids in the archive. Search changed documentation for stale affirmative connected-player freeze/protection claims and verify all documented durations match runtime defaults.

Critères de la spec cités, texte intégral :

- **AC17** (R8) — Both language versions document host readiness, guest wait/go, countdown after actual connections, the 120-second intervals including renewed arrival waits, explicit timeout and bypass approval decisions, recording late readiness, reopening after continuation, phase-4 file/code renewal on rematch versus reusable legacy files, optional code verification and the interval of possible world activity after first connection. The phase-4 directory contains its existing brief/findings and the approved spec, plan and real-duel report with matching requirement references.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    README.md, README.fr.md, docs/design/fr/02-archi-deux-serveurs.md, docs/design/en/02-two-server-architecture.md, docs/campaigns/phase4/spec.md, docs/campaigns/phase4/plan.md, docs/campaigns/phase4/real-duel.md

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Risques identifiés

Reusing an old rematch sentence silently reauthorizes stale phase-4 files in user instructions; documentation can overpromise simultaneous loads or injury prevention; prematurely marking the report passed fabricates evidence.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P16 — Align bilingual documentation and archive the approved campaign` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
