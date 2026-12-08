# Phase 5 — vérification à la main de la spec (passe 1), 08/12/2026

Spec évaluée : branche `spec/phase5/1`, commit `31245ef` (revise round 1), pipeline
`adversarial_spec.py` — WRITE Codex, CHALLENGE Claude (8 constats, REJECT), REVISE, VERIFY APPROVE
8/8. Le VERIFY du pipeline ne vaut pas preuve : cette passe contrôle la spec contre le code réel.

## Verdict : APPROVE (2 remarques de forme, aucun bloquant)

## Contrôles exécutés

| Contrôle | Méthode | Résultat |
|----------|---------|----------|
| Les 38 tests de l'allowlist existent | extraction des `tests/….py::test_…` de la section « Test failure allowlist », recherche de `^def <nom>(` dans chaque fichier | 38/38 présents, 0 fichier absent |
| Les fichiers allowlistés sont dans `targets` | recoupement des fichiers cités par l'allowlist et du frontmatter | tous couverts |
| Fenêtre de préparation ouverte au lobby | `service/engine.py` `_open_start` : `_readiness_deadline = _start_mono_origin + go_timeout_s` | conforme au problème décrit |
| Verrou actuel | `_reconcile_start` : `timeout_latched`, `pending_decision`, `_enter_countdown`/`_enter_running` refusent tant que le verrou tient | conforme |
| Autorisation invitée actuelle | `_side_start_status` : `go and phase == arrival and not latched and pending is None` | conforme |
| Contrat 18 clés du lanceur | `guest_launcher.py` `Assert-StartStatus` : liste `$keys` = 18 entrées, `launch_authorized` exige `remaining_s > 0` | conforme ; la spec ajoute `deadline_expired` en contrat 2 et garde 18 clés en legacy |
| Bypass post-go sans décision | `_pending_bypass` ne rend une décision que si `start.go is None` | conforme à R3 |
| `start_eligible` actuel | `service/state.py` : `go and phase in (arrival, complete) and not timeout_latched and pending is None and all(connected) and readiness_approved()` | la spec retire le verrou et garde les autres conditions |
| Projection invitée | `StartView.for_side` : `go = None` si non autorisé | la spec exige la même dissimulation, avec autorisation possible à `remaining_s = 0` en contrat 2 |
| Journal/ordre | faits `ready`, `timeout`, `continue`, `go`, `start_invalidated` déjà écrits par `_queue_start_record` | la spec garde le vocabulaire et l'ordre |
| Archive P21 | sur master, `test_p21_reviewed_tree_integrity_and_scope` lit encore le worktree ; la branche `feat/zombie-grace` le rend historique | l'entrée d'allowlist est juste pour master ; prévoir le recoupement au merge des deux branches |
| Quotas/pairing | Codex DEV (`gpt-6.1-sol`), Claude REVIEW | modèles distincts, aucun `--model` forcé |

## Remarques (à corriger au plan ou à la première boucle, pas des bloquants)

1. R2 dit « Issue exactly one common go per lobby when both sides have effective readiness… », alors
   que R3 autorise un go après forçage de préparation. Lire « at most one » ; les AC3/AC6 lèvent
   l'ambiguïté, mais un VERIFY peut la relever.
2. Le tableau de bord de la spec décrit `remaining_s = 1` à 119 s ; à écrire comme une valeur flottante
   (`1.0`) dans les tests pour éviter une égalité entière accidentelle.

## Ce que cette passe n'a pas vérifié

- Aucune exécution de test (la spec est une intention) ; les 38 tests allowlistés n'ont pas été joués
  contre une implémentation, qui n'existe pas encore.
- Les affirmations Windows/PowerShell (AC9-AC13) reposent sur la lecture du code du lanceur, pas sur
  une exécution `pwsh` locale.
