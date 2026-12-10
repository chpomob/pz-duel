"""Séparation mock / réel : le mock s'annonce simulé, le réel ne retombe jamais sur le mock."""

from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
from doubles.fake_server import compile_windows_client, plan_windows_client, write_script
from doubles.waiting import WAIT_S, wait_until
from test_phase4 import CoordinatorMatch, initial_start, start_records
from test_preflight import free_ports, make_install, zomboid_home  # noqa: F401
from test_snapshots import engine_rig  # noqa: F401

from service import engine as engine_module
from service import main as main_module
from service.api import make_server
from service.engine import ACTIONS, IDLE_QUIT_PHASES, Engine, load_presets
from service.platforms import WINDOWS, current
from service.preflight import MOD_SRC, detect_pz, install_mod
from service.rules import TableError
from service.servers import ServerProcess
from service.state import PHASE_LABELS

SIMULATED = "simulé"
CHECK_STEPS = ("preflight", "serverA", "serverB", "contract")
STATE_KEYS = {
    "version",
    "phase",
    "phase_label",
    "mode",
    "config",
    "steps",
    "servers",
    "players",
    "invite",
    "clock",
    "score",
    "threats_per_min",
    "events",
    "error",
    "logs",
}
NEW_STATE_KEYS = {"match_id", "capabilities", "result", "ports_opening", "idle_quit", "build", "start"}
PRESET_KEYS = {"id", "label", "tagline", "summary", "duration_s", "day_length"}
JSON_HEADERS = {"Content-Type": "application/json"}


class FastClock:
    """Avance d'une seconde à chaque lecture : les latences du mock passent en un instant."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 1
        return self.now


class FakeClient:
    """Processus du client tel que l'engine le suit : vivant jusqu'à `exit`."""

    def __init__(self) -> None:
        self.code: int | None = None

    def poll(self) -> int | None:
        return self.code

    def exit(self) -> None:
        self.code = 0


class Launcher:
    """Faux lanceur du client : il note l'appel, et échoue sur `failure`."""

    def __init__(self, failure: str | None = None) -> None:
        self.failure = failure
        self.calls: list[tuple[Path, list[str]]] = []
        self.client = FakeClient()

    def __call__(self, script, args, *, cwd) -> FakeClient:
        self.calls.append((script, list(args)))
        if self.failure is not None:
            raise engine_module.ClientLaunchError(self.failure)
        return self.client


def forbidden_factory(*args, **kwargs):
    raise AssertionError("aucun serveur ne doit être construit ici")


def wait_phase(engine: Engine, *phases: str) -> dict:
    """Attend une phase ; les scénarios mock utilisent l'action hôte protégée."""
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        state = engine.snapshot()
        if state["phase"] in phases:
            return state
        if ("over" in phases and not engine.real and state["phase"] == "lobby"
                and state["config"].get("mode") != "referee"
                and not state["start"]["explicit_ready"]["A"]):
            assert engine.action("ready")[0]
        time.sleep(0.01)
    raise AssertionError(f"phase {phases} non atteinte : {engine.snapshot()['phase']}")


def settle(engine: Engine) -> dict:
    """Attend la fin du fil du moteur, qui s'arrête seul en réel."""
    if engine._thread is not None:
        engine._thread.join(WAIT_S)
        assert not engine._thread.is_alive()
    return engine.snapshot()


def interrupt(engine: Engine) -> dict:
    """Interrompt le parcours mock, qui sinon attend l'adversaire ou la fin du match."""
    engine._stop.set()
    return settle(engine)


def step(state: dict, step_id: str) -> dict:
    return next(item for item in state["steps"] if item["id"] == step_id)


def state_text(state: dict) -> str:
    return json.dumps(state, ensure_ascii=False).lower()


def real_engine(zomboid_home: Path, runtime: dict, **kwargs) -> Engine:
    kwargs.setdefault("pz_dir", zomboid_home / "absent")
    kwargs.setdefault("server_factory", forbidden_factory)
    return Engine("real", zomboid_dir=zomboid_home, runtime=runtime, **kwargs)


def test_mock_never_claims_real(runtime):
    engine = Engine("mock", runtime=runtime, clock=FastClock())
    assert SIMULATED in engine.snapshot()["logs"][0]["msg"]

    assert engine.action("start", {"preset": "demo"})[0]
    try:
        state = wait_phase(engine, "lobby")
        assert state["mode"] == "mock"
        assert state["players"] == {"A": None, "B": None}
        assert state["start"]["go"] is None
        assert engine.action("ready")[0]

        for step_id in CHECK_STEPS:
            assert SIMULATED in step(state, step_id)["detail"]
        preflight = step(state, "preflight")["detail"]
        assert "Go" not in preflight
        assert not re.search(r"\d", preflight)

        ports = [str(port) for side in runtime["ports"].values() for port in side.values()]
        for line in [item["detail"] for item in state["steps"]] + [
            entry["msg"] for entry in state["logs"]
        ]:
            assert not any(port in line for port in ports)

        assert state["invite"]["port"] == runtime["ports"]["A"]["game"]
        assert engine.action("simulate_join")[0]
        assert wait_phase(engine, "over")["mode"] == "mock"
    finally:
        interrupt(engine)


def test_real_never_falls_back(zomboid_home, runtime):
    engine = real_engine(zomboid_home, runtime)
    assert not any(SIMULATED in entry["msg"] for entry in engine.snapshot()["logs"])

    assert engine.action("start", {"preset": "demo"})[0]
    assert engine.snapshot()["mode"] == "real"
    assert engine.action("simulate_join")[0] is False
    state = settle(engine)

    assert state["mode"] == "real"
    assert state["phase"] == "error"
    assert "PZ absent" in state["error"]
    assert step(state, "preflight")["state"] == "error"
    assert step(state, "serverA")["state"] == "pending"
    assert state["servers"] == {"A": "down", "B": "down"}
    assert state["score"] == {"A": 0, "B": 0}
    assert state["invite"] == {}
    assert SIMULATED not in state_text(state)
    assert engine.action("simulate_join")[0] is False


def test_real_launches_after_successful_preflight(zomboid_home, tmp_path, runtime):
    """Le script vide sort aussitôt : l'échec vient du lancement, plus d'un arrêt transitoire."""
    runtime["ports"] = free_ports(runtime)
    runtime["min_free_ram_mb"] = 0
    install_mod(MOD_SRC, zomboid_home)
    engine = real_engine(
        zomboid_home,
        runtime,
        pz_dir=make_install(tmp_path / "pz"),
        matches_dir=tmp_path / "matches",
        server_factory=ServerProcess,
    )

    assert engine.action("start", {"preset": "demo"})[0]
    state = settle(engine)

    assert state["phase"] == "error"
    assert "passe de création en échec" in state["error"]
    preflight = step(state, "preflight")
    assert preflight["state"] == "ok"
    assert "RAM disponible" in preflight["detail"]
    assert step(state, "serverA")["state"] == "error"
    assert SIMULATED not in state_text(state)


def test_pz_dir_option_reaches_the_real_engine(tmp_path, monkeypatch):
    install = make_install(tmp_path / "pz")
    built: dict = {}

    class Built(Exception):
        pass

    def spy(*args, **kwargs):
        built.update(kwargs)
        raise Built

    monkeypatch.setattr(main_module, "Engine", spy)
    monkeypatch.setattr(sys, "argv", ["main", "--mode", "real", "--pz-dir", str(install)])

    with pytest.raises(Built):
        main_module.main()

    # Le vrai service branche aussi les annonces en jeu (voir `tests/test_announce.py`).
    assert built == {
        "mode": "real",
        "pz_dir": str(install),
        "announcer_factory": main_module.rcon_announcer,
    }


@pytest.mark.parametrize(
    "field, value",
    [
        ("password", "abc\nRCONPassword=x"),
        ("password", "abc\rdef"),
        ("password", "=abc"),
        ("password", 1234),
        ("pseudo", "hote\nMods=x"),
        ("pseudo", "=hote"),
    ],
)
def test_real_refuses_ini_injection(zomboid_home, runtime, field, value):
    engine = real_engine(zomboid_home, runtime)

    ok, message = engine.action("start", {"preset": "demo", field: value})

    assert ok is False
    assert "refusé" in message
    assert str(value) not in message
    assert engine._thread is None
    assert engine.snapshot()["phase"] == "idle"


@pytest.mark.parametrize(
    "field, value",
    [
        ("day_length", 8),
        ("day_length", 0),
        ("day_length", -1),
        ("day_length", "abc"),
        ("day_length", "1"),
        ("day_length", 1.5),
        ("day_length", True),
        ("day_length", [1]),
        ("day_length", float("inf")),
        ("duration_s", "abc"),
        ("duration_s", 0),
        ("duration_s", 29),
        ("duration_s", 3601),
        ("duration_s", 10**400),
        ("duration_s", 120.5),
        ("duration_s", True),
        ("duration_s", float("nan")),
        ("duration_s", {"s": 1}),
        ("pseudo", 5),
        ("pseudo", ["hôte"]),
        ("password", 5),
        ("preset", ["demo"]),
        ("preset", 5),
    ],
)
@pytest.mark.parametrize("mode", ["mock", "real"])
def test_bad_start_payload_is_refused_before_any_effect(
    mode, field, value, zomboid_home, runtime
):
    engine = Engine(
        mode, zomboid_dir=zomboid_home, runtime=runtime, server_factory=forbidden_factory
    )
    before = engine.snapshot()

    ok, message = engine.action("start", {"preset": "demo", field: value})

    assert not ok and message
    assert engine._thread is None
    assert engine.snapshot() == before


@pytest.mark.parametrize("duration_s", [30, 3600])
def test_duration_bounds_are_accepted(duration_s, runtime):
    engine = Engine("mock", runtime=runtime)
    ok, message = engine.action("start", {"preset": "demo", "duration_s": duration_s})
    assert ok, message
    assert engine.snapshot()["config"]["duration_s"] == duration_s
    interrupt(engine)


@pytest.mark.parametrize("name", [[], {}, 5, None])
def test_action_name_of_a_wrong_type_is_refused(name, runtime):
    ok, message = Engine("mock", runtime=runtime).action(name)
    assert not ok and "action inconnue" in message


def test_second_start_is_refused_at_once(zomboid_home, runtime):
    # Le préflight réel échoue vite avec une fabrique interdite : le fil peut passer en
    # `error` avant le second appel, où un `start` est légitime. On tient le préflight ouvert
    # pour éprouver la garde elle-même, sans course.
    holding = threading.Event()

    def waiting_factory(*args, **kwargs):
        holding.wait(WAIT_S)
        raise RuntimeError("lancement interdit dans ce test")

    engine = real_engine(zomboid_home, runtime, server_factory=waiting_factory)
    try:
        assert engine.action("start", {"preset": "demo"})[0]
        assert engine.action("start", {"preset": "demo"})[0] is False
    finally:
        holding.set()
    settle(engine)


def test_unknown_preset_refused(zomboid_home, runtime):
    engine = real_engine(zomboid_home, runtime)

    ok, message = engine.action("start", {"preset": "inconnu"})

    assert ok is False
    assert message == "preset inconnu : inconnu"
    assert engine._thread is None
    assert engine.snapshot()["phase"] == "idle"
    assert engine.snapshot()["config"] == {}

    # En mock, le comportement reste celui d'avant : le premier preset.
    mock = Engine("mock", runtime=runtime, clock=FastClock())
    assert mock.action("start", {"preset": "inconnu"})[0]
    assert mock.snapshot()["config"]["preset"] == mock.presets()[0]["id"]
    interrupt(mock)


def test_invalid_preset_discarded_and_reported(tmp_path, monkeypatch, runtime):
    source = Path(engine_module.PRESETS_DIR)
    shutil.copy(source / "demo.json", tmp_path / "demo.json")
    (tmp_path / "casse.json").write_text("{", encoding="utf-8")
    (tmp_path / "liste.json").write_text("[]", encoding="utf-8")
    raw = json.loads((source / "duel_rapide.json").read_text(encoding="utf-8"))
    raw["surplus"] = 1
    (tmp_path / "duel_rapide.json").write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(engine_module, "PRESETS_DIR", str(tmp_path))

    engine = Engine("mock", runtime=runtime)

    assert [preset["id"] for preset in engine.presets()] == ["demo"]
    errors = [e["msg"] for e in engine.snapshot()["logs"] if e["level"] == "error"]
    assert len(errors) == 3
    for name in ("casse.json", "liste.json", "duel_rapide.json"):
        assert any(name in message for message in errors)


def test_shipped_presets_all_load(runtime):
    reported: list[str] = []

    presets = load_presets(runtime, report=reported.append)

    assert reported == []
    assert {preset["id"] for preset in presets} == {
        "demo",
        "duel_rapide",
        "hardcore",
        "pression",
    }


def test_no_valid_preset_is_a_refusal(tmp_path, monkeypatch, runtime):
    monkeypatch.setattr(engine_module, "PRESETS_DIR", str(tmp_path))
    engine = Engine("mock", runtime=runtime)

    assert engine.action("start") == (False, "aucun preset valide")


def client_install(root: Path) -> tuple[Path, Path]:
    """Rend le dossier à passer en `pz_dir` et le client de l'hôte, à l'endroit du jeu."""
    host = current()
    game = root / "ProjectZomboid" / host.game_subdir
    game.mkdir(parents=True, exist_ok=True)
    write_script(game / host.server_script, "", "")
    client = host.client_file(game)
    if host.posix_modes:
        write_script(client, "", "")
    else:
        client.write_bytes(b"MZ")
    return client.parent, client


HOST_CONFIG = {"host_password": "marqueur-hote", "host_address": "127.0.0.1:17261"}


def client_lobby(rig, monkeypatch, launcher=None) -> tuple[Engine, Path, dict]:
    """Vrai moteur mené au lobby sur le double de serveur, le client de l'hôte installé.

    Rend le moteur, le client et `config` tel que le lobby le publie (adresse et mot de passe
    tirés par le moteur). `launcher` remplace le lanceur du client, et lui seul : les serveurs
    partent par leur propre chemin. Personne n'est encore connecté.
    """
    engine = rig.build()
    if launcher is not None:
        engine._client_launcher = launcher
        engine._managed_client_dispatch = False
    host = current()
    client = host.client_file(rig.pz_dir)
    client.parent.mkdir(parents=True, exist_ok=True)
    if host.posix_modes:
        write_script(client, "", "")
    else:
        client.write_bytes(b"MZ")
    rig.start()
    state = rig.wait("lobby", "error")
    assert state["phase"] == "lobby", state["error"]
    return engine, client, state["config"]


def client_engine(rig, monkeypatch, launcher) -> tuple[Engine, Path, dict]:
    """B prêt mais déconnecté : l'action hôte pourra donner le go commun."""
    lobby = client_lobby(rig, monkeypatch, launcher)
    engine = lobby[0]
    engine.submit_ready("B", engine.state.start.lobby_id)
    return lobby


def test_open_game_needs_a_prepared_duel(zomboid_home, tmp_path, runtime):
    pz_dir, _ = client_install(tmp_path)
    launcher = Launcher()
    engine = real_engine(zomboid_home, runtime, pz_dir=pz_dir, client_launcher=launcher)

    assert engine.action("open_game")[0] is False
    assert launcher.calls == []


def test_open_game_is_direct_and_leaves_steam_mode(engine_rig, monkeypatch):
    """Les serveurs tournent en `zomboid.steam=0` : un client en mode Steam n'y entrerait pas."""
    launcher = Launcher()
    engine, script, config = client_engine(engine_rig, monkeypatch, launcher)
    address, password = config["host_address"], config["host_password"]

    ok, message = engine.action("open_game")

    assert ok is True
    assert "vérifiez en jeu la connexion" in message, "le lancement ne prouve pas la connexion"
    assert [(Path(called).resolve(), args) for called, args in launcher.calls] == [
        (script.resolve(), ["-nosteam", "+connect", address, "+password", password])
    ]
    assert not any(password in entry["msg"] for entry in engine.snapshot()["logs"])


class PopenSpy:
    """Tient lieu de `subprocess.Popen` : note les options, et le client « reste ouvert »."""

    def __init__(self, refused: int = 0) -> None:
        self.refused = refused
        self.options: list[dict] = []

    def __call__(self, command, **options) -> PopenSpy:
        self.options.append(options)
        if len(self.options) <= self.refused:
            raise PermissionError(13, "Access is denied")
        return self

    def wait(self, timeout=None) -> int:
        raise subprocess.TimeoutExpired("client", timeout)

    def poll(self) -> None:
        return None


def test_open_game_runs_the_client_in_the_detected_game_folder(engine_rig, tmp_path, monkeypatch):
    """A1 : sans `cwd`, le client hérite du dossier du service, celui du téléchargement.

    C'est le dossier détecté, celui des serveurs, et non le parent du client : sous Linux,
    ce parent est un cran au-dessus.
    """
    engine, _, _ = client_engine(engine_rig, monkeypatch, None)
    service_folder = tmp_path / "downloads"
    service_folder.mkdir()
    monkeypatch.chdir(service_folder)
    # Après le lobby : les serveurs déjà lancés, seul le client passe par l'espion.
    spy = PopenSpy()
    monkeypatch.setattr(subprocess, "Popen", spy)

    assert engine.action("open_game")[0] is True

    (options,) = spy.options
    assert options["cwd"] == detect_pz(engine_rig.pz_dir, os.environ, Path.home()).path


def test_every_launch_attempt_keeps_the_game_folder(tmp_path, monkeypatch):
    """Un Job qui refuse la sortie provoque un second essai : il doit garder le dossier."""
    spy = PopenSpy(refused=1)
    monkeypatch.setattr(subprocess, "Popen", spy)

    engine_module.launch_client(tmp_path / WINDOWS.client_program, [], WINDOWS, cwd=tmp_path)

    assert [options["cwd"] for options in spy.options] == [tmp_path, tmp_path]


def test_open_game_without_the_client_fails_explicitly(engine_rig, monkeypatch):
    """Binaire absent : aucun lancement, ni de relais qui se dirait réussi sans rien constater."""
    launcher = Launcher()
    engine, script, config = client_engine(engine_rig, monkeypatch, launcher)
    script.unlink()

    ok, message = engine.action("open_game")

    assert ok is False
    assert launcher.calls == []
    assert f"client PZ introuvable ({current().client_program} absent)" in message
    assert f"à la main avec -nosteam, puis rejoignez {config['host_address']}" in message
    assert config["host_password"] not in message
    assert engine.snapshot()["logs"][-1]["level"] == "warn"


def test_open_game_reports_a_refused_launch(engine_rig, monkeypatch):
    launcher = Launcher("options refusées")
    engine, _, _ = client_engine(engine_rig, monkeypatch, launcher)

    ok, message = engine.action("open_game")

    assert ok is False
    assert len(launcher.calls) == 1
    assert message.startswith("options refusées : lancez PZ à la main")


def test_open_game_keeps_the_engine_free_while_launching(engine_rig, monkeypatch):
    """Le lanceur attend le démarrage : ni `/api/state` ni le match n'attendent avec lui."""
    free: list[bool] = []

    def probe():
        acquired = engine.lock.acquire(timeout=WAIT_S)
        free.append(acquired)
        if acquired:
            engine.lock.release()

    def launcher(script, args, *, cwd):
        other = threading.Thread(target=probe)
        other.start()
        other.join()
        return FakeClient()

    engine, _, _ = client_engine(engine_rig, monkeypatch, launcher)

    assert engine.action("open_game")[0] is True
    assert free == [True]


@pytest.mark.parametrize(
    "phase", sorted(set(PHASE_LABELS) - {"lobby"}), ids=lambda phase: phase
)
def test_open_game_is_refused_outside_the_lobby(zomboid_home, tmp_path, runtime, phase):
    """`config` survit à la fin du duel : sans garde, le client viserait un serveur arrêté.

    Moteur sans fil, phase posée : aucune entrée ne mène sûrement à chaque phase (P9F30,
    `limites-connues`). Aucun invité n'est posé : le refus de phase le précède.
    """
    pz_dir, _ = client_install(tmp_path)
    launcher = Launcher()
    engine = real_engine(zomboid_home, runtime, pz_dir=pz_dir, client_launcher=launcher)
    engine.state.config = dict(HOST_CONFIG)
    engine.state.phase = phase

    ok, message = engine.action("open_game")

    assert ok is False
    assert message == f"impossible d'ouvrir le jeu en phase {phase} : il s'ouvre au lobby"
    assert launcher.calls == []


def test_open_game_readies_host_with_zero_guests(engine_rig, monkeypatch):
    launcher = Launcher()
    engine, _, _ = client_lobby(engine_rig, monkeypatch, launcher)
    assert engine.action("open_game")[0]
    start = engine.snapshot()["start"]
    assert start["explicit_ready"] == {"A": True, "B": False}
    assert start["go"] is None
    assert launcher.calls == []
    assert engine.action("ready")[0]
    engine.submit_ready("B", start["lobby_id"])
    wait_until(lambda: len(launcher.calls) == 1, what="local launch after common go")
    assert engine.snapshot()["players"] == {"A": None, "B": None}
    assert not engine.snapshot()["start"]["start_eligible"]


def test_open_game_readiness_and_go_in_mock_too(runtime):
    engine = Engine("mock", runtime=runtime, clock=FastClock())
    engine.state.phase = "lobby"
    with engine.lock:
        engine._open_start()
    assert engine.action("open_game")[0]
    assert engine.snapshot()["start"]["explicit_ready"] == {"A": True, "B": False}
    assert engine._mock_launched == set()
    assert engine.action("simulate_join")[0]
    assert engine.snapshot()["start"]["go"]
    assert engine._mock_launched == {"A", "B"}
    assert not engine.action("open_game")[0]
    assert len([x for x in engine.state.logs if "après go (simulé)" in x["msg"]]) == 2


def test_world_waits_while_nobody_plays_it(runtime):
    """C2 : le monde de chaque camp s'arrête sans joueur. Mutation : `PauseEmpty` à `false`."""
    assert runtime["managed_ini"]["PauseEmpty"] == "true"


def test_open_game_is_refused_outside_the_lobby_in_mock_too(runtime):
    engine = Engine("mock", runtime=runtime, clock=FastClock())

    assert engine.action("open_game")[0] is False


def test_second_open_game_is_refused_while_the_first_is_starting(engine_rig, monkeypatch):
    """Deux appels rapprochés : le premier regarde encore le démarrage, hors du verrou."""
    starting, release = threading.Event(), threading.Event()
    calls: list[list[str]] = []

    def launcher(script, args, *, cwd):
        calls.append(list(args))
        starting.set()
        release.wait(WAIT_S)
        return FakeClient()

    engine, _, config = client_engine(engine_rig, monkeypatch, launcher)
    first: list[tuple[bool, str]] = []
    thread = threading.Thread(target=lambda: first.append(engine.action("open_game")))
    thread.start()
    assert starting.wait(WAIT_S)

    ok, message = engine.action("open_game")
    release.set()
    thread.join(WAIT_S)

    assert ok is False
    address = config["host_address"]
    assert message == f"client PZ déjà lancé : rejoignez {address} depuis celui-ci"
    assert first[0][0] is True
    assert len(calls) == 1


def test_open_game_waits_for_the_client_to_exit_before_relaunching(engine_rig, monkeypatch):
    """Identifiant historique : P9 interdit aussi un second lancement après la sortie."""
    launcher = Launcher()
    engine, _, _ = client_engine(engine_rig, monkeypatch, launcher)

    assert engine.action("open_game")[0] is True
    assert engine.action("open_game")[0] is False
    assert len(launcher.calls) == 1

    launcher.client.exit()

    assert engine.action("open_game")[0] is False
    assert len(launcher.calls) == 1


def test_failed_open_game_leaves_the_next_attempt_free(engine_rig, monkeypatch):
    """Identifiant historique : l'échec garde le go et demande une reprise manuelle."""
    launcher = Launcher("options refusées")
    engine, _, _ = client_engine(engine_rig, monkeypatch, launcher)

    assert engine.action("open_game")[0] is False
    launcher.failure = None

    assert engine.action("open_game")[0] is False
    assert len(launcher.calls) == 1


@pytest.fixture(scope="session")
def compiled_client(tmp_path_factory):
    """Le double de `ProjectZomboid64.exe`, un vrai PE. Rien à compiler hors de Windows."""
    if sys.platform != "win32":
        return None
    return compile_windows_client(tmp_path_factory.mktemp("client") / "client.exe")


def write_client(compiled, path: Path, sh_body: str, args_file: Path, **plan) -> Path:
    """Rend un client lançable : ce script sous POSIX, le PE compilé sous Windows."""
    if compiled is None:
        return write_script(path, sh_body, "")
    plan_windows_client(compiled, args_file, **plan)
    return compiled


def test_default_client_launcher_accepts_a_client_that_stays_up(
    tmp_path, monkeypatch, compiled_client
):
    monkeypatch.setattr(engine_module, "CLIENT_START_GRACE_S", 0.05)
    marker = tmp_path / "args"
    script = write_client(
        compiled_client,
        tmp_path / "pz.sh",
        f'echo "$@" > {marker}\nexec sleep 1',
        marker,
        stay_ms=1000,
    )

    process = engine_module.launch_client(script, ["-nosteam", "+connect"], cwd=tmp_path)
    assert process.poll() is None, "l'engine suit ce processus pour refuser un second client"
    deadline = time.monotonic() + WAIT_S
    while not (marker.exists() and marker.read_text(encoding="utf-8")):
        assert time.monotonic() < deadline
    assert marker.read_text(encoding="utf-8") == "-nosteam +connect\n"


@pytest.mark.parametrize("code", [0, 3], ids=["exit-0-du-vrai-script", "refus"])
def test_default_client_launcher_refuses_an_early_exit(
    tmp_path, monkeypatch, code, compiled_client
):
    """`projectzomboid.sh` finit par `exit 0` même quand le client n'a pas tenu."""
    monkeypatch.setattr(engine_module, "CLIENT_START_GRACE_S", WAIT_S)
    script = write_client(
        compiled_client, tmp_path / "pz.sh", f"exit {code}", tmp_path / "args", code=code
    )

    stopped = f"{re.escape(script.name)} s'est arrêté aussitôt \\(code {code}\\)"
    with pytest.raises(engine_module.ClientLaunchError, match=stopped):
        engine_module.launch_client(script, ["+password", "marqueur-hote"], cwd=tmp_path)


def test_default_client_launcher_names_a_missing_binary(tmp_path):
    with pytest.raises(engine_module.ClientLaunchError, match="pz.sh ne démarre pas") as caught:
        engine_module.launch_client(
            tmp_path / "pz.sh", ["+password", "marqueur-hote"], cwd=tmp_path
        )

    assert "marqueur-hote" not in str(caught.value)


def test_default_passwords_are_distinct_and_unrelated_to_the_code(zomboid_home, runtime):
    engine = real_engine(zomboid_home, runtime)

    assert engine.action("start", {"preset": "demo"})[0]
    settle(engine)
    config = engine.state.config

    assert config["password"] != config["host_password"]
    assert config["code"] not in (config["password"], config["host_password"])
    assert min(len(config["password"]), len(config["host_password"])) >= 16


def call(url: str, data: dict | None = None) -> tuple[int, dict]:
    body = None if data is None else json.dumps(data).encode("utf-8")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, body, JSON_HEADERS)) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, json.load(exc)


@pytest.mark.parametrize("mode", ["mock", "real"])
def test_api_backward_compatible(mode, zomboid_home, runtime):
    if mode == "real":
        engine = real_engine(zomboid_home, runtime, client_launcher=Launcher())
    else:
        engine = Engine(mode, runtime=runtime, clock=FastClock())
    server = make_server(engine)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}/api"
    try:
        status, state = call(f"{base}/state")
        assert status == 200
        assert len(STATE_KEYS) == 15
        assert set(state) == STATE_KEYS | NEW_STATE_KEYS
        assert state["mode"] == mode
        assert state["match_id"] is None
        assert state["capabilities"] == {}
        assert state["result"] is None
        assert state["start"] == initial_start()

        _, presets = call(f"{base}/presets")
        assert presets["presets"]
        assert all(PRESET_KEYS <= set(preset) for preset in presets["presets"])

        assert {"start", "cancel", "rematch", "simulate_join", "open_game", "ready", "continue_start"} <= ACTIONS
        for action in ("start", "simulate_join", "ready", "continue_start", "open_game", "cancel", "rematch"):
            status, reply = call(f"{base}/action", {"action": action, "preset": "demo"})
            assert status in (200, 409)
            assert isinstance(reply["ok"], bool)
            assert reply["message"]
            assert not reply["message"].startswith("action inconnue")
            assert STATE_KEYS <= set(reply["state"])
            assert reply["state"]["mode"] == mode
            if action == "start":
                assert reply["ok"] is True
                if mode == "real":
                    settle(engine)

        status, reply = call(f"{base}/action", {"action": "autre"})
        assert status == 409
        assert reply["message"] == "action inconnue: autre"
    finally:
        interrupt(engine)
        server.shutdown()
        server.server_close()
        thread.join(WAIT_S)


# Arrêt sur inactivité (P9F4) ------------------------------------------------------------------

IDLE_S = 120


class ManualClock:
    """Horloge monotone que le test avance lui-même : aucun test ne dort."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def idle_engine(runtime: dict, idle_quit_s: float = IDLE_S) -> tuple[Engine, ManualClock]:
    clock = ManualClock()
    runtime["idle_quit_s"] = idle_quit_s
    return Engine("mock", runtime=runtime, monotonic=clock), clock


def test_shipped_idle_quit_is_120_s(runtime):
    assert runtime["idle_quit_s"] == IDLE_S
    assert Engine("mock", runtime=runtime).snapshot()["idle_quit"]["after_s"] == IDLE_S


@pytest.mark.parametrize("value", [0, 0.5, 1, IDLE_S, 3600.0])
def test_idle_quit_accepts_zero_or_a_finite_positive_number(value, runtime):
    engine, _ = idle_engine(runtime, value)
    assert engine.snapshot()["idle_quit"]["after_s"] == value


@pytest.mark.parametrize(
    "value",
    [-1, -0.001, float("inf"), float("-inf"), float("nan"), 10**400, True, "120", None, [120]],
    ids=["-1", "-0.001", "inf", "-inf", "nan", "huge", "bool", "text", "null", "list"],
)
def test_idle_quit_refuses_negative_and_non_finite_values(value, runtime):
    """Mutation : retirer le refus du négatif dans `idle_quit_seconds` fait passer `-1`."""
    runtime["idle_quit_s"] = value
    with pytest.raises(TableError, match="idle_quit_s"):
        Engine("mock", runtime=runtime)


def test_idle_quit_fires_exactly_at_idle_quit_s_without_a_beat(runtime):
    """Mutation : `left <= 0` changé en `left < 0` ne tire pas à 120 s pile."""
    engine, clock = idle_engine(runtime)
    clock.now += IDLE_S - 0.001
    assert not engine.idle_due()
    clock.now += 0.001
    assert engine.idle_due()


def test_a_heartbeat_restarts_the_whole_delay(runtime):
    """Mutation : `heartbeat` qui ne note plus l'instant laisse tirer à 120 s du démarrage."""
    engine, clock = idle_engine(runtime)
    clock.now += IDLE_S - 1
    engine.heartbeat()
    clock.now += IDLE_S - 1
    assert not engine.idle_due()
    clock.now += 1
    assert engine.idle_due()


def test_idle_quit_zero_never_fires(runtime):
    """Mutation : sans le cas `idle_quit_s == 0`, le délai nul tire dès le premier tour."""
    engine, clock = idle_engine(runtime, 0)
    clock.now += 10**9
    assert not engine.idle_due()
    assert engine.snapshot()["idle_quit"]["armed"] is False


@pytest.mark.parametrize("phase", list(PHASE_LABELS))
def test_idle_quit_only_fires_when_nothing_is_under_way(runtime, phase):
    """P9F5 (C4) : l'arrêt ne tire qu'en `idle`, `over` ou `error`, chaque phase vérifiée.

    Le premier duel réel a été coupé en `preflight`, sans onglet ouvert. Mutation : remettre la
    condition large (`phase in ("countdown", "running")` protège, le reste tire) fait tirer
    en `preflight`, `starting`, `contract`, `lobby` et `stopping`.
    """
    assert IDLE_QUIT_PHASES == ("idle", "over", "error")
    engine, clock = idle_engine(runtime)
    engine.state.phase = phase
    clock.now += 10 * IDLE_S
    armed = phase in ("idle", "over", "error")
    assert engine.idle_due() is armed
    assert engine.snapshot()["idle_quit"]["armed"] is armed
    assert engine.claim_idle_stop() is armed
    assert engine._closing is armed


def test_a_whole_launch_without_a_tab_is_never_stopped(runtime):
    """De `preflight` à la fin du `lobby`, des heures sans battement ne coupent rien ; l'échec
    du lancement rend ensuite le délai entier, pas un arrêt immédiat.

    Mutation : ne pas renouveler le battement hors d'`IDLE_QUIT_PHASES` fait tirer dès `error`.
    """
    engine, clock = idle_engine(runtime)
    for phase in ("preflight", "starting", "contract", "lobby"):
        engine.state.phase = phase
        clock.now += 3600
        assert not engine.idle_due(), phase
    engine.state.phase = "error"
    clock.now += IDLE_S - 1
    assert not engine.idle_due()
    clock.now += 1
    assert engine.idle_due()


def test_the_delay_restarts_whole_when_the_duel_ends(runtime):
    """L'hôte a regardé le jeu, pas l'onglet : la fin du duel ne coupe pas tout à l'instant.

    Mutation : ne plus renouveler le battement pendant un duel fait tirer dès `over`.
    """
    engine, clock = idle_engine(runtime)
    engine.state.phase = "running"
    clock.now += 30 * 60
    assert not engine.idle_due()
    engine.state.phase = "over"
    clock.now += IDLE_S - 1
    assert not engine.idle_due()
    clock.now += 1
    assert engine.idle_due()


def test_idle_view_says_when_ports_will_be_closed(runtime):
    """Mutation : `ports_open` figé à faux, l'UI ne dirait plus que les ports seront refermés."""
    engine, _ = idle_engine(runtime)
    assert engine.snapshot()["idle_quit"] == {"after_s": IDLE_S, "armed": True, "ports_open": False}
    engine._ports_pending = [(17271, "UDP")]
    assert engine.snapshot()["idle_quit"]["ports_open"] is True


def test_only_api_state_is_a_heartbeat(runtime):
    """Mutation : le battement déplacé en tête de `do_GET`, ou retiré de `/api/state`."""
    engine, clock = idle_engine(runtime)
    server = make_server(engine)
    server.on_watch = engine.heartbeat
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        clock.now += IDLE_S
        for path in ("/", "/app.js", "/api/presets", "/api/setup"):
            with urllib.request.urlopen(base + path, timeout=WAIT_S) as reply:
                reply.read()
        call(f"{base}/api/action", {"action": "cancel"})
        assert engine.idle_due()
        status, state = call(f"{base}/api/state")
        assert status == 200 and state["idle_quit"]["armed"] is True
        assert not engine.idle_due()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(WAIT_S)


class IdleSpy:
    def __init__(self, answers: list[bool]) -> None:
        self.answers = answers
        self.asked = 0

    def claim_idle_stop(self) -> bool:
        self.asked += 1
        return self.answers.pop(0)


def test_claiming_the_idle_stop_commits_it_under_the_lock(runtime):
    """Revue A1 : le constat et l'engagement ne font qu'un. Engagé, plus rien ne démarre.

    Mutation : un `claim_idle_stop` qui ne pose ni `_closing` ni `_stop` laisse `start` passer.
    """
    engine, clock = idle_engine(runtime)
    assert engine.claim_idle_stop() is False
    assert not engine._stop.is_set() and not engine._closing
    clock.now += IDLE_S
    assert engine.claim_idle_stop() is True
    assert engine._stop.is_set() and engine._closing
    assert engine.action("start", {"preset": "demo"})[0] is False


def test_a_beat_before_the_claim_holds_it(runtime):
    """Un battement pris sous le verrou avant le constat compte : rien n'est engagé."""
    engine, clock = idle_engine(runtime)
    clock.now += IDLE_S
    engine.heartbeat()
    assert engine.claim_idle_stop() is False
    assert not engine._stop.is_set() and not engine._closing


def test_claiming_the_idle_stop_is_refused_during_a_duel(runtime):
    engine, clock = idle_engine(runtime)
    for phase in ("countdown", "running"):
        engine.state.phase = phase
        clock.now += 10 * IDLE_S
        assert engine.claim_idle_stop() is False
    assert not engine._stop.is_set() and not engine._closing


def engage_stop(engine: Engine) -> None:
    """Ce que `claim_idle_stop` engageait au lobby avant P9F5, et que `Quit` engage encore."""
    with engine.lock:
        engine._closing = True
        engine._stop.set()


def test_a_stop_engaged_in_the_mock_lobby_never_opens_a_duel(runtime):
    """Mock : un arrêt s'engage juste après que le lobby a vu l'adversaire, avant le décompte.

    Depuis P9F5 l'arrêt sur inactivité ne peut plus s'y engager (`claim_idle_stop` refuse au
    lobby, même des heures sans battement) ; un arrêt demandé, lui, le peut encore. Seul le
    test de `_stop` sous `self.lock` retient alors le décompte. Mutations : le retirer de
    `_phase_lobby` ouvre le décompte d'un service qui s'arrête ; rendre le lobby à l'arrêt
    sur inactivité fait accepter le constat.
    """
    engine, clock = idle_engine(runtime)
    sleep, claimed = engine._sleep, []

    def sleep_then_claim(seconds: float) -> bool:
        slept = sleep(seconds)
        if slept and not claimed and engine.state.players.get("B"):
            clock.now += 10 * IDLE_S
            claimed.append(engine.claim_idle_stop())
            engage_stop(engine)
        return slept

    engine._sleep = sleep_then_claim
    assert engine.action("start", {"preset": "demo"})[0]
    try:
        state = wait_phase(engine, "lobby")
        assert engine.action("ready")[0]
        assert engine.action("simulate_join")[0]
        state = settle(engine)
    finally:
        interrupt(engine)
    assert claimed == [False]
    # Le décompte ne dure qu'un instant avant l'annulation : son entrée se lit au journal.
    assert "décompte" not in [line["msg"] for line in engine.state.logs]
    assert state["phase"] == "idle"


@pytest.mark.parametrize("play_mode", ["host", "referee"])
def test_p4_mock_go_precedes_authorization_launch_and_observed_arrivals(runtime, monkeypatch, play_mode):
    def forbidden(*args, **kwargs):
        pytest.fail("mock opened a real client, listener or network operation")

    engine = Engine("mock", runtime=runtime, clock=FastClock(),
                    client_launcher=forbidden, server_factory=forbidden)
    monkeypatch.setattr(engine_module.socket, "socket", forbidden)
    monkeypatch.setattr(engine_module, "local_ip", forbidden)
    monkeypatch.setattr(engine_module, "ShareServer", forbidden)
    observations = []
    observe = engine._observe_start

    def checked_observation():
        if any(engine.state.players.values()):
            assert engine.state.start.go
            for side, player in engine.state.players.items():
                if player:
                    assert side in engine._go_delivered
                    assert side in engine._mock_launched
        observe()
        if any(engine.state.players.values()):
            observations.append((engine.state.start.to_dict(), set(engine._mock_launched)))

    monkeypatch.setattr(engine, "_observe_start", checked_observation)
    assert engine.action("start", {"preset": "demo", "mode": play_mode})[0]
    try:
        state = wait_phase(engine, "lobby")
        lobby = state["start"]["lobby_id"]
        assert state["players"] == {"A": None, "B": None}
        if play_mode == "host":
            assert engine.action("ready")[0]
        else:
            assert engine.action("simulate_join")[0]
        one = engine.snapshot()["start"]
        assert one["explicit_ready"] == {"A": True, "B": False}
        assert one["go"] is None and one["connected"] == {"A": False, "B": False}
        assert engine.action("simulate_join")[0]
        state = wait_phase(engine, "over")
        assert observations
        # Live authorization and launch evidence precede terminal-state invalidation.
        start, launched = observations[-1]
        assert start["go"]
        assert start["degraded_causes"] == []
        assert start["connected"] == {"A": True, "B": True}
        assert launched == {"A", "B"}
        assert state["start"]["phase"] == "terminated"
        assert state["start"]["go"] is None
        for _ in range(5):
            engine.snapshot()
        launches = [line for line in engine.snapshot()["logs"] if "après go (simulé)" in line["msg"]]
        assert len(launches) == 2
        assert engine._mock_launched == set()
    finally:
        interrupt(engine)


def test_p4_mock_early_arrival_offers_decision_and_cancel_prevents_countdown(runtime, tmp_path):
    engine = Engine("mock", runtime=runtime, clock=FastClock())
    observation = CoordinatorMatch(engine, tmp_path / "observation", SimpleNamespace(now=0))
    assert engine.action("start", {"preset": "demo"})[0]
    try:
        state = wait_phase(engine, "lobby")
        lobby = state["start"]["lobby_id"]
        observation.observe(A="manual (sim)")
        assert engine.action("ready")[0]
        assert engine.action("simulate_join")[0]
        state = engine.snapshot()
        assert state["start"]["pending_decision"] == {"cause": "legacy_bypass", "side": "A"}
        assert state["start"]["go"] is None
        assert state["players"] == {"A": "manual (sim)", "B": None}
        assert engine.action("cancel")[0]
        assert settle(engine)["phase"] == "idle"
        assert not any(line["msg"] == "décompte" for line in engine.state.logs)
    finally:
        interrupt(engine)
        observation.close()


def test_watchdog_takes_the_quit_path_once_due():
    """Mutation : un chien qui ne rappelle pas `request_stop` laisse le service tourner."""
    spy, stops = IdleSpy([False, False, True]), []
    waits: list[float] = []

    def wait(timeout_s: float) -> bool:
        waits.append(timeout_s)
        return False

    assert main_module.watch_idle(spy, lambda: stops.append(1), wait) is True
    assert stops == [1] and spy.asked == 3
    assert waits == [main_module.IDLE_CHECK_S] * 3


def test_watchdog_never_stops_a_duel(runtime):
    """Un vrai moteur en `running`, sans aucun battement depuis des heures : aucun arrêt."""
    engine, clock = idle_engine(runtime)
    engine.state.phase = "running"
    stops, turns = [], iter([False] * 5 + [True])

    def wait(timeout_s: float) -> bool:
        clock.now += 3600
        return next(turns)

    assert main_module.watch_idle(engine, lambda: stops.append(1), wait) is False
    assert stops == []


def test_watchdog_leaves_when_the_service_stops_otherwise():
    spy, stops = IdleSpy([True]), []
    assert main_module.watch_idle(spy, lambda: stops.append(1), lambda timeout_s: True) is False
    assert stops == [] and spy.asked == 0


@pytest.mark.parametrize("first", ["ready", "simulate_join"])
def test_p9_mock_host_actions_support_both_orders_and_concurrent_duplicates(runtime, first):
    from concurrent.futures import ThreadPoolExecutor

    engine = Engine("mock", runtime=runtime, client_launcher=forbidden_factory,
                    server_factory=forbidden_factory)
    engine._change_state(lambda current: setattr(current, "config", {"mode": "host", "pseudo": "host"}))
    engine._change_state(lambda current: setattr(current, "phase", "lobby"))
    assert engine.action(first)[0]
    one = engine.snapshot()["start"]
    assert one["go"] is None and engine._mock_launched == set()
    assert one["explicit_ready"] == {"A": first == "ready", "B": first == "simulate_join"}
    second = "simulate_join" if first == "ready" else "ready"
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: engine.action(second), range(16)))
    go = engine.snapshot()["start"]["go"]
    assert go and engine._mock_launched == {"A", "B"}
    for _ in range(5):
        engine.snapshot()
        engine.action("ready")
    assert engine.state.start.go == go
    assert len([entry for entry in engine.state.logs if "après go (simulé)" in entry["msg"]]) == 2
    engine.shutdown()


def test_p9_mock_start_status_poll_uses_configured_cadence(runtime, monkeypatch):
    runtime["go_poll_s"] = 0.25
    engine = Engine("mock", runtime=runtime)
    engine._change_state(lambda current: setattr(current, "config", {
        "mode": "host", "password": "simulated-password", "code": "TEST",
    }))
    waits = []
    monkeypatch.setattr(engine, "_sleep", lambda seconds: waits.append(seconds) or False)
    engine._phase_lobby()
    assert waits == [0.25]
    assert engine.snapshot()["phase"] == "idle"


@pytest.mark.parametrize("manual_sides", [("A",), ("A", "B")])
def test_p9_mock_manual_connections_are_preserved_without_simulated_relaunch(runtime, tmp_path, manual_sides):
    engine = Engine("mock", runtime=runtime, client_launcher=forbidden_factory,
                    server_factory=forbidden_factory)
    engine._change_state(lambda current: current.config.update(mode="host"))
    engine._change_state(lambda current: setattr(current, "phase", "lobby"))
    observation = CoordinatorMatch(engine, tmp_path / "manual-observation", SimpleNamespace(now=0))
    players = {side: f"manual {side}" for side in manual_sides}
    try:
        observation.observe(**players)
        assert engine.action("ready")[0]
        assert engine.action("simulate_join")[0]
        for _ in manual_sides:
            assert engine.action("continue_start")[0]
        start = engine.snapshot()["start"]
        assert start["go"] and start["connected"] == {"A": True, "B": True}
        for side in manual_sides:
            assert engine.state.players[side] == players[side]
            assert side not in engine._mock_launched
            assert not any(f"lancement du client {side} après go" in entry["msg"]
                           for entry in engine.state.logs)
        assert engine._mock_launched == set(("A", "B")) - set(manual_sides)
    finally:
        engine.shutdown()
        observation.close()


@pytest.mark.parametrize("play_mode", ["host", "referee"])
@pytest.mark.parametrize("first", ["A", "B"])
def test_p9_mock_protected_continuations_keep_go_and_launch_each_side_once(
    runtime, tmp_path, play_mode, first,
):
    from concurrent.futures import ThreadPoolExecutor

    mono = ManualClock()
    engine = Engine("mock", runtime=runtime, monotonic=mono,
                    client_launcher=forbidden_factory, server_factory=forbidden_factory)
    engine._change_state(lambda current: setattr(current, "config", {"mode": play_mode}))
    engine._change_state(lambda current: setattr(current, "phase", "lobby"))
    match = CoordinatorMatch(engine, tmp_path / "late-mock", SimpleNamespace(now=0))
    engine._match = match
    lobby = engine.state.start.lobby_id
    other = "B" if first == "A" else "A"

    def ready(side):
        if side == "A":
            assert engine.action("ready" if play_mode == "host" else "simulate_join")[0]
        else:
            # Readiness precedes the simulated guest's later arrival action.
            engine.submit_ready(side, lobby)

    try:
        if play_mode == "referee":
            assert not engine.action("ready")[0]
        mono.now += 10
        ready(first)
        assert engine.state.start.go is None and not engine._mock_launched
        mono.now += 120
        ready(other)
        engine._advance_mock_start(lobby)
        start = engine.snapshot()["start"]
        go, deadline = start["go"], start["deadline"]
        assert go and start["remaining_s"] == 120
        assert not start["deadline_expired"] and not start["timeout_latched"]
        assert engine._mock_launched == {"A"}
        assert engine._local_launch_go == (go if play_mode == "host" else None)
        assert start["connected"] == {"A": True, "B": False}
        mono.now += 110
        assert engine.start_status("B", lobby)["remaining_s"] == 10
        mono.now += 20
        late = engine.start_status("B", lobby)
        assert late["launch_authorized"] and late["go"] == go
        assert late["deadline"] == deadline and late["remaining_s"] == 0
        assert late["deadline_expired"] and late["timeout_missing"] == ["B"]
        assert not engine.action("continue_start")[0]

        barrier = threading.Barrier(12)

        def duplicate(index):
            barrier.wait(timeout=WAIT_S)
            if index % 3 == 0:
                engine.action("simulate_join")
            elif index % 3 == 1:
                engine.submit_ready(first, lobby)
            else:
                engine.snapshot()
                engine._advance_mock_start(lobby)

        with ThreadPoolExecutor(12) as pool:
            list(pool.map(duplicate, range(12)))
        start = engine.snapshot()["start"]
        assert start["go"] == go and start["connected"] == {"A": True, "B": True}
        assert start["phase"] == "complete" and start["deadline"] is None
        assert engine._mock_launched == {"A", "B"}
        for _ in range(12):
            assert not engine.action("continue_start")[0]
            engine.snapshot()
            engine._advance_mock_start(lobby)
        assert len([entry for entry in engine.state.logs if "après go (simulé)" in entry["msg"]]) == 2
        assert not start["degraded"] and start["degraded_causes"] == []
        facts = start_records(match._journal.path)
        assert [(r["data"]["start"], r["side"]) for r in facts] == [
            ("ready", first), ("timeout", None), ("ready", other),
            ("go", None), ("timeout", None),
        ]
        assert facts[1]["data"] == {
            "start": "timeout", "lobby_id": lobby, "phase": "readiness", "missing": [other],
        }
        assert facts[-1]["data"] == {
            "start": "timeout", "lobby_id": lobby, "phase": "arrival", "missing": ["B"],
        }
        assert engine._client is None
    finally:
        engine._match = None
        engine.shutdown()
        match.close()
