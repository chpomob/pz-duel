# Archange « deux serveurs » — conception détaillée

*Français — [English version](../en/02-two-server-architecture.md)*

Décision : **architecture B**. Un ordinateur héberge deux serveurs PZ dédiés (un monde par joueur)
et l'arbitre local. Il peut aussi jouer le camp A (mode hôte) ou recevoir deux joueurs distants
(mode arbitre). Le contrat de départ phase-5 ci-dessous décrit le comportement actuel
(R1–R8 ; AC1–AC22).

### Préparation, go et reprise (phase-5)

En mode hôte, cliquez sur **`Ready`** même sans invité connecté. Les contrôles du jeu local et du mod
installé précèdent l'enregistrement de la préparation de A. Le bouton devient
`Waiting for opponent readiness`, puis `Starting the game` après le go commun. En mode arbitre,
l'opérateur envoie une invitation distincte à A et B, suit leurs deux préparations et gère les
approbations exceptionnelles ; aucun lancement local n'est proposé (`no_local_player`).

Les nouveaux lanceurs phase-5, **avec et sans vérification du code**, trouvent le jeu, valident le mod
dans un dossier temporaire, signalent la préparation puis affichent l'attente hors des mondes jusqu'au
go du service. Aucun parcours pris en charge n'exécute `+connect` avant autorisation. La vérification
SHA-256 reste éteinte par défaut ; activée, elle refuse un code erroné avant installation, préparation
ou lancement. Préparation, permission de lancer, processus actif et connexion observée sont distincts.

Le décompte ne commence que si les **deux joueurs sont actuellement observés connectés**, le go commun
est émis, l'autorité actuelle d'invitation/de départ est valide, les contrôles de contrat et les sondes
réussissent et aucune décision n'est en attente. La présence et l'autorité de départ sont revérifiées
**avant de passer en running**. Le go libère les deux parcours sans rendre leurs temps de chargement identiques.
**Dès qu'un joueur se connecte, son monde tourne et peut le blesser avant le décompte.**
`PauseEmpty=true` ne met en pause qu'un serveur vide : il n'y a **aucune protection contre les blessures**
pour un joueur connecté, pendant l'arrivée ou le décompte. L'ancien maintien du mouvement, de la santé
et du temps a été retiré. La fin de l'arrivée efface les délais actifs ; une déconnexion pendant le
décompte exige toujours une présence actuelle, sans rouvrir de fenêtre ni autoriser un lancement de remplacement.

Valeurs par défaut dans `service/runtime.json` (le service calcule le temps restant avec son horloge monotone) :

- `go_timeout_s` = `120 s` : deux fenêtres informatives indépendantes de 120 secondes, préparation depuis
  l'ouverture du lobby jouable et arrivée depuis le go unique. Ouvrir le lanceur plus tard ne redonne pas un délai de préparation entier.
- `go_poll_s` = `1 s` : intervalle enregistré d'interrogation du statut de départ.
- `go_request_timeout_s` = `5 s` : limite enregistrée par requête de préparation/statut ; distincte du délai UPnP.
- `guest_wait_s` = `900 s` : tentative invitée indépendante, valeur par défaut aussi si absente, maximum `3600 s`.
  La configuration accepte les nombres finis avec `0 < guest_wait_s <= 3600`, y compris les secondes fractionnaires
  (par exemple `0.05`) ; les booléens et valeurs non numériques sont refusés, au chargement comme à l'injection.
- `countdown_s` = `3 s` : décompte après les contrôles de connexion et de départ ci-dessus.

Pendant une fenêtre active, le lobby affiche les secondes restantes du service ; après expiration,
il affiche `Still waiting` avec les préparations ou connexions **actuellement** manquantes. Le fait
historique de dépassement conserve les camps manquants à l'expiration, mais l'expiration seule ne rend pas le départ dégradé,
ne crée aucune décision en attente et ne révoque pas l'autorité actuelle. Quand les deux camps sont
effectivement prêts et qu'aucun contournement n'est en attente, la préparation tardive permet automatiquement le go unique ; un go à 150 secondes ouvre l'arrivée jusqu'à 270 secondes.
Les connexions tardives progressent automatiquement si les contrôles ci-dessus passent :
aucune décision de l'hôte n'est requise pour une progression tardive normale. Attendre encore n'exige
jamais une nouvelle décision de l’hôte. Une expiration **ne rappelle pas** un lancement de client déjà autorisé.

`Cancel start` reste disponible pendant la préparation et l'arrivée, avant et après expiration.
`Continue in degraded mode` est exceptionnel : sous `Force readiness`, l'hôte peut forcer uniquement
la préparation manquante du lobby courant après son échéance, sans fabriquer de préparation explicite.
Cela consigne `continue` avec la cause `timeout_continuation`, la phase `readiness` et les camps manquants
**au moment de la décision**. Un départ forcé reste dégradé même si tout le monde est devenu prêt entre-temps ;
tout contournement en attente exige encore son approbation propre. L'hôte doit approuver séparément chaque contournement avant go, avant tout forçage de préparation.
Le forçage ne renouvelle aucun délai, ne dispense pas des deux connexions et n'émet pas de second go.
En particulier, la continuation d'arrivée est indisponible et ne peut pas renouveler la fenêtre.
Cela n'émet jamais un autre go et ne répète aucun lancement de client géré par le service.
Une continuation sans objet ou périmée est refusée sans fait de continuation ni mutation de décision.

Une connexion manuelle ou un lanceur antérieur à la phase-4 (**legacy**) peut arriver trop tôt.
Le service accepte la connexion sans expulsion au seul motif du contournement et conserve une cause
dégradée `legacy_bypass` par camp. Avant go, il bloque les lancements pris en charge jusqu'à l'approbation
explicite de ce camp, même avec deux préparations explicites et indépendamment de l'expiration.
`Approve bypass for side A` (ou B) indique l'approbation en attente au-dessus de `Continue in degraded mode`.
Approuver le contournement ne compte ce camp comme implicitement prêt que pendant sa connexion,
sans changer sa préparation explicite ni l'**échéance initiale de préparation**.
Le traitement distingue le moment de la connexion : le contournement après go est consigné sans approbation
pour un camp connecté sans remise effective du go, sans aucune décision en attente, même après expiration de l'arrivée.
Il conserve l'autorité des autres invitations actuelles et la progression par les connexions,
sans nouveau go ni renouvellement de l'intervalle d'arrivée, et ne peut pas autoriser un lancement local en double ;
une connexion après remise effective du go n'est pas un nouveau contournement. Les causes réelles de
forçage/contournement persistent pendant le match et restent dans son journal ; un simple retard n'en crée pas.

Le budget invité, l'intervalle d'interrogation et le délai de requête sont enregistrés dans l'invitation générée.
Une tentative commence juste avant l'envoi de la préparation, après préparation locale réussie et
éventuelle vérification du code, et couvre le POST, les requêtes de statut et les attentes intermédiaires.
Le premier GET de statut est immédiat après une réponse de préparation réussie s'il reste du budget.
Chaque GET suivant attend au moins le `go_poll_s` enregistré après la réponse de statut précédente.
Chaque requête est bornée par le délai de requête enregistré et le budget restant de la tentative ;
temps du service, durée des réponses, nombre de requêtes et changements d'horloge civile ne peuvent pas prolonger la tentative.
Les nouveaux lanceurs continuent sur les réponses valides expirées mais en attente et lancent une seule
fois sur autorisation actuelle valide reçue avant leur limite locale. Ils affichent l'attente de l'hôte,
sans présenter la fenêtre du service comme une limite de lancement.

À épuisement du budget local, sur **erreur réseau**, erreur HTTP ou réponse invalide, le lanceur explique
la cause et ne lance pas : vérifiez avec l'hôte, puis rouvrez le **même fichier du lobby courant** pour
réessayer avec une nouvelle tentative indépendante tant que cette invitation reste valide. La préparation
est idempotente. Annulation, fin, erreur du lobby, arrêt ou remplacement invalident l'invitation :
demandez le **nouveau fichier et le code optionnel**. Un service incompatible exige aussi sa mise à jour
et un nouveau fichier ; n'utilisez pas un fichier endommagé ou remplacé.

Les anciens fichiers à autorisation phase-4 et les appels sans sélection gardent une compatibilité limitée :
les anciens fichiers phase-4 gardent le parcours rapide sur autorité valide avant expiration, mais
refusent une fenêtre active expirée ou une invitation invalide. L'expiration s'évalue par phase active :
une nouvelle fenêtre d'arrivée après un go tardif peut autoriser un ancien fichier encore en attente ou relancé.
Cependant, une invocation terminée ne reprend jamais automatiquement, et les fichiers antérieurs à la phase-5 ne prennent pas en charge l'attente invitée prolongée.
Demandez un fichier nouvellement généré pour obtenir ce budget.

À **chaque revanche**, téléchargez et envoyez le nouveau fichier phase-5 et son code optionnel pour chaque camp distant.
Autorité d'invitation, octets du fichier et code optionnel sont renouvelés, malgré les **identifiants de jeu conservés**.
Les anciens fichiers phase-4 refusent le lobby terminé ; les anciens fichiers phase-5 ne peuvent pas non plus autoriser le lobby de remplacement.
Seuls les fichiers legacy ou les connexions manuelles réutilisent ces identifiants si l'adresse et les
ports correspondent encore, avec le traitement du contournement ci-dessus. Retaper l'ancien mot de
passe dans un nouveau duel ne réactive pas une invitation terminée.

Commandes locales et actions API correspondantes (les libellés de décision apparaissent au-dessus de `Continue in degraded mode`) :

| Commande / décision | Requête | Action |
| --- | --- | --- |
| `Ready` | `POST /api/action` | `ready` |
| `Force readiness` / `Continue in degraded mode` | `POST /api/action` | `continue_start` |
| `Approve bypass for side A` / `Continue in degraded mode` | `POST /api/action` | `continue_start` |
| `Approve bypass for side B` / `Continue in degraded mode` | `POST /api/action` | `continue_start` |
| `Cancel start` | `POST /api/action` | `cancel` |

La page transmet `lobby_id` pour identifier le départ. Pour `continue_start`, envoyez aussi
`decision` avec la valeur de `pending_decision` ou, pour forcer les préparations manquantes,
`{"cause":"timeout_continuation","missing":["B"]}` en adaptant la liste aux camps affichés.
Une décision périmée est refusée. Quand le joueur est connecté, son invitation ne peut plus lancer
un autre client. Si la création du processus local échoue, l’hôte peut utiliser `Retry launch`.
Pendant le décompte, une présence périmée suspend le départ. La page indique le camp attendu
et permet d’annuler avec `Cancel start`.

Pour l'API : l'action locale protégée `ready` de `POST /api/action` enregistre la préparation locale ;
la compatibilité `open_game` utilise la même autorisation de départ. `continue_start` réalise uniquement
l'approbation exceptionnelle ou le forçage de préparation applicable ; `cancel` annule l'attente dans les deux phases.
`POST /<token>/ready` exige exactement `side` et `lobby_id` ; `GET /<token>/start` n'a pas de corps.
Ces routes d'invitation n'offrent jamais la continuation de l'hôte. Les nouveaux lanceurs envoient un seul
`X-PZDuel-Start-Contract: 2` pour la préparation et le statut. Un appel sans sélection reçoit la forme legacy à 18 clés ;
le contrat 2 a 19 clés, dont `deadline_expired`. Toute autre sélection ou sélection répétée est refusée.
La sélection n'accorde aucune autorité : jeton, camp, lobby, route, méthode HTTP, limites du corps et
contrôles d'annulation/remplacement restent obligatoires. La validation refuse identité, forme, types
et autorité incohérents ; `remaining_s = 0` peut autoriser l'arrivée uniquement avec une autorité actuelle valide du contrat 2.
Les réponses legacy masquent go/autorisation pendant une fenêtre active expirée, gardent `timeout_latched = false`
et `timeout_missing = []` et ne comptent pas un go masqué comme remis.
Les réponses au POST de préparation et au GET de statut peuvent toutes deux remettre le go : une réponse
avec `launch_authorized = true` et go compte comme remise effective pour la détection des contournements,
y compris le POST de préparation qui émet le go. Les lanceurs phase-5 ignorent le go dans la réponse au POST
et exigent un GET de statut de confirmation avant de lancer ; les anciens lanceurs phase-4 et les appels API
peuvent utiliser l'autorisation du POST.
`/api/state` expose les 17 champs communs, avec des dictionnaires A/B de préparation explicite/implicite
approuvée et de présence actuelle, ainsi que `lobby_id`, phase, go, échéance, temps restant, expiration, verrou de
compatibilité faux, camps manquants au premier dépassement, décision en attente, `degraded`, causes dégradées persistantes,
éligibilité et réglages d'interrogation/requête. Les champs propres aux invités sont `side` et `launch_authorized`.
Préparation, go, dépassement, contournement et continuation exceptionnelle sont journalisés sans secrets
d'invitation ; les interrogations ne répètent pas ces transitions.

Implémentation : `service/engine.py` coordonne décisions et décompte ; `service/share.py` sert les
invitations par camp ; `service/guest_launcher.py` bloque les deux variantes jusqu'au go ; `ui/app.js`
affiche la projection de départ. Le [guide français](../../../README.fr.md) détaille installation
et réseau ; le [registre de campagne](../../campaigns/phase4/real-duel.md) suit R8/AC17–AC18.
La [spec approuvée](../../campaigns/phase4/spec.md), le [plan](../../campaigns/phase4/plan.md),
le brief et les constats restent réunis. AC18 reste incomplet jusqu'aux observations réelles de P18 ;
les tests automatisés et cette procédure ne le prouvent pas.
Aucune nouvelle preuve de duel réel n'est revendiquée pour la phase-5.

Les sections numérotées conservent l'exploration initiale et ses estimations, sauf les notes de
configuration et d'horloge actualisées ci-dessous. Les options de pause/reprise et les durées des
spikes sont des propositions historiques, pas des garanties implémentées. Le départ et la reprise
actuels sont décrits ci-dessus et dans le guide.

---

## 1. Pourquoi ce choix simplifie réellement le concept

| Contrainte du concept | En solo (archi A) | En deux serveurs (archi B) |
|---|---|---|
| Interdire l'accélération du temps | À imposer par mod (`setGameSpeed` en boucle) | **Gratuit** : en multi, l'UI vitesse/pause du client est désactivée. Preuve dans le jeu installé : `media/lua/client/ISUI/SpeedControlsHandler.lua` ligne 5 — `if isClient() then return; end` |
| Synchroniser les horloges | Horloge maître + gel/dégel permanent des deux jeux | Les deux serveurs partent de la même date/heure (`StartYear/Month/Day/Time`) et du même `DayLength` → même rythme configuré ; les arrivées décalent les horloges. Les serveurs vides se mettent en pause ; voir §5 |
| Installer le mod chez les joueurs | Mod + agent sur chaque PC | Le lanceur prépare le mod embarqué, attend le go, l'installe puis connecte ; pas de publication Workshop nécessaire |
| Empêcher l'édition des saves | Impossible en solo | L'hôte possède les saves ; les joueurs n'y touchent pas |
| Pause en cours de match | Native (menu) mais à propager | Aucune pause du joueur connecté ; voir le contrat phase-5 ci-dessus et les options historiques en §6 |
| Machine allumée pendant le match | Deux PC de joueurs | Le PC hôte doit rester allumé (SPOF assumé entre amis) |

Ce que ça coûte en échange : deux processus serveur à opérer, la fragilité connue des mods en multi B42, et deux cas nouveaux — l'attribution des kills côté serveur et la pause.

---

## 2. Topologie

```
        PC hôte (Ryzen 7 7700 / 31 Go / 1 Gb)                    PC joueur 2
┌────────────────────────────────────────────────────┐      ┌──────────────────┐
│  Serveur A  (servername=duelA, Port=17261)         │      │  Client PZ       │
│   monde A ── mod duel ── duelA_status.txt          │      │  + duelcore      │
│                                   duelA_out.txt ◄──┼──┐   └────────┬─────────┘
│  Serveur B  (servername=duelB, Port=17271)         │  │            │
│   monde B ── mod duel ── duelB_status.txt          │  │            │
│                                   duelB_out.txt ◄──┼──┤            │
│                                                    │  │            │
│  Arbitre (Python, localhost)                       │  │            │
│   • tail out_A/out_B, écrit in_A/in_B              │  │            │
│   • horloge de match, score, règles, caps, logs    │  │            │
│   • RCON localhost (save, quit, createhorde…)      │  │            │
└────────────────────────────────────────────────────┘  │            │
        ▲ Client PZ de l'hôte ───────────────────────────┘            │
        └───────────────────── UDP 17261/17262, 17271/17272 ──────────┘
```

- Les deux serveurs tournent sur le même PC, dossiers de save distincts (`-servername`), ports distincts.
- L'arbitre est le seul à parler aux deux mondes : il applique les règles (1 kill → 2 zombies, caps, combos), tient le score et l'horloge, et journalise le match.
- Le trafic entre les deux serveurs ne sort jamais de la machine : seuls les deux clients se connectent de l'extérieur.

### Variante sans arbitre (à garder en tête)

Les deux mods serveur peuvent s'échanger directement par fichiers dans un dossier partagé (mod A écrit `in_B.txt`, mod B le lit). C'est le MVP le plus court possible (~2 jours de moins), mais on perd les logs, le score central, l'horloge et la possibilité de déplacer le match sur un VPS plus tard. Recommandation : garder l'arbitre, il coûte ~4 jours et il est le futur tableau de bord du match.

---

## 3. Configuration concrète des deux serveurs

Fichiers `~/Zomboid/Server/duelA.ini` et `duelB.ini` (créés par `-servername`), avec des valeurs **identiques** sauf ports et nom :

```
# duelA.ini                    # duelB.ini
PublicName=Duel A              PublicName=Duel B
Port=17261                     Port=17271
RCONPort=27015                 RCONPort=27016
RCONPassword=<fort, différent> RCONPassword=<fort, différent>
PauseEmpty=true                PauseEmpty=true
UPnP=false                     UPnP=false
Mods=duelcore                  Mods=duelcore
WorkshopItems=                 WorkshopItems=
```

`SandboxVars` (le point critique pour l'équité) — mêmes valeurs des deux côtés, à commencer par :

- `DayLength` (4 par défaut dans Apocalypse = 1 jour de jeu par 1 h 30 réelles)
- `StartYear`, `StartMonth`, `StartDay`, `StartTime` (fixent la date et l'heure de départ, donc l'horloge)
- population, rareté du loot, véhicules, électricité/eau, difficulté des zombies

À savoir : ces options sont des **préréglages numérotés** (`DayLength = 4`), pas des valeurs libres. Toute divergence crée une asymétrie invisible mais réelle.

Démarrage (Linux, serveur dédié SteamCMD app 380870) :

```
./start-server.sh -servername duelA -port 17261
./start-server.sh -servername duelB -port 17271
```

Les deux serveurs sont préparés avant le lobby jouable. Ils restent vides avec `PauseEmpty=true`
pendant l'attente du go des clients pris en charge. Leurs premières connexions peuvent être décalées ;
lancer les serveurs ensemble ne garantit pas des horloges actives identiques. Voir §5 pour la dérive.

Réseau : 4 ports UDP à ouvrir/rediriger (17261/17262 et 17271/17272). Derrière un CGNAT, il faut un VPS ou un tunnel ; prévoir ce cas dès la doc.

---

## 4. Ce que voit et fait le mod serveur

### Observation (côté serveur, autorité)

| Fait de jeu | Source | Remarque |
|---|---|---|
| Kill | `OnZombieDead` + `IsoZombie:getAttackedBy()` (javadoc 42.x) | `OnZombieDead` ne fournit que le zombie : il faut lire le dernier attaquant. `OnHitZombie` fournit `attacker` → tenir une petite table « zombie → dernier attaquant » et la purger |
| Dégâts / blessure du joueur | `OnPlayerGetDamage`, `OnPlayerDeath` | Marque la fin de combo, et la fin de match |
| Tirs / bruit | `OnWeaponHitCharacter`, événements d'arme à feu | Alimente les events « bruit » chez l'adversaire |
| Position / zone | `getPlayer():getX()/getY()/getZ()` | Pour placer les spawns à distance sûre |
| Horloge | `getGameTime():getWorldAgeHours()` | Écrite dans le fichier de statut toutes les 10-30 s |
| État de connexion | `OnPlayerConnect/Disconnect` | Politique de pause/abandon |

Le mod écrit des lignes compactes dans `duelX_out.txt` (une par événement, bufferisées et vidées toutes les ~1 s), et relit `duelX_in.txt` à la même cadence. Aucun réseau en Lua : c'est l'arbitre qui fait le transport.

### Injection (côté serveur, autorité)

- `addZombiesInOutfit(x, y, z, n, outfit, chance)` et `addZombiesInOutfitArea(x1,y1,x2,y2,z,n,outfit)` — utilisés par le tuto vanilla, donc stables ; spawn serveur-autoritaire confirmé par Zombie Spawn Manager en B42 (à re-tester en 42.20.4 pendant le spike).
- Effets « gratuits » côté serveur : météo (`startrain`/`stoprain`), bruit (`gunshot`, `alarm`), hélico (`chopper`), objets (`additem`, ou spawn au sol), accélération du danger (`createhorde`).
- Limite B42 documentée par Zombie Spawn Manager : plus de setters publics fiables par zombie pour sight/hearing/memory/strength. Donc « sprinter » oui (walk type public), « zombie plus fort/plus voyant » non sans contrôleur runtime.

### Ce que le mod serveur ne peut pas faire

- Pas de pause : le serveur ne se met pas en pause parce qu'un joueur ouvre un menu.
- Pas de `setGameSpeed` : la vitesse est une notion de solo.
- Pas de réseau : tout passe par l'arbitre.

---

## 5. Horloge : ce qui est garanti, ce qui dérive

Les deux camps partagent date/heure de départ configurée et `DayLength`. Avec `PauseEmpty=true`, un
monde se met en pause à vide et tourne dès sa première connexion. Décalage d'arrivée, déconnexions,
redémarrages et charge de l'hôte peuvent décaler leurs horloges ; le go commun ne synchronise pas
les horloges et n'empêche pas les blessures.

L'arbitre ouvre le repère de dérive à `running`, suspend le camp affecté lors d'une déconnexion ou
d'un redémarrage et repose le repère au retour. Il ne dépend d'aucune commande de maintien/libération
et ne restaure ni l'heure du monde ni la santé. Le minuteur du match et les horloges des deux mondes
sont distincts. Les propositions historiques ci-dessous de setters d'horloge ou de retour à une
sauvegarde ne promettent pas ces comportements dans la reprise actuelle.

---

## 6. Pause, reprise, abandon

En multi il n'y a pas de pause. Trois mécanismes, à choisir :

- **(a) Pas de pause du tout** — le monde tourne, un joueur qui s'absente laisse son survivant exposé. Simple, brutal, cohérent avec un duel. Recommandé pour la v1.
- **(b) Pause = arrêt propre des deux serveurs** — l'arbitre envoie `save` puis `quit` aux deux (RCON), et relance les deux processus à la reprise. Les mondes reprennent exactement là où ils étaient, l'horloge aussi. Coût : 30-60 s de reprise, et la re-init des mods doit être idempotente.
- **(c) Timeout/(dé)connexion** — un joueur qui tombe : gel du match (pas des serveurs) avec grâce de 2-5 min, puis abandon = défaite, ou match suspendu si mode amical.

Recommandation : (a) + (c) en v1, (b) en option de confort. Jamais (b) sans test de reprise de save sous mod.

---

## 7. Séquence d'un événement, de bout en bout

```
t+0.0   joueur A tue un zombie
t+0.1   mod A : OnZombieDead + getAttackedBy → buffer "kill 7421 1"
t+1.0   mod A vide le buffer dans duelA_out.txt
t+1.1   arbitre lit la ligne, incrémente le compteur de A,
        applique la règle (1 kill → 2 zombies), vérifie caps/cooldowns
t+1.2   arbitre écrit dans duelB_in.txt : "spawn 2 near_player safe=40"
t+1.3   mod B (poll 0,5-1 s) lit, calcule une position à 40 cases,
        addZombiesInOutfit(x,y,z,2,nil,nil) + préavis sonore/HUD
t+2.2   les deux zombies existent côté serveur B
```

Latence réaliste 1-3 s. Le « garbage par lots » (accumuler 10-15 s puis envoyer un paquet) reste préférable pour la lisibilité et pour les perfs — le pipeline ci-dessus ne change pas, seule la cadence d'envoi change.

---

## 8. Budget révisé

| Poste | Jours |
|---|---|
| Spikes go/no-go (voir §9) | 2-3 |
| Industrialisation des 2 serveurs (ini, sandbox, ports, script de lancement, reprise) | 2-3 |
| Mod serveur `duelcore` (capture, attribution, injection, statut, HUD data) | 6-8 |
| Mod client `duelhud` (score, horloge, alerte, écran de fin) | 3-4 |
| Arbitre Python (protocole, horloge, règles, caps, logs, match states) | 4-6 |
| Équilibrage (table de conversion, combos, anti-neige-boule, victoire) | 4-8 |
| Doc + page Workshop + messages d'erreur | 2-3 |
| QA (crash, reload, déconnexion, patch B42, 2 instances) | 4-8 |
| **Total** | **27-43 j** |

Le total reste proche de l'archi A, mais la partie la plus risquée (gating temporel, agent chez chaque joueur) disparaît, et l'installation devient « souscrire au mod, se connecter ». L'incertitude restante est concentrée sur **la stabilité des mods en multi B42** et sur l'équilibrage.

---

## 9. Spike go/no-go révisé (2-3 jours)

Le risque n'est plus l'horloge, c'est le multi.

1. **J1 — Mod serveur en MP.** Un mod Lua serveur sur 42.20.4 : compte les kills avec `OnZombieDead` + `getAttackedBy()`, écrit dans un fichier. Critère : 100 kills, attribution correcte à 100 %, aucun lag perceptible, fichier lisible par un processus externe.
2. **J2 — Spawn serveur.** `addZombiesInOutfit` à 40 cases d'un joueur, déclenché par un fichier externe. Critère : 20 spawns, aucun crash, aucun zombie dans le dos, FPS stable, zombies visibles côté client.
3. **J3 — Deux serveurs + horloge.** Les deux serveurs sur la même machine, même SandboxVars, 30 minutes à deux joueurs connectés. Critère : dérive d'horloge mesurée < 10 s de jeu, et test de correction `setTimeOfDay` sur +2 min pour voir si c'est propre.

Si J1 ou J2 échoue → on retombe sur l'archi A (solo + IPC) ou C (Java). Si J3 échoue seulement sur la correction, on garde B avec « drift accepté + match invalide au-delà du seuil ».

---

## 10. Risques propres à cette architecture

| Risque | Parade |
|---|---|
| Mods multi B42 instables (chargement Workshop, reload Lua qui coupe la session — rapports sur 42.20) | Versionner les mods, pas de `reloadlua` en match, redémarrage propre, tester chaque point release |
| Hôte = administrateur des deux mondes → tentation de triche | Compte admin dédié détenu par l'arbitre (mot de passe RCON non communiqué), joueur hôte sans droits admin ; sinon assumer « entre amis » |
| PC hôte éteint/veille = match perdu | Politique de sauvegarde toutes les 5 min + reprise ; doc claire ; VPS plus tard |
| 4 ports UDP, CGNAT | Doc port forwarding + option tunnel/VPS |
| Date/heure de départ non identiques (création des mondes à des moments différents) | Créer les deux mondes dans la même session d'installation, vérifier `worldAgeHours` identique avant le premier match |
| Dérive après redémarrage d'un seul serveur | L'arbitre refuse de démarrer un match si les deux horloges diffèrent de plus de X ; sinon correction ou monde rejoué |
| Spawn injuste (dos, pièce, sommeil, conduite) | Préavis, distance minimale, liste noire de contextes, cap par minute |

---

## 11. Décisions restantes

1. **Pause** — (a) aucune, le monde tourne *(reco)* · (b) arrêt/relance des deux serveurs · (c) gel du match côté arbitre seulement.
2. **Hôte** — (a) PC du joueur 1, admin détenu par l'arbitre *(reco)* · (b) VPS loué · (c) les deux, configurable.
3. **Transport arbitre ↔ mods** — (a) fichiers + RCON *(reco)* · (b) agent Java serveur (pzJBridge-like) dès le départ.
4. **Granularité des events** — (a) lots de 10-15 s *(reco)* · (b) temps réel event par event.
5. **Correction d'horloge** — (a) aucune, invalidation au-delà de ±60 s *(reco v1)* · (b) `setTimeOfDay` automatique si le spike le valide.

---

## 12. Décisions tranchées (04/11/2026) et conséquences « parties courtes »

| # | Décision | Retenu |
|---|---|---|
| 1 | Pause | **1a** — aucune pause ; matchs courts, le monde tourne |
| 2 | Hôte | **2a** — PC d'un joueur pour le POC ; serveur séparé prévu dans l'archi finale |
| 3 | Transport arbitre ↔ mods | **3a** — fichiers + RCON localhost |
| 4 | Granularité | **4a** au MVP (lots de 10-15 s) ; **4b** (temps réel) à terme |
| 5 | Dérive d'horloge | **5a** — aucune correction, invalidation au-delà de ±60 s |

### 12.1 Le format court change trois réglages, pas l'architecture

`DayLength` est un préréglage numéroté (vérifié dans `media/lua/shared/Translate/EN/Sandbox.json`) :

| Valeur | 1 jour de jeu |
|---|---|
| 1 | 15 min réelles |
| 2 | 30 min |
| 3 | 1 h |
| 4 (défaut Apocalypse) | 1 h 30 |
| 5 / 6 / 7 | 2 h / 3 h / 4 h |

Conséquence : un match de **20-30 min = 1 à 2 jours de jeu** avec `DayLength=1 ou 2`. La horloge de match devient un simple minuteur réel affiché au HUD, et la dérive temporelle sur 30 min sera de l'ordre de la seconde : la règle 5a ne se déclenchera pratiquement jamais. Le moniteur d'horloge reste utile comme diagnostic, pas comme mécanisme de jeu.

### 12.2 Ce qu'il faut trancher avec des matchs courts

1. **Monde, pas arène.** Les joueurs ne se croisent jamais : il n'y a ni contact ni PvP. Le monde doit seulement être survivable et **générateur d'actions** (zombies, loot, matériaux) ; la carte est un réglage de densité d'opportunités, pas de rencontre. Voir `03-mecanismes-et-telemetrie.md`.
2. **Reset entre matchs.** Deux mondes persistants se dégradent (loot consommé, zombies tués, bâtiments défoncés). Pour enchaîner les duels, il faut un **snapshot des deux dossiers de save pris à la création**, restauré serveurs arrêtés entre deux matchs (~1-2 min). C'est un poste de travail réel (+2-3 j) et une étape d'exploitation, pas un détail.
3. **Fin de match.** Avec 1a (aucune pause) et format court : minuteur + score, et **mort = défaite immédiate** (mort subite). Le minuteur doit être visible des deux côtés et identique (il vit dans l'arbitre, pas dans le jeu).
4. **Déconnexion.** 1a implique qu'un joueur qui tombe ne peut pas geler le match : grâce de 2 min puis forfait, match sauvegardé et résultat enregistré. À écrire noir sur blanc dans les règles affichées.
5. **4b plus tard.** Le protocole doit être transport-agnostique : lignes d'événements horodatées, idempotentes, avec numéro de séquence. Passer de « lot 10-15 s » à « event par event » devient alors un changement de cadence + un agent Java côté serveur, sans toucher aux règles.
6. **2a → serveur séparé.** L'arbitre et les mods ne doivent connaître que `localhost`. Le jour où les serveurs partent sur un VPS, seuls les chemins de fichiers et les ports changent.

### 12.3 Budget ajusté

Ajouter 2-3 j pour le snapshot/reset des mondes, retirer ~1 j de surveillance d'horloge devenue cosmétique : **total 28-45 j** pour le MVP, hors map dédiée et hors mode temps réel.
