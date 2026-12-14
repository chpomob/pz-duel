"""L'API locale ne répond qu'à son interface : ni page web étrangère, ni rebinding DNS."""

from __future__ import annotations

import http.client
import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from doubles.waiting import WAIT_S

from service.api import (
    BODY_MAX,
    CONNECTIONS_MAX,
    IDENTIFIER_FIELDS,
    OBJECT_FIELDS,
    IDENTIFIER_MAX,
    PROTOCOL_REFUSED,
    PROTOCOL_REFUSALS,
    Handler,
    is_identifier,
    make_server,
)
from service.engine import ACTIONS, Engine, load_presets
from service.http_kit import REQUEST_READ_S
from service.share import ShareServer
from test_contract import Lobby
from test_snapshots import engine_rig  # noqa: F401 - fixture du banc moteur
from test_upnp import igd, upnp_rig  # noqa: F401 - fixtures du faux IGD

SECRET = "mot-de-passe-joueur"
JSON_TYPE = "application/json"
# `shutdown` attend un tour de `serve_forever` : la valeur par défaut coûte 0,5 s par test.
POLL_S = 0.01
SHORT_READ_S = 0.1
# Borne affirmée, pas une patience : sous la moitié du délai d'en-tête par défaut, une fermeture
# prouve que le délai court posé par le test a servi, et non le défaut du service.
CLOSED_IN_TIME_S = REQUEST_READ_S / 2
HELD = 3
ACTION_BODY = json.dumps({"action": "start", "preset": "demo"}).encode()
OTHER_PORT = 1
LOCAL_NAMES = ("127.0.0.1", "localhost")
FOREIGN_ORIGINS = (
    "http://evil.example",
    "http://evil.example:{port}",
    f"http://127.0.0.1:{OTHER_PORT}",
    "https://127.0.0.1:{port}",
    "null",
)
FOREIGN_HOSTS = ("evil.example:{port}", f"127.0.0.1:{OTHER_PORT}", "127.0.0.1", "localhost")
FOREIGN_TYPES = (
    "text/plain",
    "text/plain; charset=utf-8",
    "application/x-www-form-urlencoded",
    "multipart/form-data; boundary=x",
    None,
)


class RecordingEngine:
    """Tient lieu de moteur : une action qui l'atteint lancerait de vrais processus."""

    def __init__(self) -> None:
        self.actions: list[str] = []

    def snapshot(self) -> dict:
        return {"config": {"password": SECRET}}

    def presets(self) -> list:
        return []

    def action(self, action: str, payload: dict) -> tuple[bool, str]:
        self.actions.append(action)
        return True, "ok"

    def setup_state(self) -> dict:
        self.actions.append("setup_state")
        return {"ok": True}

    def install_mod(self) -> tuple[bool, str]:
        self.actions.append("install_mod")
        return True, "ok"

    def set_pz_dir(self, folder: str) -> tuple[bool, str]:
        self.actions.append(folder)
        return True, "ok"

    def guest_launcher(self) -> bytes:
        self.actions.append("guest_launcher")
        return SECRET.encode()

    def set_invite_address(self, address: object) -> tuple[bool, str]:
        self.actions.append("set_invite_address")
        return True, "ok"

    def open_ports(self) -> tuple[bool, str]:
        self.actions.append("open_ports")
        return True, "ok"


@pytest.fixture
def api():
    engine = RecordingEngine()
    server = make_server(engine)
    threading.Thread(target=server.serve_forever, args=(POLL_S,), daemon=True).start()
    yield engine, server.server_address[1]
    server.shutdown()
    server.server_close()


def send(port: int, path: str, headers: dict, body: bytes | None = None) -> tuple[int, bytes]:
    """Envoie exactement `headers` : `http.client` n'ajoute ni Host ni Accept-Encoding."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
    try:
        conn.putrequest("GET" if body is None else "POST", path, skip_host=True,
                        skip_accept_encoding=True)  # fmt: skip
        for name, value in headers.items():
            conn.putheader(name, value)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def post_action(port: int, **headers: str) -> tuple[int, bytes]:
    base = {"Host": f"127.0.0.1:{port}", "Content-Type": JSON_TYPE}
    merged = base | {name.replace("_", "-"): value for name, value in headers.items()}
    return send(port, "/api/action", merged, ACTION_BODY)


def get_state(port: int, **headers: str) -> tuple[int, bytes]:
    return send(port, "/api/state", {"Host": f"127.0.0.1:{port}"} | headers)


def get_path(port: int, path: str) -> int:
    return send(port, path, {"Host": f"127.0.0.1:{port}"})[0]


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_foreign_origin_refused(api, origin):
    engine, port = api
    origin = origin.format(port=port)

    status, body = post_action(port, Origin=origin)
    assert status == 403
    assert engine.actions == []

    status, body = get_state(port, Origin=origin)
    assert status == 403
    assert SECRET.encode() not in body


@pytest.mark.parametrize("host", FOREIGN_HOSTS)
def test_foreign_host_refused(api, host):
    engine, port = api
    host = host.format(port=port)

    status, body = post_action(port, Host=host)
    assert status == 403
    assert engine.actions == []

    status, body = get_state(port, Host=host)
    assert status == 403
    assert SECRET.encode() not in body


def test_missing_host_refused(api):
    engine, port = api
    status, body = send(port, "/api/state", {})
    assert status == 403
    assert SECRET.encode() not in body

    status, _ = send(port, "/api/action", {"Content-Type": JSON_TYPE}, ACTION_BODY)
    assert status == 403
    assert engine.actions == []


@pytest.mark.parametrize("content_type", FOREIGN_TYPES)
def test_action_requires_json_content_type(api, content_type):
    engine, port = api
    headers = {"Host": f"127.0.0.1:{port}"}
    if content_type is not None:
        headers["Content-Type"] = content_type

    status, _ = send(port, "/api/action", headers, ACTION_BODY)

    assert status == 415
    assert engine.actions == []


@pytest.mark.parametrize("name", LOCAL_NAMES)
@pytest.mark.parametrize("with_origin", [False, True])
def test_local_interface_still_works(api, name, with_origin):
    engine, port = api
    local = f"{name}:{port}"
    origin = {"Origin": f"http://{local}"} if with_origin else {}

    status, body = get_state(port, Host=local, **origin)
    assert status == 200
    assert json.loads(body)["config"]["password"] == SECRET

    status, _ = send(port, "/api/presets", {"Host": local} | origin)
    assert status == 200

    headers = {"Host": local, "Content-Type": f"{JSON_TYPE}; charset=utf-8"} | origin
    status, body = send(port, "/api/action", headers, ACTION_BODY)
    assert status == 200
    assert json.loads(body)["ok"] is True
    assert engine.actions == ["start"]


def action(port: int, body: bytes) -> tuple[int, dict]:
    headers = {"Host": f"127.0.0.1:{port}", "Content-Type": JSON_TYPE}
    status, answer = send(port, "/api/action", headers, body)
    return status, json.loads(answer)


@pytest.mark.parametrize(
    "body",
    [b"[1, 2]", b'"start"', b"5", b"null", b"\xff", b"[" * 200_000],
    ids=["array", "text", "number", "null", "bad-utf8", "deep"],
)
def test_body_that_is_no_object_gets_a_json_refusal(api, body):
    engine, port = api
    status, answer = action(port, body)
    assert status == 400
    assert answer["ok"] is False and answer["error"]
    assert engine.actions == []


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "start", "day_length": "abc"},
        {"action": "start", "day_length": 8},
        {"action": "start", "duration_s": "abc"},
        {"action": "start", "pseudo": 5},
    ],
    ids=["day-length-text", "day-length-unknown", "duration-text", "pseudo"],
)
def test_bad_payload_keeps_the_connection_and_answers_json(payload):
    engine = Engine("mock")
    server = make_server(engine)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status, answer = action(server.server_address[1], json.dumps(payload).encode())
    finally:
        server.shutdown()
        server.server_close()
    assert status == 409
    assert answer["ok"] is False and answer["message"]
    assert answer["state"]["phase"] == "idle"


SURROGATE = "\ud800"
# Un champ tenu hors de `IDENTIFIER_FIELDS` doit être classé ici, en connaissance de cause.
NOT_IDENTIFIERS = {"pseudo", "password", "duration_s", "day_length", "folder", "address"}
SERVICE = Path(__file__).resolve().parent.parent / "service"
PAYLOAD_KEY = re.compile(r"""(?:payload\.get\(|payload\[|_text_option\(payload, )"(\w+)\"""")
BAD_IDENTIFIERS = (
    SURROGATE,
    "<script>",
    "a b",
    "préset",
    "a\n",
    "",
    "x" * (IDENTIFIER_MAX + 1),
    5,
    None,
    True,
    ["start"],
    {"a": 1},
)


def serve(engine):
    server = make_server(engine)
    threading.Thread(target=server.serve_forever, args=(POLL_S,), daemon=True).start()
    return server


def raw_answer(port: int, request: bytes) -> bytes:
    """Passe par le socket : `http.client` refuserait d'émettre ces requêtes."""
    with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as conn:
        conn.sendall(request)
        answer = b""
        while chunk := conn.recv(4096):
            answer += chunk
    return answer


def raw_exchange(port: int, request: bytes) -> tuple[int, dict]:
    head, _, body = raw_answer(port, request).partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(body)


def test_real_mode_start_with_a_lone_surrogate_preset_gets_a_json_refusal(tmp_path):
    engine = Engine("real", zomboid_dir=tmp_path, matches_dir=tmp_path)
    server = serve(engine)
    try:
        body = json.dumps({"action": "start", "preset": SURROGATE}).encode()
        status, answer = action(server.server_address[1], body)
    finally:
        server.shutdown()
        server.server_close()
    assert status == 400
    assert answer["ok"] is False and answer["error"]
    assert engine.snapshot()["phase"] == "idle"


@pytest.mark.parametrize("field", IDENTIFIER_FIELDS)
@pytest.mark.parametrize("value", BAD_IDENTIFIERS, ids=repr)
def test_bad_identifier_is_refused_before_the_engine(api, field, value):
    engine, port = api
    payload = {"action": "start"} | {field: value}
    status, answer = action(port, json.dumps(payload).encode())
    assert status == 400
    assert answer["ok"] is False
    assert engine.actions == []
    if isinstance(value, str) and value:
        assert value not in answer["error"]


def test_refusal_is_the_same_whatever_the_value(api):
    _, port = api
    answers = [
        action(port, json.dumps({"action": "start", "preset": value}).encode())
        for value in BAD_IDENTIFIERS
    ]
    assert len({answer["error"] for _, answer in answers}) == 1


def test_every_shipped_identifier_passes_the_boundary():
    names = [*ACTIONS, *(preset["id"] for preset in load_presets())]
    assert names and all(is_identifier(name) for name in names)


def test_longest_identifier_passes_the_boundary(api):
    engine, port = api
    name = "x" * IDENTIFIER_MAX
    status, _ = action(port, json.dumps({"action": name}).encode())
    assert status == 200
    assert engine.actions == [name]


def test_every_field_read_from_the_payload_is_classified():
    """Le champ ajouté demain doit choisir son camp : sinon il échapperait à la frontière."""
    source = "".join(path.read_text(encoding="utf-8") for path in SERVICE.glob("*.py"))
    found = set(PAYLOAD_KEY.findall(source))
    assert {"action", "preset", "pseudo", "folder"} <= found, "le balayage ne voit plus le code"
    assert found <= set(IDENTIFIER_FIELDS) | set(OBJECT_FIELDS) | NOT_IDENTIFIERS


class Sink:
    """Reçoit ce que `_json` enverrait, sans socket."""

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.sent = (code, body, ctype)


@pytest.mark.parametrize(
    "payload",
    [
        {"ok": False, "message": f"preset inconnu : {SURROGATE}"},
        {f"clé {SURROGATE}": "valeur"},
        {"state": {"logs": [{"msg": f"a{SURROGATE}é\\"}]}},
        {"low": "\udc80", "emoji": "\U0001f600", "nul": "\x00"},
    ],
    ids=["message", "key", "nested", "others"],
)
def test_json_never_raises_and_keeps_the_text(payload):
    sink = Sink()
    Handler._json(sink, 409, payload)
    code, body, ctype = sink.sent
    assert code == 409
    assert ctype == "application/json; charset=utf-8"
    assert json.loads(body.decode("utf-8")) == payload


def test_engine_text_with_a_surrogate_still_reaches_the_client(api):
    """Second verrou seul : le champ libre passe la frontière, la réponse ne doit pas lever."""
    engine, port = api
    engine.action = lambda *_: (False, f"refus {SURROGATE}")
    status, answer = action(port, ACTION_BODY)
    assert status == 409
    assert answer["message"] == f"refus {SURROGATE}"


@pytest.mark.parametrize("field", ["pseudo", "password"])
def test_free_text_with_a_surrogate_keeps_the_connection(field):
    engine = Engine("mock")
    server = serve(engine)
    port = server.server_address[1]
    try:
        body = json.dumps({"action": "start", "preset": "demo", field: SURROGATE}).encode()
        status, answer = action(port, body)
        state_status, _ = get_state(port, Host=f"127.0.0.1:{port}")
    finally:
        engine.shutdown()
        server.shutdown()
        server.server_close()
    assert status == 200 and answer["ok"] is True
    assert state_status == 200


def framed(port: int, *framing: str, body: bytes = b"") -> bytes:
    """Une action dont le cadrage est écrit à la main, en latin-1 comme le lit le service."""
    lines = [
        "POST /api/action HTTP/1.1",
        f"Host: 127.0.0.1:{port}",
        f"Content-Type: {JSON_TYPE}",
        *framing,
    ]
    return "\r\n".join([*lines, "", ""]).encode("latin-1") + body


# Chaque ligne décrit un cadrage que le service refuse sans lire : aucun octet n'est envoyé.
HOSTILE_FRAMINGS = {
    "py-ssize-t": (413, ["Content-Length: 9223372036854775808"]),
    "digits-beyond-int-limit": (413, [f"Content-Length: {'9' * 5000}"]),
    "just-over-the-cap": (413, [f"Content-Length: {BODY_MAX + 1}"]),
    "negative": (400, ["Content-Length: -1"]),
    "huge-negative": (400, ["Content-Length: -9223372036854775809"]),
    "text": (400, ["Content-Length: abc"]),
    "decimal": (400, ["Content-Length: 1.5"]),
    "plus-sign": (400, ["Content-Length: +5"]),
    "underscore": (400, ["Content-Length: 1_0"]),
    "superscript": (400, ["Content-Length: ²"]),
    "two-values": (400, ["Content-Length: 5, 5"]),
    "zero": (400, ["Content-Length: 0"]),
    "zeros": (400, ["Content-Length: 000"]),
    "absent": (400, []),
    "repeated": (400, ["Content-Length: 2", "Content-Length: 3"]),
    "chunked": (400, ["Transfer-Encoding: chunked"]),
    "chunked-and-length": (400, ["Transfer-Encoding: chunked", "Content-Length: 2"]),
}


class ReadSpy:
    """Double de `rfile` : les en-têtes passent, chaque `read` du corps est noté."""

    def __init__(self, stream, reads: list) -> None:
        self.stream = stream
        self.reads = reads

    def __getattr__(self, name: str):
        return getattr(self.stream, name)

    def read(self, *args):
        self.reads.append(args)
        return self.stream.read(*args)

    def read1(self, *args):
        self.reads.append(args)
        return self.stream.read1(*args)


@pytest.fixture
def body_reads(monkeypatch):
    reads: list = []
    setup = Handler.setup

    def spied_setup(self):
        setup(self)
        self.rfile = ReadSpy(self.rfile, reads)

    monkeypatch.setattr(Handler, "setup", spied_setup)
    return reads


@pytest.mark.parametrize(
    ("expected", "framing"), HOSTILE_FRAMINGS.values(), ids=HOSTILE_FRAMINGS.keys()
)
def test_hostile_framing_is_refused_before_any_read(api, body_reads, expected, framing):
    engine, port = api
    status, answer = raw_exchange(port, framed(port, *framing))
    assert status == expected
    assert answer["ok"] is False and answer["error"]
    assert body_reads == []
    assert engine.actions == []


def test_read_spy_sees_a_valid_body(api, body_reads):
    """Témoin : sans lui, une liste vide ne prouverait rien."""
    engine, port = api
    status, _ = raw_exchange(
        port, framed(port, f"Content-Length: {len(ACTION_BODY)}", body=ACTION_BODY)
    )
    assert status == 200
    assert body_reads == [(len(ACTION_BODY),)]
    assert engine.actions == ["start"]


def test_body_at_the_cap_is_read(api):
    engine, port = api
    body = json.dumps({"action": "start", "pseudo": ""}).encode()
    body = body[:-1] + b" " * (BODY_MAX - len(body)) + b"}"
    assert len(body) == BODY_MAX
    status, answer = action(port, body)
    assert status == 200 and answer["ok"] is True
    assert engine.actions == ["start"]


def test_body_shorter_than_announced_is_refused(api):
    """Le client ferme son sens d'envoi : `{}` seul serait un JSON valide pour le moteur."""
    engine, port = api
    with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as conn:
        conn.sendall(framed(port, "Content-Length: 10", body=b"{}"))
        conn.shutdown(socket.SHUT_WR)
        answer = conn.makefile("rb").read()
    head, _, body = answer.partition(b"\r\n\r\n")
    assert int(head.split()[1]) == 400
    assert json.loads(body)["ok"] is False
    assert engine.actions == []


@pytest.fixture
def released(monkeypatch):
    """Délais courts ; l'événement rendu dit que le fil a fini la requête."""
    monkeypatch.setattr("service.api.BODY_READ_S", 0.2)
    monkeypatch.setattr("service.api.DRAIN_S", 0.05)
    done = threading.Event()
    finish = Handler.finish

    def noted(self):
        finish(self)
        done.set()

    monkeypatch.setattr(Handler, "finish", noted)
    return done


def assert_timed_out(answer: bytes) -> None:
    code, _, body = split_answer(answer)
    assert code == 408
    assert json.loads(body)["ok"] is False


def test_partial_body_gets_a_json_timeout_and_frees_the_handler(api, released):
    """Le client garde sa connexion ouverte : seule l'échéance du service peut répondre."""
    engine, port = api
    with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as conn:
        conn.sendall(framed(port, "Content-Length: 10", body=b"{}"))
        answer = conn.makefile("rb").read()
        assert released.wait(WAIT_S), "le fil reste pris alors que le client est encore là"
    assert_timed_out(answer)
    assert engine.actions == []


def test_dripped_body_cannot_renew_the_deadline(api, released):
    """Un octet par intervalle renouvellerait un délai compté par `recv`."""
    engine, port = api
    deadline = time.monotonic() + WAIT_S
    with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as conn:
        conn.sendall(framed(port, "Content-Length: 100000"))
        conn.settimeout(0.02)
        answer = b""
        while not answer and time.monotonic() < deadline:
            conn.sendall(b" ")
            try:
                answer = conn.recv(1 << 16)
            except TimeoutError:
                continue
        conn.settimeout(WAIT_S)
        answer += conn.makefile("rb").read()
        assert released.wait(WAIT_S)
    assert_timed_out(answer)
    assert engine.actions == []


@pytest.mark.parametrize(
    ("header", "error"),
    [("Host: evil.example", "Host"), ("Origin: http://evil.example", "Origin")],
    ids=["host", "origin"],
)
def test_foreign_request_is_refused_before_any_body_read(api, body_reads, header, error):
    """Corps partiel et connexion ouverte : le refus n'attend ni le corps ni l'échéance."""
    engine, port = api
    host = "" if header.startswith("Host") else f"Host: 127.0.0.1:{port}\r\n"
    request = (
        f"POST /api/action HTTP/1.1\r\n{host}{header}\r\n"
        f"Content-Type: {JSON_TYPE}\r\nContent-Length: 10\r\n\r\n{{}}"
    )
    with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as conn:
        conn.sendall(request.encode("ascii"))
        answer = conn.makefile("rb").read()
    code, _, body = split_answer(answer)
    assert code == 403
    assert error in json.loads(body)["error"]
    assert body_reads == []
    assert engine.actions == []


# Le balayage part de la table : une route ajoutée y passe sans qu'on pense à la citer ici.
POST_PATHS = tuple(Handler.POST_ROUTES)
SETUP_BODY = json.dumps({"folder": "/jeu"}).encode()
LAUNCHER_ROUTE = "/api/invite/launcher"


def test_setup_routes_are_in_the_table_and_outside_the_actions():
    assert {"/api/action", "/api/setup/install-mod", "/api/setup/pz-dir"} <= set(POST_PATHS)
    assert not {"install_mod", "pz_dir", "setup"} & ACTIONS


def post(port: int, path: str, body: bytes = SETUP_BODY, **headers: str) -> tuple[int, dict]:
    base = {"Host": f"127.0.0.1:{port}", "Content-Type": JSON_TYPE}
    merged = base | {name.replace("_", "-"): value for name, value in headers.items()}
    status, answer = send(port, path, merged, body)
    return status, json.loads(answer)


@pytest.mark.parametrize("path", POST_PATHS)
@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_every_post_route_refuses_a_foreign_origin(api, path, origin):
    engine, port = api
    status, answer = post(port, path, Origin=origin.format(port=port))
    assert status == 403
    assert "Origin" in answer["error"]
    assert engine.actions == []


@pytest.mark.parametrize("path", POST_PATHS)
@pytest.mark.parametrize("host", FOREIGN_HOSTS)
def test_every_post_route_refuses_a_foreign_host(api, path, host):
    engine, port = api
    status, answer = post(port, path, Host=host.format(port=port))
    assert status == 403
    assert "Host" in answer["error"]
    assert engine.actions == []


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_setup_state_refuses_a_foreign_origin_before_measuring(api, origin):
    engine, port = api
    status, _ = send(
        port,
        "/api/setup",
        {"Host": f"127.0.0.1:{port}", "Origin": origin.format(port=port)},
    )
    assert status == 403
    assert engine.actions == []


@pytest.mark.parametrize("host", FOREIGN_HOSTS)
def test_setup_state_refuses_a_foreign_host_before_measuring(api, host):
    engine, port = api
    status, _ = send(port, "/api/setup", {"Host": host.format(port=port)})
    assert status == 403
    assert engine.actions == []


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_launcher_refuses_a_foreign_origin_before_generating(api, origin):
    engine, port = api
    status, body = send(
        port,
        LAUNCHER_ROUTE,
        {"Host": f"127.0.0.1:{port}", "Origin": origin.format(port=port)},
    )
    assert status == 403
    assert SECRET.encode() not in body
    assert engine.actions == []


@pytest.mark.parametrize("host", FOREIGN_HOSTS)
def test_launcher_refuses_a_foreign_host_before_generating(api, host):
    engine, port = api
    status, body = send(port, LAUNCHER_ROUTE, {"Host": host.format(port=port)})
    assert status == 403
    assert SECRET.encode() not in body
    assert engine.actions == []


# A4 : une navigation de haut niveau n'envoie pas `Origin` en GET, mais `Sec-Fetch-Site`.
@pytest.mark.parametrize("site", ["cross-site", "same-site", "Cross-Site", "autre"])
def test_launcher_refuses_a_navigation_from_another_site(api, site):
    engine, port = api
    headers = {"Host": f"127.0.0.1:{port}", "Sec-Fetch-Site": site}
    status, body = send(port, LAUNCHER_ROUTE, headers)
    assert status == 403
    assert json.loads(body) == {"ok": False, "error": "en-tête Sec-Fetch-Site refusé"}
    assert SECRET.encode() not in body
    assert engine.actions == []


def test_launcher_refuses_a_foreign_origin_with_a_json_answer(api):
    engine, port = api
    headers = {"Host": f"127.0.0.1:{port}", "Origin": "http://evil.example"}
    status, body = send(port, LAUNCHER_ROUTE, headers)
    assert status == 403
    assert json.loads(body) == {"ok": False, "error": "en-tête Origin refusé"}
    assert engine.actions == []


@pytest.mark.parametrize(
    "extra",
    [
        {"Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "none"},
        {"Origin": "http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin"},
    ],
    ids=["our_page", "typed_address", "our_origin"],
)
def test_launcher_follows_a_navigation_of_ours(api, extra):
    engine, port = api
    headers = {"Host": f"127.0.0.1:{port}"} | {
        name: value.format(port=port) for name, value in extra.items()
    }
    status, body = send(port, LAUNCHER_ROUTE, headers)
    assert status == 200
    assert body == SECRET.encode()
    assert engine.actions == ["guest_launcher"]


def test_bare_curl_still_gets_the_launcher(api):
    """Ni `Origin` ni `Sec-Fetch-Site` : un vieux client ou `curl` passe, comme avant A4."""
    engine, port = api
    status, body = send(port, LAUNCHER_ROUTE, {"Host": f"127.0.0.1:{port}"})
    assert status == 200
    assert body == SECRET.encode()
    assert engine.actions == ["guest_launcher"]


def test_invite_routes_stay_outside_the_actions():
    assert "/api/invite/address" in POST_PATHS
    assert not {"invite", "set_invite_address", "guest_launcher"} & ACTIONS


def test_setup_state_answers_on_the_local_interface(api):
    engine, port = api
    status, body = send(port, "/api/setup", {"Host": f"127.0.0.1:{port}"})
    assert status == 200
    assert json.loads(body) == {"ok": True}
    assert engine.actions == ["setup_state"]


@pytest.mark.parametrize("path", POST_PATHS)
@pytest.mark.parametrize("content_type", FOREIGN_TYPES)
def test_every_post_route_requires_json_content_type(api, path, content_type):
    engine, port = api
    headers = {"Host": f"127.0.0.1:{port}"}
    if content_type is not None:
        headers["Content-Type"] = content_type
    status, _ = send(port, path, headers, SETUP_BODY)
    assert status == 415
    assert engine.actions == []


@pytest.mark.parametrize("path", POST_PATHS)
@pytest.mark.parametrize("body", [b"[1]", b"\xff", b""], ids=["array", "bad-utf8", "empty"])
def test_every_post_route_refuses_a_body_that_is_no_object(api, path, body):
    engine, port = api
    status, answer = post(port, path, body)
    assert status == 400
    assert answer["ok"] is False
    assert engine.actions == []


@pytest.mark.parametrize("path", POST_PATHS)
def test_every_post_route_checks_the_identifiers(api, path):
    engine, port = api
    body = json.dumps({"action": "<script>", "folder": "/jeu"}).encode()
    status, answer = post(port, path, body)
    assert status == 400
    assert "<script>" not in answer["error"]
    assert engine.actions == []


@pytest.mark.parametrize("path", POST_PATHS)
def test_every_post_route_bounds_its_read(api, body_reads, path):
    engine, port = api
    head = f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
    request = f"{head}Content-Type: {JSON_TYPE}\r\nContent-Length: {BODY_MAX + 1}\r\n\r\n"
    status, answer = raw_exchange(port, request.encode("ascii"))
    assert status == 413
    assert answer["ok"] is False
    assert body_reads == []
    assert engine.actions == []


@pytest.mark.parametrize("path", POST_PATHS)
@pytest.mark.parametrize(
    ("header", "error"),
    [("Host: evil.example", "Host"), ("Origin: http://evil.example", "Origin")],
    ids=["host", "origin"],
)
def test_every_post_route_refuses_before_any_body_read(api, body_reads, path, header, error):
    engine, port = api
    host = "" if header.startswith("Host") else f"Host: 127.0.0.1:{port}\r\n"
    request = (
        f"POST {path} HTTP/1.1\r\n{host}{header}\r\n"
        f"Content-Type: {JSON_TYPE}\r\nContent-Length: 10\r\n\r\n{{}}"
    )
    with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as conn:
        conn.sendall(request.encode("ascii"))
        answer = conn.makefile("rb").read()
    code, _, body = split_answer(answer)
    assert code == 403
    assert error in json.loads(body)["error"]
    assert body_reads == []
    assert engine.actions == []


def test_unknown_setup_route_is_not_found_and_reads_nothing(api, body_reads):
    engine, port = api
    status, _ = post(port, "/api/setup/other")
    assert status == 404
    assert body_reads == []
    assert engine.actions == []


def test_folder_keeps_its_text_up_to_the_engine(api):
    engine, port = api
    folder = "C:\\Program Files (x86)\\Steam é"
    status, answer = post(
        port, "/api/setup/pz-dir", json.dumps({"folder": folder}).encode()
    )
    assert status == 200 and answer["ok"] is True
    assert engine.actions == [folder]


QUIT_ROUTE = "/api/quit"
QUIT_BODY = b"{}"


@pytest.fixture
def quit_api():
    """Un serveur dont `main` aurait posé la fonction d'arrêt : rend `(server, port, appels)`."""
    server = make_server(RecordingEngine())
    calls: list[int] = []
    server.on_quit = lambda: calls.append(1)
    threading.Thread(target=server.serve_forever, args=(POLL_S,), daemon=True).start()
    yield server, server.server_address[1], calls
    server.shutdown()
    server.server_close()


def test_quit_route_is_in_the_table_and_outside_the_actions():
    assert QUIT_ROUTE in POST_PATHS
    assert "quit" not in ACTIONS


def test_quit_without_a_stop_function_is_refused(api):
    engine, port = api
    status, answer = post(port, QUIT_ROUTE, QUIT_BODY)
    assert status == 409 and answer["ok"] is False
    assert engine.actions == []


def test_quit_calls_the_stop_function(quit_api):
    _, port, calls = quit_api
    status, answer = post(port, QUIT_ROUTE, QUIT_BODY)
    assert status == 200 and answer["ok"] is True
    # La réponse part avant l'appel : le client peut la tenir avant que `calls` soit rempli.
    eventually(lambda: calls == [1])


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_quit_refuses_a_foreign_origin(quit_api, origin):
    _, port, calls = quit_api
    assert post(port, QUIT_ROUTE, QUIT_BODY, Origin=origin.format(port=port))[0] == 403
    assert calls == []


@pytest.mark.parametrize("host", FOREIGN_HOSTS)
def test_quit_refuses_a_foreign_host(quit_api, host):
    _, port, calls = quit_api
    assert post(port, QUIT_ROUTE, QUIT_BODY, Host=host.format(port=port))[0] == 403
    assert calls == []


@pytest.mark.parametrize("content_type", FOREIGN_TYPES)
def test_quit_requires_json_content_type(quit_api, content_type):
    """Un formulaire d'une page web part sans préflight : il ne doit pas éteindre le service."""
    _, port, calls = quit_api
    headers = {"Host": f"127.0.0.1:{port}"}
    if content_type is not None:
        headers["Content-Type"] = content_type
    assert send(port, QUIT_ROUTE, headers, QUIT_BODY)[0] == 415
    assert calls == []


@pytest.mark.parametrize("body", [b"[1]", b"\xff", b""], ids=["array", "bad-utf8", "empty"])
def test_quit_refuses_a_body_that_is_no_object(quit_api, body):
    _, port, calls = quit_api
    assert post(port, QUIT_ROUTE, body)[0] == 400
    assert calls == []


def test_get_never_quits(quit_api):
    _, port, calls = quit_api
    assert get_path(port, QUIT_ROUTE) == 404
    assert calls == []


def test_quit_answers_before_the_stop_starts(quit_api):
    """Le client tient sa réponse pendant que la fonction d'arrêt attend encore."""
    server, port, _ = quit_api
    received, called = threading.Event(), threading.Event()
    answered_first = []

    def on_quit() -> None:
        answered_first.append(received.wait(WAIT_S))
        called.set()

    server.on_quit = on_quit
    status, _ = post(port, QUIT_ROUTE, QUIT_BODY)
    received.set()

    assert status == 200
    assert called.wait(WAIT_S)
    assert answered_first == [True]


def test_client_gone_does_not_cancel_the_quit(quit_api, monkeypatch):
    _, port, calls = quit_api

    def gone(*_) -> None:
        raise ConnectionResetError

    monkeypatch.setattr(Handler, "_send", gone)
    with pytest.raises(http.client.RemoteDisconnected):
        post(port, QUIT_ROUTE, QUIT_BODY)

    assert calls == [1]


def explode(*_):
    raise RuntimeError(SECRET)


@pytest.mark.parametrize(
    ("method", "path"),
    [("snapshot", "/api/state"), ("presets", "/api/presets"), ("action", "/api/action")],
)
def test_unexpected_failure_gets_a_json_answer_without_trace(api, method, path):
    engine, port = api
    setattr(engine, method, explode)
    headers = {"Host": f"127.0.0.1:{port}", "Content-Type": JSON_TYPE}
    status, body = send(port, path, headers, ACTION_BODY if method == "action" else None)
    assert status == 500
    assert json.loads(body) == {"ok": False, "error": "erreur interne"}
    assert SECRET.encode() not in body and b"Traceback" not in body


def test_answer_that_cannot_be_serialized_gets_a_json_answer(api):
    engine, port = api
    engine.snapshot = lambda: {"objet": object()}
    status, body = get_state(port)
    assert status == 500
    assert json.loads(body)["ok"] is False


class Departed(Sink):
    """Le client est parti : toute réponse lève."""

    answered = False

    def _fail(self, code: int, error: str) -> None:
        raise ConnectionResetError


def test_barrier_survives_a_departed_client():
    Handler._last_word(Departed())


def test_barrier_never_answers_twice():
    sink = Sink()
    sink.answered = True
    sink._fail = lambda *_: pytest.fail("seconde réponse")
    Handler._last_word(sink)


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_unparsable_target_gets_a_json_refusal(api, method):
    engine, port = api
    request = f"{method} http://[ HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n"
    status, answer = raw_exchange(port, request.encode())
    assert status == 400
    assert answer["ok"] is False and answer["error"]
    assert engine.actions == []


LINE_MAX = 65536
LONG_LINE = b"X-Long: " + b"a" * (LINE_MAX + 1) + b"\r\n"
# Chaque ligne est un refus du parseur de la bibliothèque, avant nos routes.
PROTOCOL_ABUSES = {
    "header-line-too-long": (431, b"GET / HTTP/1.1\r\n" + LONG_LINE + b"\r\n"),
    "too-many-headers": (431, b"GET / HTTP/1.1\r\n" + b"X: y\r\n" * 101 + b"\r\n"),
    "request-line-too-long": (414, b"GET /" + b"a" * LINE_MAX + b" HTTP/1.1\r\n\r\n"),
    "unknown-method": (501, b"BREW / HTTP/1.1\r\nHost: x\r\n\r\n"),
    "method-without-route": (501, b"DELETE /api/action HTTP/1.1\r\nHost: x\r\n\r\n"),
    "method-with-body": (501, b"PUT / HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}"),
    "invalid-version": (400, b"GET / HTTP/x.y\r\n\r\n"),
    "not-a-version": (400, b"GET / FTP/1.1\r\n\r\n"),
    "unsupported-version": (505, b"GET / HTTP/2.0\r\n\r\n"),
    "too-many-words": (400, b"GET / extra HTTP/1.1 more\r\n\r\n"),
    "single-word": (400, b"GET\r\n"),
    "two-words-not-get": (400, b"POST /api/action\r\n"),
    "blank-line": (400, b"\r\n"),
    "spaces-only": (400, b"   \r\n"),
    "http-0.9-page": (400, b"GET /\r\n"),
    "http-0.9-api": (400, b"GET /api/state\r\n"),
    "http-0.9-latin-1-space": (400, b"GET\xa0/\r\n"),
    "http-0.9-spelled-out": (400, b"GET /api/state HTTP/0.9\r\nHost: x\r\n\r\n"),
    "http-0.9-long-header": (431, b"GET / HTTP/0.9\r\n" + LONG_LINE + b"\r\n"),
}
abuses = pytest.mark.parametrize(
    ("status", "raw"), PROTOCOL_ABUSES.values(), ids=PROTOCOL_ABUSES.keys()
)
LIBRARY_MARKS = (b"<html", b"<!doctype", b"basehttprequesthandler", b"basehttp/", b"python/")


def split_answer(answer: bytes) -> tuple[int, dict[str, str], bytes]:
    head, _, body = answer.partition(b"\r\n\r\n")
    status_line, *lines = head.decode("latin-1").split("\r\n")
    headers = dict(line.lower().split(": ", 1) for line in lines)
    return int(status_line.split()[1]), headers, body


@abuses
def test_protocol_refusal_is_json_with_a_status_line(api, status, raw):
    engine, port = api
    code, headers, body = split_answer(raw_answer(port, raw))
    assert code == status
    assert headers["content-type"].startswith(JSON_TYPE)
    assert int(headers["content-length"]) == len(body)
    assert json.loads(body) == {"ok": False, "error": PROTOCOL_REFUSALS[status]}
    assert engine.actions == []


@abuses
def test_protocol_refusal_carries_no_library_signature(api, status, raw):
    _, port = api
    answer = raw_answer(port, raw).lower()
    assert not [mark for mark in LIBRARY_MARKS if mark in answer]


@pytest.mark.parametrize("raw", [b"GET /\r\n", b"POST /api/action\r\n", b"GET\xa0/\r\n"])
def test_two_word_request_never_reaches_the_library_parser(api, monkeypatch, raw):
    """Seules certaines versions y attendent des en-têtes ; ce garde-fou vaut sur toutes."""
    _, port = api

    def parser_entered(_handler):
        raise AssertionError("parseur atteint")

    monkeypatch.setattr(BaseHTTPRequestHandler, "parse_request", parser_entered)
    assert split_answer(raw_answer(port, raw))[0] == 400


def test_served_answer_carries_no_library_signature(api):
    _, port = api
    request = f"GET /api/presets HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()
    code, headers, _ = split_answer(raw_answer(port, request))
    assert code == 200
    assert headers["server"] == Handler.server_version.lower()


def test_protocol_refusal_never_echoes_the_request(api):
    _, port = api
    answer = raw_answer(port, b"<script> / HTTP/1.1\r\n\r\n")
    assert split_answer(answer)[0] == 501
    assert b"script" not in answer


def test_unmapped_code_still_gets_a_json_refusal():
    sink = Sink()
    sink._drain = lambda: None
    sink._fail = lambda code, error: sink.sent.append((code, error))
    sink.sent = []
    Handler.send_error(sink, 418, "cité par le client")
    assert sink.sent == [(418, PROTOCOL_REFUSED)]


def test_http_client_reads_the_refusal_of_a_long_header(api):
    _, port = api
    headers = {"Host": f"127.0.0.1:{port}", "X-Long": "a" * (LINE_MAX + 1)}
    status, body = send(port, "/api/state", headers)
    assert status == 431
    assert json.loads(body)["ok"] is False


def test_head_gets_the_refusal_headers_without_a_body(api):
    _, port = api
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
    try:
        conn.request("HEAD", "/")
        response = conn.getresponse()
        assert response.status == 501
        assert response.getheader("Content-Type").startswith(JSON_TYPE)
        assert int(response.getheader("Content-Length")) > 0
    finally:
        conn.close()
    assert raw_answer(port, b"HEAD / HTTP/1.1\r\n\r\n").endswith(b"\r\n\r\n")


def test_client_still_writing_finishes_and_reads_the_refusal(api):
    """Au-delà des tampons du noyau, un refus sans lecture casse l'écriture du client."""
    _, port = api
    request = b"GET / HTTP/1.1\r\nX-Long: " + b"a" * (16 * BODY_MAX) + b"\r\n\r\n"
    code, _, body = split_answer(raw_answer(port, request))
    assert code == 431
    assert json.loads(body)["ok"] is False


class Flood:
    """Un client qui émet sans fin : seule l'échéance arrête la lecture."""

    def shutdown(self, how: int) -> None:
        pass

    def settimeout(self, timeout: float) -> None:
        pass

    def recv(self, size: int) -> bytes:
        return b"x"


class Gone(Flood):
    def shutdown(self, how: int) -> None:
        raise OSError("déconnecté")


def request_head(port: int, framing: str) -> bytes:
    return (
        f"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
        f"Content-Type: {JSON_TYPE}\r\n{framing}\r\n\r\n"
    ).encode()


@pytest.mark.parametrize(
    ("code", "framing"),
    [
        (413, f"Content-Length: {4 * BODY_MAX}"),
        (400, "Content-Length: 5\r\nContent-Length: 6"),
        (400, "Content-Length: +5"),
        (400, "Transfer-Encoding: chunked"),
    ],
    ids=["trop-long", "longueurs-multiples", "longueur-invalide", "chunked"],
)
def test_framing_refusal_reaches_a_client_still_sending_its_body(code, framing):
    """Fermer sur ce corps non lu enverrait un RST : le client doit lire le refus puis l'EOF."""
    engine = RecordingEngine()
    server = serve(engine)
    port = server.server_address[1]
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as conn:
            conn.sendall(request_head(port, framing) + b"x" * (4 * BODY_MAX))
            answer = b""
            while chunk := conn.recv(1 << 16):
                answer += chunk
    finally:
        server.shutdown()
        server.server_close()

    status, _, body = split_answer(answer)
    assert status == code
    assert json.loads(body)["ok"] is False
    assert answer.count(b"HTTP/1.") == 1  # le corps jeté ne se relit pas comme une requête
    assert engine.actions == []


def test_framing_refusal_gives_a_silent_client_a_bounded_time(monkeypatch):
    monkeypatch.setattr("service.api.DRAIN_S", 0.05)
    server = serve(RecordingEngine())
    port = server.server_address[1]
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as conn:
            conn.sendall(request_head(port, f"Content-Length: {BODY_MAX + 1}"))
            assert conn.recv(1 << 16).startswith(b"HTTP/1.")
            eventually(lambda: server._slots._value == CONNECTIONS_MAX)
    finally:
        server.shutdown()
        server.server_close()


def test_drain_stops_at_the_deadline(monkeypatch):
    monkeypatch.setattr("service.api.DRAIN_S", 0.01)
    sink = Sink()
    sink.connection = Flood()
    Handler._drain(sink)


def test_drain_survives_a_departed_client():
    sink = Sink()
    sink.connection = Gone()
    Handler._drain(sink)


def eventually(predicate) -> None:
    deadline = time.monotonic() + WAIT_S
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def closed_by_the_server(conn: socket.socket) -> bool:
    """Lit jusqu'à la fermeture : un délai ici dirait que le serveur a gardé le socket."""
    conn.settimeout(WAIT_S)
    try:
        while conn.recv(4096):
            pass
    except ConnectionResetError:
        pass
    except TimeoutError:
        return False
    return True


@pytest.fixture
def short_read(monkeypatch):
    monkeypatch.setattr("service.api.REQUEST_READ_S", SHORT_READ_S)


@pytest.mark.parametrize(
    "sent",
    [b"", b"GET / HT", b"GET / HTTP/1.1\r\n", b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Mi"],
    ids=["rien", "ligne-partielle", "sans-en-tetes", "en-tetes-partiels"],
)
def test_incomplete_request_is_closed_in_time_and_frees_its_thread(short_read, sent):
    server = serve(RecordingEngine())
    try:
        with socket.create_connection(("127.0.0.1", server.server_address[1])) as conn:
            conn.sendall(sent)
            started = time.monotonic()
            assert closed_by_the_server(conn)
            assert time.monotonic() - started < CLOSED_IN_TIME_S
        eventually(lambda: server._slots._value == CONNECTIONS_MAX)
    finally:
        server.shutdown()
        server.server_close()


def test_dripping_client_does_not_renew_the_delay(short_read):
    """Un octet à la fois : chaque `recv` réussit, seule l'échéance de l'en-tête l'arrête."""
    server = serve(RecordingEngine())
    try:
        with socket.create_connection(("127.0.0.1", server.server_address[1])) as conn:
            conn.sendall(b"GET / HTTP/1.1\r\n")
            conn.settimeout(SHORT_READ_S / 10)
            started = time.monotonic()
            deadline = started + WAIT_S
            closed = False
            while not closed and time.monotonic() < deadline:
                try:
                    conn.sendall(b"x")
                    closed = conn.recv(1) == b""
                except TimeoutError:
                    pass
                except OSError:
                    closed = True
            assert closed
            assert time.monotonic() - started < CLOSED_IN_TIME_S
    finally:
        server.shutdown()
        server.server_close()


def test_request_in_time_is_still_answered_after_its_delay_is_lifted(short_read, api):
    """Le corps garde son propre délai : celui de l'en-tête ne le coupe pas."""
    _, port = api
    head = (
        f"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
        f"Content-Type: {JSON_TYPE}\r\nContent-Length: {len(ACTION_BODY)}\r\n\r\n"
    ).encode()
    with socket.create_connection(("127.0.0.1", port), timeout=WAIT_S) as conn:
        conn.sendall(head)
        time.sleep(2 * SHORT_READ_S)
        conn.sendall(ACTION_BODY)
        answer = b""
        while chunk := conn.recv(4096):
            answer += chunk
    assert split_answer(answer)[0] == 200


def test_burst_beyond_the_bound_is_refused_in_json_without_a_thread(monkeypatch):
    monkeypatch.setattr("service.api.CONNECTIONS_MAX", HELD)
    server = make_server(RecordingEngine())
    started = []
    run = server.process_request_thread

    def counted(request, client_address):
        started.append(client_address)
        run(request, client_address)

    server.process_request_thread = counted
    threading.Thread(target=server.serve_forever, args=(POLL_S,), daemon=True).start()
    port = server.server_address[1]
    held = [socket.create_connection(("127.0.0.1", port)) for _ in range(HELD)]
    try:
        eventually(lambda: len(started) == HELD)
        for _ in range(3 * HELD):
            answer = raw_answer(port, b"")
            code, _, body = split_answer(answer)
            assert code == 503
            assert json.loads(body) == {
                "ok": False,
                "error": f"trop de connexions : {HELD} au plus",
            }
        assert len(started) == HELD
    finally:
        for conn in held:
            conn.close()
    try:
        eventually(lambda: server._slots._value == HELD)
        status, _ = send(port, "/api/state", {"Host": f"127.0.0.1:{port}"})
        assert status == 200
        assert len(started) == HELD + 1
    finally:
        server.shutdown()
        server.server_close()


def test_thread_that_cannot_start_gives_its_place_back(monkeypatch):
    server = make_server(RecordingEngine())

    def no_thread(self):
        raise RuntimeError("plus de fils")

    monkeypatch.setattr(threading.Thread, "start", no_thread)
    client, accepted = socket.socketpair()
    try:
        with pytest.raises(RuntimeError):
            server.process_request(accepted, ("127.0.0.1", 0))
        assert server._slots._value == CONNECTIONS_MAX
    finally:
        client.close()
        accepted.close()
        server.server_close()



# -- écouteur de partage : aucune route de l'API, aucune ressource de l'UI ------
SHARE_TOKEN = "fedcba9876543210fedcba9876543210"
SHARE_PATH = f"/{SHARE_TOKEN}/pz-duel-join.bat"
SHARE_LOBBY = "security-lobby"
UI_FILES = sorted(path.name for path in (Path(__file__).parent.parent / "ui").iterdir())
GET_ROUTES = ("/api/state", "/api/presets", "/api/setup", "/api/invite/launcher")


class LauncherOnly:
    """Toute autre lecture du moteur que `guest_launcher` échoue et se voit."""

    def __init__(self) -> None:
        self.touched: list[str] = []

    def guest_launcher(self) -> bytes:
        return b"launcher"

    def submit_ready(self, *, start_contract: int = 1) -> dict:
        self.touched.append("ready")
        return self.start_status(start_contract=start_contract)

    def start_status(self, *, start_contract: int = 1) -> dict:
        return {"side": "B", "lobby_id": SHARE_LOBBY, "launch_authorized": False, "go": None}

    def __getattr__(self, name: str):
        self.touched.append(name)
        raise AttributeError(name)


@pytest.fixture
def share():
    engine = LauncherOnly()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = ShareServer(engine, SHARE_TOKEN, port, POLL_S, peer_max=CONNECTIONS_MAX,
                         side="B", lobby_id=SHARE_LOBBY, request_timeout_s=2)
    yield port, engine
    server.close()


def share_answer(port: int, method: str, path: str, **headers: str) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
    try:
        conn.request(method, path, ACTION_BODY if method == "POST" else None, headers)
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


@pytest.mark.parametrize("contract", [1, 2])
@pytest.mark.parametrize("method,suffix,operation", [
    ("GET", "start", "start_status"), ("POST", "ready", "submit_ready"),
])
def test_share_start_routes_pass_only_the_selected_contract(
    share, monkeypatch, contract, method, suffix, operation,
):
    port, engine = share
    original = getattr(engine, operation)
    selections = []

    def selected(*, start_contract=1):
        selections.append(start_contract)
        return original(start_contract=start_contract)

    monkeypatch.setattr(engine, operation, selected)
    body = json.dumps({"side": "B", "lobby_id": SHARE_LOBBY}) if method == "POST" else None
    headers = {"Content-Type": JSON_TYPE}
    if contract == 2:
        headers["X-PZDuel-Start-Contract"] = "2"
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
    try:
        conn.request(method, f"/{SHARE_TOKEN}/{suffix}", body, headers)
        response = conn.getresponse()
        assert response.status == 200
        assert json.loads(response.read()) == {
            "side": "B", "lobby_id": SHARE_LOBBY, "launch_authorized": False, "go": None}
    finally:
        conn.close()
    assert selections == [contract]
    assert engine.touched == (["ready"] if method == "POST" else [])


@pytest.mark.parametrize("path", [*GET_ROUTES, "/", *(f"/{name}" for name in UI_FILES)])
def test_share_listener_serves_no_api_get_and_no_ui_file(share, path):
    port, engine = share

    assert share_answer(port, "GET", path) == (404, b"")
    assert engine.touched == []


@pytest.mark.parametrize("path", sorted(Handler.POST_ROUTES))
def test_share_listener_knows_no_post_route(share, path):
    port, engine = share
    local = {"Host": f"127.0.0.1:{port}", "Content-Type": JSON_TYPE}

    assert share_answer(port, "POST", path, **local) == (405, b"")
    assert engine.touched == []


@pytest.mark.parametrize("headers", [{"Host": "evil.example"}, {"Origin": "http://evil.example"}])
def test_share_listener_gives_no_cross_origin_grant(share, headers):
    """Le `Host` d'un invité n'est pas connu d'avance : seul le jeton protège ce chemin."""
    port, _ = share
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
    try:
        conn.request("GET", SHARE_PATH, headers=headers)
        response = conn.getresponse()
        assert response.status == 200
        assert response.getheader("Access-Control-Allow-Origin") is None
        response.read()
    finally:
        conn.close()


# -- P6 : `POST /api/ports/open` passe par la même chaîne que toute route POST -----------------
# Les balayages `POST_PATHS` la couvrent déjà (elle vient de la table) ; ces cas la nomment, et
# le dernier vérifie qu'une requête refusée n'atteint ni le faux IGD, ni le réseau.

PORTS_ROUTE = "/api/ports/open"
PORTS_BODY = b"{}"


def ports_refusals(port: int) -> list[tuple[int, dict, bytes]]:
    """Chaque requête refusée sur la route : `(statut attendu, en-têtes, corps)` ; `None` = GET."""
    local = {"Host": f"127.0.0.1:{port}", "Content-Type": JSON_TYPE}
    cases = [(403, local | {"Origin": o.format(port=port)}, PORTS_BODY) for o in FOREIGN_ORIGINS]
    cases += [(403, local | {"Host": h.format(port=port)}, PORTS_BODY) for h in FOREIGN_HOSTS]
    for content_type in FOREIGN_TYPES:
        headers = {"Host": f"127.0.0.1:{port}"}
        if content_type is not None:
            headers["Content-Type"] = content_type
        cases.append((415, headers, PORTS_BODY))
    cases.append((404, {"Host": f"127.0.0.1:{port}"}, None))
    return cases


def test_ports_route_is_in_the_table_and_outside_the_actions():
    assert PORTS_ROUTE in POST_PATHS
    assert "open_ports" not in ACTIONS
    assert "/api/invite/address" in POST_PATHS


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_ports_route_refuses_a_foreign_origin(api, origin):
    engine, port = api
    status, answer = post(port, PORTS_ROUTE, PORTS_BODY, Origin=origin.format(port=port))
    assert status == 403
    assert "Origin" in answer["error"]
    assert engine.actions == []


@pytest.mark.parametrize("host", FOREIGN_HOSTS)
def test_ports_route_refuses_a_foreign_host(api, host):
    engine, port = api
    status, answer = post(port, PORTS_ROUTE, PORTS_BODY, Host=host.format(port=port))
    assert status == 403
    assert "Host" in answer["error"]
    assert engine.actions == []


@pytest.mark.parametrize("content_type", FOREIGN_TYPES)
def test_ports_route_requires_json_content_type(api, content_type):
    engine, port = api
    headers = {"Host": f"127.0.0.1:{port}"}
    if content_type is not None:
        headers["Content-Type"] = content_type
    status, _ = send(port, PORTS_ROUTE, headers, PORTS_BODY)
    assert status == 415
    assert engine.actions == []


def test_get_never_opens_ports(api):
    engine, port = api
    assert get_path(port, PORTS_ROUTE) == 404
    assert engine.actions == []


def test_ports_route_reaches_the_engine_from_the_local_interface(api):
    engine, port = api
    status, answer = post(port, PORTS_ROUTE, PORTS_BODY)
    assert status == 200 and answer["ok"] is True
    assert "state" in answer
    assert engine.actions == ["open_ports"]


def test_refused_ports_requests_reach_no_gateway(upnp_rig, igd, monkeypatch):
    """Vrai `Engine` au lobby d'un duel réel, visant le faux IGD : seule la requête locale passe."""
    datagrams: list[object] = []
    sendto = socket.socket.sendto

    def counted_sendto(self, data, *args):
        datagrams.append(args[-1])
        return sendto(self, data, *args)

    monkeypatch.setattr(socket.socket, "sendto", counted_sendto)
    lobby = Lobby(upnp_rig, "demo")
    server = make_server(lobby.engine)
    threading.Thread(target=server.serve_forever, args=(POLL_S,), daemon=True).start()
    port = server.server_address[1]
    try:
        for expected, headers, body in ports_refusals(port):
            assert send(port, PORTS_ROUTE, headers, body)[0] == expected, headers
        assert igd.msearches == [] and igd.calls == [] and igd.fetches == []
        assert datagrams == []
        assert lobby.engine.snapshot()["ports_opening"]["status"] == "idle"

        # Témoin : la même route, depuis l'interface locale, atteint bien l'IGD.
        status, answer = post(port, PORTS_ROUTE, PORTS_BODY)
        assert status == 200 and answer["ok"] is True, answer
        eventually(lambda: lobby.engine.snapshot()["ports_opening"]["status"] == "mapped")
        assert igd.msearches and igd.calls and datagrams
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("method,suffix", [("GET", "start"), ("POST", "ready")])
def test_invitation_start_routes_have_no_cors_grant_or_secret_echo(share, method, suffix, caplog):
    port, engine = share
    secret = "submitted-secret-never-echoed"
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_S)
    try:
        body = json.dumps({"side": "B", "lobby_id": SHARE_LOBBY}) if method == "POST" else None
        conn.request(method, f"/{SHARE_TOKEN}/{suffix}", body,
                     {"Content-Type": JSON_TYPE, "Origin": "http://evil.example", "Host": secret})
        response = conn.getresponse()
        assert response.status == 200
        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("Access-Control-Allow-Origin") is None
        answer = response.read()
        assert json.loads(answer)["launch_authorized"] is False
        assert SHARE_TOKEN.encode() not in answer and secret.encode() not in answer
    finally:
        conn.close()
    assert engine.touched == (["ready"] if method == "POST" else [])
    assert SHARE_TOKEN not in caplog.text and secret not in caplog.text


@pytest.mark.parametrize("action", ["ready", "open_game", "continue_start"])
@pytest.mark.parametrize("header", ["Host", "Origin"])
def test_p9_local_start_decisions_reject_foreign_authority(api, action, header):
    engine, port = api
    headers = {"Host": f"127.0.0.1:{port}", "Content-Type": JSON_TYPE,
               header: "http://evil.example" if header == "Origin" else "evil.example"}
    body = json.dumps({"action": action}).encode()
    status, raw = send(port, "/api/action", headers, body)
    assert status == 403
    assert engine.actions == []
    assert SECRET.encode() not in raw


def test_p9_protected_host_api_records_ready_and_dispatches_mock_after_go(runtime):
    engine = Engine("mock", runtime=runtime)
    engine._change_state(lambda current: setattr(current, "config", {"mode": "host"}))
    engine._change_state(lambda current: setattr(current, "phase", "lobby"))
    server = make_server(engine)
    thread = threading.Thread(target=server.serve_forever, args=(POLL_S,), daemon=True)
    thread.start()
    port = server.server_address[1]
    headers = {"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}",
               "Content-Type": JSON_TYPE}
    try:
        status, raw = send(port, "/api/action", headers, b'{"action":"ready"}')
        assert status == 200
        start = json.loads(raw)["state"]["start"]
        assert start["explicit_ready"] == {"A": True, "B": False}
        assert start["go"] is None and not engine._mock_launched
        assert engine.action("simulate_join")[0]
        go = engine.state.start.go
        for _ in range(3):
            status, raw = send(port, "/api/action", headers, b'{"action":"open_game"}')
            assert status == 409
            assert json.loads(raw)["state"]["start"]["go"] == go
        assert engine._mock_launched == {"A", "B"}
        assert len([line for line in engine.state.logs if "après go (simulé)" in line["msg"]]) == 2
    finally:
        engine.shutdown()
        server.shutdown()
        server.server_close()
        thread.join(WAIT_S)
