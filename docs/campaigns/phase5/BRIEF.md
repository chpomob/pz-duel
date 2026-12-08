# Phase 5 — Le délai de départ ne bloque plus le chemin normal

Brief de campagne, 08/12/2026. Décision de l'opérateur : option 1 de l'analyse du 08/12 (« rendre
l'échéance non bloquante »), après trois lancements réels où il a dû cliquer « Continue in degraded
mode » pour démarrer.

## Le problème

Aujourd'hui deux fenêtres de 120 s (`go_timeout_s`) bornent le départ : la préparation (à partir de
l'ouverture du lobby) puis l'arrivée (à partir du go). À l'expiration, le service **verrouille**
(`timeout_latched`) et refuse tout go ou décompte tant que l'hôte n'a pas cliqué « continuer ».
Or les opérations bornées durent plus longtemps que la borne, mesuré sur ce poste :

- manche `3b0957f9…` (08/12, 22:22) : lobby +17,8 s, go +69,4 s ; A connecté +129,5 s (**+60 s**
  après le go), B +158,5 s (**+89 s**) ; décompte +159,6 s. A marché, avec 61 s de marge.
- manche `1636c217…` (22:00) : go +78,1 s ; A +188,1 s (+110 s), B +208,6 s (**+130 s**) ; timeout
  d'arrivée à +198,1 s (`missing: [B]`), `continue` cliqué à +324,5 s. B est arrivé **10 s** après
  l'échéance : sans verrou, le décompte partait seul.
- manche `8487c64a…` (22:02) : lobby +19,6 s ; l'invité se prépare à +134,8 s (115 s pour lancer le
  .bat) ; l'hôte n'a **aucune** préparation enregistrée → timeout readiness à +139,6 s (`missing:
  [A]`), `continue` à +145,9 s, puis annulation.

Conclusion : le verrou est une sécurité de spec (R4/AC9 de la phase 4 : « late valid readiness is
recorded without clearing the latch », « even 2 late arrivals cannot start countdown while the latch
remains »), pas une nécessité produit. Il transforme un simple retard humain en décision « dégradée »,
ce qui est faux : personne n'est dégradé quand les deux arrivent 10 s plus tard.

## Décision de l'opérateur (08/12/2026)

**Option 1 : l'échéance ne bloque plus le chemin normal.** À l'expiration, le service journalise le
fait (phase, camps manquants) et continue d'attendre ; le go part dès que les deux camps sont prêts,
le décompte dès que les deux sont connectés. Le bouton de poursuite dégradée reste disponible pour le
seul cas où l'hôte veut réellement forcer le départ (readiness manquante). L'annulation reste
disponible. Aucune décision de l'hôte ne doit être nécessaire dans le parcours normal.

## Ce que la phase doit livrer (orientations à confirmer ou corriger par la spec)

1. **Fin du verrou bloquant.** `timeout_latched` ne bloque plus `go`, `countdown` ni
   `launch_authorized`. L'expiration produit un fait journalisé (`timeout`, phase, camps manquants)
   et une projection informative (`deadline_expired`, `remaining_s = 0` ou `null`).
2. **Go unique et arrivée tardive.** Un go part quand les deux camps sont explicitement prêts (ou
   implicitement prêts par un bypass approuvé), même après l'expiration ; une préparation tardive est
   enregistrée et peut déclencher ce go. Le décompte garde son prérequis : deux joueurs connectés, et
   passe quand la dernière connexion est observée, même après l'échéance.
3. **Poursuite dégradée = un vrai forçage.** Le bouton ne sert plus qu'à forcer le go avec une
   préparation manquante (comportement actuel de la continuation de readiness) ; il journalise
   `continue` + cause dégradée. En phase d'arrivée, il ne peut rien forcer (le décompte exige deux
   connexions) : soit il disparaît, soit il ne fait que redémarrer un compte à rebours informatif.
   L'annulation reste offerte dans les deux phases.
4. **Le lanceur invité doit survivre à l'attente.** Aujourd'hui il s'arrête sur `timeout_latched` ou
   dès que `remaining_s <= 0` (`Assert-StartStatus`, `Wait-Go`), et il exige
   `remaining_s > 0` pour `launch_authorized`. Avec l'option 1, l'invité doit pouvoir attendre un
   hôte en retard : borne d'attente propre au lanceur (nouvelle clé de configuration, valeur à
   proposer), message clair, un seul lancement de client, et refus explicite si le service dit
   annulé/remplacé. Le contrat de statut (`Assert-StartStatus`) doit rester vérifiable : clés
   exactes, types, cohérences ; une nouvelle clé remplace ou complète `timeout_latched`.
5. **Compatibilité.** Un fichier de lanceur généré par l'ancienne version ne doit pas lancer un
   client dans un état incohérent : il reste utilisable pour le parcours rapide (go avant
   l'expiration) ; le parcours fluide exige le fichier de la nouvelle version. Le rematch renouvelle
   le fichier, comme aujourd'hui.
6. **Journal et rejeu.** Les faits `timeout`, `continue`, `ready`, `go`, `start_invalidated` gardent
   leur vocabulaire et leur ordre ; un journal d'avant la phase 5 doit se rejouer à l'identique. Le
   cœur du match (`MatchCore`) ne change pas.
7. **UI.** Compte à rebours informatif, camps manquants, état « on attend encore » sans vocabulaire
   de panne ; le bouton de forçage seulement là où il agit ; annulation toujours visible. Aucun texte
   ne doit affirmer qu'un joueur connecté est protégé ou figé (invariant phase 4).
8. **Docs, tests, CI.** READMEs bilingues (fenêtres, poursuite, fichier invité), tests AC de la
   phase 4 à réécrire là où ils pinent le verrou (AC8, AC9, AC10, AC14, AC17), suite par défaut
   verte sur les 6 combinaisons, stdlib uniquement, aucun réseau réel dans la suite par défaut.

## Invariants à ne pas casser

- Un seul go par lobby ; aucun lancement de client avant le go ; un seul client géré par le service.
- Décompte et `running` exigent deux joueurs connectés et les contrôles existants (contrat, sondes).
- Annulation, invalidation, rematch et arrêt restent atomiques ; aucune autorisation ne survit à un
  lobby remplacé.
- Les causes dégradées persistent au journal et à la projection ; aucun secret dans le journal.
- `PauseEmpty=true`, avertissement « dès qu'un joueur se connecte son monde tourne », annonces en
  jeu : inchangés.
- Le rejeu d'un journal d'avant la phase reste identique (le cœur ne bouge pas).

## Questions ouvertes pour la spec

- Nom et défaut de la borne d'attente du lanceur invité (proposition : `guest_wait_s`, 900 s, borné,
  configurable dans `runtime.json`).
- Que devient `timeout_latched` dans le contrat de statut : supprimé, ou conservé toujours faux pour
  la compatibilité de forme ?
- En phase d'arrivée, garder un bouton « continuer » inopérant ou le retirer ?
- Faut-il exposer les deux fenêtres (readiness/arrivée) séparément, ou garder un seul
  `go_timeout_s` informatif ?
- Le lanceur invité doit-il imprimer le temps restant (informatif) ou un simple « j'attends l'hôte » ?

## Preuves et références

- Journaux : `matches/3b0957f9…`, `matches/1636c217…`, `matches/8487c64a…` (horodatages `ts_ms`).
- Spec phase 4 : `docs/campaigns/phase4/spec.md` R4/AC8/AC9/AC10/AC14/R6 ; plan P2-P10.
- Code : `service/engine.py` (`_open_start`, `_reconcile_start`, `_maybe_issue_go`,
  `continue_start`, `_enter_countdown`, `_side_start_status`), `service/guest_launcher.py`
  (`Assert-StartStatus`, `Wait-Go`), `ui/app.js` (`startNotice`, `primaryAction`).
- Skill projet : `project-zomboid-duel` (phase 4, out-of-world start).
