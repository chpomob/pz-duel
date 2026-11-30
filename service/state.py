"""État partagé du service duel, en mode simulé comme en mode réel."""

from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Literal

from .build_info import build_id

PHASE_LABELS = {
    "idle": "au repos",
    "preflight": "vérifications",
    "starting": "démarrage des serveurs",
    "contract": "vérification du contrat",
    "lobby": "lobby",
    "countdown": "décompte",
    "running": "match en cours",
    "over": "terminé",
    "stopping": "arrêt",
    "error": "erreur",
}

# Le lobby seul affiche à l'hôte son accès : ailleurs, ce mot de passe ne sort pas de l'état.
HOST_SECRET_PHASE = "lobby"
HOST_SECRET = "host_password"

# P9F21, corrigé en P9F26 : les quatre appels de la tenue, dans l'ordre où le mod les pose pour
# chaque joueur. **Source unique** : `service/engine.py` importe cette constante, il ne la
# redéfinit plus. Deux copies de la même liste ont déjà divergé — le lobby annonçait un échec
# sur un appel que le mod ne posait plus.
HOLD_CALLS = ("setInvulnerable", "setZombiesDontAttack", "setInvisible", "setIgnoreMovement")


def held_player(player: str, calls: list[str]) -> dict:
    """Un joueur tenu tel que `/api/state` le publie dans `hold.players`, phrase du lobby comprise.

    « tenu : <pseudo> (4/4) », ou « tenu : <pseudo> (3/4, setInvisible en échec) » : le compte,
    et le premier appel de la séquence qui manque. La page affiche `label` sans rien calculer.
    """
    missing = next((call for call in HOLD_CALLS if call not in calls), None)
    count = f"{len(calls)}/{len(HOLD_CALLS)}"
    detail = count if missing is None else f"{count}, {missing} en échec"
    return {
        "player": player,
        "calls": list(calls),
        "complete": missing is None,
        "label": f"tenu : {player} ({detail})",
    }

LAUNCH_STEPS = [
    ("preflight", "Préflight"),
    ("serverA", "Serveur A"),
    ("serverB", "Serveur B"),
    ("contract", "Contrat"),
    ("lobby", "Lobby"),
]


@dataclass
class Step:
    id: str
    label: str
    state: str = "pending"  # pending | running | ok | error
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class StartView:
    """Projection publique commune aux deux camps, sans autorité ni identifiants secrets.

    `idle` : aucun départ ouvert ; `readiness` : attente de préparation ; `arrival` :
    go commun émis, attente des connexions ; `complete` : arrivée terminée ; `terminated` :
    départ invalidé. Ces phases sont distinctes des phases du match et n'autorisent à elles
    seules ni lancement ni décompte. Une connexion n'est pas une préparation explicite.

    `deadline` désigne l'échéance de la phase active en secondes Unix (UTC), ou `None`
    sans échéance active ; aucune valeur monotone interne n'est publiée. Les clients
    utilisent `remaining_s`, calculé par le service, pour afficher le temps restant
    sans dépendre de leur horloge locale. Un timeout reste verrouillé jusqu'à la décision
    de l'hôte, avec ses camps manquants. Les causes dégradées publiques portent un motif
    et, si applicable, un camp ; jetons d'invitation, mots de passe et autorité restent
    dans le moteur. Elles persistent pendant le match actif. À la terminaison, le
    moteur remplace toute la vue (identité comprise) ; le journal conserve l'historique.
    """

    phase: Literal["idle", "readiness", "arrival", "complete", "terminated"] = "idle"
    explicit_ready: dict = field(default_factory=lambda: {"A": False, "B": False})
    implicit_ready: dict = field(default_factory=lambda: {"A": False, "B": False})
    connected: dict = field(default_factory=lambda: {"A": False, "B": False})
    go: str | None = None
    deadline: float | None = None
    remaining_s: float | None = None
    timeout_latched: bool = False
    timeout_missing: list = field(default_factory=list)
    pending_decision: dict | None = None
    degraded: bool = False
    degraded_causes: list = field(default_factory=list)
    lobby_id: str | None = None
    go_poll_s: float = 1
    go_request_timeout_s: float = 5

    def effective_ready(self, side: str) -> bool:
        return self.explicit_ready[side] or (
            self.implicit_ready[side] and self.connected[side]
        )

    def readiness_approved(self) -> bool:
        """Une continuation de timeout approuve aussi les préparations manquantes.

        Cette décision ne transforme jamais une préparation absente en signal explicite.
        """
        return all(self.effective_ready(side) for side in ("A", "B")) or any(
            cause.get("cause") == "timeout_continuation" and cause.get("phase") == "readiness"
            for cause in self.degraded_causes
        )

    def start_eligible(self) -> bool:
        """Condition du coordinateur ; contrat et sondes restent à vérifier par le match."""
        return bool(
            self.go and self.phase in ("arrival", "complete")
            and not self.timeout_latched and self.pending_decision is None
            and all(self.connected.values())
            and self.readiness_approved()
        )

    def to_dict(self) -> dict:
        # Seulement les champs déclarés de la vue, détachés de l'état mutable du moteur.
        public = asdict(self)
        public["implicit_ready"] = {
            side: self.implicit_ready[side] and self.connected[side] for side in ("A", "B")
        }
        public["start_eligible"] = self.start_eligible()
        return public

    def for_side(self, side: str, *, launch_authorized: bool) -> dict:
        """Statut d'un invité : aucun accès à `config`, `invite` ni aux secrets du moteur."""
        public = self.to_dict()
        for key in ("explicit_ready", "implicit_ready", "connected"):
            public[key] = public[key][side]
        public["side"] = side
        public["launch_authorized"] = launch_authorized
        if not launch_authorized:
            public["go"] = None
        return public


@dataclass
class MatchState:
    phase: str = "idle"
    mode: str = "mock"
    config: dict = field(default_factory=dict)
    steps: list = field(default_factory=list)
    servers: dict = field(default_factory=lambda: {"A": "down", "B": "down"})
    players: dict = field(default_factory=lambda: {"A": None, "B": None})
    invite: dict = field(default_factory=dict)
    clock: dict = field(default_factory=lambda: {"remaining_s": 0, "drift_s": None})
    score: dict = field(default_factory=lambda: {"A": 0, "B": 0})
    threats_per_min: float = 0.0
    events: list = field(default_factory=list)
    error: str | None = None
    logs: list = field(default_factory=list)
    started_at: float | None = None
    version: int = 1
    match_id: str | None = None
    capabilities: dict = field(default_factory=dict)
    result: dict | None = None
    # P9F31 : l'identité du binaire, lue une fois ; `dev` depuis les sources.
    build: dict = field(default_factory=build_id)
    start: StartView = field(default_factory=StartView)

    # --- helpers ---------------------------------------------------------
    def log(self, msg: str, level: str = "info") -> None:
        self.logs.append({"t": time.strftime("%H:%M:%S"), "level": level, "msg": msg})
        if len(self.logs) > 400:
            del self.logs[: len(self.logs) - 400]

    def event(self, text: str, side: str = "-", what: dict | None = None) -> None:
        """Ajoute une ligne au fil ; `what`, s'il est donné, dit le fait sans phrase."""
        line = {"t": time.strftime("%H:%M:%S"), "side": side, "text": text}
        if what:
            line["what"] = what
        self.events.append(line)
        if len(self.events) > 60:
            del self.events[: len(self.events) - 60]

    def reset_steps(self) -> None:
        self.steps = [Step(i, label).to_dict() for i, label in LAUNCH_STEPS]

    def set_step(self, step_id: str, state: str, detail: str = "") -> None:
        for s in self.steps:
            if s["id"] == step_id:
                s["state"] = state
                if detail:
                    s["detail"] = detail
                return

    def public_config(self) -> dict:
        """Rend `config` telle qu'elle sort de l'API ; `self.config` garde tout pour la revanche."""
        if self.phase == HOST_SECRET_PHASE:
            return self.config
        return {key: value for key, value in self.config.items() if key != HOST_SECRET}

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "phase": self.phase,
            "phase_label": PHASE_LABELS.get(self.phase, self.phase),
            "mode": self.mode,
            "config": self.public_config(),
            "steps": self.steps,
            "servers": self.servers,
            "players": self.players,
            "invite": self.invite,
            "clock": self.clock,
            "score": self.score,
            "threats_per_min": self.threats_per_min,
            "events": self.events[-12:],
            "error": self.error,
            "logs": self.logs[-80:],
            "match_id": self.match_id,
            "capabilities": self.capabilities,
            "result": self.result,
            "build": dict(self.build),
            "start": self.start.to_dict(),
        }
