"""Premier lancement par l'API : contrôle sans écriture, installation, choix du dossier (R5)."""

from __future__ import annotations

import http.client
import inspect
import json
import re
import shutil
import socket
import subprocess
import threading
import time
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from urllib.parse import urlparse

import pytest
from doubles.fake_server import FakeRcon
from doubles.waiting import WAIT_S
from test_match import Duel
from test_modes import forbidden_factory, settle, step
from test_preflight import (  # noqa: F401
    FailingMoves,
    assert_no_terminal,
    free_ports,
    make_install,
    player_mod,
    zomboid_home,
)
from test_servers import Service, stopped_for_good, until
from test_snapshots import engine_rig  # noqa: F401

from service import api as api_module
from service import engine as engine_module
from service import main as main_module
from service import paths
from service.api import make_server
from service.engine import ACTIONS, STOP_INCOMPLETE, Engine
from service.platforms import LINUX, WINDOWS, current
from service.preflight import (
    ABSENT,
    CHOOSE_FOLDER,
    INSTALL_MOD,
    MOD_ID,
    MOD_SRC,
    PRESENT,
    RETRY,
    PreflightResult,
    install_mod,
    mod_fingerprint,
)
from service.servers import STATUS_DOWN, STOP_RCON

JSON_TYPE = "application/json"
INSTALL_ROUTE = "/api/setup/install-mod"
FOLDER_ROUTE = "/api/setup/pz-dir"
WRITE_ROUTES = (INSTALL_ROUTE, FOLDER_ROUTE)
QUIT_ROUTE = "/api/quit"
UI_DIR = Path(engine_module.__file__).parent.parent / "ui"
# Filet d'un test bloqué, au-delà de tout budget d'arrêt : c'est le test qui mesure le budget.
# Trois budgets d'attente : 30 s sur la machine de développement, comme avant P9F29.
MAIN_EXIT_S = 3 * WAIT_S
POLL_S = 0.01
HELD_S = 0.05
THREADS = 4
ENOUGH_RAM_MB = 1 << 20
TOO_MUCH_RAM_MB = 1 << 40
BUSY_PHASES = ("preflight", "starting", "contract", "lobby", "running", "over", "error")


def tree(root: Path) -> dict:
    """Noms et contenus : un fichier ajouté, retiré ou réécrit autrement s'y voit."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob("*"))
    }


def request(port: int, path: str, body: dict | None = None, **headers: str) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
    try:
        sent = {"Host": f"127.0.0.1:{port}", "Content-Type": JSON_TYPE} | headers
        method, data = ("GET", None) if body is None else ("POST", json.dumps(body).encode())
        conn.request(method, path, data, sent)
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def setup(port: int) -> dict:
    status, answer = request(port, "/api/setup")
    assert status == 200
    return answer


def write_body(route: str, folder: Path | str = "") -> dict:
    return {"folder": str(folder)} if route == FOLDER_ROUTE else {}


@pytest.fixture
def game(tmp_path) -> Path:
    return make_install(tmp_path / "game")


@pytest.fixture
def healthy(zomboid_home, runtime, monkeypatch):  # noqa: F811
    """Une machine sans défaut : chaque test y casse ce qu'il mesure."""
    monkeypatch.delenv("PZ_INSTALL_DIR", raising=False)
    monkeypatch.setattr(
        engine_module,
        "run_preflight",
        partial(engine_module.run_preflight, ram_reader=lambda: ENOUGH_RAM_MB),
    )
    runtime["ports"] = free_ports(runtime)
    install_mod(MOD_SRC, zomboid_home)
    (zomboid_home / "Server" / "duelA.ini").write_bytes(b"Public=false\r\n")
    (zomboid_home / "Saves" / "Multiplayer" / "world.bin").write_bytes(bytes(range(256)))
    return zomboid_home


@pytest.fixture
def serve(tmp_path, runtime):
    """Démarre un moteur et rend `(engine, port)`."""
    servers = []

    def start(mode: str = "real", **kwargs) -> tuple[Engine, int]:
        kwargs.setdefault("server_factory", forbidden_factory)
        kwargs.setdefault("matches_dir", tmp_path / "matches")
        engine = Engine(mode, runtime=runtime, **kwargs)
        server = make_server(engine)
        threading.Thread(target=server.serve_forever, args=(POLL_S,), daemon=True).start()
        servers.append(server)
        return engine, server.server_address[1]

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_healthy_machine_answers_ok_without_writing(healthy, serve, game):
    _, port = serve(zomboid_dir=healthy, pz_dir=game)
    before = tree(healthy)
    answer = setup(port)
    assert answer["ok"] is True and answer["measured"] is True
    assert answer["pz"] == PRESENT
    assert answer["defects"] == []
    assert answer["values"]["mod_fingerprint"] == answer["expected_mod_fingerprint"]
    assert tree(healthy) == before


def test_result_built_without_defects_keeps_its_shape():
    result = PreflightResult(("panne",), {}, "détail")
    assert result.defects == ()
    assert result.failures == ("panne",) and not result.ok


@pytest.mark.parametrize(
    ("kind", "action"),
    [("pz", CHOOSE_FOLDER), ("mod", INSTALL_MOD), ("ram", RETRY), ("port", RETRY)],
)
def test_ac23_each_defect_names_its_action_and_writes_nothing(
    healthy, serve, game, runtime, kind, action
):
    pz_dir = game.parent / "absent" if kind == "pz" else game
    if kind == "mod":
        shutil.rmtree(healthy / "mods" / MOD_ID)
    if kind == "ram":
        runtime["min_free_ram_mb"] = TOO_MUCH_RAM_MB
    _, port = serve(zomboid_dir=healthy, pz_dir=pz_dir)
    before = tree(healthy)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as holder:
        if kind == "port":
            holder.bind(("", runtime["ports"]["A"]["game"]))
        answer = setup(port)

    assert answer["ok"] is False
    (defect,) = answer["defects"]
    assert (defect["kind"], defect["action"]) == (kind, action)
    assert defect["message"]
    assert answer["pz"] == (ABSENT if kind == "pz" else PRESENT)
    assert tree(healthy) == before


def test_every_defect_is_reported_at_once(healthy, serve, game, runtime):
    shutil.rmtree(healthy / "mods" / MOD_ID)
    runtime["min_free_ram_mb"] = TOO_MUCH_RAM_MB
    _, port = serve(zomboid_dir=healthy, pz_dir=game.parent / "absent")
    assert [defect["kind"] for defect in setup(port)["defects"]] == ["pz", "ram", "mod"]


def test_missing_default_table_is_a_defect_not_a_crash(healthy, serve, game):
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    engine._presets = []
    (defect,) = setup(port)["defects"]
    assert (defect["kind"], defect["action"]) == ("table", RETRY)


def test_ac24_install_route_lays_the_mod_and_leaves_other_mods(healthy, serve, game):
    shutil.rmtree(healthy / "mods" / MOD_ID)
    other = healthy / "mods" / "autre"
    other.mkdir()
    (other / "mod.info").write_bytes(b"name=autre\n")
    before = tree(other)
    _, port = serve(zomboid_dir=healthy, pz_dir=game)
    assert setup(port)["values"]["mod_fingerprint"] is None

    status, answer = request(port, INSTALL_ROUTE, {})

    assert status == 200 and answer["ok"] is True
    state = setup(port)
    assert state["ok"] is True
    assert state["values"]["mod_fingerprint"] == mod_fingerprint(MOD_SRC)
    assert state["expected_mod_fingerprint"] == mod_fingerprint(MOD_SRC)
    assert tree(other) == before
    assert sorted(path.name for path in (healthy / "mods").iterdir()) == ["autre", MOD_ID]


def test_install_route_replaces_an_outdated_mod(healthy, serve, game):
    (healthy / "mods" / MOD_ID / "ancien.txt").write_bytes(b"x")
    _, port = serve(zomboid_dir=healthy, pz_dir=game)
    (defect,) = setup(port)["defects"]
    assert defect["action"] == INSTALL_MOD
    assert request(port, INSTALL_ROUTE, {})[0] == 200
    assert setup(port)["ok"] is True


def test_failed_restore_reaches_the_ui_with_the_kept_folder(
    healthy, serve, game, monkeypatch
):
    """B1 : l'avis s'efface, le journal reste ; les deux disent où le mod du joueur est sauvé."""
    mod = player_mod(healthy)
    FailingMoves(monkeypatch, allowed=1)
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)

    status, answer = request(port, INSTALL_ROUTE, {})

    (kept,) = healthy.glob(f".{MOD_ID}-*/previous")
    assert (kept / "retouche.txt").read_text(encoding="utf-8") == "du joueur"
    assert status == 409
    assert answer["ok"] is False
    assert answer["message"].startswith("Could not install the mod: ")
    assert str(kept) in answer["message"]
    assert str(mod) in answer["message"]
    assert_no_terminal(answer["message"], healthy)
    assert any(str(kept) in entry["msg"] for entry in engine.snapshot()["logs"])


def test_failed_install_answers_without_trace(healthy, serve, game, monkeypatch):
    def refuse(*_, **__):
        raise PermissionError(13, "denied by the disk")

    monkeypatch.setattr(engine_module, "install_mod", refuse)
    _, port = serve(zomboid_dir=healthy, pz_dir=game)
    status, answer = request(port, INSTALL_ROUTE, {})
    assert status == 409
    assert answer == {"ok": False, "message": "Could not install the mod: denied by the disk"}


def test_ac25_valid_folder_serves_the_next_check_and_the_next_start(healthy, serve, game):
    engine, port = serve(zomboid_dir=healthy, pz_dir=game.parent / "absent")
    assert setup(port)["pz"] == ABSENT

    status, answer = request(port, FOLDER_ROUTE, {"folder": str(game)})

    assert status == 200 and answer["ok"] is True
    state = setup(port)
    assert state["pz"] == PRESENT
    assert state["values"]["pz_dir"] == str(game.resolve())
    assert state["ok"] is True
    assert request(port, "/api/action", {"action": "start", "preset": "demo"})[0] == 200
    assert step(settle(engine), "preflight")["state"] == "ok"


def test_ac25_invalid_folder_is_refused_and_the_previous_state_stays(
    healthy, serve, game, tmp_path
):
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    empty = tmp_path / "empty"
    empty.mkdir()

    status, answer = request(port, FOLDER_ROUTE, {"folder": str(empty)})

    assert status == 409 and answer["ok"] is False
    assert answer["message"]
    assert engine.pz_dir == game
    assert setup(port)["pz"] == PRESENT


def test_chosen_folder_no_longer_depends_on_the_working_directory(
    healthy, serve, game, monkeypatch
):
    _, port = serve(zomboid_dir=healthy, pz_dir=game.parent / "absent")
    monkeypatch.chdir(game.parent)
    assert request(port, FOLDER_ROUTE, {"folder": game.name})[0] == 200
    monkeypatch.chdir(healthy)
    assert setup(port)["pz"] == PRESENT


@pytest.mark.parametrize("folder", ["", 5, None, ["x"]], ids=repr)
def test_folder_that_is_no_text_is_refused_without_reaching_the_disk(
    healthy, serve, game, folder
):
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    status, answer = request(port, FOLDER_ROUTE, {"folder": folder})
    assert status == 400 and answer["ok"] is False
    assert engine.pz_dir == game


@pytest.mark.parametrize("folder", ["\ud800", "a\x00b", "x" * 5000, "~inconnu-du-systeme/pz"])
def test_hostile_folder_is_a_plain_refusal(healthy, serve, game, folder):
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    status, answer = request(port, FOLDER_ROUTE, {"folder": folder})
    assert status == 409 and answer["ok"] is False
    assert engine.pz_dir == game


def test_ac26_refused_start_gives_the_same_defect_as_the_state_route(healthy, serve, game):
    shutil.rmtree(healthy / "mods" / MOD_ID)
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    expected = setup(port)["defects"]
    assert [defect["kind"] for defect in expected] == ["mod"]

    assert request(port, "/api/action", {"action": "start", "preset": "demo"})[0] == 200
    state = settle(engine)

    assert state["phase"] == "error"
    assert expected[0]["message"] in state["error"]
    assert setup(port)["defects"] == expected


@pytest.mark.parametrize("route", WRITE_ROUTES)
@pytest.mark.parametrize(
    "header", [{"Host": "evil.example"}, {"Origin": "http://evil.example"}], ids=["host", "origin"]
)
def test_ac27_foreign_request_is_refused_and_writes_nothing(
    healthy, serve, game, tmp_path, route, header
):
    shutil.rmtree(healthy / "mods" / MOD_ID)
    other = make_install(tmp_path / "other")
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    before = tree(healthy)
    status, _ = request(port, route, write_body(route, other), **header)
    assert status == 403
    assert tree(healthy) == before
    assert engine.pz_dir == game


@pytest.mark.parametrize("route", WRITE_ROUTES)
@pytest.mark.parametrize("phase", BUSY_PHASES)
def test_ac27_busy_engine_refuses_and_writes_nothing(
    healthy, serve, game, tmp_path, route, phase
):
    shutil.rmtree(healthy / "mods" / MOD_ID)
    other = make_install(tmp_path / "other")
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    engine.state.phase = phase
    before = tree(healthy)
    status, answer = request(port, route, write_body(route, other))
    assert status == 409 and answer["ok"] is False
    assert tree(healthy) == before
    assert engine.pz_dir == game


@pytest.mark.parametrize("route", WRITE_ROUTES)
def test_mock_refuses_the_writes_and_touches_nothing(healthy, serve, game, route):
    shutil.rmtree(healthy / "mods" / MOD_ID)
    engine, port = serve("mock", zomboid_dir=healthy)
    before = tree(healthy)
    status, answer = request(port, route, write_body(route, game))
    assert status == 409 and answer["ok"] is False
    assert tree(healthy) == before
    assert engine.pz_dir is None


@pytest.mark.parametrize("route", WRITE_ROUTES)
def test_stopping_service_refuses_the_writes(healthy, serve, game, tmp_path, route):
    shutil.rmtree(healthy / "mods" / MOD_ID)
    other = make_install(tmp_path / "other")
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    assert engine.shutdown()
    before = tree(healthy)
    assert request(port, route, write_body(route, other))[0] == 409
    assert tree(healthy) == before
    assert engine.pz_dir == game


def forbid_measures(monkeypatch) -> None:
    def explode(*_, **__):
        raise AssertionError("mesure interdite : elle lierait les ports")

    monkeypatch.setattr(engine_module, "run_preflight", explode)


def test_mock_answers_ok_without_measuring(serve, tmp_path, monkeypatch):
    forbid_measures(monkeypatch)
    _, port = serve("mock", zomboid_dir=tmp_path)
    answer = setup(port)
    assert answer["ok"] is True and answer["measured"] is False
    assert answer["defects"] == []
    assert answer["expected_mod_fingerprint"] == mod_fingerprint(MOD_SRC)


@pytest.mark.parametrize("phase", BUSY_PHASES)
def test_busy_engine_gives_the_last_state_without_binding_a_port(
    healthy, serve, game, monkeypatch, phase
):
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    last = setup(port)
    engine.state.phase = phase
    forbid_measures(monkeypatch)
    assert setup(port) == last


def test_busy_engine_without_a_measure_never_claims_ok(healthy, serve, game, monkeypatch):
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    engine.state.phase = "lobby"
    forbid_measures(monkeypatch)
    answer = setup(port)
    assert answer["ok"] is False and answer["measured"] is False
    assert answer["pz"] is None


def test_concurrent_checks_never_overlap(healthy, serve, game, monkeypatch):
    """Deux préflights simultanés se verraient l'un l'autre comme un port occupé."""
    measure = engine_module.run_preflight
    running: list[int] = []
    overlaps: list[int] = []

    def spy(*args, **kwargs):
        running.append(1)
        overlaps.append(len(running))
        time.sleep(HELD_S)
        running.pop()
        return measure(*args, **kwargs)

    monkeypatch.setattr(engine_module, "run_preflight", spy)
    _, port = serve(zomboid_dir=healthy, pz_dir=game)
    threads = [threading.Thread(target=setup, args=(port,)) for _ in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT_S)
    assert overlaps == [1] * THREADS


def test_start_preflight_waits_for_a_running_install(healthy, serve, game, monkeypatch):
    shutil.rmtree(healthy / "mods" / MOD_ID)
    entered, release = threading.Event(), threading.Event()

    def slow_install(*args, **options):
        entered.set()
        assert release.wait(WAIT_S)
        return install_mod(*args, **options)

    monkeypatch.setattr(engine_module, "install_mod", slow_install)
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    installing = threading.Thread(target=request, args=(port, INSTALL_ROUTE, {}))
    installing.start()
    assert entered.wait(WAIT_S)

    assert engine.action("start", {"preset": "demo"})[0]
    time.sleep(HELD_S)
    assert step(engine.snapshot(), "preflight")["state"] == "running"
    release.set()
    installing.join(WAIT_S)

    assert step(settle(engine), "preflight")["state"] == "ok"


def test_shutdown_waits_for_a_running_install(healthy, serve, game, monkeypatch):
    """Le fil de la requête est un démon : sortir avant lui laisserait `mods/` sans `duelcore`."""
    shutil.rmtree(healthy / "mods" / MOD_ID)
    entered, release = threading.Event(), threading.Event()

    def slow_install(*args, **options):
        entered.set()
        assert release.wait(WAIT_S)
        return install_mod(*args, **options)

    monkeypatch.setattr(engine_module, "install_mod", slow_install)
    engine, port = serve(zomboid_dir=healthy, pz_dir=game)
    installing = threading.Thread(target=request, args=(port, INSTALL_ROUTE, {}))
    installing.start()
    assert entered.wait(WAIT_S)

    stopping = threading.Thread(target=engine.shutdown)
    stopping.start()
    stopping.join(HELD_S)
    held = stopping.is_alive()
    release.set()
    stopping.join(WAIT_S)

    assert held and not stopping.is_alive()
    assert tree(healthy / "mods" / MOD_ID) == tree(MOD_SRC)
    installing.join(WAIT_S)


def test_ac29_actions_keep_legacy_names_and_add_start_decisions():
    assert {"start", "cancel", "rematch", "simulate_join", "open_game", "ready", "continue_start"} <= ACTIONS


@pytest.mark.parametrize("platform", [LINUX, WINDOWS], ids=["linux", "windows"])
def test_ac29_frozen_failure_messages_cite_no_terminal(
    healthy, serve, tmp_path, runtime, monkeypatch, platform
):
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    shutil.rmtree(healthy / "mods" / MOD_ID)
    runtime["min_free_ram_mb"] = TOO_MUCH_RAM_MB
    empty = tmp_path / "empty"
    empty.mkdir()
    shown: list[str] = []
    engine, port = serve(zomboid_dir=healthy, pz_dir=empty, platform=platform)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as holder:
        holder.bind(("", runtime["ports"]["A"]["game"]))
        defects = setup(port)["defects"]
        shown += [defect["message"] for defect in defects]
        shown.append(request(port, FOLDER_ROUTE, {"folder": str(empty)})[1]["message"])
        if platform is LINUX and current().posix_modes:
            locked = make_install(tmp_path / "locked", mode=0o644)
            shown.append(request(port, FOLDER_ROUTE, {"folder": str(locked)})[1]["message"])
        assert engine.action("start", {"preset": "demo"})[0]
        shown.append(settle(engine)["error"])
    assert {defect["kind"] for defect in defects} == {"pz", "port", "ram", "mod"}
    for message in shown:
        assert_no_terminal(message, tmp_path)


# Sortie par l'UI ------------------------------------------------------------------------------


class MainRun:
    """`main()` sur son fil : le test garde le sien pour parler à l'API."""

    def __init__(self, engine: Engine, servers: list, shutdowns: list) -> None:
        self.servers = servers
        self.shutdowns = shutdowns
        self.code: int | str | None = None
        argv = ["--mode", engine.mode, "--no-browser", "--port", "0"]
        self.thread = threading.Thread(target=self.run, args=(argv, engine), daemon=True)
        self.thread.start()

    def run(self, argv: list[str], engine: Engine) -> None:
        try:
            main_module.main(argv, lambda mode, pz_dir: engine)
            self.code = 0
        except SystemExit as exc:
            self.code = exc.code

    @property
    def port(self) -> int:
        deadline = time.monotonic() + WAIT_S
        while not self.servers:
            assert time.monotonic() < deadline, "le service n'a jamais écouté"
            time.sleep(POLL_S)
        return self.servers[-1].server_address[1]

    def wait(self) -> int | str | None:
        self.thread.join(MAIN_EXIT_S)
        assert not self.thread.is_alive(), "main() n'a pas rendu la main"
        return self.code


@pytest.fixture
def run_main(monkeypatch):
    """Rend de quoi lancer `main()`. Hors du fil principal, aucun signal ne se pose."""
    monkeypatch.setattr(main_module, "STOP_SIGNALS", ())
    servers: list = []
    shutdowns: list = []

    def recording_server(engine: Engine, **kwargs):
        server = make_server(engine, **kwargs)
        shutdown = server.shutdown
        server.shutdown = lambda: shutdowns.append(1) or shutdown()
        servers.append(server)
        return server

    monkeypatch.setattr(main_module, "make_server", recording_server)
    runs: list[MainRun] = []

    def start(engine: Engine) -> MainRun:
        runs.append(MainRun(engine, servers, shutdowns))
        return runs[-1]

    yield start
    for run in runs:
        if run.thread.is_alive():
            run.servers[-1].on_quit()
            run.thread.join(MAIN_EXIT_S)


def running_duel(rig) -> Duel:
    duel = Duel(rig)
    duel.start_match()
    return duel


def stop_budget_s(rig) -> float:
    return rig.runtime["stop_timeout_s"] + rig.runtime["kill_grace_s"]


def quit_service(port: int) -> None:
    status, answer = request(port, QUIT_ROUTE, {})
    assert status == 200 and answer["ok"] is True


def test_ac28_quit_during_a_real_match_goes_through_the_full_stop(engine_rig, run_main):  # noqa: F811
    duel = running_duel(engine_rig)
    match = duel.engine._match
    servers = match.pair.servers.values()
    assert len(servers) == 2 and all(server.running for server in servers)
    run = run_main(duel.engine)
    port = run.port

    started = time.monotonic()
    quit_service(port)
    code = run.wait()

    assert code == 0
    assert time.monotonic() - started < stop_budget_s(engine_rig)
    assert not any(server.running for server in servers)
    assert stopped_for_good(engine_rig)
    assert match._journal is None
    phases = [r["data"]["phase"] for r in duel.records("state") if "phase" in r["data"]]
    assert phases[-3:] == ["running", "stopping", "idle"]


def test_ac28_quit_ends_the_service_process_with_code_zero(engine_rig, tmp_path):  # noqa: F811
    """Un vrai processus : le code est celui que voit le système, et aucun signal n'y aide."""
    engine_rig.build()
    groups_dir = tmp_path / "no-groups"
    groups_dir.mkdir()
    service = Service(engine_rig, groups_dir)
    try:
        service.start_duel()
        until(lambda: service.state()["phase"] in ("lobby", "error"))
        state = service.state()
        assert state["phase"] == "lobby", state["error"]

        started = time.monotonic()
        quit_service(urlparse(service.url).port)
        code = service.stop()
        elapsed_s = time.monotonic() - started
    finally:
        service.kill()

    assert code == 0
    assert elapsed_s < stop_budget_s(engine_rig)
    records = engine_rig.journal(state["match_id"])
    down = {r["side"] for r in records if r["data"].get("server") == STATUS_DOWN}
    assert down == {"A", "B"}
    phases = [r["data"]["phase"] for r in records if "phase" in r["data"]]
    assert phases[-2:] == ["stopping", "idle"]


def test_ac11_quit_stops_the_servers_through_rcon_first(engine_rig, run_main):  # noqa: F811
    """Sur `windows-latest`, c'est AC11 par la sortie de l'UI : aucun signal n'y existe."""
    duel = running_duel(engine_rig)
    servers = duel.engine._match.pair.servers
    run = run_main(duel.engine)

    with ExitStack() as stack:
        for side, server in servers.items():
            # Le mot de passe est tiré par match : le double du script ne peut pas le connaître.
            port = server._cfg["ports"][side]["rcon"]
            password = server._cfg["rcon_password"]
            rcon = FakeRcon(password, on_quit=server._write_quit, port=port)
            stack.enter_context(rcon)
        quit_service(run.port)
        assert run.wait() == 0

    assert [server.stop_stage for server in servers.values()] == [STOP_RCON, STOP_RCON]
    assert stopped_for_good(engine_rig)


def test_incomplete_stop_keeps_its_failure_code(engine_rig, run_main):  # noqa: F811
    duel = running_duel(engine_rig)
    duel.engine._match.pair.close = lambda: False
    run = run_main(duel.engine)

    quit_service(run.port)

    assert run.wait() == STOP_INCOMPLETE


def test_second_quit_answers_and_stops_once(run_main, runtime, tmp_path):
    engine = Engine("mock", runtime=runtime, matches_dir=tmp_path / "matches")
    entered, release = threading.Event(), threading.Event()
    stops = []
    stop_service = engine._stop_service

    def held_stop() -> bool:
        stops.append(1)
        entered.set()
        assert release.wait(WAIT_S)
        return stop_service()

    engine._stop_service = held_stop
    run = run_main(engine)
    port = run.port

    quit_service(port)
    assert entered.wait(WAIT_S)
    quit_service(port)
    release.set()

    assert run.wait() == 0
    assert len(stops) == 1
    assert len(run.shutdowns) == 1


class StepClock:
    """Horloge monotone avancée par le test : l'inactivité passe sans attendre."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_idle_quit_stops_main_by_the_quit_path(run_main, runtime, tmp_path, monkeypatch):
    """P9F4 : sans `/api/state` depuis `idle_quit_s`, `main()` sort par le chemin de `Quit`.

    `engine.shutdown()` (donc le retrait des redirections), puis l'arrêt du serveur HTTP, et un
    code 0 : ni `os._exit`, ni processus tué. Mutation : ne plus lancer le fil `duel-idle` dans
    `serve`, ou ne plus brancher `httpd.on_watch`, et le test échoue.
    """
    monkeypatch.setattr(main_module, "IDLE_CHECK_S", POLL_S)
    clock = StepClock()
    runtime["idle_quit_s"] = 120
    engine = Engine("mock", runtime=runtime, matches_dir=tmp_path / "matches", monotonic=clock)
    released = []
    release = engine._release_ports
    engine._release_ports = lambda: released.append(1) or release()
    run = run_main(engine)
    port = run.port

    status, state = request(port, "/api/state")
    assert status == 200
    assert state["idle_quit"] == {"after_s": 120, "armed": True, "ports_open": False}
    clock.now += 119
    assert request(port, "/api/state")[0] == 200  # un battement, par `main` : le délai repart
    clock.now += 119
    assert not engine.idle_due()
    clock.now += 1

    assert run.wait() == 0
    assert released == [1]
    assert engine._stopped is True
    assert len(run.shutdowns) == 1


@pytest.mark.parametrize(
    "header", [{"Host": "evil.example"}, {"Origin": "http://evil.example"}], ids=["host", "origin"]
)
def test_ac27_foreign_quit_is_refused_and_the_service_stays(run_main, runtime, tmp_path, header):
    engine = Engine("mock", runtime=runtime, matches_dir=tmp_path / "matches")
    run = run_main(engine)
    port = run.port

    status, answer = request(port, QUIT_ROUTE, {}, **header)

    assert status == 403 and answer["ok"] is False
    assert request(port, "/api/state")[0] == 200
    assert run.thread.is_alive()
    assert engine._stopped is None
    quit_service(port)
    assert run.wait() == 0


@pytest.mark.parametrize("real", [True, False], ids=["reel", "simule"])
def test_setup_state_hashes_the_mod_with_no_lock_held(healthy, monkeypatch, real):
    """Depuis un autre fil : `lock` est réentrant, et un disque lent figerait `snapshot`."""
    engine = Engine(mode="real" if real else "mock")
    free = []

    def lock_is_free(lock) -> bool:
        taken = []

        def attempt() -> None:
            taken.append(lock.acquire(blocking=False))
            if taken[0]:
                lock.release()

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join()
        return taken[0]

    def fingerprint(root):
        free.append((lock_is_free(engine.lock), lock_is_free(engine._setup_lock)))
        return "empreinte"

    monkeypatch.setattr("service.engine.mod_fingerprint", fingerprint)

    assert engine.setup_state()["expected_mod_fingerprint"] == "empreinte"
    assert free == [(True, True)]


# -- UI : lecture statique, le rendu se vérifie à la main ---------------------


def ui_script(ui_dir: Path = UI_DIR) -> str:
    """`ui/app.js` en LF, quel que soit le checkout (P9F17) : les découpages ci-dessous cherchent `\n`."""
    return (ui_dir / "app.js").read_text("utf-8").replace("\r\n", "\n")


def test_ac26_can_launch_commands_the_disabled_attribute():
    script = ui_script()

    assert "const canLaunch = (setup) => Boolean(setup && setup.ok);" in script
    (button,) = [line for line in script.splitlines() if 'data-action="start"' in line]
    assert "Launch duel" in button
    assert "${canLaunch(setup) && settingsReady() ? '' : 'disabled'}" in button


def test_setup_screen_handles_each_action_of_the_service():
    script = ui_script()

    for action in (INSTALL_MOD, CHOOSE_FOLDER):
        assert f"defect.action === '{action}'" in script
    assert f"d.action !== '{RETRY}'" in script
    for kind in ("pz", "mod", "ram", "port"):
        assert re.search(rf"setupRow\('[^']+', '{kind}'", script)
    for label, action in (
        ("Install mod", "install-mod"),
        ("Choose folder", "choose-folder"),
        ("Check again", "retry"),
    ):
        assert f'data-action="{action}"' in script and label in script
        assert f"a === '{action}'" in script


def test_setup_is_not_measured_at_the_pace_of_the_poll():
    """Une mesure lie les ports : à 700 ms, elle gênerait le service qu'elle contrôle."""
    script = ui_script()
    poll = script[script.index("async function poll()") : script.index("async function refreshSetup")]

    assert "/api/setup" not in poll
    assert "if (S.phase !== setupPhase && SETTLED_PHASES.includes(S.phase)) refreshSetup();" in poll


def test_answer_without_a_phase_keeps_the_state_and_says_unreachable():
    """Un 403, un 500 ou un 503 portent du JSON : ni `S` ni le badge ne doivent le croire."""
    script = ui_script()
    poll = script[script.index("async function poll()") : script.index("async function refreshSetup")]

    check = "if (!state || typeof state.phase !== 'string') return unreachable();"
    assert poll.index("await api('/api/state',") < poll.index(check) < poll.index("S = state;")
    assert poll.index("S = state;") < poll.index("'service : ok'")
    assert poll.count("S = ") == 1
    assert "'service injoignable'" in script[: script.index("async function poll()")]


def test_error_screen_can_run_the_checks_again():
    """Hors d'`idle`, `/api/setup` rend la dernière mesure : sans ce départ, l'UI resterait bloquée."""
    script = ui_script()
    error = script[script.index("function renderError()") : script.index("function renderQuit()")]

    assert 'data-action="rematch"' in error


def lobby_ports_ui(script: str) -> tuple[str, str, str]:
    """`(portsBlock, prefillAddress, inviteCard)` : les trois morceaux de l'ouverture des ports."""
    block = script[script.index("function portsBlock()") : script.index("// Tout vient de `invite`")]
    prefill = script[script.index("function prefillAddress()") : script.index("function portsBlock()")]
    invite = script[script.index("function inviteCard()") : script.index("function renderLive()")]
    return block, prefill, invite


def test_phase3_ac27_lobby_has_the_open_ports_button_only_in_a_real_duel():
    script = ui_script()
    block, _, invite = lobby_ports_ui(script)

    # Le libelle vient de l'API : ports, protocoles et bail de `ports_opening`.
    named = script[script.index("function portsNamed(") : script.index("function leaseText(")]
    assert "(po.ports || []).map((p) => `${p.port}/${p.protocol}`)" in named
    assert "const po = S.ports_opening || {};" in block
    assert "if (Number.isFinite(po.lease_s) && po.lease_s > 0) portsLease = po.lease_s;" in block
    assert "`Open ports ${portsNamed(po)}${portsLease ? ` for ${leaseText(portsLease)}` : ''}`" in block
    leases = script[script.index("function leaseText(") : script.index("// Heure locale")]
    assert "`${s / 3600} h`" in leases
    (button,) = [line for line in block.splitlines() if 'data-action="open-ports"' in line]
    assert "${busy ? 'disabled' : ''}" in button and "${esc(label)}" in button
    assert "const busy = po.status === 'in_progress';" in block
    assert "busy ? 'Opening ports…'" in block
    # Le bloc n'existe que dans la branche `real ?` du champ d'adresse : absent en mode simule.
    branch = invite[invite.index("${real ? `<label class=\"field address\">") :]
    branch = branch[: branch.index("` : ''}") + len("` : ''}")]
    assert "${portsBlock()}" in branch
    assert invite.count("portsBlock()") == 1
    assert script.count("${portsBlock()}") == 1
    assert "const real = S.mode === 'real';" in invite
    # Le clic passe par le meme `api()` que `set-address`.
    assert "if (a === 'open-ports') { return answered(await api('/api/ports/open', {})); }" in script
    assert "/api/ports/open" in inspect.getsource(api_module)
    css = (UI_DIR / "style.css").read_text("utf-8")
    for variant in ("mapped", "no_gateway", "refused", "invalid_config"):
        assert f".ports.{variant}" in css


def test_phase3_ac28_prefill_manual_instruction_and_expiry_in_the_lobby():
    script = ui_script()
    block, prefill, _ = lobby_ports_ui(script)

    # Pre-remplissage : seulement un `mapped` avec adresse, une fois, et seulement si le champ est vide.
    assert "if (!po || po.status !== 'mapped' || !po.address || po.expires_at === portsPrefilled) return;" in prefill
    assert "if (addressDraft !== '') return;" in prefill
    assert [line.strip() for line in prefill.splitlines() if "addressDraft =" in line] == [
        "if (addressDraft === portsProposed) addressDraft = '';",
        "addressDraft = po.address;",
    ]
    assert "api(" not in prefill  # l'invitation ne change qu'au clic sur "Use this address" (R5)
    assert '<input id="f-address" value="${esc(addressDraft)}"' in script
    poll = script[script.index("async function poll()") : script.index("async function refreshSetup")]
    assert poll.index("S = state;") < poll.index("prefillAddress();") < poll.index("render();")
    assert "if (out.state) { S = out.state; prefillAddress(); render(); }" in script
    # `no_gateway` / `refused` / `invalid_config` : raison et consigne manuelle de l'API (AC15).
    failed = block[block.index("['no_gateway', 'refused', 'invalid_config'].includes(po.status)") :]
    assert "${esc(portsReason(po))}" in failed
    assert "${po.manual ? `<p class=\"hint\">${esc(po.manual)}</p>` : ''}" in failed
    # `mapped` : l'heure d'expiration vient de `expires_at` (epoch), en heure locale du navigateur.
    mapped = block[block.index("if (po.status === 'mapped')") : block.index("} else if")]
    assert "${esc(expiryText(po.expires_at))}" in mapped
    assert "po.address_note" in mapped
    expiry = script[script.index("function expiryText(") : script.index("function portsReason(")]
    assert "new Date(expiresAt * 1000)" in expiry


def test_p9f1_c3_suggested_address_is_presented_as_not_verified():
    """C3 : l'adresse lue sur la box est une proposition, jamais présentée comme vérifiée."""
    block, _, _ = lobby_ports_ui(ui_script())
    mapped = block[block.index("if (po.status === 'mapped')") : block.index("} else if")]
    (line,) = [line for line in mapped.splitlines() if "${esc(po.address)}" in line]
    assert "Suggested public address" in line and "(not verified, check it before you use it)" in line
    assert "Public address read from the router" not in mapped


def test_p9f1_c5_expired_opening_is_shown_and_its_proposal_taken_back():
    """C5 : un résultat échu (`expired`) se dit, et la proposition restée intacte est retirée."""
    script = ui_script()
    block, prefill, _ = lobby_ports_ui(script)
    expired = block[block.index("} else if (po.expired) {") :]
    assert "The lease of the earlier port opening has ended" in expired.splitlines()[1]
    prefill = prefill[: prefill.index("function stillActiveText(")]
    head = prefill.index("if (po && po.expired && portsProposed !== null) {")
    assert head < prefill.index("if (addressDraft === portsProposed) addressDraft = '';")
    assert prefill.index("portsProposed = null;") < prefill.index("po.status !== 'mapped'")
    assert "portsProposed = po.address;" in prefill
    assert "let portsProposed = null;" in script


def _run_prefill(script: str, steps: list[tuple[str, object]]) -> list[str]:
    """Exécute `prefillAddress` et le gestionnaire de saisie de `ui/app.js` sous Node.

    `steps` : `("state", ports_opening)` pose l'état puis appelle `prefillAddress()` comme `poll` ;
    `("type", valeur)` simule une saisie dans `#f-address`. Rend `addressDraft` après chaque pas.
    """
    _, prefill, _ = lobby_ports_ui(script)
    prefill = prefill[: prefill.index("function stillActiveText(")]
    head = "document.addEventListener('input', (ev) => {"
    handler = script[script.index(head) + len(head) :]
    handler = handler[: handler.index("\n});")]
    program = (
        "let S = null, addressDraft = '', folderDraft = '', portsPrefilled = null, portsProposed = null;\n"
        f"{prefill}\n"
        f"function onInput(ev) {{{handler}\n}}\n"
        f"const steps = {json.dumps(steps)};\n"
        "const out = [];\n"
        "for (const [kind, value] of steps) {\n"
        "  if (kind === 'state') { S = { ports_opening: value }; prefillAddress(); }\n"
        "  else onInput({ target: { id: 'f-address', value } });\n"
        "  out.push(addressDraft);\n"
        "}\n"
        "process.stdout.write(JSON.stringify(out));\n"
    )
    node = shutil.which("node")
    assert node is not None
    done = subprocess.run(
        [node, "-e", program], capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    return json.loads(done.stdout)


def test_p9f2_prefill_marks_a_proposal_only_when_it_filled_an_empty_field():
    """Item 7 : une saisie de l'hôte, même égale à l'adresse rapportée, survit à l'expiration."""
    script = ui_script()
    _, prefill, _ = lobby_ports_ui(script)
    head = "document.addEventListener('input', (ev) => {"
    handler = script[script.index(head) :]
    handler = handler[: handler.index("\n});")]
    # La provenance n'est posée que là où le champ vide vient d'être rempli, et toute saisie la retire.
    filled = prefill[prefill.index("if (addressDraft !== '') return;") :]
    assert filled.index("addressDraft = po.address;") < filled.index("portsProposed = po.address;")
    assert "if (ev.target.id === 'f-address') addressDraft = ev.target.value;" in handler
    assert "if (ev.target.id === 'f-address') portsProposed = null;" in handler
    if shutil.which("node") is None:
        return
    mapped = {"status": "mapped", "address": "5.6.7.8", "expires_at": 1000}
    expired = {"status": "no_gateway", "expired": True}
    # Champ vide : la proposition le remplit, l'expiration la retire.
    assert _run_prefill(script, [("state", mapped), ("state", expired)]) == ["5.6.7.8", ""]
    # Adresse déjà tapée par l'hôte, identique à celle du routeur : elle survit à l'expiration.
    assert _run_prefill(script, [("type", "5.6.7.8"), ("state", mapped), ("state", expired)]) == [
        "5.6.7.8",
        "5.6.7.8",
        "5.6.7.8",
    ]
    # Proposition reprise par l'hôte (effacée puis retapée) : ce n'est plus une proposition.
    steps = [("state", mapped), ("type", "5.6.7."), ("type", "5.6.7.8"), ("state", expired)]
    assert _run_prefill(script, steps) == ["5.6.7.8", "5.6.7.", "5.6.7.8", "5.6.7.8"]
    # Une autre saisie de l'hôte n'est jamais remplacée par la proposition.
    assert _run_prefill(script, [("type", "198.51.100.9"), ("state", mapped)]) == ["198.51.100.9"] * 2


def test_p9f1_m2_still_active_mappings_are_named_after_a_failure():
    """M2 : les couples `still_active` d'un échec sont nommés, leur fermeture non confirmée."""
    script = ui_script()
    block, _, _ = lobby_ports_ui(script)
    failed = block[block.index("['no_gateway', 'refused', 'invalid_config'].includes(po.status)") :]
    failed = failed[: failed.index("} else if")]
    assert "${stillActiveText(po)}" in failed
    still = script[script.index("function stillActiveText(") : script.index("function portsBlock()")]
    assert "(po.still_active || []).map((p) => `${p.port}/${p.protocol}`).join(', ')" in still
    assert "if (!still) return '';" in still
    assert "${esc(still)}" in still and "their removal was not confirmed" in still


def phase2_ui_script() -> str | None:
    """`ui/app.js` a la base de la phase 2 (`3b5f407`), ou `None` sans historique git."""
    try:
        out = subprocess.run(
            ["git", "show", "3b5f407:ui/app.js"],
            cwd=UI_DIR.parent,
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.decode("utf-8")


def test_phase3_ac29_added_ui_lines_are_english():
    script = ui_script()
    block, prefill, _ = lobby_ports_ui(script)
    ports = script[script.index("// ---------------------------------------------------------------- ports") :]
    ports = ports[: ports.index("// Tout vient de `invite`")]
    forbidden = re.compile(r"[éèàç]|adresse|ouvrir|échec", re.IGNORECASE)

    base = phase2_ui_script()
    if base is None:
        # Sans historique, au moins le code propre a la phase.
        added = ports.splitlines()
    else:
        before = set(base.splitlines())
        # P9F5 : `Ouvrir PZ` n'a gagné que son attribut `disabled`, pas de texte nouveau.
        unchanged_text = (" ${guestHere ? '' : 'disabled'}", "")
        added = [
            line
            for line in script.splitlines()
            if line not in before and line.replace(*unchanged_text) not in before
        ]
        assert all(line in added for line in block.splitlines() if line.strip() and line not in before)
        assert any("data-action=\"open-ports\"" in line for line in added)
    assert added
    assert [line for line in added if forbidden.search(line)] == []


def test_ui_only_calls_routes_of_the_service():
    routes = set(re.findall(r"'(/api/[a-z/-]+)'", ui_script()))

    assert {QUIT_ROUTE, *WRITE_ROUTES, "/api/setup", "/api/invite/address"} <= routes
    source = inspect.getsource(api_module)
    assert [route for route in routes if f'"{route}"' not in source] == []


def test_quit_button_reaches_the_quit_route_and_its_end_screen():
    script = ui_script()
    page = (UI_DIR / "index.html").read_text("utf-8")

    assert re.search(r'<button[^>]*data-action="quit"[^>]*>Quit</button>', page)
    assert "if (a === 'quit') { return quit(); }" in script
    assert f"await api('{QUIT_ROUTE}', {{}})" in script
    assert "if (quitting) return renderQuit();" in script
    assert "PZ Duel has stopped" in script


# -- P9F5 : le lobby ne confond plus les deux secrets, et `Ouvrir PZ` attend l'invité ---------

LAUNCHER_CODE = "0123456789abcdef"
GUEST_PASSWORD = "mot-invite-42"


def _without_code(invite: dict) -> dict:
    """L'invitation du défaut (P9F18) : le service n'y met ni code ni texte du code."""
    return {key: value for key, value in invite.items() if not key.startswith("launcher_code")}


def _render_invite(
    players: dict,
    invite: dict | None = None,
    mode: str = "real",
    qr_open: bool = False,
    code: bool = True,
    start: dict | None = None,
) -> str:
    """Rend `inviteCard()` de `ui/app.js` sous Node, avec un état de lobby réel.

    `code` faux : l'invitation est celle d'un duel lancé sans le code du lanceur (P9F18).
    """
    script = ui_script()
    esc = script[script.index("const esc = ") : script.index("const durLabel")]
    constants = script[
        script.index("const LAUNCHER_CODE_LABEL") : script.index("// Tout vient de `invite`")
    ]
    # P9F13 : l'action primaire se décide juste avant la carte.
    card = script[script.index("const DUEL_STARTING") : script.index("function renderLive()")]
    invite = {
        "ip": "192.168.1.20",
        "port": 17271,
        "password": GUEST_PASSWORD,
        "code": "PZ-1234",
        "address": "192.168.1.20",
        "launcher_code": LAUNCHER_CODE,
        "launcher_code_text": "Read this code aloud to your guest.",
        "needs_address": False,
        **(invite or {}),
    }
    if not code:
        invite = _without_code(invite)
    state = {
        "mode": mode,
        "invite": invite,
        "players": players,
        "start": start or {},
        "config": {"host_address": "127.0.0.1:17261", "host_password": "hote"},
    }
    program = (
        f"{esc}\n{constants}\n"
        f"let addressDraft = '', qrOpen = {json.dumps(qr_open)};\n"
        "const portsBlock = () => '', playedTable = () => '';\n"
        f"const S = {json.dumps(state)};\n"
        f"{card}\n"
        "process.stdout.write(inviteCard());\n"
    )
    node = shutil.which("node")
    assert node is not None, "node est requis pour rendre l'écran"
    # Node écrit en UTF-8 : décodé tel quel, pas avec l'encodage local (cp1252 sous Windows, P9F17).
    done = subprocess.run(
        [node, "-e", program], capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    return done.stdout


def _block(html: str, block_id: str) -> str:
    """Le bloc `block_id`, jusqu'au bloc suivant : un autre secret, la phrase ou les boutons."""
    start = html.index(f'id="{block_id}"')
    ends = [html.find(mark, start + 1) for mark in ('class="secret"', 'class="notice"', 'class="actions"')]
    return html[start : min(end for end in ends if end != -1)]


def _plain(html: str) -> str:
    return html.replace("&#39;", "'").replace("&quot;", '"')


def test_p9f5_c5_two_secrets_two_blocks_two_labels():
    """C5 : le code du lanceur et le mot de passe du serveur, chacun dans son bloc, sous son
    propre libellé, et une phrase qui dit que l'un n'est pas l'autre.

    Mutation : remettre le mot de passe sous le code (un seul bloc), ou un libellé du code qui
    dit « password » / « mot de passe », fait échouer ce test.
    """
    html = _plain(_render_invite({"A": None, "B": None}))
    code_block, password_block = _block(html, "launcher-code"), _block(html, "server-password")

    assert LAUNCHER_CODE in code_block and GUEST_PASSWORD not in code_block
    assert GUEST_PASSWORD in password_block and LAUNCHER_CODE not in password_block
    code_label = code_block.split('<p class="hint">')[1].split("</p>")[0]
    password_label = password_block.split('<p class="hint">')[1].split("</p>")[0]
    assert code_label != password_label
    assert code_label.startswith("Launcher code:") and "read it aloud" in code_label
    assert password_label.startswith("Server password:") and "by hand" in password_label
    for word in ("password", "mot de passe"):
        assert word not in code_label.lower()
    assert "The launcher code is not the server password" in html
    # Le mot de passe de l'invité ne s'affiche plus en évidence : seul le code est en gras.
    assert f"<b>{GUEST_PASSWORD}</b>" not in html
    assert f"<b>{LAUNCHER_CODE}</b>" in code_block


def test_p9f5_c5_readmes_say_the_code_is_not_the_password():
    for name, sentence in (
        ("README.md", "The launcher code is not the server password"),
        ("README.fr.md", "The launcher code is not the server password"),
        ("README.fr.md", "Le code du lanceur n'est pas le mot de passe du"),
    ):
        text = (UI_DIR.parent / name).read_text("utf-8")
        assert sentence in text, name


def test_p13_ready_is_enabled_without_a_connected_guest():
    for players in ({"A": None, "B": None}, {"A": None, "B": "dupont"}):
        html = _plain(_render_invite(players))
        button = _primary(html)
        assert '>Ready</button>' in button and "disabled" not in button
        assert "unlocks as soon as your opponent" not in html


def test_p9f7_lobby_says_not_public_and_warning_before_the_button_and_shows_the_mapping():
    """Mutation : retirer `${before}` du bloc — l'annonce CGNAT ne précède plus le bouton ;
    ou `portsMapping` sans `->` — la correspondance externe -> interne disparaît."""
    script = ui_script()
    block, _, _ = lobby_ports_ui(script)
    template = block[block.index("return `<div class=\"ports") :]
    assert template.index("${before}") < template.index('data-action="open-ports"')
    assert "po.not_public" in block and "po.warning" in block
    mapped = block[block.index("if (po.status === 'mapped')") : block.index("} else if")]
    assert "portsMapping(po.ports)" in mapped and "po.first_refused" in mapped
    mapping = script[script.index("function portsMapping(") : script.index("function leaseText(")]
    assert "`${p.port} -> ${p.internal}/${p.protocol}`" in mapping
    node = shutil.which("node")
    if node is None:
        return
    program = (
        f"{mapping}\n"
        "process.stdout.write(portsMapping([{port: 49271, protocol: 'UDP', internal: 17271},"
        " {port: 49280, protocol: 'TCP', internal: 49280}, {port: 1, protocol: 'TCP'}]));"
    )
    done = subprocess.run(
        [node, "-e", program], capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    assert done.stdout == "49271 -> 17271/UDP, 49280/TCP, 1/TCP"


# -- P9F13 : un lobby lisible — l'action, le code du lanceur en gros, le lien, le QR replié ---------

INVITE_TOKEN = "PZ-9876"
INVITE_LINK = "http://192.168.1.20:17280/join/abcdef"
FULL_INVITE = {"code": INVITE_TOKEN, "link": INVITE_LINK, "qr_text": INVITE_LINK}


def test_p9f13_invitation_token_is_not_rendered():
    """Le jeton d'invitation ressemblait au code du lanceur : il ne s'affiche plus.

    Mutation : remettre `<div class="code">${esc(inv.code || '')}</div>` dans `inviteCard`.
    """
    for players in ({"A": None, "B": None}, {"A": None, "B": "dupont"}):
        html = _render_invite(players, FULL_INVITE)
        assert INVITE_TOKEN not in html
        assert 'class="code"' not in html
        assert LAUNCHER_CODE in html


def test_p9f13_launcher_code_comes_before_the_link():
    """Ordre d'usage : action primaire, code du lanceur, lien, QR replié.

    Mutation : remonter le bloc `id="zone-send"` (lien, Copy link) au-dessus de `id="launcher-code"`.
    """
    html = _render_invite({"A": None, "B": None}, FULL_INVITE)
    action = html.index('data-action="open-game"')
    code = html.index(f"<b>{LAUNCHER_CODE}</b>")
    link = html.index(INVITE_LINK)
    copy_link = html.index('data-action="copy-link"')
    fold = html.index('id="qr-fold"')
    assert action < code < link < copy_link < fold
    # Le code est en gros, monospace et copiable d'un clic.
    assert f'class="big-code" title="Click to copy" data-action="copy-code"><b>{LAUNCHER_CODE}</b>' in html
    script = ui_script()
    assert "if (a === 'copy-code') { return copy(S.invite.launcher_code); }" in script
    css = (UI_DIR / "style.css").read_text("utf-8")
    big = css[css.index(".big-code {") :]
    big = big[: big.index("}")]
    assert "monospace" in big and "user-select: all" in big


def test_p9f13_qr_is_folded_in_a_closed_details():
    """Le QR ne sert qu'à un téléphone : replié, fermé par défaut, hors du flux principal.

    Mutation : retirer le `<details>` autour de `<div class="qr" id="qr">`, ou le rendre `open`
    d'office.
    """
    html = _render_invite({"A": None, "B": None}, FULL_INVITE)
    (opening,) = re.findall(r'<details class="qr-fold" id="qr-fold"[^>]*>', html)
    assert "open" not in opening
    start = html.index(opening)
    end = html.index("</details>", start)
    assert html.count('id="qr"') == 1
    assert start < html.index('id="qr"') < end
    assert "Show the QR code (phone)" in html[start:end]
    # Ouvert par l'hôte, il le reste d'un rendu à l'autre.
    reopened = _render_invite({"A": None, "B": None}, FULL_INVITE, qr_open=True)
    (opening,) = re.findall(r'<details class="qr-fold" id="qr-fold"[^>]*>', reopened)
    assert "open" in opening
    script = ui_script()
    assert "if (ev.target.id === 'qr-fold') qrOpen = ev.target.open;" in script
    # La phrase qui envoyait scanner le QR a disparu.
    assert "scanner le QR" not in script


def _primary(html: str) -> str:
    (button,) = re.findall(r'<button class="primary[^"]*"[^>]*>[^<]*</button>', html)
    return button


def test_p9f13_one_primary_action_whose_label_follows_the_lobby():
    """One first, accented action follows service readiness/go, independently of presence."""
    cases = (
        ({}, "Ready", False, None),
        ({"explicit_ready": {"A": True, "B": False}}, "Waiting for opponent readiness", True,
         "Your readiness is recorded"),
        ({"explicit_ready": {"A": True, "B": True}, "go": "common-go"}, "Starting the game", True,
         "Common go issued"),
    )
    for start, label, disabled, reason in cases:
        for players in ({"A": None, "B": None}, {"A": "hote", "B": "dupont"}):
            html = _plain(_render_invite(players, FULL_INVITE, start=start))
            button = _primary(html)
            assert f">{label}</button>" in button
            assert ("disabled" in button) is disabled
            assert html.index(button) == html.index("<button")
            if reason:
                after = html[html.index(button) : html.index('id="launcher-code"')]
                assert reason in after
    mock = _render_invite({"A": None, "B": None}, FULL_INVITE, mode="mock")
    _primary(mock)
    assert 'class="ghost" data-action="simulate"' in mock


# -- P9F14 : mode arbitre — deux invitations, aucun bouton pour jouer ici ---------------------------

HOST_PASSWORD = "mot-hote-77"
LAUNCHER_CODE_A = "fedcba9876543210"


def _render_referee(players: dict, scope: dict | None = None, code: bool = True) -> str:
    """Rend `inviteCard()` d'un lobby arbitre réel sous Node : la carte bascule sur `refereeCard`."""
    script = ui_script()
    esc = script[script.index("const esc = ") : script.index("const durLabel")]
    constants = script[
        script.index("const LAUNCHER_CODE_LABEL") : script.index("// Tout vient de `invite`")
    ]
    card = script[script.index("const DUEL_STARTING") : script.index("function renderLive()")]
    start_view = script[script.index("const START_WARNING") : script.index("// P9F22:")]
    referee = script[script.index("const REFEREE_WAIT") : script.index("function renderOver()")]
    side_b = {
        "ip": "192.168.1.20", "port": 17271, "password": GUEST_PASSWORD, "address": "192.168.1.20",
        "launcher_code": LAUNCHER_CODE, "launcher_code_text": "Read this code aloud.",
        "needs_address": False, "link": INVITE_LINK, "qr_text": INVITE_LINK, "side": "B",
    }
    side_a = {
        **side_b, "port": 17261, "password": HOST_PASSWORD, "launcher_code": LAUNCHER_CODE_A,
        "link": INVITE_LINK + "-a", "qr_text": INVITE_LINK + "-a", "side": "A",
    }
    for side, text in (scope or {}).items():
        (side_a if side == "A" else side_b)["scope_text"] = text
    if not code:
        side_a, side_b = _without_code(side_a), _without_code(side_b)
    state = {
        "mode": "real",
        "invite": {**side_b, "A": side_a},
        "players": players,
        "config": {"mode": "referee", "host_address": "127.0.0.1:17261", "host_password": HOST_PASSWORD},
    }
    program = (
        f"{esc}\n{constants}\n"
        "let addressDraft = '', qrOpen = false; const qrOpenSides = {};\n"
        "const portsBlock = () => '', playedTable = () => '';\n"
        f"const S = {json.dumps(state)};\n"
        f"{start_view}\n{card}\n{referee}\n"
        "process.stdout.write(inviteCard());\n"
    )
    node = shutil.which("node")
    assert node is not None, "node est requis pour rendre l'écran"
    done = subprocess.run(
        [node, "-e", program], capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    return _plain(done.stdout)


def test_p9f14_referee_lobby_shows_two_invitations_and_no_game_button():
    """Mutation : retirer `if (S.config && S.config.mode === 'referee') return refereeCard();` —
    le lobby arbitre montre « Open the game » et une seule invitation, sans le code de A."""
    for players in ({"A": None, "B": None}, {"A": "durand", "B": "dupont"}):
        html = _render_referee(players)
        assert 'data-action="open-game"' not in html
        assert "Nobody plays on this computer" in html
        code_a, code_b = _block(html, "launcher-code-A"), _block(html, "launcher-code-B")
        assert LAUNCHER_CODE_A in code_a and LAUNCHER_CODE not in code_a
        assert LAUNCHER_CODE in code_b and LAUNCHER_CODE_A not in code_b
        password_a, password_b = _block(html, "server-password-A"), _block(html, "server-password-B")
        assert HOST_PASSWORD in password_a and GUEST_PASSWORD not in password_a
        assert GUEST_PASSWORD in password_b and HOST_PASSWORD not in password_b
        assert 'data-action="save-launcher" data-side="A"' in html
        assert 'data-action="save-launcher" data-side="B"' in html
        # L'accès « à garder pour toi » du mode hôte n'existe pas : A le reçoit dans son invitation.
        assert "Ton acc" not in html


def test_p9f14_r1_a2_each_side_shows_its_own_ports_to_forward():
    """Revue P9F14 A2. Mutation : la carte arbitre ne rend que `inv.scope_text` (celui de B) —
    les ports à rediriger pour A ne s'affichent nulle part."""
    scope = {
        "A": "forward 49261 to 17261 (UDP), 49262 to 17262 (UDP), 49270 to 17282 (TCP)",
        "B": "forward 49271 to 17271 (UDP), 49272 to 17272 (UDP), 49280 to 17281 (TCP)",
    }
    html = _render_referee({"A": None, "B": None}, scope)
    side_a, side_b = _block(html, "scope-A"), _block(html, "scope-B")
    assert scope["A"] in side_a and scope["B"] not in side_a
    assert scope["B"] in side_b and scope["A"] not in side_b
    assert html.count(scope["B"]) == 1


def test_p9f14_start_carries_the_chosen_play_mode():
    """Le choix « qui joue » part dans le corps du `start` ; l'hôte reste le défaut."""
    script = ui_script()
    config = script[script.index("function renderConfig()") : script.index("function stepsList()")]
    assert '<option value="host"' in config and '<option value="referee"' in config
    assert "Me and a guest" in config and "Two guests" in config
    assert "$('#f-players').onchange = (e) => { draft.mode = e.target.value; };" in config
    assert "mode: 'host'," in script[script.index("function newDraft()") : script.index("const canLaunch")]
    start = script[script.index("if (a === 'start') {") :]
    assert "mode: draft.mode," in start[: start.index("});")]
    assert "await fetch(`/api/invite/launcher?side=${side}`)" in script


# -- P9F18 : le code du lanceur est une option, éteinte par défaut -----------------------------

CHECKBOX_LABEL = "Check the launcher code (paranoid)"
# AC29 : tout texte ajouté à l'interface est en anglais ; c'est la phrase de l'étape, traduite.
FILE_WARNING = (
    "This file contains the server password: send it through a private channel, "
    "and delete it after the game."
)


def test_p9f18_start_screen_sends_launcher_check_unchecked_by_default():
    """Une case, à côté de « qui joue », décochée ; son état part dans le corps du `start`.

    Mutation : retirer `launcher_check: draft.launcherCheck === true,` du corps du `start` —
    cocher la case ne change plus rien ; ou `launcherCheck: true` dans `newDraft` — le code
    redevient le défaut.
    """
    script = ui_script()
    config = script[script.index("function renderConfig()") : script.index("function stepsList()")]
    box = config[config.index('id="launcher-check"') :]
    box = box[: box.index("</label>")]
    assert '<input type="checkbox" id="f-launcher-check" ${draft.launcherCheck ? \'checked\' : \'\'}>' in box
    assert f"<span>{CHECKBOX_LABEL}</span>" in box
    # Une ligne, une phrase : le libellé, et ce que la case protège.
    assert box.count("<span>") == 1 and box.count('<small class="help">') == 1
    assert config.index('id="f-players"') < config.index('id="launcher-check"') < config.index('id="f-pseudo"')
    assert "$('#f-launcher-check').onchange = (e) => { draft.launcherCheck = e.target.checked; };" in config
    draft = script[script.index("function newDraft()") : script.index("const canLaunch")]
    assert "launcherCheck: false," in draft
    start = script[script.index("if (a === 'start') {") :]
    assert "launcher_check: draft.launcherCheck === true," in start[: start.index("});")]
    help_line = next(line for line in script.splitlines() if line.startswith("const LAUNCHER_CHECK_HELP"))
    assert "file replaced" in help_line and help_line.count(". ") <= 1
    # L'écran ne promet plus un code à lire quand il n'y en a pas par défaut.
    assert "types the code you read aloud" not in config


def test_p9f18_lobby_without_code_shows_one_sentence_and_no_big_code():
    """Sans `launcher_code` : le lien, « Copy link », le `.bat` à enregistrer, le mot de passe
    serveur, et une phrase unique à la place des avertissements sur le code.

    Mutation : rendre le bloc `launcher-code` sans condition, ou retirer `LAUNCHER_FILE_WARNING`
    de `sendZone` — le lobby montre un code vide, ou ne dit plus que le fichier porte le mot
    de passe.
    """
    html = _plain(_render_invite({"A": None, "B": None}, FULL_INVITE, code=False))

    assert 'id="launcher-code"' not in html and "big-code" not in html
    assert 'data-action="copy-code"' not in html
    for gone in ("Launcher code", "read it aloud", "not the server password", "same message as the code"):
        assert gone not in html, gone
    assert html.count(FILE_WARNING) == 1
    assert f'<p class="notice" id="launcher-file-warning">{FILE_WARNING}</p>' in html
    link = html.index(INVITE_LINK)
    assert html.index(FILE_WARNING) < link < html.index('data-action="copy-link"')
    assert 'data-action="save-launcher"' in html
    password = _block(html, "server-password")
    assert GUEST_PASSWORD in password and "by hand" in password

    # Avec le code, rien ne change : le gros code, ses avertissements, et pas cette phrase.
    checked = _plain(_render_invite({"A": None, "B": None}, FULL_INVITE))
    assert FILE_WARNING not in checked
    assert f"<b>{LAUNCHER_CODE}</b>" in checked and "same message as the code" in checked
    # Sans lanceur à envoyer (duel simulé), la phrase n'a pas d'objet.
    mock = _plain(_render_invite({"A": None, "B": None}, mode="mock", code=False))
    assert FILE_WARNING not in mock


def test_p9f18_referee_lobby_without_code_warns_once_per_side():
    """Mutation : `sendZone` oublié dans `refereeSide` — le lobby arbitre garde la consigne
    « never in the same message as the code » pour un code qui n'existe pas.

    Revue P9F18 A1. Mutation : rendre `TWO_SECRETS_TEXT` sans condition dans `refereeCard` — le
    lobby arbitre par défaut demande de taper dans le lanceur un code qui n'existe pas."""
    html = _render_referee({"A": None, "B": None}, code=False)

    assert "launcher-code-" not in html and "big-code" not in html
    assert "same message as the code" not in html
    assert "not the server password" not in html and "type the code" not in html
    # Avec le code, la consigne reste, une seule fois pour les deux invitations.
    assert _render_referee({"A": None, "B": None}).count("The launcher code is not the server password") == 1
    assert html.count(FILE_WARNING) == 2
    for side in ("A", "B"):
        assert f'id="launcher-file-warning-{side}">{FILE_WARNING}' in html
        assert f'data-action="save-launcher" data-side="{side}"' in html
    assert HOST_PASSWORD in _block(html, "server-password-A")
    assert FILE_WARNING not in _render_referee({"A": None, "B": None})


def test_p9f18_docs_say_the_code_is_off_and_what_is_lost():
    """Les trois documents disent : éteint par défaut, ce qu'il protège, ce qu'il ne protège pas,
    comment l'allumer — et sans formule rassurante : un fichier remplacé, code éteint, s'exécute.

    Mutation : retirer de l'un d'eux la phrase « un fichier remplacé s'exécute » (« A replaced
    file runs »), ou la façon d'allumer l'option.
    """
    root = UI_DIR.parent
    expected = {
        "README.md": (
            "**off by default**",
            "**A replaced file runs**",
            "an **intercepted** link or file",
            "can start the game and connect",
            '`"launcher_check": true`',
            CHECKBOX_LABEL,
            "delete it after the game",
        ),
        "README.fr.md": (
            "**éteint par défaut**",
            "**Un fichier remplacé s'exécute**",
            "un lien ou un fichier **intercepté**",
            "lancer le jeu et se connecter",
            '`"launcher_check": true`',
            CHECKBOX_LABEL,
            "supprimez-le après la partie",
        ),
        "docs/campaigns/phase3/limites-connues.md": (
            "**faux par défaut**",
            "**Un fichier remplacé s'exécute.**",
            "**un lien ou un fichier intercepté reste utilisable**",
            "lancer le jeu et à se connecter",
            "`launcher_check`",
        ),
    }
    for name, sentences in expected.items():
        text = " ".join((root / name).read_text("utf-8").split())
        for sentence in sentences:
            assert sentence in text, (name, sentence)


# -- P9F15 : réglages servis par le service, rendus à plat ------------------------------------


def _render_settings_panel(catalog: dict) -> str:
    """Rend `settingsPanel()` de `ui/app.js` sous Node, sur le catalogue du vrai service."""
    script = ui_script()
    esc = script[script.index("const esc = ") :]
    esc = esc[: esc.index("));\n") + 4]
    panel = script[script.index("function catalogDefaults()") : script.index("async function loadCatalog(")]
    panel += script[script.index("const fieldId = ") : script.index("// An empty or unreadable box")]
    panel += script[script.index("function settingsPanel()") :]
    panel = panel[: panel.index("\n}\n", panel.index("function settingsPanel()")) + 3]
    program = (
        f"{esc}\n{panel}\n"
        f"const catalog = {json.dumps(catalog)};\n"
        "const catalogLoading = false; const draft = { settings: catalogDefaults() };\n"
        "process.stdout.write(settingsPanel());\n"
    )
    node = shutil.which("node")
    assert node is not None
    # Node écrit en UTF-8 ; sans `encoding`, `text=True` décode avec l'encodage local (cp1252 sous
    # Windows) et « Règles » devient « RÃ¨gles » : `index` ne le trouve plus (P9F17).
    done = subprocess.run(
        [node, "-e", program], capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    return done.stdout


def test_p9f15_settings_panel_is_flat_and_built_from_the_served_catalog():
    """Deux blocs à plat, un contrôle par champ du catalogue, aucun `<details>`, le bouton de remise.

    Mutation : un champ retiré du rendu (`settingControl` qui saute les booléens) ou un bloc
    replié dans `<details>` échoue.
    """
    if shutil.which("node") is None:
        pytest.skip("node absent")
    catalog = Engine("mock").settings_catalog()
    html = _render_settings_panel(catalog)
    assert "<details" not in html
    assert [g["label"] for g in catalog["groups"]] == ["Monde", "Règles"]
    assert html.index(">Monde</h3>") < html.index(">Règles</h3>")
    for field in catalog["fields"]:
        assert esc_html(field["label"]) in html, field["key"]
    assert html.count('type="checkbox"') == sum(f["type"] == "bool" for f in catalog["fields"])
    weapon = re.search(r'<select id="set-start_weapon">(.*?)</select>', html, re.S)
    assert weapon and '<option value="none" selected>Aucune</option>' in weapon.group()
    assert '<option value="Base.Crowbar" ' in weapon.group()
    vehicle = re.search(r'<input id="set-count_vehicle_kills" type="checkbox"[^>]*>', html)
    assert vehicle and "checked" not in vehicle.group()
    assert 'id="set-pop_distance-0"' in html and 'id="set-pop_distance-1"' in html
    assert 'data-action="settings-defaults"' in html and "Valeurs par défaut" in html


def test_p9f17_ui_script_reads_a_crlf_checkout_as_lf(tmp_path):
    """Un `app.js` extrait en CRLF se découpe comme sous Linux.

    Mutation : `ui_script()` lisant sans traduire les fins de ligne (`read_bytes().decode()`)
    garde les `\r` et `"));\n"` devient introuvable. `read_text` brut, lui, ne fait pas tomber ce
    test : le mode texte de Python traduit déjà `\r\n` ; le `.replace` est une ceinture en plus.
    """
    real = (UI_DIR / "app.js").read_bytes().replace(b"\r\n", b"\n")
    (tmp_path / "app.js").write_bytes(real.replace(b"\n", b"\r\n"))
    assert b"\r\n" in (tmp_path / "app.js").read_bytes()

    script = ui_script(tmp_path)

    assert "\r" not in script
    esc = script[script.index("const esc = ") :]
    assert esc.index("));\n") > 0
    assert script == real.decode("utf-8")


def test_p9f17_settings_panel_survives_a_windows_locale(monkeypatch):
    """Sous un encodage local cp1252 (runner Windows), le rendu Node garde ses accents.

    Mutation : `encoding="utf-8"` retiré de `_render_settings_panel` (retour à `text=True`) fait
    décoder la sortie en cp1252, « >Règles</h3> » devient « >RÃ¨gles</h3> » et `index` lève
    `ValueError: substring not found` — l'erreur de la CI Windows.
    """
    if shutil.which("node") is None:
        pytest.skip("node absent")
    monkeypatch.setattr(subprocess, "_text_encoding", lambda: "cp1252")

    html = _render_settings_panel(Engine("mock").settings_catalog())

    assert ">Règles</h3>" in html and "Valeurs par défaut" in html


def esc_html(text: str) -> str:
    return text.replace("&", "&amp;").replace("'", "&#39;").replace('"', "&quot;")


def test_p9f15_start_sends_the_settings_and_no_loose_duration():
    """Le départ envoie `settings` tels que saisis ; plus de `duration_s` ni `day_length` à part.

    Mutation : l'ancien payload (`duration_s: draft.duration_s`) revient, ou `settings` est oublié.
    """
    script = ui_script()
    start = script[script.index("if (a === 'start') {") :]
    start = start[: start.index("\n  }\n")]
    assert "start.settings = draft.settings;" in start
    assert "duration_s" not in start and "day_length" not in start
    assert "'/api/settings'" in script or "'/api/settings' +" in script


# -- Écran de fin : le vainqueur est celui que dit l'arbitre, nommé par son pseudo -------------


def _verdict(state: dict) -> dict:
    """Rend `matchVerdict(state)` de `ui/app.js` sous Node."""
    script = ui_script()
    code = script[script.index("const sideName = ") : script.index("function renderOver()")]
    node = shutil.which("node")
    assert node is not None, "node est requis pour rendre l'écran"
    program = f"{code}\nprocess.stdout.write(JSON.stringify(matchVerdict({json.dumps(state)})));\n"
    done = subprocess.run(
        [node, "-e", program], capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    return json.loads(done.stdout)


PSEUDOS = {"A": "durand", "B": "naylo"}


def test_result_screen_names_the_referee_winner_not_the_best_score():
    """Mort subite : le mort perd, même devant au score.

    Mutation : relire le vainqueur sur `score` (`a > b ? 'A' : 'B'`) — `durand`, mort, gagnerait.
    """
    result = {"outcome": "death", "winner": "B", "reason": "mort subite du camp A"}
    verdict = _verdict({"players": PSEUDOS, "score": {"A": 57, "B": 48}, "result": result})

    assert verdict["winner"] == "B"
    assert verdict["title"] == "naylo wins"
    assert verdict["why"] == "durand died: sudden death."
    assert verdict["detail"] == "mort subite du camp A"


@pytest.mark.parametrize(
    ("result", "title", "why"),
    [
        ({"outcome": "win", "winner": "A", "reason": "r"}, "durand wins", "Time is up: best score."),
        ({"outcome": "draw", "winner": None, "reason": "r"}, "Draw", "Time is up: same score."),
        (
            {"outcome": "forfeit", "winner": "A", "reason": "r"},
            "durand wins",
            "naylo left the game for too long.",
        ),
        (
            {"outcome": "invalidated", "winner": None, "reason": "r"},
            "No winner",
            "This match does not count.",
        ),
    ],
)
def test_result_screen_says_each_outcome_in_plain_words(result, title, why):
    """Mutation : rendre `'Draw'` pour tout résultat sans vainqueur — un match invalidé
    s'afficherait comme une égalité."""
    verdict = _verdict({"players": PSEUDOS, "score": {"A": 3, "B": 3}, "result": result})

    assert (verdict["title"], verdict["why"]) == (title, why)


def test_result_screen_without_a_result_falls_back_on_the_score():
    """Le mode simulé ne rend pas de `result` : le score tranche, sans pseudo s'il manque."""
    state = {"players": {"A": None, "B": None}, "score": {"A": 1, "B": 4}, "result": None}

    assert _verdict(state)["title"] == "Player B wins"
    assert _verdict({**state, "score": {"A": 2, "B": 2}})["title"] == "Draw"


def test_result_screen_is_built_from_the_verdict():
    """Mutation : remettre `a > b ? 'victoire de A'` dans `renderOver`."""
    script = ui_script()
    over = script[script.index("function renderOver()") : script.index("function renderError()")]

    assert "const verdict = matchVerdict(S);" in over
    assert "${esc(verdict.title)}" in over and "verdict.why" in over
    assert "victoire" not in script


def test_config_screen_lists_no_mod_that_does_not_exist():
    """`duelhud ✓` était écrit en dur : ce mod n'existe pas, la page ne l'annonce plus.

    Mutation : remettre la ligne « Mods requis » de `renderConfig`.
    """
    assert "duelhud" not in ui_script()


# -- Fil du match : des phrases avec les pseudos, pas des noms de commandes --------------------


def _feed(events: list[dict], players: dict) -> list[str]:
    """Rend `feedText` de `ui/app.js` sous Node pour chaque ligne du fil."""
    script = ui_script()
    code = script[script.index("const sideName = ") : script.index("const OUTCOME_WHY")]
    code += script[script.index("const FEED_COMMANDS") : script.index("const feedList")]
    node = shutil.which("node")
    assert node is not None, "node est requis pour rendre l'écran"
    program = (
        f"{code}\nconst state = {json.dumps({'players': players})};\n"
        f"process.stdout.write(JSON.stringify({json.dumps(events)}.map((e) => feedText(e, state))));\n"
    )
    done = subprocess.run(
        [node, "-e", program], capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    return json.loads(done.stdout)


def test_feed_says_what_happened_with_the_players_names():
    """Mutation : rendre `e.text` dans `feedText` — le fil redit `spawn_pop × 10 vers B`."""
    events = [
        {"text": "A : zombie_kill", "what": {"event": "zombie_kill", "by": "A"}},
        {"text": "spawn_pop × 10 vers B", "what": {"command": "spawn_pop", "to": "B", "n": 10}},
        {"text": "spawn_pop × 1 vers A", "what": {"command": "spawn_pop", "to": "A", "n": 1}},
        {"text": "supply_drop vers B", "what": {"command": "supply_drop", "to": "B"}},
        {"text": "B : player_death", "what": {"event": "player_death", "by": "B"}},
    ]

    assert _feed(events, PSEUDOS) == [
        "durand killed a zombie",
        "10 zombies sent to naylo",
        "1 zombie sent to durand",
        "Medical supplies requested for naylo",
        "naylo died",
    ]


def test_feed_keeps_the_service_text_for_a_fact_it_does_not_know():
    """Un atome ajouté au mod sans phrase ici reste visible, tel que le service l'écrit."""
    events = [
        {"text": "le duel commence"},
        {"text": "A : new_atom", "what": {"event": "new_atom", "by": "A"}},
        {"text": "new_cmd vers B", "what": {"command": "new_cmd", "to": "B"}},
    ]

    assert _feed(events, {"A": None, "B": None}) == ["le duel commence", "A : new_atom", "new_cmd vers B"]


def test_both_feeds_go_through_the_readable_text():
    """Mutation : remettre `esc(e.text)` dans le fil du match en cours ou de l'écran de fin."""
    script = ui_script()

    assert "esc(e.text)" not in script
    assert script.count("${feedList()}") == 2


# -- Le jargon est replié : la table jouée, le hash et la dérive ne sont pas pour le joueur ----


def _played_table(state: dict, fold_open: dict | None = None) -> str:
    """Rend `playedTable()` de `ui/app.js` sous Node."""
    script = ui_script()
    esc = script[script.index("const esc = ") : script.index("const durLabel")]
    code = script[script.index("function playedTable()") : script.index("// ------", script.index("function playedTable()"))]
    node = shutil.which("node")
    assert node is not None, "node est requis pour rendre l'écran"
    program = (
        f"{esc}\nconst foldOpen = {json.dumps(fold_open or {})};\n"
        f"const S = {json.dumps(state)};\n{code}\nprocess.stdout.write(playedTable());\n"
    )
    done = subprocess.run(
        [node, "-e", program], capture_output=True, encoding="utf-8", timeout=30, check=True
    )
    return done.stdout


TABLE_STATE = {
    "phase": "running",
    "capabilities": {
        "table": {"atoms": ["zombie_kill"], "rules": ["kill_baseline"]},
        "disabled_rules": [],
    },
    "config": {"rules_hash": "abc123"},
    "threats_per_min": 4.5,
    "clock": {"drift_s": 1.5},
}


def test_technical_lines_are_folded_and_closed_by_default():
    """Mutation : sortir les lignes du `<details>` — le lobby réaffiche atomes et hash au joueur."""
    html = _played_table(TABLE_STATE)
    fold = html[html.index("<details") : html.index("</details>")]

    assert '<details class="fold" id="fold-tech" >' in html
    for technical in ("zombie_kill", "kill_baseline", "abc123", "Threats per minute: 4.5", "Clock drift: 1.5 s"):
        assert technical in fold
        assert technical not in html.replace(fold, "")


def test_opened_fold_stays_open_across_renders():
    """`shell` réécrit la carte à chaque changement de score : le choix du spectateur tient.

    Mutation : retirer `foldOpen['fold-tech']` du gabarit — le pli se referme à chaque kill.
    """
    assert '<details class="fold" id="fold-tech" open>' in _played_table(TABLE_STATE, {"fold-tech": True})
    script = ui_script()
    assert (
        "if (ev.target.classList.contains('fold') && ev.target.id) foldOpen[ev.target.id] = ev.target.open;"
        in script
    )


def test_withdrawn_rule_is_said_outside_the_fold():
    """Une règle retirée change la partie : elle ne se cache pas dans les détails techniques."""
    state = json.loads(json.dumps(TABLE_STATE))
    state["capabilities"]["disabled_rules"] = ["hurt_supply"]
    html = _played_table(state)

    assert html.index("Rules withdrawn from this match: hurt_supply") < html.index("<details")


def test_drift_and_threats_only_show_while_the_match_runs():
    html = _played_table({**TABLE_STATE, "phase": "lobby"})

    assert "Clock drift" not in html and "Threats per minute" not in html
    assert _played_table({**TABLE_STATE, "capabilities": {}}) == ""


def test_config_screen_says_what_the_preset_does():
    """Le résumé du preset existait dans l'API sans être affiché nulle part.

    Mutation : retirer le bloc `preset-rules` de `renderConfig`.
    """
    script = ui_script()
    config = script[script.index("function renderConfig()") : script.index("function stepsList()")]

    assert 'id="preset-rules"' in config
    assert "p.summary.map((line) => `<li>${esc(line)}</li>`)" in config
    assert config.index('id="f-preset"') < config.index('id="preset-rules"') < config.index('id="f-players"')


def test_p13_start_polling_uses_published_cadence_and_serializes_requests():
    """The real poll loop schedules from the latest service state, including after errors."""
    node = shutil.which("node") or shutil.which("nodejs")
    assert node is not None, "node est requis pour rendre l'écran"
    script = ui_script().split("// ---------------------------------------------------------------- boot")[0]
    harness = r"""
const elements = new Map(), delays = [], cleared = [], pollIds = [], timers = new Map();
const document = {
  addEventListener() {},
  querySelector(sel) {
    if (!elements.has(sel)) elements.set(sel, {addEventListener() {}, dataset: {}});
    return elements.get(sel);
  },
};
let calls = 0, fail = false;
let response = {phase: 'lobby', start: {go_poll_s: 0.25}};
const fetch = async () => { calls++; if (fail) throw Error('offline'); return {json: async () => response}; };
let timerId = 0;
const setTimeout = (fn, delay) => {
  const id = ++timerId;
  timers.set(id, delay);
  if (fn === poll) { delays.push(delay); pollIds.push(id); }
  return id;
};
const clearTimeout = id => { cleared.push(id); timers.delete(id); };
""" + script + r"""
render = () => {};
prefillAddress = () => {};
refreshSetup = () => {};
(async () => {
  await Promise.all([poll(), poll(), poll()]);
  if (calls !== 1) throw Error('overlapping polls');
  response = {phase: 'lobby', start: {go_poll_s: 2}};
  await poll();
  fail = true;
  await poll();
  fail = false;
  response = {phase: 'idle', start: {go_poll_s: 2}};
  await poll();
  if (pollIds.slice(0, -1).some(id => !cleared.includes(id))) throw Error('stale poll timer');
  process.stdout.write(JSON.stringify({delays, active: [...timers.values()], calls}));
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
    done = subprocess.run([node], input=harness, capture_output=True, encoding="utf-8",
                          timeout=30, check=True)
    result = json.loads(done.stdout)
    assert result["delays"] == [250, 2000, 2000, 700]
    assert result["active"] == [700]
    assert result["calls"] == 4
    assert "setInterval(poll," not in ui_script()


@pytest.mark.parametrize("stall_at", ["headers", "body"])
@pytest.mark.parametrize("outcome", ["recover", "quit", "idle"])
def test_p13_stalled_state_read_times_out_and_releases_polling(stall_at, outcome):
    """A half-open state read is aborted, allowing recovery or shutdown detection."""
    node = shutil.which("node") or shutil.which("nodejs")
    assert node is not None, "node est requis pour rendre l'écran"
    script = ui_script().split("// ---------------------------------------------------------------- boot")[0]
    harness = r"""
const elements = new Map(), timers = new Map();
const document = {
  addEventListener() {},
  querySelector(sel) {
    if (!elements.has(sel)) elements.set(sel, {addEventListener() {}, dataset: {}});
    return elements.get(sel);
  },
};
let timerId = 0, calls = 0, active = 0, maxActive = 0, aborted = false, stall = true;
const setTimeout = (fn, delay) => {
  const id = ++timerId;
  timers.set(id, {fn, delay});
  return id;
};
const clearTimeout = id => timers.delete(id);
const fetch = async (path, options) => {
  if (path !== '/api/state') throw Error('unexpected request');
  calls++;
  maxActive = Math.max(maxActive, ++active);
  if (!stall) return {json: async () => {
    active--;
    return {phase: 'lobby', start: {go_poll_s: 0.1}};
  }};
  const pending = new Promise((resolve, reject) => {
    options.signal.addEventListener('abort', () => {
      aborted = true;
      active--;
      reject(Error('state read aborted'));
    }, {once: true});
  });
  return stallAt === 'headers' ? pending : {json: () => pending};
};
""" + script + f"\nconst stallAt = {json.dumps(stall_at)}, outcome = {json.dumps(outcome)};\n" + r"""
render = () => {};
prefillAddress = () => {};
refreshSetup = () => {};
(async () => {
  S = {phase: 'lobby', start: {go_poll_s: 0.25}};
  setupPhase = 'lobby';
  lastSeen = Date.now() - 2000;
  const previous = S, heartbeat = lastSeen;
  const reading = poll();
  await Promise.resolve();
  await Promise.resolve();
  await poll();
  if (calls !== 1 || !polling) throw Error('overlapping stalled polls');
  if (outcome === 'quit') quitting = true;
  if (outcome === 'idle') S.idle_quit = {armed: true, after_s: 1};
  const [id, timeout] = [...timers.entries()].find(([, timer]) => timer.fn !== poll) || [];
  if (!timeout || timeout.delay <= 0 || timeout.delay > 5000) throw Error('unbounded read');
  timers.delete(id);
  timeout.fn();
  await reading;
  if (!aborted || active || polling) throw Error('stalled request not released');
  if (S !== previous || lastSeen !== heartbeat) throw Error('failed read changed state');
  if (outcome !== 'recover') {
    if (!stopped || !quitting || timers.size) throw Error('shutdown not detected');
    if (idleStopped !== (outcome === 'idle')) throw Error('wrong shutdown reason');
    if (elements.get('#svc').textContent !== 'service stopped') throw Error('missing shutdown badge');
  } else {
    if (stopped || elements.get('#svc').textContent !== 'service injoignable') throw Error('missing failure badge');
    if (timers.size !== 1) throw Error('missing retry');
    const [retryId, retry] = [...timers.entries()][0];
    if (retry.fn !== poll || retry.delay !== 250) throw Error('wrong retry cadence');
    stall = false;
    timers.delete(retryId);
    await retry.fn();
    if (calls !== 2 || maxActive !== 1 || active) throw Error('retry was not serialized');
    if (S === previous || lastSeen <= heartbeat) throw Error('state did not recover');
    if (elements.get('#svc').textContent !== 'service : ok') throw Error('missing recovery badge');
    const remaining = [...timers.values()];
    if (remaining.length !== 1 || remaining[0].fn !== poll || remaining[0].delay !== 100)
      throw Error('recovery left stale timers');
  }
})().catch(err => {console.error(err); process.exitCode = 1;});
"""
    subprocess.run([node], input=harness, capture_output=True, encoding="utf-8",
                   timeout=30, check=True)


@pytest.mark.parametrize("play_mode", ["host", "referee"])
def test_p13_mock_lobby_does_not_invent_rematch_guidance(runtime, tmp_path, play_mode):
    from test_modes import FastClock, interrupt, wait_phase
    from test_phase3_p9f21 import render_lobbies

    engine = Engine("mock", runtime=runtime, clock=FastClock(), matches_dir=tmp_path / "matches")
    assert engine.action("start", {"preset": "demo", "mode": play_mode})[0]
    try:
        state = wait_phase(engine, "lobby")
        assert "rematch_note" not in state["invite"]
        [html] = render_lobbies([state])
        assert "rematch" not in html.lower()
    finally:
        interrupt(engine)


@pytest.mark.parametrize("play_mode", ["host", "referee"])
@pytest.mark.parametrize("mode", ["mock", "real"])
def test_p13_lobby_renders_only_the_service_rematch_note(play_mode, mode):
    from test_phase3_p9f21 import render_lobbies

    state = {"mode": mode, "config": {"mode": play_mode},
             "invite": {"rematch_note": "Service rematch guidance: <new> & current."}}
    [html] = render_lobbies([state])
    assert html.count("Service rematch guidance: &lt;new&gt; &amp; current.") == 1
    assert html.lower().count("rematch") == 1


def test_latest_preset_wins_and_preserves_world_choice():
    engine = Engine("mock")
    catalogs = {key: engine.settings_catalog(key) for key in ("duel_rapide", "demo", "hardcore")}
    program = r"""
const assert = require('node:assert/strict');
const pending = {}, fields = {}, handlers = {};
const document = {
  querySelector: id => fields[id] ??= {addEventListener() {}},
  addEventListener: (key, fn) => handlers[key] = fn,
  getElementById: () => null,
};
const localStorage = {getItem() {}, setItem() {}};
const fetch = path => new Promise(resolve => pending[path] = value => resolve({json: () => value}));
""" + ui_script().split("// ---------------------------------------------------------------- boot")[0] + r"""
(async () => {
  view = 'config';
  catalog = catalogs.duel_rapide;
  draft = newDraft();
  setup = {ok: true};
  renderConfig();
  const withOutfit = value => ({
    ...catalogs.duel_rapide,
    fields: catalogs.duel_rapide.fields.map(f => f.key === 'zombie_outfit' ? {...f, defaut: value} : f),
  });
  const refresh = async value => {
    const done = loadCatalog('duel_rapide');
    pending['/api/settings?preset=duel_rapide'](withOutfit(value));
    await done;
  };
  await refresh('random');
  assert.equal(draft.settings.zombie_outfit, 'random');
  await refresh('Police');
  assert.equal(draft.settings.zombie_outfit, 'Police');
  draft.settings.zombie_outfit = 'Fireman';
  await refresh('random');
  assert.equal(draft.settings.zombie_outfit, 'Fireman');
  const select = value => fields['#f-preset'].onchange({target: {value}});
  const first = select('hardcore'), second = select('demo');
  assert(!settingsReady());
  pending['/api/settings?preset=demo'](catalogs.demo);
  await second;
  assert(settingsReady());
  draft.settings.monde_neuf = false;
  pending['/api/settings?preset=hardcore'](catalogs.hardcore);
  await first;
  assert(settingsReady());
  assert.equal(draft.settings.zombies_par_kill, 2);
  assert.equal(draft.settings.monde_neuf, false);
  const third = select('hardcore');
  pending['/api/settings?preset=hardcore'](catalogs.hardcore);
  await third;
  assert.equal(draft.settings.monde_neuf, false);
  const failed = select('demo');
  pending['/api/settings?preset=demo']({});
  await failed;
  assert(!settingsReady());
})();
"""
    subprocess.run(["node", "-"], input=f"const catalogs = {json.dumps(catalogs)};\n" + program,
                   check=True, encoding="utf-8", timeout=30)
