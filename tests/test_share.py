"""Invitation (R7) : adresse, portée, lien, validité des `.bat` envoyés et écouteur de partage."""

from __future__ import annotations

import base64
import errno
import hashlib
import http.client
import inspect
import io
import itertools
import json
import logging
import random
import re
import socket
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest

from doubles.launcher_check import CODE_REFUSED
from doubles.waiting import WAIT_S, wait_until
from test_contract import Lobby
from test_guest_launcher import run_embedded_check
from test_match import Duel, launcher_checked  # noqa: F401
from test_modes import FastClock, settle, wait_phase
from test_preflight import free_ports
from test_snapshots import PLAYER_PASSWORD, engine_rig  # noqa: F401
from service import engine as engine_module
from service.api import CONNECTIONS_MAX, LAUNCHER_NAME, make_server
from service.http_kit import REQUEST_READ_S, claim_address, turned_away
from service.engine import REMATCH_NOTE_TEXT, Engine
from service.guest_launcher import (
    JOIN_MARK,
    MOD_UNREADABLE,
    PASSWORD_REFUSED,
    LauncherRefused,
    build_launcher,
    launcher_code,
)
from service.servers import read_ini
from service.share import ShareHandler, ShareServer

PRESET = "demo"
LAN_ADDRESS = "192.168.1.20"
PUBLIC_ADDRESS = "82.64.1.2"
PUBLIC_NAME = "duel.example.net"
# Réservée à la documentation : aucune machine derrière (AC58).
NO_MACHINE = "192.0.2.1"
LOOPBACK = "127.0.0.1"
UNUSABLE_DETECTIONS = (LOOPBACK, "0.0.0.0", "169.254.1.1")
# Des labels valides : seule la longueur totale, 256, doit faire refuser.
TOO_LONG = "abc." * 63 + "abc" + ".net"
REFUSED_ADDRESSES = (
    "",
    "a b",
    "a&b",
    "a%b",
    "a/b",
    "a:b",
    'a"b',
    TOO_LONG,
    LOOPBACK,
    "127.1.2.3",
    "localhost",
    "LOCALHOST",
    "localhost.",
    "0.0.0.0",
    "169.254.1.1",
    "127.1",
    "2130706433",
    None,
    5,
)
TOKEN = re.compile(r"[0-9a-f]{32}")
LAUNCHER_ROUTE = "/api/invite/launcher"
ADDRESS_ROUTE = "/api/invite/address"
UNLISTED_PASSWORD = "two words"
# La limite d'AC40.
CLOSE_LIMIT_S = 2
# `close` attend un tour de `serve_forever` : les tests sans moteur ne le paient pas.
POLL_S = 0.01
SHORT_READ_S = 0.2
# Bien plus que les microsecondes où l'ancien refus fermait, et qu'un RST met à revenir.
LATE_REQUEST_S = 0.1
# Borne affirmée, pas une patience : sous la moitié du délai d'en-tête par défaut, la fermeture
# prouve que le délai court posé par le test a servi, et non celui du service.
CLOSED_IN_TIME_S = REQUEST_READ_S / 2
STUB_TOKEN = "0123456789abcdef0123456789abcdef"
STUB_PATH = f"/{STUB_TOKEN}/{LAUNCHER_NAME}"
UI_DIR = Path(engine_module.__file__).parent.parent / "ui"
# La table de la bibliothèque, ligne par ligne : L, M, Q, H pour chaque version.
QR_LEVELS = "LMQH"
QR_VERSIONS = 40
# Mode octet, à partir de la version 10 : 4 bits de mode et 16 de longueur.
QR_HEADER_BITS = 20
BITS_PER_BYTE = 8
# Le plus long nom admis par `is_usable_address` : 253 caractères, labels de 63 au plus.
LONGEST_HOST = ".".join(["a" * 63] * 3 + ["a" * 61])
# Le budget livré d'A1 : les places d'une même adresse sur l'écouteur de partage.
PEER_MAX = json.loads((Path(engine_module.__file__).parent / "runtime.json").read_text("utf-8"))[
    "share_connections_per_peer"
]
# Une seconde adresse de la boucle locale : Linux et Windows routent tout 127.0.0.0/8 vers elle.
OTHER_LOOPBACK = "127.0.0.2"
OTHER_METHODS = ("POST", "PUT", "DELETE", "HEAD", "OPTIONS", "PATCH", "TRACE", "CONNECT", "FOO")


def share_port_pair():
    """Probe the same wildcard addresses as the two listeners.

    Keep both ports outside the default dynamic client ranges of Linux and
    Windows. Never retry a failed HTTP request or a failure of the engine.
    """
    for port in random.SystemRandom().sample(range(20000, 30000, 2), 100):
        with socket.socket() as port_b, socket.socket() as port_a:
            claim_address(port_b)
            claim_address(port_a)
            try:
                port_b.bind(("", port))
                port_a.bind(("", port + engine_module.SIDE_A_SHARE_OFFSET))
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE and getattr(exc, "winerror", None) not in (10013, 10048):
                    raise
                continue
            return port
    pytest.fail("aucun couple de ports de partage disponible")


@pytest.fixture(autouse=True)
def free_share_port(runtime, request):
    if "engine_rig" in request.fixturenames or "mock_lobby" in request.fixturenames:
        runtime["share_port"] = share_port_pair()


def detect(monkeypatch, address: str) -> list[str]:
    """Remplace `local_ip` et rend la liste de ses appels."""
    calls = []

    def fake() -> str:
        calls.append(address)
        return address

    monkeypatch.setattr(engine_module, "local_ip", fake)
    return calls


@pytest.fixture
def lobby(engine_rig, monkeypatch):
    detect(monkeypatch, LAN_ADDRESS)
    return Lobby(engine_rig, PRESET)


@pytest.fixture
def mock_lobby(runtime, tmp_path, monkeypatch):
    detect(monkeypatch, LAN_ADDRESS)
    engine = Engine("mock", runtime=runtime, clock=FastClock(), matches_dir=tmp_path / "matches")
    assert engine.action("start", {"preset": PRESET})[0]
    wait_phase(engine, "lobby")
    yield engine
    # Sous `FastClock`, l'attente de l'adversaire ne relit jamais `_stop` : il faut le faire entrer.
    assert engine.action("simulate_join")[0]
    wait_phase(engine, "over")
    settle(engine)


@pytest.fixture
def api_port():
    """Rend de quoi servir un moteur : le serveur se ferme avec le test."""
    servers = []

    def serve(engine: Engine) -> int:
        server = make_server(engine)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        servers.append(server)
        return server.server_address[1]

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()


def request(port: int, method: str, path: str, body: dict | None = None, *, headers=None):
    conn = http.client.HTTPConnection(LOOPBACK, port, timeout=WAIT_S)
    try:
        data = None if body is None else json.dumps(body).encode()
        headers = ({"Content-Type": "application/json"} if body is not None else {}) | (headers or {})
        conn.request(method, path, data, headers)
        response = conn.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        conn.close()


def join_line(launcher: bytes) -> tuple[str, int, str]:
    """Rend ce que le `.bat` donne à `+connect` et à `+password`."""
    mark = JOIN_MARK.encode()
    line = next(item for item in launcher.split(b"\r\n") if item.startswith(mark + b" "))
    _, address, port, password = line.decode("ascii").split(" ")
    return address, int(port), password


def link_of(rig, address: str, token: str) -> str:
    return f"http://{address}:{rig.runtime['share_port']}/{token}/{LAUNCHER_NAME}"


def token_of(invite: dict) -> str:
    return invite["link"].split("/")[3]


def start_lobby(rig, **payload) -> dict:
    assert rig.engine.action("start", {"preset": PRESET, **payload})[0]
    state = rig.wait("lobby", "error")
    assert state["phase"] == "lobby", state["error"]
    return state


def leave_lobby(rig) -> None:
    assert rig.engine.action("cancel")[0]
    rig.wait("idle")
    rig.closed()


def b_password(rig) -> str:
    return read_ini(rig.zomboid / "Server" / "duelB.ini")["Password"]


# -- AC43 --------------------------------------------------------------------
@pytest.mark.parametrize("address", [PUBLIC_ADDRESS, PUBLIC_NAME])
def test_ac43_entered_address_reaches_link_qr_and_launcher(lobby, address):
    engine = lobby.engine

    assert engine.set_invite_address(address)[0]

    invite = lobby.state()["invite"]
    assert invite["address"] == address
    assert invite["link"] == link_of(lobby.rig, address, token_of(invite))
    assert invite["qr_text"] == invite["link"]
    assert join_line(engine.guest_launcher())[0] == address


def test_ac43_refused_address_keeps_the_previous_one(lobby):
    engine = lobby.engine
    assert engine.set_invite_address(PUBLIC_ADDRESS)[0]
    invite = lobby.state()["invite"]
    launcher = engine.guest_launcher()

    for address in REFUSED_ADDRESSES:
        ok, message = engine.set_invite_address(address)
        assert not ok, address
        if address:
            assert str(address) not in message
        assert lobby.state()["invite"] == invite
        assert engine.guest_launcher() == launcher


def test_ac43_address_route_answers_like_the_engine(lobby, api_port):
    port = api_port(lobby.engine)

    status, _, body = request(port, "POST", ADDRESS_ROUTE, {"address": PUBLIC_NAME})
    assert status == 200
    assert json.loads(body)["state"]["invite"]["address"] == PUBLIC_NAME

    status, _, body = request(port, "POST", ADDRESS_ROUTE, {"address": LOOPBACK})
    assert status == 409
    answer = json.loads(body)
    assert answer["ok"] is False
    assert LOOPBACK not in answer["message"]
    assert answer["state"]["invite"]["address"] == PUBLIC_NAME

    assert request(port, "POST", ADDRESS_ROUTE, {})[0] == 409


def test_address_route_is_refused_outside_a_real_lobby(engine_rig, mock_lobby, api_port):
    idle = engine_rig.build()
    for engine in (idle, mock_lobby):
        before = engine.snapshot()["invite"]
        status, _, _ = request(api_port(engine), "POST", ADDRESS_ROUTE, {"address": PUBLIC_NAME})
        assert status == 409
        assert engine.snapshot()["invite"] == before


# -- AC44 --------------------------------------------------------------------
@pytest.mark.parametrize("detected", UNUSABLE_DETECTIONS)
def test_ac44_no_usable_address_then_entry(engine_rig, monkeypatch, api_port, detected):
    detect(monkeypatch, detected)
    lobby = Lobby(engine_rig, PRESET)
    engine = lobby.engine
    port = api_port(engine)

    state = lobby.state()
    assert state["phase"] == "lobby"
    invite = state["invite"]
    assert invite["needs_address"] is True
    assert invite["address"] is None and invite["link"] is None and invite["qr_text"] is None
    assert "enter" in invite["scope_text"]
    assert request(port, "GET", LAUNCHER_ROUTE)[0] == 409

    assert engine.set_invite_address(PUBLIC_ADDRESS)[0]

    invite = lobby.state()["invite"]
    assert invite["needs_address"] is False
    assert PUBLIC_ADDRESS in invite["link"]
    status, _, launcher = request(port, "GET", LAUNCHER_ROUTE)
    assert status == 200
    assert join_line(launcher)[0] == PUBLIC_ADDRESS


# -- AC57 --------------------------------------------------------------------
def test_ac57_detected_address_is_announced_as_local(lobby):
    invite = lobby.state()["invite"]

    assert invite["address"] == LAN_ADDRESS
    assert invite["link"] == link_of(lobby.rig, LAN_ADDRESS, token_of(invite))
    assert join_line(lobby.engine.guest_launcher())[0] == LAN_ADDRESS
    assert invite["scope"] == "lan"
    assert "local network" in invite["scope_text"]
    assert "public address" in invite["scope_text"]


def test_ac57_entered_address_names_the_shipped_ports(tmp_path, runtime, monkeypatch):
    """Sans le banc : il tire des ports libres, et lier ceux livrés dépendrait de la machine."""
    detect(monkeypatch, LAN_ADDRESS)
    # Ce moteur n'a ni match ni fin : un vrai écouteur survivrait au test.
    monkeypatch.setattr(
        engine_module, "ShareServer", lambda *args, **kwargs: SimpleNamespace(available=True)
    )
    engine = Engine("real", runtime=runtime, matches_dir=tmp_path)
    engine.state.config = {"password": PLAYER_PASSWORD, "code": "ABCDE"}
    engine.state.phase = "lobby"
    engine._open_invite(engine._read_mod())

    assert engine.set_invite_address(PUBLIC_ADDRESS)[0]

    invite = engine.snapshot()["invite"]
    assert invite["scope"] == "unverified"
    text = invite["scope_text"]
    assert "Unverified" in text
    assert "UDP ports 17271 and 17272" in text
    assert f"TCP port {runtime['share_port']}" in text


def test_ac57_ports_come_from_the_runtime(engine_rig, monkeypatch):
    detect(monkeypatch, LAN_ADDRESS)
    rig = engine_rig
    rig.runtime["share_port"] = 17999
    ports = rig.runtime["ports"]["B"]
    lobby = Lobby(rig, PRESET)

    assert lobby.engine.set_invite_address(PUBLIC_ADDRESS)[0]

    invite = lobby.state()["invite"]
    assert f"UDP ports {ports['game']} and {ports['udp']}" in invite["scope_text"]
    assert "TCP port 17999" in invite["scope_text"]
    assert ":17999/" in invite["link"]
    assert "17271" not in invite["scope_text"]
    assert join_line(lobby.engine.guest_launcher())[1] == ports["game"]


# -- AC58 --------------------------------------------------------------------
class SocketSpy:
    """Note toute résolution et toute connexion ; la boucle locale reste au banc d'essai."""

    def __init__(self, monkeypatch) -> None:
        self.seen: list[object] = []
        for name in ("connect", "connect_ex", "sendto"):
            # Après `self` ; `sendto` finit par sa cible.
            self._wrap(monkeypatch, socket.socket, name, lambda args: args[-1])
        for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
            self._wrap(monkeypatch, socket, name, lambda args: args[0])

    def _wrap(self, monkeypatch, owner, name, target) -> None:
        original = getattr(owner, name)

        def spied(*args, **kwargs):
            self._note(target(args))
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, spied)

    def _note(self, target: object) -> None:
        host = target[0] if isinstance(target, tuple) else target
        if host != LOOPBACK:
            self.seen.append(target)


def test_ac58_entry_and_generation_touch_no_network(engine_rig, monkeypatch):
    calls = detect(monkeypatch, LAN_ADDRESS)
    lobby = Lobby(engine_rig, PRESET)
    assert calls == [LAN_ADDRESS]
    spy = SocketSpy(monkeypatch)

    assert lobby.engine.set_invite_address(NO_MACHINE)[0]
    launcher = lobby.engine.guest_launcher()
    state = lobby.state()

    assert NO_MACHINE in state["invite"]["link"]
    assert join_line(launcher)[0] == NO_MACHINE
    assert spy.seen == []
    assert calls == [LAN_ADDRESS]


def test_socket_spy_sees_what_local_ip_does(monkeypatch):
    """La découverte vise sa sonde habituelle, via une dépendance sans réseau."""
    calls = []

    class Probe:
        def connect(self, target):
            calls.append(target)

        def getsockname(self):
            return (LAN_ADDRESS, 12345)

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(engine_module.socket, "socket", lambda *args: Probe())
    assert engine_module.local_ip() == LAN_ADDRESS
    assert calls == [("8.8.8.8", 80), "closed"]


@pytest.mark.parametrize("operation", ["connect", "connect_ex", "sendto"])
def test_socket_spy_wraps_the_real_socket_class(monkeypatch, operation):
    """An inert spy must not make the no-network assertion pass for nothing."""
    from conftest import NetworkAccessBlocked

    spy = SocketSpy(monkeypatch)
    target = (NO_MACHINE, 80)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(NetworkAccessBlocked, match="network guard"):
            if operation == "sendto":
                sock.sendto(b"blocked", target)
            else:
                getattr(sock, operation)(target)
    assert spy.seen == [target]


# -- AC36 --------------------------------------------------------------------
def test_ac36_launcher_is_refused_in_mock(mock_lobby, api_port):
    status, _, body = request(api_port(mock_lobby), "GET", LAUNCHER_ROUTE)
    assert status == 409
    assert json.loads(body)["ok"] is False
    with pytest.raises(LauncherRefused):
        mock_lobby.guest_launcher()


def test_ac36_launcher_is_refused_outside_the_lobby(engine_rig, monkeypatch, api_port):
    detect(monkeypatch, LAN_ADDRESS)
    rig = engine_rig
    rig.build()
    port = api_port(rig.engine)
    assert request(port, "GET", LAUNCHER_ROUTE)[0] == 409

    duel = Duel(rig)
    port = api_port(duel.engine)
    assert request(port, "GET", LAUNCHER_ROUTE)[0] == 200
    duel.start_match()
    status, _, body = request(port, "GET", LAUNCHER_ROUTE)
    assert status == 409
    assert PLAYER_PASSWORD.encode() not in body


def data_home(monkeypatch, tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(data_dir))
    monkeypatch.setenv("LOCALAPPDATA", str(data_dir))
    return data_dir


def assert_no_launcher_written(rig, data_dir: Path, tmp_path: Path) -> None:
    """Cherche le lanceur par son nom partout, et tout `.bat` dans les dossiers du service.

    Le reste de `tmp_path` porte la fausse installation de PZ, et son `StartServer64.bat`.
    """
    named = tmp_path.rglob(LAUNCHER_NAME)
    batches = (path for folder in (rig.matches, data_dir) for path in folder.rglob("*.bat"))
    assert not {*named, *batches}


def test_ac36_generation_writes_nothing_and_answers_as_an_attachment(
    engine_rig, monkeypatch, tmp_path, api_port
):
    data_dir = data_home(monkeypatch, tmp_path)
    detect(monkeypatch, LAN_ADDRESS)
    lobby = Lobby(engine_rig, PRESET)

    status, headers, launcher = request(api_port(lobby.engine), "GET", LAUNCHER_ROUTE)

    assert status == 200
    assert join_line(launcher)[2] == PLAYER_PASSWORD
    assert headers["Content-Disposition"] == f'attachment; filename="{LAUNCHER_NAME}"'
    assert headers["Cache-Control"] == "no-store"
    assert_no_launcher_written(engine_rig, data_dir, tmp_path)
    files = [
        path
        for folder in (engine_rig.matches, data_dir)
        for path in folder.rglob("*")
        if path.is_file()
    ]
    assert files, "le balayage ne voit plus les fichiers de match"
    for path in files:
        assert PLAYER_PASSWORD.encode() not in path.read_bytes(), path


@pytest.mark.parametrize("written", [LAUNCHER_NAME, f"nested/{LAUNCHER_NAME}", "renamed.bat"])
def test_ac36_launcher_written_by_the_route_is_caught(
    engine_rig, monkeypatch, tmp_path, api_port, written
):
    data_dir = data_home(monkeypatch, tmp_path)
    detect(monkeypatch, LAN_ADDRESS)
    lobby = Lobby(engine_rig, PRESET)
    (engine_rig.pz_dir / "StartServer64.bat").touch()
    assert_no_launcher_written(engine_rig, data_dir, tmp_path)
    generate = lobby.engine.guest_launcher
    target = data_dir / written

    def generate_and_write() -> bytes:
        launcher = generate()
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(launcher)
        return launcher

    monkeypatch.setattr(lobby.engine, "guest_launcher", generate_and_write)

    assert request(api_port(lobby.engine), "GET", LAUNCHER_ROUTE)[0] == 200
    with pytest.raises(AssertionError):
        assert_no_launcher_written(engine_rig, data_dir, tmp_path)


def test_unlisted_password_gives_a_reason_and_no_launcher(engine_rig, monkeypatch, api_port):
    detect(monkeypatch, LAN_ADDRESS)
    rig = engine_rig
    rig.build()
    invite = start_lobby(rig, password=UNLISTED_PASSWORD)["invite"]

    assert invite["launcher_refused"] == PASSWORD_REFUSED
    assert UNLISTED_PASSWORD not in invite["launcher_refused"]
    assert invite["link"] is None and invite["qr_text"] is None
    status, _, body = request(api_port(rig.engine), "GET", LAUNCHER_ROUTE)
    assert status == 409
    assert UNLISTED_PASSWORD.encode() not in body


# -- AC38 --------------------------------------------------------------------
@pytest.mark.parametrize("entered", [None, PUBLIC_ADDRESS])
@pytest.mark.usefixtures("launcher_checked")
def test_ac38_rematch_keeps_the_launcher_and_changes_the_token(engine_rig, monkeypatch, entered):
    detect(monkeypatch, LAN_ADDRESS)
    rig = engine_rig
    duel = Duel(rig)
    engine = duel.engine
    if entered:
        assert engine.set_invite_address(entered)[0]
    first = duel.state()["invite"]
    first_lobby = duel.state()["start"]["lobby_id"]
    first_credentials = (engine.state.config["password"], engine.state.config["host_password"])
    launcher = served_by_the_link(first)
    assert first["launcher_code"] == hashlib.sha256(launcher).hexdigest()[:16]
    duel.start_match()
    duel.at_match(duel.state()["config"]["duration_s"])
    duel.finish()
    for mod in duel.mods.values():
        mod.restart(1)
        mod.seq = 1

    assert engine.action("rematch")[0]
    state = rig.wait("lobby", "error")

    assert state["phase"] == "lobby", state["error"]
    second = state["invite"]
    assert TOKEN.fullmatch(token_of(first)) and TOKEN.fullmatch(token_of(second))
    assert token_of(first) != token_of(second)
    assert second["scope"] == first["scope"]
    assert join_line(engine.guest_launcher()) == join_line(launcher)
    current = served_by_the_link(second)
    assert current == engine.guest_launcher() and current != launcher
    assert second["launcher_code"] != first["launcher_code"]
    assert second["launcher_code"] == hashlib.sha256(current).hexdigest()[:16]
    assert (engine.state.config["password"], engine.state.config["host_password"]) == first_credentials
    assert state["start"]["lobby_id"] != first_lobby
    assert state["start"]["explicit_ready"] == {"A": False, "B": False}
    assert state["start"]["go"] is None
    old_context = launcher_context(launcher)
    new_context = launcher_context(current)
    assert old_context["lobby_id"] == first_lobby
    assert new_context["lobby_id"] == state["start"]["lobby_id"]
    assert old_context["token"] == token_of(first)
    assert new_context["token"] == token_of(second)
    note = second["rematch_note"]
    assert "download and send the new phase-4 file and optional code" in note
    assert "legacy" in note and "retained game credentials" in note
    from test_phase3_p9f21 import render_lobbies

    [html] = render_lobbies([state])
    assert note in html
    assert "download and send the new phase-4 file and optional code" in html
    assert "Only legacy files or manual joins can reuse the retained game credentials" in html
    assert '>Ready</button>' in html
    assert join_line(launcher)[0] == (entered or LAN_ADDRESS)
    assert join_line(launcher)[2] == b_password(rig)


# -- Le code de vérification (P19F3) -----------------------------------------
def served_by_the_link(invite: dict) -> bytes:
    url = urlsplit(invite["link"])
    status, _, launcher = request(url.port, "GET", url.path)
    assert status == 200
    return launcher


def launcher_context(launcher):
    line, = [line for line in launcher.split(b"\r\n") if line.startswith(b"::PZDUEL-WAIT ")]
    return json.loads(base64.b64decode(line.split(b" ")[1], validate=True))


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("mode", ["host", "referee"])
def test_p7_served_context_binds_each_side_and_configured_wait(engine_rig, monkeypatch, check, mode):
    detect(monkeypatch, LAN_ADDRESS)
    engine_rig.runtime.update(go_timeout_s=12, go_poll_s=0.25, go_request_timeout_s=2,
                              guest_wait_s=42.5)
    engine = engine_rig.build()
    state = start_lobby(engine_rig, launcher_check=check, mode=mode)
    for side in (["A", "B"] if mode == "referee" else ["B"]):
        invite = state["invite"]["A"] if side == "A" else state["invite"]
        body = served_by_the_link(invite)
        context = launcher_context(body)
        base = invite["link"].rsplit("/", 1)[0]
        assert context == {
            "side": side, "lobby_id": state["start"]["lobby_id"], "token": token_of(invite),
            "ready_url": base + "/ready", "status_url": base + "/start",
            "go_timeout_s": 12, "go_poll_s": 0.25, "go_request_timeout_s": 2,
            "guest_wait_s": 42.5,
        }
        assert body == engine.side_launcher(side)
        assert max(map(len, body.split(b"\r\n"))) <= 8000
        assert len(body) < 262144
        if check:
            assert invite["launcher_code"] == hashlib.sha256(body).hexdigest()[:16]
        else:
            assert "launcher_code" not in invite


@pytest.mark.parametrize("check", [False, True])
def test_p7_context_uses_the_links_mapped_share_authority(start_share, monkeypatch, check):
    engine, _, _ = start_share
    externals = {"A": [49273, 49274, 49281], "B": [49271, 49272, 49280]}
    monkeypatch.setattr(engine, "_invite_externals", lambda side="B": externals[side])
    engine._change_state(lambda current: current.config.update(launcher_check=check))
    assert engine.set_invite_address(PUBLIC_NAME)[0]
    state = engine.snapshot()
    for side in ("A", "B"):
        invite = state["invite"]["A"] if side == "A" else state["invite"]
        url = urlsplit(invite["link"])
        assert url.hostname == PUBLIC_NAME and url.port == externals[side][2]
        assert invite["port"] == externals[side][0]
        # La box est simulée : lire le même chemin sur l'écouteur interne réel.
        listener = engine._share_a if side == "A" else engine._share
        status, _, body = request(port_of(listener), "GET", url.path)
        assert status == 200 and body == engine.side_launcher(side)
        context = launcher_context(body)
        base = invite["link"].rsplit("/", 1)[0]
        assert context["ready_url"] == base + "/ready"
        assert context["status_url"] == base + "/start"
        assert context["side"] == side
        if check:
            assert invite["launcher_code"] == launcher_code(body)


@pytest.mark.usefixtures("launcher_checked")
def test_changed_byte_no_longer_matches_the_code_and_the_check_refuses(lobby, api_port, tmp_path):
    shown = json.loads(request(api_port(lobby.engine), "GET", "/api/state")[2])["invite"]
    served = served_by_the_link(shown)
    assert launcher_code(served) == shown["launcher_code"]

    for index in (0, len(served) // 2, len(served) - 3):
        changed = bytearray(served)
        changed[index] ^= 1
        assert launcher_code(bytes(changed)) != shown["launcher_code"]

    done = run_embedded_check(bytes(changed), shown["launcher_code"], tmp_path)
    assert done.returncode == 1
    assert CODE_REFUSED in done.stdout


@pytest.mark.usefixtures("launcher_checked")
def test_shown_code_comes_from_the_very_bytes_served(engine_rig, monkeypatch, api_port):
    """Chaque génération diffère ici : une seconde génération ne donnerait plus le même code."""
    detect(monkeypatch, LAN_ADDRESS)
    generated = []

    def unique_generation(*args, **options) -> bytes:
        assert options["invitation"]["lobby_id"]
        generated.append(build_launcher(*args, **options) + b"%d" % len(generated))
        return generated[-1]

    monkeypatch.setattr(engine_module, "build_launcher", unique_generation)
    lobby = Lobby(engine_rig, PRESET)
    port = api_port(lobby.engine)
    shown = json.loads(request(port, "GET", "/api/state")[2])["invite"]

    from_ui = request(port, "GET", LAUNCHER_ROUTE)[2]
    from_link = served_by_the_link(shown)

    assert from_ui == from_link == generated[-1]
    assert len(generated) == 1
    assert launcher_code(from_ui) == shown["launcher_code"]


@pytest.mark.usefixtures("launcher_checked")
def test_code_is_stable_in_a_lobby_and_follows_the_address(lobby):
    engine = lobby.engine
    first = lobby.state()["invite"]["launcher_code"]
    assert lobby.state()["invite"]["launcher_code"] == first
    assert launcher_code(engine.guest_launcher()) == first
    assert launcher_code(engine.guest_launcher()) == first

    assert engine.set_invite_address(PUBLIC_ADDRESS)[0]

    second = lobby.state()["invite"]["launcher_code"]
    assert second != first
    assert launcher_code(engine.guest_launcher()) == second


@pytest.mark.usefixtures("launcher_checked")
def test_no_launcher_means_no_code(engine_rig, monkeypatch):
    detect(monkeypatch, LOOPBACK)
    state = Lobby(engine_rig, PRESET).state()
    invite = state["invite"]
    assert state["config"]["launcher_check"] is True
    assert invite["needs_address"]
    assert "launcher_code" not in invite


@pytest.mark.usefixtures("launcher_checked")
def test_mock_invite_has_no_code(mock_lobby):
    assert mock_lobby.snapshot()["config"]["launcher_check"] is True
    assert "launcher_code" not in mock_lobby.snapshot()["invite"]


@pytest.mark.usefixtures("launcher_checked")
def test_unreadable_mod_keeps_the_lobby_and_refuses_with_a_reason(
    engine_rig, monkeypatch, api_port
):
    detect(monkeypatch, LAN_ADDRESS)

    def refused(*args, **options) -> bytes:
        raise LauncherRefused(MOD_UNREADABLE)

    monkeypatch.setattr(engine_module, "build_launcher", refused)
    lobby = Lobby(engine_rig, PRESET)

    assert lobby.state()["config"]["launcher_check"] is True
    assert "launcher_code" not in lobby.state()["invite"]
    status, _, body = request(api_port(lobby.engine), "GET", LAUNCHER_ROUTE)
    assert status == 409
    assert json.loads(body)["error"] == MOD_UNREADABLE


def lock_is_free(engine: Engine) -> bool:
    """Vrai si un autre fil prend `engine.lock` : un `RLock` se reprend dans le fil qui le tient."""
    taken = []

    def attempt() -> None:
        got = engine.lock.acquire(timeout=SHORT_READ_S)
        taken.append(got)
        if got:
            engine.lock.release()

    other = threading.Thread(target=attempt)
    other.start()
    other.join(WAIT_S)
    return taken == [True]


@pytest.mark.usefixtures("launcher_checked")
def test_lobby_hashes_the_mod_outside_the_lock(engine_rig, monkeypatch):
    """A5 : le mod se lit et se hache avant `self.lock`, à l'ouverture du lobby comme ailleurs."""
    detect(monkeypatch, LAN_ADDRESS)
    real_read, real_build = engine_module.read_mod, engine_rig.build
    built: list[Engine] = []
    reads: list[bool] = []

    def build(*args, **kwargs) -> Engine:
        built.append(real_build(*args, **kwargs))
        return built[-1]

    def watched(mod_src):
        reads.append(lock_is_free(built[-1]))
        return real_read(mod_src)

    monkeypatch.setattr(engine_rig, "build", build)
    monkeypatch.setattr(engine_module, "read_mod", watched)
    lobby = Lobby(engine_rig, PRESET)

    assert reads == [True]
    assert "launcher_code" in lobby.state()["invite"]


@pytest.mark.usefixtures("launcher_checked")
def test_state_answers_while_the_invitation_hashes_a_slow_mod(lobby, monkeypatch, api_port):
    """A5 : un mod lent ne fige pas `/api/state` pendant qu'une invitation se construit."""
    engine = lobby.engine
    port = api_port(engine)
    reading, release = threading.Event(), threading.Event()
    real_read = engine_module.read_mod

    def slow(mod_src):
        reading.set()
        release.wait(WAIT_S)
        return real_read(mod_src)

    monkeypatch.setattr(engine_module, "read_mod", slow)
    answers = []
    worker = threading.Thread(
        target=lambda: answers.append(engine.set_invite_address(PUBLIC_ADDRESS))
    )
    worker.start()
    try:
        assert reading.wait(WAIT_S)
        conn = http.client.HTTPConnection(LOOPBACK, port, timeout=CLOSE_LIMIT_S)
        try:
            conn.request("GET", "/api/state")
            response = conn.getresponse()
            assert response.status == 200
            assert json.loads(response.read())["invite"]["address"] == LAN_ADDRESS
        finally:
            conn.close()
        assert worker.is_alive()  # l'invitation attend encore son mod : l'état a répondu avant
    finally:
        release.set()
        worker.join(WAIT_S)
    assert answers and answers[0][0]
    assert engine.snapshot()["invite"]["address"] == PUBLIC_ADDRESS
    assert launcher_code(engine.guest_launcher()) == engine.snapshot()["invite"]["launcher_code"]


@pytest.mark.usefixtures("launcher_checked")
def test_code_text_says_who_compares_what(lobby):
    text = lobby.state()["invite"]["launcher_code_text"]
    assert "asks them to type it" in text
    assert "must see this code" not in text
    assert "A launcher that does not ask for a code must not be run" in text
    assert f"certutil -hashfile {LAUNCHER_NAME} SHA256" in text
    assert "trusted network" in text
    assert "only protection" in text


def test_ui_shows_the_code_next_to_the_invitation():
    card = invite_card()
    assert "esc(inv.launcher_code)" in card
    assert "esc(inv.launcher_code_text)" in card


# -- P9F18 : le code du lanceur est une option du `start`, éteinte par défaut ------------------

ASKING = (b"set /p", b"certutil", b"PZDUEL_TYPED", b"Test-Code")


def test_p9f18_default_invitation_has_no_code_and_its_launcher_asks_nothing(lobby, api_port):
    """Sans l'option : ni `launcher_code` ni `launcher_code_text`, et le `.bat` servi ne demande
    rien. Le marqueur garde ses trois valeurs.

    Mutation : `launcher_check = payload.get(LAUNCHER_CHECK, True)` dans `_begin`, ou
    `check = True` dans `_side_invite` — le code revient dans l'invitation et la saisie dans
    le `.bat`, pour tout le monde.
    """
    body = request(api_port(lobby.engine), "GET", "/api/state")[2]
    state = json.loads(body)
    invite = state["invite"]

    assert state["config"]["launcher_check"] is False
    assert "launcher_code" not in invite and "launcher_code_text" not in invite
    assert b"launcher_code" not in body
    served = served_by_the_link(invite)
    assert served == lobby.engine.guest_launcher()
    for word in ASKING:
        assert word not in served, word
    assert b"pause" not in served.split(b"::PZDUEL-SCRIPT\r\n")[0]
    game = lobby.rig.runtime["ports"]["B"]["game"]
    assert join_line(served) == (LAN_ADDRESS, game, PLAYER_PASSWORD)
    # Le lien, le `.bat` à enregistrer et le mot de passe pour un ajout manuel restent.
    assert invite["link"] and invite["password"] == PLAYER_PASSWORD
    assert request(api_port(lobby.engine), "GET", LAUNCHER_ROUTE)[2] == served


def test_p9f18_option_gives_back_the_code_and_the_same_join_line(engine_rig, monkeypatch):
    """`launcher_check: true` : le code est dans l'invitation, le `.bat` l'exige, et il porte
    la même ligne `::PZDUEL-JOIN` que le lanceur direct du même duel.

    Mutation : `build_launcher(..., check=False)` en dur dans `_side_invite` — le code affiché
    ne correspond plus à aucune saisie ; ou `if check:` retiré — vu par le test du défaut.
    """
    detect(monkeypatch, LAN_ADDRESS)
    rig = engine_rig
    engine = rig.build()

    state = start_lobby(rig, password=PLAYER_PASSWORD, launcher_check=True)
    checked = engine.guest_launcher()
    assert state["config"]["launcher_check"] is True
    assert state["invite"]["launcher_code"] == launcher_code(checked)
    assert LAUNCHER_NAME in state["invite"]["launcher_code_text"]
    for word in ASKING:
        assert word in checked, word
    leave_lobby(rig)

    # These ephemeral control ports were released by the fixture before the first
    # start. They can be claimed meanwhile; only the game port belongs to JOIN.
    fresh_ports = free_ports(rig.runtime)
    for side, ports in fresh_ports.items():
        rig.runtime["ports"][side]["rcon"] = ports["rcon"]
    state = start_lobby(rig, password=PLAYER_PASSWORD, launcher_check=False)
    direct = engine.guest_launcher()
    assert state["config"]["launcher_check"] is False
    assert "launcher_code" not in state["invite"]
    assert direct != checked
    game = rig.runtime["ports"]["B"]["game"]
    assert join_line(direct) == join_line(checked) == (LAN_ADDRESS, game, PLAYER_PASSWORD)
    # Deux lobbies ont des autorités distinctes, mais l'option conserve le même mod et JOIN.
    assert launcher_context(direct) != launcher_context(checked)
    data = b"\r\n::PZDUEL-MOD "
    assert direct[direct.index(data) :] == checked[checked.index(data) :]


@pytest.mark.parametrize("value", ["true", 1, 0, None, [True]])
def test_p9f18_option_that_is_not_a_boolean_is_refused_before_any_effect(engine_rig, value):
    """Mutation : `launcher_check = bool(payload.get(...))` — `"false"` allumerait le code."""
    engine = engine_rig.build()

    ok, message = engine.action("start", {"preset": PRESET, "launcher_check": value})

    assert not ok and "launcher_check" in message
    assert engine.snapshot()["phase"] == "idle"
    assert engine.snapshot()["config"] == {}


@pytest.mark.parametrize("chosen", [None, False, True])
def test_p9f18_state_route_says_what_the_start_body_asked(runtime, tmp_path, api_port, chosen):
    """Le corps de `POST /api/action` porte l'option, `/api/state` dit ce qui a été retenu.

    Mutation : retirer `LAUNCHER_CHECK: launcher_check` de `cfg` — l'interface ne sait plus
    ce qui a été retenu, et la revanche perd l'option.
    """
    engine = Engine("mock", runtime=runtime, clock=FastClock(), matches_dir=tmp_path / "matches")
    port = api_port(engine)
    body = {"action": "start", "preset": PRESET}
    if chosen is not None:
        body["launcher_check"] = chosen

    status, _, answer = request(port, "POST", "/api/action", body)

    assert status == 200, answer
    assert json.loads(answer)["state"]["config"]["launcher_check"] is bool(chosen)
    wait_phase(engine, "lobby")
    assert json.loads(request(port, "GET", "/api/state")[2])["config"]["launcher_check"] is bool(chosen)
    assert engine.action("simulate_join")[0]
    wait_phase(engine, "over")
    settle(engine)
    # La revanche relit l'option du duel d'avant.
    assert engine.action("rematch")[0]
    wait_phase(engine, "lobby")
    assert engine.snapshot()["config"]["launcher_check"] is bool(chosen)
    assert engine.action("simulate_join")[0]
    wait_phase(engine, "over")
    settle(engine)


# -- AC59 --------------------------------------------------------------------
@pytest.fixture
def draws(monkeypatch):
    """Tirages tous distincts : le mot de passe de B prend le premier de chaque `start`."""
    numbers = itertools.count(1)
    monkeypatch.setattr(engine_module, "gen_player_password", lambda: f"draw-{next(numbers)}")


def test_ac59_new_start_makes_the_launcher_stale(engine_rig, monkeypatch, draws):
    detect(monkeypatch, LAN_ADDRESS)
    rig = engine_rig
    engine = rig.build()
    start_lobby(rig)
    stale = join_line(engine.guest_launcher())[2]
    assert stale == b_password(rig)
    leave_lobby(rig)

    start_lobby(rig)

    assert b_password(rig) != stale
    assert join_line(engine.guest_launcher())[2] == b_password(rig)


def test_ac59_start_with_the_previous_password_keeps_it(engine_rig, monkeypatch, draws):
    detect(monkeypatch, LAN_ADDRESS)
    rig = engine_rig
    engine = rig.build()
    start_lobby(rig)
    kept = join_line(engine.guest_launcher())[2]
    leave_lobby(rig)

    start_lobby(rig, password=kept)

    assert b_password(rig) == kept
    assert join_line(engine.guest_launcher())[2] == kept


# -- AC60 --------------------------------------------------------------------
def test_ac60_note_lives_in_the_real_lobby_only(engine_rig, monkeypatch):
    detect(monkeypatch, LAN_ADDRESS)
    duel = Duel(engine_rig)

    note = duel.state()["invite"]["rematch_note"]
    assert "rematch" in note and "stale" in note
    assert note.isascii()

    duel.start_match()
    state = duel.state()
    assert state["phase"] == "running"
    assert state["invite"]["port"] == engine_rig.runtime["ports"]["B"]["game"]
    assert "rematch_note" not in state["invite"]


def test_ac60_note_leaves_with_a_cancelled_lobby(lobby):
    assert "rematch_note" in lobby.state()["invite"]
    leave_lobby(lobby.rig)
    assert "rematch_note" not in lobby.state()["invite"]


def test_ac60_mock_has_neither_note_nor_link(mock_lobby, runtime):
    invite = mock_lobby.snapshot()["invite"]

    assert "rematch_note" not in invite
    assert invite["link"] is None and invite["qr_text"] is None
    assert invite["needs_address"] is False
    assert invite["port"] == runtime["ports"]["A"]["game"]


# -- forme de l'invitation -----------------------------------------------------
def test_invite_never_carries_the_host_password(lobby):
    assert lobby.engine.set_invite_address(PUBLIC_NAME)[0]
    state = lobby.state()
    assert state["config"]["host_password"] not in json.dumps(state["invite"])


def test_invitation_never_reaches_the_journal(lobby):
    assert lobby.engine.set_invite_address(PUBLIC_NAME)[0]
    invite = lobby.state()["invite"]

    journal = json.dumps(lobby.rig.journal(lobby.match_id))

    assert token_of(invite) not in journal
    assert PUBLIC_NAME not in journal


# -- écouteur de partage -------------------------------------------------------
class StubEngine:
    """Rend un `.bat` différent à chaque appel : un cache se verrait."""

    def __init__(self) -> None:
        self.calls = 0

    def guest_launcher(self) -> bytes:
        self.calls += 1
        return f"launcher {self.calls}".encode()


@pytest.fixture
def stub_share():
    """Écouteur seul, sur un moteur factice. AC40 mesure la limite globale : un pair la remplit."""
    engine = StubEngine()
    share = ShareServer(engine, STUB_TOKEN, 0, POLL_S, peer_max=CONNECTIONS_MAX)
    yield share, engine
    share.close()


def port_of(share: ShareServer) -> int:
    return share._httpd.server_address[1]


def raw(port: int, data: bytes, *, source: str | None = None) -> bytes:
    """Rend tout ce que le serveur répond à `data`, jusqu'à ce qu'il ferme."""
    address = (source, 0) if source else None
    with socket.create_connection((LOOPBACK, port), timeout=WAIT_S, source_address=address) as conn:
        conn.sendall(data)
        answer = b""
        while chunk := conn.recv(1 << 16):
            answer += chunk
    return answer


def get_line(path: str, method: str = "GET") -> bytes:
    return f"{method} {path} HTTP/1.1\r\nHost: x\r\n\r\n".encode("latin-1")


def split_answer(answer: bytes) -> tuple[int, bytes, bytes]:
    head, _, body = answer.partition(b"\r\n\r\n")
    return int(head.split()[1]), head, body


def assert_refused(answer: bytes, *secrets: str) -> None:
    code, _, body = split_answer(answer)
    assert code in (404, 405)
    assert body == b""
    for secret in secrets:
        assert secret.encode() not in answer


def is_closed(port: int) -> bool:
    try:
        socket.create_connection((LOOPBACK, port), timeout=WAIT_S).close()
    except OSError:
        return True
    return False


def assert_closed_in_time(port: int, left_at: float) -> None:
    """Date le début de la sonde : sous Windows, un refus de connexion prend lui-même 2 s."""
    while True:
        probed_at = time.monotonic()
        if is_closed(port):
            assert probed_at - left_at < CLOSE_LIMIT_S
            return
        assert probed_at - left_at < CLOSE_LIMIT_S, "écouteur encore ouvert"


def share_path(invite: dict) -> str:
    return urlsplit(invite["link"]).path


def share_port_of(lobby: Lobby) -> int:
    return lobby.rig.runtime["share_port"]


# -- AC37 --------------------------------------------------------------------
def test_ac37_link_gives_the_bytes_of_the_save(lobby, api_port):
    invite = lobby.state()["invite"]
    assert invite["share_available"] is True
    assert invite["link"] == invite["qr_text"]
    assert invite["link"].startswith("http://")

    status, headers, shared = request(share_port_of(lobby), "GET", share_path(invite))

    assert status == 200
    assert shared == request(api_port(lobby.engine), "GET", LAUNCHER_ROUTE)[2]
    assert join_line(shared)[0] == LAN_ADDRESS
    assert headers["Content-Disposition"] == f'attachment; filename="{LAUNCHER_NAME}"'
    assert headers["Cache-Control"] == "no-store"
    assert "Server" not in headers


def test_ac37_address_entered_later_reaches_the_next_download(lobby):
    path = share_path(lobby.state()["invite"])
    assert lobby.engine.set_invite_address(PUBLIC_ADDRESS)[0]

    invite = lobby.state()["invite"]
    assert share_path(invite) == path
    shared = request(share_port_of(lobby), "GET", path)[2]
    assert join_line(shared)[0] == PUBLIC_ADDRESS


def test_each_request_asks_the_engine(stub_share):
    share, engine = stub_share

    first = split_answer(raw(port_of(share), get_line(STUB_PATH)))
    second = split_answer(raw(port_of(share), get_line(STUB_PATH)))

    assert (first[0], first[2]) == (200, b"launcher 1")
    assert (second[0], second[2]) == (200, b"launcher 2")


@pytest.mark.parametrize("readiness_timeout", [None, 0.05])
def test_launcher_keeps_its_read_and_write_budgets(stub_share, monkeypatch, readiness_timeout):
    share, engine = stub_share
    share._httpd.request_timeout_s = readiness_timeout
    monkeypatch.setattr(ShareHandler, "timeout", 0.6)
    launcher = b"x" * (1 << 20)
    monkeypatch.setattr(engine, "guest_launcher", lambda: launcher)
    setup = ShareHandler.setup

    def small_send_buffer(handler):
        setup(handler)
        handler.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)

    monkeypatch.setattr(ShareHandler, "setup", small_send_buffer)
    with socket.socket() as conn:
        conn.settimeout(WAIT_S)
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
        conn.connect((LOOPBACK, port_of(share)))
        head = get_line(STUB_PATH)
        conn.sendall(head[:-2])
        # A launcher head may outlast the readiness budget, within its own read budget.
        time.sleep(0.4)
        conn.sendall(head[-2:])
        # Backpressure outlasts the remaining head budget, within a fresh write budget.
        time.sleep(0.3)
        answer = b""
        while chunk := conn.recv(1 << 16):
            answer += chunk
    status, _, body = split_answer(answer)
    assert status == 200 and body == launcher


def test_listener_serves_all_interfaces_and_the_api_only_the_loopback(stub_share, lobby):
    assert stub_share[0]._httpd.server_address[0] == "0.0.0.0"
    assert inspect.signature(make_server).parameters["host"].default == LOOPBACK
    server = make_server(lobby.engine)
    try:
        assert server.server_address[0] == LOOPBACK
    finally:
        server.server_close()


def test_binding_asks_no_name_resolution(monkeypatch):
    """`HTTPServer.server_bind` ferait ici un `getfqdn`, sous le verrou du moteur."""

    def refuse(*args):
        raise AssertionError("résolution de nom à la liaison")

    monkeypatch.setattr(socket, "getfqdn", refuse)
    ShareServer(StubEngine(), STUB_TOKEN, 0, POLL_S, peer_max=PEER_MAX).close()


# -- AC39 --------------------------------------------------------------------
def test_ac39_everything_else_is_refused(lobby):
    invite = lobby.state()["invite"]
    port = share_port_of(lobby)
    token = token_of(invite)
    right = share_path(invite)
    secrets = (token, invite["password"], "<html", "<!doctype")

    for path in (
        "/",
        "/api/state",
        "/api/action",
        "/index.html",
        f"/{'0' * len(token)}/{LAUNCHER_NAME}",
        f"/{token}/other.bat",
        f"/{token}/",
        f"/{token}",
    ):
        answer = raw(port, get_line(path))
        assert split_answer(answer)[0] == 404
        assert_refused(answer, *secrets)
    for method in OTHER_METHODS:
        answer = raw(port, get_line(right, method))
        assert split_answer(answer)[0] == 405
        assert b"Allow: GET" in answer
        assert_refused(answer, *secrets)
    assert request(port, "GET", right)[0] == 200


@pytest.mark.parametrize(
    "request_bytes",
    [
        get_line(STUB_PATH + "?x=1"),
        get_line(STUB_PATH + "/"),
        get_line(STUB_PATH.upper()),
        get_line(f"/../{STUB_TOKEN}/{LAUNCHER_NAME}"),
        get_line("http://x" + STUB_PATH),
        get_line("/é" + STUB_PATH),
        f"GET {STUB_PATH}\r\n".encode(),
        f"GET {STUB_PATH} HTTP/0.9\r\n\r\n".encode(),
        f"GET {STUB_PATH} HTTP/9.9\r\n\r\n".encode(),
        b"GET\r\n\r\n",
        b"\r\n",
        b"\xff\xfe \xff\r\n\r\n",
        get_line("/" + "a" * 70000),
        f"GET /x HTTP/1.1\r\nA: {'b' * 70000}\r\n\r\n".encode(),
    ],
    ids=lambda value: repr(value[:24]),
)
def test_hostile_request_gets_an_empty_refusal(stub_share, request_bytes):
    share, engine = stub_share

    answer = raw(port_of(share), request_bytes)

    assert_refused(answer, STUB_TOKEN, "Python", "a" * 32)
    assert engine.calls == 0


def test_method_with_a_body_still_reads_its_refusal(stub_share):
    share, _ = stub_share
    body = b"x" * (1 << 20)
    head = f"POST {STUB_PATH} HTTP/1.1\r\nContent-Length: {len(body)}\r\n\r\n".encode()

    assert split_answer(raw(port_of(share), head + body))[0] == 405


def test_refused_launcher_is_a_plain_refusal(stub_share):
    share, engine = stub_share
    engine.guest_launcher = lambda: (_ for _ in ()).throw(LauncherRefused("no launcher"))

    assert_refused(raw(port_of(share), get_line(STUB_PATH)), "no launcher")


def test_engine_failure_is_a_plain_refusal(stub_share, caplog):
    caplog.set_level(logging.DEBUG)
    share, engine = stub_share
    engine.guest_launcher = lambda: (_ for _ in ()).throw(RuntimeError(PLAYER_PASSWORD))

    assert_refused(raw(port_of(share), get_line(STUB_PATH)), PLAYER_PASSWORD)
    assert PLAYER_PASSWORD not in caplog.text


# -- AC40 --------------------------------------------------------------------
def leave_by_countdown(lobby: Lobby) -> None:
    lobby.join_and_resolve()


def leave_by_cancel(lobby: Lobby) -> None:
    assert lobby.engine.action("cancel")[0]


def leave_by_failure(lobby: Lobby) -> None:
    lobby.engine._match.pump = lambda now_ms: "panne de test"


def leave_by_exception(lobby: Lobby) -> None:
    def explode(now_ms):
        raise RuntimeError("panne de test")

    lobby.engine._match.pump = explode


def leave_by_shutdown(lobby: Lobby) -> None:
    # L'arrêt des serveurs dure : le refus n'a pas à l'attendre.
    threading.Thread(target=lobby.engine.shutdown, daemon=True).start()


def leave_by_fail(lobby: Lobby) -> None:
    lobby.engine._fail("panne de test")


def leave_by_cancel_state(lobby: Lobby) -> None:
    lobby.engine._cancel_state()


@pytest.mark.parametrize(
    "leave",
    [
        leave_by_countdown,
        leave_by_cancel,
        leave_by_failure,
        leave_by_exception,
        leave_by_shutdown,
        leave_by_fail,
        leave_by_cancel_state,
    ],
)
def test_ac40_every_exit_closes_the_listener(lobby, leave):
    invite = lobby.state()["invite"]
    port = share_port_of(lobby)
    assert request(port, "GET", share_path(invite))[0] == 200

    left_at = time.monotonic()
    leave(lobby)

    assert_closed_in_time(port, left_at)
    state = lobby.rig.until(lambda s: not s["invite"].get("link"), expected="lien retiré")
    assert not state["invite"].get("share_available")
    assert not state["invite"].get("qr_text")


class SpiedShare:
    def __init__(self) -> None:
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


class StoppingMatch:
    """Dit si l'écouteur était fermé quand l'arrêt des serveurs, qui dure, a commencé."""

    result = None

    def __init__(self, share: SpiedShare) -> None:
        self.share = share
        self.closed_first: list[bool] = []

    def enter_phase(self, phase: str) -> None:
        self.closed_first.append(self.share.closed == 1)

    def end_notice(self, wait) -> None:
        # Le préavis de fin dure aussi : l'écouteur doit être fermé avant lui.
        self.closed_first.append(self.share.closed == 1)

    def shutdown(self) -> bool:
        self.closed_first.append(self.share.closed == 1)
        return True

    def record_phase(self, phase: str) -> None:
        pass

    def close(self) -> None:
        pass


@pytest.fixture
def open_share(runtime, tmp_path):
    """Moteur sans fil de match : `_change_state`, qui ferme aussi, ne peut rien rattraper."""
    engine = Engine("real", runtime=runtime, matches_dir=tmp_path)
    engine.state.phase = "lobby"
    engine._share = SpiedShare()
    return engine, engine._share


@pytest.mark.parametrize("leave", ["_fail", "_cancel_state"])
def test_ac40_each_state_exit_closes_by_itself(open_share, leave):
    engine, share = open_share

    getattr(engine, leave)(*(["panne de test"] if leave == "_fail" else []))

    assert share.closed == 1


def test_ac40_finish_closes_before_stopping_the_servers(open_share):
    engine, share = open_share
    match = StoppingMatch(share)

    engine._finish_match(match, None)

    # Trois passages : la phase d'arrêt, le préavis de fin, puis l'arrêt des serveurs.
    assert len(match.closed_first) == 3 and all(match.closed_first)
    assert share.closed == 1


def test_ac40_shutdown_closes_before_stopping_the_servers(open_share):
    engine, share = open_share
    engine._match = match = StoppingMatch(share)

    assert engine.shutdown()

    assert match.closed_first == [True]
    assert share.closed == 1


def test_ac40_closing_twice_closes_once(open_share):
    engine, share = open_share

    engine._close_share()
    engine._close_share()

    assert share.closed == 1


def test_ac40_port_is_not_bound_before_the_lobby(engine_rig, monkeypatch):
    detect(monkeypatch, LAN_ADDRESS)
    rig = engine_rig
    engine = rig.build()
    port = rig.runtime["share_port"]
    verify = engine_module.RealMatch.verify
    seen = []

    def spied(match, caps):
        seen.append((engine.snapshot()["phase"], is_closed(port)))
        return verify(match, caps)

    monkeypatch.setattr(engine_module.RealMatch, "verify", spied)
    assert is_closed(port)

    state = start_lobby(rig)

    assert seen == [("contract", True)]
    assert state["invite"]["share_available"] is True
    assert not is_closed(port)


def test_ac40_mock_lobby_binds_nothing(mock_lobby, runtime):
    assert is_closed(runtime["share_port"])
    assert mock_lobby.snapshot()["invite"]["share_available"] is False


def test_ac40_status_change_before_the_lobby_keeps_the_listener(lobby):
    lobby.engine._change_state(lambda state: state.log("message de test"))

    assert not is_closed(share_port_of(lobby))


def test_ac40_connections_are_capped(stub_share):
    share, engine = stub_share
    port = port_of(share)
    with hold_connections(share, CONNECTIONS_MAX):
        # A fresh address still has its entire peer budget. Only the global
        # limit can reject this request.
        answer = raw(port, get_line(STUB_PATH), source=OTHER_LOOPBACK)
        assert answer == turned_away(CONNECTIONS_MAX)
        assert engine.calls == 0
    assert split_answer(raw(port, get_line(STUB_PATH)))[0] == 200


@pytest.fixture
def peer_share():
    """Écouteur seul, au budget par pair livré dans `runtime.json`."""
    engine = StubEngine()
    share = ShareServer(engine, STUB_TOKEN, 0, POLL_S, peer_max=PEER_MAX)
    yield share, engine
    share.close()


def wait_free_slots(share: ShareServer, free: int) -> None:
    """Returning a global slot and releasing the per-address slot are separate steps."""
    server = share._httpd

    def snapshot():
        with server._peers_lock:
            return server._slots._value, dict(server._peers)

    def ready():
        available, peers = snapshot()
        return available == free and sum(peers.values()) == server.connections_max - free

    wait_until(ready, what=f"{free} free connections and matching per-address counts",
               observe=snapshot)


@contextmanager
def hold_connections(share: ShareServer, count: int):
    """Close even a partially opened batch, then check both budgets recover."""
    with ExitStack() as stack:
        for _ in range(count):
            stack.enter_context(socket.create_connection((LOOPBACK, port_of(share)), timeout=WAIT_S))
        wait_free_slots(share, CONNECTIONS_MAX - count)
        yield
    wait_free_slots(share, CONNECTIONS_MAX)


def test_a1_shipped_peer_budget_leaves_room_for_the_guest():
    assert 1 <= PEER_MAX < CONNECTIONS_MAX


def test_a1_lobby_listener_applies_the_runtime_budget(lobby):
    httpd = lobby.engine._share._httpd
    assert httpd.peer_max == lobby.engine.runtime["share_connections_per_peer"] == PEER_MAX


def test_a1_one_peer_cannot_take_every_place(peer_share):
    """`PEER_MAX` connexions lentes d'une adresse : la suivante reçoit le refus de saturation."""
    share, engine = peer_share
    port = port_of(share)
    with hold_connections(share, PEER_MAX):
        refusal = raw(port, get_line(STUB_PATH))
        # Le même 503 JSON que la saturation de toutes les places, octet pour octet.
        assert refusal == turned_away(CONNECTIONS_MAX)
        code, head, body = split_answer(refusal)
        assert code == 503
        assert b"Content-Type: application/json" in head
        assert json.loads(body)["ok"] is False
        assert engine.calls == 0
        # Le refus n'a pris aucune place : les autres restent libres.
        assert share._httpd._slots._value == CONNECTIONS_MAX - PEER_MAX
    assert share._httpd._peers == {}
    assert split_answer(raw(port, get_line(STUB_PATH)))[0] == 200


def test_a1_another_address_keeps_its_place(peer_share):
    share, engine = peer_share
    port = port_of(share)
    with hold_connections(share, PEER_MAX):
        assert split_answer(raw(port, get_line(STUB_PATH)))[0] == 503
        with socket.create_connection(
            (LOOPBACK, port), timeout=WAIT_S, source_address=(OTHER_LOOPBACK, 0)
        ) as guest:
            guest.sendall(get_line(STUB_PATH))
            answer = b""
            while chunk := guest.recv(1 << 16):
                answer += chunk
        assert split_answer(answer)[0] == 200
        assert engine.calls == 1


def test_a1_peer_budget_is_bounded_by_the_listener():
    for peer_max in (0, CONNECTIONS_MAX + 1):
        with pytest.raises(ValueError):
            ShareServer(StubEngine(), STUB_TOKEN, 0, POLL_S,
                        peer_max=peer_max)  # fmt: skip


def test_ac40_request_sent_after_the_refusal_does_not_reset_it(stub_share, monkeypatch):
    """Le refus précède toujours la requête ici : le serveur doit encore être là pour la lire.

    Fermé trop tôt, il répond au client par un RST. Windows jette alors le 503 non lu et `recv`
    lève `WinError 10053` ; Linux garde le 503, mais `SO_ERROR` montre le RST.
    """
    # Le budget réel est le test suivant : celui-ci ne doit pas dépendre d'un runner chargé.
    monkeypatch.setattr("service.http_kit.REFUSAL_DRAIN_S", WAIT_S)
    share, engine = stub_share
    with hold_connections(share, CONNECTIONS_MAX):
        with socket.create_connection((LOOPBACK, port_of(share)), timeout=WAIT_S) as conn:
            assert conn.recv(1, socket.MSG_PEEK) == b"H"  # le refus est là, encore non lu
            time.sleep(LATE_REQUEST_S)
            conn.sendall(get_line(STUB_PATH))
            time.sleep(LATE_REQUEST_S)
            assert conn.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0
            answer = b""
            while chunk := conn.recv(1 << 16):
                answer += chunk

    assert answer.startswith(b"HTTP/1.0 503 ")
    assert engine.calls == 0


def test_ac40_silent_client_holds_accept_for_a_bounded_time(stub_share):
    share, _ = stub_share
    client, accepted = socket.socketpair()
    with client, accepted:
        started = time.monotonic()
        share._httpd._turn_away(accepted)
        assert time.monotonic() - started < CLOSE_LIMIT_S / 2
        assert client.recv(1 << 16).startswith(b"HTTP/1.0 503 ")


def test_dripped_request_cannot_renew_the_deadline(stub_share, monkeypatch):
    monkeypatch.setattr(ShareHandler, "timeout", SHORT_READ_S)
    share, _ = stub_share
    started = time.monotonic()
    with socket.create_connection((LOOPBACK, port_of(share)), timeout=WAIT_S) as conn:
        conn.sendall(b"GET /")
        try:
            while time.monotonic() - started < WAIT_S:
                conn.sendall(b"a")
                time.sleep(SHORT_READ_S / 4)
        except OSError:
            pass

    assert time.monotonic() - started < CLOSED_IN_TIME_S


def test_connection_accepted_before_closing_gets_a_refusal(stub_share):
    """Sinon elle survivrait à son jeton : `guest_launcher` répondrait au lobby suivant."""
    share, engine = stub_share
    with socket.create_connection((LOOPBACK, port_of(share)), timeout=WAIT_S) as conn:
        conn.sendall(b"GET ")
        wait_free_slots(share, CONNECTIONS_MAX - 1)
        share.close()
        conn.sendall(get_line(STUB_PATH)[len(b"GET ") :])
        answer = b""
        while chunk := conn.recv(1 << 16):
            answer += chunk

    assert_refused(answer, STUB_TOKEN)
    assert engine.calls == 0


def test_close_is_idempotent(stub_share):
    share, _ = stub_share
    closers = [threading.Thread(target=share.close) for _ in range(3)]
    for closer in closers:
        closer.start()
    for closer in closers:
        closer.join(WAIT_S)

    share.close()

    assert is_closed(port_of(share))


def test_close_right_after_opening_does_not_hang():
    for _ in range(20):
        share = ShareServer(StubEngine(), STUB_TOKEN, 0, POLL_S, peer_max=PEER_MAX)
        closer = threading.Thread(target=share.close, daemon=True)
        closer.start()
        closer.join(WAIT_S)
        assert not closer.is_alive()


@pytest.mark.parametrize("entered", [None, PUBLIC_ADDRESS])
def test_rematch_rebinds_right_after_a_download(engine_rig, monkeypatch, entered):
    """Un téléchargement laisse une connexion en TIME_WAIT sur le port."""
    detect(monkeypatch, LAN_ADDRESS)
    rig = engine_rig
    duel = Duel(rig)
    engine = duel.engine
    port = rig.runtime["share_port"]
    if entered:
        assert engine.set_invite_address(entered)[0]
    first = share_path(duel.state()["invite"])
    assert request(port, "GET", first)[0] == 200
    duel.start_match()
    assert is_closed(port)
    duel.at_match(duel.state()["config"]["duration_s"])
    duel.finish()
    for mod in duel.mods.values():
        mod.restart(1)
        mod.seq = 1

    assert engine.action("rematch")[0]
    state = rig.wait("lobby", "error")

    assert state["phase"] == "lobby", state["error"]
    assert state["invite"]["share_available"] is True
    second = share_path(state["invite"])
    assert second != first
    assert_refused(raw(port, get_line(first)), token_of(state["invite"]))
    assert request(port, "GET", second)[0] == 200


# -- AC41 --------------------------------------------------------------------
def test_ac41_token_stays_out_of_every_record(lobby, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    invite = lobby.state()["invite"]
    token = token_of(invite)
    port = share_port_of(lobby)
    rig = lobby.rig

    assert request(port, "GET", share_path(invite))[0] == 200
    for path in (f"/{token}/other.bat", f"/{token}", "/x"):
        assert_refused(raw(port, get_line(path)), token)
    assert_refused(raw(port, get_line(share_path(invite), "POST")), token)
    match_id = lobby.match_id
    leave_lobby(rig)

    records = json.dumps(rig.journal(match_id))
    files = [path for path in rig.matches.rglob("*") if path.is_file()]
    captured = capfd.readouterr()
    assert files
    assert token not in records
    assert token not in json.dumps(lobby.state()["logs"])
    assert token not in caplog.text
    assert token not in captured.out + captured.err
    for path in files:
        assert token.encode() not in path.read_bytes()


# -- AC42 --------------------------------------------------------------------
@pytest.fixture
def taken_port(runtime):
    with socket.socket() as holder:
        holder.bind(("", runtime["share_port"]))
        holder.listen()
        yield holder


@pytest.mark.parametrize("check", [False, True])
def test_ac42_taken_port_keeps_the_lobby_and_the_save(
    engine_rig, monkeypatch, taken_port, api_port, check
):
    """Phase 4 : le lobby reste ouvert, mais enregistrer un lanceur sans go est refusé."""
    detect(monkeypatch, LAN_ADDRESS)
    engine = engine_rig.build()
    state = start_lobby(engine_rig, launcher_check=check)
    invite = state["invite"]

    assert state["phase"] == "lobby"
    assert invite["share_available"] is False
    assert invite["link"] is None and invite["qr_text"] is None
    text = invite["share_text"]
    assert "unavailable" in text and text.isascii()
    assert str(engine_rig.runtime["share_port"]) in text
    assert "Free that port and restart the lobby" in text
    assert invite["launcher_refused"] == text
    assert "launcher_code" not in invite
    with pytest.raises(LauncherRefused, match="launcher.*unavailable"):
        engine.guest_launcher()
    status, _, body = request(api_port(engine), "GET", LAUNCHER_ROUTE)
    assert status == 409
    assert text in json.loads(body)["error"]


@pytest.mark.parametrize("check", [False, True])
@pytest.mark.parametrize("blocked_side", ["A", "B"])
def test_p7_failed_referee_listener_only_refuses_its_own_launcher(
    engine_rig, monkeypatch, api_port, check, blocked_side
):
    detect(monkeypatch, LAN_ADDRESS)
    share_server = engine_module.ShareServer

    def open_share(*args, **kwargs):
        if kwargs["side"] == blocked_side:
            raise OSError("port already in use")
        return share_server(*args, **kwargs)

    monkeypatch.setattr(engine_module, "ShareServer", open_share)
    engine = engine_rig.build()
    start_lobby(engine_rig, mode="referee", launcher_check=check)
    local_port = api_port(engine)
    for side in ("A", "B"):
        state = json.loads(request(local_port, "GET", "/api/state")[2])
        invite = state["invite"]["A"] if side == "A" else state["invite"]
        status, _, body = request(local_port, "GET", LAUNCHER_ROUTE + f"?side={side}")
        if side == blocked_side:
            assert not invite["share_available"]
            assert invite["link"] is None and invite["qr_text"] is None
            assert "launcher_code" not in invite
            assert invite["launcher_refused"] == invite["share_text"]
            with pytest.raises(LauncherRefused):
                engine.side_launcher(side)
            assert status == 409
            assert invite["launcher_refused"] in json.loads(body)["error"]
        else:
            assert invite["share_available"]
            assert status == 200
            assert body == served_by_the_link(invite) == engine.side_launcher(side)
            assert launcher_context(body)["side"] == side
            if check:
                assert invite["launcher_code"] == launcher_code(body)


@pytest.fixture
def referee_share_ports(engine_rig):
    """Réserver les deux ports de partage pendant le choix des ports RCON.

    Sous Windows, le premier port dynamique alloué après B peut être B + 1,
    qui est déjà destiné au partage de A. Les deux réservations restent sans écoute.
    """
    runtime = engine_rig.runtime
    with socket.socket() as port_b, socket.socket() as port_a:
        for offset, holder in ((0, port_b), (engine_module.SIDE_A_SHARE_OFFSET, port_a)):
            claim_address(holder)
            holder.bind(("", runtime["share_port"] + offset))
        runtime["ports"] = free_ports(runtime)
        yield {"A": port_a, "B": port_b}


@pytest.mark.parametrize("iteration", range(24))
def test_p21_referee_lobby_publishes_actual_listener_availability(
    engine_rig, monkeypatch, api_port, referee_share_ports, iteration
):
    """24 vrais démarrages, deux modes de code et chaque panne de côté, sans attendre le partage."""
    detect(monkeypatch, LAN_ADDRESS)
    blocked_side = (None, "A", "B")[iteration % 3]
    check = bool(iteration % 2)
    engine = engine_rig.build()
    for side, holder in referee_share_ports.items():
        assert holder.getsockname()[1] == engine._share_port(side)
        assert all(ports["rcon"] != engine._share_port(side)
                   for ports in engine_rig.runtime["ports"].values())
        # Seul le camp en panne reste réservé pendant les requêtes et la sonde TCP.
        if side != blocked_side:
            holder.close()
    first = start_lobby(engine_rig, mode="referee", launcher_check=check)
    local_port = api_port(engine)
    current = json.loads(request(local_port, "GET", "/api/state")[2])
    for side in ("A", "B"):
        invite = current["invite"]["A"] if side == "A" else current["invite"]
        initial = first["invite"]["A"] if side == "A" else first["invite"]
        available = side != blocked_side
        assert initial["share_available"] is available
        assert invite["share_available"] is available
        assert is_closed(engine._share_port(side)) is not available
        status, _, body = request(local_port, "GET", LAUNCHER_ROUTE + f"?side={side}")
        if available:
            assert status == 200
            assert body == served_by_the_link(invite) == engine.side_launcher(side)
            assert launcher_context(body)["side"] == side
            assert ("launcher_code" in invite) is check
            if check:
                assert invite["launcher_code"] == launcher_code(body)
        else:
            assert status == 409
            assert invite["link"] is None and invite["qr_text"] is None
            assert "launcher_code" not in invite
            assert invite["launcher_refused"] in json.loads(body)["error"]
            with pytest.raises(LauncherRefused):
                engine.side_launcher(side)


@pytest.mark.parametrize("read", ["snapshot", "api", "launcher"])
def test_p21_late_binding_and_revocation_are_visible_on_the_first_read(
    start_share, monkeypatch, api_port, read
):
    engine, _, _ = start_share
    monkeypatch.setattr(engine, "_read_mod", lambda: ())
    assert engine.set_invite_address(LAN_ADDRESS)[0]
    engine._close_share()
    before = engine.snapshot()["invite"]
    assert not before["share_available"] and not before["A"]["share_available"]
    engine._share_token, engine._share_token_a = STUB_TOKEN, "f" * 32
    with engine.lock:
        engine._open_share()
    assert engine._share is not None and engine._share_a is not None
    local_port = api_port(engine)

    def current():
        if read == "api":
            return json.loads(request(local_port, "GET", "/api/state")[2])["invite"]
        if read == "launcher":
            for side in ("A", "B"):
                engine.side_launcher(side)
            return engine.state.invite
        return engine.snapshot()["invite"]

    # No pump pass, sleep or retry between binding and the first read.
    invite = current()
    for side in ("A", "B"):
        card = invite["A"] if side == "A" else invite
        assert card["share_available"] is True
        assert served_by_the_link(card) == engine.side_launcher(side)
    assert before["share_available"] is False  # Earlier snapshots remain historical values.

    engine._share_a.revoke()
    if read == "launcher":
        with pytest.raises(LauncherRefused):
            engine.side_launcher("A")
        invite = engine.state.invite
    else:
        invite = current()
    assert invite["A"]["share_available"] is False
    assert invite["A"]["link"] is None and invite["A"]["qr_text"] is None
    assert "launcher_code" not in invite["A"]
    assert invite["share_available"] is True
    status, _, _ = request(local_port, "GET", LAUNCHER_ROUTE + "?side=A")
    assert status == 409
    assert served_by_the_link(invite) == engine.side_launcher("B")


@pytest.fixture
def lobby_on_taken_port(engine_rig, monkeypatch, taken_port):
    detect(monkeypatch, LAN_ADDRESS)
    return Lobby(engine_rig, PRESET)


def test_ac42_entered_address_keeps_the_notice(lobby_on_taken_port):
    lobby = lobby_on_taken_port

    assert lobby.engine.set_invite_address(PUBLIC_ADDRESS)[0]

    invite = lobby.state()["invite"]
    assert invite["address"] == PUBLIC_ADDRESS
    assert invite["share_available"] is False
    assert "share_text" in invite
    assert invite["launcher_refused"] == invite["share_text"]
    with pytest.raises(LauncherRefused):
        lobby.engine.guest_launcher()


def test_ac42_notice_lives_in_the_lobby_only(lobby_on_taken_port):
    lobby = lobby_on_taken_port

    assert lobby.engine.action("cancel")[0]
    lobby.rig.wait("idle")

    assert "share_text" not in lobby.state()["invite"]


def test_ac42_notice_is_absent_when_the_listener_runs(lobby):
    assert "share_text" not in lobby.state()["invite"]


def test_ac42_notice_is_absent_in_mock(mock_lobby):
    assert "share_text" not in mock_lobby.snapshot()["invite"]


# -- UI : lecture statique, le rendu se vérifie à la main ---------------------


def ui_script() -> str:
    return (UI_DIR / "app.js").read_text("utf-8")


def invite_card() -> str:
    script = ui_script()
    return script[script.index("function inviteCard()") : script.index("function renderLive()")]


def qr_capacity(level: str, version: int) -> int:
    """Octets que la bibliothèque livrée range dans ce QR, lus dans sa propre table."""
    source = (UI_DIR / "vendor" / "qrcode.js").read_text("utf-8")
    table = source[source.index("RS_BLOCK_TABLE = [") : source.index("var qrRSBlock")]
    rows = [
        [int(value) for value in row.split(",")]
        for row in re.findall(r"\[(\d+(?:, *\d+)+)\]", table)
    ]
    assert len(rows) == QR_VERSIONS * len(QR_LEVELS)
    row = rows[(version - 1) * len(QR_LEVELS) + QR_LEVELS.index(level)]
    # Triplets : nombre de blocs, taille totale, taille des données.
    data_bytes = sum(row[i] * row[i + 2] for i in range(0, len(row), 3))
    return (data_bytes * BITS_PER_BYTE - QR_HEADER_BITS) // BITS_PER_BYTE


def test_ac37_ui_no_longer_knows_the_old_scheme():
    files = [path for path in UI_DIR.rglob("*") if path.is_file()]

    assert files
    assert [path for path in files if b"pzduel://" in path.read_bytes()] == []


def test_ac37_qr_and_copy_carry_the_text_of_the_invite():
    script = ui_script()
    qr = script[script.index("function renderQr()") : script.index("function renderLogs()")]

    assert "const text = (S.invite || {}).qr_text;" in qr
    assert "qr.addData(text);" in qr
    assert "copy(S.invite.link)" in script


def test_ac37_ui_saves_the_launcher_of_the_api():
    script = ui_script()

    assert f"fetch('{LAUNCHER_ROUTE}')" in script
    assert f"const LAUNCHER_FILE = '{LAUNCHER_NAME}';" in script


def test_ac60_ui_shows_the_note_of_the_invite():
    assert "${inv.rematch_note ? `<p class=\"hint\">${esc(inv.rematch_note)}</p>` : ''}" in invite_card()
    assert REMATCH_NOTE_TEXT not in ui_script()


@pytest.mark.parametrize(
    "shown",
    [
        "esc(inv.link)",
        "esc(inv.scope_text)",
        "esc(inv.share_text)",
        "esc(inv.launcher_refused)",
        'data-action="save-launcher"',
        'data-action="set-address"',
        'id="f-address"',
    ],
)
def test_invite_screen_shows_what_the_service_says(shown):
    assert shown in invite_card()


def test_invite_screen_asks_for_an_address_when_there_is_none():
    assert "inv.needs_address ? 'err' : 'notice'" in invite_card()


def test_manual_block_stays_for_a_linux_guest():
    """H2 : l'invité Linux n'a pas de `.bat`. Sans adresse, `ip` serait une adresse inutilisable."""
    card = invite_card()
    block = card[card.index("${inv.needs_address ? '' :") :]

    assert "${esc(inv.ip)}:${inv.port}" in block
    assert "esc(inv.password)" in block


def test_address_entry_survives_the_poll():
    """`poll` réécrit l'écran : le champ et le QR doivent tenir à cette cadence."""
    script = ui_script()

    assert "if (inner === shown) return;" in script
    assert "if (ev.target.id === 'f-address') addressDraft = ev.target.value;" in script
    assert 'value="${esc(addressDraft)}"' in invite_card()
    assert "box.dataset.text === text" in script


def test_qr_holds_the_link_of_the_longest_host(lobby):
    assert len(LONGEST_HOST) == 253
    assert lobby.engine.set_invite_address(LONGEST_HOST)[0]
    text = lobby.state()["invite"]["qr_text"]
    assert LONGEST_HOST in text

    (level,) = re.findall(r"qrcode\(0, '([LMQH])'\)", ui_script())

    assert len(text.encode("ascii")) <= qr_capacity(level, QR_VERSIONS)


# Both transports use the actual coordinator, journal and invitation authority.
@contextmanager
def start_lobby_context(runtime, tmp_path, timeout_s):
    from test_phase4 import CoordinatorMatch

    runtime.update(go_timeout_s=timeout_s, go_poll_s=0.25, go_request_timeout_s=2)
    mono = SimpleNamespace(now=10.0)
    wall = SimpleNamespace(now=1000.0)
    engine = Engine("real", runtime=runtime, clock=lambda: wall.now, monotonic=lambda: mono.now)
    engine._change_state(lambda current: setattr(current, "config", {
        "mode": "referee", "host_password": "secret-A", "password": "secret-B", "code": "TEST"
    }))
    match = CoordinatorMatch(engine, tmp_path / "http-start", wall)
    match.shutdown = lambda: True  # no servers exist in this coordinator double
    engine._match = match
    match.enter_phase("contract")
    match.enter_phase("lobby")
    engine._share_token, engine._share_token_a = STUB_TOKEN, "f" * 32
    try:
        yield engine, mono, match
    finally:
        engine._close_share()
        match.close()


@pytest.fixture
def start_share(runtime, tmp_path, request):
    """Real listeners for network, concurrency, launcher and lifecycle tests."""
    runtime["share_port"] = share_port_pair()
    with start_lobby_context(runtime, tmp_path, getattr(request, "param", 12)) as context:
        engine, _, _ = context
        engine._open_share()
        assert engine._share is not None and engine._share_a is not None, engine.state.logs
        yield context


@pytest.fixture
def start_http(runtime, tmp_path):
    """Request parsing and state transitions need no listening port or thread."""
    with start_lobby_context(runtime, tmp_path, 12) as context:
        yield context


def handle_start_bytes(engine, side, data):
    """Run the actual ShareHandler on bytes, including duplicate or malformed headers."""
    token = engine._share_token_a if side == "A" else engine._share_token
    server = SimpleNamespace(
        engine=engine_module._SideShare(engine, side), side=side,
        lobby_id=engine.state.start.lobby_id, closed=threading.Event(),
        start_routes={name: f"/{token}/{name}".encode() for name in ("ready", "start")},
        route=f"/{token}/{LAUNCHER_NAME}".encode(),
        request_timeout_s=engine.go_timing["go_request_timeout_s"],
    )
    incoming, outgoing = io.BytesIO(data), io.BytesIO()
    connection = Mock(spec=socket.socket)
    connection.makefile.return_value = io.BytesIO()
    connection.recv_into.side_effect = incoming.readinto
    connection.recv.side_effect = incoming.read
    connection.sendall.side_effect = outgoing.write
    ShareHandler(connection, (LOOPBACK, 0), server)
    return outgoing.getvalue()


@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("method,contract,expected", [
    ("GET", "2", 200), ("POST", "2", 200),
    ("GET", "02", 400), ("POST", "2\r\nX-PZDuel-Start-Contract: 2", 400),
])
def test_start_handler_matches_tcp(start_share, side, method, contract, expected):
    """The same frozen clock and idempotent readiness make the full response comparable."""
    engine, _, _ = start_share
    listener = engine._share_a if side == "A" else engine._share
    token = engine._share_token_a if side == "A" else engine._share_token
    suffix = "ready" if method == "POST" else "start"
    body = json.dumps(ready_body(engine, side)).encode() if method == "POST" else b""
    data = (f"{method} /{token}/{suffix} HTTP/1.1\r\nHost: x\r\n"
            f"X-PZDuel-Start-Contract: {contract}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body
    wire = raw(port_of(listener), data)
    assert split_answer(wire)[0] == expected
    assert handle_start_bytes(engine, side, data) == wire


def start_request(engine, side="B", method="GET", *, body=None, path=None, headers=None):
    listener = engine._share_a if side == "A" else engine._share
    token = engine._share_token_a if side == "A" else engine._share_token
    if path is None:
        path = f"/{token}/{'ready' if method == 'POST' else 'start'}"
    return request(port_of(listener), method, path, body, headers=headers)


def ready_body(engine, side="B"):
    return {"side": side, "lobby_id": engine.state.start.lobby_id}


def start_json(answer, code=200):
    status, headers, body = answer
    assert status == code, body
    assert headers["Cache-Control"] == "no-store"
    assert headers["Content-Type"].startswith("application/json")
    assert b"secret-A" not in body and b"secret-B" not in body
    return json.loads(body)


@pytest.fixture(params=[{}, {"X-PZDuel-Start-Contract": "2"}], ids=["legacy", "contract2"])
def contract_headers(request):
    return request.param


def test_p6_concurrent_ready_and_status_are_side_bound_and_idempotent(
    start_share, contract_headers, monkeypatch,
):
    from concurrent.futures import ThreadPoolExecutor
    from test_phase4 import start_records

    engine, _, match = start_share
    assert engine._share._httpd.request_timeout_s == 2
    assert engine.runtime["upnp"]["request_timeout_s"] == 3
    assert start_json(start_request(engine, headers=contract_headers))["go"] is None
    wait_free_slots(engine._share, CONNECTIONS_MAX)

    # Prove four requests reach the server together, even on a fast runner.
    # A client receiving its response does not imply its server thread has exited.
    width = 4
    admitted = threading.Barrier(width, timeout=WAIT_S)
    handle = ShareHandler.handle_one_request

    def synchronized(handler):
        admitted.wait()
        return handle(handler)

    monkeypatch.setattr(ShareHandler, "handle_one_request", synchronized)

    def burst(side, method):
        body = ready_body(engine, side) if method == "POST" else None
        listener = engine._share_a if side == "A" else engine._share
        with ThreadPoolExecutor(max_workers=width) as pool:
            answers = list(pool.map(lambda _: start_request(
                engine, side, method, body=body, headers=contract_headers), range(width)))
        replies = [start_json(answer) for answer in answers]
        wait_free_slots(listener, CONNECTIONS_MAX)
        return replies

    for side in ("A", "B"):
        for _ in range(2):
            for status in burst(side, "POST"):
                assert status["side"] == side and status["explicit_ready"] is True
    statuses = [status for _ in range(3) for status in burst("B", "GET")]
    go = engine.state.start.go
    assert go and {s["go"] for s in statuses} == {go}
    assert all(s["launch_authorized"] for s in statuses)
    assert [(r["data"]["start"], r["side"]) for r in start_records(match._journal.path)] == [
        ("ready", "A"), ("ready", "B"), ("go", None)]


def test_p6_delayed_first_status_survives_other_side_arrival(start_share, contract_headers):
    engine, _, match = start_share
    assert engine.set_invite_address(LAN_ADDRESS)[0]
    invite = engine.snapshot()["invite"]
    downloads = {side: request(port_of(engine._share_a if side == "A" else engine._share),
                               "GET", share_path(invite["A"] if side == "A" else invite))
                 for side in ("A", "B")}
    assert all(answer[0] == 200 for answer in downloads.values())
    # Ready operations can return pending; the delayed side has not retrieved go.
    start_json(start_request(engine, "B", "POST", body=ready_body(engine), headers=contract_headers))
    go = start_json(start_request(engine, "A", "POST", body=ready_body(engine, "A"),
                                  headers=contract_headers))["go"]
    match.observe(A="host")
    assert engine._share is not None
    status = start_json(start_request(engine, headers=contract_headers))
    assert status["go"] == go and status["launch_authorized"]
    match.observe(B="guest")
    assert engine.state.start.phase == "complete"
    # Completion is sticky; a disconnect must still leave the same downloads available.
    match.observe(B=None)
    assert engine.snapshot()["invite"] == invite
    for side in ("A", "B"):
        listener = engine._share_a if side == "A" else engine._share
        path = share_path(invite["A"] if side == "A" else invite)
        assert request(port_of(listener), "GET", path) == downloads[side]
    match.enter_phase("running")
    assert engine._share is None and engine._share_a is None


@pytest.mark.parametrize("body", [None, [], {}, {"side": "A"},
    {"side": "A", "lobby_id": "old"}, {"side": "B", "lobby_id": "old"},
    {"side": "B", "lobby_id": [], "extra": True}])
def test_p6_invalid_ready_never_mutates(start_share, body, contract_headers):
    engine, _, _ = start_share
    answer = start_request(engine, method="POST", body=body, headers=contract_headers)
    assert answer[0] in (400, 403, 415)
    assert answer[1]["Cache-Control"] == "no-store"
    assert not any(engine.state.start.explicit_ready.values())


@pytest.mark.parametrize("method,suffix", [("GET", "ready"), ("POST", "start"),
    ("PUT", "ready"), ("HEAD", "start"), ("GET", "start?x=1"),
    ("GET", "start/"), ("POST", "ready/extra"), ("POST", "../api/action")])
def test_p6_strict_routes_and_verbs(start_share, method, suffix, contract_headers):
    engine, _, _ = start_share
    answer = start_request(engine, method=method, path=f"/{STUB_TOKEN}/{suffix}",
                           body=ready_body(engine), headers=contract_headers)
    assert answer[0] in (404, 405)
    assert answer[1]["Cache-Control"] == "no-store"
    assert not any(engine.state.start.explicit_ready.values())


@pytest.mark.parametrize("side", ["A", "B"])
@pytest.mark.parametrize("start_share", [120], indirect=True)
def test_p6_timeout_latch_late_readiness_and_arrival_renewal(start_share, side):
    from test_phase4 import start_records
    engine, mono, match = start_share
    origin = mono.now
    selected = {"X-PZDuel-Start-Contract": "2"}
    other = "B" if side == "A" else "A"
    lobby = engine.state.start.lobby_id
    mono.now = origin + 10
    start_json(start_request(engine, side, "POST", body=ready_body(engine, side)))
    for elapsed in (119, 120):
        mono.now = origin + elapsed
        for headers in ({}, selected):
            status = start_json(start_request(engine, side, headers=headers))
            assert len(status) == (19 if headers else 18)
            assert status["phase"] == "readiness" and status["remaining_s"] == 120 - elapsed
            assert status["deadline"] == 1120
            assert status["go"] is None and not status["launch_authorized"]
            assert status["timeout_latched"] is False
            assert status["timeout_missing"] == ([other] if headers and elapsed == 120 else [])
            if headers:
                assert status["deadline_expired"] is (elapsed == 120)
            else:
                assert "deadline_expired" not in status
    mono.now = origin + 130
    status = start_json(start_request(engine, other, "POST", body=ready_body(engine, other)))
    go = status["go"]
    assert go and status["launch_authorized"] and status["remaining_s"] == 120
    assert status["deadline"] == 1250 and engine._arrival_deadline == origin + 250
    # Retrying the same legacy invitation after readiness expiry uses the fresh arrival window.
    mono.now = origin + 131
    assert start_json(start_request(engine, side))["go"] == go
    mono.now = origin + 250
    for method in ("GET", "POST"):
        for headers in ({}, selected):
            status = start_json(start_request(
                engine, side, method, headers=headers,
                body=ready_body(engine, side) if method == "POST" else None))
            assert len(status) == (19 if headers else 18)
            assert status["phase"] == "arrival" and status["remaining_s"] == 0
            assert status["deadline"] == 1250 and status["timeout_latched"] is False
            assert status["launch_authorized"] is bool(headers)
            assert status["go"] == (go if headers else None)
            assert status["timeout_missing"] == (["A", "B"] if headers else [])
            assert status["pending_decision"] is None and not status["degraded"]
            if headers:
                assert status["deadline_expired"] is True
            else:
                assert "deadline_expired" not in status
            assert status["go_poll_s"] == 0.25 and status["go_request_timeout_s"] == 2
    match.observe(A="arrived-A", B="arrived-B")
    assert engine.state.start.phase == "complete"
    facts = start_records(match._journal.path)
    assert [(r["data"]["start"], r["side"]) for r in facts] == [
        ("ready", side), ("timeout", None), ("ready", other), ("go", None), ("timeout", None)]
    assert [r["data"] for r in facts if r["data"]["start"] == "timeout"] == [
        {"start": "timeout", "lobby_id": lobby, "phase": "readiness", "missing": [other]},
        {"start": "timeout", "lobby_id": lobby, "phase": "arrival", "missing": ["A", "B"]}]


@pytest.mark.parametrize("framing,body,code", [
    ("Content-Type: text/plain\r\nContent-Length: 2", b"{}", 415),
    ("Content-Type: application/json; charset=latin-1\r\nContent-Length: 2", b"{}", 415),
    ("Content-Type: application/json; unknown=utf-8\r\nContent-Length: 2", b"{}", 415),
    ("Content-Type: application/json; charset=utf-8; charset=utf-8\r\nContent-Length: 2", b"{}", 415),
    ("Content-Type: application/json\r\nContent-Type: application/json\r\nContent-Length: 2", b"{}", 415),
    ("Content-Length: 2\r\nContent-Length: 2", b"{}", 400),
    ("Transfer-Encoding: chunked", b"0\r\n\r\n", 400),
    ("Content-Length: +2", b"{}", 400),
    ("Content-Length: 99999999999999999999999999999999", b"", 413),
    ("Content-Length: 1025", b"x" * 1025, 413),
    ("Content-Length: 1", b"{", 400),
    ("Content-Length: 1", b"\xff", 400),
    ("Content-Length: 0", b"", 400),
    ("Content-Length: 23", b'{"side":"B","side":"A"}', 400),
])
def test_p6_framing_and_json_are_checked_before_mutation(start_http, framing, body, code, contract_headers):
    engine, _, _ = start_http
    head = (f"POST /{STUB_TOKEN}/ready HTTP/1.1\r\nHost: x\r\n"
            f"Content-Type: application/json\r\n{framing}\r\n\r\n").encode()
    # Content-type cases supply their own type (and deliberately duplicated types).
    if framing.startswith("Content-Type:"):
        head = head.replace(b"Content-Type: application/json\r\n", b"", 1)
    for name, value in contract_headers.items():
        head = head.replace(b"Host: x\r\n", f"Host: x\r\n{name}: {value}\r\n".encode())
    answer = handle_start_bytes(engine, "B", head + body)
    status, headers, response = split_answer(answer)
    assert status == code
    assert b"Cache-Control: no-store" in headers
    assert json.loads(response)["ok"] is False
    assert STUB_TOKEN.encode() not in answer
    assert set(json.loads(response)) == {"ok", "error"}
    assert not any(engine.state.start.explicit_ready.values())


@pytest.mark.parametrize("content_type", [
    "application/json", "application/json; charset=utf-8", "application/json;charset=utf-8",
    'application/json; charset="utf-8"', 'Application/JSON; CHARSET="UTF-8"',
])
def test_p6_equivalent_json_content_types_are_accepted(start_http, content_type, contract_headers):
    engine, _, _ = start_http
    body = json.dumps(ready_body(engine)).encode()
    head = (f"POST /{STUB_TOKEN}/ready HTTP/1.1\r\nHost: x\r\n"
            f"Content-Type: {content_type}\r\nContent-Length: {len(body)}\r\n\r\n").encode()
    for name, value in contract_headers.items():
        head = head.replace(b"Host: x\r\n", f"Host: x\r\n{name}: {value}\r\n".encode())
    status, _, response = split_answer(handle_start_bytes(engine, "B", head + body))
    assert status == 200
    assert json.loads(response)["explicit_ready"] is True


@pytest.mark.parametrize("side", ["A", "B"])
def test_p6_wrong_token_side_lobby_and_non_lobby_are_refused(start_share, side, monkeypatch, contract_headers):
    engine, _, _ = start_share
    other = "B" if side == "A" else "A"
    for suffix, method in (("ready", "POST"), ("start", "GET")):
        answer = start_request(engine, side, method, body=ready_body(engine, side),
                               path=f"/{'0' * 32}/{suffix}", headers=contract_headers)
        assert answer[0] in (404, 405)
        assert answer[1]["Cache-Control"] == "no-store"
    start_json(start_request(engine, side, "POST", body=ready_body(engine, other), headers=contract_headers), 403)
    start_json(start_request(engine, side, "POST", body={"side": side, "lobby_id": "old"},
                             headers=contract_headers), 403)
    assert not any(engine.state.start.explicit_ready.values())
    # Keep the socket open to prove application checks also enforce the match phase.
    with monkeypatch.context() as patch:
        patch.setattr(engine, "_close_share", lambda: None)
        engine._match.enter_phase("running")
    start_json(start_request(engine, side, headers=contract_headers), 410)
    start_json(start_request(engine, side, "POST", body=ready_body(engine, side), headers=contract_headers), 410)
    assert not any(engine.state.start.explicit_ready.values())


@pytest.mark.parametrize("drip", [False, True])
def test_p6_total_deadline_covers_headers_and_slow_body(start_share, drip, contract_headers):
    engine, _, _ = start_share
    engine._share._httpd.request_timeout_s = SHORT_READ_S
    port = port_of(engine._share)
    body = json.dumps(ready_body(engine)).encode()
    head = (f"POST /{STUB_TOKEN}/ready HTTP/1.1\r\nHost: x\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode()
    for name, value in contract_headers.items():
        head = head.replace(b"Host: x\r\n", f"Host: x\r\n{name}: {value}\r\n".encode())
    started = time.monotonic()
    with socket.create_connection((LOOPBACK, port), timeout=WAIT_S) as conn:
        # Spend most of the budget on the head; the body must not get a fresh budget.
        conn.sendall(head[:-2])
        time.sleep(SHORT_READ_S * 0.65)
        conn.sendall(head[-2:])
        if drip:
            for byte in body[:5]:
                try:
                    conn.sendall(bytes([byte]))
                    time.sleep(SHORT_READ_S / 10)
                except OSError:
                    break
        answer = b""
        try:
            while chunk := conn.recv(4096):
                answer += chunk
        except ConnectionResetError:
            pass
        response_elapsed = time.monotonic() - started
        # FIN ends the response, but the read half must remain open for late request bytes.
        time.sleep(LATE_REQUEST_S)
        assert engine._share._httpd._slots._value == CONNECTIONS_MAX - 1
        conn.sendall(b"late body bytes")
        conn.shutdown(socket.SHUT_WR)
    assert response_elapsed < SHORT_READ_S * 1.8
    assert split_answer(answer)[0] == 408
    assert b"Cache-Control: no-store" in answer
    wait_free_slots(engine._share, CONNECTIONS_MAX)
    assert not any(engine.state.start.explicit_ready.values())


@pytest.mark.parametrize("operation", ["submit_ready", "start_status"])
@pytest.mark.parametrize("termination", ["cancel", "error", "shutdown", "rematch", "close"])
def test_p6_admitted_request_rechecks_authority_after_invalidation(
    start_share, monkeypatch, operation, termination, contract_headers
):
    from concurrent.futures import ThreadPoolExecutor
    engine, _, _ = start_share
    listener = engine._share
    port = port_of(listener)
    old_lobby = engine.state.start.lobby_id
    admitted, release = threading.Event(), threading.Event()
    original = getattr(engine, operation)

    def paused(*args, **kwargs):
        admitted.set()
        assert release.wait(WAIT_S)
        return original(*args, **kwargs)

    monkeypatch.setattr(engine, operation, paused)
    method = "POST" if operation == "submit_ready" else "GET"
    path = f"/{STUB_TOKEN}/{'ready' if method == 'POST' else 'start'}"
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(request, port, method, path,
                              ready_body(engine) if method == "POST" else None, headers=contract_headers)
        assert admitted.wait(WAIT_S)
        started = time.monotonic()
        try:
            if termination == "cancel":
                engine._cancel_state()
            elif termination == "error":
                engine._fail("test failure")
            elif termination == "shutdown":
                assert engine.shutdown()
            else:
                engine._close_share()
                if termination == "rematch":
                    with engine.lock:
                        engine._invalidate_start("rematch")
                    engine._match.enter_phase("contract")
                    engine._match.enter_phase("lobby")
                    engine._share_token, engine._share_token_a = "e" * 32, "d" * 32
                    engine._open_share()
            assert time.monotonic() - started < CLOSE_LIMIT_S
            assert not listener._thread.is_alive()
            assert lock_is_free(engine)
        finally:
            release.set()
        start_json(pending.result(timeout=WAIT_S), 410)
    assert not any(engine.state.start.explicit_ready.values())
    assert engine.state.start.go is None
    if termination == "rematch":
        assert engine.state.start.lobby_id != old_lobby
        assert request(port, "GET", path)[0] == 404
        assert start_json(start_request(engine, headers=contract_headers))["explicit_ready"] is False


def test_p6_incomplete_request_admitted_before_close_cannot_apply_to_rematch(start_share, contract_headers):
    engine, _, _ = start_share
    listener = engine._share
    with socket.create_connection((LOOPBACK, port_of(listener)), timeout=WAIT_S) as conn:
        conn.sendall(b"POST ")
        wait_free_slots(listener, CONNECTIONS_MAX - 1)
        engine._close_share()
        with engine.lock:
            engine._invalidate_start("rematch")
        engine._match.enter_phase("contract")
        engine._match.enter_phase("lobby")
        engine._share_token, engine._share_token_a = "e" * 32, "d" * 32
        engine._open_share()
        body = json.dumps(ready_body(engine)).encode()
        selection = "".join(f"{name}: {value}\r\n" for name, value in contract_headers.items())
        conn.sendall((f"/{STUB_TOKEN}/ready HTTP/1.1\r\n{selection}Content-Type: application/json\r\n"
                      f"Content-Length: {len(body)}\r\n\r\n").encode() + body)
        answer = b""
        while chunk := conn.recv(4096):
            answer += chunk
    assert split_answer(answer)[0] == 410
    assert not any(engine.state.start.explicit_ready.values())


def test_p6_real_lobby_listener_captures_the_published_lobby(lobby):
    engine = lobby.engine
    lobby_id = lobby.state()["start"]["lobby_id"]
    assert engine._share._httpd.lobby_id == lobby_id
    pending = start_json(start_request(engine, method="POST", body=ready_body(engine)))
    assert pending["lobby_id"] == lobby_id and pending["explicit_ready"]
    assert not pending["launch_authorized"]
    go = engine.submit_ready("A", lobby_id)["go"]
    assert start_json(start_request(engine))["go"] == go


@pytest.mark.parametrize("side", ["A", "B"])
def test_p6_configured_status_deadline_also_bounds_incomplete_headers(start_share, side, contract_headers):
    engine, _, _ = start_share
    listener = engine._share_a if side == "A" else engine._share
    assert listener._httpd.request_timeout_s == 2
    started = time.monotonic()
    with socket.create_connection((LOOPBACK, port_of(listener)), timeout=WAIT_S) as conn:
        # Once the route is identified, its configured total budget bounds the headers.
        token = engine._share_token_a if side == "A" else engine._share_token
        selection = "".join(f"{name}: {value}\r\n" for name, value in contract_headers.items())
        conn.sendall(f"GET /{token}/start HTTP/1.1\r\n{selection}Host:".encode())
        assert conn.recv(4096) == b""
    assert 1.5 < time.monotonic() - started < 3
    wait_free_slots(listener, CONNECTIONS_MAX)


@pytest.mark.parametrize("method,suffix", [("POST", "ready"), ("GET", "start")])
def test_p6_start_routes_keep_the_peer_cap_and_leave_room_for_another_peer(
    start_share, method, suffix, contract_headers,
):
    engine, _, _ = start_share
    listener = engine._share
    port = port_of(listener)
    with hold_connections(listener, PEER_MAX):
        head = get_line(f"/{STUB_TOKEN}/{suffix}", method)
        selection = "".join(f"{name}: {value}\r\n" for name, value in contract_headers.items()).encode()
        head = head[:-2] + selection + b"\r\n"
        answer = raw(port, head)
        assert answer == turned_away(CONNECTIONS_MAX)
        assert not any(engine.state.start.explicit_ready.values())
        with socket.create_connection((LOOPBACK, port), timeout=WAIT_S,
                                      source_address=(OTHER_LOOPBACK, 0)) as conn:
            head = get_line(f"/{STUB_TOKEN}/start")
            conn.sendall(head[:-2] + selection + b"\r\n")
            answer = b""
            while chunk := conn.recv(4096):
                answer += chunk
        assert split_answer(answer)[0] == 200
        assert b"Cache-Control: no-store" in answer


def test_p6_start_transitions_and_refusals_never_log_submitted_secrets(start_share, caplog, capfd):
    from test_phase4 import start_records
    engine, _, match = start_share
    caplog.set_level(logging.DEBUG)
    submitted = "submitted-secret-marker"
    bad = start_request(engine, method="POST", body={"side": "B", "lobby_id": submitted})
    start_json(bad, 403)
    start_json(start_request(engine, method="POST", body=ready_body(engine)))
    records = json.dumps(start_records(match._journal.path))
    captured = capfd.readouterr()
    for secret in (STUB_TOKEN, engine._share_token_a, "secret-A", "secret-B", submitted):
        assert secret not in records + caplog.text + captured.out + captured.err
        assert secret.encode() not in bad[2]


@pytest.mark.parametrize("method,suffix", [("POST", "ready"), ("GET", "start")])
def test_p6_normalized_request_targets_do_not_alias_start_routes(start_share, method, suffix, contract_headers):
    engine, _, _ = start_share
    answer = start_request(engine, method=method, path=f"//{STUB_TOKEN}/{suffix}",
                           body=ready_body(engine) if method == "POST" else None, headers=contract_headers)
    assert answer[0] in (404, 405)
    assert answer[1]["Cache-Control"] == "no-store"
    assert not any(engine.state.start.explicit_ready.values())
