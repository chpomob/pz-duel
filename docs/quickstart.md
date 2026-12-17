# Your first live duel

**Windows · Two players · Beta v0.1.0-beta.5**

Each player has a separate world. Your kills can send zombies to your opponent. If you die, your opponent wins. When time runs out, the highest score wins.

## Before going live

Both players need Project Zomboid 42.23.0 or later on Steam. The host runs both servers and needs about 6 GB of free RAM. Play one round off air first.

## Host · Prepare the match

1. Download `pz-duel.exe` from the [official beta](https://github.com/chpomob/pz-duel/releases/tag/v0.1.0-beta.5). The Windows executable is unsigned. Open a terminal in your download folder and run `certutil -hashfile pz-duel.exe SHA256`. Check that the result matches the supplied `.sha256` file.
2. Run the executable. Under **Setup**, check the game folder and click **Install mod** if prompted. Click **Configurer un duel**, then select **Démo 90 s** and **Me and a guest**.
3. Under **Règles**, choose an **Arme de départ** if you want a weapon at your feet when you spawn. **Monde neuf** replaces both duel saves. Uncheck it to keep them. Enable **Check the launcher code** and click **Launch duel**.
4. On the same network, go straight to the invitation. For internet play, check router forwarding and your public address in the lobby, then click **Use this address**. The launcher needs the TCP share port even if you send the file directly.

## Guest · Join the match

The host uses **Copy link** to send the invitation privately and shares the code separately off air. The guest downloads `pz-duel-join.bat` on the gaming PC. Open a terminal in the download folder and run `certutil -hashfile pz-duel-join.bat SHA256`. The hash must start with the code the host provided. If it differs, do not open the file.

The guest runs the verified file and enters the code. The host clicks **Ready**. Let both games start. Find cover as soon as you connect, even before the countdown.

## Go live

Enable **Streamer mode** and check the green **Streamer mode ON** indicator before capturing the page. Keep the desktop, game menus, notifications and clipboard out of capture. Stop capture before turning this mode off.

## If you get stuck

If the game fails to open, the host can use **Retry launch** when offered. If the countdown is waiting for a player, check their connection before cancelling.

Click **Export diagnostics** while the problem is happening. Review `pz-duel-diagnostics.json` and share it privately with a description of the issue. Nothing is sent automatically. Send a new invitation for each rematch. Finish with **Quit** and delete the `.bat` file.

[Full guide and network setup](https://github.com/chpomob/pz-duel/blob/v0.1.0-beta.5/README.md#playing-over-the-internet)
