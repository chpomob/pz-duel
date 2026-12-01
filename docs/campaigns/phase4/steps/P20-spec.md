---
name: phase4-p20
step: P20
based-on: CI rouge constate le 01/12/2026
spec: docs/campaigns/phase4/spec.md
---

# P20 — Réparer la CI Windows : un client qui ferme n'est pas une faute du double

## Problème

Depuis l'étape P8, la CI GitHub est rouge sur les trois jobs `pytest-windows` (3.12, 3.13, 3.14) alors
que les trois jobs Linux sont verts. Run témoin `46665339714` (commit P16) : `7 failed, 4470 passed,
44 skipped, 6 errors`, tous concentrés sur les tests P8 du lanceur invité et sur le double
`tests/doubles/launcher_check.py`.

Trois symptômes, une seule cause :

1. `AssertionError: not self.errors` (`launcher_check.py:204`), avec
   `ConnectionAbortedError: [WinError 10053] An established connection was aborted by the software in
   your host machine`, levée dans `self.wfile.write(raw)` (`launcher_check.py:176`) ;
2. `assert json.loads(body) == {"side": side, "lobby_id": lobby_id}` (`launcher_check.py:154`) échoue
   quand le corps n'est jamais arrivé ;
3. six `ERROR at teardown` sur `test_p8_each_request_has_the_configured_bound` et
   `test_p8_response_request_timeout_cannot_enlarge_wait_bounds`, même trace.

Cause : sur Windows, le script PowerShell généré ferme sa socket sans lire la réponse dès qu'il atteint
sa borne (ou après un `status`), et l'écriture du double échoue. Le double traite cette fermeture comme
une faute de son propre code, alors que c'est le comportement normal d'un client qui abandonne.

## Exigences

- R1 : une fermeture par le client avant ou pendant l'écriture de la réponse n'est **pas** une erreur du
  double. `ConnectionAbortedError`, `ConnectionResetError`, `BrokenPipeError` et `OSError` de code
  Windows 10053/10054 sont consignés comme `aborted`, distincts d'une faute.
- R2 : les garanties des tests P8 restent entières. `test_p8_each_request_has_the_configured_bound`
  continue de mesurer la borne configurée ; un `aborted` ne remplace jamais une mesure et ne fait pas
  passer un test qui devrait échouer.
- R3 : le corps d'une requête de disponibilité n'est comparé que s'il est complet ; sinon le double
  consigne `body_missing` avec la raison, et le test dit explicitement ce qu'il attend. Aucune assertion
  silencieuse, aucun `except: pass` autour de `json.loads`.
- R4 : régression dédiée : un client qui envoie sa requête puis ferme aussitôt ne doit produire ni
  exception ni `failed`, sur Windows comme sur Linux (test paramétrable, pas de `skipif` qui masquerait
  le cas Windows).
- R5 : rien n'est affaibli. Les tests doivent encore échouer si le script lance le jeu sans `go`, si la
  borne demandée dépasse la borne configurée, ou si le corps porte un autre côté ou un autre lobby.
- R6 : suite Linux verte, Python stdlib uniquement, aucun changement de sandbox/balance/packaging/CI
  (le workflow lui-même n'est pas modifié).

## Périmètre

    tests/doubles/launcher_check.py, tests/test_guest_launcher.py, tests/conftest.py

Aucun autre fichier. `service/guest_launcher.py` ne doit pas changer : le défaut est dans le double, pas
dans le script livré.

## Vérification

- `pytest` complet vert en local (Linux).
- Après push : les trois jobs `pytest-windows` doivent passer, vérifiés par
  `gh run watch <id> --exit-status` sur le run déclenché par le commit.
- Le rapport de l'étape cite l'identifiant du run vert et le compte de tests par job.

## Commit attendu

`fix(phase4): P20 — le double du lanceur tolère un client qui ferme (CI Windows)`
