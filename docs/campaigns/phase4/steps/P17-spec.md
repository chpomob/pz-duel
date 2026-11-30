---
name: phase4-p17
step: P17
based-on: docs/campaigns/phase4/plan.md
spec: docs/campaigns/phase4/spec.md
---

# P17 — Verify the complete default matrix and existing build checks

## Problème

Record actual validation results for the assembled branch. Run `python -m pytest -q` on Linux and Windows with Python 3.12, 3.13 and 3.14, retaining explicit real-game skips and required executable PowerShell coverage on Windows. Use the existing `.github/workflows/tests.yml` matrix and current Windows build/smoke path; inspect existing release checks without redesigning or publishing a release. Run stdlib-only, workflow, frozen/package and smoke regressions as already defined. Add no service dependencies. Record OS, interpreter, revision, command and outcome or CI evidence links. Environments/jobs not executed remain pending; one local interpreter cannot establish the six-combination acceptance criterion. Fix failures in their owning earlier step and rerun affected checks before the full gate.

## Exigences de la spec couvertes

- **R7** — Add regression coverage for the new start and replace only assertions that intentionally contradict R1–R6, retaining equivalent unrelated protection for security, replay, contract/probe checks, announcements and platform launch behavior. The service must remain standard-library-only. The default test run must reject accidental non-loopback network access, including readiness/go attempts, while permitting loopback doubles; real-game integration remains explicit opt-in. Deliver a passing full default suite on Python 3.12, 3.13 and 3.14 on Linux and Windows, and preserve the existing build and release workflow checks without broadening their scope.
- **R8** — Align the English and French READMEs and architecture documents with the actual host/guest flow, timeout decisions, legacy-launcher compatibility, rematch file renewal and the limits of protection after go. Keep the phase-4 brief/findings, specification, implementation plan and an evidence-based real-duel report together in `docs/campaigns/phase4/`. Completion requires an actual end-to-end duel with two players, including an observable readiness wait outside both worlds and a completed round with no injury before countdown. Allow at most 3 real verification attempts, stopping after the first qualifying completed round; record every attempt, including failures and pre-countdown injuries. If none qualifies, report this criterion incomplete and require operator review before further attempts rather than retrying indefinitely or relaxing the injury criterion. Do not change the sandbox/balance or add protection for this verification, and do not substitute simulated tests or an unexecuted procedure for real evidence.

## Critères d'acceptation de cette étape

Le plan demande exactement ceci (à couvrir par des tests qui échouent avant le code) :

AC15–AC16: passing full defaults for all six combinations, stdlib-only, no external traffic, explicit integration opt-in and existing build/smoke/workflow protections. No reduced assertions, broadened test skips or generated success records. This step is a verification/evidence update, not a CI change.

Critères de la spec cités, texte intégral :

- **AC15** (R7) — The full default suite passes on the 6 OS/Python combinations (Linux and Windows × 3.12/3.13/3.14), with real-game tests skipped unless explicitly selected, and the existing stdlib-only assertion passes. Existing Windows build/smoke checks remain green; no workflow redesign or test weakening is used to obtain this result.
- **AC16** (R7) — Deliberate non-loopback HTTP, DNS and datagram attempts from default tests fail locally with 0 external requests sent. The readiness/timeout suite succeeds with loopback doubles and no real game installation. A regression demonstrates that adding an accidental external request fails the default run, while real-game tests remain available only by explicit integration selection.

## Périmètre

Fichiers autorisés (cette liste est la frontière de l'étape) :

    docs/campaigns/phase4/real-duel.md, docs/campaigns/phase4/plan.md

- Ne modifier aucun autre fichier de production. Si un fichier hors liste doit changer, tu t'arrêtes et tu
  l'écris dans le rapport plutôt que de l'éditer.
- Ne supprimer ni affaiblir un test existant. Seuls les tests nommés dans la « test failure allowlist » de
  `docs/campaigns/phase4/spec.md` peuvent être remplacés, et leur garantie non obsolète doit être conservée.
- Python **stdlib uniquement** : aucune dépendance nouvelle, `tests/test_stdlib_only.py` reste vert.
- Aucun changement de sandbox, d'équilibrage, de packaging, de CI ni de publication Workshop.

## Risques identifiés

Local green tests conceal Windows PowerShell/locale/process differences; skipped executable tests or unavailable matrix jobs cannot be counted as passed; release workflows must not be triggered as a substitute for reviewing their existing checks.

## Vérification

- Gate de l'étape : `/home/chpo/pz-duel/.venv/bin/python -m pytest -q -p no:cacheprovider`
- La **suite complète** doit être verte à la fin de l'étape, pas seulement les tests ajoutés.
- Les critères ci-dessus doivent être prouvés par des tests, pas par une affirmation dans le rapport.

## Commit attendu

`feat(phase4): P17 — Verify the complete default matrix and existing build checks` (préfixe `fix`/`test`/`docs` si c'est le contenu réel)
