# PZ Duel

*Français — [English version](README.md)*

> ⚠️ **Prototype de concept — aucune manche phase-4 à deux joueurs n'a encore été validée.**
> Les serveurs, le mod et le contrat ont été testés sur le vrai jeu sous Linux. Le parcours phase-4
> complet à deux joueurs et le jeu sur un vrai bureau Windows restent à vérifier.
> Aucune nouvelle preuve de duel réel n'est revendiquée pour la phase-5.

Deux parties solo de Project Zomboid sont reliées par un arbitre local. **Les règles du duel
déterminent ce que vos actions déclenchent chez l’adversaire.** Avec le preset Pression, trois
constructions en deux minutes suivies d’une élimination dans les 30 secondes envoient une horde.

L'idée est celle d'un duel à la Tetris, transposée à la survie : le monde de chacun est un terrain
de jeu séparé, et la seule chose qui circule est la conséquence de ce qu'on y fait.

## D'où vient l'idée

Le concept — deux parties de Project Zomboid reliées pour que les actions de l'un deviennent des
menaces chez l'autre — a été décrit par **Harumate**, streameur français sur Project Zomboid, sur sa
chaîne : [twitch.tv/harumate](https://www.twitch.tv/harumate). Ce dépôt est une implémentation
indépendante de cette idée, sans lien avec lui ; l'idée, elle, est la sienne.

## Comment ça marche

```
        ┌──────────────┐                      ┌──────────────┐
        │  Serveur PZ  │  out (JSONL)         │  Serveur PZ  │
        │      A       │ ─────────┐   ┌────── │      B       │
        │  monde A     │          │   │       │  monde B     │
        └──────────────┘          ▼   ▼       └──────────────┘
                              ┌──────────────┐
                              │   Arbitre    │  table de relations
                              │   (Python)   │  horloge, score, journal
                              └──────────────┘
```

- Le mod `duelcore` tourne sur chaque serveur, capture ce qui s'y passe et **publie** des atomes
  (`zombie_kill`, `damage_taken`, `build`, `player_death`…).
- L'arbitre lit ces atomes, applique une **table de relations** configurable, et écrit des commandes
  dans le monde adverse (`spawn_pop`, `hurt_supply`, `weather_rain`…).
- Aucune connexion entre les deux joueurs, aucun monde miroir : deux sauvegardes séparées, donc du
  loot et des véhicules différents. L'équité est dans les règles et les conditions de départ, pas
  dans l'identité des mondes.

## Pour les streamers

[Guide de démarrage en une page](docs/demarrage.fr.md) · [Bêta Windows v0.1.0-beta.5](https://github.com/chpomob/pz-duel/releases/tag/v0.1.0-beta.5)

Préparez le duel hors antenne. Activez **Streamer mode** et vérifiez le voyant vert avant de
capturer cette page. La vue remplace les pseudos par A et B et masque les accès, QR codes, chemins,
logs et erreurs détaillées. L’hôte garde les commandes de départ. En mode arbitre, chaque
joueur a son bouton de copie. Les liens et codes copiés restent secrets dans le presse-papiers.
Envoyez-les séparément par des canaux privés. Pour retrouver les réglages, coupez la capture
puis confirmez la désactivation. Le navigateur mémorise le choix pour cette adresse locale si son
stockage est disponible. Vérifiez le voyant à chaque ouverture.

La protection concerne le rendu de la page. Les menus du jeu, le lanceur, les notifications,
les outils de développement et les autres fenêtres restent à votre charge.

**Export diagnostics** télécharge `pz-duel-diagnostics.json` dans les deux modes. Le fichier résume
la dernière situation connue, les étapes de démarrage, les statuts des serveurs, les sondes et le
score. Le champ `recent_state` vaut `false` si le dernier relevé du service manque ou date d’au moins
dix secondes. Les noms, adresses, mots de passe, invitations, chemins, messages libres et journaux
bruts sont exclus. Le bouton n’envoie rien. Relisez le fichier avant de le partager.

## Démarrage sous Windows

> ⚠️ La CI vérifie le binaire Windows. Une manche complète à deux joueurs sur cette version
> reste à valider sur de vrais postes Windows. Voir les [limites connues de la phase 2](docs/campaigns/phase2/limites-connues.fr.md).

Aucun terminal n'est nécessaire. Les deux joueurs ont besoin de Project Zomboid **42.23.0 ou plus récent**
sur Steam, sous Windows. Utilisez la même version du jeu sur les deux postes.

**Pour passer à la bêta 5**, fermez le jeu et l’ancien PZ Duel. Ouvrez la bêta 5, cliquez sur
**Install mod** dans **Setup** si le bouton apparaît, puis envoyez une nouvelle invitation.
La mise à jour de DuelCore est nécessaire pour les armes de départ et les kills en véhicule.

L'hôte fait tourner les deux serveurs et a besoin d'environ 6 Go de RAM disponible. Rien d'autre à
installer : PZ Duel lance les deux serveurs avec le JRE que le jeu embarque (`jre64\bin\java.exe`) et se
sert de `StartServer64.bat` quand ce script existe.

### Hôte

1. **Téléchargez** `pz-duel.exe` depuis la [page des releases](https://github.com/chpomob/pz-duel/releases).
   Il n'y a rien à installer.
2. **Double-cliquez dessus.** Le fichier n'est pas signé : **SmartScreen** peut afficher « Windows a
   protégé votre ordinateur ». Cliquez sur **Informations complémentaires**, puis sur **Exécuter quand
   même**.
3. **Vérifiez la carte Setup** de la page qui s'ouvre. Pour toute ligne marquée ✕, utilisez le bouton
   proposé : `Install mod`, `Choose folder` ou `Check again`.
4. **Lancez un duel** : `Configurer un duel`, choisissez un preset, ajustez les réglages si vous le
   voulez (voir [Réglages avant le départ](#réglages-avant-le-départ)), puis `Launch duel`.
5. **Répondez à l'invite du pare-feu Windows.** Windows peut demander si PZ Duel ou le serveur du jeu a
   le droit d'utiliser le réseau : cliquez sur **Autoriser l'accès**. PZ Duel ne peut pas le faire à
   votre place. Si vous avez refermé l'invite, votre invité n'entrera pas : ouvrez *Sécurité Windows*,
   *Pare-feu et protection du réseau*, *Autoriser une application via le pare-feu*.
6. **Invitez votre adversaire** depuis le lobby : `Copy link`, ou `Save launcher` pour obtenir
   `pz-duel-join.bat`. Par défaut, le lanceur ne demande rien : votre invité le lance, il prépare le
   mod, attend le go commun, puis installe le mod et ouvre le jeu sur le duel. **Ce fichier contient le mot de passe du serveur** : envoyez-le
   par un canal privé, et supprimez-le après la partie. Rien ne le vérifie non plus : voir
   [Le code du lanceur](#le-code-du-lanceur-en-option-éteint-par-défaut) pour ce que cela laisse sans
   protection.
   Si vous avez coché *Check the launcher code (paranoid)* (vérifier le code du lanceur) avant de lancer, le lobby affiche
   aussi un **code de vérification** : **lisez-le à voix haute** à
   votre invité, **séparément du lien**, jamais dans le même message que le lien ou le fichier. C'est la
   seule protection contre un fichier remplacé en route. Le lobby montre alors deux secrets différents,
   chacun dans son bloc : le **code du lanceur** (le début du SHA-256 du `.bat`), que l'invité tape
   quand son lanceur le lui demande, et le **mot de passe du serveur**, seulement pour un invité qui
   saisit l'adresse à la main dans Project Zomboid. **Le code du lanceur n'est pas le mot de passe du
   serveur** ; le lobby le dit en anglais : « The launcher code is not the server password ». Tapé
   dans le lanceur, le mot de passe est refusé (`This is not the code of this file`).
   La carte du lobby se lit de haut en bas dans l'ordre où l'on s'en sert : **un seul bouton
   principal** (ce que vous faites maintenant), puis, option cochée, le **code du lanceur** en gros (ce que vous
   dictez — un clic le copie), puis le lien avec `Copy link` et `Save launcher` (ce que vous envoyez).
   Le QR est replié derrière *Show the QR code (phone)* : il ne sert qu'à un téléphone. Le jeton
   d'invitation n'est plus affiché.
   Cliquez sur `Ready` pour enregistrer votre préparation et attendre le go commun ; le
   [parcours de préparation et de reprise](#préparation-go-et-reprise-phase-5) ci-dessous vaut pour les deux joueurs.
7. **Partez par `Quit`** dans la page. Si vous fermez simplement l'onglet du navigateur, PZ Duel se
   ferme seul quand plus personne ne l'a regardé depuis `idle_quit_s` (120 s par défaut, réglé dans
   `service/runtime.json` ; `0` le désactive) : fermer l'onglet suffit à déclencher ce compte à
   rebours. Cela n'arrive **jamais** pendant un lancement ou un duel — des vérifications
   (`preflight`) à la fin du lobby, puis décompte et match — même sans aucun onglet ouvert : le premier
   duel réel a été coupé en `preflight` faute d'onglet. Il ne tire qu'au repos, après un duel ou sur
   un écran d'erreur ; le compte repart en entier à la fin d'un duel ou d'un lancement. Une page ouverte garde PZ Duel en
   marche, même en arrière-plan, sauf si le navigateur met l'onglet en veille : alors, dans les
   30 dernières secondes, la page prévient que PZ Duel va se fermer faute de spectateur, et un clic
   n'importe où dans la page suffit à rester. La fermeture est celle de `Quit` : serveurs arrêtés
   et, si des ports ont été ouverts, redirections retirées de la box.

Si `Launch duel` finit sur une erreur, utilisez `Try again`. Si l'écran vous le demande, quittez et
rouvrez PZ Duel.

**Où sont les fichiers.** `pz-duel.exe` est un fichier unique : à chaque lancement, il déballe ce
qu'il transporte, mod compris, dans un dossier temporaire `%LOCALAPPDATA%\Temp\_MEI…\`, effacé à une
sortie normale (un arrêt forcé peut l'y laisser). Cette copie n'est pas le mod qu'utilise le jeu.
`Install mod` la copie dans `%USERPROFILE%\Zomboid\mods\duelcore` : c'est le mod installé, le dossier
que le jeu charge. `%LOCALAPPDATA%\PZDuel` ne contient que le journal de PZ Duel (`pz-duel.log`), le
dossier `matches` et le verrou d'instance unique (avec le port où il écoute).

### Invité

1. **Récupérez le `.bat`** sur le PC Windows qui a le jeu : ouvrez-y le lien de l'hôte, ou enregistrez
   le fichier qu'il vous a envoyé. Le lien ne marche que pendant que l'hôte est dans le lobby. Scanner
   le QR avec un téléphone met le fichier sur le téléphone, où il ne sert à rien.
2. **Si l'hôte vous a annoncé un code du lanceur, vérifiez le fichier avant de l'ouvrir.** Le code
   est une option, éteinte par défaut : sans lui il n'y a rien à comparer, rien ne prouve que le
   fichier est celui que l'hôte a fabriqué, et vous passez à l'étape 3. Avec lui, demandez à l'hôte
   le code de vérification qu'il lit à voix haute. Dans le dossier qui contient le fichier, faites un clic droit sur un espace vide,
   choisissez **Ouvrir dans le Terminal** (sous Windows 10, maintenez Maj pendant le clic droit pour
   obtenir une fenêtre du même genre), et tapez `certutil -hashfile pz-duel-join.bat SHA256`.
   **N'ouvrez pas le fichier si le résultat ne commence pas par ce code** : il a été remplacé en route.
   Supprimez-le et demandez-en un nouveau à l'hôte.
3. **Seulement ensuite, double-cliquez sur `pz-duel-join.bat`.** **SmartScreen** peut aussi prévenir
   ici : **Informations complémentaires**, puis **Exécuter quand même**. Ne le faites que pour un
   fichier reçu d'une personne de confiance. Par défaut, il ne demande rien. Si l'hôte a annoncé un
   code, il redemande le code : tapez-le, puis Entrée ; dans ce cas, un lanceur qui ne le demande pas
   a été remplacé.
4. Il trouve le jeu, valide le mod dans un dossier temporaire, enregistre la préparation et affiche
   l'attente de l'hôte hors des mondes. Après go, il installe le mod, lance le jeu connecté à l’hôte
   et attend quelques secondes pour vérifier que le jeu tourne toujours. S'il ne trouve pas le jeu, il demande le dossier. En cas d'échec, ou si le jeu
   se ferme aussitôt, votre mod existant est remis tel quel et la fenêtre reste ouverte le temps de
   lire pourquoi : 30 secondes par défaut, jusqu'à l'appui sur une touche quand le code est allumé.
   En cas de succès, le mod `duelcore` qu'il a remplacé n'est pas supprimé : il est gardé dans
   `Zomboid\duelcore.previous`, dans votre dossier utilisateur, et la fenêtre dit comment y revenir.
   Après une interruption, vérifiez aussi le chemin `Zomboid/.duelcore-<id>/previous` indiqué
   par le lanceur. Fermez le jeu avant de restaurer cette copie dans `Zomboid/mods/duelcore`.
5. **Supprimez `pz-duel-join.bat` après la partie** : il contient le mot de passe du serveur.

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

### Le code du lanceur (en option, éteint par défaut)

Le code du lanceur est le début du SHA-256 du `.bat`, lu à voix haute par l'hôte et comparé par
l'invité. Il est **éteint par défaut** : pour un duel d'un soir entre deux personnes qui se parlent,
dicter seize caractères hexadécimaux coûte plus que ne vaut le mot de passe d'un serveur qui ne vit
qu'une partie.

- **Pour l'allumer :** cochez *Check the launcher code (paranoid)* sur l'écran de lancement, à
  côté de *Who plays*. Par l'API : `"launcher_check": true` dans le corps de
  `POST /api/action {"action":"start", …}` (`false` s'il est absent). `/api/state` dit ce qui a été
  retenu sous `config.launcher_check`, et une revanche le garde.
- **Ce qu'il protège, allumé :** un fichier **remplacé** en route (le lien est en `http://`). Seule la
  comparaison par `certutil`, faite *avant* d'ouvrir le fichier, arrête un attaquant ; la question
  que pose le lanceur est dans le fichier, et un fichier remplacé n'a qu'à l'omettre.
- **Ce qu'il ne protège jamais, allumé ou éteint :** un lien ou un fichier **intercepté**. Qui
  l'obtient tient l'adresse et le mot de passe du serveur : il peut lancer le jeu et se connecter à la
  place de l'invité. Le code n'y change rien ; seul un canal privé le fait.
- **Ce qui est perdu quand il est éteint :** tout ce qui précède. Rien ne compare le fichier à celui
  que l'hôte a fabriqué. **Un fichier remplacé s'exécute**, sur le PC de l'invité, avec ses droits, et
  rien dans le lobby ni dans le lanceur ne le dira. Le lobby n'affiche aucun code : seulement le lien,
  `Copy link`, `Save launcher`, le mot de passe serveur pour un ajout manuel, et une phrase, en anglais : ce
  fichier contient le mot de passe du serveur, envoyez-le par un canal privé et supprimez-le après la
  partie.

### Ce que le joueur voit en jeu

> ⚠️ **Pas encore constaté en jeu.** Le texte flottant est testé sur le vrai Lua du mod, hors du
> jeu, contre les signatures lues dans le jar du jeu. Personne n'a encore vérifié à l'écran qu'il
> s'affiche, qu'il se lit d'un coup d'œil, ni qu'il ne masque pas l'action. L'ancien canal,
> `servermsg`, a été vérifié en session réelle (15/11) : la commande répond `Message sent.` et
> **rien n'apparaît à l'écran du joueur**.

Pendant un duel, personne ne regarde la page, et l'invité ne la voit jamais. PZ Duel dit donc
l'essentiel dans la partie de chaque joueur, en **texte flottant au-dessus du personnage** — celui
des gains d'expérience. Il se voit en plein jeu, sans ouvrir le chat. Chaque serveur n'a qu'un
joueur : ce qu'on lui dit n'est lu que par lui.

- **En attendant l'adversaire** : « PZ Duel : attente de ton adversaire. Ton monde continue de
  tourner. », redit toutes les 45 s.
- **Au départ** : l'adversaire, la durée, et la règle de base quand elle est simple (« Duel contre
  naylo : 25 min. 1 kill = 10 zombies chez lui. »).
- **Quand on t'envoie des zombies** : « naylo t'envoie 30 zombies ! Toi 12 - 9. Reste 18 min ».
  Les envois se cumulent : au plus une annonce toutes les 10 s par joueur, qui part au moment où
  la commande part, donc avant le préavis des pops.
- **Une caisse de soin** larguée près de toi, et **le temps restant** à 10, 5 et 1 minute.
- **À la fin** : gagné, perdu, égalité ou match annulé, avec la raison (« naylo est mort ») et le
  score. Si une annonce a été affichée pendant le duel, les serveurs attendent 8 s avant de se
  fermer, le temps de lire ; `Quit` ou `Annuler` coupent cette attente.

Chaque nature d'annonce a sa couleur (attente, départ, zombies reçus, caisse, repère de temps,
fin). Un texte fait **80 caractères au plus**, sans accent : un texte flottant se lit en une
seconde et demie, et rien ne garantit l'encodage d'un accent jusqu'à l'écran. Un pseudo long est
coupé à 16 caractères. Le détail reste sur la page et dans le journal du match.

**Le chemin d'une annonce.** Le service décide de chaque annonce et écrit une commande `announce`
dans la file de commandes du match ; le mod la relaie au jeu du joueur ; la partie client du mod
(`media/lua/client/DuelHud.lua`) l'affiche et répond. Ce fichier client ne fait rien tant qu'un tel
message n'est pas arrivé : hors duel, le mod reste inerte.

**Si le jeu ne sait pas l'afficher.** Quand le mod ne déclare pas la capacité `hud`, ou quand le
jeu du joueur répond qu'il n'a pas de fonction de texte flottant (`no_hud_api`), les annonces de
ce camp repassent par le message serveur du jeu (`servermsg`, par RCON). **Il n'écrit que dans le
chat, que personne ne lit pendant un duel** : le lobby le dit en rouge, avec la raison, et les
logs de la page en gardent la ligne. Une annonce dans le chat vaut mieux que rien, à condition de
ne pas prétendre qu'elle est visible.

Une annonce qui n'arrive pas (serveur occupé, client muet, RCON muet) est perdue sans
conséquence : elle ne touche ni au score, ni au journal, ni au rejeu.

Réglages, dans `service/runtime.json`, clé `announce` : `enabled` (`false` coupe tout), `lang`
(`fr` ou `en`), `wave_gap_s` (10), `waiting_repeat_s` (45, `0` : une seule fois), `end_notice_s`
(8, `0` : pas d'attente). Une valeur invalide coupe les annonces et le dit dans les logs de la
page ; elle ne refuse jamais un duel.

### Deux invités (mode arbitre)

Le PC qui lance PZ Duel n'est pas obligé de jouer. Dans `Configurer un duel`, **Who plays** propose
`Me and a guest` (le défaut, tout ce qui précède) ou `Two guests: this computer only hosts and
referees`. Le choix part dans la demande de lancement (`"mode": "host"` ou `"referee"`) et se relit
dans `/api/state` sous `config.mode` (le `mode` de premier niveau dit déjà simulé ou réel). La
revanche le garde.

En mode arbitre :

- le lobby montre **deux invitations complètes**, *Player A* et *Player B*, chacune avec son lien, son
  `Save launcher` (`GET /api/invite/launcher?side=A` ou `?side=B` ; sans `side`, B), son mot de passe
  serveur et, quand [le code du lanceur](#le-code-du-lanceur-en-option-éteint-par-défaut) est allumé,
  son code de lanceur. Envoyez chacune à son joueur, et lisez chaque code à voix haute à son seul
  joueur ;
- **pas de bouton de jeu** : personne ne joue sur cette machine, et `open_game` répond
  `refused, reason: no_local_player` ;
- `Open ports` ouvre **six** redirections, trois par camp, toutes décrites `PZ Duel` : celles de B
  comme avant (49271 et 49272 UDP, 49280 TCP par défaut) et celles de A, dix plus bas (49261 et
  49262 UDP, 49270 TCP), vers les ports de jeu de A et son propre écouteur de partage
  (`share_port` + 1, 17281 par défaut). Un échec sur A s'affiche sur sa propre ligne et laisse les
  redirections de B en place ;
- **le mot de passe serveur du camp A part dans l'invitation de A.** En mode hôte, c'est l'accès de
  l'hôte, qui ne sort jamais de la machine ; en mode arbitre, c'est l'accès d'un joueur, comme
  celui de B ;
- le monde du premier invité connecté continue de tourner pendant qu'il attend l'autre : il peut
  bouger et reste exposé aux dangers du jeu. Le décompte attend les deux joueurs et la fin des
  vérifications de départ.

### Jouer par Internet

Sur le même réseau local, il n'y a rien de plus à faire. Sinon, l'hôte redirige ces ports de sa box
vers son PC :

- les ports **17271** et **17272** en **UDP**, pour jouer ;
- le port de partage **17280** en **TCP**, pour le téléchargement et la coordination du départ.
  Le lanceur interroge le service même si vous transmettez le `.bat` par message.

Saisissez ensuite votre adresse publique dans le lobby, sous *Public address*, et cliquez sur
`Use this address` avant d'envoyer quoi que ce soit. PZ Duel ne peut pas tester cette adresse et ne
fournit aucun relais.

#### Ouvrir les ports depuis le lobby (UPnP)

Si votre box gère l'UPnP, le lobby d'un duel réel peut ouvrir ces ports pour vous. Il ne le fait
jamais de lui-même : seulement quand l'hôte clique sur le bouton placé sous *Public address*. Avant le
clic, le bouton nomme ce qu'il va ouvrir et pour combien de temps, par exemple
`Open ports 17271/UDP, 17272/UDP, 17280/TCP for 2 h`. Il demande exactement trois redirections et rien
d'autre : 17271 et 17272 en UDP, pour jouer, et le port de partage 17280 en TCP, pour le lien. Ni plage
de ports, ni DMZ, ni autre port.

- **Le bail et son expiration.** Chaque redirection est ouverte pour un bail borné (2 h par défaut,
  jamais plus). Après une ouverture réussie, le lobby affiche `Ports … are open until` suivi de l'heure
  d'expiration. Un duel dure au plus une heure : si vous êtes resté longtemps au lobby depuis le clic,
  cliquez de nouveau avant de lancer. De même à une revanche : le lobby suivant n'ouvre rien tout seul.
  Un nouveau clic sur la même box repose ses trois redirections, il n'en ajoute pas. Si, entre deux
  clics, votre PC a changé de réseau et donc de box, le second clic ouvre aussi trois redirections
  sur cette box-là : celles de la première ne sont pas remplacées, elles y restent jusqu'à ce que
  PZ Duel se ferme proprement et les retire, ou jusqu'au terme de leur bail.
- **Pas de renouvellement automatique.** PZ Duel ne prolonge jamais le bail sans vous. À son terme, la
  box retire les redirections.
- **Fermeture.** Les redirections sont supprimées quand PZ Duel se ferme proprement, par `Quit` ou
  seul après `idle_quit_s` sans personne qui regarde. Il n'y
  a pas de bouton séparé pour les fermer. Si PZ Duel est tué ou plante, seul le bail les borne : elles
  restent ouvertes sur la box jusqu'à son terme.
- **L'adresse publique.** La box donne aussi son adresse publique. Quand c'en est vraiment une, le lobby
  affiche `Public address read from the router:` et la place dans le champ *Public address*, sauf si
  vous y avez déjà saisi quelque chose. Ce n'est qu'une proposition : cliquez vous-même sur
  `Use this address`, comme ci-dessus. L'adresse reste sur votre PC : elle n'entre ni dans le journal
  du match ni dans les logs.
- **Une adresse non publique.** Si la box donne une adresse injoignable depuis Internet (une adresse
  privée, ou une de l'espace partagé `100.64.0.0/10`), le lobby le dit et ne propose rien. Votre box
  est elle-même derrière un autre routeur (double NAT), ou votre opérateur partage une adresse publique
  entre plusieurs clients (CGNAT). Les ports ont pu être ouverts sur votre box, mais un invité hors de
  votre réseau n'entrera sans doute pas par là : demandez à votre opérateur, ou ouvrez les ports sur
  le routeur en amont.
- **En cas d'échec.** Si aucune box compatible ne répond, ou si la box refuse, le lobby affiche
  `Ports could not be opened automatically` avec la raison, puis la consigne manuelle : `Open these
  ports by hand in your router's settings and forward them to this computer`, suivie des trois ports
  et protocoles. Faites-le comme décrit ci-dessus, puis saisissez votre adresse publique. Un échec ne
  bloque jamais le duel : vous pouvez le lancer quand même.

#### Box françaises et plage haute de ports

Les box françaises (Freebox, SFR, Bbox ; Livebox en IPv4 partagée) réservent les ports sous 49152 :
une Freebox répond `718 ConflictInMappingEntry` à toute demande UPnP sous 49152, même sur un port
libre. PZ Duel ne demande donc pas 17271, 17272 et 17280 à la box : il ouvre des ports **externes**
dans la plage haute, par défaut **49271/UDP, 49272/UDP et 49280/TCP** (`upnp_ports.external_ports` dans
`service/runtime.json`), et les redirige vers les ports où le jeu écoute toujours (17271, 17272,
17280). Si la box répond encore `718`, PZ Duel réessaie une seule fois avec trois ports de
`upnp_ports.fallback_range` (49152-50175 par défaut), jamais plus ; un port de cette plage déjà
utilisé par un autre appareil sur la box est sauté, jamais écrasé. Dès qu'une ouverture a été tentée,
l'invitation, le lien et le `.bat` portent les ports externes réellement ouverts. Si ta box refuse
quand même, le lobby affiche la correspondance à saisir à la main : `49271 -> 17271/UDP`,
`49272 -> 17272/UDP`, `49280 -> 17280/TCP`. Un port externe configuré sous 49152 est accepté, mais le
lobby avertit que la plupart des box françaises le refuseront. Si l'adresse saisie, ou celle que
donne la box, est privée ou partagée (`10.0.0.0/8`, `100.64.0.0/10`, `192.168.0.0/16`…), le lobby le
dit au-dessus du bouton : aucune redirection ne rendra le duel joignable depuis Internet.

### Ne diffusez jamais le `.bat`

**Ne publiez pas et ne diffusez pas le `.bat`.** Il contient votre adresse et le mot de passe du serveur
de l'invité : quiconque l'a peut entrer. Envoyez-le à votre adversaire seul, en message privé.

### Réglages avant le départ

`Configurer un duel` montre tous les réglages, à plat, en deux blocs : **Monde** (écrit dans le
`SandboxVars` des serveurs) et **Règles** (appliqué au preset joué). Aucun fichier à éditer. La page
ne connaît aucun réglage : elle lit le catalogue servi par `GET /api/settings` (`?preset=` en donne
les défauts de ce preset), et `Valeurs par défaut` les remet.

- **Monde** : population de base (`Zombies`, 1 Hardcore … 6 Aucun, défaut 5 *Faible*, avec
  les multiplicateurs de `ZombieConfig`, ceux que lit un serveur dédié), vision, ouïe, force,
  résistance (défaut *Normaux*), intelligence, mémoire des zombies, infection (inchangée : sang et
  salive), heure de départ (9 h), mois de départ (juillet), durée du jour (4 h, de 15 min à 4 h), et **Monde neuf**
  (coché par défaut).
- **Règles** : zombies par kill (10, jusqu'à 30), type de zombie envoyé (*Policier* par défaut),
  sprinters (3 %), distance des pops (12–20 cases), agressivité (0,6), espacement (4), préavis (6 s),
  caisse de soin sur blessure (oui), durée du match (25 min).
- **Arme de départ** (`start_weapon`) est réglée sur *Aucune* par défaut. Choisissez un pied de
  biche, une batte de baseball, un couteau de chasse, un marteau, une hachette, une hache, une
  matraque de police ou une machette. Chaque joueur trouve la même arme au sol à ses pieds dès
  son arrivée, avant le décompte. Une reconnexion ou un redémarrage du serveur pendant le duel
  ne donne pas de deuxième arme.
- **Compter les kills en véhicule** (`count_vehicle_kills`) est décoché par défaut. Si le joueur
  est conducteur ou passager à la mort du zombie, le kill ne rapporte aucun point, ne déclenche
  aucune vague et ne fait pas progresser les combos. Cochez la case pour compter ces kills
  normalement, écrasements et tirs compris.
- **Type de zombie envoyé** (`zombie_outfit`) : une liste d'uniformes pour les zombies envoyés chez
  l'adversaire — combinaisons colorées (rose, bleue, verte, turquoise, noire), combinaison hazmat,
  détenu, pompier, policier, médecin, infirmière, gardien de prison, puis les déguisements de
  strip-teaseuse (le dernier, *nue*, est libellé « déconseillé en stream »). Le choix vaut pour la
  première cible, les vagues normales, les sprinters et les hordes. Si la tenue *Policier* manque au
  registre du jeu, *Aléatoire* devient le choix par défaut et le jeu tire la tenue. La valeur doit être
  exactement une de la liste : toute autre refuse le départ, et le message donne la clé et la liste
  acceptée. Le nom demandé est écrit dans chaque commande de pop du journal (`outfit`). Un nom
  d'uniforme que le jeu installé ne connaît pas ne lève **aucune erreur** : les zombies sortent
  habillés au hasard — lire le journal pour distinguer ce cas d'un réglage non appliqué.
- **Refus** : une valeur hors bornes, d'un type faux ou une clé inconnue refuse le départ avant tout
  effet, avec un message qui nomme la clé, la borne et la valeur reçue. Rien n'est écrêté en silence.
- **Monde neuf** déplace les sauvegardes des deux mondes de duel, leurs bases et leurs snapshots
  sous `Zomboid/duel-backup-<id>`. Le service supprime cette copie après validation du contrat des
  deux serveurs. Si le départ échoue avant cette validation, arrêtez les serveurs et récupérez les
  données dans le dossier indiqué dans les logs. Votre choix est conservé entre deux presets.
- **Démo 90 s** accepte une durée de 90 secondes. Les autres presets gardent un minimum de cinq minutes
  dans les réglages. L’agressivité règle l’intensité du ciblage. À zéro le mod laisse le jeu choisir
  la cible. Au-dessus de zéro il tente de diriger chaque zombie vers le joueur.
- Le préavis de vague signale un envoi. Le mod peut refuser la vague si le joueur dort ou se trouve en
  véhicule. Il ne la réessaie pas. L’annonce de livraison des soins attend la confirmation du mod.

- **Verrouillés** : `ZombieLore.Speed = 4` et `ZombieLore.SprinterPercentage = 0` sont écrits à
  chaque départ réglé et jamais proposés : les sprinters ne viennent que du comptage du mod.
- Les réglages sont scellés avec la table et écrits tels quels au journal (`settings` et `sandbox`
  dans `match_start`) ; `service/presets/*.json` n'est jamais réécrit. `/api/state` donne une ligne
  `config.settings_summary`, affichée sous le panneau.

### Revanche ou nouveau duel

- **Revanche** (`Revanche`) : les identifiants de jeu sont conservés et une nouvelle invitation phase-5
  est générée pour chaque camp distant.
  Téléchargez et envoyez le nouveau `.bat` et son code optionnel à chaque joueur distant.
  L'ancien lien et le fichier phase-4 n'autorisent plus le lancement.
  Les anciens fichiers phase-5 ne peuvent pas non plus autoriser le nouveau lobby.
- **Nouveau duel** (`Nouveau duel`) : envoyez aussi le nouveau fichier phase-5 et son code optionnel.
  Réutiliser l'ancien mot de passe du serveur ne rétablit pas l'autorité d'un lobby terminé.
- **Compatibilité legacy uniquement** : un fichier legacy `.bat` déjà envoyé reste valide
  si adresse, ports et identifiants conservés correspondent encore. Pour les fichiers legacy, un
  nouveau duel peut périmer un `.bat` déjà envoyé en changeant le mot de passe ; il faut alors
  renvoyer le nouveau `.bat`. Les connexions manuelles peuvent aussi réutiliser les identifiants.
  Ces contournements restent dégradés et exigent une approbation avant go.
  Cette réutilisation ne s'applique jamais aux fichiers phase-4/phase-5 liés à une invitation.

Les [archives de campagne phase-4](docs/campaigns/phase4/plan.md) réunissent la spec/le plan approuvés,
le brief et les constats inchangés et le [registre de duel réel](docs/campaigns/phase4/real-duel.md)
(R8, AC17–AC18). AC18 reste incomplet jusqu'aux observations de deux joueurs réels en P18 ; une
procédure ou des tests automatisés réussis ne prouvent pas une manche terminée sans blessure préalable.

## Essayer depuis les sources (sans Project Zomboid)

Le mode `mock` rejoue tout le parcours — préflight, serveurs, contrat, décompte, score — sans lancer
un seul processus.

```bash
git clone https://github.com/chpomob/pz-duel.git && cd pz-duel
python3 -m service.main            # ouvre http://127.0.0.1:8765/
```

Python **≥ 3.12**, aucune dépendance : le service est en bibliothèque standard uniquement.

Parcours : `Configurer un duel` → preset **Démo 90 s** → `Launch duel` → dans le lobby,
`Ready` et `Simuler l'adversaire` dans n'importe quel ordre → go commun → arrivées simulées et décompte.
Tout ce qui est simulé est annoncé comme tel.

## Mode réel depuis les sources

Il faut Project Zomboid **42.23.0 ou plus récent** (le lanceur serveur est livré avec le jeu ; le mod
déclare `versionMin=42.23.0`), 6 ports libres
(jeu 17261/17271, UDP 17262/17272, RCON 27015/27016) et environ 6 Go de RAM disponible — chaque
serveur en prend 2.

```bash
python3 -m service.main --install-mod     # copie mods/duelcore dans ~/Zomboid/mods/
python3 -m service.main --mode real       # détection Steam automatique
python3 -m service.main --mode real --pz-dir /chemin/vers/ProjectZomboid
```

- `--install-mod` ne touche qu'à `~/Zomboid/mods/duelcore/`. À relancer après chaque modification du
  mod : le préflight compare l'empreinte installée à celle du dépôt et refuse tout écart.
- Les serveurs tournent **sans Steam** (`-Dzomboid.steam=0`), le client aussi : le lobby peut lancer
  `projectzomboid.sh -nosteam +connect … +password …`. Si le script manque ou si le client s'arrête
  dans les deux secondes, le bouton rend un échec qui nomme la cause et la commande à passer à la main.
- Chaque camp a son mot de passe ; celui de l'hôte n'apparaît qu'au lobby, celui de l'invité part dans
  l'invitation (QR ou lien).
- **Machine mono-utilisateur uniquement** : l'API locale n'a pas de jeton, tout processus local peut
  lire `/api/state` et piloter le duel. Les mots de passe figurent aussi dans `ps`.

Ce que le mode réel écrit dans `~/Zomboid` : `Server/duelA.ini` et `duelB.ini` (en `0600`, car
`RCONPassword` y est en clair), `duel-snapshots/`, `Saves/Multiplayer/duelA|duelB` (restaurés à
chaque lancement), et les fichiers de transport `mod_storage/duelcore/duel_{A,B}_*.txt`. Les journaux et
sorties expurgés vont dans `matches/<match_id>/`.

## Rythme de synchronisation

Valeurs du code (`service/runtime.json`, `mods/duelcore/…/DuelCore.lua`), pas du document de conception.

| Étape | Cadence |
|---|---|
| Mod → fichier `out` | tampon **1 s**, vidé **immédiatement** sur un fait concluant (mort, score) |
| Arbitre lit `out` | toutes les **250 ms** |
| Tick du cœur de match | **250 ms** |
| Mod lit `in` | toutes les **1 s** |
| `ack` / `beat` de présence | **5 s** / **10 s** (timeout 30 s) |
| Effets | servis à chaque tick, FIFO par camp, tranches de 30 unités, plafonds `cap_per_min` (max 120/min) |
| Conclusion | **+1,5 s** après la dernière lecture (voir les limites) |
| Dérive tolérée | 60 s, écart d'âge du monde × DayLength × 2,5 |

Latence typique d'un événement, du kill en jeu à la commande écrite chez l'adversaire : **~2,3 s**
(1 s de vidage + 250 ms de lecture + 1 s de lecture du mod), hors attente de plafond.

## Ce qui est prouvé, et ce qui ne l'est pas

La suite d’intégration Linux (`pytest -m pz_integration`) a vérifié les points suivants sur **42.23.0**.

- deux serveurs réels démarrent, le mod `duelcore` se charge, `caps` est publié et le contrat est
  vérifié intégralement (`verify(caps) == []`) ;
- arrêt par **RCON**, ports libérés, fichiers `.ini` en `0600`, **aucun secret** dans les fichiers de
  match, aucun processus résiduel ;
- le lecteur de commandes lit une ligne au plus une fois, y compris ligne coupée ou `\n` manquant ;
- plus de 6 000 tests hors jeu couvrent le protocole, la table de relations, le score, le journal, le rejeu,
  l'API locale et l'UI (suite verte sur Python 3.12 et 3.14).

**À valider sur cette version lors d’une manche à deux joueurs**

- un duel **avec deux joueurs** : attribution des kills en multi (`OnZombieDead` + `getAttackedBy`),
  visibilité côté client d'un spawn lancé par le serveur, construction via `OnProcessAction` ;
- la connexion d'un client `-nosteam` à un serveur lancé par `start-server.sh` ;
- que la santé d'un joueur bouge côté serveur, condition de l'atome `damage_taken` ;
- ce que devient un joueur mort dans le vrai jeu (reste en ligne, respawn, déconnexion).

La procédure de 15 minutes qui tranche ces points est décrite dans [`README`](#procédure-de-verdict-en-jeu)
plus bas ; tant qu'elle n'a pas été déroulée, ces cases restent ouvertes, et les documents le disent.

## Tests

Lancez la suite depuis un clone Git avec l'historique complet. Les tests de compatibilité
du lanceur P11 chargent `service/guest_launcher.py` depuis le commit
`aa8681f883b7e640a14388a164acd2dd0f1d6c5e` et vérifient son empreinte SHA-256.
Un historique manquant provoque une erreur de test, sans recours au générateur actuel.
Pour un clone superficiel, lancez d'abord `git fetch --unshallow` ; pour une archive
des sources, utilisez plutôt un clone Git complet.

```bash
python3 -m pytest -q                          # sans le jeu (hors intégration)
python3.12 -m pytest -q                       # plancher de version déclaré
python3 -m pytest -m pz_integration           # vrais serveurs, ~2 min 30
```

`-m pz_integration` **écrit dans le vrai `~/Zomboid`** (mod, réglages, snapshots, restauration des
mondes). Ne le lancez pas pendant un duel : le préflight refuserait les ports.

## Procédure de verdict en jeu

C'est la seule preuve des points ci-dessus. Elle demande deux personnes, l'hôte sur A et l'invité
sur B, et le preset **Duel rapide** (`zombie_kill`, `damage_taken`, `spawn_pop` à 12-20 cases, là
où le premier duel réel les a vus). Par défaut, les vagues portent la tenue de policier. Sur 100
zombies envoyés à chaque camp, les 34e, 67e et 100e sont des sprinters (`sprinter_percent` à 3).
Une journée de jeu dure 240 min (`day_length` 7) et le duel commence à 9 h. Les 25 min de partie
correspondent à environ 2 h 30 en jeu, de jour.

1. Lancer en `--mode real`, durée courte, connecter les deux joueurs. Noter si l'invité entre avec le
   mod copié, et si un invité sans le mod est refusé.
2. Le décompte part quand les deux joueurs sont là et que les sondes de spawn ont répondu. Un zombie
   apparaît à 30-60 cases de chacun : première cible, et déjà un constat de spawn.
3. Sur A, tuer un zombie. B doit recevoir un `spawn_pop` : **c'est le joueur B qui vérifie qu'il voit
   les zombies apparaître**, le journal ne prouve que ce que l'API rend.
4. Se faire blesser par un zombie après 5 s sans saigner : l'événement `damage_taken` doit sortir avec
   `hp`, `attacker` et `source`. Noter ce que porte `source` et si un `hook_seen` d'`OnPlayerGetDamage`
   suit.
5. S'endormir ou monter en voiture pendant que l'autre tue : la commande reçue doit finir `refused`
   (`asleep`, `in_vehicle`).
6. Laisser le match aller à son terme, puis contrôler les traces :

```bash
curl -s http://127.0.0.1:8765/api/state > state.json
PZ_LIVE_JOURNAL=matches/<match_id>/journal.jsonl PZ_LIVE_STATE=state.json \
  python3 -m pytest -m pz_integration tests/test_integration_pz.py::test_live_journal_checklist
```

Un `skip` n'est pas une preuve : le point reste ouvert tant que la procédure n'a pas été déroulée.

## Relire un match

```bash
python3 -m service.replay matches/<match_id>/journal.jsonl            # 0 si le rejeu redonne les mêmes décisions
python3 -m service.replay --summary matches/<match_id>/journal.jsonl  # télémétrie par camp
python3 -m service.verdict matches/<match_id>/journal.jsonl           # attribution, spawn, hooks vus
```

Le rejeu compare les commandes et les événements tardifs. Il recalcule le score, le vainqueur et
l’instant de fin en cas de mort ou de fin au minuteur. Une fois la mort observée, les événements
ultérieurs attendent la décision et ceux qui suivent la mort décisive ne rapportent plus de points.
Les forfaits et invalidations sont fournis par le service. Un contrôle sans `match_end` est partiel.
Les nouveaux journaux indiquent la version du binaire dans `match_start.build` (`dev` depuis les sources).

## Structure

```
service/          arbitre : préflight, serveurs, RCON, protocole, transport fichier,
                  table de relations, cœur de match, journal, rejeu, verdict, API locale
mods/duelcore/    mod serveur (Lua) : capture les faits, publie ses capacités, applique les commandes
ui/               interface locale (HTML/CSS/JS, aucune dépendance hors QR vendorisé)
packaging/        binaire Windows : point d'entrée et spec PyInstaller, test de fumée
tests/            plus de 6 000 tests ; doubles de serveur, de mod et interpréteur Lua réduit
docs/campaigns/   spec (77 critères), plan (24 étapes), 4 revues de branche, 15 étapes de correction
docs/design/      conception en 10 documents, anglais et français (voir l'index)
```

## Limites connues

Le détail daté est dans [`docs/campaigns/phase1/limites-connues.md`](docs/campaigns/phase1/limites-connues.md),
et pour Windows dans [`docs/campaigns/phase2/limites-connues.fr.md`](docs/campaigns/phase2/limites-connues.fr.md).
Les plus importantes :

- **La détection des dégâts repose sur un relevé de santé côté serveur** dont on n'a pas constaté
  qu'il tourne pour un joueur connecté. Si non, l'atome est retiré et la règle de blessure disparaît
  — le lobby l'annonce, le journal le porte.
- **La conclusion attend 1,5 s** : le match tourne encore un instant avec une mort déjà journalisée.
  C'est volontaire, pour laisser passer une mort plus ancienne encore dans le tampon du mod.
- **Pas de relance automatique d'un serveur figé**, pas de récupération des serveurs orphelins si
  l'arbitre meurt brutalement, pas de jeton sur l'API locale.
- **Pas d'anti-triche** : le joueur possède ses fichiers. Le classement n'a de sens qu'entre amis.
- **Ouverture des ports (UPnP) et arrêt** : si vous quittez pendant qu'une ouverture est en cours,
  la sortie attend au plus la fenêtre de découverte plus un délai de requête vers la box (5 s par
  défaut) que cette ouverture finisse et enregistre ce qu'elle a posé, puis continue. La suppression
  entière prend au plus la fenêtre de découverte plus `(3 redirections + 2)` délais de requête — 17 s
  avec les réglages livrés — donc une box devenue muette ne retient pas `Quit`. Toutes les
  redirections enregistrées pendant la session sont supprimées, y compris celles posées sur une
  seconde box : la sortie n'a plus besoin de redécouvrir une box, elle garde l'adresse de chacune de
  celles qu'elle a utilisées. Une redirection que la box refuse de supprimer — ou dont la propriété
  est incertaine, parce que le bail a pu expirer — est tout de même tentée, et un refus est accepté :
  elle reste alors jusqu'au terme de son bail. PZ Duel ne suppose jamais que la box respecte ce bail.
- **Quand certains ports n'ont pas pu être refermés** : après un échec partiel, le lobby nomme les
  couples qui peuvent être encore ouverts (`Ports 17271/UDP may still be open on your router: their
  removal was not confirmed`) et dit le reste : PZ Duel réessaie à l'arrêt, sinon ils se ferment au
  terme de leur bail, *si votre box le respecte*. Vérifiez la page de redirection de ports de votre
  box en cas de doute.

## Merci

**Naylo** est la première personne à avoir lancé ce projet sur un vrai poste Windows avec le jeu
installé — et la première à l'avoir cassé utilement : sa carte Setup réclamait un `StartServer64.bat`
qu'une installation 42.22 saine ne livre pas. C'est ce rapport qui a fait passer le service au JRE
embarqué dans le jeu pour lancer les serveurs, au lieu d'exiger ce script. Il est contributeur de ce
projet, pas une note de bas de page.

## Licence

WTFPL v2 — voir [`LICENSE`](LICENSE). Les crédits des mods et auteurs dont ce projet s'inspire sont
dans [`CREDITS.md`](CREDITS.md), à lire avant toute reprise de code.
