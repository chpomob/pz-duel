"""P10: no server movement controls; client and formatting migration follows in P11/P13."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import test_lua_attribution as lua_mod
from doubles.mini_lua import Lua, LuaError, Table
from test_match import FreezablePlayer
from test_phase3_p9f22 import HudServer

from service.engine import held_player

ROOT = Path(__file__).resolve().parent.parent
MOD_DIR = ROOT / "mods" / "duelcore"
CLIENT = MOD_DIR / "42.21/media/lua/client/DuelHud.lua"
CALLS = ["setInvulnerable", "setZombiesDontAttack", "setInvisible", "setIgnoreMovement"]


class Walker(FreezablePlayer):
    """Un joueur dont la position bouge : ce que le jeu ferait si le verrou fuyait."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.x, self.y = 100.5, 200.5

    def getX(self) -> float:
        return self.x

    def getY(self) -> float:
        return self.y


def test_lobby_sentence_says_the_measured_move_only_when_it_is_not_zero():
    """« (4/4) » immobile ou non mesuré ; « déplacement 0,8 case » sinon, « cases » dès deux.
    Mutation : afficher le déplacement à zéro alourdit chaque ligne du lobby."""
    assert held_player("harumate", CALLS, 0.0)["label"] == "tenu : harumate (4/4)"
    assert held_player("harumate", CALLS)["label"] == "tenu : harumate (4/4)"
    assert held_player("harumate", CALLS, 0.8)["label"] == "tenu : harumate (4/4, déplacement 0,8 case)"
    assert held_player("vu", CALLS[:2], 2.5)["label"] == (
        "tenu : vu (2/4, setInvisible en échec, déplacement 2,5 cases)"
    )
    assert held_player("harumate", CALLS, 0.8)["moved_tiles"] == 0.8


# -- client : le verrou là où les entrées sont lues ---------------------------------------------


class Pad(lua_mod.Player):
    """Le joueur local du client : `setIgnoreMovement` et `stopMoving` notés dans l'ordre."""

    def __init__(self, name: str = "durand") -> None:
        super().__init__(name)
        self.calls: list[tuple[str, Any]] = []
        self.ignoring = False

    def setIgnoreMovement(self, value: bool) -> None:
        self.calls.append(("setIgnoreMovement", value))
        self.ignoring = value

    def stopMoving(self) -> None:
        self.calls.append(("stopMoving", None))


class Client:
    """`DuelHud.lua` chargé avec une horloge, un joueur local, et les messages du serveur."""

    def __init__(self, player: Any = None, clock: bool = True) -> None:
        self.hooks = lua_mod.Hooks()
        self.player = player if player is not None else Pad()
        self.now = 5_000_000
        host: dict[str, Any] = {
            "Events": self.hooks,
            "getPlayer": lambda: self.player,
            "sendClientCommand": lambda *args: None,
        }
        if clock:
            host["getTimestampMs"] = lambda: self.now
        Lua(host).run(CLIENT.read_text(encoding="utf-8"))

    def hold(self, held: Any) -> None:
        args = Table()
        args.set("held", held)
        self.hooks.get("OnServerCommand").fire("duelcore", "hold", args)

    def update(self) -> None:
        self.hooks.get("OnPlayerUpdate").fire(self.player)


def test_client_ignores_movement_on_hold_and_gives_it_back_on_release():
    """`hold` reçu : `setIgnoreMovement(true)` aussitôt, puis à chaque `OnPlayerUpdate` avec
    `stopMoving()`. `held = false` : `setIgnoreMovement(false)`, et rien d'autre ; les passes
    suivantes ne touchent plus au joueur. Mutations : ne pas poser le verrou à la réception, ou
    ne pas s'inscrire à `OnPlayerUpdate`, laisse le joueur marcher ; ne pas rendre `false` à la
    libération le laisse paralysé."""
    client = Client()
    pad = client.player
    assert "OnPlayerUpdate" not in client.hooks.items

    client.hold(True)
    assert pad.calls == [("setIgnoreMovement", True), ("stopMoving", None)]
    for _ in range(3):
        client.update()
    assert pad.calls[2:] == [("setIgnoreMovement", True), ("stopMoving", None)] * 3
    client.hold(True)
    assert len(client.hooks.get("OnPlayerUpdate").handlers) == 1

    pad.calls.clear()
    client.hold(False)
    assert pad.calls == [("setIgnoreMovement", False)]
    assert not pad.ignoring
    client.update()
    client.hold(False)
    assert pad.calls == [("setIgnoreMovement", False)]


def test_client_lets_go_by_itself_after_thirty_seconds_without_news():
    """Sans nouvelle depuis plus de 30 s, la tenue se relâche côté client ; une nouvelle la
    prolonge. Sans horloge lisible, le client se rabat sur « libre ». Mutation : ôter le délai
    de `stillHeld` laisse un joueur paralysé par une session coupée."""
    client = Client()
    pad = client.player
    client.hold(True)
    client.now += 29_000
    client.update()
    assert pad.ignoring
    client.hold(True)
    client.now += 30_000
    client.update()
    assert pad.ignoring
    client.now += 1
    pad.calls.clear()
    client.update()
    assert pad.calls == [("setIgnoreMovement", False)]
    client.update()
    assert pad.calls == [("setIgnoreMovement", False)]

    blind = Client(clock=False)
    blind.hold(True)
    blind.update()
    assert not blind.player.ignoring


def test_client_without_the_movement_api_breaks_nothing():
    """Un joueur sans `setIgnoreMovement` ni `stopMoving` : rien ne sort du gestionnaire, et les
    annonces passent toujours. Mutation : ôter les `pcall` de `lockMovement` casse le HUD."""

    class Bare(lua_mod.Player):
        def stopMoving(self) -> None:
            raise LuaError("absent")

    client = Client(Bare("nu"))
    client.hold(True)
    client.update()
    client.hold(False)
    client.update()


def test_the_hold_call_list_is_defined_once_and_the_lobby_sentence_agrees():
    """La liste des quatre appels n'a qu'une définition, et le lobby la compte juste.

    P9F26 a renommé le quatrième appel dans `service/engine.py` seulement : `service/state.py`
    gardait `setBlockMovement`, et la page annonçait « (4/4, setBlockMovement en échec) » — un
    compte juste collé à un échec qui n'existait pas. Une seule source, importée des deux côtés.
    """
    from service import engine, state

    assert engine.HOLD_CALLS is state.HOLD_CALLS, "la liste est redéfinie au lieu d'être importée"
    assert "setBlockMovement" not in state.HOLD_CALLS
    reported = state.held_player("harumate", list(state.HOLD_CALLS))
    assert reported["complete"] is True
    assert reported["label"] == "tenu : harumate (4/4)"
    assert "en échec" not in reported["label"]


@pytest.mark.parametrize("missing_movement_api", [False, True])
def test_p10_waiting_and_moving_player_never_receives_a_hold_relay(missing_movement_api):
    server = HudServer()
    player = Walker("waiting")
    if missing_movement_api:
        player.setIgnoreMovement = None
        player.getIgnoreMovement = None
    server.online.append(player)
    for _ in range(12):
        player.x += 0.48
        player.y += 0.64
        server.paused_pass()
        server.fire("OnTick")
    assert player.calls == []
    assert not player.blocked and not player.invulnerable
    assert server.lines("hold_applied") == server.lines("hold_leaked") == []
    assert server.relayed == []
    # The same communication channel continues to carry supported announcements.
    server.announce(1, "Waiting for the other player.", "wait")
    server.paused_pass()
    [(who, module, command, args)] = server.relayed
    assert (who, module, command) == (player, "duelcore", "announce")
    assert args["text"] == "Waiting for the other player."
    server.client_says(1, True)
    server.paused_pass()
    assert server.results() == [{"seq": 1, "status": "applied", "announce": True}]
