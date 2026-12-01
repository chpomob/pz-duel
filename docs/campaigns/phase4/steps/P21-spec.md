---
name: phase4-p21
step: P21
based-on: CI rouge residuel du 01/12/2026 (run 46710142170)
spec: docs/campaigns/phase4/spec.md
---

# P21 — Finir la CI : le doctest de campagne et l'intermittence du partage

## Problème

Le correctif P20 a supprimé la tempête Windows (7 échecs et 6 erreurs → 1 échec), mais le run
`46710142170` reste rouge sur deux causes distinctes, une par famille de job.

1. **Windows (`pytest-windows` 3.12/3.13/3.14), 1 échec** : c'est un **doctest de documentation**.
   P19 a branché `docs/campaigns/phase4/real-duel.md` dans `pytest.ini`
   (`testpaths` + `addopts = --doctest-glob=real-duel.md`). Le bloc exécutable y affirme
   `callers == [('tests/test_guest_launcher.py', 'test_p7_context_is_required')]` ; P20 a ajouté un
   appelant, et le chemin rendu diffère sous Windows. Un exemple de rapport n'a pas à décider du vert
   de la CI.

2. **Linux (`pytest` 3.12), 1 échec intermittent** :
   `tests/test_share.py::test_p7_failed_referee_listener_only_refuses_its_own_launcher[B-False]`,
   ligne 1789 `assert invite["share_available"]` qui vaut `False`. Le test lit l'instantané
   `state["invite"]` rendu par `start_lobby`, alors que la disponibilité du partage est un fait du
   moment : si le listener du côté non bloqué n'est pas encore lié quand l'instantané est pris, la
   valeur est fausse. Le même test est déjà apparu en flake pendant P13 — il n'est pas bruité, il est
   mal fondé.

## Exigences

- R1 : retirer le doctest de documentation de la suite par défaut. `pytest.ini` revient à
  `testpaths = tests` sans `addopts` de doctest. Les vérifications d'archive de campagne qu'il portait
  (identité de spec, préfixe du plan, hash des fichiers) deviennent un vrai test Python dans
  `tests/test_phase4_archive.py`, avec des chemins normalisés (`posixpath`/`PurePosixPath`) pour être
  identiques sous Linux et Windows, et sans dépendre du nombre d'appelants d'un fichier de production.
- R2 : `share_available` doit dire la vérité au moment où il est lu. Un côté dont l'écouteur de partage
  n'est pas lié ne publie pas `share_available: true` ; inversement, quand l'écouteur est lié, l'état
  publié le dit sans attendre une passe ultérieure. Si le produit ouvre les écouteurs après l'ouverture
  du lobby, l'état de lobby doit rester cohérent à chaque lecture (pas d'instantané périmé).
- R3 : le test de P7 est corrigé sur le fond, pas contourné : l'assertion porte sur l'état **courant**
  (relu après coup, ou rendu par la route interrogée) et non sur un instantané capturé avant l'ouverture
  des écouteurs. Aucun `sleep`, aucun `retry` ne doit masquer la course : si la valeur peut être fausse
  un instant, c'est le produit qui est corrigé, et le test le prouve.
- R4 : régression dédiée : démarrer un lobby en mode arbitre N fois (N ≥ 20) et vérifier à chaque tour
  que la disponibilité publiée correspond à ce que l'écouteur accepte réellement ; sur Windows comme sur
  Linux, sans `skipif`.
- R5 : rien n'est affaibli. Les garanties de P7 restent : un côté bloqué refuse son lanceur (`409`,
  `LauncherRefused`), l'autre sert son `.bat`, et le corps servi est identique à celui du lanceur local.
- R6 : suite locale verte, stdlib uniquement, aucun changement de workflow CI.

## Périmètre

    pytest.ini, docs/campaigns/phase4/real-duel.md, service/engine.py, service/share.py, service/state.py,
    tests/test_share.py, tests/test_phase4.py, tests/test_phase4_archive.py

## Vérification

- `pytest` complet vert en local (Linux).
- Après push : les huit jobs du run (build-windows, pytest 3.12/3.13/3.14, pytest-windows 3.12/3.13/3.14)
  doivent être verts, vérifiés par `gh run watch <id> --exit-status`.
- Le rapport cite l'identifiant du run vert et le compte de tests par job ; sans run vert, l'étape est
  incomplète, pas « corrigée ».

## Commit attendu

`fix(phase4): P21 — doctest de campagne retire de la suite, disponibilite du partage lue au present`
