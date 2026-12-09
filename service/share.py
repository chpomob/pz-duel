"""Écouteur d'invitation : téléchargement, préparation et statut d'un seul camp/lobby.

Il ne vit que pendant le lobby. Tout ce qu'il ne sert pas reçoit 404 ou 405 à corps vide, et rien
de la requête ne sort : son chemin porte le jeton, à la ligne de requête comme dans les logs.
"""

from __future__ import annotations

import hmac
import io
import json
import logging
import socket
import socketserver
import threading
import time
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler

from .guest_launcher import LauncherRefused
from .http_kit import (
    DRAIN_S,
    LAUNCHER_NAME,
    LAUNCHER_TYPE,
    REQUEST_READ_S,
    BoundedHTTPServer,
    HeadReader,
    claim_address,
    drain,
)

# Toutes les interfaces : l'invité n'est jamais sur la boucle locale (H1).
ALL_INTERFACES = ""
LOG = logging.getLogger(__name__)
START_BODY_MAX = 1024
JSON_TYPE = "application/json; charset=utf-8"


class ShareHandler(BaseHTTPRequestHandler):
    """Ni `Server`, ni `Date`, ni journal : `send_response`, qui les pose, n'est jamais appelé."""

    # Posé sur le socket dès `setup`, avant toute lecture.
    timeout = REQUEST_READ_S
    answered = False  # vrai dès que l'en-tête de réponse part : plus rien ne peut le remplacer

    def setup(self) -> None:
        super().setup()
        self.rfile.close()
        self.head_reader = HeadReader(self.connection)
        self.rfile = io.BufferedReader(self.head_reader)

    def _drain(self) -> None:
        """Fermer sur des octets non lus couperait le refus : ils se jettent, en temps borné."""
        drain(self.connection, DRAIN_S)

    def log_message(self, fmt, *args) -> None:  # la bibliothèque y met la ligne de requête
        return

    def handle_one_request(self) -> None:
        # Un délai par `recv` se renouvellerait à chaque octet : un inconnu tiendrait une place.
        self.request_started = time.monotonic()
        self.head_reader.deadline = self.request_started + self.timeout
        super().handle_one_request()

    def parse_request(self) -> bool:
        """Ferme ce que le parseur laisse passer : la ligne vide, sans réponse, et HTTP/0.9."""
        start_route = self._start_route()
        if start_route is not None and self.server.request_timeout_s is not None:
            # Le budget readiness comprend la ligne déjà lue, sans toucher au téléchargement.
            self.head_reader.deadline = self.request_started + self.server.request_timeout_s
        if len(str(self.raw_requestline, "iso-8859-1").split()) == 2:
            self.send_error(HTTPStatus.NOT_FOUND)
            return False
        if super().parse_request() and self.request_version != "HTTP/0.9":
            if start_route is None:
                self.head_reader.deadline = None
                self.connection.settimeout(self.timeout)
            return True
        if not self.answered:
            self.send_error(HTTPStatus.NOT_FOUND)
        return False

    def send_error(self, code, message=None, explain=None) -> None:
        """Le message de la bibliothèque cite la requête : seul le statut sort.

        Une méthode inconnue d'elle arrive ici en 501 ; tout le reste vaut 404.
        """
        # En HTTP/0.9, la bibliothèque tairait le statut et les en-têtes.
        self.request_version = ""
        if code == HTTPStatus.NOT_IMPLEMENTED:
            route = self._start_route()
            if route is not None:
                self._start_error(405, "method_refused", {"Allow": "POST" if route == "ready" else "GET"})
                return
            self._answer(HTTPStatus.METHOD_NOT_ALLOWED, headers={"Allow": "GET"})
        else:
            self._answer(HTTPStatus.NOT_FOUND)
        self._drain()

    def _answer(self, code: int, body: bytes = b"", headers: dict | None = None) -> None:
        # La lecture a son échéance totale ; l'écriture reçoit son propre délai de socket.
        self.connection.settimeout(self.timeout)
        self.send_response_only(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.answered = True
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(body)

    def do_GET(self) -> None:
        if self._start_route() == "start":
            if not self._empty_body():
                return
            self._start_operation("start_status")
            return
        if self._start_route() == "ready":
            self._start_error(405, "method_refused", {"Allow": "POST"})
            return
        # Des octets : sur du texte non ASCII, `compare_digest` lèverait.
        asked = self.path.encode("utf-8", "replace")
        # Une connexion acceptée avant la fermeture survit à son écouteur, pas son jeton.
        if self.server.closed.is_set() or not hmac.compare_digest(asked, self.server.route):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            launcher = self.server.engine.guest_launcher()
        except LauncherRefused:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        except Exception as exc:  # le nom seul : un message pourrait citer le mot de passe
            LOG.error("share: launcher failed: %s", type(exc).__name__)
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        disposition = f'attachment; filename="{LAUNCHER_NAME}"'
        headers = {"Content-Type": LAUNCHER_TYPE, "Content-Disposition": disposition}
        self._answer(HTTPStatus.OK, launcher, headers)

    def _start_route(self) -> str | None:
        # Le parseur normalise notamment `//` : seule la cible reçue autorise une route.
        words = self.raw_requestline.split()
        asked = words[1] if len(words) == 3 else b""
        for name, route in self.server.start_routes.items():
            if hmac.compare_digest(asked, route):
                return name
        return None

    def _start_error(self, code: int, error: str, headers: dict | None = None) -> None:
        self._answer(code, json.dumps({"ok": False, "error": error}).encode("ascii"),
                     {"Content-Type": JSON_TYPE, **(headers or {})})
        self._drain()

    def _empty_body(self) -> bool:
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or lengths not in ([], ["0"]):
            self._start_error(400, "invalid_body")
            return False
        return True

    def do_POST(self) -> None:
        route = self._start_route()
        if route != "ready":
            if route == "start":
                self._start_error(405, "method_refused", {"Allow": "GET"})
            else:
                # Preserve the GET-only listener's refusal for unrelated POSTs.
                self.send_error(HTTPStatus.NOT_IMPLEMENTED)
            return
        if self.server.closed.is_set() or self.server.lobby_id is None:
            self._start_error(410, "invitation_expired")
            return
        types = self.headers.get_all("Content-Type", [])
        parameters = self.headers.get_params()[1:] if len(types) == 1 else []
        if (len(types) != 1 or self.headers.get_content_type() != "application/json"
                or len(parameters) > 1
                or any(name != "charset" or not isinstance(value, str)
                       or value.lower() != "utf-8" for name, value in parameters)):
            self._start_error(415, "json_required")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in self.headers or len(lengths) != 1
                or not lengths[0] or not all("0" <= c <= "9" for c in lengths[0])):
            self._start_error(400, "invalid_body")
            return
        digits = lengths[0].lstrip("0") or "0"
        if len(digits) > len(str(START_BODY_MAX)) or int(digits) > START_BODY_MAX:
            self._start_error(413, "body_too_large")
            return
        length = int(digits)
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError
            # Duplicate JSON fields are ambiguous authority claims.
            def fields(pairs):
                result = dict(pairs)
                if len(result) != len(pairs):
                    raise ValueError
                return result
            body = json.loads(raw.decode("utf-8"), object_pairs_hook=fields)
        except TimeoutError:
            self._start_error(408, "request_timeout")
            return
        except (ValueError, UnicodeError, RecursionError):
            self._start_error(400, "invalid_body")
            return
        if (not isinstance(body, dict) or set(body) != {"side", "lobby_id"}
                or not isinstance(body["side"], str) or not isinstance(body["lobby_id"], str)):
            self._start_error(400, "invalid_body")
            return
        if body["side"] != self.server.side or body["lobby_id"] != self.server.lobby_id:
            self._start_error(403, "invitation_mismatch")
            return
        self._start_operation("submit_ready")

    def _start_operation(self, operation: str) -> None:
        if self.server.closed.is_set() or self.server.lobby_id is None:
            self._start_error(410, "invitation_expired")
            return
        if time.monotonic() >= self.head_reader.deadline:
            self._start_error(408, "request_timeout")
            return
        contracts = self.headers.get_all("X-PZDuel-Start-Contract", [])
        if contracts not in ([], ["2"]):
            self._start_error(400, "invalid_contract")
            return
        # Select before the callback: only the final selected projection can deliver go.
        start_contract = 2 if contracts else 1
        try:
            status = getattr(self.server.engine, operation)(start_contract=start_contract)
        except LauncherRefused:
            self._start_error(410, "invitation_expired")
            return
        except Exception as exc:
            LOG.error("share: start failed: %s", type(exc).__name__)
            self._start_error(503, "start_unavailable")
            return
        if self.server.closed.is_set():
            self._start_error(410, "invitation_expired")
            return
        self._answer(200, json.dumps(status, allow_nan=False).encode("ascii"),
                     {"Content-Type": JSON_TYPE})


class ShareHTTPServer(BoundedHTTPServer):
    # Une revanche relie le port juste après un téléchargement, dont la connexion reste en
    # TIME_WAIT : sous POSIX, sans `SO_REUSEADDR`, la liaison échouerait. Un port tenu par un
    # écouteur y reste refusé. Sous Windows, cette option laisserait lier un port tenu.
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def __init__(self, address: tuple[str, int], engine, route: bytes, peer_max: int,
                 *, side: str, lobby_id: str | None, request_timeout_s: float | None) -> None:
        self.engine = engine
        self.route = route
        self.side = side
        self.lobby_id = lobby_id
        self.request_timeout_s = request_timeout_s
        prefix = route.rsplit(b"/", 1)[0]
        self.start_routes = {name: prefix + b"/" + name.encode("ascii")
                             for name in ("ready", "start")}
        self.closed = threading.Event()
        super().__init__(address, ShareHandler, peer_max=peer_max)

    def server_bind(self) -> None:
        """Sans `HTTPServer.server_bind` : sur toutes les interfaces, son `getfqdn` interroge le
        DNS, sous le verrou du moteur."""
        claim_address(self.socket)
        socketserver.TCPServer.server_bind(self)

    def handle_error(self, request, client_address) -> None:
        """La bibliothèque écrit la trace sur `stderr`, absent du binaire sans console."""
        LOG.debug("share: connection lost")


class ShareServer:
    """Sert `/<jeton>/pz-duel-join.bat` dès sa création. Lève `OSError` si le port est pris.

    Il écoute sur le réseau : `peer_max` (`share_connections_per_peer` de `runtime.json`) borne
    les places d'une même adresse, pour qu'un seul pair lent ne refuse pas le vrai invité.
    """

    def __init__(self, engine, token: str, port: int, poll_s: float, *, peer_max: int,
                 side: str = "B", lobby_id: str | None = None,
                 request_timeout_s: float | None = None) -> None:
        route = f"/{token}/{LAUNCHER_NAME}".encode("ascii")
        self._httpd = ShareHTTPServer((ALL_INTERFACES, port), engine, route, peer_max,
                                     side=side, lobby_id=lobby_id,
                                     request_timeout_s=request_timeout_s)
        self._lock = threading.Lock()
        serve = partial(self._httpd.serve_forever, poll_s)
        self._thread = threading.Thread(target=serve, name="duel-share", daemon=True)
        self._thread.start()

    @property
    def available(self) -> bool:
        """Le socket est lié et l'invitation n'a pas été révoquée."""
        return not self._httpd.closed.is_set() and self._httpd.socket.fileno() != -1

    def revoke(self) -> None:
        """Révocation immédiate, sans attendre les fils ni prendre le verrou du moteur."""
        self._httpd.closed.set()

    def close(self) -> None:
        """Idempotent. `shutdown` attend le fil de l'écouteur : jamais à appeler depuis lui.

        Les fils en cours sont des démons : `server_close` ne les attend pas.
        """
        with self._lock:
            if getattr(self, "_joined", False):
                return
            self.revoke()
            self._httpd.shutdown()
            self._httpd.server_close()
            self._thread.join()
            self._joined = True
