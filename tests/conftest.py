"""Fixtures communes et règle de `skip` des tests `pz_integration` (D18)."""

from __future__ import annotations

import ast
import ipaddress
import json
import os
import socket
import subprocess
from functools import lru_cache
from pathlib import Path

import pytest

RUNTIME_PATH = Path(__file__).resolve().parent.parent / "service" / "runtime.json"
ZOMBOID_SUBDIRS = ("mod_storage/duelcore", "Server", "mods", "db", "Saves/Multiplayer")


@lru_cache(maxsize=32)
def _compiled_mark_expression(expression):
    """Use stdlib syntax; unsupported pytest marker syntax fails closed."""
    tree = ast.parse(expression, mode="eval").body

    def compile_node(node):
        if isinstance(node, ast.Name):
            return lambda matches: matches(node.id)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.args:
            keywords = {}
            for keyword in node.keywords:
                if keyword.arg is None or not isinstance(keyword.value, ast.Constant):
                    raise ValueError("unsupported marker arguments")
                keywords[keyword.arg] = keyword.value.value
            return lambda matches: matches(node.func.id, **keywords)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            operand = compile_node(node.operand)
            return lambda matches: not operand(matches)
        if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            operands = [compile_node(value) for value in node.values]
            combine = all if isinstance(node.op, ast.And) else any
            return lambda matches: combine(operand(matches) for operand in operands)
        raise ValueError("unsupported marker expression")

    return compile_node(tree)


def _integration_selected(config, item):
    """Opt in only when the matching expression requires this item's integration mark."""
    expression = config.getoption("markexpr") or ""
    if not expression or not item.get_closest_marker("pz_integration"):
        return False
    marks = list(item.iter_markers())

    def matches(name, **kwargs):
        return any(mark.name == name and all(
            key in mark.kwargs and mark.kwargs[key] == value for key, value in kwargs.items()
        ) for mark in marks)

    try:
        compiled = _compiled_mark_expression(expression)
    except (SyntaxError, ValueError):
        return False  # Never opt into external I/O on an unrecognised expression.
    return compiled(matches) and not compiled(
        lambda name, **kwargs: name != "pz_integration" and matches(name, **kwargs)
    )


def pytest_collection_modifyitems(config, items):
    """Default collection reports real-game tests as skipped, before any fixture runs."""
    skip = pytest.mark.skip(reason="test du vrai jeu : lancer avec -m pz_integration")
    for item in items:
        if item.get_closest_marker("pz_integration") and not _integration_selected(config, item):
            item.add_marker(skip)


class NetworkAccessBlocked(AssertionError):
    """A test attempted network I/O outside loopback (never swallowed as OSError)."""


def _is_localhost(host):
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    return isinstance(host, str) and host.lower().rstrip(".") == "localhost"


def _loopback_host(host):
    if _is_localhost(host):
        return "127.0.0.1"
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    try:
        address = ipaddress.ip_address(host)
    except (ValueError, TypeError):
        address = None
    if address is None or not address.is_loopback:
        raise NetworkAccessBlocked(f"network guard: non-loopback target {host!r}")
    return str(address)


def _install_network_guard(monkeypatch):
    """Check before delegating, including APIs which resolve inside the C socket layer."""
    getaddrinfo = socket.getaddrinfo

    def numeric_address(sock, address):
        if sock.family not in (socket.AF_INET, socket.AF_INET6):
            return address  # Unix sockets do not reach the network.
        host = _loopback_host(address[0])
        if sock.family == socket.AF_INET6 and _is_localhost(address[0]):
            host = "::1"
        return (host, *address[1:])

    def check_peer(sock):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            try:
                peer = sock.getpeername()
            except OSError:
                return  # Keep the native error for an unconnected socket.
            numeric_address(sock, peer)

    def guarded_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        numeric = None if host is None else _loopback_host(host)
        if family == socket.AF_INET6 and _is_localhost(host):
            numeric = "::1"
        if family == socket.AF_UNSPEC and _is_localhost(host):
            answers = getaddrinfo("127.0.0.1", port, socket.AF_INET, type, proto, flags | socket.AI_NUMERICHOST)
            if socket.has_ipv6:
                try:
                    answers += getaddrinfo("::1", port, socket.AF_INET6, type, proto, flags | socket.AI_NUMERICHOST)
                except socket.gaierror:
                    pass  # IPv6 may be disabled on this host.
            return answers
        return getaddrinfo(numeric, port, family, type, proto, flags | socket.AI_NUMERICHOST)

    def guarded_gethostbyname(host):
        numeric = _loopback_host(host)
        if ipaddress.ip_address(numeric).version != 4:
            raise socket.gaierror("IPv4 address required")
        return numeric

    def guarded_gethostbyname_ex(host):
        return ("localhost", [], [guarded_gethostbyname(host)])

    def guarded_gethostbyaddr(host):
        return ("localhost", [], [_loopback_host(host)])

    def guarded_getnameinfo(address, flags):
        host = _loopback_host(address[0])
        name = host if flags & socket.NI_NUMERICHOST else "localhost"
        port = address[1]
        if flags & socket.NI_NUMERICSERV:
            service = str(port)
        else:
            try:
                service = socket.getservbyport(port, "udp" if flags & socket.NI_DGRAM else "tcp")
            except OSError:
                service = str(port)
        return name, service

    for name, replacement in (
        ("getaddrinfo", guarded_getaddrinfo), ("gethostbyname", guarded_gethostbyname),
        ("gethostbyname_ex", guarded_gethostbyname_ex), ("gethostbyaddr", guarded_gethostbyaddr),
        ("getnameinfo", guarded_getnameinfo),
    ):
        monkeypatch.setattr(socket, name, replacement)

    def wrap_connect(original):
        def guarded(sock, address):
            return original(sock, numeric_address(sock, address))
        return guarded

    def wrap_send(original):
        def guarded(sock, *args, **kwargs):
            check_peer(sock)
            return original(sock, *args, **kwargs)
        return guarded

    def wrap_sendto(original):
        def guarded(sock, data, *args):
            # Both sendto(data, address) and sendto(data, flags, address).
            address = numeric_address(sock, args[-1])
            return original(sock, data, *args[:-1], address)
        return guarded

    def wrap_sendmsg(original):
        def guarded(sock, buffers, ancdata=(), flags=0, address=None):
            if address is None:
                check_peer(sock)
                return original(sock, buffers, ancdata, flags)
            return original(sock, buffers, ancdata, flags, numeric_address(sock, address))
        return guarded

    for name, wrapper in (
        ("connect", wrap_connect), ("connect_ex", wrap_connect),
        ("send", wrap_send), ("sendall", wrap_send), ("sendto", wrap_sendto),
        ("sendmsg", wrap_sendmsg),
    ):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, wrapper(getattr(socket.socket, name)))


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    """Guard collection/imports and fixtures of every scope until pytest cleanup."""
    guard = pytest.MonkeyPatch()
    config._pz_network_guard = guard
    config.add_cleanup(guard.undo)
    _install_network_guard(guard)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item):
    """Exempt only a positively selected integration item's setup/call/teardown."""
    guard = item.config._pz_network_guard
    integration = _integration_selected(item.config, item)
    if integration:
        guard.undo()
    try:
        yield
    finally:
        if integration:
            _install_network_guard(guard)


@pytest.fixture(scope="session", autouse=True)
def network_guard(pytestconfig):
    return pytestconfig._pz_network_guard


@pytest.fixture(autouse=True)
def fake_service_address(monkeypatch, request, network_guard):
    """Inject discovery dependencies into the fake-game rig and its child driver.

    An advertised LAN address is inert fixture data, never a network exemption.
    Other subprocesses keep their arguments and environment. Python monkeypatches
    cannot sandbox them; the known driver must receive doubles before it starts.
    """
    if _integration_selected(request.config, request.node):
        yield
        return
    if "engine_rig" in request.fixturenames:
        monkeypatch.setattr("service.engine.local_ip", lambda: "192.168.1.20")
    spawn = subprocess.Popen
    driver = Path(__file__).resolve().parent / "doubles" / "run_service.py"
    silent = []

    def prepared_spawn(command, *args, **kwargs):
        if (isinstance(command, (list, tuple)) and len(command) >= 3
                and isinstance(command[1], (str, os.PathLike))
                and isinstance(os.fspath(command[1]), str)
                and Path(command[1]).resolve() == driver):
            path = Path(command[2])
            config = json.loads(path.read_text(encoding="utf-8"))
            target = config.get("upnp_target")
            if target is None:
                # Bound but silent: preserve discovery failure without live SSDP.
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.bind(("127.0.0.1", 0))
                silent.append(sock)
                target = list(sock.getsockname())
            target[0] = _loopback_host(target[0])
            config["upnp_target"] = target
            config.setdefault("local_ip", "192.168.1.20")
            path.write_text(json.dumps(config), encoding="utf-8")
        return spawn(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", prepared_spawn)
    try:
        yield
    finally:
        for sock in silent:
            sock.close()


@pytest.fixture
def zomboid_home(tmp_path, monkeypatch):
    """Dossier temporaire tenant lieu de `~/Zomboid`.

    `HOME` est redirigé aussi : un chemin résolu par défaut ne peut pas atteindre
    les vrais mondes de la machine.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "Zomboid"
    for name in ZOMBOID_SUBDIRS:
        (root / name).mkdir(parents=True)
    return root


@pytest.fixture
def runtime():
    """Copie de `service/runtime.json`, modifiable par chaque test."""
    return json.loads(RUNTIME_PATH.read_text(encoding="utf-8"))
