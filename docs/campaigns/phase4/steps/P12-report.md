# P12 — rapport de travail (01/12/2026)

Statut : **bloqué par le périmètre, étape non validée, aucun commit de succès**.

## Frontière rencontrée

La garde RealMatch exigée par R1/R4 rend nécessaire une adaptation du helper partagé
`Lobby.join_and_resolve()` dans `tests/test_contract.py`. Ce helper connecte actuellement
les deux joueurs et résout leurs sondes sans obtenir de go. Ses utilisateurs attendent
ensuite le décompte. Cette préparation est incompatible avec la nouvelle garde ; leurs
assertions de contrat, d'annonces et de rejeu doivent être conservées.

Le fichier est hors de la liste autorisée de P12. Il n'a pas été modifié. Une demande
d'extension limitée à cette préparation est en attente. L'instruction « Si un fichier hors
liste doit changer, tu t'arrêtes et tu l'écris dans le rapport plutôt que de l'éditer »
empêche de déclarer cette livraison terminée.

Reproduction sur le code modifié :

```text
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_contract.py -x
1 failed, 10 passed
FAILED test_lobby_does_not_wait_for_a_wound
```

L'état observé reste `lobby`, A et B sont connectés, et les sondes sont valides ; le go
manque. La solution est d'obtenir readiness/go via les API du coordinateur dans le helper,
puis de délivrer le même go aux deux participants avant leurs observations de connexion.
Il faut aussi traiter son scénario qui avance de 300 secondes puis revient à l'instant
initial : le timeout doit être explicitement continué, pas effacé par le test.
Les préparations individuelles dans `tests/test_match.py` devront être adaptées dans la
même passe, sans changer leurs assertions. Aucun contournement de la garde de production
ni modification indirecte du module de test hors périmètre n'a été ajouté.

## Ce qui existait

P2–P5 fournissaient le coordinateur : readiness explicite par camp, go unique, timeout
verrouillé, décisions de bypass/continuation et invalidation. Ces décisions n'étaient pas
imposées aux transitions de RealMatch.

P10 avait arrêté les appels du protocole hold, rejeté ses rapports par le lecteur vivant,
supprimé ses opérations Lua et ouvert la dérive au running. Ses tests couvraient déjà un
match normal et dégradé complet, les sondes et leurs séquences, le rejeu, la publication
sans OnTick et l'écart d'âge avant le départ. P11 avait retiré le paramètre held des annonces.

## Changements présents dans le workspace

- Garde commune de RealMatch avant décompte et avant running : identité du match et du lobby,
  arrêt, go/décisions du coordinateur, présence actuelle et sondes résolues. Le contrat,
  les sondes en échec et les règles sont revalidés avant chaque transition.
- Publication des observations puis lecture complète des sorties avant la décision finale.
  Les entrées lues au seuil sont conservées sur plusieurs passes si nécessaire. Atomes,
  résultats et anomalies gardent leur ordre de lecture ; ils atteignent le cœur au tick 0
  quand le départ est accepté, ou le journal d'avant-match dans leur ordre si le départ
  attend/refuse. Une déconnexion en attente empêche running.
- Engagement de phase sous le verrou d'état ; écritures du journal et construction du cœur
  hors de ce verrou. Une garde finale refusée produit un diagnostic sans spam à chaque passe.
- Une continuation peut répondre avec succès si le décompte qu'elle autorise a déjà commencé
  pendant son fsync. Son contrôle final conserve l'identité et refuse annulation/remplacement.
  Cela ne rend pas les opérations d'admission disponibles après le lobby.
- Suppression des constantes, états et méthodes inactives du hold, de ses rapports et de son
  catalogue de lecture auxiliaire. Les fonctions pures `held_player` et le `HOLD_CALLS` partagé
  restent disponibles pour P13, sans appelant vivant de rapport.
- `_hold_commands_to` était encore utilisé pour différer des commandes pendant une sortie
  serveur avec backlog. Son comportement indépendant du protocole est conservé sous le nom
  `_defer_commands_to`, avec `_deferred_exits`. `_suspend_drift`, grâce, reconnexion et
  rebasage de redémarrage restent présents.

Aucun fichier de production hors de `service/engine.py` n'a été modifié. `service/state.py`
ne nécessitait pas de changement : ses formateurs conservés sont l'exception explicite P13.
`tests/test_replay.py` et `tests/test_clock.py` sont inchangés.

## Régressions ajoutées dans tests/test_match.py

| Critère / constat | Test |
| --- | --- |
| AC3 : processus, zéro/un connecté, readiness sans présence | `test_p12_ready_and_processes_cannot_replace_current_presence` |
| AC3/R4 : deux arrivées manuelles et readiness ne valent pas approbation | `test_p12_two_manual_arrivals_need_a_host_decision` |
| AC3 barrières (a), (b), (c), reprise après cancel sans go supplémentaire, lancement ni running | `test_p12_cancel_delayed_real_transition_never_resumes_start` |
| AC3 : contrat, sondes et règles avant les deux transitions | `test_p12_revalidates_prerequisites_before_each_transition` |
| AC3 : déconnexion en attente, avec/sans backlog, puis retour | `test_p12_countdown_boundary_reads_all_telemetry_before_running` |
| AC9 : bornes 119/120, deux arrivées tardives, latch et décisions explicites | `test_p12_two_late_arrivals_cannot_clear_a_timeout` |
| AC9 : deux renouvellements, même go, 120 secondes, présence toujours requise | `test_p12_arrival_renewals_keep_one_go_and_require_presence` |
| Revue 3 : lectures d'état disponibles pendant les écritures countdown/running | `test_p12_transition_fsync_leaves_state_reads_available` |
| Revue 3 : backlog, atome au premier tick et rejeu ; refus gardant l'ordre atome/résultat | `test_p12_countdown_boundary_reads_all_telemetry_before_running` |
| AC12 : définitions inactives supprimées et formateurs sans appelant vivant | `test_p12_engine_contains_only_the_retained_hold_formatters` |

Les protections P10 existantes restent inchangées :
`test_p10_complete_match_without_hold_commands_or_results` (normal/dégradé et caps anciens),
`test_p10_drift_baseline_opens_at_running`, `test_p10_live_reader_rejects_obsolete_hold_reports`,
`test_caps_leave_at_server_start_with_pause_empty`, `test_paused_ticker_reads_applies_and_acks`
et les tests Lua/HUD conservés dans P9F21/P9F26 et P11.

## Vérification réalisée

Python de la venv : **3.14.7**, Linux.

```text
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_match.py \
  -k 'p12 or p10 or paused_ticker or caps_leave' --maxfail=2
34 passed, 159 deselected

.venv/bin/python -m pytest -q -p no:cacheprovider \
  tests/test_phase4.py tests/test_replay.py tests/test_clock.py \
  tests/test_phase3_p9f21.py tests/test_phase3_p9f26.py tests/test_stdlib_only.py --maxfail=3
548 passed
```

Les nouvelles régressions ont aussi été exécutées contre le module engine de HEAD, chargé
en mémoire sans modifier les fichiers : **6 échecs, 3 succès**, arrêt au sixième échec.
Les échecs prouvent notamment le décompte sans décision, la déconnexion à la frontière avec
et sans backlog, la perte d'atome derrière un backlog, running après annulation à la
barrière finale et les constantes hold encore présentes. Les tests ont donc une différence
observable avec le code initial.

`git diff --check` passe. Le gate complet lancé sur le code initial a été interrompu après
1815 succès et 5 skips : il ne valide pas les modifications. Le test existant de contrat
reproduit ensuite le blocage de préparation décrit plus haut sur le code modifié.

La suite complète verte et la matrice Python 3.12/3.13/3.14 Linux/Windows ne sont **pas**
revendiquées. Les régressions existantes de grâce/reconnexion/redémarrage et annonces doivent
être rejouées après adaptation autorisée du helper partagé. Aucun test existant n'a été
supprimé, affaibli, remplacé ou ignoré. Aucun commit n'a été créé pour cette étape incomplète.
