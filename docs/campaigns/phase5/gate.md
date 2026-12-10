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

`python docs/campaigns/phase5/scaffolding/gate.py --step P18` (aucune désélection) sur `e1ca453` :

    6293 passed, 6 skipped in 1673.35s (0:27:53)

## 5. CI au HEAD final

Run **48508048717** sur `7fb1dc1`, 7/7 jobs verts :

| Job | Résultat |
|---|---|
| `pytest (3.12)`, `pytest (3.13)`, `pytest (3.14)` | success |
| `pytest-windows (3.12)`, `pytest-windows (3.13)`, `pytest-windows (3.14)` | success |
| `build-windows` + `test-build` (smoke) | success |

Le job 3.13 est celui qui avait révélé le test instable F2 ; il est vert après la correction.
Historique : runs P13–P15 rouges **comme prévu par le plan** (assertions allowlistées rouges jusqu'à
leur étape propriétaire), P16 vert, puis F1/F2 corrigés et revérifiés au HEAD.

## 6. Parcours utilisateur (navigateur réel, Chrome headless via CDP)

Service réel en mode simulé sur `127.0.0.1:8767`, preset « Démo 90 s », parcours piloté au clic
(scripts `~/.hermes/cache/scratch/ux-cdp.mjs` et `ux-expiry.mjs`, captures dans `ux/`).

| Instant | État mesuré (/api/state) | Écran |
|---|---|---|
| lancement | `phase=lobby`, `start.phase=readiness`, `go=null` | Lobby « en attente de l'adversaire » |
| +8 s, hôte prêt | `remaining_s=116.4` | « Waiting for opponent readiness », A prêt, B non |
| **+120,1 s, aucun clic** | `deadline_expired=true`, `timeout_latched=false`, `pending_decision=null`, `degraded=false`, `go=null` | « Start phase: readiness; Common go: waiting », « Missing readiness: B », **« Still waiting: readiness; missing readiness: B »**, forçage proposé, annulation disponible |
| invité simulé | `go` émis immédiatement, `connected={A:true,B:true}` | décompte puis match, joueurs « hôte (toi) » + « joueur B (sim) » |

Aucune fenêtre modale, aucun verrou, aucun clic de « mode dégradé » nécessaire : l'expiration est
purement informative et le départ part seul à l'arrivée de l'invité. Capture de référence :
`ux/08-expired-full.png`.

## 7. Suites proposées (hors livraison)

- Le bouton de forçage s'intitule encore « Continue in degraded mode » alors que l'état n'est pas
  dégradé (`degraded=false`) et que l'infobulle dit « Force readiness » ; le libellé est inscrit au
  contrat documentaire (READMEs FR/EN, `test_phase4_archive`), donc son renommage touche docs +
  trois tests. Proposé en suivi, pas fait dans cette livraison.
