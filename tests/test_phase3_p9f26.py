"""P11: no client or server movement controls; legacy formatting migrates in P13."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import test_lua_attribution as lua_mod
from doubles.mini_lua import Lua, LuaError, Table
from test_match import FreezablePlayer
from test_phase3_p9f22 import HudServer, Screen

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


@pytest.mark.parametrize("held", [True, False, None, 1, "true"])
def test_legacy_hold_messages_never_touch_movement_or_install_callbacks(held):
    client = Client()
    pad = client.player
    assert list(client.hooks.items) == ["OnServerCommand"]
    for _ in range(3):
        client.hold(held)
    client.hold(False)
    assert pad.calls == [] and not pad.ignoring
    assert list(client.hooks.items) == ["OnServerCommand"]
    client.update()
    assert client.hooks.get("OnPlayerUpdate").handlers == []
    assert pad.calls == []


@pytest.mark.parametrize("clock", [False, True])
def test_legacy_hold_has_no_stale_timer_or_delayed_release(clock):
    client = Client(clock=clock)
    client.hold(True)
    for elapsed in (29_000, 30_000, 1, 300_000):
        client.now += elapsed
        client.update()
        client.hold(True)
    client.hold(False)
    assert client.player.calls == [] and not client.player.ignoring
    assert client.hooks.get("OnPlayerUpdate").handlers == []


def test_client_without_movement_apis_still_announces_after_legacy_hold():
    class Bare(lua_mod.Player):
        def stopMoving(self) -> None:
            raise LuaError("absent")

    screen = Screen()
    screen.player = Bare("nu")
    for held in (True, True, False):
        args = Table()
        args.set("held", held)
        screen.hooks.get("OnServerCommand").fire("duelcore", "hold", args)
    assert list(screen.hooks.items) == ["OnServerCommand"]
    assert screen.calls == []

    screen.receive(seq=17, text="Waiting for your opponent.", tone="wait")
    assert screen.shown == [(screen.player, "Waiting for your opponent.", "[br/]", 200, 200, 200)]
    assert screen.replies == [
        (screen.player, "duelcore", "announce_result", {"seq": 17, "shown": True})
    ]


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
