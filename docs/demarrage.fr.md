# Votre premier duel en direct

**Windows · Deux joueurs · Bêta v0.1.0-beta.6**

Chacun joue dans son monde. Vos éliminations peuvent envoyer des zombies chez l’autre. Une mort donne la victoire à l’adversaire. À la fin du chrono, le meilleur score gagne.

## Avant le direct

Installez tous les deux Project Zomboid 42.23.0 ou plus récent sur Steam. L’hôte fait tourner deux serveurs et doit disposer d’environ 6 Go de RAM libre. Faites une première manche hors antenne.

## Hôte · Préparer la partie

1. Téléchargez `pz-duel.exe` depuis la [bêta officielle](https://github.com/chpomob/pz-duel/releases/tag/v0.1.0-beta.6). Le fichier Windows est non signé. Depuis le dossier du téléchargement, lancez `certutil -hashfile pz-duel.exe SHA256` dans un terminal. Vérifiez que le résultat correspond au fichier `.sha256` fourni.
2. Ouvrez l’exécutable. Dans **Setup**, vérifiez le dossier du jeu et cliquez sur **Install mod** si le bouton apparaît. Cliquez sur **Configurer un duel**, puis choisissez **Démo 90 s** et **Me and a guest**.
3. Dans **Règles**, choisissez une **Arme de départ** si vous en voulez une au sol à votre arrivée. **Monde neuf** remplace les deux sauvegardes de duel. Décochez cette option pour les conserver. Activez **Check the launcher code** puis cliquez sur **Launch duel**.
4. Sur le même réseau, passez à l’invitation. Par Internet, vérifiez les redirections de la box et l’adresse publique dans le lobby, puis cliquez sur **Use this address**. Le lanceur a besoin du port de partage TCP même si vous envoyez le fichier directement.

## Invité · Rejoindre la partie

L’hôte clique sur **Copy link**, envoie le lien en privé et communique le code séparément, hors antenne. L’invité télécharge `pz-duel-join.bat` sur le PC de jeu. Dans le dossier du fichier, ouvrez un terminal et exécutez `certutil -hashfile pz-duel-join.bat SHA256`. Le résultat doit commencer par le code reçu. En cas d’écart, n’ouvrez pas le fichier.

L’invité lance le fichier vérifié et saisit le code. L’hôte clique sur **Ready**. Laissez les deux jeux démarrer. Dès votre connexion, mettez-vous à l’abri, même avant le décompte.

## Passer à l’antenne

Activez **Streamer mode** et vérifiez le voyant vert **Streamer mode ON** avant de capturer la page. Gardez le bureau, les menus du jeu, les notifications et le presse-papiers hors champ. Coupez la capture avant de désactiver le mode.

## En cas de blocage

Si le jeu ne démarre pas, l’hôte peut utiliser **Retry launch** quand ce bouton apparaît. Si le décompte attend un joueur, vérifiez sa connexion avant d’annuler.

Cliquez sur **Export diagnostics** pendant le problème. Relisez `pz-duel-diagnostics.json` et partagez-le en privé avec le contexte du bug. Aucun envoi automatique. Pour une revanche, envoyez une nouvelle invitation. Terminez avec **Quit** et supprimez le fichier `.bat`.

[Guide complet et réglages réseau](https://github.com/chpomob/pz-duel/blob/v0.1.0-beta.6/README.fr.md#jouer-par-internet)
