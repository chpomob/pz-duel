# Phase 4 — Démarrer sans tenir : personne dans le monde avant que les deux soient prêts

Brief de campagne, écrit le 29/11/2026, après une manche réelle où la tenue d'avant-match a laissé
l'invité se faire repérer, bousculer et tuer (match `3360255b…`).

## Le problème

La tenue d'avant-match existe pour empêcher qu'un joueur fasse tourner son monde pendant que l'autre
arrive. En jeu, elle ne protège rien : elle pose quatre leviers dont trois ne font rien sur 42.22.2,
et le quatrième (god mode) n'est pas consulté par la morsure. Le résultat observé est le pire des
deux mondes : le joueur est figé (il ne peut pas fuir) et le monde continue (les zombies le tuent).

La sortie n'est pas un cinquième levier : c'est de ne plus avoir besoin de tenir. Tant que personne
n'est connecté à un monde, `PauseEmpty=true` le fige pour de vrai — c'est le seul gel que le moteur
honore. La phase 4 déplace donc l'attente **hors du monde** : les deux joueurs attendent un `go`
émis quand les deux sont prêts, et personne ne lance `+connect` avant.

## Faits vérifiés le 29/11/2026 (à ne pas re-discuter)

1. **Manche réelle `3360255b…`** (`matches/3360255b…/journal.jsonl`) : `hold_applied` à +206 s avec
   `calls=[setInvulnerable, setZombiesDontAttack, setInvisible, setIgnoreMovement]` et `moved_tiles 0.0`
   sur l'anchor `10721.5,10630.5` ; `hold_leaked` 0.36 → 0.79 → 1.18 cases à +320,8 s ; à +326,3 s
   `OnCharacterDeath` puis `damage_taken {hp: 0, attacker: zombie, damage: 100, source: health,
   x: 10722, y: 10631}` ; le service écrit à 20:49:34 `camp A mort avant le début du match`.
2. **`setInvisible` et `setZombiesDontAttack` sont des cheats de rôle refusés en silence** (javap,
   `projectzomboid.jar` 42.22.2) : sans `Capability.ToggleInvisibleHimself` /
   `UseZombieDontAttackCheat`, la méthode remet le drapeau à `false` et rend la main sans lever
   d'erreur. Un joueur qui se connecte a le rôle `user`, qui n'a aucune capability
   (`~/Zomboid/db/<serveur>.db` : « Have no capabilities », `defaultForNewUser = 2`). `pcall` réussit,
   le journal dit « appliqué », rien n'est posé.
3. **Même accordées, deux de ces leviers n'ont pas de lecteur vivant** : `isZombiesDontAttack` n'est lu
   que par `IsoZombie.getShouldAttack()`, méthode privée sans aucun appelant ; et aucun état zombie ne
   lit `isInvisible` (rendu, radio, UI, carte, états animaux seulement).
4. **Le god mode ne couvre pas une morsure** : `ZombieHitPlayerPacket.process → Bite.process →
   BodyDamage.AddRandomDamageFromZombie(...)` puis, sur drag-down, `IsoGameCharacter.Kill(zombie)`.
   `isInvulnerable` n'est lu que par `CombatManager.applyDamage*`, que la morsure n'emprunte pas.
5. **Le gel d'horloge ne gèle pas le monde** : `setMultiplier(0.0001)` a bien figé l'âge du monde
   (`age: 2` sur tous les beats de la tenue) et l'invité a quand même été mordu 120 s après son arrivée.
6. **`PauseEmpty=true` est déjà la valeur livrée** (`service/servers.py:760`) et l'ancien deadlock a
   disparu : les `caps` partent maintenant de `Events.OnServerStarted` (+ un écouteur
   `OnTickEvenPaused`), et la manche du 29/11 a atteint `contract` 19 s après le démarrage avec ce
   réglage. Un serveur **vide** est donc réellement figé ; dès qu'un joueur entre, il ne l'est plus.
7. **Le lanceur invité est un polyglotte batch + PowerShell** (`service/guest_launcher.py:95`) qui
   embarque sa ligne de jointure `::PZDUEL-JOIN <host> <port> <password>` (ligne 71) et lit déjà son
   propre fichier ; il est servi en mémoire par `ShareServer` sur `/<jeton>/pz-duel-join.bat`
   (`service/share.py:143-155`) pendant que le lobby est ouvert. Un aller-retour HTTP de plus ne
   demande aucune dépendance nouvelle.
8. **Le service est stdlib uniquement**, et un test l'asserte (`tests/test_stdlib_only.py`). La CI
   tourne sous Linux 3.12/3.13/3.14 et `pytest-windows` sur les mêmes versions.

## Décision de l'opérateur (29/11/2026)

**Option 1 de l'analyse : départ sans tenue en monde.** Les deux joueurs attendent un `go` émis quand
les deux sont prêts ; personne n'est connecté à un monde avant ; `PauseEmpty=true` fait le gel ; le
bloc tenue du mod (quatre setters, multiplicateur, canal `hold`, verrou client) et le protocole
`hold_time`/`release_time` de l'arbitre disparaissent.

## Recommandations de l'orchestrateur, à confirmer ou à corriger avant le plan

- **D1 — les deux joueurs reçoivent le `go`**, pas seulement l'invité : sinon l'hôte se connecte seul
  et son monde tourne pendant que l'invité démarre, ce qui recrée exactement l'inégalité qu'on
  supprime.
- **D2 — un ancien `.bat` déjà distribué reste utilisable** : s'il se connecte sans avoir attendu le
  `go`, le duel n'est pas refusé, mais le lobby et le journal annoncent un départ non protégé
  (dégradé, jamais silencieux, jamais de kick).
- **D3 — le `go` est borné dans le temps** : une valeur `go_timeout_s` dans `service/runtime.json`
  (proposition : 120 s) ; passé ce délai sans les deux joueurs, le lobby dit ce qui manque et laisse
  l'hôte annuler ou continuer en dégradé annoncé.

## Cible

- `service/share.py` — endpoints de disponibilité et de `go` sur l'écouteur de partage, liés au jeton
  d'invitation, idempotents, bornés (pas de fuite d'état entre deux duels).
- `service/engine.py` — état « prêt » par camp (hôte et invité), émission du `go` une seule fois quand
  les deux sont prêts, démarrage du décompte seulement quand les deux joueurs sont connectés,
  suppression de `hold_time`/`release_time`/`_hold_commands_to`/`_suspend_drift` s'ils n'ont plus
  d'objet, et message honnête quand le démarrage est dégradé.
- `service/api.py` — action de disponibilité de l'hôte, et lecture du `go` par le lanceur.
- `service/guest_launcher.py` — le `.bat` pose sa disponibilité, attend le `go` avec un compte à
  rebours visible, puis seulement lance `+connect` ; échec réseau dit quoi faire, jamais un lancement
  silencieux du jeu sans `go`, et l'option du code du lanceur (SHA-256) reste intacte.
- `service/runtime.json` — délais (`go_timeout_s`, cadence de scrutation) et pas de valeur en dur.
- `mods/duelcore/42.21/media/lua/server/DuelCore.lua` et `.../client/DuelHud.lua` — retrait du bloc
  tenue et du canal `hold` ; le HUD garde un écran d'attente qui ne prétend rien tenir.
- `ui/app.js` — un seul bouton principal, son libellé dit l'état réel (en attente de l'invité / prêt /
  départ), et l'écran de dégradation.
- `tests/` — machine à états de disponibilité, génération du `.bat` (le script contient bien l'attente
  et le jeton), absence de `+connect` avant le `go`, compatibilité d'un ancien `.bat`, et un test qui
  asserte qu'aucun levier de tenue ne subsiste.
- `README.md`, `README.fr.md`, `docs/design/fr/02-archi-deux-serveurs.md` (+ `en/`) — le parcours
  hôte/invité change : à documenter, pas à laisser diverger.
- `docs/campaigns/phase4/` — ce brief, les findings, la spec, le plan et le compte rendu du duel réel
  de vérification.

## Hors périmètre

- Le duel décentralisé (analysé, non commencé).
- Le réglage du sandbox et l'équilibrage.
- Le packaging Windows au-delà du lanceur invité (l'exe, le canal de test, la CI de release).
- La publication Workshop.

## Ce que « fini » veut dire

1. Plus aucun levier de tenue dans le mod, plus aucune commande `hold_time`/`release_time` dans
   l'arbitre, et un test qui empêche leur retour.
2. Un invité ne peut pas entrer dans son monde avant le `go` ; l'hôte non plus.
3. Toute dégradation est dite : dans le lobby, dans `/api/state` et dans le journal, avec sa cause.
4. La suite complète reste verte sur les quatre jobs (dont `pytest-windows`), et un test qui parle
   réseau reste impossible à écrire par accident.
5. Un duel réel de bout en bout est rejoué avec deux joueurs et raconté dans
   `docs/campaigns/phase4/` : au moins une manche où l'attente a lieu et où personne n'est blessé
   avant le décompte.
