# Phase 5 — vérification à la main du plan (passe 2), 08/12/2026

Plan évalué : branche `plan/phase5/1`, commit `e1435bd` (révision round 1), pipeline
`adversarial_plan.py` — PLAN Codex, CHALLENGE Claude (6 constats, REQUEST_CHANGES), REVISE,
VERIFY APPROVE 6/6. Contrôlé ici contre la spec vérifiée (`3386a69`) et le dépôt.

## Verdict : APPROVE après un amendement (A1, fixture de rejeu)

## Contrôles exécutés

| Contrôle | Méthode | Résultat |
|----------|---------|----------|
| Étapes contiguës et complètes | extraction des `### Pn` : P1–P18, chacune avec Files / Description / Dependencies / Tests / Risks | 18/18 |
| Dépendances acycliques et rétrogrades | chaque `Dependencies` ne cite que des étapes antérieures | conforme |
| Fichiers des étapes ⊆ cibles de la spec | comparaison mécanique des `Files` aux 27 `targets` | 26/27 couverts ; 1 fichier hors cibles → A1 |
| Aucune cible oubliée | `targets` − union des `Files` | 0 |
| Sélecteurs de l'allowlist assignés | recoupement des 38 sélecteurs avec la table « Assertion migration ownership » | 38/38, chacun avec une étape propriétaire |
| `MatchCore` intouché | aucun `Files` ne prévoit de le modifier ; P13 exige le rejeu identique | conforme |
| Contrat legacy vs contrat 2 scindé | P2 pose la projection et la sélection interne (défaut HTTP = 18 clés), P7 n'ouvre que l'en-tête | conforme à R5/AC13 |
| Porte finale | P18 : revue de branche complète, aucun fichier modifié, 6 combinaisons CI | conforme |
| Couverture R/AC | table « Requirement and acceptance coverage » : R1–R8 et AC1–AC22 tous cités | conforme |

## Amendement requis et posé

P13 ajoute `tests/fixtures/phase4_start_coordinator.jsonl` (journal d'avant la phase 5, figé depuis
`aa8681f`, pour AC17). Il manquait aux `targets` : sans amendement, la porte de branche refuserait
l'étape pour fichier non autorisé (leçon de la phase 3). **Amendment A1** ajouté à
`docs/campaigns/phase5/spec.md`, daté, avec la raison mécanique. Le plan n'est pas modifié : A1
autorise exactement ce fichier.

## Risques que je surveille pendant les boucles

1. **P2 est la plus grosse étape** : elle change la projection, la sélection de contrat interne et la
   compatibilité HTTP 18 clés en même temps. Toute erreur y casse les fichiers déjà générés ; les
   tests de compatibilité doivent tourner à chaque étape P3–P6, comme le plan l'exige.
2. **P7 et le marquage de livraison du go** : `_go_delivered` ne doit être marqué que sur une réponse
   finale autorisée et sélectionnée, sinon le bypass post-go change de sens.
3. **P10 (budget invité)** : la borne doit être un temps écoulé monotone, jamais `remaining_s` du
   service ; un test qui dormirait 130 s réels doit être piloté par une horloge contrôlée.
4. **P13** : la fixture doit être produite depuis la révision gelée, pas depuis l'arbre courant.

## Ce que cette passe n'a pas vérifié

- Aucune étape exécutée : le plan est une intention, pas une implémentation.
- Les estimations de durée par étape ne sont pas fournies par le plan ; le runner les mesurera.
