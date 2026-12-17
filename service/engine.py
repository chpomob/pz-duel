"""Orchestration d'un duel, en mode simulé ou réel.

En mock, aucun serveur PZ n'est lancé : la machine à états, les latences, les événements
et le score sont simulés pour valider l'expérience utilisateur, et tout ce qui ressemble
à une vérification s'annonce « simulé ». En réel, le mode demandé est tenu de bout en
bout : un échec finit en `error`, jamais dans le parcours simulé.
"""

from __future__ import annotations

import copy
import hmac
import ipaddress
import json
import logging
import math
import os
import queue
import random
import shutil
import socket
import string
import subprocess
import threading
import time
import uuid
from collections import deque
from concurrent.futures import Future
from contextlib import contextmanager
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict
from functools import partial
from pathlib import Path
from secrets import token_hex
from typing import Any, NamedTuple

from . import paths, upnp
from .announce import ANNOUNCE_KIND, AnnounceError, MatchAnnouncer
from .build_info import build_id
from .guest_launcher import (
    ADDRESS_REFUSED,
    PASSWORD_ALLOWED,
    PASSWORD_REFUSED,
    LauncherRefused,
    build_launcher,
    is_usable_address,
    launcher_code,
    read_mod,
)
from .http_kit import LAUNCHER_NAME
from .journal import Journal, read_journal
from .platforms import Platform, current
from .preflight import (
    ABSENT,
    MOD_SRC,
    MOD_ID,
    PRESENT,
    PreflightResult,
    ModRestoreError,
    detect_pz,
    install_mod,
    mod_fingerprint,
    run_preflight,
)
from .proofs import PROOFS_NAME, HookProofs
from .protocol import PROTOCOL_VERSION, SIDES, dump_line, parse_command
from .rules import (
    MS_PER_S,
    OUTFIT,
    PLAYER_DEATH,
    RESTARTING,
    SEX,
    MatchCore,
    TableError,
    excluded_vehicle_kill,
    go_timing_seconds,
    guest_wait_seconds,
    idle_quit_seconds,
    load_effects,
    load_runtime,
    load_table,
    narrow_table,
    rules_hash,
)
from .servers import (
    LINE_BREAK,
    STATUS_ERROR,
    STATUS_UP,
    Redactor,
    ServerPair,
    AntiCheatNotice,
    ServerProcess,
    apply_status,
    gen_player_password,
    gen_secret,
    mods_setting,
    server_name,
    verify_contract,
    write_ini,
    write_sandbox,
)
from . import settings as world_settings
from .share import ShareServer
from .snapshots import (
    CREATION_MARKER,
    DB_DIR,
    SNAPSHOTS_DIR,
    WORLDS_DIR,
    SnapshotError,
    SnapshotStore,
    prepare_worlds,
)
from .state import MatchState, StartView
from .transport import Anomaly, CommandChannel, OutReader, PollResult
from .verdict import (
    APPLIED,
    BEAT,
    CAPS,
    CMD_RESULT,
    COMMAND,
    EVENT,
    HOOK_SEEN,
    INSUFFICIENT,
    KO,
    MATCH_END,
    MIN_SPAWNED,
    OK,
    PROBE_KIND,
    UNKNOWN,
    combined_spawn,
    fallback,
    probe_may_retry,
    publish_capabilities,
    verdict,
)

PRESETS_DIR = str(paths.resource_root() / "service" / "presets")
MATCHES_DIR = paths.matches_dir()

ACTIONS = {"start", "cancel", "rematch", "simulate_join", "open_game", "ready", "continue_start"}
# Le champ objet des réglages (P9F15) : `api.OBJECT_FIELDS` le classe à la frontière.
SETTINGS_FIELD = "settings"
DEFAULT_PRESET = "duel_rapide"
MODE_MOCK = "mock"
MODE_REAL = "real"
MODES = (MODE_MOCK, MODE_REAL)
# `start-server.sh` fixe `-Dzomboid.steam=0` : le client doit quitter le mode Steam lui aussi.
NO_STEAM_FLAG = "-nosteam"
# Un client qui tient ce délai a démarré : un refus d'options sort bien avant.
CLIENT_START_GRACE_S = 2
# L'hôte joue sur la machine du serveur A.
HOST_SIDE = "A"
CLIENT_HOST = "127.0.0.1"
# L'invité joue sur le serveur B.
GUEST_SIDE = "B"
PLAYER_REFUSED = "player_refused"
EVENT_REFUSED = "event_refused"
# Faits du serveur, sans auteur : ils arrivent avant toute connexion.
SERVER_KINDS = (BEAT, CAPS, CMD_RESULT, HOOK_SEEN)
MOD_STORAGE_DIR = Path("mod_storage") / MOD_ID
SERVER_DIR = "Server"
FIRST_BOOT = 1
FIRST_CMD_FLOOR = 0
STOP_INCOMPLETE = "arrêt incomplet : des processus de serveur subsistent"
# La fonction de jeu que `probe_spawn` met à l'épreuve dans `DuelCore.lua`.
PROBE_FUNCTION = "addZombiesInOutfit"
ATOM_WITHDRAWN = "atom_withdrawn"
TABLE_SEALED = "table_sealed"
WITHDRAWAL_REASON = "blessure jamais détectée sur ce build et ce mod"
EARLY_DEATH = "early_death"
OUTCOME_DEATH = "death"
STEP_CONTRACT = "contract"
STEP_LOBBY = "lobby"
STATUS_SUSPECT = "suspect"
OUTCOME_FORFEIT = "forfeit"
OUTCOME_INVALIDATED = "invalidated"
# Le `state` d'entrée en `running` ouvre le tick 0.
FIRST_MT = 0
DRIFT_DIGITS = 6
SECONDS_PER_MINUTE = 60
MIN_DURATION_S = 30
MAX_DURATION_S = 3600
VERDICT_FAILED = "verdict_failed"
# Annonce de fin : temps laissé à la file d'annonces pour partir avant le préavis.
END_FLUSH_S = 3.0
# 128 bits (AC38).
SHARE_TOKEN_BYTES = 16
SCOPE_LAN = "lan"
SCOPE_UNVERIFIED = "unverified"
SCOPE_NO_ADDRESS = "no_address"
SCOPE_MOCK = "mock"
SCOPE_LAN_TEXT = (
    "Detected address: this invitation only works on your local network. "
    "For a remote guest, enter your public address."
)
SCOPE_UNVERIFIED_TEXT = (
    "Unverified address: PZ Duel cannot test it. For a remote guest, open UDP ports {game} "
    "and {udp} to play and TCP port {share} for the link."
)
# P9F7 : après un essai d'ouverture, l'invitation porte les ports externes ; la correspondance
# externe -> interne est celle à recopier dans la box si aucun mapping n'a été posé.
SCOPE_EXTERNAL_TEXT = (
    "Unverified address: PZ Duel cannot test it. For a remote guest, the router must forward "
    "these ports to this computer (external port -> port on this computer): {mapping}."
)
# P9F7 : une adresse privée ou d'IPv4 partagée (CGNAT) est dite avant tout essai d'ouverture.
NOT_PUBLIC_TEXT = (
    "This address is not public (private network or carrier-grade NAT): no port forwarding "
    "will make the duel reachable from the Internet. A guest outside your network cannot join."
)
ROUTER_NOT_PUBLIC_TEXT = (
    "Your router reported an address that is not public (double NAT or carrier-grade NAT): "
    "no port forwarding on it will make the duel reachable from the Internet."
)
SCOPE_NO_ADDRESS_TEXT = "No usable address was detected: enter an address your guest can reach."
SCOPE_MOCK_TEXT = "Simulated duel: there is no link and no launcher."
REMATCH_NOTE = "rematch_note"
REMATCH_NOTE_TEXT = (
    "For every rematch, download and send the new phase-4 file and optional code. "
    "A phase-4 file belongs to one lobby and becomes stale when that lobby ends. "
    "Only legacy files or manual joins can reuse the retained game credentials."
)
SHARE_TEXT = "share_text"
SHARE_UNAVAILABLE_TEXT = (
    "The share link and launcher are unavailable: TCP port {port} could not be opened. "
    "Free that port and restart the lobby, then download a new launcher."
)
# Arrêt sur inactivité (P9F4, resserré en P9F5) : seules ces phases, où rien n'est en cours,
# l'autorisent. De `preflight` à la fin du `lobby`, un lancement attend sans onglet ouvert (le
# premier duel réel a été coupé en `preflight`) ; pendant un duel, l'hôte regarde le jeu.
IDLE_QUIT_PHASES = ("idle", "over", "error")
# Qui joue (P9F14), choisi au `start` et gardé par la revanche : `host`, le défaut, est le duel
# d'avant (l'hôte joue A depuis cette machine) ; `referee` : la machine héberge et arbitre, deux
# invités jouent A et B depuis chez eux. Une décision de session, jamais un réglage de preset.
PLAY_HOST = "host"
PLAY_REFEREE = "referee"
PLAY_MODES = (PLAY_HOST, PLAY_REFEREE)
PLAY_MODE_REFUSED = "mode refusé : host ou referee attendu"
# En mode arbitre, aucun client ne s'ouvre ici : `open_game` n'a plus d'objet.
NO_LOCAL_PLAYER = "no_local_player"
NO_LOCAL_PLAYER_TEXT = f"refused, reason: {NO_LOCAL_PLAYER}"
SIDE_A_UNAVAILABLE = (
    "invitation A unavailable: only a duel with two guests (referee mode) has a second invitation"
)
# L'écouteur de partage de A se tient à côté de celui de B : un écouteur ne sert qu'un jeton.
SIDE_A_SHARE_OFFSET = 1
SIDE_A_PORTS_REFUSED = "upnp_ports.external_ports_a"
# Les externes de A sont ceux de B décalés d'autant (P9F14) : 49261, 49262 et 49270 pour les
# 49271, 49272 et 49280 livrés, dans la plage haute des box, distincts de ceux de B.
SIDE_A_EXTERNAL_OFFSET = -10
# `contract` préserve le contexte en préparation ; au lobby le partage reste ouvert,
# même après les deux connexions, pour permettre de télécharger à nouveau avant de rejoindre.
SHARE_PHASES = ("contract", "lobby")
# Formes neutres de `ports_opening` ; les autres statuts viennent de `service/upnp.py`.
PORTS_IDLE = "idle"
PORTS_IN_PROGRESS = "in_progress"
UDP, TCP = upnp.PROTOCOLS
# Ce que `invite` ne dit que pendant le lobby (AC60).
LOBBY_ONLY = (REMATCH_NOTE, SHARE_TEXT)
INVITE_CLOSED = "invitation unavailable: it only exists in the lobby of a real duel"
LAUNCHER_CODE_TEXT = (
    "Read this code aloud to your guest, never next to the link. "
    "Their launcher does not show it: it asks them to type it, and stops if it does not match. "
    "A launcher that does not ask for a code must not be run: the file was replaced. "
    "Before opening the file, they run: certutil -hashfile {name} SHA256. "
    "The result must start with this code, or the file was replaced and must not be opened. "
    "This invitation is meant for a trusted network: "
    "the code is the only protection against a replaced file."
)
# P9F18 : le code du lanceur est une option du `start`, éteinte par défaut.
LAUNCHER_CHECK = "launcher_check"
LAUNCHER_CHECK_REFUSED = "launcher_check refusé : true ou false attendu"

LOGGER = logging.getLogger(__name__)


def _validate_start_contract(start_contract: int) -> None:
    """Reject unknown representations and values that merely compare equal to 1 or 2."""
    if type(start_contract) is not int or start_contract not in (1, 2):
        raise ValueError("start_contract must be the integer 1 or 2")


class _SideShare:
    """Façade d'un écouteur : camp, lobby et autorité capturés à son ouverture."""

    def __init__(self, engine: Engine, side: str) -> None:
        self._engine = engine
        self._side = side
        self._lobby = engine.state.start.lobby_id
        self._token = engine._share_token_a if side == HOST_SIDE else engine._share_token

    def guest_launcher(self) -> bytes:
        with self._engine.lock:
            self._engine._require_share_authority(self._side, self._lobby, self._token)
            return self._engine.side_launcher(self._side)

    def submit_ready(self, *, start_contract: int = 1) -> dict:
        try:
            return self._engine.submit_ready(
                self._side, self._lobby, invitation_token=self._token, start_contract=start_contract
            )
        except ActionRefused:
            raise LauncherRefused(INVITE_CLOSED) from None

    def start_status(self, *, start_contract: int = 1) -> dict:
        try:
            return self._engine.start_status(
                self._side, self._lobby, invitation_token=self._token, start_contract=start_contract
            )
        except ActionRefused:
            raise LauncherRefused(INVITE_CLOSED) from None


def _ipv4_literal(value: object) -> bool:
    """Vrai pour une IPv4 écrite en clair : un nom d'hôte ne se juge pas sans résolution (P9F7)."""
    try:
        ipaddress.IPv4Address(str(value))
    except ValueError:
        return False
    return True


class ActionRefused(Exception):
    """Refus d'une action : le message français part tel quel vers l'appelant."""


def load_presets(
    runtime: Mapping[str, Any] | None = None,
    effects: Mapping[str, Any] | None = None,
    report: Callable[[str], None] = LOGGER.error,
) -> list[dict]:
    """Rend les presets valides. Un preset invalide est écarté et signalé à `report`."""
    runtime = load_runtime() if runtime is None else runtime
    effects = load_effects() if effects is None else effects
    out = []
    for name in sorted(os.listdir(PRESETS_DIR)):
        stem, extension = os.path.splitext(name)
        if extension != ".json":
            continue
        try:
            with open(os.path.join(PRESETS_DIR, name), encoding="utf-8") as fh:
                raw = json.load(fh)
            out.append(load_table(raw, effects, runtime["limits"], file_stem=stem))
        except (OSError, ValueError) as exc:
            report(f"preset {name} écarté : {exc}")
    return out


class ClientLaunchError(Exception):
    """Client non lancé : le message dit la cause, sans jamais citer les arguments."""


def _spawn_detached(command: Sequence[str], cwd: Path, platform: Platform) -> subprocess.Popen:
    *first, last = platform.client_popen_attempts()
    streams = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    for attempt in first:
        try:
            return subprocess.Popen(command, cwd=cwd, **streams, **attempt)
        except PermissionError:
            continue
    return subprocess.Popen(command, cwd=cwd, **streams, **last)


def launch_client(
    script: Path, args: Sequence[str], platform: Platform | None = None, *, cwd: Path,
    dispatch: Callable[[Callable[[], subprocess.Popen]], subprocess.Popen] | None = None,
) -> subprocess.Popen:
    """Lance le client, détaché du service, et rend son processus démarré.

    `cwd` est le dossier de jeu détecté, celui des serveurs : sans lui, le client hériterait
    du dossier du service, celui du téléchargement pour un binaire double-cliqué. Ce n'est pas
    toujours le parent de `script` : sous Linux, le client est un cran au-dessus.

    `dispatch` sérialise le spawn avec l'autorité du lobby, sans inclure l'observation lente.
    Le script Linux garde le client au premier plan et finit toujours par `exit 0` : le code
    ne prouve rien, seul compte qu'il tourne encore au bout de `CLIENT_START_GRACE_S`.
    """
    platform = current() if platform is None else platform
    try:
        spawn = partial(_spawn_detached, [str(script), *args], cwd, platform)
        process = spawn() if dispatch is None else dispatch(spawn)
    except OSError as exc:
        raise ClientLaunchError(f"{script.name} ne démarre pas ({exc.strerror})") from exc
    try:
        code = process.wait(CLIENT_START_GRACE_S)
    except subprocess.TimeoutExpired:
        return process
    raise ClientLaunchError(f"{script.name} s'est arrêté aussitôt (code {code}), options refusées ?")


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def make_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(random.choice(alphabet) for _ in range(5))


def _check_ini_value(label: str, value: Any) -> None:
    """Refuse ce qui injecterait une clé dans le `.ini`, sans jamais citer la valeur."""
    if not isinstance(value, str) or LINE_BREAK.search(value) or value.startswith("="):
        raise ActionRefused(
            f"{label} refusé : texte sans retour à la ligne et sans « = » en tête attendu"
        )


def _text_option(payload: Mapping[str, Any], key: str, label: str) -> str:
    """Rend un texte facultatif du `payload`, vide s'il manque."""
    value = payload.get(key)
    if value is not None and not isinstance(value, str):
        raise ActionRefused(f"{label} refusé : texte attendu")
    return value or ""


def _duration_of(payload: Mapping[str, Any], preset: Mapping[str, Any]) -> int:
    """Une durée demandée sort du refus ; seule celle du preset, déjà chargé, se ramène."""
    value = payload.get("duration_s")
    if value is None:
        return max(MIN_DURATION_S, min(MAX_DURATION_S, preset["duration_s"]))
    if type(value) is not int or not MIN_DURATION_S <= value <= MAX_DURATION_S:
        raise ActionRefused(
            f"durée refusée : entier de {MIN_DURATION_S} à {MAX_DURATION_S} s attendu"
        )
    return value


def anticheat_message(side: str, notice: AntiCheatNotice) -> str:
    """La phrase que lit le propriétaire : qui, quelle distance, et que personne n'est exclu."""
    where = f"désynchronisation détectée sur {notice.connection}"
    if notice.distance is not None:
        where += f", distance {notice.distance:.1f}".replace(".", ",")
    return (
        f"anti-triche {notice.check} (serveur {side}) : {where} — journalisé, "
        "personne n'est exclu"
    )


def _redacted(redactor: Redactor, value: Any) -> Any:
    """Copie une valeur JSON sans aucun secret, à toute profondeur."""
    if isinstance(value, str):
        return redactor.redact(value)
    if isinstance(value, Mapping):
        return {_redacted(redactor, k): _redacted(redactor, v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redacted(redactor, item) for item in value]
    return value


WORLD_RESET = "world_reset"


def _size_of(path: Path) -> int:
    """Octets sous `path`, liens non suivis ; un chemin absent pèse zéro."""
    if path.is_symlink() or path.is_file():
        return path.lstat().st_size
    if not path.is_dir():
        return 0
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            total += Path(root, name).lstat().st_size
    return total


def reset_worlds(zomboid_dir: Path, sides: Sequence[str]) -> dict[str, Any]:
    """Met de côté les mondes, leurs bases et les snapshots avant une création.

    Sans les snapshots, `prepare_worlds` restaurerait l'ancien monde : il fait au contraire
    une passe de création, avec le `SandboxVars` déjà réécrit. Rend ce qui a été retiré,
    chemin et taille, absent compris (`existed` faux), pour le journal.
    """
    targets: list[Path] = []
    for side in sides:
        name = server_name(side)
        targets += [
            zomboid_dir / WORLDS_DIR / name,
            zomboid_dir / DB_DIR / f"{name}.db",
            zomboid_dir / SNAPSHOTS_DIR / name,
        ]
    targets.append(zomboid_dir / SNAPSHOTS_DIR / CREATION_MARKER)
    backup = zomboid_dir / f"duel-backup-{uuid.uuid4().hex}"
    removed = []
    moved = []
    try:
        for target in targets:
            existed = os.path.lexists(target)
            size = _size_of(target) if existed else 0
            if existed:
                saved = backup / target.relative_to(zomboid_dir)
                saved.parent.mkdir(parents=True, exist_ok=True)
                target.rename(saved)
                moved.append((saved, target))
            removed.append({"path": str(target), "existed": existed, "bytes": size})
    except OSError as exc:
        # Aucune création engagée. Ne jamais écraser une cible recréée entre-temps.
        for saved, target in reversed(moved):
            try:
                if not os.path.lexists(target):
                    saved.rename(target)
            except OSError:
                LOGGER.exception("restauration manuelle requise depuis %s", saved)
        raise SnapshotError(f"monde neuf interrompu ({exc}), vérifier {backup}") from exc
    return {"removed": removed, "bytes": sum(item["bytes"] for item in removed),
            "backup": str(backup) if moved else None}


class ContractWindow:
    """Fenêtre de contrat : ce que les camps ont montré, jusqu'à une décision figée.

    Ouverte au premier `caps`, elle se ferme à `L`, que `reach_lobby_ready` fixe : aucune
    blessure n'est attendue, car `damage_taken` vient du relevé de santé du mod, et son hook ne
    fait que le confirmer. `close` décide une fois pour tout le match, sur l'échec déjà constaté
    pour ce build et ce mod : `caps` et `hook_seen` tardifs restent publiés, sans rien réactiver.
    `seen` est ce qui se publie, `detected` dit si le camp a vu la blessure par un signal ou l'autre.
    """

    def __init__(self, catalog: Mapping[str, Any]) -> None:
        self.proofs = {
            atom: spec["hook_proof"]
            for atom, spec in catalog["atoms"].items()
            if "hook_proof" in spec
        }
        self.caps: dict[str, Mapping[str, Any]] = {}
        self.seen: dict[str, set[str]] = {side: set() for side in SIDES}
        self._wounded: dict[str, set[str]] = {side: set() for side in SIDES}
        self.ready = False
        self.active_atoms: list[str] | None = None
        self.withdrawn: list[dict[str, Any]] = []

    @property
    def closed(self) -> bool:
        return self.active_atoms is not None

    @property
    def due(self) -> bool:
        return self.ready and not self.closed

    def on_caps(self, side: str, data: Mapping[str, Any]) -> None:
        self.caps[side] = data

    def on_hook_seen(self, side: str, hook: str) -> None:
        if self.caps:
            self.seen[side].add(hook)

    def on_wound(self, side: str, atom: str) -> None:
        self._wounded[side].add(self.proofs[atom])

    def detected(self, side: str, hook: str) -> bool:
        return hook in self.seen[side] or hook in self._wounded[side]

    def reach_lobby_ready(self) -> None:
        self.ready = True

    def _common_atoms(self) -> set[str]:
        return set.intersection(*(set(self.caps[side]["atoms"]) for side in SIDES))

    def withdrawals(self, failed: Mapping[str, Sequence[str]]) -> list[dict[str, Any]]:
        """Rend ce que `failed` retire : le lobby l'annonce, `close` le fige."""
        return [
            {"atom": atom, "hook": self.proofs[atom], "sides": list(failed[self.proofs[atom]])}
            for atom in sorted(self._common_atoms() & self.proofs.keys())
            if self.proofs[atom] in failed
        ]

    def close(self, failed: Mapping[str, Sequence[str]]) -> None:
        """Retient les atomes communs aux deux `caps`, moins ceux dont `failed` nomme le hook."""
        self.withdrawn = self.withdrawals(failed)
        self.active_atoms = sorted(self._common_atoms() - {item["atom"] for item in self.withdrawn})

    def detail(self, failed: Mapping[str, Sequence[str]]) -> str:
        """Détail de l'étape `contract` (D17) : dès le lobby, il annonce la table qui sera jouée."""
        if self.closed:
            summary = f"atomes actifs : {', '.join(self.active_atoms)}"
            retired = [item["atom"] for item in self.withdrawn]
            return f"{summary} ; retirés : {', '.join(retired)}" if retired else summary
        return " ; ".join(
            f"{atom} sera retiré : {WITHDRAWAL_REASON}"
            for atom, hook in sorted(self.proofs.items())
            if hook in failed
        )


def _feed_line(
    record: Mapping[str, Any], *, count_vehicle_kills: bool = False
) -> tuple[str, str, dict[str, Any]] | None:
    """Rend le texte, le camp et le fait d'une ligne du fil de match, `None` si elle n'y figure pas.

    Le fait (`what`) nomme ce qui s'est passé sans phrase : la page en tire une ligne lisible,
    avec les pseudos ; le texte reste, pour les logs et pour un fait qu'elle ne connaît pas.
    """
    data, side = record["data"], record["side"]
    if record["type"] == COMMAND:
        command = data[COMMAND]
        units = f" × {command['n']}" if "n" in command else ""
        what = {"command": command["kind"], "to": side}
        if "n" in command:
            what["n"] = command["n"]
        return f"{command['kind']}{units} vers {side}", side, what
    if record["type"] == EVENT and side is not None and data["kind"] not in (BEAT, CAPS, HOOK_SEEN):
        if excluded_vehicle_kill(data, count_vehicle_kills):
            return None
        return f"{side} : {data['kind']}", side, {"event": data["kind"], "by": side}
    return None


class _Probe(NamedTuple):
    """`probe_spawn` d'un camp : `cause` dit pourquoi elle a échoué."""

    seq: int
    deadline_ms: int
    status: str = UNKNOWN
    cause: str = ""
    # Posé par un refus passager : l'essai suivant part à cet instant, dans le même délai.
    retry_ms: int | None = None


class _Refusal(NamedTuple):
    """Arrêt du lancement : l'étape à mettre en `error` et le message."""

    step: str
    message: str


class MatchSecrets(NamedTuple):
    """Secrets d'un match, tirés par le moteur avant `RealMatch` : voir `Engine._guarded`."""

    admin_password: str
    rcon_password: str


class RealMatch:
    """Un lancement réel, de la préparation à l'arrêt, dans l'ordre de D23.

    Le constructeur tire `match_id` et arme le `Redactor` sur `secrets` : la passe de
    création écrit déjà `server_X.log`. `on_status` suit `ServerPair` ; `stop` est l'événement
    d'annulation du moteur. `shutdown` est le seul chemin d'arrêt : `cancel`, erreur et fin.
    `on_state` applique une modification à l'état du moteur, sous son verrou.

    `_core` naît à l'entrée en `running` : c'est lui qui journalise alors tout ce qui compte
    pour le rejeu. `result` reste nul jusqu'à l'écriture de `match_end`.

    Une relance en match tourne sur son propre fil, qui ne touche que le serveur : son issue
    revient par `_relaunched`, que `pump` lit, seul à parler au cœur et aux canaux.
    `_relaunch_lock` ordonne le `start` de ce fil et `shutdown` : aucun serveur ne part
    une fois l'arrêt engagé.

    Ce que le mod écrit est une sortie de serveur comme une autre : `_poll_out` l'expurge
    à la lecture, avant le journal, le cœur et l'état.

    Deux horloges, sans mélange. `monotonic` cadence tout ce qui se mesure en durée : `now_ms`,
    les ticks, le décompte, le silence, l'absence et les délais d'`ack`. `clock`, l'heure
    murale, date le journal et donne `t0_ms`, seul repère commun avec le `t_ms` du mod. Un
    saut de l'heure murale ne touche ainsi ni le rythme ni les minuteries.
    """

    def __init__(
        self,
        config: Mapping[str, Any],
        table: Mapping[str, Any],
        *,
        secrets: MatchSecrets,
        runtime: Mapping[str, Any],
        effects: Mapping[str, Any],
        zomboid_dir: Path,
        pz_dir: str | os.PathLike[str],
        matches_dir: Path,
        clock: Callable[[], float],
        stop: threading.Event,
        server_factory: Callable[..., ServerProcess],
        on_status: Callable[[str, str, str], None],
        on_state: Callable[[Callable[[MatchState], None]], None],
        proofs: HookProofs,
        mod_print: str | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        announcer: MatchAnnouncer | None = None,
    ) -> None:
        self.config = config
        self.table = table
        # Annonces en jeu : jamais requises, jamais attendues. `None` : le match n'en fait pas.
        self._announcer = announcer
        self.preset_hash = rules_hash(table)
        # Seule source de vérité : le cœur la joue, `rules_hash` en dérive, l'UI la publie.
        # Le lobby la suit au fil des échecs connus ; `_close_window` la fige avant le décompte.
        self._played_table: Mapping[str, Any] = table
        self.runtime = runtime
        self.effects = effects
        self.zomboid_dir = zomboid_dir
        self.match_id = uuid.uuid4().hex
        self.match_dir = matches_dir / self.match_id
        self.match_dir.mkdir(parents=True)
        self._rcon_password = secrets.rcon_password
        self.redactor = Redactor(secrets)
        self.poll_s = runtime["tick_ms"] / MS_PER_S
        self._clock = clock
        self._monotonic = monotonic
        # Ce qui sépare `now_ms` de l'échelle de `t0_ms`, fixé une fois à l'entrée en `running`.
        self._t0_shift_ms = 0
        self._stop = stop
        self._on_status = on_status
        self._on_state = on_state
        self.window = ContractWindow(effects)
        self._proofs = proofs
        self._mod_print = mod_print
        # Échecs constatés pour ce build et ce mod, relus une fois les `caps` connus.
        self._failed_hooks: dict[str, list[str]] | None = None
        self._proven_hooks: set[str] = set()
        self._disabled_rules: list[str] = []
        self.players: dict[str, str | None] = dict.fromkeys(SIDES)
        self._world_backup: Path | None = None
        # Nom de connexion lié à chaque camp, pour tout le match, relances comprises.
        self._unbound_deaths: dict[str, dict[str, Mapping[str, Any]]] = {s: {} for s in SIDES}
        self._identities: dict[str, str] = {}
        self._refused_players: set[tuple[str, str]] = set()
        self._lost_lines = 0
        self._probes: dict[str, _Probe] = {}
        self._last_cmd_seq = FIRST_CMD_FLOOR
        self._countdown_end_ms: int | None = None
        self._start_lobby: str | None = None
        self._start_wait_reason: str | None = None
        # Entrées lues au seuil de running, conservées jusqu'au relevé complet de out.
        # Contrôles et atomes partagent l'ordre de lecture, même si le départ est refusé.
        self._boundary_inputs: list[tuple[str, Any, Any]] | None = None
        self._core: MatchCore | None = None
        # Morts lues avant `running` : le cœur, qui n'existait pas, les reçoit à sa naissance.
        self._early_deaths: list[Mapping[str, Any]] = []
        self.result: Mapping[str, Any] | None = None
        self._attribution: str | None = None
        # Instants de réception : `t_ms` date les événements, jamais l'absence (D13).
        self._beat_ms: dict[str, int] = {}
        self._seen_ms: dict[str, int] = {}
        self._suspects: set[str] = set()
        self._first_age: dict[str, float] = {}
        self._last_age: dict[str, float] = {}
        # Écart d'âge A − B acquis avant les relances, et camps sans repère depuis la leur.
        self._banked_gap = 0.0
        self._rebasing: set[str] = set()
        # Camps sans joueur ou muets : leur monde est figé (`PauseEmpty=true`), dérive suspendue.
        self._paused: set[str] = set()
        self._drift_s: float | None = None
        self._threats: deque[float] = deque()
        # Commandes écrites sans `cmd_result` lu : ce qu'un redémarrage rendrait perdu.
        self._unresolved: dict[str, set[int]] = {side: set() for side in SIDES}
        self._restarts = dict.fromkeys(SIDES, 0)
        # P9F32 : connexions dont une détection anti-triche journalisée a déjà été reprise.
        self._anticheat_seen: set[str] = set()
        # Camps en relance ou perdus : ni sortie, ni silence, ni absence n'y sont jugés.
        self._unavailable: set[str] = set()
        self._deferred_exits: set[str] = set()
        # Fin de l'attente du tampon du mod, posée quand une conclusion devient due.
        self._settle_end_ms: int | None = None
        self._conclusion_aimed = False
        self._relaunched: queue.SimpleQueue[tuple[str, str | None]] = queue.SimpleQueue()
        self._relaunch_lock = threading.Lock()
        self._closing = threading.Event()
        cfg = {
            **runtime,
            "pz_dir": pz_dir,
            "zomboid_dir": zomboid_dir,
            "admin_password": secrets.admin_password,
            "rcon_password": self._rcon_password,
        }
        servers = {
            side: server_factory(side, cfg, self.match_dir, self.redactor) for side in SIDES
        }
        self.pair = ServerPair(servers, runtime, self._publish_status)
        self._store = SnapshotStore(zomboid_dir, ports=runtime["ports"], policy=runtime)
        lua_dir = zomboid_dir / MOD_STORAGE_DIR
        self._lua_dir = lua_dir
        self._channels = {
            side: CommandChannel(side, lua_dir, clock=monotonic, policy=runtime) for side in SIDES
        }
        self._readers = {
            side: OutReader(channel.out_path, side, effects)
            for side, channel in self._channels.items()
        }
        self._journal: Journal | None = None
        self._shutdown_lock = threading.Lock()
        self._stopped: bool | None = None
        # P9F22 : l'annonceur écrit ses commandes `announce` dans `in`, et parle au lobby.
        self._announce(
            lambda announcer: announcer.attach(self._queue_announce, self._announce_in_chat)
        )

    @property
    def rules_hash(self) -> str:
        """Le hash de la table jouée : il ne se stocke pas, donc ne peut pas s'en écarter."""
        return rules_hash(self._played_table)

    def prepare(self) -> None:
        """Amène les mondes à leur origine, rejoue la préparation, ouvre le journal.

        Le second `_prepare_launch` efface aussi ce que la passe de création a laissé :
        `caps`, `out` et toute réécriture du `.ini` par PZ. Les serveurs sont alors arrêtés.
        """
        reset = self._reset_worlds() if self._settings.get("monde_neuf") else None
        prepare_worlds(self.pair, self._store, prepare_launch=self._prepare_launch)
        # Seul le démarrage du duel reçoit l'arme, jamais la création des mondes ni une relance.
        self._prepare_launch(start_weapon=self.table.get("start_weapon"))
        self._journal = Journal(self.match_dir, lambda: self._clock() * MS_PER_S)
        self._journal.write(
            "match_start",
            {
                "match_id": self.match_id,
                "build": build_id(),
                "preset": self.table,
                # La table jouée n'est connue qu'à `table_sealed` : il faut les `caps` pour la dire.
                "preset_hash": self.preset_hash,
                "ports": self.runtime["ports"],
                "protocol": PROTOCOL_VERSION,
                "runtime": self.runtime,
                "effects": self.effects,
                "duration_s": self.config["duration_s"],
                "day_length": self.config["day_length"],
                # P9F15 : les réglages reçus, contrôlés, et ce qu'ils écrivent dans le sandbox.
                "settings": self.config.get("settings"),
                "sandbox": self._sandbox,
            },
        )
        if reset is not None:
            # Gardé comme le reste : l'effacement est déjà dans les logs de la page.
            self._write_safely(WORLD_RESET, reset, None, None)

    @property
    def _settings(self) -> Mapping[str, Any]:
        return self.config.get("settings") or {}

    @property
    def _sandbox(self) -> dict[str, Any]:
        """Clés de `SandboxVars` posées par les réglages, verrous compris ; vide sans réglages."""
        return dict(self.config.get("sandbox") or {})

    def _reset_worlds(self) -> dict[str, Any]:
        """« Monde neuf » : rien ne s'efface sous un serveur, et l'effacement se dit (P9F15)."""
        running = [side for side, server in self.pair.servers.items() if server.running]
        if running:
            raise SnapshotError(f"monde neuf refusé : serveur {', '.join(running)} en marche")
        try:
            reset = reset_worlds(self.zomboid_dir, SIDES)
        except OSError as exc:
            raise SnapshotError(f"monde neuf impossible : {exc}") from exc
        gone = [item for item in reset["removed"] if item["existed"]]
        lines = [f"monde neuf : {item['path']} mis de côté ({item['bytes']} octets)" for item in gone]
        if reset["backup"]:
            self._world_backup = Path(reset["backup"])
            lines.append(f"copie avant validation du contrat : {self._world_backup}")
        if not gone:
            lines = ["monde neuf : aucun monde ni snapshot à effacer"]
        LOGGER.info("; ".join(lines))

        def change(state: MatchState) -> None:
            for line in lines:
                state.log(line, "warn")

        self._on_state(change)
        return reset

    def commit_worlds(self) -> None:
        """Ne supprimer que la copie de cette tentative, une fois les deux serveurs validés."""
        if self._world_backup is not None:
            try:
                shutil.rmtree(self._world_backup)
            except OSError as exc:
                LOGGER.warning("ancienne sauvegarde conservée dans %s : %s", self._world_backup, exc)
            self._world_backup = None

    def _prepare_launch(self, *, start_weapon: str | None = None) -> bool:
        """Idempotent, mêmes secrets à chaque appel, et jamais avec un serveur en marche.

        Un `SandboxVars` absent n'existe pas encore : PZ le crée à son premier départ. Rend
        alors `False`, et `prepare_worlds` amorce les fichiers avant de créer les mondes,
        qui naissent ainsi réglés. S'il manque encore au lancement du match, le contrat refuse.
        """
        complete = True
        server_dir = self.zomboid_dir / SERVER_DIR
        passwords = {
            HOST_SIDE: self.config["host_password"],
            GUEST_SIDE: self.config["password"],
        }
        self._lua_dir.mkdir(parents=True, exist_ok=True)
        for side, channel in self._channels.items():
            name = server_name(side)
            ports = self.runtime["ports"][side]
            managed = {
                "DefaultPort": ports["game"],
                "UDPPort": ports["udp"],
                "RCONPort": ports["rcon"],
                "RCONPassword": self._rcon_password,
                "Password": passwords[side],
                "Mods": mods_setting(self.table),
                **self.runtime["managed_ini"],
            }
            write_ini(server_dir / f"{name}.ini", managed, policy=self.runtime)
            try:
                write_sandbox(
                    server_dir / f"{name}_SandboxVars.lua",
                    self.config["day_length"],
                    {**self.runtime["sandbox_start"], **self._sandbox},
                    policy=self.runtime,
                )
            except FileNotFoundError:
                complete = False
            channel.write_session(
                self.match_id, FIRST_BOOT, FIRST_CMD_FLOOR, start_weapon=start_weapon
            )
            channel.reset()
        return complete

    def launch(self) -> bool:
        """Démarre les serveurs du match ; rend faux sur échec (`pair.failure`) ou annulation."""
        return self.pair.start() and self.pair.wait_ready()

    def wait_caps(self) -> dict[str, Mapping[str, Any] | None]:
        """Lit `out` jusqu'aux `caps` des deux camps, `contract_timeout_s`, annulation ou panne."""
        deadline = time.monotonic() + self.runtime["contract_timeout_s"]
        while True:
            self._poll_out(self._now_ms())
            done = len(self.window.caps) == len(SIDES)
            if done or time.monotonic() >= deadline or self._any_exited():
                break
            if self._stop.wait(self.poll_s):
                break
        return {side: self.window.caps.get(side) for side in SIDES}

    def pump(self, now_ms: int) -> str | None:
        """Une passe à l'instant monotone `now_ms` ; rend le motif d'un arrêt, `result` dit la fin.

        Seul ce fil écrit sur les canaux. L'absence de heartbeat n'est une panne qu'en
        `running` : un serveur vide bat toutes les 10 s, mais rien n'exige ce `beat` avant la
        première connexion. Au seuil de `running`, tout `out` est relevé avant de décider.
        Les entrées attendent cette décision : elles atteignent le tick 0 si le départ passe,
        ou restent dans leur ordre d'origine au journal d'avant-match sinon.

        Les sorties se relèvent avant cette lecture, qui devient la dernière de ce serveur :
        relevées après, un `cmd_result` écrit juste avant la sortie resterait non lu, et sa
        commande deviendrait un faux `lost_on_restart`.

        Une passe lit un budget borné de `out`. Tant qu'il reste du retard, rien ne se juge sur
        ce relevé partiel : les passes suivantes finissent la lecture, puis tranchent. Une fin
        de match se juge en plus sur un repère pris une fois le tampon du mod retombé.
        """
        exited = self._exited_sides()
        if exited and self._core is None:
            return self.lost_server()
        if self._countdown_over(now_ms) and self._boundary_inputs is None:
            self._boundary_inputs = []
        for side in exited:
            self._readers[side].aim_at_end()
        self._poll_out(now_ms)
        if self._core is None:
            # Avant running, un silence suspend la présence sans déclarer une panne.
            self._expire_presence(now_ms)
        self._announce(lambda announcer: announcer.poll())
        refusal = None
        published = False
        if self._core is None:
            # Au seuil, réconcilie les présences avant la garde de running.
            # Au lobby, _advance publie après les sondes et la clôture du contrat.
            if self._countdown_over(now_ms) and not self._reading_behind():
                self._publish(now_ms)
                published = True
                refusal = self._enter_running(now_ms)
                self._flush_boundary_inputs()
        if self._core is not None:
            self._settle_conclusion(now_ms)
            self._pump_match(now_ms, exited)
            return None
        self._poll_acks()
        if published and self._countdown_end_ms is not None:
            self._tick_countdown(max(0, self._countdown_end_ms - now_ms))
        elif not published:
            if not self._reading_behind():
                refusal = self._advance(now_ms)
            else:
                self._publish(now_ms)
        self._announce(lambda announcer: announcer.waiting(now_ms, dict(self.players)))
        if refusal is None:
            return None
        self._on_state(lambda state: state.set_step(refusal.step, STATUS_ERROR, refusal.message))
        return refusal.message

    def _countdown_over(self, now_ms: int) -> bool:
        end_ms = self._countdown_end_ms
        return self._core is None and end_ms is not None and now_ms >= end_ms

    def _expire_presence(self, now_ms: int) -> None:
        timeout_ms = self.runtime["beat_timeout_s"] * MS_PER_S
        for side in SIDES:
            if self.players[side] and now_ms - self._beat_ms[side] >= timeout_ms:
                self.players[side] = None

    def _start_allowed(self, state: MatchState, phase: str) -> bool:
        """Revérifier après les éventuelles entrées-sorties lentes de la garde."""
        self._expire_presence(self._now_ms())
        return bool(
            not self._stop.is_set() and state.phase == phase
            and state.match_id == self.match_id
            and self._start_lobby is not None and state.start.lobby_id == self._start_lobby
            and all(self.players.values()) and all(state.players.values())
            and state.start.start_eligible() and self.window.closed and self._probes_resolved()
        )

    def _start_refusal(self) -> _Refusal | None:
        if failures := self.verify(self.window.caps):
            return _Refusal(STEP_CONTRACT, "contrat refusé : " + " ; ".join(failures))
        return self._failed_probes(self._now_ms()) or self._rules_refusal()

    def _wait_for_start(self, state: MatchState, reason: str) -> None:
        """Dit une attente une seule fois, jusqu'à sa résolution ou un nouveau motif."""
        if (
            not self._stop.is_set() and state.phase in ("lobby", "countdown")
            and state.match_id == self.match_id
            and self._start_lobby is not None and state.start.lobby_id == self._start_lobby
            and self._start_wait_reason != reason
        ):
            state.log(reason, "warn")
            state.set_step(STEP_LOBBY, "running", reason)
            self._start_wait_reason = reason

    def _enter_running(self, now_ms: int) -> _Refusal | None:
        """Engage running sous verrou, puis ouvre son journal et son cœur hors verrou.

        La décision est atomique avec cancel et l'identité du lobby. Aucun fsync ni création
        de cœur ne retient le verrou de /api/state. Les entrées du seuil vont au tick 0.
        """
        if refusal := self._start_refusal():
            return refusal
        t0_ms = int(self._clock() * MS_PER_S)
        duration_s = self.config["duration_s"]
        entered = False
        blocked = None

        def change(state: MatchState) -> None:
            nonlocal entered, blocked
            if not self._start_allowed(state, "countdown"):
                if self._stop.is_set():
                    return
                if (state.match_id != self.match_id or state.phase != "countdown"
                        or state.start.lobby_id != self._start_lobby or not state.start.go):
                    blocked = _Refusal(STEP_LOBBY, "départ abandonné : lobby remplacé ou autorisation révoquée")
                elif not (
                    all(self.players.values()) and all(state.players.values())
                    and all(state.start.connected.values())
                ):
                    self._wait_for_start(state, "départ en attente : présence des deux joueurs requise")
                else:
                    blocked = _Refusal(STEP_LOBBY, "départ abandonné : conditions de départ non satisfaites")
                return
            entered = True
            self._start_wait_reason = None
            state.phase = "running"
            state.started_at = t0_ms / MS_PER_S
            state.clock = {"remaining_s": duration_s, "drift_s": None}
            state.log("match lancé")
            state.event("le duel commence")

        self._on_state(change)
        if not entered:
            return blocked
        self._t0_shift_ms = t0_ms - now_ms
        self._journal.write("state", {"phase": "running", "t0_ms": t0_ms}, None, FIRST_MT)
        self._core = MatchCore(self._played_table, self.runtime, self.effects, t0_ms, duration_s)
        self._core.reserve_seq(self._last_cmd_seq)
        for event in self._early_deaths:
            self._core.submit_event(event)
        self._announce(
            lambda announcer: announcer.started(self._names(), duration_s, self._played_table)
        )
        return None

    def _record_input(self, event: Mapping[str, Any], now_ms: int) -> None:
        if self._core is not None:
            self._core.submit_event(event)
        elif event["kind"] == PLAYER_DEATH and event["side"] is not None:
            self._take_early_death(event, now_ms)
        else:
            self._write_safely(
                CMD_RESULT if event["kind"] == CMD_RESULT else EVENT, event, event["side"], None
            )

    def _flush_boundary_inputs(self) -> None:
        pending = self._boundary_inputs
        self._boundary_inputs = None
        for kind, item, now_ms in pending or ():
            if kind == "event":
                self._record_input(item, now_ms)
            else:
                self._record_anomalies([item])

    def _names(self) -> dict[str, str | None]:
        """Le nom de chaque camp pour les annonces : celui lié au camp, même une fois parti.

        `players` dit qui est là maintenant ; un joueur mort ou déconnecté n'y est plus, et la
        fin doit encore le nommer à son adversaire.
        """
        return {side: self.players[side] or self._identities.get(side) for side in SIDES}

    def _announce(self, say: Callable[[MatchAnnouncer], None]) -> None:
        """Passe une annonce en jeu ; une panne d'annonce ne touche jamais au match."""
        if self._announcer is None:
            return
        try:
            say(self._announcer)
        except Exception as exc:
            LOGGER.warning("annonce en jeu : %s", self.redactor.redact_exception(exc))

    def _queue_announce(self, side: str, command: Mapping[str, Any]) -> None:
        """Ajoute une commande `announce` à `in`, la file de commandes du camp (P9F22).

        Elle passe à côté de `CommandChannel.write` : son `seq` vient du compteur des annonces,
        pas de celui du match, et rien ne l'attend — ni acquittement, ni `cmd_timeout`, ni
        ligne de journal. Même fil que les autres écritures de `in`, donc aucune ligne mêlée.
        Si `in` est vidé avant que le mod ne la lise, elle est perdue : l'annonceur la réécrit
        une fois. Un camp en relance ne reçoit rien : son `in` va être vidé.
        """
        if side in self._unavailable:
            return
        line = dump_line(parse_command(command, self.effects))
        with open(self._channels[side].in_path, "ab") as handle:
            handle.write(line)

    def _announce_in_chat(self, side: str, reason: str) -> None:
        """Dit au lobby que les annonces d'un camp n'iront que dans le chat, et pourquoi."""
        message = (
            f"camp {side} : annonces en jeu dans le chat seulement ({self.redactor.redact(reason)}) "
            "— pas de texte à l'écran, le joueur ne les verra qu'en ouvrant le chat"
        )
        self._on_state(lambda state: state.log(message, "warn"))

    def _announce_channels(self) -> dict[str, Any]:
        """Par camp, le canal des annonces (`hud` ou `chat`) et sa raison ; vide sans annonces."""
        if self._announcer is None:
            return {}
        try:
            return self._announcer.channels()
        except Exception as exc:
            LOGGER.warning("annonce en jeu : %s", self.redactor.redact_exception(exc))
            return {}

    def end_notice(self, wait: Callable[[float], Any]) -> None:
        """Laisse au joueur le temps de lire la fin avant que son serveur ne s'arrête.

        Sans match jugé, ou si aucune annonce n'est jamais arrivée, personne ne lit : rien
        n'attend. `wait` est celui de l'annulation : `Quit` ou `cancel` coupent court.

        `pump` ne tourne plus une fois le match jugé. Tant qu'une annonce en texte flottant
        attend sa réponse, le préavis la suit donc lui-même, passe par passe : la fin, effacée
        de `in` par la troncature de la passe qui a conclu, est réécrite à son échéance, et un
        `no_hud_api` la renvoie par le secours. Ce suivi tient dans le préavis, jamais au-delà.
        """
        if self._announcer is None or self.result is None:
            return
        notice_s = self._announcer.end_notice_s

        def notice(announcer: MatchAnnouncer) -> None:
            read = announcer.flush(END_FLUSH_S)
            left = notice_s
            followed = False
            while left > 0 and announcer.pending():
                step = min(self.poll_s, left)
                if wait(step):
                    return
                left -= step
                self._follow_announces()
                followed = True
            if followed:
                # Une annonce a pu repartir par le secours, ou être enfin lue.
                read = announcer.flush(END_FLUSH_S)
            if read and left > 0:
                wait(left)

        self._announce(notice)

    def _follow_announces(self) -> None:
        """Une passe d'annonces après la fin : lit leurs réponses dans `out`, puis réécrit le dû.

        Le match est jugé et son journal clos par `match_end` : de `out`, seuls les
        `cmd_result` d'annonce sont pris. Le reste n'a plus de lecteur, comme avant ce suivi —
        ni journal, ni cœur, ni anomalie. Une panne de lecture se tait : une annonce perdue
        n'est jamais une panne.
        """
        for side, reader in self._readers.items():
            try:
                passes = list(reader.drain())
            except OSError as exc:
                LOGGER.warning("annonce en jeu : %s", self.redactor.redact_exception(exc))
                continue
            for events, _anomalies in passes:
                for event in events:
                    data = event["data"]
                    if event["kind"] == CMD_RESULT and data.get(ANNOUNCE_KIND) is True:
                        self._announcer.on_result(side, _redacted(self.redactor, data))
        self._announcer.poll()

    def _settle_conclusion(self, now_ms: int) -> None:
        """Laisse retomber le tampon du mod, puis relit `out` à sa fin, une seule fois par fin due.

        Le mod vide `out` par lots, sans accord entre A et B : un fait plus ancien que la
        conclusion peut n'être pas encore écrit. Le repère se prend donc une fois l'attente
        finie. Un repère de plus laisserait un écrivain retenir la fin : celui-ci ne bouge plus,
        sauf si la fin s'efface (`_judged_tick`) : la suivante aura sa propre attente.
        """
        if self._conclusion_aimed:
            return
        if self._settle_end_ms is None:
            if not self._core.conclusion_due(now_ms + self._t0_shift_ms):
                return
            self._begin_settle(now_ms)
        if now_ms < self._settle_end_ms:
            return
        self._conclusion_aimed = True
        for reader in self._readers.values():
            reader.aim_at_end()
        self._poll_out(now_ms)

    def _begin_settle(self, now_ms: int) -> None:
        if self._settle_end_ms is None:
            self._settle_end_ms = now_ms + self.runtime["conclusion_settle_ms"]

    def _settling(self) -> bool:
        return self._settle_end_ms is not None and not self._conclusion_aimed

    def _pump_match(self, now_ms: int, exited: Sequence[str]) -> None:
        """Juge l'instant, avance le cœur, puis écrit ce qu'il rend : le tick reste son ordre.

        `out` est déjà lu : une fin soumise ici passe après les événements de son tick.
        En retard de lecture, ou le temps que le tampon du mod retombe, sorties et fins attendent,
        et une sortie reste relevée à la passe suivante. Les ticks ordinaires continuent : ils vident la file du cœur à chaque tour,
        et ce qui arrive après son tick s'y journalise en `late_event`. Rien ne part vers un
        serveur sorti : seul le bilan de ses commandes attend la fin de sa lecture.
        """
        self._take_relaunches(now_ms)
        core_ms = now_ms + self._t0_shift_ms
        if self._reading_behind() or self._settling():
            self._defer_commands_to(exited)
            records = self._core.advance_short_of_end(core_ms)
        else:
            records = self._judged_tick(now_ms, core_ms, exited)
        self._write_records(records)
        self._poll_acks()
        self._publish(now_ms)
        self._publish_match(records)

    def _judged_tick(
        self, now_ms: int, core_ms: int, exited: Sequence[str]
    ) -> list[dict[str, Any]]:
        for side in exited:
            self._on_server_exit(side)
        self._watch_beats(now_ms)
        end = self._drift_end() or self._absence_end(now_ms)
        if end is not None:
            if not self._conclusion_aimed:
                self._begin_settle(now_ms)
                return self._core.advance_short_of_end(core_ms)
            self._core.submit_end(end)
        records = self._core.advance(core_ms)
        if end is None and not self._core.conclusion_due(core_ms):
            # Le joueur absent est revenu pendant l'attente : la fin attendue n'existe plus.
            self._settle_end_ms = None
            self._conclusion_aimed = False
        return records

    def _defer_commands_to(self, exited: Sequence[str]) -> None:
        """Passe en relance, pour le cœur et le journal, les camps sortis pas encore relevés."""
        for side in exited:
            if side not in self._deferred_exits:
                self._deferred_exits.add(side)
                self._core.submit_state(side, RESTARTING)

    def _reading_behind(self) -> bool:
        return any(reader.behind for reader in self._readers.values())

    def _exited_sides(self) -> list[str]:
        return [
            side
            for side, server in self.pair.servers.items()
            if side not in self._unavailable and server.exited_unexpectedly()
        ]

    def _on_server_exit(self, side: str) -> None:
        """Applique la procédure de redémarrage, ou perd le serveur au-delà du plafond.

        `out` a été lu après la sortie : `_unresolved` ne garde que de vraies pertes. L'âge
        retiré suspend la dérive : voir `_track_age` pour sa reprise.
        """
        server = self.pair.servers[side]
        cause = f"sortie inattendue, code {server.exit_code}"
        self._unavailable.add(side)
        if self._restarts[side] >= self.runtime["max_server_restarts"]:
            self._lose_server(side, cause)
            return
        self._restarts[side] += 1
        try:
            lost = self._channels[side].prepare_restart(sorted(self._unresolved[side]))
        except OSError as exc:
            # Sans `in` vidé ni session neuve, relancer pourrait rejouer une commande.
            detail = self.redactor.redact_exception(exc)
            self._lose_server(side, f"{cause}, relance impossible : {detail}")
            return
        self._unresolved[side].clear()
        self._suspects.discard(side)
        self.players[side] = None
        self._bank_drift()
        self._last_age.pop(side, None)
        self._rebasing.add(side)
        self._on_status(side, RESTARTING, self._server_detail(side, cause))
        if side in self._deferred_exits:
            self._deferred_exits.discard(side)
        else:
            self._core.submit_state(side, RESTARTING)
        for anomaly in lost:
            self._core.submit_lost(anomaly.data["seq"])
        message = f"serveur {side} : {cause}, relance du même monde"

        def change(state: MatchState) -> None:
            state.log(message, "warn")
            state.event(message, side)

        self._on_state(change)
        threading.Thread(
            target=self._relaunch, args=(side,), name=f"duel-relaunch-{side}", daemon=True
        ).start()

    def _lose_server(self, side: str, cause: str) -> None:
        self._on_status(side, STATUS_ERROR, self._server_detail(side, cause))
        reason = f"serveur {side} perdu : {cause}"
        self._core.submit_end({"outcome": OUTCOME_INVALIDATED, "winner": None, "reason": reason})

    def _transport_failed(self, step: str, exc: OSError) -> None:
        """Clôt un match invalidé sur une panne de fichier : `match_end` ferme le journal.

        Le cœur tient le score : laisser l'erreur remonter le perdrait avec le match. Avant
        `running`, il n'y a rien à conclure, et l'erreur reste une panne de lancement.
        """
        if self._core is None:
            raise exc
        reason = f"transport en panne ({step}) : {self.redactor.redact_exception(exc)}"
        self._core.submit_end({"outcome": OUTCOME_INVALIDATED, "winner": None, "reason": reason})

    def _server_detail(self, side: str, cause: str) -> str:
        return "\n".join([f"serveur {side} : {cause}", *self.pair.servers[side].log_tail()])

    def _relaunch(self, side: str) -> None:
        """Corps du fil de relance : rien de ce qui dure ne doit retenir `pump`."""
        try:
            failure = self._restart_server(side)
        except Exception as exc:
            # Un fil mort en silence laisserait le camp en relance jusqu'à la fin du match.
            failure = f"relance impossible ({self.redactor.redact_exception(exc)})"
        if not self._closing.is_set():
            self._relaunched.put((side, failure))

    def _restart_server(self, side: str) -> str | None:
        """Relance le même monde et attend sa disponibilité ; rend le motif d'un échec.

        Le script parti, son `java` peut lui survivre : `stop` vide le groupe, que `start`
        refuserait. Une sortie pendant la relance est la deuxième sortie du serveur.
        """
        server = self.pair.servers[side]
        if not server.stop():
            return "relance impossible : des processus de l'ancien serveur subsistent"
        with self._relaunch_lock:
            if self._closing.is_set():
                return None
            server.start()
        timeout_s = self.runtime["server_start_timeout_s"]
        deadline = time.monotonic() + timeout_s
        while not self._closing.wait(self.poll_s):
            if server.exit_code is not None:
                return f"sortie inattendue pendant la relance, code {server.exit_code}"
            if server.ini_failure:
                return server.ini_failure
            if server.ready:
                return None
            if time.monotonic() >= deadline:
                return f"pas de disponibilité après {timeout_s} s"
        return None

    def _take_relaunches(self, now_ms: int) -> None:
        """Reçoit l'issue des relances : la grâce et le silence repartent de zéro à `up`."""
        while True:
            try:
                side, failure = self._relaunched.get_nowait()
            except queue.Empty:
                return
            if failure is not None:
                self._lose_server(side, failure)
                continue
            self._unavailable.discard(side)
            self._beat_ms[side] = self._seen_ms[side] = now_ms
            self._on_status(side, STATUS_UP, "serveur relancé")
            self._core.submit_state(side, STATUS_UP)

    def _watch_beats(self, now_ms: int) -> None:
        """Passe `suspect` un camp muet depuis `beat_timeout_s`, et `up` un camp revenu."""
        timeout_ms = self.runtime["beat_timeout_s"] * MS_PER_S
        for side in SIDES:
            if side in self._unavailable:
                continue
            silent = now_ms - self._beat_ms[side] >= timeout_ms
            if silent == (side in self._suspects):
                continue
            if silent:
                self._suspects.add(side)
                self.players[side] = None
                self._suspend_drift(side)
                status, detail = STATUS_SUSPECT, f"aucun heartbeat depuis {timeout_ms // MS_PER_S} s"
            else:
                self._suspects.discard(side)
                status, detail = STATUS_UP, "heartbeat revenu"
            self._on_status(side, status, detail)
            self._core.submit_state(side, status)

    def _absence_end(self, now_ms: int) -> dict[str, Any] | None:
        """Rend la fin due à une absence, comptée depuis le dernier heartbeat du joueur.

        Un camp en relance n'est pas jugé : sa grâce reste suspendue jusqu'à son retour.
        """
        grace_s = self.table["disconnect_grace_s"]
        absent = [
            side
            for side in SIDES
            if side not in self._unavailable
            and now_ms - self._seen_ms[side] >= grace_s * MS_PER_S
        ]
        if not absent:
            return None
        if len(absent) == len(SIDES):
            reason = f"les deux joueurs absents depuis {grace_s} s"
            return {"outcome": OUTCOME_INVALIDATED, "winner": None, "reason": reason}
        [side] = absent
        winner = next(other for other in SIDES if other != side)
        reason = f"forfait du camp {side}, absent depuis {grace_s} s"
        return {"outcome": OUTCOME_FORFEIT, "winner": winner, "reason": reason}

    def _drift_end(self) -> dict[str, Any] | None:
        """Recalcule la dérive en secondes réelles et rend la fin due à son dépassement.

        Elle compare les avances depuis le repère courant, plus l'écart acquis avant les
        relances, une fois `out` lu des deux côtés : A est lu avant B, et juger entre les
        deux prendrait un retard de lecture pour une dérive. L'arrondi précède la
        comparaison : `(3 + 1,6) − 3` vaut 1,5999… et le seuil est strict. Un camp en
        relance n'est pas jugé, même s'il tique déjà : il n'est pas encore disponible.
        """
        if self._unavailable or len(self._last_age) < len(SIDES):
            return None
        gap = self._age_gap() + self._banked_gap
        minutes = self.runtime["day_length_minutes"][str(self.config["day_length"])]
        scale = minutes * self.runtime["drift_factor"]
        self._drift_s = round(gap * scale, DRIFT_DIGITS)
        limit_s = self.runtime["max_drift_s"]
        if abs(self._drift_s) <= limit_s:
            return None
        reason = f"dérive de {self._drift_s} s, au-delà de {limit_s} s"
        return {"outcome": OUTCOME_INVALIDATED, "winner": None, "reason": reason}

    def _age_gap(self) -> float:
        first, second = (self._last_age[s] - self._first_age[s] for s in SIDES)
        return first - second

    def _bank_drift(self) -> None:
        """Met de côté l'écart mesuré avant une relance : le repère va changer, pas lui."""
        if len(self._last_age) == len(SIDES):
            self._banked_gap += self._age_gap()

    def _suspend_drift(self, side: str) -> None:
        """Suspend la dérive d'un camp sans joueur : `PauseEmpty=true` fige son monde.

        L'autre monde continue de tourner : comparer leurs âges compterait l'absence comme
        dérive, et la dérive finirait le match avant la grâce de reconnexion. L'écart acquis
        est mis de côté, comme pour une relance, et un repère neuf s'ouvre au retour du
        joueur. L'absence reste jugée par `_absence_end`, depuis le dernier joueur vu.
        """
        if not self._drift_open() or side in self._paused:
            return
        self._paused.add(side)
        self._bank_drift()
        self._last_age.pop(side, None)

    def _drift_open(self) -> bool:
        """Ouvre le repère à running ; l’attente et le décompte ne sont pas du match."""
        return self._core is not None

    def _track_age(self, side: str, age: float) -> None:
        """Suit l'âge du monde d'un camp, et repose le repère au retour d'une relance.

        Le monde relancé a perdu son temps d'arrêt et repart de sa dernière sauvegarde : son
        âge ne se compare plus à l'ancien repère. Son premier heartbeat une fois disponible,
        avec son joueur, ouvre donc un repère neuf, pris au dernier âge connu pour l'autre
        camp : un serveur vide est figé (`PauseEmpty=true`, voir `_suspend_drift`). La relance
        ne compte ainsi pas comme dérive.
        """
        if side in self._unavailable:
            return
        if side in self._rebasing:
            self._rebasing.discard(side)
            self._first_age = {**self._last_age, side: age}
        self._first_age.setdefault(side, age)
        self._last_age[side] = age

    def _write_records(self, records: Sequence[Mapping[str, Any]]) -> None:
        """Journalise dans l'ordre du cœur ; une commande part une fois journalisée.

        `match_end` ferme le lot : aucune panne d'une ligne précédente ne doit l'en priver.
        """
        for record in records:
            if record["type"] == MATCH_END:
                self._conclude(record)
                continue
            written = self._write_safely(
                record["type"], record["data"], record["side"], record["mt"]
            )
            if written and record["type"] == COMMAND:
                self._send(record)

    def _send(self, record: Mapping[str, Any]) -> None:
        """Écrit une commande dans `in` ; perdue, le cœur la rend par son `cmd_timeout`."""
        side, command = record["side"], record["data"][COMMAND]
        # Avant l'écriture : une panne après le `write` laisse une ligne que le mod a pu lire.
        self._unresolved[side].add(command["seq"])
        try:
            self._channels[side].write(command)
        except (OSError, ValueError) as exc:
            LOGGER.error("commande %s : %s", command["seq"], self.redactor.redact_exception(exc))
            return
        self._threats.append(record["mt"])

    def _conclude(self, record: Mapping[str, Any]) -> None:
        """Écrit `match_end` avec le verdict relu sur le journal, qui contient tout le match.

        Une attribution `ko` ne touche ni `outcome` ni `winner` : elle s'ajoute à `reason`.
        Le cœur a déjà décidé : ni un verdict incalculable, journalisé à part avec une
        attribution `unknown`, ni une panne du journal ne font perdre le résultat.
        """
        result = dict(record["data"]["result"])
        self._judge_detection(result)
        notes = []
        try:
            report = verdict(read_journal(self._journal.path).records)
        except Exception as exc:
            cause = self.redactor.redact_exception(exc)
            self._write_safely(VERDICT_FAILED, {"cause": cause}, None, record["mt"])
            notes.append(f"verdict non calculé, attribution inconnue : {cause}")
            published = self._capabilities()
            status, spawn, branch = UNKNOWN, published["spawn"], published["fallback"]
        else:
            kills = report["attribution"]
            status, spawn, branch = kills["status"], report["spawn"], report["fallback"]
            self._attribution = status
            if status == KO:
                note = (
                    f"attribution {status} : {kills['attributed']} kills attribués "
                    f"sur {kills['reference']}, branche de repli {branch}"
                )
                result["reason"] = f"{result['reason']} ; {note}"
                notes.append(note)
        data = {
            **record["data"],
            "result": result,
            "attribution": status,
            "spawn": spawn,
            "fallback": branch,
        }
        if not self._write_safely(MATCH_END, data, record["side"], record["mt"]):
            notes.append("fin de match absente du journal : écriture impossible")
        if self._lost_lines:
            notes.append(f"journal incomplet : {self._lost_lines} lignes perdues")
        self.result = result
        score = record["data"]["score"]
        self._announce(lambda announcer: announcer.ended(result, self._names(), score))

        def change(state: MatchState) -> None:
            state.result = result
            state.log(f"match terminé — A {score['A']} / B {score['B']} : {result['reason']}")
            state.event(f"fin du match — {result['reason']}")
            for note in notes:
                state.log(note, "warn")

        self._on_state(change)

    def _publish_match(self, records: Sequence[Mapping[str, Any]]) -> None:
        core = self._core
        mt = core.mt or FIRST_MT
        window_s = self.runtime["rate_window_s"]
        while self._threats and self._threats[0] <= mt - window_s:
            self._threats.popleft()
        threats = round(len(self._threats) * SECONDS_PER_MINUTE / window_s, 1)
        clock = {
            "remaining_s": math.ceil(core.duration_s - mt),
            "drift_s": self._drift_s,
        }
        score = dict(core.scores)
        count_vehicle_kills = self.table.get("count_vehicle_kills", False)
        feed = [
            line for record in records
            if (line := _feed_line(record, count_vehicle_kills=count_vehicle_kills)) is not None
        ]

        def change(state: MatchState) -> None:
            state.score = score
            state.clock = clock
            state.threats_per_min = threats
            for text, side, what in feed:
                state.event(text, side, what)

        self._on_state(change)
        if self.result is None:
            self._announce(
                lambda announcer: announcer.tick(
                    int(mt * MS_PER_S), records, self._names(), score, clock["remaining_s"]
                )
            )

    def _now_ms(self) -> int:
        return int(self._monotonic() * MS_PER_S)

    def _line_mt(self) -> float | None:
        """`mt` d'une ligne écrite hors d'un tick : le dernier tick clos, nul avant le match."""
        if self._core is None:
            return None
        mt = self._core.mt
        return FIRST_MT if mt is None else mt

    def _poll_out(self, now_ms: int) -> None:
        """Lit `out` dans le budget d'une passe : `_reading_behind` dit s'il en reste."""
        self._relay_anticheat()
        for side, reader in self._readers.items():
            for events, anomalies in self._read_passes(side, reader):
                self._record_anomalies(anomalies)
                for event in events:
                    self._take_event(side, _redacted(self.redactor, event), now_ms)

    def _relay_anticheat(self) -> None:
        """Reprend dans le journal du service les détections `action="Log"` des serveurs.

        Une fois par match et par connexion : la désynchronisation se répète à chaque coup,
        le propriétaire n'a besoin que de savoir qu'elle a lieu, et sur qui (P9F32).
        """
        for side, server in self.pair.servers.items():
            for notice in server.take_anticheat():
                if notice.connection in self._anticheat_seen:
                    continue
                self._anticheat_seen.add(notice.connection)
                message = anticheat_message(side, notice)
                self._on_state(lambda state, message=message: state.log(message, "warn"))

    def _read_passes(self, side: str, reader: OutReader) -> Iterator[PollResult]:
        """Isole les pannes de lecture : celles du journal ne sont pas des pannes de transport."""
        try:
            yield from reader.drain()
        except OSError as exc:
            self._transport_failed(f"lecture de `out` du camp {side}", exc)

    def _record_anomalies(self, anomalies: Sequence[Anomaly]) -> None:
        for anomaly in anomalies:
            if self._boundary_inputs is not None:
                self._boundary_inputs.append(("anomaly", anomaly, None))
                continue
            data = _redacted(self.redactor, anomaly.data)
            self._write_safely(anomaly.type, data, anomaly.side, self._line_mt())

    def _admitted(self, side: str, event: Mapping[str, Any]) -> bool:
        """Dit si l'événement vient de l'identité du camp, seule à pouvoir peser sur le match.

        `SERVER_KINDS` décrivent le serveur et n'ont pas d'auteur. Le reste exige un camp
        authentifié. Un atome sans camp n'a pas d'auteur non plus : le cœur le journalise
        sans le compter. Un atome de camp sans `player` est refusé, faute de preuve.
        """
        if event["kind"] in SERVER_KINDS:
            return True
        bound = self._identities.get(side)
        if bound is None:
            return False
        return event["side"] is None or event["data"].get("player") == bound

    def _take_event(self, side: str, event: Mapping[str, Any], now_ms: int) -> None:
        """Avant le match, l'événement se journalise ici ; ensuite, le cœur l'écrit à son tick."""
        kind, data = event["kind"], event["data"]
        if kind == CMD_RESULT and data.get(ANNOUNCE_KIND) is True:
            # P9F22 : le résultat d'une annonce a son propre compteur de `seq`. Il ne va ni au
            # journal, ni au cœur, ni aux commandes en attente : une annonce n'est pas du match.
            self._announce(lambda announcer: announcer.on_result(side, data))
            return
        if not self._admitted(side, event):
            # La mort part immédiatement, le premier beat peut suivre dix secondes après.
            # Ne jamais lier un camp à partir du seul nom d'un événement.
            player = data.get("player")
            if (kind == PLAYER_DEATH and side not in self._identities and event["side"] == side
                    and event["boot"] == self._channels[side].boot and isinstance(player, str)
                    and player and len(self._unbound_deaths[side]) < 8):
                self._unbound_deaths[side].setdefault(player, event)
                return
            refused = {
                "kind": kind,
                "boot": event["boot"],
                "seq": event["seq"],
                "player": data.get("player"),
            }
            self._record_anomalies([Anomaly(EVENT_REFUSED, side, refused)])
            return
        if self._boundary_inputs is not None:
            self._boundary_inputs.append(("event", event, now_ms))
        else:
            self._record_input(event, now_ms)
        if kind == CAPS:
            self.window.on_caps(side, data)
            self._announce(lambda announcer: announcer.on_caps(side, data))
        elif kind == HOOK_SEEN:
            self.window.on_hook_seen(side, data["hook"])
            if data["hook"] in self.window.proofs.values():
                self._prove(data["hook"])
        elif kind in self.window.proofs and event["side"] is not None:
            self.window.on_wound(event["side"], kind)
            self._prove(self.window.proofs[kind])
        elif kind == BEAT and event["boot"] == self._channels[side].boot:
            # Le `java` d'un `boot` révolu peut survivre à son script : il n'atteste plus rien.
            self._take_beat(side, data, now_ms)
        elif kind == CMD_RESULT:
            self._unresolved[side].discard(data["seq"])
            self._take_probe_result(side, data, now_ms)

    def _take_early_death(self, event: Mapping[str, Any], now_ms: int) -> None:
        """Retient une mort d'avant `running` : l'`event` s'écrira au tick qui la juge.

        Sa trace part dès la lecture : un `cancel` du décompte ne doit pas l'effacer. L'attente
        du tampon part d'ici, et le premier tick décide si elle est finie à `t0`.
        """
        self._early_deaths.append(event)
        self._begin_settle(now_ms)
        data = {"boot": event["boot"], "seq": event["seq"], "t_ms": event["t_ms"]}
        self._write_safely(EARLY_DEATH, data, event["side"], None)
        message = f"camp {event['side']} mort avant le début du match"
        self._on_state(lambda state: state.log(message, "warn"))

    def _proof_pair(self) -> str | None:
        """Rend la clé de `HookProofs`, nulle sans `caps`. `verify` tient les deux camps égaux."""
        caps = next(iter(self.window.caps.values()), None)
        if caps is None:
            return None
        return f"{caps['build']}|{self._mod_print or caps['mod']}"

    def _prove(self, hook: str) -> None:
        """Un signal a tiré : le couple est prouvé, et un échec passé tombe, une fois par match."""
        pair = self._proof_pair()
        if pair is None or hook in self._proven_hooks:
            return
        self._proven_hooks.add(hook)
        self._proofs.prove(pair, hook)
        if self._failed_hooks is not None:
            self._failed_hooks.pop(hook, None)

    def _known_failures(self) -> Mapping[str, Sequence[str]]:
        """Rend les échecs de ce couple, lus une fois : `pump` passe quatre fois par seconde."""
        if self._failed_hooks is not None:
            return self._failed_hooks
        pair = self._proof_pair()
        if pair is None or len(self.window.caps) < len(SIDES):
            return {}
        sides = {hook: self._proofs.failed_sides(pair, hook) for hook in self.window.proofs.values()}
        self._failed_hooks = {
            hook: found
            for hook, found in sides.items()
            if found and hook not in self._proven_hooks
        }
        return self._failed_hooks

    def _judge_detection(self, result: Mapping[str, Any]) -> None:
        """Seule preuve d'échec : un mort que ni le relevé de santé ni le hook n'ont vu blesser."""
        if result["outcome"] != OUTCOME_DEATH:
            return
        dead = next(side for side in SIDES if side != result["winner"])
        pair = self._proof_pair()
        for atom, hook in self.window.proofs.items():
            if atom in self.window.active_atoms and not self.window.detected(dead, hook):
                self._proofs.fail(pair, hook, dead)

    def _take_beat(self, side: str, data: Mapping[str, Any], now_ms: int) -> None:
        self.players[side] = self._identify(side, data["players"])
        if self.players[side] and self._unbound_deaths[side]:
            pending, self._unbound_deaths[side] = self._unbound_deaths[side], {}
            for death in pending.values():
                if death["boot"] == self._channels[side].boot:
                    self._take_event(side, death, now_ms)
        if data.get("start_weapon_dropped") is False:
            message = f"Camp {side} · Échec du dépôt de l’arme de départ"
            self._on_state(lambda state: state.log(message, "warn"))
        self._beat_ms[side] = now_ms
        if self.players[side] is not None:
            self._seen_ms[side] = now_ms
        if not self._drift_open():
            return
        if self.players[side] is None:
            self._suspend_drift(side)
            return
        if side in self._paused:
            # Le joueur revient : le monde repart d'où il s'était figé, sur un repère neuf.
            self._paused.discard(side)
            self._rebasing.add(side)
        self._track_age(side, data["age"])

    def _identify(self, side: str, names: Sequence[str]) -> str | None:
        """Rend le joueur du camp : le premier nom admis s'y lie, et n'en sert aucun autre."""
        bound = self._identities.get(side)
        if bound in names:
            return bound
        taken = {name for other, name in self._identities.items() if other != side}
        for name in names:
            if bound is None and name not in taken:
                self._identities[side] = name
                return name
            self._refuse_player(side, name)
        return None

    def _refuse_player(self, side: str, name: str) -> None:
        """Un nom refusé ne compte pas comme présent ; il se signale une fois par camp."""
        if (side, name) in self._refused_players:
            return
        self._refused_players.add((side, name))
        self._record_anomalies([Anomaly(PLAYER_REFUSED, side, {"player": name})])
        message = f"joueur {name} ignoré sur le serveur {side} : ce n'est pas l'identité du camp"
        self._on_state(lambda state: state.log(self.redactor.redact(message), "warn"))

    def _take_probe_result(self, side: str, result: Mapping[str, Any], now_ms: int) -> None:
        probe = self._probes.get(side)
        if probe is None or probe.seq != result["seq"] or probe.status != UNKNOWN:
            return
        status, spawned = result["status"], result.get("spawned", 0)
        if now_ms > probe.deadline_ms:
            cause = f"résultat reçu après {self.runtime['probe_timeout_s']} s"
        elif status != APPLIED:
            reason = self.redactor.redact(str(result.get("reason", "")))
            cause = f"résultat {status} {reason}".rstrip()
            if probe_may_retry(result):
                retry_ms = now_ms + self.runtime["probe_retry_s"] * MS_PER_S
                self._probes[side] = probe._replace(cause=cause, retry_ms=retry_ms)
                return
        elif spawned < MIN_SPAWNED:
            cause = f"{spawned} zombie créé"
        else:
            self._probes[side] = probe._replace(status=OK)
            return
        self._probes[side] = probe._replace(status=KO, cause=cause)

    def _poll_acks(self) -> None:
        for side, channel in self._channels.items():
            try:
                self._record_anomalies(channel.poll_ack())
            except OSError as exc:
                self._transport_failed(f"suivi de `ack` du camp {side}", exc)
            self._record_anomalies(channel.check_ack_timeout(self.runtime["ack_timeout_s"]))

    def _advance(self, now_ms: int) -> _Refusal | None:
        if self._countdown_end_ms is not None:
            self._tick_countdown(max(0, self._countdown_end_ms - now_ms))
            self._publish(now_ms)
            return None
        self._send_probes(now_ms)
        if refusal := self._failed_probes(now_ms):
            self._publish(now_ms)
            return refusal
        both_here = all(self.players.values())
        if both_here and self._probes_resolved():
            self.window.reach_lobby_ready()
        if self.window.due and (refusal := self._close_window()):
            self._publish(now_ms)
            return refusal
        self._publish(now_ms)
        if self.window.closed and both_here and self._probes_resolved():
            return self._enter_countdown(now_ms)
        return None

    def _send_probes(self, now_ms: int) -> None:
        """Une sonde par camp à sa première connexion, hors du cœur : `mt` nul, `seq` réservé.

        Un essai suivant garde l'échéance du premier : `probe_timeout_s` borne toute la sonde.
        Le dernier `seq` d’avant `running` reste celui d’une sonde, que le rejeu réserve.
        """
        for side, player in self.players.items():
            probe = self._probes.get(side)
            if player is None or not (probe is None or self._retry_due(probe, now_ms)):
                continue
            self._last_cmd_seq += 1
            seq = self._last_cmd_seq
            command = {
                "v": PROTOCOL_VERSION,
                "seq": seq,
                "kind": PROBE_KIND,
                **{key: self.table[key] for key in (OUTFIT, SEX) if key in self.table},
                **self.runtime["probe_spawn"],
            }
            # Non journalisée, elle ne part pas : l'échéance rend la sonde en échec.
            if self._write_safely(COMMAND, {COMMAND: command, "latency_ms": None}, side, None):
                self._channels[side].write(command)
            if probe is None:
                deadline_ms = now_ms + self.runtime["probe_timeout_s"] * MS_PER_S
                self._probes[side] = _Probe(seq, deadline_ms)
            else:
                self._probes[side] = probe._replace(seq=seq, retry_ms=None)

    @staticmethod
    def _retry_due(probe: _Probe, now_ms: int) -> bool:
        return probe.retry_ms is not None and probe.retry_ms <= now_ms < probe.deadline_ms

    def _probes_resolved(self) -> bool:
        return all(side in self._probes and self._probes[side].status == OK for side in SIDES)

    def _failed_probes(self, now_ms: int) -> _Refusal | None:
        for side, probe in self._probes.items():
            if probe.status == UNKNOWN and now_ms >= probe.deadline_ms:
                last = probe.cause or "aucun résultat"
                cause = f"{last} après {self.runtime['probe_timeout_s']} s"
                self._probes[side] = probe._replace(status=KO, cause=cause)
        failed = [
            f"camp {side}, fonction {PROBE_FUNCTION} : {probe.cause}"
            for side, probe in self._probes.items()
            if probe.status == KO
        ]
        if not failed:
            return None
        branch = fallback(KO, INSUFFICIENT)
        message = f"sonde de spawn en échec, {' ; '.join(failed)} ; branche de repli {branch}"
        return _Refusal(STEP_LOBBY, message)

    def _close_window(self) -> _Refusal | None:
        """Fige la décision et scelle la table sans ce qui dépend d'un atome retiré.

        Sans échec constaté, la table jouée est le preset. Seule une table privée de tout atome
        est refusée. Un atome absent de `caps` sans être retiré reste un écart de contrat : la
        revalidation le refuse. Une table que le journal ne porte pas ne se joue pas : le rejeu
        ne la retrouverait pas.
        """
        self.window.close(self._known_failures())
        written = [
            self._write_safely(ATOM_WITHDRAWN, withdrawal, None, None)
            for withdrawal in self.window.withdrawn
        ]
        narrowed = narrow_table(self.table, self._withdrawn_atoms())
        try:
            self._played_table = load_table(
                narrowed,
                self.effects,
                self.runtime["limits"],
                file_stem=self.table["id"],
                active_atoms=self.window.active_atoms,
            )
        except TableError as exc:
            causes = [
                f"atome {item['atom']} retiré, hook {item['hook']} en échec sur "
                + ", ".join(item["sides"])
                for item in self.window.withdrawn
                if item["atom"] in self.table["atoms"] and not narrowed["atoms"]
            ]
            cause = " ; ".join(causes or [self.redactor.redact(str(exc))])
            return _Refusal(STEP_CONTRACT, f"contrat refusé : {cause}")
        self._disabled_rules = self._rules_gone()
        written.append(self._write_safely(TABLE_SEALED, self._seal(), None, None))
        if not all(written):
            message = f"contrat refusé : table {self.rules_hash} non journalisée"
            return _Refusal(STEP_CONTRACT, message)
        self._log_withdrawals()
        return None

    def _withdrawn_atoms(self) -> list[str]:
        return [item["atom"] for item in self.window.withdrawn]

    def _rules_gone(self) -> list[str]:
        kept = {rule["id"] for rule in self._played_table["rules"]}
        return [rule["id"] for rule in self.table["rules"] if rule["id"] not in kept]

    def _announced_table(self) -> dict[str, list[str]]:
        table = self._played_table
        return {"atoms": list(table["atoms"]), "rules": [rule["id"] for rule in table["rules"]]}

    def _seal(self) -> dict[str, Any]:
        return {
            "rules_hash": self.rules_hash,
            "preset_hash": self.preset_hash,
            **self._announced_table(),
            "withdrawn": self._withdrawn_atoms(),
            "disabled_rules": self._disabled_rules,
        }

    def _log_withdrawals(self) -> None:
        lines = [
            f"atome {item['atom']} retiré : {WITHDRAWAL_REASON} "
            f"(hook {item['hook']}, camps {', '.join(item['sides'])})"
            for item in self.window.withdrawn
        ]
        if self._disabled_rules:
            rules = ", ".join(self._disabled_rules)
            lines.append(f"règles désactivées par le retrait d'un atome : {rules}")
        if lines:
            lines.append(f"table jouée : hash {self.rules_hash}")

        def change(state: MatchState) -> None:
            for line in lines:
                state.log(line, "warn")

        self._on_state(change)

    def _rules_refusal(self) -> _Refusal | None:
        """Recontrôle le fichier du preset, tel qu'il est à cet instant, et ce qui en dérive.

        Le preset doit être celui du lancement, et la table jouée ce qu'il donne une fois
        retirés les atomes journalisés : ni règle en plus, ni règle en moins.
        """
        path = os.path.join(PRESETS_DIR, f"{self.table['id']}.json")
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if self._settings:
                # P9F15 : le preset joué est le fichier, réglé ; le refaire en dit le hash.
                raw = world_settings.effective_table(raw, self._settings)
            found = rules_hash(raw)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            cause = self.redactor.redact_exception(exc)
            message = f"preset illisible, hash {self.preset_hash} non recontrôlé : {cause}"
            return _Refusal(STEP_LOBBY, message)
        if found != self.preset_hash:
            message = f"preset modifié : hash {found}, scellé {self.preset_hash}"
            return _Refusal(STEP_LOBBY, message)
        derived = rules_hash(narrow_table(raw, self._withdrawn_atoms()))
        if derived != self.rules_hash:
            message = f"table jouée {self.rules_hash} différente du preset réduit {derived}"
            return _Refusal(STEP_LOBBY, message)
        return None

    def _enter_countdown(self, now_ms: int) -> _Refusal | None:
        if refusal := self._start_refusal():
            return refusal
        # _advance a publié la décision avant la phase.
        countdown_s = self.runtime["countdown_s"]
        entered = False

        def change(state: MatchState) -> None:
            # Sous le verrou du moteur, comme `Engine.claim_idle_stop` : un arrêt engagé au
            # lobby n'ouvre jamais de duel, et un duel ouvert n'est jamais tenu pour inactif.
            nonlocal entered
            if not self._start_allowed(state, "lobby"):
                if state.start.pending_decision is not None:
                    reason = "départ en attente : décision de l'hôte requise"
                elif not state.start.go:
                    reason = "départ en attente : préparation des joueurs et go requis"
                elif not (all(self.players.values()) and all(state.players.values())):
                    reason = "départ en attente : présence des deux joueurs requise"
                else:
                    reason = "départ en attente : conditions de départ non satisfaites"
                self._wait_for_start(state, reason)
                return
            entered = True
            self._start_wait_reason = None
            state.set_step(STEP_LOBBY, "ok", "les deux joueurs sont connectés")
            state.clock = {
                "remaining_s": self.config["duration_s"],
                "drift_s": None,
                "countdown": countdown_s,
            }
            state.log("décompte")
            state.phase = "countdown"

        self._on_state(change)
        if entered:
            self._countdown_end_ms = now_ms + countdown_s * MS_PER_S
            self.record_phase("countdown")
        return None

    def _tick_countdown(self, left_ms: int) -> None:
        def change(state: MatchState) -> None:
            state.clock["countdown"] = math.ceil(left_ms / MS_PER_S)

        self._on_state(change)

    def _capabilities(self) -> dict[str, Any]:
        window = self.window
        spawn = {
            side: self._probes[side].status if side in self._probes else UNKNOWN
            for side in SIDES
        }
        published = {
            side: publish_capabilities(window.caps.get(side), window.seen[side]) for side in SIDES
        }
        return {
            **published,
            "active_atoms": window.active_atoms,
            "withdrawn": [item["atom"] for item in window.withdrawn],
            "disabled_rules": self._disabled_rules,
            "table": self._announced_table(),
            "attribution": self._attribution,
            "spawn": spawn,
            # P9F22 : `hud`, texte flottant ; `chat`, `servermsg` seul, que le lobby signale.
            "announce": self._announce_channels(),
            # L'attribution ne se mesure qu'en fin de match : rien à en conclure avant.
            "fallback": fallback(combined_spawn(spawn), self._attribution or INSUFFICIENT),
        }

    def _follow_failures(self) -> None:
        """Avant la clôture, la table suit les échecs connus : un signal au lobby peut en lever un."""
        if not self.window.closed:
            withdrawals = self.window.withdrawals(self._known_failures())
            self._played_table = narrow_table(self.table, [item["atom"] for item in withdrawals])
            self._disabled_rules = self._rules_gone()

    def announce_table(self) -> None:
        """Publie la table avant d'ouvrir le lobby : aucun relevé n'y voit celle du preset."""
        self._publish(self._now_ms())

    def _publish(self, now_ms: int) -> None:
        self._follow_failures()
        capabilities = self._capabilities()
        players = dict(self.players)
        detail = self.window.detail(self._known_failures())
        announced = self.rules_hash

        def change(state: MatchState) -> None:
            state.capabilities = capabilities
            state.config["rules_hash"] = announced
            state.players = players
            state.set_step(STEP_CONTRACT, "ok", detail)

        self._on_state(change)

    def verify(self, caps: Mapping[str, Mapping[str, Any] | None]) -> list[str]:
        builds = {side: server.build for side, server in self.pair.servers.items()}
        failures = verify_contract(
            self.zomboid_dir,
            self.table,
            self.config["day_length"],
            self.runtime,
            caps,
            builds,
            self._sandbox,
        )
        return [self.redactor.redact(failure) for failure in failures]

    def _any_exited(self) -> bool:
        return any(server.exited_unexpectedly() for server in self.pair.servers.values())

    def lost_server(self) -> str | None:
        """Hors `running`, une sortie non demandée est une erreur : rend son message expurgé."""
        for side, server in self.pair.servers.items():
            if server.exited_unexpectedly():
                detail = self._server_detail(side, f"sortie inattendue, code {server.exit_code}")
                self._on_status(side, STATUS_ERROR, detail)
                return detail
        return None

    def enter_phase(self, phase: str) -> None:
        """Le journal s'écrit hors du verrou : un `fsync` ne doit pas figer `/api/state`."""

        def change(state: MatchState) -> None:
            state.phase = phase

        self._flush_boundary_inputs()
        self._on_state(change)
        self.record_phase(phase)

    def record_phase(self, phase: str) -> None:
        self._record_state({"phase": phase}, None)

    def _publish_status(self, side: str, status: str, detail: str) -> None:
        self._on_status(side, status, detail)
        self._record_state({"server": status}, side)

    def _record_state(self, data: Mapping[str, Any], side: str | None) -> None:
        """Journalise un `state`, rien avant `match_start`.

        Ces lignes accompagnent aussi l'arrêt : une panne du journal, disque plein compris,
        est consignée sans jamais empêcher d'arrêter les serveurs.
        """
        if self._journal is not None:
            self._write_safely("state", data, side, self._line_mt())

    def _write_safely(
        self, type_: str, data: Mapping[str, Any], side: str | None, mt: float | None
    ) -> bool:
        """Journalise une ligne qu'une panne du journal ne doit pas interrompre.

        Disque, encodage ou type : la perte se compte et `_conclude` la rapporte.
        """
        try:
            self._journal.write(type_, data, side, mt)
        except (OSError, TypeError, ValueError) as exc:
            self._lost_lines += 1
            LOGGER.error("journal : %s", self.redactor.redact_exception(exc))
            return False
        return True

    def shutdown(self) -> bool:
        """Arrête les serveurs une seule fois, depuis n'importe quel fil, verrou du moteur libre.

        Un appel concurrent attend la fin de l'arrêt et en rend le résultat.
        """
        with self._shutdown_lock:
            if self._stopped is None:
                with self._relaunch_lock:
                    self._closing.set()
                self._stopped = self.pair.close()
                self._announce(lambda announcer: announcer.close())
            return self._stopped

    def close(self) -> None:
        """Ferme le journal : à n'appeler qu'après `shutdown`, plus rien n'y écrit."""
        if self._journal is not None:
            self._journal.close()
            self._journal = None


class Engine:
    """Un duel à la fois. `clock` rend l'heure murale en secondes, `monotonic` cadence le match."""

    def __init__(
        self,
        mode: str = MODE_MOCK,
        *,
        zomboid_dir: str | os.PathLike[str] | None = None,
        pz_dir: str | os.PathLike[str] | None = None,
        runtime: Mapping[str, Any] | None = None,
        effects: Mapping[str, Any] | None = None,
        clock: Callable[[], float] | None = None,
        monotonic: Callable[[], float] | None = None,
        matches_dir: str | os.PathLike[str] | None = None,
        client_launcher: Callable[..., subprocess.Popen] | None = None,
        server_factory: Callable[..., ServerProcess] | None = None,
        platform: Platform | None = None,
        upnp_target: tuple[str, int] | None = None,
        announcer_factory: Callable[[Mapping[str, Any], str], MatchAnnouncer | None] | None = None,
    ) -> None:
        # Annonces en jeu : seul `service.main` en donne une fabrique. Sans elle, aucun match
        # n'ouvre de connexion RCON hors de l'arrêt.
        self._announcer_factory = announcer_factory
        if mode not in MODES:
            raise ValueError(f"mode inconnu : {mode}")
        self.mode = mode
        self.zomboid_dir = Path.home() / "Zomboid" if zomboid_dir is None else Path(zomboid_dir)
        self.pz_dir = pz_dir
        self.runtime = load_runtime() if runtime is None else runtime
        # Valider aussi les mappings injectés, avant toute préparation du duel.
        self.go_timing = go_timing_seconds(self.runtime)
        self.guest_wait_s = guest_wait_seconds(self.runtime)
        self.effects = load_effects() if effects is None else effects
        self.matches_dir = MATCHES_DIR if matches_dir is None else Path(matches_dir)
        self._proofs = HookProofs(
            self.matches_dir / PROOFS_NAME, LOGGER.warning, policy=self.runtime
        )
        self._clock = time.time if clock is None else clock
        self._monotonic = time.monotonic if monotonic is None else monotonic
        # Arrêt sur inactivité (P9F4) : délai validé (0 = jamais), et le dernier battement, sur
        # l'horloge monotone. Le démarrage en vaut un : sans navigateur, le délai court déjà.
        self._idle_quit_s = idle_quit_seconds(self.runtime)
        self._watched_at = self._monotonic()
        self._platform = current() if platform is None else platform
        self._client_launcher = (
            partial(launch_client, platform=self._platform)
            if client_launcher is None
            else client_launcher
        )
        self._managed_client_dispatch = client_launcher is None
        self._client: subprocess.Popen | None = None
        self._local_prepared: tuple[str, tuple[Path, Path] | None] | None = None
        self._local_preparing: str | None = None
        self._local_launch_go: str | None = None
        self._local_launch_error: str | None = None
        self._local_dispatching: str | None = None
        self._local_waiter: str | None = None
        self._server_factory = (
            partial(ServerProcess, platform=self._platform)
            if server_factory is None
            else server_factory
        )
        self.lock = threading.RLock()
        # Sérialise les soumissions et décisions sans bloquer les lectures
        # pendant le fsync ; toujours pris avant `self.lock`.
        self._ready_lock = threading.Lock()
        self._pending_start_records: deque = deque()
        self._start_writing = False
        self._start_written = threading.Condition(self.lock)
        # Le producteur garde le résultat de ses lignes, même si un autre fil
        # les écrit et termine (ou échoue) avant son entrée dans le flush.
        self._start_record_receipts = threading.local()
        # Au plus un timeout par phase ; ses lecteurs attendent aussi sa preuve,
        # même si un snapshot non bloquant l'a confiée à un autre écrivain.
        self._start_timeout_receipts: list[Future] = []
        # Tenu par toute mesure et toute écriture du premier lancement, sans `self.lock` : deux
        # préflights simultanés se verraient l'un l'autre comme un port occupé, et celui d'un
        # `start` attend ici qu'une installation ait fini, comme `shutdown`.
        self._setup_lock = threading.Lock()
        self._setup_result: PreflightResult | None = None
        self.state = MatchState(mode=mode, start=StartView(
            go_poll_s=self.go_timing["go_poll_s"],
            go_request_timeout_s=self.go_timing["go_request_timeout_s"],
        ))
        self._readiness_deadline: float | None = None
        self._arrival_deadline: float | None = None
        self._go_delivered: set[str] = set()
        self._mock_participants: set[str] = set()
        self._mock_launched: set[str] = set()
        # Actions mock en cours, par lobby : le pump garde le lobby ouvert pendant
        # leurs écritures de journal, sans retenir `self.lock` ni `_ready_lock`.
        self._mock_start_actions: dict[str, int] = {}
        self._start_wall_origin = 0.0
        self._start_mono_origin = 0.0
        self.state.reset_steps()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._match: RealMatch | None = None
        self._redactor = Redactor(())
        # Une fois vrai, plus rien ne démarre : le service s'arrête.
        self._closing = False
        self._stop_incomplete = False
        self._shutdown_lock = threading.Lock()
        self._stopped: bool | None = None
        # `local_ip` n'est lu qu'à l'ouverture du lobby : il fait un `connect` (AC58).
        self._detected_ip: str | None = None
        self._share_token: str | None = None
        self._share: ShareServer | None = None
        # Le `.bat` de l'invitation en cours, en mémoire seulement, ou la raison de son absence.
        self._launcher: bytes | None = None
        self._launcher_refusal = INVITE_CLOSED
        # Survit aux lobbys : la revanche garde l'adresse que l'hôte a saisie.
        self._entered_address: str | None = None
        # Ouverture des ports (phase 3) : rien ne part sans un clic de l'hôte au lobby (R2).
        # `None` vise le groupe SSDP ; les tests passent le faux IGD local.
        self._upnp_target = upnp_target
        self._ports_opening: dict[str, Any] = {"status": PORTS_IDLE}
        self._ports_thread: threading.Thread | None = None
        self._ports_cancel = threading.Event()
        # Section `upnp` lue au clic qui a lancé la dernière ouverture : l'arrêt la reprend.
        self._ports_cfg: dict[str, Any] | None = None
        # Suivi de vie des mappings posés (P9F3) : `upnp.Ledger` en est l'unique propriétaire —
        # box, couple, échéance sur l'horloge monotone, état « à nous / peut-être à un tiers »,
        # proposition encore valable, retrait de l'arrêt. Le moteur ne fait que lui passer les
        # résultats et lui demander la vue et le retrait.
        self._ports_ledger = upnp.Ledger(self._monotonic)
        # Vrai dès que l'arrêt a commencé son retrait : une ouverture qui fusionne plus tard
        # dépose ses mappings dans le registre, que l'arrêt vide une seconde fois avant de rendre
        # la main (C1, P9F2).
        self._ports_released = False
        # Les couples de l'ouverture en cours, du clic à la fusion de son résultat ; vide sinon.
        self._ports_pending: list[tuple[int, str]] = []
        # Vrai quand l'arrêt a rendu la main sans cette fusion, en nommant ses couples : plus rien
        # de cette ouverture n'est fusionné ensuite (C1, P9F2).
        self._ports_abandoned = False
        # Vrai dès qu'une ouverture a lu sur la box une adresse non publique (P9F7) : la vue le
        # redit avant tout nouvel essai. Jamais l'adresse elle-même, seulement ce constat.
        self._router_not_public = False
        # Vrai dès qu'une ouverture a rendu un résultat (P9F7) : l'invitation vers une adresse
        # saisie porte alors les ports externes. Avant tout essai, rien ne dit à l'hôte que sa
        # box traduit les ports : l'invitation garde ceux où le jeu écoute (redirection à la main).
        self._ports_attempted = False
        # Le mod lu pour la dernière invitation : une ouverture qui change les externes la
        # reconstruit sous le verrou, sans relire le disque (P9F7).
        self._invite_mod: tuple[str, ...] | LauncherRefused | None = None
        # Les externes que porte l'invitation servie (`_invite_externals` au moment où elle a été
        # rendue) : la fusion d'une ouverture ne la reconstruit que s'ils changent (revue P9F7 A1).
        self._invite_built_externals: list[int] | None = None
        # Mode arbitre (P9F14) : la seconde invitation, celle du camp A, avec son `.bat`, son
        # écouteur de partage, son jeton et son ouverture de ports. Inertes en mode hôte.
        self._launcher_a: bytes | None = None
        self._launcher_refusal_a = SIDE_A_UNAVAILABLE
        self._share_a: ShareServer | None = None
        self._share_token_a: str | None = None
        self._ports_opening_a: dict[str, Any] = {"status": PORTS_IDLE}
        self._ports_pending_a: list[tuple[int, str]] = []
        self._ports_attempted_a = False
        self._invite_built_externals_a: list[int] | None = None
        backend = "serveurs réels" if self.real else "backend simulé"
        self.state.log(f"service démarré ({backend})")
        self._presets = load_presets(
            self.runtime, self.effects, lambda message: self.state.log(message, "error")
        )
        # La table du départ en cours, réglages appliqués (P9F15) : `_run_real` la joue.
        self._table: dict = {}

    @property
    def real(self) -> bool:
        return self.mode == MODE_REAL

    def _referee(self) -> bool:
        """Vrai si le duel en cours se joue à deux invités (P9F14). Sous `self.lock`."""
        return self.state.config.get("mode") == PLAY_REFEREE

    # -- lecture ---------------------------------------------------------
    def snapshot(self) -> dict:
        with self.lock:
            self._reconcile_start()
            self._refresh_share_invite()
            state = self.state.to_dict()
            if (self._local_launch_error and state["phase"] == "lobby"
                    and not self._referee() and not self.state.start.connected[HOST_SIDE]):
                state["local_launch"] = {
                    "error": self._local_launch_error,
                    "retryable": self._local_launch_go is None and self._local_dispatching is None,
                }
            # L'invitation survit au lobby, pas l'annonce (AC60).
            if state["phase"] != "lobby":
                invite = state["invite"].items()
                state["invite"] = {key: value for key, value in invite if key not in LOBBY_ONLY}
                side_a = state["invite"].get(HOST_SIDE)
                if isinstance(side_a, dict):
                    side_a = {key: value for key, value in side_a.items() if key not in LOBBY_ONLY}
                    state["invite"] = {**state["invite"], HOST_SIDE: side_a}
            # Présent dans toutes les phases ; l'UI ne le montre qu'au lobby. `invite` n'en
            # reçoit rien : l'adresse proposée reste dans `ports_opening.address` (R5).
            state["ports_opening"] = self._ports_view()
            if self.real and self._referee():
                # P9F14 : l'ouverture de A est annoncée à part, sous `ports_opening.A`.
                state["ports_opening"][HOST_SIDE] = self._ports_view(HOST_SIDE)
            # Rien qui varie d'un appel à l'autre : l'UI compte le délai depuis son dernier appel
            # réussi, chacun étant un battement. `armed` est faux si l'arrêt ne peut pas tirer.
            state["idle_quit"] = {
                "after_s": self._idle_quit_s,
                "armed": self._idle_left_s() is not None,
                "ports_open": self._ports_held(),
            }
        self._flush_start_records()
        return state

    # -- préparation et go commun (sous le verrou du moteur) --------------
    def _reset_start(self, phase: str = "idle") -> None:
        """Remplace ensemble la projection et tout l'état vivant de coordination."""
        self.state.start = StartView(
            phase=phase,
            go_poll_s=self.go_timing["go_poll_s"],
            go_request_timeout_s=self.go_timing["go_request_timeout_s"],
        )
        self._readiness_deadline = self._arrival_deadline = None
        self._start_timeout_receipts.clear()
        self._start_mono_origin = self._start_wall_origin = 0.0
        self._go_delivered.clear()
        self._mock_participants.clear()
        self._mock_launched.clear()
        self._local_prepared = None
        self._local_preparing = self._local_launch_go = self._local_waiter = None
        self._local_launch_error = None
        self._local_dispatching = None

    def _invalidate_start(self, cause: str) -> None:
        """Révoque sous `self.lock`, avant nettoyage lent ou remplacement du lobby.

        La ligne garde son lobby et son journal d'origine. Effacer l'identité rend
        les chemins de terminaison suivants idempotents, sans effacer l'historique.
        Aucun jeton ni mot de passe n'entre dans cette preuve d'invalidation.
        Les jetons de partage restent avec leurs écouteurs jusqu'à `_close_share`,
        pour qu'une invitation reconstruite pendant le nettoyage reste cohérente.
        """
        if self.state.start.lobby_id is not None and self._match is not None:
            # Preuve de cycle de vie, distincte des transitions readiness/go.
            self._enqueue_start_record({
                "start_invalidated": True,
                "lobby_id": self.state.start.lobby_id, "cause": cause,
            })
        self._reset_start("terminated")

    def _open_start(self) -> None:
        """Ouvre l'intervalle à l'entrée du lobby jouable, jamais au préflight.

        L'identité publique du lobby sert à refuser un résultat devenu ancien ; elle
        ne remplace pas l'autorisation d'invitation, à vérifier par l'appelant réseau.
        """
        if self.state.start.lobby_id is not None:
            self._invalidate_start("rematch")
        self._reset_start("readiness")
        self.state.start.lobby_id = uuid.uuid4().hex
        self._start_mono_origin = self._monotonic()
        self._start_wall_origin = self._clock()
        self._readiness_deadline = self._start_mono_origin + self.go_timing["go_timeout_s"]
        self._project_start()

    def _pending_bypass(self) -> dict | None:
        start = self.state.start
        if start.phase == "readiness" and start.go is None:
            for cause in start.degraded_causes:
                if cause.get("cause") == "legacy_bypass" and not start.implicit_ready[cause["side"]]:
                    return dict(cause)
        return None

    def _observe_start(self) -> None:
        """Admet les présences ; seul le parcours readiness puis remise du go est normal.

        Une cause persiste même après déconnexion. L'approbation reste acquise mais sa
        préparation implicite n'est effective que pendant une présence actuelle.
        """
        start = self.state.start
        if start.phase not in ("readiness", "arrival", "complete") or self._stop.is_set():
            return
        start.connected = {side: bool(self.state.players.get(side)) for side in SIDES}
        for side in SIDES:
            # Après go, une connexion sans remise réelle garde sa cause, sans décision.
            if not start.connected[side] or side in self._go_delivered:
                continue
            cause = {"cause": "legacy_bypass", "side": side}
            if cause not in start.degraded_causes:
                start.degraded = True
                start.degraded_causes.append(cause)
                self._queue_start_record("bypass", side, cause="legacy_bypass")
        start.pending_decision = self._pending_bypass()
        if self._maybe_issue_go():
            self._queue_start_record("go")
        self._project_start()

    def _project_start(self) -> None:
        """Actualise la vue et clôt les horloges d'arrivée, sans décision ni journal."""
        start = self.state.start
        if start.phase not in ("readiness", "arrival", "complete"):
            return
        start.connected = {side: bool(self.state.players.get(side)) for side in SIDES}
        start.timeout_latched = False
        if start.go is not None and start.phase != "complete":
            start.phase = "complete" if all(start.connected.values()) else "arrival"
        deadline = self._arrival_deadline if start.go is not None else self._readiness_deadline
        if start.phase == "complete":
            self._readiness_deadline = self._arrival_deadline = None
            start.deadline_expired = False
            start.timeout_missing = []
            start.deadline = start.remaining_s = None
        elif deadline is None:
            start.deadline = start.remaining_s = None
        else:
            # Le repère UTC est figé à l'ouverture ; un saut mural ne change aucun délai.
            start.deadline = self._start_wall_origin + deadline - self._start_mono_origin
            start.remaining_s = max(0.0, deadline - self._monotonic())

    def _reconcile_start(self) -> bool:
        """Constate une expiration informative par phase, avant toute mutation.

        Les faits de présence sont ceux déjà admis par le moteur. `_change_state` appelle
        aussi cette méthode avant d'appliquer de nouvelles arrivées. La capture historique
        reste distincte des présences et préparations actuelles jusqu'à la fin de la phase.
        Rend vrai si cet appel a produit un nouveau timeout à journaliser.
        """
        start = self.state.start
        timed_out = False
        if (
            self.state.phase in ("lobby", "countdown") and not self._stop.is_set() and not self._closing
            and start.phase in ("readiness", "arrival")
            and not start.deadline_expired
        ):
            start.connected = {side: bool(self.state.players.get(side)) for side in SIDES}
            deadline = self._arrival_deadline if start.go else self._readiness_deadline
            missing = [side for side in SIDES if not (
                start.connected[side] if start.go else start.effective_ready(side)
            )]
            if deadline is not None and self._monotonic() >= deadline:
                if start.go is None or missing:
                    # Même sans préparation manquante, un vrai bypass peut encore
                    # retenir le go : le budget de readiness expire indépendamment.
                    start.deadline_expired = True
                    start.timeout_missing = missing
                    self._queue_start_record("timeout", phase=start.phase, missing=list(missing))
                    timed_out = True
        self._project_start()
        return timed_out

    def _require_start_lobby(
        self, side: str, lobby_id: str, *, allow_started: bool = False
    ) -> None:
        if not isinstance(side, str) or side not in SIDES:
            raise ActionRefused("invalid start side")
        if (
            self._closing or self._stop.is_set()
            or self.state.phase not in (("lobby", "countdown", "running") if allow_started else ("lobby",))
            or not isinstance(lobby_id, str) or not lobby_id
            or lobby_id != self.state.start.lobby_id
            or self.state.start.phase not in ("readiness", "arrival", "complete")
        ):
            raise ActionRefused("lobby de démarrage indisponible")

    def _start_record(self, transition: str) -> dict:
        """Fige sous `self.lock` les données sans secrets à journaliser après sa sortie."""
        data = {"start": transition, "lobby_id": self.state.start.lobby_id}
        if transition == "go":
            data["go"] = self.state.start.go
        return data

    def _queue_start_record(self, transition: str, side: str | None = None, **details) -> None:
        """Fige la transition et son match d'origine sous `self.lock`."""
        if self._match is not None:
            data = {**self._start_record(transition), **details}
            receipt = self._enqueue_start_record(data, side)
            if transition == "timeout":
                self._start_timeout_receipts.append(receipt)

    def _enqueue_start_record(self, data: dict, side: str | None = None) -> Future:
        """Lie la ligne figée au journal et à son producteur, sous `self.lock`."""
        receipt = Future()
        if not hasattr(self._start_record_receipts, "pending"):
            self._start_record_receipts.pending = []
        self._start_record_receipts.pending.append(receipt)
        self._pending_start_records.append((self._match, data, side, receipt))
        return receipt

    def _flush_start_records(self, *, wait: bool = False) -> None:
        # Un snapshot ou une présence peut découvrir un timeout pendant un fsync sans
        # attendre le disque : l'écrivain actif reprend aussi les nouvelles lignes.
        # Un appel wait=True attend ses lignes et en observe les erreurs, même confiées
        # à un autre fil. Les reçus appartiennent uniquement à ce flush : un appel non
        # bloquant ne transmet jamais ses erreurs à une opération ultérieure du même fil.
        # Condition.wait libère `self.lock` pendant cette attente.
        receipts = getattr(self._start_record_receipts, "pending", [])
        self._start_record_receipts.pending = []
        try:
            with self._start_written:
                while wait and self._start_writing:
                    self._start_written.wait()
                if self._start_writing or not self._pending_start_records:
                    return
                self._start_writing = True
            try:
                while True:
                    with self.lock:
                        if not self._pending_start_records:
                            # La file vide et la libération de l'écrivain sont atomiques.
                            self._start_writing = False
                            self._start_written.notify_all()
                            return
                        match, data, side, receipt = self._pending_start_records.popleft()
                    try:
                        match._record_state(data, side)
                    except BaseException as exc:
                        receipt.set_exception(exc)
                        raise
                    else:
                        receipt.set_result(None)
            except BaseException:
                with self.lock:
                    self._start_writing = False
                    self._start_written.notify_all()
                raise
        finally:
            # Vider d'abord la file de cet appel, puis observer tous ses résultats
            # terminés : une ancienne erreur ne doit pas abandonner les nouvelles lignes.
            if wait:
                failure = None
                for receipt in receipts:
                    if receipt.done():
                        try:
                            receipt.result()
                        except BaseException as exc:
                            if failure is None:
                                failure = exc
                if failure is not None:
                    raise failure

    def _pending_start_timeouts(self) -> list[Future]:
        """Sous `self.lock`, capturer les preuves encore confiées à un écrivain.

        Les appels qui les attendent gardent leur résultat. Les erreurs terminées
        ne sont pas héritées par un nouvel appel, qui peut retenter le lancement.
        """
        self._start_timeout_receipts[:] = [
            receipt for receipt in self._start_timeout_receipts if not receipt.done()
        ]
        return list(self._start_timeout_receipts)

    def _maybe_issue_go(self) -> bool:
        start = self.state.start
        if (
            start.go is None and start.phase == "readiness"
            and start.pending_decision is None
            and start.readiness_approved()
        ):
            start.go = uuid.uuid4().hex
            start.phase = "arrival"
            self._readiness_deadline = None
            start.deadline_expired = False
            start.timeout_missing = []
            self._arrival_deadline = self._monotonic() + self.go_timing["go_timeout_s"]
            self._project_start()
            return True
        return False

    def _require_share_authority(self, side: str, lobby_id: str, token: str) -> None:
        """Sous `self.lock`, avant chaque application d'une opération réseau différée."""
        current = self._share_token_a if side == HOST_SIDE else self._share_token
        if token is None or current is None or not hmac.compare_digest(current, token):
            raise ActionRefused("start invitation unavailable")
        self._require_start_lobby(side, lobby_id)

    def submit_ready(
        self, side: str, lobby_id: str, *, invitation_token: str | None = None,
        start_contract: int = 2,
    ) -> dict:
        """Préparation explicite idempotente du camp déjà autorisé par l'appelant.

        Ni présence ni processus ne valent préparation. Mutation et éventuel go sont
        atomiques sous `self.lock`. Les lignes figées s'écrivent ensuite hors de ce
        verrou ; la file conserve leur ordre. `_ready_lock` sérialise les soumissions,
        qui attendent leurs écritures avant de répondre, même si un autre fil les porte.
        """
        _validate_start_contract(start_contract)
        with self._ready_lock:
            with self.lock:
                self._require_start_lobby(side, lobby_id)
                if invitation_token is not None:
                    self._require_share_authority(side, lobby_id, invitation_token)
                self._reconcile_start()
                if not self.state.start.explicit_ready[side]:
                    self.state.start.explicit_ready[side] = True
                    self._queue_start_record("ready", side)
                if self._maybe_issue_go():
                    self._queue_start_record("go")
            self._flush_start_records(wait=True)
            # Le fsync a pu traverser l'échéance : ne pas rendre l'autorisation calculée
            # avant cette attente. La préparation explicite reste, elle, enregistrée.
            return self.start_status(
                side, lobby_id, invitation_token=invitation_token, start_contract=start_contract
            )

    def start_status(
        self, side: str, lobby_id: str, *, invitation_token: str | None = None,
        start_contract: int = 2,
    ) -> dict:
        """Projection réutilisable par le partage, après son contrôle d'invitation."""
        _validate_start_contract(start_contract)
        with self.lock:
            self._require_start_lobby(side, lobby_id)
            if invitation_token is not None:
                self._require_share_authority(side, lobby_id, invitation_token)
            timed_out = self._reconcile_start()
        self._flush_start_records(wait=timed_out)
        # Après chaque écriture lente, recontrôler l'identité avant de remettre le go.
        # Une expiration découverte ici doit être durable, même si le go reste valable.
        # Un timeout confié par un autre appel doit lui aussi précéder la réponse.
        while True:
            with self.lock:
                self._require_start_lobby(side, lobby_id)
                if invitation_token is not None:
                    self._require_share_authority(side, lobby_id, invitation_token)
                self._reconcile_start()
                timeouts = self._pending_start_timeouts()
                if not timeouts:
                    return self._side_start_status(side, start_contract=start_contract)
            self._flush_start_records(wait=True)
            for receipt in timeouts:
                receipt.result()

    def continue_start(self, lobby_id: str, *, expected: dict | None = None) -> dict:
        """Décision locale explicite ; jamais une opération offerte aux invitations.

        Chaque bypass pré-go garde sa décision propre ; son approbation vaut préparation
        implicite pendant la présence du camp seulement. À expiration de readiness,
        une préparation encore manquante peut être forcée séparément.
        La décision est appliquée puis journalisée hors verrou avant la réponse.
        Si le lobby est invalidé pendant cette écriture, l'appel lève `ActionRefused`
        sans annuler la décision déjà enregistrée dans le journal du lobby d'origine.
        """
        with self._ready_lock:
            try:
                with self.lock:
                    # Même un refus peut découvrir une expiration indépendante ; seule
                    # l'identité courante peut ensuite recevoir une décision.
                    self._reconcile_start()
                    self._require_start_lobby(HOST_SIDE, lobby_id)
                    start = self.state.start
                    if start.phase != "readiness" or start.go is not None:
                        raise ActionRefused("no start decision awaiting continuation")
                    pending = self._pending_bypass()
                    missing = [side for side in SIDES if not start.effective_ready(side)]
                    decision = pending or {"cause": "timeout_continuation", "missing": missing}
                    if expected is not None and expected != decision:
                        raise ActionRefused("décision de départ périmée")
                    if pending is not None:
                        # Une seule approbation par appel, avant tout forçage séparé.
                        side = pending["side"]
                        start.implicit_ready[side] = True
                        self._queue_start_record("continue", side, cause="bypass_continuation")
                        start.pending_decision = self._pending_bypass()
                        # L'approbation ne renouvelle jamais le budget de readiness.
                    else:
                        if not start.deadline_expired or not missing:
                            raise ActionRefused("no start decision awaiting continuation")
                        # Le timeout garde son instantané historique ; la décision
                        # force seulement les préparations encore manquantes maintenant.
                        cause = {
                            "cause": "timeout_continuation", "phase": "readiness",
                            "missing": missing,
                        }
                        start.degraded = True
                        if cause not in start.degraded_causes:
                            start.degraded_causes.append(cause)
                        self._queue_start_record("continue", **cause)
                    if self._maybe_issue_go():
                        self._queue_start_record("go")
                    self._project_start()
            finally:
                self._flush_start_records(wait=True)
            while True:
                with self.lock:
                    # Chaque écriture, y compris celle de l'expiration découverte après
                    # le premier flush, précède la validation finale de l'identité.
                    self._require_start_lobby(HOST_SIDE, lobby_id, allow_started=True)
                    self._reconcile_start()
                    timeouts = self._pending_start_timeouts()
                    if not timeouts:
                        return self.state.start.to_dict()
                self._flush_start_records(wait=True)
                for receipt in timeouts:
                    receipt.result()

    def _side_start_status(self, side: str, *, start_contract: int = 2) -> dict:
        """Select the representation before counting actual delivery of go.

        HTTP-facing facades default to legacy; direct callers use the current view.
        Legacy expiry belongs only to the reconciled active window: a fresh arrival
        window after readiness expiry can still authorize the same invitation.
        """
        _validate_start_contract(start_contract)
        start = self.state.start
        authorized = bool(
            start.go and start.phase == "arrival" and not start.connected[side]
            and start.pending_decision is None
        )
        status = start.for_side(side, launch_authorized=authorized)
        if start_contract == 1:
            status.pop("deadline_expired")
            status["timeout_latched"] = False
            status["timeout_missing"] = []
            if start.phase in ("readiness", "arrival") and start.remaining_s == 0:
                status["go"] = None
                status["launch_authorized"] = False
        if status["launch_authorized"]:
            self._go_delivered.add(side)
        return status

    # -- arrêt sur inactivité (P9F4) -----------------------------------------
    def heartbeat(self) -> None:
        """Quelqu'un regarde : seul `/api/state` l'appelle, par `main` (P9F4)."""
        with self.lock:
            self._watched_at = self._monotonic()

    def _idle_left_s(self) -> float | None:
        """Secondes avant l'arrêt sur inactivité, `None` s'il ne peut pas tirer. Sous `self.lock`.

        `None` quand `idle_quit_s` vaut 0, et hors d'`IDLE_QUIT_PHASES` (lancement, duel, arrêt) :
        le battement y est alors renouvelé, si bien que le délai repart entier à la fin d'un
        duel ou d'un lancement échoué, même sans navigateur. Négatif ou nul : le délai est échu.
        """
        if self._idle_quit_s == 0:
            return None
        now = self._monotonic()
        if self.state.phase not in IDLE_QUIT_PHASES:
            self._watched_at = now
            return None
        return self._idle_quit_s - (now - self._watched_at)

    def idle_due(self) -> bool:
        """Vrai quand `maintenant - dernier battement >= idle_quit_s`, en `IDLE_QUIT_PHASES`."""
        with self.lock:
            left = self._idle_left_s()
            return left is not None and left <= 0

    def claim_idle_stop(self) -> bool:
        """Engage l'arrêt sur inactivité s'il est dû : rend vrai si c'est fait (revue A1, P9F4).

        Le constat et l'engagement se font sous un même `self.lock`, que prennent aussi
        `heartbeat` et l'entrée en `countdown` : un battement arrivé avant compte, et un duel
        ne peut plus commencer après. `_closing` refuse `start` et `rematch`, `_stop` fait
        renoncer le fil du match au décompte ; l'appelant prend ensuite le chemin de `Quit`.
        """
        with self.lock:
            left = self._idle_left_s()
            if left is None or left > 0:
                return False
            self._closing = True
            self._stop.set()
            return True

    def _ports_held(self) -> bool:
        """Des redirections posées ou en cours de pose, que l'arrêt retirera. Sous `self.lock`."""
        held = bool(self._ports_ledger.entries()) or bool(self._ports_pending)
        return held or bool(self._ports_pending_a)

    def presets(self) -> list[dict]:
        return self._presets

    # -- premier lancement -------------------------------------------------
    # Hors de `ACTIONS` : ce ne sont pas des actions de match (H6). Le dossier choisi ne survit
    # pas au service, la spécification ne le demande pas.
    def setup_state(self) -> dict:
        """Mesure sans rien écrire. Hors d'`idle`, rend la dernière mesure sans lier de port.

        Une UI qui sonde pendant un duel lierait sinon les ports du serveur. En mock, rien ne
        se mesure, et `ok` reste vrai pour garder le parcours simulé.
        """
        # Avant tout verrou : lire et hacher le mod figerait `snapshot`, comme dans `_measure`.
        expected = self._expected_fingerprint()
        if not self.real:
            return self._setup_view(None, expected)
        with self._setup_lock:
            if self._setup_refusal() is None:
                self._measure(self._default_table())
            with self.lock:
                return self._setup_view(self._setup_result, expected)

    def install_mod(self) -> tuple[bool, str]:
        with self._setup_lock:
            if refusal := self._setup_refusal():
                return False, refusal
            try:
                install_mod(
                    MOD_SRC, self.zomboid_dir, policy=self.runtime, platform=self._platform
                )
            except ModRestoreError as exc:
                # Le journal garde le chemin du mod sauvé : l'avis de l'UI, lui, disparaît.
                message = f"Could not install the mod: {exc}"
                with self.lock:
                    self.state.log(message, "warn")
                return False, message
            except OSError as exc:
                return False, f"Could not install the mod: {exc.strerror or exc}"
            with self.lock:
                self.state.log("mod installed")
            return True, "Mod installed"

    def set_pz_dir(self, folder: str) -> tuple[bool, str]:
        """Retient le dossier détecté, absolu : il ne dépend plus du dossier courant."""
        with self._setup_lock:
            if refusal := self._setup_refusal():
                return False, refusal
            detection = detect_pz(folder, os.environ, Path.home(), platform=self._platform)
            if detection.path is None:
                return False, detection.message
            with self.lock:
                self.pz_dir = str(detection.path)
                self.state.log(f"game folder set: {detection.path}")
            # Les uniformes offerts se lisent dans ce dossier-là (P9F25) : sans cette relecture,
            # l'offre resterait celle de l'import, soit `random` seul hors du Steam par défaut.
            self._follow_outfits(detection.path)
            return True, f"Game folder set: {detection.path}"

    def _follow_outfits(self, game_dir: Any) -> None:
        """Fait suivre au catalogue les tenues de `game_dir`, et journalise un avis neuf.

        Ne lève rien et ne fait pas échouer le préflight : un registre illisible réduit l'offre
        à `random`, et l'écran de préparation le dit (`notices`).
        """
        before = world_settings.outfit_notice()
        notice = world_settings.follow_game_dir(game_dir)["notice"]
        if notice and notice != before:
            with self.lock:
                self.state.log(notice, "warn")

    def _setup_refusal(self) -> str | None:
        with self.lock:
            if not self.real:
                return "Not available in simulated mode"
            if self._closing:
                return "The service is stopping"
            if self.state.phase != "idle":
                return f"Not available during phase {self.state.phase}"
        return None

    def _default_table(self) -> Any:
        """Sans table livrée, `{}` fait constater le défaut par le préflight."""
        try:
            return self.preset(DEFAULT_PRESET)
        except ActionRefused:
            return {}

    def _measure(self, table: Any) -> PreflightResult:
        """Appelé `_setup_lock` tenu, `self.lock` libre : un disque lent ne fige pas l'état."""
        with self.lock:
            pz_dir = self.pz_dir
        result = run_preflight(
            table,
            runtime=self.runtime,
            effects=self.effects,
            pz_dir=pz_dir,
            zomboid_dir=self.zomboid_dir,
            platform=self._platform,
        )
        # Le dossier que le préflight retient — choisi dans le lobby, trouvé par le registre
        # Windows ou dans une bibliothèque Steam secondaire — est celui dont on lit les tenues.
        if result.values.get("pz_dir"):
            self._follow_outfits(result.values["pz_dir"])
        with self.lock:
            self._setup_result = result
        return result

    def _expected_fingerprint(self) -> str | None:
        try:
            return mod_fingerprint(MOD_SRC)
        except OSError:
            return None

    def _setup_view(self, result: PreflightResult | None, expected: str | None) -> dict:
        values = {} if result is None else result.values
        return {
            "ok": not self.real if result is None else result.ok,
            "measured": result is not None,
            "pz": None if result is None else PRESENT if values["pz_dir"] else ABSENT,
            "defects": [] if result is None else [asdict(defect) for defect in result.defects],
            "values": values,
            "expected_mod_fingerprint": expected,
            # Avis qui n'empêchent pas de lancer (P9F25) : uniformes retirés, registre illisible.
            "notices": [notice for notice in (world_settings.outfit_notice(),) if notice],
        }

    def preset(self, preset_id: str) -> dict:
        for p in self._presets:
            if p["id"] == preset_id:
                return p
        if self.real:
            raise ActionRefused(f"preset inconnu : {preset_id}")
        if not self._presets:
            raise ActionRefused("aucun preset valide")
        return self._presets[0]

    # -- actions ---------------------------------------------------------
    @contextmanager
    def _mock_start_action(self) -> Iterator[str | None]:
        """Diffère le décompte jusqu'à la fin des actions du lobby simulé."""
        if self.real:
            with self.lock:
                lobby = self.state.start.lobby_id
            yield lobby
            return
        with self.lock:
            lobby = self.state.start.lobby_id
            if lobby is not None:
                self._mock_start_actions[lobby] = self._mock_start_actions.get(lobby, 0) + 1
        try:
            yield lobby
        finally:
            with self.lock:
                if lobby is not None:
                    remaining = self._mock_start_actions[lobby] - 1
                    if remaining:
                        self._mock_start_actions[lobby] = remaining
                    else:
                        del self._mock_start_actions[lobby]

    def action(self, name: str, payload: dict | None = None) -> tuple[bool, str]:
        payload = payload or {}
        if not isinstance(name, str) or name not in ACTIONS:
            return False, f"action inconnue: {name}"
        if name in ("ready", "open_game", "continue_start", "simulate_join"):
            with self._mock_start_action() as lobby:
                if payload.get("lobby_id", lobby) != lobby:
                    return False, "lobby de démarrage indisponible"
                if name in ("ready", "open_game"):
                    return self._open_game(lobby)
                if name == "continue_start":
                    if not payload:  # Appel interne, sans formulaire de l'interface.
                        return self._continue_start_action(lobby)
                    if not payload.get("lobby_id") or not isinstance(payload.get("decision"), dict):
                        return False, "décision et lobby requis"
                    return self._continue_start_action(lobby, payload["decision"])
                return self._simulate_join(lobby)
        with self.lock:
            phase = self.state.phase
            if self._closing and name in ("start", "rematch"):
                return False, "service en cours d'arrêt"
            if name == "start":
                if phase not in ("idle", "over", "error"):
                    return False, f"impossible de démarrer en phase {phase}"
                try:
                    self._begin(payload)
                except ActionRefused as exc:
                    return False, str(exc)
                result = True, "démarrage"
            elif name == "rematch":
                if phase not in ("over", "error"):
                    return False, "revanche possible seulement après un match"
                cfg = dict(self.state.config)
                try:
                    # Seuls les accès de jeu sont réutilisables ; le lobby est neuf.
                    code = cfg.get("code") if self.real else None
                    self._begin(cfg, code, cfg.get("host_password"))
                except ActionRefused as exc:
                    return False, str(exc)
                result = True, "revanche"
            elif name == "cancel":
                if payload.get("lobby_id", self.state.start.lobby_id) != self.state.start.lobby_id:
                    return False, "lobby de démarrage indisponible"
                if phase in ("idle", "over"):
                    return False, "rien à annuler"
                self._stop.set()
                self._invalidate_start("cancel")
                self.state.log("annulation demandée", "warn")
                if self._match is not None:
                    # Hors du verrou : `on_status` le prend, et un arrêt dure.
                    threading.Thread(
                        target=self._match.shutdown, name="duel-cancel", daemon=True
                    ).start()
                # L'invalidation précède l'arrêt ; le journal se vide hors verrou.
                result = True, "annulation"
            else:
                return False, "action non traitée"
        self._flush_start_records()
        return result

    def _simulate_join(self, admitted_lobby: str | None) -> tuple[bool, str]:
        with self.lock:
            if self.real:
                return False, "action indisponible avec de vrais serveurs"
            if self.state.phase != "lobby":
                return False, "personne à faire entrer (phase %s)" % self.state.phase
            if self.state.start.lobby_id != admitted_lobby:
                return False, "lobby de démarrage indisponible"
            side = "A" if self._referee() and "A" not in self._mock_participants else "B"
            if side in self._mock_participants:
                return False, "l'adversaire est déjà là"
            self._mock_participants.add(side)
            lobby = self.state.start.lobby_id
        try:
            self.submit_ready(side, lobby)
            self._advance_mock_start(lobby)
        except ActionRefused as exc:
            with self.lock:
                # La réservation précède submit_ready pour les joins concurrents.
                # Un ancien appel ne doit pas libérer une place du nouveau lobby.
                if self.state.start.lobby_id == lobby:
                    self._mock_participants.discard(side)
            return False, str(exc)
        return True, "joueur simulé prêt, arrivée après go"

    def _advance_mock_start(self, lobby: str) -> None:
        """Simule autorisation/lancement puis observations, sans client ni réseau."""
        with self.lock:
            self._require_start_lobby(HOST_SIDE, lobby)
            self._reconcile_start()
            participants = set(self._mock_participants)
            if (not self._referee() and self._local_prepared is not None
                    and not self.state.start.connected[HOST_SIDE]):
                participants.add(HOST_SIDE)
        # La pompe constate et publie aussi l'expiration sans aucun participant.
        self._flush_start_records()
        arrivals = {}
        for side in SIDES:
            if side not in participants:
                continue
            status = self.start_status(side, lobby)
            with self.lock:
                self._require_start_lobby(side, lobby)
                self._reconcile_start()
                if (not status["launch_authorized"] or not self._side_start_status(side)["launch_authorized"]
                        or side in self._mock_launched or self.state.start.connected[side]
                        or self.state.start.phase == "complete"):
                    continue
                if side == HOST_SIDE and not self._referee():
                    self._local_launch_go = self.state.start.go
                self._mock_launched.add(side)
                self.state.log(f"lancement du client {side} après go (simulé)")
                arrivals[side] = (
                    self.state.config.get("pseudo", "hôte") + " (toi)"
                    if side == HOST_SIDE and not self._referee() else f"joueur {side} (sim)"
                )
        if arrivals:
            def observed(state):
                # L'observation différée ne remplace ni une présence plus récente,
                # ni un parcours d'arrivée déjà terminé pendant cette attente.
                if (state.start.phase != "arrival" or state.start.go is None
                        or state.start.pending_decision is not None):
                    # Les réservations restent consommées : une arrivée devenue
                    # ancienne ne doit ni ressusciter un joueur ni relancer son client.
                    for side in arrivals:
                        if not state.players.get(side):
                            state.log(
                                f"arrivée simulée de {side} ignorée : démarrage modifié ; "
                                "reconnexion manuelle ou annulation requise, sans relancement automatique",
                                "warn",
                            )
                    return
                for side, player in arrivals.items():
                    if state.players.get(side):
                        continue
                    state.players[side] = player
                    state.log(f"joueur {side} connecté (simulé)")
                    state.event("joueur connecté", side)
            self._change_state(observed, lobby_id=lobby)

    def shutdown(self) -> bool:
        """Arrête le service : plus aucun départ, duel en cours clos comme par `cancel`.

        Idempotent et sûr depuis tout fil, sauf celui du duel : un appel concurrent attend
        la fin de l'arrêt. Rend faux si des processus de serveur subsistent.
        """
        with self._shutdown_lock:
            if self._stopped is None:
                self._stopped = self._stop_service()
            return self._stopped

    def _stop_service(self) -> bool:
        """Le verrou reste libre pendant l'arrêt : `on_status` le prend, et un arrêt dure."""
        with self.lock:
            self._closing = True
            self._stop.set()
            self._invalidate_start("shutdown")
            match, thread = self._match, self._thread
        self._flush_start_records()
        self._close_share()
        stopped = match is None or match.shutdown()
        if thread is not None:
            # L'état final et la fermeture du journal sont écrits par ce fil.
            thread.join()
        # `_closing` refuse les suivantes ; celle en cours tourne sur un fil démon de l'API, que
        # la sortie du service couperait entre les deux renommages d'`install_mod`.
        with self._setup_lock:
            pass
        self._release_ports()
        return stopped and not self._stop_incomplete

    def _already_launched(self) -> tuple[bool, str]:
        address = self.state.config.get("host_address", "")
        return False, f"client PZ déjà lancé : rejoignez {address} depuis celui-ci"

    def _prepare_local_client(self) -> tuple[Path, Path] | None:
        """Contrôles locaux uniquement, hors verrou ; aucun port ni appel HTTP."""
        if not self.real:
            return None
        found = self._client_install()
        if found is None:
            raise ClientLaunchError(f"client PZ introuvable ({self._platform.client_program} absent)")
        try:
            expected = mod_fingerprint(MOD_SRC)
            installed = mod_fingerprint(self.zomboid_dir / "mods" / MOD_ID)
        except OSError as exc:
            raise ClientLaunchError("mod local illisible : réinstallez le mod avant Ready") from exc
        if installed != expected:
            raise ClientLaunchError("mod local absent ou différent : réinstallez le mod avant Ready")
        return found

    def _prepare_local(self, lobby: str) -> None:
        with self.lock:
            self._require_start_lobby(HOST_SIDE, lobby)
            if self._local_prepared is not None and self._local_prepared[0] == lobby:
                return
            if self._local_preparing == lobby:
                raise ActionRefused("préparation du client PZ en cours")
            self._local_preparing = lobby
        try:
            try:
                prepared = self._prepare_local_client()
            except OSError as exc:
                raise ClientLaunchError(str(exc)) from exc
            with self.lock:
                self._require_start_lobby(HOST_SIDE, lobby)
                self._local_prepared = (lobby, prepared)
        finally:
            with self.lock:
                if self._local_preparing == lobby:
                    self._local_preparing = None

    def _local_client_error(self, error: Exception, lobby: str) -> tuple[bool, str]:
        with self.lock:
            if self.state.start.lobby_id != lobby:
                return False, "lobby de démarrage indisponible"
            # Même un lanceur injecté ne peut faire sortir ses arguments dans une erreur.
            message = str(error)
            for key in ("host_password", "password"):
                secret = self.state.config.get(key)
                if secret:
                    message = message.replace(secret, "[redacted]")
            address = self.state.config.get("host_address", "")
            message += f" : lancez PZ à la main avec {NO_STEAM_FLAG}, puis rejoignez {address}"
            self._local_launch_error = message
            self.state.log(message, "warn")
            return False, message

    def _open_game(self, admitted_lobby: str | None) -> tuple[bool, str]:
        """Compatibilité : Ready prépare A, puis attend le go commun avant tout client."""
        with self.lock:
            if self._referee():
                return False, NO_LOCAL_PLAYER_TEXT
            phase = self.state.phase
            if phase != "lobby":
                return False, f"impossible d'ouvrir le jeu en phase {phase} : il s'ouvre au lobby"
            if self.state.start.lobby_id != admitted_lobby:
                return False, "lobby de démarrage indisponible"
            lobby = self.state.start.lobby_id
            if self._local_launch_go is not None or self._local_dispatching is not None:
                return self._already_launched()
            self._local_launch_error = None
        try:
            self._prepare_local(lobby)
            self.submit_ready(HOST_SIDE, lobby)
            return self._start_local_after_go(lobby)
        except ActionRefused as exc:
            return False, str(exc)
        except ClientLaunchError as exc:
            return self._local_client_error(exc, lobby)

    def _continue_start_action(
        self, admitted_lobby: str | None, expected: dict | None = None
    ) -> tuple[bool, str]:
        with self.lock:
            if self.state.start.lobby_id != admitted_lobby:
                return False, "lobby de démarrage indisponible"
            lobby = self.state.start.lobby_id
        try:
            self.continue_start(lobby, expected=expected)
            with self.lock:
                self._require_start_lobby(HOST_SIDE, lobby)
                referee = self._referee()
                launched = self._local_launch_go is not None or self._local_dispatching is not None
                connected = self.state.start.connected[HOST_SIDE]
            if referee:
                if not self.real:
                    self._advance_mock_start(lobby)
                return True, "poursuite en mode dégradé approuvée"
            if launched or connected:
                if not self.real:
                    self._advance_mock_start(lobby)
                if connected:
                    return True, "poursuite en mode dégradé approuvée ; camp A déjà connecté"
                return True, "poursuite en mode dégradé approuvée ; même autorisation de lancement conservée"
            # Continue ne change jamais la readiness explicite de A.
            self._prepare_local(lobby)
            return self._start_local_after_go(lobby)
        except ActionRefused as exc:
            return False, str(exc)
        except ClientLaunchError as exc:
            return self._local_client_error(exc, lobby)

    def _start_local_after_go(self, lobby: str) -> tuple[bool, str]:
        if not self.real:
            self._advance_mock_start(lobby)
            return True, "préparation enregistrée, lancement après go (simulé)"
        result = self._dispatch_local_client(lobby)
        if result is not None:
            return result
        with self.lock:
            self._require_start_lobby(HOST_SIDE, lobby)
            if self._local_waiter != lobby:
                self._local_waiter = lobby
                threading.Thread(target=self._wait_local_start, args=(lobby,),
                                 name="duel-local-start", daemon=True).start()
            start = self.state.start
            decision = start.pending_decision is not None or (
                start.phase == "readiness" and start.deadline_expired
                and any(not start.effective_ready(side) for side in SIDES)
            )
        message = "préparation enregistrée ; en attente de l'adversaire"
        if decision:
            message += " ou d'une décision de l'hôte"
        return True, message

    def _wait_local_start(self, lobby: str) -> None:
        try:
            while not self._stop.wait(self.go_timing["go_poll_s"]):
                # Opération directe : pas de requête HTTP artificielle ni de délai réseau.
                self.start_status(HOST_SIDE, lobby)
                if self._dispatch_local_client(lobby) is not None:
                    return
        except ActionRefused:
            pass
        except ClientLaunchError as exc:
            self._local_client_error(exc, lobby)
        finally:
            with self.lock:
                if self._local_waiter == lobby:
                    self._local_waiter = None

    def _require_local_go(self, lobby: str, go: str) -> None:
        self._require_start_lobby(HOST_SIDE, lobby)
        self._reconcile_start()
        start = self.state.start
        if start.connected[HOST_SIDE] or start.phase == "complete":
            raise ActionRefused("client PZ déjà connecté ou démarrage terminé")
        if (self._referee() or start.go != go or not go
                or start.pending_decision is not None):
            raise ActionRefused("lancement local en attente d'une autorisation valide")

    def _dispatch_local_client(self, lobby: str) -> tuple[bool, str] | None:
        # Observer un processus peut être lent. Aucune autorisation prise avant cette
        # observation ne vaut décision de lancement : tout est revérifié ensuite.
        alive = self._client_alive()
        with self.lock:
            self._require_start_lobby(HOST_SIDE, lobby)
            self._reconcile_start()
            start = self.state.start
            if start.connected[HOST_SIDE]:
                return True, "camp A déjà connecté ; connexion existante conservée"
            if start.phase == "complete":
                return True, "démarrage déjà terminé"
            if self._local_launch_go is not None or self._local_dispatching is not None:
                return self._already_launched()
            if not start.go or start.pending_decision is not None:
                return None
            go = start.go
            self._require_local_go(lobby, go)
            if self._local_prepared is None or self._local_prepared[0] != lobby:
                return None
            found = self._local_prepared[1]
            if alive:
                self._local_launch_go = go
                self._go_delivered.add(HOST_SIDE)
                message = self._already_launched()[1]
                self.state.log(message, "warn")
                return True, message
            # Réserve le travail concurrent ; le spawn natif ne consomme le lancement
            # qu'après création du processus. Un échec avant spawn permet un nouvel essai.
            self._local_dispatching = go
            self._local_launch_error = None
            password = self.state.config["host_password"]
            address = self.state.config["host_address"]
        try:
            # L'inspection peut avoir découvert une expiration. Écrire hors verrou ;
            # l'autorité sera de nouveau contrôlée après cette attente, avant spawn.
            self._flush_start_records(wait=True)
            script, folder = found
            args = [NO_STEAM_FLAG, "+connect", address, "+password", password]
            try:
                if self._managed_client_dispatch:
                    # Le spawn réel et la dernière validation sont atomiques face à cancel.
                    # L'observation du processus dans launch_client reste hors verrou.
                    def dispatch(spawn):
                        with self.lock:
                            self._require_local_go(lobby, go)
                            if self._local_dispatching != go or self._local_launch_go is not None:
                                raise ActionRefused("lancement local déjà effectué")
                            client = spawn()
                            # Le processus existe avant son observation lente. Le conserver
                            # dès le spawn évite un second client si le lobby est remplacé
                            # pendant cette observation et que sa réservation est effacée.
                            self._client = client
                            self._local_launch_go = go
                            self._go_delivered.add(HOST_SIDE)
                            return client
                    client = self._client_launcher(script, args, cwd=folder, dispatch=dispatch)
                else:
                    # Le lanceur injecté représente l'opération de dispatch complète.
                    with self.lock:
                        self._require_local_go(lobby, go)
                        self._local_launch_go = go
                        self._go_delivered.add(HOST_SIDE)
                    client = self._client_launcher(script, args, cwd=folder)
            except (ClientLaunchError, OSError) as exc:
                return self._local_client_error(exc, lobby)
            message = f"client PZ lancé sans Steam : vérifiez en jeu la connexion à {address}"
            with self.lock:
                # Conserver aussi le processus injecté avant tout contrôle ou I/O
                # susceptible de refuser le résultat d'un ancien lobby.
                if not self._managed_client_dispatch:
                    self._client = client
                self._require_start_lobby(HOST_SIDE, lobby, allow_started=True)
                if self.state.start.go == go and not self._referee():
                    self.state.log(message)
        finally:
            with self.lock:
                if self.state.start.lobby_id == lobby and self._local_dispatching == go:
                    self._local_dispatching = None
            # La dernière autorisation native peut elle-même constater l'expiration.
            # Une panne du journal reste observable, sans devenir une panne de PZ.
            self._flush_start_records(wait=True)
        with self.lock:
            # L'écriture aussi peut traverser une invalidation : aucun succès ancien.
            self._require_start_lobby(HOST_SIDE, lobby, allow_started=True)
            if self.state.start.go != go or self._referee():
                return True, self._already_launched()[1]
        return True, message

    @property
    def _client_starting(self) -> bool:
        """Vue historique du lancement en cours, dérivée de sa réservation unique."""
        return self._local_dispatching is not None

    def _client_alive(self) -> bool:
        return self._client is not None and self._client.poll() is None

    def _client_install(self) -> tuple[Path, Path] | None:
        """Rend le programme client et le dossier de jeu détecté, ou `None` sans client."""
        folder = detect_pz(self.pz_dir, os.environ, Path.home(), platform=self._platform).path
        if folder is None:
            return None
        script = self._platform.client_file(folder)
        return (script, folder) if os.access(script, os.X_OK) else None

    # -- ouverture des ports (phase 3) ---------------------------------------
    # Hors d'`ACTIONS`, comme l'invitation. Aucun appel réseau sous `self.lock` (AC16) : le fil
    # `ports-open` fait les requêtes, puis reprend le verrou pour publier le résultat.
    def _internal_ports(self, side: str = GUEST_SIDE) -> list[int]:
        """Ports internes de R3, où le jeu et le partage écoutent : ils ne bougent pas (P9F7).

        `side` vaut `A` en mode arbitre seulement (P9F14) : ses ports de jeu et son écouteur de
        partage, à côté de celui de B.
        """
        ports = self.runtime["ports"][side]
        return [ports["game"], ports["udp"], self._share_port(side)]

    def _share_port(self, side: str = GUEST_SIDE) -> int:
        """Port où écoute le partage d'un camp : `share_port` pour B, le suivant pour A (P9F14)."""
        offset = SIDE_A_SHARE_OFFSET if side == HOST_SIDE else 0
        return self.runtime["share_port"] + offset

    def _upnp_ports(self, side: str = GUEST_SIDE) -> list[tuple[int, str]]:
        """Les trois couples externes de R3 (P9F7) : `upnp_ports.external_ports`, ceux qui voyagent.

        Des externes invalides (refusés au clic, AC13) sont remplacés par les internes, pour que
        la vue neutre nomme encore trois ports. Ceux de A (P9F14) sont ceux de B décalés de
        `SIDE_A_EXTERNAL_OFFSET` (`upnp.side_a_couples`) ; impossibles, ce sont aussi les internes.
        """
        cfg = upnp.merged_config(self.runtime)
        if side == HOST_SIDE:
            couples = upnp.side_a_couples(cfg, SIDE_A_EXTERNAL_OFFSET) if isinstance(cfg, dict) else None
            if couples is not None:
                return couples
        elif upnp.external_ports_ok(cfg):
            return upnp.external_couples(cfg)
        return list(zip(self._internal_ports(side), (UDP, UDP, TCP)))

    def _invite_externals(self, side: str = GUEST_SIDE) -> list[int] | None:
        """Externes que l'invitation vers une adresse saisie porte, ou `None` avant tout essai."""
        attempted = self._ports_attempted_a if side == HOST_SIDE else self._ports_attempted
        return self._live_externals(side) if attempted else None

    def _stale_invite(self) -> bool:
        """Vrai si les externes à porter ne sont plus ceux de l'invitation servie (revue P9F7 A1)."""
        if self._invite_externals() != self._invite_built_externals:
            return True
        built_a = self._invite_built_externals_a
        return self._referee() and self._invite_externals(HOST_SIDE) != built_a

    def _opening(self, side: str) -> dict[str, Any]:
        return self._ports_opening_a if side == HOST_SIDE else self._ports_opening

    def _live_externals(self, side: str = GUEST_SIDE) -> list[int]:
        """Externes que l'invitation porte (P9F7) : ceux réellement ouverts par une ouverture
        `mapped` dont le bail court encore, sinon les externes configurés."""
        opening = self._opening(side)
        if opening.get("status") == upnp.MAPPED and self._ports_ledger.proposal() == upnp.PROPOSAL_LIVE:
            ports = [item.get("port") for item in opening.get("ports", [])]
            if len(ports) == upnp.MAPPING_COUNT and all(isinstance(p, int) for p in ports):
                return ports
        return [port for port, _ in self._upnp_ports(side)]

    def _ports_view(self, side: str = GUEST_SIDE) -> dict[str, Any]:
        """Copie de l'état d'ouverture ; le neutre nomme les ports et le bail avant le clic (R8).

        Le registre (`upnp.Ledger`) dit si la dernière proposition `mapped` vaut encore, sur son
        horloge monotone (P9F3) : échue, un `mapped` redevient la forme neutre, marquée `expired`,
        sans l'adresse qu'il proposait (C5) ; quel que soit le dernier résultat (un nouvel essai
        en échec, une ouverture en cours), la vue porte `expired`, pour que l'UI la retire du
        champ (C5, P9F2). `expires_at` (heure murale) n'est que l'heure affichée. La vue de A
        (P9F14) suit les mêmes règles ; avertissement et constat d'adresse ne sont dits qu'une
        fois, dans celle de B.
        """
        view = copy.deepcopy(self._opening(side))
        if self._ports_ledger.proposal() == upnp.PROPOSAL_EXPIRED:
            if view["status"] == upnp.MAPPED:
                view = {"status": PORTS_IDLE, "expired": True}
            else:
                view["expired"] = True
        cfg = upnp.merged_config(self.runtime)
        if view["status"] in (PORTS_IDLE, PORTS_IN_PROGRESS):
            internal = self._internal_ports(side)
            view.setdefault(
                "ports",
                [
                    {"port": p, "protocol": t, "internal": i}
                    for (p, t), i in zip(self._upnp_ports(side), internal)
                ],
            )
            view.setdefault("lease_s", cfg.get("lease_s") if isinstance(cfg, dict) else None)
        if side == HOST_SIDE:
            return view
        # P9F7 : avertissement d'un externe sous 49152, et adresse non publique dite avant l'essai.
        warning = upnp.low_port_warning(cfg)
        if warning is not None:
            view["warning"] = warning
        reach = self._reach_note()
        if reach is not None:
            view["not_public"] = reach
        return view

    def _reach_note(self) -> str | None:
        """Pourquoi aucune redirection ne rendra le duel joignable, ou `None` (P9F7).

        L'adresse saisie pour l'invitation, si c'est une IPv4 privée ou partagée (CGNAT), ou une
        adresse non publique déjà lue sur la box par une ouverture précédente. La vue ne porte
        que ce constat, jamais l'adresse lue (R5).
        """
        entered = self._entered_address
        if entered is not None and _ipv4_literal(entered) and not upnp.is_public(entered):
            return NOT_PUBLIC_TEXT
        if self._router_not_public:
            return ROUTER_NOT_PUBLIC_TEXT
        return None

    def open_ports(self) -> tuple[bool, str]:
        """Lance l'ouverture des trois mappings, à la demande de l'hôte, au lobby d'un duel réel.

        En mode arbitre (P9F14), le même clic ouvre ensuite les trois mappings du camp A, sur le
        même fil et après ceux de B : six en tout. Le résultat de A est publié à part
        (`ports_opening.A`) ; un échec de A ne touche ni le résultat ni les mappings de B.
        """
        with self.lock:
            if not self.real:
                return False, "not available in simulated mode"
            if self._closing:
                return False, "the service is stopping"
            phase = self.state.phase
            if phase != "lobby":
                return False, f"only in the lobby, phase {phase}"
            if PORTS_IN_PROGRESS in (self._ports_opening["status"], self._ports_opening_a["status"]):
                return False, "an opening is already in progress"
            ports = self._upnp_ports()
            internal = self._internal_ports()
            cfg = upnp.merged_config(self.runtime)
            invalid = upnp.validate(cfg, ports)
            referee = self._referee()
            if invalid is not None:
                # Aucun fil, aucun paquet : la configuration est refusée avant tout (AC13).
                self._ports_opening = self._invalid_opening(invalid, ports, internal)
                if referee:
                    side_a = self._upnp_ports(HOST_SIDE)
                    self._ports_opening_a = self._invalid_opening(
                        invalid, side_a, self._internal_ports(HOST_SIDE)
                    )
                self.state.log(f"port opening: {upnp.INVALID_CONFIG}", "warn")
                return False, f"invalid configuration: {invalid['key']}"
            assert isinstance(cfg, dict)
            self._ports_cfg = dict(cfg)
            self._ports_opening = {"status": PORTS_IN_PROGRESS}
            ports_a = self._side_a_opening(cfg) if referee else None
            # Revue P9F14 A1 : les deux ouvertures se réservent des externes disjoints, repli
            # compris. B ne se replie jamais sur un préféré de A ; A ne touche, ni en préféré ni
            # en repli, aucun couple que B peut poser. `_attempt` efface avant d'ajouter : sans
            # cela, A écraserait un repli de B, et le lanceur de B joindrait le serveur de A.
            reserved_b = frozenset(port for port, _ in ports_a or ())
            # Le repli (P9F7) peut poser ses propres couples : tous sont possiblement posés.
            self._ports_pending = [
                *ports, *upnp.fallback_candidates(cfg, ports, reserved=reserved_b)
            ]
            reserved_a = frozenset(port for port, _ in self._ports_pending)
            if ports_a is not None:
                self._ports_pending_a = [
                    *ports_a, *upnp.fallback_candidates(cfg, ports_a, reserved=reserved_a)
                ]
            click = (self._clock(), self._ports_ledger.clock())
            self.state.log("port opening requested")
            self._ports_thread = threading.Thread(
                target=self._run_opening,
                args=(dict(cfg), ports, click, ports_a, reserved_b, reserved_a),
                name="ports-open",
                daemon=True,
            )
            self._ports_thread.start()
        return True, "opening ports"

    def _invalid_opening(
        self, invalid: dict, ports: list[tuple[int, str]], internal: list[int]
    ) -> dict[str, Any]:
        return {
            **invalid,
            "ports": [
                {"port": p, "protocol": t, "internal": i} for (p, t), i in zip(ports, internal)
            ],
            "manual": upnp.manual_instruction(ports, internal),
        }

    def _side_a_opening(self, cfg: dict) -> list[tuple[int, str]] | None:
        """Prépare l'ouverture de A (P9F14), sous `self.lock` : ses couples, ou `None` s'ils ne
        se dérivent pas de ceux de B sans les croiser — refus annoncé sur A seul, B continue."""
        internal_a = self._internal_ports(HOST_SIDE)
        ports_a = upnp.side_a_couples(cfg, SIDE_A_EXTERNAL_OFFSET)
        if ports_a is None:
            fallback = list(zip(internal_a, (UDP, UDP, TCP)))
            refused = {"status": upnp.INVALID_CONFIG, "key": SIDE_A_PORTS_REFUSED}
            self._ports_opening_a = self._invalid_opening(refused, fallback, internal_a)
            self.state.log(f"port opening (side A): {upnp.INVALID_CONFIG}", "warn")
            return None
        self._ports_opening_a = {"status": PORTS_IN_PROGRESS}
        return ports_a

    def _run_opening(
        self,
        cfg: dict,
        ports: list[tuple[int, str]],
        click: tuple[float, float],
        ports_a: list[tuple[int, str]] | None = None,
        reserved_b: frozenset[int] = frozenset(),
        reserved_a: frozenset[int] = frozenset(),
    ) -> None:
        """Corps du fil `ports-open` : B, puis A en mode arbitre (P9F14), chacun fusionné à part.

        A ne commence qu'une fois B fusionné : quoi qu'il arrive à A, le résultat et les mappings
        de B sont déjà publiés et retenus. Un arrêt engagé entre les deux n'ouvre pas A.
        """
        self._open_side(GUEST_SIDE, cfg, ports, click, reserved_b)
        if ports_a is None:
            return
        if self._ports_cancel.is_set():
            with self.lock:
                if not self._ports_abandoned:
                    # Rien n'est parti vers la box pour A : rien n'est possiblement posé.
                    self._ports_pending_a = []
                    self._ports_opening_a = {"status": upnp.NO_GATEWAY, "reason": upnp.CANCELLED}
            return
        self._open_side(HOST_SIDE, cfg, ports_a, click, reserved_a)

    def _open_side(
        self,
        side: str,
        cfg: dict,
        ports: list[tuple[int, str]],
        click: tuple[float, float],
        reserved: frozenset[int] = frozenset(),
    ) -> None:
        """Une ouverture : le réseau hors du verrou, la fusion sous le verrou.

        `click` porte l'heure murale (affichée) et l'heure du registre (décisions) du clic. Une
        fusion qui lève ne laisse ni l'ouverture bloquée en `in_progress` ni ses mappings oubliés
        (revue I3) : `_merge_failed` retient tous ses couples, à vérifier avant tout retrait, et
        publie un statut terminal.
        """
        internal = self._internal_ports(side)
        try:
            result, gateway, cleared = upnp.open_ports(
                cfg,
                ports,
                self._upnp_target,
                self._ports_cancel,
                internal=internal,
                fallback=True,
                reserved=reserved,
            )
        except Exception as exc:  # noqa: BLE001 - `upnp` promet de ne rien lever ; dernier filet
            LOGGER.warning("port opening failed (%s)", type(exc).__name__)
            result = {
                "status": upnp.NO_GATEWAY,
                "reason": upnp.UNREADABLE,
                "ports": [
                    {"port": p, "protocol": t, "internal": i}
                    for (p, t), i in zip(ports, internal)
                ],
                "manual": upnp.manual_instruction(ports, internal),
            }
            gateway, cleared = None, []
        with self.lock:
            try:
                self._merge_opening(result, gateway, cleared, cfg, click, side)
            except Exception as exc:  # noqa: BLE001 - dernier filet : jamais d'ouverture bloquée
                LOGGER.warning("port opening result could not be merged (%s)", type(exc).__name__)
                self._merge_failed(ports, gateway, cfg, click, side)

    def _lease_terms(self, cfg: dict, click: tuple[float, float]) -> dict[str, Any]:
        wall, started = click
        return {
            "started": started,
            "expires_at": wall + cfg["lease_s"],
            "lease_s": cfg["lease_s"],
            "description": cfg["description"],
        }

    def _settle_side(self, side: str, view: dict[str, Any]) -> None:
        """Publie l'issue d'une ouverture de `side` : plus rien d'elle n'est en attente."""
        if side == HOST_SIDE:
            self._ports_pending_a = []
            self._ports_attempted_a = True
            self._ports_opening_a = view
        else:
            self._ports_pending = []
            self._ports_attempted = True
            self._ports_opening = view

    def _merge_opening(
        self,
        result: dict,
        gateway: upnp.Gateway | None,
        cleared: Sequence[tuple[int, str]],
        cfg: dict,
        click: tuple[float, float],
        side: str = GUEST_SIDE,
    ) -> None:
        """Publie le résultat et le confie au registre des mappings (P9F3).

        Appelé sous `self.lock`. Le journal d'état ne reçoit que le statut, jamais l'adresse (R5).
        Le registre est servi en premier : quoi qu'il arrive ensuite, les mappings actifs sont
        retenus. S'il a déjà commencé son retrait, l'arrêt le videra une seconde fois ; s'il a déjà
        rendu la main en abandonnant cette ouverture (couples nommés), rien n'est fusionné (C1).

        `expires_at` vaut heure du clic + `lease_s` : une borne conservatrice (C6), jamais
        postérieure à l'expiration réelle d'un mapping, puisque chaque bail ne commence qu'à son
        `AddPortMapping`, après la découverte et les requêtes précédentes. C'est l'heure affichée ;
        les décisions, elles, se prennent sur l'horloge monotone du registre. `side` vaut `A`
        pour la seconde ouverture du mode arbitre (P9F14), publiée et journalisée à part.
        """
        if self._ports_abandoned:
            return
        terms = self._lease_terms(cfg, click)
        self._ports_ledger.record(result, gateway, cleared, **terms)
        status = result.get("status")
        view = dict(result)
        if status == upnp.MAPPED:
            view["expires_at"] = terms["expires_at"]
        self._settle_side(side, view)
        # Le dernier constat de la box fait foi (revue P9F7 A3) : une adresse publique lue efface
        # un « non publique » d'une ouverture précédente ; une adresse inconnue ne tranche pas.
        if result.get("address_note") == upnp.NOTE_NOT_PUBLIC:
            self._router_not_public = True
        elif status == upnp.MAPPED and upnp.is_public(result.get("address")):
            self._router_not_public = False
        label = "port opening (side A)" if side == HOST_SIDE else "port opening"
        level = "info" if status == upnp.MAPPED else "warn"
        self.state.log(f"{label}: {status}", level)
        if result.get("first_refused"):
            self.state.log(f"{label}: router refused the configured ports, fallback range used")
        # L'invitation porte les externes réellement ouverts (P9F7) : un repli les change. La
        # comparaison se fait avec ceux de l'invitation servie, pas avec la vue d'avant la fusion,
        # déjà passée par `in_progress` (revue P9F7 A1).
        if self._stale_invite() and self.real and self.state.phase == "lobby":
            self.state.invite = self._build_invite(self._invite_mod)

    def _merge_failed(
        self,
        ports: list[tuple[int, str]],
        gateway: upnp.Gateway | None,
        cfg: dict,
        click: tuple[float, float],
        side: str = GUEST_SIDE,
    ) -> None:
        """Filet d'une fusion en échec (revue I3), sous `self.lock`, sans rien qui puisse lever.

        Avec une box, les trois couples sont retenus comme possiblement posés, et le statut
        terminal est un `refused` illisible qui les nomme ; sans box, `no_gateway`. L'issue réelle
        de l'ouverture étant inconnue, ces couples ne sont jamais présumés à nous (revue P9F3 A1) :
        `Ledger.suspect` les fait vérifier auprès de la box avant toute suppression à l'arrêt, et
        laisse intacts ceux qu'une fusion partielle a déjà retenus.
        """
        if self._ports_abandoned:
            return
        internal = self._internal_ports(side)
        dicts = [{"port": p, "protocol": t, "internal": i} for (p, t), i in zip(ports, internal)]
        self._settle_side(side, self._opening(side))
        if self._stale_invite() and self.real and self.state.phase == "lobby":
            self.state.invite = self._build_invite(self._invite_mod)
        if gateway is not None:
            terms = self._lease_terms(cfg, click)
            # Le repli (P9F7) a pu poser ses couples : eux aussi sont vérifiés avant tout retrait.
            # Tous ses candidats, chacun avec le port interne où il arriverait (revue P9F7 A2).
            alternate = upnp.fallback_candidates(cfg, ports, internal)
            inner = {**dict(zip(ports, internal)), **alternate}
            self._ports_ledger.suspect(
                gateway,
                [*ports, *alternate],
                expires_at=terms["expires_at"],
                description=terms["description"],
                internal=inner,
            )
            view = {
                "status": upnp.REFUSED,
                "failure": upnp.UNREADABLE,
                "ports": dicts,
                "still_active": list(dicts),
                "manual": upnp.manual_instruction(ports, internal),
            }
        else:
            view = {
                "status": upnp.NO_GATEWAY,
                "reason": upnp.UNREADABLE,
                "ports": dicts,
                "manual": upnp.manual_instruction(ports, internal),
            }
        if side == HOST_SIDE:
            self._ports_opening_a = view
        else:
            self._ports_opening = view

    def _report_release(self, released: upnp.Released) -> None:
        """Consigne l'issue d'un retrait : port et protocole seulement, jamais d'adresse (R6)."""
        with self.lock:
            if released.foreign:
                named = ", ".join(f"{port}/{protocol}" for port, protocol in released.foreign)
                message = (
                    f"port mappings left in place at shutdown: {named} "
                    "now belong to another device on the network"
                )
                LOGGER.info(message)
                self.state.log(message)
            if released.failed:
                named = ", ".join(f"{port}/{protocol}" for port, protocol in released.failed)
                message = f"could not remove port mappings at shutdown: {named}"
                LOGGER.warning(message)
                self.state.log(message, "warn")
            elif not released.foreign:
                self.state.log("port mappings removed")

    def _release_ports(self) -> None:
        """Arrêt (R6) : arrête l'ouverture en cours, puis fait retirer par le registre ce qu'il retient.

        Ni découverte ni description : le registre joint chaque box par la passerelle gardée de
        son ouverture, et décide seul, mapping par mapping, s'il supprime directement (à nous) ou
        s'il vérifie d'abord (peut-être à un tiers). Rien n'est envoyé quand rien n'est retenu
        (AC24). Toutes les requêtes du retrait, toutes box et les deux passes confondues, tiennent
        dans `MAPPING_COUNT` délais de requête (R6, revue A4/I4) : le temps passé à attendre le
        fil d'ouverture n'en est pas décompté. Les échecs ne nomment que port et protocole.

        C1 (P9F2) : l'arrêt ne rend pas la main avant d'avoir retiré ce que l'ouverture en cours a
        posé, ou d'avoir abandonné cette ouverture en nommant ses couples. Une fusion qui arrive
        après le premier retrait dépose ses mappings dans le registre, que la seconde passe vide.
        Une ouverture qui n'a pas fusionné après la seconde attente est abandonnée sous le verrou
        (`_ports_abandoned`) : ce qu'elle rendra ensuite n'est plus fusionné, et ses couples sont
        nommés comme possiblement encore ouverts. Attentes bornées : la découverte et une requête,
        puis une requête encore en vol. Pire cas : `discovery_timeout_s` + (`MAPPING_COUNT` + 2)
        × `request_timeout_s`.
        """
        self._ports_cancel.set()
        with self.lock:
            thread, cfg = self._ports_thread, self._ports_cfg
        if thread is not None and cfg is not None:
            # L'ouverture s'arrête à sa frontière de requête suivante : au plus une requête,
            # ou la découverte, encore en vol. Elle fusionne elle-même son résultat.
            thread.join(cfg["discovery_timeout_s"] + cfg["request_timeout_s"])
        with self.lock:
            self._ports_released = True
            pending = bool(self._ports_pending) or bool(self._ports_pending_a)
            # P9F14 : en mode arbitre, six mappings, et le budget de retrait suit.
            sides = 2 if self._referee() else 1
        if cfg is None:
            return
        timeout_s, max_bytes = cfg["request_timeout_s"], cfg["max_response_bytes"]
        deadline = upnp.deadline_in(sides * upnp.MAPPING_COUNT * timeout_s)
        released = self._ports_ledger.release(timeout_s, max_bytes, deadline)
        if pending and thread is not None:
            LOGGER.warning("port opening still running at shutdown")
            # Une requête encore en vol, puis la fusion sous le verrou ; cette attente ne mange
            # pas le budget des suppressions.
            waited = time.monotonic()
            thread.join(timeout_s)
            deadline += time.monotonic() - waited
        with self.lock:
            abandoned = [*self._ports_pending, *self._ports_pending_a]
            if abandoned:
                self._ports_abandoned = True
                self._ports_pending = []
                self._ports_pending_a = []
        released.extend(self._ports_ledger.release(timeout_s, max_bytes, deadline))
        if released.tried:
            self._report_release(released)
        if abandoned:
            named = ", ".join(f"{port}/{protocol}" for port, protocol in abandoned)
            message = (
                f"port opening abandoned at shutdown: {named} may stay open on the router "
                "until their lease ends"
            )
            with self.lock:
                LOGGER.warning(message)
                self.state.log(message, "warn")

    # -- invitation ------------------------------------------------------
    # Hors d'`ACTIONS`, comme le premier lancement (H6). Rien ici ne touche au réseau (AC58).
    def set_invite_address(self, address: object) -> tuple[bool, str]:
        """Retient l'adresse saisie ; un refus ne la cite pas et garde la précédente."""
        mod = self._read_mod() if self.real and is_usable_address(address) else None
        with self.lock:
            if not self.real or self.state.phase != "lobby":
                return False, INVITE_CLOSED
            if not is_usable_address(address):
                return False, ADDRESS_REFUSED
            self._entered_address = address
            self.state.invite = self._build_invite(mod)
            self.state.log("invitation address updated")
        return True, "invitation address updated"

    def guest_launcher(self) -> bytes:
        """Rend le `.bat` de l'invitation, ou lève `LauncherRefused`. Rien n'est écrit sur disque."""
        with self.lock:
            if not self.real or self.state.phase != "lobby":
                raise LauncherRefused(INVITE_CLOSED)
            self._refresh_share_invite()
            if self._launcher is None:
                raise LauncherRefused(self._launcher_refusal)
            return self._launcher

    def side_launcher(self, side: str) -> bytes:
        """Le `.bat` du camp `side` (P9F14) : B est celui de `guest_launcher` ; A n'existe qu'en
        mode arbitre. Lève `LauncherRefused` sinon. Rien n'est écrit sur disque."""
        if side == GUEST_SIDE:
            return self.guest_launcher()
        with self.lock:
            if not self.real or self.state.phase != "lobby":
                raise LauncherRefused(INVITE_CLOSED)
            if side != HOST_SIDE or not self._referee():
                raise LauncherRefused(SIDE_A_UNAVAILABLE)
            self._refresh_share_invite()
            if self._launcher_a is None:
                raise LauncherRefused(self._launcher_refusal_a)
            return self._launcher_a

    def _read_mod(self) -> tuple[str, ...] | LauncherRefused:
        """Lit et hache le mod, jamais sous `self.lock` : un disque lent figerait `/api/state`."""
        try:
            return read_mod(MOD_SRC)
        except LauncherRefused as refused:
            return refused

    def _open_invite(self, mod: tuple[str, ...] | LauncherRefused | None) -> None:
        """Ouvre l'invitation d'un lobby : seul appel à `local_ip`, jeton neuf, revanche comprise.

        `mod` vient de `_read_mod`, appelé avant le verrou ; `None` hors du vrai mode. En mode
        arbitre (P9F14), A reçoit son propre jeton : un lien ne sert jamais l'autre camp.
        """
        self._detected_ip = local_ip() if self.real else CLIENT_HOST
        self._share_token = token_hex(SHARE_TOKEN_BYTES)
        if self._referee():
            self._share_token_a = token_hex(SHARE_TOKEN_BYTES)
        if self.real:
            self._open_share()
        self.state.invite = self._build_invite(mod)

    def _open_share(self) -> None:
        """Un port pris laisse le lobby ouvert, mais empêche le lanceur de ce camp : pas de go."""
        port = self.runtime["share_port"]
        poll_s = self.runtime["tick_ms"] / MS_PER_S
        peer_max = self.runtime["share_connections_per_peer"]
        context = {"lobby_id": self.state.start.lobby_id,
                   "request_timeout_s": self.go_timing["go_request_timeout_s"]}
        try:
            self._share = ShareServer(_SideShare(self, GUEST_SIDE), self._share_token, port,
                                      poll_s, peer_max=peer_max, side=GUEST_SIDE, **context)
        except OSError:
            self.state.log(f"share link unavailable: TCP port {port} could not be opened", "warn")
        if not self._referee():
            return
        port = self._share_port(HOST_SIDE)
        try:
            self._share_a = ShareServer(
                _SideShare(self, HOST_SIDE), self._share_token_a, port, poll_s,
                peer_max=peer_max, side=HOST_SIDE, **context
            )
        except OSError:
            self.state.log(
                f"share link of side A unavailable: TCP port {port} could not be opened", "warn"
            )

    def _close_share(self, *, expected_start: StartView | None = None) -> None:
        """Idempotent, à toute sortie du lobby. `close` attend l'écouteur, hors du verrou."""
        with self.lock:
            if expected_start is not None and self.state.start is not expected_start:
                return  # Le nettoyage différé appartient au démarrage remplacé.
            share, self._share = self._share, None
            share_a, self._share_a = self._share_a, None
            self._share_token = None
            self._share_token_a = None
            for listener in (share, share_a):
                revoke = getattr(listener, "revoke", None)
                if revoke is not None:
                    revoke()
            if share is None and share_a is None:
                return
            # Une copie : `snapshot` a pu rendre ce dictionnaire à un lecteur encore en cours.
            closed = {"link": None, "qr_text": None, "share_available": False}
            invite = {**self.state.invite, **closed}
            if isinstance(invite.get(HOST_SIDE), dict):
                invite[HOST_SIDE] = {**invite[HOST_SIDE], **closed}
            self.state.invite = invite
        for listener in (share, share_a):
            if listener is not None:
                listener.close()

    def _share_available(self, side: str) -> bool:
        share = self._share_a if side == HOST_SIDE else self._share
        return share is not None and share.available

    def _refresh_share_invite(self) -> None:
        """Sous `self.lock`, projette la disponibilité actuelle avec ses liens et lanceurs.

        Une ouverture tardive ou une révocation ne doit pas attendre une nouvelle adresse
        ou une passe du moteur pour apparaître dans `/api/state` et dans le lanceur local.
        Le mod déjà lu est réutilisé : aucun accès disque sous le verrou.
        """
        if not self.real or self.state.phase != "lobby" or not self.state.invite:
            return
        sides = SIDES if self._referee() else (GUEST_SIDE,)
        for side in sides:
            invite = self.state.invite.get(HOST_SIDE, {}) if side == HOST_SIDE else self.state.invite
            if invite.get("share_available", False) != self._share_available(side):
                self.state.invite = self._build_invite(self._invite_mod)
                return

    def _build_invite(self, mod: tuple[str, ...] | LauncherRefused | None) -> dict:
        """Rend l'invitation et génère son `.bat`, une fois : le code porte sur les octets servis.

        Appelé sous `self.lock` : `mod`, lu et haché avant par `_read_mod`, n'y est qu'assemblé.
        L'invitation de B reste à la racine, comme en mode hôte ; en mode arbitre (P9F14), celle
        de A, complète elle aussi, est rangée sous la clé `A`.
        """
        self._invite_mod = mod
        invite, self._launcher, refusal = self._side_invite(GUEST_SIDE, mod)
        if refusal is not None:
            self._launcher_refusal = refusal
        self._launcher_a = None
        self._launcher_refusal_a = SIDE_A_UNAVAILABLE
        if not self._referee():
            return invite
        invite_a, self._launcher_a, refusal_a = self._side_invite(HOST_SIDE, mod)
        if refusal_a is not None:
            self._launcher_refusal_a = refusal_a
        invite["side"] = GUEST_SIDE
        invite_a["side"] = HOST_SIDE
        invite[HOST_SIDE] = invite_a
        return invite

    def _side_invite(
        self, side: str, mod: tuple[str, ...] | LauncherRefused | None
    ) -> tuple[dict, bytes | None, str | None]:
        """L'invitation d'un camp, son `.bat` (ou `None`) et la raison d'un refus (ou `None`)."""
        invite = self._invite_fields(side)
        if not self.real:
            return invite, None, None
        if not invite["share_available"]:
            refusal = invite["launcher_refused"] = invite[SHARE_TEXT]
            return invite, None, refusal
        # P9F18 : sans l'option, le `.bat` ne demande rien et l'invitation ne porte aucun code.
        check = self.state.config.get(LAUNCHER_CHECK) is True
        token = self._share_token_a if side == HOST_SIDE else self._share_token
        # Le lien fixe déjà l'adresse, le port externe éventuel et le jeton. Sans lien,
        # build_launcher refuse d'abord l'adresse ou le mot de passe, comme auparavant.
        base = invite["link"].rsplit("/", 1)[0] if invite["link"] else ""
        try:
            launcher = build_launcher(
                invite["address"], invite["port"], invite["password"], mod, check=check,
                invitation={
                    "side": side, "lobby_id": self.state.start.lobby_id, "token": token,
                    "ready_url": base + "/ready", "status_url": base + "/start",
                    **self.go_timing,
                    "guest_wait_s": self.guest_wait_s,
                },
            )
        except LauncherRefused as refused:
            return invite, None, str(refused)
        if check:
            invite["launcher_code"] = launcher_code(launcher)
            invite["launcher_code_text"] = LAUNCHER_CODE_TEXT.format(name=LAUNCHER_NAME)
        return invite, launcher, None

    def _invite_fields(self, side: str = GUEST_SIDE) -> dict:
        """Seule source de l'invitation d'un camp.

        `invite` sort par l'API. En mode hôte, jamais `host_password` : il reste l'accès de
        l'hôte, sur cette machine. En mode arbitre (P9F14), personne ne joue ici : il devient
        l'accès du joueur A, et l'invitation de A le porte comme celle de B porte `password`.
        """
        config = self.state.config
        port_side = side if self.real else HOST_SIDE
        password = config["host_password"] if side == HOST_SIDE else config["password"]
        available = self._share_available(side)
        token = self._share_token_a if side == HOST_SIDE else self._share_token
        invite = {
            "ip": self._detected_ip,
            "port": self.runtime["ports"][port_side]["game"],
            "password": password,
            "code": config["code"],
            "address": None,
            "link": None,
            "qr_text": None,
            "share_available": available,
            "needs_address": False,
            "scope": SCOPE_MOCK,
            "scope_text": SCOPE_MOCK_TEXT,
        }
        if not self.real:
            return invite
        if side == HOST_SIDE:
            self._invite_built_externals_a = self._invite_externals(side)
        else:
            self._invite_built_externals = self._invite_externals(side)
        invite[REMATCH_NOTE] = REMATCH_NOTE_TEXT
        if not available:
            invite[SHARE_TEXT] = SHARE_UNAVAILABLE_TEXT.format(port=self._share_port(side))
        detected = self._detected_ip if is_usable_address(self._detected_ip) else None
        address = self._entered_address or detected
        if address is None:
            invite["needs_address"] = True
            invite["scope"] = SCOPE_NO_ADDRESS
            invite["scope_text"] = SCOPE_NO_ADDRESS_TEXT
            return invite
        invite["ip"] = invite["address"] = address
        share_port = self._share_port(side)
        if self._entered_address is None:
            invite["scope"] = SCOPE_LAN
            invite["scope_text"] = SCOPE_LAN_TEXT
        else:
            # Une adresse saisie est celle que l'invité vise depuis Internet. Dès qu'une
            # ouverture a été tentée, l'invitation, le `.bat` et le lien portent les ports
            # externes (P9F7) : réellement ouverts s'il y en a, sinon configurés, et le lobby dit
            # la correspondance à recopier dans la box. Sur le réseau local (adresse détectée),
            # rien ne traduit : les ports internes restent.
            externals = self._invite_externals(side)
            invite["scope"] = SCOPE_UNVERIFIED
            if externals is None:
                ports = self.runtime["ports"][side]
                invite["scope_text"] = SCOPE_UNVERIFIED_TEXT.format(
                    game=ports["game"], udp=ports["udp"], share=share_port
                )
            else:
                invite["port"] = externals[0]
                share_port = externals[2]
                invite["scope_text"] = SCOPE_EXTERNAL_TEXT.format(
                    mapping=upnp.correspondence(
                        zip(externals, (UDP, UDP, TCP)), self._internal_ports(side)
                    )
                )
            reach = self._reach_note()
            if reach is not None:
                invite["scope_text"] += " " + reach
        if PASSWORD_ALLOWED.fullmatch(password) is None:
            # Le mot de passe saisi ne peut pas voyager dans un `.bat` (D-H).
            invite["launcher_refused"] = PASSWORD_REFUSED
            return invite
        if not available:
            return invite  # un lien mort ne s'affiche pas
        link = f"http://{address}:{share_port}/{token}/{LAUNCHER_NAME}"
        invite["link"] = invite["qr_text"] = link
        return invite

    # -- moteur ----------------------------------------------------------
    def _begin(
        self, payload: dict, code: str | None = None, host_password: str | None = None
    ) -> None:
        """`code` et `host_password` viennent de la revanche seule, jamais d'un `start`.

        Tout le `payload` se valide ici, avant le premier effet : un refus laisse l'état, les
        mondes et les sauvegardes tels quels.
        """
        preset_id = payload.get("preset", DEFAULT_PRESET)
        if not isinstance(preset_id, str):
            raise ActionRefused("preset refusé : identifiant texte attendu")
        preset = self.preset(preset_id)
        # P9F14 : qui joue. Absent, c'est le duel d'avant ; la revanche relit celui de `config`.
        play = payload.get("mode", PLAY_HOST)
        if not isinstance(play, str) or play not in PLAY_MODES:
            raise ActionRefused(PLAY_MODE_REFUSED)
        # P9F18 : absent, pas de code. La revanche garde cette option, mais génère un fichier
        # et un éventuel code neufs, liés à sa propre autorité d'invitation.
        launcher_check = payload.get(LAUNCHER_CHECK, False)
        if not isinstance(launcher_check, bool):
            raise ActionRefused(LAUNCHER_CHECK_REFUSED)
        pseudo = _text_option(payload, "pseudo", "pseudo")
        password = _text_option(payload, "password", "mot de passe")
        if self.real:
            for label, value in (("pseudo", pseudo), ("mot de passe", password)):
                if value:
                    _check_ini_value(label, value)
        table, settings = self._settled_table(payload, preset)
        if settings is None:
            duration = _duration_of(payload, preset)
            day_length = self._day_length_of(payload, preset)
        else:
            duration = settings["duration_s"]
            day_length = self._day_length_of({"day_length": settings["DayLength"]}, preset)
        cfg = {
            "pseudo": (pseudo or "hôte")[:20],
            "preset": preset["id"],
            "preset_label": preset["label"],
            "duration_s": duration,
            "day_length": day_length,
            "code": code or make_code(),
            "summary": table["summary"],
            "mode": play,
            LAUNCHER_CHECK: launcher_check,
        }
        if settings is not None:
            cfg["settings"] = settings
            cfg["settings_summary"] = world_settings.summary(settings)
            cfg["sandbox"] = world_settings.sandbox_values(settings)
        # `password` ouvre B et part dans l'invitation de B. `host_password` ouvre A : en mode
        # hôte, il ne sert qu'à l'hôte et ne sort jamais de l'invitation ; en mode arbitre
        # (P9F14), il est l'accès du joueur A et part dans l'invitation de A.
        cfg["password"] = password or gen_player_password()
        cfg["host_password"] = host_password or gen_player_password()
        cfg["host_address"] = f"{CLIENT_HOST}:{self.runtime['ports'][HOST_SIDE]['game']}"
        self._invalidate_start("rematch")
        self.state = MatchState(mode=self.mode, config=cfg)
        self._reset_start()
        self._table = table
        self.state.reset_steps()
        # Dès ici et non dans le fil : un second `start` ne doit pas passer entre les deux.
        self.state.phase = "preflight"
        self._stop.clear()
        self.state.log(f"préparation du duel « {preset['label']} » ({duration}s)")
        run = self._run_real if self.real else self._run
        self._thread = threading.Thread(
            target=self._guarded, args=(run,), name="duel-engine", daemon=True
        )
        self._thread.start()

    def _settled_table(
        self, payload: Mapping[str, Any], preset: Mapping[str, Any]
    ) -> tuple[dict, dict | None]:
        """Rend la table à jouer et les réglages complets, ou le preset seul sans `settings`.

        Tout se contrôle ici, avant le premier effet (P9F15) : un réglage refusé nomme sa clé,
        sa borne et la valeur reçue ; la table réglée repasse par `load_table`, comme un
        preset livré. Une durée ou un `day_length` donnés à part doivent dire la même chose.
        """
        raw = payload.get(SETTINGS_FIELD)
        if raw is None:
            return dict(preset), None
        try:
            settings = world_settings.validate(raw, preset)
            table = world_settings.effective_table(preset, settings)
        except world_settings.SettingsRefused as exc:
            raise ActionRefused(str(exc)) from exc
        for key, setting in (("duration_s", "duration_s"), ("day_length", "DayLength")):
            given = payload.get(key)
            if given is not None and given != settings[setting]:
                raise ActionRefused(
                    f"réglage « {setting} » refusé : {settings[setting]!r} dans les réglages, "
                    f"{given!r} dans « {key} »"
                )
        try:
            table = load_table(
                table, self.effects, self.runtime["limits"], file_stem=preset["id"]
            )
        except TableError as exc:
            raise ActionRefused(f"réglages refusés par la table : {exc}") from exc
        return table, settings

    def settings_catalog(self, preset_id: str | None = None) -> dict | None:
        """Le catalogue des réglages, défauts de `preset_id` (sinon du preset par défaut).

        Rend `None` pour un preset inconnu : l'API répond 404.
        """
        try:
            preset = self._catalog_preset(preset_id)
        except ActionRefused:
            return None
        return {
            "preset": None if preset is None else preset["id"],
            "groups": [{"id": key, "label": label} for key, label in world_settings.GROUPS],
            "fields": world_settings.catalog(preset),
            "summary": world_settings.summary(world_settings.defaults(preset)),
            "reset_label": world_settings.RESET_LABEL,
        }

    def _catalog_preset(self, preset_id: str | None) -> Mapping[str, Any] | None:
        try:
            return self.preset(DEFAULT_PRESET if preset_id is None else preset_id)
        except ActionRefused:
            if preset_id is not None:
                raise
            return None

    def _day_length_of(self, payload: Mapping[str, Any], preset: Mapping[str, Any]) -> int:
        """Contrôle la valeur effective : c'est elle que la dérive cherchera dans la table."""
        value = payload.get("day_length")
        value = preset["day_length"] if value is None else value
        known = self.runtime["day_length_minutes"]
        if type(value) is not int or str(value) not in known:
            raise ActionRefused(f"DayLength refusé : valeur attendue parmi {', '.join(known)}")
        return value

    def _guarded(self, run: Callable[[], None]) -> None:
        """Dernier filet : `_redactor` connaît les secrets même si `RealMatch` n'a pas pu naître."""
        try:
            run()
        except Exception as exc:
            self._fail(f"erreur interne: {self._redactor.redact_exception(exc)}")

    def _fail(self, message: str) -> None:
        with self.lock:
            self._invalidate_start("error")
            self.state.phase = "error"
            self.state.error = message
            self.state.log(message, "error")
        self._flush_start_records()
        self._close_share()

    def _run_real(self) -> None:
        with self.lock:
            self.state.phase = "preflight"
            self.state.set_step("preflight", "running")
            self.state.log("préflight : installation, ports, mémoire, mod, réglages, table")
            table = self._table
        with self._setup_lock:
            result = self._measure(table)
        if self._aborted():
            return
        with self.lock:
            self.state.set_step("preflight", "ok" if result.ok else "error", result.detail)
        if not result.ok:
            self._fail("préflight en échec : " + " ; ".join(result.failures))
            return
        match = self._open_match(table, result.values["pz_dir"], result.values["mod_fingerprint"])
        if match is None:
            self._cancel_state()
            return
        try:
            failure = self._drive_match(match)
        except SnapshotError as exc:
            failure = match.redactor.redact(str(exc))
        except Exception as exc:
            # Toute panne, même imprévue, doit passer par `_finish_match` et son arrêt.
            failure = f"lancement impossible : {match.redactor.redact_exception(exc)}"
        self._finish_match(match, failure)

    def _open_match(
        self, table: Mapping[str, Any], pz_dir: str, mod_print: str | None
    ) -> RealMatch | None:
        """Crée le match sous le verrou : `cancel` voit soit `_match`, soit `_stop` ici relu."""
        with self.lock:
            if self._stop.is_set():
                return None
            secrets = MatchSecrets(gen_secret(), gen_secret())
            self._redactor = Redactor(secrets)
            announcer = self._open_announcer(secrets.rcon_password)
            self._match = RealMatch(
                self.state.config,
                table,
                secrets=secrets,
                runtime=self.runtime,
                effects=self.effects,
                zomboid_dir=self.zomboid_dir,
                pz_dir=pz_dir,
                matches_dir=self.matches_dir,
                clock=self._clock,
                monotonic=self._monotonic,
                proofs=self._proofs,
                mod_print=mod_print,
                stop=self._stop,
                server_factory=self._server_factory,
                on_status=self._on_server_status,
                on_state=self._change_state,
                announcer=announcer,
            )
            self.state.match_id = self._match.match_id
            self.state.config["rules_hash"] = self._match.rules_hash
            self.state.phase = "starting"
            self.state.log("préparation des mondes et des réglages")
            return self._match

    def _open_announcer(self, rcon_password: str) -> MatchAnnouncer | None:
        """Rend les annonces du match, `None` sans fabrique, coupées, ou mal réglées.

        Un réglage `announce` invalide ne refuse pas le duel : il se dit dans les logs.
        """
        if self._announcer_factory is None:
            return None
        try:
            return self._announcer_factory(self.runtime, rcon_password)
        except AnnounceError as exc:
            self.state.log(f"annonces en jeu coupées : {exc}", "warn")
            return None

    def _on_server_status(self, side: str, status: str, detail: str) -> None:
        with self.lock:
            apply_status(self.state, side, status, detail)

    def _change_state(
        self, change: Callable[[MatchState], None], *, lobby_id: str | None = None
    ) -> None:
        with self.lock:
            # Un résultat différé du coordinateur est contrôlé avant toute application,
            # y compris la réconciliation des délais ou des présences du nouveau lobby.
            if lobby_id is not None:
                self._require_start_lobby(HOST_SIDE, lobby_id)
            self._reconcile_start()
            previous_phase = self.state.phase
            change(self.state)
            # Un retour du décompte conserve le cycle de démarrage déjà ouvert.
            if previous_phase not in ("lobby", "countdown") and self.state.phase == "lobby":
                self._open_start()
            if (self.state.start.lobby_id is not None
                    and self.state.phase in ("idle", "stopping", "over", "error")):
                self._invalidate_start(self.state.phase)
            self._observe_start()
            left_lobby = self.state.phase not in SHARE_PHASES
        self._flush_start_records()
        if left_lobby:
            self._close_share()

    def _drive_match(self, match: RealMatch) -> str | None:
        """Mène le match jusqu'à sa fin : `cancel` ou une panne en sort plus tôt.

        Rend le motif d'échec, `None` si annulé ou fini, ce que dit `match.result`.
        """
        match.prepare()
        match.record_phase("starting")
        if self._stop.is_set():
            return None
        if not match.launch():
            return match.pair.failure
        match.enter_phase("contract")
        with self.lock:
            self.state.set_step("contract", "running")
        caps = match.wait_caps()
        if self._stop.is_set():
            return None
        if lost := match.lost_server():
            return lost
        if failures := match.verify(caps):
            message = "contrat refusé : " + " ; ".join(failures)
            with self.lock:
                self.state.set_step("contract", "error", message)
            return message
        if self._stop.is_set():
            return None
        match.commit_worlds()
        self._open_lobby(match)
        while not self._stop.wait(match.poll_s):
            if failure := match.pump(int(self._monotonic() * MS_PER_S)):
                return failure
            if match.result is not None:
                break
        return None

    def _open_lobby(self, match: RealMatch) -> None:
        mod = self._read_mod()  # avant le verrou : le hachage du mod ne fige pas `/api/state`
        match.announce_table()
        with self.lock:
            self.state.set_step("contract", "ok", "contrat vérifié sur A et B")
            self.state.set_step("lobby", "running", "en attente des joueurs")
            # Identité, délai et écouteurs apparaissent dans une même publication.
            self.state.phase = "lobby"
            self._open_start()
            match._start_lobby = self.state.start.lobby_id
            self._open_invite(mod)
            self.state.log("lobby ouvert, invitation prête")
        match.enter_phase("lobby")

    def _finish_match(self, match: RealMatch, failure: str | None) -> None:
        """Toute sortie passe ici : arrêt d'abord, puis état final, puis fermeture du journal."""
        with self.lock:
            self._invalidate_start("error" if failure else (
                "over" if match.result is not None else "cancel"
            ))
        self._flush_start_records(wait=True)
        self._close_share()
        match.enter_phase("stopping")
        match.end_notice(self._stop.wait)
        stopped = match.shutdown()
        with self.lock:
            self._match = None
            self._stop_incomplete = self._stop_incomplete or not stopped
        if stopped and match.result is not None:
            # Une annulation venue pendant l'arrêt n'efface pas un match déjà jugé.
            match.enter_phase("over")
            match.close()
            return
        if not stopped:
            failure = STOP_INCOMPLETE
        elif self._stop.is_set():
            failure = None
        if failure is None:
            self._cancel_state()
            match.record_phase("idle")
        else:
            self._fail(failure)
            match.record_phase("error")
        match.close()

    def _run(self) -> None:
        self._phase_preflight()
        if self._aborted():
            return
        self._phase_starting()
        if self._aborted():
            return
        self._phase_contract()
        if self._aborted():
            return
        lobby = self._phase_lobby()
        if lobby is None or self._aborted():
            return
        self._phase_running(lobby)

    def _aborted(self) -> bool:
        if self._stop.is_set():
            self._cancel_state()
            return True
        return False

    def _cancel_state(self, *, lobby_id: str | None = None) -> None:
        with self.lock:
            # Une ancienne pompe ne touche ni un lobby de remplacement ni un cycle
            # déjà nettoyé (journal et partage compris) par un autre chemin d'annulation.
            # Si l'arrêt est encore demandé sans lobby, elle doit finir le retour à idle.
            if (lobby_id is not None and self.state.start.lobby_id != lobby_id
                    and not (self._stop.is_set() and self.state.start.lobby_id is None)):
                return
            self._invalidate_start("cancel")
            self.state.phase = "idle"
            self.state.servers = {"A": "down", "B": "down"}
            self.state.players = {"A": None, "B": None}
            self.state.clock = {"remaining_s": 0, "drift_s": None}
            self.state.invite = {}
            for step in self.state.steps:
                if step["state"] == "running":
                    step["state"] = "pending"
                    step["detail"] = "annulé"
            self.state.set_step("lobby", "pending", "annulé")
            self.state.log("duel annulé", "warn")
            cancelled_start = self.state.start
        self._flush_start_records()
        if lobby_id is None:
            self._close_share()
        else:
            self._close_share(expected_start=cancelled_start)

    def _sleep(self, seconds: float) -> bool:
        end = self._clock() + seconds
        while self._clock() < end:
            if self._stop.is_set():
                return False
            time.sleep(0.05)
        return True

    def _phase_preflight(self) -> None:
        with self.lock:
            self.state.phase = "preflight"
            self.state.set_step("preflight", "running")
            self.state.log("préflight (simulé)")
        self._sleep(1.2)
        with self.lock:
            self.state.set_step("preflight", "ok", "aucun contrôle exécuté (simulé)")

    def _phase_starting(self) -> None:
        with self.lock:
            self.state.phase = "starting"
            self.state.set_step("serverA", "running")
            self.state.log("démarrage serveur A (simulé)")
        if not self._sleep(2.4):
            return self._cancel_state()
        with self.lock:
            self.state.servers["A"] = "up"
            self.state.set_step("serverA", "ok", "démarré (simulé)")
            self.state.set_step("serverB", "running")
            self.state.log("démarrage serveur B (simulé)")
        if not self._sleep(3.6):
            return self._cancel_state()
        with self.lock:
            self.state.servers["B"] = "up"
            self.state.set_step("serverB", "ok", "démarré (simulé)")
            self.state.log("les deux serveurs sont prêts (simulé)")

    def _phase_contract(self) -> None:
        with self.lock:
            self.state.phase = "contract"
            self.state.set_step("contract", "running")
        if not self._sleep(0.8):
            return self._cancel_state()
        with self.lock:
            self.state.set_step("contract", "ok", "contrat non vérifié (simulé)")

    def _phase_lobby(self) -> str | None:
        with self.lock:
            self.state.phase = "lobby"
            self.state.set_step("lobby", "running", "en attente de l'adversaire")
            self._open_invite(None)
            self._open_start()
            self.state.log("lobby ouvert, invitation prête (simulé)")
            lobby = self.state.start.lobby_id
        # Readiness, go et arrivées utilisent le même coordinateur que le mode réel.
        while True:
            if not self._sleep(self.go_timing["go_poll_s"]):
                self._cancel_state(lobby_id=lobby)
                return None
            try:
                self._advance_mock_start(lobby)
                with self.lock:
                    # Même identité après les réponses et écritures lentes, avant
                    # de réconcilier ou modifier le lobby actuellement publié.
                    self._require_start_lobby(HOST_SIDE, lobby)
                    self._reconcile_start()
                    # Admission d'action et entrée en décompte partagent cette section.
                    # Une attente de journal peut libérer le verrou sans lever cette barrière.
                    if (self._mock_start_actions.get(lobby, 0)
                            or not self.state.start.start_eligible()):
                        continue
                    self.state.set_step("lobby", "ok", "les deux joueurs sont connectés")
                    self.state.phase = "countdown"
                    self.state.clock = {"remaining_s": self.state.config["duration_s"], "drift_s": 0}
                    self.state.log("décompte")
                    break
            except ActionRefused:
                self._cancel_state(lobby_id=lobby)
                return None
        n = 3
        while n:
            try:
                with self.lock:
                    self._require_start_lobby(HOST_SIDE, lobby, allow_started=True)
                    self._reconcile_start()
                    present = self.state.start.start_eligible()
                    # Une perte de présence suspend le décompte au tick restant :
                    # l'UI garde le dernier chiffre publié pendant l'attente, puis
                    # reprend avec n à la reconnexion, sans recommencer 3-2-1.
                    if present:
                        self.state.clock["countdown"] = n
            except ActionRefused:
                self._cancel_state(lobby_id=lobby)
                return None
            if not self._sleep(1.0 if present else self.go_timing["go_poll_s"]):
                self._cancel_state(lobby_id=lobby)
                return None
            if present:
                n -= 1
        try:
            with self.lock:
                self._require_start_lobby(HOST_SIDE, lobby, allow_started=True)
                self.state.clock.pop("countdown", None)
        except ActionRefused:
            self._cancel_state(lobby_id=lobby)
            return None
        return lobby

    def _phase_running(self, lobby: str) -> None:
        while True:
            try:
                with self.lock:
                    self._require_start_lobby(HOST_SIDE, lobby, allow_started=True)
                    self._reconcile_start()
                    if self.state.start.start_eligible():
                        cfg = self.state.config
                        self.state.phase = "running"
                        self.state.started_at = self._clock()
                        self.state.clock = {"remaining_s": cfg["duration_s"], "drift_s": 0}
                        self.state.log("match lancé (simulé)")
                        self.state.event("le duel commence")
                        break
            except ActionRefused:
                self._cancel_state(lobby_id=lobby)
                return
            if not self._sleep(self.go_timing["go_poll_s"]):
                self._cancel_state(lobby_id=lobby)
                return
        remaining = cfg["duration_s"]
        kills = {"A": 0, "B": 0}
        while remaining > 0:
            if not self._sleep(1.0):
                return self._cancel_state()
            remaining -= 1
            with self.lock:
                self.state.clock["remaining_s"] = remaining
                self.state.clock["drift_s"] = round(random.uniform(-2, 2), 1)
                if remaining % 2 == 0:
                    for side, other in (("A", "B"), ("B", "A")):
                        n = random.choice([0, 0, 1, 1, 2, 3])
                        if n:
                            kills[side] += n
                            self.state.score[side] += n * 10
                            self.state.event(
                                f"{side} tue {n} zombie{'s' if n > 1 else ''} → "
                                f"{n * 2} chez {other}",
                                side,
                                # Le même fait qu'en réel : la démo montre le fil lisible.
                                {"command": "spawn_pop", "to": other, "n": n * 2},
                            )
                    self.state.threats_per_min = round(random.uniform(1.5, 6.5), 1)
        with self.lock:
            self.state.phase = "over"
            self._invalidate_start("over")
            a, b = self.state.score["A"], self.state.score["B"]
            verdict = "égalité" if a == b else ("victoire A" if a > b else "victoire B")
            self.state.log(f"match terminé — A {a} / B {b} ({verdict}, simulé)")
            self.state.event(f"fin du match — {verdict}")
        self._flush_start_records()
