"""Lobby et match réels sur les doubles : sondes, sceau, décompte, ticks, fins de match."""

from __future__ import annotations

import ast
import base64
import inspect
import json
import math
import re
import threading
import shutil
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

import test_lua_attribution as lua_mod
from doubles.fake_mod import EMPTY_AGE_PER_BEAT, EmptyServer, FakeMod
from test_contract import (
    L_S,
    MS,
    PLAYERS,
    SIDES,
    Lobby,
    crash,
    crash_and_hold,
    state_entered_at,
)
from test_modes import call
from test_phase4 import initial_start
from test_servers import stopped_for_good
from test_snapshots import (  # noqa: F401
    PLAYER_PASSWORD,
    WAIT_S,
    engine_rig,
    make_world,
    world_db,
    world_dir,
    worlds_state,
)
from service import engine as engine_module
from service.api import make_server
from service.guest_launcher import LauncherRefused, launcher_code
from service.journal import JOURNAL_NAME, JournalError
from service.proofs import PROOFS_NAME
from service.preflight import check_ports
from service.protocol import dump_line, parse_event, parse_session
from service.replay import main as replay_main
from service.rules import load_effects, narrow_table, rules_hash
from service.servers import read_ini
from service.state import PHASE_LABELS, MatchState
from service.transport import DRAIN_PASSES, POLL_MAX
from service.verdict import VerdictError, spawn_status, verdict

PRESET = "demo"
PROBE_TIMEOUT_S = 30
KILL = {"w": "Base.Axe", "x": 10500, "y": 9900, "origin": "world"}
LONG_MATCH_S = 300
RESTART_MATCH_S = 900
# Une seule ligne, jetée d'un bloc : elle retarde ce qui la suit sans remplir le journal.
OVER_POLL_LINE = b"x" * POLL_MAX + b"\n"
SETTLE_PASSES = 3


@pytest.fixture
def presets(tmp_path, monkeypatch):
    """Copie des presets : modifier le fichier scellé ne touche pas à ceux du dépôt."""
    folder = tmp_path / "presets"
    shutil.copytree(engine_module.PRESETS_DIR, folder)
    monkeypatch.setattr(engine_module, "PRESETS_DIR", str(folder))
    return folder


def test_rules_hash_sealed(engine_rig, presets):
    lobby = Lobby(engine_rig, PRESET)
    sealed = lobby.state()["config"]["rules_hash"]
    path = presets / f"{PRESET}.json"
    content = path.read_bytes()
    assert content.count(b'"n": 2') == 1
    path.write_bytes(content.replace(b'"n": 2', b'"n": 3'))

    lobby.join_and_resolve()
    state = engine_rig.wait("error", "countdown")

    assert state["phase"] == "error"
    assert sealed in state["error"]
    assert "countdown" not in lobby.phases()
    assert lobby.step("lobby")["state"] == "error"
    assert stopped_for_good(engine_rig)


def test_blank_does_not_break_the_seal(engine_rig, presets):
    """Le hash porte sur le JSON canonique : un blanc ne change pas les règles."""
    lobby = Lobby(engine_rig, PRESET)
    path = presets / f"{PRESET}.json"
    path.write_bytes(path.read_bytes() + b"\n\n")

    lobby.join_and_resolve()

    state = engine_rig.wait("error", "countdown")
    assert state["phase"] == "countdown", state["error"]


def test_unreadable_preset_refuses_countdown(engine_rig, presets):
    lobby = Lobby(engine_rig, PRESET)
    sealed = lobby.state()["config"]["rules_hash"]
    (presets / f"{PRESET}.json").unlink()

    lobby.join_and_resolve()

    state = engine_rig.wait("error", "countdown")
    assert state["phase"] == "error"
    assert sealed in state["error"]
    assert stopped_for_good(engine_rig)


def failed(lobby: Lobby, side: str, seq: int) -> None:
    lobby.mods[side].cmd_result(seq, "failed", reason="exception")


def answer_probes(lobby: Lobby, side: str, seq: int, status: str, reason: str) -> None:
    """Répond de même à chaque essai, jusqu'au terme du délai."""
    elapsed_s = 0
    while True:
        lobby.mods[side].cmd_result(seq, status, reason=reason)
        wait_retry_planned(lobby, side, seq)
        elapsed_s += lobby.rig.runtime["probe_retry_s"]
        lobby.at(elapsed_s)
        if elapsed_s >= PROBE_TIMEOUT_S:
            return
        seq = next_probe(lobby, side, seq)


def wait_retry_planned(lobby: Lobby, side: str, seq: int) -> None:
    """Attend que le moteur ait lu le refus de l'essai `seq` : l'horloge peut alors avancer."""

    def planned() -> bool:
        probe = lobby.engine._match._probes.get(side)
        return probe is not None and probe.seq == seq and probe.retry_ms is not None

    lobby.rig.until(lambda _: planned())


def still_refused(lobby: Lobby, side: str, seq: int) -> None:
    """Tous les essais du délai sont refusés : seul l'échec persistant conclut."""
    answer_probes(lobby, side, seq, "refused", "asleep")


def still_no_square(lobby: Lobby, side: str, seq: int) -> None:
    answer_probes(lobby, side, seq, "failed", "no_square")


def next_probe(lobby: Lobby, side: str, seq: int) -> int:
    """Attend l'essai suivant de la sonde, et rend son `seq`."""
    path = lobby.mods[side].in_path

    def latest() -> int:
        lines = path.read_bytes().splitlines()
        return json.loads(lines[-1])["seq"] if lines else seq

    lobby.rig.until(lambda _: latest() > seq)
    return latest()


def nothing_spawned(lobby: Lobby, side: str, seq: int) -> None:
    lobby.mods[side].cmd_result(seq, "applied", spawned=0)


def no_result(lobby: Lobby, side: str, seq: int) -> None:
    lobby.at(PROBE_TIMEOUT_S - 1)
    lobby.settle()
    assert lobby.state()["phase"] == "lobby"
    assert lobby.state()["capabilities"]["spawn"][side] == "unknown"
    lobby.at(PROBE_TIMEOUT_S)


@pytest.mark.parametrize(
    "scenario", [failed, still_refused, still_no_square, nothing_spawned, no_result]
)
@pytest.mark.parametrize("side", SIDES)
def test_spawn_probe_failure_is_signalled(engine_rig, scenario, side):
    assert engine_rig.runtime["probe_timeout_s"] == PROBE_TIMEOUT_S
    lobby = Lobby(engine_rig, PRESET)

    scenario(lobby, side, lobby.join(side))
    state = engine_rig.wait("error")

    assert f"camp {side}" in state["error"]
    assert "addZombiesInOutfit" in state["error"]
    assert "solo_ipc" in state["error"]
    assert state["capabilities"]["fallback"] == "solo_ipc"
    assert state["capabilities"]["spawn"][side] == "ko"
    assert state["servers"] == {"A": "down", "B": "down"}
    assert stopped_for_good(engine_rig)
    assert lobby.step("lobby")["state"] == "error"
    assert spawn_status(engine_rig.journal(lobby.match_id), PROBE_TIMEOUT_S)[side] == "ko"


@pytest.mark.parametrize(
    "status, reason", [("refused", "no_player"), ("refused", "asleep"), ("failed", "no_square")]
)
def test_transient_probe_refusal_is_retried(engine_rig, status, reason):
    """Deux refus passagers, puis un spawn : le lancement continue, sur les mêmes 30 s."""
    retry_s = engine_rig.runtime["probe_retry_s"]
    lobby = Lobby(engine_rig, PRESET)
    lobby.authorize_start()
    lobby.mods["B"].cmd_result(lobby.join("B"), "applied", spawned=1)

    seq = lobby.join("A")
    for attempt in (1, 2):
        lobby.mods["A"].cmd_result(seq, status, reason=reason)
        wait_retry_planned(lobby, "A", seq)
        lobby.settle()
        assert lobby.state()["phase"] == "lobby"
        assert lobby.state()["capabilities"]["spawn"]["A"] == "unknown"
        # L'intervalle borne les essais : rien ne repart avant son terme.
        assert json.loads(lobby.mods["A"].in_path.read_bytes().splitlines()[-1])["seq"] == seq
        lobby.at(attempt * retry_s)
        seq = next_probe(lobby, "A", seq)
    lobby.mods["A"].cmd_result(seq, "applied", spawned=1)

    state = engine_rig.wait("countdown", "error")
    assert state["phase"] == "countdown", state["error"]
    assert state["capabilities"]["spawn"]["A"] == "ok"
    assert state["capabilities"]["fallback"] is None
    assert spawn_status(engine_rig.journal(lobby.match_id), PROBE_TIMEOUT_S)["A"] == "ok"


def test_retried_probe_keeps_the_first_deadline(engine_rig):
    """Un essai sans réponse n'ouvre pas un nouveau délai : l'échéance reste celle du premier."""
    lobby = Lobby(engine_rig, PRESET)
    seq = lobby.join("A")
    lobby.mods["A"].cmd_result(seq, "refused", reason="asleep")
    wait_retry_planned(lobby, "A", seq)
    lobby.at(engine_rig.runtime["probe_retry_s"])
    next_probe(lobby, "A", seq)

    lobby.at(PROBE_TIMEOUT_S)
    state = engine_rig.wait("error")

    assert "refused asleep après 30 s" in state["error"]
    assert state["capabilities"]["spawn"]["A"] == "ko"


def test_probe_sent_once_at_first_connection(engine_rig):
    lobby = Lobby(engine_rig, PRESET)
    lobby.authorize_start()
    probe = engine_rig.runtime["probe_spawn"]

    first = lobby.join("B")
    second = lobby.join("A")
    assert (first, second) == (1, 2)
    lobby.mods["B"].ack(first)
    engine_rig.until(lambda _: not lobby.mods["B"].in_path.read_bytes())
    lobby.settle()

    commands = lobby.records("command")
    assert [record["side"] for record in commands] == ["B", "A"]
    assert all(record["mt"] is None for record in commands)
    assert commands[0]["data"] == {
        "command": {"v": 1, "seq": 1, "kind": "probe_spawn", **probe},
        "latency_ms": None,
    }
    written = json.loads(lobby.mods["A"].in_path.read_bytes())
    assert written == commands[1]["data"]["command"]

    lobby.mods["A"].cmd_result(second, "applied", spawned=1)
    lobby.mods["B"].cmd_result(first, "applied", spawned=2)
    state = engine_rig.wait("countdown", "error")
    assert state["capabilities"]["spawn"] == {"A": "ok", "B": "ok"}
    assert state["capabilities"]["fallback"] is None
    assert len(lobby.records("cmd_result")) == len(SIDES)
    records = engine_rig.journal(lobby.match_id)
    assert spawn_status(records, PROBE_TIMEOUT_S) == {"A": "ok", "B": "ok"}


def test_players_come_from_beats_and_silence_is_no_failure(engine_rig):
    lobby = Lobby(engine_rig, PRESET)
    assert lobby.state()["players"] == {"A": None, "B": None}

    lobby.at(300)
    lobby.settle()
    state = lobby.state()
    assert state["phase"] == "lobby"
    assert state["error"] is None
    assert state["servers"] == {"A": "up", "B": "up"}

    seq = lobby.join("A")
    engine_rig.until(lambda s: s["players"] == {"A": PLAYERS["A"], "B": None})
    assert lobby.state()["capabilities"]["spawn"]["A"] == "unknown"

    lobby.mods["A"].cmd_result(seq, "applied", spawned=1)
    lobby.mods["A"].beat(players=())
    engine_rig.until(lambda s: s["players"]["A"] is None)
    assert lobby.state()["phase"] == "lobby"


@pytest.mark.parametrize("phase", sorted(PHASE_LABELS), ids=lambda phase: phase)
def test_host_password_is_public_in_the_lobby_only(phase):
    config = {"host_password": "marqueur-hote", "password": "invite"}
    state = MatchState(phase=phase, config=config)

    assert ("host_password" in state.to_dict()["config"]) is (phase == "lobby")
    assert state.to_dict()["config"]["password"] == "invite"
    assert config["host_password"] == "marqueur-hote", "la revanche relit ce mot de passe"
    assert state.to_dict()["start"] == initial_start()


def test_api_state_drops_the_host_password_once_the_match_runs(engine_rig):
    """Au lobby, l'hôte le lit à l'écran ; ensuite, ni `/api/state` ni `/api/action` ne le rendent."""
    duel = Duel(engine_rig)
    server = make_server(duel.engine)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}/api"
    secret = duel.engine.state.config["host_password"]
    try:
        _, lobby = call(f"{base}/state")
        assert lobby["phase"] == "lobby"
        assert lobby["config"]["host_password"] == secret

        duel.start_match()
        _, running = call(f"{base}/state")
        _, reply = call(f"{base}/action", {"action": "open_game"})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(WAIT_S)

    assert running["phase"] == "running"
    assert "host_password" not in running["config"]
    assert secret not in json.dumps(running)
    assert reply["ok"] is False
    assert secret not in json.dumps(reply)
    assert duel.engine.state.config["host_password"] == secret


def test_each_side_has_its_own_password(engine_rig):
    state = Lobby(engine_rig, PRESET).state()
    server_dir = engine_rig.zomboid / "Server"

    assert read_ini(server_dir / "duelB.ini")["Password"] == PLAYER_PASSWORD
    assert read_ini(server_dir / "duelA.ini")["Password"] == state["config"]["host_password"]
    assert state["config"]["host_password"] != PLAYER_PASSWORD
    assert state["config"]["host_password"] not in state["invite"].values()


def test_p4_manual_heartbeat_is_accepted_and_journaled_without_refusal(engine_rig):
    engine = None
    try:
        lobby = Lobby(engine_rig, PRESET)
        engine = lobby.engine
        lobby_id = lobby.state()["start"]["lobby_id"]
        lobby.mods["A"].beat(players=(PLAYERS["A"],))
        state = engine_rig.until(lambda s: s["start"]["pending_decision"] is not None)
        assert state["players"] == {"A": PLAYERS["A"], "B": None}
        assert state["start"]["pending_decision"] == {"cause": "legacy_bypass", "side": "A"}
        engine.submit_ready("A", lobby_id)
        engine.submit_ready("B", lobby_id)
        assert lobby.state()["start"]["go"] is None
        for _ in range(3):
            lobby.mods["A"].beat(players=(PLAYERS["A"],))
        lobby.sync_pump()
        transitions = [r for r in lobby.records("state") if r["data"].get("start") == "bypass"]
        assert len(transitions) == 1 and transitions[0]["side"] == "A"
        assert lobby.records("player_refused") == []
        assert lobby.state()["phase"] == "lobby"
        approved = engine.continue_start(lobby_id)
        assert approved["go"] and approved["start_eligible"] is False
        assert approved["connected"] == {"A": True, "B": False}
        assert lobby.state()["servers"] == {"A": "up", "B": "up"}
        assert "countdown" not in lobby.phases()
    finally:
        # Even an assertion/error in the lobby must close listeners and both doubles.
        if engine is not None:
            engine.shutdown()
        else:
            engine_rig.cleanup()
    assert stopped_for_good(engine_rig)
    assert check_ports(engine_rig.runtime["ports"])[1] == []


def test_side_follows_the_connection_identity(engine_rig):
    lobby = Lobby(engine_rig, PRESET)
    host, guest = PLAYERS["A"], PLAYERS["B"]
    lobby.mods["A"].beat(players=(host,))
    engine_rig.until(lambda s: s["players"] == {"A": host, "B": None})

    # L'hôte sur B : un nom lié à A ne compte pas pour l'autre camp.
    lobby.mods["B"].beat(players=(host,))
    engine_rig.until(lambda _: lobby.records("player_refused"))
    lobby.sync_pump()
    assert lobby.state()["players"] == {"A": host, "B": None}

    lobby.mods["B"].beat(players=(guest,))
    engine_rig.until(lambda s: s["players"] == PLAYERS)

    # Un inconnu à la place de l'hôte : le camp est vide, jusqu'au retour de son joueur.
    lobby.mods["A"].beat(players=("intrus",))
    engine_rig.until(lambda s: s["players"] == {"A": None, "B": guest})
    assert lobby.records("player_refused")[-1]["data"] == {"player": "intrus"}
    lobby.mods["A"].beat(players=("intrus",))
    lobby.mods["A"].beat(players=(host,))
    engine_rig.until(lambda s: s["players"] == PLAYERS)
    assert len(lobby.records("player_refused")) == 2


def test_unauthenticated_camp_brings_no_event(engine_rig):
    """Personne n'a de nom lié sur B : rien de ce camp n'entre, seul le serveur y parle."""
    lobby = Lobby(engine_rig, PRESET)
    lobby.mods["B"].emit("player_death", {"player": "intrus"})
    lobby.mods["B"].emit("zombie_kill", {"player": "intrus", **KILL})
    lobby.mods["B"].emit("zombie_kill", KILL, side=None)
    lobby.mods["B"].hook_seen()
    lobby.sync_pump()
    assert not lobby.records("early_death")
    lobby.mods["B"].join(PLAYERS["B"])

    engine_rig.until(lambda _: len(lobby.records("event_refused")) == 3)
    engine_rig.until(
        lambda _: any(r["data"]["kind"] == "hook_seen" for r in lobby.records("event"))
    )

    refused = lobby.records("event_refused")
    assert [(r["side"], r["data"]["kind"], r["data"]["player"]) for r in refused] == [
        ("B", "zombie_kill", "intrus"),
        ("B", "zombie_kill", None),
        ("B", "player_death", "intrus"),
    ]
    entered = {r["data"]["kind"] for r in lobby.records("event") if r["data"]["src"] == "B"}
    assert entered == {"caps", "hook_seen", "beat"}


def test_refused_player_cannot_decide_the_match(engine_rig):
    """Sa mort, et ses kills, s'arrêtent à la liaison d'identité : le match continue."""
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.mods["B"].emit("player_death", {"player": "intrus"})
    duel.mods["B"].emit("zombie_kill", {"player": "intrus", **KILL})
    duel.mods["B"].emit("damage_taken", {"player": PLAYERS["A"]})
    # Le double signe ses atomes : celui-ci s'écrit à la main, à la suite de sa séquence.
    mod = duel.mods["B"]
    mod.seq += 1
    envelope = {"v": 1, "boot": mod.boot, "seq": mod.seq, "t_ms": mod.t_ms, "src": "B", "side": "B"}
    mod.write_raw(dump_line({**envelope, "kind": "player_death", "data": {}}))
    duel.read("B")
    engine_rig.until(lambda _: len(duel.records("event_refused")) == 4)

    state = duel.reach(10)

    assert state["phase"] == "running"
    assert state["result"] is None
    assert state["score"] == {"A": 0, "B": 0}
    assert [r["data"]["kind"] for r in duel.records("event_refused")] == [
        "player_death",
        "zombie_kill",
        "damage_taken",
        "player_death",
    ]
    assert not any(r["data"]["kind"] == "player_death" for r in duel.records("event"))

    # Le camp reste décidable par sa propre identité.
    duel.mods["B"].emit("player_death", {})
    assert duel.finish()["result"]["winner"] == "A"
    assert duel.replays()


def withdrawn_duel(rig, preset: str) -> Duel:
    """Mène `preset` au match sur un échec constaté de `damage_taken` : l'atome y est retiré."""
    duel = Duel(rig, preset, failed_sides=("A", "B"))
    duel.start_match()
    return duel


def test_withdrawn_atom_disables_what_depends_on_it(engine_rig):
    """`damage_taken` retiré : `hurt_supply` se tait, les kills continuent, le rejeu suit."""
    duel = withdrawn_duel(engine_rig, "duel_rapide")
    assert duel.state()["capabilities"]["withdrawn"] == ["damage_taken"]
    assert any("hurt_supply" in line["msg"] for line in duel.state()["logs"])

    duel.at_match(1)
    duel.played(duel.mods["A"].emit("damage_taken", {"hp": 90}))
    duel.kills("A", 1)
    engine_rig.until(lambda _: duel.records("command")[-1]["data"]["command"]["kind"] == "spawn_pop")

    kinds = [r["data"]["command"]["kind"] for r in duel.records("command")]
    assert "supply_drop" not in kinds
    assert not [r for r in duel.records("rule_fired") if r["data"]["rule"] == "hurt_supply"]
    assert duel.replays()


def test_withdrawal_mutes_absence_and_combo(engine_rig):
    """`pression` : sans `damage_taken`, ni `not atom(...)` toujours vrai, ni combo sans fin."""
    duel = withdrawn_duel(engine_rig, "pression")
    played = duel.engine._match._played_table

    assert {"untouched_minute", "hurt_supply"}.isdisjoint(r["id"] for r in played["rules"])
    assert "combo" not in played["modifiers"]
    assert "score_gap" in played["modifiers"]
    # La table scellée ne bouge pas : le hash recontrôlé reste celui du fichier.
    assert "damage_taken" in duel.engine._match.table["atoms"]


def test_table_without_any_atom_left_is_refused(engine_rig, presets):
    """Seul cas de refus : plus aucun atome, l'erreur nomme l'atome, le hook et les camps."""
    path = presets / "duel_rapide.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["atoms"] = ["damage_taken"]
    raw["rules"] = [rule for rule in raw["rules"] if rule["id"] == "hurt_supply"]
    raw["score"]["points"] = {"damage_taken": 1}
    path.write_text(json.dumps(raw), encoding="utf-8")
    lobby = Lobby(engine_rig, "duel_rapide", failed_sides=("A", "B"))
    lobby.join_and_resolve()
    state = engine_rig.wait("countdown", "error")

    assert state["phase"] == "error"
    for name in ("damage_taken", "OnPlayerGetDamage", "A, B"):
        assert name in state["error"]
    assert stopped_for_good(engine_rig)
    assert state["capabilities"]["fallback"] is None


def test_atoms_left_without_any_rule_still_play(engine_rig, presets):
    """Un atome survivant suffit, même sans règle ni point : seule l'absence d'atome refuse."""
    path = presets / "duel_rapide.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["rules"] = [rule for rule in raw["rules"] if rule["id"] == "hurt_supply"]
    raw["score"]["points"] = {"damage_taken": 1}
    path.write_text(json.dumps(raw), encoding="utf-8")

    duel = withdrawn_duel(engine_rig, "duel_rapide")

    assert duel.engine._match._played_table["rules"] == []


def test_no_countdown_without_both_players(engine_rig):
    """Sondes résolues, joueur parti : `L` et le décompte attendent son retour."""
    lobby = Lobby(engine_rig, PRESET)
    lobby.authorize_start()
    seq_a = lobby.join("A")
    lobby.mods["A"].cmd_result(seq_a, "applied", spawned=1)
    seq_b = lobby.join("B")
    lobby.mods["A"].beat(players=())
    engine_rig.until(lambda s: s["players"]["A"] is None)
    lobby.mods["B"].cmd_result(seq_b, "applied", spawned=1)
    engine_rig.until(lambda s: s["capabilities"]["spawn"]["B"] == "ok")
    lobby.settle()
    assert lobby.state()["phase"] == "lobby"

    lobby.at(10)
    lobby.mods["A"].beat(players=(PLAYERS["A"],))

    state = engine_rig.wait("countdown", "error")
    assert state["phase"] == "countdown", state["error"]
    assert state_entered_at(lobby, "countdown") == (L_S + 10) * MS


def test_countdown_follows_current_instant(engine_rig):
    lobby = Lobby(engine_rig, PRESET)
    lobby.join_and_resolve()
    state = engine_rig.wait("countdown", "error")

    assert state["clock"]["countdown"] == engine_rig.runtime["countdown_s"] == 3
    assert state["clock"]["remaining_s"] == state["config"]["duration_s"]
    assert lobby.step("lobby")["state"] == "ok"

    lobby.at(0.5)
    lobby.settle()
    assert lobby.state()["clock"]["countdown"] == 3
    lobby.at(1)
    engine_rig.until(lambda s: s["clock"].get("countdown") == 2)
    lobby.at(2)
    engine_rig.until(lambda s: s["clock"].get("countdown") == 1)
    lobby.at(3)
    engine_rig.until(lambda s: "countdown" not in s["clock"])


def test_cancel_during_countdown_stops_servers(engine_rig):
    lobby = Lobby(engine_rig, PRESET)
    lobby.join_and_resolve()
    engine_rig.wait("countdown")

    assert lobby.engine.action("cancel")[0]

    state = engine_rig.wait("idle", "error")
    assert state["phase"] == "idle", state["error"]
    assert stopped_for_good(engine_rig)


def edit_preset(folder, **changes) -> None:
    """Change la copie du preset : le sceau se calcule ensuite sur ce contenu."""
    path = folder / f"{PRESET}.json"
    table = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**table, **changes}), encoding="utf-8")


class Duel(Lobby):
    """Match réel à un instant fourni par le test, `te` étant compté depuis `t0_ms`."""

    def __init__(self, rig, preset: str = PRESET, failed_sides: tuple[str, ...] = ()) -> None:
        super().__init__(rig, preset, failed_sides)
        self.t0_s = 0.0
        self.te_s = 0.0
        # Deux ticks : l'arrondi de l'horloge flottante peut en manger un.
        self.step_s = 2 * rig.runtime["tick_ms"] / MS

    def authorize_start(self) -> None:
        """Use current file authority for guests; arrivals remain separate FakeMod beats."""
        lobby = self.state()["start"]["lobby_id"]
        remote = SIDES if self.state()["config"]["mode"] == "referee" else ("B",)
        authority = {}
        for side in remote:
            [encoded] = [
                line.split(b" ", 1)[1] for line in self.engine.side_launcher(side).splitlines()
                if line.startswith(b"::PZDUEL-WAIT ")
            ]
            context = json.loads(base64.b64decode(encoded, validate=True))
            assert context["side"] == side and context["lobby_id"] == lobby
            authority[side] = {"invitation_token": context["token"]}
        if self.state()["start"]["go"] is None:
            for side in SIDES:
                self.engine.submit_ready(side, lobby, **authority.get(side, {}))
        while self.state()["start"]["pending_decision"] is not None:
            assert self.state()["start"]["pending_decision"]["cause"] == "legacy_bypass"
            self.engine.continue_start(lobby)
        start = self.state()["start"]
        assert start["lobby_id"] == lobby and start["go"] is not None
        if start["phase"] == "complete":
            return  # Le go est acquis ; les routes d'invitation ferment au décompte.
        statuses = [
            self.engine.start_status(side, lobby, **authority.get(side, {})) for side in SIDES
        ]
        for status in statuses:
            assert status["lobby_id"] == lobby
            if status["phase"] == "complete" or status["connected"]:
                assert status["go"] is None and not status["launch_authorized"]
            else:
                assert status["go"] == start["go"] and status["launch_authorized"]

    def start_match(self, lobby_s: float = 0) -> None:
        self.t0_s = lobby_s + self.rig.runtime["countdown_s"]
        self.join_and_resolve()
        state = self.rig.wait("countdown", "error")
        assert state["phase"] == "countdown", state["error"]
        self.at_match(0)
        state = self.rig.wait("running", "error")
        assert state["phase"] == "running", state["error"]

    def at_match(self, te_s: float) -> None:
        self.te_s = te_s
        self.at(self.t0_s + te_s)
        for mod in self.mods.values():
            mod.t_ms = round((L_S + self.t0_s + te_s + self.wall.step_s) * MS)

    def reach(self, te_s: float) -> dict:
        """Avance à `te_s` et attend la passe qui y a jugé le match."""
        self.at_match(te_s)
        duration_s = self.state()["config"]["duration_s"]
        remaining_s = math.ceil(duration_s - te_s)
        return self.rig.until(
            lambda s: s["phase"] != "running" or s["clock"]["remaining_s"] == remaining_s
        )

    def read(self, side: str) -> None:
        """Attend que `pump` ait lu tout `out` : ce qu'il a daté porte l'instant courant."""
        reader = self.engine._match._readers[side]
        size = self.mods[side].out_path.stat().st_size
        self.rig.until(lambda _: reader.offset == size)

    def beat(self, side: str, age: float = 0.0, kills: int | None = None) -> bytes:
        line = self.mods[side].beat(age=age, players=(PLAYERS[side],), kills=kills)
        self.read(side)
        return line

    def played(self, line: bytes) -> None:
        """Avance jusqu'à ce que le cœur ait journalisé `line`, à un tick suivant.

        Le journal précède la publication : l'effet sur l'état se lit par `wait_for`.
        """
        self.at_match(self.te_s + self.step_s)
        expected = json.loads(line)
        journal = self.rig.journal
        self.rig.until(lambda _: any(r["data"] == expected for r in journal(self.match_id)))

    def kills(self, side: str, count: int) -> None:
        for _ in range(count):
            line = self.mods[side].emit("zombie_kill", KILL)
        self.played(line)

    def settle_out(self) -> None:
        """Passe l'attente du tampon du mod : une passe la pose, une suivante la clôt."""
        wait_s = self.rig.runtime["conclusion_settle_ms"] / MS + self.step_s
        for _ in range(SETTLE_PASSES):
            if self.state()["phase"] == "running":
                self.at_match(self.te_s + wait_s)

    def finish(self) -> dict:
        self.settle_out()
        state = self.rig.wait("over", "error")
        assert state["phase"] == "over", state["error"]
        assert state["servers"] == {"A": "down", "B": "down"}
        assert stopped_for_good(self.rig)
        self.rig.closed()
        return state

    def match_end(self) -> dict:
        (record,) = self.records("match_end")
        return record

    def replays(self) -> bool:
        path = self.rig.matches / self.match_id / JOURNAL_NAME
        return replay_main([str(path)]) == 0


def test_wait_for_returns_as_soon_as_the_state_holds(engine_rig):
    """Rien à attendre : un seul relevé, sans délai fixe, et l'état rendu est celui qu'il a vu."""
    lobby = Lobby(engine_rig, PRESET)
    seen = []

    state = lobby.wait_for(lambda s: seen.append(s) or True)

    assert seen == [state]
    assert state["phase"] == "lobby"


def test_wait_for_names_the_expected_event_and_the_observed_state(engine_rig):
    lobby = Lobby(engine_rig, PRESET)

    # Exception P9F29 : des délais qu'on veut voir expirer (l'état n'arrive jamais) ; le message
    # cite la valeur. Ce ne sont pas des patiences.
    with pytest.raises(AssertionError) as failure:
        lobby.wait_for(lambda s: s["score"]["A"] == 1, timeout_s=0.05, expected="kill de A")
    message = str(failure.value)
    assert "attendu en 0.05 s : kill de A" in message
    assert "'phase': 'lobby'" in message
    assert "'score': {'A': 0, 'B': 0}" in message

    with pytest.raises(AssertionError, match=r"s\["):
        lobby.wait_for(lambda s: s["score"]["B"] == 1, timeout_s=0.05)


def test_no_pass_dates_the_previous_instant_after_at(engine_rig):
    """Une passe partie avant `at` date encore à l'ancien instant : `at` l'attend."""
    lobby = Lobby(engine_rig, PRESET)
    lobby.sync_pump()
    match = lobby.engine._match
    passes, instants = match.pump, []

    def recorded(now_ms: int) -> str | None:
        instants.append(now_ms)
        return passes(now_ms)

    match.pump = recorded
    lobby.at(7)
    # Tout ce qui s'écrit à partir d'ici est lu par une passe datée de l'instant demandé.
    mark = len(instants)
    lobby.sync_pump()

    assert instants[mark:]
    assert set(instants[mark:]) == {(L_S + 7) * MS}


def test_full_real_path(engine_rig, presets, runtime, monkeypatch):
    phases = []

    class RecordedState(MatchState):
        def __setattr__(self, name, value):
            if name == "phase" and phases[-1:] != [value]:
                phases.append(value)
            super().__setattr__(name, value)

    monkeypatch.setattr(engine_module, "MatchState", RecordedState)
    engine_rig.runtime["ports"] = runtime["ports"]
    duel = Duel(engine_rig)
    assert duel.state()["invite"]["port"] == 17271

    duel.start_match()
    t0_ms = round((L_S + duel.t0_s) * MS)
    mod = duel.mods["B"]
    duel.at_match(1)
    mod.write_raw(b"not json\n")
    duel.kills("A", 1)
    # La sonde de B, jamais acquittée par le test, reste en tête de `in`.
    engine_rig.until(lambda _: len(mod.in_path.read_bytes().splitlines()) == 2)
    command = json.loads(mod.in_path.read_bytes().splitlines()[-1])
    # Les sondes ont pris les `seq` 1 et 2, et un kill de A vise B.
    assert command["seq"] == 3
    assert (command["kind"], command["n"]) == ("spawn_pop", 2)
    assert command["origin"]["rule"] == "kill_baseline"

    mod.ack(command["seq"])
    engine_rig.until(lambda _: not mod.in_path.read_bytes())
    line = mod.cmd_result(command["seq"], "applied", spawned=2)
    duel.played(line)
    state = engine_rig.until(lambda s: s["score"]["A"] == 1)
    assert state["threats_per_min"] == 1.0
    assert state["clock"]["remaining_s"] < state["config"]["duration_s"]
    assert any("spawn_pop" in event["text"] for event in state["events"])
    # Le fil porte aussi le fait, sans phrase : la page en tire « 2 zombies sent to … ».
    facts = [event.get("what") for event in state["events"]]
    assert {"command": "spawn_pop", "to": "B", "n": 2} in facts
    assert {"event": "zombie_kill", "by": "A"} in facts

    duel.at_match(state["config"]["duration_s"])
    state = duel.finish()

    assert phases == [
        "idle", "preflight", "starting", "contract", "lobby",
        "countdown", "running", "stopping", "over",
    ]  # fmt: skip
    assert state["result"]["outcome"] == "win"
    assert state["result"]["winner"] == "A"
    assert state["clock"]["remaining_s"] == 0
    assert state["capabilities"]["attribution"] == "insufficient"
    assert "simulé" not in json.dumps(state, ensure_ascii=False)

    records = engine_rig.journal(duel.match_id)
    start = next(
        index for index, r in enumerate(records) if r["data"].get("phase") == "running"
    )
    assert records[start]["data"]["t0_ms"] == t0_ms
    assert records[start]["mt"] == 0
    assert all(record["mt"] is None for record in records[:start])
    tick_s = engine_rig.runtime["tick_ms"] / MS
    for record in records[start:]:
        assert record["mt"] is not None
        assert abs(record["mt"] / tick_s - round(record["mt"] / tick_s)) < 1e-6
    (bad_line,) = duel.records("bad_line")
    assert bad_line["side"] == "B"
    end = next(index for index, r in enumerate(records) if r["type"] == "match_end")
    assert [r["data"]["phase"] for r in records[end:] if "phase" in r["data"]] == [
        "stopping",
        "over",
    ]
    assert records[end]["mt"] == state["config"]["duration_s"]
    assert {r["mt"] for r in records[end:]} == {records[end]["mt"]}
    assert duel.replays()


def timer_win(duel: Duel) -> None:
    duel.at_match(10)
    duel.kills("A", 4)
    duel.kills("B", 3)
    duel.at_match(LONG_MATCH_S)


def timer_draw(duel: Duel) -> None:
    duel.at_match(10)
    duel.kills("A", 3)
    duel.kills("B", 3)
    duel.at_match(LONG_MATCH_S)


def sudden_death(duel: Duel) -> None:
    duel.at_match(100)
    duel.mods["A"].emit("player_death", {})


@pytest.mark.parametrize(
    "scenario, outcome, winner, score, end_s",
    [
        (timer_win, "win", "A", {"A": 40, "B": 30}, LONG_MATCH_S),
        (timer_draw, "draw", None, {"A": 30, "B": 30}, LONG_MATCH_S),
        (sudden_death, "death", "B", {"A": 0, "B": 0}, None),
    ],
)
def test_outcomes(engine_rig, presets, scenario, outcome, winner, score, end_s):
    edit_preset(
        presets,
        duration_s=LONG_MATCH_S,
        disconnect_grace_s=2 * LONG_MATCH_S,
        score={"points": {"zombie_kill": 10}},
    )
    duel = Duel(engine_rig)
    duel.start_match()

    scenario(duel)
    state = duel.finish()

    assert state["result"]["outcome"] == outcome
    assert state["result"]["winner"] == winner
    assert state["score"] == score
    record = duel.match_end()
    assert record["data"]["result"] == state["result"]
    assert record["data"]["score"] == score
    if end_s is None:
        assert record["mt"] < LONG_MATCH_S / 2
    else:
        assert record["mt"] == end_s
    assert duel.replays()


@pytest.mark.parametrize("absent", SIDES)
def test_disconnect_grace(engine_rig, presets, absent):
    edit_preset(presets, duration_s=LONG_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    present = "B" if absent == "A" else "A"
    grace_s = duel.engine.preset(PRESET)["disconnect_grace_s"]
    assert grace_s == 120

    duel.at_match(10)
    duel.beat("A")
    duel.beat("B")
    duel.at_match(100)
    duel.beat(present)
    # Un heartbeat sans joueur ne compte pas : le serveur tique, le joueur reste absent.
    duel.mods[absent].beat(players=())
    duel.read(absent)

    state = duel.reach(10 + grace_s - 1)
    assert state["phase"] == "running"
    assert state["result"] is None

    duel.at_match(10 + grace_s)
    state = duel.finish()
    assert state["result"]["outcome"] == "forfeit"
    assert state["result"]["winner"] == present
    assert absent in state["result"]["reason"]
    assert duel.replays()


def test_disconnect_grace_both_absent(engine_rig, presets):
    edit_preset(presets, duration_s=LONG_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(10)
    duel.beat("A")
    duel.beat("B")

    state = duel.reach(10 + 119)
    assert state["phase"] == "running"

    duel.at_match(10 + 120)
    state = duel.finish()
    assert state["result"]["outcome"] == "invalidated"
    assert state["result"]["winner"] is None
    assert duel.match_end()["data"]["result"] == state["result"]
    assert duel.replays()


def test_returning_player_restarts_the_grace(engine_rig, presets):
    edit_preset(presets, duration_s=LONG_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()

    duel.at_match(100)
    duel.beat("A")
    duel.beat("B")
    duel.at_match(200)
    duel.beat("A")
    duel.beat("B")

    state = duel.reach(250)
    assert state["phase"] == "running"


@pytest.mark.parametrize(
    "day_length, first_age_a, advance_a, advance_b, drift_s, outcome",
    [
        (1, 3.0, 1.6, 0.0, 60.0, None),
        (1, 3.0, 1.7, 0.0, 63.75, "invalidated"),
        (1, 0.0, 0.0, 1.7, -63.75, "invalidated"),
        (2, 0.0, 1.0, 0.0, 75.0, "invalidated"),
        (1, 3.0, 1.25, 1.25, 0.0, None),
    ],
)
def test_drift_real_seconds(
    engine_rig, presets, day_length, first_age_a, advance_a, advance_b, drift_s, outcome
):
    edit_preset(presets, day_length=day_length)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.beat("A", age=first_age_a)
    duel.beat("B", age=0.0)
    state = engine_rig.until(lambda s: s["clock"]["drift_s"] == 0)
    assert state["phase"] == "running"

    duel.at_match(11)
    # Sans attendre la lecture : la fin de match arrête celle de `out` (D11).
    duel.mods["A"].beat(age=first_age_a + advance_a, players=(PLAYERS["A"],))
    line = duel.mods["B"].beat(age=advance_b, players=(PLAYERS["B"],))

    state = engine_rig.until(lambda s: s["clock"]["drift_s"] == drift_s)
    if outcome is None:
        duel.played(line)
        duel.sync_pump()
        assert duel.state()["phase"] == "running"
        assert duel.state()["result"] is None
    else:
        duel.at_match(duel.te_s + duel.step_s)
        state = duel.finish()
        assert state["clock"]["drift_s"] == drift_s
        assert state["result"]["outcome"] == outcome
        assert state["result"]["winner"] is None
        assert str(abs(drift_s)) in state["result"]["reason"]
        assert duel.replays()


def test_drift_judged_after_both_queues(engine_rig, presets):
    """Deux camps à égalité, lus A puis B dans une même passe : aucune dérive à juger."""
    edit_preset(presets, day_length=1)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.beat("A", age=0.0)
    duel.beat("B", age=0.0)
    engine_rig.until(lambda s: s["clock"]["drift_s"] == 0)

    match = duel.engine._match
    pump, gate = match.pump, threading.Lock()

    def gated_pump(now_ms: int) -> str | None:
        with gate:
            return pump(now_ms)

    match.pump = gated_pump
    duel.at_match(11)
    # La passe attend : les deux heartbeats sont en file quand elle lit `out`.
    with gate:
        duel.mods["A"].beat(age=1.7, players=(PLAYERS["A"],))
        line = duel.mods["B"].beat(age=1.7, players=(PLAYERS["B"],))

    duel.played(line)
    state = duel.reach(duel.te_s + duel.step_s)
    assert state["phase"] == "running"
    assert state["result"] is None
    assert state["clock"]["drift_s"] == 0


def test_beat_silence_by_phase(engine_rig):
    duel = Duel(engine_rig)
    timeout_s = engine_rig.runtime["beat_timeout_s"]
    assert timeout_s == 30

    duel.at(300)
    duel.settle()
    state = duel.state()
    assert state["phase"] == "lobby"
    assert state["error"] is None
    assert state["servers"] == {"A": "up", "B": "up"}

    duel.start_match(300)
    duel.at_match(1)
    duel.beat("A")
    duel.beat("B")

    state = duel.reach(1 + timeout_s - 1)
    assert state["phase"] == "running"
    assert state["servers"] == {"A": "up", "B": "up"}
    assert state["players"] == PLAYERS

    duel.at_match(1 + timeout_s)
    # `players` se publie en fin de passe, après les statuts.
    absent = {"A": None, "B": None}
    state = engine_rig.until(
        lambda s: s["servers"] == {"A": "suspect", "B": "suspect"} and s["players"] == absent
    )
    assert state["phase"] == "running"

    duel.at_match(duel.te_s + 1)
    line = duel.beat("A")
    state = engine_rig.until(
        lambda s: s["servers"]["A"] == "up" and s["players"] == {"A": PLAYERS["A"], "B": None}
    )
    assert state["servers"]["B"] == "suspect"
    duel.played(line)

    states = [r for r in duel.records("state") if "server" in r["data"]]
    in_match = [r for r in states if r["mt"] is not None]
    assert [(r["side"], r["data"]["server"]) for r in in_match] == [
        ("A", "suspect"),
        ("B", "suspect"),
        ("A", "up"),
    ]


def attributed_flow(duel: Duel, attributed: int, reference: int) -> dict:
    """`reference` kills du jeu entre H0 et Hk, dont `attributed` attribués à A."""
    duel.start_match()
    duel.at_match(1)
    duel.beat("A", kills=0)
    mod = duel.mods["A"]
    for _ in range(attributed):
        mod.emit("zombie_kill", KILL)
    for _ in range(reference - attributed):
        mod.emit("zombie_kill", KILL, side=None)
    duel.at_match(2)
    duel.beat("A", kills=reference)
    duel.at_match(duel.state()["config"]["duration_s"])
    return duel.finish()


def test_attribution_ko_reported_at_end(engine_rig):
    reference = engine_rig.runtime["attribution_min_kills"]

    measured = Duel(engine_rig)
    fine = attributed_flow(measured, reference, reference)
    assert fine["capabilities"]["attribution"] == "ok"
    assert fine["capabilities"]["fallback"] is None
    assert "attribution" not in fine["result"]["reason"]
    assert measured.match_end()["data"]["attribution"] == "ok"
    assert measured.match_end()["data"]["fallback"] is None
    assert measured.replays()

    faulty = Duel(engine_rig)
    state = attributed_flow(faulty, reference - 1, reference)

    assert state["result"]["outcome"] == fine["result"]["outcome"] == "win"
    assert state["result"]["winner"] == fine["result"]["winner"] == "A"
    assert state["result"]["reason"].startswith(fine["result"]["reason"])
    assert "attribution" in state["result"]["reason"]
    assert "java_agent" in state["result"]["reason"]
    assert state["capabilities"]["attribution"] == "ko"
    assert state["capabilities"]["fallback"] == "java_agent"
    end = faulty.match_end()["data"]
    assert end["attribution"] == "ko"
    assert end["fallback"] == "java_agent"
    assert end["spawn"] == {"A": "ok", "B": "ok"}
    assert end["result"] == state["result"]
    warned = [log["msg"] for log in state["logs"] if log["level"] == "warn"]
    assert any("attribution" in msg and "java_agent" in msg for msg in warned)
    # Le verdict en ligne de commande relit le même journal et conclut pareil.
    report = verdict(engine_rig.journal(faulty.match_id))
    assert report["attribution"]["status"] == "ko"
    assert (report["attribution"]["reference"], report["attribution"]["attributed"]) == (
        reference,
        reference - 1,
    )
    assert faulty.replays()


def verdict_refused(records) -> dict:
    raise VerdictError("champ `runtime` manquant dans `match_start`")


def journal_unreadable(path) -> None:
    raise JournalError("ligne 3 du journal illisible")


@pytest.mark.parametrize(
    "name, failing, cause",
    [
        ("verdict", verdict_refused, "runtime"),
        ("read_journal", journal_unreadable, "ligne 3"),
    ],
)
def test_decided_result_survives_a_failed_verdict(
    engine_rig, monkeypatch, name, failing, cause
):
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.kills("A", 1)
    monkeypatch.setattr(engine_module, name, failing)
    duel.at_match(duel.state()["config"]["duration_s"])
    state = duel.finish()

    assert state["error"] is None
    assert state["result"]["outcome"] == "win"
    assert state["result"]["winner"] == "A"
    assert state["score"] == {"A": 1, "B": 0}
    assert state["capabilities"]["attribution"] is None
    (failure,) = duel.records("verdict_failed")
    assert cause in failure["data"]["cause"]
    end = duel.match_end()
    assert end["n"] > failure["n"]
    assert end["data"]["result"] == state["result"]
    assert end["data"]["score"] == {"A": 1, "B": 0}
    assert end["data"]["attribution"] == "unknown"
    assert end["data"]["spawn"] == {"A": "ok", "B": "ok"}
    assert end["data"]["fallback"] is None
    warned = [log["msg"] for log in state["logs"] if log["level"] == "warn"]
    assert any("verdict non calculé" in msg and cause in msg for msg in warned)
    monkeypatch.undo()
    assert duel.replays()


def test_decided_result_survives_a_journal_failure(engine_rig):
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.kills("A", 1)
    journal = duel.engine._match._journal
    write = journal.write

    def disk_full(type_, *args):
        if type_ == "match_end":
            raise OSError("disque plein")
        return write(type_, *args)

    journal.write = disk_full
    duel.at_match(duel.state()["config"]["duration_s"])
    state = duel.finish()

    assert state["result"]["winner"] == "A"
    assert duel.records("match_end") == []
    warned = [log["msg"] for log in state["logs"] if log["level"] == "warn"]
    assert any("fin de match absente du journal" in msg for msg in warned)


def failing_journal(duel: Duel, failed: str, error: Exception) -> list[str]:
    """Fait échouer toute écriture du type `failed` ; rend les types qu'il a vu passer."""
    journal = duel.engine._match._journal
    write = journal.write
    attempts: list[str] = []

    def broken(type_, *args):
        attempts.append(type_)
        if type_ == failed:
            raise error
        return write(type_, *args)

    journal.write = broken
    return attempts


ENCODING_FAILURE = UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed")


@pytest.mark.parametrize(
    "failed",
    ["bad_line", "event", "rule_fired", "effect_dropped", "match_end"],
)
@pytest.mark.parametrize(
    "error", [OSError("disque plein"), ENCODING_FAILURE, TypeError("type")], ids=["disque", "encodage", "type"]
)
def test_write_failure_at_any_step_keeps_the_result(engine_rig, failed, error):
    """Mort et kill au même tick : le lot est jeté, et chaque écriture du chemin peut lâcher."""
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    attempts = failing_journal(duel, failed, error)
    duel.mods["B"].write_raw(b"pas du json\n")
    death_ms = duel.mods["B"].t_ms
    duel.mods["B"].emit("player_death", {})
    duel.at_match(1 + duel.step_s)
    # Lu pendant l'attente du tampon, le kill rejoint la mort au tick qui conclut.
    duel.mods["A"].emit("zombie_kill", KILL, t_ms=death_ms - 1)

    state = duel.finish()

    assert failed in attempts, "la panne n'a pas été exercée"
    assert state["result"]["outcome"] == "death"
    assert state["result"]["winner"] == "A"
    assert state["score"] == {"A": 1, "B": 0}
    logs = [log["msg"] for log in state["logs"]]
    assert any("match terminé — A 1 / B 0" in msg for msg in logs)
    warned = [log["msg"] for log in state["logs"] if log["level"] == "warn"]
    assert any("journal incomplet" in msg for msg in warned)
    if failed == "match_end":
        assert duel.records("match_end") == []
    else:
        ending = duel.match_end()["data"]
        assert ending["result"]["winner"] == "A"
        assert ending["score"] == {"A": 1, "B": 0}
        assert ending["attribution"]


def test_lost_command_does_not_stop_the_match(engine_rig):
    """Une commande qui ne peut pas partir ne prive pas le lot de son `match_end`."""
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)

    def disk_full(command):
        raise OSError("disque plein")

    for channel in duel.engine._match._channels.values():
        channel.write = disk_full
    duel.kills("A", 1)
    engine_rig.until(lambda _: duel.records("command"))

    duel.at_match(duel.te_s + duel.step_s)
    duel.mods["B"].emit("player_death", {})
    duel.at_match(duel.te_s + duel.step_s)

    assert duel.finish()["result"]["winner"] == "A"
    assert duel.match_end()["data"]["score"] == {"A": 1, "B": 0}


TRANSPORT_FAILURE = OSError("disque en panne")


def refuse(*_):
    raise TRANSPORT_FAILURE


def restart_preparation_fails(duel: Duel) -> None:
    duel.engine._match._channels["A"].prepare_restart = refuse
    crash(duel, "A")


def ack_poll_fails(duel: Duel) -> None:
    duel.engine._match._channels["B"].poll_ack = refuse


def out_read_fails(duel: Duel) -> None:
    duel.engine._match._readers["A"]._read_from_offset = refuse


@pytest.mark.parametrize(
    ("fail", "step"),
    [
        (restart_preparation_fails, "relance impossible"),
        (ack_poll_fails, "suivi de `ack` du camp B"),
        (out_read_fails, "lecture de `out` du camp A"),
    ],
    ids=["prepare_restart", "poll_ack", "out"],
)
def test_transport_failure_in_match_closes_the_journal(engine_rig, fail, step):
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.kills("A", 1)
    core = duel.engine._match._core

    fail(duel)
    engine_rig.until(lambda _: core._submitted_end is not None)
    duel.at_match(duel.te_s + duel.step_s)

    state = duel.finish()
    assert state["error"] is None
    assert state["result"]["outcome"] == "invalidated"
    assert state["result"]["winner"] is None
    assert state["score"] == {"A": 1, "B": 0}
    ending = duel.match_end()["data"]
    assert ending["result"] == state["result"]
    assert ending["score"] == {"A": 1, "B": 0}
    for text in (step, "disque en panne"):
        assert text in ending["result"]["reason"]
    assert duel.replays()


def test_transport_failure_before_the_match_stays_a_launch_failure(engine_rig):
    """Sans cœur, il n'y a ni score à sauver ni `match_end` à écrire."""
    lobby = Lobby(engine_rig, PRESET)
    out_read_fails(lobby)

    state = engine_rig.wait("error")

    assert "disque en panne" in state["error"]
    assert lobby.records("match_end") == []


CLOCK_MATCH_S = 60


@pytest.mark.parametrize("step_s", [200, -200], ids=["avance", "recul"])
def test_wall_clock_step_neither_ends_nor_freezes_the_match(engine_rig, presets, step_s):
    """200 s dépassent la grâce : sur l'heure murale, l'avance invaliderait, le recul figerait."""
    edit_preset(presets, duration_s=CLOCK_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(10)
    duel.kills("A", 1)

    duel.wall.step_s = step_s
    state = duel.reach(20)

    assert state["phase"] == "running"
    assert state["servers"] == {"A": "up", "B": "up"}
    assert duel.records("match_end") == []

    duel.at_match(CLOCK_MATCH_S + duel.step_s)
    state = duel.finish()
    assert state["result"]["winner"] == "A"
    assert duel.match_end()["mt"] == CLOCK_MATCH_S
    assert duel.replays()


@pytest.mark.parametrize("step_s", [200, -5], ids=["avance", "recul"])
def test_events_still_count_after_a_wall_clock_step(engine_rig, step_s):
    """Le `t_ms` du mod suit le saut : l'événement reste compté tant que `te` reste positif."""
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(10)
    duel.kills("A", 1)

    duel.wall.step_s = step_s
    duel.reach(20)
    duel.kills("A", 1)

    duel.wait_for(lambda s: s["score"] == {"A": 2, "B": 0}, expected="second kill au score")


def test_acks_are_timed_on_the_monotonic_clock(engine_rig):
    lobby = Lobby(engine_rig, PRESET)
    for channel in lobby.engine._match._channels.values():
        assert channel._clock is lobby.clock


def test_t0_is_read_on_the_wall_when_the_match_starts(engine_rig):
    """Un saut au lobby ne décale pas `te` : `t0_ms` et le mod voient la même heure murale."""
    duel = Duel(engine_rig)
    duel.wall.step_s = 200
    duel.start_match()

    (running,) = [r for r in duel.records("state") if "t0_ms" in r["data"]]
    assert running["data"]["t0_ms"] == round((L_S + duel.t0_s + 200) * MS)
    duel.at_match(5)
    # La passe de 5 s est close : daté de cet instant, le kill serait un retard légitime.
    duel.mods["A"].t_ms += engine_rig.runtime["tick_ms"]
    duel.kills("A", 1)
    duel.wait_for(lambda s: s["score"] == {"A": 1, "B": 0}, expected="kill de A au score")
    assert duel.records("late_event") == []


def test_journal_refuses_nothing_on_the_match_path_unguarded():
    """Seules `match_start` et `t0_ms` s'écrivent sans filet : avant elles, rien n'est fixé."""
    source = inspect.getsource(engine_module)
    assert source.count("self._journal.write(") == 3
    assert 'self._journal.write(\n            "match_start"' in source
    assert 'self._journal.write("state", {"phase": "running"' in source
    assert "self._journal.write(type_, data, side, mt)" in source


def test_refused_start_touches_no_world(engine_rig):
    """Une valeur inconnue s'arrête avant les serveurs, les mondes et le dossier du match."""
    engine = engine_rig.build()
    for side in SIDES:
        make_world(engine_rig.zomboid, side)
    before = worlds_state(engine_rig.zomboid)

    ok, message = engine.action("start", {"preset": PRESET, "day_length": 8})

    assert not ok and "DayLength" in message
    assert engine.snapshot()["phase"] == "idle"
    assert engine._thread is None
    assert worlds_state(engine_rig.zomboid) == before
    assert not (engine_rig.zomboid / "duel-snapshots").exists()
    assert not engine_rig.launches.exists()
    assert not engine_rig.matches.exists()


def test_effective_day_length_is_checked_against_the_runtime(engine_rig):
    """Le preset n'a été contrôlé que sur `runtime.json` : c'est la table du moteur qui sert."""
    engine = engine_rig.build()
    engine.runtime = {**engine.runtime, "day_length_minutes": {"7": 240}}

    ok, message = engine.action("start", {"preset": PRESET})

    assert not ok and "DayLength" in message
    assert engine._thread is None


def test_refused_start_leaves_a_running_match_alone(engine_rig):
    duel = Duel(engine_rig)
    duel.start_match()

    ok, _ = duel.engine.action("start", {"preset": PRESET, "day_length": 8})

    assert not ok
    state = duel.reach(1)
    assert state["phase"] == "running"
    assert state["error"] is None


def test_refused_start_keeps_the_previous_result(engine_rig):
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(duel.state()["config"]["duration_s"])
    finished = duel.finish()

    ok, _ = duel.engine.action("start", {"preset": PRESET, "duration_s": "abc"})

    assert not ok
    state = duel.state()
    assert state["phase"] == "over"
    assert state["result"] == finished["result"]


def test_cancel_during_match_stops_servers(engine_rig):
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.kills("A", 1)

    assert duel.engine.action("cancel")[0]

    state = engine_rig.wait("idle", "error")
    assert state["phase"] == "idle", state["error"]
    assert state["result"] is None
    assert stopped_for_good(engine_rig)
    engine_rig.closed()
    assert duel.records("match_end") == []
    assert all(r["mt"] is not None for r in duel.records("state")[-2:])
    assert duel.replays()


def launch_session(rig, side: str) -> dict:
    """Session que le dernier lancement du serveur `side` a trouvée sur le disque."""
    return dict(parse_session((rig.seen(side)[-1] / "Lua" / f"duel_{side}_session.txt").read_bytes()))


def sent(duel: Duel, side: str) -> list[dict]:
    """Commandes du match vers `side`, sondes exclues."""
    return [
        record
        for record in duel.records("command")
        if record["side"] == side and record["mt"] is not None
    ]


def wait_sent(duel: Duel, side: str, count: int) -> list[dict]:
    duel.rig.until(lambda _: len(sent(duel, side)) >= count)
    return sent(duel, side)


def server_states(duel: Duel, side: str) -> list[str]:
    return [
        record["data"]["server"]
        for record in duel.records("state")
        if record["side"] == side and record["mt"] is not None and "server" in record["data"]
    ]


def forfeit_after_a_fresh_grace(duel: Duel, back_s: float) -> None:
    grace_s = duel.engine.preset(PRESET)["disconnect_grace_s"]
    duel.at_match(back_s + 60)
    duel.beat("B")
    state = duel.reach(back_s + grace_s - 1)
    assert state["phase"] == "running"

    duel.at_match(back_s + grace_s)
    state = duel.finish()
    assert state["result"]["outcome"] == "forfeit"
    assert state["result"]["winner"] == "B"


def invalidated_by_second_exit(duel: Duel, back_s: float) -> None:
    launches = len(duel.rig.seen("A"))
    crash(duel, "A")
    duel.rig.until(lambda s: s["servers"]["A"] == "error")
    duel.at_match(back_s + 1)
    state = duel.finish()
    assert state["result"]["outcome"] == "invalidated"
    assert state["result"]["winner"] is None
    assert "serveur A perdu" in state["result"]["reason"]
    assert len(duel.rig.seen("A")) == launches


@pytest.mark.parametrize("ending", [forfeit_after_a_fresh_grace, invalidated_by_second_exit])
def test_restart_in_match(engine_rig, presets, ending):
    rig = engine_rig
    edit_preset(presets, duration_s=RESTART_MATCH_S)
    duel = Duel(rig)
    duel.start_match()
    assert duel.engine.preset(PRESET)["disconnect_grace_s"] == 120

    duel.at_match(10)
    duel.beat("A")
    duel.beat("B")
    duel.kills("A", 1)
    # `at_match` laisse une passe juger l'instant avant le `beat` : l'écart reste sous 30 s.
    for te_s in range(38, 291, 28):
        duel.at_match(te_s)
        duel.beat("A")
        duel.beat("B")
    state = duel.reach(300)
    assert state["score"] == {"A": 1, "B": 0}
    match = duel.engine._match
    core = match._core
    launches = len(rig.seen("A"))
    played = b"played before the exit"
    world = world_dir(rig.zomboid, "A") / "map" / "chunk.bin"
    world.write_bytes(played)

    release = crash_and_hold(duel, "A")
    state = duel.state()
    assert state["phase"] == "running"
    assert state["servers"] == {"A": "restarting", "B": "up"}
    assert duel.reach(301)["players"]["A"] is None

    # A est muet depuis 140 s, au-delà de la grâce : elle est suspendue, le minuteur non.
    duel.at_match(400)
    duel.beat("B")
    state = duel.reach(430)
    assert state["phase"] == "running"
    assert state["servers"]["A"] == "restarting"
    assert state["clock"]["remaining_s"] == RESTART_MATCH_S - 430
    assert server_states(duel, "A") == ["restarting"]
    assert len(rig.seen("A")) == launches

    duel.at_match(440)
    release.set()
    state = rig.until(lambda s: s["servers"]["A"] == "up")
    assert len(rig.seen("A")) == launches + 1
    assert launch_session(rig, "A")["boot"] == 2
    assert launch_session(rig, "B")["boot"] == 1
    assert (rig.seen("A")[-1] / "Lua" / "duel_A_in.txt").read_bytes() == b""
    assert world.read_bytes() == played
    assert state["score"] == {"A": 1, "B": 0}
    assert match._core is core

    # Le `boot` 2 repart de `seq` 1 et atteint les mêmes règles, sur le même score.
    assert duel.mods["A"].read_session()["boot"] == 2
    duel.kills("A", 1)
    state = rig.until(lambda s: s["score"]["A"] == 2)
    assert state["score"] == {"A": 2, "B": 0}
    assert server_states(duel, "A") == ["restarting", "up"]

    ending(duel, duel.te_s)
    assert stopped_for_good(rig)
    assert duel.replays()


def test_drift_decides_after_the_return(engine_rig, presets):
    """La relance ne compte pas, mais la dérive tranche sur ce qui suit le retour."""
    edit_preset(presets, day_length=1)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.beat("A")
    duel.beat("B")
    engine_rig.until(lambda s: s["clock"]["drift_s"] == 0)

    release = crash_and_hold(duel, "A")
    duel.at_match(2)
    duel.beat("B", age=1.7)
    state = duel.reach(3)
    assert state["phase"] == "running"
    assert state["clock"]["drift_s"] == 0

    release.set()
    engine_rig.until(lambda s: s["servers"]["A"] == "up")
    state = duel.reach(4)
    assert state["phase"] == "running"

    # B a pris 1,7 d'avance pendant la relance : c'est son nouveau repère, pas une dérive.
    duel.mods["A"].read_session()
    duel.beat("A", age=0.0)
    state = duel.reach(5)
    assert state["phase"] == "running"
    assert state["clock"]["drift_s"] == 0

    duel.at_match(6)
    duel.mods["B"].beat(age=3.4, players=(PLAYERS["B"],))
    duel.at_match(duel.te_s + duel.step_s)
    state = duel.finish()
    assert state["result"]["outcome"] == "invalidated"
    assert state["clock"]["drift_s"] == -63.75
    assert "dérive" in state["result"]["reason"]
    assert duel.replays()


def test_paused_world_of_an_absent_player_is_not_drift(engine_rig, presets):
    """`PauseEmpty=true` fige le monde d'un joueur parti : son absence n'est pas une dérive.

    A décroche 40 s, son monde reste à l'âge 0 pendant que B prend 1,7 h (63,75 s à
    `day_length` 1). Sous la grâce de 120 s, le match continue ; au retour de A, la dérive
    repart d'un repère neuf et juge de nouveau. Mutation : retirer `_suspend_drift` invalide
    le match pendant l'absence, avant que la grâce n'expire.
    """
    edit_preset(presets, day_length=1, duration_s=RESTART_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.beat("A", age=0.0)
    duel.beat("B", age=0.0)
    engine_rig.until(lambda s: s["clock"]["drift_s"] == 0)

    for now_s, age_b in ((11, 0.6), (21, 1.2), (31, 1.7)):
        duel.at_match(now_s)
        duel.mods["A"].beat(age=0.0, players=())
        duel.read("A")
        duel.beat("B", age=age_b)
        state = duel.reach(now_s + 1)
        assert state["phase"] == "running"
        assert state["players"]["A"] is None
        assert state["clock"]["drift_s"] == 0

    duel.at_match(41)
    duel.beat("A", age=0.0)
    state = engine_rig.until(lambda s: s["players"]["A"] == PLAYERS["A"])
    assert state["phase"] == "running"
    assert state["clock"]["drift_s"] == 0

    duel.at_match(51)
    duel.beat("A", age=0.25)
    duel.beat("B", age=1.95)
    state = duel.reach(52)
    assert state["phase"] == "running"
    assert state["clock"]["drift_s"] == 0

    # Le repère neuf juge encore : 1,7 h d'avance prise par B après le retour invalide.
    duel.at_match(61)
    duel.beat("A", age=0.25)
    duel.mods["B"].beat(age=3.65, players=(PLAYERS["B"],))
    duel.at_match(duel.te_s + duel.step_s)
    state = duel.finish()
    assert state["result"]["outcome"] == "invalidated"
    assert state["clock"]["drift_s"] == -63.75
    assert duel.replays()


def test_empty_server_double_ticks_and_beats_every_ten_seconds(tmp_path):
    """H3 contredite : avec `PauseEmpty=false`, un serveur vide tique et bat au rythme nominal."""
    mod = FakeMod(tmp_path, "A")

    empty = EmptyServer(mod, age=1.0, start_s=40)
    empty.run_until(49)
    assert not mod.out_path.exists()
    empty.run_until(60)

    lines = [json.loads(line) for line in mod.out_path.read_bytes().splitlines()]
    assert [line["kind"] for line in lines] == ["beat", "beat"]
    assert [line["data"]["players"] for line in lines] == [[], []]
    assert [line["data"]["age"] for line in lines] == pytest.approx([1.27, 1.54])


def test_restarted_empty_server_reopens_the_mark_before_its_player_returns(engine_rig, presets):
    """Le serveur relancé bat sans attendre son joueur : son premier `beat` ouvre le repère.

    Il avance ensuite au rythme de B pendant la reconnexion : aucune dérive ne s'y ajoute.
    Un monde qui s'arrêterait, lui, creuserait l'écart à chaque `beat` de B.
    """
    edit_preset(presets, day_length=1, duration_s=RESTART_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.beat("A", age=3.0)
    duel.beat("B", age=0.0)
    engine_rig.until(lambda s: s["clock"]["drift_s"] == 0)
    duel.at_match(11)
    duel.beat("A", age=3.5)
    duel.beat("B", age=0.0)
    engine_rig.until(lambda s: s["clock"]["drift_s"] == 18.75)

    release = crash_and_hold(duel, "A")
    duel.at_match(40)
    duel.beat("B", age=4.0)
    duel.reach(41)
    release.set()
    engine_rig.until(lambda s: s["servers"]["A"] == "up")
    duel.mods["A"].read_session()

    empty = EmptyServer(duel.mods["A"], age=1.0, start_s=41)
    duel.at_match(51)
    empty.run_until(51)
    duel.reach(52)
    age_b = 4.0
    for now_s in (61, 71):
        duel.at_match(now_s)
        empty.run_until(now_s)
        age_b += EMPTY_AGE_PER_BEAT
        duel.beat("B", age=age_b)
        state = duel.reach(now_s + 1)
        assert state["phase"] == "running"
        assert state["servers"]["A"] == "up"
        assert state["players"]["A"] is None
        assert state["clock"]["drift_s"] == 18.75

    duel.at_match(75)
    duel.beat("A", age=empty.age)
    state = engine_rig.until(lambda s: s["players"]["A"] == PLAYERS["A"])
    assert state["clock"]["drift_s"] == 18.75


def test_no_text_still_states_that_an_empty_server_stops_ticking():
    """H3 est contredite : le prochain lecteur ne doit pas raisonner sur cette prémisse."""
    stale = ("ne tique" + " pas", "arrête de" + " tiquer")
    root = Path(__file__).resolve().parent.parent
    texts = [
        *root.glob("service/*.py"),
        *root.glob("tests/*.py"),
        root / "docs/campaigns/phase1/spec.md",
    ]

    assert [
        path.name
        for path in texts
        if any(phrase in path.read_text(encoding="utf-8") for phrase in stale)
    ] == []


def test_restart_keeps_the_match_and_the_acquired_drift(engine_rig, presets):
    """Comportement d'une relance réelle : le monde repart de sa dernière sauvegarde.

    A revient avec un âge inférieur à celui de sa sortie, après un arrêt pendant lequel B a
    continué. Ni cet arrêt, ni ce recul ne sont de la dérive : le match continue. L'écart
    mesuré avant la sortie reste acquis, et s'ajoute à ce qui se mesure après le retour.
    """
    edit_preset(presets, day_length=1, duration_s=RESTART_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.beat("A", age=3.0)
    duel.beat("B", age=0.0)
    engine_rig.until(lambda s: s["clock"]["drift_s"] == 0)
    duel.at_match(11)
    duel.beat("A", age=3.5)
    duel.beat("B", age=0.0)
    engine_rig.until(lambda s: s["clock"]["drift_s"] == 18.75)

    release = crash_and_hold(duel, "A")
    duel.at_match(40)
    duel.beat("B", age=4.0)
    assert duel.reach(41)["clock"]["drift_s"] == 18.75

    release.set()
    engine_rig.until(lambda s: s["servers"]["A"] == "up")
    # Premier heartbeat en retard sur les 10 s nominales : le repère attend A, et B avance encore.
    duel.at_match(60)
    duel.beat("B", age=5.0)
    duel.at_match(71)
    duel.mods["A"].read_session()
    duel.beat("A", age=1.0)
    state = duel.reach(72)
    assert state["phase"] == "running"
    assert state["clock"]["drift_s"] == 18.75

    duel.at_match(73)
    duel.beat("A", age=1.25)
    state = engine_rig.until(lambda s: s["clock"]["drift_s"] == 28.125)
    assert state["phase"] == "running"

    duel.at_match(74)
    duel.mods["A"].beat(age=2.25, players=(PLAYERS["A"],))
    duel.at_match(duel.te_s + duel.step_s)
    state = duel.finish()
    assert state["result"]["outcome"] == "invalidated"
    assert state["clock"]["drift_s"] == 65.625
    assert duel.replays()


def test_drift_ignores_a_beat_of_the_old_boot(engine_rig, presets):
    """Le `java` survivant du `boot` révolu tique encore : ni âge, ni joueur, ni dérive."""
    edit_preset(presets, day_length=1)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.beat("A")
    duel.beat("B")
    engine_rig.until(lambda s: s["clock"]["drift_s"] == 0)

    release = crash_and_hold(duel, "A")
    duel.at_match(2)
    duel.beat("A")
    duel.beat("B", age=1.7)
    state = duel.reach(3)
    assert state["phase"] == "running"
    assert state["clock"]["drift_s"] == 0
    assert state["players"]["A"] is None

    release.set()
    engine_rig.until(lambda s: s["servers"]["A"] == "up")
    state = duel.reach(4)
    assert state["phase"] == "running"
    assert state["clock"]["drift_s"] == 0
    assert duel.replays()


def test_drift_waits_for_the_availability(engine_rig, presets):
    """Un heartbeat du nouveau `boot` reçu en relance ne pose aucun repère : le camp n'est pas `up`."""
    edit_preset(presets, day_length=1)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.beat("A")
    duel.beat("B")
    engine_rig.until(lambda s: s["clock"]["drift_s"] == 0)

    release = crash_and_hold(duel, "A")
    duel.mods["A"].read_session()
    duel.at_match(2)
    duel.beat("A")
    duel.beat("B", age=1.7)
    state = duel.reach(3)
    assert state["phase"] == "running"
    assert state["servers"]["A"] == "restarting"
    assert state["clock"]["drift_s"] == 0

    release.set()
    engine_rig.until(lambda s: s["servers"]["A"] == "up")
    # Pris dès la relance, le repère de A verrait ici 1,7 d'avance, au-delà du seuil.
    duel.at_match(4)
    duel.beat("A", age=1.7)
    state = duel.reach(5)
    assert state["phase"] == "running"
    assert state["clock"]["drift_s"] == 0
    assert duel.replays()


def test_no_command_while_restarting(engine_rig, presets):
    budget = {"threats_per_minute": 6, "concurrent_effects": 1, "per_effect_cooldown_s": 20}
    edit_preset(presets, budget=budget)
    duel = Duel(engine_rig)
    duel.start_match()
    assert engine_rig.runtime["cmd_result_timeout_s"] == 60

    # Sans `cmd_result`, cette commande tient l'unique place vers A jusqu'à `mt` = 61.
    duel.at_match(1)
    duel.kills("B", 1)
    (first,) = wait_sent(duel, "A", 1)
    first_seq = first["data"]["command"]["seq"]

    duel.reach(30)
    release = crash_and_hold(duel, "A")
    duel.at_match(duel.te_s + duel.step_s)
    engine_rig.until(lambda _: duel.records("lost_on_restart"))
    (lost,) = duel.records("lost_on_restart")
    assert (lost["data"], lost["side"]) == ({"seq": first_seq}, "A")

    duel.reach(31)
    duel.kills("B", 3)
    # Ce lot vers B est plus récent que celui qui attend A : il part quand même.
    duel.reach(33)
    duel.kills("A", 1)
    assert wait_sent(duel, "B", 1)[0]["mt"] >= 33
    duel.reach(35)
    assert len(sent(duel, "A")) == 1

    duel.at_match(40)
    release.set()
    engine_rig.until(lambda s: s["servers"]["A"] == "up")
    assert launch_session(engine_rig, "A")["cmd_floor"] == first_seq
    duel.at_match(40 + duel.step_s)

    second = wait_sent(duel, "A", 2)[1]
    assert second["data"]["command"]["n"] == 6
    assert second["data"]["command"]["seq"] > first_seq
    up = next(
        record
        for record in duel.records("state")
        if record["side"] == "A"
        and record["data"].get("server") == "up"
        and record["mt"] is not None
    )
    assert second["mt"] == up["mt"]
    assert duel.records("cmd_timeout") == []
    # La commande perdue compte encore : 2 vers A et 1 vers B sur la fenêtre d'une minute.
    state = engine_rig.until(lambda s: s["threats_per_min"] == 3.0)
    assert state["phase"] == "running"

    duel.at_match(engine_rig.engine.preset(PRESET)["duration_s"])
    duel.finish()
    assert duel.replays()


@pytest.mark.parametrize(
    ("lead", "backlog", "passes"),
    [
        (b"", b"", DRAIN_PASSES),
        (b"", OVER_POLL_LINE, DRAIN_PASSES),
        (b"", OVER_POLL_LINE, 1),
        (OVER_POLL_LINE, OVER_POLL_LINE, 1),
    ],
    ids=["a_jour", "retard_de_lecture", "budget_depasse", "repere_depasse"],
)
def test_result_written_before_exit_is_not_lost(
    engine_rig, presets, lead, backlog, passes, monkeypatch
):
    """`cmd_result` écrit juste avant la sortie : seule la commande muette est perdue.

    Derrière plus de `POLL_MAX` octets en attente, il compte encore : la relance attend tout,
    y compris quand ce retard dépasse le budget de lecture d'une passe, ou quand `lead` a posé
    un repère de lecture que le résultat dépasse.
    """
    monkeypatch.setattr("service.transport.DRAIN_PASSES", passes)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    duel.kills("B", 1)
    unanswered = wait_sent(duel, "A", 1)[0]["data"]["command"]["seq"]
    duel.at_match(30)
    duel.kills("B", 1)
    answered = wait_sent(duel, "A", 2)[1]["data"]["command"]["seq"]

    match = duel.engine._match
    server = match.pair.servers["A"]
    poll_out = match._poll_out
    te_s = duel.te_s + duel.step_s
    due_ms = int((L_S + (duel.t0_s + te_s)) * MS)

    def exit_right_after_the_read(now_ms: int) -> None:
        """Pire instant : `out` vient d'être lu, puis le résultat s'écrit et le serveur sort.

        Dans une passe qui exécute un tick : sinon le `cmd_result` lu ensuite passerait
        avant le `lost_on_restart` dans le tick, et masquerait une perte déclarée à tort.
        """
        if now_ms >= due_ms:
            duel.mods["A"].write_raw(lead)
        poll_out(now_ms)
        if now_ms >= due_ms:
            match._poll_out = poll_out
            duel.mods["A"].write_raw(backlog)
            duel.mods["A"].cmd_result(answered, "applied", spawned=2)
            crash(duel, "A")
            engine_rig.until(lambda _: server.exit_code is not None)

    channel = match._channels["A"]
    prepare_restart = channel.prepare_restart
    declared = []

    def spied_restart(unresolved):
        """Le cœur écarterait au tick suivant une perte contredite : le constat se lit ici."""
        declared.extend(unresolved)
        return prepare_restart(unresolved)

    channel.prepare_restart = spied_restart
    match._poll_out = exit_right_after_the_read
    duel.at_match(te_s)
    engine_rig.until(lambda s: s["servers"]["A"] == "restarting")
    assert declared == [unanswered]
    duel.at_match(te_s + duel.step_s)
    engine_rig.until(lambda _: duel.records("lost_on_restart"))
    assert [r["data"]["seq"] for r in duel.records("lost_on_restart")] == [unanswered]
    assert [r["data"]["data"]["seq"] for r in duel.records("cmd_result")][-1] == answered


@pytest.mark.parametrize("passes", [DRAIN_PASSES, 1], ids=["budget", "budget_depasse"])
def test_final_tick_counts_a_kill_behind_a_read_backlog(engine_rig, presets, passes, monkeypatch):
    """Le tick final conclut pour de bon : il ne laisse pas un kill au-delà de `POLL_MAX`.

    Un retard plus long que le budget d'une passe retient ce tick jusqu'à la fin de la lecture.
    """
    monkeypatch.setattr("service.transport.DRAIN_PASSES", passes)
    edit_preset(presets, duration_s=CLOCK_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.reach(CLOCK_MATCH_S - duel.step_s)

    match = duel.engine._match
    poll_out = match._poll_out
    due_ms = int((L_S + duel.t0_s + CLOCK_MATCH_S) * MS)

    def backlog_before_the_last_read(now_ms: int) -> None:
        if now_ms >= due_ms:
            match._poll_out = poll_out
            duel.mods["A"].write_raw(OVER_POLL_LINE)
            duel.mods["A"].emit("zombie_kill", KILL)
        poll_out(now_ms)

    match._poll_out = backlog_before_the_last_read
    # `at` et non `at_match` : le kill reste daté du dernier tick, avant la fin.
    duel.mods["A"].t_ms = round((L_S + duel.t0_s + CLOCK_MATCH_S - duel.step_s / 4) * MS)
    duel.at(duel.t0_s + CLOCK_MATCH_S)

    assert duel.finish()["result"]["winner"] == "A"
    assert duel.replays()


def after_a_stale_goal(duel: Duel, te_s: float, side: str, write) -> None:
    """À la passe de `te_s`, `write` écrit après le repère d'une lecture de `side` en retard.

    Cette passe atteint alors le repère, retenu d'une passe antérieure, et clôt son retard
    sans voir ce que `write` a écrit : la ligne de plus qui les sépare remplit son `poll`. Il
    faut un budget d'une seule passe.
    """
    match = duel.engine._match
    poll_out = match._poll_out
    due_ms = int((L_S + duel.t0_s + te_s) * MS)

    def behind_then_written(now_ms: int) -> None:
        if now_ms >= due_ms:
            match._poll_out = poll_out
            reader = match._readers[side]
            duel.mods[side].write_raw(OVER_POLL_LINE)
            list(reader.drain())
            assert reader.behind
            duel.mods[side].write_raw(OVER_POLL_LINE)
            write()
        poll_out(now_ms)

    match._poll_out = behind_then_written


def test_final_tick_reads_past_a_goal_older_than_the_deadline(engine_rig, presets, monkeypatch):
    """Un kill écrit après le repère d'une lecture en retard compte encore au tick final."""
    monkeypatch.setattr("service.transport.DRAIN_PASSES", 1)
    edit_preset(presets, duration_s=CLOCK_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.reach(CLOCK_MATCH_S - duel.step_s)

    after_a_stale_goal(
        duel, CLOCK_MATCH_S, "A", lambda: duel.mods["A"].emit("zombie_kill", KILL)
    )
    duel.mods["A"].t_ms = round((L_S + duel.t0_s + CLOCK_MATCH_S - duel.step_s / 4) * MS)
    duel.at(duel.t0_s + CLOCK_MATCH_S)

    assert duel.finish()["result"]["winner"] == "A"
    assert duel.replays()


def test_earlier_death_behind_a_backlog_beats_a_later_one(engine_rig, monkeypatch):
    """La mort la plus ancienne décide, même lue après une plus récente de l'autre camp."""
    monkeypatch.setattr("service.transport.DRAIN_PASSES", 1)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.reach(1)
    death_ms = duel.mods["A"].t_ms

    duel.mods["A"].write_raw(OVER_POLL_LINE * 3)
    duel.mods["A"].emit("player_death", {}, t_ms=death_ms)
    duel.mods["B"].emit("player_death", {}, t_ms=death_ms + 1)
    duel.at_match(1 + duel.step_s)
    duel.read("A")
    duel.at_match(1 + 2 * duel.step_s)

    state = duel.finish()
    assert (state["result"]["outcome"], state["result"]["winner"]) == ("death", "B")
    assert duel.replays()


def test_earlier_death_after_a_stale_goal_beats_a_later_one(engine_rig, monkeypatch):
    """Une mort reçue relit l'autre camp au-delà d'un repère plus ancien qu'elle."""
    monkeypatch.setattr("service.transport.DRAIN_PASSES", 1)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.reach(1)
    death_ms = duel.mods["A"].t_ms

    def deaths() -> None:
        duel.mods["A"].emit("player_death", {}, t_ms=death_ms)
        duel.mods["B"].emit("player_death", {}, t_ms=death_ms + 1)

    after_a_stale_goal(duel, 1 + duel.step_s, "A", deaths)
    duel.at_match(1 + duel.step_s)

    state = duel.finish()
    assert (state["result"]["outcome"], state["result"]["winner"]) == ("death", "B")
    assert duel.replays()


def to_countdown(rig) -> Duel:
    duel = Duel(rig)
    duel.t0_s = rig.runtime["countdown_s"]
    duel.join_and_resolve()
    state = rig.wait("countdown", "error")
    assert state["phase"] == "countdown", state["error"]
    for mod in duel.mods.values():
        mod.t_ms = round(L_S * MS)
    return duel


def test_death_during_the_countdown_is_judged_at_the_first_tick(engine_rig):
    """Le mod ne la redira pas : le camp vivant gagne à `t0`, le match ne court pas."""
    duel = to_countdown(engine_rig)
    line = duel.mods["A"].emit("player_death", {})
    duel.read("A")

    duel.at_match(0)
    state = duel.finish()

    assert (state["result"]["outcome"], state["result"]["winner"]) == ("death", "B")
    assert duel.match_end()["mt"] == 0
    (early,) = duel.records("early_death")
    assert (early["side"], early["mt"]) == ("A", None)
    # Un seul `event` : celui du tick qui juge, que le rejeu retrouve.
    assert [r["mt"] for r in duel.records("event") if r["data"] == json.loads(line)] == [0]
    assert duel.replays()


def test_death_just_before_t0_is_judged_once_the_buffer_has_settled(engine_rig):
    duel = to_countdown(engine_rig)
    duel.at(engine_rig.runtime["countdown_s"] - 0.25)
    duel.mods["B"].emit("player_death", {}, t_ms=round((L_S + 2.75) * MS))
    duel.read("B")

    duel.at_match(0)
    engine_rig.wait("running", "over")
    duel.at_match(engine_rig.runtime["conclusion_settle_ms"] / MS)
    state = engine_rig.wait("over", "error")

    assert (state["result"]["outcome"], state["result"]["winner"]) == ("death", "A")
    assert duel.match_end()["mt"] < 5
    assert duel.replays()


def test_death_dated_before_t0_but_read_after_it_decides(engine_rig):
    """Le tampon du mod peut passer `t0` : ce qui compte est la date du fait."""
    duel = to_countdown(engine_rig)
    duel.at_match(0)
    engine_rig.wait("running")
    duel.mods["A"].emit("player_death", {}, t_ms=round((L_S + 2.5) * MS))

    state = duel.finish()

    assert (state["result"]["outcome"], state["result"]["winner"]) == ("death", "B")
    assert duel.replays()


def test_oldest_of_two_deaths_before_t0_decides(engine_rig):
    duel = to_countdown(engine_rig)
    duel.mods["A"].emit("player_death", {}, t_ms=round((L_S + 1) * MS))
    duel.mods["B"].emit("player_death", {}, t_ms=round((L_S + 0.5) * MS))
    duel.read("A")
    duel.read("B")

    duel.at_match(0)
    state = duel.finish()

    assert (state["result"]["outcome"], state["result"]["winner"]) == ("death", "A")


def test_death_in_the_lobby_is_not_lost_by_a_cancel(engine_rig):
    """Sa trace part à la lecture : un duel annulé au décompte la garde au journal."""
    duel = to_countdown(engine_rig)
    duel.mods["A"].emit("player_death", {})
    duel.wait_for(lambda _: duel.records("early_death"), expected="`early_death` au journal")

    assert duel.engine.action("cancel")[0]
    engine_rig.wait("idle")
    assert len(duel.records("early_death")) == 1


def test_oldest_death_written_second_decides(engine_rig):
    """La mort de A, 400 ms plus récente, arrive d'abord : c'est celle de B qui compte."""
    duel = Duel(engine_rig)
    duel.start_match()
    duel.reach(1)
    death_ms = duel.mods["A"].t_ms

    duel.mods["A"].emit("player_death", {}, t_ms=death_ms + 400)
    duel.at_match(1 + duel.step_s)
    duel.read("A")
    assert duel.state()["result"] is None
    duel.mods["B"].emit("player_death", {}, t_ms=death_ms)

    state = duel.finish()
    assert (state["result"]["outcome"], state["result"]["winner"]) == ("death", "A")
    assert duel.replays()


def test_kill_dated_before_the_timer_but_flushed_after_it_counts(engine_rig, presets):
    edit_preset(presets, duration_s=CLOCK_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.reach(CLOCK_MATCH_S - duel.step_s)
    deadline_ms = round((L_S + duel.t0_s + CLOCK_MATCH_S) * MS)

    duel.at_match(CLOCK_MATCH_S)
    duel.sync_pump()
    assert duel.state()["phase"] == "running"
    duel.mods["A"].emit("zombie_kill", KILL, t_ms=deadline_ms - 200)

    state = duel.finish()
    assert (state["result"]["outcome"], state["result"]["winner"]) == ("win", "A")
    assert duel.match_end()["mt"] == CLOCK_MATCH_S
    assert duel.replays()


def test_kill_dated_after_the_timer_does_not_count(engine_rig, presets):
    """L'attente laisse lire plus loin que le terme : elle n'allonge pas le match."""
    edit_preset(presets, duration_s=CLOCK_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.reach(CLOCK_MATCH_S - duel.step_s)
    deadline_ms = round((L_S + duel.t0_s + CLOCK_MATCH_S) * MS)

    duel.at_match(CLOCK_MATCH_S)
    duel.sync_pump()
    duel.mods["A"].emit("zombie_kill", KILL, t_ms=deadline_ms + 200)

    state = duel.finish()
    assert state["result"]["outcome"] == "draw"
    assert duel.replays()


def test_forfeit_waits_for_the_buffer_too(engine_rig, presets):
    """Une mort encore dans le tampon passe avant la fin que le service allait prononcer."""
    edit_preset(presets, duration_s=LONG_MATCH_S, disconnect_grace_s=CLOCK_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(50)
    for side in SIDES:
        duel.beat(side)
    duel.at_match(95)
    duel.beat("B")
    duel.at_match(112)
    duel.sync_pump()
    assert duel.state()["result"] is None
    duel.mods["B"].emit("player_death", {})

    state = duel.finish()
    assert state["result"]["outcome"] == "death"


def test_return_during_the_wait_leaves_the_next_conclusion_its_own(engine_rig, presets):
    """L'absent revient pendant l'attente : la mort d'après attend encore le tampon du mod."""
    edit_preset(presets, duration_s=LONG_MATCH_S, disconnect_grace_s=CLOCK_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(50)
    for side in SIDES:
        duel.beat(side)
    duel.at_match(95)
    duel.beat("B")
    duel.at_match(112)
    duel.sync_pump()
    duel.beat("A")
    duel.beat("B")

    duel.at_match(112 + engine_rig.runtime["conclusion_settle_ms"] / MS + duel.step_s)
    duel.sync_pump()
    duel.sync_pump()
    assert duel.state()["result"] is None

    death_ms = duel.mods["A"].t_ms
    duel.mods["A"].emit("player_death", {}, t_ms=death_ms)
    duel.read("A")
    duel.at_match(duel.te_s + duel.step_s)
    duel.sync_pump()
    assert duel.state()["result"] is None
    duel.mods["B"].emit("player_death", {}, t_ms=death_ms - 400)

    state = duel.finish()
    assert (state["result"]["outcome"], state["result"]["winner"]) == ("death", "A")
    assert duel.replays()


def test_hurt_supply_plays_without_any_wound_before_the_match(engine_rig):
    """Le preset par défaut, sans blessure ni `hook_seen` : la table annoncée est celle jouée."""
    duel = Duel(engine_rig, "duel_rapide")
    duel.start_match()
    match = duel.engine._match
    assert match._played_table == match.table
    assert duel.state()["capabilities"]["withdrawn"] == []

    duel.at_match(1)
    duel.played(duel.mods["A"].emit("damage_taken", {"hp": 88, "source": "health"}))
    engine_rig.until(lambda _: duel.records("command"))

    assert [r["data"]["rule"] for r in duel.records("rule_fired")] == ["hurt_supply"]
    assert duel.records("command")[-1]["data"]["command"]["kind"] == "supply_drop"
    assert [r for r in duel.records("event") if r["data"]["kind"] == "hook_seen"] == []


def proofs_file(rig) -> dict:
    return json.loads((rig.matches / PROOFS_NAME).read_text(encoding="utf-8"))


def rematch(duel: Duel) -> None:
    """Ramène `duel` au lobby d'une revanche, à l'instant courant du banc."""
    for mod in duel.mods.values():
        mod.restart(1)
        mod.seq = 1
    ok, message = duel.engine.action("rematch")
    assert ok, message
    state = duel.rig.wait("lobby", "error")
    assert state["phase"] == "lobby", state["error"]
    duel.match_id = state["match_id"]


def test_proof_survives_to_the_next_match(engine_rig):
    """Une blessure vue une fois vaut pour le couple : la revanche n'attend ni ne retire rien."""
    duel = Duel(engine_rig, "duel_rapide")
    duel.start_match()
    duel.at_match(1)
    duel.mods["A"].emit("damage_taken", {"hp": 88})
    duel.mods["A"].emit("player_death", {})
    duel.finish()
    (hooks,) = proofs_file(engine_rig).values()
    assert hooks == {"OnPlayerGetDamage": {"status": "proven"}}

    rematch(duel)
    now_s = duel.t0_s + duel.te_s
    duel.at(now_s)
    duel.join_and_resolve()
    state = engine_rig.wait("countdown", "error")

    assert state["phase"] == "countdown", state["error"]
    assert state_entered_at(duel, "countdown") == (L_S + now_s) * MS
    assert state["capabilities"]["withdrawn"] == []


def test_death_no_signal_saw_withdraws_from_the_next_match_only(engine_rig):
    """Seule preuve d'échec : un mort sans blessure vue. Le match suivant s'en souvient."""
    duel = Duel(engine_rig, "duel_rapide")
    duel.start_match()
    assert duel.state()["capabilities"]["withdrawn"] == []
    duel.at_match(1)
    duel.mods["B"].emit("player_death", {})
    duel.finish()
    (hooks,) = proofs_file(engine_rig).values()
    assert hooks == {"OnPlayerGetDamage": {"status": "failed", "sides": ["B"]}}

    rematch(duel)
    duel.at(duel.t0_s + duel.te_s)
    duel.join_and_resolve()
    state = engine_rig.wait("countdown", "error")

    assert state["phase"] == "countdown", state["error"]
    assert state["capabilities"]["withdrawn"] == ["damage_taken"]
    assert state["capabilities"]["disabled_rules"] == ["hurt_supply"]
    assert state["config"]["rules_hash"] == reduced_hash("duel_rapide")
    assert state["config"]["rules_hash"] != preset_hash("duel_rapide")


def preset_table(name: str) -> dict:
    path = Path(engine_module.PRESETS_DIR) / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def preset_hash(name: str) -> str:
    return rules_hash(preset_table(name))


def reduced_hash(name: str) -> str:
    return rules_hash(narrow_table(preset_table(name), ["damage_taken"]))


def test_withdrawal_moves_hash_announcement_and_journal_together(engine_rig):
    """Régression A2 : dès le lobby, le hash est celui de la table réduite, jusqu'au sceau."""
    lobby = Lobby(engine_rig, "duel_rapide", failed_sides=("B",))
    announced = lobby.state()

    assert announced["config"]["rules_hash"] == reduced_hash("duel_rapide")
    assert announced["config"]["rules_hash"] != preset_hash("duel_rapide")
    assert announced["capabilities"]["table"] == {
        "atoms": ["zombie_kill"],
        "rules": ["kill_baseline"],
    }
    assert announced["capabilities"]["disabled_rules"] == ["hurt_supply"]

    lobby.join_and_resolve()
    state = engine_rig.wait("countdown", "error")

    assert state["phase"] == "countdown", state["error"]
    assert state["config"]["rules_hash"] == announced["config"]["rules_hash"]
    assert state["capabilities"]["table"] == announced["capabilities"]["table"]
    (start,) = lobby.records("match_start")
    assert start["data"]["build"] == lobby.state()["build"]
    assert start["data"]["preset_hash"] == preset_hash("duel_rapide")
    assert "rules_hash" not in start["data"]
    (seal,) = lobby.records("table_sealed")
    assert seal["data"] == {
        "rules_hash": reduced_hash("duel_rapide"),
        "preset_hash": preset_hash("duel_rapide"),
        **announced["capabilities"]["table"],
        "withdrawn": ["damage_taken"],
        "disabled_rules": ["hurt_supply"],
    }
    (withdrawn,) = lobby.records("atom_withdrawn")
    assert withdrawn["n"] < seal["n"]
    assert withdrawn["data"]["hook"] == "OnPlayerGetDamage"
    logs = [line["msg"] for line in state["logs"]]
    assert any("damage_taken" in line and "jamais détectée" in line for line in logs)
    assert any(seal["data"]["rules_hash"] in line for line in logs)


def test_signal_in_the_lobby_gives_the_preset_hash_back(engine_rig):
    """L'échec levé avant la clôture rend tout : la table, l'annonce et le hash."""
    lobby = Lobby(engine_rig, "duel_rapide", failed_sides=("B",))
    assert lobby.state()["config"]["rules_hash"] == reduced_hash("duel_rapide")

    lobby.mods["B"].hook_seen()
    lobby.join_and_resolve()
    state = engine_rig.wait("countdown", "error")

    assert state["phase"] == "countdown", state["error"]
    assert state["config"]["rules_hash"] == preset_hash("duel_rapide")
    assert "hurt_supply" in state["capabilities"]["table"]["rules"]
    assert state["capabilities"]["disabled_rules"] == []
    (seal,) = lobby.records("table_sealed")
    assert seal["data"]["rules_hash"] == preset_hash("duel_rapide")
    assert lobby.records("atom_withdrawn") == []


def test_same_state_gives_the_same_hash_on_the_next_match(engine_rig):
    duel = withdrawn_duel(engine_rig, "duel_rapide")
    first = duel.state()["config"]["rules_hash"]
    duel.at_match(1)
    duel.mods["B"].emit("player_death", {})
    duel.finish()

    rematch(duel)
    assert duel.state()["config"]["rules_hash"] == first
    duel.at(duel.t0_s + duel.te_s)
    duel.join_and_resolve()
    state = engine_rig.wait("countdown", "error")

    assert state["phase"] == "countdown", state["error"]
    assert state["config"]["rules_hash"] == first
    (seal,) = duel.records("table_sealed")
    assert seal["data"]["rules_hash"] == first


@pytest.mark.parametrize(
    ("preset", "failed_sides"),
    [
        ("duel_rapide", ()),
        ("duel_rapide", ("B",)),
        ("pression", ()),
        ("pression", ("A", "B")),
    ],
)
def test_table_hash_and_applied_effects_agree(engine_rig, preset, failed_sides):
    """Cohérence croisée : ce que le cœur joue, ce que dit le hash, ce qui part vers les mods."""
    duel = Duel(engine_rig, preset, failed_sides=failed_sides)
    duel.start_match()
    played = duel.engine._match._played_table

    duel.at_match(1)
    duel.played(duel.mods["A"].emit("damage_taken", {"hp": 90}))
    duel.kills("A", 1)
    engine_rig.until(lambda _: "spawn_pop" in sent_kinds(duel))
    duel.mods["B"].emit("player_death", {})
    state = duel.finish()

    (start,) = duel.records("match_start")
    gone = [record["data"]["atom"] for record in duel.records("atom_withdrawn")]
    rebuilt = narrow_table(start["data"]["preset"], gone)
    (seal,) = duel.records("table_sealed")
    announced = state["capabilities"]["table"]

    # Table ↔ hash, par les quatre chemins qui le disent.
    assert rules_hash(played) == rules_hash(rebuilt)
    assert rules_hash(played) == seal["data"]["rules_hash"]
    assert rules_hash(played) == state["config"]["rules_hash"]
    assert (rules_hash(played) == preset_hash(preset)) == (not failed_sides)
    # Table ↔ annonce : ni règle en plus, ni règle en moins.
    assert announced["rules"] == [rule["id"] for rule in played["rules"]]
    assert announced["atoms"] == played["atoms"]
    assert announced == {"atoms": seal["data"]["atoms"], "rules": seal["data"]["rules"]}
    assert set(announced["rules"]).isdisjoint(state["capabilities"]["disabled_rules"])

    # Effets ↔ table : la règle de la blessure joue si, et seulement si, elle est annoncée.
    fired = {record["data"]["rule"] for record in duel.records("rule_fired")}
    assert fired <= set(announced["rules"])
    assert ("hurt_supply" in fired) == ("hurt_supply" in announced["rules"])
    allowed = {effect["kind"] for rule in played["rules"] for effect in rule["effects"]}
    assert set(sent_kinds(duel)) <= allowed
    assert duel.replays()


def sent_kinds(duel: Duel) -> list[str]:
    """Les effets envoyés aux mods : la sonde de spawn, hors cœur, n'en est pas un."""
    commands = [record["data"]["command"] for record in duel.records("command")]
    return [command["kind"] for command in commands if command["kind"] != "probe_spawn"]


def test_replay_refuses_a_seal_that_is_not_the_replayed_table(engine_rig):
    duel = withdrawn_duel(engine_rig, "duel_rapide")
    duel.at_match(1)
    duel.mods["B"].emit("player_death", {})
    sealed = duel.finish()["config"]["rules_hash"]
    assert duel.replays()

    path = engine_rig.matches / duel.match_id / JOURNAL_NAME
    text = path.read_text(encoding="utf-8")
    assert text.count(sealed) == 1
    path.write_text(text.replace(sealed, "0" * len(sealed)), encoding="utf-8")

    assert not duel.replays()


def test_replay_checks_the_seal_of_a_match_cancelled_during_countdown(engine_rig):
    """Annulé avant le premier tick : la table scellée, réduite ici, se contrôle quand même."""
    lobby = Lobby(engine_rig, "duel_rapide", failed_sides=("B",))
    lobby.join_and_resolve()
    state = engine_rig.wait("countdown", "error")
    assert state["phase"] == "countdown", state["error"]
    match_id = state["match_id"]
    assert lobby.engine.action("cancel")[0]
    engine_rig.wait("idle")

    path = engine_rig.matches / match_id / JOURNAL_NAME
    assert all(record["mt"] is None for record in engine_rig.journal(match_id))
    assert replay_main([str(path)]) == 0

    sealed = reduced_hash("duel_rapide")
    text = path.read_text(encoding="utf-8")
    assert text.count(sealed) == 1
    path.write_text(text.replace(sealed, "0" * len(sealed)), encoding="utf-8")

    assert replay_main([str(path)]) == 1


def test_played_table_that_is_not_the_reduced_preset_is_refused(engine_rig):
    """Recontrôle : une règle jouée hors du preset réduit, ou l'inverse, ne passe pas."""
    lobby = Lobby(engine_rig, "duel_rapide", failed_sides=("B",))
    lobby.join_and_resolve()
    state = engine_rig.wait("countdown", "error")
    assert state["phase"] == "countdown", state["error"]
    match = lobby.engine._match
    assert match._rules_refusal() is None

    match._played_table = match.table
    refusal = match._rules_refusal()

    assert refusal is not None
    assert reduced_hash("duel_rapide") in refusal.message


def test_preset_modified_under_a_withdrawal_is_still_refused(engine_rig, presets):
    lobby = Lobby(engine_rig, "duel_rapide", failed_sides=("B",))
    sealed = preset_hash("duel_rapide")
    path = presets / "duel_rapide.json"
    content = path.read_bytes()
    assert content.count(b'"n": 10') == 1
    path.write_bytes(content.replace(b'"n": 10', b'"n": 3'))

    lobby.join_and_resolve()
    state = engine_rig.wait("error", "countdown")

    assert state["phase"] == "error"
    assert sealed in state["error"]
    assert stopped_for_good(engine_rig)


@pytest.mark.parametrize("lost", ["atom_withdrawn", "table_sealed"])
def test_table_the_journal_cannot_carry_is_not_played(engine_rig, lost):
    """Sans ces lignes, le rejeu rebâtirait une autre table : mieux vaut ne pas jouer."""
    lobby = Lobby(engine_rig, "duel_rapide", failed_sides=("B",))
    journal = lobby.engine._match._journal
    write = journal.write

    def failing(type_, *args, **kwargs):
        if type_ == lost:
            raise OSError("disque plein")
        return write(type_, *args, **kwargs)

    journal.write = failing
    lobby.join_and_resolve()
    state = engine_rig.wait("error", "countdown")

    assert state["phase"] == "error"
    assert "non journalisée" in state["error"]
    assert stopped_for_good(engine_rig)


def test_ui_shows_the_table_the_service_publishes():
    """L'UI lit la table publiée, à toutes les phases où elle a un sens, sans la recalculer."""
    script = (Path(engine_module.__file__).parent.parent / "ui" / "app.js").read_text("utf-8")

    assert "S.capabilities.table" in script
    assert "S.config.rules_hash" in script
    assert script.count("${playedTable()}") == 4


def test_other_endings_prove_no_failure(engine_rig, presets):
    edit_preset(presets, duration_s=CLOCK_MATCH_S)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(CLOCK_MATCH_S)

    assert duel.finish()["result"]["outcome"] == "draw"
    assert not (engine_rig.matches / PROOFS_NAME).exists()


def test_no_command_to_an_exited_server_during_a_read_backlog(engine_rig, monkeypatch):
    """Tant que la lecture du serveur sorti finit, rien ne part vers lui : son budget reste."""
    monkeypatch.setattr("service.transport.DRAIN_PASSES", 1)
    duel = Duel(engine_rig)
    duel.start_match()
    duel.reach(1)
    match = duel.engine._match
    server = match.pair.servers["A"]
    stop, release = server.stop, threading.Event()

    def held_stop() -> bool:
        release.wait(WAIT_S)
        return stop()

    server.stop = held_stop
    pump = match.pump
    te_s = 1 + duel.step_s
    due_ms = int((L_S + duel.t0_s + te_s) * MS)
    crashed = []

    def exit_behind_a_backlog(now_ms: int) -> str | None:
        """Dans une passe qui exécute un tick : le kill de B y vise un serveur déjà sorti."""
        if now_ms >= due_ms and not crashed:
            crashed.append(now_ms)
            duel.mods["A"].write_raw(OVER_POLL_LINE * 2)
            crash(duel, "A")
            engine_rig.until(lambda _: server.exit_code is not None)
            duel.mods["B"].emit("zombie_kill", KILL)
        return pump(now_ms)

    match.pump = exit_behind_a_backlog
    duel.at_match(te_s)
    engine_rig.until(lambda s: s["servers"]["A"] == "restarting")
    duel.at_match(te_s + duel.step_s)
    engine_rig.until(lambda s: s["score"]["B"] == 1)
    duel.at_match(te_s + 2 * duel.step_s)
    duel.reach(te_s + 3 * duel.step_s)

    assert sent(duel, "A") == []
    assert server_states(duel, "A") == ["restarting"]
    release.set()
    engine_rig.until(lambda s: s["servers"]["A"] == "up")
    duel.at_match(te_s + 4 * duel.step_s)
    assert len(wait_sent(duel, "A", 1)) == 1
    assert duel.records("lost_on_restart") == []


def refuse_launch(duel: Duel, server) -> None:
    def start() -> None:
        raise OSError("plus de mémoire")

    server.start = start


def exit_during_launch(duel: Duel, server) -> None:
    launch = server.start

    def start() -> None:
        launch()
        crash(duel, "A")

    server.start = start


@pytest.mark.parametrize(
    "failure, cause",
    [
        (refuse_launch, "relance impossible"),
        (exit_during_launch, "sortie inattendue pendant la relance"),
    ],
)
def test_failed_relaunch_invalidates(engine_rig, failure, cause):
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    failure(duel, duel.engine._match.pair.servers["A"])

    crash(duel, "A")
    engine_rig.until(lambda s: s["servers"]["A"] == "error")
    duel.at_match(2)

    state = duel.finish()
    assert state["result"]["outcome"] == "invalidated"
    assert cause in state["result"]["reason"]
    assert duel.replays()


def cancelled(duel: Duel) -> dict:
    assert duel.engine.action("cancel")[0]
    state = duel.rig.wait("idle", "error")
    assert state["phase"] == "idle", state["error"]
    return state


def timer_over(duel: Duel) -> dict:
    duel.at_match(duel.state()["config"]["duration_s"])
    return duel.finish()


@pytest.mark.parametrize("ending", [cancelled, timer_over])
def test_no_relaunch_after_the_end(engine_rig, ending):
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(1)
    launches = len(engine_rig.seen("A"))
    release = crash_and_hold(duel, "A")

    ending(duel)
    release.set()
    for thread in threading.enumerate():
        if thread.name == "duel-relaunch-A":
            thread.join(WAIT_S)

    assert len(engine_rig.seen("A")) == launches
    assert stopped_for_good(engine_rig)


def in_lobby(lobby: Lobby) -> None:
    pass


def in_countdown(lobby: Lobby) -> None:
    lobby.join_and_resolve()
    state = lobby.rig.wait("countdown", "error")
    assert state["phase"] == "countdown", state["error"]


@pytest.mark.parametrize("reach", [in_lobby, in_countdown])
def test_exit_outside_running_stays_an_error(engine_rig, reach):
    lobby = Lobby(engine_rig, PRESET)
    reach(lobby)
    launches = len(engine_rig.seen("A"))

    crash(lobby, "A")

    state = engine_rig.wait("error")
    assert "serveur A : sortie inattendue" in state["error"]
    assert len(engine_rig.seen("A")) == launches
    assert stopped_for_good(engine_rig)


def test_rematch(engine_rig, presets):
    rig = engine_rig
    duel = Duel(rig)
    origin = worlds_state(rig.zomboid)
    duel.start_match()
    first = duel.state()
    host_password = duel.engine.state.config["host_password"]
    first_window = duel.engine._match.window
    assert first["capabilities"]["active_atoms"] is not None

    # Le premier match finit à `boot` 2, sur des mondes joués.
    duel.at_match(1)
    crash_and_hold(duel, "A").set()
    rig.until(lambda s: s["servers"]["A"] == "up")
    assert launch_session(rig, "A")["boot"] == 2
    for side in SIDES:
        (world_dir(rig.zomboid, side) / "map" / "chunk.bin").write_bytes(b"played")
        world_db(rig.zomboid, side).write_bytes(b"played")
    assert worlds_state(rig.zomboid) != origin
    duel.at_match(first["config"]["duration_s"])
    duel.finish()
    launches = len(rig.seen("A"))

    for mod in duel.mods.values():
        mod.restart(1)
        # Le `caps` posé par le double de lancement a pris le `seq` 1.
        mod.seq = 1
    ok, message = duel.engine.action("rematch")
    assert ok, message
    state = rig.wait("lobby", "error")

    assert state["phase"] == "lobby", state["error"]
    assert state["config"]["code"] == first["config"]["code"]
    assert state["config"]["password"] == first["config"]["password"] == PLAYER_PASSWORD
    assert state["config"]["host_password"] == host_password
    assert state["invite"]["code"] == first["invite"]["code"]
    assert state["invite"]["password"] == PLAYER_PASSWORD
    assert state["match_id"] != first["match_id"]
    assert state["score"] == {"A": 0, "B": 0}
    assert state["result"] is None
    assert worlds_state(rig.zomboid) == origin
    for side in SIDES:
        session = launch_session(rig, side)
        assert (session["boot"], session["cmd_floor"]) == (1, 0)
        assert session["match"] == state["match_id"]
        ini = read_ini(rig.zomboid / "Server" / f"duel{side}.ini")
        passwords = {"A": host_password, "B": PLAYER_PASSWORD}
        assert ini["Password"] == passwords[side]
    assert len(rig.seen("A")) == launches + 1

    # Nouveau match : la fenêtre de contrat se rouvre et se referme sur ses propres preuves.
    assert duel.engine._match.window is not first_window
    assert state["capabilities"].get("active_atoms") is None
    duel.match_id = state["match_id"]
    duel.start_match(lobby_s=duel.t0_s + duel.te_s)
    assert duel.state()["capabilities"]["active_atoms"] is not None
    duel.at_match(1)
    duel.kills("A", 1)
    # Le journal précède la publication du score : `kills` ne garantit que le premier.
    rig.until(lambda s: s["score"] == {"A": 1, "B": 0})
    duel.at_match(first["config"]["duration_s"])
    state = duel.finish()
    assert state["config"]["code"] == first["config"]["code"]
    assert duel.replays()


# Helpers partagés des commandes et doubles Lua ------------------------------------


@pytest.fixture
def hold_caps(monkeypatch):
    """Anciennes capacités : le moteur doit ignorer leur annonce de tenue."""

    def announce(sides: tuple[str, ...] = SIDES) -> None:
        line = FakeMod.line

        def with_hold(self, kind, data, **envelope):
            if kind == "caps" and self.side in sides:
                data = {**data, "hold": True}
            return line(self, kind, data, **envelope)

        monkeypatch.setattr(FakeMod, "line", with_hold)

    return announce


def in_commands(mod: FakeMod) -> list[dict]:
    return [json.loads(line) for line in mod.in_path.read_bytes().splitlines()]


def wait_command(rig, mod: FakeMod, kind: str) -> dict:
    """Attend la commande `kind` dans `in` et la rend ; le double n'acquitte rien."""
    rig.until(lambda _: any(c["kind"] == kind for c in in_commands(mod)), expected=kind)
    [command] = [c for c in in_commands(mod) if c["kind"] == kind]
    return command


def kinds(mod: FakeMod) -> list[str]:
    return [command["kind"] for command in in_commands(mod)]


# Le vrai `DuelCore.lua`, monde en pause : rien ne tire `OnTick` -----------------------


class WorldTime:
    """`GameTime` réduit à l'heure du jour, que le test avance comme le ferait le jeu."""

    def __init__(self, time: float = 9.0, multiplier: float = 1.0) -> None:
        self.time = time
        self.multiplier = multiplier

    def getTrueMultiplier(self) -> float:
        return self.multiplier

    def setMultiplier(self, multiplier: float) -> None:
        self.multiplier = multiplier

    def getTimeOfDay(self) -> float:
        return self.time

    def setTimeOfDay(self, time: float) -> None:
        self.time = time

    def getWorldAgeHours(self) -> float:
        return self.time


class Needs:
    """`Stats` réduit à `get` et `set`, indexé par le nom de `CharacterStat`."""

    def __init__(self) -> None:
        self.values = dict.fromkeys(("HUNGER", "THIRST", "FATIGUE", "ENDURANCE"), 0.25)

    def get(self, stat: str) -> float:
        return self.values[stat]

    def set(self, stat: str, value: float) -> bool:
        self.values[stat] = value
        return True


class FreezablePlayer(lua_mod.Player):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.blocked = False
        self.shielded = False
        self.invulnerable = False
        self.invisible = False
        self.health = 100.0
        # Ordre des appels du mod : protection et mobilité, pour juger leur enchaînement.
        self.calls: list[tuple[str, bool]] = []
        self.needs = Needs()
        body = lua_mod.Stub(getOverallBodyHealth=lambda: self.health)
        self.getBodyDamage = lambda: body
        self.getZombieKills = lambda: 0

    def bitten(self, damage: float = 10.0) -> None:
        """Un coup de zombie tel que le jeu le règle : rien n'entame un joueur invulnérable.

        `setZombiesDontAttack` n'y entre pas : un coup porté malgré lui (zombie déjà engagé,
        dégât d'environnement) n'est arrêté que par l'invulnérabilité.
        """
        if not self.invulnerable:
            self.health = max(0.0, self.health - damage)

    def setInvulnerable(self, invulnerable: bool) -> None:
        self.calls.append(("setInvulnerable", invulnerable))
        self.invulnerable = invulnerable

    def isInvulnerable(self) -> bool:
        return self.invulnerable

    def setIgnoreMovement(self, blocked: bool) -> None:
        self.calls.append(("setIgnoreMovement", blocked))
        self.blocked = blocked

    def getIgnoreMovement(self) -> bool:
        return self.blocked

    def setZombiesDontAttack(self, shielded: bool) -> None:
        self.shielded = shielded

    def setInvisible(self, invisible: bool) -> None:
        self.calls.append(("setInvisible", invisible))
        self.invisible = invisible

    def isInvisible(self) -> bool:
        return self.invisible

    def attracts_zombies(self) -> bool:
        """Ce que le jeu en fait : un invisible n'est ni vu ni entendu (`addWorldSoundUnlessInvisible`)."""
        return not self.invisible

    def isZombiesDontAttack(self) -> bool:
        return self.shielded

    def getStats(self) -> Needs:
        return self.needs


class PausedServer:
    """Serveur A vide et en pause : seuls `OnServerStarted` et `OnTickEvenPaused` tirent."""

    def __init__(self, time: WorldTime | None = None) -> None:
        self.now = lua_mod.START_MS
        self.hooks = lua_mod.Hooks()
        self.out: list[str] = []
        self.acks: list[str] = []
        self.commands = b""
        self.online: list[Any] = []
        self.time = time or WorldTime()
        self.paused_message: list[bool] = []
        lua_mod.Lua(
            {
                "Events": self.hooks,
                "getCore": lambda: lua_mod.Stub(getGameAndBuildVersion=lambda: "42.21.0"),
                "getFileReader": self._reader,
                "getFileWriter": self._writer,
                "getGameTime": lambda: self.time,
                "getOnlinePlayers": lambda: lua_mod.Online(self.online),
                "getServerName": lambda: "duelA",
                "getTimestampMs": lambda: self.now,
                "instanceof": lambda value, name: isinstance(value, lua_mod.Player),
                "isServer": lambda: True,
                "setShowPausedMessage": self.paused_message.append,
                "CharacterStat": lua_mod.Stub(
                    HUNGER="HUNGER", THIRST="THIRST", FATIGUE="FATIGUE", ENDURANCE="ENDURANCE"
                ),
            }
        ).run(lua_mod.MOD.read_text(encoding="utf-8"))

    def _reader(self, name: str, _create: bool) -> lua_mod.Reader | None:
        if name == "duel_A_in.txt":
            return lua_mod.Reader(self.commands)
        if name == "duel_A_session.txt":
            return lua_mod.Reader(dump_line(lua_mod.SESSION))
        return None

    def _writer(self, name: str, _create: bool, _append: bool) -> lua_mod.Writer:
        sinks = {"duel_A_out.txt": self.out, "duel_A_ack.txt": self.acks}
        return lua_mod.Writer(sinks.get(name, []))

    def fire(self, event: str) -> None:
        self.hooks.get(event).fire()

    def send(self, seq: int, kind: str) -> None:
        command = {"v": 1, "seq": seq, "kind": kind, "origin": {"rule": kind}}
        self.commands += dump_line(command)

    def paused_pass(self) -> None:
        """Une seconde de jeu en pause : la boucle relit `in` à ce rythme."""
        self.now += lua_mod.READ_MS
        self.fire("OnTickEvenPaused")

    def lines(self, kind: str) -> list[dict]:
        catalog = load_effects()
        events = [parse_event(line, catalog) for line in "".join(self.out).splitlines()]
        return [event for event in events if event["kind"] == kind]

    def result(self, seq: int) -> dict:
        [result] = [r["data"] for r in self.lines("cmd_result") if r["data"]["seq"] == seq]
        return result


def test_caps_leave_at_server_start_with_pause_empty(runtime):
    """`PauseEmpty=true` est livré, et `caps` part sans un seul `OnTick` : le contrat aboutit.

    Mutation : retirer l'enregistrement sur `OnServerStarted` laisse `out` vide.
    """
    assert runtime["managed_ini"]["PauseEmpty"] == "true"
    server = PausedServer()
    assert server.lines("caps") == []

    server.fire("OnServerStarted")

    [caps] = server.lines("caps")
    assert caps["src"] == "A"
    assert "hold" not in caps["data"]
    assert caps["data"]["hooks"]["OnTick"] is True
    # Un second démarrage ne réémet rien : la session est ouverte une fois.
    server.fire("OnServerStarted")
    assert len(server.lines("caps")) == 1


def test_paused_ticker_reads_applies_and_acks(runtime):
    """Monde vide en pause : une sonde est traitée et acquittée sans `OnTick`.

    Mutation : retirer l'enregistrement sur `OnTickEvenPaused` : ni `ack` ni `cmd_result`.
    """
    server = PausedServer()
    server.fire("OnServerStarted")
    assert len(server.lines("caps")) == 1

    server.send(1, "probe_spawn")
    server.paused_pass()
    server.paused_pass()  # vidage du résultat, au rythme normal de FLUSH_MS

    assert json.loads(server.acks[-1])["seq"] == 1
    assert server.result(1) == {"seq": 1, "status": "refused", "reason": "no_player"}
    assert server.online == []
    for _ in range(10):
        server.paused_pass()
    assert server.lines("beat")[-1]["data"]["players"] == []
    assert len(server.lines("cmd_result")) == 1  # les relectures ne rejouent pas la sonde


# -- P9F14 : mode arbitre — deux invités, aucun joueur sur la machine qui héberge ----------------

REFEREE_ADDRESS = "192.168.1.20"


@pytest.fixture
def launcher_checked(monkeypatch):
    """Tout `start` de ce test coche le code du lanceur (P9F18) : `Lobby` ne passe que preset et
    mot de passe. À demander par `usefixtures`, pour passer avant le lobby du test."""
    original = engine_module.Engine.action

    def action(self, name, payload=None):
        if name == "start":
            payload = {"launcher_check": True, **(payload or {})}
        return original(self, name, payload)

    monkeypatch.setattr(engine_module.Engine, "action", action)


@pytest.fixture
def referee_lobby(engine_rig, monkeypatch):
    """Un lobby réel lancé en mode arbitre : `Lobby` ne passe que preset et mot de passe."""
    monkeypatch.setattr(engine_module, "local_ip", lambda: REFEREE_ADDRESS)
    original = engine_module.Engine.action

    def action(self, name, payload=None):
        if name == "start":
            payload = {**(payload or {}), "mode": "referee"}
        return original(self, name, payload)

    monkeypatch.setattr(engine_module.Engine, "action", action)
    return Lobby(engine_rig, PRESET)


def _join(launcher: bytes) -> tuple[str, int, str]:
    """Ce que le `.bat` donne à `+connect` et à `+password` (comme `test_share.join_line`)."""
    from test_share import join_line

    return join_line(launcher)


def test_p9f14_open_game_is_refused_in_referee_mode_and_opens_nothing(referee_lobby, engine_rig):
    """Personne ne joue ici : même l'adversaire identifié, aucun client ne part, rien n'est écrit.

    Mutation : retirer `if self._referee(): return False, NO_LOCAL_PLAYER_TEXT` de `_open_game` —
    B identifié, la demande part vers le client de l'hôte (lancé ou introuvable, et journalisé).
    """
    lobby, engine = referee_lobby, referee_lobby.engine
    launched = []
    engine._client_launcher = lambda *args, **kwargs: launched.append(args)
    lobby.mods["B"].beat(players=(PLAYERS["B"],))
    engine_rig.until(lambda s: s["players"]["B"] == PLAYERS["B"])

    assert engine.action("open_game") == (False, "refused, reason: no_local_player")
    assert launched == [] and engine._client is None and not engine._client_starting
    assert not any("client" in line["msg"].lower() for line in lobby.state()["logs"])
    # Par l'API aussi : un refus, sans le moindre secret.
    server = make_server(engine)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, reply = call(
            f"http://127.0.0.1:{server.server_address[1]}/api/action", {"action": "open_game"}
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(WAIT_S)
    assert status == 409 and reply["ok"] is False
    assert reply["message"] == "refused, reason: no_local_player"
    assert launched == []


@pytest.mark.usefixtures("launcher_checked")
def test_p9f14_each_invitation_carries_the_password_of_its_own_side(referee_lobby, engine_rig):
    """L'invitation de A porte `host_password`, celle de B le mot de passe de B, et chaque `.bat`
    ouvre son propre serveur.

    Mutation : `password = config["password"]` pour les deux camps dans `_invite_fields` —
    l'invitation de A porte le mot de passe de B, et son `.bat` se heurte au serveur A.
    """
    lobby, engine = referee_lobby, referee_lobby.engine
    state = lobby.state()
    host_password = state["config"]["host_password"]
    invite = state["invite"]
    side_b = {key: value for key, value in invite.items() if key != "A"}
    assert state["config"]["mode"] == "referee"
    assert invite["side"] == "B" and invite["A"]["side"] == "A"
    assert invite["password"] == PLAYER_PASSWORD
    assert invite["A"]["password"] == host_password != PLAYER_PASSWORD
    assert host_password not in json.dumps(side_b)
    assert PLAYER_PASSWORD not in json.dumps(invite["A"])
    ports = engine_rig.runtime["ports"]
    assert _join(engine.side_launcher("A")) == (REFEREE_ADDRESS, ports["A"]["game"], host_password)
    assert _join(engine.guest_launcher()) == (REFEREE_ADDRESS, ports["B"]["game"], PLAYER_PASSWORD)
    assert engine.side_launcher("B") == engine.guest_launcher()
    # Deux codes de lanceur, deux jetons de partage : un camp ne reçoit jamais l'autre.
    assert state["config"]["launcher_check"] is True
    assert invite["launcher_code"] != invite["A"]["launcher_code"]
    server_dir = engine_rig.zomboid / "Server"
    assert read_ini(server_dir / "duelA.ini")["Password"] == host_password
    assert read_ini(server_dir / "duelB.ini")["Password"] == PLAYER_PASSWORD


def test_p9f14_launcher_route_serves_each_side_and_refuses_the_rest(referee_lobby, engine_rig):
    """`GET /api/invite/launcher?side=A|B` : le `.bat` du camp ; un autre camp, 400.

    Mutation : `_get_launcher` qui ignore `side` — `?side=A` rend le `.bat` de B.
    """
    engine = referee_lobby.engine
    server = make_server(engine)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}/api/invite/launcher"

    def get(url: str) -> tuple[int, bytes]:
        try:
            with urllib.request.urlopen(url) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.read()

    try:
        side_a, side_b, plain, other = (
            get(f"{base}?side=A"), get(f"{base}?side=B"), get(base), get(f"{base}?side=C")
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(WAIT_S)
    assert side_a == (200, engine.side_launcher("A"))
    assert side_b == (200, engine.guest_launcher()) == plain
    assert side_a[1] != side_b[1]
    assert other[0] == 400


def test_p9f14_host_mode_has_one_invitation_and_no_launcher_for_a(engine_rig, monkeypatch):
    """Le défaut, inchangé : une invitation, sans `host_password`, et pas de `.bat` pour A.

    Mutation : `_referee()` toujours vrai — une seconde invitation porte `host_password`.
    """
    monkeypatch.setattr(engine_module, "local_ip", lambda: REFEREE_ADDRESS)
    lobby = Lobby(engine_rig, PRESET)
    state = lobby.state()
    assert state["config"]["mode"] == "host"
    assert "A" not in state["invite"] and "side" not in state["invite"]
    assert state["config"]["host_password"] not in json.dumps(state["invite"])
    with pytest.raises(LauncherRefused):
        lobby.engine.side_launcher("A")
    assert lobby.engine.side_launcher("B") == lobby.engine.guest_launcher()


def test_p9f14_unknown_play_mode_is_refused_before_any_effect(engine_rig):
    engine = engine_rig.build()
    ok, message = engine.action("start", {"preset": PRESET, "mode": "spectator"})
    assert not ok and "host ou referee" in message
    assert engine.snapshot()["phase"] == "idle"


def test_feed_line_names_the_fact_beside_its_text():
    """Mutation : rendre `{}` pour `what` — la page retombe sur `spawn_pop × 10 vers B`."""
    feed = engine_module._feed_line
    command = {"kind": "spawn_pop", "n": 10, "seq": 4}
    sent = {"type": "command", "side": "B", "data": {"command": command}}
    assert feed(sent) == ("spawn_pop × 10 vers B", "B", {"command": "spawn_pop", "to": "B", "n": 10})

    rain = {"type": "command", "side": "A", "data": {"command": {"kind": "weather_rain", "seq": 5}}}
    assert feed(rain) == ("weather_rain vers A", "A", {"command": "weather_rain", "to": "A"})

    kill = {"type": "event", "side": "A", "data": {"kind": "zombie_kill"}}
    assert feed(kill) == ("A : zombie_kill", "A", {"event": "zombie_kill", "by": "A"})

    for silent in ("beat", "caps", "hook_seen"):
        assert feed({"type": "event", "side": "A", "data": {"kind": silent}}) is None


def test_event_without_a_fact_keeps_its_three_keys():
    state = MatchState()
    state.event("le duel commence")
    state.event("A : zombie_kill", "A", {"event": "zombie_kill", "by": "A"})

    assert set(state.events[0]) == {"t", "side", "text"}
    assert state.events[1]["what"] == {"event": "zombie_kill", "by": "A"}
    assert state.to_dict()["start"] == initial_start()


@pytest.mark.parametrize("play_mode", ["host", "referee"])
@pytest.mark.parametrize("check", [False, True])
def test_p8_rematch_refreshes_saved_invitation_authority(engine_rig, monkeypatch, play_mode, check):
    from test_guest_launcher import context_of

    action = engine_module.Engine.action

    def choose_options(self, name, payload=None):
        if name == "start":
            payload = {**(payload or {}), "mode": play_mode, "launcher_check": check}
        return action(self, name, payload)

    monkeypatch.setattr(engine_module.Engine, "action", choose_options)
    engine_rig.runtime["guest_wait_s"] = 0.05
    duel = Duel(engine_rig)
    engine = duel.engine
    sides = SIDES if play_mode == "referee" else ("B",)

    def invitations():
        invite = duel.state()["invite"]
        return {side: (engine.side_launcher(side), invite["A"] if side == "A" else invite)
                for side in sides}

    first = invitations()
    credentials = {key: engine.state.config[key] for key in ("password", "host_password")}
    duel.start_match()
    duel.at_match(duel.state()["config"]["duration_s"])
    duel.finish()
    rematch(duel)
    second = invitations()
    assert {key: engine.state.config[key] for key in credentials} == credentials
    for side in sides:
        old_bytes, old_invite = first[side]
        new_bytes, new_invite = second[side]
        old, new = context_of(old_bytes), context_of(new_bytes)
        assert old["guest_wait_s"] == new["guest_wait_s"] == 0.05
        assert old["lobby_id"] != new["lobby_id"]
        assert old["token"] != new["token"]
        assert old_bytes != new_bytes and launcher_code(old_bytes) != launcher_code(new_bytes)
        if check:
            assert old_invite["launcher_code"] == launcher_code(old_bytes)
            assert new_invite["launcher_code"] == launcher_code(new_bytes)
        else:
            assert "launcher_code" not in old_invite and "launcher_code" not in new_invite
        before = duel.state()["start"]
        for operation in (engine.submit_ready, engine.start_status):
            for identity, token in ((old["lobby_id"], old["token"]),
                                    (new["lobby_id"], old["token"]),
                                    (old["lobby_id"], new["token"])):
                with pytest.raises(engine_module.ActionRefused):
                    operation(side, identity, invitation_token=token, start_contract=2)
        assert duel.state()["start"] == before
        current = engine.start_status(side, new["lobby_id"],
                                      invitation_token=new["token"], start_contract=2)
        assert current["lobby_id"] == new["lobby_id"] and not current["launch_authorized"]


@pytest.mark.parametrize("play_mode", ["host", "referee"])
@pytest.mark.parametrize("guest_wait_s", [None, 0.05, 900, 3600])
def test_p14_shared_start_fixture_uses_current_invitation_authority(
    engine_rig, monkeypatch, play_mode, guest_wait_s,
):
    """Fixture readiness uses the served invitation; only FakeMod supplies presence."""
    if guest_wait_s is None:
        engine_rig.runtime.pop("guest_wait_s", None)
    else:
        engine_rig.runtime["guest_wait_s"] = guest_wait_s
    action = engine_module.Engine.action

    def choose_mode(self, name, payload=None):
        if name == "start":
            payload = {**(payload or {}), "mode": play_mode}
        return action(self, name, payload)

    monkeypatch.setattr(engine_module.Engine, "action", choose_mode)
    duel = Duel(engine_rig)
    engine = duel.engine
    lobby = duel.state()["start"]["lobby_id"]
    remote = SIDES if play_mode == "referee" else ("B",)
    contexts = {
        side: json.loads(base64.b64decode(next(
            line.split(b" ", 1)[1] for line in engine.side_launcher(side).splitlines()
            if line.startswith(b"::PZDUEL-WAIT ")
        ), validate=True))
        for side in remote
    }
    submitted = []
    submit = engine.submit_ready

    def record_submit(side, identity, **kwargs):
        submitted.append((side, identity, kwargs.get("invitation_token")))
        return submit(side, identity, **kwargs)

    monkeypatch.setattr(engine, "submit_ready", record_submit)
    duel.authorize_start()
    assert submitted == [
        (side, lobby, contexts[side]["token"] if side in remote else None)
        for side in SIDES
    ]
    for context in contexts.values():
        assert set(context) == {
            "side", "lobby_id", "token", "ready_url", "status_url", "go_timeout_s",
            "go_poll_s", "go_request_timeout_s", "guest_wait_s",
        }
        assert context["lobby_id"] == lobby
        for key in ("go_timeout_s", "go_poll_s", "go_request_timeout_s"):
            assert context[key] == engine_rig.runtime[key]
        assert context["guest_wait_s"] == (900 if guest_wait_s is None else guest_wait_s)
        assert context["guest_wait_s"] == engine.guest_wait_s
    assert set(engine.go_timing) == {"go_timeout_s", "go_poll_s", "go_request_timeout_s"}
    if guest_wait_s is None:
        assert "guest_wait_s" not in engine_rig.runtime
    start = duel.state()["start"]
    go = start["go"]
    assert go and start["explicit_ready"] == {"A": True, "B": True}
    assert start["connected"] == {"A": False, "B": False}
    assert not start["start_eligible"]
    assert duel.state()["players"] == {"A": None, "B": None}
    assert engine._client is None
    duel.authorize_start()  # Reopening/status reads cannot manufacture a second go.
    assert duel.state()["start"]["go"] == go
    assert len([r for r in duel.records("state") if r["data"].get("start") == "go"]) == 1
    duel.join_and_resolve()
    state = engine_rig.wait("countdown", "error")
    assert state["phase"] == "countdown", state["error"]
    assert state["players"] == PLAYERS
    assert not state["start"]["degraded"]
    assert state["start"]["pending_decision"] is None


# P10: the no-hold server protocol and its live consumer cut over together.


def authorize_no_hold_start(duel, degraded=False):
    """Prepare actual coordinator authority; arrivals still come from mod telemetry."""
    engine = duel.engine
    lobby = duel.state()["start"]["lobby_id"]
    if degraded:
        seq = duel.join("A")
        duel.rig.until(lambda s: s["start"]["pending_decision"] is not None)
        engine.submit_ready("B", lobby)
        approved = engine.continue_start(lobby)
        assert approved["degraded"] and approved["implicit_ready"]["A"]
        duel.mods["A"].cmd_result(seq, "applied", spawned=1)
    else:
        duel.authorize_start()
    statuses = [engine.start_status(side, lobby) for side in SIDES]
    host, guest = statuses
    assert guest["launch_authorized"] and guest["go"]
    assert host["connected"] is degraded
    assert host["launch_authorized"] is (not degraded)
    assert host["go"] == (None if degraded else guest["go"])
    return guest["go"]


@pytest.mark.parametrize("degraded", [False, True], ids=["normal", "approved-bypass"])
@pytest.mark.parametrize("legacy_caps", [False, True], ids=["no-hold-mod", "stale-capability"])
def test_p10_complete_match_without_hold_commands_or_results(
    engine_rig, hold_caps, degraded, legacy_caps,
):
    """Probes, countdown, telemetry, command sequencing and replay require no release.

    Even a stale capability claim cannot switch the engine back onto the removed wire.
    """
    if legacy_caps:
        hold_caps()
    duel = Duel(engine_rig)
    duel.sync_pump()
    assert all(in_commands(mod) == [] for mod in duel.mods.values())
    assert "hold" not in duel.state()["capabilities"]
    authorize_no_hold_start(duel, degraded)
    for side in (("B",) if degraded else SIDES):
        seq = duel.join(side)
        duel.mods[side].cmd_result(seq, "applied", spawned=1)
    state = engine_rig.wait("countdown", "error")
    assert state["phase"] == "countdown", state["error"]
    assert state["start"]["degraded"] is degraded
    assert state["capabilities"]["spawn"] == {"A": "ok", "B": "ok"}
    probes = [wait_command(engine_rig, duel.mods[side], "probe_spawn") for side in SIDES]
    assert [probe["seq"] for probe in probes] == [1, 2]
    for side, probe in zip(SIDES, probes):
        assert kinds(duel.mods[side]) == ["probe_spawn"]
        duel.mods[side].ack(probe["seq"])
    engine_rig.until(lambda _: all(not in_commands(mod) for mod in duel.mods.values()))
    duel.t0_s = engine_rig.runtime["countdown_s"]
    duel.at_match(0)
    state = engine_rig.wait("running", "error")
    assert state["phase"] == "running", state["error"]
    assert duel.engine._match._drift_open()
    duel.at_match(1)
    duel.beat("A", age=10)
    duel.beat("B", age=30)
    duel.kills("A", 1)
    engine_rig.until(lambda _: bool(in_commands(duel.mods["B"])))
    [command] = in_commands(duel.mods["B"])
    assert (command["seq"], command["kind"]) == (3, "spawn_pop")
    duel.mods["B"].ack(3)
    duel.played(duel.mods["B"].cmd_result(3, "applied", spawned=2))
    duel.at_match(duel.state()["config"]["duration_s"])
    state = duel.finish()
    assert state["result"]["winner"] == "A"
    assert state["score"]["A"] == 1
    assert duel.replays()
    commands = [r["data"]["command"] for r in duel.records("command")]
    assert [(c["seq"], c["kind"]) for c in commands] == [
        (1, "probe_spawn"), (2, "probe_spawn"), (3, "spawn_pop"),
    ]
    for kind in ("hold_command", "hold_applied", "hold_leaked"):
        assert duel.records(kind) == []
    assert "hold" not in state["capabilities"]


def test_p10_drift_baseline_opens_at_running(engine_rig, presets):
    edit_preset(presets, day_length=1)
    duel = Duel(engine_rig)
    authorize_no_hold_start(duel)
    first = duel.join("A")
    duel.beat("A", age=3)
    second = duel.join("B")
    duel.beat("B", age=5)
    for side, seq in zip(SIDES, (first, second)):
        duel.mods[side].cmd_result(seq, "applied", spawned=1)
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    # Different ageing before running must never contaminate the new drift baseline.
    duel.beat("A", age=100)
    duel.beat("B", age=5)
    match = duel.engine._match
    assert not match._drift_open()
    assert match._first_age == match._last_age == {}
    duel.t0_s = engine_rig.runtime["countdown_s"]
    duel.at_match(0)
    assert engine_rig.wait("running", "error")["phase"] == "running"
    duel.beat("A", age=100)
    duel.beat("B", age=5)
    assert duel.reach(1)["clock"]["drift_s"] == 0
    duel.beat("A", age=100.02)
    duel.beat("B", age=5.01)
    assert duel.reach(2)["clock"]["drift_s"] == 0.375


def test_p10_live_reader_rejects_obsolete_hold_reports(engine_rig):
    duel = Duel(engine_rig)
    # Removed messages are neither live UI facts nor dedicated journal reports.
    for kind in ("hold_applied", "hold_leaked"):
        duel.mods["A"].emit(kind, {"player": PLAYERS["A"], "calls": [], "moved_tiles": 2})
    duel.read("A")
    duel.sync_pump()
    assert "hold" not in duel.state()["capabilities"]
    assert duel.records("hold_applied") == duel.records("hold_leaked") == []
    assert len(duel.records("bad_line")) == 2


def test_p10_server_executable_source_has_no_hold_operations():
    import re
    import test_lua_attribution as lua_mod

    executable = re.sub(r"--[^\n]*", "", lua_mod.MOD.read_text(encoding="utf-8"))
    forbidden = (
        "hold_time", "release_time", "hold_applied", "hold_leaked", "holdTick",
        "setInvulnerable", "setGodMod", "setZombiesDontAttack", "setInvisible",
        "setIgnoreMovement", "setBlockMovement", "stopMoving", "OnPlayerUpdate",
        "setTimeOfDay", "setMultiplier", "setTimeSpeedMultiplier", "setShowPausedMessage",
        "setHealth", "setOverallBodyHealth", "RestoreToFullHealth", "getStats",
        "getTimeOfDay", "getTrueMultiplier", "CharacterStat", "HOLD_", "heldTime", "heldPlayers", "WORLD_COMMANDS",
    )
    for token in forbidden:
        assert token not in executable, token
    assert not re.search(r'\bhold\s*=|["\']hold["\']', executable)


@pytest.mark.parametrize("ordinary_ticks", [False, True])
def test_p10_waiting_player_has_no_protection_or_time_controls(ordinary_ticks):
    """Instrument the game APIs as well as inspecting source; renaming helpers cannot pass."""
    calls = []

    def touched(name):
        def record(*args):
            calls.append((name, args))
        return record

    player = FreezablePlayer("waiting")
    for name in ("setInvulnerable", "setZombiesDontAttack", "setInvisible",
                 "setIgnoreMovement", "setBlockMovement", "stopMoving", "setGodMod"):
        setattr(player, name, touched(name))
    player.needs.set = touched("needs.set")
    player.getBodyDamage().setOverallBodyHealth = touched("health.set")
    time = WorldTime(multiplier=1.5)
    time.setMultiplier = touched("setMultiplier")
    time.setTimeOfDay = touched("setTimeOfDay")
    server = PausedServer(time=time)
    server.online.append(player)
    server.fire("OnServerStarted")
    for _ in range(12):
        time.time += 0.1
        if ordinary_ticks:
            server.now += 1000
            server.fire("OnTick")
        else:
            server.paused_pass()
    assert calls == []
    assert server.paused_message == []
    assert time.multiplier == 1.5
    assert time.time > 10
    assert server.lines("hold_applied") == server.lines("hold_leaked") == []
    [caps] = server.lines("caps")
    assert "hold" not in caps["data"]
    assert server.lines("beat")[-1]["data"]["players"] == ["waiting"]
    # Damage remains observed, rather than healed or suppressed while waiting.
    player.bitten()
    for _ in range(2):
        server.paused_pass()
    assert player.health == 90
    assert server.lines("damage_taken")[-1]["data"]["player"] == "waiting"
    assert calls == []


@pytest.mark.parametrize("admin", [False, True])
def test_p14_waiting_preserves_admin_flags_and_does_not_restore_live_needs(admin):
    """Retain the old mixed tests' admin and needs guarantees after removing hold."""
    player = FreezablePlayer("waiting")
    player.invulnerable = player.shielded = player.invisible = admin
    time = WorldTime(multiplier=1.5)
    server = PausedServer(time=time)
    server.online.append(player)
    server.fire("OnServerStarted")
    for seq, kind in enumerate(("hold_time", "release_time"), 1):
        server.send(seq, kind)
        player.needs.values.update(HUNGER=0.6, THIRST=0.7, FATIGUE=0.8, ENDURANCE=0.9)
        time.time += 0.5
        server.paused_pass()
        server.fire("OnTick")
        server.paused_pass()
        assert server.result(seq) == {"seq": seq, "status": "failed", "reason": "unknown_kind"}
        assert (player.invulnerable, player.shielded, player.invisible) == (admin, admin, admin)
        assert not player.blocked and player.calls == []
        assert player.needs.values == {"HUNGER": 0.6, "THIRST": 0.7, "FATIGUE": 0.8, "ENDURANCE": 0.9}
        assert time.time == 9 + seq * 0.5 and time.multiplier == 1.5
    player.bitten()
    server.paused_pass()
    assert player.health == (100 if admin else 90)
    assert server.lines("hold_applied") == server.lines("hold_leaked") == []


def test_p10_inactive_release_state_cannot_veto_probes_countdown_or_drift(engine_rig):
    """The old live vetoes must disappear together, even with leftover internal state."""
    duel = Duel(engine_rig)
    authorize_no_hold_start(duel)
    match = duel.engine._match
    match._held_sides = list(SIDES)
    match._pending_release = ["A"]
    match._awaiting_release = {"B"}
    match._released_ms = None
    duel.join_and_resolve()
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    # A historical release timestamp must not open drift during the countdown either.
    match._released_ms = 1
    duel.beat("A", age=100)
    duel.beat("B", age=5)
    assert not match._drift_open()
    assert match._first_age == match._last_age == {}
    match._released_ms = None
    duel.t0_s = engine_rig.runtime["countdown_s"]
    duel.at_match(0)
    state = engine_rig.wait("running", "error")
    assert state["phase"] == "running", state["error"]
    assert match._drift_open()
    assert all(kinds(mod) == ["probe_spawn"] for mod in duel.mods.values())


# P12: RealMatch, with telemetry from the mod and the real coordinator/journal.
def p12_resolve_arrivals(duel, sides=SIDES):
    for side in sides:
        seq = duel.join(side)
        duel.mods[side].cmd_result(seq, "applied", spawned=1)
    duel.sync_pump()


def test_p12_two_manual_arrivals_need_a_host_decision(engine_rig):
    duel = Duel(engine_rig)
    p12_resolve_arrivals(duel)
    assert duel.state()["players"] == PLAYERS
    assert duel.state()["start"]["pending_decision"] is not None
    assert duel.state()["phase"] == "lobby"
    reason = "départ en attente : décision de l'hôte requise"
    assert duel.step("lobby")["detail"] == reason
    duel.sync_pump()
    assert [entry["msg"] for entry in duel.state()["logs"]].count(reason) == 1
    lobby = duel.state()["start"]["lobby_id"]
    for side in SIDES:
        duel.engine.submit_ready(side, lobby)
    duel.sync_pump()
    assert duel.state()["start"]["go"] is None
    assert duel.state()["phase"] == "lobby"
    while duel.state()["start"]["pending_decision"]:
        duel.engine.continue_start(lobby)
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"


@pytest.mark.parametrize("present", [(), ("A",)])
def test_p12_ready_and_processes_cannot_replace_current_presence(engine_rig, present):
    duel = Duel(engine_rig)
    authorize_no_hold_start(duel)
    # The client may already exist; only observed players count.
    duel.engine._client = type("RunningClient", (), {"poll": lambda self: None})()
    p12_resolve_arrivals(duel, present)
    assert duel.state()["servers"] == {"A": "up", "B": "up"}
    assert duel.state()["phase"] == "lobby"
    assert not duel.state()["start"]["start_eligible"]
    assert "countdown" not in duel.phases()
    duel.engine._client = None


@pytest.mark.parametrize("expired_phase", ["readiness", "arrival"])
def test_p12_two_late_arrivals_cannot_clear_a_timeout(engine_rig, expired_phase):
    duel = Duel(engine_rig)
    lobby = duel.state()["start"]["lobby_id"]
    if expired_phase == "arrival":
        go = authorize_no_hold_start(duel)
    else:
        duel.engine.submit_ready("A", lobby)
        go = None
    duel.at(119)
    assert not duel.state()["start"]["deadline_expired"]
    duel.at(120)
    state = duel.state()["start"]
    assert state["deadline_expired"] and not state["timeout_latched"]
    assert state["timeout_missing"] == (["B"] if go is None else list(SIDES))
    if go is None:
        go = duel.engine.submit_ready("B", lobby)["go"]
        assert duel.engine.start_status("A", lobby)["go"] == go
    assert go
    p12_resolve_arrivals(duel)
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    assert duel.state()["start"]["go"] == go
    facts = [r["data"] for r in duel.records("state") if "start" in r["data"]]
    expected = (["ready", "timeout", "ready", "go"] if expired_phase == "readiness"
                else ["ready", "ready", "go", "timeout"])
    assert [r["start"] for r in facts] == expected
    assert not duel.state()["start"]["degraded"]
    assert duel.engine._client is None


@pytest.mark.parametrize("backlog", [False, True])
@pytest.mark.parametrize("disconnect", [False, True])
def test_p12_countdown_boundary_reads_all_telemetry_before_running(
    engine_rig, monkeypatch, backlog, disconnect,
):
    duel = Duel(engine_rig)
    authorize_no_hold_start(duel)
    p12_resolve_arrivals(duel)
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    match = duel.engine._match
    poll = match._poll_out
    end_ms = match._countdown_end_ms
    injected = []
    monkeypatch.setattr("service.transport.DRAIN_PASSES", 1)

    def boundary(now_ms):
        if now_ms >= end_ms and not injected:
            injected.append(True)
            if backlog:
                duel.mods["A"].write_raw(OVER_POLL_LINE * 3)
            duel.mods["A"].emit("zombie_kill", {"player": PLAYERS["A"], **KILL},
                                  t_ms=int(duel.wall() * MS))
            # Include a control line after the atom: refusal must keep mod order too.
            duel.mods["A"].cmd_result(1, "applied", spawned=1)
            if disconnect:
                duel.mods["A"].beat(players=())
        poll(now_ms)

    monkeypatch.setattr(match, "_poll_out", boundary)
    duel.t0_s = engine_rig.runtime["countdown_s"]
    duel.at_match(0)
    duel.read("A")
    duel.sync_pump()
    if disconnect:
        assert duel.state()["phase"] == "countdown"
        assert "running" not in duel.phases()
        entries = [r for r in engine_rig.journal(duel.match_id)
                   if r["data"].get("kind") in ("zombie_kill", "cmd_result")]
        assert [r["data"]["kind"] for r in entries[-2:]] == ["zombie_kill", "cmd_result"]
        duel.mods["A"].beat(players=(PLAYERS["A"],))
        assert engine_rig.wait("running", "error")["phase"] == "running"
    else:
        assert engine_rig.wait("running", "error")["phase"] == "running"
        assert duel.state()["score"]["A"] == 1
        [kill] = [r for r in duel.records("event") if r["data"]["kind"] == "zombie_kill"]
        assert kill["mt"] == 0
        duel.at_match(duel.state()["config"]["duration_s"])
        duel.finish()
        assert duel.replays()


@pytest.mark.parametrize("late_return", [False, True])
def test_p12_disconnection_at_countdown_cannot_wait_past_arrival_deadline(
    engine_rig, monkeypatch, late_return,
):
    duel = Duel(engine_rig)
    go = authorize_no_hold_start(duel)
    lobby = duel.state()["start"]["lobby_id"]
    p12_resolve_arrivals(duel)
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    match = duel.engine._match
    duel.mods["A"].beat(players=())
    duel.read("A")
    duel.at(engine_rig.runtime["countdown_s"])
    assert duel.state()["phase"] == "countdown"
    reason = "départ en attente : présence des deux joueurs requise"
    assert duel.step("lobby")["detail"] == reason
    deadline_s = duel.engine.go_timing["go_timeout_s"]
    duel.at(deadline_s - 1)
    duel.beat("B")
    assert duel.state()["phase"] == "countdown"
    assert [entry["msg"] for entry in duel.state()["logs"]].count(reason) == 1
    if late_return:
        poll = match._poll_out
        returned = []

        def return_at_deadline(now_ms):
            if now_ms >= (L_S + deadline_s) * MS and not returned:
                returned.append(True)
                duel.mods["A"].beat(players=(PLAYERS["A"],))
            poll(now_ms)

        monkeypatch.setattr(match, "_poll_out", return_at_deadline)
    duel.at(deadline_s)
    if late_return:
        assert engine_rig.wait("running", "error")["phase"] == "running"
        monkeypatch.setattr(match, "_poll_out", poll)
    else:
        assert duel.state()["phase"] == "countdown"
        assert match._core is None
        assert "running" not in duel.phases()
    start = duel.state()["start"]
    assert start["lobby_id"] == lobby and start["go"] == go
    assert start["phase"] == "complete"
    assert start["deadline"] is start["remaining_s"] is None
    assert not start["deadline_expired"] and not start["timeout_latched"]
    assert duel.engine._arrival_deadline is None
    assert match._countdown_end_ms is not None
    assert not [r for r in duel.records("state") if r["data"].get("start") == "timeout"]
    if not late_return:
        for side in SIDES:
            with pytest.raises(engine_module.ActionRefused):
                duel.engine.start_status(side, lobby)
            with duel.engine.lock:
                status = duel.engine._side_start_status(side)
                assert not status["launch_authorized"] and status["go"] is None
        with pytest.raises(engine_module.ActionRefused):
            duel.engine.continue_start(lobby)
        duel.mods["A"].beat(players=(PLAYERS["A"],))
        assert engine_rig.wait("running", "error")["phase"] == "running"
    duel.t0_s = deadline_s
    assert duel.phases().count("countdown") == 1
    assert len([r for r in duel.records("state") if r["data"].get("start") == "go"]) == 1
    assert duel.engine._client is None
    duel.at_match(duel.state()["config"]["duration_s"])
    duel.finish()
    assert duel.replays()


@pytest.mark.parametrize("revoked", ["replacement", "invalidation"])
def test_p12_revoked_countdown_authority_fails_without_waiting(engine_rig, revoked):
    duel = Duel(engine_rig)
    authorize_no_hold_start(duel)
    p12_resolve_arrivals(duel)
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    with duel.engine.lock:
        if revoked == "replacement":
            duel.engine._open_start()
        else:
            duel.engine._invalidate_start("revoked")
    duel.at(engine_rig.runtime["countdown_s"])
    state = engine_rig.wait("error")
    assert "autorisation révoquée" in state["error"]
    assert "running" not in duel.phases()
    assert stopped_for_good(engine_rig)


@pytest.mark.parametrize("barrier", ["readiness", "eligibility", "running"])
def test_p12_cancel_delayed_real_transition_never_resumes_start(engine_rig, monkeypatch, barrier):
    duel = Duel(engine_rig)
    engine, match = duel.engine, duel.engine._match
    lobby = duel.state()["start"]["lobby_id"]
    entered, resume = threading.Event(), threading.Event()
    errors = []
    launches = []
    engine._client_launcher = lambda *a, **k: launches.append((a, k))

    def delayed(original):
        def wait(*args, **kwargs):
            entered.set()
            assert resume.wait(WAIT_S)
            return original(*args, **kwargs)
        return wait

    thread = None
    try:
        if barrier == "readiness":
            engine.submit_ready("A", lobby)
            def second():
                entered.set()
                assert resume.wait(WAIT_S)
                try:
                    engine.submit_ready("B", lobby)
                except engine_module.ActionRefused as exc:
                    errors.append(exc)
            thread = threading.Thread(target=second)
            thread.start()
        else:
            authorize_no_hold_start(duel)
            if barrier == "eligibility":
                advance = match._advance
                def after_both(now_ms):
                    if all(match.players.values()):
                        return delayed(advance)(now_ms)
                    return advance(now_ms)
                monkeypatch.setattr(match, "_advance", after_both)
                for side in SIDES:
                    duel.mods[side].beat(players=(PLAYERS[side],))
            else:
                p12_resolve_arrivals(duel)
                assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
                monkeypatch.setattr(match, "_enter_running", delayed(match._enter_running))
                duel.clock.now = L_S + engine_rig.runtime["countdown_s"]
        assert entered.wait(WAIT_S)
        if barrier == "eligibility":
            assert match.players == PLAYERS
        before = len([r for r in duel.records("state") if r["data"].get("start") == "go"])
        assert engine.action("cancel", {})[0]
        resume.set()
        if thread:
            thread.join(WAIT_S)
            assert not thread.is_alive() and errors
        assert engine_rig.wait("idle", "error")["phase"] == "idle"
        assert "running" not in duel.phases()
        assert len([r for r in duel.records("state") if r["data"].get("start") == "go"]) == before
        assert launches == []
        with pytest.raises(engine_module.ActionRefused):
            engine.start_status("A", lobby)
    finally:
        resume.set()
        if thread:
            thread.join(WAIT_S)


def test_p12_arrival_renewals_keep_one_go_and_require_presence(engine_rig):
    duel = Duel(engine_rig)
    go = authorize_no_hold_start(duel)
    lobby = duel.state()["start"]["lobby_id"]
    p12_resolve_arrivals(duel, ("A",))
    deadline = duel.state()["start"]["deadline"]
    for seconds in (120, 240):
        duel.at(seconds - 1)
        duel.beat("A")
        # La lecture du beat précède la publication des présences à l'échéance.
        state = duel.wait_for(lambda s: s["start"]["connected"]["A"])
        assert not state["start"]["timeout_latched"]
        duel.at(seconds)
        assert duel.state()["start"]["timeout_missing"] == ["B"]
        assert duel.state()["start"]["deadline_expired"]
        for _ in range(3):
            status = duel.engine.start_status("B", lobby, start_contract=2)
            assert status["launch_authorized"] and status["go"] == go
            assert status["remaining_s"] == 0 and status["deadline"] == deadline
        assert duel.state()["phase"] == "lobby"
        with pytest.raises(engine_module.ActionRefused):
            duel.engine.continue_start(lobby)
        duel.sync_pump()
        assert duel.state()["phase"] == "lobby"
    p12_resolve_arrivals(duel, ("B",))
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    facts = [r["data"] for r in duel.records("state") if "start" in r["data"]]
    assert [r["start"] for r in facts] == ["ready", "ready", "go", "timeout"]
    assert facts[-1]["phase"] == "arrival" and facts[-1]["missing"] == ["B"]
    assert duel.engine._client is None


@pytest.mark.parametrize("at_running", [False, True])
@pytest.mark.parametrize("prerequisite", ["contract", "probe", "rules"])
def test_p12_revalidates_prerequisites_before_each_transition(
    engine_rig, monkeypatch, at_running, prerequisite,
):
    duel = Duel(engine_rig)
    authorize_no_hold_start(duel)
    match = duel.engine._match
    if at_running:
        p12_resolve_arrivals(duel)
        assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    if prerequisite == "contract":
        monkeypatch.setattr(match, "verify", lambda caps: ["contrat P12 rompu"])
    elif prerequisite == "probe":
        monkeypatch.setattr(match, "_failed_probes",
                            lambda now: engine_module._Refusal("lobby", "sonde P12 refusée"))
    else:
        monkeypatch.setattr(match, "_rules_refusal",
                            lambda: engine_module._Refusal("lobby", "règles P12 modifiées"))
    if at_running:
        duel.at(engine_rig.runtime["countdown_s"])
    elif prerequisite != "probe":
        for side in SIDES:
            duel.mods[side].cmd_result(duel.join(side), "applied", spawned=1)
    assert engine_rig.wait("error")["phase"] == "error"
    assert "running" not in duel.phases()
    if not at_running:
        assert "countdown" not in duel.phases()


@pytest.mark.parametrize("phase", ["countdown", "running"])
def test_p12_transition_fsync_leaves_state_reads_available(engine_rig, monkeypatch, phase):
    duel = Duel(engine_rig)
    authorize_no_hold_start(duel)
    match = duel.engine._match
    if phase == "running":
        p12_resolve_arrivals(duel)
        assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    entered, resume, read = threading.Event(), threading.Event(), threading.Event()
    write = match._journal.write

    def slow(type_, data, side, mt):
        if type_ == "state" and data.get("phase") == phase:
            entered.set()
            assert resume.wait(WAIT_S)
        return write(type_, data, side, mt)

    monkeypatch.setattr(match._journal, "write", slow)
    reader = threading.Thread(target=lambda: (duel.engine.snapshot(), read.set()))
    try:
        if phase == "running":
            duel.clock.now = L_S + engine_rig.runtime["countdown_s"]
        else:
            for side in SIDES:
                duel.mods[side].cmd_result(duel.join(side), "applied", spawned=1)
        assert entered.wait(WAIT_S)
        reader.start()
        assert read.wait(WAIT_S), "transition fsync held Engine.lock"
    finally:
        resume.set()
        if reader.ident is not None:
            reader.join(WAIT_S)
    assert engine_rig.wait(phase, "error")["phase"] == phase


def test_p13_engine_contains_no_hold_formatters_or_controls():
    import ast

    tree = ast.parse(inspect.getsource(engine_module))
    definitions = {node.name for node in ast.walk(tree)
                   if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert not any("hold" in name or "release" in name for name in definitions
                   if name not in {"_release_ports", "_report_release"})
    assert {name for name in vars(engine_module) if name.startswith("HOLD")} == set()
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name) and node.func.id == "held_player"]
    assert calls == []


# P14 replacement inventory and retained assertion witnesses. Each replacement
# names the concrete checks that must survive, including self-mappings. The audit
# checks their AST, independent of formatting; executing the regressions in the
# full suite provides the behavioral evidence. This inventory alone cannot prove
# semantic equivalence with a removed test.
PHASE4_REPLACEMENTS = [
    ("test_share", """
        test_ac38_rematch_keeps_the_launcher_and_changes_the_token
    """, (
        ("test_share::test_ac38_rematch_keeps_the_launcher_and_changes_the_token", r"""
            assert token_of(first) != token_of(second)
            assert join_line(engine.guest_launcher()) == join_line(launcher)
            assert current == engine.guest_launcher() and current != launcher
            assert second["launcher_code"] != first["launcher_code"]
            assert (engine.state.config["password"], engine.state.config["host_password"]) == first_credentials
        """),
    )),
    ("test_setup_flow", """
        test_p9f5_c2_open_game_is_disabled_until_the_guest_is_here
    """, (
        ("test_setup_flow::test_p13_ready_is_enabled_without_a_connected_guest", r"""
            assert '>Ready</button>' in button and "disabled" not in button
        """),
        ("test_phase4::test_p9_local_readiness_orders_without_presence", r"""
            assert start["connected"] == {"A": False, "B": False}
            assert start["go"] is None and not calls
            assert len(calls) == 1
        """),
    )),
    ("test_setup_flow", """
        test_p9f13_one_primary_action_whose_label_follows_the_lobby
    """, (
        ("test_setup_flow::test_p9f13_one_primary_action_whose_label_follows_the_lobby", r"""
            assert f">{label}</button>" in button
            assert ("disabled" in button) is disabled
            assert html.index(button) == html.index("<button")
        """),
    )),
    ("test_match", """
        test_hold_is_sent_to_both_sides_while_a_player_is_missing
        test_release_goes_once_to_both_sides_before_the_probes
        test_held_match_replays_with_commands_after_the_probes
        test_refused_hold_is_announced_and_never_blocks
        test_late_hold_refusal_is_announced
        test_unwritten_release_is_retried_before_the_probes
        test_release_never_written_refuses_the_lobby
        test_mod_without_hold_is_announced_and_keeps_the_early_probe
        test_without_any_hold_the_probe_leaves_at_first_sight
        test_refused_release_is_retried_then_the_match_starts
        test_release_never_confirmed_refuses_the_match_and_names_the_side
    """, (
        ("test_match::test_p10_complete_match_without_hold_commands_or_results", r"""
            assert state["capabilities"]["spawn"] == {"A": "ok", "B": "ok"}
            assert (command["seq"], command["kind"]) == (3, "spawn_pop")
            assert state["result"]["winner"] == "A"
            assert state["score"]["A"] == 1
            assert duel.replays()
        """),
        ("test_match::test_p10_inactive_release_state_cannot_veto_probes_countdown_or_drift", r"""
            assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
            assert match._first_age == match._last_age == {}
            assert match._drift_open()
            assert all(kinds(mod) == ["probe_spawn"] for mod in duel.mods.values())
        """),
        ("test_match::test_probe_sent_once_at_first_connection", r"""
            assert (first, second) == (1, 2)
            assert [record["side"] for record in commands] == ["B", "A"]
            assert spawn_status(records, PROBE_TIMEOUT_S) == {"A": "ok", "B": "ok"}
        """),
        ("test_match::test_spawn_probe_failure_is_signalled", r"""
            assert f"camp {side}" in state["error"]
            assert "addZombiesInOutfit" in state["error"]
            assert state["capabilities"]["spawn"][side] == "ko"
            assert stopped_for_good(engine_rig)
        """),
    )),
    ("test_match", """
        test_drift_starts_at_the_release
    """, (
        ("test_match::test_p10_drift_baseline_opens_at_running", r"""
            assert not match._drift_open()
            assert match._first_age == match._last_age == {}
            assert duel.reach(1)["clock"]["drift_s"] == 0
            assert duel.reach(2)["clock"]["drift_s"] == 0.375
        """),
        ("test_match::test_restart_keeps_the_match_and_the_acquired_drift", r"""
            assert duel.reach(41)["clock"]["drift_s"] == 18.75
            assert state["clock"]["drift_s"] == 18.75
            assert state["clock"]["drift_s"] == 65.625
            assert duel.replays()
        """),
    )),
    ("test_match", """
        test_paused_ticker_reads_applies_and_acks
    """, (
        ("test_match::test_paused_ticker_reads_applies_and_acks", r"""
            assert json.loads(server.acks[-1])["seq"] == 1
            assert server.result(1) == {"seq": 1, "status": "refused", "reason": "no_player"}
            assert server.lines("beat")[-1]["data"]["players"] == []
            assert len(server.lines("cmd_result")) == 1
        """),
        ("test_match::test_caps_leave_at_server_start_with_pause_empty", r"""
            assert runtime["managed_ini"]["PauseEmpty"] == "true"
            assert caps["src"] == "A"
            assert len(server.lines("caps")) == 1
        """),
    )),
    ("test_match", """
        test_hold_freezes_players_and_time_until_release
        test_missing_freeze_api_refuses_the_hold
        test_hold_shields_players_and_freezes_their_needs
        test_missing_shield_api_refuses_the_hold
        test_late_player_that_cannot_be_frozen_drops_the_hold
        test_hold_stops_the_simulation_step_and_release_restores_it
        test_hold_saved_by_a_crashed_server_resumes_at_normal_speed
        test_missing_step_api_refuses_the_hold
        test_missing_clock_api_refuses_the_hold
        test_held_player_loses_no_health_and_released_player_does
        test_missing_invulnerable_api_refuses_the_hold
        test_player_that_cannot_move_again_keeps_its_protection
        test_held_player_is_invisible_before_frozen_and_visible_after_release
        test_missing_invisible_api_refuses_the_hold
    """, (
        ("test_match::test_p10_waiting_player_has_no_protection_or_time_controls", r"""
            assert calls == []
            assert time.multiplier == 1.5
            assert time.time > 10
            assert player.health == 90
            assert server.lines("damage_taken")[-1]["data"]["player"] == "waiting"
        """),
        ("test_match::test_p14_waiting_preserves_admin_flags_and_does_not_restore_live_needs", r"""
            assert (player.invulnerable, player.shielded, player.invisible) == (admin, admin, admin)
            assert player.needs.values == {"HUNGER": 0.6, "THIRST": 0.7, "FATIGUE": 0.8, "ENDURANCE": 0.9}
            assert time.time == 9 + seq * 0.5 and time.multiplier == 1.5
            assert player.health == (100 if admin else 90)
        """),
        ("test_match::test_p10_server_executable_source_has_no_hold_operations", r"""
            assert token not in executable, token
            assert not re.search(r'\bhold\s*=|["\']hold["\']', executable)
        """),
    )),
    ("test_match", """
        test_godmode_admin_stays_invulnerable_after_the_release
        test_already_invisible_admin_stays_invisible_after_the_release
        test_release_with_nothing_held_is_applied
    """, (
        ("test_phase3_p9f21::test_p10_obsolete_world_commands_cannot_change_player_or_admin_flags", r"""
            assert (player.invulnerable, player.invisible, player.blocked) == (invulnerable, invisible, blocked)
            assert player.calls == []
            assert json.loads(server.acks[-1])["seq"] == 2
        """),
        ("test_match::test_p14_waiting_preserves_admin_flags_and_does_not_restore_live_needs", r"""
            assert (player.invulnerable, player.shielded, player.invisible) == (admin, admin, admin)
            assert player.needs.values == {"HUNGER": 0.6, "THIRST": 0.7, "FATIGUE": 0.8, "ENDURANCE": 0.9}
            assert time.time == 9 + seq * 0.5 and time.multiplier == 1.5
            assert player.health == (100 if admin else 90)
        """),
    )),
    ("test_match", """
        test_player_joining_after_the_hold_is_held_at_the_next_tick
        test_player_joining_during_the_hold_is_invisible_at_the_next_tick
        test_late_player_missing_api_is_announced_once_with_its_call
    """, (
        ("test_phase3_p9f21::test_p10_late_and_returning_players_receive_no_setters_or_hold_reports", r"""
            assert first.calls == returned.calls == []
            assert server.lines("beat")[-1]["data"]["players"] == ["late"]
            assert server.lines("hold_applied") == []
        """),
    )),
    ("test_match", """
        test_late_refusal_names_the_call_and_the_lobby_stops_claiming_a_hold
    """, (
        ("test_match::test_p10_live_reader_rejects_obsolete_hold_reports", r"""
            assert duel.records("hold_applied") == duel.records("hold_leaked") == []
            assert len(duel.records("bad_line")) == 2
        """),
        ("test_phase3_p9f21::test_lobby_renders_waiting_start_and_escaped_user_content", r"""
            assert "&lt;élève &amp; &quot;ami&quot;&gt;" in html
            assert "&lt;échec&gt;&amp;" in html and "<échec>" not in html
            assert "Once a player connects, their world runs and can injure them before countdown." in html
            assert claim not in html.lower()
        """),
    )),
    ("test_match", """
        test_countdown_never_ends_in_running_with_a_side_still_held
    """, (
        ("test_match::test_p12_countdown_boundary_reads_all_telemetry_before_running", r"""
            assert "running" not in duel.phases()
            assert [r["data"]["kind"] for r in entries[-2:]] == ["zombie_kill", "cmd_result"]
            assert duel.state()["score"]["A"] == 1
            assert duel.replays()
        """),
        ("test_match::test_p12_revalidates_prerequisites_before_each_transition", r"""
            assert engine_rig.wait("error")["phase"] == "error"
            assert "running" not in duel.phases()
            assert "countdown" not in duel.phases()
        """),
    )),
    ("test_phase3_p9f21", """
        test_player_joining_during_the_hold_gets_the_four_calls_in_order_at_the_next_pass
        test_state_already_set_is_not_set_again_but_a_lost_one_is
        test_player_back_under_a_new_object_gets_the_whole_sequence_again
        test_hold_applied_is_emitted_once_per_player_and_per_hold_with_the_exact_list
        test_missing_call_is_named_once_and_the_report_carries_the_calls_made_before_it
        test_first_call_missing_reports_an_empty_list
    """, (
        ("test_phase3_p9f21::test_p10_late_and_returning_players_receive_no_setters_or_hold_reports", r"""
            assert first.calls == returned.calls == []
            assert server.lines("beat")[-1]["data"]["players"] == ["late"]
            assert server.lines("hold_applied") == []
        """),
        ("test_match::test_p10_server_executable_source_has_no_hold_operations", r"""
            assert token not in executable, token
            assert not re.search(r'\bhold\s*=|["\']hold["\']', executable)
        """),
    )),
    ("test_phase3_p9f21", """
        test_release_undoes_every_call_and_a_player_who_left_blocks_nothing
        test_release_still_refuses_for_an_online_player_who_cannot_be_freed
    """, (
        ("test_phase3_p9f21::test_p10_obsolete_world_commands_cannot_change_player_or_admin_flags", r"""
            assert (player.invulnerable, player.invisible, player.blocked) == (invulnerable, invisible, blocked)
            assert player.calls == []
            assert json.loads(server.acks[-1])["seq"] == 2
        """),
        ("test_match::test_p10_complete_match_without_hold_commands_or_results", r"""
            assert state["capabilities"]["spawn"] == {"A": "ok", "B": "ok"}
            assert (command["seq"], command["kind"]) == (3, "spawn_pop")
            assert state["result"]["winner"] == "A"
            assert state["score"]["A"] == 1
            assert duel.replays()
        """),
    )),
    ("test_phase3_p9f21", """
        test_service_publishes_and_journals_the_players_held
    """, (
        ("test_match::test_p10_live_reader_rejects_obsolete_hold_reports", r"""
            assert duel.records("hold_applied") == duel.records("hold_leaked") == []
            assert len(duel.records("bad_line")) == 2
        """),
        ("test_phase3_p9f21::test_start_view_distinguishes_explicit_implicit_and_connected_sides", r"""
            assert "A — élève: explicit readiness: not ready; approved implicit readiness: yes; connected: yes" in html
            assert "B: explicit readiness: ready; approved implicit readiness: no; connected: no" in html
            assert "Remaining: 37.25 s (service)" in html
        """),
    )),
    ("test_phase3_p9f21", """
        test_held_player_sentence_gives_the_count_and_the_first_missing_call
        test_lobby_shows_the_sentence_of_each_held_player
    """, (
        ("test_phase3_p9f21::test_start_view_distinguishes_explicit_implicit_and_connected_sides", r"""
            assert "A — élève: explicit readiness: not ready; approved implicit readiness: yes; connected: yes" in html
            assert "B: explicit readiness: ready; approved implicit readiness: no; connected: no" in html
            assert "Remaining: 37.25 s (service)" in html
        """),
        ("test_phase3_p9f21::test_lobby_renders_waiting_start_and_escaped_user_content", r"""
            assert "&lt;élève &amp; &quot;ami&quot;&gt;" in html
            assert "&lt;échec&gt;&amp;" in html and "<échec>" not in html
            assert "Once a player connects, their world runs and can injure them before countdown." in html
            assert claim not in html.lower()
        """),
    )),
    ("test_phase3_p9f21", """
        test_p9f23_held_players_notice_survives_a_windows_locale
    """, (
        ("test_phase3_p9f21::test_p9f23_waiting_start_notice_survives_a_windows_locale", r"""
            monkeypatch.setattr(subprocess, "_text_encoding", lambda: "cp1252")
            test_start_view_distinguishes_explicit_implicit_and_connected_sides()
            test_lobby_renders_waiting_start_and_escaped_user_content()
        """),
    )),
    ("test_phase3_p9f26", """
        test_hold_calls_name_set_ignore_movement_and_never_set_block_movement
        test_ignore_movement_is_read_back_and_its_failure_is_named
        test_client_is_told_held_while_the_hold_lasts_and_free_at_release
        test_release_keeps_protection_until_the_client_is_told_free
        test_client_ignores_movement_on_hold_and_gives_it_back_on_release
    """, (
        ("test_phase3_p9f26::test_legacy_hold_messages_never_touch_movement_or_install_callbacks", r"""
            assert pad.calls == [] and not pad.ignoring
            assert client.hooks.get("OnPlayerUpdate").handlers == []
        """),
        ("test_phase3_p9f26::test_p10_waiting_and_moving_player_never_receives_a_hold_relay", r"""
            assert player.calls == []
            assert server.relayed == []
            assert (who, module, command) == (player, "duelcore", "announce")
            assert server.results() == [{"seq": 1, "status": "applied", "announce": True}]
        """),
    )),
    ("test_phase3_p9f26", """
        test_moved_tiles_is_measured_from_the_anchor_and_reported_when_it_leaks
        test_moved_tiles_is_measured_from_the_exact_anchor_not_the_rounded_one
        test_service_journals_hold_leaked_past_a_quarter_tile_and_shows_it_in_the_lobby
        test_hold_leaked_waits_for_an_active_hold
    """, (
        ("test_phase3_p9f26::test_p10_waiting_and_moving_player_never_receives_a_hold_relay", r"""
            assert player.calls == []
            assert server.relayed == []
            assert (who, module, command) == (player, "duelcore", "announce")
            assert server.results() == [{"seq": 1, "status": "applied", "announce": True}]
        """),
        ("test_match::test_p10_live_reader_rejects_obsolete_hold_reports", r"""
            assert duel.records("hold_applied") == duel.records("hold_leaked") == []
            assert len(duel.records("bad_line")) == 2
        """),
    )),
    ("test_phase3_p9f26", """
        test_lobby_sentence_says_the_measured_move_only_when_it_is_not_zero
        test_the_hold_call_list_is_defined_once_and_the_lobby_sentence_agrees
    """, (
        ("test_phase3_p9f26::test_lobby_readiness_uses_service_presence_independently_of_player_names", r"""
            assert "A — harumate: explicit readiness: not ready; approved implicit readiness: no; connected: no" in html
            assert "déplacement" not in html and "tenu :" not in html
        """),
        ("test_phase3_p9f26::test_obsolete_hold_formatters_and_shared_constant_are_removed", r"""
            assert not hasattr(module, "held_player")
            assert not hasattr(module, "HOLD_CALLS")
            assert "function heldPlayersNotice" not in script
        """),
    )),
    ("test_phase3_p9f26", """
        test_client_lets_go_by_itself_after_thirty_seconds_without_news
    """, (
        ("test_phase3_p9f26::test_legacy_hold_has_no_stale_timer_or_delayed_release", r"""
            assert client.player.calls == [] and not client.player.ignoring
            assert client.hooks.get("OnPlayerUpdate").handlers == []
        """),
    )),
    ("test_phase3_p9f26", """
        test_client_without_the_movement_api_breaks_nothing
    """, (
        ("test_phase3_p9f26::test_client_without_movement_apis_still_announces_after_legacy_hold", r"""
            assert screen.calls == []
            assert screen.shown == [(screen.player, "Waiting for your opponent.", "[br/]", 200, 200, 200)]
            assert screen.replies == [(screen.player, "duelcore", "announce_result", {"seq": 17, "shown": True})]
        """),
    )),
    ("test_phase3_p9f22", """
        test_announcement_seq_is_apart_from_the_command_seq
    """, (
        ("test_phase3_p9f22::test_announcement_seq_is_apart_from_the_command_seq", r"""
            assert json.loads(server.acks[-1])["seq"] == 0
            assert server.result(1)["status"] == "applied"
            assert "announce" not in server.result(1)
            assert [args["seq"] for args in announced] == [50, 51]
            assert json.loads(server.acks[-1])["seq"] == 51
        """),
    )),
    ("test_guest_launcher", """
        test_p9f18_check_gives_back_the_launcher_of_before
    """, (
        ("test_guest_launcher::test_p9f18_check_gives_back_the_launcher_of_before", r"""
            assert launcher_code(launcher) == hashlib.sha256(launcher).hexdigest()[:16]
            assert context_of(launcher) == INVITATION
            assert gate < script.index(b"$stage = $null")
        """),
        ("test_guest_launcher::test_p8_wrong_optional_code_precedes_installation_readiness_and_launch", r"""
            assert done.returncode == 1
            assert not service.ready and service.calls == [] and launches(args) == []
            assert mod_fingerprint(mod) == before and stages_of(tmp_path) == []
        """),
    )),
]


def assert_retained_witnesses(tree, target, witnesses):
    _, name = target.split("::")
    matches = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name]
    assert len(matches) == 1, target
    expected = ast.parse(inspect.cleandoc(witnesses)).body
    assert expected, target
    actual = {ast.dump(node) for node in ast.walk(matches[0])}
    for statement in expected:
        assert isinstance(statement, (ast.Assert, ast.Expr)), target
        assert ast.dump(statement) in actual, f"{target}: missing retained check: {ast.unparse(statement)}"


def test_p14_every_allowlisted_change_retains_its_assertion_witnesses():
    root = Path(__file__).resolve().parent.parent
    spec = (root / "docs/campaigns/phase4/spec.md").read_text(encoding="utf-8")
    allowlist = set(re.findall(r"^- `(tests/[^`]+)`", spec.split("## Test failure allowlist", 1)[1], re.M))
    mapped = {}
    for module, old_names, replacements in PHASE4_REPLACEMENTS:
        assert replacements
        for name in old_names.split():
            nodeid = f"tests/{module}.py::{name}"
            assert nodeid not in mapped, nodeid
            mapped[nodeid] = replacements
    assert set(mapped) == allowlist
    # AST includes Windows-only regressions even on Linux; collection alone does not.
    for target, witnesses in {entry for targets in mapped.values() for entry in targets}:
        module, _ = target.split("::")
        tree = ast.parse((root / "tests" / f"{module}.py").read_text(encoding="utf-8"))
        assert_retained_witnesses(tree, target, witnesses)


@pytest.mark.parametrize("mutation", ["unrelated-test", "self-mapping-without-ack-check"])
def test_p14_retained_witnesses_reject_missing_guarantees(mutation):
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    old_name = ("test_drift_starts_at_the_release" if mutation == "unrelated-test"
                else "test_paused_ticker_reads_applies_and_acks")
    [(target, witnesses)] = [
        replacements[0] for _, names, replacements in PHASE4_REPLACEMENTS
        if old_name in names.split()
    ]
    if mutation == "unrelated-test":
        # An existing drift test still cannot witness the pre-running baseline.
        target = "test_match::test_restart_keeps_the_match_and_the_acquired_drift"
    else:
        # Keeping the name and the other assertions cannot hide a lost ack check.
        function = next(node for node in tree.body
                        if isinstance(node, ast.FunctionDef) and node.name == target.split("::")[1])
        ack_check = ast.parse('assert json.loads(server.acks[-1])["seq"] == 1').body[0]
        function.body = [node for node in function.body if ast.dump(node) != ast.dump(ack_check)]
    with pytest.raises(AssertionError, match="missing retained check"):
        assert_retained_witnesses(tree, target, witnesses)


def test_p14_caller_inventory_is_migrated():
    """Audit all test callers, including negative tests and forwarding wrappers."""
    tests = Path(__file__).resolve().parent
    missing_context, forwarded = [], []
    functions = {}
    for path in sorted(tests.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions[path.name] = {
            node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert not {alias.name for alias in node.names} & {"held_player", "HOLD_CALLS"}, path
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
            function = parents.get(call)
            while function is not None and not isinstance(function, ast.FunctionDef):
                function = parents.get(function)
            if function is None or not isinstance(call.func, ast.Name):
                continue
            assert call.func.id != "held_player", (path.name, function.name)
            if call.func.id != "build_launcher":
                continue
            caller = (path.name, function.name)
            if any(keyword.arg is None for keyword in call.keywords):
                forwarded.append(caller)
            elif not any(keyword.arg == "invitation" for keyword in call.keywords):
                missing_context.append(caller)
    assert missing_context == [("test_guest_launcher.py", "test_p7_context_is_required")]
    assert forwarded == [("test_share.py", "unique_generation")]
    spec = (tests.parent / "docs/campaigns/phase4/spec.md").read_text(encoding="utf-8")
    replaced = {
        f"tests/{module}.py::{name}"
        for module, names, _ in PHASE4_REPLACEMENTS for name in names.split()
    }
    inventory = re.findall(r"^\| (tests/\S+\.py) \| (.*?) \|", spec, re.M)
    assert inventory
    for path, entry in inventory:
        for name in re.findall(r"`([^`]+)`", entry.split(" → ", 1)[0]):
            assert name in functions[Path(path).name] or f"{path}::{name}" in replaced, (path, name)


def test_silent_player_must_return_before_late_start(engine_rig):
    duel = Duel(engine_rig, "duel_rapide")
    duel.authorize_start()
    duel.mods["A"].cmd_result(duel.join("A"), "applied", spawned=1)
    duel.sync_pump()
    duel.at(150)
    duel.mods["B"].cmd_result(duel.join("B"), "applied", spawned=1)
    duel.sync_pump()
    assert duel.state()["phase"] == "lobby"
    assert duel.state()["start"]["connected"] == {"A": False, "B": True}
    duel.beat("A")
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    duel.at(155)
    assert duel.state()["phase"] == "running"
    assert duel.state()["players"] == PLAYERS


def test_identified_death_before_first_beat_decides_match(engine_rig):
    duel = Duel(engine_rig)
    duel.authorize_start()
    duel.mods["A"].emit("player_death", {"player": PLAYERS["A"]})
    duel.sync_pump()
    assert not duel.records("early_death")
    duel.t0_s = engine_rig.runtime["countdown_s"]
    duel.join_and_resolve()
    assert engine_rig.wait("countdown", "error")["phase"] == "countdown"
    duel.at_match(0)
    assert duel.finish()["result"]["winner"] == "B"
    assert len(duel.records("early_death")) == 1
    assert duel.replays()


def test_kill_after_observed_death_does_not_change_score(engine_rig):
    duel = Duel(engine_rig)
    duel.start_match()
    duel.at_match(2)
    duel.mods["A"].emit("player_death", {})
    duel.sync_pump()
    duel.at_match(2.5)
    duel.mods["B"].emit("zombie_kill", KILL)
    duel.sync_pump()
    duel.at_match(3)
    assert duel.finish()["result"]["outcome"] == "death"
    assert duel.match_end()["data"]["score"] == {"A": 0, "B": 0}
    assert duel.replays()
