# Phase 5 — P18, porte de branche et livraison

Branche : `master`, base d'implémentation `c8e2ffb`, tête `TO_FILL`.
Portée : 63 fichiers, 11 449 insertions, 988 suppressions (hors artefacts de campagne).
Revue : Codex, diff complet en lecture seule ; verdict initial REQUEST_CHANGES (1 major), corrigé.

## 1. Portée et cibles

`git diff --name-only c8e2ffb..HEAD` comparé aux `targets` de la spec :

| Catégorie | Fichiers | Décision |
|---|---|---|
| Production + tests + docs dans les cibles | 27 | conformes |
| Cibles non modifiées | `tests/test_phase3_p9f26.py`, `tests/test_phase3_p9f31.py` | autorisées (« peuvent changer », pas « doivent ») |
| Support de test hors liste | `tests/doubles/start_projection.py`, `tests/test_ci_workflows.py`, `tests/test_platform_windows.py` | **amendement A4** daté (double partagé, termes documentaires, digest de rejeu) |
| Fixture hors liste | `tests/fixtures/phase4_start_coordinator.jsonl` | **amendement A1** (copie octet pour octet d'un journal antérieur) |
| Artefacts de campagne | `docs/campaigns/phase5/**`, `docs/campaigns/phase4/real-duel.md` (amendement daté) | preuve, pas de portée produit |

`git diff --check c8e2ffb..HEAD` : propre.

## 2. Table d'allowlist (39 sélecteurs)

Vérification mécanique : les 39 sélecteurs de la table existent dans HEAD ; 38 corps ont changé
par rapport à la base ; le 39e (`tests/test_phase4.py::test_p13_ui_cancel_pending_decision_invalidates_without_go`,
propriétaire P15, ajouté par l'amendement A2) est inchangé et redevient vert avec l'UI P15 — c'est le
cas que A2 couvrait (même attente, condition d'affichage différente).

## 3. Constats de la revue de branche et corrections

| # | Sévérité | Constat | Correction | Preuve |
|---|---|---|---|---|
| F1 | major | P11 a renommé `test_p8_generated_gate_reopens_real_latch_and_rejects_rematch` et réécrit deux lignes de `docs/campaigns/phase4/real-duel.md` pour suivre le nom : la preuve archivée n'est plus intacte | fichier restauré identique à `c8e2ffb` (`git diff` vide), identifiant d'origine rétabli, assertions phase 5 conservées | `pytest tests/test_phase4_archive.py tests/test_phase4.py -k "p8_generated_gate or p21 or reviewed_tree"` → 11 passed |
| F2 | minor | `test_second_start_is_refused_at_once` instable (échoué en CI 3.13) : le préflight réel échoue si vite que le second `start` arrive en phase `error`, où il est légitime | fabrique qui retient le préflight ; la garde est éprouvée sans course | 15 passes consécutives |
| F3 | nit | le bouton de forçage affiche encore « Continue in degraded mode » alors que l'état n'est plus dégradé (l'infobulle dit « Force readiness ») | non corrigé : libellé inscrit au contrat documentaire (`test_phase4_archive`), renommage = docs + 3 tests ; proposé en suivi | cf. section 7 |

## 4. Suite complète locale

`python docs/campaigns/phase5/scaffolding/gate.py --step P18` (aucune désélection) :

TO_FILL (nombre passed/skipped, durée).

## 5. CI au HEAD final

TO_FILL : run id, 6 combinaisons pytest (Linux/Windows × 3.12/3.13/3.14), build Windows + smoke.

Historique : runs P13–P15 rouges **comme prévu par le plan** (assertions allowlistées rouges jusqu'à
leur étape propriétaire), P16 vert, puis F1/F2 corrigés au HEAD.

## 6. Parcours utilisateur

TO_FILL : démarrage, attente informative après expiration, go automatique à l'arrivée tardive,
décompte à la dernière connexion, sans clic « mode dégradé » ; captures et journal.

## 7. Suites proposées (hors livraison)

- Renommer le contrôle de forçage (« Force readiness ») dans l'UI, les docs et les trois tests qui
  portent le libellé actuel.
- `campaign.log` tracké : réconcilié depuis `runner.log` après la campagne.
- Phase 4 : P18/AC18 toujours INCOMPLETE (0/3 manches à deux humains), P19 BLOCKED — inchangé.
